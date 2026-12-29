"""
Speeds: of what moves along the line of a time-distance map, where the user
lays a line over its streak; and of a source that is followed, from a straight
line through its places against time.
"""

import math
from typing import NamedTuple, Optional

import numpy as np

from ..processing.plasma import R_SUN_KM
from ..tools.fitting import with_error

RSUN = "R☉"
IN_THE_SKY = "In the plane of the sky: what moves towards us or away is faster"
# How a length is given: {unit: how many there are to a solar radius}; besides
# those in arcsec, which come from the images
PER_RADIUS = {RSUN: 1.0, "Mm": R_SUN_KM / 1000}
LIGHT_KM_S = 299792.458
FAST = 0.01  # of the speed of light: from there on a speed is told as a part of it


class Speed(NamedTuple):
    """A line on the map, from an earlier place to a later one: each is (the
    time in MJD seconds, how far along the line in arcsec or pixels)."""

    frequency: Optional[float]  # of the images the map is of (Hz)
    start: tuple
    end: tuple
    steps: tuple  # how finely the two could be placed: seconds, and arcsec or pixels
    images: tuple = ()  # which the map is of: (their folder, the plane of each)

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


class StraightLine(NamedTuple):
    """What was found; ``error`` is one standard deviation, NaN from two
    points, which are always on a line."""

    slope: float
    error: float
    value: float  # at ``middle``
    middle: float  # of the points used
    count: int  # of them

    def at(self, x):
        return self.value + self.slope * (np.asarray(x) - self.middle)


def fit_line(x, y):
    """The StraightLine through the values ``y`` at ``x``, by least squares,
    each point as good as another: the error is from how they scatter round the
    line, each counted where it is, as those at the ends turn the line most (and
    are the worst of a burst). Points without a value are left out. None from
    fewer than two."""
    used = np.isfinite(y)
    x, y = np.asarray(x, float)[used], np.asarray(y, float)[used]
    if len(np.unique(x)) < 2:
        return None
    middle, height = x.mean(), y.mean()
    away = x - middle
    spread = float((away**2).sum())
    slope = float((away * (y - height)).sum()) / spread
    error = math.nan
    if len(x) > 2:
        left = y - height - slope * away
        # (what is left at a point is less than its error, by how much it holds the line)
        free = 1 - 1 / len(x) - away**2 / spread
        errors = np.full(len(x), (left**2).sum() / (len(x) - 2))
        errors[free > 1e-9] = left[free > 1e-9] ** 2 / free[free > 1e-9]
        error = math.sqrt(float((away**2 * errors).sum())) / spread
    return StraightLine(slope, error, float(height), float(middle), len(x))


class Motion(NamedTuple):
    """How something moves in the plane of the sky; the errors are NaN where
    those of the lines are."""

    speed: float  # arcsec a second
    speed_error: float
    angle: float  # degrees from solar north through east
    angle_error: float


def motion(west, north):
    """The Motion of what goes along the StraightLines ``west`` and ``north``
    in Solar X and Y; None without them, or if it stands still."""
    if west is None or north is None:
        return None
    speed = math.hypot(west.slope, north.slope)
    if not speed > 0:
        return None
    along, across = (west.slope * west.error, north.slope * north.error), (north.slope * west.error, west.slope * north.error)
    angle = math.degrees(math.atan2(-west.slope, north.slope)) % 360
    return Motion(speed, math.hypot(*along) / speed, angle, math.degrees(min(math.hypot(*across) / speed**2, math.pi)))


def in_unit(unit, radius):
    """How many of ``unit`` there are to an arcsec, where the Sun has a
    ``radius`` in arcsec."""
    return PER_RADIUS[unit] / radius if unit in PER_RADIUS else 1.0


def measured(value, error):
    """"742 ± 31"; without the ± where the error is not known. Below zero with a hyphen, for
    files; on the screen it is a true_minus."""
    return with_error(value, error if math.isfinite(error) else None).replace("−", "-")


def angle_text(angle, error):
    """"240.1 ± 0.8°": to a hundredth of a degree at most."""
    if not math.isfinite(error):
        return f"{angle:.1f}°"
    digits = 0 if error >= 3 else 1 if error >= 0.1 else 2
    return f"{angle:.{digits}f} ± {max(error, 0.01):.{digits}f}°"


def speed_text(value, error, radius):
    """Arcsec a second as "742 ± 31 km/s"; without the Sun's ``radius`` as
    they are."""
    if radius is None:
        return f"{measured(value, error)} ″/s"
    scale = R_SUN_KM / radius
    return f"{measured(value * scale, error * scale)} km/s"


def told_otherwise(value, error, radius):
    """The same as "0.0640 ± 0.0027 R☉/min"; what is as fast as the electrons
    of a type III burst as a part of the speed of light, "0.200 ± 0.004 c"."""
    of_light = R_SUN_KM / radius / LIGHT_KM_S
    if abs(value) * of_light >= FAST:
        return f"{measured(value * of_light, error * of_light)} c"
    return f"{measured(value / radius * 60, error / radius * 60)} {RSUN}/min"
