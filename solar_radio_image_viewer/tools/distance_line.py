"""
The line a time-distance map is made along, on the image of a pane.

It is drawn with the mouse, a click for each of its points or all of it in one
drag, or is that of the Profile tool, and stays the pane's until there is
another. It shows while the Time series window has the map of it
(``analysis/time_distance.py``): a layer over the canvas then draws it, with
handles at its points to drag it by.
"""

import math

import numpy as np
from PyQt5.QtCore import QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF

from ..processing.line_cut import Line
from ..ui.styles import RADIUS, SPACE_S, theme_manager
from .geometry import snapped_end
from .preview import contrast_colors, halo
from .roi_stats import GRAB_PX
from .series_layer import SeriesLayer

HANDLE = 4.0  # px, the radius of the handles
DOT = 5.0  # px, of the place that is pointed at on the map
DRAG_PX = 6  # a press and a release this far apart are a line, nearer ones a click
HINT = "Click the points of the line, or drag it · double-click or Enter ends it · Backspace takes a point back · Esc gives up"


class DistanceLine:
    """Two or more points on a pane's image, and how many pixels across the
    line are taken together. A line that is changed is another one: ``speeds``
    are those measured along this."""

    def __init__(self, points, width=1):
        self._marks = {}
        self.points = points
        self.width = width
        self.speeds = []  # of analysis/speeds.Speed
        self.drawn = None  # where the Time series window measures it, and ...
        self.seen = None  # ... what it had to go by (analysis/subject.py)

    @property
    def points(self):
        """((x, y), ...) in pixels of the image the pane shows."""
        values = tuple(self._marks.values())
        return tuple(zip(values[::2], values[1::2]))

    @points.setter
    def points(self, points):
        self._marks.update({
            f"{axis}{number}": float(value) for number, point in enumerate(points, 1) for axis, value in zip("xy", point)
        })

    @property
    def marks(self):
        """As MeasuringMixin.measured_points has what a tool keeps on the
        image: the pane moves the points when it shows other pixels."""
        return self._marks, tuple(self._marks)


class LineLayer(SeriesLayer):
    """The pane's line over its image, and the mouse on it: drawing one, and
    dragging a point of it, or all of it. The other buttons, the wheel and the
    rest of the image stay the pane's."""

    ended = pyqtSignal()  # drawing one is over, with a line or without
    pointed = pyqtSignal(object)  # the mouse is on the line, that part (0 to 1) of the way along it; None: not any more

    def __init__(self, tab):
        super().__init__(tab)
        self.dot = None  # what part of the way along the line a place pointed at on the map is
        self._begun = None  # the points of the line being drawn; None: none is
        self._mouse = None  # where the mouse is on the image meanwhile
        self._pressed = None  # where the left button went down
        self._image = None  # that the line is being drawn on
        self._held = None  # what of the line the mouse has: the number of a point, or where it took all of it
        self._dragged = None  # the points of the line while it has it
        self._on_line = False

    # ------------------------------------------------------- what is there
    @property
    def drawing(self):
        """Whether a line is being drawn."""
        return self._begun is not None

    def show_dot(self, part):
        if part != self.dot:
            self.dot = part
            self.update()

    def refresh(self):
        if self.drawing and self._tab.imagename != self._image:
            self.give_up()  # (it was begun on another image)
        super().refresh()

    def _points(self):
        line = self._tab.distance_line
        return self._dragged or (line.points if line is not None else ())

    def _on_image(self, place):
        """A place on this layer in pixels of the image."""
        canvas = self._tab.canvas
        dpr = canvas.device_pixel_ratio
        display = place.x() * dpr, canvas.figure.bbox.height - place.y() * dpr
        return tuple(float(v) for v in self._tab._nav_axes().transData.inverted().transform(display))

    # ---------------------------------------------------------- drawing one
    def draw_line(self):
        """The next clicks, or a drag, on the image draw the line."""
        self._begun, self._image = [], self._tab.imagename
        self._mouse = self._pressed = self._held = self._dragged = None
        self._tab.canvas.setFocus()
        self._tab.canvas.setCursor(Qt.CrossCursor)
        self._tab.show_status_message(HINT)
        self.refresh()

    def give_up(self):
        """No line is being drawn any more; the one there was stays."""
        if self.drawing:
            self._begun = self._mouse = self._pressed = None
            self.update()
            self.ended.emit()

    def _add(self, point):
        """``point`` is the next of the line, unless it is where the last is."""
        if not self._begun or self._apart(self._begun[-1], point) > 2:
            self._begun.append(point)

    def _end(self):
        """The line is what was clicked, if that is one."""
        if len(self._begun) < 2:
            return
        points, self._begun = self._begun, None
        self._mouse = self._pressed = None
        self._take(points)
        self.ended.emit()

    def _take(self, points):
        """The pane has another line from now on; the one before can be had back."""
        tab, before = self._tab, self._tab.distance_line
        tab.remember_change("Line", before)
        tab.distance_line = DistanceLine(points, before.width if before is not None else 1)
        self.update()
        tab.content_changed.emit()

    def _apart(self, one, other):
        """How far two points of the image are from one another on screen."""
        one, other = self.to_widget([one, other])
        return math.hypot(one.x() - other.x(), one.y() - other.y())

    # ------------------------------------------------------------ the mouse
    def eventFilter(self, watched, event):
        super().eventFilter(watched, event)
        if self.isHidden() or self._tab._nav_axes() is None:
            return False
        kind = event.type()
        if kind == QEvent.MouseMove:
            return self._move(watched, event)
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick):
            if event.button() != Qt.LeftButton:
                return False
            takes = {QEvent.MouseButtonPress: self._press, QEvent.MouseButtonRelease: self._release}
            return takes.get(kind, self._double_click)(event)
        if kind == QEvent.KeyPress and (self.drawing or self._held is not None):
            return self._key(event)
        if kind == QEvent.Leave and self._on_line:
            self._point_at(None)
        return False

    def _press(self, event):
        inside = self.axes_rect().contains(QPointF(event.pos()))
        if self.drawing:
            if inside:
                self._pressed = event.pos()
                self._add(self._next_point(event))
                self.update()
            return inside
        self._held = self._grab_at(event.pos()) if inside else None
        if self._held is None:
            return False
        self._dragged = self._points()
        return True

    def _release(self, event):
        if self.drawing:
            pressed, self._pressed = self._pressed, None
            if pressed is not None and self._is_drag(pressed, event.pos()):
                self._add(self._next_point(event))
                self._end()
            return True
        if self._held is None:
            return False
        points, self._held, self._dragged = self._dragged, None, None
        if points != self._points():
            self._take(points)
        self.update()
        return True

    def _double_click(self, event):
        if self.drawing:
            self._end()
            return True
        return self._press(event)

    def _is_drag(self, pressed, here):
        """Whether the line is drawn in one drag: its first point was
        ``pressed``, and the mouse is ``here`` with the button down."""
        return len(self._begun) == 1 and (here - pressed).manhattanLength() > DRAG_PX

    def _next_point(self, event):
        """Where the mouse is on the image; with Shift in one of the even
        directions from the point before."""
        point = self._on_image(event.pos())
        if self._begun and event.modifiers() & Qt.ShiftModifier:
            point = snapped_end(*self._begun[-1], *point)
        return point

    def _move(self, canvas, event):
        """The mouse moves: the pane reads what is under it all the same."""
        if self.drawing:
            canvas.mouseMoveEvent(event)
            inside = self.axes_rect().contains(QPointF(event.pos()))
            self._mouse = self._next_point(event) if inside else None
            if inside:
                canvas.setCursor(Qt.CrossCursor)
            self.update()
            return True
        if self._held is not None:
            canvas.mouseMoveEvent(event)
            self._drag(self._on_image(event.pos()))
            canvas.setCursor(Qt.SizeAllCursor)
            return True
        grab = None if event.buttons() else self._grab_at(event.pos())
        if grab is None:
            if self._on_line:
                self._point_at(None)
            return False
        canvas.mouseMoveEvent(event)
        canvas.setCursor(Qt.SizeAllCursor)
        self._point_at(self._part_at(event.pos()))
        return True

    def _drag(self, point):
        """The point the mouse has, or all of the line, goes to ``point``."""
        points = self._tab.distance_line.points
        if isinstance(self._held, int):
            self._dragged = (*points[: self._held], point, *points[self._held + 1 :])
        else:
            dx, dy = point[0] - self._held[0], point[1] - self._held[1]
            self._dragged = tuple((x + dx, y + dy) for x, y in points)
        self.update()

    def _key(self, event):
        key = event.key()
        if key == Qt.Key_Escape:
            if self.drawing:
                self.give_up()
                self._tab.show_status_message("No line drawn")
            self._held = self._dragged = None
        elif self.drawing and key in (Qt.Key_Return, Qt.Key_Enter):
            self._end()
        elif self.drawing and key in (Qt.Key_Backspace, Qt.Key_Delete):
            del self._begun[-1:]
        else:
            return False
        self.update()
        return True

    def _grab_at(self, place):
        """What of the line the mouse would take ``place``: see ``_held``."""
        if not self._points():
            return None
        place = QPointF(place)
        near = [
            (math.hypot(point.x() - place.x(), point.y() - place.y()), number)
            for number, point in enumerate(self.to_widget(self._points()))
        ]
        if min(near)[0] <= GRAB_PX + 2:
            return min(near)[1]
        return self._on_image(place) if self._nearest(place)[0] <= GRAB_PX - 1 else None

    def _nearest(self, place):
        """(how far from the line ``place`` is on screen, what part of the way
        along the line the nearest of its points is)."""
        points = np.array([(p.x(), p.y()) for p in self.to_widget(self._points())])
        steps = np.diff(points, axis=0)
        lengths = np.hypot(*steps.T)
        here = np.array([place.x(), place.y()]) - points[:-1]
        with np.errstate(invalid="ignore", divide="ignore"):
            along = np.clip(np.nan_to_num((here * steps).sum(axis=1) / lengths**2), 0, 1)
        off = np.hypot(*(here - along[:, np.newaxis] * steps).T)
        at = int(off.argmin())
        return float(off[at]), float((lengths[:at].sum() + along[at] * lengths[at]) / (lengths.sum() or 1))

    def _part_at(self, place):
        return self._nearest(QPointF(place))[1]

    def _point_at(self, part):
        self._on_line = part is not None
        self.pointed.emit(part)

    # ------------------------------------------------------------ the look
    def paintEvent(self, _event):
        tab = self._tab
        if tab._nav_axes() is None:
            return
        points = self._begun + ([self._mouse] if self._mouse else []) if self.drawing else self._points()
        painter, clip = QPainter(self), self.axes_rect()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setClipRect(clip)
        line, shadow = (QColor(colour) for colour in contrast_colors(tab))
        if points:
            self._paint_line(painter, points, line, shadow)
        if self.drawing:
            self._paint_hint(painter, clip)
        painter.end()

    def _paint_line(self, painter, points, line, shadow):
        places = self.to_widget(points)
        path = QPainterPath()
        path.addPolygon(QPolygonF(places))
        width = self._tab.distance_line.width if self._tab.distance_line is not None and not self.drawing else 1
        across = width * self._apart((0.0, 0.0), (1.0, 0.0))
        if width > 1 and across > 3:
            stroker = QPainterPathStroker()
            stroker.setWidth(across)
            stroker.setCapStyle(Qt.FlatCap)
            stroker.setJoinStyle(Qt.MiterJoin)
            band = QColor(line)
            band.setAlphaF(0.16)
            painter.fillPath(stroker.createStroke(path).simplified(), band)
        shadow.setAlphaF(0.6)
        painter.strokePath(path, QPen(shadow, 3.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.strokePath(path, QPen(line, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setPen(QPen(shadow, 1.2))
        painter.setBrush(line)
        for place in places:
            painter.drawEllipse(place, HANDLE, HANDLE)
        if len(places) > 1:
            # Where the map begins
            x, y = _beside(places)
            self._write(painter, "0", x - painter.fontMetrics().horizontalAdvance("0") / 2, y, line, shadow)
        if self.dot is not None and not self.drawing:
            whole = Line([(place.x(), place.y()) for place in places])
            at = QPointF(*(float(np.interp(self.dot * whole.along[-1], whole.along, axis)) for axis in (whole.x, whole.y)))
            painter.setPen(QPen(QColor("white"), 1.6))
            painter.setBrush(QColor(theme_manager.palette["highlight"]))
            painter.drawEllipse(at, DOT, DOT)

    def _paint_hint(self, painter, clip):
        """What the mouse and the keys do, at the top of the image."""
        metrics, palette = painter.fontMetrics(), theme_manager.palette
        parts = HINT.split(" · ")
        lines = [HINT] if metrics.horizontalAdvance(HINT) + 4 * SPACE_S < clip.width() else [" · ".join(parts[:2]), " · ".join(parts[2:])]
        width = min(max(map(metrics.horizontalAdvance, lines)) + 2 * SPACE_S, clip.width() - 2 * SPACE_S)
        box = QRectF(0, clip.top() + SPACE_S, width, metrics.height() * len(lines) + SPACE_S)
        box.moveLeft(clip.center().x() - width / 2)
        painter.setPen(QPen(QColor(palette["border_light"]), 1))
        painter.setBrush(QColor(palette["surface_elevated"]))
        painter.drawRoundedRect(box, RADIUS, RADIUS)
        painter.setPen(QColor(palette["text"]))
        painter.drawText(box, Qt.AlignCenter, "\n".join(lines))

    def draw_in(self, drawing, ax):
        line = drawing.distance_line
        if line is None or not self.is_figure(drawing):
            return
        colour, shadow = contrast_colors(drawing)
        xs, ys = zip(*line.points)
        ax.plot(
            xs, ys, "-", color=colour, linewidth=1.5, marker="o", markersize=4, path_effects=halo(shadow, 1.5), zorder=11,
            scalex=False, scaley=False,
        )
        dx, dy = _away(np.array(line.points[:2]))
        ax.annotate(
            "0", line.points[0], (8 * dx, 8 * dy), textcoords="offset points", ha="center", va="center", color=colour,
            path_effects=halo(shadow, 0), zorder=11, annotation_clip=True,
        )


def _away(points):
    """The direction from the first of two points away from the second."""
    way = points[0] - points[1]
    return way / (np.hypot(*way) or 1.0)


def _beside(places):
    """Where the letter at the line's start goes, on screen: its middle and
    its foot."""
    dx, dy = _away(np.array([(place.x(), place.y()) for place in places[:2]]))
    return places[0].x() + 13 * dx, places[0].y() + 13 * dy + 4
