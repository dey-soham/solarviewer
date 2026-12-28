"""
All the settings of contours: the sets of them that are drawn on an image, or on
the frames of a video, each with what it is of, its levels and its look, and what
they share. At the left is the list of the sets, at the right what the one that is
chosen in it is set to.

In the main window each change is drawn at once: the picture is the preview.
Cancel and Esc take back what was changed since the window was opened. Create
video asks with ``exec_()``, and takes ``get_layers()`` and ``get_options()``.

What most people set is in the card of the contours too (contour_card.py), which
has its words from here.
"""

import logging
import math
import os
import re

from PyQt5.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFontMetrics, QPainter
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSpinBox,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from ..core.contours import image_words
from ..processing.contour_layers import (
    CONTOUR_COLOR_NAMES,
    CONTOUR_LAYER_COLORS,
    MAX_CONTOUR_LAYERS,
    contour_layer_name,
    contour_layer_settings,
    default_contour_options,
    level_words,
    new_contour_layer,
    product_words,
)
from ..processing.image_data import default_rms_box
from ..processing.planes import Planes, plane_to_show
from ..processing.stokes import get_available_stokes, missing_planes, uses_rms
from ..ui.busy import busy, is_busy
from ..ui.controls import Switch
from ..ui.errors import ask
from ..ui.file_facts import facts_of
from ..ui.item_delegates import MARK, ListRows
from ..ui.open_image import choose_image
from ..ui.recent_files import in_own_cache
from ..ui.stokes_picker import PRODUCTS, offer_correlations, offer_products
from ..ui.styles import (
    CONTROL_HEIGHT,
    FONT_CAPTION,
    RADIUS_S,
    SPACE_S,
    SPACE_XS,
    set_hand_cursor,
    set_tone,
    text_font,
    theme_manager,
)
from ..ui.widgets import DecimalSpinBox, ElidedLabel, PathEdit, as_typed, link_button, segmented
from ..ui.work_window import WorkWindow
from .form import (
    BOX_NOTE,
    box_problem,
    box_spins,
    color_combo,
    line_style_combo,
    readable_number,
    width_spin,
)

logger = logging.getLogger(__name__)

# The colours of the lines, by what they are called: first those of the palette,
# which tell sets apart, then others (not all of these suit colour-blind viewers)
LEVEL_COLORS = {
    **CONTOUR_COLOR_NAMES,
    "red": "Red", "green": "Green", "blue": "Pure blue", "cyan": "Cyan", "magenta": "Magenta", "lime": "Lime",
}  # fmt: skip

# What the numbers of the levels are, by the layer's level_type: in two words, and
# in a sentence. Those of values are the unit of the image, where it is known
NUMBERS_OF = {
    "fraction": ("% of peak", "Per cent of the largest value of the image that the contours are of"),
    "sigma": ("× noise", "How many times the noise of that image, as it is in its noise box"),
    "absolute": ("Values", "Values of that image, in its unit"),
}
# The levels one starts with (of values: round ones of the image)
FIRST_LEVELS = {"fraction": (0.1, 0.3, 0.5, 0.7, 0.9), "sigma": (3, 6, 12, 24), "absolute": ()}

CORNERS = (
    ("Upper right", "upper right"),
    ("Upper left", "upper left"),
    ("Lower right", "lower right"),
    ("Lower left", "lower left"),
    ("Where there is room", "best"),
)
TYPED_MS = 350  # after the last key, what was typed is drawn
OF_THE_IMAGE = "The picture is a difference: these contours are of the image itself."


# ------------------------------------------------------------------- levels
def read_levels(text):
    """The levels typed in ``text``, separated by commas or spaces. Raises
    ValueError, saying which is not a number."""
    levels = []
    for word in re.split(r"[,;\s]+", text.strip()):
        try:
            level = float(word.replace("−", "-").rstrip("%") or "nan")
        except ValueError:
            level = math.nan
        if math.isfinite(level):
            levels.append(level)
        elif word:
            raise ValueError(f"“{word}” is not a number")
    return levels


def write_levels(levels):
    return ", ".join(f"{level:.12g}" for level in levels)


def in_numbers(level, kind):
    """A ``level`` of a layer as it is shown and typed: of a fraction, the per cent."""
    return 100 * level if kind == "fraction" else level


def level_of(number, kind):
    """The level of a layer that a ``number`` shown or typed is: see in_numbers."""
    return number / 100 if kind == "fraction" else number


def level_text(level, kind):
    """A ``level`` of a layer as it stands on its chip: "30", "1,500"."""
    return readable_number(in_numbers(level, kind), 6)


# ------------------------------------------------------------ what they are of
def set_words(layer, for_video=False):
    """What a set of contours is called in a list of them: as the user called it,
    or what it is of."""
    if layer["label"]:
        return layer["label"]
    if layer["source"] == "external":
        path = layer["external_image"]
        name = image_words(path, layer["plane"])[0] if path else "No image chosen"
    elif layer["source"] == "series":
        folder = layer.get("series_dir", "")
        name = os.path.basename(os.path.normpath(folder)) if folder else "No folder chosen"
    else:
        name = "Each frame" if for_video else "This image"
    return name if layer["stokes"] == "I" else f"{name} · {product_words(layer['stokes'])}"


def of_another_image(path, layer, shown=""):
    """The settings that make ``layer`` of the image ``path``. As one goes on to other
    images, that of its folder is taken which is the nearest in time; but not where
    that would be the image ``shown`` itself, being of its kind, nor of a file that was
    fetched, beside which are only those looked at so far. Of a cube with as many planes
    as the one before, that is the plane."""
    before = layer["external_image"]
    planes, plane = plane_to_show(path, layer["plane"], len(plane_to_show(before, 0)[0]) if before else 0)
    settings = {"source": "external", "external_image": path, "plane": plane, "follows": False}
    try:
        available = get_available_stokes(path)
        if missing_planes(layer["stokes"], available):
            settings["stokes"] = next(iter(available), "I")
        facts = facts_of(path)
        of_another_kind = bool(facts.begins) and facts.source != facts_of(shown).source
        settings["follows"] = of_another_kind and not in_own_cache(path) and len(planes) < 2
    except Exception as e:  # (it is said where the image is read)
        logger.warning(f"{path}: {e}")
    return settings


def ask_contour_image(parent, main_window, start=""):
    """A file that the user chooses to draw the contours of, "" for none: on the
    server that ``main_window`` is connected to, or here."""
    connection = getattr(main_window, "remote_connection", None)
    if connection is not None and connection.is_connected():
        with busy("Opening the server's files…", parent):
            from ..remote.file_cache import RemoteFileCache
            from ..remote.remote_file_browser import RemoteFileBrowser

            cache = getattr(main_window, "remote_cache", None) or RemoteFileCache()
            # Either kind of image: a FITS file or a CASA image folder
            browser = RemoteFileBrowser(connection, cache=cache, parent=parent, casa_mode=None)
        chosen = [""]
        browser.fileSelected.connect(chosen.append)
        browser.exec_()
        return chosen[-1]
    folder = os.path.dirname(start.rstrip("/")) if start else ""
    return choose_image(parent, "Choose the image to draw the contours of", folder) or ""


def offer_open_images(viewer, under, take, ask_file):
    """Which image? In a menu under the button ``under``: those that are open in other
    tabs and panes, for ``take(path)``, and a file, for ``ask_file()``, which is asked
    at once where none is."""
    elsewhere = sorted(viewer._images_open(), key=lambda image: (image.time is None, image.time, image.name))
    if not elsewhere:
        ask_file()
        return
    menu = QMenu(under)
    for image in elsewhere[:12]:
        name = image_words(image.path)[0]
        menu.addAction(as_typed(name)).triggered.connect(lambda _=False, path=image.path: take(path))
    menu.addSeparator()
    menu.addAction("Choose a file…").triggered.connect(lambda: ask_file())
    menu.exec_(under.mapToGlobal(QPoint(0, under.height() + 2)))
    menu.deleteLater()


# ------------------------------------------------------------ the list of sets
class _SetRows(ListRows):
    """A set in the list: a tick (it is drawn), its colour, what it is of, and under
    that its levels."""

    HEIGHT = 44
    SWATCH = 12

    def __init__(self, dialog):
        super().__init__(dialog)
        self._dialog = dialog

    def sizeHint(self, option, index):
        return QSize(120, self.HEIGHT)

    def _tick_at(self, row):
        return QRectF(row.left() + SPACE_S, row.top() + 7, MARK, MARK)

    def paint(self, painter, option, index):
        palette, layer = theme_manager.palette, self._dialog.layers[index.row()]
        row, shown = QRectF(option.rect), index.data(Qt.CheckStateRole) == Qt.Checked
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        chosen = index.row() == self._dialog.layer_list.currentRow()
        if chosen or option.state & QStyle.State_MouseOver:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["accent_soft" if chosen else "fill"]))
            painter.drawRoundedRect(row, RADIUS_S, RADIUS_S)
        tick = self._tick_at(row)
        self._box(painter, tick, shown, True)
        swatch = QRectF(tick.right() + SPACE_S, tick.center().y() - self.SWATCH / 2, self.SWATCH, self.SWATCH)
        painter.setPen(QColor(palette["text_3"]))
        painter.setBrush(QColor(layer["pos_color"]))
        painter.drawRect(swatch.adjusted(0.5, 0.5, -0.5, -0.5))
        left, right = swatch.right() + SPACE_S, row.right() - SPACE_S
        for text, font, token, top in (
            (index.data(Qt.DisplayRole), option.font, "text" if shown else "text_3", row.top() + 4),
            (level_words(layer, of=""), text_font(FONT_CAPTION), "text_3", row.top() + 23),
        ):
            painter.setFont(font)
            painter.setPen(QColor(palette[token]))
            text = QFontMetrics(font).elidedText(text, Qt.ElideRight, int(right - left))
            painter.drawText(QRectF(left, top, right - left, 20), Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.restore()

    def editorEvent(self, event, model, option, index):
        """A click on the tick, or the space bar, hides the set or shows it."""
        if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            pressed = self._tick_at(QRectF(option.rect)).adjusted(-6, -7, 4, 7).contains(event.pos())
        else:
            pressed = event.type() == QEvent.KeyPress and event.key() == Qt.Key_Space
        if pressed:
            shown = index.data(Qt.CheckStateRole) == Qt.Checked
            model.setData(index, Qt.Unchecked if shown else Qt.Checked, Qt.CheckStateRole)
        return pressed


def _hint(text=""):
    label = QLabel(text)
    label.setObjectName("Hint")
    label.setWordWrap(True)
    return label


def _line(*widgets):
    """``widgets`` in one row, the first as wide as there is room."""
    line = QWidget()
    row = QHBoxLayout(line)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(SPACE_S)
    for position, widget in enumerate(widgets):
        row.addWidget(widget, 0 if position else 1)
    return line


class ContourSettingsDialog(WorkWindow):
    """The sets of contours ``layers`` (up to MAX_CONTOUR_LAYERS) with the ``options`` they
    share. ``take(layers, options)`` draws them on the image of the tab ``parent``: it is
    called with every change. Without it they are those of a video."""

    least = QSize(560, 380)

    def __init__(self, parent=None, layers=None, options=None, take=None, series_folder_picker=None):
        super().__init__(parent, "Contours", "Done", remembers="contours", size=(620, 640))
        self._draw_them = take
        self.for_video = take is None
        # Choosing the folder of a series some other way (on a server):
        # series_folder_picker(start) -> folder or None
        self.series_folder_picker = series_folder_picker
        self.layers = [contour_layer_settings(layer) for layer in (layers or [new_contour_layer()])]
        self.options = dict(default_contour_options(), **(options or {}))
        self._before = [dict(layer) for layer in self.layers], dict(self.options), self._switched_on()
        self._row = next((at for at, layer in enumerate(self.layers) if layer.get("enabled", True)), 0)
        self._others = {}  # (a set's id, a kind of numbers) -> the levels it had in it
        self._loading = True  # (until its fields are there to be read)
        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(TYPED_MS)
        self._typed.timeout.connect(self._take_typed)

        self.set_result(self._list_of_sets())
        self._rows_of_a_set()
        self._below_zero()
        self._noise()
        self._key()
        self._drawing()
        self.add_action("Reset", self._reset_to_defaults).setToolTip("Give the set that is chosen the look and the levels of a new one")
        if self.for_video:
            self.set_subject("On each frame of the video")
        else:
            self.cancel_button.setToolTip("The contours as they were before this window was opened")
        self._load(self.layers[self._row])
        self.show_image()
        set_hand_cursor(self)

    def _switched_on(self):
        return not self.for_video and self.parent().show_contours_checkbox.isChecked()

    # ------------------------------------------------------------ the list
    def _list_of_sets(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(SPACE_XS, SPACE_XS, SPACE_XS, SPACE_XS)
        layout.setSpacing(SPACE_XS)
        self.layer_list = QListWidget()
        self.layer_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.layer_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.layer_list.setMouseTracking(True)
        self.layer_list.setAccessibleName("Sets of contours")
        self.layer_list.setItemDelegate(_SetRows(self))
        for layer in self.layers:
            self.layer_list.addItem(self._new_item(layer))
        self.layer_list.setCurrentRow(self._row)
        self.layer_list.currentRowChanged.connect(self._on_set_chosen)
        self.layer_list.itemChanged.connect(self._on_tick)
        layout.addWidget(self.layer_list, 1)

        self.add_button = QPushButton("Add")
        self.add_button.setObjectName("NavButton")
        self.add_button.setProperty("opens", "true")
        self.add_button.setAutoDefault(False)
        menu = QMenu(self.add_button)
        menu.setToolTipsVisible(True)
        for name, slot in (
            ("Of each frame" if self.for_video else "Of this image", lambda: self._add()),
            ("Of another image…", self._add_another),
            ("A copy of this set", self._add_copy),
        ):
            menu.addAction(name).triggered.connect(lambda _=False, slot=slot: slot())
        self.add_button.setMenu(menu)
        self.remove_button = QPushButton("Remove")
        self.remove_button.setObjectName("GhostButton")
        self.remove_button.setAutoDefault(False)
        self.remove_button.clicked.connect(self._remove)
        buttons = QHBoxLayout()
        buttons.setSpacing(SPACE_XS)
        buttons.addWidget(self.add_button)
        buttons.addStretch()
        buttons.addWidget(self.remove_button)
        layout.addLayout(buttons)
        self._offer_buttons()
        return panel

    def _new_item(self, layer):
        item = QListWidgetItem()
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        self._show_on_item(item, layer)
        return item

    def _show_on_item(self, item, layer):
        self.layer_list.blockSignals(True)
        name = set_words(layer, self.for_video)
        item.setText(name)
        path = layer["external_image"] if layer["source"] == "external" else ""
        item.setToolTip(as_typed("\n".join(filter(None, [name, level_words(layer), path]))))
        item.setCheckState(Qt.Checked if layer.get("enabled", True) else Qt.Unchecked)
        self.layer_list.blockSignals(False)
        self.layer_list.viewport().update()

    def _offer_buttons(self):
        full = len(self.layers) >= MAX_CONTOUR_LAYERS
        self.add_button.setEnabled(not full)
        self.add_button.setToolTip(f"There can be {MAX_CONTOUR_LAYERS} sets" if full else "Another set of contours beside these")
        self.remove_button.setEnabled(len(self.layers) > 1)
        self.remove_button.setToolTip(
            "Remove the set that is chosen" if len(self.layers) > 1 else "The only set: take its tick away to hide it"
        )

    # ------------------------------------------------- the rows of one set
    def _rows_of_a_set(self):
        self.same_image_radio = QPushButton("Frame" if self.for_video else "This image")
        self.same_image_radio.setToolTip(
            "Contours of each frame's own image" if self.for_video
            else "Contours of the image shown, whichever that is. Of a difference, those of the image itself"
        )
        self.external_image_radio = QPushButton("Image…" if self.for_video else "Another image…")
        self.external_image_radio.setToolTip("Contours of another image, put where they belong on the Sun, or on the sky")
        self.series_radio = QPushButton("Folder…")
        self.series_radio.setToolTip("Of the images of a folder, each frame has the contours of the one nearest to it in time")
        self._sources = QButtonGroup(self)
        for button in (self.same_image_radio, self.external_image_radio, self.series_radio):
            button.setCheckable(True)
            button.setAutoDefault(False)
            self._sources.addButton(button)
        self.same_image_radio.clicked.connect(self._changed)
        self.external_image_radio.clicked.connect(self._of_another)
        self.series_radio.clicked.connect(self._of_a_folder)
        offered = (self.same_image_radio, self.external_image_radio, *([self.series_radio] if self.for_video else []))
        self.add_row("Of", segmented(offered, stretch=True))
        self.difference_hint = _hint(OF_THE_IMAGE)
        self._difference_row = self.add_row("", self.difference_hint)

        # (another image: what it is, and which file)
        self.image_label = ElidedLabel(least=10, mode=Qt.ElideRight)
        self._image_row = self.add_row("Image", _line(self.image_label))
        self.apart_label = ElidedLabel(role="Caption", least=10, mode=Qt.ElideRight)
        self.browse_button = link_button("Change…", self._of_another)
        self.browse_button.setAutoDefault(False)
        self.browse_button.setToolTip("Choose another image")
        self._apart_row = self.add_row("", _line(self.apart_label, self.browse_button))
        self.plane_combo = QComboBox()
        self.plane_combo.setMaxVisibleItems(18)
        self.plane_combo.setToolTip("Which plane of the cube to draw contours of. Type its number to go to it")
        self.plane_combo.currentIndexChanged.connect(self._changed)
        self.plane_label = self.add_row("Channel", self.plane_combo)
        self.follow_switch = self._switch(
            "The nearest in time follows",
            "As you go to other images, its contours are of the one of its folder that is the nearest in time",
        )
        self._follow_row = self.add_row("", self.follow_switch)

        # (a series, of a video: its folder and which of its files)
        self.series_dir_edit = PathEdit()
        self.series_dir_edit.setPlaceholderText("Folder of the images")
        self.series_dir_edit.editingFinished.connect(self._changed)
        folder = link_button("Change…", self._of_a_folder)
        folder.setAutoDefault(False)
        folder.setToolTip("Choose another folder")
        self._folder_row = self.add_row("Folder", _line(self.series_dir_edit, folder))
        self.series_pattern_edit = QLineEdit()
        self.series_pattern_edit.setToolTip("Which files of the folder: * stands for any characters, as in *I-image.fits")
        self.series_pattern_edit.editingFinished.connect(self._changed)
        self._pattern_row = self.add_row("Files", self.series_pattern_edit)

        self.stokes_combo = QComboBox()
        self.stokes_combo.addItems(PRODUCTS)
        self.stokes_combo.setToolTip("What of its image the contours are of; greyed is what that has no planes for")
        self.stokes_combo.currentIndexChanged.connect(self._stokes_chosen)
        self._stokes_row = self.add_row("Stokes", self.stokes_combo)
        self.threshold_spin = DecimalSpinBox()
        self.threshold_spin.setRange(0.0, 50.0)
        self.threshold_spin.setSingleStep(0.5)
        self.threshold_spin.setDecimals(1)
        self.threshold_spin.setSuffix(" × noise")
        self.threshold_spin.setKeyboardTracking(False)
        self.threshold_spin.setToolTip("Where the image is weaker than this there are no contours of a ratio, nor of the angle")
        self.threshold_spin.valueChanged.connect(self._changed)
        self._threshold_row = self.add_row("Blank below", self.threshold_spin)

        self.pos_levels_edit = self._levels_field("Levels above zero", "The levels, with commas between. Empty: none")
        self.add_row("Levels", self.pos_levels_edit)
        self.level_type_combo = QComboBox()
        self.level_type_combo.setAccessibleName("What the levels are")
        for kind, (name, tip) in NUMBERS_OF.items():
            self.level_type_combo.addItem({"fraction": "% of the peak"}.get(kind, name), kind)
            self.level_type_combo.setItemData(self.level_type_combo.count() - 1, tip, Qt.ToolTipRole)
        self.level_type_combo.setToolTip("What the numbers are")
        self.level_type_combo.currentIndexChanged.connect(self._type_chosen)
        self.add_row("", self.level_type_combo)
        self.level_hint = _hint()
        self._hint_row = self.add_row("", self.level_hint)

        self.pos_color_combo, self.pos_linewidth_spin, self.pos_linestyle_combo = self._line_fields()
        self.add_row("Colour", self.pos_color_combo)
        self.add_row("Line", _line(self.pos_linestyle_combo, self.pos_linewidth_spin))
        self.show_labels_switch = self._switch("Values on the lines", "Write on each line the value it is at")
        self.add_row("", self.show_labels_switch)

    def _switch(self, text, tip):
        switch = Switch(text)
        switch.setToolTip(tip)
        switch.setFixedHeight(CONTROL_HEIGHT)
        switch.toggled.connect(self._changed)
        return switch

    def _levels_field(self, name, tip):
        field = QLineEdit()
        field.setAccessibleName(name)
        field.setToolTip(tip)
        field.setPlaceholderText("None")
        field.textEdited.connect(self._on_typed)
        field.editingFinished.connect(self._take_typed)
        return field

    def _line_fields(self):
        color = color_combo(LEVEL_COLORS, of="Of the lines")
        for at, name in enumerate(LEVEL_COLORS.values()):
            color.setItemText(at, name)
        width = width_spin(1.0)
        width.setSuffix(" pt")
        width.setToolTip("How wide the lines are")
        style = line_style_combo(of="Of the lines")
        color.currentIndexChanged.connect(self._changed)
        width.valueChanged.connect(self._changed)
        style.currentIndexChanged.connect(self._changed)
        return color, width, style

    # -------------------------------------------- what few people set of it
    def _below_zero(self):
        block = self.add_block("Below zero", "below")
        block.heading.setToolTip("The levels below zero, and how their lines look")
        self.neg_levels_edit = self._levels_field(
            "Levels below zero",
            "The levels, with or without their minus. They go with those above zero as long as they are the same. Empty: none",
        )
        block.add_row("Levels", self.neg_levels_edit)
        self.neg_color_combo, self.neg_linewidth_spin, self.neg_linestyle_combo = self._line_fields()
        block.add_row("Colour", self.neg_color_combo)
        block.add_row("Line", _line(self.neg_linestyle_combo, self.neg_linewidth_spin))

    def _noise(self):
        block = self.add_block("Noise", "noise")
        block.heading.setToolTip("Where the noise is measured that the levels are multiples of")
        self.use_default_rms_box = self._switch(
            "The image's noise box", "Off: for this set the noise is measured in a box that you give"
        )
        block.add_row("", self.use_default_rms_box)
        self.use_default_rms_box.toggled.connect(self._noise_box_chosen)
        self.rms_fields = box_spins(self._changed)
        self._box_rows = [
            block.add_row(name, _line(*fields))
            for name, fields in (("X, from and to", self.rms_fields[:2]), ("Y, from and to", self.rms_fields[2:]))
        ]
        self.rms_hint = _hint()
        block.body.addWidget(self.rms_hint)

    def _key(self):
        block = self.add_block("Key", "key")
        block.heading.setToolTip("What the picture says of the contours, and where")
        self.show_legend_switch = self._switch("Shown on the picture", "What the lines are, in a corner of the picture")
        block.add_row("", self.show_legend_switch)
        self.layer_label_edit = QLineEdit()
        self.layer_label_edit.setToolTip("What this set is called in the key. Empty: after what it is of")
        self.layer_label_edit.textEdited.connect(lambda _text: self._typed.start())
        self.layer_label_edit.editingFinished.connect(self._take_typed)
        self.legend_loc_combo = QComboBox()
        for text, value in CORNERS:
            self.legend_loc_combo.addItem(text, value)
        self.legend_loc_combo.setToolTip("Where on the picture the key stands")
        self.legend_loc_combo.currentIndexChanged.connect(self._changed)
        self.legend_fontsize_spin = QSpinBox()
        self.legend_fontsize_spin.setRange(5, 24)
        self.legend_fontsize_spin.setSuffix(" pt")
        self.legend_fontsize_spin.setToolTip("Size of its text")
        self.legend_fontsize_spin.valueChanged.connect(self._changed)
        self.legend_levels_switch = self._switch("With the levels", "The key says which levels are drawn, and of what they are parts")
        self.legend_negative_switch = self._switch("Those below zero too", "The lines below zero have a line of their own in the key")
        self._in_key = [
            block.add_row("Name", self.layer_label_edit),
            block.add_row("Corner", self.legend_loc_combo),
            block.add_row("Text", self.legend_fontsize_spin),
            block.add_row("", self.legend_levels_switch),
            block.add_row("", self.legend_negative_switch),
        ]

    def _drawing(self):
        block = self.add_block("Large images", "drawing")
        block.heading.setToolTip("How much of them is drawn, and how fast")
        self.show_full_extent_switch = self._switch(
            "As far as they go",
            "Contours of another image are drawn wherever it has some. Off: up to a quarter of this image's size "
            "beyond its edges, which is faster",
        )
        self.downsample_switch = self._switch(
            "Every other pixel", "Contours of an image of more than 2,048 pixels are traced on fewer of them, which is faster"
        )
        block.add_row("", self.show_full_extent_switch)
        block.add_row("", self.downsample_switch)
        block.setVisible(not self.for_video)  # (the frames of a video have all of them)

    # ---------------------------------------- what the fields say of each other
    def _show_what_matters(self):
        """The rows that are about something for what is set, and what the closed
        blocks hold."""
        layer = self.layers[self._row]
        another, series = layer["source"] == "external", layer["source"] == "series"
        difference = getattr(self.parent(), "compared", None) is not None and not self.for_video
        for row, shown in (
            (self._difference_row, difference and layer["source"] == "same"),
            (self._image_row, another), (self._apart_row, another),
            (self.plane_label, another and self.plane_combo.count() > 1),
            (self._follow_row, another and not self.for_video and bool(layer["external_image"])),
            (self._folder_row, series), (self._pattern_row, series),
            (self._stokes_row, layer["stokes"] != "I" or self.for_video or self._offered() > 1),
            (self._threshold_row, uses_rms(layer["stokes"])),
            *((row, not layer["use_default_rms_region"]) for row in self._box_rows),
            *((row, self.options["show_legend"]) for row in self._in_key),
        ):  # fmt: skip
            self.show_row(row, shown)
        same = sorted(map(abs, layer["neg_levels"])) == sorted(layer["pos_levels"])
        dashes = self.neg_linestyle_combo.currentText().lower()
        self.blocks["below"].set_aside(
            "None" if not layer["neg_levels"]
            else f"The same, {dashes}" if same
            else level_words(dict(layer, pos_levels=[]), of="")
        )
        used = layer["level_type"] == "sigma" or uses_rms(layer["stokes"])
        self.blocks["noise"].setVisible(used)
        self.blocks["noise"].set_aside("The image's box" if layer["use_default_rms_region"] else "A box of its own")
        self.blocks["key"].set_aside(self.legend_loc_combo.currentText() if self.options["show_legend"] else "Not shown")
        drawing = [
            words for words, on in (("All of them", self.options["show_full_extent"]), ("faster", self.options["downsample"])) if on
        ]
        self.blocks["drawing"].set_aside(", ".join(drawing) or "Near the image")

    def _offered(self):
        model = self.stokes_combo.model()
        return sum(model.item(at).isEnabled() for at in range(self.stokes_combo.count()))

    def show_image(self):
        """What the picture has of them now, after a change or on another image: which
        image follows, what the levels are parts of, what is not drawn, and why."""
        if self.for_video or self._loading:  # (as a file is read, this window may come to the front)
            return
        viewer = self.parent()
        self.set_subject(f"On {image_words(viewer.source_path())[0]}")
        drawn = {layer.get("id"): layer for layer in viewer.contour_layers}
        for at, layer in enumerate(self.layers):
            of = drawn.get(layer["id"])
            if layer["follows"] and of is not None and of["external_image"] != layer["external_image"]:
                layer["external_image"] = of["external_image"]
            self._show_on_item(self.layer_list.item(at), layer)
        self._show_what_matters()
        self._say_what_is_drawn()

    def changeEvent(self, event):
        # Come back to, the picture may be a difference, or not any more
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self.show_image()
        super().changeEvent(event)

    def _say_what_is_drawn(self):
        """The image and the levels of the set that is chosen, in words."""
        layer = self.layers[self._row]
        path = layer["external_image"]
        unnamed = dict(layer, label="")
        self.layer_label_edit.setPlaceholderText(
            contour_layer_name(unnamed, "Image") if self.for_video else self.parent().contour_name_in_key(unnamed) or "None"
        )
        what, apart = (image_words(path, layer["plane"])[0], "") if self.for_video else self.parent().contour_image_words(layer)
        self.image_label.setFullText(what if path else "None yet")
        self.image_label.setToolTip(path)
        self.apart_label.setFullText(apart)
        box_wrong = "" if layer["use_default_rms_region"] else box_problem([field.value() for field in self.rms_fields])
        self._hint_says(self.rms_hint, box_wrong, self._noise_words(layer))
        wrong = self._wrong_levels()
        self._hint_says(self.level_hint, wrong, self._level_meaning(layer))
        self.show_row(self._hint_row, bool(self.level_hint.text()))
        if wrong or box_wrong:
            self.cannot(wrong.partition(". ")[0] or box_wrong)
        else:
            note = "" if self.for_video else self.parent().contour_note()
            self.will(note or ("" if self.for_video else "Each change is drawn at once"))
            self.main_button.setToolTip("Close this window: the contours stay as they are now")

    @staticmethod
    def _hint_says(hint, wrong, usual):
        hint.setText(wrong or usual)
        set_tone(hint, "error" if wrong else None)

    def _wrong_levels(self):
        """What is wrong with the levels as they are typed, "" if nothing is."""
        for field in (self.pos_levels_edit, self.neg_levels_edit):
            set_tone(field, None)
            try:
                read_levels(field.text())
            except ValueError as e:
                set_tone(field, "error")
                return f"{e}. Put commas between the levels."
        return ""

    def _level_meaning(self, layer):
        """What the levels are parts of, where the picture has them."""
        value = None if self.for_video else self.parent().contour_scale(layer["id"])
        if value is None or layer["level_type"] == "absolute":
            return ""
        return f"The peak is {value}" if layer["level_type"] == "fraction" else f"The noise is {value}"

    def _noise_words(self, layer):
        size, box = self._noise_image(layer)
        if not layer["use_default_rms_region"]:
            pixels = f" The image has {size[0]:,} × {size[1]:,} pixels." if size else ""
            return f"{BOX_NOTE}{pixels}"
        if self.for_video:
            return "It is a band along the bottom of the image."
        if layer["source"] == "same" and box:
            return f"It is X {box[0]} to {box[1]}, Y {box[2]} to {box[3]}."
        return "It is a band along the bottom of the image that the contours are of."

    def _noise_image(self, layer):
        """What the noise of the set is measured in: (its size, x by y, and the
        box it is measured in unless the set has its own), or (None, None)
        where that is not known."""
        if layer["source"] == "same":
            data = None if self.for_video else self.parent().current_image_data
            return (None, None) if data is None else (data.shape, list(self.parent().current_rms_box))
        path = layer["external_image"] if layer["source"] == "external" else ""
        if not path or not os.path.exists(path):
            return None, None
        from ..processing.image_meta import sky_shape

        try:
            size = sky_shape(path)
        except Exception as e:
            logger.warning(f"No size of {path}: {e}")
            return None, None
        return size, default_rms_box(size)

    # ----------------------------------------------------------- a change
    def _changed(self, *_):
        """A field was set: the set that is chosen is as the fields say, and is
        drawn so."""
        if self._loading:
            return
        self._typed.stop()
        self._store()
        self._draw()

    def _on_typed(self, *_):
        """Levels are being typed: drawn once no key was pressed for a moment."""
        self._say_what_is_drawn()
        self._typed.start()

    def _take_typed(self):
        if self._typed.isActive() or self.sender() is self._typed:
            if is_busy():  # (a reading waits: after it)
                self._typed.start()
                return
            self._changed()

    def _store(self):
        layer = self._from_fields(self.layers[self._row])
        self.layers[self._row] = layer
        self.options = self._options_from_fields()
        self._show_on_item(self.layer_list.item(self._row), layer)

    def _draw(self):
        """The picture shows them as they are now."""
        if self._draw_them is not None and not self._draw_them(self.get_layers(), self.get_options()):
            # (stopped while an image was read: they are as they were)
            viewer = self.parent()
            self.layers = [contour_layer_settings(layer) for layer in viewer.contour_layers]
            self._show_all_sets()
            return
        self._show_what_matters()
        self._say_what_is_drawn()

    def _type_chosen(self, *_):
        """The numbers are of another kind: those that were set for it, or the ones one
        starts with, as those that stand there mean something else now."""
        layer, kind = self.layers[self._row], self.level_type_combo.currentData()
        before = layer["level_type"]
        if self._loading or kind == before:
            return
        self._others[layer["id"], before] = layer["pos_levels"], layer["neg_levels"]
        first = FIRST_LEVELS[kind] or (100, 500, 1000, 5000, 10000)
        if kind == "absolute" and not self.for_video:
            first = self.parent().round_levels(layer["id"]) or first
        above, below = self._others.get((layer["id"], kind), (first, first if layer["neg_levels"] else ()))
        self._write(self.pos_levels_edit, above, kind)
        self._write(self.neg_levels_edit, below, kind)
        self._changed()

    @staticmethod
    def _write(field, levels, kind):
        field.setText(write_levels([in_numbers(level, kind) for level in levels]))

    def _stokes_chosen(self, *_):
        if not self._loading:
            self._changed()

    def _noise_box_chosen(self, default):
        """A box of the set's own starts as the one it had."""
        box = None if default or self._loading else self._noise_image(self.layers[self._row])[1]
        if box:
            self._show_box(box)
            self._changed()

    def _show_box(self, box):
        for field, value in zip(self.rms_fields, box):
            field.blockSignals(True)
            field.setValue(value)
            field.blockSignals(False)

    # ------------------------------------------------------- what it is of
    def _of_another(self, *_):
        """Another image is asked for: till there is one, the set is of what it was."""
        self._show_source(self.layers[self._row])
        self._ask_image(self._take_file)

    def _ask_image(self, take):
        start = self.layers[self._row]["external_image"]

        def ask_file():
            path = ask_contour_image(self, self._main_window(), start)
            if path:
                take(path)

        if self.for_video:
            ask_file()
        else:
            under = self.browse_button if self.browse_button.isVisible() else self.external_image_radio
            offer_open_images(self.parent(), under, take, ask_file)

    def _main_window(self):
        """The window that a server may be connected to."""
        return self.parent().window() if self.parent() is not None else None

    def _take_file(self, path):
        layer = self.layers[self._row]
        shown = "" if self.for_video else self.parent().source_path()
        layer.update(of_another_image(path, layer, shown))
        if self.for_video:
            layer["follows"] = False  # (that is what a folder is for)
        self._load(layer)
        self._draw()

    def _of_a_folder(self, *_):
        layer = self.layers[self._row]
        self._show_source(layer)
        start = layer.get("series_dir", "")
        if self.series_folder_picker is not None:
            folder = self.series_folder_picker(start)
        else:
            folder = QFileDialog.getExistingDirectory(self, "Choose the folder of the images", start)
        if folder:
            layer.update(source="series", series_dir=folder)
            self._load(layer)
            self._draw()

    def _show_source(self, layer):
        button = {"external": self.external_image_radio, "series": self.series_radio}.get(layer["source"], self.same_image_radio)
        button.setChecked(True)

    def _offer_planes(self, path, plane):
        """The planes of the image ``path`` to choose from, if it is a cube."""
        planes, plane = plane_to_show(path, plane) if path and os.path.exists(path) else (Planes(), 0)
        self.plane_combo.clear()
        if len(planes) > 1:
            self.plane_label.setText(planes.kind)
            self.plane_combo.addItems([one.label.partition(" ")[2] for one in planes])
            self.plane_combo.setCurrentIndex(plane)

    def _offer_stokes(self, layer):
        """The products of the image the set is of: its correlation planes (RR, LL...)
        after the usual ones, those it has no planes for greyed."""
        path = layer["external_image"]
        if layer["source"] == "same":
            path = getattr(self.parent(), "imagename", None)
        elif layer["source"] == "series":
            path = ""
        available = PRODUCTS
        if path and os.path.exists(path):
            try:
                with busy(f"Reading {os.path.basename(path.rstrip('/'))}…", self):
                    available = get_available_stokes(path)
            except Exception as e:
                logger.warning(f"No Stokes of {path}: {e}")
        offer_correlations(self.stokes_combo, len(PRODUCTS), available)
        offer_products(self.stokes_combo, available)

    # ---------------------------------------------------------------- the sets
    def _show_all_sets(self):
        """The list and the fields are of ``layers`` as they are now."""
        self._loading = True
        self.layer_list.clear()
        for layer in self.layers:
            self.layer_list.addItem(self._new_item(layer))
        self._row = min(self._row, len(self.layers) - 1)
        self.layer_list.setCurrentRow(self._row)
        self._offer_buttons()
        self._load(self.layers[self._row])

    def _append(self, layer):
        self._store()
        self.layers.append(layer)
        self._row = len(self.layers) - 1
        self._show_all_sets()
        self._draw()

    def _new_colour(self):
        """One that no set has yet."""
        used = {layer[key] for layer in self.layers for key in ("pos_color", "neg_color")}
        free = [color for color in CONTOUR_LAYER_COLORS if color not in used]
        color = free[0] if free else CONTOUR_LAYER_COLORS[len(self.layers) % len(CONTOUR_LAYER_COLORS)]
        return dict(pos_color=color, neg_color=color)

    def _add(self, **settings):
        self._append(contour_layer_settings(new_contour_layer(**self._new_colour(), **settings)))

    def _add_another(self):
        """A set of another image, once that is chosen."""
        shown = "" if self.for_video else self.parent().source_path()
        self._ask_image(lambda path: self._add(**of_another_image(path, new_contour_layer(), shown)))

    def _add_copy(self):
        self._store()
        self._append({**self.layers[self._row], "id": new_contour_layer()["id"], "label": "", **self._new_colour()})

    def _remove(self):
        del self.layers[self._row]
        self._show_all_sets()
        self._draw()

    def _reset_to_defaults(self):
        """Give the set that is chosen the settings of a new one in its place."""
        old = self.layers[self._row]
        layer = contour_layer_settings(new_contour_layer(self._row))
        kept = ("id", "enabled", "source", "external_image", "plane", "follows", "stokes", "series_dir", "series_pattern")
        layer.update({key: old[key] for key in kept if key in old})
        self.layers[self._row] = layer
        self._show_on_item(self.layer_list.item(self._row), layer)
        self._load(layer)
        self._draw()

    def _on_set_chosen(self, row):
        if self._loading or not 0 <= row < len(self.layers):
            return
        self._row = row
        self._load(self.layers[row])

    def _on_tick(self, item):
        row = self.layer_list.row(item)
        if not self._loading and 0 <= row < len(self.layers):
            self.layers[row]["enabled"] = item.checkState() == Qt.Checked
            self._draw()

    # --------------------------------------------- between a set and the fields
    @staticmethod
    def _set_colour(combo, color):
        """``combo`` at ``color``; one of an older session that the list has not
        joins it."""
        if combo.findData(color) < 0:
            combo.addItem(str(color).capitalize(), color)
        combo.setCurrentIndex(combo.findData(color))

    def _load(self, layer):
        """The fields say what ``layer`` is set to."""
        layer = self.layers[self._row] = {**contour_layer_settings(new_contour_layer()), **layer}
        self._typed.stop()
        self._loading = True
        try:
            # (contours called Vfrac V/I in 1.3, as saved video presets do)
            layer["stokes"] = {"V/I": "Vfrac"}.get(layer["stokes"], layer["stokes"])
            self._show_source(layer)
            self._offer_planes(layer["external_image"], layer["plane"])
            self.follow_switch.setChecked(layer["follows"])
            self.series_dir_edit.setText(layer.get("series_dir", ""))
            self.series_pattern_edit.setText(layer.get("series_pattern", "*.fits"))
            self._offer_stokes(layer)
            self.stokes_combo.setCurrentText(layer["stokes"])
            self.threshold_spin.setValue(layer["threshold"])
            kind = layer["level_type"]
            values = self.level_type_combo.findData("absolute")
            self.level_type_combo.setItemText(values, self._unit(layer) or NUMBERS_OF["absolute"][0])
            self.level_type_combo.setCurrentIndex(max(self.level_type_combo.findData(kind), 0))
            self._write(self.pos_levels_edit, layer["pos_levels"], kind)
            self._write(self.neg_levels_edit, layer["neg_levels"], kind)
            for sign, color, width, style in (
                ("pos", self.pos_color_combo, self.pos_linewidth_spin, self.pos_linestyle_combo),
                ("neg", self.neg_color_combo, self.neg_linewidth_spin, self.neg_linestyle_combo),
            ):
                self._set_colour(color, layer[f"{sign}_color"])
                width.setValue(layer[f"{sign}_linewidth"])
                style.setCurrentIndex(max(style.findData(layer[f"{sign}_linestyle"]), 0))
            self.show_labels_switch.setChecked(layer["show_labels"])
            self.use_default_rms_box.setChecked(layer["use_default_rms_region"])
            self._show_box(layer["rms_box"])
            self.layer_label_edit.setText(layer["label"])
            options = self.options
            self.show_legend_switch.setChecked(options["show_legend"])
            self.legend_loc_combo.setCurrentIndex(max(self.legend_loc_combo.findData(options["legend_loc"]), 0))
            self.legend_fontsize_spin.setValue(int(options["legend_fontsize"]))
            self.legend_levels_switch.setChecked(options["legend_levels"])
            self.legend_negative_switch.setChecked(options["legend_show_negative"])
            self.show_full_extent_switch.setChecked(options["show_full_extent"])
            self.downsample_switch.setChecked(options["downsample"])
        finally:
            self._loading = False
        self._show_what_matters()
        self._say_what_is_drawn()

    def _unit(self, layer):
        """The unit of the image that ``layer`` is of, "" where it is not known."""
        return "" if self.for_video else self.parent().contour_unit(layer)

    def _from_fields(self, layer):
        """``layer`` with the settings that the fields say."""
        sources = {self.external_image_radio: "external", self.series_radio: "series"}
        kind = self.level_type_combo.currentData()
        settings = dict(
            layer,
            label=self.layer_label_edit.text().strip(),
            source=sources.get(self._sources.checkedButton(), "same"),
            # (the planes of one that is not there, now, are not known)
            plane=max(self.plane_combo.currentIndex(), 0) if self.plane_combo.count() else layer["plane"],
            follows=self.follow_switch.isChecked(),
            stokes=self.stokes_combo.currentText(),
            threshold=self.threshold_spin.value(),
            use_default_rms_region=self.use_default_rms_box.isChecked(),
            pos_color=self.pos_color_combo.currentData(),
            pos_linewidth=self.pos_linewidth_spin.value(),
            pos_linestyle=self.pos_linestyle_combo.currentData(),
            show_labels=self.show_labels_switch.isChecked(),
        )
        if self.for_video:
            settings["series_dir"] = self.series_dir_edit.text().strip()
            settings["series_pattern"] = self.series_pattern_edit.text().strip() or "*.fits"
        settings.update(self._levels_from_fields(layer, kind))
        for what, field in (("color", self.neg_color_combo.currentData()), ("linewidth", self.neg_linewidth_spin.value())):
            # (those below zero go with those above, unless they have a look of their own)
            went_with = layer[f"neg_{what}"] == layer[f"pos_{what}"] == field
            settings[f"neg_{what}"] = settings[f"pos_{what}"] if went_with else field
        settings["neg_linestyle"] = self.neg_linestyle_combo.currentData()
        self._show_followers(settings)
        box = tuple(field.value() for field in self.rms_fields)
        if not box_problem(box):
            settings["rms_box"] = box
        return settings

    def _levels_from_fields(self, layer, kind):
        """The levels as they are typed, in the numbers of a layer. While one of them is
        no number they are as they were."""
        try:
            above, below = (
                [level_of(number, kind) for number in read_levels(field.text())]
                for field in (self.pos_levels_edit, self.neg_levels_edit)
            )
        except ValueError:
            return {}
        went_with = layer["level_type"] == kind and layer["neg_levels"] and layer["neg_levels"] == layer["pos_levels"]
        if went_with and write_levels(below) == write_levels(layer["pos_levels"]):
            below = above
        return {"level_type": kind, "pos_levels": above, "neg_levels": below}

    def _show_followers(self, settings):
        """What went along with those above zero stands in the fields of those below."""
        self._loading = True
        self._set_colour(self.neg_color_combo, settings["neg_color"])
        self.neg_linewidth_spin.setValue(settings["neg_linewidth"])
        if "neg_levels" in settings and not self.neg_levels_edit.hasFocus():
            self._write(self.neg_levels_edit, settings["neg_levels"], settings["level_type"])
        self._loading = False

    def _options_from_fields(self):
        return {
            **self.options,
            "show_legend": self.show_legend_switch.isChecked(),
            "legend_loc": self.legend_loc_combo.currentData(),
            "legend_fontsize": self.legend_fontsize_spin.value(),
            "legend_levels": self.legend_levels_switch.isChecked(),
            "legend_show_negative": self.legend_negative_switch.isChecked(),
            "show_full_extent": self.show_full_extent_switch.isChecked(),
            "downsample": self.downsample_switch.isChecked(),
        }

    def get_layers(self):
        """The settings of the sets, that of the one that is chosen as it stands."""
        self._store()
        return [dict(layer) for layer in self.layers]

    def get_options(self):
        """What all sets share."""
        return dict(self.options)

    # -------------------------------------------------------------- to leave it
    def go(self):
        """Done: they stay as they are."""
        self._take_typed()
        self.accept()

    def closeEvent(self, event):
        """The window's X puts the window away and nothing else: what it did is in the
        picture. (Of a video nothing is done before "Done".)"""
        if self.for_video:
            super().closeEvent(event)
        else:
            self.go()

    def reject(self):
        """Cancel, and Esc: they are as they were before."""
        self._typed.stop()
        if not self.for_video and self._is_changed():
            self._draw_them(*self._before)
        super().reject()

    def _is_changed(self):
        return (self.get_layers(), self.get_options()) != self._before[:2]

    def keyPressEvent(self, event):
        """Enter in a field takes what is typed there and does not close the window. Esc
        asks first where something was changed: it is pressed by accident too."""
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and isinstance(self.focusWidget(), (QLineEdit, QAbstractSpinBox)):
            return
        if event.key() == Qt.Key_Escape and not self.for_video and self._is_changed():
            if not ask(
                self, "Take the changes back?", "The contours will be as they were before this window was opened.",
                "Take them back", "Keep them",
            ):  # fmt: skip
                self.go()
                return
        super().keyPressEvent(event)
