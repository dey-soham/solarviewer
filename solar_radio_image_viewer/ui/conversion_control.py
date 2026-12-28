"""
A conversion of the image shown as its state: "Jy/beam | K", "RA/Dec |
Solar XY". The segment on is what the image is in now; clicking the other
asks for the conversion.
"""

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import QButtonGroup, QHBoxLayout, QPushButton, QWidget

from .widgets import segmented


class ConversionControl(QWidget):
    """``segments`` are the names of the two states, in order, and ``tips``
    says what each is. ``clicked`` asks the host for the other one."""

    clicked = pyqtSignal()

    def __init__(self, segments, tips, reason, parent=None):
        """``reason`` is the tooltip while no conversion is available."""
        super().__init__(parent)
        self._available = True
        self._index = None  # the state on (None: no image); the clicked
        # button is checked by the group before the control sees the click
        self._tips = tips
        self._reason = reason
        self._why = ""  # why the state that is not on cannot be chosen
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons = []
        for index, (label, tip) in enumerate(zip(segments, tips)):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, i=index: self._chosen(i))
            self._group.addButton(button)
            self._buttons.append(button)
        layout.addWidget(segmented(self._buttons))

    def show_state(self, name):
        """The image is in the state called ``name``."""
        self._show([button.text() for button in self._buttons].index(name))

    def _show(self, index):
        self._index = index
        self._group.setExclusive(False)
        for i, button in enumerate(self._buttons):
            button.setChecked(i == index)
        self._group.setExclusive(True)
        self._dress()

    def offer(self, why=""):
        """The state that is not on can be chosen; or it is greyed, and says
        ``why`` it cannot (what the image lacks for it)."""
        self._why = why
        self._dress()

    def _dress(self):
        for i, (button, tip) in enumerate(zip(self._buttons, self._tips)):
            can = not self._why or i == self._index
            button.setEnabled(can)
            button.setToolTip(self._reason if not self._available else tip if can else self._why)

    def clear(self):
        """No image, or one in neither: nothing on."""
        self._show(None)

    def current_label(self):
        """The state on ("Solar XY"), or "" with none on."""
        return self._buttons[self._index].text() if self._index is not None else ""

    def setEnabled(self, enabled):
        """Unavailable: nothing on (the image is in neither), dimmed (the
        stylesheet's disabled colours; an opacity effect of its own would
        undo the header's), and the tooltip says why."""
        self._available = bool(enabled)  # (isEnabled() is the window's as well)
        super().setEnabled(enabled)
        self._dress()
        if not enabled:
            self.clear()

    def _chosen(self, index):
        """A segment clicked (and so checked by the group): the one on
        stays until the host converts."""
        current = self._index
        self._show(current)
        if current is not None and index != current:
            self.clicked.emit()
