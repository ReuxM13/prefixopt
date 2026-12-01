"""
Central processing pipeline for prefix lists.

``process_prefixes`` is the orchestrator used by most CLI/GUI operations. It
chains a configurable sequence of stages (filter -> sort -> remove nested ->
aggregate) over an iterable of networks.

Design notes:
    * Filtering and version selection are done lazily via generators so that
      small operations don't pay to materialise huge inputs.
    * Global stages retain compact keys, not the complete graph of IPNetwork
      objects. They are deferred until actually requested.
    * The function returns an *iterable* (sometimes a generator, sometimes a compact
      sequence) - callers that need to reuse the result should wrap it in list().
"""

from typing import Iterable

from .ip_utils import IPNet
from .validation import validate_families

from .operations import filter_special as filter_special_op
from .packed import process_packed


def process_prefixes(
    networks: Iterable[IPNet],
    sort: bool = True,
    remove_nested: bool = True,
    aggregate: bool = True,
    ipv4_only: bool = False,
    ipv6_only: bool = False,
    exclude_private: bool = False,
    exclude_loopback: bool = False,
    exclude_link_local: bool = False,
    exclude_multicast: bool = False,
    exclude_reserved: bool = False,
    exclude_unspecified: bool = False,
    bogons: bool = False,
) -> Iterable[IPNet]:
    """Run a chain of prefix-processing stages.

    Args:
        networks:           Input networks.
        sort:               Sort broadest-first (required by later stages).
        remove_nested:      Drop subnets covered by an already-present parent.
        aggregate:          Merge adjacent CIDRs into supernets where possible.
        ipv4_only:          Keep only IPv4 networks.
        ipv6_only:          Keep only IPv6 networks.
        exclude_private:    Drop RFC1918 / ULA space.
        exclude_loopback:   Drop loopback networks.
        exclude_link_local: Drop link-local networks.
        exclude_multicast:  Drop multicast networks.
        exclude_reserved:   Drop IETF-reserved networks.
        exclude_unspecified:Drop 0.0.0.0/:: and default routes (prefixlen 0).
        bogons:             Shortcut that enables every ``exclude_*`` flag.

    Returns:
        An iterable of processed networks.
    """
    validate_families(ipv4_only, ipv6_only)
    current_data: Iterable[IPNet] = networks

    # ---- Stage 1: streaming filters (no full materialisation needed) ----

    # Invalid combinations are rejected before consuming any input.
    if ipv4_only:
        current_data = (n for n in current_data if n.version == 4)
    elif ipv6_only:
        current_data = (n for n in current_data if n.version == 6)

    # The "bogons" shortcut simply turns on every special-range filter.
    if bogons:
        exclude_private = exclude_loopback = exclude_link_local = (
            exclude_multicast
        ) = exclude_reserved = exclude_unspecified = True

    if any(
        [
            exclude_private,
            exclude_loopback,
            exclude_link_local,
            exclude_multicast,
            exclude_reserved,
            exclude_unspecified,
        ]
    ):
        current_data = filter_special_op(
            current_data,
            exclude_private=exclude_private,
            exclude_loopback=exclude_loopback,
            exclude_link_local=exclude_link_local,
            exclude_multicast=exclude_multicast,
            exclude_reserved=exclude_reserved,
            exclude_unspecified=exclude_unspecified,
        )

    # Global stages own compact numeric buffers. The return value remains a
    # re-iterable of stdlib networks; public API wrappers materialize lists.
    if sort or remove_nested or aggregate:
        return process_packed(current_data, remove_nested=remove_nested, aggregate=aggregate)
    return current_data
