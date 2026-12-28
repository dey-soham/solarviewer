"""
The inspector's page Display: the colours of the image and the range they are
spread over, what lies on the picture, and how the image is read.

Its controls are the state of the pane: what draws, compares, exports or keeps
a pane reads them, by their names here.
"""

import logging
import math

from PyQt5.QtCore import QPoint, Qt, QTimer
from PyQt5.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.form import readable_number
from ..processing.stokes import SUN_RADIUS_ARCMIN, uses_rms
from ..tools.image_stats import NUMBERS
from ..tools.sun_overlays import GRID_TIP, SCALE_BAR_TIP, SUN_GRID_TIP
from ..ui.controls import Section, Switch
from ..ui.errors import ITSELF_NEEDED, say_image_needed
from ..ui.folding_page import APART, FoldingPage
from ..ui.geometry import fit_width_to_text
from ..ui.histogram import LevelsHistogram
from ..ui.icons import set_icon
from ..ui.looks import GAMMA_MAX, GAMMA_MIN, RADIO_COLORMAPS
from ..ui.overlay_row import OverlayRow
from ..ui.product_names import product_words
from ..ui.searchable_combobox import ColormapSelector
from ..ui.stretch_combo import ZSCALE, StretchCombo, stretch_name
from ..ui.styles import CONTROL_HEIGHT, SPACE_L, SPACE_S, set_tone
from ..ui.widgets import inline_unit, link_button, segmented, take_comma
from .image_range import SAME_RANGE_TIP, SAME_RANGE_WORDS
from .loading import BEAM_TIP
from .panels import NO_IMAGE, STATS_TO_COME
from .presets import AUTO_RANGES, format_gamma
from .radial_filter import MODES

logger = logging.getLogger(__name__)

FIELDS_AT = 88  # pixels from the left edge of every row to its field
# The rules of the range with a button (modes of presets.AUTO_RANGES), and those
# behind its last one: ZScale too, which is a stretch that has a range of its own
RANGE_PRESETS = ("minmax", "p1_99", "p01_999")
MORE_RANGES = ("above_0", "p5_95", "median_rms")
# The stretches that have a gamma: Linear is Power with a gamma of 1
WITH_GAMMA = ("linear", "power")
GAMMA_STEPS = 20  # of the slider, to a gamma of 1
PREVIEW_MS = 40  # from one quick picture to the next while something is dragged
# The largest number a range can have: near that of single precision, which
# pixels are in, their colours overflow
LARGEST = 1e37


def _rows_of(widget, spacing):
    """An upright layout of ``widget`` without margins."""
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    return layout


def _row(name, *fields):
    """A row of the page: its ``name``, and from FIELDS_AT on its ``fields``, of
    which the first takes the room there is."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SPACE_S)
    label = QLabel(name)
    label.setObjectName("Label")
    label.setFixedWidth(FIELDS_AT - SPACE_S)
    layout.addWidget(label)
    for index, field in enumerate(fields):
        layout.addWidget(field, 0 if index else 1)
    row.setMinimumHeight(CONTROL_HEIGHT)
    return row


def _quiet_button(text, slot, tip, name=None):
    """The one action at the heading of a section."""
    button = QPushButton(text)
    button.setObjectName("GhostButton")
    button.setAutoDefault(False)
    button.setToolTip(tip)
    button.setAccessibleName(name or text.rstrip("…"))
    button.clicked.connect(slot)
    return button


class DisplayPageMixin:
    """Builds the page Display of a pane, and what its controls do.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
    """

    def _display_page(self):
        body = QWidget()
        layout = _rows_of(body, APART)
        layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        page = FoldingPage(body)
        # What is of the pane's own image: a composite in its place has its own
        # colours (composite_layers.show_layers)
        self.intensity_block = QWidget(body)
        own = _rows_of(self.intensity_block, APART)
        for section in (self._polarization_section, self._colours_section, self._range_section):
            own.addWidget(section(self.intensity_block))
        overlays, reading = self._overlays_section(body), self._reading_section(body)
        for block in (self.intensity_block, overlays, reading):
            layout.addWidget(block)
        layout.addStretch()
        page.fold(overlays, within=(own,))
        page.follow(reading)
        page.folded.connect(self._say_what_is_on)
        return page

    # ------------------------------------------------------- the polarization
    def _polarization_section(self, page):
        """How much of a ratio or of the polarization angle is shown: there only
        with one of those (_follow_threshold_use)."""
        self.polarization_block = section = Section("Polarization", parent=page)
        self.threshold_entry = QLineEdit("10")
        self.threshold_entry.setAccessibleName("Threshold")
        self.threshold_entry.editingFinished.connect(self._on_threshold_edited)
        inline_unit(self.threshold_entry, "σ")
        self.sun_limit_entry = QLineEdit(f"{SUN_RADIUS_ARCMIN:g}")
        self.sun_limit_entry.setAccessibleName("Within")
        self.sun_limit_entry.editingFinished.connect(self._on_sun_limit_edited)
        inline_unit(self.sun_limit_entry, "′")
        for entry in (self.threshold_entry, self.sun_limit_entry):
            fit_width_to_text(entry, "000.0σ")  # (one as wide as the other)
        take_comma(self.threshold_entry, self.sun_limit_entry)
        self._threshold_controls = {}  # with their tooltips
        for words, field, tip in (
            (
                "Blank where weaker than", self.threshold_entry,
                "In units of the noise (σ, the RMS in the noise box). A ratio is blank where its numerator is "
                "weaker than this, the angle where the polarized intensity is.\n"
                "Blank pixels count for nothing in statistics, the range and contours.",
            ),
            (
                "Blank further from the Sun than", self.sun_limit_entry,
                "In arcminutes from the Sun's centre. 0 shows the whole image: for emission far from the "
                "disk (a CME), or a Sun that is not where the ephemeris has it (no refraction correction).\n"
                "The centre is the Sun's position at the time of the image, or the middle of an image "
                "that the Sun is not in.",
            ),
        ):
            label = QLabel(words)
            label.setObjectName("Label")
            label.setWordWrap(True)  # (in the narrowest inspector)
            row = QHBoxLayout()
            row.setSpacing(SPACE_S)
            row.addWidget(label, 1)
            row.addWidget(field)
            section.body.addLayout(row)
            self._threshold_controls.update({label: tip, field: tip})
        self.stokes_picker.productShown.connect(self._follow_threshold_use)
        return section

    def _follow_threshold_use(self, stokes):
        """The threshold and the limit round the Sun are there for the products
        they act on: the ratios and the polarization angle."""
        loaded = self.current_image_data is not None
        used = loaded and uses_rms(stokes)
        self.polarization_block.setVisible(used)
        note = f"Not used for {product_words(stokes)}: it is shown as it is." if loaded else NO_IMAGE
        for widget, tip in self._threshold_controls.items():
            widget.setEnabled(used)
            widget.setToolTip(tip if used else f"{note}\n\n{tip}")

    # ------------------------------------------------------------ the colours
    def _colours_section(self, page):
        self.reset_display_btn = _quiet_button(
            "Reset", self.reset_display,
            "Back to the usual look of this kind of image: its colormap, stretch, gamma and range",
            "Reset the display",
        )
        section = Section("Colours", action=self.reset_display_btn, parent=page)

        # Colormap and stretch (as take_usual_look sets them)
        self.cmap_combo = ColormapSelector(preferred_items=RADIO_COLORMAPS)
        self.cmap_combo.setToolTip("Colormap: the colours from the lowest value to the highest")
        self.cmap_combo.colormapSelected.connect(self._on_colormap_chosen)
        self.cmap_combo.colormapSeen.connect(self.update_display)  # (also while one goes through the list)
        self.cmap_combo.looks = self.instrument_looks
        section.body.addWidget(_row("Colormap", self.cmap_combo))
        self.stretch_combo = StretchCombo(zscale=False)  # (it is among the rules of the range)
        self.stretch_combo.currentIndexChanged.connect(self.on_stretch_changed)
        self.stretch_combo.activated.connect(lambda _index: self._give_power_a_gamma())
        section.body.addWidget(_row("Stretch", self.stretch_combo))

        self.gamma_slider = QSlider(Qt.Horizontal)
        self.gamma_slider.setRange(round(GAMMA_MIN * GAMMA_STEPS), round(GAMMA_MAX * GAMMA_STEPS))
        self.gamma_slider.setValue(GAMMA_STEPS)
        self.gamma_slider.setProperty("usual", GAMMA_STEPS)  # (a double click goes back to it)
        self.gamma_slider.valueChanged.connect(self.update_gamma_value)
        self.gamma_slider.sliderReleased.connect(self._on_gamma_let_go)
        self.gamma_entry = QLineEdit("1.0")
        self.gamma_entry.setObjectName("Value")
        self.gamma_entry.setAlignment(Qt.AlignRight)
        fit_width_to_text(self.gamma_entry, "00.00")
        self.gamma_entry.editingFinished.connect(self.update_gamma_slider)
        take_comma(self.gamma_entry)
        for gamma in (self.gamma_slider, self.gamma_entry):
            gamma.setAccessibleName("Gamma")
        self._gamma_used = 0.5  # what Power begins with: the gamma it had last
        self._gamma_preview = None  # while the slider is dragged: whether there is a quick picture
        self._gamma_timer = QTimer(self)
        self._gamma_timer.setSingleShot(True)
        self._gamma_timer.setInterval(PREVIEW_MS)
        self._gamma_timer.timeout.connect(self._draw_gamma_preview)
        self.gamma_row = _row("Gamma", self.gamma_slider, self.gamma_entry)
        section.body.addWidget(self.gamma_row)

        # Coronagraph images drawn relative to the median at each distance from
        # the Sun, by a radial filter (core/radial_filter.py). There for those,
        # and while one is on (the Image menu offers it for any image)
        self.radial_switch = Switch("Even out the fall-off with distance")
        self.radial_switch.setToolTip(
            "The corona gets fainter with its distance from the Sun, by more than one range of colours can "
            "show: show how bright a place is among those as far from the Sun. "
            "Values and statistics keep the image's unit."
        )
        self.radial_switch.toggled.connect(self._on_fall_off_switched)
        self.radial_combo = QComboBox()
        self.radial_combo.addItems([name for name, _ in MODES.values()])
        self.radial_combo.view().setRowHidden(0, True)  # ("Off", which is the switch's)
        # (its longest entry asked for more than the inspector has)
        self.radial_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.radial_combo.setAccessibleName("Radial filter")
        self.radial_combo.setToolTip(
            "How the fall-off is evened out: divided by the median brightness at each distance from the Sun, "
            "in standard deviations from it, or from a background that varies round the Sun too"
        )
        self.radial_combo.currentIndexChanged.connect(self.on_radial_filter_changed)
        self._radial_used = list(MODES).index("nrgf")  # what the switch turns on: the one that was on last
        self.radial_row = QWidget()
        rows = _rows_of(self.radial_row, SPACE_S)
        rows.addWidget(self.radial_switch)
        self.filter_row = _row("Radial filter", self.radial_combo)
        rows.addWidget(self.filter_row)
        self.radial_row.hide()
        section.body.addWidget(self.radial_row)

        # The background plane a prepared LASCO image carries (the F corona and
        # stray light) can be taken away; there for such files
        self.background_checkbox = Switch("Subtract background")
        self.background_checkbox.setToolTip(
            "Draw the image less the background stored with it (NRL's monthly minimum: the F corona, "
            "stray light and the quietest K corona), which leaves the K corona. "
            "Values and statistics keep the total brightness."
        )
        self.background_checkbox.toggled.connect(self.on_background_toggled)
        self.background_row = self.background_checkbox
        self.background_row.hide()
        section.body.addWidget(self.background_row)
        # (greyed for a difference, with their tooltips: show_radial_row)
        self._image_filters = {
            widget: widget.toolTip() for widget in (self.radial_switch, self.radial_combo, self.background_checkbox)
        }
        return section

    def _on_fall_off_switched(self, on):
        self.radial_combo.setCurrentIndex(self._radial_used if on else 0)

    def show_radial_row(self):
        """Evening out the fall-off is offered for a coronagraph's image, and
        while it is on; taking the background away where the file has one."""
        if not hasattr(self, "_image_filters"):
            return  # (the page is still being built)
        on = self.radial_filter != "off"
        if on:
            self._radial_used = list(MODES).index(self.radial_filter)
        self.radial_switch.blockSignals(True)
        self.radial_switch.setChecked(on)
        self.radial_switch.blockSignals(False)
        self.filter_row.setVisible(on)
        self.radial_row.setVisible(self.current_image_data is not None and (on or self.is_coronagraph()))
        self.background_row.setVisible(self.has_background())
        for widget, tip in self._image_filters.items():
            widget.setEnabled(self.compared is None)
            widget.setToolTip(tip if self.compared is None else ITSELF_NEEDED)
        # For a stretch without a gamma its row is empty: what is under the
        # block stays where it is. Within the block it would be a hole
        keeps_its_place = self.gamma_row.sizePolicy()
        keeps_its_place.setRetainSizeWhenHidden(self.radial_row.isHidden() and self.background_row.isHidden())
        self.gamma_row.setSizePolicy(keeps_its_place)

    # ------------------------------------------------- the stretch, the gamma
    def put_gamma(self, gamma):
        """``gamma`` in its box and on its slider; nothing is drawn."""
        self.gamma_entry.setText(format_gamma(gamma))
        self.gamma_slider.blockSignals(True)
        self.gamma_slider.setValue(round(min(max(gamma, GAMMA_MIN), GAMMA_MAX) * GAMMA_STEPS))
        self.gamma_slider.blockSignals(False)

    def _put_stretch(self, stretch):
        self.stretch_combo.blockSignals(True)
        self.stretch_combo.setCurrentText(stretch)
        self.stretch_combo.blockSignals(False)

    def _follow_gamma(self, gamma):
        """The gamma is ``gamma`` now: with 1 the stretch is Linear, with any
        other Power."""
        if gamma != 1:
            self._gamma_used = gamma
        stretch = self.stretch_combo.currentText()
        if stretch in WITH_GAMMA and stretch != ("linear" if gamma == 1 else "power"):
            self._put_stretch("linear" if gamma == 1 else "power")
            self.update_gamma_slider_state()

    def update_gamma_value(self):
        """The slider was moved: the picture follows a drag as a quick one, and
        steps (of the keyboard, or a click beside the knob) a moment after the
        last."""
        gamma = self.gamma_slider.value() / GAMMA_STEPS
        self.gamma_entry.setText(format_gamma(gamma))
        self._follow_gamma(gamma)
        if not self.gamma_slider.isSliderDown():
            self._gamma_debounce_timer.start(30)
            return
        if self._gamma_preview is None:
            self._gamma_preview = self.begin_range_preview()
        if not self._gamma_timer.isActive():
            self._gamma_timer.start()

    def _draw_gamma_preview(self):
        if self._gamma_preview:
            self.preview_range(*self._last_norm_params[:2])

    def _on_gamma_let_go(self):
        self._gamma_timer.stop()
        self._gamma_preview = None
        self.end_range_preview()
        self._apply_gamma_change()

    def _apply_gamma_change(self):
        """Draw with the gamma in the box."""
        if self.current_image_data is not None and self.stretch_combo.currentText() in WITH_GAMMA:
            self.plot_from_controls()

    def update_gamma_slider(self):
        """A gamma was typed: what is no number, or more or less than the
        slider can show (a power of 0 or less draws nothing), is put right,
        and the status bar says so."""
        typed = self.gamma_entry.text().strip()
        try:
            gamma = float(typed)
        except ValueError:
            gamma = math.nan
        drawn = getattr(self, "_last_norm_params", None)
        used = drawn[3] if drawn is not None else self.gamma_slider.value() / GAMMA_STEPS
        allowed = used if math.isnan(gamma) else min(max(gamma, GAMMA_MIN), GAMMA_MAX)
        if allowed != gamma:
            self.gamma_entry.setText(f"{allowed:g}")
            self.show_status_message(
                f"Gamma is a number from {GAMMA_MIN:g} to {GAMMA_MAX:g}"
                f"{f' (not “{typed}”)' if typed else ''}: it is {allowed:g}"
            )
        elif allowed != used:
            self.show_status_message(f"Gamma: {allowed:g}")
        self.gamma_slider.blockSignals(True)
        self.gamma_slider.setValue(round(allowed * GAMMA_STEPS))
        self.gamma_slider.blockSignals(False)
        self._follow_gamma(allowed)
        self._apply_gamma_change()

    def _give_power_a_gamma(self):
        """The user chose Power: with a gamma of 1 it would do nothing, so it
        takes the one it had last."""
        if self.stretch_combo.currentText() == "power" and self._current_gamma() == 1:
            self.put_gamma(self._gamma_used)

    def choose_stretch(self, stretch):
        """The user chose ``stretch`` elsewhere than in its box."""
        self.stretch_combo.setCurrentText(stretch)
        self._give_power_a_gamma()

    def on_stretch_changed(self, _index):
        stretch = self.stretch_combo.currentText()
        if stretch == "linear" and self._current_gamma() != 1:
            self._gamma_used = self._current_gamma()
            self.put_gamma(1.0)
        self.update_gamma_slider_state()
        # The plot reads the range, stretch and gamma from the controls
        if self.current_image_data is not None:
            self.schedule_plot()
        if self.window():
            self.show_status_message(f"Stretch: {stretch_name(stretch)}")

    def update_gamma_slider_state(self):
        """What does nothing is not there, or grey: Linear and Power alone have
        a gamma, ZScale finds its own range in the image, whatever Min and Max
        say, and without an image there is nothing to set."""
        stretch = self.stretch_combo.currentText()
        loaded = self.current_image_data is not None
        has_gamma = stretch in WITH_GAMMA
        self.gamma_row.setVisible(has_gamma or not loaded)
        for widget in (self.gamma_slider, self.gamma_entry):
            widget.setEnabled(loaded and has_gamma)
            widget.setToolTip(
                NO_IMAGE if not loaded
                else "Gamma: the power that the values are raised to. Below 1 brings out what is faint, "
                "above 1 subdues it. A double-click sets it back to 1, which is Linear"
                if has_gamma else "Only Linear and Power have a gamma"
            )
        uses_range = loaded and stretch != ZSCALE
        note = f"Not used by {stretch_name(ZSCALE)}: it finds its own range in the image." if loaded else NO_IMAGE
        for widget, tip in self._range_controls.items():
            widget.setEnabled(uses_range)
            widget.setToolTip(tip if uses_range else f"{note}\n\n{tip}")
        for button, tip in self._range_buttons.items():
            button.setEnabled(loaded)
            button.setToolTip(tip if loaded else f"{NO_IMAGE}\n\n{tip}")
        self._light_the_rule()

    # -------------------------------------------------------------- the range
    def _range_section(self, page):
        section = Section("Range", aside="", parent=page)
        self.range_unit_label = section.aside
        # What the range is by, where no button says it
        self.range_state_label = QLabel("")
        self.range_state_label.setObjectName("Caption")
        section.head.insertWidget(1, self.range_state_label)

        # The histogram, the range draggable on it
        self.levels = LevelsHistogram()
        self.levels.dragStarted.connect(self._on_levels_grabbed)
        self.levels.rangeEdited.connect(self._on_levels_dragged)
        self.levels.rangeChanged.connect(self._on_levels_set)
        self.levels.fitRequested.connect(lambda: self.choose_range("minmax"))
        # The image follows a drag as a quick preview (rendering's
        # begin_range_preview), drawn at most every so often, not on
        # every mouse event
        self._levels_timer = QTimer(self)
        self._levels_timer.setSingleShot(True)
        self._levels_timer.setInterval(PREVIEW_MS)
        self._levels_timer.timeout.connect(self._draw_levels_preview)
        self._levels_range = None
        section.body.addWidget(self.levels)

        self.vmin_entry = QLineEdit("0.0")
        self.vmin_entry.setAccessibleName("Min")
        self.vmin_entry.setToolTip("The value drawn in the lowest colour, and all below it")
        self.vmax_entry = QLineEdit("1.0")
        self.vmax_entry.setAccessibleName("Max")
        self.vmax_entry.setToolTip("The value drawn in the highest colour, and all above it")
        to_label = QLabel("to")
        to_label.setObjectName("Label")
        fields = QHBoxLayout()
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(SPACE_S)
        fields.addWidget(self.vmin_entry, 1)
        fields.addWidget(to_label)
        fields.addWidget(self.vmax_entry, 1)
        section.body.addLayout(fields)
        for entry in (self.vmin_entry, self.vmax_entry):
            entry.editingFinished.connect(self._on_range_typed)
        take_comma(self.vmin_entry, self.vmax_entry)

        # The rules, the one last applied lit
        self._preset_group = QButtonGroup(self)
        self._preset_group.setExclusive(True)
        buttons = []
        for mode in RANGE_PRESETS:
            auto = AUTO_RANGES[mode]
            button = QPushButton(auto.name)
            button.setCheckable(True)
            button.setToolTip(f"{auto.tip} ({auto.shortcut})")
            button.clicked.connect(lambda _=False, m=mode: self.choose_range(m))
            self._preset_group.addButton(button)
            buttons.append(button)
        self.auto_minmax_button, self.auto_percentile_button, self.auto_wide_percentile_button = buttons
        self.more_ranges_button = QPushButton()
        self.more_ranges_button.setCheckable(True)
        set_icon(self.more_ranges_button, "ellipsis")
        self.more_ranges_button.setAccessibleName("More rules for the range")
        self.more_ranges_button.setToolTip("Other rules: 5–95%, the median and the noise, ZScale")
        self.more_ranges_button.clicked.connect(self._offer_more_ranges)
        self._more_ranges_menu = None
        rules = segmented([*buttons, self.more_ranges_button], stretch=True)
        for index, button in enumerate(buttons):  # (each as wide as its words need, and a share of the rest)
            rules.layout().setStretch(index, button.sizeHint().width())
        rules.layout().setStretch(len(buttons), self.more_ranges_button.sizeHint().width())
        section.body.addWidget(rules)

        # What ZScale has no use for, and what gives a range in its place, with
        # their tooltips (update_gamma_slider_state)
        self._range_controls = {
            widget: widget.toolTip() for widget in (self.vmin_entry, to_label, self.vmax_entry, self.levels)
        }
        self._range_buttons = {button: button.toolTip() for button in (*buttons, self.more_ranges_button)}

        # (what it does: image_range.py)
        self.keep_range_switch = Switch(SAME_RANGE_WORDS)
        self.keep_range_switch.setToolTip(SAME_RANGE_TIP)
        self.keep_range_switch.toggled.connect(lambda _kept: self._light_the_rule())
        section.body.addWidget(self.keep_range_switch)
        section.body.addWidget(self.log_offer())
        return section

    def _on_range_typed(self):
        """A range typed in is no rule's. A box that holds no number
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
        self.page.player.hold()  # (it is the range of the image on screen; a movie goes on once that is let go)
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
        """The handle let go: the full image takes the range now."""
        self._levels_timer.stop()
        self._levels_range = None
        self.end_range_preview()
        self.show_range(vmin, vmax)
        self.update_display()

    def choose_range(self, rule):
        """The user chose the ``rule`` for the range, one of AUTO_RANGES or
        ZScale: that is given up for any of the others."""
        if self.current_image_data is None:
            return
        if rule == ZSCALE:
            self.stretch_combo.setCurrentText(ZSCALE)
            return
        if self.stretch_combo.currentText() == ZSCALE:
            self._put_stretch("linear")
            self.put_gamma(1.0)
            self.update_gamma_slider_state()
        self.apply_auto_range(rule)

    def _offer_more_ranges(self):
        """The rules that have no button of their own."""
        self._light_the_rule()  # (the press on the button lit it)
        if self._more_ranges_menu is None:
            menu = self._more_ranges_menu = QMenu(self.more_ranges_button)
            menu.setToolTipsVisible(True)
            for rule in (*MORE_RANGES, ZSCALE):
                name, tip = (
                    (stretch_name(ZSCALE), "A range found in the background of the image, with a linear stretch")
                    if rule == ZSCALE else (AUTO_RANGES[rule].name, AUTO_RANGES[rule].tip)
                )
                action = menu.addAction(name)
                action.setCheckable(True)
                action.setToolTip(tip)
                action.setData(rule)
                action.triggered.connect(lambda _=False, rule=rule: self.choose_range(rule))
        for action in self._more_ranges_menu.actions():
            action.setChecked(action.data() == self._rule_in_use())
        button = self.more_ranges_button
        self._more_ranges_menu.popup(button.mapToGlobal(QPoint(0, button.height() + 2)))

    def _rule_in_use(self):
        """The rule the colours are spread by: of the range, or ZScale; None for
        numbers."""
        return ZSCALE if self.stretch_combo.currentText() == ZSCALE else self.range_rule

    def _light_the_rule(self):
        """The button of the rule in use is lit, and beside the heading stands
        what no button says: that the range is for all images, before others."""
        rule = self._rule_in_use()
        self._preset_group.setExclusive(False)
        for mode, button in zip(RANGE_PRESETS, self._preset_group.buttons()):
            button.setChecked(mode == rule)
        self._preset_group.setExclusive(True)
        self.more_ranges_button.setChecked(rule is not None and rule not in RANGE_PRESETS)
        # (an image alone has none to share its range with; until its folder is listed that is not known)
        alone = len(self.timeline.steps) == 1 and (self.page is None or len(self.page.panes) == 1)
        self.keep_range_switch.setVisible(not alone)
        said, tip = self.one_range.words() if self.current_image_data is not None else ("", "")
        if said or self.current_image_data is None:
            pass
        elif rule == ZSCALE:
            said = stretch_name(ZSCALE)
        elif rule in AUTO_RANGES and rule not in RANGE_PRESETS:
            said = AUTO_RANGES[rule].name
        elif self.range_by_hand:
            said = "By hand"
        elif self.range_fixed:
            said = "Fixed"
        self.range_state_label.setText(said)
        self.range_state_label.setToolTip(tip)

    def show_range_preset(self, mode, by_hand=False):
        """The range shown came from the rule ``mode`` (a compute_range mode;
        numbers: those that a magnetogram, say, always has; None: it was given,
        ``by_hand`` by the user): its button is lit, and the range is worked out
        by it again when the image is read again."""
        self.range_rule, self.range_by_hand = mode if isinstance(mode, str) else None, by_hand
        self.range_fixed = isinstance(mode, tuple)
        self._light_the_rule()

    # ---------------------------------------------------------- on the picture
    def _overlays_section(self, page):
        """What lies on the picture, a row each. The switches are read by what
        draws them; a row's button opens its settings."""
        self.plot_style_btn = _quiet_button(
            "Title and labels…", self.show_plot_customization_dialog,
            "The title, the names of the axes and of the colorbar, the size of the text, and the ground of the picture",
        )
        self.overlays_block = section = Section(
            "On the picture", action=self.plot_style_btn, fold="on_the_picture", parent=page
        )
        self._overlay_rows = []
        one_list = QWidget()  # (one row right under the other)
        rows = _rows_of(one_list, 0)
        section.body.addWidget(one_list)

        def row(name, icon, tip, called, settings, changed=self.on_checkbox_changed):
            its = OverlayRow(name, icon, tip, called, settings)
            its.switch.stateChanged.connect(changed)
            its.switch.toggled.connect(self._say_what_is_on)
            rows.addWidget(its)
            self._overlay_rows.append(its)
            return its.switch, its.button

        self.show_beam_checkbox, self.beam_settings_button = row(
            "Beam", "beam", BEAM_TIP, "Beam settings", self.show_beam_settings
        )
        self.show_beam_checkbox.blockSignals(True)  # (there from the start)
        self.show_beam_checkbox.setChecked(True)
        self.show_beam_checkbox.blockSignals(False)
        self.show_solar_disk_checkbox, self.solar_disk_center_button = row(
            "Solar disk", "solar-disk", "The Sun's outline, where the image's coordinates have it",
            "Solar disk settings", self.set_solar_disk_center,
        )
        self.show_sun_grid_checkbox, self.sun_grid_settings_button = row(
            "Solar grid", "solar-grid", SUN_GRID_TIP, "Solar grid settings", self.show_sun_grid_settings
        )
        self.show_grid_checkbox, self.grid_settings_button = row(
            "Coordinate grid", "coordinate-grid", GRID_TIP,
            "Coordinate grid settings", self.show_grid_settings,
        )
        self.show_contours_checkbox, self.contour_settings_button = row(
            "Contours", "contours", "Lines of equal brightness, of this image or of another",
            "Contour settings", self.show_contour_card, self.on_contours_switched,
        )
        self.show_scale_bar_checkbox, self.scale_bar_settings_button = row(
            "Scale bar", "scale-bar", SCALE_BAR_TIP, "Scale bar settings", self.show_scale_bar_settings
        )
        return section

    def _say_what_is_on(self, *_):
        """Folded, the block says at its heading what lies on the picture."""
        folded = not self.overlays_block.is_open()
        rows = [row for row in self._overlay_rows if not row.isHidden()]
        on = [row.label.text() for row in rows if row.switch.isChecked()] if folded else []
        self.plot_style_btn.setVisible(not folded)
        self.overlays_block.set_aside(", ".join(on) if len(on) < 3 else f"{len(on)} of {len(rows)}")
        self.overlays_block.aside.setToolTip(", ".join(on) if len(on) > 2 else "")

    def _open_card(self, key):
        """The settings of the overlay ``key`` ("beam"), in a card beside its
        row. The menus and the search field ask for it too."""
        from ..dialogs.overlay_cards import show_overlay_card

        if self.current_image_data is None:
            say_image_needed(self)
            return
        switch = getattr(self, f"show_{key}_checkbox")
        row = next(row for row in self._overlay_rows if row.switch is switch)
        self.page.show_page("Display")
        if row.isHidden():
            self.show_status_message(switch.toolTip())  # (why this image has none)
            return
        self.display_page.bring(row)
        show_overlay_card(self, key, row)

    def show_beam_settings(self):
        self._open_card("beam")

    def set_solar_disk_center(self):
        self._open_card("solar_disk")

    def show_sun_grid_settings(self):
        self._open_card("sun_grid")

    def show_grid_settings(self):
        self._open_card("grid")

    def show_scale_bar_settings(self):
        self._open_card("scale_bar")

    def show_contour_card(self):
        self._open_card("contours")

    def restyle_overlay(self, key):
        """Draw the overlay ``key`` ("beam") in the look it has now. All the
        rest of the picture stays as it was drawn, so that it follows a slider."""
        ax = self._nav_axes()
        if ax is None or self._plot_pending():
            return  # (it will be drawn so)
        if key == "beam" and self.shown_composite() is None:
            self._update_beam_position(ax)
        elif key == "grid" and hasattr(ax, "coords"):
            ax.coords.grid(True, **self.grid_lines())
        elif key == "solar_disk":
            self._draw_solar_disk(ax)
            self._draw_sun_overlays(ax)  # (the solar grid lies on the disk)
        elif key in ("sun_grid", "scale_bar"):
            self._draw_sun_overlays(ax)
        elif key == "contours":
            self.draw_contours_anew(ax)
        if self.shown_composite() is not None or key == "solar_disk" and self.radial_filter != "off":
            self.schedule_plot()  # (a composite has beams of its own; the filter's rings are round the disk)
            return
        # (what is drawn is of this look: the next change of the colours need not draw it all)
        now = self._get_render_state()
        for state in {"sun_grid": ("sun_overlay_settings",), "scale_bar": ("sun_overlay_settings",),
                      "contours": ("contour_settings", "contour_data_id")}.get(key, (f"{key}_settings",)):
            self._last_rendered_state[state] = now[state]
        self.canvas.draw_idle()

    # -------------------------------------------------------- how it is read
    def _reading_section(self, page):
        """How the image is read: at which resolution, and again; with it, its
        size and three of its statistics (the page of those has them all)."""
        section = Section("Reading", aside="", fold="reading", parent=page)
        section.heading.setToolTip("How large images are read, and reading this one again")
        # Says "preview" while the image shown is a reduced one (show_image_stats)
        self.downsample_status = section.aside
        set_tone(self.downsample_status, "success")
        self.downsample_toggle = Switch("Read large images at a lower resolution")
        self.downsample_toggle.setToolTip(
            "To look through them quickly. Values and statistics are then of the pixels read."
        )
        self.downsample_toggle.stateChanged.connect(self._on_fast_load_switched)
        section.body.addWidget(self.downsample_toggle)

        self.image_summary_meta = QLabel("")
        self.image_summary_meta.setObjectName("Caption")
        section.body.addWidget(self.image_summary_meta)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(SPACE_S)
        grid.setVerticalSpacing(2)
        self.image_summary_values = {}
        for column, name in enumerate(("Max", "Box RMS", "Pos. DR")):
            called, about = NUMBERS[name]
            label = QLabel(called)
            label.setObjectName("Caption")
            label.setToolTip(about)
            value = QLabel("—")
            value.setObjectName("Mono")
            grid.addWidget(label, 0, column)
            grid.addWidget(value, 1, column)
            self.image_summary_values[name] = value
        section.body.addLayout(grid)

        actions = QHBoxLayout()
        actions.setSpacing(SPACE_S)
        # Changes on this page apply as they are made; this reads the image
        # again, which is rarely needed
        self.plot_button = link_button("Read again", self.reload_image, flush=True)
        self.plot_button.setToolTip(
            "Read the image again from disk. One on a server is fetched again if it has changed there"
        )
        actions.addWidget(self.plot_button)
        self.rms_settings_btn = link_button("Where the noise is measured…", self.show_rms_box_dialog)
        self.rms_settings_btn.setToolTip(
            "Move the box that the noise is measured in, by default a band at the foot of the image.\n"
            "The noise sets the threshold of ratios and angles, the dynamic range and contours in σ."
        )
        self.rms_settings_btn.setAccessibleName("Where the noise is measured")
        actions.addWidget(self.rms_settings_btn)
        actions.addStretch()
        section.body.addLayout(actions)
        return section

    def _on_fast_load_switched(self, checked):
        # Contour data is reloaded at the new resolution
        self.invalidate_contours()
        if self.current_image_data is None or not self.imagename:
            return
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
