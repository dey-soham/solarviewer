"""
What the picture of the Sun shows and how, at the right of its window: the
field, what lies on the picture, and in blocks that open the difference from
another image, the movie, and a second instrument over the first. At its foot
are the ways to what else there is of the same time.

The widgets say what the user chose; what comes of it is the window's
(``helioviewer_browser``).
"""

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from . import helioviewer_api as hv
from . import helioviewer_catalog as catalog
from .helioviewer_timeline import Playback
from .helioviewer_view import observer_name
from .ui.controls import Section
from .ui.item_delegates import KIND_ROLE, NOTE_ROLE
from .ui.overlay_row import OverlayRow
from .ui.slider_field import SliderField
from .ui.styles import SPACE_L, SPACE_M
from .ui.widgets import ScrollPage, link_button
from .ui.work_window import COLUMN, REACH, Block, Rows

# What the field can be besides Helioviewer's presets
AS_IMAGE, ROUND_REGION, DRAWN, DRAW = "image", "region", "drawn", "draw"
FIELD_NAMES = {
    "Disk": "Whole Sun",
    "Corona": "Sun and low corona",
    "C2": "Corona, as LASCO C2",
    "C3": "Corona, as LASCO C3",
    AS_IMAGE: "As my image",
    ROUND_REGION: "Around my region",
    DRAWN: "The box you drew",
    DRAW: "Draw a box…",
}
CUSTOM = "custom"  # the span of a range with a start and an end of one's own
# (name, what a closed block says, seconds at each side of the time; None: the whole UTC day)
SPANS = (
    ("15 min each side", "±15 min", 900),
    ("30 min each side", "±30 min", 1800),
    ("1 h each side", "±1 h", 3600),
    ("3 h each side", "±3 h", 10800),
    ("The whole day", "the day", None),
    ("From … to …", "a range", CUSTOM),
)
# (name, seconds between the images; None: every one that the archive has)
STEPS = (("Every image", None), ("One a minute", 60), ("One every 5 min", 300), ("One every 15 min", 900), ("One an hour", 3600))
DIFFERENCES = (  # (mode, name, what a closed block says)
    ("None", "Nothing", "none"),
    ("Running", "The image before", "from the image before"),
    ("Base", "The first image", "from the first image"),
    ("Base = radio time", "The image at my time", "from my image's time"),
)
THIS_ONE = "this one"  # (no mode: the image shown is to be the one that is subtracted from the others)
OVERLAY_OPACITY = 60  # % of a second instrument when it is laid over
SHOWN = (  # (overlay, its name, icon, tip)
    ("contours", "Contours of my image", "contours", "The image open in SolarViewer as contours, at the levels it has there"),
    ("radio", "Field of my image", "square", "How far the image open in SolarViewer reaches"),
    ("events", "Active regions and flares", "activity", "NOAA's numbers, moved with the Sun to the time of the picture, and flares while they last (from the event list HEK)"),
    ("limb", "Solar disk", "solar-disk", "The Sun's outline and, in a wide field, circles of 2 and 3 solar radii"),
    ("grid", "Solar grid", "solar-grid", "Lines of heliographic longitude and latitude, 15° apart"),
    ("axes", "Axes and scale bar", "scale-bar", "Solar X and Y along the edges, a scale bar, and which way north is"),
    ("label", "Name and time", "clock", "The instrument and the time at which the picture was taken"),
)
FROM_EARTH = ("contours", "radio", "events", "grid")  # what is known as the Earth sees it


def _box(name, tip):
    """A list to choose one from, as wide as its place."""
    box = QComboBox()
    box.setAccessibleName(name)
    box.setToolTip(tip)
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(8)
    box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    return box


def _add(box, name, data=None, note="", tip=""):
    box.addItem(name, data)
    if note:
        box.setItemData(box.count() - 1, note, NOTE_ROLE)
    if tip:
        box.setItemData(box.count() - 1, tip, Qt.ToolTipRole)


def _choose(box, data):
    """Have ``box`` show the entry with ``data``, without saying that it was chosen."""
    box.blockSignals(True)
    box.setCurrentIndex(next((i for i in range(box.count()) if box.itemData(i) == data), -1))
    box.blockSignals(False)


class FieldSection(Section):
    """How much of the Sun is in the picture. ``chosen`` sends the number of a
    preset (``catalog.FOV_PRESETS``), AS_IMAGE, ROUND_REGION or DRAW."""

    chosen = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__("View", parent=parent)
        self.box = _box("Field of view", "How much of the Sun and its corona is in the picture")
        self._shown = 0
        self.box.activated.connect(lambda _i: self._activated())
        rows = Rows()
        rows.add("Field", self.box)
        self.body.addLayout(rows)
        self.fill(False, False)

    def fill(self, image, region, drawn=False):
        """The entries: those of an ``image`` that is open, of a ``region`` on
        it and of a box ``drawn`` on the picture while there is one."""
        entries = [
            (i, FIELD_NAMES[name], f"{arcsec / hv.RSUN_ARCSEC / 2:.2g} R☉ out") for i, (name, arcsec) in enumerate(catalog.FOV_PRESETS)
        ]
        own = [(AS_IMAGE, image, "what the image open in SolarViewer shows"), (ROUND_REGION, region, "the region drawn on it")]
        entries += [(key, FIELD_NAMES[key], "") for key, there, _tip in own if there]
        entries += [(DRAWN, FIELD_NAMES[DRAWN], "")] if drawn else []
        entries += [(DRAW, FIELD_NAMES[DRAW], "G")]
        if entries != getattr(self, "_entries", None):
            self._entries = entries
            self.box.clear()
            for key, name, note in entries:
                _add(self.box, name, key, note)
        self.show_field(self._shown)

    def show_field(self, key):
        self._shown = key
        _choose(self.box, key)

    def _activated(self):
        key = self.box.currentData()
        if key == DRAW or key == DRAWN:
            _choose(self.box, self._shown)  # (until there is one)
        if key != DRAWN:
            self.chosen.emit(key)


class OverlaySection(Section):
    """What lies on the picture, a switch each, for ``view`` (a FrameView). What
    cannot be on the frames shown is not there."""

    def __init__(self, view, parent=None):
        super().__init__("On the picture", parent=parent)
        self._view = view
        self.body.setSpacing(0)  # (one row right under the other)
        self.rows, self.switches = {}, {}
        for name, called, icon, tip in SHOWN:
            row = OverlayRow(called, icon, tip, called, lambda: None, parent=self.content)
            self.body.addWidget(row)  # (before it is shown: it would be a window for a moment)
            row.button.hide()
            row.switch.setChecked(view.overlays[name])
            row.switch.toggled.connect(lambda on, name=name: view.set_overlay(name, on))
            row.show_for(True, "")
            self.rows[name], self.switches[name] = row, row.switch

    def offer(self, contours, field, earth_view, known=True):
        """What there is to draw: the ``contours`` and the ``field`` of an open
        image; with ``earth_view`` what is known as the Earth sees it; nothing
        on frames whose coordinates are not ``known``."""
        there = {"contours": contours, "radio": field}
        for name, row in self.rows.items():
            row.setVisible(known and there.get(name, True) and (earth_view or name not in FROM_EARTH))
        self.setVisible(known)


class DifferenceBlock(Block):
    """Another image taken from each one. ``chosen`` sends a mode (DIFFERENCES);
    ``base_wanted`` that the image shown is to be the one that is taken from
    the others: "Base" is that one then, by its time."""

    chosen = pyqtSignal(str)
    base_wanted = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__("Difference", "none", "helioviewer_difference", parent)
        self.box = _box("Subtract", "What is subtracted from each image. What has grown brighter shows light, what has grown darker dark (D goes through them)")
        self.box.activated.connect(lambda _i: self._activated())
        self.add_row("Subtract", self.box)
        self.note = QLabel()
        self.note.setObjectName("Caption")
        self.note.setWordWrap(True)
        self.body.addWidget(self.note)
        self._mode, self._base = "None", ""
        self.offer(False)
        self.show_mode("None")

    def offer(self, my_time):
        """The one at the time of an image that is open is there with one."""
        self.box.clear()
        for key, name, _said in DIFFERENCES:
            if my_time or key != "Base = radio time":
                _add(self.box, f"The image of {self._base}" if key == "Base" and self._base else name, key)
        _add(self.box, "The image shown now", THIS_ONE)
        _choose(self.box, self._mode)

    def modes(self):
        return [self.box.itemData(i) for i in range(self.box.count()) if self.box.itemData(i) != THIS_ONE]

    def show_mode(self, mode, note="", base=""):
        """The ``mode`` that is on, with a ``note`` on which image is taken;
        "Base" is the first one, or the one of the time ``base``."""
        self._mode = mode
        if base != self._base:
            self._base = base
            self.offer("Base = radio time" in self.modes())
        _choose(self.box, mode)
        said = next(said for key, _name, said in DIFFERENCES if key == mode)
        self.set_aside(f"from the image of {base}" if mode == "Base" and base else said)
        self.note.setText(note)
        self.note.setVisible(bool(note))

    def _activated(self):
        key = self.box.currentData()
        if key == THIS_ONE:
            _choose(self.box, self._mode)  # (until it is that one)
            self.base_wanted.emit()
        else:
            self.chosen.emit(key)


class SecondBlock(Block):
    """Another instrument over the one shown: ``chosen`` sends its Source or
    None, ``strength`` how strongly it shows, in per cent."""

    chosen = pyqtSignal(object)
    strength = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__("Second instrument", "none", "helioviewer_second", parent)
        self.box = _box("Second instrument", "Its image nearest in time is laid over the one shown (or Ctrl+click it in the list)")
        self.box.activated.connect(lambda _i: self.chosen.emit(self.box.currentData()))
        self.add_row("Lay over it", self.box)
        self.slider = SliderField(20, 100, 5, "%", "Strength", usual=OVERLAY_OPACITY)
        self.slider.set_value(OVERLAY_OPACITY)
        self.slider.setToolTip("How strongly the second instrument shows")
        self.slider.changed.connect(self.strength)
        self._strength_name = self.add_row("Strength", self.slider)
        self.fill([], None)

    def fill(self, sources, shown, chosen=None):
        """Those of ``sources`` that can be laid over ``shown``; the one ``chosen``."""
        self.box.clear()
        _add(self.box, "None")
        for observatory, group in catalog.group_by_observatory(source for source in sources if source != shown):
            self.box.addItem(observer_name(observatory))
            self.box.setItemData(self.box.count() - 1, "heading", KIND_ROLE)
            self.box.model().item(self.box.count() - 1).setEnabled(False)
            for source in group:
                _add(self.box, source.name, source, source.shows)
        self.show_chosen(chosen)

    def show_chosen(self, source):
        if source is not None and all(self.box.itemData(i) != source for i in range(self.box.count())):
            _add(self.box, source.name, source)
        _choose(self.box, source)
        self.set_aside(source.name if source is not None else "none")
        self._rows.show_row(self._strength_name, source is not None)


class MovieBlock(Block):
    """Which images a movie is of and how fast it plays. ``changed`` says that
    the span or the step is another, ``typed`` that a time was entered, and
    ``go`` what its button does (``offer``)."""

    span_chosen = pyqtSignal()
    step_chosen = pyqtSignal()
    speed_chosen = pyqtSignal(int)
    go = pyqtSignal()

    def __init__(self, start_edit: QLineEdit, end_edit: QLineEdit, parent=None):
        super().__init__("Movie", "", "helioviewer_movie", parent)
        self.span = _box("Span", "How far the movie reaches, before and after the image you look at")
        for name, _said, seconds in SPANS:
            _add(self.span, name, seconds)
        self.span.activated.connect(self._span_activated)
        self.add_row("Span", self.span)
        self._times = [self.add_row("From", start_edit), self.add_row("To", end_edit)]
        self.step = _box("Images", "Every image that the archive has, or the ones nearest to round times")
        for name, seconds in STEPS:
            _add(self.step, name, seconds)
        self.step.activated.connect(lambda _i: self.step_chosen.emit())
        self.add_row("Images", self.step)
        self.speed = _box("Speed", "How fast it plays, and is saved (> and < change it)")
        for fps in Playback.FPS:
            _add(self.speed, f"{fps} image{'s' if fps > 1 else ''} a second", fps)
        self.speed.activated.connect(lambda _i: self.speed_chosen.emit(self.speed.currentData()))
        self.add_row("Speed", self.speed)
        self.note = QLabel()
        self.note.setObjectName("Caption")
        self.note.setWordWrap(True)
        self.body.addWidget(self.note)
        self.button = QPushButton()
        self.button.clicked.connect(self.go)
        self.body.addWidget(self.button, 0, Qt.AlignLeft)

    def _span_activated(self):
        self.show_span(self.span_seconds())
        self.span_chosen.emit()

    def show_span(self, seconds):
        self.span.blockSignals(True)
        self.span.setCurrentIndex(next(i for i, row in enumerate(SPANS) if row[2] == seconds))
        self.span.blockSignals(False)
        for name in self._times:
            self._rows.show_row(name, seconds == CUSTOM)

    def show_step(self, seconds):
        self.step.blockSignals(True)
        self.step.setCurrentIndex(next(i for i, row in enumerate(STEPS) if row[1] == seconds))
        self.step.blockSignals(False)

    def show_speed(self, fps):
        _choose(self.speed, fps)

    def span_seconds(self):
        """Seconds at each side, None for the day, or CUSTOM."""
        return SPANS[self.span.currentIndex()][2]

    def step_seconds(self):
        return STEPS[self.step.currentIndex()][1]

    def tell(self, note, button=""):
        """What the movie takes, and what its button does."""
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.button.setText(button)
        self.button.setVisible(bool(button))
        self.set_aside(SPANS[self.span.currentIndex()][1])


class PictureColumn(QFrame):
    """The column itself."""

    def __init__(self, parent, view, start_edit, end_edit, ways):
        """``ways``: (words, tip, what it does) of each other window with
        something of the same time."""
        super().__init__(parent)
        self.setObjectName("Inspector")
        self.setFixedWidth(COLUMN)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 0, 0, 0)  # (its line)
        body = QWidget()
        self.page = ScrollPage(body)
        outer.addWidget(self.page)
        column = QVBoxLayout(body)
        column.setContentsMargins(SPACE_L - REACH, SPACE_L, SPACE_L, SPACE_L)
        column.setSpacing(SPACE_L)
        self.field, self.shown = FieldSection(body), OverlaySection(view, body)
        self.difference, self.movie, self.second = DifferenceBlock(body), MovieBlock(start_edit, end_edit, body), SecondBlock(body)
        for part in (self.field, self.shown):
            part.setContentsMargins(REACH, 0, 0, 0)  # (in line with the words of the blocks, whose arrows stand before them)
            column.addWidget(part)
        for part in (self.difference, self.movie, self.second):
            column.addWidget(part)
        column.addStretch(1)
        self.ways = Section("At this time", parent=body)
        self.ways.setContentsMargins(REACH, 0, 0, 0)
        row = QHBoxLayout()
        row.setSpacing(SPACE_M)  # (all three in one line)
        self.way_links = []
        for words, tip, slot in ways:
            link = link_button(words, slot, flush=True)
            link.setToolTip(tip)
            row.addWidget(link)
            self.way_links.append(link)
        row.addStretch(1)
        self.ways.body.addLayout(row)
        column.addWidget(self.ways)
