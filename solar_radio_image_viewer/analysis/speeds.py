"""
Speeds from a time-distance map: what moves evenly along the line is a
straight streak there, and the user lays a line over it.
"""

import math
from typing import NamedTuple, Optional

from ..processing.plasma import R_SUN_KM
from ..tools.fitting import with_error

RSUN = "R☉"
# How a length is given: {unit: how many there are to a solar radius}; besides
# those in arcsec, which come from the images
PER_RADIUS = {RSUN: 1.0, "Mm": R_SUN_KM / 1000}


class Speed(NamedTuple):
    """A line on the map, from an earlier place to a later one: each is (the
    time in MJD seconds, how far along the line in arcsec or pixels)."""

    frequency: Optional[float]  # of the images the map is of (Hz)
    start: tuple
    end: tuple
    steps: tuple  # how finely the two could be placed: seconds, and arcsec or pixels

    @property
    def value(self):
        """How far it goes in a second."""
        return (self.end[1] - self.start[1]) / (self.end[0] - self.start[0])

    @property
    def error(self):
        """What the size of a pixel of the map leaves open: each of the two
        places is somewhere in its pixel, in time and along the line."""
        seconds = self.end[0] - self.start[0]
        return math.hypot(self.steps[1], self.value * self.steps[0]) / math.sqrt(6) / seconds


def in_unit(unit, radius):
    """How many of ``unit`` there are to an arcsec, where the Sun has a
    ``radius`` in arcsec."""
    return PER_RADIUS[unit] / radius if unit in PER_RADIUS else 1.0


def speed_text(value, error, radius):
    """Arcsec a second as "742 ± 31 km/s"; without the Sun's ``radius`` as
    they are."""
    if radius is None:
        return f"{with_error(value, error)} ″/s"
    scale = R_SUN_KM / radius
    return f"{with_error(value * scale, error * scale)} km/s"


def in_radii(value, error, radius):
    """The same as "0.0640 ± 0.0027 R☉/min"."""
    return f"{with_error(value / radius * 60, error / radius * 60)} {RSUN}/min"
