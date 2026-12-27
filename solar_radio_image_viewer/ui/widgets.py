"""
Pieces every window is built from, so they all read the same way.

- ``dialog_layout``: a dialog's outer layout, with the usual margins
- ``button_bar``: the row of buttons at the bottom of a dialog, with the one
  main action last and outlined in the accent
- ``foot_buttons``: the same width for the buttons of a window that lays them
  out itself, with something else between them
- ``section``: a titled block inside a dialog or panel, lighter than a
  group box (no border), for grouping within an already framed area
- ``kicker``: a block's small-capitals heading in the accent
- ``segmented``: a row of choices in one outlined group, one chosen
- ``chips``: a row of choices each with its own outline, any number on
- ``link_button``: a text button in the accent with no border
- ``toggle_row``: a switch with its name and settings button on a surface
- ``vrule``: a short vertical line between groups in a bar
- ``empty_note``: what an area without content says, in the middle of it
- ``ElidedLabel``: a label that shortens its text with "…" to fit, never cut
- ``as_typed``: a file's name, or other words that are not ours, for a tooltip
  or a message
- ``PathEdit``: a line edit for a path, which shows a long one whole at both
  ends ("/home/…/image.fits") while it is not being typed in
- ``NumberEdit``: a line edit for a number of any size, kept in full
- ``PercentEdit``: one for a part of something in per cent, or several
- ``inline_unit``: a unit in the right end of a line edit
- ``StatusDotButton``: a status bar button led by a green or red dot
- ``ScrollPage``: a page of controls that scrolls where there is no room for
  all of it
- ``Popover``: a small window over the page, for what a button is about
- ``key_caps``: a keyboard shortcut drawn as keys
"""

import math
import re

from PyQt5.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QRegExp, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPalette, QPen, QRegExpValidator, QValidator
from PyQt5.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionFrame,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .controls import Segments
from .geometry import fit_width_to_text
from .styles import RADIUS_LG, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, STATUS_DOT, set_tone, theme_manager


def dialog_layout(dialog):
    """``dialog``'s vertical layout: 16px margins, 12px between blocks."""
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
    layout.setSpacing(SPACE_M)
    return layout


def button_bar(primary=None, secondary=None, extras=(), parent=None):
    """A dialog's buttons: ``primary`` ("Apply", slot) is the main action,
    outlined in the accent and what Enter presses (but for a button that Tab
    came to: ui.focus_ring); ``secondary`` ("Cancel", slot) closes or
    cancels; ``extras`` [("Reset", slot), ...] are other actions, kept to the
    left, with ``secondary`` then ``primary`` at the right (the stylesheet's
    button-layout, the same on every platform).

    Returns (box, buttons) with ``buttons`` the created QPushButtons by
    their text, for enabling, hiding or renaming later.
    """
    box = QDialogButtonBox(parent)
    buttons = {}
    for text, slot in extras:
        button = box.addButton(text, QDialogButtonBox.ResetRole)
        button.setAutoDefault(False)  # the accent stays on the main action
        button.clicked.connect(slot)
        buttons[text] = button
    if secondary is not None:
        text, slot = secondary
        button = box.addButton(text, QDialogButtonBox.RejectRole)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        buttons[text] = button
    if primary is not None:
        text, slot = primary
        # (The box makes it the dialog's default as it is shown. Not here: a
        # button that is one before it is in a dialog stays unknown to it, and
        # Enter then presses the first other button)
        button = box.addButton(text, QDialogButtonBox.AcceptRole)
        button.setObjectName("PrimaryButton")
        button.clicked.connect(slot)
        buttons[text] = button
    return box, buttons


def foot_buttons(*buttons):
    """The ``buttons`` stand at the foot of a window that lays them out itself
    (with a note, a switch or a count between them): as wide, at least, as
    those of button_bar."""
    for button in buttons:
        button.setProperty("foot", "true")


def section(title, parent=None):
    """A titled block: a label in the SectionTitle role over a layout to
    fill. Returns (widget, layout)."""
    widget = QWidget(parent)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    label = QLabel(title)
    label.setObjectName("SectionTitle")
    layout.addWidget(label)
    return widget, layout


def kicker(text, parent=None):
    """A block's heading: ``text`` in small spaced capitals, in the accent
    (the Kicker role; the stylesheet cannot space or capitalise letters,
    so that is done here)."""
    label = QLabel(text.upper(), parent)
    label.setObjectName("Kicker")
    font = QFont(label.font())
    font.setLetterSpacing(QFont.PercentageSpacing, 110)
    label.setFont(font)
    return label


def kicker_row(text, aside=None, parent=None):
    """A kicker with, at the right end of its line, ``aside``: a label in
    the Meta role, for a block's current state ("1–99%", "no image").
    Returns (row widget, aside label)."""
    row = QWidget(parent)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    layout.addWidget(kicker(text))
    layout.addStretch()
    label = QLabel(aside or "")
    label.setObjectName("Meta")
    layout.addWidget(label)
    return row, label


def segmented(buttons, parent=None, stretch=False, role="Segmented"):
    """``buttons`` (QPushButtons or QToolButtons, checkable ones for a
    choice) in one group: words on a track, a raised thumb under the one that
    is checked, which glides to the next. ``stretch`` gives each the same share
    of the width (the presets row). Returns the group widget."""
    group = Segments(parent)
    group.setObjectName("Segmented")
    layout = QHBoxLayout(group)
    layout.setContentsMargins(2, 2, 2, 2)
    layout.setSpacing(0)
    for button in buttons:
        if hasattr(button, "toggled"):
            group.take(button)
        button.setCursor(Qt.PointingHandCursor)
        if stretch:
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout.addWidget(button, 1 if stretch else 0)
    return group


def chips(boxes, parent=None):
    """``boxes`` (QCheckBoxes, any number of them on) in a row, in the Chip
    role: each has an outline and a tick of its own, so that the row does not
    read as ``segmented``'s one choice. Returns the row's widget."""
    row = QWidget(parent)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SPACE_XS)
    for box in boxes:
        box.setObjectName("Chip")
        box.setCursor(Qt.PointingHandCursor)
        layout.addWidget(box)
    return row


def link_button(text, slot=None, parent=None, flush=False):
    """A text button in the accent with no border, for a small action
    beside a line ("RMS box…", "All recent files →"). ``flush``: it begins a
    line, and its text lines up with the lines above and below."""
    button = QPushButton(text, parent)
    button.setObjectName("LinkButton")
    button.setProperty("flush", flush)
    button.setCursor(Qt.PointingHandCursor)
    if slot is not None:
        button.clicked.connect(slot)
    return button


def toggle_row(switch, settings_button=None, parent=None):
    """A switch (a QCheckBox in the Switch role, its name its own text, so
    that a click on the name switches it too) and, at the right, its
    settings button. The name and the gear are brighter while it is on
    (never the switch's hue alone)."""
    from .icons import launcher_icon

    row = QWidget(parent)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    layout.addWidget(switch)
    layout.addStretch()
    if settings_button is not None:
        layout.addWidget(settings_button)
    row.setMinimumHeight(26)

    def follow(on):
        if settings_button is not None:
            settings_button.setIcon(launcher_icon("gear_on.svg" if on else "gear_off.svg"))

    switch.toggled.connect(follow)
    row.refresh = lambda: follow(switch.isChecked())  # (after a theme change)
    follow(switch.isChecked())
    return row


def rule(parent=None):
    """A 1px horizontal line, fading at both ends (the Rule role)."""
    line = QFrame(parent)
    line.setObjectName("Rule")
    line.setFrameShape(QFrame.NoFrame)
    return line


def vrule(height=20, parent=None):
    """A 1px vertical line ``height`` tall, between groups in a bar."""
    line = QFrame(parent)
    line.setObjectName("VRule")
    line.setFrameShape(QFrame.NoFrame)
    line.setFixedHeight(height)
    return line


def empty_note(text, parent=None):
    """``text`` in muted type, centred: what an empty list or plot area says
    ("No data loaded", "Choose a table to see its solutions")."""
    label = QLabel(text, parent)
    label.setObjectName("Hint")
    label.setAlignment(Qt.AlignCenter)
    label.setWordWrap(True)
    return label


def empty_page(note, button):
    """A page for the place of what is not there yet: ``note`` (a label)
    and under it the ``button`` that brings it."""
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setSpacing(SPACE_M)
    layout.addStretch()
    layout.addWidget(note)
    layout.addWidget(button, 0, Qt.AlignHCenter)
    layout.addStretch()
    return page


def discard(widget):
    """``widget`` is gone now, and deleted when the event loop comes to it.
    (Hidden by itself first: Qt shows what came into a layout a moment later,
    as a window of its own if it has lost its parent meanwhile.)"""
    widget.hide()
    widget.setParent(None)
    widget.deleteLater()


def with_widest_digits(metrics, text):
    """``text`` with the widest digit for each of its digits: what to measure
    for the room of a text with a time in it. With the width of its own digits
    its neighbours would move to and fro as images are played."""
    return re.sub(r"[0-9]", max("0123456789", key=metrics.horizontalAdvance), text)


def elided_path(metrics, path, width):
    """``path`` as it fits in ``width``: the name at its end whole, and of
    the folders before it as many of the last as fit, whole, with the first
    where it fits too ("/home/…/day/image.fits", "…/day/image.fits"); the
    end of the name alone when even the name is too long."""
    if metrics.horizontalAdvance(path) <= width:
        return path
    folders, slash, name = path.rstrip("/").rpartition("/")
    room = width - metrics.horizontalAdvance(slash + name)
    if not slash or room < metrics.horizontalAdvance("…"):
        return metrics.elidedText(name or path, Qt.ElideLeft, width)
    parts = folders.split("/")
    lead = parts[: 2 if parts[0] == "" else 1]  # ("/home", "~", "data")
    for kept in range(len(parts) - 1, -1, -1):  # (the folders nearest the name tell the most)
        for start in (lead, []):
            if len(start) + kept >= len(parts) or not (start or kept):
                continue  # (the "…" stands for a folder at least)
            shown = "/".join(start + ["…"] + parts[len(parts) - kept:])
            if metrics.horizontalAdvance(shown) <= room:
                return shown + slash + name
    return "…" + slash + name


def as_typed(text):
    """``text``, which holds words that are not ours (the name of a file or a
    folder, say), for a tooltip or a message: Qt takes a "<b>" in one for
    formatting, unless its signs are written out. A label is told so once and
    for all: ``setTextFormat(Qt.PlainText)``."""
    return Qt.convertFromPlainText(text) if Qt.mightBeRichText(text) else text


class ElidedLabel(QLabel):
    """A label of one line that gives way to its neighbours: text too long
    for it is shortened with "…" (in the ``mode``'s place: the middle keeps
    both ends of a name; "path" keeps a path's file name whole, as
    ``elided_path`` does) and is whole in its tooltip. Set the text with
    ``setFullText``. ``least`` is the characters it always has room for."""

    def __init__(self, text="", role=None, mode=Qt.ElideMiddle, least=4, parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)
        if role:
            self.setObjectName(role)
        self._full = ""
        self._mode = mode
        self._least = least
        self._own_tip = True  # (until a tooltip of its own is set)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setFullText(text)

    def fullText(self):
        return self._full

    def setFullText(self, text):
        self._full = str(text)
        self.updateGeometry()
        self._elide()

    def setMode(self, mode):
        """Where the text is shortened from now on."""
        self._mode = mode
        self._elide()

    def setToolTip(self, text):
        """A tooltip of its own, in place of the whole text; an empty one
        gives the whole text's back."""
        self._own_tip = not text
        if text:
            super().setToolTip(text)
        else:
            self._elide()

    def sizeHint(self):
        metrics = self.fontMetrics()
        return QSize(metrics.horizontalAdvance(self._full) + 4, metrics.height())

    def minimumSizeHint(self):
        metrics = self.fontMetrics()
        return QSize(metrics.horizontalAdvance("M") * self._least, metrics.height())

    def resizeEvent(self, event):
        self._elide()
        super().resizeEvent(event)

    def elided(self, mode, width):
        """The text as it is shown in ``width`` pixels, shortened as ``mode``
        says."""
        room = max(0, width - 2)
        if mode == "path":
            return elided_path(self.fontMetrics(), self._full, room)
        return self.fontMetrics().elidedText(self._full, mode, room)

    def _elide(self):
        shown = self.elided(self._mode, self.width())
        self.setText(shown)
        if self._own_tip:  # (the whole text, only while some of it is hidden)
            super().setToolTip(as_typed(self._full) if shown != self._full else "")


class PathEdit(QLineEdit):
    """A line edit for the path of a file or folder. A path too long for it
    is shown shortened while it is not being typed in, as ``elided_path``
    does: the name at its end whole, "…" among the folders before it (a
    plain line edit shows the end, cut in mid-letter); its tooltip is then
    the whole path. ``restore`` puts back the path it was last given
    (``setText``), in place of what was typed since; ``refuse`` outlines what
    was typed as wrong, until it is typed in again or gets another path."""

    _given = ""

    def __init__(self, *args):
        super().__init__(*args)
        self.textEdited.connect(self._plain)

    def setText(self, text):
        self._given = text
        super().setText(text)
        self._plain()

    def restore(self):
        super().setText(self._given)
        self._plain()

    def refuse(self):
        set_tone(self, "error")

    def _plain(self):
        if self.property("tone"):
            set_tone(self, None)

    def _shortened(self):
        """(the text as it fits, where it goes), or None when the whole
        text fits or is being typed."""
        text = self.text()
        if self.hasFocus() or not text:
            return None
        option = QStyleOptionFrame()
        self.initStyleOption(option)
        rect = self.style().subElementRect(QStyle.SE_LineEditContents, option, self)
        margins = self.textMargins()
        left, right = margins.left(), margins.right()
        # The icons of its actions, as a line edit makes room for them:
        # each its width and 4 px
        for icon in self.findChildren(QToolButton):
            if icon.isHidden():
                continue
            if icon.geometry().center().x() < self.width() / 2:
                left += icon.width() + 4
            else:
                right += icon.width() + 4
        # (2 px: the gap a line edit keeps beside its text)
        rect.adjust(left + 2, margins.top(), -right - 2, -margins.bottom())
        if self.fontMetrics().horizontalAdvance(text) <= rect.width():
            return None
        return elided_path(self.fontMetrics(), text, rect.width()), rect, option

    def paintEvent(self, event):
        shortened = self._shortened()
        if shortened is None:
            super().paintEvent(event)
            return
        text, rect, option = shortened
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PE_PanelLineEdit, option, painter, self)
        group = QPalette.Active if self.isEnabled() else QPalette.Disabled
        painter.setPen(self.palette().color(group, QPalette.Text))
        painter.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.end()

    def event(self, event):
        if event.type() == QEvent.ToolTip and self._shortened() is not None:
            tip = self.toolTip()
            QToolTip.showText(event.globalPos(), f"{self.text()}\n{tip}" if tip else self.text(), self)
            return True
        return super().event(event)


# 1,656 and 1,234.5, not 12,5 or 0,125
_THOUSANDS = re.compile(r"(?<![\d.,])[1-9]\d{0,2}(?:,\d{3})+(?![\d,])")
# 4.97 × 10⁷, and 4.97x10^7
_POWER = re.compile(r"\s*[×x]\s*10(?:([⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+)|\^(-?\d+))")
_ON_THE_LINE = str.maketrans("⁻⁰¹²³⁴⁵⁶⁷⁸⁹", "-0123456789")


def with_point(text, cursor):
    """The ``text`` of a field for a number, and where its ``cursor`` is: a
    comma just typed, the decimal sign of many a keyboard, is a point, as is
    the one of a number put in as a whole; between the thousands of one (as
    numbers are shown here, and copied) there are none, and its power of ten
    is written e7."""
    if text[max(cursor - 1, 0):cursor] == ",":
        return f"{text[:cursor - 1]}.{text[cursor:]}", cursor
    plain = _THOUSANDS.sub(lambda number: number[0].replace(",", ""), text.replace("−", "-"))
    plain = _POWER.sub(lambda power: "e" + (power[1] or power[2]).translate(_ON_THE_LINE), plain)
    if plain.count(",") == 1 and "." not in plain:
        plain = plain.replace(",", ".")
    return plain, max(cursor - len(text) + len(plain), 0)


class DecimalSpinBox(QDoubleSpinBox):
    """A spin box for a number that need not be whole: typed with a point or
    with a comma, whatever the language of the system."""

    def validate(self, text, cursor):
        return super().validate(*with_point(text, cursor))


class _DecimalSign(QValidator):
    """Refuses nothing: the field itself says what is wrong with its text."""

    def validate(self, text, cursor):
        return (QValidator.Acceptable, *with_point(text, cursor))


def take_comma(*fields):
    """The ``fields``, for a number each, take one typed with a comma too."""
    for field in fields:
        field.setValidator(_DecimalSign(field))


class NumberEdit(QLineEdit):
    """A field for a number of any size: shown with six ``figures``, as the
    main window shows its range, and kept in full. A number counts as it is
    typed; text that is none goes back to the number on leaving the field.
    It is empty for NaN."""

    valueChanged = pyqtSignal(float)

    def __init__(self, value=0.0, parent=None, figures=6):
        super().__init__(parent)
        take_comma(self)
        self._figures = figures
        self._value = math.nan
        self.textEdited.connect(self._typed)
        self.editingFinished.connect(self._show)
        self.setValue(value)

    @staticmethod
    def _number(text):
        """The number ``text`` says, or None."""
        try:
            value = float(text.strip())
        except ValueError:
            return None
        return value if math.isfinite(value) else None

    def value(self):
        return self._value

    def says_number(self):
        """Whether the text is a number, value() then: while it is typed it
        can be none."""
        return self._number(self.text()) is not None

    def setValue(self, value):
        value = float(value)
        changed = value != self._value
        self._value = value
        self._show()
        if changed:
            self.valueChanged.emit(value)

    def _typed(self, text):
        value = self._number(text)
        if value is not None and value != self._value:
            self._value = value
            self.valueChanged.emit(value)

    def _written(self):
        if math.isnan(self._value):
            return ""
        text = f"{self._value:.{self._figures}g}"
        # (41302 rather than 4.13e+04, however few its figures)
        return f"{self._value:.0f}" if "e+" in text and abs(self._value) < 1e6 else text

    def _show(self):
        if self._number(self.text()) != self._value:  # (else as it was typed)
            self.setText(self._written())
        # A long number would otherwise show its end, hiding sign and digits
        self.setCursorPosition(0)


class PercentEdit(QLineEdit):
    """A field for a part of something in per cent (or in another ``unit``),
    from ``low`` to ``high``, or for ``several`` of them with commas between:
    typed, or changed by ``step`` with the wheel and the arrow keys (Page Up and
    Page Down: ten times that)."""

    changed = pyqtSignal(tuple)  # by the user: the numbers in it

    def __init__(self, low, high, step=1, several=False, unit="%", parent=None):
        super().__init__(parent)
        self._low, self._high, self._step, self._several = low, high, step, several
        self._values, self._turned, self._entered = (), 0, False
        self.setValidator(QRegExpValidator(QRegExp(r"[\d., ]*"), self))
        self.setAlignment(Qt.AlignRight)
        self._unit = inline_unit(self, unit)
        self._write()
        self.editingFinished.connect(self._typed)

    def set_steps(self, low, high, step, unit):
        """What can be typed from now on, and in which ``unit``."""
        self._low, self._high, self._step = low, high, step
        if unit != self._unit.text():
            self._unit.setText(unit)
            self._write()

    def values(self):
        return self._values

    def set_values(self, values):
        if tuple(values) != self._values:
            self._values = tuple(values)
            self._write()

    def _write(self):
        """The numbers as text, of more than two the first and the last while
        the keyboard is elsewhere."""
        numbers = [f"{value:.3g}" for value in self._values]
        text = ", ".join(numbers)
        if len(numbers) > 2 and not self.hasFocus():
            text = f"{numbers[0]}…{numbers[-1]}"
        self.setText(text)
        self.setCursorPosition(0)
        widest = "00…00" if len(numbers) > 1 else "00.0" if "." in text else "00"
        fit_width_to_text(self, f"{widest} %")

    def _typed(self):
        text = self.text() if self._several else self.text().replace(",", ".")
        if "…" not in text:  # (else nothing was typed)
            parts = re.findall(r"\d*\.?\d+", text)[: None if self._several else 1]
            self._take(round(min(max(float(part), self._low), self._high), 1) for part in parts)
        self._write()

    def _take(self, values):
        values = tuple(sorted(set(values)))
        if values and values != self._values:
            self._values = values
            self._write()
            self.changed.emit(values)

    def _turn(self, steps):
        """All of them higher by so many steps, as far as each can go."""
        moved = [round(value + steps * self._step, 1) for value in self._values]
        if moved and self._low <= moved[0] and moved[-1] <= self._high:
            self._take(moved)
        elif len(moved) == 1:
            self._take([min(max(moved[0], self._low), self._high)])

    def wheelEvent(self, event):
        self._turned += event.angleDelta().y()
        steps = int(self._turned / 120)
        self._turned -= 120 * steps
        if steps:
            self._turn(steps)
        event.accept()

    def keyPressEvent(self, event):
        steps = {Qt.Key_Up: 1, Qt.Key_Down: -1, Qt.Key_PageUp: 10, Qt.Key_PageDown: -10}.get(event.key())
        if steps is None:
            super().keyPressEvent(event)
            return
        self._typed()  # (what was typed so far counts)
        self._turn(steps)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._write()
        self._entered = event.reason() == Qt.MouseFocusReason
        if not self._entered:
            self.selectAll()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self._entered and not self.hasSelectedText():
            self.selectAll()  # (what is typed next takes the place of what there was)
        self._entered = False

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._write()


class _UnitPlacer(QObject):
    """Keeps an inline unit at the right end of its entry as either gets
    another size."""

    def __init__(self, entry, label):
        super().__init__(entry)
        self._label = label
        entry.installEventFilter(self)
        self.place(entry)

    def place(self, entry):
        hint = self._label.sizeHint()
        self._label.setGeometry(
            entry.width() - hint.width() - 7, (entry.height() - hint.height()) // 2,
            hint.width(), hint.height(),
        )

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Resize, QEvent.LayoutRequest):  # (the latter for the label's text)
            self.place(watched)
        return False


def inline_unit(entry, unit):
    """Show ``unit`` (say "σ") in muted text inside the right end of the
    line edit ``entry``; what is typed stays clear of it. Returns the label."""
    label = QLabel(unit, entry)
    label.setObjectName("Hint")
    label.setAttribute(Qt.WA_TransparentForMouseEvents)  # clicks reach the entry
    margins = entry.textMargins()
    entry.setTextMargins(
        margins.left(), margins.top(), label.sizeHint().width() + 3, margins.bottom()
    )
    _UnitPlacer(entry, label)
    return label


class StatusDotButton(QPushButton):
    """A StatusButton led by a round dot, as modern status bars show a
    connection: green while ``on`` (``set_on``), quiet while off, the
    state it rests in, and red while ``lost``. Its text still names the
    state, so the dot's colour is never the only sign of it."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setObjectName("StatusButton")
        self.setProperty("dot", "true")  # (the stylesheet leaves room for it)
        self._colour = "text_faint"  # of the palette

    def set_on(self, on, lost=False):
        self._colour = "status_on" if on else "status_off" if lost else "text_faint"
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme_manager.palette[self._colour]))
        radius = STATUS_DOT / 2
        # Where the text would begin without it (inside the 1px border),
        # level with the middle of the capitals
        centre = QPointF(1 + SPACE_S + radius, self.height() / 2)
        painter.drawEllipse(centre, radius, radius)
        painter.end()


class ScrollPage(QScrollArea):
    """``body``, scrolling up and down where there is no room for all of it.
    While there is something to scroll the wheel scrolls, whatever it is
    over: the values of the controls that come under the pointer keep. The
    scroll bar stands in the right margin of the body, SPACE_M or more, so that
    what is in it does not move as the bar comes and goes."""

    TURNED = (QComboBox, QAbstractSpinBox, QSlider, PercentEdit)  # what the wheel gives another value

    def __init__(self, body):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)  # (Tab goes to the controls in it)
        self._taken = 0  # of the body's right margin, by the bar
        self.verticalScrollBar().rangeChanged.connect(self._make_room)
        self.setWidget(body)
        self._guard()

    def _guard(self):
        for control in self.widget().findChildren(QWidget):
            if isinstance(control, self.TURNED):
                control.installEventFilter(self)  # (once, however often)
                if control.focusPolicy() == Qt.WheelFocus:  # (nor does the wheel put the keys into it)
                    control.setFocusPolicy(Qt.StrongFocus)

    def _make_room(self, *_):
        body = self.widget()
        if body is None or body.layout() is None or self.scrolls() == bool(self._taken):
            return
        left, top, right, bottom = body.layout().getContentsMargins()
        right += self._taken
        self._taken = max(min(self.verticalScrollBar().sizeHint().width(), right - 2), 0) if self.scrolls() else 0
        body.layout().setContentsMargins(left, top, right - self._taken, bottom)

    def scrolls(self):
        """Whether there is something to scroll."""
        bar = self.verticalScrollBar()
        return bar.maximum() > bar.minimum()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.LayoutRequest and watched is self.widget():
            self._guard()  # (what the page holds has changed)
        elif event.type() == QEvent.Wheel and isinstance(watched, self.TURNED) and self.scrolls():
            QApplication.sendEvent(self.verticalScrollBar(), event)
            return True
        return super().eventFilter(watched, event)


class Ground(QWidget):
    """The window behind its controls: a click on it gives the keys to
    ``heir``. (As a focus proxy, that would take the Tab that comes round to
    the window's first control too.)"""

    def __init__(self):
        super().__init__()
        self.heir = None
        self.setFocusPolicy(Qt.ClickFocus)

    def focusInEvent(self, event):
        self.heir.setFocus(event.reason())


class Popover(QFrame):
    """A small window over the page with what a button is about. It goes with a
    click beside it and with Esc. It is clear and paints its own ground, that
    of the menus: Qt fills a window out to its corners, and round ones would
    lie on a square."""

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setObjectName("Popover")
        self.setAttribute(Qt.WA_TranslucentBackground)

    def paintEvent(self, _event):
        palette = theme_manager.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(palette["surface_elevated"]))
        painter.setPen(QPen(QColor(palette["border_light"]), 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), RADIUS_LG, RADIUS_LG)
        painter.end()

    def place_over(self, button, height, right=False):
        """Stand over the ``button``, ``height`` high, with their left edges in
        line, or the ``right`` ones; under it where there is no room over it."""
        corner = button.mapToGlobal(QPoint(button.width() if right else 0, 0))
        y = corner.y() - height - SPACE_S
        if y < button.window().geometry().top():
            y = corner.y() + button.height() + SPACE_S
        self.move(corner.x() - (self.width() if right else 0), y)


def key_parts(key):
    """The keys pressed together for ``key``: "Ctrl+Shift+Z" -> Ctrl, Shift,
    Z; "+" and "Ctrl++" end with the + key itself."""
    if len(key) == 1:
        return [key]
    if key.endswith("++"):
        return key[:-2].split("+") + ["+"]
    return [part for part in key.split("+") if part]


def key_caps(keys):
    """``keys``, which do the same ("Ctrl+Y", "Ctrl+Shift+Z"), drawn as keys:
    a cap for each one pressed, "+" between them and "or" between the
    alternatives; long alternatives one under the other."""
    cell = QWidget()
    lines = QVBoxLayout(cell)
    lines.setContentsMargins(0, 0, 0, 0)
    lines.setSpacing(SPACE_XS)
    parts = [part for key in keys for part in key_parts(key)]
    stacked = len(keys) > 1 and (len(parts) > 3 or sum(map(len, parts)) > 8)
    line = None
    for index, key in enumerate(keys):
        if line is None or stacked:
            line = QHBoxLayout()
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(SPACE_XS)
            lines.addLayout(line)
        for word, role in ([("or", "Hint")] if index else []) + [
            pair
            for i, part in enumerate(key_parts(key))
            for pair in ([("+", "Hint")] if i else []) + [(part, "Key")]
        ]:
            label = QLabel(word)
            label.setObjectName(role)
            line.addWidget(label)
    for i in range(lines.count()):
        lines.itemAt(i).layout().addStretch()
    return cell
