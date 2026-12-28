"""
Images of the Sun: what SDO, SOHO, STEREO and others saw at a time, from
Helioviewer's archive (or OVRO-LWA's daily movie), with the radio image that is
open in the viewer drawn over it.

The window is a companion to that image: it opens at its time with the nearest
image of the instrument used last, says how far the two are apart, and puts the
picture under the radio image, beside it, or into a file. Only that one image
is fetched; the ones before and after it are when they are stepped to, and
those of a whole range when a movie is asked for ("Make a movie"), which has a
strip of its own under the picture. Without an image in the viewer it asks for
a day and an instrument first.

It belongs to the SolarViewer main window, not to the image it was opened
from: closing that one's tab, or the Solar activity window it was opened from,
leaves it open. Every time shown is the archive's own observed time, never the
time asked for. What is chosen acts at once.

``open_helioviewer`` is the one way in; ``Target`` is what an opener knows.
All times are naive UTC datetimes.
"""

import dataclasses
import logging
import math
import re
import threading
import weakref
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import partial
from time import monotonic
from typing import List, Optional, Tuple

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QRectF, QSettings, QThread, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QKeySequence, QPixmap
from PyQt5.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QShortcut,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import helioviewer_api as hv
from . import helioviewer_catalog as catalog
from . import helioviewer_lwa as lwa
from . import helioviewer_radio as radio
from . import helioviewer_use as use
from . import helioviewer_view as hvw
from .helioviewer_column import (
    AS_IMAGE,
    CUSTOM,
    DIFFERENCES,
    DRAW,
    DRAWN,
    ROUND_REGION,
    SPANS,
    STEPS,
    PictureColumn,
)
from .helioviewer_data import FAILED, LOADING, MOST_WIDTH, PLANNED, READY, Frame, Plan, View, frame_before, plan_frames
from .helioviewer_export import ON_ITS_WAY, HelioviewerExportMixin, difference_image
from .helioviewer_list import FOOT, InstrumentList, cadence_text
from .helioviewer_loader import FrameLoader, memory_note
from .helioviewer_start import StartPage
from .helioviewer_strip import MovieStrip
from .helioviewer_timeline import YOUR_IMAGE, EventsFetch, HelioAxis, offset_text
from .noaa_events import cache as noaa_cache
from .ui.activity import begin_activity
from .ui.app import SETTINGS
from .ui.busy import is_busy
from .ui.controls import SplitButton
from .ui.date_picker import attach_date_picker
from .ui.icons import set_icon
from .ui.messages import notice_of, toast
from .ui.styles import CONTROL_HEIGHT, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, set_hand_cursor, set_tone, theme_manager
from .ui.widgets import link_button, vrule, with_widest_digits
from .ui.work_window import ViewWindow
from .utils.saved_settings import saved

logger = logging.getLogger(__name__)

TITLE = "Images of the Sun (Helioviewer)"
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
MOST_RANGE = timedelta(hours=HelioAxis.MAX_SPAN)  # the longest range: what the time band can show
ONE_SPAN = timedelta(hours=1)  # each side of the time: how far around it one image is looked for, and stepped from

DIFF_MODES = tuple(mode for mode, _name, _said in DIFFERENCES)
SOON_MS = 200  # an instrument passed on the way to another is not asked for
LOOK_MS = 100  # from a change in the main window to looking at its image: several often come at once
DIFF_CACHE = 48  # difference pixmaps kept, by (frame, mode, base)
PNG_BYTES_PER_PIXEL = 1.2  # about what a screenshot takes on the wire
WIDTH_STEP = 100  # px between the widths frames are asked at
FAR_S = 3600  # an image this far from the time asked for is said to be far
SAME_TIME_S = 1  # an image this near is at the time
SAME_SPAN_S = 60  # an image this near the middle of a range leaves it where it is
SAME_SUN = timedelta(hours=12)  # the radio image is not drawn on a picture further from it: the Sun has turned
DEFAULT_INSTRUMENT = "AIA 171"
NARROW = 1080  # px wide: a window under that has a short line under the picture
MAKE_A_MOVIE = "Make a movie"
PICTURE_LEAST = 380, 240  # px, the least width and height of the picture: its labels still have room
MESSAGE_WIDTH = 420  # px, the widest line of a message in the picture's place
LINK_TIPS = {"Try again": "Ask again for what did not come", "Load the rest": "Download the images that are not in yet"}
KEY = "helioviewer/browser/{}"
LWA_ORIGIN = "ovro-lwa"  # Frame.origin of the movie's frames: no Helioviewer geometry, link or archive image

# Why a control is off for them
NO_PICTURE = "There is no picture yet"
NO_DIFFERENCE = (
    "Not for OVRO-LWA: its frames switch between original and refraction corrected images, "
    "so a difference would show the switch, not the Sun"
)
NO_REGION = "Not for OVRO-LWA: its frames come whole, with no coordinates to pick a region by"

# Threads that outlive the window (a request cannot be interrupted), kept until they end
_active_threads: List[QThread] = []
# The browsers open (one without a SolarViewer window has nothing else to hold
# it), each with when it opened, from what and on what
_open_windows = {}
DOUBLE_CLICK_S = 1  # two askings this close are one


def _park(thread):
    """Keep ``thread`` until it ends by itself."""
    _active_threads[:] = [t for t in _active_threads if t.isRunning()]
    if thread is not None and thread.isRunning():
        _active_threads.append(thread)


# ---------------------------------------------------------------- times


def parse_field(text, day: Optional[datetime] = None) -> Optional[datetime]:
    """``2024-05-14 16:15:00`` (seconds and the time optional) as a datetime,
    also as a header or a message has it to copy (``2024-05-14T16:15:00.352Z``,
    ``2024-05-14 16:15 UTC``); a time alone (``16:15``) is of the ``day``, if
    one is given; or None."""
    text = re.sub(r"\s*(UTC?|Z)$", "", (text or "").strip())
    text = re.sub(r"(?<=:\d\d)\.\d*$", "", re.sub(r"(?<=\d)T(?=\d)", " ", text))
    if day is not None and re.fullmatch(r"\d\d?:\d\d(:\d\d)?", text):
        text = f"{day:%Y-%m-%d} {text}"
    for fmt in (TIME_FORMAT, "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def span_text(start: datetime, end: datetime) -> str:
    """``16:00–16:30 UTC``, with the dates when the range crosses midnight."""
    if start.date() == end.date():
        return f"{start:%H:%M}–{end:%H:%M} UTC"
    return f"{start:%Y-%m-%d %H:%M} – {end:%Y-%m-%d %H:%M} UTC"


def typical_gap(times: List[datetime]) -> Optional[float]:
    """The usual seconds between the sorted ``times`` (their median gap)."""
    gaps = sorted((b - a).total_seconds() for a, b in zip(times, times[1:]) if b > a)
    if not gaps:
        return None
    return gaps[len(gaps) // 2]


def megabytes(count: int, width: int, height: int) -> str:
    """``60 MB``: about what ``count`` screenshots of the size take to download."""
    mb = count * width * height * PNG_BYTES_PER_PIXEL / 1e6
    if mb >= 1000:
        return f"{mb / 1000:.1f} GB"
    return f"{mb:.0f} MB" if mb >= 10 else f"{mb:.1f} MB"


def plan_summary(name: str, plan: Plan, budget: Optional[int] = None) -> str:
    """``AIA 171 · 16:00–16:30 UTC · 50 images at 36 s · 60 MB``, with what
    Helioviewer said of the list and what will not fit in ``budget`` bytes of
    memory (the loader's)."""
    downloads = plan.downloads
    parts = [name, span_text(plan.start, plan.end)]
    count = len(downloads)
    if not count:
        parts.append("no images")
        return " · ".join(parts)
    images = f"{count:,} image" + ("s" if count != 1 else "")
    gap = typical_gap([frame.observed for frame in downloads])
    if gap:
        images += f" at {cadence_text(gap)}"
    repeats = len(plan.frames) - count
    if repeats:
        images += f", and {repeats:,} repeat{'s' if repeats > 1 else ''}"
    parts.append(images)
    parts.append(megabytes(count, plan.view.width, plan.view.height))
    if plan.message:
        if len(plan.frames) >= hv.MOST_JPX_FRAMES and gap:
            parts.append(f"Helioviewer gives at most {hv.MOST_JPX_FRAMES} images: one every {cadence_text(gap)}")
        else:
            parts.append(plan.message)
    note = memory_note(plan) if budget is None else memory_note(plan, budget)
    if note:
        parts.append(note)
    return " · ".join(parts)


def middle(start: datetime, end: datetime) -> datetime:
    """The time halfway from ``start`` to ``end``, to the second."""
    return (start + (end - start) / 2).replace(microsecond=0)


def outside_note(start: datetime, end: datetime, nearest: Optional[datetime]) -> str:
    """``The nearest image is 35 d earlier, at 2024-04-09 16:15 UTC``: where
    the archive's nearest image is when it lies outside the range, else ""."""
    if nearest is None or start <= nearest <= end:
        return ""
    offset = (nearest - start).total_seconds() if nearest < start else (nearest - end).total_seconds()
    return f"The nearest image is {offset_text(abs(offset))[1:]} {'earlier' if offset < 0 else 'later'}, at {nearest:%Y-%m-%d %H:%M} UTC"


def range_problem(start: datetime, end: datetime) -> str:
    """Why ``start`` to ``end`` cannot be loaded, or ""."""
    if end <= start:
        return "The end must be after the start"
    if end - start > MOST_RANGE:
        hours = (end - start).total_seconds() / 3600
        # (up to a tenth of an hour: rounded, a range just too long would read as one that is not)
        length = f"{math.ceil(hours * 10) / 10:g} h" if hours < 72 else f"{hours / 24:.0f} d"
        return f"A range can be {MOST_RANGE.total_seconds() / 3600:g} h at most: this one is {length}"
    return ""


def apart(offset: float, what: str) -> str:
    """How far an image is from ``what`` ("your image"), ``offset`` seconds:
    "3 s earlier than your image", "At the time of your image"."""
    if abs(offset) < SAME_TIME_S:
        return f"At the time of {what}"
    return f"{offset_text(abs(offset))[1:]} {'earlier' if offset < 0 else 'later'} than {what}"


# ---------------------------------------------------------------- the opener


@dataclass
class Target:
    """What an opener knows: the time to centre on, the seconds each side
    (or the range itself, ``start`` to ``end``), the radio image's field
    ``(x1, y1, x2, y2)`` in true arcsec, its mark on the band ``(label,
    time)``, the entry to select, and an OVRO-LWA day whose movie loads at
    once."""

    at: Optional[datetime] = None
    span: Optional[int] = None
    fov: Optional[Tuple[float, float, float, float]] = None
    mark: Optional[Tuple[str, datetime]] = None
    instrument: Optional[str] = None
    movie_day: Optional[date] = None
    mark_tip: str = ""
    start: Optional[datetime] = None
    end: Optional[datetime] = None


def open_helioviewer(opener=None, at=None, span=None, fov=None, mark=None, instrument=None, movie_day=None, mark_tip="", start=None, end=None):
    """Open the browser from ``opener`` (an image pane, the main window, Solar
    activity) on ``at`` (a naive UTC datetime), ``span`` seconds each side, or
    on the range ``start`` to ``end``, boxing ``fov`` and marking ``mark``;
    with a time or a range the images load at once. Returns the window, shown;
    it stays open when the opener closes, and frees its frames when closed. A
    double click on the opener's button opens one window, not two."""
    target = Target(at=at, span=span, fov=fov, mark=mark, instrument=instrument, movie_day=movie_day, mark_tip=mark_tip, start=start, end=end)
    for browser, (when, was, asked) in _open_windows.items():
        if monotonic() - when < DOUBLE_CLICK_S and asked == target and was() is opener:
            return browser
    browser = HelioviewerBrowser(opener, dataclasses.replace(target))
    browser.setAttribute(Qt.WA_DeleteOnClose)
    browser.show()
    _open_windows[browser] = (monotonic(), weakref.ref(opener) if opener is not None else lambda: None, target)
    return browser


# ---------------------------------------------------------------- threads


def fetch_sources() -> Tuple[List[catalog.Source], str]:
    """Helioviewer's full list, or the known one with why."""
    try:
        return catalog.catalogue(hv.data_sources()), ""
    except Exception as e:
        logger.warning("Could not fetch the instruments from Helioviewer: %s", e)
        return catalog.fallback_catalogue(), hv.plain_error(e)


class SourcesThread(QThread):
    done = pyqtSignal(object, str)  # sources, why they are only the known ones ("" if Helioviewer's)

    def run(self):
        sources, problem = fetch_sources()
        self.done.emit(sources, problem)


class _Cancelled(Exception):
    pass


@dataclass
class Request:
    """What a load asks Helioviewer for, as the controls stood when it
    began: they may have moved on when the answer comes."""

    source: catalog.Source
    start: datetime
    end: datetime
    step_s: Optional[int]
    view: View
    layers: str  # the instrument's, and the second layer's over it
    field: Tuple[float, float, float, Optional[float]]  # what ``request_field`` said
    overlay: Optional[Tuple[catalog.Source, int]] = None
    region: Optional[hvw.Region] = None  # the reframed field, None for a preset's
    at: Optional[datetime] = None  # the time of interest in the range
    field_key: object = 0  # the entry of the list of fields that it is
    movie: bool = False  # all the images of the range, or the one nearest to ``at``
    span: object = CUSTOM  # the entry of the list of spans that the range is of


class PlanThread(QThread):
    """Finds the frames of a load (``plan_frames``), off the GUI thread."""

    done = pyqtSignal(object, object)  # the plan and None, or None and the exception

    def __init__(self, request: Request, parent=None):
        super().__init__(parent)
        self.request = request
        self._stop = threading.Event()

    def cancel(self):
        self._stop.set()

    def _check(self):
        if self._stop.is_set():
            raise _Cancelled()

    def run(self):
        request = self.request
        try:
            plan = plan_frames(request.source, request.start, request.end, request.step_s, request.view, check=self._check)
        except _Cancelled:
            return
        except Exception as e:
            logger.warning("Could not plan the frames of %s: %s", request.source.name, e)
            if not self._stop.is_set():
                self.done.emit(None, e)
            return
        if not self._stop.is_set():
            self.done.emit(plan, None)


class RetryPlan(Plan):
    """A plan whose downloads are only the frames that failed or were never fetched."""

    @classmethod
    def of(cls, plan: Plan) -> "RetryPlan":
        return cls(**{each.name: getattr(plan, each.name) for each in dataclasses.fields(Plan)})

    def order(self, at=None):
        return [frame for frame in super().order(at) if frame.state in (FAILED, PLANNED)]


class FewPlan(RetryPlan):
    """A plan of which only the frames ``wanted`` (their indexes) are downloaded,
    in that order."""

    wanted: Tuple[int, ...] = ()

    @classmethod
    def of(cls, plan: Plan, wanted) -> "FewPlan":
        few = super().of(plan)
        few.wanted = tuple(wanted)
        return few

    def order(self, at=None):
        frames = [self.frames[index] for index in self.wanted]
        originals = dict.fromkeys(frame.index if frame.duplicate_of is None else frame.duplicate_of for frame in frames)
        return [self.frames[index] for index in originals if self.frames[index].state in (FAILED, PLANNED)]


def same_times(plan: Plan, view: View, layers: str) -> Plan:
    """The images of ``plan`` in another ``view`` or of other ``layers``: their
    times are known, and none of them is fetched yet."""
    look = dict(
        layers=layers, image_scale=view.image_scale, x0=view.x0, y0=view.y0, width=view.width, height=view.height,
        state=PLANNED, error="", path=None, pixmap=None,
    )
    return dataclasses.replace(plan, view=view, frames=[dataclasses.replace(frame, **look) for frame in plan.frames])


def lwa_frames(plan: lwa.Plan, view_name: str) -> Tuple[List[Frame], dict]:
    """OVRO-LWA's plan as frames, with the note each carries ("from the
    2024-05-14 movie"). A clip's unproved frames are spread over their
    movie's day, as nothing better is known of their times."""
    frames, notes = [], {}
    count = max(1, len(plan.times))
    for index, (when, day, number) in enumerate(zip(plan.times, plan.days, plan.numbers)):
        if when is None:
            when = datetime.combine(day, time()) + timedelta(seconds=86400 * (index + 0.5) / count)
            notes[index] = f"Time not confirmed · frame {number + 1} of the {day} movie"
        else:
            notes[index] = f"from the {day} movie"
        frames.append(
            Frame(
                index=index,
                wanted=when,
                observed=when,
                source_id=0,
                layers=lwa.LAYER + view_name,
                image_scale=1.0,
                width=plan.side or 600,
                height=plan.side or 600,
                state=LOADING,
                origin=LWA_ORIGIN,
            )
        )
    return frames, notes


# ---------------------------------------------------------------- the window


class HelioviewerBrowser(HelioviewerExportMixin, ViewWindow):
    """The window: at the left the instruments, in the middle the picture with
    what the pointer is at under it (and, for a movie, its strip), at the right
    what the picture shows and how; over it all its time, and what to do with
    it. ``opener`` is the widget it was opened from; the window is owned by the
    main window that widget is in, and closes with that one only."""

    time_chosen = pyqtSignal(object)  # the user chose a time on the band (a datetime)

    def __init__(self, opener=None, target: Optional[Target] = None, loader: Optional[FrameLoader] = None, settings: Optional[QSettings] = None):
        super().__init__(TITLE, "helioviewer", use.main_window(opener) if opener is not None else None)
        self._opener = weakref.ref(opener) if opener is not None else None
        self.target = target or Target()
        self.settings = settings if settings is not None else QSettings(*SETTINGS)
        # The image open in the viewer
        self.open_image: Optional[radio.OpenImage] = None
        self._open_state = None  # what it was read from (radio.state_of)
        self.radio_fov = self.target.fov
        self.mark = self.target.mark  # (what it is, its time), or None
        # What is loaded
        self.sources: List[catalog.Source] = []
        self.instruments_problem = ""
        self.movie = False  # all the images of the range, or the one that is shown
        self.plan: Optional[Plan] = None
        self.loaded: Optional[Request] = None  # what ``plan`` answers
        self.frames: List[Frame] = []
        self.frame_notes = {}  # index -> what the stamp says after the time (OVRO-LWA's movie)
        self.current: Optional[int] = None
        self._shown = None  # (name, frame): of the picture in view, while another one is on its way
        self.loading = False
        self.lwa_mode = False  # the frames shown are OVRO-LWA's
        self.lwa_entry = None  # and of which of its entries
        self._lwa_known = False  # the frames of the movie load under way are known, and shown
        self.lwa_notes: List[str] = []
        self._warned_of = ""  # what the banner is about: an "image" or "flares" that did not come, a "file" that was not saved
        self._lwa_request = None  # what ``_load_lwa`` was asked for the frames shown
        self._way = 0  # the way one steps, +1 or -1: the next image that way is fetched ahead
        self._ahead = False  # what is being fetched is that one
        self._replacing = False  # a fetch is given up for another one
        self._beyond: Optional[Tuple[int, datetime, int]] = None  # (the way, from when, how often tried): past the end of the list
        self._hopped: Optional[datetime] = None  # the time without an image, when the nearest one there is was gone to
        self._sought = None  # (the image nearest to a time that is looked for, that time)
        self._play_soon = False  # the movie that is being fetched is to be played
        self._before = None  # the one image that is shown until a movie of it is there: (its Request, Plan, events)
        self._unreached = False  # that Helioviewer could not be reached is said already
        # What is in the picture
        self.region: Optional[hvw.Region] = None  # a box that was drawn, or the open image's region
        self.field_key = 0  # a preset's number, AS_IMAGE, ROUND_REGION or DRAWN
        self.overlay: Optional[Tuple[catalog.Source, int]] = None  # the second instrument and its strength in %
        self.events_rows = None
        self.diff_mode_name = "None"
        self.diff_base_index = 0
        self._base_time: Optional[datetime] = None  # what "The image shown now" chose, for the loads to come too
        self._diff_cache: "OrderedDict[tuple, QPixmap]" = OrderedDict()
        self._jobs = OrderedDict()  # key -> [what it says, what its Stop does, done, total]
        self._job_said = None  # (the key of the one that is said, whether in the strip)
        self._pill = None
        self._closing = False
        self._instrument = self.target.instrument or ""  # what the list selects when its entries come
        # The range: what Start and End last held, what the user typed since,
        # and the time of interest in it (its image is the one shown first)
        self._filled = (None, None)
        self._length: Optional[timedelta] = None

        self._focus: Optional[datetime] = None
        # Threads
        self.loader = loader if loader is not None else FrameLoader(parent=self)
        self.loader.frame_ready.connect(self._on_frame_ready)
        self.loader.frame_failed.connect(self._on_frame_failed)
        self.loader.progress.connect(self._on_progress)
        self.loader.finished.connect(self._on_finished)
        self.sources_thread: Optional[SourcesThread] = None
        self.planner: Optional[PlanThread] = None
        self.events_thread: Optional[EventsFetch] = None
        self.lwa_loader: Optional[lwa.LwaMovieLoader] = None
        self._soon = QTimer(self, singleShot=True, interval=SOON_MS, timeout=self.load)
        self._look_soon = QTimer(self, singleShot=True, interval=LOOK_MS, timeout=self._look_once_it_rests)

        self._build_ui()
        self._setup_shortcuts()
        set_hand_cursor(self)
        self._restore_settings()
        self._take_sources(catalog.fallback_catalogue())
        self._look_at_image(at_once=True)
        viewer_changes = getattr(self.parent(), "pane_changed", None)
        if viewer_changes is not None:
            viewer_changes.connect(self._look_soon.start)
        self._apply_target()
        self.load_instruments()

    def opener(self):
        """The widget the window was opened from: an image pane, the main
        window, Solar activity. Once that has gone, the main window (whose
        current image then counts), or None for a window without one."""
        widget = self._opener() if self._opener is not None else None
        if widget is not None and not sip.isdeleted(widget):
            return widget
        return self.parent()

    def _gone(self) -> bool:
        """Whether the window is closed, or was destroyed without a close: a
        thread's answer then has nobody to go to."""
        return self._closing or sip.isdeleted(self)

    # ------------------------------------------------------------ building

    def _build_ui(self):
        """Every part has its place in the window before it is filled: Qt works
        out the look of all that is in a widget again when that gets another
        parent, and the window took twice as long to open."""
        self.banner.setProperty("over", "edges")
        self._build_head()
        self.pages = QStackedWidget()
        self.set_view(self.pages)
        page = QWidget()
        self.pages.addWidget(page)
        whole = QHBoxLayout(page)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        left = QVBoxLayout()
        left.setSpacing(0)
        whole.addLayout(left, 1)
        inside = QHBoxLayout()
        inside.setSpacing(0)
        left.addLayout(inside, 1)

        self.list = InstrumentList(page)
        inside.addWidget(self.list)
        self.tree, self.filter_edit, self.filter_note = self.list.tree, self.list.filter_edit, self.list.filter_note
        self.list.selected.connect(self._instrument_chosen)
        self.list.laid_over.connect(self._lay_over)
        self.list.entered.connect(self.load)
        middle = QWidget(page)
        inside.addWidget(middle, 1)
        view = hvw.FrameView(settings=self.settings)
        self._build_middle(middle, view)
        self.strip = MovieStrip(page)
        self.strip.hide()
        left.addWidget(self.strip)
        self.band, self.playback = self.strip.band, self.strip.playback
        self.band.current_changed.connect(self.show_frame)
        self.band.cursor_set.connect(self.time_chosen)
        self.playback.fps_changed.connect(self._fps_changed)
        self.strip.saved.connect(lambda: self.export_animation())
        self.strip.closed.connect(self.one_image)
        self._build_column(page, view)
        whole.addWidget(self.column)

        self.start_page = StartPage(self.pages)
        self.start_page.wanted.connect(self._start)
        self.pages.addWidget(self.start_page)
        self.view = view  # (the picture: what is saved and put into the viewer)
        self.view.setFocus()

    def _build_head(self):
        """The time of the picture, which one can go to another one by, and how
        far that is from the radio image; at the right what to do with it."""
        lead = QWidget()
        row = QHBoxLayout(lead)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_XS)
        self.earlier_btn = self._icon_button("chevron-left", "The image before ([)", self.prev_frame)
        self.later_btn = self._icon_button("chevron-right", "The next image (])", self.next_frame)
        self.time_edit = QLineEdit()
        self.time_edit.setAccessibleName("Time of the image, UTC")
        attach_date_picker(self.time_edit, lambda _text: self._time_entered(), now=("Now", "The latest image", lambda: datetime.utcnow()))
        self.time_edit.returnPressed.connect(self._time_entered)
        self.time_edit.ensurePolished()
        metrics = self.time_edit.fontMetrics()
        self.time_edit.setFixedWidth(metrics.horizontalAdvance(with_widest_digits(metrics, "0000-00-00 00:00:00")) + 52)
        utc = QLabel("UTC")
        utc.setObjectName("Label")
        for widget in (self.earlier_btn, self.time_edit, utc, self.later_btn):
            row.addWidget(widget)
        self.head.add_lead(lead)
        self.time_row = lead

        self.save_menu = self.save_menu_of_frames()
        self.save_split = self.head.add_step(SplitButton("Save", "save", self.save_current_frame, self.save_menu))
        self.save_split.arrow.setToolTip("Movie, FITS file, script and more")
        self.save_split.button.setToolTip("The picture as it is shown, as a PNG file (Ctrl+S)")
        self.beside_btn = self.head.add_step("Beside it", self.use_beside, icon="columns-2")
        self.use_menu = self.use_in_viewer_menu()
        self.use_split = self.head.add_step(SplitButton("Put under my image", "combine", self.use_main, self.use_menu, main=True))
        self.use_split.arrow.setAccessibleName("More ways to use the image")  # (what the button says changes)
        self.use_split.arrow.setToolTip("As contours, in a tab of its own, and in full size")
        self._use_way = "under"  # what its main button does: "under", "beside" or "tab"

    @staticmethod
    def _icon_button(icon, tip, slot):
        button = QPushButton()
        button.setObjectName("IconOnlyNBGButton")
        button.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
        set_icon(button, icon)
        button.setToolTip(tip)
        button.setAccessibleName(tip.partition(" (")[0])
        button.setAutoDefault(False)
        button.clicked.connect(lambda: slot())
        return button

    def _build_middle(self, middle, view):
        """The picture, and the line under it, in the widget ``middle``."""
        column = QVBoxLayout(middle)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.well = QStackedWidget(middle)
        self.well.setMinimumSize(*PICTURE_LEAST)
        column.addWidget(self.well, 1)
        view.setProperty("flat", "true")
        self.well.addWidget(view)
        self.message = QFrame(self.well)
        self.well.addWidget(self.message)
        self._build_message(self.message)
        view.zoom_changed.connect(lambda _scale: self._zoom_changed(view))
        view.reframe_requested.connect(self._reframe_requested)
        view.frame_step.connect(lambda step: self.step_frame(step))

        self.bar = QFrame(middle)
        self.bar.setObjectName("CanvasBar")
        self.bar.setFixedHeight(FOOT)
        column.addWidget(self.bar)
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(SPACE_XS, 0, SPACE_M, 0)
        row.setSpacing(SPACE_S)
        self.movie_btn = QPushButton(MAKE_A_MOVIE)
        self.movie_btn.setObjectName("GhostButton")
        self.movie_btn.setAccessibleName(MAKE_A_MOVIE)
        set_icon(self.movie_btn, "film")
        self.movie_btn.clicked.connect(lambda: self.make_movie())
        self.readout = hvw.Readout(view)
        policy = self.readout.sizePolicy()
        policy.setRetainSizeWhenHidden(True)  # (what is beside it stays at its side)
        self.readout.setSizePolicy(policy)
        self.zoom_row = QWidget()
        zoom = QHBoxLayout(self.zoom_row)
        zoom.setContentsMargins(0, 0, 0, 0)
        zoom.setSpacing(0)
        self.zoom_label = QPushButton()
        self.zoom_label.setObjectName("GhostButton")
        self.zoom_label.setAccessibleName("100%")
        self.zoom_label.setToolTip("One pixel of the picture to one of the screen (1)")
        self.zoom_label.setAutoDefault(False)
        self.zoom_label.clicked.connect(lambda: self.actual_size())
        self.zoom_label.ensurePolished()
        self.zoom_label.setText(with_widest_digits(self.zoom_label.fontMetrics(), "0000%"))
        self.zoom_label.setFixedWidth(self.zoom_label.sizeHint().width())  # (what is beside it stays)
        self.zoom_buttons = [
            self._icon_button("minus", "Zoom out (-)", self.zoom_out),
            self._icon_button("plus", "Zoom in (+)", self.zoom_in),
            self._icon_button("maximize", "The whole picture (R)", self.fit),
        ]
        for widget in (self.zoom_buttons[0], self.zoom_label, *self.zoom_buttons[1:]):
            zoom.addWidget(widget)
        self._bar_rule = vrule()
        for widget, stretch in ((self.movie_btn, 0), (self._bar_rule, 0), (self.readout, 1), (self.zoom_row, 0)):
            row.addWidget(widget, stretch)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # In a narrow window the button's words and the scale give way to what the pointer reads
        narrow = self.width() < NARROW
        self.movie_btn.setText("" if narrow else MAKE_A_MOVIE)
        self.readout.show_scale(not narrow)

    def _build_message(self, page):
        """On ``page``, what stands in the picture's place when there is none."""
        words = QWidget(page)
        page.setObjectName("ImageWell")
        page.setProperty("flat", "true")
        words.setMaximumWidth(MESSAGE_WIDTH)
        across = QHBoxLayout(page)
        across.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        across.addStretch(1)
        across.addWidget(words, 1000)
        across.addStretch(1)
        column = QVBoxLayout(words)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addStretch(9)
        self.message_label, self.advice_label = QLabel(), QLabel()
        self.message_label.setObjectName("Heading")
        for label in (self.message_label, self.advice_label):
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignCenter)
            label.setTextFormat(Qt.PlainText)
            column.addWidget(label)
            column.addSpacing(SPACE_XS)
        column.addSpacing(SPACE_M)
        self.frame_retry_link = QPushButton()
        self._retry = None
        self.frame_retry_link.clicked.connect(lambda: self._retry())
        column.addWidget(self.frame_retry_link, 0, Qt.AlignHCenter)
        column.addSpacing(SPACE_S)
        self.details_link = link_button("Show details", self._toggle_details)
        column.addWidget(self.details_link, 0, Qt.AlignHCenter)
        self.details_text = QPlainTextEdit()
        self.details_text.setReadOnly(True)
        self.details_text.setMaximumHeight(120)
        column.addWidget(self.details_text)
        column.addStretch(11)

    def _build_column(self, page, view):
        self.start_edit, self.end_edit = QLineEdit(), QLineEdit()
        for field, name, other in ((self.start_edit, "Start", self.end_edit), (self.end_edit, "End", self.start_edit)):
            field.setAccessibleName(f"{name}, UTC")
            field.setToolTip(f"{name} of the movie, YYYY-MM-DD HH:MM:SS, UTC")
            field.editingFinished.connect(self._fields_committed)
            attach_date_picker(
                field, lambda _text: self._fields_committed(), band=partial(self._other_end, field),
                now=("Until now", "Moves the whole range, so that it ends now", self._until_now) if field is self.start_edit else None,
            )
        self.column = PictureColumn(page, view, self.start_edit, self.end_edit, (
            ("Solar activity", "Flares, radio bursts and active regions at this time", self.show_solar_activity),
            ("Radio spectra", "Dynamic spectra of e-CALLISTO and others at this time, to download", self.show_radio_spectra),
            ("Science data", "The instruments' own data at this time, to download", self.show_science_data),
        ))

        self.column.field.chosen.connect(self._field_chosen)
        self.column.shown.switches["events"].toggled.connect(lambda on: on and self._fetch_missing_flares())
        self.column.difference.chosen.connect(self.set_diff_mode)
        self.column.difference.base_wanted.connect(self.set_base_here)
        self.column.second.chosen.connect(self._second_chosen)
        self.column.second.strength.connect(self._strength_changed)
        movie = self.column.movie
        movie.span_chosen.connect(self._span_chosen)
        movie.step_chosen.connect(self._step_chosen)
        movie.speed_chosen.connect(self.playback.set_fps)
        movie.go.connect(lambda: self.make_movie())
        self._strength = QTimer(self, singleShot=True, interval=400, timeout=self._show_look)  # (a slider passes many values)

    def _setup_shortcuts(self):
        """The keys; a field typed into keeps those that are text to it (Qt
        gives it the key press before a shortcut)."""
        for keys, slot in (
            ("]", self.next_frame), ("[", self.prev_frame),
            ("Shift+]", self.last_frame), ("}", self.last_frame), ("End", self.last_frame),
            ("Shift+[", self.first_frame), ("{", self.first_frame), ("Home", self.first_frame),
            ("Alt+]", lambda: self.step_flare(1)), ("Alt+[", lambda: self.step_flare(-1)),
            ("P", self.toggle_play),
            ("+", self.zoom_in), ("=", self.zoom_in), ("-", self.zoom_out), ("R", self.fit), ("1", self.actual_size),
            (">", lambda: self.playback.step_fps(1)), (".", lambda: self.playback.step_fps(1)),
            ("<", lambda: self.playback.step_fps(-1)), (",", lambda: self.playback.step_fps(-1)),
            ("D", self.cycle_diff_mode),
            ("G", self.toggle_box),
            ("Ctrl+S", self.save_current_frame), ("Ctrl+E", lambda: self.export_animation()),
            ("Ctrl+L", self._load_key),
            ("Ctrl+F", self.find_instrument),
            ("Alt+Left", lambda: self.step_range(-1)), ("Alt+Right", lambda: self.step_range(1)),
            ("Esc", self._escape),
            ("Ctrl+Q", self.close),
        ):
            QShortcut(QKeySequence(keys), self).activated.connect(slot)

    def keyPressEvent(self, event):
        """Space plays and Return looks again when no control took the key (a
        focused button, switch or field keeps its own)."""
        focus = QApplication.focusWidget()
        # A button or a field lets Return through to here: the button's is not a Load, the field's loaded already
        taken = isinstance(focus, (QAbstractButton, QLineEdit)) or self._at_start()
        if event.key() == Qt.Key_Space and event.modifiers() == Qt.NoModifier and not self._at_start():
            self.toggle_play()
            event.accept()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter) and event.modifiers() in (Qt.NoModifier, Qt.KeypadModifier) and not taken:
            self.load()
            event.accept()
        else:
            super().keyPressEvent(event)

    def find_instrument(self):
        if self._at_start():
            self.start_page.box.setFocus(Qt.ShortcutFocusReason)
        else:
            self.list.focus_field()

    # ------------------------------------------------------------ what it opens with

    def _restore_settings(self):
        span = self.settings.value(KEY.format("span"), 3600)
        step = self.settings.value(KEY.format("step"), "")
        self._check_span(None if span in ("", None, "None") else saved(KEY.format("span"), 3600, self.settings))
        self._check_step(None if step in ("", None, "None") else saved(KEY.format("step"), 0, self.settings) or None)
        self.playback.set_fps(saved(KEY.format("fps"), 4, self.settings))
        self.column.movie.show_speed(self.playback.fps)

    def _check_span(self, seconds):
        """The span ``seconds`` each side (None: the day; CUSTOM), if there is such a one."""
        if any(row[2] == seconds for row in SPANS):
            self.column.movie.show_span(seconds)

    def _check_step(self, seconds):
        if any(row[1] == seconds for row in STEPS):
            self.column.movie.show_step(seconds)

    def _remember(self, start, end):
        """The range and span of a load, for the next time the window opens."""
        span = self.span_seconds()
        if span != CUSTOM:
            self.settings.setValue(KEY.format("span"), span if span is not None else "")
        self.settings.setValue(KEY.format("custom"), span == CUSTOM)
        self.settings.setValue(KEY.format("start"), start.strftime(TIME_FORMAT))
        self.settings.setValue(KEY.format("end"), end.strftime(TIME_FORMAT))

    def _take_last_range(self) -> datetime:
        """The range there was when the window was open last; returns the time
        looked at then, or now."""
        start = parse_field(str(self.settings.value(KEY.format("start"), "") or ""))
        end = parse_field(str(self.settings.value(KEY.format("end"), "") or ""))
        now = datetime.now(timezone.utc).replace(tzinfo=None, second=0, microsecond=0)
        if start is None or end is None or range_problem(start, end):
            return now
        if saved(KEY.format("custom"), False, self.settings):
            self._check_span(CUSTOM)
        self.set_range(start, end)
        return min(middle(start, end), now)

    def _apply_target(self):
        """The opener's time or range, mark and instrument; with neither a
        time nor a range, the page that asks for one."""
        target = self.target
        presets = [row[2] for row in SPANS if isinstance(row[2], int)]
        known = True
        if target.start is not None and target.end is not None:
            self._check_span(CUSTOM)
            self.set_range(target.start, target.end, focus=target.at)
        elif target.at is not None and target.span is not None and target.span not in presets:
            # A span no preset has is kept as asked for, not moved to the nearest one
            self._check_span(CUSTOM)
            half = timedelta(seconds=target.span)
            self.set_range(target.at - half, target.at + half, focus=target.at)
        elif target.at is not None:
            if target.span is not None:
                self._check_span(target.span)
            self.set_time(target.at)
        elif target.movie_day is not None:
            # The whole day, until the movie gives its first and last frames
            self._check_span(None)
            self.set_time(datetime.combine(target.movie_day, time(12)))
            self._focus = None  # (no time of it was asked for)
        else:
            known = False
        self._show_mark()
        self._refresh_controls()
        if not known:
            self._show_start()
            return
        self.pages.setCurrentIndex(0)
        self._tell()
        if target.movie_day is not None:
            # OVRO-LWA's movie needs nothing from Helioviewer
            self.select_named(target.instrument or lwa.ALL_BANDS) or self.select_named(lwa.ALL_BANDS)
            QTimer.singleShot(0, self.load)
        elif self._known_instrument():
            QTimer.singleShot(0, self.load)
        # (else once Helioviewer has said what it is: _on_sources)

    def _known_instrument(self) -> bool:
        """Whether the instrument asked for is in the list already."""
        return not self._instrument or self.selected_name() == self._instrument

    def _show_start(self):
        """Nothing is open: a day and an instrument, and Show."""
        self.start_page.set_time(self._take_last_range())
        self.start_page.fill(self.sources, self._wanted_instrument())
        self.head.hide()
        self.pages.setCurrentWidget(self.start_page)
        self.start_page.time_edit.setFocus()
        self.start_page.time_edit.selectAll()

    def _at_start(self) -> bool:
        return self.pages.currentWidget() is self.start_page

    def _start(self, text, name):
        """Show, on that page."""
        when = parse_field(text)
        if when is None:
            self.start_page.refuse("Give a day as 2023-03-10, or a time as 2023-03-10 13:25, in UTC")
            return
        if when > datetime.utcnow():
            self.start_page.refuse("That time is still to come")
            return
        a_day = when.time() == time() and len(text.strip()) <= 10
        if a_day:
            when = datetime.combine(when.date(), time(12))
        self.select_named(name)
        self.set_time(when)
        if a_day:
            self._focus = None  # (no time of it was asked for)
        self.load()
        self.view.setFocus()

    def _load_key(self):
        """Ctrl+L: Show on the page it opens with, else to look again."""
        if self._at_start():
            self.start_page.show_button.click()
        else:
            self.load()

    # ------------------------------------------------------------ the image open in the viewer

    def _look_once_it_rests(self):
        """Another image may be open in the viewer. While that is being read or
        turned, half of it is there: this waits for the rest."""
        if self._gone():
            return
        pane = use.pane_of(self.opener()) if self.opener() is not None else None
        if is_busy() or getattr(pane, "passing", None) is not None or getattr(pane, "_converting", None) is not None:
            self._look_soon.start()
        elif self.isVisible():
            self._look_at_image()

    def _look_at_image(self, at_once=False):
        """Read the open image's time, field, region and contours, if it is
        another one than before, or shown otherwise. ``at_once``, before the
        window is there, its time and name alone: the rest follows."""
        pane = use.pane_of(self.opener()) if self.opener() is not None else None
        if pane is None or not getattr(pane, "imagename", ""):
            state = found = None
        elif at_once:
            state, found = None, radio.name_of(pane)
            self._look_soon.start()
        else:
            try:
                state = radio.state_of(pane)
            except Exception as e:
                logger.info("The open image could not be read: %s", e)
                state = None
            if state is not None and state == self._open_state:
                return
            found = radio.look_at(pane)
        self._open_state, self.open_image = state, found
        if found is not None and found.when is not None and (self.mark is None or self.mark[0] == YOUR_IMAGE):
            self.mark = (YOUR_IMAGE, found.when)
        view = found.view if found is not None else None
        if self.target.fov is None and (view is not None or self.field_key != AS_IMAGE):  # (one that is shown stays, when its image has gone)
            self.radio_fov = view
        self._show_mark()
        if self.plan is not None or self.frames:
            self._offer_overlays()
            self._tell()

    def _show_mark(self):
        """Its time on the band, and among what can be subtracted."""
        if self.mark is not None:
            label, when = self.mark
            named = self.target.mark_tip or (self.open_image.name if self.open_image is not None else "")
            tip = f"{named} · {when:%Y-%m-%d %H:%M:%S} UTC" if named else ""
            self.band.set_mark(label, when, tip)
        self.column.difference.offer(self.mark is not None)
        self._offer_overlays()
        self._offer_fields()

    def _image_near(self) -> bool:
        """Whether the open image is of about the time of the picture: else the
        Sun has turned on, and nothing of it is drawn there."""
        image, when = self.open_image, self._time_shown()
        return image is not None and (image.when is None or when is None or abs(image.when - when) <= SAME_SUN)

    def _offer_overlays(self):
        """What the picture has to draw of the open image, and the switches for it."""
        near = self._image_near()
        contours = self.open_image.contours if near else []
        field = self.radio_fov if self.target.fov is not None else self.open_image.field if near else None
        self.view.set_contours(contours)
        self.view.set_radio_field(field, self._radio_label())
        geometry = self.view.frame_geometry
        if geometry is None:  # (no picture yet: in the one that is asked for)
            view = self.request_view()
            geometry = hvw.Geometry(view.image_scale, view.x0, view.y0, view.width, view.height)
        coming = near and not self.open_image.placed  # (their switch is there already, and does not jump in)
        self.column.shown.offer(
            bool(contours) or coming, field is not None and hvw.sides_in_view(field, geometry), self.view.earth_view, not self.lwa_mode
        )

    def _radio_label(self) -> str:
        name = self.open_image.name if self.open_image is not None else ""
        when = f"{self.mark[1]:%H:%M}" if self.mark is not None else ""
        return " ".join(filter(None, (name or "Your image", when)))

    def _offer_fields(self):
        source = self.selected_source()
        near = not isinstance(source, catalog.Source) or source.near_earth
        image = near and self.radio_fov is not None
        region = near and self.open_image is not None and self.open_image.region is not None or self.field_key == ROUND_REGION
        self.column.field.fill(image, region, self.field_key == DRAWN)
        self.column.field.show_field(self.field_key)

    def changeEvent(self, event):
        """Coming back to the window: the image in the viewer may be another one."""
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow() and not self._closing and hasattr(self, "column"):
            self._look_soon.start()

    # ------------------------------------------------------------ what goes on, and what is said

    def begin_job(self, key, text, stop):
        """Say ``text`` until ``end_job(key)``. ``stop()`` is what its Stop does:
        the job ends then, now or as soon as it can."""
        self._jobs.pop(key, None)
        self._jobs[key] = [text, stop, 0, 0]
        if self._warned_of == "file" and key in self.under_way and self.under_way[key].writes:
            self.banner.hide()  # (another one is saved: it has been read)
        if self._job_said is not None and self._job_said[0] == key:
            self._job_said = None  # (another one of that name: with its own Stop, and time to take)
        self._show_jobs()

    def update_job(self, key, text, done=0, total=0):
        job = self._jobs.get(key)
        if job is not None:
            job[0], job[2:] = text, (done, total)
            self._show_jobs()

    def end_job(self, key):
        if self._jobs.pop(key, None) is not None:
            self._show_jobs()

    def _show_jobs(self):
        """The latest job is the one said: in the strip of a movie, else over
        the picture."""
        key = next(reversed(self._jobs), None)
        text, _stop, done, total = self._jobs[key] if key is not None else ("", None, 0, 0)
        in_strip, over_picture = bool(text) and self.movie, bool(text) and not self.movie
        another = self._job_said != (key, in_strip)
        self._job_said = (key, in_strip)
        if in_strip:
            if another:
                self.strip.start(text, self.stop_latest_job)
            self.strip.go_on(text, done, total)
        elif self.strip.working:
            self.strip.end()
        if self._pill is not None and (not over_picture or (another and self._pill.stopping)):
            self._pill.finish()
            self._pill = None
        if over_picture:
            if self._pill is None:
                self._pill = begin_activity(text, self, blocking=False, over=self.well, stop=self.stop_latest_job)
            self._pill.update(text, done, total)

    def stop_latest_job(self):
        """What the Stop beside the job that is said does."""
        if self._jobs:
            next(reversed(self._jobs.values()))[1]()

    def say(self, text, path="", link=None, tone=""):
        """A short note over the foot of the picture, gone after a few seconds:
        with the ``path`` of a file that was made and "Show in folder", or with
        ``link``, (words, what it does)."""
        toast(self, text, path=path, link=link, tone=tone or ("success" if link or path else "info"))

    # ------------------------------------------------------------ the range

    def _fields(self) -> Tuple[Optional[datetime], Optional[datetime]]:
        """What Start and End read as (None for one that does not)."""
        first, last = self._filled
        return parse_field(self.start_edit.text(), first), parse_field(self.end_edit.text(), last)

    def _other_end(self, field) -> Optional[datetime]:
        start, end = self._fields()
        return end if field is self.start_edit else start

    def range_fields(self) -> Optional[Tuple[datetime, datetime]]:
        """The range in Start and End, or None (and a note, the field at
        fault selected) when it cannot be loaded."""
        start, end = self._fields()
        for field, when, name in ((self.start_edit, start, "start"), (self.end_edit, end, "end")):
            if when is None:
                self._refuse(field, f"Enter the {name} as YYYY-MM-DD HH:MM:SS, UTC")
                return None
        problem = range_problem(start, end)
        if problem:
            self._refuse(self.end_edit, problem)
            return None
        return start, end

    def _refuse(self, field, text):
        self.column.movie.set_open(True, remember=False)
        self.say(text, tone="warning")
        field.setFocus()
        field.selectAll()

    def set_range(self, start: datetime, end: datetime, focus: Optional[datetime] = None):
        """Start and End as given, but for what is still to come; the span
        control is left as it is. ``focus`` is the time of interest in the
        range: its image is the one shown first, and a span goes around it."""
        now = datetime.utcnow()
        start, end = start.replace(microsecond=0), end.replace(microsecond=0)
        if start < now < end:
            end = now.replace(microsecond=0)
        self.start_edit.setText(start.strftime(TIME_FORMAT))
        self.end_edit.setText(end.strftime(TIME_FORMAT))
        self._filled = (start, end)
        self._focus = focus
        if not range_problem(start, end):
            self._length = end - start
        self._range_changed()

    def set_time(self, when: datetime):
        """The range the span makes about ``when``, the time of interest."""
        when = min(when.replace(microsecond=0), datetime.utcnow().replace(microsecond=0))
        self.set_range(*self.range_about(when), focus=when)

    def range_about(self, at: datetime) -> Tuple[datetime, datetime]:
        """The range the span makes about ``at``: so far each side, the whole
        UTC day, or (one's own) as long as the range is now."""
        span = self.span_seconds()
        if span is None:
            start = datetime.combine(at.date(), time())
            return start, start + timedelta(days=1)
        if span == CUSTOM:
            length = self._length or timedelta(hours=2)
            start = at - timedelta(seconds=int(length.total_seconds() // 2))
            return start, start + length
        return at - timedelta(seconds=span), at + timedelta(seconds=span)

    def _take_typed(self) -> Optional[str]:
        """What the user typed into Start and End since they were last
        filled. When one alone crosses the other, that end moves along and the
        range keeps its length: the text returned says so. None when nothing
        readable changed."""
        fields = (self.start_edit, self.end_edit)
        now = self._fields()
        changed = [field for field, when, was in zip(fields, now, self._filled) if when is not None and when != was]
        if not changed:
            return None
        note = ""
        start, end = now
        one = changed[0] if len(changed) == 1 else None
        if one is not None and start is not None and end is not None and end <= start and self._length:
            try:
                if one is self.start_edit:
                    end = start + self._length
                else:
                    start = end - self._length
            except OverflowError:
                pass
            else:
                moved = "end" if one is self.start_edit else "start"
                note = f"The {moved} moved along: the movie is still {cadence_text(self._length.total_seconds())} long"
        for field, when in zip(fields, (start, end)):
            if when is not None:
                field.setText(when.strftime(TIME_FORMAT))  # as it was understood
        self._filled = (start, end)
        if start is not None and end is not None:
            if not range_problem(start, end):
                self._length = end - start
            if self._focus is not None and not start <= self._focus <= end:
                self._focus = None  # the time of interest is no longer in the range
        return note

    def _until_now(self):
        """The start of a range as long as this one that ends now, as End then says."""
        now = datetime.utcnow().replace(microsecond=0)
        self.end_edit.setText(now.strftime(TIME_FORMAT))
        return now - (self._length or timedelta(hours=2))

    def _fields_committed(self):
        """Start or End was typed into or picked: the span is the user's own,
        and a movie is of it from now on."""
        note = self._take_typed()
        if note is None:
            return
        self._check_span(CUSTOM)
        if note:
            self.say(note)
        self._range_changed()
        start, end = self._fields()
        if start is not None and end is not None and not range_problem(start, end):
            self._range_chosen()

    def _span_chosen(self):
        """Another span: it goes about the time looked at."""
        if self.span_seconds() == CUSTOM:
            self.start_edit.setFocus()
            self.start_edit.selectAll()
            self._say_movie()
            return
        at = self._centre()
        if at is not None:
            self.set_time(at)
        self._range_chosen()

    def _step_chosen(self):
        self.settings.setValue(KEY.format("step"), self.step_seconds() if self.step_seconds() is not None else "")
        self._range_chosen()

    def _range_chosen(self):
        """A movie is of the range just chosen at once; for one image it is the
        range that a movie would have."""
        if self.movie:
            self.load()
            return
        got = self._fields()
        if None not in got and not range_problem(*got):
            self._remember(*got)
        self._say_movie()

    def _centre(self) -> Optional[datetime]:
        """The time a span goes around: the one looked at, else the time of
        interest, else the middle of the range."""
        start, end = self._fields()
        if start is None or end is None:
            return start if start is not None else end
        for when in (self._time_sought(), self._time_shown(), self._focus):
            if when is not None and start <= when <= end:
                return when
        return middle(start, end)

    def _range_changed(self):
        """After Start or End changed: the list says which instruments have
        images of these days."""
        start, end = self._fields()
        if start is not None or end is not None:
            days = sorted({(start or end).date(), (end or start).date()})
            self.list.set_days(days[0], days[-1])
            self._fill_second()
        if start is not None and end is not None and range_problem(start, end):
            self.say(range_problem(start, end), tone="warning")
        self._say_movie()

    def step_range(self, direction):
        """Earlier (-1) or later (1) by the length of the range."""
        if self._at_start():
            return
        self._take_typed()
        got = self.range_fields()
        if got is None:
            return
        start, end = got
        move = direction * (end - start)
        focus = self._time_sought() or self._focus
        try:
            if direction > 0 and end + timedelta(seconds=1) >= datetime.utcnow():
                self.say("There are no later images yet")
                return
            self.set_range(start + move, end + move, focus=None if focus is None else focus + move)
        except OverflowError:
            self.say(f"There is no date {'before' if direction < 0 else 'after'} {(start if direction < 0 else end):%Y-%m-%d}")
            return
        self.load()

    def span_seconds(self):
        """The span chosen: seconds each side, None for the day, or CUSTOM."""
        return self.column.movie.span_seconds()

    def step_seconds(self) -> Optional[int]:
        return self.column.movie.step_seconds()

    # ------------------------------------------------------------ the time

    def _time_shown(self) -> Optional[datetime]:
        """When the image was taken that is looked at, None without one."""
        return self.frames[self.current].observed if self.current is not None else None

    def _time_sought(self) -> Optional[datetime]:
        """The time that image is the nearest to, which another instrument's
        image is looked for at too: the radio image's or one that was typed.
        Once one has stepped on, the image's own."""
        if self.current is not None and self._sought is not None and self._sought[0] is self.frames[self.current]:
            return self._sought[1]
        return self._time_shown()

    def _time_entered(self):
        """A time was typed or picked: to the image nearest to it."""
        when = parse_field(self.time_edit.text(), self._time_shown() or self._focus)
        if when is None:
            self.say("Give a time as 2023-03-10 13:25, or 13:25 for the same day, in UTC", tone="warning")
            self.time_edit.selectAll()
            return
        self.view.setFocus()
        shown = self._time_shown()
        if shown is not None and when == shown.replace(microsecond=0):
            return
        if when > datetime.utcnow():
            self.say("That time is still to come: this is the latest image")
        self.go_to(when)

    def go_to(self, when: datetime):
        """The image nearest to ``when``: one of those known, or of another range."""
        self._way = 0
        if self.frames and self.frames[0].observed <= when <= self.frames[-1].observed:
            index = self.band.nearest_time(when, ready_only=False)
            self._sought = self.frames[index], when
            self.band.set_current(index)
            self._tell()
            return
        self.look_for(when)

    def from_image(self):
        """Back to the time of the image open in the viewer (or of what else
        the window was opened from)."""
        self._look_at_image()
        if self.mark is None:
            there = getattr(use.pane_of(self.opener()), "imagename", "")
            self.say("The image open in SolarViewer has no observation time" if there else "No image is open in SolarViewer")
            return
        self.go_to(self.mark[1])

    def look_for(self, when):
        """The image nearest to ``when``, asked for afresh."""
        self.set_time(when)
        self.load()

    def _mark_words(self) -> str:
        name = self.mark[0]
        if name == YOUR_IMAGE:
            return "your image"
        return f"the {name[0].lower() + name[1:] if name[1:2].islower() else name}"  # (not of "CME")

    def _tell(self):
        """In the header the time of the image looked at, and how far that is
        from the radio image, or from the time asked for."""
        frame = self.frames[self.current] if self.current is not None else None
        when = frame.observed if frame is not None else self._focus
        if when is not None and not (self.time_edit.hasFocus() and self.time_edit.isModified()):
            self.time_edit.setText(f"{when:%Y-%m-%d %H:%M:%S}")
        self.time_edit.setToolTip(self._time_tip(frame))
        self.readout.set_origin(self._origin(frame))
        words, far, back = "", False, None
        if frame is not None and self.lwa_mode:
            words = self.frame_notes.get(frame.index, "")
            far = words.startswith("Time not confirmed")
            words = words[:1].upper() + words[1:]
        elif frame is not None and self.mark is not None:
            mark = self.mark[1]
            offset = (when - mark).total_seconds()
            words = apart(offset, self._mark_words())
            far = abs(offset) > FAR_S
            # (there is no way back from the image nearest to it)
            nearest = min(self.frames, key=lambda each: abs((each.observed - mark).total_seconds()))
            known = self.frames[0].observed <= mark <= self.frames[-1].observed
            back = None if self._time_sought() == mark or known and nearest.observed == when else self.from_image
        elif frame is not None and abs((when - self._time_sought()).total_seconds()) > FAR_S:
            words, far = apart((when - self._time_sought()).total_seconds(), "the time asked for"), True
        if frame is not None and not self.lwa_mode and not self.view.earth_view:  # (else it goes without saying)
            seen = f"seen from {self.view.observer}"
            words = f"{words} · {seen}" if words else seen[:1].upper() + seen[1:]
        self.head.set_subject(words, back, "Back to it")
        mark = f"{self._mark_words()}: {self.mark[1]:%Y-%m-%d %H:%M:%S} UTC" if self.mark is not None else ""
        self.head.subject.setToolTip(mark[:1].upper() + mark[1:])
        set_tone(self.head.subject, "warning" if far else None)
        self.earlier_btn.setEnabled(frame is not None and (not self.movie or self.current > 0))
        self.later_btn.setEnabled(frame is not None and (not self.movie or self.current < len(self.frames) - 1))
        self.strip.tell(frame, len(self.frames))
        self._say_difference()
        name = f"{self.source_name()}, {when:%Y-%m-%d} — " if self.frames and when is not None else ""
        self.setWindowTitle(f"{name}{TITLE}")

    def _time_tip(self, frame) -> str:
        """What the field is for, and what else there is to say of the time in it."""
        tip = "Time of the image, UTC: type another one, or 13:25 for the same day, and the image nearest to it is shown"
        if frame is None:
            return tip
        about = []
        if frame.wanted != frame.observed:
            about.append(f"Asked for {frame.wanted:%H:%M:%S} ({offset_text(frame.offset)})")
        subtracted = self._reference_of(frame.index)
        if subtracted is not None:
            about.append(f"Minus the image of {self.frames[subtracted].observed:%H:%M:%S} UTC")
        if self.lwa_mode:
            about.append(self.frame_notes.get(frame.index, ""))
        about = "\n".join(filter(None, about))
        return f"{tip}\n\n{about}" if about else tip

    def _origin(self, frame) -> str:
        """Which image of the archive ``frame`` is, and what was asked of it."""
        if frame is None or self.lwa_mode:
            return ""
        number = f"Image {frame.image_id} of source" if frame.image_id is not None else "Source"
        return (
            f"{number} {frame.source_id} at Helioviewer, {frame.width:,} × {frame.height:,} px about ({frame.x0:g}, {frame.y0:g})″, "
            f"scale correction {frame.scale_correction:.4f}\n\n{frame.url}"
        )

    # ------------------------------------------------------------ the instruments

    def load_instruments(self):
        """Ask Helioviewer for its instruments, on a thread; until it answers
        the list has the usual ones."""
        self.instruments_problem = ""
        if self.sources_thread is not None:
            _park(self.sources_thread)
        self.sources_thread = SourcesThread()
        self.sources_thread.done.connect(lambda sources, problem, t=self.sources_thread: self._on_sources(t, sources, problem))
        self.sources_thread.start()

    def _on_sources(self, thread, sources, problem):
        if self._gone() or thread is not self.sources_thread:
            return
        _park(thread)
        self.sources_thread = None
        waited = not self._known_instrument()
        if problem:
            self.instruments_problem = problem
        else:
            self._take_sources(sources)
        self._say_which_list()
        if waited and not self._at_start() and not self.frames and not self._jobs:
            self.load()  # (it waited for its instrument to be known)

    def _say_which_list(self):
        """Under the list that it is not Helioviewer's own, unless it is said
        already that this could not be reached."""
        usual = self.instruments_problem and not self._unreached
        self.list.say("Helioviewer's own list did not come: these are the usual instruments" if usual else "")

    def _wanted_instrument(self) -> str:
        return self._instrument or str(self.settings.value(KEY.format("instrument"), DEFAULT_INSTRUMENT) or DEFAULT_INSTRUMENT)

    def _take_sources(self, sources):
        """``sources`` are Helioviewer's instruments from now on."""
        self.sources = list(sources)
        self.list.set_sources(self.sources)
        wanted = self._wanted_instrument()
        if self.selected_name() != wanted and (self._instrument or not self.selected_name()):
            self.select_named(wanted) or self.selected_name() or self.select_named(DEFAULT_INSTRUMENT)
        self._fill_second()
        if hasattr(self, "pages") and self._at_start():
            self.start_page.fill(self.sources, self.start_page.box.currentData() or wanted)

    def select_named(self, name) -> bool:
        """Select the instrument ``name``, if it is in the list; nothing is fetched."""
        self.list.blockSignals(True)
        there = self.list.select(name)
        self.list.blockSignals(False)
        if there:
            self.list.show_selected()
            self._instrument_changed()
        return there

    def selected_source(self):
        """The ``Source`` selected, or OVRO-LWA's entry tuple, or None."""
        return self.list.selected_source()

    def selected_name(self) -> str:
        return self.list.selected_name()

    def _instrument_chosen(self):
        """The user went to another instrument: its image of this time."""
        self._instrument = ""
        self.settings.setValue(KEY.format("instrument"), self.selected_name())
        self._instrument_changed()
        self._soon.start()

    def _instrument_changed(self):
        source = self.selected_source()
        if isinstance(source, catalog.Source):
            if self.overlay is not None and self.overlay[0].source_id == source.source_id:
                self.overlay = None
            self._fov_for_source(source)
        self._fill_second()

    # ------------------------------------------------------------ the field and the second instrument

    def _fov_for_source(self, source):
        """The preset nearest the instrument's own field; a box stays, and what
        the open image has while the instrument sees the Sun as the Earth does."""
        if self.field_key == DRAWN or (self.field_key in (AS_IMAGE, ROUND_REGION) and source.near_earth and not source.sees_corona):
            self._offer_fields()
            return
        wanted = source.fov
        if self.overlay is not None:
            wanted = max(wanted, self.overlay[0].fov)
        choices = [(i, arcsec) for i, (_label, arcsec) in enumerate(catalog.FOV_PRESETS)]
        self.field_key = min(choices, key=lambda pair: abs(math.log(pair[1] / wanted)))[0]
        self.region = None
        self._offer_fields()

    def _field_chosen(self, key):
        """The field from the list of them."""
        if key == DRAW:
            self.toggle_box()
            return
        if key == ROUND_REGION and (self.open_image is None or self.open_image.region is None):
            return  # (it has gone since: where it was is shown)
        self._set_field(key, self._region_of_image() if key == ROUND_REGION else None)
        self._show_look()

    def _region_of_image(self) -> hvw.Region:
        """The part of the Sun about the region drawn on the open image."""
        box = radio.around(self.open_image.region)
        correction = self._radio_correction()
        x1, y1, x2, y2 = (value / correction for value in box)
        return hvw.Region((x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1, box)

    def _set_field(self, key, region=None):
        self.field_key, self.region = key, region
        self._offer_fields()

    def request_field(self) -> Tuple[float, float, float, Optional[float]]:
        """``(fov across, x0, y0, height across or None)`` of the request, in
        Helioviewer's arcsec: the preset, the open image's field, or the box
        that was drawn."""
        if self.region is not None:
            return self.region.width, self.region.x0, self.region.y0, self.region.height
        if self.field_key == AS_IMAGE and self.radio_fov is not None:
            x1, y1, x2, y2 = (value / self._radio_correction() for value in self.radio_fov)
            return max(abs(x2 - x1), abs(y2 - y1)), (x1 + x2) / 2, (y1 + y2) / 2, None
        return catalog.FOV_PRESETS[self.field_key if isinstance(self.field_key, int) else 0][1], 0.0, 0.0, None

    def _radio_correction(self) -> float:
        """True arcsec per Helioviewer's arcsec for the open image: it was taken from the Earth."""
        when = self.mark[1] if self.mark is not None else self.target.at
        return hv.earth_correction(when) if when is not None else 1.0

    def frame_width(self) -> int:
        """The pixels across that an image is asked at. One alone: the most
        there are, to zoom into. Those of a movie: as many as the picture is
        wide, 256 to 1200, in steps of ``WIDTH_STEP``: a window a little wider
        or narrower finds its images in the cache."""
        if not self.movie:
            return MOST_WIDTH
        width_px = (self.well.width() - 2) * self.devicePixelRatioF() if self.well.width() > 2 else 1024
        return max(256, min(math.ceil(width_px / WIDTH_STEP) * WIDTH_STEP, MOST_WIDTH))

    def request_view(self) -> View:
        """The view of the next load."""
        width_px = self.frame_width()
        fov, x0, y0, height = self.request_field()
        height_px = None if height is None else max(1, round(width_px * height / fov))
        if height_px is not None and height_px > MOST_WIDTH:  # (a box higher than wide)
            width_px, height_px = max(1, round(width_px * MOST_WIDTH / height_px)), MOST_WIDTH
        return View.of_fov(fov, width_px, x0, y0, height_px)

    def _fill_second(self):
        """What can lie over the instrument: those with images of the day."""
        chosen = self.overlay[0] if self.overlay is not None else None
        self.column.second.fill(self.list.sources_of_the_day(), self.selected_source(), chosen)
        self.list.mark_laid_over(chosen)

    def _lay_over(self, source):
        """A Ctrl+click in the list: this one over the one shown, or no longer."""
        primary = self.selected_source()
        if not isinstance(source, catalog.Source) or not isinstance(primary, catalog.Source):
            self.say("Only Helioviewer's instruments can lie over one another")
        elif source.source_id == primary.source_id:
            self.say("That is the instrument shown: Ctrl+click another one")
        elif self.overlay is not None and self.overlay[0].source_id == source.source_id:
            self._second_chosen(None)
        else:
            self._second_chosen(source)

    def _second_chosen(self, source):
        """``source`` lies over the instrument from now on, or nothing does."""
        self.overlay = (source, self.column.second.slider.value()) if source is not None else None
        self.column.second.show_chosen(source)
        self.list.mark_laid_over(source)
        primary = self.selected_source()
        if isinstance(primary, catalog.Source):
            self._fov_for_source(primary)
        self._show_look()

    def _strength_changed(self, value):
        if self.overlay is not None:
            self.overlay = (self.overlay[0], int(value))
            self._strength.start()

    def layers(self, source: catalog.Source) -> str:
        """The request's layer string: the instrument, and the second one over it."""
        if self.overlay is None:
            return source.layer
        other, opacity = self.overlay
        return f"{source.layer},[{other.source_id},1,{opacity}]"

    # ------------------------------------------------------------ loading

    def load(self):
        """Ask which images there are about the time looked at (for a movie: in
        its range), and fetch the nearest one (for a movie: all, that one first)."""
        if self._gone():
            return  # (asked for as the window opened, and it was closed at once)
        self._soon.stop()
        if self._at_start():
            self.head.show()
            self.pages.setCurrentIndex(0)
        self._take_typed()  # Return in a field loads before the field says it was edited
        got = self.range_fields()
        if got is None:
            return
        start, end = got
        source = self.selected_source()
        if source is None:
            self.say("Choose an instrument first")
            self.tree.setFocus()
            return
        self.settings.setValue(KEY.format("step"), self.step_seconds() if self.step_seconds() is not None else "")
        at = self._focus if self._focus is not None else self._time_sought()
        if self.movie and at is not None and not start <= at <= end:
            shown = self._time_shown()
            at = shown if shown is not None and start <= shown <= end else None
        self._remember(start, end)
        if self.instruments_problem and self.sources_thread is None:
            self.load_instruments()
        self._stop_everything()
        self._beyond = self._hopped = None
        self.banner.hide()
        if not isinstance(source, catalog.Source):
            movie_day, self.target.movie_day = self.target.movie_day, None
            self._begin_movie()
            self._load_lwa(source, at, start, end, self.step_seconds(), movie_day)
        elif self.movie:
            self._load_helioviewer(source, at, start, end)
        else:
            self._load_helioviewer(source, at, *self._range_of_one(at or middle(start, end), source))

    def _range_of_one(self, at, source, wider=1) -> Tuple[datetime, datetime]:
        """Where one image is looked for, and stepped from: about ``at``, wide
        enough for a slow instrument to have some."""
        half = min(max(ONE_SPAN, timedelta(seconds=3 * source.cadence)) * wider, MOST_RANGE / 2)
        end = min(at + half, datetime.utcnow().replace(microsecond=0))
        return at - half, max(end, at + timedelta(seconds=1))

    def _stop_everything(self):
        """A new load: whatever was running for the last one stops. Its
        frames stay as they are until the new ones are known: a load that
        fails or is stopped takes nothing away."""
        self.playback.pause()
        self._drop_planner()
        if self.loader.busy:
            self._replacing = True
            self.loader.cancel()
            self._replacing = False
        if self.lwa_loader is not None:
            self._abandon_lwa(self.lwa_loader)
            self.lwa_loader = None
        self._drop_events_fetch()
        self.end_job("frames")
        self.end_job("plan")
        self.loading = False

    def _drop_planner(self):
        if self.planner is not None:
            self.planner.cancel()
            _park(self.planner)
            self.planner = None

    def _request(self, source, start, end, at) -> Request:
        return Request(
            source, start, end, self.step_seconds() if self.movie else None, self.request_view(), self.layers(source),
            self.request_field(), overlay=self.overlay, region=self.region, at=at, field_key=self.field_key, movie=self.movie,
            span=self.span_seconds(),
        )

    def _load_helioviewer(self, source, at, start, end):
        """Ask for the list of the range's images, on a thread."""
        request = self._request(source, start, end, at)
        self.begin_job("plan", f"Looking for {source.name} images…", self._cancel_plan)
        if not self.frames:
            self._show_message("")
        planner = PlanThread(request)
        planner.done.connect(lambda plan, error, t=planner: self._on_planned(t, plan, error))
        self.planner = planner
        planner.start()

    def _show_look(self):
        """The same images in another field, of other layers, or smaller for a
        movie: their times are known. Whether there is anything to fetch."""
        self._strength.stop()
        source = self.selected_source()
        if not isinstance(source, catalog.Source):
            return False
        if self.plan is None or not self.plan.frames or self.loaded.source.source_id != source.source_id or self.planner is not None or self._unreached:
            asks = self.plan is not None or self.planner is not None or self.lwa_mode
            if asks:
                self.load()
            return asks
        request = self._request(source, self.plan.start, self.plan.end, self._time_sought())
        if (request.layers, request.view) == (self.loaded.layers, self.loaded.view):
            return False
        events, thread = self.events_rows, self.events_thread
        self.events_thread = None  # (they are of the same range: the fetch goes on)
        self._stop_everything()
        self.events_thread = thread
        self.banner.hide()
        self._take_plan(request, same_times(self.plan, request.view, request.layers), events=events, known=True)
        return True

    def _cancel_plan(self):
        self._drop_planner()
        self.end_job("plan")
        self._load_given_up()
        if not self.frames:
            self._show_message("Stopped", "Look again", self.load)

    def _load_given_up(self):
        """A load that brought no list of images, or was stopped before: back
        to what is shown."""
        self._beyond = self._hopped = None
        if self._before is not None:
            self.one_image()
        if self.lwa_mode:
            self.select_named(self.lwa_entry[0])
        elif self.frames:  # (with none, what was asked for is looked for again)
            self._back_to(self.loaded)
            if self.movie:
                self.set_range(self.loaded.start, self.loaded.end)
            else:
                self._focus = None
                self._about_shown()
        self._fetch_missing_flares()

    def _back_to(self, request):
        """The controls say again what is shown."""
        self.overlay = request.overlay
        self.select_named(request.source.name)  # (which goes to the field that is usual for it)
        self.region, self.field_key = request.region, request.field_key
        self._fill_second()
        self._offer_fields()
        if self.movie:
            self._check_span(request.span)
            self._check_step(request.step_s)

    def _on_planned(self, thread, plan, error):
        if self._gone() or thread is not self.planner:
            return
        _park(thread)  # it is still ending its run: kept until then, never destroyed running
        self.planner = None
        self.end_job("plan")
        if plan is None:
            self._plan_failed(thread.request, error)
        else:
            self._take_plan(thread.request, plan)

    def _plan_failed(self, request, error):
        """No list of images: what went wrong and what to do about it, once.
        Images kept on this computer are shown under it."""
        plain, advice, raw = hv.plain_error(error), hv.advice(error), str(error)
        more = raw if raw != plain else None  # (some errors are said in full already)
        # (what helps is said rather than what is shown, where nobody would think of it)
        said = f"{plain}. {advice}" if hv.may_want_login(error) else f"{plain}: {{}}"
        beyond = self._beyond
        name, begins = request.source.name, self._before is not None
        kept = self._kept_plan(request) if begins or not self._shows(request) else None
        if kept is not None and begins:  # (a movie of a few of its images is none)
            whole = (request.end - request.start).total_seconds() / max(request.step_s or 0, request.source.cadence)
            kept = kept if len(kept.frames) > whole / 2 else None
        if kept is not None:
            self._take_plan(request, kept, ask=False)
            wanted = request.at or middle(request.start, request.end)
            retry = self.load if self.movie else lambda: self.look_for(wanted)  # (not about the image kept)
            count = len(kept.frames)
            what = f"these are the {count:,} {name} images" if self.movie and count > 1 else f"this is the nearest {name} image"
            self._warn(said.format(f"{what} kept on this computer"), advice, more, retry)
        elif self.frames:
            self._load_given_up()
            what = "the movie cannot be made now" if begins else self._still()
            again = self.make_movie if begins else partial(self._ask_again, request) if beyond is None else partial(self.step_frame, beyond[0])
            self._warn(said.format(what), advice, more, again)
        else:
            self._show_message(f"{plain}\n{advice}", "Try again", self.load, details=more)
        self._unreached = True
        self._say_which_list()

    def _still(self) -> str:
        """What is shown, said to who asked for something else."""
        if self.movie or self.current is None:
            return f"this is still {self.source_name()}, {span_text(self.frames[0].observed, self.frames[-1].observed)}"
        return f"this is still {self.source_name()} of {self._time_shown():%H:%M:%S}"

    def _ask_again(self, request):
        """``request`` once more: the controls went back to what is shown."""
        self._back_to(request)
        if self.movie:
            self.set_range(request.start, request.end, request.at)
        elif request.at is not None:
            self.set_time(request.at)
        self.load()

    def _shows(self, request) -> bool:
        """Whether the picture is of what ``request`` asks for already."""
        def look(of):
            return of.source.source_id, of.layers, of.field

        return self.loaded is not None and bool(self.frames) and look(self.loaded) == look(request)

    def _warn(self, text, advice="", details=None, retry=None, about="", verb="Try again"):
        """What went wrong, over a picture that is still there; ``about`` an
        "image" it is over with the next that comes, about a "file" with the
        next that is saved, about "flares" once they are asked for again."""
        self.banner.say(text, "warning", (verb, retry or self.load))
        self.banner.setToolTip("\n".join(filter(None, (advice, details))))
        self._warned_of = about

    def _kept_plan(self, request) -> Optional[Plan]:
        """The images of a request that failed that are in the cache, as a plan;
        None without one near its time."""
        view, source, at = request.view, request.source, request.at or middle(request.start, request.end)
        probe = Frame(0, at, at, source.source_id, request.layers, view.image_scale, view.x0, view.y0, view.width, view.height)
        kept = self.loader.cache.kept(probe)
        if self.movie:
            near = {when: size for when, size in kept.items() if request.start <= when <= request.end}
        else:
            near = {when: size for when, size in kept.items() if abs(when - at) <= MOST_RANGE / 2}
        if not near:
            return None
        plan = Plan(source=source, start=min(request.start, min(near)), end=max(request.end, max(near)), step_s=None, view=view)
        for index, when in enumerate(sorted(near)):
            width, height = near[when]
            frame = dataclasses.replace(
                probe, index=index, wanted=when, observed=when, width=width, height=height, image_scale=view.image_scale * view.width / width,
            )
            frame.scale_correction = float(self.loader.cache.read_record(frame).get("scale_correction") or hv.earth_correction(when))
            plan.frames.append(frame)
        plan.scale_correction = plan.frames[0].scale_correction
        return plan

    def _take_plan(self, request, plan, events=None, known=False, ask=True):
        """The plan's frames take the place of the ones shown: all are fetched
        for a movie, else the one nearest the time of interest. ``known``: they
        are those that were shown, in another look; with ``ask`` off nobody is
        asked for events."""
        source = request.source
        if self._unreached:
            self._unreached = False
            self._say_which_list()
        for frame in plan.frames:
            frame.layers = request.layers
        if not plan.frames:
            self._nothing_in(request, plan)
            return
        beyond, self._beyond = self._beyond, None
        at = request.at
        if at is None and not self.movie:
            nearest = plan.nearest(middle(plan.start, plan.end))
        else:
            nearest = plan.nearest(at) if at is not None else plan.frames[0]
        if beyond is not None:
            way, since, tried = beyond
            further = [frame for frame in plan.frames if (frame.observed - since).total_seconds() * way > 0]
            if not further:
                self._look_further(source, way, since, tried)
                return
            nearest, at = min(further, key=lambda frame: abs((frame.observed - since).total_seconds())), None
        sought, self._hopped = self._hopped or at, None
        self._sought = (nearest, sought) if sought is not None else None
        self._leave_lwa()
        self.plan, self.loaded = plan, request
        self.view.set_observer(source.observatory)
        self._take_frames(plan.frames)
        self.band.set_plan(plan)
        self._offer_overlays()
        if self.movie:
            self._load_goes(plan.start, plan.end)
        if known and events is not None:
            self._events_known(events, plan.start, plan.end)
        elif ask and not (known and self.events_thread is not None):
            self._fetch_events(plan.start, plan.end)
        elif not ask:
            self.events_rows = None
            self.band.set_events_note("The flares were not fetched")
            self.view.set_events([])
        self._say_movie()
        self._refresh_controls()
        if self.movie:
            self._download(plan, nearest.index)
        self.band.set_current(nearest.index)
        if self.current is None:
            self.show_frame(nearest.index)
        self._focus = None  # (it is there: what one looks at counts from now on)
        if self._play_soon:
            self._play_soon = False
            self.playback.play()

    def _look_further(self, source, way, since, tried):
        """Nothing after (or before) the last image of the list: once more, further."""
        if tried >= 2:
            self.say(f"Helioviewer has no {'later' if way > 0 else 'earlier'} {source.name} image within a day")
            self._fetch_missing_flares()  # (their fetch gave way to the look for that image)
            return
        self._beyond = (way, since, tried + 1)
        half = self._range_of_one(since, source, wider=6 ** (tried + 1))
        self._load_helioviewer(source, since, *half)

    def _nothing_in(self, request, plan):
        """The range has no image. For one image: to the nearest one there is;
        for a movie: where that is, and a way to it."""
        source, nearest = request.source, plan.nearest_outside
        if self._beyond is not None:
            way, since, tried = self._beyond
            self._beyond = None
            self._look_further(source, way, since, tried)
            return
        if not self.movie and nearest is not None and self._hopped is None:
            self.set_time(nearest)
            self.load()
            self._hopped = request.at or middle(request.start, request.end)
            return
        self._hopped = self._before = None
        where = outside_note(plan.start, plan.end, nearest)
        self._leave_lwa()
        self.loader.release()
        self.plan, self.loaded = plan, request
        self._take_frames([])
        self.view.set_frame(None)
        self.band.set_plan(plan)
        text = f"Helioviewer has no {source.name} images {'in this range' if self.movie else 'of this time'}" + (f"\n{where}." if where else "")
        if where:
            self._show_message(text, "Go to it", lambda: self.look_for(nearest))
        else:
            self._show_message(text)
        self._say_movie()
        self._refresh_controls()

    def _take_frames(self, frames, notes=None):
        """``frames`` are the ones looked at from now on, none of them yet. The
        picture stays until the first of them has come."""
        self.playback.pause()
        self.frames = frames
        self.frame_notes = notes or {}
        self.current = None
        self._diff_cache.clear()
        self.view.reset_limb_check()
        self._find_base()
        self._tell()

    # ------------------------------------------------------------ one image

    def _fetch(self, indexes, ahead=False):
        """Fetch these frames of the list, in this order; with ``ahead`` nobody
        waits for them, and nothing is said."""
        plan = FewPlan.of(self.plan, indexes)
        if not plan.order():
            return
        self._replacing = True  # (one that is on its way for another time is given up)
        self.loader.start(plan, at=self.frames[self.current].observed if self.current is not None else None)
        self._replacing = False
        self._ahead = ahead
        self.loading = not ahead
        if ahead:
            self.end_job("frames")
        else:
            frame = self.frames[indexes[0]]
            self.begin_job("frames", f"Fetching {self.source_name()} of {frame.observed:%H:%M:%S}…", self.cancel_loading)

    def _fetch_ahead(self):
        """The next image the way one steps, before it is asked for."""
        if self.movie or self.lwa_mode or not self._way or self.current is None or self.loader.busy:
            return
        after = self.current + self._way
        if 0 <= after < len(self.frames) and self.frames[after].state == PLANNED:
            self._fetch([index for index in (after, self._reference_of(after)) if index is not None], ahead=True)

    def step_frame(self, direction, to_end=False):
        """The next image (1) or the one before (-1); past the end of the list
        of a single image on to what comes there."""
        if self.current is None:
            return
        self._way = direction
        if self.movie or to_end or 0 <= self.current + direction < len(self.frames):
            self.band.step_frame(direction, to_end)
            return
        source, since = self.loaded.source, self.frames[self.current].observed
        if direction > 0 and datetime.utcnow() - since < timedelta(seconds=source.cadence):
            self.say("This is the latest image")
            return
        self._beyond = (direction, since, 0)
        self._stop_everything()
        self._load_helioviewer(source, since, *self._range_of_one(since, source))

    # ------------------------------------------------------------ a movie

    def _begin_movie(self):
        """The movie's strip comes; what is shown stays until its images do."""
        if self.frames and not self.movie:
            self._before = dataclasses.replace(self.loaded, at=self._time_sought()), self.plan, self.events_rows
        self._enter_movie()

    def _enter_movie(self):
        self.movie = True
        self.strip.show()
        self.movie_btn.hide()
        self._bar_rule.hide()
        self.column.movie.set_open(True, remember=False)
        self._say_movie()

    def make_movie(self, play=False):
        """All the images of the range instead of the one: its strip comes, and
        they are fetched, those nearest to the one shown first."""
        if self._at_start() or self.movie or self.current is None and not self.frames and self.plan is None:
            return
        self._begin_movie()
        self._play_soon = play
        if self.selected_source() is None or not isinstance(self.selected_source(), catalog.Source):
            return
        start, end = self._fields()
        if self._matches(start, end) and not self._unreached:
            if not self._show_look():  # (they are in the look that a movie has already)
                self._download(self.plan, self.current)
                self._load_goes(self.plan.start, self.plan.end)
                if play:
                    self._play_soon = False
                    self.playback.play()
        else:
            self.load()

    def _about_shown(self):
        """The span of a movie goes about the time looked at: also once one has
        stepped on from the one that the window was opened at."""
        shown, span, source = self._time_shown(), self.span_seconds(), self.selected_source()
        start, end = self._fields()
        if shown is None or span == CUSTOM or None in (start, end) or not isinstance(source, catalog.Source):
            return
        there = start <= shown < end if span is None else abs((shown - middle(start, end)).total_seconds()) <= max(source.cadence, SAME_SPAN_S)
        if not there:
            start, end = self.range_about(self._time_sought())
            if not start <= shown <= end:  # (nothing was there: the image is from further away)
                start, end = self.range_about(shown)
            self.set_range(start, end)

    def _matches(self, start, end) -> bool:
        """Whether the list of times known is that of the movie."""
        plan = self.plan
        return bool(
            plan is not None and plan.frames and self.loaded.movie
            and (plan.start, plan.end, plan.step_s) == (start, end, self.step_seconds())
        )

    def one_image(self):
        """Back to the one image, larger than those of a movie."""
        if not self.movie:
            return
        was_lwa = self.lwa_mode
        if self.lwa_loader is not None or was_lwa:
            self._stop_everything()
        elif self.loader.busy:
            self.loader.cancel()
        self._leave_movie()
        if was_lwa:  # (that is a movie by nature: to the instrument used before)
            self.select_named(self._last_instrument())
            self.load()
        elif self.current is not None and not self._show_look():
            self.show_frame(self.current)
            self._fetch_missing_flares()  # (the strip that said so has gone)

    def _leave_movie(self):
        """Its strip goes."""
        self.playback.pause()
        self.movie, self._before, self._play_soon = False, None, False
        self._show_jobs()
        self.strip.hide()
        self.movie_btn.show()
        self._show_tools()
        self.column.movie.set_open(False, remember=False)
        self._say_movie()
        self._refresh_controls()
        self.view.setFocus()

    def _last_instrument(self) -> str:
        return self.loaded.source.name if self.loaded is not None else DEFAULT_INSTRUMENT

    def _say_movie(self):
        """What a movie takes: in its block, on its button, and in its strip."""
        start, end = self._fields()
        block, source = self.column.movie, self.selected_source()
        if start is None or end is None or range_problem(start, end) or source is None:
            block.tell("")
            return
        if not isinstance(source, catalog.Source):
            block.tell("" if self.movie else "Its frames come every 10 to 60 s", "" if self.movie else "Make a movie")
            self._say_strip()
            return
        view = self.plan.view if self.movie and self.plan is not None else self._view_of_movie()
        if self._matches(start, end):
            count = len(self.plan.downloads)
            gap = typical_gap([frame.observed for frame in self.plan.downloads]) or source.cadence
            many = f"{count:,} images"
        else:
            gap = max(self.step_seconds() or 0, source.cadence)
            count = max(1, int((end - start).total_seconds() // gap))
            many = f"About {count:,} images"
        said = f"{many}, one every {cadence_text(gap)}, {megabytes(count, view.width, view.height)}"
        if self.movie:  # (its strip says it)
            block.tell("")
            self._say_strip()
            return
        block.tell(f"{span_text(start, end)}\n{said}", "Make a movie")
        self.movie_btn.setToolTip(f"Make a movie (Space): {span_text(start, end)}, {said[0].lower()}{said[1:]}\nThe block Movie at the right has the span")

    def _view_of_movie(self) -> View:
        """The view that a movie would have now."""
        was, self.movie = self.movie, True
        try:
            return self.request_view()
        finally:
            self.movie = was

    def _say_strip(self):
        """In the strip: what the movie is of, and how much of it is missing."""
        if not self.movie:
            return
        name, link = self.source_name() if self.frames else self.selected_name(), None
        wanted = [frame for frame in self.frames if frame.duplicate_of is None]
        failed = [frame.error for frame in wanted if frame.state == FAILED]
        ready = sum(frame.state == READY for frame in wanted)
        text, tone, notes = name, None, []
        if self.lwa_mode:
            count = len(self.frames)
            text = f"{name} · {span_text(self.frames[0].observed, self.frames[-1].observed)} · {count:,} frames at their own times"
            if count == 1:
                text = f"{name} · {self.frames[0].observed:%Y-%m-%d %H:%M:%S} UTC · 1 frame at its own time"
            notes = list(self.lwa_notes)
        elif self.plan is not None and self.frames:
            text = plan_summary(name, self.plan, self.loader.memory_bytes)
        if wanted and not self.loading and ready < len(wanted):
            each = "frames" if self.lwa_mode else "images"
            if ready + len(failed) < len(wanted):  # it was stopped
                short = f"{ready:,} of {len(wanted):,} {each} are in" + (f", {len(failed):,} failed" if failed else "")
                link = ("Load the rest", self.retry_failed)
            else:
                many = f"{len(failed):,} of {len(wanted):,}" if ready else f"All {len(wanted):,}"
                short = f"{many} {each} failed: {max(set(failed), key=failed.count)}"
                tone, link = "warning" if ready else "error", ("Try again", self.retry_failed)
            text = f"{short} · {text}"
        text = " · ".join([text, *notes])
        self.strip.say(text, tone or ("warning" if any("not confirmed" in note for note in notes) else None), link, LINK_TIPS.get(link[0], "") if link else "")

    def _download(self, plan, index=None):
        """Fetch what ``plan`` orders, nearest the frame looked at first."""
        self.loading = True
        self._ahead = False
        index = self.current if index is None else index
        order = plan.order()
        if order:
            self.begin_job("frames", f"Fetching {len(order):,} images", self.cancel_loading)
        self._replacing = True
        self.loader.start(plan, at=self.frames[index].observed if index is not None else None)
        self._replacing = False

    def retry_failed(self):
        """Fetch what the last load did not bring: the list of images, the
        frames that failed or were never asked for, and the flares."""
        if self.lwa_mode:
            self._stop_everything()
            self._load_lwa(*self._lwa_request)
            return
        if self.plan is None or not self.frames:
            self.load()
            return
        self.banner.hide()
        self._fetch_missing_flares()
        if not self.movie:
            self.show_frame(self.current if self.current is not None else 0)
            return
        retry = RetryPlan.of(self.plan)
        if not retry.order():
            return
        self._download(retry)
        self.band.refresh()
        if self.current is not None:
            self.show_frame(self.current)

    def cancel_loading(self):
        """Stop the fetching; the images that are in are kept."""
        self.end_job("frames")
        if self.lwa_loader is not None:
            self._abandon_lwa(self.lwa_loader)
            self.lwa_loader = None
            if self._lwa_known:
                self._lwa_over(cancelled=True)
            else:
                self.loading = False
                self._load_given_up()
                if not self.frames:
                    self._show_message("Stopped", "Look again", self.load)
            return
        if self.loader.busy:
            self.loader.cancel()  # its finished(True) says the rest

    def _on_frame_ready(self, frame):
        if self._gone() or self.lwa_mode:
            return
        self.band.refresh()
        if self.current is None:
            self.band.set_current(frame.index)
        elif frame.index == self.current or frame.index == self._reference_of(self.current):
            self.show_frame(self.current)

    def _reference_of(self, index) -> Optional[int]:
        """The frame subtracted from frame ``index`` in the difference mode
        on: the base, or the frame before that has another image (one that
        failed is passed over); None when there is nothing to subtract."""
        mode = self.diff_mode()
        if mode == "None" or index is None or not self.frames:
            return None
        if mode == "Running":
            return frame_before(self.frames, index, self._to_be_had)
        same = self.frames[index].observed == self.frames[self.diff_base_index].observed
        return None if same else self.diff_base_index

    def _to_be_had(self, frame) -> bool:
        """Whether ``frame`` has its image, or gets one."""
        return frame.state in (READY, LOADING) or (not self.movie and not self.lwa_mode and frame.state == PLANNED)

    def _on_frame_failed(self, frame):
        if self._gone() or self.lwa_mode:
            return
        self.band.refresh()
        if frame.index == self.current and self.movie:
            self.show_frame(frame.index)

    def _on_progress(self, done, failed, total):
        if self._gone() or self.lwa_mode or not self.movie:
            return
        text = f"Fetching {total:,} images" + (f", {failed:,} failed" if failed else "")
        self.update_job("frames", text, done + failed, total)

    def _on_finished(self, cancelled):
        if self._gone() or self.lwa_mode or self._replacing:
            return
        self.loading = False
        self.end_job("frames")
        self.band.refresh()
        if not self.movie:
            self._one_came(cancelled)
            return
        before, self._before = self._before, None
        failed = [frame.error for frame in self.frames if frame.state == FAILED]
        if before is not None and not cancelled and len(failed) > 0.9 * len(self.frames):
            # Nothing to speak of came: the one image again
            request, plan, events = before
            self._leave_movie()
            self._take_plan(request, same_times(plan, plan.view, request.layers), events=events, known=True)
            self._warn(f"{max(set(failed), key=failed.count)}: the movie cannot be made now", retry=self.make_movie)
            return
        self._find_base()  # (the base may be among those that did not come)
        self._say_strip()
        if self.current is not None:
            self.show_frame(self.current)

    def _one_came(self, stopped):
        """The one image is in, or it failed, or was stopped: then back to the
        one in view, with why."""
        ahead, self._ahead = self._ahead, False
        if self.current is None or ahead:
            return
        wanted = [index for index in (self.current, self._reference_of(self.current)) if index is not None]
        missing = next((self.band.original(index) for index in wanted if not self.band.is_ready(index)), None)
        if missing is None:
            self._fetch_ahead()
            return
        shown = self._shown[1] if self._shown is not None else None
        back = shown is not None and any(frame is shown for frame in self.frames)
        what = f"The image of {missing.observed:%H:%M:%S} could not be fetched"
        if back and missing.index != shown.index:
            self.band.set_current(shown.index)
        if not back:  # (the one in view, if any, is of another instrument or field)
            text, verb = ("Stopped", "Look again") if stopped else (f"{what}\n{missing.error}.", "Try again")
            self._show_message(text, verb, self.retry_failed)
        elif not stopped:
            self._warn(f"{what}: {missing.error}", retry=lambda: self.go_to(missing.observed), about="image")

    def _ready(self, index) -> bool:
        if index is None or not 0 <= index < len(self.frames):
            return False
        return self.band.is_ready(index)

    # ------------------------------------------------------------ events and GOES

    def _fetch_missing_flares(self):
        """Once more, if the images shown are without their flares and nobody is fetching them."""
        if self.plan is not None and self.frames and self.events_rows is None and self.events_thread is None:
            self._fetch_events(self.plan.start, self.plan.end)

    def _drop_events_fetch(self):
        if self.events_thread is not None:
            self.events_thread.cancel()
            _park(self.events_thread)
            self.events_thread = None

    def _fetch_events(self, start, end):
        self.events_rows = None
        self.view.set_events([])
        if self._warned_of == "flares":
            self.banner.hide()
        self.band.set_events_note("Finding flares…")
        thread = EventsFetch(start, end)  # no parent: it may outlive the window, parked until it ends
        thread.done.connect(lambda rows, error, t=thread: self._events_came(t, rows, error))
        self.events_thread = thread
        thread.start()

    def _events_came(self, thread, rows, error):
        if self._gone() or thread is not self.events_thread:
            return
        _park(thread)
        self.events_thread = None
        if error:
            self.band.set_events_note(f"The flares could not be fetched: {error}")
            if not self.movie and self.view.overlays["events"] and self.view.earth_view and self.banner.isHidden():  # (a movie's strip has that note)
                self._warn(f"The active regions and flares could not be fetched: {error}", retry=self._fetch_missing_flares, about="flares")
            return
        self._events_known(rows, thread.start_time, thread.end_time)

    def _events_known(self, rows, start, end):
        self.events_rows = rows
        self.band.set_events(rows, hv.event_gap(start, end))
        self.view.set_events(rows)

    def _load_goes(self, start, end):
        """Solar Activity's saved GOES curves of the days the range touches, if any."""
        curves = {}
        day = start.date()
        while day <= end.date():
            try:
                flux = noaa_cache._noaa_cache.load_goes_day(day)
            except Exception as e:  # a lane, never in the way of the load
                logger.info("No GOES curve for %s: %s", day, e)
                flux = None
            if flux:
                curves[day] = flux
            day += timedelta(days=1)
        self.band.set_goes(curves)

    # ------------------------------------------------------------ OVRO-LWA

    def _load_lwa(self, entry, at, start, end, step, movie_day=None):
        """OVRO-LWA's frames between ``start`` and ``end`` (or all of
        ``movie_day``'s movie), at their own times, by a thread of its own."""
        request = (entry, at, start, end, step, movie_day)
        self.loading = True
        self._lwa_known = False
        self.begin_job("frames", "Asking OVRO-LWA for the movie…", self.cancel_loading)
        if not self.frames:
            self._show_message("")
        loader = lwa.LwaMovieLoader(lwa.view_of(entry), start, end, interval=step or lwa.LEAST_CADENCE, side=self.frame_width(), movie_day=movie_day)
        self.lwa_loader = loader
        loader.stage.connect(lambda text, done, total, l=loader: self._on_lwa_stage(l, text, done, total))
        loader.planned.connect(lambda plan, l=loader: self._on_lwa_planned(l, request, plan))
        loader.range_found.connect(lambda first, last, l=loader: self._on_lwa_range(l, first, last))
        loader.frame_ready.connect(lambda idx, image, l=loader: self._on_lwa_frame(l, idx, image))
        loader.failed.connect(lambda text, l=loader: self._on_lwa_failed(l, text, request))
        loader.done.connect(lambda l=loader: self._on_lwa_done(l))
        loader.start()

    def _leave_lwa(self):
        """Helioviewer's images have their coordinates (OVRO-LWA's have none:
        nothing is drawn over them, and nothing read off)."""
        self.lwa_mode, self.lwa_entry = False, None
        self.view.set_coordinates_known(True)

    def _current_lwa(self, loader):
        return not self._gone() and loader is self.lwa_loader

    def _on_lwa_stage(self, loader, text, done, total):
        if not self._current_lwa(loader):
            return
        self.update_job("frames", text, done if total else 0, total or 0)

    def _on_lwa_planned(self, loader, request, plan):
        """The frames to come, at their own times, take the place of the ones
        shown: the band knows them all."""
        if not self._current_lwa(loader):
            return
        entry, at = request[:2]
        self._lwa_known, self._lwa_request, self._before = True, request, None
        self.loader.release()  # Helioviewer's frames go: the movie has a budget of its own
        self.plan = None
        self.lwa_mode, self.lwa_entry = True, entry
        self.lwa_notes = (["Times not confirmed: the movie's frames do not match its frame list"] if plan.clip else []) + list(plan.notes)
        self.view.set_coordinates_known(False)
        self.view.set_observer("")
        self.diff_mode_name = "None"
        self._take_frames(*lwa_frames(plan, lwa.view_of(entry)))
        self.band.set_goes({})
        self.band.set_events_note("")
        self.view.set_events([])
        self.band.set_frames(self.frames)
        self._refresh_controls()
        self._say_movie()
        when = at or self.frames[0].observed
        nearest = min(self.frames, key=lambda f: abs((f.observed - when).total_seconds()))
        self._sought = nearest, when
        self.band.set_current(nearest.index)
        if self.current is None:
            self.show_frame(nearest.index)
        self._focus = None

    def _on_lwa_range(self, loader, first, last):
        """One day's movie: Start and End become its first and last frames,
        so the next load asks for what is shown."""
        if not self._current_lwa(loader):
            return
        start = first.replace(microsecond=0)
        end = last.replace(microsecond=0) + timedelta(seconds=1 if last.microsecond else 0)
        if end > start:
            self._check_span(CUSTOM)
            self.set_range(start, end, focus=self._focus)
            self._remember(start, end)

    def _on_lwa_frame(self, loader, index, image):
        if not self._current_lwa(loader) or not 0 <= index < len(self.frames):
            return
        frame = self.frames[index]
        frame.pixmap = QPixmap.fromImage(image)
        frame.state = READY
        self.band.refresh()
        if self.current is None:
            self.band.set_current(index)
        elif index == self.current:
            self.show_frame(index)

    def _on_lwa_failed(self, loader, text, request):
        if not self._current_lwa(loader):
            return
        self.lwa_loader = None
        _park(loader)
        if self._lwa_known:
            self._lwa_over(cancelled=False, error=text)
            return
        self.loading = False
        self.end_job("frames")
        what, _, advice = text.rstrip(".").partition(". ")  # (what happened, then what to do)
        if self.frames:
            self._load_given_up()
            self._warn(f"{what}: {self._still()}", advice, retry=lambda: self._ask_lwa_again(request))
        else:
            self._show_message(f"{what}\n{advice}." if advice else what, "Try again", lambda: self._ask_lwa_again(request))

    def _ask_lwa_again(self, request):
        """``request`` once more: the controls went back to what is shown."""
        entry, at, start, end, _step, self.target.movie_day = request
        self.select_named(entry[0])
        self.set_range(start, end, at)
        self.load()

    def _on_lwa_done(self, loader):
        if not self._current_lwa(loader):
            return
        self.lwa_loader = None
        _park(loader)
        self._lwa_over(cancelled=False)

    def _lwa_over(self, cancelled, error=""):
        """No more of the movie's frames come: what is in stays."""
        self.loading = False
        for frame in self.frames:
            if frame.state != READY:
                frame.state = PLANNED
        self.end_job("frames")
        self._say_strip()
        if error:
            ready = sum(1 for frame in self.frames if frame.state == READY)
            self.strip.say(f"{ready:,} of {len(self.frames):,} frames are in. {error}", "error", ("Try again", self.retry_failed), LINK_TIPS["Try again"])
        self.band.refresh()
        if self.current is not None:
            self.show_frame(self.current)

    @staticmethod
    def _abandon_lwa(loader):
        """Hear no more from ``loader``, kill its ffmpeg and let it end alone."""
        for signal in (loader.stage, loader.planned, loader.range_found, loader.frame_ready, loader.failed, loader.done):
            try:
                signal.disconnect()
            except TypeError:
                pass
        loader.stop()
        _park(loader)

    # ------------------------------------------------------------ showing an image

    def _pixmap_of(self, frame) -> Optional[QPixmap]:
        """The frame's image: OVRO-LWA's from the frame, Helioviewer's from the
        loader (None while one dropped from memory is read again)."""
        if self.lwa_mode:
            pixmap = frame.pixmap
            if pixmap is None and frame.duplicate_of is not None and 0 <= frame.duplicate_of < len(self.frames):
                pixmap = self.frames[frame.duplicate_of].pixmap
            return pixmap
        return self.loader.pixmap_of(frame)

    def show_frame(self, index):
        """Frame ``index`` in the middle: its picture, or why there is none;
        without a movie it is fetched if it is not there."""
        if not 0 <= index < len(self.frames):
            return
        self.current = index
        frame = self.frames[index]
        if not self.lwa_mode:
            self.loader.set_current(index)
        self._tell()
        if not self.movie:
            self._about_shown()
            if self._fetch_shown(index):
                return
        pixmap = self._pixmap_of(frame)
        if pixmap is None:
            self._show_missing(frame, self.band.original(index).state)
            return
        shown, note = self._with_difference(index, pixmap)
        if shown is None:
            if note or self.view.frame is None:
                self._show_message(note)
            return  # (no note: the image to subtract is on its way from disk, the frame before stays until then)
        if self._warned_of == "image":
            self.banner.hide()
        self._shown = (self.source_name(), frame)
        self.view.set_name(self.source_name(), f"{frame.observed:%Y-%m-%d %H:%M:%S} UTC", *self._minus(index))
        self.view.set_frame(frame if frame.pixmap is shown else dataclasses.replace(frame, pixmap=shown), difference=shown is not pixmap)
        self.well.setCurrentWidget(self.view)
        self._show_tools()
        self._zoom_changed(self.view)
        self._refresh_controls()
        self._fetch_ahead()

    def _fetch_shown(self, index) -> bool:
        """Fetch what the picture of frame ``index`` needs and has not, if
        anything; whether it is on its way."""
        wanted = [i for i in (index, self._reference_of(index)) if i is not None]
        states = [self.band.original(i).state for i in wanted]
        if all(state == READY for state in states):
            if self._ahead and self.loader.busy:
                pass  # (the next one, quietly)
            elif self.loader.busy:
                self.loader.cancel()  # one that nobody waits for any more
            return False
        if not all(state in (READY, LOADING) for state in states):
            self._fetch(wanted)
        elif self._ahead:  # it comes already: now somebody waits for it
            self._ahead = False
            self.begin_job("frames", f"Fetching {self.source_name()} of {self.frames[index].observed:%H:%M:%S}…", self.cancel_loading)
        if self.view.frame is None:
            self._show_message("")
        return True

    def _show_missing(self, frame, state):
        """Why frame ``frame`` has no picture, in its place."""
        if state == FAILED:
            error = self.band.original(frame.index).error
            self._show_message(f"This image could not be fetched\n{error}.", "" if self.loading else "Try again", self.retry_failed)
        elif state == LOADING and self._in_view() and self._shown[0] == self.source_name() and self._shown[1].observed == frame.observed:
            pass  # (it is in view, in the size that it had alone or in the field before)
        elif state == LOADING:
            self._show_message("Reading this frame…" if self.lwa_mode else "This image is on its way…")
        elif state == READY and not self.lwa_mode and self.loader.rereading(frame):
            if self.view.frame is None:
                self._show_message("Reading this image…")
            # (else the frame before stays for the moment this one takes from disk)
        else:
            self._show_message("This image was not fetched", "" if self.loading else "Load the rest", self.retry_failed)

    def _show_message(self, text, verb="", retry=None, details=None):
        """In the picture's place what is the matter, the first line of ``text``,
        and what more there is to say, the second; with a button ``verb`` that
        does ``retry``, and at request the ``details`` of an error."""
        for label, line in zip((self.message_label, self.advice_label), text.partition("\n")[::2]):
            label.setText(line)
            label.setVisible(bool(line))
        self._retry = retry
        self.frame_retry_link.setText(verb)
        self.frame_retry_link.setToolTip(LINK_TIPS.get(verb, ""))
        self.frame_retry_link.setVisible(bool(verb))
        self.details_text.setPlainText(details or "")
        self.details_text.hide()
        self.details_link.setText("Show details")
        self.details_link.setVisible(bool(details))
        self.well.setCurrentWidget(self.message)
        self._show_tools()
        self._refresh_controls()

    def _toggle_details(self):
        shown = self.details_text.isHidden()
        self.details_text.setVisible(shown)
        self.details_link.setText("Hide details" if shown else "Show details")

    def _in_view(self) -> bool:
        """Whether there is a picture to look at, and no message in its place."""
        return self.view.frame is not None and self.well.currentWidget() is self.view

    def _refresh_controls(self):
        """What can be done with what is shown; what cannot says why."""
        if not hasattr(self, "pages"):
            return
        lwa_shown = self.lwa_mode and bool(self.frames)
        self._offer(self.movie_btn, "" if self._in_view() else NO_PICTURE)
        self._refresh_saving()
        self.column.field.setVisible(not lwa_shown)
        self.column.difference.setVisible(not lwa_shown)
        self.column.second.setVisible(not lwa_shown)
        self._offer_overlays()
        self._refresh_use()
        self._show_tools()

    def _refresh_saving(self):
        nothing = "" if self._in_view() else NO_PICTURE
        for button in (self.save_split.button, self.save_split.arrow):
            self._offer(button, nothing)
        self._offer(self.strip.save_button, nothing or self.still_saving())

    @staticmethod
    def _offer(button, why_not):
        """``button`` works, or is off with ``why_not`` as its tooltip."""
        if button.isEnabled():
            button.setProperty("tip", button.toolTip())
        button.setEnabled(not why_not)
        button.setToolTip(why_not or button.property("tip") or "")

    # ------------------------------------------------------------ difference

    def set_diff_mode(self, mode):
        if mode not in DIFF_MODES or self.lwa_mode and mode != "None":
            return
        if mode == "Base = radio time" and self.mark is None:
            return
        self.diff_mode_name = mode
        self._find_base()
        if self.current is not None:
            self.show_frame(self.current)
        self._say_difference()

    def cycle_diff_mode(self):
        if self.lwa_mode or self.current is None:
            self.say(NO_DIFFERENCE if self.lwa_mode else NO_PICTURE)
            return
        modes = self.column.difference.modes()
        self.set_diff_mode(modes[(modes.index(self.diff_mode_name) + 1) % len(modes)])

    def set_base_here(self):
        """The image shown is subtracted from all the others."""
        if self.current is None:
            return
        if not self._ready(self.current):
            self.say("This image is not there yet, to subtract it from the others")
            return
        self.diff_mode_name = "Base"
        self._base_time = self.frames[self.current].observed
        self._find_base()
        self.show_frame(self.current)

    def _find_base(self):
        """The base among the frames that have an image or are to get one:
        the one nearest the radio image's time, or the time last set by "The
        image shown now" when the range holds it, else the first."""
        when = self._base_time
        if self.diff_mode_name == "Base = radio time" and self.mark is not None:
            when = self.mark[1]
        elif when is not None and self.frames and not self.frames[0].observed <= when <= self.frames[-1].observed:
            when = None
        there = [frame for frame in self.frames if self._to_be_had(frame)] or self.frames
        self.diff_base_index = there[0].index if there else 0
        if when is not None and there:
            self.diff_base_index = min(there, key=lambda f: abs((f.observed - when).total_seconds())).index

    def _minus(self, index) -> tuple:
        """The line that says which image is subtracted, if one is."""
        subtracted = self._reference_of(index)
        return () if subtracted is None else (f"minus {self.frames[subtracted].observed:%H:%M:%S}",)

    def _say_difference(self):
        """In its block, what the greys say."""
        block, note = self.column.difference, ""
        mode = self.diff_mode()
        if mode != "None" and self.current is not None and self.frames:
            subtracted = self._reference_of(self.current)
            if subtracted is not None:
                note = f"Lighter than grey: brighter than at {self.frames[subtracted].observed:%H:%M:%S}"
            elif mode == "Base":
                note = "This is the image that is subtracted from the others"
        first = next((frame.index for frame in self.frames if self._to_be_had(frame)), 0)
        chosen = self.diff_mode_name == "Base" and self.diff_base_index != first
        block.show_mode(self.diff_mode_name, note, f"{self.frames[self.diff_base_index].observed:%H:%M:%S}" if chosen else "")

    def diff_mode(self) -> str:
        """(For the exports.) "None", "Running" or "Base"."""
        return "Base" if self.diff_mode_name.startswith("Base") else self.diff_mode_name

    def diff_base(self) -> int:
        return self.diff_base_index

    def _with_difference(self, index, pixmap):
        """``(pixmap to show, note)``: the difference from the frame
        ``_reference_of`` gives, memoised; None and why there is none yet."""
        mode = self.diff_mode()
        if mode == "None":
            return pixmap, ""
        ref_index = self._reference_of(index)
        if ref_index is None:
            return None, "This is the image that is subtracted from the others\nGo to another one to see what changed." if mode == "Base" else "There is no earlier image to subtract"
        key = (self.band.original(index).index, mode, ref_index)
        held = self._diff_cache.get(key)
        if held is not None:
            self._diff_cache.move_to_end(key)
            return held, ""
        subtracted = self.frames[ref_index]
        reference = self._pixmap_of(subtracted)
        if reference is None:
            if self.band.original(ref_index).state == READY:
                return None, ""
            return None, f"The image of {subtracted.observed:%H:%M:%S} UTC, to subtract from this one, has not come yet"
        image = difference_image(pixmap.toImage(), reference.toImage())
        if image is None:
            return pixmap, ""
        result = QPixmap.fromImage(image)
        self._diff_cache[key] = result
        while len(self._diff_cache) > DIFF_CACHE:
            self._diff_cache.popitem(last=False)
        return result, ""

    # ------------------------------------------------------------ playing and stepping

    def toggle_play(self):
        if self.movie:
            self.playback.toggle()
        else:
            self.make_movie(play=True)

    def _fps_changed(self, fps):
        self.column.movie.show_speed(fps)
        self.settings.setValue(KEY.format("fps"), fps)

    def fps(self) -> int:
        return self.playback.fps

    def first_frame(self):
        self.step_frame(-1, to_end=True)

    def prev_frame(self):
        self.step_frame(-1)

    def next_frame(self):
        self.step_frame(1)

    def last_frame(self):
        self.step_frame(1, to_end=True)

    def step_flare(self, way):
        """To the image nearest the peak of the next flare, or of the one before."""
        if not self.band.flare_peaks():
            self._fetch_missing_flares()
            self.say("Finding the flares…" if self.events_thread is not None else "No flare is known in this range")
            return
        self.band.step_flare(way, ready_only=self.movie)

    # ------------------------------------------------------------ zoom and the box

    def zoom_in(self):
        self.view.zoom_in()

    def zoom_out(self):
        self.view.zoom_out()

    def fit(self):
        self.view.fit()

    def actual_size(self):
        self.view.actual_size()

    def _zoom_changed(self, view):
        self.zoom_label.setText(view.zoom_text())

    def _show_tools(self):
        """What the pointer is at and the zoom are there with a picture, and
        rest while a message has its place."""
        shown = self.view.frame is not None
        for widget in (self.zoom_row, self.readout):
            widget.setVisible(shown)
        self._bar_rule.setVisible(shown and not self.movie)
        self.zoom_row.setEnabled(self._in_view())
        self.readout.set_image_shown(self._in_view())

    def toggle_box(self):
        """A box is to be drawn round the part of the picture to show, or not after all."""
        if self.view.reframing:
            self.view.cancel_reframe()
        elif self.lwa_mode:
            self.say(NO_REGION)
        elif not self._in_view() or self.view.frame_geometry is None:
            self.say(NO_PICTURE)
        else:
            self.playback.pause()
            self.view.start_reframe()

    def _reframe_requested(self, region):
        self._set_field(DRAWN, region)
        self._show_look()

    def _escape(self):
        if self.view.reframing:
            self.view.cancel_reframe()
        elif self.band.axis.moves.cancel():
            pass
        elif self.list.clear_field():
            pass
        elif self.band.axis.zoomed:
            self.band.axis.whole_day()

    # ------------------------------------------------------------ into the viewer, and to other windows

    def _refresh_use(self):
        """What the accented button does: the picture under the radio image;
        beside an image that is one of the Sun itself; or as it is, with none
        open. Without a viewer it is not there."""
        opener, source = self.opener(), self.plan.source if self.plan is not None else None
        viewer = use.main_window(opener) is not None
        pane = use.pane_of(opener) if viewer else None
        image = self.open_image if pane is not None and getattr(pane, "imagename", "") else None
        far = source is not None and not source.near_earth
        way = "tab" if image is None else "under" if image.kind == "radio" and not far else "beside"
        words, icon, tip = {
            "under": ("Put under my image", "combine", "The picture under the radio image, in one figure: the radio image shows as contours or colours over it"),
            "beside": ("Open beside my image", "columns-2", "The two images in one tab, side by side"),
            "tab": ("Open in SolarViewer", "image", "The archive's image of this time, with its coordinates, in a tab of its own"),
        }[way]
        nothing = (
            "OVRO-LWA's pictures have no coordinates to place them by" if self.lwa_mode
            else NO_PICTURE if not self._in_view() else ON_ITS_WAY if self.fetching_fits else ""
        )
        if way != self._use_way:
            self._use_way = way
            self.use_split.button.setText(words)
            set_icon(self.use_split.button, icon, ink="on_accent")
        self.use_split.button.setToolTip(tip)
        self.use_split.button.setProperty("tip", tip)
        self.use_split.setVisible(viewer)
        self.beside_btn.setToolTip("The two images in one tab, side by side, both in Solar X and Y")
        self.beside_btn.setVisible(way == "under")
        self._offer(self.use_split.button, nothing or (use.why_not_beside(opener) if way == "beside" else ""))
        self._offer(self.use_split.arrow, nothing)
        self._offer(self.beside_btn, nothing or (use.why_not_beside(opener) if way == "under" else ""))

    def use_main(self):
        """What the accented button says."""
        if self._use_way == "under":
            self._use(use.put_under, kind="corona" if self.plan.source.sees_corona else "euv")
        else:
            self._use(use.open_beside if self._use_way == "beside" else use.open_as_new_tab)

    def use_beside(self):
        self._use(use.open_beside)

    def work_changed(self):
        """Something is being saved or fetched for the viewer, or no longer."""
        if not self._gone() and not self._closing:
            self._refresh_use()
            self._refresh_saving()

    def did_not_come(self, what, error, again):
        plain = hv.plain_error(error)
        self._warn(f"{what} did not come: {plain}", hv.advice(error), str(error) if str(error) != plain else None, again, about="image")

    def not_saved(self, what, why, again):
        notice_of(self).hide()  # (it can say that the one before was saved)
        self._warn(f"The {what} could not be saved: {why}", retry=again, about="file", verb="Save elsewhere…")

    def _other_window(self, launch):
        """``launch(parent, when)`` opens another window on the time of the picture."""
        when = self._time_shown() or self._focus
        if when is not None:
            launch(use.main_window(self.opener()) or self, when)

    def show_solar_activity(self):
        from .noaa_events import show_noaa_events_viewer

        self._other_window(show_noaa_events_viewer)

    def show_radio_spectra(self):
        from .radio_data_downloader import launch_gui

        self._other_window(lambda parent, when: launch_gui(parent, initial_datetime=when))

    def show_science_data(self):
        from .solar_data_downloader import launch_gui

        self._other_window(lambda parent, when: launch_gui(parent, initial_datetime=when))

    # ------------------------------------------------------------ what the exports ask

    def export_frames(self):
        return list(self.frames)

    def current_frame_index(self):
        return self.current or 0

    def source_name(self):
        """What the frames show: the instrument, and the one laid over it."""
        if self.loaded is not None and self.loaded.overlay is not None and not self.lwa_mode:
            return f"{self.instrument_name()} + {self.loaded.overlay[0].name}"
        return self.instrument_name()

    def instrument_name(self):
        if self.lwa_mode:
            return self.lwa_entry[0]
        if self.plan is not None:
            return self.plan.source.name
        return self.selected_name() or "Helioviewer"

    def band_zoom(self):
        axis = self.band.axis
        if not axis.zoomed or not self.movie:
            return None
        return axis.datetime_of(axis.start), axis.datetime_of(axis.end)

    def overlay_painter(self):
        """``fn(painter, frame, width, height)``: the overlays as the view draws
        them, for that frame's geometry; None when none is on."""
        drawn = [name for name, on in self.view.overlays.items() if on and name != "label"]
        if self.lwa_mode or not drawn or self.view.overlay_scene() is None:
            return None
        paint = hvw.overlay_painter(self.view)
        template = self.view.overlay_scene()

        def painter_fn(painter, frame, width, height):
            geometry = hvw.Geometry.of_frame(frame)
            scene = dataclasses.replace(template, geometry=geometry, observed=frame.observed)
            paint(painter, QRectF(0, 0, width, height), scene)

        return painter_fn

    def frame_note(self, frame):
        return self.frame_notes.get(frame.index, "")

    def file_prefix(self):
        return "ovro" if self.lwa_mode else "helioviewer"

    def images_note(self):
        if self.lwa_mode:
            return "OVRO-LWA daily movie frames (NJIT); times from the movie's frame list"
        return None

    def frames_are_helioviewer(self):
        return not self.lwa_mode

    def original_side(self) -> Optional[int]:
        """How many pixels across the archive's own images are, by the first one's record."""
        record = self.plan.closest if self.plan is not None else None
        return max(record.width or 0, record.height or 0) or None if record is not None else None

    # ------------------------------------------------------------ the window

    def activity_area(self):
        """Where a pill and a toast say what is going on: over the picture."""
        return getattr(self, "well", None) or super().activity_area()

    def closeEvent(self, event):
        if self._closing:  # closed once already: there is nothing left to stop
            event.accept()
            return
        if not self.may_close():
            event.ignore()
            return
        self._closing = True
        for timer in (self._soon, self._look_soon, self._strength):
            timer.stop()
        self.playback.pause()
        self._drop_planner()
        if self.lwa_loader is not None:
            self._abandon_lwa(self.lwa_loader)
            self.lwa_loader = None
        self._drop_events_fetch()
        _park(self.sources_thread)
        self.loader.close(wait_ms=0)  # a request under way is parked, not waited for
        self.leave_work()
        self._jobs.clear()
        if self._pill is not None:
            self._pill.finish()
            self._pill = None
        # The frames go now: the theme's hold on the window can outlast it
        self.view.set_frame(None)
        self.frames = []
        self.plan = self._shown = self.open_image = None
        self._diff_cache.clear()
        if self.testAttribute(Qt.WA_DeleteOnClose):
            theme_manager.unregister_owner(self)
        QTimer.singleShot(0, partial(_open_windows.pop, self, None))  # (not while Qt is closing it)
        super().closeEvent(event)


def main():
    """The command heliobrowser."""
    import sys

    from .crash_handler import look_after
    from .ui.app import create_app
    from .ui.qt_exit import close_on_interrupt
    from .utils.command_line import command, utc

    parser = command(
        "Images of the Sun (Helioviewer): what SDO, SOHO, STEREO and others saw at a time",
        "  heliobrowser                     # Choose a day and an instrument\n"
        "  heliobrowser 2023-03-10          # An image of that day, and a movie of it for the asking\n"
        "  heliobrowser 2023-03-10T13:25    # The image nearest to that time",
    )
    parser.add_argument("time", nargs="?", type=utc, help="A date, or a time (UTC), whose nearest image is shown at once")
    args = parser.parse_args()
    app = create_app(args.theme)
    asked = {"at": args.time}
    if args.time is not None and not isinstance(args.time, datetime):
        midnight = datetime.combine(args.time, time())
        asked = {"start": midnight, "end": midnight + timedelta(days=1)}
    window = open_helioviewer(**asked)  # (kept, or it would go again)
    look_after(window, "the Images of the Sun window")
    close_on_interrupt(window)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
