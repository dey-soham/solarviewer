"""
Help > Keyboard shortcuts: all keys and mouse gestures (core/keys.py), by what
one does with them, with a field to find one. They can be copied or printed, and
a few of them stay on the picture if the user likes (core/keys_card.py).
"""

import html

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..core.keys import groups_for, row_of
from ..ui.controls import Switch
from ..ui.geometry import fit_to_screen
from ..ui.icons import as_search_field
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL
from ..ui.widgets import button_bar, dialog_layout, empty_note, key_caps, key_parts, link_button, rule

TEXT_WIDTH = 250  # pixels: what a key does is given at least so much room


class ShortcutsDialog(QDialog):
    """``window``: the one it was opened from, by its name in core/keys.py, for
    its keys to come first ("" is the main window). ``card``, if given, is the
    pair (whether a few keys are on the picture, what puts them there or takes
    them away); ``find`` what looks for words that no key has here among all
    there is."""

    def __init__(self, parent=None, window="", card=None, find=None):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self.groups = [(group.title, [row_of(row) for row in group.rows]) for group in groups_for(window)]
        self._groups = []  # (group box, its title, its rows as (widgets, (words, more words), keys))
        self._side_by_side = None

        layout = dialog_layout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a key or what it does: zoom, region, Ctrl+S…")
        self.search.setToolTip("Keeps the shortcuts with all these words, or with this key. Esc empties it")
        as_search_field(self.search)
        self.search.textChanged.connect(self.show_matching)
        layout.addWidget(self.search)

        self._none, self._find = QWidget(), find
        nothing = QVBoxLayout(self._none)
        nothing.addStretch()
        self._none_found = empty_note("")
        self._none_found.setTextFormat(Qt.PlainText)  # (it has what was typed)
        nothing.addWidget(self._none_found)
        self.look_link = link_button("Look for it with Find a command (Ctrl+K)", self._ask_the_finder)
        nothing.addWidget(self.look_link, 0, Qt.AlignHCenter)
        nothing.addStretch()
        self._none.hide()
        layout.addWidget(self._none, 1)

        content = QWidget()
        self._across = QHBoxLayout(content)
        self._across.setContentsMargins(0, 0, SPACE_M, SPACE_S)
        self._across.setSpacing(SPACE_XL)
        self._columns = []
        for _ in range(2):
            column = QVBoxLayout()
            column.setSpacing(SPACE_L)
            column.addStretch()
            self._across.addLayout(column)
            self._columns.append(column)
        self._boxes = [[], []]
        half = sum(len(rows) + 2 for _title, rows in self.groups) / 2  # (a heading takes the room of two)
        filled = 0
        for title, rows in self.groups:
            self._boxes[filled >= half].append(self._group(title, rows))
            filled += len(rows) + 2

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setWidget(content)
        layout.addWidget(self._scroll, 1)

        layout.addWidget(rule())
        foot = QHBoxLayout()
        if card is not None:
            shown, show = card
            self.on_picture = Switch("A few of them on the picture")
            self.on_picture.setToolTip("A small card in a corner of the picture, for the first days")
            self.on_picture.setChecked(shown)
            self.on_picture.toggled.connect(show)
            foot.addWidget(self.on_picture)
        foot.addStretch()
        box, buttons = button_bar(secondary=("Close", self.accept), extras=(("Copy", self.copy), ("Print…", self.print_out)))
        buttons["Copy"].setToolTip("Put all of them on the clipboard: a table, where you paste it into a document")
        buttons["Print…"].setToolTip("Print all of them, or save them as a PDF file")
        foot.addWidget(box)
        layout.addLayout(foot)

        # The keys' column is as wide as the widest keys, in every group, so
        # that what they do lines up
        self._arrange(False)
        content.ensurePolished()  # (the caps' size is the stylesheet's)
        keys_width = max(
            caps.sizeHint().width() for _, _, rows in self._groups for (caps, _), _, _ in rows
        )
        for group, _, _ in self._groups:
            group.layout().setColumnMinimumWidth(0, keys_width)
        self._column_width = keys_width + TEXT_WIDTH + SPACE_L
        self.setMinimumSize(max(self._column_width + 4 * SPACE_M, layout.minimumSize().width()), 320)
        fit_to_screen(self, 2 * self._column_width + 5 * SPACE_L, 760)
        self.search.setFocus()

    def _group(self, title, rows):
        group = QGroupBox(title)
        grid = QGridLayout(group)
        grid.setContentsMargins(0, 0, 0, SPACE_M)
        grid.setHorizontalSpacing(SPACE_L)
        grid.setVerticalSpacing(SPACE_S)
        grid.setColumnStretch(1, 1)
        shown = []
        for number, row in enumerate(rows):
            caps, label = key_caps(row.keys), QLabel(row.text)
            label.setWordWrap(True)
            label.setMinimumHeight(caps.HEIGHT)
            grid.addWidget(caps, number, 0, Qt.AlignTop)
            grid.addWidget(label, number, 1, Qt.AlignTop)  # (beside the first line of the keys, where they take two)
            words = " ".join([*row.keys, row.text]).lower(), row.more.lower()
            whole = {key.lower() for key in row.keys} | {part.lower() for key in row.keys for part in key_parts(key)}
            shown.append(((caps, label), words, whole))
        self._groups.append((group, title.lower(), shown))
        return group

    def _arrange(self, side_by_side):
        """The groups in their two columns, or all in the first one."""
        if side_by_side == self._side_by_side:
            return
        self._side_by_side = side_by_side
        for number, groups in enumerate(self._boxes):
            self._across.setStretch(number, 1 if side_by_side or number == 0 else 0)
            column = self._columns[number if side_by_side else 0]
            for group in groups:
                for layout in self._columns:
                    layout.removeWidget(group)
                column.insertWidget(column.count() - 1, group)  # (before the stretch)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange(self.width() >= 2 * self._column_width + 5 * SPACE_L)

    def show_matching(self, text):
        """Show the shortcuts ``text`` is a key of ("r", "ctrl+s"), else
        those with all its words in their keys or in what they do, and the
        groups titled so ("measure"), else those with them in the everyday
        words for it, or in the two."""
        typed = text.strip()
        text = typed.lower()
        words = text.split()
        ways = [
            lambda title, row, keys: all(word in row[0] for word in words) or set(words) <= set(title.split()),
            lambda title, row, keys: all(word in " ".join(row) for word in words),
            lambda title, row, keys: all(word in " ".join((title, *row)) for word in words),
        ]
        a_key = len(text) == 1 or "+" in text
        if a_key:
            ways.insert(0, lambda title, row, keys: text in keys)
        for matches in ways:
            found = [[matches(title, row, keys) for _, row, keys in rows] for _, title, rows in self._groups]
            if any(map(any, found)):
                break
        for (group, _, rows), hits in zip(self._groups, found):
            for (widgets, _, _), hit in zip(rows, hits):
                for widget in widgets:
                    widget.setVisible(hit)
            group.setVisible(any(hits))
        self._scroll.setVisible(any(map(any, found)))
        self._none.setVisible(not any(map(any, found)))
        self._none_found.setText(
            "Nothing has this key. Clear the field to see them all." if a_key else
            f"“{typed}” has no key. Clear the field to see what has one.")
        self.look_link.setVisible(self._find is not None and not a_key)

    def _ask_the_finder(self):
        """What was typed may be there, and have no key ("contour")."""
        typed = self.search.text()
        self.accept()
        self._find(typed)

    # ------------------------------------------------------- to keep and to pin up
    def copy(self):
        """All of them on the clipboard: as a table where it is pasted into a
        document, as lines elsewhere."""
        from PyQt5.QtCore import QMimeData

        data = QMimeData()
        data.setText("\n\n".join(
            "\n".join([title, *(f"{' or '.join(row.keys)}\t{row.text}" for row in rows)]) for title, rows in self.groups))
        data.setHtml(self.as_page())
        QApplication.clipboard().setMimeData(data)

    def as_page(self):
        """All of them as a page: a table for each group."""
        tables = "".join(
            f"<h3>{html.escape(title)}</h3><table cellspacing='0' cellpadding='2'>" + "".join(
                f"<tr><td width='190'><b>{html.escape(' or '.join(row.keys))}</b></td><td>{html.escape(row.text)}</td></tr>"
                for row in rows
            ) + "</table>"
            for title, rows in self.groups)
        return f"<h2>SolarViewer: keyboard shortcuts</h2>{tables}"

    def print_out(self):
        """Ask for a printer, or for a PDF file, and print them."""
        from PyQt5.QtGui import QTextDocument
        from PyQt5.QtPrintSupport import QPrintDialog, QPrinter

        printer = QPrinter(QPrinter.HighResolution)
        printer.setDocName("SolarViewer keyboard shortcuts")
        dialog = QPrintDialog(printer, self)
        if dialog.exec_() == QDialog.Accepted:
            page = QTextDocument()
            page.setDefaultStyleSheet("body, td, h2, h3 { color: #000000; font-size: 9pt; }")
            page.setHtml(self.as_page())
            page.print_(printer)
        dialog.deleteLater()

    def keyPressEvent(self, event):
        # Esc empties the field first, and closes the window when it is empty
        if event.key() == Qt.Key_Escape and self.search.text():
            self.search.clear()
            return
        super().keyPressEvent(event)
