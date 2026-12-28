"""
The rows of the inspector's page Images: one for each image of a composite, and
one for each of the pictures side by side. A click chooses a row; what stands
under the rows is about that one.

What is done to a row it says by the number of its image; the page does it.
"""

from typing import NamedTuple

from PyQt5.QtCore import QEvent, QPoint, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from .icons import TILE, IconLabel, draw_tile, set_icon
from .styles import CONTROL_HEIGHT, CONTROL_SMALL, SPACE_XS, set_tone, theme_manager, themed
from .widgets import ElidedLabel, as_typed

BUTTON = CONTROL_SMALL  # a button in a row, wide and high
LINE = 2  # round the row that has the keys, inside it
# From the right edge of a row to that of its value: the eye and the x come after it
VALUES_END = LINE + SPACE_XS + 2 * (BUTTON + SPACE_XS)


class Line(NamedTuple):
    """What a row says of an image of a composite."""

    number: int  # which of the composite's it is
    name: str
    offset: str = ""  # its time against the picture's: "0.6 s later"
    short: str = ""  # the same where there is no room for words: "+0.6 s"
    value: str = ""  # its peak, or why it is not drawn
    colour: str = ""  # "#rrggbb", for which another can be chosen
    colours: tuple = ()  # or those it has from its faintest to its brightest, which are given
    given: str = ""  # and what they say
    shown: bool = True
    drawn: bool = True
    far: bool = False  # the offset is large enough to be a warning
    own: bool = False  # it is the image of the pane, which goes from one to the next
    why_kept: str = ""  # why it cannot be taken out, "" if it can
    busy: bool = False  # it is on its way
    tip: str = ""
    value_tip: str = ""  # what its value is, of one that is drawn


class PaneLine(NamedTuple):
    """What a row says of one of the pictures side by side."""

    number: int  # which of the page's places it has
    letter: str
    words: str  # what is in it: "13:26:41 · 110.74 MHz"
    note: str = ""  # why it does not go along with the others, in a word or two
    why: str = ""  # and in a sentence
    warns: bool = False  # that is not as the user has it
    tip: str = ""


class Note(QLabel):
    """A word on why a picture does not go along with the others."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Badge")
        self.setIndent(0)  # (Qt gives a label on a ground the width of an "x" besides)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.hide()

    def say(self, word, why="", warns=False):
        """Say ``word``, "" for nothing, and ``why`` in the tooltip. It ``warns`` of what
        is not as the user chose it."""
        self.setText(word)
        self.setToolTip(why)
        set_tone(self, "warning" if warns else None)
        self.setVisible(bool(word))


class _RowButton(QToolButton):
    """A button at the end of a row, for the mouse: on the row the keys do the same.
    One that is ``at_hand`` is seen while the pointer or the keys are on the row, or
    the row is chosen; one that cannot act, with its reason, only under the pointer."""

    def __init__(self, row, icon, name, slot, at_hand=False):
        super().__init__(row)
        self._row, self._at_hand = row, at_hand
        self.setObjectName("RowButton")
        self.setFixedSize(BUTTON, BUTTON)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName(name)
        set_icon(self, icon)
        self.clicked.connect(slot)

    def paintEvent(self, event):
        if not self._at_hand or (self._row.at_hand() if self.isEnabled() else self._row.underMouse()):
            super().paintEvent(event)


class _Offset(QLabel):
    """How far an image is in time, as fully as the name and the value beside it leave
    room for: "10 min 05 s earlier", "−10 min 05 s", "−10 min", or nothing. Its tooltip
    has the words then. ``fit_all``: one of the list says it otherwise, or has another
    width (ImageRows.fit_offsets)."""

    def __init__(self, fit_all):
        super().__init__()
        self.setObjectName("Caption")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._words, self._short, self._fit_all = "", "", fit_all

    def say(self, words, short=""):
        if (words, short) != (self._words, self._short):
            self._words, self._short = words, short
            self._fit_all()

    def words(self):
        return self._words

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_all()

    def has_room(self, form=None):
        """... for this ``form`` of it, or for the words."""
        return self.fontMetrics().horizontalAdvance(self._words if form is None else form) <= self.width()

    def fit(self, in_words):
        forms = self._words if in_words else self._short, self._short, " ".join(self._short.split()[:2])
        said = next(filter(self.has_room, forms), "")
        self.setText(said)
        self.setToolTip(self._words if said != self._words else "")


class _Row(QFrame):
    """A row of the list ``rows``, an ImageRows."""

    marks_focus = True  # (ui.focus_ring lays no ring round it)
    offset = None  # an _Offset, where it says how far its image is in time

    def __init__(self, rows):
        super().__init__(rows)
        self.setObjectName("LayerRow")
        self.setFixedHeight(CONTROL_HEIGHT)
        self.line, self.rows, self._pressed = None, rows, None
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, SPACE_XS, 0)
        self._layout.setSpacing(SPACE_XS)

    def mark(self, chosen):
        """It is the row that is chosen, or not."""
        if bool(self.property("chosen")) != chosen:
            self.setProperty("chosen", chosen)
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()

    def at_hand(self):
        return bool(self.property("chosen")) or self.underMouse() or self.hasFocus()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    # ------------------------------------------------- what is done to it
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._pressed = event.pos()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._pressed is None or not self.rows.can_move:
            return
        far = (event.pos() - self._pressed).manhattanLength() >= QApplication.startDragDistance()
        if far or self.rows.dragged is not None:
            self.rows.drag(self, self.mapToParent(event.pos()).y())

    def mouseReleaseEvent(self, event):
        pressed, self._pressed = self._pressed, None
        if self.rows.dragged is not None:
            self.rows.drop()
        elif event.button() == Qt.LeftButton and pressed is not None and self.rect().contains(event.pos()):
            self.rows.choose(self)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.rows.taken.emit(self.line.number)

    def contextMenuEvent(self, event):
        self.rows.choose(self)
        self.rows.menu_wanted.emit(self.line.number, event.globalPos())

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and self._takes(event):
            event.accept()  # (the window has other uses for some of them)
            return True
        return super().event(event)

    def _takes(self, event):
        """Whether the key of the ``event`` is for the row that has the keys."""
        if event.key() in (Qt.Key_Up, Qt.Key_Down):
            return self.rows.can_move or not event.modifiers() & Qt.AltModifier
        return event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_Delete)

    def keyPressEvent(self, event):
        key, with_alt = event.key(), bool(event.modifiers() & Qt.AltModifier)
        if key in (Qt.Key_Down, Qt.Key_Up):
            step = 1 if key == Qt.Key_Down else -1
            if with_alt and self.rows.can_move:
                self.rows.move_on(self, step)
            else:
                self.rows.go_from(self, step)
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            self.rows.taken.emit(self.line.number)
        elif key == Qt.Key_Space:
            self.rows.turned.emit(self.line.number, with_alt)
        elif key == Qt.Key_Delete:
            self.rows.remove_wanted.emit(self.line.number)
        elif key == Qt.Key_Escape and self.rows.dragged is not None:
            self.rows.drop(back=True)
        else:
            super().keyPressEvent(event)


class _Swatch(QToolButton):
    """The colour of an image as a small tile, or those it has from left to right; an
    outline alone where it is not seen. It paints itself: the icon of a button lies
    between two pixels of the screen at some scales, and one edge of a tile is gone."""

    def __init__(self):
        super().__init__()
        self.setObjectName("RowButton")
        self.setFixedSize(BUTTON, BUTTON)
        self.line = None

    def show_line(self, line):
        """The colour is that of the image that ``line``, a :class:`Line`, is about."""
        self.line = line
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)  # (its ground, under the pointer)
        line = self.line
        if line is None:
            return
        tile = QRectF(0, 0, TILE, TILE)
        tile.moveCenter(QRectF(self.rect()).center())
        painter = QPainter(self)
        if line.shown and line.drawn:
            draw_tile(painter, tile, line.colours or [line.colour])
        else:
            draw_tile(painter, tile, [], line.colour or theme_manager.palette["text_2"])
        painter.end()


class LayerRow(_Row):
    """An image of the composite: its colour, its name, how far it is in time, its
    value; the eye that hides it, and the x that takes it out."""

    def __init__(self, rows):
        super().__init__(rows)
        self.swatch = _Swatch()
        self.swatch.setFocusPolicy(Qt.NoFocus)  # (under the rows are the same colours)
        self.swatch.setAccessibleName("Its colour")
        self.swatch.clicked.connect(self._ask_colour)
        self.name, self.offset, self.value = ElidedLabel(), _Offset(rows.fit_offsets), QLabel()
        self.name.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.own = IconLabel("chevron-left-right", ink="text_3")
        self.own.setToolTip("‹ and › go through the images of this one, and what you measure is of it")
        self.value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.eye = _RowButton(self, "eye", "Hide it, or show it", self._turn_eye)
        self.close_button = _RowButton(self, "x", "Take it out", self._close, at_hand=True)
        for widget in (self.swatch, self.name, self.own):
            self._layout.addWidget(widget)
        self._layout.addWidget(self.offset, 1)
        self._layout.addWidget(self.value)
        self._layout.addWidget(self.eye)
        self._layout.addWidget(self.close_button)
        themed(self, lambda _palette: self._draw())

    def show_line(self, line):
        """The row says what is in ``line``, a :class:`Line`."""
        before, self.line = self.line, line
        # (every drawing lights all labels of the page: panels' show_image_context)
        for label in (self.name, self.offset, self.value):
            label.setEnabled(line.shown and line.drawn or label is self.value and not line.drawn)
        self.value.setText(line.value)
        self.offset.say(line.offset, line.short)
        if line == before:
            return
        self.name.setFullText(line.name)
        self.name.setToolTip(as_typed(line.tip))  # (which has the whole name of the file, however short it is here)
        self.own.setVisible(line.own)
        set_tone(self.offset, "warning" if line.far else None)
        self.value.setObjectName("" if line.drawn else "Caption")
        set_tone(self.value, "warning" if line.value and not line.drawn and not line.busy else None)
        self.close_button.setEnabled(line.busy or not line.why_kept)
        self.close_button.setAccessibleName("Stop fetching" if line.busy else "Take it out")
        self.close_button.setToolTip(
            "Do not wait for it" if line.busy else line.why_kept or "Take it out of the picture (Delete)"
        )
        self.setToolTip(as_typed(line.tip))
        self.value.setToolTip(line.value_tip)
        self.setAccessibleName(" ".join(filter(None, (line.name, line.offset, line.value))))
        self._draw()

    def show_value(self, value=None):
        """At the right the ``value`` of the image; None: what it said before."""
        text = self.line.value if value is None or not self.line.drawn else value
        if text != self.value.text():
            self.value.setText(text)
            self._layout.activate()  # (a longer one is whole at once)

    def show_other(self, name=None, offset="", short="", value=""):
        """Another image is on the screen in the place of this one: its ``name``, how
        far it is, its ``value``. Without a name: this one again."""
        if name is None:
            name, offset, short, value = self.line.name, self.line.offset, self.line.short, self.line.value
        if name != self.name.fullText():
            self.name.setFullText(name)
        if value != self.value.text():
            self.value.setText(value)
        self.offset.say(offset, short)

    def _draw(self):
        if self.line is None:
            return
        shown = self.line.shown
        set_icon(self.eye, "eye" if shown else "eye-off")
        self.eye.setToolTip(f"{'Hide' if shown else 'Show'} it (Space). With Alt: it alone, or all again")
        self.swatch.show_line(self.line)
        self.swatch.setEnabled(bool(self.line.colour))
        self.swatch.setToolTip("Another colour…" if self.line.colour else self.line.given)

    def _turn_eye(self):
        self.rows.turned.emit(self.line.number, bool(QApplication.keyboardModifiers() & Qt.AltModifier))

    def _ask_colour(self):
        self.rows.choose(self)
        self.rows.colour_wanted.emit(self.line.number, self.swatch.mapToGlobal(QPoint(0, self.swatch.height())))

    def _close(self):
        (self.rows.stop_wanted if self.line.busy else self.rows.remove_wanted).emit(self.line.number)


def with_a_part_less(words):
    """What an image is, "13:26:00 · 90.00 MHz · channel 1 of 4", in fewer ``words``:
    without the last part. But of the times of a cube the last says which, and what
    all of them have in common goes, the beginning."""
    before, _, last = words.rpartition(" · ")
    return words.partition(" · ")[2] if last.startswith("time ") else before


def in_whole_parts(metrics, words, room):
    """As many parts of these ``words`` as there is ``room`` for, the last one that is
    left cut short where it has too little itself."""
    fits = metrics.elidedText(words, Qt.ElideRight, room)
    if fits == words or " · " not in words:
        return fits
    return in_whole_parts(metrics, with_a_part_less(words), room)


class _Words(ElidedLabel):
    """What is in one of the pictures: whole parts of it, as many as there is room for."""

    def elided(self, mode, width):
        return in_whole_parts(self.fontMetrics(), self.fullText(), max(0, width - 2))


class PaneRow(_Row):
    """One of the pictures side by side: its letter, what is in it, and the x that
    closes it."""

    def __init__(self, rows):
        super().__init__(rows)
        self.badge, self.words, self.note = QLabel(), _Words(), Note(self)
        self.badge.setObjectName("PaneBadge")
        self.close_button = _RowButton(
            self, "x", "Close it", lambda: self.rows.remove_wanted.emit(self.line.number), at_hand=True
        )
        self.close_button.setToolTip("Close this picture (Delete)")
        self._layout.setContentsMargins(LINE, 0, SPACE_XS, 0)
        self._layout.addWidget(self.badge)
        self._layout.addSpacing(SPACE_XS)
        self._layout.addWidget(self.words, 1)
        self._layout.addWidget(self.note)
        self._layout.addWidget(self.close_button)

    def show_line(self, line):
        """The row says what is in ``line``, a :class:`PaneLine`."""
        before, self.line = self.line, line
        if line == before:
            return
        self.words.setFullText(line.words)
        self.badge.setText(line.letter)
        self.badge.setProperty("letter", line.letter)
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)
        self.note.say(line.note, line.why, line.warns)
        self.setToolTip(as_typed(line.tip))
        self.setAccessibleName(" ".join(filter(None, (line.letter, line.words, line.note))))


class ImageRows(QWidget):
    """The rows, of the class ``kind``. ``show_lines`` fills them; ``chosen`` is the
    number of the one that is chosen. Where they ``can_move`` a row is dragged to
    another place among them (Alt+Up, Alt+Down)."""

    picked = pyqtSignal(int)  # the user chose the image of this number
    taken = pyqtSignal(int)  # ... with a double click, or with Enter
    turned = pyqtSignal(int, bool)  # hide it, or show it; True: it alone, or all again
    colour_wanted = pyqtSignal(int, QPoint)  # another colour, to be chosen at this place of the screen
    menu_wanted = pyqtSignal(int, QPoint)
    remove_wanted = pyqtSignal(int)
    stop_wanted = pyqtSignal(int)  # it is not to be waited for
    moved = pyqtSignal(int, int)  # the row at this place among them is to be at that

    def __init__(self, kind, can_move=False, parent=None):
        super().__init__(parent)
        self._kind, self.can_move = kind, can_move
        self.rows, self.chosen = [], None
        self.dragged = self._to = None  # the row that is dragged, and the place it would have
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(0)
        self._mark = _Mark(self)

    def show_lines(self, lines, chosen=None):
        """A row for each of the ``lines``, from the top down; ``chosen`` is the number
        of the one that is chosen."""
        fewer = len(self.rows) > len(lines)
        while len(self.rows) > len(lines):
            row = self.rows.pop()
            row.hide()
            self._column.removeWidget(row)
            row.deleteLater()
        while len(self.rows) < len(lines):
            row = self._kind(self)
            self.rows.append(row)
            self._column.addWidget(row)
            row.show()  # (left to Qt, it came after the next painting)
        for row, line in zip(self.rows, lines):
            row.show_line(line)
        if fewer:
            self.fit_offsets()
        self.mark(chosen)

    def fit_offsets(self):
        """How far each image is in time is said in words where all of them have room
        for that: not "5.0 s later" over "−10 min"."""
        offsets = [row.offset for row in self.rows if row.offset is not None]
        in_words = all(offset.has_room() for offset in offsets)
        for offset in offsets:
            offset.fit(in_words)

    def mark(self, chosen):
        """The row of the image of this number is the one that is chosen. Tab comes
        to it; the arrow keys go from there to the others."""
        self.chosen = chosen
        stop = self.row_of(chosen) or next(iter(self.rows), None)
        for row in self.rows:
            row.mark(row.line.number == chosen)
            row.setFocusPolicy(Qt.StrongFocus if row is stop else Qt.ClickFocus)

    def row_of(self, number):
        return next((row for row in self.rows if row.line.number == number), None)

    def choose(self, row):
        """The user chose this ``row``."""
        if row.line.number != self.chosen:
            self.mark(row.line.number)
            self.picked.emit(row.line.number)

    def go_from(self, row, step):
        """The keys go ``step`` rows down (or up) from ``row``."""
        place = self.rows.index(row) + step
        if 0 <= place < len(self.rows):
            self.rows[place].setFocus(Qt.TabFocusReason)
            self.choose(self.rows[place])

    # ------------------------------------------------- to another place
    def move_on(self, row, step):
        """``row`` changes places with the one before it, or after it."""
        place = self.rows.index(row)
        if 0 <= place + step < len(self.rows):
            self.moved.emit(place, place + step)
            self.rows[place + step].setFocus(Qt.TabFocusReason)

    def drag(self, row, y):
        """The ``row`` is held at the height ``y``: a line shows where it would go."""
        self.dragged = row
        place, gap = self.rows.index(row), min(max(round(y / row.height()), 0), len(self.rows))
        self._to = gap - (gap > place)
        self.setCursor(Qt.ClosedHandCursor)
        self._mark.show_at(gap * row.height() if self._to != place else None)

    def drop(self, back=False):
        """The row that was dragged goes there; ``back``: it stays where it was."""
        place, to, self.dragged = self.rows.index(self.dragged), self._to, None
        self.unsetCursor()
        self._mark.show_at(None)
        if to != place and not back:
            self.moved.emit(place, to)


class _Mark(QWidget):
    """The line between two rows where one that is dragged would go."""

    HIGH = 2

    def __init__(self, rows):
        super().__init__(rows)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()

    def show_at(self, y):
        """At the height ``y`` of the rows; None: not at all."""
        self.setVisible(y is not None)
        if y is not None:
            rows = self.parentWidget()
            self.setGeometry(0, min(max(y - self.HIGH // 2, 0), rows.height() - self.HIGH), rows.width(), self.HIGH)
            self.raise_()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme_manager.palette["accent_text"]))
        painter.end()
