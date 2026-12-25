"""
What the pages of the Time series window have in common: a plot, beside it a
narrow column of controls with the list of the curves, and in the plot's place,
while there is nothing to show, what to do about it.
"""

import os
from collections import Counter
from itertools import zip_longest
from typing import Callable, NamedTuple, Optional

import numpy as np
from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.form import readable_number
from ..pipeline.spectra_common import clock, digits_apart, utc
from ..processing.colour_mixing import palette as colours_in_order
from ..processing.series import QUANTITIES
from ..processing.stokes import uses_rms
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, theme_manager
from ..ui.widgets import ScrollPage, empty_note, empty_page, kicker, kicker_row, segmented
from ..version import __version__
from .output import Column

SIDE = 252  # px, the column of controls
WHOLE = "whole"  # the key of the whole image's curve

# What of a region a page can show, by its name in QUANTITIES, and what a menu
# says of it
TIPS = {
    "max": "The highest value",
    "mean": "The mean of the values",
    "flux": "The sum of the values over the area of the beam",
    "tb": "The temperature the highest value stands for, by the beam and the frequency",
    "rms": "The root mean square of the values",
    "min": "The lowest value",
    "noise": "The RMS of the RMS box: the whole image's, whatever the region",
    "snr": "The highest value over the noise",
    "x_peak": "Where the highest value is: its column in the image",
    "y_peak": "Where the highest value is: its row in the image",
}


# What some of them need, which not all images have
NEEDS = {
    "flux": "values in Jy/beam, Jy/pixel or K, and the size of the beam",
    "tb": "values in Jy/beam, the size of the beam and the frequency",
    "snr": "noise in the RMS box",
}


class Missing(NamedTuple):
    """Why a page has nothing to show, and what the user can do."""

    note: str
    button: str = ""
    does: Optional[Callable] = None


def frequency_colours(count, on_white=None):
    """A colour for each of ``count`` frequencies, from red for the lowest to
    blue, as a composite image has them; darker on white (None: in the light
    theme)."""
    colours = [QColor(colour) for colour in colours_in_order(count)]
    if on_white if on_white is not None else not theme_manager.is_dark:
        colours = [_dark_enough(colour) for colour in colours]
    return [colour.name() for colour in colours]


def images(count):
    """"59 images"."""
    return f"{count:,} image{'' if count == 1 else 's'}"


def _column(name):
    """The name of a file's column: "region_1_flux_density"."""
    return name.lower().replace(" ", "_")


def _dark_enough(colour):
    """``colour``, darkened until a thin line of it shows on white."""
    while 1.05 / (_luminance(colour) + 0.05) < 3:
        colour = colour.darker(106)
    return colour


def _luminance(colour):
    channels = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in colour.getRgbF()[:3])
    return sum(weight * c for weight, c in zip((0.2126, 0.7152, 0.0722), channels))


def choice(options, chosen):
    """Buttons side by side, one of them on: ``options`` are (value, name,
    tooltip). ``chosen(value)`` is called when another is pressed. Returns
    (their widget, their buttons by value)."""
    group, buttons = QButtonGroup(), {}
    for value, name, tip in options:
        button = buttons[value] = QPushButton(name)
        button.setCheckable(True)
        button.setAutoDefault(False)
        button.setToolTip(tip)
        button.setChecked(len(buttons) == 1)
        button.clicked.connect(lambda _on, value=value: chosen(value))
        group.addButton(button)
    widget = segmented(list(buttons.values()), stretch=True)
    group.setParent(widget)
    return widget, buttons


def _line_icon(curve):
    """The line ``curve`` is drawn with, as a key to it."""
    ratio, size = 2, QSize(18, 14)
    pixmap = QPixmap(size * ratio)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(curve.colour), 2.4)
    pen.setCapStyle(Qt.FlatCap if curve.dashed else Qt.RoundCap)
    if curve.dashed:
        pen.setDashPattern([2, 1.2])
    painter.setPen(pen)
    painter.drawLine(2, 7, 16, 7)
    painter.end()
    return QIcon(pixmap)


class CurveList(QWidget):
    """The curves of a plot by their names: a tick shows or hides each, and
    at the right is its value at the image on screen."""

    def __init__(self, toggled):
        super().__init__()
        self._toggled = toggled  # called with the key of a curve
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        head, self.where = kicker_row("Curves")
        layout.addWidget(head)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(2)
        layout.addLayout(self._rows)
        self._made = []  # (box, value, what else is known of it) of each row there is

    def show_curves(self, entries):
        """``entries``: (key, curve, whether it is shown) of each."""
        while len(self._made) < len(entries):
            self._add_row()
        for at, (box, _value, _note) in enumerate(self._made):
            there = at < len(entries)
            box.parentWidget().parentWidget().setVisible(there)
            if not there:
                continue
            key, curve, on = entries[at]
            box.key = key
            box.setText(curve.name)
            box.setIcon(_line_icon(curve))
            box.setToolTip(f"Show or hide the curve of {curve.name[0].lower()}{curve.name[1:]}")
            box.blockSignals(True)
            box.setChecked(on)
            box.blockSignals(False)

    def show_values(self, where, texts, notes=()):
        """``texts``, the value of each curve, are those at ``where``;
        ``notes`` stand under them."""
        self.where.setText(where)
        for (_box, value, note), text, more in zip_longest(self._made, texts, notes, fillvalue=""):
            value.setText(text)
            note.setText(more)
            note.setVisible(bool(more))

    def _add_row(self):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        box = QCheckBox()
        box.setIconSize(QSize(18, 14))
        box.toggled.connect(lambda _on: self._toggled(box.key))
        value, note = QLabel(), QLabel()
        value.setObjectName("Mono")
        value.setToolTip("Its value in the image on screen")
        note.setObjectName("Meta")
        note.setAlignment(Qt.AlignRight)
        note.hide()
        layout.addWidget(box)
        layout.addStretch()
        layout.addWidget(value)
        whole = QWidget()
        column = QVBoxLayout(whole)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(row)
        column.addWidget(note)
        self._rows.addWidget(whole)
        self._made.append((box, value, note))


class Page(QWidget):
    """One way to look at what the images measure. The window has a button
    for each (``name``, ``tip``), and asks it for its ``table``."""

    name = tip = ""
    # What there is to choose from: {name: (what it is called, what a menu says of it)}
    quantities = {name: (QUANTITIES[name].label, tip) for name, tip in TIPS.items()}
    turned_to = pyqtSignal(str)  # the user wants the page of that name
    changed = pyqtSignal()  # the user has chosen something else to see on this one

    def __init__(self, model, plot):
        super().__init__()
        self.model, self.plot = model, plot
        self.hidden = set()  # keys of the curves that are not shown
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_L)
        self._stack = QStackedWidget()
        self._note = empty_note("")
        self._remedy = QPushButton()
        self._remedy.setAutoDefault(False)
        self._remedy.clicked.connect(lambda: self._missing.does())
        self._stack.addWidget(plot)
        self._stack.addWidget(empty_page(self._note, self._remedy))
        layout.addWidget(self._stack, 1)
        self._missing = None

        self.controls = QWidget()
        column = self._column = QVBoxLayout(self.controls)
        column.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        column.setSpacing(SPACE_M)
        self.quantity_box = QComboBox()
        self.quantity_box.setAccessibleName("Quantity")
        for name, (label, tip) in self.quantities.items():
            self.quantity_box.addItem(label, name)
            self.quantity_box.setItemData(self.quantity_box.count() - 1, tip, Qt.ToolTipRole)
        self.quantity_box.activated.connect(lambda _index: self._quantity_chosen())
        column.addWidget(kicker("Quantity"))
        column.addWidget(self.quantity_box)
        self.build_controls(column)
        self.follow_switch = QCheckBox("Regions follow the Sun")
        self.follow_switch.setObjectName("Switch")
        self.follow_switch.toggled.connect(model.choose_follow)
        column.addWidget(self.follow_switch)
        self.list = CurveList(self._toggle)
        column.addWidget(self.list)
        column.addStretch()
        side = QFrame()
        side.setObjectName("SidePanel")
        side.setFixedWidth(SIDE)
        box = QVBoxLayout(side)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(ScrollPage(self.controls))
        layout.addWidget(side)
        self.quantity_box.setToolTip(self.quantities[self.quantity][1])

    # ------------------------------------------------ for each page to say
    def build_controls(self, column):
        """Add this page's own controls to the ``column``."""

    def missing(self):
        """Why there is nothing to show (Missing), or None."""
        model = self.model
        if model.subject.why == "none":
            return Missing("Open an image to measure the images of its folder.", "Open image…", self._open_image)
        if model.subject.why == "server":
            return Missing(
                "Images on a server cannot be measured. Download the folder and open one of its images here.",
                "Open image…", self._open_image,
            )
        return None

    def channels(self):
        """Which channels of a cube it shows, besides the one on screen
        (Model.want_channels)."""
        return None

    def has_numbers(self):
        """Whether there is anything to take along."""
        return not self._missing and any(np.isfinite(curve.values).any() for curve in self.plot.curves)

    # ------------------------------------------------------- what it shows
    @property
    def quantity(self):
        return self.quantity_box.currentData()

    @property
    def label(self):
        """What the quantity shown is called."""
        return self.quantities[self.quantity][0]

    def _quantity_chosen(self):
        self.quantity_box.setToolTip(self.quantities[self.quantity][1])
        self.show_anew()

    def show_anew(self):
        """The user has chosen something else to see."""
        self.renew()
        self.changed.emit()

    def renew(self):
        """There may be something else to show."""
        self._missing = self.missing()
        self.controls.setEnabled(not self._missing)
        self.model.want_channels(self.channels())
        self.grow()

    def grow(self):
        """More is known of what is shown."""
        self._show_follow()
        self.draw()
        instead = self._missing or self._unknown()
        self._stack.setCurrentIndex(1 if instead else 0)
        if instead:
            self._note.setText(instead.note)
            self._remedy.setText(instead.button)
            self._remedy.setVisible(bool(instead.button))

    def _unknown(self):
        """What to say where no image has the quantity chosen, or None."""
        if self.model.series is None or self.quantity not in NEEDS or not self.model.lacks(self.quantity):
            return None
        return Missing(f"These images have no {self.label.lower()}: it takes {NEEDS[self.quantity]}.")

    def draw(self):
        """The curves, as far as they are known."""

    def move(self):
        """Another image is on the viewer's screen."""

    def _toggle(self, key):
        """The curve ``key`` is shown from now on, or hidden."""
        self.hidden ^= {key}
        self.show_anew()

    def _show_follow(self):
        """Whether the regions follow the Sun, and why they cannot."""
        why = self.model.why_not_follow()
        switch = self.follow_switch
        switch.blockSignals(True)
        switch.setChecked(self.model.follow and not why)
        switch.blockSignals(False)
        switch.setEnabled(not why)
        switch.setToolTip(
            why or "The Sun moves through images in RA and Dec: each region is measured where it was\n"
            "drawn on the Sun. Off, it stays at the same pixels. The Sun's own rotation is not followed"
        )

    def _open_image(self):
        pane = self.model.pane
        if pane is not None:
            pane.select_file_or_directory()

    # ------------------------------------------------- what of it is written down
    def sheet(self, all_quantities=False):
        """The numbers shown (output.Sheet), or those of every quantity."""

    def drawing(self):
        """The curves shown (output.Drawing), for a figure."""

    def stem(self):
        """What a file of it is called, without its extension."""
        folder = os.path.basename(self.model.folder) or "images"
        return "_".join([folder, *f"{self.name} {self.label}".lower().split()])

    def said_first(self, quantities):
        """The first lines of a file's head: what was measured, of which
        files, and how they were read."""
        model = self.model
        settings = model.subject.settings
        said = [
            f"SolarViewer {__version__}: {self.name.lower()}",
            f"Folder: {model.folder}",
            f"Images: {self.sentence()}",
        ]
        if settings.target_size:
            said.append(f"Fast load was on: the images were read at {settings.target_size} pixels or less")
        limited = uses_rms(settings.stokes)
        if limited:
            within = f", within {settings.sun_radius:g} arcmin of the Sun's centre" if settings.sun_radius else ""
            said.append(f"Stokes {settings.stokes} is given where it reaches {settings.threshold:g} times the noise{within}")
        if limited or {"noise", "snr"} & set(quantities):
            box = settings.rms_box
            where = "pixels {} to {} by {} to {}".format(*box) if box else "a band along the bottom of each image"
            said.append(f"The noise is the RMS of the RMS box: {where}")
        return said

    def said_of(self, region):
        """What ``region`` is, for a file's head."""
        model, job = self.model, self.model.job(region)
        if job is None:
            return f"{region.name} cannot be placed in the images' own pixels"
        x1, y1, x2, y2 = (f"{value:g}" for value in job.region.corners)
        shape = "the ellipse in the box" if job.region.shape == "ellipse" else "the box"
        turned = f", turned by {job.region.angle:g} degrees" if job.region.angle else ""
        follows = "moved with the Sun" if model.follow and not model.why_not_follow() else "at the same pixels in every image"
        return (
            f"{region.name}: {shape} from pixel ({x1}, {y1}) to ({x2}, {y2}){turned} of "
            f"{os.path.basename(region.drawn.image)}, {follows}"
        )

    def measured(self, regions, quantities, values):
        """(the lines of a file's head about ``regions``, None for the whole
        image, and about the units, a Column for each of ``quantities`` of
        each region): ``values(region, quantity)`` gives them and their unit."""
        columns, units = [], {}
        for region in regions:
            for quantity in quantities:
                found, unit = values(region, quantity)
                label = self.quantities[quantity][0]
                name = f"{region.name if region else 'Whole image'} {label}"
                units[_column(label)] = unit
                columns.append(Column(_column(name), f"{name} ({unit})" if unit else name, found))
        lines = [self.said_of(region) for region in regions if region is not None]
        lines.append("Units: " + ", ".join(f"{name} {unit or '1'}" for name, unit in units.items()))
        return lines, columns

    def said_last(self, regions, places):
        """The last lines of the head: what is missing of ``regions`` in the
        images at ``places``, and why."""
        said, among, whole = [], set(places), self.model.table(None)
        for region in regions:
            table = self.model.table(region)
            found = list(table.notes.items()) if table is not None else ()
            notes = Counter(note for place, notes in found if place in among for note in notes)
            name = region.name if region is not None else "The whole image"
            said += [f"{name}, in {images(count)}: {note[0].lower()}{note[1:]}" for note, count in notes.items()]
        failed = Counter(why for place, why in list(whole.errors.items()) if place in among)
        said += [f"{images(count)} could not be measured: {why}" for why, count in failed.items()]
        missing = len(places) - int(np.count_nonzero(whole.done[places]))
        if missing:
            said.append(f"{images(missing)} had not been measured yet")
        return said

    # ------------------------------------------------------- how it is said
    def sentence(self):
        """What is shown: "59 images · 2023-03-10 13:25:00–13:29:58 UT ·
        110.74 MHz · Stokes I"."""
        model = self.model
        said = [images(model.count)]
        if model.timed:
            first, last = (self.time_text(x, dated=True) for x in model.part or model.whole)
            said.append(f"{first}–{last[11:] if last[:10] == first[:10] else last} UT")
        return " · ".join([*said, *filter(None, model.facts)])

    def value_text(self, value):
        return readable_number(value, 5) if np.isfinite(value) else "—"

    def time_text(self, seconds, dated=False):
        """MJD ``seconds`` as the time of day, with as many digits as tell
        the images apart; ``dated``: with the day."""
        track = self.model.track_on_screen()
        digits = digits_apart(track.x, least=0) if track is not None else 0
        return f"{utc(seconds):%Y-%m-%d} {clock(seconds, digits)}" if dated else clock(seconds, digits)
