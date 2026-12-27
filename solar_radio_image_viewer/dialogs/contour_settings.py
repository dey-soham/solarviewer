"""
The contour settings: the layers of contours drawn on an image, or on the
frames of a video, each with its source, levels, look and RMS box, and what
they share.
"""

import logging
import math
import os
import re

from PyQt5 import sip
from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.places import menu_path
from ..processing.contour_layers import (
    CONTOUR_COLOR_NAMES,
    CONTOUR_LAYER_COLORS,
    MAX_CONTOUR_LAYERS,
    contour_layer_name,
    contour_layer_settings,
    default_contour_options,
    new_contour_layer,
)
from ..processing.image_data import default_rms_box
from ..processing.planes import Planes, plane_to_show
from ..processing.stokes import uses_rms
from ..ui.busy import busy
from ..ui.geometry import fit_to_screen
from ..ui.item_delegates import DisabledItemDelegate
from ..ui.open_image import choose_image
from ..ui.stokes_picker import PRODUCTS, offer_correlations, offer_products
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, set_hand_cursor, set_tone, theme_manager, themed
from ..ui.widgets import DecimalSpinBox, PathEdit, as_typed, button_bar, dialog_layout, kicker, segmented
from .form import (
    BOX_NAMES,
    BOX_NOTE,
    box_problem,
    box_spins,
    field_label,
    follow_swatches,
    form_block,
    line_style_combo,
    swatch_icon,
)

logger = logging.getLogger(__name__)

# The levels by the layer's level_type: its name, what its numbers are, and
# those it starts with
LEVEL_TYPES = {
    "fraction": (
        "Fraction", "Fractions of the largest absolute value in the contour image.", (0.1, 0.3, 0.5, 0.7, 0.9)
    ),
    "sigma": ("Sigma", "Multiples of σ, the noise in the layer's RMS box.", (3, 6, 9, 12, 15, 20, 25, 30)),
    "absolute": ("Absolute", "Values in the unit of the contour image.", (50, 100, 500, 1000, 5000, 10000)),
}

# The buttons that fill in others
LEVEL_SETS = {
    "fraction": {
        "5 levels": (0.1, 0.3, 0.5, 0.7, 0.9),
        "3 levels": (0.3, 0.6, 0.9),
        "Dense": (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9),
    },
    "sigma": {
        "5 levels": (3, 6, 10, 15, 20),
        "3 levels": (3, 10, 20),
        "Dense": (3, 5, 7, 10, 15, 20, 30, 50),
    },
    "absolute": {
        "5 levels": (100, 500, 1000, 5000, 10000),
        "3 levels": (100, 1000, 10000),
        "Dense": (50, 100, 200, 500, 1000, 2000, 5000, 10000),
    },
}

# Offered after the default palette; not all of these suit colour-blind viewers
EXTRA_COLORS = [
    ("Red", "red"),
    ("Green", "green"),
    ("Pure blue", "blue"),
    ("Cyan", "cyan"),
    ("Magenta", "magenta"),
    ("Lime", "lime"),
]

LEGEND_POSITIONS = [
    ("Upper right", "upper right"),
    ("Upper left", "upper left"),
    ("Lower right", "lower right"),
    ("Lower left", "lower left"),
    ("Best", "best"),
]


def read_levels(text):
    """The levels typed in ``text``, separated by commas or spaces. Raises
    ValueError, saying which is not a number."""
    levels = []
    for word in re.split(r"[,;\s]+", text.strip()):
        try:
            level = float(word or "nan")
        except ValueError:
            level = math.nan
        if math.isfinite(level):
            levels.append(level)
        elif word:
            raise ValueError(f"“{word}” is not a number")
    return levels


def write_levels(levels):
    return ", ".join(f"{level:.12g}" for level in levels)


def _hint(text=""):
    label = QLabel(text)
    label.setObjectName("Hint")
    label.setWordWrap(True)
    return label


def _name(text):
    """A name inside a row, after a field: only as wide as itself (a row's
    first name has the width of the others)."""
    label = QLabel(text)
    label.setObjectName("Hint")
    return label


class ContourSettingsDialog(QDialog):
    """Edits contour layers (up to MAX_CONTOUR_LAYERS): the list at the left
    holds them, the tabs show the selected one.

    With ``apply``, a function without arguments, the window stays open and
    its Apply calls that, to take ``get_layers`` and ``get_options``;
    without, it is answered with OK or Cancel.
    """

    def __init__(
        self, parent=None, layers=None, options=None, for_video=False, series_folder_picker=None, apply=None
    ):
        super().__init__(parent)
        # For videos: layers can also be a series of files (one per frame),
        # and "the current image" is each frame's own image
        self.for_video = for_video
        # Choosing the series folder some other way (a server's folder):
        # series_folder_picker(start) -> folder or None
        self.series_folder_picker = series_folder_picker
        self._apply = apply
        self.setWindowTitle("Contour settings")
        self.layers = [contour_layer_settings(layer) for layer in (layers or [new_contour_layer()])]
        self.options = dict(default_contour_options(), **(options or {}))
        self._current_row = 0
        self._loading_layer = True  # (until its fields are there to be read)
        self._rms_hint_text = ""  # what the RMS box tab says while nothing is wrong in it

        layout = dialog_layout(self)
        body = QHBoxLayout()
        body.setSpacing(SPACE_L)
        body.addWidget(self._build_layer_panel())
        self.tab_widget = QTabWidget()
        self.tab_widget.addTab(self._source_page(), "Source")
        self.tab_widget.addTab(self._levels_page(), "Levels")
        self.tab_widget.addTab(self._appearance_page(), "Appearance")
        self.tab_widget.addTab(self._rms_page(), "RMS box")
        body.addWidget(self.tab_widget, 1)
        layout.addLayout(body, 1)
        layout.addLayout(self._shared_options())
        if apply is not None:
            main = dict(primary=("Apply", self._on_apply), secondary=("Close", self.close))
        else:
            main = dict(primary=("OK", self.accept), secondary=("Cancel", self.reject))
        bar, self._buttons = button_bar(**main, extras=[("Reset layer", self._reset_to_defaults)])
        self._primary = self._buttons["Apply" if apply is not None else "OK"]
        self._buttons["Reset layer"].setToolTip("Give the selected layer the settings of a new one")
        layout.addWidget(bar)

        self._load_layer_into_widgets(self.layers[0])
        self._follow_edits()
        themed(self, self._outline_layer_swatches)
        fit_to_screen(self, 780, 520)
        set_hand_cursor(self)

    def _on_apply(self):
        """Apply, without a second one while the first is still waiting."""
        self._primary.setEnabled(False)
        try:
            self._apply()
        finally:
            if not sip.isdeleted(self):  # (closed while it waited)
                self._check()

    # ---------- The tabs ----------

    @staticmethod
    def _page():
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(SPACE_M)
        layout.setContentsMargins(0, SPACE_M, 0, 0)
        return page, layout

    @staticmethod
    def _row(layout, *widgets, stretch=True):
        """``widgets`` in a row; the last takes the room there is left
        unless ``stretch``."""
        row = QHBoxLayout()
        row.setSpacing(SPACE_M)
        for widget in widgets:
            row.addWidget(widget, 0 if stretch or widget is not widgets[-1] else 1)
        if stretch:
            row.addStretch()
        layout.addLayout(row)
        return row

    def _source_page(self):
        page, layout = self._page()

        self.layer_label_edit = QLineEdit()
        self.layer_label_edit.setToolTip(
            "Name of this layer in the legend.\nLeave empty to name it after its source and Stokes."
        )
        self._row(layout, field_label("Label"), self.layer_label_edit, stretch=False)

        self.same_image_radio = QRadioButton("Video image" if self.for_video else "Current image")
        self.same_image_radio.setToolTip(
            "Contours of each frame's own image" if self.for_video
            else "Contours of the image shown, whichever it is. Of a difference, those of the image itself"
        )
        self.external_image_radio = QRadioButton("Another image")
        self.external_image_radio.setToolTip(
            "Contours of another file, placed by its sky coordinates.\n"
            "RA/Dec and solar coordinates are converted into each other where the two differ."
        )
        self.series_radio = QRadioButton("Series")
        self.series_radio.setToolTip(
            "A file per frame: the files in a folder matching a pattern,\n"
            "each frame taking the one nearest to it in observation time"
        )
        self.series_radio.setVisible(self.for_video)
        self._row(layout, field_label("Source"), self.same_image_radio, self.external_image_radio, self.series_radio)
        self.difference_hint = _hint("The image is shown as a difference: these contours are of the image itself.")
        layout.addWidget(self.difference_hint)

        self.stokes_combo = QComboBox()
        self.stokes_combo.addItems(PRODUCTS)
        self.stokes_combo.setItemDelegate(DisabledItemDelegate(self.stokes_combo))
        self.stokes_combo.setToolTip("The Stokes product to draw contours of; greyed: the image has no planes for it")
        self.threshold_label = _name("Threshold (σ)")
        self.threshold_spin = DecimalSpinBox()
        self.threshold_spin.setRange(0.0, 50.0)
        self.threshold_spin.setSingleStep(0.5)
        self.threshold_spin.setDecimals(1)
        self._row(
            layout, field_label("Stokes"), self.stokes_combo, self.threshold_label, self.threshold_spin
        ).insertSpacing(2, SPACE_L)

        # Of another image: its file
        self.external_group = QWidget()
        rows = QVBoxLayout(self.external_group)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(SPACE_M)
        self.file_path_edit = PathEdit()
        self.file_path_edit.setPlaceholderText("FITS file or CASA image")
        self.file_path_edit.setReadOnly(True)
        self.browse_button = QPushButton("Browse…")
        self.browse_button.setToolTip("Choose the image to draw contours of")
        self.browse_button.clicked.connect(self.browse_file)
        row = self._row(rows, field_label("Image"), self.file_path_edit, stretch=False)
        row.addWidget(self.browse_button)
        # ...and of a cube its plane, listed by number: that can be typed
        self.plane_row = QWidget()
        self.plane_label, self.plane_combo = field_label("Channel"), QComboBox()
        self.plane_combo.setMaxVisibleItems(18)
        self.plane_combo.setToolTip("Which plane of the cube to draw contours of. Type its number to go to it")
        plane_row = QVBoxLayout(self.plane_row)
        plane_row.setContentsMargins(0, 0, 0, 0)
        self._row(plane_row, self.plane_label, self.plane_combo)
        rows.addWidget(self.plane_row)
        layout.addWidget(self.external_group)

        # Of a series: its folder and the names of its files (videos only)
        self.series_group = QWidget()
        rows = QVBoxLayout(self.series_group)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(SPACE_M)
        self.series_dir_edit = PathEdit()
        self.series_dir_edit.setPlaceholderText("Folder of the contour images")
        series_browse = QPushButton("Browse…")
        series_browse.setToolTip("Choose the folder of the contour images")
        series_browse.clicked.connect(self._browse_series_dir)
        row = self._row(rows, field_label("Folder"), self.series_dir_edit, stretch=False)
        row.addWidget(series_browse)
        self.series_pattern_edit = QLineEdit()
        self.series_pattern_edit.setToolTip("Which files of the folder: * stands for any characters, as in *I-image.fits")
        self._row(rows, field_label("Pattern"), self.series_pattern_edit, stretch=False)
        layout.addWidget(self.series_group)
        layout.addStretch()

        self.stokes_combo.currentTextChanged.connect(self._update_threshold_use)
        for radio in (self.same_image_radio, self.external_image_radio, self.series_radio):
            radio.toggled.connect(self._show_source_rows)
        self.same_image_radio.toggled.connect(self._update_stokes_for_current_source)
        self.external_image_radio.toggled.connect(self._update_stokes_for_current_source)
        return page

    def _levels_page(self):
        page, layout = self._page()
        self.level_type_combo = QComboBox()
        for level_type, (name, meaning, _levels) in LEVEL_TYPES.items():
            self.level_type_combo.addItem(name, level_type)
            self.level_type_combo.setItemData(self.level_type_combo.count() - 1, meaning, Qt.ToolTipRole)
        self.level_type_combo.setToolTip("What the numbers below are")
        self._row(layout, field_label("Level type"), self.level_type_combo)

        presets = []
        for name in LEVEL_SETS["fraction"]:
            button = QPushButton(name)
            button.setAutoDefault(False)
            button.setToolTip("Fill in " + ("many levels" if name == "Dense" else name) + " of this type, above and below zero")
            button.clicked.connect(
                lambda _=False, name=name: self._fill_levels(LEVEL_SETS[self.level_type_combo.currentData()][name])
            )
            presets.append(button)
        self._row(layout, field_label("Presets"), segmented(presets))

        self.pos_levels_edit, self.neg_levels_edit = QLineEdit(), QLineEdit()
        for name, edit, tip in (
            ("Positive", self.pos_levels_edit, "Levels above zero, separated by commas. Empty: none"),
            ("Negative", self.neg_levels_edit, "Levels below zero, with or without the minus. Empty: none"),
        ):
            edit.setToolTip(tip)
            edit.setPlaceholderText("None")
            edit.textChanged.connect(self._check)
            self._row(layout, field_label(name), edit, stretch=False)
        self.level_hint = _hint()
        layout.addWidget(self.level_hint)
        layout.addStretch()
        self.level_type_combo.currentIndexChanged.connect(self._level_type_changed)
        return page

    def _appearance_page(self):
        page, layout = self._page()
        for sign, title in (("pos", "Positive contours"), ("neg", "Negative contours")):
            grid = form_block(layout, title, pairs=3)
            color = QComboBox()
            for value in CONTOUR_LAYER_COLORS:
                self._add_color_item(color, CONTOUR_COLOR_NAMES[value], value)
            color.insertSeparator(color.count())
            for name, value in EXTRA_COLORS:
                self._add_color_item(color, name, value)
            follow_swatches(color)
            width = DecimalSpinBox()
            width.setRange(0.5, 5.0)
            width.setSingleStep(0.5)
            width.setDecimals(1)
            width.setToolTip("Width of the lines, in points")
            style = line_style_combo()
            for column, (label, field) in enumerate(
                ((field_label("Colour"), color), (_name("Width"), width), (_name("Style"), style))
            ):
                grid.addWidget(label, 0, 2 * column)
                grid.addWidget(field, 0, 2 * column + 1)
            setattr(self, f"{sign}_color_combo", color)
            setattr(self, f"{sign}_linewidth_spin", width)
            setattr(self, f"{sign}_linestyle_combo", style)
        self.neg_color_combo.setToolTip("Follows the positive contours' colour while it is the same")
        self.show_labels_checkbox = QCheckBox("Contour labels")
        self.show_labels_checkbox.setToolTip("Write each contour's value on its line")
        layout.addWidget(self.show_labels_checkbox)
        layout.addStretch()
        return page

    def _rms_page(self):
        page, layout = self._page()
        self.use_default_rms_box = QCheckBox()
        self.use_default_rms_box.setToolTip("Untick to give this layer a box of its own")
        self.use_default_rms_box.toggled.connect(self._rms_choice_changed)
        layout.addWidget(self.use_default_rms_box)
        self.rms_hint = _hint()
        layout.addWidget(self.rms_hint)
        self.rms_inputs_container = QWidget()
        inputs = QVBoxLayout(self.rms_inputs_container)
        inputs.setContentsMargins(0, 0, 0, 0)
        inputs.setSpacing(SPACE_M)
        grid = form_block(inputs, "Box (pixels)", pairs=2)
        self.rms_fields = box_spins(self._check)
        for index, (name, field) in enumerate(zip(BOX_NAMES, self.rms_fields)):
            grid.addWidget(field_label(name), index // 2, 2 * (index % 2))
            grid.addWidget(field, index // 2, 2 * (index % 2) + 1)
        inputs.addWidget(_hint(BOX_NOTE))
        layout.addWidget(self.rms_inputs_container)
        layout.addStretch()
        return page

    def _shared_options(self):
        """The options of all the layers together."""
        layout = QVBoxLayout()
        layout.setSpacing(SPACE_S)
        layout.addWidget(kicker("All layers"))

        self.show_legend_checkbox = QCheckBox("Show")
        self.show_legend_checkbox.setChecked(self.options["show_legend"])
        self.show_legend_checkbox.setToolTip("Name each contour layer in a legend on the image")
        self.legend_loc_combo = QComboBox()
        for text, value in LEGEND_POSITIONS:
            self.legend_loc_combo.addItem(text, value)
        self.legend_loc_combo.setCurrentIndex(max(self.legend_loc_combo.findData(self.options["legend_loc"]), 0))
        self.legend_loc_combo.setToolTip("Where the legend is placed on the image")
        size_label = _name("Font size")
        self.legend_fontsize_spin = QSpinBox()
        self.legend_fontsize_spin.setRange(5, 24)
        self.legend_fontsize_spin.setValue(int(self.options["legend_fontsize"]))
        self.legend_fontsize_spin.setToolTip("Size of the legend's text, in points")
        self.legend_negative_checkbox = QCheckBox("Name negative contours")
        self.legend_negative_checkbox.setChecked(self.options["legend_show_negative"])
        self.legend_negative_checkbox.setToolTip("Name the negative contours of each layer in the legend too")
        in_legend = (self.legend_loc_combo, size_label, self.legend_fontsize_spin, self.legend_negative_checkbox)
        self._row(layout, field_label("Legend"), self.show_legend_checkbox, *in_legend)

        def follow(shown):
            for widget in in_legend:
                widget.setEnabled(shown)

        self.show_legend_checkbox.toggled.connect(follow)
        follow(self.show_legend_checkbox.isChecked())

        self.show_full_extent_checkbox = QCheckBox("Full extent")
        self.show_full_extent_checkbox.setChecked(self.options["show_full_extent"])
        self.show_full_extent_checkbox.setToolTip(
            "Draw the contours of another image as far as they go. Off: only up to\n"
            "a quarter of this image's size beyond its edges, for when it is zoomed out"
        )
        self.downsample_checkbox = QCheckBox("Downsample")
        self.downsample_checkbox.setChecked(self.options["downsample"])
        self.downsample_checkbox.setToolTip(
            "Draw the contours of very large images faster: they are traced\non at most 2,048 × 2,048 of the pixels"
        )
        drawing = (field_label("Drawing"), self.show_full_extent_checkbox, self.downsample_checkbox)
        self._row(layout, *drawing)
        for widget in drawing:  # (of the main window: the frames of a video always have all of them)
            widget.setVisible(not self.for_video)
        return layout

    # ---------- What the fields say of each other ----------

    def _show_source_rows(self, *_):
        """The rows of the source chosen, and what its RMS box is by default."""
        self.external_group.setVisible(self.external_image_radio.isChecked())
        self.series_group.setVisible(self.series_radio.isChecked())
        self._show_difference_hint()
        self._show_rms_choice()

    def _show_difference_hint(self):
        difference = not self.for_video and getattr(self.parent(), "compared", None) is not None
        self.difference_hint.setVisible(difference and self.same_image_radio.isChecked())

    def changeEvent(self, event):
        # Come back to, the image may be shown as a difference, or not any more
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self._show_difference_hint()
        super().changeEvent(event)

    def _update_threshold_use(self, *_):
        """The threshold is for the products that have one."""
        used = uses_rms(self.stokes_combo.currentText())
        tip = (
            "Pixels whose signal is below this many σ (the noise in the layer's RMS box) have no contours."
            + ("" if self.for_video else "\nNor have those further from the Sun than the page Display says.")
            if used
            else "Only Lfrac, Vfrac, Q/I, U/I, U/V and PANG are cut at a multiple of the noise"
        )
        for widget in (self.threshold_label, self.threshold_spin):
            widget.setEnabled(used)
            widget.setToolTip(tip)

    def _noise_image(self):
        """What the noise of the layer is measured in: (its size, x by y,
        and the box it is measured in unless the layer has its own), or
        (None, None) where that is not known."""
        if self.same_image_radio.isChecked():
            tab = self.parent()
            data = getattr(tab, "current_image_data", None)
            if self.for_video or data is None:
                return None, None
            return data.shape, list(tab.current_rms_box)
        path = self.file_path_edit.text() if self.external_image_radio.isChecked() else ""
        if not path or not os.path.exists(path):
            return None, None
        from ..processing.image_meta import sky_shape

        try:
            size = sky_shape(path)
        except Exception as e:
            logger.warning(f"No size of {path}: {e}")
            return None, None
        return size, default_rms_box(size)

    def _rms_choice_changed(self, default):
        """A box of the layer's own starts as the one it had."""
        box = None if default or self._loading_layer else self._noise_image()[1]
        if box:
            self._show_rms_box(box)
        self._show_rms_choice()
        self._store_current_layer()

    def _show_rms_box(self, box):
        for field, value in zip(self.rms_fields, box):
            field.blockSignals(True)
            field.setValue(value)
            field.blockSignals(False)
        self._check()

    def _show_rms_choice(self):
        """Which box the noise is measured in, in words."""
        default = self.use_default_rms_box.isChecked()
        of_the_image = self.same_image_radio.isChecked() and not self.for_video
        self.use_default_rms_box.setText("The image's RMS box" if of_the_image else "Default box")
        size, box = self._noise_image()
        if not default:
            hint = "σ is measured in this box. Keep it clear of sources."
            if size:
                hint += f" The contour image has {size[0]:,} × {size[1]:,} pixels."
        elif of_the_image:
            hint = "σ is measured where the image's Box RMS is"
            if box:
                hint += f": X {box[0]} to {box[1]}, Y {box[2]} to {box[3]}"
            hint += f". {menu_path('noise box')} changes it."
        else:
            hint = "σ is measured in a band along the bottom of the contour image."
        self._rms_hint_text = hint
        self.rms_inputs_container.setVisible(not default)
        self._check()

    def _check(self, *_):
        """Say what is wrong with what was typed, if anything is, and do not
        offer to apply it."""
        levels = box = ""
        for name, edit in (("Positive", self.pos_levels_edit), ("Negative", self.neg_levels_edit)):
            try:
                read_levels(edit.text())
            except ValueError as e:
                levels = levels or f"{name} levels: {e}. Separate them with commas."
        if not self.use_default_rms_box.isChecked():
            box = box_problem([field.value() for field in self.rms_fields])
        for hint, wrong, usual in (
            (self.level_hint, levels, LEVEL_TYPES[self.level_type_combo.currentData()][1]),
            (self.rms_hint, box, self._rms_hint_text),
        ):
            hint.setText(wrong or usual)
            set_tone(hint, "error" if wrong else None)
        self._primary.setEnabled(not (levels or box))
        self._primary.setToolTip(levels or (box and f"RMS box: {box}"))

    # ---------- Levels ----------

    def _level_type_changed(self, *_):
        """Numbers of one type mean nothing as another: start with that
        type's own."""
        self._fill_levels(LEVEL_TYPES[self.level_type_combo.currentData()][2])

    def _fill_levels(self, levels):
        self.pos_levels_edit.setText(write_levels(levels))
        self.neg_levels_edit.setText(write_levels(levels))
        self._check()

    # ---------- The source and its Stokes ----------

    def browse_file(self):
        # With a server connected, the image is chosen there
        main_window = self.parent().window() if self.parent() else None
        connection = getattr(main_window, "remote_connection", None)
        if connection is not None and connection.is_connected():
            with busy("Opening the server's files…", self):
                from ..remote.file_cache import RemoteFileCache
                from ..remote.remote_file_browser import RemoteFileBrowser

                cache = getattr(main_window, "remote_cache", None) or RemoteFileCache()
                # Either kind of image: a FITS file or a CASA image folder
                browser = RemoteFileBrowser(connection, cache=cache, parent=self, casa_mode=None)
            browser.fileSelected.connect(self._take_file)
            browser.exec_()
            return
        current = self.file_path_edit.text()
        path = choose_image(
            self, "Select the contour image", os.path.dirname(current.rstrip("/")) if current else ""
        )
        if path:
            self._take_file(path)

    def _take_file(self, path):
        plane, of_planes = self.plane_combo.currentIndex(), self.plane_combo.count()
        self.layers[self._current_row]["plane"] = 0  # (that was the other image's)
        self.file_path_edit.setText(path)
        self._offer_planes(path, plane, of_planes)
        self._update_stokes_combo_for_external(path)
        self._show_rms_choice()

    def _offer_planes(self, path, plane=0, of_planes=None):
        """The planes of the image ``path`` to choose from, if it is a cube;
        ``plane`` is chosen, if it has as many as it is one of (see
        planes.plane_to_show)."""
        planes, plane = plane_to_show(path, plane, of_planes) if path and os.path.exists(path) else (Planes(), 0)
        self.plane_combo.clear()
        self.plane_row.setVisible(len(planes) > 1)
        if len(planes) > 1:
            self.plane_label.setText(planes.kind)
            self.plane_combo.addItems([one.label.partition(" ")[2] for one in planes])
            self.plane_combo.setCurrentIndex(plane)

    def _update_stokes_combo_state(self, available_stokes):
        """Offer the products of an image with ``available_stokes``: its
        correlation planes (RR, LL...) after the usual ones, those it has no
        planes for greyed. A product it does not have is no longer chosen."""
        combo = self.stokes_combo
        offer_correlations(combo, len(PRODUCTS), available_stokes)
        offer_products(combo, available_stokes)
        if not self._loading_layer and not combo.model().item(combo.currentIndex()).isEnabled():
            combo.setCurrentText(next(iter(available_stokes), "I"))

    def _update_stokes_combo_for_external(self, imagepath):
        """Update stokes combo based on an external image file."""
        if not imagepath or not os.path.exists(imagepath):
            return
        try:
            with busy(f"Reading {os.path.basename(imagepath.rstrip('/'))}…", self):
                from ..processing.stokes import get_available_stokes

                available_stokes = get_available_stokes(imagepath)
            self._update_stokes_combo_state(available_stokes)
        except Exception as e:
            logger.warning(f"Could not detect Stokes from {imagepath}: {e}")

    def _update_stokes_for_current_source(self, *_):
        """The Stokes choices of the image the layer is of."""
        if not self.same_image_radio.isChecked():
            self._update_stokes_combo_for_external(self.file_path_edit.text())
        elif getattr(self.parent(), "imagename", None):
            try:
                from ..processing.stokes import get_available_stokes

                self._update_stokes_combo_state(get_available_stokes(self.parent().imagename))
            except Exception as e:
                logger.warning(f"Could not detect Stokes: {e}")

    def _browse_series_dir(self):
        start = self.series_dir_edit.text()
        if self.series_folder_picker is not None:
            directory = self.series_folder_picker(start)
        else:
            directory = QFileDialog.getExistingDirectory(self, "Select the folder of the contour images", start)
        if directory:
            self.series_dir_edit.setText(directory)

    # ---------- Layers ----------

    def _layer_name(self, layer):
        return contour_layer_name(layer, "Image" if self.for_video else "Current image")

    def _build_layer_panel(self):
        """The layer list with Add / Duplicate / Remove."""
        panel = QWidget()
        panel.setFixedWidth(panel.fontMetrics().averageCharWidth() * 32)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        layout.addWidget(kicker("Layers"))

        self.layer_list = QListWidget()
        self.layer_list.setSelectionMode(QAbstractItemView.SingleSelection)
        for layer in self.layers:
            self.layer_list.addItem(self._new_layer_item(layer))
        self.layer_list.setCurrentRow(0)
        self.layer_list.currentRowChanged.connect(self._on_layer_selected)
        self.layer_list.itemChanged.connect(self._on_layer_item_changed)
        layout.addWidget(self.layer_list, 1)

        self.add_layer_btn = QPushButton("Add")
        self.add_layer_btn.clicked.connect(self._add_layer)
        self.duplicate_layer_btn = QPushButton("Duplicate")
        self.duplicate_layer_btn.clicked.connect(self._duplicate_layer)
        self.remove_layer_btn = QPushButton("Remove")
        self.remove_layer_btn.clicked.connect(self._remove_layer)
        buttons = QHBoxLayout()
        buttons.setSpacing(SPACE_S)
        for button in (self.add_layer_btn, self.duplicate_layer_btn, self.remove_layer_btn):
            button.setAutoDefault(False)
            buttons.addWidget(button)
        layout.addLayout(buttons)

        self.layer_count_label = QLabel()
        self.layer_count_label.setObjectName("Hint")
        layout.addWidget(self.layer_count_label)
        self._update_layer_buttons()
        return panel

    def _follow_edits(self):
        """Keep the list entry's name and colour in step with the edits."""
        for signal in (
            self.layer_label_edit.textChanged,
            self.stokes_combo.currentTextChanged,
            self.file_path_edit.textChanged,
            self.plane_combo.currentIndexChanged,
            self.same_image_radio.toggled,
            self.series_radio.toggled,
            self.series_dir_edit.textChanged,
        ):
            signal.connect(self._store_current_layer)
        self.pos_color_combo.currentIndexChanged.connect(self._on_pos_color_changed)

    def _new_layer_item(self, layer):
        item = QListWidgetItem()
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        self._show_layer_on_item(item, layer)
        return item

    def _show_layer_on_item(self, item, layer):
        self.layer_list.blockSignals(True)
        name = self._layer_name(layer)
        item.setText(name)
        item.setToolTip(as_typed(f"{name}\nTick to show its contours, untick to hide them"))
        item.setIcon(
            swatch_icon(layer.get("pos_color", "white"), theme_manager.palette["text_3"])
        )
        item.setCheckState(Qt.Checked if layer.get("enabled", True) else Qt.Unchecked)
        self.layer_list.blockSignals(False)

    def _outline_layer_swatches(self, _palette):
        for row, layer in enumerate(self.layers):
            self._show_layer_on_item(self.layer_list.item(row), layer)

    def _update_layer_buttons(self):
        count = len(self.layers)
        full = count >= MAX_CONTOUR_LAYERS
        for button, enabled, tip, why_not in (
            (self.add_layer_btn, not full, "Add a contour layer", f"There can be {MAX_CONTOUR_LAYERS} layers"),
            (
                self.duplicate_layer_btn, not full,
                "Copy the selected layer, e.g. to show another Stokes of the same file",
                f"There can be {MAX_CONTOUR_LAYERS} layers",
            ),
            (self.remove_layer_btn, count > 1, "Remove the selected layer", "The only layer: untick it to hide it"),
        ):
            button.setEnabled(enabled)
            button.setToolTip(tip if enabled else why_not)
        # (not "1 of 10", which reads as a page count)
        self.layer_count_label.setText(
            f"{count} layer{'' if count == 1 else 's'} · "
            + ("the most there can be" if full else f"up to {MAX_CONTOUR_LAYERS}")
        )

    def _unused_color(self):
        used = {layer.get(key) for layer in self.layers for key in ("pos_color", "neg_color")}
        for color in CONTOUR_LAYER_COLORS:
            if color not in used:
                return color
        return CONTOUR_LAYER_COLORS[len(self.layers) % len(CONTOUR_LAYER_COLORS)]

    def _append_layer(self, layer):
        self._store_current_layer()
        self.layers.append(layer)
        self.layer_list.addItem(self._new_layer_item(layer))
        self.layer_list.setCurrentRow(len(self.layers) - 1)
        self._update_layer_buttons()

    def _add_layer(self):
        color = self._unused_color()
        self._append_layer(contour_layer_settings(new_contour_layer(pos_color=color, neg_color=color)))
        self.tab_widget.setCurrentIndex(0)

    def _duplicate_layer(self):
        self._store_current_layer()
        color = self._unused_color()
        layer = dict(self.layers[self._current_row])
        layer.update(id=new_contour_layer()["id"], label="", pos_color=color, neg_color=color)
        self._append_layer(layer)
        # Most often the copy is for another Stokes of the same source
        self.tab_widget.setCurrentIndex(0)
        self.stokes_combo.setFocus()

    def _remove_layer(self):
        row = self._current_row
        del self.layers[row]
        self._loading_layer = True  # the removed layer must not be stored back
        self.layer_list.takeItem(row)
        self._loading_layer = False
        self._current_row = min(row, len(self.layers) - 1)
        self.layer_list.setCurrentRow(self._current_row)
        self._load_layer_into_widgets(self.layers[self._current_row])
        self._update_layer_buttons()

    def _reset_to_defaults(self):
        """Give the selected layer the settings of a new one in its place."""
        old = self.layers[self._current_row]
        layer = contour_layer_settings(new_contour_layer(self._current_row))
        layer.update(id=old["id"], enabled=old.get("enabled", True))
        self.layers[self._current_row] = layer
        self._load_layer_into_widgets(layer)
        self._show_layer_on_item(self.layer_list.item(self._current_row), layer)

    def _on_layer_selected(self, row):
        if self._loading_layer or row < 0 or row >= len(self.layers):
            return
        self._store_current_layer()
        self._current_row = row
        self._load_layer_into_widgets(self.layers[row])

    def _on_layer_item_changed(self, item):
        row = self.layer_list.row(item)
        if 0 <= row < len(self.layers):
            self.layers[row]["enabled"] = item.checkState() == Qt.Checked

    def _on_pos_color_changed(self, *_):
        """Negative contours keep matching the positive ones unless they were
        given a colour of their own."""
        if self._loading_layer:
            return
        layer = self.layers[self._current_row]
        if self._color(self.neg_color_combo) == layer.get("pos_color"):
            self._set_color(self.neg_color_combo, self._color(self.pos_color_combo))
        self._store_current_layer()

    @staticmethod
    def _add_color_item(combo, name, color):
        combo.addItem(swatch_icon(color, theme_manager.palette["text_3"]), name, color)

    def _set_color(self, combo, color):
        """Select ``color`` (a Matplotlib colour) in a colour combo, adding it
        if it isn't offered (e.g. a colour from an older version)."""
        index = combo.findData(color)
        if index < 0:
            self._add_color_item(combo, str(color), color)
            index = combo.count() - 1
        combo.setCurrentIndex(index)

    @staticmethod
    def _color(combo):
        return combo.currentData() or combo.currentText()

    def _store_current_layer(self, *_):
        """Save the widgets into the selected layer and refresh its list entry."""
        if self._loading_layer:
            return
        layer = self._layer_from_widgets(self.layers[self._current_row])
        self.layers[self._current_row] = layer
        self._show_layer_on_item(self.layer_list.item(self._current_row), layer)
        self._show_own_name(layer)

    def _show_own_name(self, layer):
        """What ``layer`` is called without a label, in that field."""
        self.layer_label_edit.setPlaceholderText(self._layer_name(dict(layer, label="")))

    def _load_layer_into_widgets(self, layer):
        """Show ``layer``'s settings in the tabs."""
        layer = {**new_contour_layer(), **layer}
        self._loading_layer = True
        try:
            self.layer_label_edit.setText(layer["label"])
            self._show_own_name(layer)

            self.series_dir_edit.setText(layer.get("series_dir", ""))
            self.series_pattern_edit.setText(layer.get("series_pattern", "*.fits"))
            self.file_path_edit.setText(layer["external_image"])
            self._offer_planes(layer["external_image"], layer["plane"])
            if layer["source"] == "series" and self.for_video:
                self.series_radio.setChecked(True)
            elif layer["source"] == "external":
                self.external_image_radio.setChecked(True)
            else:
                self.same_image_radio.setChecked(True)
            self._update_stokes_for_current_source()
            # (contours called Vfrac V/I in 1.3, as saved video presets do)
            self.stokes_combo.setCurrentText({"V/I": "Vfrac"}.get(layer["stokes"], layer["stokes"]))
            self.threshold_spin.setValue(layer["threshold"])

            # Without its signal: changing the type resets the levels
            self.level_type_combo.blockSignals(True)
            self.level_type_combo.setCurrentIndex(max(self.level_type_combo.findData(layer["level_type"]), 0))
            self.level_type_combo.blockSignals(False)
            self.pos_levels_edit.setText(write_levels(layer["pos_levels"]))
            self.neg_levels_edit.setText(write_levels(layer["neg_levels"]))

            for sign, color, width, style in (
                ("pos", self.pos_color_combo, self.pos_linewidth_spin, self.pos_linestyle_combo),
                ("neg", self.neg_color_combo, self.neg_linewidth_spin, self.neg_linestyle_combo),
            ):
                self._set_color(color, layer[f"{sign}_color"])
                width.setValue(layer[f"{sign}_linewidth"])
                style.setCurrentIndex(max(style.findData(layer[f"{sign}_linestyle"]), 0))
            self.show_labels_checkbox.setChecked(layer["show_labels"])

            self.use_default_rms_box.setChecked(layer["use_default_rms_region"])
            self._show_rms_box(layer["rms_box"])
            self._show_source_rows()
            self._update_threshold_use()
        finally:
            self._loading_layer = False

    def _layer_from_widgets(self, layer):
        """``layer`` updated with the settings shown in the tabs."""
        settings = dict(layer)
        if self.series_radio.isChecked():
            source = "series"
        else:
            source = "external" if self.external_image_radio.isChecked() else "same"
        settings.update(
            label=self.layer_label_edit.text().strip(),
            source=source,
            series_dir=self.series_dir_edit.text().strip(),
            series_pattern=self.series_pattern_edit.text().strip() or "*.fits",
            external_image=self.file_path_edit.text(),
            # (the planes of one that is not there, now, are not known)
            plane=max(self.plane_combo.currentIndex(), 0) if self.plane_combo.count() else layer.get("plane", 0),
            stokes=self.stokes_combo.currentText(),
            threshold=self.threshold_spin.value(),
            level_type=self.level_type_combo.currentData(),
            use_default_rms_region=self.use_default_rms_box.isChecked(),
            pos_color=self._color(self.pos_color_combo),
            neg_color=self._color(self.neg_color_combo),
            pos_linewidth=self.pos_linewidth_spin.value(),
            neg_linewidth=self.neg_linewidth_spin.value(),
            pos_linestyle=self.pos_linestyle_combo.currentData(),
            neg_linestyle=self.neg_linestyle_combo.currentData(),
            show_labels=self.show_labels_checkbox.isChecked(),
        )
        for key, edit in (("pos_levels", self.pos_levels_edit), ("neg_levels", self.neg_levels_edit)):
            try:
                settings[key] = read_levels(edit.text())
            except ValueError:
                pass  # (a typo keeps the levels there were, and is not applied)
        box = tuple(field.value() for field in self.rms_fields)
        if not box_problem(box):
            settings["rms_box"] = box
        return settings

    def get_layers(self):
        """The layers' settings, the selected one as currently edited."""
        self._store_current_layer()
        return [dict(layer) for layer in self.layers]

    def get_options(self):
        """Settings shared by all layers."""
        return {
            "show_legend": self.show_legend_checkbox.isChecked(),
            "legend_loc": self.legend_loc_combo.currentData(),
            "legend_fontsize": self.legend_fontsize_spin.value(),
            "legend_show_negative": self.legend_negative_checkbox.isChecked(),
            "show_full_extent": self.show_full_extent_checkbox.isChecked(),
            "downsample": self.downsample_checkbox.isChecked(),
        }
