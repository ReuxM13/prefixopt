"""
Counting IPs and computing summary statistics.

These functions are used by the ``stats`` command and the GUI stats tab. They
build on top of the core operations: to count *unique* addresses we first
optimise the list (sort -> remove nested -> aggregate) to avoid double counting
overlapping ranges.
"""

from collections import Counter
from ipaddress import IPv4Network, IPv6Network
from typing import Dict, Iterable, List, Tuple, Union

from .packed import PackedNetworks, process_packed, process_keys, network_key, key_network, key_size
from .operations.coverage import check_cancelled


def count_unique_ips(
    prefixes: Iterable[Union[IPv4Network, IPv6Network]],
) -> int:
    """Count the number of distinct IP addresses represented by ``prefixes``.

    Overlapping/nested ranges are collapsed first so each address is counted
    exactly once. Works for both IPv4 and IPv6.

    Args:
        prefixes: Arbitrary iterable of networks (may contain duplicates).

    Returns:
        Total number of unique IP addresses across all networks.
    """
    return count_total_ips_in_prefixes(process_packed(prefixes))


def count_total_ips_in_prefixes(
    prefixes: Iterable[Union[IPv4Network, IPv6Network]],
) -> int:
    """Sum of ``num_addresses`` without deduplication.

    Useful to report the raw address space referenced by a file *before*
    optimisation (can be larger than :func:`count_unique_ips` when overlaps
    exist).
    """
    if isinstance(prefixes, PackedNetworks):
        return sum(key_size(key) for key in prefixes.keys())
    total_ips = 0
    for network in prefixes:
        total_ips += 1 << (network.max_prefixlen - network.prefixlen)
    return total_ips


def get_prefix_statistics(
    prefixes: Iterable[Union[IPv4Network, IPv6Network]],
) -> Dict[str, Union[int, float]]:
    """Compute a bundle of statistics shown by the stats command/tab.

    Args:
        prefixes: Iterable of networks; materialisation is not required.

    Returns:
        Dictionary with keys:
            original_prefix_count      - rows in the input.
            optimized_prefix_count     - rows after sort/nest/aggregate.
            compression_ratio_percent  - how many rows were collapsed.
            original_total_ips         - sum of sizes before optimisation.
            unique_ips                 - unique address count.
            addresses_saved            - original_total_ips - unique_ips.
    """
    original_count = original_total_ips = 0

    def counted():
        nonlocal original_count, original_total_ips
        for net in prefixes:
            original_count += 1
            original_total_ips += 1 << (net.max_prefixlen - net.prefixlen)
            yield net

    optimized = process_packed(counted())
    return _statistics(original_count, original_total_ips, optimized)


def _statistics(original_count, original_total_ips, optimized):
    optimized_count = len(optimized)
    unique_ips = count_total_ips_in_prefixes(optimized)
    ratio = (original_count - optimized_count) / original_count * 100 if original_count else 0.0
    return {
        "original_prefix_count": original_count,
        "optimized_prefix_count": optimized_count,
        "compression_ratio_percent": round(ratio, 2),
        "original_total_ips": original_total_ips,
        "unique_ips": unique_ips,
        "addresses_saved": original_total_ips - unique_ips,
    }


def analyze_prefixes(prefixes):
    """Single-pass statistics, family counts and insertion-ordered duplicates."""
    counts = Counter()
    families = {4: 0, 6: 0}
    total = original_count = 0
    for i, net in enumerate(prefixes):
        if i % 1024 == 0:
            check_cancelled()
        counts[network_key(net)] += 1
        families[net.version] += 1
        original_count += 1
        total += 1 << (net.max_prefixlen - net.prefixlen)
    optimized = process_keys(counts)
    statistics = _statistics(original_count, total, optimized)
    duplicates = [(str(key_network(key)), count) for key, count in counts.items() if count > 1]
    return statistics, families, duplicates


def get_duplicate_prefixes(
    prefixes: Iterable[Union[IPv4Network, IPv6Network]],
) -> List[Tuple[str, int]]:
    """Return prefixes that appear more than once, with their occurrence count.

    Used by the stats report to highlight redundant rows. Output is a list of
    ``(prefix_string, count)`` sorted by insertion order via Counter.
    """
    counts = Counter(str(p) for p in prefixes)
    return [(prefix, count) for prefix, count in counts.items() if count > 1]
