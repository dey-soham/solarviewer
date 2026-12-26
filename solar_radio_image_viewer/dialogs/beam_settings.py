"""
The beam's settings: its colours, edge width and opacity.
"""

from PyQt5.QtWidgets import QDialog

from ..ui.widgets import button_bar, dialog_layout
from ..ui.styles import set_hand_cursor
from .form import apply_overlay_style, color_combo, field_label, form_block, opacity_spin, width_spin

# The longest row name of the overlays' settings (beam, grid, solar disk),
# so that their fields start at one place
OVERLAY_LONGEST = "Edge colour"

COLORS = ("black", "white", "red", "green", "blue", "cyan", "magenta", "yellow", "gray")


class BeamSettingsDialog(QDialog):
    """Dialog for configuring beam display settings."""

    def __init__(self, parent=None, beam_style=None):
        super().__init__(parent)
        self.setWindowTitle("Beam settings")
        self.parent_viewer = parent
        style = beam_style or {}
        layout = dialog_layout(self)
        # One block, as the other overlays' settings (four rows need no
        # headings), its fields where theirs are
        grid = form_block(layout, longest=OVERLAY_LONGEST)
        self.edge_combo = color_combo(COLORS, style.get("edgecolor", "black"), "Of the line round the beam")
        self.face_combo = color_combo(COLORS, style.get("facecolor", "white"), "Of the beam within that line")
        self.linewidth_spinbox = width_spin(style.get("linewidth", 1.5))
        self.alpha_spinbox = opacity_spin(style.get("alpha", 0.4))
        for row, (name, field) in enumerate((
            ("Edge colour", self.edge_combo),
            ("Fill colour", self.face_combo),
            ("Edge width", self.linewidth_spinbox),
            ("Opacity", self.alpha_spinbox),
        )):
            grid.addWidget(field_label(name), row, 0)
            grid.addWidget(field, row, 1)
        box, _ = button_bar(primary=("Apply", self.on_apply), secondary=("Close", self.close))
        layout.addWidget(box)
        set_hand_cursor(self)

    def on_apply(self):
        """Apply settings without closing dialog."""
        apply_overlay_style(self.parent_viewer, "beam", "Beam", self.get_settings())

    def get_settings(self):
        """Return the current settings."""
        return {
            "edgecolor": self.edge_combo.currentData(),
            "facecolor": self.face_combo.currentData(),
            "linewidth": self.linewidth_spinbox.value(),
            "alpha": self.alpha_spinbox.value(),
        }
