"""
The intensity histogram of the inspector: the distribution of the image's
values with the display range on it, to set the range by eye.

A short, wide Matplotlib canvas: the histogram of a sample of the image
(log counts) as bars, those inside the display range in the accent and
the rest neutral, and the two range markers, which drag. Dragging emits
``rangeEdited``. The strip spans the bulk of the values and the range,
and no more: it widens as a marker is pushed past its edge, and narrows
again once the range comes back. A double click asks for the range of
the whole image (``fitRequested``). It is drawn as one whole canvas
(never blitted in parts), so it is right at any display scale. Greyed
(a stretch that finds its own range), it shows the values without the
range: no markers, every bar in the neutral tone.
"""

import numpy as np
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.collections import PolyCollection
from matplotlib.figure import Figure
from PyQt5.QtCore import QEvent, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QCursor, QPalette
from PyQt5.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from .styles import theme_manager

SAMPLE = 400_000  # values at most in the histogram: enough for its shape
BINS = 48
# A marker held against the strip's edge pushes the range on: this share
# of the span every PUSH_MS, within this share of the width of the edge
PUSH_STEP = 0.04
PUSH_MS = 50
PUSH_EDGE = 0.02


class LevelsHistogram(QWidget):
    """The histogram with draggable range markers.

    ``set_data(array)`` gives it the image, ``set_range(vmin, vmax)`` what
    the display shows. ``rangeEdited(vmin, vmax)`` is emitted while a
    marker is dragged.
    """

    dragStarted = pyqtSignal()  # a marker taken hold of
    rangeEdited = pyqtSignal(float, float)  # while a marker is dragged
    rangeChanged = pyqtSignal(float, float)  # when it is let go
    fitRequested = pyqtSignal()  # a double click: the image's whole range

    def __init__(self, parent=None):
        super().__init__(parent)
        self._counts = None
        self._edges = None
        self._vmin = 0.0
        self._vmax = 1.0
        self._drag = None  # "min" or "max" while a marker is dragged
        self._values = None  # the sample of the image's values
        self._nothing = "No image"  # what is said in place of the bars
        self._bulk = (0.0, 1.0)  # the values' 0.1-99.9 percentiles

        self.figure = Figure(figsize=(3, 0.7), dpi=96)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.canvas.setFixedHeight(56)
        self.canvas.setToolTip(
            "Drag the markers to set the range shown.\n"
            "Double-click for the image's whole range (Auto)."
        )
        # At a fractional display scale the widget can be a pixel wider
        # than the figure's bitmap; the gap shows the widget's palette,
        # which Matplotlib sets white. An empty one inherits the theme's.
        self.canvas.setPalette(QPalette())
        self.ax = self.figure.add_axes([0.0, 0.0, 1.0, 1.0])
        self.ax.set_axis_off()
        # What is drawn: the same few things for every image, given its values
        self._bars = PolyCollection([], linewidths=0)  # recoloured as the range moves
        self.ax.add_collection(self._bars, autolim=False)
        self._ground = self.ax.axhline(0, linewidth=1)
        self._markers = tuple(self.ax.axvline(0, linewidth=2, zorder=3) for _ in range(2))
        self._note = self.ax.text(
            0.5, 0.55, "", ha="center", va="center", fontsize=8, transform=self.ax.transAxes
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.canvas)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self._push_timer = QTimer(self)
        self._push_timer.setInterval(PUSH_MS)
        self._push_timer.timeout.connect(self._push)
        self.canvas.mpl_connect("button_press_event", self._on_press)
        self.canvas.mpl_connect("motion_notify_event", self._on_move)
        self.canvas.mpl_connect("button_release_event", self._on_release)
        theme_manager.register_callback(lambda _theme: self._draw(), owner=self)
        self._draw()

    # ------------------------------------------------------------- the data
    def set_data(self, data, vmin=None, vmax=None, nothing="No image"):
        """The image's values (any shape; NaNs and infinities ignored),
        and the range shown with them (else the range stays as it was).
        Without ``data``, ``nothing`` is said in its place."""
        if vmin is not None and vmax is not None:
            try:
                vmin, vmax = float(vmin), float(vmax)
                if np.isfinite(vmin) and np.isfinite(vmax):
                    self._vmin, self._vmax = vmin, vmax
            except (TypeError, ValueError):
                pass
        self._values = None
        self._nothing = nothing
        if data is not None:
            everything = np.asarray(data).ravel(order="K")  # (as it lies in memory: in rows, a large one would be copied)
            values = everything[:: max(1, everything.size // SAMPLE)]
            values = values[np.isfinite(values)]
            if values.size == 0 or values.min() == values.max():
                # (a ratio may have a few values among a million blanks)
                values = everything[np.isfinite(everything)]
            if values.size >= 2 and np.nanmax(values) > np.nanmin(values):
                self._values = values
            else:
                self._nothing = "Every pixel has the same value" if values.size else "Every pixel is blank"
        if self._values is None:
            self._counts = self._edges = None
            self._draw()
            return
        # The bulk of the values, not the one hot pixel: the bins span
        # the 0.1-99.9 percentiles, widened to take in the display range
        # (set_range widens them again if the range goes further)
        low, high = np.percentile(self._values, [0.1, 99.9])
        if not high > low:
            low, high = float(self._values.min()), float(self._values.max())
        self._bulk = (float(low), float(high))
        self._bin(min(low, self._vmin), max(high, self._vmax))
        self._draw()

    def _bin(self, low, high):
        self._counts, self._edges = np.histogram(self._values, bins=BINS, range=(low, high))

    def _fit(self, widen_only=False):
        """Bin the bulk of the values and the range, and no more. With
        ``widen_only`` (a marker is held: the strip does not shrink under
        the pointer), only if the range has left the bins. Whether the
        bins changed."""
        edges = self._edges
        if edges is None or self._values is None:
            return False
        low, high = min(self._bulk[0], self._vmin), max(self._bulk[1], self._vmax)
        # (a tolerance: the range comes back from the Min/Max fields
        # rounded, a hair off the edge it was set from)
        slack = max(edges[-1] - edges[0], high - low) * 1e-5
        wider = low < edges[0] - slack or high > edges[-1] + slack
        narrower = low > edges[0] + slack or high < edges[-1] - slack
        if not (wider or (narrower and not widen_only)):
            return False
        self._bin(low, high)
        return True

    def set_range(self, vmin, vmax):
        try:
            vmin, vmax = float(vmin), float(vmax)
        except (TypeError, ValueError):
            return
        if np.isfinite(vmin) and np.isfinite(vmax) and (vmin, vmax) != (self._vmin, self._vmax):
            self._vmin, self._vmax = vmin, vmax
            # The bins take the range in, and come back to the bulk with
            # it (a preset, Reset, a typed range), but not under a marker
            # that is being dragged
            if self._fit(widen_only=self._drag is not None):
                self._draw()
            else:
                self._place_markers()

    def note(self):
        """What is said in place of the bars: "" while there are any."""
        return self._note.get_text()

    # ------------------------------------------------------------ the picture
    def _draw(self):
        palette = theme_manager.palette
        ax = self.ax
        self.figure.set_facecolor(palette["window"])
        ax.set_facecolor(palette["window"])
        self._ground.set_color(palette["outline"])
        self._note.set_color(palette["text_secondary"])
        empty = self._counts is None
        self._note.set_text(self._nothing if empty else "")
        self._ground.set_ydata([0.02, 0.02] if empty else [0, 0])
        if empty:
            self._bars.set_verts([])
            for marker in self._markers:
                marker.set_visible(False)
            ax.set_xlim(0, 1)
            ax.set_ylim(0, 1)
            self.canvas.draw_idle()
            return
        edges, counts = self._edges, self._counts
        heights = np.log10(counts + 1)
        # The whole range in view: the data's bulk and the markers
        left = min(edges[0], self._vmin)
        right = max(edges[-1], self._vmax)
        span = right - left or 1.0
        ax.set_xlim(left - 0.02 * span, right + 0.02 * span)
        ax.set_ylim(0, (heights.max() or 1.0) * 1.02)

        # Bars a pixel apart: the gap is a fixed share of a bin's width
        self._centres = (edges[:-1] + edges[1:]) / 2
        half = (edges[1] - edges[0]) * 0.43
        ends = np.stack([self._centres - half, self._centres + half], axis=1)
        corners = np.zeros((len(heights), 4, 2))
        corners[:, :, 0] = ends[:, [0, 0, 1, 1]]
        corners[:, 1:3, 1] = heights[:, None]
        self._bars.set_verts(corners)
        for marker in self._markers:
            marker.set_color(palette["slider_handle"])
        self._place_markers()

    def _place_markers(self):
        """Move the range markers and recolour the bars (those inside the
        range in the accent), without drawing the rest again: a drag
        moves them on every mouse event."""
        if self._counts is None:
            return
        palette = theme_manager.palette
        x0, x1 = self.ax.get_xlim()
        if self._vmin < x0 or self._vmax > x1:
            self._draw()  # the view must widen to keep the markers in it
            return
        for marker, value in zip(self._markers, (self._vmin, self._vmax)):
            marker.set_xdata([value, value])
            marker.set_visible(self.isEnabled())
        inside = (self._centres >= self._vmin) & (self._centres <= self._vmax)
        inside &= self.isEnabled()
        self._bars.set_facecolor([palette["highlight_soft" if within else "hist_out"] for within in inside])
        self.canvas.draw_idle()

    def changeEvent(self, event):
        if event.type() == QEvent.EnabledChange:
            self._place_markers()
        super().changeEvent(event)

    # ------------------------------------------------------------- dragging
    def _nearest_marker(self, event):
        if event.xdata is None or self._counts is None:
            return None
        x0, x1 = self.ax.get_xlim()
        tolerance = (x1 - x0) * 0.04
        distances = {"min": abs(event.xdata - self._vmin), "max": abs(event.xdata - self._vmax)}
        marker = min(distances, key=distances.get)
        return marker if distances[marker] <= tolerance else None

    def _on_press(self, event):
        if event.button == 1 and event.dblclick:
            self._drag = None
            self._push_timer.stop()
            self.canvas.setCursor(Qt.ArrowCursor)
            if self._counts is not None:
                self.fitRequested.emit()
            return
        if event.button == 1:
            self._drag = self._nearest_marker(event)
            if self._drag:
                self.canvas.setCursor(Qt.SizeHorCursor)
                self.dragStarted.emit()

    def _on_move(self, event):
        if self._drag is None:
            self.canvas.setCursor(
                Qt.SizeHorCursor if self._nearest_marker(event) else Qt.ArrowCursor
            )
            return
        if event.xdata is None:
            return
        if self._drag == "min":
            self._vmin = min(float(event.xdata), self._vmax)
        else:
            self._vmax = max(float(event.xdata), self._vmin)
        self._place_markers()
        self.rangeEdited.emit(self._vmin, self._vmax)
        # Held against the strip's edge, the marker pushes on past it
        if self._at_edge(event.x):
            if not self._push_timer.isActive():
                self._push_timer.start()
        else:
            self._push_timer.stop()

    def _at_edge(self, x):
        """Whether the pointer at ``x`` (canvas pixels) is at the edge the
        dragged marker can push: the right for max, the left for min."""
        width = self.canvas.width() * self.canvas.devicePixelRatioF()
        if self._drag == "max":
            return x >= width * (1 - PUSH_EDGE)
        return x <= width * PUSH_EDGE

    def _push(self):
        """One push of the range past the strip (the strip widens)."""
        if self._drag is None:
            self._push_timer.stop()
            return
        pos = self.canvas.mapFromGlobal(QCursor.pos())
        inside = self.canvas.rect().contains(pos)
        x = pos.x() * self.canvas.devicePixelRatioF()
        if inside and not self._at_edge(x):
            self._push_timer.stop()
            return
        x0, x1 = self.ax.get_xlim()
        step = (x1 - x0) * PUSH_STEP
        if self._drag == "max":
            self._vmax += step
        else:
            self._vmin -= step
        self._draw()
        self.rangeEdited.emit(self._vmin, self._vmax)

    def _on_release(self, event):
        self._push_timer.stop()
        if self._drag:
            self._drag = None
            # Let go, the strip comes back to the bulk and the range: a
            # marker pulled in from far out is then easy to place
            if self._fit():
                self._draw()
            self.rangeChanged.emit(self._vmin, self._vmax)
