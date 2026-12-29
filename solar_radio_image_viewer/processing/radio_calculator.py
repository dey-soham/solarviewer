"""
The sums of the Solar radio calculator that are not of the corona's plasma
(those are in plasma.py) nor of units of brightness (maps.py): the resolution
of a baseline, solar flux units, the Sun on a day and lengths on it.

No Qt here.
"""

import math
from functools import lru_cache
from typing import NamedTuple

from ..coordinates.sun_globe import AU_M, R_SUN_M, position_angle, sun_distance, sun_radius
from ..utils.typed_times import typed_time
from .plasma import LIGHT_KM_S

ARCSEC = math.radians(1 / 3600)
JANSKYS_IN_SFU = 1e4  # (1 sfu is 10⁻²² W m⁻² Hz⁻¹)


def resolution(baseline, frequency):
    """The fringes' width in arcsec (λ / B) of a ``baseline`` in km at a
    ``frequency`` in MHz. The same sum gives the baseline of a resolution."""
    return LIGHT_KM_S / (frequency * 1e6) / baseline / ARCSEC


class SunOn(NamedTuple):
    """The Sun at one time, from the Earth."""

    distance: float  # in au
    radius: float  # apparent, in arcsec
    p: float  # the angles P, B0 and L0, in degrees
    b0: float
    l0: float
    rotation: float  # the Carrington rotation, and how much of it has passed


@lru_cache(64)
def sun_on(when):
    """:class:`SunOn` at ``when`` (a datetime in UTC), by sunpy; the distance
    and the size as the solar disk on an image has them."""
    from astropy.time import Time
    from sunpy.coordinates import sun

    when = Time(when)
    return SunOn(
        sun_distance({}, when) * R_SUN_M / AU_M,
        sun_radius({}, when) * 3600,
        position_angle(when),
        *(float(angle.to_value("deg")) for angle in (sun.B0(when), sun.L0(when))),
        float(sun.carrington_rotation_number(when)),
    )


def seconds_of(text):
    """The seconds a time says, "13:25:10.5" (of the day, also with the day before
    it), "25:10.5" or a number of them; None for what is no time."""
    typed = typed_time(text)
    if typed is not None and typed.clock is not None and (typed.day is not None or text.count(":") == 2):
        return typed.clock.total_seconds()
    parts = text.strip().split(":")
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        return None
    if len(parts) > 3 or not all(0 <= n < 60 for n in numbers[1:]) or not all(map(math.isfinite, numbers)):
        return None
    return sum(n * 60**power for power, n in enumerate(reversed(numbers)))


def seconds_between(start, end):
    """The seconds from one time to another, each as it is read off a
    spectrum (see seconds_of); None if one is no time. An end that is
    earlier by more than half a day is after midnight."""
    seconds = [seconds_of(text) for text in (start, end)]
    if None in seconds:
        return None
    between = seconds[1] - seconds[0]
    return between + 86400 if between < -43200 else between
