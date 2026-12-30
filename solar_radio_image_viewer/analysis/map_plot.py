"""
The maps on screen, with the time across: a time-distance map has the distance
along the line up, and the speeds that were measured on it; a dynamic spectrum
the frequencies. At the right of each is what its colours stand for.
"""

import math
from typing import NamedTuple

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import QPointF, QRectF, QSizeF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

from ..tools.geometry import segment_distance
from ..ui.plot_theme import name_style, style_axis
from ..ui.styles import FONT_CAPTION, SPACE_S, SPACE_XS, theme_manager
from ..ui.value_rows import true_minus
from .plot import NEAR, FrequenciesUp, Marks, SeriesPlot, Values, sharp

GRIP = 34  # px from its foot, that the mark is dragged by where a drag draws a speed
LEAST = 4  # px, of a line that is drawn
COLOURS = 12  # px, how wide the colours beside the map are
RING = 5  # px, the radius of that round the image on screen
SEEN = QColor(255, 255, 255)  # lines on the map, whatever its colours, over ...
SHADOW = QColor(0, 0, 0, 150)


class Streak(NamedTuple):
    """A speed as a line on the map."""

    ends: tuple  # ((x, y), (x, y)) on the axes, the earlier first
    name: str  # "1", "" for the only one
    text: str  # "742 ± 31 km/s"


class MapReading(NamedTuple):
    """What there is at a place on the map."""

    x: float
    y: float
    title: str  # when it is
    rows: tuple  # (name, text) of the rest


def coloured(values, levels, colours, logarithmic=False):
    """``values`` as RGBA bytes: ``colours`` [256, 4] from ``levels[0]`` to
    ``levels[1]``, evenly or by the logarithm; nothing where there is no value."""
    low, high = levels
    with np.errstate(invalid="ignore"):
        if logarithmic:
            values = np.log(np.maximum(values, low))  # (what has none is below the lowest)
            low, high = math.log(low), math.log(high)
        at = np.clip((values - low) * (255.0 / (high - low)), 0, 255)
    known = np.isfinite(at)
    picture = colours[np.where(known, at, 0).astype(np.uint8)]
    picture[~known] = 0
    return picture


class MapMarks(Marks):
    """What lies over the map: besides the image on screen the speeds, and how
    far along the line the mouse is on the image."""

    level = None  # that place, on the axis

    def _paint_still(self, painter):
        """The colours beside the map, from the lowest value to the highest."""
        plot, ground = self._plot, self._plot.ground()
        if plot.map is None:
            return
        colours = plot.colours[::-1]
        there = QRectF(ground.right() + SPACE_S, ground.top() + 0.5, COLOURS, ground.height() - 1)
        painter.drawImage(there, QImage(colours.tobytes(), 1, len(colours), 4, QImage.Format_RGBA8888))
        painter.setPen(QPen(QColor(theme_manager.palette["line"]), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(there)

    def _paint_more(self, painter, palette, ground):
        plot = self._plot
        painter.save()
        painter.setClipRect(ground)
        if self.level is not None:
            y = plot._screen(plot.view[0], self.level).y()
            self._stroke(painter, QPointF(ground.left(), y), QPointF(ground.right(), y), 1.2, Qt.DashLine)
        streaks, taken = plot.streaks_now(), []
        for number, streak in enumerate(streaks):
            self._paint_streak(painter, streak, number == plot.selected)
        for number, streak in enumerate(streaks):
            self._name_streak(painter, ground, streak, number == plot.selected, taken)
        painter.restore()

    @staticmethod
    def _stroke(painter, start, end, width, style=Qt.SolidLine):
        painter.setPen(QPen(SHADOW, width + 2, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(start, end)
        painter.setPen(QPen(SEEN, width, style, Qt.FlatCap if style == Qt.DashLine else Qt.RoundCap))
        painter.drawLine(start, end)

    def _paint_streak(self, painter, streak, selected):
        start, end = (self._plot._screen(*place) for place in streak.ends)
        self._stroke(painter, start, end, 2.6 if selected else 1.4)
        painter.setPen(QPen(SHADOW, 1.2))
        painter.setBrush(SEEN)
        for place in (start, end):
            painter.drawEllipse(place, 4.0, 4.0)

    def _name_streak(self, painter, ground, streak, selected, taken):
        """Its speed beside its middle, on the side that it leans away from;
        nearer to an end where another's (``taken``, rectangles) is. Its
        number, if it has one, is on a disc before that."""
        start, end = (self._plot._screen(*place) for place in streak.ends)
        font = QFont(self.font())
        font.setPointSize(FONT_CAPTION)
        font.setWeight(QFont.DemiBold if selected else QFont.Medium)
        metrics, text = QFontMetricsF(font), true_minus(streak.text)
        height, disc = metrics.height(), QRectF()
        if streak.name:
            disc.setSize(QSizeF(max(height, metrics.horizontalAdvance(streak.name) + SPACE_S), height))
        beside = disc.width() and disc.width() + SPACE_XS  # (the text is)
        width = beside + metrics.horizontalAdvance(text)
        for part in (0.5, 0.75, 0.25, 0.95, 0.05):
            at = start + (end - start) * part
            box = QRectF(at.x() + SPACE_S, at.y() + 2 if end.y() < start.y() else at.y() - height - 2, width, height)
            box.moveRight(min(box.right(), ground.right() - SPACE_S))
            box.moveBottom(min(max(box.bottom(), ground.top() + height), ground.bottom()))
            if not any(box.intersects(other) for other in taken):
                break
        taken.append(box)
        path = QPainterPath()
        path.addText(box.left() + beside, box.top() + metrics.ascent(), font, text)
        painter.strokePath(path, QPen(QColor(0, 0, 0, 190), 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.fillPath(path, SEEN)
        if streak.name:
            disc.moveTopLeft(box.topLeft())
            painter.setPen(QPen(SHADOW, 1.2))
            painter.setBrush(SEEN)
            painter.drawRoundedRect(disc, height / 2, height / 2)
            painter.setFont(font)
            painter.setPen(QColor(0, 0, 0))
            painter.drawText(disc, Qt.AlignCenter, streak.name)

    def _paint_mark(self, painter, palette, ground):
        """(Its line is seen on the map whatever the theme is.)"""
        super()._paint_mark(painter, palette, ground)
        x = sharp(self._plot._screen(self.mark).x())
        self._stroke(painter, QPointF(x, ground.top() + 2), QPointF(x, ground.bottom() - self.KNOB - 1), 1)

    def _paint_reading(self, painter, palette, ground):
        reading, at = self.reading, self._plot._screen(self.reading.x, self.reading.y)
        for start, end in (
            (QPointF(at.x(), ground.top()), QPointF(at.x(), ground.bottom())),
            (QPointF(ground.left(), at.y()), QPointF(ground.right(), at.y())),
        ):
            for colour, width in ((QColor(0, 0, 0, 90), 2.4), (QColor(255, 255, 255, 150), 1)):
                painter.setPen(QPen(colour, width))
                painter.drawLine(start, end)
        self._paint_box(painter, palette, ground, at.x(), reading.title, [(None, *row) for row in reading.rows])


class SpectrumMarks(MapMarks):
    """The image on screen is at a ``level``, too: that of its frequency. The images
    that set no scale have an arrow at the edge, as they have over a curve."""

    def _paint_still(self, painter):
        super()._paint_still(painter)
        painter.setRenderHint(QPainter.Antialiasing)
        self._paint_beyond(painter, QPen(SHADOW, 2.4))

    def _paint_more(self, painter, palette, ground):
        """(Nothing else.)"""

    def _paint_mark(self, painter, palette, ground):
        super()._paint_mark(painter, palette, ground)
        if self.level is not None:
            painter.setBrush(Qt.NoBrush)
            for colour, width in ((SHADOW, 4.4), (SEEN, 2.0)):
                painter.setPen(QPen(colour, width))
                painter.drawEllipse(self._plot._screen(self.mark, self.level), RING, RING)


class MapPlot(SeriesPlot):
    """A time-distance map. ``tell(x, y)`` is asked for the MapReading at a
    place, and ``text_of(ends)`` for what to say of a line that is dragged.
    ``pointed`` says how far along the line the mouse is."""

    over = MapMarks
    # A line is dragged from one place to another: (which of the streaks, None
    # for a new one; its ends)
    line_drawn = pyqtSignal(object, object)
    line_clicked = pyqtSignal(int)

    # (the plot may be asked to draw while it is made)
    map = _image = _key = None
    streaks, selected = (), None
    drags_speed = True  # a drag draws the line of a speed; else it chooses a part of the time
    by_logarithm = False  # the colours go by it
    _held = None  # what the mouse has of a line: (which streak, which end or None for all of it, from where, its ends)
    _dragged = None  # (which streak, its ends) meanwhile

    def __init__(self):
        self.text_of = lambda ends: ""
        self.levels, self.colours = (0.0, 1.0), np.zeros((256, 4), np.uint8)
        self.step = 0.0  # from an image to the next, on the axis
        self.colours_called = "", ""  # what they stand for, and its unit
        super().__init__()
        self._image = pg.ImageItem()
        self.addItem(self._image, ignoreBounds=True)
        self._key = Values("right")  # the values at the colours beside it
        self.plotItem.setAxisItems({"right": self._key})
        self._key.unlinkFromView()
        self._restyle(theme_manager.palette)

    def _restyle(self, palette):
        super()._restyle(palette)
        if self._key is not None:
            style_axis(self._key, palette)
            self._key.setStyle(tickTextOffset=SPACE_S + COLOURS + SPACE_XS + 2)
            self._name_colours()

    # -------------------------------------------------------- what it shows
    def show_map(self, map_, levels, colours, whole, view, by_logarithm=False):
        """Draw ``map_``, one of time_map (None: there is none), with
        ``colours`` from ``levels[0]`` to ``levels[1]``, over the time ``view``."""
        self.map, self.levels, self.colours, self.by_logarithm = map_, levels, colours, by_logarithm
        self.take_axis(whole, view)
        self._draw()

    def name_colours(self, name, unit):
        """What the colours stand for: "Peak", "Jy/beam"."""
        self.colours_called = name, unit

    def _name_colours(self):
        """The axis beside them says so, and which values they go from and to."""
        low, high = self.levels
        if self.by_logarithm:
            low, high = math.log10(low), math.log10(high)
        self._key.empty = self.map is None
        self._key.setRange(low, high)
        self.name_scale(self._key, *self.colours_called, low, high, self.by_logarithm)

    def show_streaks(self, streaks, selected=None):
        """The speeds on the map, and which of them is selected."""
        self.streaks, self.selected = tuple(streaks), selected
        self.marks.update()

    def streaks_now(self):
        """The streaks, with the one that is being dragged where it is."""
        if self._dragged is None:
            return self.streaks
        which, ends = self._dragged
        name = self.streaks[which].name if which is not None else ""
        streak = Streak(ends, name, self.text_of(ends))
        if which is None:
            return (*self.streaks, streak)
        return (*self.streaks[:which], streak, *self.streaks[which + 1 :])

    @property
    def in_sight(self):
        low, high = self.view
        room = self.step / 2 or 0.01 * (high - low) or 0.5  # (the first image and the last are there in full)
        return low - room, high + room

    def _fit_values(self):
        axis = self.getAxis("left")
        axis.empty = self.map is None
        self.getViewBox().setYRange(*(self.map.reach if self.map is not None else (0.0, 1.0)), padding=0)
        self.values_label = f"{self._name} ({self._unit})"
        axis.picture = None
        axis.setLabel(self.values_label, **name_style(theme_manager.palette))
        if self._key is not None:
            self._name_colours()

    def _draw_curves(self, _low, _high, _columns):
        if self._image is None:
            return
        self._image.setVisible(self.map is not None)
        if self.map is None:
            return
        box, ratio = self.getViewBox(), self.devicePixelRatioF()
        size = [max(1, round(length * ratio)) for length in (box.width(), box.height())]
        (left, right), (low, high) = self.in_sight, self.map.reach
        cells = self.map.picture((left, right), (low, high), size)
        self._image.setImage(coloured(cells, self.levels, self.colours, self.by_logarithm), autoLevels=False)
        self._image.setRect(QRectF(left, low, right - left, high - low))

    # -------------------------------------------------------- the mouse
    def _place(self, scene_position):
        """(x, y) on the axes, inside of the map."""
        at, (low, high) = self.getViewBox().mapSceneToView(scene_position), self.map.reach
        return min(max(at.x(), self.view[0]), self.view[1]), min(max(at.y(), low), high)

    def _read_again(self):
        at = self.marks.pointer
        place = self._place(self.mapToScene(at.toPoint())) if at is not None and self.map is not None else None
        self.marks.reading = self.tell(*place) if place is not None and self._dragged is None else None
        self.pointed.emit(place and place[1])
        self.marks.update()

    def _on_mark(self, scene_position):
        """The mark has the time's end of it to be dragged by, where a drag
        from anywhere else draws a line."""
        low = self.ground().bottom() - self.mapFromScene(scene_position).y() <= GRIP
        return super()._on_mark(scene_position) and (low or not self.drags_speed)

    def _streak_at(self, scene_position):
        """(which streak is under the mouse, which of its ends or None), or
        None."""
        here = self.mapFromScene(scene_position)
        for which in reversed(range(len(self.streaks))):
            ends = [self._screen(*place) for place in self.streaks[which].ends]
            far = [math.hypot(end.x() - here.x(), end.y() - here.y()) for end in ends]
            if min(far) <= NEAR:
                return which, far.index(min(far))
            if segment_distance((here.x(), here.y()), *((end.x(), end.y()) for end in ends)) <= NEAR / 2:
                return which, None
        return None

    def _cursor_at(self, scene_position):
        if self._dragged is not None:
            return Qt.CrossCursor if self._dragged[0] is None else Qt.SizeAllCursor
        if self._dragging is None and self._streak_at(scene_position) is not None:
            return Qt.SizeAllCursor
        cursor = super()._cursor_at(scene_position)
        return Qt.CrossCursor if cursor == Qt.ArrowCursor and self.drags_speed else cursor

    def click(self, ev):
        found = self._streak_at(ev.scenePos()) if ev.button() == Qt.LeftButton else None
        if found is not None:
            self.line_clicked.emit(found[0])
        else:
            super().click(ev)

    def _hold(self, scene_position):
        """What a drag from there has: see ``_held``."""
        found, begins = self._streak_at(scene_position), self._place(scene_position)
        if found is not None:
            return *found, begins, self.streaks[found[0]].ends
        if self.drags_speed and not self._on_mark(scene_position):
            return None, 1, begins, (begins, begins)
        return None

    def drag(self, ev):
        """A line is drawn from where the mouse went down, or one that is
        there taken along; else as on any plot."""
        if ev.isStart():
            self._held = self._hold(ev.buttonDownScenePos()) if ev.button() == Qt.LeftButton and self.map is not None else None
        if self._held is None:
            super().drag(ev)
            return
        (which, end, begins, ends), here = self._held, self._place(ev.scenePos())
        if end is None:
            by = here[0] - begins[0], here[1] - begins[1]
            ends = tuple((x + by[0], y + by[1]) for x, y in ends)
        else:
            ends = tuple(here if number == end else place for number, place in enumerate(ends))
        self._dragged = which, ends
        if ev.isFinish():
            self._held = self._dragged = None
            start, stop = (self._screen(*place) for place in ends)
            if math.hypot(stop.x() - start.x(), stop.y() - start.y()) > LEAST:
                self.line_drawn.emit(which, ends)
        self._read_again()


class SpectrumPlot(MapPlot):
    """A dynamic spectrum. ``clicked`` has the place up as well: that of the
    frequency, where the click was on the map."""

    over, values_axis = SpectrumMarks, FrequenciesUp
    drags_speed = False
    apart = ()  # where on the axis the images are that set no scale

    @property
    def beyond(self):
        low, high = self.view
        return [(x, True) for x in self.apart if low <= x <= high]

    def _point_at(self, scene_position):
        return self._place(scene_position)[1] if self.map is not None else None
