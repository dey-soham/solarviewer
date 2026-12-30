"""
What the pages of the window Light curves and spectra have in common: a plot, at
its right what can be set of it in a few rows, with blocks that open for the
rest, and in the plot's place, while there is nothing to show, what is missing
and what brings it.
"""

import math
import re
from collections import Counter
from functools import partial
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
from ..ui.controls import Section, Switch, show_state
from ..ui.geometry import bring_forward
from ..ui.plot_window import how_to_go_about
from ..ui.product_names import product_words
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SPACE_XS, theme_manager
from ..ui.value_rows import true_minus
from ..ui.widgets import ScrollPage, empty_note, hint, link_button, segmented
from ..ui.work_window import COLUMN, Block, Rows
from ..utils.saved_settings import saved
from ..version import __version__
from .measuring import NUMBERS, images
from .output import Column, write_csv
from .speeds import RSUN

SHOWN_CSV = FileKind("CSV files, the quantity shown", (".csv",))
ALL_CSV = FileKind("CSV files, every quantity", (".csv",))
LENGTH_UNIT = "timeSeries/lengthUnit", "arcsec"
NOTE_WIDTH = 440  # px, of the lines that say what is missing
MANY = 6  # curves: with more there is a button to hide them all
DIGITS = 5  # of a value: as many as mean something
WHOLE = "whole"  # the key of the whole image's curve
DRAW_REGION = "Draw a region"
NAME = 32  # letters of a region's name at most, where more stands after it in the line

# What of a region a page can show, by its name in QUANTITIES, and what a menu
# says of it
TIPS = {
    "max": "The highest value",
    "mean": "The mean of the values",
    "flux": "The sum of the values over the area of the beam",
    "tb": "The temperature the highest value stands for, by the beam and the frequency",
    "rms": "The root mean square of the values",
    "min": "The lowest value",
    "noise": "The RMS in the noise box: the whole image's, whatever the region",
    "snr": "The highest value over the noise: how far the brightest point stands out of it",
    "x_peak": "Where the highest value is: its column in the image",
    "y_peak": "Where the highest value is: its row in the image",
}
# What the window calls some of them, by the words there are for them elsewhere.
# (In files they are called what they are in QUANTITIES.)
CALLED = {"min": "Lowest", "snr": "Dynamic range"}

# What some of them need, which not all images have
NEEDS = {
    "flux": "values in Jy/beam, Jy/pixel or K, and the size of the beam",
    "tb": "values in Jy/beam, the size of the beam and the frequency",
    "snr": "noise in the noise box",
}


class Missing(NamedTuple):
    """Why a page has nothing to show, and what the user can do."""

    title: str  # what is missing: "No line yet"
    note: str = ""  # why, and what to do, in a sentence
    button: str = ""
    does: Optional[Callable] = None
    takes: str = ""  # what that takes: "9,984 images, about 40 s"
    other: Optional[tuple] = None  # another way: (a verb, what it does)


def key_of(region):
    """What stands for the curve of ``region``, None for the whole image."""
    return WHOLE if region is None else region.key


def frequency_colours(count, dark=None):
    """A colour for each of ``count`` frequencies, from red for the lowest to
    blue, as a composite image has them; darker where the ground is not ``dark``
    (None: as in the theme)."""
    colours = [QColor(colour) for colour in colours_in_order(count)]
    if not (theme_manager.is_dark if dark is None else dark):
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


def in_short(name):
    """The ``name`` of a region for the window's first line."""
    return name if len(name) <= NAME else f"{name[: NAME - 1].rstrip(' ,')}…"


def unit_once(text):
    """``text`` with "30.46 MHz to 78.12 MHz" as "30.46 to 78.12 MHz"."""
    return re.sub(r"(\S+) (\S+) to (\S+) \2", r"\1 to \3 \2", text)


def in_a_column(values):
    """How ``values`` (NaN: none) are written one under the other: with the same decimals, those of
    the largest, or more where a small one would have less than three digits. Where they are
    too far apart for that each is as it is alone."""
    texts = [readable_number(value, DIGITS) for value in values]
    sizes = [abs(value) for value in values if value and np.isfinite(value)]
    if len(sizes) > 1 and not any("×" in text for text in texts):
        high, low = (math.floor(math.log10(size)) + 1 for size in (max(sizes), min(sizes)))  # (digits before the point)
        decimals = max(0, DIGITS - high, 3 - low)
        if high + decimals <= DIGITS + 2:
            wanted = [f"{value:,.{decimals}f}" if np.isfinite(value) else "" for value in values]
            spare = min(len(text) - len(text.rstrip("0")) for text in wanted if text) if decimals else 0
            cut = decimals + 1 if spare >= decimals > 0 else spare  # (with the point, where nothing follows it)
            texts = [(own[: len(own) - cut] if own else text) for own, text in zip(wanted, texts)]
    return list(map(true_minus, texts))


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


def scale_choice(linear, logarithmic, chosen):
    """Buttons for a linear or a logarithmic scale, in this order on every page, as
    from ``choice``: the first two are what their tooltips say."""
    return choice(((False, "Linear", linear), (True, "Logarithmic", logarithmic)), chosen)


def one_of(names, tip=""):
    """A list to choose from as wide as its place, however long its texts are:
    ``names`` are (text, what it stands for, its tooltip) of each."""
    box = QComboBox()
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(8)
    box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    box.setProperty("tight", True)  # (its words go as far as the arrow)
    box.setToolTip(tip)
    for text, stands_for, own_tip in names:
        box.addItem(text, stands_for)
        box.setItemData(box.count() - 1, own_tip, Qt.ToolTipRole)
    return box


def way(words, does, tip=""):
    """A link in a column, as wide as its ``words``, that ``does`` something."""
    link = link_button(words, lambda: does(), flush=True)
    link.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    link.setToolTip(tip)
    return link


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
        painter.end()


class _Row(QWidget):
    """What the list has of a curve. It says whether the pointer is over it."""

    pointed = pyqtSignal(bool)

    def enterEvent(self, event):
        self.pointed.emit(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.pointed.emit(False)
        super().leaveEvent(event)


class CurveList(Section):
    """The curves of a plot by their names: a tick shows or hides each, and
    at the right is its value at the image on screen. The one that the pointer is
    over here stands out on the plot: no eight colours are apart for every eye."""

    def __init__(self, toggled, toggled_all, point_out):
        self._all = way("Hide all", lambda: toggled_all(self._any_shown))
        super().__init__("Curves", aside="", action=self._all)
        self._toggled = toggled  # called with the key of a curve
        self._point_out = point_out  # and this with a curve, or None
        self._curves, self._under = [], None  # those shown, in the order of the rows (None: hidden); the row under the pointer
        self.where = self.aside
        self._any_shown = True
        self._rows = QVBoxLayout()
        self._rows.setSpacing(2)
        self.body.addLayout(self._rows)
        self._made = []  # (box, value, what else is known of it) of each row there is

    def show_curves(self, entries):
        """``entries``: (key, curve, whether it is shown) of each."""
        while len(self._made) < len(entries):
            self._add_row()
        self._any_shown = any(on for _key, _curve, on in entries)
        self._all.setText("Hide all" if self._any_shown else "Show all")
        self._all.setVisible(len(entries) > MANY)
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
            show_state(box, on)
        self._curves = [curve if on else None for _key, curve, on in entries]
        self._tell()

    def _look(self, row, over):
        """The pointer is over the ``row``, or has left it."""
        self._under = row if over else None
        self._tell()

    def _tell(self):
        rows = [box.parentWidget().parentWidget() for box, *_rest in self._made[: len(self._curves)]]
        self._point_out(self._curves[rows.index(self._under)] if self._under in rows else None)

    def show_values(self, where, texts, notes=()):
        """``texts``, the value of each curve, are those at ``where``;
        ``notes``, (text, tooltip) of each, stand under them."""
        self.set_aside(where)
        for (_box, value, note), text, more in zip_longest(self._made, texts, notes):
            more, tip = more or ("", "")
            value.setText(text or "")
            note.setText(true_minus(more))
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
        value.setToolTip("Its value in the image on the picture")
        note.setObjectName("Caption")
        note.setAlignment(Qt.AlignRight)
        note.setWordWrap(True)
        note.hide()
        layout.addWidget(box)
        layout.addWidget(value, 1, Qt.AlignRight)
        whole = _Row()
        whole.pointed.connect(lambda over: self._look(whole, over))
        column = QVBoxLayout(whole)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(row)
        column.addWidget(note)
        self._rows.addWidget(whole)
        self._made.append((box, value, note))


class Nothing(QWidget):
    """In the place of a plot that cannot be: what is missing, and what brings it."""

    def __init__(self):
        super().__init__()
        self._instead = None  # the Missing that it says
        self.title, self.note, self.takes = QLabel(), empty_note(""), QLabel()
        self.title.setObjectName("Title")
        self.takes.setObjectName("Hint")
        for label in (self.title, self.takes):
            label.setAlignment(Qt.AlignCenter)
            label.setWordWrap(True)
        self.remedy = QPushButton()
        self.remedy.setObjectName("PrimaryButton")
        self.remedy.setAutoDefault(False)
        self.remedy.clicked.connect(lambda: self._instead.does())
        self.other = link_button("", lambda: self._instead.other[1]())
        layout = QVBoxLayout(self)
        layout.setSpacing(SPACE_S)
        layout.addStretch(2)
        for widget, before in ((self.title, 0), (self.note, 0), (self.remedy, SPACE_S), (self.takes, 0), (self.other, 0)):
            layout.addSpacing(before)
            layout.addWidget(widget, 0, Qt.AlignHCenter)
        layout.addStretch(3)

    def say(self, instead):
        self._instead = instead
        for label, text in ((self.title, instead.title), (self.note, instead.note), (self.takes, instead.takes)):
            label.setText(text)
        self._make_room()
        self.remedy.setText(instead.button)
        self.other.setText(instead.other[0] if instead.other else "")
        for widget, there in (
            (self.note, instead.note), (self.remedy, instead.button), (self.takes, instead.takes), (self.other, instead.other)
        ):
            widget.setVisible(bool(there))

    def _make_room(self):
        """The words go into as many lines as they take. (A layout asks only for one.)"""
        sides = self.layout().contentsMargins()
        wide = min(NOTE_WIDTH, max(1, self.width() - sides.left() - sides.right()))
        for label in (self.title, self.note, self.takes):
            label.setFixedSize(wide, max(0, label.heightForWidth(wide)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._make_room()

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())  # (however wide the words are now)


class AtThisTime(Section):
    """The ways to the other windows, at the time of the image on screen."""

    WAYS = (
        (
            "Solar activity", "The flares, radio bursts and mass ejections of that day",
            lambda model: model.pane.show_noaa_events_for_current_image(),
        ),
        ("Images of the Sun", "What it looked like then in other light", lambda model: model.pane.open_helioviewer_with_time()),
        (
            "Dynamic spectra", "Get those that radio telescopes on the ground took then",
            lambda model: model.viewer.launch_radio_data_downloader_gui(),
        ),
    )

    def __init__(self, model):
        super().__init__("At this time", aside="")
        room = 0
        for words, tip, does in self.WAYS:
            link = way(words, partial(does, model), tip)
            link.ensurePolished()  # (before that it has another font)
            if link.sizeHint().width() > room:  # (one more would push all that is in the panel over its edge)
                row, room = QHBoxLayout(), COLUMN
                row.setSpacing(SPACE_M)
                row.addStretch()
                self.body.addLayout(row)
            row.insertWidget(row.count() - 1, link)
            room -= link.sizeHint().width() + SPACE_M

    def say(self, when):
        """It is of the image taken ``when``, a datetime; None: of one that does not say it."""
        self.set_aside(f"{when:%H:%M:%S} UTC" if when is not None else "")
        self.setVisible(when is not None)


class Page(QWidget):
    """One way to look at what the images measure. The window has a button
    for each (``word``, ``tip``), and asks it for its ``sheet``."""

    name = word = tip = ""  # (its name is that in files; ``word`` is what it is called on screen ...)
    short = ""  # ... and this where there is no room for all of that
    # What there is to choose from: {name: (what it is called, what a menu says
    # of it)}
    quantities = {name: (QUANTITIES[name].label, tip) for name, tip in TIPS.items()}
    called = CALLED  # and on screen, where that is another word
    offered = tuple(quantities)  # which of them the list has
    needs = NEEDS  # what some of them take
    quantity_title = "Value"
    follow_text = "Regions follow the Sun"
    follow_tip = "The Sun's own rotation is not followed"
    followed = (
        "The Sun moves through images in RA and Dec: a region is measured where it was drawn on the Sun. Off, it stays at the "
        "same pixels."
    )
    region_tip = "Drag a box over a source on the picture: it gets a curve of its own"
    data_kinds = (SHOWN_CSV, ALL_CSV)  # what Save numbers… offers
    # What the window's buttons take along of it
    copies = "Copy the numbers shown, to paste them into a spreadsheet (Ctrl+C)"
    exports = "Save the plot as a figure for a paper or a talk (Ctrl+S)"
    saves = "Save the numbers shown, or those of every value, as a table (CSV)"
    finds = NUMBERS  # what is measured for it, of measuring.NUMBERS, SOURCE and LINE
    layer_class = None  # what shows something of it on the image, a tools/series_layer.SeriesLayer
    divide_switch = region_link = None  # (build_divide, build_list)
    turned_to = pyqtSignal(str)  # the user wants the page of that name
    changed = pyqtSignal()  # the user has chosen something else to see on this one

    def __init__(self, model, plot):
        super().__init__(model.parent().stack)
        self.model, self.plot = model, plot
        self.hidden = set()  # keys of the curves that are not shown
        self._entries = ()  # (key, ..., Curve) of each curve there is, shown or hidden
        # What is on the image of the pane followed, while the page is shown:
        self.layer = None  # what shows something of it, and ...
        self._asking = None  # ... what asks for a region (tools/series_layer.RegionWanted)
        self._missing = None  # why there is nothing to show at all (a Missing)
        self._instead = None  # the Missing that is shown in the plot's place
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE_L, 0, 0, SPACE_M)
        layout.setSpacing(SPACE_XL)
        self._stack = QStackedWidget(self)
        self._nothing = Nothing()
        self._note, self._remedy = self._nothing.note, self._nothing.remedy
        plot.setAccessibleName("Plot")
        self._stack.addWidget(plot)
        self._stack.addWidget(self._nothing)
        layout.addWidget(self._stack, 1)
        self.controls = QWidget()
        self.side = ScrollPage(self.controls, parent=self, wide=COLUMN + SPACE_L)
        layout.addWidget(self.side)
        self._build_side()

    def _build_side(self):
        """What can be set of the plot: a few rows, then blocks."""
        column = QVBoxLayout(self.controls)
        column.setContentsMargins(0, 0, SPACE_L, 0)  # (the scroll bar stands in the margin)
        column.setSpacing(SPACE_L)
        self.rows = Rows()
        column.addLayout(self.rows)
        names = [(self.called.get(name, self.quantities[name][0]), name, self.quantities[name][1]) for name in self.offered]
        self.quantity_box = one_of(names)
        self.quantity_box.setAccessibleName(self.quantity_title)
        self.quantity_box.setToolTip(self.quantities[self.quantity][1])
        self.quantity_box.activated.connect(lambda _index: self._quantity_chosen())
        self._whose_kelvin = hint()
        self.rows.add(self.quantity_title, self.quantity_box, note=self._whose_kelvin)
        self.follow_switch = Switch(self.follow_text)
        self.follow_switch.toggled.connect(self.model.choose_follow)
        self.build_rows()
        self.build_blocks(column)
        column.addStretch()
        self.at_this_time = AtThisTime(self.model)
        column.addWidget(self.at_this_time)

    @property
    def plots(self):
        """Every plot that it has, one of which is its ``plot`` now."""
        return [self.plot]

    @property
    def plot_area(self):
        """Where the plot is, or what is said in its place."""
        return self._stack

    # ------------------------------------------------ for each page to say
    def possible(self):
        """Whether it can be had of the images there are, whatever is chosen of
        them, or after something that the user can do here."""
        return True

    def of_what(self):
        """What is measured, for the window's first line: "Region 1"."""
        names = [region.name for region in self.model.subject.regions]
        if len(names) > 2 or len(names) == 2 and len("".join(names)) > NAME:
            return f"{len(names)} regions and the whole image"
        return f"{', '.join(map(in_short, names))} and the whole image" if names else "The whole image"

    def subject(self):
        """That and of which images, in one line: "Region 1 · 59 images ·
        110.74 MHz · 13:25:00 to 13:29:54 UTC · Stokes I"."""
        model, (count, (frequency, rest)), when = self.model, self.shown_images(), ""
        if self.channel_names:
            frequency, rest = self.said_channels(), product_words(model.subject.settings.stokes)
        if self.of_one_time:
            count, when = self.axis.count(), self.axis.when()
        elif model.timed:
            low, high = model.part or model.whole
            dated = utc(low).date() != utc(high).date()
            when = " to ".join(dict.fromkeys((self.time_text(low, dated), self.time_text(high, dated)))) + " UTC"
        return " · ".join(filter(None, [self.of_what(), images(count), unit_once(frequency), when, rest]))

    def how_to(self):
        """What the mouse does on the plot."""
        return f"Click to go to an image. {how_to_go_about(self.plot.moves)}"

    def build_rows(self):
        """Add this page's own to the ``rows``."""

    def build_blocks(self, column):
        """Add what stands under the rows to the ``column``: the list of what the
        plot shows, then the blocks."""

    def build_list(self, column):
        """Add the list of what the plot shows to the ``column``, and under it the
        way to one more."""
        self.list = CurveList(self._toggle, self._toggle_all, self._point_out)
        self.region_link = way(DRAW_REGION, self.draw_region, self.region_tip)
        self.list.body.addWidget(self.region_link)
        column.addWidget(self.list)

    def build_divide(self, tip):
        """Add the switch that divides what is shown by its median: one for all pages."""
        self.divide_switch = Switch("Divided by the median")
        self.divide_switch.setToolTip(tip)
        self.divide_switch.toggled.connect(lambda on: self._choose("divided", on))
        self.divide_row = self.rows.add("", self.divide_switch)

    def build_follow(self, column, title, name, *rows):
        """Add the block of how the regions, or the line, go along with the Sun, after
        ``rows``, (a name, its field) each."""
        block = self.follow_block = Block(title, "", f"timeSeries/{name}")
        for row in rows:
            block.add_row(*row)
        block.body.addWidget(self.follow_switch, 0, Qt.AlignLeft)
        self._follow_note = hint(self.followed)
        block.body.addWidget(self._follow_note)
        column.addWidget(block)
        return block

    def layer_put(self, layer):
        """``layer`` is on the image from now on."""

    def take_key(self, key):
        """Do what ``key`` does on this page alone; False if that is nothing."""
        return False

    def missing(self):
        """Why there is nothing to show (Missing), or None."""
        model = self.model
        if model.subject.why == "none":
            return Missing(
                "No image yet", "Open one, and all images of its folder are measured: how bright they are against time, their "
                "spectrum, and what moves.", "Open an image…", self.open_image,
            )
        if model.subject.why == "server":
            return Missing(
                "These images are on a server",
                "They can be looked at there, not measured. Download the folder and open one of its images here.",
                "Open an image…", self.open_image,
            )
        return None

    def _one_image(self, what):
        """Why there is no ``what`` ("light curve") where the images chosen are
        of one time (Missing), or None."""
        model = self.model
        if model.series is None or any(len(track.x) > 1 for track in model.chosen):
            return None
        title, many = f"No {what}", ""
        if len(model.tracks) > 1:
            many = "There is one image at each frequency: they make"
        elif len(model.subject.channels) > 1:
            many = f"There is one cube, of one time: its {model.subject.channel_count:,} channels make"
        if many:
            return Missing(
                title, f"{many} a spectrum, but not what changes with time.", "Show the spectrum",
                lambda: self.turned_to.emit("Spectrum"),
            )
        pane, one = model.pane, f"There is one image here: a {what} needs several."
        if re.fullmatch(r"\*(\.[^.*?[]+(\.[gf]z)?)?", pane._file_filter_pattern):
            return Missing(title, one, "Open an image…", self.open_image)
        # (the filter asks for more than the kind of file: others may be left out)
        return Missing(title, one, "Which files…", pane.which_files)

    def _one_frequency(self, what, channels):
        """Why there is no ``what`` ("spectrum") where the images chosen, and
        the ``channels`` of cubes, are of one frequency (Missing), or None."""
        model = self.model
        known = [track for track in model.tracks if track.frequency is not None]
        if model.series is None or len(known) < 2 and channels:
            return None
        title = f"No {what} of one frequency"
        if len(known) < 2:
            where = f"these are all at {known[0].name}" if known else "these do not say theirs"
            needs = f"It needs images of several frequencies: {where}"
            if model.with_beside and model.measurer.reading:
                return Missing(f"Reading the headers of {images(model.measurer.total)}", f"The {what} follows.")
            if model.beside is None or model.with_beside and not model.stopped:
                return Missing(title, f"{needs}.", "Show the light curves", lambda: self.turned_to.emit("Light curves"))
            count = len(model.beside.folders)
            return Missing(
                title, f"{needs}, and the folders beside theirs hold {count - 1} more.", f"Measure all {count}",
                model.take_beside, model.said_beside(),
            )
        if model.frequency is not None:
            return Missing(
                title, f"Only the images at {model.chosen[0].name} are chosen. It needs those of all frequencies.",
                "Take all frequencies", lambda: model.choose_frequency(None),
            )
        return None

    def channels(self):
        """Which channels of a cube it shows, besides the one on screen
        (Model.want)."""
        return None

    @property
    def channel_names(self):
        """What those are called: "100.00 MHz"."""
        return ()

    def said_channels(self):
        """That there are so many: "24 channels, 100.00 to 146.00 MHz"."""
        names, count = self.channel_names, self.model.subject.channel_count
        some = f"{len(names):,} of {count:,}" if len(names) < count else f"{count:,}"
        return unit_once(f"{some} channels, {names[0]} to {names[-1]}")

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
        bring_forward(canvas.window(), stays=True)
        if window.frameGeometry().intersects(there):
            window.hide()

    def draw_region(self):
        """The user draws one on the image."""
        if self._asking is None:
            self.step_aside()
            self._asking = RegionWanted(self.model.pane)
            self._asking.ended.connect(self._region_drawn)

    def _region_drawn(self):
        self._asking = None
        self.come_back()

    def come_back(self):
        bring_forward(self.window())

    # ------------------------------------------------------- what it shows
    @property
    def quantity(self):
        return self.quantity_box.currentData()

    @property
    def label(self):
        """What the quantity shown is called in files."""
        return self.quantities[self.quantity][0]

    @property
    def word_for_it(self):
        """And on screen."""
        return self.called.get(self.quantity, self.label)

    def named(self, name):
        """``name`` as that of the values shown: "Peak / median"."""
        return f"{name} / median" if self.divided else name

    @property
    def divided(self):
        """Whether the values are over their median."""
        return self.model.divided

    def _choose(self, name, value):
        """The user has chosen another ``value`` of ``name`` ("logarithmic")."""
        setattr(self.model if name == "divided" else self, name, value)
        self.show_anew()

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
        self.side.setVisible(not self._missing)
        self.model.want(self.finds, self.channels(), self.of_one_time)
        self.grow()

    def grow(self):
        """More is known of what is shown."""
        self._show_follow()
        if self.divide_switch is not None:
            show_state(self.divide_switch, self.divided)
        whose = self.whose_kelvin(self.quantity)
        self._whose_kelvin.setText(whose)
        self._whose_kelvin.setVisible(bool(whose))
        self.draw()
        instead, pressed = self._missing or self._unknown(), self._remedy.hasFocus()
        self._instead = instead
        self._stack.setCurrentWidget(self._nothing if instead else self.plot)
        if pressed and not (instead and instead.button):
            # (once it is hidden the keys were those of the next button)
            self._stack.currentWidget().setFocus()
        if instead:
            self._nothing.say(instead)

    def found_as(self):
        """The name of the quantity chosen among those that are measured."""
        return self.quantity

    def left_out(self):
        """What to say of images that are measured, but not shown; "" of none."""
        return ""

    def _of_broken(self, regions, what):
        """The remark (remarks) on images that stand out of all the others and count
        for ``what``, "the fit"; None where there is none."""
        model = self.model
        found = model.broken_chosen(regions) if model.series is not None else ()
        return self._of_apart(list(map(model.x_of, found)), what, model, "without_broken", "Count again")

    def _of_apart(self, found, what, holder=None, name="", back=""):
        """The same of those that are at ``found`` on the axis, None without any.
        They are left out of ``what`` while ``holder`` has True for that ``name``;
        ``back``: what a link says that takes them in again. Without a ``holder``
        they always are."""
        if not found:
            return None
        times = [self.time_text(x) if self.model.timed else f"{x:.0f}" for x in found]
        named = " and ".join(times) if len(times) < 3 else f"{', '.join(times[:2])} and {len(times) - 2:,} more"
        tip = (
            f"More than 10 times the value of the images before and after: {', '.join(times[:12])}.\n"
            "A broken image has that, or a burst that is in one image alone"
        )
        if holder is None:
            return f"{images(len(found))} left out of {what}: {named}", tip, None

        def choose(left_out):
            setattr(holder, name, left_out)
            self.show_anew()

        if getattr(holder, name):
            return f"{images(len(found))} left out of {what}: {named}", tip, (back, lambda: choose(False))
        return f"{images(len(found))} {'stand' if len(found) > 1 else 'stands'} out of all others: {named}", tip, (
            f"Leave {'them' if len(found) > 1 else 'it'} out of {what}", lambda: choose(True)
        )

    def _said_of_broken(self, regions, what):
        """The same for the head of a file, [] while they count."""
        model = self.model
        found = model.broken_chosen(regions) if model.without_broken else ()
        if not found:
            return []
        return [f"Left out of {what}, as they stand out of all others: {', '.join(map(model.name_of, found))}"]

    def remarks(self):
        """What to know of the plot, each (a sentence, its tooltip, a way out of
        it: (a verb, what it does) or None)."""
        out = self.left_out()
        return [(out, "", None)] if out else []

    def _unknown(self):
        """What to say where no image has the quantity chosen, or None."""
        if self.model.series is None or self.quantity not in self.needs or not self.model.lacks(self.found_as()):
            return None
        return Missing(f"No {self.word_for_it.lower()} of these images", f"It takes {self.needs[self.quantity]}.")

    def another_size(self, what, draw):
        """What to say where all images are of another size than the one that
        ``what`` ("region") was drawn on; ``draw`` has it drawn again."""
        others = max((table.job.others for _name, table in self.model.tables()), key=len)
        title = f"The {what} is not on these images"
        note = f"They are {others} than the one it is drawn on: the same pixels are another place there."
        if self.model.follow:  # (they cannot: _show_follow says why)
            return Missing(title, note, f"Draw another {what}", draw)
        return Missing(title, note, "Follow the Sun", lambda: self.model.choose_follow(True))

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

    def show_time(self):
        """The ways to the other windows are at the time of that image."""
        model = self.model
        there = model.series is not None and model.on_screen is not None
        self.at_this_time.say(model.series.frames[model.on_screen].time if there else None)

    def show_values(self, where="", at=None):
        """Say what each curve has at a place on the axis, which is called
        ``where``: ``at(curve)`` is the number of its point there, or None."""
        texts = self.texts_of([(curve, at(curve) if at else None) for *_key, curve in self._entries])
        notes = list(self.notes()) or [("", "")] * len(self._entries)
        for number, (_key, region, *_rest) in enumerate(self._entries):
            if self.model.is_off(region):
                notes[number] = "off these images", "It is drawn where none of these images reaches"
        self.list.show_values(where, texts, notes)

    def texts_of(self, points):
        """The values of ``points``, (a curve, which of its points or None) each, as
        they are written one under the other."""
        return in_a_column([np.nan if at is None else float(curve.values[at]) for curve, at in points])

    def notes(self):
        """What else is known of each curve, to stand under its value: (the
        text, a tooltip)."""
        return ()

    def _toggle(self, key):
        """The curve ``key`` is shown from now on, or hidden."""
        self.hidden ^= {key}
        self.show_anew()

    def _point_out(self, curve):
        """The pointer is over that ``curve`` in the list, or over none (None)."""
        self.plot.point_out(curve)

    def _toggle_all(self, hide):
        """All of them are."""
        self.hidden = {entry[0] for entry in self._entries} if hide else set()
        self.show_anew()

    def _show_follow(self):
        """Whether the regions follow the Sun, and why they cannot."""
        why = self.model.why_not_follow()
        switch, on = self.follow_switch, self.model.follow and not why
        show_state(switch, on)
        switch.setEnabled(not why)
        switch.setToolTip(why or self.follow_tip)
        self._follow_note.setText(why or self.followed)
        self.follow_block.set_aside(self._said_of_follow(on))
        self.follow_block.setVisible(self.something_follows())

    def something_follows(self):
        """Whether there is what can go along with the Sun: a region."""
        return bool(self.model.subject.regions)

    def _said_of_follow(self, on):
        """What the block that has it says beside its title."""
        return "they follow the Sun" if on else "at the same pixels"

    def open_image(self):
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

    def drawing(self, dark=False):
        """What is shown (an output.Drawing or MapDrawing), for a figure that is
        ``dark`` or on white."""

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
            said.append(f"The images were read at a lower resolution: {settings.target_size} pixels or less along a side")
        limited = uses_rms(settings.stokes)
        if limited:
            within = f", within {settings.sun_radius:g} arcmin of the Sun's centre" if settings.sun_radius else ""
            said.append(f"{product_words(settings.stokes, first=True)} is given where it reaches {settings.threshold:g} times the noise{within}")
        if limited or {"noise", "snr"} & set(quantities):
            box = settings.rms_box
            where = "pixels {} to {} by {} to {}".format(*box) if box else "a band along the bottom of each image"
            said.append(f"The noise is the RMS in the noise box: {where}")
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
            # (in the order of the images, not in that in which the threads were done with them)
            notes = Counter(note for place, notes in sorted(table.notes.items()) if place in among for note in notes)
            said += [f"{name}, in {images(count)}: {note[0].lower()}{note[1:]}" for note, count in notes.items()]
        if first is not None:
            failed = Counter(why for place, why in sorted(first.errors.items()) if place in among)
            said += [f"{images(count)} could not be measured: {why}" for why, count in failed.items()]
            missing = len(places) - int(np.count_nonzero(first.done[places]))
            if missing:
                said.append(f"{images(missing)} had not been measured yet")
        return said

    # ------------------------------------------------------- how it is said
    def shown_images(self):
        """(how many images are shown, what they are: Model.facts)."""
        return self.model.count, self.model.facts

    def sentence(self):
        """What is shown: "59 images · 2023-03-10 13:25:00–13:29:58 UTC ·
        110.74 MHz · Stokes I"."""
        return self.say_images(*self.shown_images())

    def in_full(self):
        """That, for the tooltip of the first line."""
        return self.sentence()

    def say_images(self, count, facts):
        """The same for ``count`` images that are what the ``facts`` say."""
        model, said = self.model, [images(count)]
        if model.timed:
            first, last = (self.time_text(x, dated=True) for x in model.part or model.whole)
            said.append(f"{first}–{last[11:] if last[:10] == first[:10] else last} UTC")
        return " · ".join([*said, *filter(None, facts)])

    def value_text(self, value):
        return true_minus(readable_number(value, DIGITS)) if np.isfinite(value) else "—"

    def time_text(self, seconds, dated=False):
        """MJD ``seconds`` as the time of day, with as many digits as tell
        the images apart; ``dated``: with the day."""
        track = self.model.track_on_screen()
        digits = digits_apart(track.x, least=0) if track is not None else 0
        return f"{utc(seconds):%Y-%m-%d} {clock(seconds, digits)}" if dated else clock(seconds, digits)
