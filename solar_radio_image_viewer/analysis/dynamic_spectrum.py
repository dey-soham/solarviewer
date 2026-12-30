"""
The page of the dynamic spectrum: what the whole image or a region of it
measures, against time and frequency, as the colours of a map. The frequencies
are those of the images or, where these have but one and are cubes, those of
their channels.
"""

import re
from typing import NamedTuple, Optional

import numpy as np
from PyQt5.QtWidgets import QPushButton

from ..core.exports import FileKind
from ..pipeline.spectra_common import write_replacing
from ..ui.messages import fault
from ..utils.reasons import why_failed
from .along import TimeAxis, names_of_channels
from .curves import CurvesPage
from .map_page import MapPage, there_is
from .map_plot import MapReading, SpectrumPlot
from .model import Track
from .output import Column, MapDrawing, Sheet, write_spectrum
from .page import Missing, iso_time, scale_choice
from .time_map import (
    AS_MEASURED,
    Row,
    SpectrumMap,
    by_logarithm,
    missing_between,
    one_time,
    over_median,
    spans,
    unbroken,
    usual_range,
    usual_step,
)

SPECTRUM_CSV = FileKind("CSV files, the spectrum shown", (".csv",))
SPECTRUM_FITS = FileKind("FITS files, for the dynamic spectrum viewer", (".fits", ".fit", ".fts"))
SPECTRUM = "spectrum"  # the one kind of map there is


class Images(NamedTuple):
    """The images at one frequency."""

    track: Track  # one image of each time
    plane: Optional[int]  # of these cubes; None: the images are at that frequency
    frequency: float  # Hz
    name: str  # "46.28 MHz"


class SpectrumAxis(TimeAxis):
    """The times of the images. A click on the spectrum goes to the image of
    that time and of that frequency."""

    def _clicked(self, x, y):
        if y is None:  # (the mark was let go)
            super()._clicked(x, None)
        else:
            self.page.go_to(x, y)


class DynamicSpectrumPage(MapPage, CurvesPage):
    """The dynamic spectrum of one region, or of the whole image."""

    name = word = "Dynamic spectrum"
    short = "Dynamic"
    tip = "What the whole image or a region measures, against time and frequency: the dynamic spectrum of a source"
    region_tip = "Drag a box over a source on the picture, for the dynamic spectrum of it alone"
    copies = "Copy the numbers shown, to paste them into a spreadsheet (Ctrl+C)"
    exports = "Save the spectrum as a figure for a paper or a talk (Ctrl+S)"
    saves = "Save the spectrum as a table (CSV), or as a FITS file for the dynamic spectrum viewer"
    data_kinds = SPECTRUM_CSV, SPECTRUM_FITS
    COLORMAPS = {SPECTRUM: ("timeSeries/spectrumColormap", "inferno")}
    kind = SPECTRUM
    _by_frequency = True  # (all of one region)

    def __init__(self, model):
        self.logarithmic = False
        self.map, self.unit = None, ""  # the one shown (a SpectrumMap), and what its values are in
        self.images = ()  # those of each of its rows (Images)
        self._apart = ()  # where on the axis those in the time shown are that set no range of its colours
        super().__init__(model, SpectrumPlot())
        self.axis = SpectrumAxis(self, self.plot)
        self.plot.tell = self._tell

    # --------------------------------------------------------- how it is made
    def build_rows(self):
        self.build_region_row()
        self.region_box.setToolTip("What the spectrum is of")
        scale, self.scale_buttons = scale_choice(
            "The colours go by the values", "The colours go by the logarithm of the values: what is faint shows beside a burst",
            lambda on: self._choose("logarithmic", on),
        )
        self.rows.add("Scale", scale)
        self.build_divide(
            "Each frequency over its median in the time shown: what stays the same fades,\nand the frequencies can be compared"
        )

    def build_blocks(self, column):
        self.open_button = QPushButton("Open in the dynamic spectrum viewer")
        self.open_button.setAutoDefault(False)
        self.open_button.setToolTip(
            "For drift rates, profiles, and to take out interference and the background.\nSave numbers… keeps the file"
        )
        self.open_button.clicked.connect(self._open_in_viewer)
        column.addWidget(self.open_button)
        self.build_colours(column)
        self.build_follow(column, "Regions", "region")

    def possible(self):
        model = self.model
        times = any(len(track.x) > 1 for track in model.tracks)
        return times and (model.several_frequencies or bool(self.channels_there)) or model.beside is not None

    # ------------------------------------------------------- what is chosen
    @property
    def map_key(self):
        return self.quantity, self.divided, self.unit

    @property
    def lowest(self):
        return 0.0 if self.logarithmic else -np.inf

    @property
    def channels_there(self):
        """(which plane it is, Hz) of each channel of the cubes, if the
        frequencies are those."""
        subject = self.model.subject
        return () if self.model.several_frequencies or subject.channels_in != "Hz" else subject.channels

    def channels(self):
        return "mean" if self.channels_there else None  # (of all images chosen)

    @property
    def channel_names(self):
        return names_of_channels(self.channels_there)

    # ------------------------------------------------------- the spectrum
    def missing(self):
        what = "dynamic spectrum"
        return super().missing() or self._one_image(what) or self._one_frequency(what, self.channels_there)

    def has_numbers(self):
        return self.map is not None and any(np.isfinite(row.values).any() for row in self.map.rows)

    def _unknown(self):
        missing = super()._unknown()
        if missing is not None or not self.logarithmic or not self.has_numbers():
            return missing
        if any((row.values > 0).any() for row in self.map.rows):
            return None
        return Missing("No value here is above zero", "There are no logarithms to show.", "Show it on a linear scale", self._show_linear)

    def _show_linear(self):
        self._choose("logarithmic", False)

    def _find_images(self):
        """The Images at each frequency, the lowest first."""
        tracks, channels = self.model.chosen, self.channels_there
        if channels:
            there = zip(channels, self.channel_names)
            return tuple(Images(tracks[0], plane, frequency, name) for (plane, frequency), name in there)
        return tuple(Images(track, None, track.frequency, track.name) for track in tracks if track.frequency is not None)

    def _find_map(self):
        """The SpectrumMap of what is known by now, its unit and the range of
        its colours."""
        model = self.model
        self.map, self.images, self.unit, self._doubles, self._apart = None, (), "", 0, ()
        if self._missing or model.series is None:
            return
        region, there = self._region, self._find_images()
        found = {plane: model.values(region, self.quantity, plane) for plane in {images.plane for images in there}}
        tracks = [images.track for images in there]
        known = [np.isfinite(found[images.plane][0][images.track.places]) for images in there]
        if self.channels_there:  # (all of the same cubes)
            tracks = self.one_a_time(tracks[:1], [np.any(known, axis=0)]) * len(there)
        else:
            tracks = self.one_a_time(tracks, known)
        self.images = tuple(images._replace(track=track) for images, track in zip(there, tracks))
        shown = [model.places_in(track) for track in tracks]
        rows = [found[images.plane][0][images.track.places] for images in self.images]
        if self.divided:
            rows = [over_median(values, slice(part.start, part.stop)) for values, part in zip(rows, shown)]
        else:
            units = (unit for values, unit in (found[images.plane] for images in self.images) if np.isfinite(values).any())
            self.unit = next(units, "")
        self.map = SpectrumMap(
            tuple(
                Row(*spans(track.x, track.gaps, step), values)
                for track, step, values in zip(tracks, self._steps(tracks), rows)
            ),
            np.log10(self._mhz) if self._logarithmic_axis else self._mhz, missing_between(self._mhz),
        )
        whole = unbroken(self.map.rows, model.timed)
        seen = np.concatenate([values[part.start : part.stop] for values, part in zip(whole, shown)])
        typed = self.ranges.get(self.map_key)
        if typed is None or typed[0] <= self.lowest:
            typed = usual_range(AS_MEASURED, seen[seen > 0] if self.logarithmic else seen)
            self._apart = tuple(sorted({
                x for track, part, row, values in zip(tracks, shown, self.map.rows, whole)
                for x in track.x[part][(np.isfinite(row.values) & np.isnan(values))[part]].tolist()
            }))
        self.levels = (1.0, 10.0) if self.logarithmic and typed[0] <= 0 else typed  # (nothing is above zero)

    def remarks(self):
        """(What stands out of all the others is a bright bar here, as a burst is.)"""
        apart = self._of_apart(self._apart, "the scale")
        return [*super().remarks(), *([apart] if apart else [])]

    @staticmethod
    def _steps(tracks):
        """From an image to the next, as a rule, on each of ``tracks``: on one
        with a single image, as on the others."""
        steps = [usual_step(track.x, track.gaps) if len(track.x) > 1 else np.nan for track in tracks]
        known = [step for step in steps if step == step]
        return np.where(np.isnan(steps), np.median(known) if known else 1.0, steps).tolist()

    @property
    def _mhz(self):
        return np.array([images.frequency for images in self.images]) / 1e6

    @property
    def _logarithmic_axis(self):
        """The frequencies stand on it as evenly as they can."""
        return by_logarithm(self._mhz)

    @property
    def values_name(self):
        return self.named(self.word_for_it)

    def draw(self):
        model, plot = self.model, self.plot
        self._offer_regions(True)
        self.scale_buttons[self.logarithmic].setChecked(True)
        self._find_map()
        track = model.track_on_screen()
        plot.step = usual_step(track.x, track.gaps) if track is not None else 0.0
        apart = model.subject.one_channel_in if self.channels_there else 1
        plot.name_values(f"Frequency of one channel in {apart}" if apart > 1 else "Frequency", "MHz", False)
        plot.getAxis("left").set_scale(bool(self.images) and self._logarithmic_axis, 1.0)
        plot.getAxis("bottom").numbered = not model.timed
        plot.name_axis(self.axis.name())
        plot.name_colours(self.values_name, self.unit)
        plot.apart = self._apart
        plot.show_map(self.map, self.levels, self.colours, model.whole, model.part or model.whole, self.logarithmic)
        self.show_colours()
        self.open_button.setVisible(model.timed and self.has_numbers())
        self.move()

    def move(self):
        self.plot.marks.level = self._level_on_screen()
        self.axis.mark_on_screen()

    def _level_on_screen(self):
        """How far up the frequency on screen is, or None."""
        model = self.model
        if self.map is None or model.on_screen is None:
            return None
        if self.channels_there:
            at = model.subject.channel
        else:
            frequency = model.series.frequency_of(model.on_screen)
            at = next((at for at, images in enumerate(self.images) if images.frequency == frequency), None)
        return None if at is None else float(self.map.places[at])

    def show_values(self, where="", at=None):
        """(The spectrum says what there is under the mouse.)"""

    def _tell(self, x, y):
        row, image = self.map.at(x, y)
        if image is None:
            return None
        images, value = self.images[row], self.value_text(self.map.rows[row].values[image])
        return MapReading(x, y, self.axis.title_at(images.track.x[image]), (
            ("Frequency", images.name), (self.values_name, f"{value} {self.unit}".rstrip()),
        ))

    def go_to(self, x, y):
        """Have the image of that time and that frequency on screen: the one
        nearest to them of the time shown, if there is one."""
        row, _image = self.map.at(x, y)
        track, plane, *_what = self.images[row]
        part = self.model.places_in(track)
        if not part:
            return
        if plane is not None and plane != self.model.subject.settings.plane:
            self.model.go_to_plane(plane)
        self.model.go_to(int(track.places[part.start + np.argmin(np.abs(track.x[part.start : part.stop] - x))]))

    # ------------------------------------------------- what of it is written down
    def _table(self):
        """(the time of each row, in seconds or as the images' numbers; the
        values [time, frequency]) of the time shown."""
        tracks = [images.track for images in self.images]
        parts, steps = [self.model.places_in(track) for track in tracks], self._steps(tracks)
        times = [track.x[part.start : part.stop] for track, part in zip(tracks, parts)]
        when, which = one_time(times, np.median(steps) / 2, steps)
        values = np.full(which.shape, np.nan)
        for column, (row, part) in enumerate(zip(self.map.rows, parts)):
            there = which[:, column] >= 0
            values[there, column] = row.values[part.start : part.stop][which[there, column]]
        return when, values

    def _said(self):
        """What the numbers are, for a file's head."""
        region = self._region
        what = f"Spectrum: {self.label.lower()} of {region.name if region else 'the whole image'}"
        if self.channels_there:
            what += f", in {len(self.images):,} channels of each cube"
        if self.divided:
            what += ", divided at each frequency by the median over this time range"
        said = [*self.said_first((self.quantity,)), what]
        if region is not None:
            said.append(self.said_of(region))
        said.append(f"Unit: {self.unit or 1}")
        if self.model.timed:
            said.append("Times: images less than half a step apart stand together, at the time of the last of them")
            said.append(
                "A frequency without an image of that time has its nearest one, if that is no more than about half a "
                "step away"
            )
        said += filter(None, [self.left_out()])
        places = set()
        for images in self.images:
            part = self.model.places_in(images.track)
            places.update(images.track.places[part.start : part.stop].tolist())
        return (*said, *self.said_last([region], sorted(places)))

    def sheet(self, all_quantities=False):
        """A row for each time, and a column for each frequency."""
        when, values = self._table()
        if self.model.timed:
            first = Column("time_utc", "Time (UTC)", [iso_time(x) for x in when])
        else:
            first = Column("image", "Image", when)
        columns = (
            Column(f"{mhz:.7g}", f"{mhz:.7g} MHz", column) for mhz, column in zip(self._mhz.tolist(), values.T)
        )
        return Sheet((*self._said(), "The name of a column is its frequency in MHz"), (first, *columns))

    def written_as(self, kind):
        if kind is not SPECTRUM_FITS:
            return super().written_as(kind)
        (when, values), mhz, unit, said = self._table(), self._mhz, self.unit, self._said()
        return lambda path: write_spectrum(path, when, mhz, values, unit, said)

    def why_not_written_as(self, kind):
        if kind is SPECTRUM_FITS and not self.model.timed:
            return "The images have no times, which a dynamic spectrum in a FITS file needs."
        return ""

    def stem(self):
        # (a region's name can have what a file's cannot: "AR 13615/16")
        name = re.sub(r"[^\w.+-]+", "_", self._region.name.lower()).strip("_") if self._region else ""
        return "_".join(filter(None, (super().stem(), name)))

    def _open_in_viewer(self):
        """The spectrum as a file of its own, in the dynamic spectrum viewer."""
        try:
            path = self.model.own_file(f"{self.stem()}.fits")
            write_replacing(path, self.written_as(SPECTRUM_FITS), lambda: False)
        except OSError as e:
            fault(self, "The spectrum is handed over as a file, which could not be written", why_failed(e, writing=True))
            return
        self.model.open_spectrum(path)

    def drawing(self, dark=False):
        region, name = self._region, self.named(self.label)
        name = f"{name}, {region.name}" if region else name
        return MapDrawing(
            self.map, self.plot.in_sight, self.axis.name(), self.plot.values_label,
            f"{name} ({self.unit})" if self.unit else name, self.levels, there_is(self.colormaps[self.kind]),
            timed=self.model.timed, by_logarithm=self.logarithmic, frequencies=self._logarithmic_axis,
        )
