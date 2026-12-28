"""
The spectrum as a Matplotlib figure, drawn as the viewer shows it: each
channel and sample where it is, UTC along time, the same colours. For the
comparison with the original and the figures exported to files (a plain
light style whatever the application's theme). No Qt, so a figure is drawn
and written off the GUI thread.
"""

from dataclasses import dataclass

import matplotlib.dates as mdates
import numpy as np
import numpy.ma as ma
from matplotlib.colors import FuncNorm, LinearSegmentedColormap, Normalize, PowerNorm
from matplotlib.ticker import AutoLocator, FixedLocator, Formatter, FuncFormatter, Locator, NullFormatter

from .spectra_common import AUTO, PERCENTILES, log_steepness, rebin, utc, value_texts
from .spectra_range import range_of
from .spectrum_canvas import log_ticks

DAY0 = mdates.date2num(utc(0))  # (MJD seconds -> Matplotlib's days)
INK = "black"  # of an exported figure's text and lines
TEXT = 10  # and its text's size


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


def _in_view(block, axis, low, high, view, pixels):
    """(the part of ``block``, whose cells span ``low`` to ``high`` along
    ``axis``, that is in ``view``, averaged to at most ``pixels`` cells or
    so, its own low and high); None when it is out of view."""
    n = block.shape[axis]
    cell = (high - low) / n
    first = max(0, int(np.floor((view[0] - low) / cell)))
    last = min(n, int(np.ceil((view[1] - low) / cell)))
    if last <= first:
        return None
    part = block[first:last] if axis == 0 else block[:, first:last]
    return rebin(part, (last - first) // pixels, axis), low + first * cell, low + last * cell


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


def name_times(ax):
    """The times along ``ax``, in UTC with their date below."""
    low, high = ax.get_xlim()
    first, last = (utc((x - DAY0) * 86400, 3) for x in (low, high))
    seconds = (high - low) * 86400
    digits = int(np.clip(np.ceil(1 - np.log10(seconds)), 1, 6)) if seconds < 5 else 0
    text = "%H:%M:%S.%f" if digits else "%H:%M:%S" if seconds < 900 else "%H:%M"
    date = f"{first:%Y-%m-%d}"
    if last.date() != first.date():
        text = "%m-%d " + text
        date += f" – {last:%Y-%m-%d}"
    cut = digits - 6 if 0 < digits < 6 else None  # (of the six of %f)
    ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=6))
    ax.xaxis.set_major_formatter(
        FuncFormatter(lambda x, _: utc((x - DAY0) * 86400, digits).strftime(text)[:cut])
    )
    ax.set_xlabel(f"UTC · {date}")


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


class _Values(Formatter):
    """A colorbar's values, as the viewer's colorbar writes them (not over a
    "1e10")."""

    def format_ticks(self, values):
        return value_texts(values)

    def __call__(self, value, pos=None):
        return value_texts([value])[0]


def norm_of(mode, gamma, low, high):
    """The values' colours between two limits, scaled as the viewer's ``mode``
    (Linear, Log, Sqrt or Gamma, then by ``gamma``) says."""
    if not high > low:  # (by enough to tell apart, however large)
        high = low + max(1e-9, abs(low) * 1e-9)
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

    def draw(self, ax, data, norm, pixels=None, cmap=None):
        """``data`` ((time, freq), NaN where there is none) on ``ax`` where
        the view puts it, each part of an uneven axis where its samples
        are. ``pixels`` (width, height): only what is in view, averaged to
        about that many. Returns an image of it (for the colorbar)."""
        values = ma.filled(ma.asarray(data).astype(np.float64), np.nan)
        whole = tuple(layout.extent() for layout in self.layouts)
        image = None
        for tsel, x0, x1, tflip in self.layouts[0].parts():
            for fsel, y0, y1, fflip in self.layouts[1].parts():
                block = _taken(_taken(values, tsel, 0), fsel, 1)
                if tflip:
                    block = block[::-1, :]
                if fflip:
                    block = block[:, ::-1]
                box = (x0, x1, y0, y1)
                if pixels is not None:
                    along = _in_view(block, 0, x0, x1, self.view[0], pixels[0])
                    across = along and _in_view(along[0], 1, y0, y1, self.view[1], pixels[1])
                    if not across:
                        continue
                    block, box = across[0], (*along[1:], *across[1:])
                image = ax.imshow(
                    ma.masked_invalid(block.T), origin="lower", aspect="auto", norm=norm, cmap=cmap or self.cmap,
                    extent=(self._x(box[0]), self._x(box[1]), box[2], box[3]), interpolation="nearest",
                )
        x, y = whole if pixels is None else self.view
        ax.set_xlim(self._x(x[0]), self._x(x[1]))
        ax.set_ylim(*y)
        return image

    def label(self, axes):
        """``axes`` (side by side, of one drawing each) named as the view."""
        for ax in axes:
            if self.timed:
                name_times(ax)
            else:
                ax.set_xlabel("Sample")
        if self.freq_unit == "Channel":
            axes[0].set_ylabel("Channel")
        else:
            name_frequencies(axes[0].yaxis, 1000.0 if self.freq_unit == "kHz" else 1.0, self.log_freq)

    def colorbar(self, fig, image, ax, label=""):
        """A colorbar of ``image`` beside ``ax``."""
        bar = fig.colorbar(image, ax=ax, pad=0.02)
        if self.mode != "Linear":
            bar.ax.yaxis.set_major_locator(FixedLocator(_round_values(image.norm)))
        bar.ax.yaxis.set_major_formatter(_Values())
        bar.ax.yaxis.set_minor_formatter(NullFormatter())
        if label:
            bar.set_label(label)
        return bar


def light_figure(width, height, dpi):
    """An empty figure on white. The style is set on the figure (here and in
    ``plain``): rcParams are the whole process's, and its windows draw with
    them."""
    from matplotlib.figure import Figure

    return Figure(figsize=(width, height), dpi=dpi, facecolor="white", edgecolor="white", layout="constrained")


def plain(axes):
    """``axes``' text, ticks and frames in black."""
    for ax in axes:
        ax.set_facecolor("white")
        ax.tick_params(which="both", colors=INK, labelcolor=INK, labelsize=TEXT - 1, width=0.8, length=3.5)
        for axis in (ax.xaxis, ax.yaxis):
            axis.label.set(color=INK, fontsize=TEXT)
            axis.get_offset_text().set(color=INK, fontsize=TEXT - 1)
        for spine in ax.spines.values():
            spine.set(edgecolor=INK, linewidth=0.8)


def with_source(path, title, source):
    """What a figure file's own properties say: its title and the file it
    was made from (one of another kind than these has none)."""
    if not path.lower().endswith((".png", ".pdf", ".svg", ".eps")):
        return None
    return {"Title": f"{title} · {source}" if source else title}


def write_figure(path, picture, data, limits, bar_label, drift=None, tint=None, source=""):
    """The spectrum in view (``data``, all that is shown, drawn between
    ``limits``) as the figure file ``path``. ``drift``: the line measured,
    ((x, y), (x, y)) in the view's units; ``tint``: the flagged share of
    each sample, if the view shows it; ``source``: the file's name."""
    dpi = 200
    fig = light_figure(9, 5, dpi)
    ax = fig.add_subplot(111)
    pixels = (9 * dpi, 5 * dpi)
    image = picture.draw(ax, data, picture.norm(*limits), pixels)
    if tint is not None:
        clear, full = (0, 0.9, 1, 0), (0, 0.9, 1, 0.65)  # (the view's cyan)
        picture.draw(ax, tint, Normalize(0, 1), pixels, LinearSegmentedColormap.from_list("tint", [clear, full]))
    picture.label([ax])
    bars = []
    if image is not None:
        bars = [picture.colorbar(fig, image, ax, bar_label).ax]
    if drift is not None:
        (x1, y1), (x2, y2) = drift
        ax.plot([picture._x(x1), picture._x(x2)], [y1, y2], color="#00c8d7", linewidth=1.5, marker="o", markersize=4)
    plain([ax, *bars])
    fig.savefig(path, metadata=with_source(path, "Dynamic spectrum", source))


def write_pair(path, picture, parts, view, source=""):
    """Two drawings of one spectrum side by side, for a paper. ``parts``: for each
    its title, its data, the limits of its colours and what they are; ``view``: the
    limits of both axes, as Matplotlib has them."""
    fig = light_figure(12, 5, 200)
    axes, bars = fig.subplots(1, 2, sharex=True, sharey=True), []
    for ax, (title, data, limits, name) in zip(axes, parts):
        image = picture.draw(ax, ma.masked_invalid(data), picture.norm(*limits))
        bars.append(picture.colorbar(fig, image, ax, name).ax)
        ax.set_title(title, color=INK, fontsize=TEXT)
    axes[0].set_xlim(*view[0])
    axes[0].set_ylim(*view[1])
    picture.label(axes)
    plain([*axes, *bars])
    fig.savefig(path, metadata=with_source(path, "Dynamic spectrum", source))
