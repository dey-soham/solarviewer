"""
The start page: what a window shows before anything is open.

The whole of it: the name and what the program is for, the ways in as cards, the
files opened lately as small pictures, and a line of first helps. It has what there
is room for; the pictures go first. A pane among others, one that waits for its
image, and one with no room for a page show one thing to do instead (``Small``).
The dynamic spectrum viewer has a page too, with its own ways in and its own files.

What the files say of themselves comes from the disk: it is waited for a moment, and
what takes longer fills its place later, which is as large as before.
"""

import os
import threading
import time
from functools import partial
from typing import Callable, NamedTuple, Optional

from PyQt5.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QFontMetrics, QIcon, QImage, QPainter, QPainterPath
from PyQt5.QtWidgets import QBoxLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core.places import menu_path
from ..processing.fits_io import SPECTRUM
from .file_facts import MONTHS, day_text, facts_of, folder_text, joined
from .focus_ring import keys_in_use
from .icons import icon
from .open_image import copied_paths
from .previews import HEIGHT, WIDTH, make_preview, preview_of
from .recent_files import ask_disk, recent_images
from .styles import (
    FONT_BODY,
    FONT_CAPTION,
    RADIUS,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XL,
    SPACE_XS,
    text_font,
    theme_manager,
    themed,
)
from .widgets import ElidedLabel, as_typed, discard, elided_path, link_button

COLUMN = 720  # pixels: the page at its widest
APART = 16  # between two cards, and between two pictures
CARD_HEIGHT = 72
CARD_LEAST = 230  # with less for each of two beside each other they stand under each other
PER_ROW, ROWS = 4, 2  # pictures, at most
PICTURE_LEAST = 140  # pixels: how narrow a picture gets before there is one less in a row
SMALL_WIDTH = 360  # pixels: the page's small form, at its widest
OTHERS_SHOWN = 5  # images of the other tabs, at most
WAIT = 0.12  # s: how long the window waits for what the files say of themselves
MAKE_AFTER = 1500  # ms: the pictures that are missing are made once the window has settled


class Start(NamedTuple):
    """Something to start with: a card, or a word in the line under them."""

    icon: str  # its name in assets/icons
    text: str
    line: str  # what that is, in a few words
    run: Callable
    keys: str = ""


class Small(NamedTuple):
    """The page's small form: one thing to do, or what is going on."""

    icon: str
    heading: str
    line: str  # one sentence, or ""
    start: Optional[Start] = None  # its button
    drop: str = ""  # what can be dropped here
    others: tuple = ()  # (path, tab) of each image open elsewhere, to have here too
    called: str = "Or an image that is open"  # what these are
    more: str = ""  # what can be said besides the line, where there is room
    links: tuple = ()  # (Start) the other ways, in words under the button
    among_others: bool = False  # in a pane beside others: on the ground of a picture, as they are


class LastSession(NamedTuple):
    """A session to reopen: before the recent files."""

    path: str
    text: str
    line: str  # what it has
    when: str
    tip: str
    image: str = ""  # the path of its first image


class Recent(NamedTuple):
    """What the page says of a file opened lately."""

    name: str
    line: str
    folder: str
    picture: Optional[QImage] = None
    icon: str = "image"  # where there is no picture
    makes: str = ""  # the file to make the missing picture of
    kept: bool = False  # a session to reopen: in place of its folder stands when it was kept


def when(stamp):
    """The time ``stamp`` as a day: Today, Yesterday, or the date."""
    today = time.localtime()
    then = time.localtime(stamp)
    days = (
        time.mktime(today[:3] + (0, 0, 0) + today[6:])
        - time.mktime(then[:3] + (0, 0, 0) + then[6:])
    ) / 86400
    if days < 1:
        return "Today"
    if days < 2:
        return "Yesterday"
    day = f"{then.tm_mday} {MONTHS[then.tm_mon - 1][:3]}"
    return day if then.tm_year == today.tm_year else f"{day} {then.tm_year}"


def picture_of(path):
    """The small picture of the file ``path``, None if there is none. (Read on the
    thread that asks: a QImage may be.)"""
    kept = preview_of(path)
    picture = QImage(kept) if kept else QImage()
    return None if picture.isNull() else picture


def about_file(path):
    """The :class:`Recent` of an image or a dynamic spectrum. Reads its header."""
    facts, name = facts_of(path), os.path.basename(path)
    line = joined(facts.source, facts.date and day_text(facts.date, short=True))
    icon = "spectrum" if facts.kind == SPECTRUM else "image"
    return Recent(facts.clock or name, line, folder_text(path), picture_of(path), icon, path)


class _Icon(QWidget):
    """The icon ``name`` in the colour of the theme's ``ink``."""

    def __init__(self, name, size, ink):
        super().__init__()
        self.setFixedSize(size, size)
        self._name, self._ink = name, ink
        themed(self, self._follow)

    def _follow(self, _palette):
        self._icon = icon(self._name, self.width(), self._ink)
        self.update()

    def paintEvent(self, event):
        self._icon.paint(QPainter(self), self.rect())


class Picture(QWidget):
    """The small picture of a file, its corners round; the icon ``name`` as long as
    there is none."""

    ICON = 24

    def __init__(self, image, name):
        super().__init__()
        self._name = name
        self.show_image(image)
        themed(self, self._follow)

    def show_image(self, image, name=""):
        """Show ``image``, or without one the icon (another one than before: ``name``)."""
        self.image = image
        if name not in ("", self._name):
            self._name = name
            self._follow(theme_manager.palette)
        self.update()

    def _follow(self, palette):
        self._icon = icon(self._name, self.ICON, "text_3")
        self._ground = QColor(palette["surface"])
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
        painter.fillPath(shape, self._ground)
        if self.image is None:
            place = QRect(0, 0, self.ICON, self.ICON)
            place.moveCenter(self.rect().center())
            self._icon.paint(painter, place, mode=QIcon.Normal if self.isEnabled() else QIcon.Disabled)
        else:
            painter.setClipPath(shape)
            painter.drawImage(self.rect(), self.image)
        painter.end()


class _Way(QPushButton):
    """A way in: a button with a name, and under it a line (and one more)."""

    def __init__(self, role, run, name, *lines):
        super().__init__()
        self.setObjectName(role)
        self.setAutoDefault(False)
        self.run = run
        self.clicked.connect(lambda: self.run())
        self.name = ElidedLabel(name, "Strong", Qt.ElideRight)
        self.lines = [ElidedLabel(line, "Caption", Qt.ElideRight) for line in lines]
        self.line = self.lines[0]
        # (their heights are asked for before the style sheet has given them their fonts)
        self.name.setFixedHeight(QFontMetrics(text_font(FONT_BODY, "medium")).height())
        for label in self.lines:
            label.setFixedHeight(QFontMetrics(text_font(FONT_CAPTION)).height())

    def words(self):
        """Its name over its lines."""
        words = QVBoxLayout()
        words.setSpacing(1)
        for label in (self.name, *self.lines):
            words.addWidget(label)
        return words

    def tell(self, tip, accessible_name):
        self.setAccessibleName(accessible_name)
        self.setToolTip(as_typed(tip))
        for part in self.findChildren(QWidget):  # (a click on them is one on the button)
            part.setAttribute(Qt.WA_TransparentForMouseEvents)


class _Card(_Way):
    """One of the ways in: its icon, name and line; its keys at the end."""

    def __init__(self, start):
        super().__init__("StartCard", start.run, start.text, start.line)
        self.setFixedHeight(CARD_HEIGHT)
        line = QHBoxLayout(self)
        line.setContentsMargins(SPACE_L, 0, SPACE_L, 0)
        line.setSpacing(SPACE_M)
        line.addWidget(_Icon(start.icon, 20, "accent_text"))
        words = self.words()
        line.addLayout(words, 1)
        self.keys = QLabel(start.keys)
        self.keys.setObjectName("Caption")
        if start.keys:
            words.removeWidget(self.name)
            top = QHBoxLayout()
            top.setSpacing(SPACE_S)
            top.addWidget(self.name, 1)
            top.addWidget(self.keys)
            words.insertLayout(0, top)
        words.insertStretch(0)
        words.addStretch()
        self.say(start)

    def say(self, start):
        """Say what the way in is now."""
        self.run = start.run
        self.line.setFullText(start.line)
        self.tell(f"{start.line} ({start.keys})" if start.keys else start.line, f"{start.text} {start.line}")


class _Tile(_Way):
    """A file opened lately, or a session: its picture, and under it when, at which
    frequency, and where it is. ``GROUND`` is what shows round it under the pointer."""

    GROUND = SPACE_S

    def __init__(self, run, about, tip, accessible_name):
        super().__init__("RecentTile", run, about.name, about.line, about.folder)
        self._line, self._room = about.line, None
        self._place = about.folder, "path"
        self.picture = Picture(about.picture, about.icon)
        column = QVBoxLayout(self)
        column.setContentsMargins(self.GROUND, self.GROUND, self.GROUND, self.GROUND)
        column.setSpacing(SPACE_S)
        column.addWidget(self.picture)
        column.addLayout(self.words())
        self.tell(tip, accessible_name)

    def say(self, about):
        """Say of the file what is known of it now."""
        self.name.setFullText(about.name)
        self._line = about.line
        self.say_place(about.folder)
        self.picture.show_image(about.picture, about.icon)

    def say_place(self, place, mode="path"):
        """What its last line says, shortened as ``mode`` says: where the file is, or
        its name, which tells it from another."""
        self._place = place, mode
        self._write_lines()

    def _write_lines(self):
        """Where one line has no room for the frequencies and the day, the day is in
        place of the folder (which the tooltip has)."""
        line, (place, mode) = self._line, self._place
        first, _, day = line.partition(" · ")
        long = QFontMetrics(text_font(FONT_CAPTION)).horizontalAdvance(line) + 2
        if day and mode == "path" and self._room is not None and long > self._room:
            line, place, mode = first, day, Qt.ElideRight
        self.line.setFullText(line)
        self.lines[1].setMode(mode)
        self.lines[1].setFullText(place)

    def height_for(self, width):
        """How high it is, ``width`` pixels wide."""
        self._room = width - 2 * self.GROUND
        self._write_lines()
        self.picture.setFixedHeight(round(self._room * HEIGHT / WIDTH))
        self.layout().invalidate()
        return self.layout().sizeHint().height()


class _Rows(QWidget):
    """Widgets in a grid: ``rows`` has all of them, also those there is no room for."""

    def __init__(self):
        super().__init__()
        self.rows = []

    def show_rows(self, rows):
        """Have ``rows`` from now on; those it had and has still are left as they
        are, with the keys if they had them."""
        for row in self.rows:
            if row not in rows:
                discard(row)
        for row in rows:
            if row not in self.rows:
                row.setParent(self)
        self.rows = rows

    def lay_out(self, width, height, per_row, apart, most):
        """Place the first ``most``, ``per_row`` beside each other and ``height`` high,
        in ``width`` pixels."""
        wide = (width - (per_row - 1) * apart) // per_row
        shown = self.rows[:most]
        for index, row in enumerate(self.rows):
            down, across = divmod(index, per_row)
            row.setGeometry(across * (wide + apart), down * (height + apart), wide, height)
            row.setVisible(index < len(shown))
        lines = -(-len(shown) // per_row)
        self.setFixedHeight(max(0, lines * (height + apart) - apart))


class _Told(QObject):
    """Brings what a thread learned of a file to the page."""

    about = pyqtSignal(str, object)

    def tell(self, path, about):
        try:
            self.about.emit(path, about)
        except RuntimeError:
            pass  # (the page has gone meanwhile)


class EmptyCanvas(QWidget):
    """The page. ``pathRequested(path)`` asks to open that path,
    ``sessionRequested(path)`` to reopen the session kept there,
    ``allRecentRequested`` for the whole list of recent files.

    What it shows is asked for each time it appears: ``starts()`` gives the cards
    (Start), ``helps()`` the words under them, ``recent()`` the paths of the recent
    files, ``about(path)``, on a thread, what is said of one (Recent),
    ``sessions()`` the sessions to reopen (LastSession), and ``small()`` what it has
    in place of all that, or None (Small). ``drop`` says what can be dropped."""

    pathRequested = pyqtSignal(str)
    sessionRequested = pyqtSignal(str)
    allRecentRequested = pyqtSignal()

    def __init__(
        self,
        starts,
        drop,
        title="",
        sentence="",
        recent=recent_images,
        about=about_file,
        sessions=lambda: (),
        helps=lambda: (),
        small=lambda: None,
        parent=None,
    ):
        super().__init__(parent)
        self._starts, self._recent, self._sessions, self._helps = starts, recent, sessions, helps
        self._about, self._small, self._drop = about, small, drop
        self._stale, self._tiles, self._one, self._pressed = True, {}, None, None
        self._told = _Told(self)
        self._told.about.connect(self._heard)
        self.setAcceptDrops(False)  # drops fall through to the window

        # Each part has the room over it for its own, so that it goes with it
        self._page = QWidget(self)
        column = QVBoxLayout(self._page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self._head = self._part(column)
        self._head.layout().setSpacing(SPACE_XS)
        name = QLabel(title)
        name.setObjectName("Title")
        self._sentence = QLabel(sentence)
        self._sentence.setObjectName("Label")
        self._sentence.setWordWrap(True)
        self._sentence.setMaximumWidth(520)  # (a line of 75 characters, to read)
        self._head.layout().addWidget(name)
        self._head.layout().addWidget(self._sentence)

        ways = self._part(column, SPACE_XL)
        self.start = _Rows()
        ways.layout().addWidget(self.start)

        self._lately = self._part(column, SPACE_XL, _Tile.GROUND)
        heading = QHBoxLayout()
        heading.setContentsMargins(_Tile.GROUND, 0, _Tile.GROUND - 5, 0)  # (a link's words end 5 before it does)
        word = QLabel("Recent")
        word.setObjectName("Heading")
        heading.addWidget(word)
        heading.addStretch()
        self.all_button = link_button("All recent files", self.allRecentRequested)
        self.all_button.setToolTip(f"The whole list, as in {menu_path('recent files')}")
        heading.addWidget(self.all_button)
        self._lately.layout().addLayout(heading)
        self._lately.layout().addSpacing(SPACE_XS)  # (for the ring round a picture)
        self.recent = _Rows()
        self._lately.layout().addWidget(self.recent)

        self._help = self._part(column, SPACE_XL, 0)
        self._help_line = QHBoxLayout()
        self._help_line.setSpacing(SPACE_XS)
        self._help.layout().addLayout(self._help_line)
        self._help_line.addStretch()
        self.help_buttons = []

        self._drop_note = self._part(column, SPACE_M)
        note = QHBoxLayout()
        note.setSpacing(SPACE_XS)
        hint = QLabel(drop)
        hint.setObjectName("Caption")
        note.addWidget(hint)
        self.paste_button = link_button("Paste a path", self.paste_path)
        self.paste_button.setToolTip("Open the path on the clipboard, or the file copied in a file manager (Ctrl+V)")
        note.addWidget(self.paste_button)
        note.addStretch()
        self._drop_note.layout().addLayout(note)

        self._parts = self._head, ways, self._lately, self._help, self._drop_note

        self._little = SmallForm(self)
        self._little.pathRequested.connect(self.pathRequested)
        self._making = QTimer(self)
        self._making.setSingleShot(True)
        self._making.setInterval(MAKE_AFTER)
        self._making.timeout.connect(self._make_pictures)

    @staticmethod
    def _part(column, above=0, sides=SPACE_L):
        """A part of the page, ``above`` pixels under the one before it."""
        part = QWidget()
        layout = QVBoxLayout(part)
        layout.setContentsMargins(sides, above, sides, 0)
        layout.setSpacing(0)
        column.addWidget(part)
        return part

    # ------------------------------------------------------------- what it shows
    def refresh(self):
        """What there is to start with has changed: shown as it is now, at
        once or when the page is next seen."""
        self._stale = True
        if self.isVisible():
            self._fill()

    def showEvent(self, event):
        super().showEvent(event)
        if self._stale:
            self._fill()
        else:
            QTimer.singleShot(0, self._take_keys)

    def _fill(self):
        self._stale, had_keys = False, self._has_keys()
        self._one = self._small()
        starts = self._starts()
        cards = {card.name.fullText(): card for card in self.start.rows}
        for start in () if self._one else starts:
            if start.text in cards:
                cards[start.text].say(start)
            else:
                cards[start.text] = _Card(start)
        self.start.show_rows([] if self._one else [cards[start.text] for start in starts])
        self._little.offer(self._one or self._least(starts))
        self._show_helps(() if self._one else self._helps())
        self._show_recent(() if self._one else (*self._sessions(), *self._recent()))
        QTimer.singleShot(0, self._take_keys)  # (what had them may be gone)
        # Tab goes through them as they are read, though some are new
        for ways in (self._page_ways(), self._little.ways()):
            for before, after in zip(ways, ways[1:]):
                self.setTabOrder(before, after)
            for way in ways:
                way.removeEventFilter(self)  # (once each: some stay)
                way.installEventFilter(self)
        self._fit()
        if had_keys:
            self._keep_keys()

    def _least(self, starts):
        """The one thing to do where there is no room for more."""
        first = starts[0]
        return Small(first.icon, "Nothing is open yet", "", first._replace(icon=""), self._drop)

    def _show_helps(self, helps):
        had = {button.text(): button for button in self.help_buttons}
        self.help_buttons = []
        for index, help_ in enumerate(helps):
            button = had.pop(help_.text, None)
            if button is None:
                button = QPushButton(help_.text)
                button.setObjectName("GhostButton")
                button.setAutoDefault(False)
                button.setToolTip(help_.line)
                button.clicked.connect(lambda _=False, run=help_.run: run())
            self._help_line.insertWidget(index, button)
            button.show()  # (Qt would with the next event: as yet it would have no height)
            self.help_buttons.append(button)
        for button in had.values():
            discard(button)

    def _show_recent(self, shown):
        """A picture for each of ``shown``: sessions, then the paths of files."""
        shown = shown[: PER_ROW * ROWS]
        paths = [one.path if isinstance(one, LastSession) else one for one in shown]
        files = [path for path, one in zip(paths, shown) if not isinstance(one, LastSession)]
        abouts = ask_disk(self._about, files, self._told.tell, WAIT)
        images = [one.image for one in shown if isinstance(one, LastSession) and one.image]
        pictures = ask_disk(picture_of, images, None, WAIT)
        had, self._tiles = self._tiles, {}
        for path, one in zip(paths, shown):
            tile, before = had.get(path, (None, None))
            if isinstance(one, LastSession):
                about = Recent(one.text, one.line, one.when, pictures.get(one.image), "history", one.image, kept=True)
                run, tip, name = partial(self.sessionRequested.emit, path), one.tip, one.text
            else:
                # (as long as the disk is asked: what is known without it)
                about = abouts.get(path) or before or Recent(os.path.basename(path), "", folder_text(path))
                run, tip, name = partial(self.pathRequested.emit, path), path, f"Open {path}"
            if tile is None:
                tile = _Tile(run, about, tip, name)
            else:
                tile.say(about)
                tile.tell(tip, name)
            self._tiles[path] = tile, about
        self._tell_apart()
        self.recent.show_rows([tile for tile, _ in self._tiles.values()])
        if any(about.picture is None and about.makes for _, about in self._tiles.values()):
            self._making.start()

    def _heard(self, path, about):
        """What is known now of the file ``path``, or of the image of a session."""
        for shown, (tile, before) in list(self._tiles.items()):
            if isinstance(about, QImage):  # (its picture, which was made)
                if before.makes != path:
                    continue
                now = before._replace(picture=about)
            elif shown == path:
                now = about
            else:
                continue
            self._tiles[shown] = tile, now
            tile.say(now)
            if now.picture is None and now.makes:
                self._making.start()
        self._tell_apart()

    def _tell_apart(self):
        """Files that say the same of themselves have their names in place of their
        folder."""
        said = [about[:3] for _, about in self._tiles.values()]
        for path, (tile, about) in self._tiles.items():
            if about.kept:
                tile.say_place(about.folder, Qt.ElideRight)
            elif said.count(about[:3]) > 1:
                tile.say_place(os.path.basename(path), Qt.ElideMiddle)
            else:
                tile.say_place(about.folder)

    def _make_pictures(self):
        """Make the pictures that are missing (of files opened by another version, or
        changed since), one after the other, on a thread."""
        if not self.isVisible():
            return
        wanted = [about.makes for _, about in self._tiles.values() if about.picture is None and about.makes]
        wanted = [path for path in dict.fromkeys(wanted) if path not in _tried]
        _tried.update(wanted)

        def make():
            for path in wanted:
                picture = picture_of(path) if make_preview(path) else None
                if picture is not None:
                    self._told.tell(path, picture)

        if wanted:
            threading.Thread(target=make, name="previews", daemon=True).start()

    # -------------------------------------------------------------- its keys
    def _page_ways(self):
        return [*self.start.rows, self.all_button, *self.recent.rows, *self.help_buttons, self.paste_button]

    def _ways(self):
        """All that can be pressed now, as it is read."""
        return [way for way in (*self._page_ways(), *self._little.ways()) if way.isVisible()]

    def _has_keys(self):
        has = self.window().focusWidget()
        return has is not None and self.isAncestorOf(has)

    def _keep_keys(self):
        """What had the keys is no longer in sight, and Qt gave them to whatever in the
        window came next: the first thing on the page has them now."""
        ways = self._ways()
        if ways and not self._has_keys():
            ways[0].setFocus(Qt.TabFocusReason if keys_in_use() else Qt.OtherFocusReason)

    def _take_keys(self):
        """The page has the keys if nothing else in sight has them: the arrows go
        through it. (No ring yet: nobody has used a key. Behind another window,
        as that of a long read, it has them once that is gone.)"""
        ways, has = self._ways(), self.window().focusWidget()
        if self.isVisible() and ways and (has is None or not has.isVisible()):
            ways[0].setFocus(Qt.OtherFocusReason)

    def open_menu(self, menu):
        """Show ``menu`` under what was pressed for it."""
        way = self._pressed
        menu.exec_(QCursor.pos() if way is None else way.mapToGlobal(QPoint(0, way.height() + SPACE_XS)))

    def eventFilter(self, way, event):
        """What is pressed is noted, for a menu to open there. The arrows go to
        what lies in their direction."""
        if event.type() in (QEvent.MouseButtonPress, QEvent.KeyPress):
            self._pressed = way
        if event.type() == QEvent.KeyPress and event.key() in _ARROWS and not event.modifiers() & ~Qt.KeypadModifier:
            goes_to = _in_direction(self, way, self._ways(), event.key())
            if goes_to is not None:
                # (as Tab would have come to it, for the ring: ui/focus_ring.py)
                self.window().setAttribute(Qt.WA_KeyboardFocusChange)
                goes_to.setFocus(Qt.TabFocusReason)
            return True
        return super().eventFilter(way, event)

    def paste_path(self):
        """Open what is on the clipboard: files copied in a file manager, or
        a path as text; the first of several. The status bar says if there
        is nothing to open."""
        paths = copied_paths()
        if paths and os.path.exists(paths[0]):
            self.pathRequested.emit(os.path.abspath(paths[0]))
            return
        window = self.window()
        if hasattr(window, "statusBar"):
            window.statusBar().showMessage(
                f"No such file or folder: {paths[0][:200]}" if paths else "There is no path on the clipboard"
            )

    # ------------------------------------------------------------ its layout
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._stale and bool(self._small()) != bool(self._one):
            self._fill()  # (others have come beside it, or gone)
        else:
            self._fit()

    def _fit(self):
        """Show as much as there is room for: the pictures in two lines or in one,
        what else there is without them, or one thing to do."""
        if self._stale:
            return  # (it is not in sight)
        margin, had_keys = SPACE_S, self._has_keys()
        width = min(COLUMN, self.width() - 2 * (SPACE_L + margin))
        whole = not self._one and width >= CARD_LEAST and self._fit_page(width, self.height() - 2 * margin)
        self._page.setVisible(whole)
        self._little.setVisible(not whole)
        if not whole:
            self._little.fit(self.size())
        if had_keys:
            self._keep_keys()

    def _fit_page(self, width, height):
        """Lay the page out ``width`` pixels wide. Returns whether that is no higher
        than ``height``."""
        page = self._page
        beside = 2 if width >= 2 * CARD_LEAST + APART and len(self.start.rows) > 1 else 1
        self.start.lay_out(width, CARD_HEIGHT, beside, APART, len(self.start.rows))
        page.setFixedWidth(width + 2 * SPACE_L)
        self._sentence.setFixedHeight(self._sentence.heightForWidth(min(width, self._sentence.maximumWidth())))
        self._help.layout().setContentsMargins(SPACE_L - 10, SPACE_XL, 0, 0)  # (their words begin where the cards do)
        tiles = len(self.recent.rows)
        across = max(1, min(PER_ROW, (width + APART) // (PICTURE_LEAST + APART)))
        for rows, helps, drop in ((2, True, True), (1, True, True), (0, True, True), (0, False, True), (0, False, False)):
            if rows and (not tiles or rows > 1 and tiles <= across):
                continue
            if rows:
                wide = (width + APART) // across
                high = max(tile.height_for(wide) for tile in self.recent.rows)
                self.recent.lay_out(wide * across, high, across, 0, rows * across)
            self._lately.setVisible(bool(rows))
            self._help.setVisible(helps and bool(self.help_buttons))
            self._drop_note.setVisible(drop)
            for part in (*self._parts, page):  # (from the inside: Qt does it with the next event)
                part.layout().invalidate()
                part.layout().activate()
            if page.sizeHint().height() <= height:
                break
        else:
            return False
        page.resize(page.width(), page.sizeHint().height())
        page.move((self.width() - page.width()) // 2, (self.height() - page.height()) * 9 // 20)
        return True

    def paintEvent(self, event):
        ground = "canvas" if self._one and self._one.among_others else "window"
        QPainter(self).fillRect(self.rect(), QColor(theme_manager.palette[ground]))

    def sizeHint(self):
        return QSize(860, 480)

    def minimumSizeHint(self):
        return QSize(160, 100)  # (it shows what there is room for)


_tried = set()  # the images whose picture was made, or could not be
_ARROWS = (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down)


def _in_direction(page, way, ways, key):
    """Which of ``ways`` lies next to ``way`` in the direction of the arrow ``key``:
    in its line, or in the nearest line over or under it. None if none does."""
    places = {other: QRect(other.mapTo(page, other.rect().topLeft()), other.size()) for other in ways}
    here = places.pop(way, None)
    if here is None:
        return None
    if key in (Qt.Key_Left, Qt.Key_Right):
        side = 1 if key == Qt.Key_Right else -1
        level = [
            (side * (place.center().x() - here.center().x()), other)
            for other, place in places.items()
            if place.top() <= here.bottom() and here.top() <= place.bottom()
        ]
        level = [(away, other) for away, other in level if away > 0]
        return min(level, key=lambda one: one[0])[1] if level else None
    if key == Qt.Key_Down:
        beyond = {other: place.top() - here.bottom() for other, place in places.items() if place.top() > here.bottom()}
    else:
        beyond = {other: here.top() - place.bottom() for other, place in places.items() if place.bottom() < here.top()}
    if not beyond:
        return None
    nearest = min(beyond.values())
    line = [other for other, away in beyond.items() if away <= nearest + SPACE_M]
    # (the one over or under it: of a wide one over several, the first)
    return min(line, key=lambda other: abs(places[other].left() - here.left()))


class SmallForm(QWidget):
    """The page's small form (``Small``), in the middle of its parent.
    ``pathRequested(path)`` asks to open one of the images that are open elsewhere."""

    pathRequested = pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.others = []
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._parts = QWidget()
        self._layout.addWidget(self._parts)
        self.button, self.links = None, []

    def offer(self, small):
        """Show ``small`` from now on."""
        discard(self._parts)
        self._parts = QWidget()
        self._layout.addWidget(self._parts)
        column = QVBoxLayout(self._parts)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self._icon = QWidget()
        above = QVBoxLayout(self._icon)
        above.setContentsMargins(0, 0, 0, SPACE_M)
        above.addWidget(_Icon(small.icon, 32, "text_3"), 0, Qt.AlignHCenter)
        column.addWidget(self._icon)
        self._head = QWidget()
        head = QVBoxLayout(self._head)
        head.setContentsMargins(0, 0, 0, SPACE_L)
        head.setSpacing(SPACE_XS)
        name = ElidedLabel(small.heading, "Heading")
        name.setAlignment(Qt.AlignHCenter)
        head.addWidget(name)
        line = QLabel()
        line.setTextFormat(Qt.PlainText)
        line.setObjectName("Label")
        line.setAlignment(Qt.AlignHCenter)
        line.setWordWrap(True)
        line.setText(small.line)
        head.addWidget(line)
        line.setVisible(bool(small.line))  # (once it is in there: alone it would be a window)
        column.addWidget(self._head)
        self.button, self.links = None, []
        if small.start is not None:
            self.button = QPushButton(small.start.text)
            self.button.setObjectName("LargeButton")
            self.button.setAutoDefault(False)
            self.button.setToolTip(as_typed(joined(small.start.line, small.start.keys)))
            self.button.clicked.connect(lambda: small.start.run())
            column.addWidget(self.button, 0, Qt.AlignHCenter)
        self._links = QWidget()
        beside = QBoxLayout(QBoxLayout.LeftToRight, self._links)
        beside.setContentsMargins(0, SPACE_S, 0, 0)
        beside.addStretch()
        for way in small.links:
            link = link_button(way.text, lambda _=False, run=way.run: run())
            link.setAutoDefault(False)
            link.setToolTip(as_typed(joined(way.line, way.keys)))
            beside.addWidget(link, 0, Qt.AlignHCenter)
            self.links.append(link)
        beside.addStretch()
        column.addWidget(self._links)
        self._note = QLabel(small.drop[:1].upper() + small.drop[1:])
        self._note.setObjectName("Caption")
        self._note.setAlignment(Qt.AlignHCenter)
        self._note.setContentsMargins(0, SPACE_S, 0, 0)
        column.addWidget(self._note)
        self._open = QWidget()
        lines = QVBoxLayout(self._open)
        lines.setContentsMargins(0, SPACE_XL, 0, 0)
        lines.setSpacing(0)
        word = QLabel(small.called)
        word.setObjectName("Caption")
        word.setAlignment(Qt.AlignHCenter)
        word.setContentsMargins(0, 0, 0, SPACE_XS)
        lines.addWidget(word)
        self.others, self._called = [], [tab for _path, tab in small.others[:OTHERS_SHOWN]]
        for path, tab in small.others[:OTHERS_SHOWN]:
            row = QPushButton(tab.replace("&", "&&"))
            row.setObjectName("OtherImage")
            row.setAutoDefault(False)
            row.setToolTip(as_typed(path))
            row.clicked.connect(lambda _=False, p=path: self.pathRequested.emit(p))
            lines.addWidget(row)
            self.others.append(row)
        column.addWidget(self._open)
        for part, there in ((self._open, self.others), (self._links, self.links), (self._note, small.drop)):
            part.setVisible(bool(there))
        # What gives way where there is no room for all, one after the other
        self._gives_way = [show for there, show in (
            (self.others, self._open.setVisible),
            (True, self._icon.setVisible),
            (small.more, lambda more: line.setText(f"{small.line} {small.more}" if more else small.line)),
            (self.links, self._links.setVisible),
            (small.start, self._head.setVisible),
            (small.drop, self._note.setVisible),
        ) if there]
        self._parts.show()

    def ways(self):
        return [way for way in (self.button, *self.links, *self.others) if way is not None]

    def fit(self, size, above=0):
        """Show what there is room for in ``size``, but for ``above`` pixels at the top:
        the button, whatever that is."""
        width = max(1, min(SMALL_WIDTH, size.width() - 2 * SPACE_L))
        self.setFixedWidth(width)
        for row, name in zip(self.others, self._called):
            row.ensurePolished()  # (the font is the stylesheet's)
            metrics, room = row.fontMetrics(), width - 2 * SPACE_S
            path = name.startswith(("/", "~"))
            name = elided_path(metrics, name, room) if path else metrics.elidedText(name, Qt.ElideMiddle, room)
            row.setText(name.replace("&", "&&"))
        for link in self.links:
            link.ensurePolished()
        beside = self._links.layout()  # (the links: or under each other, where they are too long for it)
        fits = sum(link.sizeHint().width() + SPACE_S for link in self.links) - SPACE_S <= width
        beside.setDirection(QBoxLayout.LeftToRight if fits else QBoxLayout.TopToBottom)
        beside.setSpacing(SPACE_S if fits else 0)
        for gone in range(len(self._gives_way) + 1):
            for place, show in enumerate(self._gives_way):
                show(place >= gone)
            for layout in (
                self._icon.layout(), self._head.layout(), self._links.layout(), self._open.layout(),
                self._parts.layout(), self._layout,
            ):
                layout.invalidate()
                layout.activate()
            height = self._layout.heightForWidth(width) if self._layout.hasHeightForWidth() else self.sizeHint().height()
            if height <= size.height() - above - 2 * SPACE_S:
                break
        down = above + max(0, (size.height() - above - height) * 9 // 20)
        self.setGeometry((size.width() - width) // 2, down, width, height)
