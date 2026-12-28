"""
The numbers of the maps against time. Of a time-distance map: what the images
have along a line, as measured, as what changed from image to image or over its
median along time. Of a dynamic spectrum: what they have at each frequency. And
how that is put on the even grid of a plot.
"""

import warnings
from typing import NamedTuple

import numpy as np

from ..core.light_curve import STANDS_OUT, standing_out
from ..processing.ranges import compute_range

AS_MEASURED, DIFFERENCE, RATIO = "as measured", "difference", "ratio"
FLOOR = 3  # times the noise of an image: what a median is above to be divided by, as another image is (processing/series.difference)


def _which(starts, ends, x):
    """Which of the spans ``x`` is in, None if in none."""
    at = int(np.searchsorted(starts, x, "right")) - 1
    return at if at >= 0 and x < ends[at] else None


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
        return _which(self.starts, self.ends, x), int(np.argmin(np.abs(self.places - y)))

    def picture(self, across, up, size):
        """The map from ``across[0]`` to ``across[1]`` in time and ``up[0]`` to
        ``up[1]`` along the line, on ``size`` (columns, rows) of cells: an
        array [column, row]."""
        columns = _on_grid(self.starts, self.ends, self.values, across, size[0])
        return _on_grid(*spans(self.places), columns.T, up, size[1]).T


class Row(NamedTuple):
    """What the images at one frequency have."""

    starts: np.ndarray  # as those of a TimeMap
    ends: np.ndarray
    values: np.ndarray


class SpectrumMap(NamedTuple):
    """Values against time and frequency: the images at each frequency have
    times of their own."""

    rows: tuple  # a Row for each frequency
    places: np.ndarray  # where these are on their axis, ascending
    gaps: tuple = ()  # after which of them others are missing

    @property
    def reach(self):
        """(from, to) in frequency, to the edges of the outer rows."""
        low, high = spans(self.places, self.gaps)
        return float(low[0]), float(high[-1])

    def at(self, x, y):
        """(which row is nearest to ``y``; which of its images is at ``x``,
        None if none is, or the row does not reach to ``y``)."""
        row = int(np.argmin(np.abs(self.places - y)))
        low, high = (edges[row] for edges in spans(self.places, self.gaps))
        return row, _which(self.rows[row].starts, self.rows[row].ends, x) if low <= y <= high else None

    def picture(self, across, up, size):
        """As that of a TimeMap."""
        columns = [_on_grid(row.starts, row.ends, row.values[:, np.newaxis], across, size[0]) for row in self.rows]
        return _on_grid(*spans(self.places, self.gaps), np.concatenate(columns, axis=1).T, up, size[1]).T


def usual_step(x, gaps=()):
    """From one of ``x`` to the next, as a rule; ``gaps`` are the numbers of
    the steps that are longer. (Images can be of one time.)"""
    steps = np.delete(np.diff(x), list(gaps))
    steps = steps[steps > 0]
    return float(np.median(steps)) if len(steps) else 1.0


def spans(x, gaps=(), step=None):
    """(from where, to where) each of ``x`` counts: half the way to its
    neighbours; at a gap, and at the ends, half a usual ``step``."""
    halves, edge = np.diff(x) / 2, (step or usual_step(x, gaps)) / 2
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


def over_median(values, part=slice(None)):
    """``values`` over the median of the ``part`` of them, NaN where that is
    not above zero."""
    known = values[part][np.isfinite(values[part])]
    median = np.median(known) if len(known) else np.nan
    return values / (median if median > 0 else np.nan)


def unbroken(rows, timed=False):
    """The values of each of the ``rows`` of a SpectrumMap without those that set no
    scale (light_curve.standing_out; ``timed``: they are in seconds). Here a burst may
    well be in one image alone, as it drifts on: what stands out counts where a
    frequency beside has some of it, too, in the images of that time or in those
    before and after."""
    found = [row.values for row in rows]
    for number, row in enumerate(rows):
        times = (row.starts + row.ends) / 2 if timed else None
        for at in standing_out(row.values, np.ones(len(row.values), bool), times):
            start, end, least = row.starts[at], row.ends[at], abs(row.values[at]) / STANDS_OUT
            beside = (*rows[max(0, number - 1) : number], *rows[number + 1 : number + 2])
            near = (other.values[(other.ends > 2 * start - end) & (other.starts < 2 * end - start)] for other in beside)
            if not any((np.abs(values) > least).any() for values in near):
                found[number] = np.where(np.arange(len(row.values)) == at, np.nan, found[number])
    return found


def by_logarithm(places):
    """Whether ``places``, ascending and above zero, are more evenly apart by
    their logarithms."""
    if len(places) < 3:
        return False
    steps, logarithms = np.diff(places), np.diff(np.log(places))
    return bool(logarithms.std() / logarithms.mean() < steps.std() / steps.mean())


def missing_between(places):
    """After which of many ``places`` some are missing: the next is more than
    2.5 usual steps away."""
    steps = np.diff(places)
    return tuple(np.flatnonzero(steps > 2.5 * np.median(steps)).tolist()) if len(places) >= 8 else ()


def one_time(times, apart, steps):
    """What images of several frequencies are of one time: those less than
    ``apart`` after the first of them. ``times`` has, for each frequency, those
    of its images, and ``steps`` from one to the next, as a rule. Returns (the
    times; [time, frequency]: which of the images there it is). A time is that of
    the last of its images: by then all of them were being taken (they begin at
    theirs). A frequency that has none of that time, as where they take turns, has
    there the nearest it has, or -1 if that is more than half a step away."""
    seconds = np.concatenate(times)
    row = np.repeat(np.arange(len(times)), list(map(len, times)))
    number = np.concatenate([np.arange(len(some)) for some in times])
    groups, first = [], -np.inf  # {row: (its number, its time)}
    for at in np.argsort(seconds, kind="stable").tolist():
        if seconds[at] - first >= apart or row[at] in groups[-1]:
            first = seconds[at]
            groups.append({})
        groups[-1][row[at]] = number[at], seconds[at]
    when = np.array([max(time for _one, time in group.values()) for group in groups])
    # (a little more than half: a step can be longer than they are as a rule)
    images = np.array([_nearest(some, when, 0.55 * step) for some, step in zip(times, steps)]).T
    for line, group in zip(images, groups):
        line[list(group)] = [one for one, _time in group.values()]
    return when, images


def _nearest(x, wanted, within):
    """Which of ``x``, ascending, is nearest to each of ``wanted``: -1 where
    none is ``within`` that of it."""
    if not len(x):
        return np.full(len(wanted), -1)
    at = np.searchsorted((x[1:] + x[:-1]) / 2, wanted, "right")
    return np.where(np.abs(x[at] - wanted) <= within, at, -1)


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
