"""
The page of spectra: what a region measures against frequency, in the images
of one time or as the mean over some time, with a power law through it. The
frequencies are those of the images or, where these have but one and are cubes,
those of their channels.
"""

import math

import numpy as np
from PyQt5.QtCore import QSettings, Qt
from PyQt5.QtWidgets import QCheckBox, QHBoxLayout, QLabel

from ..core.timeline import frequency_names
from ..ui.styles import SPACE_XS, theme_manager
from ..ui.widgets import NumberEdit
from .output import Column, Drawing, Sheet
from .page import WHOLE, Missing, Page, choice
from .plot import Curve, Reading, SeriesPlot
from .power_law import fit_power_law

POWER_LAW = "timeSeries/powerLaw", True
BAND_WIDTH = 60  # px, of a field for a frequency
WITHOUT_LAW = ("x_peak", "y_peak")  # where something is does not go by a power law


class SpectrumPage(Page):
    """What the images of one time measure against their frequency."""

    name = "Spectrum"
    tip = "What the images of one time measure, against frequency, with a power law through it"

    def __init__(self, model):
        self.logarithmic, self.mean = True, False
        self.band = None  # (from, to) in MHz, of the points the power law goes through; None: all
        plot = SeriesPlot(along_time=False)
        super().__init__(model, plot)
        plot.tell = self._tell
        plot.clicked.connect(self._clicked, Qt.QueuedConnection)
        plot.dragged.connect(lambda x: self._mark(self._nearest(x)))
        plot.let_go.connect(self._let_go, Qt.QueuedConnection)
        plot.part_chosen.connect(self._drag_band)

    def build_controls(self, column):
        when, self.when_buttons = choice(
            (
                (False, "On screen", "The images of the time that is on screen"),
                (True, "Mean", "The mean over all images of the time range above"),
            ),
            lambda on: self._choose("mean", on),
        )
        column.addWidget(when)
        scale, buttons = choice(
            (
                (True, "Logarithmic", "Frequencies and values on logarithmic scales: a power law is a straight line"),
                (False, "Linear", "Frequencies and values as they are"),
            ),
            lambda on: self._choose("logarithmic", on),
        )
        column.addWidget(scale)
        self.law_switch = QCheckBox("Power law")
        self.law_switch.setObjectName("Switch")
        self.law_switch.setChecked(QSettings("SolarViewer", "SolarViewer").value(*POWER_LAW, type=bool))
        self.law_switch.toggled.connect(self._law_switched)
        column.addWidget(self.law_switch)
        row = QHBoxLayout()
        row.setSpacing(SPACE_XS)
        self.band_edits = [NumberEdit(math.nan), NumberEdit(math.nan)]
        for edit, name in zip(self.band_edits, ("From", "To")):
            edit.setAccessibleName(f"{name} (MHz)")
            edit.setToolTip(
                "The power law goes through the points from one frequency to the other, both included:\n"
                "type them, or drag over the plot. A double click there takes all points again"
            )
            edit.setFixedWidth(BAND_WIDTH)
            edit.editingFinished.connect(self._type_band)
        for widget in (QLabel("from"), self.band_edits[0], QLabel("to"), self.band_edits[1], QLabel("MHz")):
            row.addWidget(widget)
        row.addStretch()
        column.addLayout(row)

    def _choose(self, name, on):
        setattr(self, name, on)
        self.show_anew()

    def _law_switched(self, on):
        QSettings("SolarViewer", "SolarViewer").setValue(POWER_LAW[0], on)
        self.show_anew()

    # -------------------------------------------------------- the band
    def _drag_band(self, part):
        """Part of the plot was dragged over (None: take all of it)."""
        if part is None:
            self._set_band(None)
            return
        low, high = (10.0**x if self.logarithmic else x for x in part)
        inside = [f for f in self._frequencies if low <= f <= high]
        if len(inside) > 1:
            self._set_band((inside[0], inside[-1]))

    def _type_band(self):
        low, high = (edit.value() for edit in self.band_edits)
        if low < high and (low, high) != self.band:
            self._set_band((low, high))
        else:
            self._show_band()

    def _set_band(self, band):
        """``band``, or all points if that is where they all are."""
        every = self._frequencies
        if band is not None and len(every) and band[0] <= every[0] and band[1] >= every[-1]:
            band = None
        self.band = band
        self.show_anew()

    def _show_band(self):
        """The fields, and the plot, show the band."""
        every = self._frequencies
        band = self.band or ((every[0], every[-1]) if len(every) else (math.nan, math.nan))
        for edit, value in zip(self.band_edits, band):
            edit.setValue(value)
            edit.setEnabled(self._law)
        self.plot.marks.band = self.band and self._law and tuple(self._place(np.array(self.band)).tolist())

    @property
    def _law(self):
        """Whether a power law is drawn."""
        return self.law_switch.isChecked() and self.quantity not in WITHOUT_LAW

    # -------------------------------------------------------- what is shown
    def missing(self):
        model = self.model
        missing = super().missing()
        if missing is not None or model.series is None:
            return missing
        known = [track for track in model.tracks if track.frequency is not None]
        if len(known) < 2 and not self._channels:
            where = f"these are all at {known[0].name}" if known else "these do not say theirs"
            needs = f"A spectrum needs images of several frequencies: {where}"
            if model.beside is None or model.with_beside:
                return Missing(f"{needs}.")
            count = len(model.beside.folders)
            return Missing(
                f"{needs}, and the folders beside theirs hold {count - 1} more.", f"Measure all {count}", model.take_beside,
            )
        if model.frequency is not None and len(known) > 1:
            return Missing(
                f"Only the images at {model.chosen[0].name} are chosen. A spectrum needs those of all frequencies.",
                "All frequencies", lambda: model.choose_frequency(None),
            )
        if not self.mean and model.on_screen is None:
            return Missing("The image on screen is none of those measured here.")
        return None

    @property
    def _channels(self):
        """(which plane it is, Hz) of each channel of the cube on screen, if
        the spectrum is of these."""
        several = len([track for track in self.model.tracks if track.frequency is not None]) > 1
        return () if several else self.model.subject.channels

    def channels(self):
        return ("mean" if self.mean else "on screen") if self._channels else None

    @property
    def _tracks(self):
        return [track for track in self.model.chosen if track.frequency is not None]

    @property
    def _frequencies(self):
        """In MHz, lowest first."""
        hertz = [hz for _plane, hz in self._channels] or [track.frequency for track in self._tracks]
        return np.array(hertz) / 1e6

    @property
    def _names(self):
        """Of the frequencies: "110.74 MHz"."""
        if self._channels:
            return frequency_names([hz for _plane, hz in self._channels])
        return [track.name for track in self._tracks]

    def _place(self, frequencies):
        """Where they are on the axis."""
        return np.log10(frequencies) if self.logarithmic else frequencies

    def _images(self):
        """The image at the time on screen for each of the frequencies, -1
        where there is none."""
        spectrum = self.model.series.spectrum(self.model.on_screen) if self.model.on_screen is not None else ()
        found = dict.fromkeys((track.frequency for track in self._tracks), -1)
        found.update((self.model.series.frequency_of(place), place) for place in spectrum)
        return np.array([found[track.frequency] for track in self._tracks], int)

    def values(self, region, quantity):
        """(what ``region`` measures at each frequency, the unit)."""
        if self._channels:
            found = [self.model.values(region, quantity, plane) for plane, _hz in self._channels]
            shown = self.model.wanted if self.mean else [] if self.model.on_screen is None else [self.model.on_screen]
            unit = next((unit for values, unit in found if np.isfinite(values).any()), found[0][1])
            return np.array([_mean(values[shown]) for values, _unit in found]), unit
        values, unit = self.model.values(region, quantity)
        if not self.mean:
            places = self._images()
            return np.where(places >= 0, values[places], np.nan), unit
        means = []
        for track in self._tracks:
            shown = self.model.places_in(track)
            means.append(_mean(values[track.places[shown.start : shown.stop]]))
        return np.array(means), unit

    def _find_entries(self, on_white=False):
        """(key, region, Curve) of each curve."""
        x, entries = self._place(self._frequencies), []
        for region in (*self.model.subject.regions, None):
            if region is None:
                colour, dashed = "#676a7c" if on_white else theme_manager.palette["text_secondary"], False
            else:
                colour, dashed = self.model.look_of(region, on_white)
            entries.append((region.key if region else WHOLE, region, Curve(
                region.name if region else "Whole image", colour, x, self.values(region, self.quantity)[0],
                dashed=dashed, behind=region is None and len(entries) > 0, joined=not self._law,
            )))
        return entries

    def _laws(self, entries):
        """{key: the PowerLaw through the points of the band} of the curves
        that have one."""
        if not self._law:
            return {}
        frequencies = self._frequencies
        low, high = self.band or (0, math.inf)
        inside = (frequencies >= low * (1 - 1e-9)) & (frequencies <= high * (1 + 1e-9))
        laws = {key: fit_power_law(frequencies[inside], curve.values[inside]) for key, _region, curve in entries}
        return {key: law for key, law in laws.items() if law is not None}

    def _law_curve(self, law, curve):
        """The line of ``law``, in the colour of ``curve``."""
        low, high = self.band or self._frequencies[[0, -1]]
        frequencies = np.geomspace(low, high, 2 if self.logarithmic else 100)
        return Curve(
            "", curve.colour, self._place(frequencies), law.at(frequencies), dashed=curve.dashed, behind=curve.behind,
            dotted=False,
        )

    def _shown(self, entries, laws):
        """The curves to draw: points, and the lines through them."""
        curves = []
        for key, _region, curve in entries:
            if key not in self.hidden:
                curves += [curve] + ([self._law_curve(laws[key], curve)] if key in laws else [])
        return tuple(curves)

    def draw(self):
        self.law_switch.setEnabled(self.quantity not in WITHOUT_LAW)
        self.law_switch.setToolTip(
            "Where something is does not go by a power law" if self.quantity in WITHOUT_LAW else
            "value = a × frequency ^ index, by least squares of the logarithms. The error\n"
            "is from the scatter of the points round the line"
        )
        if self._missing or self.model.series is None:
            self._entries = self._laws_shown = ()
            self.plot.show_curves((), (0.0, 1.0))
            self.list.show_curves(())
            return
        entries = self._entries = self._find_entries()
        laws = self._laws_shown = self._laws(entries)
        x = self._place(self._frequencies)
        room = 0.03 * (x[-1] - x[0])
        self.plot.getAxis("bottom").set_scale(self.logarithmic, 1.0)
        self.plot.name_values(self.label, self._unit, self.logarithmic)
        self.plot.name_axis("Frequency (MHz)")
        self._show_band()
        self.plot.show_curves(self._shown(entries, laws), (x[0] - room, x[-1] + room))
        self.list.show_curves([(key, curve, key not in self.hidden) for key, _region, curve in entries])
        self.move()

    @property
    def _unit(self):
        return self.values(None, self.quantity)[1] if self._channels else self.model.values(None, self.quantity)[1]

    # ------------------------------------------------------- the image on screen
    def move(self):
        """Another image is on screen: its time is, and its frequency is
        marked."""
        if not self.mean and self._time_drawn != self._time_shown():
            self._time_drawn = self._time_shown()
            self.renew()
            return
        model = self.model
        if model.on_screen is None:
            at = None
        elif self._channels:
            at = model.subject.channel
        else:
            frequency = model.series.frequency_of(model.on_screen)
            at = next((at for at, track in enumerate(self._tracks) if track.frequency == frequency), None)
        self._mark(at)

    _time_drawn = None

    def _time_shown(self):
        """What stands for the images of the time on screen."""
        if self._channels:
            return self.model.on_screen
        return None if self.model.series is None or not self._tracks else tuple(self._images().tolist())

    def _mark(self, at):
        """Mark the frequency ``at`` (None: none)."""
        if at is None or not self._entries:
            self.plot.set_mark(None)
            self.list.show_values("", ["—"] * len(self._entries), self._law_texts())
            return
        name = self._names[at]
        self.plot.set_mark(float(self._place(self._frequencies)[at]), name)
        values = [self.value_text(curve.values[at]) for _key, _region, curve in self._entries]
        self.list.show_values(f"at {name}", values, self._law_texts())

    def _law_texts(self):
        """The index of each curve's power law."""
        texts = []
        for key, _region, _curve in self._entries:
            law = self._laws_shown.get(key) if self._law else None
            texts.append("" if law is None else f"index {index_text(law)}")
        return texts

    def _nearest(self, x):
        places = self._place(self._frequencies)
        return int(np.argmin(np.abs(places - x))) if len(places) else None

    def _clicked(self, x, point):
        self._go_to(point[1] if point is not None else self._nearest(x))

    def _let_go(self, x):
        self._go_to(self._nearest(x))

    def _go_to(self, at):
        """The image at the frequency ``at``, of the time on screen."""
        if self._channels and at is not None:
            self.model.go_to_plane(self._channels[at][0])
            self.move()
            return
        place = self._images()[at] if at is not None else -1
        if place >= 0:
            self.model.go_to(int(place))
        self.move()  # (the mark goes back, if that image does not come)

    def _tell(self, x):
        at = self._nearest(x)
        if at is None or not self._entries:
            return None
        lines = [
            (curve, curve.values[at], self.value_text(curve.values[at]))
            for key, _region, curve in self._entries if key not in self.hidden
        ]
        return Reading(float(self._place(self._frequencies)[at]), self._names[at], lines)

    # ------------------------------------------------- what of it is written down
    def _when(self):
        """Of which time the spectrum is, and of which channels."""
        model, of = self.model, ""
        if self._channels:
            of = f", {len(self._channels)} channels of {'each cube' if self.mean else 'the cube'}"
        if self.mean:
            return f"mean over the time range{of}"
        frame = model.series.frames[model.on_screen]
        return ("images without times" if frame.time is None else f"{frame.time:%Y-%m-%d %H:%M:%S} UT") + of

    def drawing(self):
        entries, plot = self._find_entries(on_white=True), self.plot
        laws = self._laws(entries)
        for key, _region, curve in entries:
            if key in laws:
                curve.name += f", index {index_text(laws[key])}"
        return Drawing(
            self._shown(entries, laws), plot.view, "Frequency (MHz)", plot.values_label, plot.power,
            self.logarithmic, frequencies=self.logarithmic,
        )

    def sheet(self, all_quantities=False):
        """A row for each frequency."""
        entries = [entry for entry in self._entries if entry[0] not in self.hidden]
        quantities = self.quantities if all_quantities else (self.quantity,)
        regions = [region for _key, region, _curve in entries]
        said, measured = self.measured(regions, quantities, self.values)
        head = [*self.said_first(quantities), f"Spectrum of: {self._when()}", *said]
        for key, _region, curve in entries:
            law = self._laws_shown.get(key)
            if law is not None:
                low, high = self.band or self._frequencies[[0, -1]]
                head.append(
                    f"Power law, {self.label.lower()} of {curve.name[0].lower()}{curve.name[1:]}: index "
                    f"{index_text(law)}, {law.value:.6g} {self._unit} at {law.frequency:.6g} MHz, through {law.count} points "
                    f"from {low:.6g} to {high:.6g} MHz"
                )
        used = self._used()
        if self.mean:
            of = Column("images", "Images", np.array([float(len(places)) for places in used]))
        else:
            of = Column("file", "File", [", ".join(map(self.model.name_of, places)) for places in used])
        frequencies = Column("frequency_mhz", "Frequency (MHz)", self._frequencies)
        among = sorted({place for places in used for place in places})
        return Sheet((*head, *self.said_last(regions, among)), (of, frequencies, *measured))

    def _used(self):
        """The places of the images each point of the spectrum is made of."""
        if self._channels:
            places = np.flatnonzero(self.model.wanted).tolist() if self.mean else [self.model.on_screen]
            return [places] * len(self._channels)
        if not self.mean:
            return [[place] if place >= 0 else [] for place in self._images().tolist()]
        shown = [(track, self.model.places_in(track)) for track in self._tracks]
        return [track.places[places.start : places.stop].tolist() for track, places in shown]


def _mean(values):
    """Of those that are known."""
    known = values[np.isfinite(values)]
    return float(known.mean()) if len(known) else np.nan


def index_text(law):
    """"−2.31 ± 0.04", with as many digits as the error has something to say of."""
    if not math.isfinite(law.error):
        return f"{law.index:.2f}".replace("-", "−")
    digits = min(3, max(1, math.ceil(-math.log10(max(law.error, 1e-9) / 3))))
    return f"{law.index:.{digits}f} ± {law.error:.{digits}f}".replace("-", "−")
