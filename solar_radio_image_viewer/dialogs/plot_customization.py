"""
The plot's look: its labels, font sizes, colours, tick marks and margins, of
the main window's image or of a video's frames.
"""

from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon, QPixmap

from ..processing.plot_style import DEFAULT_PLOT_SETTINGS
from ..ui.controls import Switch
from ..ui.icons import set_icon
from ..ui.widgets import DecimalSpinBox, button_bar, dialog_layout, segmented
from ..ui.styles import SPACE_M, set_hand_cursor, theme_manager, themed
from .form import field_label, form_block, swatch_icon, width_spin

SWATCH_SIZE = 14
_CHOOSE = "choose"  # the colour drop-downs' Choose… item
# The longest row name of all three tabs, so their fields line up
LONGEST = "Figure background"

# The rows of each block: (name, the setting's key, ...)
LABELS = (
    ("X axis", "xlabel", "Empty: named after the image's coordinates"),
    ("Y axis", "ylabel", "Empty: named after the image's coordinates"),
    ("Title", "title", "Empty: the observation's time and frequency. A space: no title"),
    ("Colorbar", "colorbar_label", "Empty: the unit of the values"),
)
FONTS = (
    ("Axis labels", "axis_label_fontsize"),
    ("Axis ticks", "axis_tick_fontsize"),
    ("Title", "title_fontsize"),
    ("Colorbar", "colorbar_label_fontsize"),
    ("Colorbar ticks", "colorbar_tick_fontsize"),
)
COLOURS = (
    ("Plot background", "plot_bg_color", "Behind the image, and in its blank pixels"),
    ("Figure background", "figure_bg_color", "Around the image"),
    ("Text", "text_color", "The title, the axis labels and the numbers"),
    ("Ticks", "tick_color", "The tick marks of the axes and the colorbar"),
    ("Border", "border_color", "The frame of the image and of the colorbar"),
)
# (a left or bottom margin never crosses a right or top one)
MARGINS = (
    ("Left", "pad_left", 0.0, 0.45, "Where the image starts, from 0 at the figure's left edge to 1 at its right"),
    ("Right", "pad_right", 0.55, 1.0, "Where the image may end, from 0 at the figure's left edge to 1 at its right.\n"
                                      "The colorbar beside it always keeps its room"),
    ("Top", "pad_top", 0.55, 1.0, "Where the image ends, from 0 at the figure's bottom to 1 at its top"),
    ("Bottom", "pad_bottom", 0.0, 0.45, "Where the image starts, from 0 at the figure's bottom to 1 at its top"),
)


class PlotCustomizationDialog(QDialog):
    """Edits the plot's look ``settings`` (see DEFAULT_PLOT_SETTINGS).

    With ``apply``, a function taking the settings, the window stays open and
    its Apply calls that; without, it is answered with OK or Cancel."""

    def __init__(self, parent=None, settings=None, apply=None):
        super().__init__(parent)
        self.setWindowTitle("Plot style")
        self.fields = {}  # the widget of each setting
        self._colors = {}  # the colour rows' choices

        layout = dialog_layout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._text_page(of_an_image=apply is not None), "Text")
        self.tabs.addTab(self._style_page(), "Style")
        self.tabs.addTab(self._margins_page(), "Margins")
        layout.addWidget(self.tabs)
        if apply is not None:
            main = dict(primary=("Apply", lambda: apply(self.get_settings())), secondary=("Close", self.close))
        else:
            main = dict(primary=("OK", self.accept), secondary=("Cancel", self.reject))
        bar, buttons = button_bar(**main, extras=[("Reset to defaults", self.reset_to_defaults)])
        buttons["Reset to defaults"].setToolTip("Text, style and margins as SolarViewer comes with them")
        layout.addWidget(bar)

        self._show({**DEFAULT_PLOT_SETTINGS, **(settings or {})})
        themed(self, self._paint_swatches)
        set_hand_cursor(self)

    # ---------- The tabs ----------

    @staticmethod
    def _page():
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, SPACE_M, 0, 0)
        layout.setSpacing(SPACE_M)
        return page, layout

    def _add(self, grid, place, name, key, field, tip):
        """The row ``name`` for the setting ``key``: two in a line."""
        self.fields[key] = field
        field.setToolTip(tip)
        grid.addWidget(field_label(name), place // 2, 2 * (place % 2))
        grid.addWidget(field, place // 2, 2 * (place % 2) + 1)

    def _text_page(self, of_an_image):
        page, layout = self._page()
        grid = form_block(layout, "Labels", pairs=2, longest=LONGEST)
        for place, (name, key, tip) in enumerate(LABELS):
            edit = QLineEdit()
            edit.setPlaceholderText("Auto")
            self._add(grid, place, name, key, edit, tip)
        if of_an_image:
            # (they would misname another)
            note = QLabel("The title is this image's only, the other labels last while its coordinates and unit do.")
            note.setObjectName("Hint")
            layout.addWidget(note)

        grid = form_block(layout, "Font sizes", pairs=2, longest=LONGEST)
        for place, (name, key) in enumerate(FONTS):
            size = QSpinBox()
            size.setRange(4, 50)
            self._add(grid, place, name, key, size, "In points")
        smaller, larger = QPushButton(), QPushButton()
        for button, icon, step, tip in ((smaller, "minus", -1, "smaller"), (larger, "plus", 1, "larger")):
            set_icon(button, icon)
            button.setToolTip(f"All font sizes one point {tip}")
            button.setAccessibleName(f"All font sizes {tip}")
            button.setAutoDefault(False)
            button.clicked.connect(lambda _=False, step=step: self._scale_fonts(step))
        grid.addWidget(field_label("Scale all"), 2, 2)
        row = QHBoxLayout()
        row.addWidget(segmented([smaller, larger]))
        row.addStretch()
        grid.addLayout(row, 2, 3)
        layout.addStretch()
        return page

    def _style_page(self):
        page, layout = self._page()
        grid = form_block(layout, "Colours", pairs=2, longest=LONGEST)
        for place, (name, key, tip) in enumerate(COLOURS):
            combo = QComboBox()
            combo.activated.connect(lambda index, key=key, name=name: self._color_chosen(key, name, index))
            self._add(grid, place, name, key, combo, tip)
        self._add(grid, 5, "Border width", "border_width", width_spin(1.0), "In points")

        grid = form_block(layout, "Tick marks", pairs=2, longest=LONGEST)
        direction, length = QComboBox(), QSpinBox()
        direction.addItem("In", "in")
        direction.addItem("Out", "out")
        length.setRange(1, 20)
        self._add(grid, 0, "Direction", "tick_direction", direction, "Into the image, or out of it")
        self._add(grid, 1, "Length", "tick_length", length, "In points")
        self._add(grid, 2, "Width", "tick_width", width_spin(1.0), "In points")
        layout.addStretch()
        return page

    def _margins_page(self):
        page, layout = self._page()
        auto = Switch("Fit margins automatically")
        auto.setToolTip("Leave just the room the labels, the numbers and the colorbar need")
        self.fields["use_tight_layout"] = auto
        layout.addWidget(auto)
        grid = form_block(layout, "Margins (fraction of the figure)", pairs=2, longest=LONGEST)
        for place, (name, key, low, high, tip) in enumerate(MARGINS):
            margin = DecimalSpinBox()
            margin.setRange(low, high)
            margin.setSingleStep(0.01)
            margin.setDecimals(3)
            self._add(grid, place, name, key, margin, tip)
            auto.toggled.connect(margin.setDisabled)
        layout.addStretch()
        return page

    # ---------- Colours ----------

    def _fill_color_choice(self, key):
        """``key``'s drop-down with its colour current: Auto, the colour
        chosen (if any), and Choose… for another."""
        combo, color = self.fields[key], self._colors[key]
        combo.clear()
        combo.addItem("Auto", "auto")
        combo.setItemData(0, "Follow the theme", Qt.ToolTipRole)
        if color != "auto":
            combo.addItem("Transparent" if color == "transparent" else color, color)
        combo.addItem("Choose…", _CHOOSE)
        combo.setCurrentIndex(max(combo.findData(color), 0))
        self._paint_swatches(theme_manager.palette)

    def _color_chosen(self, key, name, index):
        color = self.fields[key].itemData(index)
        if color == _CHOOSE:
            color = self._pick_color(self._colors[key], f"{name}: colour")
        if color:
            self._colors[key] = color
        self._fill_color_choice(key)

    def _paint_swatches(self, palette):
        """Each colour's swatch; an empty one for auto and transparent,
        which have none to show, and a blank for Choose…, so the names
        line up."""
        blank = QPixmap(SWATCH_SIZE, SWATCH_SIZE)
        blank.fill(Qt.transparent)
        for key in self._colors:
            combo = self.fields[key]
            for index in range(combo.count()):
                color = combo.itemData(index)
                if color == _CHOOSE:
                    combo.setItemIcon(index, QIcon(blank))
                    continue
                fill = palette["surface"] if color in ("auto", "transparent") else color
                combo.setItemIcon(index, swatch_icon(fill, palette["text_3"], SWATCH_SIZE))

    def _pick_color(self, color, title):
        """The colour chosen starting from ``color``, or None."""
        from PyQt5.QtWidgets import QColorDialog
        from PyQt5.QtGui import QColor

        initial = (
            QColor(color)
            if color not in ("auto", "transparent")
            else QColor(theme_manager.palette["canvas"])
        )
        dialog = QColorDialog(initial, self)
        dialog.setWindowTitle(title)
        dialog.setOption(QColorDialog.DontUseNativeDialog, True)

        # Hide the "Pick Screen Color" button
        for btn in dialog.findChildren(QPushButton):
            if "pick" in btn.text().lower() or "screen" in btn.text().lower():
                btn.hide()

        if dialog.exec_() == QColorDialog.Accepted:
            return dialog.selectedColor().name()
        return None

    # ---------- The settings ----------

    def _scale_fonts(self, step):
        for _name, key in FONTS:
            self.fields[key].stepBy(step)

    def reset_to_defaults(self):
        self._show(DEFAULT_PLOT_SETTINGS)

    def _show(self, settings):
        """Put ``settings`` in the fields."""
        for _name, key, _tip in COLOURS:
            self._colors[key] = settings[key]
            self._fill_color_choice(key)
        for key, field in self.fields.items():
            if isinstance(field, QLineEdit):
                field.setText(settings[key])
            elif isinstance(field, QCheckBox):
                field.setChecked(settings[key])
            elif not isinstance(field, QComboBox):
                field.setValue(settings[key])
        direction = self.fields["tick_direction"]
        direction.setCurrentIndex(max(direction.findData(settings["tick_direction"]), 0))

    def get_settings(self):
        """Return the current settings as a dictionary."""
        settings = dict(self._colors, tick_direction=self.fields["tick_direction"].currentData())
        for key, field in self.fields.items():
            if isinstance(field, QLineEdit):
                settings[key] = field.text()
            elif isinstance(field, QCheckBox):
                settings[key] = field.isChecked()
            elif not isinstance(field, QComboBox):
                settings[key] = field.value()
        return settings
