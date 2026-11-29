"""
Output panel with Save/Copy/Clear actions and large-result paging.

Rich's console markup uses tags like ``[green]...[/green]``. Because results may
be rendered into a plain QTextEdit, those tags are stripped before display.
To keep the UI responsive on huge outputs, only the first ``_PAGE_SIZE`` lines
are rendered; the full text is retained in memory for Save/Copy.
"""

import re
from typing import Optional

from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QGroupBox,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .detachable_manager import DetachableWidgetManager
from .flow_layout import FlowLayout

# Maximum number of lines rendered in the widget. The full text is still
# available via get_text()/Save.
_PAGE_SIZE = 10_000
_PLACEHOLDER = "Results will appear here after running the operation."


_LINE_BREAK = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
_COMMA = re.compile(",")


def _line_count(text):
    if not text:
        return 0
    count = 0
    end = 0
    for match in _LINE_BREAK.finditer(text):
        count += 1
        end = match.end()
    return count + (end < len(text))


def _nth_separator(text, pattern, number):
    for index, match in enumerate(pattern.finditer(text), 1):
        if index == number:
            return match.start()
    return len(text)


def strip_rich_tags(text: str) -> str:
    """Remove Rich console markup tags (``[tag]`` / ``[/tag]``) from ``text``."""
    return re.sub(r"\[/?[a-zA-Z]+\]", "", text)


class _CopyGuard:
    """Protect native Copy/context-menu/drag paths, not just toolbar buttons."""
    copy_allowed = True

    def set_copy_allowed(self, allowed):
        self.copy_allowed = allowed
        self.setTextInteractionFlags(
            (Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard) if allowed else Qt.NoTextInteraction
        )
        if not allowed:
            cursor = self.textCursor()
            cursor.clearSelection()
            self.setTextCursor(cursor)

    def copy(self):
        if self.copy_allowed:
            super().copy()

    def keyPressEvent(self, event):
        if not self.copy_allowed and event.matches(QKeySequence.Copy):
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        if self.copy_allowed:
            super().contextMenuEvent(event)
        else:
            event.accept()

    def createMimeDataFromSelection(self):
        return super().createMimeDataFromSelection() if self.copy_allowed else QMimeData()


class _ResultTextEdit(_CopyGuard, QTextEdit):
    pass


class ResultTextBrowser(_CopyGuard, QTextBrowser):
    pass


class ResultPlainTextEdit(_CopyGuard, QPlainTextEdit):
    pass


class OutputPanel(QWidget):
    """Read-only text output panel with a toolbar and line counter."""

    def __init__(
        self,
        title: str = "Output",
        parent: Optional[QWidget] = None,
    ) -> None:
        """Initialise the component."""
        super().__init__(parent)
        self._title = title
        self._export_allowed = True
        # Full, untruncated text for copy/save operations.
        self._full_text: str = ""
        self._detach_btn: Optional[QPushButton] = None
        self._detach_manager: Optional[DetachableWidgetManager] = None
        self._save_worker = None
        self._init_ui()
        QApplication.instance().aboutToQuit.connect(self.shutdown_export)

    def _init_ui(self) -> None:
        """Construct and lay out the child widgets."""
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        group = QGroupBox(self._title)
        group_layout = QVBoxLayout(group)

        toolbar = FlowLayout()

        self.save_button = QPushButton("💾 Save...")
        self.cancel_save_button = QPushButton("Cancel save")
        self.cancel_save_button.hide()
        self.cancel_save_button.clicked.connect(self._cancel_save)
        self.copy_button = QPushButton("📋 Copy all")
        self.clear_button = QPushButton("🗑 Clear")
        # Clear is secondary, not a permanent red competitor to Run.
        self.line_count_label = QLabel("Lines: 0")

        self._detach_btn = QPushButton("↗ Pop out")
        self._detach_btn.setCheckable(False)

        self.save_button.clicked.connect(self._save_to_file)
        self.copy_button.clicked.connect(self._copy_to_clipboard)
        self.clear_button.clicked.connect(self.clear)

        toolbar.addWidget(self.save_button)
        toolbar.addWidget(self.cancel_save_button)
        toolbar.addWidget(self.copy_button)
        toolbar.addWidget(self.clear_button)
        toolbar.addWidget(self.line_count_label)
        toolbar.addWidget(self._detach_btn)

        # Plain lists use Qt's lighter plain-text layout. The rich editor is
        # created only by set_html (Stats); it is never needed by Split.
        self._editor_stack = QStackedWidget()
        self._plain_edit = self._make_editor(rich=False)
        self._rich_edit = None
        self.output_edit = self._plain_edit
        self._editor_stack.addWidget(self.output_edit)
        self._prefix_highlighter = self.output_edit.syntax_decorator
        self.output_edit.setPlaceholderText(_PLACEHOLDER)

        group_layout.addLayout(toolbar)
        group_layout.addWidget(self._editor_stack)
        self.preview_notice = QLabel()
        self.preview_notice.setWordWrap(True)
        self.preview_notice.setProperty("role", "description")
        self.preview_notice.hide()
        group_layout.addWidget(self.preview_notice)
        root.addWidget(group)

        self._detach_manager = DetachableWidgetManager(
            self, self._detach_btn
        )
        self._update_line_count(0)

    def _make_editor(self, rich):
        editor = _ResultTextEdit() if rich else ResultPlainTextEdit()
        from ..typography import configure_text_document
        from .prefix_highlighter import PrefixHighlighter
        configure_text_document(editor)
        PrefixHighlighter(editor)
        editor.setReadOnly(True)
        editor.setUndoRedoEnabled(False)
        editor.set_copy_allowed(self._export_allowed)
        return editor

    def _select_editor(self, rich=False):
        if rich and self._rich_edit is None:
            self._rich_edit = self._make_editor(rich=True)
            self._editor_stack.addWidget(self._rich_edit)
        editor = self._rich_edit if rich else self._plain_edit
        if editor is not self.output_edit:
            self.output_edit.clear()
            self.output_edit.setExtraSelections([])
            self.output_edit = editor
            self._prefix_highlighter = editor.syntax_decorator
            self._editor_stack.setCurrentWidget(editor)

    def set_compact(self, compact: bool = True) -> None:
        """Compact action labels, preserving full-result export and Pop out."""
        if compact:
            self.save_button.setText("Save all…")
            self.copy_button.setText("Copy all")
            self.clear_button.setText("Clear")
            self.save_button.setToolTip("Save ALL output, not just the preview")
            self.copy_button.setToolTip("Copy ALL output exactly, not just the preview (Ctrl+Shift+C)")

    def set_export_allowed(self, allowed: bool) -> None:
        """Guard methods as well as buttons (including detached output)."""
        self._export_allowed = allowed
        for editor in (self._plain_edit, self._rich_edit):
            if editor is not None:
                editor.set_copy_allowed(allowed)
        self.save_button.setEnabled(allowed and self._save_worker is None)
        self.copy_button.setEnabled(allowed)

    def set_text(self, text: str, preserve_markup: bool = False) -> None:
        """Set the displayed result, paging when there are too many lines or items."""
        self._select_editor()
        clean = text if preserve_markup else strip_rich_tags(text)
        self._full_text = clean

        self.preview_notice.clear()
        self.preview_notice.hide()
        total = _line_count(clean)
        if total > _PAGE_SIZE:
            cut = _nth_separator(clean, _LINE_BREAK, _PAGE_SIZE)
            self.output_edit.setPlainText(clean[:cut])
            self.preview_notice.setText(
                f"Showing {_PAGE_SIZE:,} of {total:,} lines. "
                "Copy all and Save all include the COMPLETE result."
            )
            self.preview_notice.show()
            self._update_line_count(total, label="Lines")
        elif total <= 1 and "," in clean:
            total_items = clean.count(",") + 1
            if total_items > _PAGE_SIZE:
                cut = _nth_separator(clean, _COMMA, _PAGE_SIZE)
                self.output_edit.setPlainText(clean[:cut])
                self.preview_notice.setText(
                    f"Showing {_PAGE_SIZE:,} of {total_items:,} items. "
                    "Copy all and Save all include the COMPLETE result."
                )
                self.preview_notice.show()
            else:
                self.output_edit.setPlainText(clean)
            self._update_line_count(total_items, label="Items")
        else:
            self.output_edit.setPlainText(clean)
            self._update_line_count(total, label="Lines")

    def set_html(self, html: str, full_text: Optional[str] = None) -> None:
        """Render HTML content (used by some rich reports)."""
        self._select_editor(rich=True)
        self.output_edit.setHtml(html)
        self._full_text = self.output_edit.toPlainText() if full_text is None else full_text
        self.preview_notice.clear()
        self.preview_notice.hide()
        self._update_line_count()

    def append_text(self, text: str) -> None:
        """Append text to the current output."""
        clean = strip_rich_tags(text)
        current = self._full_text
        combined = f"{current}\n{clean}" if current else clean
        self.set_text(combined)

    def get_text(self) -> str:
        """Return the full (untruncated) output text."""
        return self._full_text

    def clear(self) -> None:
        """Empty the output."""
        self._full_text = ""
        for editor in (self._plain_edit, self._rich_edit):
            if editor is not None:
                editor.clear()
                editor.setExtraSelections([])
        self.preview_notice.clear()
        self.preview_notice.hide()
        self._update_line_count(0)

    def _update_line_count(
        self, total: Optional[int] = None, label: str = "Lines"
    ) -> None:
        """Refresh the count label."""
        if total is None:
            text = self._full_text
            if text and "\n" not in text and "," in text:
                total = text.count(",") + 1
                label = "Items"
            else:
                total = _line_count(text)
        self.line_count_label.setText(f"{label}: {total:,}")

    def _copy_to_clipboard(self) -> None:
        """Copy the full output text to the system clipboard."""
        if self._export_allowed:
            QApplication.clipboard().setText(self._full_text)

    def _save_to_file(self) -> None:
        """Prompt for a path and write the full output there."""
        if not self._export_allowed:
            return
        if not self._full_text:
            QMessageBox.information(
                self,
                "Nothing to save",
                "There is no output to save.",
            )
            return

        file_name, _ = QFileDialog.getSaveFileName(self, "Save output")
        if not file_name or not self._export_allowed:
            return

        if self._save_worker is not None:
            return
        from ..comparison_worker import ComparisonThread
        from ..text_export import save_text
        worker = ComparisonThread(save_text, self._full_text, file_name, parent=self)
        worker.kwargs['cancelled'] = worker.is_cancelled
        self._save_worker = worker
        self.save_button.setEnabled(False)
        self.save_button.setText("Saving…")
        self.cancel_save_button.setText("Cancel save")
        self.cancel_save_button.show()
        worker.error.connect(self._save_error)
        worker.finished.connect(self._save_finished)
        worker.start()

    def _save_error(self, traceback_text):
        message = traceback_text.strip().splitlines()[-1]
        QMessageBox.warning(self, "Could not save output", message)

    def _save_finished(self):
        worker = self._save_worker
        self._save_worker = None
        self.save_button.setText("Save all…")
        self.cancel_save_button.hide()
        self.save_button.setEnabled(self._export_allowed)
        if worker is not None:
            worker.dispose()

    def _cancel_save(self):
        if self._save_worker is not None:
            self._save_worker.cancel()
            self.cancel_save_button.setText("Cancelling…")

    def shutdown_export(self):
        """Cancel/join before the window's QObject tree can be destroyed."""
        worker = self._save_worker
        if worker is not None:
            worker.cancel()
            worker.wait()
