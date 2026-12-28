"""
The dynamic spectrum viewer's profile window: the light curve and the
spectrum through the sample clicked with the Profile tool, to read, to
compare and to save.
"""

import logging
import os
from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import QRect, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QKeySequence
from PyQt5.QtWidgets import QApplication, QButtonGroup, QPushButton, QShortcut, QStackedWidget, QToolButton

from ..processing.figure_colours import figure_palette
from ..ui.controls import Switch
from ..ui.errors import show_error
from ..ui.icons import set_icon
from ..ui.messages import toast
from ..ui.plot_theme import style_plot
from ..ui.status_line import StatusLine, Word
from ..ui.styles import SPACE_L, SPACE_S, SPACE_XS, themed
from ..ui.value_axis import ValueAxis
from ..ui.widgets import segmented
from ..ui.work_window import ViewWindow
from .spectra_common import clock, digits_apart, time_axis_name, utc, value_text, value_texts, write_replacing
from .spectrum_canvas import FrequencyAxisItem, TimeAxisItem

logger = logging.getLogger(__name__)


@dataclass
class Profile:
    """One line of the samples shown: along time at one frequency (a light
    curve) or along frequency at one time (a spectrum)."""

    along_time: bool
    x: np.ndarray  # MJD seconds or MHz; without them the samples' numbers
    values: np.ndarray
    at: str  # where it was taken: "69.495 MHz", "2023-03-11 13:00:50.000 UTC"
    place: str  # the same as the cursor's readout says it: "13:00:50.00"
    has_axis: bool
    values_name: str  # "Intensity (Jy)", "Intensity / background"
    source: str  # the file's name
    gaps: np.ndarray  # of the steps from a sample to the next: nothing was measured there
    stem: str = ""  # what files made of it are named after (the viewer may show another by then)
    kilohertz: bool = False  # a spectrum's frequencies read in kHz ...
    logarithmic: bool = False  # ... and are on a logarithmic axis, as shown

    @property
    def kind(self):
        return "Light curve" if self.along_time else "Spectrum"

    @property
    def title(self):
        return f"{self.kind} at {self.at}"

    @property
    def positions(self):
        """The samples along the axis of a plot."""
        return np.log10(self.x) if self.logarithmic else self.x

    @property
    def broken(self):
        """The values with the line broken where nothing was measured: the
        plot's x and y."""
        cut = np.flatnonzero(self.gaps) + 1
        return np.insert(self.positions, cut, np.nan), np.insert(self.values, cut, np.nan)


def line_in_view(profile, view, columns):
    """``profile``'s line over ``view`` (from, to), as x and y: the samples
    there, or, where there are many to each of the ``columns`` pixels, the
    lowest and the highest in each (a long light curve draws at once, and no
    spike is left out). Broken where nothing was measured."""
    x, y, gaps = profile.positions, profile.values, profile.gaps
    if x[-1] < x[0]:  # (channels from high to low)
        x, y, gaps = x[::-1], y[::-1], gaps[::-1]
    if len(x) <= 4 * columns or not (np.diff(x) >= 0).all():
        return profile.broken
    low, high = view
    first, last = max(0, np.searchsorted(x, low) - 1), np.searchsorted(x, high, "right") + 1
    x, y, gaps = x[first:last], y[first:last], gaps[first : last - 1]
    cut = np.flatnonzero(gaps) + 1
    if len(x) > 4 * columns:
        pixel = np.floor((x - low) * columns / (high - low))
        starts = np.flatnonzero(np.r_[True, (np.diff(pixel) > 0) | gaps])
        cut = 2 * np.flatnonzero(np.r_[False, gaps][starts])
        ends = np.stack((np.fmin.reduceat(y, starts), np.fmax.reduceat(y, starts)), axis=1)
        x, y = np.repeat(x[starts], 2), ends.ravel()
    return np.insert(x, cut, np.nan), np.insert(y, cut, np.nan)


def profiles_at(canvas, ti, fi):
    """The light curve and the spectrum through sample (``ti``, ``fi``) of
    the data ``canvas`` shows; where that is, (time, frequency) as along
    their axes; and the ranges of time and frequency in view."""
    data, times, freqs = canvas._data, canvas._time_axis, canvas._freq_axis
    when, frequency = canvas._sample_labels(ti, fi)
    dated = when if times is None else f"{utc(times[ti], 3).isoformat(sep=' ', timespec='milliseconds')} UTC"
    viewer = canvas.main_window
    shared = {
        "values_name": viewer._values_name(), "source": os.path.basename(viewer.current_filename),
        "stem": viewer._shown_stem(),
    }

    def gaps(axis, n):
        return np.zeros(max(0, n - 1), bool) if axis is None else canvas._layouts[0]._gaps(np.abs(np.diff(axis)))[0]

    def positions(axis, n):
        return np.arange(n, dtype=np.float64) if axis is None else np.asarray(axis, np.float64)

    nt, nf = data.shape
    curve = Profile(
        True, positions(times, nt), np.asarray(data[:, fi], np.float64), frequency, frequency,
        times is not None, gaps=gaps(times, nt), **shared,
    )
    spectrum = Profile(
        False, positions(freqs, nf), np.asarray(data[ti, :], np.float64), dated, when, freqs is not None,
        gaps=gaps(freqs, nf), kilohertz=canvas._freq_unit == "kHz", logarithmic=canvas._log_freq, **shared,
    )
    spot = (float(curve.x[ti]), float(spectrum.x[fi]))
    return (curve, spectrum), spot, canvas.plot_item.vb.viewRange()


def write_csv(path, profile):
    """All of ``profile`` as a CSV file; off the GUI thread."""
    p = profile
    with open(path, "w") as out:
        out.write(f"# {p.title}: {p.values_name}\n# Source: {p.source}\n")
        if p.along_time and p.has_axis:
            out.write("time_utc,time_mjd,intensity\n")
            # (digits enough to tell the samples apart)
            fine = len(p.x) > 1 and np.median(np.diff(p.x)) < 2e-3
            unit, second, day = ("microseconds", 6, 12) if fine else ("milliseconds", 3, 9)
            for t, v in zip(p.x, p.values):
                out.write(f"{utc(t, second).isoformat(timespec=unit)},{t / 86400:.{day}f},{v:.6g}\n")
            return
        name = "frequency_mhz" if p.has_axis else "sample" if p.along_time else "channel"
        out.write(f"{name},intensity\n")
        for x, v in zip(p.x, p.values):
            out.write(f"{x:.6f},{v:.6g}\n" if p.has_axis else f"{int(x)},{v:.6g}\n")


def draw_profile(figure, profile, view, title=True, grid=True, dark=False):
    """The part of ``profile`` in ``view`` (from, to) on the empty ``figure``."""
    from .spectra_figures import DAY0, Values, name_frequencies, name_times, plain

    p = profile
    ax = figure.add_subplot()
    timed = p.along_time and p.has_axis
    x, y = p.broken

    def place(values):
        return DAY0 + np.asarray(values) / 86400.0 if timed else np.asarray(values)

    ax.plot(place(x), y, color=figure_palette(dark)["curve"] if dark else "#4f46e5", linewidth=1.2,
            marker="o" if len(p.values) == 1 else None)
    ax.set_xlim(*place(view))
    ax.set_ylim(*fitted(profile, view))
    if timed:
        name_times(ax)
    elif p.has_axis:
        name_frequencies(ax.xaxis, 1000.0 if p.kilohertz else 1.0, p.logarithmic)
    else:
        ax.set_xlabel("Sample" if p.along_time else "Channel")
    ax.set_ylabel(p.values_name)
    ax.yaxis.set_major_formatter(Values())
    if title:
        ax.set_title(p.title)
    if grid:
        ax.grid(True, alpha=0.3, color="#b0b0b0", linewidth=0.8)
    plain([ax], dark)


def fitted(profile, view):
    """The values' own range in ``view`` (from, to), with some room."""
    x = profile.positions
    inside = profile.values[(x >= view[0]) & (x <= view[1])]
    inside = inside[np.isfinite(inside)]
    if not inside.size:
        return 0.0, 1.0
    low, high = float(inside.min()), float(inside.max())
    room = 0.05 * (high - low) or 0.05 * abs(high) or 1.0
    return low - room, high + room


class _View(pg.ViewBox):
    """Scrolling and dragging over the curve act along its axis, the values
    always fitted to what is in view; over the value axis, on the values."""

    def wheelEvent(self, ev, axis=None):
        super().wheelEvent(ev, 0 if axis is None else axis)

    def mouseDragEvent(self, ev, axis=None):
        super().mouseDragEvent(ev, 0 if axis is None else axis)


class _Values(ValueAxis):
    """The values, written as the spectrum's colorbar writes them."""

    def __init__(self):
        super().__init__("left")
        self.enableAutoSIPrefix(False)

    def tickStrings(self, values, scale, spacing):
        return value_texts(values, spacing, max(map(abs, self.range)))  # (it asks for the larger steps first)


class ProfilePlot(pg.PlotWidget):
    """One profile as a curve. ``readoutChanged`` says the sample under the
    pointer: where it is and its value ("13:00:50.00", "142,000"), or twice ""."""

    readoutChanged = pyqtSignal(str, str)

    def __init__(self, along_time):
        x_axis = TimeAxisItem("bottom") if along_time else FrequencyAxisItem("bottom")
        x_axis.enableAutoSIPrefix(False)
        super().__init__(viewBox=_View(), axisItems={"bottom": x_axis, "left": _Values()})
        self.profile = None
        self.plotItem.setContentsMargins(0, SPACE_S, 0, 0)  # (the topmost number, with its power, is as high again)
        self.hideButtons()
        self.setMenuEnabled(False)
        self.curve = self.plot(connect="finite")
        self.line = pg.InfiniteLine(angle=90, movable=False)
        self.dot = pg.ScatterPlotItem(size=11)
        for item in (self.line, self.dot):
            self.addItem(item, ignoreBounds=True)
            item.hide()
        self.scene().sigMouseMoved.connect(self._on_mouse)
        box = self.getViewBox()
        box.sigXRangeChanged.connect(self._draw_line)
        box.sigResized.connect(self._draw_line)

    def _draw_line(self, *_):
        """The curve, as much of it as can be seen."""
        box = self.getViewBox()
        if self.profile is not None:
            self.curve.setData(*line_in_view(self.profile, box.viewRange()[0], max(100, int(box.width()))))

    def show_profile(self, profile, view):
        """Draw ``profile``, the part of it in ``view`` (from, to) in view."""
        self.profile = p = profile
        x = p.positions
        finite = x[np.isfinite(x)]
        low, high = float(finite.min()), float(finite.max())
        if not high > low:
            low, high = low - 0.5, high + 0.5
        bottom = self.getAxis("bottom")
        if p.along_time:
            bottom.numbered = not p.has_axis
            bottom.setLabel(time_axis_name(low, high) if p.has_axis else "Sample")
        else:
            bottom.set_scale(p.logarithmic, 1000.0 if p.kilohertz else 1.0)
            bottom.setLabel(f"Frequency ({'kHz' if p.kilohertz else 'MHz'})" if p.has_axis else "Channel")
        self.getAxis("left").setLabel(p.values_name)
        self.curve.setSymbol("o" if len(x) == 1 else None)  # (there is no line through a single value)
        self.leave()
        box = self.getViewBox()
        box.setLimits(xMin=low, xMax=high, minXRange=min(high - low, 4 * (high - low) / max(1, len(x) - 1)))
        self.whole = (low, high)
        self.set_view(max(low, view[0]), min(high, view[1]))
        self._draw_line()

    def part_in_view(self):
        """(from, to) of the axis in view; without bounds when it is all."""
        low, high = self.getViewBox().viewRange()[0]
        near = 1e-3 * (self.whole[1] - self.whole[0])
        whole = low - self.whole[0] < near and self.whole[1] - high < near
        return (-np.inf, np.inf) if whole else (low, high)

    def set_view(self, low, high):
        """Show ``low`` to ``high`` of the axis (all of it if that is
        nothing), the values fitted to what is in view."""
        if not high > low:
            low, high = self.whole
        self.setXRange(low, high, padding=0)
        box = self.getViewBox()
        box.setAutoVisible(y=True)
        box.enableAutoRange(axis=pg.ViewBox.YAxis)

    def _on_mouse(self, pos):
        box = self.getViewBox()
        if self.profile is None or not box.sceneBoundingRect().contains(pos):
            self.leave()
            return
        x = self.profile.positions
        i = int(np.nanargmin(np.abs(x - box.mapSceneToView(pos).x())))
        value = self.profile.values[i]
        known = bool(np.isfinite(value))
        self.line.setPos(x[i])
        self.line.show()
        self.dot.setData([x[i]] if known else [], [value] if known else [])
        self.dot.show()
        self.readoutChanged.emit(self._place(i), value_text(value) if known else "no value")

    def _place(self, i):
        p, x = self.profile, self.profile.x[i]
        if not p.has_axis:
            return f"{'sample' if p.along_time else 'channel'} {i}"
        if p.along_time:
            return clock(x, digits_apart(p.x))
        return f"{x * 1000:.6g} kHz" if p.kilohertz else f"{x:.3f} MHz"

    def leave(self):
        """The pointer is on no sample of it any more."""
        self.line.hide()
        self.dot.hide()
        self.readoutChanged.emit("", "")

    def leaveEvent(self, event):
        self.leave()
        super().leaveEvent(event)

    def restyle(self, p):
        """In the theme, as the spectrum's own axes."""
        style_plot(self, p)
        self.curve.setPen(pg.mkPen(p["curve"], width=1.6))
        self.curve.setSymbolBrush(pg.mkBrush(p["curve"]))
        self.curve.setSymbolPen(None)
        self.dot.setBrush(pg.mkBrush(p["curve"]))
        self.dot.setPen(pg.mkPen(p["surface"], width=2))  # (a ring that parts it from the curve)
        line = QColor(p["text"])
        line.setAlphaF(0.45)
        self.line.setPen(pg.mkPen(line, width=1))


class ProfileWindow(ViewWindow):
    """The light curve and the spectrum through the sample last clicked with
    the Profile tool (or, once it no longer follows the clicks, through the
    one it has)."""

    followed = pyqtSignal(bool)  # it follows the clicks from now on, or no longer

    least = QSize(640, 320)
    _last_place = None  # where the last one closed was: there the next opens
    _last_kind = 0  # and what it showed: the light curve (0) or the spectrum

    def __init__(self, viewer):
        super().__init__("Profile", "spectrum_profile", viewer, size=(760, 420))
        self.setAttribute(Qt.WA_ShowWithoutActivating)  # (the clicks go on in the viewer)
        self._viewer = viewer
        self.spot = None  # the time and frequency clicked, in the file shown

        self.kindButtons = []
        group = QButtonGroup(self)
        for i, (name, tip) in enumerate((
            ("Light curve", "The values along time, at the frequency clicked"),
            ("Spectrum", "The values along frequency, at the time clicked"),
        )):
            button = QPushButton(name)
            button.setCheckable(True)
            button.setToolTip(tip)
            group.addButton(button, i)
            self.kindButtons.append(button)
        self.head.add_lead(segmented(self.kindButtons))
        self.wholeBtn = QToolButton()
        self.wholeBtn.setObjectName("IconOnlyNBGButton")
        set_icon(self.wholeBtn, "maximize")
        self.wholeBtn.setToolTip("Show the whole curve again (R). Scroll to zoom, drag to move")
        self.wholeBtn.setAccessibleName("Show the whole curve")
        self.add_step(self.wholeBtn)
        self.add_step("Save CSV…", self.save_csv).setToolTip("All of the curve's values, with their times or frequencies")
        self.add_step("Save figure…", self.save_plot, main=True).setToolTip(
            "The part of the curve in view, for a paper, a slide or the web")

        self.plots = [ProfilePlot(along_time=True), ProfilePlot(along_time=False)]
        self.stack = QStackedWidget()
        self.stack.setContentsMargins(SPACE_S, SPACE_XS, SPACE_L, SPACE_S)
        for plot in self.plots:
            plot.readoutChanged.connect(self._show_readout)
            self.stack.addWidget(plot)
        self.set_view(self.stack)
        # At its foot the sample under the pointer, and whether it goes on with the clicks
        self.status_line = StatusLine()
        self.followSwitch = Switch("Follow the clicks")
        self.followSwitch.setChecked(True)
        self.followSwitch.setToolTip(
            "The next click on the spectrum is shown here, and so is what cleaning changes.\n"
            "Off, this window keeps what it has, and the next click opens another beside it"
        )
        self.status_line.add(self.followSwitch)
        self.setStatusBar(self.status_line)

        group.buttonClicked[int].connect(self._show_kind)
        self.kindButtons[self._last_kind].setChecked(True)
        self.stack.setCurrentIndex(self._last_kind)
        self.wholeBtn.clicked.connect(self._show_whole)
        for key, slot in (("R", self._show_whole), ("Esc", self.close)):
            QShortcut(QKeySequence(key), self, slot)
        self.followSwitch.toggled.connect(self.followed)
        themed(self, self._restyle)
        self._stand_beside()

    def _restyle(self, palette):
        for plot in self.plots:
            plot.restyle(palette)

    def _stand_beside(self):
        """Where the last one was; the first beside the viewer if the screen
        has room there, else over its lower right corner."""
        if ProfileWindow._last_place is not None:
            self.setGeometry(ProfileWindow._last_place)
            return
        viewer = self._viewer.frameGeometry()
        free = (QApplication.screenAt(viewer.center()) or QApplication.primaryScreen()).availableGeometry()
        width, height = self.width(), self.height()
        if viewer.right() + width + 8 <= free.right():
            x, y = viewer.right() + 8, viewer.top() + 40
        elif viewer.left() - width - 8 >= free.left():
            x, y = viewer.left() - width - 8, viewer.top() + 40
        else:
            x, y = viewer.right() - width - 24, viewer.bottom() - height - 24
        self.move(max(free.left(), x), max(free.top(), y))

    def show_profiles(self, profiles, spot, view):
        """Show ``profiles`` (the light curve and the spectrum) through
        ``spot``, over the ranges of time and frequency in ``view``."""
        self.spot = spot
        self.setWindowTitle(f"{profiles[0].source} — Profile")
        for plot, profile, part in zip(self.plots, profiles, view):
            plot.show_profile(profile, part)
        shown = self.stack.currentIndex()
        if len(profiles[shown].values) == 1 < len(profiles[1 - shown].values):
            self._turn_to(1 - shown)  # (of one channel, or of one time, there is one curve)
        self._name_place()

    def renew(self):
        """The curves through the sample clicked as the viewer shows them
        now, if it still does; a part of them zoomed to stays in view."""
        canvas = self._viewer.canvas
        sample = canvas._index_at(self.spot[0], canvas._y_of(self.spot[1])) if self.spot else None
        if sample is not None:
            profiles, _, _ = profiles_at(canvas, *sample)
            self.show_profiles(profiles, self.spot, [plot.part_in_view() for plot in self.plots])

    def follow(self, on):
        """Follow the clicks, or no longer."""
        self.followSwitch.setChecked(on)

    def _plot(self):
        return self.stack.currentWidget()

    def _show_whole(self):
        self._plot().set_view(*self._plot().whole)

    def _show_kind(self, i):
        ProfileWindow._last_kind = i
        self._turn_to(i)
        self._name_place()

    def _turn_to(self, i):
        self._plot().leave()
        self.kindButtons[i].setChecked(True)
        self.stack.setCurrentIndex(i)

    def _name_place(self):
        self.set_subject(f"at {self._plot().profile.place}")

    def _show_readout(self, place, value):
        """The sample of the curve under the pointer, in the status line."""
        self.status_line.pointed.show_words([Word("", place), Word("", value)] if place else [])

    # --------------------------------- Files ------------------------------------
    def _name_of_file(self):
        """What the name of a file of the curve shown ends with, after that of the
        spectrum: where the curve was taken."""
        profile = self._plot().profile
        place = "".join(c for c in profile.place if c.isalnum() or c in ".-")
        return f"_{profile.kind.lower().replace(' ', '')}_{place}"

    def save_plot(self):
        """The curve shown as a figure: a window asks how it is to look."""
        from ..dialogs.figure_window import save_plot
        from .spectra_save_figure import OfProfile

        plot = self._plot()
        profile = plot.profile
        save_plot(
            self, OfProfile(plot, profile, plot.viewRange()[0]),
            self._viewer.path_to_save(self._name_of_file(), profile.stem),
        )

    def save_csv(self):
        """The values of the curve shown, off the GUI thread."""
        profile = self._plot().profile
        kind = profile.kind.lower()
        path = self._viewer._ask_save_path(
            self, f"Save {kind} as CSV", f"{self._name_of_file()}.csv", "CSV (*.csv)", stem=profile.stem
        )
        if not path:
            return
        try:
            self._viewer._server_work(
                f"Saving {os.path.basename(path)}…",
                lambda _, cancelled: write_replacing(path, lambda part: write_csv(part, profile), cancelled), self,
            )
        except Exception as e:
            if type(e).__name__ == "Cancelled":
                self.status_line.showMessage("Stopped: nothing was saved", 5000)
            else:
                logger.error(f"Could not save {path}: {e}")
                show_error(self, f"Could not save the {kind}", f"Nothing was written to {path}.", e)
            return
        toast(self, f"{profile.kind} saved", path=path)

    def closeEvent(self, event):
        if self._viewer._working:  # (a file of it is being written)
            event.ignore()
            return
        ProfileWindow._last_place = QRect(self.geometry())
        self.followed.emit(False)
        super().closeEvent(event)
