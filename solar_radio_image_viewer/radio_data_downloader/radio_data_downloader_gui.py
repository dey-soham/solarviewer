#!/usr/bin/env python3
"""
Radio Data Downloader GUI: the window that downloads solar radio dynamic
spectra (RSTN spectrographs, e-CALLISTO stations, OVRO-LWA and the radio
receivers of Wind, STEREO, Parker Solar Probe and Solar Orbiter) and writes
them as FITS files for the Dynamic Spectrum Viewer.

It has the solar downloader's shape: the form on the left (source, time
range, folder, processing), on the right what the download will give,
checked with the archive as the form changes, with the bursts reported on
the day; during a download the right column shows progress and a log
(ui.download_window has what the two windows share).

What differs from one source to the next is in sources.py: the window asks
the chosen source.
"""

import logging
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta

try:
    from PyQt5.QtCore import QObject, Qt, QThread, pyqtSignal
    from PyQt5.QtWidgets import (
        QCheckBox,
        QGridLayout,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QScrollArea,
        QSizePolicy,
        QStackedWidget,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    print("Error: PyQt5 is required. Please install it with:")
    print("  pip install PyQt5")
    sys.exit(1)

from . import radio_data_downloader as rdd
from . import sources
from ..noaa_events import noaa_events as _noaa_events  # noqa: F401 (loaded here: its package imports Qt, never from a worker thread)
from ..ui.activity import Spinner
from ..ui.date_picker import attach_date_picker
from ..ui.download_parts import (
    SteadyCombo,
    _duration_text,
    _escape,
    _label,
    _muted,
    _segments,
    _short_home,
    _size_text,
    _switch,
    ask_in_background,
)
from ..ui.download_window import (
    CANCELLED,
    IN_FUTURE,
    DownloadWindow,
    LinkText,
    facts,
    link,
    plural,
    read_time,
    show_downloader,
    window_text,
)
from ..ui.styles import SPACE_L, SPACE_S, SPACE_XS, set_mono, set_tone, theme_manager
from ..ui.widgets import kicker, kicker_row, rule
from ..utils.network import plain_reason

logger = logging.getLogger(__name__)

DAY_FORMAT = "%Y-%m-%d"
DAY_HINT = "YYYY-MM-DD"
BURST_MARGIN = timedelta(minutes=5)  # around a burst picked from the list
THROUGHPUT_MB_S = 2.0  # assumed, for the time estimate
SETTINGS_GROUP = "RadioDownloader"

BURST_TYPES = {
    "I": "Type I: short narrow-band bursts (noise storm)",
    "II": "Type II: slow drift, a shock wave (often with a CME)",
    "III": "Type III: fast drift, electron beams along open field lines",
    "IV": "Type IV: broadband continuum after a flare",
    "V": "Type V: continuum following type III bursts",
    "VI": "Type VI: a series of type III bursts over ten minutes or more",
    "VII": "Type VII: a series of type III and V bursts",
    "CTM": "Continuum",
}

# sources.OPTIONS: the text of each, its tooltip, and whether it is on at first
OPTION_TEXTS = {
    "flag_channels": ("Flag bad channels", "Blank the frequency channels known to carry interference, then fill them in from those beside them", True),
    "flag_calibration": ("Flag calibration periods", "Blank the spectra of the daily calibrations", True),
    "divide_median": ("Divide by each channel's median", "Relative intensity: flattens the receiver's frequency response", False),
    "subtract_background": ("Subtract each channel's median", "Remove the constant background of each channel (the horizontal stripes)", False),
    "keep_raw": ("Keep downloaded files", "Leave the archive's files next to the spectra", False),
}


# ---------------------------------------------------------------- workers
class DownloadWorker(QThread):
    """Downloads and converts in a thread; ``done`` gives the FITS files
    written."""

    progress = pyqtSignal(str)
    counts = pyqtSignal(int, int, int)  # fetched, written, total
    done = pyqtSignal(list)
    error = pyqtSignal(str)

    def __init__(self, params: dict):
        super().__init__()
        self.params = params
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        p = self.params
        hooks = dict(
            progress=self.progress.emit,
            counts=lambda *a: self.counts.emit(*a),
            should_stop=lambda: self._cancelled,
        )
        try:
            self.done.emit(sources.SOURCES[p["source"]].download(p, **hooks))
        except rdd.Cancelled:
            self.error.emit(CANCELLED)
        except rdd.ArchiveUnreachable as e:
            self.error.emit(f"The archive could not be reached ({e})")
        except rdd.NotSent as e:
            self.error.emit(f"The archive did not send a file it lists ({e})")
        except Exception as e:
            logger.exception("Download from %s", p["source"])
            self.error.emit(plain_reason(e))


def archive_question(key):
    """What the archive holds for a request (it begins with its source):
    the source's answer."""
    return lambda: sources.SOURCES[key[0]].ask(key)


def bursts_question(days):
    """The radio bursts reported on ``days`` (e-CALLISTO's list and NOAA's
    event reports), as rdd.Bursts."""
    def ask():
        found = [rdd.radio_bursts(day) for day in days]
        bursts = rdd.Bursts(b for of_day in found for b in of_day)
        bursts.missing = tuple({name for of_day in found for name in of_day.missing})
        return bursts

    return ask


def spectrum_viewer(widget):
    """The SolarViewer window that shows a spectrum file in the Dynamic
    Spectrum Viewer for ``widget``: the main window itself, or the one a
    window opened from it (Solar Activity) belongs to. None without one: the
    downloader, or Solar Activity, run on its own.

    Solar Activity has an ``open_spectrum`` too, which enlarges one of its
    own plots; the main window is the one that also opens files."""
    while widget is not None:
        if hasattr(widget, "open_spectrum") and hasattr(widget, "open_path"):
            return widget
        widget = widget.parent() if isinstance(widget, QObject) else None
    return None


# ------------------------------------------------------------------ window
class RadioDataDownloaderGUI(DownloadWindow):
    """The Radio Data Downloader window."""

    SETTINGS_GROUP = SETTINGS_GROUP
    OPENS_IN = "the dynamic spectrum viewer"
    OPEN_TEXT = "Open spectrum"
    OPEN_TIP = "Show the first spectrum in the dynamic spectrum viewer"
    RESULTS = ("spectrum", "spectra")
    TILES = ("Fetched", "Converted")
    SUMMARY_ROWS = ("Station", "Time range", "Observes", "Output")
    ONE_PER_TIME = False  # (two receivers start together)

    def __init__(self, parent=None, initial_datetime=None):
        super().__init__("Download radio spectra", spectrum_viewer(parent), initial_datetime)
        self._bursts = {}  # day tuple -> bursts
        self._bursts_failed = set()  # day tuples no list answered for
        self._burst_worker = None
        self._burst_days = None
        self._wanted_station = None  # a station to pick once the archive has listed them
        self._burst_stations = []  # or one of these (a burst picked from the list saw them)
        self._switched = {}  # the setting of a source's switch -> as last turned here
        self._begin()
        self._assemble()
        self.choose_source(self._setting("network", sources.DEFAULT))
        self.on_source_changed()
        self._ready()

    # ------------------------------------------------------------ the form
    def _build_form(self):
        self.form = QWidget()
        layout = QVBoxLayout(self.form)
        layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_L)

        # Source: where the spectrum comes from, and its station or receiver
        block = QVBoxLayout()
        block.setSpacing(SPACE_S)
        block.addWidget(kicker("Source"))
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.source_combo = SteadyCombo("Source")
        self.source_combo.setToolTip("The instrument or network the spectrum comes from")
        group = None
        for source in sources.SOURCES.values():
            if source.group != group:  # a heading, not to be chosen
                group = source.group
                self.source_combo.addItem(group.upper())
                heading = self.source_combo.model().item(self.source_combo.count() - 1)
                heading.setFlags(Qt.NoItemFlags)
                font = heading.font()
                font.setPointSizeF(font.pointSizeF() * 0.85)
                heading.setFont(font)
            self.source_combo.addItem(source.name, source.key)
            self.source_combo.setItemData(self.source_combo.count() - 1, source.tip, Qt.ToolTipRole)
        self.source_combo.setMaxVisibleItems(self.source_combo.count())
        self.source_combo.currentIndexChanged.connect(self.on_source_changed)
        row.addWidget(self.source_combo, 3)
        self.station_pages = QStackedWidget()
        self.station_pages.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.choice_combos = {}
        for source in sources.SOURCES.values():
            combo = SteadyCombo(source.picks)
            combo.setMaxVisibleItems(20)
            for text, value, tip in source.choices():
                combo.addItem(text, value)
                if tip:
                    combo.setItemData(combo.count() - 1, tip, Qt.ToolTipRole)
            if source.listed:
                combo.addItem("Asking the archive…", "")
                combo.setToolTip(f"The {source.picks.lower()}s with files in this time range, as the archive lists them")
            else:
                combo.setCurrentIndex(max(combo.findData(self._setting(source.setting, "")), 0))
                combo.setToolTip(f"The {source.picks.lower()} the spectrum is from")
            combo.currentIndexChanged.connect(self.on_station_changed)
            self.choice_combos[source.key] = combo
            self.station_pages.addWidget(combo)
        row.addWidget(self.station_pages, 4)
        block.addLayout(row)
        self.station_note = _label("", "Meta")
        self.station_note.setWordWrap(True)
        block.addWidget(self.station_note)
        layout.addLayout(block)

        # Time range
        block = QVBoxLayout()
        block.setSpacing(SPACE_S)
        head, _ = kicker_row("Time range", "UTC")
        block.addWidget(head)
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.mode_group, self.mode_buttons = _segments(["Whole day", "Time range"])
        for button, tip in zip(self.mode_buttons, ("One spectrum of the whole day", "The part between two times")):
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, b=button: self._pick(self.mode_buttons, b, self.on_mode_changed))
        row.addWidget(self.mode_group)
        self.mode_note = _label("", "Meta")
        self.mode_note.setWordWrap(True)
        row.addWidget(self.mode_note, 1)
        row.addStretch()
        block.addLayout(row)
        if self.initial_datetime is not None:  # around the image's time
            moment = self.initial_datetime.replace(microsecond=0)
            start, end = moment - timedelta(minutes=30), moment + timedelta(minutes=30)
            day = moment.date()
        else:
            day = (datetime.utcnow() - timedelta(days=1)).date()
            start = datetime.combine(day, datetime.min.time()).replace(hour=12)
            end = start + timedelta(hours=1)
        self.time_pages = QStackedWidget()
        self.time_pages.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        day_page = QWidget()
        grid = QGridLayout(day_page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(SPACE_S)
        grid.setVerticalSpacing(SPACE_XS)
        grid.addWidget(_label("Day", "Meta"), 0, 0)
        self.day_edit = set_mono(QLineEdit(day.strftime(DAY_FORMAT)), small=True)
        self.day_edit.setPlaceholderText(DAY_HINT)
        self.day_edit.setToolTip(f"UTC, as {DAY_HINT} (Alt+Down: calendar)")
        self.day_edit.setAccessibleName("Day, UTC")
        self.day_edit.textEdited.connect(self.update_summary)
        attach_date_picker(self.day_edit, self.update_summary, fmt=DAY_FORMAT)
        grid.addWidget(self.day_edit, 1, 0)
        grid.addWidget(QWidget(), 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.time_pages.addWidget(day_page)
        range_page = QWidget()
        range_page.setLayout(self._time_fields(start, end))
        self.time_pages.addWidget(range_page)
        block.addWidget(self.time_pages)
        layout.addLayout(block)
        self._pick(self.mode_buttons, self.mode_buttons[0 if self.initial_datetime is None else 1])
        self.time_pages.setCurrentIndex(0 if self.whole_day() else 1)

        # Save to
        block = QVBoxLayout()
        block.setSpacing(SPACE_S)
        block.addWidget(kicker("Save to"))
        block.addLayout(self._folder_row())
        layout.addLayout(block)

        # Processing
        self.processing_block = QWidget()
        block = QVBoxLayout(self.processing_block)
        block.setContentsMargins(0, 0, 0, 0)
        block.setSpacing(SPACE_S)
        self.processing_kicker = kicker("Processing")
        block.addWidget(self.processing_kicker)
        self.process_switch = _switch(True)
        self.process_switch.toggled.connect(self.on_processing_changed)
        block.addWidget(self._processing_card(self.process_switch))
        self.option_boxes = {}
        for key, (text, tip, default) in OPTION_TEXTS.items():
            box = self.option_boxes[key] = QCheckBox(text, self.options_row)  # (its place for the Tab key)
            box.setObjectName("SmallCheck")
            box.setToolTip(tip)
            box.setChecked(self._setting(key, default))
            box.toggled.connect(self.update_summary)
        self.keep_raw_box = self.option_boxes["keep_raw"]
        layout.addWidget(self.processing_block)
        layout.addStretch(1)  # (all the room left over: the blocks keep their spacing whatever a source shows)
        return self.form

    # ------------------------------------------------------ the side column
    def _build_summary(self):
        page, layout = self._summary_head()
        layout.addWidget(self._timeline_box())
        self.timeline_name.setText("Timeline · one tick per 15 min file")
        layout.addWidget(rule())
        self.bursts_head = _label("", "Meta")
        self.bursts_head.setTextFormat(Qt.RichText)
        self.bursts_head.setWordWrap(True)
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        row.addWidget(self.bursts_head, 1)
        self.bursts_spinner = Spinner(12)
        self.bursts_spinner.setToolTip("Asking the burst lists")
        row.addWidget(self.bursts_spinner, 0, Qt.AlignVCenter)
        self.bursts_label = QLabel()
        self.bursts_label.setTextFormat(Qt.RichText)
        self.bursts_label.setWordWrap(True)
        self.bursts_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.bursts_label.linkActivated.connect(self.use_burst)
        self.bursts_label.linkHovered.connect(self._about_burst)
        scroll = QScrollArea()  # (a day can have hundreds)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(self.bursts_label)
        scroll.setMinimumHeight(4 * self.bursts_label.fontMetrics().lineSpacing())
        scroll.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        bursts = QVBoxLayout()
        bursts.setSpacing(SPACE_XS)
        bursts.addLayout(row)
        bursts.addWidget(scroll, 1)
        layout.addLayout(bursts, 1)
        self.note_label = LinkText("Meta")
        self.note_label.linkActivated.connect(self._summary_link)
        layout.addWidget(self.note_label)
        return page

    # ------------------------------------------------------------- state
    def source(self):
        """The source chosen (an entry of sources.SOURCES)."""
        return sources.SOURCES.get(self.source_combo.currentData()) or sources.SOURCES[sources.DEFAULT]

    def choose_source(self, key):
        """Show the source ``key`` (the default one when there is none such)."""
        index = self.source_combo.findData(key if key in sources.SOURCES else sources.DEFAULT)
        self.source_combo.setCurrentIndex(index)

    def choice(self):
        """What the source's second list has chosen: a station, a receiver…
        ("" while a source that lists what the archive has for the window
        has not listed it, or has nothing)."""
        return self.choice_combos[self.source().key].currentData() or ""

    def options(self):
        return {key: box.isChecked() for key, box in self.option_boxes.items()}

    def whole_day(self):
        return self.mode_buttons[0].isChecked()

    def day(self):
        moment = read_time(self.day_edit.text(), DAY_FORMAT)
        return moment and moment.date()

    def times(self):
        """(start, end) of the request, UTC. A whole day is what the source
        makes of it: 00:00 to 24:00, or the hours its observing day's file
        may span."""
        if not self.whole_day():
            return self.range_times()
        day = self.day()
        if day is None:
            return None, None
        return self.source().day_window(self.choice(), day)

    def output_dir(self):
        start, _ = self.times()
        day = self.day() if self.whole_day() else (start.date() if start else None)
        stamp = (day or datetime.utcnow().date()).strftime("%Y-%m-%d")
        return os.path.join(self.base_dir, stamp, self.source().folder(self.choice()))

    def request_name(self):
        return self.source().title(self.choice())

    def kept_settings(self):
        values = {"network": self.source().key, **self.options(), **self._switched}
        for source in sources.SOURCES.values():  # what was chosen for each source
            choice = self.choice_combos[source.key].currentData()
            if choice:
                values[source.setting] = choice
        return values

    # ------------------------------------------------------------- events
    def on_source_changed(self, *args):
        source = self.source()
        combo = self.choice_combos[source.key]
        self.station_pages.setCurrentWidget(combo)
        # (a source with nothing to choose shows no list)
        self.station_pages.setVisible(source.listed or combo.count() > 1)
        self._updating = True
        if source.switch is not None:
            kept = self._setting(source.switch.setting, source.switch.default)
            self.process_switch.setChecked(self._switched.get(source.switch.setting, kept))
            self.process_switch.setAccessibleName(source.switch.title)
            for widget in (self.process_switch, self.processing_title):
                widget.setToolTip(f"Off: {source.switch.off[0].lower()}{source.switch.off[1:]}")
        # (what the archive lists is filled in when it answers: the one chosen
        # before, in this window or the last time, is wanted again)
        self._wanted_station = (combo.currentData() or self._setting(source.setting, "")) if source.listed else None
        self._burst_stations = []
        self._updating = False
        # its processing: the switch when it has one, and its options two to a
        # row (behind "Options" when there is a switch to hang them on)
        for box in self.option_boxes.values():
            self.options_grid.removeWidget(box)
            box.hide()
        for i, key in enumerate(source.options):
            self.options_grid.addWidget(self.option_boxes[key], i // 2, i % 2)
            self.option_boxes[key].show()
        self.processing_block.setVisible(source.switch is not None or bool(source.options))
        self.processing_row.setVisible(source.switch is not None)
        under_title = self.process_switch.sizeHint().width() + SPACE_S if source.switch is not None else 0
        self.options_grid.setContentsMargins(under_title, 0, 0, 0)
        self.processing_kicker.setText("PROCESSING" if source.switch is not None else "FILES")
        self._show_options()
        self.on_station_changed()

    def _show_options(self):
        source = self.source()
        self.options_row.setVisible(bool(source.options) and (self._options_open or source.switch is None))
        # (one of the options may add a line to the description above them)
        self._describe_in(2 if self._options_open and source.switch is not None else 1)

    def on_station_changed(self, *args):
        if self._updating:
            return
        source, choice = self.source(), self.choice()
        self.station_note.setText(facts(source.note(choice)))
        self.mode_note.setText(source.day_note(choice))
        if source.listed and choice:
            self._wanted_station = choice
        self.mode_note.setVisible(self.whole_day())
        self.update_summary()

    def on_mode_changed(self):
        whole = self.whole_day()
        self.time_pages.setCurrentIndex(0 if whole else 1)
        if whole:  # the day follows the window, and back
            start, _ = self.range_times()
            if start is not None:
                self.day_edit.setText(start.strftime(DAY_FORMAT))
        else:
            day = self.day()
            start, end = self.range_times()
            if day is not None and start is not None and start.date() != day:
                start = datetime.combine(day, start.time())
                self._show_times(start, start + timedelta(seconds=self._window_seconds))
        self.mode_note.setVisible(whole)
        self.update_summary()

    def on_processing_changed(self, on):
        if self._updating:
            return
        self._switched[self.source().switch.setting] = on
        self.update_summary()

    def set_window(self, start, end):
        self._pick(self.mode_buttons, self.mode_buttons[1])
        self.time_pages.setCurrentIndex(1)
        self.mode_note.hide()
        super().set_window(start, end)

    def _burst(self, target):
        """The burst a link of the list stands for, or None."""
        bursts = self._bursts.get(self._burst_days) or []
        return bursts[int(target)] if target.isdigit() and int(target) < len(bursts) else None

    def _about_burst(self, target):
        """The tooltip of the list: what the burst under the mouse is."""
        burst = self._burst(target)
        about = BURST_TYPES.get(burst["type"], "") + "\n" if burst else ""
        self.bursts_label.setToolTip(about.lstrip() + "Click a time to download around that burst")

    def use_burst(self, target):
        """A burst in the list was clicked: its time, with a margin, and
        where the stations are those the archive lists (e-CALLISTO) one
        that saw it when the chosen one did not."""
        if target == "ask":
            self._bursts.pop(self._burst_days, None)
            self._burst_days = None
            self._ask_bursts(*self.times())
            return
        burst = self._burst(target)
        if burst is None:
            return
        start = (burst["start"] - BURST_MARGIN).replace(second=0)
        end = (burst["end"] + timedelta(minutes=1) + BURST_MARGIN).replace(second=0)
        source = self.source()
        if source.listed:
            seen = [s.upper() for s in burst["stations"]]
            current = self.choice()
            if not current or current == source.every or current.upper() not in seen:
                self._wanted_station = burst["stations"][0] if burst["stations"] else None
                self._burst_stations = list(burst["stations"])
        self.set_window(start, end)

    def _summary_link(self, target):
        if target == "day":
            self._pick(self.mode_buttons, self.mode_buttons[0], self.on_mode_changed)
        else:
            super()._summary_link(target)

    # ----------------------------------------------------- archive check
    def _request_key(self):
        """What the archive is asked for the form: a tuple the source makes
        (it begins with the source's key); None when the form does not make
        a request."""
        start, end = self.times()
        if start is None or end is None or end <= start:
            return None
        return self.source().request(self.choice(), start, end, self.day() if self.whole_day() else None)

    def _ask_archive(self):
        key = self._request_key()
        if key is None or key != self._count_key or not self.isVisible():
            return
        self._stop_count()
        self._count_worker = ask_in_background(key, archive_question(key), self._archive_answered)
        self.update_summary()

    def _archive_answered(self, key, answer):
        if key != self._count_key:
            return
        self._count_worker = None
        source = sources.SOURCES[key[0]]
        if isinstance(answer, Exception):
            self._failed = (key, str(answer))
            combo = self.choice_combos[key[0]]
            if source.listed and not combo.currentData():
                combo.setItemText(combo.currentIndex(), "The archive could not be reached")
        else:
            self._found = (key, answer)
            if source.listed:
                self._fill_stations(answer)
        self.update_summary()

    def _stop_count(self):
        super()._stop_count()
        if self._count_worker is not None:
            self._count_worker.stopped = True
            self._count_worker = None

    def _fill_stations(self, answer):
        """What the archive lists for the window (e-CALLISTO's stations with
        files), the wanted one chosen, or the one the source suggests."""
        source = self.source()
        combo = self.choice_combos[source.key]
        items, suggested = source.listing(answer)
        wanted = [s.upper() for s in ([self._wanted_station] if self._wanted_station else [])]
        wanted += [s.upper() for s in self._burst_stations]
        self._updating = True
        combo.clear()
        for text, value, tip in items:
            combo.addItem(text, value)
            if tip:
                combo.setItemData(combo.count() - 1, tip, Qt.ToolTipRole)
        index = -1
        for name in wanted:
            index = next((i for i in range(combo.count()) if str(combo.itemData(i)).upper() == name), -1)
            if index >= 0:
                break
        if index < 0:
            index = combo.findData(suggested)
        combo.setCurrentIndex(max(index, 0))
        self._burst_stations = []
        self._updating = False
        self.on_station_changed()

    # ------------------------------------------------------------- bursts
    def _ask_bursts(self, start, end):
        """The bursts reported on the window's days (up to three)."""
        if start is None or end is None or end <= start:
            return
        days = []
        day = start.date()
        while day <= min(end.date(), datetime.utcnow().date()) and len(days) < 3:
            days.append(day)
            day += timedelta(days=1)
        days = tuple(days)
        if days == self._burst_days:
            return
        self._burst_days = days
        self._bursts_failed.discard(days)  # asked again when the form comes back to them
        if days and days not in self._bursts:
            if self._burst_worker is not None:
                self._burst_worker.stopped = True
            self._burst_worker = ask_in_background(days, bursts_question(days), self._bursts_answered)
        self._render_bursts()

    def _bursts_answered(self, days, bursts):
        self._burst_worker = None
        if isinstance(bursts, Exception):
            self._bursts_failed.add(days)
        else:
            self._bursts[days] = bursts
        if days == self._burst_days:
            self._render_bursts()

    def _render_bursts(self):
        days = self._burst_days
        chosen = self.source()
        rstn = chosen.bursts == "noaa"  # its station's reports to NOAA; else e-CALLISTO's list
        bursts = self._bursts.get(days)
        failed = "The burst lists" if days in self._bursts_failed else ""
        if ("NOAA" if rstn else "e-CALLISTO") in getattr(bursts, "missing", ()):
            failed = "NOAA's event list" if rstn else "e-CALLISTO's burst list"
        self.bursts_spinner.setVisible(bool(days) and bursts is None and not failed)
        self.bursts_label.setToolTip("")
        if not days:
            self.bursts_head.setText("")
            self.bursts_label.setText("")
            return
        when = days[0].strftime("%Y-%m-%d") + (f" to {days[-1]:%m-%d}" if len(days) > 1 else "")
        if self.whole_day() and self.day() is not None:
            when = f"{self.day():%Y-%m-%d}"
        secondary, accent = theme_manager.palette["text_secondary"], theme_manager.palette["highlight"]
        station = self.choice() if (rstn or chosen.listed) else ""
        if station == getattr(chosen, "every", None):
            station = ""
        source = f"reported by {_escape(station)}" if rstn else "seen by e-CALLISTO"
        if bursts is None or failed:
            self.bursts_head.setText(f"Bursts {source} · {when}")
            text = _muted(f"{failed} could not be reached. " if failed else "Asking the burst lists…", secondary)
            self.bursts_label.setText(text + (link("ask", "Ask again") if failed else ""))
            return
        # RSTN: NOAA's reports of this station; e-CALLISTO: its network's
        # list. A whole day keeps the bursts in it.
        if rstn:
            indexed = [(i, b) for i, b in enumerate(bursts) if b["source"] == "NOAA" and b["stations"] == [station]]
        else:
            indexed = [(i, b) for i, b in enumerate(bursts) if b["source"] == "e-CALLISTO"]
        start, end = self.times()
        if self.whole_day() and start is not None:
            indexed = [(i, b) for i, b in indexed if b["end"] >= start and b["start"] <= end]
        mark = f"<span style='color:{accent}'>●</span>"
        seen_here = not rstn and station
        legend = f"<br>{mark} seen by {_escape(station)}" if seen_here and indexed else ""
        self.bursts_head.setText(facts(f"Bursts {source} · {when}") + legend)
        if not indexed:
            none = f"None reported by {_escape(station)} (NOAA's event lists)" if rstn else "None listed"
            if not rstn and not any(map(rdd.has_callisto_list, days)):
                none = "No burst list for this time: e-CALLISTO's cover 2010–11 and 2020 on"
            self.bursts_label.setText(_muted(none, secondary))
            return
        rows = []
        for i, b in indexed:
            span = f"{b['start']:%H:%M}" + (f"–{b['end']:%H:%M}" if b["end"] > b["start"] else "")
            if len(days) > 1:
                span = f"{b['start']:%m-%d} " + span
            if rstn:
                extra = ""
            else:
                saw = seen_here and any(s.upper() == station.upper() for s in b["stations"])
                extra = (f"{mark} " if saw else "") + _muted(plural(len(b["stations"]), ("station", "stations")), secondary)
            rows.append(f"<tr><td style='padding-right:10px'>{link(i, span)}</td>"
                        f"<td style='padding-right:10px'>{_escape(b['type'])}</td><td>{extra}</td></tr>")
        self.bursts_label.setText(f"<table cellspacing='0' cellpadding='1'>{''.join(rows)}</table>")
        self._about_burst("")

    # ------------------------------------------------------------ summary
    def estimate(self):
        """What the form asks for, once the archive has answered: files,
        spectra, size and time; None where it is not known yet."""
        key = self._request_key()
        answer = self._found[1] if self._found and self._found[0] == key else None
        start, end = self.times()
        out = dict(key=key, start=start, end=end, files=None, spectra=None, size_mb=None, seconds=None,
                   receivers=None, positions=None)
        if answer is None:
            return out
        source = self.source()
        out.update(source.estimate(answer, self.choice(), start, end, self.process_switch.isChecked()))
        if out["files"]:
            out["seconds"] = out["size_mb"] / THROUGHPUT_MB_S + out.get("units", out["files"]) * source.seconds_each
        return out

    def _show_form(self):
        """What the form says of itself: the folder and the processing."""
        self.folder_field.show_folder(self.base_dir, self.output_dir()[len(self.base_dir):])
        source, switch = self.source(), self.source().switch
        if switch is None:
            return
        on, options = self.process_switch.isChecked(), self.options()
        muted = theme_manager.palette["text_secondary" if self.form.isEnabled() else "disabled"]
        self.processing_title.setText(switch.title + _muted(f" · {switch.aside}", muted))
        self.processing_desc.setText(facts((source.processing(options) if on else switch.off) + source.besides(options)))
        for key, (_text, tip, _default) in OPTION_TEXTS.items():
            usable = on or key not in switch.governs
            self.option_boxes[key].setEnabled(usable)
            self.option_boxes[key].setToolTip(tip if usable else f"Part of “{switch.title}”, which is off")

    def _day_problem(self):
        """What is wrong with the day, or ""; its field is marked."""
        good = self.day() is not None
        set_tone(self.day_edit, None if good else "error")
        return "" if good else f"Write the day as {DAY_HINT}"

    def update_summary(self, *args):
        if self._updating:
            return
        self._show_form()
        if self._phase == "running" or self._show_ended():
            return
        source, station = self.source(), self.choice()
        bad = self._day_problem() if self.whole_day() else self._range_problem()
        key = self._request_key()
        if key != self._count_key:  # a new question for the archive
            self._stop_count()
            self._count_key, self._found, self._failed = key, None, None
            if key is not None:
                self._count_timer.start()
        failed = self._failed[1] if self._failed and self._failed[0] == key else None
        est = self._estimate = self.estimate()
        start, end, spectra = est["start"], est["end"], est["spectra"]
        night = "" if bad or self.whole_day() or start > datetime.utcnow() else source.night(station, start, end)
        its_day = link("day", "Use its observing day")
        checking = not bad and est["files"] is None and failed is None
        self.archive_spinner.setVisible(checking)

        # the count and its line
        tone = None
        if bad:
            count, said, tone = "—", _escape(bad), "error"
        elif failed is not None:
            count, said, tone = "Unknown", f"The archive could not be reached. {link('ask', 'Ask again')}", "error"
        elif checking:
            count, said = "…", "Asking the archive…"
        elif not spectra:
            count, said, tone = "No data", _escape(self._no_data_reason()), "warning"
            if night:  # (that is the reason)
                said, night = f"{said}. {its_day}", ""
        else:
            count = plural(spectra, self.RESULTS)
            said = (f"from {plural(est['files'], ('file', 'files'))} · ≈ {_size_text(est['size_mb'])} · "
                    f"about {_duration_text(est['seconds'])}")
            short = self._short_of_space(est["size_mb"])
            if short:
                said, tone = f"{said}<br>{_escape(short)}", "warning"
        self.count_label.setText(count)
        set_tone(self.size_label, tone)
        self.size_label.setText(said)
        self.size_label.setToolTip(failed or "")

        self._show_details(est, bad)
        positions = est.get("positions")  # the files across the window (e-CALLISTO's 15 min files)
        self.timeline_box.setVisible(source.timeline and bool(positions))
        if positions:
            names = [f"{start + (end - start) * p:%Y-%m-%d %H:%M}" for p in positions]
            self.timeline.set_positions(positions, names)
            self._show_ends(start, end)

        # a note at the foot
        problem = "" if bad else self._folder_problem()
        note = _escape(problem) or (f"{_escape(night)}. {its_day}" if night else "")
        set_tone(self.note_label, "warning" if problem else None)
        self.note_label.setText(note)
        self.note_label.setVisible(bool(note))

        # the button (e-CALLISTO with no station listed yet would mean every station)
        waiting = source.listed and not station
        why_not = bad or problem
        if failed is not None:
            why_not = why_not or "The archive could not be reached"
        elif not checking and not spectra:
            why_not = why_not or "Nothing to download"
        elif waiting:
            why_not = why_not or "Waiting for the archive's list of stations"
        self.download_button.setText(f"Download {plural(spectra, self.RESULTS)}" if spectra else "Download")
        self.download_button.setEnabled(not why_not)
        self.download_button.setToolTip(why_not or f"Save to {_short_home(self.output_dir())}")
        self._ask_bursts(start, end)
        self._render_bursts()

    def _show_details(self, est, bad):
        source, start, end = self.source(), est["start"], est["end"]
        secondary = theme_manager.palette["text_secondary"]
        name, aside, row, text = source.describe(self.choice(), est)
        aside = _escape(aside).replace("-", "\u2011")  # (e-CALLISTO stays in one piece)
        self._put("Station", _escape(name) + (_muted(f" · {aside}", secondary) if aside else ""), "Source")
        self._put("Observes", _escape(text), row)
        if bad:
            self._put("Time range", "—")
        elif self.whole_day() and source.observing_day:
            self._put("Time range", f"{self.day():%Y-%m-%d}" + _muted(" · its observing day", secondary))
        else:
            self._put("Time range", _escape(window_text(start, end)))
        self._put("Output", "Dynamic spectrum as FITS")
        if bad:
            self._put("On disk", "")
        else:
            self._look_in_folder(start, end)

    def _no_data_reason(self):
        start, end = self.times()
        if start > datetime.utcnow():
            return IN_FUTURE
        key = self._request_key()
        answer = self._found[1] if self._found and self._found[0] == key else None
        return self.source().no_data(answer, self.choice(), start, end, self.day() if self.whole_day() else None)

    # ----------------------------------------------------------- download
    def get_download_parameters(self):
        """What a download is asked: the source and its choice, the window
        (``whole_day`` the day when a whole day is asked), the folder,
        whether the source's processing is ``on`` and every option."""
        start, end = self.times()
        source = self.source()
        return {
            "source": source.key,
            "choice": self.choice(),
            "start": start,
            "end": end,
            "whole_day": self.day() if self.whole_day() else None,
            "output_dir": self.output_dir(),
            "on": source.switch is not None and self.process_switch.isChecked(),
            **self.options(),
        }

    def _make_worker(self, params):
        worker = DownloadWorker(params)
        worker.progress.connect(self.update_progress)
        worker.counts.connect(self.update_counts)
        worker.done.connect(self.download_finished)
        worker.error.connect(self.download_error)
        return worker

    def _begin(self):
        self._missed = {"download": [], "read": []}  # why files did not arrive, or could not be read
        self._last_said = ""

    def _left(self):
        # (OVRO-LWA's channels are written once all are here)
        return super()._left() if self.source().unit == "files" else ""

    def start_download(self):
        unit = self.source().unit
        self._unit = (unit[:-1], unit)
        super().start_download()

    def update_counts(self, fetched, written, total):
        self._fetched, self._processed, self._total = fetched, written, total
        self._render_progress()

    def update_progress(self, message):
        """A status line from the download, logged newest first."""
        whole, status = message, ""
        for prefix, mark in (("Downloaded ", "downloaded"), ("Wrote ", "written")):
            if message.startswith(prefix):
                message, status = message[len(prefix):], mark
        m = re.match(r"Could not (download|read) \S+: (.+)", whole)
        if m:
            self._missed[m.group(1)].append(m.group(2))
            status = "failed"
        self._last_said = whole
        self._log(message, status, whole=whole)

    def _trouble(self):
        """What went wrong in a download that has ended, in sentences."""
        said = []
        for step, what in (("download", "did not arrive"), ("read", "could not be read")):
            reasons = self._missed[step]
            if reasons:
                why = Counter(reasons).most_common(1)[0][0]
                said.append(f"{plural(len(reasons), ('file', 'files'))} {what} ({why})")
        return ". ".join(said)

    def download_finished(self, files):
        self.files = list(files)
        trouble = self._trouble()
        if not files:
            self._finish("Nothing found", trouble or self._last_said, "warning")
            return
        failed = sum(len(reasons) for reasons in self._missed.values())
        self._finish(f"Done · {failed} failed" if failed else "Done", trouble, "warning" if failed else None, "Download again")
        self._open_when_done()

    def _show_in_viewer(self, path):
        self.viewer.open_spectrum(path)

    def stop_work(self):
        if self._burst_worker is not None:
            self._burst_worker.stopped = True
            self._burst_worker = None
        super().stop_work()


def launch_gui(parent=None, initial_datetime=None) -> RadioDataDownloaderGUI:
    """Show the Radio Data Downloader window (see show_downloader)."""
    return show_downloader(RadioDataDownloaderGUI, "_radio_downloader", parent, initial_datetime)


if __name__ == "__main__":
    launch_gui()
