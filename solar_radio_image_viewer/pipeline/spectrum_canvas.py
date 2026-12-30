"""
The dynamic spectrum viewer's plots: the spectrum itself (PyQtGraph, with
its time axis, selections and overlays) and the overview strip of the
whole file.
"""

import contextlib
import functools
import logging
import math
import warnings
import numpy as np
from PyQt5.QtWidgets import (
    QWidget,
    QVBoxLayout,
)
from PyQt5 import QtWidgets
from PyQt5.QtCore import QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetricsF, QImage, QPainter
import matplotlib.pyplot as plt
from ..ui.busy import busy
from ..ui.geometry import bring_forward
from ..ui.plot_moves import MIN_ZOOM_BOX
from ..ui.plot_theme import name_style, style_axis
from ..ui.styles import FONT_CAPTION, palette_for as get_palette, text_font
from ..ui.value_axis import ValueAxis, value_width
import pyqtgraph as pg

from .spectra_common import (
    AUTO,
    PERCENTILES,
    _channel_medians,
    clock,
    dark_in_linear,
    digits_apart,
    length_text,
    log_steepness,
    time_axis_name,
    time_step,
    time_texts,
    value_text,
    value_texts,
)
from .spectra_range import look_at, range_of
from .spectrum_view import SpectrumView

logger = logging.getLogger(__name__)

MARK = "#00f2ff"  # what is marked on the spectrum: a drift, a time, a sample


def mark_colour(light):
    """MARK, or on a ``light`` image a darker one that shows on it."""
    return "#00708c" if light else MARK


def _palette_around(widget):
    """The colours of the window that ``widget`` stands in, which may have a theme of its own."""
    parent = widget.parent()
    while parent is not None and not hasattr(parent, "current_theme"):
        parent = parent.parent()
    return get_palette(getattr(parent, "current_theme", "dark"))


def tick_font():
    """A plot's tick values: small."""
    return text_font(FONT_CAPTION)


def frequency_text(mhz, places=3):
    """A frequency (MHz) for a readout: 120.200 MHz, or below 1 MHz in
    kHz (978.6 kHz, 4.167 kHz)."""
    if abs(mhz) < 1:
        return f"{mhz * 1000:.4g} kHz"
    return f"{mhz:.{places}f} MHz"


def sample_labels(times, freqs, ti, fi, least=(2, 3)):
    """(the time, the frequency) of sample (``ti``, ``fi``) of a spectrum with these
    ``times`` (MJD seconds) and ``freqs`` (MHz), as words, with as many digits after the
    point as tell the samples apart (``least`` at the least); its number along an
    axis that is None: the file does not give it."""
    if freqs is None:
        freq_label = f"channel {fi}"
    else:
        freq_label = frequency_text(float(freqs[fi]), digits_apart(freqs, least[1]))
    if times is None:
        return f"sample {ti}", freq_label
    try:
        time_label = clock(times[ti], digits_apart(times, least[0]), crosses_days(times))
    except (OverflowError, ValueError):
        time_label = f"{times[ti]:.2f}"
    return time_label, freq_label


def crosses_days(times):
    """Whether ``times`` run into another day: a time of day alone would not say which."""
    return times is not None and len(times) > 1 and times[0] // 86400 != times[-1] // 86400


def can_be_logarithmic(freqs):
    """Whether frequencies can go on a logarithmic axis: all of them known
    and above zero, and not all the same."""
    freqs = np.asarray(freqs, dtype=np.float64)
    return freqs.size > 1 and bool(np.isfinite(freqs).all() and (freqs > 0).all() and np.ptp(freqs) > 0)


def prefers_logarithmic(freqs):
    """Whether channels are better shown on a logarithmic axis: they span
    more than a decade and crowd toward its low end (the lower half of them
    within the bottom two fifths of the band), as those of the spacecraft
    receivers do. On a linear axis such channels are squeezed into a few
    rows at the bottom, the lowest too narrow to draw."""
    if not can_be_logarithmic(freqs):
        return False
    freqs = np.sort(np.asarray(freqs, dtype=np.float64))
    low, high = freqs[0], freqs[-1]
    return bool(freqs.size >= 3 and high > 10 * low and np.median(freqs) - low < 0.4 * (high - low))


def round_steps(low, high, most):
    """Round values from ``low`` to ``high``, evenly spaced, with ``most`` spaces
    between them at most."""
    raw = (high - low) / most
    power = 10.0 ** np.floor(np.log10(raw))
    step = next(m * power for m in (1, 2, 5, 10) if m * power >= raw)
    # (a value at an end counts, whatever its last digit)
    values = np.arange(np.ceil(low / step - 1e-9), np.floor(high / step + 1e-9) + 1) * step
    return [float(v) for v in values]


# Multiples of a power of ten labelled within a decade, from the most to
# the fewest: the first whose closest two are far enough apart is taken
_DECADE_TICKS = ((1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 2, 3, 5, 7), (1, 2, 5), (1, 3), (1,))


def log_ticks(low, high, size, apart=22):
    """The values to label on a logarithmic axis ``size`` pixels long that
    shows 10**low to 10**high, labels ``apart`` pixels from each other at
    least: round ones, as many as there is room for."""
    span = high - low
    if not np.isfinite(span) or span <= 0 or size <= 0:
        return []
    if span < 0.5:
        # Less than a factor of three: evenly spaced round values
        values = round_steps(10.0**low, 10.0**high, max(2.0, size / (2.0 * apart)))
        return [v for v in values if v > 0]
    per_decade = size / span
    decades = range(int(np.floor(low)), int(np.floor(high)) + 1)
    for multiples in _DECADE_TICKS:
        closest = min(np.diff(np.log10(multiples + (10,))))
        if closest * per_decade >= apart:
            values = [m * 10.0**k for k in decades for m in multiples]
            return [v for v in values if low - 1e-9 <= np.log10(v) <= high + 1e-9]
    # (dozens of decades: every few-th power of ten)
    every = int(np.ceil(apart / per_decade))
    return [10.0**k for k in decades if k % every == 0 and low <= k <= high]


@functools.lru_cache(maxsize=1)
def opengl_works():
    """Whether the plot can be drawn with OpenGL. Over ssh -X, and on some
    virtual machines, no context can be made, or only one of an OpenGL too
    old, and the plot would stay blank."""
    from PyQt5.QtGui import QGuiApplication, QOffscreenSurface, QOpenGLContext

    if QGuiApplication.platformName() in ("offscreen", "minimal"):
        return False  # (they paint no OpenGL surface)
    context, surface = QOpenGLContext(), QOffscreenSurface()
    surface.create()
    if not (context.create() and context.makeCurrent(surface)):
        logger.info("The spectrum is drawn without OpenGL: there is none here")
        return False
    version = context.format().version()
    context.doneCurrent()
    return version >= (2, 0)


class _AxisLayout:
    """Where the samples of an axis are: each covers [lo, hi], up to halfway
    to its neighbours (at gaps, and at the ends, half its spacing), and is
    drawn and picked (hover, clicks, masks) there alike.

    An axis evenly spaced, or in evenly spaced stretches with gaps between,
    is drawn as one image per stretch (``segments``). Any other (e.g.
    e-Callisto's irregular channels) is drawn on a fine even grid of cells,
    each showing the sample that covers it (``grid``)."""

    MAX_SEGMENTS = 64
    GAP = 8.0  # a spacing this many times the typical one, and those near it, is a gap
    NEAR = 4  # the spacings on each side of one that are near it
    EVEN = 0.02  # spacing within a stretch varying less than this is even
    FINER = 8  # cells across the narrowest sample of a grid: its edges are at most a sixteenth of it off

    @classmethod
    def _gaps(cls, steps):
        """(which of ``steps`` are gaps, the typical step): ``steps`` are the
        spacings along an axis, in its order. Nothing was measured in a gap:
        it is far wider than the spacings of the whole axis and than those
        near it. Samples that spread out steadily (a receiver whose channels
        are logarithmic) have none, however wide the last ones get."""
        steps = np.asarray(steps, dtype=np.float64)
        positive = steps[steps > 0]
        typical = float(np.median(positive)) if positive.size else 1.0
        gap = np.zeros(steps.shape, dtype=bool)
        wide = np.flatnonzero(steps > cls.GAP * typical)
        if wide.size:
            offsets = np.r_[-cls.NEAR : 0, 1 : cls.NEAR + 1]
            near = wide[:, None] + offsets[None, :]
            inside = (near >= 0) & (near < steps.size)
            values = np.where(inside, steps[np.clip(near, 0, steps.size - 1)], np.nan)
            values[~(values > 0)] = np.nan
            values.sort(axis=1)  # (those that do not count go last)
            count = np.isfinite(values).sum(axis=1)
            # The lower middle one: a few other gaps among them do not hide this one
            middle = values[np.arange(wide.size), np.maximum(count - 1, 0) // 2]
            gap[wide] = steps[wide] > cls.GAP * np.where(count > 0, middle, typical)
        return gap, typical

    def __init__(self, values, n, cells=0):
        """``cells``: how many an uneven axis may be drawn with (one across its
        narrowest sample, up to four per sample, it has in any case)."""
        if values is not None:
            values = np.asarray(values, dtype=np.float64)
            if not np.isfinite(values).all() or (n > 1 and np.ptp(values) == 0):
                values = None  # nowhere to put the samples: by their number
        if values is None:
            values = np.arange(n, dtype=np.float64)
        c = np.asarray(values, dtype=np.float64)
        self.centers = c
        self.order = np.argsort(c, kind="stable")
        sc = c[self.order]
        d = np.diff(sc)
        gap, typical = self._gaps(d)
        # Edges, in sorted order: halfway to the neighbours; at the ends and
        # at gaps, half the spacing on the other side
        left = np.r_[np.nan, d]
        right = np.r_[d, np.nan]
        left_ok = np.r_[False, ~gap]
        right_ok = np.r_[~gap, False]
        half = 0.5 * np.where(right_ok, right, np.where(left_ok, left, typical))
        half_left = 0.5 * np.where(left_ok, left, np.where(right_ok, right, typical))
        lo_s = sc - np.where(left_ok, left / 2, half)
        hi_s = sc + np.where(right_ok, right / 2, half_left)
        self.lo_sorted, self.hi_sorted = lo_s, hi_s
        self.lo = np.empty(n)
        self.hi = np.empty(n)
        self.lo[self.order] = lo_s
        self.hi[self.order] = hi_s

        self.segments = self._even_stretches(c)
        self.grid = None
        if self.segments is None:
            self.segments = [(0, n)]
            self.grid = self._grid(lo_s, hi_s, n, cells)

    def _even_stretches(self, c):
        """[(start, stop)] of evenly spaced stretches (in index order), when
        the axis is made of such (monotonic, separated by gaps); else None."""
        n = len(c)
        if n < 3:
            return [(0, n)]
        d = np.diff(c)
        if not (np.all(d > 0) or np.all(d < 0)):
            return None
        a = np.abs(d)
        starts = [0]
        for i in np.flatnonzero(self._gaps(a)[0]):
            starts.append(int(i) + 1)
        segments = [(s, e) for s, e in zip(starts, starts[1:] + [n]) if e > s]
        if len(segments) > self.MAX_SEGMENTS:
            return None
        for s, e in segments:
            steps = a[s : e - 1]
            if steps.size and np.ptp(steps) > self.EVEN * np.median(steps):
                return None
        return segments

    @classmethod
    def _grid(cls, lo_s, hi_s, n, limit):
        """(sample of each cell or -1, low, high): FINER cells across the
        narrowest sample, or as many as ``limit`` has room for; one, whatever
        that is, but no more than four per sample (one narrower than a cell may
        then have none, and not be drawn)."""
        low, high = float(lo_s.min()), float(hi_s.max())
        widths = (hi_s - lo_s)[hi_s > lo_s]
        finest = float(widths.min()) if widths.size else (high - low) / max(n, 1)
        whole = (high - low) / finest
        cells = int(max(min(max(n, np.ceil(whole)), max(4 * n, limit)), min(np.ceil(cls.FINER * whole), limit)))
        centers = low + (np.arange(cells) + 0.5) * (high - low) / cells
        k = np.searchsorted(lo_s, centers, "right") - 1
        inside = (k >= 0) & (centers <= hi_s[np.clip(k, 0, None)])
        return np.where(inside, k, -1), low, high

    def parts(self):
        """[(selector, low, high, reversed)]: how to draw the axis, a part
        per image: a slice of the samples (a stretch), or the grid's sample
        index per cell (-1 empty)."""
        if self.grid is not None:
            cells, low, high = self.grid
            return [(np.where(cells >= 0, self.order[np.clip(cells, 0, None)], -1), low, high, False)]
        out = []
        for a, b in self.segments:
            low, high = float(self.lo[a:b].min()), float(self.hi[a:b].max())
            out.append((slice(a, b), low, high, b - a > 1 and self.centers[b - 1] < self.centers[a]))
        return out

    def index(self, x, clip=False):
        """The sample at ``x`` (None in a gap or outside, unless ``clip``:
        then the nearest)."""
        k = int(np.searchsorted(self.lo_sorted, x, "right")) - 1
        if k >= 0 and x <= self.hi_sorted[k]:
            return int(self.order[k])
        if not clip:
            return None
        j = int(np.searchsorted(self.lo_sorted, x))
        near = [i for i in (j - 1, j) if 0 <= i < len(self.order)]
        i = min(near, key=lambda i: abs(self.centers[self.order[i]] - x))
        return int(self.order[i])

    def between(self, low, high):
        """The samples of which some is between ``low`` and ``high``, in the order of
        their places."""
        first, last = np.searchsorted(self.hi_sorted, low, "right"), np.searchsorted(self.lo_sorted, high, "left")
        return self.order[first:last]

    def extent(self, a=0, b=None):
        """(low, high) edges of samples a..b."""
        b = len(self.centers) if b is None else b
        return float(self.lo[a:b].min()), float(self.hi[a:b].max())

    def finest(self):
        """The width of the narrowest sample."""
        widths = self.hi_sorted - self.lo_sorted
        widths = widths[widths > 0]
        return float(widths.min()) if widths.size else 1.0


def drawable(block):
    """``block`` (times, channels) for a pg.ImageItem. That gives Qt the length numpy
    says a row has, which can be anything when there is only one, and nothing was
    drawn: one channel stands there twice."""
    return np.repeat(block, 2, axis=1) if block.shape[1] == 1 else block


class TimeAxisItem(pg.AxisItem):
    """The time axis: MJD seconds, labelled in UTC at round times of the
    clock (13:05, 13:10), with the date when they run into another day.
    ``numbered``: the samples have no times, only their numbers."""

    ROOM = 100  # px from a label to the next, at least
    ROOM_OF_MINUTES = 72  # where they are as short as "13:05"
    APART = 14  # and between two of them, where they are longer

    numbered = False

    def tickSpacing(self, minVal, maxVal, size):
        low, high, size = min(minVal, maxVal), max(minVal, maxVal), max(size, 1)
        if self.numbered or not high > low:
            return super().tickSpacing(minVal, maxVal, size)
        letters = QFontMetricsF(self.style["tickFont"] or QtWidgets.QApplication.font())
        return [(time_step(
            low, high, size, self.ROOM, self.ROOM_OF_MINUTES, lambda text: letters.horizontalAdvance(text) + self.APART), 0)]

    def tickStrings(self, values, scale, spacing):
        return [f"{v:g}" for v in values] if self.numbered else time_texts(values, spacing)


class FrequencyAxisItem(pg.AxisItem):
    """The frequency axis. Its positions are MHz, or their log10 on a
    logarithmic axis; its values read in MHz or in kHz (``factor`` 1000)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.logarithmic = False
        self.factor = 1.0
        self.only = None  # where the one channel is, if there is no other
        self.enableAutoSIPrefix(False)  # (the unit is in the label: no "x0.001")

    def set_scale(self, logarithmic, factor, only=None):
        self.logarithmic, self.factor, self.only = logarithmic, factor, only
        self.setScale(factor)  # (a linear axis's values: MHz times this)
        self.picture = None
        self.update()

    def tickValues(self, minVal, maxVal, size):
        if self.only is not None:  # (how wide it is no file says)
            return [(1.0, [self.only])]
        if not self.logarithmic:
            return super().tickValues(minVal, maxVal, size)
        low, high = sorted((minVal, maxVal))
        upright = self.orientation in ("left", "right")
        values = log_ticks(low, high, size, apart=22 if upright else 64)
        return [(1.0, [float(np.log10(v)) for v in values])]

    def tickStrings(self, values, scale, spacing):
        if self.only is not None:  # (four digits: that much room there is)
            only = (10.0**self.only if self.logarithmic else self.only) * self.factor
            return [f"{only:.{max(0, 3 - int(np.floor(np.log10(only))) if only > 0 else 0)}f}"] * len(values)
        if not self.logarithmic:
            return super().tickStrings(values, scale, spacing)
        return [f"{10.0 ** v * self.factor:.6g}" for v in values]


class PyQtGraphSpectrumCanvas(QWidget):
    """
    A PyQtGraph-based canvas for GPU-accelerated dynamic spectrum display.
    Replaces DynamicSpectrumCanvas for much faster pan/zoom/rendering.
    """

    # Signal emitted when cursor moves over the plot: (time_str, freq_str, intensity_val)
    hoverChanged = pyqtSignal(str, str, float)
    # Drift-rate mode: two points clicked, (t1, f1, t2, f2): their times and
    # frequencies (sample numbers when the data has no axes)
    driftMeasured = pyqtSignal(float, float, float, float)
    # Region mode (Mask, Keep): a click, not a drag, at view (x, y)
    regionClicked = pyqtSignal(float, float)
    # The sample under the cursor: its time (MJD seconds) and frequency (MHz)
    cursorSample = pyqtSignal(float, float)
    # A click (not a drag) on the data: the sample's time and frequency; and that the
    # last one is to be forgotten, as it was the first of a double-click
    samplePicked = pyqtSignal(float, float)
    pickTakenBack = pyqtSignal()
    # The view moved or zoomed along time
    timesInView = pyqtSignal()
    # The spectrum was drawn (again), or taken off
    drawn = pyqtSignal()
    # The limits of the colours are worked out (the drawing goes on)
    limitsFound = pyqtSignal()
    # The plot itself ends so many pixels from the left and the right edge of this
    plotPlaced = pyqtSignal(int, int)
    # A tool is at work at this place of the scene; and it is done
    workingAt = pyqtSignal(float, float)
    workOver = pyqtSignal()
    # Drift: the beginning of a burst was clicked, or is no longer wanted
    driftBegun = pyqtSignal()
    # Profiles were taken through this sample of the data shown
    profileTaken = pyqtSignal(int, int)

    AXIS_WIDTH = 60  # of the frequency axis (the strip and the time bar line up with it)
    AXIS_HEIGHT = 30  # of the time axis
    COLORBAR_STRIP = 10  # the colorbar's own width, its plot's margins included

    def __init__(self, parent=None):
        super().__init__(parent)
        self.main_window = parent

        # Internal data references
        self._data = None  # Float array with NaNs
        self._time_axis = None
        self._freq_axis = None

        # Visualization parameters
        self._scale_mode = "Linear"
        self._gamma = 1.0
        self._vmin = None
        self._vmax = None
        self._vmin_manual = None
        self._vmax_manual = None
        self._cmap = "inferno"
        self._smart_scale = AUTO  # what the range is taken from: a key of PERCENTILES, or "Manual"
        self._looked = None  # at the data, for the channels that have interference

        # Mode flags
        self.roi_active = False
        self.roi_callback = None
        self.cross_section_active = False
        self.drift_active = False
        self._popups = []  # profiles and comparisons open (closed with the viewer)
        self._cursor_at = None  # where the cursor is over the plots (scene position)
        self.hovered = None  # (time index, frequency index) of the sample under the cursor
        self.why_blank = None  # says why the sample at two such has no value
        self.values_name = ""  # what the values are: the colorbar's name
        self._follower = None  # the profile window that follows the clicks
        self._profile_mark = None  # the cross where its profiles were taken
        self._profiled = None  # the point where the last ones were: its place along both axes
        self._drift_points = []
        self._drift_items = []
        self._drift_line = None  # from the start clicked to the cursor
        self.drawing = False  # whether that line is drawn with the button held
        self._time_marker = None
        self._picked = False  # whether the last click was on a sample
        self._extent = None  # of the data the view was last fitted to: (low, width) of both axes
        self._layouts = None  # (_AxisLayout time, _AxisLayout freq) of the data
        self._freq_scale = "auto"  # the frequency axis asked for: auto, linear or log
        self._log_freq = False  # whether it is logarithmic, for the data shown
        self._freq_unit = "MHz"  # what its values read in ("Channel" without frequencies)
        self._box_specs = ([], "#3ddc84")  # the outlines asked for (set_boxes)
        self._selected_spec = None
        self._overlay = None  # flagged share of each sample (0..1), tinted
        self._overlay_items = []
        self._share = None  # (flagged share per channel, frequencies), beside
        self._boxes = []  # outlines (Keep regions)
        self._extra_items = []  # images of further stretches (uneven axes)
        self._auto_downsample = True  # each pixel of the screen the mean of its samples
        self._image_is_light = False  # what is marked on it dark if so
        self._thinned = np.empty(0, np.uint8)  # some of the image drawn, in the LUT's steps

        # Setup PyQtGraph
        self._setup_pyqtgraph()
        self._setup_layout()

    def _setup_pyqtgraph(self):
        """Configure PyQtGraph settings for optimal performance."""
        pg.setConfigOptions(
            antialias=False,  # Faster rendering
            useOpenGL=opengl_works(),  # GPU acceleration
            enableExperimental=False,
        )

    def _setup_layout(self):
        # Reuse existing layout if the widget already has one (avoids
        # "QLayout already has a parent" warning on re-open)
        layout = self.layout()
        if layout is None:
            layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # The plot, then a 12px gap and the colorbar: a 6px strip beside the
        # image with its tick values (a plot of its own with a bottom axis
        # as tall as the spectrum's, so the two are level), then the flagged
        # share of each channel when the automatic flags are on
        self.graphics_widget = pg.GraphicsLayoutWidget()
        self.graphics_widget.setFocusPolicy(Qt.StrongFocus)  # (for the arrow keys)
        self.graphics_widget.setBackground(self._theme_palette()["canvas"])
        grid = self.graphics_widget.ci.layout
        # (room above for the top tick labels, half of each sticking out)
        grid.setContentsMargins(0, 8, 0, 0)
        grid.setHorizontalSpacing(0)
        grid.setVerticalSpacing(0)

        # Main plot with custom time axis; no title (the file's name is over
        # it) and no autoscale button (Show all is beside it)
        self.freq_axis_item = FrequencyAxisItem(orientation="left")
        self.time_axis_item = TimeAxisItem(orientation="bottom")
        self.time_axis_item.enableAutoSIPrefix(False)
        self.view = SpectrumView()  # (the plot's vb)
        self._move_view = self.view.mouseDragEvent  # (what a drag does with most tools)
        self.plot_item = self.graphics_widget.addPlot(
            row=0, col=0, viewBox=self.view, enableMenu=False,
            axisItems={"left": self.freq_axis_item, "bottom": self.time_axis_item},
        )
        self.plot_item.hideButtons()
        self.plot_item.setLabel("left", "Frequency (MHz)")
        self.plot_item.getAxis("left").setWidth(self.AXIS_WIDTH)
        self.plot_item.getAxis("bottom").setHeight(self.AXIS_HEIGHT)

        # Image item for the spectrum data
        self.image_item = pg.ImageItem()
        # Each screen pixel shows the mean of its samples (View menu)
        self.image_item.setAutoDownsample(True)
        self.plot_item.addItem(self.image_item)

        # Store the current LUT
        self._current_lut = None
        self._transparent_lut = None
        self._build_lut(self._cmap)

        grid.setColumnSpacing(0, 12)
        self.colorbar_plot = self.graphics_widget.addPlot(row=0, col=1, axisItems={"right": ValueAxis("right")})
        self.colorbar_plot.hideButtons()
        self.colorbar_plot.setMenuEnabled(False)
        self.colorbar_plot.hideAxis("left")
        self.colorbar_plot.showAxis("right")
        self.colorbar_plot.getAxis("bottom").setHeight(self.AXIS_HEIGHT)
        self.colorbar_plot.getAxis("bottom").setStyle(showValues=False, tickLength=0, tickAlpha=0)
        self.colorbar_plot.getAxis("right").setWidth(44)  # (then as its values need)
        self.colorbar_plot.setFixedWidth(self.COLORBAR_STRIP + 44)
        self.colorbar_vb = self.colorbar_plot.vb
        self.colorbar_vb.setMouseEnabled(x=False, y=False)
        self.colorbar_vb.setXRange(0, 1, padding=0)

        # Create vertical gradient image for colorbar
        self.colorbar_image = pg.ImageItem()
        self.colorbar_vb.addItem(self.colorbar_image)

        # Initialize colorbar gradient immediately
        # Use (1, 256) shape - ImageItem displays rows as X and cols as Y
        gradient_data = np.arange(256, dtype=np.uint8).reshape(1, 256)
        self.colorbar_image.setImage(gradient_data, autoLevels=False)
        self.colorbar_image.setLookupTable(self._current_lut)
        self.colorbar_image.setLevels([0, 255])
        self.colorbar_image.setRect(pg.QtCore.QRectF(0, 0, 1, 255))
        self.colorbar_vb.setYRange(0, 255, padding=0)

        # Colorbar axis labels
        self.colorbar_axis = self.colorbar_plot.getAxis("right")

        # The flagged share of each channel (automatic RFI flags), when on
        self.flag_plot = self.graphics_widget.addPlot(row=0, col=2)
        self.flag_plot.hideButtons()
        self.flag_plot.setYLink(self.plot_item)
        self.flag_plot.hideAxis("left")
        self.flag_plot.getAxis("bottom").setHeight(self.AXIS_HEIGHT)
        self.flag_plot.setXRange(0, 100, padding=0)
        # (90 px wide: only the ends labelled, and its name under them)
        self.flag_plot.getAxis("bottom").setTicks([[(0, "0"), (100, "100%")], []])
        self.flag_plot.getAxis("bottom").setStyle(hideOverlappingLabels=False)
        self.flag_plot.setMouseEnabled(x=False, y=False)
        self.flag_plot.setMaximumWidth(0)
        self.flag_plot.hide()

        # The name of the time axis, with the date ("UTC · 2022-03-28")
        self.date_label = pg.LabelItem("", justify="center")
        self.share_label = pg.LabelItem("", justify="center")
        for column, label in ((0, self.date_label), (2, self.share_label)):
            label.setMaximumHeight(18)
            self.graphics_widget.addItem(label, row=1, col=column)

        # The crosshair at the cursor and a chip beside it with the time,
        # frequency and value there
        self.cross_v = pg.InfiniteLine(angle=90, movable=False)
        self.cross_h = pg.InfiniteLine(angle=0, movable=False)
        self.chip = pg.TextItem(anchor=(0, 0))
        for item in (self.cross_v, self.cross_h, self.chip):
            item.setZValue(50)
            self.plot_item.addItem(item, ignoreBounds=True)
            item.hide()

        # (the profiles' own plots do without a GL surface each)
        pg.setConfigOption("useOpenGL", False)

        self.plot_item.vb.sigXRangeChanged.connect(lambda *_: self.timesInView.emit())
        self.plot_item.vb.sigRangeChanged.connect(lambda *_: self._read_again())
        self.plot_item.vb.sigResized.connect(lambda *_: self._say_place())
        # Connect mouse events
        self.graphics_widget.viewport().installEventFilter(self)
        self.image_item.scene().sigMouseMoved.connect(self._on_mouse_move)
        self.image_item.scene().sigMouseClicked.connect(self._on_mouse_click)

        layout.addWidget(self.graphics_widget)

    def _say_place(self):
        """(What is about its times is drawn exactly under it.)"""
        view, plot = self.graphics_widget, self.plot_item.vb.sceneBoundingRect()
        left, right = (view.mapFromScene(corner).x() for corner in (plot.topLeft(), plot.topRight()))
        self.plotPlaced.emit(left, view.width() - right)

    def _build_lut(self, cmap_name):
        """Build a 256-color LUT from a matplotlib colormap."""
        try:
            import numpy as np

            mpl_cmap = plt.get_cmap(cmap_name)
            lut = np.zeros((256, 4), dtype=np.ubyte)
            for i in range(256):
                r, g, b, a = mpl_cmap(i / 255.0)
                lut[i] = [int(r * 255), int(g * 255), int(b * 255), int(a * 255)]
            self._current_lut = lut

            # Pre-calculate transparent LUT: index 0 is transparent, 1-255 is colormap
            trans_lut = np.zeros((256, 4), dtype=np.ubyte)
            trans_lut[0] = [0, 0, 0, 0]  # Transparent
            for i in range(1, 256):
                # Map 1-255 to colormap indices 0-255
                idx = int((i - 1) * 255.0 / 254.0)
                trans_lut[i] = lut[idx]
            self._transparent_lut = trans_lut

        except Exception as e:
            logger.warning(f"Failed to build LUT for {cmap_name}: {e}")
            # Fallback to grayscale
            gray = np.array([[i, i, i, 255] for i in range(256)], dtype=np.ubyte)
            self._current_lut = gray

            trans_gray = np.zeros((256, 4), dtype=np.ubyte)
            trans_gray[0] = [0, 0, 0, 0]
            for i in range(1, 256):
                idx = int((i - 1) * 255.0 / 254.0)
                trans_gray[i] = gray[idx]
            self._transparent_lut = trans_gray

    def _update_colorbar(self):
        """Update the colorbar gradient."""
        if not hasattr(self, "colorbar_image") or self._current_lut is None:
            return
        try:
            # Use (1, 256) shape - ImageItem displays rows as X and cols as Y
            gradient_data = np.arange(256, dtype=np.uint8).reshape(1, 256)
            self.colorbar_image.setImage(gradient_data, autoLevels=False)
            self.colorbar_image.setLookupTable(self._current_lut)
            self.colorbar_image.setLevels([0, 255])
        except Exception as e:
            logger.warning(f"Failed to update colorbar: {e}")

    def _named_values(self):
        """The values to name beside the colorbar: round ones, each at least a
        tenth of the bar from the next, and zero before any near it."""
        low, high = float(self._vmin), float(self._vmax)
        if not high > low:
            return [low]
        if self._scale_mode == "Log" and 0 < 10 * low <= high:
            return log_ticks(math.log10(low), math.log10(high), 1.0, apart=0.15)
        values = round_steps(low, high, 6)
        if self._scale_mode != "Linear" and low >= 0:  # (the small ones have more of the bar than their share)
            top = math.floor(math.log10(high))
            values += [v for k in range(top - 3, top + 1) for m in (1, 2, 5) if low < (v := m * 10.0**k) < high]
        zero = float(self._apply_scaling(0.0)) if low <= 0 <= high else -1.0
        chosen, last = [], 2.0
        for value in sorted(values, reverse=True):
            place = float(self._apply_scaling(value))
            if min(last - place, abs(place - zero) if value else 1.0) > 0.099:
                chosen.append(value)
                last = place
        return chosen

    def _update_colorbar_labels(self):
        """Update colorbar Y axis to show vmin/vmax range with correct scale."""
        if not hasattr(self, "colorbar_vb") or self._vmin is None:
            return
        try:
            values = self._named_values()
            places = self._apply_scaling(np.array(values))
            ticks = [(float(place) * 255.0, text) for place, text in zip(places, value_texts(values))]

            self.colorbar_axis.setTicks([ticks])
            # As wide as its longest value ("4.18 × 10¹⁰"): pyqtgraph hides a
            # tick value that runs past the axis rather than cut it
            widest = max(value_width(text, tick_font()) for _, text in ticks)
            width = self.colorbar_axis.style["tickTextOffset"][0] + math.ceil(widest) + 4
            self.colorbar_axis.setLabel(self.values_name, **name_style(self._theme_palette()))
            if self.values_name:
                width += math.ceil(self.colorbar_axis.label.boundingRect().height()) - 2
            if width != self.colorbar_axis.width():
                self.colorbar_axis.setWidth(width)
                self.colorbar_plot.setFixedWidth(self.COLORBAR_STRIP + width)

            # Set the colorbar rect and range in NORMALIZED [0, 255] space
            # This prevents overflow in ViewBox if vmin/vmax are very large
            self.colorbar_image.setRect(pg.QtCore.QRectF(0, 0, 1, 255))
            self.colorbar_vb.setYRange(0, 255, padding=0)
        except Exception as e:
            logger.warning(f"Failed to update colorbar labels: {e}")

    def set_data(self, data, time_axis=None, freq_axis=None):
        """Set data and optional time and frequency axes."""
        self._data, self._looked = data, None
        self._time_axis = time_axis
        self._freq_axis = freq_axis
        self._make_layouts()

    # An uneven axis is drawn with up to this many cells, so that its narrowest
    # samples have some each, while the image drawn stays under GRID_PIXELS
    GRID_CELLS = 4096
    GRID_PIXELS = 50_000_000

    def _make_layouts(self):
        """Where the samples of the data are along time and frequency, the
        frequencies on a linear or a logarithmic axis as asked."""
        data, freq_axis = self._data, self._freq_axis
        cells = min(self.GRID_CELLS, self.GRID_PIXELS // max(data.shape[1], 1))
        time_layout = _AxisLayout(self._time_axis, data.shape[0], cells)
        if freq_axis is None:  # (the file gives none: channels by their number)
            self._log_freq, self._freq_unit = False, "Channel"
            self._layouts = (time_layout, _AxisLayout(None, data.shape[1]))
            return
        freqs = np.asarray(freq_axis, dtype=np.float64)
        wanted = self._freq_scale == "log" or (self._freq_scale == "auto" and prefers_logarithmic(freqs))
        self._log_freq = wanted and can_be_logarithmic(freqs)
        known = freqs[np.isfinite(freqs)]
        self._freq_unit = "kHz" if known.size and np.abs(known).max() < 1 else "MHz"
        columns = len(time_layout.grid[0]) if time_layout.grid is not None else data.shape[0]
        cells = min(self.GRID_CELLS, self.GRID_PIXELS // max(columns, 1))
        self._layouts = (
            time_layout,
            _AxisLayout(np.log10(freqs) if self._log_freq else freqs, data.shape[1], cells),
        )

    def frequency_scale(self):
        """The frequency axis of the data shown: "log" or "linear"."""
        return "log" if self._log_freq else "linear"

    def set_frequency_scale(self, mode):
        """The frequency axis: "linear", "log", or "auto": logarithmic for
        channels that crowd toward the low end of more than a decade
        (prefers_logarithmic). The part of the spectrum in view stays."""
        self._freq_scale = mode
        if self._data is None or self._layouts is None:
            return
        was = self._log_freq
        (x0, x1), (y0, y1) = self.plot_item.vb.viewRange()
        whole = self._extent is None or y1 - y0 >= 0.999 * self._extent[3]
        shown = (self._freq_at(y0), self._freq_at(y1))
        self._make_layouts()
        if self._log_freq == was:
            return
        self.forget_drift()
        self.draw_spectrum()
        low, high = self._layouts[1].extent()
        if not whole:
            # The frequencies that were in view, where they are now
            floor = self._freq_at(low)
            y0, y1 = (self._y_of(max(f, floor)) for f in shown)
            low, high = float(np.clip(y0, low, high)), float(np.clip(y1, low, high))
        if high > low:
            self.plot_item.vb.setRange(xRange=(x0, x1), yRange=(low, high), padding=0)

    def _y_of(self, freq):
        """Where a frequency (MHz) is along the frequency axis."""
        return float(np.log10(max(freq, 1e-300))) if self._log_freq else float(freq)

    def _freq_at(self, y):
        """The frequency (MHz) at a position along the frequency axis."""
        return float(10.0**y) if self._log_freq else float(y)

    def draw_spectrum(self):
        """Render the dynamic spectrum using PyQtGraph (GPU accelerated)."""
        if self._data is None:
            return

        self._vmin, self._vmax = self._limits()

        self.limitsFound.emit()

        image = self._to_lut_indices(self._data)
        step = max(1, int(np.ceil(max(image.shape) / 128)))
        self._thinned = image[::step, ::step].reshape(-1)
        self._judge_lightness()
        time_layout, freq_layout = self._layouts
        blocks = [(t, f) for t in time_layout.parts() for f in freq_layout.parts()]
        items = self._image_items(len(blocks))
        for item, ((tsel, x0, x1, tflip), (fsel, y0, y1, fflip)) in zip(items, blocks):
            block = self._take(image, tsel, 0)
            block = self._take(block, fsel, 1)
            # Shown with time and frequency increasing
            if tflip:
                block = block[::-1, :]
            if fflip:
                block = block[:, ::-1]
            item.setImage(drawable(block), autoLevels=False)
            item.setLookupTable(self._transparent_lut)
            item.setLevels([0, 255])
            item.setRect(pg.QtCore.QRectF(x0, y0, x1 - x0, y1 - y0))
        self._draw_overlay(blocks)
        only = float(freq_layout.centers[0]) if len(freq_layout.centers) == 1 else None
        self.freq_axis_item.set_scale(self._log_freq, 1000.0 if self._freq_unit == "kHz" else 1.0, only)
        self._draw_boxes()
        self._draw_selected_box()
        self._draw_share()

        (x_low, x_high), (y_low, y_high) = time_layout.extent(), freq_layout.extent()
        width, height = x_high - x_low, y_high - y_low
        self._extent = (x_low, width, y_low, height)
        self._setup_time_axis()
        # Other data (a page, a file): show all of it; the same data redrawn
        # (a mask, a scale) keeps the view. In view at least: 1 second, or four of
        # the shortest samples if these are shorter; 1 MHz (a decade), or four of the
        # narrowest channels
        self.view.set_whole(
            ((float(x_low), float(x_low + width)), (float(y_low), float(y_low + height))),
            (min(1.0, float(width), 4 * time_layout.finest()), min(1.0, float(height), 4 * freq_layout.finest())),
        )

        # Update colorbar with current colormap and values
        self._update_colorbar()
        self._update_colorbar_labels()

        self._apply_canvas_theme_colors()
        self._align_share_plot()
        self._mark_profile()
        self._read_again()
        self.drawn.emit()

    # Values sampled for the percentile limits (enough for stable limits), and with
    # AUTO, which looks at the channels, too
    LIMIT_SAMPLES, AUTO_SAMPLES = 1_000_000, 150_000
    # Values converted to LUT indices at a time (bounds temporary memory)
    CHUNK = 1_000_000

    def _limits(self):
        """(vmin, vmax) for the scaling option, from the finite values (a
        random sample of them for percentiles on large data)."""
        data = self._data
        if self._smart_scale == "Manual" and self._vmin_manual is not None and self._vmax_manual is not None:
            return self._vmin_manual, self._vmax_manual
        percent = PERCENTILES.get(self._smart_scale, (0.0, 100.0))  # (Manual without values)
        if percent == (0.0, 100.0):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)  # all NaN
                low, high = np.nanmin(data), np.nanmax(data)
            return (0.0, 1.0) if not np.isfinite(low) else (float(low), float(high))
        flat = self._sample()
        if flat.size == 0:
            return 0.0, 1.0
        low, high = np.percentile(flat, percent)
        if self._smart_scale == AUTO:
            high = max(high, self._look().top)
        return float(low), float(high)

    def _sample(self):
        """The finite values that the range is taken from (with AUTO not those of
        the channels with interference), or of large data a random sample of them."""
        flat, random = self._data.reshape(-1), np.random.default_rng(0)
        if self._smart_scale == AUTO:
            clear, (times, channels) = np.flatnonzero(self._look().clear), self._data.shape
            if times * len(clear) > 2 * self.AUTO_SAMPLES:  # (all of fewer are read as fast)
                time, channel = np.divmod(random.integers(0, times * len(clear), self.AUTO_SAMPLES), len(clear))
                flat = flat[time * channels + clear[channel]]
            else:
                flat = self._data[:, clear].reshape(-1)
        elif flat.size > self.LIMIT_SAMPLES:
            flat = flat[random.integers(0, flat.size, self.LIMIT_SAMPLES)]
        return flat[np.isfinite(flat)]

    def clear_channels(self):
        """The channels that the range is taken from: with AUTO those without
        interference (spectra_range.py), else all."""
        if self._smart_scale != AUTO:
            return np.ones(self._data.shape[1], bool)
        return self._look().clear

    def values_told(self):
        """The values that the histogram is of: those that the range is taken from
        (among those of strong interference the Sun's would be a single bar)."""
        clear = self.clear_channels()
        return self._data if clear.all() else self._data[:, clear]

    def _look(self):
        if self._looked is None:
            self._looked = look_at(self._data)
        return self._looked

    def _to_lut_indices(self, data):
        """``data`` scaled to LUT indices: 1-255 for values, 0 (transparent)
        for NaN; converted in blocks, so the only full-size array is the
        uint8 result."""
        flat = data.reshape(-1)
        out = np.empty(flat.size, np.uint8)
        for start in range(0, flat.size, self.CHUNK):
            block = flat[start : start + self.CHUNK]
            nan = ~np.isfinite(block)
            norm = self._apply_scaling(np.where(nan, self._vmin, block))
            # Scale to [1, 255] for LUT indexing (reserve 0 for NaN)
            indices = (norm * 254.0 + 1.5).astype(np.uint8)
            indices[nan] = 0
            out[start : start + self.CHUNK] = indices
        return out.reshape(data.shape)

    def _judge_lightness(self):
        """Whether the image as shown is mostly light (its mean luminance
        over half): the crosshair and the marks are then dark, else light, so
        they differ from the image in brightness on any colormap and with any
        colour vision (as tools.preview.contrast_colors does for images)."""
        light, sample = False, self._thinned[self._thinned > 0]  # (0: NaN, not drawn)
        if self._current_lut is not None and sample.size:
            rgb = np.asarray(self._current_lut, np.float64)[sample, :3] / 255.0
            light = float((rgb @ [0.2126, 0.7152, 0.0722]).mean()) > 0.5
        if light != self._image_is_light:
            self._image_is_light = light
            self._recolour_marks()

    @staticmethod
    def _take(image, selector, axis):
        """``image``'s samples along ``axis``: a slice (a stretch) or the
        grid's sample per cell (-1: empty, transparent)."""
        if isinstance(selector, slice):
            return image[selector, :] if axis == 0 else image[:, selector]
        out = np.take(image, np.clip(selector, 0, None), axis=axis)
        empty = selector < 0
        if empty.any():
            if axis == 0:
                out[empty, :] = 0
            else:
                out[:, empty] = 0
        return out

    def set_overlay(self, overlay):
        """A tint over the samples: each one's flagged share (0..1, the
        data's shape), or None."""
        self._overlay = overlay

    def _draw_overlay(self, blocks):
        for item in self._overlay_items:
            self.plot_item.removeItem(item)
        self._overlay_items = []
        overlay = self._overlay
        if overlay is None or self._data is None or overlay.shape != self._data.shape:
            return
        # 0: clear .. 255: fully flagged (a cyan tint, more opaque the more flagged)
        lut = np.zeros((256, 4), np.ubyte)
        lut[:, :3] = (0, 229, 255)
        lut[:, 3] = (np.arange(256) * 0.65).astype(np.ubyte)
        values = np.clip(np.nan_to_num(overlay) * 255, 0, 255).astype(np.uint8)
        for (tsel, x0, x1, tflip), (fsel, y0, y1, fflip) in blocks:
            block = self._take(self._take(values, tsel, 0), fsel, 1)
            if tflip:
                block = block[::-1, :]
            if fflip:
                block = block[:, ::-1]
            item = pg.ImageItem(drawable(block), autoLevels=False)
            item.setLookupTable(lut)
            item.setLevels([0, 255])
            item.setAutoDownsample(self._auto_downsample)
            item.setRect(pg.QtCore.QRectF(x0, y0, x1 - x0, y1 - y0))
            item.setZValue(5)
            self.plot_item.addItem(item)
            self._overlay_items.append(item)

    def set_channel_share(self, share, freqs):
        """The flagged share of each channel (beside the spectrum, sharing
        its frequency axis), or None to hide it."""
        self._share = None if share is None or freqs is None else (np.asarray(share), np.asarray(freqs))
        self._draw_share()

    def _draw_share(self):
        plot = self.flag_plot
        plot.clear()
        # (room at the right for the half of "100%" that sticks out)
        shown = self._share is not None
        self.graphics_widget.ci.layout.setContentsMargins(0, 8, 14 if shown else 0, 0)
        self._style_label(self.share_label, "Flagged" if shown else "")
        self.share_label.setMaximumWidth(90 if shown else 0)
        if not shown:
            plot.hide()
            plot.setMaximumWidth(0)
            return
        share, freqs = self._share
        order = np.argsort(freqs)
        # (beside the spectrum: on its frequency axis)
        heights = np.asarray(freqs, dtype=np.float64)[order]
        if self._log_freq:
            heights = np.log10(np.clip(heights, 1e-300, None))
        plot.plot(
            share[order] * 100, heights,
            pen=pg.mkPen(get_palette(getattr(self.main_window, "current_theme", "dark"))["curve"], width=1.5),
        )
        plot.setMaximumWidth(90)
        plot.show()
        self._align_share_plot()

    def _align_share_plot(self):
        """The strip's plot area level with the spectrum's: a bottom axis
        of the same height, so a frequency is at the same height in both."""
        if self.flag_plot.isVisible():
            self.flag_plot.getAxis("bottom").setHeight(self.AXIS_HEIGHT)

    def set_boxes(self, boxes, color="#3ddc84"):
        """Dashed outlines of regions (x0, x1, f0, f1): the times and the
        frequencies of their first and last samples (their numbers when the
        data has no axes)."""
        self._box_specs = (list(boxes), color)
        self._draw_boxes()

    def _box_rect(self, box):
        """A region's rectangle in the view: around its samples as they are
        drawn, whichever way an axis runs (what is beyond the page is not)."""
        x0, x1, f0, f1 = box
        sides = []
        for layout, ends in zip(self._layouts, ((x0, x1), (self._y_of(f0), self._y_of(f1)))):
            first, last = (layout.index(end, clip=True) for end in sorted(ends))
            sides.append((float(layout.lo[first]), float(layout.hi[last])))
        (x0, x1), (y0, y1) = sides
        return x0, y0, x1 - x0, y1 - y0

    def _draw_boxes(self):
        for item in self._boxes:
            self.plot_item.vb.removeItem(item)
        self._boxes = []
        boxes, color = self._box_specs
        for box in boxes:
            item = QtWidgets.QGraphicsRectItem(*self._box_rect(box))
            item.setPen(pg.mkPen(color, width=1.5, style=Qt.DashLine))
            item.setZValue(6)
            self.plot_item.vb.addItem(item)
            self._boxes.append(item)

    def set_selected_box(self, box):
        """A solid highlighted outline of the selected region (x0, x1, f0,
        f1), or None."""
        self._selected_spec = box
        self._draw_selected_box()

    def _draw_selected_box(self):
        box = self._selected_spec
        if getattr(self, "_selected_item", None) is not None:
            self.plot_item.vb.removeItem(self._selected_item)
            self._selected_item = None
        if box is not None:
            item = QtWidgets.QGraphicsRectItem(*self._box_rect(box))
            item.setPen(pg.mkPen("#ffcc00", width=2.5))
            item.setZValue(7)
            self.plot_item.vb.addItem(item)
            self._selected_item = item

    def _image_items(self, count):
        """``count`` image items: the main one and further ones (removed
        when no longer needed)."""
        while len(self._extra_items) < count - 1:
            item = pg.ImageItem()
            item.setAutoDownsample(self._auto_downsample)
            self.plot_item.addItem(item)
            self._extra_items.append(item)
        while len(self._extra_items) > count - 1:
            self.plot_item.removeItem(self._extra_items.pop())
        return [self.image_item] + self._extra_items

    def set_auto_downsample(self, enabled):
        """Each screen pixel the mean of its samples (or a subset of them)."""
        self._auto_downsample = enabled
        for item in [self.image_item] + self._extra_items:
            item.setAutoDownsample(enabled)

    def _index_at(self, x, y, clip=False):
        """(time index, frequency index) of the sample at view position
        (x, y); None outside the data or in a gap, unless ``clip``."""
        time_layout, freq_layout = self._layouts
        ti, fi = time_layout.index(x, clip), freq_layout.index(y, clip)
        if ti is None or fi is None:
            return None
        return ti, fi

    def sample_at(self, pos):
        """(time index, frequency index) of the sample at ``pos`` of the scene, None beside
        the spectrum or in a gap."""
        if self._data is None or not self.view.sceneBoundingRect().contains(pos):
            return None
        point = self.view.mapSceneToView(pos)
        return self._index_at(point.x(), point.y())

    def in_view(self):
        """(the times, the frequencies) in view, as the numbers of the samples shown; None
        while that is all of them."""
        if self._data is None or self.view.is_whole():
            return None
        seen = tuple(layout.between(*ends) for layout, ends in zip(self._layouts, self.view.viewRange()))
        return seen if all(len(numbers) for numbers in seen) else None

    def _sample_labels(self, ti, fi, least=(2, 3)):
        """The time and the frequency of sample (ti, fi) of the data shown, as words."""
        return sample_labels(self._time_axis, self._freq_axis, ti, fi, least)

    def _sample_values(self, ti, fi):
        """(time in MJD seconds, frequency in MHz or NaN if the file gives
        none) of sample (ti, fi)."""
        freq = float("nan") if self._freq_axis is None else float(self._freq_axis[fi])
        return float(self._time_axis[ti]), freq

    def _apply_scaling(self, data):
        """Apply intensity scaling (Linear/Log/Sqrt/Gamma) and return normalized float [0, 1]."""
        vmin, vmax = self._vmin, self._vmax
        if vmax == vmin:  # (by enough to tell apart, however large)
            vmax = vmin + max(1e-9, abs(vmin) * 1e-9)

        # Clip and normalize to [0, 1]
        data_clipped = np.clip(data, vmin, vmax)
        data_norm = (data_clipped - vmin) / (vmax - vmin)

        if self._scale_mode == "Log":
            steep = log_steepness(vmin, vmax)
            data_norm = np.log1p(steep * data_norm) / np.log1p(steep)
        elif self._scale_mode == "Sqrt":
            data_norm = np.sqrt(data_norm)
        elif self._scale_mode == "Gamma":
            data_norm = np.power(data_norm, self._gamma)

        return data_norm

    def _setup_time_axis(self):
        """The time axis in UTC, its name with the date, or the first and the last;
        by sample number without times."""
        ax = self.time_axis_item
        ax.numbered = self._time_axis is None
        ax.picture = None  # (drawn again, though the view may stay)
        ax.update()
        self._date_text = "Sample"
        if self._time_axis is not None and len(self._time_axis):
            try:
                self._date_text = time_axis_name(self._time_axis[0], self._time_axis[-1])
            except (OverflowError, ValueError) as e:
                logger.warning(f"The times are no dates: {e}")
        self._style_date_label()

    def suited_scale(self):
        """The scale the data opens in: "Linear", or "Log" where that would
        leave it black."""
        return "Log" if dark_in_linear(self._sample(), *self._limits()) else "Linear"

    def set_scale_mode(self, mode):
        """Set the intensity scaling mode."""
        self._scale_mode = mode
        self.draw_spectrum()

    def set_gamma(self, gamma):
        """Set gamma value for Gamma scaling."""
        self._gamma = gamma
        if self._scale_mode == "Gamma":
            self.draw_spectrum()

    def set_cmap(self, cmap_name):
        """Set the colormap."""
        self._cmap = cmap_name
        self._build_lut(cmap_name)  # Rebuild LUT
        self._update_colorbar()  # Update colorbar gradient
        if self._data is not None:
            # Re-apply LUT to current image
            for item in [self.image_item] + self._extra_items:
                item.setLookupTable(self._transparent_lut)
            self._judge_lightness()
            self.drawn.emit()

    def colours(self):
        """(the colormap, the norm the values go through): Matplotlib's, for the
        histogram of the values."""
        from .spectra_figures import norm_of

        return plt.get_cmap(self._cmap), norm_of(self._scale_mode, self._gamma, self._vmin, self._vmax)

    STRIP_ROWS = 128  # of a picture of a longer part, at most

    def picture_of(self, data):
        """``data`` ((time, freq), its channels those of the data shown) as a small
        QImage in the colours of the plot, a column for each of its times, each
        channel at its place along the frequency axis."""
        layout = self._layouts[1]
        low, high = layout.extent()
        rows = min(self.STRIP_ROWS, max(len(layout.centers), 64))
        at = high - (np.arange(rows) + 0.5) * (high - low) / rows
        nearest = np.clip(np.searchsorted(layout.lo_sorted, at, "right") - 1, 0, None)
        picture = self._to_lut_indices(data[:, layout.order[nearest]])
        picture[:, at > layout.hi_sorted[nearest]] = 0  # (a gap between channels)
        # (the four bytes of a colour as one number: ten times as fast)
        rgba = np.take(np.ascontiguousarray(self._transparent_lut).view(np.uint32), picture.T)
        return QImage(rgba.data, rgba.shape[1], rgba.shape[0], 4 * rgba.shape[1], QImage.Format_RGBA8888).copy()

    def ground(self):
        """The colour under what is hidden: of the image's own lightness, whatever
        the theme, so that on a dark image it is dark."""
        return get_palette("light" if self._image_is_light else "dark")["surface"]

    # -------------------------- ROI Selector ------------------------------------
    def enable_roi_selector(self, enable, callback=None):
        """Enable or disable ROI selection mode: a drag with the left button
        draws a region (``callback``), a click emits regionClicked. Scrolling
        and the other buttons zoom and move the view as ever."""
        self.roi_callback = callback
        if enable == self.roi_active:
            return  # (its handlers are, or are not, in place already)
        self.roi_active = enable

        if enable:
            self.setCursor(Qt.CrossCursor)

            # Initialize selection state
            self._roi_start = None
            self._roi_rect_item = None

            # Save original mouseDragEvent before overriding
            self._orig_mouseDragEvent = self.plot_item.vb.mouseDragEvent

            # A click is for the regions, not for the profiles
            self.plot_item.scene().sigMouseClicked.disconnect(self._on_mouse_click)
            self.plot_item.scene().sigMouseClicked.connect(self._roi_click)

            # Override mouseDragEvent — this is what PyQtGraph actually calls
            # during click-and-drag operations (not mouseMoveEvent)
            self.plot_item.vb.mouseDragEvent = self._roi_drag_event
        else:
            self.setCursor(Qt.ArrowCursor)

            # Restore normal mouse behavior
            self.plot_item.scene().sigMouseClicked.disconnect(self._roi_click)
            self.plot_item.scene().sigMouseClicked.connect(self._on_mouse_click)
            self.plot_item.vb.mouseDragEvent = self._orig_mouseDragEvent

            # Remove visual rects if exist
            if hasattr(self, "_roi_rect_item") and self._roi_rect_item is not None:
                self.plot_item.vb.removeItem(self._roi_rect_item)
                self._roi_rect_item = None
            if hasattr(self, "_roi_border_item") and self._roi_border_item is not None:
                self.plot_item.vb.removeItem(self._roi_border_item)
                self._roi_border_item = None

    def _roi_click(self, event):
        """A plain left click in region mode (a drag never comes here)."""
        if self.roi_active and event.button() == Qt.LeftButton and not event.double():
            point = self.plot_item.vb.mapSceneToView(event.scenePos())
            self._work(event.scenePos(), over=True)
            self.regionClicked.emit(point.x(), point.y())

    def _work(self, pos, over=False):
        """A tool is at work there (what lies over the plot makes way)."""
        self.workingAt.emit(pos.x(), pos.y())
        if over:
            self.workOver.emit()

    def _roi_drag_event(self, ev, axis=None):
        """Handle the full drag lifecycle for ROI selection.

        PyQtGraph's ViewBox calls mouseDragEvent (not mouseMoveEvent) for
        click-and-drag operations.  The event has:
          - ev.isStart()  → first call of the drag
          - ev.isFinish() → final call (button released)
          - ev.scenePos() → current scene position
          - ev.buttonDownScenePos() → scene position where button was pressed
        """
        if axis is not None or ev.button() != Qt.LeftButton:
            self._orig_mouseDragEvent(ev, axis)
            return

        ev.accept()
        self._work(ev.scenePos(), over=ev.isFinish())

        # Current mouse position in data (view) coordinates
        pos = self.plot_item.vb.mapSceneToView(ev.scenePos())

        if ev.isStart():
            # Use buttonDownScenePos to get the *exact* click location.
            # isStart() fires only after the mouse has moved past a drag
            # threshold, so ev.scenePos() would be offset from the click.
            start_pos = self.plot_item.vb.mapSceneToView(ev.buttonDownScenePos())
            self._roi_start = (start_pos.x(), start_pos.y())

            # Remove any stale rect
            if self._roi_rect_item is not None:
                self.plot_item.vb.removeItem(self._roi_rect_item)

            # Create two rects for a "Neon Cyan" effect
            self._roi_border_item = QtWidgets.QGraphicsRectItem(
                start_pos.x(), start_pos.y(), 0, 0
            )
            # Deep navy thick border for glow/contrast
            self._roi_border_item.setPen(pg.mkPen("#001133", width=4.5))

            self._roi_rect_item = QtWidgets.QGraphicsRectItem(
                start_pos.x(), start_pos.y(), 0, 0
            )
            # Neon Cyan main line
            self._roi_rect_item.setPen(pg.mkPen(MARK, width=2.5))

            # Clip the ViewBox so child items don't paint outside
            from PyQt5.QtWidgets import QGraphicsItem

            self.plot_item.vb.setFlag(QGraphicsItem.ItemClipsChildrenToShape, True)

            self.plot_item.vb.addItem(self._roi_border_item)
            self.plot_item.vb.addItem(self._roi_rect_item)

        if self._roi_start is None:
            return

        x0, y0 = self._roi_start
        x1, y1 = pos.x(), pos.y()

        # Clip coordinates to the current view range so the rect
        # never extends beyond the axes
        view_range = self.plot_item.vb.viewRange()
        x1 = max(view_range[0][0], min(view_range[0][1], x1))
        y1 = max(view_range[1][0], min(view_range[1][1], y1))

        # Update visual rectangle (handles any drag direction)
        rx = min(x0, x1)
        ry = min(y0, y1)
        rw = abs(x1 - x0)
        rh = abs(y1 - y0)

        if self._roi_rect_item is not None:
            self._roi_rect_item.setRect(rx, ry, rw, rh)
        if hasattr(self, "_roi_border_item") and self._roi_border_item is not None:
            self._roi_border_item.setRect(rx, ry, rw, rh)

        if ev.isFinish():
            # --- Drag finished: process the selection ---
            self._roi_start = None

            # Remove visual rects
            if self._roi_rect_item is not None:
                self.plot_item.vb.removeItem(self._roi_rect_item)
                self._roi_rect_item = None
            if hasattr(self, "_roi_border_item") and self._roi_border_item is not None:
                self.plot_item.vb.removeItem(self._roi_border_item)
                self._roi_border_item = None

            # Ensure proper order
            if x0 > x1:
                x0, x1 = x1, x0
            if y0 > y1:
                y0, y1 = y1, y0

            self._process_roi_selection(x0, x1, y0, y1)

    def _process_roi_selection(self, x0, x1, y0, y1):
        """Process the ROI selection and call callback."""
        if self._data is None or self.roi_callback is None:
            return

        try:
            # Corners to samples (either axis may decrease)
            ta, fa = self._index_at(x0, y0, clip=True)
            tb, fb = self._index_at(x1, y1, clip=True)
            idx_time_min, idx_time_max = sorted((ta, tb))
            idx_freq_min, idx_freq_max = sorted((fa, fb))

            # Trigger callback
            self.roi_callback(idx_time_min, idx_time_max, idx_freq_min, idx_freq_max)

        except Exception as e:
            logger.error(f"ROI selection error: {e}")

    # ----------------------------- Profile Mode ---------------------------------
    def enable_cross_section(self, enable):
        """Profile mode: a click shows the profiles through the sample."""
        self.cross_section_active = enable
        self.setCursor(Qt.CrossCursor if enable else Qt.ArrowCursor)

    # --------------------- Drift Rate / Time Marker -----------------------------
    def enable_drift(self, enable):
        """Drift-rate mode: click the start and the end of a burst, or drag from one
        to the other."""
        if enable != self.drift_active:
            self.view.mouseDragEvent = self._drift_drag if enable else self._move_view
        self.drift_active = enable
        self.forget_drift()
        self.setCursor(Qt.CrossCursor if enable else Qt.ArrowCursor)

    def _drift_drag(self, ev, axis=None):
        """A line drawn with the left button held: it begins where the button went down,
        follows the pointer (_on_mouse_move) and is measured where it is let go. The other
        buttons, and the axes, move the view as ever."""
        if axis is not None or ev.button() != Qt.LeftButton:
            self._move_view(ev, axis)
            return
        ev.accept()
        begun = ev.buttonDownScenePos(Qt.LeftButton)
        if ev.isStart():
            self.drawing = False
        if not self.drawing and (ev.scenePos() - begun).manhattanLength() >= MIN_ZOOM_BOX:
            self.drawing = True
            self.forget_drift()
            self._drift_end(begun)
        if not ev.isFinish():
            return
        self._work(ev.scenePos(), over=True)
        if not self.drawing:  # (a click that took its time, the second one maybe)
            self._drift_end(begun)
        elif len(self._drift_points) == 1:  # (else it was given up on the way, or began in a gap)
            self._drift_end(ev.scenePos(), beyond=True)
        self.drawing = False

    def _drift_end(self, pos, beyond=False):
        """An end of the line at ``pos`` of the scene, if a sample is there; one ``beyond``
        the edge is at the edge."""
        if beyond or self.sample_at(pos) is not None:
            point = self.view.mapSceneToView(pos)
            (x0, x1), (y0, y1) = self.view.viewRange()
            self._drift_click(min(max(point.x(), x0), x1), min(max(point.y(), y0), y1))

    def _clear_drift(self):
        for item in self._drift_items:
            self.plot_item.vb.removeItem(item)
        self._drift_items = []
        self._drift_line = None

    def forget_drift(self):
        """Nothing measured, nor half measured."""
        self._drift_points = []
        self._clear_drift()

    def cancel_drift(self):
        """Forget the start clicked when the end is not yet; whether there
        was one to forget."""
        half = len(self._drift_points) == 1
        if half:
            self.forget_drift()
        return half

    def _stretch_drift(self, x, y):
        """The line of the measurement, from the start clicked to (x, y)."""
        x1, y1 = self._drift_points[0]
        if self._drift_line is None:
            self._drift_line = pg.PlotDataItem(pen=self._mark_pen(1.5, Qt.DashLine))
            self.plot_item.vb.addItem(self._drift_line, ignoreBounds=True)
            self._drift_items.append(self._drift_line)
        self._drift_line.setData([x1, x], [y1, y])

    def _drift_click(self, x, y):
        if len(self._drift_points) != 1:
            self.forget_drift()  # (a new measurement)
        self._drift_points.append((x, y))
        (t1, f1) = self._drift_points[0]
        if len(self._drift_points) == 1:
            dot = pg.ScatterPlotItem([t1], [f1], size=9, brush=self._mark_pen(1).color(), pen=None)
            self.plot_item.vb.addItem(dot)
            self._drift_items.append(dot)
            self.driftBegun.emit()
            return
        (t2, f2) = self._drift_points[1]
        self._clear_drift()
        line = pg.PlotDataItem(
            [t1, t2], [f1, f2], pen=self._mark_pen(2.5),
            symbol="o", symbolSize=9, symbolBrush=self._mark_pen(1).color(), symbolPen=None,
        )
        self.plot_item.vb.addItem(line)
        self._drift_items.append(line)
        self.driftMeasured.emit(t1, self._freq_at(f1), t2, self._freq_at(f2))

    def _mark_pen(self, width, style=Qt.SolidLine):
        """The pen of a mark, in the colour that shows on the image."""
        return pg.mkPen(mark_colour(self._image_is_light), width=width, style=style)

    def _recolour_marks(self):
        """The image has turned light, or dark: what is marked on it follows."""
        colour = self._mark_pen(1).color()
        if self._time_marker is not None:
            self._time_marker.setPen(self._mark_pen(1.5, Qt.DashLine))
        for item in self._drift_items:
            if item is self._drift_line:
                item.setPen(self._mark_pen(1.5, Qt.DashLine))
            elif isinstance(item, pg.PlotDataItem):
                item.setPen(self._mark_pen(2.5))
                item.setSymbolBrush(colour)
            else:
                item.setBrush(colour)
        if self._profile_mark is not None:
            self._profile_mark.setBrush(colour)

    def mark_time(self, t):
        """A dashed line at time ``t`` (None removes it)."""
        if self._time_marker is not None:
            self.plot_item.vb.removeItem(self._time_marker)
            self._time_marker = None
        if t is not None:
            self._time_marker = pg.InfiniteLine(pos=t, angle=90, pen=self._mark_pen(1.5, Qt.DashLine))
            self.plot_item.vb.addItem(self._time_marker)

    def time_marked(self):
        """Whether a time is marked (mark_time)."""
        return self._time_marker is not None

    def center_on(self, t):
        """Center the view on time ``t``, at the current zoom; when all of
        the data is in view, zoomed to five minutes or 200 samples of it."""
        (x0, x1), _ = self.plot_item.vb.viewRange()
        width = x1 - x0
        if self._extent is not None and width >= 0.99 * self._extent[1]:
            width = min(width, max(300.0, 200 * width / max(1, self._data.shape[0])))
        self.plot_item.vb.setXRange(t - width / 2, t + width / 2, padding=0)

    def _on_mouse_click(self, event):
        """A left click (not a drag) on a sample: for the Profile and Drift
        tools, and for whoever wants its time (samplePicked). A double-click goes
        closer; it is that only while no tool wants the clicks."""
        if event.button() != Qt.LeftButton or self._data is None:
            return
        if event.double() and not self.cross_section_active:
            if not self.drift_active and self.view.sceneBoundingRect().contains(event.scenePos()):
                if self._picked:
                    self.pickTakenBack.emit()
                self.view.go_closer(event.scenePos(), farther=bool(event.modifiers() & Qt.ShiftModifier))
            return  # (nor does a drift end where it has begun)
        self._picked = False
        point = self.plot_item.vb.mapSceneToView(event.scenePos())
        sample = self._index_at(point.x(), point.y())
        if sample is None:
            return
        if self.drift_active or self.cross_section_active:
            self._work(event.scenePos(), over=True)
        if self._time_axis is not None:
            self._picked = True
            self.samplePicked.emit(*self._sample_values(*sample))
        if self.drift_active:
            self._drift_click(point.x(), point.y())
        elif self.cross_section_active:
            self.show_profiles(*sample)

    # ------------------------------- Profiles -----------------------------------
    def show_profiles(self, ti, fi):
        """The light curve and the spectrum through sample (``ti``, ``fi``),
        in the profile window that follows the clicks, or in a new one."""
        from .spectra_profile import ProfileWindow, profiles_at

        window = self._follower
        with busy("Plotting the profile…", self) if window is None else contextlib.nullcontext():
            if window is None:
                window = self._follower = ProfileWindow(self.main_window)
                window.followed.connect(lambda on: self._follow(window, on))
            window.show_profiles(*profiles_at(self, ti, fi))
            self._profiled = window.spot
            if window in self._popups:
                window.raise_()
            else:
                self.show_popup(window)
        self._mark_profile()
        self.profileTaken.emit(ti, fi)

    def profile_sample(self):
        """The sample of the data shown where the last profiles were taken, None if
        that is not among them."""
        if self._profiled is None or self._data is None:
            return None
        return self._index_at(self._profiled[0], self._y_of(self._profiled[1]))

    def raise_profiles(self):
        """The window with the last profiles in front, opened again if it was
        closed; None if their point is not among the data shown any more."""
        if self._follower is None:
            sample = self.profile_sample()
            if sample is None:
                return None
            self.show_profiles(*sample)
        bring_forward(self._follower)
        return self._follower

    def renew_profiles(self):
        """The data shown changed (cleaned, averaged, a longer part of the
        file): so do the curves in the window that follows the clicks."""
        if self._follower is not None:
            self._follower.renew()

    def forget_profiles(self):
        """Another spectrum is coming: the window that follows the clicks
        keeps its curves, of the file before, until the next click."""
        self._profiled = None
        if self._follower is not None:
            self._follower.spot = None
            self._mark_profile()

    def _follow(self, window, on):
        """The profile ``window`` follows the clicks (then no other does),
        or no longer."""
        if on and self._follower not in (None, window):
            self._follower.follow(False)
        if on:
            self._follower = window
        elif self._follower is window:
            self._follower = None
        self._mark_profile()

    def _mark_profile(self):
        """A cross on the sample whose profiles the window following the
        clicks shows, while that is among the data shown."""
        if self._profile_mark is not None:
            self.plot_item.vb.removeItem(self._profile_mark)
            self._profile_mark = None
        if self._follower is None or self._follower.spot is None or self._data is None:
            return
        x, y = self._follower.spot[0], self._y_of(self._follower.spot[1])
        x_low, width, y_low, height = self._extent
        if x_low <= x <= x_low + width and y_low <= y <= y_low + height:
            self._profile_mark = pg.ScatterPlotItem(
                [x], [y], symbol="+", size=15, brush=self._mark_pen(1).color(), pen=pg.mkPen("#001133", width=0.5),
            )
            self.plot_item.vb.addItem(self._profile_mark, ignoreBounds=True)

    def show_popup(self, window):
        """Show ``window`` (profiles, a comparison): kept until it is
        closed, and closed with the viewer."""
        window.setAttribute(Qt.WA_DeleteOnClose)
        self._popups.append(window)
        window.destroyed.connect(lambda: self._popups.remove(window))
        window.show()

    # ------------------ Mouse Hover: Display Amplitude --------------------------
    def _on_mouse_move(self, pos):
        """The crosshair and its chip at the sample under the cursor; the
        readout (hoverChanged) and its time and frequency (cursorSample)."""
        if self._data is None:
            return
        self._cursor_at = pos

        try:
            mouse_point = self.plot_item.vb.mapSceneToView(pos)
            x, y = mouse_point.x(), mouse_point.y()

            sample = self._index_at(x, y)
            if sample is None or not self.plot_item.vb.sceneBoundingRect().contains(pos):
                self._leave_sample()
                return
            time_idx, freq_idx = self.hovered = sample
            if self.drift_active and len(self._drift_points) == 1:
                self._work(pos)
                self._stretch_drift(x, y)
            time_str, freq_str = self._sample_labels(time_idx, freq_idx)

            val = self._data[time_idx, freq_idx]

            # Emit signal for UI update
            self.hoverChanged.emit(time_str, freq_str, val)
            if self._time_axis is not None:
                self.cursorSample.emit(*self._sample_values(time_idx, freq_idx))
            self._show_crosshair(x, y, val)

        except Exception:  # (raised at every move of the mouse it would bury the window in reports)
            logger.debug("Reading the sample under the cursor failed", exc_info=True)

    def _show_crosshair(self, x, y, val):
        """1px lines through (x, y) and, 8px down and right of it, the chip, shorter
        than the readout: 11:35:36 · 120.20 MHz · 0.791. Where it would be cut off
        it is left of (x, y) or above, and as far in as it has to be."""
        if np.isfinite(val):
            value = value_text(val, 3)
        else:
            value = self.why_blank(*self.hovered) if self.why_blank else "no data"
        time_str, freq_str = self._sample_labels(*self.hovered, least=(0, 2))
        self.chip.setText(f"{time_str} · {freq_str} · {value}")
        self.cross_v.setPos(x)
        self.cross_h.setPos(y)
        (x0, x1), (y0, _) = self.view.viewRange()
        px, py = self.view.viewPixelSize()
        size = self.chip.textItem.boundingRect().size()
        wide, high = size.width() * px, size.height() * py
        left = x + 8 * px
        if left + wide > x1:
            left = x - 8 * px - wide if x - 8 * px - wide >= x0 else max(x0, x1 - wide)
        top = y - 8 * py if y - 8 * py - high >= y0 else y + 8 * py + high
        self.chip.setPos(left, top)
        for item in (self.cross_v, self.cross_h, self.chip):
            item.show()

    def _hide_crosshair(self):
        for item in (self.cross_v, self.cross_h, self.chip):
            item.hide()

    def _read_again(self):
        """The readout of the sample under the cursor, which rests while the
        data or the view changed."""
        if self._cursor_at is not None and self._extent is not None:
            self._on_mouse_move(self._cursor_at)

    def _leave_sample(self):
        """The cursor is on no sample."""
        self.hovered = None
        self._hide_crosshair()
        self.hoverChanged.emit("", "", float("nan"))

    def leaveEvent(self, event):
        self._cursor_at = None
        self._leave_sample()
        super().leaveEvent(event)

    def eventFilter(self, _viewport, event):
        return self._data is not None and self.view.of_the_viewport(event)

    def release_gl(self):
        """Drop the OpenGL viewport (on closing, while the application is
        alive): the font engines' glyph caches made in its context are
        freed now, not when the application is destroyed, where freeing
        them crashes."""
        try:
            self.graphics_widget.useOpenGL(False)
        except Exception:
            pass

    def keyPressEvent(self, event):
        """Arrow keys move the view a tenth of its width or height (as in
        SolarViewer), and Home shows all, once the plot has the focus: a slider or a
        field has its own use for them."""
        steps = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, 1), Qt.Key_Down: (0, -1)}
        if self._data is None or event.key() not in (*steps, Qt.Key_Home):
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key_Home:
            self.view.show_whole()
        else:
            self.view.move(*steps[event.key()])
        event.accept()

    def picture(self):
        """The spectrum with its axes as it is seen, as a QImage, without what is at the pointer."""
        view = self.graphics_widget
        image = QImage(view.size() * view.devicePixelRatioF(), QImage.Format_RGB32)
        image.setDevicePixelRatio(view.devicePixelRatioF())
        image.fill(QColor(self._theme_palette()["canvas"]))
        self._hide_crosshair()
        painter = QPainter(image)
        painter.setRenderHints(view.renderHints())
        view.render(painter, QRectF(view.rect()), view.rect())
        painter.end()
        self._read_again()
        return image

    def clear_plot(self):
        """Show nothing (no file open)."""
        self.image_item.clear()
        self._data = None
        self._mark_profile()
        self.mark_time(None)
        self.plot_item.vb.setBackgroundColor(None)
        self.set_boxes([])
        self.set_selected_box(None)
        self._cursor_at = None
        self._leave_sample()
        self.date_label.setText("")
        self.drawn.emit()

    def _theme_palette(self):
        return _palette_around(self)

    def _style_label(self, label, text):
        label.setText(text, color=self._theme_palette()["text_3"], size=f"{FONT_CAPTION}pt")

    def _style_date_label(self):
        self._style_label(self.date_label, getattr(self, "_date_text", ""))

    def _apply_canvas_theme_colors(self):
        """As every plot (ui/plot_theme.py), but on the ground of the main window's
        picture: the image's only frame is a 1px edge."""
        p = self._theme_palette()
        self.graphics_widget.setBackground(p["canvas"])

        edge = p["line"]
        for axis in (
            self.plot_item.getAxis("left"),
            self.plot_item.getAxis("bottom"),
            self.colorbar_axis,
            self.flag_plot.getAxis("bottom"),
        ):
            style_axis(axis, p)
        self.colorbar_plot.getAxis("bottom").setPen(pg.mkPen(None))
        unit = self._freq_unit
        self.plot_item.getAxis("left").setLabel(
            text="Channel" if unit == "Channel" else f"Frequency ({unit})", **name_style(p)
        )
        self.colorbar_axis.setLabel(self.values_name, **name_style(p))
        self.plot_item.vb.setBorder(pg.mkPen(edge, width=1))
        self.flag_plot.vb.setBorder(pg.mkPen(edge, width=1))
        self._style_date_label()
        self._style_label(self.share_label, self.share_label.text)

        # The crosshair: text at 55%; the chip on the ground at 86% (the
        # dark theme's colours over a dark image, the light theme's over
        # a light one, whatever the theme)
        over = get_palette("light" if self._image_is_light else "dark")
        # Masked and flagged pixels (NaN, not drawn) show the plot's ground,
        # never a white box on a dark image
        self.plot_item.vb.setBackgroundColor(self.ground() if self._data is not None else None)
        ink, ground = over["text"], over["canvas"]
        line = QColor(ink)
        line.setAlphaF(0.55)
        for item in (self.cross_v, self.cross_h):
            item.setPen(pg.mkPen(line, width=1))
        self.view.set_ink(ink)
        ground = QColor(ground)
        ground.setAlphaF(0.86)
        self.chip.fill = pg.mkBrush(ground)
        self.chip.border = pg.mkPen(None)
        self.chip.setColor(ink)
        self.chip.setFont(tick_font())


class StripTimes:
    """Where the samples of a file are across the strip of it: at their times, as in
    the spectrum over it, so that a night between two days' samples is as wide in
    both. Places are fractions of the strip's width."""

    COLUMNS = 2000  # as many the strip's picture has at most
    UNEVEN = 1.5  # a spacing so many times the typical one makes a file unevenly spaced

    def __init__(self, times):
        self.count = len(times)
        self._edges = None  # (where each sample begins, where it ends), of a file unevenly spaced
        steps = np.diff(times)
        half = (times[-1] - times[0]) / max(self.count - 1, 1) / 2 or 0.5
        self.low, self.high = float(times[0] - half), float(times[-1] + half)
        if len(steps) and steps.max() > self.UNEVEN * np.median(steps):
            layout = _AxisLayout(times, self.count)
            self.low, self.high = layout.extent()
            self._edges = self.place(layout.lo), self.place(layout.hi)

    def place(self, when):
        """The place of a time, or of an array of times; outside the file not from 0 to 1."""
        return (when - self.low) / (self.high - self.low)

    def span(self, start, stop):
        """(where the sample ``start`` begins, where the last before ``stop`` ends)."""
        if self._edges is None:
            return start / self.count, stop / self.count
        return self._edges[0][min(start, self.count - 1)], self._edges[1][max(stop, 1) - 1]

    def sample(self, place):
        """The number of the sample at ``place``, or of the nearest in a gap."""
        if self._edges is None:
            return min(self.count - 1, max(0, int(place * self.count)))
        begins, ends = self._edges
        before = max(0, int(np.searchsorted(begins, place, "right")) - 1)
        after = min(before + 1, self.count - 1)
        return after if place > ends[before] and begins[after] - place < place - ends[before] else before

    def edge(self, place):
        """How many samples are before ``place``, to the nearest."""
        if self._edges is None:
            return round(place * self.count)
        return int(np.searchsorted((self._edges[0] + self._edges[1]) / 2, place))

    def columns(self, data, step=1):
        """``data`` ((time, channel), a row for every ``step`` samples) in columns of
        equal times, each with the brightest of its samples, so that short bursts
        stay; without values where nothing was measured."""
        if self._edges is None:
            block = max(1, -(-len(data) // self.COLUMNS))
            shown = data[::block].copy()
            for i in range(1, block):  # (row by row: reduceat, column by column, takes far longer)
                rows = data[i::block]
                np.fmax(shown[: len(rows)], rows, out=shown[: len(rows)])
            return shown
        begins, ends = (edges[::step][: len(data)] for edges in self._edges)
        ends = begins + step * (ends - begins)
        edges = np.arange(self.COLUMNS + 1) / self.COLUMNS
        row = np.maximum(np.searchsorted(begins, edges, "right") - 1, 0)
        first = row + (edges >= ends[row])  # (the row at a column's left edge; after a gap begins, the next)
        empty = (edges[:-1] >= ends[row[:-1]]) & (np.searchsorted(begins, edges[1:]) <= first[:-1])
        with np.errstate(invalid="ignore"):
            shown = np.fmax.reduceat(data, np.minimum(first[:-1], len(data) - 1), axis=0)
        shown[empty] = np.nan
        return shown


def overview_image(data, freqs=None, percentiles=None):
    """A QImage of the overview ``data``, (freq, time), of a file: its channels, at
    ``freqs``, with the highest at the top whichever way the file lists them, each
    against its median, in inferno. The range is that between two ``percentiles`` of
    the values, or that which a spectrum opens with (spectra_range.py); linear, or
    logarithmic where that would leave it black."""
    if freqs is not None:
        data = data[np.argsort(freqs, kind="stable")]
    data = _over_medians(data)
    finite = data[np.isfinite(data)]
    if percentiles is None:
        low, high = range_of(data.T)
    else:
        low, high = np.percentile(finite, percentiles) if finite.size else (0.0, 1.0)
    if high <= low:
        high = low + 1e-9
    with np.errstate(invalid="ignore"):
        norm = np.clip((data - low) / (high - low), 0, 1)
    if dark_in_linear(finite, low, high):
        norm = np.log1p(log_steepness(low, high) * norm) / np.log1p(log_steepness(low, high))
    norm = np.nan_to_num(norm, nan=0.0)
    lut = (plt.get_cmap("inferno")(np.linspace(0, 1, 256))[:, :3] * 255).astype(np.uint8)
    rgb = np.ascontiguousarray(lut[(norm[::-1] * 255).astype(np.uint8)])
    h, w = rgb.shape[:2]
    return QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()


def _over_medians(data):
    """``data`` (freq, time) with each channel divided by its median; or
    less its median, where some are below zero (decibels, a background
    subtracted): a ratio would turn those upside down."""
    median = _channel_medians(data.T)
    if (median < 0).any():
        return data - median[:, None]
    zero = median == 0
    if zero.any():  # (mostly gaps filled with zeros: that of the rest)
        median[zero] = _channel_medians(np.where(data[zero] > 0, data[zero], np.nan).T)
    return data / median[:, None]


class OverviewStrip(QWidget):
    """The whole file in a strip under the spectrum, in its colours (``show_as``)
    or in some of its own: veiled, but for the part shown, outlined. A click or a
    drag moves the outline; on release it asks for that time (seekRequested, its
    place). Dragging an edge of the outline changes how much it holds (resizeRequested,
    on release). Places are fractions of its width (StripTimes).

    Painted with QPainter (never a Matplotlib blit, which misplaces
    sub-rectangles at fractional display scales)."""

    seekRequested = pyqtSignal(float)  # a place, 0..1
    resizeRequested = pyqtSignal(float, float)  # the outline's new start and end, places

    EDGE = 5  # px either side of an outline's edge that grab it

    VEIL = 0.55  # the black's opacity over the parts not shown

    def __init__(self, parent=None):
        super().__init__(parent)
        self._overview = None  # (the file's overview, (freq, time), its frequencies), what own_image is made of
        self._image = None  # that, once it was wanted
        self._as_plot = None  # (one in the colours of the spectrum over it, the ground of that), if it is to be so
        self._percentiles = (1.0, 99.0)  # the limits of the colours of its own
        self._view = (0.0, 1.0)  # the part shown: the places where it begins and ends
        self._drag = None  # while dragging: True (moving), "left" or "right" (an edge)
        self._span = ""  # "12.5 h", "3 days"
        self._image_times = []  # (its place, whether it is the active one) of each
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click or drag to go to a time. Drag an edge of the outline to show more or less")

    def set_span(self, seconds):
        """The file's length, for the words over it ("Whole file · 12.5 h")."""
        there = seconds is not None and np.isfinite(seconds) and seconds > 0
        self._span = length_text(seconds) if there else ""
        self.update()

    def set_image_times(self, marks):
        """A thin line where each image on screen in SolarViewer is: ``marks``
        of (its place, whether it is the active one)."""
        if marks != self._image_times:
            self._image_times = marks
            self.update()

    def set_full_data(self, data, freqs=None):
        """The file's overview, (freq, time), its channels at ``freqs``; None: no file."""
        self._overview = None if data is None or not data.size else (data, freqs)
        self._image = None
        self.update()

    def set_percentiles(self, low, high):
        """The percentiles of the values that are the ends of the strip's own
        colours (1 and 99 by default)."""
        self._percentiles = (float(low), float(high))
        self._image = None
        self.update()

    def own_image(self):
        """The file in colours of the strip's own (None: no file)."""
        if self._image is None and self._overview is not None:
            self._image = overview_image(*self._overview, self._percentiles)
        return self._image

    def show_as(self, image=None, ground=None):
        """Show the QImage ``image`` of the whole file, on this ``ground``, in the
        colours of the spectrum; or, without one, in its own."""
        self._as_plot = None if image is None else (image, ground)
        self.update()

    def drawer(self):
        """What draws the small picture of the file for the recent list, on a
        thread (ui/previews.py); None with no file."""
        from ..ui.previews import HEIGHT, WIDTH

        overview = self._overview
        if overview is None:
            return None
        return lambda: overview_image(*overview).scaled(
            WIDTH, HEIGHT, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

    def update_view_percent(self, start_pct, end_pct):
        """Outline the part shown, between two places."""
        self._view = (max(0.0, start_pct), min(1.0, end_pct))
        self.update()

    def paintEvent(self, event):
        from PyQt5.QtCore import QRectF
        from PyQt5.QtGui import QPainter, QPainterPath, QPen

        p = _palette_around(self)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 4, 4)
        painter.setClipPath(clip)
        there = self._overview is not None
        image, ground = self._as_plot if there and self._as_plot is not None else (self.own_image(), p["canvas"])
        painter.fillRect(rect, QColor(ground))
        if there:
            painter.drawImage(rect, image)

        # The veil, but over the part shown: black whatever the theme, as
        # the image's own ground is, so that it dims and never greys it
        veil = QColor(Qt.black)
        veil.setAlphaF(self.VEIL)
        over_image = get_palette("dark")
        x0 = rect.left() + self._view[0] * rect.width()
        x1 = rect.left() + self._view[1] * rect.width()
        whole = self._view[1] - self._view[0] >= 0.999
        if not whole:
            painter.fillRect(QRectF(rect.left(), rect.top(), x0 - rect.left(), rect.height()), veil)
            painter.fillRect(QRectF(x1, rect.top(), rect.right() - x1, rect.height()), veil)
            # The outline, 2px inside the part (at least 4px wide)
            if x1 - x0 < 4:
                x0, x1 = (x0 + x1) / 2 - 2, (x0 + x1) / 2 + 2
            painter.setClipping(False)
            painter.setPen(QPen(QColor(over_image["knob"]), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(QRectF(x0 + 1, rect.top() + 1, x1 - x0 - 2, rect.height() - 2))
            painter.setClipPath(clip)

        # Where the images are, the active one's line over the others'
        for place, active in sorted(self._image_times, key=lambda mark: mark[1]):
            colour = QColor(MARK)
            colour.setAlphaF(1.0 if active else 0.5)
            painter.fillRect(QRectF(round(rect.left() + place * rect.width()), rect.top(), 1, rect.height()), colour)

        # What it is
        if there:
            painter.setFont(text_font(FONT_CAPTION))
            text = "Whole file" + (f" · {self._span}" if self._span else "")
            box = painter.fontMetrics().boundingRect(text)
            backing = QColor(Qt.black)
            backing.setAlphaF(self.VEIL)
            painter.setPen(Qt.NoPen)
            painter.setBrush(backing)
            advance = painter.fontMetrics().horizontalAdvance(text)
            painter.drawRoundedRect(QRectF(rect.left() + 3, rect.top() + 3, advance + 10, box.height() + 2), 3, 3)
            painter.setPen(QColor(over_image["text"]))
            painter.drawText(QRectF(rect.left() + 7, rect.top() + 4, rect.width() - 12, box.height()),
                             Qt.AlignLeft | Qt.AlignVCenter, text)

        # The edge
        painter.setClipping(False)
        painter.setPen(QPen(QColor(p["line"]), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, 4, 4)
        painter.end()

    def _fraction(self, x):
        return min(1.0, max(0.0, x / max(1, self.width())))

    def _edge_at(self, x):
        """"left" or "right" when ``x`` is on an edge of the outline."""
        if self._overview is None or self._view[1] - self._view[0] >= 0.999:
            return None
        left, right = (f * self.width() for f in self._view)
        near_left, near_right = abs(x - left), abs(x - right)
        if min(near_left, near_right) > self.EDGE:
            return None
        return "left" if near_left <= near_right else "right"

    def _centre_outline(self, x):
        width = self._view[1] - self._view[0]
        start = min(1.0 - width, max(0.0, self._fraction(x) - width / 2))
        self._view = (start, start + width)
        self.update()

    def _drag_edge(self, x):
        gap = 4.0 / max(1, self.width())  # (never thinner than the outline's minimum)
        start, end = self._view
        if self._drag == "left":
            start = min(self._fraction(x), end - gap)
        else:
            end = max(self._fraction(x), start + gap)
        self._view = (start, end)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._overview is not None:
            self._drag = self._edge_at(event.pos().x()) or True
            if self._drag is True:
                self._centre_outline(event.pos().x())

    def mouseMoveEvent(self, event):
        if self._drag in ("left", "right"):
            self._drag_edge(event.pos().x())
        elif self._drag:
            self._centre_outline(event.pos().x())
        else:
            self.setCursor(
                Qt.SizeHorCursor if self._edge_at(event.pos().x()) else Qt.PointingHandCursor
            )

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._drag:
            drag, self._drag = self._drag, None
            if drag is True:
                self.seekRequested.emit(self._fraction(event.pos().x()))
            else:
                self.resizeRequested.emit(*self._view)
