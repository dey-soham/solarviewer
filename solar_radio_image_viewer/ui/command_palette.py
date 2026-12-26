"""
The command palette: a field over the top of the window, and under it all that
its words find. Enter does the one marked.

What there is to find is the caller's (``Entry``; the main window's are in
core/window_commands.py). ``found`` puts what a query finds in order, the best
first; it is without Qt.
"""

from dataclasses import dataclass, field
from typing import Callable, Optional

from PyQt5.QtCore import QAbstractListModel, QEvent, QModelIndex, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from .styles import FONT_BODY, FONT_META, RADIUS, RADIUS_LG, SPACE_M, SPACE_S, _qt_deleted, theme_manager
from .widgets import ElidedLabel, rule

WIDTH = 660
ROWS_SHOWN = 11
# How many of the files of a folder are listed: a longer list is no quicker to
# read than more of the name is to type
FILES_SHOWN = 50
# The states of what is chosen already, of several
CHOSEN = ("in use", "shown")
# Typed between the words that tell, but no part of most names
LITTLE_WORDS = ("a", "an", "of", "the")


# --------------------------------------------------------------------- matching
def _low(text):
    """``text`` in small letters, and with the hyphen of a keyboard for a dash
    ("1-99%", "time-distance")."""
    return text.lower().replace("–", "-")


@dataclass(eq=False)
class Entry:
    """Something the palette finds, and does."""

    text: str  # what it is called
    place: str  # where it is otherwise: "Image › Display presets"
    run: Callable
    tip: str = ""  # what it does
    keys: str = ""  # its shortcut
    why_not: str = ""  # why it cannot act now; "" if it can
    state: str = ""  # of a switch or a choice ("on", "off", one of CHOSEN), or a number set
    colormap: str = ""  # shown beside its name
    also: str = ""  # other words somebody may look for it with
    path: str = ""  # of the file it shows: that is listed once, as what fits best
    lasting: bool = True  # whether it comes first once used: not a file or a tab
    low: str = field(init=False, repr=False)
    begins: tuple = field(init=False, repr=False)  # where its words start

    def __post_init__(self):
        self.low = _low(self.text)
        self.begins = _begins(self.low)

    @property
    def key(self):
        """What it is remembered by."""
        return f"{self.place} › {self.text}"


def _begins(low):
    return tuple(i for i, c in enumerate(low) if c.isalnum() and (i == 0 or not low[i - 1].isalnum()))


def _letters(word, entry):
    """Where the letters of ``word`` are in the entry's text, in their order,
    each right after the one before or at the start of a word where it can
    be; None if they are not. The first has to start a word."""
    low, places, after = entry.low, [], 0
    for letter in word:
        if places and low.startswith(letter, after):
            place = after
        else:
            place = next((begin for begin in entry.begins if begin >= after and low[begin] == letter), -1)
            if place < 0 and places:
                place = low.find(letter, after)
        if place < 0:
            return None
        places.append(place)
        after = place + 1
    return places


def places_of(word, entry):
    """(how well ``word`` fits the text of ``entry``, where its letters are),
    or (0, []): the start of the text best, then the start of a word of it,
    then anywhere, then its letters in their order, if they are not all over
    the place."""
    at = entry.low.find(word)
    if at != 0:
        at = next((begin for begin in entry.begins if entry.low.startswith(word, begin)), at)
    if at >= 0:
        end = at + len(word)
        points = 100 if at == 0 else 80 if at in entry.begins else 50
        if points > 50 and not entry.low[end : end + 1].isalnum():  # (all of a word)
            points += 10
        if word == entry.low:  # (which is more than being in use already costs)
            points += 10
        return points, list(range(at, end))
    places = _letters(word, entry)
    if places is None:
        return 0, []
    # (less than anything that is as it was typed: "col" is no "Log console")
    jumps = [after for before, after in zip(places, places[1:]) if after != before + 1]
    points = 26 - sum(3 if place in entry.begins else 8 for place in jumps)
    return (points, places) if points > 0 else (0, [])


def _starts_a_word(typed, text):
    """Whether a word of ``text`` starts with ``typed``."""
    at = text.find(typed)
    while at > 0 and text[at - 1].isalnum():
        at = text.find(typed, at + 1)
    return at >= 0


def _points(words, entry):
    """(how well the ``words`` fit ``entry``, whether all of them are in it as
    they were typed); (0, False) if one of them does not fit. A word can also
    be of its place ("colormap hot"), or one of those it is called by others;
    a little one ("angle of polarization") need not be there."""
    total, counted, place, typed, of_its_place = 0, 0, entry.place.lower(), True, True
    for word in words:
        points, letters = places_of(word, entry)
        if points < 50:  # (its letters in their order at most)
            if _starts_a_word(word, entry.also):
                points = 70
            elif word in place:
                points, letters = max(points, 42 if _starts_a_word(word, place) else 10), []
            elif word in LITTLE_WORDS:
                continue
            else:
                typed = False
        if not points:
            return 0, False
        total += points
        counted += 1
        of_its_place = of_its_place and not letters
    if not counted:
        return 0, False
    points = total / counted
    if len(words) > 1 and _starts_a_word(" ".join(words), entry.low):
        points += 3  # ("stokes v" is Stokes V before it is Stokes I and V)
    # The one with less in its name that was not asked for comes first. What a
    # place alone was asked for has stays in the order it has there
    return max(points - (0 if of_its_place else min(len(entry.text), 80) / 10), 0.1), typed


def found(query, entries, used=(), files=None):
    """The ``entries`` that ``query`` finds, the best first; with nothing typed
    all of them, those ``used`` lately (their keys, the last one first) at the
    front. ``files``, if given, is a ``FolderFiles`` to look in too. Where
    nothing is called that, those that say it of what they do ("theme") come
    before those that merely have its letters."""
    words = _low(query).split()
    lately = {key: rank for rank, key in enumerate(used)}
    if not words:
        return _once_each(sorted(entries, key=lambda entry: lately.get(entry.key, len(lately))))
    fits = [_points(words, entry) for entry in entries]
    in_folder = list(files.found(words)) if files is not None else []
    if not in_folder and not any(typed for _points, typed in fits):
        fits = [
            (max(points, 42 * all(_starts_a_word(word, _low(entry.tip)) for word in words)), False)
            for entry, (points, _typed) in zip(entries, fits)
        ]
    ranked = []
    for index, (entry, (points, _typed)) in enumerate(zip(entries, fits)):
        if not points:
            continue
        # One of the many colormaps comes after a command, and if it only
        # begins so ("goes-rsuvi94") after those that others call that, too
        if entry.colormap:
            points = points - 15 if entry.low in words else 0.6 * points
        # Of two that fit as well: the one used lately, the one that can act
        # and is not in use already, and one with a shortcut
        points += 12 / (1 + lately[entry.key]) + 4 if entry.key in lately else 0
        points += bool(entry.keys) - 10 * bool(entry.why_not) - 5 * (entry.state in CHOSEN)
        ranked.append((-points, index, entry))
    ranked += [(-points, len(entries) + n, entry) for n, (points, entry) in enumerate(in_folder)]
    ranked.sort(key=lambda item: item[:2])
    return _once_each(entry for _points, _index, entry in ranked)


def _once_each(entries):
    """``entries``, but of those that show the same file only the first: it
    may be open in a tab, a recent one, and in the open folder."""
    listed, seen = [], set()
    for entry in entries:
        if not entry.path or entry.path not in seen:
            listed.append(entry)
            seen.add(entry.path)
    return listed


class FolderFiles:
    """The images of the open folder, found by a part of the name: as it is
    written, or without its marks ("1325" is in "sun_13_25_00.fits")."""

    _MARKS = str.maketrans("", "", "_-:., ")

    def __init__(self, paths, name_of, open_path):
        self._paths, self._name_of, self._open = paths, name_of, open_path
        self._names = None  # (the plain name of each, once something is typed)

    def found(self, words):
        """(points, Entry) of those that have all the ``words``."""
        words = [word.translate(self._MARKS) for word in words]
        words = [word for word in words if word]
        if not words or max(map(len, words)) < 2:
            return
        if self._names is None:
            self._names = [self._name_of(path).lower().translate(self._MARKS) for path in self._paths]
        shown = 0
        for index, name in enumerate(self._names):
            if all(word in name for word in words):
                path = self._paths[index]
                yield (70 if name.startswith(words[0]) else 48), Entry(
                    self._name_of(path), "In this folder", lambda path=path: self._open(path), tip=path,
                    path=path, lasting=False,
                )
                shown += 1
                if shown == FILES_SHOWN:
                    return


# ----------------------------------------------------------------- the palette
_ROOT = QModelIndex()


class _Found(QAbstractListModel):
    """What the query finds."""

    def __init__(self, parent):
        super().__init__(parent)
        self.entries, self.words = [], []

    def show(self, entries, words):
        self.beginResetModel()
        self.entries, self.words = entries, words
        self.endResetModel()

    def rowCount(self, parent=_ROOT):
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index, role=Qt.DisplayRole):
        entry = self.entries[index.row()]
        if role == Qt.UserRole:
            return entry
        if role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            return f"{entry.text}, {entry.place}"
        return None


class _Row(QStyledItemDelegate):
    """Paints an entry: its name, the letters typed marked in it, and beside
    it in small type where it is, or why it cannot act; at the right its
    colormap, its state and its keys."""

    PAD = 12

    def _fonts(self, option):
        name, small = QFont(option.font), QFont(option.font)
        name.setPointSizeF(FONT_BODY)
        small.setPointSizeF(FONT_META)
        return name, small

    def sizeHint(self, option, index):
        return QSize(100, QFontMetrics(self._fonts(option)[0]).height() + 14)

    def paint(self, painter, option, index):
        entry, palette = index.data(Qt.UserRole), theme_manager.palette
        chosen = bool(option.state & QStyle.State_Selected)
        dead = bool(entry.why_not)
        name_font, small_font = self._fonts(option)
        names, smalls = QFontMetrics(name_font), QFontMetrics(small_font)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if chosen:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["button_hover" if dead else "highlight_soft"]))
            painter.drawRoundedRect(QRectF(option.rect), RADIUS, RADIUS)
        rect = option.rect.adjusted(self.PAD, 0, -self.PAD, 0)
        lit = chosen and not dead
        quiet = QColor(palette["text_strong" if lit else "text_dim" if chosen else "text_secondary"])

        # From the right: the keys, the state, the colormap
        painter.setFont(small_font)
        for text, colour in ((entry.keys, quiet), (entry.state, QColor(palette["highlight_on_soft" if lit else "link"]))):
            if text:
                painter.setPen(quiet if dead or text == "off" else colour)
                painter.drawText(rect, Qt.AlignRight | Qt.AlignVCenter, text)
                rect.setRight(rect.right() - smalls.horizontalAdvance(text) - SPACE_M)
        if entry.colormap:
            swatch = QRectF(rect.right() - 96, rect.center().y() - 4, 96, 9)
            _paint_colormap(painter, swatch, entry.colormap)
            rect.setRight(int(swatch.left()) - SPACE_M)

        # The name, then the rest in what room is left
        beside = entry.why_not.split(":")[0] if dead else entry.place
        room = rect.width() - min(smalls.horizontalAdvance(beside) + SPACE_M, rect.width() // 3)
        text = names.elidedText(entry.text, Qt.ElideMiddle, room)
        painter.setFont(name_font)
        colour = QColor(palette["disabled" if dead else "text"])
        accent = QColor(palette["highlight_on_soft" if lit else "highlight_hover"])
        after = self._paint_name(painter, rect, names, text, entry, index.model().words, colour, accent)
        rect.setLeft(after + SPACE_M)
        painter.setFont(small_font)
        painter.setPen(quiet)
        painter.drawText(
            rect, Qt.AlignLeft | Qt.AlignVCenter, smalls.elidedText(beside, Qt.ElideRight, rect.width())
        )
        painter.restore()

    @staticmethod
    def _paint_name(painter, rect, metrics, text, entry, words, colour, accent):
        """Paint ``text``, the letters of ``words`` in the ``accent``. Returns
        where it ends."""
        marked = set()
        if text == entry.text and not entry.why_not:  # (an elided one has other places)
            for word in words:
                marked.update(places_of(word, entry)[1])
        x, start = rect.left(), 0
        for end in range(1, len(text) + 1):
            if end < len(text) and (end in marked) == (start in marked):
                continue
            run = text[start:end]
            painter.setPen(accent if start in marked else colour)
            width = metrics.horizontalAdvance(run)
            painter.drawText(QRect(x, rect.top(), width + 4, rect.height()), Qt.AlignLeft | Qt.AlignVCenter, run)
            x, start = x + width, end
        return x


def _paint_colormap(painter, rect, name):
    """A strip of the colormap ``name``, its low end at the left."""
    import matplotlib

    if name not in matplotlib.colormaps:
        return
    cmap = matplotlib.colormaps[name]
    gradient = QLinearGradient(rect.left(), 0, rect.right(), 0)
    for step in range(13):
        gradient.setColorAt(step / 12, QColor.fromRgbF(*cmap(step / 12)))
    path = QPainterPath()
    path.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 2, 2)
    painter.fillPath(path, gradient)
    # (an end in the colour of the row would leave the strip open)
    painter.strokePath(path, QColor(theme_manager.palette["border_light"]))


class _Field(QLineEdit):
    """The palette's field: the keys that move through the list go to it."""

    pressed = pyqtSignal(int)
    left = pyqtSignal()
    KEYS = (Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Tab, Qt.Key_Backtab,
            Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape)

    def event(self, event):
        # Before the window's shortcuts have them, and Tab moves the focus on
        if event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress) and event.key() in self.KEYS:
            event.accept()
            if event.type() == QEvent.KeyPress:
                self.pressed.emit(event.key())
            return True
        return super().event(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() != Qt.PopupFocusReason:  # (its own menu: Paste)
            self.left.emit()


class CommandPalette(QWidget):
    """The palette, over ``window`` until something is done or the focus goes
    elsewhere. ``entries`` is what there is to find, ``used`` the keys of
    those used lately, ``files`` a ``FolderFiles``. ``do(entry)`` is called
    with the one chosen, once the palette is gone."""

    closed = pyqtSignal()

    def __init__(self, window, entries, do, used=(), files=None):
        super().__init__(window)
        self._entries, self._do, self._used, self._files = entries, do, list(used), files
        self._before: Optional[QWidget] = window.focusWidget()  # has the keyboard again afterwards
        self.setAttribute(Qt.WA_DeleteOnClose)

        self.frame = QFrame(self)
        self.frame.setObjectName("CommandPalette")
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(SPACE_S, SPACE_S, SPACE_S, SPACE_S)
        layout.setSpacing(SPACE_S)
        self.field = _Field()
        self.field.setPlaceholderText("A command, a colormap, a tab, a file…")
        self.field.setAccessibleName("What to find")
        self.field.textChanged.connect(self._find)
        self.field.pressed.connect(self._key)
        self.field.left.connect(self.close)
        layout.addWidget(self.field)
        layout.addWidget(rule())

        self.list = QListView()
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setMouseTracking(True)
        self.list.setCursor(Qt.PointingHandCursor)
        self.model = _Found(self.list)
        self.list.setModel(self.model)
        self.list.setItemDelegate(_Row(self.list))
        self.list.entered.connect(self.list.setCurrentIndex)
        self.list.clicked.connect(lambda _index: self._run())
        self.list.selectionModel().currentChanged.connect(lambda now, _before: self._say(now))
        layout.addWidget(self.list)

        # What the one marked does, or why it cannot
        foot = QHBoxLayout()
        foot.setContentsMargins(SPACE_M, 0, SPACE_M, 2)
        self.tip = ElidedLabel("", role="Meta", mode=Qt.ElideRight)
        foot.addWidget(self.tip)
        layout.addLayout(foot)

        window.installEventFilter(self)  # (it keeps to the window's size)
        self._row_height = self.list.sizeHintForRow(0)
        self._find("")
        self._place()
        self.show()
        self.raise_()
        self.field.setFocus(Qt.OtherFocusReason)

    # ------------------------------------------------------------- where it is
    def _place(self):
        """Over the whole window, for a click beside the frame to close it;
        the frame at the top, as tall as what it lists."""
        window = self.parentWidget()
        self.setGeometry(window.rect())
        width = min(WIDTH, window.width() - 2 * SPACE_M)
        row = self.list.sizeHintForRow(0) if self.model.rowCount() else self._row_height
        self._row_height = max(row, 1)
        top = 40
        room = window.height() - top - 140
        rows = max(1, min(ROWS_SHOWN, self.model.rowCount(), room // self._row_height))
        self.list.setFixedHeight(rows * self._row_height)
        self.list.setVisible(self.model.rowCount() > 0)
        self.frame.layout().activate()
        self.frame.setGeometry((window.width() - width) // 2, top, width, self.frame.sizeHint().height())
        self.update()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Resize:
            self._place()
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        """A shadow under the frame, which lifts it off the window."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 5))
        around = QRectF(self.frame.geometry()).translated(0, 6)
        for spread in range(24, 0, -2):
            painter.drawRoundedRect(
                around.adjusted(-spread, -spread, spread, spread), RADIUS_LG + spread, RADIUS_LG + spread
            )

    def mousePressEvent(self, event):
        self.close()  # (beside the frame)

    # ----------------------------------------------------------- what it finds
    def _find(self, query):
        entries = found(query, self._entries, self._used, self._files)
        self.model.show(entries, _low(query).split())
        if entries:
            self.list.setCurrentIndex(self.model.index(0))
            self.list.scrollToTop()
        else:
            self.tip.setFullText(f"Nothing is called “{query.strip()}”")
        self._place()

    def _say(self, index):
        entry = index.data(Qt.UserRole) if index.isValid() else None
        if entry is not None:
            self.tip.setFullText(entry.why_not or entry.tip)

    def _key(self, key):
        if key == Qt.Key_Escape:
            self.close()
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            self._run()
        elif self.model.rowCount():
            last, page = self.model.rowCount() - 1, self.list.height() // self._row_height - 1
            row = self.list.currentIndex().row()
            if key in (Qt.Key_PageUp, Qt.Key_PageDown):
                row = min(max(row + (page if key == Qt.Key_PageDown else -page), 0), last)
            else:  # (round from one end to the other)
                row = (row + (1 if key in (Qt.Key_Down, Qt.Key_Tab) else -1)) % (last + 1)
            self.list.setCurrentIndex(self.model.index(row))

    def _run(self):
        entry = self.list.currentIndex().data(Qt.UserRole)
        if entry is None or entry.why_not:
            return
        self.close()
        # Once the window has the keyboard back, as if it was chosen there. (The
        # palette is deleted before that: nothing of it can be used then)
        QTimer.singleShot(0, lambda do=self._do: do(entry))

    def closeEvent(self, event):
        self.field.left.disconnect()  # (which closing takes the focus from)
        self.parentWidget().removeEventFilter(self)
        before = self._before
        if before is not None and self.field.hasFocus() and not _qt_deleted(before):
            before.setFocus(Qt.OtherFocusReason)
        super().closeEvent(event)
        self.closed.emit()
