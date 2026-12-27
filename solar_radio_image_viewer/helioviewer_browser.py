"""
The Helioviewer browser: solar images of a time range, from Helioviewer's
archive (or OVRO-LWA's daily movie), shown one frame at a time with a
coordinate frame over them and a time band under them.

The window is a companion to the radio image it was opened from: it opens on
that image's UTC time, marks it on the band, boxes its field on the frames,
and can hand a frame back to the viewer. It belongs to the SolarViewer main
window, not to that image: closing the image's tab, or the Solar activity
window it was opened from, leaves it open. Every time shown is the archive's
own observed time, never the time asked for. Nothing here opens a message
box: what is running is one line in the header, beside Cancel.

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
from PyQt5.QtCore import QPointF, QRectF, QSettings, QSize, QThread, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QIcon, QKeySequence, QPainter, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QShortcut,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import helioviewer_api as hv
from . import helioviewer_catalog as catalog
from . import helioviewer_lwa as lwa
from . import helioviewer_use as use
from . import helioviewer_view as hvw
from .helioviewer_data import FAILED, LOADING, MOST_WIDTH, PLANNED, READY, Frame, Plan, View, frame_before, plan_frames
from .helioviewer_export import HelioviewerExportMixin, difference_image
from .helioviewer_loader import FrameLoader, memory_note
from .helioviewer_timeline import EventsFetch, FrameBand, HelioAxis, Playback, offset_text
from .noaa_events import cache as noaa_cache
from .noaa_events.day_axis import GOES_COLOUR, GUTTER
from .noaa_events.widgets import ElidedLabel, set_source_note, source_note
from .ui.activity import ActivityLabel
from .ui.app import SETTINGS
from .ui.date_picker import attach_date_picker
from .ui.geometry import fit_to_screen
from .ui.icons import launcher_icon, themed_icon, transport_icon
from .ui.styles import FONT_META, FONT_SMALL, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, set_hand_cursor, set_mono, set_tone, theme_manager, themed
from .ui.widgets import Ground, empty_note, kicker, link_button, segmented, vrule
from .utils.saved_settings import saved
from .video.ui.progress import WorkDialog

logger = logging.getLogger(__name__)

TITLE = "Helioviewer browser"
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
CUSTOM = "custom"  # the span of a range typed into Start and End
# (label, compact label, seconds each side of the time; None: the whole UTC day; CUSTOM: as typed)
SPANS = (
    ("±15 min", "±15m", 900),
    ("±30 min", "±30m", 1800),
    ("±1 h", "±1h", 3600),
    ("±3 h", "±3h", 10800),
    ("Day", "Day", None),
    ("Custom", "Custom", CUSTOM),
)
MOST_RANGE = timedelta(hours=HelioAxis.MAX_SPAN)  # the longest range: what the time band can show
BOTH = "both"  # Start and End were both typed into
# (label, compact label, seconds between frames; None: every image the archive has)
STEPS = (("Every image", "All", None), ("1 min", "1m", 60), ("5 min", "5m", 300), ("15 min", "15m", 900), ("1 h", "1h", 3600))
DIFF_MODES = ("None", "Running", "Base", "Base = radio time")
FPS_CHOICES = Playback.FPS
NOTE_MS = 5000  # how long a note holds the activity line
LINK_NOTE_MS = 15000  # a note with a link ("Show in folder") stays longer
DIFF_CACHE = 48  # difference pixmaps kept, by (frame, mode, base)
PNG_BYTES_PER_PIXEL = 1.2  # about what a screenshot takes on the wire
WIDTH_STEP = 100  # px between the widths frames are asked at
FAR_S = 3600  # an image this far from the time asked for is said to be far
DEFAULT_INSTRUMENT = "AIA 171"
OVERLAY_OPACITY = 60  # % when a second layer is added
SOURCE_ROLE, GROUP_ROLE, DIM_ROLE, NOTE_ROLE = Qt.UserRole, Qt.UserRole + 1, Qt.UserRole + 2, Qt.UserRole + 3
NAMES_LEAST = 136  # px the list keeps for the names: "GOES CCOR-1" and shorter
SHOWS_USUAL = "White light · 3.7 to 30 solar radii"  # the longest of what the instruments show, but for KCor's
LIST_WIDTH = 520  # px, the left column at first: names and what the instruments show in full
LIST_LEAST = 170  # px, the least height of the list: six instruments
WELL_LEAST = 240  # px, that of the image: its labels still have room
FIELD_ROOM = 52  # px a time field takes beside its text: its margins and the calendar button
MESSAGE_WIDTH = 600  # px, the widest line of a message in the image's place
LINK_TIPS = {"Try again": "Ask again for what did not come", "Load the rest": "Download the images that are not in yet"}
HELIOVIEWER_NOTE = (
    'Images: <a href="https://helioviewer.org/">Helioviewer.org</a> · events: HEK via Helioviewer · '
    "times are the archive's records"
)
LWA_NOTE = (
    'Images: <a href="https://ovsa.njit.edu/lwa/">OVRO-LWA</a> daily movie (NJIT), not Helioviewer · '
    "times are the movie's frame list"
)
KEY = "helioviewer/browser/{}"
LWA_ORIGIN = "ovro-lwa"  # Frame.origin of the movie's frames: no Helioviewer geometry, link or archive image
# Why a control is off for them
NO_DIFFERENCE = (
    "Not for OVRO-LWA: its frames switch between original and refraction corrected images, "
    "so a difference would show the switch, not the Sun"
)
NO_REGION = "Not for OVRO-LWA: its frames come whole, with no coordinates to pick a region by"
NO_LINK = "Not from Helioviewer: the movie's frames have no view there"
NARROW_WIDTH = 1100  # under this the band does without its flare lane
ICON_BUTTON_LEAST = 18 + 2 * SPACE_XS + 4  # px: an icon button never squeezed under its icon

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


def parse_field(text) -> Optional[datetime]:
    """``2024-05-14 16:15:00`` (seconds and the time optional) as a datetime,
    also as a header or a message has it to copy (``2024-05-14T16:15:00.352Z``,
    ``2024-05-14 16:15 UTC``); or None."""
    text = re.sub(r"\s*(UTC?|Z)$", "", (text or "").strip())
    text = re.sub(r"(?<=:\d\d)\.\d*$", "", re.sub(r"(?<=\d)T(?=\d)", " ", text))
    for fmt in (TIME_FORMAT, "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def cadence_text(seconds) -> str:
    """``36 s``, ``12 min``, ``1 h``."""
    seconds = max(1, int(round(seconds)))
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 90 * 60:
        return f"{round(seconds / 60):g} min"
    hours = seconds / 3600
    return f"{hours:.1f}".rstrip("0").rstrip(".") + " h"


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
        images += f" ({repeats:,} repeated at this step)"
    parts.append(images)
    parts.append(megabytes(count, plan.view.width, plan.view.height))
    if plan.message:
        if len(plan.frames) >= hv.MOST_JPX_FRAMES and gap:
            parts.append(f"Helioviewer gives at most {hv.MOST_JPX_FRAMES} frames: every {cadence_text(gap)}")
        else:
            parts.append(plan.message)
    note = memory_note(plan) if budget is None else memory_note(plan, budget)
    if note:
        parts.append(note)
    return " · ".join(parts)


def far_note(at: datetime, nearest: Optional[datetime]) -> str:
    """``Nearest image is 35 d earlier than asked`` when the archive's nearest
    image is over ``FAR_S`` from the time asked for, else ""."""
    if nearest is None:
        return ""
    offset = (nearest - at).total_seconds()
    if abs(offset) <= FAR_S:
        return ""
    size = offset_text(abs(offset))[1:]
    return f"Nearest image is {size} {'earlier' if offset < 0 else 'later'} than asked"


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


def pane_time(opener) -> Optional[datetime]:
    """The observation time of the image pane the browser was opened from, or None."""
    pane = use.pane_of(opener)
    reader = getattr(pane, "_observation_datetime", None)
    if reader is None:
        return None
    try:
        when = reader()
    except Exception as e:
        logger.warning("Could not read the image's time: %s", e)
        return None
    if when is not None and not isinstance(when, datetime):
        when = datetime.combine(when, time())
    return when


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


# ---------------------------------------------------------------- the band with a GOES lane


class HelioBand(FrameBand):
    """The time band with, under its lanes, the GOES 1–8 Å curve of the
    range's day(s) when Solar Activity has saved it (no fetch here)."""

    GOES = 44  # px: room for the curve and the class letters beside it

    def __init__(self, axis=None, parent=None, inset=SPACE_L):
        self.goes = {}  # date -> one value per minute, None in a gap
        super().__init__(axis, parent, inset)

    def set_goes(self, curves):
        """``{day: flux}`` for the days the range touches; empty for no lane."""
        self.goes = {day: list(flux) for day, flux in (curves or {}).items() if flux}
        self._set_height()

    def _set_height(self):
        super()._set_height()
        if getattr(self, "goes", None):
            self.setFixedHeight(self.height() + self.GOES)

    def _goes_points(self):
        """``[(hours, value)]`` of the curve inside the band's range, in order."""
        points = []
        for day in sorted(self.goes):
            base = (day - self.axis.day).days * 24
            for minute, value in enumerate(self.goes[day]):
                hours = base + minute / 60
                if value is not None and value > 0 and self.axis.first <= hours <= self.axis.last:
                    points.append((hours, value))
                elif points and points[-1] is not None:
                    points.append(None)  # a gap
        return points

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.goes:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        palette = theme_manager.palette
        left, right = self.axis.x_of(self.axis.start, self), self.axis.x_of(self.axis.end, self)
        top = self.height() - 2 - self.GOES
        painter.setFont(self._font(FONT_SMALL))
        painter.setPen(QColor(palette["text_secondary"]))
        painter.drawText(QRectF(self.inset, top, GUTTER - SPACE_S, self.LANE), Qt.AlignVCenter, "GOES 1–8 Å")
        points = self._goes_points()
        values = [v for p in points if p is not None for v in (p[1],)]
        area = QRectF(left, top, right - left, self.GOES)
        if not values:
            painter.drawText(area, Qt.AlignCenter, "No GOES data in this range")
            painter.end()
            return
        low = math.floor(math.log10(min(values)))
        high = max(math.ceil(math.log10(max(values))), low + 2)
        y_of = lambda value: top + self.GOES - 1 - (math.log10(value) - low) / (high - low) * (self.GOES - 2)
        painter.setFont(self._font(FONT_META, mono=True))
        last_label_y = None
        for name, power in (("A", -8), ("B", -7), ("C", -6), ("M", -5), ("X", -4)):
            if low <= power <= high:
                y = y_of(10.0 ** power)
                painter.setPen(QPen(QColor(palette["plot_grid"]), 1, Qt.DotLine))
                painter.drawLine(QPointF(left, y), QPointF(right, y))
                # The letter beside its line, kept inside the lane and clear of the one before
                label_y = min(max(y, top + 6), top + self.GOES - 6)
                if last_label_y is None or abs(label_y - last_label_y) >= 11:
                    painter.setPen(QColor(palette["text_faint"]))
                    painter.drawText(QRectF(left - 14, label_y - 7, 11, 14), Qt.AlignRight | Qt.AlignVCenter, name)
                    last_label_y = label_y
        painter.save()
        painter.setClipRect(area)
        painter.setPen(QPen(QColor(GOES_COLOUR), 1.2))
        run = []
        for point in points:
            if point is None:
                if run:
                    painter.drawPolyline(QPolygonF(run))
                run = []
            else:
                run.append(QPointF(self.axis.x_of(point[0], self), y_of(point[1])))
        if run:
            painter.drawPolyline(QPolygonF(run))
        painter.restore()
        painter.end()


# ---------------------------------------------------------------- the instrument list


class SourceTree(QTreeWidget):
    """The instruments, grouped by observatory. A Ctrl+click on an entry
    asks for it as the composite's second layer instead of selecting it."""

    overlay_picked = pyqtSignal(object)  # the item
    resized = pyqtSignal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def mousePressEvent(self, event):
        item = self.itemAt(event.pos())
        if event.button() == Qt.LeftButton and event.modifiers() & Qt.ControlModifier and item is not None and item.data(0, SOURCE_ROLE):
            self.overlay_picked.emit(item)
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if not event.modifiers() & Qt.ControlModifier:  # (that is the second layer's click, twice)
            super().mouseDoubleClickEvent(event)


class SourceDelegate(QStyledItemDelegate):
    """Group rows in the strong text, the second and third columns muted, an
    instrument without images of the day dimmed: by role, so a theme change
    repaints them without touching the items."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        palette = theme_manager.palette
        if index.data(GROUP_ROLE):
            option.font.setBold(True)
            option.palette.setColor(option.palette.Text, QColor(palette["text_strong"]))
        elif index.data(DIM_ROLE):
            option.palette.setColor(option.palette.Text, QColor(palette["disabled"]))
        elif index.column() > 0:
            option.palette.setColor(option.palette.Text, QColor(palette["text_secondary"]))
        if index.column() == 2 and index.data(NOTE_ROLE):
            option.font.setPointSizeF(FONT_META)


# ---------------------------------------------------------------- the window


class HelioviewerBrowser(HelioviewerExportMixin, QMainWindow):
    """Images of a time range: the header picks its Start and End (a span
    fills them about a time) and the step, the list the instrument, Load
    finds the frames and downloads them, nearest the time of interest first;
    the band seeks, the footer plays, compares, reframes, zooms and exports.
    ``opener`` is the widget it was opened from; the window is owned by the
    main window that widget is in, and closes with that one only."""

    time_chosen = pyqtSignal(object)  # the user chose a time on the band (a datetime)

    def __init__(self, opener=None, target: Optional[Target] = None, loader: Optional[FrameLoader] = None, settings: Optional[QSettings] = None):
        super().__init__(use.main_window(opener) if opener is not None else None)
        self._opener = weakref.ref(opener) if opener is not None else None
        self.setWindowTitle(TITLE)
        self.target = target or Target()
        self.settings = settings if settings is not None else QSettings(*SETTINGS)
        # What is loaded
        self.sources: List[catalog.Source] = []
        self.instruments_problem = ""
        self.plan: Optional[Plan] = None
        self.loaded: Optional[Request] = None  # what ``plan`` answers
        self.frames: List[Frame] = []
        self.loaded_text, self.loaded_tone = "", None  # the summary of the frames, before how many came
        self.frame_notes = {}  # index -> what the stamp says after the time (OVRO-LWA's movie)
        self.current: Optional[int] = None
        self.loading = False
        self.lwa_mode = False  # the frames shown are OVRO-LWA's
        self.lwa_notes: List[str] = []
        self._lwa_known = False  # the frames of the movie load under way are known, and shown
        self._lwa_request = None  # what ``_load_lwa`` was asked for the frames shown
        self._range_shown = None  # the Start and End that the frames shown are of
        self.region: Optional[hvw.Region] = None  # the reframed field, None for the full one
        self.overlay: Optional[Tuple[catalog.Source, int]] = None  # the composite's second layer and its opacity
        self.radio_fov = self.target.fov
        self.events_rows = None
        self.diff_mode_name = "None"
        self.diff_base_index = 0
        self._base_time: Optional[datetime] = None  # what "Set base here" chose, for the loads to come too
        self._diff_cache: "OrderedDict[tuple, QPixmap]" = OrderedDict()
        self._compact = False
        self._footer_compact = 0  # which footer labels are short (_footer_short)
        self._jobs = OrderedDict()
        self._closing = False
        self._close_after_export = False
        self._instrument = self.target.instrument or ""  # what the list selects when its entries come
        self._prompting = False  # the well says what a Load would bring (_show_empty)
        # The range: what Start and End last held, what the user typed since,
        # and the time of interest in it (its frame is the one shown first)
        self._filled = (None, None)
        self._length: Optional[timedelta] = None
        self._typed = None  # the one field typed into, BOTH, or None
        self._focus: Optional[datetime] = None
        self._go_to: Optional[datetime] = None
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

        self._build_ui()
        self._setup_shortcuts()
        themed(self, self._restyle)
        set_hand_cursor(self)
        fit_to_screen(self, 1600, 1000)
        self._restore_settings()
        self._apply_target()
        self.load_instruments()

    def opener(self):
        """The widget the browser was opened from: an image pane, the main
        window, Solar activity. Once that has gone, the main window (whose
        current image then counts), or None for a browser without one."""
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
        central = Ground()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = self._build_header()
        layout.addWidget(self.header)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.addWidget(self._build_left())
        self.splitter.addWidget(self._build_image_column())
        self.splitter.setStretchFactor(1, 1)
        page = QVBoxLayout()
        page.setContentsMargins(SPACE_L, SPACE_S, SPACE_L, SPACE_S)  # (both columns clear of the footer)
        page.setSpacing(SPACE_S)
        page.addWidget(self.splitter, 1)
        layout.addLayout(page, 1)

        self.footer = self._build_footer()
        layout.addWidget(self.footer)
        self.source_line = source_note(HELIOVIEWER_NOTE)
        self.source_line.setContentsMargins(SPACE_L, SPACE_XS, SPACE_L, SPACE_S)
        layout.addWidget(self.source_line)
        # The band takes the keys nothing else uses, from the start: Space plays
        central.heir = self.band
        self.band.setFocus()

    def _build_header(self):
        top = QFrame()
        top.setObjectName("DayHeader")
        # The window may be dragged narrower than the row's full labels: the
        # labels shorten (_fit_labels) and the window stops where the short ones end
        top.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        themed(top, lambda palette: top.setStyleSheet(
            f"QFrame#DayHeader {{ background-color: {palette['surface']}; border: none;"
            f" border-bottom: 1px solid {palette['divider']}; }}"
        ))
        column = QVBoxLayout(top)
        column.setContentsMargins(0, SPACE_M, 0, SPACE_S)
        column.setSpacing(SPACE_S)

        row = QHBoxLayout()
        row.setContentsMargins(SPACE_L, 0, SPACE_L, 0)
        row.setSpacing(SPACE_S)
        row.addWidget(self._step_button("fd_back.svg", "Earlier by the length of the range (Alt+Left)", -1))
        self.start_edit = self._time_field(
            "Start", "The images start here, UTC: YYYY-MM-DD HH:MM:SS",
            now=("Until now", "Moves the whole range, so that it ends now", self._until_now))
        row.addWidget(self.start_edit)
        self.to_label = QLabel("–")
        self.to_label.setObjectName("Hint")
        row.addWidget(self.to_label)
        self.end_edit = self._time_field("End", "The images end here, UTC: YYYY-MM-DD HH:MM:SS")
        row.addWidget(self.end_edit)
        row.addWidget(self._step_button("fd_forward.svg", "Later by the length of the range (Alt+Right)", 1))
        self.from_image_btn = QPushButton("From image")
        self.from_image_btn.setToolTip("Centre the range on the time of the image open in SolarViewer")
        self.from_image_btn.clicked.connect(self.from_image)
        self.from_image_btn.setVisible(self.parent() is not None)
        row.addWidget(self.from_image_btn)
        row.addSpacing(SPACE_XS)
        self.span_label = QLabel("Span")
        self.span_label.setObjectName("Hint")
        row.addWidget(self.span_label)
        self.span_group, self.span_buttons = self._choice(SPANS, "This far each side of the middle of the range, or of the time just typed")
        self.span_buttons[-2].setToolTip("The whole UTC day of the middle of the range, or of the time just typed")
        self.span_buttons[-1].setToolTip("The range as typed into Start and End")
        self.span_group.buttonToggled.connect(self._span_toggled)
        self.span_group.buttonClicked.connect(self._span_clicked)
        row.addWidget(segmented(self.span_buttons))
        row.addSpacing(SPACE_XS)
        self.step_label = QLabel("Step")
        self.step_label.setObjectName("Hint")
        row.addWidget(self.step_label)
        self.step_group, self.step_buttons = self._choice(STEPS, "One frame per step, the archive's image nearest each; Every image keeps them all")
        self.step_group.buttonClicked.connect(lambda button: self._ask_for_load(f"Step: {STEPS[self.step_group.id(button)][0]}"))
        row.addWidget(segmented(self.step_buttons))
        row.addStretch()
        column.addLayout(row)

        line = QHBoxLayout()
        line.setContentsMargins(SPACE_L, 0, SPACE_L, 0)
        line.setSpacing(SPACE_S)
        self.summary_label = ElidedLabel("")
        line.addWidget(self.summary_label, 1)
        self.activity_line = ActivityLabel()
        self.activity_line.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.activity_line.hide()
        line.addWidget(self.activity_line, 1)
        self.note_link = link_button("")
        self.note_link.hide()
        line.addWidget(self.note_link)
        self.retry_link = link_button("Try again", lambda: self._summary_slot())  # the summary's own link
        self.retry_link.hide()
        line.addWidget(self.retry_link)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setToolTip("Stop what is said at the left; the images that are in stay")
        self.cancel_btn.clicked.connect(self.cancel_latest_job)
        self.cancel_btn.hide()
        line.addWidget(self.cancel_btn)
        self.load_btn = QPushButton("Load")
        self.load_btn.setObjectName("PrimaryButton")
        self.load_btn.setToolTip("Find the images and download them (Ctrl+L, or Enter outside a control)")
        self.load_btn.clicked.connect(self.load)
        line.addWidget(self.load_btn)
        column.addLayout(line)

        self._note_timer = QTimer(self)
        self._note_timer.setSingleShot(True)
        self._note_timer.timeout.connect(self._note_over)
        self._note_link_slot = None
        self._summary_slot = None
        return top

    def _time_field(self, name, tip, now=None):
        """Start or End: a time typed or picked, Return loads. ``now`` is the
        calendar's button for that (see attach_date_picker)."""
        field = QLineEdit()
        field.setAccessibleName(f"{name} time, UTC")
        field.setToolTip(tip)
        field.setPlaceholderText("YYYY-MM-DD HH:MM:SS")
        # Room for a whole time and the calendar button, and little more:
        # there are two of them
        set_mono(field, small=True)
        room = field.fontMetrics().horizontalAdvance("0000-00-00 00:00:00") + FIELD_ROOM
        field.setMinimumWidth(room)
        field.setMaximumWidth(room + 32)
        # The calendar shades the days to the range's other end
        attach_date_picker(field, lambda _text: self._fields_committed(), band=lambda: self._other_end(field), now=now)
        field.editingFinished.connect(self._fields_committed)
        field.returnPressed.connect(self.load)
        return field

    def _step_button(self, icon, tip, direction):
        button = QPushButton()
        button.setObjectName("IconOnlyNBGButton")
        button.setIconSize(QSize(18, 18))
        button.setMinimumWidth(ICON_BUTTON_LEAST)
        self._explain(button, tip)
        themed(button, lambda palette: button.setIcon(QIcon(themed_icon(icon))))
        button.clicked.connect(lambda: self.step_range(direction))
        return button

    def _choice(self, rows, tip):
        """Checkable buttons for ``rows`` of (label, compact label, value) in one exclusive group."""
        group = QButtonGroup(self)
        group.setExclusive(True)
        buttons = []
        for i, (label, short, _value) in enumerate(rows):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.setProperty("labels", (label, short))
            group.addButton(button, i)
            buttons.append(button)
        buttons[0].setChecked(True)
        return group, buttons

    def _build_left(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, SPACE_S, 0)
        layout.setSpacing(SPACE_S)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter instruments (Ctrl+F)")
        self.filter_edit.setToolTip("Words of the name, the observatory or what it shows: 171, stereo, corona (Enter loads the first one listed)")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._filter_typed)
        self.filter_edit.returnPressed.connect(self._filter_entered)
        layout.addWidget(self.filter_edit)
        self.filter_note = QLabel("No instrument has these words")
        self.filter_note.setObjectName("Hint")
        self.filter_note.hide()
        layout.addWidget(self.filter_note)

        self.tree = SourceTree()
        self.tree.setMinimumHeight(LIST_LEAST)
        self.tree.setHeaderLabels(["Instrument", "Shows", "Cadence"])
        self.tree.setColumnCount(3)
        header = self.tree.header()
        # The name column is sized to the names (a group's spanned title would widen it): see _size_columns
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        header.setStretchLastSection(False)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        # The column of what an instrument shows gives way, cut short with an ellipsis, rather than a scrollbar
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree.setTextElideMode(Qt.ElideRight)
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(SPACE_L)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setItemDelegate(SourceDelegate(self.tree))
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        self.tree.overlay_picked.connect(self._overlay_picked)
        self.tree.itemDoubleClicked.connect(self._item_double_clicked)
        self.tree.setToolTip("Double-click an instrument to load it; Ctrl+click another to lay it over as a second layer")
        self.tree.resized.connect(self._size_columns)
        self.lwa_group = None
        layout.addWidget(self.tree, 1)

        # Said when the list is not the one Helioviewer gave
        self.instruments_note = QWidget()
        note = QHBoxLayout(self.instruments_note)
        note.setContentsMargins(0, 0, 0, 0)
        note.setSpacing(SPACE_S)
        self.instruments_note_label = QLabel("")
        self.instruments_note_label.setObjectName("Hint")
        self.instruments_note_label.setWordWrap(True)
        note.addWidget(self.instruments_note_label, 1)
        ask_again = link_button("Try again", self.load_instruments)
        ask_again.setToolTip("Ask Helioviewer for its instruments again")
        note.addWidget(ask_again, 0, Qt.AlignTop)
        self.instruments_note.hide()
        layout.addWidget(self.instruments_note)

        # The composite's second layer
        self.overlay_chip = QFrame()
        self.overlay_chip.setObjectName("Surface")
        chip = QHBoxLayout(self.overlay_chip)
        chip.setContentsMargins(9, 5, 7, 5)
        chip.setSpacing(SPACE_S)
        self.overlay_label = QLabel("")
        self.overlay_label.setObjectName("Hint")
        chip.addWidget(self.overlay_label)
        self.opacity_slider = QSlider(Qt.Horizontal)
        self.opacity_slider.setRange(20, 100)
        self.opacity_slider.setValue(OVERLAY_OPACITY)
        self.opacity_slider.setToolTip("How strongly the second layer shows (20–100%)")
        self.opacity_slider.valueChanged.connect(self._opacity_changed)
        chip.addWidget(self.opacity_slider, 1)
        self.opacity_label = QLabel(f"{OVERLAY_OPACITY}%")
        self.opacity_label.setObjectName("DetailMono")
        chip.addWidget(self.opacity_label)
        self.overlay_remove = link_button("Remove", self.remove_overlay)
        self.overlay_remove.setToolTip("Load the instrument alone again")
        chip.addWidget(self.overlay_remove)
        self.overlay_chip.hide()
        layout.addWidget(self.overlay_chip)

        layout.addSpacing(SPACE_XS)
        layout.addWidget(kicker("Field of view"))
        self.fov_group = QButtonGroup(self)
        self.fov_group.setExclusive(True)
        self.fov_buttons = []
        presets = list(catalog.FOV_PRESETS) + [("Radio map", None)]
        for i, (label, arcsec) in enumerate(presets):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setProperty("labels", (label, label))
            button.setToolTip(
                "The field of the radio image this browser was opened from" if arcsec is None
                else f"{arcsec / hv.RSUN_ARCSEC:.1f} solar radii across: {hvw.arcsec_text(arcsec)} from 1 AU"
            )
            self.fov_group.addButton(button, i)
            self.fov_buttons.append(button)
        self.fov_buttons[0].setChecked(True)
        self._preset = 0  # the one that counts when no region is asked for
        self.fov_group.buttonClicked.connect(self._preset_clicked)
        self.fov_buttons[-1].setVisible(self.radio_fov is not None)
        self.fov_row = segmented(self.fov_buttons)
        layout.addWidget(self.fov_row)
        line = QHBoxLayout()
        line.setSpacing(SPACE_S)
        self.fov_hint = QLabel("")
        self.fov_hint.setObjectName("Hint")
        self.fov_hint.setWordWrap(True)
        self.fov_hint.hide()
        line.addWidget(self.fov_hint, 1)
        self.full_field_link = link_button("Back to full field", self.back_to_full_field)
        self.full_field_link.setToolTip("Load the preset's field again, in place of the region")
        self.full_field_link.hide()
        line.addWidget(self.full_field_link)
        layout.addLayout(line)

        layout.addSpacing(SPACE_XS)
        self.view = hvw.FrameView(settings=self.settings)
        self.toggles = hvw.OverlayToggles(self.view)
        self.toggles.set_radio_available(self.radio_fov is not None)
        layout.addWidget(self.toggles)
        return panel

    def _build_image_column(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(SPACE_S, 0, 0, 0)
        layout.setSpacing(SPACE_S)

        caption = QHBoxLayout()
        caption.setSpacing(SPACE_S)
        self.filter_edit.ensurePolished()
        caption.addStrut(self.filter_edit.sizeHint().height())  # (level with the filter; the image, with the list)
        self.caption_name = ElidedLabel("")
        self.caption_name.setObjectName("SectionTitle")
        caption.addWidget(self.caption_name, 1)
        self.caption_time = QLabel("")
        self.caption_time.setObjectName("Mono")
        caption.addWidget(self.caption_time)
        self.caption_offset = QLabel("")
        self.caption_offset.setObjectName("DetailMono")
        self.caption_offset.setProperty("muted", "true")
        caption.addWidget(self.caption_offset)
        self.diff_hint = QLabel("")
        self.diff_hint.setObjectName("DetailMono")
        self.diff_hint.hide()
        caption.addWidget(self.diff_hint)
        self.set_base_link = link_button("Set base here", self.set_base_here)
        self.set_base_link.hide()
        caption.addWidget(self.set_base_link)
        caption.addSpacing(SPACE_S)
        self.caption_count = QLabel("")
        self.caption_count.setObjectName("Meta")
        caption.addWidget(self.caption_count)
        layout.addLayout(caption)

        self.well = QStackedWidget()
        self.well.setMinimumHeight(WELL_LEAST)
        self.well.addWidget(self.view)
        self.message = QFrame()
        self.message.setObjectName("ImageWell")
        column = QVBoxLayout(self.message)
        column.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        column.addStretch()
        self.message_label = empty_note("")
        self.message_label.setMaximumWidth(MESSAGE_WIDTH)
        column.addLayout(self._centred(self.message_label))
        self.message_activity = ActivityLabel()
        self.message_activity.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.message_activity.hide()
        column.addWidget(self.message_activity, 0, Qt.AlignCenter)
        # What a request came back with, in full: shown where the message is, to be read or copied
        self.details_text = QPlainTextEdit()
        self.details_text.setReadOnly(True)
        self.details_text.setMaximumSize(MESSAGE_WIDTH, 110)
        self.details_text.hide()
        column.addLayout(self._centred(self.details_text))
        links = QHBoxLayout()
        links.addStretch()
        self.details_link = link_button("Show details", self._toggle_details)
        self.details_link.setToolTip("What the request came back with, in full")
        self.details_link.hide()
        links.addWidget(self.details_link)
        self.frame_retry_link = link_button("Try again", self.retry_failed)
        self.frame_retry_link.hide()
        links.addWidget(self.frame_retry_link)
        self.go_link = link_button("Go to that image", self.go_to_nearest)
        self.go_link.hide()
        links.addWidget(self.go_link)
        links.addStretch()
        column.addLayout(links)
        column.addStretch()
        self.well.addWidget(self.message)
        layout.addWidget(self.well, 1)

        self.readout = hvw.Readout(self.view)
        layout.addWidget(self.readout)
        self.band = HelioBand()
        self.band.current_changed.connect(self.show_frame)
        self.band.cursor_set.connect(self._cursor_set)
        layout.addWidget(self.band)

        self.view.zoom_changed.connect(lambda _scale: self._zoom_changed())
        self.view.frame_changed.connect(self._show_tools)
        self.view.frame_step.connect(self.band.step_frame)
        self.view.reframe_requested.connect(self._reframe_requested)
        self.view.reframe_ended.connect(self._reframe_ended)
        self.view.set_radio_field(self.radio_fov, self._radio_label())
        return panel

    @staticmethod
    def _centred(widget):
        """A row with ``widget`` in the middle, up to its greatest width."""
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(widget, 1000)
        row.addStretch(1)
        return row

    def _build_footer(self):
        bar = QFrame()
        bar.setObjectName("CanvasBar")
        bar.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(SPACE_M, 6, SPACE_M, 6)
        layout.setSpacing(SPACE_S)

        self.transport_buttons = []
        buttons = []
        for attribute, kind, tip, slot in (
            ("first_btn", "first", "First frame (Shift+[, Home)", self.first_frame),
            ("prev_btn", "previous", "Previous frame ([, or Left on the image)", self.prev_frame),
            ("play_btn", "play", "Play (P, Space)", self.toggle_play),
            ("next_btn", "next", "Next frame (], or Right on the image)", self.next_frame),
            ("last_btn", "last", "Last frame (Shift+], End)", self.last_frame),
        ):
            button = QPushButton()
            button.setObjectName("IconOnlyNBGButton")
            button.setIconSize(QSize(16, 16))
            button.setMinimumWidth(ICON_BUTTON_LEAST)
            self._explain(button, tip)
            button.clicked.connect(slot)
            setattr(self, attribute, button)
            self.transport_buttons.append((button, kind))
            buttons.append(button)
        layout.addWidget(segmented(buttons))
        self.playback = Playback(self.band)
        self.playback.changed.connect(self._playing_changed)
        self.playback.fps_changed.connect(self._fps_changed)
        self.fps_group = QButtonGroup(self)
        self.fps_group.setExclusive(True)
        self.fps_buttons = []
        for fps in FPS_CHOICES:
            button = QPushButton(str(fps))
            button.setCheckable(True)
            button.setToolTip(f"{fps} frame{'s' if fps != 1 else ''} a second (> and < change the speed)")
            self.fps_group.addButton(button, fps)
            self.fps_buttons.append(button)
        self.fps_group.buttonClicked.connect(lambda button: self.playback.set_fps(self.fps_group.id(button)))
        layout.addWidget(segmented(self.fps_buttons))
        self.fps_label = QLabel("fps")
        self.fps_label.setObjectName("Meta")
        layout.addWidget(self.fps_label)
        self._check_fps(self.playback.fps)

        layout.addWidget(vrule())
        self.diff_group = QButtonGroup(self)
        self.diff_group.setExclusive(True)
        self.diff_buttons = []
        for i, mode in enumerate(DIFF_MODES):
            button = QPushButton(mode)
            button.setCheckable(True)
            button.setProperty("labels", (mode, {"Base = radio time": "Base=radio"}.get(mode, mode)))
            self.diff_group.addButton(button, i)
            self.diff_buttons.append(button)
        self.diff_buttons[0].setChecked(True)
        self.diff_buttons[0].setToolTip("The frames as they are (D cycles the modes)")
        self.diff_buttons[1].setToolTip("Each frame minus the image before it")
        self.diff_buttons[2].setToolTip("Each frame minus a base frame")
        self.diff_buttons[3].setToolTip("Each frame minus the one nearest the radio image's time")
        self.diff_buttons[3].setVisible(self.target.mark is not None)
        self.diff_group.buttonClicked.connect(lambda button: self.set_diff_mode(DIFF_MODES[self.diff_group.id(button)]))
        self.diff_row = segmented(self.diff_buttons)
        layout.addWidget(self.diff_row)
        self.reframe_btn = QPushButton("Reframe")
        self.reframe_btn.setCheckable(True)
        self.reframe_btn.setToolTip("Drag a box on the image to load that region at full detail (G)")
        self.reframe_btn.toggled.connect(self._reframe_toggled)
        layout.addWidget(self.reframe_btn)
        layout.addStretch()

        self.zoom_buttons = []
        cluster = []
        for icon, tip, slot in (("zoom_in.png", "Zoom in (+)", self.zoom_in),):
            cluster.append(self._zoom_button(icon, tip, slot))
        self.zoom_label = QLabel("")
        self.zoom_label.setObjectName("Meta")
        self.zoom_label.setAlignment(Qt.AlignCenter)
        self.zoom_label.setMinimumWidth(self.zoom_label.fontMetrics().horizontalAdvance("0000%"))
        self.zoom_label.setToolTip("Image pixels to screen pixels")
        cluster.append(self.zoom_label)
        cluster.append(self._zoom_button("zoom_out.png", "Zoom out (-)", self.zoom_out))
        cluster.append(self._zoom_button("reset.png", "Fit the frame to the window (R)", self.fit))
        self.zoom_row = segmented(cluster)
        keep = self.zoom_row.sizePolicy()
        keep.setRetainSizeWhenHidden(True)  # (its place is counted from the start: _fit_labels)
        self.zoom_row.setSizePolicy(keep)
        layout.addWidget(self.zoom_row)

        self.save_btn = QPushButton("Save frame…")
        self.save_btn.setProperty("labels", ("Save frame…", "Save…"))
        self.save_btn.setToolTip("Save the frame as shown, or without the overlays and the difference, as a PNG with a JSON record of what it is (Ctrl+S)")
        self.save_btn.clicked.connect(self.save_current_frame)
        layout.addWidget(self.save_btn)
        self.export_btn = QPushButton("Export…")
        self.export_btn.setToolTip("The frames as an MP4, a GIF or PNG files (Ctrl+E)")
        self.export_btn.clicked.connect(lambda: self.export_animation())
        layout.addWidget(self.export_btn)
        self.use_btn = QPushButton("Use in viewer")
        self.use_btn.setProperty("labels", ("Use in viewer", "Use"))
        self.use_btn.setToolTip(
            "The archive's image of this time as a FITS file, in SolarViewer or saved: the instrument's whole field, "
            "without the region, the second layer or the difference shown here"
        )
        self.use_btn.setMenu(self.use_in_viewer_menu())
        layout.addWidget(self.use_btn)
        self.link_btn = QPushButton("Copy Helioviewer link")
        self.link_btn.setProperty("labels", ("Copy Helioviewer link", "Copy link"))
        self.link_btn.setToolTip("The same view on helioviewer.org, to the clipboard")
        self.link_btn.clicked.connect(self.copy_helioviewer_link)
        layout.addWidget(self.link_btn)
        self._refresh_controls()
        self._show_tools()
        return bar

    def _zoom_button(self, icon, tip, slot):
        button = QPushButton()
        button.setObjectName("IconOnlyNBGButton")
        button.setIconSize(QSize(18, 18))
        button.setMinimumWidth(ICON_BUTTON_LEAST)
        self._explain(button, tip)
        button.clicked.connect(slot)
        self.zoom_buttons.append((button, icon))
        return button

    @staticmethod
    def _explain(button, tip):
        """The tooltip of a button that has only an icon, and its name for a screen reader."""
        button.setToolTip(tip)
        button.setAccessibleName(tip.split(" (")[0])

    def _setup_shortcuts(self):
        # Space and Return are not window shortcuts: a focused button, switch
        # or field keeps them (see keyPressEvent for when nothing does); the
        # band's own Space and < > reach Playback directly
        for keys, slot in (
            ("P", self.toggle_play),
            ("]", self.next_frame),
            ("[", self.prev_frame),
            ("Shift+]", self.last_frame),
            ("Shift+[", self.first_frame),
            ("Home", self.first_frame),
            ("End", self.last_frame),
            ("Alt+]", lambda: self.band.step_flare(1)),
            ("Alt+[", lambda: self.band.step_flare(-1)),
            ("+", self.zoom_in),
            ("=", self.zoom_in),
            ("-", self.zoom_out),
            ("R", self.fit),
            (">", lambda: self.playback.step_fps(1)),
            (".", lambda: self.playback.step_fps(1)),
            ("<", lambda: self.playback.step_fps(-1)),
            (",", lambda: self.playback.step_fps(-1)),
            ("D", self.cycle_diff_mode),
            ("G", self._toggle_reframe),
            ("Ctrl+S", self.save_current_frame),
            ("Ctrl+E", lambda: self.export_animation()),
            ("Ctrl+L", self.load),
            ("Ctrl+F", lambda: (self.filter_edit.setFocus(), self.filter_edit.selectAll())),
            ("Alt+Left", lambda: self.step_range(-1)),
            ("Alt+Right", lambda: self.step_range(1)),
            ("Esc", self._escape),
            ("Ctrl+Q", self.close),
        ):
            QShortcut(QKeySequence(keys), self).activated.connect(slot)

    def keyPressEvent(self, event):
        """Space plays and Return loads when no control took the key (a
        focused button, switch or field keeps its own)."""
        focus = QApplication.focusWidget()
        # A button or a field lets Return through to here: the button's is not a Load, the field's loaded already
        taken = isinstance(focus, (QAbstractButton, QLineEdit))
        if event.key() == Qt.Key_Space and event.modifiers() == Qt.NoModifier:
            self.toggle_play()
            event.accept()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter) and event.modifiers() in (Qt.NoModifier, Qt.KeypadModifier) and not taken:
            self.load()
            event.accept()
        else:
            super().keyPressEvent(event)

    def _restyle(self, palette):
        """What holds a colour of its own: the icons."""
        for button, kind in self.transport_buttons:
            button.setIcon(transport_icon(kind, palette))
        self.play_btn.setIcon(transport_icon("pause" if self.playback.playing else "play", palette))
        for button, icon in self.zoom_buttons:
            button.setIcon(launcher_icon(icon, button.iconSize().width()))
        self.tree.viewport().update()

    def _restore_settings(self):
        span = self.settings.value(KEY.format("span"), 3600)
        step = self.settings.value(KEY.format("step"), "")
        self._check_choice(self.span_group, SPANS, None if span in ("", None, "None") else saved(KEY.format("span"), 3600, self.settings))
        self._check_choice(self.step_group, STEPS, None if step in ("", None, "None") else saved(KEY.format("step"), 0, self.settings) or None)
        self.playback.set_fps(saved(KEY.format("fps"), 4, self.settings))
        # (a list that was dragged shut is back; what the window has beyond the two goes to the image)
        width = saved(KEY.format("list_width"), LIST_WIDTH, self.settings) or LIST_WIDTH
        self.splitter.setSizes([width, LIST_WIDTH])

    def _reopen(self):
        """The last range loaded; with none, the last span about now."""
        start = parse_field(str(self.settings.value(KEY.format("start"), "") or ""))
        end = parse_field(str(self.settings.value(KEY.format("end"), "") or ""))
        if start is None or end is None or range_problem(start, end):
            self.set_time(datetime.now(timezone.utc).replace(tzinfo=None, second=0, microsecond=0))
            return
        custom = self.settings.value(KEY.format("custom"), False, type=bool)
        if custom:
            self._check_choice(self.span_group, SPANS, CUSTOM)
        self.set_range(start, end, focus=None if custom else middle(start, end))

    def _remember(self, start, end):
        """The range and span of a load, for the next time the browser opens."""
        span = self.span_seconds()
        if span != CUSTOM:
            self.settings.setValue(KEY.format("span"), span if span is not None else "")
        self.settings.setValue(KEY.format("custom"), span == CUSTOM)
        self.settings.setValue(KEY.format("start"), start.strftime(TIME_FORMAT))
        self.settings.setValue(KEY.format("end"), end.strftime(TIME_FORMAT))

    @staticmethod
    def _check_choice(group, rows, value):
        for i, (_label, _short, held) in enumerate(rows):
            if held == value:
                group.button(i).setChecked(True)
                return

    def _apply_target(self):
        """The opener's time or range, mark and instrument; with neither a
        time nor a range, the last range loaded."""
        target = self.target
        presets = [row[2] for row in SPANS if isinstance(row[2], int)]
        if target.start is not None and target.end is not None:
            self._check_choice(self.span_group, SPANS, CUSTOM)
            self.set_range(target.start, target.end, focus=target.at)
        elif target.at is not None and target.span is not None and target.span not in presets:
            # A span no preset has is kept as asked for, not moved to the nearest one
            self._check_choice(self.span_group, SPANS, CUSTOM)
            half = timedelta(seconds=target.span)
            self.set_range(target.at - half, target.at + half, focus=target.at)
        elif target.at is not None:
            if target.span is not None:
                self._check_choice(self.span_group, SPANS, target.span)
            self.set_time(target.at)
        elif target.movie_day is not None:
            # The whole day, until the movie gives its first and last frames
            self._check_choice(self.span_group, SPANS, None)
            self.set_time(datetime.combine(target.movie_day, time(12)))
        else:
            self._reopen()
        if target.mark is not None:
            label, when = target.mark
            tip = f"{target.mark_tip} · {when:%Y-%m-%d %H:%M:%S} UTC" if target.mark_tip else ""
            self.band.set_mark(label, when, tip)
        self.diff_buttons[3].setVisible(target.mark is not None)
        self._show_empty()
        if target.movie_day is not None:
            # OVRO-LWA's movie needs nothing from Helioviewer: it loads now
            self.select_named(target.instrument or lwa.ALL_BANDS) or self.select_named(lwa.ALL_BANDS)
            QTimer.singleShot(0, self.load)

    # ------------------------------------------------------------ the activity line

    def begin_job(self, key, text, cancel):
        """Show ``text`` until ``end_job(key)``; ``cancel()`` is what Cancel calls."""
        self._jobs[key] = [text, cancel]
        self._note_timer.stop()
        self._show_jobs()

    def update_job(self, key, text):
        if key in self._jobs:
            self._jobs[key][0] = text
            self._show_jobs()

    def end_job(self, key):
        self._jobs.pop(key, None)
        self._show_jobs()

    def _show_jobs(self):
        """The latest job is the one shown, and the one Cancel stops; with
        none, the summary and what can be done about it."""
        running = bool(self._jobs)
        self.cancel_btn.setVisible(running)
        self.load_btn.setEnabled("plan" not in self._jobs)
        if self._note_timer.isActive():
            pass  # a note has the line for now
        elif running:
            self.activity_line.start(list(self._jobs.values())[-1][0])
            self.activity_line.show()
            self.note_link.hide()
        else:
            self.activity_line.stop()
            self.activity_line.hide()
            self.note_link.hide()
        self._show_summary()

    def _show_summary(self):
        shown = self.activity_line.isHidden()
        self.summary_label.setVisible(shown)
        self.retry_link.setVisible(shown and self._summary_slot is not None)

    def cancel_latest_job(self):
        if not self._jobs:
            return
        key = list(self._jobs)[-1]
        cancel = self._jobs[key][1]
        self._jobs.pop(key)
        cancel()
        self._show_jobs()  # (Cancel goes, Load comes back, whatever the cancel said)

    def say(self, text, link=None):
        """A short note in the activity line, gone after a few seconds;
        ``link`` is ``(label, callable)`` for a link after it."""
        self.activity_line.stop(text)
        self.activity_line.show()
        if link is not None:
            label, slot = link
            self.note_link.setText(label)
            if self._note_link_slot is not None:
                self.note_link.clicked.disconnect(self._note_link_slot)
            self._note_link_slot = slot
            self.note_link.clicked.connect(slot)
            self.note_link.show()
        else:
            self.note_link.hide()
        self._note_timer.start(LINK_NOTE_MS if link else NOTE_MS)
        self._show_summary()

    def _note_over(self):
        if self._note_link_slot is not None:
            try:
                self.note_link.clicked.disconnect(self._note_link_slot)
            except TypeError:
                pass
            self._note_link_slot = None
        self._show_jobs()

    def set_summary(self, text, tone=None, link=None, tip=""):
        """The line under the time: what is loaded, or what went wrong
        (``tone`` error or warning); ``link`` is ``(label, callable)`` for
        what to do about it, ``tip`` what the tooltip adds."""
        self.summary_label.setText(text)
        self.summary_label.setToolTip(f"{text}\n{tip}" if tip else text)
        set_tone(self.summary_label, tone)
        label, self._summary_slot = link or ("", None)
        self.retry_link.setText(label)
        self.retry_link.setToolTip(LINK_TIPS.get(label, ""))
        self._show_summary()

    def _summarise(self):
        """The summary of what is loaded, after how much of it is missing."""
        text, tone, link = self.loaded_text, self.loaded_tone, None
        wanted = [frame for frame in self.frames if frame.duplicate_of is None]
        failed = [frame.error for frame in wanted if frame.state == FAILED]
        ready = sum(frame.state == READY for frame in wanted)
        if not text:
            text = "Nothing loaded yet"  # (what to do is in the image's place: _show_empty)
        elif not self.loading and ready < len(wanted):
            each = "frames" if self.lwa_mode else "images"
            if ready + len(failed) < len(wanted):  # it was cancelled
                short = f"{ready:,} of {len(wanted):,} {each} are in" + (f", {len(failed):,} failed" if failed else "")
                link = ("Load the rest", self.retry_failed)
            else:
                many = f"{len(failed):,} of {len(wanted):,}" if ready else f"All {len(wanted):,}"
                short = f"{many} {each} failed: {max(set(failed), key=failed.count)}"
                tone, link = "warning" if ready else "error", ("Try again", self.retry_failed)
            text = f"{short} · {text}"
        self.set_summary(text, tone, link)

    # ------------------------------------------------------------ the range

    def _fields(self) -> Tuple[Optional[datetime], Optional[datetime]]:
        """What Start and End read as (None for one that does not)."""
        return parse_field(self.start_edit.text()), parse_field(self.end_edit.text())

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
        self.say(text)
        field.setFocus()
        field.selectAll()

    def set_range(self, start: datetime, end: datetime, focus: Optional[datetime] = None):
        """Start and End as given; the span control is left as it is.
        ``focus`` is the time of interest in the range: a load shows its
        frame first, and a span goes around it."""
        start, end = start.replace(microsecond=0), end.replace(microsecond=0)
        self.start_edit.setText(start.strftime(TIME_FORMAT))
        self.end_edit.setText(end.strftime(TIME_FORMAT))
        self._filled = (start, end)
        self._typed = None
        self._focus = focus
        if not range_problem(start, end):
            self._length = end - start
        self._range_changed()

    def set_time(self, when: datetime):
        """The range the span makes about ``when``, the time of interest."""
        when = when.replace(microsecond=0)
        self.set_range(*self.range_about(when), focus=when)

    def range_about(self, at: datetime) -> Tuple[datetime, datetime]:
        """The range the span makes about ``at``: so far each side, the whole
        UTC day, or (Custom) as long as the range is now."""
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
        filled. One field alone is a time a span can go around; when it
        crosses the other end, that end moves along and the range keeps its
        length: the text returned says so. None when nothing readable changed."""
        fields = (self.start_edit, self.end_edit)
        now = self._fields()
        changed = [field for field, when, was in zip(fields, now, self._filled) if when is not None and when != was]
        if not changed:
            return None
        note = ""
        start, end = now
        one = changed[0] if len(changed) == 1 else None
        self._typed = one if one is not None and self._typed in (None, one) else BOTH
        if one is not None and start is not None and end is not None and end <= start and self._length:
            try:
                if one is self.start_edit:
                    end = start + self._length
                else:
                    start = end - self._length
            except OverflowError:
                pass
            else:
                moved = "End" if one is self.start_edit else "Start"
                note = f"{moved} moved along: the range is still {cadence_text(self._length.total_seconds())} long"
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
        """Start or End was typed into or picked: the span is the user's own."""
        note = self._take_typed()
        if note is None:
            return
        self._check_choice(self.span_group, SPANS, CUSTOM)
        if note:
            self.say(note)
        self._range_changed()
        self._ask_for_range(note)

    def _span_toggled(self, button, checked):
        """A span chosen (by a click or by the code) fills Start and End about the time."""
        if not checked or SPANS[self.span_group.id(button)][2] == CUSTOM:
            return
        self._take_typed()
        at = self._centre()
        if at is not None:
            self.set_time(at)

    def _span_clicked(self, button):
        if SPANS[self.span_group.id(button)][2] == CUSTOM:
            self.start_edit.setFocus()
            self.start_edit.selectAll()
        else:
            self._ask_for_range()

    def _ask_for_range(self, text=""):
        """The range just chosen (or ``text``, about it) takes a Load."""
        start, end = self._fields()
        if start is not None and end is not None and not range_problem(start, end):
            self._ask_for_load(text or span_text(start, end))

    def _centre(self) -> Optional[datetime]:
        """The time a span goes around: the one time just typed, else the
        time of interest, else the middle of the range."""
        start, end = self._fields()
        if self._typed is self.start_edit and start is not None:
            return start
        if self._typed is self.end_edit and end is not None:
            return end
        if start is None or end is None:
            return start if start is not None else end
        if self._focus is not None and start <= self._focus <= end:
            return self._focus
        return middle(start, end)

    def _range_changed(self):
        """After Start or End changed: the list dims by the new dates, and
        with nothing loaded the band shows the range the next Load covers."""
        self._dim_by_range()
        start, end = self._fields()
        if start is None or end is None:
            return
        problem = range_problem(start, end)
        if problem:
            self.say(problem)
        elif not self.frames and not self.loading:
            self.band.set_range(start, end)
            self._show_empty()

    def _dim_by_range(self):
        start, end = self._fields()
        if start is not None or end is not None:
            self._refresh_tree_dates((start or end).date(), (end or start).date())

    def step_range(self, direction):
        """The range moved by its own length, earlier (-1) or later (1)."""
        self._fields_committed()
        got = self.range_fields()
        if got is None:
            return
        start, end = got
        move = direction * (end - start)
        try:
            self.set_range(start + move, end + move, focus=None if self._focus is None else self._focus + move)
        except OverflowError:
            self.say(f"There is no date {'before' if direction < 0 else 'after'} {(start if direction < 0 else end):%Y-%m-%d}")
            return
        self._ask_for_range()

    def from_image(self):
        when = pane_time(self.opener())
        if when is None:
            there = getattr(use.pane_of(self.opener()), "imagename", "")
            self.say("The image open in SolarViewer has no observation time" if there else "No image is open in SolarViewer")
            return
        self.set_time(when)
        text = f"Time taken from the image: {when:%Y-%m-%d %H:%M:%S} UTC"
        self.say(text)
        self._ask_for_range(text)

    def go_to_nearest(self):
        """The range had no image: it moves to the archive's nearest one, and loads."""
        if self._go_to is None:
            return
        self.set_time(self._go_to)
        self.load()

    def span_seconds(self):
        """The span chosen: seconds each side, None for the day, or CUSTOM."""
        return SPANS[self.span_group.checkedId()][2]

    def step_seconds(self) -> Optional[int]:
        return STEPS[self.step_group.checkedId()][2]

    # ------------------------------------------------------------ the instruments

    def load_instruments(self):
        """Ask Helioviewer for its instruments, on a thread: the window opens
        at once, with a spinner in the list until they are in."""
        self.instruments_problem = ""
        self.instruments_note.hide()
        if self.sources_thread is not None:  # asked again: the note's Try again
            _park(self.sources_thread)
            self._instrument = self.selected_name() or self._instrument
        self._clear_helioviewer_items()
        self.sources = []
        row = QTreeWidgetItem()
        self.tree.insertTopLevelItem(0, row)
        row.setFlags(Qt.NoItemFlags)
        row.setFirstColumnSpanned(True)
        self.instruments_status = ActivityLabel(parent=self.tree)
        self.instruments_status.start("Loading the instruments…")
        self.tree.setItemWidget(row, 0, self.instruments_status)
        self.sources_thread = SourcesThread()
        self.sources_thread.done.connect(lambda sources, problem, t=self.sources_thread: self._on_sources(t, sources, problem))
        self.sources_thread.start()

    def _on_sources(self, thread, sources, problem):
        if self._gone() or thread is not self.sources_thread:
            return
        _park(thread)
        self._clear_helioviewer_items()
        self.sources = list(sources)
        if problem:
            self.instruments_problem = problem
            self.instruments_note_label.setText(f"{problem}: these are the usual instruments, and may not all have images.")
            self.instruments_note.show()
        for observatory, group in catalog.group_by_observatory(self.sources):
            item = QTreeWidgetItem()
            item.setText(0, hvw.observer_name(observatory))
            item.setToolTip(0, catalog.OBSERVATORY_NAMES.get(observatory, observatory))
            item.setData(0, GROUP_ROLE, True)
            item.setFlags(Qt.ItemIsEnabled)
            for source in group:
                child = QTreeWidgetItem()
                child.setText(0, source.label)
                child.setText(1, source.shows)
                child.setText(2, cadence_text(source.cadence))
                child.setData(0, SOURCE_ROLE, source)
                lines = [source.name, source.shows, source.observatory_name, f"Images usually {cadence_text(source.cadence)} apart"]
                for column in range(3):
                    child.setToolTip(column, "\n".join(line for line in lines if line))
                item.addChild(child)
            place = self.tree.topLevelItemCount()
            if self.lwa_group is not None:  # it stays last
                place = self.tree.indexOfTopLevelItem(self.lwa_group)
            self.tree.insertTopLevelItem(place, item)
            item.setFirstColumnSpanned(True)
        if self.lwa_group is None:
            self._add_lwa_group()
        self.tree.expandAll()
        self._size_columns()
        self._dim_by_range()
        self._filter_tree(self.filter_edit.text())
        if not self.tree.selectedItems():
            wanted = self._instrument or self.settings.value(KEY.format("instrument"), DEFAULT_INSTRUMENT)
            self.select_named(wanted) or self.select_named(DEFAULT_INSTRUMENT)
        if self.tree.selectedItems():
            self.tree.scrollToItem(self.tree.selectedItems()[0])
        if (self.target.at is not None or self.target.start is not None) and self.plan is None and not self.loading and not self.lwa_mode:
            QTimer.singleShot(0, self.load)  # opened on a time or a range: its images come at once

    def _size_columns(self):
        """The three columns in the list's width: the name column as wide as
        the longest name if the cadence and what the instruments show leave
        that much (a name or a text that is elided is whole in its tooltip)."""
        metrics = self.tree.fontMetrics()
        small = QFont(self.tree.font())
        small.setPointSizeF(FONT_META)  # ("to 2011-01-11", in the cadence's place: SourceDelegate)
        small = QFontMetrics(small)
        header = self.tree.header()
        widest = max((metrics.horizontalAdvance(item.text(0)) for _group, item in self._items()), default=80)
        wanted = widest + 2 * self.tree.indentation() + SPACE_L
        third = max(((small if item.data(2, NOTE_ROLE) else metrics).horizontalAdvance(item.text(2)) for _group, item in self._items()), default=0)
        third = max(third + SPACE_L, header.sectionSizeHint(2))
        room = self.tree.viewport().width() or self.tree.width()
        if room > 0:
            shows = metrics.horizontalAdvance(SHOWS_USUAL) + SPACE_L
            wanted = min(wanted, max(NAMES_LEAST, room - third - shows))
        header.resizeSection(0, wanted)
        header.resizeSection(2, third)

    def _clear_helioviewer_items(self):
        for i in reversed(range(self.tree.topLevelItemCount())):
            if self.tree.topLevelItem(i) is not self.lwa_group:
                self.tree.takeTopLevelItem(i)

    def _add_lwa_group(self):
        """OVRO-LWA's daily movie: the montage of its 12 bands, and each band."""
        group = QTreeWidgetItem()
        group.setText(0, f"{lwa.OBSERVATORY} · not from Helioviewer")
        group.setToolTip(
            0,
            "Owens Valley Radio Observatory Long Wavelength Array: its daily movie, from the "
            "OVRO-LWA portal (NJIT), not from Helioviewer. Each frame shows at the time it was taken.",
        )
        group.setData(0, GROUP_ROLE, True)
        group.setFlags(Qt.ItemIsEnabled)
        for entry in lwa.entries():
            item = QTreeWidgetItem()
            item.setText(0, entry[0])
            item.setText(1, "12 bands, 34–84 MHz" if lwa.view_of(entry) == lwa.MONTAGE else "Radio, one band")
            item.setText(2, "10–60 s")
            item.setData(0, SOURCE_ROLE, entry)
            for column in range(3):
                item.setToolTip(column, f"{entry[0]}\nFrom OVRO-LWA's daily movie, not from Helioviewer.\nFrames come every 10 to 60 s, with gaps.")
            group.addChild(item)
        self.tree.addTopLevelItem(group)
        group.setFirstColumnSpanned(True)
        group.setExpanded(True)
        self.lwa_group = group
        self._size_columns()

    def _items(self):
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            for j in range(group.childCount()):
                yield group, group.child(j)

    def _refresh_tree_dates(self, first: date, last: Optional[date] = None):
        """Instruments without images from ``first`` to ``last`` (the days
        of the range) are dimmed, with when they have them."""
        last = first if last is None else last
        for _group, item in self._items():
            source = item.data(0, SOURCE_ROLE)
            if not isinstance(source, catalog.Source):
                continue
            # Dimmed only when the whole range is before the archive, or after it
            before, after = source.date_note(last), source.date_note(first)
            note = before if before.startswith("from") else after if after.startswith("to") else ""
            item.setData(0, DIM_ROLE, bool(note))
            item.setData(1, DIM_ROLE, bool(note))
            item.setData(2, DIM_ROLE, bool(note))
            item.setData(2, NOTE_ROLE, bool(note))
            item.setText(2, note or cadence_text(source.cadence))
            item.setToolTip(2, f"Helioviewer has {source.name} images {note}" if note else item.toolTip(0))
        self._size_columns()
        self.tree.viewport().update()

    def _filter_tree(self, text):
        words = text.lower().split()
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            shown = 0
            for j in range(group.childCount()):
                item = group.child(j)
                haystack = " ".join((item.text(0), item.text(1), group.text(0), group.toolTip(0))).lower()
                hide = any(word not in haystack for word in words)
                item.setHidden(hide)
                shown += not hide
            group.setHidden(bool(words) and shown == 0 and group.childCount() > 0)
        self.filter_note.setVisible(bool(words) and all(item.isHidden() for _group, item in self._items()))

    def _filter_typed(self, text):
        self._filter_tree(text)
        if self._prompting:
            self._show_empty()  # (an instrument the words leave out is not selected for now)

    def _filter_entered(self):
        """Return in the filter loads the instrument selected or, when the
        words leave it out, the first listed that has images of the range."""
        listed = [item for _group, item in self._items() if not item.isHidden()]
        if not listed:
            return
        if not any(item.isSelected() for item in listed):
            first = next((item for item in listed if not item.data(0, DIM_ROLE)), listed[0])
            self.tree.setCurrentItem(first)
        self.load()

    def _entry_named(self, name):
        for _group, item in self._items():
            data = item.data(0, SOURCE_ROLE)
            held = data.name if isinstance(data, catalog.Source) else (data[0] if data else None)
            if held == name:
                return item
        return None

    def select_named(self, name) -> bool:
        """Select the entry ``name``; Helioviewer's are there once they load."""
        if self._entry_named(name) is None and name in {entry[0] for entry in lwa.entries()}:
            self._add_lwa_group()
        item = self._entry_named(name)
        if item is None:
            return False
        self.tree.setCurrentItem(item)  # (selects it, and the arrow keys go on from it)
        self.tree.scrollToItem(item)
        return True

    def selected_source(self):
        """The ``Source`` selected, or OVRO-LWA's entry tuple, or None."""
        for item in self.tree.selectedItems():
            data = item.data(0, SOURCE_ROLE)
            if data:
                return data
        return None

    def selected_name(self) -> str:
        source = self.selected_source()
        if source is None:
            return ""
        return source.name if isinstance(source, catalog.Source) else source[0]

    def _item_double_clicked(self, item, _column):
        if item.data(0, SOURCE_ROLE):
            self.load()

    def _selection_changed(self):
        source = self.selected_source()
        if source is None:
            return
        is_lwa = not isinstance(source, catalog.Source)
        self.settings.setValue(KEY.format("instrument"), self.selected_name())
        self.fov_row.setEnabled(not is_lwa)
        self._refresh_fov_hint()
        if not is_lwa:
            far = source.observatory in catalog.FAR_OBSERVATORIES
            self._offer(self.fov_buttons[-1], f"The radio image's field is as seen from the Earth: {source.name} sees the Sun from elsewhere" if far else "")
            self._fov_for_source(source)
        self._ask_for_load(self.selected_name())
        if not is_lwa and self.overlay is not None and self.overlay[0].source_id == source.source_id:
            self.remove_overlay()
        if not self.frames and not self.loading and self.planner is None:
            self._show_empty()  # (it names the instrument)

    # ------------------------------------------------------------ the field of view and the second layer

    def _fov_for_source(self, source):
        """The preset nearest the instrument's own field."""
        wanted = source.fov
        if self.overlay is not None:
            wanted = max(wanted, self.overlay[0].fov)
        choices = [(i, arcsec) for i, (_label, arcsec) in enumerate(catalog.FOV_PRESETS)]
        self._preset = min(choices, key=lambda pair: abs(math.log(pair[1] / wanted)))[0]
        self._set_region(self.region)

    def _preset_clicked(self, button):
        """A preset takes the place of a reframed region."""
        self._preset = self.fov_group.id(button)
        self._set_region(None)
        self._ask_for_load(f"Field of view: {button.text()}")

    def _set_region(self, region):
        """The next load asks for ``region`` (a reframed one: no preset is
        lit, and the line under them says so), or for the preset's field."""
        self.region = region
        self.fov_group.setExclusive(False)
        for i, button in enumerate(self.fov_buttons):
            button.setChecked(region is None and i == self._preset)
        self.fov_group.setExclusive(True)
        self._refresh_fov_hint()
        self.full_field_link.setVisible(region is not None)

    def _refresh_fov_hint(self):
        """What the presets do not say of the field."""
        hint = ""
        if self.selected_source() is not None and not isinstance(self.selected_source(), catalog.Source):
            hint = "The movie has its own field"
        elif self.region is not None:
            hint = f"The region you drew: {self.region.size_text()}"
        self.fov_hint.setText(hint)
        self.fov_hint.setVisible(bool(hint))

    def _ask_for_load(self, text):
        """``text``, what was just chosen, and that it takes a Load, when
        the images shown are not those a Load would bring now."""
        if self.frames and not self._asked_is_shown():
            self.say(f"{text} · press Load")

    def _asked_is_shown(self) -> bool:
        source, loaded = self.selected_source(), self.loaded
        if source is None or self._fields() != self._range_shown:
            return False
        if self.lwa_mode:
            return (source, self.step_seconds()) == (self._lwa_request[0], self._lwa_request[4])
        return (
            loaded is not None and isinstance(source, catalog.Source)
            and (self.layers(source), self.request_field(), self.step_seconds()) == (loaded.layers, loaded.field, loaded.step_s)
        )

    def _radio_label(self) -> str:
        if self.target.mark is not None:
            return f"Radio map {self.target.mark[1]:%H:%M}"
        return "Radio map"

    def request_field(self) -> Tuple[float, float, float, Optional[float]]:
        """``(fov across, x0, y0, height across or None)`` of the request, in
        Helioviewer's arcsec: the preset, the radio image's field, or the
        reframed region."""
        if self.region is not None:
            return self.region.width, self.region.x0, self.region.y0, self.region.height
        if self._preset == len(catalog.FOV_PRESETS) and self.radio_fov is not None:
            x1, y1, x2, y2 = (value / self._radio_correction() for value in self.radio_fov)
            return max(abs(x2 - x1), abs(y2 - y1)), (x1 + x2) / 2, (y1 + y2) / 2, None
        return catalog.FOV_PRESETS[self._preset][1], 0.0, 0.0, None

    def _radio_correction(self) -> float:
        """True arcsec per Helioviewer's arcsec for the radio image: it was taken from the Earth."""
        when = self.target.mark[1] if self.target.mark is not None else self.target.at
        return hv.earth_correction(when) if when is not None else 1.0

    def frame_width(self) -> int:
        """The pixels a frame is asked at: the well's width (the view's
        viewport is not laid out until the first frame shows), 256 to 1200,
        in steps of ``WIDTH_STEP``: a window a little wider or narrower finds
        its frames in the cache."""
        width_px = self.well.width() - 2 if self.well.width() > 2 else (self.view.viewport().width() or 1024)
        return max(256, min(math.ceil(width_px / WIDTH_STEP) * WIDTH_STEP, MOST_WIDTH))

    def request_view(self) -> View:
        """The view of the next load: the field across the well's width (at most 1200 px)."""
        width_px = self.frame_width()
        fov, x0, y0, height = self.request_field()
        height_px = None if height is None else max(1, round(width_px * height / fov))
        return View.of_fov(fov, width_px, x0, y0, height_px)

    def _overlay_picked(self, item):
        source = item.data(0, SOURCE_ROLE)
        primary = self.selected_source()
        if not isinstance(source, catalog.Source) or not isinstance(primary, catalog.Source):
            self.say("A second layer must be one of Helioviewer's instruments")
            return
        if source.source_id == primary.source_id:
            self.say("That is the layer shown already: Ctrl+click another instrument")
            return
        self.overlay = (source, self.opacity_slider.value())
        self.overlay_label.setText(f"Second layer: {source.name}")
        self.overlay_chip.show()
        self._fov_for_source(primary)
        self.say(f"{source.name} laid over {primary.name} at {self.overlay[1]}% · press Load")

    def remove_overlay(self):
        """The next load is of the instrument alone."""
        if self.overlay is None:
            return
        name, self.overlay = self.overlay[0].name, None
        self.overlay_chip.hide()
        primary = self.selected_source()
        if isinstance(primary, catalog.Source):
            self._fov_for_source(primary)
        self._ask_for_load(f"{name} is no longer laid over")

    def _opacity_changed(self, value):
        self.opacity_label.setText(f"{value}%")
        if self.overlay is not None:
            self.overlay = (self.overlay[0], int(value))
            self._ask_for_load(f"{self.overlay[0].name} at {value}%")

    def layers(self, source: catalog.Source) -> str:
        """The request's layer string: the instrument, and the second layer over it."""
        if self.overlay is None:
            return source.layer
        other, opacity = self.overlay
        return f"{source.layer},[{other.source_id},1,{opacity}]"

    # ------------------------------------------------------------ loading

    def load(self):
        """Find the images of the range and download them, those nearest the
        time of interest first (the first ones, when the range has none).
        For the range shown already (another instrument of it, another field,
        a region) that is the time looked at."""
        self._fields_committed()  # Return in a field loads before the field says it was edited
        got = self.range_fields()
        if got is None:
            return
        start, end = got
        source = self.selected_source()
        if source is None:
            self.say("Choose an instrument first")
            self.tree.setFocus()
            return
        self._remember(start, end)
        self.settings.setValue(KEY.format("step"), self.step_seconds() if self.step_seconds() is not None else "")
        at = self._focus if self._focus is not None and start <= self._focus <= end else None
        if self.frames and self.current is not None and self._range_shown == (start, end):
            at = self.frames[self.current].wanted
        self._stop_everything()
        if isinstance(source, catalog.Source):
            self._load_helioviewer(source, at, start, end)
        else:
            movie_day, self.target.movie_day = self.target.movie_day, None
            self._load_lwa(source, at, start, end, self.step_seconds(), movie_day)

    def _stop_everything(self):
        """A new load: whatever was running for the last one stops. Its
        frames stay as they are until the new ones are known: a load that
        fails or is cancelled takes nothing away."""
        self.playback.pause()
        self._drop_planner()
        if self.loader.busy:
            self.loader.cancel()
        if self.lwa_loader is not None:
            self._abandon_lwa(self.lwa_loader)
            self.lwa_loader = None
        self._drop_events_fetch()
        self.end_job("frames")
        self.end_job("plan")
        self.loading = False
        self._summarise()  # (an earlier failure is not said of this load)

    def _drop_planner(self):
        if self.planner is not None:
            self.planner.cancel()
            _park(self.planner)
            self.planner = None

    def _load_helioviewer(self, source, at, start, end):
        """Ask for the list of the range's images, on a thread."""
        request = Request(
            source, start, end, self.step_seconds(), self.request_view(), self.layers(source), self.request_field(),
            overlay=self.overlay, region=self.region, at=at,
        )
        finding = f"Finding {source.name} images…"
        self.begin_job("plan", finding, self._cancel_plan)
        if not self.frames:
            self._show_message("", spinner=finding)
        planner = PlanThread(request)
        planner.done.connect(lambda plan, error, t=planner: self._on_planned(t, plan, error))
        self.planner = planner
        planner.start()

    def _cancel_plan(self):
        self._drop_planner()
        self._load_given_up()
        self.say("Cancelled")

    def _load_given_up(self):
        """A load that brought no list of images, or was cancelled before:
        back to what is shown, or to the prompt when that is nothing."""
        self._set_region(self.loaded.region if self.loaded is not None else None)
        if not self.frames:
            self._show_empty()
        elif self._flares_missing():
            self._fetch_events(self.plan.start, self.plan.end)

    def _on_planned(self, thread, plan, error):
        if self._gone() or thread is not self.planner:
            return
        _park(thread)  # it is still ending its run: kept until then, never destroyed running
        self.planner = None
        self.end_job("plan")
        if plan is None:
            self._plan_failed(thread.request.source.name, error)
        else:
            self._take_plan(thread.request, plan)

    def _plan_failed(self, name, error):
        """No list of images: what went wrong and what to do about it, in the
        summary and, with nothing else to show, in the well."""
        plain, advice, raw = hv.plain_error(error), hv.advice(error), str(error)
        more = raw != plain  # (some errors are said in full already)
        retry, tip = ("Try again", self.load), f"{advice}\n{raw}" if more else advice
        if self.frames:
            self.set_summary(f"{plain}: the {name} images were not loaded, those shown are the last ones", "error", retry, tip)
            if self._flares_missing():
                self.band.set_events_note(f"The flares were not fetched: {plain}")
            return
        self._nothing_loaded()
        self.set_summary(plain, "error", retry, tip)
        self._show_message(
            f"{plain}: the list of {name} images could not be fetched.\n{advice}",
            details=raw if more else None, retry="Try again",
        )

    def _take_plan(self, request, plan):
        """The plan's frames take the place of the ones shown, and download."""
        source = request.source
        for frame in plan.frames:
            frame.layers = request.layers
        self.lwa_mode = False
        self._leave_lwa_look()
        self.plan, self.loaded = plan, request
        self._range_shown = (plan.start, plan.end)
        self._take_frames(plan.frames)
        self._set_region(request.region)
        self.view.set_observer(source.observatory)
        self.toggles.set_earth_view(self.view.earth_view, source.observatory_name)
        over = request.overlay
        both = [source, over[0]] if over else [source]
        seen_by = list(dict.fromkeys(hvw.observer_name(each.observatory) for each in both))
        self.caption_name.setText(f"{self.source_name()} · {source.observatory_name if len(seen_by) == 1 else ' and '.join(seen_by)}")
        self.caption_name.setToolTip(f"{over[0].name} is laid over at {over[1]}%: the archive's image nearest each time" if over else "")
        self._name_window(plan.start)
        set_source_note(self.source_line, HELIOVIEWER_NOTE)
        self.band.set_plan(plan)
        self._load_goes(plan.start, plan.end)
        self._fetch_events(plan.start, plan.end)
        if not plan.frames:
            # Where the nearest image is, and a way to it
            where = outside_note(plan.start, plan.end, plan.nearest_outside)
            parts = [f"No {source.name} images for {span_text(plan.start, plan.end)}", where, plan.message]
            self.loaded_text, self.loaded_tone = " · ".join(part for part in parts if part), "warning"
            self._summarise()
            self.loader.release()
            self._show_message(
                f"Helioviewer has no {source.name} images in this range." + (f"\n{where}." if where else ""),
                go_to=plan.nearest_outside if where else None,
            )
            return
        # With no time of interest in the range, the frames show from the first
        at = request.at
        nearest = plan.nearest(at) if at is not None else plan.frames[0]
        summary = plan_summary(self.source_name(), plan, self.loader.memory_bytes)
        far = far_note(at, nearest.observed) if at is not None else ""
        self.loaded_text, self.loaded_tone = f"{summary} · {far}" if far else summary, "warning" if far else None
        self._download(plan)
        self.band.set_current(nearest.index)
        if self.current is None:
            self.show_frame(nearest.index)

    def _name_window(self, day):
        """What is loaded in the title bar: several browsers can be open."""
        self.setWindowTitle(f"{self.source_name()}, {day:%Y-%m-%d} — {TITLE}")

    def _take_frames(self, frames, notes=None):
        """``frames`` are the ones shown from now on, none of them yet."""
        self.playback.pause()
        self.frames = frames
        self.frame_notes = notes or {}
        self.current = None
        self._diff_cache.clear()
        self.view.reset_limb_check()
        self.view.set_frame(None)
        for label in (self.caption_time, self.caption_offset, self.caption_count):
            label.setText("")
            label.setToolTip("")
        self.diff_hint.hide()
        self.set_base_link.hide()
        self._find_base()
        self._refresh_controls()

    def _download(self, plan):
        """Download what ``plan`` orders, nearest the frame shown first (with
        none shown yet, the time of interest)."""
        self.loading = True
        self._summarise()
        self.begin_job("frames", f"Downloading 0 of {len(plan.order())}", self.cancel_loading)
        self.loader.start(plan, at=self.loaded.at if self.current is None else self.frames[self.current].observed)

    def retry_failed(self):
        """Fetch what the last load did not bring: the list of images, the
        frames that failed or were never asked for, and the flares."""
        if self.lwa_mode:
            self._stop_everything()
            self._load_lwa(*self._lwa_request)
            return
        if self.plan is None:
            self.load()
            return
        if self._flares_missing():
            self._fetch_events(self.plan.start, self.plan.end)
        retry = RetryPlan.of(self.plan)
        if not retry.order():
            return
        self._download(retry)
        self.band.refresh()
        if self.current is not None:
            self.show_frame(self.current)

    def cancel_loading(self):
        """Stop the downloads; the frames in are kept."""
        if self.lwa_loader is not None:
            self._abandon_lwa(self.lwa_loader)
            self.lwa_loader = None
            if self._lwa_known:
                self._lwa_over(cancelled=True)
            else:
                self.loading = False
                self._load_given_up()
                self.say("Cancelled")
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
            self.show_frame(frame.index if frame.index == self.current else self.current)

    def _reference_of(self, index) -> Optional[int]:
        """The frame subtracted from frame ``index`` in the difference mode
        on: the base, or the frame before that has another image (one that
        failed is passed over); None when there is nothing to subtract."""
        mode = self.diff_mode()
        if mode == "None" or index is None:
            return None
        if mode == "Running":
            return frame_before(self.frames, index, lambda frame: frame.state in (READY, LOADING))
        same = self.frames[index].observed == self.frames[self.diff_base_index].observed
        return None if same else self.diff_base_index

    def _on_frame_failed(self, frame):
        if self._gone() or self.lwa_mode:
            return
        self.band.refresh()
        if frame.index == self.current:
            self.show_frame(frame.index)

    def _on_progress(self, done, failed, total):
        if self._gone() or self.lwa_mode:
            return
        text = f"Downloading {done + failed:,} of {total:,}"
        if failed:
            text += f" · {failed:,} failed"
        self.update_job("frames", text)

    def _on_finished(self, cancelled):
        if self._gone() or self.lwa_mode:
            return
        self.loading = False
        self._summarise()
        self._find_base()  # (the base may be among those that did not come)
        self.end_job("frames")
        ready = sum(1 for frame in self.frames if frame.state == READY and frame.duplicate_of is None)
        failed = sum(1 for frame in self.frames if frame.state == FAILED and frame.duplicate_of is None)
        total = len(self.plan.downloads) if self.plan is not None else len(self.frames)
        if cancelled:
            self.say(f"Cancelled · {ready:,} frame{'s' if ready != 1 else ''} kept")
        else:
            text = f"Loaded {ready:,} of {total:,}"
            if failed:
                text += f" · {failed:,} failed"
            self.say(text, ("Try again", self.retry_failed) if failed else None)
        self.band.refresh()
        if self.current is not None:
            self.show_frame(self.current)

    def _ready(self, index) -> bool:
        if index is None or not 0 <= index < len(self.frames):
            return False
        return self.band.is_ready(index)

    # ------------------------------------------------------------ events and GOES

    def _flares_missing(self) -> bool:
        """Whether the range shown is without its flares, and nobody is fetching them."""
        return self.plan is not None and self.events_rows is None and self.events_thread is None

    def _drop_events_fetch(self):
        if self.events_thread is not None:
            self.events_thread.cancel()
            _park(self.events_thread)
            self.events_thread = None

    def _fetch_events(self, start, end):
        self.events_rows = None
        self.view.set_events([])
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
            return
        self.events_rows = rows
        self.band.set_events(rows, hv.event_gap(thread.start_time, thread.end_time))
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
        asking = "Asking OVRO-LWA for the movie…"
        self.loading = True
        self._lwa_known = False
        self.begin_job("frames", asking, self.cancel_loading)
        if not self.frames:
            self._show_message("", spinner=asking)
        loader = lwa.LwaMovieLoader(lwa.view_of(entry), start, end, interval=step or lwa.LEAST_CADENCE, side=self.frame_width(), movie_day=movie_day)
        self.lwa_loader = loader
        loader.stage.connect(lambda text, done, total, l=loader: self._on_lwa_stage(l, text, done, total))
        loader.planned.connect(lambda plan, l=loader: self._on_lwa_planned(l, request, plan))
        loader.range_found.connect(lambda first, last, l=loader: self._on_lwa_range(l, first, last))
        loader.frame_ready.connect(lambda idx, image, l=loader: self._on_lwa_frame(l, idx, image))
        loader.failed.connect(lambda text, l=loader: self._on_lwa_failed(l, text))
        loader.done.connect(lambda l=loader: self._on_lwa_done(l))
        loader.start()

    def _enter_lwa_look(self):
        """The movie's frames have no geometry: no overlays, no readout, no
        Helioviewer link (Use in viewer says so in its entries)."""
        self.toggles.setEnabled(False)
        for name in hvw.OVERLAYS:
            self.view.overlays[name] = False
        self.view.set_coordinates_known(False)
        self.view.set_observer("")
        self._refresh_controls()

    def _leave_lwa_look(self):
        self.toggles.setEnabled(True)
        for name in hvw.OVERLAYS:
            self.view.overlays[name] = self.toggles.switches[name].isChecked()
        self.view.set_coordinates_known(True)
        self._refresh_controls()

    def _current_lwa(self, loader):
        return not self._gone() and loader is self.lwa_loader

    def _on_lwa_stage(self, loader, text, done, total):
        if not self._current_lwa(loader):
            return
        if text == "Decoding frames":
            self.update_job("frames", f"Decoding {done:,} of {total:,} frames")
            return
        self.update_job("frames", text)
        if not self.frames:
            self.message_activity.start(text)

    def _on_lwa_planned(self, loader, request, plan):
        """The frames to come, at their own times, take the place of the ones
        shown: the band knows them all."""
        if not self._current_lwa(loader):
            return
        entry, at = request[:2]
        self._lwa_known, self._lwa_request = True, request
        self._range_shown = self._filled if request[-1] is not None else request[2:4]  # (a day's movie filled the fields itself)
        self.loader.release()  # Helioviewer's frames go: the movie has a budget of its own
        self.plan = self.loaded = None
        self.lwa_mode = True
        self._enter_lwa_look()
        self._take_frames(*lwa_frames(plan, lwa.view_of(entry)))
        self.set_diff_mode("None")
        self._set_region(None)
        self.caption_name.setText(f"{entry[0]} · {lwa.OBSERVATORY}")
        self.caption_name.setToolTip("")
        self._name_window(self.frames[0].observed)
        set_source_note(self.source_line, LWA_NOTE)
        self.band.set_goes({})
        self.band.set_events_note("")
        self.view.set_events([])
        self.band.set_frames(self.frames)
        count = len(self.frames)
        parts = [entry[0], span_text(self.frames[0].observed, self.frames[-1].observed)]
        parts.append(f"{count:,} frames at their own times" if count != 1 else "1 frame at its own time")
        if plan.clip:
            parts.append("Times not confirmed: the movie's frames do not match its frame list")
        self.lwa_notes = list(plan.notes)
        self.loaded_text, self.loaded_tone = " · ".join(parts + self.lwa_notes), "warning" if plan.clip else None
        self._summarise()
        when = at or self.frames[0].observed
        nearest = min(self.frames, key=lambda f: abs((f.observed - when).total_seconds()))
        self.band.set_current(nearest.index)
        if self.current is None:
            self.show_frame(nearest.index)

    def _on_lwa_range(self, loader, first, last):
        """One day's movie: Start and End become its first and last frames,
        so the next Load asks for what is shown."""
        if not self._current_lwa(loader):
            return
        start = first.replace(microsecond=0)
        end = last.replace(microsecond=0) + timedelta(seconds=1 if last.microsecond else 0)
        if end > start:
            self._check_choice(self.span_group, SPANS, CUSTOM)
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

    def _on_lwa_failed(self, loader, text):
        if not self._current_lwa(loader):
            return
        self.lwa_loader = None
        _park(loader)
        if self._lwa_known:
            self._lwa_over(cancelled=False, error=text)
            return
        self.loading = False
        self.end_job("frames")
        kept = " The frames shown are the last ones." if self.frames else ""
        self.set_summary(text + kept, "error", ("Try again", self.load))
        if not self.frames:
            self._show_message(text.replace(". ", ".\n"), retry="Try again")  # (what happened, then what to do)
        elif self._flares_missing():
            self._fetch_events(self.plan.start, self.plan.end)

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
        self._summarise()
        self.end_job("frames")
        ready = sum(1 for frame in self.frames if frame.state == READY)
        if error:
            self.set_summary(f"{ready:,} of {len(self.frames):,} frames are in. {error}", "error", ("Try again", self.retry_failed))
        elif cancelled:
            self.say(f"Cancelled · {ready:,} frame{'s' if ready != 1 else ''} kept")
        else:
            self.say(f"Loaded {ready:,} of {len(self.frames):,} OVRO-LWA frames")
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

    # ------------------------------------------------------------ showing a frame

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
        """Frame ``index`` on the well: its picture, or why there is none."""
        if not 0 <= index < len(self.frames):
            return
        self.current = index
        if not self.lwa_mode:
            self.loader.set_current(index)
        frame = self.frames[index]
        self._show_caption(frame)
        pixmap = self._pixmap_of(frame)
        state = self.band.original(index).state
        if pixmap is None:
            self._show_missing(frame, state)
            return
        shown, note = self._with_difference(index, pixmap)
        if shown is None:
            if note or self.view.frame is None:
                self._show_message(note)
            return  # (no note: the image to subtract is on its way from disk, the frame before stays until then)
        self.view.set_frame(frame if frame.pixmap is shown else dataclasses.replace(frame, pixmap=shown), difference=shown is not pixmap)
        self.message_activity.stop()
        self.well.setCurrentWidget(self.view)
        self._show_tools()
        self._zoom_changed()

    def _show_missing(self, frame, state):
        """Why frame ``frame`` has no picture, in its place."""
        if state == FAILED:
            error = self.band.original(frame.index).error
            self._show_message(f"This frame could not be downloaded: {error}.", retry="" if self.loading else "Try again")
        elif state == LOADING:
            self._show_message("", spinner="Decoding this frame…" if self.lwa_mode else "Downloading this frame…")
        elif state == READY and not self.lwa_mode and self.loader.rereading(frame):
            if self.view.frame is None:
                self._show_message("", spinner="Reading this frame…")
            # (else the frame before stays for the moment this one takes from disk)
        else:
            self._show_message("This frame was not downloaded.", retry="" if self.loading else "Load the rest")

    def _show_caption(self, frame):
        self.caption_time.setText(f"{frame.observed:%H:%M:%S} UTC")
        self.caption_time.setToolTip(self._provenance_tip(frame))
        if self.lwa_mode:
            self.caption_offset.setText(self.frame_notes.get(frame.index, ""))
            set_tone(self.caption_offset, "warning" if self.frame_notes.get(frame.index, "").startswith("Time not confirmed") else None)
        else:
            offset = frame.offset
            cadence = self.plan.source.cadence if self.plan is not None else 60
            self.caption_offset.setText(offset_text(offset) if frame.wanted != frame.observed else "")
            set_tone(self.caption_offset, "warning" if abs(offset) > cadence else None)
        self.caption_offset.setToolTip(self.caption_time.toolTip())
        self.caption_count.setText(f"Frame {frame.index + 1:,} of {len(self.frames):,}")
        self._show_subtracted(frame)

    def _show_subtracted(self, frame):
        """Beside the time, that of the image subtracted; and, to choose
        another base, the link that takes this one."""
        mode, subtracted = self.diff_mode(), self._reference_of(frame.index)
        base = mode == "Base" and subtracted is None
        self.diff_hint.setText("the base" if base else f"minus {self.frames[subtracted].observed:%H:%M:%S}" if subtracted is not None else "")
        self.diff_hint.setToolTip(self.caption_time.toolTip())
        self.diff_hint.setVisible(bool(self.diff_hint.text()))
        self.set_base_link.setVisible(self.diff_mode_name == "Base")
        self.set_base_link.setEnabled(not base)
        self.set_base_link.setToolTip("This frame is the base" if base else "Subtract this frame from the others")

    def _provenance_tip(self, frame) -> str:
        lines = [f"Observed {frame.observed:%Y-%m-%d %H:%M:%S} UTC"]
        if frame.wanted != frame.observed:
            lines.append(f"Asked for {frame.wanted:%H:%M:%S} ({offset_text(frame.offset)})")
        subtracted = self._reference_of(frame.index)
        if subtracted is not None:
            lines.append(f"Minus the image of {self.frames[subtracted].observed:%H:%M:%S} UTC")
        if self.lwa_mode:
            lines.append(self.frame_notes.get(frame.index, ""))
            return "\n".join(line for line in lines if line)
        lines.append(f"Image id {frame.image_id if frame.image_id is not None else 'not looked up yet'} · source {frame.source_id}")
        lines.append(f"{frame.image_scale:.4g}″/px · scale correction {frame.scale_correction:.4f} · {frame.width:,} × {frame.height:,} px at ({frame.x0:g}, {frame.y0:g})″")
        lines.append(frame.url)
        return "\n".join(lines)

    def _show_message(self, text, spinner=None, details=None, retry="", go_to=None):
        """The well's message page: ``text``, a spinner with ``spinner``'s
        text, Show details for ``details`` (the error in full), a link named
        ``retry`` that fetches what is missing, and a way to the image at
        ``go_to`` (the nearest one, when the range has none)."""
        self._prompting = False
        self._go_to = go_to
        self.go_link.setVisible(go_to is not None)
        self.go_link.setToolTip(f"Load the images around {go_to:%Y-%m-%d %H:%M} UTC" if go_to is not None else "")
        self.message_label.setText(text)
        self.message_label.setVisible(bool(text))
        if spinner:
            self.message_activity.start(spinner)
            self.message_activity.show()
        else:
            self.message_activity.stop()
            self.message_activity.hide()
        self.details_text.setPlainText(details or "")
        self.details_text.hide()
        self.details_link.setText("Show details")
        self.details_link.setVisible(bool(details))
        self.frame_retry_link.setText(retry)
        self.frame_retry_link.setToolTip(LINK_TIPS.get(retry, ""))
        self.frame_retry_link.setVisible(bool(retry))
        self.well.setCurrentWidget(self.message)
        self._show_tools()

    def _show_empty(self):
        """Nothing is loaded: what a Load would bring."""
        self._nothing_loaded()
        start, end = self._fields()
        name = self.selected_name()
        if start is None or end is None or range_problem(start, end):
            text = "Give a range of times, then press Load."
        elif not name:
            text = f"Choose an instrument, then press Load for its images of {span_text(start, end)}."
        elif self._entry_named(name).data(2, NOTE_ROLE):  # (dimmed in the list)
            text = f"Helioviewer has {name} images only {self._entry_named(name).text(2)}: choose another time or instrument."
        else:
            text = f"Press Load for the {name} images of {span_text(start, end)}."
        self._show_message(text)
        self._prompting = True
        self.loaded_text, self.loaded_tone = "", None
        self._summarise()

    def _nothing_loaded(self):
        """No list of images, and no name of one over the well or on the title bar."""
        self.plan = self.loaded = None
        self.caption_name.setText("")
        self.setWindowTitle(TITLE)

    def _toggle_details(self):
        shown = self.details_text.isHidden()
        self.details_text.setVisible(shown)
        self.details_link.setText("Hide details" if shown else "Show details")

    def _refresh_controls(self):
        """What the footer offers, by the frames shown: with none there is
        nothing to play, compare or save, and OVRO-LWA's cannot be compared,
        reframed or linked to. A control that is off says why."""
        nothing = "" if self.frames else "Load images first"
        movie = self.lwa_mode and not nothing
        for button, _kind in self.transport_buttons:
            self._offer(button, nothing)
        for button in (self.save_btn, self.export_btn, self.use_btn):
            self._offer(button, nothing)
        for button in self.diff_buttons:
            self._offer(button, NO_DIFFERENCE if movie else nothing)
        self._offer(self.reframe_btn, NO_REGION if movie else nothing)
        self._offer(self.link_btn, NO_LINK if movie else nothing)

    @staticmethod
    def _offer(button, why_not):
        """``button`` works, or is off with ``why_not`` as its tooltip."""
        if button.isEnabled():
            button.setProperty("tip", button.toolTip())
        button.setEnabled(not why_not)
        button.setToolTip(why_not or button.property("tip"))

    def _cursor_set(self, when):
        self.time_chosen.emit(when)

    # ------------------------------------------------------------ difference

    def set_diff_mode(self, mode):
        if mode not in DIFF_MODES or mode == self.diff_mode_name:
            return
        if self.lwa_mode and mode != "None":
            return
        self.diff_mode_name = mode
        self.diff_buttons[DIFF_MODES.index(mode)].setChecked(True)
        self._find_base()
        if self.current is not None:
            self.show_frame(self.current)

    def cycle_diff_mode(self):
        if not self.diff_buttons[0].isEnabled():
            self.say(self.diff_buttons[0].toolTip())
            return
        modes = [mode for i, mode in enumerate(DIFF_MODES) if not self.diff_buttons[i].isHidden()]
        self.set_diff_mode(modes[(modes.index(self.diff_mode_name) + 1) % len(modes)])

    def set_base_here(self):
        if self.current is None:
            return
        if not self._ready(self.current):
            self.say("This frame has no image to subtract from the others")
            return
        self._base_time = self.frames[self.current].observed
        self._find_base()
        self.show_frame(self.current)

    def _find_base(self):
        """The base among the frames that have an image or are to get one:
        the one nearest the radio image's time, or the time last set by "Set
        base here" when the range holds it, else the first."""
        when = self._base_time
        if self.diff_mode_name == "Base = radio time":
            when = self.target.mark[1]
        elif when is not None and self.frames and not self.frames[0].observed <= when <= self.frames[-1].observed:
            when = None
        there = [frame for frame in self.frames if frame.state in (READY, LOADING)] or self.frames
        self.diff_base_index = there[0].index if there else 0
        if when is not None and there:
            self.diff_base_index = min(there, key=lambda f: abs((f.observed - when).total_seconds())).index
        if self.current is not None:
            self._show_caption(self.frames[self.current])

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
            return None, "This is the base frame: every other is shown minus it." if mode == "Base" else "There is no earlier image to subtract."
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
            return None, f"The image of {subtracted.observed:%H:%M:%S} UTC, to subtract from this one, has not come yet."
        image = difference_image(pixmap.toImage(), reference.toImage())
        if image is None:
            return pixmap, ""
        result = QPixmap.fromImage(image)
        self._diff_cache[key] = result
        while len(self._diff_cache) > DIFF_CACHE:
            self._diff_cache.popitem(last=False)
        return result, ""

    # ------------------------------------------------------------ playback and transport

    def toggle_play(self):
        self.playback.toggle()

    def _playing_changed(self, playing):
        self.play_btn.setIcon(transport_icon("pause" if playing else "play", theme_manager.palette))
        self._explain(self.play_btn, "Pause (P, Space)" if playing else "Play (P, Space)")

    def _check_fps(self, fps):
        button = self.fps_group.button(fps)
        if button is not None and not button.isChecked():
            button.setChecked(True)

    def _fps_changed(self, fps):
        self._check_fps(fps)
        self.settings.setValue(KEY.format("fps"), fps)

    def fps(self) -> int:
        return self.playback.fps

    def first_frame(self):
        self.band.step_frame(-1, to_end=True)

    def prev_frame(self):
        self.band.step_frame(-1)

    def next_frame(self):
        self.band.step_frame(1)

    def last_frame(self):
        self.band.step_frame(1, to_end=True)

    # ------------------------------------------------------------ zoom and reframe

    def zoom_in(self):
        self.view.zoom_in()

    def zoom_out(self):
        self.view.zoom_out()

    def fit(self):
        self.view.fit()

    def _zoom_changed(self):
        self.zoom_label.setText(self.view.zoom_text())

    def _show_tools(self):
        """The zoom and the line under the well are there with a frame to
        zoom and to read off, and rest while a message has its place."""
        shown = self.view.frame is not None
        self.zoom_row.setVisible(shown)
        self.readout.setVisible(shown)
        in_view = self.well.currentWidget() is self.view
        self.zoom_row.setEnabled(in_view)
        self.readout.set_image_shown(in_view)

    def _toggle_reframe(self):
        if self.reframe_btn.isEnabled():
            self.reframe_btn.toggle()
        else:
            self.say(self.reframe_btn.toolTip())

    def _reframe_toggled(self, on):
        if on:
            if self.view.frame_geometry is None or self.well.currentWidget() is not self.view:
                self.reframe_btn.setChecked(False)
                self.say("Wait for the image, then drag a box on it" if self.loading else "Go to a frame that has its image, then drag a box on it")
                return
            self.playback.pause()
            self.view.start_reframe()
        elif self.view.reframing:
            self.view.cancel_reframe()

    def _reframe_requested(self, region):
        self._set_region(region)
        self.load()

    def _reframe_ended(self):
        if self.reframe_btn.isChecked():
            self.reframe_btn.setChecked(False)

    def back_to_full_field(self):
        self._set_region(None)
        self.load()

    def _escape(self):
        if self.view.reframing:
            self.view.cancel_reframe()
        elif self.band.cancel_drag():
            pass
        elif self.filter_edit.hasFocus() and self.filter_edit.text():
            self.filter_edit.clear()
        elif self.band.axis.zoomed:
            self.band.axis.whole_range()

    # ------------------------------------------------------------ what the exports ask

    def export_frames(self):
        return list(self.frames)

    def current_frame_index(self):
        return self.current or 0

    def source_name(self):
        """What the frames show: the instrument, and the one laid over it."""
        if self.loaded is not None and self.loaded.overlay is not None:
            return f"{self.instrument_name()} + {self.loaded.overlay[0].name}"
        return self.instrument_name()

    def instrument_name(self):
        if self.lwa_mode and self.frames:
            held = self.caption_name.text().split(" · ")[0]
            return held or lwa.ALL_BANDS
        if self.plan is not None:
            return self.plan.source.name
        return self.selected_name() or "Helioviewer"

    def band_zoom(self):
        axis = self.band.axis
        if not axis.zoomed:
            return None
        return axis.datetime_of(axis.start), axis.datetime_of(axis.end)

    def overlay_painter(self):
        """``fn(painter, frame, width, height)``: the overlays as the view draws
        them, for that frame's geometry; None when none is on."""
        if self.lwa_mode or not any(self.view.overlays.values()) or self.view.overlay_scene() is None:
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

    def _footer_buttons(self):
        return self.diff_buttons + [self.reframe_btn, self.link_btn, self.save_btn, self.use_btn, self.export_btn]

    @staticmethod
    def _saving(bar, button):
        """What ``button``'s short label gives up of ``bar``'s width."""
        pair = button.property("labels")
        if not pair or not button.isVisibleTo(bar):
            return 0
        metrics = button.fontMetrics()
        return max(0, metrics.horizontalAdvance(pair[0]) - metrics.horizontalAdvance(pair[1]))

    @classmethod
    def _bar_widths(cls, bar, buttons, compact) -> tuple:
        """The widths ``bar`` wants with every label in full and with the
        short ones: its hint, plus or minus what the shortened labels give up."""
        hint = bar.sizeHint().width()
        saved = sum(cls._saving(bar, button) for button in buttons)
        return (hint + saved, hint) if compact else (hint, hint - saved)

    def _footer_short(self, level):
        """The footer's buttons with short labels at ``level``: 0 none, 1 only
        the longest label (the link's), 2 all."""
        return ([], [self.link_btn], self._footer_buttons())[level]

    def _footer_width(self, level):
        """The width the footer wants at ``level`` (_footer_short)."""
        now = sum(self._saving(self.footer, b) for b in self._footer_short(self._footer_compact))
        then = sum(self._saving(self.footer, b) for b in self._footer_short(level))
        return self.footer.sizeHint().width() + now - then

    def _fit_labels(self):
        """Each bar shortens its labels when its full ones would not fit the
        window, so nothing is ever cut off: the footer first (it is the
        wider; its longest label alone first, then all), then the header
        too; under ``NARROW_WIDTH`` the band also drops its flare lane. The
        bars do not size the window (they would hold it at their full
        labels); the window itself stops where the short ones end."""
        width = self.width()
        # The short widths are taken before the labels change: the segments
        # sit in frames of their own, and a bar only learns their new widths
        # with the next layout pass
        header_full, header_short = self._bar_widths(self.header, self.span_buttons + self.step_buttons, self._compact)
        footer_short = self._footer_width(2)
        footer = next((level for level in (0, 1) if self._footer_width(level) <= width), 2)
        self._set_compact(header_full > width or width < NARROW_WIDTH, footer)
        self.setMinimumWidth(max(header_short, footer_short))
        self.band.set_compact(width < NARROW_WIDTH)

    def _set_compact(self, compact, footer=None):
        """Short header labels when ``compact``; the footer's at ``footer``'s
        level (_footer_short), all short with the header's."""
        footer = 2 if compact else (footer or 0)
        if compact == self._compact and footer == self._footer_compact:
            return
        self._compact, self._footer_compact = compact, footer
        for button in self.span_buttons + self.step_buttons:
            self._label(button, compact)
        short = self._footer_short(footer)
        for button in self._footer_buttons():
            self._label(button, button in short)

    @staticmethod
    def _label(button, short):
        labels = button.property("labels")
        if labels:
            button.setText(labels[1] if short else labels[0])

    def activity_area(self):
        """Where a pill says what is going on (ui.activity): over the picture."""
        return getattr(self, "well", None)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_labels()

    def _export_dialog(self):
        """The window of an export under way, or None."""
        dialog = self.findChild(WorkDialog)
        return dialog if dialog is not None and dialog.isVisible() else None

    def work_to_stop(self):
        """What closing the window stops, for SolarViewer to ask about as it
        closes (not a fetch for the viewer: nothing is lost with that)."""
        dialog = self._export_dialog()
        return "The Helioviewer browser is still exporting" if dialog is not None and dialog.writes else ""

    def closeEvent(self, event):
        if self._closing:  # closed once already: there is nothing left to stop
            event.accept()
            return
        # An export under way goes first: its dialog says it is stopping
        dialog = self._export_dialog()
        if dialog is not None:
            self._close_after_export = True
            dialog.reject()
            event.ignore()
            return
        self._closing = True
        self.playback.pause()
        self._note_timer.stop()
        self._drop_planner()
        if self.lwa_loader is not None:
            self._abandon_lwa(self.lwa_loader)
            self.lwa_loader = None
        self._drop_events_fetch()
        _park(self.sources_thread)
        self.loader.close(wait_ms=0)  # a request under way is parked, not waited for
        self.settings.setValue(KEY.format("list_width"), self.splitter.sizes()[0])
        # The frames go now: the theme's hold on the window can outlast it
        self.view.set_frame(None)
        self.frames = []
        self.plan = None
        self._diff_cache.clear()
        if self.testAttribute(Qt.WA_DeleteOnClose):
            theme_manager.unregister_owner(self)
        QTimer.singleShot(0, partial(_open_windows.pop, self, None))  # (not while Qt is closing it)
        event.accept()


def main():
    """The command heliobrowser."""
    import sys

    from .ui.app import create_app
    from .ui.qt_exit import close_on_interrupt
    from .utils.command_line import command, utc

    parser = command(
        "Helioviewer browser: images of SDO, SOHO, STEREO and others around a time",
        "  heliobrowser                     # Open it on the range last used\n"
        "  heliobrowser 2023-03-10          # Images of that day\n"
        "  heliobrowser 2023-03-10T13:25    # Images around that time",
    )
    parser.add_argument("time", nargs="?", type=utc, help="A date, or a time (UTC), whose images are loaded at once")
    args = parser.parse_args()
    app = create_app(args.theme)
    asked = {"at": args.time}
    if args.time is not None and not isinstance(args.time, datetime):
        midnight = datetime.combine(args.time, time())
        asked = {"start": midnight, "end": midnight + timedelta(days=1)}
    window = open_helioviewer(**asked)  # (kept, or it would go again)
    close_on_interrupt(window)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
