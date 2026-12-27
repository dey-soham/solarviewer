"""
A card at the thing: the few settings of one thing (the beam, the noise box),
beside what was pressed for them. They act at once. Esc, or a click anywhere
else, puts the card away.
"""

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .styles import SPACE_L, SPACE_M, SPACE_S
from .widgets import Popover


class Card(Popover):
    """``body`` is a layout to fill, under the card's ``title``; ``reset`` is
    what the quiet button at the right of that does. ``add_row`` puts a name
    and its field in line with those before."""

    def __init__(self, title, parent=None, reset=None, width=300):
        super().__init__(parent)
        self.setFixedWidth(width)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_M)
        head = QHBoxLayout()
        head.setSpacing(SPACE_S)
        self.heading = QLabel(title)
        self.heading.setObjectName("Heading")
        head.addWidget(self.heading)
        head.addStretch()
        self.reset_button = QPushButton("Reset")
        self.reset_button.setObjectName("GhostButton")
        self.reset_button.setVisible(reset is not None)
        if reset is not None:
            self.reset_button.clicked.connect(lambda: reset())
        head.addWidget(self.reset_button)
        layout.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(SPACE_S)
        layout.addLayout(self.body)
        self._rows = None

    def add_row(self, name, field):
        """``field`` (a widget, or a layout) after its ``name``. Returns the
        name's label."""
        if self._rows is None:
            self._rows = QGridLayout()
            self._rows.setHorizontalSpacing(SPACE_M)
            self._rows.setVerticalSpacing(SPACE_S)
            self._rows.setColumnStretch(1, 1)
            self.body.addLayout(self._rows)
        label, row = QLabel(name), self._rows.rowCount()
        label.setObjectName("Label")
        self._rows.addWidget(label, row, 0)
        if hasattr(field, "setLayoutDirection"):
            label.setBuddy(field)
            self._rows.addWidget(field, row, 1)
        else:
            self._rows.addLayout(field, row, 1)
        return label

    def open_at(self, widget, side="left"):
        """Open beside ``widget``, on its ``side`` ("left", "right", "below",
        "above"), or on the other where there is no room, wholly on the screen."""
        self.adjustSize()
        at = widget.mapToGlobal(QPoint(0, 0))
        screen = QApplication.screenAt(at + QPoint(widget.width() // 2, widget.height() // 2)) or QApplication.primaryScreen()
        room = screen.availableGeometry()
        places = {
            "left": QPoint(at.x() - self.width() - SPACE_S, at.y() - SPACE_M),
            "right": QPoint(at.x() + widget.width() + SPACE_S, at.y() - SPACE_M),
            "below": QPoint(at.x(), at.y() + widget.height() + SPACE_S),
            "above": QPoint(at.x(), at.y() - self.height() - SPACE_S),
        }
        other = {"left": "right", "right": "left", "below": "above", "above": "below"}[side]
        place = next((places[way] for way in (side, other) if room.contains(self.rect().translated(places[way]))), places[side])
        x = min(max(place.x(), room.left()), room.right() + 1 - self.width())
        y = min(max(place.y(), room.top()), room.bottom() + 1 - self.height())
        self.move(x, y)
        self.show()
        self.setFocus(Qt.PopupFocusReason)
