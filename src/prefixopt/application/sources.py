"""One source adapter for paths, explicit text, streams and iterable inputs.

GUI wraps pasted text in TextSource so a filename-looking paste stays text.
API string path resolution remains conservative and backwards compatible.
"""
import io
from collections.abc import Iterable
from dataclasses import dataclass
from ipaddress import IPv4Network, IPv6Network
from pathlib import Path
from typing import Union

from ..core.operations.coverage import cancellation_scope
from ..data.file_reader import read_networks, read_prefixes_with_comments, read_stream, read_stream_with_comments
from ..data.source_paths import source_path


@dataclass(frozen=True)
class TextSource:
    text: str


InputSource = Union[str, Path, TextSource, Iterable]


def literal(source):
    """GUI adapter: pasted strings are never interpreted as filenames."""
    return TextSource(source) if isinstance(source, str) else source


def iter_cancelled(values, cancelled=None):
    """Scope each next(), never the suspended yield; close on early exit."""
    rows = iter(values)
    if cancelled is None:
        yield from rows
        return
    try:
        while True:
            try:
                with cancellation_scope(cancelled):
                    row = next(rows)
            except StopIteration:
                return
            yield row
    finally:
        close = getattr(rows, 'close', None)
        if close is not None:
            close()


def load_rows(source, comments=False, strict=False, cancelled=None):
    yield from iter_cancelled(_load_rows(source, comments, strict, cancelled), cancelled)


def _load_rows(source, comments, strict, cancelled):
    if isinstance(source, (IPv4Network, IPv6Network)):
        yield source, ''
        return
    if isinstance(source, TextSource):
        stream = io.StringIO(source.text)
    else:
        path = source_path(source)
        if path is not None:
            if comments:
                yield from read_prefixes_with_comments(path, strict=strict)
            else:
                yield from ((net, '') for net in read_networks(path, show_progress=False, strict=strict))
            return
        if isinstance(source, str):
            stream = io.StringIO(source)
        elif hasattr(source, 'read'):
            stream = source
        elif isinstance(source, Iterable) and not isinstance(source, (bytes, bytearray)):
            for item in source:
                yield from load_rows(item, comments, strict, cancelled)
            return
        else:
            raise ValueError(f'Unsupported input type: {type(source)}')
    if comments:
        yield from read_stream_with_comments(stream, strict=strict)
    else:
        yield from ((net, '') for net in read_stream(stream, strict=strict))


def load_networks(source: InputSource, strict=False, cancelled=None):
    for net, _ in load_rows(source, False, strict, cancelled):
        yield net


def load_comments(source: InputSource, strict=False, cancelled=None):
    yield from load_rows(source, True, strict, cancelled)


def exclusion_source(source):
    """Resolve a target path without applying the tolerant import grammar."""
    if isinstance(source, TextSource):
        return source.text
    if isinstance(source, (IPv4Network, IPv6Network)):
        return (source,)
    path = source_path(source)
    return path if path is not None else source
