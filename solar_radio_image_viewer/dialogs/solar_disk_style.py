"""
The solar disk's settings: its look and its place on the main window's image,
and a window with only its look (used by the Create Video window).
"""

import math

from PyQt5.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QLabel,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..processing.plot_style import DEFAULT_SOLAR_DISK_STYLE, USUAL_DIAMETER
from ..ui.widgets import button_bar, dialog_layout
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
        self.color_combo = color_combo(_COLORS + extra, style["color"])
        self.linestyle_combo = line_style_combo(style["linestyle"])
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


class SolarDiskStyleDialog(QDialog):
    """Solar disk style alone, applied to ``parent.solar_disk_style`` like
    BeamSettingsDialog applies the beam style."""

    def __init__(self, parent=None, solar_disk_style=None):
        super().__init__(parent)
        self.setWindowTitle("Solar disk style")
        self.parent_viewer = parent
        layout = dialog_layout(self)
        self.style_widget = SolarDiskStyleWidget(solar_disk_style or {}, self)
        layout.addWidget(self.style_widget)
        box, _ = button_bar(primary=("Apply", self.on_apply), secondary=("Close", self.close))
        layout.addWidget(box)
        set_hand_cursor(self)

    def on_apply(self):
        """Apply settings without closing dialog."""
        apply_overlay_style(self.parent_viewer, "solar_disk", "Solar disk", self.get_settings())

    def get_settings(self):
        return self.style_widget.get_style()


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
        tabs = QTabWidget()
        self.style_widget = SolarDiskStyleWidget(viewer.solar_disk_style)
        for name, content in (("Style", self.style_widget), ("Position", self._position())):
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, SPACE_M, 0, 0)
            page_layout.addWidget(content)
            page_layout.addStretch()
            tabs.addTab(page, name)
        layout.addWidget(tabs)
        box, _ = button_bar(
            primary=("Apply", lambda: apply(self.style_widget.get_style(), self._own())),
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
            field = QDoubleSpinBox()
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
        """Where the disk is on the image shown now."""
        viewer, auto = self._viewer, self.auto_checkbox.isChecked()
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
