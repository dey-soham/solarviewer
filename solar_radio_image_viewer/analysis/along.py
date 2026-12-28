"""
Along what a page of Light curves and spectra shows its plot: the times of the
images, or the frequencies of the images of one time. The image on screen is
marked there, and a click on the plot, a drag of the mark or a key goes to the
image of that place.
"""

from functools import lru_cache

import numpy as np
from PyQt5.QtCore import Qt

from ..core.timeline import frequency_names
from ..pipeline.spectra_common import time_axis_name
from ..processing.planes import decimals
from .plot import Reading

# What the channels of a cube have, by its unit: (its name, that of the column)
CHANNELS_HAVE = {
    "MHz": ("Frequency", "frequency_mhz"),
    "Å": ("Wavelength", "wavelength_angstrom"),
    "nm": ("Wavelength", "wavelength_nm"),
    "µm": ("Wavelength", "wavelength_um"),
    "km/s": ("Velocity", "velocity_km_s"),
}


@lru_cache(maxsize=4)
def names_of_channels(channels, unit="MHz"):
    """What the ``channels`` of a cube, (which plane it is, its value) of each,
    are called: "110.74 MHz". (Asked for with each move of the mouse.)"""
    values = [value for _plane, value in channels]
    if unit == "MHz":
        return tuple(frequency_names(values))
    digits = decimals(np.array(values), 1)
    return tuple(f"{value:.{digits}f} {unit}" for value in values)


class Axis:
    """The places on the axis of the ``plot`` of a ``page`` there are images
    for. What a place is, each kind of axis says itself."""

    def __init__(self, page, plot):
        self.page, self.plot, self.model = page, plot, page.model
        plot.tell = self.tell
        plot.clicked.connect(self._clicked, Qt.QueuedConnection)
        plot.dragged.connect(self._drag)
        plot.let_go.connect(self._let_go, Qt.QueuedConnection)

    # ------------------------------------------------ for each kind to say
    def name(self):
        """What the axis is called."""

    def nearest(self, x):
        """The place nearest to ``x`` on the axis, None without any."""

    def on_screen(self):
        """That of the image on screen, None if it is on none."""

    def x_of(self, place):
        """Where on the axis it is."""

    def text_of(self, place):
        """What it is called: "13:25:10"."""

    def point_of(self, curve, place):
        """Which of the points of ``curve`` is there."""

    def go_to(self, place):
        """Have the image of that place on screen."""

    # -------------------------------------------------------- the same for all
    def said_at(self, place):
        """The same for "at 13:25:10", beside the title of the values there."""
        return f"at {self.text_of(place)}"

    def title_of(self, place):
        """And over the values at the pointer: "13:25:10 UTC"."""
        return self.text_of(place)

    def mark(self, place):
        """Mark ``place`` (None: none), and say what each curve has there."""
        if place is None:
            self.plot.set_mark(None)
            self.page.show_values()
            return
        self.plot.set_mark(self.x_of(place), self.text_of(place))
        self.page.show_values(self.said_at(place), lambda curve: self.point_of(curve, place))

    def mark_on_screen(self):
        if not self.plot.mark_held:
            self.mark(self.on_screen())

    def tell(self, x):
        """The Reading at ``x``: all the curves at the place nearest to it."""
        place = self.nearest(x)
        if place is None:
            return None
        # (a curve without a name is a line drawn through another's points)
        points = [(curve, self.point_of(curve, place)) for curve in self.plot.curves if curve.name]
        lines = [
            (curve, np.nan if at is None else float(curve.values[at]), text)
            for (curve, at), text in zip(points, self.page.texts_of(points))
        ]
        return Reading(self.x_of(place), self.title_of(place), lines)

    def _clicked(self, x, point):
        """A click goes to the image of the point under it, or to the one
        nearest along the axis."""
        place = self.nearest(x)
        if place is not None:
            self.go_to(place)

    def _drag(self, x):
        self.mark(self.nearest(x))

    def _let_go(self, x):
        self._clicked(x, None)
        self.mark_on_screen()  # (back, if that image does not come)


class TimeAxis(Axis):
    """The times of the images: a place is (a track of the model, where in it)."""

    def __init__(self, page, plot):
        super().__init__(page, plot)
        plot.part_chosen.connect(self._choose_part)

    def _choose_part(self, part):
        """The images of that part are chosen. Where there are none the plot goes back."""
        if not self.model.choose_part(part):
            moves = self.plot.moves
            (moves.go_back if moves.has_before() else moves.show_whole)()

    def name(self):
        if not self.model.timed:
            return "Image"
        return time_axis_name(*(self.model.part or self.model.whole))

    def text_at(self, x):
        return self.page.time_text(x) if self.model.timed else f"{x:.0f}"

    def said_at(self, place):
        return super().said_at(place) if self.model.timed else f"in image {self.text_of(place)}"

    def title_of(self, place):
        return self.title_at(self.x_of(place))

    def title_at(self, x):
        return f"{self.text_at(x)} UTC" if self.model.timed else f"Image {self.text_at(x)}"

    def nearest(self, x):
        """Of the images at the frequency on screen, in the time shown."""
        track = self.model.track_on_screen()
        places = self.model.places_in(track) if track is not None else ()
        if not len(places):
            return None
        return track, places.start + int(np.argmin(np.abs(track.x[places.start : places.stop] - x)))

    def on_screen(self):
        track = self.model.track_on_screen()
        at = None if track is None else self.model.place_on(track)
        return None if at is None else (track, at)

    def x_of(self, place):
        track, at = place
        return float(track.x[at])

    def text_of(self, place):
        return self.text_at(self.x_of(place))

    def point_of(self, curve, place):
        if not len(curve.positions):
            return None
        off = np.abs(curve.positions - self.x_of(place))
        near = np.flatnonzero(off < off.min() + 1e-3)  # (of an image and its map in K: the one that has a value)
        return int(near[np.argmax(np.isfinite(curve.values[near]))])

    def go_to(self, place):
        track, at = place
        self.model.go_to(int(track.places[at]))

    def _clicked(self, x, point):
        if point is not None:
            curve, at = point
            self.model.go_to(int(curve.places[at]))
        else:
            super()._clicked(x, None)

    def _drag(self, x):
        """The mark goes along with the mouse, and the image on screen as soon
        as there is a picture of it."""
        place = self.nearest(x)
        if place is not None:
            self.mark(place)
            track, at = place
            self.model.scrub(int(track.places[at]))


class FrequencyAxis(Axis):
    """The frequencies of the images of the time on screen, or those of the
    channels of the cube there: a place is the number of one of them. The
    channels can be ``of_light``, too, or of the velocities of a line."""

    def __init__(self, page, plot, of_light=False):
        super().__init__(page, plot)
        self.logarithmic, self.of_light = True, of_light
        self.time_drawn = None  # that of the images the plot was drawn of (time_shown)

    @property
    def unit(self):
        """What the ``frequencies`` are in: "MHz", or "Å", "km/s"."""
        return self.model.subject.channels_in.replace("Hz", "MHz") if self.channels else "MHz"

    def name(self):
        name, apart = f"{CHANNELS_HAVE[self.unit][0]} ({self.unit})", self.model.subject.one_channel_in
        return f"{name}, of one channel in {apart}" if self.channels and apart > 1 else name

    def when(self, dated=False):
        """The time that is on screen, which the values are of; "" where the
        images have none."""
        track, model = self.model.track_on_screen(), self.model
        at = model.place_on(track) if track is not None and model.timed else None
        return "" if at is None else f"{self.page.time_text(track.x[at], dated)} UTC"

    def name_on_screen(self):
        """The same with that time, for the plot there, and at how many of the
        frequencies there is an image of it."""
        when = self.when()
        there = self.images() >= 0 if when and not self.channels else np.ones(1, bool)
        some = "" if there.all() else f" · {np.count_nonzero(there)} of {len(there)} frequencies"
        return f"{self.name()} · at {when}{some}" if when else self.name()

    def count(self):
        """How many images those of the time on screen are."""
        return 1 if self.channels else int(np.count_nonzero(self.images() >= 0))

    def said_when(self):
        """Of which time the values are, for a file's head."""
        return self.when(dated=True) or "images without times"

    @property
    def channels(self):
        """(which plane it is, Hz, or whatever they have) of each channel of
        the cube on screen, if the frequencies are those."""
        several, subject = self.model.several_frequencies, self.model.subject
        return () if several or subject.channels_in != "Hz" and not self.of_light else subject.channels

    @property
    def tracks(self):
        return [track for track in self.model.chosen if track.frequency is not None]

    @property
    def frequencies(self):
        """In ``unit``, lowest first."""
        values = [value for _plane, value in self.channels] or [track.frequency for track in self.tracks]
        return np.array(values) / (1e6 if self.unit == "MHz" else 1)

    @property
    def names(self):
        """Of the frequencies: "110.74 MHz"."""
        return names_of_channels(self.channels, self.unit) if self.channels else [track.name for track in self.tracks]

    def places(self, frequencies):
        """Where they are on the axis."""
        return np.log10(frequencies) if self.logarithmic else frequencies

    def images(self):
        """The image at the time on screen for each of the frequencies, -1
        where there is none."""
        model, tracks, unit = self.model, self.tracks, self.model.unit_of()
        spectrum = model.series.spectrum(model.on_screen) if model.on_screen is not None else ()
        found = {model.series.frequency_of(place): place for place in spectrum}
        return np.array([
            model.shown_for(track, found[track.frequency], unit) if track.frequency in found else -1 for track in tracks
        ], int)

    def values(self, of_plane):
        """Those of the images of the time on screen: ``of_plane(plane)`` gives
        the values of all images, in that plane of theirs or (None) in the one
        shown."""
        if self.channels:
            at = self.model.on_screen
            return np.array([np.nan if at is None else of_plane(plane)[at] for plane, _value in self.channels])
        images = self.images()
        return np.where(images >= 0, of_plane(None)[images], np.nan)

    def time_shown(self):
        """What stands for the images of the time on screen."""
        if self.channels:
            return self.model.on_screen
        return None if self.model.series is None or not self.tracks else tuple(self.images().tolist())

    def nearest(self, x):
        places = self.places(self.frequencies)
        return int(np.argmin(np.abs(places - x))) if len(places) else None

    def on_screen(self):
        model = self.model
        if model.on_screen is None:
            return None
        if self.channels:
            return model.subject.channel
        frequency = model.series.frequency_of(model.on_screen)
        return next((at for at, track in enumerate(self.tracks) if track.frequency == frequency), None)

    def x_of(self, place):
        return float(self.places(self.frequencies)[place])

    def text_of(self, place):
        return self.names[place]

    def point_of(self, _curve, place):
        return place

    def go_to(self, place):
        """The image at that frequency, of the time on screen."""
        if self.channels:
            self.model.go_to_plane(self.channels[place][0])
        else:
            image = self.images()[place]
            if image >= 0:
                self.model.go_to(int(image))

    def _clicked(self, x, point):
        place = point[1] if point is not None else self.nearest(x)
        if place is not None:
            self.go_to(place)
        self.mark_on_screen()  # (it goes back, if that image does not come)
