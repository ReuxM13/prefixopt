"""Compatibility imports; implementation lives in application.merge_audit."""
from ..application.merge_audit import (
    MergeOrigin as MergeOrigin,
    MergeDuplicate as MergeDuplicate,
    MergeAudit as MergeAudit,
    _TrackedLines as _TrackedLines,
    MergeAuditBuilder as MergeAuditBuilder,
    duplicate_tsv_rows as duplicate_tsv_rows,
    MergeClipboard as MergeClipboard,
    prepare_duplicate_clipboard as prepare_duplicate_clipboard,
    export_merge_audit as export_merge_audit,
    _BREAKS as _BREAKS,
    _split_lines as _split_lines,
    PackedDuplicates as PackedDuplicates,
)
