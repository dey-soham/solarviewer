"""
Reading and converting images in a worker process, the window still drawing,
with a Cancel button.

Reads and conversions can take seconds (a large cube, a compressed file, a
reprojection), and CASA tools are not thread-safe, so they run in a separate
process (as the prefetcher's reads do, see processing/prefetch.py). Meanwhile
the calling code waits in a local event loop: the window keeps repainting,
and input to it is held back as while the work blocked it. If the work takes
more than a moment, a dialog says what is happening, and its Cancel stops the
worker at once.

Jobs are module-level functions without Qt (from ``processing`` or
``coordinates``), with picklable arguments and results. Without a running
application (scripts), or off the GUI thread, they run in the calling thread.

Work that only waits (a server, a slow disk, a program) and is not CASA, or
that cannot be pickled, goes to :func:`run_in_thread` instead, which waits for
it in the same way. Until the dialog shows, the pill of ``ui.activity`` says
what is going on.
"""

import logging
import threading
import time
from concurrent.futures import Future, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from ..processing.workers import import_modules, process_pool_executor
from .activity import Spinner, begin_activity, pills_held
from .busy import waiting

logger = logging.getLogger(__name__)

# How long work runs before its dialog shows: shorter work shows only the
# wait cursor
SHOW_AFTER_MS = 1000
# What a new worker imports straight away, so that the first job does not
# wait for it
WARM_MODULES = (
    "astropy.io.fits",
    "solar_radio_image_viewer.processing.image_data",
    "solar_radio_image_viewer.processing.maps",
)

_executor = None
_worker_ran = False  # whether a worker has finished a job (it can start here)
_in_process = False  # worker processes cannot start here: run jobs inline
_over = False  # the program ends in the middle of what it does: see end_waits


class Cancelled(Exception):
    """The user cancelled the work."""


def run_in_background(parent, label, fn, *args, **kwargs):
    """Run ``fn(*args, **kwargs)`` in the worker process and return its
    result, or raise its exception, the window drawing meanwhile.

    ``label`` (e.g. "Loading sun.fits…") is shown if the work takes a while;
    Cancel stops the worker and raises :class:`Cancelled`.
    """
    global _in_process
    _stop_if_over()
    if _in_process or not _gui_thread():
        return fn(*args, **kwargs)
    try:
        future = _submit(fn, *args, **kwargs)
    except Exception as e:
        logger.warning(
            f"Could not start a worker process ({e}); "
            "working in the window's process instead"
        )
        _in_process = True
        return fn(*args, **kwargs)
    try:
        return wait_for(parent, label, future, on_cancel=_restart_worker)
    except BrokenProcessPool:
        _discard_worker()
        if not _worker_ran:
            logger.warning(
                "Worker processes stop at once here; "
                "working in the window's process instead"
            )
            _in_process = True
            return fn(*args, **kwargs)
        raise RuntimeError(
            "The background process stopped unexpectedly while working on this "
            "(it may have run out of memory)."
        ) from None


def run_in_thread(parent, label, fn, *args, **kwargs):
    """Run ``fn(*args, **kwargs)`` on a thread and return its result, or raise
    its exception, the window drawing meanwhile, as :func:`run_in_background`.

    For work that waits rather than computes, which the worker process cannot
    take: it must not touch Qt or CASA tools. Cancel cannot stop a thread, so
    ``fn`` runs on to its end with nobody waiting for it (give the call a
    timeout) and :class:`Cancelled` is raised at once.
    """
    _stop_if_over()
    if not _gui_thread():
        return fn(*args, **kwargs)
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
    return wait_for(parent, label, future)


def wait_for(parent, label, future, on_cancel=None):
    """Wait for ``future`` (a ``concurrent.futures.Future``) and return its
    result, keeping the window drawing.

    If it takes longer than SHOW_AFTER_MS, a dialog shows ``label`` with a
    Cancel button, which calls ``on_cancel()`` (if given) and raises
    :class:`Cancelled`.
    """
    _stop_if_over()
    if not future.done() and _gui_thread():
        with waiting():  # (nothing else is to begin meanwhile: busy.is_busy)
            if _whole is not None:
                _whole.wait(label, future, on_cancel)
                return future.result()
            # At first the window repaints, and user input waits until the work
            # is done, as it did while work blocked the window. (Short passes:
            # an event loop that leaves input waiting spins while input is queued.)
            app = QApplication.instance()
            deadline = time.monotonic() + SHOW_AFTER_MS / 1000
            with begin_activity(label, parent, blocking=False):
                while not (future.done() or _over) and time.monotonic() < deadline:
                    app.processEvents(QEventLoop.ExcludeUserInputEvents)
                    wait([future], timeout=0.01)
            if _over:
                _give_up(on_cancel)
            if not future.done():
                _wait_with_dialog(parent, label, future, on_cancel)
    return future.result()


def end_waits():
    """The program ends, its window having been closed in the middle of what
    it does (Ctrl+C in its terminal): what waits now, and all that would wait
    after it, ends as if the user had cancelled it. The thirty other files
    that were being opened were still read first, with no window to see."""
    global _over
    _over = True


def _stop_if_over():
    if _over and _gui_thread():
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


def shutdown():
    """Stop the worker (the application is closing)."""
    _discard_worker()


class _WaitDialog(QDialog):
    """What is being worked on, a spinner and Cancel."""

    def __init__(self, parent, label):
        super().__init__(parent.window() if parent is not None else None)
        self.setWindowTitle("Please wait")
        self.setWindowModality(Qt.ApplicationModal)
        self.setMinimumWidth(340)
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        row.setSpacing(12)
        spinner = Spinner(22, self)
        spinner.show()
        row.addWidget(spinner, 0, Qt.AlignTop)
        self.text = QLabel(label)
        self.text.setTextFormat(Qt.PlainText)  # (it names files)
        self.text.setWordWrap(True)
        row.addWidget(self.text, 1)
        layout.addLayout(row)
        self.progress = QProgressBar()  # for work in several parts (one_wait)
        self.progress.setObjectName("ThinProgress")
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Cancel).setAutoDefault(False)  # (no accent on it)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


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


def _wait_with_dialog(parent, label, future, on_cancel):
    """Wait handling events, the (modal) dialog holding off other input.

    Not with QEventLoop.exec_(): once the application has been told to quit
    (its last window closing, say) that returns at once and handles nothing,
    so Cancel would not work and the window would not draw."""
    before = QApplication.activeWindow()
    loop = QEventLoop()
    poll = QTimer()  # wakes the waiting below to look at the future
    poll.start(10)
    dialog = _WaitDialog(parent, label)
    cancelled = []
    # Cancel, Escape and closing the dialog all reject it
    dialog.rejected.connect(lambda: cancelled.append(True))
    try:
        with only_dialog(dialog):
            dialog.show()
            while not (future.done() or cancelled or _over):
                loop.processEvents(QEventLoop.AllEvents | QEventLoop.WaitForMoreEvents)
    finally:
        poll.stop()
        in_use = dialog.isActiveWindow()
        dialog.hide()
        dialog.deleteLater()
        # The window the user is in goes on having the keys: it need not be the
        # one the dialog belongs to, which a window manager gives them to
        if in_use and before is not None and not sip.isdeleted(before) and before.isVisible():
            before.activateWindow()
    if _over or not future.done():
        _give_up(on_cancel)


_whole = None  # the work in several parts under way, if any


@contextmanager
def one_wait(parent):
    """The waits in the ``with`` block are for parts of one piece of work (the
    images of a session): one dialog, once it has taken a while, says which
    part it is at and how far that is, and its Cancel stops them all. The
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
        if self._cancelled or _over:
            raise Cancelled()

    def wait(self, label, future, on_cancel):
        """``wait_for`` within this work."""
        with begin_activity(label, self._parent, blocking=False):
            while not future.done():
                self._turn()
                if self._cancelled or _over:
                    _give_up(on_cancel)
                wait([future], timeout=0.01)

    def _turn(self):
        """The dialog up to date, and a turn for the events: of the user's
        only those to it (without it, input waits as in ``wait_for``)."""
        if self._dialog is None and time.monotonic() >= self._shows_at:
            self._dialog = _WaitDialog(self._parent, self._label)
            self._dialog.rejected.connect(self._cancel)
            self._dialog.progress.show()
            self._held = only_dialog(self._dialog)
            self._held.__enter__()
            self._dialog.show()
        if self._dialog is not None and not self._cancelled:
            self._dialog.text.setText(self._label)
            self._dialog.progress.setRange(0, self._total)
            self._dialog.progress.setValue(self._done)
        shown = self._dialog is not None and self._dialog.isVisible()
        QApplication.processEvents(QEventLoop.AllEvents if shown else QEventLoop.ExcludeUserInputEvents)

    def _cancel(self):
        self._cancelled = True

    def close(self):
        if self._dialog is not None:
            self._dialog.hide()
            self._dialog.deleteLater()
            self._held.__exit__(None, None, None)


def _gui_thread():
    """Whether this is the GUI thread of a running application."""
    return (
        QApplication.instance() is not None
        and threading.current_thread() is threading.main_thread()
    )


def _submit(fn, *args, **kwargs):
    """``fn`` sent to the worker (started if need be), as a Future."""
    global _executor
    for attempt in (1, 2):
        if _executor is None:
            _executor = process_pool_executor(1)
        try:
            future = _executor.submit(fn, *args, **kwargs)
        except (BrokenProcessPool, RuntimeError):
            # A worker that stopped (or a pool shut down): start afresh once
            _discard_worker()
            if attempt == 2:
                raise
            continue
        future.add_done_callback(_note_finished)
        return future


def _note_finished(future):
    global _worker_ran
    if not future.cancelled() and not isinstance(future.exception(), BrokenProcessPool):
        _worker_ran = True


def _restart_worker():
    """Stop the worker at once (Cancel), and start a fresh one for later jobs."""
    _discard_worker()
    if not _over:
        warm_up()


def _discard_worker():
    """Kill the worker, if any, and forget it."""
    global _executor
    executor, _executor = _executor, None
    if executor is None:
        return
    results = getattr(executor, "_result_queue", None)
    kill_workers = getattr(executor, "kill_workers", None)  # Python 3.14+
    if kill_workers is not None:
        kill_workers()
    else:
        # Before 3.14 there is no public way; shutdown() alone would let the
        # running job finish
        for process in list((executor._processes or {}).values()):
            process.kill()
        executor.shutdown(wait=False, cancel_futures=True)
    # Killed in the middle of sending a large image, it leaves a part of that
    # in the pipe. The pool would wait for the rest for ever, and with it who
    # waits for the image, as long as there is an end to write into: ours
    if results is not None:
        results._writer.close()
