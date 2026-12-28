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
from ..ui.plot_theme import figure_toolbar, follow_theme
from ..ui.styles import SPACE_L, themed
from ..ui.work_window import ViewWindow
from .spectra_figures import in_view

NAME = "Compare with the original"
OURS = ("configure_subplots", "edit_parameters", "save_figure")  # of Matplotlib's tools: what this window does itself


class ComparisonWindow(ViewWindow):
    """``pair``: for each of the two what stands over it, its parts (see
    spectra_figures.SpectrumPicture), the limits of its colours, and what they are.
    Moved and zoomed, they stay together."""

    def __init__(self, viewer, picture, pair):
        self._file = os.path.basename(viewer.current_filename)
        super().__init__(f"{self._file} — {NAME}", "spectrum_comparison", size=(1120, 560))
        self._viewer, self._picture, self._pair = viewer, picture, pair
        self.set_subject(self._file)
        figure = Figure(figsize=(12, 5), layout="constrained")
        axes = figure.subplots(1, 2, sharex=True, sharey=True)
        for ax, (title, parts, limits, name) in zip(axes, pair):
            ax.set_title(title)
            image = picture.draw(ax, parts, picture.norm(*limits), whole=True)
            picture.colorbar(figure, image, ax, name)
        picture.label(axes)
        canvas = FigureCanvasQTAgg(figure)
        canvas.setContentsMargins(0, 0, SPACE_L, 0)
        tools = figure_toolbar(canvas, self, coordinates=False)
        for called in OURS:
            tools.removeAction(tools._actions[called])
        self.add_step(tools)
        save = self.add_step("Save figure…", self.save_figure, main=True)
        save.setToolTip("Both, over the times and frequencies in view, for a paper, a slide or the web")
        self._canvas = canvas
        self.set_view(canvas)
        QShortcut(QKeySequence("Esc"), self, self.close)
        self._axes = axes
        follow_theme(self, figure, canvas)
        themed(self, self._ground)

    def _ground(self, _palette):
        """What is hidden is as dark, or as light, as the spectrum is in the viewer."""
        for ax in self._axes:
            ax.set_facecolor(self._viewer.canvas.ground())

    def save_figure(self):
        """The two as they are in view: a window asks how they are to look."""
        from ..dialogs.figure_window import save_plot
        from .spectra_save_figure import OfComparison

        picture = self._picture.seen_on(self._axes[0])
        with busy("Drawing the figure…", self):
            pair = [(title, in_view(parts, picture.view), *colours) for title, parts, *colours in self._pair]
        what = f"{self._file} · {' and '.join(title.lower() for title, *_ in pair)}"
        subject = OfComparison(what, f"Dynamic spectrum · {self._file}", self._canvas, picture, pair)
        save_plot(self, subject, self._viewer.path_to_save("_comparison"))
