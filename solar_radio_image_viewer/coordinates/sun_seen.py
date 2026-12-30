"""The Sun in many images at once, each as the telescope of its image saw it.

``observer.sun_axes`` says where the Sun's centre was for one image.
``suns_seen`` says it for a batch in about the time of one, the same to the
last digit, and with it which way the Sun's north pole pointed. From the
two, ``solar_xy`` gives positions on the sky as Solar X/Y. ``axes_from``
has the images of a series, one after the other, share that work.

Nothing here loads CASA or sunpy until it is used.
"""

import logging
import math
from datetime import timedelta
from typing import NamedTuple

import astropy.units as u
import numpy as np
from astropy.time import Time

from ..processing.image_meta import header_of_record
from ..processing.layer_geometry import of_2000, turn_to_2000
from .observer import (
    SITE_KEYS,
    _quietly,
    _seen_from,
    from_the_sun,
    in_space,
    names_its_observer,
    radec_of,
    site_in_header,
    solar_axes,
    solar_north_angle,
    telescope_site,
)
from .sun_globe import R_SUN_M

logger = logging.getLogger(__name__)

_sites = {}  # those values (or a CASA image's) -> the telescope's EarthLocation, None if unknown
_MOST_SITES = 64
# Between two times this far apart (s) the Sun goes straight, to 0.01 arcsec
_STRIDE_S = 600
_strides = {}  # (where it was seen from, the start of a stride) -> its SunSeen then and at the end
_STRIDES_A_DAY = 86400 // _STRIDE_S
_axes = {}  # (a telescope's place, a stride) -> the Sun's axes at the four times about it


class SunSeen(NamedTuple):
    """The Sun on the sky, as an image's telescope saw it (degrees)."""

    ra: float  # of its centre, in the image's own RA/Dec, as observer.sun_axes gives it
    dec: float
    north: float  # the position angle of its north pole, from north through east
    radius: float  # its apparent one
    placed: bool = True  # whether it is known where the telescope was; else the centre is as seen from the Earth's


def suns_seen(images):
    """The :class:`SunSeen` of each of ``images``, a list of (path, header,
    record, when): its FITS header ({} for a CASA image), its coordsys record
    (used for a CASA image only) and its time, a datetime in UTC. None for an
    image it cannot be worked out for.

    The centre is that of ``observer.sun_axes``: seen from the telescope the
    image names, else from the Earth's centre. It opens an image with CASA
    only to find a telescope it has not met yet."""
    together = {}  # where they were seen from -> their places in ``images``
    for place, (_path, header, record, _when) in enumerate(images):
        # (one that names its observer has one of its own)
        key = (place,) if names_its_observer(header) else _telescope(header, record)
        together.setdefault(key, []).append(place)

    suns = [None] * len(images)
    for places in together.values():
        group = [images[place] for place in places]
        try:
            found = _group_seen(group)
        except Exception as e:
            logger.info("The Sun of %d images at once: %s", len(group), e)
            found = [_alone(image) for image in group]
        for place, sun in zip(places, found):
            suns[place] = sun
    return suns


def sun_seen(path, header, record, when):
    """The :class:`SunSeen` of one image, given as to ``suns_seen``, or None:
    for images that come one at a time. Those of a series share the work,
    which is done for the start and the end of the ten minutes they are in."""
    if names_its_observer(header):
        return suns_seen([(path, header, record, when)])[0]
    into = timedelta(seconds=(when.minute * 60 + when.second) % _STRIDE_S, microseconds=when.microsecond)
    key = (_telescope(header, record), when - into)
    if key not in _strides:
        if len(_strides) >= _MOST_SITES:
            _strides.pop(next(iter(_strides)))
        ends = (when - into, when - into + timedelta(seconds=_STRIDE_S))
        # (only what says where the telescope was: without a word on its RA/Dec, an image is in J2000)
        site = {name: header.get(name) for name in SITE_KEYS} if header else {}
        its = {name: part for name, part in (record or {}).items() if name.startswith("telescope")}
        _strides[key] = suns_seen([(path, site, its, end) for end in ends])
    first, last = _strides[key]
    if first is None or last is None:
        return None
    part = into.total_seconds() / _STRIDE_S
    ra, dec, north, radius = (a + part * ((b - a + 180) % 360 - 180) for a, b in zip(first[:4], last[:4]))
    sun = SunSeen(ra % 360, dec, north, radius, first.placed)
    header = header or header_of_record(record)
    return sun if of_2000(header) else _in_own_radec(axes_of(sun), radius, first.placed, header, when)


def site_known(header):
    """Whether ``site_of`` knows the telescope of a FITS file with ``header``
    without a look at the file."""
    return _telescope(header, None) in _sites or site_in_header(header) is not None


def site_of(path, header, record=None):
    """Where the telescope of an image was, an EarthLocation, or None if the
    image does not say: ``path``, its FITS ``header`` ({} for a CASA image)
    and the coordsys ``record`` of a CASA image. It opens the image with CASA
    only to find a telescope it has not met yet and the header does not place."""
    key = _telescope(header, record)
    if key not in _sites:
        site = site_in_header(header)
        if site is None:
            try:
                site, _name = _quietly(telescope_site, path, header)
            except Exception as e:
                logger.info("The Sun as seen from the Earth's centre for %s: %s", path, e)
        if len(_sites) >= _MOST_SITES:
            _sites.pop(next(iter(_sites)))
        _sites[key] = site
    return _sites[key]


def _telescope(header, record):
    """What of an image says where its telescope was, as a key."""
    if header:
        return tuple(str(header.get(name)) for name in SITE_KEYS)
    return str((record or {}).get("telescope")), str((record or {}).get("telescopeposition"))


def _alone(image):
    """The SunSeen of one image of a group, None if it has none (a time no
    ephemeris covers spoils a group, not the others in it)."""
    try:
        return _group_seen([image])[0]
    except Exception as e:
        logger.warning("Where the Sun is in %s could not be worked out: %s", image[0], e)
        return None


def _group_seen(images):
    """The SunSeen of ``images`` that were all seen from one place."""
    times = Time([when for _path, _header, _record, when in images], scale="utc")
    path, header, record, _when = images[0]
    if names_its_observer(header):
        placed, observer = True, _quietly(_seen_from, path, header, times[0])[0].reshape(1)
    else:
        site = site_of(path, header, record)
        placed, observer = site is not None, in_space(site, times)
    # (what is seen in the middle of the disk is a radius nearer than the Sun's centre)
    radii = np.degrees(np.arcsin(R_SUN_M / np.linalg.norm(from_the_sun(observer), axis=-1)))
    return [
        _in_own_radec(axes, float(radius), placed, header or header_of_record(record), when)
        for axes, radius, (_path, header, record, when) in zip(solar_axes(observer, times), radii, images)
    ]


def _in_own_radec(axes, radius, placed, header, when):
    """The SunSeen of the Sun's ``axes`` of J2000, in the RA/Dec of the image with the FITS ``header``."""
    turn = turn_to_2000(header, when, axes[0], guess=True)
    axes = axes if turn is None else axes @ turn
    return SunSeen(*radec_of(axes[0]), solar_north_angle(axes), radius, placed)


def axes_of(sun):
    """The Sun's axes in RA/Dec (observer.solar_axes) with the Sun as ``sun``
    (a SunSeen)."""
    ra, dec, angle = np.radians(sun[:3])
    centre = np.array([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)])
    east = np.array([-np.sin(ra), np.cos(ra), 0.0])
    north = np.cos(angle) * np.cross(centre, east) + np.sin(angle) * east
    return np.array([centre, np.cross(centre, north), north])


def axes_from(site, obstime):
    """The Sun's axes in RA/Dec (``observer.solar_axes``) at ``obstime`` for a
    telescope at ``site``, an EarthLocation: from a cubic through those at four
    times ten minutes apart, 1e-6 arcsec from its own. The four are worked
    out in the time of one, and are there for the next images."""
    place = obstime.utc.mjd * _STRIDES_A_DAY
    stride = math.floor(place)
    key = (*(axis.to_value(u.m) for axis in site.geocentric), stride)
    if key not in _axes:
        times = Time((stride + np.arange(-1, 3)) / _STRIDES_A_DAY, format="mjd", scale="utc")
        try:
            known = solar_axes(in_space(site, times), times)
        except Exception as e:  # (one of the four in a time no table covers)
            logger.info("The Sun at four times about %s: %s", obstime.isot, e)
            return solar_axes(in_space(site, obstime), obstime)
        if len(_axes) >= _MOST_SITES:
            _axes.pop(next(iter(_axes)))
        _axes[key] = known
    x = place - stride
    shares = (
        -x * (x - 1) * (x - 2) / 6, (x + 1) * (x - 1) * (x - 2) / 2, -(x + 1) * x * (x - 2) / 2, (x + 1) * x * (x - 1) / 6,
    )
    centre, _west, north = np.tensordot(shares, _axes[key], 1)
    centre = centre / np.linalg.norm(centre)
    north = north - (north @ centre) * centre
    north = north / np.linalg.norm(north)
    return np.array([centre, np.cross(centre, north), north])


def _offsets(ra0, dec0, ra, dec):
    """The direction (ra, dec) in the axes of (ra0, dec0), all in radians:
    the parts of its unit vector to the east, to the north and along it."""
    turn = ra - ra0
    along, up = np.cos(dec) * np.cos(turn), np.sin(dec)
    return (
        np.cos(dec) * np.sin(turn),
        up * np.cos(dec0) - along * np.sin(dec0),
        along * np.cos(dec0) + up * np.sin(dec0),
    )


def solar_xy(sun, ra, dec):
    """Solar X and Y in arcsec of the positions ``ra``, ``dec`` (degrees,
    numbers or arrays) on the sky with the Sun as ``sun`` (a SunSeen). Within
    a degree of the Sun it is what sunpy gives to some 0.02 arcsec."""
    east, north, along = _offsets(
        np.radians(sun.ra), np.radians(sun.dec), np.radians(ra), np.radians(dec)
    )
    cos_p, sin_p = np.cos(np.radians(sun.north)), np.sin(np.radians(sun.north))
    west_of_sun = north * sin_p - east * cos_p
    north_of_sun = north * cos_p + east * sin_p
    x = np.degrees(np.arctan2(west_of_sun, along)) * 3600
    y = np.degrees(np.arcsin(north_of_sun)) * 3600
    return x, y
