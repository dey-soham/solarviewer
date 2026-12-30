"""
The plots of the window Calibration tables: a ``caltables.CalTable`` drawn
into a Matplotlib figure (nothing of the window here).

What there is to see are the ``Quantity``s of its solutions (their amplitude,
their phase...), each in any ``Way``: over frequency or time, a plot for each
antenna, or of all antennas at once. ``quantities_of`` and ``ways_of`` say which
of them a table has something for. ``draw(figure, table, choice, palette)`` draws
into the empty ``figure`` what the ``Choice`` says, or raises
``caltables.NotShown`` with the reason why there is nothing to draw. Flagged
solutions are blank in all of them.

``words_at(ax, x, y)`` is what there is to say of a place in one of the axes, and
``mark_antenna`` shows where an antenna is.
"""

import math
import warnings
from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np
from matplotlib import colormaps, rcParams
from matplotlib.colors import to_rgb
from matplotlib.dates import date2num
from matplotlib.font_manager import FontProperties
from matplotlib.layout_engine import ConstrainedLayoutEngine
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle
from matplotlib.ticker import FuncFormatter, Locator, MaxNLocator
from matplotlib.transforms import nonsingular

from ..dialogs.form import readable_number
from .caltables import (
    SAME_TIME,
    NotShown,
    amplitude_or_phase,
    amplitude_rms,
    median_difference,
    unwrapped_phase,
    utc,
    xy_phase,
)
from .spectra_common import time_axis_name

COLOURS = ("#1f77b4", "#ff7f0e")  # of the first and the second polarization
FONT_SIZE = 9  # (of all text but titles, as in ui.plot_theme)
MARK = "mark"  # (the gid of what shows where an antenna is)
DENSE = 800  # points in a plot, from which on they are small dots
CROSS = 0.045  # inches: half of the cross that a point is drawn as
AND = " · "  # between what a title says
COLORBAR = "<colorbar>"  # what Matplotlib labels the axes of one
SMALLEST = 0.6  # of the usual size: how small a title may be written to fit
TOO_SMALL = 0.2  # inches: in a plot less wide or tall there is nothing to see
# Where a page has as many antennas as fit, each has so many pixels side by side and over
# each other, TALLER more for a second quantity, and no more than MOST are in a row or column
WIDE, TALL, TALLER, MOST = 300, 150, 30, 4
DAY = 86400  # seconds
TIME_STEPS = (  # seconds between the ticks of a time axis: parts of a day, then days
    *(0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30),
    *(60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200),
    *(days * DAY for days in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000)),
)


def _all_colours(values, _palette):
    """From the lowest of the ``values`` to the highest: both polarizations go by the one
    scale that is beside them (by itself Matplotlib has another for each)."""
    low, high = nonsingular(np.nanmin(values), np.nanmax(values), expander=0.1)  # (all may be the same)
    return {"cmap": "viridis", "vmin": low, "vmax": high}


@dataclass(frozen=True)
class Quantity:
    """Something there is to see of the solutions."""

    name: str  # as it is chosen
    tip: str  # what that is
    axis: str  # what an axis calls it
    # of(window, solutions, antennas): its values […, antenna, channel, line], NaN where flagged
    of: Callable
    title: str = ""  # what a title calls it, if not by its name
    unit: str = ""
    # (the values, the palette) -> how imshow is to colour a map of them
    colours: Callable = _all_colours
    least: Callable = lambda middle, amplitude: 0.01 * abs(middle)  # what an axis spans at least
    lines: tuple = None  # what it has a line for; None: each polarization

    def called(self):
        return self.title or self.name


def _amplitude(window, solutions, antennas):
    return amplitude_or_phase(window.gain[solutions, antennas], "Amplitude")


def _phase(window, solutions, antennas):
    return amplitude_or_phase(window.gain[solutions, antennas], "Phase")


def _from_median(what):
    def of(window, solutions, antennas):
        by_antenna = median_difference(np.moveaxis(window.gain[solutions], -3, 0), what)
        return np.moveaxis(by_antenna[antennas], 0, -3)

    return of


def _snr(window, solutions, antennas):
    if window.snr is None:
        raise NotShown("This table has no SNR column")
    return window.snr[solutions, antennas]


def _dark(palette):
    return np.mean(to_rgb(palette["surface"])) < 0.5


def _phase_colours(_values, palette):
    """Colours that meet at 180 and -180 degrees, with 0 far from the colour
    of the background, which is that of flagged channels (in the dark theme,
    where the card is nearly as dark as 180 degrees, they are holes in it)."""
    colours = colormaps["twilight_shifted"].with_extremes(bad=palette["canvas"]) if _dark(palette) else "twilight"
    return {"cmap": colours, "vmin": -180, "vmax": 180}


def _difference_colours(values, palette):
    most = 3 * np.nanstd(values) or 1
    colours = colormaps["RdBu_r"]
    if not _dark(palette):
        # (their middle is white too: a flagged channel would look like one at the median)
        colours = colours.with_extremes(bad=palette["edge"])
    return {"cmap": colours, "vmin": -most, "vmax": most}


def _snr_colours(values, _palette):
    return {"extend": "max", "cmap": "plasma", "vmin": 0, "vmax": np.nanpercentile(values, 95) or 1}


AMPLITUDE = Quantity("Amplitude", "How strongly each antenna responds", "Amplitude", _amplitude)
PHASE = Quantity(
    "Phase", "How far the signal of each antenna is turned, in degrees", "Phase (°)", _phase,
    unit="°", colours=_phase_colours, least=lambda middle, amplitude: 1,
)
UNWRAPPED = Quantity(
    "Unwrapped phase", "The phase without its jumps at 180°: a straight slope is a delay", "Unwrapped phase (°)",
    lambda window, solutions, antennas: window.gain[solutions, antennas],  # (over_frequency unwraps it along the channels)
    unit="°", least=PHASE.least,
)
XY_PHASE = Quantity(
    "X − Y phase", "The phase between the two polarizations", "X − Y phase (°)",
    lambda window, solutions, antennas: xy_phase(window.gain[solutions, antennas])[..., None],
    title="Phase of X relative to Y", unit="°", colours=_phase_colours, least=PHASE.least, lines=("X − Y",),
)
AMPLITUDE_DIFFERENCE = Quantity(
    "Δ amplitude", "How far each antenna is from the median of them all", "Δ Amplitude from median",
    _from_median("Amplitude"), title="Deviation from the median antenna: amplitude",
    colours=_difference_colours, least=lambda middle, amplitude: 0.01 * amplitude,
)
PHASE_DIFFERENCE = Quantity(
    "Δ phase", "How far each antenna is from the median of them all, in degrees", "Δ Phase (°) from median",
    _from_median("Phase"), title="Deviation from the median antenna: phase",
    unit="°", colours=_difference_colours, least=PHASE.least,
)
SNR = Quantity(
    "Signal to noise", "How far each solution is above the noise, as the table has it", "SNR", _snr,
    title="Signal to noise of the solutions", colours=_snr_colours,
)
SCATTER = Quantity(
    "Scatter", "How much the amplitude of each antenna scatters over the channels", "RMS of the amplitude about its mean",
    _amplitude, title="Scatter of the amplitude over the channels",
)
MORE = (UNWRAPPED, XY_PHASE, AMPLITUDE_DIFFERENCE, PHASE_DIFFERENCE, SNR, SCATTER)


@dataclass(frozen=True)
class Way:
    """A way to see a quantity."""

    name: str
    tip: str
    draw: Callable  # draw(figure, table, choice, palette)
    paged: bool = False  # a plot for each antenna, a page of them at a time
    all_windows: bool = False  # it can show all the spectral windows together, not only one
    times: str = "one"  # the solutions it shows: "one", "all", or "any" of the two


@dataclass
class Choice:
    """What of a table is shown."""

    windows: list  # the SpectralWindow shown
    solution: int  # which solution; None: all of them
    quantities: tuple = (AMPLITUDE,)  # of several one is over the other
    grid: tuple = (3, 3)  # the antennas of a page: the rows and the columns of them
    page: int = 0
    one_scale: bool = False  # each antenna has the scale of all, those of the other pages too

    def antennas(self):
        """Those of the page."""
        on_page = math.prod(self.grid)
        return slice(self.page * on_page, (self.page + 1) * on_page)

    def called(self):
        """What a title calls what is shown: "Amplitude and phase"."""
        first, *others = (quantity.called() for quantity in self.quantities)
        return " and ".join([first, *(name.lower() for name in others)])


# ------------------------------------------------------- pieces of the plots


class PlotLayout(ConstrainedLayoutEngine):
    """Matplotlib's own, which does not see that a title may be wider than what it
    is over. The one of the figure begins a new line before it runs into the names
    at its right; those of plots side by side, and what is written in one, are so
    much smaller that they stand apart, and none is cut at the edge of the figure.
    So are the names of axes that are longer than the plots are tall, and those of
    colorbars over each other are in one column. Antennas along the x axis have
    their names side by side if there is room, and upright if not. And in low plots
    a cross at the edge is whole too.

    ``to_the_edge``: at its sides there is no blank, for a window that has its own.
    (Without it the figure is for a file, and may be as narrow as a column of text:
    where the names of antennas are too long even so, their numbers are left out.)
    ``collapsed`` says that there was no room for the plots at all: they are not
    where they should be then."""

    def __init__(self, to_the_edge=False, **how):
        super().__init__(**how)
        self._to_the_edge = to_the_edge
        self.collapsed = False

    def execute(self, figure):
        renderer, wide = figure.canvas.get_renderer(), figure.bbox.width
        gap = self.get()["w_pad"] * figure.dpi  # (what Matplotlib leaves blank round everything)
        # (a frame is half as wide on either side of its line, and of the last pixel there may be a part only)
        left, right = (1, 1 + wide % 1) if self._to_the_edge else (gap, gap)
        plots = [ax for ax in figure.axes if ax.get_visible()]
        titles = [ax.title for ax in plots if ax.get_title()]
        sides = [ax.yaxis for ax in plots if ax.get_ylabel()]
        inside = [text for ax in plots for text in ax.texts]
        for text in (*filter(None, [figure._suptitle]), *titles, *(axis.label for axis in sides), *inside):
            text.usual_size = getattr(text, "usual_size", text.get_fontsize())
            text.set_fontsize(text.usual_size)

        for ax in plots:
            if getattr(ax, "antennas_along", None) == "x":
                self._turn_names(ax, renderer)
        names = [names.get_window_extent(renderer).width for names in figure.legends]
        for each in figure.legends:
            beyond = each.borderaxespad * FONT_SIZE * figure.dpi / 72 - right
            each.set_bbox_to_anchor((0, 0, 1 + beyond / wide, 1), figure.transFigure)
        if figure._suptitle is not None:
            figure._suptitle.set_x(left / wide)
            self._break_title(figure._suptitle, renderer, wide - left - right - sum(names) - 4 * gap * len(names))
        self._place(figure, left - gap, right - gap)
        if self.collapsed:
            return
        for ax in plots:
            if ax.lines and ax.get_autoscaley_on() and not getattr(ax, "is_roomy", False):
                ax.margins(y=max(rcParams["axes.ymargin"], CROSS / max(CROSS, ax.bbox.height / figure.dpi - 2 * CROSS)))
                ax.is_roomy = self._to_the_edge  # (once in a window, where it is the view one zooms from)
        if titles:
            self._part_titles(figure, titles, renderer, gap, left, right)
        if sides:
            self._place_sides(figure, sides, renderer, gap)
        for text in inside:
            _write_to_fit([text], renderer, text.axes.bbox.width - 2 * gap)

    @staticmethod
    def _turn_names(ax, renderer):
        """Whether there is room for the names of all, also while a part of them is in
        view: the plot keeps its height as one zooms."""
        name = FontProperties(size=FONT_SIZE)
        longest = renderer.get_text_width_height_descent(max(ax.antenna_names, key=len), name, False)[0]
        blank = FONT_SIZE * ax.figure.dpi / 72
        fit = (longest + blank) * len(ax.antenna_names) <= 0.9 * ax.figure.bbox.width  # (the values have the rest)
        ax.xaxis.set_tick_params(rotation=0 if fit else 90)

    def _place(self, figure, left, right):
        """Matplotlib's layout, so many pixels from the sides of ``figure``."""
        wide = figure.bbox.width
        self.set(rect=(left / wide, 0, 1 - (left + right) / wide, 1))
        with warnings.catch_warnings(record=True) as said:  # (it says so in no other way)
            warnings.simplefilter("always")
            super().execute(figure)
        if figure._supylabel is not None:
            figure._supylabel.set_x(left / wide + self.get()["w_pad"] / figure.get_figwidth())
        self.collapsed = any("collapsed" in str(one.message) for one in said)

    @staticmethod
    def _break_title(title, renderer, room):
        lines = []
        for part in title.get_text().replace("\n", AND).split(AND):
            title.set_text(AND.join([*lines[-1:], part]))
            if lines and title.get_window_extent(renderer).width <= room:
                lines[-1] = title.get_text()
            else:
                lines.append(part)
        title.set_text("\n".join(lines))
        _write_to_fit([title], renderer, room)

    def _part_titles(self, figure, titles, renderer, gap, left, right):
        """The names of plots stand apart, and within the figure."""
        middles = [(title.axes.bbox.x0 + title.axes.bbox.x1) / 2 for title in titles]
        # (from left to right, row by row)
        apart = [after - this for this, after in zip(middles, middles[1:]) if after - this > 1]
        room = min(apart, default=figure.bbox.width)
        widest = _write_to_fit(titles, renderer, room - 2 * gap)
        if widest > room - gap and not self._to_the_edge:
            for title in titles:
                title.set_text(title.get_text().rpartition(" (")[0] or title.get_text())
                title.set_fontsize(title.usual_size)
            widest = _write_to_fit(titles, renderer, room - 2 * gap)
        beyond = max(middles) + widest / 2 - (figure.bbox.width - right)
        if beyond > 0:
            self._place(figure, left - gap, right - gap + 1.5 * beyond)

    @staticmethod
    def _place_sides(figure, sides, renderer, gap):
        """The names of the y axes ``sides`` are as long as these at most."""
        room = min(axis.axes.bbox.height for axis in sides) + gap
        _write_to_fit([axis.label for axis in sides], renderer, room, "height")
        bars = [axis for axis in sides if axis.axes.get_label() == COLORBAR]
        numbers_end = [bar.label.get_window_extent(renderer).x0 * 72 / figure.dpi - bar.labelpad for bar in bars]
        for bar, end in zip(bars, numbers_end):
            bar.labelpad = rcParams["axes.labelpad"] + max(numbers_end) - end


def _write_to_fit(texts, renderer, room, side="width"):
    """Write ``texts``, which have their usual size, so much smaller that the longest
    has ``room`` along that ``side``. Returns how long it is."""
    longest = max(getattr(text.get_window_extent(renderer), side) for text in texts)
    smaller = min(1, max(SMALLEST, room / longest)) if longest else 1
    if smaller < 1:
        for text in texts:
            text.set_fontsize(text.usual_size * smaller)
    return longest * smaller


def has_room(figure):
    """Whether the plots of ``figure``, laid out by a PlotLayout, are large enough to
    show something."""
    least = TOO_SMALL * figure.dpi
    plots = [ax for ax in figure.axes if ax.get_visible() and ax.get_label() != COLORBAR]
    return not figure.get_layout_engine().collapsed and all(min(ax.bbox.size) >= least for ax in plots)


class _AntennaLocator(Locator):
    """A tick at every antenna or, without room for all their names, at every
    second, fifth, tenth… one."""

    def __init__(self, count):
        self._count = count

    def __call__(self):
        return self.tick_values(*sorted(self.axis.get_view_interval()))

    def tick_values(self, vmin, vmax):
        first, last = max(0, math.ceil(vmin)), min(self._count - 1, math.floor(vmax))
        box = self.axis.axes.bbox
        name = FONT_SIZE * self.axis.figure.dpi / 72 * 1.35  # (the height of a line, px)
        room = max(1, (box.width if self.axis.axis_name == "x" else box.height) / name)
        step = next(
            s * 10**p for p in range(9) for s in (1, 2, 5) if (last - first + 1) / (s * 10**p) <= room
        )
        return np.arange(-(-first // step) * step, last + 1, step)


class _FrequencyLocator(MaxNLocator):
    """Ticks of an x axis of frequencies: about ``most`` of them, or as few as there
    is room for with names of up to so many ``letters``."""

    def __init__(self, most, letters, **how):
        super().__init__(nbins=most, **how)
        self._most, self._letters = most, letters

    def tick_values(self, vmin, vmax):
        em, width = FONT_SIZE * self.axis.figure.dpi / 72, self.axis.axes.bbox.width
        name = (0.64 * self._letters + 0.6) * em  # (a digit is 0.64 of it wide)
        for most in range(self._most, 0, -1):
            self.set_params(nbins=most)
            ticks = super().tick_values(vmin, vmax)
            seen = ticks[(ticks >= vmin) & (ticks <= vmax)]
            if len(seen) < 2 or (seen[1] - seen[0]) / (vmax - vmin) * width >= name:
                return ticks
        return seen[:1]


class _ValueLocator(MaxNLocator):
    """Ticks of a y axis at round values: about ``most`` of them, or as few as
    there is room for."""

    def __init__(self, most):
        super().__init__(nbins=most)
        self._most = most

    def tick_values(self, vmin, vmax):
        line, height = FONT_SIZE * self.axis.figure.dpi / 72 * 1.35, self.axis.axes.bbox.height  # (in pixels)
        self.set_params(nbins=max(1, min(self._most, int(height / line) - 1)))
        ticks = super().tick_values(vmin, vmax)
        seen = ticks[(ticks >= vmin) & (ticks <= vmax)]
        # (of an axis from -180 to 180 there are three still)
        return seen[::2] if len(seen) > 2 and (len(seen) - 1) * line > height * (seen[-1] - seen[0]) / (vmax - vmin) else ticks


class _TimeLocator(Locator):
    """Ticks at round times, as close as there is room for their labels; one
    in any case. ``text`` gives those: the time of day, at midnight the date."""

    def __call__(self):
        return self.tick_values(*sorted(self.axis.get_view_interval()))

    def tick_values(self, vmin, vmax):
        first, last = vmin * DAY, vmax * DAY
        dated = first // DAY != last // DAY
        em = FONT_SIZE * self.axis.figure.dpi / 72  # (a digit is 0.64 of it wide)
        for number, self.step in enumerate(TIME_STEPS):
            letters = max(len(self._time(0)), 10 if dated else 0)
            if (0.64 * letters + 0.5) * em * (last - first) <= self.step * self.axis.axes.bbox.width:
                break
        for self.step in TIME_STEPS[number::-1]:
            ticks = np.arange(math.ceil(first / self.step), last // self.step + 1) * self.step / DAY
            if len(ticks):  # (none, if the step is longer than the axis: one of a shorter step)
                return ticks if self.step == TIME_STEPS[number] else ticks[:1]
        return []

    def _time(self, seconds):
        """``seconds`` after midnight, as finely as the step needs."""
        time = str(np.datetime64(round(seconds * 1000), "ms"))[11:]
        if self.step >= 1:
            return time[: 5 if self.step >= 60 else 8]
        return time[: 9 + math.ceil(-math.log10(self.step))]

    def text(self, x, _position=None):
        seconds = round(x * DAY, 3) % DAY
        return self._time(seconds) if seconds else str(np.datetime64(round(x), "D"))


def _name_antennas(axis, table):
    """The antennas of ``table``, one at 0, 1, 2…, named along ``axis``."""
    names = [table.antenna_name(antenna) for antenna in range(len(table.antennas))]
    axis.set_major_locator(_AntennaLocator(len(names)))
    axis.set_major_formatter(FuncFormatter(lambda x, _: names[int(x)] if 0 <= x < len(names) else ""))
    axis.set_label_text("Antenna")
    axis.axes.antenna_names, axis.axes.antennas_along = names, axis.axis_name
    if axis.axis_name == "x":
        axis.axes.set_xlim(-0.6, len(names) - 0.4)


def _lines(table, quantity):
    """What ``quantity`` has a line for, in COLOURS."""
    return quantity.lines or table.polarizations


def _titled(figure, table, choice, title, palette, marker="+"):
    """``figure``'s title, with the time of the solution where the table has
    several, and at its right the colours of the polarizations, as ``marker``
    (None: they are not told apart by colour)."""
    if choice.solution is not None and len(table.times) > 1:
        title += f"{AND}{table.time_label(choice.solution)} UTC{table.which(choice.solution)}"
    names = _lines(table, choice.quantities[0])
    if len(table.polarizations) == 1:
        title += f"{AND}one gain for X and Y"
    elif marker and len(names) > 1:
        figure.legend(
            [Line2D([], [], color=colour, marker=marker, linestyle="") for colour in COLOURS],
            names, loc="upper right", ncols=2, frameon=False, fontsize=FONT_SIZE,
            labelcolor=palette["text_2"], handlelength=0.8, handletextpad=0.4, columnspacing=1.2,
            borderpad=0, borderaxespad=0.42,  # (on the line of the title)
        )
    _write_title(figure, title)


def _write_title(figure, title):
    figure.suptitle(title, ha="left")  # (PlotLayout says where)


def _blank(choice, antenna, window=None):
    """What to call it when ``antenna`` has no gain in ``window`` (None: in
    all those shown): it is flagged, or the table has no solution for it."""
    which = slice(None) if choice.solution is None else choice.solution
    windows = choice.windows if window is None else [window]
    return "flagged" if any(w.solved[which, antenna].any() for w in windows) else "no solution"


def _some(choice, values, quantity):
    """``values`` of ``quantity``, or the reason why there are none to draw."""
    if not np.isfinite(values).any():
        which = slice(None) if choice.solution is None else choice.solution
        if quantity is XY_PHASE and any(np.isfinite(w.gain[which]).any() for w in choice.windows):
            raise NotShown("X or Y is flagged in every channel: there is no phase between them")
        if any(w.solved[which].any() for w in choice.windows):
            raise NotShown("All solutions are flagged")
        raise NotShown("The table has no solutions in this spectral window at this time")
    return values


def _said(names, values, blank, unit=""):
    """``values`` [..., polarization] under the pointer as words (name, value):
    "X", "1.31"; "1.28 to 1.34" for several, and with none, what ``_blank`` calls it."""
    said = []
    for name, column in zip(names, np.moveaxis(np.asarray(values), -1, 0)):
        column = column[np.isfinite(column)]
        if column.size:
            low, high = (readable_number(value) + unit for value in (column.min(), column.max()))
            said.append((name, low if low == high else f"{low} to {high}"))
        else:
            said.append((name, blank))
    return said


def _reads(ax, reading):
    """``reading(x, y)`` gives what there is to say of a place in ``ax``."""
    ax.reading = reading
    ax.format_coord = lambda x, y: " · ".join(" ".join(filter(None, word)) for word in reading(x, y))


def words_at(ax, x, y):
    """What there is to say of a place in ``ax``: (a name or "", a value) and,
    where it has one, its unit."""
    return ax.reading(x, y) if hasattr(ax, "reading") else []


def mark_antenna(figure, antenna, colour):
    """Show in ``colour`` where the ``antenna`` is, by its number among those of
    the table: its own plot, or its place along an axis with all of them. None:
    none is marked."""
    for mark in figure.findobj(lambda artist: artist.get_gid() == MARK):
        mark.remove()
    for ax in figure.axes if antenna is not None else ():
        frame, along = ((0, 0), 1, 1), getattr(ax, "antennas_along", None)
        place = ax.transAxes
        if along == "x":
            frame, place = ((antenna - 0.5, 0), 1, 1), ax.get_xaxis_transform()
        elif along == "y":
            frame, place = ((0, antenna - 0.5), 1, 1), ax.get_yaxis_transform()
        elif getattr(ax, "antenna", None) != antenna:
            continue
        ax.add_patch(Rectangle(
            *frame, transform=place, gid=MARK, fill=False, edgecolor=colour, linewidth=1.5, clip_on=along is not None, zorder=5,
        ))


def _not_too_close(ax, choice, quantity):
    """Keep the y axis of ``ax`` from zooming into rounding errors: it spans
    a degree or, of the amplitude (1 throughout, in a table of phases only),
    a percent at least."""
    low, high = ax.get_ylim()
    middle = (low + high) / 2
    amplitude = 0
    if quantity is AMPLITUDE_DIFFERENCE:
        amplitude = np.nanmedian(np.abs(choice.windows[0].gain[slice(None) if choice.solution is None else choice.solution]))
    least = quantity.least(middle, amplitude)
    if high - low < least:
        ax.set_ylim(middle - least / 2, middle + least / 2)
    ax.yaxis.get_offset_text().set_fontsize(FONT_SIZE)


def _marks(points):
    """How the points of one polarization are drawn, when a plot has that
    many: crosses, or dots so small that Y does not cover X."""
    return {"marker": ".", "markersize": 2} if points > DENSE else {"marker": "+", "markersize": 6}


def as_many_as_fit(count, quantities, wide, tall):
    """The rows and columns of a page of ``wide`` x ``tall`` pixels, for as many of
    ``count`` antennas as have room there for plots that show something."""
    rows = min(max(1, tall // (TALL + TALLER * (len(quantities) - 1))), MOST)
    columns = min(max(1, wide // WIDE), MOST)
    if count > rows * columns:
        return rows, columns
    # (all of them: with as few places empty as can be, then with tall plots)
    ways = [(math.ceil(count / columns), columns) for columns in range(1, columns + 1)]
    return min((way for way in ways if way[0] <= rows), key=lambda way: (math.prod(way), way[0]))


def _on_one_scale(axes, low, high):
    """The plots ``axes`` [row, column] go up and down together, all from ``low`` to
    ``high``: at the first of a row are the numbers."""
    first = axes[0, 0]
    first.update_datalim([(0, low), (0, high)], updatex=False)
    for ax in axes.flat[1:]:
        ax.sharey(first)
    for ax in axes[:, 1:].flat:
        ax.tick_params(labelleft=False)


def _antenna_grid(figure, table, choice, palette, xlabel, plot, values_of):
    """A page of plots, one per antenna, on one x axis. ``plot(ax, quantity,
    antenna, place)`` draws one, of the antenna at that ``place`` on the page, and
    says whether it had anything to draw. Of several quantities an antenna has them
    under each other. ``values_of(quantity, antennas)`` are those that are drawn."""
    (rows, columns), count, several = choice.grid, len(table.antennas), len(choice.quantities)
    first = choice.antennas().start
    # (so few that they leave rows or columns of the page empty have it all)
    rows, columns = min(rows, math.ceil(count / columns)), min(columns, count)
    axes = figure.subplots(rows * several, columns, sharex=True, squeeze=False)
    on_one = set()
    for number, quantity in enumerate(choice.quantities if choice.one_scale else ()):
        values = values_of(quantity, slice(None))
        known = values[np.isfinite(values)]
        if known.size:
            _on_one_scale(axes[number::several], known.min(), known.max())
            on_one.add(quantity)
    for place in range(rows * columns):
        antenna = first + place
        row, column = divmod(place, columns)
        for number, quantity in enumerate(choice.quantities):
            ax = axes[row * several + number, column]
            if antenna >= count:
                ax.set_visible(False)
                continue
            ax.antenna = antenna
            if number == 0:
                ax.set_title(table.antenna_label(antenna))
            if several > 1 and column == 0:
                ax.set_ylabel(quantity.axis)
            ax.grid(linewidth=0.5)
            ax.yaxis.set_major_locator(_ValueLocator(max(3, 7 - rows * several)))
            if plot(ax, quantity, antenna, place):
                _not_too_close(ax, choice, quantity)
            else:
                if quantity not in on_one:  # (else they are those of the others, too)
                    ax.set_yticks([])
                ax.text(
                    0.5, 0.5, "All flagged" if _blank(choice, antenna) == "flagged" else "No solutions",
                    transform=ax.transAxes, ha="center", va="center", in_layout=False,
                    fontsize=FONT_SIZE, color=palette["text_3"],
                    backgroundcolor=palette["surface"],  # (over the line between two windows)
                )
            if antenna + columns >= count and number == several - 1:  # (the lowest plot of its column)
                ax.tick_params(labelbottom=True)
    names = {"color": palette["text_3"], "fontsize": FONT_SIZE}
    figure.supxlabel(xlabel, **names)
    if several == 1:
        figure.supylabel(choice.quantities[0].axis, **names)
    else:
        figure.align_ylabels(axes[:, 0])
    return axes


# ------------------------------------------------------------ over frequency


class _Channels:
    """Where the channels are along an x axis. Evenly spaced ones without a
    gap are at their frequencies. Others (spectral windows apart, say) stand
    side by side, evenly, numbered with their frequencies: true to scale,
    windows far apart would each be a sliver."""

    def __init__(self, windows):
        self.freq = np.concatenate([w.freq for w in windows])
        self.window = [w for w in windows for _ in w.freq]  # (of each channel)
        width, steps = np.concatenate([w.width for w in windows]), np.diff(self.freq)
        # The channels that do not follow on the one before
        self.gaps = 1 + np.flatnonzero(~np.isclose(steps, (width[1:] + width[:-1]) / 2, rtol=0.1))
        self.step = steps.mean() if len(steps) else width[0] or 1
        self.even = not len(self.gaps) and np.allclose(steps, self.step, rtol=1e-3)
        self.places = self.freq
        if not self.even:
            self.step, self.places = 1, np.arange(len(self.freq))
        self.name = "Frequency (MHz)" + ("" if self.even else ", channels side by side")
        self.alone = len(self.gaps) == len(steps)  # (no channel is next to another)

    def edges(self):
        return self.places[0] - self.step / 2, self.places[-1] + self.step / 2

    def nearest(self, x):
        return np.abs(self.places - x).argmin()

    def number(self, ax, most, most_gaps, **gap_line):
        """The frequencies along ``ax``, at up to ``most`` places, and a line
        ``gap_line`` at each gap, unless there are more than ``most_gaps`` or
        most channels stand alone."""
        names = {place: f"{freq:.6g}" for place, freq in enumerate(self.freq)}
        ax.xaxis.set_major_locator(_FrequencyLocator(most, max(map(len, names.values())), integer=not self.even))
        if self.even:
            ax.xaxis.get_major_formatter().set_useOffset(False)
        else:
            ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: names.get(x, "")))
        if len(self.gaps) <= most_gaps and len(self.gaps) < len(self.freq) / 2:
            for gap in self.gaps:
                ax.axvline(gap - 0.5, **gap_line)


def over_frequency(figure, table, choice, palette):
    """A plot per antenna, with a point for each channel and polarization."""
    channels = _Channels(choice.windows)
    joined = UNWRAPPED in choice.quantities
    if joined and channels.alone:
        raise NotShown("There are no channels next to each other to unwrap the phase along")
    # (a blank at each gap, so that no line crosses it)
    x = np.insert(channels.places.astype(float), channels.gaps, np.nan)
    few = len(channels.freq) <= 200
    style = (
        {"linewidth": 1 if few else 0.6, "marker": ".", "markersize": 5 if few else 2} if joined
        else {"linestyle": "", **_marks(len(channels.freq))}
    )
    # (a margin, so that no channel is cut at the frame)
    margin = 0.03 * np.ptp(channels.places) or channels.step / 2

    def values_of(quantity, antennas):
        values = np.concatenate([quantity.of(w, choice.solution, antennas) for w in choice.windows], axis=1)
        if joined:  # (from gap to gap: the turns across one are not known)
            runs = np.split(values, channels.gaps, axis=1)
            values = np.concatenate([np.apply_along_axis(unwrapped_phase, 1, run) for run in runs], axis=1)
        return values

    page = {quantity: values_of(quantity, choice.antennas()) for quantity in choice.quantities}

    def plot(ax, quantity, antenna, place):
        values = page[quantity][place]
        for column, colour in zip(values.T, COLOURS):
            ax.plot(x, np.insert(column, channels.gaps, np.nan), color=colour, **style)
        channels.number(ax, max(2, 7 - choice.grid[1]), 10, color=palette["text_3"], linewidth=0.8)
        ax.set_xlim(channels.places[0] - margin, channels.places[-1] + margin)

        def reading(x, _y):
            channel = channels.nearest(x)
            blank = _blank(choice, antenna, channels.window[channel])
            return [
                ("", table.antenna_label(antenna)), ("", f"{channels.freq[channel]:.4f}", "MHz"),
                *_said(_lines(table, quantity), values[channel], blank, quantity.unit),
            ]

        _reads(ax, reading)
        return np.isfinite(values).any()

    _antenna_grid(figure, table, choice, palette, channels.name, plot, values_of)
    _titled(figure, table, choice, f"{choice.called()} vs frequency", palette, marker=style["marker"])


# --------------------------------------------------- maps of antenna and channel


def waterfall(figure, table, choice, palette):
    """All antennas and channels as a map, one for each polarization; of several
    quantities one row of them under the other, each with its own scale."""
    channels = _Channels(choice.windows)
    rows = []
    for quantity in choice.quantities:
        values = np.concatenate([quantity.of(w, choice.solution, slice(None)) for w in choice.windows], axis=1)
        rows.append((quantity, np.moveaxis(_some(choice, values, quantity), 2, 0)))
    axes = figure.subplots(len(rows), len(rows[0][1]), sharex=True, sharey=True, squeeze=False)
    for number, (row, (quantity, maps)) in enumerate(zip(axes, rows)):
        names, colours = _lines(table, quantity), quantity.colours(maps, palette)
        extend = colours.pop("extend", "neither")
        for ax, name, values in zip(row, names, maps):
            image = ax.imshow(
                values, aspect="auto", origin="lower",
                extent=(*channels.edges(), -0.5, len(table.antennas) - 0.5), **colours,
            )
            image.mouseover = False  # (the axes' own reading has its value)
            if len(maps) > 1 and number == 0:
                ax.set_title(name)

            def reading(x, y, name=name, values=values, unit=quantity.unit):
                antenna = min(max(round(y), 0), len(table.antennas) - 1)
                channel = channels.nearest(x)
                blank = _blank(choice, antenna, channels.window[channel])
                return [
                    ("", table.antenna_label(antenna)), ("", f"{channels.freq[channel]:.4f}", "MHz"),
                    *_said([name], values[antenna, channel, None], blank, unit),
                ]

            _reads(ax, reading)
            ax.antennas_along = "y"
            channels.number(ax, 5, 40, color=palette["surface"], linewidth=2)
        _name_antennas(row[0].yaxis, table)
        scale = figure.colorbar(image, ax=list(row), label=quantity.axis, extend=extend, pad=0.01)
        _reads(scale.ax, lambda _x, value, unit=quantity.unit: [("", readable_number(value) + unit)])
        scale.ax.set_navigate(False)
    figure.supxlabel(channels.name, color=palette["text_3"], fontsize=FONT_SIZE)
    called = choice.called()
    if choice.quantities[0] in (AMPLITUDE, PHASE):
        called = f"Waterfall: {called.lower()}"
    _titled(figure, table, choice, called, palette, marker=None)


# ---------------------------------------------------------------- per antenna


def _polarization_offsets(names, width):
    """Where beside an antenna's place each polarization is drawn."""
    return [(p - (len(names) - 1) / 2) * width for p in range(len(names))]


def scatter(figure, table, choice, palette):
    """The scatter of the amplitude over the channels, a bar per antenna."""
    if sum(len(w.freq) for w in choice.windows) == 1:
        raise NotShown("There is one channel: nothing to scatter over the channels")
    rms = _some(choice, amplitude_rms([w.gain[choice.solution] for w in choice.windows]), SCATTER)
    ax = figure.add_subplot()
    names, places = table.polarizations, np.arange(len(table.antennas))
    for values, offset, colour in zip(rms.T, _polarization_offsets(names, 0.4), COLOURS):
        ax.bar(places + offset, values, 0.36, color=colour)
    _name_antennas(ax.xaxis, table)
    ax.grid(axis="y", linewidth=0.5)
    ax.set_axisbelow(True)
    ax.set_ylabel(SCATTER.axis)

    limit = np.nanmedian(rms) + 2 * np.nanstd(rms)
    top = 1.15 * max(limit, np.nanmax(rms))  # (above the limit there is room for its name)
    ax.set_ylim(0, top or 1)
    ax.axhline(limit, color=palette["text_3"], linestyle="--", linewidth=1)
    ax.annotate(
        f"Median + 2σ ({readable_number(limit, 2, powers=False)})", (1, limit), xycoords=("axes fraction", "data"),
        xytext=(-4, 3), textcoords="offset points", ha="right",
        fontsize=FONT_SIZE, color=palette["text_3"],
    )

    def reading(x, _y):
        antenna = min(max(round(x), 0), len(places) - 1)
        return [("", table.antenna_label(antenna)), ("", "RMS"), *_said(names, rms[antenna], _blank(choice, antenna))]

    _reads(ax, reading)
    _titled(figure, table, choice, SCATTER.called(), palette, marker="s")


def by_antenna(figure, table, choice, palette):
    """All antennas side by side in one plot, of one spectral window: a point for
    each solution shown and channel."""
    window, several = choice.windows[0], len(choice.quantities)
    solutions = slice(None) if choice.solution is None else [choice.solution]
    places = np.arange(len(table.antennas))
    axes = figure.subplots(several, 1, sharex=True, squeeze=False)[:, 0]
    for number, (ax, quantity) in enumerate(zip(axes, choice.quantities)):
        values = _some(choice, quantity.of(window, solutions, slice(None)), quantity)
        names = _lines(table, quantity)
        for p, (offset, colour) in enumerate(zip(_polarization_offsets(names, 0.3), COLOURS)):
            x = np.broadcast_to((places + offset)[:, None], values.shape[:3])
            ax.plot(x.ravel(), values[..., p].ravel(), "+", color=colour, markersize=6)
        _name_antennas(ax.xaxis, table)
        if number < several - 1:  # (they are named under the last one)
            ax.set_xlabel("")
        _not_too_close(ax, choice, quantity)
        ax.grid(axis="y", linewidth=0.5)
        ax.set_ylabel(quantity.axis)

        def reading(x, _y, names=names, values=values, unit=quantity.unit):
            antenna = min(max(round(x), 0), len(places) - 1)
            return [("", table.antenna_label(antenna)), *_said(names, values[:, antenna], _blank(choice, antenna), unit)]

        _reads(ax, reading)
    if several > 1:
        figure.align_ylabels(axes)
    title = f"{choice.called()} vs antenna"
    if choice.solution is None and len(table.times) > 1:
        title += f"{AND}{len(table.times):,} solutions"
    if len(window.freq) > 1:
        title += f"{AND}{len(window.freq):,} channels"
    _titled(figure, table, choice, title, palette)


def over_time(figure, table, choice, palette):
    """The solutions of one spectral window over time, a plot per antenna, with a
    point for each channel."""
    window, choice = choice.windows[0], replace(choice, solution=None)
    solutions = np.flatnonzero(np.isfinite(window.time))
    if len(solutions) < 2:
        this = "spectral window" if len(table.windows) > 1 else "table"
        raise NotShown(f"This {this} has one solution: there is nothing to follow over time")
    times = window.time[solutions]
    places = date2num(utc(times))
    style = _marks(len(solutions) * len(window.freq))

    def values_of(quantity, antennas):
        return quantity.of(window, solutions, antennas)

    page = {quantity: values_of(quantity, choice.antennas()) for quantity in choice.quantities}

    def plot(ax, quantity, antenna, place):
        values, names = page[quantity][:, place], _lines(table, quantity)
        # (one line for all the channels: thousands of lines take minutes)
        x = np.broadcast_to(places[:, None], values.shape[:2]).ravel()
        for p, colour in zip(range(len(names)), COLOURS):
            ax.plot(x, values[..., p].ravel(), linestyle="", color=colour, **style)

        def reading(x, _y):
            nearest = np.abs(places - x).argmin()
            there = np.abs(times - times[nearest]) <= SAME_TIME  # (several, if some were appended)
            blank = _blank(replace(choice, solution=solutions[there]), antenna)
            return [
                ("", table.antenna_label(antenna)), ("", table.time_label(solutions[nearest]), "UTC"),
                *_said(names, values[there], blank, quantity.unit),
            ]

        _reads(ax, reading)
        return np.isfinite(values).any()

    axes = _antenna_grid(figure, table, choice, palette, time_axis_name(times[0], times[-1]), plot, values_of)
    # (all the times, also those with every solution flagged)
    margin = 0.03 * (places[-1] - places[0])
    axes[0, 0].set_xlim(places[0] - margin, places[-1] + margin)
    locator = _TimeLocator()
    axes[0, 0].xaxis.set_major_locator(locator)
    axes[0, 0].xaxis.set_major_formatter(FuncFormatter(locator.text))
    _titled(figure, table, choice, f"{choice.called()} vs time", palette, marker=style["marker"])


# --------------------------------------------------------- what there is to see

FREQUENCY = Way("Over frequency", "A plot for each antenna, against frequency", over_frequency, paged=True, all_windows=True)
TIME = Way("Over time", "A plot for each antenna, against time", over_time, paged=True, times="all")
ANTENNA = Way("By antenna", "All antennas side by side in one plot", by_antenna, times="any")
WATERFALL = Way("Waterfall", "All antennas and channels at once, as colours", waterfall, all_windows=True)
WAYS = (FREQUENCY, TIME, ANTENNA, WATERFALL)
_ONLY = {UNWRAPPED: FREQUENCY, SCATTER: Way(ANTENNA.name, ANTENNA.tip, scatter, all_windows=True)}


def only_way(quantity):
    """The one way ``quantity`` can be seen in, or None: in all of them."""
    return _ONLY.get(quantity)


def ways_of(table):
    """The ways that show something of ``table``."""
    channels = sum(len(window.freq) for window in table.windows)
    return [way for way in WAYS if (channels > 1 or not way.all_windows) and (len(table.times) > 1 or way is not TIME)]


def quantities_of(table):
    """Those of MORE that ``table`` has."""
    has = {
        UNWRAPPED: not _Channels(table.windows).alone,
        XY_PHASE: len(table.polarizations) > 1,
        AMPLITUDE_DIFFERENCE: len(table.antennas) > 2,
        PHASE_DIFFERENCE: len(table.antennas) > 2,
        SNR: all(window.snr is not None for window in table.windows),
        SCATTER: sum(len(window.freq) for window in table.windows) > 1,
    }
    return [quantity for quantity in MORE if has[quantity]]


# ----------------------------------------------------------------- crossphase


def _name_curves(ax, figure):
    """The names of the curves of ``ax``, the one plot of ``figure``, in room of their
    own over them."""
    wide, tall = figure.get_size_inches()
    columns = 4 if wide > 6 else 2
    ax.legend(fontsize=FONT_SIZE, loc="upper left", ncols=columns, borderaxespad=0.6)
    taken = (0.2 * -(-len(ax.get_legend().get_texts()) // columns) + 0.2) / max(1, tall - 0.8)  # (the names of the axes take the rest)
    low, high = ax.get_ylim()
    ax.set_ylim(low, high + (high - low) * taken / (1 - taken))


def crossphase(figure, result, palette):
    """A crossphase file (as ``caltables.read_crossphase`` gives it) and its
    fit. The channels left out of the fit are drawn muted."""
    freq, phase, used, fitted = (result[key] for key in ("freq", "phase", "used", "fitted"))
    ax = figure.add_subplot()
    ax.plot(freq[used], phase[used], "+", color=COLOURS[0], label="Data")
    if not used.all():
        ax.plot(freq[~used], phase[~used], "+", color=palette["text_2"], label="Not in the fit")
    ax.plot(freq[used], fitted, "-", color=COLOURS[1], label=f"Fit ($R^2 = {result['r_squared']:.3f}$)")
    spread = 3 * result["std_residuals"]
    ax.fill_between(
        freq[used], fitted - spread, fitted + spread,
        color=palette["text_3"], alpha=0.3, linewidth=0, label=r"Fit error ($3\sigma$)",
    )
    ax.set_xlabel("Frequency (MHz)")
    ax.set_ylabel("Crossphase (°)")
    ax.xaxis.get_major_formatter().set_useOffset(False)
    ax.grid(linewidth=0.5)
    _name_curves(ax, figure)

    def reading(x, _y):
        channel = np.nanargmin(np.abs(freq - x))
        said = readable_number(phase[channel]) + "°" if np.isfinite(phase[channel]) else "no data"
        if result["flagged"][channel]:
            said += " (flagged)"
        elif not used[channel]:
            said += " (not in the fit)"
        return [("", f"{freq[channel]:.4f}", "MHz"), ("", said)]

    _reads(ax, reading)
    _write_title(figure, "Crossphase vs frequency")
