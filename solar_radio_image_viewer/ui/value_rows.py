"""
Names and what goes with them, a row each, to be read and taken along: the
numbers of the page Measure, what the page Info says of an image. A click on a
value copies it.
"""

import math
import re

from PyQt5.QtCore import QEvent, QPoint, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QFontMetricsF, QPainter
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QSizePolicy,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
)

from .icons import draw_icon
from .messages import toast
from .styles import FONT_BODY, FONT_CAPTION, RADIUS_S, SPACE_M, SPACE_S, SPACE_XS, text_font, theme_manager

ROW = 26  # pixels: a line of text, as on the page Time
OVER, UNDER = 5, 4  # of them over the text and under it
MARK = 14  # of the sign at the end of a value under the pointer
NONE = "—"
# What an item has beside its text: its unit, what a click on it takes, whether it is a head, its colour
UNIT, TAKEN, HEAD, TONE = (Qt.UserRole + number for number in (1, 2, 3, 4))
SIGNS = "°′″%"  # the units that are one
_HYPHEN = re.compile(r"(?<![\w.)\]])-(?=[\d.])")
_ANY_HEIGHT = 10_000


def true_minus(text):
    """``text`` with the sign for a minus before its numbers, where a program
    writes a hyphen."""
    return _HYPHEN.sub("\N{MINUS SIGN}", text)


def with_unit(text, unit):
    """``text``, a number, and its ``unit``: a sign stands right behind it."""
    return f"{text}{'' if unit[:1] in SIGNS else ' '}{unit}" if unit else text


def names_width(names):
    """What the longest of ``names`` needs, with the gap to what goes with it."""
    letters = QFontMetricsF(text_font(FONT_BODY))
    return math.ceil(max(letters.horizontalAdvance(name) for name in names)) + SPACE_M


class ValueRows(QTableWidget):
    """A row for each of ``names``, {key: name}, with what ``say`` puts into it:
    a value and its unit, or one in each of the columns headed ``heads``. What
    is longer than its column goes on in the next line. ``about`` has the
    tooltips of the names by their keys. The values begin ``values_at`` pixels
    from the left (as far as the longest name wants it, if not given)."""

    def __init__(self, names, about=None, heads=(), values_at=None, parent=None):
        self._first = 1 if heads else 0  # (the row of the heads comes before the others)
        columns = max(1, len(heads))
        super().__init__(len(names) + self._first, 1 + columns, parent)
        self.setObjectName("KeyValue")
        self._rows = {key: row for row, key in enumerate(names, start=self._first)}
        self._over = None  # (row, column) of the value under the pointer
        self._links = {}  # {row: the button at its end}
        for header in (self.verticalHeader(), self.horizontalHeader()):
            header.setVisible(False)
            header.setMinimumSectionSize(1)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self.setTabKeyNavigation(False)  # (Tab goes on from a link in it, not from cell to cell)
        self.setShowGrid(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setItemDelegate(_Row(self))
        self.viewport().setMouseTracking(True)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.setColumnWidth(0, values_at or names_width(names.values()))
        for column in range(self.columnCount()):
            if heads:
                self._put(0, column, ("", *heads)[column], head=True)
            for key, name in names.items():
                self._put(self._rows[key], column, NONE if column else name)
        for key, tip in (about or {}).items():
            self.item(self._rows[key], 0).setToolTip(tip)
        self._fit()

    def _put(self, row, column, text, unit="", taken="", head=False):
        item = self.item(row, column)
        if item is None:
            item = QTableWidgetItem()
            item.setData(HEAD, head)
            self.setItem(row, column, item)
        item.setText(text)
        item.setData(UNIT, unit)
        item.setData(TAKEN, taken)
        return item

    # ---------------------------------------------------------- what it says
    def say(self, key, text, unit="", taken="", about="", column=1, tone=None):
        """The value of ``key`` is ``text`` with its ``unit``, or NONE.
        ``taken`` is what a click copies in the place of it: a number with all
        its digits, for one shown with fewer. ``about`` is its tooltip, and
        ``tone`` the palette's key for its colour, if that is to warn."""
        there = text not in ("", NONE)
        item = self._put(self._rows[key], column, text if there else NONE, unit * there, taken * there)
        item.setToolTip(about)
        item.setData(TONE, tone)
        if self._fit_row(item.row()):
            self._fit_whole()
        elif self._links:
            self._place_links()

    def expect(self):
        """Nothing is known yet: until ``say`` puts them there, there are no
        values. (NONE would say that there is none.)"""
        for row in self._rows.values():
            for column in range(1, self.columnCount()):
                self._put(row, column, "")

    def __contains__(self, key):
        return key in self._rows

    def text(self, key, column=1):
        """What it says of ``key``, without the unit."""
        return self.item(self._rows[key], column).text()

    def unit(self, key, column=1):
        return self.item(self._rows[key], column).data(UNIT)

    def tone(self, key, column=1):
        return self.item(self._rows[key], column).data(TONE)

    def name(self, key, text):
        """The row of ``key`` is called ``text`` from now on."""
        self.item(self._rows[key], 0).setText(text)

    def shows(self, key):
        return not self.isRowHidden(self._rows[key])

    def show_only(self, keys):
        """The rows of ``keys``: those there can be something to say of."""
        others = {row: key not in keys for key, row in self._rows.items()}
        if any(self.isRowHidden(row) != hidden for row, hidden in others.items()):
            for row, hidden in others.items():
                self.setRowHidden(row, hidden)
            self._fit()

    def add_link(self, key, button):
        """``button`` stands at the right end of the row of ``key`` while that
        says something."""
        self._links[self._rows[key]] = button
        button.setParent(self.viewport())
        self._place_links()

    # ------------------------------------------------------------- its sizes
    def _fit(self):
        for row in range(self.rowCount()):
            self._fit_row(row)
        self._fit_whole()

    def _fit_row(self, row):
        """The row is as high as what is in it. Whether it was not yet."""
        height = max(self.itemDelegate().height(self.item(row, column)) for column in range(self.columnCount()))
        if height == self.rowHeight(row):
            return False
        self.setRowHeight(row, height)
        return True

    def _fit_whole(self):
        """The table is as high as its rows."""
        whole = sum(self.rowHeight(row) for row in range(self.rowCount()) if not self.isRowHidden(row))
        if (whole, whole) != (self.minimumHeight(), self.maximumHeight()):
            self.setFixedHeight(whole)
        self._place_links()

    def room(self, row, column):
        """The width for the text of that cell."""
        link = self._links.get(row) if column == self.columnCount() - 1 else None
        taken = link.sizeHint().width() + SPACE_XS if link is not None else 0
        return self.columnWidth(column) - (taken if column else SPACE_XS)

    def _place_links(self):
        for row, button in self._links.items():
            size, right = button.sizeHint(), self.viewport().width()
            top = self.rowViewportPosition(row) + (ROW + OVER - UNDER + 1 - size.height()) // 2  # (on the line of the text)
            button.setGeometry(right - size.width(), top, size.width(), size.height())
            button.setVisible(not self.isRowHidden(row) and self.item(row, 1).text() not in ("", NONE))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._fit()

    def sizeHint(self):
        return QSize(200, self.minimumHeight())

    def minimumSizeHint(self):
        return QSize(0, self.minimumHeight())

    # ---------------------------------------------------------- taken along
    def _what_a_click_takes(self, index):
        """What a click on the value at ``index`` copies; "" for nothing."""
        there = index.isValid() and index.column() and index.row() >= self._first and index.data() not in ("", NONE)
        return (index.data(TAKEN) or index.data()) if there and self.isEnabled() else ""

    def is_over(self, index):
        """Whether the pointer is on that value, and a click copies it."""
        return self._over == (index.row(), index.column())

    def _go_over(self, at):
        index = self.indexAt(at)
        over = (index.row(), index.column()) if self._what_a_click_takes(index) else None
        if over != self._over:
            self._over = over
            self.viewport().setCursor(Qt.PointingHandCursor if over else Qt.ArrowCursor)
            self.viewport().update()

    def viewportEvent(self, event):
        if event.type() == QEvent.Leave:
            self._go_over(QPoint(-1, -1))
        elif event.type() == QEvent.LayoutRequest:  # (a link says something else, and is as wide as that)
            self._place_links()
        return super().viewportEvent(event)

    def mouseMoveEvent(self, event):
        self._go_over(event.pos())

    def mousePressEvent(self, event):
        event.setAccepted(event.button() == Qt.LeftButton)

    mouseDoubleClickEvent = mousePressEvent

    def mouseReleaseEvent(self, event):
        index = self.indexAt(event.pos())
        taken = self._what_a_click_takes(index) if event.button() == Qt.LeftButton else ""
        if taken:
            QApplication.clipboard().setText(taken)
            unit = "" if taken.endswith(index.data(UNIT)) else index.data(UNIT)  # (it may be taken along)
            toast(self, f"{self.item(index.row(), 0).text()} copied", with_unit(true_minus(taken), unit))


class _Row(QStyledItemDelegate):
    """Paints the names and the values of its table."""

    def _font(self, item):
        return text_font(FONT_CAPTION, "medium") if item.data(HEAD) else text_font(FONT_BODY)

    def height(self, item):
        """What the text of ``item`` needs."""
        letters, room = QFontMetricsF(self._font(item)), self.parent().room(item.row(), item.column())
        text = item.text() if item.column() == 0 else with_unit(item.text(), item.data(UNIT))
        lines = 1
        if room > 0 and letters.horizontalAdvance(text) > room and " " in text:
            box = QRectF(0, 0, room, _ANY_HEIGHT)
            needs = letters.boundingRect(box, _wrap(letters, item.data(UNIT), room), text).height()
            lines = max(1, round(needs / letters.lineSpacing()))
        return max(ROW, math.ceil(letters.height()) + OVER + UNDER) + math.ceil((lines - 1) * letters.lineSpacing())

    def paint(self, painter, option, index):
        table, palette, box = self.parent(), theme_manager.palette, QRectF(option.rect)
        item = table.item(index.row(), index.column())
        text, unit, room = true_minus(item.text()), item.data(UNIT) if index.column() else "", table.room(*_at(index))
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if table.is_over(index):
            ground = QRectF(box.left() - SPACE_S + 2, box.top() + 1, room + SPACE_S - 2, box.height() - 2)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["fill"]))
            painter.drawRoundedRect(ground, RADIUS_S, RADIUS_S)
        font = self._font(item)
        letters = QFontMetricsF(font)
        off = not table.isEnabled()
        plain = "text_3" if item.data(HEAD) or text == NONE else "text" if index.column() else "text_2"
        ink = "text_off" if off else item.data(TONE) or plain
        painter.setFont(font)
        painter.setPen(QColor(palette[ink]))
        box.adjust(0, OVER, 0, 0)
        box.setWidth(room)
        whole = with_unit(text, unit)
        number = whole.removesuffix(f" {unit}")  # (with a sign, which is as strong as it)
        too_long = letters.horizontalAdvance(whole) > room
        if too_long and (" " in number or letters.horizontalAdvance(unit) > room):
            painter.drawText(box, _wrap(letters, unit, room) | Qt.AlignLeft | Qt.AlignTop, whole)
        else:
            shown = letters.elidedText(number, Qt.ElideRight, room)
            painter.drawText(box, Qt.TextSingleLine | Qt.AlignLeft | Qt.AlignTop, shown)
            if number != whole:  # (its unit follows it, or stands under it where there is no room)
                painter.setPen(QColor(palette["text_off" if off else "text_3"]))
                along, under = (0, letters.lineSpacing()) if too_long else (letters.horizontalAdvance(f"{shown} "), 0)
                painter.drawText(box.adjusted(along, under, 0, 0), Qt.TextSingleLine | Qt.AlignLeft | Qt.AlignTop, unit)
        if table.is_over(index) and (table.columnCount() == 2 or letters.horizontalAdvance(text) + MARK + SPACE_XS <= room):
            sign = QRectF(box.left() + room - MARK - SPACE_XS, option.rect.top() + (ROW - MARK) / 2, MARK, MARK)
            painter.fillRect(sign.adjusted(-SPACE_XS, 0, 0, 0), QColor(palette["fill"]))  # (a long text ends before it)
            draw_icon(painter, "copy", sign, palette["text_2"])
        painter.restore()

    def sizeHint(self, option, index):
        item = self.parent().item(*_at(index))
        return QSize(math.ceil(QFontMetricsF(self._font(item)).horizontalAdvance(item.text())), self.height(item))


def _wrap(letters, unit, room):
    """How a value goes on in the next line: between its words, or within them where its
    ``unit`` has one that is longer than the ``room`` for a line."""
    longest = max(map(letters.horizontalAdvance, (unit or "").split()), default=0)
    return Qt.TextWordWrap if longest <= room else Qt.TextWrapAnywhere


def _at(index):
    return index.row(), index.column()
