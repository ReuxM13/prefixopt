"""GUI comparison service, lazy CIDR pages and streaming CSV export (no Qt)."""

import csv
import errno
import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Tuple

from ..core.operations.coverage import (
    CancelCheck,
    check_cancelled,
    partition_sources,
)
from ..core.packed import packed_intervals
from .comparison_store import MEMORY_SEGMENTS, SegmentStore, local_tempfile
from .services import InputSource, _load_networks

Cursor = Tuple[int, Optional[int]]  # record index, next address within record


@dataclass
class CoverageReport:
    names: List[str]
    volumes: List[Dict[int, int]]
    common: Dict[int, int]
    different: Dict[int, int]
    store: SegmentStore

    @property
    def full_mask(self) -> int:
        return (1 << len(self.names)) - 1


@dataclass(frozen=True)
class ComparisonFilter:
    common: bool = False
    missing_source: Optional[int] = None
    query: str = ""


@dataclass(frozen=True)
class PrefixRow:
    version: int
    start: int
    prefixlen: int
    mask: int

    @property
    def prefix(self) -> str:
        address = ipaddress.IPv4Address if self.version == 4 else ipaddress.IPv6Address
        return f"{address(self.start)}/{self.prefixlen}"

    @property
    def addresses(self) -> int:
        return 1 << ((32 if self.version == 4 else 128) - self.prefixlen)


@dataclass
class ComparisonPage:
    rows: List[PrefixRow]
    next_cursor: Optional[Cursor]


def run_coverage(
    sources: List[InputSource],
    names: List[str],
    strict: bool = False,
    cancelled: CancelCheck = None,
    status: Optional[Callable[[str], None]] = None,
    memory_limit: int = MEMORY_SEGMENTS,
    directory: Optional[Path] = None,
) -> CoverageReport:
    """Compare any number of sources, retaining no input IPNetwork objects."""
    if len(sources) < 2 or len(names) != len(sources):
        raise ValueError("Comparison needs at least two named sources")
    normalized = []
    volumes = []
    for i, source in enumerate(sources):
        check_cancelled(cancelled)
        if status:
            status(f"Reading source {i + 1}/{len(sources)}…")
        intervals = packed_intervals(_load_networks(source, strict), cancelled)
        normalized.append(intervals)
        volume = {4: 0, 6: 0}
        for version, start, end in intervals:
            volume[version] += end - start + 1
        volumes.append(volume)
    store = SegmentStore(len(sources), memory_limit, directory)
    common, different = {4: 0, 6: 0}, {4: 0, 6: 0}
    full_mask = (1 << len(sources)) - 1
    try:
        if status:
            status("Comparing address space…")
        for i, segment in enumerate(partition_sources(normalized, cancelled)):
            version, start, end, mask = segment
            (common if mask == full_mask else different)[version] += end - start + 1
            store.append(segment)
            if status and i and i % 32768 == 0:
                status(f"Compared {i:,} address ranges…")
        check_cancelled(cancelled)
        store.finish()
        return CoverageReport(list(names), volumes, common, different, store)
    except BaseException:
        store.close()
        raise


def iter_prefix_rows(
    report: CoverageReport,
    selection: ComparisonFilter,
    cursor: Cursor = (0, None),
    cancelled: CancelCheck = None,
) -> Iterator[Tuple[PrefixRow, Cursor]]:
    """Generate CIDRs only as consumed; cursor supports constant-size pages.

    Search intersects/clips the result to the requested IP/CIDR. Missing-source
    filtering happens on ranges, before any CIDRs are generated.
    """
    query = None
    if selection.query.strip():
        try:
            query = ipaddress.ip_network(selection.query.strip(), strict=False)
        except ValueError as exc:
            raise ValueError("Enter a valid IPv4/IPv6 address or CIDR") from exc
    if selection.missing_source is not None and not 0 <= selection.missing_source < len(
        report.names
    ):
        raise ValueError("Invalid source filter")
    first_index, resume_address = cursor
    for index, (version, start, end, mask) in enumerate(
        report.store.iter_from(first_index), start=first_index
    ):
        if index % 1024 == 0:
            check_cancelled(cancelled)
        if (mask == report.full_mask) != selection.common:
            continue
        if selection.missing_source is not None and mask & (
            1 << selection.missing_source
        ):
            continue
        if query is not None:
            if version != query.version:
                continue
            start = max(start, int(query.network_address))
            end = min(end, int(query.broadcast_address))
        if index == first_index and resume_address is not None:
            start = max(start, resume_address)
        bits = 32 if version == 4 else 128
        while start <= end:
            check_cancelled(cancelled)
            aligned_bits = (start & -start).bit_length() - 1 if start else bits
            size_bits = min(aligned_bits, (end - start + 1).bit_length() - 1)
            yield PrefixRow(version, start, bits - size_bits, mask), (index, start)
            start += 1 << size_bits
    check_cancelled(cancelled)


def read_page(
    report: CoverageReport,
    selection: ComparisonFilter,
    cursor: Cursor = (0, None),
    page_size: int = 500,
    cancelled: CancelCheck = None,
) -> ComparisonPage:
    if page_size < 1:
        raise ValueError("Page size must be positive")
    rows = []
    for row, row_cursor in iter_prefix_rows(report, selection, cursor, cancelled):
        if len(rows) == page_size:
            return ComparisonPage(rows, row_cursor)
        rows.append(row)
    return ComparisonPage(rows, None)


def _commit_export(stage_path: Path, destination: Path) -> None:
    try:
        os.replace(stage_path, destination)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        raise OSError(
            "Atomic export across filesystems is unavailable with application-local temporary files. "
            "Save on the program drive, then move the completed file. Existing destination unchanged."
        ) from exc


def export_csv(
    report: CoverageReport,
    selection: ComparisonFilter,
    destination: Path,
    cancelled: CancelCheck = None,
    status: Optional[Callable[[str], None]] = None,
) -> int:
    """Stream ALL matching CIDRs, staging next to the program, not in /tmp.

    Cancellation before commit leaves an existing destination untouched. The
    final commit is non-cancellable; cross-filesystem saves require a copy.
    """
    destination = Path(destination)
    if (
        report.store.path is not None
        and destination.resolve() == report.store.path.resolve()
    ):
        raise ValueError("Cannot overwrite the active comparison store")
    stage = local_tempfile(report.store.directory)
    stage_path = Path(stage.name)
    count = 0
    try:
        stage.close()
        with stage_path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(
                ["Prefix", "Addresses"]
                + [f"{i + 1}: {name}" for i, name in enumerate(report.names)]
            )
            for row, _ in iter_prefix_rows(report, selection, cancelled=cancelled):
                writer.writerow(
                    [row.prefix, row.addresses]
                    + [int(bool(row.mask & (1 << i))) for i in range(len(report.names))]
                )
                count += 1
                if status and count % 4096 == 0:
                    status(f"Exported {count:,} rows…")
        check_cancelled(cancelled)
        if status:
            status(f"Saving {count:,} rows…")
        _commit_export(stage_path, destination)
        return count
    finally:
        stage_path.unlink(missing_ok=True)


CLIPBOARD_MAX_BYTES = 16 * 1024 * 1024


@dataclass
class PrefixClipboard:
    text: str
    count: int
    too_large: bool = False


def iter_direction_prefixes(
    report: CoverageReport,
    present_source: int,
    absent_source: int,
    cancelled: CancelCheck = None,
) -> Iterator[str]:
    """Plain, minimal CIDRs for A minus B, independent of all table filters.

    Presence in other sources does not matter. Merge adjacent selected ranges
    BEFORE CIDR conversion so third-party source boundaries do not fragment
    a colleague's list unnecessarily.
    """
    if not (
        0 <= present_source < len(report.names)
        and 0 <= absent_source < len(report.names)
    ):
        raise ValueError("Invalid source selection")
    if present_source == absent_source:
        raise ValueError("Choose two different sources")
    present_bit, absent_bit = 1 << present_source, 1 << absent_source

    def prefixes(interval):
        version, start, end = interval
        bits = 32 if version == 4 else 128
        while start <= end:
            check_cancelled(cancelled)
            aligned = (start & -start).bit_length() - 1 if start else bits
            size = min(aligned, (end - start + 1).bit_length() - 1)
            yield PrefixRow(version, start, bits - size, 0).prefix
            start += 1 << size

    pending = None
    for i, (version, start, end, mask) in enumerate(report.store.iter_from()):
        if i % 1024 == 0:
            check_cancelled(cancelled)
        if not mask & present_bit or mask & absent_bit:
            continue
        if pending is not None and pending[0] == version and pending[2] + 1 == start:
            pending = (version, pending[1], end)
        else:
            if pending is not None:
                yield from prefixes(pending)
            pending = (version, start, end)
    check_cancelled(cancelled)
    if pending is not None:
        yield from prefixes(pending)


def prepare_prefix_clipboard(
    report: CoverageReport,
    present_source: int,
    absent_source: int,
    cancelled: CancelCheck = None,
    status: Optional[Callable[[str], None]] = None,
    max_bytes: int = CLIPBOARD_MAX_BYTES,
) -> PrefixClipboard:
    """Bounded background preparation; only GUI code touches the clipboard."""
    import io

    text = io.StringIO()
    size = count = 0
    for prefix in iter_direction_prefixes(
        report, present_source, absent_source, cancelled
    ):
        size += len(prefix) + 1  # CIDR is ASCII, including IPv6.
        if size > max_bytes:
            return PrefixClipboard("", count, too_large=True)
        text.write(prefix + "\n")
        count += 1
        if status and count % 4096 == 0:
            status(f"Preparing {count:,} prefixes…")
    check_cancelled(cancelled)
    return PrefixClipboard(text.getvalue(), count)


def export_direction_prefixes(
    report: CoverageReport,
    present_source: int,
    absent_source: int,
    destination: Path,
    cancelled: CancelCheck = None,
    status: Optional[Callable[[str], None]] = None,
) -> int:
    """Stream complete A minus B to TXT, without header or source columns."""
    destination = Path(destination)
    if (
        report.store.path is not None
        and destination.resolve() == report.store.path.resolve()
    ):
        raise ValueError("Cannot overwrite the active comparison store")
    stage = local_tempfile(report.store.directory)
    stage_path = Path(stage.name)
    count = 0
    try:
        stage.close()
        with stage_path.open("w", encoding="utf-8", newline="\n") as stream:
            for prefix in iter_direction_prefixes(
                report, present_source, absent_source, cancelled
            ):
                stream.write(prefix + "\n")
                count += 1
                if status and count % 4096 == 0:
                    status(f"Exported {count:,} prefixes…")
        check_cancelled(cancelled)
        if status:
            status(f"Saving {count:,} prefixes…")
        _commit_export(stage_path, destination)
        return count
    finally:
        stage_path.unlink(missing_ok=True)
