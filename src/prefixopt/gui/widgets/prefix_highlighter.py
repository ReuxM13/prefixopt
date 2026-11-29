"""Viewport-only, non-mutating prefix syntax and local error decoration.

At most 160 visible blocks and 4096 characters/block are inspected per refresh.
No QTextDocument formatting, full-document scans or per-line widgets are used.
"""

from PySide6.QtCore import QEvent, QObject, QPoint, QTimer
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor, QTextFormat
from PySide6.QtWidgets import QTextEdit

from ...data.file_reader import normalize_single_ip
from ...data.text_tokens import iter_network_tokens
from ..theme import MATRIX


class PrefixHighlighter(QObject):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        editor.syntax_decorator = self
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self.refresh)
        editor.textChanged.connect(self.schedule)
        editor.cursorPositionChanged.connect(self.schedule)
        editor.verticalScrollBar().valueChanged.connect(self.schedule)
        editor.horizontalScrollBar().valueChanged.connect(self.schedule)
        editor.viewport().installEventFilter(self)
        self.last_blocks = 0
        self.schedule()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Show, QEvent.FocusIn, QEvent.FocusOut):
            self.schedule()
        return False

    def schedule(self, *args):
        self.timer.start()

    def refresh(self):
        editor = self.editor
        if not editor.isVisible():
            return
        selections = []
        hints = {}
        errors = set()
        # Current line is deliberately distinct from native text selection.
        if editor.hasFocus() and not editor.isReadOnly():
            line = QTextEdit.ExtraSelection()
            line.cursor = editor.textCursor()
            line.cursor.clearSelection()
            line.format.setBackground(QColor(MATRIX['current_line']))
            line.format.setProperty(QTextFormat.FullWidthSelection, True)
            selections.append(line)

        def decorate(block, start, length, color=None, error=False):
            selection = QTextEdit.ExtraSelection()
            cursor = QTextCursor(block)
            # Qt offsets are UTF-16, not Python Unicode code point indices.
            text = block.text()
            offset = len(text[:start].encode('utf-16-le')) // 2
            size = len(text[start:start + length].encode('utf-16-le')) // 2
            cursor.setPosition(block.position() + offset)
            cursor.setPosition(cursor.position() + size, QTextCursor.KeepAnchor)
            selection.cursor = cursor
            if color:
                selection.format.setForeground(QColor(color))
            if error:
                selection.format.setUnderlineStyle(QTextCharFormat.WaveUnderline)
                selection.format.setUnderlineColor(QColor(MATRIX['error']))
            selections.append(selection)

        block = editor.cursorForPosition(QPoint(0, 0)).block()
        # Keep the viewport boundary separate from character offsets yielded
        # by the token lexer; reusing it would stop after the first row once
        # the document's block number exceeds a token's length.
        last_visible_block = editor.cursorForPosition(
            QPoint(0, editor.viewport().height())
        ).block().blockNumber()
        inspected = 0
        while (block.isValid() and block.blockNumber() <= last_visible_block
               and inspected < 160 and len(selections) < 2000):
            text = block.text()[:4096]
            content, sep, comment = text.partition('#')
            if sep:
                decorate(block, len(content), len(comment) + 1, MATRIX['comment'])
            for token_start, token_end, token in iter_network_tokens(content):
                if len(selections) >= 1998:
                    break
                try:
                    network = normalize_single_ip(token, strict=False)
                    valid = network is not None
                    if valid and "/" in token and str(network) != token:
                        hints[block.blockNumber()] = f"Normalizes to {network} (Strict may reject host bits)"
                except ValueError:
                    valid = False
                if valid:
                    if '/' in token:
                        slash = content.find('/', token_start, token_end)
                        if slash >= 0:
                            decorate(block, slash, token_end - slash, MATRIX['mask'])
                else:
                    decorate(block, token_start, token_end - token_start, error=True)
                    errors.add(block.blockNumber())
                    hints[block.blockNumber()] = f"Invalid IP/CIDR: {token[:80]}"
            inspected += 1
            block = block.next()
        match = getattr(editor, "search_match", None)
        if match is not None and match.hasSelection():
            found = QTextEdit.ExtraSelection()
            found.cursor = match
            found.format.setBackground(QColor(MATRIX["warning"]))
            found.format.setForeground(QColor(MATRIX["bg"]))
            selections.append(found)
        editor.setExtraSelections(selections)
        if hasattr(editor, "block_hints"):
            editor.block_hints = hints
            editor.error_blocks = errors
            editor.gutter.update()
            parent = editor.parentWidget()
            while parent is not None:
                if hasattr(parent, "_update_cursor_hint"):
                    parent._update_cursor_hint()
                    break
                parent = parent.parentWidget()
        self.last_blocks = inspected
