"""
The Sun at the time of an image, as who took the image saw it: for the page Info.

It is worked out in one of the processes that a series is read in: sunpy takes a
while the first time, and CASA, which is asked where a telescope is, may not be
used on two threads at once.
"""

from typing import NamedTuple, Optional

from .fits_io import is_fits
from .image_meta import image_header

BY_THE_EARTH = 2  # degrees round the Sun: who is no farther from the Earth sees the Sun's pole as we do


class SunThen(NamedTuple):
    """What a day alone (an image that does not say the time) is not enough for
    is None."""

    ra: Optional[float]  # of its centre, in degrees (J2000)
    dec: Optional[float]
    seen_from: str  # the telescope that this is as seen from, "" for the middle of the Earth
    distance: float  # in au
    radius: float  # its apparent one, in arcsec
    p: Optional[float]  # the angles P, B0 and L0, in degrees; P for who sees it from the Earth
    b0: float
    l0: Optional[float]


def sun_of(path, when, day_alone=False):
    """The :class:`SunThen` of the image at ``path``, taken at ``when`` (a
    datetime in UTC; of a ``day_alone`` its beginning). The numbers are those
    the solar disk and the solar grid are drawn with, and P is that of the
    calculator."""
    from astropy.time import Time
    from sunpy.coordinates import sun

    from ..coordinates.observer import sun_radec
    from ..coordinates.sun_globe import AU_M, R_SUN_M, globe_seen, meridian_zero, sun_radius

    header = image_header(path) if is_fits(path) else {}
    when = Time(when)
    globe = globe_seen(header, when)
    from_the_earth = abs(globe.lon) <= BY_THE_EARTH
    ra, dec, seen_from = (None, None, "") if day_alone else sun_radec(path, header, when)
    return SunThen(
        ra, dec, seen_from or "",
        globe.distance * R_SUN_M / AU_M,
        sun_radius(header, when) * 3600,
        float(sun.P(when).to_value("deg")) if from_the_earth else None,
        globe.lat,
        None if day_alone else (meridian_zero(globe, when) + globe.lon) % 360,
    )
