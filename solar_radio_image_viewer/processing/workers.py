"""
Process pools for batch work started from the GUI.

On Linux, multiprocessing forks by default. Forking a process that is
running Qt (which has its own threads) can deadlock the workers, so on Linux
the pools use 'forkserver' instead: workers are forked from a small helper
process with no Qt in it. That is also Python 3.14's default on Linux.
Other platforms keep their default ('spawn' on macOS and Windows).
"""

import logging
import multiprocessing
import multiprocessing.connection
import os
import re
import signal
import sys
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor

from .. import NO_CASA_LOOK, configure_casa, leave_removed_folder
from ..utils.reasons import cannot_be_read, capital, in_plain_words, why_failed

logger = logging.getLogger(__name__)

_started = None  # in a worker: the jobs_started of its pool, if it has any

# What the main window's workers all use, loaded once in the process they are
# forked from: each has it at once then, in memory they share. Not CASA, which
# starts threads as it loads: they would not be there in a process forked then,
# and whatever waits for them would wait for ever. (numpy sees to its own.)
SHARED = (
    "numpy",
    "astropy.io.fits",
    "astropy.wcs",
    "astropy.time",
    "astropy.coordinates",
    "matplotlib.figure",
    "matplotlib.backends.backend_agg",
)


def start_fork_server():
    """Have the process that workers are forked from start and load SHARED,
    while the window is still being built: it returns at once. Nothing where
    workers are not forked from one. Call it on the main thread."""
    if not sys.platform.startswith("linux"):
        return
    try:
        from multiprocessing import forkserver

        process_context(SHARED)
        # (what is started now ignores Ctrl+C from its first moment: it is for the
        # window's process, and this one would say where it was in the terminal)
        heard = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            forkserver.ensure_running()
        finally:
            signal.signal(signal.SIGINT, heard)
    except Exception as e:  # (the first worker starts it, then)
        logger.info("The process for the workers could not be started ahead: %s", e)


def _find_room_for_sockets():
    """multiprocessing makes one folder under TMPDIR for all its sockets. Where their
    paths would be too long in it (see socket_folder) no worker could start: have it
    make that folder where they fit."""
    from multiprocessing import util

    from .temp_files import socket_folder

    folder, before = socket_folder(), tempfile.tempdir
    if folder == before or multiprocessing.current_process()._config.get("tempdir"):
        return
    tempfile.tempdir = folder
    try:
        util.get_temp_dir()  # (it is kept, and removed at the end)
    except OSError as e:  # (what is started then says that it could not be)
        logger.info("There is no folder for the sockets of the workers: %s", e)
    finally:
        tempfile.tempdir = before


def process_context(preload=()):
    """Multiprocessing context to use for worker pools.

    ``preload`` names modules the forkserver should import once up front, so
    each worker starts with them already loaded.
    """
    leave_removed_folder()  # (they go where this process is)
    if sys.platform.startswith("linux"):
        _find_room_for_sockets()
        context = multiprocessing.get_context("forkserver")
        if preload:
            context.set_forkserver_preload(list(preload))
        return context
    return multiprocessing.get_context()


def process_pool(processes, started=None):
    """A ``multiprocessing.Pool`` using :func:`process_context`. ``started``
    (of :func:`jobs_started`) is there for its jobs to say that they began."""
    return process_context().Pool(
        processes=processes, initializer=start_worker, initargs=(started,)
    )


def process_pool_executor(max_workers, preload=()):
    """A ``ProcessPoolExecutor`` using :func:`process_context`."""
    return ProcessPoolExecutor(
        max_workers=max_workers,
        mp_context=process_context(preload),
        initializer=start_worker,
    )


def stop_at_once(executor):
    """End the processes of ``executor`` (:func:`process_pool_executor`) in the
    middle of what they do; what was given to them is not done any more. Its
    shutdown() lets the jobs that run end first, and Python waits for that
    before the program itself can: for seconds, with the window long gone."""
    results = getattr(executor, "_result_queue", None)
    processes = list((getattr(executor, "_processes", None) or {}).values())
    kill_workers = getattr(executor, "kill_workers", None)  # Python 3.14+
    if kill_workers is not None:
        kill_workers()
    else:
        # (before 3.14 there is no public way)
        for process in processes:
            process.kill()
        executor.shutdown(wait=False, cancel_futures=True)
    # Killed in the middle of sending a large image, one leaves a part of that
    # in the pipe. The pool would wait for the rest for ever, and with it who
    # waits for the image, as long as there is an end to write into: ours
    if results is not None:
        results._writer.close()
    # Nor did they remove what they had on the disk for a while: of compressed
    # images copies of hundreds of MB
    from .temp_files import remove_files_of

    end = time.monotonic() + 1
    for process in processes:
        process.join(max(0, end - time.monotonic()))
    remove_files_of({process.pid for process in processes}.__contains__)


def on_threads(work, items, width):
    """``work(item)`` of each of ``items``, ``width`` at a time, the results in
    their order. As a pool would, but on daemon threads: Python joins a pool's
    threads when it exits, and a stalled host would hold the quit up for its
    timeout, a slow disk until all it was to be asked is answered. The first
    failure comes out here, when the others have ended."""
    items = list(items)
    results = [None] * len(items)
    failures = []
    turns = iter(range(len(items)))  # (next() on it is safe across the threads)

    def worker():
        for index in turns:
            try:
                results[index] = work(items[index])
            except BaseException as e:  # (noaa_events.workers.Stopped is one)
                failures.append(e)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(min(width, len(items)))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if failures:
        raise failures[0]
    return results


def jobs_started(jobs):
    """For ``jobs`` jobs of a pool, the id of the process that began each, by
    :func:`job_starts`; 0 for one that is still waiting, and below 0 for one that
    is done, by :func:`job_ends`."""
    return process_context().Array("q", max(1, jobs), lock=False)


def job_starts(job):
    """Run first in a job of a pool, with its number: in case the process
    ends in the middle of it, of which the pool says nothing."""
    if _started is not None:
        _started[job] = os.getpid()


def job_ends(job):
    """Run in a job of a pool once its work is done: what it returns is still on its
    way, and is lost if the pool is stopped now."""
    if _started is not None:
        _started[job] = -os.getpid()


def start_worker(started=None):
    """Run first in each worker of these pools: the worker ends when the
    process that started it does, which is also the one that Ctrl+C in the
    terminal is for; astropy uses the time tables it has (see astropy_tables)
    and Matplotlib its own settings (see plot_style), as in the window's
    process; CASA does not look for newer tables of its own, as it does there.

    (A worker waits for work for ever: after a crash of the window's process
    it stayed, and with it the forkserver and resource tracker it holds.)"""
    global _started
    _started = started
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    parent = multiprocessing.parent_process()
    if parent is not None:
        threading.Thread(
            target=_exit_when_ended, args=(parent.sentinel,), name="exit-with-parent", daemon=True
        ).start()
    os.environ[NO_CASA_LOOK] = "1"
    configure_casa()
    from .astropy_tables import use_local_tables
    from .plot_style import leave_users_settings

    use_local_tables()
    leave_users_settings()


def _exit_when_ended(sentinel):
    multiprocessing.connection.wait([sentinel])
    os._exit(1)


def import_modules(names):
    """Import the modules ``names``: run in a new worker, so that the jobs
    sent to it later start without waiting for their imports."""
    import importlib

    for name in names:
        importlib.import_module(name)


def import_beside(names):
    """Import the modules ``names`` on a thread: the worker goes on with its jobs, and one
    that needs them waits for what is left of that."""

    def load():
        try:
            import_modules(names)
        except Exception as e:  # (the job that needs them says so, then)
            logger.info("Not loaded ahead: %s", e)

    leave_removed_folder()  # (sunpy asks for it as it is imported)
    threading.Thread(target=load, name="import-beside", daemon=True).start()


def call_function(module, name, *args, **kwargs):
    """``module.name(*args, **kwargs)``. Sends a worker a job from a module
    the window has not imported (it imports it), sparing the window the wait."""
    import importlib

    leave_removed_folder()  # (sunpy asks for it as it is imported)
    return getattr(importlib.import_module(module), name)(*args, **kwargs)


# What astropy, numpy and CASA say of a file that is no FITS file, or was cut
# short (a copy or download that was stopped)
DAMAGED = "It is not a FITS file, or a damaged one"
# ...and CASA of one of its own images, which is a folder: of the whole, or of a file in it
DAMAGED_CASA = "It is not a CASA image, or a damaged one"
_DAMAGED = (
    "No SIMPLE card found",
    "Empty or corrupt FITS file",
    "buffer is too small for requested array",
    "Error reading from FITS image",
    "Error opening FITS input",
)
_NOT_OPENED = re.compile(r"Unable to open image (.+)\.")
_PART_NOT_READ = re.compile(r"RegularFileIO: error in open .*: No such file|incorrect number of bytes read for file")


def damaged(said):
    """DAMAGED or DAMAGED_CASA if that is what an error ``said``, else "". (CASA says no
    more of a file that is no image than of one that it may not read.)"""
    if any(words in said for words in _DAMAGED):
        return DAMAGED
    if _PART_NOT_READ.search(said):
        return DAMAGED_CASA
    path = _NOT_OPENED.search(said)
    if path is None or not os.access(path[1], os.R_OK):
        return ""
    return DAMAGED if os.path.isfile(path[1]) else DAMAGED_CASA


def reason(error, image=None):
    """Why something failed, in words for the user, with a capital: what ``error``
    says, if it is one raised to say so. ``image``: the file it was done with, which
    may be gone, or closed to the user, or cut short (a compressed one is then read as
    if it held no image)."""
    if image is not None:
        from .fits_io import COMING, what_is_wrong
        from .series_frames import CUT_SHORT

        if lost := cannot_be_read(image):
            return capital(lost)
        if wrong := what_is_wrong(image)[0].rstrip("."):
            # (not how much is missing, which is another number of each file: of several it says the same)
            return next((said for said in (COMING, CUT_SHORT) if wrong.startswith(said.split(":")[0])), wrong)
    if isinstance(getattr(error, "reason", None), str):
        return error.reason  # (a CasaTaskError's: that of the error in its process)
    # (CASA begins with the kind of the error, and adds the place in its source)
    said = str(error).split("\n... thrown by ")[0].removeprefix("Exception: ")
    if broken := damaged(said):
        return broken
    told = said and (isinstance(error, (ValueError, RuntimeError, OSError)) or type(error) is Exception)
    if isinstance(error, OSError) and error.errno or isinstance(error, UnicodeError) or not told:
        return capital(why_failed(error))
    return capital(in_plain_words(said)) or said
