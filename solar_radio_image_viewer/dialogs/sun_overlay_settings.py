"""
The settings of the Sun grid and of the scale bar.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QCheckBox, QComboBox, QDialog

from ..coordinates.sun_globe import SPACINGS
from ..processing.plot_style import DEFAULT_SCALE_BAR_STYLE, DEFAULT_SUN_GRID_STYLE
from ..processing.sun_artists import ARC, MEGAMETRES, RADII
from ..ui.styles import set_hand_cursor
from ..ui.widgets import button_bar, dialog_layout
from .beam_settings import OVERLAY_LONGEST
from .form import apply_overlay_style, color_combo, field_label, form_block, opacity_spin, width_spin
from .grid_settings import COLORS


def _choice(options, current):
    """A choice among ``options`` [(text, tooltip, data), ...]."""
    combo = QComboBox()
    for text, tip, data in options:
        combo.addItem(text, data)
        combo.setItemData(combo.count() - 1, tip, Qt.ToolTipRole)
    combo.setCurrentIndex(max(combo.findData(current), 0))
    return combo


def _lay_out(dialog, rows, boxes):
    """``rows`` [(name, field), ...] with the check ``boxes`` under them, and
    Apply and Close, as the other overlays' windows have them."""
    layout = dialog_layout(dialog)
    grid = form_block(layout, longest=OVERLAY_LONGEST)
    for row, (name, field) in enumerate(rows):
        grid.addWidget(field_label(name), row, 0)
        grid.addWidget(field, row, 1)
    for row, box in enumerate(boxes, start=len(rows)):
        grid.addWidget(box, row, 1)
    box, _ = button_bar(primary=("Apply", dialog.on_apply), secondary=("Close", dialog.close))
    layout.addWidget(box)
    set_hand_cursor(dialog)


class SunGridSettingsDialog(QDialog):
    """The frame, the spacing and the look of the Sun grid of ``viewer`` (an
    image tab, or the Create Video window)."""

    def __init__(self, viewer=None, style=None):
        super().__init__(viewer)
        self.setWindowTitle("Sun grid settings")
        self.parent_viewer = viewer
        style = {**DEFAULT_SUN_GRID_STYLE, **(style or {})}
        self.frame_combo = _choice(
            (
                ("Stonyhurst", "Longitudes from the meridian facing the Earth, west positive (W30)", "stonyhurst"),
                ("Carrington", "Longitudes that turn with the Sun: a region keeps its own", "carrington"),
            ),
            style["frame"],
        )
        self.frame_combo.setToolTip(
            "What longitudes are counted from: the meridian facing the Earth (Stonyhurst),\n"
            "or one that turns with the Sun (Carrington)"
        )
        self.spacing_combo = _choice(
            [("Auto", "By how large the disk is on screen", "auto"), *((f"{n}°", "", n) for n in SPACINGS)],
            style["spacing"],
        )
        self.spacing_combo.setToolTip("Between one line and the next, in longitude and in latitude")
        self.color_combo = color_combo(COLORS, style["color"], "Of the lines and of the labels on them")
        self.linewidth_spinbox = width_spin(style["linewidth"])
        self.alpha_spinbox = opacity_spin(style["alpha"])
        self.labels_checkbox = QCheckBox("Labels")
        self.labels_checkbox.setToolTip("Write the longitudes and latitudes on the lines, as many as there is room for")
        self.labels_checkbox.setChecked(style["labels"])
        self.limb_checkbox = QCheckBox("Limb")
        self.limb_checkbox.setToolTip("Draw the edge of the disk too; the solar disk, where it is shown, has it")
        self.limb_checkbox.setChecked(style["limb"])
        _lay_out(
            self,
            (
                ("Longitude", self.frame_combo),
                ("Spacing", self.spacing_combo),
                ("Colour", self.color_combo),
                ("Line width", self.linewidth_spinbox),
                ("Opacity", self.alpha_spinbox),
            ),
            (self.labels_checkbox, self.limb_checkbox),
        )

    def on_apply(self):
        """Apply settings without closing dialog."""
        apply_overlay_style(self.parent_viewer, "sun_grid", "Sun grid", self.get_settings())

    def get_settings(self):
        return {
            "frame": self.frame_combo.currentData(),
            "spacing": self.spacing_combo.currentData(),
            "color": self.color_combo.currentData(),
            "linewidth": self.linewidth_spinbox.value(),
            "alpha": self.alpha_spinbox.value(),
            "labels": self.labels_checkbox.isChecked(),
            "limb": self.limb_checkbox.isChecked(),
        }


class ScaleBarSettingsDialog(QDialog):
    """The unit, the corner and the colour of the scale bar of ``viewer``, and
    whether it has a compass."""

    def __init__(self, viewer=None, style=None):
        super().__init__(viewer)
        self.setWindowTitle("Scale bar settings")
        self.parent_viewer = viewer
        style = {**DEFAULT_SCALE_BAR_STYLE, **(style or {})}
        self.unit_combo = _choice(
            (
                ("Auto", "Solar radii in a wide view, minutes and seconds of arc in a close one", "auto"),
                ("Minutes and seconds of arc", "", ARC),
                ("Solar radii", "", RADII),
                ("Megametres", "At the Sun's distance", MEGAMETRES),
            ),
            style["unit"],
        )
        self.unit_combo.setToolTip("What the bar's length is given in; it is always a round number of it")
        self.corner_combo = _choice(
            [(name, "", name.lower()) for name in ("Lower right", "Lower left", "Upper right", "Upper left")],
            style["corner"],
        )
        self.corner_combo.setToolTip("The corner of the view it stands in, beside the beam or a legend that is there")
        self.color_combo = color_combo(("auto", *COLORS), style["color"], "Of the bar, its length and the compass")
        self.color_combo.setItemData(0, "Black or white, whichever stands out where the bar is", Qt.ToolTipRole)
        self.compass_checkbox = QCheckBox("Compass")
        self.compass_checkbox.setToolTip(
            "Show which way north and east are: the sky's, and with them the Sun's north (☉),\n"
            "in RA/Dec; the Sun's in Solar X/Y"
        )
        self.compass_checkbox.setChecked(style["compass"])
        _lay_out(
            self,
            (("Unit", self.unit_combo), ("Corner", self.corner_combo), ("Colour", self.color_combo)),
            (self.compass_checkbox,),
        )

    def on_apply(self):
        """Apply settings without closing dialog."""
        apply_overlay_style(self.parent_viewer, "scale_bar", "Scale bar", self.get_settings())

    def get_settings(self):
        return {
            "unit": self.unit_combo.currentData(),
            "corner": self.corner_combo.currentData(),
            "color": self.color_combo.currentData(),
            "compass": self.compass_checkbox.isChecked(),
        }
