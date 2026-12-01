"""Bounded, cancellable interval subtraction without repeated fragment scans.

Exclusions are normalized once. Each original source retains its identity
(duplicates/nesting are preserved for comment-aware callers). Only overlapping
exclusion intervals are visited, and each output CIDR is emitted once.
"""
from bisect import bisect_left
from typing import Iterable

from ..ip_utils import IPNet, network_end
from .coverage import CancelCheck, check_cancelled, normalize_intervals

MAX_OUTPUT_FRAGMENTS = 2_000_000


def subtract_networks(
    sources: Iterable[IPNet],
    excludes: Iterable[IPNet],
    cancelled: CancelCheck = None,
    *,
    packed: bool = False,
):
    """Return source fragments minus exclusions, with a global output cap.

    After exclusion normalization: O(S log E + H + R), where H counts
    source/exclusion intersections and R is the number of emitted CIDRs.
    No partial result is returned on cancellation or a limit failure.
    The default returns an occurrence-ordered list for compatibility. Internal
    sorting consumers may request packed=True (which groups IP families).
    """
    from ..packed import PackedNetworks, key_network
    keys = _subtract_keys(sources, excludes, cancelled)
    if packed:
        return PackedNetworks(keys)
    return [key_network(key) for key in keys]


def _subtract_keys(sources, excludes, cancelled):
    intervals = normalize_intervals(excludes, cancelled)
    ranges = {4: [], 6: []}
    for version, start, end in intervals:
        ranges[version].append((start, end))
    ends = {v: [end for _, end in rows] for v, rows in ranges.items()}
    emitted = 0

    def emit(version, start, end):
        nonlocal emitted
        bits = 32 if version == 4 else 128
        while start <= end:
            if emitted % 1024 == 0:
                check_cancelled(cancelled)
            if emitted >= MAX_OUTPUT_FRAGMENTS:
                raise ValueError(f"Subtraction resulted in too many fragments (> {MAX_OUTPUT_FRAGMENTS}). Operation stopped.")
            aligned = (start & -start).bit_length() - 1 if start else bits
            size = min(aligned, (end - start + 1).bit_length() - 1)
            yield ((1 << 136) if version == 6 else 0) | (start << 8) | (bits - size)
            emitted += 1
            start += 1 << size

    for i, source in enumerate(sources):
        if i % 512 == 0:
            check_cancelled(cancelled)
        version = source.version
        cursor, end = int(source.network_address), network_end(source)
        rows = ranges[version]
        index = bisect_left(ends[version], cursor)
        while index < len(rows) and rows[index][0] <= end:
            if index % 512 == 0:
                check_cancelled(cancelled)
            left, right = rows[index]
            if left > cursor:
                yield from emit(version, cursor, min(end, left - 1))
            cursor = max(cursor, right + 1)
            if cursor > end:
                break
            index += 1
        if cursor <= end:
            yield from emit(version, cursor, end)
    check_cancelled(cancelled)
