"""
The colours of what leaves the program: figures and copies, the Python scripts
that draw them, the saved stack of radio spectra, the marks on pictures saved
from Helioviewer. They are those of SolarViewer 1.4, and they stay whatever the
windows look like (ui/styles.py has their colours): a figure drawn for a paper
today stands beside one of last year.

No Qt here, so that a script or a worker process can draw with them.
"""

from contextlib import contextmanager

import matplotlib

from .plot_style import font_params

# By the names of the tokens of the windows, as far as something is painted both
# on a window and into a file: it takes the one or the other. ``border`` and
# ``plot_…`` are of figures alone.
LIGHT = {
    "window": "#f6f7fb",
    "surface": "#ffffff",
    "line": "#d7d8de",
    "text": "#1d1f2b",
    "text_2": "#4a4e5e",
    "text_3": "#676a7c",
    "accent_text": "#5d5294",
    "curve": "#5d5294",
    "success": "#117b38",
    "warning": "#a15904",
    "error": "#d02222",
    "border": "#d6d7d9",
    "plot_bg": "#ffffff",
    "plot_text": "#1d1f2b",
    "plot_grid": "#d7d8de",
}
DARK = {
    "window": "#161826",
    "surface": "#161826",
    "line": "#3f424d",
    "text": "#cfd3e5",
    "text_2": "#b2b6ca",
    "text_3": "#9497a6",
    "accent_text": "#9b8fdc",
    "curve": "#9b8fdc",
    "success": "#4ade80",
    "warning": "#fbbf24",
    "error": "#f87171",
    "border": "#383a47",
    "plot_bg": "#161826",
    "plot_text": "#e9e9ed",
    "plot_grid": "#3f424d",
}
MARKS_TEXT = 8  # points: how large the marks on a picture from Helioviewer are written


def figure_palette(dark):
    """The colours of a file with the ``dark`` look, or of one for paper."""
    return DARK if dark else LIGHT


def figure_params(dark):
    """Matplotlib's settings (rcParams) for a figure of that look."""
    colours = figure_palette(dark)
    ground, ink = colours["plot_bg"], colours["plot_text"]
    return {
        **font_params(),
        "figure.facecolor": ground,
        "figure.edgecolor": colours["border"],
        "axes.facecolor": ground,
        "axes.edgecolor": ink,
        "axes.labelcolor": ink,
        "xtick.color": ink,
        "ytick.color": ink,
        "grid.color": colours["plot_grid"],
        "text.color": ink,
        "legend.facecolor": ground,
        "legend.edgecolor": colours["border"],
        "axes.linewidth": 1.4,
        "font.size": 12,
    }


@contextmanager
def look(dark):
    """Those settings while a figure with the ``dark`` look, or one for paper, is
    drawn and written, whichever theme the application is in."""
    with matplotlib.rc_context(figure_params(dark)):
        yield


def colour_figure(figure, dark):
    """The same for a ``figure`` that is drawn already. Matplotlib's settings
    are the whole process's: a worker's thread cannot set them for its own."""
    colours = figure_palette(dark)
    figure.set_facecolor(colours["plot_bg"])
    for ax in figure.axes:
        ax.set_facecolor(colours["plot_bg"])
        ax.tick_params(which="both", colors=colours["plot_text"])
        for text in (ax.title, ax.xaxis.label, ax.yaxis.label):
            text.set_color(colours["plot_text"])
        for spine in ax.spines.values():
            spine.set_edgecolor(colours["plot_text"])
