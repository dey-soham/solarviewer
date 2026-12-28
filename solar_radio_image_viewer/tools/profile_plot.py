"""
The plot of a profile (tools/profile.py): painted in Qt on the panel over the
picture, where it keeps up with the mouse that drags the cut, and drawn by
Matplotlib as a figure to save.
"""

import math
from typing import NamedTuple

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetricsF, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import QWidget

from ..dialogs.form import readable_number
from ..ui.styles import FONT_CAPTION, LIGHT_PALETTE, RADIUS, SPACE_S, SPACE_XS, text_font, theme_manager

ROW = 16  # pixels, a line of small text
TICK = 4  # from the plot to the numbers of its axes
NUMBERS = 44  # the least room at the left for those of the values: the plot stands still under most
DOT = 3.0  # the radius of the ends of the width, and of the point under the pointer


def superscript(power):
    return str(power).translate(str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹"))


def number_shown(value, digits=4):
    """A number beside the plot, with the minus of its axes."""
    return readable_number(value, digits).replace("-", "−")


def scaled(values, unit):
    """What the numbers of an axis with ``values`` are divided by, and their
    unit then: "10⁶ K", as processing.plot_style.scaled_unit_of has it."""
    largest = max(abs(value) for value in values)
    power = 3 * math.floor(math.log10(largest) / 3) if math.isfinite(largest) and largest > 0 else 0
    if not unit or -3 < power < 6:
        return 1.0, unit
    return 10.0**power, f"10{superscript(power)} {unit}"


def round_numbers(first, last, most):
    """Round numbers from ``first`` to ``last`` (which may be the smaller one),
    two at least and about ``most`` at the most, with their texts."""
    low, high = sorted((first, last))
    if not high > low:
        return [], []
    numbers = ()
    while len(numbers) < 2:
        rough = (high - low) / most
        power = 10.0 ** math.floor(math.log10(rough))
        step = next(power * part for part in (1, 2, 2.5, 5, 10) if power * part >= rough * (1 - 1e-9))
        numbers = [k * step for k in range(math.ceil(low / step - 1e-9), math.floor(high / step + 1e-9) + 1)]
        most += 1
    digits = next(digits for digits in range(16) if abs(round(step, digits) - step) < 1e-6 * step or digits == 15)
    return numbers, [f"{number + 0.0:,.{digits}f}".replace("-", "−") for number in numbers]


def sky_scale(profile):
    """The scale on top of the plot, of the sky coordinate that changes the most
    along the cut: (its name, its unit, its values at both ends). None without."""
    if profile.sky_ends is None:
        return None
    first, second, unit = profile.sky_axes
    (lon0, lat0), (lon1, lat1) = profile.sky_ends
    if unit == "deg":  # (RA may pass through 0h along the cut)
        lon1 = lon0 + (lon1 - lon0 + 180) % 360 - 180
    if abs(lon1 - lon0) >= abs(lat1 - lat0):
        return first, unit, (lon0, lon1)
    return second, unit, (lat0, lat1)


class Kept(NamedTuple):
    """A profile that stays in the plot, for the next ones to be compared with."""

    profile: object
    found: object  # what was measured on it (profile.Found)
    words: str  # what it is of

    def goes_with(self, profile):
        """Whether the axes of ``profile`` are those of this one, too."""
        return all(getattr(self.profile, of) == getattr(profile, of) for of in ("unit", "quantity", "value_unit"))


def limits(profile, found, kept=None):
    """The lowest and the highest place on the axis of the values."""
    values = profile.values[np.isfinite(profile.values)]
    if found.gaussian is not None:
        values = np.append(values, found.gaussian.at(profile.distances))
    if kept is not None:
        values = np.append(values, kept.profile.values[np.isfinite(kept.profile.values)])
    if not len(values):
        return 0.0, 1.0
    low, high = float(values.min()), float(values.max())
    room = 0.06 * (high - low) or 0.05 * abs(high) or 1.0
    return low - room, high + room


class ProfileCurve(QWidget):
    """A profile on the panel: its values over the distance along the cut, the
    sky coordinate on top, the width of its peak, the Gaussian. ``read`` tells
    how far along the cut the pointer is, 0 to 1, or None."""

    read = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.profile = self.found = self.kept = self.at = None
        self._pointer = QPointF()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMinimumHeight(5 * ROW + 40)
        self.setAccessibleName("Plot of the profile")

    def show_profile(self, profile, found, kept=None):
        """``profile``, and what was ``found`` on it (profile.measure), over the
        one that is ``kept``, if the axes are those of that too."""
        self.profile, self.found = profile, found
        self.kept = kept if kept is not None and kept.goes_with(profile) else None
        self.update()

    def nothing(self):
        """What stands in the place of the curve, where there is no value."""
        if self.profile is None or np.isfinite(self.profile.values).any():
            return ""
        return "Every pixel along the cut is blank, or off the image"

    # ----------------------------------------------------------- the places
    def axes(self):
        """The box of the plot, in the widget's pixels, and the axis of the
        values: (box, low, high, its numbers, their texts, its unit)."""
        profile = self.profile
        low, high = limits(profile, self.found, self.kept)
        by, unit = scaled((low, high), profile.value_unit)
        top = ROW + (ROW + TICK if profile.sky_ends is not None else SPACE_XS)
        foot = self.height() - 2 * ROW - TICK
        numbers, texts = round_numbers(low / by, high / by, max((foot - top) // 28, 2))
        letters = QFontMetricsF(text_font(FONT_CAPTION), self)
        left = max(NUMBERS, math.ceil(max(map(letters.horizontalAdvance, texts), default=0)) + SPACE_S)
        box = QRectF(left, top, max(self.width() - left - SPACE_S, 10), max(foot - top, 10))
        return box, low, high, [number * by for number in numbers], texts, unit

    def _across(self, box, part):
        return box.left() + part * box.width()

    def part_at(self, x):
        """How far along the cut the place ``x`` on the widget is; None beside the plot."""
        if self.profile is None:
            return None
        box = self.axes()[0]
        part = (x - box.left()) / box.width()
        return min(max(part, 0.0), 1.0) if -0.02 <= part <= 1.02 else None

    # ----------------------------------------------------------- the painting
    def paintEvent(self, _event):
        if self.profile is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(text_font(FONT_CAPTION))
        palette, profile, found = theme_manager.palette, self.profile, self.found
        box, low, high, numbers, texts, unit = self.axes()
        self._paint_axes(painter, palette, box, low, high, numbers, texts, unit)
        first, last = profile.distances[0], profile.distances[-1]

        def place(distances, values):
            """Where these are on the widget."""
            x = box.left() + (np.asarray(distances) - first) / (last - first) * box.width()
            y = box.bottom() - (np.asarray(values) - low) / (high - low) * box.height()
            return x, y

        if self.kept is not None and last > first:
            of = self.kept.profile
            painter.setClipRect(box.adjusted(0, -1, 0, 1))
            self._paint_curve(painter, QColor(palette["edge"]), box, *place(of.distances, of.values), ground=False)
            painter.setClipping(False)
        if self.nothing():
            painter.setPen(QColor(palette["text_2"]))
            painter.drawText(box, Qt.AlignCenter | Qt.TextWordWrap, self.nothing())
        elif last > first:
            self._paint_curve(painter, QColor(palette["curve"]), box, *place(profile.distances, profile.values))
            if found.peak is not None:
                half, left, right = found.peak
                self._paint_width(painter, palette, box, *place([left, right], [half, half]))
            if found.gaussian is not None:
                at = np.linspace(first, last, 200)
                pen = QPen(QColor(palette["curve_colors"][1]), 1.5, Qt.CustomDashLine, Qt.FlatCap)
                pen.setDashPattern([4, 2.5])
                painter.setPen(pen)
                painter.drawPolyline(_polygon(*place(at, found.gaussian.at(at))))
            if self.at is not None:
                self._paint_reading(painter, palette, box, place)
        painter.end()

    def _paint_axes(self, painter, palette, box, low, high, numbers, texts, unit):
        profile = self.profile
        line, name, number = (QColor(palette[token]) for token in ("line", "text_3", "text_2"))
        painter.setPen(QPen(line, 1))
        for value, text in zip(numbers, texts):
            y = box.bottom() - (value - low) / (high - low) * box.height()
            painter.setPen(QPen(line, 1))
            painter.drawLine(QPointF(box.left(), round(y) + 0.5), QPointF(box.right(), round(y) + 0.5))
            painter.setPen(number)
            painter.drawText(QRectF(0, y - ROW / 2, box.left() - SPACE_S + 2, ROW), Qt.AlignRight | Qt.AlignVCenter, text)
        painter.setPen(name)
        label = f"{profile.quantity} ({unit})" if unit else profile.quantity
        painter.drawText(QRectF(0, 0, self.width(), ROW), Qt.AlignLeft | Qt.AlignVCenter, label)
        first, last = float(profile.distances[0]), float(profile.distances[-1])
        self._paint_scale(painter, palette, box, first, last, box.bottom(), 1)
        painter.setPen(name)
        painter.drawText(
            QRectF(box.left(), box.bottom() + TICK + ROW, box.width(), ROW), Qt.AlignCenter,
            f"Distance from {'centre' if profile.radial else 'start'} ({profile.unit})",
        )
        scale = sky_scale(profile)
        if scale is not None:
            what, of, ends = scale
            self._paint_scale(painter, palette, box, *ends, box.top(), -1, round_the_clock=what == "RA")
            painter.setPen(name)
            painter.drawText(QRectF(0, 0, box.right(), ROW), Qt.AlignRight | Qt.AlignVCenter, f"{what} ({of})")

    def _paint_scale(self, painter, palette, box, first, last, y, way, round_the_clock=False):
        """The axis from ``first`` to ``last`` along the edge of the plot at
        ``y``, its numbers below it (``way`` 1) or above it."""
        painter.setPen(QPen(QColor(palette["edge" if way > 0 else "line"]), 1))
        at = round(y) + 0.5
        painter.drawLine(QPointF(box.left(), at), QPointF(box.right(), at))
        numbers, texts = round_numbers(first, last, max(int(box.width() // 64), 2))
        if round_the_clock and not 0 <= min(first, last) <= max(first, last) <= 360:
            texts = [f"{number % 360:g}" for number in numbers]
        letters = QFontMetricsF(painter.font(), self)
        for number, text in zip(numbers, texts):
            x = self._across(box, (number - first) / (last - first))
            painter.setPen(QPen(QColor(palette["edge"]), 1))
            painter.drawLine(QPointF(round(x) + 0.5, at), QPointF(round(x) + 0.5, at + way * 3))
            width = letters.horizontalAdvance(text) + 2
            left = min(max(x - width / 2, 0.0), self.width() - width)
            painter.setPen(QColor(palette["text_2"]))
            painter.drawText(QRectF(left, y + TICK if way > 0 else y - TICK - ROW, width, ROW), Qt.AlignCenter, text)

    @staticmethod
    def _paint_curve(painter, colour, box, x, y, ground=True):
        """The line, broken where nothing is known, over a ``ground`` of its colour."""
        shade = QColor(colour)
        shade.setAlphaF(0.16)
        known = np.flatnonzero(np.isfinite(y))
        for run in np.split(known, np.flatnonzero(np.diff(known) > 1) + 1):
            if not len(run):
                continue
            points = _polygon(x[run], y[run])
            if ground:
                painter.setPen(Qt.NoPen)
                painter.setBrush(shade)
                painter.drawPolygon(QPolygonF([
                    QPointF(points[0].x(), box.bottom()), *points, QPointF(points[-1].x(), box.bottom()),
                ]))
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(colour, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            if len(run) == 1:
                painter.drawPoint(points[0])
            else:
                painter.drawPolyline(points)

    def _paint_width(self, painter, palette, box, x, y):
        """The full width of the peak, at half its height."""
        ink, height = QColor(palette["text"]), float(y[0])
        painter.setPen(QPen(ink, 1.2))
        painter.drawLine(QPointF(x[0], height), QPointF(x[1], height))
        painter.setBrush(ink)
        painter.setPen(Qt.NoPen)
        for end in x:
            painter.drawEllipse(QPointF(end, height), DOT, DOT)
        width = QFontMetricsF(painter.font(), self).horizontalAdvance("FWHM") + 2
        if x[1] - x[0] > width + 4 * DOT:
            left = (x[0] + x[1] - width) / 2
        elif x[1] + DOT + SPACE_XS + width < box.right():
            left = x[1] + DOT + SPACE_XS
        else:
            left = x[0] - DOT - SPACE_XS - width
        top = height - ROW / 2
        if left > x[0] and left + width < x[1]:  # (between its ends the curve is above it)
            top = height + 2 if height + 2 + ROW < box.bottom() else height - ROW - 1
        painter.setPen(ink)
        painter.drawText(QRectF(left, top, width, ROW), Qt.AlignCenter, "FWHM")

    def _paint_reading(self, painter, palette, box, place):
        """The value under the pointer, and where that is."""
        profile = self.profile
        which = round(self.at * (len(profile.values) - 1))
        value, distance = float(profile.values[which]), float(profile.distances[which])
        (x,), (y,) = place([distance], [value])
        line = QColor(palette["text"])
        line.setAlphaF(0.3)
        painter.setPen(QPen(line, 1))
        painter.drawLine(QPointF(round(x) + 0.5, box.top()), QPointF(round(x) + 0.5, box.bottom()))
        if math.isfinite(value):
            painter.setPen(QPen(QColor(palette["overlay"]), 1.5))
            painter.setBrush(QColor(palette["curve"]))
            painter.drawEllipse(QPointF(x, y), DOT + 1.5, DOT + 1.5)
        rows = [
            f"{number_shown(value)} {profile.value_unit}".rstrip() if math.isfinite(value) else "No value",
            f"{number_shown(distance)} {profile.unit}",
            f"Pixel {profile.x[which]:.0f}, {profile.y[which]:.0f}",
        ]
        if self.kept is not None:
            of = self.kept.profile
            there = float(np.interp(distance, of.distances, of.values, left=np.nan, right=np.nan))
            if math.isfinite(there):
                rows.insert(1, f"Kept: {number_shown(there)} {of.value_unit}".rstrip())
        letters = QFontMetricsF(painter.font(), self)
        width = max(map(letters.horizontalAdvance, rows)) + 2 * SPACE_S
        height = len(rows) * ROW + 2 * SPACE_XS
        left = x + 14 if x + 14 + width <= self.width() else x - 14 - width
        top = min(max(self._pointer.y() - height / 2, 0.5), self.height() - height - 0.5)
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
    def _point_at(self, part):
        if part is None and self.at is None:
            return
        self.at = part
        self.update()
        self.read.emit(part)

    def mouseMoveEvent(self, event):
        self._pointer = event.localPos()
        part = self.part_at(event.x())
        self.setCursor(Qt.ArrowCursor if part is None else Qt.CrossCursor)
        self._point_at(part)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._point_at(None)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._point_at(None)


def _polygon(x, y):
    return QPolygonF([QPointF(*point) for point in zip(x.tolist(), y.tolist())])


# ---------------------------------------------------------------- as a figure
def profile_figure(profile, found, kept=None):
    """The plot on white, with a title and what its marks are: a Matplotlib
    Figure of 8 by 5 inches."""
    from matplotlib.figure import Figure
    from matplotlib.ticker import ScalarFormatter

    from ..core.pane_figure import look
    from ..processing.plot_style import scaled_unit_of

    with look(False):
        # (constrained: the labels stay in the figure)
        figure = Figure(figsize=(8, 5), layout="constrained")
        ax = figure.add_subplot(111)
        colour, ink, second = LIGHT_PALETTE["curve"], LIGHT_PALETTE["text_2"], LIGHT_PALETTE["curve_colors"][1]
        distances, values = profile.distances, profile.values
        kept = kept if kept is not None and kept.goes_with(profile) else None
        low, high = limits(profile, found, kept)
        if kept is not None:
            ax.plot(kept.profile.distances, kept.profile.values, "-", color=ink, alpha=0.6, linewidth=1.2, label=kept.words)
        ax.fill_between(distances, values, low, color=colour, alpha=0.16, linewidth=0)
        ax.plot(distances, values, "-", color=colour, linewidth=1.5)
        ax.set_xlabel(f"Distance from {'centre' if profile.radial else 'start'} ({profile.unit})")
        # (a "1e6" of its own would stand over the scale on top, and the title with it)
        unit = scaled_unit_of(ax.yaxis, max(abs(low), abs(high)), profile.value_unit)
        ax.set_ylabel(f"{profile.quantity} ({unit})" if unit else profile.quantity)
        ax.set_title(profile.short_title, wrap=True)
        ax.grid(True, alpha=0.3)
        if found.peak is not None:
            half, left, right = found.peak
            ax.axhline(half, color=ink, linestyle="--", linewidth=0.8, label=f"Half maximum {readable_number(half)}")
            ax.plot(
                [left, right], [half, half], "o-", color=ink, linewidth=1.5, markersize=5,
                label=f"FWHM {readable_number(right - left)} {profile.unit}",
            )
        if found.gaussian is not None:
            at = np.linspace(distances[0], distances[-1], 400)
            width = readable_number(found.gaussian.width[0])
            ax.plot(at, found.gaussian.at(at), "--", color=second, label=f"Gaussian, FWHM {width} {profile.unit}")
        if ax.get_legend_handles_labels()[0]:
            ax.legend(loc="best")
        ax.set_xlim(distances[0], distances[-1])
        ax.set_ylim(low, high)
        scale = sky_scale(profile)
        if scale is not None:
            name, of, ends = scale
            top = ax.twiny()
            top.set_xlim(*ends)
            top.set_xlabel(f"{name} ({of})")
            top.xaxis.set_major_formatter(
                (lambda value, _place: f"{value % 360:g}") if name == "RA" and not 0 <= min(ends) <= max(ends) <= 360
                else ScalarFormatter(useOffset=False)
            )
    return figure
