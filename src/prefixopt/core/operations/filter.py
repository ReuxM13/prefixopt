"""Version-independent special-use policy; never silently leak partial ranges.

Private means exactly RFC1918/ULA. Reserved is the fixed special-use snapshot
below, not Python's changing is_private/is_reserved implementation and not a
live Internet routing/bogon feed. Records wholly inside a selected category
are dropped. A mixed record is rejected: use Exclude for exact hole punching.
"""
from bisect import bisect_left
from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network, collapse_addresses, ip_network
from typing import Iterable, Iterator, Union

from ..ip_utils import network_end

_CATEGORIES = (
    ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7'),
    ('127.0.0.0/8', '::1/128'),
    ('169.254.0.0/16', 'fe80::/10'),
    ('224.0.0.0/4', 'ff00::/8'),
    ('0.0.0.0/8', '100.64.0.0/10', '192.0.0.0/24', '192.0.2.0/24',
     '192.88.99.0/24', '198.18.0.0/15', '198.51.100.0/24', '203.0.113.0/24',
     '240.0.0.0/4', '::/8', '100::/8', '200::/7', '400::/6', '800::/5',
     '1000::/4', '2001::/23', '2001:db8::/32', '2002::/16', '3fff::/20',
     '4000::/3', '6000::/3', '8000::/3', 'a000::/3', 'c000::/3', 'e000::/4',
     'f000::/5', 'f800::/6', 'fe00::/9'),
    ('0.0.0.0/32', '::/128'),
)


@lru_cache(maxsize=64)
def _blocked(flags):
    networks = [ip_network(text) for enabled, group in zip(flags, _CATEGORIES)
                if enabled for text in group]
    result = {}
    for v in (4, 6):
        rows = [(int(n.network_address), int(n.broadcast_address))
                for n in collapse_addresses(n for n in networks if n.version == v)]
        result[v] = (rows, [end for _, end in rows])
    return result


def filter_special(
    networks: Iterable[Union[IPv4Network, IPv6Network]],
    exclude_private: bool = False,
    exclude_loopback: bool = False,
    exclude_link_local: bool = False,
    exclude_multicast: bool = False,
    exclude_reserved: bool = False,
    exclude_unspecified: bool = False,
) -> Iterator[Union[IPv4Network, IPv6Network]]:
    """Drop fully blocked rows; raise on mixed allowed/blocked address space.

    This remains a row filter, not subtraction. Default routes are explicitly
    dropped when exclude_unspecified is enabled, preserving the CLI policy.
    """
    blocked = _blocked((exclude_private, exclude_loopback, exclude_link_local,
                        exclude_multicast, exclude_reserved, exclude_unspecified))
    for network in networks:
        if exclude_unspecified and network.prefixlen == 0:
            continue
        rows, ends = blocked[network.version]
        start, end = int(network.network_address), network_end(network)
        index = bisect_left(ends, start)
        if index == len(rows) or rows[index][0] > end:
            yield network
        elif rows[index][0] <= start and rows[index][1] >= end:
            continue
        else:
            raise ValueError(
                f"{network} contains both allowed and excluded addresses. "
                "Filter does not split networks: use Exclude to subtract the selected ranges. "
                "No complete result was produced."
            )
