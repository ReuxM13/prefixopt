"""One native-font policy for widgets, editors, tables and HTML reports.

Tahoma is shipped with the target Windows environment. Verdana is a local
fallback, not a downloaded font. Qt uses the platform substitute if neither
is installed (for example in headless Linux tests). Symbols may still use
OS glyph fallback; never bundle or fetch fonts at runtime.
"""
from PySide6.QtGui import QFont

FONT_FAMILIES = ("Tahoma", "Verdana")
BODY_PT = 10
SECTION_PT = 11
TITLE_PT = 12


def gui_font():
    """Use regular weight; keep native hinting, antialiasing and DPI scaling."""
    font = QFont()
    font.setFamilies(list(FONT_FAMILIES))
    font.setPointSize(BODY_PT)
    font.setWeight(QFont.Weight.Normal)
    font.setItalic(False)
    return font


def font_style(size=BODY_PT, bold=False):
    """Shared CSS/QSS declaration; no Light/Thin or unrelated editor fonts."""
    return (f"font-family: {', '.join(FONT_FAMILIES)}; font-size: {size}pt; "
            f"font-weight: {'bold' if bold else 'normal'};")


def apply_typography(app):
    app.setFont(gui_font())


def configure_text_document(editor):
    """Default rich-text/pre/code typography without touching document content."""
    document = editor.document()
    document.setDefaultFont(gui_font())
    document.setDefaultStyleSheet(
        "body, p, td, li, pre, code { " + font_style() + " }\n"
        "th, h1, h2, h3, h4 { " + font_style(SECTION_PT, bold=True) + " }\n"
    )
