"""Fail-closed parsing for exclusion lists, independent of lenient import.

Clean IP/CIDR tokens, comma/semicolon/whitespace lists, IPv4 ranges and #
comments are supported. Unknown or malformed tokens are errors, not omissions.
"""
import io
import re
from ipaddress import IPv4Address, IPv4Network, IPv6Network, summarize_address_range
from pathlib import Path

from ..core.operations.coverage import check_cancelled
from .file_reader import MAX_FILE_SIZE_BYTES, MAX_LINE_COUNT, normalize_single_ip

_RANGE = r"(?:\d{1,3}\.){3}\d{1,3}\s*-\s*(?:\d{1,3}\.){3}\d{1,3}"
_TOKENS = re.compile(_RANGE + r"|[^\s,;]+")


def _read_lines(lines, strict, cancelled):
    for number, line in enumerate(lines, 1):
        check_cancelled(cancelled)
        if number > MAX_LINE_COUNT:
            raise ValueError("Exclusion list exceeds the line safety limit")
        content = line.lstrip('\ufeff').partition('#')[0].strip()
        if not content:
            continue
        if not content.strip(',; \t'):
            raise ValueError(f"Exclusion line {number}: expected an IP/CIDR or range")
        for match in _TOKENS.finditer(content):
            check_cancelled(cancelled)
            token = match.group()
            try:
                if re.fullmatch(_RANGE, token):
                    a, b = (IPv4Address(part.strip()) for part in token.split('-'))
                    yield from summarize_address_range(min(a, b), max(a, b))
                else:
                    net = normalize_single_ip(token, strict=strict)
                    if net is None:
                        raise ValueError(f"Invalid exclusion token: {token!r}")
                    yield net
            except ValueError as exc:
                raise ValueError(f"Exclusion line {number}: {exc}") from exc


def read_exclusions(source, strict=False, cancelled=None):
    """Yield validated exclusions; never skip unrecognized non-comment input."""
    check_cancelled(cancelled)
    if isinstance(source, Path):
        if source.stat().st_size > MAX_FILE_SIZE_BYTES:
            raise ValueError("Exclusion file exceeds the size safety limit")
        if source.suffix.lower() == '.json':
            from .json_reader import iter_json_prefix_values
            with source.open('rb') as stream:
                for value in iter_json_prefix_values(stream, source.name):
                    yield from _read_lines(io.StringIO(value), strict, cancelled)
        else:
            with source.open('r', encoding='utf-8') as stream:
                yield from _read_lines(stream, strict, cancelled)
    elif isinstance(source, str):
        yield from _read_lines(io.StringIO(source), strict, cancelled)
    else:
        try:
            iterator = iter(source)
        except TypeError as exc:
            raise ValueError("Unsupported exclusion source") from exc
        for item in iterator:
            check_cancelled(cancelled)
            if isinstance(item, (IPv4Network, IPv6Network)):
                yield item
            else:
                yield from read_exclusions(item, strict, cancelled)
