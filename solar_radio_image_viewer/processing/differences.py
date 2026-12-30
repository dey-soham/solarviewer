"""
One image less another: the one before it in time (a running difference) or a
chosen one (a base difference), or divided by that.

A :class:`Difference` is what a pane is asked to show. Which file its image is
compared with then, :class:`Beside` finds among the images it is stepped
through with. The rest is done where the image is read: an :class:`Against` is
one of the inputs of image_data.read_image, and what comes back says what the
image was compared with (:class:`Compared`), or why it was not. So a
difference is made in the worker process, and read ahead, as every image is.

Both images are taken as the viewer shows them: the same Stokes product, in
the unit shown, each pixel less the one at the same place. One whose pixels
lie elsewhere (another reference pixel, a view turned to the other sky frame,
or an image in RA/Dec taken when the Sun was elsewhere in the sky) is laid on
those of the image first (coordinates/same_place.py).
"""

import logging
import math
import os
import re
from contextlib import contextmanager
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from itertools import takewhile
from typing import NamedTuple, Optional

import numpy as np

from ..utils.reasons import because, clause
from ..utils.words import counted
from .fits_io import history_line, history_lines, is_fits, what_is_wrong
from .image_data import read_image
from .image_meta import (
    brightness_unit,
    casa_info,
    coordsys_from_record,
    fits_header,
    pixel_scales_deg,
    plane_frequency,
    sky_frame,
)
from .maps import unit_factor
from .planes import image_planes
from .rms import calm_noise
from .series import Series, difference, read_frame, read_frames
from .series_frames import same_places, turn_along
from .stokes import missing_planes, unit_name, uses_rms
from .temp_files import session_folder
from .workers import reason

logger = logging.getLogger(__name__)

# Images nearer in time than this are of one time (as in series_frames)
ONE_TIME = timedelta(milliseconds=1)
# How far apart the pixels of two images may lie, in pixels, to be taken as
# lying at the same places
SAME_PLACE = 0.01
# How fast the Sun goes through the sky, at most (degrees in a second), and how
# many pixels it may have gone between two images for them to be subtracted as
# they are: that leaves a hundredth of a source as wide as the beam, at its sides
SUN_SPEED = 1.02 / 86400
SUN_NEAR = 0.05
FRAMES = {"solar": "Solar XY", "radec": "RA/Dec"}


# What a NotAlike says of the base itself
IS_BASE = "the others are compared with this one"


class NotAlike(Exception):
    """An image cannot be compared, or there is nothing to compare it with.
    Its text says why, in words that go on from a "·"."""


class Difference(NamedTuple):
    """What a pane shows in the place of the image itself."""

    kind: str  # as series.difference has them: "running", "base" or "ratio" (to a base)
    # A running one: the image this many images before...
    steps: int = 1
    seconds: float = 0.0  # ...or, if not 0, the one this long before
    # The base: its file as the user opened it, and of a cube its plane; ""
    # is the first image in time
    base: str = ""
    plane: int = 0


class Against(NamedTuple):
    """What an image is to be compared with, for the process that reads it."""

    difference: Difference
    path: str = ""  # the other image; "" where there is none, and
    none: str = ""  # why there is none
    signature: Optional[tuple] = None  # file_signature of the other image, as it is now
    # (path, plane) the image was opened from, where the one read is a copy of
    # it in another sky frame or unit
    source: Optional[tuple] = None


class Side(NamedTuple):
    """One of the two images of a difference."""

    path: str
    plane: int = 0  # of a cube
    time: Optional[datetime] = None  # UTC, naive
    frequency: str = ""  # "110.74 MHz"
    plane_title: str = ""  # what its title says of its plane
    origin: tuple = ()  # what tells its instrument from others, of an image without a frequency


class Compared(NamedTuple):
    """What the pixels of a difference are."""

    kind: str  # as in Difference
    own: Side  # the image shown
    other: Side  # what was taken from it, or what it was divided by
    laid: str = ""  # by what the other was laid on the pixels of the one, "the Sun" or "the sky"; "" as it was


# What stands between the two in a title, and where there is little room
WORDS = {"running": "minus", "base": "minus", "ratio": "divided by"}
SIGNS = {"running": "−", "base": "−", "ratio": "/"}


class Words(NamedTuple):
    """What the title of a difference says of the two images: "x minus y" for
    each thing they differ in, "" for one they have in common."""

    times: str = ""  # "2023-03-10 13:25:05.6 minus 13:25:00.3 UTC"
    frequencies: str = ""  # "120.00 minus 110.74 MHz"
    planes: str = ""  # "Plane 3 / 4 minus Plane 2 / 4"
    files: str = ""  # "b.fits minus a.fits", where nothing else tells them apart
    short: str = ""  # "minus 13:25:00.3 UTC", what stands behind the name of the image
    clocks: str = ""  # "13:25:05 − 13:25:00", the times for the header of a pane

    @property
    def title(self):
        """What they differ in, one after another."""
        return " · ".join(filter(None, [self.times, self.frequencies, self.planes, self.files]))


def in_words(compared, decimals=0):
    """The :class:`Words` of a :class:`Compared`: its times to so many ``decimals`` of a
    second, or to those that tell them apart."""
    word, own, other = WORDS[compared.kind], compared.own, compared.other
    times = frequencies = planes = clocks = ""
    short = []
    if None not in (own.time, other.time) and own.time != other.time:
        when, before = _told_apart(own.time, other.time)
        day = f"{other.time:%Y-%m-%d} " if own.time.date() != other.time.date() else ""
        clock, clock_before = (_clock(time, decimals) for time in (own.time, other.time))
        if not day and clock == clock_before:
            clock, clock_before = when, before
        clocks = f"{clock} {SIGNS[compared.kind]} {day}{clock_before}"
        when, before = max(when, clock, key=len), day + max(before, clock_before, key=len)
        times = f"{own.time:%Y-%m-%d} {when} {word} {before} UTC"
        short.append(f"{before} UTC")
    if own.frequency and other.frequency and own.frequency != other.frequency:
        number, _, unit = own.frequency.rpartition(" ")
        both = other.frequency.endswith(f" {unit}")
        frequencies = f"{number if both else own.frequency} {word} {other.frequency}"
        short.append(other.frequency)
    if not short and own.plane_title != other.plane_title:
        planes = f"{own.plane_title} {word} {other.plane_title}"
        short.append(other.plane_title)
    files = ""
    if not short or own.origin != other.origin:
        names = [_name(side.path) for side in (own, other)]
        files = f" {word} ".join(names)
        short = [names[1]]
    return Words(times, frequencies, planes, files, f"{word} {' · '.join(short)}", clocks)


def history(compared):
    """What the header of a file of a difference says of it, line by line."""
    ratio, own, other = compared.kind == "ratio", compared.own, compared.other
    lines = [f"{'Ratio' if ratio else 'Difference'} {SAVED}"]
    for word, side in (("Image", own), ("Divided by" if ratio else "Minus", other)):
        when = side.time and side.time.isoformat(timespec="milliseconds")
        frequency = side.frequency if own.frequency != other.frequency else ""
        lines.append(f"{word}: {', '.join(filter(None, [_name(side.path), side.plane_title, frequency, when]))}")
    if compared.laid:
        lines.append(f"The second laid on the pixels of the first by {compared.laid}")
    return [history_line(line) for line in lines]


SAVED = "of two images, saved with SolarViewer"
# (a name can have commas of its own: what ``history`` puts behind it, read from the end)
_SAVED_SIDE = re.compile(
    r"(?:Image|Minus|Divided by): (?P<path>.*?)(?:,\s*(?P<plane_title>\w+ [\d,]+ / [\d,]+))?"
    r"(?:,\s*(?P<frequency>[\d.]+ [^\s,]+))?(?:,\s*(?P<time>\d{4}-\d\d-\d\dT[\d:.]+))?$"
)


def saved_difference(header):
    """What the image of the FITS ``header`` is the difference of (a Compared,
    without the folders of the two), where it was saved as one: its HISTORY
    has the words of ``history``. None of any other."""
    if header is None or not any(SAVED in str(card) for card in header.get("HISTORY", ())):
        return None
    lines = history_lines(header)
    first = max(at for at, line in enumerate(lines) if line.endswith(SAVED))  # (that of a difference of differences)
    found = [_SAVED_SIDE.match(line) for line in lines[first + 1 : first + 3]]
    if len(found) < 2 or not all(found):
        return None
    sides = []
    for side in found:
        said = {name: text for name, text in side.groupdict().items() if text}
        if "time" in said:
            said["time"] = datetime.fromisoformat(said["time"])
        sides.append(Side(**said))
    return Compared("ratio" if lines[first].startswith("Ratio") else "base", *sides)


def _name(path):
    return os.path.basename(path.rstrip("/"))


def _clock(time, decimals):
    """The time of the day to so many ``decimals`` of a second, cut as the strip has it (ui.timeline.time_text)."""
    text = f"{time + timedelta(microseconds=1):%H:%M:%S.%f}"
    return text[: 9 + decimals] if decimals else text[:8]


def _told_apart(time, other):
    """The two as times of the day, with the digits that tell them apart."""
    if not time.microsecond and not other.microsecond:
        return f"{time:%H:%M:%S}", f"{other:%H:%M:%S}"
    away = abs(time - other)
    digits = next((n for n, step in ((-5, 1e5), (-3, 1e3)) if away >= timedelta(microseconds=step)), None)
    return f"{time:%H:%M:%S.%f}"[:digits], f"{other:%H:%M:%S.%f}"[:digits]


# ---------------------------------------------------------------------------
# Which image it is compared with
# ---------------------------------------------------------------------------

# Of a folder of more images than this, only the headers of so many of them
# before and after an image are read to find the one before it
NEAR = 1000


class Beside:
    """The images ``files`` that one is stepped through with, in time."""

    def __init__(self, files, series=None):
        self.files = files
        self._series = series  # of all of them, or as many as were needed
        self._first = 0  # the first of the files that is in it
        self._places = {}  # path -> where it is among them, once that is needed

    def knows(self, path):
        """Whether image_for has all it can need for the image ``path``, and
        reads nothing."""
        return self._ready(path, whole=True)

    def series_of(self, path):
        """(the Series of all the files, which of it the image ``path`` is), None
        until their headers are read."""
        return (self._series, self._series.index_of(path)) if self.knows(path) else None

    def image_for(self, path, asked):
        """The path of the image the image ``path`` is compared with as the
        Difference ``asked`` has it. It reads the headers it needs: call it
        on a thread, unless it ``knows`` the image. Raises NotAlike if there
        is none."""
        if asked.base and not self.knows(path):
            pair = Series(read_frames([path, asked.base]))
            if None in (pair.frequency_of(0), pair.frequency_of(1)) or len(pair.frequencies) == 1:
                return asked.base  # (whatever else there is)
        running = asked.kind == "running"
        for whole in (False, True) if running else (True,):
            if not self._ready(path, whole):
                self._read_round(path, whole)
            series = self._series
            index = series.index_of(path)
            whole = whole or len(series) >= len(self.files)
            if not (whole or self._near_enough(index, asked)):
                continue
            try:
                return image_before(series, index, asked) if running else base_for(series, index, asked.base)
            except NotAlike:
                if whole:
                    raise

    def _ready(self, path, whole):
        """Whether the series at hand has the image ``path`` with enough of
        those before it, or all of them."""
        if self._series is None or self._series.index_of(path) is None:
            return False
        if whole:
            return len(self._series) >= len(self.files)
        return self._first == 0 or self._place(path, len(self.files)) - self._first >= NEAR // 2

    def _place(self, path, other=None):
        """Where the image ``path`` is among the files, ``other`` if it is
        none of them."""
        if not self._places:
            self._places = {os.path.abspath(file): place for place, file in enumerate(self.files)}
        return self._places.get(os.path.abspath(path), other)

    def _read_round(self, path, whole):
        place = self._place(path)
        first, last = 0, len(self.files)
        if place is not None and not whole and last > 2 * NEAR:
            first, last = max(0, place - NEAR), min(last, place + NEAR)
        files = self.files[first:last] + ([path] if place is None else [])
        self._first, self._series = first, Series(read_frames(files))

    def _near_enough(self, index, asked):
        """Whether the image before the image ``index`` can only be in the
        series at hand, a part of the files: they are named in the order of
        their times, and it reaches back far enough."""
        series = self._series
        order = series.times(series.frequency_of(index))
        if order != sorted(order):
            return False
        since, when = series.frames[order[0]].time, series.frames[index].time
        return not asked.seconds or (
            None not in (since, when) and (when - since).total_seconds() > 1.5 * asked.seconds
        )


def image_before(series, index, asked):
    """The path of the image that comes before the image ``index`` of a
    :class:`series.Series` as the running difference ``asked`` has it: the one
    so many images before it in time, or so many seconds, among those of its
    frequency (or instrument), size and unit. Of several of one time (exports
    beside the images they were made from) it is the one named most like it.
    Where there are none but of another size or unit it is one of these: the
    comparison says what is the matter with it. Raises NotAlike if there is none."""
    own = series.frames[index]
    order, alike = _its_kind(series, index)
    earlier = _by_time(series, (i for i in reversed(order[: order.index(index)]) if alike(i)))
    at = _at_frequency(series, index)
    if asked.seconds:
        if own.time is None:
            raise NotAlike("the image does not say when it was taken")
        nearest, least = None, asked.seconds / 2
        for together in earlier:
            when = series.frames[together[0]].time
            away = math.inf if when is None else abs((own.time - when).total_seconds() - asked.seconds)
            if away <= least:
                nearest, least = together, away
            elif nearest is not None:
                break  # (they only get further away)
        if nearest is None:
            raise NotAlike(f"there is no image about {asked.seconds:g} s before this one{at}")
        return _named_like(series, index, nearest)
    found = 0
    for found, together in enumerate(earlier, 1):
        if found == asked.steps:
            return _named_like(series, index, together)
    if not found:
        same = (i for i in reversed(order[: order.index(index)]) if series.frames[i].origin == own.origin)
        for together in _by_time(series, (i for i in same if not _one_time(series.frames[i], own))):
            return _named_like(series, index, together)
        raise NotAlike(f"there is no image before this one{at}")
    raise NotAlike(f"there {_are(found, 'image')} before this one{at}, not {asked.steps}")


def base_for(series, index, base):
    """The path of the image to compare the image ``index`` of a
    :class:`series.Series` with when ``base`` (a path) was chosen: that one,
    or, where the image is at another frequency, the one there of the base's
    time, if there is one. For "" the first image in time of its frequency,
    size and unit. Raises NotAlike if the image is the base itself."""
    if not base:
        order, alike = _its_kind(series, index)
        first = next(_by_time(series, (i for i in order if i == index or alike(i))))
        return _named_like(series, index, first)
    chosen = series.index_of(base)
    here = series.frequency_of(index)
    if chosen is None or here is None or series.frequency_of(chosen) in (None, here):
        return base
    there = [i for i in series.spectrum(chosen) if series.frequency_of(i) == here]
    if not there:
        return base
    times, at = series.times(here), there[0]

    def then(i):
        return i == at or _one_time(series.frames[i], series.frames[at])

    place = times.index(at)  # (those of its time are beside it)
    together = [*takewhile(then, reversed(times[:place])), *takewhile(then, times[place:])]
    if index not in together:
        return _named_like(series, index, together)
    if len(together) < len(times):
        # (of the base's time in a series: what the later ones are less)
        raise NotAlike(f"{IS_BASE} at {here / 1e6:.2f} MHz")
    return base


def _its_kind(series, index):
    """The images of ``series`` at the frequency of the image ``index``, in
    time order, and a function that tells whether one of them can stand
    beside it."""
    own, frequency = series.frames[index], series.frequency_of(index)
    if frequency is not None:
        order = series.times(frequency)
    else:
        order = [i for i in series.times() if series.frequency_of(i) is None]

    def alike(i):
        frame = series.frames[i]
        like = (frame.shape, frame.unit, frame.origin) == (own.shape, own.unit, own.origin)
        return like and not frame.error and not _one_time(frame, own)

    return order, alike


def _one_time(frame, other):
    return None not in (frame.time, other.time) and abs(frame.time - other.time) < ONE_TIME


def _by_time(series, indices):
    """``indices``, which run along time or against it, as lists of those of
    one time."""
    together = []
    for i in indices:
        if together and not _one_time(series.frames[i], series.frames[together[0]]):
            yield together
            together = []
        together.append(i)
    if together:
        yield together


def _named_like(series, index, indices):
    """The path of the one of ``indices`` with the name most like that of the
    image ``index``."""
    name = os.path.basename(series.frames[index].path)
    paths = [series.frames[i].path for i in sorted(indices)]
    return max(paths, key=lambda path: SequenceMatcher(None, name, os.path.basename(path)).ratio())


def _at_frequency(series, index):
    """" at 110.74 MHz", of an image of a series of several frequencies."""
    frequency = series.frequency_of(index)
    several = frequency is not None and len(series.frequencies) > 1
    return f" at {frequency / 1e6:.2f} MHz" if several else ""


def _are(count, what):
    return f"{'is' if count == 1 else 'are'} only {counted(count, what)}"


# ---------------------------------------------------------------------------
# Comparing it, in the process that reads it
# ---------------------------------------------------------------------------


def compare(read, against, imagename, threshold, rms_box, target_size, sun_radius):
    """``read``, the ImageRead of ``imagename`` made with these inputs of
    read_image, with the difference ``against`` asks for as its pixels and
    what they were compared with as its ``compared``. If they cannot be
    compared it is as it was, and ``refused`` says why."""
    source, plane = against.source or (imagename, read.plane)
    try:
        if against.path and (error := read_frame(against.path).error):
            raise NotAlike(because(f"{_name(against.path)} cannot be read", clause(what_is_wrong(against.path)[0].rstrip(".") or error)))
        path, at = other_plane(source, plane, against)
        inputs = threshold, rms_box, target_size, sun_radius
        return _compared(read, against.difference.kind, imagename, (source, plane), (path, at), inputs)
    except NotAlike as e:
        refused = str(e)
    except Exception as e:
        logger.warning(f"{imagename} was not compared with {against.path}: {e}", exc_info=True)
        other = against.path or source
        what = "cannot be read" if what_is_wrong(other)[0] else "could not be compared with this image"
        refused = because(f"{_name(other)} {what}", clause(reason(e, other)))
    return read._replace(refused=refused)


def other_plane(source, plane, against):
    """The (path, plane) the ``plane`` of the image ``source`` is compared
    with. In a cube of times the image before is in the cube itself. A cube
    of channels is compared channel by channel with that of another time; the
    channels of the base's own cube with the one that was chosen."""
    asked, planes = against.difference, image_planes(source)
    place = planes.place(plane) if planes.axes else []
    if asked.kind == "running":
        for which, axis in enumerate(planes.axes):
            if axis.kind == "Time":
                place[which] = _time_before(axis, place[which], asked)
                return source, planes.number(place)
    if not against.path:
        raise NotAlike(against.none)
    others = image_planes(against.path)
    same_planes = [axis.size for axis in others.axes] == [axis.size for axis in planes.axes]
    if asked.kind == "running":
        if not same_planes:
            raise NotAlike(f"{_name(against.path)} has {_planes(others)}, this image {_planes(planes)}")
        return against.path, plane
    at = chosen = min(asked.plane, len(others) - 1)
    if same_planes and planes.axes:
        of_base = others.place(chosen)
        at = others.number([
            there if axis.kind == "Time" else here for axis, there, here in zip(others.axes, of_base, place)
        ])
    if os.path.abspath(against.path) == os.path.abspath(source):
        at = chosen if at == plane else at
        if at == plane:
            raise NotAlike(IS_BASE)
    return against.path, at


def _planes(planes):
    return f"{len(planes)} {planes.kind.lower()}s" if planes.axes else "one plane"


def _time_before(axis, at, asked):
    """The step along an ``axis`` of times that comes before ``at``."""
    values = range(axis.size) if axis.values is None else [float(value) for value in axis.values]
    earlier = sorted((i for i in range(axis.size) if values[i] < values[at]), key=lambda i: -values[i])
    if not earlier:
        raise NotAlike("this is the first time of the cube")
    if asked.seconds:
        if axis.epoch is None:
            raise NotAlike("the cube does not say when its images were taken")
        away = {i: abs(values[at] - values[i] - asked.seconds) for i in earlier}
        nearest = min(earlier, key=away.get)
        if away[nearest] > asked.seconds / 2:
            raise NotAlike(f"there is no image about {asked.seconds:g} s before this one in the cube")
        return nearest
    if len(earlier) < asked.steps:
        raise NotAlike(f"there {_are(len(earlier), 'time')} before this one in the cube, not {asked.steps}")
    return earlier[asked.steps - 1]


def _compared(read, kind, imagename, shown, compared_with, inputs):
    """compare's work: ``imagename`` shows ``shown``, the (path, plane) of an
    image, and is ``compared_with`` that of another."""
    (source, own_plane), (path, plane), stokes = shown, compared_with, read.stokes
    if kind == "ratio" and stokes == "PANG":
        raise NotAlike("an angle has no ratio")
    own, other, name = read_frame(source), read_frame(path), _name(path)
    if None not in (own.shape, other.shape) and own.shape != other.shape:
        raise NotAlike("{} has {:,} × {:,} pixels, this image {:,} × {:,}".format(name, *other.shape, *own.shape))
    lacks = missing_planes(stokes, other.planes)
    if lacks:
        raise NotAlike(f"{name} has no Stokes {' and '.join(lacks)}")
    if not uses_rms(stokes) and own.unit != other.unit:
        raise NotAlike(f"{name} is in {other.unit or 'no unit'}, this image in {own.unit or 'no unit'}")

    sides = side_of(source, own_plane), side_of(path, plane)
    reference, laid = _read_like(path, plane, (imagename, read.plane), source, sun_moved(*sides), stokes, *inputs)
    if reference.shape != read.pix.shape:
        raise NotAlike(f"{name} is read in other pixels than this image")
    pix = pixels_compared(read.pix, reference, kind, stokes, of_light=own.of_light)
    return read._replace(pix=pix, compared=Compared(kind, *sides, laid))


def pixels_compared(pix, reference, kind, stokes, of_light):
    """``pix`` less ``reference`` or divided by it, as a Difference of that
    ``kind`` has them: both [x, y], of the ``stokes`` product, and of images
    ``of_light`` or of a radio frequency."""
    # (an image of light reaches to its edges: no box there has but noise)
    floor = 3 * calm_noise(reference) if kind == "ratio" and of_light else None
    pix = difference(pix, reference, kind, floor)
    if stokes == "PANG":  # (angles of directions without a sense: 89 and -89 degrees are 2 apart)
        pix = (pix + 90) % 180 - 90
    return pix


def side_of(path, plane):
    """The ``plane`` of the image ``path`` as a :class:`Side`."""
    planes, frame = image_planes(path), read_frame(path)
    frequency = planes.frequency_text(plane) if planes.axes else ""
    if not frequency and frame.frequency is not None:
        frequency = f"{frame.frequency / 1e6:.2f} MHz"
    return Side(
        path, plane, planes[plane].time or frame.time, frequency, planes.title(plane),
        () if frequency else frame.origin,
    )


def _read_like(path, plane, shown, source, moved, stokes, threshold, rms_box, target_size, sun_radius):
    """The pixels of the ``plane`` of the image ``path`` as ``shown``, an
    image and its plane, is: at the same places, and in its unit, both of
    which can be others than those of ``source``, the file that was opened.
    And by what they were laid on its pixels (see laid_on)."""
    with laid_on(path, plane, shown, source, moved) as (reference, at, laid):
        read = read_image(reference, stokes, threshold, rms_box, target_size, None, sun_radius, at)
    unit = unit_name(brightness_unit(shown[0]))
    if uses_rms(stokes) or unit == unit_name(brightness_unit(source)):
        return read.pix, laid
    return read.pix * unit_factor(path, _header(path), "K" if unit == "K" else "Jy/beam"), laid


@contextmanager
def laid_on(path, plane, shown, source, moved):
    """(a file, the number of a plane in it, by what it was laid there): the
    ``plane`` of the image ``path`` at the places of the pixels of ``shown``,
    an image and its plane, which is ``source`` or a copy of that in the other
    sky frame. It is itself, laid by "", where its pixels lie there and the
    Sun has not ``moved`` between them; else a file that goes when the block
    ends. Raises NotAlike if it cannot be laid there."""
    turned = shown[0] != source and sky_frame(shown[0]) != sky_frame(source)
    if not turned and (_same_pixels(path, source) or _turned_along(path, source)) and not moved:
        yield path, plane, ""
        return
    from ..coordinates.same_place import lay_on

    with session_folder("reference") as folder:
        reference = os.path.join(folder, "reference.fits")
        laid = lay_on(path, plane, *shown, reference)
        yield reference, 0, laid


def _header(path):
    """What a unit is changed by, as a FITS header has it, also of a CASA image."""
    if is_fits(path):
        return fits_header(path)
    info = casa_info(path)
    return {"BUNIT": info.brightness_unit, "FREQ": plane_frequency(None, info.csys_record)}


def sun_moved(own, other):
    """Whether the Sun went so far through the sky between two images (each a
    Side) that it is seen: at one RA and Dec they show other places of it. In
    Solar X/Y they do not."""
    if None in (own.time, other.time) or sky_frame(own.path) != "radec":
        return False
    apart = abs((own.time - other.time).total_seconds()) * SUN_SPEED
    try:
        return apart > SUN_NEAR * min(pixel_scales_deg(coordsys_from_record(casa_info(own.path).csys_record)))
    except Exception:  # (CASA cannot read it: see _same_pixels)
        return False


def _same_pixels(path, source):
    """Whether the pixels of the images ``path`` and ``source``, of one size,
    lie at the same places on the sky (those of an image without coordinates
    are taken to). Raises NotAlike if they are in different frames."""
    frames = sky_frame(path), sky_frame(source)
    if None in frames:
        return True
    if frames[0] != frames[1]:
        raise NotAlike(f"{_name(path)} is in {FRAMES[frames[0]]}, this image in {FRAMES[frames[1]]}")
    try:
        one, other = (_sky_part(casa_info(file).csys_record) for file in (path, source))
    except Exception:  # (CASA cannot read one of them: it has no coordinates here)
        return True
    if None in (one, other):
        return one is other
    if any(list(np.ravel(one.get(key, ""))) != list(np.ravel(other.get(key, ""))) for key in ("projection", "units")):
        return False
    step = np.abs(other["cdelt"][:2])
    reach = max(read_frame(source).shape or (1,))
    return bool(
        np.all(np.abs(np.subtract(one["crpix"], other["crpix"])[:2]) < SAME_PLACE)
        and np.all(np.abs(np.subtract(one["crval"], other["crval"])[:2]) < SAME_PLACE * step)
        and np.all(np.abs(np.subtract(one["cdelt"], other["cdelt"])[:2]) * reach < SAME_PLACE * step)
        and np.all(np.abs(np.subtract(one["pc"], other["pc"])[:2, :2]) * reach < SAME_PLACE)
    )


def _turned_along(path, source):
    """Whether the images ``path`` and ``source`` went along with the Sun's
    rotation from the one to the other, so far that the same pixels are nearer
    to one place on its surface than the same Solar X and Y."""
    frames = read_frame(path), read_frame(source)
    return same_places(*(frame.grid for frame in frames)) and turn_along(frames)


def _sky_part(record):
    """The part of a coordsys ``record`` that is of the sky axes, or None."""
    if "direction0" in record:
        return record["direction0"]
    return next((part for name, part in record.items() if name.startswith("linear") and len(part["crpix"]) > 1), None)
