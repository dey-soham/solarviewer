"""
Taking the windows down at exit before PyQt does, and Ctrl+C in the terminal.

At exit PyQt destroys every QObject that Python still owns (windows never
deleted, timers, ...) while walking sip's table of wrappers. If destroying
one runs Python code, the objects that code is handed get wrappers and join
the table. An event filter installed on the whole application does this for
every widget being destroyed, and a slot connected to ``destroyed`` does it
too. When the table fills, sip rebuilds it and frees the old one under
PyQt's walk, which then reads freed memory: now and then a segfault at exit.

The handler registered here runs before PyQt's, because it is registered
after it (PyQt5.QtCore registers its handler on import). It runs the
callbacks given to :func:`before_qt_exit` (taking the application's Python
event filters off), closes matplotlib's pyplot windows, and destroys the
top-level windows Python owns, so PyQt's walk finds them gone.
"""

import atexit
import gc
import logging
import signal
import socket
import sys

from PyQt5 import sip
from PyQt5.QtCore import QSocketNotifier, QTimer
from PyQt5.QtWidgets import QApplication

logger = logging.getLogger(__name__)

_callbacks = []


def before_qt_exit(callback):
    """Call ``callback()`` at exit, before the windows are destroyed."""
    _callbacks.append(callback)


def say_in_terminal(text):
    """Write the line ``text`` in the terminal; for the handler of a signal,
    which may come in the middle of another line: once that is written."""
    QTimer.singleShot(0, lambda: print(text, file=sys.stderr, flush=True))


_to_end = False  # Ctrl+C came while the program could not end yet


def end_on_interrupt(when=""):
    """Ctrl+C in the terminal ends the program, as long as it has no window up
    for :func:`close_on_interrupt`: at once; or, called with ``when``, as this
    is next called without it: while something is written that nothing could use
    cut short. ``when`` ("CASA has replaced its tables") is what the terminal is
    told then. Call it on the main thread."""
    global _to_end
    if signal.getsignal(signal.SIGINT) is signal.SIG_IGN:
        return

    def interrupted(*_):
        global _to_end
        _to_end = True
        say_in_terminal(f"SolarViewer ends when {when}")

    signal.signal(signal.SIGINT, interrupted if when else signal.SIG_DFL)
    if _to_end and not when:
        signal.raise_signal(signal.SIGINT)


_interrupted = []  # the window that Ctrl+C was to close, once it has come
AGAIN_MS = 3000  # so long after the window has stayed open another one ends the program


def closed_by_interrupt():
    """Whether Ctrl+C has closed its window: at once, or when what it asked was
    answered and what it had to wait for (a video) had stopped."""
    return any(sip.isdeleted(window) or not window.isVisible() for window in _interrupted)


def close_on_interrupt(window):
    """Ctrl+C in the terminal that the program was started from closes
    ``window``, as its own button does. (Python raised a KeyboardInterrupt in
    whatever ran next, and the program went on.) While the window asks something,
    or waits for something to stop, another ends the program at once; once the
    user has kept it open, that is a new one. Call it on the main thread."""
    if signal.getsignal(signal.SIGINT) is signal.SIG_IGN:
        return  # (a program that is started in the background is not to hear it)

    def close():
        if not (sip.isdeleted(window) or window.close()):
            QTimer.singleShot(AGAIN_MS, listen)

    def listen():
        # (not while it waits for something to stop, to close then)
        if not (closed_by_interrupt() or getattr(window, "_closing_after", None)):
            signal.signal(signal.SIGINT, interrupted)

    def interrupted(*_):
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        _interrupted[:] = [window]
        QTimer.singleShot(0, close)

    # Python calls it when it runs next: Qt, which waits for something to
    # happen, is woken by a socket
    ours, pythons = socket.socketpair()
    for end in (ours, pythons):
        end.setblocking(False)
    woken = QSocketNotifier(ours.fileno(), QSocketNotifier.Read, window)
    woken.activated.connect(lambda: ours.recv(4096))
    woken.ends = ours, pythons
    signal.set_wakeup_fd(pythons.fileno(), warn_on_full_buffer=False)
    before_qt_exit(lambda: signal.set_wakeup_fd(-1))
    signal.signal(signal.SIGINT, interrupted)


def _take_down():
    if QApplication.instance() is None:
        return
    for callback in _callbacks:
        try:
            callback()
        except Exception as e:
            logger.warning(f"At exit, {callback!r} failed: {e}")
    # matplotlib's own exit handler closes its windows: leave it none
    pyplot = sys.modules.get("matplotlib.pyplot")
    if pyplot is not None:
        pyplot.close("all")
    _destroy_windows()
    # What they leave goes now, while the libraries are there to destroy it:
    # Python would see to that, but not where its collecting is off (garbage.py).
    # CASA wrote "detected a memory leak" in the terminal, when its turn came
    gc.collect()


def _destroy_windows():
    for widget in QApplication.topLevelWidgets():
        # Python-owned first: only then is sip told when Qt deletes it, so
        # that isdeleted() is reliable and parent() safe to call
        if (
            sip.ispyowned(widget)
            and not sip.isdeleted(widget)
            and widget.parent() is None
        ):
            sip.delete(widget)


atexit.register(_take_down)
