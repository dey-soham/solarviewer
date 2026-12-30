"""
Showing that the app is working on something.

Loading and drawing run on the GUI thread, so nothing on screen changes until
they finish: the wait cursor has to reach the screen before the work starts.
:func:`busy` sets it and lets Qt show it first. A dialog that opens while busy
(an error message, say) gets the normal cursor back until it closes.

Each also announces the work (see ``ui.activity``): given a ``label`` it says
what it is, and without one it reads as work in general.

Where a ``with`` block does not fit, begin_busy() and end_busy() do the same
in two calls, which must pair up like setOverrideCursor/restoreOverrideCursor.
"""

from contextlib import contextmanager

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer
from PyQt5.QtWidgets import QApplication, QDialog

from .activity import begin_activity
from .qt_exit import before_qt_exit

_depth = 0
_activities = []  # one for each begin_busy() still open
_waits = 0  # how many parts of some work are waited for, with the events handled
_shows = 0  # how many have the events handled once, for what they changed to be seen
_questions = 0  # to how many whoever asked has not got the answer yet
AGAIN_MS = 50  # so often what waits for the end of some work, or for the user, looks whether that goes on


class _DialogCursor(QObject):
    """While busy, takes the wait cursor away for as long as a dialog is shown."""

    def __init__(self):
        super().__init__()
        self._lifted = {}  # dialog -> how many wait cursors it lifted

    def eventFilter(self, obj, event):
        if isinstance(obj, QDialog):
            if event.type() == QEvent.Show and obj not in self._lifted:
                lifted = 0
                while QApplication.overrideCursor() is not None:
                    QApplication.restoreOverrideCursor()
                    lifted += 1
                self._lifted[obj] = lifted
            elif event.type() == QEvent.Hide and obj in self._lifted:
                if self._lifted.pop(obj):
                    # As many as are open now: some may have ended meanwhile
                    for _ in range(_depth):
                        QApplication.setOverrideCursor(Qt.WaitCursor)
        return False

    def holding(self):
        """Whether an open dialog has the wait cursors off."""
        return any(self._lifted.values())


_dialog_cursor = None


def begin_busy(label=None, parent=None):
    """Show the wait cursor until the matching end_busy(), and return the
    work's ``Activity``, for saying how it is going. Nests."""
    global _depth, _dialog_cursor
    task = begin_activity(label, parent)
    if QApplication.instance() is None:
        return task  # a script: there is no cursor, and nothing to end
    _activities.append(task)
    if _dialog_cursor is None or not _dialog_cursor.holding():
        QApplication.setOverrideCursor(Qt.WaitCursor)
    _depth += 1
    if _depth == 1:
        _dialog_cursor = _DialogCursor()
        QApplication.instance().installEventFilter(_dialog_cursor)
        show_now()  # (the cursor)
    return task


def end_busy():
    """End a begin_busy(). Does nothing without one, e.g. on an error path
    that can be reached before the begin_busy()."""
    global _depth, _dialog_cursor
    if _depth == 0:
        return
    _depth -= 1
    _activities.pop().finish()
    holding = _dialog_cursor.holding()
    if _depth == 0:
        QApplication.instance().removeEventFilter(_dialog_cursor)
        _dialog_cursor = None
    if not holding:
        QApplication.restoreOverrideCursor()


@contextmanager
def waiting():
    """The ``with`` block waits for a part of some work and has the events
    handled meanwhile (``ui.background`` does): the work goes on, whether or
    not it shows the wait cursor."""
    global _waits
    _waits += 1
    try:
        yield
    finally:
        _waits -= 1


def show_now():
    """What has changed is on the screen before work that blocks begins. A timer
    may come meanwhile, in the middle of something: see is_showing."""
    global _shows
    _shows += 1
    try:
        QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
    finally:
        _shows -= 1


def is_showing():
    """Whether the events are handled only for something to be seen (``show_now``):
    what a timer begins now can wait until what goes on has ended."""
    return _shows > 0


def is_busy():
    """Whether work goes on: what is called now, by a timer or a signal, comes
    in the middle of it."""
    return _depth > 0 or _waits > 0


@contextmanager
def asking():
    """The ``with`` block asks the user something, in a window of its own, and is_asking until
    it has the answer: with the window gone, but not yet the answer there, a timer that is
    due would bring another image, which would be saved under the name of the one before."""
    global _questions
    _questions += 1
    try:
        yield
    finally:
        _questions -= 1


def is_asking():
    """Whether a window is open that the user has to answer, or to close, first."""
    return _questions > 0 or QApplication.activeModalWidget() is not None


def hands_off():
    """Whether the user is in the middle of nothing: no button held down, no
    menu open, no question to answer."""
    return not (QApplication.mouseButtons() or QApplication.activePopupWidget() or is_asking())


def is_free():
    """Whether what comes from outside, or by itself after a while (from a tool, a server,
    an archive, a folder that is written into), may change what is on show: no work goes on,
    and the user is in the middle of nothing. A window that asks where to save an image, or
    how it is to look, is about the one that was there as it opened, and so is its file."""
    return not is_busy() and hands_off()


def when_free(do, owner):
    """Call ``do()`` once :func:`is_free`, which may be now, unless ``owner``, an object of
    Qt's, is gone by then."""
    if sip.isdeleted(owner):
        return
    if is_free():
        do()
    else:
        QTimer.singleShot(AGAIN_MS, lambda: when_free(do, owner))


def delete_after_work(widget):
    """Qt deletes ``widget``, a tab or a pane that was closed: at once, or if some work goes on
    once that has ended. It may be a step in it, which asks its widgets until it does."""
    if is_busy():
        QTimer.singleShot(AGAIN_MS, lambda: delete_after_work(widget))
    elif not sip.isdeleted(widget):
        widget.deleteLater()


def reset():
    """Forget every begin_busy() left open, after an unexpected error cut
    the work short (the crash handler removes the cursors themselves)."""
    global _depth, _dialog_cursor
    if _dialog_cursor is not None:
        QApplication.instance().removeEventFilter(_dialog_cursor)
        _dialog_cursor = None
    _depth = 0
    while _activities:
        _activities.pop().finish()


# A begin_busy() left open at exit leaves its event filter on the
# application, which destroying the windows must not run (see qt_exit)
before_qt_exit(reset)


@contextmanager
def busy(label=None, parent=None):
    """Show the wait cursor while the ``with`` block runs, which is given the
    work's ``Activity``. Nests."""
    task = begin_busy(label, parent)
    try:
        yield task
    finally:
        end_busy()
