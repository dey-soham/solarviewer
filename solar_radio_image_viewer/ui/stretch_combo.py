"""
The stretches (how the values within the range are spread over the
colours) as the user reads them, and the box to choose one in.
"""

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import QComboBox

from .controls import OnceLetGo
from .item_delegates import NOTE_ROLE

ZSCALE = "zscale"
# The key that presets, settings and sessions know a stretch by: (its name,
# what it is for)
STRETCHES = {
    "linear": ("Linear", "The values as they are"),
    "sqrt": ("Square root", "Brings out what is faint"),
    "log": ("Log", "Faint and bright together"),
    "arcsinh": ("Arcsinh", "As Log, below zero too"),
    "power": ("Power", "With a gamma of your own"),
    "histeq": ("Histogram", "Each colour on as many pixels"),
    ZSCALE: ("ZScale", "Linear, in a range it finds itself"),
}


def stretch_name(key):
    """What the user reads for the stretch ``key``."""
    return STRETCHES[key][0]


class StretchCombo(QComboBox):
    """The box of the stretches, by their names. Its text, read or set, is
    the key: what everything that reads the box compares and keeps. ``left`` says
    that the keyboard has gone elsewhere.

    ZScale is a stretch to the program, and a rule for the range to the user:
    where the rules for the range offer it (``zscale`` False), the list has it
    only while it is chosen."""

    left = pyqtSignal()

    def __init__(self, parent=None, zscale=True):
        super().__init__(parent)
        self._zscale = zscale
        for index, (key, (name, said)) in enumerate(STRETCHES.items()):
            self.addItem(name, key)
            self.setItemData(index, said, NOTE_ROLE)
        self.setAccessibleName("Stretch")
        self.setToolTip("Stretch: how the values within the range are spread over the colours")
        self._leave = OnceLetGo(self.left.emit, self)

    def currentText(self):
        return self.currentData()

    def setCurrentText(self, key):
        self.setCurrentIndex(self.findData(key))

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._leave()

    def showPopup(self):
        self.view().setRowHidden(self.findData(ZSCALE), not self._zscale and self.currentText() != ZSCALE)
        super().showPopup()
