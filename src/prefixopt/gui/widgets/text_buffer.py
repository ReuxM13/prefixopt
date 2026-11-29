"""Compact in-memory source text; sparse line index and bounded delta undo.

No file I/O. Qt only receives a small movable window of a large source.
Offsets are Python character offsets; the view converts Qt's UTF-16 offsets.
"""
import re
from array import array
from bisect import bisect_right
from sys import getsizeof
from time import monotonic

_INDEX_BLOCK = 128
_BLOCKS = re.compile('\n')
UNDO_BYTES = 16 * 1024 * 1024


def plain_text(text):
    # Match QTextDocument.toPlainText's paragraph/line separator convention.
    return text.replace('\r\n', '\n').replace('\r', '\n').replace('\u2029', '\n').replace('\u2028', '\n').replace('\u00a0', ' ')


class TextBuffer:
    def __init__(self, text=''):
        self.text = text
        self.undo_stack = []
        self.redo_stack = []
        self._undo_bytes = 0
        self._merge_time = 0
        self._index()

    def _index(self):
        self.starts = array('Q', [0])
        self.starts.extend(m.end() for i, m in enumerate(_BLOCKS.finditer(self.text), 1) if i % _INDEX_BLOCK == 0)
        self.lines = self.text.count('\n') + 1

    def position(self, line):
        line = max(0, min(line, self.lines - 1))
        group, rest = divmod(line, _INDEX_BLOCK)
        pos = self.starts[group]
        for _ in range(rest):
            pos = self.text.find('\n', pos) + 1
        return pos

    def location(self, pos):
        pos = max(0, min(pos, len(self.text)))
        group = bisect_right(self.starts, pos) - 1
        start = self.starts[group]
        line = group * _INDEX_BLOCK + self.text.count('\n', start, pos)
        beginning = self.text.rfind('\n', start, pos) + 1
        if beginning == 0:
            beginning = start
        return line, pos - beginning

    @staticmethod
    def _cost(edit):
        return getsizeof(edit[1]) + getsizeof(edit[2])

    def replace(self, start, end, text, merge=False):
        removed = self.text[start:end]
        if removed == text:
            return start + len(text)
        edit = (start, removed, text)
        self.redo_stack.clear()
        now = monotonic()
        if (merge and self.undo_stack and now - self._merge_time < 1.0 and not removed and
                '\n' not in text and start == self.undo_stack[-1][0] + len(self.undo_stack[-1][2])):
            previous = self.undo_stack.pop()
            self._undo_bytes -= self._cost(previous)
            edit = (previous[0], previous[1], previous[2] + text)
        self._merge_time = now if merge else 0
        cost = self._cost(edit)
        self.undo_stack.append(edit)
        self._undo_bytes += cost
        # Keep the latest edit even when it alone exceeds the budget: a
        # large paste/Delete must not silently lose its Undo operation.
        while len(self.undo_stack) > 1 and self._undo_bytes > UNDO_BYTES:
            self._undo_bytes -= self._cost(self.undo_stack.pop(0))
        self._apply(start, end, text)
        return start + len(text)

    def _apply(self, start, end, text):
        unchanged_lines = '\n' not in text and self.text.find('\n', start, end) < 0
        self.text = self.text[:start] + text + self.text[end:]
        if unchanged_lines:
            delta = len(text) - (end - start)
            self.starts = array('Q', (p + delta if p > start else p for p in self.starts))
        else:
            self._index()

    def undo(self):
        self._merge_time = 0
        if not self.undo_stack:
            return None
        edit = self.undo_stack.pop()
        self._undo_bytes -= self._cost(edit)
        start, removed, added = edit
        self._apply(start, start + len(added), removed)
        self.redo_stack.append(edit)
        return start + len(removed)

    def redo(self):
        self._merge_time = 0
        if not self.redo_stack:
            return None
        edit = self.redo_stack.pop()
        start, removed, added = edit
        self._apply(start, start + len(removed), added)
        self.undo_stack.append(edit)
        self._undo_bytes += self._cost(edit)
        return start + len(added)
