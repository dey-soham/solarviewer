"""
How often each value is found among the pixels of a region: the bars, the
distributions that can be compared with them, and both as a table and as a
figure. (Painted in the window: histogram_plot.py.)
"""

import math
from functools import cached_property
from typing import NamedTuple

import numpy as np

from ..dialogs.form import readable_number
from ..processing.figure_names import names_over
from ..ui.styles import palette_for

BINS, FEWEST, MOST = 50, 10, 500  # bars, as it opens and at least and at most
AT_ONCE = 300_000  # so many values are counted between two moves of the mouse
# The most points the Poisson curve is worked out at
POISSON_POINTS = 2000
# Of a logarithmic scale: the pixels at its foot (a curve goes on to nothing, a bar has a
# pixel), and how many times the highest bar or curve there is room for
FLOOR, LOG_ROOM = 0.5, 1.6
COLOURS = {"Gaussian": 1, "Poisson": 2}  # of the palette's for curves; the bars have the first
APART = 150  # bars at most with a gap between them, in a figure


class Bars(NamedTuple):
    """The pixels counted between the ``edges``, one more of them than of the
    ``counts``, and how many are lower or higher than all of these."""

    counts: object
    edges: object
    below: int
    above: int


class Curve(NamedTuple):
    """A distribution over the bars. Without points (None) there is only what is
    ``said`` of it: why it is not there."""

    name: str
    x: object
    y: object
    said: str


def _gaussian(x, peak, mean, sigma):
    return peak * np.exp(-((x - mean) ** 2) / (2 * sigma**2))


def _reduced_chi_squared(counts, expected, parameters):
    """Of the bars that have pixels, each with the error of its count."""
    filled = counts > 0
    freedom = np.count_nonzero(filled) - parameters
    if freedom <= 0:
        return np.nan
    return np.sum((counts[filled] - expected[filled]) ** 2 / counts[filled]) / freedom


class Histogram:
    """Of ``values``, a region's pixels without the blank ones, which are
    ``quantity`` ("Flux") in ``unit``. ``title`` says of what image and where,
    and ``short_title`` over the figure; ``stem`` is the path of a file of it
    without its ending."""

    def __init__(self, values, quantity, unit, title, short_title, stem):
        self.values, self.quantity, self.unit = values, quantity, unit
        self.title, self.short_title, self.stem = title, short_title, stem
        self.low, self.high = float(np.min(values)), float(np.max(values))
        self.mean, self.std = np.mean(values), np.std(values) if self.high > self.low else 0.0

    @property
    def whole(self):
        """From where to where the bars of all the values go (as numpy has them round a single value)."""
        return (self.low, self.high) if self.high > self.low else (self.low - 0.5, self.high + 0.5)

    @cached_property
    def median(self):
        return np.median(self.values)

    def name(self, unit=None):
        """What the values are, for an axis: "Flux (Jy/beam)", or in another ``unit``."""
        unit = self.unit if unit is None else unit
        return f"{self.quantity} ({unit})" if unit else self.quantity

    def bars(self, bins=BINS, span=None):
        """The values counted in ``bins`` bars: all of them, or those in
        ``span`` (from, to)."""
        counts, edges = np.histogram(self.values, bins=bins, range=span)
        if span is None:
            return Bars(counts, edges, 0, 0)
        return Bars(counts, edges, *(int(np.count_nonzero(out)) for out in (self.values < span[0], self.values > span[1])))

    def bars_over(self, bars, span):
        """Those that go on as ``bars`` do, all over a ``span`` that these need not reach, and
        a little beyond. They are as wide or, where that would be too many, wider."""
        first, width = float(bars.edges[0]), float(bars.edges[1] - bars.edges[0])
        width *= max(1, math.ceil((span[1] - span[0]) / (MOST * width)))
        before, after = math.floor((span[0] - first) / width), math.ceil((span[1] - first) / width)
        return self.bars(max(after - before, 1), (first + before * width, first + max(after, before + 1) * width))

    def _in_unit(self, text):
        return f"{text} {self.unit}" if self.unit else text

    def gaussian(self, bars):
        """The Gaussian fitted to the ``bars``, as noise has them."""
        from scipy.optimize import curve_fit

        counts, edges = bars.counts, bars.edges
        if self.std == 0:
            return Curve("Gaussian", None, None, "Every pixel has the same value")
        middles = (edges[:-1] + edges[1:]) / 2
        try:
            best, covariance = curve_fit(
                _gaussian, middles, counts, p0=(np.max(counts), self.mean, self.std), maxfev=5000
            )
        except (RuntimeError, ValueError):
            return Curve("Gaussian", None, None, "The bars do not follow one")
        errors = np.sqrt(np.diag(covariance))
        if not np.isfinite(errors).all():
            return Curve("Gaussian", None, None, "There are too few bars to fit one")
        if errors[2] > abs(best[2]):  # (any width would do as well)
            return Curve("Gaussian", None, None, "The bars do not follow one")
        best[2] = abs(best[2])  # (its square is what is fitted)
        xs = np.linspace(edges[0], edges[-1], 300)
        peak, mean, sigma = (
            f"{readable_number(value)} ± {readable_number(error, 2)}" for value, error in zip(best, errors)
        )
        fit = _reduced_chi_squared(counts, _gaussian(middles, *best), 3)
        return Curve("Gaussian", xs, _gaussian(xs, *best), (
            f"Mean {self._in_unit(mean)}, σ {self._in_unit(sigma)}, peak {peak} pixels, "
            f"reduced χ² {readable_number(fit, 3)}"
        ))

    def poisson(self, bars):
        """The Poisson distribution of the pixels' mean, and how well it goes
        with the ``bars``."""
        from scipy.stats import poisson

        counts, edges = bars.counts, bars.edges
        if self.mean <= 0:
            return Curve("Poisson", None, None, "There is none for a mean of 0 or less")
        in_a_bar = self.values.size * (edges[1] - edges[0])
        # At most a curve's worth of points: on a map in K every whole number
        # in the range would not fit in memory
        low, high = max(0, int(edges[0])), max(0, int(edges[-1]))
        xs = np.unique(np.linspace(low, high, min(high - low + 1, POISSON_POINTS)).round())
        middles = ((edges[:-1] + edges[1:]) / 2).astype(int)
        fit = _reduced_chi_squared(counts, poisson.pmf(middles, self.mean) * in_a_bar, 1)
        return Curve("Poisson", xs, poisson.pmf(xs, self.mean) * in_a_bar, (
            f"λ {readable_number(self.mean)}, the pixels' mean, reduced χ² {readable_number(fit, 3)}"
        ))

    def marks(self):
        """[(name, line style, values)] of the lines at the mean and round it."""
        return [
            ("Mean", "-", [self.mean]), ("Median", "--", [self.median]),
            ("Mean ± σ", ":", [self.mean - self.std, self.mean + self.std]),
        ]

    def marks_over(self, bars):
        """Those of them that the ``bars`` reach over."""
        low, high = bars.edges[0], bars.edges[-1]
        seen = [(name, style, [at for at in values if low <= at <= high]) for name, style, values in self.marks()]
        return [mark for mark in seen if mark[2]]

    # ------------------------------------------------------------ taken along
    def columns(self, bars):
        """The table: [(its name in a file, its title for a spreadsheet, the numbers)]."""
        unit = self.unit
        return [
            (f"{name}_{unit}" if unit else name, f"{name} ({unit})" if unit else name, edges)
            for name, edges in (("From", bars.edges[:-1]), ("To", bars.edges[1:]))
        ] + [("Pixels", "Pixels", bars.counts)]

    def draw(self, figure, bars, logarithmic=False, marked=False, curves=(), dark=False, title=True, grid=True, legend=True):
        """The plot on the empty ``figure``, in the look (processing.figure_colours.look) that is
        set, with a title and what its lines are."""
        palette, ax = palette_for("dark" if dark else "light"), figure.add_subplot(111)
        ink = dict(color=palette["text_2"], linewidth=1.5)
        ax.bar(
            bars.edges[:-1], bars.counts, np.diff(bars.edges), align="edge", color=palette["curve"], alpha=0.75,
            edgecolor=ax.get_facecolor(), linewidth=0.5 if len(bars.counts) <= APART else 0,
        )
        for name, style, values in self.marks_over(bars) if marked else ():
            for number, value in enumerate(values):
                ax.axvline(value, linestyle=style, label=None if number else name, **ink)
        most = [bars.counts.max()]
        for curve in curves:
            if curve.x is not None:
                ax.plot(curve.x, curve.y, color=palette["curve_colors"][COLOURS[curve.name]], linewidth=2, label=curve.name)
                most.append(curve.y.max())
        if logarithmic:
            ax.set_yscale("log")
            # (a curve goes on to nothing: by itself Matplotlib left as much room over it, up to 10¹⁷)
            ax.set_ylim(FLOOR, max(most) * LOG_ROOM if len(most) > 1 else None)
        ax.set_xlim(bars.edges[0], bars.edges[-1])
        if title:
            ax.set_title(self.short_title, wrap=True)
        ax.set_xlabel(self.name())
        ax.set_ylabel("Pixels")
        if grid:
            ax.grid(True, alpha=0.3)
        if legend and ax.get_legend_handles_labels()[0]:
            names_over(figure)
