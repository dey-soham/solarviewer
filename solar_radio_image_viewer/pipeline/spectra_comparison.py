"""
The spectrum as its file has it, beside it as it is cleaned: a window of the
dynamic spectrum viewer.
"""

import os

from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QShortcut

from ..ui.busy import busy
from ..ui.plot_moves import PlotMoves
from ..ui.plot_theme import follow_theme
from ..ui.plot_window import PlotWindow
from ..ui.styles import SPACE_L, themed
from .spectra_common import unit_in, value_text
from .spectra_figures import in_view, value_at
from .spectrum_canvas import sample_labels

NAME = "Compare with the original"


class ComparisonWindow(PlotWindow):
    """``pair``: for each of the two what stands over it, its parts (see
    spectra_figures.SpectrumPicture), the limits of its colours, and what they are.
    Moved and zoomed, they stay together."""

    figure_tip = "both, over the times and frequencies in view, for a paper, a slide or the web"

    def __init__(self, viewer, picture, pair):
        self._file, self._stem = os.path.basename(viewer.current_filename), viewer._shown_stem()
        super().__init__(f"{self._file} — {NAME}", "spectrum_comparison", size=(1120, 560))
        self._viewer, self._picture, self._pair = viewer, picture, pair
        self._times, self._freqs = viewer.canvas._time_axis, viewer.canvas._freq_axis  # (it may open another file)
        self.set_subject(self._file)
        figure = Figure(figsize=(12, 5), layout="constrained")
        axes = figure.subplots(1, 2, sharex=True, sharey=True)
        for ax, (title, parts, limits, name) in zip(axes, pair):
            ax.set_title(title)
            image = picture.draw(ax, parts, picture.norm(*limits), whole=True)
            picture.colorbar(figure, image, ax, name).ax.set_navigate(False)
        picture.label(axes)
        canvas = FigureCanvasQTAgg(figure)
        canvas.setContentsMargins(0, 0, SPACE_L, 0)
        self.set_plot(canvas, PlotMoves(canvas, together=True))
        self.read_figure()
        QShortcut(QKeySequence("Esc"), self, self.close)
        self._axes = axes
        follow_theme(self, figure, canvas)
        themed(self, self._ground)
        self.moves.begin()

    def _ground(self, _palette):
        """What is hidden is as dark, or as light, as the spectrum is in the viewer."""
        for ax in self._axes:
            ax.set_facecolor(self._viewer.canvas.ground())

    def words_at(self, _ax, x, y):
        """Both values there, whichever of the two the pointer is on."""
        x = self._picture.along(x)
        ti, fi = (layout.index(at) for layout, at in zip(self._picture.layouts, (x, y)))
        if ti is None or fi is None:
            return ()
        when, frequency = sample_labels(self._times, self._freqs, ti, fi)
        values = (
            (title.split(",")[0], value_at(parts, x, y), unit_in(name)) for title, parts, _limits, name in self._pair
        )
        return [
            ("", when, "UTC" if self._times is not None else ""),
            ("", *(frequency.split(" ") if self._freqs is not None else [frequency])),
            *((name, value_text(value), unit) if value == value else (name, "no data") for name, value, unit in values),
        ]

    def save_figure(self):
        """The two as they are in view: a window asks how they are to look."""
        from ..dialogs.figure_window import save_plot
        from .spectra_save_figure import OfComparison

        picture = self._picture.seen_on(self._axes[0])
        with busy("Drawing the figure…", self):
            pair = [(title, in_view(parts, picture.view), *colours) for title, parts, *colours in self._pair]
        what = f"{self._file} · {' and '.join(title.lower() for title, *_ in pair)}"
        subject = OfComparison(self.canvas, what, f"Dynamic spectrum · {self._file}", picture, pair)
        save_plot(self, subject, self._viewer.path_to_save("_comparison", self._stem))
