"""
The X-ray curve of a day, large: a window beside Solar activity.
"""

import numpy as np
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.dates import date2num, num2date
from matplotlib.figure import Figure

from ..pipeline.spectra_common import standing_alone, value_text
from ..pipeline.spectra_figures import name_times
from ..processing.figure_names import is_low, names_over
from ..ui.plot_moves import PlotMoves
from ..ui.plot_theme import follow_theme, style_figure
from ..ui.plot_window import PlotWindow
from ..ui.styles import FONT_CAPTION, themed
from .day_events import flare_class
from .large_view import OwnWindow

# The channels of GOES: the column of the table, the colour, the name
CHANNELS = (("xrsa", "#1f77b4", "0.5–4 Å"), ("xrsb", "#d62728", "1–8 Å"))
CLASSES = {"A": 1e-8, "B": 1e-7, "C": 1e-6, "M": 1e-5, "X": 1e-4}  # of flares, and the flux where each begins
LEVEL = "a class of flares"  # the gid of the line where it begins, and of its letter


class XRayCurve(OwnWindow, PlotWindow):
    """The flux in the ``table`` of a ``day``, as GOES measured it; ``note`` says what
    its values are ("1-minute averages, SWPC")."""

    figure_tip = "the part in view, for a paper, a slide or the web"
    edits = True

    def __init__(self, table, day, note=""):
        super().__init__(None, "activity_xrays", f"X-ray curve, {day:%Y-%m-%d}", size=(1200, 640))
        self._day, self._note = day, note
        self._times = date2num(table.index.values)
        self._channels = []  # those of CHANNELS that the table has: (colour, name, flux)
        for column, colour, name in CHANNELS:  # (not the quality flags beside them)
            if column in table.columns:
                flux = table[column].to_numpy(dtype=float)
                self._channels.append((colour, name, np.where(flux > 0, flux, np.nan)))  # nothing measured: a gap in the line
        self.set_subject(f"X-ray curve · {day:%Y-%m-%d}")
        figure = Figure(figsize=(12, 6), tight_layout=True)
        self._draw(figure)
        canvas = FigureCanvasQTAgg(figure)
        self.set_plot(canvas, PlotMoves(canvas))
        self.read_figure()
        self.moves.begin()
        themed(self, lambda palette: self.moves.recolour(lambda: _colour_classes(figure, palette)))
        follow_theme(self, figure, canvas)

    def _draw(self, figure):
        ax = figure.add_subplot()
        for colour, name, flux in self._channels:
            ax.plot(self._times, flux, color=colour, label=name, linewidth=1.0)
            alone = standing_alone(np.isfinite(flux))
            if len(alone):
                ax.plot(self._times[alone], flux[alone], "o", color=colour, markersize=3)
        ax.set_yscale("log")
        ax.set_ylim(1e-9, 1e-2)  # X100
        letters = []
        for letter, level in CLASSES.items():
            ax.axhline(y=level, linestyle="--", alpha=0.5, linewidth=0.8, gid=LEVEL)
            letters.append(ax.text(
                1.0, level, f" {letter}", transform=ax.get_yaxis_transform(),  # at the edge, wherever a zoom goes
                va="center", ha="left", fontsize=9, gid=LEVEL,
            ))
        ax.callbacks.connect("ylim_changed", lambda ax: _show_inside(ax, letters))
        ax.legend(loc="upper right")
        ax.grid(True, alpha=0.3, which="both")
        begin = date2num(self._day)
        ax.set_xlim(begin, begin + 1)
        ax.xaxis_date()  # (the form for its limits asks for times)
        name_times(ax)
        ax.set_ylabel("Flux (W/m²)")
        ax.set_title(" · ".join(filter(None, ("GOES X-ray flux", self._note))), wrap=True)

    def words_at(self, _ax, x, _y):
        """The flux at the time under the pointer, and the class of a flare with it."""
        times = self._times
        at = min(max(int(np.searchsorted(times, x)), 1), len(times) - 1) if len(times) > 1 else 0
        at -= at > 0 and x - times[at - 1] < times[at] - x
        apart = float(np.median(np.diff(times))) if len(times) > 1 else 1 / 1440  # (a minute's, as a rule)
        if not len(times) or abs(times[at] - x) > 2 * apart:  # (nothing is known of so far from the next)
            return [("", f"{num2date(x):%H:%M}", "UTC"), ("Flux", "no data")]
        words = [("", f"{num2date(times[at] + 1e-9):%H:%M{':%S' * (apart < 0.99 / 1440)}}", "UTC")]
        for _colour, name, flux in reversed(self._channels):  # (that which flares are classed by first)
            known = np.isfinite(flux[at])
            words.append((name, value_text(flux[at], 3), "W/m²") if known else (name, "no data"))
            if known and name == CHANNELS[1][2]:
                words.append(("Class", flare_class(flux[at])))
        return words

    def save_figure(self):
        from ..dialogs.figure_window import OfPlot, save_plot  # (it writes PDF: a quarter of a second to load)

        what = " · ".join(filter(None, (f"X-ray curve · {self._day:%Y-%m-%d}", self._note)))
        save_plot(self, OfPlot(what, self.canvas.figure, self._draw_for_file), f"GOES_X-rays_{self._day:%Y%m%d}")

    def _draw_for_file(self, figure, palette):
        self._draw(figure)
        _colour_classes(figure, palette)
        style_figure(figure, palette)
        self.moves.repeat_on(figure)
        if is_low(figure, FONT_CAPTION):  # (in the plot the names of the channels would lie over the largest flares)
            figure.axes[0].get_legend().remove()
            figure.set_layout_engine("constrained")
            names_over(figure, fontsize=FONT_CAPTION, labelcolor=palette["text_2"])


def _colour_classes(figure, palette):
    """The lines and letters of the classes, and the grid, in the colours of ``palette``."""
    for artist in figure.findobj(lambda artist: artist.get_gid() == LEVEL):
        artist.set_color(palette["text_3"])
    figure.axes[0].tick_params(which="both", grid_color=palette["line"])


def _show_inside(ax, letters):
    """The letter of each class, while the line it begins at is in view."""
    low, high = ax.get_ylim()
    for letter in letters:
        letter.set_visible(low <= letter.get_position()[1] <= high)
