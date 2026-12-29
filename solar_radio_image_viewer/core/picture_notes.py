"""
What is said on the picture itself: small notes in its upper left corner, over the
plot and in no file.

A note is of something that is easily forgotten while one looks at the picture: that
it was read at a quarter of its resolution, that another image is taken away from it.
It has the way out of that beside its words. Like the legend of the contours it is
white on a dark ground in either theme: it belongs to the picture, not to the window.

While the image has the whole screen, without the header, it is also said what it is:
large, in the blank beside the picture, or as a note if there is too little of that.
"""

import re
from typing import Callable, NamedTuple, Optional

from PyQt5.QtCore import QPoint, QRect, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QFontMetrics, QPainter
from PyQt5.QtWidgets import QAbstractButton, QWidget

from ..ui.icons import draw_icon
from ..ui.styles import (
    FONT_BODY,
    FONT_CAPTION,
    FONT_SECTION,
    FONT_TITLE,
    RADIUS,
    RADIUS_S,
    SPACE_S,
    SPACE_XL,
    palette_for,
    text_font,
)
from ..ui.widgets import with_widest_digits
from .header import what_is_shown
from .screen_plot import LEGEND_GROUND, PIXEL

INSET = 8  # pixels from the frame of the picture, and between a note and what it keeps clear of
APART = 4  # between two of them
HEIGHT, PAD = 24, 8  # of one, and beside its words
CROSS = 16  # how large the x is
FIRST = ("image", "difference", "resolution")  # these come before the others, in this order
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
        else:
            painter.setPen(QColor(WHITE))
            painter.setFont(self._letters)
            painter.drawText(self.rect(), Qt.AlignCenter, self.text())
        painter.end()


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
        painter.end()


def _broken(line, metrics, room):
    """``line`` in lines of at most ``room`` pixels each, as far as its words allow."""
    lines = []
    for word in line.split(" "):
        longer = f"{lines[-1]} {word}" if lines else word
        if lines and metrics.horizontalAdvance(with_widest_digits(metrics, longer)) <= room:
            lines[-1] = longer
        else:
            lines.append(word)
    return lines


class _BesidePicture(QWidget):
    """What the image is, in the blank at the left of the picture: its time and
    frequency large, and the day and which of the images it is under them."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._said, self._lines = None, []

    def say(self, shown, dark, room):
        """Say what is ``shown`` (header.Shown), on a ``dark`` ground or a light one,
        as large as ``room`` pixels allow; whether they do at all."""
        if (shown, dark, room) != self._said:
            self._said = shown, dark, room
            for points in (FONT_TITLE, FONT_SECTION):
                self._lay_out(shown, palette_for("dark" if dark else "light"), points, room)
                if self.width() <= room:
                    break
            self.update()
        return self.width() <= room

    def _lay_out(self, shown, palette, points, room):
        # (two times that are compared stand under each other, and the second is not said again)
        first, small = re.split(r" · | (?=[−/] \d\d:)", shown.first), text_font(FONT_BODY)
        second = re.sub(r" \w+ (\d\d:\d\d:\d\d)\b", lambda at: "" if at[1] in shown.first else at[0], shown.second)
        second = [part for line in second.split(" · ") for part in _broken(line, QFontMetrics(small), room)]
        self._lines, width, y = [], 0, 0
        for lines, font, ink, over in (
            (first, text_font(points, "semibold"), palette["text"], 0),
            (second, small, palette["text_2"], SPACE_S),
        ):
            metrics, y = QFontMetrics(font), y + over
            for line in filter(None, lines):
                self._lines.append((line, font, QColor(ink), y + metrics.ascent()))
                width = max(width, metrics.horizontalAdvance(with_widest_digits(metrics, line)))
                y += metrics.lineSpacing()
        self.setAccessibleName(", ".join(line for line, *_ in self._lines))
        self.resize(width + 1, y)

    def paintEvent(self, _event):
        painter = QPainter(self)
        for line, font, ink, y in self._lines:
            painter.setFont(font)
            painter.setPen(ink)
            painter.drawText(0, y, line)
        painter.end()


class PictureNotesMixin:
    """The notes on the picture of a pane.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``canvas``, ``difference_on_picture``, ``_downsample``, ``downsample_toggle``,
    ``drawn_style``, ``forget_name``, ``_nav_axes``, ``page``, ``plot_is_dark``, ``_region_layer``,
    ``_rooms``
    """

    def init_notes(self):
        self._notes = {}  # what is said, by a name of each: a Note
        self._notes_shown = {}  # the widgets of those, made when there is something to say
        self._legend_at = None  # where the legend of the contours is on the canvas
        self._what_it_is = None  # what says what the image is, beside it on the whole screen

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
        self.forget_name()
        self._say_what_it_is()
        self.say_on_picture("difference", self.difference_on_picture())
        self.say_on_picture("resolution", self._resolution_note())

    def _say_what_it_is(self):
        """What the image is, while it has the whole screen and no header says so
        (each of several has a head)."""
        page = getattr(self, "page", None)
        alone = page is not None and page.layout_size == 1 and page.stands_alone() and self._nav_axes() is not None
        shown = what_is_shown(self) if alone else None
        beside = False
        if alone:
            if self._what_it_is is None:
                self._what_it_is = _BesidePicture(self.canvas)
                self._what_it_is.move(SPACE_XL, SPACE_XL)
            (_name, numbers), *_others = self._rooms(self.drawn_style())
            blank = self._picture_area().left() - round(numbers / PIXEL)
            beside = self._what_it_is.say(shown, self.plot_is_dark, blank - 2 * SPACE_XL)
        if self._what_it_is is not None:
            self._what_it_is.setVisible(beside)
        self.say_on_picture("image", Note(shown.first) if alone and not beside else None)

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
        return self._region_layer.axes_rect().toRect() & self.canvas.rect()  # (where its frame is painted)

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
