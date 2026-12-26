"""
The histogram of the pixels in a region, and the distributions that can be
compared with it.
"""

import numpy as np
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from PyQt5 import sip
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QSpinBox

from ..dialogs.form import canvas_ground, readable_number, stat_row
from ..ui.busy import busy
from ..ui.geometry import fit_to_screen
from ..ui.plot_theme import FONT_SIZE, style_figure
from ..ui.styles import SPACE_M, set_hand_cursor, theme_manager, themed
from ..ui.widgets import button_bar, dialog_layout

# The histogram is drawn again this long after the last change of its bins
SETTLE_MS = 150
# The most points the Poisson curve is worked out at
POISSON_POINTS = 2000


def _gaussian(x, peak, mean, sigma):
    return peak * np.exp(-((x - mean) ** 2) / (2 * sigma**2))


def _reduced_chi_squared(counts, expected, parameters):
    """Of the bars that have pixels, each with the error of its count."""
    filled = counts > 0
    freedom = np.count_nonzero(filled) - parameters
    if freedom <= 0:
        return np.nan
    return np.sum((counts[filled] - expected[filled]) ** 2 / counts[filled]) / freedom


class RegionHistogram(QDialog):
    """The histogram of ``values``, a region's pixels without the blank
    ones, which are ``quantity`` ("Flux") in ``unit``. ``title`` says of
    what image and where: the window stays while others are opened."""

    def __init__(self, parent, values, quantity, unit, title):
        super().__init__(parent)
        self.values = values
        self.title = title
        self.mean, self.std = np.mean(values), np.std(values)
        self.name = f"{quantity} ({unit})" if unit else quantity
        self.unit = f" {unit}" if unit else ""
        self.setWindowTitle("Region histogram")
        self.setAttribute(Qt.WA_DeleteOnClose)
        set_hand_cursor(self)
        fit_to_screen(self, 800, 600)
        layout = dialog_layout(self)

        # (constrained: the labels stay in the figure at any window size)
        self.figure = Figure(figsize=(8, 5), layout="constrained")
        self.canvas = FigureCanvas(self.figure)
        canvas_ground(self.canvas)
        self.canvas.setMinimumSize(400, 220)
        layout.addWidget(self.canvas, stretch=1)

        row = QHBoxLayout()
        row.setSpacing(SPACE_M)
        self._name(row, "Bins")
        self.bins = QSpinBox()
        self.bins.setRange(10, 500)
        self.bins.setValue(50)
        self.bins.setToolTip("How many bars the pixels are counted in")
        row.addWidget(self.bins)
        self.log = self._check(row, "Log scale", "The counts on a logarithmic scale, for the few pixels at the ends")
        self.marks = self._check(
            row, "Mean and σ", "Lines at the mean, the median and one standard deviation either side of the mean"
        )
        self.marks.setChecked(True)
        row.addSpacing(SPACE_M)
        self._name(row, "Fit")
        self.gaussian = self._check(row, "Gaussian", "Fit a Gaussian to the bars, as noise has them")
        self.poisson = self._check(row, "Poisson", "The Poisson distribution with the pixels' mean, for an image of counts")
        row.addStretch()
        layout.addLayout(row)

        stat_row(
            [
                ("Min", readable_number(np.min(values))),
                ("Max", readable_number(np.max(values))),
                ("Mean", readable_number(self.mean)),
                ("Median", readable_number(np.median(values))),
                ("Std dev", readable_number(self.std)),
                ("Pixels", f"{values.size:,}"),
            ],
            layout,
        )

        self.fits = QLabel()  # what the fits found
        self.fits.setWordWrap(True)
        self.fits.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.fits.hide()
        layout.addWidget(self.fits)

        box, buttons = button_bar(secondary=("Close", self.accept))
        buttons["Close"].setAutoDefault(False)  # (Enter ends the typing of the bins)
        layout.addWidget(box)

        # Holding the arrows of Bins must not queue a drawing per step
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(SETTLE_MS)
        self._settle.timeout.connect(self.draw)
        self.finished.connect(self._settle.stop)
        self.bins.valueChanged.connect(lambda _bins: self._settle.start())
        for check in (self.log, self.marks, self.gaussian, self.poisson):
            check.toggled.connect(lambda _on: self.draw())
        themed(self, lambda _palette: self.draw())

    @staticmethod
    def _name(row, text):
        label = QLabel(text)
        label.setObjectName("Hint")
        row.addWidget(label)

    @staticmethod
    def _check(row, text, tip):
        check = QCheckBox(text)
        check.setToolTip(tip)
        row.addWidget(check)
        return check

    def draw(self):
        with busy("Drawing the histogram…", self):
            if sip.isdeleted(self):  # (busy handles what waited: the pane was closed, and this with it)
                return
            palette = theme_manager.palette
            self.figure.clear()
            ax = self.figure.add_subplot(111)
            counts, edges, _bars = ax.hist(
                self.values,
                bins=self.bins.value(),
                color=palette["highlight"],
                edgecolor=palette["highlight_soft"],
                alpha=0.7,
            )
            if self.marks.isChecked():
                line = dict(color=palette["plot_text"], linewidth=1.5)
                ax.axvline(self.mean, linestyle="-", label="Mean", **line)
                ax.axvline(np.median(self.values), linestyle="--", label="Median", **line)
                for value, label in ((self.mean - self.std, "Mean ± σ"), (self.mean + self.std, None)):
                    ax.axvline(value, linestyle=":", label=label, **line)
            found = []
            if self.gaussian.isChecked():
                found.append(self._fit_gaussian(ax, counts, edges, palette["warning"]))
            if self.poisson.isChecked():
                found.append(self._compare_poisson(ax, counts, edges, palette["success"]))
            if self.log.isChecked():
                ax.set_yscale("log")
                ax.set_ylim(bottom=0.5)  # (a curve goes on to nothing, a bar has a pixel)
            ax.set_title(self.title, wrap=True)
            ax.set_xlabel(self.name)
            ax.set_ylabel("Pixels")
            ax.grid(True, alpha=0.3)
            # Above the axes, where it covers no bars
            if ax.get_legend_handles_labels()[0]:
                self.figure.legend(
                    loc="outside upper center",
                    ncols=5,
                    frameon=False,
                    fontsize=FONT_SIZE,
                    labelcolor=palette["plot_text"],
                )
            style_figure(self.figure)
            self.canvas.draw()
            self.fits.setText("\n".join(found))
            self.fits.setVisible(bool(found))

    def _fit_gaussian(self, ax, counts, edges, colour):
        """Fits a Gaussian to the bars and draws it. Returns what was found."""
        from scipy.optimize import curve_fit

        if self.std == 0:
            return "Gaussian: every pixel has the same value"
        middles = (edges[:-1] + edges[1:]) / 2
        try:
            best, covariance = curve_fit(
                _gaussian, middles, counts, p0=(np.max(counts), self.mean, self.std), maxfev=5000
            )
        except (RuntimeError, ValueError):
            return "Gaussian: the bars do not follow one"
        errors = np.sqrt(np.diag(covariance))
        if not np.isfinite(errors).all():
            return "Gaussian: there are too few bars to fit one"
        best[2] = abs(best[2])  # (its square is what is fitted)
        xs = np.linspace(edges[0], edges[-1], 300)
        ax.plot(xs, _gaussian(xs, *best), color=colour, linewidth=2, label="Gaussian")
        peak, mean, sigma = (
            f"{readable_number(value)} ± {readable_number(error, 2)}" for value, error in zip(best, errors)
        )
        fit = _reduced_chi_squared(counts, _gaussian(middles, *best), 3)
        return (
            f"Gaussian: mean {mean}{self.unit}, σ {sigma}{self.unit}, peak {peak} pixels "
            f"· reduced χ² {readable_number(fit, 3)}"
        )

    def _compare_poisson(self, ax, counts, edges, colour):
        """Draws the Poisson distribution of the pixels' mean. Returns how
        well it goes with the bars."""
        from scipy.stats import poisson

        if self.mean <= 0:
            return "Poisson: there is none for a mean of 0 or less"
        in_a_bar = self.values.size * (edges[1] - edges[0])
        # At most a curve's worth of points: on a map in K every whole number
        # in the range would not fit in memory
        low, high = max(0, int(edges[0])), int(edges[-1])
        xs = np.unique(np.linspace(low, high, min(high - low + 1, POISSON_POINTS)).round())
        ax.plot(xs, poisson.pmf(xs, self.mean) * in_a_bar, color=colour, linewidth=2, label="Poisson")
        middles = ((edges[:-1] + edges[1:]) / 2).astype(int)
        fit = _reduced_chi_squared(counts, poisson.pmf(middles, self.mean) * in_a_bar, 1)
        return f"Poisson: λ {readable_number(self.mean)}, the pixels' mean · reduced χ² {readable_number(fit, 3)}"
