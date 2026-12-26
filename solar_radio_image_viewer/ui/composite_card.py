"""
The card that starts a composite: what can be made of the image on screen
together with others, a row for each, over the button that asks for it.

What is in it comes from processing/composite_choices.py. A row that cannot be
made stands greyed in its place and says why. The first that can has the keys,
so that Enter makes it.
"""

import math

from PyQt5.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, pyqtSignal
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
from .icons import launcher_icon
from .item_delegates import DisabledItemDelegate
from .styles import SPACE_M, SPACE_S, theme_manager, themed
from .widgets import kicker_row, link_button, rule

WIDTH = 452
OPTIONS_WIDTH = 112
PICTURE = 40, 32
LEAST = 2  # images that make a composite


class CompositeCard(QFrame):
    """The card. ``show_choices`` fills it, again when more is known of the
    images there are."""

    chosen = pyqtSignal(object)  # the composite_choices.Choice of a row, with what is picked in it
    elsewhere = pyqtSignal()  # the images are to be looked for in another folder
    files_wanted = pyqtSignal()
    closed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
        self.setObjectName("Card")
        self.setFixedWidth(WIDTH)
        self.rows = []
        self._wanted = None  # the kind of row that Enter was pressed on before it was known
        self._button = None  # it stands over
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_S, 10, SPACE_S, SPACE_S)
        layout.setSpacing(2)
        head, self.subject = kicker_row("Composite", "")
        head.layout().setContentsMargins(SPACE_S, 0, SPACE_S, 4)
        layout.addWidget(head)
        self._list = QVBoxLayout()
        self._list.setSpacing(2)
        layout.addLayout(self._list)
        layout.addSpacing(4)
        layout.addWidget(rule())
        foot = QHBoxLayout()
        foot.setContentsMargins(SPACE_S, 4, SPACE_S, 0)
        self.files_button = link_button("Choose images…", lambda: self._leave_for(self.files_wanted), flush=True)
        foot.addWidget(self.files_button)
        foot.addStretch()
        layout.addLayout(foot)

    def show_choices(self, subject, choices, there=(), files_note=""):
        """The rows for ``choices``, of the image called ``subject``; ticked
        those of the kinds that are ``there``, in the composite already.
        ``files_note``: why no images can be chosen by hand."""
        room = WIDTH - 140  # (beside the heading)
        self.subject.setText(self.subject.fontMetrics().elidedText(subject, Qt.ElideMiddle, room))
        self.files_button.setEnabled(not files_note)
        self.files_button.setToolTip(files_note or "Several files, put together by what their headers say")
        if [row.kind for row in self.rows] != [choice.kind for choice in choices]:
            for row in self.rows:
                row.hide()
                self._list.removeWidget(row)
                row.deleteLater()
            self.rows = [ChoiceRow() for _ in choices]
            for row in self.rows:
                self._list.addWidget(row)
                row.asked.connect(self._asked)
                row.elsewhere.connect(lambda: self._leave_for(self.elsewhere))
        for row, choice in zip(self.rows, choices):
            row.show_choice(choice, choice.kind in there)
        if self.isVisible():
            self._place()
            wanted = next((row for row in self.rows if row.kind == self._wanted and not row.choice.looking), None)
            if wanted is not None:
                self._wanted = None
                if wanted.choice.possible:
                    self._asked(wanted.choice)
                    return
                if wanted.choice.elsewhere:
                    wanted.folder_button.setFocus(Qt.TabFocusReason)
                    return
            focused = self.focusWidget()
            if focused is None or focused.focusPolicy() == Qt.NoFocus:  # (a row that is greyed now)
                self._focus_first()

    def _asked(self, choice):
        """Enter or a click on the row of ``choice``: it is made, once what it
        is made of has been found."""
        if choice.looking:
            self._wanted = choice.kind
        else:
            self.close()
            self.chosen.emit(choice)

    def _leave_for(self, wanted):
        """Something is ``wanted`` that opens a dialog: the card makes way for it."""
        self.close()
        wanted.emit()

    def closeEvent(self, event):
        super().closeEvent(event)
        self.closed.emit()

    def show_above(self, button, kind=""):
        """Over the ``button``, their right edges in line. ``kind``: the row
        that is asked for has the keys."""
        self._button, self._wanted = button, None
        self._place()
        self.show()
        self._focus_first()
        asked = next((row for row in self.rows if row.kind == kind and row.focusPolicy() != Qt.NoFocus), None)
        if asked is not None:
            asked.setFocus(Qt.TabFocusReason)

    def _place(self):
        """As high as its rows need, over its button."""
        self.layout().activate()
        self.setFixedHeight(self.layout().heightForWidth(WIDTH))
        if self._button is not None:
            corner = self._button.mapToGlobal(QPoint(self._button.width(), 0))
            self.move(corner.x() - self.width(), corner.y() - self.height() - SPACE_S)

    def _focus_first(self):
        """The keys go to the first row that can be made, or may be, and is not
        in the composite yet; with none to where its images may be."""
        rows = [row for row in self.rows if row.focusPolicy() != Qt.NoFocus]
        elsewhere = [row.folder_button for row in self.rows if row.choice.elsewhere]
        first = next((row for row in rows if not row.there), None)
        (first or [*rows, *elsewhere, self.files_button][0]).setFocus(Qt.TabFocusReason)


class ChoiceRow(QFrame):
    """What can be made: its small picture, its name, what it is made of, and at
    the right what there is to choose about it."""

    marks_focus = True  # (ui.focus_ring lays no ring round it)
    asked = pyqtSignal(object)  # its Choice
    elsewhere = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ChoiceRow")
        self.kind, self.there, self._choice = "", False, None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE_S, 6, SPACE_S, 6)
        layout.setSpacing(SPACE_M)
        self.picture = QLabel()
        layout.addWidget(self.picture)
        words = QVBoxLayout()
        words.setSpacing(1)
        name = QHBoxLayout()
        name.setSpacing(6)
        self.title, self.tick = QLabel(), QLabel()
        self.tick.setToolTip("In the composite")
        name.addWidget(self.title)
        name.addWidget(self.tick)
        name.addStretch()
        self.said = QLabel()
        self.said.setObjectName("Meta")
        self.said.setWordWrap(True)
        words.addLayout(name)
        words.addWidget(self.said)
        layout.addLayout(words, 1)
        self.options, self.ticks = OptionBox(), TickBox()
        for box in (self.options, self.ticks):
            box.setFixedWidth(OPTIONS_WIDTH)
            layout.addWidget(box)
        self.options.currentIndexChanged.connect(self._say)
        self.folder_button = link_button("Other folder…", self.elsewhere.emit)
        self.folder_button.setToolTip("Look for the images of the other frequencies in a folder you choose")
        layout.addWidget(self.folder_button)
        themed(self, lambda _palette: self._draw())

    @property
    def choice(self):
        """Its Choice, with what is picked in it now."""
        if not self._choice.options:
            return self._choice
        picked = self.ticks.on() if self._choice.most else (self.options.currentIndex(),)
        return self._choice._replace(chosen=tuple(picked))

    def show_choice(self, choice, there=False):
        self._choice, self.kind, self.there = choice, choice.kind, there
        live = choice.possible or choice.looking
        self.title.setText(choice.title)
        self.title.setEnabled(live)
        self.tick.setVisible(there)
        self.folder_button.setVisible(choice.elsewhere)
        self.options.setVisible(bool(choice.possible and choice.options and not choice.most))
        self.ticks.setVisible(bool(choice.possible and choice.options and choice.most))
        if choice.options and choice.most:
            self.ticks.offer(choice.options, choice.chosen, choice.always, choice.most)
        elif choice.options:
            self.options.offer(choice.options, choice.chosen[0])
        self._say()
        self.setFocusPolicy(Qt.StrongFocus if live else Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor if live else Qt.ArrowCursor)
        self.setAccessibleName(choice.title)
        self.setProperty("live", live)
        self.style().unpolish(self)
        self.style().polish(self)
        self._draw()

    def _say(self):
        """What it is made of, with the option that is chosen now."""
        if self._choice is None:
            return
        option = self.choice.option if self._choice.possible else None
        said = option.said if option is not None and option.said else self._choice.said
        self.said.setText(said)
        self.setAccessibleDescription(said)

    def _draw(self):
        if self._choice is not None:
            self.picture.setPixmap(small_picture(self.kind, self.property("live"), self.devicePixelRatioF()))
            self.tick.setPixmap(launcher_icon("tick.svg", 14).pixmap(14, 14))

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._choose(True)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._choose(False)

    def _choose(self, on):
        """Its look as the row that the keys are for."""
        self.setProperty("chosen", on)
        for widget in (self, self.said):
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    def mouseReleaseEvent(self, event):
        if self.property("live") and event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.asked.emit(self.choice)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.asked.emit(self.choice)
        elif event.key() in (Qt.Key_Down, Qt.Key_Up):
            rows = [row for row in self.parentWidget().rows if row.focusPolicy() != Qt.NoFocus]
            step = rows.index(self) + (1 if event.key() == Qt.Key_Down else -1)
            if 0 <= step < len(rows):
                rows[step].setFocus(Qt.TabFocusReason)
        else:
            super().keyPressEvent(event)


class OptionBox(QComboBox):
    """The images, or the ways, to choose from in a row: what cannot be chosen
    is greyed and says why."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setToolTip("Which image to take")
        self.setAccessibleName("Which image")
        self.setModel(QStandardItemModel(self))
        self.setItemDelegate(DisabledItemDelegate(self))

    def offer(self, options, chosen):
        """The ``options`` (composite_choices.Option), the one numbered
        ``chosen`` in the box."""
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
        self.view().setMinimumWidth(self.view().sizeHintForColumn(0) + 2 * SPACE_M)  # (which the closed box cuts)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.ignore()  # (it makes the row)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        painter, option = QStylePainter(self), QStyleOptionComboBox()
        self.initStyleOption(option)
        room = self.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self).width()
        option.currentText = self.fontMetrics().elidedText(self.currentData() or "", Qt.ElideRight, room)
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        painter.drawControl(QStyle.CE_ComboBoxLabel, option)


class TickBox(QComboBox):
    """A box whose list is of ticks, and stays open while one ticks. Closed it
    says how many are on: "5 of 8"."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Frequencies")
        self.setToolTip("Which frequencies to take")
        self.setModel(QStandardItemModel(self))
        self.setItemDelegate(DisabledItemDelegate(self))
        self._always, self._most = (), 0
        for watched in (self.view(), self.view().viewport()):
            watched.installEventFilter(self)

    def offer(self, names, on, always, most):
        """The ``names``, ticked those numbered in ``on``: ``most`` of them at
        once, and those in ``always`` in any case."""
        self._always, self._most = always, most
        self.model().clear()
        for i, name in enumerate(names):
            item = QStandardItem(name)
            item.setCheckable(True)
            item.setCheckState(Qt.Checked if i in on else Qt.Unchecked)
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
                why = "A composite is of two images at least"
            elif i not in on and len(on) >= self._most:
                why = f"At most {self._most} at once: untick another one first"
            item.setEnabled(not why)
            item.setToolTip(why)
        self.update()

    def _toggle(self, index):
        item = self.model().itemFromIndex(index)
        if item is not None and item.isEnabled():
            item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)
            self._offer_ticks()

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
    painter.fillRect(0, 0, width, height, QColor("#06070c"))
    painter.setOpacity(1.0 if live else 0.38)
    painter.setPen(Qt.NoPen)
    _PICTURES[kind](painter)
    painter.setClipping(False)
    painter.setOpacity(1)
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(QColor(theme_manager.palette["border"]), 1))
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
    _round(painter, 20, 16, 9, (0, "#06070c"), (1, "#06070c"))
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


def _channels(painter):
    _disk(painter, 20, 16, 11)
    _glow(painter, 14, 12, 6, "#ffb03a", 0.7)
    _glow(painter, 25, 20, 6, "#4ad6ff", 0.7)


_PICTURES = {
    "page": _page,
    "frequencies": _frequencies,
    "euv": _euv,
    "corona": _corona,
    "contours": _contours,
    "times": _times,
    "stokes": _stokes,
    "channels": _channels,
    "radio": _euv,
}
