"""
The controls that paint themselves, for what a style sheet cannot do: things
that glide, and buttons with their name under their icon.

- ``Switch``: on or off, at once
- ``Segments``: one of a few words, on a track with a thumb that glides
  (``widgets.segmented`` makes one)
- ``SliderClicks``: what the mouse does on a slider, on any one
- ``OnceLetGo``: what follows as a field is left, not in the middle of a click
- ``ToolButton``: a tool with its name under its icon
- ``Choice``: words with an arrow that open a menu of what they can be;
  ``RestOfChoice`` is one at the end of a track, for what has no word there
- ``SplitButton``: a main action, and at its arrow what belongs to it
- ``CardButton``: a quiet button that opens a card, which its arrow says
- ``Section``: a heading over a block, with one action at its right, which can
  fold (then the heading is a ``FoldHeading``)

Their colours are the tokens of ``ui.styles``, read as they are painted, so that
they follow the theme. What moves stands still where the user wants no motion
(``ui.styles.reduce_motion``).
"""

from PyQt5.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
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
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .icons import draw_icon, icon_pixmap, set_icon
from ..utils.saved_settings import saved
from .styles import (
    CONTROL_HEIGHT,
    CONTROL_SMALL,
    FONT_BODY,
    FONT_CAPTION,
    FONT_SECTION,
    RADIUS,
    RADIUS_S,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    reduce_motion,
    text_font,
    theme_manager,
)

GLIDE_MS = 120  # a thumb or a knob to its new place
FOLD_MS = 160  # a section, open or shut
HOLD_MS = 400  # a tool held down for so long is asked what else it can be
_NO_LIMIT = 16777215  # (Qt's QWIDGETSIZE_MAX)


def theme_colour(token):
    """The colour that the theme has now for a token of ``ui.styles``."""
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
        off, on = theme_colour("text_3" if over else "edge"), theme_colour("accent_over" if over else "accent")
        colour = QColor.fromRgbF(*(a + (b - a) * self._knob for a, b in zip(off.getRgbF()[:3], on.getRgbF()[:3])))
        if not self.isEnabled():
            colour = theme_colour("fill_hover")
        painter.setPen(Qt.NoPen)
        painter.setBrush(colour)
        painter.drawRoundedRect(track, height / 2, height / 2)
        knob = 7.5 if self.isDown() else 6.5  # (its answer to being pressed)
        painter.setBrush(theme_colour("knob" if self.isEnabled() else "text_off"))
        middle = track.x() + height / 2 + (width - height) * self._knob
        painter.drawRoundedRect(QRectF(middle - knob, track.center().y() - 6.5, 2 * knob, 13), 6.5, 6.5)
        if self.text():
            painter.setFont(self.font())
            painter.setPen(theme_colour("text" if self.isEnabled() else "text_off"))
            room = QRectF(width + SPACE_S, 0, self.width() - width - SPACE_S, self.height())
            words = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, int(room.width()))
            painter.drawText(room, Qt.AlignVCenter | Qt.AlignLeft | Qt.TextHideMnemonic, words)
        painter.end()


def show_state(control, on):
    """``control``, a switch or a button that stays pressed, is on or off as it was
    chosen elsewhere: nothing is done, as it would be if it were pressed."""
    blocked = control.blockSignals(True)
    control.setChecked(bool(on))
    control.blockSignals(blocked)


class Segments(QFrame):
    """One of a few: words on a track, and a raised thumb under the one that is
    chosen, which glides to the next. The words are buttons, drawn by the style
    sheet; the arrow keys go from one to the next and choose it. A group of values
    to take (0°, 45°, 90°) is on the same track, without a thumb.

    ``chosen`` sends the number of the one that the user chose."""

    chosen = pyqtSignal(int)
    KEYS = {Qt.Key_Left: -1, Qt.Key_Up: -1, Qt.Key_Right: 1, Qt.Key_Down: 1}
    glides = True  # not where a choice draws the picture: its thumb would stand under the old word till that is drawn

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

    def showEvent(self, event):
        super().showEvent(event)
        self._stop_at_chosen()  # (it may have been chosen before it was on the track)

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

    def follow(self, at_once=False):
        """Another one is chosen: the thumb goes there, ``at_once`` where what is
        done for it leaves no time to glide, and the Tab key comes there."""
        self._stop_at_chosen()
        self._glide.stop()  # (it may be on its way to one that was chosen for a moment only)
        target = self._target()
        if target is None or self._thumb is None or at_once or not self.glides:
            self._thumb = target
            self.update()
            return
        if target == self._thumb:
            return
        self._from, self._to = QRectF(self._thumb), target
        self._glide.go(0.0, 1.0)

    def _stop_at_chosen(self):
        """Where one of them is chosen Qt has the Tab key come to the one that had the
        keyboard last: that is another if the program made the choice. (While the
        chosen one is greyed it comes to all of them.)"""
        choice = [button for button in self._buttons if button.autoExclusive() or button.group() is not None and button.group().exclusive()]
        chosen = self._chosen()
        if chosen not in choice or not any(button.focusPolicy() & Qt.TabFocus for button in choice):
            return
        for button in choice:
            rest = button.focusPolicy() & ~Qt.TabFocus
            stops = button is chosen or not chosen.isEnabled()
            button.setFocusPolicy(Qt.FocusPolicy(rest | Qt.TabFocus if stops else rest))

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
        elif kind == QEvent.EnabledChange:
            self._stop_at_chosen()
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
        painter.setBrush(theme_colour("fill"))
        painter.drawRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
        if self._thumb is not None:
            painter.setPen(QPen(theme_colour("edge" if self.isEnabled() else "line"), 1))
            painter.setBrush(theme_colour("thumb"))
            painter.drawRoundedRect(self._thumb.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS_S, RADIUS_S)
        painter.end()


class SliderClicks(QObject):
    """What the mouse does on any QSlider (``ui.popups`` gives it to them all; how
    they look says the style sheet). A click beside the handle brings the handle
    there, where Qt goes on by a page; the handle stays under the pointer as it is
    dragged (Qt reckons without the margins it has in the style sheet); and a
    double click sets a slider that has a property ``usual`` to that value."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._held = 0  # pixels from the middle of the handle to where it was taken

    def eventFilter(self, slider, event):
        kind = event.type()
        if kind == QEvent.MouseMove and slider.isSliderDown():
            slider.setSliderPosition(self._value_at(slider, event.pos(), self._held))
            return True
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and slider.isSliderDown():
            slider.setSliderDown(False)  # (Qt lets go only of a handle that it has found under the pointer)
        if kind not in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            return False
        if event.button() != Qt.LeftButton or not slider.isEnabled():
            return False
        usual = slider.property("usual")
        if kind == QEvent.MouseButtonDblClick and usual is not None:
            slider.setValue(usual)
            return True
        handle = self._handle(slider, slider.sliderPosition())
        if handle.contains(event.pos()):  # (it does not jump as it is taken)
            apart = event.pos() - handle.center()
            self._held = apart.x() if slider.orientation() == Qt.Horizontal else apart.y()
            return False
        self._held = 0
        slider.setSliderDown(True)
        slider.setSliderPosition(self._value_at(slider, event.pos()))
        # Of a few positions the nearest may lie beside the pointer: Qt, which looks for
        # the handle under it, would go on from there by a page
        return not self._handle(slider, slider.sliderPosition()).contains(event.pos())

    @staticmethod
    def _handle(slider, position):
        """Where the handle is when it stands at ``position``."""
        option = QStyleOptionSlider()
        slider.initStyleOption(option)
        option.sliderPosition = position
        return slider.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, slider)

    def _value_at(self, slider, point, held=0):
        low, high = (self._handle(slider, end).center() for end in (slider.minimum(), slider.maximum()))
        if slider.orientation() == Qt.Horizontal:
            low, high, at = low.x(), high.x(), point.x() - held
        else:
            low, high, at = low.y(), high.y(), point.y() - held
        return QStyle.sliderValueFromPosition(
            slider.minimum(), slider.maximum(), at - min(low, high), abs(high - low), high < low
        )


class OnceLetGo(QObject):
    """Called, it does ``act``: at once, or if the mouse is pressed as it comes up, just
    before the click does what it does. For what follows as a field is left: it may move
    what is below, and what was pressed would be gone from under the mouse."""

    def __init__(self, act, parent):
        super().__init__(parent)
        self._act = act

    def __call__(self):
        if QApplication.mouseButtons() == Qt.NoButton:
            self._act()
        else:
            QApplication.instance().installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.MouseButtonRelease and isinstance(watched, QWidget):
            QApplication.instance().removeEventFilter(self)
            self._act()
        return False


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
            painter.setBrush(theme_colour(ground))
            painter.drawRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
        ink = "text_off" if not offered else "accent_text" if on else "text_2"
        draw_icon(painter, self._icon, QRectF((self.width() - 20) / 2, 6, 20, 20), theme_manager.palette[ink])
        painter.setFont(text_font(FONT_CAPTION, "medium"))
        painter.setPen(theme_colour("text_off" if not offered else "text" if on or over else "text_2"))
        painter.drawText(QRectF(0, 28, self.width(), 16), Qt.AlignCenter, self._word)
        if self._more and offered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme_colour("text_3"))
            right, foot = self.width() - 5, self.height() - 5
            painter.drawPolygon(QPolygonF([QPointF(right, foot), QPointF(right - 5, foot), QPointF(right, foot - 5)]))
        painter.end()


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
        if menu.parentWidget() is None:
            menu.setParent(self, menu.windowFlags())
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
            painter.setBrush(theme_colour("fill_hover" if self.isDown() or open_ else "fill"))
            painter.drawRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
        painter.setFont(text_font(FONT_BODY, "medium"))
        painter.setPen(theme_colour("text_off" if not offered else "text" if offers else "text_2"))
        painter.drawText(QRectF(SPACE_S, 0, self.width(), self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        if offers:
            arrow = QRectF(self.width() - SPACE_S - self.ARROW, (self.height() - self.ARROW) / 2, self.ARROW, self.ARROW)
            draw_icon(painter, "chevron-down", arrow, theme_manager.palette["text_3" if offered else "text_off"])
        painter.end()


class RestOfChoice(Choice):
    """The last word on a track of ``Segments``: at its arrow is what has no word
    of its own there. It says ``text`` ("More") until one of those is chosen, and
    then which. ``chosen`` sends the number of the one that the user chose::

        more = RestOfChoice("More")
        more.offer([("Signal to noise", "how far each is above the noise"), ...])
        track.take_rest(more, more.is_on)

    (A third word is what the track says of it, where its name is too long for that.)
    """

    chosen = pyqtSignal(int)

    def __init__(self, text, parent=None):
        super().__init__(text, parent, QMenu())
        self._text, self._names, self._at = text, [], -1
        self.menu().aboutToHide.connect(self.update)

    def offer(self, choices):
        """``choices``: the name of each, and in a few words what it is."""
        from .popups import note  # (which is made of these controls)

        menu, self._names, self._at = self.menu(), [(*short, name)[0] for name, _what, *short in choices], -1
        menu.clear()
        for number, (name, what, *_short) in enumerate(choices):
            action = menu.addAction(name, lambda number=number: self._choose(number))
            action.setCheckable(True)
            note(action, what)
        self.choose(-1)

    def _choose(self, number):
        self.choose(number)
        self.chosen.emit(number)

    def choose(self, number):
        """This one is chosen, or, for -1, none of them."""
        for at, action in enumerate(self.menu().actions()):
            action.setChecked(at == number)
        words = self._text if number < 0 else self._names[number]
        if (self._at, self.text()) == (number, words):
            return  # (it is so: nothing is laid out anew)
        self._at = number
        self.setText(words)
        self.updateGeometry()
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
            painter.setBrush(theme_colour("fill_hover"))
            painter.drawRoundedRect(QRectF(self.rect()), RADIUS_S, RADIUS_S)
        painter.setFont(text_font(FONT_BODY, "medium"))
        painter.setPen(theme_colour("text_off" if not offered else "text" if lit else "text_2"))
        painter.drawText(QRectF(SPACE_M, 0, self.width(), self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        arrow = QRectF(self.width() - SPACE_S - self.ARROW, (self.height() - self.ARROW) / 2, self.ARROW, self.ARROW)
        draw_icon(painter, "chevron-down", arrow, theme_manager.palette["text_3" if offered else "text_off"])
        painter.end()


def _show_words(button, shown):
    """The words beside the icon of ``button``, or the icon alone, in a narrow window."""
    words = button.property("words") or button.text()
    button.setProperty("words", words)
    button.setText(words if shown else "")
    button.setToolTip(button.toolTip() or words)
    button.setAccessibleName(words)
    button.setProperty("bare", not shown)  # (the icon has the same room at both its sides then)
    button.style().unpolish(button)
    button.style().polish(button)


class CardButton(QPushButton):
    """A quiet button that opens a card of choices (a ui.card.Popover): its icon,
    its words, and an arrow that says that something opens. The key Down opens
    it as well."""

    ARROW = 14

    def __init__(self, text, icon_name, slot, parent=None):
        super().__init__(text, parent)
        self.setObjectName("CardButton")
        set_icon(self, icon_name)
        self.clicked.connect(slot)

    def set_words_shown(self, shown):
        _show_words(self, shown)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Down:
            self.click()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        arrow = QRectF(self.width() - SPACE_XS - self.ARROW, (self.height() - self.ARROW) / 2, self.ARROW, self.ARROW)
        draw_icon(painter, "chevron-down", arrow, theme_manager.palette["text_3" if self.isEnabled() else "text_off"])
        painter.end()


class SplitButton(QWidget):
    """A main action with its icon and its word, and at its arrow the ``menu`` of
    what belongs to it: ``button`` and ``arrow``, two buttons that look like one.
    A ``main`` one is filled with the accent: the one that most people came for.
    The key Down on the button does what the arrow does."""

    def __init__(self, text, icon_name=None, slot=None, menu=None, parent=None, main=False):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        self.button = QPushButton(text)
        self.button.setObjectName("SplitMain")
        self.button.installEventFilter(self)
        if icon_name:
            set_icon(self.button, icon_name, ink="on_accent" if main else "text_2")
        if slot is not None:
            self.button.clicked.connect(slot)
        self.arrow = QToolButton()
        self.arrow.setObjectName("SplitArrow")
        self.arrow.setAccessibleName(f"More ways to {text.rstrip('…').lower()}")
        set_icon(self.arrow, "chevron-down", 14, ink="on_accent" if main else "text_3")
        for half in (self.button, self.arrow):
            half.setProperty("main", "true" if main else "false")
        layout.addWidget(self.button)
        layout.addWidget(self.arrow)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        if menu is not None:
            self.arrow.setMenu(menu)
            self.arrow.setPopupMode(QToolButton.InstantPopup)

    def set_words_shown(self, shown):
        _show_words(self.button, shown)

    def eventFilter(self, button, event):
        if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Down and self.arrow.isEnabled():
            self.arrow.click()
            return True
        return super().eventFilter(button, event)


class FoldHeading(QToolButton):
    """The heading of a block that folds. Its words begin where those of any
    heading do; the arrow is after them, and turns down as the block opens."""

    ARROW, ROOM = 14, 20  # pixels: the arrow, and the square it is in, which has a ground under the pointer

    def __init__(self, title):
        super().__init__()
        self.setObjectName("FoldHeading")
        self.setCheckable(True)
        self.setText(title)
        self._turned = 0.0  # 1: down

    def turn(self, turned):
        """The arrow is so far on its way from "folded" (0) to "open" (1)."""
        self._turned = turned
        self.update()

    def _is_part(self):
        """Whether it is the heading of a part of a section, and a smaller one."""
        return self.property("small") == "true"

    def _font(self):
        return text_font(FONT_BODY, "medium") if self._is_part() else text_font(FONT_SECTION, "semibold")

    def _words(self):
        return QFontMetrics(self._font()).horizontalAdvance(self.text())

    def keyPressEvent(self, event):
        """Enter opens it as Space does, however it has got the keys: it would go on to
        the window, which draws the picture again. In a dialog that has a main button it
        is that one's, but for who has come here with Tab (ui.focus_ring)."""
        from .focus_ring import main_button  # (which is made of the controls here)

        window = self.window()
        its = event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & ~Qt.KeypadModifier
        if not its or isinstance(window, QDialog) and main_button(window) is not None:
            super().keyPressEvent(event)
        elif not event.isAutoRepeat():
            self.click()

    def sizeHint(self):
        return QSize(self._words() + SPACE_XS + self.ROOM, CONTROL_SMALL)

    minimumSizeHint = sizeHint

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        lit = self.isEnabled() and self.underMouse()
        middle, half = QPointF(self._words() + SPACE_XS + self.ROOM / 2, self.height() / 2), self.ARROW / 2
        if lit:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme_colour("fill_hover" if self.isDown() else "fill"))
            square = QRectF(0, 0, self.ROOM, self.ROOM)
            square.moveCenter(middle)
            painter.drawRoundedRect(square, RADIUS_S, RADIUS_S)
        painter.setFont(self._font())
        painter.setPen(theme_colour("text_off" if not self.isEnabled() else "text_2" if self._is_part() else "text"))
        painter.drawText(self.rect(), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        ink = theme_manager.palette["text_off" if not self.isEnabled() else "text" if lit else "text_2"]
        if 0 < self._turned < 1:
            painter.translate(middle)
            painter.rotate(90 * self._turned)
            ratio = self.devicePixelRatioF()
            painter.drawPixmap(QPointF(-half, -half), icon_pixmap("chevron-right", self.ARROW, ink, ratio=ratio))
        else:
            box = QRectF(middle.x() - half, middle.y() - half, self.ARROW, self.ARROW)
            draw_icon(painter, "chevron-down" if self._turned else "chevron-right", box, ink)
        painter.end()


class Section(QWidget):
    """A block of a page: its heading, at the right of that one quiet ``action``
    (or a short text: ``aside``), under it ``body``, a layout to fill. With a
    ``fold`` (a name to remember it by) a click on the heading folds it away;
    a page can have that only where it needs the room (``set_foldable``)."""

    folded = pyqtSignal(bool)  # by the user

    def __init__(self, title, action=None, aside=None, fold=None, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(SPACE_S)
        self.head = head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACE_S)
        self._fold = fold
        self._plain = None  # the heading while there is nothing to fold
        if fold:
            self.heading = FoldHeading(title)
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
            action.setProperty("dense", "true")
            head.addWidget(action)
        head.addStrut(CONTROL_SMALL)  # (the same with a button in it and without)
        outer.addLayout(head)
        self.content = QWidget()
        self.body = QVBoxLayout(self.content)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(SPACE_S)
        outer.addWidget(self.content)
        self._high = 1  # how high the body is when it is open, as it began to fold or unfold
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

    def set_open(self, opened, remember=True):
        """As a click on its heading does. Not to ``remember`` it is for the
        program, which shows what is needed now: the next time it is as the user
        left it."""
        if not self._fold or opened == self.is_open():
            return
        self.heading.blockSignals(not remember)
        self.heading.setChecked(opened)
        self.heading.blockSignals(False)
        if not remember:
            self._show_body(opened, remember=False)

    def left_open(self, otherwise):
        """Whether the user left it open; ``otherwise`` if nobody ever did either."""
        return saved(f"sections/{self._fold}", otherwise)

    def put_open(self, opened):
        """Open or folded by the page that it is on: at once, and not remembered."""
        self.heading.blockSignals(True)
        self.heading.setChecked(opened)
        self.heading.blockSignals(False)
        self._show_body(opened, remember=False)
        self._glide.stop()
        self._settle()

    def set_foldable(self, foldable):
        """Whether its heading has the arrow that folds it. Without, it is a
        heading as those of the blocks that never fold."""
        if self._plain is None:
            self._plain = QLabel(self.heading.text())
            self._plain.setObjectName("Heading")
            self.head.insertWidget(0, self._plain)
        self._plain.setVisible(not foldable)
        self.heading.setVisible(foldable)

    def open_height(self):
        """How high it is, or would be, when it is open."""
        return self.head.sizeHint().height() + self.layout().spacing() + self._whole()

    def _show_body(self, opened, remember=True):
        # (from as much of it as is there: one may turn it back on its way)
        start = self.content.height() if self.content.isVisible() else 0
        self.content.setVisible(True)
        whole = self._whole()
        self._high = max(1, start, whole)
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
        self.heading.turn(height / self._high)

    def _settle(self):
        """There: open, it is as high as what is on it from now on."""
        self.content.setMinimumHeight(0)
        self.content.setMaximumHeight(_NO_LIMIT)
        self.body.setEnabled(True)
        self.body.invalidate()
        self.content.setVisible(self.is_open())
        if self.content.isVisible():
            self.body.activate()  # (while it was off it heard nothing of what came onto it, and Qt says that once)
        self.heading.turn(float(self.is_open()))
