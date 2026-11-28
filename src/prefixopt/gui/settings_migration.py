"""Non-destructive tab/settings migration across v6, v7/v8 and v9 layouts."""

TAB_KEYS = ("optimize", "filter", "merge", "intersect", "exclude", "stats", "check")
# Historical positional layouts must never be derived from the current order.
V8_TAB_KEYS = ("optimize", "filter", "merge", "intersect", "diff", "exclude", "stats", "check")
OLD_TAB_KEYS = ("optimize", "filter", "merge", "intersect", "diff", "exclude", "split", "stats", "check")


def migrate_list_settings(optimize, split, active_key):
    """Return a new optimize dict; do not overwrite already migrated choices."""
    state = dict(optimize) if isinstance(optimize, dict) else {}
    if "list_operation" in state:
        return state
    legacy = split if isinstance(split, dict) else {}
    try:
        mask = max(0, min(128, int(legacy.get("target_length", 24))))
    except (ValueError, TypeError, OverflowError):
        mask = 24
    state.update(list_operation="split" if active_key == "split" else "optimize",
                 split_ipv4=min(mask, 32), split_ipv6=mask if legacy else 64)
    if active_key == "split":
        state["mode_index"] = 0
        for old, new in (("keep_comments", "opt_keep_comments"),
                         ("append_comment", "opt_append_comment"),
                         ("keep_existing_comments", "opt_keep_existing_comments"),
                         ("output_format", "opt_format")):
            if old in legacy:
                state[new] = legacy[old]
        # Split previously processed both families, with non-strict parsing.
        state.update(opt_ipv4_only=False, opt_ipv6_only=False, opt_strict=False)
    return state


def restore_active_key(settings, old_index):
    """Keep stable keys; redirect removed Diff to the existing Intersect tab."""
    key = settings.value("main_window/current_tab_key")
    if key == "diff":
        return "intersect"
    if key in TAB_KEYS or key == "split":
        return key
    try:
        version = int(settings.value("main_window/tab_layout_version", 0))
    except (ValueError, TypeError, OverflowError):
        version = 0
    state = settings.value("tabs/optimize")
    layout = (TAB_KEYS if version >= 9 else V8_TAB_KEYS
              if isinstance(state, dict) and "list_operation" in state else OLD_TAB_KEYS)
    if isinstance(old_index, int) and 0 <= old_index < len(layout):
        key = layout[old_index]
        return "intersect" if key == "diff" else key
    return "optimize"
