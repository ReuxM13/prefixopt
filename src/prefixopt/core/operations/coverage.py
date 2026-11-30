"""Address-space comparison, independent of CIDR spelling and Qt.

Inputs are normalized integer intervals. A k-way boundary sweep partitions
their union into maximal ranges with the same source-presence bitmask.
No individual addresses, source pairs or output CIDRs are enumerated.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from heapq import merge
from itertools import groupby
from typing import Callable, Iterable, Iterator, List, Optional, Tuple

from ..ip_utils import IPNet, network_end

Interval = Tuple[int, int, int]  # version, inclusive start, inclusive end
Segment = Tuple[int, int, int, int]  # version, start, end, source bitmask
CancelCheck = Optional[Callable[[], bool]]


class ComparisonCancelled(Exception):
    """Cooperative cancellation, not a calculation failure."""


_cancel_context = ContextVar("prefixopt_cancelled", default=None)


@contextmanager
def cancellation_scope(cancelled: CancelCheck):
    """Task-local cancellation, inherited by readers even while skipping junk.

    ContextVar isolates simultaneous GUI tasks. Reset in finally prevents a
    cancelled worker from poisoning later synchronous or nested operations.
    """
    if cancelled is None:
        yield
        return
    token = _cancel_context.set(cancelled)
    try:
        check_cancelled(cancelled)
        yield
    finally:
        _cancel_context.reset(token)


def check_cancelled(cancelled: CancelCheck = None) -> None:
    inherited = _cancel_context.get()
    if ((cancelled is not None and cancelled())
            or (inherited is not None and inherited is not cancelled and inherited())):
        raise ComparisonCancelled("Comparison cancelled")


def normalize_intervals(
    networks: Iterable[IPNet],
    cancelled: CancelCheck = None,
) -> List[Interval]:
    """Sort once and merge nested, duplicate and adjacent networks."""
    raw: List[Interval] = []
    for i, network in enumerate(networks):
        if i % 1024 == 0:
            check_cancelled(cancelled)
        raw.append(
            (
                network.version,
                int(network.network_address),
                network_end(network),
            )
        )
    check_cancelled(cancelled)
    raw.sort()
    check_cancelled(cancelled)
    write = 0
    for i, row in enumerate(raw):
        if i % 1024 == 0:
            check_cancelled(cancelled)
        version, start, end = row
        if write and raw[write - 1][0] == version and start <= raw[write - 1][2] + 1:
            if end > raw[write - 1][2]:
                raw[write - 1] = (version, raw[write - 1][1], end)
        else:
            raw[write] = row
            write += 1
    del raw[write:]
    check_cancelled(cancelled)
    return raw


def _events(intervals: Iterable[Interval], bit: int) -> Iterator[Tuple[int, int, int]]:
    for version, start, end in intervals:
        yield version, start, bit
        # Python ints also represent the exclusive end of IPv6 ::/0 safely.
        yield version, end + 1, bit


def partition_sources(
    sources: Iterable[Iterable[Interval]],
    cancelled: CancelCheck = None,
) -> Iterator[Segment]:
    """O(P log K) boundary sweep, with O(K) heap space (normalized inputs)."""
    events = merge(*(_events(intervals, 1 << i) for i, intervals in enumerate(sources)))
    mask = 0
    previous = None
    pending = None
    for i, ((version, position), group) in enumerate(
        groupby(events, key=lambda event: event[:2])
    ):
        if i % 1024 == 0:
            check_cancelled(cancelled)
        if previous is not None and previous[0] == version and mask:
            start = previous[1]
            if start < position:
                segment = (version, start, position - 1, mask)
                if (
                    pending is not None
                    and pending[0] == version
                    and pending[2] + 1 == start
                    and pending[3] == mask
                ):
                    pending = (version, pending[1], position - 1, mask)
                else:
                    if pending is not None:
                        yield pending
                    pending = segment
        for _, _, bit in group:
            mask ^= bit
        previous = (version, position)
    check_cancelled(cancelled)
    if pending is not None:
        yield pending
