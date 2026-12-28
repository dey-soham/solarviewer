"""
A number that is set by eye: a slider with, at its right, what it stands at,
which can be typed too.
"""

import re

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLineEdit, QSlider, QWidget

from .geometry import fit_width_to_text
from .styles import SPACE_S


class SliderField(QWidget):
    """From ``low`` to ``high`` in steps of ``step``, all whole numbers of
    ``unit``; one that is typed may lie between the steps. A double click on the
    slider goes back to the ``usual`` one, if that is given. ``changed`` is for what
    the user does, not for ``set_value``."""

    changed = pyqtSignal(int)

    def __init__(self, low, high, step, unit="%", name="", parent=None, usual=None):
        super().__init__(parent)
        self._value, self._unit, self._usual = low, unit, usual
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(low, high)
        self.slider.setSingleStep(step)
        self.slider.setPageStep(2 * step)
        self.slider.setProperty("usual", usual)  # (controls.SliderClicks)
        self._step = step
        self.entry = QLineEdit()
        self.entry.setObjectName("Value")
        self.entry.setAlignment(Qt.AlignRight)
        fit_width_to_text(self.entry, f"{high}{unit}")
        self.setFocusProxy(self.slider)
        for part in (self.slider, self.entry):
            part.setAccessibleName(name)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.entry)
        self.slider.valueChanged.connect(self._slid)
        self.entry.editingFinished.connect(self._typed)
        self._write()

    def setToolTip(self, tip):
        if self._usual is not None:
            tip += f". A double-click sets it back to {self._usual}{self._unit}"
        super().setToolTip(tip)
        self.slider.setToolTip(tip)
        self.entry.setToolTip(tip)

    def value(self):
        return self._value

    def set_value(self, value):
        self._value = min(max(round(value), self.slider.minimum()), self.slider.maximum())
        self.slider.blockSignals(True)
        self.slider.setValue(self._value)
        self.slider.blockSignals(False)
        self._write()

    def _write(self):
        self.entry.setText(f"{self._value}{self._unit}")

    def _slid(self, at):
        low = self.slider.minimum()
        nearest = low + round((at - low) / self._step) * self._step
        self._take(min(nearest, self.slider.maximum()))

    def _typed(self):
        number = re.search(r"\d+(?:[.,]\d+)?", self.entry.text())
        if number is None:
            self._write()
        else:
            self._take(float(number.group().replace(",", ".")))

    def _take(self, value):
        before = self._value
        self.set_value(value)
        if self._value != before:
            self.changed.emit(self._value)
