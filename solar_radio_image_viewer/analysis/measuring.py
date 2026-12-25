"""
The numbers of the Time series window: what is known of each image of a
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
from ..processing.series import RegionSpec, Series, Settings, measure_series, read_frames
from ..processing.series_pool import WORKERS

logger = logging.getLogger(__name__)

# What is measured of every image, all of it at once: reading the file takes
# the time, not the sums
MEASURED = ("max", "mean", "flux", "tb", "rms", "min", "noise", "snr", "x_peak", "y_peak")
TELL_S = 0.2  # how often it is said that more is known
PARTS = (64, 512, 4096)  # images asked of the engine at a time: few at first, to have a curve soon
ROWS_KEPT = 1_000_000  # of tables looked at before, in all


class Job(NamedTuple):
    """What is measured in each image."""

    settings: Settings  # how it is read
    region: Optional[RegionSpec] = None  # None: the whole image
    reference: Optional[str] = None  # the image the region was drawn on, if it follows the Sun from there


class Table:
    """What is known of a :class:`Job`, for each of the images ``paths``: NaN
    where a value is not known, or cannot be. ``later``: it is of a later
    plane of cubes, which has a time or a frequency of its own."""

    def __init__(self, paths, later=False):
        count, self.later = len(paths), later
        self.values = {name: np.full(count, np.nan) for name in MEASURED}
        self.done = np.zeros(count, bool)  # (an image that cannot be measured is done, too)
        self.units = np.full(count, "", object)  # of the images' values
        self.common = Counter()  # how many images have which unit
        self.placed = np.full((count, 5), np.nan)  # where the region was: its corners and its angle
        self.notes = {}  # place in paths -> what is to be said of the region in this image, a list
        self.said = Counter()  # in how many images each of them is
        self.errors = {}  # place -> why the image cannot be measured
        self.frames = {}  # place -> the Frame of a later plane, which is not that of the file

    def take(self, place, row, which):
        """Region ``which`` of ``row``, a Row of the engine's, is of this job."""
        if row.values is not None:
            for name, value in row.values[which].items():
                self.values[name][place] = np.nan if value is None else value
            self.units[place] = row.unit
            self.common[row.unit] += 1
            region = row.placed[which] if row.placed else None
            if region is not None:
                self.placed[place] = *region.corners, region.angle
        notes = [note for note in map(partial(_own, which=which), row.note.split(" · ")) if note]
        if notes:
            self.notes[place] = notes
            self.said.update(notes)
        if row.error:
            self.errors[place] = row.error
        elif self.later:
            self.frames[place] = row.frame
        self.done[place] = True

    @property
    def unit(self):
        """The unit of most of the images."""
        return self.common.most_common(1)[0][0] if self.common else ""

    def moved(self, paths, now, before):
        """The same for the images ``paths``: those at the places ``now`` were
        at the places ``before``."""
        table = Table(paths, self.later)
        for name, values in table.values.items():
            values[now] = self.values[name][before]
        for name in ("done", "units", "placed"):
            getattr(table, name)[now] = getattr(self, name)[before]
        table.common.update(table.units[table.done & (table.units != "")].tolist())
        new = dict(zip(before.tolist(), now.tolist()))
        for name in ("notes", "errors", "frames"):
            kept = {new[place]: text for place, text in getattr(self, name).items() if place in new}
            getattr(table, name).update(kept)
        for notes in table.notes.values():
            table.said.update(notes)
        return table


def _own(note, which):
    """``note``, one of a Row's, as it goes for region ``which`` of the run, or
    "" if it is said of another (they are named by their numbers)."""
    whose, is_, rest = note.partition(" is ")
    if not rest.endswith("off the image"):
        return note
    return rest.capitalize() if whose in ("The region", str(which)) else ""


def _groups(jobs):
    """What of ``jobs``, (a Job, its Table) each, the engine measures at once:
    {(settings, reference): [(region, table)]}. Regions drawn on different
    images are measured one after the other, the whole image along with the
    first of them."""
    groups = OrderedDict()
    for job, table in jobs:
        groups.setdefault((job.settings, job.reference), []).append((job.region, table))
    for key in [key for key in groups if key[1] is None and len(groups) > 1]:
        other = next((key_ for key_ in groups if key_[0] == key[0] and key_ != key), None)
        if other is not None and all(region is None for region, _table in groups[key]):
            groups[other] = groups.pop(key) + groups[other]
    return groups


class Measurer(QObject):
    """Has one series of images measured, on a thread of its own. What was
    measured is kept: going back to a region, or looking at another part of
    the series, measures only what was not there."""

    read = pyqtSignal()  # the headers are: ``series`` is that of the images asked for
    grown = pyqtSignal()  # more is known, or the measuring ended

    _series_read = pyqtSignal(object, object, object)  # (from the threads)
    _ended = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.paths, self.series = (), None
        self.done = self.total = 0  # images, of what is being found
        self.failed = False  # whether the measuring broke off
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
    def look_at(self, paths):
        """The series is of ``paths`` from now on: their headers are read
        first (``read``). What is known of those that were there before still
        is, unless they are other files under the same names by now."""
        self.rest()
        self.failed = False
        reading = self._reading = object()
        self.done, self.total = 0, len(paths)
        threading.Thread(target=self._read, args=(reading, tuple(paths)), name="time-series", daemon=True).start()

    def _read(self, reading, paths):
        """On a thread: the Series of ``paths``."""
        told = time.monotonic()

        def progress(done, _total):
            nonlocal told
            if time.monotonic() - told > TELL_S and self._reading is reading:
                told, self.done = time.monotonic(), done
                self._tell("grown")

        series, signatures = None, ()
        try:
            frames = read_frames(paths, progress=progress, cancelled=lambda: self._reading is not reading)
            series, signatures = Series(frames), [file_signature(path) for path in paths]
        except Exception:
            logger.exception("The headers of the images could not be read")
        self._tell("_series_read", reading, series, signatures)

    def _tell(self, signal, *what):
        """On a thread: emit the signal of this name. (Once the window is
        closed, and this with it, not even its signals can be asked for.)"""
        try:
            getattr(self, signal).emit(*what)
        except RuntimeError:
            pass  # (closed meanwhile)

    def _take_series(self, reading, series, signatures):
        if reading is not self._reading:
            return  # (others are being read by now)
        self._reading, self.failed = None, series is None
        if series is None:
            self.grown.emit()
            return
        paths = tuple(frame.path for frame in series.frames)
        places = {path: place for place, path in enumerate(self.paths)}
        same = [
            (now, places[path])
            for now, path in enumerate(paths)
            if path in places and self._signatures[places[path]] == signatures[now]
        ]
        now, before = np.array(same, int).reshape(-1, 2).T
        self._tables = OrderedDict((job, table.moved(paths, now, before)) for job, table in self._tables.items())
        self.paths, self.series, self._signatures = paths, series, signatures
        self.read.emit()

    # -------------------------------------------------------- the numbers
    def table(self, job):
        """The Table of ``job``, as far as it is known."""
        table = self._tables.pop(job, None)
        if table is None:
            table = Table(self.paths, job.settings.plane > 0)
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
        asked = sum(len(jobs) for jobs, _places in parts)
        while len(self._tables) > max(asked, ROWS_KEPT // max(1, len(self.paths))):
            self._tables.popitem(last=False)
        self._asked = [([table for _job, table in jobs], places) for jobs, places in parts]
        self._count()
        if self.done == self.total or not begin:
            return
        run = self._run = object()
        parts = [(_groups(jobs), places) for jobs, places in parts]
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
        """On a thread: measure ``parts``, (what _groups gives, the places of
        the images) of each. Several at once: the channels of a cube are a run
        of the engine each, and of few images most of that is waiting."""
        told = time.monotonic()
        workers = max(1, WORKERS - 1)  # (a process stays free, for the pictures of the images)
        at_once = min(workers, len(parts))

        def took(row, place, tables):
            nonlocal told
            for which, table in enumerate(tables):
                table.take(place, row, which)
            if time.monotonic() - told > TELL_S and self._run is run:
                told = time.monotonic()
                self._tell("grown")

        def find(groups, places):
            for (settings, reference), wanted in groups.items():
                regions, tables = zip(*wanted)
                regions = [region and region._replace(name=str(which)) for which, region in enumerate(regions)]
                known = np.logical_and.reduce([table.done[places] for table in tables])
                missing = places[~known].tolist()
                if not missing or self._run is not run:
                    continue
                measure_series(
                    [self.paths[place] for place in missing], settings, regions, MEASURED,
                    reference=reference, follow_sun=reference is not None, workers=workers // at_once,
                    on_result=lambda index, row: took(row, missing[index], tables),
                    cancelled=lambda: self._run is not run,
                )

        def go_through(part):
            groups, places = part
            start, sizes = 0, iter(PARTS)
            size = next(sizes)
            while start < len(places) and self._run is run:
                find(groups, places[start : start + size])
                start, size = start + size, next(sizes, size)

        try:
            with ThreadPoolExecutor(at_once, thread_name_prefix="time-series") as several:
                for _done in several.map(go_through, parts):
                    pass  # (what went wrong in one is raised here)
        except Exception:
            logger.exception("The images could not be measured")
            self.failed = self._run is run
        self._tell("_ended", run)

    def _end(self, run):
        if run is self._run:
            self._run = None
            self.grown.emit()

    def progress(self):
        """(images done, of how many) of what was asked for."""
        if not self.reading:
            self._count()
        return self.done, self.total
