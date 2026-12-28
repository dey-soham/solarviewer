"""
What the Ruler and the Profile tools share: the line that two clicks or one drag
lay on the image, its ends, which can be dragged on, giving it up with Esc, and
what is painted of both lines over the picture.

A line is kept in pixels of the image: it goes with the sky under it as the
regions do (core/marks.py), and stays when the tool is put away.
"""

import logging
import math
from contextlib import suppress

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFontMetricsF, QKeySequence, QPainter, QPen

from ..shape_annotations import pixel_scales_deg, world_degrees
from ..ui.styles import FONT_BODY, FONT_CAPTION, RADIUS_S, text_font
from .geometry import segment_distance, snap_to_axis, snapped_end
from .preview import contrast_colors, halo
from .roi_stats import CASING, CHOSEN, CLICK_PX, GRAB_PX, HANDLE_GRAB_PX, CanvasOverlay, shift_held

logger = logging.getLogger(__name__)

RULER, PROFILE = "ruler", "profile"
ENDS = ("x1", "y1", "x2", "y2")
# What a change to a line is called in the history (AnnotationsMixin.remember_change)
KINDS = {RULER: "Ruler", PROFILE: "Profile"}
WHITE = QColor(255, 255, 255)
GROUND = QColor(0, 0, 0, 165)  # under the words at a line


def length_text(arcsec):
    """An angle as the Ruler writes it: 36.10″, or 52.83′ from a minute on."""
    return f"{arcsec / 60:.2f}′" if arcsec >= 60 else f"{arcsec:.2f}″"


def point_text(x, y):
    return f"{x:.1f}, {y:.1f}"


def ends_of(line):
    return tuple(line[key] for key in ENDS)


def take_off(marks):
    """The Matplotlib artists ``marks`` off their axes, and out of the list
    (those of a figure that was cleared are gone already)."""
    for mark in marks:
        with suppress(NotImplementedError, ValueError):
            mark.remove()
    marks.clear()


def visible_middle(begin, end, view):
    """The middle of what is to be seen of the line from ``begin`` to ``end`` in
    the rectangle ``view`` (all of one kind of pixels); None if nothing is."""
    low, high = 0.0, 1.0
    dx, dy = end.x() - begin.x(), end.y() - begin.y()
    for step, start, least, most in (
        (dx, begin.x(), view.left(), view.right()), (dy, begin.y(), view.top(), view.bottom()),
    ):
        if abs(step) < 1e-9:
            if not least <= start <= most:
                return None
            continue
        first, last = sorted(((least - start) / step, (most - start) / step))
        low, high = max(low, first), min(high, last)
    if low > high:
        return None
    part = (low + high) / 2
    return QPointF(begin.x() + part * dx, begin.y() + part * dy)


class MeasureLayer(CanvasOverlay):
    """The lines of the Ruler and the Profile on the picture, and the one that is
    being drawn."""

    def paintEvent(self, _event):
        pane = self._tab
        if pane._nav_axes() is None or pane.current_image_data is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setClipRect(self.axes_rect())
        tool, chosen = pane.tool_in_hand(), pane.line_in_hand()
        for name in (PROFILE, RULER):
            begun, line = pane.begun_line(name)
            if begun is not None and line is None:
                self.draw_handle(painter, *self.to_widget([begun]), CHOSEN, round_=True)
            elif line is not None:
                self._line(painter, name, line, CHOSEN if name in (tool, chosen) else WHITE, held=tool in (name, "move"))
        painter.end()

    def _line(self, painter, name, line, colour, held):
        pane = self._tab
        radial = name == PROFILE and pane.cut_is_radial()
        begin, end = self.to_widget([line[:2], line[2:]])
        legs = name == RULER and pane.shows_legs() and line[0] != line[2] and line[1] != line[3]
        if legs:
            self._legs(painter, line, colour)
        for pen, width in ((CASING, 4.0), (colour, 2.0)):
            painter.setPen(QPen(pen, width, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(begin, end)
        middle = QPointF((begin.x() + end.x()) / 2, (begin.y() + end.y()) / 2)
        if held:
            for at in (begin, end):
                self.draw_handle(painter, at, colour, round_=True)
            if radial:
                self.draw_handle(painter, middle, colour)
        else:
            painter.setPen(QPen(CASING, 1.0))
            painter.setBrush(colour)
            for at in (begin, end, *([middle] if radial else [])):
                painter.drawEllipse(at, 2.8, 2.8)
        if name == PROFILE:
            self._point_read(painter, begin, end)
        else:
            right, up = pane.side_for_words(*line)
            self._words_beside(painter, begin, end, pane.ruler_texts(line), QPointF(right, -up))

    def _legs(self, painter, line, colour):
        """How far the line goes along the rows and the columns."""
        x1, y1, x2, y2 = line
        begin, corner, end = self.to_widget([(x1, y1), (x2, y1), (x2, y2)])
        for pen in (QPen(CASING, 3.2, Qt.SolidLine, Qt.FlatCap), QPen(colour, 1.4, Qt.CustomDashLine, Qt.FlatCap)):
            if pen.style() == Qt.CustomDashLine:
                pen.setDashPattern([4, 3])
            painter.setPen(pen)
            painter.drawLine(begin, corner)
            painter.drawLine(corner, end)
        across, up = self._tab._leg_texts(*line)
        opposite = QPointF(corner.x() - (begin.x() + end.x()) / 2, corner.y() - (begin.y() + end.y()) / 2)
        self._words_beside(painter, begin, corner, [across], QPointF(0, opposite.y()))
        self._words_beside(painter, corner, end, [up], QPointF(opposite.x(), 0))

    def _point_read(self, painter, begin, end):
        """The point of a cut whose value is read off its plot."""
        part = self._tab.point_read
        if part is not None:
            self.draw_reading(
                painter, QPointF(begin.x() + part * (end.x() - begin.x()), begin.y() + part * (end.y() - begin.y()))
            )

    def _words_beside(self, painter, begin, end, texts, away):
        """``texts`` (lines, the first one the largest) beside the middle of what
        is to be seen of the line, on the side ``away`` points to, and on the
        other one where that has no room."""
        view = self.axes_rect().adjusted(4, 4, -4, -4)
        middle = visible_middle(begin, end, view)
        if middle is None:
            return
        fonts = [text_font(FONT_BODY, "medium"), *[text_font(FONT_CAPTION) for _ in texts[1:]]]
        metrics = [QFontMetricsF(font, self) for font in fonts]
        width = max(letters.horizontalAdvance(text) for letters, text in zip(metrics, texts)) + 12
        height = sum(letters.height() for letters in metrics) + 6
        dx, dy = end.x() - begin.x(), end.y() - begin.y()
        length = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / length, dx / length
        if nx * away.x() + ny * away.y() < 0:
            nx, ny = -nx, -ny
        far = abs(nx) * width / 2 + abs(ny) * height / 2 + 10
        boxes = [
            QRectF(middle.x() + side * nx * far - width / 2, middle.y() + side * ny * far - height / 2, width, height)
            for side in (1, -1)
        ]
        box = next((box for box in boxes if view.contains(box)), boxes[0])
        box.moveTo(
            max(view.left(), min(box.left(), view.right() - width)), max(view.top(), min(box.top(), view.bottom() - height))
        )
        painter.setPen(Qt.NoPen)
        painter.setBrush(GROUND)
        painter.drawRoundedRect(box, RADIUS_S, RADIUS_S)
        painter.setPen(WHITE)
        top = box.top() + 3
        for font, letters, text in zip(fonts, metrics, texts):
            painter.setFont(font)
            painter.drawText(QRectF(box.left(), top, width, letters.height()), Qt.AlignCenter, text)
            top += letters.height()


class MeasuringMixin:
    """The Ruler's and the Profile's lines: how they are drawn, dragged and kept.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``canvas``, ``card_can_come_back``, ``chosen_annotations``, ``content_changed``,
    ``copy_ruler``, ``current_image_data``, ``current_wcs``, ``cut_is_radial``, ``cut_through``,
    ``_data_in_axes``, ``_draw_profile_cut``, ``_draw_ruler``, ``end_tool``,
    ``imagename``, ``keep_card_clear``, ``_log_distance``, ``_nav_axes``, ``page``,
    ``_profile_cut``, ``_profile_method``, ``_profile_mode``, ``profile_panel``,
    ``_profile_start``, ``put_cut``, ``put_ruler``, ``refresh_profile``,
    ``_refresh_overlays``, ``refresh_tool_card``, ``_region_press_at``,
    ``remember_change``, ``_ruler_ends``, ``_ruler_mode``, ``_ruler_start``,
    ``say_undoable``, ``select_annotation``, ``selected_region``, ``select_region``,
    ``show_status_message``, ``tool_card_gives_way``, ``tool_in_hand``, ``window``

    ``_ruler_start`` and ``_profile_start`` are the first click of a line,
    ``{"x", "y"}``, until the second; ``_ruler_ends`` and ``_profile_cut`` the
    line there is, with ``x1``, ``y1`` (where it begins), ``x2`` and ``y2``.
    """

    distance_line = None  # that of a time-distance map (tools/distance_line.py)
    point_read = None  # how far along the cut the pointer is on its plot: 0 to 1
    _measure_layer = None
    _measure_press = None  # the mouse button is down on a line, or draws one
    _line_now = None  # the line from the first click to the mouse
    _line_chosen = None  # the line that was clicked with Move: RULER or PROFILE
    _scales = None  # the coordinates of an image, and the size of its pixels

    def init_measuring(self):
        """The ears of both tools on the mouse and the keys: their lines are
        dragged with Move, too."""
        self.canvas.mpl_connect("button_press_event", self._measure_pressed)
        self.canvas.mpl_connect("motion_notify_event", self._measure_moved)
        self.canvas.mpl_connect("button_release_event", self._measure_released)
        self.canvas.mpl_connect("key_press_event", self._on_measure_key)

    def _in_measurement_mode(self):
        """Whether the Ruler or the Profile is the tool in use."""
        return self._ruler_mode or self._profile_mode

    def _measuring_now(self):
        """Whether a ruler or profile line is being drawn: from its first
        click to its second it follows the mouse."""
        return self._ruler_start is not None or self._profile_start is not None

    def _measured_line(self, name):
        return self._ruler_ends if name == RULER else self._profile_cut

    def _start_of(self, name):
        return self._ruler_start if name == RULER else self._profile_start

    def line_in_hand(self):
        """The line that is chosen: that of the tool, or with Move the one that
        was clicked, unless a region is chosen; None without one."""
        tool = self.tool_in_hand()
        if tool == "move" and self.selected_region is None:
            tool = self._line_chosen
        return tool if tool in KINDS and self._measured_line(tool) is not None else None

    def _choose_line(self, name):
        """The line ``name`` was clicked with Move, or something else was (None)."""
        if name == self.line_in_hand():
            return
        self._line_chosen = name
        if name is not None:
            if self.selected_region is not None:
                self.select_region(None)
            if self.chosen_annotations:
                self.select_annotation(None)
        self._measure_layer.refresh()

    def begun_line(self, name):
        """What the picture shows of the tool ``name``: (where a line is begun,
        or None; its ends, or None)."""
        start = self._start_of(name)
        if start is not None:
            return (start["x"], start["y"]), self._line_now
        line = self._measured_line(name)
        return None, ends_of(line) if line is not None else None

    # ----------------------------------------------------------- the mouse
    def _measure_point(self, event):
        """Where on the image the mouse at ``event`` is, in pixels; None
        anywhere else (the colorbar is a plot too, of its own numbers)."""
        ax = self._nav_axes()
        if ax is None or event.inaxes is not ax:
            return None
        return float(event.xdata), float(event.ydata)

    def _line_to(self, start, point, event):
        """The line (x1, y1, x2, y2) from ``start`` to ``point``: along a
        row or a column of the image with Shift."""
        x1, y1 = start["x"], start["y"]
        if shift_held(event):
            point = snap_to_axis(x1, y1, *point)
        return x1, y1, *point

    def measure_grab(self, event):
        """What of the lines there are the mouse at ``event`` would take with
        this tool: (whose, 1 or 2 for an end, "all" for the line itself), or None."""
        tool, layer = self.tool_in_hand(), self._measure_layer
        if layer is None or event.x is None or self._measuring_now() or self._nav_axes() is None:
            return None
        mouse = layer.from_display(event.x, event.y)
        for name in (RULER, PROFILE):
            line = self._measured_line(name)
            if line is None or tool not in (name, "move"):
                continue
            begin, end = layer.to_widget([(line["x1"], line["y1"]), (line["x2"], line["y2"])])
            places = [(end, 2), (begin, 1)]
            if line.get("radial"):
                places.append((QPointF((begin.x() + end.x()) / 2, (begin.y() + end.y()) / 2), "all"))
            far, what = min(
                ((math.hypot(at.x() - mouse.x(), at.y() - mouse.y()), what) for at, what in places), key=lambda one: one[0]
            )
            if far <= HANDLE_GRAB_PX:
                return name, what
            if segment_distance((mouse.x(), mouse.y()), (begin.x(), begin.y()), (end.x(), end.y())) <= GRAB_PX:
                return name, "all"
        return None

    def line_at(self, event):
        """Whose line the mouse at ``event`` is on, of those that this tool can
        take: RULER or PROFILE, or None."""
        grab = self.measure_grab(event)
        return grab[0] if grab is not None else None

    def offer_line(self, menu, name):
        """What one does with the line ``name`` under the pointer, for the
        ``menu`` of a right click on it (core/canvas_menu.py)."""
        if self.tool_in_hand() == "move":
            self._choose_line(name)  # (then Delete is for it)
        menu.addSection(KINDS[name])
        menu.entry("Copy its numbers", self.copy_ruler if name == RULER else self.profile_panel.copy_numbers)
        menu.entry("Remove", lambda: self.remove_line(name), QKeySequence(Qt.Key_Delete).toString(QKeySequence.NativeText))
        menu.addSeparator()

    def measure_cursor(self, event):
        """The cursor for the mouse at ``event``: over a line that a press takes,
        or while it is dragged; else None (the tool's own)."""
        press = self._measure_press
        grab = press["grab"] if press is not None else self.measure_grab(event)
        if grab is None:
            return None
        return Qt.SizeAllCursor if grab[1] == "all" else Qt.CrossCursor

    def _measure_pressed(self, event):
        """A first click or a second one, or the begin of a drag."""
        point = self._measure_point(event) if event.button == 1 else None
        held = self._region_press_at
        if point is None or held is not None and held["grab"] is not None:
            return
        tool, line, drawn = self.tool_in_hand(), None, False
        start = self._start_of(tool) if tool in KINDS else None
        if start is not None:
            line = self._line_to(start, point, event)
            if line[:2] == line[2:]:
                return  # (a double click is one point)
            self._finish_line(tool, line)
            grab, drawn = (tool, 2), True  # (which goes on with the mouse while it is held)
        else:
            grab = self.measure_grab(event)
            if tool == "move" and self._measure_layer is not None:
                self._choose_line(grab[0] if grab is not None else None)
            if grab is None:
                if tool not in KINDS:
                    return
                grab = self._begin_line(tool, point)
                drawn = True
        line = self._measured_line(grab[0])
        self._measure_press = dict(
            x=event.x, y=event.y, data=point, grab=grab, before=dict(line) if line is not None else None,
            drawn=drawn, dragging=False,
        )

    def _begin_line(self, name, point):
        """The first click: a line begins there, or a cut goes through there.
        Returns what the mouse has in the hand with it."""
        self._measured_image = self.imagename
        if name == PROFILE and self._profile_method == "radial":
            self.cut_through(*point)
            return name, 2
        start = {"x": point[0], "y": point[1]}
        if name == RULER:
            self._ruler_start = start
        else:
            self._profile_start = start
        self._line_now = None
        self.show_status_message(f"From pixel {point_text(*point)}")
        self.refresh_measurements()
        return name, "draw"

    def _finish_line(self, name, line):
        """A line is drawn to its end: it takes the place of the one there was."""
        radial = name == PROFILE and self._profile_method == "radial"
        self.remember_change(KINDS[name], self._measured_line(name))
        self._ruler_start = self._profile_start = self._line_now = None
        self._measured_image = self.imagename
        if name == RULER:
            self.put_ruler(line)
        else:
            self.put_cut(line, radial)
        self._log_line(name)

    def nudge_line(self, name, dx, dy):
        """The arrow keys move the line ``name`` by so many pixels of the image."""
        x1, y1, x2, y2 = ends_of(self._measured_line(name))
        self.remember_change(KINDS[name], self._measured_line(name))
        self._put_line(name, (x1 + dx, y1 + dy, x2 + dx, y2 + dy), done=True)

    def _log_line(self, name):
        """What the line has measured, for Messages of SolarViewer."""
        if name == RULER:
            self._log_distance(*ends_of(self._ruler_ends))
        elif self.profile_panel is not None:
            self.profile_panel.log_full_width()

    def _put_line(self, name, line, done):
        """The line there is, ``name``, has the ends ``line`` now; ``done`` once
        the mouse has let go of it."""
        self._measured_image = self.imagename
        if name == RULER:
            self.put_ruler(line, done)
        else:
            self.put_cut(line, self.cut_is_radial(), done)

    def _measure_moved(self, event):
        """The line follows the mouse, from the first click to the second or
        while it is dragged."""
        press = self._measure_press
        if press is None:
            tool = self.tool_in_hand()
            start = self._start_of(tool) if tool in KINDS else None
            gui = event.guiEvent
            if start is None or gui is not None and gui.buttons() & (Qt.MiddleButton | Qt.RightButton):
                return
            point = self._measure_point(event)
            if point is not None:
                self._line_now = self._line_to(start, point, event)
                self._say_line(tool, self._line_now)
                self.keep_card_clear(event)
                self._measure_layer.refresh()
            return
        if event.x is None:
            return
        if not press["dragging"]:
            if max(abs(event.x - press["x"]), abs(event.y - press["y"])) <= CLICK_PX * self.canvas.device_pixel_ratio:
                return
            press["dragging"] = True
        self.keep_card_clear(event)
        name, what = press["grab"]
        point = tuple(float(value) for value in self._data_in_axes(event))
        if what == "draw":
            self._line_now = self._line_to(self._start_of(name), point, event)
            self._say_line(name, self._line_now)
            self._measure_layer.refresh()
        else:
            self._put_line(name, self._dragged(press, point, shift_held(event)), done=False)

    def _dragged(self, press, point, shift):
        """The line as it was at the ``press``, with what that took at ``point``."""
        x1, y1, x2, y2 = ends_of(press["before"])
        what, (x, y) = press["grab"][1], point
        if what == "all":
            dx, dy = x - press["data"][0], y - press["data"][1]
            return x1 + dx, y1 + dy, x2 + dx, y2 + dy
        if press["before"].get("radial"):  # (both ends go round the middle)
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            if shift:
                x, y = snapped_end(cx, cy, x, y)
            x1, y1, x2, y2 = 2 * cx - x, 2 * cy - y, x, y
            return (x1, y1, x2, y2) if what == 2 else (x2, y2, x1, y1)
        if what == 1:
            return (*(snap_to_axis(x2, y2, x, y) if shift else (x, y)), x2, y2)
        return (x1, y1, *(snap_to_axis(x1, y1, x, y) if shift else (x, y)))

    def _measure_released(self, event):
        if event.button != 1:
            return
        press, self._measure_press = self._measure_press, None
        if press is None:
            return
        self.card_can_come_back()
        name, what = press["grab"]
        if what == "draw":
            line = self._line_now
            if press["dragging"] and line is not None and line[:2] != line[2:]:
                self._finish_line(name, line)
        elif press["dragging"]:
            if not press["drawn"]:
                self.remember_change(KINDS[name], press["before"])
            self._put_line(name, ends_of(self._measured_line(name)), done=True)
            self._log_line(name)
        elif not press["drawn"] and self.tool_in_hand() == name:
            self._begin_line(name, press["data"])  # (a click on a line there is: another one begins there)

    def _say_line(self, name, line):
        """The numbers of the line as it goes with the mouse."""
        text = self._distance_text(*line)
        if name == RULER:
            text += ", Δx {}, Δy {}".format(*self._leg_texts(*line))
        self.show_status_message(text, flush=False)

    # ------------------------------------------------------------ the keys
    def _on_measure_key(self, event):
        """Esc drops what the mouse holds, or gives up the line begun, or else
        puts the tool away; Delete takes the line away that is chosen."""
        if getattr(self.canvas, "key_taken", False):
            return
        tool, chosen = self.tool_in_hand(), self.line_in_hand()
        if event.key == "escape":
            press = self._measure_press
            if press is not None and press["dragging"] and press["before"] is not None:
                self._measure_press = None
                self._put_line(press["grab"][0], ends_of(press["before"]), done=True)
            elif self.give_up_measuring():
                pass
            elif tool in KINDS:
                self.end_tool()
            elif chosen is not None and not (self.page.player.playing or self.window().isFullScreen()):
                self._choose_line(None)
                return
            else:
                return  # (it ends the movie, or the full screen)
        elif event.key in ("delete", "backspace") and chosen is not None:
            self.remove_line(chosen)
        else:
            return
        self.canvas.key_taken = True  # (not the window's key as well)

    def give_up_measuring(self):
        """No line begun and not finished any more. Whether there was one."""
        if not self._measuring_now():
            return False
        self._ruler_start = self._profile_start = self._line_now = self._measure_press = None
        self.show_status_message("", flush=False)
        self.refresh_measurements()
        return True

    def remove_line(self, name):
        """The line of the Ruler, or the cut of the Profile with its plot, goes;
        Undo brings it back."""
        line = self._measured_line(name)
        if line is None:
            return
        self.remember_change(KINDS[name], line)
        self._restore(name, None)
        self.say_undoable("Ruler removed" if name == RULER else "Profile removed")

    def restore_ruler(self, line):
        """The Ruler's line is ``line`` again (None: there is none). Returns
        what it was till now."""
        return self._restore(RULER, line)

    def restore_cut(self, line):
        """As :meth:`restore_ruler`, for the cut of the Profile."""
        return self._restore(PROFILE, line)

    def _restore(self, name, line):
        till_now = self._measured_line(name)
        if name == RULER:
            self._ruler_ends = line
        else:
            self._profile_cut = line
            self.content_changed.emit()  # (it is the line of a time-distance map, too)
        self._measured_image = self.imagename
        self.refresh_measurements()
        return till_now

    # ----------------------------------------------------------- the marks
    def _on_screen(self):
        """Whether this is the pane, and no figure that is drawn in its place
        (core/pane_figure.py)."""
        return hasattr(self.canvas, "view_preview")

    def refresh_measurements(self, moving=False):
        """The lines on the picture, the plot of the profile and the tool's card
        as they are now. The card says the same while a line is ``moving``, and only
        goes out of its way."""
        shown = self._measured_line(RULER) or self._measured_line(PROFILE) or self._measuring_now()
        if self._measure_layer is None and shown:
            self._measure_layer = MeasureLayer(self)
        if self._measure_layer is not None:
            self._measure_layer.refresh()
        self.refresh_profile()
        if moving:
            self.tool_card_gives_way()
        else:
            self.refresh_tool_card()

    def _point_mark(self, x, y, marker="o", size=6, **kwargs):
        """A point on a figure, in the colours that stand out on the image."""
        line, shadow = contrast_colors(self)
        return self._line_mark([x], [y], marker, markersize=size, color=line, path_effects=halo(shadow, 0), **kwargs)

    def _line_mark(self, xs, ys, style, **kwargs):
        (mark,) = self._nav_axes().plot(xs, ys, style, **kwargs)
        return mark

    def measured_points(self):
        """What the tools have on the image, as (points, their names, x and
        y in turn): the ruler's ends, the profile's cut, the line of a
        time-distance map."""
        found = [(line, ENDS) for line in (self._ruler_ends, self._profile_cut) if line is not None]
        if self.distance_line is not None:
            found.append(self.distance_line.marks)
        return found

    def restore_line(self, line):
        """The line of the time-distance map is ``line`` again (None: there
        is none). Returns what it was till now."""
        till_now, self.distance_line = self.distance_line, line
        self._refresh_overlays()
        self.content_changed.emit()
        return till_now

    def redraw_measurements(self):
        """The tools' lines with the image as it is drawn now. A line begun on
        another image is given up, and what lies off this one goes."""
        if self._measured_image != self.imagename and self._on_screen():
            self.give_up_measuring()
        nx, ny = self.current_image_data.shape[:2]

        def gone(line):
            """Whether a line's middle is off the image."""
            if line is None:
                return False
            x, y = (line["x1"] + line["x2"]) / 2, (line["y1"] + line["y2"]) / 2
            return not (-0.5 <= x <= nx - 0.5 and -0.5 <= y <= ny - 0.5)

        if gone(self._ruler_ends):
            self._ruler_ends = None
        if gone(self._profile_cut):
            self._profile_cut = None
        if self._on_screen():
            self.refresh_measurements()
        else:
            self._draw_ruler()
            self._draw_profile_cut()

    # ------------------------------------------------------------- the sky
    def degrees_per_pixel(self):
        """Along x and y of the image shown, which has coordinates. (CASA is asked once for
        an image: with each step of a line that is drawn it is wanted several times.)"""
        if self._scales is None or self._scales[0] is not self.current_wcs:
            self._scales = self.current_wcs, pixel_scales_deg(self.current_wcs)
        return self._scales[1]

    def _sky_axes(self):
        """What the image's sky coordinates are called, and their unit:
        ("Solar X", "Solar Y", "arcsec") or ("RA", "Dec", "deg")."""
        from ..core.compare_sync import frame_kind

        return ("Solar X", "Solar Y", "arcsec") if frame_kind(self) == "solar" else ("RA", "Dec", "deg")

    def _sky_point(self, x, y):
        """The sky coordinates of pixel (x, y), in the unit _sky_axes says:
        Solar X and Y either side of the Sun's centre, RA from 0 to 360°.
        Raises off the sky."""
        lon, lat = world_degrees(self.current_wcs, x, y)
        if self._sky_axes()[2] == "arcsec":
            return tuple(((v + 180) % 360 - 180) * 3600 for v in (lon, lat))
        return lon % 360, lat
