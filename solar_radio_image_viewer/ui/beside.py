"""
Work that goes on beside the window that began it (saving an image): that can be used
meanwhile, its pill (activity.py) says what is being done, and has Stop.

The work is a function without Qt, run on a thread. What it is to know of the window it
has been given before, for that may show another image soon. It waits for its parts as the
window does for its own, with run_in_background, run_in_thread or wait_for (background.py):
on this thread they say what they do in the pill, and raise Cancelled once Stop was pressed.
What computes does so in the worker process of the window, which is ready for it; if it
takes longer than a moment the window gets another.
"""

import threading
import time
from concurrent.futures import Future, wait
from concurrent.futures.process import BrokenProcessPool

from PyQt5 import sip
from PyQt5.QtCore import QEventLoop, QObject, QTimer, pyqtSignal
from PyQt5.QtWidgets import QApplication

from ..processing.workers import process_pool_executor, stop_at_once
from . import background
from .activity import begin_activity

LOOK_AGAIN_S = 0.05  # so often the thread looks whether Stop was pressed
A_MOMENT_MS = 300  # what is done sooner needs no second worker

_going_on = []  # the works that have not ended


def going_on(window):
    """The works that go on beside ``window``."""
    return [one for one in _going_on if one.window is window]


def _another_worker_soon(window, unless=lambda: False):
    """``window`` gets another worker in the place of its own, before it needs one."""
    def begin():
        if not (sip.isdeleted(window) or unless()) and window.isVisible():
            background.warm_up_again()

    QTimer.singleShot(A_MOMENT_MS, begin)


class Beside(QObject):
    """``work()`` goes on beside ``window``. ``says`` is what goes on, for a question before
    the window closes ("sun.fits is being saved"). Once it is over ``ended(future)`` is called,
    in the window's own thread, with what it returned or raised: see ``Future.result``.
    ``path`` is the file that it writes: nothing is there under that name until then."""

    _computes = pyqtSignal()
    _is_over = pyqtSignal()

    def __init__(self, window, label, says, work, ended, path=""):
        super().__init__(window)
        self.window, self.says, self.path = window, says, path
        self._work, self._ended = work, ended
        self._outcome = Future()
        self._stopped = threading.Event()
        self._process, self._job = None, None  # what computes for it, once it needs that, and what that does
        self._computes.connect(self._has_worker)
        self._is_over.connect(self._end)
        self._pill = begin_activity(label, window, blocking=False, stop=self.stop)
        _going_on.append(self)
        threading.Thread(target=self._run, name="beside", daemon=True).start()

    def stop(self):
        """It ends as soon as it can, with Cancelled; not once it is all done."""
        self._stopped.set()

    def wait(self, seconds=None):
        """Wait until it is over (``seconds`` at most), the window drawing meanwhile."""
        end = None if seconds is None else time.monotonic() + seconds
        while self in _going_on and (end is None or time.monotonic() < end):
            QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
            wait([self._outcome], timeout=0.01)
        return self

    def _has_worker(self):
        _another_worker_soon(self.window, unless=lambda: self._process is None)

    def _end(self):
        if self not in _going_on:
            return
        _going_on.remove(self)
        self._pill.finish()
        if self._stopped.is_set():
            _another_worker_soon(self.window)
        if not sip.isdeleted(self.window):
            self._ended(self._outcome)
        self.deleteLater()

    # -------------------------------------------------------- on its thread
    def _run(self):
        background.beside.work = self
        try:
            result = self._work()
        except BaseException as e:
            self._give_back()
            self._outcome.set_exception(e)
        else:
            self._give_back()
            self._outcome.set_result(result)
        try:
            self._is_over.emit()
        except RuntimeError:
            pass  # the window has gone

    def wait_for(self, label, future, on_cancel=None, so_far=None):
        """See background.wait_for."""
        self._pill.update(label=label)
        while not future.done() or self._stopped.is_set():
            if self._stopped.is_set():
                if on_cancel is not None:
                    on_cancel()
                raise background.Cancelled()
            if so_far is not None:
                background.tell(self._pill, *so_far())
            wait([future], timeout=LOOK_AGAIN_S)
        return future.result()

    def submit(self, fn, *args, **kwargs):
        """``fn`` sent to the process that computes for it, as a Future: the worker of the
        window, or one of its own if that is at work, or has stopped."""
        for attempt in (1, 2):
            if self._process is None:
                self._process = attempt == 1 and background.lend_worker() or process_pool_executor(1)
                self._computes.emit()
            try:
                self._job = self._process.submit(fn, *args, **kwargs)
            except (BrokenProcessPool, RuntimeError):
                self.close_process()
                if attempt == 2:
                    raise
                continue
            self._job.add_done_callback(background.note_finished)
            return self._job

    def close_process(self):
        """End it, in the middle of what it does."""
        process, self._process = self._process, None
        if process is not None:
            stop_at_once(process)

    def _give_back(self):
        if self._job is not None and not self._job.done():
            self.close_process()
        process, self._process = self._process, None
        if process is not None:
            background.give_back(process)
