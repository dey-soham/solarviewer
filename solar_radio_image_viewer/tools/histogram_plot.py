"""
The histogram of a region (histogram.py), painted: small on the page Measure,
where it keeps up with the region that is moved, and large in a window of its own.
"""

import math

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFontMetricsF, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import QSizePolicy, QWidget

from ..dialogs.form import readable_number
from ..ui.styles import FONT_CAPTION, RADIUS, SPACE_L, SPACE_S, SPACE_XS, text_font, theme_manager
from ..ui.value_rows import true_minus
from .histogram import COLOURS, FLOOR
from .profile_plot import ROW, TICK, round_numbers, scaled

LEAST_BAR = 3  # pixels of a bar and the gap after it: narrower ones have none
SAMPLE = 18  # pixels of a line in the legend
DASHES = {"-": Qt.SolidLine, "--": Qt.DashLine, ":": Qt.DotLine}
ACROSS = 72  # pixels from one number of the values to the next, about
PIXELS = "Pixels"  # what the counts are of


class HistogramPlot(QWidget):
    """The bars of a histogram with what is compared with them. The pointer
    reads how many pixels a bar has."""

    def __init__(self, height, parent=None):
        super().__init__(parent)
        self._histogram = self._bars = None
        self._nothing = ""
        self._logarithmic, self._marks, self._curves, self._over = False, [], (), None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName("Plot of the histogram")

    def show_bars(self, histogram, bars, logarithmic=False, marked=False, curves=()):
        """``bars`` of a ``histogram`` (histogram.Bars and Histogram), ``marked``
        with the lines at its mean, and with ``curves``."""
        self._histogram, self._bars, self._logarithmic, self._nothing = histogram, bars, logarithmic, ""
        self._marks = histogram.marks() if marked else []
        self._curves = [curve for curve in curves if curve.x is not None]
        self.update()

    def show_nothing(self, why):
        self._histogram = self._bars = self._over = None
        self._nothing = why
        self.update()

    # ----------------------------------------------------------- the places
    def _counts_axis(self):
        """The highest count there is room for, and [(a count, its text)] of the scale."""
        tops = [int(self._bars.counts.max()), *(float(np.max(curve.y)) for curve in self._curves if len(curve.y))]
        most = max(1.0, *tops)
        if self._logarithmic:
            most *= 1.6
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

    def _across(self, box, values):
        first, last = self._bars.edges[0], self._bars.edges[-1]
        return box.left() + (np.asarray(values, float) - first) / (last - first) * box.width()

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
        box = self._axes()[0]
        part = (x - box.left()) / box.width()
        return min(int(part * len(self._bars.counts)), len(self._bars.counts) - 1) if 0 <= part <= 1 else None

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
        self._paint_bars(painter, palette, box, most)
        painter.setClipRect(box.adjusted(-1, 0, 1, 1))
        for _name, style, values in self._marks:
            painter.setPen(self._pen_of(palette, style))
            for x in self._across(box, values):
                painter.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
        for curve in self._curves:
            painter.setPen(self._pen_of(palette, curve.name))
            points = zip(self._across(box, curve.x), self._up(box, curve.y, most))
            painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))
        painter.setClipping(False)
        self._paint_legend(painter, palette, box)
        if self._over is not None:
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
        first, last = float(self._bars.edges[0]), float(self._bars.edges[-1])
        by, unit = scaled((first, last), self._histogram.unit)
        under = QRectF(box.left(), box.bottom() + TICK + ROW, box.width(), ROW)
        painter.drawText(under, Qt.AlignCenter, self._histogram.name(unit))
        painter.setPen(QPen(QColor(palette["edge"]), 1))
        foot = round(box.bottom()) + 0.5
        painter.drawLine(QPointF(box.left(), foot), QPointF(box.right(), foot))
        letters = QFontMetricsF(painter.font(), self)
        numbers, texts = round_numbers(first / by, last / by, max(int(box.width() // ACROSS), 2))
        for value, text in zip(numbers, texts):
            x = float(self._across(box, value * by))
            painter.setPen(QPen(QColor(palette["edge"]), 1))
            painter.drawLine(QPointF(round(x) + 0.5, foot), QPointF(round(x) + 0.5, foot + 3))
            width = letters.horizontalAdvance(text) + 2
            left = min(max(x - width / 2, 0.0), self.width() - width)
            painter.setPen(number)
            painter.drawText(QRectF(left, box.bottom() + TICK, width, ROW), Qt.AlignCenter, text)

    def _paint_bars(self, painter, palette, box, most):
        counts = self._bars.counts
        edges = np.round(self._across(box, self._bars.edges)).astype(int)
        tops, foot = self._up(box, counts, most), round(box.bottom())
        gap = 1 if box.width() / len(counts) >= LEAST_BAR else 0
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

    def _paint_reading(self, painter, palette, box, most):
        """How many pixels the bar under the pointer has, and from where to where it goes."""
        count = int(self._bars.counts[self._over])
        first, last = (float(edge) for edge in self._bars.edges[self._over:self._over + 2])
        part = 100 * count / self._histogram.values.size
        rows = [
            f"{count:,} {'pixel' if count == 1 else 'pixels'}" + (f" ({part:.2g}%)" if count else ""),
            true_minus(f"{readable_number(first)} to {readable_number(last)} {self._histogram.unit}".rstrip()),
        ]
        letters = QFontMetricsF(painter.font(), self)
        width, height = max(map(letters.horizontalAdvance, rows)) + 2 * SPACE_S, len(rows) * ROW + 2 * SPACE_XS
        x = float(np.mean(self._across(box, [first, last])))
        left = x + SPACE_S if x + SPACE_S + width <= self.width() else x - SPACE_S - width
        top = min(max(float(self._up(box, count, most)) - height - SPACE_XS, 0.5), box.bottom() - height)
        reading = QRectF(max(left, 0.5), top, width, height)
        painter.setPen(QPen(QColor(palette["line"]), 1))
        painter.setBrush(QColor(palette["overlay"]))
        painter.drawRoundedRect(reading, RADIUS, RADIUS)
        for number, text in enumerate(rows):
            painter.setPen(QColor(palette["text" if number == 0 else "text_2"]))
            painter.drawText(
                QRectF(reading.left() + SPACE_S, reading.top() + SPACE_XS + number * ROW, width, ROW),
                Qt.AlignLeft | Qt.AlignVCenter, text,
            )

    # ----------------------------------------------------------- the pointer
    def _go_over(self, bar):
        if bar != self._over:
            self._over = bar
            self.update()

    def mouseMoveEvent(self, event):
        self._go_over(self._bar_at(event.x()))

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._go_over(None)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._go_over(None)
