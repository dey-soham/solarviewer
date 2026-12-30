"""
Where the pixels of one image of the Sun lie in another one.

A :class:`Place` is what decides that for an image: its coordinates, and who
looked at the Sun, from where and when. :func:`source_pixels` takes the pixels
of a picture to those of an image drawn into it, :func:`onto` those of the
image (the lines of its contours, say) to the picture. Both are worked out in
closed form: astropy's frames take tens of milliseconds a call, and a step
through a series needs one for each of its layers.

A point stays where it is on the Sun (its centre, its axis and the direction
of the Earth: Stonyhurst coordinates), not on the sky, against which the Sun
moves by a degree a day. On the disk of the image it comes from it is on the
Sun's surface, beside that on the sphere through the Sun's centre around the
observer of that image: for another observer some of it stands in front of the
disk. The Sun's rotation is not taken out.

Positions are pixels counted from 0, x before y, whole in the middle of a
pixel. Angles are in radians and distances in metres unless it says otherwise.
No Qt here, and CASA only where :func:`needs_casa` says so.
"""

import functools
import logging
import math
import threading
from datetime import datetime
from typing import NamedTuple

import numpy as np

from .image_meta import casa_obs_time, header_frame, header_of_record, header_time, utc_time
from .sky_view import unit_scales

logger = logging.getLogger(__name__)

# What sunpy's frames take (IAU 2015)
SUN_RADIUS = 695.7e6
# An image whose middle is further from the Sun than this, in degrees, is one
# of the sky: the same limit as that of processing/series_measure.py
NEAR_THE_SUN = 10
# Whose reference pixel is further from the Sun's place, in degrees, has not the Sun on it, whatever it
# says: the aberration of light and the parallax are 0.008, and in ten minutes the Sun goes 0.007
ON_THE_SUN = 2 / 60
# Two observers see the Sun alike if none of its points moves by more (arcsec)
ALIKE = 0.05
# Images of two observatories that see it so far from alike are of two places in space
ELSEWHERE = 1.0
# A point is behind the Sun if both its surface and its centre are nearer by this
_BEHIND = 1e4
# Where the Sun is, is worked out for every ten minutes, an hour at once, and
# interpolated between: within 0.002 arcsec
_HOUR = 3600.0
_NODES = 7
_EPOCH = datetime(1970, 1, 1)


class Observer(NamedTuple):
    """Where the Sun was seen from."""

    lon: float  # Stonyhurst: 0 is the direction of the Earth
    lat: float
    distance: float  # from the Sun's centre

    def axes(self):
        """The west, the north and the direction to the observer at the Sun's
        centre: the rows of a matrix, in Stonyhurst axes."""
        sin_lon, cos_lon = math.sin(self.lon), math.cos(self.lon)
        sin_lat, cos_lat = math.sin(self.lat), math.cos(self.lat)
        return np.array([
            [-sin_lon, cos_lon, 0.0],
            [-sin_lat * cos_lon, -sin_lat * sin_lon, cos_lat],
            [cos_lat * cos_lon, cos_lat * sin_lon, sin_lat],
        ])


class Place:
    """How an image sees the Sun: see :func:`place_of`. It does not change,
    can be sent to another process, and is equal to another place of the same
    values."""

    def __init__(self, wcs, kind, shape, observer=None, sun=None, equinox=None, why="", taken=("", False)):
        self.wcs = wcs  # of its two sky axes, in degrees
        self.kind = kind  # "radec" or "solar" (Solar X/Y)
        self.shape = int(shape[0]), int(shape[1])  # (nx, ny)
        self.observer = observer  # None if it is not known
        self.sun = sun  # observer.solar_axes in its RA/Dec (of 2000), for an image in these whose Sun is known
        self.equinox = equinox  # makes RA/Dec of 2000 of the image's own, None if they are that
        self.why = why  # why the Sun, or the time, is not known, as the end of "The image ..."
        self.taken = taken  # (by which observatory, whether the image says itself where that was)
        self._prepare()

    def _prepare(self):
        # (wcslib writes in what it works with: one thread at a time)
        self._lock = threading.Lock()
        w = self.wcs.wcs
        self._lon, self._lat = w.lng, w.lat
        self._middle = _unit(*np.radians([w.crval[self._lon], w.crval[self._lat]]))
        axes = (None if a is None else a.tobytes() for a in (self.sun, self.equinox))
        self._key = self.kind, self.shape, self.observer, self.why, _numbers(self.wcs), *axes

    def __getstate__(self):
        state = {key: value for key, value in vars(self).items() if not key.startswith("_")}
        return dict(state, wcs=_numbers(self.wcs))

    def __setstate__(self, state):
        vars(self).update(state, wcs=_wcs_of(state["wcs"]))
        self._prepare()

    def __eq__(self, other):
        return isinstance(other, Place) and self._key == other._key

    def __hash__(self):
        return hash(self._key)

    @property
    def shows_the_sun(self):
        """Whether it is known where the Sun is in the image. What follows of
        the Sun can only be asked of one that does."""
        return self.kind == "solar" or self.sun is not None

    @property
    def points_at(self):
        """The direction of the reference pixel, in RA/Dec of 2000 or Solar X/Y."""
        return self._middle if self.equinox is None else self.equinox @ self._middle

    def directions(self, x, y, sky=False):
        """The directions of the pixels (x, y): unit vectors [..., 3] towards
        the Sun's centre, its west and its north; with ``sky``, or where the
        Sun is not known, in RA/Dec."""
        x, y = np.broadcast_arrays(np.asarray(x, dtype=float), np.asarray(y, dtype=float))
        with self._lock:
            world = np.radians(self.wcs.wcs_pix2world(np.column_stack([x.ravel(), y.ravel()]), 0))
        v = _unit(world[:, self._lon], world[:, self._lat]).reshape(*x.shape, 3)
        turn = self._turn(sky)
        return v if turn is None else v @ turn.T

    def pixels(self, v, sky=False):
        """The pixels (x, y) of the directions ``v`` [..., 3], as
        :meth:`directions` gives them; NaN where the image cannot have them."""
        turn = self._turn(sky)
        if turn is not None:
            v = v @ turn
        shape, v = v.shape[:-1], v.reshape(-1, 3)
        xy = np.full((len(v), 2), np.nan)
        with np.errstate(invalid="ignore"):
            near = v @ self._middle > 0.05  # (further away is behind the projection; a NaN is nowhere)
        if near.any():
            v = v[near]
            world = np.empty((len(v), 2))
            world[:, self._lon] = np.degrees(np.arctan2(v[:, 1], v[:, 0]))
            world[:, self._lat] = np.degrees(np.arctan2(v[:, 2], np.hypot(v[:, 0], v[:, 1])))
            with self._lock:
                xy[near] = self.wcs.wcs_world2pix(world, 0)
        return xy[:, 0].reshape(shape), xy[:, 1].reshape(shape)

    def _turn(self, sky):
        """The matrix from the image's own frame to the one asked for."""
        if sky or self.sun is None:
            return self.equinox
        return self.sun if self.equinox is None else self.sun @ self.equinox

    def every(self, n):
        """The place of the image with only every ``n``-th of its pixels, as
        it is read at a lower resolution."""
        if n == 1:
            return self
        ctype, crpix, crval, cdelt, *rest = _numbers(self.wcs)
        crpix, cdelt = tuple((p - 1) / n + 1 for p in crpix), tuple(d * n for d in cdelt)
        return self._with((ctype, crpix, crval, cdelt, *rest), tuple(-(-size // n) for size in self.shape))

    def part(self, x, y, width, height):
        """The place of a part of the image, which may reach beyond it: of
        ``width`` by ``height`` of its pixels, the first of them (``x``, ``y``)."""
        ctype, crpix, *rest = _numbers(self.wcs)
        return self._with((ctype, (crpix[0] - x, crpix[1] - y), *rest), (width, height))

    def _with(self, numbers, shape):
        """The same with another WCS, as its ``_numbers``, and other pixels."""
        place = Place.__new__(Place)
        place.__setstate__(dict(self.__getstate__(), wcs=numbers, shape=shape))
        return place

    def sun_centre(self):
        """The pixel (x, y) of the Sun's centre."""
        x, y = self.pixels(np.array([1.0, 0.0, 0.0]))
        return float(x), float(y)

    @property
    def sun_angle(self):
        """The Sun's radius as its observer sees it, in radians."""
        # (from the Earth if the image does not say: within 2 in 100)
        return math.asin(SUN_RADIUS / (149597870700.0 if self.observer is None else self.observer.distance))

    def radius(self, x, y):
        """How far the pixels (x, y) are from the Sun's centre, in its radii."""
        return _radii(self.directions(x, y), self.sun_angle)

    def limb(self, count=181, radius=1.0):
        """The Sun's limb, or the circle of ``radius`` solar radii round its
        centre: pixels (x, y) of ``count`` points, the last the first again."""
        angle, t = radius * self.sun_angle, np.linspace(0, 2 * np.pi, count)
        side = math.sin(angle)
        return self.pixels(np.stack([np.full(count, math.cos(angle)), side * np.cos(t), side * np.sin(t)], axis=-1))


# ---------------------------------------------------------------- of an image


def _no_time(header):
    """Why there is no time for an image with the FITS ``header``, as the end of "The image ..."."""
    from ..coordinates.observer import day_alone

    if not header or header_time(header) is None:
        return "does not say when it was taken"
    return "gives the day it was taken, but not the time" if day_alone(header) else "has a date that cannot be read"


def place_of(header, shape=None, wcs=None, path="", record=None):
    """The :class:`Place` of an image by its FITS ``header`` (an astropy
    Header; {} for a CASA image, with its coordsys ``record``).

    ``wcs`` is the 2D WCS an image is drawn with and ``shape`` (nx, ny) its
    pixels, where these are not the header's: of a CASA image, and at a
    lower resolution. ``path`` is its file, for CASA to say where the telescope was if the
    header does not; without it the Sun is then as seen from the Earth's
    centre, up to 9 arcsec away. Raises ValueError, saying why in words, for an
    image that is in neither RA/Dec nor Solar X/Y."""
    from astropy.wcs import WcsError

    from ..coordinates.sky_grid import sky_wcs

    try:
        wcs = sky_wcs(header) if wcs is None else in_degrees(wcs)
    except WcsError as e:
        logger.info("Coordinates that cannot be read, %s: %s", path, e)
        raise ValueError("The coordinates in the header of the image cannot be read") from e
    if not header:
        _complete(wcs, record)
    axis = str(wcs.wcs.ctype[wcs.wcs.lng]).upper()
    if not axis.startswith(("RA", "HPLN")):
        raise ValueError("The axes of the image are neither RA/Dec nor Solar XY")
    shape = shape or (header["NAXIS1"], header["NAXIS2"])
    when = utc_time(header_time(header)) if header else casa_obs_time(record)
    if not header and when is not None:
        when = when.to_datetime()
    if axis.startswith("HPLN"):
        named = _named_observer(header)
        taken = observatory(header), named is not None
        why = _no_time(header) if when is None else ""
        return Place(wcs, "solar", shape, named or _near_the_earth(header, when), why=why, taken=taken)

    equinox = to_j2000(wcs, when)
    if when is None:
        return Place(wcs, "radec", shape, equinox=equinox, why=_no_time(header))
    sun, observer = _sun_of(header, record, path, when)
    turn = turn_to_2000(header or header_of_record(record), when, sun[0])
    if turn is not None:  # (of it only the equinox is in ``equinox``: the RA/Dec in a region file are those of this image)
        sun = sun @ turn if equinox is None else sun @ turn @ equinox.T
    place = Place(wcs, "radec", shape, observer, sun, equinox)
    if place.points_at @ sun[0] < math.cos(math.radians(NEAR_THE_SUN)):
        return Place(wcs, "radec", shape, equinox=equinox, why="is not of the Sun")
    return place


def needs_casa(header):
    """Whether ``place_of`` an image with ``header`` asks CASA where its
    telescope was. That may not be done on a thread."""
    from ..coordinates.observer import names_its_observer
    from ..coordinates.sun_seen import site_known
    from .image_meta import header_frame

    return header_frame(header) == "radec" and not names_its_observer(header) and not site_known(header)


def in_degrees(wcs):
    """A copy of the 2D ``wcs`` an image is drawn with, in degrees, with
    SOLAR-X and SOLAR-Y (plain numbers to astropy, arcsec if they have no
    unit) as helioprojective."""
    wcs = wcs.deepcopy()
    if str(wcs.wcs.ctype[0]).upper().startswith("SOLAR"):
        scales = [scale if str(unit) else 1 / 3600 for scale, unit in zip(unit_scales(wcs), wcs.wcs.cunit)]
        crval, cdelt = wcs.wcs.crval * scales, wcs.wcs.cdelt * scales
        wcs.wcs.ctype, wcs.wcs.cunit = ("HPLN-TAN", "HPLT-TAN"), ("deg", "deg")
        wcs.wcs.crval, wcs.wcs.cdelt = crval, cdelt
    wcs.wcs.set()  # (which has any other unit in degrees)
    return wcs


def _complete(wcs, record):
    """Gives the ``wcs`` a CASA image is drawn with what that leaves out: the
    system of its RA/Dec, its poles and the slant of its projection, by its
    coordsys ``record``."""
    sky = next((part for name, part in (record or {}).items() if name.startswith("direction")), None)
    if sky is None:
        return
    w = wcs.wcs
    systems = {"J2000": ("FK5", 2000.0), "B1950": ("FK4", 1950.0)}
    w.radesys, w.equinox = systems.get(sky["system"], (sky["system"], math.nan))
    w.lonpole, w.latpole = sky["longpole"], sky["latpole"]
    if sky["projection"] == "SIN":
        w.set_pv([(w.lat + 1, i, slant) for i, slant in enumerate(sky["projection_parameters"], 1)])
    w.set()


def _numbers(wcs):
    """What a WCS in degrees is made of, as a value. (In the header astropy
    sends it as, its numbers are rounded.)"""
    w = wcs.wcs
    matrix = tuple(w.get_pc().ravel().tolist())
    lists = (tuple(values.tolist()) for values in (w.crpix, w.crval, w.get_cdelt()))
    return tuple(w.ctype), *lists, matrix, tuple(w.get_pv()), float(w.lonpole), float(w.latpole)


def _wcs_of(numbers):
    """The WCS of its ``_numbers``."""
    from astropy.wcs import WCS

    wcs = WCS(naxis=2)
    w = wcs.wcs
    w.ctype, w.crpix, w.crval, w.cdelt, matrix, projection, w.lonpole, w.latpole = numbers
    w.pc, w.cunit = np.reshape(matrix, (2, 2)), ("deg", "deg")
    w.set_pv(list(projection))
    w.set()
    return wcs


def _system(header):
    """What the FITS ``header`` says of its RA/Dec: (their system, their equinox)."""
    system = str(header.get("RADESYS") or header.get("RADECSYS") or "").strip().upper()
    return "FK4" if system == "B1950" else system, header.get("EQUINOX") or header.get("EPOCH")


def radec_system(header, record=None):
    """What papers and CASA call the system of an image's RA/Dec, by its
    ``header`` or a CASA image's coordsys ``record``: "J2000", "ICRS", "B1950",
    or that of the year it was taken in, as images of the Sun can have: "J1991.5"."""
    if header:
        system, equinox = _system(header)
    else:
        sky = next((part for name, part in (record or {}).items() if name.startswith("direction")), {})
        system, equinox = str(sky.get("system") or "").strip().upper(), None
    if system == "ICRS":
        return system
    year = equinox if isinstance(equinox, (int, float)) and equinox > 1000 else None  # (AIPS has 0 for none)
    if system.startswith(("FK4", "B1950")) or system in ("", "FK5") and year == 1950:
        return f"B{year or 1950:.1f}".removesuffix(".0")
    if system not in ("", "FK5") or year is None:
        return "J2000"
    # (as FITS has it: without a word they are Besselian up to 1984)
    return f"{'B' if not system and year < 1984 else 'J'}{year:.1f}".removesuffix(".0")


def of_another_year(header, record=None):
    """:func:`radec_system` of an image whose RA/Dec are not of the year 2000, "B1950"; else ""."""
    system = radec_system(header, record)
    return "" if system in ("J2000", "ICRS") else system


# What an image can say of its RA/Dec that is known here (RADESYS)
_KNOWN = ("", "ICRS", "GCRS", "J2000", "FK5", "FK4", "FK4-NO-E")


def to_j2000(wcs, when):
    """The matrix that makes RA/Dec of the year 2000 of those of ``wcs``, an
    image taken at ``when``; None if they are that (old images can be of
    1950). ValueError for others."""
    system, equinox = str(wcs.wcs.radesys).strip().upper(), wcs.wcs.equinox
    if system not in _KNOWN:
        raise ValueError(f"The RA/Dec of the image are in {system}, not in J2000, ICRS or B1950")
    if system in ("ICRS", "GCRS", "J2000") or not equinox > 1000 or (system, equinox) == ("FK5", 2000):  # (AIPS has 0 for none)
        return None
    from astropy import units as u
    from astropy.coordinates import SkyCoord
    from astropy.wcs.utils import wcs_to_celestial_frame

    frame = wcs_to_celestial_frame(wcs)
    if when is not None and system.startswith("FK4"):
        frame = frame.replicate_without_data(obstime=when)
    # FK4 has a part of the aberration in it and is not quite a turn of the sky: it is one near the image
    lon, lat = wcs.wcs.crval[[wcs.wcs.lng, wcs.wcs.lat]]
    points = SkyCoord([lon, lon] * u.deg, [lat, lat - math.copysign(1, lat)] * u.deg, frame=frame)

    def axes(points):
        middle, other = points.cartesian.xyz.value.T
        along = other - (other @ middle) * middle
        along /= np.linalg.norm(along)
        return np.array([middle, along, np.cross(middle, along)])

    return axes(points.icrs).T @ axes(points)


def says_2000(header):
    """Whether the FITS ``header`` calls its RA/Dec those of the year 2000."""
    system, equinox = _system(header)
    return system in ("", "ICRS", "GCRS", "J2000", "FK5") and equinox in (None, 2000)


def of_2000(header):
    """Whether the RA/Dec of the image with the FITS ``header`` are of the year
    2000 and without the aberration of light, as CASA has them: at a glance
    (their WCS takes 4 ms)."""
    from ..coordinates.observer import own_sun

    return says_2000(header) and not any(own_sun(header))


def points_to(header):
    """The direction of the reference pixel of the image with the FITS
    ``header``, in its own RA/Dec: at a glance where its axes are as in nearly
    all images."""
    from ..coordinates.observer import direction_of
    from ..coordinates.sky_grid import sky_wcs

    first, second, *units = (str(header.get(key) or "").strip().upper() for key in ("CTYPE1", "CTYPE2", "CUNIT1", "CUNIT2"))
    if first.startswith("RA-") and second.startswith("DEC-") and all(unit in ("", "DEG") for unit in units):
        return direction_of(float(header.get("CRVAL1", 0)), float(header.get("CRVAL2", 0)))
    wcs = sky_wcs(header)
    return direction_of(*wcs.wcs.crval[[wcs.wcs.lng, wcs.wcs.lat]])


def turn_to_2000(header, when, sun=None, guess=False):
    """The matrix that makes such RA/Dec (of_2000) of those of the image with
    the FITS ``header``, taken at ``when``; None if they are that. ValueError if
    what they are said to be is a word that nobody knows, unless they may then be
    taken for that: a ``guess`` for what is shown, not for a file.
    ``sun`` is the direction of the Sun's centre then, in J2000, for who took
    the image, where that is known."""
    if header_frame(header) != "radec":
        return None
    from ..coordinates.observer import direction_of, own_sun, sun_radec, without_aberration
    from ..coordinates.sky_grid import sky_wcs

    plain = says_2000(header) or guess and _system(header)[0] not in _KNOWN
    own, turn = own_sun(header, when), None if plain else to_j2000(sky_wcs(header), when)
    if when is None or not any(own):
        return turn
    from astropy.time import Time

    when, middle = Time(when), points_to(header)
    if turn is not None:
        middle = turn @ middle
    if own.for_the_earth:
        sun = direction_of(*sun_radec(None, header, when)[:2]) if sun is None else sun
        if middle @ sun < math.cos(math.radians(NEAR_THE_SUN)):
            return turn  # (it is not of the Sun: a calibrator, say)
        # (what another program made of the file may have another reference pixel, and still say so)
        if not own.on_reference or middle @ sun < math.cos(math.radians(ON_THE_SUN)):
            middle = _for_the_earth(when, own.aberration)
        more = least_turn(middle, sun)
    else:
        more = without_aberration(middle, when)
    return more if turn is None else more @ turn


def _for_the_earth(when, aberration):
    """The direction of the Sun's centre at ``when`` (a Time) for the Earth's centre, in J2000, or
    with the ``aberration`` of light in it as astropy's get_sun has it."""
    from ..coordinates.observer import without_aberration

    sun = _sun_at(when.utc.to_datetime(), None)[0][0]
    return without_aberration(sun, when).T @ sun if aberration else sun


def least_turn(one, other):
    """The matrix that brings the direction ``one`` to ``other`` by the shortest way, and turns nothing more."""
    x, y, z = axis = np.cross(one, other)
    beside, along = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]]), one @ other
    return along * np.eye(3) + beside + np.outer(axis, axis) / (1 + along)


def _named_observer(header):
    """The Observer the ``header`` names, None if it names none."""
    from ..coordinates.observer import OBSERVER_KEYS

    lon, lat, distance = (_number(header, key) for key in OBSERVER_KEYS)
    if lon is None or lat is None or distance is None or distance < SUN_RADIUS:
        return None
    return Observer(math.radians(lon), math.radians(lat), distance)


def _near_the_earth(header, when):
    """Who saw an image in Solar X/Y whose ``header`` does not name the
    longitude: one in the direction of the Earth, as far from the Sun and as
    far north as the header says, or else as the Earth is. None without a time."""
    if when is None:
        return None
    lon, lat, distance = _sun_at(when, None)[1]
    if str(header.get("TELESCOP", "")).strip().upper() == "SOHO":
        distance *= 0.99  # (it is at L1)
    for key in ("RSUN", "RSUN_OBS"):  # (the Sun's radius in arcsec, of a radius of 696,000 km)
        seen = _number(header, key)
        if seen is not None and 500 < seen < 5000:
            distance = 6.96e8 / math.sin(math.radians(seen / 3600))
    given = _number(header, "DSUN_OBS")
    if given is not None and given > SUN_RADIUS:
        distance = given
    for key in ("SOLAR_B0", "CRLT_OBS", "HGLT_OBS"):
        north = _number(header, key)
        if north is not None and abs(north) < 90:
            lat = math.radians(north)
    return Observer(lon, lat, distance)


def _number(header, key):
    """The finite number at ``key`` of the ``header``, or None."""
    try:
        value = float(header[key])
    except (KeyError, TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


# ------------------------------------------------------------- where the Sun is


def _sun_of(header, record, path, when):
    """(the solar axes, the Observer) of an image in RA/Dec taken at ``when``."""
    from ..coordinates.observer import names_its_observer
    from ..coordinates.sun_seen import site_known, site_of

    if names_its_observer(header):  # (it was in Solar X/Y: as its observer saw it)
        named = _named_observer(header)
        return _sun_at(when, None) if named is None else (_sun_from(named, when), named)
    site = site_of(path, header, record) if path or site_known(header) else None
    return _sun_at(when, site)


@functools.lru_cache(maxsize=256)
def _sun_from(observer, when):
    """The solar axes of ``observer``, wherever it is, at ``when``."""
    from astropy.time import Time

    from ..coordinates.observer import OBSERVER_KEYS, _observer_from_header, solar_axes

    values = math.degrees(observer.lon), math.degrees(observer.lat), observer.distance
    obstime = Time(when)
    return solar_axes(_observer_from_header(dict(zip(OBSERVER_KEYS, values)), obstime), obstime)


def _sun_at(when, site):
    """(the solar axes, the Observer) at ``when`` (a datetime in UTC) of a
    telescope at ``site``, an EarthLocation; None: at the Earth's centre."""
    metres = None if site is None else tuple(float(axis.to_value("m")) for axis in (site.x, site.y, site.z))
    hour, part = divmod((when - _EPOCH).total_seconds() / _HOUR, 1)
    axes, observers = _sun_in_hour(int(hour), metres)
    node, part = divmod(part * (_NODES - 1), 1)
    node = int(node)
    towards, _west, north = (1 - part) * axes[node] + part * axes[node + 1]
    towards /= np.linalg.norm(towards)
    north -= (north @ towards) * towards
    north /= np.linalg.norm(north)
    observer = (1 - part) * observers[node] + part * observers[node + 1]
    return np.array([towards, np.cross(towards, north), north]), Observer(*map(float, observer))


@functools.lru_cache(maxsize=1024)
def _sun_in_hour(hour, site):
    """The solar axes [node, 3, 3] and the values of the Observer [node, 3] at
    every ten minutes of the ``hour`` (since 1970), its end too, at ``site``
    (geocentric x, y, z), as observer.solar_axes and sunpy have them."""
    from astropy import units as u
    from astropy.coordinates import EarthLocation
    from astropy.time import Time
    from sunpy.coordinates import HeliographicStonyhurst

    from ..coordinates.observer import in_space, solar_axes

    times = Time((hour + np.linspace(0, 1, _NODES)) * _HOUR, format="unix")
    observer = in_space(EarthLocation.from_geocentric(*site, unit=u.m) if site else None, times)
    place = observer.transform_to(HeliographicStonyhurst(obstime=times))
    return solar_axes(observer, times), np.column_stack([place.lon.rad, place.lat.rad, place.radius.to_value(u.m)])


# ------------------------------------------------------- from one to the other


def source_pixels(base, layer, x, y, limbs=False):
    """Where the points of the Sun at the pixels (x, y) of the picture
    ``base`` are in the image ``layer`` (both a :class:`Place`): two arrays of
    its pixels, NaN where that image cannot have them. On the disk they are on
    the Sun's surface; where ``layer`` does not see that, in the corona it has
    before it, if any.

    With ``limbs`` also how far each point is from the Sun's centre as the one
    and as the other sees it, in the Sun's radii: where it is 1, on the limb,
    the positions have an edge. None for two that see the Sun alike. Raises
    ValueError, in words, if the two cannot be put on each other."""
    sky = _on_the_sky(base, layer)
    v = base.directions(x, y, sky)
    if sky or sees_alike(base, layer):
        found = layer.pixels(v, sky)
        return (*found, None, None) if limbs else found
    here, there = base.observer, layer.observer
    surface, screen = _to_surface(v, here.distance), _to_screen(v, here, there)
    w, hidden = _as_seen(there, _points(here, v, np.where(np.isfinite(surface), surface, screen)))
    # Where the other cannot see the surface, what it sees beside the Sun may stand before it
    with np.errstate(invalid="ignore"):
        before = hidden & (screen < surface)
    if before.any():
        w[before], hidden[before] = _as_seen(there, _points(here, v[before], screen[before]))
    off_centre = _radii(w, layer.sun_angle) if limbs else None
    w[hidden] = np.nan
    found = layer.pixels(w)
    return (*found, _radii(v, base.sun_angle), off_centre) if limbs else found


def onto(layer, base, x, y, alike=False):
    """The other way round: where the points at the pixels (x, y) of the
    image ``layer`` are in the picture ``base``, two arrays of its pixels, NaN
    where that cannot have them. The inverse of :func:`source_pixels`, so that
    the contours of an image lie on its colours. ``alike``: the two are taken
    to see the Sun alike, so that a point keeps its Solar X and Y."""
    sky = _on_the_sky(base, layer)
    v = layer.directions(x, y, sky)
    if not (sky or alike or sees_alike(base, layer)):
        v = seen_from(base.observer, layer.observer, v)
    return base.pixels(v, sky)


def seen_from(there, here, v):
    """The directions in which the Observer ``there`` sees the points of the Sun
    that ``here`` sees in the directions ``v`` (as Place.directions has them):
    those on the disk on its surface. NaN where the Sun is before them."""
    surface = _to_surface(v, here.distance)
    r = np.where(np.isfinite(surface), surface, here.distance)
    w, hidden = _as_seen(there, _points(here, v, r))
    w[hidden] = np.nan
    return w


def sees_alike(a, b):
    """Whether two images that show the Sun see it alike: each of its points in
    the same direction from its centre. (So they are taken to if one does not
    say who saw it.)"""
    return _apart(a.observer, b.observer) < ALIKE


def _apart(a, b):
    """By how many arcsec at most a point of the Sun is in another direction
    for the Observer ``b`` than for ``a``; 0 if one of them is not known."""
    if a is None or b is None or a == b:
        return 0.0
    apart = np.linalg.norm(a.distance * a.axes()[2] - b.distance * b.axes()[2])
    return math.degrees(apart / a.distance * math.asin(SUN_RADIUS / a.distance)) * 3600


def two_places(header, other):
    """The Observers of two images of the Sun with these FITS headers ({} for a
    CASA image), if they were taken from two places in space: what is at one
    Solar X and Y in them is then not one place on the Sun. None if it is. All
    images of one observatory are taken to be of one place: it moves on between
    them, but what is marked on one of them is to stay where it is in the next."""
    observers = [_named_observer(one) for one in (header, other)]
    if observers == [None, None] or observatory(header) == observatory(other) != "":
        return None
    observers = tuple(
        _near_the_earth(one, utc_time(header_time(one))) if named is None and one else named
        for one, named in zip((header, other), observers)
    )
    return observers if _apart(*observers) > ELSEWHERE else None


def of_two_places(place, other):
    """Whether two images in Solar X/Y are such ones, by the :class:`Place` of each."""
    (name, named), (other_name, other_named) = place.taken, other.taken
    if not (named or other_named) or name == other_name != "":
        return False
    return _apart(place.observer, other.observer) > ELSEWHERE


def observatory(header):
    """The name of the observatory an image was taken at, "" if its FITS
    ``header`` does not have it: "SDO" of "SDO/AIA"."""
    for key in ("OBSRVTRY", "TELESCOP"):
        name = header.get(key)
        if isinstance(name, str) and name.strip() and name.strip().lower() != "unknown":
            return name.upper().partition("/")[0].strip()
    return ""


def beam_on(base, layer, beam, count=73):
    """The beam of the image ``layer`` as it lies on the picture ``base``:
    [count, 2] pixels (x, y) round its middle, which is at (0, 0).

    ``beam`` is its major and minor axis in arcsec and its position angle in
    degrees, from the north of the image's own frame through east: celestial
    north in RA/Dec, the Sun's in Solar X/Y."""
    sky = _on_the_sky(base, layer)
    middle = base.directions(*_middle_of(base), sky) if sky else np.array([1.0, 0.0, 0.0])
    turn = None if layer.kind == "solar" else layer._turn(sky)
    pole = np.array([0.0, 0.0, 1.0]) if turn is None else turn[:, 2]
    north = pole - (pole @ middle) * middle
    north /= np.linalg.norm(north)
    # (the axes towards the Sun, west and north are left-handed, those of RA/Dec are not)
    east = np.cross(north, middle) * (1 if sky else -1)
    major, minor, angle = math.radians(beam[0] / 3600), math.radians(beam[1] / 3600), math.radians(beam[2])
    t = np.linspace(0, 2 * np.pi, count)
    along = np.outer(major / 2 * np.cos(t), north * math.cos(angle) + east * math.sin(angle))
    across = np.outer(minor / 2 * np.sin(t), east * math.cos(angle) - north * math.sin(angle))
    ring = middle + along + across
    x, y = base.pixels(np.concatenate([middle[None], ring / np.linalg.norm(ring, axis=1)[:, None]]), sky)
    return np.column_stack([x[1:] - x[0], y[1:] - y[0]])


def _on_the_sky(base, layer):
    """Whether two images are put on each other by their RA/Dec alone, since
    where the Sun is in one of them is not known."""
    if base.shows_the_sun and layer.shows_the_sun:
        return False
    if layer.kind == "solar":
        raise ValueError(f"The image shown {base.why}, so nothing in Solar XY can be placed on it")
    if base.kind == "solar":
        raise ValueError(f"The image {layer.why}, so it cannot be placed on one in Solar XY")
    return True


def _middle_of(place):
    return (place.shape[0] - 1) / 2, (place.shape[1] - 1) / 2


def _unit(lon, lat):
    """The unit vectors [..., 3] of directions in radians."""
    along = np.cos(lat)
    return np.stack([along * np.cos(lon), along * np.sin(lon), np.sin(lat)], axis=-1)


def _radii(v, sun):
    """How far the directions ``v`` are from the Sun's centre, in its radii,
    each of the angle ``sun``."""
    return np.arctan2(np.hypot(v[..., 1], v[..., 2]), v[..., 0]) / sun


def _to_surface(v, distance):
    """How far the Sun's surface is along the directions ``v`` for an observer
    at ``distance``; NaN beside the disk."""
    with np.errstate(invalid="ignore"):
        depth = np.sqrt(SUN_RADIUS**2 - distance**2 * (v[..., 1] ** 2 + v[..., 2] ** 2))
        return np.where(v[..., 0] > 0, distance * v[..., 0] - depth, np.nan)


def _to_screen(v, here, there):
    """How far the sphere round the observer ``there`` that goes through the
    Sun's centre is along the directions ``v`` of the observer ``here``: the
    crossing nearer the Sun; NaN where there is none."""
    apart = here.distance * here.axes()[2] - there.distance * there.axes()[2]
    ray = np.stack([v[..., 1], v[..., 2], -v[..., 0]], axis=-1) @ here.axes()
    along = -(ray @ apart)
    with np.errstate(invalid="ignore"):
        half = np.sqrt(along**2 - apart @ apart + there.distance**2)
    nearest = here.distance * v[..., 0]
    return np.where(np.abs(along - half - nearest) < np.abs(along + half - nearest), along - half, along + half)


def _points(observer, v, r):
    """The points at the distances ``r`` along the directions ``v`` of
    ``observer``, in Stonyhurst axes."""
    return np.stack([v[..., 1] * r, v[..., 2] * r, observer.distance - v[..., 0] * r], axis=-1) @ observer.axes()


def _as_seen(observer, points):
    """(the directions of ``points``, in Stonyhurst axes, for ``observer``;
    which of them the Sun hides). What is no farther than the Sun's centre
    counts as seen: the surface to a tenth of a degree behind the limb. There
    begins what is beside the Sun, and a line between the two would be blank."""
    west, north, up = np.moveaxis(points @ observer.axes().T, -1, 0)
    w = np.stack([observer.distance - up, west, north], axis=-1)
    far = np.linalg.norm(w, axis=-1)
    w /= far[..., None]
    with np.errstate(invalid="ignore"):
        return w, far > np.maximum(_to_surface(w, observer.distance), observer.distance) + _BEHIND
