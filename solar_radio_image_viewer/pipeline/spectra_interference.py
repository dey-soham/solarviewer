"""
The card with the settings of the search for interference in the dynamic spectrum
viewer: all that the slider from gentle to strong does not say.
"""

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import QComboBox, QLabel, QSpinBox

from ..ui.card import Card
from ..ui.controls import Switch
from ..ui.styles import SPACE_S
from .spectra_common import set_usable

# What is done besides the sensitivity, as it is at first: rfi_flagging.RfiSettings'
# fields, how what is found shows ("tint": over the data, else taken out) and what
# comes in its place: "blank", or a value of the good pixels around it (their
# "median", or a "gaussian"-weighted mean) within ``reach`` pixels (farther ones stay
# blank). ``edges``: None as suits the file's channels and its bursts, else as the user chose.
RFI_DEFAULTS = {
    "convrfi": True, "edges": None, "sumthreshold": False, "noise": True,
    "fill_gaps": 0.2, "channel_limit": 0.5, "time_limit": 1.0,
    "tint": False, "share": False,
    "fill": "blank", "reach": 4,
}


class InterferenceCard(Card):
    """They act at once: ``changed`` has those that are another now."""

    changed = pyqtSignal(dict)

    def __init__(self, parent, options, noise_name, edges_stay=""):
        """``options`` as RFI_DEFAULTS; ``noise_name``: that of the file's image of
        its noise, None without one; ``edges_stay``: why sharp edges are left in
        what is shown by themselves, "" if they are looked for."""
        super().__init__("Interference settings", parent, reset=self._as_at_first, width=332)
        self._options, self._edges_stay = dict(options), edges_stay

        self._begin("What counts as interference")
        self.convrfi = self._switch(
            "convrfi", "Spikes and narrow lines",
            "Brighter than their neighbours: one sample at many channels, or one channel for many samples (ConvRFI)",
        )
        self.edges = self._switch(
            "edges", "Sharp edges", "Steps in brightness from one sample or channel to the next few (ConvRFI)"
        )
        self.edges_note = self.add_note(edges_stay)
        self.sumthreshold = self._switch(
            "sumthreshold", "Faint lines that last",
            "Weak interference in few channels, over a long time (SumThreshold, the method of AOFlagger). "
            "It also takes the fine structure of bursts",
        )
        self.noise = self._switch(
            "noise", "Noise that does not fit the power",
            "Each pixel's standard deviation over its mean, against that of the channels near it "
            f"(the file's image {noise_name})",
        )
        self.noise.setVisible(bool(noise_name))  # (it reads the image of the noise, which few files have)

        self._begin("What goes with it")
        self.fill_gaps = self._percent(
            "Gaps of up to", "fill_gaps", 0, 50, 5,
            "What lies between two finds goes too, as long as no more than this share of the stretch is free of "
            "them (the scale-invariant rank operator)",
        )
        self.channel_limit = self._percent(
            "Channels with more than", "channel_limit", 10, 100, 5,
            "A channel in which more than this share of the times is interference goes whole. 100%: never",
        )
        self.time_limit = self._percent(
            "Times with more than", "time_limit", 10, 100, 5,
            "A time at which more than this share of the channels is interference goes whole. "
            "100%: never, as a burst can fill most channels at once",
        )

        self._begin("In its place")
        self.fill = QComboBox()
        for text, value in (
            ("Nothing", "blank"), ("Median of its neighbours", "median"), ("Mean of its neighbours", "gaussian"),
        ):
            self.fill.addItem(text, value)
        self.fill.setToolTip(
            "Nothing: it is left blank. Or a value out of the good pixels around it: their median, or their mean, "
            "in which the nearer ones count more (Gaussian weights)"
        )
        self.fill.currentIndexChanged.connect(lambda _: self._set(fill=self.fill.currentData()))
        self.add_row("Fill with", self.fill)
        self.reach = QSpinBox()
        self.reach.setRange(1, 50)
        self.reach.setSuffix(" pixels")
        self.reach.setToolTip("What is further than this from any good pixel stays blank")
        self.reach.valueChanged.connect(lambda value: self._set(reach=value))
        self._reach_name = self.add_row("As far as", self.reach)
        self._not_masks = self.add_note("What you hide with Mask stays blank")

        self._begin("On the plot")
        self.tint = self._switch(
            "tint", "Mark it, but leave it in",
            "A tint over the data shows what is found. In saved files it is taken out all the same",
        )
        self.share = self._switch(
            "share", "How much of each channel", "At the right of the spectrum: the share of each channel that is taken out"
        )
        self.show_options(options)

    def _begin(self, name):
        """What follows belongs together, under ``name``."""
        if self.body.count():
            self.body.addSpacing(SPACE_S)
        label = QLabel(name)
        label.setObjectName("Strong")
        self.body.addWidget(label)
        self._rows = None  # (the names of its fields are a column of their own)

    def _switch(self, option, words, tip):
        switch = Switch(words)
        switch.setToolTip(tip)
        switch.toggled.connect(lambda on: self._set(**{option: on}))
        self.body.addWidget(switch)
        return switch

    def _percent(self, name, option, least, most, step, tip):
        spin = QSpinBox()
        spin.setRange(least, most)
        spin.setSingleStep(step)
        spin.setSuffix("%")
        spin.setToolTip(tip)
        spin.valueChanged.connect(lambda value: self._set(**{option: value / 100.0}))
        self.add_row(name, spin)
        return spin

    # ------------------------------------------------------- what they are
    def _set(self, **options):
        if options.get("edges") == (not self._edges_stay):  # (as by itself: chosen, it would be so in every file)
            options["edges"] = None
        self._options.update(options)
        self._suit()
        self.changed.emit(options)

    def _as_at_first(self):
        self.show_options(RFI_DEFAULTS)
        self.changed.emit(dict(RFI_DEFAULTS))

    def edges_stay(self, why):
        """Another reason why sharp edges are left in, or none (as in __init__)."""
        if why != self._edges_stay:
            self._edges_stay = why
            self.edges_note.setText(why)
            self.show_options(self._options)

    def show_options(self, options):
        """The controls as ``options`` say; nothing is told."""
        self._options = dict(options)
        switches = {name: getattr(self, name) for name in ("convrfi", "sumthreshold", "tint", "share")}
        values = [
            *((switch.setChecked, switch, options[name]) for name, switch in switches.items()),
            (self.edges.setChecked, self.edges, not self._edges_stay if options["edges"] is None else options["edges"]),
            (self.noise.setChecked, self.noise, options["noise"]),
            *((spin.setValue, spin, round(100 * options[name])) for name, spin in (
                ("fill_gaps", self.fill_gaps), ("channel_limit", self.channel_limit), ("time_limit", self.time_limit),
            )),
            (self.fill.setCurrentIndex, self.fill, max(0, self.fill.findData(options["fill"]))),
            (self.reach.setValue, self.reach, int(options["reach"])),
        ]
        for put, control, value in values:
            control.blockSignals(True)
            put(value)
            control.blockSignals(False)
            control.update()
        self._suit()

    def _suit(self):
        """What has no meaning with the others as they are cannot be set, or is
        not there."""
        options = self._options
        set_usable(self.edges, "" if options["convrfi"] else "Only together with “Spikes and narrow lines”: switch that on first")
        self.edges_note.setVisible(bool(self._edges_stay) and options["edges"] is None)
        for part in (self._reach_name, self.reach, self._not_masks):
            part.setVisible(options["fill"] != "blank")
