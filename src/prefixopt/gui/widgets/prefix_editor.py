"""Plain-text editor with a viewport-sized gutter and cursor/error hints."""
from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QPlainTextEdit, QWidget

from ..theme import MATRIX
from .virtual_text import VirtualTextMixin


class LineNumbers(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setMouseTracking(True)

    def paintEvent(self, event):
        self.editor.paint_line_numbers(event)

    def mouseMoveEvent(self, event):
        block = self.editor.firstVisibleBlock()
        while block.isValid():
            top = self.editor.blockBoundingGeometry(block).translated(self.editor.contentOffset()).top()
            height = self.editor.blockBoundingRect(block).height()
            if top > self.height():
                break
            if top <= event.position().y() < top + height:
                self.setToolTip(self.editor.block_hints.get(block.blockNumber(), ''))
                break
            block = block.next()
        super().mouseMoveEvent(event)


class PrefixEditor(VirtualTextMixin, QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_virtual_text()
        self.block_hints = {}
        self.error_blocks = set()
        self.search_match = None
        self.textChanged.connect(self.clear_search)
        self.gutter = LineNumbers(self)
        self.blockCountChanged.connect(self.update_gutter_width)
        self.updateRequest.connect(self.update_gutter)
        self.cursorPositionChanged.connect(self.gutter.update)
        self.update_gutter_width()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange and hasattr(self, "gutter"):
            self.update_gutter_width()
            rect = self.contentsRect()
            self.gutter.setGeometry(QRect(rect.left(), rect.top(), self.gutter_width(), rect.height()))
            self.gutter.update()

    def clear_search(self):
        self.search_match = None

    def gutter_width(self):
        return 18 + self.fontMetrics().horizontalAdvance('9') * len(str(max(1, self.blockCount())))

    def update_gutter_width(self, *args):
        self._large_geometry()

    def update_gutter(self, rect, dy):
        if dy:
            self.gutter.scroll(0, dy)
        else:
            self.gutter.update(0, rect.y(), self.gutter.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self.update_gutter_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        rect = self.contentsRect()
        self.gutter.setGeometry(QRect(rect.left(), rect.top(), self.gutter_width(), rect.height()))
        self._large_geometry()

    def paint_line_numbers(self, event):
        painter = QPainter(self.gutter)
        painter.fillRect(event.rect(), QColor(MATRIX['bg_group']))
        block = self.firstVisibleBlock()
        current = self.textCursor().blockNumber()
        count = 0
        while block.isValid() and count < 160:
            top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
            height = round(self.blockBoundingRect(block).height())
            if top > event.rect().bottom():
                break
            if block.isVisible() and top + height >= event.rect().top():
                number = block.blockNumber()
                if number == current and self.hasFocus():
                    painter.fillRect(0, top, 3, height, QColor(MATRIX['border_focus']))
                painter.setPen(QColor(MATRIX['text_muted']))
                painter.drawText(3, top, self.gutter.width() - 10, self.fontMetrics().height(),
                                 Qt.AlignRight, str(number + 1 + (self._page_line if self._buffer is not None else 0)))
                if number in self.error_blocks:
                    painter.setBrush(QColor(MATRIX['error']))
                    painter.setPen(Qt.NoPen)
                    painter.drawEllipse(3, top + 4, 5, 5)
            block = block.next()
            count += 1

    def keyPressEvent(self, event):
        from PySide6.QtGui import QKeySequence
        if event.matches(QKeySequence.Find):
            self.open_search()
            event.accept()
            return
        if self._large_key(event):
            event.accept()
            return
        super().keyPressEvent(event)

    def open_search(self):
        from PySide6.QtWidgets import (
            QDialog,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QPushButton,
            QVBoxLayout,
        )
        dialog = QDialog(self)
        dialog.setWindowTitle('Find literal text · Ctrl+F')
        layout = QVBoxLayout(dialog)
        entry = QLineEdit()
        entry.setPlaceholderText('IP, CIDR or comment text')
        status = QLabel('Search runs on Enter, not on every keystroke.')
        next_button = QPushButton('Find next')
        row = QHBoxLayout()
        row.addWidget(entry)
        row.addWidget(next_button)
        layout.addLayout(row)
        layout.addWidget(status)

        def find_next():
            from PySide6.QtGui import QTextCursor
            text = entry.text()
            if not text:
                return
            if self._buffer is not None:
                found = self.find_source(text)
                line, _ = self.source_location()
                status.setText('No match' if found < 0 else f'Match at line {line + 1:,}')
                return
            found = self.document().find(text, self.textCursor())
            if found.isNull():
                found = self.document().find(text)
            if found.isNull():
                status.setText('No match')
                self.search_match = None
            else:
                self.search_match = QTextCursor(found)
                caret = QTextCursor(found)
                caret.clearSelection()
                self.setTextCursor(caret)
                self.ensureCursorVisible()
                status.setText(f'Match at line {found.blockNumber() + 1:,}')
            self.viewport().update()
            highlighter = getattr(self, 'syntax_decorator', None)
            if highlighter:
                highlighter.refresh()
        next_button.clicked.connect(find_next)
        entry.returnPressed.connect(find_next)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.show()
        self._search_dialog = dialog
