"""
Tooltips as cards: what the thing is called, its key at the right, and in a
sentence what it does; at most 300 pixels wide, half a second after the mouse
has come to rest, beside the thing and never over it. On what is greyed, the
reason stands first.

The texts stay as they are set, for a screen reader and for whoever writes them.
:func:`read` takes one apart by how it is written:

    Rectangle (B): drag to draw a region (Shift: a square)
    Beam settings: its colours and width
    Open a FITS file or CASA image (Ctrl+O)
    Load an image first          (greyed: why, then an empty line, then the rest)

The name of a file or a path is not taken apart: the "(1)" of a folder "images (1)"
is no key.

Qt goes on deciding when one is shown and when it goes. Its little window for
them, a QLabel, is taken in hand by ``ui.popups`` like every other popup, and is
laid out and painted here.
"""

import html
import re
from typing import NamedTuple

from PyQt5.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QCursor, QPainter, QTextLayout, QTextOption
from PyQt5.QtWidgets import (
    QAbstractButton, QAbstractItemView, QHeaderView, QLabel, QLineEdit, QMenu, QTabBar, QToolButton, QWidget,
)

from . import geometry
from .item_delegates import width_of
from .styles import FONT_BODY, FONT_CAPTION, RADIUS_S, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, text_font, theme_manager

WIDEST = 300  # pixels, of the card
APART = SPACE_S  # pixels free between the thing and the card
CAP = 18  # the height of a key
LARGE = 72  # pixels: something higher is no control but a picture or a table, and the card goes by the mouse
ARROW = QSize(10, 18)  # of the mouse, which the card keeps clear of there

_ONE = (
    r"(?:(?:Ctrl|Shift|Alt|Meta|Cmd)\+)*"
    r"(?:F\d{1,2}|Space|Enter|Esc|Tab|Delete|Backspace|Home|End|Up|Down|Left|Right|PgUp|PgDown|[A-JL-Z0-9\[\]{}<>+\-=/,.])"
)  # (K is the unit of a temperature)
_KEYS = re.compile(rf"\s*\((?P<keys>{_ONE}(?:(?:, | or ){_ONE})?)(?: key)?\)(?=:|$)")
_FACT = re.compile(r"^[^:(]{1,40}: \S")
_PATH = re.compile(r"(?:^|\s)(?:~?/|[A-Za-z]:[\\/])\S")
LONGEST_NAME = 48  # letters: what stands before a colon and is longer is half a sentence


class Tip(NamedTuple):
    """A tooltip taken apart."""

    name: str  # "" if the text gives none
    keys: tuple  # as they are written: "Ctrl+O"
    said: tuple  # the paragraphs, each a tuple of its lines


def _plain(text):
    """The text of a tooltip without the marks of rich text."""
    if not Qt.mightBeRichText(text):
        return text
    text = re.sub(r"<br\s*/?>|</tr>|</li>", "\n", text)
    text = re.sub(r"</?p[^>]*>", "\n\n", text)
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def _paragraphs(text):
    """The paragraphs of ``text``, each a list of its lines. A line that only
    goes on with the sentence of the one before belongs to that one: where it
    was broken, the card is not. (A path is no sentence, nor is a word alone: files
    are listed like that.)"""
    paragraphs = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = []
        for line in filter(None, (" ".join(line.split()) for line in block.splitlines())):
            sentence = lines and " " in lines[-1] and not _PATH.match(lines[-1])
            if sentence and (line.lstrip("(“'\"")[:1].islower() or lines[-1].endswith(",")):
                lines[-1] += f" {line}"
            else:
                lines.append(line)
        if lines:
            paragraphs.append(lines)
    return paragraphs


def _begins(sentence):
    """``sentence`` with a capital letter, unless it begins with what is no word."""
    first = sentence.split()[0] if sentence.split() else ""
    return sentence[:1].upper() + sentence[1:] if re.fullmatch(r"[a-z]+[,.;:]?", first) else sentence


def _name_before(line):
    """The name that ``line`` begins with, and the rest: ("Ruler", "Click two
    points"); no name if there is none."""
    deep = 0
    for at, letter in enumerate(line[: LONGEST_NAME + 3]):
        deep += (letter == "(") - (letter == ")")
        rest = next((line[at + len(mark):] for mark in (": ", " — ") if line.startswith(mark, at)), "")
        if rest and not deep and at and line[at - 1] != " ":
            name = line[:at]
            return ("", line) if re.search(r"[.;?] ", name) else (name, _begins(rest))
    return "", line


def _names(name, shown):
    """Whether ``name`` is what a control is called that reads ``shown``: those
    words with a few more ("Solar activity around 13:26 UTC"), not the first half
    of a sentence about it ("Reset": "Back to the usual look: its colormap and
    range"). What reads a number, or nothing, may be called anything; with dots
    after it, it is a command."""
    if name.endswith("…"):
        return True
    name, shown = (re.findall(r"\w*[^\W\d]\w*", words.lower()) for words in (name, shown))
    return not shown or (set(shown) <= set(name) and len(name) - len(shown) <= 4)


def read(text, called="", offered=True, shown="", whole=""):
    """The :class:`Tip` that ``text`` is. ``called`` is the name of a control
    that shows no words, for a text that gives none, and ``shown`` the words of
    one that does; ``offered``, whether the control can be used; ``whole``, all
    that is written on the thing: a text that says the same is not taken apart."""
    paragraphs = _paragraphs(_plain(text))
    if not paragraphs:
        return Tip("", (), ())
    about = 0 if offered or len(paragraphs) == 1 else 1  # (the first says why it is greyed)
    lines = paragraphs[about]
    given = lines[0] == " ".join(whole.split()) or _PATH.match(lines[0])
    found = None if given else _KEYS.search(lines[0])
    if found and _PATH.search(lines[0][: found.start()]):  # (it says something of a path)
        found = None
    keys = ()
    if found:
        # (the minus is as wide as the plus, as in the menus)
        keys = tuple(re.sub("-$", "−", key) for key in re.split(r", (?=\S)| or ", found["keys"]))
        lines[0] = lines[0][: found.start()] + lines[0][found.end():]
    name = ""
    if not given and sum(bool(_FACT.match(line)) for line in lines) < 2:  # (several "Peak: 12.5" are a list of facts)
        name, rest = _name_before(lines[0])
        if keys or _names(name, shown):
            lines[0] = rest
        else:
            name = ""
    if not name and called:
        called = _KEYS.sub("", called).rstrip("…")
        known = set(re.findall(r"\w+", lines[0].lower()))
        if not set(re.findall(r"\w+", called.lower())) <= known:
            name = called
    return Tip(name, keys, tuple(tuple(lines) for lines in paragraphs))


# ----------------------------------------------------------- the card


def wrapped(text, font, width, beside=0):
    """``text`` in lines of at most ``width``, the first with room for what
    stands ``beside`` it: its QTextLayout, how wide the lines are, and how high
    they are together. (A path has no spaces to break it at.)"""
    laid = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    laid.setTextOption(option)
    laid.beginLayout()
    wide = high = 0.0
    while True:
        line = laid.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width - beside)
        line.setPosition(QPointF(0, high))
        high += line.height()
        wide = max(wide, line.naturalTextWidth() + beside)
        beside = 0
    laid.endLayout()
    return laid, wide, high


class _Line(NamedTuple):
    """A line of the text, which may take several on the card."""

    text: str
    font: object
    ink: str
    over: int  # pixels free over it
    beside: int  # pixels at its right that the keys take


class Card:
    """A :class:`Tip` laid out: its ``size``, and ``paint``."""

    text = ""  # of the tooltip it was made of

    def __init__(self, tip, offered=True):
        self._keys, self._small = tip.keys, text_font(FONT_CAPTION)
        self._caps = [max(CAP, width_of(key, self._small) + 2 * SPACE_XS + 4) for key in tip.keys]
        keys = sum(self._caps) + SPACE_XS * (len(self._caps) - 1)
        below = keys > WIDEST / 3  # (two long ones would leave no room for the text beside them)
        beside = keys + SPACE_L if self._caps and not below else 0
        lines = [_Line(tip.name, text_font(FONT_BODY, "medium"), "text", 0, beside)] if tip.name else []
        for paragraph, group in enumerate(tip.said):
            for number, text in enumerate(group):
                if text:
                    leads = not paragraph and (not tip.name or not offered)
                    over = 0 if not lines else SPACE_S if paragraph and not number else 2
                    lines.append(_Line(text, text_font(FONT_BODY), "text" if leads else "text_2", over, 0 if lines else beside))
        width = self._narrowest(lines)
        self._laid, high = [], float(SPACE_S)
        for line in lines:
            laid, _wide, tall = wrapped(line.text, line.font, width, line.beside)
            high += line.over
            # (the key is a little higher than the line it stands beside)
            lower = max(0, CAP - laid.lineAt(0).height()) / 2 if line.beside else 0
            self._laid.append((laid, line.ink, high + lower))
            high += tall + 2 * lower
        self._keys_at = high + SPACE_XS if below else SPACE_S
        if below:
            high, width = self._keys_at + CAP, max(width, keys)
        self.size = QSize(width + 2 * SPACE_M, int(high + 0.99) + SPACE_S)

    @staticmethod
    def _narrowest(lines):
        """The width that the text needs. One that wraps is narrowed as long as
        it takes no line more, so that its last one is not a word alone."""

        def count(width):
            return [wrapped(line.text, line.font, width, line.beside)[0].lineCount() for line in lines]

        room = WIDEST - 2 * SPACE_M
        needed = max((wrapped(line.text, line.font, 10_000, line.beside)[1] for line in lines), default=0)
        if needed <= room:
            return int(needed + 0.99)
        least, wanted = room // 2, count(room)
        while least < room:
            middle = (least + room) // 2
            if count(middle) == wanted:
                room = middle
            else:
                least = middle + 1
        return room

    def paint(self, painter, card):
        palette = theme_manager.palette
        for laid, ink, top in self._laid:
            painter.setPen(QColor(palette[ink]))
            laid.draw(painter, QPointF(card.x() + SPACE_M, card.y() + top))
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(self._small)
        right = card.right() - SPACE_M
        for key, wide in reversed(list(zip(self._keys, self._caps))):
            cap = QRectF(right - wide, card.y() + self._keys_at, wide, CAP)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["fill"]))
            painter.drawRoundedRect(cap, RADIUS_S, RADIUS_S)
            painter.setPen(QColor(palette["text_2"]))
            painter.drawText(cap, Qt.AlignCenter, key)
            right -= wide + SPACE_XS


# ------------------------------------------------- Qt's window for tooltips


def control_of(label):
    """What the tooltip in the window ``label`` is about. (Qt leaves it there for
    the style sheet; the window's parent is what its first tooltip was about.)
    Of a list or a table Qt names the part that scrolls."""
    control = label.property("_q_stylesheet_parent")
    if not isinstance(control, QWidget):
        control = label.parentWidget()
    around = control and control.parentWidget()
    return around if isinstance(around, QAbstractItemView) and around.viewport() is control else control


def _called(control):
    """What there is to call the ``control`` by: the name of a button that shows
    a picture alone, and the words that a button or a label reads."""
    if isinstance(control, QLabel):
        return "", _plain(control.text())
    if not isinstance(control, QAbstractButton):
        return "", ""
    pictured = isinstance(control, QToolButton) and control.toolButtonStyle() == Qt.ToolButtonIconOnly and not control.icon().isNull()
    return (control.accessibleName(), "") if pictured or not control.text() else ("", control.text().replace("&", ""))


def _written_on(control, mouse):
    """All that is written on what the tooltip is about, however little of it there is room for."""
    if isinstance(control, QHeaderView):  # (its indexAt() is closed to Python where Qt made it)
        place = control.viewport().mapFromGlobal(mouse)
        section = control.logicalIndexAt(place)
        model = control.model()
        return "" if section < 0 or model is None else str(model.headerData(section, control.orientation()) or "")
    if isinstance(control, QAbstractItemView):
        return str(control.indexAt(control.viewport().mapFromGlobal(mouse)).data() or "")
    if isinstance(control, QTabBar):
        return control.tabText(control.tabAt(control.mapFromGlobal(mouse)))
    if isinstance(control, (QAbstractButton, QLabel, QLineEdit)):
        return getattr(control, "fullText", control.text)()
    return ""


def _offered(control, mouse):
    """Whether what the tooltip is about can be used: the control, or the entry
    of the menu or the list under the mouse."""
    if isinstance(control, QMenu):
        action = control.actionAt(control.mapFromGlobal(mouse))
        return action is None or action.isEnabled()
    if isinstance(control, QAbstractItemView) and not isinstance(control, QHeaderView):
        index = control.indexAt(control.viewport().mapFromGlobal(mouse))
        return not index.isValid() or bool(index.flags() & Qt.ItemIsEnabled)
    if isinstance(control, QLabel) and control.buddy() is not None:  # (the name beside a field)
        control = control.buddy()
    return control is None or control.isEnabled()


def _place_of(control, mouse):
    """Where the thing is on the screen that the tooltip is about, and on which
    side of it the card goes: below it; beside an entry of a menu or of a list
    that has dropped down, whose neighbours one reads next."""
    drops_down = isinstance(control, QMenu) or (
        isinstance(control, QAbstractItemView) and control.window().windowType() == Qt.Popup
    )
    if drops_down:
        window = control.window()
        return QRect(window.x(), mouse.y() - SPACE_L, window.width(), 2 * SPACE_L), "right"
    if isinstance(control, QTabBar):
        tab = control.tabRect(control.tabAt(control.mapFromGlobal(mouse)))
        return QRect(control.mapToGlobal(tab.topLeft()), tab.size()), "below"
    if control is None or control.height() > LARGE:
        return QRect(mouse, ARROW), "below"
    return QRect(control.mapToGlobal(QPoint(0, 0)), control.size()), getattr(control, "tip_side", "below")


def lay_out(label):
    """The :class:`Card` for the tooltip that Qt has just put in its window
    ``label``, which gets its size and its place."""
    control, mouse = control_of(label), QCursor.pos()
    if control is None or not control.rect().contains(control.mapFromGlobal(mouse)):
        mouse = label.pos() - QPoint(2, 16)  # (so far from it Qt puts the window)
    offered = _offered(control, mouse)
    called, shown = _called(control)
    card = Card(read(label.text(), called, offered, shown, _written_on(control, mouse)), offered)
    card.text = label.text()
    wide, high = card.size.width(), card.size.height()
    thing, side = _place_of(control, mouse)
    room = geometry.screen_round(mouse) if control is None else geometry.room_round(control, mouse)
    if side == "right":
        x, y = thing.right() + 1 + APART, thing.top()
        if x + wide > room.right() + 1:
            x = thing.left() - APART - wide
    else:
        if thing.width() > WIDEST:  # (along something wide it goes with the mouse)
            x = max(thing.left(), min(mouse.x() - SPACE_L, thing.right() + 1 - wide))
        else:
            x = geometry.edge_along(thing, wide, room if control is None else control.window().geometry())
        y = thing.bottom() + 1 + APART
        if y + high > room.bottom() + 1:
            y = thing.top() - APART - high
    x = max(room.left(), min(x, room.right() + 1 - wide))
    y = max(room.top(), min(y, room.bottom() + 1 - high))
    label.clearMask()
    label.setGeometry(x, y, wide, high)
    return card
