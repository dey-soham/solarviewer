"""
The stretches (how the values between Min and Max are spread over the
colours) as the user reads them, and the box to choose one in.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox

# The key that presets, settings and sessions know a stretch by: (its name,
# what it does to the values)
STRETCHES = {
    "linear": ("Linear", "The values as they are"),
    "sqrt": ("Square root", "Their square root: brings out faint features"),
    "log": ("Log", "Their logarithm: brings out very faint features"),
    "arcsinh": ("Arcsinh", "Like the logarithm for large values, and right for small and negative ones"),
    "power": ("Power", "A power of them, the gamma of the Display tab: below 1 brings out faint features"),
    "zscale": ("ZScale", "The values as they are, in a range found in the image's background: Min and Max are not used"),
    "histeq": ("Histogram eq.", "Histogram equalization: every colour covers as many pixels"),
}


def stretch_name(key):
    """What the user reads for the stretch ``key``."""
    return STRETCHES[key][0]


class StretchCombo(QComboBox):
    """The box of the stretches, by their names. Its text, read or set, is
    the key: what everything that reads the box compares and keeps."""

    def __init__(self, parent=None):
        super().__init__(parent)
        for index, (key, (name, tip)) in enumerate(STRETCHES.items()):
            self.addItem(name, key)
            self.setItemData(index, tip, Qt.ToolTipRole)
        self.setAccessibleName("Stretch")
        self.setToolTip("Stretch: how the values between Min and Max are spread over the colours")

    def currentText(self):
        return self.currentData()

    def setCurrentText(self, key):
        self.setCurrentIndex(self.findData(key))
