"""
The window for the RMS box, the part of an image its noise is measured in:
typed, dragged or taken from a region, and shown on the image meanwhile.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QDialog, QLabel, QSlider

from ..processing.image_data import default_rms_box
from ..processing.regions import statistics
from ..processing.rms import MIN_BOX_PIXELS
from ..ui.geometry import fit_width_to_text
from ..ui.styles import set_hand_cursor, set_tone
from ..ui.widgets import button_bar, dialog_layout
from .form import BOX_NAMES, BOX_NOTE, box_problem, box_spins, field_label, form_block, readable_number


class RmsBoxDialog(QDialog):
    """Sets the RMS box of ``tab``: (x1, x2, y1, y2) in the pixels of the
    image shown, the ends not in it. One is open at a time, and what is on
    the image can be used beside it."""

    def __init__(self, tab):
        super().__init__(tab)
        self._tab = tab
        self._layer = tab._region_layer
        self._opened_with = None  # the image and its box that the fields started from
        self.setWindowTitle("RMS box")
        layout = dialog_layout(self)
        about = QLabel(
            "The noise is measured in this box: for the dynamic ranges, the threshold of "
            "ratios and angles, contour levels in σ and the range Median ± 3σ. Keep it clear "
            "of sources. It is for this image: the next one opens with the default box."
        )
        about.setWordWrap(True)
        about.setObjectName("Hint")
        layout.addWidget(about)

        grid = form_block(layout, "Box (pixels)")
        grid.setColumnStretch(1, 0)
        grid.setColumnStretch(2, 1)
        self.fields = box_spins(self._edited)
        self.sliders = []
        for row, (name, field) in enumerate(zip(BOX_NAMES, self.fields)):
            slider = QSlider(Qt.Horizontal)
            slider.setAccessibleName(f"{name}, slider")
            slider.setToolTip(BOX_NOTE)
            slider.valueChanged.connect(field.setValue)
            fit_width_to_text(field, "000000")
            slider.setMinimumWidth(field.width() * 2)
            grid.addWidget(field_label(name), row, 0)
            grid.addWidget(field, row, 1)
            grid.addWidget(slider, row, 2)
            self.sliders.append(slider)
        note = QLabel(BOX_NOTE)
        note.setObjectName("Hint")
        layout.addWidget(note)
        self.found_label = QLabel()
        layout.addWidget(self.found_label)

        bar, buttons = button_bar(
            primary=("Set", self._set),
            secondary=("Cancel", self.reject),
            extras=[("Use region", self._take_region), ("Default box", self._take_default)],
        )
        self.set_button, self.region_button = buttons["Set"], buttons["Use region"]
        buttons["Default box"].setToolTip("The box an image opens with: a band along its bottom")
        layout.addWidget(bar)
        set_hand_cursor(self)
        self.show_image()
        self.show_region()
        about.setMinimumWidth(bar.sizeHint().width())
        self.setMinimumSize(self.sizeHint())

    def box(self):
        return [field.value() for field in self.fields]

    def _show_box(self, box):
        """Put ``box`` in the fields, as one change."""
        for widgets in (self.fields, self.sliders):
            for widget, value in zip(widgets, box):
                widget.blockSignals(True)
                widget.setValue(value)
                widget.blockSignals(False)
        self._measure()

    def show_image(self):
        """The image is new, or read again: its box is shown if it is another
        than the fields started from, and the noise measured again."""
        image = self._tab.current_image_data
        for widgets in (self.fields, self.sliders):
            for index, widget in enumerate(widgets):
                pixels = image.shape[index // 2]
                widget.blockSignals(True)
                widget.setRange(index % 2, pixels - 1 + index % 2)
                widget.blockSignals(False)
        started_from = (image.shape, list(self._tab.current_rms_box))
        if started_from != self._opened_with:
            self._opened_with = started_from
            self._show_box(self._tab.current_rms_box)
        else:
            self._measure()

    def show_region(self):
        """Whether there is a region to take the box from, now."""
        there = self._tab.current_roi is not None
        self.region_button.setEnabled(there)
        self.region_button.setToolTip(
            "The box round the selected region"
            if there
            else "Draw a region first, with the Rectangle or the Ellipse tool"
        )

    def _edited(self):
        self._show_box(self.box())

    def _take_region(self):
        self._show_box(self._tab.current_roi)

    def _take_default(self):
        self._show_box(default_rms_box(self._tab.current_image_data.shape))

    def _measure(self):
        """Show the box on the image and what is in it."""
        x1, x2, y1, y2 = box = self.box()
        self._layer.rms_box = box
        self._layer.refresh()
        problem = box_problem(box)
        found, measured = statistics(() if problem else self._tab.current_image_data[x1:x2, y1:y2])
        usable = measured >= MIN_BOX_PIXELS
        if problem:
            text = problem
        elif not usable:
            text = f"{measured} measured pixels: {MIN_BOX_PIXELS} are needed"
        else:
            unit = self._tab.value_unit()
            text = f"Box RMS {readable_number(found['RMS'])}{unit and ' ' + unit} · {measured:,} pixels"
        self.found_label.setText(text)
        set_tone(self.found_label, None if usable else "error")
        self.set_button.setEnabled(usable)
        self.set_button.setToolTip(
            "Measure the noise of this image here" if usable else "The box has too few measured pixels"
        )

    def _set(self):
        box = self.box()
        self.accept()  # (the window is done with: closed before the work, not after)
        self._tab.set_rms_box(box)

    def done(self, result):
        self._layer.rms_box = None
        self._layer.refresh()
        super().done(result)
