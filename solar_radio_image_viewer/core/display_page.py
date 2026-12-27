"""
The inspector's page Display: what lies over the image, the range and the
curve of its colours, and how it is read.
"""

import logging
import math

import matplotlib.pyplot as plt
from PyQt5.QtCore import QSize, Qt, QTimer
from PyQt5.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.form import readable_number
from ..processing.stokes import SUN_RADIUS_ARCMIN, uses_rms
from ..tools.image_stats import IMAGE_STATISTICS_TIPS
from ..tools.sun_overlays import SCALE_BAR_TIP, SUN_GRID_TIP
from ..ui.geometry import fit_width_to_text
from ..ui.histogram import LevelsHistogram
from ..ui.icons import launcher_icon
from ..ui.looks import RADIO_COLORMAPS
from ..ui.searchable_combobox import ColormapSelector
from ..ui.stretch_combo import StretchCombo
from ..ui.styles import SPACE_M, SPACE_S, set_tone
from ..ui.widgets import inline_unit, kicker_row, link_button, segmented, take_comma, toggle_row
from .loading import BEAM_TIP
from .panels import STATS_TO_COME, titled_block
from .presets import AUTO_RANGES

logger = logging.getLogger(__name__)

# The display ranges with a button: modes of presets.AUTO_RANGES
RANGE_PRESETS = ("minmax", "p1_99", "p01_999")
# The largest number a range can have: near that of single precision, which
# pixels are in, their colours overflow
LARGEST = 1e37


def _settings_button(tip, slot):
    button = QPushButton()
    button.setObjectName("IconOnlyNBGButton")
    button.setIcon(launcher_icon("gear_off.svg"))
    button.setIconSize(QSize(15, 15))
    button.setToolTip(tip)
    button.clicked.connect(slot)
    return button


class DisplayPageMixin:
    """Builds the page Display of a pane, and what its controls do.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
    """

    def _display_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        # (all of it fits a 900 px high window that shows four panes)
        layout.setContentsMargins(14, 16, 14, 6)
        layout.setSpacing(20)
        self.polarization_block = self._polarization_block()
        layout.addWidget(self.polarization_block)
        layout.addWidget(self._colours_block())
        layout.addWidget(self._overlays_block())
        self.intensity_block = self._intensity_block()
        layout.addWidget(self.intensity_block)
        layout.addWidget(self._image_block())
        layout.addStretch()
        return page

    @staticmethod
    def _rows(layout):
        """A grid in ``layout`` for names and the fields after them."""
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(SPACE_M)
        grid.setVerticalSpacing(SPACE_S)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        return grid

    def _polarization_block(self):
        """How much of a ratio or of the polarization angle is shown: in sight
        only with one of those."""
        block, layout, _ = titled_block("Polarization")
        grid = self._rows(layout)
        threshold_tip = (
            "Threshold, in units of the RMS (σ) measured in the RMS box.\n"
            "Lfrac, Vfrac, Q/I, U/I and U/V: pixels whose numerator is below "
            "threshold × RMS are left blank.\n"
            "PANG: pixels whose polarized intensity is below it are left blank.\n"
            "All six are also blank further from the Sun than the limit "
            "under this.\n"
            "Blank pixels count for nothing in statistics, the display range "
            "and contours.\n"
            "I, Q, U, V and L are shown as they are."
        )
        self.threshold_entry = QLineEdit("10")
        fit_width_to_text(self.threshold_entry, "000.0σ")
        self.threshold_entry.setAccessibleName("Threshold")
        self.threshold_entry.editingFinished.connect(self._on_threshold_edited)
        inline_unit(self.threshold_entry, "σ")
        limit_tip = (
            "How far from the Sun's centre Lfrac, Vfrac, Q/I, U/I, U/V and PANG "
            "are shown, in arcminutes. Further out they are left blank.\n"
            "0 shows them over the whole image: for emission far from the disk "
            "(a CME, a moving source), or an image whose Sun is not where the "
            "ephemeris puts it (no refraction correction).\n"
            "The centre is the Sun's position at the time of the image, or the "
            "middle of the image when the Sun is not in it.\n"
            "I, Q, U, V and L are shown everywhere."
        )
        self.sun_limit_entry = QLineEdit(f"{SUN_RADIUS_ARCMIN:g}")
        fit_width_to_text(self.sun_limit_entry, "000.0′")
        self.sun_limit_entry.setAccessibleName("Within")
        self.sun_limit_entry.editingFinished.connect(self._on_sun_limit_edited)
        inline_unit(self.sun_limit_entry, "′")
        self._threshold_controls = {}  # and what each says it does
        for row, (words, field, tip) in enumerate((
            ("Blank where weaker than", self.threshold_entry, threshold_tip),
            ("Blank further from the Sun than", self.sun_limit_entry, limit_tip),
        )):
            label = QLabel(words)
            label.setObjectName("Label")
            for control in (label, field):
                control.setToolTip(tip)
                self._threshold_controls[control] = tip
            grid.addWidget(label, row, 0)
            grid.addWidget(field, row, 1, Qt.AlignRight)
        take_comma(self.threshold_entry, self.sun_limit_entry)
        self.stokes_picker.productShown.connect(self._follow_threshold_use)
        return block

    def _follow_threshold_use(self, stokes):
        """The threshold and the limit round the Sun are there for the products
        they act on (Lfrac, Vfrac, Q/I, U/I, U/V, PANG)."""
        self.polarization_block.setVisible(self.current_image_data is not None and uses_rms(stokes))
        for control, tip in self._threshold_controls.items():
            control.setEnabled(True)  # (a composite has greyed them)
            control.setToolTip(tip)

    def _colours_block(self):
        """The colormap and the stretch, as take_usual_look sets them."""
        block, layout, _ = titled_block("Colours")
        grid = self._rows(layout)
        self.cmap_combo = ColormapSelector(
            preferred_items=RADIO_COLORMAPS, all_items=sorted(plt.colormaps())
        )
        self.cmap_combo.setToolTip("Colormap: the colours from the lowest value to the highest")
        self.cmap_combo.colormapSelected.connect(self._on_colormap_chosen)
        self.cmap_combo.colormapSelected.connect(self.update_display)
        self.stretch_combo = StretchCombo()
        self.stretch_combo.currentIndexChanged.connect(self.on_stretch_changed)
        for row, (words, field) in enumerate((("Colormap", self.cmap_combo), ("Stretch", self.stretch_combo))):
            label = QLabel(words)
            label.setObjectName("Label")
            grid.addWidget(label, row, 0)
            grid.addWidget(field, row, 1)
        return block

    def _overlays_block(self):
        self.plot_style_btn = link_button("Plot style…", self.show_plot_customization_dialog)
        self.plot_style_btn.setToolTip("The figure's title, the labels of its axes and colorbar, fonts, colours, ticks and margins")
        block, layout, _ = titled_block("Overlays", actions=[self.plot_style_btn])
        layout.setSpacing(6)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(0)

        self.show_beam_checkbox = QCheckBox("Beam")
        self.show_beam_checkbox.setChecked(True)
        self.show_beam_checkbox.setObjectName("Switch")
        self.show_beam_checkbox.setToolTip(BEAM_TIP)
        self.show_beam_checkbox.stateChanged.connect(self.on_checkbox_changed)
        self.beam_settings_button = _settings_button("Beam settings: its colours and width", self.show_beam_settings)

        self.show_grid_checkbox = QCheckBox("Coordinate grid")
        self.show_grid_checkbox.setChecked(False)
        self.show_grid_checkbox.setObjectName("Switch")
        self.show_grid_checkbox.setToolTip("Lines of equal coordinate over the image")
        self.show_grid_checkbox.stateChanged.connect(self.on_checkbox_changed)
        self.grid_settings_button = _settings_button(
            "Coordinate grid settings: its colour and lines", self.show_grid_settings
        )

        self.show_solar_disk_checkbox = QCheckBox("Solar disk")
        self.show_solar_disk_checkbox.setObjectName("Switch")
        self.show_solar_disk_checkbox.setToolTip("The Sun's outline, where the image's coordinates have it")
        self.show_solar_disk_checkbox.stateChanged.connect(self.on_checkbox_changed)
        self.solar_disk_center_button = _settings_button(
            "Solar disk settings: its line, place and size", self.set_solar_disk_center
        )

        self.show_contours_checkbox = QCheckBox("Contours")
        self.show_contours_checkbox.setChecked(False)
        self.show_contours_checkbox.setObjectName("Switch")
        self.show_contours_checkbox.setToolTip("Contours of this image, or of others")
        self.show_contours_checkbox.stateChanged.connect(self.on_contours_switched)
        self.contour_settings_button = _settings_button(
            "Contour settings: of which image, their levels and look", self.show_contour_settings
        )

        self.show_sun_grid_checkbox = QCheckBox("Sun grid")
        self.show_sun_grid_checkbox.setObjectName("Switch")
        self.show_sun_grid_checkbox.setToolTip(SUN_GRID_TIP)
        self.show_sun_grid_checkbox.stateChanged.connect(self.on_checkbox_changed)
        self.sun_grid_settings_button = _settings_button(
            "Sun grid settings: Stonyhurst or Carrington, how far apart its lines are, its look",
            self.show_sun_grid_settings,
        )

        self.show_scale_bar_checkbox = QCheckBox("Scale bar")
        self.show_scale_bar_checkbox.setObjectName("Switch")
        self.show_scale_bar_checkbox.setToolTip(SCALE_BAR_TIP)
        self.show_scale_bar_checkbox.stateChanged.connect(self.on_checkbox_changed)
        self.scale_bar_settings_button = _settings_button(
            "Scale bar settings: its unit, corner and compass", self.show_scale_bar_settings
        )

        self._overlay_rows = [
            toggle_row(self.show_beam_checkbox, self.beam_settings_button),
            toggle_row(self.show_grid_checkbox, self.grid_settings_button),
            toggle_row(self.show_solar_disk_checkbox, self.solar_disk_center_button),
            toggle_row(self.show_sun_grid_checkbox, self.sun_grid_settings_button),
            toggle_row(self.show_contours_checkbox, self.contour_settings_button),
            toggle_row(self.show_scale_bar_checkbox, self.scale_bar_settings_button),
        ]
        for index, row in enumerate(self._overlay_rows):
            grid.addWidget(row, index // 2, index % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        return block

    def _intensity_block(self):
        block, layout, self.range_unit_label = titled_block("Intensity range", "")

        # The histogram, the range draggable on it
        self.levels = LevelsHistogram()
        self.levels.dragStarted.connect(self._on_levels_grabbed)
        self.levels.rangeEdited.connect(self._on_levels_dragged)
        self.levels.rangeChanged.connect(self._on_levels_set)
        self.levels.fitRequested.connect(lambda: self.apply_auto_range("minmax"))
        # The image follows a drag as a quick preview (rendering's
        # begin_range_preview), drawn at most every so often, not on
        # every mouse event
        self._levels_timer = QTimer(self)
        self._levels_timer.setSingleShot(True)
        self._levels_timer.setInterval(40)
        self._levels_timer.timeout.connect(self._draw_levels_preview)
        self._levels_range = None
        layout.addWidget(self.levels)

        # Min and Max, their names above them
        fields = QGridLayout()
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setHorizontalSpacing(8)
        fields.setVerticalSpacing(3)
        self.vmin_entry = QLineEdit("0.0")
        self.vmin_entry.editingFinished.connect(self._on_range_typed)
        self.vmin_entry.setToolTip("The value drawn in the lowest colour, and all below it")
        self.vmax_entry = QLineEdit("1.0")
        self.vmax_entry.editingFinished.connect(self._on_range_typed)
        self.vmax_entry.setToolTip("The value drawn in the highest colour, and all above it")
        range_labels = []
        for column, (name, entry) in enumerate((("Min", self.vmin_entry), ("Max", self.vmax_entry))):
            label = QLabel(name)
            label.setObjectName("Meta")
            entry.setAccessibleName(name)
            fields.addWidget(label, 0, column)
            fields.addWidget(entry, 1, column)
            range_labels.append(label)
        layout.addLayout(fields)

        # Gamma
        gamma_layout = QHBoxLayout()
        gamma_layout.setSpacing(10)
        gamma_label = QLabel("Gamma")
        gamma_label.setObjectName("Hint")
        self.gamma_slider = QSlider(Qt.Horizontal)
        self.gamma_slider.setRange(1, 60)
        self.gamma_slider.setValue(20)
        self.gamma_slider.valueChanged.connect(self.update_gamma_value)
        self.gamma_slider.sliderReleased.connect(self._apply_gamma_change)
        self.gamma_entry = QLineEdit("1.0")
        self.gamma_entry.setObjectName("Mono")
        self.gamma_entry.setAlignment(Qt.AlignRight)
        fit_width_to_text(self.gamma_entry, "00.00")
        self.gamma_entry.editingFinished.connect(self.update_gamma_slider)
        for gamma in (self.gamma_slider, self.gamma_entry):
            gamma.setAccessibleName("Gamma")
        gamma_layout.addWidget(gamma_label)
        gamma_layout.addWidget(self.gamma_slider, 1)
        gamma_layout.addWidget(self.gamma_entry)
        layout.addLayout(gamma_layout)
        take_comma(self.vmin_entry, self.vmax_entry, self.gamma_entry)

        # Radial filter: coronagraph images drawn relative to the median
        # at each distance from the Sun (core/radial_filter.py)
        from .radial_filter import MODES

        self.radial_row = QWidget()
        radial_layout = QHBoxLayout(self.radial_row)
        radial_layout.setContentsMargins(0, 0, 0, 0)
        radial_layout.setSpacing(10)
        radial_label = QLabel("Radial filter")
        radial_label.setObjectName("Hint")
        self.radial_combo = QComboBox()
        self.radial_combo.addItems([name for name, _ in MODES.values()])
        # (its longest entry asked for more than the inspector has)
        self.radial_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.radial_combo.setToolTip(
            "<qt>Flatten the radial fall-off of a coronagraph image for display: divide by "
            "the median brightness at each distance from the Sun, or show the departure "
            "from it in standard deviations. Values and statistics keep the image's unit.</qt>"
        )
        self.radial_combo.currentIndexChanged.connect(self.on_radial_filter_changed)
        radial_layout.addWidget(radial_label)
        radial_layout.addWidget(self.radial_combo, 1)
        # Shown for coronagraph images, or while a filter is on (the
        # Image menu offers it for any image)
        self.radial_row.hide()
        layout.addWidget(self.radial_row)

        # The background plane a prepared LASCO image carries (the F
        # corona and stray light) can be taken away; shown for such files
        self.background_row = QWidget()
        background_layout = QHBoxLayout(self.background_row)
        background_layout.setContentsMargins(0, 0, 0, 0)
        background_layout.setSpacing(10)
        background_label = QLabel("Background")
        background_label.setObjectName("Hint")
        self.background_checkbox = QCheckBox("Subtract the F corona and stray light")
        self.background_checkbox.setObjectName("Switch")
        # (its words are cut in the narrowest inspector, not the controls under it)
        self.background_checkbox.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.background_checkbox.setToolTip(
            "<qt>Draw the image less the background stored with it (NRL's monthly minimum: "
            "F corona, stray light and the quietest K corona), leaving the K corona. "
            "Values and statistics keep the total brightness.</qt>"
        )
        self.background_checkbox.toggled.connect(self.on_background_toggled)
        background_layout.addWidget(background_label)
        background_layout.addWidget(self.background_checkbox, 1)
        self.background_row.hide()
        layout.addWidget(self.background_row)
        # (greyed for a difference, with their tooltips: show_radial_row)
        self._image_filters = {
            widget: widget.toolTip() for widget in (self.radial_combo, self.background_checkbox)
        }

        # The presets, the one last applied outlined
        self._preset_group = QButtonGroup(self)
        self._preset_group.setExclusive(True)
        buttons = []
        for mode in RANGE_PRESETS:
            auto = AUTO_RANGES[mode]
            button = QPushButton(auto.name)
            button.setCheckable(True)
            button.setToolTip(f"{auto.tip} ({auto.shortcut})")
            button.clicked.connect(lambda _=False, m=mode: self.apply_auto_range(m))
            self._preset_group.addButton(button)
            buttons.append(button)
        self.auto_minmax_button, self.auto_percentile_button, self.auto_wide_percentile_button = buttons
        layout.addWidget(segmented(buttons, stretch=True))

        # What sets the range, greyed for a stretch that finds its own
        # (zscale): update_gamma_slider_state, with their tooltips
        self._range_controls = {
            widget: widget.toolTip()
            for widget in (*range_labels, self.vmin_entry, self.vmax_entry, self.levels.canvas, *buttons)
        }
        self._range_controls[self.levels] = ""

        # The display kept for the images that follow, and back to how
        # this one opened
        self.keep_range_switch = QCheckBox("Keep for next images")
        self.keep_range_switch.setObjectName("Switch")
        self.keep_range_switch.setToolTip(
            "<qt>Show the next images in this pane as this one is shown: the same range, "
            "stretch, gamma and colormap, instead of each image scaled to its own values. "
            "For stepping through a time series ([ and ]). An image in another unit or "
            "Stokes product is scaled afresh.</qt>"
        )
        self.reset_display_btn = link_button("Reset", self.reset_display)
        self.reset_display_btn.setToolTip(
            "Back to how this image opened: its range, stretch, gamma and colormap"
        )
        self.reset_display_btn.setAccessibleName("Reset the display")
        keep_row = QHBoxLayout()
        keep_row.setContentsMargins(0, 0, 0, 0)
        keep_row.setSpacing(8)
        keep_row.addWidget(self.keep_range_switch)
        keep_row.addStretch()
        keep_row.addWidget(self.reset_display_btn)
        layout.addLayout(keep_row)
        return block

    def _on_range_typed(self):
        """A range typed in is no preset's. A box that holds no number
        goes back to the value shown, and the status bar says why. (Qt also
        says a box was edited when the keyboard only passed through it.)"""
        if (self.vmin_entry.text(), self.vmax_entry.text()) == self._range_written:
            return
        shown = getattr(self, "_last_norm_params", None)
        for index, (name, entry) in enumerate((("Min", self.vmin_entry), ("Max", self.vmax_entry))):
            try:
                value = float(entry.text())
            except ValueError:
                value = math.nan
            if abs(value) <= LARGEST:  # (not so for NaN)
                continue
            if self.current_image_data is None or shown is None:
                return
            typed = entry.text().strip()
            self.show_range(shown[0], shown[1])
            self.show_status_message(
                f"{name} must be a number{f' (not “{typed}”)' if typed else ''}: the range is unchanged"
            )
            return
        turned = float(self.vmin_entry.text()) > float(self.vmax_entry.text())
        self.show_range_preset(None, by_hand=True)
        self.update_display()
        if turned and self.current_image_data is not None:
            self.show_status_message(
                f"Min was above Max: the range is {self.vmin_entry.text()} to {self.vmax_entry.text()}"
            )

    def _on_levels_grabbed(self):
        self._levels_preview = self.begin_range_preview()

    def _on_levels_dragged(self, vmin, vmax):
        """The range dragged on the histogram: the fields follow at once,
        the image's preview shortly after."""
        self.show_range(vmin, vmax)
        self.show_range_preset(None, by_hand=True)
        self._levels_range = (vmin, vmax)
        if not self._levels_timer.isActive():
            self._levels_timer.start()

    def _draw_levels_preview(self):
        if self._levels_range is None:
            return
        if getattr(self, "_levels_preview", False):
            self.preview_range(*self._levels_range)
        else:
            self.update_display()

    def _on_levels_set(self, vmin, vmax):
        """The marker let go: the full image takes the range now."""
        self._levels_timer.stop()
        self._levels_range = None
        self.end_range_preview()
        self.show_range(vmin, vmax)
        self.update_display()

    def show_range_preset(self, mode, by_hand=False):
        """The range shown came from the rule ``mode`` (a compute_range mode;
        None or numbers: it was given, ``by_hand`` by the user): its button is
        marked, and the range is worked out by it again when the image is read
        again."""
        self.range_rule, self.range_by_hand = mode if isinstance(mode, str) else None, by_hand
        self._preset_group.setExclusive(False)
        for preset_mode, button in zip(RANGE_PRESETS, self._preset_group.buttons()):
            button.setChecked(preset_mode == mode)
        self._preset_group.setExclusive(True)

    def _image_block(self):
        """The image: its size and RMS box, three of its statistics (the
        Statistics tab has them all), and how it is read."""
        block = QWidget()
        layout = QVBoxLayout(block)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        row, self.image_summary_meta = kicker_row("Image", "")
        layout.addWidget(row)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(2)
        self.image_summary_values = {}
        for column, name in enumerate(("Max", "Box RMS", "Pos. DR")):
            label = QLabel(name)
            label.setObjectName("Meta")
            label.setToolTip(IMAGE_STATISTICS_TIPS.get(name, ""))
            value = QLabel("—")
            value.setObjectName("Mono")
            grid.addWidget(label, 0, column)
            grid.addWidget(value, 1, column)
            self.image_summary_values[name] = value
        layout.addLayout(grid)
        layout.addLayout(self._reading_row())
        return block

    def show_image_summary(self, size="", found=None):
        """``size`` (what says how large the image is) and, of its
        statistics by name ``found``, those the summary has; nothing
        without an image."""
        self._image_size = size
        self.name_own_image()
        if not size:
            self.image_summary_meta.setToolTip("")
        for name, value in self.image_summary_values.items():
            value.setText(readable_number(found[name]) if found else "—")
        if not found:
            self.image_info_label.setText(STATS_TO_COME)
            self.image_stats_table.hide()

    def _reading_row(self):
        """How the image is read: at full or preview resolution, where its
        noise is measured, and again from disk."""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.downsample_toggle = QCheckBox("Fast load")
        self.downsample_toggle.setObjectName("Switch")
        self.downsample_toggle.setToolTip(
            "Read large images at a lower resolution, to look through them quickly.\n"
            "Values and statistics are then of the pixels read."
        )
        # Says "preview" while the image shown is a reduced one (show_image_stats)
        self.downsample_status = QLabel("")
        self.downsample_status.setObjectName("Hint")
        set_tone(self.downsample_status, "success")

        def update_fast_load_status(checked):
            # Contour data is reloaded at the new resolution
            self.invalidate_contours()
            if self.current_image_data is not None and self.imagename:
                begun = self._untouched()
                factor, restore = self._rescale_for_fast_load()
                if self.show_contours_checkbox.isChecked() and not self.prepare_contours():
                    self._contours_cancelled()
                shown = self.on_visualization_changed()
                if (getattr(self, "_downsample", 1) or 1) != factor:
                    restore()  # the plane is still the one read before
                if shown is None:
                    # Cancelled: the image read before is still the one shown
                    self.invalidate_contours()
                    self.downsample_toggle.blockSignals(True)
                    self.downsample_toggle.setChecked(not checked)
                    self.downsample_toggle.blockSignals(False)
                    return
                if begun:
                    self._note_view()
                self.show_status_message(self.contour_note() or self._pixels_read())

        self.downsample_toggle.stateChanged.connect(update_fast_load_status)
        row.addWidget(self.downsample_toggle)
        row.addWidget(self.downsample_status)
        row.addStretch()
        self.rms_settings_btn = link_button("RMS box…", self.show_rms_box_dialog)
        self.rms_settings_btn.setToolTip(
            "RMS box: where the noise (RMS) is measured, by default a band "
            "along the bottom of the image.\nThe RMS sets the threshold of the "
            "derived Stokes products, the image statistics (RMS, dynamic range) "
            "and contour levels in σ."
        )
        self.rms_settings_btn.setAccessibleName("RMS box settings")
        row.addWidget(self.rms_settings_btn)
        # Display changes apply as they are made; this reads the image
        # again, which is rarely needed
        self.plot_button = link_button("Reload", self.reload_image)
        self.plot_button.setToolTip(
            "Read the image again from disk. One on a server is fetched again if it has changed there"
        )
        row.addWidget(self.plot_button)
        return row
