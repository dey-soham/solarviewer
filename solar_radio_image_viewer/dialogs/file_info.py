"""
What a file says of itself, in plain words and as its whole header, both to be
searched and copied: the windows Image information and Spectrum information.
"""

import os

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QShortcut,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..ui.controls import Section
from ..ui.header_table import HeaderTable
from ..ui.icons import as_search_field
from ..ui.messages import toast
from ..ui.styles import SPACE_L, SPACE_XL
from ..ui.value_rows import ValueRows, names_width
from ..ui.widgets import ScrollPage, as_typed, empty_note
from ..ui.work_window import ViewWindow

COLUMN = 304  # pixels: what the file says in words, beside its header
SEARCH = 240  # of the field to find something in either
HISTORY = "History"  # what is no value, but a text


class FileInfoWindow(ViewWindow):
    """At the left what a file says in words, a block for each section, at the right
    its header, and one search over both. ``title`` is what the menu calls the window,
    and ``remembers`` the name under which its size is kept."""

    least = QSize(840, 440)  # (what the words leave: the comments of the header have room for a few words in a line)

    def __init__(self, title, remembers, parent=None):
        super().__init__(title, remembers, parent, size=(1080, 680))
        self.title = title
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a name or a value")
        self.search.setAccessibleName("Find a name or a value")
        self.search.setToolTip("Only the lines with this text, in the words and in the header (Ctrl+F)")
        self.search.setFixedWidth(SEARCH)
        as_search_field(self.search)
        self.search.textChanged.connect(self._show_matching)
        self.add_step(self.search)
        self.copy_button = self.add_step("Copy all", self._copy, icon="copy")
        self.copy_button.setToolTip("Copy it as text: the path, what it says in words and the header")

        view = QWidget()
        self._beside = QHBoxLayout(view)
        self._beside.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, 0)
        self._beside.setSpacing(SPACE_XL)
        self.set_view(view)
        QShortcut(QKeySequence.Find, self, self._to_the_search)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self._escape)
        self.search.setFocus()

    def show_file(self, path, words, header, text, note=""):
        """Show what the file ``path`` says, in place of the one before: ``words`` is
        {title of a section: {name: value}}, with the history as "History" in the last;
        ``header`` its header, or [(name, header)] of its parts; ``text`` what
        "Copy all" takes; and ``note`` a line above the words."""
        name = os.path.basename(path.rstrip("/"))
        self._text = text
        self.shown = path, text, note  # (by which one is known from another)
        self.setWindowTitle(f"{name} — {self.title}")
        self.set_subject(name)
        self.head.subject.setToolTip(as_typed(path))
        while self._beside.count():
            before = self._beside.takeAt(0).widget()
            before.hide()
            before.deleteLater()
        self._put_words(words, note)
        self._put_header(header)
        if self.search.text():
            self._show_matching(self.search.text())

    # (Each part is made in its place: what comes into another widget Qt goes
    # through again, with all that is in it.)
    def _put_words(self, words, note):
        """The sections there are, one under the other."""
        column = QWidget()
        page = ScrollPage(column, fades=True, parent=self.view)
        page.setFixedWidth(COLUMN + SPACE_L)
        self._beside.addWidget(page)
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_XL)
        self.note_label = QLabel(note, column)
        self.note_label.setObjectName("Hint")
        self.note_label.setWordWrap(True)
        self.note_label.setVisible(bool(note))
        layout.addWidget(self.note_label)
        shown = {title: dict(rows) for title, rows in words.items()}
        self._history = "".join(rows.pop(HISTORY, "") for rows in shown.values())
        values_at = names_width([name for rows in shown.values() for name in rows] or [HISTORY])
        self.sections = {}  # {its title: (its Section, its ValueRows, {name: value})}
        for title, values in shown.items():
            if values:
                section = Section(title, parent=column)
                rows = ValueRows({name: name for name in values}, values_at=values_at, parent=section.content)
                rows.setAccessibleName(title)
                for name, value in values.items():
                    rows.say(name, value)
                section.body.addWidget(rows)
                layout.addWidget(section)
                self.sections[title] = section, rows, values
        self.history = Section(HISTORY, parent=column)
        text = QLabel(self._history)
        text.setTextFormat(Qt.PlainText)
        text.setObjectName("Hint")
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.history.body.addWidget(text)
        self.history.setVisible(bool(self._history))
        layout.addWidget(self.history)
        layout.addStretch()

    def _put_header(self, header):
        """The lines of the header, and what stands there when none is found."""
        self.lines = Section("Header", aside="", parent=self.view)
        self.lines.heading.setToolTip("Every line of the FITS header, as the file has it")
        self.lines.layout().setContentsMargins(0, 0, 0, SPACE_L)
        self._beside.addWidget(self.lines, 1)
        self._pages = QStackedWidget()
        self.lines.body.addWidget(self._pages)
        self.header = HeaderTable(header, self._pages)
        self.nothing = empty_note("")
        self._pages.addWidget(self.header)
        self._pages.addWidget(self.nothing)
        self._count(self.header.count)

    def _count(self, shown):
        lines = self.header.count
        self.lines.set_aside(f"{shown:,} of {lines:,} lines" if shown < lines else f"{lines:,} lines")

    # ----------------------------------------------------------- the search
    def _show_matching(self, text):
        text = text.strip().lower()
        for title, (section, rows, values) in self.sections.items():
            found = [name for name, value in values.items() if text in f"{name}\n{value}".lower() or text in title.lower()]
            rows.show_only(found)
            section.setVisible(bool(found))
        self.history.setVisible(bool(self._history) and text in f"{HISTORY}\n{self._history}".lower())
        shown = self.header.show_matching(text)
        self._count(shown)
        self.nothing.setText(f"No line of the header has “{self.search.text().strip()}”")
        self._pages.setCurrentIndex(0 if shown else 1)

    def _to_the_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def _escape(self):
        """Ends the search; without one, it closes the window."""
        if self.search.text():
            self.search.clear()
        else:
            self.close()

    def _copy(self):
        QApplication.clipboard().setText(self._text)
        toast(self, f"{self.title} copied")
