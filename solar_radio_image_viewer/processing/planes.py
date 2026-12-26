"""
The planes of a cube: the images it holds one behind the other, along its axes
that are neither the sky's nor Stokes (frequency, wavelength, velocity, time, or
one whose name says nothing). The viewer shows one of them at a time.

A plane is meant by one number, from 0. They are counted along the first of
these axes, then along the next, in the file's order: all channels of the
first time, then those of the second.
"""

import math
import os
import re
from collections.abc import Sequence
from copy import deepcopy
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

import numpy as np

from .fits_io import image_stem, is_casa_image, is_fits
from .image_meta import (
    OTHER_SPECTRAL_AXES,
    casa_info,
    channel_frequencies,
    image_header,
    header_time,
    record_time,
    set_time,
    sky_axes,
    to_ten_microseconds,
    utc_time,
)

_MJD_0 = datetime(1858, 11, 17)


class PlaneUnavailable(RuntimeError):
    """The image has no plane of the number asked for."""


def place_of(plane, sizes):
    """Where the plane of this number lies along axes of these ``sizes``, one
    number (from 0) for each. Raises PlaneUnavailable."""
    count = math.prod(sizes)
    if not 0 <= plane < count:
        held = f"it has {count}" if count > 1 else "it is no cube"
        raise PlaneUnavailable(f"The image has no plane {plane + 1}: {held}.")
    place = []
    for size in sizes:
        plane, at = divmod(plane, size)
        place.append(at)
    return place


class Plane(NamedTuple):
    """One of the planes of an image."""

    index: int  # its number, from 0
    name: str  # "Channel 3 / 64", "Time 2 / 9", "Plane 7 / 12"; "" of an image that is no cube
    value: str  # "102.30 MHz", "1393.75 Å", "13:25:05.6 UTC", "12.5 km/s"; "" where the file does not say
    frequency: Optional[float]  # Hz, along an axis of frequencies
    time: Optional[datetime]  # UTC, naive, along an axis of times

    @property
    def label(self):
        """"Channel 3 / 64 · 102.30 MHz"."""
        return " · ".join(text for text in (self.name, self.value) if text)


class PlaneAxis(NamedTuple):
    """An axis planes lie along, longer than one."""

    number: int  # among the axes of the file, from 1 as in FITS keywords
    kind: str  # what a step along it is called: "Channel", "Time" or "Plane"
    size: int
    values: Optional[np.ndarray] = None  # at each step: Hz, seconds from ``epoch``, or in ``unit``
    unit: str = ""
    epoch: Optional[datetime] = None  # of an axis of times

    @property
    def frequencies(self):
        """In Hz, or None."""
        return self.values if self.unit == "Hz" else None

    @property
    def quantity(self):
        """What its values are: "frequency", "wavelength", "velocity", "time",
        or "" for anything else."""
        if self.epoch is not None:
            return "time"
        return {"Hz": "frequency", "km/s": "velocity"}.get(self.unit, "wavelength" if self.unit in _LIGHT else "")

    def time(self, at):
        """The time (UTC, naive) at step ``at``, or None."""
        if self.epoch is None:
            return None
        return to_ten_microseconds(self.epoch + timedelta(seconds=float(self.values[at])))

    def text(self, at):
        """Its value at step ``at`` in words, with the digits that tell it
        from its neighbours; "" where the file has none."""
        if self.values is None:
            return ""
        if self.epoch is not None:
            days = self.time(at).date() != self.time(0).date() or self.time(-1).date() != self.time(0).date()
            clock = self.time(at).strftime("%H:%M:%S.%f")[: 9 + decimals(self.values, 1)]
            return f"{self.time(at):%Y-%m-%d} {clock} UTC" if days else f"{clock} UTC"
        if self.unit == "Hz":
            return f"{self.values[at] / 1e6:.{decimals(self.values / 1e6, 2)}f} MHz"
        if self.unit in _LIGHT:
            return f"{self.values[at]:.{decimals(self.values, 1)}f} {self.unit}"
        return f"{self.values[at]:.7g} {self.unit}".strip()

    def nearest(self, value):
        """The step at which the values come nearest to ``value``, or None
        when that lies more than a step beyond them."""
        steps = np.abs(np.diff(self.values))
        if not self.values.min() - steps.max() <= value <= self.values.max() + steps.max():
            return None
        return int(np.argmin(np.abs(self.values - value)))


# The units of the wavelengths of light, and what is typed for them
_LIGHT = {"Å": ("å", "a", "aa", "angstrom"), "nm": ("nm",), "µm": ("µm", "um", "micron")}


def decimals(values, fewest):
    """How many digits after the point tell ``values`` apart, and one more."""
    step = float(np.min(np.abs(np.diff(values))))
    # (1393.3 - 1393.2 is a little less than 0.1)
    return min(6, max(fewest, 1 - math.floor(math.log10(step) + 1e-6))) if step > 0 else fewest


class Planes(Sequence):
    """The planes of an image in their order, each a :class:`Plane`: one
    without a name of an image that is no cube."""

    def __init__(self, axes=()):
        self.axes = tuple(axes)

    def __len__(self):
        return math.prod(axis.size for axis in self.axes)

    def place(self, index):
        """Where the plane lies along each of the ``axes``."""
        return place_of(index, [axis.size for axis in self.axes])

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        index = range(len(self))[index]
        found = list(zip(self.axes, self.place(index)))
        frequency = next((float(axis.frequencies[at]) for axis, at in found if axis.frequencies is not None), None)
        return Plane(
            index,
            f"{self.kind} {index + 1:,} / {len(self):,}" if found else "",
            " · ".join(filter(None, (axis.text(at) for axis, at in found))),
            frequency,
            next((axis.time(at) for axis, at in found if axis.epoch is not None), None),
        )

    def channel(self, index):
        """The number (from 0) of the channel the plane is of, 0 of an image
        without channels."""
        of = zip(self.axes, self.place(index))
        return next((at for axis, at in of if axis.kind == "Channel"), 0)

    @property
    def kind(self):
        """What one of them is called: "Channel", "Time", or "Plane" (also
        where they lie along several axes)."""
        return self.axes[0].kind if len(self.axes) == 1 else "Plane"

    def frequency_text(self, index):
        """"102.30 MHz" with the digits that tell it from the other channels,
        or "" of a plane without one of its own."""
        of = zip(self.axes, self.place(index))
        return next((axis.text(at) for axis, at in of if axis.frequencies is not None), "")

    def title(self, index):
        """What a title says of the plane beside its time and frequency:
        "Channel 3 / 64", with its value where that is of another kind
        ("Plane 2 / 4 · 6 km"); "" of an image that is no cube."""
        of = zip(self.axes, self.place(index))
        others = [axis.text(at) for axis, at in of if axis.frequencies is None and axis.epoch is None]
        return " · ".join(filter(None, [self[index].name, *others]))

    def find(self, text, near=0):
        """The number of the plane that ``text`` means, as a user types it:
        its number ("3", from 1), a frequency ("102.3", in MHz unless it
        says; the nearest channel), a wavelength or a velocity (in the unit
        they are shown in) or a time of the day ("13:25:05"). Along axes
        ``text`` says nothing of, the place is that of the plane ``near``.
        Raises ValueError with what is wrong, for the user."""
        text = text.strip().replace(",", ".")  # (many write a comma for the point)
        if re.fullmatch(r"\d+", text) and 1 <= int(text) <= len(self):
            return int(text) - 1
        place = self.place(near)
        for which, axis in enumerate(self.axes):
            value = _typed(text, axis, axis.time(place[which]))
            if value is None:
                continue
            at = axis.nearest(value)
            if at is None:
                # (they may run down)
                first, last = sorted((0, -1), key=lambda end: axis.values[end])
                raise ValueError(f"The {axis.kind.lower()}s are from {axis.text(first)} to {axis.text(last)}")
            place[which] = at
            return self.number(place)
        raise ValueError(f"Type {self.asked_for}")

    @property
    def in_time(self):
        """Whether they are of several times."""
        return any(axis.epoch is not None for axis in self.axes)

    def series_of(self, index):
        """The planes to go through from the plane ``index``: those that are
        what it is but for the time, in the order of that, or all of them,
        where they are of one time. (Their numbers, the time or None of each.)"""
        if not self.in_time:
            return list(range(len(self))), [None] * len(self)
        which = next(at for at, axis in enumerate(self.axes) if axis.epoch is not None)
        axis, place = self.axes[which], self.place(index)
        order = np.argsort(axis.values, kind="stable")
        return (
            [self.number([*place[:which], int(at), *place[which + 1 :]]) for at in order],
            [axis.time(at) for at in order],
        )

    def number(self, place):
        """The number of the plane at ``place`` along the axes."""
        number = 0
        for axis, at in zip(reversed(self.axes), reversed(place)):
            number = number * axis.size + at
        return number

    @property
    def asked_for(self):
        """What find takes, in words: "a number from 1 to 64, or a frequency"."""
        others = dict.fromkeys(axis.quantity for axis in self.axes if axis.quantity)
        return ", ".join([f"a number from 1 to {len(self)}", *(f"or a {quantity}" for quantity in others)])


def _typed(text, axis, now):
    """The value along ``axis`` that ``text`` gives, or None if it is of
    something else. A time of the day is of the day of ``now``."""
    from astropy import units as u

    if axis.epoch is not None:
        clock = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d*)?))?(?:\s*UTC?)?", text, re.IGNORECASE)
        if clock:
            hour, minute, second = int(clock[1]), int(clock[2]), float(clock[3] or 0)
            midnight = datetime(now.year, now.month, now.day)
            return (midnight - axis.epoch).total_seconds() + 3600 * hour + 60 * minute + second
        when = utc_time(text)
        return None if when is None else (when - axis.epoch).total_seconds()
    found = re.fullmatch(r"([-+−]?(?:\d+(?:\.\d*)?|\.\d+))\s*(\D*)", text)
    if not found or not axis.quantity:
        return None
    if axis.quantity == "wavelength":
        units = {typed: u.Unit(unit) for unit, words in _LIGHT.items() for typed in words}
    else:
        units = (u.MHz, u.Hz, u.kHz, u.GHz) if axis.quantity == "frequency" else (u.km / u.s, u.m / u.s)
        units = {unit.to_string().replace(" ", "").lower(): unit for unit in units}
    own = u.Unit(axis.unit)
    unit = units.get(found[2].lower()) if found[2] else (u.MHz if own == u.Hz else own)
    return None if unit is None else float(found[1].replace("−", "-")) * unit.to(own)


# ------------------------------------------------- a plane as an image of its own
def plane_path(cube, plane, kind):
    """What the plane of this number of the image ``cube`` is called where it
    is an image of its own (a frame of a video), as if the cube were a folder
    of them: "/data/burst.fits/burst_channel24.fits". ``kind``: what one of
    them is called (:attr:`Planes.kind`). fits_io.fits_image_path has the file."""
    return os.path.join(cube, f"{image_stem(cube)}_{kind.lower()}{plane + 1}.fits")


def cube_of(path):
    """(the cube, the number of its plane) that a :func:`plane_path` means;
    (``path``, None) of the path of any image there is."""
    cube, name = os.path.split(path)
    found = re.fullmatch(r".*_(?:channel|time|plane)(\d+)\.fits", name)
    if found and (os.path.isfile(cube) or is_casa_image(cube)):
        return cube, int(found[1]) - 1
    return path, None


# ------------------------------------------------------------ what a file has
def image_planes(imagename):
    """The :class:`Planes` of the image ``imagename``, a FITS file or a CASA
    image, from its header. Raises what reading that raises."""
    return header_planes(image_header(imagename)) if is_fits(imagename) else casa_planes(casa_info(imagename))


def plane_to_show(imagename, plane, of_planes=None):
    """(the :class:`Planes` of the image ``imagename``, the number of the one
    to show): that is ``plane``, one of ``of_planes`` if given; of an image
    with another number of them the first. What is wrong with one that cannot
    be read is said when its pixels are: it is no cube here."""
    try:
        planes = image_planes(imagename)
    except Exception:
        planes = Planes()
    return planes, plane if of_planes in (None, len(planes)) else 0


def header_planes(header):
    """The :class:`Planes` of the image with this FITS ``header``."""
    kinds = {
        number: re.match("[A-Z]*", str(header.get(f"CTYPE{number}", "")).strip().upper()).group()
        for number in range(1, int(header.get("NAXIS", 0)) + 1)
    }
    # (a sky axis is one that is no other's, as in processing/metadata)
    sky = [number for number, kind in kinds.items() if _step_along(kind) == "Plane"][:2]
    axes = []
    for number, kind in kinds.items():
        size = int(header[f"NAXIS{number}"])
        if number in sky or kind == "STOKES" or size < 2:
            continue
        try:
            step = float(header.get(f"CDELT{number}", header.get(f"CD{number}_{number}", 1.0)))
            first = float(header.get(f"CRVAL{number}", 0.0)) + (1 - float(header.get(f"CRPIX{number}", 1.0))) * step
        except (TypeError, ValueError):  # (text for a number)
            first, step = 0.0, 0.0
        values = first + np.arange(size) * step
        axes.append(
            _axis(
                number,
                _step_along(kind),
                values,
                str(header.get(f"CUNIT{number}", "")).strip(),
                lambda: channel_frequencies(np.arange(size), header),
                lambda: (utc_time(header_time(header)), _reference(header)),
            )
        )
    return Planes(axes)


def casa_planes(info):
    """The :class:`Planes` of the CASA image of which ``info``, a CasaInfo,
    tells."""
    names = [str(name) for name in info.summary["axisnames"]]
    record, axes = info.csys_record, []
    try:
        others = set(sky_axes(names))
    except ValueError:  # (no image the viewer shows)
        others = {0, 1}
    for place, (name, size) in enumerate(zip(names, info.summary["shape"])):
        size = int(size)
        if place in others or name == "Stokes" or size < 2:
            continue
        values, unit = np.zeros(size), ""
        part, at = _linear_part(record, place)
        if part is not None:
            values = part["crval"][at] + (np.arange(size) - part["crpix"][at]) * part["cdelt"][at]
            unit = part["units"][at]
        kind = "Channel" if name == "Frequency" else _step_along(name.upper())
        axes.append(
            _axis(
                place + 1,
                kind,
                values,
                unit,
                lambda: channel_frequencies(np.arange(size), None, record),
                lambda: (record_time(record), None),
            )
        )
    return Planes(axes)


def _step_along(kind):
    """What a step along an axis of this ``kind`` (how its CTYPE starts) is
    called; "Plane" for one that says nothing, or is a sky axis."""
    if kind == "STOKES":
        return "Stokes"
    if kind.startswith("TIME") or kind in ("UTC", "UT", "GMT"):
        return "Time"
    return "Channel" if kind[:4] in ("FREQ", *OTHER_SPECTRAL_AXES) else "Plane"


def _axis(number, kind, values, unit, frequencies, times):
    """The PlaneAxis with these ``values`` in ``unit``: as frequencies along
    channels (``frequencies()``, or None), as wavelengths along those of light,
    as times where the file says since when (``times()``: its own time and what
    the axis counts from, or None)."""
    from astropy import units as u

    size = len(values)
    if kind == "Channel" and (known := frequencies()) is not None:
        return PlaneAxis(number, kind, size, np.array(known), "Hz")
    if len(set(values)) < size:  # (nothing is told of its steps)
        return PlaneAxis(number, kind, size)
    try:
        known_unit = u.Unit(unit) if unit else None
    except ValueError:
        known_unit = {"seconds": u.s, "minutes": u.min, "hours": u.h, "days": u.d}.get(unit.lower())
    if kind == "Time":
        seconds = values * (known_unit or u.s).to(u.s) if (known_unit or u.s).is_equivalent(u.s) else None
        epoch = None if seconds is None else _epoch(seconds[0], *times())
        if epoch is not None:
            return PlaneAxis(number, kind, size, seconds, "s", epoch)
    if known_unit is not None and known_unit.is_equivalent(u.m / u.s):
        return PlaneAxis(number, kind, size, values * known_unit.to(u.km / u.s), "km/s")
    if known_unit is not None and kind == "Channel" and known_unit.is_equivalent(u.m):
        shown = {u.nm: "nm", u.um: "µm"}.get(known_unit, "Å")
        return PlaneAxis(number, kind, size, values * known_unit.to(u.Unit(shown)), shown)
    # (the number of a plane, counted by a header that knows no more, is no value)
    counted = kind == "Plane" and not unit
    return PlaneAxis(number, kind, size, None if counted else values, unit)


def _epoch(first, observed, reference):
    """When an axis of times counts from, given its ``first`` value in
    seconds: the ``reference`` the header names for it; else the time of the
    observation (``observed``), the midnight before it or the start of a
    count of days, whichever brings the first plane nearest to the
    observation. None if the file does not say when it was."""
    if reference is not None:
        return reference
    if observed is None:
        return None
    since = (observed, datetime(observed.year, observed.month, observed.day), _MJD_0, datetime(1970, 1, 1))
    return min(since, key=lambda epoch: abs((observed - epoch).total_seconds() - first))


def _reference(header):
    """What the times of a FITS ``header`` are counted from, where it says:
    its MJDREF, JDREF or DATEREF."""
    try:
        for key, offset in (("MJDREF", 0.0), ("JDREF", 2400000.5)):
            days = header.get(key)
            if days is None and f"{key}I" in header:
                days = float(header[f"{key}I"]) + float(header.get(f"{key}F", 0.0))
            if days is not None:
                return _MJD_0 + timedelta(days=float(days) - offset)
    except (TypeError, ValueError, OverflowError):
        return None
    return utc_time(header.get("DATEREF"))


def _linear_part(record, axis):
    """The part of a coordsys ``record`` that is of the pixel axis ``axis``
    and linear, and which of its axes that is; (None, None) without one."""
    for name, part in record.items():
        if name.startswith("linear"):
            of = [int(pixel) for pixel in record.get(f"pixelmap{name[len('linear'):]}", ())]
            if axis in of:
                return part, of.index(axis)
    return None, None


# -------------------------------------------------- the header of one of them
# What is told of the plane shown reads as if it were the first of its file:
# its frequency is that of the first channel, its time that of the image. So
# whoever asks a header or a coordinate system for either gets this plane's.


def header_of(header, planes, plane):
    """A copy of the FITS ``header`` (or of a dict of one) with the plane of
    this number of its ``planes`` for its first, and its time."""
    header = header.copy()
    if not planes.axes:
        return header
    for axis, at in zip(planes.axes, planes.place(plane)):
        try:
            header[f"CRPIX{axis.number}"] = float(header.get(f"CRPIX{axis.number}", 1.0)) - at
        except (TypeError, ValueError):
            continue
    time = planes[plane].time
    if time is not None:
        set_time(header, time)
    return header


def record_of(record, planes, plane):
    """The same of a coordsys ``record``."""
    if not planes.axes:
        return record
    record = deepcopy(record)
    for axis, at in zip(planes.axes, planes.place(plane)):
        if axis.kind == "Channel":
            for name, part in record.items():
                if name.startswith("spectral"):
                    _start_at(part, axis, at)
            continue
        part, of = _linear_part(record, axis.number - 1)
        if part is not None:
            part["crpix"][of] -= at
    time = planes[plane].time
    if time is not None:
        record["obsdate"]["m0"]["value"] = (time - _MJD_0) / timedelta(days=1)
    return record


def _start_at(spectral, axis, at):
    """The ``spectral`` part of a coordsys record made to start at step
    ``at`` of ``axis``. (Evenly spaced from there: one that is given as a
    table, or as a function, does not come through a coordsys tool whole.)"""
    hertz, table = axis.frequencies, spectral.pop("tabular", None)
    if hertz is None and table is None:
        spectral["wcs"]["crpix"] -= at
        return
    if hertz is None:  # (of light)
        hertz = np.interp(np.arange(axis.size), table["pixelvalues"], table["worldvalues"])
    near = hertz[[at, at + 1]] if at + 1 < axis.size else hertz[[at - 1, at]]
    spectral["unit"] = "Hz"
    spectral["wcs"] = {
        "ctype": "FREQ", "crval": float(hertz[at]), "crpix": 0.0, "cdelt": float(near[1] - near[0]), "pc": 1.0
    }


def info_of(info, planes, plane):
    """The same of what CASA tells of an image, a CasaInfo."""
    info.csys_record = record_of(info.csys_record, planes, plane)
    return info
