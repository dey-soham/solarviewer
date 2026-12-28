"""
Tables to read rather than to work in, whose long texts wrap: a FITS header,
and names with what goes with them.
"""

from PyQt5.QtCore import QRect, Qt
from PyQt5.QtGui import QColor, QFontMetrics
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
)

from .styles import FONT_CAPTION, SPACE_S, SPACE_XS, mono_font, themed

_TEXT_MARGIN = 3  # px that Qt keeps on each side of a text, within the padding


class _WrappingTable(QTableWidget):
    """A table as wide as its room, the last column taking what the others
    leave: a text too long for its column goes on in more lines, and each
    row is as tall as that needs at any width. No sideways scrolling."""

    PADDING = SPACE_S  # px on each side of an item's text, as in the stylesheet

    def __init__(self, rows, columns, parent=None):
        super().__init__(rows, columns, parent)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setTextElideMode(Qt.ElideNone)
        self.setWordWrap(True)  # (at spaces, or after a "/" in a long path)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setShowGrid(False)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setMinimumSectionSize(1)
        self.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.horizontalHeader().setHighlightSections(False)  # (bold over a chosen row)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_columns()
        self.fit_rows()

    def fit_columns(self):
        """The last column takes the room the others leave."""
        last = self.columnCount() - 1
        others = sum(self.columnWidth(column) for column in range(last))
        self.setColumnWidth(last, max(48, self.viewport().width() - others))

    def fit_rows(self):
        """Each row as tall as its texts need at the columns' widths. (Qt's
        own measure forgets the padding, and a last line is then cut.)"""
        option = self.viewOptions()
        option.features |= QStyleOptionViewItem.WrapText
        rooms = [self.columnWidth(column) - 2 * self.PADDING for column in range(self.columnCount())]
        measures = {}  # of each font: (its QFontMetrics, how tall one line is)
        for row in range(self.rowCount()):
            if self.isRowHidden(row):
                continue
            height = 0
            for column, room in enumerate(rooms):
                index = self.model().index(row, column)
                text = index.data()
                font = index.data(Qt.FontRole) or self.font()
                if font.key() not in measures:
                    option.rect = QRect(0, 0, 10000, 1)
                    measures[font.key()] = QFontMetrics(font), self.itemDelegate().sizeHint(option, index).height()
                measure, line = measures[font.key()]
                if "\n" in text or measure.horizontalAdvance(text) >= room - 2 * _TEXT_MARGIN:
                    option.rect = QRect(0, 0, room, 1)
                    line = self.itemDelegate().sizeHint(option, index).height()
                height = max(height, line)
            self.setRowHeight(row, height)


class ValuesTable(_WrappingTable):
    """``rows``, {name: text}, one under the other."""

    PADDING = SPACE_XS

    def __init__(self, rows, parent=None):
        super().__init__(len(rows), 2, parent)
        self.setObjectName("KeyValue")
        self.horizontalHeader().setVisible(False)
        for row, pair in enumerate(rows.items()):
            for column, text in enumerate(pair):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignTop)
                self.setItem(row, column, item)
        self.resizeColumnToContents(0)
        themed(self, self._tint)

    def _tint(self, palette):
        for row in range(self.rowCount()):
            self.item(row, 0).setForeground(QColor(palette["text_2"]))


class HeaderTable(_WrappingTable):
    """The FITS header ``header`` as Keyword | Value | Comment: the keyword
    as wide as the longest, the value as wide as its values up to a share of
    the room, the comment taking the rest."""

    VALUE_SHARE = 0.62  # of the room after the keyword, at most, for the value

    def __init__(self, header, parent=None):
        super().__init__(len(header.cards), 3, parent)
        self.setHorizontalHeaderLabels(["Keyword", "Value", "Comment"])
        self.setAlternatingRowColors(True)
        self._fill(header)
        self.resizeColumnToContents(0)
        self.resizeColumnToContents(1)
        self._value_wants = self.columnWidth(1)
        themed(self, self._tint)

    def _fill(self, header):
        mono = mono_font(FONT_CAPTION)
        for row, card in enumerate(header.cards):
            value = card.value
            if isinstance(value, bool):
                value = "T" if value else "F"  # (as in the file)
            value = "" if value is None else str(value)
            for column, text in enumerate((card.keyword, value, card.comment or "")):
                item = QTableWidgetItem(text)
                item.setFont(mono)
                self.setItem(row, column, item)

    def _tint(self, palette):
        for row in range(self.rowCount()):
            self.item(row, 2).setForeground(QColor(palette["text_3"]))

    def show_matching(self, text):
        """Only the rows that hold ``text``; returns how many those are."""
        text = text.lower()
        shown = 0
        for row in range(self.rowCount()):
            found = any(text in self.item(row, column).text().lower() for column in range(3))
            self.setRowHidden(row, not found)
            shown += found
        self.fit_rows()  # (those hidden till now, at the width it has)
        return shown

    def fit_columns(self):
        room = self.viewport().width() - self.columnWidth(0)
        self.setColumnWidth(1, max(80, min(self._value_wants, int(room * self.VALUE_SHARE))))
        super().fit_columns()
