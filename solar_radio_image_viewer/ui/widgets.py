"""
Pieces every window is built from, so they all read the same way.

- ``dialog_layout``: a dialog's outer layout, with the usual margins
- ``button_bar``: the row of buttons at the bottom of a dialog, with the one
  main action last, filled with the accent, and quiet ones beside it
- ``foot_buttons``: the same width for the buttons of a window that lays them
  out itself, with something else between them
- ``kicker``: a heading alone
- ``segmented``: a row of choices on one track, one chosen
- ``chips``: a row of choices each on a ground of its own, any number on
- ``quiet_button``: one without a ground, for what is done with a block
- ``icon_button``: one that is an icon, ``more_button``: the "…" at the end of a row,
  with a menu
- ``link_button``: a text button in the accent, for what goes somewhere
- ``toggle_row``: a switch in a row of its own
- ``keeps_its_room``: what is beside a widget stays where it is while that is
  hidden
- ``field_row``: a row of a page of the inspector, a name and its fields
- ``vrule``: a short vertical line between groups in a bar
- ``empty_note``: what an area without content says, in the middle of it
- ``ElidedLabel``: a label that shortens its text with "…" to fit, never cut
- ``WrappedLabel``: one that wraps its text, inside a path or an address too
- ``NameLabel``: the name of a field beside it, with the field's tooltip
- ``linked``: a label of words with links in them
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
- ``key_caps``: a keyboard shortcut drawn as keys
"""

import math
import re

from PyQt5.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QRegExp, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import (
    QClipboard,
    QColor,
    QDesktopServices,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QRegExpValidator,
    QTextDocument,
    QValidator,
)
from PyQt5.QtWidgets import (
    QWIDGETSIZE_MAX,
    QAbstractButton,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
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
from .icons import set_icon
from .styles import (
    CONTROL_HEIGHT, FONT_CAPTION, RADIUS_S, SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SPACE_XS, STATUS_DOT, set_tone, text_font,
    theme_manager, themed,
)


def dialog_layout(dialog):
    """``dialog``'s vertical layout: 16px margins, 12px between blocks."""
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
    layout.setSpacing(SPACE_M)
    return layout


def button_bar(primary=None, secondary=None, extras=(), parent=None):
    """A dialog's buttons: ``primary`` ("Apply", slot) is the main action,
    filled with the accent and what Enter presses (but for a button that Tab
    came to: ui.focus_ring); ``secondary`` ("Cancel", slot) closes or
    cancels, quiet beside a main action; ``extras`` [("Reset", slot), ...] are
    other actions, quiet and kept to the left, with ``secondary`` then
    ``primary`` at the right (the stylesheet's button-layout, the same on
    every platform).

    Returns (box, buttons) with ``buttons`` the created QPushButtons by
    their text, for enabling, hiding or renaming later.
    """
    box = QDialogButtonBox(parent)
    box.layout().setSpacing(SPACE_S)
    buttons = {}

    def add(text, slot, place, role):
        # (its role first: the box shows it at once, and it would stay drawn as
        # what it was then)
        button = buttons[text] = QPushButton(text)
        button.setObjectName(role)
        button.clicked.connect(slot)
        box.addButton(button, place)
        return button

    for text, slot in extras:
        button = add(text, slot, QDialogButtonBox.ResetRole, "GhostButton")
        button.setProperty("extra", "true")
        button.setAutoDefault(False)  # the accent stays on the main action
    if secondary is not None:
        # (alone, it is the one thing to press here)
        add(*secondary, QDialogButtonBox.RejectRole, "GhostButton" if primary is not None else "").setAutoDefault(False)
    if primary is not None:
        # (The box makes it the dialog's default as it is shown. Not here: a
        # button that is one before it is in a dialog stays unknown to it, and
        # Enter then presses the first other button)
        add(*primary, QDialogButtonBox.AcceptRole, "PrimaryButton")
    return box, buttons


def foot_buttons(*buttons):
    """The ``buttons`` stand at the foot of a window that lays them out itself
    (with a note, a switch or a count between them): as wide, at least, as
    those of button_bar."""
    for button in buttons:
        button.setProperty("foot", "true")


def kicker(text, parent=None):
    """A block's heading."""
    label = QLabel(text, parent)
    label.setObjectName("Heading")
    return label


def segmented(choices, parent=None, stretch=False):
    """``choices`` in one group: words on a track, a raised thumb under the one
    that is chosen, which glides to the next. They are words, of which the first
    is chosen, or buttons made before (QPushButtons or QToolButtons, checkable
    ones for a choice). ``stretch`` gives each the same share of the width (the
    presets row). Returns the group, a ``controls.Segments``."""
    group = Segments(parent)
    group.setObjectName("Segmented")
    group.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)  # (as high as a button, however high its bar)
    layout = QHBoxLayout(group)
    layout.setContentsMargins(2, 2, 2, 2)
    layout.setSpacing(0)
    one_of_them = QButtonGroup(group)
    for number, choice in enumerate(choices):
        button = choice
        if isinstance(choice, str):
            button = QPushButton(choice)
            button.setAutoDefault(False)  # (Enter is for the main button of a window)
            button.setCheckable(True)
            button.setChecked(not number)
            one_of_them.addButton(button)
        if hasattr(button, "toggled"):
            group.take(button)
        if stretch:
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout.addWidget(button, 1 if stretch else 0)
    return group


def chips(boxes, parent=None):
    """``boxes`` (QCheckBoxes, any number of them on) in a row, in the Chip
    role: each has a ground and a tick of its own, so that the row does not
    read as ``segmented``'s one choice. Returns the row's widget."""
    row = QWidget(parent)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SPACE_XS)
    for box in boxes:
        box.setObjectName("Chip")
        layout.addWidget(box)
    return row


def keeps_its_room(widget):
    """The place of ``widget`` stays empty while it is hidden."""
    policy = widget.sizePolicy()
    policy.setRetainSizeWhenHidden(True)
    widget.setSizePolicy(policy)


def stacked(*widgets, apart=SPACE_XS):
    """The ``widgets`` one under the other, as one."""
    whole = QWidget()
    column = QVBoxLayout(whole)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(apart)
    for widget in widgets:
        column.addWidget(widget)
    return whole


def quiet_button(text, slot=None, parent=None):
    """A button of the block or the line it is in ("Reset", "Draw a region"),
    with no ground until the pointer is on it."""
    button = QPushButton(text, parent)
    button.setObjectName("GhostButton")
    button.setAutoDefault(False)
    if slot is not None:
        button.clicked.connect(slot)
    return button


def icon_button(icon, tip, slot=None):
    """A quiet button that is an ``icon``. Its ``tip`` is what it does, which is its
    name, and the keys for that: "Day after (Alt+Right)"."""
    button = QPushButton()
    button.setObjectName("IconOnlyNBGButton")
    button.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
    button.setAutoDefault(False)
    set_icon(button, icon)
    button.setToolTip(tip)
    button.setAccessibleName(tip.partition(" (")[0])
    if slot is not None:
        button.clicked.connect(lambda: slot())
    return button


def more_button(what, menu=None):
    """The "…" at the end of a row, whose ``menu`` (else one that is to be filled) has
    what the row has no button for: ``what``, for its tooltip."""
    button = QToolButton()
    button.setObjectName("IconOnlyNBGButton")
    set_icon(button, "ellipsis")
    button.setAccessibleName("More")
    button.setToolTip(f"More: {what}")
    button.setPopupMode(QToolButton.InstantPopup)
    button.setMenu(menu or QMenu(button))
    return button


def link_button(text, slot=None, parent=None, flush=False, small=False):
    """Words in the accent that lead somewhere, after a sentence or among
    others ("Try again", "All recent files"); what is done with a block is a
    ``quiet_button``. ``flush``: it begins or ends a line, and its text lines
    up with the lines above and below. ``small``: in a line of small type."""
    button = QPushButton(text, parent)
    button.setObjectName("SmallLink" if small else "LinkButton")
    button.setProperty("flush", flush)
    button.setCursor(Qt.PointingHandCursor)
    button.setAutoDefault(False)  # (Enter in a field is not a click on it)
    if slot is not None:
        button.clicked.connect(slot)
    return button


def toggle_row(switch):
    """A ``switch`` in a row of its own. Its name is its own text, so that a
    click on the name switches it too."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SPACE_XS)
    layout.addWidget(switch)
    layout.addStretch()
    row.setMinimumHeight(CONTROL_HEIGHT)
    return row


FIELDS_AT = 88  # pixels from the left edge of every row of the inspector to its field


def field_row(name, *fields):
    """A row of a page of the inspector: its ``name``, and from FIELDS_AT on its
    ``fields``, of which the first takes the room there is."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SPACE_S)
    label = NameLabel(name, fields[0])
    label.setFixedWidth(FIELDS_AT - SPACE_S)
    layout.addWidget(label)
    for index, field in enumerate(fields):
        layout.addWidget(field, 0 if index else 1)
    row.setMinimumHeight(CONTROL_HEIGHT)
    return row


def rule(parent=None):
    """A 1px horizontal line (the Rule role)."""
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
    """``text`` in the middle of an empty list or plot area, which says why
    it is empty ("No data loaded", "Choose a table to see its solutions")."""
    label = QLabel(text, parent)
    label.setObjectName("Label")
    label.setAlignment(Qt.AlignCenter)
    label.setWordWrap(True)
    return label


def hint(text="", tip=""):
    """A line of small text that explains what it stands under, over as many lines as
    it needs. (What it says may hold a name or a unit of a file: no markup.)"""
    label = QLabel(text)
    label.setObjectName("Hint")
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setToolTip(tip)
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
    exact = QFontMetricsF(metrics)  # (in whole pixels most digits are as wide as the widest)
    return re.sub(r"[0-9]", max("0123456789", key=exact.horizontalAdvance), text)


def paint_picture(painter, well, picture):
    """A small ``picture`` (a QImage) in its ``well``, a square; the frame of one while
    it is still to come (None)."""
    palette = theme_manager.palette
    painter.save()
    if picture is None:
        painter.setPen(QPen(QColor(palette["line"]), 1))
        painter.setBrush(QColor(palette["window"]))
        painter.drawRoundedRect(well.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS_S, RADIUS_S)
    else:
        shape = QPainterPath()
        shape.addRoundedRect(well, RADIUS_S, RADIUS_S)
        painter.setClipPath(shape)
        painter.fillRect(well, QColor(palette["canvas"]))
        size = picture.size().scaled(well.size().toSize(), Qt.KeepAspectRatio)
        box = QRectF(0, 0, size.width(), size.height())
        box.moveCenter(well.center())
        painter.drawImage(box, picture)
    painter.restore()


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
    ``elided_path`` does; with "whole" it is all there or not at all) and is
    whole in its tooltip. Set the text with ``setFullText``. ``least`` is the
    characters it always has room for."""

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
        return self._with_margins(self.fontMetrics().horizontalAdvance(self._full) + 4)

    def minimumSizeHint(self):
        return self._with_margins(self.fontMetrics().horizontalAdvance("M") * self._least)

    def _with_margins(self, width):
        margins = self.contentsMargins()
        return QSize(width + margins.left() + margins.right(), self.fontMetrics().height() + margins.top() + margins.bottom())

    def resizeEvent(self, event):
        self._elide()
        super().resizeEvent(event)

    def elided(self, mode, width):
        """The text as it is shown in ``width`` pixels, shortened as ``mode``
        says."""
        room = max(0, width - 2)
        if mode == "path":
            return elided_path(self.fontMetrics(), self._full, room)
        if mode == "whole":
            return self._full if self.fontMetrics().horizontalAdvance(self._full) <= room else ""
        return self.fontMetrics().elidedText(self._full, mode, room)

    def _elide(self):
        shown = self.elided(self._mode, self.width())
        self.setText(shown)
        if self._own_tip:  # (the whole text, only while some of it is hidden)
            super().setToolTip(as_typed(self._full) if shown != self._full else "")


def breakable(text, at="/_.-", longest=0):
    """``text`` with places a wrapped label may break it: after each of the
    characters ``at`` (a file name or path has no spaces to break at), but not
    in a number ("110.74"), and anywhere in a stretch without one of more than
    ``longest`` letters."""
    text = re.sub("(?<=[" + re.escape(at) + r"])(?!(?<=[0-9]\.)[0-9])", "\u200b", text)
    if longest:
        pieces = text.split("\u200b")
        text = "\u200b".join("\u200b".join(piece) if len(piece) > longest else piece for piece in pieces)
    return text


# No line ends at it. (U+2060 says the same, but the program's font does not have it: the
# lines of a paragraph with one stood wider apart than those of the others.)
JOINER = "\ufeff"


def joined(text, at="/-–"):
    """``text``, in which no line ends after one of the characters ``at``: "Jy/beam",
    "1–99%"."""
    return re.sub("(?<=[" + re.escape(at) + "])", JOINER, text)


def units_kept(text):
    """``text``, in which no number is parted from its unit where a line ends."""
    return re.sub(r"(?<=\d) (?=[^\W\d]{1,3}\b|[×%])|(?<=×) (?=\d)", "\u00a0", text)


def start_clean_copies(app):
    """What is copied in ``app`` has none of the marks in it that say where a line may
    end (``breakable``) or may not (``joined``): a path or a command with one, which
    nobody sees, does not work where it is pasted."""

    def clean(mode):
        # (asked for anew: Qt made it, and held by its own handlers alone it would go in
        # Python's next garbage collection, and they with it: the next copy then crashed)
        board = app.clipboard()
        ours = board.ownsClipboard() if mode == QClipboard.Clipboard else board.ownsSelection()
        text = board.text(mode) if ours else ""
        unmarked = re.sub("[\u200b" + JOINER + "]", "", text)
        if unmarked != text:
            board.setText(unmarked, mode)

    # (a moment later: Qt is still busy with what was copied)
    app.clipboard().dataChanged.connect(lambda: QTimer.singleShot(0, lambda: clean(QClipboard.Clipboard)))
    app.clipboard().selectionChanged.connect(lambda: QTimer.singleShot(0, lambda: clean(QClipboard.Selection)))


class WrappedLabel(QLabel):
    """Plain text that wraps, inside its long words too: an address or a path
    has no space to end a line at, and was cut at the label's edge. A number
    stays with its unit."""

    def __init__(self, text="", role=None, parent=None):
        super().__init__(parent)
        if role:
            self.setObjectName(role)
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setText(text)

    def setText(self, text):
        self._full = text
        super().setText(re.sub(r"\S{25,}", lambda word: breakable(word[0], "/@:_.-"), units_kept(text)))

    def text(self):
        return self._full

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())  # (not as wide as its longest word)


class LinkedLabel(QLabel):
    """Words with links among them. The keys go from link to link, and the ring that
    shows where they are (ui/focus_ring.py) lies round the link."""

    keys_moved = pyqtSignal()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason):
            self.focusNextPrevChild(event.reason() == Qt.TabFocusReason)  # (Qt stops at the words first)

    def focusNextPrevChild(self, forward):
        stays = super().focusNextPrevChild(forward)
        self.keys_moved.emit()
        return stays

    def part_with_keys(self):
        start, end = self.selectionStart(), self.selectionStart() + len(self.selectedText())
        if start < 0:
            return self.rect()
        words = QTextDocument()  # (as the label lays them out, which does not say where its link is)
        words.setDocumentMargin(0)
        words.setDefaultFont(self.font())
        words.setHtml(self.text())
        words.setTextWidth(self.width())
        top = (self.height() - words.size().height()) / 2  # (asked for that, it is laid out)
        block, part = words.findBlock(start), QRectF()
        layout, start, end = block.layout(), start - block.position(), end - block.position()
        for line in map(layout.lineAt, range(layout.lineCount())):
            first, last = max(start, line.textStart()), min(end, line.textStart() + line.textLength())
            if first < last:
                left, right = line.cursorToX(first)[0], line.cursorToX(last)[0]
                part |= QRectF(left, line.y(), right - left, line.height())
        return part.translated(layout.position()).translated(0, top).toAlignedRect()


def linked(text, links):
    """A label of ``text`` with a link in the place of each {}: (name, address), or
    (name, what it does)."""
    label = LinkedLabel()
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextBrowserInteraction)  # (to be copied, too)
    does = {f"#{place}": to for place, (_name, to) in enumerate(links) if callable(to)}
    label.linkActivated.connect(lambda to: does[to]() if to in does else QDesktopServices.openUrl(QUrl(to)))
    # (a label keeps the link colour it first laid out with)
    themed(label, lambda palette: label.setText(text.format(*(
        f'<a href="{f"#{place}" if callable(to) else to}" style="color: {palette["accent_text"]}">{name}</a>'
        for place, (name, to) in enumerate(links)
    ))))
    return label


class NameLabel(QLabel):
    """What a field beside it is called, its buddy. Who does not know the word
    points at the word, not at the field: it has the field's tooltip, or that of the
    one of its buttons that is chosen."""

    def __init__(self, name, field=None, parent=None):
        super().__init__(name, parent)
        self.setObjectName("Label")
        if field is not None:
            self.setBuddy(field)

    def event(self, event):
        if event.type() == QEvent.ToolTip and not self.toolTip() and self.buddy() is not None:
            chosen = (button for button in self.buddy().findChildren(QAbstractButton) if button.isChecked())
            tips = (field.toolTip() for field in (self.buddy(), *chosen))
            QToolTip.showText(event.globalPos(), next(filter(None, tips), ""), self)
            return True
        return super().event(event)


class PathEdit(QLineEdit):
    """A line edit for the path of a file or folder. A path too long for it
    is shown shortened while it is not being typed in, as ``elided_path``
    does: the name at its end whole, "…" among the folders before it (a
    plain line edit shows the end, cut in mid-letter); its tooltip is then
    the whole path. ``restore`` puts back the path it was last given
    (``setText``), in place of what was typed since; ``refuse`` outlines what
    was typed as wrong, until it is typed in again or gets another path.
    ``shorten`` (font metrics, text, width) is how a text too long is shown."""

    _given = ""
    shorten = staticmethod(elided_path)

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
        return self.shorten(self.fontMetrics(), text, rect.width()), rect, option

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


def short_power(number):
    """The text of a ``number`` with its power of ten as one types it:
    "2.598e6" for "2.598e+06"."""
    return re.sub(r"e\+?(-?)0*", r"e\1", number)


def to_type_over(value, figures=6):
    """``value`` as a field for a number has it: to so many ``figures``, but
    without a power of ten below a million (41302, not 4.13e4)."""
    text = f"{value:.{figures}g}"
    return f"{value:.0f}" if "e+" in text and abs(value) < 1e6 else short_power(text)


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
        return to_type_over(self._value, self._figures)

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


class FittedCombo(QComboBox):
    """A list that is as wide as the longest of its texts needs. (Qt measures the ink
    of a text, and paints it with the room about its letters as well: of a date the
    last digit was cut.)"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizeAdjustPolicy(QComboBox.AdjustToContents)

    def sizeHint(self):
        texts, metrics = [self.itemText(at) for at in range(self.count())], self.fontMetrics()
        inked = max((metrics.boundingRect(text).width() for text in texts), default=0)
        painted = max((metrics.horizontalAdvance(text) for text in texts), default=0) + 2
        return super().sizeHint() + QSize(max(0, painted - inked), 0)

    def minimumSizeHint(self):
        return self.sizeHint()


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
    label.setObjectName("Caption")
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
        self._colour = "text_3"  # of the palette

    def set_on(self, on, lost=False):
        self._colour = "success" if on else "error" if lost else "text_3"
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


class FootFade(QWidget):
    """Over the foot of a ``page`` that scrolls, while there is more below: what is
    there fades into the ``ground``, a colour of the palette by its name. A page
    that has another size has it ``follow()``."""

    def __init__(self, page, ground="window"):
        super().__init__(page)
        self._ground = ground
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()  # (until there is more below)
        bar = page.verticalScrollBar()
        bar.rangeChanged.connect(self.follow)
        bar.valueChanged.connect(self.follow)

    def follow(self, *_):
        page = self.parentWidget()
        bar, seen = page.verticalScrollBar(), page.viewport().geometry()
        self.setGeometry(seen.x(), seen.y() + seen.height() - SPACE_XL, seen.width(), SPACE_XL)
        self.setVisible(bar.value() < bar.maximum())

    def paintEvent(self, event):
        ground = QColor(theme_manager.palette[self._ground])
        clear = QColor(ground)
        clear.setAlpha(0)
        fading = QLinearGradient(0, 0, 0, self.height())
        fading.setColorAt(0, clear)
        fading.setColorAt(1, ground)
        painter = QPainter(self)
        painter.fillRect(self.rect(), fading)
        painter.end()


class ScrollPage(QScrollArea):
    """``body``, scrolling up and down where there is no room for all of it.
    While there is something to scroll the wheel scrolls, whatever it is
    over: the values of the controls that come under the pointer keep. The
    scroll bar stands in the right margin of the body, SPACE_M or more, so that
    what is in it does not move as the bar comes and goes. One that ``fades``
    does so at its foot while there is more below: into the ground of the window,
    or into the one that is named ("surface"). ``wide``: it is a column beside
    something else, of as many pixels, or of more where what is in it needs them
    (letters are not as wide on every system): else its right end was cut off."""

    TURNED = (QComboBox, QAbstractSpinBox, QSlider, PercentEdit)  # what the wheel gives another value
    GROWING_MS = 1000  # a block that is opened has its height by then, on a busy computer too

    def __init__(self, body, fades=False, parent=None, wide=None):
        super().__init__(parent)
        self._wide = wide
        self._fade = FootFade(self, "window" if fades is True else fades) if fades else None
        self._growing = None  # the block that the user has just opened
        self._growing_until = None  # the time it has for that
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)  # (Tab goes to the controls in it)
        self._taken = 0  # of the body's right margin, by the bar
        self.verticalScrollBar().rangeChanged.connect(self._make_room)
        self.setWidget(body)
        self._guard()
        self._take_width()

    def set_wide(self, wide):
        """It is a column of ``wide`` pixels from now on, or takes the room there is (None)."""
        self._wide = wide
        if wide is None:
            self.setMinimumWidth(0)
            self.setMaximumWidth(QWIDGETSIZE_MAX)
        self._take_width()

    def _take_width(self):
        if self._wide is not None:
            self.setFixedWidth(max(self._wide, self.widget().minimumSizeHint().width() + self._taken))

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

    def follow(self, block):
        """Keep ``block``, a ``Section``, in sight as it grows when the user opens it:
        all of it, or its heading and what comes next."""
        if self._growing_until is None:
            self._growing_until = QTimer(self, singleShot=True, interval=self.GROWING_MS)
            self.verticalScrollBar().rangeChanged.connect(self._bring_growing)
        block.folded.connect(lambda folded: self._begin_to_follow(None if folded else block))

    def _begin_to_follow(self, block):
        self._growing = block
        self._growing_until.start()

    def _bring_growing(self, *_):
        block = self._growing
        if block is None or not self._growing_until.isActive():
            return
        if block.height() + 2 * SPACE_L <= self.viewport().height():
            self.ensureWidgetVisible(block, 0, SPACE_L)
        else:
            self.verticalScrollBar().setValue(block.mapTo(self.widget(), QPoint(0, 0)).y())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fade is not None:
            self._fade.follow()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.LayoutRequest and watched is self.widget():
            self._guard()  # (what the page holds has changed)
            self._take_width()
        elif event.type() == QEvent.Wheel and isinstance(watched, self.TURNED) and self.scrolls():
            QApplication.sendEvent(self.verticalScrollBar(), event)
            return True
        return super().eventFilter(watched, event)


def key_parts(key):
    """The keys pressed together for ``key``: "Ctrl+Shift+Z" -> Ctrl, Shift,
    Z; "+" and "Ctrl++" end with the + key itself."""
    if len(key) == 1:
        return [key]
    if key.endswith("++"):
        return key[:-2].split("+") + ["+"]
    return [part for part in key.split("+") if part]


CAPS_IN_LINE = 19  # letters: as wide as Ctrl+Shift+Z


def key_caps(keys):
    """``keys``, which do the same ("Ctrl+Y", "Ctrl+Shift+Z"), drawn as keys:
    a cap for each one pressed, "+" between them and "or" between the
    alternatives, as many on a line as there is room for."""
    lines, taken = [], 0
    for index, key in enumerate(keys):
        parts = key_parts(key)
        wide = sum(3 + len(part) for part in parts)  # (in letters: a cap takes the room of three more)
        if not lines or taken + wide > CAPS_IN_LINE:
            lines.append([])
            taken = 0
        taken += wide
        if index:
            lines[-1].append(("or", False))
        for number, part in enumerate(parts):
            if number:
                lines[-1].append(("+", False))
            lines[-1].append(("−" if part == "-" else part, True))  # (as wide as the "+" of the key beside it)
    return KeyCaps(lines, " or ".join(keys))


class KeyCaps(QWidget):
    """What ``key_caps`` makes: ``lines`` of words, each with whether it is a
    cap. It paints them all: as labels they were four of five widgets in the
    window of the shortcuts, and most of the time that took to open."""

    HEIGHT, INSET = 18, 9.5  # pixels: of a cap, and at either side of its word

    def __init__(self, lines, name):
        super().__init__()
        self.setAccessibleName(name)
        self.lines = lines
        letters = QFontMetricsF(text_font(FONT_CAPTION))
        self._widths = [
            [math.ceil(letters.horizontalAdvance(word)) + (2 * self.INSET if cap else 0) for word, cap in line]
            for line in lines
        ]

    def sizeHint(self):
        across = max(sum(widths) + SPACE_XS * (len(widths) - 1) for widths in self._widths)
        return QSize(math.ceil(across), len(self.lines) * (self.HEIGHT + SPACE_XS) - SPACE_XS)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _event):
        painter, palette = QPainter(self), theme_manager.palette
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(text_font(FONT_CAPTION))
        place = QRectF(0, (self.height() - self.sizeHint().height()) // 2, 0, self.HEIGHT)
        for line, widths in zip(self.lines, self._widths):
            for (word, cap), width in zip(line, widths):
                place.setWidth(width)
                if cap:
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QColor(palette["fill"]))
                    painter.drawRoundedRect(place, RADIUS_S, RADIUS_S)
                painter.setPen(QColor(palette["text_2" if cap else "text_3"]))
                painter.drawText(place, Qt.AlignCenter, word)
                place.translate(width + SPACE_XS, 0)
            place.moveTo(0, place.bottom() + SPACE_XS)
        painter.end()
