"""
What a page of the Time series window shows, written down: as a CSV file whose
head says what was measured and how, as text for a spreadsheet, and as a
figure for a paper.
"""

import csv
import math
from typing import NamedTuple, Optional

import matplotlib.patheffects as effects
import numpy as np
from matplotlib.collections import LineCollection
from matplotlib.colors import LogNorm, Normalize
from matplotlib.text import Text
from matplotlib.ticker import FixedLocator, Formatter, FuncFormatter, NullFormatter

from ..dialogs.form import readable_number
from ..pipeline.spectra_figures import DAY0, TEXT, light_figure, name_frequencies, name_times, plain, with_source
from ..pipeline.spectra_profile import line_in_view
from ..pipeline.spectrum_canvas import log_ticks
from ..processing.plot_style import FONT_FAMILY, font_params
from .plot import even_texts

DPI = 300
SIZE = 7.2, 4.4  # inches: the width of a page's text
COLUMNS = 2400  # points in a curve that can be told apart in it, more or less
FEW = 80  # images whose points are drawn, too
ROWS = 1200  # places along the line of a map that can be told apart in it, more or less
AT_ONCE = 500  # rows of a table that are made texts of at a time
# Seconds from one time that is written at an axis to the next
STEPS = (1, 2, 5, 10, 15, 20, 30, 60, 120, 300, 600, 900, 1200, 1800, 3600, 7200, 10800, 21600, 43200, 86400)
TIMES = 7  # of them at most
ABOVE = 5, 84  # curves that are named above it, at most, and letters in all the names of a row
BESIDE = 24  # more of them are named beside it, if no name has more letters than that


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


def write_figure(path, drawing, title):
    """``drawing``, a Drawing or a MapDrawing, as a figure called ``title``."""
    font_params()  # (Matplotlib knows the application's font from here on)
    figure = light_figure(*SIZE, dpi=DPI)
    (_draw_map if isinstance(drawing, MapDrawing) else _draw_curves)(figure.add_subplot(), drawing)
    for text in figure.findobj(Text):
        text.set(family=FONT_FAMILY, color="white" if text.get_path_effects() else "black")
    figure.savefig(path, metadata=with_source(path, title, ""))


def _place(d, x):
    """Where on Matplotlib's axis the places ``x`` of the drawing ``d`` are."""
    return DAY0 + np.asarray(x) / 86400 if d.timed else np.asarray(x)


def _name_axis(ax, d):
    if d.timed:
        name_times(ax)
        low, high = (86400 * (x - DAY0) for x in ax.get_xlim())
        step = next((step for step in STEPS if high - low <= TIMES * step), None)
        if step is not None and high - low >= 2:  # (else it is for Matplotlib to find some)
            ax.xaxis.set_major_locator(FixedLocator(_place(d, np.arange(np.ceil(low / step), high / step + 1e-6) * step)))
    ax.set_xlabel(d.axis)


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


def _draw_curves(ax, d):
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
    ax.grid(True, color="#d9d9de", linewidth=0.6)
    ax.set_axisbelow(True)
    plain([ax])
    named = [curve for curve in d.curves if curve.name]
    if len(named) > 1 or named and (d.of or named[0].name != "Whole image"):
        longest = max(len(curve.name) for curve in named)
        beside = len(named) > ABOVE[0] and longest <= BESIDE
        across = min(len(named), max(1, ABOVE[1] // (6 + longest)))  # (6: the line, and room)
        rows = math.ceil(len(named) / across)
        if not beside and rows > 2:  # (they do not take their room from the plot)
            ax.figure.set_figheight(SIZE[1] + (rows - 2) * 1.7 * (TEXT - 1) / 72)
        ax.legend(
            [handles[id(curve)] for curve in named], [curve.name for curve in named], title=d.of or None,
            title_fontproperties={"size": TEXT - 1}, frameon=False, fontsize=TEXT - 1, labelcolor="black", alignment="left",
            loc="upper left" if beside else "lower left", bbox_to_anchor=(1.01, 1) if beside else (0, 1.0),
            ncols=1 + len(named) // 25 if beside else across, borderaxespad=0.3,
        )
