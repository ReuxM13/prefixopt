"""
UI-independent formatting: write rows to a stream, or build GUI text.

GUI, CLI and API share the same list/CSV/comment/newline contract. The CLI
uses write_output and never builds a redundant GUI formatted_text string.
"""

from io import StringIO
from typing import Iterable, Optional, Tuple

from ..core.ip_utils import IPNet
from ..core.operations.coverage import check_cancelled


def format_prefixes(
    prefixes: Iterable[IPNet],
    fmt: str = "list",
    commented: Optional[Iterable[Tuple[IPNet, str]]] = None,
) -> str:
    """Render a list of networks (or network/comment pairs) to plain text.

    Args:
        prefixes: Networks to render when ``commented`` is not supplied.
        fmt:      ``"list"`` (one per line) or ``"csv"`` (comma-separated).
        commented: When provided, renders these ``(network, comment)`` pairs
                   instead of ``prefixes``; CSV is rejected in that mode.

    Returns:
        The rendered text, always terminated with a trailing newline.
    """
    with StringIO() as stream:
        write_prefixes(stream, prefixes, fmt, commented)
        return stream.getvalue()


def write_prefixes(stream, prefixes, fmt="list", commented=None):
    """Single formatter for GUI text, CLI staging and programmatic writers."""
    from .operations import validate_format
    validate_format(fmt, commented is not None)
    source = iter(commented if commented is not None else prefixes)
    separator = "," if fmt == "csv" else "\n"
    count = 0
    try:
        for index, item in enumerate(source):
            if index % 1024 == 0:
                check_cancelled()
            if index:
                stream.write(separator)
            if commented is not None:
                net, comment = item
                stream.write(str(net))
                if comment:
                    stream.write(" " + comment)
            else:
                stream.write(str(item))
            count += 1
        stream.write("\n")
        check_cancelled()
        return count
    finally:
        close = getattr(source, 'close', None)
        if close is not None:
            close()


def write_output(stream, output, fmt="list"):
    return write_prefixes(stream, [] if output.commented else output.rows, fmt,
                          output.rows if output.commented else None)


def format_output(output, fmt="list"):
    with StringIO() as stream:
        write_output(stream, output, fmt)
        return stream.getvalue()


def format_statistics(result):
    """Complete plain report for copy/save; the HTML preview may be bounded."""
    lines = ["Prefix List Statistics"]
    for label, name in (("Original prefix count", "original_prefix_count"),
                        ("Optimized prefix count", "optimized_prefix_count"),
                        ("Compression ratio (%)", "compression_ratio_percent"),
                        ("Original total IPs", "original_total_ips"),
                        ("Unique IPs", "unique_ips"), ("Addresses saved", "addresses_saved"),
                        ("IPv4 prefixes", "ipv4_count"), ("IPv6 prefixes", "ipv6_count")):
        lines.append(f"{label}: {getattr(result, name):,}")
    lines.append(f"Duplicate prefixes: {len(result.duplicates):,}")
    lines.extend(f"{prefix}\t{count}" for prefix, count in result.duplicates)
    return "\n".join(lines) + "\n"
