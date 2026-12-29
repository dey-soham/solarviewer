"""
Helioviewer data for the browser: the frames of a load, as records that
carry the archive's true time and the request's geometry, and the plan that
turns a time range and a step into them. Nothing here touches Qt.

All times are naive UTC datetimes. ``x0``/``y0`` are Solar X/Y in
Helioviewer's normalised arcsec, Y positive north (the request URL turns the
sign, as Helioviewer counts y0 southward).
"""

import bisect
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, List, Optional, Tuple

from . import helioviewer_api as hv
from .helioviewer_catalog import Source
from .utils.reasons import why_failed

logger = logging.getLogger(__name__)

PLANNED, LOADING, READY, FAILED = "planned", "loading", "ready", "failed"
HELIOVIEWER = "helioviewer"  # a frame's origin unless another archive's
SHORT_ANSWER = 0.5  # a JPX list under this share of the archive's count is checked and replaced
MOST_CLOSEST = 240  # frames a plan may fill one request at a time, when the JPX list fails it
MOST_SILENT = 3  # of those requests in a row without an answer, and the plan gives up
MOST_WIDTH = 1200  # px, a request's longest side


@dataclass
class View:
    """The geometry of a request: ``width`` by ``height`` pixels at
    ``image_scale`` normalised arcsec per pixel, centred ``x0``, ``y0`` arcsec
    from disk centre (Helioviewer's x0/y0: x east to west, y south to north)."""

    image_scale: float
    x0: float = 0.0
    y0: float = 0.0
    width: int = 1024
    height: int = 1024

    @classmethod
    def of_fov(cls, fov_arcsec: float, width_px: int, x0: float = 0.0, y0: float = 0.0, height_px: Optional[int] = None) -> "View":
        """The view that fits ``fov_arcsec`` across ``width_px`` pixels (at most ``MOST_WIDTH``)."""
        width_px = max(1, min(int(width_px), MOST_WIDTH))
        height_px = width_px if height_px is None else max(1, min(int(height_px), MOST_WIDTH))
        return cls(hv.fov_scale(fov_arcsec, width_px), float(x0), float(y0), width_px, height_px)

    @property
    def fov(self) -> float:
        """The field of view across, normalised arcsec."""
        return self.image_scale * self.width

    def corners(self) -> Tuple[float, float, float, float]:
        """``(x1, y1, x2, y2)`` in normalised arcsec, left-bottom to right-top."""
        half_w, half_h = self.image_scale * self.width / 2, self.image_scale * self.height / 2
        return (self.x0 - half_w, self.y0 - half_h, self.x0 + half_w, self.y0 + half_h)


@dataclass
class Frame:
    """One frame of a load. ``wanted`` is the grid time asked for, ``observed``
    the archive's time of the image that answers it: everything shown, named
    or written uses ``observed``. A frame whose image another frame already
    has (a coarse archive under a fine step) names it in ``duplicate_of`` and
    is not downloaded again. ``image_id`` is looked up only when needed.
    ``origin`` is ``HELIOVIEWER`` unless the frame is another archive's
    (OVRO-LWA's movie), whose geometry is not known: then there is no
    request URL, no Helioviewer link and no archive image behind it. One found
    in the cache, without a list of the archive's (``from_cache``), gets its
    ``scale_correction`` when its file is read."""

    index: int
    wanted: datetime
    observed: datetime
    source_id: int
    layers: str  # "[10,1,100]"
    image_scale: float  # normalised arcsec per pixel
    x0: float = 0.0
    y0: float = 0.0  # Solar Y of the centre, north positive
    width: int = 1024
    height: int = 1024
    scale_correction: float = 1.0  # true arcsec = normalised × this
    image_id: Optional[int] = None
    state: str = PLANNED  # planned, loading, ready, failed
    duplicate_of: Optional[int] = None  # index of the frame with the same image
    error: str = ""
    path: Optional[str] = None  # the PNG on disk, once downloaded
    pixmap: Any = None  # a QPixmap, made on the GUI thread, once ready
    origin: str = HELIOVIEWER
    from_cache: bool = False

    @property
    def from_helioviewer(self) -> bool:
        return self.origin == HELIOVIEWER

    @property
    def url(self) -> str:
        return hv.screenshot_url(self.layers, self.observed, self.image_scale, self.x0, self.y0, self.width, self.height)

    @property
    def offset(self) -> float:
        """``observed - wanted`` in seconds: how far the archive's image is from the time asked for."""
        return (self.observed - self.wanted).total_seconds()

    @property
    def fov(self) -> float:
        return self.image_scale * self.width

    @property
    def link(self) -> str:
        """The same view on helioviewer.org."""
        return hv.helioviewer_link(self.observed, self.image_scale, self.layers, self.x0, self.y0)

    def provenance(self) -> dict:
        """What a sidecar records of the frame (its times and origin only
        when it is not Helioviewer's: the rest would be made up)."""
        if not self.from_helioviewer:
            return {
                "requested": self.wanted.strftime(hv.HEADER_TIME) + "Z",
                "observed": self.observed.strftime(hv.HEADER_TIME) + "Z",
                "origin": self.origin,
                "layers": self.layers,
            }
        return {
            "requested": self.wanted.strftime(hv.HEADER_TIME) + "Z",
            "observed": self.observed.strftime(hv.HEADER_TIME) + "Z",
            "image_id": self.image_id,
            "source_id": self.source_id,
            "layers": self.layers,
            "image_scale": self.image_scale,
            "x0": self.x0,
            "y0": self.y0,
            "width": self.width,
            "height": self.height,
            "scale_correction": self.scale_correction,
            "url": self.url,
            "helioviewer_link": self.link,
        }


@dataclass
class Plan:
    """The frames of a load, before any is downloaded."""

    source: Source
    start: datetime
    end: datetime
    step_s: Optional[int]  # None: every image the archive has
    view: View
    frames: List[Frame] = field(default_factory=list)
    message: str = ""  # Helioviewer's note (it thinned the list), or why the plan fell back
    by_closest: bool = False  # filled one request at a time, not from the JPX list
    scale_correction: float = 1.0
    closest: Optional[hv.Closest] = None  # the first frame's archive record
    nearest_outside: Optional[datetime] = None  # the nearest image left out for lying outside the range

    @property
    def downloads(self) -> List[Frame]:
        """The frames that need their own download: duplicates are left out."""
        return [frame for frame in self.frames if frame.duplicate_of is None]

    def order(self, at: Optional[datetime] = None) -> List[Frame]:
        """The downloads, nearest to ``at`` first (the first frame if None)."""
        frames = self.downloads
        if at is None or not frames:
            return frames
        return sorted(frames, key=lambda frame: (abs((frame.observed - at).total_seconds()), frame.index))

    def nearest(self, when: datetime) -> Optional[Frame]:
        """The frame observed nearest ``when``."""
        if not self.frames:
            return None
        return min(self.frames, key=lambda frame: abs((frame.observed - when).total_seconds()))


def grid(start: datetime, end: datetime, step_s: int) -> List[datetime]:
    """The times asked for: ``start``, every ``step_s``, up to ``end``."""
    step_s = max(1, int(step_s))
    count = int((end - start).total_seconds() // step_s) + 1
    return [start + timedelta(seconds=i * step_s) for i in range(max(0, count))]


def nearest_time(times: List[datetime], when: datetime) -> datetime:
    """The entry of the sorted ``times`` nearest ``when``."""
    place = bisect.bisect_left(times, when)
    choices = [times[i] for i in (place - 1, place) if 0 <= i < len(times)]
    return min(choices, key=lambda t: abs((t - when).total_seconds()))


def frame_before(frames: List[Frame], index: int, usable: Callable[[Frame], bool]) -> Optional[int]:
    """What a running difference subtracts from frame ``index``: the last
    ``usable`` frame before it with another image, None when there is none.
    (A step finer than the archive repeats an image, and the difference of an
    image from itself is blank.)"""
    own = frames[index].observed
    for earlier in range(index - 1, -1, -1):
        if frames[earlier].observed != own and usable(frames[earlier]):
            return earlier
    return None


def _frames_of(times: List[Tuple[datetime, datetime, Optional[int]]], source: Source, view: View) -> List[Frame]:
    """Frames of ``(wanted, observed, image_id)`` rows, repeats marked."""
    frames = []
    first_of: dict = {}
    for index, (wanted, observed, image_id) in enumerate(times):
        key = image_id if image_id is not None else observed
        frames.append(
            Frame(
                index=index,
                wanted=wanted,
                observed=observed,
                source_id=source.source_id,
                layers=source.layer,
                image_scale=view.image_scale,
                x0=view.x0,
                y0=view.y0,
                width=view.width,
                height=view.height,
                image_id=image_id,
                duplicate_of=first_of.get(key),
            )
        )
        first_of.setdefault(key, index)
    return frames


def jpx_cadence(source: Source, start: datetime, end: datetime, step_s: Optional[int]) -> int:
    """The cadence to ask the JPX list at: the archive's own, unless that would
    pass the server's 1000 frames and the step is coarser."""
    span = (end - start).total_seconds()
    cadence = max(1, int(source.cadence))
    if span / cadence > hv.MOST_JPX_FRAMES and step_s and step_s > cadence:
        return int(step_s)
    return cadence


def plan_frames(
    source: Source,
    start: datetime,
    end: datetime,
    step_s: Optional[int],
    view: View,
    check: Optional[Callable[[], None]] = None,
) -> Plan:
    """The frames of ``source`` between ``start`` and ``end``, one request for
    their times. ``step_s`` None ("every image") keeps every archive image;
    a step picks the archive image nearest each grid time (the list is asked
    a step wider than the range, so the end slots have a nearest too) and
    marks the repeats, so a coarse archive under a fine step is downloaded
    once. One
    ``closest()`` on the first frame gives the load its ``scale_correction``.
    When the JPX list fails, or holds under half the images the archive
    counts, the frames are found one request at a time instead (at most
    ``MOST_CLOSEST`` of them). ``check`` is called between requests, to stop.

    When Helioviewer cannot be asked at all the error is raised: a plan
    without frames always means that the archive has none in the range."""
    if end <= start:
        raise ValueError("The end must be after the start")
    plan = Plan(source=source, start=start, end=end, step_s=step_s, view=view)
    times: List[datetime] = []
    message = ""
    problem: Optional[Exception] = None
    # With a step the list is asked a little wider than the grid, so that the
    # first and last slots can take an archive image just outside the range
    # when that is the nearest; every image keeps to the range itself
    pad = timedelta(seconds=max(int(step_s), int(source.cadence))) if step_s else timedelta()
    lo, hi = start - pad, end + pad
    try:
        times, message = hv.frame_times(source.source_id, lo, hi, jpx_cadence(source, lo, hi, step_s))
    except Exception as e:
        logger.warning("No frame list from Helioviewer for %s: %s", source.name, why_failed(e))
        if hv.no_way_there(e):
            raise
        problem = e  # (the list alone may be what fails: the frames can be asked for one by one)
    if check:
        check()
    plan.message = message
    if not times or _short(times, message, source, lo, hi, step_s):
        slots = grid(start, end, step_s) if step_s else grid(start, end, source.cadence)
        if len(slots) <= MOST_CLOSEST:
            logger.info("JPX list for %s has %d frames; asking frame by frame", source.name, len(times))
            try:
                return _plan_by_closest(plan, slots, check, problem)
            except (OSError, hv.HelioviewerError):  # (what requests raises is an OSError)
                if not times:
                    raise
                plan.message = message or "Helioviewer's list of images is incomplete"
        if problem is not None:
            raise problem  # too many to ask for one by one
        if not times:
            # None in the range, it says: the images nearest its ends say where they are
            _plan_by_closest(plan, [slots[0], slots[-1]], check)
            if plan.frames:
                raise hv.HelioviewerError("Helioviewer listed no images, though it has some in this range")
            return plan
    if step_s:
        rows = [(wanted, nearest_time(times, wanted), None) for wanted in grid(start, end, step_s)]
        rows = _in_range(plan, rows, source.cadence)
    else:
        rows = _in_range(plan, [(observed, observed, None) for observed in times], 0)
    plan.frames = _frames_of(rows, source, view)
    _fill_geometry(plan, check)
    return plan


def _in_range(plan: Plan, rows, slack_s) -> list:
    """The ``(wanted, observed, image_id)`` rows whose image was observed in
    the plan's range. ``slack_s`` is allowed over each end: the image nearest
    a slot at the edge may sit just outside it. An image further out is the
    archive having nothing there, and is left out; the plan keeps the time of
    the nearest one (``nearest_outside``)."""
    slack = timedelta(seconds=max(0, int(slack_s)))
    lo, hi = plan.start - slack, plan.end + slack
    kept = [row for row in rows if lo <= row[1] <= hi]
    left = [row[1] for row in rows if not lo <= row[1] <= hi]
    if left:
        plan.nearest_outside = min(left, key=lambda t: plan.start - t if t < plan.start else t - plan.end)
    return kept


def _short(times, message, source, start, end, step_s) -> bool:
    """Whether the JPX list looks short: fewer frames than the cadence promises,
    or thinned by the server while the archive counts twice as many."""
    expected = (end - start).total_seconds() / max(1, jpx_cadence(source, start, end, step_s)) + 1
    if len(times) >= hv.MOST_JPX_FRAMES:
        return False  # the server's cap: nothing more to be had
    if not message and len(times) >= SHORT_ANSWER * expected:
        return False
    try:
        counted = len(hv.data_coverage(source.source_id, start, end))
    except Exception as e:
        logger.info("No coverage count for %s: %s", source.name, e)
        return False
    return counted > 0 and len(times) < SHORT_ANSWER * counted


def _plan_by_closest(plan: Plan, slots: List[datetime], check, problem: Optional[Exception] = None) -> Plan:
    """Frames one ``getClosestImage`` at a time, repeats of an id marked. The
    plan's message is Helioviewer's note on the list this replaces, if any.
    ``problem`` is why there was no list, if it failed: then one request more
    without an answer, and otherwise ``MOST_SILENT`` in a row, raise."""
    rows = []
    records = {}
    left = list(slots)
    found: Optional[hv.Closest] = None  # the last answer
    silent = missed = 0
    patience = MOST_SILENT if problem is None else 1
    while left:
        wanted = left.pop(0)
        if found is not None and wanted <= found.date:
            # The image nearest an earlier slot: none lies between that slot and it
            rows.append((wanted, found.date, found.id))
            continue
        if check:
            check()
        try:
            answer = hv.closest(plan.source.source_id, wanted)
        except hv.NoImage as e:
            logger.info("%s", e)
            break  # (it has none at all: every slot would hear the same)
        except Exception as e:
            logger.warning("No answer near %s for %s: %s", wanted, plan.source.name, why_failed(e))
            silent += 1
            missed += 1
            if silent >= patience:
                raise
            continue
        silent, patience = 0, MOST_SILENT
        if answer.date is None:
            continue
        found = answer
        records.setdefault(found.date, found)
        rows.append((wanted, found.date, found.id))
        if len(rows) == 1 and wanted - found.date > plan.end - wanted + timedelta(seconds=plan.source.cadence):
            # The nearest image is further before the range than the range is
            # long: it is empty, and only the image nearest its end is left to ask for
            left = left[-1:]
    # The archive's nearest image may be hours or weeks from an empty range
    rows = _in_range(plan, rows, plan.source.cadence)
    first: Optional[hv.Closest] = records[rows[0][1]] if rows else None
    plan.frames = _frames_of(rows, plan.source, plan.view)
    plan.by_closest = True
    notes = [plan.message] if plan.message else []
    if problem is not None:
        notes.append(f"Helioviewer gave no list of images: {why_failed(problem)}")
    if missed:
        notes.append(f"Helioviewer did not answer for {missed:,} of {len(slots):,} times")
    plan.message = " · ".join(notes)
    if first is not None:
        plan.closest = first
        plan.scale_correction = first.scale_correction
        for frame in plan.frames:
            frame.scale_correction = first.scale_correction
    return plan


def _fill_geometry(plan: Plan, check):
    """One ``closest()`` on the first frame: its id and the load's scale
    correction. When it does not answer, the Earth's distance from the Sun
    gives the correction for an observer near the Earth (to 1%); for one far
    from it nothing does, and the plan says so."""
    if not plan.frames:
        return
    if check:
        check()
    first = plan.frames[0]
    try:
        plan.closest = found = hv.closest(plan.source.source_id, first.observed)
        plan.scale_correction = found.scale_correction
        if found.id is not None and found.date == first.observed:
            first.image_id = found.id
    except Exception as e:
        logger.warning("No archive record for the first frame of %s: %s", plan.source.name, why_failed(e))
        if plan.source.near_earth:
            plan.scale_correction = hv.earth_correction(first.observed)
        else:
            note = f"Helioviewer did not say how far {plan.source.observatory_name} was from the Sun: arcsec are as seen from 1 AU"
            plan.message = f"{plan.message} · {note}" if plan.message else note
    for frame in plan.frames:
        frame.scale_correction = plan.scale_correction
