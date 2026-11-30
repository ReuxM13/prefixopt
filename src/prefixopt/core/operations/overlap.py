"""
Find overlapping networks between (or within) prefix lists.

The overlap analysis powers the ``intersect`` command and the GUI's intersect
tab. There are two main entry points:

* :func:`find_two_list_overlaps` - sweep over two *sorted* lists
  that reports every pair of networks whose address ranges intersect.
* :func:`find_self_overlaps` - scan a single sorted list and report internal
  conflicts (a network covered by another in the same file).

:func:`classify_overlap_pair` then turns a raw pair into a structured
description (which side is the subnet vs supernet, and which source each came
from), while :func:`build_intersection_fragments` yields the concrete prefixes
that represent the shared address space.
"""

from heapq import heappop, heappush, merge
from typing import Dict, List, Set, Tuple

from ..ip_utils import IPNet, network_end, is_subnet_of


def find_two_list_overlaps(
    sorted_a: List[IPNet],
    sorted_b: List[IPNet],
    max_pairs: int = 1_000_000,
) -> List[Tuple[IPNet, IPNet]]:
    """Find every overlapping pair, including nested input networks.

    Both inputs must be sorted broadest-first (see :func:`sorter.sort_networks`).
    Sweep network starts in order and retain active ranges from both sources.
    Each new range overlaps every still-active range from the other source.
    An end-address heap expires ranges without assuming their ends are sorted
    (nested networks violate that assumption).

    For T = N + M inputs and K output pairs, time is O(T log T + K).
    Working memory is O(T), in addition to the O(K) returned pairs. Duplicate
    occurrences remain distinct, and IPv4 and IPv6 never overlap. If the
    configurable pair cap is exceeded, raise instead of returning a partial
    report or allocating an unbounded quadratic result.
    """
    if not isinstance(max_pairs, int) or max_pairs < 1:
        raise ValueError("Pair limit must be a positive integer")
    overlaps: List[Tuple[IPNet, IPNet]] = []
    active: List[Dict[int, IPNet]] = [{}, {}]
    ends: List[List[Tuple[int, int]]] = [[], []]
    family = None

    # Side and index make event keys unique without comparing IPNet objects.
    events_a = ((n.version, int(n.network_address), 0, i, n)
                for i, n in enumerate(sorted_a))
    events_b = ((n.version, int(n.network_address), 1, i, n)
                for i, n in enumerate(sorted_b))
    for version, start, side, index, network in merge(events_a, events_b):
        if version != family:
            active = [{}, {}]
            ends = [[], []]
            family = version
        for source in (0, 1):
            while ends[source] and ends[source][0][0] < start:
                _, expired = heappop(ends[source])
                del active[source][expired]
        for other in active[1 - side].values():
            if len(overlaps) >= max_pairs:
                raise ValueError("Too many overlap pairs for a pairwise report. Use the bounded GUI Intersect coverage matrix or deduplicate inputs.")
            overlaps.append((network, other) if side == 0 else (other, network))
        active[side][index] = network
        heappush(ends[side], (network_end(network), index))

    return overlaps


def find_self_overlaps(
    sorted_list: List[IPNet],
    max_pairs: int = 100_000,
) -> List[Tuple[IPNet, IPNet]]:
    """Find pairs of overlapping networks inside one sorted list.

    The outer loop walks each network; the inner loop only needs to examine
    following networks whose start is still within the current network's
    broadcast address, which keeps the average cost low on clean inputs.
    """
    overlaps: List[Tuple[IPNet, IPNet]] = []
    length = len(sorted_list)

    for i in range(length):
        net_i = sorted_list[i]
        end_i = network_end(net_i)

        for j in range(i + 1, length):
            net_j = sorted_list[j]

            # A new IP version can't overlap with the previous one.
            if net_i.version != net_j.version:
                break
            # Once we've passed net_i's end there can be no further overlap.
            if int(net_j.network_address) > end_i:
                break

            if len(overlaps) >= max_pairs:
                raise ValueError("Too many internal overlap pairs; use the bounded GUI summary.")
            overlaps.append((net_i, net_j))

    return overlaps


def classify_overlap_pair(
    net_a: IPNet,
    net_b: IPNet,
    name_a: str,
    name_b: str,
) -> Tuple[bool, IPNet, IPNet, str, str]:
    """Classify a raw overlap pair into (is_ident, subnet, supernet, src_sub, src_super).

    The returned tuple always identifies the *smaller* network as ``subnet``
    and the *larger* as ``supernet``, together with which source each came
    from. This lets callers render a uniform report without re-checking
    containment themselves.

    Args:
        net_a, net_b: The overlapping networks.
        name_a, name_b: Labels (typically file names) for each source.

    Returns:
        ``(is_identical, subnet, supernet, subnet_source, supernet_source)``.
    """
    if net_a.version != net_b.version:
        raise TypeError(f"{net_a} and {net_b} are not of the same version")
    if net_a == net_b:
        return True, net_a, net_b, name_a, name_b

    if is_subnet_of(net_a, net_b):
        return False, net_a, net_b, name_a, name_b

    if is_subnet_of(net_b, net_a):
        return False, net_b, net_a, name_b, name_a

    # Partial overlap (neither fully contains the other): return both as-is.
    return False, net_a, net_b, name_a, name_b


def build_intersection_fragments(
    exact_matches: Set[IPNet],
    raw_overlaps: List[Tuple[IPNet, IPNet]],
) -> List[IPNet]:
    """Collect the concrete fragments representing shared address space.

    Exact matches are included verbatim. For nested overlaps only the smaller
    (inner) network is added, because that is the fragment actually contained
    in both sources. Partial overlaps (where neither contains the other) are
    not represented here; callers render them separately.

    Args:
        exact_matches: Networks identical in both sources.
        raw_overlaps:  Pairs produced by :func:`find_two_list_overlaps`.

    Returns:
        A list of networks covering the exact intersections.
    """
    fragments: List[IPNet] = list(exact_matches)
    for net1, net2 in raw_overlaps:
        if net1 == net2:
            continue
        if net1.version != net2.version:
            raise TypeError(f"{net1} and {net2} are not of the same version")
        if is_subnet_of(net1, net2):
            fragments.append(net1)
        elif is_subnet_of(net2, net1):
            fragments.append(net2)
    return fragments
