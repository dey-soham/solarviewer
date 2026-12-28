"""
The controls that paint themselves, for what a style sheet cannot do: things
that glide, and buttons with their name under their icon.

- ``Switch``: on or off, at once
- ``Segments``: the track and the gliding thumb of a choice of one among a few
  (``widgets.segmented`` puts the buttons in it)
- ``ToolButton``: a tool with its name under its icon
- ``Choice``: words with an arrow that open a menu of what they can be
- ``SplitButton``: a main action, and at its arrow what belongs to it
- ``Section``: a heading over a block, with one action at its right, which can
  fold

Their colours are the tokens of ``ui.styles``, read as they are painted, so that
they follow the theme.
"""

from PyQt5.QtCore import (
    QEasingCurve,
    QEvent,
    QPointF,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt5.QtGui import QColor, QFontMetrics, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .icons import icon_pixmap, set_icon
from ..utils.saved_settings import saved
from .styles import FONT_BODY, FONT_CAPTION, RADIUS, RADIUS_S, SPACE_S, reduce_motion, text_font, theme_manager

GLIDE_MS = 120  # a thumb or a knob to its new place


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

    def sizeHint(self):
        words = self.fontMetrics().horizontalAdvance(self.text().replace("&", ""))
        return QSize(self.TRACK.width() + (SPACE_S + words + 2 if words else 0), max(24, self.fontMetrics().height() + 4))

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
        off, on = _colour("edge"), _colour("accent")
        colour = QColor.fromRgbF(*(a + (b - a) * self._knob for a, b in zip(off.getRgbF()[:3], on.getRgbF()[:3])))
        if not self.isEnabled():
            colour = _colour("fill_hover")
        painter.setPen(Qt.NoPen)
        painter.setBrush(colour)
        painter.drawRoundedRect(track, height / 2, height / 2)
        knob = 7.5 if self.isDown() else 6.5  # (its answer to being pressed)
        painter.setBrush(_colour("knob" if self.isEnabled() else "text_off"))
        left = track.x() + height / 2 + (width - height) * self._knob
        painter.drawRoundedRect(QRectF(left - knob, track.center().y() - 6.5, 2 * knob, 13), 6.5, 6.5)
        if self.text():
            painter.setFont(self.font())
            painter.setPen(_colour("text" if self.isEnabled() else "text_off"))
            room = QRectF(width + SPACE_S, 0, self.width() - width - SPACE_S, self.height())
            words = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, int(room.width()))
            painter.drawText(room, Qt.AlignVCenter | Qt.AlignLeft | Qt.TextHideMnemonic, words)


class Segments(QFrame):
    """The ground of a choice of one among a few: a track, and a raised thumb
    under the button that is checked, which glides to the next one chosen. The
    buttons themselves are drawn by the style sheet, as words only."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thumb = None  # the QRectF it is drawn at
        self._from = self._to = None  # on its way
        self._glide = Glide(self, self._move)
        self._buttons = []

    def take(self, button):
        """Follow ``button``, one of the choice (or of a group of actions)."""
        self._buttons.append(button)
        button.toggled.connect(self._follow)
        button.installEventFilter(self)

    def _chosen(self):
        for button in self._buttons:
            if button.isCheckable() and button.isChecked() and button.isVisibleTo(self):
                return button
        return None

    def _target(self):
        button = self._chosen()
        return None if button is None else QRectF(button.geometry())

    def _follow(self, _on=None):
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
        if event.type() in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide):
            self._glide.stop()
            self._thumb = self._target()  # (laid out anew: the thumb is where its button is)
            self.update()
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


class ToolButton(QToolButton):
    """A tool with its name under its icon, for the ``action`` it does (whose
    enabled and checked state, slot and tooltip it has). With ``more`` a small
    corner says that it can be more than one thing: ``moreRequested`` is sent
    for a press on it, or for a long press."""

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

    def set_tool(self, icon_name, word):
        """Another tool of the same kind (the ellipse for the rectangle)."""
        self._icon, self._word = icon_name, word
        self.setAccessibleName(word)
        self.update()

    def mousePressEvent(self, event):
        corner = event.x() > self.width() - self.CORNER and event.y() > self.height() - self.CORNER
        if self._more and corner and event.button() == Qt.LeftButton:
            self.moreRequested.emit()
            return
        super().mousePressEvent(event)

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
        pixmap = icon_pixmap(self._icon, 20, theme_manager.palette[ink], ratio=max(1, round(self.devicePixelRatioF() + 0.49)))
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(QRectF((self.width() - 20) / 2, 6, 20, 20), pixmap, QRectF(pixmap.rect()))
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
    words only."""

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
        metrics = QFontMetrics(text_font(FONT_BODY, "medium"))
        return QSize(metrics.horizontalAdvance(self.text()) + 2 * SPACE_S + (18 if self._offers() else 0), 28)

    minimumSizeHint = sizeHint

    def mousePressEvent(self, event):
        if self._offers():
            super().mousePressEvent(event)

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
            pixmap = icon_pixmap("chevron-down", 14, theme_manager.palette["text_3" if offered else "text_off"], ratio=3)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawPixmap(
                QRectF(self.width() - SPACE_S - 14, (self.height() - 14) / 2, 14, 14), pixmap, QRectF(pixmap.rect())
            )


class SplitButton(QWidget):
    """A main action with its icon and its word, and at its arrow what belongs to
    it: ``button`` and ``arrow``, two buttons that look like one. ``quiet`` ones
    have no ground at rest. The arrow opens ``menu``, or sends ``opened`` (for a
    card of one's own)."""

    opened = pyqtSignal()

    def __init__(self, text, icon_name=None, slot=None, menu=None, quiet=False, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0 if quiet else 1)
        self.button = QPushButton(text)
        self.button.setObjectName("SplitQuiet" if quiet else "SplitMain")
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
        self.aside.setVisible(aside is not None)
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
        self.content.setVisible(opened)
        if remember:
            QSettings("SolarViewer", "SolarViewer").setValue(f"sections/{self._fold}", opened)
            self.folded.emit(not opened)
