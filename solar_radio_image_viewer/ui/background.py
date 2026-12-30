"""
Reading and converting images in a worker process, the window still drawing,
with a Stop button.

Reads and conversions can take seconds (a large cube, a compressed file, a
reprojection), and CASA tools are not thread-safe, so they run in a separate
process (as the prefetcher's reads do, see processing/prefetch.py). Meanwhile
the calling code waits in a local event loop: the window keeps repainting,
and input to it is held back as while the work blocked it. If the work takes
more than a moment, a dialog says what is happening, and its Stop stops the
worker at once.

Jobs are module-level functions without Qt (from ``processing`` or
``coordinates``), with picklable arguments and results. Without a running
application (scripts), or off the GUI thread, they run in the calling thread.

Work that only waits (a server, a slow disk, a program) and is not CASA, or
that cannot be pickled, goes to :func:`run_in_thread` instead, which waits for
it in the same way. Until the dialog shows, the pill of ``ui.activity`` says
what is going on.

Work that need not hold the window up at all goes on beside it (beside.py), and
waits for its parts with the same functions.
"""

import logging
import threading
import time
import weakref
from concurrent.futures import Future, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer
from PyQt5.QtWidgets import QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..processing.workers import import_beside, import_modules, process_pool_executor, stop_at_once
from .activity import Spinner, begin_activity, foot_of, in_gui_thread, pills_held
from .busy import waiting
from .card import Card
from .geometry import needed_height
from .indicator import STOP, Pace, pill_count, pill_text
from .messages import job_bar
from .qt_exit import closed_by_interrupt
from .styles import SPACE_L, SPACE_M, SPACE_S
from .widgets import WrappedLabel

logger = logging.getLogger(__name__)

# How long work runs before its dialog shows: shorter work shows only the
# wait cursor, and the pill
SHOW_AFTER_MS = 1000
WIDE = 360  # the dialog, in pixels
# What a new worker imports straight away, so that the first job does not
# wait for it
WARM_MODULES = (
    "astropy.io.fits",
    "solar_radio_image_viewer.processing.image_data",
    "solar_radio_image_viewer.processing.maps",
)

beside = threading.local()  # its work: the work beside a window (beside.py) whose thread this is, if any
_executor = None
_has_it = threading.Lock()  # whoever gives _executor a job, or takes it: work beside the window does on its thread
_given = weakref.WeakSet()  # its jobs: all that it has not done yet are among them
_loaded_ahead = set()  # by the worker there is (load_ahead)
_worker_ran = False  # whether a worker has finished a job (it can start here)
_in_process = False  # worker processes cannot start here: run jobs inline


class Cancelled(Exception):
    """The user cancelled the work."""


def run_in_background(parent, label, fn, *args, **kwargs):
    """Run ``fn(*args, **kwargs)`` in the worker process and return its
    result, or raise its exception, the window drawing meanwhile.

    ``label`` (e.g. "Loading sun.fits…") is shown if the work takes a while;
    Stop stops the worker and raises :class:`Cancelled`.
    """
    global _in_process
    _stop_if_over()
    work = _beside_the_window()
    if _in_process or not (work or in_gui_thread()):
        return fn(*args, **kwargs)
    submit, give_up, discard = _submit, _restart_worker, _discard_worker
    if work:  # (it has a process of its own)
        submit, give_up, discard = work.submit, work.close_process, work.close_process
    try:
        future = submit(fn, *args, **kwargs)
    except Exception as e:
        logger.warning(
            f"Could not start a worker process ({e}); "
            "working in the window's process instead"
        )
        _in_process = True
        return fn(*args, **kwargs)
    try:
        return wait_for(parent, label, future, on_cancel=give_up)
    except BrokenProcessPool:
        discard()
        if not _worker_ran:
            logger.warning(
                "Worker processes stop at once here; "
                "working in the window's process instead"
            )
            _in_process = True
            return fn(*args, **kwargs)
        raise RuntimeError("The process at work stopped unexpectedly (it may have run out of memory).") from None


def run_in_thread(parent, label, fn, *args, **kwargs):
    """Run ``fn(*args, **kwargs)`` on a thread and return its result, or raise
    its exception, the window drawing meanwhile, as :func:`run_in_background`.

    For work that waits rather than computes, which the worker process cannot
    take: it must not touch Qt or CASA tools. Stop cannot end a thread, so
    ``fn`` runs on to its end with nobody waiting for it (give the call a
    timeout) and :class:`Cancelled` is raised at once.
    """
    _stop_if_over()
    if not in_gui_thread() and not _beside_the_window():
        return fn(*args, **kwargs)
    return wait_for(parent, label, on_thread(fn, *args, **kwargs))


def _beside_the_window():
    """The work beside a window whose thread this is, or None."""
    return getattr(beside, "work", None)


def on_thread(fn, *args, **kwargs):
    """``fn(*args, **kwargs)`` begun on a thread, as a Future for
    :func:`wait_for`."""
    future = Future()

    def run():
        if not future.set_running_or_notify_cancel():
            return
        try:
            result = fn(*args, **kwargs)
        except BaseException as e:
            future.set_exception(e)
        else:
            future.set_result(result)

    threading.Thread(target=run, name="wait-in-thread", daemon=True).start()
    return future


def wait_for(parent, label, future, on_cancel=None, so_far=None):
    """Wait for ``future`` (a ``concurrent.futures.Future``) and return its
    result, keeping the window drawing.

    If it takes longer than SHOW_AFTER_MS, a dialog shows ``label`` with a
    Stop button, which calls ``on_cancel()`` (if given) and raises
    :class:`Cancelled`.

    ``so_far()``, if given, is asked meanwhile what the pill and the dialog
    are to say instead of ``label``: ``(label, done, total, words)``, where
    ``words`` tell the two numbers ("142 of 380 MB"; "": as they are), and
    with a fifth how long it still takes, if the work knows that better.
    """
    _stop_if_over()
    if work := _beside_the_window():
        return work.wait_for(label, future, on_cancel, so_far)
    if not future.done() and in_gui_thread():
        with waiting():  # (nothing else is to begin meanwhile: busy.is_busy)
            if _whole is not None:
                _whole.wait(label, future, on_cancel)
                return future.result()
            # At first the window repaints, and user input waits until the work
            # is done, as it did while work blocked the window. (Short passes:
            # an event loop that leaves input waiting spins while input is queued.)
            app = QApplication.instance()
            deadline = time.monotonic() + SHOW_AFTER_MS / 1000
            with begin_activity(label, parent, blocking=False) as task:
                while not (future.done() or closed_by_interrupt()) and time.monotonic() < deadline:
                    if so_far is not None:
                        tell(task, *so_far())
                    app.processEvents(QEventLoop.ExcludeUserInputEvents)
                    wait([future], timeout=0.01)
            if closed_by_interrupt():
                _give_up(on_cancel)
            if not future.done():
                _wait_with_dialog(parent, label, future, on_cancel, so_far)
    return future.result()


def tell(task, label, done, total, words, left=""):
    """The pill of ``task`` says what the work says of itself (see wait_for)."""
    text = pill_text(label, left=" · ".join(filter(None, (words or pill_count(done, total), left))))
    if text != task.label:
        task.update(label=text)


def _stop_if_over():
    """The program ends, its window having been closed in the middle of what it
    does (Ctrl+C in its terminal): what waits then, and all that would wait
    after it, ends as if the user had cancelled it. The thirty other files that
    were being opened were still read first, with no window to see."""
    if in_gui_thread() and closed_by_interrupt():
        raise Cancelled()


def _give_up(on_cancel):
    """The user cancelled, or the program ends."""
    if on_cancel is not None:
        on_cancel()
    raise Cancelled()


def warm_up():
    """Start the worker and have it import what jobs need."""
    if _in_process:
        return
    try:
        _submit(import_modules, WARM_MODULES)
    except Exception as e:
        logger.warning(f"Could not start a worker process: {e}")


def warm_up_again():
    """The same where there was one, which work beside the window has now, or has ended."""
    if _executor is None:
        warm_up()


def load_ahead(modules):
    """Have the worker load ``modules``, which take it longer than what they are needed for,
    and that the user is likely to ask for soon."""
    if _in_process or _loaded_ahead.issuperset(modules):
        return
    _loaded_ahead.update(modules)
    try:
        _submit(import_beside, modules)
    except Exception as e:  # (they are loaded when they are needed, then)
        logger.info("%s could not be loaded ahead: %s", ", ".join(modules), e)


def shutdown():
    """Stop the worker (the application is closing)."""
    _discard_worker()


class _WaitDialog(QDialog):
    """What is being worked on, how far it is, and Stop: a card over the foot
    of the picture, where the pill was that said the same."""

    def __init__(self, parent, label):
        super().__init__(parent.window() if parent is not None else None, Qt.Dialog | Qt.FramelessWindowHint)
        self.setObjectName("Clear")
        self.setAttribute(Qt.WA_TranslucentBackground)  # (round corners, not on a square)
        self.setWindowTitle(label)
        self.setWindowModality(Qt.ApplicationModal)
        self.setFixedWidth(WIDE)
        self.spinner = Spinner(16, self)
        self.spinner.show()
        self.text = WrappedLabel(role="Strong")  # (it names files)
        self.stop_button = QPushButton(STOP)
        self.stop_button.setAutoDefault(False)  # (Esc stops it, not Enter)
        self.stop_button.clicked.connect(self.reject)
        self.progress = job_bar()  # for work in several parts (one_wait), with
        self.far, self.left = QLabel(), QLabel()
        for note in (self.far, self.left):
            note.setObjectName("SecondaryText")
            note.hide()
        self._pace = Pace()
        self._said = None

        head = QHBoxLayout()
        head.setSpacing(SPACE_S)
        head.addWidget(self.spinner)
        head.addWidget(self.text, 1)
        head.addWidget(self.stop_button, 0, Qt.AlignTop)
        foot = QHBoxLayout()
        foot.addWidget(self.far)
        foot.addStretch()
        foot.addWidget(self.left)
        self._card = QFrame()
        self._card.setObjectName("OverlayCard")
        layout = QVBoxLayout(self._card)
        layout.setContentsMargins(SPACE_L, SPACE_M, SPACE_M, SPACE_M)
        layout.setSpacing(SPACE_S)
        layout.addLayout(head)
        layout.addWidget(self.progress)
        layout.addLayout(foot)
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.addWidget(self._card)
        self.say(label)

    def say(self, label, done=0, total=0, words="", left=None):
        """The work has come to ``label``, ``done`` of ``total`` before it
        (in ``words``, if not just the numbers), and takes ``left`` still
        (None: told from how fast it went so far)."""
        self.text.setText(label)
        if total:
            self._pace.note(done, time.monotonic())
        else:
            self._pace = Pace()  # (what is counted has not begun)
        if left is None:
            left = self._pace.left(total, time.monotonic())
        for note, text in ((self.far, words or pill_count(done, total)), (self.left, left)):
            note.setText(text)
            note.setVisible(bool(text))
        self.progress.setVisible(bool(total))
        self.progress.setRange(0, total or 1)
        self.progress.setValue(done)
        self.setFixedHeight(needed_height(self._card, WIDE))
        if self.isVisible():
            self._stand()

    def follow(self, so_far):
        """Say what ``so_far()`` gives (see wait_for), if that is news."""
        if so_far is not None and (news := so_far()) != self._said:
            self._said = news
            self.say(*news)

    def showEvent(self, event):
        super().showEvent(event)
        self._stand()

    def _stand(self):
        """Its foot stays where it is, however high it becomes."""
        window = self.parentWidget()
        if window is not None:
            self.move(window.mapToGlobal(foot_of(window, self.size())))


class _KeysOf(QObject):
    """Lets no window but that of ``dialog`` have a shortcut."""

    def __init__(self, dialog):
        super().__init__()
        self._dialog = dialog

    def eventFilter(self, receiver, event):
        if event.type() != QEvent.Shortcut:
            return False
        return not (isinstance(receiver, QWidget) and receiver.window() is self._dialog)


@contextmanager
def only_dialog(dialog):
    """The ``with`` block shows ``dialog``, a modal one, while the window
    waits, and handles the events: no other window gets any input, and no pill
    says the same again. The keys pressed before the dialog was there come as
    soon as it is, and Qt does not hold shortcuts off a window behind a modal
    one as it does all else: it only asks which is the active one, and that
    changes a moment later. ] pressed again would open the next image once
    more, in the middle of opening it, and Ctrl+W close its tab."""
    app, keys = QApplication.instance(), _KeysOf(dialog)
    app.installEventFilter(keys)
    try:
        with pills_held():
            yield
    finally:
        app.removeEventFilter(keys)


def _wait_with_dialog(parent, label, future, on_cancel, so_far=None):
    """Wait handling events, the (modal) dialog holding off other input.

    Not with QEventLoop.exec_(): once the application has been told to quit
    (its last window closing, say) that returns at once and handles nothing,
    so Stop would not work and the window would not draw."""
    before = QApplication.activeWindow()
    card = QApplication.activePopupWidget()  # (which goes as the dialog comes)
    loop = QEventLoop()
    poll = QTimer()  # wakes the waiting below to look at the future
    poll.start(10)
    dialog = _WaitDialog(parent, label)
    cancelled = []
    # Stop, Escape and closing the dialog all reject it
    dialog.rejected.connect(lambda: cancelled.append(True))
    try:
        with only_dialog(dialog):
            dialog.follow(so_far)
            dialog.show()
            while not (future.done() or cancelled or closed_by_interrupt()):
                loop.processEvents(QEventLoop.AllEvents | QEventLoop.WaitForMoreEvents)
                dialog.follow(so_far)
    finally:
        poll.stop()
        in_use = dialog.isActiveWindow()
        dialog.hide()
        dialog.deleteLater()
        # The window the user is in goes on having the keys: it need not be the
        # one the dialog belongs to, which a window manager gives them to
        if in_use and before is not None and not sip.isdeleted(before) and before.isVisible():
            before.activateWindow()
    if isinstance(card, Card) and not sip.isdeleted(card):
        card.open_again()
    if closed_by_interrupt() or not future.done():
        _give_up(on_cancel)


_whole = None  # the work in several parts under way, if any


@contextmanager
def one_wait(parent):
    """The waits in the ``with`` block are for parts of one piece of work (the
    images of a session): one dialog, once it has taken a while, says which
    part it is at and how far that is, and its Stop stops them all. The
    block is given the work: call its ``part`` before each."""
    global _whole
    _whole = _WholeWork(parent)
    try:
        yield _whole
    finally:
        whole, _whole = _whole, None
        whole.close()


class _WholeWork:
    """See ``one_wait``."""

    def __init__(self, parent):
        self._parent = parent
        self._shows_at = time.monotonic() + SHOW_AFTER_MS / 1000
        self._dialog = self._held = None
        self._label, self._done, self._total = "", 0, 0
        self._cancelled = False

    def part(self, label, done, total):
        """The part ``label`` is next, ``done`` of ``total`` before it. Raises
        Cancelled if the user cancelled while the last one held the window up."""
        self._label, self._done, self._total = label, done, total
        self._turn()
        if self._cancelled or closed_by_interrupt():
            raise Cancelled()

    def wait(self, label, future, on_cancel):
        """``wait_for`` within this work."""
        with begin_activity(label, self._parent, blocking=False):
            while not future.done():
                self._turn()
                if self._cancelled or closed_by_interrupt():
                    _give_up(on_cancel)
                wait([future], timeout=0.01)

    def _turn(self):
        """The dialog up to date, and a turn for the events: of the user's
        only those to it (without it, input waits as in ``wait_for``)."""
        if self._dialog is None and time.monotonic() >= self._shows_at:
            self._dialog = _WaitDialog(self._parent, self._label)
            self._dialog.rejected.connect(self._cancel)
            self._held = only_dialog(self._dialog)
            self._held.__enter__()
            self._dialog.show()
        if self._dialog is not None and not self._cancelled:
            self._dialog.say(self._label, self._done, self._total)
        shown = self._dialog is not None and self._dialog.isVisible()
        QApplication.processEvents(QEventLoop.AllEvents if shown else QEventLoop.ExcludeUserInputEvents)

    def _cancel(self):
        self._cancelled = True

    def close(self):
        if self._dialog is not None:
            self._dialog.hide()
            self._dialog.deleteLater()
            self._held.__exit__(None, None, None)


def _submit(fn, *args, **kwargs):
    """``fn`` sent to the worker (started if need be), as a Future."""
    global _executor
    for attempt in (1, 2):
        try:
            with _has_it:
                if _executor is None:
                    _executor = process_pool_executor(1)
                future = _executor.submit(fn, *args, **kwargs)
                _given.add(future)
        except (BrokenProcessPool, RuntimeError):
            # A worker that stopped (or a pool shut down): start afresh once
            _discard_worker()
            if attempt == 2:
                raise
            continue
        future.add_done_callback(note_finished)
        return future


def lend_worker():
    """The worker, for work beside the window (beside.py), which gives it back or stops it;
    if the window needs one meanwhile it gets another. None: there is none that is free."""
    global _executor
    with _has_it:
        if not all(job.done() for job in _given):
            return None
        lent, _executor = _executor, None
        _loaded_ahead.clear()
        return lent


def give_back(worker):
    """``worker``, which was lent or takes the place of one that was, is the window's from
    now on, or ends if that has another by now."""
    global _executor
    with _has_it:
        if _executor is None:
            _executor = worker
            return
    stop_at_once(worker)


def note_finished(future):
    """A job is done, or was not: whether worker processes can start here (_worker_ran)."""
    global _worker_ran
    if not future.cancelled() and not isinstance(future.exception(), BrokenProcessPool):
        _worker_ran = True


def _restart_worker():
    """Stop the worker at once, and start a fresh one for later jobs."""
    _discard_worker()
    if not closed_by_interrupt():
        warm_up()


def _discard_worker():
    """Kill the worker, if any, and forget it."""
    global _executor
    with _has_it:
        executor, _executor = _executor, None
        _loaded_ahead.clear()
        _given.clear()
    if executor is not None:
        stop_at_once(executor)
