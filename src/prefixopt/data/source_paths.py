"""Conservative API file-vs-text resolution; CIDRs/URLs are never file paths."""
import re
from pathlib import Path


def source_path(source):
    """Return an explicit/existing file path, None for free-form source text.

    Existing strings retain their historical precedence. Only unambiguous
    absolute/relative path syntax or a single known filename suffix counts as
    a missing file. Callers can always pass Path to remove all ambiguity.
    """
    if isinstance(source, Path):
        return source
    if not isinstance(source, str) or not source or any(c in source for c in '\n\r\t'):
        return None
    value = source.strip()
    if '://' in value:
        return None
    if len(value) < 4096:
        try:
            if Path(source).is_file():
                return Path(source)
        except OSError:
            pass
    explicit = (value.startswith(('/', './', '../', '~/', '\\\\'))
                or re.match(r'^[A-Za-z]:[\\/]', value))
    filename = (not any(c in value for c in ' ,;#=<>\x22\x27')
                and Path(value).suffix.lower() in ('.txt', '.csv', '.json', '.list', '.cidr'))
    return Path(value).expanduser() if explicit or filename else None
