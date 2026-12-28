"""
Title, labels and fonts: what is written round the image, and how, and the ground
it stands on, of the main window's picture or of a video's frames.

In the main window each change is drawn at once (ui/live_window.py). Save video
asks with ``exec_()``, and takes ``get_settings()``.
"""

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QButtonGroup, QComboBox, QLabel, QLineEdit, QPushButton, QSpinBox

from ..core.contours import image_words
from ..processing.plot_style import DEFAULT_PLOT_SETTINGS
from ..ui.controls import OnceLetGo, Switch
from ..ui.icons import tile_icon
from ..ui.live_window import LiveWindow
from ..ui.styles import CONTROL_HEIGHT, FONT_CAPTION, SPACE_L, set_hand_cursor, theme_manager, themed
from ..ui.widgets import DecimalSpinBox, segmented
from ..ui.work_window import COLUMN
from .form import width_spin

WIDE = SPACE_L + COLUMN + SPACE_L
_CHOOSE = "choose"  # the item "Choose…" of a list of colours

# The rows of each block: (name, the setting's key, ...)
LABELS = (
    ("Title", "title", "Empty: a figure says what the image is and when it was taken; on the screen the header "
                       "does. A single space: no title in a figure either"),
    ("X axis", "xlabel", "Empty: what the image's coordinates call it"),
    ("Y axis", "ylabel", "Empty: what the image's coordinates call it"),
    ("Colorbar", "colorbar_label", "Empty: the unit of the values"),
)  # fmt: skip
FONTS = (
    ("Title", "title_fontsize"),
    ("Axis names", "axis_label_fontsize"),
    ("Axis numbers", "axis_tick_fontsize"),
    ("Colorbar", "colorbar_label_fontsize"),
    ("Its numbers", "colorbar_tick_fontsize"),
)
GROUNDS = (
    ("Theme", "auto", "The ground of the window: dark in the dark theme, light in the light one"),
    ("White", "white", "White round the image and behind it, with dark text, in either theme"),
    ("Black", "black", "Black round the image and behind it, with light text, in either theme"),
)
GROUND = ("figure_bg_color", "plot_bg_color")
COLOURS = (  # (those of the ground first)
    ("Around image", "figure_bg_color", "The ground that the text stands on"),
    ("Behind image", "plot_bg_color", "Where the image has no values, and beside one that is zoomed out"),
    ("Text", "text_color", "The title, the names of the axes and the numbers. Automatic: dark on a light ground, light on a dark one"),
    ("Ticks", "tick_color", "The tick marks of the axes and of the colorbar. Automatic: as the ground needs them"),
    ("Frame", "border_color", "The line round the image and round the colorbar. Automatic: as the ground needs it"),
)
# (each is the room at its side, in per cent of the picture; the settings have
# those at the right and the top as where the image ends: "pad_right" 0.9)
MARGINS = (
    ("Left", "pad_left", "Room at the left of the image, in per cent of the picture's width"),
    ("Right", "pad_right", "Room at the right, in per cent of the picture's width. The colorbar keeps what it needs in any case"),
    ("Top", "pad_top", "Room over the image, in per cent of the picture's height"),
    ("Bottom", "pad_bottom", "Room under the image, in per cent of the picture's height"),
)
FROM_THE_FAR_SIDE = ("pad_right", "pad_top")


class PlotCustomizationDialog(LiveWindow):
    """Edits the look of a plot (see DEFAULT_PLOT_SETTINGS): with ``live`` that of the
    image in the tab ``parent``, or else ``settings`` (None: the usual ones)."""

    least = QSize(WIDE, 360)

    def __init__(self, parent=None, settings=None, live=False):
        super().__init__(
            parent, "Title, labels and fonts", "The picture", remembers="plot style", size=(WIDE, 620), live=live
        )
        self.result_area.hide()  # (that is the picture)
        self.setFixedWidth(WIDE)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, False)
        self.fields = {}  # the widget of each setting
        self._colors = {}  # the colour chosen in each of the lists of them
        self._given = {**DEFAULT_PLOT_SETTINGS, **((parent.plot_style() if live else settings) or {})}
        self._was = parent.plot_look() if live else None
        self._labels_of = {}  # what each of the words typed is said of

        self._first_rows()
        self._each_text()
        self._colours()
        self._ticks()
        self._margins()
        self.add_action("Reset", self.reset_to_defaults).setToolTip("The words, sizes and colours that SolarViewer gives by itself")
        if not live:
            self.set_subject("On each frame of the video")
        self._show(self._given)
        self.show_image()
        themed(self, self._paint_swatches)
        set_hand_cursor(self)

    # ----------------------------------------------------------- its rows
    def _first_rows(self):
        self.text_size = self._size_spin("Of the names of the axes. All other text becomes larger or smaller with it")
        self.text_size.valueChanged.connect(self._scale_fonts)
        self.add_row("Text size", self.text_size)
        self._size_hint = self.add_row("", _hint(
            f"Until you change it: {FONT_CAPTION} pt on the screen, {DEFAULT_PLOT_SETTINGS['axis_label_fontsize']} pt in a figure."
        ))
        self._follow_sizes = OnceLetGo(self._show_size_hint, self)  # (what is under it moves up as it goes)
        self.ground_buttons = {}
        group = QButtonGroup(self)
        for name, color, tip in GROUNDS:
            button = self.ground_buttons[color] = QPushButton(name)
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setToolTip(tip)
            button.clicked.connect(lambda _on, color=color: self._ground_chosen(color))
            group.addButton(button)
        self._grounds = group
        self.add_row("Ground", segmented(self.ground_buttons.values(), stretch=True))
        for name, key, tip in LABELS:
            edit = self.fields[key] = QLineEdit()
            edit.setToolTip(tip)
            edit.textEdited.connect(self.typing)
            edit.editingFinished.connect(self.take_typed)
            self.add_row(name, edit)
        if self.live:  # (they would misname another)
            self.add_row("", _hint("The title is for this image only, a name for all in the same coordinates or unit."))

    def _add(self, block, name, key, field, tip):
        """The row ``name`` for the setting ``key``."""
        self.fields[key] = field
        field.setToolTip(tip)
        return block.add_row(name, field)

    def _size_spin(self, tip):
        size = QSpinBox()
        size.setRange(4, 50)
        size.setSuffix(" pt")
        size.setKeyboardTracking(False)
        size.setToolTip(tip)
        return size

    def _each_text(self):
        block = self.add_block("Each text by itself", "sizes")
        block.heading.setToolTip("The size of the title, of the names and of the numbers")
        for name, key in FONTS:
            size = self._size_spin("")
            size.valueChanged.connect(self.changed)
            self._add(block, name, key, size, "Its size in points")

    def _colours(self):
        block = self.add_block("Colours", "colours")
        block.heading.setToolTip("Of the ground, the text and the lines round the image")
        for name, key, tip in COLOURS:
            combo = QComboBox()
            combo.activated.connect(lambda index, key=key, name=name: self._color_chosen(key, name, index))
            self._add(block, name, key, combo, tip)

    def _ticks(self):
        block = self.add_block("Ticks and frame", "ticks")
        block.heading.setToolTip("How long the tick marks are, and how wide the lines round the image")
        direction, length = QComboBox(), QSpinBox()
        direction.addItem("Outwards", "out")
        direction.addItem("Inwards", "in")
        direction.currentIndexChanged.connect(self.changed)
        length.setRange(1, 20)
        length.setSuffix(" pt")
        self._add(block, "Ticks", "tick_direction", direction, "Into the image, or out of it")
        self._add(block, "Their length", "tick_length", length, "In points")
        self._add(block, "Their width", "tick_width", width_spin(1.0), "In points")
        self._add(block, "Frame", "border_width", width_spin(1.0), "How wide the line round the image is, in points")
        for key in ("tick_length", "tick_width", "border_width"):
            self.fields[key].setKeyboardTracking(False)
            self.fields[key].valueChanged.connect(self.changed)
        for key in ("tick_width", "border_width"):
            self.fields[key].setSuffix(" pt")

    def _margins(self):
        block = self.add_block("Margins", "margins")
        block.heading.setToolTip("How much room there is round the image")
        auto = Switch("As much as the text needs")
        auto.setFixedHeight(CONTROL_HEIGHT)
        auto.toggled.connect(self._margins_switched)
        self._add(block, "", "use_tight_layout", auto, "Off: margins that you give, which stay whatever the text is")
        self._margin_rows = []
        for name, key, tip in MARGINS:
            margin = DecimalSpinBox()
            margin.setRange(0.0, 45.0)
            margin.setDecimals(1)
            margin.setSuffix(" %")
            margin.setKeyboardTracking(False)
            margin.valueChanged.connect(self.changed)
            self._margin_rows.append(self._add(block, name, key, margin, tip))

    # ------------------------------------------------------------- a change
    def draw(self):
        self._say_what_is_set()
        if self.live:
            self.parent().set_plot_style(self.get_settings())

    def is_changed(self):
        return self.parent().plot_look() != self._was

    def take_back(self):
        self.parent().take_back_plot_look(self._was)

    def _scale_fonts(self, size):
        """All text by as much as that of the names of the axes."""
        if self.filling:
            return
        step = size - self.fields["axis_label_fontsize"].value()
        self.filling = True
        for _name, key in FONTS:
            self.fields[key].setValue(self.fields[key].value() + step)
        self.filling = False
        self.changed()

    def _ground_chosen(self, color):
        for key in GROUND:
            self._colors[key] = color
            self._fill_color_choice(key)
        self.changed()

    def _margins_switched(self, automatic):
        """Margins of one's own start as those that the picture has."""
        if self.filling:
            return
        if not automatic and self.live:
            self._show_margins(self.parent().plot_margins())
        self.changed()

    def _show_margins(self, settings):
        self.filling = True
        for _name, key, _tip in MARGINS:
            self.fields[key].setValue(100 * (1 - settings[key] if key in FROM_THE_FAR_SIDE else settings[key]))
        self.filling = False

    def _sizes(self):
        return [self.fields[key].value() for _name, key in FONTS]

    def _has_usual_sizes(self):
        return self._sizes() == [DEFAULT_PLOT_SETTINGS[key] for _name, key in FONTS]

    def _show_size_hint(self):
        self.show_row(self._size_hint, self.live and self._has_usual_sizes())

    def _say_what_is_set(self):
        """What the closed blocks hold, and the first rows, which are about the same."""
        sizes, usual = self._sizes(), self._has_usual_sizes()
        self.filling = True
        self.text_size.setValue(self.fields["axis_label_fontsize"].value())
        self.filling = False
        self._follow_sizes()
        least, most = min(sizes), max(sizes)
        self.blocks["sizes"].set_aside("The usual" if usual else f"{least} pt" if least == most else f"{least} to {most} pt")

        chosen = [name for name, key, _tip in COLOURS if self._colors[key] != "auto"]
        self._grounds.setExclusive(False)
        for (name, color, _tip), button in zip(GROUNDS, self.ground_buttons.values()):
            its = all(_same_colour(self._colors[key], color) for key in GROUND)
            button.setChecked(its)
            if its and color != "auto":
                chosen[:2] = [name]
        self._grounds.setExclusive(True)
        self.blocks["colours"].set_aside(", ".join(chosen) if len(chosen) < 3 else f"{len(chosen)} of your own")
        if not chosen:
            self.blocks["colours"].set_aside("As the theme")

        self.blocks["ticks"].set_aside(f"{self.fields['tick_direction'].currentText()}, {self.fields['tick_length'].value()} pt")
        automatic = self.fields["use_tight_layout"].isChecked()
        self.blocks["margins"].set_aside("As the text needs" if automatic else "Of your own")
        for row in self._margin_rows:
            self.show_row(row, not automatic)

    def show_image(self):
        """What the picture's own names are, which one that is typed takes the place of;
        and, on another image, which of those typed still hold."""
        if not self.live:
            for key, says in (
                ("title", "Each frame's own"), ("xlabel", "By the coordinates"), ("ylabel", "By the coordinates"),
                ("colorbar_label", "The unit"),
            ):  # fmt: skip
                self.fields[key].setPlaceholderText(says)
            return
        viewer = self.parent()
        self.set_subject(f"On {image_words(viewer.source_path())[0]}")
        style, were_of, self._labels_of = viewer.plot_style(), self._labels_of, viewer._labels_are_of()
        for key, says in viewer.usual_labels().items():
            field = self.fields[key]
            field.setPlaceholderText(says)
            if self._labels_of[key] != were_of.get(key) or not field.hasFocus():  # (what is being typed is newer)
                field.setText(style[key])

    # ------------------------------------------------------------- colours
    def _fill_color_choice(self, key):
        """The list of ``key`` with its colour current: that of the theme, the one
        that was chosen, if any, and "Choose…" for another."""
        combo, color = self.fields[key], self._colors[key]
        combo.clear()
        combo.addItem("As the theme" if key in GROUND else "Automatic", "auto")
        if color != "auto":
            known = [name for name, ground, _tip in GROUNDS if _same_colour(color, ground)]
            combo.addItem("None" if color == "transparent" else known[0] if known else color, color)
        combo.addItem("Choose…", _CHOOSE)
        combo.setCurrentIndex(max(combo.findData(color), 0))
        self._paint_swatches(theme_manager.palette)

    def _color_chosen(self, key, name, index):
        color = self.fields[key].itemData(index)
        if color == _CHOOSE:
            color = self._pick_color(self._colors[key], f"{name}: colour")
        chosen = color and color != self._colors[key]
        if chosen:
            self._colors[key] = color
        self._fill_color_choice(key)
        if chosen:
            self.changed()

    def _paint_swatches(self, palette):
        """The swatch of each colour; an empty one for that of the theme and for none,
        which have nothing to show, and a blank for "Choose…", so that the names line up."""
        blank = tile_icon("transparent", "transparent")
        for key in self._colors:
            combo = self.fields[key]
            for index in range(combo.count()):
                color = combo.itemData(index)
                if color == _CHOOSE:
                    combo.setItemIcon(index, blank)
                    continue
                fill = palette["surface"] if color in ("auto", "transparent") else color
                combo.setItemIcon(index, tile_icon(fill, palette["text_3"]))

    def _pick_color(self, color, title):
        """The colour chosen starting from ``color``, or None."""
        from PyQt5.QtWidgets import QColorDialog

        initial = QColor(theme_manager.palette["canvas"] if color in ("auto", "transparent") else color)
        dialog = QColorDialog(initial, self)
        dialog.setWindowTitle(title)
        dialog.setOption(QColorDialog.DontUseNativeDialog, True)
        # (its "Pick Screen Color" does not work on every desktop)
        for button in dialog.findChildren(QPushButton):
            if "pick" in button.text().lower() or "screen" in button.text().lower():
                button.hide()
        return dialog.selectedColor().name() if dialog.exec_() == QColorDialog.Accepted else None

    # -------------------------------------------------------- the settings
    def reset_to_defaults(self):
        self._show(DEFAULT_PLOT_SETTINGS)
        self.changed()

    def _show(self, settings):
        """The fields say ``settings``."""
        self.filling = True
        for _name, key, _tip in COLOURS:
            self._colors[key] = settings[key]
            self._fill_color_choice(key)
        for key, field in self.fields.items():
            if isinstance(field, QLineEdit):
                field.setText(settings[key])
            elif isinstance(field, Switch):
                field.setChecked(settings[key])
            elif not isinstance(field, QComboBox) and not key.startswith("pad_"):
                field.setValue(settings[key])
        direction = self.fields["tick_direction"]
        direction.setCurrentIndex(max(direction.findData(settings["tick_direction"]), 0))
        self._show_margins(settings)
        self._given = {**self._given, **{key: settings[key] for _name, key, _tip in MARGINS}}
        self._say_what_is_set()

    def get_settings(self):
        """The settings as the fields say them. (Margins that are not in use are as they
        were given: the fields have them rounded.)"""
        settings = dict(self._colors, tick_direction=self.fields["tick_direction"].currentData())
        for key, field in self.fields.items():
            if isinstance(field, QLineEdit):
                settings[key] = field.text()
            elif isinstance(field, Switch):
                settings[key] = field.isChecked()
            elif not isinstance(field, QComboBox) and not key.startswith("pad_"):
                settings[key] = field.value()
        for _name, key, _tip in MARGINS:
            settings[key] = self._given[key]
            if not settings["use_tight_layout"]:
                room = round(self.fields[key].value() / 100, 5)
                settings[key] = round(1 - room, 5) if key in FROM_THE_FAR_SIDE else room
        return settings


def _same_colour(one, other):
    if "auto" in (one, other) or "transparent" in (one, other):
        return one == other
    return QColor(one) == QColor(other)


def _hint(text):
    label = QLabel(text)
    label.setObjectName("Hint")
    label.setWordWrap(True)
    return label
