"""
The histogram under the heading Range: how the values of an image are spread,
with the range of its colours on it, to set that by eye.

The counts of a sample of the values (on a logarithmic scale) are bars, paler
outside the range; under them the colours that the values have in the picture;
and over both the two handles of the range, which are dragged. It spans the bulk
of the values and the range, and no more: it widens as a handle is pushed past
its edge, and narrows again once the range comes back. A double click asks for
the range of the whole image (``fitRequested``). Greyed (a stretch that finds
its own range), it shows the values and their colours without the handles.

It paints itself, so that it is sharp at any display scale and in the theme's
colours without being told.
"""

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QFontMetricsF, QImage, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QSizePolicy, QWidget

from .styles import FONT_CAPTION, RADIUS_S, text_font, theme_manager

SAMPLE = 400_000  # values at most in the histogram: enough for its shape
BAR = 5  # pixels from one bar to the next, about
BARS_HEIGHT, GAP, STRIP = 60, 4, 6  # pixels: the bars, down to the colours, those
KNOB = QSize(8, 12)  # what one takes hold of at the foot of each limit
REACH = 11  # pixels to either side of a limit in which it is taken hold of
# A handle held against the edge pushes the range on: this share of the span
# every PUSH_MS, within PUSH_EDGE pixels of the edge
PUSH_STEP = 0.04
PUSH_MS = 50
PUSH_EDGE = 6
_SUPERSCRIPT = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")


def _short(value):
    """``value`` as it stands beside a handle: four figures, "12340" and
    "1.234 × 10⁹"."""
    digits, _e, power = f"{value:.4g}".partition("e")
    if power and 1 <= abs(value) < 1e7:
        digits = f"{value:.0f}"
    elif power:
        digits = f"{digits} × 10{str(int(power)).translate(_SUPERSCRIPT)}"
    return digits.replace("-", "\N{MINUS SIGN}")


class LevelsHistogram(QWidget):
    """The histogram and the two handles of the range.

    ``set_data(array)`` gives it the image, ``set_range(vmin, vmax)`` what the
    picture shows, ``set_colours(colormap, norm)`` how (without them it has no
    colours). ``rangeEdited(vmin, vmax)`` is sent while a handle is dragged.
    """

    dragStarted = pyqtSignal()  # a handle begins to move
    rangeEdited = pyqtSignal(float, float)  # while it is dragged
    rangeChanged = pyqtSignal(float, float)  # when it is let go
    fitRequested = pyqtSignal()  # a double click: the image's whole range

    def __init__(self, parent=None):
        super().__init__(parent)
        self._values = None  # the sample of the image's values
        self._nothing = "No image"  # what is said in place of the bars
        self._bulk = (0.0, 1.0)  # the values' 0.1-99.9 percentiles
        self._counts = None  # how many values are in each bar; None until they are painted
        self._span = (0.0, 1.0)  # the values from the first bar's left edge to the last one's right
        self._vmin, self._vmax = 0.0, 1.0
        self._colours = None  # (colormap, norm)
        self._strip = None  # the colours as they are painted, until something of them changes
        self._bars_stay = False  # whatever the range is
        self._held = None  # "min" or "max" while a handle is held, "either" where they lie on each other
        self._moved = False  # ... and it has moved
        self._shift = 0.0  # ... which it does this far beside the pointer
        self._over = None  # the one under the pointer

        self.setFixedHeight(BARS_HEIGHT + GAP + STRIP + 4)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setAccessibleName("Histogram of the values")
        self.setToolTip("Drag a handle to set the range of the colours.\nDouble-click for all of it (Full).")
        self._push_timer = QTimer(self)
        self._push_timer.setInterval(PUSH_MS)
        self._push_timer.timeout.connect(self._push)

    def sizeHint(self):
        return QSize(260, self.height())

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
            self._strip = None
            self.update()
            return
        # The bulk of the values, not the one hot pixel: the bars span
        # the 0.1-99.9 percentiles, widened to take in the display range
        # (set_range widens them again if the range goes further)
        low, high = np.percentile(self._values, [0.1, 99.9])
        if not high > low:
            low, high = float(self._values.min()), float(self._values.max())
        self._bulk = (float(low), float(high))
        self._spread(min(low, self._vmin), max(high, self._vmax))

    def _spread(self, low, high):
        """The bars are of the values from ``low`` to ``high``. (They are counted
        as they are painted, once for all that changed until then.)"""
        if not high > low:
            high = low + 1.0
        self._span, self._counts, self._strip = (float(low), float(high)), None, None
        self.update()

    def _fit(self, widen_only=False):
        """Count anew if the bulk of the values and the range need another
        span. With ``widen_only`` (a handle is held: nothing shrinks under the
        pointer), only if the range has left the one there is."""
        if self._values is None or self._bars_stay:
            return
        first, last = self._span
        low, high = min(self._bulk[0], self._vmin), max(self._bulk[1], self._vmax)
        # (a tolerance: the range comes back from the fields rounded, a hair
        # off the edge it was set from)
        slack = max(last - first, high - low) * 1e-5
        wider = low < first - slack or high > last + slack
        narrower = low > first + slack or high < last - slack
        if wider or (narrower and not widen_only):
            self._spread(low, high)

    def set_range(self, vmin, vmax):
        try:
            vmin, vmax = float(vmin), float(vmax)
        except (TypeError, ValueError):
            return
        if np.isfinite(vmin) and np.isfinite(vmax) and (vmin, vmax) != (self._vmin, self._vmax):
            self._vmin, self._vmax = vmin, vmax
            self._fit(widen_only=self._held is not None)
            self.update()

    def hold_bars(self, on):
        """The bars stay as they are counted, while the ranges of other images
        pass, many in a second: only the handles go with them."""
        self._bars_stay = on
        self._fit()

    def set_colours(self, colormap, norm):
        """The colours of the picture: a Matplotlib ``colormap`` and the
        ``norm`` the values go through."""
        self._colours, self._strip = (colormap, norm), None
        self.update()

    def note(self):
        """What is said in place of the bars: "" while there are any."""
        return self._nothing if self._values is None else ""

    def limits_shown(self):
        """Whether the handles are there, to be dragged."""
        return self._values is not None and self.isEnabled()

    # ------------------------------------------------------------ the picture
    def _places(self):
        """(where the first bar begins, how wide each is with its gap, how many
        there are): whole pixels of the screen, so that all are alike and
        sharp. At both ends there is room for half a handle."""
        ratio = self.devicePixelRatioF()
        pitch = max(2, round(BAR * ratio))
        inset = -(-KNOB.width() * ratio // 2)
        bars = max(8, int((self.width() * ratio - 2 * inset) // pitch))
        first = (self.width() * ratio - bars * pitch) // 2
        return first / ratio, pitch / ratio, bars

    def _x_of(self, value):
        first, pitch, bars = self._places()
        low, high = self._span
        return first + (value - low) / (high - low) * pitch * bars

    def _handle_x(self, name):
        """Where a handle stands: for a value beyond the bars, which stay while other
        images pass, at their end."""
        value = self._vmin if name == "min" else self._vmax
        return self._x_of(min(max(value, self._span[0]), self._span[1]))

    def _value_at(self, x):
        first, pitch, bars = self._places()
        low, high = self._span
        return low + (x - first) / (pitch * bars) * (high - low)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._strip = None

    def paintEvent(self, _event):
        painter = QPainter(self)
        colours = theme_manager.palette
        if self._values is None:
            painter.setFont(text_font(FONT_CAPTION))
            painter.setPen(QColor(colours["text_3"]))
            painter.drawText(QRectF(0, 0, self.width(), BARS_HEIGHT), Qt.AlignCenter, self._nothing)
        else:
            self._paint_bars(painter, colours)
        painter.setRenderHint(QPainter.Antialiasing)
        self._paint_strip(painter, colours)
        if self.limits_shown():
            self._paint_handles(painter, colours)
        painter.end()

    def _paint_bars(self, painter, colours):
        first, pitch, bars = self._places()
        if self._counts is None or bars != len(self._counts):  # (there are as many as there is room for)
            # (in double precision: from 1234567 to 1234577 there are fewer single ones than bars, and NumPy refuses)
            self._counts = np.histogram(self._values.astype(float, copy=False), bins=bars, range=self._span)[0]
        heights = np.log10(self._counts + 1.0)
        heights *= BARS_HEIGHT / (heights.max() or 1.0)
        gap = 1 / self.devicePixelRatioF() if pitch * self.devicePixelRatioF() < 8 else 2 / self.devicePixelRatioF()
        inside, outside = QPainterPath(), QPainterPath()
        inside.setFillRule(Qt.WindingFill)
        low, high = self._x_of(self._vmin), self._x_of(self._vmax)
        for bar, height in enumerate(heights):
            if not height:
                continue
            left = first + bar * pitch
            seen = self.isEnabled() and low - 1e-6 <= left + pitch / 2 <= high + 1e-6
            (inside if seen else outside).addRect(QRectF(left, BARS_HEIGHT - max(height, 1.0), pitch - gap, max(height, 1.0)))
        painter.fillPath(outside, QColor(colours["fill_hover" if self.isEnabled() else "fill"]))
        painter.fillPath(inside, QColor(colours["edge"]))

    def _strip_place(self):
        first, pitch, bars = self._places()
        return QRectF(first, BARS_HEIGHT + GAP, pitch * bars, STRIP)

    def _paint_strip(self, painter, colours):
        if self._colours is None and self._values is not None:
            return
        place = self._strip_place()
        shape = QPainterPath()
        shape.addRoundedRect(place, STRIP / 2, STRIP / 2)
        if self._values is None:
            painter.fillPath(shape, QColor(colours["fill"]))
            return
        if self._strip is None:
            self._strip = self._colours_of_the_values(max(1, round(place.width() * self.devicePixelRatioF())))
        if self._strip is None:
            return
        painter.save()
        painter.setClipPath(shape)
        painter.drawImage(place, self._strip)
        painter.restore()

    def _colours_of_the_values(self, count):
        """A picture one pixel high of the colours that the values along the
        bars have; None where they have none."""
        colormap, norm = self._colours
        low, high = self._span
        values = low + (np.arange(count) + 0.5) / count * (high - low)
        try:
            rgba = colormap(norm(values), bytes=True)
        except Exception:  # (a norm that cannot: the bars say enough)
            return None
        pixels = np.ascontiguousarray(np.ma.filled(rgba, 0)[None, :, :], dtype=np.uint8)
        # (a copy: the array goes, the picture stays)
        return QImage(pixels.data, count, 1, 4 * count, QImage.Format_RGBA8888).copy()

    def _paint_handles(self, painter, colours):
        middle = BARS_HEIGHT + GAP + STRIP / 2
        for name in ("min", "max"):
            x = self._handle_x(name)
            painter.setPen(QPen(QColor(colours["text"]), 1.5))
            painter.drawLine(QPointF(x, 0), QPointF(x, middle))
            if name in (self._held, self._over):
                halo = QColor(colours["accent_text"])
                halo.setAlphaF(0.28)
                painter.setPen(Qt.NoPen)
                painter.setBrush(halo)
                painter.drawRoundedRect(self._knob(x, middle).adjusted(-3, -2, 3, 2), 5, 5)
            painter.setPen(QPen(QColor(colours["edge"]), 1))
            painter.setBrush(QColor(colours["knob"]))
            painter.drawRoundedRect(self._knob(x, middle).adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
        if self._moved and self._held in ("min", "max"):
            self._paint_value(painter, colours)

    @staticmethod
    def _knob(x, middle):
        return QRectF(x - KNOB.width() / 2, middle - KNOB.height() / 2, KNOB.width(), KNOB.height())

    def _paint_value(self, painter, colours):
        """The value of the handle that is dragged, beside it: into the range,
        or outside where that has no room."""
        lower = self._held == "min"
        x, text = self._handle_x(self._held), _short(self._vmin if lower else self._vmax)
        font = text_font(FONT_CAPTION, "medium")
        metrics = QFontMetricsF(font)
        size = metrics.horizontalAdvance(text) + 12, metrics.height() + 4
        left = x + 6 if lower else x - 6 - size[0]
        if left < 0:
            left = x + 6
        elif left + size[0] > self.width():
            left = x - 6 - size[0]
        place = QRectF(left, 1, *size)
        painter.setPen(QPen(QColor(colours["line"]), 1))
        painter.setBrush(QColor(colours["overlay"]))
        painter.drawRoundedRect(place.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS_S, RADIUS_S)
        painter.setFont(font)
        painter.setPen(QColor(colours["text"]))
        painter.drawText(place, Qt.AlignCenter, text)

    def changeEvent(self, event):
        self.update()
        super().changeEvent(event)

    # ------------------------------------------------------------- dragging
    def _handle_at(self, x):
        """The handle that a press at ``x`` takes hold of: "min", "max", or
        "either" where they lie on each other; None beside both."""
        if not self.limits_shown():
            return None
        low, high = self._handle_x("min"), self._handle_x("max")
        if min(abs(x - low), abs(x - high)) > REACH:
            return None
        if abs(high - low) < 1:
            return "either"
        return "min" if abs(x - low) < abs(x - high) else "max"

    def _show_over(self, x):
        over = None if x is None else self._handle_at(x)
        if over != self._over:
            self._over = over
            if over:
                self.setCursor(Qt.SizeHorCursor)
            else:
                self.unsetCursor()
            self.update()

    def leaveEvent(self, event):
        if self._held is None:
            self._show_over(None)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        self._held, self._moved = self._handle_at(event.x()), False
        self._from = event.x()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self._values is not None:
            self._held = None
            self._push_timer.stop()
            self.fitRequested.emit()

    def mouseMoveEvent(self, event):
        if self._held is None:
            self._show_over(event.x())
            return
        if not self._moved:
            if event.x() == self._from:
                return
            if self._held == "either":  # (the way it goes says which)
                self._held = "min" if event.x() < self._from else "max"
            self._moved, held, stood = True, self._held, self._handle_x(self._held)
            self.dragStarted.emit()
            if self._held is None:  # (let go meanwhile)
                return
            # (the movie this has stopped for may have had other bars: it is dragged on from where it stands now)
            self._shift = self._handle_x(held) - stood
        value = self._value_at(event.x() + self._shift)
        low, high = self._span
        value = min(max(value, low), high)
        if self._held == "min":
            self._vmin = min(value, self._vmax)
        else:
            self._vmax = max(value, self._vmin)
        self.update()
        self.rangeEdited.emit(self._vmin, self._vmax)
        # Held against the edge, the handle pushes on past it
        if self._at_edge(event.x()):
            if not self._push_timer.isActive():
                self._push_timer.start()
        else:
            self._push_timer.stop()

    def _at_edge(self, x):
        """Whether the pointer at ``x`` is at the edge that the handle held can
        push: the right one for the upper, the left one for the lower."""
        return x >= self.width() - PUSH_EDGE if self._held == "max" else x <= PUSH_EDGE

    def _push(self):
        """One push of the range past the edge (the span widens)."""
        if self._held is None or not self._at_edge(self.mapFromGlobal(QCursor.pos()).x()):
            self._push_timer.stop()
            return
        step = (self._span[1] - self._span[0]) * PUSH_STEP
        if self._held == "max":
            self._vmax += step
        else:
            self._vmin -= step
        self._fit(widen_only=True)
        self.rangeEdited.emit(self._vmin, self._vmax)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            super().mouseReleaseEvent(event)
            return
        self._push_timer.stop()
        moved, self._held, self._moved = self._moved, None, False
        self._show_over(event.x() if self.rect().contains(event.pos()) else None)
        self.update()
        if moved:
            # Let go, it spans the bulk and the range again: a handle pulled in
            # from far out is then easy to place
            self._fit()
            self.rangeChanged.emit(self._vmin, self._vmax)
