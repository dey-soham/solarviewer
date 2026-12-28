"""
A row of the Combine card (ui/combine_card.py): what can be made of the image on
screen together with others. Its small picture, its name, one sentence on what it
is made of, and at the right the one thing there is to choose about it. A click,
or Enter, makes it.

What is in it is a Choice of processing/composite_choices.py.
"""

import math

from PyQt5.QtCore import QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QStandardItem,
    QStandardItemModel,
)
from PyQt5.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QVBoxLayout,
)

from ..processing.colour_mixing import palette
from ..processing.combine_choices import AGO_SAID, ago_from, so_far
from ..processing.composite_choices import TITLES, Option, counted
from .icons import IconLabel
from .styles import SPACE_M, SPACE_S, set_tone, theme_manager, themed

OPTIONS_WIDTH = 132
PICTURE = 40, 32
LEAST = 2  # images that are combined


class ChoiceRow(QFrame):
    """What can be made: its small picture, its name, what it is made of, and at
    the right what there is to choose about it."""

    marks_focus = True  # (ui.focus_ring lays no ring round it)
    asked = pyqtSignal(object)  # its Choice

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ChoiceRow")
        self.kind, self.there, self._choice = "", False, None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE_S - 2, 6, SPACE_S - 2, 6)  # (its line, for the keys, is 2 wide)
        layout.setSpacing(SPACE_M)
        self.picture = QLabel()
        layout.addWidget(self.picture)
        words = QVBoxLayout()
        words.setSpacing(1)
        name = QHBoxLayout()
        name.setSpacing(6)
        self.title, self.tick = QLabel(), IconLabel("check", 14, "accent_text")
        self.tick.setToolTip("Shown now")
        name.addWidget(self.title)
        name.addWidget(self.tick)
        name.addStretch()
        self.said = QLabel()
        self.said.setObjectName("Meta")
        self.said.setWordWrap(True)
        words.addLayout(name)
        words.addWidget(self.said)
        layout.addLayout(words, 1)
        self.box = None  # an OptionBox, a TickBox or an AgoBox, once there is something to choose
        self.only = QLabel()  # with one option alone there is not: it says which that is
        self.only.setObjectName("Meta")
        self.only.setFixedWidth(OPTIONS_WIDTH)
        self.only.setContentsMargins(SPACE_M - 1, 0, 0, 0)  # (in line with what the boxes say)
        layout.addWidget(self.only)
        themed(self, lambda _palette: self._draw())

    @property
    def choice(self):
        """Its Choice, with what is picked in it now."""
        return self.box.picked(self._choice) if self._choice.options else self._choice

    def show_choice(self, choice, there=False):
        self._choice, self.kind, self.there = choice, choice.kind, there
        self.tick.setVisible(there)
        self.tick.setToolTip("In the composite" if choice.kind in TITLES else "Shown now")
        if choice.options and self.box is None:
            box = self.box = (AgoBox if choice.typed else TickBox if choice.most else OptionBox)()
            box.setFixedWidth(OPTIONS_WIDTH)
            box.setProperty("tight", True)
            box.changed.connect(self._say)
            if choice.typed:
                box.entered.connect(self._ask)
            elif not choice.most:
                box.file_wanted.connect(self._ask, Qt.QueuedConnection)  # (its list is gone by then)
            self.layout().addWidget(box)
        if self.box is not None:
            self.box.setVisible(bool(choice.possible and (choice.typed or len(choice.options) > 1)))
            if choice.options:
                self.box.offer(choice)
        self._say()
        live = choice.possible or choice.looking
        self.setFocusPolicy(Qt.StrongFocus if live else Qt.NoFocus)
        self.setProperty("live", live)
        self.style().unpolish(self)
        self.style().polish(self)
        self._draw()

    def _say(self):
        """What it is, and what it is made of, with what is chosen now."""
        if self._choice is None:
            return
        choice = self.choice
        option = choice.option if choice.possible else None
        said = option.said if option is not None and option.said else choice.said
        title = counted(choice, len(choice.chosen)) if choice.most else (option and option.title) or choice.title
        only = option.name if option is not None and len(choice.options) == 1 and not choice.typed else ""
        self.only.setText("" if only in title or title.endswith("…") else only)
        self.only.setVisible(bool(self.only.text()))
        self.title.setText(title)
        self.said.setText(said)
        self.setAccessibleName(title)
        self.setAccessibleDescription(said)

    def _ask(self):
        """It is asked for, unless what was typed for it says nothing."""
        if self._choice.typed and self.choice.option.why:
            self.box.setFocus(Qt.OtherFocusReason)
        else:
            self.asked.emit(self.choice)

    def take_keys(self):
        """The keys are for it: where something is to be typed, for that."""
        if self._choice.typed and self.box is not None:
            self.box.setFocus(Qt.OtherFocusReason)
            self.box.lineEdit().selectAll()
        else:
            self.setFocus(Qt.TabFocusReason)

    def _draw(self):
        if self._choice is not None:
            self.picture.setPixmap(small_picture(self.kind, self.property("live"), self.devicePixelRatioF()))

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._choose(True)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._choose(False)

    def _choose(self, on):
        """Its look as the row that the keys are for."""
        self.setProperty("chosen", on)
        for widget in (self, self.said, self.only):
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    def mouseReleaseEvent(self, event):
        if self.property("live") and event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self._ask()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self._ask()
        elif event.key() in (Qt.Key_Down, Qt.Key_Up):
            rows = [row for row in self.parentWidget().rows if row.focusPolicy() != Qt.NoFocus]
            step = rows.index(self) + (1 if event.key() == Qt.Key_Down else -1)
            if 0 <= step < len(rows):
                rows[step].setFocus(Qt.TabFocusReason)
        elif event.key() in (Qt.Key_Left, Qt.Key_Right):
            self.parentWidget().step_part(1 if event.key() == Qt.Key_Right else -1)
        else:
            super().keyPressEvent(event)


class OptionBox(QComboBox):
    """The images, or the ways, to choose from in a row: what cannot be chosen
    is greyed and says why."""

    changed = pyqtSignal()
    file_wanted = pyqtSignal()  # "Image file…" was taken from the list: its window opens

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setModel(QStandardItemModel(self))
        self._options, self._taken = (), None  # what tells the one that the user took from the others
        self._passing = False  # from one to the next, with the arrows or the wheel
        self.currentIndexChanged.connect(self.changed)
        self.activated.connect(self._take)

    def _take(self, index):
        self._taken = self._options[index].which
        if self._options[index].name.endswith("…") and not self._passing:
            self.file_wanted.emit()

    def picked(self, choice):
        """The ``choice`` with the option that is chosen here."""
        return choice._replace(chosen=(self.currentIndex(),))

    def offer(self, choice):
        """The options (composite_choices.Option) of a ``choice``, in the box the one it
        has chosen, or the one that the user took already."""
        options, chosen = choice.options, choice.chosen[0]
        chosen = next((n for n, option in enumerate(options) if option.which == self._taken and not option.why), chosen)
        self._options = options
        which = "How many" if choice.kind == "places" else "How far apart" if options[0].name.endswith("apart") else "Which image"
        self.setAccessibleName(which)
        self.setToolTip(which)
        self.blockSignals(True)  # (one is chosen after the other)
        self.model().clear()
        for option in options:
            item = QStandardItem(option.listed or option.name)
            item.setData(option.name, Qt.UserRole)
            item.setEnabled(not option.why)
            item.setToolTip(option.why or option.said)
            self.model().appendRow(item)
        self.setCurrentIndex(chosen)
        self.blockSignals(False)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.ignore()  # (it makes the row)
        else:
            self._passing = True
            super().keyPressEvent(event)
            self._passing = False

    def wheelEvent(self, event):
        self._passing = True
        super().wheelEvent(event)
        self._passing = False

    def paintEvent(self, event):
        painter, option = QStylePainter(self), QStyleOptionComboBox()
        self.initStyleOption(option)
        room = self.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self).width()
        option.currentText = self.fontMetrics().elidedText(self.currentData() or "", Qt.ElideRight, room)
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        painter.drawControl(QStyle.CE_ComboBoxLabel, option)


class AgoBox(QComboBox):
    """How long before the image on screen the other one was taken: some lengths of
    time to choose from, or one that is typed ("25 s", "3 min", "5 images")."""

    changed = pyqtSignal()
    entered = pyqtSignal()  # with the key Enter

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.setCompleter(None)
        self.lineEdit().setTextMargins(-2, 0, 0, 0)  # (Qt has 2 px there: in line with the other boxes)
        self.setToolTip(f"How long before: {AGO_SAID[0].lower()}{AGO_SAID[1:]}")
        self.setAccessibleName("How long before")
        self._options = ()
        self.editTextChanged.connect(self._read)

    def picked(self, choice):
        """The ``choice`` with the length of time in the box; its Option says ``why``
        where that is none."""
        text = self.currentText().strip()
        option = next((option for option in self._options if option.name == text), None)
        if option is None:
            ago = ago_from(text)
            option = Option(text, so_far(ago)) if ago else Option(text, AGO_SAID, why=AGO_SAID)
        return choice._replace(options=(option,), chosen=(0,))

    def offer(self, choice):
        """The options of a ``choice``; what the user typed stays."""
        typed = self.currentText() if self._options and self.lineEdit().isModified() else None
        to_type_over = self.lineEdit().hasSelectedText() and self.lineEdit().selectedText() == self.currentText()
        self._options = choice.options
        self.blockSignals(True)
        self.clear()
        self.addItems([option.name for option in choice.options])
        self.setCurrentIndex(choice.chosen[0])
        if typed is not None:
            self.setEditText(typed)
        if to_type_over:
            self.lineEdit().selectAll()
        self.blockSignals(False)
        self._read()

    def _read(self):
        text = self.currentText().strip()
        set_tone(self, None if ago_from(text) else "error")
        self.changed.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.entered.emit()
        else:
            super().keyPressEvent(event)


class TickBox(QComboBox):
    """A box whose list is of ticks, and stays open while one ticks. Closed it
    says how many are on: "5 of 8"."""

    changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Frequencies")
        self.setToolTip("Which frequencies to take")
        self.setModel(QStandardItemModel(self))
        self._always, self._most, self._why_most = (), 0, ""
        self._names, self._touched = (), False  # the user has ticked in them
        for watched in (self.view(), self.view().viewport()):
            watched.installEventFilter(self)

    def picked(self, choice):
        """The ``choice`` with those that are ticked here."""
        return choice._replace(chosen=tuple(self.on()))

    def offer(self, choice):
        """The names that a ``choice`` has for options, ticked those it has chosen:
        ``most`` of them at once, and those in ``always`` in any case."""
        self._always, self._most = choice.always, choice.most
        self._why_most = choice.why_most or f"At most {choice.most} at once"
        if self._touched and self._names == choice.options:
            return  # (they are as the user has them)
        self._names, self._touched = choice.options, False
        self.model().clear()
        for i, name in enumerate(choice.options):
            item = QStandardItem(name)
            item.setCheckable(True)
            item.setCheckState(Qt.Checked if i in choice.chosen else Qt.Unchecked)
            self.model().appendRow(item)
        self.setCurrentIndex(0)
        self._offer_ticks()

    def on(self):
        """The numbers of those that are ticked."""
        return [i for i in range(self.count()) if self.model().item(i).checkState() == Qt.Checked]

    def _offer_ticks(self):
        """Greyed what cannot change now, saying why."""
        on = self.on()
        for i in range(self.count()):
            item, why = self.model().item(i), ""
            if i in self._always:
                why = "The image on screen is always one of them"
            elif i in on and len(on) <= LEAST:
                why = "Two images at least"
            elif i not in on and len(on) >= self._most:
                why = self._why_most
            item.setEnabled(not why)
            item.setToolTip(why)
        self.update()

    def _toggle(self, index):
        item = self.model().itemFromIndex(index)
        if item is not None and item.isEnabled():
            item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)
            self._touched = True
            self._offer_ticks()
            self.changed.emit()

    def eventFilter(self, watched, event):
        view = self.view()
        if watched is view.viewport() and event.type() == QEvent.MouseButtonRelease:
            self._toggle(view.indexAt(event.pos()))
            return True
        if watched is view and event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Space:
                self._toggle(view.currentIndex())
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.hidePopup()
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Down, Qt.Key_Up, Qt.Key_Space, Qt.Key_F4):
            self.showPopup()
        else:
            event.ignore()  # (Enter makes the row)

    def wheelEvent(self, event):
        event.ignore()  # (there is no next one)

    def paintEvent(self, event):
        painter, option = QStylePainter(self), QStyleOptionComboBox()
        self.initStyleOption(option)
        on, of = len(self.on()), self.count()
        option.currentText = f"All {of}" if on == of else f"{on} of {of}"
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        painter.drawControl(QStyle.CE_ComboBoxLabel, option)


# --------------------------------------------------------- the small pictures
DARK = "#06070c"  # the sky in them


def small_picture(kind, live=True, ratio=1.0):
    """A small picture of what a row makes, dim where that cannot be made."""
    width, height = PICTURE
    pixmap = QPixmap(math.ceil(width * ratio), math.ceil(height * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    frame = QPainterPath()
    frame.addRoundedRect(QRectF(0.5, 0.5, width - 1, height - 1), 5, 5)
    painter.setClipPath(frame)
    painter.fillRect(0, 0, width, height, QColor(DARK))
    painter.setOpacity(1.0 if live else 0.38)
    painter.setPen(Qt.NoPen)
    _PICTURES[kind](painter)
    painter.setClipping(False)
    painter.setOpacity(1)
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(QColor(theme_manager.palette["line"]), 1))
    painter.drawPath(frame)
    painter.end()
    return pixmap


def _round(painter, x, y, radius, *stops):
    """A disk whose colours are ``stops``: (how far from its middle, colour)."""
    gradient = QRadialGradient(QPointF(x, y), radius)
    for at, colour in stops:
        gradient.setColorAt(at, QColor(colour))
    painter.setBrush(gradient)
    painter.drawEllipse(QPointF(x, y), radius, radius)


def _glow(painter, x, y, radius, colour, strength=1.0):
    """A radio source: its light is added to what is there."""
    full, none = QColor(colour), QColor(colour)
    full.setAlphaF(strength)
    none.setAlphaF(0)
    painter.setCompositionMode(QPainter.CompositionMode_Screen)
    _round(painter, x, y, radius, (0, full), (0.45, full), (1, none))
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)


def _disk(painter, x, y, radius):
    """The Sun in the extreme ultraviolet."""
    _round(painter, x, y, radius, (0, "#5a5a62"), (0.86, "#74747c"), (1, "#b4b4bb"))


def _frequencies(painter):
    _glow(painter, 12, 13, 11, "#4a2f7a", 0.8)
    for k, colour in enumerate(reversed(palette(5))):
        _glow(painter, 17 + 3.6 * k, 14 + 2.7 * k, 4.6 + 1.1 * k, colour)


def _euv(painter):
    _disk(painter, 17, 16, 10.5)
    _glow(painter, 28, 19, 7.5, "#ff8a1e", 0.95)


def _corona(painter):
    _round(painter, 20, 16, 19, (0, "#d9d9df"), (1, "#1d1d22"))
    _round(painter, 20, 16, 9, (0, DARK), (1, DARK))
    _disk(painter, 20, 16, 4.6)


def _contours(painter):
    painter.fillRect(0, 0, *PICTURE, QColor("#3a1560"))
    _round(painter, 17, 15, 12, (0, "#2b7f8c"), (0.8, "#3a4a86"), (1, "#3a1560"))
    painter.setBrush(Qt.NoBrush)
    for k, colour in enumerate(reversed(palette(4))):
        painter.setPen(QPen(QColor(colour), 1.3))
        painter.drawEllipse(QPointF(20 + 3.4 * k, 14.5 + 2.4 * k), 3.6 + 1.3 * k, 3.0 + k)


def _times(painter):
    for k, colour in enumerate(("#ff2a2a", "#2aff2a", "#3a4aff")):
        _glow(painter, 15 + 5 * k, 18 - 2 * k, 7.5, colour)


def _stokes(painter):
    _disk(painter, 20, 16, 10.5)
    _glow(painter, 15, 13, 5.5, "#ff4a3a")
    _glow(painter, 26, 19, 5.5, "#3a7bff")


def _page(painter):
    for k, colour in enumerate(("#ff5a4a", "#4fe05a", "#4a8cff")):
        turn = math.radians(120 * k)
        _glow(painter, 20 + 5.2 * math.sin(turn), 16.6 - 5.2 * math.cos(turn), 8, colour, 0.9)


def _with(painter):
    _glow(painter, 16, 14, 9, "#ff7a2a", 0.95)
    _glow(painter, 25, 19, 9, "#3a9aff", 0.95)


def _channels(painter):
    _disk(painter, 20, 16, 11)
    _glow(painter, 14, 12, 6, "#ffb03a", 0.7)
    _glow(painter, 25, 20, 6, "#4ad6ff", 0.7)


# --- side by side


def _tiles(columns, rows, gap=2.0):
    """The places of so many small pictures in the picture, with a dark gap between
    them."""
    width, height = PICTURE
    wide, tall = (width - 3 - gap * (columns - 1)) / columns, (height - 3 - gap * (rows - 1)) / rows
    return [
        QRectF(1.5 + column * (wide + gap), 1.5 + row * (tall + gap), wide, tall)
        for row in range(rows) for column in range(columns)
    ]


def _tile(painter, place, source=None, colour="#ffd24a", disk=False, ground="#2a1245", halo="#b04a7a"):
    """One of several pictures: its ground, the Sun in it, and a radio ``source``
    (x, y, radius, strength), as parts of its size."""
    painter.save()
    painter.setClipRect(place, Qt.IntersectClip)
    painter.fillRect(place, QColor(ground))
    middle, size = place.center(), min(place.width(), place.height())
    if disk:
        painter.fillRect(place, QColor("#15151b"))
        _disk(painter, middle.x(), middle.y(), 0.42 * size)
    if source:
        x, y, radius, strength = source
        _glow(painter, middle.x() + x * size, middle.y() + y * size, radius * size, halo, strength)
        _glow(painter, middle.x() + x * size, middle.y() + y * size, 0.55 * radius * size, colour, strength)
    painter.restore()


def _next(painter):
    first, second = _tiles(2, 1)
    _tile(painter, first, (0.05, 0.02, 0.5, 1.0))
    _tile(painter, second, disk=True)


def _apart(painter):
    for place, colour in zip(_tiles(3, 1), reversed(palette(3))):  # (as it has them on top of each other)
        _tile(painter, place, (0.0, 0.0, 0.62, 1.0), colour, ground="#17171d", halo=colour)


def _spectrum(painter):
    for n, place in enumerate(_tiles(2, 2)):
        _tile(painter, place, (0.22 - 0.14 * n, 0.08 * n - 0.1, 0.38 + 0.1 * n, 1.0))


def _three(painter):
    for n, place in enumerate(_tiles(3, 1)):
        _tile(painter, place, (0.24 * (n - 1), 0.3 * (1 - n), 0.6, 0.85))


def _peak(painter):
    for n, place in enumerate(_tiles(3, 1)):
        _tile(painter, place, (0.0, 0.1, (0.4, 0.95, 0.55)[n], (0.55, 1.0, 0.75)[n]), "#fff2b0" if n == 1 else "#d98a5a")


def _places(painter):
    pen = QPen(QColor("#8a8a96"), 1, Qt.DashLine)
    pen.setDashPattern([2.5, 2])
    first, second = _tiles(2, 1)
    _tile(painter, first, (0.05, 0.02, 0.5, 1.0))
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawRect(second.adjusted(1, 1, -1, -1))
    middle = second.center()
    painter.setPen(QPen(QColor("#8a8a96"), 1))
    painter.drawLine(middle - QPointF(3, 0), middle + QPointF(3, 0))
    painter.drawLine(middle - QPointF(0, 3), middle + QPointF(0, 3))


def _pick(painter):
    for n, place in enumerate(_tiles(4, 3, 1.4)):
        _tile(painter, place, (0.03 * (n % 4), 0.0, 0.3 + 0.05 * (n % 5), 0.5 + 0.12 * (n % 4)))
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(QColor("#ffffff"), 1.2))
    painter.drawRect(_tiles(4, 3, 1.4)[5].adjusted(-0.6, -0.6, 0.6, 0.6))


# --- a difference, in the colours it is drawn with (processing/colormaps.py): orange is
# more, blue is less, grey what stayed the same

SAME = "#636363"
MORE, LESS = ("#f6c894", "#f27000", "#b6442b"), ("#9adcfb", "#0d7cdf", "#356dbc")  # from its middle outwards


def _change(painter, *blobs):
    painter.fillRect(0, 0, *PICTURE, QColor(SAME))
    for x, y, radius, (middle, colour, edge) in blobs:
        clear = QColor(edge)
        clear.setAlphaF(0)
        _round(painter, x, y, radius, (0, middle), (0.4, colour), (0.7, edge), (1, clear))


def _running(painter):
    _change(painter, (16, 18, 9, LESS), (24, 14, 9, MORE))


def _over(painter):
    _change(painter, (12, 20, 9, LESS), (28, 12, 9.5, MORE))


def _base(painter):
    _change(painter, (20, 16, 13, MORE))


def _ratio(painter):
    _change(painter, (20, 16, 15, ("#f3e2cb", "#f7ac62", "#d54200")))  # (many times as bright)


def _this(painter):
    _change(painter, (20, 16, 13, LESS))


def _other(painter):
    _change(painter, (14, 14, 9, MORE), (27, 19, 7, LESS))


_PICTURES = {
    "page": _page,
    "with": _with,
    "frequencies": _frequencies,
    "euv": _euv,
    "corona": _corona,
    "contours": _contours,
    "times": _times,
    "stokes": _stokes,
    "channels": _channels,
    "radio": _euv,
    "next": _next,
    "apart": _apart,
    "spectrum": _spectrum,
    "three": _three,
    "peak": _peak,
    "places": _places,
    "pick": _pick,
    "running": _running,
    "over": _over,
    "base": _base,
    "ratio": _ratio,
    "this": _this,
    "other": _other,
}
