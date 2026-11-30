"""Chunked source buffer with shared, bounded-size pieces and delta Undo.

Normal edits copy at most boundary chunks, never the whole source. Undo owns
references to removed pieces. Full str assembly happens only for explicit
export/toPlainText, not cursor movement, scrolling or ordinary editing.
"""
from array import array
from bisect import bisect_left, bisect_right
from sys import getsizeof
from time import monotonic

UNDO_BYTES = 16 * 1024 * 1024
_CHUNK = 64 * 1024


def plain_text(text):
    return text.replace('\r\n', '\n').replace('\r', '\n').replace('\u2029', '\n').replace('\u2028', '\n').replace('\u00a0', ' ')


class _Piece:
    __slots__ = ('text', 'newlines')

    def __init__(self, text):
        self.text = text
        self.newlines = text.count('\n')


def _pieces(text):
    return tuple(_Piece(text[i:i + _CHUNK]) for i in range(0, len(text), _CHUNK))


def _coalesce(pieces):
    result = []
    for piece in pieces:
        if not piece.text:
            continue
        if result and len(result[-1].text) + len(piece.text) <= _CHUNK:
            result[-1] = _Piece(result[-1].text + piece.text)
        else:
            result.append(piece)
    return tuple(result)


class TextBuffer:
    def __init__(self, text=''):
        self._pieces = _pieces(text)
        self.undo_stack = []
        self.redo_stack = []
        self._undo_bytes = 0
        self._merge_time = 0
        self._index()

    @property
    def text(self):
        return ''.join(p.text for p in self._pieces)

    def __len__(self):
        return self._offsets[-1]

    def _index(self):
        self._offsets = array('Q', [0])
        self._newlines = array('Q', [0])
        for piece in self._pieces:
            self._offsets.append(self._offsets[-1] + len(piece.text))
            self._newlines.append(self._newlines[-1] + piece.newlines)
        self.lines = self._newlines[-1] + 1

    def _range(self, start, end):
        if start >= end:
            return
        index = max(0, bisect_right(self._offsets, start) - 1)
        while index < len(self._pieces) and self._offsets[index] < end:
            piece = self._pieces[index]
            left = max(0, start - self._offsets[index])
            right = min(len(piece.text), end - self._offsets[index])
            yield piece if left == 0 and right == len(piece.text) else _Piece(piece.text[left:right])
            index += 1

    def slice(self, start=0, end=None):
        start, end, _ = slice(start, end).indices(len(self))
        return ''.join(p.text for p in self._range(start, end))

    def char(self, pos):
        if pos < 0:
            pos += len(self)
        if not 0 <= pos < len(self):
            raise IndexError(pos)
        i = bisect_right(self._offsets, pos) - 1
        return self._pieces[i].text[pos - self._offsets[i]]

    def iter_chars(self, pos, forward=True):
        """Sequential navigation without a binary search for every character."""
        if forward:
            index = max(0, bisect_right(self._offsets, pos) - 1)
            for i in range(index, len(self._pieces)):
                start = max(0, pos - self._offsets[i])
                yield from self._pieces[i].text[start:]
        else:
            index = min(len(self._pieces) - 1, bisect_left(self._offsets, pos) - 1)
            for i in range(index, -1, -1):
                end = min(len(self._pieces[i].text), pos - self._offsets[i])
                yield from reversed(self._pieces[i].text[:end])

    def isspace(self):
        return bool(len(self)) and all(p.text.isspace() for p in self._pieces)

    def find(self, needle, start=0, end=None):
        start, end, _ = slice(start, end).indices(len(self))
        if not needle:
            return start if start <= end else -1
        if len(needle) > end - start:
            return -1
        tail = ''
        position = start
        for piece in self._range(start, end):
            text = tail + piece.text
            found = text.find(needle)
            if found >= 0:
                return position - len(tail) + found
            position += len(piece.text)
            tail = text[-(len(needle) - 1):] if len(needle) > 1 else ''
        return -1

    def rfind(self, needle, start=0, end=None):
        # Cursor/line paths use a single character; general reverse searches
        # are uncommon and retain the familiar str semantics.
        if len(needle) != 1:
            start, end, _ = slice(start, end).indices(len(self))
            found = self.slice(start, end).rfind(needle)
            return start + found if found >= 0 else -1
        start, end, _ = slice(start, end).indices(len(self))
        index = min(len(self._pieces) - 1, bisect_left(self._offsets, end) - 1)
        while index >= 0 and self._offsets[index + 1] > start:
            offset = self._offsets[index]
            found = self._pieces[index].text.rfind(needle, max(0, start - offset), min(end - offset, len(self._pieces[index].text)))
            if found >= 0:
                return offset + found
            index -= 1
        return -1

    def position(self, line):
        line = max(0, min(line, self.lines - 1))
        if not line:
            return 0
        index = bisect_left(self._newlines, line, 1) - 1
        remaining = line - self._newlines[index]
        text = self._pieces[index].text
        pos = 0
        for _ in range(remaining):
            pos = text.find('\n', pos) + 1
        return self._offsets[index] + pos

    def location(self, pos):
        pos = max(0, min(pos, len(self)))
        if not self._pieces:
            return 0, 0
        index = min(len(self._pieces) - 1, bisect_right(self._offsets, pos) - 1)
        line = self._newlines[index] + self._pieces[index].text.count('\n', 0, pos - self._offsets[index])
        return line, pos - self.rfind('\n', 0, pos) - 1

    @staticmethod
    def _cost(edit):
        return sum(getsizeof(p.text) for parts in edit[1:] for p in parts)

    @staticmethod
    def _length(parts):
        return sum(len(p.text) for p in parts)

    def _apply_parts(self, start, end, parts):
        self._pieces = _coalesce((*self._range(0, start), *parts, *self._range(end, len(self))))
        self._index()

    def replace(self, start, end, text, merge=False):
        removed = tuple(self._range(start, end))
        if end - start == len(text):
            pos = 0
            equal = True
            for piece in removed:
                if piece.text != text[pos:pos + len(piece.text)]:
                    equal = False
                    break
                pos += len(piece.text)
            if equal:
                return start + len(text)
        added = _pieces(text)
        edit = (start, removed, added)
        self.redo_stack.clear()
        now = monotonic()
        if (merge and self.undo_stack and now - self._merge_time < 1.0 and not removed and
                '\n' not in text and start == self.undo_stack[-1][0] + self._length(self.undo_stack[-1][2])):
            previous = self.undo_stack.pop()
            self._undo_bytes -= self._cost(previous)
            edit = (previous[0], previous[1], _coalesce((*previous[2], *added)))
        self._merge_time = now if merge else 0
        self.undo_stack.append(edit)
        self._undo_bytes += self._cost(edit)
        # Keep the newest edit even above the soft budget, preserving the
        # existing guarantee that a large paste/delete can be undone.
        while len(self.undo_stack) > 1 and self._undo_bytes > UNDO_BYTES:
            self._undo_bytes -= self._cost(self.undo_stack.pop(0))
        self._apply_parts(start, end, added)
        return start + len(text)

    def undo(self):
        self._merge_time = 0
        if not self.undo_stack:
            return None
        edit = self.undo_stack.pop()
        self._undo_bytes -= self._cost(edit)
        start, removed, added = edit
        self._apply_parts(start, start + self._length(added), removed)
        self.redo_stack.append(edit)
        return start + self._length(removed)

    def redo(self):
        self._merge_time = 0
        if not self.redo_stack:
            return None
        edit = self.redo_stack.pop()
        start, removed, added = edit
        self._apply_parts(start, start + self._length(removed), added)
        self.undo_stack.append(edit)
        self._undo_bytes += self._cost(edit)
        return start + self._length(added)
