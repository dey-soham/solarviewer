"""
The Solar radio calculator: the small sums of solar radio astronomy, in a narrow
window beside the picture. Of the values that follow from one another any can be
typed, and the others follow.

What the image on the screen says of itself, its frequency, its beam and its time,
stands in the fields until something else is typed there. It goes along from image
to image, and a line under the field says whose it is, or takes it back.

The sums are in processing/plasma.py, radio_calculator.py and maps.py.
"""

import logging
import math
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
from typing import NamedTuple

from PyQt5 import sip
from PyQt5.QtCore import QObject, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedLayout,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.info_page import OF_THE_SUN, SUN_NAMES
from ..processing.maps import beam_shape, kelvin_in_beam
from ..processing.plasma import (
    GYRO_MHZ,
    HARMONICS,
    MODELS,
    R_SUN_KM,
    density_at,
    drift_rate,
    drift_speed,
    plasma_frequency,
    speed_text,
)
from ..processing.radio_calculator import JANSKYS_IN_SFU, resolution, seconds_between, seconds_of, sun_on
from ..processing.series_pool import series_pool
from ..ui.date_picker import TIME_FORMAT, attach_date_picker
from ..ui.file_facts import day_text
from ..ui.icons import set_icon
from ..ui.messages import toast
from ..ui.styles import CONTROL_SMALL, SPACE_L, SPACE_M, SPACE_S, set_tone
from ..ui.tab_order import ReadingOrder
from ..ui.value_rows import ValueRows, true_minus
from ..ui.widgets import NumberEdit, ScrollPage, hint, inline_unit, link_button, segmented, stacked
from ..ui.work_window import Block, Rows, _KeepsItsSize
from ..utils.typed_times import TYPE_A_TIME, typed_time
from .form import readable_number
from .overlay_cards import density_model_combo, density_times_spin

logger = logging.getLogger(__name__)

TITLE = "Solar radio calculator"
NAMES, FIELDS = 132, 320  # px: the longest name of a value, and what the values stand in (wider letters too)
INSIDE = 11  # px: from the edge of a field to its text, with which the results are in line
WIDE = SPACE_L + NAMES + SPACE_M + FIELDS + SPACE_L
HIGH = 596  # px: any one of the sums open, and the names of the others
LOOK_MS = 150  # an image has been there for so long: it is not one of many gone through
LATE_MS = 400  # then what is said of the time before is greyed until the Sun is worked out
DAY_FORMAT = "%Y-%m-%d"
# The sums take values from here to here: far more than there are in radio
# astronomy, and none of their results is too large for a number
LEAST, MOST = 1e-30, 1e30
_BEGUN = re.compile(r"[+-]?\d*\.?\d*([eE][+-]?\d*)?")  # a number, or what is typed on the way to one
_TIME_BEGUN = re.compile(r"[\d:.]*")  # and to a time

FORMULARY = "NRL Plasma Formulary"
_DENSITY_TIP = f"Electrons in a cm³, from f = 8.98 kHz × √n ({FORMULARY})"
_GYRO_TIP = f"Of electrons that are not relativistic: f = 2.80 MHz × B, B in gauss ({FORMULARY})"
_RESOLUTION_TIP = (
    "The fringe of the longest baseline: θ = λ / B (Thompson, Moran and Swenson, Interferometry\n"
    "and Synthesis in Radio Astronomy). The beam of an image is wider or narrower by its weighting"
)
_KELVIN_TIP = (
    "T = 1.222 × 10⁶ × S / (f² × major × minor), in K, Jy/beam, GHz and arcsec:\n"
    "the Rayleigh-Jeans law in a Gaussian beam, as NRAO gives it"
)
_SFU_TIP = "1 sfu is 10⁴ Jy, or 10⁻²² W m⁻² Hz⁻¹"
_SPEED_TIP = (
    "How fast the source moves along the radius if it radiates at {}:\n"
    "(h₂ - h₁) / (t₂ - t₁), h the heights the frequencies come from in the model.\n"
    "As Drift in the dynamic spectrum viewer has it"
)
_LENGTH_TIP = "At the Sun's distance then, by its radius: 1 R☉ is 695,700 km (IAU 2015 Resolution B3)"
_BY_SUNPY = "By SunPy, from the centre of the Earth"


class _Said(NamedTuple):
    """What the image on the screen says of itself, None for what it does not say.
    While none is open it has no ``name``."""

    name: str = ""
    frequency: object = None  # MHz
    beam: object = None  # its axes, in arcsec
    time: object = None  # a datetime, or a date where the time of the day is not known


def _small_link(text, slot):
    """A link in a line under a field."""
    link = link_button(text, lambda: slot(), small=True)
    link.setProperty("inline", "true")
    return link


def _line(widget):
    """``widget`` as a line by itself, no wider than its words."""
    line = QWidget()
    row = QHBoxLayout(line)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(widget)
    row.addStretch(1)
    return line


class _FromImage(QWidget):
    """The line under a field for what the image on the screen says of itself, its
    ``fact`` of that name: that the field has it, or what it is, which a click takes,
    once something else was typed. ``words(value)`` write one down, ``fill(value)``
    puts one into the field, None for nothing, and ``example`` stands there
    while no image is open."""

    asked = pyqtSignal()  # by a click

    def __init__(self, fact, words, fill, example):
        super().__init__()
        self._fact, self._words, self._fill, self._example = fact, words, fill, example
        self.holds = True  # nobody has typed something else
        self._image = _Said()
        self.said = QLabel()
        self.said.setObjectName("Hint")
        self.link = _small_link("", self.asked.emit)
        self._either = QStackedLayout(self)  # (as high with the one as with the other)
        for part in (self.said, _line(self.link)):
            self._either.addWidget(part)

    def offer(self, image):
        """Another ``image`` is on the screen, a _Said."""
        self._image = image
        if self.holds:
            self._fill(getattr(image, self._fact) if image.name else self._example)
        self._write()

    def take(self):
        """The field has what the image says again."""
        self.holds = True
        self.offer(self._image)

    def let_go(self):
        """Something else was typed."""
        if self.holds:
            self.holds = False
            self._write()

    def _write(self):
        image, value = self._image, getattr(self._image, self._fact)
        self.setVisible(bool(image.name))
        self.said.setText("Of the open image" if value is not None else f"The open image says no {self._fact}")
        if value is not None:
            self.link.setText(f"{self._words(value)} of the open image")
        self._either.setCurrentIndex(0 if self.holds or value is None else 1)
        for part in (self.said, self.link):
            part.setToolTip(image.name)


class _Value(NumberEdit):
    """A field for a value with its unit. A sign in it, there while the pointer or the
    keys are in the field, copies both."""

    def __init__(self, name, unit, tip, value=math.nan, figures=4):
        super().__init__(value, figures=figures)
        self._name, self.unit = name, unit
        self.setAccessibleName(name)
        self.setToolTip(tip)
        self._shown_unit = inline_unit(self, unit)
        self.copier = None  # (made when it is first wanted: most never are)
        left, top, right, bottom = self.getTextMargins()
        self.setTextMargins(left, top, right + CONTROL_SMALL, bottom)
        self.textChanged.connect(self._show_copier)

    def copy_with_unit(self):
        text = f"{self.text()} {self.unit}"
        QApplication.clipboard().setText(text)
        toast(self, f"{self._name} copied", text)

    def _show_copier(self, *_):
        wanted = (self.underMouse() or self.hasFocus()) and bool(self.text())
        if self.copier is None and wanted:
            self.copier = self._make_copier()
        if self.copier is not None:
            self.copier.setVisible(wanted)

    def _make_copier(self):
        copier = QToolButton(self)
        copier.setObjectName("RowButton")
        copier.setFocusPolicy(Qt.NoFocus)  # (Tab goes from field to field: what is in one is copied with Ctrl+C)
        copier.setCursor(Qt.ArrowCursor)
        set_icon(copier, "copy")
        copier.setAccessibleName(f"Copy: {self._name}")
        copier.setToolTip("Copy it with its unit")
        copier.clicked.connect(self.copy_with_unit)
        copier.ensurePolished()
        self._place(copier)
        return copier

    def _place(self, copier):
        """Before the unit."""
        size = copier.sizeHint()
        top = (self.height() - size.height()) // 2
        copier.setGeometry(self._shown_unit.x() - size.width(), top, size.width(), size.height())

    def enterEvent(self, event):
        super().enterEvent(event)
        self._show_copier()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._show_copier()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._show_copier()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._show_copier()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.copier is not None:
            self._place(self.copier)


class _Part(Block):
    """One of the sums: its values in rows, under a heading that folds them away and then
    says beside it what came of them, or from what to what it goes (``units``); its
    tooltip is what there is to know ``about`` it. It has its rows once ``make`` was
    called: those that are folded wait until the window is there."""

    def __init__(self, place, title, name, units, about, opened=False):
        super().__init__(title, "", f"calculator/{name}", place)
        self.heading.setToolTip(about)
        self._units = units
        self.made = False
        self.from_image = []  # its lines about the open image
        self._unread = set()  # the fields that hold no value the sums take
        self.put_open(self.left_open(opened))
        self.folded.connect(lambda _folded: self.sum_up(self._sum))
        self.sum_up("")

    def make(self):
        self.made = True
        self._rows = self._new_rows()
        self.body.addLayout(self._rows)
        self._make_rows()

    def _make_rows(self):
        raise NotImplementedError

    @staticmethod
    def _new_rows():
        rows = Rows()
        rows.setColumnMinimumWidth(0, NAMES)
        return rows

    def sum_up(self, text):
        """``text`` is what came of it, for who has it folded."""
        self._sum = text
        self.set_aside("" if self.is_open() else true_minus(text) or self._units)

    def sum_up_by(self, words, *edits):
        """``words`` with the numbers in the ``edits``, once there is one in each."""
        numbers = [_told(edit.text()) for edit in edits]
        self.sum_up(words.format(*numbers) if all(numbers) else "")

    def edit(self, name, unit, tip, typed, value=math.nan, figures=4):
        """A field for a number; ``typed(field)`` is called as the user types."""
        edit = _Value(name, unit, tip, value, figures)
        edit.textEdited.connect(lambda _text: typed(edit))
        # (text that is no number goes back to the last one as the field is left)
        edit.editingFinished.connect(lambda: typed(edit) if edit in self._unread else None)
        return edit

    def add_value(self, name, unit, tip, typed, value=math.nan, figures=4, note=None, called=None):
        """A row with one ``edit``. Who hears its name instead of seeing it among the
        others hears what it is ``called``."""
        edit = self.edit(called or name, unit, tip, typed, value, figures)
        self.add_row(name, edit, note=note)
        return edit

    def add_results(self, names, about):
        """Rows of values that nobody types: ``names`` and what there is to know
        ``about`` them, by their keys."""
        table = ValueRows(names, about, values_at=NAMES + SPACE_M + INSIDE, parent=self._rows.parentWidget())
        self._rows.addWidget(table, self._rows.rowCount(), 0, 1, 2)
        return table

    def of_image(self, fact, words, fill, example=None):
        """The line under a field for what the image says (see _FromImage)."""
        line = _FromImage(fact, words, fill, example)
        self.from_image.append(line)
        return line

    def read(self, edit, signed=False):
        """The value typed in ``edit``: a number above zero, or any if it can
        be ``signed``. If there is none the field is outlined as wrong, unless
        one is being typed, and NaN is what follows from it."""
        is_number = edit.says_number()
        value = edit.value() if is_number else math.nan
        taken = LEAST <= value <= MOST or signed and abs(value) <= MOST
        begun = not is_number and _BEGUN.fullmatch(edit.text().strip())
        set_tone(edit, None if taken or begun else "error")
        (self._unread.discard if taken else self._unread.add)(edit)
        return value if taken else math.nan

    def fill(self, edit, value, instead=""):
        """Show ``value`` in ``edit``; where it is NaN, ``instead``."""
        edit.setValue(value)
        edit.setPlaceholderText(instead)
        set_tone(edit, None)
        self._unread.discard(edit)


def _number(value):
    """``value``, or NaN for None."""
    return math.nan if value is None else value


def _told(number):
    """A ``number`` as it stands in a field, as one says it: its thousands apart."""
    whole, point, rest = number.partition(".")
    return f"{int(whole):,}{point}{rest}" if whole.isdigit() else number


def _mhz(frequency):
    return f"{frequency:,.2f} MHz"


def _segments(*choices):
    """A choice between a few, each (its name, its tooltip)."""
    segments = segmented([name for name, _tip in choices], stretch=True)
    for button, (_name, tip) in zip(segments.findChildren(QPushButton), choices):
        button.setToolTip(tip)
    return segments


def _side_by_side(*widgets):
    """``widgets`` in one row: the fields share its width."""
    both = QWidget()
    row = QHBoxLayout(both)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(SPACE_S)
    for widget in widgets:
        row.addWidget(widget, 1 if isinstance(widget, QLineEdit) else 0)
    return both


class _Corona(QObject):
    """The density model and how many times as dense the corona is: one
    choice for the sums that go by it, shown at each."""

    changed = pyqtSignal()

    def __init__(self, model, times):
        super().__init__()
        self.name, self.times = model, times

    @property
    def model(self):
        return MODELS[self.name]

    def add_to(self, part):
        """The row of ``part`` in which it is chosen, over what the model is of."""
        combo, spin, says = density_model_combo(self.name), density_times_spin(self.times), hint()
        spin.setPrefix("density × ")
        combo.setAccessibleName("Model")
        spin.setAccessibleName("Density, times the model's")

        def show():
            combo.setCurrentIndex(combo.findData(self.name))
            spin.setValue(self.times)
            source, what = self.model.source.split(": ", 1)
            says.setText(f"{what[0].upper()}{what[1:]}")
            says.setToolTip(f"{source}\n{self.model.formula}")

        show()
        combo.currentIndexChanged.connect(lambda _index: self._choose(combo.currentData(), self.times))
        spin.valueChanged.connect(lambda times: self._choose(self.name, times))
        self.changed.connect(show)
        row = _side_by_side(combo, spin)
        row.layout().setStretchFactor(combo, 1)
        combo.setMinimumWidth(FIELDS // 3)  # (it has what the number leaves, also where letters are wider than here)
        part.add_row("Model", row, note=says)

    def _choose(self, name, times):
        if (name, times) != (self.name, self.times):
            self.name, self.times = name, times
            self.changed.emit()


class _Plasma(_Part):
    """The plasma frequency, the density and the height that go together."""

    EMISSION = {1: "At the plasma frequency (F)", 2: "At twice the plasma frequency (H)"}

    def __init__(self, place, corona):
        super().__init__(
            place, "Plasma frequency, density and height", "plasma", "MHz to R☉",
            "How dense the corona is where a frequency comes from, and how high that is", opened=True,
        )
        self._corona = corona

    def _make_rows(self):
        self.frequency = self.edit(
            "Frequency", "MHz", f"Of the emission. The plasma frequency is 8.98 kHz × √n ({FORMULARY})",
            self._typed, figures=6,
        )
        self.add_row(
            "Frequency", self.frequency, note=self.of_image("frequency", _mhz, self._take_frequency, example=100.0)
        )
        self.density = self.add_value("Electron density", "cm⁻³", _DENSITY_TIP, self._typed)
        self.height = self.add_value(
            "Height from centre", "R☉",
            "From the Sun's centre, where the model has that density. 1 R☉ is a radius of the Sun", self._typed,
        )
        self.altitude = self.add_value(
            "Above the surface", "Mm", "The same height from the photosphere. 1 Mm is 1000 km", self._typed
        )
        self._given = self.frequency
        self.emission = _segments(
            (HARMONICS[0][2], "Emission at the plasma frequency (F)"),
            (HARMONICS[1][2], "Emission at twice the plasma frequency (H)"),
        )
        self.emission.chosen.connect(lambda _number: self._follow())
        self._emission_note = hint()
        self.add_row("Emission", self.emission, note=self._emission_note)
        self._corona.add_to(self)
        self._corona.changed.connect(self._follow)

    def _typed(self, given):
        self.from_image[0].let_go()
        self._follow(given)

    def _follow(self, given=None):
        """Work out what follows from the value ``given``, or if it is the
        model or the emission that changed, from the one given last."""
        given = self._given = given or self._given
        model, times, harmonic = self._corona.model, self._corona.times, HARMONICS[self.emission.index()][0]
        self._emission_note.setText(self.EMISSION[harmonic])
        # (0 above the surface is on it; what is below it is dealt with further on)
        value, height, instead = self.read(given, signed=given is self.altitude), None, ""
        if given is self.frequency:
            density = density_at(value, harmonic)
        elif given is self.density:
            density = value
        else:
            height = value if given is self.height else 1 + value * 1000 / R_SUN_KM
            if height < 1:
                set_tone(given, "error")
                height = math.nan
            density = times * model.density(height)
        if height is None and not math.isnan(density):
            height = model.height(density / times)
            if height is None:
                instead = "below the surface" if density / times >= model.density(1) else "beyond the model"
        height = _number(height)
        for edit, value, words in (
            (self.frequency, harmonic * plasma_frequency(density), ""),
            (self.density, density, ""),
            (self.height, height, instead),
            (self.altitude, (height - 1) * R_SUN_KM / 1000, instead),
        ):
            if edit is not given:
                self.fill(edit, value, words)
        self.sum_up_by("{} R☉", self.height)

    def _take_frequency(self, frequency):
        self.frequency.setValue(_number(frequency))
        self._follow(self.frequency)


class _Drift(_Part):
    """How fast the source of a drifting burst moves. ``measure()`` opens a window in
    which a burst can be clicked on."""

    TWO_POINTS, RATE = 0, 1

    def __init__(self, place, corona, measure):
        super().__init__(
            place, "Drift and speed of a burst", "drift", "MHz/s to km/s",
            "How fast the source of a burst moves that drifts in frequency",
        )
        self._corona, self._measure = corona, measure

    def _make_rows(self):
        self.way = _segments(
            ("Two points", "The time and the frequency of two points on the burst"),
            ("A rate", "How fast its frequency changes, and where"),
        )
        self.way.chosen.connect(lambda _way: self._follow())
        self.add_row("Drift from", self.way)
        self._ways = QStackedWidget()  # (the rows of each way, across the columns)
        self._rows.addWidget(self._ways, self._rows.rowCount(), 0, 1, 2)
        for add_rows in (self._add_points, self._add_rate):
            page, rows = QWidget(self._ways), self._new_rows()
            page.setLayout(rows)
            add_rows(rows)
            self._ways.addWidget(page)
        self._corona.add_to(self)
        self.found = self.add_results(
            {"apart": "Time between", "rate": "Drift rate", 1: "Speed, fundamental", 2: "Speed, harmonic"},
            {
                "apart": "As the two times are read: 13:25:10 is of the day, and 25:10 minutes and seconds",
                "rate": "The change in frequency over the time it took",
                1: _SPEED_TIP.format("the plasma frequency"), 2: _SPEED_TIP.format("twice the plasma frequency"),
            },
        )
        self._corona.changed.connect(self._follow)
        self._follow()

    def _add_points(self, rows):
        self.times, self.frequencies = [], []
        for name in ("Start", "End"):
            time = QLineEdit()
            time.setPlaceholderText("HH:MM:SS")
            time.setAccessibleName(f"{name}: time")
            time.setToolTip("As it is read off a spectrum, 13:25:10.5, or in seconds")
            time.textEdited.connect(lambda _text: self._follow())
            time.editingFinished.connect(self._follow)
            self.times.append(time)
            self.frequencies.append(self.edit(
                f"{name}: frequency", "MHz", "The burst's frequency then", lambda _edit: self._follow(), figures=6
            ))
        on_a_spectrum = _small_link("Measure them on a dynamic spectrum…", self._measure)
        on_a_spectrum.setToolTip("Opens the dynamic spectrum viewer: Drift there takes two clicks on the burst")
        self.how = hint()  # a time is typed
        set_tone(self.how, "error")
        self.how.hide()
        rows.add("Start", _side_by_side(self.times[0], self.frequencies[0]))
        rows.add("End", _side_by_side(self.times[1], self.frequencies[1]), note=stacked(self.how, _line(on_a_spectrum)))

    def _add_rate(self, rows):
        self.rate = self.edit(
            "Drift rate", "MHz/s", "Negative for a burst that drifts down in frequency", lambda _edit: self._follow()
        )
        self.frequency = self.edit("At", "MHz", "The frequency at which it drifts so fast", self._at_typed, figures=6)
        rows.add("Drift rate", self.rate)
        rows.add("At", self.frequency, note=self.of_image("frequency", _mhz, self._take_frequency))

    def _at_typed(self, _given):
        self.from_image[0].let_go()
        self._follow()

    def _follow(self):
        """Work the speeds out of the points or the rate, whichever is chosen."""
        way, corona = self.way.index(), self._corona
        self._ways.setCurrentIndex(way)
        self.found.show_only(("apart", "rate", 1, 2) if way == self.TWO_POINTS else (1, 2))  # (else it is typed)
        if way == self.RATE:
            rate, frequency = self.read(self.rate, signed=True), self.read(self.frequency)
            speeds = {n: drift_speed(rate, frequency, n, corona.name, corona.times) for n in (1, 2)}
        else:
            frequency, end = map(self.read, self.frequencies)
            seconds = seconds_between(*(edit.text() for edit in self.times))
            if seconds is not None and not LEAST <= abs(seconds) <= MOST:
                seconds = 0.0
            unread = [edit for edit in self.times if self._is_no_time(edit)]
            for edit in self.times:  # (both if it is the time between them that is wrong)
                set_tone(edit, "error" if seconds == 0 or edit in unread else None)
            self.how.setText("Type a time as 13:25:10.5, or in seconds" if unread else "There is no time between the two")
            self.how.setVisible(seconds == 0 or bool(unread))
            apart = f"{seconds:.6g}" if seconds else ""
            self.found.say("apart", apart, "s", f"{apart} s")
            drift = drift_rate(0.0, frequency, seconds or 0.0, end, corona.name, corona.times)
            rate, speeds = drift["rate"], {1: drift["v_f"], 2: drift["v_h"]}
        none = math.isnan(rate) or math.isnan(frequency)
        rate = "" if none else readable_number(rate)
        self.found.say("rate", rate, "MHz/s", f"{rate} MHz/s".replace("−", "-"))
        for number, speed in speeds.items():
            if none or speed is None:
                self.found.say(number, "" if none else speed_text(None))
                continue
            whole = speed_text(speed)
            kilometres, unit, light = whole.partition(" km/s")
            self.found.say(number, kilometres, f"{unit.strip()}{light}", whole)
        self.sum_up(rate and f"{rate} MHz/s")

    @staticmethod
    def _is_no_time(edit):
        """Whether what is in ``edit`` is none, nor the beginning of one that is being typed."""
        text = edit.text().strip()
        return bool(text) and seconds_of(text) is None and not (edit.hasFocus() and _TIME_BEGUN.fullmatch(text))

    def _take_frequency(self, frequency):
        self.frequency.setValue(_number(frequency))
        self._follow()


class _Beam(_Part):
    """Flux density in a beam and temperature; a baseline and what it resolves."""

    def __init__(self, place):
        super().__init__(
            place, "Beam and brightness temperature", "beam", "Jy/beam to K",
            "Between Jy/beam and K, and what a baseline resolves",
        )

    def _make_rows(self):
        self.frequency = self.edit(
            "Frequency", "MHz", "Of the observation", lambda _edit: self._typed(0), figures=6
        )
        self.axes = [
            self.edit(f"Beam: {name} axis", "arcsec", f"The {name} axis of the restoring beam, at half its maximum",
                      lambda _edit: self._typed(1))
            for name in ("major", "minor")
        ]
        self.add_row(
            "Frequency", self.frequency, note=self.of_image("frequency", _mhz, self._take_frequency, example=100.0)
        )
        self.add_row("Beam", _side_by_side(self.axes[0], QLabel("×"), self.axes[1]), note=self.of_image(
            "beam", lambda beam: "{:.4g} × {:.4g} arcsec".format(*beam), self._take_beam, example=(60.0, 60.0)))
        self.flux = self.add_value("Flux density", "Jy/beam", _KELVIN_TIP, self._heat, 1.0)
        self.temperature = self.add_value("Temperature", "K", _KELVIN_TIP, self._heat, called="Brightness temperature")
        self.baseline = self.add_value("Baseline", "km", _RESOLUTION_TIP, self._resolve)
        self.resolution = self.add_value(
            "Resolution", "arcsec", _RESOLUTION_TIP, self._resolve,
            note=hint("What the longest baseline of an array resolves: λ / B"),
        )
        self._resolved, self._heated = self.baseline, self.flux  # (those given last)

    def _typed(self, line):
        """In the field over that ``line``."""
        self.from_image[line].let_go()
        self._follow()

    def _follow(self):
        self._resolve(self._resolved)
        self._heat(self._heated)

    def _resolve(self, given):
        self._resolved = given
        other = self.resolution if given is self.baseline else self.baseline
        # (the same sum, whichever of the two is looked for)
        self.fill(other, resolution(self.read(given), self.read(self.frequency)))

    def _heat(self, given):
        self._heated = given
        kelvin = kelvin_in_beam(self.read(self.frequency) * 1e6, *map(self.read, self.axes))
        value = self.read(given, signed=True)  # (as Stokes Q, U and V are)
        if given is self.flux:
            self.fill(self.temperature, value * kelvin)
        else:
            self.fill(self.flux, value / kelvin)
        self.sum_up_by("{} Jy/beam is {} K", self.flux, self.temperature)

    def _take_frequency(self, frequency):
        self.frequency.setValue(_number(frequency))
        self._follow()

    def _take_beam(self, beam):
        for edit, value in zip(self.axes, beam or (None, None)):
            edit.setValue(_number(value))
        self._follow()


_beside = ThreadPoolExecutor(1, "sun-on-a-day")  # (one: the days that are typed come one after the other)


def _ask_for_the_sun(when):
    """The future that has the SunOn of ``when``. Where sunpy is loaded, as with any image
    that has a time, that is a matter of 50 ms. Else a process loads it, which takes a second
    or two: each of them, and the questions go round them."""
    if "sunpy.coordinates.sun" in sys.modules:
        return _beside.submit(sun_on, when)
    return series_pool.submit(sun_on.__module__, sun_on.__name__, when)


class _Sun(_Part):
    """The Sun on a day, seen from the Earth. It is worked out beside the window, while
    one of the parts that show something of it is open."""

    changed = pyqtSignal()  # ``sun`` and ``when`` are others
    _found = pyqtSignal(object, object)  # the time asked for, the future that has its SunOn

    def __init__(self, place):
        super().__init__(
            place, "The Sun on a day", "sun", "P, B0, L0", "How far away it is, how large it looks and how it is turned"
        )
        self.sun, self.when = None, None  # the SunOn that is shown, and its time
        self.shown_by = [self]
        self._asked = None  # the time of the one shown or on its way
        self._is_late = QTimer(self, singleShot=True, interval=LATE_MS)
        self._is_late.timeout.connect(lambda: self.found.setEnabled(False))
        self._found.connect(self._take)
        self.folded.connect(lambda _folded: self.look())

    def _make_rows(self):
        self.date = QLineEdit()
        self.date.setAccessibleName("Date and time")
        self.date.setPlaceholderText("YYYY-MM-DD HH:MM:SS")
        self.date.setToolTip("UTC, as YYYY-MM-DD HH:MM[:SS], or the day alone (Alt+Down: calendar)")
        self.date.textEdited.connect(self._typed)
        self.date.editingFinished.connect(self._write_day)
        attach_date_picker(self.date, self._typed, read=lambda _text: self._moment())
        self._day = now = datetime.now(timezone.utc).replace(tzinfo=None)  # (of a time that is typed alone)
        self.how = hint(TYPE_A_TIME)
        set_tone(self.how, "error")
        self.how.hide()
        of_image = self.of_image("time", self._written, self._take_time, example=now)
        self.add_row("Time (UTC)", self.date, note=stacked(self.how, of_image))
        names = {key: SUN_NAMES.get(key, key) for key in ("Distance", "Radius", "P", "B0", "L0")}
        self.found = self.add_results(
            {**names, "rotation": "Carrington rotation"},
            {
                **{key: f"{OF_THE_SUN[key]}.\n{_BY_SUNPY}" for key in names},
                "rotation": f"Its number, and how much of it has passed.\n{_BY_SUNPY}",
            },
        )
        self.why_not = hint("The Sun could not be worked out for that time")
        self.why_not.hide()
        self.body.addWidget(self.why_not)

    def _moment(self):
        """The time in the field, one alone of the day it had, or None if it says none."""
        typed = typed_time(self.date.text())
        when = typed and typed.on(self._day)
        self._day = when or self._day
        return when

    def _write_day(self):
        """A time that was typed alone, with its day."""
        typed = typed_time(self.date.text())
        if typed is not None and typed.day is None:
            self.date.setText(self._written(self._moment()))

    @staticmethod
    def _written(when):
        return when.strftime(TIME_FORMAT if isinstance(when, datetime) else DAY_FORMAT)

    def _take_time(self, when):
        self.date.setText(self._written(when) if when else "")
        self.date.setCursorPosition(0)
        self.look()

    def _typed(self, _text):
        self.from_image[0].let_go()
        self.look()

    def look(self):
        """Have the Sun worked out for the time in the field, if anybody is to see it."""
        if not self.made:
            return
        when = self._moment()
        unread = bool(self.date.text().strip()) and when is None
        set_tone(self.date, "error" if unread else None)
        self.how.setVisible(unread)
        self.sum_up(day_text(when) if when else "")
        if when is None:
            self._asked = None
            self._show(None, None)
        elif when != self._asked and any(part.is_open() for part in self.shown_by):
            self._asked = when
            self._is_late.start()
            try:
                job = _ask_for_the_sun(when)
            except Exception as e:  # (the program is being closed)
                logger.info("The Sun was not asked for: %s", e)
                return
            job.add_done_callback(lambda done: None if sip.isdeleted(self) else self._found.emit(when, done))

    def _take(self, when, done):
        if when != self._asked:
            return  # (another time is there by now)
        try:
            self._show(when, done.result())
        except Exception as e:
            logger.warning("The Sun could not be worked out for %s: %s", when, e)
            self._show(when, None)

    def _show(self, when, sun):
        """``sun`` is that of ``when``, or None: of no time, or it could not be worked out."""
        self.when, self.sun = when, sun
        self._is_late.stop()
        self.found.setEnabled(True)
        self.why_not.setVisible(when is not None and sun is None)
        said = {}
        if sun is not None:
            distance, radius = f"{sun.distance:.5f}", f"{sun.radius:.2f}"
            arcmin = f"arcsec ({sun.radius / 60:.2f} arcmin)"
            said = {  # what it is, the words after it, and what is copied
                "Distance": (distance, "au", f"{distance} au"),
                "Radius": (radius, arcmin, f"{radius} {arcmin}"),
                "P": (f"{sun.p:.2f}°", f"(to the {'west' if sun.p < 0 else 'east'} of celestial north)"),
                "B0": (f"{sun.b0:.2f}°", f"(with the {'south' if sun.b0 < 0 else 'north'} pole towards us)"),
                "L0": (f"{sun.l0:.2f}°", "of Carrington longitude"),
                "rotation": (f"{sun.rotation:.2f}", f"({sun.rotation % 1:.0%} of it has passed)"),
            }
        for key in ("Distance", "Radius", *SUN_NAMES, "rotation"):
            self.found.say(key, *said.get(key, ("",)))
        self.changed.emit()


class _Lengths(_Part):
    """Angles, and lengths at the distance of ``sun``, a _Sun."""

    def __init__(self, place, sun):
        super().__init__(
            place, "Lengths on the Sun", "lengths", "arcsec to km", "Between seconds of arc, km and solar radii"
        )
        self._sun = sun
        sun.shown_by.append(self)
        self.folded.connect(lambda _folded: sun.look())

    def _make_rows(self):
        self.angle = self.add_value("Angle", "arcsec", _LENGTH_TIP, self._measure, 1.0)
        self.length = self.add_value("Length", "km", _LENGTH_TIP, self._measure)
        self._day = hint()
        self.radii = self.add_value("In solar radii", "R☉", _LENGTH_TIP, self._measure, note=self._day)
        self._measured = self.angle
        self._sun.changed.connect(lambda: self._measure(self._measured))
        self._measure(self.angle)

    def _measure(self, given):
        self._measured = given
        when, sun = self._sun.when, self._sun.sun
        self._day.setText(f"At the Sun's distance on {day_text(when)}" if when else "")
        # (each edit, and how much of its unit a solar radius is)
        units = {self.angle: sun.radius if sun else math.nan, self.length: R_SUN_KM, self.radii: 1.0}
        radii = self.read(given, signed=True) / units[given]
        for edit, unit in units.items():
            if edit is not given:
                self.fill(edit, radii * unit)
        self.sum_up_by("{} arcsec is {} km", self.angle, self.length)


class _Field(_Part):
    """A magnetic field and the frequency with which electrons gyrate in it."""

    def __init__(self, place):
        super().__init__(
            place, "Magnetic field and gyrofrequency", "field", "G to MHz",
            "The frequency with which electrons go round in a magnetic field",
        )

    def _make_rows(self):
        self.strength = self.add_value("Field strength", "G", _GYRO_TIP, self._typed)
        self.frequency = self.edit("Gyrofrequency", "MHz", _GYRO_TIP, self._typed, figures=6)
        self.add_row(
            "Gyrofrequency", self.frequency,
            note=self.of_image("frequency", _mhz, self._take_frequency, example=GYRO_MHZ),
        )

    def _typed(self, given):
        self.from_image[0].let_go()
        self._gyrate(given)

    def _gyrate(self, given):
        value = self.read(given)
        if given is self.strength:
            self.fill(self.frequency, value * GYRO_MHZ)
        else:
            self.fill(self.strength, value / GYRO_MHZ)
        self.sum_up_by("{} G at {} MHz", self.strength, self.frequency)

    def _take_frequency(self, frequency):
        self.frequency.setValue(_number(frequency))
        self._gyrate(self.frequency)


class _Flux(_Part):
    """Solar flux units and Jansky."""

    def __init__(self, place):
        super().__init__(place, "Solar flux units", "sfu", "sfu to Jy", "Between solar flux units and Jansky")

    def _make_rows(self):
        self.sfu = self.add_value("In solar flux units", "sfu", _SFU_TIP, self._weigh, 1.0)
        self.jansky = self.add_value("In Jansky", "Jy", _SFU_TIP, self._weigh)
        self._weigh(self.sfu)

    def _weigh(self, given):
        value = self.read(given, signed=True)
        if given is self.sfu:
            self.fill(self.jansky, value * JANSKYS_IN_SFU)
        else:
            self.fill(self.sfu, value / JANSKYS_IN_SFU)
        self.sum_up_by("{} sfu is {} Jy", self.sfu, self.jansky)


class RadioCalculatorDialog(_KeepsItsSize, ReadingOrder, QDialog):
    """The calculator of the main window ``viewer``, whose image on the screen
    it goes by."""

    least = QSize(WIDE, 240)

    def __init__(self, viewer):
        super().__init__(viewer)
        self._viewer = viewer
        self.setWindowTitle(TITLE)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        column = QWidget()
        blocks = QVBoxLayout(column)
        blocks.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_L)
        blocks.setSpacing(SPACE_M)
        # (in its place before there is something on it: Qt goes through all that is on
        # what takes another place)
        self.page = ScrollPage(column, fades=True)
        whole.addWidget(self.page)
        self.says = hint()
        blocks.addWidget(self.says)

        pane = viewer.tab_widget.currentWidget()
        # (the corona as the plasma levels on the image have it)
        style = pane.solar_disk_style if pane is not None else {}
        self._corona = corona = _Corona(style.get("density_model", "Newkirk"), style.get("density_times", 1.0))
        self.plasma = _Plasma(column, corona)
        self.drift = _Drift(column, corona, lambda: viewer._launch_pipeline_tool("dynamic_spectrum_viewer"))
        self.beam, self.sun = _Beam(column), _Sun(column)
        self.lengths, self.field, self.flux = _Lengths(column, self.sun), _Field(column), _Flux(column)
        self.parts = (self.plasma, self.drift, self.beam, self.sun, self.lengths, self.field, self.flux)
        for part in self.parts:
            blocks.addWidget(part)
            self.page.follow(part)
            part.heading.pressed.connect(partial(self._make, part))  # (it may be opened before its turn comes)
        blocks.addStretch(1)

        self._image = None  # what the one looked at last says, a _Said
        self._look_soon = QTimer(self, singleShot=True, interval=LOOK_MS)
        self._look_soon.timeout.connect(self._look)
        viewer.pane_changed.connect(self._look_soon.start)
        self._look_at_the_screen()
        for part in self.parts:
            if part.is_open():
                self._make(part)
        self._make_the_rest = QTimer(self, interval=0)
        self._make_the_rest.timeout.connect(self._make_next)
        self.setFixedWidth(WIDE)
        self._open_as_left("calculator", (WIDE, HIGH))

    def showEvent(self, event):
        super().showEvent(event)
        self._make_the_rest.start()

    def _make_next(self):
        """The window is there: now the rows of those that are folded, one after the other."""
        part = next((part for part in self.parts if not part.made), None)
        if part is None:
            self._make_the_rest.stop()
        else:
            self._make(part)

    def _make(self, part):
        if part.made:
            return
        part.make()
        for line in part.from_image:
            line.asked.connect(lambda line=line: self._take(line))
            line.offer(self._image)

    # ------------------------------------------------------------- the image
    def _look(self):
        """What the image that is open says of itself is in the fields, but for those
        in which something else was typed."""
        pane = self._viewer.tab_widget.currentWidget()
        image = _Said()
        if pane is not None and pane.current_image_data is not None:
            name = os.path.basename(str(pane.image_on_screen()[0] or "").rstrip("/")) or "The image"
            beam = beam_shape(pane.psf) if pane.psf else None
            image = _Said(name, pane.image_frequency(), beam and beam[:2], pane._observation_datetime())
        if image == self._image:
            return
        self._image = image
        examples = "" if image.name else "No image is open: these are examples. "
        self.says.setText(f"{examples}Type any value, the others follow")
        for part in self.parts:
            for line in part.from_image:
                line.offer(image)

    def _look_at_the_screen(self):
        """As ``_look``, of the image that is on the screen: while images are played the
        pane has another one open."""
        pane = self._viewer.tab_widget.currentWidget()
        if pane is not None and pane.current_image_data is not None:
            pane.page.player.hold()
        self._look()

    def _take(self, line):
        """The field over the ``line`` has what the image on the screen says again."""
        self._look_at_the_screen()
        line.take()
