"""
A status line: at its left what is under the pointer, each thing in a column of
its own, or a line of words; at its right what the program says, for some
seconds, and what is always to be seen there. The main window's, with what it
says of its images, is in core/status_line.py.
"""

from typing import NamedTuple

from PyQt5.QtCore import QObject, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFontMetricsF, QPainter
from PyQt5.QtWidgets import QHBoxLayout, QSizePolicy, QStatusBar, QStyle, QStyleOption, QWidget

from .styles import FONT_CAPTION, SPACE_L, SPACE_M, text_font, theme_manager
from .widgets import ElidedLabel, with_widest_digits

HEIGHT = 26
SAID_MS = 6000  # how long what is said stands there...
READING_MS = 60  # ...or this for each letter, where that is longer
READ_ON_MS = 10_000  # how long the values can be read after the pointer has left the picture
NAME_GAP = 6  # pixels between the name of a thing and what it is


class Word(NamedTuple):
    """A thing said of the place under the pointer: "Dec", "−4°15′18″"."""

    name: str
    value: str
    unit: str = ""
    spare: bool = False  # the first to go where there is no room for all


class Pointed(QWidget):
    """The left part, painted: what is under the pointer, each thing in a
    column of its own. A column gets wider for what it has to say, and no
    narrower while the pointer moves on: nothing in it jumps to and fro."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._words, self._widths, self._kind = [], [], None
        self._line, self._of_it = "", False  # said while the pointer is elsewhere, or (True) of what it is over
        self._ink = "text"

    def show_words(self, words, left=False):
        """``left``: the pointer is not there any more."""
        self._ink = "text_2" if left else "text"
        kind = [(word.name, word.unit) for word in words]
        if kind != self._kind:
            self._kind, self._widths = kind, [0.0] * len(words)
        metrics, before = self._metrics(), list(self._widths)
        widest = with_widest_digits(metrics, "\n".join(word.value for word in words)).split("\n")
        for place in range(len(words)):
            self._widths[place] = max(self._widths[place], metrics.horizontalAdvance(widest[place]))
        self._words = words
        self.setAccessibleName("  ".join(" ".join(filter(None, word[:3])) for word in words))
        if self._widths != before:
            self.updateGeometry()
        self.update()

    def show_line(self, text, of_it=False):
        """What can be done here; or, ``of_it``, in a line what is under the pointer:
        that is not cut short for what is said at the right."""
        if self._words or (text, of_it) != (self._line, self._of_it):
            if self._words or of_it or self._of_it:  # (another line is cut to the room there is, and asks for none)
                self.updateGeometry()
            self._words, self._kind, self._line, self._of_it = [], None, text, of_it
            self.setAccessibleName(text)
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

    def _wide(self, spare=True):
        if self._of_it and not self._words:
            return self._metrics().horizontalAdvance(self._line)
        return self._placed(spare)[1]

    def sizeHint(self):
        return QSize(int(self._wide()) + 1, HEIGHT)

    def minimumSizeHint(self):
        return QSize(int(self._wide(spare=False)) + 1, HEIGHT)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setFont(text_font(FONT_CAPTION))
        metrics, palette = self._metrics(), theme_manager.palette

        def write(x, width, words, ink, align=Qt.AlignLeft):
            painter.setPen(QColor(palette[ink]))
            painter.drawText(QRectF(x, 0, width, self.height()), Qt.AlignVCenter | align, words)

        placed, end = self._placed()
        if end > self.width():
            placed, _end = self._placed(spare=False)
        if not self._words:
            line = metrics.elidedText(self._line, Qt.ElideRight, self.width())
            write(0, self.width(), line, "text" if self._of_it else "text_3")
        for x, word, width in placed:
            if word.name:
                wide = metrics.horizontalAdvance(word.name)
                write(x, wide + 1, word.name, "text_3")
                x += wide + NAME_GAP
            write(x - 1, width + 1, word.value, self._ink, Qt.AlignRight)
            if word.unit:
                write(x + width, metrics.horizontalAdvance(f" {word.unit}") + 1, f" {word.unit}", "text_2")
        painter.end()


class UnderPointer(QObject):
    """What a ``status_line`` says of the place under the pointer, or, while that is
    elsewhere, ``how`` to go about the window."""

    def __init__(self, status_line, how):
        super().__init__(status_line)
        self._line, self._how, self._words = status_line.pointed, how, []
        self._read_on = QTimer(self, singleShot=True, interval=READ_ON_MS)
        self._read_on.timeout.connect(self._clear)
        self.say(())

    def explain(self, how):
        """Another ``how`` to go about the window: it shows something else, or nothing."""
        self._how = how
        if not self._words:
            self._line.show_line(how)

    def say(self, words):
        """``words``: a tuple as of a Word for each thing that there is to say."""
        self._read_on.stop()
        self._words = [Word(*word) for word in words]
        if self._words:
            self._line.show_words(self._words)
        else:
            self._line.show_line(self._how)

    def follow(self, words):
        """:meth:`say` them, or, without any, :meth:`leave`."""
        if words:
            self.say(words)
        else:
            self.leave()

    def leave(self):
        """The pointer is elsewhere: what was said can still be read, to write it down."""
        if self._words and not self._read_on.isActive():
            self._line.show_words(self._words, left=True)
            self._read_on.start()

    def _clear(self):
        self.say(())


class StatusLine(QStatusBar):
    """``showMessage`` and ``currentMessage`` are Qt's: what was said last is
    known for as long as the caller wants, and seen for some seconds. What is
    under the pointer goes to ``pointed``. ``sides``: how far it keeps from the
    edges of the window, as what is over it does."""

    def __init__(self, parent=None, sides=SPACE_M):
        super().__init__(parent)
        self.setSizeGripEnabled(False)
        self.setFixedHeight(HEIGHT)
        self._row = QWidget(self)
        row = QHBoxLayout(self._row)
        row.setContentsMargins(sides, 0, sides, 0)
        row.setSpacing(SPACE_L)
        self.pointed = Pointed()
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
        again = text == self.currentMessage()
        super().showMessage(text, max(timeout, SAID_MS) if timeout else 0)
        if again:
            self._say(text)  # (it is seen again, too, which is no change to Qt)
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

    # ---------------------------------------------------------- the frame
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._row.setGeometry(0, 1, self.width(), self.height() - 1)  # (the line above it)

    def paintEvent(self, _event):
        """The ground alone: Qt writes what is said over all the rest."""
        option = QStyleOption()
        option.initFrom(self)
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PE_PanelStatusBar, option, painter, self)
        painter.end()
