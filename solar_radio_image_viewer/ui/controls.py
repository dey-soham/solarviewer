"""
The controls that paint themselves, for what a style sheet cannot do: things
that glide, and buttons with their name under their icon.

- ``Switch``: on or off, at once
- ``Segments``: one of a few words, on a track with a thumb that glides
  (``widgets.segmented`` makes one)
- ``Slider``: how much of something, with its value beside it
- ``ToolButton``: a tool with its name under its icon
- ``Choice``: words with an arrow that open a menu of what they can be;
  ``RestOfChoice`` is one at the end of a track, for what has no word there
- ``SplitButton``: a main action, and at its arrow what belongs to it
- ``Section``: a heading over a block, with one action at its right, which can
  fold

Their colours are the tokens of ``ui.styles``, read as they are painted, so that
they follow the theme. What moves stands still where the user wants no motion
(``ui.styles.reduce_motion``).
"""

from PyQt5.QtCore import (
    QEasingCurve,
    QEvent,
    QPointF,
    QRect,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt5.QtGui import QColor, QFontMetrics, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .icons import draw_icon, set_icon
from .popups import note
from ..utils.saved_settings import saved
from .styles import (
    CONTROL_HEIGHT,
    CONTROL_SMALL,
    FONT_BODY,
    FONT_CAPTION,
    RADIUS,
    RADIUS_S,
    SPACE_M,
    SPACE_S,
    reduce_motion,
    text_font,
    theme_manager,
)

GLIDE_MS = 120  # a thumb or a knob to its new place
FOLD_MS = 160  # a section, open or shut
HOLD_MS = 400  # a tool held down for so long is asked what else it can be
_NO_LIMIT = 16777215  # (Qt's QWIDGETSIZE_MAX)


def _colour(token):
    return QColor(theme_manager.palette[token])


class Glide(QVariantAnimation):
    """What moves a part of the widget ``owner``: ``go(start, end)`` calls
    ``each``, a method of it, with the values on the way there, or at once with
    the end where nothing is to move or the widget is not in sight.

    One for each thing that moves, made with its widget and as long there. (One
    made for each move, with a function of its own to call, ended the program
    now and then: Python took the function away while Qt was still calling it.)"""

    def __init__(self, owner, each, duration=GLIDE_MS):
        super().__init__(owner)
        self._each = each.__name__
        self.setDuration(duration)
        self.setEasingCurve(QEasingCurve.OutCubic)
        self.valueChanged.connect(each)

    def go(self, start, end):
        self.stop()
        if not self.parent().isVisible() or reduce_motion():
            getattr(self.parent(), self._each)(float(end))
            return
        self.setStartValue(float(start))
        self.setEndValue(float(end))
        self.start()


class Switch(QCheckBox):
    """On or off, which acts at once: a track of 32 x 18 whose knob glides, and
    its words. Among the choices of a form take a QCheckBox."""

    TRACK = QSize(32, 18)

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setObjectName("Switch")
        self._knob = 0.0  # where the knob is: 0 off, 1 on
        self._glide = Glide(self, self._move)
        self.toggled.connect(self._turn)

    def _turn(self, on):
        self._glide.go(self._knob, 1.0 if on else 0.0)

    def _move(self, value):
        self._knob = value
        self.update()

    def showEvent(self, event):
        self._knob = 1.0 if self.isChecked() else 0.0
        super().showEvent(event)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def sizeHint(self):
        words = self.fontMetrics().horizontalAdvance(self.text().replace("&", ""))
        high = max(CONTROL_SMALL, self.fontMetrics().height() + 4)
        return QSize(self.TRACK.width() + (SPACE_S + words + 2 if words else 0), high)

    def minimumSizeHint(self):
        return QSize(self.TRACK.width(), self.sizeHint().height())

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, _event):
        if self._glide.state() != Glide.Running:
            self._knob = 1.0 if self.isChecked() else 0.0  # (it may have been set without its signals)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width, height = self.TRACK.width(), self.TRACK.height()
        track = QRectF(0, (self.height() - height) / 2, width, height)
        over = self.isEnabled() and self.underMouse()
        off, on = _colour("text_3" if over else "edge"), _colour("accent_over" if over else "accent")
        colour = QColor.fromRgbF(*(a + (b - a) * self._knob for a, b in zip(off.getRgbF()[:3], on.getRgbF()[:3])))
        if not self.isEnabled():
            colour = _colour("fill_hover")
        painter.setPen(Qt.NoPen)
        painter.setBrush(colour)
        painter.drawRoundedRect(track, height / 2, height / 2)
        knob = 7.5 if self.isDown() else 6.5  # (its answer to being pressed)
        painter.setBrush(_colour("knob" if self.isEnabled() else "text_off"))
        middle = track.x() + height / 2 + (width - height) * self._knob
        painter.drawRoundedRect(QRectF(middle - knob, track.center().y() - 6.5, 2 * knob, 13), 6.5, 6.5)
        if self.text():
            painter.setFont(self.font())
            painter.setPen(_colour("text" if self.isEnabled() else "text_off"))
            room = QRectF(width + SPACE_S, 0, self.width() - width - SPACE_S, self.height())
            words = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, int(room.width()))
            painter.drawText(room, Qt.AlignVCenter | Qt.AlignLeft | Qt.TextHideMnemonic, words)


class Segments(QFrame):
    """One of a few: words on a track, and a raised thumb under the one that is
    chosen, which glides to the next. The words are buttons, drawn by the style
    sheet; the arrow keys go from one to the next and choose it. A group of
    actions (closer, farther) takes the same track, without a thumb.

    ``chosen`` sends the number of the one that the user chose."""

    chosen = pyqtSignal(int)
    KEYS = {Qt.Key_Left: -1, Qt.Key_Up: -1, Qt.Key_Right: 1, Qt.Key_Down: 1}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thumb = None  # the QRectF it is drawn at
        self._from = self._to = None  # on its way
        self._glide = Glide(self, self._move)
        self._buttons = []
        self._rest, self._rest_is_on = None, None

    def take(self, button):
        """Follow ``button``, one of the choice (or of a group of actions)."""
        number = len(self._buttons)
        self._buttons.append(button)
        button.toggled.connect(lambda _on: self.follow())
        button.clicked.connect(lambda: self.chosen.emit(number))
        button.installEventFilter(self)

    def take_rest(self, widget, is_on):
        """``widget``, at the end of the track, stands for what has no word on it
        (a box with a list). The thumb is under it while ``is_on()``; call
        :meth:`follow` when that changes."""
        self._rest, self._rest_is_on = widget, is_on
        self.layout().addWidget(widget)
        widget.installEventFilter(self)

    # --- which one it is

    def index(self):
        """The number of the one that is chosen, -1 if none is."""
        button = self._chosen()
        return -1 if button is None else self._buttons.index(button)

    def text(self):
        """The words of the one that is chosen, "" if none is."""
        button = self._chosen()
        return "" if button is None else button.text()

    def choose(self, index):
        """Choose the one of this number, as a click on it does."""
        if index != self.index():
            self._buttons[index].click()

    def _chosen(self):
        for button in self._buttons:
            if button.isCheckable() and button.isChecked() and button.isVisibleTo(self):
                return button
        return None

    def _step(self, at, step):
        """The keys go ``step`` words on from ``at``, and the choice too."""
        there = [button for button in self._buttons if button is at or (button.isEnabled() and button.isVisibleTo(self))]
        if self._rest is not None:
            there.append(self._rest)
        if at is self._rest and not self._rest_is_on():  # (nothing is chosen there: back to what is)
            if step < 0 and self._chosen() is not None:
                self._chosen().setFocus(Qt.OtherFocusReason)
            return
        place = there.index(at) + step
        if not 0 <= place < len(there):
            return
        following = there[place]
        if following is not self._rest and following.isCheckable() and (at is self._rest or at.isChecked()):
            following.click()
        following.setFocus(Qt.OtherFocusReason)

    # --- the thumb

    def _target(self):
        chosen = self._chosen()
        if chosen is None and self._rest is not None and self._rest_is_on():
            chosen = self._rest
        return None if chosen is None else QRectF(chosen.geometry())

    def follow(self):
        """Another one is chosen: the thumb goes there."""
        target = self._target()
        if target is None or self._thumb is None:
            self._thumb = target
            self.update()
            return
        if target == self._thumb:
            return
        self._from, self._to = QRectF(self._thumb), target
        self._glide.go(0.0, 1.0)

    def _move(self, value):
        start, end = self._from, self._to
        if start is None or end is None:
            return
        self._thumb = QRectF(*(
            a + (b - a) * value
            for a, b in zip((start.x(), start.y(), start.width(), start.height()), (end.x(), end.y(), end.width(), end.height()))
        ))
        self.update()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide):
            self._glide.stop()
            self._thumb = self._target()  # (laid out anew: the thumb is where its button is)
            self.update()
        elif kind == QEvent.KeyPress and event.key() in self.KEYS and not event.modifiers() & ~Qt.KeypadModifier:
            if watched is self._rest and event.key() in (Qt.Key_Up, Qt.Key_Down):
                return False
            self._step(watched, self.KEYS[event.key()])
            return True
        return super().eventFilter(watched, event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(_colour("fill"))
        painter.drawRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
        if self._thumb is None:
            return
        greyed = not self.isEnabled()
        painter.setPen(QPen(_colour("line" if greyed else "edge"), 1))
        painter.setBrush(_colour("thumb"))
        painter.drawRoundedRect(self._thumb.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS_S, RADIUS_S)


class Slider(QSlider):
    """How much of something: a groove, the part of it that is chosen, a handle,
    and at the right what it is set to, as ``said(value)`` writes it. A click goes
    there, a double click back to the ``usual`` value. The wheel turns it only
    while it has the keys, so that a page scrolls past it."""

    HANDLE, HALO = 14, 24  # pixels across; the halo lies round the handle under the pointer

    def __init__(self, minimum=0, maximum=100, usual=None, said=None, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setRange(minimum, maximum)
        self.usual, self.said = usual, said
        self._held = 0  # pixels from the middle of the handle to where it was taken
        if usual is not None:
            self.setValue(usual)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.valueChanged.connect(self._tell)
        self._tell()

    def _tell(self):
        """What a screen reader says of it: the value as it is written."""
        if self.said is not None:
            self.setAccessibleDescription(self.said(self.value()))

    # --- where things are

    def _words(self):
        """The width that the value may need at the right of the groove."""
        if self.said is None:
            return 0
        metrics = QFontMetrics(text_font(FONT_BODY))
        values = (self.minimum(), self.maximum(), self.value())
        return max(metrics.horizontalAdvance(self.said(value)) for value in values) + SPACE_M

    def _groove(self):
        """How far the middle of the handle goes: from here, and so many pixels."""
        return self.HANDLE / 2, max(1, self.width() - self._words() - self.HANDLE)

    def _handle_at(self):
        start, length = self._groove()
        return start + QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), self.sliderPosition(), int(length))

    def sizeHint(self):
        return QSize(120 + self._words(), CONTROL_SMALL)

    def minimumSizeHint(self):
        return QSize(60 + self._words(), CONTROL_SMALL)

    # --- the mouse

    def _set_from(self, x):
        start, length = self._groove()
        self.setSliderPosition(QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), round(x - self._held - start), int(length)
        ))

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or event.x() > self.width() - self._words() + self.HANDLE / 2:
            event.ignore()
            return
        apart = event.x() - self._handle_at()
        self._held = apart if abs(apart) <= self.HANDLE / 2 else 0  # (it does not jump as it is taken)
        self.setSliderDown(True)
        self._set_from(event.x())
        self.update()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._set_from(event.x())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setSliderDown(False)
            self.update()

    def mouseDoubleClickEvent(self, event):
        if self.usual is None:
            self.mousePressEvent(event)
        elif event.button() == Qt.LeftButton:
            self.setValue(self.usual)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    # --- how it looks

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        offered, (start, length) = self.isEnabled(), self._groove()
        x, y = self._handle_at(), self.height() / 2
        whole = QRectF(0, y - 2, start + length + self.HANDLE / 2, 4)
        painter.setBrush(_colour("fill_press" if offered else "fill_hover"))
        painter.drawRoundedRect(whole, 2, 2)
        if offered:
            painter.setBrush(_colour("accent_text"))
            painter.drawRoundedRect(QRectF(0, y - 2, x, 4), 2, 2)
            if self.underMouse() or self.isSliderDown():
                halo = _colour("accent_text")
                halo.setAlphaF(0.30 if self.isSliderDown() else 0.22)
                painter.setBrush(halo)
                painter.drawEllipse(QPointF(x, y), self.HALO / 2, self.HALO / 2)
        painter.setPen(QPen(_colour("edge" if offered else "line"), 1))
        painter.setBrush(_colour("knob" if offered else "fill_press"))
        painter.drawEllipse(QPointF(x, y), (self.HANDLE - 1) / 2, (self.HANDLE - 1) / 2)
        if self.said is not None:
            painter.setFont(text_font(FONT_BODY))
            painter.setPen(_colour("text" if offered else "text_off"))
            painter.drawText(QRectF(self.rect()), Qt.AlignVCenter | Qt.AlignRight, self.said(self.sliderPosition()))


class ToolButton(QToolButton):
    """A tool with its name under its icon, for the ``action`` it does (whose
    enabled and checked state, slot and tooltip it has). With ``more`` a small
    corner says that it can be more than one thing: ``moreRequested`` is sent for
    a press on it, for one that is held, for the right button and for the key
    Down."""

    moreRequested = pyqtSignal()
    tip_side = "right"  # its tooltip stands beside it: below, it would cover the next tool (ui.tooltips)
    SIZE = QSize(76, 48)
    CORNER = 14  # pixels at the lower right that ask for more

    def __init__(self, action, icon_name, word, parent=None, more=False):
        super().__init__(parent)
        self.setDefaultAction(action)
        self._icon, self._word, self._more = icon_name, word, more
        self.setAccessibleName(word)
        self.setFixedSize(self.SIZE)
        self.setObjectName("ToolButton")
        self._held = QTimer(self)
        self._held.setSingleShot(True)
        self._held.setInterval(HOLD_MS)
        self._held.timeout.connect(self._ask_after_holding)

    def set_tool(self, icon_name, word):
        """Another tool of the same kind (the ellipse for the rectangle)."""
        self._icon, self._word = icon_name, word
        self.setAccessibleName(word)
        self.update()

    def mousePressEvent(self, event):
        if self._more and event.button() == Qt.LeftButton:
            if event.x() > self.width() - self.CORNER and event.y() > self.height() - self.CORNER:
                self.moreRequested.emit()
                return
            self._held.start()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._held.stop()
        super().mouseReleaseEvent(event)

    def _ask_after_holding(self):
        if self.isDown():
            self.setDown(False)  # (to let it go now is no click)
            self.moreRequested.emit()

    def contextMenuEvent(self, event):
        if self._more and self.isEnabled():
            self.moreRequested.emit()
        else:
            super().contextMenuEvent(event)

    def keyPressEvent(self, event):
        if self._more and event.key() == Qt.Key_Down:
            self.moreRequested.emit()
        else:
            super().keyPressEvent(event)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        on, offered, over = self.isChecked(), self.isEnabled(), self.underMouse()
        ground = None
        if offered and self.isDown():
            ground = "accent_soft_over" if on else "fill_hover"
        elif on and offered:
            ground = "accent_soft"
        elif over and offered:
            ground = "fill"
        if ground:
            painter.setBrush(_colour(ground))
            painter.drawRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
        ink = "text_off" if not offered else "accent_text" if on else "text_2"
        draw_icon(painter, self._icon, QRectF((self.width() - 20) / 2, 6, 20, 20), theme_manager.palette[ink])
        painter.setFont(text_font(FONT_CAPTION, "medium"))
        painter.setPen(_colour("text_off" if not offered else "text" if on or over else "text_2"))
        painter.drawText(QRectF(0, 28, self.width(), 16), Qt.AlignCenter, self._word)
        if self._more and offered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(_colour("text_3"))
            right, foot = self.width() - 5, self.height() - 5
            painter.drawPolygon(QPolygonF([QPointF(right, foot), QPointF(right - 5, foot), QPointF(right, foot - 5)]))


class Choice(QToolButton):
    """Words that say what is shown, with an arrow, which open a menu of what it
    can be instead ("Stokes I"). Without a menu, or with one entry, they are
    words only. The key Down opens it as well."""

    ARROW = 14

    def __init__(self, text="", parent=None, menu=None):
        super().__init__(parent)
        self.setObjectName("Choice")
        self.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.setPopupMode(QToolButton.InstantPopup)
        self.setFocusPolicy(Qt.TabFocus)
        self.setText(text)
        if menu is not None:
            self.setMenu(menu)

    def setMenu(self, menu):
        super().setMenu(menu)
        self.updateGeometry()

    def _offers(self):
        menu = self.menu()
        return menu is not None and sum(not action.isSeparator() for action in menu.actions()) > 1

    def sizeHint(self):
        words = QFontMetrics(text_font(FONT_BODY, "medium")).horizontalAdvance(self.text())
        return QSize(words + 2 * SPACE_S + (self.ARROW + 4 if self._offers() else 0), CONTROL_HEIGHT)

    minimumSizeHint = sizeHint

    def mousePressEvent(self, event):
        if self._offers():
            super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Down and self._offers():
            self.showMenu()
        else:
            super().keyPressEvent(event)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        offers, offered = self._offers(), self.isEnabled()
        open_ = offers and self.menu().isVisible()
        if offers and offered and (self.underMouse() or open_):
            painter.setPen(Qt.NoPen)
            painter.setBrush(_colour("fill_hover" if self.isDown() or open_ else "fill"))
            painter.drawRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
        painter.setFont(text_font(FONT_BODY, "medium"))
        painter.setPen(_colour("text_off" if not offered else "text" if offers else "text_2"))
        painter.drawText(QRectF(SPACE_S, 0, self.width(), self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        if offers:
            arrow = QRectF(self.width() - SPACE_S - self.ARROW, (self.height() - self.ARROW) / 2, self.ARROW, self.ARROW)
            draw_icon(painter, "chevron-down", arrow, theme_manager.palette["text_3" if offered else "text_off"])


class RestOfChoice(Choice):
    """The last word on a track of ``Segments``: at its arrow is what has no word
    of its own there. It says ``text`` ("More") until one of those is chosen, and
    then which. ``chosen`` sends the number of the one that the user chose::

        more = RestOfChoice("More")
        more.offer([("Signal to noise", "how far each is above the noise"), ...])
        track.take_rest(more, more.is_on)
    """

    chosen = pyqtSignal(int)

    def __init__(self, text, parent=None):
        super().__init__(text, parent, QMenu())
        self._text, self._names, self._at = text, [], -1
        self.menu().aboutToHide.connect(self.update)

    def offer(self, choices):
        """``choices``: the name of each, and in a few words what it is."""
        menu, self._names, self._at = self.menu(), [name for name, _what in choices], -1
        menu.clear()
        for number, (name, what) in enumerate(choices):
            action = menu.addAction(name, lambda number=number: self._choose(number))
            action.setCheckable(True)
            note(action, what)
        self.choose(-1)

    def _choose(self, number):
        self.choose(number)
        self.chosen.emit(number)

    def choose(self, number):
        """This one is chosen, or, for -1, none of them."""
        self._at = number
        self.setText(self._text if number < 0 else self._names[number])
        self.updateGeometry()
        for at, action in enumerate(self.menu().actions()):
            action.setChecked(at == number)
        if self.parent() is not None:
            self.parent().follow()
        self.update()

    def is_on(self):
        return self._at >= 0

    def _offers(self):
        return bool(self._names)

    def sizeHint(self):
        words = QFontMetrics(text_font(FONT_BODY, "medium")).horizontalAdvance(self.text())
        return QSize(SPACE_M + words + 4 + self.ARROW + SPACE_S, 24)

    minimumSizeHint = sizeHint

    def keyPressEvent(self, event):
        """Up opens the list too: one does not see what comes before "More"."""
        if event.key() in (Qt.Key_Up, Qt.Key_Down):
            self.showMenu()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event):
        """On the track, as the words before it are."""
        painter, offered = QPainter(self), self.isEnabled()
        painter.setRenderHint(QPainter.Antialiasing)
        lit = self.is_on() or self.underMouse() or self.menu().isVisible()
        if self.menu().isVisible() and not self.is_on():
            painter.setPen(Qt.NoPen)
            painter.setBrush(_colour("fill_hover"))
            painter.drawRoundedRect(QRectF(self.rect()), RADIUS_S, RADIUS_S)
        painter.setFont(text_font(FONT_BODY, "medium"))
        painter.setPen(_colour("text_off" if not offered else "text" if lit else "text_2"))
        painter.drawText(QRectF(SPACE_M, 0, self.width(), self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        arrow = QRectF(self.width() - SPACE_S - self.ARROW, (self.height() - self.ARROW) / 2, self.ARROW, self.ARROW)
        draw_icon(painter, "chevron-down", arrow, theme_manager.palette["text_3" if offered else "text_off"])


class SplitButton(QWidget):
    """A main action with its icon and its word, and at its arrow what belongs to
    it: ``button`` and ``arrow``, two buttons that look like one. ``quiet`` ones
    have no ground at rest. The arrow opens ``menu``, or sends ``opened`` (for a
    card of one's own). The key Down on the button does what the arrow does."""

    opened = pyqtSignal()

    def __init__(self, text, icon_name=None, slot=None, menu=None, quiet=False, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0 if quiet else 1)
        self.button = QPushButton(text)
        self.button.setObjectName("SplitQuiet" if quiet else "SplitMain")
        self.button.installEventFilter(self)
        if icon_name:
            set_icon(self.button, icon_name)
        if slot is not None:
            self.button.clicked.connect(slot)
        self.arrow = QToolButton()
        self.arrow.setObjectName("SplitQuietArrow" if quiet else "SplitArrow")
        self.arrow.setAccessibleName(f"More: {text.rstrip('…')}")
        set_icon(self.arrow, "chevron-down", 14, ink="text_3")
        layout.addWidget(self.button)
        layout.addWidget(self.arrow)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        if menu is not None:
            self.arrow.setMenu(menu)
            self.arrow.setPopupMode(QToolButton.InstantPopup)
        else:
            self.arrow.clicked.connect(self.opened)

    def set_words_shown(self, shown):
        """The words beside the icon, or the icon alone, in a narrow window."""
        words = self.button.property("words") or self.button.text()
        self.button.setProperty("words", words)
        self.button.setText(words if shown else "")
        self.button.setToolTip(self.button.toolTip() or words)
        self.button.setAccessibleName(words)
        self.button.setProperty("bare", not shown)  # (the icon has the same room at both its sides then)
        self.button.style().unpolish(self.button)
        self.button.style().polish(self.button)

    def eventFilter(self, button, event):
        if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Down and self.arrow.isEnabled():
            self.arrow.click()
            return True
        return super().eventFilter(button, event)


class Section(QWidget):
    """A block of a page: its heading, at the right of that one quiet ``action``
    (or a short text: ``aside``), under it ``body``, a layout to fill. With a
    ``fold`` (a name to remember it by) a click on the heading folds it away."""

    folded = pyqtSignal(bool)

    def __init__(self, title, action=None, aside=None, fold=None, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(SPACE_S)
        self.head = head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACE_S)
        self._fold = fold
        if fold:
            self.heading = QToolButton()
            self.heading.setObjectName("FoldHeading")
            self.heading.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            self.heading.setCheckable(True)
            self.heading.setText(title)
            self.heading.toggled.connect(self._show_body)
        else:
            self.heading = QLabel(title)
            self.heading.setObjectName("Heading")
        head.addWidget(self.heading)
        head.addStretch()
        self.aside = QLabel(aside or "")
        self.aside.setObjectName("Caption")
        if aside is None:  # (shown before it has its place, it would be a window for a moment)
            self.aside.hide()
        head.addWidget(self.aside)
        self.action = action
        if action is not None:
            head.addWidget(action)
        outer.addLayout(head)
        self.content = QWidget()
        self.body = QVBoxLayout(self.content)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(SPACE_S)
        outer.addWidget(self.content)
        self._glide = Glide(self, self._unfold, FOLD_MS)
        self._glide.finished.connect(self._settle)
        if fold:
            opened = saved(f"sections/{fold}", False)
            self.heading.setChecked(opened)
            self._show_body(opened, remember=False)

    def set_aside(self, text):
        self.aside.setText(text)
        self.aside.setVisible(bool(text))

    def set_title(self, title):
        self.heading.setText(title)

    def is_open(self):
        return not self._fold or self.heading.isChecked()

    def set_open(self, opened):
        if self._fold:
            self.heading.setChecked(opened)

    def _show_body(self, opened, remember=True):
        set_icon(self.heading, "chevron-down" if opened else "chevron-right", 14, on="text_2")
        # (from as much of it as is there: one may turn it back on its way)
        start = self.content.height() if self.content.isVisible() else 0
        self.content.setVisible(True)
        whole = self._whole()
        if self.body.isEnabled():  # what is on it stands still, and the edge of the block goes over it
            self.body.setGeometry(QRect(0, 0, self.content.width(), whole))
            self.body.setEnabled(False)
        self._glide.go(start, whole if opened else 0)
        if self._glide.state() == QVariantAnimation.Stopped:
            self._settle()
        if remember:
            QSettings("SolarViewer", "SolarViewer").setValue(f"sections/{self._fold}", opened)
            self.folded.emit(not opened)

    def _whole(self):
        """The height that the body has when it is open."""
        width = max(1, self.width())
        return self.body.heightForWidth(width) if self.body.hasHeightForWidth() else self.body.sizeHint().height()

    def _unfold(self, height):
        self.content.setFixedHeight(int(height))

    def _settle(self):
        """There: open, it is as high as what is on it from now on."""
        self.content.setMinimumHeight(0)
        self.content.setMaximumHeight(_NO_LIMIT)
        self.body.setEnabled(True)
        self.body.invalidate()
        self.content.setVisible(self.is_open())
