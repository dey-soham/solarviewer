"""
The strip under an image: a series of images as a track in time, with their
light curve over it and a mark on the one on screen, to be dragged, clicked
and played along, and beside it the ways from one image to the next.

It knows nothing of images or panes: its owner (core/timeline.py) says when
the images were taken, what was measured of them and which is on screen, and
hears from its signals what the user wants. An image is meant by its place in
the series, from 0.

``Scale`` says where on the track each one stands, ``Track`` draws it and
takes the mouse, ``Bubble`` is what it says of the image under the mouse, and
``TimelineStrip`` is the whole of it with its buttons.
"""

import math
from datetime import datetime, timedelta

import numpy as np
from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetricsF, QPainter, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import (
    QActionGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..utils.words import counted
from .icons import draw_icon, set_icon
from .styles import (
    CONTROL_HEIGHT,
    FONT_BODY,
    FONT_CAPTION,
    RADIUS_LG,
    RADIUS_S,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    text_font,
    theme_manager,
    themed,
)
from .time_ruler import LABEL_ROOM, TICK_STEPS, clock, tick_step
from .widgets import paint_picture, with_widest_digits

EPOCH = datetime(1970, 1, 1)
# Between the labels of the ruler, in hours: from a second to years
STEPS = (
    *(seconds / 3600 for seconds in (1, 2, 5, 10, 15, 30)), *TICK_STEPS,
    *(24 * days for days in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000)),
)
SECONDS_ROOM = 72  # px between labels with seconds in them, or a year (LABEL_ROOM: without)
COUNT_ROOM = 40  # and between numbers

CUT = 22  # px, a gap too long to be drawn as long as it is
LEAST_NOTE = 80  # px: a note with less room is not there
DOT = 3.5  # px, an image on the curve
DENSE_PX = 7  # px per image: with less room only the curve is drawn
PEAK = 6  # px, the dot at the highest point
HANDLE = 4.5  # px, the radius of the handle that is dragged
GRIP = 4  # px, the width of what an end of the part that plays is dragged by
REACH = 7  # px: so near to a grip, or to the highest point, the mouse has hold of it
DRAG_PX = 4  # a press that moves this far is a drag
SPREAD = 20  # a curve whose highest point is so many times its middle one is drawn logarithmic
# px the track keeps: with less the button for all images gives up its words, and
# then the arrows go that have a key each
LONG, SHORT = 480, 300
FEW = 5  # of the files that are left out, so many are named
# The curve's name: px from the strip's upper edge to its base line and its lower
# edge, left and right of its words, and of its arrow
NAME_AT, NAME_HEIGHT, NAME_PAD, CHEVRON = 12.5, 17, 6, 14
FIND_TIP = "Find an image… (Ctrl+F): by its time, its number, its frequency or a part of its name"
NO_TIME = "No time"  # is said of an image among others that have one


def moment(seconds):
    """The datetime of ``seconds`` since EPOCH."""
    return EPOCH + timedelta(seconds=float(seconds))


def time_text(seconds, decimals=0):
    """``13:27:17``, or with ``decimals`` ``13:27:17.35``: not rounded up, as
    the plot's title and the tab have it."""
    whole, part = divmod(int((seconds + 1e-6) * 10**decimals), 10**decimals)
    return clock(whole % 86400 / 3600) + (f".{part:0{decimals}d}" if decimals else "")


class Scale:
    """Where each of ``count`` images stands on a track ``width`` pixels long:
    by its time (``times``, seconds since EPOCH, never falling), or by its
    number where there are none.

    ``gaps`` are the places after which images are missing. A gap is as long
    on the track as in time, unless gaps like it would take more of it than a
    third: those are ``cuts``, of a width of their own."""

    def __init__(self, count, width, times=None, gaps=()):
        self.count = count
        self.width = max(1.0, float(width))
        self.times = None if times is None or count < 2 or times[-1] <= times[0] else np.asarray(times, float)
        self.cuts = []  # the places after which the track is cut
        self.in_days = False  # the labels are days, or months
        self._ticks = None
        if self.times is None:
            step = self.width / max(1, count - 1)
            self.x = np.arange(count) * step if count > 1 else np.full(count, self.width / 2)
            self.per_second = None
            return
        steps = np.diff(self.times)
        self.cuts = self._long(steps, np.asarray(gaps, int))
        room = min(CUT, self.width / 3 / max(1, len(self.cuts)))
        kept = np.ones(len(steps), bool)
        kept[self.cuts] = False
        self.per_second = (self.width - room * len(self.cuts)) / steps[kept].sum()
        self.x = np.concatenate([[0.0], np.cumsum(np.where(kept, steps * self.per_second, room))])

    @staticmethod
    def _long(steps, gaps):
        """Those of ``gaps`` that are cut: where all the gaps up to half as
        long again would take more than half the time there are images of."""
        if not len(gaps):
            return []
        lengths = np.sort(steps[gaps])
        up_to = np.concatenate([[0.0], np.cumsum(lengths)])
        like = up_to[np.searchsorted(lengths, 1.5 * steps[gaps], side="right")]
        return gaps[like > (steps.sum() - lengths.sum()) / 2].tolist()

    def nearest(self, x):
        """The image nearest to ``x``."""
        after = int(np.searchsorted(self.x, x))
        near = [at for at in (after - 1, after) if 0 <= at < self.count]
        return min(near, key=lambda at: abs(self.x[at] - x)) if near else -1

    def pieces(self):
        """(first, last) of the images between one cut and the next."""
        starts = [0, *(cut + 1 for cut in self.cuts)]
        return list(zip(starts, [*(start - 1 for start in starts[1:]), self.count - 1]))

    def ticks(self):
        """The labels under the track: (x, text)."""
        if self._ticks is None:
            self._ticks = self._numbers() if self.times is None else self._clock_times()
        return self._ticks

    def _clock_times(self):
        steps = [step for step in STEPS if step < 1 / 60]
        hour = self.per_second * 3600  # px
        step = tick_step(1, hour, steps, SECONDS_ROOM) if steps[-1] * hour >= SECONDS_ROOM else (
            tick_step(1, hour, STEPS[len(steps):], LABEL_ROOM)
        )
        # (months with their year, "Mar 2023", where days alone would not say when)
        over_years = moment(self.times[0]).year != moment(self.times[-1]).year
        months = step >= 24 * (50 if over_years else 300)
        if months:
            step = tick_step(1, hour, STEPS[len(steps):], SECONDS_ROOM)
        self.in_days = step >= 24
        ticks, day = [], None
        for first, last in self.pieces():
            start, end = self.times[first] / 3600, self.times[last] / 3600
            tick = math.ceil(start / step - 1e-9)
            while tick * step <= end + 1e-9:
                when = moment(tick * step * 3600)
                # (the date where it changes: at midnight, and past a cut)
                dated = self.in_days or (day is not None and when.date() != day)
                text = f"{when.day} {when:%b}" if dated else clock(tick * step)
                if months:
                    text = f"{when:%b %Y}"
                elif not dated and step >= 1 / 60:
                    text = text[:5]
                ticks.append((float(self.x[first] + (tick * step - start) * hour), text))
                day = when.date()
                tick += 1
        return ticks

    def _numbers(self):
        """Labels that count the images, from 1."""
        if self.count < 2:
            return []
        apart = self.x[1] - self.x[0]
        step = next(
            step * 10**power for power in range(12) for step in (1, 2, 5) if step * 10**power * apart >= COUNT_ROOM
        )
        numbers = range(step, self.count + 1, step) if step > 1 else range(1, self.count + 1)
        return [(float(self.x[number - 1]), f"{number:,}") for number in numbers]


class Track(QWidget):
    """The track: over it the name of its curve, then the curve on its base
    line, the ruler's labels under that, and the mark on the image on screen
    with a handle to drag. Of images of which nothing is measured it is a plain
    slider."""

    went_to = pyqtSignal(int)  # an image clicked
    dragged = pyqtSignal(int)  # the image the mark is dragged to
    let_go = pyqtSignal(int)  # and where it was let go
    wheeled = pyqtSignal(int)  # a notch of the wheel: 1 on, -1 back
    part_marked = pyqtSignal(object)  # (first, last) of the images to play; None: all
    hovered = pyqtSignal(int)  # the image under the mouse; -1: the mouse has left
    resized = pyqtSignal()

    INSET = 10  # px left free at either end
    HEAD = 20  # px over the curve: the line its name stands on, and the handle at its highest point under that
    RULER = 15  # px of the labels under the base line

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(80, 44)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Images through time")
        self.count = 0
        self.times = None
        self.decimals = 0  # of a second, that tell the images' times apart
        self.values = None  # of the curve, NaN where not known
        self.measured = 1.0  # which part of the images it is known for
        self.apart = ()  # those that set no scale: they stand out of all beside them
        self.highest = -1  # the image of the highest value, once all are known
        self.scaling = "auto"  # or "linear" or "log": how high the curve stands over the base line
        self.logarithmic = False  # what that comes to
        self.base = -1  # the image that is taken away from the others
        self.note = ""  # what is to say of the images, at the right end of the name's line
        self.named = 0  # px of that line which the name takes
        self.current = -1  # the image on screen
        self.alone = ""  # what is said in the place of all this where there is one image only
        self.part = None
        self._gaps = ()
        self._scale, self._heights = None, np.empty(0)
        self._still = None  # what stays as it is while images play: (what it was drawn for, its pixmap)
        self._press = None  # where the mouse was pressed
        self._dragging = False  # and it was moved from there
        self._drag = -1  # the image the mark is dragged to
        self._grip = None  # what is dragged of the part that plays: (which end, or both; where from; the part it was)
        self.marking = None  # the image a part is marked from
        self._under = -1  # the image under the mouse
        self.at_highest = False  # the mouse is on the mark of the highest point
        self._over = None  # where the mouse is, while it is over the track
        self._turned = 0  # of the wheel, in eighths of a degree
        themed(self, lambda _palette: self.update())

    # ------------------------------------------------------ what it shows
    def set_series(self, count, times=None, gaps=()):
        """``count`` images, taken at ``times`` (see Scale)."""
        self.count, self._gaps = count, gaps
        self.times = None if times is None else np.asarray(times, float)
        self.decimals = _decimals(self.times)
        self.values, self.measured, self.apart, self.highest = None, 1.0, (), -1
        self.part = self.marking = self._grip = None
        self.current = self.base = self._drag = -1
        self._look_at(-1)
        self._renew()

    def set_values(self, values, measured=1.0, apart=()):
        """The light curve: a value for each image, NaN where there is none
        (yet); the part of them that is ``measured``; the places ``apart``, whose
        values the scale does not reach."""
        self.values, self.measured, self.apart = values, measured, tuple(apart)
        self._renew(scale=False)

    def set_scaling(self, scaling):
        """The curve is "linear" or "log", or "auto": as it can be read."""
        if scaling != self.scaling:
            self.scaling = scaling
            self._renew(scale=False)

    def set_current(self, index):
        """The image on screen."""
        if index != self.current:
            self.current = index
            self.update()

    def set_base(self, index):
        """The image that is taken away from the others, -1 for none."""
        if index != self.base:
            self.base = index
            self.update()

    def set_part(self, part):
        """The images that are played, (first, last), or None for all."""
        if part != self.part:
            self.part = part
            self.update()

    def set_note(self, note):
        if note != self.note:
            self.note = note
            self._renew(scale=False)

    def set_named(self, right):
        """The curve's name goes to the ``right`` px of the track."""
        if right != self.named:
            self.named = right
            self._renew(scale=False)

    def _renew(self, scale=True):
        if scale:
            self._scale = None
        self._still = None
        self._heights = self._find_heights()
        self.update()

    @property
    def scale(self):
        if self._scale is None:
            self._scale = Scale(self.count, self.width() - 2 * self.INSET, self.times, self._gaps)
        return self._scale

    def x_of(self, index):
        return self.INSET + float(self.scale.x[index])

    def index_at(self, x):
        """The image nearest to ``x``, a place on this widget."""
        return self.scale.nearest(x - self.INSET)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._renew()
        self.resized.emit()

    # ------------------------------------------------------------ painting
    def _base(self):
        return self.height() - self.RULER - 0.5

    def paintEvent(self, _event):
        if not (self.count or self.alone):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        palette = theme_manager.palette
        if self.alone:
            painter.setFont(text_font(FONT_CAPTION))
            painter.setPen(QColor(palette["text_3"]))
            text = QFontMetricsF(painter.font()).elidedText(self.alone, Qt.ElideRight, self.width() - 2 * self.INSET)
            painter.drawText(self.rect().adjusted(self.INSET, 0, -self.INSET, 0), Qt.AlignLeft | Qt.AlignVCenter, text)
            painter.end()
            return
        self._paint_part(painter, palette)
        painter.drawPixmap(0, 0, self._standing(palette))
        shown = self._drag if self._drag >= 0 else self.current
        if self.is_slider():
            self._paint_groove(painter, palette, shown)
        if 0 <= self.base < self.count:
            self._paint_flag(painter, palette)
        if 0 <= self._under < self.count and self._under != shown and self._grip is None:
            x = round(self.x_of(self._under)) + 0.5
            painter.setPen(QPen(QColor(palette["text_3"]), 1))
            painter.drawLine(QPointF(x, self.HEAD - 2), QPointF(x, self._base()))
        if 0 <= shown < self.count:
            self._paint_mark(painter, palette, shown)
        painter.end()

    def is_slider(self):
        """Whether there is no curve, nor will be: the track is a slider then."""
        return self.values is None

    def _standing(self, palette):
        """The curve, its base line and the labels, as they stay from image to
        image."""
        what = self.devicePixelRatioF(), theme_manager.current_theme
        if self._still is None or self._still[0] != what:
            still = QPixmap(self.size() * self.devicePixelRatioF())
            still.setDevicePixelRatio(self.devicePixelRatioF())
            still.fill(Qt.transparent)
            painter = QPainter(still)
            painter.setRenderHint(QPainter.Antialiasing)
            self._paint_labels(painter, palette)
            if not self.is_slider():
                self._paint_base(painter, palette)
                self._paint_curve(painter, palette)
            painter.end()
            self._still = what, still
        return self._still[1]

    def _paint_base(self, painter, palette):
        """The base line, broken where time is left out; along it how far the
        images are measured."""
        base = self._base()
        pieces = [(self.x_of(first), self.x_of(last)) for first, last in self.scale.pieces()]
        painter.setPen(QPen(QColor(palette["line"]), 1))
        for left, right in pieces:
            painter.drawLine(QPointF(left, base), QPointF(right, base))
        painter.setPen(QPen(QColor(palette["edge"]), 1))
        for (_left, end), (start, _right) in zip(pieces, pieces[1:]):
            if start - end >= 12:  # two strokes: time is left out here (more over than under, where the labels are)
                for middle in ((end + start) / 2 - 2, (end + start) / 2 + 2):
                    painter.drawLine(QPointF(middle - 2, base + 2), QPointF(middle + 2, base - 6))
        if self.measured < 1:
            painter.setPen(QPen(QColor(palette["accent_text"]), 1.5))
            left, right = self.INSET, self.width() - self.INSET
            painter.drawLine(QPointF(left, base), QPointF(left + self.measured * (right - left), base))

    def _find_heights(self):
        """How high the curve is over each image (y on this widget), NaN where
        it has no value, or one that is out of its scale; and with that where it
        is highest, and whether it is logarithmic."""
        self.highest, self.logarithmic = -1, False
        if self.values is None:
            return np.full(self.count, np.nan)
        values = np.where(np.isfinite(self.values), self.values, np.nan)
        values[list(self.apart)] = np.nan
        known = values[~np.isnan(values)]
        if not len(known):
            return values
        if self.measured >= 1 and len(known) > 1:
            self.highest = int(np.nanargmax(values))
        self.logarithmic = is_logarithmic(known, self.scaling)
        if self.logarithmic:
            values, known = in_powers(values, known), in_powers(known, known)
        low, high = known.min(), known.max()
        top, bottom = self.HEAD + 1.0, self._base() - 2.0
        if high <= low:
            return np.where(np.isnan(values), values, (top + bottom) / 2)
        return bottom - (values - low) / (high - low) * (bottom - top)

    def _paint_curve(self, painter, palette):
        x, y, base = self.INSET + self.scale.x, self._heights, self._base()
        known = np.flatnonzero(~np.isnan(y))
        ink = QColor(palette["edge"])
        ground = QColor(ink)
        ground.setAlpha(36)
        # (a line from one image to the next, but not over a gap)
        piece = np.searchsorted(np.asarray(self._gaps, int), known)
        for run in np.split(known, np.flatnonzero(np.diff(piece)) + 1):
            if len(run) < 2:
                continue
            line = _polygon(*_thinned(x[run], y[run]))
            painter.setPen(Qt.NoPen)
            painter.setBrush(ground)
            painter.drawPolygon(QPolygonF([QPointF(x[run[0]], base), *line, QPointF(x[run[-1]], base)]))
            painter.setPen(QPen(ink, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(Qt.NoBrush)
            painter.drawPolyline(line)
        painter.setPen(Qt.NoPen)
        if self.dotted():
            for at in range(self.count):
                painter.setBrush(QColor(palette["line"]) if np.isnan(y[at]) else ink)
                painter.drawEllipse(QPointF(x[at], base if np.isnan(y[at]) else y[at]), DOT / 2, DOT / 2)
        elif len(known) == 1:
            painter.setBrush(ink)
            painter.drawEllipse(QPointF(x[known[0]], y[known[0]]), DOT / 2, DOT / 2)
        # Out of the scale: an arrow at its upper edge
        painter.setBrush(QColor(palette["warning"]))
        for at in self.apart:
            painter.drawPolygon(QPolygonF([
                QPointF(x[at], self.HEAD - 3), QPointF(x[at] - 3.5, self.HEAD + 3), QPointF(x[at] + 3.5, self.HEAD + 3)
            ]))
        if self.highest >= 0:
            painter.setBrush(QColor(palette["text"]))
            painter.drawEllipse(self._highest_at(), PEAK / 2, PEAK / 2)

    def _highest_at(self):
        return QPointF(self.x_of(self.highest), self._heights[self.highest])

    def dotted(self):
        """Whether there is room for a dot at each image."""
        return self.count * DENSE_PX <= self.width()

    def _paint_labels(self, painter, palette):
        """The ruler's labels, those left out that the one before stands in the
        way of, and over the curve the note."""
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_3"]))
        metrics = QFontMetricsF(painter.font())
        end, foot = -math.inf, self.height() - 3.0
        for x, text in self.scale.ticks():
            width = metrics.horizontalAdvance(text)
            left = min(max(0.0, self.INSET + x - width / 2), self.width() - width)
            if left >= end + SPACE_S:
                painter.drawText(QPointF(left, foot), text)
                end = left + width
        room = self.width() - self.INSET - max(self.INSET, self.named + SPACE_M)
        if self.note and room >= LEAST_NOTE:
            text = metrics.elidedText(self.note, Qt.ElideRight, room)
            painter.drawText(QPointF(self.width() - self.INSET - metrics.horizontalAdvance(text), NAME_AT), text)

    def _paint_groove(self, painter, palette, shown):
        """A slider's groove, filled up to the image on screen."""
        middle = self._slider_y()
        left, right = self.INSET, self.width() - self.INSET
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette["fill_press"]))
        painter.drawRoundedRect(QRectF(left, middle - 2, right - left, 4), 2, 2)
        if 0 <= shown < self.count:
            painter.setBrush(QColor(palette["accent_text"]))
            painter.drawRoundedRect(QRectF(left, middle - 2, self.x_of(shown) - left, 4), 2, 2)

    def _slider_y(self):
        return (self.HEAD + self._base()) / 2 + 2.5

    def _paint_mark(self, painter, palette, index):
        """The mark on an image, with its handle on the curve, on the base line
        where there is none, or at the edge its value is beyond."""
        x, y = self.x_of(index), self._heights[index]
        ink = QColor(palette["accent_text"])
        if self.is_slider():
            y = self._slider_y()
        else:
            painter.setPen(QPen(ink, 2, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(x, self.HEAD - 2), QPointF(x, self._base()))
            if np.isnan(y):
                y = self.HEAD + 1.0 if index in self.apart else self._base() - 2.0
        painter.setPen(QPen(ink, 2))
        painter.setBrush(QColor(palette["knob"]))
        painter.drawEllipse(QPointF(x, y), HANDLE, HANDLE)

    def _paint_flag(self, painter, palette):
        """A small flag at the image that is taken away from the others. It flies
        away from the one on screen, whose mark may be a pixel or two beside it."""
        x, top, base = round(self.x_of(self.base)) + 0.5, self.HEAD - 2.0, self._base()
        flies = -8 if self.current > self.base else 8
        ink = QColor(palette["text_2"])
        painter.setPen(QPen(ink, 1))
        painter.drawLine(QPointF(x, top), QPointF(x, base))
        painter.setPen(Qt.NoPen)
        painter.setBrush(ink)
        painter.drawPolygon(QPolygonF([QPointF(x, top), QPointF(x + flies, top + 3), QPointF(x, top + 6)]))

    def _span(self):
        """(left, right) of the part that is played, or is being marked, None
        for all."""
        part = self.part
        if self.marking is not None and self._under >= 0:
            part = tuple(sorted((self.marking, self._under)))
        return None if part is None else (self.x_of(part[0]), self.x_of(part[1]))

    def _paint_part(self, painter, palette):
        """The part that is played: a ground, with a grip at either end."""
        span = self._span()
        if span is None:
            return
        (left, right), top, base = span, self.HEAD - 4.0, self._base()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette["accent_soft"]))
        painter.drawRoundedRect(QRectF(left - GRIP, top, right - left + 2 * GRIP, base - top), RADIUS_S, RADIUS_S)
        painter.setBrush(QColor(palette["accent_text"]))
        for x in (left - GRIP, right):
            painter.drawRoundedRect(QRectF(x, top, GRIP, base - top), 2, 2)
        painter.drawRect(QRectF(left - 1, top, right - left + 2, 1.5))  # (into both grips: there was a gap at a finer screen)

    def text_of(self, index):
        """What names an image among the ruler's labels: its time, its day where
        these are days, or its number."""
        if self.scale.times is None:
            return f"{index + 1:,}"
        if self.scale.ticks() and self.scale.in_days:
            return f"{moment(self.times[index]):%Y-%m-%d}"
        return time_text(self.times[index], self.decimals)

    def alike(self, index):
        """Whether the time of an image is that of another, too."""
        times = self.times
        return times is not None and any(
            0 <= beside < self.count and times[beside] == times[index] for beside in (index - 1, index + 1)
        )

    # --------------------------------------------------------------- mouse
    def _on_highest(self, place):
        """Whether ``place`` is on the mark of the highest point."""
        if self.highest < 0:
            return False
        off = QPointF(place) - self._highest_at()
        return math.hypot(off.x(), off.y()) <= REACH

    def _grip_at(self, place):
        """What of the part that is played ``place`` has hold of: "first" or
        "last", its ends, "all" of it by its upper edge, or None."""
        if self.part is None or self.marking is not None:
            return None
        left, right = self._span()
        ends = {"first": abs(place.x() - left + GRIP / 2), "last": abs(place.x() - right - GRIP / 2)}
        nearest = min(ends, key=ends.get)
        if ends[nearest] <= REACH and place.y() >= self.HEAD - 6:
            return nearest
        return "all" if left < place.x() < right and abs(place.y() - self.HEAD + 4) <= 4 else None

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not self.count:
            super().mousePressEvent(event)
            return
        grip = self._grip_at(event.pos())
        if event.modifiers() & Qt.ShiftModifier:
            self.marking = self.index_at(event.x())
        elif grip is not None:
            self._grip = grip, self.index_at(event.x()), self.part
            self._look_at(-1)
        else:
            self._press = event.x()
        self.update()

    def mouseMoveEvent(self, event):
        if not self.count:
            return
        index = self.index_at(event.x())
        if self._grip is not None:
            self.set_part(self._part_dragged(index))
        elif self._press is not None and (self._dragging or abs(event.x() - self._press) >= DRAG_PX):
            self._dragging = True
            self._look_at(-1)  # (the image itself is on screen)
            if index != self._drag:
                self._drag = index
                self.dragged.emit(index)
                self.update()
        else:
            self._over = event.pos()
            self._look_at_place(self._over)
            grip = self._grip_at(event.pos())
            shape = Qt.PointingHandCursor if grip is None else Qt.SizeAllCursor if grip == "all" else Qt.SizeHorCursor
            if self.cursor().shape() != shape:
                self.setCursor(shape)

    def _part_dragged(self, index):
        """The part that is played, an end of it dragged to an image, or all of
        it as far on."""
        grip, start, (first, last) = self._grip
        if grip == "first":
            return min(index, last - 1), last
        if grip == "last":
            return first, max(index, first + 1)
        by = min(max(index - start, -first), self.count - 1 - last)
        return first + by, last + by

    def _look_at_place(self, place):
        highest = self._on_highest(place)
        index = self.highest if highest else self.index_at(place.x())
        if highest != self.at_highest:
            self.at_highest, self._under = highest, -1  # (there is something else to say of it)
        self._look_at(index)

    def _look_at(self, index):
        """The mouse is over an image, or over none (-1)."""
        if index < 0:
            self.at_highest = False
        if index != self._under:
            self._under = index
            self.hovered.emit(index)
            self.update()

    def look_away(self):
        """Nothing is under the mouse, until it moves."""
        self._over = None
        self._look_at(-1)

    def look_again(self):
        """There are other images, and the mouse did not move: it is over one
        of these now."""
        if self._over is not None and self.count and not self._dragging:
            self._look_at_place(self._over)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            super().mouseReleaseEvent(event)
            return
        press, self._press = self._press, None
        dragging, self._dragging = self._dragging, False
        marking, self.marking = self.marking, None
        grip, self._grip = self._grip, None
        self._drag = -1
        self.update()
        if marking is not None:
            part = tuple(sorted((marking, self.index_at(event.x()))))
            if part[0] < part[1]:
                self.part_marked.emit(part)
        elif grip is not None:
            if self.part != grip[2]:
                self.part_marked.emit(self.part if self.part != (0, self.count - 1) else None)
        elif dragging:
            self.let_go.emit(self.index_at(event.x()))
        elif press is not None:
            self.went_to.emit(self.highest if self._on_highest(event.pos()) else self.index_at(press))

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.part is not None:
            self.part_marked.emit(None)
        else:
            self.mousePressEvent(event)  # (a click, and at once a press there: to drag the mark)

    def wheelEvent(self, event):
        event.accept()
        turned = event.angleDelta()
        self._turned += turned.y() or turned.x()
        notches, self._turned = int(self._turned / 120), math.fmod(self._turned, 120)
        for _ in range(abs(notches)):
            self.wheeled.emit(-1 if notches > 0 else 1)  # (down is on, as in a list)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.look_away()


def is_logarithmic(known, scaling):
    """Whether a curve of the values ``known`` is drawn logarithmic: as is asked for
    ("log", "linear"), or by itself ("auto")."""
    return known.max() > 0 and (scaling == "log" or (scaling == "auto" and known.max() > SPREAD * np.median(known) > 0))


def in_powers(values, known):
    """The ``values`` as powers of ten, those that are 0 or less, or nearly nothing,
    as the least there is of those ``known``."""
    return np.log10(np.maximum(values, max(known[known > 0].min(), known.max() / 1e5)))


def _decimals(times):
    """How many digits of a second tell ``times`` apart."""
    steps = np.diff(times) if times is not None else np.empty(0)
    steps = steps[steps > 0]
    usual = np.median(steps) if len(steps) else 1
    return 0 if usual >= 1 else 2 if usual >= 0.05 else 3


def _polygon(x, y):
    return QPolygonF([QPointF(*point) for point in zip(x.tolist(), y.tolist())])


def _thinned(x, y):
    """A line through many points, with no more of them than show: of those in
    one column of pixels the first, the lowest, the highest and the last."""
    columns = np.floor(x)
    starts = np.concatenate([[0], np.flatnonzero(np.diff(columns)) + 1])
    if len(x) <= 4 * len(starts):
        return x, y
    ends = np.concatenate([starts[1:], [len(x)]]) - 1
    in_each = [y[starts], np.minimum.reduceat(y, starts), np.maximum.reduceat(y, starts), y[ends]]
    return np.repeat(x[starts], 4), np.stack(in_each, axis=1).ravel()


class CurveName(QPushButton):
    """What the curve is of, over its beginning: "Peak, whole image", with how
    it is drawn where that is not as one expects ("log"). It opens the choice."""

    def __init__(self, track):
        super().__init__(track)
        self.setObjectName("StripButton")  # (any other push button is 28 px high at least)
        self._track, self._words = track, ""
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("What the curve shows")
        track.resized.connect(self.place)  # (what stands beside the track may come and go)
        self.hide()
        themed(self, lambda _palette: self.update())

    def text(self):
        return self._words

    def setText(self, words):
        self._words = words
        self.place()

    def _said(self):
        return self._words, " · log" if self._track.logarithmic else ""

    def place(self):
        """As wide as what it says, where there is room for that."""
        metrics = QFontMetricsF(text_font(FONT_CAPTION))
        wide = math.ceil(metrics.horizontalAdvance("".join(self._said()))) + 2 * NAME_PAD + CHEVRON + 2
        room = self._track.width() - self._track.INSET
        self.setGeometry(self._track.INSET - NAME_PAD, 0, min(wide, room), NAME_HEIGHT)
        self._track.set_named(0 if self.isHidden() else self.geometry().right())
        self.update()

    def enterEvent(self, event):
        super().enterEvent(event)
        self._track.look_away()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        palette = theme_manager.palette
        if self.underMouse() or self.isDown():
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["fill_hover" if self.isDown() else "fill"]))
            painter.drawRoundedRect(QRectF(self.rect()), RADIUS_S, RADIUS_S)
        painter.setFont(text_font(FONT_CAPTION))
        metrics = QFontMetricsF(painter.font())
        words, more = self._said()
        room = self.width() - 2 * NAME_PAD - CHEVRON - 2 - metrics.horizontalAdvance(more)
        first, _, of_what = words.partition(", ")
        if metrics.horizontalAdvance(words) > room and metrics.horizontalAdvance(f"{first}, {of_what[:4]}…") > room:
            words = first  # ("Peak", not "Peak, w…")
        words = metrics.elidedText(words, Qt.ElideRight, room)
        painter.setPen(QColor(palette["text_2"]))
        painter.drawText(QPointF(NAME_PAD, NAME_AT), words)
        end = NAME_PAD + metrics.horizontalAdvance(words)
        painter.setPen(QColor(palette["text_3"]))
        painter.drawText(QPointF(end, NAME_AT), more)
        end += metrics.horizontalAdvance(more) + 2
        draw_icon(painter, "chevron-down", QRectF(end, 0.5, CHEVRON, NAME_HEIGHT), palette["text_3"])
        painter.end()


class Bubble(QWidget):
    """What the track says of the image under the mouse: a small picture of
    it, and lines of text. It lies over the image and lets the mouse through."""

    PICTURE = 96  # px, its longer side
    LINE = 16  # px
    WIDEST = 220  # px: a longer line (a file's name) loses its middle
    SHADOW = 10  # px round it

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._lines, self._image, self._pictured = (), None, True
        self.hide()

    def show_at(self, place, lines, image=None, pictured=True):
        """Stand over ``place`` (a point of the parent) with ``lines`` and
        ``image``, a QImage, or None while there is none; no room is kept for
        one if none will come (not ``pictured``)."""
        metrics = [QFontMetricsF(self._font(at)) for at in range(len(lines))]
        self._lines = tuple(one.elidedText(line, Qt.ElideMiddle, self.WIDEST) for one, line in zip(metrics, lines))
        self._image, self._pictured = image, pictured
        widest = max(one.horizontalAdvance(line) for one, line in zip(metrics, self._lines))
        width = math.ceil(max(widest, self.PICTURE * pictured)) + 2 * SPACE_S + 2 * self.SHADOW
        height = (self.PICTURE + SPACE_XS) * pictured + self.LINE * len(self._lines) + 2 * SPACE_S + 2 * self.SHADOW
        room = self.parentWidget().width()
        self.setGeometry(
            min(max(SPACE_XS - self.SHADOW, place.x() - width // 2), room - width - SPACE_XS + self.SHADOW),
            place.y() - height + self.SHADOW, width, height,
        )
        self.show()
        self.raise_()
        self.update()

    @staticmethod
    def _font(line):
        """The first line is a time, the others are smaller."""
        return text_font(FONT_CAPTION) if line else text_font(FONT_BODY, "medium")

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        palette = theme_manager.palette
        card = QRectF(self.rect()).adjusted(self.SHADOW, self.SHADOW, -self.SHADOW, -self.SHADOW)
        painter.setPen(Qt.NoPen)
        for off in range(self.SHADOW, 0, -2):  # (a soft shadow, a little lower than the card)
            painter.setBrush(QColor(0, 0, 0, 14))
            painter.drawRoundedRect(card.adjusted(-off, 2 - off, off, off), RADIUS_LG + off, RADIUS_LG + off)
        painter.setPen(QPen(QColor(palette["line"]), 1))
        painter.setBrush(QColor(palette["overlay"]))
        painter.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS_LG, RADIUS_LG)
        y = card.top() + SPACE_S
        if self._pictured:
            well = QRectF((self.width() - self.PICTURE) / 2, y, self.PICTURE, self.PICTURE)
            paint_picture(painter, well, self._image)
            y = well.bottom() + SPACE_XS
        for at, line in enumerate(self._lines):
            painter.setFont(self._font(at))
            painter.setPen(QColor(palette["text" if not at else "text_2"]))
            painter.drawText(QRectF(0, y, self.width(), self.LINE), Qt.AlignCenter, line)
            y += self.LINE
        painter.end()


class _StillLabel(QLabel):
    """As large as its words need, and no narrower than ``room``. It has a fixed size, as
    any other has all of the window laid out anew with each word it is given: 25 times a
    second while images play."""

    room = 0

    def setText(self, text):
        super().setText(text)
        self.fix()

    def fix(self):
        letters = self.fontMetrics()  # (its own hint is never smaller than the size it has)
        words = letters.boundingRect(QRect(0, 0, 2000, 2000), int(self.alignment()), self.text())
        self.setFixedSize(max(words.width(), self.room), letters.height())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange:
            self.fix()


class Words(QPushButton):
    """Two lines to press: what is shown, and under it in small which of how
    many that is."""

    def __init__(self, name):
        super().__init__()
        self.setObjectName("StripButton")
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.NoFocus)  # (the image keeps the keys)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_S, SPACE_XS, SPACE_S, SPACE_XS)
        layout.setSpacing(0)
        self.first, self.second = _StillLabel(), _StillLabel()
        for label, role in ((self.first, "Strong"), (self.second, "Caption")):
            label.setObjectName(role)
            label.setTextInteractionFlags(Qt.NoTextInteraction)
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            layout.addWidget(label, 0, Qt.AlignLeft)

    def text(self):
        return self.first.text()

    def set_words(self, first, second=""):
        self.first.setText(first)
        self.second.setText(second)
        self.second.setVisible(bool(second))

    def keep_room(self, first, second):
        """As wide as any of the words, two lists, need in the ``first`` line and in the
        ``second`` from now on: nothing moves as others as long come and go."""
        for label, texts in ((self.first, first), (self.second, second)):
            metrics = QFontMetricsF(label.font())
            widths = (metrics.horizontalAdvance(with_widest_digits(metrics, text)) for text in texts)
            label.room = math.ceil(max(widths, default=0))
            label.fix()
        self.updateGeometry()

    def sizeHint(self):
        return self.layout().sizeHint()

    minimumSizeHint = sizeHint


# What the arrows do, up and down: its name, its key, and what the last one is called
FREQUENCY_STEPS = ("Next higher frequency", "Alt+Up", "highest"), ("Next lower frequency", "Alt+Down", "lowest")


class Arrows(QWidget):
    """Up and down, one over the other or ``beside`` it, to the next of several:
    ``stepped`` says which way."""

    stepped = pyqtSignal(int)
    wanted = True  # whether there is something to go to

    def __init__(self, beside=False):
        super().__init__()
        layout = (QHBoxLayout if beside else QVBoxLayout)(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.up, self.down = QToolButton(), QToolButton()
        for button, icon, way in ((self.up, "chevron-up", 1), (self.down, "chevron-down", -1)):
            button.setObjectName("StripArrow")
            button.setFocusPolicy(Qt.NoFocus)
            button.setFixedSize(QSize(24, 24))
            button.clicked.connect(lambda _on, way=way: self.stepped.emit(way))
            set_icon(button, icon, 14)
            layout.addWidget(button)

    def tell(self, current, count, up, down):
        """They go through ``count`` things, the ``current`` one (-1: none) is shown.
        ``up`` and ``down`` say of each: (what it does, its key or "", what the one is
        called that there is nothing beyond)."""
        for button, last, (name, key, end) in ((self.up, count - 1, up), (self.down, 0, down)):
            button.setEnabled(current not in (-1, last))
            button.setAccessibleName(name)
            button.setToolTip(name + f" ({key})" * bool(key) + f": this is the {end}" * (current == last))


class TimelineStrip(QFrame):
    """The whole of it: the image before, Play, the image after, the track, the
    time on screen with which of how many images that is, the frequency where
    there are several, and all the images at a glance. (The planes of a cube
    have a control of their own beside the frequency: core/planes.py.)"""

    HEIGHT = 56

    play_asked = pyqtSignal()
    fps_chosen = pyqtSignal(int)
    frequency_asked = pyqtSignal()  # another one is to be chosen
    frequency_stepped = pyqtSignal(int)  # to the next one up (1), or down (-1)
    place_asked = pyqtSignal()  # another image is looked for
    appeared, vanished = pyqtSignal(), pyqtSignal()

    def __init__(self, speeds, parent=None):
        super().__init__(parent)
        self.setObjectName("Timeline")
        self.setFixedHeight(self.HEIGHT)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE_M, 0, SPACE_M, 0)
        layout.setSpacing(0)

        # (their tooltips come with the file list: core/file_navigation.py)
        self.previous_button = self._step_button("Previous image", "chevron-left")
        self.next_button = self._step_button("Next image", "chevron-right")
        self.play_button = QPushButton()
        self.play_button.setObjectName("PlayButton")
        self.play_button.setFocusPolicy(Qt.NoFocus)  # (the image keeps the keys)
        self.play_button.clicked.connect(self.play_asked)
        self.playing = False
        self._show_playing()
        for button in (self.previous_button, self.play_button, self.next_button):
            layout.addWidget(button)
            layout.addSpacing(SPACE_XS)
        # How fast it plays: at the button for the right one of the mouse, and
        # on the page Time
        self.speed_menu = QMenu(self)
        self.speeds = QActionGroup(self.speed_menu)
        for fps in speeds:
            action = self.speeds.addAction(f"{fps} images a second")
            action.setIconText(str(fps))
            action.setCheckable(True)
            action.setData(fps)
            action.triggered.connect(lambda _on, fps=fps: self.fps_chosen.emit(fps))
            self.speed_menu.addAction(action)
        self.play_button.setContextMenuPolicy(Qt.CustomContextMenu)
        self.play_button.customContextMenuRequested.connect(
            lambda at: self.speed_menu.popup(self.play_button.mapToGlobal(at))
        )
        layout.addSpacing(SPACE_S)

        self.track = Track()
        layout.addWidget(self.track, 1)
        # What the curve is of; it has the menu of the strip
        self.curve_label = self.more_button = CurveName(self.track)
        layout.addSpacing(SPACE_S)

        self.place_button = Words("Find an image")
        self.place_button.setToolTip(FIND_TIP)
        self.place_button.clicked.connect(self.place_asked)
        self.time_label, self.place_label = self.place_button.first, self.place_button.second
        layout.addWidget(self.place_button)

        self.frequency_button = Words("Frequency")
        self.frequency_button.setToolTip(
            "Go to a frequency…: the image of the same time is shown there (Alt+Up, Alt+Down: the next one)"
        )
        self.frequency_button.clicked.connect(self.frequency_asked)
        self._frequencies = []
        self.frequency_arrows = Arrows()
        self.frequency_arrows.stepped.connect(self.frequency_stepped)
        for widget in (self.frequency_button, self.frequency_arrows):
            layout.addWidget(widget)
            widget.hide()
        self.channel_slot = QHBoxLayout()
        self.channel_slot.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.channel_slot)

        self.all_button = QPushButton("All images")
        self.all_button.setObjectName("StripButton")
        self.all_button.setAccessibleName("All images")
        self.all_button.setFocusPolicy(Qt.NoFocus)
        self.all_button.setCheckable(True)
        self.all_button.setFixedHeight(CONTROL_HEIGHT)
        set_icon(self.all_button, "layout-grid", 16)
        layout.addSpacing(SPACE_S)
        layout.addWidget(self.all_button)

        # Over the image, so a child of the window: made when first needed
        self._bubble = None

    @staticmethod
    def _step_button(name, icon):
        button = QToolButton()
        button.setObjectName("StripArrow")
        button.setAccessibleName(name)
        button.setFocusPolicy(Qt.NoFocus)
        button.setFixedSize(QSize(CONTROL_HEIGHT, CONTROL_HEIGHT))
        set_icon(button, icon, 16)
        return button

    # ------------------------------------------------------ what it shows
    def set_playable(self, why_not=""):
        """Play can be pressed, or not: ``why_not`` says why."""
        self.play_button.setEnabled(not why_not)
        self._why_not = why_not
        self._show_playing()

    _why_not, _timeless, _exact, _name, untimed = "", "", True, None, ()

    @property
    def timed(self):
        """Whether it is known when each image was taken."""
        return self.track.times is not None and self._exact

    @property
    def decimals(self):
        """Of a second, that the times of the images are said with."""
        return self.track.decimals if self.timed else 0

    def set_playing(self, playing):
        if playing != self.playing:
            self.playing = playing
            self._show_playing()

    def _show_playing(self):
        button = self.play_button
        set_icon(button, "pause" if self.playing else "play", 16, ink="accent_text" if self.playing else "text")
        button.setAccessibleName("Pause" if self.playing else "Play")
        button.setToolTip(
            self._why_not or ("Pause (Space)" if self.playing else "Play (Space): show the images one after another")
        )
        button.setProperty("playing", self.playing)
        button.style().unpolish(button)
        button.style().polish(button)

    def set_fps(self, fps):
        for action in self.speeds.actions():
            action.setChecked(action.data() == fps)

    @property
    def named(self):
        """Whether each has a name of its own: its time, or of a channel its
        frequency."""
        return self.timed or self._name is not None

    def has_name(self, index):
        """Whether the image has that: the header of one among others may say no time."""
        return self.named and not (self.timed and index in self.untimed)

    def set_series(self, count, times=None, gaps=(), timeless="", exact=True, name=None, alone="", untimed=()):
        """``count`` images, taken at ``times`` (see Scale). Without them, or
        while they are not ``exact`` (the ruler has them, no image is said to be
        of one), ``timeless`` says why, under the number; or it is what one is
        called ("channel"), and ``name(index)`` which it is ("110.00 MHz").
        ``alone`` is said of a single one, of which no curve can be drawn, or while
        there is none.
        ``untimed``: the places of those whose own time is not known, which stand
        at that of another."""
        self._timeless, self._exact, self._name, self.untimed = timeless, exact, name, untimed
        self.track.alone = alone if count < 2 else ""
        self.track.set_series(count, times, gaps)
        self.hide_bubble()
        self.set_place_width()

    def set_left_out(self, files):
        """``files`` of the folder that are not along the track: what to say
        of each."""
        said = [f"Not on the strip: {files[0]}", *files[1:FEW]] if files else []
        if len(files) > FEW:
            said.append(f"and {len(files) - FEW:,} more")
        self.place_button.setToolTip("\n".join([FIND_TIP, *said]))

    def set_caption(self, words, tip=""):
        """What the curve is of, at its beginning; ``tip`` says it in full."""
        self.curve_label.setToolTip(tip)
        self.curve_label.setVisible(bool(words) and not self.track.alone)
        self.curve_label.setText(words)

    def set_curve(self, values, measured=1.0, apart=()):
        """See Track.set_values."""
        self.track.set_values(values, measured, apart)
        self.curve_label.place()  # (it says whether it is logarithmic)

    def set_scaling(self, scaling):
        self.track.set_scaling(scaling)
        self.curve_label.place()

    def set_current(self, index):
        """The image on screen."""
        self.track.set_current(index)
        self._say_place()

    def _say_place(self):
        index = self.track.current
        there, count = 0 <= index < self.track.count, self.track.count
        self.place_button.set_words(
            self._time_of(index) if there else "—",
            self._place_text(index) if there else counted(count, "image") if count else self._timeless if self.track.alone else "",
        )

    def _time_of(self, index, own=True):
        """The time of an image, or without times its name, or its number. ``own``
        False: the time it stands at, also where that is another's."""
        if self.timed:
            return NO_TIME if own and index in self.untimed else time_text(self.track.times[index], self.track.decimals)
        return self.number_text(index) if self._name is None else self._name(index)

    @property
    def over_days(self):
        """Whether the images are of more than one day."""
        times = self.track.times
        return self.timed and times[-1] - times[0] >= 86400

    def when_text(self, index, own=True):
        """The time of an image, with its date where they go over days, or what it
        is ``named``; ``own`` as in _time_of."""
        when = self._time_of(index, own)
        return f"{moment(self.track.times[index]):%Y-%m-%d} {when}" if self.over_days and when != NO_TIME else when

    def when_in_short(self, index):
        """That where there is one line for two of them: "10 Mar 06:20", or the day
        alone where they go over years, "10 Mar 2023"."""
        if not self.over_days or index in self.untimed:
            return self.when_text(index)
        first, when, last = (moment(self.track.times[place]) for place in (0, index, -1))
        return f"{when.day} {when:%b} {when.year if first.year != last.year else f'{when:%H:%M}'}"

    def number_text(self, index):
        """``14 of 59``"""
        return f"{index + 1:,} of {self.track.count:,}"

    def _place_text(self, index):
        if not self.timed:
            return self._timeless if self._name is None else f"{self._timeless} {self.number_text(index)}"
        when = moment(self.track.times[index]) if self.over_days and index not in self.untimed else None
        return " · ".join([*([f"{when.day} {when:%b}"] if when else []), self.number_text(index)])

    def set_frequencies(self, names, current):
        """What the frequencies are called that there are images at, and which is
        on screen; with one or none there is no choice, and no button."""
        button, arrows, there = self.frequency_button, self.frequency_arrows, 0 <= current < len(names)
        arrows.wanted = len(names) > 1
        button.setVisible(arrows.wanted)
        if names != self._frequencies:
            self._frequencies = names
            button.keep_room(names, [f"{len(names):,} of {len(names):,}"])
        button.set_words(names[current] if there else "Frequency", f"{current + 1:,} of {len(names):,}" if there else "")
        arrows.tell(current if there else -1, len(names), *FREQUENCY_STEPS)
        self.give_way()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.give_way()

    def give_way(self):
        """In a narrow window the track goes before what can be had by a key."""
        arrows = self.findChildren(Arrows)
        for words, there, least in ((True, True, LONG), (False, True, SHORT), (False, False, 0)):
            self.all_button.setText("All images" if words else "")
            for one in arrows:
                one.setVisible(there and one.wanted)
            if self.width() - self._without_track() >= least:
                return

    def _without_track(self):
        """px that all beside the track needs."""
        layout = self.layout()
        margins, items = layout.contentsMargins(), [layout.itemAt(at) for at in range(layout.count())]
        items += [self.channel_slot.itemAt(at) for at in range(self.channel_slot.count())]
        needs = margins.left() + margins.right()
        for item in items:
            widget = item.widget()
            if widget is None:
                needs += item.sizeHint().width() if item.spacerItem() is not None else 0
            elif widget is not self.track and not widget.isHidden():
                needs += widget.sizeHint().width()
        return needs

    def set_place_width(self):
        """What says which image is on screen has the room it takes at its
        widest: nothing moves while they play."""
        last = self.track.count - 1
        if last >= 0:
            some = range(last + 1)[:: max(1, last)] if self._name is not None and not self.timed else [last]
            # (the times of some are only just being read, and would take room from the track then)
            later = ["00:00:00"] if self._name is None and not self.timed else [self._time_of(last, own=False)]
            self.place_button.keep_room([*map(self._time_of, some), *later], [self._place_text(last)])
        self._say_place()
        self.give_way()

    def contextMenuEvent(self, event):
        """A right click anywhere on it opens its menu."""
        self.more_button.menu().popup(event.globalPos())

    # ---------------------------------------------------------- the bubble
    def show_bubble(self, index, lines, image=None, pictured=True):
        """Say ``lines`` of the image ``index``, and show ``image`` (a
        QImage) of it, over its place on the track; see Bubble.show_at."""
        if self._bubble is None or self._bubble.parentWidget() is not self.window():
            self._bubble = Bubble(self.window())
            self.destroyed.connect(self._bubble.deleteLater)  # (it is the window's, which goes on)
        x = round(self.track.x_of(index))
        top = self.mapTo(self.window(), QPoint(0, 0)).y()
        place = self.track.mapTo(self.window(), QPoint(x, 0))
        self._bubble.show_at(QPoint(place.x(), top - SPACE_XS), lines, image, pictured)

    def hide_bubble(self):
        if self._bubble is not None:
            self._bubble.hide()

    def showEvent(self, event):
        super().showEvent(event)
        self.appeared.emit()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.hide_bubble()
        self.vanished.emit()
