#!/usr/bin/env python3
"""
The Solar activity window: what happened on the Sun on a day and what was on at
a time of it, such as that of the open image, from the archives that keep it.

    +------------------------------------------------------------------+
    | < 2023-03-10 >  4 flares, strongest C7.1 ...    What is this?  @ |  head
    | At 13:25:00, the time of your image     Images of the Sun  ...   |  moment
    | C2.5 flare since 13:12 (peak 13:33) · wind 397 km/s              |
    | the day at a glance: X-rays, flares, radio bursts, CMEs          |  day band
    | [Events | Flare lists | Dynamic spectra | Images | CMEs | ...]   |  pages
    +------------------------------------------------------------------+

A day that is chosen is fetched by itself, and what could not be had is said
once, over everything, with one way to ask for it again.
"""

import logging
import os
import sys
import time
import traceback
from datetime import date, datetime, timedelta
from typing import Optional

from PyQt5.QtCore import QEvent, QSize, Qt, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices, QKeySequence
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QFrame,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QShortcut,
    QVBoxLayout,
    QWidget,
)

from ..solar_context.archives import NotCovered, still_growing, utc_today
from ..solar_context.cme_alerts import DONKI_FIRST
from ..solar_context.context_images import has_its_own
from ..ui.activity import ActivityLabel
from ..ui.app_keys import show_keys_of
from ..ui.busy import busy
from ..ui.date_picker import attach_date_picker
from ..ui.download_parts import abandon
from ..ui.geometry import bring_forward
from ..ui.indicator import STOP
from ..ui.messages import clear_fault, fault, not_opened, toast
from ..ui.styles import SPACE_L, SPACE_S, set_tone
from ..ui.widgets import ScrollPage, icon_button, link_button, segmented
from ..ui.work_window import ViewWindow
from ..utils.reasons import OFFLINE, because, clause, ended
from ..utils.typed_times import TYPE_EITHER, typed_time
from ..utils.words import grouped, listed
from . import day_events
from . import noaa_events as ne
from .cache import _noaa_cache
from .conditions_tab import ConditionsTabMixin
from .context_images_tab import ContextImagesTabMixin, are_dated
from .day_axis import DayAxis, DayBand
from .day_events import MARKS_NOTE, band_lanes, class_order, clock_hours, cme_row, day_rows
from .day_records_view import SPECTRUM_TIP, DayRecordsMixin
from .explained import explain
from .moment import Moment, Way, fill_menu
from .open_image import OpenImage
from .pages import CMES, EVENTS, IMAGES, INDICES, LISTS, REGIONS, SPECTRA, Pages
from .radio_spectra_tab import RadioSpectraTabMixin
from .widgets import (
    FACTS_APART,
    SORT_ROLE,
    ElidedLabel,
    EventTable,
    Headline,
    set_source_note,
    source_note,
)
from .workers import ASK_ANEW_S, FetchWorker, FileSaver, GoesDayWorker, is_due, saved_early

logger = logging.getLogger(__name__)

TITLE = "Solar activity"
DATE_FORMAT = "%Y-%m-%d"
ASK_AFTER_MS = {"chosen": 0, "stepped to": 600}  # when a day is asked for: not each one that is stepped over
JOB_AFTER_MS = 200  # what takes no longer is not said
JOB_WIDTH, JOB_NARROW, JOB_FROM = 240, 208, 1000  # pixels for what is under way, less in a window under the last
COMPACT_HEIGHT = 690  # with less than this under the head the X-ray curve in the band is lower
AROUND_H = 1.0  # hours to each side of a time that Helioviewer opens on

PAGES = {
    EVENTS: "The day's flares, radio bursts and CMEs, in order of time",
    LISTS: "Flares that EOVSA and STIX found, fainter ones than NOAA's among them, and HEK's coronal waves",
    SPECTRA: "Those of the day, from the ground and from space",
    IMAGES: "The Sun that day, as telescopes on the ground and in space saw it",
    CMES: "Coronal mass ejections of the day and of three days to each side",
    REGIONS: "The active regions on the disk, and how likely each was to flare",
    INDICES: "The solar wind and the Earth's field that day: Kp, Dst, F10.7 and sunspots",
}

DATE_TIP = "The day to show. A time after it, 2023-03-10 13:25, is marked in the day (Ctrl+F)"
FETCHING = "Fetching {day}…"
NOT_FETCHED = "{day} is not fetched"
NOT_YET = "{day} has not happened yet"
NOT_SHOWN = "{day} could not be shown"
NOTHING_HAD = "Nothing of {day} could be fetched"
NOTHING_HERE = "Nothing of this day could be fetched"  # where one looks for it, on each page
MARK_A_TIME = "Click a time in the day to see what was on"
DAY_COMES = "Its flares, radio bursts, CMEs, regions, images and dynamic spectra, from the archives of NOAA, NASA and others"
KEPT_DAYS = "Days that were fetched before are shown without a connection"
QUIET_DAY = "No event is listed for this day, but its X-rays, protons and solar wind are"
FETCHING_GOES = "Fetching the X-ray flux…"
GOES_NOT_FETCHED = "Not fetched"
GOES_FAILED = "The X-ray flux could not be fetched"
EMPTY_LIST = "NOAA's list has nothing for this day"
INDEX_NAMES = {"kp_index": "daily Kp", "f107_flux": "F10.7 flux"}  # the parts of the indices
FETCH_TIP = "Fetch again (F5): asks the archives for the lists and images of this day once more"
STATION_TIP = "The burst as one of its stations saw it, from the e-CALLISTO archive"
FETCH_BUSY_TIP = "This day is being fetched"
NO_EVENTS = "The events could not be fetched"
NO_EVENTS_SAVED = "The events of this day are not fetched"
NO_CMES_YET = "The CMEs of this day are not fetched"
OPEN_CME_TIP = "Open this CME's page at {source} in the browser (Enter)"
FILTERS = {
    "All": "Every event of the day",
    "X-ray": "Flares in the X-rays that GOES measures",
    "H-alpha": "Flares seen in H-alpha from the ground",
    "Radio": "Radio bursts and noise storms",
    "CME": "Coronal mass ejections: clouds of the corona thrown out into space",
    "Other": "Filaments, prominences and the rest",
}
ALL = "All"
EVENT_COLUMNS = [
    "Time (UTC)", "Peak", "Duration", "Kind", "Class", "Location or frequency", "Region", "Detail", "Observatory",
]
CDAW_CREDIT = '<a href="https://cdaw.gsfc.nasa.gov/CME_list/">CDAW LASCO catalogue</a>'
DONKI_CREDIT = '<a href="https://ccmc.gsfc.nasa.gov/tools/DONKI/">NASA DONKI</a>'
EVENT_LIST_CREDIT = '<a href="https://www.spaceweather.gov/products/solar-and-geophysical-event-reports">{source}</a>'
CALLISTO_CREDIT = '<a href="https://soleil.i4ds.ch/solarradio/">e-CALLISTO</a> (C. Monstein)'
EVENT_TIPS = {
    "Time (UTC)": f"From its start to its end ({MARKS_NOTE})",
    "Class": "The GOES class of an X-ray flare, the importance of an H-alpha one, the type of a radio burst: "
    "each says in its tooltip what it means",
    "Location or frequency": "Where on the disk: degrees north or south and east or west of its middle. Or the radio frequencies",
    "Region": "NOAA's number of the active region",
    "Detail": "The fluence of an X-ray flare, the flux of a burst at one radio frequency, the speed of a shock or a CME",
}
CME_COLUMNS = [
    "Time (UTC)", "Speed (km/s)", "Source", "Half angle", "Earth-directed", "At Earth (UTC)", "Width",
    "Speed class",  # (slow, moderate, fast: not a flare's class)
    "Note", "Page",
]
CME_FIGURES = "Speed (km/s)", "Half angle", "Width"
CME_TIPS = {
    "Time (UTC)": "When it was first seen",
    "Speed (km/s)": "NASA DONKI gives its speed in space, the CDAW catalogue its speed across the plane of the sky",
    "Source": "Where its axis meets the Sun, in NASA's analysis",
    "Half angle": "Half the opening angle of its cone, in NASA's analysis",
    "Earth-directed": "Yes: NASA's model run has it reach Earth, or it left within 45° of the line to Earth. —: not known",
    "At Earth (UTC)": "When NASA's model run has it arrive",
    "Width": "Its angular width in the plane of the sky",
    "Speed class": "Slow below 500 km/s, Moderate below 1,000, Fast below 2,000, Extreme from there on",
}
EARTH_COLUMN, SPEED_CLASS_COLUMN, NOTE_COLUMN, PAGE_COLUMN = (
    CME_COLUMNS.index(name) for name in ("Earth-directed", "Speed class", "Note", "Page")
)


def _event_credits(events):
    """The Events page's sources, naming where the list on show came from."""
    # (one with events that does not say is an old one, of SolarMonitor's)
    known = getattr(events, "source", "") or ("solarmonitor" if events else "swpc")
    source = ne.SOURCE_NAMES.get(known, ne.SOURCE_NAMES["swpc"])
    return f"Data sources: {EVENT_LIST_CREDIT.format(source=source)}, {CALLISTO_CREDIT}"


def _in_the_future(day):
    return day > utc_today()


def typed_day(text, day=None):
    """What was typed for a day, or a time of the ``day`` on show: (its date, the
    time in hours or None). None if it is neither."""
    typed = typed_time(text)
    when = typed and typed.on(day)
    return when and (when.date(), None if typed.clock is None else clock_hours(when))


class NOAAEventsViewer(
    ConditionsTabMixin, DayRecordsMixin, RadioSpectraTabMixin, ContextImagesTabMixin, ViewWindow
):
    """The window. ``initial_date`` is the day it opens on, yesterday if none; a
    datetime (of an image) is also the time marked in it."""

    # With every lane of the spectra, the controls of a page on a line of their own, and the table of regions whole
    least = QSize(820, 632)

    def __init__(self, parent=None, initial_date: Optional[date] = None):
        super().__init__(TITLE, remembers="solar_activity", parent=parent)

        self.image_downloads = {}  # Keep references to replies
        self.image_viewers = []  # Keep references to open image windows

        self.worker = None
        self.goes_worker = None
        self.goes_day_worker = None
        self.records_worker = None
        self.day_records = {}  # of the date on show: key -> record
        self.dh_worker = None
        self.events = []
        self.events_rows = []  # what the Events page and the band show
        self.regions = []  # the active regions, as rows of the same kind (day_events.region_row)
        self.chosen = None  # the one of them that the block over the band is about
        self.download_queue = []
        self.image_savers = {}  # file path -> its ImageSaver
        self.files_coming = {}  # for the main window: what it is -> (its ArchiveFile, what is done when that has ended)
        self.shown_date = None  # the date the tables and images are of
        self._spectra_date = None  # the date of the last spectra fetched
        self._jobs = {}  # what is running, oldest first: key -> [text, how to cancel it]
        self._fetch_spectra = True  # whether the fetch under way goes on to the spectra
        self._notes_before = []  # (label, what it said) of the empty pages, during a fetch
        self._no_list = ""  # why the Events table lacks NOAA's list
        self._day_text = ""  # what there is to say of a day with nothing to show
        self._missing = {}  # what could not be had of the day on show: kind -> its names
        self._told = ""  # what the banner says of that
        self._closing = False
        self._asked = {}  # the days that were asked for by themselves, and when
        self._tried = {}  # the days whose lists were asked for, by whomever, and when
        self._lacking = False  # whether the day on show was here, but not all of its lists
        self._cursor_after_load = None  # where the cursor goes when the date being loaded is in
        self._with_image = False  # the time marked is that of the open image, and goes with it
        self._facts_before_bad_date = ""

        self.day_axis = DayAxis(self)
        self.image = OpenImage(self)
        self._ask_timer = QTimer(self, singleShot=True, timeout=self._ask_by_itself)
        self._ask_after = 0  # its wait for the day on show, in ms
        self._job_timer = QTimer(self, singleShot=True, interval=JOB_AFTER_MS, timeout=self._show_jobs)

        self.init_ui()
        self.image.changed.connect(self._image_changed)

        self.go_to(initial_date or utc_today() - timedelta(days=1))

    # ------------------------------------------------------------- the day

    def _set_date(self, value):
        # (strftime leaves out the zeros of a year before 1000: it would not read back)
        self.date_edit.setText(f"{value.year:04d}-{value.month:02d}-{value.day:02d}")

    def _date_committed(self, stepped=False):
        """What is in the field is the day to show, and the time, if there is
        one, the one to mark. A day fetched before shows at once; what is on show
        stays until it is in, and is replaced in one go. Any other is asked for:
        one that was ``stepped`` to after a moment, as it can be on the way."""
        typed = typed_day(self.date_edit.text(), self.shown_date)
        day = self.selected_date()
        if day is None:
            return
        if typed[1] is not None:
            self.go_to(datetime.combine(day, datetime.min.time()) + timedelta(hours=typed[1]))
            return
        self._set_date(day)  # (as it is written everywhere)
        on_show = day == self.shown_date and self.day_axis.day == day
        if "fetch" in self._jobs:  # (its result may be queued with the thread gone)
            if self.worker.event_date == day:
                return
            if not self.worker.only_cached:  # (cut short: the rest is asked for once it is on show again)
                self._asked.pop(self.worker.event_date, None)
                self._tried.pop(self.worker.event_date, None)
            self._cancel_fetch()
        elif on_show and not self._can_have_grown(day):
            return
        self._ask_timer.stop()
        self._ask_after = ASK_AFTER_MS["stepped to" if stepped else "chosen"]
        if on_show:  # (back before the other was in, which had stopped what was under way; or today, once more)
            self._lacking = self._lacking or self._can_have_grown(day)
            self._ask_timer.start(self._ask_after)
            return
        self.stop_dh_spectra()
        if self._spectra_date is not None and self.unreachable_spectra():
            self._spectra_wanted.pop(self._spectra_date, None)  # (asked for once more when somebody comes back to the day)
        if _noaa_cache.was_fetched(day):
            self._start_fetch(day, only_cached=True)
        else:
            self._show_nothing(day, (NOT_YET if _in_the_future(day) else FETCHING).format(day=day))
            if not _in_the_future(day):
                self._ask_timer.start(self._ask_after)

    def _ask_by_itself(self):
        """The day has been on show for a moment: what is not here of it is
        asked for: its lists or, with those here, the images of the groups that
        are on, and the spectra if their page is looked at."""
        day = self.shown_date
        if self.on_its_way() or self._lacking:
            self._asked[day] = time.time()
            self.fetch_data(with_spectra=False, day=day)  # (the field may have another half typed)
        elif not self._day_text:
            self._ask_groups()
            if not self.images_shown:
                self._show_current_list()  # (it says that they are coming)
            if self.pages.name() == SPECTRA:
                self.want_spectra()

    def _show_nothing(self, day, text):
        """The date has no data yet: nothing of another date stays under it.
        ``text`` says how it is, over the band; the pages say what they are for."""
        self._leave_goes_day()
        self._leave_day_records()
        self._spectra_date = None  # the lanes go by the date on show
        self._missing = {}
        self._tell_missing()
        self._lacking = False
        self.chosen = None
        self._day_text = text
        self.day_band.set_chosen([])
        self.day_axis.set_chosen(None)
        self._set_shown(day)
        self.events = []
        self.summary_label.setText("")
        self.clear_tables()
        self._show_rows([])
        self._say_events_source(None)
        self.cme_info_label.setText("")
        self.clear_regions_and_indices()
        self.clear_context_images()
        self.clear_dh_spectra_ui()
        self.display_ecallisto_bursts(None, fetched=False)
        self.day_band.set_goes_text("")
        self._clear_record_views()
        self._say_what_pages_are_for()
        self.pages.offer(LISTS, self.on_its_way())
        self._say_moment()

    def _set_shown(self, day):
        """``day`` is the one on show from now on."""
        self.shown_date = day
        self.setWindowTitle(f"{day} — {TITLE}")
        self.day_axis.set_day(day)
        self.plot_goes_btn.setVisible(not _in_the_future(day))
        self._follow_jobs()  # (Fetch again is not for a day to come)

    def on_its_way(self):
        """Whether nothing of the day on show is here yet, but is asked for."""
        return self._day_text == FETCHING.format(day=self.shown_date)

    def _step_day(self, days):
        """Go to the day before or after, at the same clock time."""
        day = self.selected_date()
        if day is not None:
            try:
                self._set_date(day + timedelta(days=days))
            except OverflowError:
                self.say(f"There is no day {'before' if days < 0 else 'after'} {day}")
                return
            self._date_committed(stepped=True)

    def go_to(self, when):
        """To the date of ``when``, and for a datetime to its time as well."""
        timed = isinstance(when, datetime)
        self._cursor_after_load = None
        self._set_date(when.date() if timed else when)
        self._date_committed()
        if timed and "fetch" in self._jobs and self.worker.only_cached:
            self._cursor_after_load = clock_hours(when)  # not over the date on show now
        elif timed:
            self._mark_time(clock_hours(when))

    def _mark_time(self, hours):
        """The cursor goes to ``hours`` of the day in the field: with the image
        from now on, if it is that of the image."""
        self.day_axis.set_cursor(hours, by_reader=False, exact=True)
        self._with_image = self._is_of_image(hours)

    def selected_date(self) -> Optional[date]:
        """The date in the field; if it is not one, None, and it says so."""
        typed = typed_day(self.date_edit.text(), self.shown_date)
        set_tone(self.date_edit, "error" if typed is None else None)
        if typed is None:
            if self.summary_label.text() != TYPE_EITHER:
                self._facts_before_bad_date = self.summary_label.text()
            self.summary_label.setText(TYPE_EITHER)
            return None
        if self.summary_label.text() == TYPE_EITHER:
            self.summary_label.setText(self._facts_before_bad_date)
        return typed[0]

    def closeEvent(self, event):
        """Leave what is running to end by itself: a stalled server must not
        hold the window up as it closes."""
        self._closing = True
        self._ask_timer.stop()
        for _, cancel in reversed(list(self._jobs.values())):
            cancel()
        self._jobs.clear()
        self.stop_dh_spectra()
        self._leave_goes_day()
        self._leave_day_records()
        self.leave_image_downloads()
        self.leave_image_lookups()
        for viewer in (self._spectrum_viewer, self._callisto_view):
            if viewer is not None:
                viewer.close()
        for viewer in list(self.image_viewers):
            viewer.close()  # (each is a window of its own, with its Save tied to this one)
        self._show_jobs()
        self._let_go_of_images()
        super().closeEvent(event)

    def _let_go_of_images(self):
        """What a closed window has no use for: a date's lanes alone take a
        couple of hundred megabytes, and Python can hold on to the window."""
        self.clear_dh_spectra_ui()
        self.clear_context_images()
        self.images_at = {}
        self.radio_images = []

    # What is running, at the right of the head: the fetch, the X-ray curve and
    # saved images overlap, and the line lasts until the last of them has ended

    def begin_job(self, key, text, cancel):
        """Show ``text`` until ``end_job(key)``; ``cancel()`` is what Stop calls
        to end this job early. That it failed the last time is said no more."""
        clear_fault(self, key)
        self._jobs[key] = [text, cancel]
        self._follow_jobs()

    def update_job(self, key, text):
        if key in self._jobs:
            self._jobs[key][0] = text
            self._follow_jobs()

    def end_job(self, key):
        self._jobs.pop(key, None)
        self._follow_jobs()

    def _follow_jobs(self):
        """What has only just begun is not said yet: most of it is over before
        one could read it."""
        if self._jobs and self.activity_line.isHidden():
            if not self._job_timer.isActive():
                self._job_timer.start()
        else:
            self._show_jobs()
        fetching = "spectra" in self._jobs or "fetch" in self._jobs and not self.worker.only_cached
        to_come = self.shown_date is not None and _in_the_future(self.shown_date)
        self.fetch_btn.setEnabled(not fetching and not to_come)
        self.fetch_btn.setToolTip(
            FETCH_BUSY_TIP if fetching else NOT_YET.format(day=self.shown_date) if to_come else FETCH_TIP
        )

    def _show_jobs(self):
        """The latest job is the one shown, and the one Stop ends."""
        running = bool(self._jobs)
        if running:
            self.activity_line.start(list(self._jobs.values())[-1][0])
        else:
            self._job_timer.stop()
            self.activity_line.stop()
        self.activity_line.setVisible(running)
        self.cancel_btn.setVisible(running)

    def cancel_latest_job(self):
        if not self._jobs:
            return
        key = list(self._jobs)[-1]
        cancel = self._jobs.pop(key)[1]
        cancel()
        self._follow_jobs()

    def say(self, text):
        """A short note over the foot of the window, gone after a few seconds."""
        toast(self, text, tone="info")

    # ------------------------------------------------------------ the parts

    def init_ui(self):
        """Initialize the user interface."""
        self._fill_head()
        # (what is put into something that has its place already is styled once)
        view = QWidget()
        self.set_view(view)
        layout = QVBoxLayout(view)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)

        # Always there, whatever the page: a time of the day, and all of the day
        top = QFrame(view)
        top.setObjectName("TopBar")
        layout.addWidget(top)
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(0)
        self.moment = Moment(lambda: self.choose(None))
        top_layout.addWidget(self.moment)

        self.plot_goes_btn = link_button("X-ray curve", self.plot_goes_xray)
        self.plot_goes_btn.setToolTip("The GOES X-ray flux of this day in a window of its own, to read off and to save")
        self.whole_day_btn = link_button("Whole day", self.day_axis.whole_day)
        self.whole_day_btn.setToolTip("Back to the whole day (R)")
        self.day_band = DayBand(self.day_axis, self.plot_goes_btn, self.whole_day_btn)
        self.day_band.event_pressed.connect(self.choose)
        self.day_band.image_pressed.connect(self.go_to_image)
        self.day_band.menu_asked.connect(self._event_menu)
        top_layout.addWidget(self.day_band)
        view.installEventFilter(self)

        around = QVBoxLayout()
        around.setContentsMargins(SPACE_L, SPACE_S, 0, SPACE_S)
        layout.addLayout(around, 1)
        self.pages = Pages(PAGES)
        around.addWidget(self.pages)
        self._create_events_page(self.pages.add(EVENTS, QWidget()))
        self._create_lists_view(self.pages.add(LISTS, QWidget()))
        self._create_radio_spectra_tab(self.pages.add(SPECTRA, QWidget()))
        self._create_context_images_tab(self.pages.add(IMAGES, QWidget()))
        self._create_cme_page(self.pages.add(CMES, QWidget()))
        self._create_regions_view(self.pages.add(REGIONS, ScrollPage(QWidget())))
        self._create_indices_view(self.pages.add(INDICES, QWidget()))
        self.pages.changed.connect(self._page_changed)
        self._empty_notes = {  # what the pages say with nothing on them
            EVENTS: self.events_table.empty_note, LISTS: self.lists_table.empty_note, SPECTRA: self.spectra_empty,
            IMAGES: self.images_empty, CMES: self.cme_table.empty_note, REGIONS: self.ar_table.empty_note,
            INDICES: self.indices_empty,
        }

        self.setFocusPolicy(Qt.ClickFocus)  # (as focusInEvent says)
        self.day_band.setFocus()

        self.day_axis.cursor_set.connect(self._cursor_chosen)
        self.day_axis.cursor_changed.connect(self._cursor_moved)
        for keys, slot in (
            ("Alt+Left", lambda: self._step_day(-1)),
            ("Alt+Right", lambda: self._step_day(1)),
            ("[", lambda: self.day_band.step_event(-1)),
            ("]", lambda: self.day_band.step_event(1)),
            ("Esc", self._clear_time),
            ("F5", self.fetch_again),
            ("Ctrl+F", self._to_date_field),
            ("Ctrl+Tab", lambda: self.pages.step(1)),
            ("Ctrl+Shift+Tab", lambda: self.pages.step(-1)),
            ("Ctrl+PgDown", lambda: self.pages.step(1)),
            ("Ctrl+PgUp", lambda: self.pages.step(-1)),
            ("?", lambda: show_keys_of(self)),  # (F1 does it in every window)
        ):
            QShortcut(QKeySequence(keys), self, slot)

    def _fill_head(self):
        """The day and its facts at the left; at the right what is under way,
        what this window is, and asking for the day once more."""
        head = self.head
        head.subject.hide()  # (the day and its headline are)
        head.add_lead(icon_button("chevron-left", "Day before (Alt+Left)", lambda: self._step_day(-1)))
        self.date_edit = head.add_lead(QLineEdit())
        self.date_edit.setAccessibleName("Day, UTC")
        self.date_edit.setToolTip(DATE_TIP)
        self.date_edit.setFixedWidth(136)
        attach_date_picker(self.date_edit, lambda text: self._date_committed(), fmt=DATE_FORMAT)
        self.date_edit.editingFinished.connect(self._date_committed)
        head.add_lead(icon_button("chevron-right", "Day after (Alt+Right)", lambda: self._step_day(1)))
        self.summary_label = head.add_lead(Headline())

        self.activity_line = head.add_step(ActivityLabel(label=ElidedLabel(mode=Qt.ElideMiddle)))
        self.activity_line.hide()
        self.cancel_btn = head.add_step(STOP, self.cancel_latest_job)
        self.cancel_btn.setToolTip("Stop what is named here. Anything else goes on")
        self.cancel_btn.hide()
        self.help_btn = head.add_step("What is this?", self.explain)
        self.help_btn.setObjectName("GhostButton")
        self.help_btn.setToolTip("What this page shows, and what its words mean")
        self.fetch_btn = head.add_step(icon_button("refresh-cw", "Fetch again (F5)", self.fetch_again))
        self.fetch_btn.setToolTip(FETCH_TIP)

    def _to_date_field(self):
        self.date_edit.setFocus(Qt.ShortcutFocusReason)
        self.date_edit.selectAll()

    def eventFilter(self, watched, event):
        """The view is as high as the window and the banner leave it."""
        if watched is self.view and event.type() == QEvent.Resize:
            self.day_band.set_compact(event.size().height() < COMPACT_HEIGHT)
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # (one width whatever it says, so that the headline stands still)
        self.activity_line.setFixedWidth(JOB_WIDTH if event.size().width() >= JOB_FROM else JOB_NARROW)

    def focusInEvent(self, event):
        """A click on what does not take the keys itself gives them to the band,
        as opening the window does: Left and Right move the time marked."""
        super().focusInEvent(event)
        self.day_band.setFocus(event.reason())

    def keyPressEvent(self, event):
        """Left and Right, and the keys that zoom, that no widget had a use for. A table at
        the end of its row passes the first on, which is not a move of the cursor."""
        if isinstance(self.focusWidget(), QAbstractItemView) or not self.day_axis.take_key(event):
            super().keyPressEvent(event)

    def _page_changed(self, name):
        """What a page shows is asked for once somebody looks at it. Left and
        Right go on moving the time marked, but for who chose the page by them."""
        if self.focusWidget() is None or not self.pages.track.isAncestorOf(self.focusWidget()):
            self.day_band.setFocus()
        if name == SPECTRA:
            self.want_spectra()
        elif name == IMAGES:
            self._process_download_queue()
        self._say_moment()  # (a way to the page that is on show is none)

    def _create_events_page(self, page):
        """All that happened, in one table in time order."""
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, SPACE_L, 0)
        layout.setSpacing(SPACE_S)

        self.filter_group = QButtonGroup(self)
        buttons = []
        for text, tip in FILTERS.items():
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.setToolTip(tip)
            button.setCheckable(True)
            button.setChecked(text == ALL)
            self.filter_group.addButton(button)
            buttons.append(button)
        self.filter_group.buttonClicked.connect(lambda button: self._apply_filter())
        self.pages.give(EVENTS, segmented(buttons))

        self.events_table = EventTable(EVENT_COLUMNS, page, tips=EVENT_TIPS, figures=("Duration",))
        self.events_table.give_way = (EVENT_COLUMNS.index("Detail"), EVENT_COLUMNS.index("Observatory"))
        self.events_table.event_chosen.connect(self.choose)
        self.events_table.opened.connect(lambda row: self._go_to_event(self.events_table.event_of(row)))
        self._offer_menu(self.events_table)
        layout.addWidget(self.events_table, 1)

        self.events_note = QLabel()  # where the list on show falls short of the final one
        self.events_note.setObjectName("Hint")
        self.events_note.setWordWrap(True)
        self.events_note.hide()
        layout.addWidget(self.events_note)
        self._events_credits = _event_credits(None)
        self.events_credits_label = source_note(self._events_credits)
        layout.addWidget(self.events_credits_label)

    def _create_cme_page(self, page):
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, SPACE_L, 0)
        layout.setSpacing(SPACE_S)

        self.cme_table = EventTable(CME_COLUMNS, page, tips=CME_TIPS, open_column=PAGE_COLUMN, figures=CME_FIGURES)
        self.cme_table.give_way = (NOTE_COLUMN,)
        self.cme_table.event_chosen.connect(self.choose)
        self.cme_table.opened.connect(self._open_cme_page)
        self._offer_menu(self.cme_table)
        layout.addWidget(self.cme_table, 1)

        self.cme_info_label = QLabel()
        self.cme_info_label.setWordWrap(True)
        self.cme_info_label.setObjectName("Hint")
        self.cme_info_label.hide()
        layout.addWidget(self.cme_info_label)

        self.cme_credits_label = source_note(f"Data source: {DONKI_CREDIT}")
        layout.addWidget(self.cme_credits_label)

    # ------------------------------------------------------------ the events

    def _apply_filter(self):
        """Only the rows of the kind chosen."""
        kind = self.filter_group.checkedButton().text()
        table = self.events_table
        for row in range(table.rowCount()):
            table.setRowHidden(row, kind != ALL and table.event_of(row)["kind"] != kind)
        if table.rowCount():
            of_it = {ALL: "", "Radio": "radio ", "Other": "other "}.get(kind, f"{kind} ")
            table.set_empty_text(self._no_list or f"No {of_it}events on this day")
        table._show_empty_note()

    def choose(self, event):
        """``event``, a row of day_events, is what the block over the band is
        about and what the band and the tables mark, None: none is. The time
        marked stays where it is."""
        if event is self.chosen:
            return
        self.chosen = event
        here = event is not None and event["day"] == self.shown_date  # (a CME can be of another day)
        kind = self.filter_group.checkedButton().text()
        if here and kind not in (ALL, event["kind"]) and any(row is event for row in self.events_rows):
            self.filter_group.buttons()[0].click()  # (its row would stay hidden)
        self.day_band.set_chosen([] if event is None else event.get("rows", [event]))
        self.day_axis.set_chosen(day_events.lasts(event) if here else None)
        for table in (self.events_table, self.lists_table, self.cme_table, self.ar_table):
            table.mark_event(event)
        self._say_moment()

    @staticmethod
    def _middle_of(event):
        """The time that an event is called by, in hours: its peak, or its begin;
        None for a region, which was there all day."""
        return event["begin"] if event["peak"] is None else event["peak"]

    def _go_to_event(self, event):
        """The time marked is that of ``event`` from now on."""
        hours = self._middle_of(event)
        if hours is None:
            return
        if event["day"] != self.shown_date:
            self.go_to(self._time_of(hours, event["day"]))
            return
        self._cursor_after_load = None
        self._mark_time(hours)

    def _show_event(self, event):
        """To an event from what was said of it: its row, and all about it."""
        self.pages.open(EVENTS)
        self.choose(event)

    def _offer_menu(self, table):
        """What the block over the band offers, at a right click on a row."""
        def show(place):
            index = table.indexAt(place)
            if index.isValid() and table.event_of(index.row()) is not None:
                self._event_menu(table.event_of(index.row()), table.viewport().mapToGlobal(place))

        table.setContextMenuPolicy(Qt.CustomContextMenu)
        table.customContextMenuRequested.connect(show)

    def _event_menu(self, event, place):
        self.choose(event)
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        fill_menu(menu, self._ways_from(event))
        menu.addSeparator()
        if self._middle_of(event) is None:
            pass
        elif event["day"] == self.shown_date:
            fill_menu(menu, [
                Way("Mark its time", "Marks the time of its peak or, where that is not known, of its start", lambda: self._go_to_event(event)),
                Way("Zoom to it", "The band, the spectra and the indices show the time about it", lambda: self._zoom_to(event)),
            ])
        else:
            fill_menu(menu, [Way(f"Go to {event['day']}", "The day it was first seen on", lambda: self._go_to_event(event))])
        menu.popup(place)

    def _zoom_to(self, event):
        begin, end = day_events.lasts(event) or (0, 24)
        around = max((end - begin) / 2, 0.25)
        self.day_axis.set_window(max(begin - around, 0), min(end + around, 24))

    # ------------------------------------------------------- the time marked

    def _clear_time(self):
        """Off a drag under way, then the event that is chosen, the time marked
        and the zoom, one after the other."""
        if self.day_axis.moves.cancel():
            return
        if self.chosen is not None:
            self.choose(None)
            return
        if self.day_axis.cursor is None:
            self.day_axis.whole_day()
        self.day_axis.set_cursor(None)

    def _cursor_chosen(self):
        """A choice of the reader's outranks the image's time still to come, and
        is what the block over the band is about now."""
        self._cursor_after_load = None
        self._with_image = False
        self.choose(None)

    def _cursor_moved(self):
        """The nearest row comes into view, the selected one of a tie; the
        selection stays the reader's."""
        self._say_moment()
        hours = self.day_axis.cursor
        if hours is None:
            return
        for table in (self.events_table, self.lists_table):
            rows = [r for r in range(table.rowCount()) if not table.isRowHidden(r) and table.item(r, 0).data(SORT_ROLE) is not None]
            if rows:
                selected = {index.row() for index in table.selectionModel().selectedRows()}
                nearest = min(rows, key=lambda r: (abs(table.item(r, 0).data(SORT_ROLE) - hours), r not in selected))
                table.scrollToItem(table.item(nearest, 0))

    def _is_of_image(self, hours):
        """Whether ``hours`` of the day on show are when the open image was taken."""
        when = self.image.when()
        if when is None or hours is None or when.date() != self.day_axis.day:
            return False
        return abs(min(clock_hours(when), DayAxis.LAST_MINUTE) - hours) * 3600 < 1

    def _image_changed(self):
        """Another image is on screen in the main window: a time marked as that
        of the image goes with it."""
        when = self.image.when()
        if self._with_image and when is not None and when.date() == self.day_axis.day:
            self._mark_time(clock_hours(when))
        self._say_moment()

    def go_to_image(self):
        """To the day and the time of the open image; to its day alone, if its
        file tells no more."""
        when = self.image.when()
        try:
            when = when or self.image.read_when()
        except Exception as e:
            fault(self, "The date of the open image could not be read", e)
            return
        if when is None:
            toast(self, "The image has no date", "Neither its header nor its name says one.", tone="warning")
            return
        self.choose(None)
        self.go_to(when)
        self.day_band.setFocus()  # the arrow keys stay on the cursor

    def _say_moment(self):
        """The two lines over the band: the event that is chosen; or what was on
        at the time marked, or when the open image was taken."""
        image = self.image.when()
        self.day_band.set_images(*self._images_of_day(image))
        self.pages.offer(REGIONS, any(self._way_to_place(region) for region in self.regions))
        hours = self.day_axis.cursor
        if hours is None and image is not None and image.date() == self.day_axis.day:
            hours = clock_hours(image)
        for table in (self.events_table, self.lists_table, self.cme_table):
            table.mark_time(self.day_axis.day, hours)
        if self.chosen is not None:
            event = self.chosen
            day = "" if event["day"] == self.shown_date else f"{event['day']}: "
            facts = [self._way_to(fact) for fact in day_events.facts_of(event)]
            kind = "region" if event["kind"] == "Region" else "event"
            self.moment.say(f"{day}{day_events.said(event)}", facts, self._ways_from(event), event["meaning"], leaves=kind)
            return
        if hours is None or self.day_axis.day is None:
            self.moment.say(self._day_text or MARK_A_TIME, self._facts_of_day(), self._ways_to_image())
            return
        if self._is_of_image(hours):
            heading = f"At {image:%H:%M:%S}, the time of your image"
        else:
            heading = f"At {self.day_axis.cursor_text()}, the time marked"
        when = self._time_of(hours)
        self.moment.say(heading, self._facts_at(hours), self._ways_at(when, self._ways_to_image(hours)))

    def _facts_of_day(self):
        """What there is to say of the day with no time marked in it."""
        if self._day_text:
            known = {FETCHING.format(day=self.shown_date): DAY_COMES, NOTHING_HAD.format(day=self.shown_date): KEPT_DAYS}
            words = known.get(self._day_text)
            return self._ways_on() or ([Way(words, "", None)] if words else [])
        if self.events_rows:
            return [Way("The day's largest", "", None), *map(self._way_to, day_events.largest(self.events_rows))]
        return [Way(self._no_list or QUIET_DAY, "", None)]

    def _ways_on(self):
        """What to do about a day with nothing to show."""
        if self._day_text == NOT_FETCHED.format(day=self.shown_date):
            return [Way("Fetch it", "Asks the archives for this day (F5)", self.fetch_data)]
        if _in_the_future(self.shown_date):
            return [Way("Go to today", "What is known of today so far", lambda: self.go_to(utc_today()))]
        return []

    def _time_of(self, hours, day=None):
        return datetime.combine(day or self.day_axis.day, datetime.min.time()) + timedelta(hours=hours)

    def _images_of_day(self, image):
        """In hours of the day on show, where the open image and the first and
        last of its folder are: (its time, (first, last)), None for what is not."""
        day = self.day_axis.day
        if image is None or day is None:
            return None, None
        midnight = datetime.combine(day, datetime.min.time())
        first, last = ((when - midnight).total_seconds() / 3600 for when in self.image.span() or (image, image))
        here = clock_hours(image) if image.date() == day else None
        return here, (first, last) if first < last and first < 24 and last >= 0 else None

    def _facts_at(self, hours):
        """What was on, each with the way to more of it."""
        if self._day_text:
            return [Way(self._day_text, "", None), *self._ways_on()]
        facts = day_events.facts_at(self.events_rows, self.day_records, self.day_band.flux, hours)
        return [self._way_to(fact) for fact in facts] or [Way("Nothing is listed for this day", "", None)]

    def _way_to(self, fact):
        """``fact`` with the way to its event, or to the page that has more of it."""
        go = None
        if fact.row is not None:
            go = lambda: self._show_event(fact.row)
        elif fact.page == REGIONS:
            go = lambda: self._show_region(fact.text)
        elif fact.page:
            go = lambda: self.pages.open(fact.page)
        return Way(fact.text, fact.tip, go)

    def _show_region(self, name):
        """To the active region ``name``, if the list has it, among the others."""
        self.pages.open(REGIONS)
        self.choose(next((region for region in self.regions if region["label"] == name), self.chosen))

    def _ways_to_image(self, hours=None):
        """Back to when the open image was taken, from ``hours`` or another day."""
        if not self.image.there() or hours is not None and self._is_of_image(hours):
            return []
        when = self.image.when()
        if when is None:
            return [Way("The day of your image", "The day that its file says it was taken on", self.go_to_image)]
        if when.date() == self.day_axis.day:
            return [Way(f"Back to {when:%H:%M:%S}", "The time of your image", self.go_to_image)]
        return [Way(f"Your image: {when:%Y-%m-%d %H:%M:%S}", "Its day, and what was on when it was taken", self.go_to_image)]

    def _ways_from(self, event):
        """The ways that lead on from ``event``, or from a region: to about the
        time marked then, or its largest flare, or noon."""
        hours = self._middle_of(event)
        if hours is not None:
            when = self._time_of(hours, event["day"])
            own = *self._way_to_spectrum(event), *self._way_to_nearest(when), *self._way_to_place(event)
            return self._ways_at(when, own, event)
        if "rows" not in event:
            return []
        times = [self.day_axis.cursor, *map(self._middle_of, event["rows"]), 12.0]
        when = self._time_of(next(hours for hours in times if hours is not None), event["day"])
        return self._ways_at(when, self._way_to_place(event))

    def _way_to_spectrum(self, event):
        """To the spectrum of ``event`` alone, where an archive has one: of a
        burst from a station that saw it, of a flare on EOVSA's list."""
        if event.get("seen_by"):
            return [Way("Its spectrum", STATION_TIP, lambda: self.show_callisto_spectrum(event["seen_by"], event["day"]))]
        if event.get("spectrum"):
            return [Way("Its spectrum", SPECTRUM_TIP, lambda: self.show_flare_spectrum(event))]
        return []

    def _place_of(self, event):
        """Where on the Sun ``event`` was: (what to call it, its latitude and
        longitude, the time they are of): by its own place, else by that of its
        region at the begin of the day; None where the lists tell neither."""
        if event["kind"] == "Region":
            place = day_events.place_of(event["title"].rpartition(" at ")[2])
            return place and (event["label"], *place, self._time_of(0, event["day"]))
        if "values" not in event:
            return None
        name = f"{event['title']} {event['words'][1] or event['words'][0]}"
        place, hours = day_events.place_of(event["values"][5]), self._middle_of(event)
        if place is not None and hours is not None:
            return name, *place, self._time_of(hours, event["day"])
        region = next((one for one in self.regions if one["label"] == f"AR{event['values'][6]}"), None)
        found = self._place_of(region) if region is not None else None
        return found and (name, *found[1:])

    def _way_to_place(self, event):
        """Where ``event`` was, on the image on screen, if that is of the same day."""
        when = self.image.when()
        if when is None or when.date() != event["day"] or not self.image.shows_the_sun():
            return []
        place = self._place_of(event)
        tip = f"A ring on the image in the main window, where the Sun's turning had taken it by {when:%H:%M:%S}"
        return [Way("Its place on your image", tip, lambda: self._mark_on_image([place]))] if place else []

    def _mark_on_image(self, places):
        """The ``places`` (_place_of) on the image on screen, or why not."""
        behind, outside = self.image.mark_places(places)
        if len(behind) + len(outside) < len(places):
            return
        which = "They were" if len(places) > 1 else "It was"
        why = f"{which} behind the limb at {self.image.when():%H:%M:%S}, when it was taken" if behind else "The image does not reach that far"
        toast(self, "Not on your image", why, tone="warning")

    def _mark_regions(self):
        self._mark_on_image([place for place in map(self._place_of, self.regions) if place])

    def _way_to_nearest(self, when):
        """The image of the open one's folder nearest to ``when``, if that is of
        the same day."""
        nearest = self.image.nearest(when) if self.image.there() else None
        if nearest is None or nearest.date() != when.date():
            return []
        apart = (nearest - when).total_seconds()
        far = f"{day_events.length(abs(apart))} {'after' if apart > 0 else 'before'}" if abs(apart) >= 1 else "at that second"
        tip = f"Of the images in the folder of yours the nearest to {when:%H:%M}: {nearest:%H:%M:%S}. The main window shows it"
        return [Way(f"Your nearest image, {far}", tip, lambda: self.image.show(nearest))]

    def _ways_at(self, when, own, event=None):
        """The ways on from ``when``: to another page of this window first, as
        that way goes once it is there, and no other must move under the pointer;
        then its ``own``, and to the other windows."""
        ways = [
            *own,
            Way("Images of the Sun", f"Helioviewer's images about {when:%H:%M}, of any telescope", lambda: self._open_images(when, event)),
            Way("Get data…", f"Solar images, or dynamic spectra, of about {when:%H:%M} as files", lambda: self._get_data(when)),
        ]
        if self.pages.name() != SPECTRA:
            ways.insert(0, Way(SPECTRA, "The dynamic spectra of this day, with this time marked", lambda: self._to_spectra(when)))
        return ways

    def _open_images(self, when, event=None):
        """Helioviewer about ``when``, which it marks by its name."""
        name = event["title"] if event else "Radio image" if self._is_of_image(clock_hours(when)) else "Time marked"
        self._open_browser(at=when, span=AROUND_H * 3600, mark=(name, when))

    def _get_data(self, when):
        try:
            with busy("Opening Get data…", self):
                from .. import solar_data_downloader

                solar_data_downloader.launch_gui(self, initial_datetime=when)
        except Exception:
            not_opened(self, "Get data")

    def _to_spectra(self, when):
        if when.date() != self.shown_date:
            self.go_to(when)
        elif self.chosen is None:
            self._mark_time(clock_hours(when))
        self.pages.open(SPECTRA)

    # ------------------------------------------------------------- the X-rays

    def _load_goes_day(self, day, only_cached):
        """Fill the band's GOES lane behind everything else. A curve saved
        while its day was young is shown, and asked for again on a Fetch;
        nothing is asked for without one (``only_cached``)."""
        self._leave_goes_day()
        flux = _noaa_cache.load_goes_day(day)
        if flux is not None:  # in at once, with the tables
            self._show_flux(flux)
            if only_cached or not saved_early(_noaa_cache.goes_day_path(day), day):
                return
        else:
            self.day_band.set_goes_text(GOES_NOT_FETCHED if only_cached else FETCHING_GOES)
            if only_cached:
                return
        self.goes_day_worker = GoesDayWorker(day)
        self.goes_day_worker.ready.connect(self._goes_day_ready)
        self.goes_day_worker.failed.connect(self._goes_day_failed)
        self.goes_day_worker.start()

    def _show_flux(self, flux):
        self.day_band.set_flux(flux)
        self._say_moment()  # (with no flare on, it says the level)

    def _leave_goes_day(self):
        if self.goes_day_worker is not None:
            abandon(self.goes_day_worker)
            self.goes_day_worker = None

    def _cancel_goes_day(self):
        self._leave_goes_day()
        if self.day_band.goes_text == FETCHING_GOES:
            self.day_band.set_goes_text(GOES_NOT_FETCHED)

    def _goes_day_ready(self, day, flux):
        if day == self.shown_date:
            self._show_flux(flux)

    def _goes_day_failed(self, day, _detail):
        if day == self.shown_date:
            self.day_band.set_goes_text(GOES_FAILED)
            self._miss("curve", ["X-ray flux"])

    # -------------------------------------------------------------- the fetch

    def fetch_again(self):
        """The archives are asked for the day in the field also where its lists and
        images are kept: they add to them for months. What does not come stays as it
        is kept."""
        self.fetch_data(again=True)

    def fetch_data(self, with_spectra=None, day=None, again=False):
        """Ask for ``day``, or the one in the field: its lists and images, those
        that are kept too if it is ``again``, then its curves and, one job at a
        time, its spectra. Without ``with_spectra``, those are asked for if
        somebody has looked at their page, or looks at it now."""
        if "fetch" in self._jobs:
            if not self.worker.only_cached:
                return
            self._cancel_fetch()

        day = day or self.selected_date()
        if day is None:
            return
        self._ask_timer.stop()
        if with_spectra is None:
            with_spectra = day in self._spectra_wanted
        self.stop_dh_spectra()
        if _in_the_future(day):
            self._show_nothing(day, NOT_YET.format(day=day))
            return
        self._start_fetch(day, with_spectra=with_spectra, again=again)

    def _start_fetch(self, day, only_cached=False, with_spectra=False, again=False):
        self._fetch_spectra = with_spectra
        if not only_cached:
            self._tried[day] = time.time()
            self._missing = {}
            self._tell_missing()
            if self._day_text:
                self._day_text = FETCHING.format(day=day)
                self._say_what_pages_are_for()
                self._say_moment()
            else:
                self._notes_before = [(note, note.text()) for note in self._empty_notes.values()]
                self._say_when_empty(FETCHING.format(day=day))

        # Clean up old worker if exists
        if self.worker is not None:
            abandon(self.worker)  # (it can be returning from run() still)

        self.worker = FetchWorker(day, force_refresh=again, only_cached=only_cached)
        self.worker.done.connect(self.on_fetch_finished)
        self.worker.error.connect(self.on_fetch_error)
        self.worker.progress.connect(self.on_fetch_progress)
        self.begin_job("fetch", FETCHING.format(day=day), self._fetch_cancelled)
        self.worker.start()

    def on_fetch_progress(self, message):
        self.update_job("fetch", message)

    def _say_what_pages_are_for(self):
        for name, note in self._empty_notes.items():
            note.setText(PAGES[name])

    def _say_when_empty(self, text):
        for note in self._empty_notes.values():
            note.setText(text)

    def _fetch_ended(self):
        self._cursor_after_load = None
        self.end_job("fetch")

    def _notes_back(self):
        """The empty pages say again what they said before the fetch."""
        for note, text in self._notes_before:
            note.setText(text)
        self._notes_before = []

    def _cancel_fetch(self):
        """Back to what was on show before the fetch: nothing of it changes
        until the fetch has something to show instead."""
        abandon(self.worker)
        self.worker = None
        self._fetch_ended()
        self._notes_back()

    def _fetch_cancelled(self):
        """Stop was pressed: a day with nothing to show says how to go on."""
        day = self.worker.event_date
        self._cancel_fetch()
        self._cancel_goes_day()
        self._lacking = False  # (it is left as it is)
        if self._day_text or self.shown_date is None:
            self._show_nothing(day, NOT_FETCHED.format(day=day))
        elif self.shown_date != self.selected_date():
            self._set_date(self.shown_date)  # (one being read from the disk)

    def _from_old_worker(self):
        """Whether the worker's signal being handled is of one left behind: a
        queued signal comes even after ``abandon``."""
        return self.worker is None or self.sender() not in (None, self.worker)

    def on_fetch_finished(self, events, active_regions, conditions, cmes, images, ecallisto_bursts=None):
        """Handle fetched data. A part that is ``None`` could not be had or,
        of a date from the cache, was never fetched."""
        if self._from_old_worker():
            return  # cancelled
        worker = self.worker
        event_date = worker.event_date
        fetched = not worker.only_cached
        self._notes_before = []
        lists = events, active_regions, conditions, cmes
        if fetched and all(part is None for part in lists) and not ecallisto_bursts and not are_dated(images):
            self._fetch_ended()
            self._show_nothing(event_date, NOTHING_HAD.format(day=event_date))
            self._say_when_empty(NOTHING_HERE)
            self._miss("lists", ["all"])
            return
        shown = False
        try:
            # Check for validity
            if not self.isVisible() and not self.parent():
                return  # Window closed

            label = f"Showing {event_date}…"
            self.update_job("fetch", label)
            with busy(label, self):
                # Past busy's turn of the event loop: band and tables change in one paint
                self.events = events
                if event_date != self.shown_date:
                    self.chosen = None
                self._day_text = ""
                self._missing = {}
                self._set_shown(event_date)
                if self._cursor_after_load is not None:
                    self._mark_time(self._cursor_after_load)

                self.display_events(events, ecallisto_bursts, cmes, fetched)
                self.display_ecallisto_bursts(ecallisto_bursts, fetched)
                self.display_active_regions(active_regions, fetched)
                self.display_solar_conditions(conditions, fetched)
                self.display_cme_events(cmes, fetched)
                self.display_fetched_images(images, fetched)
                self._update_comprehensive_summary(events, active_regions, conditions, cmes, fetched, worker.kept)
            shown = True

        except Exception as e:
            # (a widget deleted during the update, too.) One date that cannot
            # be shown must not take the application with it
            logger.exception("Could not show the data for %s", event_date)
            text = NOT_SHOWN.format(day=event_date)
            try:
                fault(self, text, e, detail=traceback.format_exc())
                self._say_when_empty(text)
            except RuntimeError:
                pass
        finally:
            self._fetch_ended()
        if shown:
            self._after_tables(event_date, only_cached=worker.only_cached)

    def _after_tables(self, day, only_cached=False):
        """One job at a time: the spectra's requests start when the tables are
        in, and the X-ray flux and the day's records fill behind everything. Of
        a day that was here already, what it lacks is asked for as well, once it
        has been on show for a moment."""
        self.fetch_dh_spectra(day, only_cached=only_cached or not (self._fetch_spectra or self.pages.name() == SPECTRA))
        self._lacking = only_cached and self._wants_lists(day)
        self._load_goes_day(day, self._lacking)
        self._ask_day_records(day, self._lacking)
        if only_cached and not _in_the_future(day):
            self._ask_timer.start(self._ask_after)

    def _wants_lists(self, day):
        """Whether the lists of ``day``, which is here, are asked for by
        themselves: once for as long as the window is open, those that can
        still grow once in a while."""
        return is_due(self._asked.get(day), day) and self._lacks_lists(day)

    def _can_have_grown(self, day):
        """Whether what is on show of ``day`` is of a while ago, and more can have
        come since. (Also where a list could not be had: the day is chosen once more
        each time that the keyboard leaves its field.)"""
        return is_due(self._tried.get(day), day) and still_growing(day) and not self._day_text and self._wants_lists(day)

    def _lacks_lists(self, day):
        """Whether a list of ``day`` is not here, or can have grown since: one
        saved while the day was under way lacks its end, however long ago."""
        if _in_the_future(day):
            return False
        lists = {"active_regions", "conditions", "cmes_cdaw" if day < DONKI_FIRST else "cmes", "images"}
        if day >= ne.EVENTS_FIRST:
            lists.add("events")
        paths = [_noaa_cache.saved_path(day, f"{name}.json") for name in lists]
        try:
            saved = min(path.stat().st_mtime for path in paths)
        except OSError:
            return True
        if not has_its_own(_noaa_cache.load_images(day)):  # (version 1.4 kept what the groups had added to none, too)
            return True
        return time.time() - saved > ASK_ANEW_S and any(saved_early(path, day) for path in paths)

    def _update_comprehensive_summary(self, events, active_regions, conditions, cmes, fetched=True, kept=()):
        """The day in one line, and what a fetch could not get of it, or not
        anew (``kept`` names the lists saved earlier)."""
        parts = {"CMEs": cmes, "regions": active_regions, "indices": conditions}
        if not self._before_the_lists():
            parts = {"events": events, **parts}
        missing = [name for name, part in parts.items() if part is None and fetched]
        if conditions and fetched:
            missing += [name for part, name in INDEX_NAMES.items() if part in conditions.failed]
        self._missing["lists"] = missing
        self._missing["kept"] = [name for name in (*parts, "bursts") if name in kept]
        self._tell_missing()
        if missing or kept or fetched and not has_its_own(self.day_images):
            self._asked.pop(self.shown_date, None)  # (asked for once more when somebody comes back to the day)
        facts = day_events.headline(self.events_rows, events, active_regions, cmes, conditions, self.shown_date)
        if isinstance(events, ne.EmptyList):
            facts.append(self._empty_list())
        if ne.is_snapshot(events):
            facts.append("an early copy of the list")
        self.summary_label.setText(FACTS_APART.join(facts) or self._no_list)
        self._say_moment()

    def _miss(self, kind, names):
        """``names`` of a ``kind`` could not be had of the day on show."""
        self._missing[kind] = names
        self._tell_missing()

    def _tell_missing(self):
        """What could not be had, once for all the pages, with one way to ask
        for all of it again."""
        lists, spectra = self._missing.get("lists") or [], self._missing.get("spectra") or []
        if lists == ["all"]:
            text = ended(because("The archives could not be reached", OFFLINE))
        else:
            names = [*lists, *self._missing.get("curve", ()), *([f"spectra of {listed(spectra)}"] if spectra else [])]
            text = f"The {listed(names)} could not be fetched." if names else ""
            if self._missing.get("kept"):
                text = f"{text} The {listed(self._missing['kept'])} could not be fetched again: they are shown as saved before.".strip()
        if text and text != self._told:
            self.banner.say(text, "warning", ("Try again", self._try_again))
        elif not text:
            self.banner.hide()
        self._told = text

    def _try_again(self):
        """What could not be had is asked for once more, and nothing else."""
        missing, self._missing = self._missing, {}
        self._tell_missing()
        spectra = self.unreachable_spectra() if missing.get("spectra") else []
        if missing.get("lists") or missing.get("kept"):
            self.fetch_data(with_spectra=bool(spectra) or None)
            return
        if missing.get("curve"):
            self._load_goes_day(self.shown_date, only_cached=False)
        if spectra:
            self.fetch_dh_spectra(self.shown_date, sources=spectra)

    def on_fetch_error(self, error_msg):
        """Handle fetch error."""
        if self._from_old_worker():
            return  # cancelled
        day = self.worker.event_date
        try:
            self._fetch_ended()
            self._notes_back()
            if self._day_text:
                self._show_nothing(day, NOT_FETCHED.format(day=day))
            self.banner.say(ended(because(f"{day} could not be fetched", clause(error_msg))), "error", ("Try again", self.fetch_data))
        except RuntimeError:
            pass

    # ------------------------------------------------------------ the tables

    def clear_tables(self):
        """Clear all event tables."""
        for table in (self.events_table, self.ar_table, self.cme_table):
            table.clear_rows()

    def _before_the_lists(self):
        """What there is to say of a date older than NOAA's event lists, "" for any other."""
        old = self.shown_date is not None and self.shown_date < ne.EVENTS_FIRST
        return f"NOAA's event lists begin on {ne.EVENTS_FIRST}" if old else ""

    def _empty_list(self):
        """What there is to say of a date without a file of its events."""
        return f"{EMPTY_LIST} yet" if self.shown_date and still_growing(self.shown_date) else EMPTY_LIST

    def display_events(self, events, ecallisto_bursts=None, cmes=None, fetched=True):
        """All the day's events in one table, and in the band. With no list of
        NOAA's (``None`` or an ``EmptyList``) the bursts and CMEs of the other
        sources still show."""
        self.clear_tables()
        self._no_list = ""
        if events is None:
            self._no_list = self._before_the_lists() or (NO_EVENTS if fetched else NO_EVENTS_SAVED)
        elif isinstance(events, ne.EmptyList):
            self._no_list = self._empty_list()
        self._say_events_source(events)
        self.events_table.set_empty_text(self._no_list or "No flares, bursts or CMEs are listed for this day")
        rows = day_rows(events, ecallisto_bursts, cmes, self.shown_date)
        if rows and self._no_list:
            self.events_note.setText(f"{self._no_list}: only what other sources have is listed.")
            self.events_note.show()
        self._show_rows(rows)
        self.day_band.set_unknown([
            *(["X-ray", "H-alpha"] if events is None else []),
            *(["Radio"] if events is None and ecallisto_bursts is None else []),
            *(["CME"] if cmes is None else []),
        ])
        self.events_table.scrollToTop()
        self.events_table.doItemsLayout()  # (the scroll bar's range, for what follows)
        self._cursor_moved()  # a cursor set before the rows were in

    def _say_events_source(self, events):
        """Which file the list on show is from, and what it may lack."""
        self._events_credits = _event_credits(events)
        set_source_note(self.events_credits_label, self._events_credits)
        note = ne.events_note(events, self.shown_date) if self.shown_date else ""
        self.events_note.setText(note)
        self.events_note.setVisible(bool(note))

    def _show_rows(self, rows):
        was = self.chosen
        self.chosen = None
        self.events_rows = rows
        table = self.events_table
        table.clear_rows()
        with table.filling():
            for row in rows:
                table.add_event_row(
                    row["values"],
                    row["tones"],
                    row["tooltips"],
                    {
                        0: row["begin"],
                        1: row["peak"],
                        4: class_order(row["kind"], row["values"][4]),
                    },
                    row,
                )
        self.day_band.set_events(band_lanes(rows))
        self.pages.offer(EVENTS, bool(rows) or self.on_its_way())
        self._apply_filter()
        # The same event again, from a list that was fetched anew
        same = next((row for row in rows if was and (row["title"], row["begin"]) == (was["title"], was["begin"])), None)
        self.day_band.set_chosen([])
        self.day_axis.set_chosen(None)
        if same is not None:
            self.choose(same)
        elif was is not None and was["kind"] == "Region":
            self.chosen = was  # (until the regions are in, which come after the events)

    def _open_cme_page(self, row):
        page = self.cme_table.item(row, PAGE_COLUMN).data(Qt.UserRole)
        if page:
            QDesktopServices.openUrl(QUrl(page))

    def display_cme_events(self, cmes, fetched=True):
        """Display CME events in the CME table: the date's first, then those
        around it. ``fetched`` False: a list of ``None`` was not asked for."""
        self.cme_table.clear_rows()
        day = self.shown_date
        cdaw = cmes[0].source == "CDAW" if cmes else day is not None and day < DONKI_FIRST
        credit = CDAW_CREDIT if cdaw else DONKI_CREDIT
        set_source_note(self.cme_credits_label, f"Data source: {credit}")

        if not cmes:
            if isinstance(cmes, NotCovered):
                text = cmes.said
            elif cmes is not None:
                text = f"{'The CDAW catalogue' if cdaw else 'NASA DONKI'} lists no CMEs within three days of this one"
            else:
                text = "The CMEs could not be fetched" if fetched else NO_CMES_YET
            self.cme_table.set_empty_text(text)
            self.cme_info_label.setText(text)
            self.cme_info_label.hide()  # (the table says it)
            return

        of_day = sum(1 for cme in cmes if cme.start_time.date() == day)
        counts = f"{of_day} on {day}, {len(cmes)} within ±3 days"
        if cdaw:
            why = (
                f"NASA DONKI begins in {DONKI_FIRST.year}" if day is not None and day < DONKI_FIRST
                else "NASA DONKI could not be reached"
            )
            text = f"{counts}, from the CDAW LASCO catalogue. {why}, so their source and Earth direction are not known."
            if getattr(cmes, "missing", ""):
                text += (
                    f" The catalogue's page for {cmes.missing} could not be fetched, "
                    "so the CMEs of that month are not listed."
                )
            self.cme_info_label.setText(text)
        else:
            self.cme_info_label.setText(f"{counts}, from NASA DONKI.")
        self.cme_info_label.show()
        set_source_note(self.events_credits_label, f"{self._events_credits}, {credit}")

        listed = {id(row["of"]): row for row in self.events_rows if "of" in row}
        with self.cme_table.filling():
            for cme in sorted(cmes, key=lambda c: (c.start_time.date() != day, c.start_time)):
                time_str = cme.start_time.strftime("%Y-%m-%d %H:%M")
                speed_str = grouped(cme.speed) if cme.speed else "—"
                half_str = f"{cme.half_angle:.0f}°" if cme.half_angle and not cdaw else "—"
                width_str = f"{cme.half_angle * 2:.0f}°" if cme.half_angle and cdaw else "—"
                earth_str = (
                    "—" if cme.is_earth_directed is None
                    else "Yes" if cme.is_earth_directed else "No"
                )
                note = " ".join((cme.note or "").split()) or "—"
                page = cme.page

                # Other days step back; what matters keeps its tone
                tones = {col: "text_3" for col in range(PAGE_COLUMN + 1)} if cme.start_time.date() != day else {}
                if page:
                    tones[PAGE_COLUMN] = "accent_text"
                if cme.is_earth_directed:
                    tones[EARTH_COLUMN] = "error" if cme.speed >= 1000 else "warning"
                category = cme.speed_category
                if category in ("Fast", "Extreme"):
                    tones[SPEED_CLASS_COLUMN] = "warning" if category == "Fast" else "error"

                self.cme_table.add_event_row(
                    [
                        time_str,
                        speed_str,
                        cme.source_location,
                        half_str,
                        earth_str,
                        cme.arrival_str,
                        width_str,
                        category,
                        note,
                        "Open" if page else "—",
                    ],
                    tones,
                    {
                        NOTE_COLUMN: note,
                        PAGE_COLUMN: OPEN_CME_TIP.format(source="CDAW" if cdaw else "NASA DONKI") if page else "",
                    },
                    {SPEED_CLASS_COLUMN: cme.speed or None},
                    listed.get(id(cme)) or cme_row(cme),
                )
                self.cme_table.item(self.cme_table.rowCount() - 1, PAGE_COLUMN).setData(Qt.UserRole, page)

        self.cme_table.hide_empty_columns()
        self.cme_table.scrollToTop()

    # --------------------------------------------------------------- the help

    def explain(self):
        """What the page on show is and what its words mean, in a card."""
        explain(self.pages.name(), self.help_btn)


def _open_viewer(parent):
    """The window of the viewer ``parent`` is in, if one is open: the menu
    and the main window, the launcher a pane in it."""
    if parent is None:
        return None
    return next((w for w in parent.window().findChildren(NOAAEventsViewer) if w.isVisible()), None)


def show_noaa_events_viewer(parent=None, initial_date: Optional[date] = None):
    """
    Show the Solar activity window.

    Args:
        parent: Parent widget
        initial_date: Optional initial date (e.g., from FITS header), or a
            datetime, whose time is marked

    Returns:
        The viewer window instance
    """
    viewer = _open_viewer(parent)
    if viewer is None:
        # The main window's, not a pane's: closing an image must not close this
        viewer = NOAAEventsViewer(None if parent is None else parent.window(), initial_date)
        viewer.setAttribute(Qt.WA_DeleteOnClose)  # a parent outlives many openings, each with a date's images
        viewer.show()
    else:
        bring_forward(viewer)
        if initial_date:
            viewer.go_to(initial_date)
    return viewer


def main():
    """The command viewsolaractivity."""
    from ..crash_handler import look_after
    from ..ui.app import create_app
    from ..ui.qt_exit import close_on_interrupt
    from ..utils.command_line import command, utc

    parser = command(
        "Solar activity: the flares, radio bursts, CMEs, spectra and images of a day",
        "  viewsolaractivity                     # Open it on yesterday\n"
        "  viewsolaractivity 2023-03-10          # What there is of that day\n"
        "  viewsolaractivity 2023-03-10T13:25    # The same, with that time marked",
    )
    parser.add_argument("time", nargs="?", type=utc, help="A date, or a time (UTC), to open on")
    args = parser.parse_args()

    app = create_app(args.theme)
    viewer = show_noaa_events_viewer(initial_date=args.time)  # (kept, or it would go again)
    look_after(viewer, "the Solar activity window")
    close_on_interrupt(viewer)
    code = app.exec_()
    # What is left is waiting on a socket, and has nothing to save: Python would
    # wait for it, up to the longest timeout
    FileSaver.sweep()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
