"""
The solar disk's settings: its look, the plasma levels about it and its place
on the main window's image; and a window without the place (used by the Create
Video window).
"""

import math

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..processing.plasma import HARMONICS, MODELS, emission_height
from ..processing.plot_style import DEFAULT_SOLAR_DISK_STYLE, USUAL_DIAMETER
from ..ui.widgets import DecimalSpinBox, button_bar, dialog_layout
from ..ui.styles import SPACE_M, set_hand_cursor
from .beam_settings import OVERLAY_LONGEST
from .form import apply_overlay_style, color_combo, field_label, form_block, line_style_combo, opacity_spin, width_spin

_COLORS = ["yellow", "white", "red", "green", "blue", "cyan", "magenta", "black"]


class SolarDiskStyleWidget(QWidget):
    """Colour, line style, width, opacity and centre marker of the disk."""

    def __init__(self, style, parent=None):
        super().__init__(parent)
        # A style without show_center shows the centre (as the main window did)
        style = {**DEFAULT_SOLAR_DISK_STYLE, **style, "show_center": style.get("show_center", True)}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        grid = form_block(layout, longest=OVERLAY_LONGEST)

        extra = [] if style["color"] in _COLORS else [style["color"]]
        self.color_combo = color_combo(_COLORS + extra, style["color"], "Of the disk, its centre and the plasma levels")
        self.linestyle_combo = line_style_combo(
            style["linestyle"], "Of the disk (of the plasma levels, the harmonic's are dotted)"
        )
        self.linewidth_spinbox = width_spin(style["linewidth"])
        self.alpha_spinbox = opacity_spin(style["alpha"])
        for row, (name, field) in enumerate((
            ("Colour", self.color_combo),
            ("Line style", self.linestyle_combo),
            ("Line width", self.linewidth_spinbox),
            ("Opacity", self.alpha_spinbox),
        )):
            grid.addWidget(field_label(name), row, 0)
            grid.addWidget(field, row, 1)

        self.show_center_checkbox = QCheckBox("Show centre marker (+)")
        self.show_center_checkbox.setToolTip("Mark the Sun's centre with a small cross")
        self.show_center_checkbox.setChecked(style["show_center"])
        grid.addWidget(self.show_center_checkbox, 4, 1)

    def get_style(self):
        return {
            "color": self.color_combo.currentData(),
            "linestyle": self.linestyle_combo.currentData(),
            "linewidth": self.linewidth_spinbox.value(),
            "alpha": self.alpha_spinbox.value(),
            "show_center": self.show_center_checkbox.isChecked(),
        }


def density_model_combo(current):
    """A choice of plasma.MODELS, each with its source."""
    combo = QComboBox()
    for name, model in MODELS.items():
        combo.addItem(name, name)
        combo.setItemData(combo.count() - 1, f"{model.source}\n{model.formula}", Qt.ToolTipRole)
    combo.setCurrentIndex(max(combo.findData(current), 0))
    combo.setToolTip(
        "The electron density of the corona against height, by which a frequency\n"
        "comes from a height; each model in the list says where it is from"
    )
    return combo


def density_times_spin(value):
    """A field for how many times as dense as its model the corona is."""
    spin = DecimalSpinBox()
    spin.setRange(0.1, 100.0)
    spin.setDecimals(1)
    spin.setPrefix("× ")
    spin.setValue(value)
    spin.setToolTip(
        "How many times as dense as the model the corona is taken to be:\n"
        "1 is the model itself, 2 to 4 are usual over active regions"
    )
    return spin


class PlasmaLevelsWidget(QWidget):
    """Which plasma levels are drawn about the disk, and by which model.
    ``unknown`` is said where the frequency they are for is not known."""

    def __init__(self, style, unknown):
        super().__init__()
        self._unknown = unknown
        style = {**DEFAULT_SOLAR_DISK_STYLE, **style}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        grid = form_block(layout, longest=OVERLAY_LONGEST)
        self.level_boxes = {}
        boxes = QHBoxLayout()
        boxes.setSpacing(SPACE_M)
        for number, letter, name in HARMONICS:
            box = QCheckBox(name)
            box.setToolTip(
                f"A circle ({letter}) where the plasma frequency is "
                + ("the image's frequency" if number == 1 else "half the image's frequency")
            )
            box.setChecked(number in style["plasma_levels"])
            boxes.addWidget(box)
            self.level_boxes[number] = box
        boxes.addStretch()
        self.model_combo = density_model_combo(style["density_model"])
        self.times_spin = density_times_spin(style["density_times"])
        grid.addWidget(field_label("Circles"), 0, 0)
        grid.addLayout(boxes, 0, 1)
        for row, (name, field) in enumerate((("Model", self.model_combo), ("Density", self.times_spin)), start=1):
            grid.addWidget(field_label(name), row, 0)
            grid.addWidget(field, row, 1)
        self.heights_label = QLabel()
        self.heights_label.setObjectName("Hint")
        self.heights_label.setWordWrap(True)
        layout.addWidget(self.heights_label)
        self.model_combo.currentIndexChanged.connect(self._say_heights)
        self.times_spin.valueChanged.connect(self._say_heights)
        self.show_frequency(None)

    def show_frequency(self, frequency):
        """Say where the levels are for ``frequency`` (MHz, or None)."""
        self._frequency = frequency
        self._say_heights()

    def _say_heights(self, *_):
        frequency = self._frequency
        if frequency is None:
            self.heights_label.setText(self._unknown)
            return
        style, words = self.get_style(), []
        for number, _letter, name in HARMONICS:
            height = emission_height(frequency, number, style["density_model"], style["density_times"])
            words.append(f"{name.lower()} at {height:.2f}\u00a0R☉" if height else f"{name.lower()} not in this model")
        self.heights_label.setText(f"{frequency:.2f}\u00a0MHz: {', '.join(words)}, from the Sun's centre.")

    def get_style(self):
        return {
            "plasma_levels": [number for number, box in self.level_boxes.items() if box.isChecked()],
            "density_model": self.model_combo.currentData(),
            "density_times": self.times_spin.value(),
        }


def _tabs(*pages):
    """The ``pages`` (name, content) as tabs, each with its content on top."""
    tabs = QTabWidget()
    for name, content in pages:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, SPACE_M, 0, 0)
        page_layout.addWidget(content)
        page_layout.addStretch()
        tabs.addTab(page, name)
    return tabs


class SolarDiskStyleDialog(QDialog):
    """The solar disk's look and its plasma levels, applied to
    ``parent.solar_disk_style`` like BeamSettingsDialog applies the beam style."""

    def __init__(self, parent=None, solar_disk_style=None):
        super().__init__(parent)
        self.setWindowTitle("Solar disk style")
        self.parent_viewer = parent
        layout = dialog_layout(self)
        self.style_widget = SolarDiskStyleWidget(solar_disk_style or {}, self)
        self.plasma_widget = PlasmaLevelsWidget(solar_disk_style or {}, "For each frame at its own frequency.")
        layout.addWidget(_tabs(("Style", self.style_widget), ("Plasma levels", self.plasma_widget)))
        box, _ = button_bar(primary=("Apply", self.on_apply), secondary=("Close", self.close))
        layout.addWidget(box)
        set_hand_cursor(self)

    def on_apply(self):
        """Apply settings without closing dialog."""
        apply_overlay_style(self.parent_viewer, "solar_disk", "Solar disk", self.get_settings())

    def get_settings(self):
        return {**self.style_widget.get_style(), **self.plasma_widget.get_style()}


class SolarDiskDialog(QDialog):
    """The look and the place of the solar disk of ``viewer`` (an image tab).
    Apply calls ``apply(style, own)``: ``own`` is the ((x, y), diameter)
    typed, or None for where the image says the Sun is."""

    def __init__(self, viewer, apply):
        super().__init__(viewer)
        self._viewer = viewer
        self._placed = None  # (centre, diameter) of the user's that the fields show
        self.setWindowTitle("Solar disk settings")
        layout = dialog_layout(self)
        self.style_widget = SolarDiskStyleWidget(viewer.solar_disk_style)
        self.plasma_widget = PlasmaLevelsWidget(
            viewer.solar_disk_style, "This image is not at a radio frequency: it has no plasma levels."
        )
        layout.addWidget(_tabs(
            ("Style", self.style_widget), ("Position", self._position()), ("Plasma levels", self.plasma_widget)
        ))
        box, _ = button_bar(
            primary=(
                "Apply",
                lambda: apply({**self.style_widget.get_style(), **self.plasma_widget.get_style()}, self._own()),
            ),
            secondary=("Close", self.close),
        )
        layout.addWidget(box)
        set_hand_cursor(self)
        self.show_image()

    def _position(self):
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_M)
        self.auto_checkbox = QCheckBox("Where the image says the Sun is")
        self.auto_checkbox.setToolTip(
            "From the image's coordinates and its observation time.\nUntick to place the disk yourself."
        )
        self.auto_checkbox.setChecked(self._viewer.solar_disk_auto_compute)
        self.auto_checkbox.toggled.connect(self.show_image)
        layout.addWidget(self.auto_checkbox)
        self.found_label = QLabel()
        self.found_label.setObjectName("Hint")
        self.found_label.setWordWrap(True)
        layout.addWidget(self.found_label)

        grid = form_block(layout, longest=OVERLAY_LONGEST)
        self.fields = []
        for row, (name, tip, low, high, step, unit) in enumerate((
            ("Centre X", "The Sun's centre in pixels of the image shown, counted from 0", -1e5, 1e5, 1.0, " px"),
            ("Centre Y", "The Sun's centre in pixels of the image shown, counted from 0", -1e5, 1e5, 1.0, " px"),
            ("Diameter", "The disk's diameter on the sky; the Sun's is 31.5 to 32.6 arcmin", 1.0, 1e3, 0.1, " arcmin"),
        )):
            field = DecimalSpinBox()
            field.setRange(low, high)
            field.setDecimals(2)
            field.setSingleStep(step)
            field.setSuffix(unit)
            field.setToolTip(tip)
            grid.addWidget(field_label(name), row, 0)
            grid.addWidget(field, row, 1)
            self.fields.append(field)
        self._diameter_tip = field.toolTip()
        return content

    def show_image(self, *_):
        """Where the disk and its plasma levels are on the image shown now."""
        viewer, auto = self._viewer, self.auto_checkbox.isChecked()
        self.plasma_widget.show_frequency(viewer.image_frequency())
        for field in self.fields:
            field.setEnabled(not auto)
        diameter_field, scaled = self.fields[2], viewer.current_wcs is not None
        diameter_field.setEnabled(not auto and scaled)
        diameter_field.setToolTip(
            self._diameter_tip if scaled else "This image has no scale on the sky: the disk is drawn a quarter of it wide"
        )
        centre, diameter, words = viewer.sun_on_image()
        there = centre is not None and all(map(math.isfinite, centre))
        if auto:
            middle = [(n - 1) / 2 for n in viewer.current_image_data.shape]
            self._fill(centre if there else middle, diameter or USUAL_DIAMETER)
        elif not viewer.solar_disk_auto_compute:
            # Placed by the user: moved with the image's pixels since, perhaps
            placed = viewer.solar_disk_center, viewer.solar_disk_diameter_arcmin
            if placed != self._placed:
                self._placed = placed
                self._fill(*placed)
        if centre is None:
            words = f"Not known, as {words}. The disk is drawn at the image centre."
        elif not there:
            words = "The Sun is not on this image's sky: no disk is drawn."
        self.found_label.setText(
            words if auto else "In pixels of the image shown, as the cursor's position is, and minutes of arc."
        )

    def _fill(self, centre, diameter):
        for field, value in zip(self.fields, (*centre, diameter)):
            field.setValue(value)

    def _own(self):
        if self.auto_checkbox.isChecked():
            return None
        x, y, diameter = (field.value() for field in self.fields)
        return (x, y), diameter
