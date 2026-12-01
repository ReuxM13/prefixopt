"""Shared validation for operation options; run before consuming input."""


def validate_families(ipv4_only=False, ipv6_only=False):
    if ipv4_only and ipv6_only:
        raise ValueError("Choose IPv4 only OR IPv6 only, not both")
