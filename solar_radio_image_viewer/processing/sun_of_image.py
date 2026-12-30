"""
The Sun at the time of an image, as who took the image saw it: for the page Info.

It is worked out on a thread beside the window, the Sun on a day of the calculator
too: sunpy is loaded there as soon as the program has started. The processes that a
series is read in would load it first, for two seconds, each of them.
"""

import threading
from concurrent.futures import Future
from functools import lru_cache
from typing import NamedTuple, Optional

from .fits_io import is_fits
from .image_meta import image_header, known_signature

BY_THE_EARTH = 2  # degrees round the Sun: who is no farther from the Earth sees the Sun's pole as we do
_one = threading.Lock()  # (what is asked for comes one after the other)


def ask_for_the_sun(of, *args):
    """The future that has ``of(*args)``: :func:`sun_of`, or ``sun_on`` of the calculator.
    That is a matter of 50 ms, and at once for what was asked before.

    (A thread that Python does not wait for at the end, as it does for those of an
    executor: while a disk did not answer, the program went on with its window long gone.)"""
    future = Future()

    def work_out():
        with _one:
            try:
                found = of(*args)
            except BaseException as e:
                future.set_exception(e)
            else:
                future.set_result(found)

    threading.Thread(target=work_out, name="the-sun", daemon=True).start()
    return future


class SunThen(NamedTuple):
    """What a day alone (an image that does not say the time) is not enough for
    is None."""

    ra: Optional[float]  # of its centre, in degrees (J2000)
    dec: Optional[float]
    own_ra: Optional[float]  # the same in the RA/Dec of the image, which can be others
    own_dec: Optional[float]
    own_system: str  # what these are of (layer_geometry.radec_system): "J2000", "ICRS", "B1950"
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
    return _sun_of(path, known_signature(path), when, day_alone)


@lru_cache(64)
def _sun_of(path, _signature, when, day_alone):
    from astropy.time import Time

    from ..coordinates.observer import find_telescope, own_axes, radec_of, said_by_casa, sun_axes, sun_radec
    from ..coordinates.sun_globe import AU_M, R_SUN_M, globe_seen, meridian_zero, position_angle, sun_radius
    from .layer_geometry import radec_system

    header = image_header(path) if is_fits(path) else {}
    when = Time(when)
    globe = globe_seen(header, when)
    from_the_earth = abs(globe.lon) <= BY_THE_EARTH
    ra, dec, seen_from, own = None, None, "", (None, None, "")
    if not day_alone:
        find_telescope(path, header)
        ra, dec, seen_from = sun_radec(path, header, when)
        # (of one in Solar XY those of the image that it was made of)
        own = *radec_of(own_axes(sun_axes(path, header, when), header)[0]), radec_system(header or said_by_casa(path))
    return SunThen(
        ra, dec, *own, seen_from or "",
        globe.distance * R_SUN_M / AU_M,
        sun_radius(header, when) * 3600,
        position_angle(when) if from_the_earth else None,
        globe.lat,
        None if day_alone else (meridian_zero(globe, when) + globe.lon) % 360,
    )
