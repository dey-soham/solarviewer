"""
Running a batch of files without freezing the window.

A window hands :class:`BatchRunner` a worker function (defined at module
level, so it can be sent to another process) and one task per file. The
tasks run in worker processes: the window stays responsive, and Stop ends
them at once, even in the middle of a file. Results come back through Qt
signals, one per task, as the tasks finish. The window of the tools that make
a new file of each of many images is ui/batch_window.py; their workers write
with processing/outputs.py.
"""

import multiprocessing
import os
from multiprocessing.reduction import ForkingPickler

from PyQt5.QtCore import QCoreApplication, QThread, pyqtSignal

from ..processing.conversions import why_not
from ..processing.outputs import discard_part
from ..processing.stokes import get_available_stokes
from ..processing.workers import job_ends, job_starts, jobs_started, process_pool, reason
from ..utils.saved_settings import saved
from .saving import no_writing_in, told_path


def _run_task(job):
    """One task in a worker process: (its index, whether it worked, what the
    worker returned or why it failed), as results arrive in finishing order."""
    worker, index, task = job
    job_starts(index)
    try:
        value = worker(task)
        job_ends(index)
        # Here, where the index is known: the pool would fail to send it back
        ForkingPickler.dumps(value)
        return index, True, value
    except Exception as e:
        # (the image comes first in the tasks of the tools)
        image = task[0] if isinstance(task, (tuple, list)) and isinstance(task[0], str) else None
        return index, False, why_not(e, image)


def _check_folder(folder):
    """Raise ValueError, which says so, if nothing could be written into ``folder``,
    which is made if it is not there."""
    there = os.path.abspath(folder)
    while not os.path.lexists(there):
        there = os.path.dirname(there)
    if not os.path.isdir(there):
        raise ValueError(f"{told_path(there)} is a file, not a folder")
    if not os.access(there, os.W_OK | os.X_OK):
        raise ValueError(no_writing_in(there))


def existing_outputs(tasks):
    """The outputs of the (image, output, ...) ``tasks`` that are there
    already. Raises if one is an image that is read (by another way to its
    folder), or none could be written."""
    for folder in {os.path.dirname(output) for _, output, *_ in tasks}:
        _check_folder(folder)
    there = {output for _, output, *_ in tasks if os.path.lexists(output)}
    if there:
        images = {os.path.realpath(image) for image, *_ in tasks}
        for output in there:
            if os.path.realpath(output) in images:
                raise ValueError(
                    f"{os.path.basename(output)} is one of the images, and would be replaced. "
                    "Choose another folder, or other names."
                )
    return there


def stokes_planes(paths):
    """{path: the Stokes planes of the image there} (for the worker process:
    it opens each)."""
    return {path: get_available_stokes(path) for path in paths}


def discard_output(task):
    """What a stopped (image, output, ...) ``task`` leaves is removed."""
    discard_part(task[1])


# The setting: how many processes work on files at once (0: as many as fit)
PROCESSES = "work/processes"
# What a worker takes, about: Python with astropy, sunpy and casatools, and an
# image of a few million pixels
WORKER_MEMORY = 0.6e9


def _workers_that_fit(cores):
    """How many workers to run at once: one less than the computer has cores,
    if they fit into its free memory."""
    import psutil

    return max(1, min(cores - 1, int(psutil.virtual_memory().available / WORKER_MEMORY)))


def processes_at_once():
    """How many images to work on at once: as many as the user set in the preferences,
    or, by itself, as fit into this computer."""
    cores = multiprocessing.cpu_count()
    return max(0, min(saved(PROCESSES, 0), cores)) or _workers_that_fit(cores)


# What is said of a task whose process ended
PROCESS_ENDED = (
    "The process at work stopped unexpectedly (CASA crashed, or it ran out of memory)"
)


class BatchRunner(QThread):
    """Runs ``worker(task)`` for every task, in up to ``processes`` worker
    processes.

    ``result(index, value)`` is emitted as each task finishes, in any order
    (a slow file does not hide those done after it), with what the worker
    returned (None: it was done, but that was lost); ``error(index, message)``
    instead if the worker raised, or its process ended in the middle of it.
    QThread's ``finished`` follows the last one, and ``aborted`` then says
    whether abort() stopped the batch early. ``cleanup(task)``, if given, is
    called for each task that was not done by then.
    """

    result = pyqtSignal(int, object)
    error = pyqtSignal(int, str)

    def __init__(self, worker, tasks, processes=1, parent=None, cleanup=None):
        super().__init__(parent)
        self.worker = worker
        self.tasks = list(tasks)
        self.processes = max(1, min(int(processes), len(self.tasks) or 1))
        self.cleanup = cleanup
        self.aborted = False
        # Quitting the app stops the batch (a running QThread must not be destroyed)
        QCoreApplication.instance().aboutToQuit.connect(self.stop)

    def abort(self):
        """Stop the batch: tasks still running are killed. The results of those that
        were done by then still come."""
        self.aborted = True

    def stop(self):
        """Abort and wait until the workers are gone."""
        self.abort()
        self.wait()

    def run(self):
        if not self.tasks:
            return
        import psutil

        waiting = set(range(len(self.tasks)))
        try:
            started = jobs_started(len(self.tasks))  # (which process works on each)
            pool = process_pool(self.processes, started)
        except Exception as e:  # (this user has as many as are allowed, there is no memory for one…)
            for index in sorted(waiting):
                self.error.emit(index, f"No process could be started to work on it ({reason(e)})")
                if self.cleanup is not None:
                    self.cleanup(self.tasks[index])
            return
        broken = False
        undone = set()  # (whose process ended)
        suspects = set()
        try:
            jobs = [(self.worker, i, task) for i, task in enumerate(self.tasks)]
            results = pool.imap_unordered(_run_task, jobs)
            while waiting and not self.aborted:
                try:
                    index, worked, value = results.next(timeout=0.1)
                except multiprocessing.TimeoutError:
                    # Still working, or its process ended: CASA crashed, or the
                    # system stopped it for its memory. The pool starts another
                    # and says nothing of the task, which would never be done.
                    # (Twice: the last result may be on its way)
                    ended = {i for i in waiting if started[i] and not psutil.pid_exists(abs(started[i]))}
                    for index in sorted(ended & suspects):
                        waiting.discard(index)
                        undone.add(index)
                        self.error.emit(index, PROCESS_ENDED)
                    suspects = ended
                    continue
                except Exception as e:
                    # A task that could not be sent has no index to tell it by,
                    # so the rest of the batch stops, each task reported once
                    broken = True
                    for index in sorted(waiting):
                        self.error.emit(index, reason(e))
                    break
                self._tell(index, worked, value)
                waiting.discard(index)
        finally:
            if self.aborted or broken or undone:  # (it waits for a task undone)
                pool.terminate()
            else:
                pool.close()
            pool.join()
            if self.aborted:
                self._tell_the_last(results, started, waiting)
            if self.cleanup is not None:
                for index in waiting | undone:
                    self.cleanup(self.tasks[index])

    def _tell(self, index, worked, value):
        if worked:
            self.result.emit(index, value)
        else:
            self.error.emit(index, value)

    def _tell_the_last(self, results, started, waiting):
        """What became of the tasks ``waiting`` that were done while the batch was being
        stopped: their files are there. (Else the next run would ask about them.)"""
        while True:
            try:
                index, worked, value = results.next(timeout=0)
            except Exception:  # (no more of them have come)
                break
            self._tell(index, worked, value)
            waiting.discard(index)
        for index in sorted(waiting):
            if started[index] < 0:  # (it was on its way)
                self._tell(index, True, None)
                waiting.discard(index)
