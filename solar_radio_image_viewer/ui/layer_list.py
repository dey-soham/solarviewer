"""
The Layers block of the inspector: the images of a composite, a row for each
with its value under the pointer, and how all of them are drawn.

It says what is clicked, by the number of the image among the composite's:
core/composite_layers.py fills it and does what is asked for.
"""

from typing import NamedTuple

from PyQt5.QtCore import QPoint, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .icons import launcher_icon, themed_icon
from .styles import SPACE_S, SPACE_XS, set_tone, theme_manager, themed
from .widgets import PercentEdit, kicker, link_button, segmented

ROW_HEIGHT = 22
SWATCH = 14


class Line(NamedTuple):
    """What a row says of an image."""

    number: int  # which of the composite's it is
    name: str
    offset: str = ""  # its time against the others'
    value: str = ""  # its peak, or why it is not drawn
    colour: str = ""  # "#rrggbb"; "" for a picture, which is grey
    shown: bool = True
    drawn: bool = True
    far: bool = False  # the offset is large enough to be a warning
    own: bool = False  # it is the image of the pane
    busy: bool = False  # it is on its way
    tip: str = ""


class LayersBlock(QWidget):
    """The block. ``show_layers``, ``show_values`` and ``show_drawing`` fill it."""

    composite_wanted = pyqtSignal(bool)  # the composite on screen, or the one image
    image_wanted = pyqtSignal(int)  # that of a row, as the image of the pane
    eye_clicked = pyqtSignal(int, bool)  # hide it or show it; True: it alone, or all again
    colour_wanted = pyqtSignal(int, QPoint)  # another colour, to be chosen at this place of the screen
    menu_wanted = pyqtSignal(int, QPoint)
    remove_wanted = pyqtSignal(int)
    stop_wanted = pyqtSignal(int)  # it is not to be waited for
    add_wanted = pyqtSignal()
    reset_wanted = pyqtSignal()
    changed = pyqtSignal(str, object)  # how they are drawn: a field of the Composite, what it is to be

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self._on, self._folds, self._unfolded = False, False, False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        self.composite_button = QPushButton("Composite")
        self.composite_button.setToolTip("The images below in one picture (C)")
        self.composite_button.clicked.connect(lambda: self.composite_wanted.emit(True))
        self.image_button = QPushButton("One image")
        self.image_button.setToolTip("The image of this tab alone, in its own range and colours (C)")
        self.image_button.clicked.connect(lambda: self.composite_wanted.emit(False))
        head.addWidget(kicker("Layers"))
        head.addStretch()
        head.addWidget(self._choice(self.composite_button, self.image_button, role="HeaderSegmented"))
        layout.addLayout(head)

        self.fold_button = link_button("", self._fold, flush=True)
        self.fold_button.setIconSize(QSize(10, 10))
        layout.addWidget(self.fold_button, 0, Qt.AlignLeft)
        self._body = QWidget()
        body = QVBoxLayout(self._body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACE_S)
        layout.addWidget(self._body)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(0)
        body.addLayout(self._rows)

        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        self.add_button = link_button("Add image…", self.add_wanted.emit, flush=True)
        self.add_button.setToolTip("Put more images in it, or take some out")
        self.reset_button = link_button("Reset", self.reset_wanted.emit)
        self.reset_button.setAccessibleName("Reset the composite")
        line.addWidget(self.add_button)
        line.addStretch()
        line.addWidget(self.reset_button)
        body.addLayout(line)
        body.addLayout(self._drawing_line())

        self.own_button = QPushButton("Each to its own peak")
        self.own_button.clicked.connect(lambda: self.changed.emit("scale", "own"))
        self.own_button.setToolTip("Every image is in full colour at its own peak: how strong they are, the key says")
        self.one_button = QPushButton("One scale")
        self.one_button.clicked.connect(lambda: self.changed.emit("scale", "one"))
        body.addWidget(self._choice(self.own_button, self.one_button, stretch=True))
        self.fold_button.hide()
        themed(self.fold_button, lambda _palette: self._show_fold())

    def _choice(self, *buttons, **look):
        """Two ``buttons`` of which one is on, side by side."""
        group = QButtonGroup(self)
        for button in buttons:
            button.setCheckable(True)
            group.addButton(button)
        return segmented(buttons, **look)

    def _drawing_line(self):
        """From what strength on the images are coloured, and where their
        contours are."""
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(SPACE_XS)
        self.colour_switch = QCheckBox("Colour from")
        self.colour_entry = PercentEdit(0, 95)
        self.colour_entry.setToolTip(
            "From what part of its peak on an image has a colour (wheel, arrow keys). "
            "Until it is changed, only what is 5 σ above the noise has one"
        )
        self.contours_switch = QCheckBox("Contours at")
        self.contours_entry = PercentEdit(1, 99, 5, several=True)
        self.contours_entry.setToolTip(
            "At what part of its peak an image has its contour (wheel, arrow keys). Several with commas: 30, 50, 70"
        )
        for switch, entry, field in (
            (self.colour_switch, self.colour_entry, "colour"),
            (self.contours_switch, self.contours_entry, "contours"),
        ):
            switch.setObjectName("Switch")
            switch.clicked.connect(lambda on, field=field: self.changed.emit(field, on))
            entry.setAccessibleName(f"{switch.text()}, in per cent of the peak")
            line.addWidget(switch)
            line.addWidget(entry)
            if entry is self.colour_entry:
                line.addStretch()
        self.colour_entry.changed.connect(lambda values: self.changed.emit("floor", values[0] / 100))
        self.contours_entry.changed.connect(
            lambda values: self.changed.emit("levels", tuple(value / 100 for value in values))
        )
        return line

    # ------------------------------------------------------- what it shows
    def show_which(self, composite):
        """What is on screen: the composite, or the one image, of which there is
        no more to say here."""
        (self.composite_button if composite else self.image_button).setChecked(True)
        self._on = composite
        self._show_fold()

    def show_layers(self, lines, folded=""):
        """The rows for ``lines``, from the top down. ``folded``: the words that
        stand for them, and for how they are drawn, until they are clicked on;
        "" has all of that there."""
        while len(self.rows) > len(lines):
            row = self.rows.pop()
            row.hide()
            self._rows.removeWidget(row)
            row.deleteLater()
        while len(self.rows) < len(lines):
            row = LayerRow(self)
            self.rows.append(row)
            self._rows.addWidget(row)
        for row, line in zip(self.rows, lines):
            row.show_line(line)
        self._keep_one_tab_stop()
        self.fold_button.setText(folded)
        self._folds = bool(folded)
        self._show_fold()

    def show_values(self, values=None):
        """At the right of the rows the ``values`` of the images, by their
        numbers; without any what they said before."""
        for row in self.rows:
            row.show_value(values and values[row.line.number])

    def show_drawing(self, composite, floor, levels, why_no_colour="", why_one="", as_made=False):
        """How the ``composite`` is drawn, from the parts ``floor`` and at the
        parts ``levels`` of the peaks. ``why_no_colour``: why its images cannot
        have colours; ``why_one``: why not one scale; ``as_made``: there is
        nothing to set back."""
        last = "Colour or contours: one of them has to stay"
        for switch, on, other, tip, why in (
            (self.colour_switch, composite.colour, composite.contours, "Each image in its colour", why_no_colour),
            (self.contours_switch, composite.contours, composite.colour, "The contours of each image", ""),
        ):
            why = why or (last if on and not other else "")
            switch.setChecked(on)
            switch.setEnabled(not why)
            switch.setToolTip(why or tip)
        self.colour_entry.setEnabled(composite.colour)
        self.contours_entry.setEnabled(composite.contours)
        self.colour_entry.set_values([round(100 * floor, 2)])
        self.contours_entry.set_values([round(100 * level, 2) for level in levels])
        (self.one_button if composite.scale == "one" else self.own_button).setChecked(True)
        self.one_button.setEnabled(not why_one)
        self.one_button.setToolTip(
            why_one or "Every image is in full colour at the highest peak of all, in brightness temperature"
        )
        self.reset_button.setEnabled(not as_made)
        self.reset_button.setToolTip(
            "Nothing was changed since it was made" if as_made
            else "All images shown, in the colours and at the levels they had when it was made"
        )

    def _fold(self):
        self._unfolded = not self._unfolded
        self._show_fold()

    def _show_fold(self):
        self.fold_button.setVisible(self._on and self._folds)
        self._body.setVisible(self._on and (self._unfolded or not self._folds))
        self.fold_button.setIcon(QIcon(themed_icon("spinbox_up.png" if self._unfolded else "spinbox_down.png")))
        self.fold_button.setToolTip(
            "Hide the images" if self._unfolded else "Show the images, a row for each, and how they are drawn"
        )

    # ----------------------------------------------------------- the keys
    def _keep_one_tab_stop(self, row=None):
        """Tab comes to one row, the last one that had the keys or that of the
        pane's image; the arrow keys go from there to the others."""
        had = next((one for one in self.rows if one.focusPolicy() == Qt.StrongFocus), None)
        own = next((one for one in self.rows if one.line.own), None)
        stop = row or had or own or next(iter(self.rows), None)
        for one in self.rows:
            one.setFocusPolicy(Qt.StrongFocus if one is stop else Qt.ClickFocus)

    def go_from(self, row, step):
        """The keys go ``step`` rows down (or up) from ``row``."""
        place = self.rows.index(row) + step
        if 0 <= place < len(self.rows):
            self._keep_one_tab_stop(self.rows[place])
            self.rows[place].setFocus(Qt.TabFocusReason)


class LayerRow(QFrame):
    """An image of the composite: the eye that hides it, its colour, its name
    and its value. A click makes it the image of the pane."""

    def __init__(self, block):
        super().__init__(block)
        self.setObjectName("LayerRow")
        self.setFixedHeight(ROW_HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self.line, self._block = None, block
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 6, 0)
        layout.setSpacing(SPACE_S)
        self.eye, self.swatch = QToolButton(), QToolButton()
        for button, size, slot in (
            (self.eye, 20, lambda: self._turn_eye(alone=bool(QApplication.keyboardModifiers() & Qt.AltModifier))),
            (self.swatch, 18, self._ask_colour),
        ):
            button.setObjectName("RowButton")
            button.setFixedSize(size, 20)
            button.setIconSize(QSize(SWATCH + 1, SWATCH + 1) if button is self.eye else QSize(SWATCH, SWATCH))
            button.setFocusPolicy(Qt.NoFocus)  # (Space and the menu key do the same)
            button.clicked.connect(slot)
            layout.addWidget(button)
        self.name, self.offset, self.value = QLabel(), QLabel(), QLabel()
        self.offset.setObjectName("Meta")
        self.value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self.name)
        layout.addWidget(self.offset)
        layout.addWidget(self.value, 1)  # (with room for a longer one: it changes with the pointer)
        self.stop_button = QToolButton()
        self.stop_button.setObjectName("RowButton")
        self.stop_button.setFixedSize(18, 18)
        self.stop_button.setIconSize(QSize(10, 10))
        self.stop_button.setFocusPolicy(Qt.NoFocus)  # (so does its menu)
        self.stop_button.setAccessibleName("Stop fetching")
        self.stop_button.setToolTip("Do not wait for it")
        self.stop_button.clicked.connect(lambda: self._block.stop_wanted.emit(self.line.number))
        layout.addWidget(self.stop_button)
        themed(self, lambda _palette: self._draw())

    def show_line(self, line):
        """The row says what is in ``line``, a :class:`Line`."""
        before, self.line = self.line, line
        # (every drawing lights all labels of the page: panels' show_image_context)
        for label in (self.name, self.offset, self.value):
            label.setEnabled(line.shown and line.drawn or label is self.value and not line.drawn)
        self.value.setText(line.value)
        if line == before:
            return
        self.name.setText(line.name)
        self.offset.setText(line.offset)
        set_tone(self.offset, "warning" if line.far else None)
        # (numbers stand in columns, words do not)
        self.value.setObjectName("Mono" if line.drawn else "Meta")
        set_tone(self.value, "warning" if line.value and not line.drawn and not line.busy else None)
        self.stop_button.setVisible(line.busy)
        self.setToolTip(line.tip)
        self.setAccessibleName(" ".join(filter(None, (line.name, line.offset, line.value))))
        self.setProperty("own", line.own)
        self.style().unpolish(self)
        self.style().polish(self)
        self._draw()

    def show_value(self, value=None):
        """At the right the ``value`` of the image; None: what it said before."""
        text = self.line.value if value is None or not self.line.drawn else value
        if text != self.value.text():
            self.value.setText(text)

    def _draw(self):
        if self.line is None:
            return
        shown = self.line.shown
        self.stop_button.setIcon(launcher_icon("pane_close.svg", 10))
        self.eye.setIcon(launcher_icon("eye.svg" if shown else "eye_off.svg", SWATCH + 1))
        self.eye.setToolTip(f"{'Hide' if shown else 'Show'} it (Alt+click: it alone, or all again)")
        self.swatch.setIcon(_swatch(self.line.colour, self.line.shown and self.line.drawn, self.devicePixelRatioF()))
        self.swatch.setEnabled(bool(self.line.colour))
        self.swatch.setToolTip("Another colour…" if self.line.colour else "Grey under the colours of the others")

    # ------------------------------------------------- what is done to it
    def _turn_eye(self, alone=False):
        self._block.eye_clicked.emit(self.line.number, alone)

    def _ask_colour(self):
        self._block.colour_wanted.emit(self.line.number, self.swatch.mapToGlobal(QPoint(0, self.swatch.height())))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self._block.image_wanted.emit(self.line.number)

    def contextMenuEvent(self, event):
        self._block.menu_wanted.emit(self.line.number, event.globalPos())

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self._block.image_wanted.emit(self.line.number)
        elif key == Qt.Key_Space:
            self._turn_eye(alone=bool(event.modifiers() & Qt.AltModifier))
        elif key == Qt.Key_Delete:
            self._block.remove_wanted.emit(self.line.number)
        elif key in (Qt.Key_Down, Qt.Key_Up):
            self._block.go_from(self, 1 if key == Qt.Key_Down else -1)
        else:
            super().keyPressEvent(event)


def _swatch(colour, live, ratio):
    """The colour of an image as a small tile, or the greys of a picture; an
    outline alone where it is not seen."""
    side = round(SWATCH * ratio)
    pixmap = QPixmap(side, side)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    fill = QColor(colour)
    if not colour:
        fill = QLinearGradient(0, 0, SWATCH, 0)
        fill.setColorAt(0, QColor("#000000"))
        fill.setColorAt(1, QColor("#dddddd"))
    if live:
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(0, 0, SWATCH, SWATCH), 4, 4)
    else:
        painter.setPen(QPen(QColor(colour or theme_manager.palette["text_dim"]), 1.2))
        painter.drawRoundedRect(QRectF(1, 1, SWATCH - 2, SWATCH - 2), 3.5, 3.5)
    painter.end()
    icon = QIcon(pixmap)
    icon.addPixmap(pixmap, QIcon.Disabled)  # (a picture's cannot be chosen, and is no fainter for it)
    return icon
