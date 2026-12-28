"""
The status line at the foot of the window.

At its left what is under the pointer: the position in the words of the frame
shown, the value of the image there with its unit, and the pixel; on a page of
several images the value of each after its letter. They can be read for some
seconds after the pointer has left, and are those of the next image if one steps
on meanwhile. Else a line about the tool in the hand or, while images play or are
stepped through, the file on the screen. At its right what the program says, for
some seconds, and the server while there is one.

A pane says what is under the pointer through its ``cursor_readout`` (a
:class:`PointerReadout`), a page what each of its panes has there through its
``cursor_values`` (:class:`PaneValues`).
"""

from typing import NamedTuple

from PyQt5.QtCore import QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFontMetricsF, QPainter
from PyQt5.QtWidgets import QHBoxLayout, QSizePolicy, QStatusBar, QStyle, QStyleOption, QWidget

from ..ui.styles import FONT_CAPTION, SPACE_L, SPACE_M, text_font, theme_manager
from ..ui.widgets import ElidedLabel, with_widest_digits
from .compare_sync import format_value

HEIGHT = 26
SAID_MS = 6000  # how long what is said stands there...
READING_MS = 60  # ...or this for each letter, where that is longer
READ_ON_MS = 10_000  # how long the values can be read after the pointer has left the picture
NAME_GAP = 6  # pixels between the name of a thing and what it is
# The two parts of a position, by the frame it is in
PARTS = {"RA/Dec": ("RA", "Dec"), "Solar XY": ("X", "Y")}
NOTHING = "—"


def tool_line(pane):
    """What to do with the tool in the hand of ``pane``, in a line; "" without
    an image, and where a card over the picture says it. While other images
    pass on its screen: the name of the file there."""
    if pane is None or pane.current_image_data is None:
        return ""
    if pane.passing is not None:
        return pane.shown_name(pane.passing.path)
    card = pane.page.tool_card
    return "" if card is not None and card.says_the_line() else pane.tool_line()


def _signed(number):
    """With the minus of the positions beside it."""
    return f"−{number[1:]}" if number.startswith("-") else number


def _line_of(widget):
    """The status line of the window ``widget`` is in, None if it has none."""
    return getattr(widget.window(), "status_line", None)


class Word(NamedTuple):
    """A thing said of the place under the pointer: "Dec", "−4°15′18″"."""

    name: str
    value: str
    unit: str = ""
    spare: bool = False  # the first to go where there is no room for all


class PointerReadout:
    """What is under the pointer in ``pane``, which the status line of its
    window says: ``show_cursor`` with the pixel, the position and the value
    there, ``set_state`` with why there is nothing to say ("no image", "off the
    image")."""

    def __init__(self, pane):
        self.pane = pane
        self.state = "no image"
        self.frame = ""
        self._said = {}

    def set_frame_name(self, name):
        """The position is in this frame ("RA/Dec", "Solar XY"), "" for none."""
        self.frame = name

    def set_state(self, state):
        self.state, self._said = state, {}
        self._tell(False)

    def show_cursor(self, pixel, world, value, state=""):
        """``state`` says which image of a composite the value is of."""
        self.state, self._said = state, {"Pixel": pixel, "World": world, "Value": value}
        self._tell(True)

    def pointer_left(self):
        """The pointer has gone to something else than the picture."""
        line = _line_of(self.pane)
        if line is not None:
            line.pointer_left(self)

    def text(self, what):
        """The "Pixel", the "World" position or the "Value" as it was said
        last, "—" for nothing."""
        return self._said.get(what) or NOTHING

    def _tell(self, there):
        line = _line_of(self.pane)
        if line is not None:
            line.point_at(self, there)

    def image_passes(self):
        """Another image is on the screen of the pane, before its own, or no
        longer."""
        line = _line_of(self.pane)
        if line is not None:
            line.refresh()

    def follow_tools(self, actions):
        """The line about the tool in the hand is that of the one chosen."""
        for action in actions:
            action.toggled.connect(self._tell_the_tool)

    def _tell_the_tool(self, on):
        line = _line_of(self.pane)
        if on and line is not None:
            self.pane.call_later(0, line.refresh)  # (once the pane has it in the hand)

    def words(self, of_each=()):
        """The words of it. ``of_each``: the values of all the panes of the
        page, in the place of this one's."""
        world, value, pixel = (self._said.get(what) or "" for what in ("World", "Value", "Pixel"))
        names, parts = PARTS.get(self.frame), world.split(", " if ", " in world else " ", 1)
        if names and len(parts) == 2:
            said = [Word(*part) for part in zip(names, parts)]
        else:
            said = [Word("", world)] if world else []
        if of_each:
            said += of_each
        elif value:
            number, _, unit = value.partition(" ")
            said.append(Word(self.state, _signed(number), unit))
        if pixel:
            said.append(Word("Pixel", pixel, spare=bool(of_each)))
        return said


class PaneValues:
    """What each pane of ``page`` has at the place under the pointer."""

    def __init__(self, page):
        self._page = page
        self._values = {}

    def show_values(self, values):
        """``values``: pane -> value, None where it does not have the place."""
        self._values = values
        if self._page.layout_size > 1:
            line = _line_of(self._page)
            if line is not None:
                line.refresh()

    def clear(self):
        self._values = {}

    def words(self):
        """"A", its value, "B"...: none on a page of one image. The unit once,
        at the end, where they have all the same."""
        page = self._page
        there = [pane for pane in page.panes if pane in self._values] if page.layout_size > 1 else []
        units = {pane.value_unit() for pane in there if self._values[pane] is not None}
        words = [Word(page.letter(pane), _signed(format_value(self._values[pane]))) for pane in there]
        if words and len(units) == 1:
            words[-1] = words[-1]._replace(unit=units.pop())
        return words


class _Pointed(QWidget):
    """The left part, painted: what is under the pointer, each thing in a
    column of its own. A column gets wider for what it has to say, and no
    narrower while the pointer moves on: nothing in it jumps to and fro."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._words, self._widths, self._kind = [], [], None
        self._line = ""  # said while the pointer is elsewhere
        self._ink = "text"

    def show_words(self, words, left=False):
        """``left``: the pointer is not there any more."""
        self._ink = "text_2" if left else "text"
        kind = [(word.name, word.unit) for word in words]
        if kind != self._kind:
            self._kind, self._widths = kind, [0.0] * len(words)
        metrics, before = self._metrics(), list(self._widths)
        for place, word in enumerate(words):
            width = metrics.horizontalAdvance(with_widest_digits(metrics, word.value))
            self._widths[place] = max(self._widths[place], width)
        self._words = words
        self.setAccessibleName("  ".join(" ".join(filter(None, word[:3])) for word in words))
        if self._widths != before:
            self.updateGeometry()
        self.update()

    def show_line(self, text):
        if self._words or text != self._line:
            self._words, self._kind, self._line = [], None, text
            self.setAccessibleName(text)
            self.updateGeometry()
            self.update()

    def _metrics(self):
        return QFontMetricsF(text_font(FONT_CAPTION))

    def _placed(self, spare=True):
        """(where it begins, the word, the width of its value) of each, and
        where the last one ends. Without the ``spare`` ones if False."""
        metrics, x, placed = self._metrics(), 0.0, []
        for word, width in zip(self._words, self._widths):
            if word.spare and not spare:
                continue
            x += SPACE_L if placed else 0
            placed.append((x, word, width))
            x += width + (metrics.horizontalAdvance(word.name) + NAME_GAP if word.name else 0)
            x += metrics.horizontalAdvance(f" {word.unit}") if word.unit else 0
        return placed, x

    def sizeHint(self):
        return QSize(int(self._placed()[1]) + 1, HEIGHT)

    def minimumSizeHint(self):
        return QSize(int(self._placed(spare=False)[1]) + 1, HEIGHT)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setFont(text_font(FONT_CAPTION))
        metrics, palette = self._metrics(), theme_manager.palette

        def write(x, width, words, ink, align=Qt.AlignLeft):
            painter.setPen(QColor(palette[ink]))
            painter.drawText(QRectF(x, 0, width, self.height()), Qt.AlignVCenter | align, words)

        if not self._words:
            write(0, self.width(), metrics.elidedText(self._line, Qt.ElideRight, self.width()), "text_3")
            return
        placed, end = self._placed()
        if end > self.width():
            placed, _end = self._placed(spare=False)
        for x, word, width in placed:
            if word.name:
                wide = metrics.horizontalAdvance(word.name)
                write(x, wide + 1, word.name, "text_3")
                x += wide + NAME_GAP
            write(x - 1, width + 1, word.value, self._ink, Qt.AlignRight)
            if word.unit:
                write(x + width, metrics.horizontalAdvance(f" {word.unit}") + 1, f" {word.unit}", "text_2")


class StatusLine(QStatusBar):
    """``showMessage`` and ``currentMessage`` are Qt's: what was said last is
    known for as long as the caller wants, and seen for some seconds. ``pane``
    gives the pane that is worked on."""

    def __init__(self, pane, parent=None):
        super().__init__(parent)
        self._pane = pane
        self._readout = None  # that of the pane the pointer is over
        self._left = QTimer(self, singleShot=True, interval=READ_ON_MS)  # it runs once the pointer has left that
        self._left.timeout.connect(lambda: self.point_at(self._readout, False))
        self.setSizeGripEnabled(False)
        self.setFixedHeight(HEIGHT)
        self._row = QWidget(self)
        row = QHBoxLayout(self._row)
        row.setContentsMargins(SPACE_M, 0, SPACE_M, 0)
        row.setSpacing(SPACE_L)
        self.pointed = _Pointed()
        row.addWidget(self.pointed, 1)
        self.said = ElidedLabel(role="Caption", mode=Qt.ElideRight)
        self.said.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.said.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.said.hide()
        row.addWidget(self.said)
        self._quiet = QTimer(self, singleShot=True)
        self._quiet.timeout.connect(self._stop_saying)
        self.messageChanged.connect(self._say)

    def add(self, *widgets):
        """At the right end, after what is said."""
        for widget in widgets:
            self._row.layout().addWidget(widget)

    # ------------------------------------------------------ what is said
    def showMessage(self, text, timeout=0):
        super().showMessage(text, max(timeout, SAID_MS) if timeout else 0)
        self._say(text)  # (said again it is seen again, which is no change to Qt)
        if text and timeout > self._quiet.interval():
            self._quiet.start(timeout)

    def _say(self, text):
        self.said.setFullText(text)
        self.said.setVisible(bool(text))
        if text:
            self._quiet.start(max(SAID_MS, READING_MS * len(text)))

    def _stop_saying(self):
        """It was there long enough, unless the pointer is on it to read it."""
        if self.said.underMouse():
            self._quiet.start(1000)
        else:
            self.said.hide()

    # --------------------------------------------- what is under the pointer
    def point_at(self, readout, there):
        """The pointer is ``there``, over the image that ``readout`` is of, or
        no longer. (With the pointer gone there is another image at its place.)"""
        if there:
            self._readout = readout
            if self._left.isActive():
                (self._left.start if readout.pane.mouse_position() is None else self._left.stop)()
        elif readout is self._readout:
            self._readout = None
            self._left.stop()
        self.refresh()

    def pointer_left(self, readout):
        if readout is self._readout:
            self._left.start()
            self.refresh()

    def refresh(self):
        """What is there now: another image, or another tool."""
        readout, pane = self._readout, self._pane()
        if readout is not None and (pane is None or readout.pane.page is not pane.page):
            readout = self._readout = None  # (it is in a tab behind)
        if readout is None or self._left.isActive() and readout.pane.page.player.playing:
            self.pointed.show_line(tool_line(pane))
        else:
            self.pointed.show_words(readout.words(readout.pane.page.cursor_values.words()), left=self._left.isActive())

    # ---------------------------------------------------------- the frame
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._row.setGeometry(0, 1, self.width(), self.height() - 1)  # (the line above it)

    def paintEvent(self, _event):
        """The ground alone: Qt writes what is said over all the rest."""
        option = QStyleOption()
        option.initFrom(self)
        self.style().drawPrimitive(QStyle.PE_PanelStatusBar, option, QPainter(self), self)
