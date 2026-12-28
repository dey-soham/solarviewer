"""
The spectrum as its file has it, beside it as it is cleaned: a window of the
dynamic spectrum viewer.
"""

import os

import numpy.ma as ma
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QShortcut

from ..ui.busy import busy
from ..ui.errors import show_error
from ..ui.messages import toast
from ..ui.plot_theme import figure_toolbar, follow_theme
from ..ui.styles import SPACE_L, themed
from ..ui.work_window import ViewWindow
from .spectra_common import write_replacing
from .spectra_figures import write_pair

NAME = "Compare with the original"
OURS = ("configure_subplots", "edit_parameters", "save_figure")  # of Matplotlib's tools: what this window does itself


class ComparisonWindow(ViewWindow):
    """``parts``: for each of the two what stands over it, its data, the limits of
    its colours, and what they are. Moved and zoomed, they stay together."""

    def __init__(self, viewer, picture, parts):
        self._file = os.path.basename(viewer.current_filename)
        super().__init__(f"{self._file} — {NAME}", "spectrum_comparison", size=(1120, 560))
        self._viewer, self._picture, self._parts = viewer, picture, parts
        self.set_subject(self._file)
        figure = Figure(figsize=(12, 5), layout="constrained")
        axes = figure.subplots(1, 2, sharex=True, sharey=True)
        for ax, (title, data, (low, high), name) in zip(axes, parts):
            ax.set_title(title)
            image = picture.draw(ax, ma.masked_invalid(data), picture.norm(low, high))
            picture.colorbar(figure, image, ax, name)
        picture.label(axes)
        canvas = FigureCanvasQTAgg(figure)
        canvas.setContentsMargins(0, 0, SPACE_L, 0)
        tools = figure_toolbar(canvas, self, coordinates=False)
        for called in OURS:
            tools.removeAction(tools._actions[called])
        self.add_step(tools)
        save = self.add_step("Save figure…", self.save_figure, main=True)
        save.setToolTip("Both, over the times and frequencies in view, as PNG, PDF or SVG")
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
        """The two on white, as they are in view."""
        path = self._viewer._ask_save_path(
            self, "Save figure", "_comparison.png",
            "PNG (*.png);;PDF (*.pdf);;SVG (*.svg);;JPEG (*.jpg)", (".png", ".pdf", ".svg", ".jpg", ".jpeg"),
        )
        if not path:
            return
        view = self._axes[0].get_xlim(), self._axes[0].get_ylim()
        try:
            with busy(f"Saving {os.path.basename(path)}…", self):
                write_replacing(
                    path, lambda part: write_pair(part, self._picture, self._parts, view, self._file), lambda: False
                )
        except Exception as e:
            show_error(self, "Could not save the figure", f"Nothing was written to {path}.", e)
            return
        toast(self, "Figure saved", path=path)
