"""
What a page of the Time series window shows, written down: as a CSV file whose
head says what was measured and how, as text for a spreadsheet, and as a
figure for a paper.
"""

import csv
from typing import NamedTuple

import matplotlib.dates as mdates
import numpy as np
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
ABOVE = 5, 84  # curves that are named above it, side by side, at most, and letters in all their names; others beside it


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
        return zip(*(_texts(column.values) for column in self.columns))


def _texts(values):
    if not isinstance(values, np.ndarray):
        return values
    return ["" if value != value else f"{value:.9g}" for value in values.tolist()]


def write_csv(path, sheet):
    with open(path, "w", newline="", encoding="utf-8") as out:
        out.writelines(f"# {line}\n" for line in sheet.head)
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow([column.name for column in sheet.columns])
        writer.writerows(sheet.rows)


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
    of: str = ""  # what all the curves are of, if they are named otherwise


class _Evenly(Formatter):
    """The values as they are written on screen."""

    def format_ticks(self, values):
        return even_texts(values, float(np.diff(values).min()) if len(values) > 1 else 0.0)

    def __call__(self, value, _at=None):
        return readable_number(value, 6)


def write_figure(path, drawing, title):
    font_params()  # (Matplotlib knows the application's font from here on)
    d = drawing

    def place(x):
        return DAY0 + np.asarray(x) / 86400 if d.timed else np.asarray(x)

    figure = light_figure(*SIZE, dpi=DPI)
    ax = figure.add_subplot()
    low, high = d.view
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
    if d.logarithmic:
        ax.set_yscale("log", nonpositive="mask")
        ax.yaxis.set_major_locator(FixedLocator(log_ticks(*np.log10(ax.get_ylim()), size=400, apart=30)))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _at: readable_number(value, 6)))
        ax.yaxis.set_minor_formatter(NullFormatter())
    else:
        ax.yaxis.set_major_formatter(_Evenly())
    room = 0.01 * (high - low) or 0.5
    ax.set_xlim(*place([low - room, high + room]))
    if d.timed:
        name_times(ax)
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=8))
    elif d.frequencies:
        name_frequencies(ax.xaxis, logarithmic=True)
    ax.set_xlabel(d.axis)
    ax.set_ylabel(d.values)
    ax.grid(True, color="#d9d9de", linewidth=0.6)
    ax.set_axisbelow(True)
    plain([ax])
    named = [curve for curve in d.curves if curve.name]
    if len(named) > 1 or named and named[0].name != "Whole image":
        handles = {line.get_label(): line for line in ax.lines}
        handles = [handles[curve.name] for curve in named]
        beside = len(named) > ABOVE[0]
        across = max(1, ABOVE[1] // (6 + max(len(curve.name) for curve in named)))  # (6: the line, and room)
        ax.legend(
            handles=handles, title=d.of or None, title_fontproperties={"size": TEXT - 1}, frameon=False,
            fontsize=TEXT - 1, labelcolor="black", alignment="left",
            loc="upper left" if beside else "lower left", bbox_to_anchor=(1.01, 1) if beside else (0, 1.0),
            ncols=1 + len(named) // 25 if beside else min(across, len(named)), borderaxespad=0.3,
        )
    for text in figure.findobj(Text):
        text.set(family=FONT_FAMILY, color="black")
    figure.savefig(path, metadata=with_source(path, title, ""))
