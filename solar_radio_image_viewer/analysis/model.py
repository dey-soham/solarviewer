"""
What the pages of Light curves and spectra show: the images of the pane the user
works in, followed as it changes, with the frequency and the time range chosen
here, and what is known of each image.
"""

import logging
import os
import threading
from collections import Counter
from typing import NamedTuple, Optional

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QObject, QSettings, QTimer, pyqtSignal

from ..core.light_curve import spread, standing_out
from ..core.timeline import Line, frequency_names
from ..processing.image_meta import file_signature, flux_scale, unit_of_most
from ..processing.series import QUANTITIES, SOURCE_QUANTITIES, cut_series, measure_series, pixel_sizes, read_frame
from ..processing.temp_files import session_folder
from ..tools.roi_stats import RegionMark
from ..ui.busy import is_busy
from ..ui.product_names import product_words
from ..ui.styles import palette_for, theme_manager
from ..utils.saved_settings import saved
from .beside import look_beside
from .measuring import LINE, NOT_MOVED, NUMBERS, OFF, SOURCE, Job, Measurer, images, tell
from .subject import Subject, Subjects

logger = logging.getLogger(__name__)

LOOK_MS = 60  # from a change in the pane to looking at it: several often come at once
AGAIN_MS = 300  # and from images that pass by to measuring again
MJD_1970 = 40587 * 86400.0  # seconds: the plots' times are MJD seconds
NAMED = 12  # images named in a tooltip, at most
FOLLOW_SUN = "timeSeries/followSun", True
UNITS = {name: quantity.unit for name, quantity in (*QUANTITIES.items(), *SOURCE_QUANTITIES.items())}
THE_LINE = "the line"  # what it is called among the regions


class Track(NamedTuple):
    """The images at one frequency, in time."""

    frequency: Optional[float]  # Hz; None: of images without one
    name: str  # "110.74 MHz"
    places: np.ndarray  # in the series
    x: np.ndarray  # MJD seconds, or without times the images' numbers, from 1
    gaps: tuple  # the places in ``x`` after which images are missing

    @property
    def missing_after(self):
        """Whether images are missing between each of them and the next."""
        missing = np.zeros(max(0, len(self.x) - 1), bool)
        missing[list(self.gaps)] = True
        return missing

    def one_a_time(self, known):
        """The same with one image of each time, for a map, whose cells go from
        one time to the next: of an image and its map in K saved beside it,
        say, the first that is ``known`` (a bool for each), if any is."""
        of_time = np.cumsum(np.diff(self.x, prepend=-np.inf) >= 1e-3) - 1  # (as the series counts them)
        if of_time[-1] + 1 == len(of_time):
            return self
        order = np.lexsort((~known, of_time))
        first = order[np.flatnonzero(np.diff(of_time[order], prepend=-1))]
        return self._replace(places=self.places[first], x=self.x[first], gaps=tuple(of_time[list(self.gaps)].tolist()))


def _pixels(grid):
    """"192 × 192 pixels of 99.4″", of a Frame.grid."""
    sizes = pixel_sizes(grid)
    return f"{grid[0]:,} × {grid[1]:,} pixels" + (f" of {max(sizes):.4g}″" if sizes else "")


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
        self.viewer = viewer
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
        self.divided = False  # what the pages show is over its median
        self.without_broken = False  # images that stand out of all others do not count for means and fits
        self._unread = False  # and that while the headers of the images were read
        self.follow = saved(*FOLLOW_SUN)
        self.finds = NUMBERS  # what the page on screen shows, of measuring.NUMBERS, SOURCE and LINE
        self._of_one_time = False  # and whether it is of the time on screen alone
        self._channels_wanted = None  # (want)
        self._asked = (), 0  # the images whose headers were asked for last (_wanted_files)
        self._beside_of = ""  # the folder that was looked beside
        self._subjects = Subjects()
        # Drawn on a copy in other coordinates -> its RegionSpec (or points) in
        # the image itself; None: not found yet, False: there is none
        self._specs = {}
        self._grids = {}  # an image of another folder that something was drawn on -> its grid, None if it is not known
        self._going = None  # the image to go to once the window is free
        self.measurer = Measurer(self)
        self.measurer.read.connect(self._take_series)
        self.measurer.grown.connect(self.grown)
        self._placed.connect(self._take_placed)
        self._looked_beside.connect(self._take_beside)
        self._look_soon = QTimer(self, singleShot=True, interval=LOOK_MS)
        self._look_soon.timeout.connect(self.look)
        self._measure_soon = QTimer(self, singleShot=True, interval=AGAIN_MS)
        self._measure_soon.timeout.connect(self.measure)
        self._go_soon = QTimer(self, singleShot=True, interval=50)
        self._go_soon.timeout.connect(self._go)
        viewer.pane_changed.connect(self._look_soon.start)
        self.look()

    # ------------------------------------------------------- the pane
    def look(self):
        """Take what there is to measure from the pane the user works in."""
        pane = self.viewer.tab_widget.currentWidget()
        if pane is not None and (is_busy() or pane.passing is not None or pane._converting is not None):
            self._look_soon.start()  # (half of it may be there)
            return
        joined = pane is not self.pane
        if joined:
            self._join(pane)
        before, self.subject = self.subject, self._subjects.of(pane)
        if self.subject != before or joined:
            # (images written since are for the user to go on with, too)
            self.stopped = self.stopped and set(before.files) < set(self.subject.files)
            files = self.subject.files, self.subject.planes
            if files != (before.files, before.planes) or self.subject.written != before.written:
                self._look_beside()
                if not set(self._files) & set(self.measurer.paths) or self.measurer.of_cube != bool(self.subject.planes):
                    self.tracks, self.part, self.on_screen = (), None, None
                if self._wanted_files != self._asked or self.subject.written != before.written:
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
        """The images there are to measure, or the cube whose planes are."""
        if not self.with_beside:
            return self.subject.files
        return tuple(sorted({*self.subject.files, *self.beside.files}))

    @property
    def _wanted_files(self):
        """What stands for the images: (their files, how many planes)."""
        return self._files, self.subject.planes

    def _read(self):
        """Read the headers of the images: ``_take_series`` when they are."""
        self.measurer.close()
        self._asked, self._unread = self._wanted_files, False
        if self._files:
            self.measurer.look_at(self._files, self.pane.planes() if self.subject.planes else None)

    # ------------------------------------------ the folders of other frequencies
    def _look_beside(self):
        """Find out whether there are such folders beside that of the images,
        and what is in them."""
        files = self.subject.files if not self.subject.planes else ()  # (what times a cube there has is not known)
        folder = self._beside_of = os.path.dirname(os.path.abspath(files[0])) if files else ""
        if self.beside is not None and folder not in self.beside.folders:
            self.beside, self.with_beside = None, False
        if files:
            threading.Thread(
                target=self._list_beside, args=(folder, self.pane._file_filter_pattern), name="time-series", daemon=True
            ).start()

    def _list_beside(self, folder, pattern):
        """On a thread."""
        tell(self, "_looked_beside", folder, look_beside(folder, pattern))

    def _take_beside(self, folder, found):
        if folder != self._beside_of or found == self.beside:
            return
        self.beside, self.with_beside = found, self.with_beside and found is not None
        if self._wanted_files != self._asked:
            self._read()
        self.renewed.emit()

    def take_beside(self):
        """Measure the images in the folders of the other frequencies, too."""
        self.with_beside, self.frequency, self.stopped = True, None, False
        self._read()
        self.renewed.emit()

    def said_beside(self):
        """What it takes to measure those, too: "9,984 images, about 40 s"."""
        return self.measurer.said_of(len({*self.subject.files, *self.beside.files}))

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
        self._grids = {}
        self.folder = os.path.commonpath([os.path.abspath(one) for one in set(map(os.path.dirname, self.measurer.paths))])
        self.on_screen = self._place_on_screen()
        self.renewed.emit()  # (first: a page may have nothing to show of these images)
        self.measure()

    @property
    def series(self):
        return self.measurer.series if self.tracks else None

    @property
    def several_frequencies(self):
        """Whether the images have them, not only the channels of each."""
        return sum(track.frequency is not None for track in self.tracks) > 1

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
        frequency, the rest), "110.74 MHz" and "Stokes I" or "V/I". Of cubes the plane
        is among the rest, and of one with channels the first is ""."""
        return self.facts_of(self.chosen)

    def facts_of(self, tracks):
        """The same of the images on ``tracks``."""
        known, plane, rest = [track.name for track in tracks if track.frequency is not None], self.subject.plane, self.subject.settings.stokes
        rest = " · ".join(filter(None, [plane and plane.label, product_words(rest)]))
        if len(tracks) > 1:
            said = f"{len(known)} frequencies, {known[0]} to {known[-1]}" if len(known) > 1 else known[0]
            return said + ", and images without one" * (len(known) < len(tracks)), rest
        return "" if self.subject.channels else tracks[0].name, rest

    def images_of(self, track):
        """Which images are on ``track``: (their folder, or the cube they are
        in; the plane of each)."""
        path = self.series.frames[track.places[0]].path
        return path if self.measurer.of_cube else os.path.dirname(path), self.subject.settings.plane

    @property
    def title(self):
        """What the images are called together: their folder, or their cube."""
        return os.path.basename(self.measurer.paths[0].rstrip("/") if self.measurer.of_cube else self.folder)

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

    def _turns_along(self, path):
        """Whether the image ``path`` is one of several that go along with the
        Sun's rotation themselves: what was drawn on it is not moved with the Sun."""
        place = self.series.index_of(path) if self.series is not None and path else None
        return place is not None and self.series.turns_along(place)

    def why_not_follow(self, drawn=None):
        """Why the regions, or the line, cannot follow the Sun through these
        images, or ""; of one of them alone, that was ``drawn`` (a Drawn)."""
        if not self.follow:
            return ""
        if drawn is not None:
            on = [drawn.image]
        elif self.finds == LINE:
            on = [self.subject.line.drawn.image] if self.subject.line is not None else []
        else:
            on = [region.drawn.image for region in self.subject.regions]
        if not on and self.pane is not None:
            on = [self.pane.source_path()]
        if on and all(map(self._turns_along, on)):
            return "These images follow the Sun's rotation themselves: at the same pixels it is the same place on the Sun"
        for name, table in self.tables():
            for note, count in list(table.said.items()):
                if note.startswith(NOT_MOVED) and count == np.count_nonzero(table.done):
                    what = "The line stays" if name == THE_LINE else "The regions stay"
                    return f"{what} at the same pixels: {note[len(NOT_MOVED):]}"
        return ""

    def _chosen_anew(self):
        self.stopped = False
        self._measure_soon.start()
        self.renewed.emit()

    def want(self, finds, channels=None, of_one_time=False):
        """The page on screen shows what a job ``finds``, in the images chosen
        or, ``of_one_time``, in those of the time on screen, which are measured
        then, too, where they are not chosen. All channels of a cube are measured
        while there is a spectrum of them to look at: ``channels`` is "on screen"
        for those of the image on screen, "mean" for those of all images chosen,
        None for none."""
        if (finds, channels, of_one_time) != (self.finds, self._channels_wanted, self._of_one_time):
            self.finds, self._channels_wanted, self._of_one_time = finds, channels, of_one_time
            self._subjects.takes_cuts = finds == LINE
            self._look_soon.start()
            self.measure()

    # -------------------------------------------------------- the numbers
    def job(self, region, plane=None):
        """What is measured for ``region`` (a Region; None: the whole image)
        in the ``plane`` of that number, or in the one shown; None while it is
        not known where it is in the files."""
        settings, finds = self.subject.settings, SOURCE if self.finds == SOURCE else NUMBERS
        if plane is not None:
            settings = settings._replace(plane=plane)
        if region is None:
            return Job(settings, finds=finds)
        drawn = region.drawn
        spec = self._spec_of(drawn)
        if not spec:
            return None
        # (by the image it was drawn on, whichever is on screen now)
        grid, along = self._grid_of(drawn.image), self._turns_along(drawn.image)
        if along or not self.follow:
            elsewhere = self.series.centred_elsewhere(drawn.image) if along else frozenset()
            return Job(settings, spec, finds=finds, grid=grid, along=along, elsewhere=elsewhere)
        return Job(settings, spec, drawn.image, finds, follows=True, reference_plane=drawn.plane, grid=grid)

    def _spec_of(self, drawn):
        """Where in the image itself it was drawn; None while that is not known."""
        return drawn.spec if drawn.copy is None else self._specs.get(drawn)

    def _grid_of(self, path):
        """What pixels the image ``path`` has (Frame.grid), or None if that is
        not known."""
        place = self.series.index_of(path)
        if place is not None:
            return self.series.frames[place].grid
        if path not in self._grids:
            self._grids[path] = read_frame(path).grid
        return self._grids[path]

    def table(self, region, plane=None):
        """The Table of ``region`` in the images of ``series``, or None."""
        job = self.job(region, plane) if self.series is not None else None
        return self.measurer.table(job) if job else None

    def line_job(self):
        """What is measured along the line of the pane, or None as for ``job``."""
        line = self.subject.line
        points = self._spec_of(line.drawn) if line is not None else None
        if not points:
            return None
        along = self._turns_along(line.drawn.image)
        return Job(
            self.subject.settings, None, line.drawn.image, LINE, points, line.width, self.follow and not along,
            line.drawn.plane, self._grid_of(line.drawn.image), along,
            self.series.centred_elsewhere(line.drawn.image) if along else frozenset(),
        )

    @property
    def cut(self):
        """The values along the line (a measuring.Cut), or None."""
        job = self.line_job() if self.series is not None else None
        return self.measurer.table(job) if job else None

    def _measured_regions(self):
        """The regions the page on screen is of, None for the whole image."""
        if self.finds != SOURCE or not self.subject.regions:  # (the brightest source of all, while there is no region)
            yield None
        yield from filter(self.job, self.subject.regions)

    def tables(self):
        """(whose it is, a Table) of all that the page on screen shows."""
        return list(self._each_table())

    def _each_table(self):
        """The same one after the other: with many regions it takes a while to
        have them all."""
        if self.series is None:
            return
        if self.finds == LINE:
            cut = self.cut
            if cut is not None:
                yield THE_LINE, cut
            return
        for region in self._measured_regions():
            yield region.name if region else "the whole image", self.table(region)

    def values(self, region, quantity, plane=None):
        """(``quantity`` of ``region`` in each image, its unit): in the unit
        that most images have it in, without the others, or in K as the pane."""
        table = self.table(region, plane)
        if table is None:
            return np.full(len(self.measurer.paths), np.nan), ""
        own = self.unit_of(table)
        values, unit = table.values[quantity], UNITS[quantity](own)
        if unit == own and self.in_kelvin(unit):
            return values * table.kelvin, "K"
        for other in self._other_units(table, quantity):
            values = np.where(table.units == other, np.nan, values)
        return values, unit

    def unit_of(self, table=None):
        """The unit of the images that what is shown of ``table`` is in: that of
        most of those the page is of, as its first table has them, so that all of
        the page is in one."""
        first = self._first_table() or table
        counts = dict(first.common) if first is not None else {}
        if len(counts) > 1:
            of = Counter(first.units[self._on_page()].tolist())
            counts = {unit: of[unit] for unit in counts}
        return unit_of_most(counts)

    def _first_table(self):
        """The first of the ``tables`` that has a value of an image, or None."""
        return next((table for _name, table in self._each_table() if table.common), None)

    def _on_page(self):
        """Whether each image of ``series`` is one of those that the page on
        screen is of: those of the time on screen, if it is of one time; else of
        those chosen, along a line the ones at the frequency on screen."""
        of_that_time = self._of_time_on_screen()
        if of_that_time:
            there = np.zeros(len(self.series), bool)
            there[of_that_time] = True
            return there
        there = self.wanted
        if self.finds == LINE and self.track_on_screen() is not None:
            there &= np.isin(np.arange(len(there)), self.track_on_screen().places)
        return there

    def _of_time_on_screen(self):
        """The images that a page of one time is of, those of the time on screen,
        be it in the part chosen or not: at each frequency all that there are (a
        map in K is beside the image it was made of). Of the channels of a cube it
        is the one on screen. None for another page."""
        if not self._of_one_time or self.on_screen is None:
            return []
        if self._channels_wanted is not None:
            return [self.on_screen]
        there = {self.series.frequency_of(place): place for place in self.series.spectrum(self.on_screen)}
        tracks = [track for track in self.chosen if track.frequency is not None and track.frequency in there]
        return [place for track in tracks for place in self._beside(track, there[track.frequency]).tolist()]

    def shown_for(self, track, place, unit):
        """Which image of ``track`` stands for the one at ``place``: itself, but
        where that is in another unit than what is shown, which is in ``unit``
        (``unit_of``), the one of the same time that is not, if there is one."""
        table = self._first_table()
        if table is None or table.units[place] in (None, unit) or self.in_kelvin(unit):
            return place
        return next((other for other in self._beside(track, place).tolist() if table.units[other] == unit), place)

    @staticmethod
    def _beside(track, place):
        """The images on ``track`` of the time of the one at ``place``: itself
        and, say, a map in K made of it. None where it is on another."""
        at = np.flatnonzero(track.places == place)
        return track.places[np.abs(track.x - track.x[at[0]]) < 1e-3] if at.size else at  # (as Track.one_a_time)

    # ------------------------------------------- images that stand out of all others
    def standing_out(self, track, values, done):
        """The places of ``values`` on ``track`` that stand out of those before and
        after them, as only a broken image does (light_curve.standing_out)."""
        return list(standing_out(values, done, track.x if self.timed else None))

    def broken(self, region, track, plane=None):
        """The images on ``track`` that seem to be broken, by their values in ``region``."""
        table = self.table(region, plane)
        if table is None:
            return track.places[:0]
        peak = table.values["peak" if self.finds == SOURCE else "max"][track.places]
        return track.places[self.standing_out(track, peak, table.done[track.places])]

    def counted(self, region, track, plane=None):
        """Whether each image on ``track`` counts for the means and the fits of
        ``region``: the user may leave out those that stand out of all others."""
        if not self.without_broken:
            return np.ones(len(track.places), bool)
        return ~np.isin(track.places, self.broken(region, track, plane))

    def broken_chosen(self, regions):
        """Those of ``regions`` among the images chosen, in the order of the series."""
        found = set()
        for track in self.chosen:
            shown = self.places_in(track)
            there = track.places[shown.start : shown.stop]
            for region in regions:
                found.update(np.intersect1d(there, self.broken(region, track)).tolist())
        return sorted(found)

    def x_of(self, place):
        """Where the image at ``place`` is on the plots' axis."""
        return next(track.x[track.places == place][0] for track in self.tracks if place in track.places)

    @property
    def all_there(self):
        """Whether all images that the page on screen is of are measured, or as
        many as the user waited for: a fit to some of them is another one."""
        if self.series is None or self.stopped or self.measurer.failed:
            return True
        if self._channels_wanted is not None:  # (a table for each of them)
            done, total = self.measurer.progress()
            return done == total
        there = self._on_page()
        return all(table.done[there].all() for _name, table in self._each_table())

    def _other_units(self, table, quantity):
        """The units of images of ``table`` whose ``quantity`` cannot be shown
        with that of most: such as that of maps in K beside images in Jy/beam."""
        measure = UNITS.get(quantity, lambda unit: unit)  # (the values along a line are in the image's own)
        own = self.unit_of(table)
        unit = measure(own)
        if unit == own and self.in_kelvin(unit):
            return []
        return [other for other in list(table.common) if measure(other) != unit]

    def in_kelvin(self, unit):
        """Whether what is in ``unit`` is shown in K, as the pane shows it."""
        return self.subject.unit == "k" and flux_scale(unit) == "jy"

    def measure(self):
        """Find what is not known yet of the images ``wanted`` (or only tell how
        much that is, while the user has stopped it)."""
        if self.series is None or self.measurer.reading:
            return
        if not self.stopped and (is_busy() or self._player.playing or self.pane.passing is not None):
            self._measure_soon.start()
            return
        for drawn in self._drawn():
            if drawn.copy is not None and drawn not in self._specs:
                self._specs[drawn] = None
                threading.Thread(
                    target=self._place, args=(drawn, self.subject.settings), name="time-series", daemon=True
                ).start()
        order, shown = self._order(), self.subject.settings.plane
        if self.finds == LINE:
            parts = [([job], order) for job in [self.line_job()] if job]
        else:
            regions = list(self._measured_regions())
            jobs = [self.job(region) for region in regions]
            # (the numbers of all regions are found at once, sources one by one)
            parts = [(jobs, order)] if self.finds == NUMBERS else [([job], order) for job in jobs]
        if self._channels_wanted is not None:
            if self._channels_wanted == "on screen":
                order = np.array([] if self.on_screen is None else [self.on_screen], int)
            # (every eighth first: what the spectrum looks like is seen soon)
            planes = [plane for plane, _value in self.subject.channels]
            for some in (planes[::8], [plane for at, plane in enumerate(planes) if at % 8]):
                parts += [([self.job(region, plane) for region in regions], order) for plane in some if plane != shown]
        self.measurer.measure(*parts, begin=not self.stopped)
        self.grown.emit()

    def name_of(self, place, short=False):
        """The file of the image at ``place``, from the folder of all of them
        (``short``: its name alone), and of a cube which plane it is."""
        path = self.series.frames[place].path
        name = os.path.basename(path.rstrip("/")) if short else os.path.relpath(path, self.folder)
        return f"{name}, plane {place + 1}" if self.measurer.of_cube else name

    def drawn_on(self, drawn):
        """The image that something was ``drawn`` on (a Drawn), for a file's
        head: from the folder of the images measured, if it is in there."""
        name = os.path.relpath(drawn.image, self.folder)
        name = drawn.image if name.startswith("..") else name
        return name if drawn.plane is None else f"{name}, plane {drawn.plane + 1}"

    def _drawn(self):
        """All that was drawn on an image, to be measured (each a Drawn)."""
        line = self.subject.line
        return [region.drawn for region in self.subject.regions] + ([line.drawn] if line is not None else [])

    def _named(self, spec):
        """The names of the regions, and of the line, whose place in the images
        themselves is ``spec``: None is still being found, False not there."""
        named = [(region.name, region.drawn) for region in self.subject.regions]
        if self.subject.line is not None and self.finds == LINE:
            named.append((THE_LINE, self.subject.line.drawn))
        return [name for name, drawn in named if self._specs.get(drawn, "") is spec]

    @property
    def placing(self):
        """The names of those whose place in the images themselves is being
        found."""
        return self._named(None)

    def lacks(self, quantity):
        """Whether ``quantity`` is known of none of the images ``wanted``, though
        all of them are measured."""
        tables, wanted = [table for _name, table in self.tables()], self.wanted
        return bool(tables) and tables[0].done[wanted].all() and not any(
            np.isfinite(table.values[quantity][wanted]).any() for table in tables
        )

    def is_off(self, region):
        """Whether ``region`` has no pixel in any of the images ``wanted``, which
        are all measured."""
        table = self.table(region) if region is not None else None
        if table is None or not table.said[OFF]:
            return False
        wanted = np.flatnonzero(self.wanted)
        return bool(table.done[wanted].all()) and all(OFF in table.notes.get(place, ()) for place in wanted.tolist())

    def unmeasured(self, quantity=None):
        """What to say of the images ``wanted`` that were not measured, or whose
        ``quantity`` is not shown, and which they are and why; two empty texts
        if there is none."""
        if self.series is None:
            return "", ""
        lost = [f"{name[0].upper()}{name[1:]}" for name in self._named(False)]
        tables = self.tables()
        errors, frames = tables[0][1].errors if tables else {}, self.series.frames
        chosen = self.wanted if errors else ()
        why = {place: text for place, text in list(errors.items()) if chosen[place]}
        why.update((place, frame.error) for place, frame in enumerate(frames) if frame.error)
        said = [f"{self.name_of(place, short=True)}: {text}" for place, text in sorted(why.items())]
        texts = [f"{images(len(said))} could not be measured"] if said else []
        texts += [f"{name} cannot be placed in the images' own pixels" for name in lost]
        if len(said) > NAMED:
            said[NAMED:] = [f"and {len(said) - NAMED:,} more"]
        apart = [(f"{name[0].upper()}{name[1:]}", table.job, self._apart(table)) for name, table in tables]
        apart = [(name, job, count) for name, job, count in apart if count]
        if apart:
            name, job, count = apart[0]
            texts.append(
                f"{name} is not measured in {images(count)} {job.others}" if len(apart) == 1
                else f"{len(apart)} regions are not measured in images {max((job.others for _, job, _ in apart), key=len)}"
            )
            said += [
                f"{name} was drawn on an image of {_pixels(job.grid)}: in {images(count)} {job.others} "
                "the same pixels are another place" for name, job, count in apart
            ]
            if not self.follow:
                said.append("What follows the Sun is measured there, too")
        text, tip = self._in_other_units(tables[0][1], quantity, why) if tables else ("", "")
        return " · ".join(filter(None, [*texts, text])), "\n".join(filter(None, [*said, tip]))

    def _in_other_units(self, table, quantity, but):
        """The same of the images whose ``quantity`` is in another unit than
        that of most, ``but`` some."""
        there = self._on_page()
        there[list(but)] = False
        having = Counter(table.units[there].tolist())
        others = [unit for unit in self._other_units(table, quantity) if having[unit]]
        if not others:
            return "", ""
        count = sum(having[unit] for unit in others)
        own = "in other units" if len(others) > 1 else f"in {others[0]}" if others[0] else "without a unit"
        unit = self.unit_of(table)
        in_k = "k" in map(flux_scale, others) and flux_scale(unit) == "jy"
        return (
            f"{images(count)} {own} {'is' if count == 1 else 'are'} not shown with those in {unit or 'no unit'}",
            "Show the image in K, and all of them are shown in K" if in_k else "",
        )

    def _apart(self, table):
        """In how many of the images ``wanted`` what ``table`` is of was left out
        for their size (Job.why_not_there)."""
        return int(np.count_nonzero(table.apart & self.wanted)) if table.apart.any() else 0

    @property
    def all_apart(self):
        """Whether all of the images ``wanted`` are of another size than those
        that what is measured in them was drawn on."""
        tables, count = self.tables(), np.count_nonzero(self.wanted)
        return bool(tables) and count > 0 and all(self._apart(table) == count for _name, table in tables)

    @property
    def wanted(self):
        """Whether each image of ``series`` is one of those to measure: those
        chosen, and those of the time on screen, if the page on screen is of it."""
        wanted = np.zeros(len(self.series), bool)
        wanted[self._of_time_on_screen()] = True
        for track in self.chosen:
            places = self.places_in(track)
            wanted[track.places[places.start : places.stop]] = True
        return wanted

    def _order(self):
        """The images ``wanted``, the ones on screen first, then some spread over
        the whole of them, then those between."""
        wanted = self.wanted
        order = np.array(self.series.times(), int)
        order = order[wanted[order]]
        order = order[spread(len(order))] if len(order) else order
        first = np.zeros(len(order), bool)
        if self.finds == LINE and self.track_on_screen() is not None:
            first = np.isin(order, self.track_on_screen().places)  # (whose map is on screen)
        elif self.on_screen is not None:
            first = np.isin(order, self._of_time_on_screen() or self.series.spectrum(self.on_screen))
        return np.concatenate([order[first], order[~first]])

    def stop(self):
        """Find nothing more for now: the user has what is needed."""
        self.stopped, self._unread = True, self.measurer.reading
        self.measurer.close()
        (self.renewed if self._unread else self.grown).emit()

    def go_on(self):
        self.stopped = False
        if self._unread:
            self._read()
            self.renewed.emit()
        else:
            self.measure()

    def try_again(self):
        """After the reading or the measuring broke off."""
        self.stopped = False
        self._read()
        self.grown.emit()

    def _place(self, drawn, settings):
        """On a thread: where a region, or a line, drawn on a copy of an image
        in other coordinates is in the image itself."""
        path, signature = drawn.copy
        spec, is_line = None, not hasattr(drawn.spec, "shape")
        if drawn.plane is not None:
            settings = settings._replace(plane=drawn.plane)
        try:
            how = dict(reference=path, follow_sun=True)
            if is_line:
                (row,) = cut_series([drawn.image], settings, drawn.spec, **how)["rows"]
            else:
                (row,) = measure_series([drawn.image], settings, [drawn.spec], ["max"], **how)["rows"]
            if file_signature(path) == signature and "Not moved" not in row.note and row.placed:
                spec = row.placed if is_line else row.placed[0]
        except Exception:
            logger.exception("What was drawn could not be placed in the image")
        tell(self, "_placed", drawn, spec)

    def _take_placed(self, drawn, spec):
        self._specs[drawn] = spec or False
        if spec is None and file_signature(drawn.copy[0]) != drawn.copy[1]:
            # Another image has taken the place of the one it was drawn on
            for region in self.subject.regions:
                if region.drawn == drawn:
                    self._subjects.forget(self.pane, region.key)
            line = self.pane.distance_line if self.pane is not None else None
            if line is not None and line.drawn == drawn:
                line.drawn = None
            self._look_soon.start()
            return
        self.measure()
        self.renewed.emit()

    # ------------------------------------------------ the regions on the image
    @staticmethod
    def look_of(region, dark=None):
        """(colour, whether it is dashed) of the region's curve in the theme,
        or in a figure that is ``dark`` or on white: beyond as many as there are
        colours, they come again, dashed."""
        palette = theme_manager.palette if dark is None else palette_for("dark" if dark else "light")
        colours = palette["curve_colors"]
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

    def put_line(self):
        """The line on the image is where it is measured in the image on screen."""
        pane, cut = self.pane, self.cut
        if cut is None or self.on_screen is None or pane.converted_to()[0] is not None:
            return
        line, points = pane.distance_line, cut.placed[self.on_screen]
        if line is None or line.drawn != self.subject.line.drawn:  # (it is another by now)
            return
        if np.isfinite(points).all() and np.abs(points - line.points).max() > 0.01:
            self._subjects.put_line(pane, points.tolist())
            for layer in pane.series_layers:
                layer.update()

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
        pane = self.pane
        if pane is None or self.series is None or pane.current_image_data is None:
            return None
        if not self.measurer.of_cube:
            return self.series.index_of(pane.image_on_screen()[0])
        if pane.source_path() != self.measurer.paths[0]:
            return None
        return pane.plane if pane.passing is None else pane.passing.step

    def _mark(self):
        """Another image may be on screen."""
        place = self._place_on_screen()
        if place != self.on_screen:
            before, self.on_screen = self.on_screen, place
            others = self.finds == LINE and self.measurer.measuring and not self._at_one_frequency(before, place)
            apart = self._of_one_time and self.part is not None  # (it may be outside of that)
            if others or apart or self._channels_wanted == "on screen" and self.subject.channels:
                self._measure_soon.start()
            self.moved.emit()

    def _at_one_frequency(self, *places):
        return len({self.series.frequency_of(place) if place is not None else None for place in places}) == 1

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
            self._player.let_go(pane, self._step_of(place))  # (the mark, if it is dragged)
            return
        folder = os.path.dirname(path)
        images = [image for image in self.beside.files if os.path.dirname(image) == folder]
        pane.open_in_folder(folder, images, images.index(path))

    def _step_of(self, place):
        """The image at ``place`` as the player has it: its file, or the
        number of the plane."""
        return place if self.measurer.of_cube else self.series.frames[place].path

    def go_to_plane(self, plane):
        """Have the pane show that plane of its cube."""
        if not is_busy() and not self._player.going_over:
            self.pane.go_to_plane(plane)

    def scrub(self, place):
        """The mark is dragged to the image at ``place``: it is on screen as
        soon as there is a picture of it."""
        self._going = None
        self._player.scrub(self.pane, self._step_of(place))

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
        elif not self.with_beside and not self.measurer.of_cube:
            self.pane.timeline.step_frequency(way)
        elif self.on_screen is not None:
            order = self.series.spectrum(self.on_screen)
            at = order.index(self.on_screen) + way
            if 0 <= at < len(order):
                self.go_to(order[at])

    def own_file(self, name):
        """A path for the file ``name``, which is there as long as SolarViewer
        is open."""
        if not hasattr(self.viewer, "_made_files"):
            self.viewer._made_files = session_folder("made")
        return os.path.join(self.viewer._made_files.name, name)

    def open_spectrum(self, path):
        """In the dynamic spectrum viewer."""
        self.viewer.open_spectrum(path)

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
        self.viewer.pane_changed.disconnect(self._look_soon.start)
