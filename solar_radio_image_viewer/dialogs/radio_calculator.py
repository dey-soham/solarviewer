"""
The Solar radio calculator: the small sums of solar radio astronomy, in a
window beside the image. Of values that follow from one another each can be
typed, and the others follow; a button beside each copies it.

The sums are in processing/plasma.py, radio_calculator.py and maps.py.
"""

import math
import os
import re
from datetime import datetime, timezone

from PyQt5.QtCore import QEvent, QObject, QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..processing.maps import beam_arcsec, kelvin_in_beam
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
from ..ui.busy import busy
from ..ui.date_picker import TIME_FORMAT, attach_date_picker
from ..ui.errors import IMAGE_NEEDED
from ..ui.geometry import fit_to_screen
from ..ui.icons import launcher_icon
from ..ui.styles import SPACE_M, SPACE_S, set_hand_cursor, set_mono, set_tone, themed
from ..ui.widgets import ElidedLabel, NumberEdit, button_bar, dialog_layout, inline_unit, segmented
from .form import field_label, form_block, readable_number
from .solar_disk_style import density_model_combo, density_times_spin

LONGEST = "Brightness temperature"  # of the rows' names: their fields line up on all tabs
COPY_ICON, COPY_WIDTH = 15, 30  # a copy button's icon, and its own width
DAY_FORMAT = "%Y-%m-%d"
# The sums take values from here to here: far more than there are in radio
# astronomy, and none of their results is too large for a number
LEAST, MOST = 1e-30, 1e30
_BEGUN = re.compile(r"[+-]?\d*\.?\d*([eE][+-]?\d*)?")  # a number, or what is typed on the way to one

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
    "How fast the source moves along the radius if this is {}:\n"
    "(h₂ - h₁) / (t₂ - t₁), h the heights the frequencies come from in the model.\n"
    "As the drift tool of the dynamic spectrum viewer has it"
)
_LENGTH_TIP = "At the Sun's distance on the date above, by its radius: 1 R☉ is 695,700 km (IAU 2015 Resolution B3)"
_BY_SUNPY = "By sunpy, from the centre of the Earth"


def _rows(layout, title=None, copied=True):
    """A block of rows in ``layout``: a name, what it is of and, if the rows
    are to be ``copied``, a button; the fields end alike with and without.
    Returns the grid."""
    grid = form_block(layout, title, longest=LONGEST)
    # (a column with nothing in it has no space before it)
    grid.setColumnMinimumWidth(2, COPY_WIDTH if copied else COPY_WIDTH + SPACE_M)
    return grid


def _listed(names):
    """"frequency, beam and date"."""
    return " and ".join([", ".join(names[:-1]), names[-1]] if names[1:] else names)


def _either(options, chosen):
    """Buttons side by side, one of them on: ``options`` are (number, name,
    tooltip). ``chosen()`` is called when another is pressed. Returns (their
    widget, their group: its checkedId() is the number of the one on)."""
    group, buttons = QButtonGroup(), []
    for number, name, tip in options:
        button = QPushButton(name)
        button.setCheckable(True)
        button.setAutoDefault(False)  # (Enter in a field presses nothing)
        button.setToolTip(tip)
        group.addButton(button, number)
        buttons.append(button)
    buttons[0].setChecked(True)
    group.idClicked.connect(lambda _number: chosen())
    widget = segmented(buttons, stretch=True)
    group.setParent(widget)
    return widget, group


class _Corona(QObject):
    """The density model and how many times as dense the corona is: one
    choice for the tabs that go by it, shown on each."""

    changed = pyqtSignal()

    def __init__(self, model, times):
        super().__init__()
        self.name, self.times = model, times

    @property
    def model(self):
        return MODELS[self.name]

    def controls(self):
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        combo, spin = density_model_combo(self.name), density_times_spin(self.times)
        combo.currentIndexChanged.connect(lambda _index: self._choose(combo.currentData(), self.times))
        spin.valueChanged.connect(lambda times: self._choose(self.name, times))
        self.changed.connect(lambda: combo.setCurrentIndex(combo.findData(self.name)))
        self.changed.connect(lambda: spin.setValue(self.times))
        row.addWidget(combo, 1)
        row.addWidget(spin)
        return row

    def _choose(self, name, times):
        if (name, times) != (self.name, self.times):
            self.name, self.times = name, times
            self.changed.emit()


class _Page(QWidget):
    """A tab: values in rows under headings, a button beside each that
    copies it. ``copied`` says what was copied."""

    copied = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, SPACE_M, 0, 0)
        self._layout.setSpacing(SPACE_M)
        self._grid = None
        self._copiers = {}  # what shows a value -> its button
        self._unread = set()  # the fields that hold no value the sums take

    def heading(self, title, copied=True):
        """The rows that follow are under ``title`` (see _rows)."""
        self._grid = _rows(self._layout, title, copied)

    def add(self, name, content, tip=""):
        """A row of ``content``, a widget or a layout. Returns its number."""
        row = self._grid.rowCount()
        label = field_label(name)
        label.setToolTip(tip)
        self._grid.addWidget(label, row, 0)
        (self._grid.addWidget if isinstance(content, QWidget) else self._grid.addLayout)(content, row, 1)
        return row

    def edit(self, name, unit, tip, typed, value=math.nan, figures=4):
        """A field for a number; ``typed()`` is called as the user types."""
        edit = NumberEdit(value, figures=figures)
        edit.setAccessibleName(name)
        edit.setToolTip(tip)
        if unit:
            inline_unit(edit, unit)
        edit.textEdited.connect(lambda _text: typed())
        # (text that is no number goes back to the last one as the field is left)
        edit.editingFinished.connect(lambda: typed() if edit in self._unread else None)
        return edit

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
        if edit in self._copiers:
            self._can_copy(edit, taken)
        return value if taken else math.nan

    def number(self, name, unit, tip, typed, value=math.nan, figures=4):
        """A row with one :meth:`edit`, and a button to copy it."""
        edit = self.edit(name, unit, tip, typed, value, figures)
        self._copier(self.add(name, edit, tip), name, edit, lambda: f"{edit.text()} {unit}")
        # (Tab goes from field to field: what is in one is copied with Ctrl+C)
        self._copiers[edit].setFocusPolicy(Qt.ClickFocus)
        return edit

    def result(self, name, tip):
        """A row that says a value, and a button to copy it."""
        label = QLabel()
        label.setObjectName("Mono")
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        label.setToolTip(tip)
        self._copier(self.add(name, label, tip), name, label, label.text)
        return label

    def _copier(self, row, name, shown, text):
        button = QPushButton()
        button.setObjectName("IconOnlyNBGButton")
        button.setAutoDefault(False)
        button.setIconSize(QSize(COPY_ICON, COPY_ICON))
        button.setFixedWidth(COPY_WIDTH)
        button.setAccessibleName(f"Copy: {name}")
        button.clicked.connect(lambda: self._copy(text()))
        themed(button, lambda _palette: button.setIcon(launcher_icon("copy.svg", COPY_ICON)))
        self._grid.addWidget(button, row, 2)
        self._copiers[shown] = button

    def _copy(self, text):
        QApplication.clipboard().setText(text)
        self.copied.emit(text)

    def fill(self, edit, value, instead=""):
        """Show ``value`` in ``edit``; where it is NaN, ``instead``."""
        edit.setValue(value)
        edit.setPlaceholderText(instead)
        set_tone(edit, None)
        self._unread.discard(edit)
        self._can_copy(edit, not math.isnan(value))

    def say(self, label, text, instead="—"):
        """Show ``text`` as a result; where there is none, ``instead``."""
        label.setText(text or instead)
        self._can_copy(label, bool(text))

    def _can_copy(self, shown, something):
        button = self._copiers[shown]
        button.setEnabled(something)
        button.setToolTip("Copy it with its unit" if something else "There is no value to copy")


class _Plasma(_Page):
    """Plasma frequency, density and height; field and gyrofrequency."""

    def __init__(self, corona):
        super().__init__()
        self._corona = corona
        self.heading("Plasma emission")
        self.add("Model", corona.controls())
        emission, self._emission = _either(
            (
                (1, "Fundamental", "Emission at the plasma frequency (F)"),
                (2, "Harmonic", "Emission at twice the plasma frequency (H)"),
            ),
            self._follow,
        )
        self.add("Emission", emission)
        self.frequency = self.number(
            "Frequency", "MHz", f"Of the emission. The plasma frequency is 8.98 kHz × √n ({FORMULARY})",
            lambda: self._follow(self.frequency), 100.0, figures=6,
        )
        self.density = self.number("Electron density", "cm⁻³", _DENSITY_TIP, lambda: self._follow(self.density))
        self.height = self.number(
            "Height", "R☉", "From the Sun's centre, where the model has that density", lambda: self._follow(self.height)
        )
        self.altitude = self.number(
            "Above the surface", "Mm", "The same height from the photosphere", lambda: self._follow(self.altitude)
        )
        self._given = self.frequency
        self.heading("Magnetic field")
        self.field = self.number("Field strength", "G", _GYRO_TIP, lambda: self._gyrate(self.field), 1.0)
        self.gyration = self.number(
            "Gyrofrequency", "MHz", _GYRO_TIP, lambda: self._gyrate(self.gyration), figures=6
        )
        self._layout.addStretch()
        corona.changed.connect(self._follow)
        self._follow()
        self._gyrate(self.field)

    def _follow(self, given=None):
        """Work out what follows from the value ``given``, or if it is the
        model or the emission that changed, from the one given last."""
        given = self._given = given or self._given
        model, times, harmonic = self._corona.model, self._corona.times, self._emission.checkedId()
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
        height = math.nan if height is None else height
        for edit, value, words in (
            (self.frequency, harmonic * plasma_frequency(density), ""),
            (self.density, density, ""),
            (self.height, height, instead),
            (self.altitude, (height - 1) * R_SUN_KM / 1000, instead),
        ):
            if edit is not given:
                self.fill(edit, value, words)

    def _gyrate(self, given):
        other = self.gyration if given is self.field else self.field
        value = self.read(given)
        self.fill(other, value * GYRO_MHZ if given is self.field else value / GYRO_MHZ)

    def take_frequency(self, frequency):
        self.frequency.setValue(frequency)
        self._follow(self.frequency)
        self.gyration.setValue(frequency)
        self._gyrate(self.gyration)


class _Drift(_Page):
    """How fast the source of a drifting burst moves."""

    TWO_POINTS, RATE = 0, 1

    def __init__(self, corona):
        super().__init__()
        self._corona = corona
        self.heading("Burst")
        way, self._way = _either(
            (
                (self.TWO_POINTS, "Two points", "The time and the frequency of two points on the burst"),
                (self.RATE, "A rate", "How fast its frequency changes, and where"),
            ),
            self._follow,
        )
        self.add("Drift from", way)
        self._ways = QStackedWidget()  # (the rows of each way, across the grid)
        self._grid.addWidget(self._ways, self._grid.rowCount(), 0, 1, 3)
        grids = []
        for names in (("Start", "End"), ("Drift rate", "At")):
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            grids.append(_rows(page_layout, copied=False))
            for row, name in enumerate(names):
                grids[-1].addWidget(field_label(name), row, 0)
            self._ways.addWidget(page)
        self.times, self.frequencies = [], []
        for row, (name, time, frequency) in enumerate((("Start", "13:25:00", 80.0), ("End", "13:25:05", 40.0))):
            edit = QLineEdit(time)
            edit.setPlaceholderText("HH:MM:SS")
            edit.setAccessibleName(f"{name}: time")
            edit.setToolTip("As it is read off a spectrum, 13:25:10.5, or in seconds")
            edit.textEdited.connect(lambda _text: self._follow())
            at = self.edit(f"{name}: frequency", "MHz", "The burst's frequency then", self._follow, frequency, 6)
            pair = QHBoxLayout()
            pair.setSpacing(SPACE_S)
            pair.addWidget(edit, 1)
            pair.addWidget(at, 1)
            grids[0].addLayout(pair, row, 1)
            self.times.append(edit)
            self.frequencies.append(at)
        self.rate = self.edit(
            "Drift rate", "MHz/s", "Negative for a burst that drifts down in frequency", self._follow, -10.0
        )
        self.frequency = self.edit(
            "At", "MHz", "The frequency at which it drifts so fast", self._follow, 60.0, 6
        )
        for row, edit in enumerate((self.rate, self.frequency)):
            grids[1].addWidget(edit, row, 1)

        self.heading("Speed of the source")
        self.add("Model", corona.controls())
        self.found_rate = self.result("Drift rate", "The change in frequency over the time it took")
        self.speeds = {
            number: self.result(name, _SPEED_TIP.format(f"{name.lower()} emission"))
            for number, _letter, name in HARMONICS
        }
        self._layout.addStretch()
        corona.changed.connect(self._follow)
        self._follow()

    def _follow(self):
        """Work the speeds out of the points or the rate, whichever is chosen."""
        way = self._way.checkedId()
        self._ways.setCurrentIndex(way)
        corona = self._corona
        if way == self.RATE:
            rate, frequency = self.read(self.rate, signed=True), self.read(self.frequency)
            speeds = {
                number: drift_speed(rate, frequency, number, corona.name, corona.times) for number in self.speeds
            }
        else:
            frequency, end = map(self.read, self.frequencies)
            seconds = seconds_between(*(edit.text() for edit in self.times))
            if seconds is not None and not LEAST <= abs(seconds) <= MOST:
                seconds = 0.0
            for edit in self.times:  # (both if it is the time between them that is wrong)
                set_tone(edit, "error" if seconds == 0 or seconds_of(edit.text()) is None else None)
            drift = drift_rate(0.0, frequency, seconds or 0.0, end, corona.name, corona.times)
            rate, speeds = drift["rate"], {1: drift["v_f"], 2: drift["v_h"]}
        none = math.isnan(rate) or math.isnan(frequency)
        self.say(self.found_rate, "" if none else f"{readable_number(rate)} MHz/s")
        for number, label in self.speeds.items():
            speed = speeds[number]
            self.say(label, "" if none or speed is None else speed_text(speed), "—" if none else speed_text(None))

    def take_frequency(self, frequency):
        self.frequency.setValue(frequency)
        self._follow()


class _Beam(_Page):
    """Baseline and resolution; flux density in a beam and temperature; sfu."""

    def __init__(self):
        super().__init__()
        self.heading("Observation", copied=False)
        self.frequency = self.edit("Frequency", "MHz", "Of the observation", self._follow, 100.0, 6)
        self.add("Frequency", self.frequency)
        self.axes = [
            self.edit(f"Beam: {name} axis", unit, f"The {name} axis of the restoring beam, at half its maximum",
                      self._follow, 60.0)
            for name, unit in (("major", ""), ("minor", "arcsec"))
        ]
        beam = QHBoxLayout()
        beam.setSpacing(SPACE_S)
        beam.addWidget(self.axes[0], 1)
        beam.addWidget(QLabel("×"))
        beam.addWidget(self.axes[1], 1)
        self.add("Beam", beam)

        self.heading("Resolution")
        self.baseline = self.number(
            "Baseline", "km", _RESOLUTION_TIP, lambda: self._resolve(self.baseline), 3.0
        )
        self.resolution = self.number("Resolution", "arcsec", _RESOLUTION_TIP, lambda: self._resolve(self.resolution))
        self.heading("Brightness")
        self.flux = self.number("Flux density", "Jy/beam", _KELVIN_TIP, lambda: self._heat(self.flux), 1.0)
        self.temperature = self.number(
            "Brightness temperature", "K", _KELVIN_TIP, lambda: self._heat(self.temperature)
        )
        self.heading("Solar flux units")
        self.jansky = self.number("Flux density", "Jy", _SFU_TIP, lambda: self._weigh(self.jansky))
        self.sfu = self.number("In solar flux units", "sfu", _SFU_TIP, lambda: self._weigh(self.sfu), 1.0)
        self._layout.addStretch()
        self._resolved, self._heated = self.baseline, self.flux  # (those given last)
        self._follow()
        self._weigh(self.sfu)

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

    def _weigh(self, given):
        value = self.read(given, signed=True)
        if given is self.sfu:
            self.fill(self.jansky, value * JANSKYS_IN_SFU)
        else:
            self.fill(self.sfu, value / JANSKYS_IN_SFU)

    def take_frequency(self, frequency):
        self.frequency.setValue(frequency)
        self._follow()

    def take_beam(self, major, minor):
        for edit, value in zip(self.axes, (major, minor)):
            edit.setValue(value)
        self._follow()


class _Sun(_Page):
    """The Sun on a date, and lengths at its distance."""

    def __init__(self):
        super().__init__()
        self.heading("Date", copied=False)
        self.date = set_mono(QLineEdit(datetime.now(timezone.utc).strftime(TIME_FORMAT)), small=True)
        self.date.setAccessibleName("Date and time")
        self.date.setToolTip("UTC, as YYYY-MM-DD HH:MM[:SS], or the day alone (Alt+Down: calendar)")
        self.date.textEdited.connect(self._work_out)
        attach_date_picker(self.date, self._work_out)
        self.add("UTC", self.date)
        self.heading("Seen from the Earth")
        self.distance = self.result("Distance", _BY_SUNPY)
        self.radius = self.result("Angular radius", f"{_BY_SUNPY}: the size of the solar disk on an image")
        self.p = self.result(
            "P", f"The position angle of the Sun's north pole, from celestial north to the east.\n{_BY_SUNPY}"
        )
        self.b0 = self.result("B0", f"The heliographic latitude of the centre of the disk.\n{_BY_SUNPY}")
        self.l0 = self.result("L0", f"The Carrington longitude of the centre of the disk.\n{_BY_SUNPY}")
        self.rotation = self.result("Carrington rotation", f"Its number, and how much of it has passed.\n{_BY_SUNPY}")
        self.heading("Lengths on the Sun")
        self.angle = self.number("Angle", "arcsec", _LENGTH_TIP, lambda: self._measure(self.angle), 1.0)
        self.length = self.number("Length", "km", _LENGTH_TIP, lambda: self._measure(self.length))
        self.radii = self.number("In solar radii", "R☉", _LENGTH_TIP, lambda: self._measure(self.radii))
        self._layout.addStretch()
        self._sun = None  # of the date shown, once it was worked out
        self._measured = self.angle

    def showEvent(self, event):
        super().showEvent(event)
        if self._sun is None:  # (sunpy takes a while to load: not for the other tabs)
            with busy(parent=self):
                self._work_out()

    def _moment(self):
        """The date typed, or None if it is not one."""
        text = self.date.text().strip().replace("T", " ")
        for form in (TIME_FORMAT, f"{TIME_FORMAT}.%f", "%Y-%m-%d %H:%M", DAY_FORMAT):
            try:
                return datetime.strptime(text, form)
            except ValueError:
                continue
        return None

    def _work_out(self, _text=None):
        when = self._moment()
        set_tone(self.date, None if when else "error")
        sun = self._sun = sun_on(when) if when else None
        for label, text in (
            (self.distance, sun and f"{sun.distance:.5f} au"),
            (self.radius, sun and f"{sun.radius:.2f} arcsec ({sun.radius / 60:.2f} arcmin)"),
            (self.p, sun and f"{sun.p:.2f}°"),
            (self.b0, sun and f"{sun.b0:.2f}°"),
            (self.l0, sun and f"{sun.l0:.2f}°"),
            (self.rotation, sun and f"{sun.rotation:.2f}"),
        ):
            self.say(label, text)
        self._measure(self._measured)

    def _measure(self, given):
        self._measured = given
        radius = self._sun.radius if self._sun else math.nan
        # (each edit, and how much of its unit a solar radius is)
        units = {self.angle: radius, self.length: R_SUN_KM, self.radii: 1.0}
        radii = self.read(given, signed=True) / units[given]
        for edit, unit in units.items():
            if edit is not given:
                self.fill(edit, radii * unit)

    def take_date(self, when):
        """``when`` is a datetime, or a date where the time is not known."""
        self.date.setText(when.strftime(TIME_FORMAT if isinstance(when, datetime) else DAY_FORMAT))
        self.date.setCursorPosition(0)
        self._sun = None
        if self.isVisible():
            self._work_out()


class RadioCalculatorDialog(QDialog):
    """The calculator of the main window ``viewer``: the image shown there
    fills in its values, at first and when it is asked for."""

    def __init__(self, viewer):
        super().__init__(viewer)
        self._viewer = viewer
        self.setWindowTitle("Solar radio calculator")
        pane = viewer.tab_widget.currentWidget()
        # (the corona as the plasma levels on the image have it)
        style = pane.solar_disk_style if pane is not None else {}
        self._corona = _Corona(style.get("density_model", "Newkirk"), style.get("density_times", 1.0))
        self.plasma, self.drift = _Plasma(self._corona), _Drift(self._corona)
        self.beam, self.sun = _Beam(), _Sun()
        layout = dialog_layout(self)
        self.tabs = QTabWidget()
        for page, name, tip in (
            (self.plasma, "Plasma", "Plasma frequency, electron density and height; magnetic field and gyrofrequency"),
            (self.drift, "Drift", "The speed of the source of a burst that drifts in frequency"),
            (self.beam, "Beam", "Baseline and resolution; Jy/beam and K; Jy and sfu"),
            (self.sun, "Sun", "The Sun's distance, size and angles on a date; arcsec, km and solar radii"),
        ):
            page.copied.connect(lambda text: self._line.setFullText(f"Copied: {text}"))
            self.tabs.addTab(page, name)
            self.tabs.setTabToolTip(self.tabs.count() - 1, tip)
        layout.addWidget(self.tabs, 1)
        self._line = ElidedLabel("Type any value: what follows from it is worked out", "Meta")
        layout.addWidget(self._line)
        box, buttons = button_bar(
            secondary=("Close", self.close), extras=[("From the image", self.fill_from_image)]
        )
        self.image_button = buttons["From the image"]
        layout.addWidget(box)
        set_hand_cursor(self)
        # (small, to stand beside the image)
        fit_to_screen(self, self.minimumSizeHint().width(), self.sizeHint().height())
        if self._offer_image():
            self.fill_from_image()

    def event(self, event):
        # The image may be another one by the time somebody comes back here
        if event.type() in (QEvent.WindowActivate, QEvent.Enter):
            self._offer_image()
        return super().event(event)

    def _offer_image(self):
        """Whether there is an image; the button that takes its values says
        whose they are, or is greyed."""
        pane = self._viewer.tab_widget.currentWidget()
        there = pane is not None and pane.current_image_data is not None
        self.image_button.setEnabled(there)
        self.image_button.setToolTip(
            f"Fill in the frequency, the beam and the date of {self._name(pane)}" if there else IMAGE_NEEDED
        )
        return there

    @staticmethod
    def _name(pane):
        return os.path.basename(str(pane.image_on_screen()[0] or "").rstrip("/")) or "the image"

    def fill_from_image(self):
        """The frequency, the beam and the date of the image shown, as many
        of them as it says, on every tab that has a place for them."""
        pane = self._viewer.tab_widget.currentWidget()
        pane.page.player.hold()  # (the pane may show another than its own while images are played)
        frequency, when = pane.image_frequency(), pane._observation_datetime()
        beam = beam_arcsec(pane.psf) if pane.psf else None
        if frequency is not None:
            for page in (self.plasma, self.drift, self.beam):
                page.take_frequency(frequency)
        if beam is not None:
            self.beam.take_beam(*beam)
        if when is not None:
            self.sun.take_date(when)
        facts = {"frequency": frequency, "beam": beam, "date": when}
        said = [name for name, fact in facts.items() if fact is not None]
        unsaid = _listed([f"no {name}" for name in facts if name not in said])
        image = self._name(pane)
        if not said:
            words = f"{image} says {unsaid}"
        else:
            words = f"{_listed(said).capitalize()} of {image}" + (f" · it says {unsaid}" if unsaid else "")
        self._line.setFullText(words)
