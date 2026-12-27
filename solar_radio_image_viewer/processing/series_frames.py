"""
The images of a series by what their headers say, and their order in time and
in frequency: the first half of the interface of ``series.py``, which has all
of these names too.
"""

import itertools
import math
import os
import re
import threading
import time
import warnings
from bisect import bisect_left
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import NamedTuple, Optional

import numpy as np

from .fits_io import is_casa_image
from .image_meta import (
    casa_info,
    file_signature,
    flux_scale,
    header_time,
    image_header,
    pixel_steps,
    plane_frequency,
    pointing,
    record_time,
    sky_axes,
    sky_frame,
    sky_steps,
    utc_time,
)
from .planes import casa_planes, header_planes
from .rotation import go_along, seen_from, turned
from .series_pool import series_pool
from .stokes import fits_stokes_labels, get_available_stokes, offered_planes, unit_name
from .workers import DAMAGED, is_damaged

MEASURE = f"{__package__}.series_measure"  # what the workers run
# What is said of an image whose process ended before it was read, of one that
# was not reached, and of one whose download or copy was broken off
LOST = "The process that read it ended: the file may be damaged, or the memory was used up"
NOT_READ = "Not read"
CUT_SHORT = "The file is cut short: part of its image is missing"

# ---------------------------------------------------------------------------
# What the headers say
# ---------------------------------------------------------------------------

# Up to this many FITS headers are read where they are asked for, about 1 ms
# each, rather than in worker processes that may have to start first
READ_HERE = 64
# A disk that takes longer than this many seconds to say of a file whether it
# is the one read before is far away: of the others it is asked by as many
# threads at a time
FAR, ASKING = 1e-3, 16
# What headers say of the instrument of an image without a frequency
_ORIGIN_KEYS = "TELESCOP", "INSTRUME", "DETECTOR", "WAVELNTH", "TWAVE1", "FILTER", "POLAR", "CONTENT"
_FRAMES_KEPT = 50_000
_frames = OrderedDict()  # file_signature -> Frame
_lock = threading.Lock()


class Frame(NamedTuple):
    """What the header of an image says."""

    path: str  # as it was given
    time: Optional[datetime] = None  # UTC, naive: the title's, to the microsecond
    frequency: Optional[float] = None  # Hz, of the plane the viewer draws
    shape: Optional[tuple] = None  # (nx, ny) of the sky plane in the file
    unit: str = ""  # of its values, as stokes.unit_name writes it
    planes: tuple = ()  # the Stokes planes it offers: ("I", "V", ...)
    error: str = ""  # why the header could not be read; the rest is empty then
    origin: tuple = ()  # of an image without a frequency: what tells it from those of other instruments
    channels: tuple = ()  # of a cube with several: the lowest and the highest of their frequencies
    # How far in arcsec one pixel along x and one along y go along the first axis
    # of the sky, and then the same along the second; () if it does not say
    cell: tuple = ()
    # Of a FITS image in Solar XY: Solar X and Y of its middle in arcsec and, if it
    # says when it was taken, from where it was seen (rotation.seen_from)
    pointing: tuple = ()
    seen: tuple = ()
    beam: bool = False  # it says how large its beam is

    @property
    def grid(self):
        """What pixels it has: how many along x and along y, and how they lie on
        the sky if that is known. None if there is no image."""
        return self.shape and (*self.shape, *self.cell)

    @property
    def of_light(self):
        """Whether it is an image of light (EUV, white light), not of radio waves:
        it has no frequency, nor is it in Jy/beam, or in K with a beam. (In K
        without one it is a map of the corona's temperature, made of EUV images.)"""
        scale = flux_scale(self.unit)
        return self.frequency is None and (scale is None or scale == "k" and not self.beam)


def same_places(grid, other, along=False):
    """Whether the same pixels of two images, the Frame.grid of each, are the
    same places on the sky, one frame and one pointing given: there are as many
    of them, and none is further than half a pixel from where it is in the
    other. ``along``: of two that go along with the Sun's rotation
    (:func:`turn_along`) one may have a pixel or two more, as cut-outs of one
    size on the sky often have. (One that is not known is taken to have them.)"""
    if None in (grid, other):
        return True
    off = max((abs(one - another) for one, another in zip(grid[2:], other[2:])), default=0)
    return (
        all(abs(one - another) <= 2 * along for one, another in zip(grid[:2], other[:2]))
        and off * max(grid[:2]) <= max(map(abs, other[2:]), default=0)
    )


def pixel_sizes(grid):
    """How large the pixels of an image are on the sky, by its Frame.grid: in
    arcsec along x and along y, however they are turned; () if it is not known."""
    return tuple(math.hypot(*along) for along in zip(grid[2:4], grid[4:6]))


def same_size(grid, other):
    """Whether two images, the Frame.grid of each, are of one size: as many
    pixels, as large on the sky, however they are turned. (One that is not known
    is taken to be of that size.)"""
    if None in (grid, other):
        return True
    return grid[:2] == other[:2] and all(
        abs(one - another) * max(grid[:2]) <= another for one, another in zip(pixel_sizes(grid), pixel_sizes(other))
    )


def turn_along(frames):
    """Whether the images of ``frames`` (one size of pixels given) go along with
    the Sun's rotation: see rotation.go_along."""
    frames = [frame for frame in frames if frame.seen]
    seconds = [(frame.time - frames[0].time).total_seconds() for frame in frames]
    return go_along([frame.pointing for frame in frames], [frame.seen for frame in frames], seconds)


def turned_between(one, other):
    """How far what is marked on cut-outs that go along with the Sun's rotation
    turns on with it from the image of ``one`` to that of ``other``, two Frames: in
    arcsec along Solar X and Y, (so far in the image it leaves, so far in the one it
    comes to). It is as far as the middle of the earlier of the two turns, or that of
    the one if the other shows the whole Sun: there and back leads to where it was.
    Nowhere between two images of the whole Sun, or without a time."""
    nowhere = (0.0, 0.0), (0.0, 0.0)
    if not (one.seen and other.seen):
        return nowhere
    cut_outs = [
        frame for frame in (one, other) if min(np.multiply(frame.shape, pixel_sizes(frame.grid))) < 2 * frame.seen[2]
    ]
    if not cut_outs:
        return nowhere
    own = min(cut_outs, key=lambda frame: frame.time)
    seconds = ((other if own is one else one).time - own.time).total_seconds()
    there = turned(*own.pointing, own.seen, seconds, own.seen)
    by = tuple(float(new) - old for new, old in zip(there, own.pointing))
    if not all(map(math.isfinite, by)):  # (it looks past the Sun)
        return nowhere
    return (by, nowhere[1]) if own is one else (nowhere[0], (-by[0], -by[1]))


def why(error):
    """What ``error``, raised by reading an image, says to a user."""
    if isinstance(error, FileNotFoundError):
        return "The file is not there any more"
    if isinstance(error, IsADirectoryError):
        return "It is a folder, not an image"
    if isinstance(error, PermissionError):
        return "You have no permission to read it"
    # (CASA ends with the place in its code)
    text = re.sub(r"^Exception: |\s*\.\.\. thrown by .*", "", " ".join(str(error).split()))
    return DAMAGED if is_damaged(text) else text or type(error).__name__


def cut_short(path):
    """Whether the FITS file ``path`` ends before its headers say it does."""
    from astropy.io import fits

    with warnings.catch_warnings(record=True) as said:
        warnings.simplefilter("always")
        try:
            with fits.open(path) as hdul:
                len(hdul)  # (looks for every one of them)
        except Exception:  # (no FITS file, or not even a header)
            return False
    return any("truncated" in str(warning.message) for warning in said)


def read_frame(path):
    """The :class:`Frame` of the image ``path``, from its header alone. It
    never raises: ``error`` says what is wrong.

    ``time`` is None for an image without one (a date alone is none) and
    ``frequency`` for one that is of no frequency. A CASA image is opened with
    CASA, whose tools may not be used on two threads at once: call this on the
    main thread, or use :func:`read_frames`, which has them read in a process.
    """
    path = os.fspath(path)
    try:
        if is_casa_image(path):
            info = casa_info(path)
            names = [str(name) for name in info.summary["axisnames"]]
            shape = tuple(int(info.summary["shape"][axis]) for axis in sky_axes(names))
            when = record_time(info.csys_record)
            frequency, unit = plane_frequency(None, info.csys_record), info.brightness_unit
            planes = get_available_stokes(path)
            cell = _cell(3600 * pixel_steps(info.coordsys())) if sky_frame(path) else ()
        else:
            return header_frame(path, image_header(path))
        channels, beam = _channels(casa_planes(info)), bool(info.beam)
        return Frame(path, when, frequency, shape, unit_name(unit), tuple(planes), channels=channels, cell=cell, beam=beam)
    except Exception as e:
        return Frame(path, error=why(e))


def header_frame(path, header):
    """The :class:`Frame` of the FITS image ``path`` that has this ``header``
    (one of a server is read without its file). ``error`` says what is wrong
    with it."""
    try:
        kinds = [str(header.get(f"CTYPE{axis}", "")).strip().upper() for axis in (1, 2)]
        if header.get("NAXIS", 0) < 2:
            raise ValueError("There is no image in it")
        if any("TIME" in kind for kind in kinds) and any("FREQ" in kind for kind in kinds):
            raise ValueError("It is a dynamic spectrum, not an image")
        frequency, when = plane_frequency(header), utc_time(header_time(header))
        middle = pointing(header)
        return Frame(
            path,
            when,
            frequency,
            (int(header["NAXIS1"]), int(header["NAXIS2"])),
            unit_name(header.get("BUNIT")),
            tuple(offered_planes(fits_stokes_labels(header)) or ["I"]),
            origin=_origin(header) if frequency is None else (),
            channels=_channels(header_planes(header)),
            cell=_cell(sky_steps(header)),
            pointing=middle,
            seen=seen_from(header, when) if middle and when is not None else (),
            beam=bool(header.get("BMAJ")),
        )
    except Exception as e:
        return Frame(path, error=why(e))


def _cell(steps):
    """The Frame.cell of an image with the matrix ``steps`` (image_meta.sky_steps)."""
    return () if steps is None else tuple(round(float(step), 6) for step in np.ravel(steps))


def _channels(planes):
    """The Frame.channels of an image with these ``planes`` (planes.Planes)."""
    found = next((axis.frequencies for axis in planes.axes if axis.frequencies is not None), ())
    return (float(np.min(found)), float(np.max(found))) if len(found) else ()


def _origin(header):
    said = tuple(str(header.get(key, "")).strip().upper() for key in _ORIGIN_KEYS)
    return said if any(said) else ()


def read_frames(paths, workers=None, progress=None, cancelled=None, signed=None):
    """The :class:`Frame` of each of ``paths``, in their order.

    Frames are remembered by ``file_signature``, so that asking again after
    one new image arrived reads one header (one that could not be read is
    tried again). More than READ_HERE of them, and all CASA images, are read
    in ``workers`` processes (None: as many as ``series_pool.WORKERS``).
    ``progress(done, total)`` is called as they come. ``cancelled()`` is asked
    often: the frames not read when it says True have NOT_READ for ``error``.
    ``signed`` has their :func:`signatures`, if these are known already.
    """
    paths = [os.fspath(path) for path in paths]
    frames, unread = [None] * len(paths), []
    for place, signature in enumerate(signatures(paths) if signed is None else signed):
        frames[place] = _known_frame(signature, paths[place])
        if frames[place] is None:
            unread.append(place)

    done = itertools.count(len(paths) - len(unread))

    def took(place, signature, frame):
        frames[place] = frame
        remember_frame(signature, frame)
        report()

    def report():
        if progress is not None and paths:
            progress(next(done), len(paths))

    report()  # what was known already
    if len(unread) <= READ_HERE and not any(os.path.isdir(paths[place]) for place in unread):
        for place in unread:
            if cancelled is not None and cancelled():
                break
            took(place, file_signature(paths[place]), read_frame(paths[place]))
    else:
        asked = [paths[place] for place in unread]
        run = series_pool.run(MEASURE, "read_headers", asked, most=64, workers=workers, cancelled=cancelled)
        for at, found in run:
            signature, frame = found or (None, Frame(asked[at], error=LOST))
            took(unread[at], signature, frame)
    return [frame or Frame(path, error=NOT_READ) for path, frame in zip(paths, frames)]


def signatures(paths):
    """The file_signature of each of ``paths``, in their order."""
    first, rest = paths[:ASKING], paths[ASKING:]
    began = time.perf_counter()
    found = [file_signature(path) for path in first]
    if rest and time.perf_counter() - began > FAR * len(first):
        with ThreadPoolExecutor(ASKING) as threads:
            return found + list(threads.map(file_signature, rest))
    return found + [file_signature(path) for path in rest]


def _known_frame(signature, path):
    with _lock:
        frame = _frames.get(signature)
    return frame and frame._replace(path=path)


def remember_frame(signature, frame):
    """Keep ``frame`` for read_frames, as that of the file ``signature``."""
    if signature is None or frame.error:
        return
    with _lock:
        _frames[signature] = frame
        while len(_frames) > _FRAMES_KEPT:
            _frames.popitem(last=False)


# ---------------------------------------------------------------------------
# Their order in time and in frequency
# ---------------------------------------------------------------------------

# Frequencies nearer than this part of themselves are one, written with other
# digits; what is further apart in images of one time is a step from one
# channel to another
_ROUNDING = 1e-5
# In images of different times it may still be one channel: CASA gives its
# frequency as seen from the stars nearby (LSRK), and in the course of a year
# the direction to the Sun shifts that by as much as this
_SHIFT = 1.5e-4
# Frequencies further apart than this part of themselves are never one, however
# wide the only step is that images of one time show
_ALIKE = 5e-4
# Images further apart in time than this many cadences have a gap between them
_GAP = 2.5
_EPOCH = datetime(1970, 1, 1)


class Series:
    """The images of ``frames`` (:class:`Frame`, in any order) in time and in
    frequency. An image is meant by its index in ``frames``. A series does not
    change: when an image arrives, make another one.

    The rules:

    - Two images are at the same frequency when these agree to a tenth of the
      smallest step between channels, and to 5e-4 of themselves. The step is
      the smallest difference between images of one time, or between any two if
      no two are of one time. Differences below 1e-5 of the frequency are no
      step but rounding, and between images of different times those below
      1.5e-4 are none either: one channel can shift by as much. What
      ``frequencies`` has is the value most of them give.
    - Two images are at the same time when they are nearer than half the
      cadence, the median interval between images at the frequency of the one
      asked about. An image alone at its frequency takes the smallest cadence
      of the others, or 1 s.
    - An image without a time comes right after the one before it in
      ``frames`` (or first); without any times that is the order of
      ``frames``. Images without a frequency are followed among themselves.
    """

    def __init__(self, frames):
        self._frames = tuple(frames)
        self._frequencies, self._group, self._near = _by_frequency(self._frames)
        self._index = {}
        for index, frame in enumerate(self._frames):
            self._index.setdefault(os.path.abspath(frame.path), index)

        self._seconds = [
            None if frame.time is None else (frame.time - _EPOCH).total_seconds()
            for frame in self._frames
        ]
        # (time, how many without a time since)
        places, last = [], (-math.inf, 0)
        for seconds in self._seconds:
            last = (last[0], last[1] + 1) if seconds is None else (seconds, 0)
            places.append(last)
        groups = [-1 if group is None else group for group in self._group]
        self._order = sorted(range(len(places)), key=lambda i: (places[i], groups[i], i))
        self._at = {}  # which of the frequencies -> its images, in time order
        for index in self._order:
            self._at.setdefault(self._group[index], []).append(index)
        self._along = {}  # what turns_along says of some of them...
        self._beside = {}  # ...and side_by_side of two rows of them
        self._timed = {}  # the same with a time alone: (seconds, indices)
        for group, found in self._at.items():
            timed = [i for i in found if self._seconds[i] is not None]
            self._timed[group] = [self._seconds[i] for i in timed], timed
        steps = {group: self._intervals(found) for group, found in self._at.items()}
        self._cadences = {group: _median([s for *_pair, s in found]) for group, found in steps.items()}
        self._cadence = _median([s for found in steps.values() for *_pair, s in found])

    def __len__(self):
        return len(self._frames)

    @property
    def frames(self):
        """The frames it was made from, as a tuple in the order given."""
        return self._frames

    @property
    def frequencies(self):
        """The frequencies there are in Hz, as a tuple: sorted, each once."""
        return self._frequencies

    def index_of(self, path):
        """The index of the image ``path`` (the first, if it is there twice),
        or None. Paths are compared as absolute ones, links not followed."""
        return self._index.get(os.path.abspath(path))

    def frame_of(self, path):
        """The Frame of one of its files, None of any other."""
        index = self.index_of(path)
        return None if index is None else self._frames[index]

    def turns_along(self, index):
        """Whether the image ``index`` is one of several that go along with the
        Sun's rotation (turn_along)."""
        own = self._frames[index]
        if not own.pointing:
            return False
        like = own.grid, own.origin, self._group[index]
        if like not in self._along:
            others = (self._frames[i] for i in self._at[self._group[index]])
            self._along[like] = turn_along(
                [frame for frame in others if frame.origin == own.origin and same_places(frame.grid, own.grid, along=True)]
            )
        return self._along[like]

    def side_by_side(self, path, other):
        """Whether one place on the Sun is at the same pixels of two of its files,
        which go along with the rotation. Those of two instruments may have as many
        pixels of one size, and have been cut out round two places."""
        indices = self.index_of(path), self.index_of(other)
        if None in indices:
            return False
        grid, others = (self._frames[index].grid for index in indices)
        if not same_places(grid, others, along=True):
            return False
        rows = frozenset((self._frames[index].origin, self._group[index]) for index in indices)
        if len(rows) > 1 and (rows, grid) not in self._beside:
            self._beside[rows, grid] = self._of_one_place(*rows, grid)
        return len(rows) == 1 or self._beside[rows, grid]

    def centred_elsewhere(self, path):
        """The origins (Frame.origin) of those of its files that have as many pixels
        of one size as the file ``path``, which goes along with the Sun's rotation, but
        other places on the Sun at them."""
        index = self.index_of(path)
        if index is None or not self.turns_along(index):
            return frozenset()
        own, others = self._frames[index], {}
        for i in self._at[self._group[index]]:
            origin = self._frames[i].origin
            if origin != own.origin and origin not in others and same_places(own.grid, self._frames[i].grid, along=True):
                others[origin] = i
        return frozenset(
            origin for origin, i in others.items()
            if not (self.turns_along(i) and self.side_by_side(path, self._frames[i].path))
        )

    def _of_one_place(self, row, other, grid):
        """Whether the images of two rows, (origin, frequency) each, with this
        ``grid``, which go along with the Sun's rotation, are cut out round one place
        on it, to two pixels: by the two that were taken nearest to each other."""
        ones, others = (
            [
                i for i in self._timed[group][1]
                if self._frames[i].origin == origin and self._frames[i].seen and same_places(grid, self._frames[i].grid, along=True)
            ]
            for origin, group in (row, other)
        )
        times = np.array([self._seconds[i] for i in others])
        nearest = [int(np.abs(times - self._seconds[i]).argmin()) for i in ones]
        at = min(range(len(ones)), key=lambda k: abs(times[nearest[k]] - self._seconds[ones[k]]))
        one, another = self._frames[ones[at]], self._frames[others[nearest[at]]]
        apart = np.subtract(another.pointing, one.pointing) - np.add(*turned_between(one, another))
        return bool(np.hypot(*apart) <= 2 * max(pixel_sizes(grid)))

    def frequency_of(self, index):
        """Which of ``frequencies`` the image ``index`` is at, or None."""
        group = self._group[index]
        return None if group is None else self._frequencies[group]

    def times(self, frequency=None):
        """The indices of the images at ``frequency`` (one of ``frequencies``,
        or as near to one as images of one frequency are), in time order; none
        for another frequency. For None those of all images, the ones of one
        time by frequency."""
        if frequency is None:
            return list(self._order)
        return list(self._at.get(self._which(frequency), ()))

    def spectrum(self, index):
        """The indices of the images at the time of the image ``index``, by
        frequency: itself, and the one nearest in time of each other frequency
        that has one at the same time. An image without a time stands with all
        others without one if no two of those are of one frequency; otherwise,
        and without a frequency, it is alone."""
        own, when = self._group[index], self._seconds[index]
        if own is None:
            return [index]
        if when is None:
            others = [i for i, s in enumerate(self._seconds) if s is None and self._group[i] is not None]
            groups = {self._group[i]: i for i in others}
            return [groups[group] for group in sorted(groups)] if len(groups) == len(others) else [index]
        cadence = self._cadences[own]
        if cadence is None:
            cadence = min((c for c in self._cadences.values() if c is not None), default=1.0)
        found = []
        for group in range(len(self._frequencies)):
            near = index if group == own else self._nearest(group, when)
            if near is not None and (near == index or abs(self._seconds[near] - when) < cadence / 2):
                found.append(near)
        return found

    def step_time(self, index, n):
        """The image ``n`` further on in time than ``index`` at its frequency
        (back for a negative ``n``), or None past either end."""
        return _step(self._at[self._group[index]], index, n)

    def step_frequency(self, index, n):
        """The image ``n`` frequencies above ``index`` at its time (below for
        a negative ``n``), or None past either end of its :meth:`spectrum`."""
        return _step(self.spectrum(index), index, n)

    def cadence(self, frequency=None):
        """The median seconds between the images at ``frequency``, or for
        None between those at one frequency, whichever; None if no two of them
        are of different times. Images of one time (to 1 ms) count once."""
        if frequency is None:
            return self._cadence
        return self._cadences.get(self._which(frequency))

    def gaps(self, frequency=None, among=None):
        """Where images are missing at ``frequency``: the pairs of indices
        (before, after) of images that follow one another there and are more
        than 2.5 cadences apart. For None those of all images together, or of
        those ``among`` (their indices, in time order)."""
        steps = self._intervals(self.times(frequency) if among is None else among)
        cadence = self.cadence(frequency) if among is None else _median([seconds for *_pair, seconds in steps])
        if cadence is None:
            return []
        return [(before, after) for before, after, seconds in steps if seconds > _GAP * cadence]

    def _which(self, frequency):
        """The place in ``frequencies`` of the one ``frequency`` is, or -1."""
        if not self._frequencies:
            return -1
        group = min(range(len(self._frequencies)), key=lambda g: abs(self._frequencies[g] - frequency))
        nearest = self._frequencies[group]
        return group if abs(nearest - frequency) <= self._near(nearest) else -1

    def _nearest(self, group, when):
        """The image nearest in time to ``when`` (seconds) of one group."""
        seconds, indices = self._timed[group]
        at = bisect_left(seconds, when)
        near = [k for k in (at - 1, at) if 0 <= k < len(seconds)]
        return indices[min(near, key=lambda k: abs(seconds[k] - when))] if near else None

    def _intervals(self, indices):
        """(before, after, seconds) for the images ``indices``, in time order,
        that follow one another at different times."""
        timed = [i for i in indices if self._seconds[i] is not None]
        steps = ((a, b, self._seconds[b] - self._seconds[a]) for a, b in zip(timed, timed[1:]))
        return [step for step in steps if step[2] >= 1e-3]


def _median(values):
    return float(np.median(values)) if values else None


def _step(indices, index, n):
    at = indices.index(index) + n
    return indices[at] if 0 <= at < len(indices) else None


def _by_frequency(frames):
    """The frequencies of ``frames``, sorted; which of them each frame is at
    (None for none); and a function of a frequency: how near to it others are
    the same (see the rules of :class:`Series`)."""
    given = [frame.frequency for frame in frames]
    values = np.unique([f for f in given if f is not None])
    of_one_time = {}
    for frame in frames:
        if frame.time is not None and frame.frequency is not None:
            when = round((frame.time - _EPOCH).total_seconds(), 3)
            of_one_time.setdefault(when, set()).add(frame.frequency)
    least = _ROUNDING
    steps = [_smallest_step(sorted(found), least) for found in of_one_time.values() if len(found) > 1]
    step = min(steps, default=math.inf)
    if step == math.inf:
        least = _SHIFT
        step = _smallest_step(values, least)

    def near(frequency):
        part = step / 10 if step < math.inf else 0.0
        return max(least * frequency, min(part, _ALIKE * frequency))

    groups = []
    for value in values.tolist():
        if groups and value - groups[-1][0] <= near(value):
            groups[-1].append(value)
        else:
            groups.append([value])
    counts = Counter(given)
    frequencies = tuple(min(group, key=lambda f: (-counts[f], f)) for group in groups)
    place = {value: at for at, group in enumerate(groups) for value in group}
    return frequencies, [place.get(f) for f in given], near


def shared_frequencies(times, given):
    """The frequencies ``given`` of images of these ``times`` (either None where
    it is not known), as a :class:`Series` has them: one number for all of one
    channel, whose own shifts by some kHz over a day in the frame of the stars."""
    found, group, _near = _by_frequency([Frame("", *each) for each in zip(times, given)])
    return [None if at is None else found[at] for at in group]


def _smallest_step(values, least):
    """The smallest difference between two of the sorted ``values`` that is
    more than the part ``least`` of them, infinity if there is none."""
    values = np.asarray(values)
    following = np.searchsorted(values, values * (1 + least), side="right")
    steps = values[following[following < len(values)]] - values[following < len(values)]
    return float(steps.min()) if len(steps) else math.inf
