"""
The spectrum as a Matplotlib figure, drawn as the viewer shows it: each
channel and sample where it is, UTC along time, the same colours. For the
comparison with the original and the figures saved to files
(spectra_save_figure.py), which are black on white, or light on dark for a
screen, whatever the application's theme.
"""

from dataclasses import dataclass, replace

import matplotlib.dates as mdates
import numpy as np
import numpy.ma as ma
from matplotlib.colors import FuncNorm, LinearSegmentedColormap, Normalize, PowerNorm
from matplotlib.image import AxesImage
from matplotlib.textpath import TextPath
from matplotlib.ticker import AutoLocator, FixedLocator, Formatter, FuncFormatter, Locator, NullFormatter
from matplotlib.transforms import Bbox, TransformedBbox

from ..processing.figure_colours import figure_palette
from .spectra_common import (
    AUTO,
    PERCENTILES,
    log_steepness,
    rebin,
    round_times,
    time_axis_name,
    time_step,
    time_texts,
    utc,
    value_texts,
)
from .spectra_range import range_of
from .spectrum_canvas import log_ticks

DAY0 = mdates.date2num(utc(0))  # (MJD seconds -> Matplotlib's days)
INK = "black"  # of a saved figure's text and lines
TEXT = 10  # and its text's size
SAMPLES = 3600, 1000  # of time and frequency that a figure is made of, more or less: of more, their means


def limits_of(values, scale):
    """(low, high) of ``values`` ((time, freq), masked) at the percentiles of the
    rule for the range ``scale`` (typed limits, of other values: 1–99%)."""
    if scale == AUTO:
        return range_of(ma.filled(values, np.nan))
    good = ma.masked_invalid(values).compressed()
    if not good.size:  # (all of it masked)
        return 0.0, 1.0
    low, high = np.percentile(good, PERCENTILES.get(scale, PERCENTILES["1-99%"]))
    return float(low), float(high)


def _taken(values, selector, axis):
    """``values``' samples along ``axis`` as the view draws them: a slice
    (a stretch of the axis), or the sample of each cell of its fine grid
    (-1: no sample there, NaN)."""
    if isinstance(selector, slice):
        return values[selector, :] if axis == 0 else values[:, selector]
    out = np.take(values, np.clip(selector, 0, None), axis=axis)
    if axis == 0:
        out[selector < 0, :] = np.nan
    else:
        out[:, selector < 0] = np.nan
    return out


def _cut(block, axis, low, high, view):
    """(the part of ``block``, whose cells span ``low`` to ``high`` along
    ``axis``, that is in ``view``, its own low and high); None when it is out of
    view."""
    n = block.shape[axis]
    cell = (high - low) / n
    first = max(0, int(np.floor((view[0] - low) / cell)))
    last = min(n, int(np.ceil((view[1] - low) / cell)))
    if last <= first:
        return None
    return block[first:last] if axis == 0 else block[:, first:last], low + first * cell, low + last * cell


def in_view(parts, view):
    """What of the ``parts`` of a spectrum (see SpectrumPicture.parts) is in
    ``view``, averaged to about as many values as SAMPLES says."""
    found = []
    for block, (x0, x1, y0, y1) in parts:
        along = _cut(block, 0, x0, x1, view[0])
        across = along and _cut(along[0], 1, y0, y1, view[1])
        if across:
            values = across[0]
            for axis, most in enumerate(SAMPLES):
                values = rebin(values, values.shape[axis] // most, axis)
            found.append((values, (*along[1:], *across[1:])))
    return found


def value_at(parts, x, y):
    """The value that the ``parts`` of a spectrum (see SpectrumPicture.parts) have at a
    place in the view's units, NaN where there is none."""
    for block, (x0, x1, y0, y1) in parts:
        if x0 <= x <= x1 and y0 <= y <= y1:
            across, up = block.shape
            return float(block[min(int((x - x0) / (x1 - x0) * across), across - 1),
                               min(int((y - y0) / (y1 - y0) * up), up - 1)])
    return np.nan


def _means(values, cells, axis):
    """``values`` in as many ``cells`` along ``axis``, fewer than there are of
    them: each the mean of what falls on it (NaN ignored), of a value that falls
    on two by its shares. Without half a value in it, it is blank."""
    edges = np.linspace(0, values.shape[axis], cells + 1)
    at = np.minimum(edges.astype(int), values.shape[axis] - 1)
    share = (edges - at).reshape((-1, 1) if axis == 0 else (1, -1))

    def within(amount):
        before = np.cumsum(amount, axis) - amount
        return np.diff(np.take(before, at, axis) + share * np.take(amount, at, axis), axis=axis)

    good = np.isfinite(values)
    there = within(good.astype(np.float64))
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(there > 0.499, within(np.where(good, values, 0.0)) / there, np.nan)


class _Samples(AxesImage):
    """A part of a spectrum on its axes, however large and fine the picture is
    made: of more samples than it has pixels, each pixel is their mean, as on the
    viewer's screen (Matplotlib would take one of them and leave out the rest)."""

    def make_image(self, renderer, magnification=1.0, unsampled=False):
        (x0, x1, y0, y1), view = self.get_extent(), self.axes.viewLim
        along = _cut(self.get_array(), 1, x0, x1, sorted(view.intervalx))
        across = along and _cut(along[0], 0, y0, y1, sorted(view.intervaly))
        if not across:
            return None, 0, 0, None
        values, box = across[0], Bbox.from_extents(along[1], across[1], along[2], across[2])
        drawn = TransformedBbox(box, self.get_transform())
        for axis, size in enumerate((drawn.height, drawn.width)):
            pixels = max(1, round(size * magnification))
            if values.shape[axis] > pixels:
                values = ma.masked_invalid(_means(ma.filled(values, np.nan), pixels, axis))
        return self._make_image(values, box, drawn, self.axes.bbox, magnification, unsampled=unsampled)


class _LogFrequencies(Locator):
    """Round frequencies along an axis of their log10, as many as there is
    room for, as the viewer labels them."""

    def __init__(self, factor):
        self.factor = factor  # (1000 on an axis in kHz)

    def __call__(self):
        low, high = sorted(self.axis.get_view_interval())
        box, upright = self.axis.axes.get_window_extent(), self.axis.axis_name == "y"
        size = (box.height if upright else box.width) * 72 / self.axis.axes.figure.dpi  # (points)
        shift = np.log10(self.factor)
        ticks = log_ticks(low + shift, high + shift, size, apart=16 if upright else 40)
        return [np.log10(v) - shift for v in ticks]


def name_frequencies(axis, factor=1.0, logarithmic=False):
    """The frequencies along ``axis``, in MHz (or, ``factor`` 1000, in kHz)
    at round values; ``logarithmic``: it is an axis of their log10."""
    axis.set_major_locator(_LogFrequencies(factor) if logarithmic else _Round(factor))
    axis.set_major_formatter(
        FuncFormatter(lambda v, _: f"{(10**v if logarithmic else v) * factor:.6g}")
    )
    axis.set_minor_formatter(NullFormatter())
    axis.set_label_text(f"Frequency ({'kHz' if factor == 1000 else 'MHz'})")


class _Times(Locator):
    """Round times along an axis, as many as there is room for, as the viewer
    chooses them."""

    ROOM, ROOM_OF_MINUTES = 60, 48  # points from one to the next, at least: "13:05:00", "13:05"

    def __call__(self):
        ends = sorted(self.axis.get_view_interval())
        low, high = ((x - DAY0) * 86400 for x in ends)
        points = max(self.axis.axes.get_window_extent().width * 72 / self.axis.axes.figure.dpi, 1)
        step = time_step(low, high, points, self.ROOM, self.ROOM_OF_MINUTES, self._room_of)
        # (Matplotlib drops one that is the last digit of a number outside)
        return (DAY0 + round_times(low, high, step) / 86400).clip(*ends)

    def _room_of(self, text):
        """And that a ``text`` needs: more than those where it is "02-25 13:05", "13:05:00.25"."""
        if len(text) > len("13:05:00"):
            return max(76, 5.6 * len(text) + 14)
        return self.ROOM if len(text) > len("13:05") else self.ROOM_OF_MINUTES


class _TimeNames(Formatter):
    """What stands at round times, wherever they are."""

    def format_ticks(self, values):
        times = [(x - DAY0) * 86400 for x in values]
        apart = float(np.diff(times).min()) if len(times) > 1 else 1.0
        return time_texts(times, float(f"{apart:.3g}"))  # (days are good to a millionth of a second)

    def __call__(self, x, pos=None):
        return self.format_ticks([x])[0]


def name_times(ax, samples=()):
    """The times along ``ax``, in UTC with their date below: that of the ``samples``
    (MJD seconds) in view, where there are any (one at midnight begins on the day before)."""
    ax.xaxis.set_major_locator(_Times())
    ax.xaxis.set_major_formatter(_TimeNames())
    low, high = sorted((x - DAY0) * 86400 for x in ax.get_xlim())
    samples = np.asarray(samples, np.float64)
    seen = samples[(samples >= low) & (samples <= high)]
    ax.set_xlabel(time_axis_name(seen.min(), seen.max()) if len(seen) else time_axis_name(low, high))


class _Round(AutoLocator):
    """Values round in the unit an axis reads in, ``factor`` times its own."""

    def __init__(self, factor):
        super().__init__()
        self._times = factor

    def tick_values(self, vmin, vmax):
        return super().tick_values(vmin * self._times, vmax * self._times) / self._times


def _round_values(norm, apart=0.1):
    """Values to name on the colorbar of ``norm``, whose colours are not in
    proportion to them: round ones from the top down, each at least ``apart``
    of the bar from the last (or evenly along it, when few are round)."""
    low, high = norm.vmin, norm.vmax
    top = np.log10(max(abs(low), abs(high), high - low))
    sizes = [m * 10.0**k for k in range(int(top) - 6, int(top) + 2) for m in (1, 2, 5)]
    chosen, last = [], 2.0
    for value in sorted({0.0, *sizes, *(-v for v in sizes)}, reverse=True):
        if low <= value <= high and last - norm(value) >= apart:
            chosen.append(value)
            last = norm(value)
    return chosen if len(chosen) > 2 else list(norm.inverse(np.linspace(0, 1, 6)))


class _RoundValues(Locator):
    """These along the colorbar of a ``norm``, whatever its limits are now."""

    def __init__(self, norm):
        self.norm = norm

    def __call__(self):
        return _round_values(self.norm)


class Values(Formatter):
    """The values along an axis or a colorbar, as the viewer writes them (not over a
    "1e10")."""

    def format_ticks(self, values):
        return value_texts(values)

    def __call__(self, value, pos=None):
        return value_texts([value])[0]


def _just_above(low):
    """By enough to tell apart, however large it is."""
    return low + max(1e-9, abs(low) * 1e-9)


def norm_of(mode, gamma, low, high):
    """The values' colours between two limits, scaled as the viewer's ``mode``
    (Linear, Log, Sqrt or Gamma, then by ``gamma``) says."""
    if not high > low:
        high = _just_above(low)
    if mode == "Log":
        span, steep = high - low, log_steepness(low, high)
        top = np.log1p(steep)
        return FuncNorm(
            (lambda v: np.log1p(steep * np.clip((np.asarray(v, np.float64) - low) / span, 0, 1)) / top,
             lambda y: low + np.expm1(np.asarray(y, np.float64) * top) / steep * span),
            vmin=low, vmax=high,
        )
    gamma = {"Sqrt": 0.5, "Gamma": gamma}.get(mode)
    return Normalize(low, high) if gamma is None else PowerNorm(gamma, low, high)


@dataclass
class SpectrumPicture:
    """What drawing the spectrum takes from the viewer as it is: where its
    samples are, how its axes read and its colours."""

    layouts: tuple  # (_AxisLayout of time, of frequency)
    timed: bool  # whether the file gives the times (else sample numbers)
    freq_unit: str  # "MHz", "kHz" or, without frequencies, "Channel"
    log_freq: bool
    view: tuple  # ((time from, to), (frequency from, to)), in the layouts' units
    cmap: str
    mode: str  # the scaling: Linear, Log, Sqrt or Gamma
    gamma: float

    def norm(self, low, high):
        """The values' colours between two limits, scaled as the view is."""
        return norm_of(self.mode, self.gamma, low, high)

    def _x(self, x):
        return DAY0 + x / 86400.0 if self.timed else x

    def parts(self, data):
        """``data`` ((time, freq), NaN where there is none) where the view puts
        it, each part of an uneven axis where its samples are: a list of
        (values, their left, right, lower and upper end)."""
        values = ma.filled(ma.asarray(data).astype(np.float64), np.nan)
        found = []
        for tsel, x0, x1, tflip in self.layouts[0].parts():
            for fsel, y0, y1, fflip in self.layouts[1].parts():
                block = _taken(_taken(values, tsel, 0), fsel, 1)
                if tflip:
                    block = block[::-1, :]
                if fflip:
                    block = block[:, ::-1]
                found.append((block, (x0, x1, y0, y1)))
        return found

    def draw(self, ax, parts, norm, cmap=None, whole=False):
        """``parts`` of the spectrum on ``ax``, which shows what is in view, or the
        ``whole``. Returns an image of them (for the colorbar)."""
        image = None
        for values, (x0, x1, y0, y1) in parts:
            image = _Samples(
                ax, cmap=cmap or self.cmap, norm=norm, interpolation="nearest", origin="lower",
                extent=(self._x(x0), self._x(x1), y0, y1),
            )
            image.set_data(ma.masked_invalid(values.T))
            image.set_clip_path(ax.patch)
            ax.add_image(image)
        x, y = [layout.extent() for layout in self.layouts] if whole else self.view
        ax.set_xlim(self._x(x[0]), self._x(x[1]))
        ax.set_ylim(*y)
        return image

    def along(self, x):
        """The place along the times, in the view's units, that is ``x`` where it is drawn."""
        return (x - DAY0) * 86400 if self.timed else x

    def seen_on(self, ax):
        """The same with that in view which ``ax`` shows, on which it was drawn."""
        return replace(self, view=(tuple(map(self.along, ax.get_xlim())), ax.get_ylim()))

    def label(self, axes):
        """``axes`` (side by side, of one drawing each) named as the view."""
        for ax in axes:
            if self.timed:
                name_times(ax, self.layouts[0].centers)
            else:
                ax.set_xlabel("Sample")
        if self.freq_unit == "Channel":
            axes[0].set_ylabel("Channel")
        else:
            name_frequencies(axes[0].yaxis, 1000.0 if self.freq_unit == "kHz" else 1.0, self.log_freq)
            channels = self.layouts[1].centers
            if len(channels) == 1:  # (how wide it is no file says)
                axes[0].yaxis.set_major_locator(FixedLocator(channels))

    def colorbar(self, fig, image, ax, label=""):
        """A colorbar of ``image`` beside ``ax``."""
        bar = fig.colorbar(image, ax=ax, pad=0.02)
        # (its axis would forget them as the colours get other limits)
        if image.norm.vmax <= _just_above(image.norm.vmin):  # (all values are the same: that one)
            bar.locator = FixedLocator([image.norm.vmin])
        elif self.mode != "Linear":
            bar.locator = _RoundValues(image.norm)
        bar.formatter, bar.minorformatter = Values(), NullFormatter()
        if label:
            bar.set_label(label)
        return bar


def _in_lines(name, room):
    """The ``name`` of an axis in as many lines as it takes for none to be longer
    than ``room`` (points): "Intensity above the background (Jy)" is longer than a
    figure for one column of a paper is tall."""
    lines = [""]
    for word in name.get_text().split(" "):
        line = f"{lines[-1]} {word}".strip()
        if lines[-1] and TextPath((0, 0), line, prop=name.get_fontproperties()).get_extents().width > room:
            lines.append(word)
        else:
            lines[-1] = line
    name.set_text("\n".join(lines))


def plain(axes, dark=False):
    """``axes``' titles, text, ticks and frames in black on white, or light in the
    ``dark`` look; so is the figure they are of."""
    colours = figure_palette(dark)
    ink, ground = (colours["plot_text"], colours["plot_bg"]) if dark else (INK, "white")
    for ax in axes:
        ax.figure.set_facecolor(ground)
        ax.set_facecolor(ground)
        ax.title.set(color=ink, fontsize=TEXT)
        ax.tick_params(which="both", colors=ink, labelcolor=ink, labelsize=TEXT - 1, width=0.8, length=3.5)
        for axis in (ax.xaxis, ax.yaxis):
            axis.label.set(color=ink, fontsize=TEXT)
            axis.get_offset_text().set(color=ink, fontsize=TEXT - 1)
        # (it stands at the middle of the axes, which have the names of the other axis below them)
        _in_lines(ax.yaxis.label, 72 * ax.figure.get_figheight() - 4 * TEXT)
        for spine in ax.spines.values():
            spine.set(edgecolor=ink, linewidth=0.8)


def draw_spectrum(figure, picture, parts, limits, name, drift=None, tint=(), colorbar=True, dark=False):
    """The spectrum in view on the empty ``figure``: its ``parts`` between the
    ``limits`` of the colours, and what they are, the ``name`` of the colorbar.
    ``drift``: the line measured, ((x, y), (x, y)) in the view's units; ``tint``:
    the flagged share of each sample, in parts as well, if it is to be seen."""
    ax, bars = figure.add_subplot(), []
    image = picture.draw(ax, parts, picture.norm(*limits))
    if tint:
        clear, full = (0, 0.9, 1, 0), (0, 0.9, 1, 0.65)  # (the view's cyan)
        picture.draw(ax, tint, Normalize(0, 1), LinearSegmentedColormap.from_list("tint", [clear, full]))
    picture.label([ax])
    if image is not None and colorbar:
        bars = [picture.colorbar(figure, image, ax, name).ax]
    if drift is not None:
        (x1, y1), (x2, y2) = drift
        ax.plot([picture._x(x1), picture._x(x2)], [y1, y2], color="#00c8d7", linewidth=1.5, marker="o", markersize=4)
    plain([ax, *bars], dark)


def draw_pair(figure, picture, pair, titles=True, colorbar=True, dark=False, change=lambda figure: None):
    """Two drawings of one spectrum side by side on the empty ``figure``. ``pair``:
    for each its title, its parts, the limits of its colours and what they are.
    ``change(figure)``: what somebody has changed of them."""
    axes, bars = figure.subplots(1, 2, sharex=True, sharey=True), []
    for ax, (title, parts, limits, name) in zip(axes, pair):
        image = picture.draw(ax, parts, picture.norm(*limits))
        if image is not None and colorbar:
            bars.append(picture.colorbar(figure, image, ax, name).ax)
        ax.set_title(title, wrap=True)
    picture.label(axes)
    change(figure)
    if not titles:
        for ax in axes:
            ax.set_title("")
    plain([*axes, *bars], dark)
