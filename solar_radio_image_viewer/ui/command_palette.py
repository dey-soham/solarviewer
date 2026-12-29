"""
The finder: a field over the top of the window, and under it all that its words
find. Enter does the one marked.

What there is to find is the caller's (``Entry``; the main window's are in
core/window_commands.py). ``found`` puts what a query finds in order, the best
first; it is without Qt.
"""

import functools
import itertools
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

from PyQt5.QtCore import QAbstractListModel, QEvent, QModelIndex, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from .icons import IconLabel
from .popups import paint_shadow
from .styles import (
    FONT_BODY,
    FONT_CAPTION,
    RADIUS,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    _qt_deleted,
    theme_manager,
)
from .widgets import ElidedLabel, link_button, rule

WIDTH = 660
ROWS_SHOWN = 11
# How many of the files of a folder are listed: a longer list is no quicker to
# read than more of the name is to type
FILES_SHOWN = 50
# ... and how many entries that have some of the words typed, where nothing has all
NEAR_SHOWN = 6
HERE = "In this folder"
# The states of what is chosen already, of several
CHOSEN = ("in use", "shown")
# What merely shows where it is comes so many points after what does something
AFTER = 25
# Typed with the words that tell ("how do I show the grid"), but no part of most names
LITTLE_WORDS = frozenset(
    "a an the my i me it is are what what's where how do does can to of in on off at as by or for with and from "
    "this that which much many some any want need go show see hide find get give change set make turn use add put adjust "
    "image images picture pictures".split())
# A word with so many letters may have one that is wrong, missing, too many or
# in the place of its neighbour, and one with so many two
ONE_SLIP, TWO_SLIPS = 5, 8
# How a word is found: as it was typed; by the first letter of each word ("sf",
# Save figure…); by what words begin with ("safi"); by letters that are merely
# in this order
AS_TYPED, INITIALS, BEGINNINGS, LETTERS = 3, 2, 1, 0


# --------------------------------------------------------------------- matching
def _low(text):
    """``text`` in small letters, and with the hyphen of a keyboard for a dash
    ("1-99%", "time-distance")."""
    return text.lower().replace("–", "-")


@dataclass(eq=False)
class Entry:
    """Something the finder finds, and does."""

    text: str  # what it is called
    place: str  # where it is otherwise: "Image > Range"
    run: Callable
    tip: str = ""  # what it does
    keys: str = ""  # its shortcut
    why_not: str = ""  # why it cannot act now; "" if it can
    state: str = ""  # of a switch or a choice ("on", "off", one of CHOSEN), or a number set
    colormap: str = ""  # shown beside its name
    also: str = ""  # other words somebody may look for it with
    first: tuple = ()  # those that mean it before anything else, whatever is called so
    once: tuple = ()  # what it was called in the version before
    was: str = ""  # other places it may be looked for in: where it was in the version before
    path: str = ""  # of the file it shows: that is listed once, as what fits best
    lasting: bool = True  # whether it comes first once used: not a file or a tab
    name: str = ""  # what it is always called, if its text changes ("Undo", of "Undo delete region")
    shows: bool = False  # where it is, and does nothing: after what does something
    elsewhere: bool = False  # in another window: after all that is in this one
    often: bool = False  # among the first before anything is typed
    low: str = field(init=False, repr=False)
    begins: tuple = field(init=False, repr=False)  # where its words start

    def __post_init__(self):
        self.low = _low(self.text)
        self.begins = _begins(self.low)

    # (each letter typed asks for these of every entry there is)
    @functools.cached_property
    def words(self):
        """All the words that it is called by, or its place."""
        return set(re.findall(r"\w+", f"{self.low} {self.also} {self.place}".lower()))

    @functools.cached_property
    def name_alone(self):
        """Its text without what explains it ("Stokes I · the total intensity")."""
        return self.low.partition(" · ")[0].rstrip("…")

    @functools.cached_property
    def places(self):
        """Where it is and was, and what the last menu on the way to it is called."""
        return f"{self.place} {self.was}".lower(), _low(self.place.rpartition(" > ")[2])

    @property
    def key(self):
        """What it is remembered by."""
        return f"{self.place} > {self.name or self.text}"


@functools.lru_cache(maxsize=5_000)  # (the same names each time the finder opens)
def _begins(low):
    """Where the words of ``low`` start."""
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
        points = 95 if at == 0 else 75 if at in entry.begins else 50
        if points > 50 and not entry.low[end : end + 1].isalnum():  # (all of a word: more than being greyed costs)
            points += 15
        if word == entry.low:  # (which is more than being in use already costs)
            points += 10
        return points, list(range(at, end))
    places = _letters(word, entry)
    if places is None:
        return 0, []
    # (less than anything that is as it was typed: "col" is no "Log console")
    points = 26 - sum(3 if place in entry.begins else 8 for place in _jumps(places))
    return (points, places) if points > 0 else (0, [])


def _jumps(places):
    """Those of the ``places`` that are not right after the one before."""
    return [after for before, after in zip(places, places[1:]) if after != before + 1]


@functools.lru_cache(maxsize=20_000)
def _slips(typed, word):
    """How many letters of ``typed`` are wrong, missing, too many or have changed
    places with their neighbour, of the beginning of ``word`` that it is nearest to."""
    before, row = None, list(range(len(word) + 1))
    for i, letter in enumerate(typed, 1):
        earlier, before, row = before, row, [i]
        for j, wanted in enumerate(word, 1):
            cost = min(before[j] + 1, row[j - 1] + 1, before[j - 1] + (letter != wanted))
            if i > 1 and j > 1 and letter == word[j - 2] and typed[i - 2] == wanted:
                cost = min(cost, earlier[j - 2] + 1)
            row.append(cost)
    return min(row)


def _stem(typed):
    """What the forms of a word begin with: "subtract" of "subtraction", "plot"
    of "plotting"; the word itself if it is none."""
    for ending, least in (("ions", 4), ("ion", 4), ("ing", 3), ("ed", 4), ("es", 4), ("s", 4)):
        stem = typed.removesuffix(ending)
        if stem != typed and len(stem) >= least:
            return stem[:-1] if len(stem) > 3 and stem[-1] == stem[-2] else stem
    return typed


def _mistyped(typed, entry):
    """Whether ``typed`` can be a slip of a word of ``entry``, or a form of it."""
    allowed = 0 if len(typed) < ONE_SLIP else 1 if len(typed) < TWO_SLIPS else 2
    stem, words = _stem(typed), entry.words
    return stem != typed and any(word.startswith(stem) for word in words) or allowed > 0 and any(
        len(word) >= len(typed) - allowed and _slips(typed, word) <= allowed for word in words)


def _starts_a_word(typed, text):
    """Whether a word of ``text`` starts with ``typed``."""
    at = text.find(typed)
    while at > 0 and text[at - 1].isalnum():
        at = text.find(typed, at + 1)
    return at >= 0


def _names(word, words, entry):
    """Whether the little ``word`` is one of the entry's name; the last of the
    ``words`` may be the beginning of one ("in", of "info")."""
    return word in entry.low.split() or word == words[-1] and _starts_a_word(word, entry.low)


def marked(words, entry):
    """Where the letters of the entry's name are that ``words`` were found by:
    here and there in it only if it was found by its letters."""
    points, how = _points(words, entry)
    by_letters = points > 0 and how != AS_TYPED
    return {
        place for word in words if word not in LITTLE_WORDS or _names(word, words, entry)
        for points, places in [places_of(word, entry)] if points >= 50 or by_letters for place in places}


def _points(words, entry):
    """(how well the ``words`` fit ``entry``, the least of how they are found);
    (0, LETTERS) if one of them does not fit. A word can also be of its place
    ("colormap hot"), or one of those it is called by others; a little one
    ("angle of polarization") need not be there, and tells only of two that fit
    as well the one that has it ("how do I zoom in")."""
    telling = [word for word in words if word not in LITTLE_WORDS]
    typed = " ".join(words)
    told = " ".join(telling) or typed
    if typed in entry.first or told in entry.first:
        return 130 + AFTER * entry.shows, AS_TYPED
    if entry.name_alone in (typed, told):  # (word for word: "Stokes I and V" is not Stokes V)
        return 125 + (entry.name_alone == typed), AS_TYPED
    if typed in entry.once:
        return 115 + AFTER * entry.shows, AS_TYPED
    place, menu = entry.places
    in_that_menu = menu in (typed, told)
    total, counted, little, how, of_its_place = 0, 0, 0, AS_TYPED, True
    for word in words:
        if telling and word not in telling:
            little += _names(word, words, entry)
            continue
        points, letters = places_of(word, entry)
        if points < 50:  # (its letters in their order at most)
            if _starts_a_word(word, entry.also):
                points = 70
            elif word in place:
                points, letters = max(points, 42 if _starts_a_word(word, place) else 10), []
            else:
                jumps = _jumps(letters)
                each = INITIALS if len(jumps) == len(letters) - 1 else BEGINNINGS
                how = min(how, each if set(jumps) <= set(entry.begins) else LETTERS)
        if not points:
            return 0, LETTERS
        total += points
        counted += 1
        of_its_place = of_its_place and not letters
    if not counted:
        return 0, LETTERS
    points = max(total / counted, 72 * in_that_menu)  # (more than an everyday word for something else)
    points += 3 * little
    if len(words) > 1 and _starts_a_word(" ".join(words), entry.low):
        points += 3  # ("stokes v" is Stokes V before it is Stokes I and V)
    # The one with less in its name that was not asked for comes first. What a
    # place alone was asked for has stays in the order it has there
    return max(points - (0 if of_its_place else min(len(entry.text), 80) / 10), 0.1), how


def found(query, entries, used=(), files=None):
    """The ``entries`` that ``query`` finds, the best first; with nothing typed
    all of them: those ``used`` lately (their keys, the last one first), what is
    done often, the others, and at the end what cannot act now. ``files``, if
    given, is a ``FolderFiles`` to look in too. Where nothing is called that,
    those that say it of what they do ("theme"), and those of which it is a slip
    ("contuors") or a form ("subtraction"), come before those that merely have its
    letters, which are left out where something is, and for several words. What is in
    another window comes after all that, unless it alone was called what is typed."""
    words = _low(query).replace("…", " ").replace("...", " ").split()  # (a name copied from a menu has them)
    lately = {key: rank for rank, key in enumerate(used)}
    if not words:
        return _once_each(sorted(entries, key=lambda entry: (
            lately.get(entry.key, len(lately)), bool(entry.why_not), not entry.often)))
    here, called_so = _ranked(words, [entry for entry in entries if not entry.elsewhere], lately, files)
    elsewhere, _called_so = _ranked(words, [
        entry for entry in entries if entry.elsewhere and (not here or _points(words, entry)[1] == AS_TYPED)], lately)
    first = not called_so and any(" ".join(words) in entry.once for entry in elsewhere)
    return elsewhere + here if first else here + elsewhere


def _ranked(words, entries, lately, files=None):
    """(those of the ``entries`` that the ``words`` find, the best first; whether any is called so)."""
    fits = [_points(words, entry) for entry in entries]
    in_folder = list(files.found(words)) if files is not None else []
    is_called_so = bool(in_folder) or any(how == AS_TYPED for _points, how in fits)
    if not is_called_so:
        several = sum(word not in LITTLE_WORDS for word in words) > 1
        fits = [
            (max(
                points * (how != LETTERS or not several),
                42 * all(_starts_a_word(word, _low(entry.tip)) for word in words),
                40 * all(places_of(word, entry)[0] >= 50 or _starts_a_word(word, entry.also) or word in LITTLE_WORDS
                         or _mistyped(word, entry) for word in words),
            ), how)
            for entry, (points, how) in zip(entries, fits)
        ]
    ranked = []
    for index, (entry, (points, how)) in enumerate(zip(entries, fits)):
        if not points or is_called_so and how < INITIALS:
            continue
        # One of the many colormaps comes after a command, and if it only
        # begins so ("goes-rsuvi94") after those that others call that, too
        if entry.colormap:
            points = points - 15 if entry.low in words else 0.6 * points
        # Of two that fit as well: the one used lately, the one that can act
        # and is not in use already, and one with a shortcut
        points += 12 / (1 + lately[entry.key]) + 4 if entry.key in lately else 0
        points += bool(entry.keys) - 10 * bool(entry.why_not) - 5 * (entry.state in CHOSEN) - AFTER * entry.shows
        ranked.append((-points, index, entry))
    ranked += [(-points, len(entries) + n, entry) for n, (points, entry) in enumerate(in_folder)]
    ranked.sort(key=lambda item: item[:2])
    return _once_each(entry for _points, _index, entry in ranked), is_called_so


def nearest(query, entries):
    """The few of the ``entries`` that come nearest to a ``query`` that ``found``
    has nothing for: those with the most of its words that tell; where they have
    different ones, the best for each in turn ("compare with AIA")."""
    words = [word for word in dict.fromkeys(_low(query).split()) if word not in LITTLE_WORDS]
    points_of = {}  # of an entry, by its index: {a word that it has: how well}
    for word in words if len(words) > 1 else ():
        fits = [(index, *_points([word], entry)) for index, entry in enumerate(entries)]
        has_it = [(index, points) for index, points, how in fits if how == AS_TYPED and points > 0]
        for index, points in has_it or ((index, 40) for index, entry in enumerate(entries) if _mistyped(word, entry)):
            entry = entries[index]
            points_of.setdefault(index, {})[word] = (
                points * (0.6 if entry.colormap else 1) - 10 * bool(entry.why_not) - AFTER * (entry.shows + entry.elsewhere))
    most = max(map(len, points_of.values()), default=0)
    lists = {}
    for index, points in points_of.items():
        if len(points) == most:
            lists.setdefault(tuple(points), []).append((-sum(points.values()), index))
    in_turn = itertools.zip_longest(*sorted(sorted(ranked) for ranked in lists.values()))
    return _once_each(entries[one[1]] for turn in in_turn for one in turn if one is not None)[:NEAR_SHOWN]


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
    written, or without its marks ("1325" is in "sun_13_25_00.fits"). Those that are
    gone through, the ``steps`` in their order (all, unless given), are also found by
    their number ("17"), or by when they were taken ("13:26"), if their ``times`` are
    known (in seconds, None for one without): the one nearest to it, and the others
    of that minute."""

    _MARKS = str.maketrans("", "", "_-:., ")
    _NUMBER = re.compile(r"(?:image )?#?(\d{1,6})")
    _TIME = re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d*)?))?")

    def __init__(self, paths, name_of, open_path, steps=None, times=None):
        self._paths, self._name_of, self._open = paths, name_of, open_path
        self._names = None  # (the plain name of each, once something is typed)
        self._steps, self._times = paths if steps is None else steps, times

    def pointed_at(self, query):
        """(points, Entry) of the image that ``query`` gives the number or the
        time of, None if it is neither."""
        query, count, nearest = " ".join(query.split()), len(self._steps), ""
        number, time = self._NUMBER.fullmatch(query), self._TIME.fullmatch(query)
        if number and 1 <= int(number[1]) <= count:
            at, text = int(number[1]) - 1, f"Image {int(number[1]):,} of {count:,}"
        elif time and self._times is not None:
            hours, minutes, seconds = int(time[1]), int(time[2]), float(time[3] or 0)
            asked, day = 3600 * hours + 60 * minutes + seconds, 86400
            away = [(abs((when - asked + day / 2) % day - day / 2), index)
                    for index, when in enumerate(self._times) if when is not None]
            if not away:
                return None
            far, at = min(away)
            text = self._when(at)
            nearest = f"The nearest to {query} of this folder: " if far > 60 else ""
        else:
            return None
        return 120, self._way_to(at, text, nearest)

    def _when(self, at):
        return f"{_clock(self._times[at])} UTC, image {at + 1:,} of {len(self._steps):,}"

    def _way_to(self, at, text, nearest=""):
        path = self._steps[at]
        return Entry(
            text, HERE, lambda: self._open(path), tip=nearest + self._name_of(path), path=path, lasting=False)

    def _of_that_time(self, query):
        """The images taken in the minute, or the second, that is typed."""
        time = self._TIME.fullmatch(query)
        if time and self._times is not None:
            begin = f"{int(time[1]):02}:{time[2]}" + (f":{time[3][:2]}" if time[3] else "")
            of_it = (at for at, when in enumerate(self._times) if when is not None and _clock(when).startswith(begin))
            for at in itertools.islice(of_it, FILES_SHOWN):
                yield 110, self._way_to(at, self._when(at))

    def found(self, words):
        """(points, Entry) of those that have all the ``words``."""
        pointed = self.pointed_at(" ".join(words))
        if pointed is not None:
            yield pointed
            yield from self._of_that_time(" ".join(words))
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
                    self._name_of(path), HERE, lambda path=path: self._open(path), tip=path, path=path, lasting=False)
                shown += 1
                if shown == FILES_SHOWN:
                    return


def _clock(when):
    """The time of day of ``when``, in seconds: "13:26:41"."""
    seconds = int(when % 86400)
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"


# ------------------------------------------------------------------ the finder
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


class _List(QListView):
    """What is found. The row that the mouse goes to is marked, or that its wheel brings
    under it. Not by "entered", which Qt also says of a row that comes to lie under a
    mouse at rest, as the keys move the list on or something is typed: it would then be
    marked in place of theirs, while Qt is still at that one."""

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self._pointer = QCursor.pos()

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        if event.globalPos() != self._pointer:
            self._pointer = event.globalPos()
            self._mark(event.pos())

    def wheelEvent(self, event):
        super().wheelEvent(event)
        self._mark(event.position().toPoint())

    def _mark(self, place):
        index = self.indexAt(place)
        if index.isValid():
            self.setCurrentIndex(index)


class _Row(QStyledItemDelegate):
    """Paints an entry: its name, the letters typed marked in it, and beside
    it in small type where it is, or why it cannot act; at the right its
    colormap, its state and its keys."""

    PAD = 12

    def _fonts(self, option):
        name, small = QFont(option.font), QFont(option.font)
        name.setPointSizeF(FONT_BODY)
        small.setPointSizeF(FONT_CAPTION)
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
            painter.setBrush(QColor(palette["fill_hover" if dead else "accent_soft"]))
            painter.drawRoundedRect(QRectF(option.rect), RADIUS, RADIUS)
        rect = option.rect.adjusted(self.PAD, 0, -self.PAD, 0)
        quiet = QColor(palette["text_2" if chosen else "text_3"])

        # From the right: the keys, the state, the colormap
        painter.setFont(small_font)
        for text, colour in ((entry.keys, quiet), (entry.state, QColor(palette["accent_text"]))):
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
        colour = QColor(palette["text_off" if dead else "text"])
        accent = QColor(palette["accent_text"])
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
        # (an elided one has other places)
        lit = marked(words, entry) if text == entry.text and not entry.why_not else ()
        x, start = rect.left(), 0
        for end in range(1, len(text) + 1):
            if end < len(text) and (end in lit) == (start in lit):
                continue
            run = text[start:end]
            painter.setPen(accent if start in lit else colour)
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
    painter.strokePath(path, QColor(theme_manager.palette["line"]))


class FindField(QPushButton):
    """The field "Find a command" at the end of the menu bar, with its ``key``:
    a press opens the finder. (A button: the typing is done there.) Where many
    tabs need the room beside the menus it is its lens alone (``show_brief``). The
    ``tip`` says what is found."""

    WIDE = 208
    HEIGHT = 24
    TIP = "Any command, setting, colormap, tab or image, by a few letters of its name"

    def __init__(self, text, key, parent=None, tip=TIP):
        super().__init__(parent)
        self._tip = tip
        self.setObjectName("FindField")
        self.setAccessibleName(text)
        self.setToolTip(tip)
        self.setFocusPolicy(Qt.NoFocus)  # (Ctrl+K is its key)
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE_S, 0, SPACE_XS, 0)
        row.setSpacing(SPACE_S)
        self._words = QLabel(text)
        self._words.setObjectName("FindWords")
        self._cap = QLabel(key)
        self._cap.setObjectName("Key")
        for label in (self._words, self._cap):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(IconLabel("search", ink="text_3"))
        row.addWidget(self._words, 1)
        self._cap.setFixedHeight(self.HEIGHT - 6)
        row.addWidget(self._cap, 0, Qt.AlignVCenter)
        self.setFixedSize(self.WIDE, self.HEIGHT)

    def width_for(self, brief):
        return 14 + 2 * SPACE_S if brief else self.WIDE

    def show_brief(self, brief):
        """The lens alone, or the words and the key too."""
        for label in (self._words, self._cap):
            label.setVisible(not brief)
        self.setFixedWidth(self.width_for(brief))
        self.setToolTip(f"{self._words.text()} ({self._cap.text()})\n{self._tip}" if brief else self._tip)


class _Field(QLineEdit):
    """The finder's field: the keys that move through the list go to it."""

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
        now = QApplication.focusWidget()  # (one of the links under it, perhaps)
        if event.reason() != Qt.PopupFocusReason and (now is None or not self.parentWidget().isAncestorOf(now)):
            self.left.emit()


class CommandPalette(QWidget):
    """The finder, over ``window`` until something is done or the focus goes
    elsewhere. ``entries`` is what there is to find, ``used`` the keys of
    those used lately, ``files`` a ``FolderFiles``, or another whose ``found(words)``
    gives what there is besides. ``do(entry)`` is called with the one chosen, once
    the finder is gone. ``links``: what to do where nothing is found, as (words, a
    function). ``asks``: the words in the empty field."""

    closed = pyqtSignal()

    def __init__(self, window, entries, do, used=(), files=None, links=(),
                 asks="What do you want to do? A command, a colormap, an image by its time…"):
        super().__init__(window)
        self._entries, self._do, self._used, self._files = entries, do, list(used), files
        self._before: Optional[QWidget] = window.focusWidget()  # has the keyboard again afterwards
        self.setAttribute(Qt.WA_DeleteOnClose)

        self.frame = QFrame(self)
        self.frame.setObjectName("CommandPalette")
        self.frame.setAttribute(Qt.WA_NoMousePropagation)  # (a click on its foot or margin is not one beside it)
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(SPACE_S, SPACE_S, SPACE_S, SPACE_S)
        layout.setSpacing(SPACE_S)
        self.field = _Field()
        self.field.setPlaceholderText(asks)
        self.field.setAccessibleName("What to find")
        self.field.setTextMargins(2, 0, 0, 0)  # (its words begin where those of the rows do)
        self.field.textChanged.connect(self._find)
        self.field.pressed.connect(self._key)
        self.field.left.connect(self.close)
        layout.addWidget(self.field)
        layout.addWidget(rule())

        self.list = _List()
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.model = _Found(self.list)
        self.list.setModel(self.model)
        self.list.setItemDelegate(_Row(self.list))
        self.list.clicked.connect(lambda _index: self._run())
        self.list.selectionModel().currentChanged.connect(lambda now, _before: self._say(now))
        layout.addWidget(self.list)

        # What the one marked does, or why it cannot
        foot = QHBoxLayout()
        foot.setContentsMargins(SPACE_M, 0, SPACE_M, 2)
        foot.setSpacing(SPACE_M)
        self.tip = ElidedLabel("", role="Caption", mode=Qt.ElideRight)
        foot.addWidget(self.tip, 1)
        self.links = []
        for words, open_it in links:
            link = link_button(words, lambda _on=False, open_it=open_it: self._leave_for(open_it))
            link.setAutoDefault(True)  # (Enter, once Tab has gone to it)
            foot.addWidget(link)
            self.links.append(link)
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
        before = self.frame.geometry()
        self.frame.setGeometry((window.width() - width) // 2, top, width, self.frame.sizeHint().height())
        if self.frame.geometry() != before:
            self.update()  # (its shadow, and with that all of the window under it: not with each letter)

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Resize:
            self._place()
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        """The shadow of the frame, that of a menu."""
        painter = QPainter(self)
        paint_shadow(painter, self.frame.geometry())
        painter.end()

    def mousePressEvent(self, event):
        self.close()  # (beside the frame)

    # ----------------------------------------------------------- what it finds
    def _find(self, query):
        entries = found(query, self._entries, self._used, self._files)
        near = [] if entries else nearest(query, self._entries)
        self.model.show(entries or near, _low(query).split())
        if entries:
            self.list.setCurrentIndex(self.model.index(0))
        elif near:  # (none of them is marked: Enter does not do what was not asked for)
            self.tip.setFullText("Nothing has all of these words. The nearest are above.")
        else:
            self.tip.setFullText(f"Nothing is called “{query.strip()}”.")
        self.list.scrollToTop()
        for link in self.links:
            link.setVisible(not entries)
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
        elif not self.model.rowCount():
            if key in (Qt.Key_Tab, Qt.Key_Down) and self.links:
                self.links[0].setFocus(Qt.TabFocusReason)
        else:
            last, page = self.model.rowCount() - 1, self.list.height() // self._row_height - 1
            row = self.list.currentIndex().row()
            if key in (Qt.Key_PageUp, Qt.Key_PageDown):
                row = min(max(row + (page if key == Qt.Key_PageDown else -page), 0), last)
            elif key in (Qt.Key_Down, Qt.Key_Tab):  # (round from one end to the other)
                row = (row + 1) % (last + 1)
            else:  # (-1: none was marked yet)
                row = row - 1 if row > 0 else last
            self.list.setCurrentIndex(self.model.index(row))

    def _leave_for(self, open_it):
        """One of the links, for what was typed here: once the window has the
        keyboard back."""
        typed = self.field.text().strip()
        self.close()
        QTimer.singleShot(0, lambda: open_it(typed))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:  # (on a link)
            self.close()
        else:
            super().keyPressEvent(event)

    def _run(self):
        entry = self.list.currentIndex().data(Qt.UserRole)
        if entry is None or entry.why_not:
            return
        self.close()
        # Once the window has the keyboard back, as if it was chosen there. (The
        # finder is deleted before that: nothing of it can be used then)
        QTimer.singleShot(0, lambda do=self._do: do(entry))

    def closeEvent(self, event):
        self.field.left.disconnect()  # (which closing takes the focus from)
        self.parentWidget().removeEventFilter(self)
        before, now = self._before, QApplication.focusWidget()
        if before is not None and now is not None and self.isAncestorOf(now) and not _qt_deleted(before):
            before.setFocus(Qt.OtherFocusReason)
        super().closeEvent(event)
        self.closed.emit()
