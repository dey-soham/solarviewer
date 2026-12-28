"""
A composite on the inspector's page Images: a row for each of its images, what can
be set for the one that is chosen, and how all of them are drawn.

It says what is clicked, by the number of the image among the composite's:
core/composite_layers.py fills it and does what is asked for.
"""

from typing import NamedTuple, Optional

from PyQt5.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .controls import Section
from .icons import set_icon
from .image_rows import BUTTON, VALUES_END, ImageRows, LayerRow
from .level_chips import LevelChips
from .looks import GAMMA_MAX, GAMMA_MIN
from .styles import CONTROL_HEIGHT, SPACE_S, SPACE_XL, SPACE_XS, set_tone, theme_manager
from .widgets import (
    FIELDS_AT, ElidedLabel, NumberEdit, PercentEdit, field_row, keeps_its_room, link_button, quiet_button, segmented,
)

GAMMA_STEPS = 20  # of its slider, to a gamma of 1
# The levels that are offered: in parts of a peak, and for Stokes V in times its noise
OFFERED, OFFERED_OF_V = (0.1, 0.3, 0.5, 0.7, 0.9), (5, 10, 20)
# How images are drawn, and what that is of a Composite
WAYS = (
    ("Colours", {"colour": True, "contours": False}),
    ("Contour lines", {"colour": False, "contours": True}),
    ("Both", {"colour": True, "contours": True}),
)
WAYS_TIPS = "Each image in its colour", "The lines of each image, in its colour", "Each image in its colour, with its lines"
WAYS_TIPS_OF_V = (
    "The light of Stokes I, in the colour of how much of it is V",
    "The lines of Stokes V, dashed where it is below 0",
    "The light of Stokes I in the colour of V, with the lines of V",
)


def _column(widget, spacing=SPACE_S):
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    return layout


def _line(*parts):
    """``parts`` side by side, the last with the room there is."""
    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SPACE_S)
    for part in parts:
        layout.addWidget(part, part is parts[-1])
    return widget


class One(NamedTuple):
    """What there is to say of the image that is chosen, and to set for it."""

    number: int  # which of the composite's it is
    name: str
    clock: str = ""  # when it was taken: "13:26:41 UTC"
    offset: str = ""  # how far that is from the time of the picture, in words
    far: bool = False  # further than it should be
    why: str = ""  # why it is not drawn
    take_words: str = ""  # what makes it the image of the pane, "" of that one; or what brings one that is not there
    take_tip: str = ""
    stays: Optional[bool] = None  # it is this one at every step, not the nearest in time; None: that is no question
    colour: str = ""  # "#rrggbb", of one that has a colour of its own
    colormap: str = ""  # of one that is in the colours of a colormap
    range: tuple = ()  # (where it is black, where it is at its brightest), of one for which that can be set
    unit: str = ""  # of these
    gamma: Optional[float] = None
    top: Optional[float] = None  # how bright its brightest part is, from 0 to 1
    usual: tuple = (0.5, 0.85)  # the gamma and the brightness it has by itself
    changed: bool = False  # something of it is not as it was when the composite was made


class ColourTiles(QWidget):
    """One of a few colours: a tile for each, a ring round the one that is chosen,
    and three dots for any other. The arrow keys go from one to the next."""

    chosen = pyqtSignal(str)
    other_wanted = pyqtSignal()
    TILE, APART, EDGE = 14, 5, 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self._colours, self._now = (), ""  # ((its name, "#rrggbb") of each), the one it is
        self.setFixedHeight(CONTROL_HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.TabFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Colour")
        self.setToolTip("Its colour in the picture")
        self.more = QToolButton(self)
        self.more.setObjectName("RowButton")
        set_icon(self.more, "ellipsis")
        self.more.setFixedSize(BUTTON, BUTTON)
        self.more.setToolTip("Any other colour…")
        self.more.setAccessibleName("Any other colour")
        self.more.clicked.connect(self.other_wanted)

    def offer(self, colours, now):
        """The ``colours``, (its name, "#rrggbb") each, and the one it is ``now``: one
        that is not among them has a tile at the end."""
        if now.lower() not in [colour.lower() for _name, colour in colours]:
            colours = [*colours, ("Its own colour", now)]
        self._colours, self._now = tuple(colours), now
        self.setAccessibleDescription(self._colours[self._index()][0])
        self._place()
        self.update()

    def _index(self):
        return next(i for i, (_name, colour) in enumerate(self._colours) if colour.lower() == self._now.lower())

    def _step(self):
        """From one tile to the next: closer where there is less room."""
        room = self.width() - self.EDGE - BUTTON
        return min(self.TILE + self.APART, max(room, 1) / max(len(self._colours), 1))

    def _place(self):
        end = self.EDGE + round(len(self._colours) * self._step())
        self.more.move(min(end, self.width() - BUTTON), (self.height() - BUTTON) // 2)

    def _at(self, x):
        """The number of the tile at this place, None beside them."""
        number = int((x - self.EDGE + self.APART / 2) // self._step())
        return number if 0 <= number < len(self._colours) else None

    def sizeHint(self):
        return QSize(self.EDGE + 9 * (self.TILE + self.APART) + BUTTON, CONTROL_HEIGHT)

    def minimumSizeHint(self):
        return QSize(self.EDGE + 9 * self.TILE + BUTTON, CONTROL_HEIGHT)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def paintEvent(self, _event):
        if not self._colours:
            return
        painter, now = QPainter(self), self._index()
        painter.setRenderHint(QPainter.Antialiasing)
        for number, (_name, colour) in enumerate(self._colours):
            tile = QRectF(self.EDGE + number * self._step(), (self.height() - self.TILE) / 2, self.TILE, self.TILE)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colour))
            painter.drawRoundedRect(tile, 4, 4)
            if number == now:
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(theme_manager.palette["accent_text" if self.hasFocus() else "text"]), 1.5))
                painter.drawRoundedRect(tile.adjusted(-2.25, -2.25, 2.25, 2.25), 6, 6)

    def event(self, event):
        if event.type() == event.ToolTip and self._at(event.x()) is not None:
            QToolTip.showText(event.globalPos(), self._colours[self._at(event.x())][0], self)
            return True
        return super().event(event)

    def _choose(self, number):
        if number is not None and 0 <= number < len(self._colours) and number != self._index():
            self.chosen.emit(self._colours[number][1])

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._choose(self._at(event.x()))

    def keyPressEvent(self, event):
        step = {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(event.key())
        if step is None:
            super().keyPressEvent(event)
        else:
            self._choose(self._index() + step)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()


class ImageSettings(Section):
    """What can be set for one image of a composite. ``show_one`` fills it."""

    changed = pyqtSignal(str, object)  # a field of it (as of composite.Layer or Picture), what it is to be
    colour_wanted = pyqtSignal()  # any other than those that are offered
    take_wanted = pyqtSignal()  # it is the image of the pane from now on
    reset_wanted = pyqtSignal()

    def __init__(self):
        reset = quiet_button("Reset", lambda: self.reset_wanted.emit())
        reset.setAccessibleName("Reset this image")
        reset.setToolTip("Its colours and its range as they were when the composite was made")
        keeps_its_room(reset)
        super().__init__("", action=reset)
        self.reset_button, self._filling, self._name = reset, False, ""
        self.heading.setMinimumWidth(1)  # (the name of a file does not widen the page: _say_name)

        self.why = QLabel()
        self.why.setObjectName("Hint")
        self.why.setWordWrap(True)
        self.why.setTextFormat(Qt.PlainText)
        self.body.addWidget(self.why)
        self.clock, self.offset = QLabel(), ElidedLabel(role="Meta", mode=Qt.ElideRight)
        self.when_row = field_row("Taken", _line(self.clock, self.offset))
        self.follows = segmented(("Nearest in time", "Stays"), stretch=True)
        self.follows.setProperty("tight", True)
        for button, tip in zip(self.follows.findChildren(QPushButton), (
            "At each step the image of its folder that is nearest in time",
            "This image at every step, whatever the time is",
        )):
            button.setToolTip(tip)
        self.follows.chosen.connect(lambda index: self.changed.emit("stays", index == 1))
        self.follows_row = field_row("At each step", self.follows)
        self.take_button = link_button("", self.take_wanted.emit, flush=True)

        self.tiles = ColourTiles()
        self.tiles.chosen.connect(lambda colour: self.changed.emit("colour", colour))
        self.tiles.other_wanted.connect(self.colour_wanted)
        self.colour_row = field_row("Colour", self.tiles)
        # (the first tile stands in line with the fields, the ring round it before them)
        self.colour_row.findChild(QLabel).setFixedWidth(FIELDS_AT - SPACE_S - ColourTiles.EDGE)
        self.colormap = None  # a ColormapSelector, once there is an image in the colours of one
        self.colormap_row = QWidget()
        _column(self.colormap_row)

        self.low, self.high = NumberEdit(figures=4), NumberEdit(figures=4)
        for field, name, words, tip in (
            (self.low, "low", "Range from", "What is as faint as this, or fainter, is black"),
            (self.high, "high", "Range to", "What is as bright as this, or brighter, is as bright as it gets"),
        ):
            field.valueChanged.connect(lambda value, name=name: self._say(name, value))
            field.setAccessibleName(words)
            field.setToolTip(tip)
        to = QLabel("to")
        to.setObjectName("Label")
        fields = _line(self.low, to, self.high)
        fields.layout().setStretchFactor(self.low, 1)
        self.range_row = field_row("Range", fields)
        self.range_name = self.range_row.findChild(QLabel)
        self.gamma, self.gamma_row = self._slider(
            "Gamma", GAMMA_MIN * GAMMA_STEPS, GAMMA_MAX * GAMMA_STEPS, "gamma", GAMMA_STEPS,
            "Below 1 its faint parts are brighter, above 1 darker",
        )
        self.top, self.top_row = self._slider(
            "Brightness", 10, 100, "top", 100, "How bright its brightest part is: dimmed, the colours over it lead",
        )
        for row in (
            self.when_row, self.follows_row, self.colour_row, self.colormap_row, self.range_row, self.gamma_row, self.top_row,
        ):
            self.body.addWidget(row)
        self.body.addWidget(self.take_button, 0, Qt.AlignLeft)

    def _slider(self, name, least, most, field, whole, tip):
        """A slider for ``field``, in steps of a ``whole``th, with its value beside
        it. Returns it and its row."""
        slider, text = QSlider(Qt.Horizontal), QLabel()
        slider.setRange(round(least), round(most))
        slider.setAccessibleName(name)
        slider.setToolTip(f"{tip}. A double-click sets it back")
        text.setObjectName("Value")
        text.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        text.setFixedWidth(text.fontMetrics().horizontalAdvance("100%") + SPACE_XS)

        def moved(value):
            text.setText(f"{value}%" if field == "top" else f"{value / whole:.2f}")
            self._say(field, value / whole)

        slider.valueChanged.connect(moved)
        moved(slider.value())
        return slider, field_row(name, slider, text)

    def _say(self, field, value):
        if not self._filling:
            self.changed.emit(field, value)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._say_name()

    def _say_name(self):
        """The name of the image, without its middle where there is no room for all of it."""
        room = self.width() - SPACE_S - self.reset_button.sizeHint().width()
        self.set_title(self.heading.fontMetrics().elidedText(self._name, Qt.ElideMiddle, room))

    def show_one(self, one, colours=()):
        """What the image ``one`` is and has; ``colours``: those it can have, as
        ColourTiles.offer takes them."""
        self._filling = True
        try:
            self._name = one.name
            self._say_name()
            self.reset_button.setVisible(one.changed)
            self.why.setText(one.why)
            self.why.setVisible(bool(one.why))
            self.when_row.setVisible(bool(one.clock))
            self.clock.setText(one.clock)
            self.offset.setFullText(one.offset)
            set_tone(self.offset, "warning" if one.far else None)
            self.follows_row.setVisible(one.stays is not None)
            self.follows.findChildren(QPushButton)[1 if one.stays else 0].setChecked(True)
            self.take_button.setVisible(bool(one.take_words))
            self.take_button.setText(one.take_words)
            self.take_button.setToolTip(one.take_tip)
            self.colour_row.setVisible(bool(one.colour))
            if one.colour:
                self.tiles.offer(colours, one.colour)
            self.colormap_row.setVisible(bool(one.colormap))
            if one.colormap:
                self._show_colormap(one.colormap)
            self.range_row.setVisible(bool(one.range))
            for field, value in zip((self.low, self.high), one.range):
                if field.value() != value:  # (what is typed stays as it is typed)
                    field.setValue(value)
            self._say_unit(one.unit)
            for slider, row, value, usual, whole in (
                (self.gamma, self.gamma_row, one.gamma, one.usual[0], GAMMA_STEPS),
                (self.top, self.top_row, one.top, one.usual[1], 100),
            ):
                row.setVisible(value is not None)
                if value is not None:
                    slider.setProperty("usual", round(usual * whole))
                    slider.setValue(round(value * whole))
        finally:
            self._filling = False

    def _say_unit(self, unit):
        """The ``unit`` of the range beside its name, where there is room for that, as
        for "DN/s" ("Jy/beam" stands in the header, too), and in any case in its tooltip."""
        name = f"Range, {unit}" if unit else "Range"
        fits = self.range_name.fontMetrics().horizontalAdvance(name) <= self.range_name.width()
        self.range_name.setText(name if fits else "Range")
        self.range_name.setToolTip(f"From where it is black to where it is as bright as it gets{', in ' if unit else ''}{unit}")

    def _show_colormap(self, name):
        if self.colormap is None:
            from .searchable_combobox import ColormapSelector

            self.colormap = ColormapSelector(preferred_items=[name, "gray"])
            self.colormap.colormapSelected.connect(lambda name: self._say("colormap", name))
            self.colormap.colormapSeen.connect(lambda name: self._say("colormap", name))
            self.colormap_row.layout().addWidget(field_row("Colormap", self.colormap))
        elif self.colormap.currentText() != name:
            self.colormap.setCurrentText(name)


class LayersBlock(QWidget):
    """The composite's part of the page. ``show_which``, ``show_layers``,
    ``show_values``, ``show_drawing`` and ``one.show_one`` fill it; ``list`` says
    what is done to a row, ``one`` what is set for the image that is chosen."""

    add_wanted = pyqtSignal()
    place_wanted = pyqtSignal()  # the Sun is not where the file has it
    reset_wanted = pyqtSignal()
    changed = pyqtSignal(dict)  # how all are drawn: fields of the Composite, what they are to be

    def __init__(self, parent=None):
        super().__init__(parent)
        self._caption, self._of_v = "", False  # (the lines of Stokes V are at levels in times its noise)
        layout = _column(self, SPACE_XL)

        self.waiting = QLabel()  # (what is said while the image is seen without its composite)
        self.waiting.setObjectName("Hint")
        self.waiting.setWordWrap(True)
        layout.addWidget(self.waiting)

        self.add_button = quiet_button("Add an image…", self.add_wanted.emit)
        self.add_button.setAccessibleName("Add an image")
        self.add_button.setToolTip(
            "One more image into this picture: one that is open, one of the Sun then from Helioviewer, a file"
        )
        self.images = Section("Images in this picture", action=self.add_button)
        rows = QWidget()
        rows_layout = _column(rows, 2)
        over = QHBoxLayout()
        self.caption = QLabel()  # (what the numbers under it are)
        self.caption.setObjectName("Caption")
        over.addStretch()
        over.addWidget(self.caption)
        over.addSpacing(VALUES_END)
        self.list = ImageRows(LayerRow)
        rows_layout.addLayout(over)
        rows_layout.addWidget(self.list)
        self.images.body.addWidget(rows)
        layout.addWidget(self.images)

        self.one = ImageSettings()
        self._place_of_one = QWidget()
        _column(self._place_of_one).addWidget(self.one)
        layout.addWidget(self._place_of_one)
        self.drawing = self._drawing_section()
        layout.addWidget(self.drawing)

        self.place = QWidget()
        place = _column(self.place, 0)
        placed = QLabel("Placed by the coordinates in the files")
        placed.setObjectName("Hint")
        placed.setWordWrap(True)
        self.place_button = link_button("Move the Sun to its place…", self.place_wanted.emit, flush=True)
        self.place_button.setToolTip(
            "For a radio image whose Sun is not where its file has it, as without a correction for the ionosphere"
        )
        place.addWidget(placed)
        place.addWidget(self.place_button, 0, Qt.AlignLeft)
        layout.addWidget(self.place)
        self.show_which(False)

    @property
    def rows(self):
        return self.list.rows

    def _drawing_section(self):
        """From what strength on the images are coloured, and where their
        contours are."""
        self.reset_button = quiet_button("Reset", self.reset_wanted.emit)
        self.reset_button.setAccessibleName("Reset the composite")
        self.reset_button.setToolTip("All images shown, in the colours and at the levels they had when it was made")
        keeps_its_room(self.reset_button)
        section = Section("How they are drawn", action=self.reset_button)
        self.meaning = QLabel()  # (what the colours say)
        self.meaning.setObjectName("Hint")
        self.meaning.setWordWrap(True)
        self.ways = segmented([name for name, _fields in WAYS], stretch=True)
        self.ways.setProperty("tight", True)
        self.ways.setAccessibleName("How they are drawn")
        self.ways.chosen.connect(lambda index: self.changed.emit(dict(WAYS[index][1])))
        self.scales = segmented(("Own peak", "Highest of all"), stretch=True)
        self.scales.setProperty("tight", True)
        self.own_button, self.one_button = self.scales.findChildren(QPushButton)
        self.own_button.setToolTip("Every image is in full colour at its own peak: how strong they are, the key says")
        self.scales.chosen.connect(lambda index: self.changed.emit({"scale": ("own", "one")[index]}))
        self.ways.glides = self.scales.glides = False
        self.scale_row = field_row("100% is", self.scales)
        self.floor = PercentEdit(0, 95)
        self.floor.setAccessibleName("Colour from, in per cent of the peak")
        self.floor.changed.connect(lambda values: self.changed.emit({"floor": values[0] / 100}))
        of_it = QLabel("of the peak")
        of_it.setObjectName("Meta")
        self.floor_row = field_row("Colour from", _line(self.floor, of_it))
        self.levels = LevelChips(self._written, self._level_of)
        self.levels.changed.connect(self._take_levels)
        self.levels_row = field_row("Lines at, %", self.levels)
        self.levels_name = self.levels_row.findChild(QLabel)
        for row in (self.meaning, self.ways, self.scale_row, self.floor_row, self.levels_row):
            section.body.addWidget(row)
        return section

    def lend_one(self, place=None):
        """What can be set for the image that is chosen stands in the layout ``place``,
        at its top, while that is on the page that is open; None: here again."""
        place = place or self._place_of_one.layout()
        if place.indexOf(self.one) < 0:
            place.insertWidget(0, self.one)
            self.one.show()  # (Qt would only have it come with the next events)

    # ------------------------------------------------------- what it shows
    def show_which(self, composite, waiting=""):
        """The composite is on screen, or the image alone: then it says no more than
        that the others are ``waiting``."""
        self.waiting.setText(waiting)
        self.waiting.setVisible(bool(waiting) and not composite)
        for part in (self.images, self._place_of_one, self.drawing, self.place):
            part.setVisible(composite)

    def show_layers(self, lines, caption="", chosen=None):
        """The rows for ``lines``, from the top down, what the numbers in them are,
        and the number of the image that is ``chosen``."""
        self.list.show_lines(lines, chosen)
        self._caption = caption
        self._say_caption(caption)

    def show_values(self, values=None, caption=""):
        """At the right of the rows the ``values`` of the images, by their numbers, and
        what they are; without any what stood there before."""
        for row in self.rows:
            row.show_value(values and values[row.line.number])
        self._say_caption(caption if values else self._caption)

    def _say_caption(self, text):
        self.caption.setText(text)
        self.caption.setVisible(bool(self._caption))

    def show_drawing(self, composite, floor, levels, meaning="", why_no_colour="", why_one="", as_made=False):
        """How the ``composite`` is drawn, from the part ``floor`` and at the parts
        ``levels`` of the peaks (of Stokes V, times its noise): as far as there is
        something to choose, nothing without a ``floor``. ``meaning``: what its colours
        say. ``why_no_colour``: why its images cannot have colours; ``why_one``: why
        not one scale; ``as_made``: there is nothing to set back."""
        self._of_v = of_v = composite.kind == "polarization"
        self.meaning.setText(meaning)
        self.meaning.setVisible(bool(meaning))
        self.reset_button.setVisible(not as_made)
        self.ways.setVisible(floor is not None)
        now = {"colour": composite.colour, "contours": composite.contours}
        for button, (_name, fields), tip in zip(
            self.ways.findChildren(QPushButton), WAYS, WAYS_TIPS_OF_V if of_v else WAYS_TIPS
        ):
            why = why_no_colour if fields["colour"] else ""
            button.setChecked(fields == now)
            button.setEnabled(not why)
            button.setToolTip(why or tip)
        self.scale_row.setVisible(composite.kind == "frequencies" and len(composite.layers) > 1)
        (self.one_button if composite.scale == "one" else self.own_button).setChecked(True)
        self.one_button.setEnabled(not why_one)
        self.one_button.setToolTip(
            why_one or "Every image is in full colour at the highest peak of all, in brightness temperature"
        )
        self.floor_row.setVisible(floor is not None and composite.colour)
        self.floor.set_values([round(100 * (floor or 0), 2)])
        self.floor.setToolTip(
            f"{'Stokes I is seen' if of_v else 'An image has a colour'} from this part of its peak on (wheel, arrow keys). "
            "Until it is changed: from 5 σ above the noise on"
        )
        self.levels_row.setVisible(floor is not None and composite.contours)
        self.levels_name.setText("Lines at, σ" if of_v else "Lines at, %")
        self.levels.setToolTip(
            "At how many times its noise Stokes V has its lines" if of_v else "At what parts of its peak an image has its lines"
        )
        self.levels.set_levels([round(level, 4) for level in levels], OFFERED_OF_V if of_v else OFFERED)

    # ----------------------------------------------------------- the levels
    def _written(self, level):
        return f"{level if self._of_v else 100 * level:.4g}"

    def _level_of(self, number):
        """The level that a typed ``number`` is."""
        return round(min(max(number, 1), 999), 1) if self._of_v else round(min(max(number, 1), 99) / 100, 4)

    def _take_levels(self):
        """Others are pressed. Without any there are no lines, if there are colours."""
        levels = tuple(self.levels.levels())
        self.changed.emit({"levels": levels} if levels else {"contours": False})
