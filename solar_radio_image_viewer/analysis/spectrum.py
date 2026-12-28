"""
The page of spectra: what a region measures against frequency, in the images
of one time or as the mean over some time, with a power law through it. The
frequencies are those of the images or, where these have but one and are cubes,
those of their channels; or the wavelengths of these, in cubes of light.
"""

import math

import numpy as np
from PyQt5.QtCore import QSettings
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..ui.controls import Switch
from ..ui.plot_window import how_to_go_about
from ..ui.styles import SPACE_S
from ..ui.widgets import NumberEdit, hint
from ..utils.saved_settings import saved
from .along import CHANNELS_HAVE, FrequencyAxis
from .curves import whole_image_grey
from .output import Column, Drawing, Sheet
from .page import Missing, Page, choice, column_name, key_of, scale_choice, way, within
from .plot import Curve, SeriesPlot
from .power_law import fit_power_law

POWER_LAW = "timeSeries/powerLaw", True
WITHOUT_LAW = ("x_peak", "y_peak")  # where something is does not go by a power law
LOGARITHMIC = "Frequencies and values on logarithmic scales: a power law is a straight line"
LAW = "value = a × frequency ^ index, by least squares of the logarithms. The error\nis from the scatter of the points round the line"
ABOVE_ZERO = ".\nOnly values above zero have a logarithm: the others are left out"
NO_LAW = "no index: fewer than 2 points above zero"


class SpectrumPage(Page):
    """What the images of one time measure against their frequency."""

    name = word = "Spectrum"
    tip = "What the images of one time measure, against frequency, with a power law through it"

    def __init__(self, model):
        self.logarithmic, self.mean = True, False
        self.band = None  # (from, to) in MHz, of the points the power law goes through; None: all
        super().__init__(model, SeriesPlot(along_time=False))
        self.axis = FrequencyAxis(self, self.plot, of_light=True)
        self.plot.points_taken.connect(self._take_band)

    def build_rows(self):
        when, self.when_buttons = choice(
            (
                (False, "This time", "The images of the time that is on the picture"),
                (True, "Mean of all", "At each frequency the mean over all images of the time range"),
            ),
            lambda on: self._choose("mean", on),
        )
        self.when_row = self.rows.add("Images", when)
        scale, self.scale_buttons = scale_choice(
            "Frequencies and values as they are", LOGARITHMIC, lambda on: self._choose("logarithmic", on),
        )
        self.scale_row = self.rows.add("Scale", scale)
        self.law_switch = Switch("Power law")
        self.law_switch.setChecked(saved(*POWER_LAW))
        self.law_switch.setToolTip(LAW)
        self.law_switch.toggled.connect(self._law_switched)
        self.law_row = self.rows.add("Fit", self.law_switch)
        band = QWidget()
        row = QHBoxLayout(band)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_S)
        self.band_edits = [NumberEdit(math.nan), NumberEdit(math.nan)]
        for edit, name in zip(self.band_edits, ("From", "To")):
            edit.setAccessibleName(f"{name} (MHz)")
            edit.setToolTip(
                "The power law goes through the points from one frequency to the other, both included:\n"
                "type them, or drag over the plot"
            )
            edit.editingFinished.connect(self._type_band)
        for widget, stretch in ((self.band_edits[0], 1), (QLabel("to"), 0), (self.band_edits[1], 1)):
            row.addWidget(widget, stretch)
        self.law_note = hint("Value = a × frequency ^ index")
        self.every_button = way("All points", lambda: self._set_band(None), "The power law goes through all points again")
        under = QWidget()  # (the one or the other)
        column = QVBoxLayout(under)
        column.setContentsMargins(0, 0, 0, 0)
        for widget in (self.law_note, self.every_button):
            column.addWidget(widget)
        self.band_row = self.rows.add("From (MHz)", band, note=under)

    def build_blocks(self, column):
        self.build_list(column)
        self.build_follow(column, "Regions", "region")

    def possible(self):
        model = self.model
        return model.several_frequencies or bool(self.axis.channels) or model.beside is not None

    def how_to(self):
        if self._law:
            return "Click to go to the image of a frequency, drag over a part to fit the power law to it alone, scroll to zoom"
        return f"Click to go to the image of a frequency. {how_to_go_about(self.plot.moves)}"

    def _law_switched(self, on):
        QSettings("SolarViewer", "SolarViewer").setValue(POWER_LAW[0], on)
        self.show_anew()

    def remarks(self):
        of_means = self.mean and not self.axis.channels
        broken = self._of_broken((*self.model.subject.regions, None), "the mean") if of_means else None
        return [*super().remarks(), *([broken] if broken else [])]

    # -------------------------------------------------------- the band
    def _take_band(self, *part):
        """The points were dragged over from there to there."""
        low, high = (10.0**x if self._logarithmic else x for x in part)
        inside = [f for f in self.axis.frequencies if low <= f <= high]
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
        every = self.axis.frequencies
        if band is not None and len(every) and band[0] <= every[0] and band[1] >= every[-1]:
            band = None
        self.band = band
        self.show_anew()

    def _show_band(self):
        """The fields, and the plot, show the band."""
        every = self.axis.frequencies
        band = self.band or ((every[0], every[-1]) if len(every) else (math.nan, math.nan))
        for edit, value in zip(self.band_edits, band):
            edit.setValue(value)
        self.law_note.setVisible(self.band is None)
        self.every_button.setVisible(self.band is not None)
        self.plot.marks.band = self.band and self._law and tuple(self.axis.places(np.array(self.band)).tolist())

    @property
    def _logarithmic(self):
        """Whether the scales are, as those of wavelengths and of velocities
        never: they run over the little of a line, or on both sides of 0."""
        return self.logarithmic and self.axis.unit == "MHz"

    @property
    def _law(self):
        """Whether a power law is drawn."""
        return self.law_switch.isChecked() and self.axis.unit == "MHz" and self.quantity not in WITHOUT_LAW

    # -------------------------------------------------------- what is shown
    def missing(self):
        model = self.model
        missing = super().missing() or self._one_frequency("spectrum", self.axis.channels)
        if missing is not None or model.series is None:
            return missing
        if not self.mean and model.on_screen is None:
            return Missing(
                "The image on the picture is none of these", "Go to one of them in the strip under the picture, or look at the mean of all times.",
                "Mean of all times", lambda: self._choose("mean", True),
            )
        return None

    def channels(self):
        return ("mean" if self.mean else "on screen") if self.axis.channels else None

    @property
    def channel_names(self):
        return self.axis.names if self.axis.channels else ()

    @property
    def of_one_time(self):
        return not self.mean

    def values(self, region, quantity):
        """(what ``region`` measures at each frequency, the unit)."""
        axis, value_of = self.axis, self.model.values
        planes = [plane for plane, _value in axis.channels] or [None]
        # (that of the first that has a value)
        units = [unit for values, unit in (value_of(region, quantity, plane) for plane in planes) if np.isfinite(values).any()]
        unit = units[0] if units else value_of(region, quantity, planes[0])[1]
        if not self.mean:
            return axis.values(lambda plane: value_of(region, quantity, plane)[0]), unit
        return np.array([known.mean() if len(known) else np.nan for known in self._averaged(region, quantity)]), unit

    def _averaged(self, region, quantity):
        """The values that the mean at each frequency is of: those that are known of the
        images of the time range, but for the ones that are left out."""
        axis, model, values = self.axis, self.model, []
        for plane, _value in axis.channels:
            values.append(model.values(region, quantity, plane)[0][model.wanted])
        for track in () if axis.channels else axis.tracks:
            shown = model.places_in(track)
            counted = model.counted(region, track)[shown.start : shown.stop]
            values.append(model.values(region, quantity)[0][track.places[shown.start : shown.stop][counted]])
        return [some[np.isfinite(some)] for some in values]

    def _find_entries(self, dark=None):
        """(key, region, Curve) of each curve."""
        x, entries = self.axis.places(self.axis.frequencies), []
        for region in (*self.model.subject.regions, None):
            colour, dashed = self.model.look_of(region, dark) if region else (whole_image_grey(dark), False)
            entries.append((key_of(region), region, Curve(
                region.name if region else "Whole image", colour, x, self.values(region, self.quantity)[0],
                dashed=dashed, behind=region is None and len(entries) > 0, joined=not self._law,
            )))
        return entries

    @property
    def _in_band(self):
        """Whether each frequency is one of those the power law is to go through."""
        frequencies, (low, high) = self.axis.frequencies, self.band or (0, math.inf)
        return (frequencies >= low * (1 - 1e-9)) & (frequencies <= high * (1 + 1e-9))

    def _laws(self, entries):
        """{key: the PowerLaw through the points of the band} of the curves
        that have one."""
        if not self._law or not self.model.all_there:
            return {}
        frequencies, inside = self.axis.frequencies, self._in_band
        laws = {key: fit_power_law(frequencies[inside], curve.values[inside]) for key, _region, curve in entries}
        return {key: law for key, law in laws.items() if law is not None}

    def _law_curve(self, law, curve):
        """The line of ``law``, in the colour of ``curve``."""
        low, high = self.band or self.axis.frequencies[[0, -1]]
        frequencies = np.geomspace(low, high, 2 if self._logarithmic else 100)
        return Curve(
            "", curve.colour, self.axis.places(frequencies), law.at(frequencies), dashed=curve.dashed, behind=curve.behind,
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
        self.rows.show_row(self.when_row, any(len(track.x) > 1 for track in self.model.chosen))
        of_frequencies = self.axis.unit == "MHz"
        for row in (self.scale_row, self.law_row, self.band_row):
            self.rows.show_row(row, of_frequencies)
        if of_frequencies:
            self.rows.show_row(self.law_row, self.quantity not in WITHOUT_LAW)
            self.rows.show_row(self.band_row, self._law)
        self.when_buttons[self.mean].setChecked(True)
        self.scale_buttons[self._logarithmic].setChecked(True)
        self.axis.logarithmic = self._logarithmic
        self.plot.takes_points = self._law
        if self._missing or self.model.series is None:
            self._entries = self._laws_shown = ()
            self.plot.show_curves((), (0.0, 1.0))
            self.list.show_curves(())
            return
        entries = self._entries = self._find_entries()
        laws = self._laws_shown = self._laws(entries)
        x = self.axis.places(self.axis.frequencies)
        room = 0.03 * (x[-1] - x[0])
        self.plot.getAxis("bottom").set_scale(self._logarithmic, 1.0)
        self.plot.name_values(self.word_for_it, self._unit, self._logarithmic)
        self.plot.name_axis(self.axis.name() if self.mean else self.axis.name_on_screen())
        self._show_band()
        self.plot.show_curves(self._shown(entries, laws), (x[0] - room, x[-1] + room))
        self.list.show_curves([(key, curve, key not in self.hidden) for key, _region, curve in entries])
        self.move()

    @property
    def _unit(self):
        return self.values(None, self.quantity)[1] if self.axis.channels else self.model.values(None, self.quantity)[1]

    # ------------------------------------------------------- the image on screen
    def move(self):
        """Another image is on screen: its time is, and its frequency is
        marked."""
        if not self.mean and self.axis.time_drawn != self.axis.time_shown():
            self.axis.time_drawn = self.axis.time_shown()
            self.show_anew()
        else:
            self.axis.mark_on_screen()

    def notes(self):
        """The index of each curve's power law and what it leaves out, or why
        there is none."""
        if not self._law:
            return [("", "")] * len(self._entries)
        texts, count = [], int(np.count_nonzero(self._in_band)) if self._entries else 0
        none = NO_LAW + (" from {:g} to {:g} MHz".format(*self.band) if self.band else "")
        for key, *_rest in self._entries:
            law = self._laws_shown.get(key)
            if law is None:
                texts.append((none, LAW + ABOVE_ZERO) if self.model.all_there else ("", ""))
                continue
            some = f", from {law.count:,} of {count:,} points" if law.count < count else ""
            texts.append((f"index {index_text(law)}{some}", LAW + (ABOVE_ZERO if some else "")))
        return texts

    # ------------------------------------------------- what of it is written down
    def _when(self):
        """Of which time the spectrum is, and of which channels."""
        of = ""
        if self.axis.channels:
            of = f", {len(self.axis.channels):,} channels of {'each cube' if self.mean else 'the cube'}"
        if self.mean:
            return f"mean over the time range{of}"
        return self.axis.said_when() + of

    def drawing(self, dark=False):
        entries, plot = self._find_entries(dark), self.plot
        laws = self._laws(entries)
        for key, _region, curve in entries:
            if key in laws:
                curve.name += f", index {index_text(laws[key])}"
        return Drawing(
            self._shown(entries, laws), plot.view, self.axis.name(), plot.label_of(self.label), plot.power,
            self._logarithmic, frequencies=self._logarithmic, of="" if self.mean else self.axis.when(dated=True),
        )

    def sheet(self, all_quantities=False):
        """A row for each frequency."""
        entries = [entry for entry in self._entries if entry[0] not in self.hidden]
        quantities = self.quantities if all_quantities else (self.quantity,)
        regions = [region for _key, region, _curve in entries]
        said, measured = self.measured(regions, quantities, self.values)
        head = [*self.said_first(quantities), f"Spectrum of: {self._when()}", *said]
        head += self._said_of_broken(regions, "the mean") if self.mean and not self.axis.channels else []
        for key, _region, curve in entries:
            law = self._laws_shown.get(key)
            if law is not None:
                low, high = self.band or self.axis.frequencies[[0, -1]]
                head.append(
                    f"Power law, {self.label.lower()} of {within(curve.name)}: index "
                    f"{index_text(law)}, {law.value:.6g} {self._unit} at {law.frequency:.6g} MHz, through {law.count:,} points "
                    f"from {low:.6g} to {high:.6g} MHz"
                )
        used = self._used()
        if self.mean:
            of = self._how_many(regions, quantities)
        else:
            of = [Column("file", "File", [", ".join(map(self.model.name_of, places)) for places in used])]
        what, name = CHANNELS_HAVE[self.axis.unit]
        frequencies = Column(name, f"{what} ({self.axis.unit})", self.axis.frequencies)
        among = sorted({place for places in used for place in places})
        return Sheet((*head, *self.said_last(regions, among)), (*of, frequencies, *measured))

    def _how_many(self, regions, quantities):
        """The columns that say how many images the means are of: one, or one for each of
        ``regions`` where not all are of as many (an image may be left out of some)."""
        counts = [
            np.max([[float(len(known)) for known in self._averaged(region, quantity)] for quantity in quantities], axis=0)
            for region in regions
        ] or [np.zeros(len(self.axis.frequencies))]
        if all(np.array_equal(count, counts[0]) for count in counts):
            return [Column("images", "Images", counts[0])]
        names = [f"{region.name if region else 'Whole image'} images" for region in regions]
        return [Column(column_name(name), name, count) for name, count in zip(names, counts)]

    def _used(self):
        """The places of the images each point of the spectrum is made of."""
        if self.axis.channels:
            places = np.flatnonzero(self.model.wanted).tolist() if self.mean else [self.model.on_screen]
            return [places] * len(self.axis.channels)
        if not self.mean:
            return [[place] if place >= 0 else [] for place in self.axis.images().tolist()]
        shown = [(track, self.model.places_in(track)) for track in self.axis.tracks]
        return [track.places[places.start : places.stop].tolist() for track, places in shown]


def index_text(law):
    """"−2.31 ± 0.04", with as many digits as the error has something to say of."""
    if not math.isfinite(law.error):
        return f"{law.index:.2f}".replace("-", "−")
    digits = min(3, max(1, math.ceil(-math.log10(max(law.error, 1e-9) / 3))))
    return f"{law.index:.{digits}f} ± {law.error:.{digits}f}".replace("-", "−")
