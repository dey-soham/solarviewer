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
from dataclasses import dataclass

import numpy as np
from matplotlib.dates import AutoDateFormatter, AutoDateLocator, date2num
from matplotlib.colors import to_rgb
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter, Locator, MaxNLocator

from .caltables import (
    NotShown,
    amplitude_or_phase,
    amplitude_rms,
    median_difference,
    unwrapped_phase,
    utc,
    xy_phase,
)

COLOURS = ("#1f77b4", "#ff7f0e")  # of the first and the second polarization
FONT_SIZE = 9  # (that of ui.plot_theme)
NOTE_SIZE = 8
DENSE = 800  # points in a plot, from which on they are small dots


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
        name = NOTE_SIZE * self.axis.figure.dpi / 72 * 1.35  # (the height of a line, px)
        room = max(1, (box.width if self.axis.axis_name == "x" else box.height) / name)
        step = next(
            s * 10**p for p in range(9) for s in (1, 2, 5) if (last - first + 1) / (s * 10**p) <= room
        )
        return np.arange(-(-first // step) * step, last + 1, step)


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
        title += f" · {table.time_label(choice.solution)} UTC"
    names = table.polarizations
    if len(names) == 1:
        title += " · one gain for X and Y"
    elif marker:
        figure.legend(
            [Line2D([], [], color=colour, marker=marker, linestyle="") for colour in COLOURS],
            names, loc="upper right", ncols=2, frameon=False, fontsize=NOTE_SIZE,
            labelcolor=palette["plot_text"], handletextpad=0.1, columnspacing=1.2,
            borderpad=0.2, borderaxespad=0.4,
        )
    figure.suptitle(title)


def _blank(choice, antenna, window=None):
    """What to call it when ``antenna`` has no gain in ``window`` (None: in
    all those shown): it is flagged, or the table has no solution for it."""
    which = slice(None) if choice.solution is None else choice.solution
    windows = choice.windows if window is None else [window]
    return "flagged" if any(w.solved[which, antenna].any() for w in windows) else "no solution"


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
    ax.yaxis.get_offset_text().set_fontsize(NOTE_SIZE)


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
    axes = figure.subplots(size, size, sharex=True, squeeze=False)
    for place, ax in enumerate(axes.flat):
        antenna = choice.page * size**2 + place
        if antenna >= count:
            ax.set_visible(False)
            continue
        ax.set_title(table.antenna_label(antenna))
        ax.grid(linewidth=0.5)
        ax.yaxis.set_major_locator(MaxNLocator(nbins=max(3, 7 - size)))
        if plot(ax, antenna):
            _not_too_close(ax, what)
        else:
            ax.set_yticks([])
            ax.text(
                0.5, 0.5, "All flagged" if _blank(choice, antenna) == "flagged" else "No solutions",
                transform=ax.transAxes, ha="center", va="center",
                fontsize=NOTE_SIZE, color=palette["text_secondary"],
                backgroundcolor=palette["plot_bg"],  # (over the line between two windows)
            )
        if antenna + size >= count:  # (the lowest plot of its column)
            ax.tick_params(labelbottom=True)
    names = {"color": palette["text_secondary"], "fontsize": FONT_SIZE}
    figure.supxlabel(xlabel, **names)
    figure.supylabel(ylabel, **names)
    return axes


# ------------------------------------------------------------ over frequency


class _Channels:
    """Where the channels are along an x axis. Evenly spaced ones are at
    their frequencies. Others (spectral windows apart, or gaps) stand side by
    side, evenly, numbered with their frequencies: true to scale, windows far
    apart would each be a sliver."""

    def __init__(self, windows):
        self.freq = np.concatenate([w.freq for w in windows])
        self.window = [w for w in windows for _ in w.freq]  # (of each channel)
        self.gaps = []  # the channels that do not follow on the one before
        start, step = 0, None
        for window in windows:
            steps = np.diff(window.freq)
            own = np.median(steps) if len(steps) else step or 0
            if start and not (step and np.isclose(own, step, rtol=0.1)
                              and np.isclose(window.freq[0] - self.freq[start - 1], step, rtol=0.1)):
                self.gaps.append(start)
            self.gaps.extend(start + 1 + np.flatnonzero(~np.isclose(steps, own, rtol=0.1)))
            start, step = start + len(window.freq), own
        self.step = 1
        self.places = np.arange(len(self.freq))
        self.even = not self.gaps and step > 0
        if self.even:
            self.step, self.places = step, self.freq
        self.name = "Frequency (MHz)" + (", channels side by side" if self.gaps else "")

    def edges(self):
        return self.places[0] - self.step / 2, self.places[-1] + self.step / 2

    def nearest(self, x):
        return np.abs(self.places - x).argmin()

    def number(self, ax, most, most_gaps, **gap_line):
        """The frequencies along ``ax``, at up to ``most`` places, and a line
        ``gap_line`` at each gap, unless there are more than ``most_gaps``."""
        ax.xaxis.set_major_locator(MaxNLocator(nbins=most, integer=not self.even))
        if self.even:
            ax.xaxis.get_major_formatter().set_useOffset(False)
        else:
            count = len(self.freq)
            ax.xaxis.set_major_formatter(
                FuncFormatter(lambda x, _: f"{self.freq[int(x)]:.6g}" if 0 <= x < count else "")
            )
        for gap in self.gaps if len(self.gaps) <= most_gaps else ():
            ax.axvline(gap - 0.5, **gap_line)


def _per_channel(figure, table, choice, palette, ylabel, what, values_of, joined=False):
    """A plot per antenna of ``what`` of each channel and polarization.
    ``values_of(gain)`` gives it for the gains [channel, polarization] of one
    spectral window, whose points are ``joined`` by a line or not."""
    channels, names = _Channels(choice.windows), table.polarizations
    # (a blank between two windows, so that no line joins them)
    after = np.cumsum([len(w.freq) for w in choice.windows])[:-1]
    x = np.insert(channels.places.astype(float), after, np.nan)
    few = len(channels.freq) <= 200
    style = (
        {"linewidth": 1 if few else 0.6, "marker": ".", "markersize": 5 if few else 2} if joined
        else {"linestyle": "", **_marks(len(channels.freq))}
    )
    # (a margin, so that no channel is cut at the frame)
    margin = 0.03 * np.ptp(channels.places) or 1

    def plot(ax, antenna):
        values = np.concatenate([values_of(w.gain[choice.solution, antenna]) for w in choice.windows])
        for column, colour in zip(values.T, COLOURS):
            ax.plot(x, np.insert(column, after, np.nan), color=colour, **style)
        channels.number(ax, max(2, 7 - choice.grid), 10, color=palette["text_dim"], linewidth=0.8)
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
    # (each spectral window by itself: the turns between two are not known)
    _per_channel(
        figure, table, choice, palette, "Unwrapped phase (°)", "Phase",
        lambda gain: np.column_stack([unwrapped_phase(column) for column in gain.T]), joined=True,
    )
    _titled(figure, table, choice, "Unwrapped phase vs frequency", palette)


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
        channels.number(ax, 5, 40, color=palette["plot_bg"], linewidth=2)
    _name_antennas(axes[0].yaxis, table)
    figure.supxlabel(channels.name, color=palette["text_secondary"], fontsize=FONT_SIZE)
    figure.colorbar(image, ax=list(axes), label=label, extend=extend)


def _gains(choice):
    """The gains of all the channels shown, [antenna, channel, polarization]."""
    return np.concatenate([w.gain[choice.solution] for w in choice.windows], axis=1)


def _phase_colours(palette):
    """Colours that meet at 180 and -180 degrees, with 0 far from the colour
    of the background, which is that of flagged channels."""
    dark = np.mean(to_rgb(palette["plot_bg"])) < 0.5
    return {"cmap": "twilight_shifted" if dark else "twilight", "vmin": -180, "vmax": 180}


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
    _maps(
        figure, table, choice, palette, np.moveaxis(values, 2, 0), table.polarizations,
        f"Δ {_axis_name(choice.what)} from median", _unit(choice.what),
        cmap="RdBu_r", vmin=-most, vmax=most,
    )
    _titled(
        figure, table, choice, f"Deviation from the median antenna: {choice.what.lower()}",
        palette, marker=None,
    )


def snr(figure, table, choice, palette):
    if any(w.snr is None for w in choice.windows):
        raise NotShown("This table has no SNR column")
    values = np.concatenate([w.snr[choice.solution] for w in choice.windows], axis=1)
    if not np.isfinite(values).any():
        raise NotShown("All solutions are flagged")
    _maps(
        figure, table, choice, palette, np.moveaxis(values, 2, 0), table.polarizations,
        "SNR", extend="max", cmap="plasma", vmin=0, vmax=np.nanpercentile(values, 95) or 1,
    )
    _titled(figure, table, choice, "Signal to noise of the solutions", palette, marker=None)


def xy_difference(figure, table, choice, palette):
    if len(table.polarizations) == 1:
        raise NotShown("This table has one gain for X and Y: there is no phase between them")
    _maps(
        figure, table, choice, palette, [xy_phase(_gains(choice))], ["X − Y"],
        "X − Y phase (°)", "°", **_phase_colours(palette),
    )
    _titled(figure, table, choice, "Phase of X relative to Y", palette, marker=None)


# ---------------------------------------------------------------- per antenna


def _polarization_offsets(names, width):
    """Where beside an antenna's place each polarization is drawn."""
    return [(p - (len(names) - 1) / 2) * width for p in range(len(names))]


def rms_per_antenna(figure, table, choice, palette):
    """The scatter of the amplitude over the channels, a bar per antenna."""
    rms = amplitude_rms([w.gain[choice.solution] for w in choice.windows])
    if not np.isfinite(rms).any():
        raise NotShown("All solutions are flagged")
    ax = figure.add_subplot()
    names, places = table.polarizations, np.arange(len(table.antennas))
    for values, offset, colour in zip(rms.T, _polarization_offsets(names, 0.4), COLOURS):
        ax.bar(places + offset, values, 0.36, color=colour)
    _name_antennas(ax.xaxis, table)
    ax.grid(axis="y", linewidth=0.5)
    ax.set_axisbelow(True)
    ax.set_ylabel("RMS of the amplitude about its mean")

    limit = np.nanmedian(rms) + 2 * np.nanstd(rms)
    ax.axhline(limit, color=palette["text_secondary"], linestyle="--", linewidth=1)
    ax.annotate(
        f"Median + 2σ ({limit:.2g})", (1, limit), xycoords=("axes fraction", "data"),
        xytext=(-4, 3), textcoords="offset points", ha="right",
        fontsize=NOTE_SIZE, color=palette["text_secondary"],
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
    values = amplitude_or_phase(gain, choice.what)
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
        title += f" · {len(table.times)} solutions"
    if len(window.freq) > 1:
        title += f" · {len(window.freq)} channels"
    _titled(figure, table, choice, title, palette)


def gain_vs_time(figure, table, choice, palette):
    """The gains of one spectral window over time, a plot per antenna, with a
    point for each channel."""
    if len(table.times) < 2:
        raise NotShown("This table has one solution: there is nothing to follow over time")
    window = choice.windows[0]
    there = np.isfinite(window.time)
    moments = utc(window.time[there])
    names = table.polarizations

    def plot(ax, antenna):
        values = amplitude_or_phase(window.gain[there, antenna], choice.what)
        for p, colour in zip(range(len(names)), COLOURS):
            ax.plot(moments, values[..., p], linestyle="", color=colour, **_marks(values[..., p].size))

        def reading(x, _y):
            solution = np.abs(date2num(moments) - x).argmin()
            return (
                f"{table.antenna_label(antenna)} · {str(moments[solution])[11:23]} UTC · "
                f"{_said(names, values[solution], _blank(choice, antenna), _unit(choice.what))}"
            )

        ax.format_coord = reading
        return np.isfinite(values).any()

    axes = _antenna_grid(
        figure, table, choice, palette, "Time (UTC)", _axis_name(choice.what), choice.what, plot
    )
    locator = AutoDateLocator(maxticks=max(3, 8 - choice.grid))
    formatter = AutoDateFormatter(locator)
    # (hours and minutes without the day, which stands over the plot)
    formatter.scaled[1 / 24] = formatter.scaled[1 / (24 * 60)] = "%H:%M"
    axes[0, 0].xaxis.set_major_locator(locator)
    axes[0, 0].xaxis.set_major_formatter(formatter)
    _titled(figure, table, choice, f"Selfcal gains: {choice.what.lower()} vs time", palette)


# ----------------------------------------------------------------- crossphase


def crossphase(figure, result, palette):
    """A crossphase file (as ``caltables.read_crossphase`` gives it) and its
    fit. The channels left out of the fit are drawn muted."""
    freq, phase, used, fitted = (result[key] for key in ("freq", "phase", "used", "fitted"))
    ax = figure.add_subplot()
    ax.plot(freq[used], phase[used], "+", color=COLOURS[0], label="Data")
    if not used.all():
        ax.plot(freq[~used], phase[~used], "+", color=palette["text_dim"], label="Not in the fit")
    ax.plot(freq[used], fitted, "-", color=COLOURS[1], label=f"Fit ($R^2 = {result['r_squared']:.3f}$)")
    spread = 3 * result["std_residuals"]
    ax.fill_between(
        freq[used], fitted - spread, fitted + spread,
        color=palette["text_secondary"], alpha=0.3, linewidth=0, label=r"Fit error ($3\sigma$)",
    )
    ax.set_xlabel("Frequency (MHz)")
    ax.set_ylabel("Crossphase (°)")
    ax.xaxis.get_major_formatter().set_useOffset(False)
    ax.grid(linewidth=0.5)
    ax.legend(fontsize=NOTE_SIZE)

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
