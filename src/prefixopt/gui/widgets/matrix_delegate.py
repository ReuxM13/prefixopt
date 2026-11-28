"""Selection marker without per-cell widgets or model text mutations."""
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from ..theme import MATRIX


class MatrixItemDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if index.column() == 0 and option.state & QStyle.State_Selected:
            painter.save()
            painter.fillRect(option.rect.x(), option.rect.y(), 3, option.rect.height(), QColor(MATRIX['border_focus']))
            painter.restore()
