"""
Zoom and move in the plots of a window as in the picture of the main one: the
wheel, or a pinch, zooms about the pointer, a double click comes closer (with
Shift it goes farther), a drag moves the plot, and a drag with the right button
takes a box. The keys R, + and - and the arrows are those of the picture too.

``PlotMoves`` is that for a canvas of Matplotlib. What is wanted exactly, or a scale by
powers of ten, is set there in Matplotlib's form. The plot under the pointer follows at
once. The others that share its axis, and the numbers at the axes, come once it rests: to
draw a page of many plots takes longer than one waits for between two turns of the wheel.

``AxisMoves`` is the same for a plot that is gone along on one axis alone, whatever draws
it: the times of a light curve, the values of a histogram, the hours of a day.
"""

import math
import time

import numpy as np
from PyQt5.QtCore import QEvent, QObject, QPoint, QPointF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QPalette
from PyQt5.QtWidgets import QApplication

# As for the picture (core/canvas.py)
WHEEL_ZOOM = 1.2
STEP_ZOOM = 1.4
DOUBLE_CLICK_ZOOM = 2.0
KEY_PAN_FRACTION = 0.1
MIN_ZOOM_BOX = 5  # pixels: a right drag that is smaller is a click
CLOSEST = 1e-5  # of the whole axis: numbers that differ by less all look alike
SETTLE_MS = 150
AT_ONCE_S = 0.04  # what is drawn in less follows the pointer without a delay that one sees
VIEWS_KEPT = 50  # to go back to
_ARROWS = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, 1), Qt.Key_Down: (0, -1)}
# What somebody can change of a plot, here and in Matplotlib's form: of its axes, of
# its curves and of its images, by the names of what gets it and sets it
_CHANGED = {
    "axes": ("xscale", "yscale", "xlim", "ylim", "title", "xlabel", "ylabel"),
    "lines": (
        "label", "linestyle", "drawstyle", "linewidth", "color",
        "marker", "markersize", "markerfacecolor", "markeredgecolor",
    ),
    "images": ("label", "cmap", "clim", "interpolation"),
}


class Views:
    """The views that somebody has left, to go back to, and those that were gone back from,
    to go forward to until another one is chosen. ``now`` is the one that the plot shows."""

    def __init__(self):
        self.clear()

    def clear(self):
        self._before, self._after = [], []
        self._gone_to = None  # the last that was gone back to, or forward

    def leave(self, view):
        """``view`` can be gone back to."""
        if not self._before or self._before[-1] != view:
            self._before = self._before[1 - VIEWS_KEPT :] + [view]

    def has_before(self, now):
        return any(view != now for view in self._before)

    def has_after(self, now):
        return now == self._gone_to and any(view != now for view in self._after)

    def back(self, now):
        """The one before, or None."""
        if now != self._gone_to:
            self._after = []
        return self._step(self._before, self._after, now)

    def forward(self, now):
        """The one that was gone back from, or None."""
        return self._step(self._after, self._before, now) if self.has_after(now) else None

    def _step(self, there, behind, now):
        while there:
            view = there.pop()
            if view != now:
                behind.append(now)
                self._gone_to = view
                return view
        return None


class PlotMoves(QObject):
    """Moves the axes of a Matplotlib ``canvas``. Call :meth:`begin` once the
    figure has been drawn anew: what it shows then is the whole of it.

    ``changed`` is sent when there is another view, or another one to go back
    to; ``menuRequested`` for a click with the right button, with its place on the
    canvas and the axes under it (or None)."""

    changed = pyqtSignal()
    menuRequested = pyqtSignal(QPoint, object)

    def __init__(self, canvas, together=False):
        """``together``: all the plots follow the pointer, as far as they are drawn fast
        enough. They are few, and somebody compares them."""
        super().__init__(canvas)
        self.canvas, self._together = canvas, together
        self._whole = {}  # axes -> their limits as they were drawn
        self._first = ([], [])  # of axes that share their x, or their y, the one that moves it for all
        self._views = Views()  # each as _whole
        self._drawn = {}  # what of _CHANGED the figure had as it was drawn
        self._drag = None  # (button, axes, where it is, in pixels, whether it has moved)
        self._moved = None  # the axes that somebody moves, to be drawn ...
        self._soon = QTimer(self, singleShot=True, interval=0)  # ... once all that the mouse has sent is heard
        self._soon.timeout.connect(self._draw_moved)
        self._settle = QTimer(self, singleShot=True, interval=SETTLE_MS)
        self._settle.timeout.connect(self._come_to_rest)
        canvas.toolbar = _NoToolbar(self)
        canvas.setFocusPolicy(Qt.StrongFocus)
        canvas.setContextMenuPolicy(Qt.PreventContextMenu)  # (it comes as the button is let go: it may begin a box)
        canvas.setPalette(QPalette())  # (Matplotlib's is white, which shows at the edges as it is resized)
        canvas.installEventFilter(self)
        for name, slot in (
            ("scroll_event", self._on_wheel), ("button_press_event", self._on_press),
            ("motion_notify_event", self._on_motion), ("button_release_event", self._on_release),
        ):
            canvas.mpl_connect(name, slot)

    # -------------------------------------------------------- what it shows
    def begin(self):
        """The figure shows something else: this is the whole of it now."""
        self.cancel()  # (there is nothing left to drag)
        self._soon.stop()
        self._settle.stop()
        self._views.clear()
        self._drawn = _as_it_is(self.canvas.figure)
        self._whole = self._now(ax for ax in self.canvas.figure.axes if ax.get_visible() and ax.get_navigate())
        for first, shared in zip(self._first, ("get_shared_x_axes", "get_shared_y_axes")):
            first.clear()
            for ax in self._whole:
                if not any(getattr(ax, shared)().joined(ax, other) for other in first):
                    first.append(ax)
        self.changed.emit()

    def is_whole(self):
        return all(self._limits(ax) == limits for ax, limits in self._whole.items())

    def has_before(self):
        return self._views.has_before(self._now(self._whole))

    def has_after(self):
        return self._views.has_after(self._now(self._whole))

    @staticmethod
    def _limits(ax):
        return ax.get_xlim(), ax.get_ylim()

    def _now(self, axes):
        return {ax: self._limits(ax) for ax in axes}

    def _remember(self):
        """The view as it is can be gone back to."""
        now = self._now(self._whole)
        if now:
            self._views.leave(now)

    # ---------------------------------------------------- the ways to move
    def show_whole(self):
        if not self.is_whole():
            self._remember()
            self._show(self._whole)

    def go_back(self):
        """To the view before."""
        self._go_to(self._views.back(self._now(self._whole)))

    def go_forward(self):
        """To the one that was gone back from."""
        self._go_to(self._views.forward(self._now(self._whole)))

    def _go_to(self, view):
        if view is not None:
            self._show(view)

    def edit(self, ax):
        """Ask for exact limits of ``ax``, for its names, scales and curves."""
        from matplotlib.backends.qt_editor import figureoptions

        self._remember()
        figureoptions.figure_edit(ax, self.canvas)

    def edited(self):
        """The limits were set in that form: what they show is the whole now."""
        self._whole = self._now(self._whole)
        self.changed.emit()

    def recolour(self, change):
        """``change()`` gives the figure the colours of another theme: that nobody has set
        in that form."""
        before = _as_it_is(self.canvas.figure)
        change()
        self._drawn.update({
            what: value for what, value in _as_it_is(self.canvas.figure).items() if before.get(what) != value
        })

    def repeat_on(self, figure):
        """``figure`` shows the same, drawn anew: it gets what somebody has changed
        of this one since it was drawn, its view and what was set in that form. (Its last
        axes may be missing, of a colorbar, and the images that are not in view.)"""
        every = self.canvas.figure.axes
        for (number, kind, at, name), value in _as_it_is(self.canvas.figure).items():
            if self._drawn.get((number, kind, at, name)) != value and number < len(figure.axes):
                for artist in _same_there(_artists(every[number], kind)[at], kind, at, figure.axes[number]):
                    getattr(artist, f"set_{name}")(value)
        for ax, seen in zip(figure.axes, every):
            if seen.get_legend() is not None and ax.get_legend() is None:
                ax.legend()  # (one that the form has made, of the names given there)

    def _show(self, view):
        for ax, (xlim, ylim) in view.items():
            ax.set_xlim(xlim)
            ax.set_ylim(ylim)
        self._come_to_rest()

    def zoom_in(self):
        self._step(1 / STEP_ZOOM)

    def zoom_out(self):
        self._step(STEP_ZOOM)

    def _step(self, factor):
        """Closer or farther about the pointer, where that is on a plot, else
        about the middle of each."""
        at = self.canvas.mapFromGlobal(self.canvas.cursor().pos())
        ax, place = self._under(at) if self.canvas.underMouse() else (None, None)
        self._remember()
        if ax is not None:
            self._zoom(ax, factor, place)
        else:
            for ax in self._whole:
                self._zoom(ax, factor, None, [ax in first for first in self._first])
        self._come_to_rest()

    def _under(self, at):
        """(the axes at the place ``at`` on the canvas, where that is on them)."""
        x, y = at.x() * self._ratio(), self.canvas.figure.bbox.height - at.y() * self._ratio()
        for ax in self._whole:
            if ax.bbox.contains(x, y):
                return ax, tuple(ax.transData.inverted().transform((x, y)))
        return None, None

    def _ratio(self):
        return self.canvas.device_pixel_ratio

    def _set(self, ax, change, about=(None, None)):
        """Each axis of ``ax`` anew: ``change(number, whole, now, about)`` gives its
        limits, or None to leave them. (All in the numbers of its scale: that of an
        axis by powers of ten has those of the powers.)"""
        for number, (axis, whole, now, set_limits) in enumerate((
            (ax.xaxis, self._whole[ax][0], ax.get_xlim(), ax.set_xlim),
            (ax.yaxis, self._whole[ax][1], ax.get_ylim(), ax.set_ylim),
        )):
            scale = axis.get_transform()
            place = None if about[number] is None else scale.transform([about[number]])[0]
            wanted = change(number, tuple(scale.transform(whole)), tuple(scale.transform(now)), place)
            if wanted is not None:
                set_limits(whole if wanted == tuple(scale.transform(whole)) else tuple(scale.inverted().transform(wanted)))

    def _zoom(self, ax, factor, about, along=(True, True)):
        """``factor`` times as much of ``ax`` in view, ``about`` a place on it
        that stays where it is (None: its middle)."""
        def change(number, whole, now, place):
            centre = sum(now) / 2 if place is None else place
            return within(whole, tuple(centre + (end - centre) * factor for end in now)) if along[number] else None

        self._set(ax, change, about or (None, None))

    def _move(self, ax, *steps):
        """Move the view of ``ax`` by parts of what is in view."""
        def change(number, whole, now, _place):
            by = (now[1] - now[0]) * steps[number]
            return _beside(whole, tuple(end + by for end in now)) if by else None

        self._set(ax, change)

    # ------------------------------------------------------------ the mouse
    def _on_wheel(self, event):
        ax = event.inaxes
        if ax not in self._whole or self._drag is not None:
            return
        steps = event.guiEvent.angleDelta().y() / 120 if event.guiEvent is not None else event.step
        if steps:
            if not self._settle.isActive():  # (a turn of the wheel is one step back)
                self._remember()
            self._zoom(ax, WHEEL_ZOOM**-steps, (event.xdata, event.ydata))
            self._follow(ax)

    def _on_press(self, event):
        if self._drag is not None:
            return  # (a second button, while the first is down)
        ax = event.inaxes if event.inaxes in self._whole else None
        if event.button == 1 and event.dblclick and ax is not None:
            self._remember()
            farther = "shift" in getattr(event, "modifiers", ())
            self._zoom(ax, DOUBLE_CLICK_ZOOM if farther else 1 / DOUBLE_CLICK_ZOOM, (event.xdata, event.ydata))
            self._come_to_rest()
        elif event.button in (1, 2) and ax is not None or event.button == 3:
            self._drag = [event.button, ax, (event.x, event.y), False]

    def _on_motion(self, event):
        if self._drag is None:
            return
        button, ax, (x, y), moved = self._drag
        if button == 3:
            if ax is not None:
                self._drag[3] = moved = moved or max(abs(event.x - x), abs(event.y - y)) >= self._least_box()
                if moved:
                    (left, right), (low, high) = self._box(ax, (x, y), (event.x, event.y))
                    self.canvas.drawRectangle([left, self.canvas.figure.bbox.height - high, right - left, high - low])
            return
        if (event.x, event.y) == (x, y):
            return
        if not moved:
            self._remember()
            self.canvas.setCursor(Qt.ClosedHandCursor)
        self._move(ax, (x - event.x) / ax.bbox.width, (y - event.y) / ax.bbox.height)
        self._drag[2:] = [(event.x, event.y), True]
        self._follow(ax)

    def _on_release(self, event):
        if self._drag is None or event.button != self._drag[0]:
            return
        (button, ax, (x, y), moved), self._drag = self._drag, None
        if button != 3:
            self.canvas.unsetCursor()
            if moved:
                self._come_to_rest()
            return
        self.canvas.drawRectangle(None)
        if moved:
            self._to_box(ax, (x, y), (event.x, event.y))
        else:
            ratio = self._ratio()
            at = QPoint(round(event.x / ratio), round((self.canvas.figure.bbox.height - event.y) / ratio))
            self.menuRequested.emit(at, ax)

    def _least_box(self):
        return MIN_ZOOM_BOX * self._ratio()

    def _box(self, ax, *corners):
        """((left, right), (low, high)) of what is between two ``corners``, all in pixels. If
        these are hardly apart along one axis, that is all of it: a part of the other was meant."""
        return [
            tuple(sorted(_kept(end, low, high) for end in ends)) if abs(ends[1] - ends[0]) >= self._least_box() else (low, high)
            for ends, low, high in zip(zip(*corners), ax.bbox.min, ax.bbox.max)
        ]

    def _to_box(self, ax, *corners):
        """Show what is between two ``corners``, in pixels."""
        corners = list(zip(*self._box(ax, *corners)))
        ends = ax.transLimits.inverted().transform(ax.transAxes.inverted().transform(corners)).T  # (in the numbers of the scale)

        def change(number, whole, now, _place):
            one, other = ends[number]
            return within(whole, tuple(sorted((one, other), reverse=now[0] > now[1]))) if one != other else None

        self._remember()
        self._set(ax, change)
        self._come_to_rest()

    def cancel(self):
        """Give up a drag; True if there was one."""
        there, self._drag = self._drag is not None, None
        if there:
            self.canvas.drawRectangle(None)
            self.canvas.unsetCursor()
            self._come_to_rest()
        return there

    def eventFilter(self, canvas, event):
        kind = event.type()
        if kind == QEvent.NativeGesture and event.gestureType() == Qt.ZoomNativeGesture:
            ax, place = self._under(event.pos())
            if ax is not None:
                if not self._settle.isActive():
                    self._remember()
                self._zoom(ax, 1 / max(0.1, 1 + event.value()), place)
                self._follow(ax)
            return True
        if kind == QEvent.ContextMenu and event.reason() == event.Keyboard:
            at = canvas.mapFromGlobal(canvas.cursor().pos()) if canvas.underMouse() else canvas.rect().center()
            self.menuRequested.emit(at, self._under(at)[0])
            return True
        if kind == QEvent.KeyPress and event.key() in _ARROWS and not event.modifiers() & ~Qt.KeypadModifier:
            self._remember()
            across, up = _ARROWS[event.key()]
            for ax in self._whole:
                self._move(ax, *(step * KEY_PAN_FRACTION * (ax in first) for step, first in zip((across, up), self._first)))
            self._come_to_rest()
            return True
        return False

    # ---------------------------------------------------------- drawing it
    def _follow(self, ax):
        """``ax`` has another view: that is drawn inside its frame, and the rest of the
        figure once it rests."""
        self._moved = ax
        self._soon.start()
        self._settle.start()

    def _draw_moved(self):
        began = time.perf_counter()
        self._draw_inside(self._moved)
        if self._together and time.perf_counter() - began < AT_ONCE_S:
            for ax in self._whole:
                if ax is not self._moved:
                    self._draw_inside(ax)

    def _draw_inside(self, ax):
        # (what is written beside the frame would be written over what was there)
        texts = [text for text in ax.texts if ax.bbox.fully_overlaps(text.get_window_extent())]
        inside = [ax.patch, *_grid_of(ax), *ax.images, *ax.collections, *ax.patches, *ax.lines, *texts, ax.get_legend()]
        for artist in inside:
            if artist is not None and artist.get_visible():
                ax.draw_artist(artist)
        self.canvas.blit(ax.bbox)

    def _come_to_rest(self):
        self._soon.stop()
        self._settle.stop()
        self.canvas.draw_idle()
        self.changed.emit()


class AxisMoves(QObject):
    """Moves a ``plot`` along its one axis. Of that it asks what the axis goes over, the
    ``whole``, and what of it is in ``view``, both (from, to), and has it ``look_at(from,
    to)``, at once. The plot calls :meth:`follow` whenever it shows something else. It can
    say that ``least`` of the axis is in view at least; and, if somebody can scale its values,
    whether they are ``fitted`` to what is in view, which ``fit()`` does again.

    A drag with the left button moves the plot. With the whole in view there is nothing to
    move, and it takes a part of it, as one with the right button always does: ``part`` is
    that, for the plot to paint, while it is taken.

    ``changed`` and ``menuRequested`` are as those of PlotMoves, but that this has the widget
    in the place of the axes; ``clicked`` is the same for the left button on a plot that is
    painted, and ``unclicked`` takes it back: it was the first of a double-click, which goes
    closer. ``rested`` is sent when the view stays: after each step, and once for a turn of
    the wheel or a drag."""

    changed = pyqtSignal()
    rested = pyqtSignal()
    clicked = pyqtSignal(QPoint, object)
    unclicked = pyqtSignal()
    menuRequested = pyqtSignal(QPoint, object)

    def __init__(self, plot, parent):
        super().__init__(parent)
        self.plot = plot
        self.part = None
        self._hold = None  # what a drag has: (whether it takes a part, where on the axis it began)
        self._views = Views()
        self._seen = self._whole = None  # what the plot has shown last, and of what
        self._going = False  # it is told what to show
        self._over = {}  # widget -> how it is listened to (see there)
        self._pressed = None  # (button, where on the widget, that)
        self._was_click = False  # the last that was done with a button
        self._shape = None  # (the cursor that the widget had of its own before a drag, or None)
        self._settle = QTimer(self, singleShot=True, interval=SETTLE_MS)
        self._settle.timeout.connect(self._come_to_rest)

    # -------------------------------------------------------- what it shows
    def begin(self):
        """The plot is of something else, and shows it: there is nothing to go back to."""
        self._views.clear()
        self._whole, self._seen = self.plot.whole, self.plot.view
        self.changed.emit()

    def follow(self):
        """The plot shows something else. What was there before can be gone back to, whoever
        has chosen what is there now; but not that of another axis."""
        view, whole = self.plot.view, self.plot.whole
        if whole != self._whole:
            self._views.clear()
            self._whole = whole
        elif view != self._seen and not self._going:
            self._views.leave(self._seen)
        self._seen = view
        self.changed.emit()

    def is_whole(self):
        return self._all_in_view() and getattr(self.plot, "fitted", True)

    def _all_in_view(self):
        (low, high), (first, last) = self.plot.view, self.plot.whole
        near = 1e-9 * abs(last - first)
        return abs(low - first) <= near and abs(high - last) <= near

    def has_before(self):
        return self._views.has_before(self.plot.view)

    def has_after(self):
        return self._views.has_after(self.plot.view)

    @property
    def moving(self):
        """Whether the view is being changed, and has not come to rest."""
        return self._hold is not None or self._going or self._settle.isActive()

    @property
    def pulls(self):
        """Whether a drag moves the plot now."""
        return self._hold is not None and not self._hold[0]

    @property
    def _least(self):
        return getattr(self.plot, "least", None)

    def _go(self, low, high):
        """Show that part, as far as there is one."""
        wanted = within(self.plot.whole, (low, high), self._least)
        if wanted != self.plot.view:
            self._going = True
            self.plot.look_at(*wanted)
            self._going = False

    def _come_to_rest(self):
        self._settle.stop()
        self.changed.emit()
        self.rested.emit()

    # ---------------------------------------------------- the ways to move
    def to(self, low, high):
        """Show that part, which can be gone back from."""
        self._views.leave(self.plot.view)
        self._go(low, high)
        self._come_to_rest()

    def along(self, low, high):
        """Show that part, as it goes along with something else: there is nothing to go back from."""
        self._go(low, high)
        self._come_to_rest()

    def show_whole(self):
        if not getattr(self.plot, "fitted", True):
            self.plot.fit()
        if not self._all_in_view():
            self.to(*self.plot.whole)

    def go_back(self):
        """To the view before."""
        self._go_to(self._views.back(self.plot.view))

    def go_forward(self):
        """To the one that was gone back from."""
        self._go_to(self._views.forward(self.plot.view))

    def _go_to(self, view):
        if view is not None:
            self._go(*view)
        self._come_to_rest()

    def zoom_in(self):
        self._step(1 / STEP_ZOOM)

    def zoom_out(self):
        self._step(STEP_ZOOM)

    def _step(self, factor):
        """Closer or farther about the pointer, where that is on the plot, else about the
        middle."""
        self._views.leave(self.plot.view)
        self._zoom(factor, next((at for at in map(self._pointed_at, self._over) if at is not None), None))
        self._come_to_rest()

    def _pointed_at(self, widget):
        if not widget.underMouse():
            return None
        point = widget.mapFromGlobal(widget.cursor().pos())
        return self._place(widget, point) if self._on_plot(widget, point) else None

    def move(self, by):
        """Along the axis by that part of what is in view."""
        low, high = self.plot.view
        self.to(*_beside(self.plot.whole, (low + by * (high - low), high + by * (high - low))))

    def _zoom(self, factor, about=None):
        """``factor`` times as much in view, and the place ``about`` where it is."""
        low, high = self.plot.view
        about = (low + high) / 2 if about is None else about
        factor = max(factor, min(1, (self._least or 0) / (high - low)))
        self._go(*(about + (end - about) * factor for end in (low, high)))

    # -------------------------------------------- the mouse, by places on the axis
    def turn(self, steps, at):
        """The wheel was turned by so many ``steps`` over the place ``at``."""
        self._pinch(WHEEL_ZOOM**-steps, at)

    def _pinch(self, factor, at):
        if not self._settle.isActive():  # (a turn of the wheel is one step back)
            self._views.leave(self.plot.view)
        self._zoom(factor, at)
        self._settle.start()

    def double_click(self, at, farther=False):
        self._views.leave(self.plot.view)
        self._zoom(DOUBLE_CLICK_ZOOM if farther else 1 / DOUBLE_CLICK_ZOOM, at)
        self._come_to_rest()

    def takes_part(self, button):
        """Whether a drag with that ``button`` takes a part, and does not move the plot."""
        return button == Qt.RightButton or button == Qt.LeftButton and self._all_in_view()

    def take(self, button, at):
        """A drag begins at the place ``at``."""
        self._hold = self.takes_part(button), at
        if not self._hold[0]:
            self._views.leave(self.plot.view)

    def pull(self, at):
        """It has come to ``at``, which may be beyond the ends."""
        if self._hold is None:
            return  # (it was given up)
        (part, began), (low, high) = self._hold, self.plot.view
        if part:
            self.part = tuple(sorted(_kept(end, low, high) for end in (began, at)))
        else:
            self._go(*_beside(self.plot.whole, (low + began - at, high + began - at)))

    def let_go(self):
        """It ends where it is."""
        there, part = self._hold is not None, self.part
        self._hold = self.part = None
        if part is None:
            if there:
                self._come_to_rest()
        elif self._columns(part) >= MIN_ZOOM_BOX:
            self.to(*part)

    def _columns(self, part):
        """How many pixels wide a ``part`` is where it is painted."""
        (low, high), ground = self.plot.view, next(iter(self._over.values()))[0]()
        return (part[1] - part[0]) / (high - low) * ground.width()

    def cancel(self):
        """Give up a drag; True if there was one."""
        there, widget = self._hold is not None, self._pressed and self._pressed[2]
        self._free_cursor()
        self._hold = self.part = self._pressed = None
        if there:
            self._come_to_rest()
            if widget is not None:
                widget.update()
        return there

    def part_on(self, widget):
        """The ``part``, if it is taken on that one of several widgets."""
        return self.part if self._pressed is not None and self._pressed[2] is widget else None

    def _free_cursor(self):
        """The widget has its own again."""
        if self._shape is not None:
            widget, own = self._pressed[2], self._shape[0]
            if own is None:
                widget.unsetCursor()
            else:
                widget.setCursor(own)
            self._shape = None

    # ------------------------------------------------- the mouse over a widget
    def listen(self, widget, ground, place, painted=False, wheel=True, double=True):
        """Hear of a pinch over ``widget``, and of the key for its menu; if it is ``painted``,
        of all that the mouse does there. (pyqtgraph tells of the rest itself.) ``ground()``
        is the QRectF that the plot has on it, and ``place(x)`` where on the axis a column
        of it is. ``wheel``: whether that zooms by itself, or with Ctrl, on a page that it
        moves. ``double``: whether a double-click goes closer, or is the widget's own matter."""
        self._over[widget] = ground, place, painted, wheel, double
        widget.installEventFilter(self)
        if painted:
            widget.setContextMenuPolicy(Qt.PreventContextMenu)  # (it comes as the button is let go: it may begin a part)

    def _on_plot(self, widget, point):
        return self._over[widget][0]().contains(QPointF(point))

    def _place(self, widget, point):
        return self._over[widget][1](point.x())

    def eventFilter(self, widget, event):
        if widget not in self._over:
            return False  # (it goes: Python has let go of it before Qt)
        kind, painted = event.type(), self._over[widget][2]
        if kind == QEvent.NativeGesture and event.gestureType() == Qt.ZoomNativeGesture:
            if self._on_plot(widget, event.pos()):
                self._pinch(1 / max(0.1, 1 + event.value()), self._place(widget, event.pos()))
            return True
        if kind == QEvent.ContextMenu and event.reason() == event.Keyboard:
            self.menuRequested.emit(event.pos(), widget)
            return True
        if painted and kind in _OF_THE_MOUSE:
            return getattr(self, _OF_THE_MOUSE[kind])(widget, event)
        return False

    def _wheel(self, widget, event):
        steps, alone = event.angleDelta().y() / 120, self._over[widget][3]
        if not steps or not self._on_plot(widget, event.pos()) or not (alone or event.modifiers() & Qt.ControlModifier):
            return False
        self.turn(steps, self._place(widget, event.pos()))
        event.accept()
        return True

    def _press(self, widget, event):
        if self._pressed is None:
            self._pressed, self._was_click = (event.button(), event.pos(), widget), False
        return False

    def _double(self, widget, event):
        if event.button() != Qt.LeftButton or not self._over[widget][4] or not self._on_plot(widget, event.pos()):
            return False
        at = self._place(widget, event.pos())
        if self._was_click:
            self._was_click = False
            self.unclicked.emit()
        self.double_click(at, bool(event.modifiers() & Qt.ShiftModifier))
        return True

    def _drag(self, widget, event):
        if self._pressed is None:
            return False
        button, began, _widget = self._pressed
        if self._hold is None:
            if abs(event.x() - began.x()) < QApplication.startDragDistance() or not self._on_plot(widget, began):
                return False
            self.take(button, self._place(widget, began))
            if not self._hold[0]:
                self._shape = (widget.cursor() if widget.testAttribute(Qt.WA_SetCursor) else None,)
                widget.setCursor(Qt.ClosedHandCursor)
        self.pull(self._place(widget, event.pos()))
        widget.update()
        return False  # (what is under the pointer is the widget's)

    def _release(self, widget, event):
        if self._pressed is None or event.button() != self._pressed[0]:
            return False
        self._free_cursor()
        (button, began, _widget), self._pressed = self._pressed, None
        if self._hold is not None:
            self.let_go()
            widget.update()
            return True
        if button == Qt.RightButton:
            self.menuRequested.emit(event.pos(), widget)
            return True
        if button == Qt.LeftButton and self._on_plot(widget, began):
            self._was_click = True
            self.clicked.emit(began, widget)
        return False


_OF_THE_MOUSE = {
    QEvent.Wheel: "_wheel", QEvent.MouseButtonPress: "_press", QEvent.MouseMove: "_drag",
    QEvent.MouseButtonRelease: "_release", QEvent.MouseButtonDblClick: "_double",
}


class _NoToolbar:
    """What Matplotlib asks of the toolbar of a canvas, for one without: it is told
    of another figure, and of limits that were set in the form for them."""

    def __init__(self, moves):
        self._moves = moves

    def __bool__(self):
        return False

    def push_current(self):
        self._moves.edited()

    def update(self):
        form = getattr(self._moves.canvas, "_fedit_dialog", None)
        if form is not None:
            form.close()  # (it is about axes that are gone)


def place_of(event):
    """Where on its axes ``event`` of a canvas is. (``xdata`` and ``ydata`` are from before
    a drag has moved them.)"""
    return event.inaxes.transData.inverted().transform((event.x, event.y))


def _artists(ax, kind):
    return [ax] if kind == "axes" else getattr(ax, kind)


def _same_there(artist, kind, at, ax):
    """What is on ``ax`` for the ``artist`` that is the one ``at`` of its ``kind`` on the
    screen: of an image all that is drawn of it, and that by where it is."""
    if kind != "images":
        return _artists(ax, kind)[at : at + 1]
    left, right, low, high = artist.get_extent()
    middles = ((image, np.reshape(image.get_extent(), (2, 2)).mean(axis=1)) for image in ax.images)
    return [image for image, (x, y) in middles if left <= x <= right and low <= y <= high]


def _as_it_is(figure):
    """What of _CHANGED ``figure`` has: (which axes, its kind, which of these, what) -> it."""
    return {
        (number, kind, at, name): getattr(artist, f"get_{name}")()
        for number, ax in enumerate(figure.axes)
        for kind, names in _CHANGED.items()
        for at, artist in enumerate(_artists(ax, kind))
        for name in names
    }


def _grid_of(ax):
    """The lines of the grid of ``ax`` where they are now."""
    lines = []
    for axis in (ax.xaxis, ax.yaxis):
        axis.get_majorticklabels()  # (places the ticks)
        lines += axis.get_gridlines() + [tick.gridline for tick in axis.get_minor_ticks()]
    return lines


def _kept(value, low, high):
    return min(max(value, low), high)


def within(whole, wanted, least=None):
    """The limits ``wanted`` of an axis, no more than the ``whole`` of it, nor less than
    the ``least`` (None: so little of it that its numbers are all alike)."""
    span, most = wanted[1] - wanted[0], whole[1] - whole[0]
    if abs(span) >= abs(most):
        return whole
    least = CLOSEST * most if least is None else math.copysign(min(least, abs(most)), most)
    if abs(span) < abs(least):
        middle = sum(wanted) / 2
        wanted = middle - least / 2, middle + least / 2
    return _beside(whole, wanted)


def _beside(whole, wanted):
    """The limits ``wanted``, moved so far that they are on the ``whole`` axis."""
    low, high = sorted(whole)
    first, last = sorted(wanted)
    shift = max(low - first, 0) + min(high - last, 0) if last - first < high - low else low - first
    return tuple(end + shift for end in wanted)
