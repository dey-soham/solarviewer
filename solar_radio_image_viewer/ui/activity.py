"""
Showing that something is going on: everything that says so goes through here.

:func:`activity` (or :func:`begin_activity`) announces a piece of work. If it
outlasts a moment, a pill low in the window says what it is, with a spinner:

    with activity("Reprojecting sun.fits…", parent=self):
        convert(...)

    task = begin_activity("Fetching images…", parent=self, blocking=False, stop=self._stop)
    task.update(done=3, total=12)   # any thread
    task.finish()

With ``done`` and ``total`` it says how far the work is, and, once it can be
told, how long it still takes. ``stop`` is what ends it early, for work that
leaves the window usable: the pill has a Stop for it.

One that is begun by hand, as the second, ends with the widget that it was begun
for, if nobody has finished it: who would have may have gone with that. The block
of a ``with`` always ends, so the pill of what goes on in it after its window has
closed moves to the one in front.

``over`` is the part of the window that the work is about, such as a preview
that is being drawn: the pill lies low in that part instead. A window can name
the part for all of its work, as the main window does the images: the widget
that its ``activity_area()`` returns.

``blocking=True`` (the default, for work on the GUI thread) also sets the wait
cursor; ``busy()`` in ``ui.busy`` is this without a label. Use
``blocking=False`` for work in a thread or process that leaves the window
usable, and :func:`track_thread` for a QThread.

While the GUI thread is held up nothing in the window can paint, whichever
thread the work is on, so the pill is also drawn by a small process of its own
(see ``ui.indicator``), which takes over for as long as the heartbeat sent
from here stops. It does so for stalls nobody announced too, saying what the
status bar last said was under way (:func:`hint`). Where it cannot run (macOS,
native Wayland, where it could not sit over another process's window, or
without a display) the pill is the application's own and pauses in such a
stall, so slow work belongs off the GUI thread regardless: see
``ui.background``.

Inside a window, :class:`Spinner` and :class:`ActivityLabel` show work that
belongs to one place. All spinners turn from one clock and one timer.
"""

import json
import logging
import os
import select
import subprocess
import sys
import threading
import time
import weakref
from contextlib import contextmanager

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplashScreen,
    QWidget,
)

from . import indicator
from .geometry import uncovered
from .indicator import Pace, PillWords, paint_ring, pill_text, spin_now
from .qt_exit import before_qt_exit
from .styles import SPACE_S, theme_manager

logger = logging.getLogger(__name__)

FRAME_MS = 33
SHOW_AFTER_MS = int(indicator.SHOW_AFTER_S * 1000)
HEARTBEAT_MS = int(indicator.HEARTBEAT_S * 1000)
DEFAULT_LABEL = "Working…"


def in_gui_thread():
    """Whether this is the GUI thread of a running application."""
    return (
        QApplication.instance() is not None
        and threading.current_thread() is threading.main_thread()
    )


def _alive(widget):
    return widget is not None and not sip.isdeleted(widget)


class _Pipe:
    """The pipe to the indicator process. Writing never waits: the GUI thread
    must not hang on the process that is there for when it hangs."""

    def __init__(self):
        self._process = None
        self._lock = threading.Lock()

    def start(self):
        path = os.path.abspath(indicator.__file__)
        env = dict(os.environ, QT_QPA_PLATFORM="xcb")
        # Scaled as the application (which keeps its scale out of os.environ)
        app = QApplication.instance()
        scale = app.property("solarviewerUiScale") if app is not None else None
        if scale is not None:
            env["QT_SCALE_FACTOR"] = str(scale)
        try:
            self._process = subprocess.Popen(
                [sys.executable, path],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )
        except OSError as e:
            logger.info(f"No indicator process: {e}")
            return False
        os.set_blocking(self._process.stdin.fileno(), False)
        return True

    @property
    def running(self):
        return self._process is not None and self._process.poll() is None

    def send(self, message):
        with self._lock:
            if self._process is None:
                return
            data = json.dumps(message, default=str).encode() + b"\n"
            if len(data) > select.PIPE_BUF:
                return  # only this much is written whole or not at all
            try:
                os.write(self._process.stdin.fileno(), data)
            except BlockingIOError:
                pass  # it is not reading: a heartbeat or two can go missing
            except (OSError, ValueError):
                self._process = None

    def stop(self):
        with self._lock:
            process, self._process = self._process, None
        if process is None:
            return
        try:
            process.stdin.close()  # it leaves when the pipe ends
            process.wait(timeout=0.5)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait()


class Activity:
    """A piece of work announced with :func:`begin_activity`. ``update`` may
    be called from any thread; ``finish`` from the GUI thread, more than once
    if need be."""

    def __init__(self, label, window=None, blocking=False, over=None, stop=None):
        self.label = label or DEFAULT_LABEL
        self.done = None
        self.total = None
        self.pace = Pace()
        self.stop = stop  # what ends it early, until that is asked for
        self.stopping = False
        self.blocking = blocking
        self.finished = False
        self.begun = time.monotonic()
        self.window = weakref.ref(window) if window is not None else None
        self._over = weakref.ref(over) if over is not None else None
        self._owner = None  # the widget that it ends with, if any

    @property
    def place(self):
        """The window to show on, or None: the one it was begun for, or (it
        has gone, or its wrapper has) the one in front."""
        window = self.window() if self.window is not None else None
        return window if _alive(window) else _front_window()

    @property
    def over(self):
        """The widget of that window to show over (see _part_of)."""
        return _part_of(self.place, self._over() if self._over is not None else None)

    @property
    def text(self):
        return pill_text(self.label, self.done, self.total, self.left)

    @property
    def left(self):
        """About how long it still takes, in words, once that can be told."""
        return self.pace.left(self.total, time.monotonic())

    @property
    def fraction(self):
        return (self.done or 0) / self.total if self.total else None

    def update(self, label=None, done=None, total=None):
        """Change what the pill says: ``label``, and how far along (``done``
        of ``total``) if that is known."""
        if self.stopping:
            label = None
        if label is not None:
            self.label = label
        if done is not None:
            self.done = done
            self.pace.note(done, time.monotonic())
        if total is not None:
            self.total = total
        _hub().updated(self, label=label, done=done, total=total)

    def ask_to_stop(self):
        """Its Stop was pressed: it says so until the work has ended."""
        stop, self.stop = self.stop, None
        if stop is not None:
            self.update(label="Stopping…")
            self.stopping = True
            _hub().updated(self, stops=False)
            stop()

    def finish(self):
        if not self.finished:
            self.finished = True
            self._leave_owner()
            _hub().finish(self)

    def end_with(self, widget):
        """It is finished at the latest when ``widget`` goes."""
        self._owner = weakref.ref(widget)
        widget.destroyed.connect(self._owner_gone)

    def _owner_gone(self, _widget=None):
        self.finish()

    def _leave_owner(self):
        owner = self._owner() if self._owner is not None else None
        self._owner = None
        if _alive(owner):
            owner.destroyed.disconnect(self._owner_gone)

    def __enter__(self):
        self._leave_owner()
        return self

    def __exit__(self, *exc):
        self.finish()
        return False


class _NoActivity(Activity):
    """What work off the GUI thread gets when it announces itself: only the
    GUI thread can show anything."""

    def update(self, label=None, done=None, total=None):
        pass

    def finish(self):
        pass


class _Part(Activity):
    """Unlabelled work inside other work: the pill goes on saying what the
    outer work is, and this reports to it."""

    def __init__(self, outer):
        super().__init__(outer.label)
        self.outer = outer

    def update(self, label=None, done=None, total=None):
        self.outer.update(label, done, total)

    def finish(self):
        pass


def _part_of(window, part=None):
    """The widget of ``window`` that a pill lies over: the ``part`` that the
    work is about, else the one that the window names for all its work, else
    the window itself; as far as it can be seen."""
    named = getattr(window, "activity_area", None)
    for find in (lambda: part, named):
        widget = find() if find is not None else None
        if _alive(widget) and widget.isVisible() and widget.window() is window:
            return widget
    return window


def _room(window, over):
    """What a pill over ``over`` lies low in, as a rectangle of ``window``,
    and how far above its foot. A notice there (ui.notice) stays uncovered."""
    room = QRect(over.mapTo(window, QPoint(0, 0)), uncovered(over).size())
    above = indicator.PILL_ABOVE_BOTTOM if over is window else indicator.PILL_ABOVE_LABELS
    for notice in window.findChildren(QFrame, "Notice", Qt.FindDirectChildrenOnly):
        if not notice.isHidden() and notice.geometry().intersects(room):
            room.setBottom(notice.y() - 1)
            above = indicator.PILL_ABOVE_NOTICE
    return room, above


def foot_of(window, size):
    """Where in ``window`` a card of ``size`` lies in the place of its pill,
    their feet at one height."""
    room, above = _room(window, _part_of(window))
    left = room.center().x() - size.width() // 2
    return QPoint(left, max(room.top(), room.bottom() + 1 - above - size.height()))


class _Pill(QWidget):
    """The pill itself, over a window's contents or a part of them. The mouse
    goes through it, but for what can be stopped."""

    def __init__(self, window):
        super().__init__(window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.words = PillWords()
        self.stop_button = QPushButton(indicator.STOP, self)
        self.stop_button.setObjectName("PillButton")
        self.stop_button.setFocusPolicy(Qt.TabFocus)  # (a click leaves the keys where they are)
        self.stop_button.clicked.connect(self._stop)
        self._shown = None  # the activity it is about
        self.shown_at = 0.0
        self._over = None
        self.hide()

    @property
    def text(self):
        return self.words.text

    @property
    def fraction(self):
        return self.words.fraction

    def present(self, activity, counted):
        """Say what ``activity`` is and how far ``counted``, it or what it is a
        step of, has come; low in the middle of the part of the window it is about."""
        self._shown = activity
        stops = activity.stop is not None
        self.words.say(activity.label, counted.done, counted.total, counted.left, stops)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not stops)
        self.stop_button.setVisible(stops)
        self.setAccessibleName(self.words.text)
        over = activity.over
        if self._over is None or self._over() is not over:
            self._over = weakref.ref(over)
            over.installEventFilter(self)
        self.settle()
        if not self.isVisible():
            self.shown_at = time.monotonic()
            self.show()
        self.raise_()
        self.update()

    def settle(self):
        """Take its place as things are now."""
        over = self._over()
        if not _alive(over):
            return
        self.ensurePolished()  # (its font is the style sheet's)
        room, above = _room(self.window(), over)
        self.setGeometry(self.words.place((room.width(), room.height()), self.font(), above).translated(room.topLeft()))
        self.stop_button.setGeometry(indicator.stop_rect(self.width(), self.font()))

    def _stop(self):
        if self._shown is not None:
            self._shown.ask_to_stop()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Resize, QEvent.Move) and self.isVisible() and watched is self._over():
            self.settle()
        return False

    def paintEvent(self, _event):
        painter = QPainter(self)
        opacity = min((time.monotonic() - self.shown_at) / indicator.FADE_S, 1.0)
        self.words.paint(painter, self.width(), self.font(), _colours(), "room" if self.words.stops else "", opacity)
        painter.end()


def _colours():
    palette = theme_manager.palette
    tokens = {"ground": "overlay", "accent": "accent_text", "track": "fill_hover", "button": "fill_hover"}
    return {part: palette[tokens.get(part, part)] for part in indicator.DEFAULT_COLOURS}


class _Hub(QObject):
    _changed = pyqtSignal(object)  # an Activity updated, from any thread

    def __init__(self):
        super().__init__()
        self.activities = []
        self.held = 0  # waits showing a dialog of their own, which say it all
        self.pills = weakref.WeakKeyDictionary()  # window -> its _Pill
        self.spinners = set()
        self.pipe = _Pipe()
        self.next_id = 1
        self.said_at = 0.0  # when the pills last said how things are
        self.ids = {}  # Activity -> the id the indicator process knows it by
        self._changed.connect(self._refresh, Qt.QueuedConnection)
        self.frames = QTimer(self)
        self.frames.setInterval(FRAME_MS)
        self.frames.timeout.connect(self._frame)
        self.heart = QTimer(self)
        self.heart.setInterval(HEARTBEAT_MS)
        self.heart.timeout.connect(self._pulse)
        self.reveal = QTimer(self)
        self.reveal.setSingleShot(True)
        self.reveal.timeout.connect(self._refresh)

    # The indicator process

    def start_indicator(self):
        if self.pipe.running or not self._indicator_works_here():
            return
        if self.pipe.start():
            self.send_style()
            self._pulse()
            self.heart.start()

    def _indicator_works_here(self):
        # On native Wayland no window can be placed, nor sit over another
        # process's; on macOS it would come up as an application in the Dock
        if os.environ.get("SOLARVIEWER_NO_INDICATOR"):
            return False
        return sys.platform.startswith("linux") and QApplication.platformName() == "xcb"

    @property
    def independent(self):
        """Whether something keeps moving when the GUI thread stops."""
        return self.pipe.running

    def send_style(self):
        self.pipe.send(
            {
                "t": "style",
                "colours": _colours(),
                "font": QApplication.font().toString(),
            }
        )

    def on_theme(self, _theme):
        self.send_style()

    def _anchor(self, activity=None):
        """The window ``activity`` is to be shown on, and which part of the
        screen it is to be shown over, for the indicator process."""
        window = activity.place if activity is not None else _front_window()
        if window is None or not window.isVisible() or window.isMinimized():
            return None
        room, above = _room(window, activity.over if activity is not None else _part_of(window))
        room.translate(window.geometry().topLeft())
        return {
            "wid": int(window.winId()),
            "geometry": [room.x(), room.y(), room.width(), room.height()],
            "above": above,
            "active": QApplication.applicationState() == Qt.ApplicationActive,
        }

    def _pulse(self):
        self.pipe.send({"t": "pulse", "anchor": self._anchor(self._current())})

    def _current(self):
        """The latest activity that there is a window for."""
        return next((activity for activity in reversed(self.activities) if activity.place is not None), None)

    # Activities

    def begin(self, label, parent, blocking, over=None, stop=None):
        if not label and self.activities:
            return _Part(self.activities[-1])
        window = _window_of(parent)
        activity = Activity(label, window, blocking, over, stop)
        if not blocking and isinstance(parent, QWidget) and _alive(parent):
            activity.end_with(parent)
        self.activities.append(activity)
        self.ids[activity] = self.next_id
        self.pipe.send(
            {
                "t": "begin",
                "id": self.next_id,
                "label": activity.label,
                "stops": stop is not None,
                "anchor": self._anchor(activity),
            }
        )
        self.next_id += 1
        if blocking and label and not self.independent and window is not None:
            # No timer will run to show it, nor another frame be painted:
            # this one has to be complete
            activity.begun -= indicator.SHOW_AFTER_S
            self._show_pill(window, activity)
            pill = self.pills[window]
            pill.shown_at -= indicator.FADE_S
            pill.repaint()
            self._run_frames()
        else:
            self.reveal.start(SHOW_AFTER_MS)
        return activity

    def updated(self, activity, **news):
        number = self.ids.get(activity)
        if number is not None:
            self.pipe.send({"t": "update", "id": number, **news})
        self._changed.emit(activity)

    def finish(self, activity):
        if activity in self.activities:
            self.activities.remove(activity)
        number = self.ids.pop(activity, None)
        if number is not None:
            self.pipe.send({"t": "end", "id": number})
        self._refresh()

    def refresh(self):
        self._refresh()

    def _refresh(self, *_):
        """Each window's pill says its latest activity that has been going
        for more than a moment; the others are hidden."""
        now = self.said_at = time.monotonic()
        latest = {}
        for activity in self.activities if not self.held else ():
            window = activity.place
            if window is None:
                continue
            wait = indicator.SHOW_AFTER_S - (now - activity.begun)
            if wait <= 0.005:
                latest[window] = activity
            else:
                self.reveal.start(int(wait * 1000) + 1)
        for window, pill in list(self.pills.items()):
            if window not in latest and _alive(pill):
                pill.hide()
        for window, activity in latest.items():
            self._show_pill(window, activity)
        self._run_frames()

    def _show_pill(self, window, activity):
        pill = self.pills.get(window)
        if pill is None or not _alive(pill):
            pill = self.pills[window] = _Pill(window)
        counted = activity
        if not activity.total:
            # A step of a batch: the count of the batch stays in view
            for outer in reversed(self.activities[: self.activities.index(activity)]):
                if outer.total:
                    counted = outer
                    break
        pill.present(activity, counted)

    # Frames

    def add_spinner(self, spinner):
        self.spinners.add(spinner)
        self._run_frames()

    def remove_spinner(self, spinner):
        self.spinners.discard(spinner)
        self._run_frames()

    def _run_frames(self):
        needed = self.spinners or any(_alive(pill) and pill.isVisible() for pill in self.pills.values())
        if needed and not self.frames.isActive():
            self.frames.start()
        elif not needed and self.frames.isActive():
            self.frames.stop()

    def _frame(self):
        for spinner in list(self.spinners):
            if _alive(spinner):
                spinner.update()
            else:
                self.spinners.discard(spinner)
        for pill in self.pills.values():
            if _alive(pill) and pill.isVisible():
                pill.update()
        if time.monotonic() - self.said_at > 1:
            self._refresh()  # (how long it still takes)
        else:
            self._run_frames()

    def shutdown(self):
        self.heart.stop()
        self.frames.stop()
        self.reveal.stop()
        self.pipe.stop()
        for window, pill in list(self.pills.items()):
            if _alive(window) and _alive(pill):
                window.removeEventFilter(pill)
        self.pills.clear()
        self.spinners.clear()
        self.activities.clear()
        self.ids.clear()


_the_hub = None
_closed = False  # taken down at exit, with the application


class _NoHub:
    """Stands in once the hub has gone: work still ending says so to nobody."""

    independent = False
    activities = ()

    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


def _hub():
    global _the_hub
    if _closed:
        return _NoHub()
    if _the_hub is not None and sip.isdeleted(_the_hub.frames):
        # Its timers went with an application that has been replaced
        _the_hub.pipe.stop()
        theme_manager.unregister_owner(_the_hub)
        _the_hub = None
    if _the_hub is None:
        _the_hub = _Hub()
        theme_manager.register_callback(_the_hub.on_theme, owner=_the_hub)
    return _the_hub


def _shutdown():
    global _the_hub, _closed
    _closed = True
    if _the_hub is not None:
        theme_manager.unregister_owner(_the_hub)
        _the_hub.shutdown()
        _the_hub = None


# Timers and event filters must go before the windows do (see qt_exit)
before_qt_exit(_shutdown)


def _front_window():
    """The window the user is looking at, or None."""
    window = QApplication.activeModalWidget() or QApplication.activeWindow()
    if window is not None and not isinstance(window, QSplashScreen):
        return window.window()
    return None


def _window_of(parent):
    # (no widget: a pane's stand-in, while a figure is saved, core/pane_figure.py)
    if isinstance(parent, QWidget) and _alive(parent):
        window = parent.window()
        if window.isVisible():
            return window
    return _front_window()


def start_indicator():
    """Start what keeps a pill moving while the GUI thread is held up. Called
    as the application starts, as nothing can be started during a stall."""
    if QApplication.instance() is not None:
        _hub().start_indicator()


def stop_indicator():
    if _the_hub is not None:
        _the_hub.pipe.stop()
        _the_hub.heart.stop()


def begin_activity(label=None, parent=None, blocking=True, over=None, stop=None):
    """Announce work until the returned :class:`Activity` is finished, or
    ``parent`` is gone.

    ``parent`` is the widget it belongs to, whose window it is shown in (by default
    the one in front); ``blocking`` is whether it holds up that window, in which case
    :func:`ui.busy.begin_busy` is the usual way in, for the cursor. ``over``
    is the widget in that window to show it over, if not the whole window.
    ``stop()`` is what its Stop does, if it can be ended early: the work still
    says itself when it has finished.
    """
    if not in_gui_thread() or _closed:
        return _NoActivity(label)
    return _hub().begin(label, parent, blocking, over, stop)


def activity(label=None, parent=None, blocking=True, stop=None):
    """As :func:`begin_activity`, for a ``with`` block. With ``blocking``, the
    wait cursor is on for the block too."""
    if blocking:
        from .busy import busy

        return busy(label, parent)
    return begin_activity(label, parent, blocking=False, stop=stop)


def settle_pills():
    """Something came where a pill may lie: it takes its place again."""
    for pill in _the_hub.pills.values() if _the_hub is not None else ():
        if _alive(pill) and pill.isVisible():
            pill.settle()


@contextmanager
def pills_held():
    """No pill while a dialog that says what is going on is up: it would say
    the same thing twice."""
    hub = _hub()
    hub.held += 1
    hub.refresh()
    try:
        yield
    finally:
        hub.held -= 1
        hub.refresh()


def track_thread(thread, label, parent=None, stop=None):
    """Show ``label`` until the QThread ``thread`` has finished, with a Stop
    if it can be ``stop``ped; returns the :class:`Activity`, for its progress."""
    task = begin_activity(label, parent, blocking=False, stop=stop)
    thread.finished.connect(task.finish)
    return task


def hint(text):
    """What the application says it is doing (a status message): a stall that
    was not announced is labelled with it, if it says work is under way."""
    if _the_hub is not None and text:
        text = str(text)
        ongoing = text.rstrip().endswith(("…", "..."))
        _the_hub.pipe.send({"t": "hint", "text": text if ongoing else None})


class Spinner(QWidget):
    """A slim ring with an arc of the accent running round it. Hidden until
    shown, and it turns only while visible."""

    def __init__(self, diameter=16, parent=None):
        super().__init__(parent)
        self.diameter = diameter
        self.setFixedSize(diameter + 4, diameter + 4)
        self.setAccessibleName("Working")
        self.hide()

    def showEvent(self, event):
        super().showEvent(event)
        _hub().add_spinner(self)

    def hideEvent(self, event):
        super().hideEvent(event)
        _hub().remove_spinner(self)

    def paintEvent(self, _event):
        palette = theme_manager.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(2, 2, self.diameter, self.diameter)
        width = max(2.0, self.diameter / 9.0)
        paint_ring(painter, rect, spin_now(), QColor(palette["accent_text"]), QColor(palette["fill_hover"]), width)
        painter.end()


class ActivityLabel(QWidget):
    """A spinner and a line of text, for where a label said "Loading…":
    ``start(text)`` while the work goes on, ``stop(text)`` when it is over.
    ``label`` is one of the caller's own to show the text, such as one that
    shortens it to fit."""

    def __init__(self, text="", parent=None, diameter=14, label=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        self.spinner = Spinner(diameter, self)
        self.label = label if label is not None else QLabel(text, self)
        layout.addWidget(self.spinner)
        layout.addWidget(self.label, 1)

    def start(self, text=None):
        if text is not None:
            self.label.setText(text)
        self.spinner.show()

    def stop(self, text=""):
        self.spinner.hide()
        self.label.setText(text)

    def setText(self, text):
        self.label.setText(text)

    def text(self):
        return self.label.text()

    @property
    def running(self):
        return not self.spinner.isHidden()


__all__ = [
    "Activity",
    "ActivityLabel",
    "Spinner",
    "activity",
    "begin_activity",
    "hint",
    "pills_held",
    "start_indicator",
    "stop_indicator",
    "track_thread",
]
