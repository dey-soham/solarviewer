"""
The dynamic spectrum viewer's metadata window: the headers of all parts of
the file shown, in tabs, with a filter over them.
"""

import os

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHeaderView,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
)

from ..ui.geometry import fit_to_screen
from ..ui.styles import FONT_SMALL, MONO_FAMILY, theme_manager, themed
from ..ui.widgets import ElidedLabel, button_bar, dialog_layout


class _HeaderTable(QTableWidget):
    """A FITS header as Keyword | Value | Comment that fills its width at
    any size: the keyword as wide as the longest, the value as wide as its
    values up to a share of the room, the comment taking the rest. A value
    or comment too long for its column wraps onto more lines (a long
    HISTORY line reads whole). No sideways scrolling."""

    VALUE_SHARE = 0.5  # of the room after the keyword, at most, for the value

    def __init__(self, header, parent=None):
        super().__init__(parent)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.ElideNone)
        self.setWordWrap(True)  # (at spaces, or anywhere in a long path)
        self.setColumnCount(3)
        self.setHorizontalHeaderLabels(["Keyword", "Value", "Comment"])
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setTabKeyNavigation(False)  # (Tab goes on to the buttons)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        # Each row as tall as its wrapped text needs, again at every width
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        titles = self.horizontalHeader()
        titles.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        titles.setMinimumSectionSize(48)
        titles.setStretchLastSection(True)
        self._fill(header)
        # What the keyword and value columns want
        self.resizeColumnToContents(0)
        self.resizeColumnToContents(1)
        self._value_wants = self.columnWidth(1)
        self._share()

    def _fill(self, header):
        mono = QFont(MONO_FAMILY, FONT_SMALL)
        mono.setStyleHint(QFont.TypeWriter)
        bold = QFont(mono)
        bold.setBold(True)
        cards = header.cards
        self.setRowCount(len(cards))
        for row, card in enumerate(cards):
            value = "" if card.value is None else str(card.value)
            for column, (text, font) in enumerate(
                ((str(card.keyword), bold), (value, mono), (str(card.comment or ""), mono))
            ):
                item = QTableWidgetItem(text)
                item.setFont(font)
                self.setItem(row, column, item)

    def tint_comments(self, palette):
        for row in range(self.rowCount()):
            self.item(row, 2).setForeground(QColor(palette["text_secondary"]))

    def show_matching(self, text):
        """Only the rows that hold ``text``."""
        text = text.lower()
        for row in range(self.rowCount()):
            self.setRowHidden(
                row, not any(text in self.item(row, column).text().lower() for column in range(3))
            )

    def _share(self):
        titles = self.horizontalHeader()
        titles.setSectionResizeMode(0, QHeaderView.Fixed)
        titles.setSectionResizeMode(1, QHeaderView.Interactive)
        room = self.viewport().width() - self.columnWidth(0)
        if room > 0 and self._value_wants:
            self.setColumnWidth(1, max(80, min(self._value_wants, int(room * self.VALUE_SHARE))))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._share()


class MetadataWindow(QDialog):
    """The headers of the file shown. Left open, it follows the viewer to
    the next file (``show_file``), its filter kept."""

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setAttribute(Qt.WA_DeleteOnClose)
        fit_to_screen(self, 750, 750)
        self._headers = []
        layout = dialog_layout(self)

        # The file's name as a plain line (as in the main window's metadata),
        # then a filter across the tables
        self.name_label = ElidedLabel("", "DetailName")
        layout.addWidget(self.name_label)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter keywords, values and comments…")
        self.filter_edit.setToolTip("Only the rows that hold this text, in every tab")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._filter)
        layout.addWidget(self.filter_edit)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        box, buttons = button_bar(
            secondary=("Close", self.close), extras=[("Copy to clipboard", self._copy)]
        )
        self.copy_button = buttons["Copy to clipboard"]
        self.copy_button.setToolTip("Copy the headers of all tabs as text")
        self.copy_button.setMinimumWidth(self.copy_button.sizeHint().width())  # (as wide with "Copied")
        layout.addWidget(box)
        themed(self, self._tint)

    def show_file(self, file_name, headers):
        """Show ``headers`` ([(name, header)]) of ``file_name``."""
        name = os.path.basename(file_name)
        self._headers = list(headers)
        self.setWindowTitle(f"{name} — Metadata")
        self.name_label.setFullText(name)
        while self.tabs.count():
            table = self.tabs.widget(0)
            self.tabs.removeTab(0)
            table.deleteLater()
        before = self.tabs.tabBar()
        for hdu_name, header in self._headers:
            table = _HeaderTable(header)
            self.tabs.addTab(table, hdu_name)
            self.setTabOrder(before, table)  # (not after the buttons)
            before = table
        self._tint(theme_manager.palette)
        self._filter(self.filter_edit.text())

    def _tint(self, palette):
        for i in range(self.tabs.count()):
            self.tabs.widget(i).tint_comments(palette)

    def _filter(self, text):
        for i in range(self.tabs.count()):
            self.tabs.widget(i).show_matching(text)

    def _copy(self):
        QApplication.clipboard().setText(
            "\n".join(f"=== HDU: {name} ===\n{header.tostring(sep=chr(10))}\n" for name, header in self._headers)
        )
        self.copy_button.setText("Copied")
        QTimer.singleShot(1500, self._name_copy_button)

    def _name_copy_button(self):
        self.copy_button.setText("Copy to clipboard")
