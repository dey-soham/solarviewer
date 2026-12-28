"""
The worker processes a series of images is read in.

A series is read in processes: CASA's tools may not be used from two threads
at once, and the window stays free meanwhile. They are kept from one run to
the next, since starting one takes half a second, and end after three minutes
without work (each holds some 100 MB), or with ``series_pool.shutdown()`` when
the window closes.
"""

import ctypes
import importlib
import logging
import math
import os
import sys
import threading
import time
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, CancelledError, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager

from .workers import process_pool_executor, stop_at_once

logger = logging.getLogger(__name__)

# How many processes read a series, unless the caller says
WORKERS = max(1, min(5, (os.cpu_count() or 2) // 2))
# A job is as many items as take about this long: results then come often
# enough for a curve to grow with them, and sending them costs little
JOB_SECONDS = 0.15
# How often a run looks whether it is still wanted
LOOK_SECONDS = 0.05
# After this many items in a row that ended their process each time, the
# fault is not in the items: sooner when none has been done yet
MOST_LOST = 10
MOST_LOST_AT_FIRST = 3
# How long the processes stay with nothing to do, and how long they keep what
# the next job may use
REST_SECONDS = 180
IDLE_SECONDS = 30


class _ShutDown(Exception):
    """The pool was shut down while a run went on."""


class SeriesPool:
    """Runs functions over lists in a few worker processes. Several runs may
    go on at a time, each on a thread of its own."""

    def __init__(self):
        self._executor = None
        self._size = 0
        self._shutdowns = 0
        self._lock = threading.Lock()
        self._apart = set()  # the pools that runs have for their suspects alone
        self._going = 0  # jobs sent and not done
        self._used = 0.0  # when the last one was sent, or done
        self._clock = None  # looks whether the processes have rested long enough

    @property
    def shutdowns(self):
        """How often it was shut down (see ``since`` of :meth:`run`)."""
        return self._shutdowns

    def run(self, module, name, items, *shared, most=16, workers=None, cancelled=None, since=None):
        """Call the function ``name`` of ``module`` (imported in the workers)
        as ``name(part, *shared)`` for parts of the list ``items``, each of up
        to ``most``; it returns a list of as many results. Yields (place in
        ``items``, result) as they come: a part in order, the parts in any.

        ``workers`` is how many processes work on it at a time (None: WORKERS).
        The result is None for an item whose process ended before it was done
        (CASA crashed on it, or the memory was used up), twice and with
        nothing else in it; the other items go on. The run ends early, without
        the results it has not got yet, when ``cancelled()`` says so or at
        ``shutdown()``: also one that was before it began, if ``since`` is what
        ``shutdowns`` was at an earlier step of the same work. What the
        function raises is raised here.
        """
        workers = max(1, int(workers or WORKERS))
        shutdowns = self._shutdowns if since is None else since
        waiting = deque(range(len(items)))
        running = {}  # job -> (the places in it, its pool, its executor)
        # The items that were in the pool when a process ended: they run again
        # one at a time, which shows whose fault it was: in a process apart, as
        # an item of another run may end those that all runs share
        suspects, alone, apart = deque(), None, None
        ended = Counter()
        lost = 0  # in a row
        pace = None  # seconds an item takes

        def send(places, pool, since):
            part = [items[place] for place in places]
            job, executor = pool._submit(since, workers, _work, module, name, part, shared)
            running[job] = places, pool, executor

        try:
            while waiting or suspects or running:
                # (a job that a shutdown cancels before a process has it is never done)
                if self._shutdowns != shutdowns or (cancelled is not None and cancelled()):
                    return
                if lost >= (MOST_LOST_AT_FIRST if pace is None else MOST_LOST):
                    logger.error("The processes that read images end at once: giving up")
                    yield from ((place, None) for place in (*suspects, *waiting))
                    return
                if suspects and not running:
                    alone = suspects.popleft()
                    apart = apart or self._set_apart(shutdowns)
                    send([alone], apart, 0)
                # (as many jobs wait as run, so that no process idles)
                room = 2 * workers if workers >= self._size else workers
                while waiting and alone is None and not suspects and len(running) < room:
                    count = max(1, most // 8) if pace is None else JOB_SECONDS / max(pace, 1e-6)
                    # (small parts at the end, or one process works on alone)
                    count = min(count, most, math.ceil(len(waiting) / (2 * workers)))
                    send([waiting.popleft() for _ in range(max(1, int(count)))], self, shutdowns)

                done, _ = wait(running, timeout=LOOK_SECONDS, return_when=FIRST_COMPLETED)
                for job in done:
                    places, pool, executor = running.pop(job)
                    was_alone, alone = places == [alone], None
                    try:
                        results, seconds = job.result()
                    except (CancelledError, BrokenProcessPool):
                        pool._drop(executor)
                        if self._shutdowns != shutdowns:
                            return  # (it was not the item that ended it)
                        if not was_alone:
                            suspects.extend(places)
                            continue
                        ended[places[0]] += 1
                        if ended[places[0]] < 2:
                            # (at once: left to the end, the damaged ones
                            # would come in a row)
                            suspects.appendleft(places[0])
                        else:
                            lost += 1
                            yield places[0], None
                        continue
                    lost = 0
                    took = seconds / len(places)
                    pace = took if pace is None else min(took, 1.3 * pace)
                    yield from zip(places, results)
        except _ShutDown:
            return
        finally:
            for job in running:
                job.cancel()
            if apart is not None:
                apart.shutdown()
                with self._lock:
                    self._apart.discard(apart)

    def _set_apart(self, shutdowns):
        """A pool for one run alone, which ends with this one."""
        with self._lock:
            if self._shutdowns != shutdowns:
                raise _ShutDown
            pool = SeriesPool()
            self._apart.add(pool)
            return pool

    def submit(self, module, name, *args):
        """The future of one call of the function ``name`` of ``module`` in
        one of the processes: for what is wanted at once, by itself, which
        is there soon if the runs that go on leave a process free
        (``workers`` less than WORKERS). A call whose process ended raises
        BrokenProcessPool; the next one has new ones."""
        future, executor = self._submit(self._shutdowns, WORKERS, _call, module, name, args)
        future.add_done_callback(lambda done: self._let_go(done, executor))
        return future

    def _let_go(self, future, executor):
        """No more is sent to the processes one of which has ended."""
        if not future.cancelled() and isinstance(future.exception(), BrokenProcessPool):
            self._drop(executor)

    def _submit(self, shutdowns, workers, *job):
        """The future of ``job``, and the executor it is in: one with at
        least ``workers`` processes. Raises _ShutDown for a run begun before
        the last shutdown (it must not start the processes again)."""
        size = max(workers, WORKERS)  # (they start as they are needed)
        for attempt in (1, 2):
            with self._lock:
                if self._shutdowns != shutdowns:
                    raise _ShutDown
                if self._executor is None or self._size < workers:
                    if self._executor is not None:
                        self._executor.shutdown(wait=False)  # (its jobs still end)
                    self._executor = process_pool_executor(size)
                    self._size = size
                executor = self._executor
            try:
                future = executor.submit(*job)
            except (RuntimeError, OSError) as e:
                # (the window has closed meanwhile, or the program ends: Python
                # says so before its main thread is over)
                ending = "interpreter shutdown" in str(e) or not threading.main_thread().is_alive()
                if self._shutdowns != shutdowns or ending:
                    raise _ShutDown from None
                if isinstance(e, OSError):  # no process could be started
                    raise
                self._drop(executor)  # one of its processes has just ended, or it was replaced
                if attempt == 2:
                    raise
                continue
            with self._lock:
                self._going += 1
                self._used = time.monotonic()
                if self._clock is None:
                    self._look_later(REST_SECONDS)
            future.add_done_callback(self._done)
            return future, executor

    def _done(self, _future):
        with self._lock:
            self._going -= 1
            self._used = time.monotonic()

    def _look_later(self, seconds):
        """(With the lock held.)"""
        self._clock = threading.Timer(seconds, self._end_if_resting)
        self._clock.daemon = True
        self._clock.start()

    def _end_if_resting(self):
        """End the processes if they had nothing to do for long enough: the
        next run starts new ones."""
        with self._lock:
            left = self._used + REST_SECONDS - time.monotonic()
            if self._executor is not None and (self._going or left > 0):
                self._look_later(max(left, 1))
                return
            self._clock = None
            executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=False)

    def _drop(self, executor):
        with self._lock:
            if self._executor is executor:
                self._executor = None

    def shutdown(self):
        """End the runs that go on, and the processes, at once. A later run
        starts new ones."""
        with self._lock:
            self._shutdowns += 1
            executor, self._executor = self._executor, None
            apart = list(self._apart)
        for pool in apart:
            pool.shutdown()
        if executor is not None:
            stop_at_once(executor)


series_pool = SeriesPool()


def give_memory_back():
    """The system has the memory again of what was dropped, which glibc
    keeps for this process."""
    trim = getattr(ctypes.CDLL(None), "malloc_trim", None) if sys.platform.startswith("linux") else None
    if trim is not None:
        trim(0)


# ----------------------------------------------------------------- in a worker
_idle = None  # goes off once there was no job for IDLE_SECONDS


@contextmanager
def _job():
    """Round each job: the window's own process goes first, and what is kept
    for the next job goes if there is none for a while."""
    global _idle
    if _idle is not None:
        _idle.cancel()
    elif hasattr(os, "nice"):
        os.nice(5)
    try:
        yield
    finally:
        _idle = threading.Timer(IDLE_SECONDS, _let_go)
        _idle.daemon = True
        _idle.start()


def _let_go():
    """What is kept goes: the images of the last composite, and the memory
    they were worked on in. Of images of 4096 x 4096 pixels that is 0.8 GB."""
    composites = sys.modules.get(f"{__package__}.composite_images")
    if composites is not None:
        composites.forget()
    give_memory_back()


def _call(module, name, args):
    """What the function ``name`` of ``module`` returns."""
    with _job():
        return getattr(importlib.import_module(module), name)(*args)


def _work(module, name, part, shared):
    """The results of ``part``, and the seconds they took."""
    with _job():
        function = getattr(importlib.import_module(module), name)
        begun = time.perf_counter()
        results = function(part, *shared)
        return results, time.perf_counter() - begun
