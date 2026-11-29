"""Single-pass source provenance for GUI Merge; no changes to core algorithms.

A duplicate is a repeated canonical prefix, not necessarily an identical text
line. Origins retain whitespace and comments. A multi-prefix physical line may
therefore contribute both repeated and non-repeated prefixes.
"""

import io
import sys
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
    def __init__(self, keep_comments):
        self.audit = MergeAudit(keep_comments=keep_comments)
        self._first = {}
        self._by_source = [{}, {}]
        self._last_duplicate_line = None

    def _record(self, net, origin):
        prefix = str(net)
        local = self._by_source[origin.source - 1]
        earlier = local.get(prefix)
        if earlier is not None:
            reason = "Within NEW" if origin.source == 1 else "Within OLD"
        else:
            earlier = self._first.get(prefix)
            reason = "Between sources"
        if earlier is not None:
            location = (origin.source, origin.position)
            if location != self._last_duplicate_line:
                self.audit.duplicate_line_count += 1
                self._last_duplicate_line = location
            self.audit.duplicates.append(MergeDuplicate(prefix, origin, earlier, reason))
        self._first.setdefault(prefix, origin)
        local.setdefault(prefix, origin)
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
            lines = source.splitlines(keepends=True) if keep_comments else io.StringIO(source)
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
        return len(self._first)

    def finish(self, nested_removed=0, aggregation_reduction=0):
        self.audit.unique_prefixes = len(self._first)
        self.audit.nested_removed = nested_removed
        self.audit.aggregation_reduction = aggregation_reduction
        # Release lookup maps; retained origins are referenced only by rows.
        self._first.clear()
        self._by_source.clear()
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
    """Stream every duplicate; stage beside the app and always remove it."""
    import csv
    import tempfile

    from ..core.operations.coverage import check_cancelled
    from .comparison import _commit_export
    from .comparison_store import application_directory

    if kind not in ("lines", "tsv"):
        raise ValueError("Unknown Merge audit export format")
    destination = Path(destination)
    if str(destination.resolve()) in audit.source_paths:
        raise ValueError("Choose a report file different from the input sources.")
    check_cancelled(cancelled)
    stage_path = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".prefixopt-merge-", suffix=".tmp", delete=False,
            dir=application_directory(), mode="w", encoding="utf-8", newline="",
        ) as stream:
            stage_path = Path(stream.name)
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
        _commit_export(stage_path, destination)
    finally:
        if stage_path is not None:
            stage_path.unlink(missing_ok=True)


class PackedDuplicates:
    """Read-only, RAM-only GUI rows without a resident Python object graph.

    Created only at the worker/GUI boundary; public service results stay lists.
    Full rows are decoded on access for the table and streaming audit exports.
    """
    def __init__(self, rows):
        import pickle
        from array import array

        from ..core.operations.coverage import check_cancelled
        self.offsets = array('Q', [0])
        self.reason_counts = {"Within OLD": 0, "Within NEW": 0, "Between sources": 0}
        with io.BytesIO() as stream:
            for index, row in enumerate(rows):
                if index % 512 == 0:
                    check_cancelled()
                pickle.dump(row, stream, protocol=5)
                self.offsets.append(stream.tell())
                self.reason_counts[row.reason] += 1
            self.data = stream.getvalue()

    def __len__(self):
        return len(self.offsets) - 1

    def __getitem__(self, index):
        import pickle
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        return pickle.loads(self.data[self.offsets[index]:self.offsets[index + 1]])

    def __eq__(self, other):
        return len(self) == len(other) and all(a == b for a, b in zip(self, other))
