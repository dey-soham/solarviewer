"""
The timeline under an image: a series of images as a track in time, with their
light curve over it and a mark on the one on screen, to be dragged, clicked
and played along.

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
from PyQt5.QtCore import QPoint, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import (
    QAction,
    QActionGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .icons import transport_icon
from .styles import (
    FONT_META,
    FONT_SMALL,
    RADIUS,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    mono_font,
    theme_manager,
    themed,
)
from .time_ruler import LABEL_ROOM, TICK_STEPS, clock, tick_step

EPOCH = datetime(1970, 1, 1)
# Between the labels of the ruler, in hours: from a second to years
STEPS = (
    *(seconds / 3600 for seconds in (1, 2, 5, 10, 15, 30)), *TICK_STEPS,
    *(24 * days for days in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000)),
)
SECONDS_ROOM = 72  # px between labels with seconds in them, or a year (LABEL_ROOM: without)
COUNT_ROOM = 40  # and between numbers

CUT = 22  # px, a gap too long to be drawn as long as it is
MARK = 5  # px, an image's dot (as in the Helioviewer browser's band)
DENSE_PX = 7  # px per image: with less room only the curve is drawn
HANDLE = 5  # px, the radius of the handle that is dragged
DRAG_PX = 4  # a press that moves this far is a drag
NARROW = 800  # px of the whole strip: under this it leaves out the date, for a longer track
NARROWER = 680  # and under this, where it has frequencies to choose from, what the curve is of
FEW = 5  # of the files that are left out, so many are named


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
    """The track: the curve over its base line, the ruler's labels under it,
    the mark on the image on screen with a handle to drag."""

    went_to = pyqtSignal(int)  # an image clicked
    dragged = pyqtSignal(int)  # the image the mark is dragged to
    let_go = pyqtSignal(int)  # and where it was let go
    wheeled = pyqtSignal(int)  # a notch of the wheel: 1 on, -1 back
    part_marked = pyqtSignal(object)  # (first, last) of the images to play; None: all
    hovered = pyqtSignal(int)  # the image under the mouse; -1: the mouse has left

    INSET = 10  # px left free at either end
    RULER = 17  # px of the labels under the base line
    LABEL = 11  # px, the middle of a label under that

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(80, 44)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Timeline")
        self.count = 0
        self.times = None
        self.decimals = 0  # of a second, that tell the images' times apart
        self.values = None  # of the curve, NaN where not known
        self.current = -1  # the image on screen
        self.part = None
        self._gaps = ()
        self._scale = self._heights = None
        self._still = None  # what stays as it is while images play: (what it was drawn for, its pixmap)
        self._press = None  # where the mouse was pressed
        self._dragging = False  # and it was moved from there
        self._drag = -1  # the image the mark is dragged to
        self.marking = None  # the image a part is marked from
        self._under = -1  # the image under the mouse
        self._over = None  # where the mouse is, while it is over the track
        self._turned = 0  # of the wheel, in eighths of a degree
        themed(self, lambda _palette: self.update())

    # ------------------------------------------------------ what it shows
    def set_series(self, count, times=None, gaps=()):
        """``count`` images, taken at ``times`` (see Scale)."""
        self.count, self._gaps = count, gaps
        self.times = None if times is None else np.asarray(times, float)
        self.decimals = _decimals(self.times)
        self.values = None
        self.part, self.marking = None, None
        self.current = self._drag = -1
        self._look_at(-1)
        self._renew()

    def set_values(self, values):
        """The light curve: a value for each image, NaN where there is none
        (yet)."""
        self.values = values
        self._renew(scale=False)

    def set_current(self, index):
        """The image on screen."""
        if index != self.current:
            self.current = index
            self.update()

    def set_part(self, part):
        """The images that are played, (first, last), or None for all."""
        if part != self.part:
            self.part = part
            self.update()

    def _renew(self, scale=True):
        if scale:
            self._scale = None
        self._heights = self._still = None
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

    # ------------------------------------------------------------ painting
    def _base(self):
        return self.height() - self.RULER - 0.5

    def paintEvent(self, _event):
        if not self.count:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        palette = theme_manager.palette
        painter.drawPixmap(0, 0, self._standing(palette))
        self._paint_part(painter, palette)
        shown = self._drag if self._drag >= 0 else self.current
        tag = self._paint_mark(painter, palette, shown) if 0 <= shown < self.count else None
        self._paint_labels(painter, palette, tag)
        if 0 <= self._under < self.count:
            painter.setPen(QPen(QColor(palette["text_secondary"]), 1))
            x = round(self.x_of(self._under)) + 0.5
            painter.drawLine(QPointF(x, 0), QPointF(x, self._base()))
        painter.end()

    def _standing(self, palette):
        """The base line, the curve and the dots, as they stay from image to
        image."""
        what = self.devicePixelRatioF(), theme_manager.current_theme
        if self._still is None or self._still[0] != what:
            still = QPixmap(self.size() * self.devicePixelRatioF())
            still.setDevicePixelRatio(self.devicePixelRatioF())
            still.fill(Qt.transparent)
            painter = QPainter(still)
            painter.setRenderHint(QPainter.Antialiasing)
            self._paint_base(painter, palette)
            self._paint_curve(painter, palette)
            painter.end()
            self._still = what, still
        return self._still[1]

    def _paint_base(self, painter, palette):
        """The base line, broken where time is left out, and the ruler's
        lines through the curve."""
        base, scale = self._base(), self.scale
        painter.setPen(QPen(QColor(palette["plot_grid"]), 1))
        for x, _text in scale.ticks():
            painter.drawLine(QPointF(round(self.INSET + x) + 0.5, 2), QPointF(round(self.INSET + x) + 0.5, base + 3))
        painter.setPen(QPen(QColor(palette["outline"]), 1))
        pieces = [(self.x_of(first), self.x_of(last)) for first, last in scale.pieces()]
        pieces[0] = 0, pieces[0][1]
        pieces[-1] = pieces[-1][0], self.width()
        for left, right in pieces:
            painter.drawLine(QPointF(left, base), QPointF(right, base))
        for (_left, end), (start, _right) in zip(pieces, pieces[1:]):
            if start - end >= 12:  # two strokes: time is left out here
                for middle in ((end + start) / 2 - 2, (end + start) / 2 + 2):
                    painter.drawLine(QPointF(middle - 2, base + 4), QPointF(middle + 2, base - 4))

    def heights(self):
        """How high the curve is over each image (y on this widget), NaN
        where it has no value."""
        if self._heights is None:
            self._heights = self._find_heights()
        return self._heights

    def _find_heights(self):
        if self.values is None:
            return np.full(self.count, np.nan)
        values = np.where(np.isfinite(self.values), self.values, np.nan)
        known = values[~np.isnan(values)]
        if not len(known):
            return values
        low, high = known.min(), known.max()
        top, bottom = HANDLE + 0.5, self._base() - 4.0
        if high <= low:
            return np.where(np.isnan(values), values, (top + bottom) / 2)
        return bottom - (values - low) / (high - low) * (bottom - top)

    def _paint_curve(self, painter, palette):
        x, y, base = self.INSET + self.scale.x, self.heights(), self._base()
        known = np.flatnonzero(~np.isnan(y))
        accent = QColor(palette["highlight"])
        ground = QLinearGradient(0, 0, 0, base)
        for at, alpha in ((0, 90), (1, 16)):
            colour = QColor(accent)
            colour.setAlpha(alpha)
            ground.setColorAt(at, colour)
        # (a line from one image to the next, but not over a gap)
        piece = np.searchsorted(np.asarray(self._gaps, int), known)
        for run in np.split(known, np.flatnonzero(np.diff(piece)) + 1):
            if len(run) < 2:
                continue
            line = _polygon(*_thinned(x[run], y[run]))
            painter.setPen(Qt.NoPen)
            painter.setBrush(ground)
            painter.drawPolygon(QPolygonF([QPointF(x[run[0]], base), *line, QPointF(x[run[-1]], base)]))
            painter.setPen(QPen(accent, 1.25))
            painter.setBrush(Qt.NoBrush)
            painter.drawPolyline(line)
        if self.dotted():
            painter.setPen(Qt.NoPen)
            for at in range(self.count):
                painter.setBrush(accent if not np.isnan(y[at]) else QColor(palette["text_faint"]))
                painter.drawEllipse(QPointF(x[at], base if np.isnan(y[at]) else y[at]), MARK / 2, MARK / 2)
        elif len(known) and len(known) < 2:
            painter.setPen(Qt.NoPen)
            painter.setBrush(accent)
            painter.drawEllipse(QPointF(x[known[0]], y[known[0]]), MARK / 2, MARK / 2)

    def dotted(self):
        """Whether there is room for a dot at each image."""
        return self.count * DENSE_PX <= self.width()

    def _paint_labels(self, painter, palette, tag):
        """The ruler's labels, those left out that the mark's (at ``tag``)
        or the last one stands in the way of."""
        painter.setFont(mono_font(FONT_META))
        painter.setPen(QColor(palette["text_dim"]))
        end = -math.inf
        for x, text in self.scale.ticks():
            width = painter.fontMetrics().horizontalAdvance(text)
            left = min(max(0.0, self.INSET + x - width / 2), self.width() - width)
            box = QRectF(left, self._base() + self.LABEL - 7, width, 14)
            if left < end + SPACE_S or (tag is not None and box.intersects(tag.adjusted(-SPACE_XS, 0, SPACE_XS, 0))):
                continue
            painter.drawText(box, Qt.AlignCenter, text)
            end = box.right()

    def _paint_mark(self, painter, palette, index):
        """The mark on an image, with its handle on the curve (on the base
        line where there is none) and its time under it. Returns where that
        is."""
        x, base, y = self.x_of(index), self._base(), self.heights()[index]
        line = round(x) + 0.5
        painter.setPen(QPen(QColor(palette["text_strong"]), 1))
        painter.drawLine(QPointF(line, 0), QPointF(line, base))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette["slider_handle"]))
        painter.drawEllipse(QPointF(line, base if np.isnan(y) else y), HANDLE, HANDLE)
        painter.setFont(mono_font(FONT_META))
        text = self.text_of(index)
        width = painter.fontMetrics().horizontalAdvance(text) + SPACE_S
        box = QRectF(min(max(0.0, x - width / 2), self.width() - width), base + self.LABEL - 7, width, 14)
        painter.fillRect(box.adjusted(0, 1.5, 0, -1), QColor(palette["highlight_soft"]))
        painter.setPen(QColor(palette["text"]))
        painter.drawText(box, Qt.AlignCenter, text)
        return box

    def _paint_part(self, painter, palette):
        part = self.part
        if self.marking is not None and self._under >= 0:
            part = tuple(sorted((self.marking, self._under)))
        if part is None:
            return
        ground = QColor(palette["highlight"])
        ground.setAlpha(50)
        left, right = self.x_of(part[0]) - 2, self.x_of(part[1]) + 2
        painter.fillRect(QRectF(left, 0, right - left, self._base()), ground)

    def text_of(self, index):
        """What the mark says of an image, among the ruler's labels: its
        time, its day where these are days, or its number."""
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
    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not self.count:
            super().mousePressEvent(event)
            return
        if event.modifiers() & Qt.ShiftModifier:
            self.marking = self.index_at(event.x())
        else:
            self._press = event.x()
        self.update()

    def mouseMoveEvent(self, event):
        if not self.count:
            return
        index = self.index_at(event.x())
        if self._press is not None and (self._dragging or abs(event.x() - self._press) >= DRAG_PX):
            self._dragging = True
            self._look_at(-1)  # (the image itself is on screen)
            if index != self._drag:
                self._drag = index
                self.dragged.emit(index)
                self.update()
        else:
            self._over = event.x()
            self._look_at(index)

    def _look_at(self, index):
        """The mouse is over an image, or over none (-1)."""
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
            self._look_at(self.index_at(self._over))

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            super().mouseReleaseEvent(event)
            return
        press, self._press = self._press, None
        dragging, self._dragging = self._dragging, False
        marking, self.marking = self.marking, None
        self._drag = -1
        self.update()
        if marking is not None:
            part = tuple(sorted((marking, self.index_at(event.x()))))
            if part[0] < part[1]:
                self.part_marked.emit(part)
        elif dragging:
            self.let_go.emit(self.index_at(event.x()))
        elif press is not None:
            self.went_to.emit(self.index_at(press))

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


class Bubble(QWidget):
    """What the track says of the image under the mouse: a small picture of
    it, and lines of text. It lies over the image and lets the mouse through."""

    PICTURE = 96  # px, its longer side
    LINE = 15  # px
    WIDEST = 220  # px: a longer line (a file's name) loses its middle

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
        width = math.ceil(max(widest, self.PICTURE * pictured)) + 2 * SPACE_S
        height = (self.PICTURE + SPACE_XS) * pictured + self.LINE * len(self._lines) + 2 * SPACE_S
        room = self.parentWidget().width()
        self.setGeometry(
            min(max(SPACE_XS, place.x() - width // 2), room - width - SPACE_XS), place.y() - height, width, height
        )
        self.show()
        self.raise_()
        self.update()

    def _font(self, line):
        """The first line is a time, the others are smaller."""
        if not line:
            return mono_font(FONT_SMALL)
        font = QFont(self.font())
        font.setPointSize(FONT_META)
        return font

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        palette = theme_manager.palette
        painter.setPen(QPen(QColor(palette["border_light"]), 1))
        painter.setBrush(QColor(palette["surface_elevated"]))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
        y = SPACE_S
        if self._pictured:
            well = QRectF((self.width() - self.PICTURE) / 2, y, self.PICTURE, self.PICTURE)
            painter.fillRect(well, QColor(palette["canvas"]))
            y = well.bottom() + SPACE_XS
        if self._image is not None:
            size = QSize(self._image.size()).scaled(self.PICTURE, self.PICTURE, Qt.KeepAspectRatio)
            box = QRectF(0, 0, size.width(), size.height())
            box.moveCenter(well.center())
            painter.drawImage(box, self._image)
        for at, line in enumerate(self._lines):
            painter.setFont(self._font(at))
            painter.setPen(QColor(palette["text" if not at else "text_secondary"]))
            painter.drawText(QRectF(0, y, self.width(), self.LINE), Qt.AlignCenter, line)
            y += self.LINE
        painter.end()


class TimelineStrip(QFrame):
    """The whole of it: Play, how fast, the track, the time on screen, the
    frequency where there are several, and a menu for the rest (filled by the
    owner: ``more_button.setMenu``)."""

    play_asked = pyqtSignal()
    fps_chosen = pyqtSignal(int)
    frequency_chosen = pyqtSignal(int)  # which of those it was given
    appeared, vanished = pyqtSignal(), pyqtSignal()

    def __init__(self, speeds, parent=None):
        super().__init__(parent)
        self.setObjectName("Timeline")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE_M, 5, SPACE_M, 5)
        layout.setSpacing(SPACE_S)

        self.play_button = QPushButton()
        self.play_button.setObjectName("PlayButton")
        self.play_button.setFocusPolicy(Qt.NoFocus)  # (the image keeps the keys)
        self.play_button.setIconSize(QSize(14, 14))
        self.play_button.clicked.connect(self.play_asked)
        self.playing = False
        themed(self.play_button, lambda _palette: self._show_playing())
        layout.addWidget(self.play_button)

        self.speed_button = self._menu_button("Speed", "How many images a second it plays")
        speed_menu = QMenu(self.speed_button)
        self._speeds = QActionGroup(speed_menu)
        for fps in speeds:
            action = QAction(f"{fps} fps", self._speeds, checkable=True)
            action.setData(fps)
            action.triggered.connect(lambda _checked, fps=fps: self.fps_chosen.emit(fps))
            speed_menu.addAction(action)
        self.speed_button.setMenu(speed_menu)
        layout.addWidget(self.speed_button)

        # What the curve is of, beside it: on the track, the curve and the mark
        # would run through the words
        self.curve_label = QLabel()
        self.curve_label.setObjectName("Meta")
        self.curve_label.setTextInteractionFlags(Qt.NoTextInteraction)
        # (the strip is as high whatever it says: or the image would be drawn anew)
        self.curve_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        layout.addWidget(self.curve_label)

        self.track = Track()
        layout.addWidget(self.track, 1)

        now = QVBoxLayout()
        now.setContentsMargins(SPACE_XS, 0, 0, 0)
        now.setSpacing(0)
        now.addStretch()
        self.time_label = QLabel()
        self.time_label.setObjectName("Mono")
        self.place_label = QLabel()
        self.place_label.setObjectName("Meta")
        for label in (self.time_label, self.place_label):
            label.setTextInteractionFlags(Qt.NoTextInteraction)
            now.addWidget(label)
        now.addStretch()
        layout.addLayout(now)

        self.frequency_button = self._menu_button(
            "Frequency",
            "The images at this frequency are on the timeline. Choose another one for the image "
            "of the same time there (Alt+Up, Alt+Down)",
        )
        self.frequency_menu = QMenu(self.frequency_button)
        self.frequency_button.setMenu(self.frequency_menu)
        self.frequency_button.hide()
        layout.addWidget(self.frequency_button)

        self.more_button = self._menu_button("Timeline menu", "What the curve shows, how it plays, and more")
        self.more_button.setText("…")
        self.more_button.setProperty("opens", "bare")  # (its dots say that there is more)
        layout.addWidget(self.more_button)

        self.following = False
        # Over the image, so a child of the window: made when first needed
        self._bubble = None

    @staticmethod
    def _menu_button(name, tip):
        button = QPushButton()
        button.setObjectName("NavButton")
        button.setProperty("opens", "true")
        button.setAccessibleName(name)
        button.setToolTip(tip)
        button.setFocusPolicy(Qt.NoFocus)
        return button

    # ------------------------------------------------------ what it shows
    def set_playable(self, why_not=""):
        """Play can be pressed, or not: ``why_not`` says why."""
        self.play_button.setEnabled(not why_not)
        self._why_not = why_not
        self._show_playing()

    _why_not, _timeless = "", " "

    def set_playing(self, playing):
        if playing != self.playing:
            self.playing = playing
            self._show_playing()

    def _show_playing(self):
        self.play_button.setIcon(
            transport_icon("pause" if self.playing else "play", theme_manager.palette, "highlight_text")
        )
        self.play_button.setAccessibleName("Pause" if self.playing else "Play")
        self.play_button.setToolTip(
            self._why_not or ("Pause (Space)" if self.playing else "Play the images one after another (Space)")
        )

    def set_fps(self, fps):
        self.speed_button.setText(f"{fps} fps")
        for action in self._speeds.actions():
            action.setChecked(action.data() == fps)

    def set_series(self, count, times=None, gaps=(), timeless=" "):
        """``count`` images, taken at ``times`` (see Scale). Without them
        ``timeless`` is said where the date would be."""
        self._timeless = timeless
        self.track.set_series(count, times, gaps)
        self.hide_bubble()
        self.set_place_width()

    def set_left_out(self, files):
        """``files`` of the folder that are not along the track: what to say
        of each."""
        said = ["Not on the timeline:", *files[:FEW]] if files else []
        if len(files) > FEW:
            said.append(f"and {len(files) - FEW:,} more")
        self.place_label.setToolTip("\n".join(said))

    def set_caption(self, lines, tip="", widest=()):
        """What the curve is of, in short ``lines`` beside it; ``tip`` says it
        in full. ``widest`` are the longest that may come in their place, for
        the track to stay as wide when they do."""
        label = self.curve_label
        label.setText("\n".join(lines))
        label.setToolTip(tip)
        self._make_room()
        metrics = label.fontMetrics()
        label.setMinimumWidth(max((metrics.size(0, line).width() for line in (*lines, *widest)), default=0))

    def set_current(self, index):
        """The image on screen."""
        self.track.set_current(index)
        self._say_place()

    def _say_place(self):
        index = self.track.current
        there = 0 <= index < self.track.count
        self.time_label.setText(self._time_of(index) if there else "—")
        self.place_label.setText(self._place_text(index) if there else f"{self.track.count:,} images")

    def _time_of(self, index):
        """The time of an image, or without times its number."""
        track = self.track
        return time_text(track.times[index], track.decimals) if track.times is not None else self.number_text(index)

    def when_text(self, index):
        """The time of an image, with its date where they go over days."""
        times = self.track.times
        dated = times[-1] - times[0] >= 86400
        return f"{moment(times[index]):%Y-%m-%d} {self._time_of(index)}" if dated else self._time_of(index)

    def number_text(self, index):
        """``14 of 59``"""
        return f"{index + 1:,} of {self.track.count:,}"

    def _place_text(self, index):
        if self.track.times is None:
            said = [self._timeless]
        else:
            said = [self.number_text(index)]
            if self.width() >= NARROW:
                said.insert(0, f"{moment(self.track.times[index]):%Y-%m-%d}")
        return " · ".join([*said, *["following"] * self.following])

    def set_following(self, on):
        """Whether the folder is followed, which is said after the number."""
        self.following = on
        self.set_place_width()

    def set_frequencies(self, names, current):
        """The frequencies there are to choose from, and which is on screen;
        with one or none there is no choice, and no button."""
        self.frequency_button.setVisible(len(names) > 1)
        if [action.text() for action in self.frequency_menu.actions()] != list(names):
            self.frequency_menu.clear()
            for index, name in enumerate(names):
                action = self.frequency_menu.addAction(name)
                action.setCheckable(True)
                action.triggered.connect(lambda _checked, index=index: self.frequency_chosen.emit(index))
        for index, action in enumerate(self.frequency_menu.actions()):
            action.setChecked(index == current)
        self.frequency_button.setText(names[current] if 0 <= current < len(names) else "Frequency")
        self._make_room()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if (event.size().width() < NARROW) != (event.oldSize().width() < NARROW):
            self.set_place_width()
        self._make_room()

    def _make_room(self):
        """What the curve is of is said where that leaves the track long enough
        to go to one image of many."""
        cramped = self.width() < NARROWER and len(self.frequency_menu.actions()) > 1
        self.curve_label.setVisible(bool(self.curve_label.text()) and not cramped)

    def set_place_width(self):
        """What says which image is on screen has the room it takes at its
        widest: nothing moves while they play."""
        last = self.track.count - 1
        for label, text in ((self.time_label, self._time_of(last)), (self.place_label, self._place_text(last))):
            label.setMinimumWidth(label.fontMetrics().horizontalAdvance(text) + SPACE_XS if last >= 0 else 0)
        self._say_place()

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
