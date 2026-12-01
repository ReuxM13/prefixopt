"""Compatibility imports; implementation lives in application.comparison_store."""
from ..application.comparison_store import (
    MEMORY_SEGMENTS as MEMORY_SEGMENTS,
    _live_stores as _live_stores,
    _registry_lock as _registry_lock,
    local_tempfile as local_tempfile,
    SegmentStore as SegmentStore,
    cleanup_stores as cleanup_stores,
    application_directory as application_directory,
)
