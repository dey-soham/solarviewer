"""
The UTC day the solar activity window is about: which part of it is on screen,
the cursor, and the time column every time-aligned view shares.
"""

import math
from datetime import datetime, time, timedelta

from PyQt5.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import QApplication, QToolTip, QWidget

from ..ui.styles import FONT_CAPTION, RADIUS_S, SPACE_L, SPACE_S, SPACE_XS, text_font, theme_manager, themed
from .day_events import clock, flare_size


class DayAxis(QObject):
    """The day on screen. Hours are floats from 00:00 UTC of ``day``, 0 to 24."""

    window_changed = pyqtSignal()
    cursor_changed = pyqtSignal()
    cursor_set = pyqtSignal()  # someone chose where it goes, even where it is
    chosen_changed = pyqtSignal()
    column_changed = pyqtSignal()
    MIN_SPAN = 0.5
    LAST_MINUTE = 1439 / 60  # the cursor stays in the day: 24:00 is the next one's

    def __init__(self, parent=None):
        super().__init__(parent)
        self.day, self.cursor = None, None  # date; hours or None
        self.chosen = None  # from when to when the event was that is chosen, in hours
        self.start, self.end = 0.0, 24.0  # the part of the day shown
        self._left, self._right = 0, 1  # the time column, in window coordinates

    def set_day(self, day):
        """Keeps window and cursor: stepping days compares the same clock time."""
        self.day = day
        self.window_changed.emit()
        self.cursor_changed.emit()

    def set_window(self, start, end):
        start, end = min(start, end), max(start, end)
        if end - start < self.MIN_SPAN:
            middle = (start + end) / 2
            start, end = middle - self.MIN_SPAN / 2, middle + self.MIN_SPAN / 2
        if start < 0.0:
            start, end = 0.0, end - start
        if end > 24.0:
            start, end = start - (end - 24.0), 24.0
        start, end = max(start, 0.0), min(end, 24.0)
        if (start, end) != (self.start, self.end):
            self.start, self.end = start, end
            self.window_changed.emit()

    def whole_day(self):
        self.set_window(0.0, 24.0)

    def set_cursor(self, hours, by_reader=True):
        """``None`` clears it. Outside a zoom it brings the zoom along, as
        nothing would show where it is. Not ``by_reader``: it goes with
        something else, such as the open image."""
        if by_reader:
            self.cursor_set.emit()
        if hours is not None:
            hours = max(0.0, min(self.LAST_MINUTE, float(hours)))
            self._reveal(hours)
        if hours != self.cursor:
            self.cursor = hours
            self.cursor_changed.emit()

    def set_chosen(self, times):
        """The event from ``times[0]`` to ``times[1]`` (hours) is the one that is
        chosen, ``None``: none is. Every view marks its time, and a zoom goes
        there; the cursor stays."""
        if times != self.chosen:
            self.chosen = times
            if times is not None:
                self._reveal(times[0])
            self.chosen_changed.emit()

    def _reveal(self, hours):
        """A step past the edge pans by the step, a jump centres on ``hours``."""
        span = self.end - self.start
        shift = hours - self.end if hours > self.end else hours - self.start if hours < self.start else 0
        if abs(shift) > span / 2:
            shift = hours - (self.start + self.end) / 2
        if shift:
            self.set_window(self.start + shift, self.end + shift)

    def arrow_key(self, event):
        """Left or Right: the cursor a minute along. False for any other key."""
        if event.modifiers() != Qt.NoModifier or event.key() not in (Qt.Key_Left, Qt.Key_Right):
            return False
        step = -1 if event.key() == Qt.Key_Left else 1
        here = self.cursor if self.cursor is not None else (self.start + self.end) / 2
        # From the minute on show, to a whole one, as the tables give them
        self.set_cursor((round(here * 60) + step) / 60)
        return True

    def set_column(self, left, right):
        """Called by ``DayBand`` only: the band owns the time column."""
        if (left, right) != (self._left, self._right) and right > left:
            self._left, self._right = left, right
            self.column_changed.emit()

    def x_of(self, hours, widget):
        """Where ``hours`` falls, in ``widget``'s own x."""
        offset = widget.mapTo(widget.window(), QPoint(0, 0)).x()
        span = (self._right - self._left) / (self.end - self.start)
        return self._left - offset + (hours - self.start) * span

    def hours_at(self, x, widget):
        """The inverse of ``x_of``."""
        offset = widget.mapTo(widget.window(), QPoint(0, 0)).x()
        span = (self._right - self._left) / (self.end - self.start)
        return self.start + (x + offset - self._left) / span

    def cursor_text(self):
        """``13:16``, or "" with no cursor."""
        if self.cursor is None:
            return ""
        return clock(self.cursor)

    def cursor_datetime(self):
        """The cursor as a naive UTC datetime, or ``None``."""
        if self.cursor is None or self.day is None:
            return None
        return datetime.combine(self.day, time()) + timedelta(hours=self.cursor)


GUTTER = 132  # the labels' column, right of the window's margin
SCALE_INSET = 3  # between the numbers of a scale and the column they are for
TICK_ROOM = 44  # no tick label nearer than this to the cursor's own
EDGE_TIP = "The time marked is outside this zoom. Click to bring it into view"
GOES_COLOUR = "#d62728"  # the plot's colour for 1–8 Å: data, not chrome
LANES = ("X-ray", "H-alpha", "Radio", "CME")
LANE_NAMES = {
    "X-ray": "Flares in X-rays",
    "H-alpha": "Flares in H-alpha",
    "Radio": "Radio bursts",
    "CME": "CMEs, km/s",  # (the unit of its labels, once for them all)
}
HINT = "Click to mark a time. Drag to zoom, double-click for the whole day."
EVENT_HINT = "Click for more of it. Right-click for what there is to do with it."
IMAGE_TIP = "Your image, {}. Click to go to its time"
MARK = 4  # half the width of the open image's mark on the ruler
LINK_INSET = 5  # a link's text sits this far in from the button's edge
EDGE_ARROW = 6  # the width of the arrow on the edge marker
EDGE_INSET = 14  # how far it reaches past the column, short of the day map
PROTON_LOW, PROTON_HIGH = -1, 5  # log10 pfu of the lane: fixed, so that days compare
S1_PFU = 10.0
PROTONS_NAME = "Protons ≥10 MeV"


def paint_tag(painter, palette, box):
    """The ground of the time that the cursor has in the ruler."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(palette["accent_soft"]))
    painter.drawRoundedRect(box, RADIUS_S, RADIUS_S)
    painter.restore()


def _tick_step(hours, width):
    for step in (1 / 6, 0.25, 0.5, 1, 2, 3, 4, 6):
        if step / hours * width >= 56:
            return step
    return 6


def _has_flux(value):
    """Whether a minute of GOES's curve can go on its log axis: a file can
    hold anything, and a value of nothing or less cannot."""
    return value is not None and value > 0


def goes_reach(flux):
    """``Curve 16:24–24:00`` of a day's flux missing half an hour or more at an
    end, "" otherwise: an eclipse's hole in the middle explains itself."""
    known = [minute for minute, value in enumerate(flux) if _has_flux(value)]
    if not known or len(flux) != 24 * 60:
        return ""
    first, last = known[0], known[-1] + 1
    return "" if first < 30 and last > 1410 else f"Curve {clock(first / 60)}–{clock(last / 60)}"


class KeptPicture:
    """A curve through every minute costs more to draw than the rest of its
    widget together, and the line of the time marked goes over it at every
    step: it is drawn once, for as long as nothing about it changes."""

    def __init__(self):
        self._of = self._picture = None

    def paint(self, painter, widget, of, draw):
        """What ``draw(painter)`` draws, over the whole of ``widget``. ``of`` is
        all that it goes by, but for the theme and the size of ``widget``."""
        ratio = widget.devicePixelRatioF()
        of = [*of, widget.size(), ratio, theme_manager.current_theme]
        if of != self._of:
            self._picture = QPixmap(math.ceil(widget.width() * ratio), math.ceil(widget.height() * ratio))
            self._picture.setDevicePixelRatio(ratio)
            self._picture.fill(Qt.transparent)
            on_it = QPainter(self._picture)
            on_it.setRenderHint(QPainter.Antialiasing)
            draw(on_it)
            on_it.end()
            self._of = of
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform, False)  # (a pixel of it is one of the screen)
        painter.drawPixmap(0, 0, self._picture)
        painter.restore()


class DayBand(QWidget):
    """The day at a glance, the same on every tab: ruler, GOES 1–8 Å and one
    lane per kind of event. It owns the time column; everything aligned to
    the day reads it through ``DayAxis``."""

    event_pressed = pyqtSignal(object)  # the row of an event that was clicked
    image_pressed = pyqtSignal()  # the mark of the open image was
    menu_asked = pyqtSignal(object, QPoint)  # and one that was right-clicked, with the place on the screen

    marks_focus = True  # (ui.focus_ring lays no ring round it)
    RULER, GOES, GOES_SMALL, LANE, PROTONS = 20, 52, 28, 16, 16

    def __init__(self, axis, plot_button, whole_day_button, parent=None):
        super().__init__(parent)
        self.axis = axis
        self.lanes = {}  # lane -> [(begin, end, peak or None, label, tooltip, its row)]
        self.unknown = ()  # the lanes whose lists are not here
        self.chosen = ()  # the rows of the event that is chosen
        self._image = None  # when the open image was taken, in hours
        self._images = None  # and the first and the last of its folder
        self.flux = None  # one value per minute, None in a gap
        self.goes_text = ""  # what the GOES lane says while it has no curve
        self.protons = None  # the day's proton record, see day_records.fetch_protons
        self.protons_text = ""  # what the proton lane says while it has no curve
        self._goes_height = self.GOES
        self._goes_curve, self._proton_curve = KeptPicture(), KeptPicture()
        self._press = None  # the x a drag started from
        self._drag = None
        self._before_click = None  # (the cursor the click before just replaced,)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("Day band")
        self._set_height()

        self.plot_button = plot_button
        plot_button.setParent(self)
        self.whole_day_button = whole_day_button
        whole_day_button.setParent(self)
        for button in (plot_button, whole_day_button):  # the height of a link would lay one over the other
            button.setProperty("inline", "true")
        whole_day_button.hide()
        axis.window_changed.connect(self._place_button)
        for signal in (axis.window_changed, axis.cursor_changed, axis.chosen_changed):
            signal.connect(self.update)
        themed(self, lambda palette: self.update())

    def _set_height(self):
        self.setFixedHeight(
            self.RULER + self._goes_height + SPACE_XS + len(LANES) * (self.LANE + 2) + self.PROTONS + 2
        )

    def set_compact(self, compact):
        """A small window keeps its height for the tabs."""
        height = self.GOES_SMALL if compact else self.GOES
        if height != self._goes_height:
            self._goes_height = height
            self._set_height()
            self._place_button()

    def set_events(self, lanes):
        self.lanes, self.unknown = lanes, ()
        self.update()

    def set_unknown(self, lanes):
        """The names of the ``lanes`` that are empty because their lists are not
        here, which is not a quiet Sun."""
        self.unknown = lanes
        self.update()

    def set_chosen(self, rows):
        """The ``rows`` that are of what is chosen: the event's own, or those of
        an active region."""
        self.chosen = tuple(rows)
        self.update()

    def set_images(self, image, images):
        """The open image was taken at ``image``, those of its folder from
        ``images[0]`` to ``images[1]`` (hours); None: not on this day."""
        if (image, images) != (self._image, self._images):
            self._image, self._images = image, images
            self.update()

    def set_flux(self, flux):
        self.flux, self.goes_text = flux, ""
        self.update()

    def set_goes_text(self, text):
        self.flux, self.goes_text = None, text
        self.update()

    def set_protons(self, record):
        self.protons, self.protons_text = record, ""
        self.update()

    def set_protons_text(self, text):
        self.protons, self.protons_text = None, text
        self.update()

    def proton_flux(self, hours):
        """The flux in pfu at ``hours``, ``None`` where there is none."""
        if self.protons is None or not 0 <= hours < 24:
            return None
        return self.protons["values"][int(hours * 60 // self.protons["step"])]

    def event_hours(self):
        return sorted({item[0] for items in self.lanes.values() for item in items})

    def step_event(self, direction):
        """The cursor to the event before (-1) or after (1) it."""
        here = self.axis.cursor if self.axis.cursor is not None else (-1.0 if direction > 0 else 25.0)
        times = [t for t in self.event_hours() if (t - here) * direction > 1e-6]
        if times:
            self.axis.set_cursor(times[0] if direction > 0 else times[-1])

    # The column

    def _publish_column(self):
        offset = self.mapTo(self.window(), QPoint(0, 0)).x()
        self.axis.set_column(offset + SPACE_L + GUTTER, offset + self.width() - SPACE_L)
        self.update()

    def _place_button(self):
        hint = self.plot_button.sizeHint()
        fits_below = self._goes_height >= hint.height() + self.LANE
        x = SPACE_L - LINK_INSET if fits_below else SPACE_L + SPACE_L + SPACE_L + LINK_INSET
        # Under the lane's name, or on its line
        height = hint.height() if fits_below else self.LANE + 2
        y = self.RULER + self.LANE - 2 if fits_below else self.RULER - 1
        self.plot_button.setGeometry(x, y, hint.width(), height)

        zoomed = self.axis.end - self.axis.start < 24.0
        self.whole_day_button.setVisible(zoomed)
        # Under the other, or in a small window over the day map, which it replaces
        y = self.plot_button.geometry().bottom() + 1 if fits_below else 0
        x = SPACE_L - LINK_INSET if fits_below else SPACE_L + 36 - LINK_INSET
        self.whole_day_button.setGeometry(x, y, self.whole_day_button.sizeHint().width(), self.RULER - 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._publish_column()
        self._place_button()

    def showEvent(self, event):
        super().showEvent(event)
        self._publish_column()

    def _in_column(self, x):
        return self.axis.x_of(self.axis.start, self) - 1 <= x <= self.axis.x_of(self.axis.end, self) + 1

    # Painting

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        palette = theme_manager.palette
        left, right = self.axis.x_of(self.axis.start, self), self.axis.x_of(self.axis.end, self)
        bottom = self.height() - 2
        self._paint_chosen(painter, palette, left, right, bottom)
        self._paint_ruler(painter, palette, left, right, bottom)
        self._paint_images(painter, palette, left, right)
        goes_top = self.RULER
        self._paint_goes(painter, palette, left, right, goes_top, self._goes_height)
        y = goes_top + self._goes_height + SPACE_XS
        for name in LANES:
            self._paint_lane(painter, palette, name, y, left, right)
            y += self.LANE + 2
        self._paint_protons(painter, palette, y, left, right)
        self._paint_cursor(painter, palette, left, right, bottom)
        self._paint_drag(painter, palette, left, right, bottom)
        painter.end()

    def _paint_ruler(self, painter, palette, left, right, bottom):
        span = self.axis.end - self.axis.start
        painter.setFont(text_font(FONT_CAPTION))
        step = _tick_step(span, right - left)
        cursor = self.axis.cursor
        cursor_x = self.axis.x_of(cursor, self) if cursor is not None and self.axis.start <= cursor <= self.axis.end else None
        edge = self._edge_marker()
        if edge is not None:
            cursor_x = edge.center().x()
        hour = math.ceil(self.axis.start / step - 1e-9) * step
        while hour <= self.axis.end + 1e-6:
            x = self.axis.x_of(hour, self)
            painter.setPen(QColor(palette["line"]))
            painter.drawLine(QPointF(x, self.RULER - 2), QPointF(x, bottom))
            if cursor_x is None or abs(x - cursor_x) > TICK_ROOM:  # its own label goes there
                painter.setPen(QColor(palette["text_2"]))
                # (24:00, at the end of the lanes, would touch the window's edge)
                middle = min(x, self.width() - SPACE_S - painter.fontMetrics().horizontalAdvance("24:00") / 2)
                painter.drawText(QRectF(middle - 28, 2, 56, 15), Qt.AlignCenter, clock(hour))
            hour += step
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_3"]))
        painter.drawText(QRectF(SPACE_L, 2, 32, 15), Qt.AlignVCenter, "UTC")
        if span < 24.0 and self._goes_height == self.GOES:  # where in the day the window is
            track = QRectF(SPACE_L + 36, 8, GUTTER - 52, 3)
            painter.fillRect(track, QColor(palette["line"]))
            painter.fillRect(
                QRectF(
                    track.left() + track.width() * self.axis.start / 24, track.top() - 1,
                    max(2.0, track.width() * span / 24), track.height() + 2,
                ),
                QColor(palette["edge"]),
            )
        if self.hasFocus():
            painter.setPen(QColor(palette["accent_text"]))
            painter.drawLine(QPointF(left, self.RULER - 2), QPointF(right, self.RULER - 2))

    def _paint_chosen(self, painter, palette, left, right, bottom):
        """A ground under the time of the event that is chosen."""
        if self.axis.chosen is None:
            return
        x0, x1 = (min(max(self.axis.x_of(hours, self), left), right) for hours in self.axis.chosen)
        if self.axis.chosen[1] >= self.axis.start and self.axis.chosen[0] <= self.axis.end:
            painter.fillRect(QRectF(x0, self.RULER - 2, max(x1 - x0, 3), bottom - self.RULER + 2), QColor(palette["accent_soft"]))

    def _image_mark(self):
        """Where the ruler has the open image, None if that is not in view."""
        if self._image is None or not self.axis.start <= self._image <= self.axis.end:
            return None
        return self.axis.x_of(self._image, self)

    def _paint_images(self, painter, palette, left, right):
        """The time of the open image, and the reach of its folder, on the
        ruler's line."""
        painter.setPen(Qt.NoPen)
        if self._images is not None:
            x0, x1 = (min(max(self.axis.x_of(hours, self), left), right) for hours in self._images)
            if self._images[1] >= self.axis.start and self._images[0] <= self.axis.end:
                painter.fillRect(QRectF(x0, self.RULER - 3, max(x1 - x0, 2), 3), QColor(palette["accent"]))
        x = self._image_mark()
        if x is not None:
            y = self.RULER - 1
            painter.setBrush(QColor(palette["accent_text"]))
            painter.drawPolygon(QPolygonF([QPointF(x - MARK, y - MARK - 1), QPointF(x + MARK, y - MARK - 1), QPointF(x, y + 1)]))

    def _say_goes_reach(self, painter, area):
        """A curve that stops short of the day's ends says so: an empty stretch
        beside it looks like a quiet Sun."""
        reach = goes_reach(self.flux)
        if reach:
            painter.setFont(text_font(FONT_CAPTION))
            painter.drawText(area.adjusted(SPACE_S, 0, -SPACE_S, 0), Qt.AlignTop | Qt.AlignRight, reach)

    @staticmethod
    def _paint_message(painter, palette, area, text):
        """What a lane says with no curve, on a ground of its own: the lines of
        the hours would run through the words."""
        if text:
            box = QRectF(painter.boundingRect(area, Qt.AlignCenter, text)).adjusted(-SPACE_S, 0, SPACE_S, 0)
            painter.fillRect(box, QColor(palette["window"]))
            painter.drawText(area, Qt.AlignCenter, text)

    def _paint_goes(self, painter, palette, left, right, top, height):
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_3"]))
        name = "GOES" if self._goes_height == self.GOES_SMALL else "GOES 1–8 Å"  # beside the button
        painter.drawText(QRectF(SPACE_L, top, GUTTER - SPACE_S, self.LANE), Qt.AlignVCenter, name)
        area = QRectF(left, top, right - left, height)
        if self.flux is None:
            self._paint_message(painter, palette, area, self.goes_text)
            return
        known = [v for v in self.flux if _has_flux(v)]
        if not known:
            self._paint_message(painter, palette, area, "No GOES data for this date")
            return
        self._say_goes_reach(painter, area)
        low = math.floor(math.log10(min(known)))
        high = max(math.ceil(math.log10(max(known))), low + 2)
        y_of = lambda value: top + height - 1 - (math.log10(value) - low) / (high - low) * (height - 2)

        painter.setFont(text_font(FONT_CAPTION))
        room = height / (high - low) >= 11
        for name, power in (("A", -8), ("B", -7), ("C", -6), ("M", -5), ("X", -4)):
            if low <= power <= high:
                y = y_of(10.0 ** power)
                painter.setPen(QPen(QColor(palette["line"]), 1, Qt.DotLine))
                painter.drawLine(QPointF(left, y), QPointF(right, y))
                if room:
                    painter.setPen(QColor(palette["text_3"]))
                    painter.drawText(QRectF(left - 14, y - 7, 14 - SCALE_INSET, 14), Qt.AlignRight | Qt.AlignVCenter, name)

        def curve(painter):
            painter.setClipRect(area)
            painter.setPen(QPen(QColor(GOES_COLOUR), 1.2))
            run = []
            for minute, value in enumerate(self.flux):
                if _has_flux(value):
                    run.append(QPointF(self.axis.x_of(minute / 60, self), y_of(value)))
                elif run:
                    painter.drawPolyline(QPolygonF(run))
                    run = []
            if run:
                painter.drawPolyline(QPolygonF(run))

        self._goes_curve.paint(painter, self, (area, self.axis.start, self.axis.end, self.flux), curve)

    def _paint_lane(self, painter, palette, name, y, left, right):
        height = self.LANE
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_3"]))
        painter.drawText(QRectF(SPACE_L, y, GUTTER - SPACE_S, height), Qt.AlignVCenter, LANE_NAMES.get(name, name))
        if name in self.unknown:
            self._paint_message(painter, palette, QRectF(left, y, right - left, height), "Not fetched")
        painter.setPen(QColor(palette["line"]))
        painter.drawLine(QPointF(left, y + height + 0.5), QPointF(right, y + height + 0.5))

        fill, tick = {
            "X-ray": ("warning_soft", "warning"),
            "H-alpha": ("fill_hover", "text_2"),
            "Radio": ("curve", None),
            "CME": ("text", None),
        }[name]
        painter.save()
        painter.setClipRect(QRectF(left, y, right - left, height + 1))
        spots = []  # (x0, x1, how far the bars reach, label)
        reached = left  # a short event can lie inside the one before it
        for begin, end, peak, label, _tip, row in self.lanes.get(name, ()):
            if end < self.axis.start or begin > self.axis.end:
                continue
            chosen = any(row is one for one in self.chosen)
            x0 = self.axis.x_of(begin, self)
            x1 = max(self.axis.x_of(end, self), x0 + 3)
            if name == "CME":
                size = height - 6
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(palette["accent_text" if chosen else fill]))
                painter.drawPolygon(
                    QPolygonF([QPointF(x0, y + 3), QPointF(x0 + size * 0.85, y + 3 + size / 2), QPointF(x0, y + 3 + size)])
                )
                x1 = x0 + size
            else:
                painter.fillRect(QRectF(x0, y + 2, x1 - x0, height - 4), QColor(palette[fill]))
                if chosen:
                    painter.setPen(QPen(QColor(palette["accent_text"]), 1))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawRect(QRectF(x0 - 0.5, y + 1.5, x1 - x0 + 1, height - 3))
                if tick and peak is not None:
                    x = self.axis.x_of(peak, self)
                    painter.setPen(QPen(QColor(palette[tick]), 1.5))
                    painter.drawLine(QPointF(x, y + 1), QPointF(x, y + height - 1))
            reached = max(reached, x1)
            spots.append((x0, x1, reached, label))
        self._paint_labels(painter, palette, spots, y, height, left, right)
        painter.restore()

    def _paint_labels(self, painter, palette, spots, y, height, left, right):
        """The largest flare is labelled first, and always; then the rest, in
        time order, where they leave each other and the bars room."""
        painter.setFont(text_font(FONT_CAPTION))
        metrics = painter.fontMetrics()
        first = max(spots, key=lambda spot: flare_size(spot[3]), default=None)
        order = sorted(spots, key=lambda spot: -flare_size(spot[3]))  # (stable: in time order)
        taken = []

        def free(a, b, others):
            return not any(start < b and end > a for start, end in others)

        for spot in order:
            x0, x1, reach, label = spot
            if not label:
                continue
            width = metrics.horizontalAdvance(label) + 2
            bars = [(s[0], s[1]) for s in spots if s is not spot]
            places = [(a, a + width) for a in (reach + 3, x0 - 3 - width) if a >= left and a + width <= right]
            place = next((p for p in places if free(*p, taken) and free(*p, bars)), None)
            forced = place is None and spot is first and flare_size(label) > 0
            if forced:
                place = next((p for p in places if free(*p, taken)), None)
            if place is None:
                continue
            taken.append(place)
            box = QRectF(place[0], y, width, height)
            if forced:  # over the bars beside it
                painter.fillRect(box.adjusted(0, 2, 0, -2), QColor(palette["window"]))
            painter.setPen(QColor(palette["text"]))
            painter.drawText(box, Qt.AlignVCenter, label)

    def _proton_label(self):
        """The lane's name, or with a cursor on the lane its reading."""
        flux = self.proton_flux(self.axis.cursor) if self.axis.cursor is not None else None
        if flux is None:
            return PROTONS_NAME
        return f"≥10 MeV {flux:.0f} pfu" if flux >= 100 else f"≥10 MeV {flux:.3g} pfu"

    def _paint_protons(self, painter, palette, y, left, right):
        """One thin curve on a fixed log scale, with S1 marked: flat and low
        on nearly every day, and filled over S1 on a day that matters."""
        height = self.PROTONS
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_3"]))
        painter.drawText(QRectF(SPACE_L, y, GUTTER - SPACE_S, height), Qt.AlignVCenter, self._proton_label())
        area = QRectF(left, y, right - left, height)
        if self.protons is None:
            self._paint_message(painter, palette, area, self.protons_text)
            return
        y_of = lambda flux: y + height - 1 - (height - 2) * (
            (max(math.log10(max(flux, 1e-3)), PROTON_LOW) - PROTON_LOW) / (PROTON_HIGH - PROTON_LOW)
        )
        s1 = y_of(S1_PFU)
        painter.setPen(QPen(QColor(palette["line"]), 1, Qt.DotLine))
        painter.drawLine(QPointF(left, s1), QPointF(right, s1))
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_3"]))
        painter.drawText(QRectF(left - 18, s1 - 7, 18 - SCALE_INSET, 14), Qt.AlignRight | Qt.AlignVCenter, "S1")

        step = self.protons["step"] / 60
        origin, per_hour = self.axis.x_of(0, self), (right - left) / (self.axis.end - self.axis.start)

        def curve(painter):
            painter.setClipRect(area)
            over = QPainterPath()  # (in one piece: a piece for each value shows as stripes)
            over.setFillRule(Qt.WindingFill)
            for index, flux in enumerate(self.protons["values"]):
                if flux is not None and flux >= S1_PFU:
                    x = origin + index * step * per_hour
                    over.addRect(QRectF(x, y_of(flux), max(step * per_hour, 1.0), y + height - 1 - y_of(flux)))
            shade = QColor(palette["warning"])
            shade.setAlpha(110)
            painter.fillPath(over, shade)
            painter.setPen(QPen(QColor(palette["text_3"]), 1))
            run = []
            for index, flux in enumerate(self.protons["values"]):
                if flux is not None:
                    run.append(QPointF(origin + index * step * per_hour, y_of(flux)))
                elif run:
                    painter.drawPolyline(QPolygonF(run))
                    run = []
            if run:
                painter.drawPolyline(QPolygonF(run))

        self._proton_curve.paint(painter, self, (area, self.axis.start, self.axis.end, self.protons), curve)
        known = [(index, flux) for index, flux in enumerate(self.protons["values"]) if flux is not None]
        peak = max(known, key=lambda one: one[1], default=None)
        if peak is not None and peak[1] >= S1_PFU:
            painter.save()
            painter.setClipRect(area)
            self._paint_proton_peak(painter, palette, peak, origin + peak[0] * step * per_hour, y, height, right)
            painter.restore()

    def _paint_proton_peak(self, painter, palette, peak, x, y, height, right):
        level = sum(peak[1] >= S1_PFU * 10 ** n for n in range(5))
        text = f"{peak[1]:.0f} pfu S{level}"
        painter.setFont(text_font(FONT_CAPTION))
        width = painter.fontMetrics().horizontalAdvance(text) + 4
        box = QRectF(x + SPACE_XS if x + SPACE_XS + width <= right else x - SPACE_XS - width, y, width, height)
        painter.fillRect(box.adjusted(0, 3, 0, -3), QColor(palette["window"]))
        painter.setPen(QColor(palette["warning"] if level < 3 else palette["error"]))
        painter.drawText(box, Qt.AlignCenter, text)

    def _proton_tip(self, x):
        record, hours = self.protons, self.axis.hours_at(x, self)
        if record is None:
            return self.protons_text
        flux = self.proton_flux(hours)
        reading = "No value" if flux is None else f"{flux:.3g} pfu"
        return (
            f"{clock(hours)} UTC: {reading} at ≥10 MeV. S1 is 10 pfu.\n"
            f"{record['satellite']}, {record['source']}."
            + (f"\n{record['note']}." if record.get("note") else "")
        )

    def _paint_cursor(self, painter, palette, left, right, bottom):
        hours = self.axis.cursor
        edge = self._edge_marker()
        if edge is not None:
            self._paint_edge_marker(painter, palette, edge)
        if hours is None or not self.axis.start <= hours <= self.axis.end:
            return
        x = self.axis.x_of(hours, self)
        painter.setPen(QPen(QColor(palette["text"]), 1))
        painter.drawLine(QPointF(x, self.RULER - 2), QPointF(x, self.height()))
        # Over the tick labels, on a ground of its own
        painter.setFont(text_font(FONT_CAPTION))
        text = self.axis.cursor_text()
        width = painter.fontMetrics().horizontalAdvance(text) + SPACE_S
        box = QRectF(min(max(x - width / 2, left - 20), right + 12 - width), 2, width, 15)
        paint_tag(painter, palette, box)
        painter.setPen(QColor(palette["text"]))
        painter.drawText(box, Qt.AlignCenter, text)

    def _edge_marker(self):
        """Where the ruler says the cursor is, if it is outside the zoom:
        at the edge it lies beyond, and ``None`` otherwise."""
        hours = self.axis.cursor
        if hours is None or self.axis.start <= hours <= self.axis.end:
            return None
        width = QFontMetricsF(text_font(FONT_CAPTION)).horizontalAdvance("00:00") + 2 * SPACE_S + EDGE_ARROW
        if hours < self.axis.start:
            return QRectF(self.axis.x_of(self.axis.start, self) - EDGE_INSET, 2, width, 15)
        return QRectF(self.axis.x_of(self.axis.end, self) + EDGE_INSET - width, 2, width, 15)

    def _paint_edge_marker(self, painter, palette, box):
        before = self.axis.cursor < self.axis.start
        paint_tag(painter, palette, box)
        tip = box.left() + SPACE_XS if before else box.right() - SPACE_XS
        back = tip + EDGE_ARROW if before else tip - EDGE_ARROW
        middle = box.center().y()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette["text"]))
        painter.drawPolygon(
            QPolygonF([QPointF(tip, middle), QPointF(back, middle - 4), QPointF(back, middle + 4)])
        )
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text"]))
        text = box.adjusted(EDGE_ARROW, 0, 0, 0) if before else box.adjusted(0, 0, -EDGE_ARROW, 0)
        painter.drawText(text, Qt.AlignCenter, self.axis.cursor_text())

    def _paint_drag(self, painter, palette, left, right, bottom):
        if self._drag is None:
            return
        x0, x1 = sorted((max(left, min(right, self._press)), max(left, min(right, self._drag))))
        colour = QColor(palette["accent_text"])
        colour.setAlpha(60)
        painter.fillRect(QRectF(x0, self.RULER - 2, x1 - x0, bottom - self.RULER + 2), colour)

    # Pointer and keys

    def mousePressEvent(self, event):
        self._before_click = None  # a press starts a click of its own
        edge = self._edge_marker()
        if event.button() == Qt.LeftButton and edge is not None and edge.contains(QPointF(event.pos())):
            self.axis.set_cursor(self.axis.cursor)
        elif event.button() == Qt.LeftButton and self._in_column(event.x()):
            self._press = event.x()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        edge = self._edge_marker()
        if edge is not None and edge.contains(QPointF(event.pos())):
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.unsetCursor()
        if self._press is not None and abs(event.x() - self._press) >= QApplication.startDragDistance():
            self._drag = event.x()
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        press, drag = self._press, self._drag
        self._press = self._drag = None
        if press is None:
            return
        event_there = self._event_at(event.pos()) if drag is None else None
        if event_there is not None:
            self.event_pressed.emit(event_there)
        elif drag is None and self._on_image_mark(event.pos()):
            self.image_pressed.emit()
        elif drag is None:
            self._before_click = (self.axis.cursor,)
            self.axis.set_cursor(self.axis.hours_at(press, self))
        else:
            self.axis.set_window(self.axis.hours_at(press, self), self.axis.hours_at(drag, self))
        self.update()

    def mouseDoubleClickEvent(self, event):
        self._press = self._drag = None
        self.axis.whole_day()
        before, self._before_click = self._before_click, None
        if before and event.button() == Qt.LeftButton and self._in_column(event.x()):
            self.axis.set_cursor(before[0])  # the pair's first click was not meant as one

    def cancel_drag(self):
        """Forget a drag under way; True if there was one."""
        dragging = self._drag is not None
        self._press = self._drag = None
        self.update()
        return dragging

    def keyPressEvent(self, event):
        if not self.axis.arrow_key(event):
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def contextMenuEvent(self, event):
        row = self._event_at(event.pos())
        if row is not None:
            self.menu_asked.emit(row, event.globalPos())

    def _item_at(self, pos):
        """The item of a lane at ``pos``: of several there the shortest, which
        lies in the others."""
        y = self.RULER + self._goes_height + SPACE_XS
        for name in LANES:
            if y <= pos.y() < y + self.LANE + 2 and self._in_column(pos.x()):
                there = []
                for item in self.lanes.get(name, ()):
                    x0, x1 = self.axis.x_of(item[0], self), self.axis.x_of(item[1], self)
                    if x0 - 3 <= pos.x() <= max(x1, x0 + 6) + 3:
                        there.append((x1 - x0, abs(pos.x() - x0), item))
                return min(there, key=lambda one: one[:2])[2] if there else None
            y += self.LANE + 2
        return None

    def _on_image_mark(self, pos):
        x = self._image_mark()
        return x is not None and pos.y() < self.RULER and abs(x - pos.x()) <= 2 * MARK

    def _event_at(self, pos):
        item = self._item_at(pos)
        return None if item is None else item[5]

    def _tip_at(self, pos):
        edge = self._edge_marker()
        if edge is not None and edge.contains(QPointF(pos)):
            return EDGE_TIP
        item = self._item_at(pos)
        if item is not None:
            return f"{item[4]}\n{EVENT_HINT}"
        if self._on_image_mark(pos):
            return IMAGE_TIP.format(clock(self._image))
        protons = self.height() - 2 - self.PROTONS
        if protons <= pos.y() < protons + self.PROTONS and self._in_column(pos.x()):
            return self._proton_tip(pos.x())
        return HINT if self._in_column(pos.x()) else ""

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            QToolTip.showText(event.globalPos(), self._tip_at(event.pos()), self)
            return True
        return super().event(event)
