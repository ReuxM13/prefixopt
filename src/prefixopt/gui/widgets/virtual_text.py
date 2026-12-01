"""Large-source view: a bounded Qt document over a compact RAM buffer.

Normal inputs retain the native editor. Large paste is intercepted *before*
Qt constructs a block per source line. Copy/cut/find/selection use global
positions, never a truncated preview. No temporary source files are used.
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QInputMethodEvent, QKeySequence, QTextCursor
from PySide6.QtWidgets import QApplication, QMenu, QScrollBar

from .text_buffer import TextBuffer, plain_text

LARGE_LINES = 20_000
LARGE_CHARS = 1_000_000
VIEW_LINES = 200
VIEW_CHARS = 64 * 1024


def _large(text):
    return len(text) > LARGE_CHARS or text.count('\n') >= LARGE_LINES


def _qt_pos(text, position):
    return len(text[:position].encode('utf-16-le')) // 2


def _py_pos(text, position):
    return len(text.encode('utf-16-le')[:position * 2].decode('utf-16-le', errors='ignore'))


class VirtualTextMixin:
    def _init_virtual_text(self):
        self._buffer = None
        self._loading_view = False
        self._page_start = 0
        self._page_line = 0
        self._page_snapshot = ''
        self._anchor = self._position = 0
        self._column_line = -1
        self._column_offset = 0
        self._long_line = False
        self._column_scroll = QScrollBar(Qt.Horizontal, self)
        self._column_scroll.hide()
        self._column_scroll.setToolTip('Long line: scroll through the COMPLETE line. Copy/Save always include the complete source.')
        self._column_scroll.valueChanged.connect(self._scroll_column)
        self._native_scroll = super().verticalScrollBar()
        self._source_scroll = QScrollBar(Qt.Vertical, self)
        self._source_scroll.hide()
        self._source_scroll.valueChanged.connect(self._scroll_source)
        self._native_scroll.valueChanged.connect(self._scroll_native)
        self.textChanged.connect(self._capture_edit)
        self.cursorPositionChanged.connect(self._capture_cursor)
        self.selectionChanged.connect(self._capture_cursor)

    def toPlainText(self):
        return self._buffer.text if self._buffer is not None else super().toPlainText()

    def blockCount(self):
        return self._buffer.lines if self._buffer is not None else super().blockCount()

    def source_location(self):
        if self._buffer is not None:
            return self._buffer.location(self._position)
        cursor = self.textCursor()
        return cursor.blockNumber(), cursor.positionInBlock()

    def has_source_text(self):
        if self._buffer is not None:
            return bool(len(self._buffer) and not self._buffer.isspace())
        return not self.document().isEmpty() and not super().toPlainText().isspace()

    def setPlainText(self, text):
        text = plain_text(text)
        if _large(text):
            self._buffer = TextBuffer(text)
            self._anchor = self._position = 0
            self._column_offset = 0
            self._column_line = -1
            self._render(0)
            self.textChanged.emit()
        else:
            self._buffer = None
            self._source_scroll.hide()
            self._column_scroll.hide()
            self._long_line = False
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.setUndoRedoEnabled(True)
            super().setPlainText(text)
        self._large_geometry()

    def clear(self):
        # Explicit reset is intentionally stronger than Delete: drops the
        # complete compact Undo/Redo history as well as the source.
        self.setPlainText('')
        self.block_hints.clear()
        self.error_blocks.clear()
        self.setExtraSelections([])

    def verticalScrollBar(self):
        if getattr(self, '_buffer', None) is not None:
            return self._source_scroll
        return super().verticalScrollBar()

    def _large_geometry(self):
        if not hasattr(self, '_source_scroll'):
            return
        width = self._source_scroll.sizeHint().width() if self._buffer is not None else 0
        height = self._column_scroll.sizeHint().height() if self._buffer is not None and self._long_line else 0
        self.setViewportMargins(self.gutter_width(), 0, width, height)
        self._column_scroll.setVisible(bool(height))
        if height:
            rect = self.contentsRect()
            self._column_scroll.setGeometry(self.gutter_width(), rect.bottom() - height + 1,
                                            max(0, rect.width() - self.gutter_width() - width), height)
            self._column_scroll.raise_()
        if width:
            rect = self.contentsRect()
            self._source_scroll.setGeometry(rect.right() - width + 1, rect.top(), width, rect.height())
            self._source_scroll.show()
            self._source_scroll.raise_()
            self._set_source_range()

    def _visible_lines(self):
        return max(1, self.viewport().height() // max(1, self.fontMetrics().lineSpacing()))

    def _set_source_range(self):
        if self._buffer is not None:
            blocked = self._source_scroll.blockSignals(True)
            # A character-bounded page can contain fewer rows than the
            # viewport. Keep following physical lines scroll-reachable even
            # when the entire source has fewer rows than the screen.
            rendered = self._page_snapshot.count('\n') + 1
            visible = min(self._visible_lines(), rendered)
            self._source_scroll.setRange(0, max(0, self._buffer.lines - visible))
            self._source_scroll.setPageStep(self._visible_lines())
            self._source_scroll.blockSignals(blocked)

    def _render(self, line):
        if self._buffer is None:
            return
        line = max(0, min(line, self._buffer.lines - 1))
        start = self._buffer.position(line)
        end = (self._buffer.position(line + VIEW_LINES) if line + VIEW_LINES < self._buffer.lines
               else len(self._buffer))
        physical_end = self._buffer.find('\n', start)
        if physical_end < 0:
            physical_end = len(self._buffer)
        self._long_line = physical_end - start > VIEW_CHARS
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff if self._long_line else Qt.ScrollBarAsNeeded)
        if self._long_line:
            if self._column_line != line:
                self._column_offset = 0
            self._column_line = line
            maximum = max(0, physical_end - start - VIEW_CHARS)
            self._column_offset = max(0, min(self._column_offset, maximum))
            blocked_column = self._column_scroll.blockSignals(True)
            self._column_scroll.setRange(0, maximum)
            self._column_scroll.setPageStep(VIEW_CHARS // 2)
            self._column_scroll.setSingleStep(80)
            self._column_scroll.setValue(self._column_offset)
            self._column_scroll.blockSignals(blocked_column)
            start += self._column_offset
            end = min(physical_end, start + VIEW_CHARS)
        elif end - start > VIEW_CHARS:
            # Stop on a complete row when possible; giant rows have their own
            # horizontal source window instead of an unbounded Qt block.
            cut = self._buffer.rfind('\n', start, start + VIEW_CHARS)
            end = cut + 1 if cut >= start else min(end, start + VIEW_CHARS)
        page = self._buffer.slice(start, end)
        blocked = self.blockSignals(True)
        self._loading_view = True
        try:
            self.setUndoRedoEnabled(False)
            self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            super().setPlainText(page)
            self._page_start, self._page_line, self._page_snapshot = start, line, page
            cursor = self.textCursor()
            cursor.setPosition(_qt_pos(page, max(0, min(len(page), self._anchor - start))))
            cursor.setPosition(_qt_pos(page, max(0, min(len(page), self._position - start))), QTextCursor.KeepAnchor)
            super().setTextCursor(cursor)
            self._native_scroll.setValue(0)
            self._set_source_range()
            previous = self._source_scroll.blockSignals(True)
            self._source_scroll.setValue(line)
            self._source_scroll.blockSignals(previous)
        finally:
            self._loading_view = False
            self.blockSignals(blocked)
        self._large_geometry()
        self.gutter.update()
        self.viewport().update()
        decorator = getattr(self, 'syntax_decorator', None)
        if decorator:
            decorator.schedule()

    def _scroll_column(self, column):
        if self._buffer is not None and not self._loading_view:
            self._column_offset = column
            self._render(self._column_line)

    def _scroll_source(self, line):
        if not self._loading_view and self._buffer is not None:
            self._render(line)

    def _scroll_native(self, value):
        if self._buffer is not None and not self._loading_view and value:
            self._source_scroll.setValue(self._source_scroll.value() + value)

    def _capture_cursor(self):
        if self._buffer is None or self._loading_view:
            return
        cursor = self.textCursor()
        self._position = self._page_start + _py_pos(self._page_snapshot, cursor.position())
        self._anchor = self._page_start + _py_pos(self._page_snapshot, cursor.anchor())

    def _capture_edit(self):
        if self._buffer is None or self._loading_view:
            return
        new = super().toPlainText()
        old = self._page_snapshot
        first = 0
        while first < min(len(old), len(new)) and old[first] == new[first]:
            first += 1
        tail = 0
        while tail < min(len(old), len(new)) - first and old[-tail - 1] == new[-tail - 1]:
            tail += 1
        end_old = len(old) - tail
        end_new = len(new) - tail
        self._buffer.replace(self._page_start + first, self._page_start + end_old, new[first:end_new])
        self._page_snapshot = new
        self._capture_cursor()
        self._set_source_range()

    def _goto(self, position, select=False):
        self._position = max(0, min(position, len(self._buffer)))
        if not select:
            self._anchor = self._position
        line, _ = self._buffer.location(self._position)
        top = self._source_scroll.value()
        if not top <= line < top + self._visible_lines():
            top = max(0, line - self._visible_lines() // 2)
        # Keep the global caret reachable even beyond the character window.
        line_start = self._buffer.position(line)
        line_end = self._buffer.find('\n', line_start)
        if line_end < 0:
            line_end = len(self._buffer)
        if line_end - line_start > VIEW_CHARS:
            top = line
            column = self._position - line_start
            if self._column_line != line or not self._column_offset <= column <= self._column_offset + VIEW_CHARS:
                self._column_line = line
                self._column_offset = max(0, column - VIEW_CHARS // 2)
        elif not (self._page_start <= self._position <= self._page_start + len(self._page_snapshot)):
            top = line
        self._render(top)
        self._loading_view = True
        try:
            self.cursorPositionChanged.emit()
        finally:
            self._loading_view = False

    def _ime_offset(self, position, units):
        # Input method replacement coordinates use UTF-16, TextBuffer uses
        # Python code points. Slice only the required neighbourhood.
        if units < 0:
            start = max(0, position + units)
            text = self._buffer.slice(start, position)
            encoded = text.encode('utf-16-le')
            keep = max(0, len(encoded) // 2 + units)
            return start + _py_pos(text, keep)
        text = self._buffer.slice(position, min(len(self._buffer), position + units))
        return position + _py_pos(text, units)

    def inputMethodEvent(self, event):
        if self._buffer is None:
            return super().inputMethodEvent(event)
        if self.isReadOnly():
            event.ignore()
            return
        commit = event.commitString()
        if commit or event.replacementLength():
            start, end = sorted((self._position, self._anchor))
            # Qt removes the selection first; replacement offsets are relative
            # to the resulting insertion point. Keep this one Undo transaction.
            removed = end - start

            def relative(units):
                if units < 0:
                    return self._ime_offset(start, units)
                return self._ime_offset(end, units) - removed

            replacement_start = relative(event.replacementStart())
            replacement_end = relative(event.replacementStart() + event.replacementLength())
            left = min(start, replacement_start)
            right = max(end, replacement_end + (removed if replacement_end > start else 0))
            local = self._buffer.slice(left, start) + self._buffer.slice(end, right)
            a, b = replacement_start - left, replacement_end - left
            commit = plain_text(commit)
            self._buffer.replace(left, right, local[:a] + commit + local[b:])
            if replacement_end <= start:
                position = start + len(commit) - (replacement_end - replacement_start)
            elif replacement_start <= start:
                position = replacement_start + len(commit)
            else:
                position = start
            self._goto(position)
            self.textChanged.emit()
        # Preedit belongs to Qt's transient layout, never to the source buffer
        # or undo stack. Ignore local cursor notifications during composition.
        preedit = QInputMethodEvent(event.preeditString(), event.attributes())
        self._loading_view = True
        try:
            super().inputMethodEvent(preedit)
        finally:
            self._loading_view = False
        event.accept()

    def _replace_source_selection(self, text, merge=False):
        start, end = sorted((self._position, self._anchor))
        pos = self._buffer.replace(start, end, plain_text(text), merge=merge)
        self._goto(pos)
        self.textChanged.emit()

    def selectAll(self):
        if self._buffer is None:
            return super().selectAll()
        self._anchor, self._position = 0, len(self._buffer)
        self._render(self._source_scroll.value())
        self._loading_view = True
        try:
            self.selectionChanged.emit()
        finally:
            self._loading_view = False

    def copy(self):
        if self._buffer is None:
            return super().copy()
        start, end = sorted((self._position, self._anchor))
        if start != end:
            QApplication.clipboard().setText(self._buffer.slice(start, end))

    def cut(self):
        if self._buffer is None:
            return super().cut()
        if not self.isReadOnly():
            self.copy()
            self._replace_source_selection('')

    def paste(self):
        if not self.isReadOnly():
            self.insertFromMimeData(QApplication.clipboard().mimeData())

    def insertFromMimeData(self, source):
        if not self.isReadOnly() and source.hasText():
            self.insertPlainText(plain_text(source.text()))

    def insertPlainText(self, text):
        # Programmatic insertPlainText remains legal on read-only widgets;
        # only user-facing paste is gated by insertFromMimeData.
        text = plain_text(text)
        if self._buffer is not None:
            self._replace_source_selection(text)
            return
        old = super().toPlainText()
        if (_large(text) or len(old) + len(text) > LARGE_CHARS or
                old.count('\n') + text.count('\n') >= LARGE_LINES):
            cursor = self.textCursor()
            start = _py_pos(old, cursor.selectionStart())
            end = _py_pos(old, cursor.selectionEnd())
            self._buffer = TextBuffer(old)
            self._anchor, self._position = start, end
            self._replace_source_selection(text)
        else:
            super().insertPlainText(text)

    def appendPlainText(self, text):
        if self._buffer is None:
            old = super().toPlainText()
            if not (_large(text) or len(old) + len(text) + 1 > LARGE_CHARS or
                    old.count('\n') + text.count('\n') + 1 >= LARGE_LINES):
                return super().appendPlainText(text)
            self._buffer = TextBuffer(old)
        self._goto(len(self._buffer))
        self._replace_source_selection(('\n' if len(self._buffer) else '') + text)

    def undo(self):
        if self.isReadOnly():
            return
        if self._buffer is None:
            return super().undo()
        pos = self._buffer.undo()
        if pos is not None:
            self._goto(pos); self.textChanged.emit()

    def redo(self):
        if self.isReadOnly():
            return
        if self._buffer is None:
            return super().redo()
        pos = self._buffer.redo()
        if pos is not None:
            self._goto(pos); self.textChanged.emit()

    def _large_key(self, event):
        if self._buffer is None:
            return False
        for sequence, action in ((QKeySequence.SelectAll, self.selectAll), (QKeySequence.Copy, self.copy),
                                 (QKeySequence.Cut, self.cut), (QKeySequence.Paste, self.paste),
                                 (QKeySequence.Undo, self.undo), (QKeySequence.Redo, self.redo)):
            if event.matches(sequence):
                action(); return True
        key = event.key()
        if key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End, Qt.Key_PageUp, Qt.Key_PageDown):
            self._buffer._merge_time = 0
        shift = bool(event.modifiers() & Qt.ShiftModifier)
        ctrl = bool(event.modifiers() & (Qt.ControlModifier | Qt.MetaModifier))
        pos = self._position
        line, column = self._buffer.location(pos)
        if key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown):
            delta = (-1 if key in (Qt.Key_Up, Qt.Key_PageUp) else 1)
            if key in (Qt.Key_PageUp, Qt.Key_PageDown):
                delta *= self._visible_lines()
            target = max(0, min(line + delta, self._buffer.lines - 1))
            start = self._buffer.position(target)
            end = self._buffer.find('\n', start)
            self._goto(min(start + column, len(self._buffer) if end < 0 else end), shift)
        elif key in (Qt.Key_Home, Qt.Key_End):
            if ctrl:
                target = 0 if key == Qt.Key_Home else len(self._buffer)
            elif key == Qt.Key_Home:
                target = self._buffer.position(line)
            else:
                target = self._buffer.find('\n', pos)
                if target < 0:target = len(self._buffer)
            self._goto(target, shift)
        elif key in (Qt.Key_Left, Qt.Key_Right) and ctrl:
            self._goto(self._word_position(pos, key == Qt.Key_Right), shift)
        elif key in (Qt.Key_Left, Qt.Key_Right):
            if self._anchor != pos and not shift:
                self._goto(min(pos, self._anchor) if key == Qt.Key_Left else max(pos, self._anchor))
            else:
                self._goto(pos + (-1 if key == Qt.Key_Left else 1), shift)
        elif key in (Qt.Key_Backspace, Qt.Key_Delete) and not self.isReadOnly():
            if self._anchor == pos:
                if ctrl:
                    self._anchor = self._word_position(pos, key == Qt.Key_Delete)
                else:
                    self._anchor = max(0, pos - 1) if key == Qt.Key_Backspace else min(len(self._buffer), pos + 1)
            self._replace_source_selection('')
        elif key in (Qt.Key_Return, Qt.Key_Enter) and not self.isReadOnly():
            self._replace_source_selection('\n')
        elif event.text() and not ctrl and not self.isReadOnly():
            self._replace_source_selection(event.text(), merge=True)
        else:
            return False
        return True

    def _word_position(self, pos, forward):
        def kind(char):
            return 0 if char.isspace() else 1 if char.isalnum() or char == '_' else 2
        category = None
        phase = 'same' if forward else 'spaces'
        for char in self._buffer.iter_chars(pos, forward):
            value = kind(char)
            if forward:
                if category is None:
                    category = value
                if phase == 'same' and value == category:
                    pos += 1
                    continue
                phase = 'spaces'
                if value == 0:
                    pos += 1
                    continue
                break
            if phase == 'spaces' and value == 0:
                pos -= 1
                continue
            phase = 'same'
            if category is None:
                category = value
            if value != category:
                break
            pos -= 1
        return pos

    def mousePressEvent(self, event):
        if self._buffer is not None and event.button() == Qt.LeftButton:
            local = self.cursorForPosition(event.position().toPoint())
            pos = self._page_start + _py_pos(self._page_snapshot, local.position())
            self._goto(pos, bool(event.modifiers() & Qt.ShiftModifier))
            self._dragging_source = True
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._buffer is not None and getattr(self, '_dragging_source', False):
            local = self.cursorForPosition(event.position().toPoint())
            pos = self._page_start + _py_pos(self._page_snapshot, local.position())
            self._goto(pos, select=True)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._dragging_source = False
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if self._buffer is not None and not (event.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier)):
            self._source_scroll.setValue(self._source_scroll.value() - event.angleDelta().y() // 120 * 3)
            event.accept()
        else:
            super().wheelEvent(event)

    def contextMenuEvent(self, event):
        if self._buffer is None:
            return super().contextMenuEvent(event)
        menu = QMenu(self)
        for title, action in (('Undo', self.undo), ('Redo', self.redo), ('Cut', self.cut),
                              ('Copy', self.copy), ('Paste', self.paste), ('Select all', self.selectAll)):
            item = menu.addAction(title)
            item.triggered.connect(action)
            if self.isReadOnly() and title in ('Undo','Redo','Cut','Paste'):
                item.setEnabled(False)
        menu.exec(event.globalPos())

    def find_source(self, needle):
        if self._buffer is None:
            return None
        text = self._buffer
        found = text.find(needle, max(self._position, self._anchor))
        if found < 0:
            found = text.find(needle)
        if found >= 0:
            self._anchor = found
            self._goto(found + len(needle), select=True)
        return found
