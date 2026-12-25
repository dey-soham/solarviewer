"""
A power law through a spectrum: value = a × frequency ^ index, a straight
line in the logarithms of both.
"""

import math
from typing import NamedTuple

import numpy as np


class PowerLaw(NamedTuple):
    """What was found; ``error`` is one standard deviation, NaN from two
    points, which are always on a line."""

    index: float
    error: float
    value: float  # at ``frequency``
    frequency: float  # the middle of the points used, on a logarithmic scale
    count: int  # of the points used

    def at(self, frequencies):
        return self.value * (np.asarray(frequencies) / self.frequency) ** self.index


def fit_power_law(frequencies, values):
    """The PowerLaw through ``values`` at ``frequencies``, by least squares of
    their logarithms, each point as good as another: the error is from how
    they scatter round the line. Points without a value, or not above zero,
    are left out. None from fewer than two frequencies."""
    frequencies, values = np.asarray(frequencies, float), np.asarray(values, float)
    with np.errstate(invalid="ignore"):
        used = np.isfinite(values) & (values > 0) & (frequencies > 0)
    x, y = np.log(frequencies[used]), np.log(values[used])
    if len(np.unique(x)) < 2:
        return None
    middle, height = x.mean(), y.mean()
    spread = float(((x - middle) ** 2).sum())
    index = float(((x - middle) * (y - height)).sum()) / spread
    error = math.nan
    if len(x) > 2:
        left = y - height - index * (x - middle)
        error = math.sqrt(float((left**2).sum()) / (len(x) - 2) / spread)
    return PowerLaw(index, error, math.exp(height), math.exp(middle), len(x))
