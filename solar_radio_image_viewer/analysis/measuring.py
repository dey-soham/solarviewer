"""
The numbers of Light curves and spectra: what is known of each image of a
folder, and the thread that has the series engine (processing/series.py) find
the rest.
"""

import logging
import threading
import time
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import NamedTuple, Optional

import numpy as np
from PyQt5.QtCore import QObject, pyqtSignal

from ..processing.image_meta import file_signature
from ..processing.series import (
    BEHIND,
    SOURCE_QUANTITIES,
    RegionSpec,
    Series,
    Settings,
    cut_series,
    measure_series,
    read_frames,
    same_places,
    same_size,
    track_series,
)
from ..processing.series_pool import WORKERS
from ..ui.indicator import in_words
from ..utils.words import counted

logger = logging.getLogger(__name__)

# What is measured of every image, all of it at once: reading the file takes
# the time, not the sums
MEASURED = ("max", "mean", "flux", "tb", "rms", "min", "noise", "snr", "x_peak", "y_peak")
NUMBERS, SOURCE, LINE = "numbers", "source", "line"  # what a job finds
NOT_MOVED = "Not moved with the Sun: "  # the engine's note, before its reason
OFF = "Off the image"  # and the one of a region that has no pixel there
OTHER_SIZE = "The image is of another size than the one it was drawn on: the same pixels are another place"
ELSEWHERE = "The image is cut out round another place than the one it was drawn on"
FOUND = {NUMBERS: MEASURED, SOURCE: tuple(SOURCE_QUANTITIES), LINE: ()}  # and which of them have one value an image
TELL_S = 0.2  # how often it is said that more is known
PARTS = (64, 512, 4096)  # images asked of the engine at a time: few at first, to have a curve soon
BYTES_KEPT = 128_000_000  # of tables looked at before, in all
ENOUGH = 32  # images, to know by them how long others will take


def images(count):
    """"59 images"."""
    return counted(count, "image")


class Job(NamedTuple):
    """What is measured in each image."""

    settings: Settings  # how it is read (of a cube of times each plane in its turn)
    region: Optional[RegionSpec] = None  # None: the whole image
    reference: Optional[str] = None  # the image the region was drawn on, if it follows the Sun from there
    finds: str = NUMBERS  # of the region, or where the SOURCE in it is; or the values along a LINE:
    line: tuple = ()  # its points in ``reference``
    width: int = 1  # and how many pixels across it are taken together
    follows: bool = False  # it keeps its place on the Sun
    reference_plane: Optional[int] = None  # the plane of ``reference``, of a cube of times
    grid: Optional[tuple] = None  # Frame.grid of the image it was drawn on, if that is known
    along: bool = False  # that goes along with the Sun's rotation (series_frames.turn_along)...
    elsewhere: frozenset = frozenset()  # ...as others do round another place (Series.centred_elsewhere)

    @property
    def others(self):
        """What images are where other pixels are meant than in that one."""
        return "of another size or place" if self.elsewhere else "of another size"

    def why_not_there(self, frame):
        """Why the same pixels of an image with this Frame are not what is meant;
        "" if they are."""
        if self.along and frame.origin in self.elsewhere:
            return ELSEWHERE
        there = same_places(self.grid, frame.grid, along=True) if self.along else same_size(self.grid, frame.grid)
        return "" if there else OTHER_SIZE


class Table:
    """What is known of a :class:`Job`, for each of the images ``paths``: NaN
    where a value is not known, or cannot be."""

    arrays = ("done", "units", "kelvin", "sun", "placed", "apart")

    def __init__(self, paths, job):
        count, self.job = len(paths), job
        self.values = {name: np.full(count, np.nan) for name in FOUND[job.finds]}
        self.done = np.zeros(count, bool)  # (an image that cannot be measured is done, too)
        self.units = np.full(count, None, object)  # of the images' values: None where there are none
        self.kelvin = np.full(count, np.nan)  # the brightness temperature of 1 in that unit
        self.common = Counter()  # how many images have which unit
        self.sun = np.full((count, 2), np.nan)  # the pixel of the Sun's centre, where that was looked for
        self.placed = np.full((count, 5), np.nan)  # where the region was: its corners and its angle
        self.apart = np.zeros(count, bool)  # it was left out for that (Job.why_not_there)
        self.notes = {}  # place in paths -> what is to be said of the region in this image, a list
        self.said = Counter()  # in how many images each of them is
        self.errors = {}  # place -> why the image cannot be measured
        self.frames = {}  # place -> the Frame of a later plane, which is not that of the file
        self._lock = threading.Lock()  # (the planes of a cube come from several threads)

    def take(self, place, row, which=0):
        """Region ``which`` of ``row``, a Row of the engine's, is of this job."""
        with self._lock:
            self._take(place, row, which)

    def _take(self, place, row, which):
        if row.error:  # (it has no values, and is neither of another size nor in another unit than the others)
            self.errors[place] = row.error
        else:
            self._take_measured(place, row, which)
        self.done[place] = True

    def _take_measured(self, place, row, which):
        notes = [note for note in map(partial(_own, which=which), row.note.split(" · ")) if note]
        unmoved = [note for note in notes if note.startswith(NOT_MOVED)]
        stays = unmoved or not self.job.follows
        elsewhere = self.job.why_not_there(row.frame) if stays else ""
        if elsewhere:
            self.apart[place], notes = True, [*unmoved, elsewhere]
        else:
            self._take_values(place, row, which)
            self.units[place] = row.unit
            self.common[row.unit] += 1
            self.kelvin[place] = np.nan if row.kelvin is None else row.kelvin
            if row.sun is not None:
                self.sun[place] = row.sun
        if notes:
            self.notes[place] = notes
            self.said.update(notes)
        if self.job.settings.plane > 0:
            self.frames[place] = row.frame

    def _take_values(self, place, row, which):
        for name, value in row.values[which].items():
            self.values[name][place] = np.nan if value is None else value
        region = row.placed[which] if row.placed else None
        if region is not None:
            self.placed[place] = *region.corners, region.angle

    @property
    def size(self):
        """Bytes, more or less."""
        arrays = (*self.values.values(), *(getattr(self, name) for name in self.arrays))
        return sum(array.nbytes for array in arrays if array is not None)

    def empty(self, paths):
        """A table of the same kind for the images ``paths``."""
        return type(self)(paths, self.job)

    def moved(self, paths, now, before):
        """The same for the images ``paths``: those at the places ``now`` were
        at the places ``before``."""
        table = self.empty(paths)
        for name, values in table.values.items():
            values[now] = self.values[name][before]
        for name in self.arrays:
            if getattr(self, name) is not None:
                getattr(table, name)[now] = getattr(self, name)[before]
        table.common.update(unit for unit in table.units.tolist() if unit is not None)
        new = dict(zip(before.tolist(), now.tolist()))
        for name in ("notes", "errors", "frames"):
            kept = {new[place]: text for place, text in getattr(self, name).items() if place in new}
            getattr(table, name).update(kept)
        for notes in table.notes.values():
            table.said.update(notes)
        return table


class Cut(Table):
    """What is known of the values along a line."""

    arrays = (*Table.arrays, "along", "noise")

    def __init__(self, paths, job):
        super().__init__(paths, job)
        self.placed = np.full((len(paths), len(job.line), 2), np.nan)  # the points in each image
        self.along = None  # the values [image, how far along the line], once it is known how many those are
        self.scale = None  # (how far along each is, in which unit, the Sun's radius in arcsec or None)
        self.noise = np.full(len(paths), np.nan)  # of each image, in its unit

    def take_scale(self, *scale):
        """The engine knows how long the line is."""
        with self._lock:
            if self.along is None:
                self.along = np.full((len(self.done), len(scale[0])), np.nan, np.float32)
            self.scale = scale

    def _take_values(self, place, row, _which):
        self.along[place] = row.values
        self.placed[place] = row.placed
        self.noise[place] = np.nan if row.noise is None else row.noise

    def empty(self, paths):
        table = super().empty(paths)
        if self.scale is not None:
            table.take_scale(*self.scale)
        return table


def _own(note, which):
    """``note``, one of a Row's, as it goes for region ``which`` of the run, or
    "" if it is said of another (they are named by their numbers)."""
    whose, is_, rest = note.partition(" is ")
    if not rest.endswith(("off the image", BEHIND)) or whose == "The line":
        return note
    return rest[0].upper() + rest[1:] if whose in ("The region", str(which)) else ""


def _runs(jobs):
    """How the engine measures ``jobs``, (a Job, its Table) each: a list of (a
    function that does, the tables it fills). The numbers of several regions
    are found in one run. Regions drawn on different images are measured one
    after the other, the whole image along with the first of them."""
    groups, runs = OrderedDict(), []
    for job, table in jobs:
        how = dict(settings=job.settings, reference=job.reference, reference_plane=job.reference_plane)
        if job.finds == LINE:
            how.update(line=job.line, width=job.width, follow_sun=job.follows, on_scale=table.take_scale)
            runs.append((partial(cut_series, **how), [table]))
        elif job.finds == SOURCE:
            how.update(region=job.region, follow_sun=job.follows)
            runs.append((partial(track_series, **how), [table]))
        else:
            groups.setdefault((job.settings, job.reference, job.reference_plane), []).append((job.region, table))
    for key in [key for key in groups if key[1] is None and len(groups) > 1]:
        other = next((key_ for key_ in groups if key_[0] == key[0] and key_ != key), None)
        if other is not None and all(region is None for region, _table in groups[key]):
            groups[other] = groups.pop(key) + groups[other]
    for (settings, reference, plane), wanted in groups.items():
        regions, tables = zip(*wanted)
        regions = [region and region._replace(name=str(which)) for which, region in enumerate(regions)]
        runs.append((partial(
            measure_series, settings=settings, regions=regions, quantities=MEASURED, reference=reference,
            reference_plane=plane, follow_sun=reference is not None,
        ), tables))
    return runs


def tell(owner, signal, *what):
    """On a thread: emit the signal of this name of ``owner``. (Once the
    window is closed, and that with it, not even its signals can be asked for.)"""
    try:
        getattr(owner, signal).emit(*what)
    except RuntimeError:
        pass  # (closed meanwhile)


class Measurer(QObject):
    """Has one series of images measured, on a thread of its own. What was
    measured is kept: going back to a region, or looking at another part of
    the series, measures only what was not there."""

    read = pyqtSignal()  # the headers are: ``series`` is that of the images asked for
    grown = pyqtSignal()  # more is known, or the measuring ended

    _series_read = pyqtSignal(object, object, object, bool)  # (from the threads)
    _ended = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.paths, self.series = (), None
        self.of_cube = False  # whether the images are the planes of a cube, a place among them being the plane's number
        self.done = self.total = 0  # images, of what is being found
        self.failed = False  # whether the measuring broke off
        self.pace = None  # seconds that an image takes, None while that is not known
        self._signatures = ()
        self._tables = OrderedDict()  # Job -> its Table, the one asked for last at the end
        self._reading = None  # what stands for the thread reading the headers
        self._run = None  # and for the one that measures
        self._asked = []  # what it finds: (the tables it fills, the images) of each part
        self._series_read.connect(self._take_series)
        self._ended.connect(self._end)

    @property
    def reading(self):
        """Whether the headers of the images are being read."""
        return self._reading is not None

    @property
    def measuring(self):
        return self._run is not None

    # --------------------------------------------------------- the images
    def look_at(self, paths, planes=None):
        """The series is of ``paths`` from now on, or of the ``planes`` (a
        planes.Planes) of the one cube there: their headers are read first
        (``read``). What is known of those that were there before still is,
        unless they are other files under the same names by now."""
        self.rest()
        self.failed = False
        reading = self._reading = object()
        self.done, self.total = 0, len(paths)
        threading.Thread(target=self._read, args=(reading, tuple(paths), planes), name="time-series", daemon=True).start()

    def _read(self, reading, paths, planes):
        """On a thread: the Series of ``paths``, or of the ``planes`` there."""
        told = time.monotonic()

        def progress(done, _total):
            nonlocal told
            if time.monotonic() - told > TELL_S and self._reading is reading:
                told, self.done = time.monotonic(), done
                tell(self, "grown")

        series, signatures = None, ()
        try:
            frames = read_frames(paths, progress=progress, cancelled=lambda: self._reading is not reading)
            if planes is not None:
                (frame,) = frames
                frames = [
                    frame._replace(time=plane.time, frequency=plane.frequency or frame.frequency) for plane in planes
                ]
            series, signatures = Series(frames), [file_signature(path) for path in paths] * (len(planes) if planes else 1)
        except Exception:
            logger.exception("The headers of the images could not be read")
        tell(self, "_series_read", reading, series, signatures, planes is not None)

    def _take_series(self, reading, series, signatures, of_cube):
        if reading is not self._reading:
            return  # (others are being read by now)
        self._reading, self.failed = None, series is None
        if series is None:
            self.grown.emit()
            return
        paths = tuple(frame.path for frame in series.frames)
        places = {(path, place * self.of_cube): place for place, path in enumerate(self.paths)}
        before = [places.get((path, place * of_cube)) for place, path in enumerate(paths)]
        same = [
            (now, place)
            for now, place in enumerate(before)
            if place is not None and self._signatures[place] == signatures[now]
        ]
        now, before = np.array(same, int).reshape(-1, 2).T
        self._tables = OrderedDict((job, table.moved(paths, now, before)) for job, table in self._tables.items())
        self.paths, self.series, self._signatures, self.of_cube = paths, series, signatures, of_cube
        self.read.emit()

    def said_of(self, count):
        """``count`` images, and how long it takes to measure them as far as that
        can be told: "9,984 images, about 40 s"."""
        if self.pace is None:
            return images(count)
        return f"{images(count)}, {in_words(self.pace * count).removesuffix(' left')}"

    # -------------------------------------------------------- the numbers
    def table(self, job):
        """The Table of ``job``, as far as it is known."""
        table = self._tables.pop(job, None)
        if table is None:
            table = (Cut if job.finds == LINE else Table)(self.paths, job)
        self._tables[job] = table
        return table

    def measure(self, *parts, begin=True):
        """Find what is not known yet of ``parts``, and nothing else any more.
        Each is (jobs, the places of the images to find them in: an array, in
        that order), and no job is in two of them. Unless it is to ``begin``,
        only how much that is, is known then (``progress``)."""
        self.rest()
        self.failed = False
        parts = [([(job, self.table(job)) for job in jobs], places) for jobs, places in parts]
        asked, kept = sum(len(jobs) for jobs, _places in parts), sum(table.size for table in self._tables.values())
        while len(self._tables) > asked and kept > BYTES_KEPT:
            kept -= self._tables.popitem(last=False)[1].size
        self._asked = [([table for _job, table in jobs], places) for jobs, places in parts]
        self._count()
        if self.done == self.total or not begin:
            return
        run = self._run = object()
        parts = [(_runs(jobs), places) for jobs, places in parts]
        threading.Thread(target=self._measure, args=(run, parts), name="time-series", daemon=True).start()

    def rest(self):
        """Measure nothing for now."""
        self._run = None

    def close(self):
        """Read nothing either."""
        self._run = self._reading = None

    def _count(self):
        """How far it is with what was asked for."""
        self.done = self.total = 0
        for tables, places in self._asked:
            self.total += len(places)
            self.done += int(np.logical_and.reduce([table.done[places] for table in tables]).sum())

    def _measure(self, run, parts):
        """On a thread: measure ``parts``, (what _runs gives, the places of
        the images) of each. Several at once: the channels of a cube are a run
        of the engine each, and of few images most of that is waiting."""
        told = time.monotonic()
        workers = max(1, WORKERS - 1)  # (a process stays free, for the pictures of the images)
        at_once, of_cube = min(workers, len(parts)), self.of_cube
        first, taken = None, 0  # (the time it takes to begin is none of the images')

        def took(row, place, tables):
            nonlocal told, first, taken
            for which, table in enumerate(tables):
                table.take(place, row, which)
            first, taken = first or time.monotonic(), taken + 1
            if time.monotonic() - told > TELL_S and self._run is run:
                told = time.monotonic()
                tell(self, "grown")

        def find(runs, places):
            for measure, tables in runs:
                known = np.logical_and.reduce([table.done[places] for table in tables])
                missing = places[~known].tolist()
                if not missing or self._run is not run:
                    continue
                if of_cube:
                    with ThreadPoolExecutor(workers // at_once, thread_name_prefix="time-series") as planes:
                        for _done in planes.map(partial(find_plane, measure, tables), missing):
                            pass
                    continue
                measure(
                    [self.paths[place] for place in missing], workers=workers // at_once,
                    on_result=lambda index, row: took(row, missing[index], tables),
                    cancelled=lambda: self._run is not run,
                )

        def find_plane(measure, tables, place):
            """The engine takes the plane of a cube for the setting it is."""
            if self._run is run:
                measure(
                    [self.paths[place]], settings=measure.keywords["settings"]._replace(plane=place), workers=1,
                    on_result=lambda _index, row: took(row, place, tables), cancelled=lambda: self._run is not run,
                )

        def go_through(part):
            runs, places = part
            start, sizes = 0, iter(PARTS)
            size = next(sizes)
            while start < len(places) and self._run is run:
                find(runs, places[start : start + size])
                start, size = start + size, next(sizes, size)

        try:
            with ThreadPoolExecutor(at_once, thread_name_prefix="time-series") as several:
                for _done in several.map(go_through, parts):
                    pass  # (what went wrong in one is raised here)
        except Exception:
            logger.exception("The images could not be measured")
            self.failed = self._run is run
        if taken >= ENOUGH and not of_cube:
            self.pace = (time.monotonic() - first) / taken
        tell(self, "_ended", run)

    def _end(self, run):
        if run is self._run:
            self._run = None
            self.grown.emit()

    def progress(self):
        """(images done, of how many) of what was asked for."""
        if not self.reading:
            self._count()
        return self.done, self.total
