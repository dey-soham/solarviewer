"""
A row of what can lie on the picture: its icon, its name, the button of its
settings and its switch.
"""

from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from .controls import Switch
from .icons import IconLabel, set_icon
from .styles import CONTROL_HEIGHT, SPACE_S


class _SettingsButton(QPushButton):
    """The settings of a row: there for the keyboard, the command palette and
    screen readers at any time, and seen while its row ``wants_it_seen``."""

    def __init__(self, row, name, slot):
        super().__init__()
        self._row = row
        self.setObjectName("IconOnlyNBGButton")
        set_icon(self, "settings-2")
        self.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
        self.setAutoDefault(False)
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.clicked.connect(slot)

    def paintEvent(self, event):
        if self._row.wants_it_seen():
            super().paintEvent(event)


class OverlayRow(QWidget):
    """``switch`` (named ``name``: a click on the icon or the name switches it
    too) and ``button`` (``called`` "Beam settings"), which calls ``settings``.
    The button is in sight while the thing is on the picture and while the
    pointer is on the row. An image that cannot have the thing, for which the
    switch is greyed, has no row of it."""

    cameOrWent = pyqtSignal()  # with an image that can, or cannot, have the thing

    def __init__(self, name, icon, tip, called, settings, parent=None):
        super().__init__(parent)
        self.setFixedHeight(CONTROL_HEIGHT)
        self._an_image = False
        self.switch = Switch(name)
        # (as wide as its track: its name stands at the left of the row)
        self.switch.setFixedSize(Switch.TRACK.width(), CONTROL_HEIGHT)
        self.switch.setToolTip(tip)
        self.button = _SettingsButton(self, called, settings)
        self.icon = IconLabel(icon)
        self.label = QLabel(name)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        layout.addWidget(self.icon)
        layout.addSpacing(2)
        layout.addWidget(self.label, 1)
        layout.addWidget(self.button)
        layout.addWidget(self.switch)
        self._tips = {widget: widget.toolTip() for widget in (self.switch, self.button)}
        self.switch.toggled.connect(lambda _on: self.button.update())
        self.switch.installEventFilter(self)

    def show_for(self, an_image, why_not):
        """Whether there is ``an_image``, which has the thing or not. Without
        one all rows are there, greyed, and say ``why_not``."""
        self._an_image = an_image
        self.setEnabled(an_image)
        for widget, tip in self._tips.items():
            if not an_image:
                widget.setToolTip(f"{tip}\n{why_not}")
            elif widget.isEnabledTo(self):  # (else it says why this image cannot have it)
                widget.setToolTip(tip)
        self._follow()

    def wants_it_seen(self):
        return self.isEnabled() and (
            self.switch.isChecked() or self.underMouse() or self.button.hasFocus() or self.button.isDown()
        )

    def _follow(self):
        possible = self.switch.isEnabledTo(self)
        self.button.setEnabled(possible)
        there = possible or not self._an_image
        if there == self.isHidden():
            self.setVisible(there)
            self.cameOrWent.emit()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.EnabledChange:
            self._follow()
        elif event.type() == QEvent.ToolTipChange:
            self.label.setToolTip(watched.toolTip())
        return False

    def event(self, event):
        if event.type() in (QEvent.Enter, QEvent.Leave):
            self.button.update()
        return super().event(event)

    def mousePressEvent(self, event):
        event.accept()  # (its release is wanted)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.switch.click()

    def refresh(self):
        """The switch was set without its signals: show what it says."""
        self.switch.update()
        self.button.update()
