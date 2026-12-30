"""The window "Get data": images of the Sun from the archives of the solar missions
on its one side, dynamic radio spectra on the other.

``GetData`` is the window, of which the main window has one: every menu and link
opens it on the side it is for, and each side stays as it was left.
``DownloadSide`` is what the sides have in common: at the right what to get, from
when, and where to; at the left what that will be, which turns into what has
arrived and the log of a download; and at the foot the button. The sides
themselves (solar_data_downloader_gui, radio_data_downloader_gui) add their form,
what there is to say of it, and the thread that downloads."""

import logging
import os
import re
import shutil
import sys
import time
import traceback
import warnings
from datetime import datetime, timedelta
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import NamedTuple

from PyQt5.QtCore import QEvent, QObject, QSettings, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import (
    QApplication,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..processing.image_meta import header_time, offset_text, utc_time
from ..utils.reasons import FULL, because, clause, ended
from ..utils.sizes import progress_text, size_text
from ..utils.typed_times import TYPE_A_TIME, typed_time
from ..utils.words import counted
from .activity import Spinner, activity
from .busy import busy, when_free
from .controls import Switch
from .date_picker import TIME_FORMAT, attach_date_picker
from .download_parts import (
    LOG_LINES_SHOWN,
    FolderField,
    LinkText,
    QuietText,
    Timeline,
    abandon,
    add_log_line,
    ask_in_background,
    escaped,
    in_colour,
    render_log,
    role_label,
)
from .errors import ask, message_box
from .geometry import bring_forward
from .messages import fault, not_opened, toast
from .qt_exit import close_on_interrupt
from .saving import no_writing_in, show_in_folder, told_path, why_not_written
from .styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SPACE_XS, set_tone, theme_manager, themed
from .widgets import ElidedLabel, ScrollPage, discard, kicker, link_button
from .work_window import NAMES, WorkSide, WorkSides

logger = logging.getLogger(__name__)

NAME = "Get data"
IMAGES, SPECTRA = 0, 1  # its sides
SIDES = ("Solar images", "Dynamic spectra")
PACKAGES = ("solar_radio_image_viewer.solar_data_downloader", "solar_radio_image_viewer.radio_data_downloader")

TIME_HINT = "YYYY-MM-DD HH:MM:SS"
DAY_FORMAT = "%Y-%m-%d"
DAY_HINT = "YYYY-MM-DD"
AROUND = timedelta(minutes=30)  # the time range is so much on both sides of an image
COUNT_DELAY_MS = 700  # the form settles this long before the archive is asked
LOOK_DELAY_MS = 200  # and before the folder is looked in
ANSWER_HOLDS_S = 600  # what the archive said, for who comes back to the form: it adds files while the window is open
CANCELLED = "Download cancelled"  # the error of a download that was stopped
IN_FUTURE = "This time is in the future (the times are UTC)"
DISK_FULL = re.compile(rf"{FULL}|No space left on device|Errno 28|Disk quota exceeded|not enough space on the disk", re.I)


def link(target, text):
    """``text`` as a link of a rich text label, never broken over two lines."""
    text = escaped(text).replace(" ", "&nbsp;")
    return f"<a href='{target}' style='color:{theme_manager.palette['accent_text']};text-decoration:none'>{text}</a>"


def facts(text):
    """``text``, facts with "·" between them, for a label that wraps: a line
    never begins with the "·", nor breaks within a short fact, nor before a year
    or a unit."""
    parts = [
        part.replace(" ", "\u00a0") if len(part) <= 20 else re.sub(r"(?<=since) (?=\d)|(?<=\d) (?=UTC|[kM]Hz|m?s\b)", "\u00a0", part)
        for part in text.split(" · ")
    ]
    return "\u00a0· ".join(parts)


def aside(text):
    """"· text" in rich text, muted, after the fact that it belongs to: it never
    begins a line."""
    return in_colour(f"\u00a0· {text}", theme_manager.palette["text_3"])


def read_time(text, form, day=None):
    """The time (the day, with DAY_FORMAT) that ``text`` gives, a time alone that of
    the ``day``. None when it is no time, or of a year no archive has (near those
    that Python's dates end with)."""
    typed = typed_time(text)
    if typed is None or (typed.day if form == DAY_FORMAT else typed.clock) is None:
        return None
    moment = typed.on(day)
    if moment is None or not 1900 <= moment.year < 3000:
        return None
    if form == DAY_FORMAT:
        return datetime.combine(moment.date(), datetime.min.time())
    return moment.replace(microsecond=0)


def first_up(text):
    """``text`` as the beginning of a sentence."""
    return text[:1].upper() + text[1:]


def window_text(start, end):
    """A window's times: its day once where it is in one day."""
    if start.date() == end.date():
        return f"{start:%Y-%m-%d} · {start:%H:%M} to {end:%H:%M}"
    return f"{start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M}"


def times_text(first, last):
    """From the first image to the last, to the second."""
    return f"{first:%Y-%m-%d %H:%M:%S} to " + (f"{last:%H:%M:%S}" if first.date() == last.date() else f"{last:%Y-%m-%d %H:%M:%S}")


def apart_text(seconds, name):
    """How far a time is from that of ``name``: "9 s after your image"."""
    if abs(seconds) < 1:
        return f"the time of {name}"
    far = f"{abs(round(seconds))} s" if abs(seconds) < 60 else offset_text(seconds)[1:]
    return f"{far} {'after' if seconds > 0 else 'before'} {name}"


class Image(NamedTuple):
    """The image that is worked on in the main window, for which data is got."""

    time: datetime
    name: str  # "110.74 MHz"
    path: str


def image_in_front(viewer):
    """The Image in the active tab of the main window ``viewer``; None without
    one, or if it does not say when it was taken."""
    pane = viewer.tab_widget.currentWidget() if hasattr(viewer, "tab_widget") else None
    if getattr(pane, "current_image_data", None) is None:
        return None
    when = pane._observation_datetime()
    if when is None:
        return None
    if not isinstance(when, datetime):  # (it only says the day)
        when = datetime.combine(when, datetime.min.time())
    return Image(when.replace(microsecond=0), pane.own_name(), pane.source_path())


def main_window_of(widget):
    """The SolarViewer window that ``widget`` is, or belongs to (Solar activity,
    opened from it): the one that opens images and spectra. None without one.

    Solar activity has an ``open_spectrum`` too, which enlarges one of its own
    plots; the main window is the one that also opens files."""
    while widget is not None:
        if hasattr(widget, "open_spectrum") and hasattr(widget, "open_path"):
            return widget
        widget = widget.parent() if isinstance(widget, QObject) else None
    return None


# ------------------------------------------------------------ what is here
_times_read = {}  # (path, modified, size) -> (first, last) time of the file, None without


def _file_times(path):
    """(first, last) time of what the FITS file ``path`` holds, or None, also
    for one that was cut off."""
    from astropy.io import fits

    from ..utils.whole_files import holds_its_data

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with fits.open(path, memmap=True, disable_image_compression=True) as hdul:
            if not holds_its_data(hdul):
                return None
            for hdu in hdul[:2]:  # (a compressed image's header is in the second)
                first = utc_time(header_time(hdu.header))
                if first is not None:
                    last = utc_time(hdu.header.get("DATE-END") or hdu.header.get("DATE_END"))
                    return first, max(first, last or first)
    return None


def look_in_folder(folder, patterns, start, end, one_per_time):
    """What a download to ``folder`` meets there: ``files``, the FITS files
    (named as one of ``patterns``) with something of [start, end], in time
    order (``one_per_time``: an image prepared and as downloaded is one);
    ``free_mb``, the space left on its disk, None where that cannot be told."""
    folder = Path(folder)
    found = {}
    if folder.is_dir():
        for path in {p for pattern in patterns for p in folder.glob(pattern)}:
            try:
                about = path.stat()
                key = (str(path), about.st_mtime_ns, about.st_size)
                if key not in _times_read:
                    _times_read[key] = _file_times(path)
            except Exception as e:
                logger.debug("%s was not read: %s", path, e)
                continue
            times = _times_read[key]
            if times is not None and times[0] <= end and times[1] >= start:
                same = (times[0], "" if one_per_time else path.name)
                found[same] = max(found.get(same, (0, "")), (about.st_mtime_ns, str(path)))  # (the one prepared is newer)
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        free = shutil.disk_usage(folder).free / 1e6
    except OSError:
        free = None
    return {"files": [found[t][1] for t in sorted(found)], "free_mb": free}


def nearest_file(files, moment):
    """The one of ``files``, in the order of their times, that is nearest to
    ``moment``. Only as many of them are read as that takes."""
    def time_of(number):
        times = _file_times(files[number])
        return times[0] if times else None

    low, high = 0, len(files) - 1
    try:
        while high - low > 1:
            middle = (low + high) // 2
            when = time_of(middle)
            if when is None:
                return files[0]
            low, high = (middle, high) if when <= moment else (low, middle)
        ends = [(time_of(number), number) for number in (low, high)]
        return files[min((abs(when - moment), number) for when, number in ends)[1]]
    except (OSError, TypeError) as e:  # (one cannot be read, or does not say its time)
        logger.debug("The nearest of the files is not known: %s", e)
        return files[0]


# ------------------------------------------------------------- one side of it
class DownloadSide(WorkSide):
    """One side of the window. A subclass gives the names below, builds its form
    and calls ``_ready()``, and says in its methods what the form asks for."""

    SETTINGS_GROUP = ""  # in the application's settings
    OPEN_TEXT, OPEN_TIP = "", ""  # the button that opens what has come
    RESULTS = ("file", "files")  # what a download gives
    DETAILS = ()  # the names of what is said of it under the count, in order
    PATTERNS = ("*.fits",)  # the names of the files a download writes
    ONE_PER_TIME = True  # two files of one time are the same image, prepared and not
    STOP_WAIT_MS = 0  # how long closing waits for a stopped download

    changed = pyqtSignal()  # what is asked for, or how far a download is
    over = pyqtSignal(str, str)  # a download has ended: what came of it, and in what tone

    def __init__(self, viewer=None, image=None):
        super().__init__("Download", remembers=f"get_data/{self.SETTINGS_GROUP}")
        self.viewer, self.image = viewer, image
        self.kept = QSettings("SolarViewer", "SolarViewer")
        self.download_worker = None
        self.files = []  # what the last download gave
        self._phase = "form"  # then "running", and "ended" until the form changes
        self._ended_form = None  # the form of the download that ended
        self._when_known = False  # it begins once the archive has said what there is
        self._stopping = False
        self._started = None
        self._log_file = None
        self._log_path = ""
        self._log_lines = []
        self._fetched = self._processed = self._total = 0
        self._transferred = False  # whether all that the archive sends is here, which can be less than all there is
        self._unit = ("file", "files")  # what the running download counts
        self._waiting_for = ""  # what a download with no figures yet is waiting for
        self._coming = 0, 0  # bytes that are here of the files on their way, and of how many (0: not known)
        self._estimate = {}
        self._found = None  # (request key, answer) once the archive has answered
        self._found_at = 0  # and when
        self._failed = None  # (request key, why) when it did not
        self._offline = False  # which the banner says
        self._count_key = None  # the request the archive is being asked about
        self._count_worker = None
        self._here = None  # ((folder, start, end), what look_in_folder found)
        self._here_key = None
        self._here_worker = None
        self._updating = False
        self.start_edit = self.end_edit = None
        self._days = {}  # field: the day of the time that it had last
        self._by_hand = set()  # the times (and which of them) that were set by hand: they do not go along with the image
        self._window_seconds = 2 * AROUND.total_seconds()
        self.base_dir = self._setting("base_dir", os.path.join(os.path.expanduser("~"), "solar_data"))

        self.download_button, self.open_button = self.main_button, self.foot.next_button
        self.stop_button, self.folder_button = self.foot.job.stop_button, self.foot.folder_link
        self.stop_button.setToolTip("Stop the download; the files that have arrived stay in the folder")
        self.background_button = self.foot.job.add_action("Continue in the background", lambda: self.window().go_on_behind())
        self.open_switch = Switch("Open when done")
        self.open_switch.setToolTip(self.OPEN_TIP)
        self.open_switch.setChecked(viewer is not None and self._setting("open_when_done", True))
        if viewer is not None:
            self.foot.add_lead(self.open_switch)
        self.open_button.setToolTip(self.OPEN_TIP)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_will_get())
        self.pages.addWidget(self._build_progress())
        self.set_result(self.pages)
        self._timer = QTimer(self, interval=1000, timeout=self._tick)
        self._count_timer = QTimer(self, singleShot=True, interval=COUNT_DELAY_MS, timeout=self._ask_archive)
        self._here_timer = QTimer(self, singleShot=True, interval=LOOK_DELAY_MS, timeout=self._look_now)

    def _ready(self):
        """The form is there: its texts, and the theme's part of them."""
        themed(self, self._restyle)

    def _restyle(self, _palette):
        """Rich text and the log hold the theme's colours: they are written again."""
        self.update_summary()
        if self._phase != "form":
            render_log(self.log_view, self._log_lines)

    # ---------------------------------------------------------- settings
    def _setting(self, key, default):
        value = self.kept.value(f"{self.SETTINGS_GROUP}/{key}", default)
        if isinstance(default, bool):
            return value in (True, "true", "1", 1)
        return value

    def _save_settings(self):
        values = dict(self.kept_settings(), base_dir=self.base_dir)
        if self.viewer is not None:
            values["open_when_done"] = self.open_switch.isChecked()
        for key, value in values.items():
            self.kept.setValue(f"{self.SETTINGS_GROUP}/{key}", value)

    def kept_settings(self):
        """{name: value} of the form that the next window starts with."""
        return {}

    # -------------------------------------------------- the image and the time
    def image_is(self, image, anew=False):
        """``image`` is the one that is worked on in the main window now, or
        None. The times that came from the one before go along with it, not
        those set by hand, unless the window is opened ``anew``. While a download
        runs all stays as it was asked."""
        if image == self.image or self.at_work():
            return
        first, self.image = self.image is None, image
        if anew:
            self._by_hand.clear()
        self._take_image_time()
        if first and not self._by_hand:
            self._as_with_an_image()
        self.update_summary()

    def _take_image_time(self):
        """Put the image's time in the fields not set by hand."""

    def _as_with_an_image(self):
        """There is an image now, and nothing was set by hand: "When" is what it is
        for one."""
        self.when.choose(self._when_for_image())
        self._by_hand.discard("when")

    def _when_for_image(self):
        """The choice of "When" that the next window begins with where there is an
        image."""
        raise NotImplementedError

    def go_to(self, moment, until=None):
        """Set the form to ``moment``, or to the range from there ``until``."""
        raise NotImplementedError

    def middle(self):
        """(start, end) of what is asked for, which links to other windows
        take along; None where a field is no time."""
        return self.times()

    # ------------------------------------------------- pieces of the form
    def add_folder(self):
        """The row that says where to."""
        self.folder_field = FolderField(self.browse_output_dir)
        self.add_row("Save in", self.folder_field)

    @staticmethod
    def _note_of_two_lines():
        """Small text under a field, with room for two lines: what comes after it
        does not move with what it says."""
        note = role_label("two\nlines", role="Hint")
        note.setWordWrap(True)
        note.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        note.ensurePolished()  # (its font is the style sheet's)
        note.setMinimumHeight(note.sizeHint().height())
        return note

    def time_field(self, name, edited, tip="", band=None, now=None, fmt=TIME_FORMAT):
        """A field for a time (a day, by its ``fmt``), with a calendar."""
        field, hint = QLineEdit(), TIME_HINT if fmt == TIME_FORMAT else DAY_HINT
        field.setPlaceholderText(hint)
        alone = "" if fmt == DAY_FORMAT else ", or the time alone for the same day"
        field.setToolTip(f"UTC, as {hint}{alone} (Alt+Down: calendar)" + (f"\n{tip}" if tip else ""))
        field.setAccessibleName(f"{name}, UTC")
        field.textEdited.connect(edited)
        field.editingFinished.connect(partial(self._write_out, field, fmt))
        attach_date_picker(field, edited, band=band, fmt=fmt, now=now, read=lambda _text: self.time_in(field, fmt))
        return field

    def _write_out(self, field, fmt):
        """What was typed or pasted, once it is done, in the form of all times here."""
        moment = self.time_in(field, fmt)
        if moment is not None and field.text() != moment.strftime(fmt):
            self._show_time(field, moment, fmt)

    def time_in(self, field, fmt=TIME_FORMAT):
        """What a time field holds, None if that is no time: one without its day is
        of the day the field had, and the end of the range the first after its start."""
        start = self.time_in(self.start_edit) if field is self.end_edit else None
        moment = read_time(field.text(), fmt, start or self._days.get(field))
        if None not in (start, moment) and moment <= start and typed_time(field.text()).day is None:
            moment += timedelta(days=1)
        if moment is not None:
            self._days[field] = moment.date()
        return moment

    def _range_fields(self):
        """The start and the end of the range, and the line under them."""
        until_now = ("Until now", "Moves the whole range, so that it ends now",
                     lambda: datetime.utcnow() - timedelta(seconds=self._window_seconds))
        self.start_edit = self.time_field(
            "From", self._start_edited, "The end moves with it", band=lambda: self.range_times()[1], now=until_now)
        self.end_edit = self.time_field(
            "To", self._end_edited, "Sets how long the range is", band=lambda: self.range_times()[0])
        self.range_note = LinkText("Hint")
        self.range_note.linkActivated.connect(self._summary_link)

    def range_times(self):
        """(start, end) as the two fields hold them, None where one is not a time."""
        return self.time_in(self.start_edit), self.time_in(self.end_edit)

    @staticmethod
    def _say_how(note, how):
        """The ``note`` under a field that cannot be read says ``how`` to type one;
        with "" it goes on with what it says."""
        set_tone(note, "error" if how else None)
        if how:
            note.setText(how)

    def _range_problem(self):
        """What is wrong with the two fields, or ""; the wrong one is marked, and
        the line under them says how a time is typed where one cannot be read."""
        start, end = self.range_times()
        backwards = start is not None and end is not None and end <= start
        set_tone(self.start_edit, "error" if start is None else None)
        set_tone(self.end_edit, "error" if end is None or backwards else None)
        unread = "start" if start is None else "end" if end is None else ""
        self._say_how(self.range_note, TYPE_A_TIME if unread else "")
        if unread:
            return f"The {unread} cannot be read"
        return "The end must be after the start" if backwards else ""

    def set_window(self, start, end):
        """Ask for the time range from ``start`` to ``end``."""
        self._by_hand.add("range")
        self._show_times(start, end)
        self.update_summary()

    def _show_times(self, start, end):
        for edit, moment in ((self.start_edit, start), (self.end_edit, end)):
            self._show_time(edit, moment)
        self._window_seconds = (end - start).total_seconds()

    def _show_time(self, field, moment, fmt=TIME_FORMAT):
        field.setText(moment.strftime(fmt))
        self._days[field] = moment.date()
        field.setCursorPosition(0)  # (a narrow field shows its beginning)

    def _start_edited(self, _text):
        self._by_hand.add("range")
        start, _ = self.range_times()
        if start is not None:  # the end keeps its distance
            self._show_time(self.end_edit, start + timedelta(seconds=self._window_seconds))
        self.update_summary()

    def _end_edited(self, _text):
        self._by_hand.add("range")
        start, end = self.range_times()
        if start is not None and end is not None and end > start:
            self._window_seconds = (end - start).total_seconds()
        self.update_summary()

    def browse_output_dir(self):
        start = self.base_dir
        while start and not os.path.isdir(start) and start != os.path.dirname(start):
            start = os.path.dirname(start)
        path = QFileDialog.getExistingDirectory(self, "Save downloads under", start, QFileDialog.ShowDirsOnly)
        if path:
            self.base_dir = path
            self.update_summary()
        return bool(path)

    # ------------------------------------------------------ what it would get
    def _build_will_get(self):
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, SPACE_XL)
        column.setSpacing(SPACE_L)
        column.addWidget(kicker("You will get"))
        head = QVBoxLayout()
        head.setSpacing(SPACE_XS)
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.count_label = role_label(role="Title")
        self.archive_spinner = Spinner(16)
        self.archive_spinner.setToolTip("Asking the archive what it holds")
        row.addWidget(self.count_label)
        row.addWidget(self.archive_spinner, 0, Qt.AlignVCenter)
        row.addStretch()
        head.addLayout(row)
        self.size_label = LinkText()
        head.addWidget(self.size_label)
        column.addLayout(head)
        self.timeline = Timeline()
        column.addWidget(self.timeline)
        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACE_M)
        grid.setVerticalSpacing(SPACE_S)
        grid.setColumnMinimumWidth(0, NAMES)
        grid.setColumnStretch(1, 1)
        self.summary_values = {}
        for row, name in enumerate((*self.DETAILS, "Already here")):
            label, value = role_label(name, "Label"), LinkText()
            grid.addWidget(label, row, 0, Qt.AlignTop)
            grid.addWidget(value, row, 1)
            self.summary_values[name] = (label, value)
        column.addLayout(grid)
        self.note_label = LinkText("Hint")
        column.addWidget(self.note_label)
        for label in (self.size_label, self.note_label, *(value for _name, value in self.summary_values.values())):
            label.linkActivated.connect(self._summary_link)
        self._build_more(column)
        return ScrollPage(page)

    def _build_more(self, column):
        """What else there is under that."""
        column.addStretch(1)

    def _put(self, name, value):
        """``value`` (rich text) after its ``name``; not there without."""
        for label in self.summary_values[name]:
            label.setVisible(bool(value))
        self.summary_values[name][1].setText(value or "")

    def _say_count(self, count, said, tone=None, asking=False):
        """The one figure that leads, and the line (rich text) under it."""
        self.count_label.setText(count)
        self.archive_spinner.setVisible(asking)
        set_tone(self.size_label, tone)
        self.size_label.setText(said)
        self.size_label.setVisible(bool(said))

    def _say_note(self, text, tone=None):
        set_tone(self.note_label, tone)
        self.note_label.setText(text)
        self.note_label.setVisible(bool(text))

    def _offer(self, verb, why_not="", beside=False):
        """The main button is ``verb`` ("Download 13 images"). ``why_not`` is what it
        waits for: its tooltip, and written in the foot too (``beside``) where the card
        does not say so."""
        self.download_button.setText(verb)
        self._say(why_not if beside else "", why_not)
        if not why_not:
            self.download_button.setToolTip(f"Save in {told_path(self.output_dir())}")
        self.changed.emit()

    def _summary_link(self, target):
        """A link of the text was pressed."""
        if target == "ask":
            self.ask_again()
        elif target == "open here":
            self._open(self._nearest_to_image(self._here[1]["files"]))
        elif target == "folder":
            show_in_folder(self.output_dir())
        elif target == "elsewhere":
            self.browse_output_dir()
        elif target == "together":
            self._show_together()

    # -------------------------------------------------- the archive's part
    def _put_question(self, key):
        """What the form asks the archive for now, None: nothing."""
        if key == self._count_key:
            return
        self._stop_count()
        self._count_key, self._found, self._failed = key, None, None
        self._online()
        if key is not None:
            self._count_timer.start()

    def _asking(self):
        return self._count_key is not None and self._found is None and self._failed is None

    def _not_answered(self, key, archive, why):
        """The ``archive`` cannot be reached, and ``why``, if that is known: said once,
        over all."""
        if " could not be " in why.partition(": ")[0]:  # (a downloader's own: "NSO's archive could not be searched for ...")
            said = why
        else:
            said = because(f"{first_up(archive)} could not be reached", clause(why))
        self._failed = (key, said)
        self._offline = True
        self.banner.say(ended(said), "warning", ("Try again", self.ask_again))

    def _online(self):
        if self._offline:
            self._offline = False
            self.banner.hide()

    def ask_again(self):
        """Ask the archive once more, at once."""
        self._stop_count()
        self._found = self._failed = None
        self._online()
        self.update_summary()
        self._ask_archive()

    def look_again(self):
        """Somebody comes back to the form: what was found a while ago is asked for
        once more."""
        if self._phase == "form" and self._found is not None and abs(time.time() - self._found_at) > ANSWER_HOLDS_S:
            self.ask_again()

    def _go_on_asking(self):
        """The archive is asked what it could not say to the end: a download had begun,
        or the window was hidden."""
        if self._asking() and self._count_worker is None:
            self._count_timer.start()

    def _stop_count(self):
        self._count_timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self.look_again()
        self._go_on_asking()
        if self._here_key is not None and self._here_worker is None:
            self._here_timer.start()

    # ----------------------------------------------------- what is here
    def _look_in_folder(self, start, end):
        """Look for what is here already, off the window's thread, when the
        folder or the window has changed."""
        key = (self.output_dir(), start, end)
        if key != self._here_key:
            self._here_key = key
            self._here_timer.start()
        self._show_here()

    def _look_now(self):
        key = self._here_key
        if key is None or not self.isVisible():
            return
        if self._here_worker is not None:
            self._here_worker.stopped = True
        self._here_worker = ask_in_background(
            key, lambda: look_in_folder(key[0], self.PATTERNS, *key[1:], self.ONE_PER_TIME), self._folder_answered)

    def _folder_answered(self, key, answer):
        if key != self._here_key:
            return
        self._here_worker = None
        if isinstance(answer, Exception):
            logger.debug("The folder was not read: %s", answer)
            answer = {"files": [], "free_mb": None}
        self._here = (key, answer)
        self.update_summary()

    def _show_here(self):
        files = self._here[1]["files"] if self._here and self._here[0] == self._here_key else []
        text = ""
        if files:
            ways = [link("folder", "Show in folder")]
            if self.viewer is not None:
                ways.insert(0, link("open here", "Open" if len(files) == 1 else "Open one"))
            text = "\u00a0· ".join([counted(len(files), *self.RESULTS), *ways])
        self._put("Already here", text)

    def _folder_trouble(self, size_mb):
        """What is wrong with the folder, and the way out, or "": nothing can be
        saved in it, or its disk has no room for ``size_mb``."""
        said = self._folder_problem()
        if not said:
            free = self._here[1]["free_mb"] if self._here and self._here[0] == self._here_key else None
            if free is None or not size_mb or size_mb < free:
                return ""
            said = f"The folder's disk has only {size_text(1e6 * free)} free"
        return f"{escaped(said)}. {link('elsewhere', 'Save in another folder')}"

    def _folder_problem(self):
        """Why nothing can be saved in the folder, or ""."""
        folder = self.base_dir
        while folder and not os.path.exists(folder) and folder != os.path.dirname(folder):
            folder = os.path.dirname(folder)
        if folder and os.path.isdir(folder) and os.access(folder, os.W_OK):
            return ""
        return no_writing_in(self.base_dir)

    # ----------------------------------------------------------- download
    def _show_ended(self):
        """After a download: its page stays until the form asks for something
        else. Returns whether it is shown."""
        if self._phase != "ended":
            return False
        if self._form() == self._ended_form:
            return True
        self._set_phase("form")
        self._go_on_asking()
        return False

    def _form(self):
        """All that a download is asked, to tell whether the form has
        changed; None while it asks for nothing."""
        start, end = self.times()
        if start is None or end is None or end <= start:
            return None
        return self.get_download_parameters()

    def _set_phase(self, phase):
        """The large part shows what a download would get ("form"), or how far it
        is ("running") and what became of it ("ended")."""
        self._phase = phase
        self.pages.setCurrentIndex(0 if phase == "form" else 1)

    def go(self):
        self.start_download()

    def _waits(self):
        """What has to be known before a download can begin and is not yet, in a
        few words ("Looking for the nearest image"); "" for nothing."""
        return ""

    def start_download(self):
        self.update_summary()
        if not self.download_button.isEnabled():
            return
        waits = self._waits()
        if waits:
            self._when_known = True
            self.start_job(waits, self._no_longer_waits)
            if self._failed is not None:
                self.ask_again()
            elif self._count_worker is None:
                self._ask_archive()
            return
        self._stop_count()
        self._save_settings()
        params = self.get_download_parameters()
        folder = params["output_dir"]
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            why = why_not_written(e, e.filename or folder)
            fault(self, f"The folder {told_path(folder)} could not be made", why, ("Another folder…", self.browse_output_dir))
            return
        self.files = []
        self._stopping = False
        self._fetched = self._processed = 0
        self._transferred = False
        self._waiting_for, self._coming = "", (0, 0)
        self._total = self._estimate.get("units") or self._estimate.get("files") or 0
        self._started = time.time()
        self._log_lines = []
        self.log_view.clear()
        self._log_path = os.path.join(folder, "download.log")
        try:
            self._log_file = open(self._log_path, "a", encoding="utf-8")
            asked = {k: v for k, v in params.items() if k != "email"}  # (the folder may be passed on)
            self._log_file.write(f"\n# {datetime.utcnow():%Y-%m-%d %H:%M:%S} UTC  {self.request_name()}  {asked}\n")
        except OSError as e:
            logger.warning("No log file: %s", e)
            self._log_file = None
        self.log_link.setVisible(self._log_file is not None)
        self.log_link.setToolTip(f"Open {told_path(self._log_path)}")
        self._begin()
        self.progress_kicker.setFullText(f"Downloading {self.request_name()}")
        self.outcome_label.hide()
        self.together_label.hide()
        self._set_phase("running")
        self.start_job("Downloading", self.cancel_download)
        self._render_progress()
        self._tick()
        self._timer.start()
        self.download_worker = self._make_worker(params)
        self.download_worker.start()

    def _begin(self):
        """A download is about to start: a subclass sets what it counts."""

    def _no_longer_waits(self):
        """Stop, before the archive has said what there is."""
        self._when_known = False
        self.stopped("")

    def _go_on_if_known(self):
        """The archive has answered: the download that waited for it begins, if
        there is something to get."""
        if not self._when_known:
            return
        if not self._asking():
            self._when_known = False
            self._not_done()
            if not self._waits():
                self.start_download()

    def _tick(self):
        if self._started is None:
            return
        elapsed = int(time.time() - self._started)
        self.elapsed_label.setText(f"{elapsed // 60}:{elapsed % 60:02d}")

    def is_downloading(self):
        return self.download_worker is not None and self.download_worker.isRunning()

    def at_work(self):
        """Whether a download runs, or is about to."""
        return bool(self._job)

    def cancel_download(self):
        if self.is_downloading() and not self._stopping:
            self._stopping = True
            self.download_worker.cancel()
            self._render_progress()

    def _build_progress(self):
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, SPACE_L)
        column.setSpacing(SPACE_L)
        head = QHBoxLayout()
        self.progress_kicker = ElidedLabel(role="Heading", mode=Qt.ElideRight)
        self.elapsed_label = role_label(role="Caption")
        self.elapsed_label.setToolTip("How long it has taken so far, in minutes and seconds")
        head.addWidget(self.progress_kicker, 1)
        head.addWidget(self.elapsed_label)
        column.addLayout(head)
        said = QVBoxLayout()
        said.setSpacing(SPACE_XS)
        self.progress_count = role_label(role="Title")
        self.progress_said = role_label()
        self.outcome_label = LinkText()  # what became of a download that has ended
        self.together_label = LinkText()  # what more one can do with it
        for label in (self.progress_count, self.progress_said, self.outcome_label, self.together_label):
            said.addWidget(label)
        for label in (self.outcome_label, self.together_label):
            label.linkActivated.connect(self._summary_link)
        column.addLayout(said)
        head = QHBoxLayout()
        self.log_link = link_button("Full log", self.open_log, small=True)
        head.addWidget(kicker("Log"))
        head.addStretch(1)
        head.addWidget(self.log_link)
        log = QVBoxLayout()
        log.setSpacing(SPACE_S)
        log.addLayout(head)
        self.log_view = QuietText(6)
        self.log_view.setAccessibleName("Log, newest first")
        self.log_view.setMinimumHeight(40)  # (two lines: in a small window all that is said above it has room)
        log.addWidget(self.log_view, 1)
        column.addLayout(log, 1)
        return page

    def update_coming(self, here, of):
        """``here`` of the ``of`` bytes (0: not known) of the files on their way have
        come: that is said till the first of them is whole, which can take minutes."""
        self._coming = here, of
        if not self._fetched:
            self._render_progress()

    def _part(self):
        """How much of the only file of a download is here, 0 to 1. None where there
        are more files, or nobody said how large it is."""
        here, of = self._coming
        return min(here / of, 1) if of and not self._fetched and self._total == 1 else None

    def _render_progress(self):
        total, part = max(self._total, self._fetched, self._processed), self._part()
        if self._phase == "ended":
            n = len(self.files)
            if n:
                count = counted(n, *self.RESULTS)
            elif self._fetched:
                count = f"{self._fetched:,} of {counted(total, *self._unit)}"
            else:
                count = "Nothing has arrived"
        elif self._fetched or self._processed:
            count = f"{self._fetched:,} of {counted(total, *self._unit)}" if total else counted(self._fetched, *self._unit)
        elif part is not None:
            count = progress_text(*self._coming)
        elif self._coming[0]:
            count = f"{size_text(self._coming[0])} so far"
        else:
            count = self._waiting_for or "Starting…"
        self.progress_count.setText(count)
        said = first_up(" · ".join(self._progress_facts()))
        self.progress_said.setText(said)
        self.progress_said.setVisible(bool(said))
        if self._phase == "running":
            making = self._made_now()
            if not self._stopping:
                self.job_says(making or "Downloading")
            if making:
                self.progress(self._processed, self._fetched)
            elif self._fetched:  # (at 0 of 13 it would look stuck)
                self.progress(self._fetched, total)
            elif part is not None:
                self.foot.job.progress(int(1000 * part), 1000, f"{100 * part:.0f}%")
        self.changed.emit()

    def _progress_facts(self):
        """What there is to say of it besides the count: how much has arrived,
        how many are made ready."""
        return []

    def _making(self):
        """What is done once all has arrived ("Preparing the images")."""
        return ""

    def _made_now(self):
        """That, if all that comes is here; "" before."""
        return self._making() if self._transferred or self._fetched >= max(self._total, self._processed, 1) else ""

    def doing(self):
        """What it is at, for the main window's status line: "Downloading 5 of
        13", then "Preparing 5 of 13"."""
        making = self._made_now()
        if making:
            return f"{making.split()[0]} {self._processed:,} of {self._fetched:,}"
        return f"Downloading {self.how_far() or self.request_name()}"

    def how_far(self):
        """"5 of 13", or "45%" of a single file. "" while it is not known."""
        total, part = max(self._total, self._fetched), self._part()
        if part is not None:
            return f"{100 * part:.0f}%"
        return f"{self._fetched:,} of {total:,}" if self._fetched and total else ""

    def _log(self, message, status="", whole=None):
        """Add a line on top of the log: the time, the message and a short
        status at the right. The log file gets ``whole`` where the line is a
        short form of it."""
        now = datetime.utcnow()
        if self._log_file is not None:
            try:
                self._log_file.write(f"{now:%H:%M:%S}  {whole or f'{message}  {status}'.rstrip()}\n")
                self._log_file.flush()
            except OSError:
                pass
        self._log_lines.insert(0, (f"{now:%H:%M}", message, status))
        del self._log_lines[LOG_LINES_SHOWN:]
        add_log_line(self.log_view, self._log_lines[0])

    def _close_log(self):
        if self._log_file is not None:
            try:
                self._log_file.close()
            except OSError:
                pass
            self._log_file = None

    # ------------------------------------------------------- how it ended
    def _ended(self, heading, said="", tone=None):
        """A download has ended: ``said`` (rich text) is what became of it."""
        self._timer.stop()
        self._tick()
        self._started = None
        self._stopping = False
        self._waiting_for = ""
        self._close_log()
        self._here_key = None  # the folder has changed
        self._ended_form = self._form()
        self._set_phase("ended")
        self.progress_kicker.setFullText(f"{self.request_name()}: {heading}")
        set_tone(self.outcome_label, tone)
        together = self._together() if self.files else ""
        for label, text in ((self.outcome_label, said), (self.together_label, together)):
            label.setText(text)
            label.setVisible(bool(text))
        self._render_progress()

    def _succeeded(self, files, trouble=""):
        """``files`` have come, not without ``trouble``, in sentences."""
        self.files = list(files)
        self._ended("done", escaped(trouble), "warning" if trouble else None)
        count = counted(len(files), *self.RESULTS)
        self.download_button.setText("Download again")
        where = files[0] if len(files) == 1 else os.path.dirname(files[0])
        opens = (self.OPEN_TEXT, self.open_in_viewer) if self.viewer is not None else None
        self.finish(f"{count} saved", where, opens)
        self.over.emit(f"{count} of {self.request_name()} saved", "warning" if trouble else "success")
        if self.viewer is not None and self.open_switch.isChecked():
            path = self._nearest_to_image(self.files)
            when_free(lambda: self._open(path), self)  # (the user may be in the middle of something there)

    def _nothing_came(self, why):
        """The archive had nothing after all: ``why``, with the ways on (rich text)."""
        self._ended("nothing found", why, "warning")
        self.progress_count.setText(f"No {self.RESULTS[1]}")
        self._not_done()
        self.over.emit(f"Nothing found of {self.request_name()}", "warning")

    def _left(self):
        """What a download that was stopped, or failed, leaves in the folder, in
        words; "" when that is nothing."""
        return "What has arrived stays in the folder" if self._fetched else ""

    def download_error(self, message):
        """The download has ended without a result: stopped, or for the
        reason ``message``."""
        left = self._left()
        left = f"{left}. {link('folder', 'Show in folder')}" if left else ""
        if message == CANCELLED:
            self._log("Stopped")
            self._ended("stopped", left)
            self.stopped("")  # (it is said above)
            return
        self._log(message, "failed")
        self._ended("failed", left)
        if DISK_FULL.search(message):
            message, way = "The disk is full. Make room on it, or save in another folder.", ("Another folder…", self.browse_output_dir)
        else:
            way = "Try again", self.start_download
        self.fail(message, way)
        self.over.emit(f"{self.request_name()} could not be downloaded", "error")

    # --------------------------------------------------- in the main window
    def _nearest_to_image(self, files):
        """The one of ``files`` to open: that nearest to the image they are for."""
        return nearest_file(files, self.image.time) if self.image is not None and len(files) > 1 else files[0]

    def open_in_viewer(self):
        """Open what the download gave in the viewer this window came from."""
        if self.files:
            self._open(self._nearest_to_image(self.files))

    def _open(self, path):
        if self.viewer is None:
            return
        name = os.path.basename(path)
        try:
            with activity(f"Opening {name}…", self, blocking=False):
                self._show_in_viewer(path)
        except Exception as e:
            logger.exception("Could not open %s", path)
            fault(self, f"{name} could not be opened", e, detail=traceback.format_exc())

    def _together(self):
        """The link that shows what has come together with the image it is for,
        or "" where that is not to be had."""
        return ""

    def _show_together(self):
        """That link was pressed."""

    def open_log(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self._log_path))

    # ------------------------------------------------------------ closing
    def work_to_stop(self):
        """What closing the window stops, for SolarViewer to ask about as it closes."""
        if not self.at_work():
            return ""
        return f"{self.request_name()} is still downloading (the files that have arrived stay)"

    def stop_work(self):
        """Stop what runs for this side, its download too. What has arrived
        stays in the folder."""
        self._stop_count()
        self._here_timer.stop()
        if self._here_worker is not None:
            self._here_worker.stopped = True
            self._here_worker = None
        if self.is_downloading():
            # Its signals go too: nobody waits for its end any more
            worker, self.download_worker = self.download_worker, None
            abandon(worker)
            if self.STOP_WAIT_MS:
                worker.wait(self.STOP_WAIT_MS)
            self._started = None
            self._stopping = False
            self._timer.stop()
        self._when_known = False
        if self._job:
            self._not_done()
        if self._phase != "form":
            self._set_phase("form")
            self.update_summary()
        self._close_log()
        self._save_settings()


# ----------------------------------------------------------------- the window
class GetData(WorkSides):
    """The window. ``viewer`` is the main window it is for, None where it runs on
    its own; ``opener`` the window it was opened from."""

    least = QSize(720, 460)  # (nothing scrolls in it as it opens)

    def __init__(self, viewer=None, opener=None):
        # A window of its own, not owned by the viewer, so either can be in
        # front and it shows in the task switcher
        super().__init__(NAME, SIDES, remembers="get_data", size=(1080, 540))  # (as high as what is in it)
        self.setWindowFlags(Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.setModal(False)
        self.viewer, self.opener = viewer, opener
        self._given = set()  # the files that came from here: they are nobody's "my image"
        self._bound_for = {}  # the number of a side -> the time it goes to once it is in front
        self._behind = None  # its button in the main window's status line
        self._told = None  # (the notice of the main window, what it says of a download that has ended)
        self._closing = False
        self.head.add_step(self._ways())

    # --------------------------------------------------------- its sides
    def make_side(self, number):
        waits = self if self.isVisible() else self.opener
        side_class = import_module(PACKAGES[number]).load_side(waits)
        if side_class is None:  # (its loading was cancelled)
            return None
        side = side_class(self.viewer, image_in_front(self.viewer))
        side.changed.connect(self._side_changed)
        side.over.connect(lambda said, tone: self._side_over(side, said, tone))
        return side

    def show_side(self, number):
        side = super().show_side(number)
        if side is not None:
            time = self._bound_for.pop(number, None)
            if time is not None and not side.at_work():
                side.go_to(*time)
            self._side_changed()
        return side

    def open_on(self, number, moment=None, until=None, source=None):
        """Show the side ``number``, set to a ``source`` of its data. The time ``moment``,
        or from there ``until``, is for the other side too: of a flare one wants images
        and spectra. Returns the side, None if its loading was cancelled."""
        self.look_at_image(anew=not self.isVisible())
        self._bound_for = {} if moment is None else dict.fromkeys(range(len(SIDES)), (moment, until))
        side = self.show_side(number)
        if side is not None and source is not None and not side.at_work():
            side.choose_source(source)
        return side

    def step_tab(self, step):
        """Ctrl+Tab and Ctrl+Shift+Tab (ui.app_keys): the other side."""
        self.show_side((self.choice.index() + step) % len(SIDES))

    def _side_changed(self):
        side = self.side()
        if side is not None:
            self.setWindowTitle(f"{side.request_name()} — {NAME}")
        self._show_behind()

    def look_at_image(self, anew=False):
        """Take in which image is worked on in the main window now. One that came
        from here is not what more data is wanted for: the one before is."""
        for side in self.sides.values():
            self._given.update(side.files)
        image = image_in_front(self.viewer)
        if image is None or image.path not in self._given:
            for side in self.sides.values():
                side.image_is(image, anew)

    def event(self, event):
        if event.type() == QEvent.WindowActivate and self.isVisible():
            self.look_at_image()
            if self.side() is not None:
                self.side().look_again()
        return super().event(event)

    # ----------------------------------------------- from here to other windows
    def _ways(self):
        """The other windows, at the time of this one."""
        ways = QWidget()
        row = QHBoxLayout(ways)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_M)
        row.addWidget(role_label("At this time", "Label"))
        self.way_links = []
        for name, tip, slot in (
            ("Solar activity", "The flares, radio bursts and mass ejections of the day, and its images in radio and EUV", self.open_solar_activity),
            ("Images of the Sun", "Look at those of this time before anything is downloaded", self.open_helioviewer),
        ):
            way = link_button(name, lambda _checked=False, slot=slot: slot(), flush=True)
            way.setToolTip(tip)
            row.addWidget(way)
            self.way_links.append(way)
        return ways

    def _time_on_show(self):
        """The (start, end) that the other windows open at; with one of them half
        typed the other is both, with neither they are None."""
        start, end = self.side().middle() if self.side() is not None else (None, None)
        return start or end, end or start

    def open_solar_activity(self):
        start, end = self._time_on_show()
        try:
            with busy("Opening Solar activity…", self):
                from ..noaa_events import show_noaa_events_viewer

                keeper = self.viewer or self
                keeper._noaa_events_viewer = show_noaa_events_viewer(keeper, start and start + (end - start) / 2)
        except Exception:
            not_opened(self, "Solar activity")

    def open_helioviewer(self):
        start, end = self._time_on_show()
        try:
            with busy("Opening Images of the Sun…", self):
                from ..helioviewer_browser import open_helioviewer

                if start is None:
                    open_helioviewer(self.viewer or self)
                elif end - start < timedelta(minutes=1):
                    open_helioviewer(self.viewer or self, at=start)
                else:
                    open_helioviewer(self.viewer or self, start=start, end=end)
        except Exception:
            not_opened(self, "Images of the Sun")

    # ------------------------------------------------------ in the background
    def downloading(self):
        """The sides that have a download running, or about to."""
        return [side for side in self.sides.values() if side.at_work()]

    def go_on_behind(self):
        """The window goes, what it downloads goes on: the main window's status
        line shows how far it is."""
        if self.viewer is None or not hasattr(self.viewer, "status_line"):
            self.showMinimized()
        else:
            self.hide()
            self._show_behind()

    def _show_behind(self):
        running = self.downloading() if not self.isVisible() else []
        if running and self._behind is None and hasattr(self.viewer, "status_line"):
            self._behind = BehindButton(self.come_back)
            self.viewer.status_line.add(self._behind)
        elif not running and self._behind is not None:
            discard(self._behind)
            self._behind = None
        if self._behind is not None:
            self._behind.say(running)

    def come_back(self):
        """To the front, on a side that has something to show."""
        for number, side in self.sides.items():
            if side.at_work():
                self.show_side(number)
                break
        bring_forward(self)

    def _side_over(self, side, said, tone):
        """A download has ended. With the window closed the main one says so."""
        if self.isVisible() and not self.isMinimized():
            return
        self._show_behind()
        if self.viewer is None:
            QApplication.alert(self)
            return
        shows = "Show it" if tone in ("success", "warning") and side.files else "Show why"
        self._told = toast(self.viewer, said, link=(shows, lambda: self._come_back_to(side)), tone=tone), said

    def _come_back_to(self, side):
        self.show_side(next(number for number, each in self.sides.items() if each is side))
        bring_forward(self)

    # -------------------------------------------------------------- closing
    def reject(self):
        """Esc and Close: a download goes on in the background."""
        if self._closing:
            super().reject()
        elif self.downloading():
            self.go_on_behind()
        else:
            self.close()

    def showEvent(self, event):
        super().showEvent(event)
        self._show_behind()
        notice, said = self._told or (None, "")
        self._told = None
        if notice is not None and notice.text.fullText() == said:  # (here it can be seen)
            notice.hide()

    def closeEvent(self, event):
        """The window's own X, and Ctrl+W: a running download is asked about."""
        if self.downloading():
            answer = ask_about(self, self)
            if answer != "stop":
                event.ignore()
                if answer == "background" and self.downloading():  # (it may have ended meanwhile)
                    self.go_on_behind()
                return
        self.stop_work()
        self._closing = True
        try:
            super().closeEvent(event)  # (QDialog's calls reject(), which hides)
        finally:
            self._closing = False

    def work_to_stop(self):
        """What closing the window stops, for SolarViewer to ask about as it closes."""
        names = [side.request_name() for side in self.downloading()]
        if not names:
            return ""
        return f"{' and '.join(names)} {'is' if len(names) == 1 else 'are'} still downloading (the files that have arrived stay)"

    def stop_work(self):
        for side in self.sides.values():
            side.stop_work()
        self._show_behind()


class BehindButton(QPushButton):
    """In the main window's status line: how far the downloads are whose window
    is closed. A click brings that back."""

    def __init__(self, slot):
        super().__init__()
        self.setObjectName("StatusButton")
        self.setProperty("dot", "true")  # (the style sheet leaves room for the spinner)
        self.setToolTip("The download goes on in the background: show its window")
        self.clicked.connect(lambda: slot())
        self.spinner = Spinner(10, self)
        self.spinner.show()

    def say(self, sides):
        if len(sides) == 1:
            self.setText(sides[0].doing())
        else:
            self.setText(f"{len(sides)} downloads")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.spinner.move(SPACE_XS + 1, (self.height() - self.spinner.height()) // 2)


def ask_about(window, closing):
    """Ask what to do with what ``window`` downloads as ``closing`` is
    closed: "stop", "background" (offered where the window alone goes) or
    None to leave everything as it is."""
    names = [side.request_name() for side in window.downloading()]
    one = len(names) == 1
    title = "Stop the download?" if one else "Stop the downloads?"
    said = f"{' and '.join(names)} {'is' if one else 'are'} still downloading. "
    if closing is not window:
        said += f"Closing stops {'it' if one else 'them'}. The files that have arrived stay in their folder."
        return "stop" if ask(closing, title, said, "Stop and close", "Keep it open") else None
    said += f"{'It' if one else 'They'} can go on "
    if window.viewer is None:
        said += "while the window is minimised."
    else:
        said += f"in the background: the main window shows how far {'it is' if one else 'they are'}."
    box = message_box(closing, QMessageBox.Question, title, escaped(said), buttons=QMessageBox.NoButton)
    stop = box.addButton("Stop and close", QMessageBox.DestructiveRole)
    background = box.addButton("Continue in the background", QMessageBox.AcceptRole)
    box.setDefaultButton(background)
    box.setEscapeButton(box.addButton("Cancel", QMessageBox.RejectRole))
    box.exec_()
    pressed = box.clickedButton()
    return "stop" if pressed is stop else "background" if pressed is background else None


class CloseWithOpener(QObject):
    """Closes the window with the one that opened it, where that is not a main
    window (which closes all the others itself, having asked once about what they
    are doing). It is a window of its own, so Qt does not do it. A download still
    running is asked about first: a no leaves both open."""

    def __init__(self, window, opener):
        super().__init__(window)
        self.window = window
        opener.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Close and event.isAccepted():
            if self.window.downloading():
                if ask_about(self.window, watched) != "stop":
                    event.ignore()
                    return True
                self.window.stop_work()
            self.window.close()
        return False


def show_get_data(number, opener=None, moment=None, until=None, source=None):
    """Show the window on its side ``number``, set to the time ``moment``, or from
    there ``until``, and to a ``source`` of data (its slug, or key). It belongs to
    the main window that ``opener`` is or came from, which has one: opening it
    again brings that one to the front, as it was left but for these. Without an
    ``opener`` it is an application of its own. Returns the window, None if its
    loading was cancelled."""
    if opener is None:
        from .app import create_app  # (the look and the keys that all windows have)

        app = create_app()
    viewer = main_window_of(opener)
    keeper = viewer or opener
    window = getattr(keeper, "get_data_window", None)
    if window is None:
        window = GetData(viewer, opener)
        if keeper is not None:
            keeper.get_data_window = window
            if viewer is None:
                CloseWithOpener(window, opener)
    if window.open_on(number, moment, until, source) is None:
        return None
    bring_forward(window)
    if opener is None:
        from ..crash_handler import look_after

        look_after(window, "the Get data window")
        close_on_interrupt(window)
        sys.exit(app.exec_())
    return window
