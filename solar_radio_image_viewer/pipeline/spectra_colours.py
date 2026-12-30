"""
The colours of a dynamic spectrum and the range of values they are spread over:
two blocks of the panel at the right, and what their controls do.
"""

import threading
from contextlib import suppress

import numpy as np
from PyQt5.QtCore import QSignalBlocker, Qt, QTimer
from PyQt5.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSlider, QWidget

from ..processing.colormaps import ensure_solar_colormaps
from ..ui.controls import RestOfChoice, Section
from ..ui.geometry import fit_width_to_text
from ..ui.histogram import LevelsHistogram
from ..ui.searchable_combobox import ColormapSelector
from ..ui.stretch_combo import StretchCombo
from ..ui.styles import SPACE_S
from ..ui.widgets import quiet_button, segmented, take_comma
from ..ui.work_window import Rows
from .spectra_common import AUTO, NAMES, limit_texts

# The first ones offered (all others there are: under them, with a field to search in)
COLORMAPS = (
    "inferno", "viridis", "plasma", "magma", "cividis", "turbo", "jet",
    "gray", "gray_r", "bone", "afmhot", "cubehelix", "Greens", "gist_heat",
)
MODES = {"linear": "Linear", "sqrt": "Sqrt", "log": "Log", "power": "Gamma"}  # of the canvas, for each stretch
USUAL_GAMMA = 0.5  # what Power begins with: with 1 it would do nothing

FULL, MANUAL = "0-100%", "Manual"
# The rules of the range with a word of their own: (rule, the word, what it does)
RULES = (
    (AUTO, "Automatic", "So that bursts show: 0.5–99.5% of the values, without the channels that have interference"),
    ("0.5-99.5%", "0.5–99.5%", "From the value that 0.5% are below to the one that 0.5% are above, of all channels"),
    (FULL, "Full", "From the lowest value to the highest"),
)
# and those behind the last one, "More"
OTHER_RULES = (
    ("0.1-99.9%", "0.1–99.9%", "of all channels"),
    ("1-99%", "1–99%", "of all channels"),
    ("5-95%", "5–95%", "of all channels"),
    (MANUAL, "By hand", "two values of your own"),
)


class _Stretches(StretchCombo):
    """The ones that a spectrum has."""

    def __init__(self):
        super().__init__()
        for number in reversed(range(self.count())):
            if self.itemData(number) not in MODES:
                self.removeItem(number)


class SpectraColoursMixin:
    """The blocks Colours and Range of :class:`MainWindow`.

    Host attributes/methods used:

    ``_bandpass_method``, ``_draw_strip``, ``_image_index``,
    ``_is_bandpass_enabled``, ``_original_data``, ``_scale_chosen``,
    ``_scale_open``, ``canvas``
    """

    # ------------------------------------------------------------ the blocks
    def _colours_section(self):
        reset = quiet_button("Reset", self.resetColours)
        reset.setAccessibleName("Reset the colours")
        reset.setToolTip("Back to how this file opened: its colormap, stretch and range")
        section = Section("Colours", action=reset)
        rows = Rows()
        rows.setColumnMinimumWidth(0, NAMES)
        section.body.addLayout(rows)

        self.cmapCombo = ColormapSelector(preferred_items=COLORMAPS)
        self.cmapCombo.setToolTip("Colormap: the colours from the lowest value to the highest")
        self.cmapCombo.colormapSeen.connect(self.onCmapChanged)  # (also while one goes through the list)
        rows.add("Colormap", self.cmapCombo)
        # (those of the missions take a second to fetch: while somebody looks at the
        # spectrum, so that the list comes at once)
        self._maps_timer = QTimer(self)
        self._maps_timer.setSingleShot(True)
        self._maps_timer.setInterval(2500)
        self._maps_timer.timeout.connect(self._get_maps)

        self.stretchCombo = _Stretches()
        self.stretchCombo.currentIndexChanged.connect(lambda _: self._on_stretch(self.stretchCombo.currentText()))
        self.stretchCombo.activated.connect(lambda _: self._give_power_a_gamma())
        rows.add("Stretch", self.stretchCombo)

        self.gammaSlider = QSlider(Qt.Horizontal)
        self.gammaSlider.setRange(1, 300)
        self.gammaSlider.setValue(100)
        self.gammaSlider.setAccessibleName("Gamma")
        self.gammaSlider.setToolTip("The power that the values are raised to: below 1 brings out what is faint, above 1 subdues it")
        self.gammaSlider.valueChanged.connect(self.onGammaChanged)
        self.gammaSlider.sliderReleased.connect(self._apply_gamma_change)
        self.gammaValue = QLineEdit("1.00")
        self.gammaValue.setObjectName("Value")
        self.gammaValue.setAlignment(Qt.AlignRight)
        self.gammaValue.setAccessibleName("Gamma")
        self.gammaValue.editingFinished.connect(self._on_gamma_typed)
        fit_width_to_text(self.gammaValue, "0.00")
        take_comma(self.gammaValue)
        self._pending_gamma, self._gamma_used = 1.0, USUAL_GAMMA
        self._gamma_timer = QTimer(self)
        self._gamma_timer.setSingleShot(True)
        self._gamma_timer.timeout.connect(self._apply_gamma_change)
        gamma = QWidget()
        beside = QHBoxLayout(gamma)
        beside.setContentsMargins(0, 0, 0, 0)
        beside.setSpacing(SPACE_S)
        beside.addWidget(self.gammaSlider, 1)
        beside.addWidget(self.gammaValue)
        self._gammaLabel, self._colourRows = rows.add("Gamma", gamma), rows
        rows.show_row(self._gammaLabel, False)
        return section

    def _range_section(self):
        self.rangeSection = section = Section("Range", aside="")  # (at its right: what the values are in)

        # The histogram of the values with the range on it; the spectrum follows
        # a handle every so often, and wholly as it is let go
        self.levels = LevelsHistogram()
        self.levels.setToolTip("Drag a handle to set the range of the colours.\nDouble-click for the automatic range.")
        self.levels.rangeEdited.connect(self._on_levels_dragged)
        self.levels.rangeChanged.connect(self._on_levels_set)
        self.levels.fitRequested.connect(lambda: self.choose_range(AUTO))
        self._levels_range = None
        self._levels_timer = QTimer(self)
        self._levels_timer.setSingleShot(True)
        self._levels_timer.setInterval(60)
        self._levels_timer.timeout.connect(self._apply_levels)
        section.body.addWidget(self.levels)

        self.vminEntry, self.vmaxEntry = QLineEdit(), QLineEdit()
        for entry, end, side, colour in ((self.vminEntry, "lowest", "below", "first"), (self.vmaxEntry, "highest", "above", "last")):
            entry.setAccessibleName(f"{end.capitalize()} value")
            entry.setToolTip(f"The {end} value: it and all {side} it have the {colour} colour. Enter applies it")
            entry.returnPressed.connect(lambda: self.canvas.graphics_widget.setFocus())  # (the keys are the plot's again)
            entry.editingFinished.connect(self.onManualRangeChanged)
        take_comma(self.vminEntry, self.vmaxEntry)
        to = QLabel("to")
        to.setObjectName("Label")
        fields = QHBoxLayout()
        fields.setSpacing(SPACE_S)
        fields.addWidget(self.vminEntry, 1)
        fields.addWidget(to)
        fields.addWidget(self.vmaxEntry, 1)
        section.body.addLayout(fields)

        self._rangeButtons = {}
        group = QButtonGroup(self)
        for rule, word, what in RULES:
            button = QPushButton(word)
            button.setCheckable(True)
            button.setToolTip(what)
            button.clicked.connect(lambda _=False, rule=rule: self.choose_range(rule))
            group.addButton(button)
            self._rangeButtons[rule] = button
        self._range_group = group
        rules = segmented(self._rangeButtons.values(), stretch=True)
        for index, button in enumerate(self._rangeButtons.values()):  # (each as its words need, and a share of the rest)
            rules.layout().setStretch(index, button.sizeHint().width())
        self.otherRules = RestOfChoice("More")
        rules.take_rest(self.otherRules, self.otherRules.is_on)
        self.otherRules.offer([(word, what) for _rule, word, what in OTHER_RULES])
        self.otherRules.chosen.connect(lambda number: self.choose_range(OTHER_RULES[number][0]))
        section.body.addWidget(rules)

        self._histogram_of = None  # (the data, how much of it) it was made from
        self._range_rule = AUTO  # a key of PERCENTILES, or MANUAL
        self._ranges_set = {}  # by hand, for each kind of values
        self._by_hand = set()  # the kinds of values of which that is in use
        self._light_the_rule()
        return section

    # ------------------------------------------------------ colormap, stretch
    def _get_maps(self):
        threading.Thread(target=ensure_solar_colormaps, name="solar-colormaps", daemon=True).start()

    def onCmapChanged(self, name):
        self.canvas.set_cmap(name)
        self._show_colours()

    def resetColours(self):
        """The colours that the file opened in."""
        self.cmapCombo.setCurrentText(COLORMAPS[0])
        self._scale_chosen = False
        self._by_hand.clear()
        self._put_range(AUTO)
        self._put_stretch(self.canvas.suited_scale())
        self.canvas.draw_spectrum()
        self._show_colours()

    def chooseStretch(self, stretch):
        """One of MODES chosen from outside the panel."""
        self.stretchCombo.setCurrentText(stretch)
        self._give_power_a_gamma()

    def _on_stretch(self, stretch):
        self._scale_chosen = True
        self.canvas.set_scale_mode(MODES[stretch])
        self._colourRows.show_row(self._gammaLabel, stretch == "power")
        self._show_colours()

    def _give_power_a_gamma(self):
        """The user chose Power: with a gamma of 1 it would do nothing, so it
        takes the one that it had last."""
        if self.stretchCombo.currentText() == "power" and self._pending_gamma == 1:
            self.gammaSlider.setValue(round(100 * self._gamma_used))

    def _put_stretch(self, mode):
        """The stretch is ``mode`` now; nothing is drawn."""
        self.canvas._scale_mode = mode
        self.stretchCombo.blockSignals(True)
        self.stretchCombo.setCurrentText(next(key for key, one in MODES.items() if one == mode))
        self.stretchCombo.blockSignals(False)
        self._colourRows.show_row(self._gammaLabel, mode == "Gamma")

    def _suit_scale(self):
        """The file just opened is drawn in Log if Linear would leave it black."""
        self._scale_open = False
        self._put_stretch(self.canvas.suited_scale())

    def onGammaChanged(self, value):
        """The slider's value at once, the spectrum once it is let go (the keys
        and a click beside the knob: a moment after the last)."""
        self._pending_gamma = value / 100.0
        if value != 100:
            self._gamma_used = self._pending_gamma
        self.gammaValue.setText(f"{self._pending_gamma:.2f}")
        if not self.gammaSlider.isSliderDown():
            self._gamma_timer.start(30)

    def _on_gamma_typed(self):
        """What is no number, or one that the slider has not, goes to the nearest."""
        with suppress(ValueError, OverflowError):
            self.gammaSlider.setValue(round(100 * float(self.gammaValue.text())))
        self.gammaValue.setText(f"{self._pending_gamma:.2f}")

    def _apply_gamma_change(self):
        self.canvas.set_gamma(self._pending_gamma)
        self._show_colours()

    def _show_colours(self):
        """The histogram, of the values that the range is of, and the strip of the
        whole file, both in the colours of the plot."""
        canvas = self.canvas
        if canvas._data is None:
            return
        told = canvas.values_told()
        if self._histogram_of is None or self._histogram_of[0] is not canvas._data or self._histogram_of[1] != told.shape:
            self._histogram_of = canvas._data, told.shape
            self.levels.set_data(told, canvas._vmin, canvas._vmax)
        self.levels.set_colours(*canvas.colours())
        self._draw_strip()

    # ------------------------------------------------------------- the range
    def _values_kind(self):
        """What the values shown are: which image, and how its background is
        taken out. A range set for one kind means nothing for another."""
        return self._image_index, self._bandpass_method if self._is_bandpass_enabled else ""

    def _put_range(self, rule):
        """The range is by ``rule`` now; nothing is drawn."""
        self._range_rule = rule
        self.canvas._smart_scale = rule
        if rule == MANUAL:
            self.canvas._vmin_manual, self.canvas._vmax_manual = self._ranges_set[self._values_kind()]
        self._light_the_rule()

    def _light_the_rule(self):
        """The word of the rule in use is lit."""
        self._range_group.setExclusive(False)
        for rule, button in self._rangeButtons.items():
            button.setChecked(rule == self._range_rule)
        self._range_group.setExclusive(True)
        others = [rule for rule, _word, _what in OTHER_RULES]
        self.otherRules.choose(others.index(self._range_rule) if self._range_rule in others else -1)

    def choose_range(self, rule):
        """The user chose a rule for the range; or MANUAL: the two values set by
        hand before for such values, or from those in use."""
        kind = self._values_kind()
        if rule == MANUAL:
            self._ranges_set.setdefault(kind, (self.canvas._vmin, self.canvas._vmax))
            self._by_hand.add(kind)
        else:
            self._by_hand.clear()
        self._put_range(rule)
        self.canvas.draw_spectrum()
        self._show_colours()

    def _suit_range(self):
        """Before other values are drawn (the background now divided out, another
        image): a range set by hand for those before means nothing for these. They
        have the one set for them, or Auto; and that before comes back with its own."""
        by_hand = self._values_kind() in self._by_hand
        if by_hand or self._range_rule == MANUAL:
            self._put_range(MANUAL if by_hand else AUTO)

    def _forget_ranges(self):
        """Another file is coming: what was set by hand, or stands in a field, is of the
        values of the one before (a rule holds for this one too)."""
        if self.focusWidget() in (self.vminEntry, self.vmaxEntry):
            with QSignalBlocker(self.focusWidget()):  # (left, it would say that this was typed for the new one)
                self.canvas.graphics_widget.setFocus()
        self._ranges_set.clear()
        self._by_hand.clear()
        if self._range_rule == MANUAL:
            self._put_range(AUTO)

    def _set_range(self, vmin, vmax):
        """Draw between two values set by hand."""
        self._ranges_set[self._values_kind()] = (vmin, vmax)
        self._by_hand.add(self._values_kind())
        self._put_range(MANUAL)
        self.canvas.draw_spectrum()
        self._show_colours()

    def _show_limits(self):
        """What the canvas has just drawn: its limits in the fields, on the
        histogram, and what the values are in."""
        limits = self.canvas._vmin, self.canvas._vmax
        self._write_limits(*limits, but_not_where_one_types=True)
        self.levels.set_range(*limits)

    def _write_limits(self, vmin, vmax, but_not_where_one_types=False):
        for entry, text in zip((self.vminEntry, self.vmaxEntry), limit_texts(vmin, vmax)):
            if not (but_not_where_one_types and entry.hasFocus()):
                entry.setText(text)

    def _on_levels_dragged(self, vmin, vmax):
        """A handle is dragged: the fields follow at once, the spectrum shortly after."""
        self._levels_range = (vmin, vmax)
        self._write_limits(vmin, vmax)
        if not self._levels_timer.isActive():
            self._levels_timer.start()

    def _on_levels_set(self, vmin, vmax):
        """It is let go: the spectrum takes the range now."""
        self._levels_timer.stop()
        self._levels_range = (vmin, vmax)
        self._apply_levels()
        self._levels_range = None

    def _apply_levels(self):
        if self._levels_range is None or self._original_data is None:
            return
        vmin, vmax = self._levels_range
        if vmax > vmin:
            self._set_range(vmin, vmax)

    def onManualRangeChanged(self):
        """The two ends were typed; what is no range goes back to the one in use."""
        if self._original_data is None:
            return
        in_use = self.canvas._vmin, self.canvas._vmax
        shown = limit_texts(*in_use)
        typed = [self.vminEntry.text().strip(), self.vmaxEntry.text().strip()]
        if typed == shown:
            return
        try:
            # (one that was left is what it stands for, not the few digits of it that are shown)
            vmin, vmax = (limit if text == as_shown else float(text) for text, as_shown, limit in zip(typed, shown, in_use))
        except ValueError:
            vmin = vmax = np.nan
        if vmin < vmax and np.isfinite([vmin, vmax]).all():
            self._set_range(vmin, vmax)
            return
        self._write_limits(*in_use)
        self.statusBar().showMessage("A range is two numbers, the lower one first", 5000)
