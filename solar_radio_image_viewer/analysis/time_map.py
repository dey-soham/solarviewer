"""
The numbers of a time-distance map: what the images have along a line, as
measured, as what changed from image to image or over its median along time,
and how that is put on the even grid of a plot.
"""

import warnings
from typing import NamedTuple

import numpy as np

from ..processing.ranges import compute_range

AS_MEASURED, DIFFERENCE, RATIO = "as measured", "difference", "ratio"
FLOOR = 3  # times the noise of an image: what a median is above to be divided by, as another image is (processing/series.difference)


class TimeMap(NamedTuple):
    """Values [image, place along the line]."""

    starts: np.ndarray  # from where on the time axis each image counts ...
    ends: np.ndarray  # ... to where
    places: np.ndarray  # how far along the line the values are, ascending
    values: np.ndarray  # NaN where there is none

    @property
    def reach(self):
        """(from, to) along the line, to the edges of the outer values."""
        low, high = spans(self.places)
        return float(low[0]), float(high[-1])

    def at(self, x, y):
        """(which image is at ``x``, None if none is; which value along the
        line is nearest to ``y``)."""
        image = int(np.searchsorted(self.starts, x, "right")) - 1
        there = image >= 0 and x < self.ends[image]
        return image if there else None, int(np.argmin(np.abs(self.places - y)))

    def picture(self, across, up, size):
        """The map from ``across[0]`` to ``across[1]`` in time and ``up[0]`` to
        ``up[1]`` along the line, on ``size`` (columns, rows) of cells: an
        array [column, row]."""
        columns = _on_grid(self.starts, self.ends, self.values, across, size[0])
        return _on_grid(*spans(self.places), columns.T, up, size[1]).T


def usual_step(x, gaps=()):
    """From one of ``x`` to the next, as a rule; ``gaps`` are the numbers of
    the steps that are longer."""
    steps = np.delete(np.diff(x), list(gaps))
    return float(np.median(steps)) if len(steps) else 1.0


def spans(x, gaps=()):
    """(from where, to where) each of ``x`` counts: half the way to its
    neighbours; at a gap, and at the ends, half a usual step."""
    halves, edge = np.diff(x) / 2, usual_step(x, gaps) / 2
    halves[list(gaps)] = edge
    return x - np.concatenate([[edge], halves]), x + np.concatenate([halves, [edge]])


def _on_grid(starts, ends, values, view, count):
    """``values`` [one for each of the spans, ...] on ``count`` even cells from
    ``view[0]`` to ``view[1]``: that of the span a cell's middle is in, or the
    mean of all with their middle in it."""
    low, high = view
    cell = (high - low) / count
    middles = low + (np.arange(count) + 0.5) * cell
    at = np.searchsorted(starts, middles, "right") - 1
    there = (at >= 0) & (middles < ends[at])
    found = values[np.maximum(at, 0)]
    found[~there] = np.nan
    cells = np.floor(((starts + ends) / 2 - low) / cell).astype(int)
    first, last = np.searchsorted(cells, (0, count))
    cells, inside = cells[first:last], values[first:last]
    begins = np.flatnonzero(np.diff(cells, prepend=-1))
    if len(begins) == len(cells):  # (none has two)
        return found
    known = np.isfinite(inside)
    sums = np.add.reduceat(np.where(known, inside, 0), begins, axis=0)
    counts = np.add.reduceat(known, begins, axis=0, dtype=np.int32)
    with np.errstate(invalid="ignore", divide="ignore"):
        found[cells[begins]] = sums / counts
    return found


def shown_as(kind, values, noise, gaps=(), part=slice(None)):
    """``values`` [image, place] as a map of that ``kind`` has them. There is
    no difference over the steps ``gaps``, nor of the first image; the median
    is that of the images ``part``, and nothing is divided by one that is lost
    in the ``noise`` they have (NaN where it is not known), or not above zero."""
    if kind == DIFFERENCE:
        found = np.full_like(values, np.nan)
        found[1:] = values[1:] - values[:-1]
        found[np.array(gaps, int) + 1] = np.nan
        return found
    if kind == RATIO:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # (a place that is blank in all images)
            median, lost = np.nanmedian(values[part], axis=0), FLOOR * np.nanmedian(noise[part])
        with np.errstate(invalid="ignore"):
            return values / np.where(median > (lost if lost > 0 else 0), median, np.nan)
    return values


def usual_range(kind, values):
    """(low, high) for the colours of ``values``: all but the lowest and the
    highest percent; as far below zero as above it for a difference."""
    low, high = compute_range(values, "p1_99")
    if kind == DIFFERENCE:
        high = max(abs(low), abs(high))
        low = -high
    if np.isfinite(low) and not high > low:
        low, high = compute_range(values, "minmax")
    if not high > low:
        low, high = (low - 0.5, low + 0.5) if np.isfinite(low) else (0.0, 1.0)
    return float(low), float(high)
