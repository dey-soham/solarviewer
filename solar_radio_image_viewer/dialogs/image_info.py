"""
The window Image information: what an image file says of itself, in plain words and
as its whole header, both to be searched and copied.
"""

import os

from PyQt5.QtCore import Qt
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

from ..processing.metadata import SECTIONS, format_metadata_text
from ..ui.controls import Section
from ..ui.header_table import HeaderTable
from ..ui.icons import as_search_field
from ..ui.messages import toast
from ..ui.styles import SPACE_L, SPACE_XL
from ..ui.value_rows import ValueRows, names_width
from ..ui.widgets import ScrollPage, as_typed, empty_note
from ..ui.work_window import ViewWindow

TITLE = "Image information"  # as the menu calls it
COLUMN = 304  # pixels: what the file says in words, beside its header
SEARCH = 240  # of the field to find something in either
HISTORY = "History"  # what is no value, but a text


class ImageInfoDialog(ViewWindow):
    """``metadata`` (from get_image_metadata) of the file ``imagename``: at the
    left what it says in words, a block for each of its sections, at the right the
    header, and one search over both. ``note`` is a line above the words."""

    def __init__(self, parent, metadata, imagename, note=""):
        super().__init__(TITLE, "metadata", parent, size=(1080, 680))
        name = os.path.basename(imagename.rstrip("/"))
        self.imagename = imagename
        self._text = format_metadata_text(metadata, imagename)
        self.setWindowTitle(f"{name} — {TITLE}")
        self.set_subject(name)
        self.head.subject.setToolTip(as_typed(imagename))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a name or a value")
        self.search.setAccessibleName("Find a name or a value")
        self.search.setToolTip("Only the lines with this text, in the words and in the header (Ctrl+F)")
        self.search.setFixedWidth(SEARCH)
        as_search_field(self.search)
        self.search.textChanged.connect(self._show_matching)
        self.add_step(self.search)
        self.copy_button = self.add_step("Copy all", self._copy)
        self.copy_button.setToolTip("Copy it as text: the path, what it says in words and the header")

        view = QWidget()
        beside = QHBoxLayout(view)
        beside.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, 0)
        beside.setSpacing(SPACE_XL)
        beside.addWidget(self._in_words(metadata, note))
        beside.addWidget(self._header(metadata["raw_header"]), 1)
        self.set_view(view)
        QShortcut(QKeySequence.Find, self, self._to_the_search)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self._escape)
        self.search.setFocus()

    def _in_words(self, metadata, note):
        """The sections there are, one under the other."""
        column = QWidget()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_XL)
        self.note_label = QLabel(note)
        self.note_label.setObjectName("Hint")
        self.note_label.setWordWrap(True)
        self.note_label.setVisible(bool(note))
        layout.addWidget(self.note_label)
        shown = {key: dict(metadata[key]) for key, _title in SECTIONS if key in metadata}
        self._history = shown.get("processing", {}).pop(HISTORY, "")
        values_at = names_width([name for rows in shown.values() for name in rows])
        self.sections = {}  # {its title: (its Section, its ValueRows, {name: value})}
        for key, title in SECTIONS:
            if shown.get(key):
                section = Section(title)
                rows = ValueRows({name: name for name in shown[key]}, values_at=values_at)
                rows.setAccessibleName(title)
                for name, value in shown[key].items():
                    rows.say(name, value)
                section.body.addWidget(rows)
                layout.addWidget(section)
                self.sections[title] = section, rows, shown[key]
        self.history = Section(HISTORY)
        text = QLabel(self._history)
        text.setTextFormat(Qt.PlainText)
        text.setObjectName("Hint")
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.history.body.addWidget(text)
        self.history.setVisible(bool(self._history))
        layout.addWidget(self.history)
        layout.addStretch()
        page = ScrollPage(column, fades=True)
        page.setFixedWidth(COLUMN + SPACE_L)
        return page

    def _header(self, header):
        """The lines of the header, and what stands there when none is found."""
        self.header = HeaderTable(header)
        self.nothing = empty_note("")
        self._pages = QStackedWidget()
        self._pages.addWidget(self.header)
        self._pages.addWidget(self.nothing)
        self.lines = Section("Header", aside="")
        self.lines.heading.setToolTip("Every line of the image's FITS header, as the file has it")
        self.lines.body.addWidget(self._pages)
        self.lines.layout().setContentsMargins(0, 0, 0, SPACE_L)
        self._count(self.header.rowCount())
        return self.lines

    def _count(self, shown):
        lines = self.header.rowCount()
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
        toast(self, f"{TITLE} copied")
