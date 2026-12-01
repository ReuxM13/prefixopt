"""Single-pass source provenance for GUI Merge; no changes to core algorithms.

A duplicate is a repeated canonical prefix, not necessarily an identical text
line. Origins retain whitespace and comments. A multi-prefix physical line may
therefore contribute both repeated and non-repeated prefixes.
"""

import io
import sys
import re
from array import array
from struct import Struct

from ..core.packed import network_key, key_network
from ..core.operations.coverage import check_cancelled
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, NamedTuple

from ..data.file_reader import (
    MAX_FILE_SIZE_BYTES,
    extract_prefixes_from_text,
    read_stream,
    read_stream_with_comments,
)


class MergeOrigin(NamedTuple):
    source: int  # 1 = incoming/new; 2 = existing/old
    position: int
    text: str  # Entire original physical line, without its line terminator.
    is_json_item: bool = False


class MergeDuplicate(NamedTuple):
    prefix: str
    origin: MergeOrigin
    earlier: MergeOrigin
    reason: str


@dataclass
class MergeAudit:
    input_prefixes: List[int] = field(default_factory=lambda: [0, 0])
    source_names: List[str] = field(default_factory=lambda: ["NEW", "OLD"])
    duplicates: List[MergeDuplicate] = field(default_factory=list)
    duplicate_line_count: int = 0
    source_paths: List[str] = field(default_factory=lambda: ["", ""])
    unique_prefixes: int = 0
    nested_removed: int = 0
    aggregation_reduction: int = 0
    keep_comments: bool = False

    @property
    def total_input(self):
        return sum(self.input_prefixes)

    @property
    def duplicate_counts(self):
        if isinstance(self.duplicates, PackedDuplicates):
            return self.duplicates.reason_counts.copy()
        counts = {"Within OLD": 0, "Within NEW": 0, "Between sources": 0}
        for duplicate in self.duplicates:
            counts[duplicate.reason] += 1
        return counts

    def duplicate_lines(self):
        """Each affected physical row once, even if it has multiple prefixes."""
        seen = set()
        for duplicate in self.duplicates:
            origin = duplicate.origin
            key = (origin.source, origin.position)
            if key not in seen:
                seen.add(key)
                yield origin.text


class _TrackedLines:
    def __init__(self, lines, source):
        self.lines = lines
        self.source = source
        self.origin = None

    def __iter__(self):
        for number, line in enumerate(self.lines, 1):
            self.origin = MergeOrigin(self.source, number, line.rstrip("\r\n"))
            yield line


class MergeAuditBuilder:
    def __init__(self, keep_comments, compact=False):
        self.audit = MergeAudit(keep_comments=keep_comments)
        self._packed = PackedDuplicates()
        self._compact = compact
        self._last_origin = None
        self._last_origin_id = None
        self._unique = 0
        self._by_source = [{}, {}]
        self._last_duplicate_line = None

    def _record(self, net, origin):
        prefix = network_key(net)
        # Multiple prefixes on one physical row share one stored origin.
        if origin is not self._last_origin:
            self._last_origin_id = self._packed.add_origin(origin)
            self._last_origin = origin
        origin_id = self._last_origin_id
        local = self._by_source[origin.source - 1]
        earlier = local.get(prefix)
        if earlier is not None:
            reason = "Within NEW" if origin.source == 1 else "Within OLD"
        else:
            earlier = self._by_source[2 - origin.source].get(prefix)
            reason = "Between sources"
        if earlier is not None:
            location = (origin.source, origin.position)
            if location != self._last_duplicate_line:
                self.audit.duplicate_line_count += 1
                self._last_duplicate_line = location
            self._packed.record(prefix, origin_id, earlier, reason)
        if earlier is None:
            self._unique += 1
        local.setdefault(prefix, origin_id)
        self.audit.input_prefixes[origin.source - 1] += 1

    def read(self, source, source_number, strict=False):
        """Yield the same networks/comments as the existing Merge readers.

        Call for OLD before NEW so a cross-source duplicate points to OLD.
        Text is parsed by existing public readers. JSON (non-comment mode)
        keeps the existing streaming item semantics and clearly labels item
        values: they are not fabricated physical source lines.
        """
        keep_comments = self.audit.keep_comments
        if isinstance(source, Path):
            self.audit.source_names[source_number - 1] = str(source)
            self.audit.source_paths[source_number - 1] = str(source.resolve())
            if not source.exists():
                raise FileNotFoundError(f"File not found: {source}")
            if source.stat().st_size > MAX_FILE_SIZE_BYTES:
                raise ValueError("File size exceeds safety limit for Merge.")
            if source.suffix.lower() == ".json" and keep_comments:
                raise ValueError("JSON with Keep comments is not supported. Disable comments or use a plain-text list.")
            if source.suffix.lower() == ".json":
                for net, origin in self._json_entries(source, source_number, strict):
                    self._record(net, origin)
                    yield net, ""
                return
            with source.open("r", encoding="utf-8") as stream:
                yield from self._text_entries(stream, source_number, strict)
        else:
            lines = _split_lines(source) if keep_comments else io.StringIO(source)
            yield from self._text_entries(lines, source_number, strict)

    def _text_entries(self, lines, source_number, strict):
        tracked = _TrackedLines(lines, source_number)
        if self.audit.keep_comments:
            for net, comment in read_stream_with_comments(tracked, strict=strict):
                self._record(net, tracked.origin)
                yield net, comment
        else:
            for net in read_stream(tracked, strict=strict):
                self._record(net, tracked.origin)
                yield net, ""

    @staticmethod
    def _json_entries(path, source_number, strict):
        from ..data.json_reader import iter_json_prefix_values

        with path.open("rb") as stream:
            for index, item in enumerate(iter_json_prefix_values(stream, path.name), 1):
                networks = extract_prefixes_from_text(item.strip(), strict=strict)
                if not networks:
                    print(f"Warning: Invalid prefix '{item}' in JSON", file=sys.stderr)
                origin = MergeOrigin(source_number, index, item, True)
                for net in networks:
                    yield net, origin

    @property
    def unique_prefix_count(self):
        return self._unique

    def finish(self, nested_removed=0, aggregation_reduction=0):
        self.audit.unique_prefixes = self._unique
        self.audit.nested_removed = nested_removed
        self.audit.aggregation_reduction = aggregation_reduction
        # Release lookup maps; retained origins are referenced only by rows.
        self._unique = 0
        self._by_source.clear()
        self._last_origin = None
        if self._compact:
            self._packed.compact_origins()
        self.audit.duplicates = self._packed if self._compact else list(self._packed)
        self._packed = None
        return self.audit


def duplicate_tsv_rows(audit):
    """Iterator suitable for csv.writer(delimiter='\t'), including all rows."""
    yield ("Reason", "Prefix", "Source", "Line / item", "Original text",
           "Earlier source", "Earlier line / item", "Earlier original text",
           "Source name", "Earlier source name", "Origin kind", "Earlier origin kind")
    for row in audit.duplicates:
        yield (row.reason, row.prefix, row.origin.source, row.origin.position,
               row.origin.text, row.earlier.source, row.earlier.position, row.earlier.text,
               audit.source_names[row.origin.source - 1], audit.source_names[row.earlier.source - 1],
               "JSON item value" if row.origin.is_json_item else "Physical line",
               "JSON item value" if row.earlier.is_json_item else "Physical line")


class MergeClipboard(NamedTuple):
    text: str
    too_large: bool = False


def prepare_duplicate_clipboard(audit, cancelled=None, max_bytes=16 * 1024 * 1024):
    from ..core.operations.coverage import check_cancelled

    buffer = io.StringIO()
    size = 0
    for index, line in enumerate(audit.duplicate_lines()):
        if index % 1024 == 0:
            check_cancelled(cancelled)
        size += len(line.encode("utf-8")) + 1
        if size > max_bytes:
            return MergeClipboard("", True)
        buffer.write(line + "\n")
    check_cancelled(cancelled)
    return MergeClipboard(buffer.getvalue())


def export_merge_audit(audit, destination, kind="lines", cancelled=None):
    """Stream every duplicate with destination-local atomic commit."""
    import csv
    from ..core.operations.coverage import check_cancelled
    from ..data.atomic_output import atomic_text_writer

    if kind not in ("lines", "tsv"):
        raise ValueError("Unknown Merge audit export format")
    destination = Path(destination)
    if str(destination.resolve()) in audit.source_paths:
        raise ValueError("Choose a report file different from the input sources.")
    check_cancelled(cancelled)
    with atomic_text_writer(destination) as stream:
        if kind == "tsv":
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            for index, row in enumerate(duplicate_tsv_rows(audit)):
                if index % 1024 == 0:
                    check_cancelled(cancelled)
                writer.writerow(row)
        else:
            for index, line in enumerate(audit.duplicate_lines()):
                if index % 1024 == 0:
                    check_cancelled(cancelled)
                stream.write(line + "\n")
        check_cancelled(cancelled)


_BREAKS = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")


def _split_lines(text):
    """Exact str.splitlines(keepends=True) grammar, without its full list."""
    start = 0
    for match in _BREAKS.finditer(text):
        yield text[start:match.end()]
        start = match.end()
    if start < len(text):
        yield text[start:]


class PackedDuplicates:
    """RAM-only provenance recorded compactly from the first input row.

    Fixed-size duplicate records reference a shared origin/text pool. No
    independent per-row pickles repeat earlier text. Public service defaults
    still return lists; isolated GUI workers retain this indexed store.
    """
    _origin_header = Struct('>BQ')
    _ids = Struct('>QQB')
    _record_size = 35  # 18-byte family/address/mask key + origin IDs + reason
    _reasons = ('Within OLD', 'Within NEW', 'Between sources')

    def __init__(self, rows=()):
        self.data = bytearray()
        self.origins = bytearray()
        self.offsets = array('Q', [0])
        self.reason_counts = dict.fromkeys(self._reasons, 0)
        lookup = {}
        for i, row in enumerate(rows):
            if i % 512 == 0:
                check_cancelled()
            ids = []
            for origin in (row.origin, row.earlier):
                if origin not in lookup:
                    lookup[origin] = self.add_origin(origin)
                ids.append(lookup[origin])
            from ..core.ip_utils import normalize_prefix
            self.record(network_key(normalize_prefix(row.prefix)), *ids, row.reason)

    def add_origin(self, origin):
        index = len(self.offsets) - 1
        flags = origin.source | (4 if origin.is_json_item else 0)
        self.origins.extend(self._origin_header.pack(flags, origin.position))
        self.origins.extend(origin.text.encode('utf-8', errors='surrogatepass'))
        self.offsets.append(len(self.origins))
        return index

    def _origin(self, index):
        start, end = self.offsets[index], self.offsets[index + 1]
        flags, position = self._origin_header.unpack_from(self.origins, start)
        text = self.origins[start + self._origin_header.size:end].decode('utf-8', errors='surrogatepass')
        return MergeOrigin(flags & 3, position, text, bool(flags & 4))

    def compact_origins(self):
        """Discard unreferenced input rows and remap IDs, without decoding text.

        An integer array maps old IDs to new ones; duplicate records are updated
        in place. Peak extra space is offsets + retained origin bytes, not a
        second Python object graph of all input lines.
        """
        missing = (1 << 64) - 1
        remap = array('Q', [missing]) * (len(self.offsets) - 1)
        origins, offsets = bytearray(), array('Q', [0])
        for i in range(len(self)):
            if i % 512 == 0:
                check_cancelled()
            offset = i * self._record_size + 18
            origin, earlier, reason = self._ids.unpack_from(self.data, offset)
            ids = []
            for old in (origin, earlier):
                if remap[old] == missing:
                    remap[old] = len(offsets) - 1
                    start, end = self.offsets[old], self.offsets[old + 1]
                    origins.extend(memoryview(self.origins)[start:end])
                    offsets.append(len(origins))
                ids.append(remap[old])
            self._ids.pack_into(self.data, offset, *ids, reason)
        self.origins, self.offsets = origins, offsets

    def record(self, key, origin, earlier, reason):
        if len(self) % 512 == 0:
            check_cancelled()
        self.data.extend(key.to_bytes(18, 'big'))
        self.data.extend(self._ids.pack(origin, earlier, self._reasons.index(reason)))
        self.reason_counts[reason] += 1

    def __len__(self):
        return len(self.data) // self._record_size

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        offset = index * self._record_size
        key = int.from_bytes(self.data[offset:offset + 18], 'big')
        origin, earlier, reason = self._ids.unpack_from(self.data, offset + 18)
        return MergeDuplicate(str(key_network(key)), self._origin(origin),
                              self._origin(earlier), self._reasons[reason])

    def __eq__(self, other):
        return len(self) == len(other) and all(a == b for a, b in zip(self, other))
