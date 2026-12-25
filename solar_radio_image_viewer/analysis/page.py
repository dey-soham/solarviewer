"""
What the pages of the Time series window have in common: a plot, beside it a
narrow column of controls with the list of the curves, and in the plot's place,
while there is nothing to show, what to do about it.
"""

import os
from collections import Counter
from typing import Callable, NamedTuple, Optional

import numpy as np
from PyQt5.QtCore import QSize, Qt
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

SIDE = 252  # px, the column of controls

# What a page can show, as QUANTITIES names it, and what a menu says of each
SHOWN = {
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


def _images(count):
    return f"{count:,} image{'' if count == 1 else 's'}"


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
        self._made = []  # (box, value label) of each row there is

    def show_curves(self, entries):
        """``entries``: (key, curve, whether it is shown) of each."""
        while len(self._made) < len(entries):
            self._add_row()
        for at, (box, value) in enumerate(self._made):
            there = at < len(entries)
            box.parentWidget().setVisible(there)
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

    def show_values(self, where, texts):
        """``texts``, the value of each curve, are those at ``where``."""
        self.where.setText(where)
        for (_box, value), text in zip(self._made, texts):
            value.setText(text)

    def _add_row(self):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        box = QCheckBox()
        box.setIconSize(QSize(18, 14))
        box.toggled.connect(lambda _on: self._toggled(box.key))
        value = QLabel()
        value.setObjectName("Mono")
        value.setToolTip("Its value in the image on screen")
        layout.addWidget(box)
        layout.addStretch()
        layout.addWidget(value)
        self._rows.addWidget(row)
        self._made.append((box, value))


class Page(QWidget):
    """One way to look at what the images measure. The window has a button
    for each (``name``, ``tip``), and asks it for its ``table``."""

    name = tip = ""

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
        for name, tip in SHOWN.items():
            self.quantity_box.addItem(QUANTITIES[name].label, name)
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
        self._quantity_chosen()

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

    def entries(self):
        """(key, Curve) of every curve, shown or hidden."""
        return []

    # ------------------------------------------------------- what it shows
    @property
    def quantity(self):
        return self.quantity_box.currentData()

    def _quantity_chosen(self):
        self.quantity_box.setToolTip(SHOWN[self.quantity])
        if self.isVisible():
            self.renew()

    def renew(self):
        """There may be something else to show."""
        self._missing = self.missing()
        self._stack.setCurrentIndex(1 if self._missing else 0)
        self.controls.setEnabled(not self._missing)
        if self._missing:
            self._note.setText(self._missing.note)
            self._remedy.setText(self._missing.button)
            self._remedy.setVisible(bool(self._missing.button))
        self.grow()

    def grow(self):
        """More is known of what is shown."""
        self._show_follow()
        self.draw()

    def draw(self):
        """The curves, as far as they are known."""

    def move(self):
        """Another image is on the viewer's screen."""

    def _toggle(self, key):
        """The curve ``key`` is shown from now on, or hidden."""
        self.hidden ^= {key}
        self.draw()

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
        folder = os.path.basename(os.path.dirname(self.model.series.frames[0].path)) or "images"
        return "_".join([folder, *f"{self.name} {QUANTITIES[self.quantity].label}".lower().split()])

    def said_first(self, quantities):
        """The first lines of a file's head: what was measured, of which
        files, and how they were read."""
        model = self.model
        settings, frames = model.subject.settings, model.series.frames
        said = [
            f"SolarViewer {__version__}: {self.name.lower()}",
            f"Folder: {os.path.dirname(os.path.abspath(frames[0].path))}",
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
        if region is None:
            return "the whole image"
        model = self.model
        spec, follows = model.job(region).region, model.follow and not model.why_not_follow()
        x1, y1, x2, y2 = (f"{value:g}" for value in spec.corners)
        shape = "the ellipse in the box" if spec.shape == "ellipse" else "the box"
        turned = f", turned by {spec.angle:g} degrees" if spec.angle else ""
        return (
            f"{region.name}, {shape} from pixel ({x1}, {y1}) to ({x2}, {y2}){turned} of "
            f"{os.path.basename(region.drawn.image)}, {'moved with the Sun' if follows else 'at the same pixels in every image'}"
        )

    def said_last(self, regions, places):
        """The last lines of the head: what is missing of ``regions`` in the
        images at ``places``, and why."""
        said, failed = [], Counter()
        for region in regions:
            table = self.model.table(region)
            notes = Counter(note for place in places for note in table.notes.get(place, ()))
            name = region.name if region is not None else "The whole image"
            said += [f"{name}, in {_images(count)}: {note[0].lower()}{note[1:]}" for note, count in notes.items()]
        for place in places:
            table = self.model.table(None)
            if place in table.errors:
                failed[table.errors[place]] += 1
        said += [f"{_images(count)} could not be measured: {why}" for why, count in failed.items()]
        missing = len(places) - int(np.count_nonzero(self.model.table(None).done[places]))
        if missing:
            said.append(f"{_images(missing)} had not been measured yet")
        return said

    # ------------------------------------------------------- how it is said
    def sentence(self):
        """What is shown: "59 images · 2023-03-10 13:25:00–13:29:58 UT ·
        110.74 MHz · Stokes I"."""
        model = self.model
        said = [_images(sum(len(model.places_in(track)) for track in model.chosen))]
        if model.timed:
            first, last = (self.time_text(x, dated=True) for x in model.part or model.whole)
            said.append(f"{first}–{last[11:] if last[:10] == first[:10] else last} UT")
        names = [track.name for track in model.chosen]
        said.append(names[0] if len(names) == 1 else f"{len(names)} frequencies, {names[0]} to {names[-1]}")
        said.append(f"Stokes {model.subject.settings.stokes}")
        return " · ".join(said)

    def value_text(self, value):
        return readable_number(value, 5) if np.isfinite(value) else "—"

    def time_text(self, seconds, dated=False):
        """MJD ``seconds`` as the time of day, with as many digits as tell
        the images apart; ``dated``: with the day."""
        track = self.model.track_on_screen()
        digits = digits_apart(track.x, least=0) if track is not None else 0
        return f"{utc(seconds):%Y-%m-%d} {clock(seconds, digits)}" if dated else clock(seconds, digits)
