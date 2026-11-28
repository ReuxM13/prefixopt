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
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .detachable_manager import DetachableWidgetManager

# Maximum number of lines rendered in the widget. The full text is still
# available via get_text()/Save.
_PAGE_SIZE = 10_000
_PLACEHOLDER = "Results will appear here after running the operation."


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

        toolbar = QHBoxLayout()

        self.save_button = QPushButton("💾 Save...")
        self.cancel_save_button = QPushButton("Cancel save")
        self.cancel_save_button.hide()
        self.cancel_save_button.clicked.connect(self._cancel_save)
        self.copy_button = QPushButton("📋 Copy")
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
        toolbar.addStretch()
        toolbar.addWidget(self.line_count_label)
        toolbar.addWidget(self._detach_btn)

        self.output_edit = _ResultTextEdit()
        from ..typography import configure_text_document
        configure_text_document(self.output_edit)
        from .prefix_highlighter import PrefixHighlighter
        self._prefix_highlighter = PrefixHighlighter(self.output_edit)
        self.output_edit.setReadOnly(True)
        self.output_edit.setPlaceholderText(_PLACEHOLDER)

        group_layout.addLayout(toolbar)
        group_layout.addWidget(self.output_edit)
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

    def set_compact(self, compact: bool = True) -> None:
        """Compact action labels, preserving full-result export and Pop out."""
        if compact:
            self.save_button.setText("Save…")
            self.copy_button.setText("Copy")
            self.clear_button.setText("Clear")
            self.save_button.setToolTip("Save the full result, not just the preview")
            self.copy_button.setToolTip("Copy the full result, not just the preview")

    def set_export_allowed(self, allowed: bool) -> None:
        """Guard methods as well as buttons (including detached output)."""
        self._export_allowed = allowed
        self.output_edit.set_copy_allowed(allowed)
        self.save_button.setEnabled(allowed and self._save_worker is None)
        self.copy_button.setEnabled(allowed)

    def set_text(self, text: str, preserve_markup: bool = False) -> None:
        """Set the displayed result, paging when there are too many lines or items."""
        clean = text if preserve_markup else strip_rich_tags(text)
        self._full_text = clean

        self.preview_notice.clear()
        self.preview_notice.hide()
        lines = clean.splitlines()
        total = len(lines)

        if total > _PAGE_SIZE:
            # Show only the first page in the widget to stay responsive.
            preview = "\n".join(lines[:_PAGE_SIZE])
            notice = (
                f"\n\n--- Showing {_PAGE_SIZE:,} of {total:,} lines. "
                'Use "Save..." to export the full result. ---'
            )
            self.output_edit.setPlainText(preview)
            self.preview_notice.setText(notice.strip())
            self.preview_notice.show()
            self._update_line_count(total, label="Lines")
        elif total <= 1 and "," in clean:
            items = clean.strip().split(",")
            total_items = len(items)
            if total_items > _PAGE_SIZE:
                preview = ",".join(items[:_PAGE_SIZE])
                notice = (
                    f"\n\n--- Showing {_PAGE_SIZE:,} of {total_items:,} items. "
                    'Use "Save..." to export the full result. ---'
                )
                self.output_edit.setPlainText(preview)
                self.preview_notice.setText(notice.strip())
                self.preview_notice.show()
            else:
                self.output_edit.setPlainText(clean)
            self._update_line_count(total_items, label="Items")
        else:
            self.output_edit.setPlainText(clean)
            self._update_line_count(total, label="Lines")

    def set_html(self, html: str, full_text: Optional[str] = None) -> None:
        """Render HTML content (used by some rich reports)."""
        self.output_edit.setHtml(html)
        text = self.output_edit.toPlainText()
        self._full_text = text if full_text is None else full_text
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
        self.output_edit.clear()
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
                total = len(text.strip().split(","))
                label = "Items"
            else:
                total = len(text.splitlines()) if text else 0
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
        self.save_button.setText("Save…")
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
