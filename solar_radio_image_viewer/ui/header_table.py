"""
A FITS header as a table to read and to copy from, whose long texts wrap.
"""

from PyQt5.QtCore import QRect, Qt
from PyQt5.QtGui import QColor, QFontMetrics, QKeySequence
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QAction,
    QApplication,
    QHeaderView,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
)

from .messages import toast
from .styles import FONT_CAPTION, SPACE_S, mono_font, themed

_TEXT_MARGIN = 3  # px that Qt keeps on each side of a text, within the padding
TEXTS = ("COMMENT", "HISTORY", "")  # the keywords of lines that are a text, without a comment
CARD = 80  # characters: a line of a header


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
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.horizontalHeader().setHighlightSections(False)  # (the titles stay as they are when a line is selected)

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
        widths = [self.columnWidth(column) for column in range(self.columnCount())]
        measures = {}  # of each font: (its QFontMetrics, how tall one line is)
        for row in range(self.rowCount()):
            if self.isRowHidden(row):
                continue
            height = 0
            for column in range(self.columnCount()):
                room = sum(widths[column : column + self.columnSpan(row, column)]) - 2 * self.PADDING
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


class HeaderTable(_WrappingTable):
    """The FITS header ``header`` as Keyword | Value | Comment: the keyword
    as wide as the longest, the value as wide as its values up to a share of
    the room, the comment taking the rest; a line that is a text (HISTORY) goes
    over both. The lines that are selected can be copied, as the file has them,
    or the value of the last one alone."""

    VALUE_SHARE = 0.62  # of the room after the keyword, at most, for the value

    def __init__(self, header, parent=None):
        super().__init__(len(header.cards), 3, parent)
        self.setHorizontalHeaderLabels(["Keyword", "Value", "Comment"])
        self.setTabKeyNavigation(False)  # (Tab goes on to what is beside it)
        self._cards = list(header.cards)
        self._fill(header)
        self.resizeColumnToContents(0)
        themed(self, self._tint)
        for text, slot, keys in (("Copy lines", self.copy_lines, QKeySequence.Copy), ("Copy value", self.copy_value, None)):
            action = QAction(text, self)
            action.triggered.connect(slot)
            if keys is not None:
                action.setShortcut(QKeySequence(keys))
                action.setShortcutContext(Qt.WidgetShortcut)
            self.addAction(action)
        self.setContextMenuPolicy(Qt.ActionsContextMenu)

    def copy_lines(self):
        """The lines selected."""
        rows = sorted(index.row() for index in self.selectionModel().selectedRows() if not self.isRowHidden(index.row()))
        if rows:
            wholes = [self._cards[row].image for row in rows]
            lines = [whole[at : at + CARD].rstrip() for whole in wholes for at in range(0, len(whole), CARD)]
            QApplication.clipboard().setText("\n".join(lines) + "\n")
            toast(self, "Line copied" if len(rows) == 1 else f"{len(rows)} lines copied")

    def copy_value(self):
        """The value of the line that was clicked last."""
        if self.currentRow() >= 0:
            QApplication.clipboard().setText(self.item(self.currentRow(), 1).text())
            toast(self, f"{self.item(self.currentRow(), 0).text()} copied", self.item(self.currentRow(), 1).text())

    def _fill(self, header):
        mono, longest = mono_font(FONT_CAPTION), 0
        letters = QFontMetrics(mono)
        for row, card in enumerate(header.cards):
            value = card.value
            if isinstance(value, bool):
                value = "T" if value else "F"  # (as in the file)
            value = "" if value is None else str(value)
            for column, text in enumerate((card.keyword, value, card.comment or "")):
                item = QTableWidgetItem(text)
                item.setFont(mono)
                self.setItem(row, column, item)
            if card.keyword in TEXTS:
                self.setSpan(row, 1, 1, 2)
            else:
                longest = max(longest, letters.horizontalAdvance(value))
        self._value_wants = longest + 2 * (self.PADDING + _TEXT_MARGIN) + 1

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
