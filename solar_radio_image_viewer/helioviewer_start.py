"""
What the window with the images of the Sun shows before it has one: a day, an
instrument, and "Show". (With an image open in the viewer it opens on that
one's time, and nobody comes here.)
"""

from datetime import datetime

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout

from . import helioviewer_catalog as catalog
from .helioviewer_view import observer_name
from .ui.date_picker import attach_date_picker
from .ui.icons import IconLabel
from .ui.item_delegates import KIND_ROLE, NOTE_ROLE
from .ui.styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL, set_tone
from .ui.work_window import Rows

WIDTH = 380  # px, of what stands in the middle


class StartPage(QFrame):
    """The page. ``wanted`` sends the text of the time and the name of the
    instrument; ``refuse`` says what is wrong with the time."""

    wanted = pyqtSignal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        middle = QFrame()
        middle.setFixedWidth(WIDTH)
        column = QVBoxLayout(middle)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(SPACE_S)
        title = QHBoxLayout()
        title.setSpacing(SPACE_M)
        title.addWidget(IconLabel("telescope", 24, "text_2"))
        words = QLabel("Which images of the Sun?")
        words.setObjectName("Title")
        title.addWidget(words, 1)
        column.addLayout(title)
        what = QLabel(
            "Helioviewer has what SDO, SOHO, STEREO and others saw, from 1991 to today. "
            "You see the image nearest to the time you give, and go on from there."
        )
        what.setObjectName("Label")
        what.setWordWrap(True)
        column.addWidget(what)
        column.addSpacing(SPACE_L)

        self.day = None  # that of a time typed alone
        self.time_edit = QLineEdit()
        self.time_edit.setAccessibleName("Day and time, UTC")
        self.time_edit.setPlaceholderText("YYYY-MM-DD HH:MM")
        self.time_edit.setToolTip("Year-month-day and, if you like, hours and minutes, UTC (or the calendar at the right)")
        attach_date_picker(self.time_edit, lambda _text: self.refuse(""))
        self.time_edit.textEdited.connect(lambda _text: self.refuse(""))
        # (once the key is done with: it goes on to the window, which would look for the images twice)
        self.time_edit.returnPressed.connect(self._show, Qt.QueuedConnection)
        self.box = QComboBox()
        self.box.setAccessibleName("Instrument")
        self.box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.box.setMaxVisibleItems(16)
        rows = Rows()
        time_row = QHBoxLayout()
        time_row.setSpacing(SPACE_S)
        time_row.addWidget(self.time_edit, 1)
        utc = QLabel("UTC")
        utc.setObjectName("Label")
        time_row.addWidget(utc)
        rows.add("Day and time", time_row)
        rows.add("Instrument", self.box)
        column.addLayout(rows)
        self.problem = QLabel()
        self.problem.setObjectName("Hint")
        self.problem.setWordWrap(True)
        self.problem.hide()
        column.addWidget(self.problem)
        column.addSpacing(SPACE_S)
        foot = QHBoxLayout()
        foot.addStretch()
        self.show_button = QPushButton("Show")
        self.show_button.setObjectName("PrimaryButton")
        self.show_button.clicked.connect(self._show)
        foot.addWidget(self.show_button)
        column.addLayout(foot)

        page = QVBoxLayout(self)
        page.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, SPACE_XL)
        across = QHBoxLayout()  # (in a layout, not aligned: its height follows from the lines the words take)
        across.addStretch()
        across.addWidget(middle)
        across.addStretch()
        page.addStretch(2)
        page.addLayout(across)
        page.addStretch(3)

    def fill(self, sources, chosen):
        """The instruments to choose from, ``chosen`` first."""
        self.box.clear()
        for observatory, group in catalog.group_by_observatory(sources):
            self.box.addItem(observer_name(observatory))
            self.box.setItemData(self.box.count() - 1, "heading", KIND_ROLE)
            self.box.model().item(self.box.count() - 1).setEnabled(False)
            for source in group:
                self.box.addItem(source.name, source.name)
                self.box.setItemData(self.box.count() - 1, source.shows, NOTE_ROLE)
        usual = next((self.box.findData(name) for name in (chosen, "AIA 171") if self.box.findData(name) >= 0), 1)
        self.box.setCurrentIndex(usual)

    def set_time(self, when: datetime):
        self.day = when
        self.time_edit.setText(f"{when:%Y-%m-%d %H:%M:%S}")

    def refuse(self, text):
        """What is wrong with the time, in words under it; "" for nothing."""
        self.problem.setText(text)
        self.problem.setVisible(bool(text))
        for widget in (self.problem, self.time_edit):
            set_tone(widget, "error" if text else None)
        if text:
            self.time_edit.setFocus()
            self.time_edit.selectAll()

    def _show(self):
        self.wanted.emit(self.time_edit.text(), self.box.currentData() or "")
