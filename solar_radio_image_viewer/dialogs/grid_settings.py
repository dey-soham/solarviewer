"""
The coordinate grid's settings: its colour, line style and opacity.
"""

from PyQt5.QtWidgets import QDialog

from ..ui.widgets import button_bar, dialog_layout
from ..ui.styles import set_hand_cursor
from .beam_settings import OVERLAY_LONGEST
from .form import apply_overlay_style, color_combo, field_label, form_block, line_style_combo, opacity_spin

COLORS = ("white", "black", "red", "green", "blue", "cyan", "magenta", "yellow", "gray")


class GridSettingsDialog(QDialog):
    """Dialog for configuring grid display settings."""

    def __init__(self, parent=None, grid_style=None):
        super().__init__(parent)
        self.setWindowTitle("Coordinate grid settings")
        self.parent_viewer = parent
        style = grid_style or {}
        layout = dialog_layout(self)
        grid = form_block(layout, longest=OVERLAY_LONGEST)
        self.color_combo = color_combo(COLORS, style.get("color", "white"), "Of the lines, not of the numbers at the axes")
        self.linestyle_combo = line_style_combo(style.get("linestyle", "--"), "Of the lines across the image")
        self.alpha_spinbox = opacity_spin(style.get("alpha", 0.5))
        for row, (name, field) in enumerate((
            ("Colour", self.color_combo),
            ("Line style", self.linestyle_combo),
            ("Opacity", self.alpha_spinbox),
        )):
            grid.addWidget(field_label(name), row, 0)
            grid.addWidget(field, row, 1)
        box, _ = button_bar(primary=("Apply", self.on_apply), secondary=("Close", self.close))
        layout.addWidget(box)
        set_hand_cursor(self)

    def on_apply(self):
        """Apply settings without closing dialog."""
        apply_overlay_style(self.parent_viewer, "grid", "Coordinate grid", self.get_settings())

    def get_settings(self):
        """Return the current settings."""
        return {
            "color": self.color_combo.currentData(),
            "linestyle": self.linestyle_combo.currentData(),
            "alpha": self.alpha_spinbox.value(),
        }
