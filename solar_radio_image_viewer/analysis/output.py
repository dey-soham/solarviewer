"""
What a page of the window Light curves and spectra shows, written down: as a CSV
file whose head says what was measured and how, as text for a spreadsheet, and
drawn as a figure (analysis/save_figure.py asks how it is to look).
"""

import csv
import math
from functools import partial
from typing import NamedTuple, Optional

import matplotlib.patheffects as effects
import numpy as np
from matplotlib.collections import LineCollection
from matplotlib.colors import LogNorm, Normalize
from matplotlib.dates import AutoDateLocator
from matplotlib.text import Text
from matplotlib.ticker import FixedLocator, Formatter, FuncFormatter, NullFormatter

from ..dialogs.form import readable_number
from ..pipeline.spectra_common import clock, utc
from ..pipeline.spectra_figures import DAY0, INK, TEXT, name_frequencies, plain
from ..pipeline.spectra_profile import line_in_view
from ..pipeline.spectrum_canvas import log_ticks
from ..processing.figure_colours import colour_figure, figure_palette
from ..processing.plot_style import FONT_FAMILY, font_params
from .plot import even_texts

SIZE = 7.2, 4.4  # inches, of a figure with text of its own size: the width of a page's text
ROUND = 1.2  # inches of its width that are not the plot's: the values, their name, and room
GRID = "#d9d9de"  # on white
COLUMNS = 2400  # points in a curve that can be told apart in it, more or less
FEW = 80  # images whose points are drawn, too
ROWS = 1200  # places along the line of a map that can be told apart in it, more or less
AT_ONCE = 500  # rows of a table that are made texts of at a time
# Seconds from one time that is written at an axis to the next
STEPS = (1, 2, 5, 10, 15, 20, 30, 60, 120, 300, 600, 900, 1200, 1800, 3600, 7200, 10800, 21600, 43200, 86400)
# In a figure of that SIZE; there is room for less in a narrower one
TIMES = 7  # of them at most
ABOVE = 5, 84  # curves that are named above it, at most, and letters in all the names of a row
BESIDE = 24  # more of them are named beside it, if no name has more letters than that,
WIDE = 6  # inches, and the figure is so wide at least


class Column(NamedTuple):
    """Numbers, NaN where there is none, or texts."""

    name: str  # in a file: "region_1"
    title: str  # for a spreadsheet: "Region 1 (Jy)"
    values: object


class Sheet(NamedTuple):
    """The numbers of a page."""

    head: tuple  # what the file says of them, a line each
    columns: tuple

    @property
    def rows(self):
        for start in range(0, len(self.columns[0].values), AT_ONCE):
            yield from zip(*(_texts(column.values[start : start + AT_ONCE]) for column in self.columns))


def _texts(values):
    if not isinstance(values, np.ndarray):
        return values
    digits = 7 if values.dtype == np.float32 else 9
    return ["" if value != value else f"{value:.{digits}g}" for value in values.tolist()]


def write_csv(path, sheet):
    with open(path, "w", newline="", encoding="utf-8") as out:
        out.writelines(f"# {line}\n" for line in sheet.head)
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow([column.name for column in sheet.columns])
        writer.writerows(sheet.rows)


def write_spectrum(path, seconds, mhz, values, unit, head):
    """A dynamic spectrum as the FITS file that the dynamic spectrum viewer
    opens: ``values`` [time, frequency] at the MJD ``seconds`` and the ``mhz``.
    What they are, the lines of ``head``, is in its history."""
    from astropy.io import fits
    from astropy.time import Time

    times = Time(seconds / 86400, format="mjd", scale="utc", precision=3)
    image = fits.PrimaryHDU(np.asarray(values, np.float32))
    header = image.header
    if unit:
        header["BUNIT"] = _ascii(unit)
    header["DATE-OBS"] = times[0].isot, "time of the first image (UTC)"
    header["DATE-END"] = times[-1].isot, "time of the last image (UTC)"
    header["COMMENT"] = "Axis0 = time (see TIME_AXIS), Axis1 = frequency (see FREQ_AXIS)"
    for line in head:
        header.add_history(_ascii(line))
    image.name = "DYNAMIC_SPECTRUM"
    axes = [
        fits.BinTableHDU.from_columns([
            fits.Column("TIME_MJD", "D", "d", array=times.mjd), fits.Column("UTC", "23A", array=times.iso),
        ], name="TIME_AXIS"),
        fits.BinTableHDU.from_columns([fits.Column("FREQ_MHz", "D", "MHz", array=np.asarray(mhz, float))], name="FREQ_AXIS"),
    ]
    fits.HDUList([image, *axes]).writeto(path, overwrite=True)


def _ascii(text):
    """(All that a FITS header takes.)"""
    text = text.replace("–", "-").replace("·", "|").replace("÷", "/").replace("×", "x")
    return text.encode("ascii", "replace").decode("ascii")


def as_text(sheet):
    """For the clipboard: a spreadsheet takes it as cells."""
    lines = ["\t".join(column.title for column in sheet.columns)]
    lines += ["\t".join(row) for row in sheet.rows]
    return "\n".join(lines) + "\n"


class Drawing(NamedTuple):
    """The curves of a page, for a figure on white."""

    curves: tuple  # of plot.Curve
    view: tuple  # (from, to) on the axis
    axis: str  # its name
    values: str  # the name of the values, with their unit
    power: int  # of ten, that the unit has: the values are divided by it
    logarithmic: bool
    timed: bool = False  # the axis has MJD seconds
    frequencies: bool = False  # it has the log10 of MHz
    of: str = ""  # what all the curves are of, if they are named otherwise: a region, a time


class MapDrawing(NamedTuple):
    """A time-distance map or a dynamic spectrum, for a figure on white."""

    map: object  # a TimeMap or a SpectrumMap of time_map
    view: tuple  # (from, to) in time
    axis: str  # the name of the times
    up: str  # that of the distances, or of the frequencies, with their unit
    values: str  # and of the values
    levels: tuple  # (low, high), what the ends of the colormap stand for
    colormap: str
    streaks: tuple = ()  # of map_plot.Streak
    timed: bool = False
    by_logarithm: bool = False  # the colours go by that of the values
    frequencies: Optional[bool] = None  # these are up, in MHz (False) or by their log10 (True)


class _Evenly(Formatter):
    """The values as they are written on screen."""

    def format_ticks(self, values):
        return even_texts(values, float(np.diff(values).min()) if len(values) > 1 else 0.0)

    def __call__(self, value, _at=None):
        return readable_number(value, 6)


def draw_figure(figure, drawing, dark=False, grid=True, names=True):
    """``drawing``, a Drawing or a MapDrawing, on the empty ``figure``: black on
    white, or in the ``dark`` look, with its ``grid`` and the ``names`` of its
    curves or not. It is as much taller as many names over the plot need."""
    font_params()  # (Matplotlib knows the application's font from here on)
    ax, ink = figure.add_subplot(), figure_palette(dark)["plot_text"] if dark else INK
    if isinstance(drawing, MapDrawing):
        _draw_map(ax, drawing)
    else:
        _draw_curves(ax, drawing, names)
        ax.grid(grid, color=figure_palette(dark)["plot_grid"] if dark else GRID, linewidth=0.6)
    if dark:
        colour_figure(figure, dark)
    for text in figure.findobj(Text):
        text.set(family=FONT_FAMILY, color="white" if text.get_path_effects() else ink)


def _room(ax):
    """What part of the room along the plot of a figure of the usual SIZE there
    is along that of ``ax``, at most 1."""
    return min(1, max(0.1, (ax.figure.get_figwidth() - ROUND) / (SIZE[0] - ROUND)))


def _place(d, x):
    """Where on Matplotlib's axis the places ``x`` of the drawing ``d`` are."""
    return DAY0 + np.asarray(x) / 86400 if d.timed else np.asarray(x)


def _name_axis(ax, d):
    if d.timed:
        low, high = _seconds(ax.get_xlim())
        most = max(2, round(TIMES * _room(ax)))
        step = next((step for step in STEPS if high - low <= most * step), None)
        if step is not None and high - low >= 2:
            ax.xaxis.set_major_locator(FixedLocator(_place(d, np.arange(np.ceil(low / step), high / step + 1e-6) * step)))
        else:
            ax.xaxis.set_major_locator(AutoDateLocator(minticks=min(3, most - 1), maxticks=most - 1))
        ax.xaxis.set_major_formatter(FuncFormatter(partial(_time_text, ax.get_xlim())))
    ax.set_xlabel(d.axis)


def _seconds(places):
    """The ``places`` on Matplotlib's axis of times, in MJD seconds."""
    return [86400 * (x - DAY0) for x in places]


def _time_text(ends, x, _at=None):
    """What stands at ``x`` of an axis of times between these ``ends``: as it did
    in the figures that are published, not as short as on screen."""
    long, days = 86400 * (ends[1] - ends[0]), {utc(end, 3).date() for end in _seconds(ends)}
    digits = 0 if long >= 5 else min(6, max(1, math.ceil(1 - math.log10(long))))
    text = clock(*_seconds([x]), digits, dated=len(days) > 1)
    return text if long < 900 else text[:-3]


def _draw_map(ax, d):
    (left, right), (low, high) = _place(d, d.view), d.map.reach
    cells = d.map.picture(d.view, (low, high), (COLUMNS, ROWS))
    if d.by_logarithm:
        cells = np.maximum(cells, d.levels[0])  # (as on screen: what has no logarithm is below the lowest)
    image = ax.imshow(
        cells.T, origin="lower", aspect="auto", interpolation="nearest", extent=(left, right, low, high),
        cmap=d.colormap, norm=(LogNorm if d.by_logarithm else Normalize)(*d.levels),
    )
    ends = ax.figure.colorbar(image, ax=ax, pad=0.02, extend="neither")
    ends.set_label(d.values)
    if d.by_logarithm:
        _by_logarithm(ends.ax.yaxis, d.levels)
    else:
        ends.ax.yaxis.set_major_formatter(_Evenly())
    if d.frequencies is None:
        ax.yaxis.set_major_formatter(_Evenly())
    else:
        name_frequencies(ax.yaxis, logarithmic=d.frequencies)
    _name_axis(ax, d)
    ax.set_ylabel(d.up)
    plain([ax, ends.ax])
    for streak in d.streaks:
        (x1, y1), (x2, y2) = streak.ends
        ax.plot(
            _place(d, [x1, x2]), [y1, y2], color="white", linewidth=1.3, solid_capstyle="round", scalex=False, scaley=False,
            path_effects=[effects.Stroke(linewidth=2.8, foreground="black", alpha=0.6), effects.Normal()],
        )
    _name_streaks(ax, d)


def named_in(d):
    """The curves of the Drawing ``d`` whose names a figure has to say."""
    named = [curve for curve in d.curves if curve.name]
    return named if len(named) > 1 or named and (d.of or named[0].name != "Whole image") else []


def _by_logarithm(axis, reach):
    """The values of a logarithmic ``axis`` from ``reach[0]`` to ``reach[1]``
    are written at round ones."""
    axis.set_major_locator(FixedLocator(log_ticks(*np.log10(reach), size=400, apart=30)))
    axis.set_major_formatter(FuncFormatter(lambda value, _at: readable_number(value, 6)))
    axis.set_minor_formatter(NullFormatter())


def _name_streaks(ax, d):
    """The speed of each line on a map beside its middle, on the side that it
    leans away from; nearer to an end where another's is."""
    ax.figure.canvas.draw()  # (the room there is for the axes, and with it where they are)
    taken = []
    for streak in d.streaks:
        (x1, y1), (x2, y2) = streak.ends
        name = ax.annotate(
            streak.text, (0, 0), (0, 0), textcoords="offset points", fontsize=TEXT - 1, family=FONT_FAMILY,
            path_effects=[effects.withStroke(linewidth=2.2, foreground="black")],
        )
        name.set_in_layout(False)
        for part, side in ((part, side) for side in ("left", "right") for part in (0.5, 0.75, 0.25, 0.95, 0.05)):
            under = (y2 > y1) == (side == "left")
            name.set(ha=side, va="top" if under else "bottom")
            name.xyann = 5 if side == "left" else -5, -3 if under else 3
            name.xy = _place(d, x1 + part * (x2 - x1)), y1 + part * (y2 - y1)
            box, inside = name.get_window_extent(), ax.bbox
            if inside.x0 < box.x0 and box.x1 < inside.x1 and not any(box.overlaps(other) for other in taken):
                break
        taken.append(box)


def _draw_curves(ax, d, names):
    def place(x):
        return _place(d, x)

    (low, high), handles = d.view, {}
    for depth, curve in enumerate(reversed(d.curves)):
        x, y = line_in_view(curve, d.view, COLUMNS) if curve.joined else (curve.positions, curve.values)
        dots = curve.dotted and (not curve.joined or len(curve.between(low, high)) <= FEW)
        (line,) = ax.plot(
            place(x), y / 10.0**d.power, color=curve.colour, linewidth=1.0 if curve.behind else 1.4,
            linestyle="none" if not curve.joined else (0, (4, 2)) if curve.dashed else "-",
            marker="o" if dots else "none", markersize=3.2, markeredgewidth=0,
            zorder=2 if curve.behind else 3 + depth / 1000,
        )
        line.set_label(curve.name)
        handles[id(curve)] = line
        if curve.errors is not None:
            x, y = curve.error_bars(low, high)
            ax.add_collection(LineCollection(
                np.stack([place(x), y / 10.0**d.power], axis=-1).reshape(-1, 2, 2), colors=curve.colour, linewidths=0.7,
                alpha=0.7 if dots else 0.4, zorder=line.get_zorder() - 0.0005,
            ), autolim=False)
    if d.logarithmic:
        ax.set_yscale("log", nonpositive="mask")
        _by_logarithm(ax.yaxis, ax.get_ylim())
    else:
        ax.yaxis.set_major_formatter(_Evenly())
    room = 0.01 * (high - low) or 0.5
    ax.set_xlim(*place([low - room, high + room]))
    if d.frequencies:
        name_frequencies(ax.xaxis, logarithmic=True)
    _name_axis(ax, d)
    ax.set_ylabel(d.values)
    ax.set_axisbelow(True)
    plain([ax])
    named = named_in(d) if names else []
    if named:
        longest = max(len(curve.name) for curve in named)
        beside = len(named) > ABOVE[0] and longest <= BESIDE and ax.figure.get_figwidth() >= WIDE
        across = min(len(named), max(1, int(ABOVE[1] * _room(ax)) // (6 + longest)))  # (6: the line, and room)
        rows = math.ceil(len(named) / across)
        # (many do not take their room from the plot: one that is small has none to give)
        more = rows - 2 if ax.figure.get_figwidth() >= WIDE else rows - 1 + bool(d.of)
        if not beside and more > 0:
            ax.figure.set_figheight(ax.figure.get_figheight() + more * 1.7 * (TEXT - 1) / 72)
        ax.legend(
            [handles[id(curve)] for curve in named], [curve.name for curve in named], title=d.of or None,
            title_fontproperties={"size": TEXT - 1}, frameon=False, fontsize=TEXT - 1, alignment="left",
            loc="upper left" if beside else "lower left", bbox_to_anchor=(1.01, 1) if beside else (0, 1.0),
            ncols=1 + len(named) // 25 if beside else across, borderaxespad=0.3,
        )
