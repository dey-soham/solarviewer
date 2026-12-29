"""
A card at the thing: the few settings of one thing (the beam, the noise box),
beside what was pressed for them. They act at once. Esc, or a click anywhere
else, puts the card away.

``Popover`` is the small window itself, round and with a soft shadow, for what
a button opens over the page: a card, the calendar, the list of the colormaps.
``Card`` is one with a heading and rows.
"""

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PyQt5.QtGui import QPainter
from PyQt5.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenuBar,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from . import geometry
from .popups import RISE, paint_card, popups
from .styles import CONTROL_HEIGHT, CONTROL_SMALL, SPACE_L, SPACE_M, SPACE_S
from .widgets import NameLabel, link_button, quiet_button

WIDTH = 300  # of a card, in pixels; 280 to 340 is what reads well

# What a click acts on that also puts a card away. On the picture, or on a plot,
# it would draw or move something that nobody meant to.
_PRESSED = (QAbstractButton, QAbstractSlider, QAbstractSpinBox, QComboBox, QLineEdit, QMenuBar, QTabBar)


class _Picture(QWidget):
    """What a popover looks like, over the popover itself, while it comes up:
    the many widgets in it cannot fade, one picture can."""

    def __init__(self, popover):
        self._picture = popover.grab()
        super().__init__(popover)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_OpaquePaintEvent)  # (so nothing under it is painted)
        self.seen = 0.0
        self.setGeometry(popover.rect())
        self.raise_()
        self.show()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.transparent)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setOpacity(self.seen)
        painter.drawPixmap(QPointF(0, RISE * (1 - self.seen)), self._picture)
        painter.end()


class Popover(QFrame):
    """A small window over the page with what a button is about. It goes with a
    click beside it and with Esc; Tab goes round in it. What it belongs to
    (``of``) stays pressed as long as it is open. A click on another control does
    there what it always does, so that one goes from card to card; one on the
    picture only puts the popover away. There is one at a time, and one more
    where that comes out of the first."""

    takes_back = False  # whether Esc undoes what was changed in it, too

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("Popover")
        self.of = None  # the widget it belongs to
        self._picture = None  # while it comes up
        popups().dress(self)

    def paintEvent(self, _event):
        painter = QPainter(self)
        paint_card(painter, self.rect(), self.testAttribute(Qt.WA_TranslucentBackground))
        painter.end()

    # --- where it stands

    def place_over(self, button, height, right=False):
        """Stand over the ``button``, ``height`` high, with their left edges in
        line, or the ``right`` ones; under it where the window has no room over it."""
        self.of = button
        corner = button.mapToGlobal(QPoint(button.width() if right else 0, 0))
        y = corner.y() - height - SPACE_S
        if y < max(self._room().top(), button.window().geometry().top()):
            y = corner.y() + button.height() + SPACE_S
        self._move_to(QPoint(corner.x() - (self.width() if right else 0), y), height)

    def place_at(self, widget, side="left", apart=SPACE_S):
        """Stand beside ``widget``, on its ``side`` ("left", "right", "below",
        "above"), or on the other where there is no room."""
        self.of = widget
        at, width, height = widget.mapToGlobal(QPoint(0, 0)), self.width(), self.height()
        along = geometry.edge_along(QRect(at, widget.size()), width, widget.window().geometry())
        # Beside it, its heading is in line with what was pressed, as far as its foot
        # stays over the window: on what lies beyond there is no shadow of it
        window = geometry.window_under(widget).geometry()
        level = at.y() + (min(widget.height(), CONTROL_HEIGHT) - CONTROL_SMALL) // 2 - SPACE_M
        tallest = self._may_need()
        level = max(min(level, window.bottom() + 1 - SPACE_S - tallest), window.top())
        places = {
            "left": QPoint(at.x() - width - apart, level),
            "right": QPoint(at.x() + widget.width() + apart, level),
            "below": QPoint(along, at.y() + widget.height() + apart),
            "above": QPoint(along, at.y() - height - apart),
        }
        room = self._room()

        def fits(side):
            place = places[side]
            if side in ("left", "right"):
                return room.left() <= place.x() and place.x() + width <= room.right() + 1
            return room.top() <= place.y() and place.y() + (height if side == "above" else tallest) <= room.bottom() + 1

        other = {"left": "right", "right": "left", "below": "above", "above": "below"}[side]
        side = side if fits(side) or not fits(other) else other
        self._move_to(places[side], height if side == "above" else tallest)

    def _may_need(self):
        """How high it may get while it is open, as far as that has to be known
        before: Wayland gives a popup its place as it comes up, and no other."""
        return self.height()

    def _room(self):
        """The screen that what it belongs to is on, but for its very edge."""
        screen = geometry.room_round(self.of)
        return screen.adjusted(SPACE_S, SPACE_S, -SPACE_S, -SPACE_S)

    def _move_to(self, place, height):
        """To ``place``, or as near as it is wholly on the screen."""
        if self.isVisible() and geometry.on_wayland():
            return
        room = self._room()
        self.move(
            max(min(place.x(), room.right() + 1 - self.width()), room.left()),
            max(min(place.y(), room.bottom() + 1 - height), room.top()),
        )

    # --- coming and going

    def come(self, seen):
        """Be seen as far as ``seen``, from 0 to 1, as it comes up (ui.popups)."""
        if seen < 1:
            if self._picture is None:
                self._picture = _Picture(self)
            self._picture.seen = seen
            self._picture.update()
        elif self._picture is not None:
            self._picture.hide()
            self._picture.deleteLater()
            self._picture = None

    def showEvent(self, event):
        self._put_others_away()
        self._mark(True)
        super().showEvent(event)

    def hideEvent(self, event):
        self.come(1.0)
        self._mark(False)
        super().hideEvent(event)

    def resizeEvent(self, event):
        self.come(1.0)  # (its picture no longer is what it looks like)
        super().resizeEvent(event)

    def _mark(self, open_):
        if isinstance(self.of, QAbstractButton) and not sip.isdeleted(self.of):
            self.of.setDown(open_)

    def _put_others_away(self):
        """Those that are open, but for the one that this comes out of."""
        out_of, widget = [], self.of or self.parentWidget()
        while widget is not None:
            out_of.append(widget)
            widget = widget.parentWidget()
        for other in QApplication.topLevelWidgets():
            if isinstance(other, Popover) and other.isVisible() and other is not self and other not in out_of:
                other.close()

    def mousePressEvent(self, event):
        if not self.rect().contains(event.pos()):
            # Qt has what lies under the mouse pressed next, unless it is told not to
            under = QApplication.widgetAt(event.globalPos())
            self.setAttribute(Qt.WA_NoMouseReplay, not self._goes_on_to(under))
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        """Esc puts it away. Where that undoes what was changed, what is typed and has not
        been taken yet goes with it: its field takes that as the keys leave it, which they
        do now, unheard. (They might stay with it, and leave once the next card opens.)"""
        field = self.focusWidget() if self.takes_back and event.key() == Qt.Key_Escape else None
        if isinstance(field, (QLineEdit, QAbstractSpinBox)):
            field.blockSignals(True)
            field.clearFocus()
            field.blockSignals(False)
        super().keyPressEvent(event)

    def _goes_on_to(self, under):
        """Whether the click that puts this away is one on ``under`` as well: on
        a control, but for the one that opened this, which would open it again."""
        if under is None or under is self.of:
            return False
        in_list = isinstance(under.parentWidget(), QAbstractItemView) and under is under.parentWidget().viewport()
        return in_list or isinstance(under, _PRESSED)


class Card(Popover):
    """A popover with a ``title``, and at the right of it a quiet button for what
    ``reset`` does. ``add_row`` puts a name and its field in line with those
    before, ``add_wide`` something across the whole card, ``add_note`` a sentence
    and ``add_link`` words that lead on. ``body`` is the layout they are in."""

    def __init__(self, title, parent=None, reset=None, width=WIDTH):
        super().__init__(parent)
        self.setAccessibleName(title)
        self.setFixedWidth(width)
        self._side = "left"  # of what it belongs to
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_M)
        head = self._head = QHBoxLayout()
        head.setSpacing(SPACE_S)
        self.heading = QLabel(title)
        self.heading.setObjectName("Heading")
        head.addWidget(self.heading)
        head.addStretch()
        self.reset_button = quiet_button("Reset")
        self.reset_button.setAccessibleName(f"Reset: {title}")
        self.reset_button.setProperty("dense", "true")
        if reset is not None:
            self.reset_button.clicked.connect(lambda: reset())
        head.addWidget(self.reset_button)
        head.addStrut(CONTROL_SMALL)  # (as the headings of the pages)
        layout.addLayout(head)
        self.reset_button.setVisible(reset is not None)  # (it is on the card now: before, it would be a window)
        self.body = QVBoxLayout()
        self.body.setSpacing(SPACE_S)
        layout.addLayout(self.body)
        self._rows = None  # the grid of the names and fields that stand under each other

    def set_title(self, title):
        self.heading.setText(title)
        self.setAccessibleName(title)

    # --- what is on it

    def add_row(self, name, field):
        """``field``, a widget or a layout, after its ``name``. Returns the
        name's label."""
        if self._rows is None:
            self._rows = QGridLayout()
            self._rows.setHorizontalSpacing(SPACE_M)
            self._rows.setVerticalSpacing(SPACE_S)
            self._rows.setColumnStretch(1, 1)
            self.body.addLayout(self._rows)
        label, row = NameLabel(name), self._rows.rowCount()
        self._rows.addWidget(label, row, 0)
        if isinstance(field, QWidget):
            label.setBuddy(field)
            self._rows.addWidget(field, row, 1)
        else:
            self._rows.addLayout(field, row, 1)
        return label

    def add_wide(self, widget):
        """``widget`` across the card: a switch with its words, a slider."""
        if self._rows is None:
            self.body.addWidget(widget)
        else:  # (more rows may follow, whose names stay in line)
            self._rows.addWidget(widget, self._rows.rowCount(), 0, 1, 2)
        return widget

    def add_note(self, text):
        """A sentence in small on what is over it. Returns its label."""
        note = QLabel(text)
        note.setObjectName("Hint")
        note.setWordWrap(True)
        return self.add_wide(note)

    def add_link(self, text, slot):
        """``text`` that leads on ("Plot style…"): the card makes way, then
        ``slot`` is called. Returns its button."""
        button = link_button(text, lambda: self._leave_for(slot), flush=True)
        self.body.addWidget(button, 0, Qt.AlignLeft)
        return button

    def _leave_for(self, slot):
        self.close()
        slot()

    def ask(self, question):
        """What ``question()`` returns, which asks in a window of its own (a
        colour): the card makes way for it, and is there again after it."""
        self.close()
        try:
            return question()
        finally:
            self.open_again()

    def open_again(self):
        """Be there again, where it stood, after another window had it go."""
        if self.of is not None and not sip.isdeleted(self.of) and self.of.isVisible():
            self.open_at(self.of, self._side)

    # --- coming up

    def open_at(self, widget, side="left"):
        """Open beside ``widget``, on its ``side`` ("left", "right", "below",
        "above"), or on the other where there is no room, wholly on the screen."""
        self._side = side
        self._reset_comes_last()
        self._fit()
        self.place_at(widget, side)
        self.show()
        self.setFocus(Qt.PopupFocusReason)

    def _reset_comes_last(self):
        """Tab goes to the fields first: the button joins the window anew.
        (Qt's setTabOrder puts nothing behind the last widget of a window.)"""
        button = self.reset_button
        if button.isHidden() or button.nextInFocusChain() is self:
            return
        button.setParent(None)
        self._head.addWidget(button)
        button.show()

    def _fit(self):
        """As high as what is on it."""
        self.setFixedHeight(self._needs())

    def _needs(self):
        layout = self.layout()
        layout.activate()
        return layout.heightForWidth(self.width()) if layout.hasHeightForWidth() else layout.sizeHint().height()

    def _may_need(self):
        """(With the rows that are not there yet.)"""
        if self.isVisible() or not geometry.on_wayland():
            return self.height()
        rows = [row for row in self.findChildren(QWidget, options=Qt.FindDirectChildrenOnly) if row.isHidden() and not row.isWindow()]
        for row in rows:
            row.show()
        tallest = self._needs()
        for row in rows:
            row.hide()
        return max(tallest, self.height())

    def event(self, event):
        done = super().event(event)
        if event.type() == QEvent.LayoutRequest and self.isVisible():  # (a row came, or went)
            self._fit()
            self._move_to(self.pos(), self.height())
        return done
