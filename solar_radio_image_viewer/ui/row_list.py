"""
A list of things to go to: the images of a folder in the card over the strip
(dialogs/find_image.py), its frequencies there and on the page Time. Each row has
what the thing is called, more in small beside or under that, a small picture or a
bar, and a number at the right.

A row is asked for as it comes into sight: there may be ten thousand.
"""

import math
from typing import NamedTuple, Optional

from PyQt5.QtCore import QAbstractListModel, QModelIndex, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetricsF, QImage, QPainter, QPainterPath
from PyQt5.QtWidgets import QAbstractItemView, QFrame, QListView, QStyle, QStyledItemDelegate

from .styles import FONT_BODY, FONT_CAPTION, RADIUS_S, SPACE_S, SPACE_XS, text_font, theme_manager
from .widgets import with_widest_digits

ONE_LINE, WITH_PICTURE = 28, 44  # pixels: the height of a row
PICTURE = 36
FIRST, SECOND = (5, 18), (23, 16)  # where the two lines beside a picture are, and how high
BAR = 4
_ROW = Qt.UserRole + 1
_ROOT = QModelIndex()  # the one parent of a list


class Row(NamedTuple):
    """What a row says."""

    title: str
    beside: str = ""  # quieter, after the title
    note: str = ""  # under it, where the rows have pictures
    end: str = ""  # at the right
    picture: Optional[QImage] = None
    bar: Optional[float] = None  # from 0 to 1; None: not known
    there: bool = False  # it is the one on screen


class _Rows(QAbstractListModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.count, self.row = 0, None

    def show(self, count, row):
        self.beginResetModel()
        self.count, self.row = count, row
        self.endResetModel()

    def rowCount(self, parent=_ROOT):
        return 0 if parent.isValid() else self.count

    def data(self, index, role=Qt.DisplayRole):
        if role not in (_ROW, Qt.DisplayRole, Qt.AccessibleTextRole) or not index.isValid():
            return None
        row = self.row(index.row())
        return row if role == _ROW else ", ".join(filter(None, (row.title, row.beside, row.note, row.end)))


class _Painter(QStyledItemDelegate):
    """Paints the rows, ``high`` pixels each. ``bars`` says from where to where
    after a row's left edge its bar goes (None: they have none); in small are the
    titles of a list that is only read (``still``)."""

    def __init__(self, high, parent):
        super().__init__(parent)
        self.high = high
        self.bars = None
        self.still = False
        self.end = 0  # px, what is at the right takes at most

    def sizeHint(self, _option, _index):
        return QSize(1, self.high)

    def paint(self, painter, option, index):
        row, palette, place = index.data(_ROW), theme_manager.palette, QRectF(option.rect)
        painter.save()
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        chosen = bool(option.state & QStyle.State_Selected) and not self.still
        lit = bool(option.state & QStyle.State_MouseOver) and not self.still
        if chosen or lit:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["accent_soft" if chosen else "fill_hover"]))
            painter.drawRoundedRect(place, RADIUS_S, RADIUS_S)

        line = place.adjusted(SPACE_S, 0, -SPACE_S, 0)
        two_lines = self.high == WITH_PICTURE
        if two_lines:
            well = QRectF(place.left() + SPACE_XS, place.top() + SPACE_XS, PICTURE, PICTURE)
            self._paint_picture(painter, well, row.picture, palette)
            line.setLeft(well.right() + SPACE_S)
        first = QRectF(line.left(), line.top() + FIRST[0], line.width(), FIRST[1]) if two_lines and row.note else line

        def write(words, font, ink, box, align=Qt.AlignLeft, mode=Qt.ElideRight):
            metrics = QFontMetricsF(font)
            words = metrics.elidedText(words, mode, box.width())
            painter.setFont(font)
            painter.setPen(QColor(palette[ink]))
            painter.drawText(box, int(Qt.AlignVCenter | align), words)
            return metrics.horizontalAdvance(words)

        small = text_font(FONT_CAPTION)
        title = small if self.still else text_font(FONT_BODY, "medium" if two_lines or row.there else "regular")
        if row.end:
            taken = write(row.end, small, "text_2", first, Qt.AlignRight)
            first = first.adjusted(0, 0, -max(self.end, taken) - SPACE_S, 0)
        if self.bars is not None:
            first.setRight(place.left() + self.bars[0] - SPACE_S)
        ink = "accent_text" if row.there and not chosen else "text"
        taken = write(row.title, title, ink, first, mode=Qt.ElideMiddle)  # (names of files differ at their ends)
        if row.beside:
            write(row.beside, small, "text_2", first.adjusted(taken + SPACE_S, 0, 0, 0), mode=Qt.ElideMiddle)
        if two_lines and row.note:
            second = QRectF(line.left(), line.top() + SECOND[0], line.width(), SECOND[1])
            write(row.note, small, "text_3", second, mode=Qt.ElideMiddle)
        if self.bars is not None and row.bar is not None:
            self._paint_bar(painter, place, row.bar, palette)
        painter.restore()

    def _paint_picture(self, painter, well, picture, palette):
        """The small ``picture`` in its ``well``; the well alone while it is not
        there."""
        shape = QPainterPath()
        shape.addRoundedRect(well, RADIUS_S, RADIUS_S)
        painter.fillPath(shape, QColor(palette["canvas"]))
        if picture is None:
            return
        painter.save()
        painter.setClipPath(shape)
        size = picture.size().scaled(QSize(PICTURE, PICTURE), Qt.KeepAspectRatio)
        box = QRectF(0, 0, size.width(), size.height())
        box.moveCenter(well.center())
        painter.drawImage(box, picture)
        painter.restore()

    def _paint_bar(self, painter, place, part, palette):
        first, last = (place.left() + at for at in self.bars)
        bar = QRectF(first, place.center().y() - BAR / 2, max(BAR, (last - first) * part), BAR)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette["edge"]))
        painter.drawRoundedRect(bar, BAR / 2, BAR / 2)


class RowList(QListView):
    """The list, ``rows`` of them in sight (0: as many as there is room for), with
    ``pictures`` or without.

    ``show_rows(count, row)`` fills it: ``row(place)`` gives a :class:`Row`. The
    current row is the one gone to: ``moved`` tells that the user went to one (with
    the mouse ``pressed`` does so, too), ``taken`` that it is the one looked for
    (Enter, a double-click)."""

    moved = pyqtSignal(int)
    taken = pyqtSignal(int)
    in_sight = pyqtSignal()  # others are to be seen than before (rows_in_sight)

    def __init__(self, rows=0, pictures=False, parent=None):
        self._by_user = False
        self._seen = None
        super().__init__(parent)
        self.setObjectName("RowList")
        self.setFrameShape(QFrame.NoFrame)
        self.setUniformItemSizes(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setAutoScroll(False)  # (go_to brings the current row into sight)
        self.setMouseTracking(True)  # (the row under the pointer is lit)
        self._painter = _Painter(WITH_PICTURE if pictures else ONE_LINE, self)
        self.setItemDelegate(self._painter)
        self._rows = _Rows(self)
        self.setModel(self._rows)
        if rows:
            self.setFixedHeight(rows * self._painter.high)
        self.verticalScrollBar().valueChanged.connect(lambda _value: self._tell_sight())
        self.verticalScrollBar().setSingleStep(self._painter.high)

    def set_bars(self, first, last):
        """Bars go from ``first`` to ``last`` pixels after a row's left edge."""
        self._painter.bars = first, last
        self.renew()

    def set_still(self, still):
        """The rows are only to be read: none is gone to."""
        self._painter.still = still
        self.renew()

    # -------------------------------------------------------------- what is in it
    def show_rows(self, count, row, current=-1):
        """``count`` rows, each as ``row`` says it, the ``current`` one gone to
        (-1: none)."""
        self._rows.show(count, row)
        metrics = QFontMetricsF(text_font(FONT_CAPTION))  # (numbers are longest in the last row)
        self._painter.end = metrics.horizontalAdvance(with_widest_digits(metrics, row(count - 1).end)) if count else 0
        self._seen = None
        self.verticalScrollBar().setValue(0)
        self.go_to(current)
        self._tell_sight()

    def count(self):
        return self._rows.count

    def renew(self):
        """The rows may say something else."""
        self.viewport().update()

    # ------------------------------------------------------------- the current row
    def current(self):
        return self.currentIndex().row()

    def go_to(self, row, by_user=False):
        """Make ``row`` the current one (-1: none), and have it in sight."""
        index = self._rows.index(row) if 0 <= row < self._rows.count else QModelIndex()
        self._by_user = by_user
        try:
            self.setCurrentIndex(index)
        finally:
            self._by_user = False
        self._bring_into_sight(self.EnsureVisible if by_user else self.PositionAtCenter)

    def _bring_into_sight(self, how, anew=False):
        """The current row, if it is not there (or ``anew``): with whole rows at the
        upper edge."""
        index, bar = self.currentIndex(), self.verticalScrollBar()
        if index.isValid() and (anew or not self.viewport().rect().contains(self.visualRect(index))):
            self.scrollTo(index, how)
            up = how == self.EnsureVisible and self.visualRect(index).top() > 0
            bar.setValue((math.ceil if up else round)(bar.value() / self._painter.high) * self._painter.high)

    def step(self, key):
        """An arrow key, or Page up or down, pressed elsewhere."""
        page = max(1, self.viewport().height() // self._painter.high - 1)
        by = {Qt.Key_Up: -1, Qt.Key_Down: 1, Qt.Key_PageUp: -page, Qt.Key_PageDown: page}[key]
        if self._rows.count and not self._painter.still:
            self.go_to(min(max(0, self.current() + by), self._rows.count - 1), by_user=True)

    def currentChanged(self, index, before):
        super().currentChanged(index, before)
        if self._by_user and index.isValid():
            self.moved.emit(index.row())

    # -------------------------------------------------------------------- the mouse
    def _pressed_row(self, event):
        index = self.indexAt(event.pos())
        return index.row() if event.button() == Qt.LeftButton and not self._painter.still else -1

    def mousePressEvent(self, event):
        row = self._pressed_row(event)
        if row >= 0:
            self.go_to(row, by_user=True)
            self.pressed.emit(self.currentIndex())

    def mouseMoveEvent(self, event):
        if not event.buttons():  # (a drag chooses nothing)
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        pass  # (all is done at the press)

    def mouseDoubleClickEvent(self, event):
        row = self._pressed_row(event)
        if row >= 0:
            self.taken.emit(row)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.current() >= 0:
            self.taken.emit(self.current())
        elif event.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown):
            self.step(event.key())
        elif event.key() in (Qt.Key_Home, Qt.Key_End) and self._rows.count and not self._painter.still:
            self.go_to(0 if event.key() == Qt.Key_Home else self._rows.count - 1, by_user=True)
        else:
            event.ignore()  # (no search by the first letters: there is a field for that)

    # ------------------------------------------------------------------ what is seen
    def rows_in_sight(self):
        """(the first, the last) that can be seen, of a list with rows."""
        top, high = self.verticalScrollBar().value(), self._painter.high
        return top // high, min(self._rows.count - 1, (top + self.viewport().height() - 1) // high)

    def _tell_sight(self):
        if self._rows.count and self.isVisible() and self.rows_in_sight() != self._seen:
            self._seen = self.rows_in_sight()
            self.in_sight.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._seen is None:  # (it was filled before it was as high as it is seen)
            self._bring_into_sight(self.PositionAtCenter, anew=True)

    def showEvent(self, event):
        super().showEvent(event)
        self._bring_into_sight(self.PositionAtCenter)
        self._seen = None
        self._tell_sight()
