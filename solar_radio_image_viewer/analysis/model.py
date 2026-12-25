"""
What the pages of the Time series window show: the images of the pane the user
works in, followed as it changes, with the frequency and the time range chosen
here, and what is known of each image.
"""

import logging
import os
import threading
from typing import NamedTuple, Optional

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QObject, QSettings, QTimer, pyqtSignal

from ..core.light_curve import spread
from ..core.timeline import Line, frequency_names
from ..processing.image_meta import file_signature, flux_scale
from ..processing.series import QUANTITIES, measure_series
from ..tools.roi_stats import RegionMark
from ..ui.busy import is_busy
from ..ui.styles import CURVE_COLORS_LIGHT, theme_manager
from .beside import look_beside
from .measuring import Job, Measurer
from .subject import Subject, Subjects

logger = logging.getLogger(__name__)

LOOK_MS = 60  # from a change in the pane to looking at it: several often come at once
AGAIN_MS = 300  # and from images that pass by to measuring again
NOT_MOVED = "Not moved with the Sun: "  # the engine's note, before its reason
MJD_1970 = 40587 * 86400.0  # seconds: the plots' times are MJD seconds
NAMED = 12  # images named in a tooltip, at most
FOLLOW_SUN = "timeSeries/followSun", True


class Track(NamedTuple):
    """The images at one frequency, in time."""

    frequency: Optional[float]  # Hz; None: of images without one
    name: str  # "110.74 MHz"
    places: np.ndarray  # in the series
    x: np.ndarray  # MJD seconds, or without times the images' numbers, from 1
    gaps: tuple  # the places in ``x`` after which images are missing


def _between(track, part):
    """Where in ``track`` the images of ``part`` of the axis are, a range:
    (from, to), or None for all of it."""
    if part is None:
        return range(len(track.x))
    low, high = part
    return range(int(np.searchsorted(track.x, low, "left")), int(np.searchsorted(track.x, high, "right")))


class Model(QObject):
    """One for the window. ``series`` is None until the headers of the images
    are read; an image is meant by its place in it."""

    renewed = pyqtSignal()  # what there is to show, or how much of it, is another
    grown = pyqtSignal()  # more of it is known
    moved = pyqtSignal()  # another image is on screen

    _placed = pyqtSignal(object, object)  # (a Drawn, its RegionSpec in the image's own pixels), from a thread
    _looked_beside = pyqtSignal(object, object)  # (a folder, the Beside it is one of or None), from a thread

    def __init__(self, viewer, parent=None):
        super().__init__(parent)
        self._viewer = viewer
        self.pane = None
        self.subject = Subject(why="none")
        self.tracks = ()  # of all frequencies
        self.timed = False  # whether the images have times
        self.frequency = None  # the one chosen (Hz); None: all
        self.part = None  # (from, to) on the plots' axis, of the images chosen; None: all
        self.folder = ""  # that all of them are in
        self.beside = None  # the folders of other frequencies there are (a Beside)
        self.with_beside = False  # whether their images are measured, too
        self.on_screen = None  # the image on the pane's screen
        self.stopped = False  # the user has stopped the measuring
        self._unread = False  # and that while the headers of the images were read
        self.follow = QSettings("SolarViewer", "SolarViewer").value(*FOLLOW_SUN, type=bool)
        self._channels_wanted = None  # (want_channels)
        self._asked = ()  # the images whose headers were asked for last
        self._beside_of = ""  # the folder that was looked beside
        self._subjects = Subjects()
        # Drawn on a copy in other coordinates -> its RegionSpec in the image
        # itself; None: not found yet, False: there is none
        self._specs = {}
        self._going = None  # the image to go to once the window is free
        self.measurer = Measurer(self)
        self.measurer.read.connect(self._take_series)
        self.measurer.grown.connect(self.grown)
        self._placed.connect(self._take_placed)
        self._looked_beside.connect(self._take_beside)
        self._look_soon = QTimer(self, singleShot=True, interval=LOOK_MS)
        self._look_soon.timeout.connect(self._look)
        self._measure_soon = QTimer(self, singleShot=True, interval=AGAIN_MS)
        self._measure_soon.timeout.connect(self.measure)
        self._go_soon = QTimer(self, singleShot=True, interval=50)
        self._go_soon.timeout.connect(self._go)
        viewer.pane_changed.connect(self._look_soon.start)
        self._look()

    # ------------------------------------------------------- the pane
    def _look(self):
        """Take what there is to measure from the pane the user works in."""
        pane = self._viewer.tab_widget.currentWidget()
        if pane is not None and (is_busy() or pane.passing is not None or pane._converting is not None):
            self._look_soon.start()  # (half of it may be there)
            return
        if pane is not self.pane:
            self._join(pane)
        before, self.subject = self.subject, self._subjects.of(pane)
        if self.subject != before:
            # (images written since are for the user to go on with, too)
            self.stopped = self.stopped and set(before.files) < set(self.subject.files)
            if self.subject.files != before.files or self.subject.written != before.written:
                self._look_beside()
                files = self._files
                if not set(files) & set(self.measurer.paths):
                    self.tracks, self.part, self.on_screen = (), None, None
                if files != self._asked or self.subject.written != before.written:
                    self._read()
            else:
                self.measure()
            self.renewed.emit()
        self._mark()

    def _join(self, pane):
        """Follow ``pane`` from now on, and no longer the one before."""
        self.leave()
        self.pane = pane
        if pane is not None:
            pane.content_changed.connect(self._look_soon.start)
            pane.page.player.moved.connect(self._images_move)
            self._player = pane.page.player

    def leave(self):
        """Follow no pane."""
        pane, self.pane = self.pane, None
        if pane is not None and not sip.isdeleted(pane):
            pane.region_marks = None
            if hasattr(pane, "_region_layer"):
                pane._region_layer.update()
            pane.content_changed.disconnect(self._look_soon.start)
            if not sip.isdeleted(self._player):
                self._player.moved.disconnect(self._images_move)

    @property
    def _files(self):
        """The images there are to measure."""
        if not self.with_beside:
            return self.subject.files
        return tuple(sorted({*self.subject.files, *self.beside.files}))

    def _read(self):
        """Read the headers of the images: ``_take_series`` when they are."""
        self.measurer.close()
        self._asked, self._unread = self._files, False
        if self._asked:
            self.measurer.look_at(self._asked)

    # ------------------------------------------ the folders of other frequencies
    def _look_beside(self):
        """Find out whether there are such folders beside that of the images,
        and what is in them."""
        files = self.subject.files
        folder = self._beside_of = os.path.dirname(os.path.abspath(files[0])) if files else ""
        if self.beside is not None and folder not in self.beside.folders:
            self.beside, self.with_beside = None, False
        if files:
            threading.Thread(
                target=self._list_beside, args=(folder, self.pane._file_filter_pattern), name="time-series", daemon=True
            ).start()

    def _list_beside(self, folder, pattern):
        """On a thread."""
        found = look_beside(folder, pattern)
        if not sip.isdeleted(self):
            self._looked_beside.emit(folder, found)

    def _take_beside(self, folder, found):
        if folder != self._beside_of or found == self.beside:
            return
        self.beside, self.with_beside = found, self.with_beside and found is not None
        if self._files != self._asked:
            self._read()
        self.renewed.emit()

    def take_beside(self):
        """Measure the images in the folders of the other frequencies, too."""
        self.with_beside, self.frequency, self.stopped = True, None, False
        self._read()
        self.renewed.emit()

    def _take_series(self):
        """The headers of the images are read."""
        series = self.measurer.series
        frequencies = series.frequencies or (None,)
        if series.frequencies and any(series.frequency_of(place) is None for place in range(len(series))):
            frequencies = (*frequencies, None)
        lines = [(frequency, Line.of_series(series, frequency)) for frequency in frequencies]
        lines = [(frequency, line) for frequency, line in lines if line.steps]
        self.timed = any(line.times is not None for _frequency, line in lines)
        names = dict(zip(series.frequencies, frequency_names(series.frequencies)))
        self.tracks = tuple(
            Track(
                frequency, names.get(frequency, "No frequency"), line.indices,
                line.times + MJD_1970 if self.timed else np.arange(1.0, len(line.steps) + 1), tuple(line.gaps),
            )
            for frequency, line in lines
            if line.times is not None or not self.timed
        )
        if self.frequency not in [track.frequency for track in self.tracks]:
            self.frequency = None
        if self.part is not None and not any(len(self.places_in(track)) for track in self.tracks):
            self.part = None
        self.folder = os.path.commonpath([os.path.abspath(one) for one in set(map(os.path.dirname, self.measurer.paths))])
        self.on_screen = self._place_on_screen()
        self.measure()
        self.renewed.emit()

    @property
    def series(self):
        return self.measurer.series if self.tracks else None

    # ------------------------------------------------------ what is chosen
    @property
    def chosen(self):
        """The tracks of the frequency chosen, or of all."""
        return tuple(track for track in self.tracks if self.frequency in (None, track.frequency))

    @property
    def whole(self):
        """(from, to) of all images on the plots' axis."""
        ends = [track.x[[0, -1]] for track in self.tracks]
        return (min(low for low, _high in ends), max(high for _low, high in ends)) if ends else (0.0, 1.0)

    def places_in(self, track):
        """Where in ``track`` the images of the part chosen are: a range."""
        return _between(track, self.part)

    @property
    def count(self):
        """How many images are chosen."""
        return sum(len(self.places_in(track)) for track in self.chosen)

    @property
    def facts(self):
        """What the images chosen are, besides when they were taken: (at which
        frequency, the rest), "110.74 MHz" and "Stokes I". Of cubes the plane
        is among the rest, and of planes with a frequency each the first is ""."""
        names, plane, rest = [track.name for track in self.chosen], self.subject.plane, self.subject.settings.stokes
        rest = " · ".join(filter(None, [plane.label, f"Stokes {rest}"]))
        if len(names) > 1:
            return f"{len(names)} frequencies, {names[0]} to {names[-1]}", rest
        return "" if plane.name and plane.frequency else names[0], rest

    def choose_frequency(self, frequency):
        """Only the images at ``frequency`` (Hz); None: all."""
        if frequency != self.frequency:
            self.frequency = frequency
            if not self.count:
                self.part = None  # (it has none at those times)
            self._chosen_anew()

    def choose_part(self, part):
        """Only the images from one time to another; None: all. False, and
        nothing changes, where there are none."""
        if part is not None:
            low, high = max(part[0], self.whole[0]), min(part[1], self.whole[1])
            part = (low, high) if (low, high) != self.whole else None
        if not any(_between(track, part) for track in self.chosen):
            return False
        if part != self.part:
            self.part = part
            self._chosen_anew()
        return True

    def choose_follow(self, on):
        """Whether the regions follow the Sun."""
        if on != self.follow:
            self.follow = on
            QSettings("SolarViewer", "SolarViewer").setValue(FOLLOW_SUN[0], on)
            self._chosen_anew()

    def why_not_follow(self):
        """Why the regions cannot follow the Sun through these images, or ""."""
        for table in map(self.table, self.subject.regions if self.follow else ()):
            for note, count in list(table.said.items()) if table is not None else ():
                if note.startswith(NOT_MOVED) and count == np.count_nonzero(table.done):
                    return f"The regions stay at the same pixels: {note[len(NOT_MOVED):]}"
        return ""

    def _chosen_anew(self):
        self.stopped = False
        self._measure_soon.start()
        self.renewed.emit()

    def want_channels(self, how):
        """All channels of a cube are measured too, while there is a spectrum
        of them to look at: ``how`` is "on screen" for those of the image on
        screen, "mean" for those of all images chosen, None for none."""
        if how != self._channels_wanted:
            self._channels_wanted = how
            self.measure()

    # -------------------------------------------------------- the numbers
    def job(self, region, plane=None):
        """What is measured for ``region`` (a Region; None: the whole image)
        in the ``plane`` of that number, or in the one shown; None while it is
        not known where it is in the files."""
        settings = self.subject.settings
        if plane is not None:
            settings = settings._replace(plane=plane)
        if region is None:
            return Job(settings)
        drawn = region.drawn
        spec = drawn.spec if drawn.copy is None else self._specs.get(drawn)
        return Job(settings, spec, drawn.image if self.follow else None) if spec else None

    def table(self, region, plane=None):
        """The Table of ``region`` in the images of ``series``, or None."""
        job = self.job(region, plane) if self.series is not None else None
        return self.measurer.table(job) if job else None

    def values(self, region, quantity, plane=None):
        """(``quantity`` of ``region`` in each image, its unit): in the unit
        most images have, without the others."""
        table = self.table(region, plane)
        if table is None:
            return np.full(len(self.measurer.paths), np.nan), ""
        values, unit = table.values[quantity], table.unit
        if len(table.common) > 1:
            values = np.where(table.units == unit, values, np.nan)
        measure = QUANTITIES[quantity].unit
        if self.subject.unit == "k" and flux_scale(unit) == "jy" and measure(unit) == unit:
            # (the pane shows K: a beam's K per Jy, from the highest value in both)
            with np.errstate(divide="ignore", invalid="ignore"):
                values, unit = values * (table.values["tb"] / table.values["max"]), "K"
        return values, measure(unit)

    def measure(self):
        """Find what is not known yet of the images chosen (or only tell how
        much that is, while the user has stopped it)."""
        if self.series is None or self.measurer.reading:
            return
        if not self.stopped and (is_busy() or self._player.playing or self.pane.passing is not None):
            self._measure_soon.start()
            return
        for region in self.subject.regions:
            if region.drawn.copy is not None and region.drawn not in self._specs:
                self._specs[region.drawn] = None
                threading.Thread(
                    target=self._place, args=(region.drawn, self.subject.settings), name="time-series", daemon=True
                ).start()
        regions = [None, *(region for region in self.subject.regions if self.job(region))]
        order, shown = self._order(), self.subject.settings.plane
        parts = [([self.job(region) for region in regions], order)]
        if self._channels_wanted is not None:
            if self._channels_wanted == "on screen":
                order = np.array([] if self.on_screen is None else [self.on_screen], int)
            parts += [
                ([self.job(region, plane) for region in regions], order)
                for plane, _hz in self.subject.channels if plane != shown
            ]
        self.measurer.measure(*parts, begin=not self.stopped)
        self.grown.emit()

    def name_of(self, place):
        """The file of the image at ``place``, from the folder of all of them."""
        return os.path.relpath(self.series.frames[place].path, self.folder)

    @property
    def placing(self):
        """The regions whose place in the images themselves is being found."""
        return [region for region in self.subject.regions if self._specs.get(region.drawn, "") is None]

    def lacks(self, quantity):
        """Whether ``quantity`` is known of none of the images chosen, though
        all of them are measured."""
        tables = [self.table(region) for region in (None, *self.subject.regions)]
        wanted = self.wanted
        return tables[0].done[wanted].all() and not any(
            np.isfinite(table.values[quantity][wanted]).any() for table in tables if table is not None
        )

    def unmeasured(self):
        """What to say of the images chosen that could not be measured, and
        which they are and why; two empty texts if there is none."""
        if self.series is None:
            return "", ""
        lost = [region.name for region in self.subject.regions if self._specs.get(region.drawn) is False]
        errors, frames = self.table(None).errors, self.series.frames
        chosen = self.wanted if errors else ()
        why = {place: text for place, text in list(errors.items()) if chosen[place]}
        why.update((place, frame.error) for place, frame in enumerate(frames) if frame.error)
        said = [f"{os.path.basename(frames[place].path)}: {text}" for place, text in sorted(why.items())]
        texts = [f"{len(said):,} image{'' if len(said) == 1 else 's'} could not be measured"] if said else []
        texts += [f"{name} cannot be placed in the images' own pixels" for name in lost]
        if len(said) > NAMED:
            said[NAMED:] = [f"and {len(said) - NAMED:,} more"]
        return " · ".join(texts), "\n".join(said)

    @property
    def wanted(self):
        """Whether each image of ``series`` is one of those chosen."""
        wanted = np.zeros(len(self.series), bool)
        for track in self.chosen:
            places = self.places_in(track)
            wanted[track.places[places.start : places.stop]] = True
        return wanted

    def _order(self):
        """The images chosen, the ones on screen first, then some spread over
        the whole of them, then those between."""
        wanted = self.wanted
        order = np.array(self.series.times(), int)
        order = order[wanted[order]]
        order = order[spread(len(order))] if len(order) else order
        if self.on_screen is not None:
            first = np.isin(order, self.series.spectrum(self.on_screen))
            order = np.concatenate([order[first], order[~first]])
        return order

    def stop(self):
        """Find nothing more for now: the user has what is needed."""
        self.stopped, self._unread = True, self.measurer.reading
        self.measurer.close()
        self.grown.emit()

    def go_on(self):
        self.stopped = False
        if self._unread:
            self._read()
            self.grown.emit()
        else:
            self.measure()

    def _place(self, drawn, settings):
        """On a thread: where a region drawn on a copy of an image in other
        coordinates is in the image itself."""
        path, signature = drawn.copy
        spec = None
        try:
            rows = measure_series([drawn.image], settings, [drawn.spec], ["max"], reference=path, follow_sun=True)["rows"]
            if file_signature(path) == signature and "Not moved" not in rows[0].note and rows[0].placed:
                spec = rows[0].placed[0]
        except Exception:
            logger.exception("A region could not be placed in the image")
        if not sip.isdeleted(self):
            self._placed.emit(drawn, spec)

    def _take_placed(self, drawn, spec):
        self._specs[drawn] = spec or False
        if spec is None and file_signature(drawn.copy[0]) != drawn.copy[1]:
            # Another image has taken the place of the one it was drawn on
            for region in self.subject.regions:
                if region.drawn == drawn:
                    self._subjects.forget(self.pane, region.key)
                    self._look_soon.start()
            return
        self.measure()
        self.renewed.emit()

    # ------------------------------------------------ the regions on the image
    @staticmethod
    def look_of(region, on_white=False):
        """(colour, whether it is dashed) of the region's curve in the theme,
        or ``on_white``: beyond as many as there are colours, they come again,
        dashed."""
        colours = CURVE_COLORS_LIGHT if on_white else theme_manager.palette["curve_colors"]
        turn, colour = divmod(region.colour, len(colours))
        return colours[colour], turn % 2 == 1

    def mark_regions(self):
        """The regions on the image have the colours and the names of their
        curves; where a region has moved with the Sun, that is shown too."""
        pane, marks = self.pane, {}
        if pane is None or sip.isdeleted(pane) or not hasattr(pane, "_region_layer"):
            return
        own = {region.key: region for region in pane.regions}
        for region in self.subject.regions:
            placed = None
            table = self.table(region) if self.on_screen is not None and pane.converted_to()[0] is None else None
            if table is not None and region.key in own:
                *corners, angle = table.placed[self.on_screen].tolist()
                if np.abs(np.subtract(corners, own[region.key].corners)).max() > 0.5:  # (not for NaN: not measured yet)
                    placed = tuple(corners), angle
            marks[region.key] = RegionMark(self.look_of(region)[0], region.name, placed)
        if marks != (pane.region_marks or {}):
            pane.region_marks = marks
            pane._region_layer.update()

    # ------------------------------------------------ the image on screen
    def _images_move(self, _pane):
        """Another image is on screen; while images pass by, the processes
        make pictures of them."""
        if self.measurer.measuring:
            self.measurer.rest()
            self._measure_soon.start()
        self._mark()

    def _place_on_screen(self):
        """Which of the images measured is on screen, or None."""
        if self.pane is None or self.series is None or self.pane.current_image_data is None:
            return None
        return self.series.index_of(self.pane.image_on_screen()[0])

    def _mark(self):
        """Another image may be on screen."""
        place = self._place_on_screen()
        if place != self.on_screen:
            self.on_screen = place
            if self._channels_wanted == "on screen" and self.subject.channels:
                self._measure_soon.start()
            self.moved.emit()

    def place_on(self, track):
        """Where in ``track`` the image on screen is, or the one there at its
        time; None if there is none."""
        if self.on_screen is None:
            return None
        for place in (self.on_screen, *self.series.spectrum(self.on_screen)):
            at = np.flatnonzero(track.places == place)
            if len(at):
                return int(at[0])
        return None

    def track_on_screen(self):
        """The track the image on screen is on: along it the keys and the
        mark go. The first, if it is on none."""
        frequency = None if self.on_screen is None else self.series.frequency_of(self.on_screen)
        return next((track for track in self.chosen if track.frequency == frequency), next(iter(self.chosen), None))

    def go_to(self, place):
        """Have the pane show the image at ``place``."""
        self._going = place
        self._go()

    def _go(self):
        place, pane = self._going, self.pane
        if place is None or pane is None or self.series is None:
            return
        if is_busy() or self._player.going_over:
            self._go_soon.start()
            return
        self._going = None
        path = self.series.frames[place].path
        if pane.place_in_list(path) >= 0 or not self.with_beside:
            self._player.let_go(pane, path)  # (the mark, if it is dragged)
            return
        folder = os.path.dirname(path)
        images = [image for image in self.beside.files if os.path.dirname(image) == folder]
        pane.open_in_folder(folder, images, images.index(path))

    def go_to_plane(self, plane):
        """Have the pane show that plane of its cube."""
        if not is_busy() and not self._player.going_over:
            self.pane.go_to_plane(plane)

    def scrub(self, place):
        """The mark is dragged to the image at ``place``: it is on screen as
        soon as there is a picture of it."""
        self._going = None
        self._player.scrub(self.pane, self.series.frames[place].path)

    def step(self, way):
        """The next image in time (1), or the one before (-1)."""
        if self.pane is not None and self.series is not None:
            self._player.step_along(self.pane, way)

    def go_to_end(self, last):
        """The first image of the time range shown, or the last."""
        track = self.track_on_screen()
        places = self.places_in(track) if track is not None else ()
        if places:
            self.go_to(int(track.places[places[-1 if last else 0]]))

    def step_frequency(self, way):
        """The image of the same time at the next frequency, up or down; of
        a cube the next channel."""
        if self.pane is None or self.series is None:
            return
        if self.subject.channels and len(self.tracks) < 2:
            at = self.subject.channel + way
            if 0 <= at < len(self.subject.channels):
                self.go_to_plane(self.subject.channels[at][0])
        elif not self.with_beside:
            self.pane.timeline.step_frequency(way)
        elif self.on_screen is not None:
            order = self.series.spectrum(self.on_screen)
            at = order.index(self.on_screen) + way
            if 0 <= at < len(order):
                self.go_to(order[at])

    def play(self):
        """Play the images one after another, or stop."""
        if self.pane is not None and self.series is not None:
            self._player.toggle()

    def close(self):
        """The window closes."""
        self.leave()
        self.measurer.close()
        for timer in (self._look_soon, self._measure_soon, self._go_soon):
            timer.stop()
        self._viewer.pane_changed.disconnect(self._look_soon.start)
