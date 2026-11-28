"""Shared Matrix palette. Semantic warnings/errors are deliberately not green."""

MATRIX = {
    "bg": "#070b09", "bg_alt": "#0e1711", "bg_input": "#0a100d",
    "bg_group": "#0e1711", "bg_button": "#192e22",
    "bg_button_hover": "#23432f", "bg_button_pressed": "#2c533a",
    "bg_button_primary": "#67e995", "bg_button_primary_hover": "#8bffb2",
    "bg_button_primary_pressed": "#4cbd76", "bg_button_danger": "#732d35",
    "bg_button_danger_hover": "#8d3842", "border": "#466e54",
    "border_focus": "#8bffb2", "border_input_inset": "#466e54",
    "text": "#dce9df", "text_muted": "#90a896", "text_desc": "#a5bdad",
    "text_button": "#e3f4e9", "text_group_title": "#67e995",
    "scrollbar_bg": "#070b09", "scrollbar_handle": "#31523e",
    "scrollbar_handle_hover": "#49775a", "splitter": "#263f30",
    "splitter_hover": "#8bffb2", "splitter_pressed": "#2eac62",
    "progress_chunk": "#21864b", "progress_bg": "#0a100d",
    "tab_selected_bg": "#152b1d", "tab_bg": "#0e1711", "tab_hover_bg": "#1b3425",
    "tab_border": "#466e54", "statusbar_bg": "#070b09", "statusbar_border": "#466e54",
    "selection": "#214d32", "selection_text": "#f1fff5",
    "comment": "#90a896", "mask": "#67e995", "current_line": "#14281c",
    "warning_bg": "#513b13", "warning": "#ffd28c", "error": "#ffa8ae",
}


def apply_matrix_theme(app):
    """Apply to QApplication, including dialogs and detached windows."""
    from .app import _apply_dark_palette, _build_stylesheet
    from .typography import apply_typography
    apply_typography(app)
    _apply_dark_palette(app)
    app.setStyleSheet(_build_stylesheet(True))
    app.setProperty("prefixoptTheme", "matrix")
