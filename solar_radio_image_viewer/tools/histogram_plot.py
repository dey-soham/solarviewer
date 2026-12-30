"""
The histogram of a region (histogram.py), painted: small on the page Measure,
where it keeps up with the region that is moved, and large in a window of its own.
Its axis is moved as that of every plot: while it moves, the bars go on as they are,
and the values in view are counted in new ones once it rests.
"""

import math

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetricsF, QPainter, QPen, QPolygonF

from ..dialogs.form import readable_number
from ..ui.painted_plot import ROW, PaintedPlot, paint_reading
from ..ui.styles import FONT_CAPTION, SPACE_L, SPACE_S, SPACE_XS, text_font, theme_manager
from ..ui.value_rows import true_minus
from .histogram import AT_ONCE, COLOURS, FLOOR, LOG_ROOM
from .profile_plot import TICK, round_numbers, scaled

LEAST_BAR = 3  # pixels of a bar and the gap after it: narrower ones have none
SAMPLE = 18  # pixels of a line in the legend
DASHES = {"-": Qt.SolidLine, "--": Qt.DashLine, ":": Qt.DotLine}
ACROSS = 72  # pixels from one number of the values to the next, about
PIXELS = "Pixels"  # what the counts are of


class HistogramPlot(PaintedPlot):
    """The bars of a histogram with what is compared with them. The pointer
    reads how many pixels a bar has: in a box beside it, or ``elsewhere``, where
    ``pointed`` says it (as status_line.Word has the words, or nothing).

    ``taken`` is sent when somebody has zoomed or moved it to rest at another part
    of the values, with that (from, to), or None for all of them: in these they are to be
    counted then."""

    pointed = pyqtSignal(object)
    taken = pyqtSignal(object)

    def __init__(self, height, wheel=True, elsewhere=False, parent=None):
        super().__init__("Plot of the histogram", height, wheel, parent)
        self._histogram = self._bars = None
        self._nothing, self._elsewhere = "", elsewhere
        self._logarithmic, self._marks, self._curves = False, [], ()
        self._pointer = self._over = None  # the column that the pointer is at, and the bar there
        self.moves.rested.connect(self._come_to_rest)

    def show_bars(self, histogram, bars, logarithmic=False, marked=False, curves=()):
        """``bars`` of a ``histogram`` (histogram.Bars and Histogram), ``marked``
        with the lines at its mean, and with ``curves``."""
        self._histogram, self._bars, self._logarithmic, self._nothing = histogram, bars, logarithmic, ""
        self._marks = histogram.marks() if marked else []
        self._curves = [curve for curve in curves if curve.x is not None]
        self.view = float(bars.edges[0]), float(bars.edges[-1])
        # (somebody may have typed a wider span than there are values)
        self.whole = min(self.view[0], histogram.whole[0]), max(self.view[1], histogram.whole[1])
        self.moves.follow()
        self.point_at(self._pointer)
        self.update()

    def show_nothing(self, why):
        self._histogram = self._bars = None
        self._nothing = why
        self.moves.cancel()  # (there is nothing left to drag)
        self.point_at(None)
        self.update()

    # ------------------------------------------ what moves it (ui/plot_moves.py)
    def look_at(self, low, high):
        if self._histogram is None:
            return  # (chosen in the menu, which was open as an image came that is blank there)
        if self._histogram.values.size <= AT_ONCE:
            width = np.diff(self._bars.edges[:2])
            self._bars = self._histogram.bars_over(self._bars, (low, high))
            if not np.allclose(np.diff(self._bars.edges[:2]), width):
                self._curves = []  # (they are as high as the bars were)
        super().look_at(low, high)
        self.point_at(self._pointer)

    def _come_to_rest(self):
        if self._histogram is not None:  # (what was moved a moment ago may be gone: the next image is blank there)
            self.taken.emit(None if self.view == self._histogram.whole else self.view)

    def ground(self):
        return self._axes()[0] if self._bars is not None else QRectF()

    # ----------------------------------------------------------- the places
    def _counts_axis(self):
        """The highest count there is room for, and [(a count, its text)] of the scale."""
        tops = [int(self._bars.counts.max()), *(float(np.max(curve.y)) for curve in self._curves if len(curve.y))]
        most = max(1.0, *tops)
        if self._logarithmic:
            most *= LOG_ROOM
            powers = range(math.floor(math.log10(most)) + 1)
            every = math.ceil(len(powers) / max((self.height() - 4 * ROW) // ROW, 2))
            numbers = [10**power for power in powers[::every]]
            if len(powers) < 2:
                numbers += [number for number in (2, 5) if number < most]
        else:
            most *= 1.06
            numbers = round_numbers(0, most, max((self.height() - 3 * ROW) // 30, 2))[0]
            numbers = [round(number) for number in numbers if abs(number - round(number)) < 1e-6]
        return most, [(number, f"{number:,}") for number in numbers]

    def _axes(self):
        """The box of the plot, the highest count and the scale of the counts."""
        most, scale = self._counts_axis()
        letters = QFontMetricsF(text_font(FONT_CAPTION), self)
        left = math.ceil(max(letters.horizontalAdvance(text) for _number, text in scale)) + SPACE_S
        top, foot = max(len(self._legend()), 1) * ROW + SPACE_XS, self.height() - 2 * ROW - TICK
        return QRectF(left, top, max(self.width() - left - 1, 10), max(foot - top, 10)), most, scale

    def _up(self, box, counts, most):
        counts = np.asarray(counts, float)
        if self._logarithmic:
            part = np.log(np.maximum(counts, FLOOR) / FLOOR) / math.log(most / FLOOR)
        else:
            part = counts / most
        return box.bottom() - part * box.height()

    def _bar_at(self, x):
        """The number of the bar over the place ``x`` on the widget, or None."""
        if self._bars is None:
            return None
        place, edges = self.place_at(x), self._bars.edges
        if not self.view[0] <= place <= self.view[1]:
            return None
        bar = int((place - edges[0]) / (edges[-1] - edges[0]) * len(self._bars.counts))
        return min(max(bar, 0), len(self._bars.counts) - 1)

    # ---------------------------------------------------------- the painting
    def paintEvent(self, _event):
        painter, palette = QPainter(self), theme_manager.palette
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(text_font(FONT_CAPTION))
        if self._bars is None:
            painter.setPen(QColor(palette["text_2"]))
            painter.drawText(QRectF(self.rect()), Qt.AlignCenter | Qt.TextWordWrap, self._nothing)
            painter.end()
            return
        box, most, scale = self._axes()
        self._paint_scales(painter, palette, box, most, scale)
        painter.setClipRect(box.adjusted(-1, 0, 1, 1))
        self._paint_bars(painter, palette, box, most)
        for _name, style, values in self._marks:
            painter.setPen(self._pen_of(palette, style))
            for x in self.across(values, box):
                painter.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
        for curve in self._curves:
            painter.setPen(self._pen_of(palette, curve.name))
            points = zip(self.across(curve.x, box), self._up(box, curve.y, most))
            painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))
        self.paint_taken(painter, palette, box)
        painter.setClipping(False)
        self._paint_legend(painter, palette, box)
        if self._over is not None and self.moves.part is None and not self._elsewhere:
            self._paint_reading(painter, palette, box, most)
        painter.end()

    @staticmethod
    def _pen_of(palette, what):
        """Of a curve, by its name, or of a line in the style ``what``."""
        if what in COLOURS:
            return QPen(QColor(palette["curve_colors"][COLOURS[what]]), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        return QPen(QColor(palette["text_2"]), 1.5, DASHES[what], Qt.FlatCap)

    def _paint_scales(self, painter, palette, box, most, scale):
        line, name, number = (QColor(palette[token]) for token in ("line", "text_3", "text_2"))
        for count, text in scale:
            y = round(float(self._up(box, count, most))) + 0.5
            if count:
                painter.setPen(QPen(line, 1))
                painter.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
            painter.setPen(number)
            painter.drawText(QRectF(0, y - ROW / 2, box.left() - SPACE_S + 2, ROW), Qt.AlignRight | Qt.AlignVCenter, text)
        painter.setPen(name)
        painter.drawText(QRectF(0, 0, self.width(), ROW), Qt.AlignLeft | Qt.AlignVCenter, PIXELS)
        first, last = self.view
        by, unit = scaled((first, last), self._histogram.unit)
        under = QRectF(box.left(), box.bottom() + TICK + ROW, box.width(), ROW)
        painter.drawText(under, Qt.AlignCenter, self._histogram.name(unit))
        painter.setPen(QPen(QColor(palette["edge"]), 1))
        foot = round(box.bottom()) + 0.5
        painter.drawLine(QPointF(box.left(), foot), QPointF(box.right(), foot))
        letters = QFontMetricsF(painter.font(), self)
        numbers, texts = round_numbers(first / by, last / by, max(int(box.width() // ACROSS), 2))
        for value, text in zip(numbers, texts):
            x = float(self.across(value * by, box))
            painter.setPen(QPen(QColor(palette["edge"]), 1))
            painter.drawLine(QPointF(round(x) + 0.5, foot), QPointF(round(x) + 0.5, foot + 3))
            width = letters.horizontalAdvance(text) + 2
            left = min(max(x - width / 2, 0.0), self.width() - width)
            painter.setPen(number)
            painter.drawText(QRectF(left, box.bottom() + TICK, width, ROW), Qt.AlignCenter, text)

    def _paint_bars(self, painter, palette, box, most):
        counts = self._bars.counts
        edges = np.round(self.across(self._bars.edges, box)).astype(int)
        tops, foot = self._up(box, counts, most), round(box.bottom())
        gap = 1 if (edges[-1] - edges[0]) / len(counts) >= LEAST_BAR else 0
        ink, lit = QColor(palette["curve"]), QColor(palette["curve"])
        ink.setAlphaF(0.75)
        for number in np.flatnonzero(counts):
            left, right, top = int(edges[number]), int(edges[number + 1]), float(tops[number])
            bar = QRectF(left, min(top, foot - 1), max(right - left - gap, 1), 0)
            bar.setBottom(foot)
            painter.fillRect(bar, lit if number == self._over else ink)

    def _legend(self):
        """What the lines are, in as many lines as that takes over the plot, beside
        what the counts are of: [[(name, how it is drawn, its width)]]."""
        letters = QFontMetricsF(text_font(FONT_CAPTION), self)
        entries = [(name, style) for name, style, _values in self._marks]
        entries += [(curve.name, curve.name) for curve in self._curves]
        lines, room, left = [], self.width() - letters.horizontalAdvance(PIXELS) - SPACE_L, 0
        for name, what in entries:
            width = SAMPLE + SPACE_XS + letters.horizontalAdvance(name) + 1
            if not lines or width > left:
                lines.append([])
                left = room
            lines[-1].append((name, what, width))
            left -= width + SPACE_L
        return lines

    def _paint_legend(self, painter, palette, box):
        """At the right over the plot."""
        for number, line in enumerate(self._legend()):
            x = box.right() - sum(width for *_, width in line) - (len(line) - 1) * SPACE_L
            for name, what, width in line:
                painter.setPen(self._pen_of(palette, what))
                painter.drawLine(QPointF(x, (number + 0.5) * ROW), QPointF(x + SAMPLE, (number + 0.5) * ROW))
                painter.setPen(QColor(palette["text_2"]))
                words = QRectF(x + SAMPLE + SPACE_XS, number * ROW, width, ROW)
                painter.drawText(words, Qt.AlignLeft | Qt.AlignVCenter, name)
                x += width + SPACE_L

    def _read(self):
        """What the bar under the pointer has: (how many pixels, what these are called with
        the part of all that they are, from where to where the bar goes)."""
        count = int(self._bars.counts[self._over])
        first, last = (readable_number(float(edge)) for edge in self._bars.edges[self._over:self._over + 2])
        part = 100 * count / self._histogram.values.size
        part = f" ({readable_number(part, 2 if part < 99.5 else 4, powers=False)}%)" if count else ""  # (99.7% are not all)
        return f"{count:,}", f"{'pixel' if count == 1 else 'pixels'}{part}", true_minus(f"{first} to {last}")

    def _paint_reading(self, painter, palette, box, most):
        count, pixels, values = self._read()
        rows = [f"{count} {pixels}", f"{values} {self._histogram.unit}".rstrip()]
        x = float(np.mean(self.across(self._bars.edges[self._over:self._over + 2], box)))
        above = float(self._up(box, self._bars.counts[self._over], most)) - SPACE_XS
        paint_reading(self, painter, palette, rows, x, above - len(rows) * ROW / 2 - SPACE_XS, away=SPACE_S)

    # ----------------------------------------------------------- the pointer
    def point_at(self, x):
        """The pointer is at the column ``x`` (None: on no bar)."""
        self._pointer, before = x, self._over
        self._over = None if x is None else self._bar_at(x)
        if self._over != before:
            self.update()
        if self._elsewhere:
            count, pixels, values = self._read() if self._over is not None else ("",) * 3
            self.pointed.emit(((self._histogram.quantity, values, self._histogram.unit), ("", count, pixels)) if count else ())

    def mouseMoveEvent(self, event):
        self.point_at(event.x())

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.point_at(None)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.point_at(None)
