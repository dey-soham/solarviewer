"""
Zoom and move in the plots of a window as in the picture of the main one: the
wheel, or a pinch, zooms about the pointer, a double click comes closer (with
Shift it goes farther), a drag moves the plot, and a drag with the right button
takes a box. The keys R, + and - and the arrows are those of the picture too.
What is wanted exactly, or a scale by powers of ten, is set in Matplotlib's form.

The plot under the pointer follows at once. The others that share its axis, and
the numbers at the axes, come once it rests: to draw a page of many plots takes
longer than one waits for between two turns of the wheel.
"""

import time

from PyQt5.QtCore import QEvent, QObject, QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QPalette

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
        self._before = []  # the views gone from, each as _whole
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
        self._soon.stop()
        self._settle.stop()
        self._drag = None
        self._before = []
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
        return bool(self._before)

    @staticmethod
    def _limits(ax):
        return ax.get_xlim(), ax.get_ylim()

    def _now(self, axes):
        return {ax: self._limits(ax) for ax in axes}

    def _remember(self):
        """The view as it is can be gone back to."""
        now = self._now(self._whole)
        if now and (not self._before or self._before[-1] != now):
            self._before = self._before[1 - VIEWS_KEPT :] + [now]

    # ---------------------------------------------------- the ways to move
    def show_whole(self):
        if not self.is_whole():
            self._remember()
            self._show(self._whole)

    def go_back(self):
        """To the view before."""
        while self._before:
            view = self._before.pop()
            if any(self._limits(ax) != limits for ax, limits in view.items()):
                self._show(view)
                break
        self.changed.emit()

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
        of this one since it was drawn, its view and what was set in that form."""
        for (number, kind, at, name), value in _as_it_is(self.canvas.figure).items():
            if self._drawn.get((number, kind, at, name)) != value:
                getattr(_artists(figure.axes[number], kind)[at], f"set_{name}")(value)
        for ax, seen in zip(figure.axes, self.canvas.figure.axes):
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
            return _within(whole, tuple(centre + (end - centre) * factor for end in now)) if along[number] else None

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
        ax = event.inaxes if event.inaxes in self._whole else None
        if event.button == 1 and event.dblclick and ax is not None:
            self._drag = None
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
                self._drag[3] = moved = moved or max(abs(event.x - x), abs(event.y - y)) >= MIN_ZOOM_BOX
                if moved:
                    left, right = sorted(_kept(end, ax.bbox.x0, ax.bbox.x1) for end in (x, event.x))
                    low, high = sorted(_kept(end, ax.bbox.y0, ax.bbox.y1) for end in (y, event.y))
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

    def _to_box(self, ax, *corners):
        """Show what is between two ``corners``, in pixels."""
        corners = [
            (_kept(x, ax.bbox.x0, ax.bbox.x1), _kept(y, ax.bbox.y0, ax.bbox.y1)) for x, y in corners
        ]
        ends = ax.transLimits.inverted().transform(ax.transAxes.inverted().transform(corners)).T  # (in the numbers of the scale)

        def change(number, whole, now, _place):
            one, other = ends[number]
            return _within(whole, tuple(sorted((one, other), reverse=now[0] > now[1]))) if one != other else None

        self._remember()
        self._set(ax, change)
        self._come_to_rest()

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


def _within(whole, wanted):
    """The limits ``wanted`` of an axis, no more than the ``whole`` of it, nor so
    little of it that its numbers are all alike."""
    span, most = wanted[1] - wanted[0], whole[1] - whole[0]
    if abs(span) >= abs(most):
        return whole
    if abs(span) < CLOSEST * abs(most):
        middle, half = sum(wanted) / 2, CLOSEST * most / 2
        wanted = middle - half, middle + half
    return _beside(whole, wanted)


def _beside(whole, wanted):
    """The limits ``wanted``, moved so far that they are on the ``whole`` axis."""
    low, high = sorted(whole)
    first, last = sorted(wanted)
    shift = max(low - first, 0) + min(high - last, 0) if last - first < high - low else low - first
    return tuple(end + shift for end in wanted)
