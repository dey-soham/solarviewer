"""
What the pages of the Time series window have in common: a plot, beside it a
narrow column of controls with the list of the curves, and in the plot's place,
while there is nothing to show, what to do about it.
"""

import re
from collections import Counter
from itertools import zip_longest
from typing import Callable, NamedTuple, Optional

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QPoint, QRect, QSettings, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from ..core.exports import FileKind
from ..dialogs.form import readable_number
from ..pipeline.spectra_common import clock, digits_apart, utc
from ..processing.colour_mixing import palette as colours_in_order
from ..processing.fits_io import image_stem
from ..processing.series import QUANTITIES
from ..processing.stokes import uses_rms
from ..tools.series_layer import RegionWanted
from ..ui.controls import Switch
from ..ui.product_names import product_words
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XS, theme_manager
from ..ui.widgets import ScrollPage, empty_note, empty_page, kicker, kicker_row, link_button, segmented
from ..utils.saved_settings import saved
from ..version import __version__
from .measuring import NUMBERS, images
from .output import Column, write_csv
from .speeds import RSUN

SHOWN_CSV = FileKind("CSV files, the quantity shown", (".csv",))
ALL_CSV = FileKind("CSV files, every quantity", (".csv",))
LENGTH_UNIT = "timeSeries/lengthUnit", "arcsec"
SIDE = 304  # px, the column of controls: "110.74 MHz" and "1.72941 ± 0.00045" go beside each other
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


def key_of(region):
    """What stands for the curve of ``region``, None for the whole image."""
    return WHOLE if region is None else region.key


def frequency_colours(count, on_white=None):
    """A colour for each of ``count`` frequencies, from red for the lowest to
    blue, as a composite image has them; darker on white (None: in the light
    theme)."""
    colours = [QColor(colour) for colour in colours_in_order(count)]
    if on_white if on_white is not None else not theme_manager.is_dark:
        colours = [_dark_enough(colour) for colour in colours]
    return [colour.name() for colour in colours]


def iso_time(seconds):
    """MJD ``seconds`` as a file has it: "2023-03-10 13:25:00.000"."""
    return utc(seconds, 3).isoformat(sep=" ", timespec="milliseconds")


def frame_time(frame):
    """The same of a Frame, "" of one without a time."""
    return "" if frame.time is None else frame.time.isoformat(sep=" ", timespec="milliseconds")


def column_name(name):
    """The name of a file's column: "region_1_flux_density"."""
    return name.lower().replace(" ", "_")


def within(name):
    """The ``name`` of a curve within a sentence: a region's is as it is."""
    return "the whole image" if name == "Whole image" else name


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


def length_choice(chosen):
    """Buttons for the unit of lengths, as from ``choice``: ``chosen()`` is
    called when there is another."""

    def keep(unit):
        QSettings("SolarViewer", "SolarViewer").setValue(LENGTH_UNIT[0], unit)
        chosen()

    return choice(
        (
            ("arcsec", "arcsec", "Lengths as angles on the sky"),
            (RSUN, RSUN, "Lengths in solar radii, as large as the Sun looked to the telescope"),
            ("Mm", "Mm", "Lengths in megametres, at the distance of the Sun's centre"),
        ),
        keep,
    )


def show_length_unit(buttons, known):
    """The ``buttons`` of length_choice show the unit there is: only where the
    Sun's radius is ``known`` any but arcsec. Returns it."""
    chosen = saved(*LENGTH_UNIT)
    unit = chosen if known and chosen in buttons else "arcsec"
    for one, button in buttons.items():
        button.setChecked(one == unit)
        button.setEnabled(known or one == unit)
    return unit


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


class _CurveBox(QCheckBox):
    """Shows or hides a curve: its name, cut where the value beside it leaves
    no room for all of it."""

    def minimumSizeHint(self):
        return QSize(80, super().minimumSizeHint().height())

    def paintEvent(self, _event):
        painter, option = QStylePainter(self), QStyleOptionButton()
        self.initStyleOption(option)
        room = self.style().subElementRect(QStyle.SE_CheckBoxContents, option, self).width() - self.iconSize().width() - 4
        option.text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, room, Qt.TextShowMnemonic)
        painter.drawControl(QStyle.CE_CheckBox, option)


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
            box.setText(curve.name.replace("&", "&&"))
            box.setIcon(_line_icon(curve))
            box.setToolTip(f"Show or hide the curve of {within(curve.name)}")
            box.blockSignals(True)
            box.setChecked(on)
            box.blockSignals(False)

    def show_values(self, where, texts, notes=()):
        """``texts``, the value of each curve, are those at ``where``;
        ``notes``, (text, tooltip) of each, stand under them."""
        self.where.setText(where)
        for (_box, value, note), text, more in zip_longest(self._made, texts, notes):
            more, tip = more or ("", "")
            value.setText(text or "")
            note.setText(more)
            note.setToolTip(tip)
            note.setVisible(bool(more))

    def _add_row(self):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_XS)
        box = _CurveBox()
        box.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        box.setIconSize(QSize(18, 14))
        box.toggled.connect(lambda _on: self._toggled(box.key))
        value, note = QLabel(), QLabel()
        value.setToolTip("Its value in the image on screen")
        note.setObjectName("Meta")
        note.setAlignment(Qt.AlignRight)
        note.setWordWrap(True)
        note.hide()
        layout.addWidget(box)
        layout.addWidget(value, 1, Qt.AlignRight)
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
    # What there is to choose from: {name: (what it is called, what a menu says
    # of it)}, under this title
    quantities = {name: (QUANTITIES[name].label, tip) for name, tip in TIPS.items()}
    quantity_title = "Quantity"
    needs = NEEDS  # what some of them take
    follow_text = "Regions follow the Sun"
    follow_tip = (
        "The Sun moves through images in RA and Dec: each region is measured where it was\n"
        "drawn on the Sun. Off, it stays at the same pixels. The Sun's own rotation is not followed"
    )
    region_tip = "Drag a box over a source on the image: it gets a curve of its own"
    without_region = "None yet: the whole image is measured"
    data_kinds = (SHOWN_CSV, ALL_CSV)  # what Save data… offers
    # What the window's buttons take along of it
    copies = "Copy the numbers shown, to paste them into a spreadsheet (Ctrl+C)"
    exports = "Save the plot as a figure for a paper: PNG, PDF or SVG"
    saves = "Save the numbers shown, or those of every quantity, as a table (CSV)"
    finds = NUMBERS  # what is measured for it, of measuring.NUMBERS, SOURCE and LINE
    layer_class = None  # what shows something of it on the image, a tools/series_layer.SeriesLayer
    turned_to = pyqtSignal(str)  # the user wants the page of that name
    changed = pyqtSignal()  # the user has chosen something else to see on this one

    def __init__(self, model, plot):
        super().__init__()
        self.model, self.plot = model, plot
        self.hidden = set()  # keys of the curves that are not shown
        self._entries = ()  # (key, ..., Curve) of each curve there is, shown or hidden
        # What is on the image of the pane followed, while the page is shown:
        self.layer = None  # what shows something of it, and ...
        self._asking = None  # ... what asks for a region (tools/series_layer.RegionWanted)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_L)
        self._stack = QStackedWidget()
        self._note = empty_note("")
        self._remedy = QPushButton()
        self._remedy.setAutoDefault(False)
        self._remedy.clicked.connect(lambda: self._instead.does())
        self._stack.addWidget(plot)
        self._nothing = empty_page(self._note, self._remedy)
        self._stack.addWidget(self._nothing)
        layout.addWidget(self._stack, 1)
        self._missing = None  # why there is nothing to show at all (a Missing)
        self._instead = None  # the Missing that is shown in the plot's place

        self.controls = QWidget()
        column = self._column = QVBoxLayout(self.controls)
        column.setContentsMargins(SPACE_L, SPACE_L, 0, SPACE_L)
        column.setSpacing(SPACE_M)
        self.quantity_box = QComboBox()
        self.quantity_box.setAccessibleName(self.quantity_title)
        for name, (label, tip) in self.quantities.items():
            self.quantity_box.addItem(label, name)
            self.quantity_box.setItemData(self.quantity_box.count() - 1, tip, Qt.ToolTipRole)
        self.quantity_box.activated.connect(lambda _index: self._quantity_chosen())
        head, self.quantity_label = kicker_row(self.quantity_title)
        column.addWidget(head)
        column.addWidget(self.quantity_box)
        self._whose_kelvin = QLabel()
        self._whose_kelvin.setObjectName("Hint")
        self._whose_kelvin.setWordWrap(True)
        column.addWidget(self._whose_kelvin)
        self.follow_switch = Switch(self.follow_text)
        self.follow_switch.toggled.connect(model.choose_follow)
        self.build_controls(column)
        column.addWidget(self.follow_switch)
        self.build_list(column)
        column.addStretch()
        side = QFrame()
        side.setObjectName("SidePanel")
        side.setFixedWidth(SIDE)
        box = QVBoxLayout(side)
        box.setContentsMargins(0, 0, 0, 0)
        inside = QWidget()
        parts = QVBoxLayout(inside)
        parts.setContentsMargins(0, 0, SPACE_M, 0)
        parts.setSpacing(0)
        self.build_top(parts)
        parts.addWidget(self.controls, 1)
        box.addWidget(ScrollPage(inside))
        layout.addWidget(side)
        self.quantity_box.setToolTip(self.quantities[self.quantity][1])

    # ------------------------------------------------ for each page to say
    def build_top(self, column):
        """Add what can be chosen even while there is nothing to show, over
        the rest of the controls, to the ``column``."""

    def build_controls(self, column):
        """Add this page's own controls to the ``column``."""

    def build_region_block(self, column, *controls):
        """Add what has to do with the regions to the ``column``: the way to
        draw one, the ``controls``, and what is measured while there is none."""
        block = QVBoxLayout()
        block.setSpacing(SPACE_S)
        head = QHBoxLayout()
        self.region_button = link_button("Draw a region", self._draw_region)
        self.region_button.setAutoDefault(False)
        self.region_button.setToolTip(self.region_tip)
        head.addWidget(kicker("Region"))
        head.addStretch()
        head.addWidget(self.region_button)
        block.addLayout(head)
        self._no_region = QLabel(self.without_region)
        self._no_region.setObjectName("Hint")
        for widget in (*controls, self._no_region):
            block.addWidget(widget)
        column.addLayout(block)

    def _say_of_regions(self):
        """What is measured while there is none."""
        self._no_region.setVisible(not self.model.subject.regions)

    def build_list(self, column):
        """Add the list of what the plot shows to the ``column``."""
        self.list = CurveList(self._toggle)
        column.addWidget(self.list)

    def layer_put(self, layer):
        """``layer`` is on the image from now on."""

    def take_key(self, key):
        """Do what ``key`` does on this page alone; False if that is nothing."""
        return False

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

    def _one_image(self, what):
        """Why there is no ``what`` ("light curve") where the images chosen are
        of one time (Missing), or None."""
        model = self.model
        if model.series is None or any(len(track.x) > 1 for track in model.chosen):
            return None
        many = "There is one image at each frequency: they make" if len(model.tracks) > 1 else ""
        if not many and len(model.subject.channels) > 1:
            many = f"There is one cube, of one time: its {model.subject.channel_count:,} channels make"
        if many:
            return Missing(f"{many} a spectrum, but no {what}.", "Show the spectrum", lambda: self.turned_to.emit("Spectrum"))
        pane, one = model.pane, f"There is one image to step through: a {what} needs several."
        if re.fullmatch(r"\*(\.[^.*?[]+(\.[gf]z)?)?", pane._file_filter_pattern):
            return Missing(one, "Open image…", self._open_image)
        # (the filter asks for more than the kind of file: others may be left out)
        return Missing(one, "Which files…", pane.which_files)

    def _one_frequency(self, what, channels):
        """Why there is no ``what`` ("spectrum") where the images chosen, and
        the ``channels`` of cubes, are of one frequency (Missing), or None."""
        model = self.model
        known = [track for track in model.tracks if track.frequency is not None]
        if model.series is None or len(known) < 2 and channels:
            return None
        if len(known) < 2:
            where = f"these are all at {known[0].name}" if known else "these do not say theirs"
            needs = f"A {what} needs images of several frequencies: {where}"
            if model.beside is None or model.with_beside:
                return Missing(f"{needs}.")
            count = len(model.beside.folders)
            return Missing(
                f"{needs}, and the folders beside theirs hold {count - 1} more.", f"Measure all {count}", model.take_beside,
            )
        if model.frequency is not None:
            return Missing(
                f"Only the images at {model.chosen[0].name} are chosen. A {what} needs those of all frequencies.",
                "All frequencies", lambda: model.choose_frequency(None),
            )
        return None

    def channels(self):
        """Which channels of a cube it shows, besides the one on screen
        (Model.want)."""
        return None

    @property
    def of_one_time(self):
        """Whether it shows the images of the time on screen, not all those
        chosen (Model.want)."""
        return False

    def has_numbers(self):
        """Whether there is anything to take along."""
        return not self._missing and any(np.isfinite(curve.values).any() for curve in self.plot.curves)

    # ------------------------------------------------ what it has on the image
    def _put_layer(self):
        """The page's layer is on the image of the pane followed."""
        pane = None if self.model.subject.why else self.model.pane
        layers = [layer for layer in (self.layer, self._asking) if layer is not None]
        if any(sip.isdeleted(layer) or layer.pane is not pane for layer in layers):
            self.leave()
            if self.window().isHidden():  # (nothing is drawn there any more)
                self.come_back()
        if pane is not None and self.layer is None and self.layer_class is not None:
            self.layer = self.layer_class(pane)
            self.layer.ended.connect(self.come_back)
            self.layer_put(self.layer)

    def leave(self):
        """Another page is shown from now on, or the window closes."""
        layers, self.layer, self._asking = (self.layer, self._asking), None, None
        for layer in layers:
            if layer is not None and not sip.isdeleted(layer):
                layer.take_off()

    def step_aside(self):
        """The user draws something on the image: the window is out of the way
        till come_back(), if it is over it."""
        self.model.pane.close_overview()
        window, canvas = self.window(), self.model.pane.canvas
        there = QRect(canvas.mapToGlobal(QPoint(0, 0)), canvas.size())
        canvas.window().raise_()
        canvas.window().activateWindow()
        if window.frameGeometry().intersects(there):
            window.hide()

    def _draw_region(self):
        """The user draws one on the image."""
        if self._asking is None:
            self.step_aside()
            self._asking = RegionWanted(self.model.pane)
            self._asking.ended.connect(self._region_drawn)

    def _region_drawn(self):
        self._asking = None
        self.come_back()

    def come_back(self):
        window = self.window()
        window.show()
        window.raise_()
        window.activateWindow()

    # ------------------------------------------------------- what it shows
    @property
    def quantity(self):
        return self.quantity_box.currentData()

    @property
    def label(self):
        """What the quantity shown is called."""
        return self.quantities[self.quantity][0]

    def choose_quantity(self, quantity):
        self.quantity_box.setCurrentIndex(self.quantity_box.findData(quantity))
        self._quantity_chosen()

    def _quantity_chosen(self):
        self.quantity_box.setToolTip(self.quantities[self.quantity][1])
        self.show_anew()

    def show_anew(self):
        """The user has chosen something else to see."""
        self.renew()
        self.changed.emit()

    def renew(self):
        """There may be something else to show."""
        self._put_layer()
        self._missing = self.missing()
        self.controls.setEnabled(not self._missing)
        self.model.want(self.finds, self.channels(), self.of_one_time)
        self.grow()

    def grow(self):
        """More is known of what is shown."""
        self._show_follow()
        whose = self.whose_kelvin(self.quantity)
        self._whose_kelvin.setText(whose)
        self._whose_kelvin.setVisible(bool(whose))
        self.draw()
        instead, pressed = self._missing or self._unknown(), self._remedy.hasFocus()
        self._instead = instead
        self._stack.setCurrentWidget(self._nothing if instead else self.plot)
        if pressed and not (instead and instead.button):
            # (once it is hidden the keys were those of the next button, which is Close)
            self._stack.currentWidget().setFocus()
        if instead:
            self._note.setText(instead.note)
            self._remedy.setText(instead.button)
            self._remedy.setVisible(bool(instead.button))

    def found_as(self):
        """The name of the quantity chosen among those that are measured."""
        return self.quantity

    def left_out(self):
        """What to say of images that are measured, but not shown; "" of none."""
        return ""

    def _unknown(self):
        """What to say where no image has the quantity chosen, or None."""
        if self.model.series is None or self.quantity not in self.needs or not self.model.lacks(self.found_as()):
            return None
        return Missing(f"These images have no {self.label.lower()}: it takes {self.needs[self.quantity]}.")

    def another_size(self, what, draw):
        """What to say where all images are of another size than the one that
        ``what`` ("region") was drawn on; ``draw`` has it drawn again."""
        others = max((table.job.others for _name, table in self.model.tables()), key=len)
        note = f"These images are {others} than the one the {what} is drawn on: the same pixels are another place there."
        if self.model.follow:  # (they cannot: _show_follow says why)
            return Missing(note, f"Draw another {what}", draw)
        return Missing(note, "Follow the Sun", lambda: self.model.choose_follow(True))

    def whose_kelvin(self, quantity):
        """That what ``quantity`` is in K of the channels of a cube goes by the
        beam and the frequency of the first of them, as it does where the viewer
        shows the cube in K; "" of anything else."""
        subject, value_of = self.model.subject, self.model.values
        if not subject.first_channel or self.finds != NUMBERS or value_of(None, quantity)[1] != "K":
            return ""
        converted = subject.unit == "k" or quantity == "tb" and value_of(None, "max")[1] != "K"
        return f"In K by the factor of the first channel ({subject.first_channel})" if converted else ""

    def draw(self):
        """The curves, as far as they are known."""

    def move(self):
        """Another image is on the viewer's screen."""

    def show_values(self, where="", at=None):
        """Say what each curve has at a place on the axis, which is called
        ``where``: ``at(curve)`` is the number of its point there, or None."""
        texts = [self.text_at(curve, at(curve) if at else None) for *_key, curve in self._entries]
        notes = list(self.notes()) or [("", "")] * len(self._entries)
        for number, (_key, region, *_rest) in enumerate(self._entries):
            if self.model.is_off(region):
                notes[number] = "off these images", "It is drawn where none of these images reaches"
        self.list.show_values(where, texts, notes)

    def text_at(self, curve, at):
        """The value of point ``at`` of ``curve`` (None: "—")."""
        return self.value_text(np.nan if at is None else curve.values[at])

    def notes(self):
        """What else is known of each curve, to stand under its value: (the
        text, a tooltip)."""
        return ()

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
        switch.setToolTip(why or self.follow_tip)

    def _open_image(self):
        pane = self.model.pane
        if pane is not None:
            pane.select_file_or_directory()

    # ------------------------------------------------- what of it is written down
    def sheet(self, all_quantities=False):
        """The numbers shown (output.Sheet), or those of every quantity."""

    def sheet_of(self, kind):
        """What a file of ``kind``, one of ``data_kinds``, has."""
        return self.sheet(all_quantities=kind is ALL_CSV)

    def written_as(self, kind):
        """What writes a file of ``kind``: call it with a path, on a thread."""
        sheet = self.sheet_of(kind)
        return lambda path: write_csv(path, sheet)

    def why_not_written_as(self, kind):
        """Why there is no such file of what is shown, or ""."""
        return ""

    def drawing(self):
        """The curves shown (output.Drawing), for a figure."""

    def stem(self):
        """What a file of it is called, without its extension."""
        title = self.model.title
        images = image_stem(title) if self.model.measurer.of_cube else title or "images"
        return "_".join([images, *f"{self.name} {self.label}".lower().replace("–", "-").split()])

    def image_columns(self, places, frames=None):
        """The first columns of a table with a row for each of the images at
        ``places``: which they are. ``frames`` has the Frame of those whose
        file says something else than is so of the plane that is measured."""
        model, times = self.model, self.model.series.frames
        found = [(frames or {}).get(place, times[place]) for place in places]
        return (
            Column("file", "File", [model.name_of(place) for place in places]),
            Column("time_utc", "Time (UTC)", list(map(frame_time, found))),
            Column("frequency_mhz", "Frequency (MHz)", np.array([(frame.frequency or np.nan) / 1e6 for frame in found])),
        )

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
            said.append(f"{product_words(settings.stokes, first=True)} is given where it reaches {settings.threshold:g} times the noise{within}")
        if limited or {"noise", "snr"} & set(quantities):
            box = settings.rms_box
            where = "pixels {} to {} by {} to {}".format(*box) if box else "a band along the bottom of each image"
            said.append(f"The noise is the RMS of the RMS box: {where}")
        whose = next(filter(None, map(self.whose_kelvin, quantities)), "")
        return [*said, whose] if whose else said

    def said_of(self, region):
        """What ``region`` is, for a file's head."""
        model, job = self.model, self.model.job(region)
        if job is None:
            return f"{region.name} cannot be placed in the images' own pixels"
        x1, y1, x2, y2 = (f"{value:g}" for value in job.region.corners)
        shape = "the ellipse in the box" if job.region.shape == "ellipse" else "the box"
        turned = f", turned by {job.region.angle:g} degrees" if job.region.angle else ""
        moved = model.follow and not model.why_not_follow(region.drawn)
        follows = "moved with the Sun" if moved else "at the same pixels in every image"
        return (
            f"{region.name}: {shape} from pixel ({x1}, {y1}) to ({x2}, {y2}){turned} of "
            f"{model.drawn_on(region.drawn)}, {follows}"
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
                units[column_name(label)] = unit
                columns.append(Column(column_name(name), f"{name} ({unit})" if unit else name, found))
        lines = [self.said_of(region) for region in regions if region is not None]
        lines.append("Units: " + ", ".join(f"{name} {unit or '1'}" for name, unit in units.items()))
        return lines, columns

    def said_last(self, regions, places):
        """The last lines of the head: what is missing of ``regions`` in the
        images at ``places``, and why."""
        names = ["The whole image" if region is None else region.name for region in regions]
        return self.said_of_tables(zip(names, map(self.model.table, regions)), places)

    def said_of_tables(self, tables, places):
        """The same of ``tables``: (whose it is, a measuring.Table or None)."""
        said, among, first = [], set(places), None
        for name, table in tables:
            if table is None:
                continue
            first = first or table
            notes = Counter(note for place, notes in list(table.notes.items()) if place in among for note in notes)
            said += [f"{name}, in {images(count)}: {note[0].lower()}{note[1:]}" for note, count in notes.items()]
        if first is not None:
            failed = Counter(why for place, why in list(first.errors.items()) if place in among)
            said += [f"{images(count)} could not be measured: {why}" for why, count in failed.items()]
            missing = len(places) - int(np.count_nonzero(first.done[places]))
            if missing:
                said.append(f"{images(missing)} had not been measured yet")
        return said

    # ------------------------------------------------------- how it is said
    def sentence(self):
        """What is shown: "59 images · 2023-03-10 13:25:00–13:29:58 UTC ·
        110.74 MHz · Stokes I"."""
        return self.say_images(self.model.count, self.model.facts)

    def say_images(self, count, facts):
        """The same for ``count`` images that are what the ``facts`` say."""
        model, said = self.model, [images(count)]
        if model.timed:
            first, last = (self.time_text(x, dated=True) for x in model.part or model.whole)
            said.append(f"{first}–{last[11:] if last[:10] == first[:10] else last} UTC")
        return " · ".join([*said, *filter(None, facts)])

    def value_text(self, value):
        return readable_number(value, 5) if np.isfinite(value) else "—"

    def time_text(self, seconds, dated=False):
        """MJD ``seconds`` as the time of day, with as many digits as tell
        the images apart; ``dated``: with the day."""
        track = self.model.track_on_screen()
        digits = digits_apart(track.x, least=0) if track is not None else 0
        return f"{utc(seconds):%Y-%m-%d} {clock(seconds, digits)}" if dated else clock(seconds, digits)
