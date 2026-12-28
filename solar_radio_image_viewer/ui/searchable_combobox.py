"""
The choice of a colormap. The closed box shows a strip of its colours and its
name. Pressed, it opens a card with a field to search in and a list: the usual
ones, those used last, then all there are by what they are good for, each with
its strip. The one that the pointer rests on, or that the keys have come to, is
seen on the image at once; a click or Enter keeps it, Esc goes back to the one
before.

``looks`` is a slot for what sets more than the colours: the looks of the
instruments (core/presets.py), which stand at the end of the list.
"""

import re
from functools import lru_cache
from typing import Callable, NamedTuple, Optional

import numpy as np
from PyQt5.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt5.QtGui import QBrush, QColor, QCursor, QIcon, QImage, QPainter, QPixmap
from PyQt5.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListView,
    QSizePolicy,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from ..utils.saved_settings import saved
from . import geometry
from .card import Popover
from .icons import as_search_field
from .item_delegates import KIND_ROLE, NOTE_ROLE, ROW, ListRows
from .styles import SPACE_L, SPACE_S, SPACE_XS, theme_manager
from .widgets import link_button

STRIP = QSize(48, 10)
REST_MS = 90  # the pointer, or the keys, on a colormap for so long: it is seen on the image
LAST_USED = 5  # of them are remembered, but for the usual ones
USED = "display/colormaps_used"  # the setting they are in, one to a line

# All of Matplotlib's by what they are good for: the heading, what else one may
# search it by, the colormaps. What is in none of them comes after these.
KINDS = (
    ("Even steps of brightness", "perceptually uniform", ("viridis", "plasma", "inferno", "magma", "cividis")),
    ("From dark to bright", "sequential", (
        "gray", "bone", "pink", "hot", "afmhot", "gist_heat", "copper", "CMRmap", "gnuplot", "gnuplot2", "cubehelix",
        "gist_stern", "gist_gray",
    )),
    ("From light to dark", "sequential", (
        "Greys", "Purples", "Blues", "Greens", "Oranges", "Reds", "YlOrBr", "YlOrRd", "OrRd", "PuRd", "RdPu", "BuPu", "GnBu",
        "PuBu", "YlGnBu", "PuBuGn", "BuGn", "YlGn", "binary", "gist_yarg",
    )),
    ("Below and above zero", "diverging", (
        "diverging", "RdBu", "PuOr", "PiYG", "PRGn", "BrBG", "RdGy", "RdYlBu", "RdYlGn", "Spectral", "coolwarm", "bwr",
        "seismic", "berlin", "managua", "vanimo",
    )),
    ("Round again, for angles", "cyclic", ("twilight", "twilight_shifted", "hsv")),
    ("Many colours", "rainbow", (
        "turbo", "jet", "rainbow", "gist_rainbow", "nipy_spectral", "gist_ncar", "terrain", "gist_earth", "ocean", "brg",
        "prism", "flag",
    )),
    ("Between two colours", "", ("spring", "summer", "autumn", "winter", "cool", "Wistia")),
    ("Separate colours", "qualitative", (
        "tab10", "tab20", "tab20b", "tab20c", "Set1", "Set2", "Set3", "Pastel1", "Pastel2", "Paired", "Accent", "Dark2",
        "okabe_ito",
    )),
)  # fmt: skip
OF_THE_SUN, OTHERS, REVERSED = "Of solar instruments", "Others", "Reversed"
_TWICE = {"grey", "gist_grey", "gist_yerg", "Grays"}  # (the same as gray, gist_gray, gist_yarg, Greys)

# The names of SunPy's, as an image of the instrument is called: what a name
# begins with, and what is read for it ({} the rest, a wavelength if a number)
_INSTRUMENTS = (
    ("sdoaia", "AIA {}"), ("hmimag", "HMI magnetogram"),
    ("euvi", "EUVI {}"), ("sohoeit", "EIT {}"), ("goes-rsuvi", "SUVI {}"), ("trace", "TRACE {}"), ("irissji", "IRIS {}"),
    ("sswidlsoholasco", "LASCO C{} (SSW)"), ("soholasco", "LASCO C{}"), ("stereocor", "COR{}"), ("stereohi", "HI-{}"),
    ("kcor", "K-Cor"), ("punch", "PUNCH"), ("rhessi", "RHESSI"), ("std_gamma_2", "SunPy, gamma 2"),
    ("hinodexrt", "XRT"), ("hinodesotintensity", "SOT intensity"),
    ("yohkohsxtal", "SXT Al"), ("yohkohsxtwh", "SXT white light"),
    ("solar orbiterfsi", "EUI FSI {}"), ("solar orbiterhri_euv", "EUI HRI {}"), ("solar orbiterhri_lya", "EUI HRI Ly-α {}"),
    ("solometisuv", "Metis UV {}"), ("solometisvl", "Metis VL {}"),
    ("suit_nb", "SUIT NB{}"), ("suit_bb", "SUIT BB{}"),
)  # fmt: skip
_COUNTED = ("LASCO", "COR", "HI-", "SUIT", "SunPy")  # (their number is no wavelength)


def _of_an_instrument(key):
    return next((begins for begins, _name in _INSTRUMENTS if key.startswith(begins)), None)


@lru_cache(maxsize=None)
def colormap_name(key):
    """How the colormap ``key`` is called: "AIA 171 Å" for sdoaia171, and
    Matplotlib's own as they are."""
    begins = _of_an_instrument(key)
    if begins is None:
        return key
    name, rest = dict(_INSTRUMENTS)[begins], key[len(begins):]
    if rest.isdigit() and not name.startswith(_COUNTED):
        rest += " Å"
    return name.format(rest.strip("-_").replace("_", " ")).strip()


@lru_cache(maxsize=None)
def colormap_strip(key, ratio=1.0):
    """The colours of the colormap ``key`` from the lowest value to the highest,
    as a picture of STRIP pixels with its corners a little round."""
    import matplotlib

    wide, high = round(STRIP.width() * ratio), round(STRIP.height() * ratio)
    row = (matplotlib.colormaps[key](np.linspace(0, 1, wide)) * 255).astype(np.uint8)
    line = QImage(row.tobytes(), wide, 1, 4 * wide, QImage.Format_RGBA8888).scaled(wide, high)
    strip = QPixmap(wide, high)
    strip.fill(Qt.transparent)
    painter = QPainter(strip)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(line))
    painter.drawRoundedRect(QRectF(strip.rect()), 2 * ratio, 2 * ratio)
    painter.end()
    strip.setDevicePixelRatio(ratio)
    return strip


def _words(text):
    """``text`` as it is searched: "AIA 171 Å" is found as "aia 171" too."""
    return re.sub(r"[^a-z0-9α]+", " ", text.lower().replace("å", " ")).split()


class Look(NamedTuple):
    """A look for the images of an instrument, which sets the stretch and the
    range too."""

    name: str  # "AIA 171 Å"
    colormap: str
    apply: Callable  # called when it is chosen


class _Row(NamedTuple):
    """A row of the list: a "map", a "look", or a "heading", which is also what
    says that nothing is found."""

    kind: str
    name: str
    note: str = ""
    key: str = ""  # of a colormap
    look: Optional[Look] = None


class _Rows(QAbstractListModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.rows, self.ratio = [], 1.0

    def show_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def flags(self, index):
        row = self.rows[index.row()]
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable if row.kind in ("map", "look") else Qt.NoItemFlags

    def data(self, index, role=Qt.DisplayRole):
        row = self.rows[index.row()]
        if role == Qt.DisplayRole:
            return row.name
        if role == KIND_ROLE and row.kind == "heading":
            return "heading"
        if role == NOTE_ROLE:
            return row.note or None
        if role == Qt.DecorationRole and row.key:
            return QIcon(colormap_strip(row.key, self.ratio))
        return None


class ColormapCard(Popover):
    """The list of the colormaps, open under ``selector``, which does what was
    ``chosen`` once the card has gone. (Not before: to show the image anew takes
    events in, and Qt is still in the list then, at work on the click.)"""

    seen = pyqtSignal(str)  # to be shown on the image, for as long as nothing is chosen
    WIDTH = 300
    ROWS, ENOUGH, FEWEST = 13, 8, 6  # rows in sight: usually, if that keeps it over the window, on a small screen

    def __init__(self, selector):
        super().__init__(selector)
        self.setAccessibleName("Colormaps")
        self._selector = selector
        self.chosen = None  # the _Row
        self.before = self.on_image = self._next = selector.currentText()  # kept so far, and seen now
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_S, SPACE_S, 0, SPACE_S)
        layout.setSpacing(SPACE_S)
        self.search = QLineEdit()
        as_search_field(self.search)
        self.search.setPlaceholderText("Search: a name, 171 Å, diverging")
        self.search.setAccessibleName("Search colormaps")
        self.search.textChanged.connect(self._list)
        self.search.installEventFilter(self)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, SPACE_S, 0)
        head.addWidget(self.search)
        layout.addLayout(head)
        self.view = QListView()
        self.view.setFrameShape(QFrame.NoFrame)
        self.view.setFocusPolicy(Qt.NoFocus)  # (the keys stay in the field: it moves through the list)
        self.view.setMouseTracking(True)
        self.view.setIconSize(STRIP)
        self.view.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)  # (as high as the card is made)
        self.view.setAccessibleName("Colormaps")
        self.model = _Rows(self)
        self.view.setModel(self.model)
        self.rows = ListRows(self.view, chosen=self._row_kept, notes_right=True)
        self.view.setItemDelegate(self.rows)
        self.view.viewport().installEventFilter(self)
        self.view.setAutoScroll(False)  # (a row that is half in sight stays there under the pointer)
        self._pointer = QCursor.pos()
        self.view.clicked.connect(lambda index: self._choose(self.model.rows[index.row()]))
        # (the scroll bar stands between the rows and the edge, as far as there is one)
        beside, bar = QHBoxLayout(), self.view.verticalScrollBar()
        bar.rangeChanged.connect(lambda _least, most: beside.setContentsMargins(0, 0, 2 if most else SPACE_S, 0))
        beside.addWidget(self.view)
        layout.addLayout(beside, 1)
        foot = QHBoxLayout()
        foot.setContentsMargins(SPACE_S, 0, SPACE_L, 0)  # (as far from the one edge as from the other)
        self.all_button = link_button("All colormaps", lambda: self._go_to("all"), flush=True)
        self.looks_button = link_button("Looks of instruments", lambda: self._go_to("looks"), flush=True)
        for button in (self.all_button, self.looks_button):
            button.setFocusPolicy(Qt.NoFocus)
        foot.addWidget(self.all_button)
        foot.addStretch()
        foot.addWidget(self.looks_button)
        layout.addLayout(foot)
        self._headings = {}  # "all" and "looks": the rows their part of the list begins at
        self._rest = QTimer(self)
        self._rest.setSingleShot(True)
        self._rest.setInterval(REST_MS)
        self._rest.timeout.connect(self._see)
        self._list()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.all_button.isVisible():  # (the list goes on under this line)
            foot = QRect(1, self.view.geometry().bottom() + 1, self.width() - 2, 1)
            painter = QPainter(self)
            painter.fillRect(foot, QColor(theme_manager.palette["line"]))
            painter.end()

    # --- the list

    def _list(self, _text=""):
        """The rows for what is in the search field."""
        wanted = _words(self.search.text())
        parts = self._selector.parts()
        rows, listed = [], set()
        self._headings = {}
        for name, heading, more, entries in parts:
            found = [
                row for row in entries
                if all(any(word in there for there in _words(f"{row.name} {row.key} {row.note} {heading} {more}")) for word in wanted)
                and not (wanted and row.key in listed and row.look is None)  # (found once is enough)
            ]
            if not found:
                continue
            listed.update(row.key for row in found)
            self._headings.setdefault(name, len(rows))
            if heading:
                rows.append(_Row("heading", heading))
            rows += found
        if not rows:
            rows = [_Row("heading", f"No colormap is called “{self.search.text().strip()}”")]
        self.model.ratio = self.devicePixelRatioF()
        self.model.show_rows(rows)
        self.all_button.setVisible(not wanted)
        self.looks_button.setVisible(not wanted and "looks" in self._headings)
        if wanted:
            self._stand_on(self._next_row(-1, 1), see=True)
        elif self.isVisible():
            self._stand_on(self._row_kept(), see=True)

    def _row_kept(self):
        """The row of the colormap that is kept so far, the first there is."""
        return next((at for at, row in enumerate(self.model.rows) if row.key == self.before and row.kind == "map"), -1)

    def _next_row(self, at, step):
        """The next row from ``at`` that can be chosen, ``step`` 1 or -1."""
        at += step
        while 0 <= at < len(self.model.rows) and self.model.rows[at].kind == "heading":
            at += step
        return at if 0 <= at < len(self.model.rows) else -1

    def _stand_on(self, at, see=False):
        index = self.model.index(at, 0) if at >= 0 else QModelIndex()
        self.view.setCurrentIndex(index)
        if index.isValid():
            self.view.scrollTo(index, QListView.EnsureVisible if see else QListView.PositionAtCenter)
        if see:
            self._want(self.model.rows[at] if at >= 0 else None)

    def _go_to(self, part):
        """The ``part`` of the list at its top."""
        self.view.scrollTo(self.model.index(self._headings[part], 0), QListView.PositionAtTop)
        self.search.setFocus()

    # --- what is seen, and what is chosen

    def _want(self, row):
        """``row`` is where the pointer or the keys are now: if they stay there,
        the image is shown in it. A look is not tried on, it sets too much."""
        self._next = row.key if row is not None and row.kind == "map" else self.before
        self._rest.start()

    def _see(self):
        if self._next != self.on_image:
            self.on_image = self._next
            self.seen.emit(self._next)

    def _choose(self, row):
        if row.kind in ("map", "look"):
            self.chosen = row
            self.close()

    def _over(self, index):
        """The pointer was moved over ``index``."""
        if index.isValid() and index.flags() & Qt.ItemIsEnabled and index != self.view.currentIndex():
            self.view.setCurrentIndex(index)
            self._want(self.model.rows[index.row()])

    def hideEvent(self, event):
        self._rest.stop()
        super().hideEvent(event)

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.search and kind == QEvent.KeyPress:
            return self._key(event.key())
        # (not where the list only runs under it, as the keys go down: Qt says "entered" for that too)
        if kind == QEvent.MouseMove and watched is not self.search and event.globalPos() != self._pointer:
            self._pointer = event.globalPos()
            self._over(self.view.indexAt(event.pos()))
        if kind == QEvent.Leave and watched is not self.search:
            # (off the list, one looks at the image as it is)
            self._stand_on(self._row_kept() if not self.search.text() else -1)
            self._want(None)
        return super().eventFilter(watched, event)

    def _key(self, key):
        at = self.view.currentIndex().row()
        steps = {Qt.Key_Down: 1, Qt.Key_Up: -1, Qt.Key_PageDown: self.ROWS - 1, Qt.Key_PageUp: 1 - self.ROWS}
        if key in steps:
            step = 1 if steps[key] > 0 else -1
            for _ in range(abs(steps[key])):
                following = self._next_row(at, step)
                if following < 0:
                    break
                at = following
            if at >= 0:
                self._stand_on(at, see=True)
            return True
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if at >= 0:
                self._choose(self.model.rows[at])
            return True
        return False

    def open_under(self, box):
        """Open under the ``box``, or over it where there is more room."""
        self.of = box
        around = self.sizeHint().height() + ROW // 2  # (half a row says that there is more)
        self.setFixedSize(max(self.WIDTH, box.width()), around + ROW * self._rows_beside(box, around))
        self.place_at(box, "below", apart=SPACE_XS)
        self.show()
        self.search.setFocus(Qt.PopupFocusReason)
        self._stand_on(self._row_kept())

    def _rows_beside(self, box, around):
        """How many rows there is room for, with ``around`` pixels for the rest
        of the card: under ``box`` as far as its window goes, if they are enough
        there, else on that side of it that has more of the screen."""
        room, window = self._room(), geometry.window_under(box).geometry()
        top = box.mapToGlobal(QPoint(0, 0)).y() - SPACE_XS
        under = top + box.height() + 2 * SPACE_XS
        rows = (min(window.bottom() + 1 - SPACE_S, room.bottom() + 1) - under - around) // ROW
        if rows < self.ENOUGH:
            rows = (max(room.bottom() + 1 - under, top - room.top()) - around) // ROW
        return max(self.FEWEST, min(rows, self.ROWS))


class _Box(QComboBox):
    """The closed box: its items are the usual colormaps, which the arrow keys go
    through, but it opens the card."""

    def __init__(self, selector):
        super().__init__()
        self._selector = selector
        self.setSizeAdjustPolicy(QComboBox.AdjustToContents)

    def showPopup(self):
        self._selector.open_card()

    def sizeHint(self):
        size = super().sizeHint()
        return QSize(size.width() + STRIP.width() + SPACE_S, size.height())

    def minimumSizeHint(self):
        return QSize(STRIP.width() + 70, super().minimumSizeHint().height())

    def paintEvent(self, _event):
        painter = QStylePainter(self)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        if self._selector.card is not None:
            option.state |= QStyle.State_On
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        room = self.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self)
        key = self._selector.currentText()
        strip = QRectF(room.x(), room.center().y() + 1 - STRIP.height() / 2, STRIP.width(), STRIP.height())
        if self._selector.known(key):
            picture = colormap_strip(key, self.devicePixelRatioF())
            painter.setOpacity(1.0 if self.isEnabled() else 0.35)
            painter.drawPixmap(strip, picture, QRectF(picture.rect()))
            painter.setOpacity(1.0)
        words = room.adjusted(STRIP.width() + SPACE_S, 0, 0, 0)
        name = self.fontMetrics().elidedText(colormap_name(key), Qt.ElideRight, words.width())
        self.style().drawItemText(painter, words, Qt.AlignVCenter | Qt.AlignLeft, option.palette, self.isEnabled(), name, self.foregroundRole())
        painter.end()


class ColormapSelector(QWidget):
    """The box and its card. ``combo`` is the box; ``colormapSelected`` is sent
    with a colormap that is chosen, ``colormapSeen`` with every one that the image
    is to be shown in from now on: the one chosen, unless it is seen on it
    already, one that is only gone past, and the one before, if none is chosen in
    the end. ``currentText`` is the one it is in."""

    colormapSelected = pyqtSignal(str)
    colormapSeen = pyqtSignal(str)

    def __init__(self, parent=None, preferred_items=()):
        super().__init__(parent)
        self.preferred_items = list(preferred_items)
        self.looks = None  # returns the Looks of instruments, if there are any to offer
        self.current_colormap = self.preferred_items[0] if self.preferred_items else "viridis"
        self.card = self._leaving = None  # while it is open, and as it goes
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.combo = _Box(self)
        self.combo.addItems(self.preferred_items)
        self.combo.setAccessibleName("Colormap")
        self.combo.setToolTip("Colormap: the colours from the lowest value to the highest")
        self.combo.currentTextChanged.connect(self.on_combo_changed)
        layout.addWidget(self.combo)
        self.setFocusProxy(self.combo)

    def setToolTip(self, tip):
        super().setToolTip(tip)
        self.combo.setToolTip(tip)

    @staticmethod
    def known(key):
        import matplotlib

        return key in matplotlib.colormaps

    # --- the box

    def offer(self, items):
        """List ``items`` first from now on, with the colormap in use."""
        self.preferred_items = list(items)
        self._fill()

    def _fill(self):
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItems(dict.fromkeys([*self.preferred_items, self.current_colormap]))
        self.combo.setCurrentText(self.current_colormap)
        self.combo.blockSignals(False)
        self.combo.update()

    def on_combo_changed(self, text):
        if text and self.known(text):
            self.current_colormap = text
            self.combo.update()
            self.colormapSelected.emit(text)
            self.colormapSeen.emit(text)

    def currentText(self):
        return self.current_colormap

    def setCurrentText(self, text):
        if text == self.current_colormap:  # (perhaps only seen for now)
            return
        self.current_colormap = text
        if self.combo.findText(text) < 0:
            self.combo.addItem(text)
        self.combo.setCurrentText(text)
        self.combo.update()

    # --- the card

    def open_card(self):
        """The list of all of them, under the box."""
        from ..processing.colormaps import ensure_solar_colormaps

        ensure_solar_colormaps()
        self.card = ColormapCard(self)
        self.card.seen.connect(self._see)
        self.card.open_under(self.combo)
        self.combo.update()
        self.card.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Hide and watched is self.card:
            self._leaving, self.card = self.card, None
            self.combo.update()
            QTimer.singleShot(0, self._put_away)
        return super().eventFilter(watched, event)

    def _put_away(self):
        """The card has gone. What was chosen on it is done; if nothing was, the
        image is as it was before."""
        card, self._leaving = self._leaving, None
        if card is None:
            return
        card.deleteLater()
        if card.chosen is None:
            if card.on_image != card.before:
                self._see(card.before)
        elif card.chosen.kind == "map":
            self._keep(card.chosen.key, seen=card.chosen.key == card.on_image)
        else:
            self.current_colormap = card.before  # (a look says itself what the colours are)
            self.combo.update()
            card.chosen.look.apply()

    def _see(self, key):
        self.current_colormap = key
        self.combo.update()
        self.colormapSeen.emit(key)

    def _keep(self, key, seen=False):
        self.current_colormap = key
        self._fill()
        if key not in self.preferred_items:
            used = [key, *(other for other in self.used() if other != key)][:LAST_USED]
            QSettings("SolarViewer", "SolarViewer").setValue(USED, "\n".join(used))
        self.colormapSelected.emit(key)
        if not seen:
            self.colormapSeen.emit(key)

    def used(self):
        """Those chosen last, of the ones that there are."""
        return [key for key in saved(USED, "").split("\n") if key and self.known(key)]

    def parts(self):
        """What the card lists: (which part it is, its heading, what else one may
        search it by, its rows)."""
        import matplotlib

        def rows(keys):
            return [_Row("map", colormap_name(key), key if colormap_name(key) != key else "", key) for key in keys]

        there = set(matplotlib.colormaps)
        usual = [key for key in dict.fromkeys([*self.preferred_items, self.current_colormap]) if key in there]
        parts = [("usual", "", "", rows(usual)), ("used", "Last used", "", rows(key for key in self.used() if key not in usual))]
        left = {key for key in there if key not in _TWICE and key.removesuffix("_r") not in _TWICE}
        for heading, more, keys in KINDS:
            parts.append(("all", heading, more, rows(key for key in keys if key in left)))
            left.difference_update(keys)
        turned = sorted(key for key in left if key.endswith("_r"))
        left.difference_update(turned)
        solar = sorted((key for key in left if _of_an_instrument(key)), key=_in_order)
        left.difference_update(solar)
        parts += [
            ("all", OF_THE_SUN, "sunpy", rows(solar)),
            ("all", OTHERS, "", rows(sorted(left))),
            ("all", REVERSED, "", rows(turned)),
        ]
        looks = self.looks() if self.looks is not None else ()
        parts.append(("looks", "Looks of instruments: stretch and range too", "", [_Row("look", look.name, "", look.colormap, look) for look in looks]))
        return parts


def _in_order(key):
    """The instruments in the order of the table above, their wavelengths by size."""
    begins = _of_an_instrument(key)
    number = re.search(r"\d+$", key)
    return [name for name, _shown in _INSTRUMENTS].index(begins), int(number[0]) if number else 0, key
