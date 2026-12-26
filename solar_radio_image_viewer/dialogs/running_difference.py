"""
How far back the image is that a running difference takes away: Image >
Difference > Running over…
"""

from PyQt5.QtWidgets import QDialog, QGridLayout, QLabel, QRadioButton, QSpinBox

from ..processing.differences import Difference
from ..ui.styles import SPACE_M, SPACE_S, set_hand_cursor
from ..ui.widgets import DecimalSpinBox, button_bar, dialog_layout


class RunningDifferenceDialog(QDialog):
    """So many images, or so many seconds, back. ``difference()`` is the
    Difference asked for; it starts as ``last``, the one before."""

    def __init__(self, parent, last):
        super().__init__(parent)
        self.setWindowTitle("Running difference")
        set_hand_cursor(self)
        layout = dialog_layout(self)
        layout.addWidget(QLabel("Show each image minus the one before it by"))

        self.by_images, self.by_seconds = QRadioButton("Images"), QRadioButton("Seconds")
        self.by_images.setToolTip("So many images before it, in time, of those at its frequency")
        self.by_seconds.setToolTip("The image nearest to so many seconds before it, of those at its frequency")
        self.steps, self.seconds = QSpinBox(), DecimalSpinBox()
        self.steps.setRange(1, 99999)
        self.steps.setValue(last.steps)
        self.seconds.setRange(0.1, 1e7)
        self.seconds.setDecimals(1)
        self.seconds.setValue(last.seconds or 60.0)
        rows = QGridLayout()
        rows.setHorizontalSpacing(SPACE_M)
        rows.setVerticalSpacing(SPACE_S)
        rows.setColumnStretch(1, 1)
        for row, (radio, field) in enumerate(((self.by_images, self.steps), (self.by_seconds, self.seconds))):
            field.setAccessibleName(radio.text())
            field.setToolTip(radio.toolTip())
            radio.toggled.connect(field.setEnabled)
            field.setEnabled(False)
            rows.addWidget(radio, row, 0)
            rows.addWidget(field, row, 1)
        layout.addLayout(rows)
        layout.addSpacing(SPACE_S)
        box, buttons = button_bar(primary=("Show", self.accept), secondary=("Cancel", self.reject))
        buttons["Show"].setToolTip("The image as this difference, and those you step to after it")
        layout.addWidget(box)

        (self.by_seconds if last.seconds else self.by_images).setChecked(True)
        field = self.seconds if last.seconds else self.steps
        field.setFocus()
        field.selectAll()

    def difference(self):
        if self.by_seconds.isChecked():
            return Difference("running", seconds=self.seconds.value())
        return Difference("running", steps=self.steps.value())
