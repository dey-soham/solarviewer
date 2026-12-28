"""
What is said on the picture itself: small notes in its upper left corner, over the
plot and in no file.

A note is of something that is easily forgotten while one looks at the picture: that
it was read at a quarter of its resolution, that another image is taken away from it.
It has the way out of that beside its words. Like the legend of the contours it is
white on a dark ground in either theme: it belongs to the picture, not to the window.
"""

from typing import Callable, NamedTuple, Optional

from PyQt5.QtCore import QPoint, QRect, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QFontMetrics, QPainter
from PyQt5.QtWidgets import QAbstractButton, QWidget

from ..ui.icons import draw_icon
from ..ui.styles import FONT_CAPTION, RADIUS, RADIUS_S, text_font
from .screen_plot import LEGEND_GROUND

INSET = 8  # pixels from the frame of the picture, and between a note and what it keeps clear of
APART = 4  # between two of them
HEIGHT, PAD = 24, 8  # of one, and beside its words
CROSS = 12  # how large the x is
FIRST = ("difference", "resolution")  # these come before the others, in this order
WHITE = "#ffffff"

PARTS = {2: "half", 3: "a third of", 4: "a quarter of", 5: "a fifth of", 6: "a sixth of", 8: "an eighth of", 10: "a tenth of"}


class Note(NamedTuple):
    """One thing said on a picture."""

    words: str  # "Read at a quarter of its resolution"
    short: str = ""  # the same where the picture has no room for them: "1/4 resolution"
    act: str = ""  # what can be done about it, behind them: "Read it whole"
    run: Optional[Callable] = None  # what does it; without ``act``, for a click on the words
    tip: str = ""  # of that click
    end: Optional[Callable] = None  # what the x at its end does, if it has one
    end_tip: str = ""


class _Press(QAbstractButton):
    """A part of a note: words (which can be pressed or not), underlined if they
    are what can be done, or the x."""

    def __init__(self, note, link=False, cross=False):
        super().__init__(note)
        self.presses, self._cross = True, cross
        # (the font of a widget is that of the style sheet)
        self._letters = text_font(FONT_CAPTION)
        self._letters.setUnderline(link)
        self.setFocusPolicy(Qt.TabFocus)  # (a click leaves the keys to the picture)
        self.hide()

    def say(self, words, name, tip, presses=True):
        self.setText(words)
        self.setAccessibleName(name or words)
        self.setToolTip(tip)
        self.presses = presses
        self.setFocusPolicy(Qt.TabFocus if presses else Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor if presses and not self._cross else Qt.ArrowCursor)
        self.update()

    def sizeHint(self):
        words = QFontMetrics(self._letters).horizontalAdvance(self.text()) + 2 * RADIUS
        return QSize(HEIGHT if self._cross else words, HEIGHT)

    def mousePressEvent(self, event):
        if self.presses:
            super().mousePressEvent(event)  # (else it is the note that is pressed, which does nothing)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    leaveEvent = enterEvent

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.presses and (self.underMouse() or self.isDown()):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, 72 if self.isDown() else 40))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0, 3, 0, -3), RADIUS_S, RADIUS_S)
        if self._cross:
            at = QRectF(0, 0, CROSS, CROSS)
            at.moveCenter(QRectF(self.rect()).center())
            draw_icon(painter, "x", at, WHITE)
            return
        painter.setPen(QColor(WHITE))
        painter.setFont(self._letters)
        painter.drawText(self.rect(), Qt.AlignCenter, self.text())


class _OnPicture(QWidget):
    """A note as it stands on the picture."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self.note, self._room = None, None
        self.setCursor(Qt.ArrowCursor)
        self._words, self._act, self._end = _Press(self), _Press(self, link=True), _Press(self, cross=True)
        self._words.clicked.connect(lambda: self.note.run())
        self._act.clicked.connect(lambda: self.note.run())
        self._end.clicked.connect(lambda: self.note.end())

    def say(self, note, room):
        """Say ``note`` in no more than ``room`` pixels; whether there is room for it."""
        if (note, room) != (self.note, self._room):
            self.note, self._room = note, room
            self._lay_out(note, room)
        return self.width() <= room

    def _lay_out(self, note, room):
        self.setAccessibleName(note.words)
        ways = [(note.words, note.act), (note.short or note.words, note.act)]
        if note.act:
            ways.append((note.short or note.words, ""))  # (a click on it does what the link would)
        for words, act in ways:
            presses = note.run is not None and not act
            self._words.say(words, note.words, " · ".join(filter(None, (note.act, note.tip))) if presses else "", presses)
            self._act.say(act, "", note.tip)
            parts = [self._words, *([self._act] if act else ()), *([self._end] if note.end else ())]
            width = sum(part.sizeHint().width() for part in parts) + PAD - RADIUS + (0 if note.end else PAD - RADIUS)
            if width <= room:
                break
        self._end.say("", note.end_tip, note.end_tip)
        x = PAD - RADIUS
        for part in (self._words, self._act, self._end):
            part.setVisible(part in parts)
            if part in parts:
                part.setGeometry(x, 0, part.sizeHint().width(), HEIGHT)
                x += part.width()
        self.resize(width, HEIGHT)

    def mousePressEvent(self, event):
        event.accept()  # (it is no part of the picture that could be dragged)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, round(255 * LEGEND_GROUND)))
        painter.drawRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)


class PictureNotesMixin:
    """The notes on the picture of a pane.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``canvas``, ``difference_on_picture``, ``_downsample``, ``downsample_toggle``,
    ``_nav_axes``, ``page``, ``_region_layer``
    """

    def init_notes(self):
        self._notes = {}  # what is said, by a name of each: a Note
        self._notes_shown = {}  # the widgets of those, made when there is something to say
        self._legend_at = None  # where the legend of the contours is on the canvas

    def say_on_picture(self, name, note):
        """Say ``note`` (a Note) on the picture, in the place of what was said
        under the same ``name``; None: nothing more."""
        if self._notes.get(name) == note:
            return
        self._notes[name] = note
        if note is None:
            del self._notes[name]
            gone = self._notes_shown.pop(name, None)
            if gone is not None:
                gone.hide()
                gone.deleteLater()
        self.place_notes()

    def say_what_is_shown(self):
        """Say what is easily forgotten of the image on screen."""
        self.say_on_picture("difference", self.difference_on_picture())
        self.say_on_picture("resolution", self._resolution_note())

    def _resolution_note(self):
        """That the image was not read whole, and the way to have that."""
        factor = getattr(self, "_downsample", 1) or 1
        if factor < 2:
            return None
        return Note(
            f"Read at {PARTS.get(factor, f'1/{factor} of')} its resolution", f"1/{factor} resolution", "Read it whole",
            self._read_it_whole, "Reads this image again, and the next ones, with all their pixels",
        )

    def _read_it_whole(self):
        self.downsample_toggle.setChecked(False)

    def place_notes(self):
        """The notes in their places: under each other from the upper left corner of
        the picture, below the legend of the contours and the card of the tool
        in the hand where those would cover them."""
        if not self._notes:
            return
        area = self._picture_area()
        kept = [at for at in (self._legend_at, self._tool_card_at()) if at is not None]
        at = area.topLeft() + QPoint(INSET, INSET)
        for name in sorted(self._notes, key=lambda name: FIRST.index(name) if name in FIRST else len(FIRST)):
            shown = self._notes_shown.get(name)
            if shown is None:
                shown = self._notes_shown[name] = _OnPicture(self.canvas)
            fits = shown.say(self._notes[name], area.width() - 2 * INSET)
            for other in kept:
                if QRect(at, shown.size()).intersects(other):
                    at.setY(other.bottom() + 1 + INSET)
            fits = fits and at.y() + HEIGHT + INSET <= area.bottom()
            if fits:
                shown.move(at)
                shown.raise_()
                at += QPoint(0, HEIGHT + APART)
            shown.setVisible(fits)

    def notes_on_picture(self):
        """The widgets of the notes, over the canvas."""
        return list(self._notes_shown.values())

    def _picture_area(self):
        """The picture on the canvas, empty without one."""
        if self._nav_axes() is None:
            return QRect()
        return self._region_layer.axes_rect().toAlignedRect() & self.canvas.rect()

    def _tool_card_at(self):
        """Where the card of the tool in the hand is on this canvas, or None."""
        card = getattr(getattr(self, "page", None), "tool_card", None)
        if card is None or card.pane is not self or card.isHidden():
            return None
        return card.geometry().translated(-self.canvas.mapTo(card.parentWidget(), QPoint(0, 0)))

    def find_legend(self, ax):
        """(The canvas is drawn.) Where the legend of the contours is on it."""
        legend = ax.get_legend() if ax is not None else None
        self._legend_at = None
        if legend is not None and legend.get_visible():
            x0, y0, x1, y1 = legend.get_window_extent().extents
            corners = (self._region_layer.from_display(*corner) for corner in ((x0, y1), (x1, y0)))
            self._legend_at = QRectF(*corners).toAlignedRect()
