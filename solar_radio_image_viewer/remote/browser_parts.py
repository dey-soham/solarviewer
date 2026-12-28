"""
The pieces of the windows that list files, here (ui/open_window.py) and on a server
(remote_file_browser.py): what an entry is and how its size reads, the path bar, the
rows of the places, the header of a file in rows and whole.

They show what they are given and say what was clicked; the window does the listing,
reading and fetching.
"""

import logging
import os
import posixpath
import re
import time

from PyQt5.QtCore import (
    QEvent, QPoint, QRect, QSize, Qt, pyqtSignal,
)
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QIcon, QKeySequence
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QShortcut,
    QSizePolicy,
    QSplitter,
    QSplitterHandle,
    QStackedLayout,
    QStackedWidget,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from ..processing.fits_io import named_as_casa_image, named_as_fits, named_as_spectrum
from ..processing.image_meta import header_time
from ..ui.icons import as_search_field, draw_icon
from ..ui.messages import toast
from ..ui.styles import CONTROL_HEIGHT, FONT_CAPTION, SPACE_L, SPACE_S, SPACE_XS, theme_manager
from ..ui.widgets import as_typed, empty_note

logger = logging.getLogger(__name__)


def breakable(text, at="/_.-", longest=0):
    """``text`` with places a wrapped label may break it: after each of the
    characters ``at`` (a file name or path has no spaces to break at), and
    anywhere in a stretch without one of more than ``longest`` letters."""
    text = re.sub("([" + re.escape(at) + "])", "\\1\u200b", text)
    if longest:
        pieces = text.split("\u200b")
        text = "\u200b".join("\u200b".join(piece) if len(piece) > longest else piece for piece in pieces)
    return text


def no_key(name):
    """``name`` for a button: a "&" in it would underline the letter after it,
    and be gone."""
    return name.replace("&", "&&")


def elide_name(text, metrics, room):
    """``text`` (a file name) cut short to ``room`` pixels with "…" near its
    start: names in one folder often share both ends ("SUN_TIME_…_FREQ_
    110.74MHz.fits") and differ in the middle, which an even middle cut
    hides; this keeps the start, then as much of the end as fits."""
    if metrics.horizontalAdvance(text) <= room:
        return text
    head = metrics.elidedText(text, Qt.ElideRight, room // 4)
    if not head.endswith("…"):  # (too narrow for any head)
        head = "…"
    tail = metrics.elidedText(text, Qt.ElideLeft, room - metrics.horizontalAdvance(head[:-1]))
    return head[:-1] + tail


# ------------------------------------------------------ what entries are ----

FOLDER, CASA, TABLE, FITS, SPECTRUM, OTHER = "folder", "casa", "table", "fits", "spectrum", "other"
IMAGES = (CASA, FITS, SPECTRUM)  # what the main window opens


def kind_of(entry):
    """What the listed ``entry`` (a RemoteFileInfo) is, from its name and,
    for a folder, the table it holds when the listing said: FOLDER, CASA,
    TABLE (another CASA table, a folder too), FITS, SPECTRUM (a FITS file
    named as a dynamic spectrum; a header read can tell better) or OTHER."""
    if entry.is_dir:
        table = entry.table_type
        if table == "Image" or (table is None and named_as_casa_image(entry.name)):
            return CASA
        if table or (table is None and entry.name.lower().endswith(".ms")):
            return TABLE
        return FOLDER
    if named_as_fits(entry.name):
        return SPECTRUM if named_as_spectrum(entry.name) else FITS
    return OTHER


_UNITS = (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024))


def size_text(size):
    """``size`` bytes as "6.3 MB", "380 MB"."""
    for unit, scale in _UNITS:
        if size >= scale:
            value = size / scale
            return f"{value:.1f} {unit}" if value < 10 else f"{value:.0f} {unit}"
    return f"{size} B"


def progress_text(done, total):
    """``done`` of ``total`` bytes as "142 of 380 MB", or "1.2 of 11.7 GB"
    (a whole GB can take minutes to come)."""
    unit, scale = next(((u, s) for u, s in _UNITS if total >= s), ("B", 1))
    digits = 1 if scale >= 1024**3 or (total / scale < 10 and scale > 1) else 0
    return f"{done / scale:.{digits}f} of {total / scale:.{digits}f} {unit}"


def waited(text, since, after=3):
    """``text``, with how long it has gone on (since ``since``, a
    time.monotonic()) once that is worth saying: "Connecting to x… 7 s"."""
    seconds = time.monotonic() - since
    return f"{text} {seconds:.0f} s" if seconds >= after else text


def _names(path):
    return [part for part in re.split(r"[/\\]", path) if part]


def folder_name(path):
    """A folder's own name ("FREQ_132.416MHz"); the path itself of one that
    has none ("/", "~")."""
    names = _names(path)
    return names[-1] if names else path


def folder_places(paths):
    """Where each folder of ``paths`` is, for the small line under its name
    in a row of the places column: ``(text, keep_end)`` for each.

    Rows that are in the same folders up to some point say where they are
    from that point on ("t1_hba0310/output/final_images" beside
    "t4_lba0310/output/final_images"): the first name is the one that tells
    them apart, so the text is to be cut at its end. A row with no other to
    be told from, or whose folder holds another row's, gives the whole path
    of the folder it is in, to be cut at its start (``keep_end``)."""
    parents = [_names(path)[:-1] for path in paths]
    places = []
    for path, parent in zip(paths, parents):
        if not _names(path):
            places.append(("", False))
            continue
        others = [other for other in parents if other != parent]
        shared = 0
        for other in others:
            same = 0
            for mine, theirs in zip(parent, other):
                if mine != theirs:
                    break
                same += 1
            shared = max(shared, same)
        if 0 < shared < len(parent):
            places.append(("/".join(parent[shared:]), False))
            continue
        whole = ("/" if path.startswith(("/", "\\")) else "") + "/".join(parent)
        places.append((whole, bool(whole) and (not others or shared == len(parent))))
    return places


def fit_path(text, metrics, room, keep_end=False):
    """``text`` (a path) cut short to ``room`` pixels: at its end, or
    (``keep_end``) by leaving out its first folders ("…/Data/Soham")."""
    if metrics.horizontalAdvance(text) <= room:
        return text
    if not keep_end:
        return metrics.elidedText(text, Qt.ElideRight, room)
    names = text.split("/")
    for first in range(1, len(names)):
        shown = "…/" + "/".join(names[first:])
        if metrics.horizontalAdvance(shown) <= room:
            return shown
    return metrics.elidedText(text, Qt.ElideLeft, room)


# ------------------------------------------------------------- headers ----


def _axis(ctype):
    name = str(ctype or "").upper()
    return next((kind for kind in ("TIME", "FREQ") if kind in name), name)


def header_kind(text):
    """SPECTRUM or FITS (an image) from a header read, as fits_io.fits_kind
    tells them; None if it says neither."""
    from astropy.io import fits

    header = fits.Header.fromstring(text)
    if str(header.get("EXTNAME", "")).strip().upper() in ("DYNAMIC_SPECTRUM", "TIME_AXIS", "FREQ_AXIS"):
        return SPECTRUM
    if {_axis(header.get("CTYPE1")), _axis(header.get("CTYPE2"))} == {"TIME", "FREQ"}:
        return SPECTRUM
    columns = {_axis(header.get(f"TTYPE{i}")) for i in range(1, int(header.get("TFIELDS", 0) or 0) + 1)}
    if {"TIME", "FREQ"} <= columns:
        return SPECTRUM
    if int(header.get("NAXIS", 0) or 0) >= 2:
        return FITS
    return None


def _trim(value):
    return f"{value:.2f}".rstrip("0").rstrip(".")


_FREQUENCY_UNITS = (("GHz", 1e9), ("MHz", 1e6), ("kHz", 1e3))
_HERTZ = {"HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9}


def _frequency(low, high=None):
    top = abs(high if high is not None else low)
    unit, scale = next(((u, s) for u, s in _FREQUENCY_UNITS if top >= s), ("Hz", 1.0))
    if high is None or _trim(low / scale) == _trim(high / scale):
        return f"{_trim(low / scale)} {unit}"
    return f"{_trim(low / scale)}–{_trim(high / scale)} {unit}"


def header_rows(text):
    """[(label, value, mono)] summing up a FITS header: its telescope, when
    it was observed, its frequency (or wavelength), unit and beam; only
    those it has."""
    from astropy.io import fits

    header = fits.Header.fromstring(text)

    def value(*keys):
        for key in keys:
            found = header.get(key)
            if found not in (None, "") and str(found).strip():
                return found
        return None

    rows = []
    telescope = value("TELESCOP", "INSTRUME", "OBSERVAT", "OBSRVTRY")
    if telescope is not None:
        rows.append(("Telescope", str(telescope).strip(), False))

    date = header_time(header)
    if date is not None:
        rows.append(("Observed", f"{date:.19}".replace("T", " "), True))  # (to the second)

    frequency = None
    for n in range(1, int(header.get("NAXIS", 0) or 0) + 1):
        ctype = str(header.get(f"CTYPE{n}", "")).upper()
        if "FREQ" not in ctype:
            continue
        # (the unit in CUNIT, or in the name: "Frequency [MHz]")
        unit = str(header.get(f"CUNIT{n}", "") or "").strip().upper()
        if not unit:
            bracket = re.search(r"\[(\w+)\]", ctype)
            unit = bracket.group(1) if bracket else "HZ"
        scale = _HERTZ.get(unit, 1.0)
        try:
            centre = float(header[f"CRVAL{n}"]) * scale
        except (KeyError, TypeError, ValueError):
            break
        length = int(header.get(f"NAXIS{n}", 1) or 1)
        step = float(header.get(f"CDELT{n}", 0) or 0) * scale
        if length > 1 and step:
            pixel = float(header.get(f"CRPIX{n}", 1) or 1)
            ends = sorted((centre + (1 - pixel) * step, centre + (length - pixel) * step))
            # (an axis that is not linear, its channels in a table, says
            # nothing true: e-Callisto's placeholder 200 MHz down by 1)
            if ends[0] > 0:
                frequency = _frequency(*ends)
        elif centre > 0:
            frequency = _frequency(centre)
        break
    if frequency is None:
        keyword = value("FREQ", "OBS-FREQ", "OBSFREQ", "RESTFRQ", "RESTFREQ")
        try:
            hertz = float(keyword)
        except (TypeError, ValueError):
            hertz = None
        if hertz:
            frequency = _frequency(hertz if hertz > 1e4 else hertz * 1e6)  # (small: in MHz)
    if frequency is not None:
        rows.append(("Frequency", frequency, False))
    else:
        wavelength = value("WAVELNTH")
        if wavelength is not None:
            unit = str(header.get("WAVEUNIT", "") or "").strip()
            unit = {"angstrom": "Å", "angstroms": "Å"}.get(unit.lower(), unit)
            rows.append(("Wavelength", f"{wavelength} {unit}".strip(), False))

    unit = value("BUNIT")
    if unit is not None:
        rows.append(("Unit", str(unit).strip(), False))

    try:
        major, minor = float(header["BMAJ"]) * 3600, float(header["BMIN"]) * 3600
    except (KeyError, TypeError, ValueError):
        pass
    else:
        def arcsec(v):
            return f"{v:.0f}″" if v >= 10 else f"{v:.1f}″"

        rows.append(("Beam", f"{arcsec(major)} × {arcsec(minor)}", False))
    return rows


def header_lines(text):
    """A header's text as its 80-character cards, one a line, to END."""
    lines = []
    for start in range(0, len(text), 80):
        card = text[start : start + 80].rstrip()
        lines.append(card)
        if card == "END":
            break
    return "\n".join(lines)


# ------------------------------------------------------------ small parts ----


class WrappedLabel(QLabel):
    """Plain text that wraps, inside its long words too: an address or a path
    has no space to end a line at, and was cut at the label's edge."""

    def __init__(self, text="", role=None, parent=None):
        super().__init__(parent)
        if role:
            self.setObjectName(role)
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setText(text)

    def setText(self, text):
        self._full = text
        super().setText(re.sub(r"\S{25,}", lambda word: breakable(word[0], "/@:_.-"), text))

    def text(self):
        return self._full

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())  # (not as wide as its longest word)


class ScrollColumn(QScrollArea):
    """Widgets under each other (add them to ``column``) that scroll where
    there is no room for all. The scroll bar, when there is one, stands in the
    ``gap`` pixels at their right: they keep their width."""

    def __init__(self, gap, parent=None):
        super().__init__(parent)
        self._gap = gap
        inside = QWidget()
        self.column = QVBoxLayout(inside)
        self.column.setContentsMargins(0, 0, gap, 0)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)
        self.setWidget(inside)
        self.verticalScrollBar().rangeChanged.connect(self._make_room_for_bar)

    def _make_room_for_bar(self, low, high):
        bar = self.verticalScrollBar().sizeHint().width() if high > low else 0
        self.column.setContentsMargins(0, 0, max(0, self._gap - bar), 0)


class SmallLink(QPushButton):
    """A link in the smallest type (the SmallLink role): "Reconnect"."""

    def __init__(self, text, slot=None, parent=None):
        super().__init__(text, parent)
        self.setObjectName("SmallLink")
        self.setCursor(Qt.PointingHandCursor)
        self.setAutoDefault(False)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        if slot is not None:
            self.clicked.connect(slot)


# -------------------------------------------------------------- path bar ----


class PathSuggestions(QFrame):
    """What drops down under a path bar while a path is typed (the
    PathSuggestions role): the folders that complete it, or a note (a path
    that could not be opened). It is a part of the window, not a window of
    its own, and never takes the keyboard: a popup window does on Wayland,
    and closing it ended the typing."""

    chosen = pyqtSignal(int)  # the row clicked

    ROWS = 8  # shown at once: more scroll

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("PathSuggestions")
        self.setFocusPolicy(Qt.NoFocus)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(0)
        self.note = QLabel()  # (in the warning colour: the role's rule)
        self.note.setWordWrap(True)
        self.note.setContentsMargins(SPACE_S, SPACE_XS, SPACE_S, SPACE_XS)
        layout.addWidget(self.note)
        self.list = QListWidget()
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.setUniformItemSizes(True)
        self.list.setMouseTracking(True)
        self.list.itemClicked.connect(lambda item: self.chosen.emit(self.list.row(item)))
        layout.addWidget(self.list)
        self.hide()

    def show_names(self, names, width):
        self.note.hide()
        self.list.clear()
        self.list.addItems(names)
        self.list.setCurrentRow(-1)
        self.list.show()
        rows = min(len(names), self.ROWS)
        self.list.setFixedHeight(rows * max(self.list.sizeHintForRow(0), 1) + 2)
        self._open(width)

    def show_note(self, text, width):
        self.list.hide()
        self.note.setText(text)
        inside = max(width - 10, 60)  # (its lines break at this width: its height follows)
        self.note.setFixedSize(inside, self.note.heightForWidth(inside))
        self.note.show()
        self._open(width)

    def _open(self, width):
        self.setFixedWidth(width)
        self.adjustSize()
        self.show()
        self.raise_()


class PathBar(QFrame):
    """The folder shown, as its folders to click (the PathBar role). Clicked
    on its empty part (there is always some, at its right) or with
    ``start_editing`` (Ctrl+L) it becomes a field to type a path in. Enter
    goes there, Tab completes the folder being typed, the arrows go through
    the folders offered under it, Esc closes those and then puts the folders
    back."""

    pathChosen = pyqtSignal(str)  # a folder clicked
    pathEntered = pyqtSignal(str)  # a path typed (or a folder offered, clicked)
    textTyped = pyqtSignal(str)  # the path as typed so far: what completes it is wanted
    editingLeft = pyqtSignal()  # typing ended with the keyboard still in the field

    TYPE_ROOM = 64  # the empty part kept at the right, to click on

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("PathBar")
        self.setFixedHeight(CONTROL_HEIGHT)
        self.setCursor(Qt.IBeamCursor)
        self.setToolTip("Click to type a path (Ctrl+L)")
        self._path = "/"
        self._split = posixpath.split
        self._sep = "/"
        self._typed = ""  # the path as the user typed it (the arrows put a folder offered in the field)
        self._head = ""  # the part of it before the folder being typed
        self._names = []  # the folders offered: _head + one of them
        self._tab_waits = False  # Tab was pressed with none offered: the one that comes is taken
        self._drop = None  # where they show (made when first needed)
        self._stack = QStackedLayout(self)
        self._stack.setContentsMargins(1, 1, 1, 1)  # (inside its outline)

        crumbs = QWidget()
        crumbs.setCursor(Qt.IBeamCursor)
        self._row = QHBoxLayout(crumbs)
        self._row.setContentsMargins(8, 0, 8, 0)
        self._row.setSpacing(2)
        self._stack.addWidget(crumbs)
        self._crumbs = crumbs
        self._items = []  # (separator before it or None, segment button)
        # Stands for the folders left out when the path is too long
        self._more = self._segment("…", None)
        self._more_separator = self._separator()

        self.edit = QLineEdit()
        self.edit.setObjectName("PathEdit")
        self.edit.installEventFilter(self)
        self.edit.textEdited.connect(self._on_edited)
        self._stack.addWidget(self.edit)

    def _segment(self, text, target):
        button = QPushButton(no_key(text))
        button.setObjectName("PathSegment")
        button.setFocusPolicy(Qt.NoFocus)
        button.setAutoDefault(False)
        button.setProperty("target", target)
        button.setProperty("name", text)
        button.clicked.connect(lambda: self.pathChosen.emit(button.property("target")))
        return button

    def _separator(self):
        label = QLabel("›")
        label.setObjectName("PathSeparator")
        return label

    @property
    def editing(self):
        return self._stack.currentWidget() is self.edit

    def path(self):
        return self._path

    def set_path(self, path, split=posixpath.split, sep="/"):
        """Show ``path``, a folder split into its parent and name by
        ``split`` (posixpath.split on a server, os.path.split here), its
        folders parted by ``sep``."""
        self._path = path
        self._split = split
        self._sep = sep
        self.stop_editing()
        while self._row.count():
            item = self._row.takeAt(0)
            widget = item.widget()
            if widget is not None and widget not in (self._more, self._more_separator):
                widget.hide()  # (now: it is deleted later)
                widget.deleteLater()
        parts = []
        current = path
        while True:
            head, tail = split(current)
            if not tail:
                parts.append((head or current, head or current))
                break
            parts.append((tail, current))
            if head == current:
                break
            current = head
        parts.reverse()
        self._items = []
        for n, (name, target) in enumerate(parts):
            separator = self._separator() if n else None
            button = self._segment(name, target)
            button.setToolTip(as_typed(target))
            self._items.append((separator, button))
        self._row.addWidget(self._items[0][1])
        self._row.addWidget(self._more_separator)
        self._row.addWidget(self._more)
        for separator, button in self._items[1:]:
            self._row.addWidget(separator)
            self._row.addWidget(button)
        self._row.addStretch()
        last = self._items[-1][1]
        last.setProperty("current", "true")
        self._fit()

    def _fit(self):
        """Leave out the folders after the first that do not fit, for "…",
        and cut the last one's name short if it is still too long: the bar's
        right end stays empty (``TYPE_ROOM``), to click on for typing."""
        if not self._items:
            return
        room = self._crumbs.width() - 16 - self.TYPE_ROOM
        spacing = self._row.spacing()

        def width(widget):
            return widget.sizeHint().width() + spacing

        last = self._items[-1][1]
        last.setText(no_key(last.property("name")))
        needed = sum(width(b) + (width(s) if s else 0) for s, b in self._items)
        hidden = 0
        if needed > room and len(self._items) > 2:
            needed += width(self._more) + width(self._more_separator)
            while hidden < len(self._items) - 2 and needed > room:
                separator, button = self._items[1 + hidden]
                needed -= width(button) + width(separator)
                hidden += 1
        if needed > room:
            metrics = last.fontMetrics()
            name = last.property("name")
            fits = metrics.horizontalAdvance(name) - (needed - room)
            room = max(fits, metrics.horizontalAdvance("…") * 8)
            last.setText(no_key(metrics.elidedText(name, Qt.ElideMiddle, room)))
        for n, (separator, button) in enumerate(self._items):
            shown = not (1 <= n <= hidden)
            button.setVisible(shown)
            if separator is not None:
                separator.setVisible(shown)
        self._more.setVisible(hidden > 0)
        self._more_separator.setVisible(hidden > 0)
        if hidden:
            # It goes to the last folder left out
            target = self._items[hidden][1].property("target")
            self._more.setProperty("target", target)
            self._more.setToolTip(as_typed(target))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()
        self._place_drop()

    def moveEvent(self, event):
        super().moveEvent(event)
        self._place_drop()

    def showEvent(self, event):
        super().showEvent(event)
        self._fit()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._hide_drop()

    def mousePressEvent(self, event):
        # (on the bar's empty part: a folder's button takes its own clicks)
        if event.button() == Qt.LeftButton and not self.editing:
            self.start_editing()
        else:
            super().mousePressEvent(event)

    # ------------------------------------------------------------ typing ----

    def start_editing(self, text=None):
        """Turn into the field, holding the folder shown (selected, so that
        typing replaces it) or ``text`` (the cursor at its end)."""
        self.edit.setText(self._path if text is None else text)
        self._typed = self.edit.text()
        self._head, self._names, self._tab_waits = "", [], False
        self._hide_drop()
        self._stack.setCurrentWidget(self.edit)
        self._outline(True)
        if text is None:
            self.edit.setFocus(Qt.ShortcutFocusReason)
            self.edit.selectAll()
        else:
            self.edit.setFocus(Qt.OtherFocusReason)  # (a shortcut's would select it all)
            self.edit.deselect()
            self.edit.end(False)

    def stop_editing(self):
        if not self.editing:
            return
        held = self.edit.hasFocus()
        self._hide_drop()
        self._stack.setCurrentWidget(self._crumbs)
        self._outline(False)
        self._fit()
        if held:
            self.editingLeft.emit()

    def typed(self):
        """The path as typed so far."""
        return self._typed

    def _outline(self, editing):
        # (the accent outline of a field being typed in)
        self.setProperty("editing", "true" if editing else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def _on_edited(self, text):
        """The user changed the text: the folders offered follow at once if
        they still apply (the same folder, a longer or shorter name), and
        what completes the new text is asked for."""
        self._typed = text
        self._tab_waits = False
        rest = text[len(self._head):] if text.startswith(self._head) else None
        if rest is None or self._sep in rest or not self._names or not self.names_shown():
            self._hide_drop()
        else:
            names = [name for name in self._names if name.lower().startswith(rest.lower())]
            self._offer(names)
        self.textTyped.emit(text)

    # ----------------------------------------------- the folders offered ----

    def set_suggestions(self, typed, head, names):
        """The folders ``names`` complete the path ``typed`` (as textTyped
        gave it): each is ``head`` + its name. They show under the field,
        unless the text has changed since."""
        if not self.editing or typed != self._typed:
            return
        names = list(names)
        if self.names_shown() and head == self._head and names == self._names:
            return  # (as shown: the arrows may be on one of them)
        self._head = head
        self._offer(names)
        if self._tab_waits:
            self._tab_waits = False
            if self.names_shown():
                self._complete()

    def _offer(self, names):
        if len(names) == 1 and self._head + names[0] == self._typed:
            names = []  # (the folder typed in full: nothing to add)
        self._names = names
        if names:
            self._ensure_drop().show_names(names, self.width())
            self._place_drop()
        else:
            self._hide_drop()

    def suggestions(self):
        """The folders offered now (their names), [] if none show."""
        return list(self._names) if self.names_shown() else []

    def names_shown(self):
        return self._drop is not None and self._drop.isVisible() and self._drop.list.isVisible()

    def show_note(self, text):
        """``text`` under the field (why a path typed could not be opened),
        until the path is changed."""
        if self.editing:
            self._names = []
            self._ensure_drop().show_note(text, self.width())
            self._place_drop()

    def note(self):
        """The note showing under the field, "" if none."""
        drop = self._drop
        return drop.note.text() if drop is not None and drop.isVisible() and drop.note.isVisible() else ""

    def _ensure_drop(self):
        if self._drop is None:
            self._drop = PathSuggestions(self.window())
            self._drop.chosen.connect(self._take)
        return self._drop

    def _place_drop(self):
        drop = self._drop
        if drop is not None and drop.isVisible():
            drop.move(self.mapTo(drop.parentWidget(), QPoint(0, self.height() + 2)))

    def _hide_drop(self):
        if self._drop is not None:
            self._drop.hide()

    def _take(self, row):
        """A folder offered was clicked: go there."""
        if 0 <= row < len(self._names):
            self.edit.setText(self._head + self._names[row])
            self._enter()

    def _move(self, step):
        """The arrows: through the folders offered, each put in the field;
        past either end, back to the text as typed."""
        rows = self._drop.list
        row = rows.currentRow() + step
        if row < -1:
            row = len(self._names) - 1
        elif row >= len(self._names):
            row = -1
        rows.setCurrentRow(row)
        self.edit.setText(self._typed if row < 0 else self._head + self._names[row])

    def _complete(self):
        """Tab: the folder under the arrows, or the only one offered, is
        typed out with its separator (its own folders are then offered);
        of several, as far as their names agree."""
        if not self.names_shown():
            self._tab_waits = True
            self.textTyped.emit(self._typed)
            return
        row = self._drop.list.currentRow()
        if row >= 0 or len(self._names) == 1:
            self._retype(self._head + self._names[max(row, 0)] + self._sep)
            return
        first = self._names[0]
        agreed = len(os.path.commonprefix([name.lower() for name in self._names]))
        if agreed > len(self._typed) - len(self._head):
            self._retype(self._head + first[:agreed])

    def _retype(self, text):
        self.edit.setText(text)
        self._on_edited(text)

    def _enter(self):
        text = self.edit.text().strip()
        self._hide_drop()
        if text:
            self.pathEntered.emit(text)
        else:
            self.stop_editing()

    def eventFilter(self, watched, event):
        if watched is self.edit:
            if event.type() == QEvent.KeyPress:
                key = event.key()
                if key in (Qt.Key_Return, Qt.Key_Enter):
                    self._enter()
                    return True  # (not the dialog's Open)
                if key == Qt.Key_Escape:
                    if self._drop is not None and self._drop.isVisible():
                        self._hide_drop()
                        self.edit.setText(self._typed)
                    else:
                        self.stop_editing()
                    return True  # (not closing the dialog)
                if key in (Qt.Key_Down, Qt.Key_Up) and self.names_shown():
                    self._move(1 if key == Qt.Key_Down else -1)
                    return True
                if key == Qt.Key_Tab:
                    self._complete()
                    return True  # (the keyboard stays in the field)
            elif event.type() == QEvent.FocusOut and event.reason() not in (
                Qt.PopupFocusReason, Qt.ActiveWindowFocusReason
            ):
                # The keyboard went to another part of the dialog. Not: the
                # field's own menu opened, or the window was left for a while
                # (to copy a path elsewhere), which Wayland also reports when
                # a popup of this window closes
                self.stop_editing()
        return super().eventFilter(watched, event)


# ---------------------------------------------------------------- places ----


PLACE_PAD = 6  # pixels from the ground of a place's row to its icon: with the column's margin 16, as everywhere
PLACE_ICON = 16  # of a row of the places, in pixels


class PlaceRow(QPushButton):
    """A row of the places column (the PlaceRow role): an icon and a name,
    cut short in the middle if long; the folder it goes to in its tooltip.
    ``current`` marks the folder shown (with an accent bar). ``where`` is a
    small second line under the name, saying where the folder is (cut short
    at its end, or at its start if ``where_end``)."""

    def __init__(self, icon_name, text, path, current=False, parent=None, where="", where_end=False):
        super().__init__(parent)
        self.setObjectName("PlaceRow")
        self.setFocusPolicy(Qt.NoFocus)
        self.setAutoDefault(False)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setToolTip(as_typed(path))
        self.setAccessibleName(text)  # (which it paints itself)
        self.setProperty("current", "true" if current else "false")
        self.icon_name = icon_name
        self.label = text
        self.path = path
        self.where = where
        self.where_end = where_end

    def _small_font(self):
        font = QFont(self.font())
        font.setPointSizeF(FONT_CAPTION)
        return font

    def _lines(self):
        """The heights of the name's line and of the line under it (0 if none)."""
        name = max(self.fontMetrics().height(), PLACE_ICON)
        return name, QFontMetrics(self._small_font()).height() if self.where else 0

    def shown_lines(self):
        """The name and the line under it as drawn: cut short to the row's width."""
        room = self.width() - PLACE_ICON - 2 * PLACE_PAD - SPACE_S
        name = self.fontMetrics().elidedText(self.label, Qt.ElideMiddle, room)
        if not self.where:
            return name, ""
        return name, fit_path(self.where, QFontMetrics(self._small_font()), room, self.where_end)

    def sizeHint(self):
        self.ensurePolished()
        name, under = self._lines()
        return QSize(120, max(CONTROL_HEIGHT, name + under + SPACE_S))

    def minimumSizeHint(self):
        return QSize(40, self.sizeHint().height())

    def event(self, event):
        done = super().event(event)
        if event.type() in (QEvent.Polish, QEvent.StyleChange, QEvent.FontChange):
            # The style sheet's "min-height: 0" makes the row's least height
            # its padding alone: a short column would squash its rows to that
            self.setMinimumHeight(self.sizeHint().height())
        return done

    def paintEvent(self, event):
        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        option.icon = QIcon()
        painter.drawControl(QStyle.CE_PushButtonBevel, option)  # (its fill and accent bar)
        palette = theme_manager.palette
        colour = ink = palette["text_off"]
        if self.isEnabled():
            colour, ink = palette["text"], palette["accent_text" if self.property("current") == "true" else "text_2"]
        left, size = PLACE_PAD, PLACE_ICON
        name_height, under_height = self._lines()
        top = (self.height() - name_height - under_height) // 2
        draw_icon(painter, self.icon_name, QRect(left, top + (name_height - size) // 2, size, size), ink)
        text_left = left + size + SPACE_S
        room = self.width() - text_left - PLACE_PAD
        name, under = self.shown_lines()
        painter.setPen(QColor(colour))
        painter.drawText(QRect(text_left, top, room, name_height), Qt.AlignLeft | Qt.AlignVCenter, name)
        if under:
            painter.setFont(self._small_font())
            painter.setPen(QColor(palette["text_3"] if self.isEnabled() else colour))
            painter.drawText(
                QRect(text_left, top + name_height, room, under_height), Qt.AlignLeft | Qt.AlignVCenter, under
            )
        painter.end()


class ColumnHandle(QSplitterHandle):
    """The handle of a ColumnSplitter: a line, which can be gripped two pixels
    beside it, too. Dragged, it moves; double-clicked, it asks for the
    column's usual width."""

    def mousePressEvent(self, event):
        self._grip = event.x() - self.contentsRect().x()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        # (Qt forgets those two pixels: the line would jump to the left when it is taken)
        if event.buttons() & Qt.LeftButton:
            self.moveSplitter(self.mapToParent(event.pos()).x() - self._grip)

    def mouseDoubleClickEvent(self, event):
        self.splitter().resetRequested.emit()


class ColumnSplitter(QSplitter):
    """A window's columns side by side, with a handle between them to drag one
    wider or narrower. A double-click on the handle asks for the usual width
    (``resetRequested``)."""

    resetRequested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setChildrenCollapsible(False)

    def createHandle(self):
        handle = ColumnHandle(self.orientation(), self)
        handle.setToolTip("Drag to make the column wider or narrower. Double-click for its usual width.")
        return handle


# ---------------------------------------------------------------- header ----


class HeaderDialog(QDialog):
    """The whole FITS header ``text`` of the file ``name``, as the window Image
    information has it: a table, a field to find lines in it, and all of it to copy.
    One that is no header to astropy is shown as it is."""

    def __init__(self, name, text, parent=None):
        super().__init__(parent)
        from ..ui.geometry import fit_to_screen
        from ..ui.work_window import WindowHead, closes_with_its_key

        self.setWindowTitle(f"{name} — Header")
        self._lines = header_lines(text)
        self.head = WindowHead()
        self.head.setProperty("bar", "true")
        self.head.set_subject(name)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a name or a value")
        self.search.setAccessibleName("Find a name or a value")
        self.search.setToolTip("Only the lines with this text (Ctrl+F)")
        self.search.setFixedWidth(240)
        as_search_field(self.search)
        self.search.textChanged.connect(self._show_matching)
        self.head.add_step(self.search)
        self.head.add_step("Copy all", self._copy).setToolTip("Copy the header as the file has it")
        self.table = self._as_table()
        self.nothing = empty_note("")
        self._pages = QStackedWidget()
        self._pages.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        self._pages.addWidget(self.table)
        self._pages.addWidget(self.nothing)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.head)
        layout.addWidget(self._pages, 1)
        QShortcut(QKeySequence.Find, self, self._to_the_search)
        closes_with_its_key(self)
        fit_to_screen(self, 760, 560)
        self.search.setFocus()

    def _as_table(self):
        from astropy.io import fits

        from ..ui.header_table import HeaderTable

        try:
            return HeaderTable(fits.Header.fromstring(self._lines, sep="\n"))
        except Exception as e:  # (astropy reads the value of a line when it is asked for it)
            logger.debug(f"A header is shown as it is: {e}")
        self.search.hide()
        view = QPlainTextEdit(self._lines)
        view.setObjectName("Console")
        view.setReadOnly(True)
        view.setLineWrapMode(QPlainTextEdit.NoWrap)
        return view

    def _show_matching(self, text):
        self.nothing.setText(f"No line has “{text.strip()}” in it.")
        self._pages.setCurrentIndex(0 if self.table.show_matching(text.strip()) else 1)

    def _to_the_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def _copy(self):
        QApplication.clipboard().setText(self._lines + "\n")
        toast(self, "Header copied")

    def reject(self):
        """Esc ends the search first."""
        if self.search.text():
            self.search.clear()
        else:
            super().reject()
