"""Shared lexical boundaries for dirty-text import and viewport hints.

Consume complete endpoints/URLs before IP scanning: a bad mask or port must
not turn into a different valid host. URL paths, credentials and fragments
are not network sources. No DNS or network requests are made.
"""
import re
from urllib.parse import urlsplit

_V4 = r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}"
_LEFT = r"(?<![\w.:/%])"
_RIGHT = r"(?![\w:/%]|\.[\w.])"
_SUFFIX = r"[^\s,;#\]\)\}\x22\x27<>]+"
IPV4_TOKEN = re.compile(_LEFT + _V4 + r"(?:/" + _SUFFIX + r")?" + _RIGHT)
IPV6_TOKEN = re.compile(
    _LEFT + r"[0-9a-fA-F.]*:[0-9a-fA-F:.]+"
    r"(?:%[^\s,/;#\]\)\}\x22\x27<>]+)?(?:/" + _SUFFIX + r")?(?![\w.:/%])"
)
_URL = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s,;<>\x22\x27]+")
_BRACKET = re.compile(r"\[([^\[\]\s,;\x22\x27]+)\]([^\s,;#\]\)\}\x22\x27<>]*)")
_ENDPOINT = re.compile(_LEFT + r"(" + _V4 + r"):(" + _SUFFIX + r")")


def _sentence_period(token):
    return token[:-1] if token.endswith('.') and not token.endswith('..') else token


def _port_valid(value):
    digits = value.lstrip('0') or '0'
    return value.isascii() and value.isdigit() and len(digits) <= 5 and int(digits) <= 65535


def special_candidates(text):
    """Return (start, end, candidate) rows and same-length masked remainder.

    None candidates consume non-IP URLs without scanning their payload.
    Invalid endpoints remain whole candidates and are rejected by ipaddress.
    """
    rows = []

    def url(match):
        value = match.group().rstrip('.,)}')
        if value.endswith(']') and value.count(']') > value.count('['):
            value = value[:-1]
        candidate = None
        try:
            parsed = urlsplit(value)
            host = parsed.hostname
            # Accessing port validates numeric range and brackets as well.
            parsed.port
            if parsed.netloc.rsplit('@', 1)[-1].endswith(':'):
                raise ValueError('Empty URL port')
            if host and (':' in host or re.fullmatch(_V4, host)):
                candidate = host
        except ValueError:
            pass
        rows.append((match.start(), match.end(), candidate))
        return ' ' * len(match.group())

    remainder = _URL.sub(url, text) if '://' in text else text

    def bracket(match):
        body, tail = match.groups()
        if ':' not in body and '.' not in body:
            return match.group()
        candidate = body
        tail = _sentence_period(tail)
        if tail:
            if tail.startswith('/') and len(tail) > 1:
                candidate += tail
            elif not (tail.startswith(':') and _port_valid(tail[1:])):
                candidate = match.group()
        rows.append((match.start(), match.end(), candidate))
        return ' ' * len(match.group())

    remainder = _BRACKET.sub(bracket, remainder) if '[' in remainder else remainder

    def endpoint(match):
        host, port = match.groups()
        candidate = host if _port_valid(_sentence_period(port)) else match.group()
        rows.append((match.start(), match.end(), candidate))
        return ' ' * len(match.group())

    remainder = (_ENDPOINT.sub(endpoint, remainder)
                 if ':' in remainder and '.' in remainder else remainder)
    return rows, remainder


def iter_network_tokens(text):
    """Yield shared lexical spans, excluding # comments (not a validator)."""
    content = text.partition('#')[0]
    rows, remainder = special_candidates(content)
    for row in sorted(rows):
        if row[2] is not None:
            yield row
    yield from iter_plain_tokens(remainder)


def iter_plain_tokens(text):
    """Scan a remainder whose special spans/ranges have already been consumed."""
    for pattern in (IPV4_TOKEN, IPV6_TOKEN):
        for match in pattern.finditer(text):
            token = _sentence_period(match.group())
            if pattern is IPV6_TOKEN and token.split('/', 1)[0].split('%', 1)[0].count(':') < 2:
                continue
            yield match.start(), match.end(), token
