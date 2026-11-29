"""
QApplication bootstrap for the desktop GUI.

Responsibilities: apply the dark/light stylesheet, set application metadata,
create the :class:`MainWindow`, wire up global keyboard shortcuts and run the
Qt event loop. The :func:`run_gui` function is called by the ``prefixopt gui``
CLI command.
"""


import logging
import sys

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from .icons import configure_app_icon, set_windows_app_id
from .main_window import MainWindow
from .theme import MATRIX, apply_matrix_theme
from .typography import BODY_PT, font_style

logger = logging.getLogger("prefixopt.gui.app")


def _apply_dark_palette(app: QApplication) -> None:
    app.setStyle("Fusion")

    palette = QPalette()
    roles = {
        "Window": "bg", "WindowText": "text", "Base": "bg_input",
        "AlternateBase": "bg_alt", "ToolTipBase": "bg_group", "ToolTipText": "text",
        "Text": "text", "Button": "bg_button", "ButtonText": "text_button",
        "BrightText": "error", "Link": "border_focus", "LinkVisited": "text_group_title",
        "Highlight": "selection", "HighlightedText": "selection_text",
        "PlaceholderText": "text_muted", "Light": "border", "Mid": "border",
        "Dark": "bg", "Shadow": "bg",
    }
    for role, token in roles.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(MATRIX[token]))
    for role in ("WindowText", "Text", "ButtonText", "PlaceholderText"):
        palette.setColor(QPalette.Disabled, getattr(QPalette.ColorRole, role), QColor(MATRIX["text_muted"]))
    app.setPalette(palette)


def _build_stylesheet(dark: bool = True) -> str:
    # The old argument is accepted for callers; Matrix is the sole supported theme.
    c = MATRIX

    return f"""
        * {{
            {font_style()}
        }}

        QMainWindow {{
            background-color: {c["bg"]};
        }}

        QWidget:disabled {{ color: {c["text_muted"]}; }}
        QLabel:disabled, QCheckBox:disabled, QRadioButton:disabled {{ color: {c["text_muted"]}; }}
        QToolButton {{
            color: {c["text"]}; background: {c["bg_button"]};
            border: 1px solid {c["border"]}; border-radius: 4px; padding: 4px 8px;
        }}
        QToolButton:hover {{ background: {c["bg_button_hover"]}; }}
        QToolButton:checked {{ background: {c["tab_selected_bg"]}; border-color: {c["border_focus"]}; }}
        QPushButton:focus, QToolButton:focus, QComboBox:focus, QCheckBox:focus, QRadioButton:focus {{
            outline: 2px solid {c["border_focus"]};
        }}
        QAbstractItemView {{
            background-color: {c["bg_input"]}; alternate-background-color: {c["bg_alt"]};
            color: {c["text"]}; selection-background-color: {c.get("selection", c["border_focus"])};
            selection-color: #ffffff;
        }}
        QTableView::item:hover:!selected {{ background-color: #15271c; }}
        QTableView:focus {{ border: 2px solid {c["border_focus"]}; }}
        QToolTip {{
            background: {c["bg_group"]}; color: {c["text"]}; border: 1px solid {c["border"]}; padding: 6px;
        }}

        QCheckBox::indicator, QRadioButton::indicator {{
            background: {c["bg_input"]}; border: 1px solid {c["text_muted"]}; border-radius: 3px;
        }}
        QRadioButton::indicator {{ border-radius: 8px; }}
        QCheckBox::indicator:checked {{
            background: {c["bg_button_primary"]}; border-color: {c["border_focus"]};
            image: url(:/prefixopt/ui/check.svg);
        }}
        QRadioButton::indicator:checked {{
            background: {c["bg_button_primary"]}; border-color: {c["border_focus"]};
            image: url(:/prefixopt/ui/dot.svg);
        }}
        QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
            background: {c["bg_alt"]}; border-color: {c["border"]};
        }}
        QComboBox::down-arrow {{ image: url(:/prefixopt/ui/chevron-down.svg); width: 12px; height: 12px; }}
        QSpinBox {{ padding-right: 24px; }}
        QSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 20px; border-left: 1px solid {c["border"]}; }}
        QSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 20px; border-left: 1px solid {c["border"]}; }}
        QSpinBox::up-arrow {{ image: url(:/prefixopt/ui/chevron-up.svg); width: 11px; height: 11px; }}
        QSpinBox::down-arrow {{ image: url(:/prefixopt/ui/chevron-down.svg); width: 11px; height: 11px; }}
        QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {c["bg_button_hover"]}; }}

        /* --- Statusbar --- */

        QStatusBar {{
            background-color: {c["statusbar_bg"]};
            border-top: 1px solid {c["statusbar_border"]};
            color: {c["text_muted"]};
            font-size: {BODY_PT}pt;
            padding: 2px 8px;
        }}

        /* --- Tabs --- */

        QTabWidget::pane {{
            border: 1px solid {c["tab_border"]};
            border-top: 2px solid {c["border_focus"]};
            background-color: {c["bg"]};
        }}

        QTabBar::tab {{
            background-color: {c["tab_bg"]};
            color: {c["text_muted"]};
            border: 1px solid {c["tab_border"]};
            border-bottom: none;
            padding: 6px 16px;
            margin-right: 2px;
            border-top-left-radius: 4px;
            border-top-right-radius: 4px;
        }}

        QTabBar::tab:selected {{
            background-color: {c["tab_selected_bg"]};
            color: {c["text"]};
            border-bottom: 2px solid {c["border_focus"]};
        }}

        QTabBar::tab:hover:!selected {{
            background-color: {c["tab_hover_bg"]};
            color: {c["text"]};
        }}

        /* --- Group boxes --- */

        QGroupBox {{
            background-color: {c["bg_group"]};
            border: 1px solid {c["border"]};
            border-radius: 6px;
            margin-top: 8px;
            padding: 12px 8px 8px 8px;
            font-weight: bold;
        }}

        QGroupBox::title {{
            subcontrol-origin: margin;
            subcontrol-position: top left;
            padding: 2px 8px;
            color: {c["text_group_title"]};
            font-size: {BODY_PT}pt;
            font-weight: bold;
        }}

        /* --- Description labels --- */

        QLabel[role="description"] {{
            color: {c["text_desc"]};
            font-size: {BODY_PT}pt;
            padding: 0 0 4px 0;
        }}

        /* --- Inputs with inset --- */

        QLineEdit, QPlainTextEdit, QTextEdit {{
            background-color: {c["bg_input"]};
            color: {c["text"]};
            border: 1px solid {c["border"]};
            border-top: 1px solid {c["border_input_inset"]};
            border-left: 1px solid {c["border_input_inset"]};
            border-radius: 4px;
            padding: 4px 6px;
            selection-background-color: {c.get("selection", c["border_focus"])};
            selection-color: {c.get("selection_text", "#ffffff")};
        }}

        QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{
            border: 1px solid {c["border_focus"]};
        }}

        QLineEdit[readOnly="true"] {{
            background-color: {c["bg_alt"]};
        }}

        /* --- Buttons --- */

        QPushButton {{
            background-color: {c["bg_button"]};
            color: {c["text_button"]};
            border: 1px solid {c["border"]};
            border-radius: 4px;
            padding: 5px 14px;
            min-width: 60px;
        }}

        QPushButton:hover {{
            background-color: {c["bg_button_hover"]};
        }}

        QPushButton:pressed {{
            background-color: {c["bg_button_pressed"]};
        }}

        QPushButton:disabled {{
            color: {c["text_muted"]};
        }}

        QPushButton[primary="true"] {{
            color: #07140c;
            background-color: {c["bg_button_primary"]};
            border: none;
            font-weight: bold;
            font-size: {BODY_PT}pt;
            padding: 7px 24px;
            min-height: 28px;
        }}

        QPushButton[primary="true"]:hover {{
            background-color: {c["bg_button_primary_hover"]};
        }}

        QPushButton[primary="true"]:pressed {{
            background-color: {c["bg_button_primary_pressed"]};
        }}

        QPushButton[danger="true"] {{
            background-color: {c["bg_button_danger"]};
            color: #ffffff;
            border: none;
        }}

        QPushButton[danger="true"]:hover {{
            background-color: {c["bg_button_danger_hover"]};
        }}

        QPushButton[primary="true"]:disabled, QToolButton:disabled {{
            background-color: {c["bg_alt"]}; color: {c["text_muted"]};
            border: 1px solid {c["border"]};
        }}

        /* --- Checkboxes & Radio --- */

        QCheckBox, QRadioButton {{
            color: {c["text"]};
            spacing: 6px;
        }}

        QCheckBox::indicator, QRadioButton::indicator {{
            width: 16px;
            height: 16px;
        }}

        /* --- ComboBox --- */

        QComboBox {{
            background-color: {c["bg_input"]};
            color: {c["text"]};
            border: 1px solid {c["border"]};
            border-radius: 4px;
            padding: 4px 8px;
            min-width: 80px;
        }}

        QComboBox:hover {{
            border: 1px solid {c["border_focus"]};
        }}

        QComboBox::drop-down {{
            border: none;
            width: 20px;
        }}

        QComboBox QAbstractItemView {{
            background-color: {c["bg_input"]};
            color: {c["text"]};
            border: 1px solid {c["border"]};
            selection-background-color: {c.get("selection", c["border_focus"])};
            selection-color: {c.get("selection_text", "#ffffff")};
            selection-color: #ffffff;
        }}

        /* --- SpinBox --- */

        QSpinBox {{
            background-color: {c["bg_input"]};
            color: {c["text"]};
            border: 1px solid {c["border"]};
            border-radius: 4px;
            padding: 4px 24px 4px 8px;
        }}

        QSpinBox:focus {{
            border: 1px solid {c["border_focus"]};
        }}

        QLabel[operationState="Ready"], QLabel[operationState="Running"] {{ color: {c['border_focus']}; }}
        QLabel[operationState="Stale"], QLabel[operationState="Cancelled"] {{ color: {c['warning']}; }}
        QLabel[operationState="Error"] {{ color: {c['error']}; }}
        QLabel[operationState] {{ border: 1px solid {c['border']}; border-radius: 4px; padding: 3px 7px; font-weight: bold; }}
        QLabel[statusTone="error"] {{ color: {c.get("error", "#b91c1c")}; font-weight: bold; }}
        QLabel[statusTone="warning"] {{ color: {c.get("warning", "#865800")}; }}

        /* --- Labels --- */

        QLabel {{
            color: {c["text"]};
        }}

        /* --- Table --- */

        QTableWidget, QTableView {{
            background-color: {c["bg_input"]};
            color: {c["text"]};
            border: 1px solid {c["border"]};
            gridline-color: {c["border"]};
        }}

        QHeaderView::section {{
            background-color: {c["bg_group"]};
            color: {c["text"]};
            border: 1px solid {c["border"]};
            padding: 4px;
            font-weight: bold;
        }}

        /* --- Splitter --- */

        QSplitter::handle {{
            background: {c["splitter"]};
            border-radius: 2px;
        }}

        QSplitter::handle:vertical {{
            height: 6px;
            image: none;
        }}

        QSplitter::handle:horizontal {{
            width: 6px;
        }}

        QSplitter::handle:hover {{
            background: {c["splitter_hover"]};
        }}

        QSplitter::handle:pressed {{
            background: {c["splitter_pressed"]};
        }}

        /* --- Progress bar --- */

        QProgressBar {{
            background-color: {c["progress_bg"]};
            border: 1px solid {c["border"]};
            border-radius: 4px;
            text-align: center;
            color: {c["text"]};
            height: 18px;
        }}

        QProgressBar::chunk {{
            background-color: {c["progress_chunk"]};
            border-radius: 3px;
        }}

        /* --- Scrollbar --- */

        QScrollBar:vertical {{
            background: {c["scrollbar_bg"]};
            width: 10px;
            margin: 0;
        }}

        QScrollBar::handle:vertical {{
            background: {c["scrollbar_handle"]};
            min-height: 30px;
            border-radius: 5px;
        }}

        QScrollBar::handle:vertical:hover {{
            background: {c["scrollbar_handle_hover"]};
        }}

        QScrollBar::add-line:vertical,
        QScrollBar::sub-line:vertical {{
            height: 0;
        }}

        QScrollBar:horizontal {{
            background: {c["scrollbar_bg"]};
            height: 10px;
            margin: 0;
        }}

        QScrollBar::handle:horizontal {{
            background: {c["scrollbar_handle"]};
            min-width: 30px;
            border-radius: 5px;
        }}

        QScrollBar::handle:horizontal:hover {{
            background: {c["scrollbar_handle_hover"]};
        }}

        QScrollBar::add-line:horizontal,
        QScrollBar::sub-line:horizontal {{
            width: 0;
        }}

        /* --- Scroll area --- */

        QScrollArea {{
            border: none;
            background-color: transparent;
        }}

        /* --- Menu --- */

        QMenu {{
            background-color: {c["bg_input"]};
            color: {c["text"]};
            border: 1px solid {c["border"]};
            padding: 4px;
        }}

        QMenu::item:selected {{
            background-color: {c.get("selection", c["border_focus"])};
            color: #ffffff;
        }}
    """


def run_gui() -> None:
    """Create the QApplication, main window and start the event loop."""
    if sys.version_info < (3, 10):
        raise RuntimeError("GUI requires Python 3.10 or newer; CLI/core support Python 3.9.")
    from . import _setup_logging
    _setup_logging()
    set_windows_app_id()

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("prefixopt")
    app.setOrganizationName("prefixopt")

    app_icon = configure_app_icon(app)

    apply_matrix_theme(app)
    logger.info("GUI started (theme=matrix)")

    window = MainWindow()

    window.setWindowIcon(app_icon)

    window.show()
    try:
        app.exec()
    finally:
        # Includes reports whose result signal was queued when the app closed.
        from .comparison_store import cleanup_stores
        cleanup_stores()

    logger.info("GUI closed")