"""
The plots of the calibration table visualizer: a ``caltables.CalTable`` drawn
into a Matplotlib figure (no Qt here).

Every view is a function ``view(figure, table, choice, palette)`` that draws
into the empty ``figure`` what the ``Choice`` says, or raises
``caltables.NotShown`` with the reason when the table has nothing for it.
Flagged solutions are blank in all of them. The axes' ``format_coord`` gives
the values under the cursor.
"""

import math
from dataclasses import dataclass, replace

import numpy as np
from matplotlib import colormaps
from matplotlib.colors import to_rgb
from matplotlib.dates import date2num
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter, Locator, MaxNLocator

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

COLOURS = ("#1f77b4", "#ff7f0e")  # of the first and the second polarization
FONT_SIZE = 9  # (of all text but titles, as in ui.plot_theme)
DENSE = 800  # points in a plot, from which on they are small dots
DAY = 86400  # seconds
TIME_STEPS = (  # seconds between the ticks of a time axis: parts of a day, then days
    *(0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30),
    *(60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200),
    *(days * DAY for days in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000)),
)


@dataclass
class Choice:
    """What of a table a plot shows."""

    windows: list  # the SpectralWindow shown
    solution: int  # which solution; None: all of them
    what: str = "Amplitude"  # or "Phase"
    grid: int = 3  # plots per page: grid x grid
    page: int = 0


# ------------------------------------------------------- pieces of the plots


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


class _ValueLocator(MaxNLocator):
    """Ticks of a y axis at round values: about ``most`` of them, or as few as
    there is room for."""

    def __init__(self, most):
        super().__init__(nbins=most)
        self._most = most

    def tick_values(self, vmin, vmax):
        line = FONT_SIZE * self.axis.figure.dpi / 72 * 1.35  # (its height, px)
        room = int(self.axis.axes.bbox.height / line) - 1
        self.set_params(nbins=max(1, min(self._most, room)))
        return super().tick_values(vmin, vmax)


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
    count = len(table.antennas)
    axis.set_major_locator(_AntennaLocator(count))
    axis.set_major_formatter(
        FuncFormatter(lambda x, _: table.antenna_name(int(x)) if 0 <= x < count else "")
    )
    axis.set_label_text("Antenna")
    if axis.axis_name == "x":
        axis.set_tick_params(rotation=90)
        axis.axes.set_xlim(-0.6, count - 0.4)


def _titled(figure, table, choice, title, palette, marker="+"):
    """``figure``'s title, with the time of the solution where the table has
    several, and at its right the colours of the polarizations, as ``marker``
    (None: they are not told apart by colour)."""
    if choice.solution is not None and len(table.times) > 1:
        title += f" · {table.time_label(choice.solution)} UTC{table.which(choice.solution)}"
    names = table.polarizations
    if len(names) == 1:
        title += " · one gain for X and Y"
    elif marker:
        figure.legend(
            [Line2D([], [], color=colour, marker=marker, linestyle="") for colour in COLOURS],
            names, loc="upper right", ncols=2, frameon=False, fontsize=FONT_SIZE,
            labelcolor=palette["text_2"], handletextpad=0.1, columnspacing=1.2,
            borderpad=0.2, borderaxespad=0.4,
        )
    figure.suptitle(title)


def _blank(choice, antenna, window=None):
    """What to call it when ``antenna`` has no gain in ``window`` (None: in
    all those shown): it is flagged, or the table has no solution for it."""
    which = slice(None) if choice.solution is None else choice.solution
    windows = choice.windows if window is None else [window]
    return "flagged" if any(w.solved[which, antenna].any() for w in windows) else "no solution"


def _solutions(choice, values):
    """``values`` of what is shown, or the reason why there are none to draw."""
    if not np.isfinite(values).any():
        which = slice(None) if choice.solution is None else choice.solution
        if any(w.solved[which].any() for w in choice.windows):
            raise NotShown("All solutions are flagged")
        raise NotShown("The table has no solutions in this spectral window at this time")
    return values


def _said(names, values, blank, unit=""):
    """``values`` [..., polarization] under the cursor as text: "X 1.31",
    "X 1.28 to 1.34" for several, and with none, what ``_blank`` calls it."""
    said = []
    for name, column in zip(names, np.moveaxis(np.asarray(values), -1, 0)):
        column = column[np.isfinite(column)]
        if column.size:
            low, high = f"{column.min():.4g}{unit}", f"{column.max():.4g}{unit}"
            said.append(f"{name} {low}" if low == high else f"{name} {low} to {high}")
        else:
            said.append(f"{name} {blank}")
    return " · ".join(said)


def _not_too_close(ax, what):
    """Keep the y axis of ``ax`` from zooming into rounding errors: it spans
    a degree or, of the amplitude (1 throughout, in a table of phases only),
    a percent at least."""
    low, high = ax.get_ylim()
    middle = (low + high) / 2
    least = 1 if what == "Phase" else 0.01 * abs(middle)
    if high - low < least:
        ax.set_ylim(middle - least / 2, middle + least / 2)
    ax.yaxis.get_offset_text().set_fontsize(FONT_SIZE)


def _marks(points):
    """How the points of one polarization are drawn, when a plot has that
    many: crosses, or dots so small that Y does not cover X."""
    return {"marker": ".", "markersize": 2} if points > DENSE else {"marker": "+", "markersize": 6}


def _unit(what):
    return "°" if what == "Phase" else ""


def _axis_name(what):
    return "Phase (°)" if what == "Phase" else "Amplitude"


def _antenna_grid(figure, table, choice, palette, xlabel, ylabel, what, plot):
    """A page of plots of ``what``, one per antenna, on one x axis.
    ``plot(ax, antenna)`` draws one and says whether it had anything to draw."""
    size, count = choice.grid, len(table.antennas)
    # (so few that they leave rows or columns of the page empty have it all)
    rows, columns = min(size, math.ceil(count / size)), min(size, count)
    axes = figure.subplots(rows, columns, sharex=True, squeeze=False)
    for place, ax in enumerate(axes.flat):
        antenna = choice.page * size**2 + place
        if antenna >= count:
            ax.set_visible(False)
            continue
        ax.set_title(table.antenna_label(antenna))
        ax.grid(linewidth=0.5)
        ax.yaxis.set_major_locator(_ValueLocator(max(3, 7 - rows)))
        if plot(ax, antenna):
            _not_too_close(ax, what)
        else:
            ax.set_yticks([])
            ax.text(
                0.5, 0.5, "All flagged" if _blank(choice, antenna) == "flagged" else "No solutions",
                transform=ax.transAxes, ha="center", va="center",
                fontsize=FONT_SIZE, color=palette["text_3"],
                backgroundcolor=palette["surface"],  # (over the line between two windows)
            )
        if antenna + columns >= count:  # (the lowest plot of its column)
            ax.tick_params(labelbottom=True)
    names = {"color": palette["text_3"], "fontsize": FONT_SIZE}
    figure.supxlabel(xlabel, **names)
    figure.supylabel(ylabel, **names)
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
        ax.xaxis.set_major_locator(MaxNLocator(nbins=most, integer=not self.even))
        if self.even:
            ax.xaxis.get_major_formatter().set_useOffset(False)
        else:
            names = {place: f"{freq:.6g}" for place, freq in enumerate(self.freq)}
            ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: names.get(x, "")))
        if len(self.gaps) <= most_gaps and len(self.gaps) < len(self.freq) / 2:
            for gap in self.gaps:
                ax.axvline(gap - 0.5, **gap_line)


def _per_channel(figure, table, choice, palette, ylabel, what, values_of, joined=False):
    """A plot per antenna of ``what`` of each channel and polarization.
    ``values_of(gain)`` gives it for the gains [channel, polarization] of
    channels without a gap, whose points are ``joined`` by a line or not."""
    channels, names = _Channels(choice.windows), table.polarizations
    # (a blank at each gap, so that no line crosses it)
    x = np.insert(channels.places.astype(float), channels.gaps, np.nan)
    few = len(channels.freq) <= 200
    style = (
        {"linewidth": 1 if few else 0.6, "marker": ".", "markersize": 5 if few else 2} if joined
        else {"linestyle": "", **_marks(len(channels.freq))}
    )
    # (a margin, so that no channel is cut at the frame)
    margin = 0.03 * np.ptp(channels.places) or channels.step / 2

    def plot(ax, antenna):
        gain = np.concatenate([w.gain[choice.solution, antenna] for w in choice.windows])
        values = np.concatenate([values_of(run) for run in np.split(gain, channels.gaps)])
        for column, colour in zip(values.T, COLOURS):
            ax.plot(x, np.insert(column, channels.gaps, np.nan), color=colour, **style)
        channels.number(ax, max(2, 7 - choice.grid), 10, color=palette["text_2"], linewidth=0.8)
        ax.set_xlim(channels.places[0] - margin, channels.places[-1] + margin)

        def reading(x, _y):
            channel = channels.nearest(x)
            blank = _blank(choice, antenna, channels.window[channel])
            return (
                f"{table.antenna_label(antenna)} · {channels.freq[channel]:.4f} MHz · "
                f"{_said(names, values[channel], blank, _unit(what))}"
            )

        ax.format_coord = reading
        return np.isfinite(values).any()

    _antenna_grid(figure, table, choice, palette, channels.name, ylabel, what, plot)


def per_antenna(figure, table, choice, palette):
    what = choice.what
    _per_channel(
        figure, table, choice, palette, _axis_name(what), what,
        lambda gain: amplitude_or_phase(gain, what),
    )
    _titled(figure, table, choice, f"{what} vs frequency", palette)


def unwrapped(figure, table, choice, palette):
    # (from gap to gap: the turns across one are not known)
    if _Channels(choice.windows).alone:
        raise NotShown("There are no channels next to each other to unwrap the phase along")
    _per_channel(
        figure, table, choice, palette, "Unwrapped phase (°)", "Phase",
        lambda gain: np.column_stack([unwrapped_phase(column) for column in gain.T]), joined=True,
    )
    _titled(figure, table, choice, "Unwrapped phase vs frequency", palette, marker=".")


# --------------------------------------------------- maps of antenna and channel


def _maps(figure, table, choice, palette, maps, names, label, unit="", extend="neither", **colours):
    """``maps`` ([antenna, channel]) side by side on one colour scale."""
    channels = _Channels(choice.windows)
    axes = figure.subplots(1, len(maps), sharex=True, sharey=True, squeeze=False)[0]
    for ax, name, values in zip(axes, names, maps):
        image = ax.imshow(
            values, aspect="auto", origin="lower",
            extent=(*channels.edges(), -0.5, len(table.antennas) - 0.5), **colours,
        )
        image.mouseover = False  # (the axes' own reading has its value)
        if len(maps) > 1:
            ax.set_title(name)

        def reading(x, y, name=name, values=values):
            antenna = min(max(round(y), 0), len(table.antennas) - 1)
            channel = channels.nearest(x)
            blank = _blank(choice, antenna, channels.window[channel])
            return (
                f"{table.antenna_label(antenna)} · {channels.freq[channel]:.4f} MHz · "
                f"{_said([name], values[antenna, channel, None], blank, unit)}"
            )

        ax.format_coord = reading
        channels.number(ax, 5, 40, color=palette["surface"], linewidth=2)
    _name_antennas(axes[0].yaxis, table)
    figure.supxlabel(channels.name, color=palette["text_3"], fontsize=FONT_SIZE)
    scale = figure.colorbar(image, ax=list(axes), label=label, extend=extend)
    scale.ax.format_coord = lambda _x, value: f"{value:.4g}{unit}"


def _gains(choice):
    """The gains of all the channels shown, [antenna, channel, polarization]."""
    return _solutions(choice, np.concatenate([w.gain[choice.solution] for w in choice.windows], axis=1))


def _dark(palette):
    return np.mean(to_rgb(palette["surface"])) < 0.5


def _phase_colours(palette):
    """Colours that meet at 180 and -180 degrees, with 0 far from the colour
    of the background, which is that of flagged channels (in the dark theme,
    where the card is nearly as dark as 180 degrees, they are holes in it)."""
    colours = colormaps["twilight_shifted"].with_extremes(bad=palette["canvas"]) if _dark(palette) else "twilight"
    return {"cmap": colours, "vmin": -180, "vmax": 180}


def waterfall(figure, table, choice, palette):
    values = amplitude_or_phase(_gains(choice), choice.what)
    colours = _phase_colours(palette) if choice.what == "Phase" else {"cmap": "viridis"}
    _maps(
        figure, table, choice, palette, np.moveaxis(values, 2, 0), table.polarizations,
        _axis_name(choice.what), _unit(choice.what), **colours,
    )
    _titled(figure, table, choice, f"Waterfall: {choice.what.lower()}", palette, marker=None)


def median_deviation(figure, table, choice, palette):
    values = median_difference(_gains(choice), choice.what)
    most = 3 * np.nanstd(values) or 1
    colours = colormaps["RdBu_r"]
    if not _dark(palette):
        # (their middle is white too: a flagged channel would look like one at the median)
        colours = colours.with_extremes(bad=palette["edge"])
    _maps(
        figure, table, choice, palette, np.moveaxis(values, 2, 0), table.polarizations,
        f"Δ {_axis_name(choice.what)} from median", _unit(choice.what),
        cmap=colours, vmin=-most, vmax=most,
    )
    _titled(
        figure, table, choice, f"Deviation from the median antenna: {choice.what.lower()}",
        palette, marker=None,
    )


def snr(figure, table, choice, palette):
    if any(w.snr is None for w in choice.windows):
        raise NotShown("This table has no SNR column")
    values = _solutions(choice, np.concatenate([w.snr[choice.solution] for w in choice.windows], axis=1))
    _maps(
        figure, table, choice, palette, np.moveaxis(values, 2, 0), table.polarizations,
        "SNR", extend="max", cmap="plasma", vmin=0, vmax=np.nanpercentile(values, 95) or 1,
    )
    _titled(figure, table, choice, "Signal to noise of the solutions", palette, marker=None)


def xy_difference(figure, table, choice, palette):
    if len(table.polarizations) == 1:
        raise NotShown("This table has one gain for X and Y: there is no phase between them")
    phase = xy_phase(_gains(choice))
    if not np.isfinite(phase).any():
        raise NotShown("X or Y is flagged in every channel: there is no phase between them")
    _maps(
        figure, table, choice, palette, [phase], ["X − Y"],
        "X − Y phase (°)", "°", **_phase_colours(palette),
    )
    _titled(figure, table, choice, "Phase of X relative to Y", palette, marker=None)


# ---------------------------------------------------------------- per antenna


def _polarization_offsets(names, width):
    """Where beside an antenna's place each polarization is drawn."""
    return [(p - (len(names) - 1) / 2) * width for p in range(len(names))]


def rms_per_antenna(figure, table, choice, palette):
    """The scatter of the amplitude over the channels, a bar per antenna."""
    if sum(len(w.freq) for w in choice.windows) == 1:
        raise NotShown("There is one channel: nothing to scatter over the channels")
    rms = _solutions(choice, amplitude_rms([w.gain[choice.solution] for w in choice.windows]))
    ax = figure.add_subplot()
    names, places = table.polarizations, np.arange(len(table.antennas))
    for values, offset, colour in zip(rms.T, _polarization_offsets(names, 0.4), COLOURS):
        ax.bar(places + offset, values, 0.36, color=colour)
    _name_antennas(ax.xaxis, table)
    ax.grid(axis="y", linewidth=0.5)
    ax.set_axisbelow(True)
    ax.set_ylabel("RMS of the amplitude about its mean")

    limit = np.nanmedian(rms) + 2 * np.nanstd(rms)
    top = 1.15 * max(limit, np.nanmax(rms))  # (above the limit there is room for its name)
    ax.set_ylim(0, top or 1)
    ax.axhline(limit, color=palette["text_3"], linestyle="--", linewidth=1)
    ax.annotate(
        f"Median + 2σ ({limit:.2g})", (1, limit), xycoords=("axes fraction", "data"),
        xytext=(-4, 3), textcoords="offset points", ha="right",
        fontsize=FONT_SIZE, color=palette["text_3"],
    )

    def reading(x, _y):
        antenna = min(max(round(x), 0), len(places) - 1)
        return f"{table.antenna_label(antenna)} · RMS {_said(names, rms[antenna], _blank(choice, antenna))}"

    ax.format_coord = reading
    _titled(figure, table, choice, "Scatter of the amplitude over the channels", palette, marker="s")


def gain_vs_antenna(figure, table, choice, palette):
    """The gains of one spectral window over the antennas: a point for each
    solution shown and channel."""
    window = choice.windows[0]
    gain = window.gain if choice.solution is None else window.gain[[choice.solution]]
    values = _solutions(choice, amplitude_or_phase(gain, choice.what))
    ax = figure.add_subplot()
    names, places = table.polarizations, np.arange(len(table.antennas))
    for p, (offset, colour) in enumerate(zip(_polarization_offsets(names, 0.3), COLOURS)):
        x = np.broadcast_to((places + offset)[:, None], values.shape[:3])
        ax.plot(x.ravel(), values[..., p].ravel(), "+", color=colour, markersize=6)
    _name_antennas(ax.xaxis, table)
    _not_too_close(ax, choice.what)
    ax.grid(axis="y", linewidth=0.5)
    ax.set_ylabel(_axis_name(choice.what))

    def reading(x, _y):
        antenna = min(max(round(x), 0), len(places) - 1)
        said = _said(names, values[:, antenna], _blank(choice, antenna), _unit(choice.what))
        return f"{table.antenna_label(antenna)} · {said}"

    ax.format_coord = reading
    title = f"Selfcal gains: {choice.what.lower()} vs antenna"
    if choice.solution is None and len(table.times) > 1:
        title += f" · {len(table.times):,} solutions"
    if len(window.freq) > 1:
        title += f" · {len(window.freq):,} channels"
    _titled(figure, table, choice, title, palette)


def gain_vs_time(figure, table, choice, palette):
    """The gains of one spectral window over time, a plot per antenna, with a
    point for each channel."""
    window, choice = choice.windows[0], replace(choice, solution=None)
    solutions = np.flatnonzero(np.isfinite(window.time))
    if len(solutions) < 2:
        this = "spectral window" if len(table.windows) > 1 else "table"
        raise NotShown(f"This {this} has one solution: there is nothing to follow over time")
    times, names = window.time[solutions], table.polarizations
    places = date2num(utc(times))

    def plot(ax, antenna):
        values = amplitude_or_phase(window.gain[solutions, antenna], choice.what)
        # (one line for all the channels: thousands of lines take minutes)
        x = np.broadcast_to(places[:, None], values.shape[:2]).ravel()
        for p, colour in zip(range(len(names)), COLOURS):
            ax.plot(x, values[..., p].ravel(), linestyle="", color=colour, **_marks(x.size))

        def reading(x, _y):
            nearest = np.abs(places - x).argmin()
            there = np.abs(times - times[nearest]) <= SAME_TIME  # (several, if some were appended)
            blank = _blank(replace(choice, solution=solutions[there]), antenna)
            return (
                f"{table.antenna_label(antenna)} · {table.time_label(solutions[nearest])} UTC · "
                f"{_said(names, values[there], blank, _unit(choice.what))}"
            )

        ax.format_coord = reading
        return np.isfinite(values).any()

    axes = _antenna_grid(
        figure, table, choice, palette, "Time (UTC)", _axis_name(choice.what), choice.what, plot
    )
    # (all the times, also those with every solution flagged)
    margin = 0.03 * (places[-1] - places[0])
    axes[0, 0].set_xlim(places[0] - margin, places[-1] + margin)
    locator = _TimeLocator()
    axes[0, 0].xaxis.set_major_locator(locator)
    axes[0, 0].xaxis.set_major_formatter(FuncFormatter(locator.text))
    _titled(figure, table, choice, f"Selfcal gains: {choice.what.lower()} vs time", palette)


# ----------------------------------------------------------------- crossphase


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
    ax.legend(fontsize=FONT_SIZE)

    def reading(x, _y):
        channel = np.nanargmin(np.abs(freq - x))
        said = f"{phase[channel]:.4g}°" if np.isfinite(phase[channel]) else "no value"
        if result["flagged"][channel]:
            said += " (flagged)"
        elif not used[channel]:
            said += " (not in the fit)"
        return f"{freq[channel]:.4f} MHz · {said}"

    ax.format_coord = reading
    figure.suptitle("Crossphase vs frequency")
