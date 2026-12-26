"""
The welcome page: what the canvas shows before an image is loaded.

At the left what one can start with, a row to click for each; at the right
what was open last and the files opened lately, each with a small picture of
it (ui/previews.py). The dynamic spectrum viewer shows one too, with its own
rows and its own recent files.
"""

import os
import time
from typing import Callable, NamedTuple

from PyQt5.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from .icons import launcher_icon
from .open_image import path_from_text
from .previews import preview_of
from .recent_files import ask_disk, recent_images
from .styles import RADIUS, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, theme_manager, themed
from .widgets import ElidedLabel, as_typed, kicker, link_button

RECENT_SHOWN = 10  # rows at most: as many as there is room for
# The width the recent files take, and the least they need: with less (in a
# pane of a compare page) there are the starts alone
RECENT_WIDTH, RECENT_LEAST = 520, 260


class Start(NamedTuple):
    """Something to start with: a row at the left."""

    icon: str  # its SVG icon in assets/
    text: str
    line: str  # what that is, in a few words
    run: Callable
    keys: str = ""
    accent: bool = False  # it is what the page waits for


class LastSession(NamedTuple):
    """A session to reopen: a row before the recent files."""

    path: str
    text: str
    line: str  # what it has
    when: str
    tip: str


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
    if then.tm_year == today.tm_year:
        return time.strftime("%b %d", then).replace(" 0", " ")
    return time.strftime("%b %d, %Y", then).replace(" 0", " ")


def _facts(path):
    """What a recent file's row says of it that is on the disk: when it was
    last changed, and the picture of it, if there is one."""
    try:
        changed = when(os.path.getmtime(path))
    except OSError:
        changed = ""
    return changed, preview_of(path)


def _folder_of(path):
    """The folder ``path`` is in, shorter where it is in the user's own."""
    folder, home = os.path.dirname(path), os.path.expanduser("~")
    return "~" + folder[len(home):] if folder == home or folder.startswith(home + os.sep) else folder


class _Tile(QWidget):
    """The square at the left of a row: the ``icon``, or the ``picture`` of
    the file."""

    SIDE, ICON = 40, 18

    def __init__(self, icon, picture=None, accent=False):
        super().__init__()
        self.setFixedSize(self.SIDE, self.SIDE)
        self._name, self._accent = icon, accent
        self._picture = QPixmap(picture) if picture else QPixmap()
        themed(self, self._follow)

    def _follow(self, palette):
        self._icon = launcher_icon(self._name, self.ICON)
        self._ground = QColor(palette["highlight_soft" if self._accent else "surface"])
        self._edge = QColor(palette["border"])
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        square = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        shape = QPainterPath()
        shape.addRoundedRect(square, RADIUS, RADIUS)
        painter.fillPath(shape, self._ground)
        if self._picture.isNull():
            gap = (self.SIDE - self.ICON) // 2
            self._icon.paint(painter, self.rect().adjusted(gap, gap, -gap, -gap))
        else:
            painter.save()
            painter.setClipPath(shape)
            painter.drawPixmap(self.rect(), self._picture)
            painter.restore()
        if not self._accent:
            painter.setPen(QPen(self._edge, 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(shape)


class _Row(QFrame):
    """A row to click, or to choose with the keyboard: a ``tile``, a name, and
    under it a line; ``aside`` at the right end of the ``first`` of the two or
    of the second."""

    clicked = pyqtSignal()
    BESIDE = SPACE_S + SPACE_M  # its margins

    def __init__(self, role, tile, name, line, aside="", first=False, name_role=None, line_mode=Qt.ElideRight):
        super().__init__()
        self.setObjectName(role)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE_S, 6, SPACE_M, 6)
        layout.setSpacing(SPACE_M)
        self.tile, self._aside_first = tile, first
        layout.addWidget(tile)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addStretch()
        self.aside = QLabel(aside)
        self.aside.setObjectName("Meta")
        self.name = ElidedLabel(name, role=name_role)
        self.line = ElidedLabel(line, role="Meta", mode=line_mode)
        for label, with_aside in ((self.name, first), (self.line, not first)):
            row = QHBoxLayout()
            row.setSpacing(SPACE_M)
            row.addWidget(label, 1)
            if with_aside:
                row.addWidget(self.aside)
            words.addLayout(row)
        words.addStretch()
        layout.addLayout(words, 1)

    def natural_width(self, tile=True, aside=True):
        """The width in which nothing is shortened: with its square, and what
        is said at its right end, or without. (Its labels give way, so that
        the layout does not know.)"""
        for label in (self.name, self.line, self.aside):
            label.ensurePolished()  # (a row just made does not have its fonts yet)
        widths = {label: label.sizeHint().width() for label in (self.name, self.line)}
        if aside and self.aside.text():
            widths[self.name if self._aside_first else self.line] += SPACE_M + self.aside.sizeHint().width()
        return self.BESIDE + (_Tile.SIDE + SPACE_M) * tile + max(widths.values())

    def name_room(self, width):
        """How wide the name can be in a row ``width`` wide."""
        return width - self.BESIDE - _Tile.SIDE - SPACE_M

    def tell(self, tip, accessible_name):
        self.setAccessibleName(accessible_name)
        for widget in (self, self.name, self.line):
            widget.setToolTip(as_typed(tip))

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.clicked.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
        elif event.key() in (Qt.Key_Up, Qt.Key_Down):
            self.focusNextPrevChild(event.key() == Qt.Key_Down)
        else:
            super().keyPressEvent(event)


class _Column(QWidget):
    """A heading, ``aside`` at the end of its line, over rows, as many of them
    as there is room for, and under them, if there is room for all, ``foot``."""

    HEADING, ROW = 32, _Tile.SIDE + 2 * 6 + 2

    def __init__(self, heading, aside=None, foot=None):
        super().__init__()
        self.rows, self._foot = [], foot
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(2)
        top = QWidget()
        top.setFixedHeight(self.HEADING)  # (so that the two columns' are level)
        line = QHBoxLayout(top)
        line.setContentsMargins(SPACE_S, 0, SPACE_XS, 0)
        line.addWidget(kicker(heading))
        line.addStretch()
        if aside is not None:
            line.addWidget(aside)
        self._layout.addWidget(top)
        if foot is not None:
            self._layout.addWidget(foot)

    def show_rows(self, rows):
        for row in self.rows:
            row.setParent(None)  # gone at once, not at the next event loop turn
            row.deleteLater()
        self.rows = rows
        for index, row in enumerate(rows, 1):
            self._layout.insertWidget(index, row)

    def fit(self, width, height):
        """Show the rows there is room for in ``height`` pixels, one at least,
        ``width`` wide."""
        self.setFixedWidth(width)
        self._tell_apart(width)
        room = max(1, (height - self.HEADING) // self.ROW)
        for index, row in enumerate(self.rows):
            row.setVisible(index < room)
        if self._foot is not None:
            taken = self.HEADING + len(self.rows) * self.ROW
            self._foot.setVisible(
                height - taken >= self._foot.sizeHint().height() and width >= self._foot.sizeHint().width()
            )

    def _tell_apart(self, width):
        """Shorten the names that are too long in the middle; or, where that
        makes the same of several (the images of one observation differ by
        their times), where it does not."""
        names = {row.name.fullText() for row in self.rows}
        for mode in (Qt.ElideMiddle, Qt.ElideLeft, Qt.ElideRight, Qt.ElideMiddle):
            shown = {row.name.elided(mode, row.name_room(width)) for row in self.rows}
            if len(shown) == len(names):
                break
        for row in self.rows:
            row.name.setMode(mode)


class EmptyCanvas(QWidget):
    """The canvas's empty state. ``pathRequested(path)`` asks to open that
    path, ``sessionRequested(path)`` to reopen the session kept there,
    ``allRecentRequested`` for the whole list of recent files.

    What it shows is asked for each time it appears: ``starts()`` gives the
    rows at the left (Start), ``recent()`` the paths of the recent files and
    ``sessions()`` the sessions to reopen (LastSession). ``icon_of(path)`` is
    the icon of a recent file there is no picture of; ``drop`` says what can
    be dropped."""

    pathRequested = pyqtSignal(str)
    sessionRequested = pyqtSignal(str)
    allRecentRequested = pyqtSignal()

    def __init__(
        self,
        starts,
        drop,
        recent=recent_images,
        sessions=lambda: (),
        icon_of=lambda path: "start_image.svg",
        parent=None,
    ):
        super().__init__(parent)
        self._starts, self._recent, self._sessions = starts, recent, sessions
        self._icon_of = icon_of
        self._stale = True
        self.setAcceptDrops(False)  # drops fall through to the window

        # Under the starts: that files can be dropped, or their paths pasted
        drop_note = QWidget()
        note = QHBoxLayout(drop_note)
        note.setContentsMargins(SPACE_S, SPACE_XS, SPACE_XS, 0)
        note.setSpacing(SPACE_XS)
        hint = QLabel(drop)
        hint.setObjectName("Hint")
        note.addWidget(hint)
        note.addStretch()
        self.paste_button = link_button("Paste path", self._paste_path)
        self.paste_button.setToolTip("Open the path on the clipboard, or the file copied in a file manager")
        note.addWidget(self.paste_button)
        self.start = _Column("Start", foot=drop_note)
        self.all_button = link_button("All recent files →", self.allRecentRequested)
        self.all_button.setToolTip("The whole list, as in File > Open recent")
        self.recent = _Column("Recent", aside=self.all_button)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addStretch(2)
        self._columns = QHBoxLayout()
        self._columns.addStretch()
        self._columns.addWidget(self.start, 0, Qt.AlignTop)
        self._columns.addWidget(self.recent, 0, Qt.AlignTop)
        self._columns.addStretch()
        outer.addLayout(self._columns)
        outer.addStretch(3)

    # ------------------------------------------------------------- its rows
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

    def _fill(self):
        self._stale = False
        self.start.show_rows([self._start_row(start) for start in self._starts()])
        paths = self._recent()
        shown = paths[:RECENT_SHOWN]
        facts = ask_disk(_facts, shown)
        rows = [self._session_row(session) for session in self._sessions()]
        rows += [
            self._recent_row(path, *facts.get(path, ("", None))) for path in shown
        ]
        self.recent.show_rows(rows)
        # Tab goes through them as they are read, though the rows are new
        chain = [*self.start.rows, self.paste_button, self.all_button, *rows]
        for before, after in zip(chain, chain[1:]):
            self.setTabOrder(before, after)
        self._fit()

    @staticmethod
    def _start_row(start):
        tile = _Tile(start.icon, accent=start.accent)
        row = _Row("StartRow", tile, start.text, start.line, start.keys, first=True)
        row.tell(f"{start.line} ({start.keys})" if start.keys else start.line, start.text)
        row.clicked.connect(start.run)
        return row

    def _session_row(self, session):
        row = _Row(
            "RecentRow", _Tile("start_last.svg", accent=True), session.text, session.line, session.when
        )
        row.tell(session.tip, session.text)
        row.clicked.connect(lambda: self.sessionRequested.emit(session.path))
        return row

    def _recent_row(self, path, changed, picture):
        tile = _Tile(self._icon_of(path), picture)
        row = _Row(
            "RecentRow", tile, os.path.basename(path), _folder_of(path), changed, name_role="Mono", line_mode="path"
        )
        row.tell(path, f"Open {path}")
        row.aside.setToolTip("When the file was last changed")
        row.clicked.connect(lambda: self.pathRequested.emit(path))
        return row

    # ------------------------------------------------------------ its layout
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        """Both columns beside each other in the middle, where there is room,
        with as many rows as fit; else what one can start with. In a small
        pane its rows go without the shortcuts, and then without the squares."""
        width, height = (max(side - 2 * SPACE_S, 0) for side in (self.width(), self.height()))
        for parts in ({}, {"aside": False}, {"aside": False, "tile": False}):
            starts = max((row.natural_width(**parts) for row in self.start.rows), default=0)
            if starts <= width:
                break
        for row in self.start.rows:
            row.tile.setVisible("tile" not in parts)
            row.aside.setVisible("aside" not in parts and bool(row.aside.text()))
        self.start.fit(min(starts, width), height)
        gap = min(56, max(SPACE_L, self.width() // 30))
        left = min(RECENT_WIDTH, self.width() - starts - 3 * gap)
        both = left >= RECENT_LEAST and bool(self.recent.rows)
        self.recent.setVisible(both)
        self._columns.setSpacing(gap if both else 0)
        if both:
            self.recent.fit(left, height)

    def _paste_path(self):
        """Open what is on the clipboard: files copied in a file manager, or
        a path as text; the first of several. The status bar says if there
        is nothing to open."""
        copied = QApplication.clipboard().mimeData()
        paths = [url.toLocalFile() for url in copied.urls() if url.isLocalFile()]
        paths += [path_from_text(line) for line in copied.text().splitlines() if line.strip()]
        if paths and os.path.exists(paths[0]):
            self.pathRequested.emit(os.path.abspath(paths[0]))
            return
        window = self.window()
        if hasattr(window, "statusBar"):
            window.statusBar().showMessage(
                f"No such file or image: {paths[0][:200]}" if paths else "There is no path on the clipboard"
            )

    def paintEvent(self, event):
        """The ground: a soft glow left of centre fading into the window."""
        palette = theme_manager.palette
        painter = QPainter(self)
        rect = self.rect()
        painter.fillRect(rect, QColor(palette["canvas"]))
        glow = QRadialGradient(
            rect.width() * 0.4, rect.height() * 0.5, max(rect.width(), rect.height()) * 0.6
        )
        glow.setColorAt(0.0, QColor(palette["canvas_glow"]))
        glow.setColorAt(1.0, QColor(palette["canvas"]))
        painter.fillRect(rect, glow)
        painter.end()
        super().paintEvent(event)

    def sizeHint(self):
        return QSize(860, 480)

    def minimumSizeHint(self):
        return QSize(160, 100)  # (it shows what there is room for)
