"""Compatibility imports; implementation lives in application.comparison."""
from ..application.comparison_store import MEMORY_SEGMENTS
from ..application.comparison import (
    Cursor as Cursor,
    CoverageReport as CoverageReport,
    ComparisonFilter as ComparisonFilter,
    PrefixRow as PrefixRow,
    ComparisonPage as ComparisonPage,
    run_coverage as _run_coverage,
    iter_prefix_rows as iter_prefix_rows,
    read_page as read_page,
    export_csv as export_csv,
    CLIPBOARD_MAX_BYTES as CLIPBOARD_MAX_BYTES,
    PrefixClipboard as PrefixClipboard,
    iter_direction_prefixes as iter_direction_prefixes,
    prepare_prefix_clipboard as prepare_prefix_clipboard,
    export_direction_prefixes as export_direction_prefixes,
)


def run_coverage(sources, names, strict=False, cancelled=None, status=None,
                 memory_limit=MEMORY_SEGMENTS, directory=None):
    from ..application.sources import literal
    return _run_coverage([literal(source) for source in sources], names, strict,
                         cancelled, status, memory_limit, directory)
