"""
The rows of a list that drops down: 28 high, with a tick at the one that is
chosen, its picture (an icon, a strip of colours), its name, and in small what
it is for. What cannot be chosen is greyed. ``ui.popups`` gives them to every
QComboBox; a list of one's own takes :class:`ListRows` as its delegate.
"""

from math import ceil

from PyQt5.QtCore import QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QFontMetrics, QFontMetricsF, QIcon, QPainter, QPen
from PyQt5.QtWidgets import QComboBox, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from .icons import draw_icon
from .styles import FONT_CAPTION, RADIUS_S, SPACE_M, SPACE_S, SPACE_XS, text_font, theme_manager

ROW, HEADING, RULE = 28, 26, 9  # pixels: a row, a heading over some, a line between them
MARK = 16  # of a tick or an icon, SPACE_S from the row's edge and from the word
NOTE_ROLE = Qt.UserRole + 71  # a few words on what an entry is for
SHOWN_ROLE = Qt.UserRole + 72  # what is read for an entry, where its text is a name that the program has for it
KIND_ROLE = Qt.AccessibleDescriptionRole  # Qt's for "separator" (QComboBox.insertSeparator), ours for "heading"


def width_of(text, font):
    """The pixels that ``text`` needs. (Qt's own number is rounded: with half a
    pixel less than that, the words would be cut.)"""
    return ceil(QFontMetricsF(font).horizontalAdvance(text))


def draw_mark(painter, name, where, token, size=MARK):
    """The icon ``name`` in the colour ``token``, in the middle of the QRectF
    ``where``."""
    place = QRectF(0, 0, size, size)
    place.moveCenter(where.center())
    draw_icon(painter, name, place, theme_manager.palette[token])


def small_ink(offered, lit):
    """The colour of the small words of a row, its key or what it is for: a
    stronger one where the row is lit, whose ground is closer to them."""
    return "text_off" if not offered else "text_2" if lit else "text_3"


class ListRows(QStyledItemDelegate):
    """The delegate of a list. The one that is chosen is its QComboBox's, or
    what ``chosen()`` returns, the number of a row. The notes begin in line,
    behind the longest name, or end at the right edge (``notes_right``), where
    the names differ much."""

    def __init__(self, parent=None, chosen=None, notes_right=False):
        super().__init__(parent)
        self.chosen = chosen or (parent.currentIndex if isinstance(parent, QComboBox) else lambda: -1)
        self._notes_right = notes_right
        self.shown = 1.0  # how much of it is seen as the list comes up
        self._names = 0  # the width of the longest name, where the notes begin

    def measure(self, model):
        """Line the notes of ``model`` up, before the list is laid out."""
        rows = [model.index(row, 0) for row in range(model.rowCount())]
        noted = [index for index in rows if index.data(NOTE_ROLE)]
        self._names = max((self._name_width(index) for index in noted), default=0)

    def _name_width(self, index):
        told = self._told(QStyleOptionViewItem(), index)
        return width_of(told.text, told.font)

    def _told(self, option, index):
        told = QStyleOptionViewItem(option)
        self.initStyleOption(told, index)
        told.text = index.data(SHOWN_ROLE) or told.text
        return told

    def _picture_width(self, told):
        if told.icon.isNull():
            return 0
        return told.icon.actualSize(told.decorationSize).width() + SPACE_S

    def sizeHint(self, option, index):
        kind = index.data(KIND_ROLE)
        if kind == "separator":
            return QSize(1, RULE)
        if self._notes_right:  # (in a list as wide as it is, whatever is in it: some have hundreds of rows)
            return QSize(1, HEADING if kind == "heading" else ROW)
        told = self._told(option, index)
        if kind == "heading":
            return QSize(width_of(told.text, text_font(FONT_CAPTION, "medium")) + 2 * SPACE_S, HEADING)
        width = SPACE_S + MARK + SPACE_S + self._picture_width(told) + SPACE_S
        note = index.data(NOTE_ROLE)
        if note:
            width += self._names + SPACE_M + width_of(note, text_font(FONT_CAPTION))
        else:
            width += width_of(told.text, told.font)
        return QSize(width, ROW)

    def paint(self, painter, option, index):
        palette = theme_manager.palette
        row, kind = QRectF(option.rect), index.data(KIND_ROLE)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setOpacity(self.shown)
        if kind == "separator":
            painter.fillRect(QRectF(row.left(), row.center().y(), row.width(), 1), QColor(palette["line"]))
            painter.restore()
            return
        told = self._told(option, index)
        if kind == "heading":
            painter.setFont(text_font(FONT_CAPTION, "medium"))
            painter.setPen(QColor(palette["text_3"]))
            painter.drawText(row.adjusted(SPACE_S, 2, -SPACE_S, 0), Qt.AlignVCenter | Qt.AlignLeft, told.text)
            painter.restore()
            return
        offered = bool(index.flags() & Qt.ItemIsEnabled)
        lit = offered and bool(told.state & QStyle.State_Selected)  # (the one under the mouse becomes it)
        if lit:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["fill_hover"]))
            painter.drawRoundedRect(row, RADIUS_S, RADIUS_S)
        mark = QRectF(row.left() + SPACE_S, row.center().y() - MARK / 2, MARK, MARK)
        if told.features & QStyleOptionViewItem.HasCheckIndicator:
            self._box(painter, mark, told.checkState == Qt.Checked, offered)
        elif index.row() == self.chosen():
            draw_mark(painter, "check", mark, "accent_text" if offered else "text_off")
        # (the words may go a little further than sizeHint asks for, see _place_list of ui/popups.py)
        left, right = mark.right() + SPACE_S, row.right() - (SPACE_S if self._notes_right else SPACE_XS)
        if not told.icon.isNull():
            size = told.icon.actualSize(told.decorationSize)
            where = QRectF(left, row.center().y() - size.height() / 2, size.width(), size.height())
            told.icon.paint(painter, where.toAlignedRect(), Qt.AlignCenter, QIcon.Normal if offered else QIcon.Disabled)
            left += size.width() + SPACE_S
        painter.setFont(told.font)
        painter.setPen(QColor(palette["text" if offered else "text_off"]))
        name = QFontMetrics(told.font).elidedText(told.text, Qt.ElideRight, int(right - left))
        painter.drawText(QRectF(left, row.top(), right - left, row.height()), Qt.AlignVCenter | Qt.AlignLeft, name)
        note = index.data(NOTE_ROLE)
        if note:
            left += (width_of(name, told.font) if self._notes_right else self._names) + SPACE_M
            font = text_font(FONT_CAPTION)
            painter.setFont(font)
            painter.setPen(QColor(palette[small_ink(True, lit)]))  # (beside a greyed name it says why)
            note = QFontMetrics(font).elidedText(note, Qt.ElideRight, int(right - left))
            side = Qt.AlignRight if self._notes_right else Qt.AlignLeft
            painter.drawText(QRectF(left, row.top(), right - left, row.height()), Qt.AlignVCenter | side, note)
        painter.restore()

    def _box(self, painter, where, ticked, offered):
        """The box of an entry that is ticked, or not, while the list stays open."""
        palette = theme_manager.palette
        if ticked:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["accent" if offered else "fill_hover"]))
            painter.drawRoundedRect(where, RADIUS_S, RADIUS_S)
            draw_mark(painter, "check", where, "on_accent" if offered else "text_off", 14)
            return
        painter.setPen(QPen(QColor(palette["edge" if offered else "line"]), 1))
        painter.setBrush(QColor(palette["field"]) if offered else Qt.NoBrush)
        painter.drawRoundedRect(where.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS_S, RADIUS_S)
