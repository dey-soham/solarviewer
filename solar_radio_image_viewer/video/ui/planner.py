"""
Working out a video's frames: which images, in what order, at what times, and
whether they can be shown as chosen.

That lists folders and reads a header per image (over SFTP for a server, with
casatools for a CASA image), and it is asked for after every change of a
setting. So it runs off the GUI thread, and what was read is kept: a new
colormap does not read a thing again, and neither does the frame slider, which
does not get here at all.

CASA images are read in a worker process, as casatools is not thread-safe.
"""

import glob
import logging
import os
import posixpath
import re
import threading
import time
from collections import deque, namedtuple
from concurrent.futures import FIRST_COMPLETED, Future, InvalidStateError, wait
from concurrent.futures.process import BrokenProcessPool
from datetime import datetime, timedelta
from typing import NamedTuple

from PyQt5.QtCore import QObject, pyqtSignal

from ...processing.companions import HERE, OnServer, files_of, look
from ...processing.composite import from_saved
from ...processing.fits_io import is_casa_image, is_spectrum
from ...processing.image_meta import observation_time
from ...processing.instruments import detect_instrument, image_source
from ...processing.planes import Planes, cube_of, header_planes, plane_path, plane_to_show
from ...processing.series_frames import Frame, header_frame
from ...processing.stokes import uses_rms
from ...processing.workers import process_pool_executor
from ...ui.background import Cancelled
from ...ui.product_names import product_words
from ...ui.saving import told_path
from ..creator import (
    file_times,
    frame_plan,
    name_sort_key,
    time_sort_key,
)
from ..frame_data import (
    UNITS,
    ImageFacts,
    image_facts,
    image_header,
    why_no_product,
    why_no_unit,
)
from ..frame_difference import NoDifference, apply_difference, frames_of, others_of
from ..titles import file_name, span_text
from .helpers import is_image, reason_of

logger = logging.getLogger(__name__)

# Progress of a plan that takes less than this is not worth showing
QUIET_S = 0.15

# What the settings say about the frames, read on the GUI thread
PlanSpec = namedtuple(
    "PlanSpec",
    "single single_path folder pattern sort start end every layers excluded "
    "difference remote stokes coordinates unit composite composite_folder plane "
    "difference_steps difference_seconds difference_base",
    # (as composite.as_saved gives it, and where its images are if not beside those of the folder;
    # of a cube the number of the plane the main window shows, one of how many;
    # the rest as frame_difference.asked_of has it)
    defaults=("I", "native", "native", None, None, (0, None), 1, 0.0, ""),
)


class PlanResult:
    """What came of a plan.

    ``files`` and ``problem`` (title, message) as _video_files returns them,
    ``updates`` for the video's options, ``plan`` as creator.frame_plan gives
    it; ``input_files`` and ``input_problem`` are what the folder and the
    files asked for gave on their own, with ``casa`` how many of those are CASA
    images, ``others`` how many files there are no images,
    ``out_of_order`` whether they go back in time and ``planes`` which planes
    of cubes among them the frames are, in words. ``span`` is when the first and
    the last of the images were seen, if any says it, and ``source`` where they
    are from, in words ("110.74 MHz"). ``apart`` has the images of
    the ``plan`` that a difference is only made with, or cannot be made of:
    {their place in it: what they are}. ``facts`` are the ImageFacts
    of the images, one for each kind of image there is, ``grids`` what pixels
    they have (Frame.grid, each once), and ``instrument`` is that of the first
    as processing.instruments.detect_instrument tells it."""

    def __init__(self, problem=None, input_problem=None):
        self.problem = problem
        self.input_problem = input_problem
        self.files = []
        self.updates = {}
        self.plan = None
        self.input_files = []
        self.casa = 0
        self.others = 0
        self.out_of_order = False
        self.planes = ""
        self.span = ()
        self.source = ""
        self.apart = {}
        self.facts = []
        self.grids = []
        self.instrument = None


class _Read(NamedTuple):
    """What the header of an image says to a plan."""

    when: datetime = None  # when it was seen
    facts: ImageFacts = None  # (None: not known)
    instrument: tuple = None  # (detect_instrument's)
    spectrum: bool = False  # it is a dynamic spectrum, no image
    planes: Planes = Planes()  # of a cube
    frame: Frame = None  # what tells which images it follows
    source: str = ""  # where it is from: "110.74 MHz", "SDO/AIA 171 Å"

    @classmethod
    def of(cls, path, header, when):
        if not header:
            return cls(when)
        spectrum = is_spectrum(header)
        planes = Planes() if spectrum else header_planes(header)
        return cls(
            when, image_facts(header), detect_instrument(header, path), spectrum, planes, header_frame(path, header),
            image_source(header),
        )


class _NotFetched(OnServer):
    """The images of a server by their names there: the preview and the video
    fetch those they need."""

    def copies(self, paths, progress=None, cancelled=None):
        return list(paths)


def _casa_facts(paths):
    """The ImageFacts of each of the CASA images ``paths`` and where it is from,
    for a worker process (they need its FITS export, which its frame is then
    drawn from)."""
    headers = [image_header(path) for path in paths]
    return [(image_facts(header), image_source(header)) for header in headers]


def _planes_of_casa(paths):
    """The Planes of each of the CASA images ``paths``, for a worker process
    (one that cannot be read is no cube: its frame says why)."""
    return [plane_to_show(path, 0)[0] for path in paths]


_TIME = re.compile(
    r"(?:(\d{4})[-/]?(\d\d)[-/]?(\d\d))?"
    r"(?:(?:^|T|\s+)(\d\d?):(\d\d)(?::(\d\d)(?:\.(\d{1,6})\d*)?)?)?"
    r"\s*(Z|UTC?|[+-]\d\d:?\d\d)?",
    re.IGNORECASE,
)


def parse_time(text, day=None, last=False):
    """The time ``text`` says, in UTC (None for no text): a date, a date and a
    time, or a time alone, of the date of ``day`` (a datetime). With ``last``,
    the end of what it names, that day, minute, second or tenth, so that a To
    copied from the table of the images keeps the one it was copied from. Raises
    ValueError."""
    text = text.strip()
    if not text:
        return None
    match = _TIME.fullmatch(text)
    year, month, date, hour, minute, second, fraction, zone = match.groups() if match else [None] * 8
    if not (year or (hour and day)):
        raise ValueError("no time")
    if not year:
        year, month, date = day.year, day.month, day.day
    when = datetime(
        int(year), int(month), int(date), int(hour or 0), int(minute or 0), int(second or 0),
        int((fraction or "0").ljust(6, "0")),
    )
    if zone and zone[0] in "+-":
        ahead = timedelta(hours=int(zone[1:3]), minutes=int(zone[-2:]))
        when += -ahead if zone[0] == "+" else ahead
    if last:
        named = (
            timedelta(microseconds=10 ** (6 - len(fraction))) if fraction
            else timedelta(seconds=1) if second
            else timedelta(minutes=1) if hour
            else timedelta(days=1)
        )
        when += named - timedelta(microseconds=1)
    return when


def is_time(text):
    """Whether ``text`` says a time (parse_time, of some day), or nothing."""
    try:
        parse_time(text, datetime.min.replace(year=2000))
    except (ValueError, OverflowError):
        return False
    return True


def _same_place(files, other):
    """Whether both are the images of this computer, or of one server."""
    return getattr(files, "files", None) is getattr(other, "files", None)


def _beside(paths, few, left_out):
    """{path: (the image before it, the one after it)} for ``few`` of the ``paths``, but the
    first and the last of these. One that was ``left_out`` by hand can be a broken image: the
    next to it is taken, if that was not."""
    found = {}
    for place in range(1, len(paths) - 1):
        if paths[place] in few:
            sides = paths[max(0, place - 2) : place][::-1], paths[place + 1 : place + 3]
            found[paths[place]] = tuple(next((p for p in side if p not in left_out), side[0]) for side in sides)
    return found


class _Superseded(Exception):
    """Nobody is waiting for this plan any more."""


class _Job:
    def __init__(self, spec, request_id=None, future=None):
        self.spec = spec
        self.request_id = request_id
        self.future = future
        self.begun = time.monotonic()


def _signature(path):
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _server_sort_key(path, when):
    return when is None, when or datetime.max, path


def _where_from(sources):
    """Where images are from that say these ``sources``, in words: that of all of
    them, or how many different ones there are."""
    each = {source for source in sources if source}
    if len(each) < 2:
        return "".join(each)
    if not all(one.endswith(" MHz") for one in each):
        return f"{len(each):,} instruments"
    numbers = sorted((one.removesuffix(" MHz") for one in each), key=float)
    return f"{len(each):,} frequencies, {numbers[0]}–{numbers[-1]} MHz"


def _goes_back(times):
    """Whether images at ``times`` (datetimes, or None) go back in time."""
    known = [when for when in times if when is not None]
    return any(later < earlier for earlier, later in zip(known, known[1:]))


class FramePlanner(QObject):
    """Plans frames on a thread of its own: the preview's newest request, and
    those someone is waiting for (:meth:`plan_now`)."""

    planned = pyqtSignal(int, object)  # request id, PlanResult
    status = pyqtSignal(int, str, int, int)  # request id, text, done, total

    def __init__(self):
        super().__init__()
        self._condition = threading.Condition()
        self._wanted = None  # the preview's newest request
        self._urgent = deque()
        self._working = None  # the job being planned
        self._stopped = False
        self._forget_all = False
        self._last = None  # (key, PlanResult) of the plan last made
        self._read = {}  # local path -> (signature, _Read)
        self._casa = {}  # CASA image -> (signature, (its ImageFacts or None, where it is from))
        self._casa_planes = {}  # CASA image -> (signature, its Planes)
        self._server_read = {}  # server path -> _Read (an empty one for a failed read, too)
        self._lists = {}  # (folder, pattern) on the server -> (paths, error)
        self._around = None  # the companions.Around of an image that a composite is made of
        self._pool = None  # for CASA images, started when there are any
        self._thread = threading.Thread(target=self._run, name="video-frame-plan", daemon=True)
        self._thread.start()

    def request(self, request_id, spec):
        """Plan for the preview (``planned`` gives the result); replaces a
        request not finished yet."""
        with self._condition:
            self._wanted = _Job(spec, request_id)
            self._condition.notify()

    def plan_now(self, spec):
        """Plan for someone who waits for it: a Future of the PlanResult, which
        cancel() abandons. It raises Cancelled if the planner stops first."""
        future = Future()
        with self._condition:
            if self._stopped:
                future.set_exception(Cancelled())
            else:
                self._urgent.append(_Job(spec, future=future))
                self._condition.notify()
        return future

    def forget(self):
        """Read everything again next time (new files, "Read again")."""
        with self._condition:
            self._forget_all = True

    def stop(self):
        with self._condition:
            self._stopped = True
            jobs = list(self._urgent) + [self._working]
            self._urgent.clear()
            self._condition.notify()
        # Now, not when the thread gets to it: it may be in a slow read
        for job in jobs:
            if job is not None and job.future is not None:
                self._settle(job.future, exception=Cancelled())
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)

    def _run(self):
        while True:
            with self._condition:
                while not (self._stopped or self._wanted or self._urgent):
                    self._condition.wait()
                if self._stopped:
                    return
                if self._urgent:
                    job = self._urgent.popleft()
                else:
                    job, self._wanted = self._wanted, None
                self._working = job
                if self._forget_all:
                    self._forget_all = False
                    self._last = None
                    self._read.clear()
                    self._casa.clear()
                    self._casa_planes.clear()
                    self._server_read.clear()
                    self._lists.clear()
                    self._around = None
            try:
                result = self._plan(job)
            except _Superseded:
                continue
            except Exception as e:
                logger.error(f"Could not work out the frames: {e}")
                if job.future is not None:
                    self._settle(job.future, exception=e)
                    continue
                result = PlanResult(problem=("Could not read the images", f"Could not read the images\n{reason_of(e)}"))
            if job.future is not None:
                self._settle(job.future, result=result)
            elif not self._stopped:
                self.planned.emit(job.request_id, result)

    @staticmethod
    def _settle(future, result=None, exception=None):
        try:
            if exception is not None:
                future.set_exception(exception)
            else:
                future.set_result(result)
        except InvalidStateError:
            pass  # cancelled meanwhile

    def _superseded(self, job):
        if self._stopped:
            return True
        return job.future.cancelled() if job.future is not None else self._wanted is not None

    def _check(self, job):
        if self._superseded(job):
            raise _Superseded()

    def _say(self, job, text, done=0, total=0, at_once=False):
        if job.request_id is not None and (at_once or time.monotonic() - job.begun >= QUIET_S):
            self.status.emit(job.request_id, text, done, total)

    def _plan(self, job):
        spec = job.spec
        # A file added or removed shows in its folder's time, so one stat a
        # folder tells that the plan still holds. ("Read again" reads all
        # anew, for images changed in place.)
        key = repr(
            (
                spec._replace(excluded=sorted(spec.excluded), remote=id(spec.remote)),
                self._folder_times(spec),
            )
        )
        if self._last is not None and self._last[0] == key and self._composite_stands(spec):
            return self._last[1]
        result = self._work_out(job)
        self._check(job)
        self._last = (key, result)
        return result

    def _folder_times(self, spec):
        if spec.remote is not None:
            return None
        paths = [spec.single_path] if spec.single else [spec.folder]
        paths += [cube_of(spec.difference_base)[0]] if spec.difference_base else []
        paths += [layer.get("series_dir", "") for layer in spec.layers if layer.get("source") == "series"]
        if spec.composite:  # (where its layers are at other times, too, is known to _around)
            images = (*spec.composite["layers"], *spec.composite["pictures"])
            paths += sorted({os.path.dirname(image["path"]) for image in images if image["path"]})
        return [_signature(path) for path in paths]

    def _composite_stands(self, spec):
        """Whether no image came to the folders of its composite, or went."""
        return not spec.composite or self._around is None or self._around.up_to_date()

    def _work_out(self, job):
        spec = job.spec
        result = PlanResult()
        if spec.single:
            path = spec.single_path
            on_disk = spec.remote.is_image if spec.remote is not None else is_image
            if spec.remote is not None:
                self._say(job, f"Checking the image on {spec.remote.label}…", at_once=True)
            if not path or not on_disk(path):
                result.problem = ("No image", "Choose the image that is in every frame")
                return result
            image_files, is_series = [path], False
        else:
            image_files, others, problem = self._input_files(job)
            if problem:
                result.problem = result.input_problem = problem
                return result
            is_series = True
            result.input_files, result.others = image_files, others
            if spec.remote is None:
                result.casa = sum(is_casa_image(f) for f in image_files)
            result.out_of_order = _goes_back(self._times_of(job, image_files))

        image_files = self._planes_of(job, image_files, result)
        self._look_at_images(job, image_files, result)

        scanned = []
        for layer in spec.layers:
            layer = dict(layer)
            if layer.get("source") == "series":
                folder = layer.get("series_dir", "")
                pattern = layer.get("series_pattern") or "*.fits"
                if spec.remote is not None:
                    found, error = self._server_list(job, folder, pattern)
                    if error:
                        result.problem = ("Could not read the folder", error)
                        return result
                    layer["series_files"] = self._sorted_by_time(job, found)
                else:
                    path = os.path.join(glob.escape(folder), pattern)
                    layer["series_files"] = self._sorted_by_time(job, glob.glob(path))
                if layer.get("enabled", True) and not layer["series_files"]:
                    path = posixpath.join(folder, pattern)
                    result.problem = ("No contour files", f"No files match {path}")
                    return result
            scanned.append(layer)

        # The files that frames follow, for a time without a date
        driver = image_files if is_series else next(
            (l["series_files"] for l in scanned if l.get("enabled", True) and l.get("series_files")),
            image_files,
        )
        try:
            start, end = self._time_range(job, driver)
        except ValueError as e:
            result.problem = ("Invalid time", str(e))
            return result

        plan = frame_plan(
            image_files,
            is_series,
            scanned,
            start,
            end,
            spec.every,
            times_of=lambda paths: self._times_of(job, paths),
        )
        if not plan["image_files"]:
            span = span_text(self._times_of(job, driver))
            result.problem = ("No frames", "No image was taken in these times" + (f": they are from {span}" if span else ""))
            return result
        if spec.composite:
            plan["composite_files"], plan["composite_gaps"] = self._composites_of(job, plan["image_files"])
        result.plan = plan

        keep = [i for i, f in enumerate(plan["driver_files"]) if f not in spec.excluded]
        if not keep:
            result.problem = ("No frames", "Every image is left out: tick some under Leave out images")
            return result
        layers = []
        for layer in plan["layers"]:
            layer = dict(layer)
            if "frame_files" in layer:
                layer["frame_files"] = [layer["frame_files"][i] for i in keep]
            layer.pop("series_files", None)  # not needed by the frames
            layers.append(layer)
        updates = {
            "difference": spec.difference,
            "contour_layers": layers,
            "frame_times": [plan["times"][i] for i in keep],
        }
        for given in ("composite_files", "composite_gaps"):
            if given in plan:
                updates[given] = [plan[given][i] for i in keep]
        files = [plan["image_files"][i] for i in keep]
        if is_series and len(files) < len(image_files) and spec.remote is None:
            updates["beside_files"] = _beside(image_files, set(files), spec.excluded)
        try:
            files, options = self._compared(job, files, updates, keep, result)
        except NoDifference as e:
            result.problem = ("No frames", str(e))
            result.apart = dict.fromkeys(keep, "none before it" if spec.difference == "running" else "without a base")
            return result
        result.problem = self._why_not_shown(spec, result.facts, image_files)
        if result.problem:
            return result
        result.files = files
        result.updates = options
        return result

    def _compared(self, job, files, updates, places, result):
        """apply_difference to the frames ``files``, which are at ``places``
        in the plan: those that are none of a difference are ``apart`` in
        ``result``. Raises NoDifference."""
        spec = job.spec
        if spec.difference == "none":
            return files, updates
        is_there = is_image if spec.remote is None else spec.remote.is_image
        if spec.difference_base and not is_there(spec.difference_base):
            raise NoDifference(f"There is no image {file_name(spec.difference_base)}: choose another base under Difference")
        times = updates["frame_times"]
        if spec.remote is None:
            frames = frames_of(files, times, lambda: self._superseded(job))
            self._check(job)
        else:
            frames = [
                (self._server_read[path].frame or Frame(path))._replace(time=when) for path, when in zip(files, times)
            ]
        updates.update({name: getattr(spec, name) for name in PlanSpec._fields if name.startswith("difference_")})
        others = others_of(files, {**updates, "stokes": spec.stokes}, frames)
        subtracted = set(others)
        for place, path, other in zip(places, files, others):
            if not other:
                running = "only subtracted" if path in subtracted else "none before it"
                result.apart[place] = running if spec.difference == "running" else "the base"
        return apply_difference(files, updates, others)

    def _planes_of(self, job, paths, result):
        """The images ``paths`` with planes in the place of cubes, each an
        image of its own (planes.plane_path): of a cube found alone all of
        them (of one in time those of the channel shown), of each of several,
        and of the single image, that shown in the main window, if it has as
        many. (Of a server's cubes, and under a composite, it is the first.)"""
        spec, cubes = job.spec, self._cubes_among(job, paths)
        if spec.remote is not None and cubes:
            result.planes = "of cubes on a server the first plane is shown"
        if spec.remote is not None or spec.composite or not cubes:
            return paths
        frames, (shown, of_planes) = [], spec.plane
        for path in paths:
            planes = cubes.get(path)
            if planes is None:
                frames.append(path)
                continue
            plane = shown if of_planes == len(planes) else 0
            each, read = [plane], self._read[path][1]._replace(planes=Planes())
            if len(paths) == 1 and not spec.single:
                each, _ = planes.series_of(plane)
                of = zip(planes.axes, planes.place(plane))
                others = [axis.text(at) for axis, at in of if planes.in_time and axis.epoch is None]
                kind = "time" if planes.in_time else planes.kind.lower()
                words = f"{' at '.join([f'its {len(each):,} {kind}s', *filter(None, others)])} are the frames"
            else:
                words = f"{planes[plane].label} of each".replace(planes.kind, planes.kind.lower())
            for number in each:
                name, held = plane_path(path, number, planes.kind), planes[number]
                source = held.value if held.frequency else read.source
                self._read[name] = _signature(name), read._replace(when=held.time or read.when, source=source)
                frames.append(name)
            result.planes = result.planes or words
        return frames

    def _cubes_among(self, job, paths):
        """{path: its Planes} of the cubes among the images ``paths``."""
        self._times_of(job, paths)  # (reads the headers not read yet)
        if job.spec.remote is not None:
            planes = {path: self._server_read[path].planes for path in paths}
        else:
            planes = {path: self._read[path][1].planes for path in paths}
            # (a CASA image is to be opened for it: where the first is no cube, no other is)
            casa = [path for path in paths if is_casa_image(path)]
            for some in (casa[:1], casa[1:]):
                planes.update(self._planes_of_casa(job, some))
                if not some or len(planes[some[0]]) < 2:
                    break
        return {path: held for path, held in planes.items() if len(held) > 1}

    def _planes_of_casa(self, job, paths):
        """{path: its Planes} of the CASA images ``paths``."""
        signatures = {path: _signature(path) for path in paths}

        def keep(path, planes):
            self._casa_planes[path] = signatures[path], planes

        todo = [path for path in paths if self._casa_planes.get(path, ("not read",))[0] != signatures[path]]
        for path in self._in_worker(job, _planes_of_casa, todo, keep) if todo else []:
            keep(path, Planes())
        return {path: self._casa_planes[path][1] for path in paths}

    def _composites_of(self, job, paths):
        """For each of the images ``paths``: the files of the composite at its
        time (as Composite.with_files takes them), and how many seconds after it
        each was seen (None where there is none, or it does not say)."""
        spec, composite = job.spec, from_saved(job.spec.composite)
        around, found = self._around, []
        files = HERE if spec.remote is None else _NotFetched(spec.remote)
        if around is not None and (around.folder != spec.composite_folder or not _same_place(around.files, files)):
            around = None

        def stop():
            return self._superseded(job)

        for count, path in enumerate(paths):
            self._say(job, "Looking for the images of each time…", count, len(paths))
            if around is None:
                around = look(path, files, spec.composite_folder, stop)
            else:  # (whether files came is asked once: the first of them)
                around = (count and around.beside(path)) or around.at(path, stop)
            self._check(job)
            self._around = around
            found.append((files_of(composite, around, cancelled=stop), around.own.time))
        self._check(job)
        seen = self._seen_at(files, {path for together, _ in found for path in together if path}, stop)
        gaps = [
            [(seen[path] - when).total_seconds() if path and when and seen[path] else None for path in together]
            for together, when in found
        ]
        self._check(job)
        return [together for together, _ in found], gaps

    @staticmethod
    def _seen_at(files, paths, stop):
        """{path: when it was seen}, of images of ``files`` and of this computer."""
        there = [path for path in paths if files is not HERE and not os.path.exists(path)]
        here = [path for path in paths if path not in there]
        frames = [*files.frames(there, stop), *HERE.frames(here, stop)] if there else HERE.frames(here, stop)
        return {frame.path: frame.time for frame in frames}

    def _look_at_images(self, job, paths, result):
        """Fill in what kinds of images ``result`` is of (all of ``paths``; of
        CASA images, which take an export each, the first)."""
        self._times_of(job, paths)  # (reads the headers not read yet)
        if job.spec.remote is not None:
            read = self._server_read
        else:
            read = {path: known for path, (_, known) in self._read.items()}
            if is_casa_image(cube_of(paths[0])[0]):
                facts, source = self._facts_of_casa(job, paths[0])
                first = read.get(paths[0]) or _Read()
                read[paths[0]] = first._replace(facts=facts, source=first.source or (source if len(paths) == 1 else ""))
        found = [read.get(path) or _Read() for path in paths]
        result.facts = list(dict.fromkeys(one.facts for one in found if one.facts is not None))
        result.grids = list(dict.fromkeys(one.frame.grid for one in found if one.frame and one.frame.grid))
        result.instrument = found[0].instrument
        result.source = _where_from(one.source for one in found)
        known = [when for when in self._times_of(job, paths) if isinstance(when, datetime)]
        result.span = (min(known), max(known)) if known else ()

    @staticmethod
    def _why_not_shown(spec, facts, paths):
        """(title, message) if none of the images ``paths`` can be shown as
        ``spec`` asks (single ones that can't are reported with their
        frame), or None."""
        checks = [(f"Cannot show {product_words(spec.stokes)}", lambda f: why_no_product(spec.stokes, f.stokes))]
        if spec.coordinates != "native":
            checks.append(("Cannot be converted", lambda f: (
                "has no sky coordinates to convert" if f.coordinates == "other" else ""
            )))
        if spec.unit != "native" and not uses_rms(spec.stokes):
            checks.append((f"Not in {UNITS[spec.unit]}", lambda f: why_no_unit(spec.unit, f.unit)))
        for title, why in checks:
            reasons = [why(one) for one in facts]
            if reasons and all(reasons):
                return title, f"{file_name(paths[0])} {reasons[0]}"
        return None

    def _time_range(self, job, driver):
        """(from, to) as they were typed, for frames following the files
        ``driver``. Raises ValueError with what to type instead."""
        spec, day = job.spec, None
        if any(":" in text and not re.match(r"\s*\d{4}", text) for text in (spec.start, spec.end)):
            day = min((when for when in self._times_of(job, driver) if when), default=None)
        bounds = []
        for text, name, last in ((spec.start, "From", False), (spec.end, "To", True)):
            try:
                bounds.append(parse_time(text, day, last))
            except (ValueError, OverflowError):
                raise ValueError(
                    f"{name}: type a time as 2023-03-10 13:25:00, or 13:25:00 for the day of the first image"
                ) from None
        start, end = bounds
        if start and end and end < start and not re.match(r"\s*\d{4}", spec.end):
            end += timedelta(days=1)  # (past midnight)
        return start, end

    def _input_files(self, job):
        """(files, how many others match, problem): the images of the folder in
        the chosen order, or none and a message saying why."""
        spec = job.spec
        if spec.remote is not None:
            return self._server_input_files(job)
        if not spec.folder:
            return [], 0, ("No folder", "Choose the folder of the images")
        if not os.path.isdir(spec.folder):
            return [], 0, ("Folder not found", f"There is no folder {told_path(spec.folder)}")
        if not spec.pattern.strip():
            return [], 0, ("No files", "Say which files of the folder, for example *.fits or *.image")
        pattern = spec.pattern.strip()
        found = glob.glob(os.path.join(glob.escape(spec.folder), pattern))
        if not found:
            return [], 0, ("No files found", f"No files match {pattern} in {told_path(spec.folder)}")
        files = self._without_spectra(job, [path for path in found if is_image(path)])
        others = len(found) - len(files)
        if not files:
            return [], others, ("No images found", f"No file matching {pattern} is an image (FITS or CASA)")
        return self._in_order(job, files), others, None

    def _without_spectra(self, job, paths):
        """``paths`` without the dynamic spectra among them, which are FITS
        files too: one would be a frame, and as the first set their size."""
        self._times_of(job, paths)  # (reads the headers not read yet; the plan needs them all)
        if job.spec.remote is not None:
            return [path for path in paths if not self._server_read[path].spectrum]
        return [path for path in paths if not self._read[path][1].spectrum]

    def _in_order(self, job, files):
        """``files`` in the order asked for."""
        if job.spec.sort == "date/time":
            # Observation time (header or file name), not file dates
            return self._sorted_by_time(job, files)
        files = sorted(files, key=name_sort_key)
        if job.spec.sort == "extension":
            files.sort(key=lambda path: os.path.splitext(path)[1])
        return files

    def _server_input_files(self, job):
        """_input_files for images on a server."""
        spec = job.spec
        folder, pattern = spec.folder, spec.pattern.strip()
        if not folder:
            return [], 0, ("No folder", "Choose the folder of the images on the server")
        if not pattern:
            return [], 0, ("No files", "Say which files of the folder, for example *.fits or *.image")
        files, error = self._server_list(job, folder, pattern)
        if error:
            return [], 0, ("Could not read the folder", error)
        images = self._without_spectra(job, files)
        if not images:
            return [], len(files), ("No files found", f"No images match {pattern} in {folder} on the server")
        return self._in_order(job, images), len(files) - len(images), None

    def _server_list(self, job, folder, pattern):
        """(the images matching ``pattern`` in server ``folder``, an error or
        None). A failure is kept too, until asked to read again."""
        key = (folder, pattern)
        if key not in self._lists:
            remote = job.spec.remote
            self._say(job, f"Reading {folder} on {remote.label}…", at_once=True)
            try:
                paths = [p for p in remote.glob(folder, pattern) if remote.is_image(p)]
                self._lists[key] = (paths, None)
            except Exception as e:
                self._lists[key] = ([], f"Could not read {folder}\n{reason_of(e)}")
        self._check(job)
        return self._lists[key]

    def _sorted_by_time(self, job, paths):
        times = self._times_of(job, paths)
        by_time = _server_sort_key if job.spec.remote is not None else time_sort_key
        return [p for _, p in sorted(zip((by_time(p, t) for p, t in zip(paths, times)), paths))]

    def _times_of(self, job, paths):
        """Observation time (datetime or None) of each of ``paths``."""
        if job.spec.remote is not None:
            return self._times_on_server(job, paths)
        return self._local_times(job, paths)

    def _times_on_server(self, job, paths):
        remote = job.spec.remote
        todo = [p for p in paths if p not in self._server_read]
        if todo:
            headers = remote.headers(
                todo,
                progress=lambda done, total: self._say(job, "Reading the headers…", done, total),
                cancelled=lambda: self._superseded(job),
            )
            self._check(job)
            for path in todo:
                header = headers.get(path)
                self._server_read[path] = _Read.of(path, header, observation_time(header, path))
        return [self._server_read[p].when for p in paths]

    def _local_times(self, job, paths):
        fits, casa = [], []
        for path in paths:
            signature = _signature(path)
            known = self._read.get(path)
            if known is None or known[0] != signature:
                (casa if is_casa_image(cube_of(path)[0]) else fits).append((path, signature))
        self._check(job)
        for count, (path, signature) in enumerate(fits, 1):
            self._check(job)
            when = file_times([path])[0]
            try:
                header = image_header(path)
            except Exception:
                header = None  # (its frame says why)
            self._read[path] = (signature, _Read.of(path, header, when))
            self._say(job, "Reading the headers…", count, len(fits))
        if casa:
            signatures = dict(casa)

            def keep(path, when):
                self._read[path] = (signatures[path], _Read(when))

            for path in self._in_worker(job, file_times, list(signatures), keep):
                keep(path, observation_time(None, path))
        return [self._read[p][1].when for p in paths]

    def _facts_of_casa(self, job, path):
        signature = _signature(path)
        if self._casa.get(path, ("not read",))[0] != signature:
            self._say(job, f"Reading {file_name(path)} (CASA)…", at_once=True)
            self._casa[path] = signature, (None, "")

            def keep(path, found):
                self._casa[path] = signature, found

            self._in_worker(job, _casa_facts, [path], keep)
        return self._casa[path][1]

    def _in_worker(self, job, fn, paths, keep):
        """``keep(path, fn([path])[0])`` for each of the CASA images ``paths``,
        as a worker process works it out; returns those it failed for."""
        # A worker that died (a crash in casatools, out of memory) takes the
        # pool with it, and what it had not read: those get a new one, once
        failed, lost = self._read_in_worker(job, fn, paths, keep, len(paths))
        if lost:
            more, lost = self._read_in_worker(job, fn, lost, keep, len(paths))
            failed += more
        return failed + lost

    def _read_in_worker(self, job, fn, paths, keep, total):
        """_in_worker for ``paths``, the last of ``total`` images: (those it
        failed for, those a dead worker took with it)."""
        self._check(job)
        if self._pool is None:
            self._pool = process_pool_executor(
                1, preload=["solar_radio_image_viewer.video.creator"]
            )
        futures, failed, lost = {}, [], []
        for path in paths:
            try:
                futures[self._pool.submit(fn, [path])] = path
            except BrokenProcessPool:
                lost.append(path)
        pending, count = set(futures), total - len(paths)
        if total > 1:
            self._say(job, "Reading the CASA images…", count, total, at_once=True)
        try:
            while pending:
                self._check(job)
                done, pending = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in done:
                    path = futures[future]
                    try:
                        keep(path, future.result()[0])
                    except BrokenProcessPool:
                        lost.append(path)
                        continue
                    except Exception as e:
                        logger.warning(f"{file_name(path)}: {e}")
                        failed.append(path)
                    count += 1
                    if total > 1:
                        self._say(job, "Reading the CASA images…", count, total)
        finally:
            for future in pending:
                future.cancel()
            if lost:
                self._pool.shutdown(wait=False, cancel_futures=True)
                self._pool = None
        return failed, lost
