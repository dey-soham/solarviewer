#!/usr/bin/env python3
"""
The side of "Get data" with the dynamic radio spectra: of the RSTN spectrographs,
the e-CALLISTO stations, OVRO-LWA and the radio receivers of Wind, STEREO, Parker
Solar Probe and Solar Orbiter, written as FITS files for the dynamic spectrum
viewer (the window, and what this side shares with the images of the Sun, is
ui.download_window).

The form says from where, from when and where to; beside it stands what that will
get, checked with the archive as the form changes, with the bursts reported on the
day; during a download progress and a log take its place.

What differs from one source to the next is in sources.py: this module asks the
chosen source.
"""

import logging
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta

try:
    from PyQt5.QtCore import QRectF, QSize, Qt, QThread, QTimer, pyqtSignal
    from PyQt5.QtGui import QColor, QFontMetricsF, QPainter, QPen
    from PyQt5.QtWidgets import (
        QAbstractItemView,
        QCheckBox,
        QHBoxLayout,
        QListWidget,
        QListWidgetItem,
        QPushButton,
        QSizePolicy,
        QStackedWidget,
        QStyle,
        QStyledItemDelegate,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    print("Error: PyQt5 is required. Please install it with:")
    print("  pip install PyQt5")
    sys.exit(1)

from ..utils.sizes import size_text
from ..utils.words import counted, roughly, shortened
from . import radio_data_downloader as rdd
from . import sources
from ..noaa_events import noaa_events as _noaa_events  # noqa: F401 (loaded here: its package imports Qt, never from a worker thread)
from ..solar_context.archives import still_growing
from ..ui.activity import Spinner
from ..ui.controls import Switch
from ..ui.download_parts import LinkText, SteadyCombo, ask_in_background, escaped, role_label
from ..ui.download_window import (
    AROUND,
    CANCELLED,
    DAY_FORMAT,
    IN_FUTURE,
    SPECTRA,
    DownloadSide,
    aside,
    facts,
    first_up,
    link,
    show_get_data,
    window_text,
)
from ..ui.styles import (
    FONT_BODY,
    FONT_CAPTION,
    RADIUS,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    set_tone,
    text_font,
    theme_manager,
)
from ..ui.widgets import ElidedLabel, kicker, segmented
from ..utils.network import plain_reason
from ..utils.typed_times import TYPE_A_DAY

logger = logging.getLogger(__name__)

AROUND_IMAGE, DAY, RANGE = 0, 1, 2  # the choices of "When"
WHENS = ("image", "day", "range")  # as the settings have them
BURST_MARGIN = timedelta(minutes=5)  # around a burst picked from the list
MOST_WIDE = 760  # px: in a longer row the eye loses its way from the burst to who saw it
LEAST_SAID = 90  # px: in less than that nothing is said of what a burst is
THROUGHPUT_MB_S = 2.0  # assumed, for the time estimate
SETTINGS_GROUP = "RadioDownloader"

BURSTS_ARE = {  # in a few words, beside each burst
    "I": "noise storm", "II": "a shock wave, slow drift", "III": "beams of electrons, fast drift",
    "IV": "broad continuum after a flare", "V": "continuum after type III", "VI": "a series of type III",
    "VII": "a series of types III and V", "CTM": "continuum",
}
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
    "flag_channels": ("Fill in bad channels", "The frequency channels known to carry interference are filled in from those beside them", True),
    "flag_calibration": ("Leave out the calibrations", "Blank the spectra of the daily calibrations", True),
    "divide_median": ("Divide by each channel's median", "Relative intensity: flattens the receiver's frequency response", False),
    "subtract_background": ("Subtract each channel's median", "Remove the constant background of each channel (the horizontal stripes)", False),
    "keep_raw": ("Keep the files as downloaded, too", "Leave the archive's files next to the spectra", False),
}


def without_server(why):
    """``why`` an archive gave nothing, without the address of its server, which
    the log has."""
    return re.sub(r"^(?!\S+\.fits: )[\w.-]+\.\w+: ", "", str(why))


# ---------------------------------------------------------------- workers
class DownloadWorker(QThread):
    """Downloads and converts in a thread; ``done`` gives the FITS files
    written."""

    progress = pyqtSignal(str)
    counts = pyqtSignal(int, int, int)  # fetched, written, total
    coming = pyqtSignal(object, object)  # bytes of a file that are here, and of how many (more than an int can hold)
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
            coming=lambda *a: self.coming.emit(*a),
            should_stop=lambda: self._cancelled,
        )
        try:
            self.done.emit(sources.SOURCES[p["source"]].download(p, **hooks))
        except rdd.Cancelled:
            self.error.emit(CANCELLED)
        except (rdd.ArchiveUnreachable, rdd.NotSent) as e:
            what = "could not be reached" if isinstance(e, rdd.ArchiveUnreachable) else "did not send a file it lists"
            self.progress.emit(str(e))
            self.error.emit(f"{first_up(sources.SOURCES[p['source']].archive)} {what}: {without_server(e)}")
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


# ------------------------------------------------------------ the bursts of a day
class BurstList(QListWidget):
    """The bursts that were reported, one in a row that is pressed to have its
    time: ``chosen`` sends it. (Painted: a day can have hundreds.) Those of the
    time that is asked for are in sight."""

    chosen = pyqtSignal(dict)
    ROW, GAP = 28, 4  # px
    LEAST = 2  # rows

    def __init__(self):
        super().__init__()
        self.setObjectName("NavList")
        self.setAccessibleName("Bursts: press one to have its time")
        self.setItemDelegate(_BurstRow(self))
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setUniformItemSizes(True)
        self.setMinimumHeight(self.LEAST * (self.ROW + self.GAP))
        self.viewport().setCursor(Qt.PointingHandCursor)
        self.itemClicked.connect(self._press)
        self.of_now = None  # the (start, end) that is asked for: that burst's row is tinted
        self.station = ""  # the one chosen: whether it saw a burst is said beside it
        self._shown = None
        self._placed = QTimer(self, singleShot=True, interval=0, timeout=self._go_to_the_time)  # (once its rows have their places)

    def sizeHint(self):
        """It takes the room there is, and asks for none: where there is little
        the list alone scrolls, not all that is above it, too."""
        return QSize(super().sizeHint().width(), self.minimumHeight())

    def show_bursts(self, bursts, station, of_now):
        """``bursts`` in rows; of those of a network, whether ``station`` saw
        them."""
        if of_now != self.of_now:
            self.of_now = of_now
            self._placed.start()
        self.station = station
        what = [id(burst) for burst in bursts]
        if what != self._shown:  # (not for another station: pressing its burst chooses it, and the rows stay in place)
            self._placed.start()
            self._shown = what
            self.clear()
            days = {burst["start"].date() for burst in bursts}
            for burst in bursts:
                item = QListWidgetItem()
                item.setData(Qt.UserRole, (burst, _span_text(burst, len(days) > 1)))
                item.setToolTip(BURST_TYPES.get(burst["type"], "") + "\nPress it for the spectrum of its time, 5 min more on both sides")
                item.setData(Qt.AccessibleTextRole, f"{_span_text(burst, True)}, type {burst['type']}")
                self.addItem(item)
        self.viewport().update()

    def _go_to_the_time(self):
        """Bring the first burst of the time that is asked for into sight, under the
        one before it. One that was pressed stays where it is."""
        bursts = [self.item(row).data(Qt.UserRole)[0] for row in range(self.count())]
        start = self.of_now[0]
        own = [row for row, burst in enumerate(bursts) if burst_window(burst) == self.of_now]
        if not bursts or start is None or self.currentRow() in own:
            return
        later = [row for row, burst in enumerate(bursts) if burst["start"] >= start]
        row = (own or later or [len(bursts) - 1])[0]
        place = self.visualItemRect(self.item(row))
        self.setCurrentRow(row)  # (the keys go on from there)
        if place.top() < 0 or place.bottom() - self.GAP > self.viewport().height():
            self.scrollToItem(self.item(max(row - 1, 0)), QAbstractItemView.PositionAtTop)

    def _press(self, item):
        self.chosen.emit(item.data(Qt.UserRole)[0])

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self.currentItem() is not None:
            self._press(self.currentItem())
        else:
            super().keyPressEvent(event)


class _BurstRow(QStyledItemDelegate):
    def sizeHint(self, _option, _index):
        return QSize(100, BurstList.ROW + BurstList.GAP)

    def paint(self, painter, option, index):
        burst, span = index.data(Qt.UserRole)
        palette = theme_manager.palette
        view = self.parent()
        seen, own = _seen_by(burst, view.station)
        row = QRectF(option.rect).adjusted(0, 0, -1, -BurstList.GAP)
        over = bool(option.state & QStyle.State_MouseOver)
        now = burst_window(burst) == view.of_now
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette["accent_soft" if now else "fill_hover" if over else "fill"]))
        painter.drawRoundedRect(row, RADIUS, RADIUS)
        if view.hasFocus() and view.currentRow() == index.row():
            painter.setPen(QPen(QColor(palette["accent_text"]), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(row.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
        inside = row.adjusted(SPACE_M, 0, -SPACE_M, 0)
        small, body = text_font(FONT_CAPTION), text_font(FONT_BODY)
        painter.setFont(small)
        painter.setPen(QColor(palette["text" if own else "text_3"]))
        painter.drawText(inside, Qt.AlignRight | Qt.AlignVCenter, seen)
        room = inside.width() - QFontMetricsF(small).horizontalAdvance(seen) - SPACE_M
        x = inside.left()
        metrics = QFontMetricsF(body)
        kind = burst["type"] if burst["type"] == "CTM" else f"Type {burst['type']}"
        for text, wide, font, colour, least in (
            (span, metrics.horizontalAdvance("00:00–00:00" if len(span) <= 11 else "00-00 00:00–00:00") + SPACE_L, body, "text", 0),
            (kind, metrics.horizontalAdvance("Type VIII") + SPACE_M, body, "text", 0),
            (BURSTS_ARE.get(burst["type"], ""), room, small, "text_2", LEAST_SAID),
        ):
            left = inside.left() + room - x
            if left < least:
                break
            painter.setFont(font)
            painter.setPen(QColor(palette[colour]))
            place = QRectF(x, inside.top(), min(wide, left), inside.height())
            painter.drawText(place, Qt.AlignLeft | Qt.AlignVCenter,
                             QFontMetricsF(font).elidedText(text, Qt.ElideRight, place.width()))
            x += wide
        painter.restore()


def burst_window(burst):
    """(start, end) that shows a burst, with a margin."""
    return ((burst["start"] - BURST_MARGIN).replace(second=0),
            (burst["end"] + timedelta(minutes=1) + BURST_MARGIN).replace(second=0))


def _span_text(burst, with_day):
    span = f"{burst['start']:%H:%M}" + (f"–{burst['end']:%H:%M}" if burst["end"] > burst["start"] else "")
    return f"{burst['start']:%m-%d} {span}" if with_day else span


def _seen_by(burst, station):
    """(who saw a burst, whether ``station`` is one of them)."""
    seen = burst["stations"]
    own = any(name.upper() == station.upper() for name in seen)
    if burst["source"] == "NOAA":
        return seen[0], own
    if own:
        return station + (f" and {len(seen) - 1} more" if len(seen) > 1 else ""), True
    return counted(len(seen), "station"), False


# ------------------------------------------------------------------- the side
class RadioSide(DownloadSide):
    """Dynamic radio spectra from the ground and from space."""

    SETTINGS_GROUP = SETTINGS_GROUP
    OPEN_TEXT = "Open spectrum"
    OPEN_TIP = "Show the first spectrum in the dynamic spectrum viewer"
    RESULTS = ("spectrum", "spectra")
    DETAILS = ("Taken", "Receivers", "Files")
    ONE_PER_TIME = False  # (two receivers start together)

    def __init__(self, viewer=None, image=None):
        super().__init__(viewer, image)
        self._bursts = {}  # day tuple -> bursts
        self._bursts_failed = set()  # day tuples no list answered for
        self._burst_worker = None
        self._burst_days = None
        self._wanted_station = None  # a station to pick once the archive has listed them
        self._burst_stations = []  # or one of these (a burst picked from the list saw them)
        self._switched = {}  # the setting of a source's switch -> as last turned here
        self._last_day = None  # the last one that is published, once the form went there by itself
        self._receivers_said = (None, None), ""  # ((source, choice), its receivers) of the last answer
        self._begin()
        self._build_form()
        self.choose_source(self._setting("network", sources.DEFAULT))
        self.on_source_changed()
        self._ready()

    # ------------------------------------------------------------ the form
    def _build_form(self):
        self.source_combo = SteadyCombo("Source")
        group = None
        for source in sources.SOURCES.values():
            if source.group != group:
                group = source.group
                self.source_combo.add_heading(group)
            self.source_combo.add(source.name, source.key, f"{source.band} · {source.about}", source.tip)
        self.source_combo.setMaxVisibleItems(self.source_combo.count())
        self.source_combo.currentIndexChanged.connect(self.on_source_changed)
        # (what there is to know of a source stands under its station, or under the
        # source itself where there is nothing else to choose)
        self.source_note, self.station_note = self._note_of_two_lines(), self._note_of_two_lines()
        self.add_row("Source", self.source_combo, note=self.source_note)

        self.station_pages = QStackedWidget()
        self.station_pages.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.choice_combos = {}
        for source in sources.SOURCES.values():
            combo = SteadyCombo(source.picks)
            combo.setMaxVisibleItems(20)
            for choice in source.choices():
                combo.add(*choice)
            if source.listed:
                combo.addItem("Asking the archive…", "")
                combo.setToolTip(f"The {source.picks.lower()}s with files in this time range, as the archive lists them")
            else:
                combo.setCurrentIndex(max(combo.findData(self._setting(source.setting, "") or self._at_work_now(source)), 0))
            combo.currentIndexChanged.connect(self.on_station_changed)
            self.choice_combos[source.key] = combo
            self.station_pages.addWidget(combo)
        self.station_label = self.add_row("Station", self.station_pages, note=self.station_note)

        self.when = segmented(["Around my image", "Whole day", "Range"], stretch=True)
        self.mode_buttons = self.when.findChildren(QPushButton)
        for button, tip in zip(self.mode_buttons, (
                "Half an hour on both sides of the time of your image", "One spectrum of the whole day", "The part between two times")):
            button.setToolTip(tip)
        self.add_row("When, UTC", self.when, wide=True)
        self.around_text = role_label()
        self.around_label = self.add_row("Time", self.around_text)
        self.day_edit = self.time_field("Day", self._day_edited, fmt=DAY_FORMAT)
        self.mode_note = role_label(role="Hint")
        self.mode_note.setWordWrap(True)
        self.day_label = self.add_row("Day", self.day_edit, note=self.mode_note)
        self._range_fields()
        self.start_label = self.add_row("From", self.start_edit)
        self.end_label = self.add_row("To", self.end_edit, note=self.range_note)
        yesterday = datetime.combine(datetime.utcnow().date() - timedelta(days=1), datetime.min.time())
        self._show_time(self.day_edit, yesterday, DAY_FORMAT)
        self._show_times(yesterday + timedelta(hours=12), yesterday + timedelta(hours=13))
        self.when.choose(DAY if self.image is None else self._when_for_image())
        self.when.chosen.connect(self._when_picked)
        self._take_image_time()
        self.add_folder()

        self.processing = self.add_block("Processing", "processing")
        self.process_switch = Switch("")
        self.process_switch.toggled.connect(self.on_processing_changed)
        self.processing.body.addWidget(self.process_switch)
        self.processing_desc = role_label(role="Hint")
        self.processing_desc.setWordWrap(True)
        self.processing.body.addWidget(self.processing_desc)
        self.option_boxes = {}
        for key, (text, tip, default) in OPTION_TEXTS.items():
            box = self.option_boxes[key] = QCheckBox(text)
            box.setToolTip(tip)
            box.setChecked(self._setting(key, default))
            box.toggled.connect(self.update_summary)
            self.processing.body.addWidget(box)
        self.keep_raw_box = self.option_boxes["keep_raw"]

    def _at_work_now(self, source):
        """The choice of ``source`` that looks at the Sun at the time of the
        image, None where that makes no difference or there is no image."""
        if self.image is None:
            return None
        return next(iter(source.at_work(self.image.time - AROUND, self.image.time + AROUND)), None)

    def _build_more(self, column):
        """The bursts that were reported on the day."""
        self.bursts = QWidget()
        self.bursts.setMaximumWidth(MOST_WIDE)
        inside = QVBoxLayout(self.bursts)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(SPACE_S)
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.bursts_head = kicker("")
        self.bursts_spinner = Spinner(12)
        self.bursts_spinner.setToolTip("Asking the lists of bursts")
        self.bursts_by = ElidedLabel(role="Caption", mode="whole")
        self.bursts_by.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.bursts_head)
        row.addWidget(self.bursts_spinner, 0, Qt.AlignVCenter)
        row.addWidget(self.bursts_by, 1)
        inside.addLayout(row)
        self.bursts_label = LinkText("Hint")
        self.bursts_label.linkActivated.connect(self._summary_link)
        inside.addWidget(self.bursts_label)
        self.burst_list = BurstList()
        self.burst_list.chosen.connect(self.use_burst)
        inside.addWidget(self.burst_list, 1)
        inside.addStretch(0)
        column.addWidget(self.bursts, 1)
        column.addStretch(0)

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

    def around_image(self):
        return self.when.index() == AROUND_IMAGE and self.image is not None

    def whole_day(self):
        return self.when.index() == DAY

    def day(self):
        moment = self.time_in(self.day_edit, DAY_FORMAT)
        return moment and moment.date()

    def times(self):
        """(start, end) of the request, UTC. A whole day is what the source
        makes of it: 00:00 to 24:00, or the hours its observing day's file
        may span."""
        if self.around_image():
            return self.image.time - AROUND, self.image.time + AROUND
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
        if self.image is not None:  # (without one there is less to choose from)
            values["when"] = WHENS[self.when.index()]
        for source in sources.SOURCES.values():  # what was chosen for each source
            choice = self.choice_combos[source.key].currentData()
            if choice:
                values[source.setting] = choice
        return values

    # ---------------------------------------------------------- the image's time
    def _take_image_time(self):
        there = self.image is not None
        if there:
            if "range" not in self._by_hand:
                self._show_times(self.image.time - AROUND, self.image.time + AROUND)
            if "day" not in self._by_hand:
                self._show_time(self.day_edit, self.image.time, DAY_FORMAT)
        elif self.when.index() == AROUND_IMAGE:
            self.when.choose(RANGE)
            self._by_hand.discard("when")
        self.mode_buttons[AROUND_IMAGE].setVisible(there)
        self._show_when()

    def go_to(self, moment, until=None):
        moment = moment.replace(microsecond=0)
        if until is None and self.image is not None and moment == self.image.time:
            self._by_hand.clear()
            self._take_image_time()
            self.update_summary()
        elif until is None:
            self.set_window(moment - AROUND, moment + AROUND)
        else:
            self.set_window(moment, until.replace(microsecond=0))

    def _show_when(self):
        mode = self.when.index()
        for label, shown in ((self.around_label, mode == AROUND_IMAGE), (self.day_label, mode == DAY),
                             (self.start_label, mode == RANGE), (self.end_label, mode == RANGE)):
            self.show_row(label, shown)

    def _day_edited(self, _text):
        self._by_hand.add("day")
        self.update_summary()

    # ------------------------------------------------------------- events
    def on_source_changed(self, *args):
        source = self.source()
        combo = self.choice_combos[source.key]
        self.station_pages.setCurrentWidget(combo)
        self.station_label.setText(source.picks)
        alone = not source.listed and combo.count() < 2  # nothing to choose from
        self.show_row(self.station_label, not alone)
        self.source_note.setVisible(alone)
        self._updating = True
        if source.switch is not None:
            kept = self._setting(source.switch.setting, source.switch.default)
            self.process_switch.setChecked(self._switched.get(source.switch.setting, kept))
            self.process_switch.setText(source.switch.title)
            self.process_switch.setToolTip(f"Off: {source.switch.off[0].lower()}{source.switch.off[1:]}")
        # (what the archive lists is filled in when it answers: the one chosen
        # before, in this window or the last time, is wanted again)
        self._wanted_station = (combo.currentData() or self._setting(source.setting, "")) if source.listed else None
        self._burst_stations = []
        self._updating = False
        self.process_switch.setVisible(source.switch is not None)
        self.processing_desc.setVisible(source.switch is not None)
        for key, box in self.option_boxes.items():
            box.setVisible(key in source.options)
        self.processing.setVisible(source.switch is not None or bool(source.options))
        self.processing.set_title("Processing" if source.switch is not None else "Files")
        self.on_station_changed()

    def on_station_changed(self, *args):
        if self._updating:
            return
        source, choice = self.source(), self.choice()
        for note in (self.source_note, self.station_note):
            note.setText(facts(source.note(choice)))
            note.setToolTip(source.details(choice))
        self._last_day = None
        if source.listed and choice:
            self._wanted_station = choice
        self.update_summary()

    def _when_for_image(self):
        when = self._setting("when", "image")
        return WHENS.index(when) if when in WHENS else RANGE

    def _when_picked(self, mode):
        self._by_hand.add("when")
        if mode == DAY:  # the day follows the window, and back
            start, _ = self.range_times()
            if start is not None and "range" in self._by_hand:
                self._show_time(self.day_edit, start, DAY_FORMAT)
        elif mode == RANGE and "day" in self._by_hand:
            day = self.day()
            start, _ = self.range_times()
            if day is not None and start is not None and start.date() != day:
                start = datetime.combine(day, start.time())
                self._show_times(start, start + timedelta(seconds=self._window_seconds))
        self._show_when()
        self.update_summary()

    def on_processing_changed(self, on):
        if self._updating:
            return
        self._switched[self.source().switch.setting] = on
        self.update_summary()

    def set_window(self, start, end):
        self._updating = True
        self.when.choose(RANGE)
        self._updating = False
        super().set_window(start, end)

    def use_burst(self, burst):
        """A burst in the list was pressed: its time, with a margin, and
        where the source is the network that reported it a station that saw it,
        when the chosen one did not."""
        source, current = self.source(), self.choice()
        if source.listed:
            seen = [s.upper() for s in burst["stations"]]
            if not current or current == source.every or current.upper() not in seen:
                self._wanted_station = burst["stations"][0] if burst["stations"] else None
                self._burst_stations = list(burst["stations"])
        elif burst["source"] == "NOAA" and current not in burst["stations"]:
            self._updating = True
            self._choose_station(burst["stations"][0])
            self._updating = False
            self.on_station_changed()
        self.set_window(*burst_window(burst))

    def _choose_station(self, name):
        combo = self.choice_combos[self.source().key]
        combo.setCurrentIndex(combo.findData(name))

    def _summary_link(self, target):
        if target == "day":
            start, _end = self.times()
            if start is not None:
                self._by_hand.add("day")
                self._show_time(self.day_edit, start, DAY_FORMAT)
            self.when.choose(DAY)
        elif target == "back":
            self._by_hand.discard("range")
            self.when.choose(AROUND_IMAGE)
            self._take_image_time()
        elif target == "flare":
            self.window().open_solar_activity()
        elif target == "bursts":
            self._bursts.pop(self._burst_days, None)  # (one of the lists may have answered)
            self._burst_days = None
            self._ask_bursts(*self.times())
        elif target == "latest":
            self._go_to_day(self._last_published())
        elif target.startswith("station:"):
            self._choose_station(target.partition(":")[2])
        elif target.startswith("source:"):
            self.choose_source(target.partition(":")[2])
        else:
            super()._summary_link(target)

    def _go_to_day(self, day):
        """The same hours of another ``day``."""
        if self.whole_day():
            self._by_hand.add("day")
            self._show_time(self.day_edit, datetime.combine(day, datetime.min.time()), DAY_FORMAT)
            self.update_summary()
        else:
            start, end = self.times()
            moved = datetime.combine(day, start.time())
            self.set_window(moved, moved + (end - start))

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
            logger.warning("%s could not be reached: %s", source.archive, answer)
            self._not_answered(key, source.archive, without_server(answer))
            combo = self.choice_combos[key[0]]
            if source.listed and not combo.currentData():
                combo.setItemText(combo.currentIndex(), "Not known")
        else:
            self._found, self._found_at = (key, answer), time.time()
            if source.listed:
                self._fill_stations(answer)
            self._take_last_day()
        self.update_summary()
        self._go_on_if_known()

    def _answer(self):
        """What the archive said to the form as it is; None while it has not."""
        return self._found[1] if self._found and self._found[0] == self._request_key() else None

    def _last_published(self):
        """The last day that the archive has, where the form asks for a later one;
        else None."""
        return self.source().last_day(self._answer(), self.times()[0], self.day() if self.whole_day() else None)

    def _take_last_day(self):
        """As long as nobody asked for a day, it is one that the archive has: the day
        before this one, which stands there first, is with most not published yet."""
        last = self._last_published()
        if last is None or self.image is not None or self._by_hand or self._when_known:
            return
        self._last_day = last
        self._show_time(self.day_edit, datetime.combine(last, datetime.min.time()), DAY_FORMAT)

    def _stop_count(self):
        super()._stop_count()
        if self._count_worker is not None:
            self._count_worker.stopped = True
            self._count_worker = None

    def ask_again(self):
        self._burst_days = None  # (the lists of bursts, too)
        super().ask_again()

    def _waits(self):
        """A failed question is asked again first."""
        return f"Asking {self.source().archive}" if self._failed is not None else ""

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
        for choice in items:
            combo.add(*choice)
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
        if days and (days not in self._bursts or still_growing(days[-1])):  # (what is here stays on show meanwhile)
            if self._burst_worker is not None:
                self._burst_worker.stopped = True
            self._burst_worker = ask_in_background(days, bursts_question(days), self._bursts_answered)
        self._render_bursts()

    def _bursts_answered(self, days, bursts):
        self._burst_worker = None
        if isinstance(bursts, Exception):
            if days not in self._bursts:
                self._bursts_failed.add(days)
        elif days not in self._bursts or not bursts.missing:  # (what is here stands till both lists have answered)
            self._bursts[days] = bursts
        if days == self._burst_days:
            self._render_bursts()

    def _render_bursts(self):
        days = self._burst_days
        chosen = self.source()
        rstn = chosen.bursts == "noaa"  # its stations' reports to NOAA; else e-CALLISTO's list
        bursts = self._bursts.get(days)
        failed = "The lists of bursts" if days in self._bursts_failed else ""
        if ("NOAA" if rstn else "e-CALLISTO") in getattr(bursts, "missing", ()):
            failed = "NOAA's list of events" if rstn else "e-CALLISTO's list of bursts"
        self.bursts_spinner.setVisible(bool(days) and bursts is None and not failed)
        # (that nothing can be reached is said once, above)
        self.bursts.setVisible(bool(days) and not (failed and self._failed))
        if not days:
            return
        when = f"{days[0]:%Y-%m-%d}" + (f" to {days[-1]:%m-%d}" if len(days) > 1 else "")
        if self.whole_day() and self.day() is not None:
            when = f"{self.day():%Y-%m-%d}"
        station = self.choice() if (rstn or chosen.listed) else ""
        if station == getattr(chosen, "every", None):
            station = ""
        self.bursts_head.setText(f"Radio bursts of {when}")
        self.bursts_by.setFullText("reported by the RSTN stations" if rstn else "seen by the e-CALLISTO stations")
        if bursts is None or failed:
            shown, said = [], escaped(f"{failed} could not be reached. ") + link("bursts", "Try again") if failed else "Asking the lists of bursts…"
        else:
            shown, said = self._bursts_here(bursts, "NOAA" if rstn else "e-CALLISTO", days)
        self.bursts_label.setText(said)
        self.bursts_label.setVisible(bool(said))
        self.burst_list.setVisible(bool(shown))
        self.burst_list.show_bursts(shown, station, self.times())

    def _bursts_here(self, bursts, network, days):
        """(the bursts to show, what to say in their place): those in the list of
        the ``network``. A whole day keeps the bursts in it."""
        shown = [b for b in bursts if b["source"] == network]
        start, end = self.times()
        if self.whole_day() and start is not None:
            shown = [b for b in shown if b["end"] >= start and b["start"] <= end]
        if shown:
            return shown, ""
        if network == "e-CALLISTO" and not any(map(rdd.has_callisto_list, days)):
            return [], "There is no list for this time: those of e-CALLISTO cover 2010–11 and 2020 on"
        return [], "None were reported"

    # ------------------------------------------------------------ summary
    def estimate(self):
        """What the form asks for, once the archive has answered: files,
        spectra, size and time; None where it is not known yet."""
        answer = self._answer()
        start, end = self.times()
        out = dict(key=self._request_key(), start=start, end=end, files=None, spectra=None, size_mb=None, seconds=None,
                   receivers=None, positions=None)
        if answer is None:
            return out
        source = self.source()
        out.update(source.estimate(answer, self.choice(), start, end, self.process_switch.isChecked()))
        if out["files"]:
            out["seconds"] = out["size_mb"] / THROUGHPUT_MB_S + out.get("units", out["files"]) * source.seconds_each
        return out

    def _show_form(self):
        """What the form says of itself: whose time it has, the folder and the
        processing."""
        if self.image is not None:
            start, end = self.image.time - AROUND, self.image.time + AROUND
            self.around_text.setText(f"{start:%H:%M} to {end:%H:%M} on {self.image.time:%Y-%m-%d}")
            own = "range" not in self._by_hand
            self.range_note.setText(escaped(f"Around your image, {shortened(self.image.name)}") if own
                                    else link("back", f"Around your image, {self.image.time:%H:%M:%S}"))
        else:
            self.range_note.setText(link("flare", "Find a day with a flare"))
        self.folder_field.show_folder(self.base_dir, self.output_dir()[len(self.base_dir):])
        source, on = self.source(), self.process_switch.isChecked()
        last = self._last_day is not None and self.day() == self._last_day
        self.mode_note.setText("The last day that is published" if last else source.day_note(self.choice()))
        switch = source.switch
        count = {key for key in source.options if on or switch is None or key not in switch.governs}
        self.processing.set_aside(source.processed(on, {key for key in count if self.option_boxes[key].isChecked()}))
        if switch is None:
            return
        said = switch.on if on else switch.off
        self.processing_desc.setText(said)
        self.processing_desc.setVisible(bool(said))
        for key in source.options:
            self.option_boxes[key].setEnabled(key in count)
            self.option_boxes[key].setToolTip(OPTION_TEXTS[key][1] if key in count else f"Part of “{switch.title}”, which is off")

    def _time_problem(self):
        """What is wrong with the time, or ""; its field is marked."""
        if self.around_image():
            return ""
        if not self.whole_day():
            return self._range_problem()
        good = self.day() is not None
        set_tone(self.day_edit, None if good else "error")
        self._say_how(self.mode_note, "" if good else TYPE_A_DAY)
        return "" if good else "The day cannot be read"

    def update_summary(self, *args):
        if self._updating:
            return
        self._show_form()
        if self._phase == "running" or self._show_ended():
            return
        source, station = self.source(), self.choice()
        bad = self._time_problem()
        self._put_question(self._request_key())
        failed = self._failed is not None
        est = self._estimate = self.estimate()
        start, end, spectra = est["start"], est["end"], est["spectra"]
        night = "" if bad else self._night(start, end)
        checking = not bad and est["files"] is None and not failed

        # the count and its line
        tone = None
        if bad:
            count, said, tone = "Spectra", escaped(bad), "warning"
        elif failed:
            count, said = "Spectra", "Not known until the archive answers"
        elif checking:
            count, said = "Spectra", "Asking the archive what it has…"
        elif not spectra:
            count, said, tone = "No spectra", escaped(self._no_data_reason()), "warning"
            said, night = f"{said}{self._ways_out(start, end, night)}", ""  # (that it is night is the reason)
        else:
            count = counted(spectra, *self.RESULTS)
            said = escaped(f"About {size_text(1e6 * est['size_mb'])} · {roughly(est['seconds'])}")
        self._say_count(count, said, tone, asking=checking)
        # (while the archive is asked all keeps its place: one presses one burst after another)
        self._show_details(est, bool(bad) or spectra == 0)
        positions = [] if checking else est.get("positions")  # the files across the window (e-CALLISTO's 15 min files)
        self.timeline.setVisible(source.timeline and (checking or bool(positions)))
        if positions is not None and not bad:
            self.timeline.set_range(start, end)
            self.timeline.set_mark(self.image.time if self.image is not None else None, "your image")
            self.timeline.set_times([start + (end - start) * p for p in positions])

        trouble = "" if bad or spectra == 0 else self._folder_trouble(est["size_mb"])
        self._say_note(trouble or (f"{escaped(night)}{self._ways_out(start, end, night)}" if night else ""), "warning" if trouble else None)

        # the button (e-CALLISTO with no station listed yet would mean every station)
        nothing = "Nothing to download" if not (bad or failed or checking or spectra) else ""
        if not bad and source.listed and not station and not failed:
            nothing = nothing or "Waiting for the archive's list of stations"
        self._offer(f"Download {counted(spectra, *self.RESULTS)}" if spectra else "Download",
                    bad or nothing or self._folder_problem())
        self._ask_bursts(start, end)
        self._render_bursts()

    def _night(self, start, end):
        """Said of a range that is night at the station, else ""."""
        return "" if self.whole_day() or start > datetime.utcnow() else self.source().night(self.choice(), start, end)

    def _ways_out(self, start, end, night):
        """The ways, if there are any, from a time that the archive has nothing of or
        that is ``night`` at the station: to a station that observes then, or to a
        day of this one. It is the next sentence after the one that says why."""
        source, ways = self.source(), []
        if start > datetime.utcnow():
            return ""
        if not night and self._last_published() is not None:
            ways.append(link("latest", "Go to that day"))
            other = sources.SOURCES.get(source.sooner)
            if other is not None:
                ways.append(f"{link(f'source:{other.key}', f'take {other.name}')}, which has the days since")
        else:
            other = next((name for name in source.at_work(start, end) if name != self.choice()), "")
            if other:
                ways.append(link(f"station:{other}", f"Take {other}") + ("" if self.whole_day() else ", which observes then"))
            if night:
                ways.append(link("day", f"{self.choice()}'s observing day" if other else "Take its observing day"))
        return ". " + ", or ".join(ways) if ways else ""

    def _receivers(self, est, nothing):
        """Which receivers the spectra are of. While the archive is asked those of its
        last answer, "…" for another station, so that nothing below moves."""
        source, (last, said) = self.source(), self._receivers_said
        asked = source.key, self.choice()
        if nothing or est["files"] is not None:
            said = "" if nothing else source.receivers(est)
        elif asked != last:
            said = "…" if said and asked[0] == last[0] else ""
        self._receivers_said = asked, said
        return said

    def _show_details(self, est, nothing):
        source, start, end = self.source(), est["start"], est["end"]
        self._put("Receivers", escaped(self._receivers(est, nothing)))
        if nothing:
            taken = files = ""
        elif self.whole_day():
            taken = f"{self.day():%Y-%m-%d}" + aside(source.day_note(self.choice()))
        else:
            taken = escaped(window_text(start, end))
        if not nothing:
            known = est["files"] and aside(f"from {counted(est['files'], 'file')} of the archive")
            files = "Dynamic spectrum as FITS" + (known or "")
        self._put("Taken", taken)
        self._put("Files", files)
        if start is None or end is None or end <= start:
            self._put("Already here", "")
        else:
            self._look_in_folder(start, end)

    def _no_data_reason(self):
        start, end = self.times()
        if start > datetime.utcnow():
            return IN_FUTURE
        return self.source().no_data(self._answer(), self.choice(), start, end, self.day() if self.whole_day() else None)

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
        worker.coming.connect(self.update_coming)
        worker.done.connect(self.download_finished)
        worker.error.connect(self.download_error)
        return worker

    def _begin(self):
        self._missed = {"download": [], "read": []}  # why files did not arrive, or could not be read
        self._last_said = ""
        unit = self.source().unit if hasattr(self, "source_combo") else "files"
        self._unit = (unit[:-1], unit)

    def _left(self):
        # (OVRO-LWA's channels are written once all are here)
        return super()._left() if self.source().unit == "files" else ""

    def _progress_facts(self):
        return [f"{self._processed:,} converted"] if self._processed else []

    def _making(self):
        return "Converting to FITS"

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
            self._missed[m.group(1)].append(without_server(m.group(2)))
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
                said.append(f"{counted(len(reasons), 'file')} {what} ({why})")
        return ". ".join(said)

    def download_finished(self, files):
        trouble = self._trouble()
        if files:
            self._succeeded(files, trouble)
        elif trouble:  # (the archive has files, and none came whole)
            self.download_error(trouble)
        else:
            start, end = self.times()
            why = escaped(self._last_said or "The archive has none for this time")
            self._nothing_came(why + self._ways_out(start, end, self._night(start, end)))

    def _nearest_to_image(self, files):
        return files[0]  # (the higher band first)

    def _show_in_viewer(self, path):
        self.viewer.open_spectrum(path)

    def stop_work(self):
        if self._burst_worker is not None:
            self._burst_worker.stopped = True
            self._burst_worker = None
        super().stop_work()


if __name__ == "__main__":
    show_get_data(SPECTRA)
