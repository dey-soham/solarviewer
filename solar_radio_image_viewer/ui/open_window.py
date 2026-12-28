"""
The window in which files are chosen (``open_image`` has the functions that ask
with it): a folder of this computer, with the time and the frequency of each image
in it, and at the right what is chosen, as a small picture with what its header says.

A folder of images opens as one ("Open 208 images": the first is shown, the others
are a step away), and so does one of folders named for their frequencies ("Open 48
frequencies"). A double-click goes into it.

The disk is asked on threads: for the names first, which come at once, then for the
headers of the files in sight whose names do not say when and at which frequency
they were taken. Of a disk on the network only the header of the file that is
chosen is read.
"""

import fnmatch
import logging
import os
import re
from datetime import datetime
from functools import partial
from itertools import groupby, pairwise
from typing import NamedTuple

from PyQt5.QtCore import (
    QAbstractTableModel,
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QRect,
    QRectF,
    QSettings,
    QSize,
    QStorageInfo,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt5.QtGui import QColor, QFontMetrics, QImage, QKeySequence, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QShortcut,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from ..processing.fits_io import IMAGE, SPECTRUM, is_casa_image, named_as_fits, named_as_spectrum
from ..remote.browser_parts import (
    PathBar,
    PlaceRow,
    ScrollColumn,
    breakable,
    elide_name,
    folder_name,
    folder_places,
    header_rows,
    size_text,
)
from ..utils.saved_settings import saved
from .activity import ActivityLabel
from .download_parts import ask_in_background
from .empty_canvas import Picture, picture_of
from .file_facts import Facts, by_name, day_text, facts_of, joined, of_image
from .geometry import fit_to_screen, move_alone
from .icons import as_search_field, draw_icon, set_icon
from .open_image import EVERYTHING, IMAGES, MANY_FILES, SESSIONS, copied_paths, path_from_text
from .previews import HEIGHT, WIDTH, get_ready, picture_in_small
from .recent_files import last_image_folder, recent_folders
from .styles import (
    CONTROL_HEIGHT,
    FONT_BODY,
    FONT_CAPTION,
    RADIUS,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    text_font,
    theme_manager,
)
from .widgets import ElidedLabel, as_typed, discard, foot_buttons, kicker, link_button, rule

logger = logging.getLogger(__name__)

# What a row is (with fits_io's IMAGE and SPECTRUM)
FOLDER, CASA, SESSION, REGIONS, OTHER = "folder", "casa", "session", "regions", "other"
ICONS = {
    FOLDER: "folder", CASA: "image", IMAGE: "image", SPECTRUM: "spectrum", SESSION: "app-window", REGIONS: "region",
    OTHER: "file",
}
OPENS = (CASA, IMAGE, SPECTRUM, SESSION, REGIONS)
KINDS = {IMAGES: (CASA, IMAGE, SPECTRUM), SESSIONS: (SESSION,), EVERYTHING: OPENS}  # of files, by what is asked for
NAME, TIME, FREQUENCY, SIZE, CHANGED = range(5)

SIZE_AT_FIRST = 1200, 700
LEAST = QSize(560, 400)
PLACES, DETAILS = 192, 264  # pixels: the columns at its sides
LIST_LEAST = 420  # the list has less before a column at its side goes
ROW, HEAD, FOOT = 30, 48, 52
RECENT_FOLDERS = 8
FILE = Qt.UserRole + 1
READ_AT_ONCE = 8  # headers: they come to the list so many at a time
COUNTED = 400  # folders: in so many of a list it is counted what they hold
REST_MS = 60  # a file chosen for so long is looked into: going along the list asks nothing
SLOW_MS = 300  # what takes longer is said to be going on
BESIDE = "The other"  # how the line about an image's neighbours begins
LONGEST_NAME = 60  # characters: a longer name is cut in its middle, and takes no column's place
PICTURE_AT_MOST = 30e6  # bytes of a file on the network, to be read for its picture
# The kinds of disk whose files come over the network, by the beginnings of their names
_FAR = ("nfs", "cifs", "smb", "afp", "webdav", "davfs", "ftp", "fuse.sshfs", "fuse.rclone", "fuse.gvfs")

_ROOT = QModelIndex()  # the one parent of a flat table model


# ---------------------------------------------------- what is asked of the disk


class File:
    """A row of the list: a file, or a folder."""

    __slots__ = ("name", "path", "kind", "size", "changed", "facts", "read", "holds")

    def __init__(self, name, path, kind, size, changed):
        self.name, self.path, self.kind, self.size, self.changed = name, path, kind, size, changed
        self.facts = None  # its Facts: what its name says, or once that is ``read`` its header
        self.read = False
        self.holds = ""  # of a folder: "208 images"

    def said(self):
        """What is known of it."""
        if self.facts is None:
            self.facts = Facts() if self.kind in (SESSION, OTHER) else by_name(self.path)
        return self.facts


class Listing(NamedTuple):
    """A folder as it was found on the disk."""

    folder: str
    stand_on: str  # the path in it that the arrows go on from
    files: list
    far: bool  # it is on the network


class Folder(NamedTuple):
    """What a folder opens as."""

    images: int = 0  # so many, to step through
    frequencies: tuple = ()  # MHz: there are so many of them at each of these
    shown: float = 0.0  # the one of these that is shown
    first: str = ""  # the image that is shown
    last: str = ""


class Said(NamedTuple):
    """What the column at the right says."""

    title: str
    line: str = ""
    name: str = ""
    rows: tuple = ()  # of (what, its value)
    note: str = ""  # what is the matter with it
    icon: str = "image"
    picture: tuple = ()  # the file to have the picture of: its path, and when it was changed


def look_at(path, stand_on="", opens=EVERYTHING):
    """The :class:`Listing` of the folder ``path``; for a file, of the folder it is in,
    with the file to stand on; for what is gone, of the nearest folder above it.
    ``opens``: see OpenWindow."""
    while not os.path.exists(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    if what_is(path) != FOLDER:
        path, stand_on = os.path.dirname(path), path
    return Listing(path, stand_on, list_files(path, opens), on_the_network(path))


def what_is(path):
    """FOLDER, IMAGE for a file or a CASA image, or "" if there is nothing at ``path``."""
    if not os.path.exists(path):
        return ""
    return FOLDER if os.path.isdir(path) and not is_casa_image(path) else IMAGE


def list_files(folder, opens=EVERYTHING):
    """The :class:`File` of each thing in ``folder``."""
    files = []
    with os.scandir(folder) as found:
        for entry in found:
            try:
                kind, stat = _kind(entry, opens), entry.stat()
            except OSError:
                continue  # (a link to what is gone)
            files.append(File(entry.name, entry.path, kind, stat.st_size, stat.st_mtime))
    return files


def _kind(entry, opens):
    if entry.is_dir() and not is_casa_image(entry.path):
        return FOLDER
    if entry.is_dir():
        kind = CASA
    elif named_as_fits(entry.name):
        kind = SPECTRUM if named_as_spectrum(entry.name) else IMAGE
    elif entry.name.endswith(".svsession"):
        kind = SESSION
    else:
        kind = REGIONS if opens == EVERYTHING and _program_of(entry.name) else OTHER
    return kind if kind in KINDS[opens] else OTHER


def _program_of(name):
    """The program whose region file is called ``name``, None if that is none."""
    from ..processing.region_files import program_of  # (CASA comes with it: only where it is there already)

    return program_of(name)


def on_the_network(folder):
    """Whether ``folder`` is on a disk whose files come over the network."""
    return bytes(QStorageInfo(folder).fileSystemType()).decode("ascii", "replace").lower().startswith(_FAR)


def what_it_holds(folder):
    """What is in ``folder``, in two words: "208 images", "48 folders", "empty"."""
    images = folders = files = 0
    try:
        with os.scandir(folder) as found:
            for entry in found:
                if entry.name.startswith("."):
                    continue
                if entry.is_dir():
                    folders += 1
                elif named_as_fits(entry.name):
                    images += 1
                else:
                    files += 1
    except OSError:
        return ""
    for count, one in ((images, "image"), (folders, "folder"), (files, "file")):
        if count:
            return count_text(count, one)
    return "empty"


def look_into(folder):
    """The :class:`Folder` that ``folder`` opens as: what the window does with it
    (file_navigation.what_to_open), and how many images there are then to step
    through."""
    from ..core.file_navigation import images_beside, what_to_open
    from ..processing.companions import folders_beside

    kind, first = what_to_open(folder)
    if kind != IMAGE:
        return Folder()
    images, within = images_beside(first), os.path.dirname(first)
    beside = folders_beside(first) if within != folder.rstrip("/") else []
    shown = next((mhz for mhz, path in beside if path == within), 0.0)
    return Folder(len(images), tuple(mhz for mhz, _ in beside), shown, first, images[-1])


def say_of_folder(path, holds):
    """The :class:`Said` of the folder ``path``, which opens as ``holds``."""
    name, facts = folder_name(path), facts_of(holds.first)
    times = "Time (UTC)", times_text([facts, facts_of(holds.last)])
    day = facts.date and day_text(facts.date)
    picture = _as_changed(holds.first) if facts.kind else ()
    if len(holds.frequencies) > 1:
        low, high = holds.frequencies[0], holds.frequencies[-1]
        rows = ("Frequency", f"{low:.2f} to {high:.2f} MHz"), ("Images", f"{holds.images:,} at each"), times
        return Said(f"{len(holds.frequencies)} frequencies", day or "", name, _known(rows), "", "images", picture)
    return Said(
        count_text(holds.images, "image"), joined(facts.source, day), name, _known((times,)), "", "images", picture)


def times_text(facts):
    """From when to when those files were taken of which ``facts`` say it."""
    begins = sorted(each.begins for each in facts if each.begins)
    if not begins:
        return ""
    first, last = f"{begins[0]:%H:%M:%S}", f"{begins[-1]:%H:%M:%S}"
    if begins[0].date() != begins[-1].date():
        first, last = (f"{day_text(when, short=True)}, {when:%H:%M}" for when in (begins[0], begins[-1]))
    return first if first == last else f"{first} to {last}"


def say_of_files(files):
    """The :class:`Said` of several ``files``, by what is known of them."""
    sources = {file.said().source for file in files}
    return Said(
        count_text(len(files), one_of(files)), sources.pop() if len(sources) == 1 else "", "",
        _known((
            ("Time (UTC)", times_text([file.said() for file in files])),
            ("Together", size_text(sum(file.size for file in files if file.kind != CASA))),
        )), "", "images")


def _as_changed(path):
    """``path``, and when it was changed: its picture is that of the file as it was then."""
    try:
        return path, os.stat(path).st_mtime_ns
    except OSError:
        return path, 0


def say_of_file(file):
    """The :class:`Said` of ``file``, by its header."""
    about = (("File", size_text(file.size)) if file.kind != CASA else ("File", "CASA image"), ("Changed", full_day(file.changed)))
    if file.kind == SESSION:
        return _say_of_session(file, about)
    if file.kind == REGIONS:
        return Said(file.name, f"Regions, as {_program_of(file.name)} writes them", "", about, "", "region")
    if file.kind == OTHER:
        note = "SolarViewer does not open files of this kind."
        if _begins_as_fits(file.path):
            note = "This is a FITS file by its contents. SolarViewer opens it once its name ends in .fits."
        return Said(file.name, "", "", about, note, "file")
    facts, header, note = facts_of(file.path), None, ""
    try:
        header = _header_of(file)
    except Exception as e:  # (a header can hold anything, and a file what is none)
        logger.info(f"The header of {file.path} could not be read: {e}")
        note = "Its header could not be read."
    if header is not None and file.kind == CASA:
        facts = of_image(file.path, header)
    if header is not None and not facts.kind:
        note = "There is no image in it."
    day = facts.date and day_text(facts.date)
    return Said(
        facts.clock or file.name, joined(facts.source, day), file.name if facts.clock else "",
        (*(_of_header(header, facts) if header is not None else ()), *about), note,
        ICONS[facts.kind or file.kind], () if note else _as_changed(file.path))


def _begins_as_fits(path):
    try:
        with open(path, "rb") as contents:
            return contents.read(9) == b"SIMPLE  ="
    except OSError:
        return False


def _header_of(file):
    from astropy.io.fits import Header

    from ..processing.image_meta import casa_header, image_header

    return Header.fromstring(casa_header(file.path)) if file.kind == CASA else image_header(file.path)


def _of_header(header, facts):
    """What a header says, but for the time and the frequency."""
    from ..processing.stokes import unit_name

    said = {what: value for what, value, _ in header_rows(header.tostring())}
    size = " × ".join(f"{pixels:,}" for pixels in facts.size)
    return _known((
        ("Telescope", said.get("Telescope")),
        ("Stokes", ", ".join(facts.stokes)),
        ("Unit", unit_name(said.get("Unit"))),
        ("Beam", said.get("Beam")),
        ("Pixels" if facts.kind == IMAGE else "Samples", size),
    ))


def _say_of_session(file, about):
    from ..core.session import SUFFIX, Files, SessionError, images_in, read_session, summary

    name = file.name[: -len(SUFFIX)]
    try:
        session = read_session(file.path)
    except SessionError as e:
        return Said(name, "Session", "", about, str(e), "app-window")
    files = Files(os.path.dirname(file.path))  # (they may have been moved with it)
    first = next((str(files.find(image)) for image in images_in(session) if not image.get("server")), "")
    return Said(name, joined("Session", summary(session)), "", about, "", "app-window", first and _as_changed(first))


def one_of(files):
    """What each of ``files`` can be called."""
    return "image" if all(file.kind in (CASA, IMAGE) for file in files) else "file"


def _known(rows):
    return tuple((what, value) for what, value in rows if value)


def count_text(count, one):
    return f"{count:,} {one if count == 1 else one + 's'}"


def full_day(stamp):
    then = datetime.fromtimestamp(stamp)
    return f"{day_text(then, short=True)}, {then:%H:%M}"


def short_day(stamp):
    """The time ``stamp`` as the list has room for: "14:20" of today, "31 Oct" of this
    year, else "31 Oct 2025"."""
    then, now = datetime.fromtimestamp(stamp), datetime.now()
    if then.date() == now.date():
        return f"{then:%H:%M}"
    return day_text(then, short=True)[: -5 if then.year == now.year else None]


# ----------------------------------------------------------------- the list


class FileList(QAbstractTableModel):
    """The files of a folder as rows, the folders first."""

    HEADERS = "Name", "Time (UTC)", "Frequency", "Size", "Changed"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.files = []  # all there are in the folder
        self.rows = []  # those shown, in order
        self.order = NAME, False  # by which column, and whether from the last to the first
        self.letters = ""  # what the names shown have in them
        self.every = False  # also the files that do not open
        self.hidden = False  # also those whose names begin with a dot
        self.days = False  # the images are of several days: the times say which
        self.taken = True  # they were taken at a time and a frequency, for which there are columns
        self._widest = None  # what the columns have room for, once that was asked

    # (QAbstractTableModel)
    def rowCount(self, parent=_ROOT):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=_ROOT):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        return self.HEADERS[section] if orientation == Qt.Horizontal and role == Qt.DisplayRole else None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        file, column = self.rows[index.row()], index.column()
        if role == FILE:
            return file
        if role == Qt.DisplayRole:
            return self._text(file, column)
        if role == Qt.ToolTipRole and column in (NAME, CHANGED):
            return as_typed(file.name) if column == NAME else full_day(file.changed)
        return None

    def _text(self, file, column):
        if column == NAME:
            return file.name
        if column == SIZE:
            return file.holds if file.kind == FOLDER else "" if file.kind == CASA else size_text(file.size)
        if column == CHANGED:
            return short_day(file.changed)
        facts = file.said()
        if column == FREQUENCY:
            return facts.source
        if facts.begins is None:
            return "" if facts.day is None else day_text(facts.day, short=True)
        day = f"{day_text(facts.begins, short=True)[:-5]}, " if self.days else ""
        return day + facts.clock.replace(" UTC", "")

    def sort(self, column, order=Qt.AscendingOrder):
        self.order = column, order == Qt.DescendingOrder
        self.layoutAboutToBeChanged.emit()
        before = self.persistentIndexList()
        held = [(self.rows[index.row()], index.column()) for index in before]
        self._sort()
        places = {id(file): row for row, file in enumerate(self.rows)}
        self.changePersistentIndexList(before, [self.index(places[id(file)], column) for file, column in held])
        self.layoutChanged.emit()

    # (its own)
    def show(self, files=None):
        """Show ``files``, or those there are as the filter and the menu say now."""
        self.beginResetModel()
        if files is not None:
            self.files = files
        self.rows = [file for file in self.files if self._shown(file)]
        self._sort()
        self._widest = None
        self.endResetModel()

    def _shown(self, file):
        if not (self.hidden or not file.name.startswith(".")) or not (self.every or file.kind != OTHER):
            return False
        letters, name = self.letters.lower(), file.name.lower()
        return fnmatch.fnmatchcase(name, f"*{letters}*") if set(letters) & set("*?") else letters in name

    def left_out(self):
        """How many files that do not open are not shown."""
        return 0 if self.every else sum(file.kind == OTHER and not file.name.startswith(".") for file in self.files)

    def _sort(self):
        column, backwards = self.order
        # (what has no time, or no frequency, stands last whichever way they go)
        known = {
            NAME: lambda file: (0, ()),
            TIME: lambda file: self._time(file),
            FREQUENCY: lambda file: _place_of(file.said().source),
            SIZE: lambda file: (0, (0 if file.kind == FOLDER else file.size,)),
            CHANGED: lambda file: (0, (file.changed,)),
        }[column]
        self.rows.sort(key=lambda file: file.name.lower(), reverse=backwards and column == NAME)
        if column != NAME:
            self.rows.sort(key=lambda file: known(file)[1], reverse=backwards)
            self.rows.sort(key=lambda file: known(file)[0])
        self.rows.sort(key=lambda file: file.kind != FOLDER)

    @staticmethod
    def _time(file):
        facts = file.said()
        when = facts.begins or (facts.day and datetime(facts.day.year, facts.day.month, facts.day.day))
        return (1, ()) if when is None else (0, (when,))

    def row_of(self, path):
        return next((row for row, file in enumerate(self.rows) if file.path == path), None)

    def know(self, answers):
        """The headers of some files were read: ``answers`` has (File, its Facts)."""
        for file, facts in answers:
            file.read = True
            if facts.kind or facts.begins or facts.source:
                file.facts = facts
                file.kind = facts.kind if facts.kind and file.kind != CASA else file.kind
        self.look_at_days()
        self._widest = None
        self.tell(TIME, FREQUENCY)

    def look_at_days(self):
        """Whether the times are of more than one day (of the first, the last, and some
        between: the names say it)."""
        files = [file for file in self.files if file.kind in (CASA, IMAGE, SPECTRUM)]
        some = files[:: max(1, len(files) // 50)] + files[-1:]
        self.days = len({file.said().date for file in some if file.said().begins}) > 1

    def widest(self):
        """What each column has to have room for, "" if none of the files has anything to
        say in it. (Of 10,000 not to be asked again for each size of the window.)"""
        self._widest = self._widest or self._look_for_widest()
        return self._widest

    def _look_for_widest(self):
        # (Those the filter leaves out count, but for their names: the columns do not come
        # and go while it is typed)
        kinds = {file.kind for file in self.files}
        taken = self.taken and bool(kinds & {CASA, IMAGE, SPECTRUM})
        time = "28 Mar, 28:28:28" if self.days else "28:28–28:28" if SPECTRUM in kinds else "Time (UTC)"
        at_one = taken or self.taken and any(file.said().source for file in self.files)  # (folders say theirs)
        this_year = datetime(datetime.now().year, 1, 1).timestamp()
        older = any(file.changed < this_year for file in self.files)
        return {
            NAME: max((file.name for file in self.rows), key=len, default="")[:LONGEST_NAME],
            TIME: time if taken else "", FREQUENCY: "888.88 MHz" if at_one else "",
            SIZE: "8,888 images" if FOLDER in kinds else "888.8 MB",
            CHANGED: "28 Mar 2028" if older else "Changed ↓",
        }

    def tell(self, first, last):
        if self.rows:
            self.dataChanged.emit(self.index(0, first), self.index(len(self.rows) - 1, last))


def _place_of(source):
    """Where a frequency ("110.74 MHz"), or an instrument, stands among others."""
    number = re.match(r"[\d.]+(?=.* MHz)", source)
    return (0, (float(number[0]), "")) if number else (0, (float("inf"), source)) if source else (1, ())


class _Head(QHeaderView):
    """The names of the columns, with an arrow at the one they are sorted by."""

    def __init__(self, parent):
        super().__init__(Qt.Horizontal, parent)
        self.setSectionsClickable(True)
        self.setHighlightSections(False)
        self.setSortIndicatorShown(True)
        self.setStretchLastSection(False)
        self.setMinimumSectionSize(40)
        self.setMouseTracking(True)

    def sizeHint(self):
        return QSize(super().sizeHint().width(), ROW + 2)

    def paintSection(self, painter, rect, column):
        painter.save()
        palette, font = theme_manager.palette, text_font(FONT_CAPTION)
        sorted_by = self.sortIndicatorSection() == column
        painter.setFont(font)
        painter.setPen(QColor(palette["text_2" if sorted_by else "text_3"]))
        inside, text = _inside(rect, column), self.model().headerData(column, Qt.Horizontal)
        painter.drawText(inside, Qt.AlignLeft | Qt.AlignVCenter, text)
        if sorted_by:
            name = "chevron-down" if self.sortIndicatorOrder() == Qt.DescendingOrder else "chevron-up"
            left = inside.left() + QFontMetrics(font).horizontalAdvance(text) + 2
            draw_icon(painter, name, QRect(left, inside.center().y() - 6, 14, 14), palette["text_2"])
        painter.restore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.fillRect(0, self.height() - 1, self.width(), 1, QColor(theme_manager.palette["line"]))


def _inside(rect, column):
    """The part of a cell its text has: the ends of a row are round."""
    return rect.adjusted(SPACE_L if column == NAME else 0, 0, -SPACE_M, 0)


class _Cell(QStyledItemDelegate):
    """Paints a cell: the name with its icon, what else there is in quieter colours."""

    def sizeHint(self, option, index):
        return QSize(80, ROW)

    def paint(self, painter, option, index):
        palette, column, file = theme_manager.palette, index.column(), index.data(FILE)
        chosen = bool(option.state & QStyle.State_Selected)
        opens, there = file.kind != OTHER, bool(option.state & QStyle.State_Enabled)
        rect, text = _inside(option.rect, column), index.data() or ""
        font = text_font(FONT_BODY)
        metrics = QFontMetrics(font)
        painter.save()
        painter.setFont(font)
        if column == NAME:
            ink = "accent_text" if chosen else "text_2" if file.kind == FOLDER else "text_3"
            place = QRect(rect.left(), rect.center().y() - 7, 16, 16)
            table = file.kind == FOLDER and file.name.lower().endswith(".ms")  # (a Measurement Set)
            draw_icon(painter, "table" if table else ICONS[file.kind], place, palette[ink if there else "text_off"])
            rect.setLeft(rect.left() + 16 + SPACE_S)
            text = elide_name(text, metrics, rect.width())
        else:
            text = metrics.elidedText(text, Qt.ElideRight, rect.width())
        ink = ("text" if opens else "text_3") if column == NAME else "text_2" if column < SIZE or chosen else "text_3"
        painter.setPen(QColor(palette[ink if there else "text_off"]))
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.restore()


class _View(QTreeView):
    """The list. Enter and a double-click open a row, Backspace goes to the folder
    above, and a path can be typed at once."""

    opened = pyqtSignal(object)  # a File
    confirmed = pyqtSignal()  # Enter, with nothing chosen
    upRequested = pyqtSignal()
    typed = pyqtSignal(str)  # the beginning of a path

    def __init__(self, several):
        super().__init__()
        self.setObjectName("FileList")
        self.setHeader(_Head(self))
        self.setItemDelegate(_Cell(self))
        self.setRootIsDecorated(False)
        self.setItemsExpandable(False)
        self.setIndentation(0)
        self.setUniformRowHeights(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection if several else QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setFrameShape(QFrame.NoFrame)
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setAccessibleName("Files")
        self.doubleClicked.connect(lambda index: self.opened.emit(index.data(FILE)))
        self._under = -1  # the row under the pointer
        self._by_keys = False  # the keys were used last: the row they stand on is outlined

    def setModel(self, model):
        super().setModel(model)
        self.header().setSectionResizeMode(NAME, QHeaderView.Stretch)
        for column in (TIME, FREQUENCY, SIZE, CHANGED):
            self.header().setSectionResizeMode(column, QHeaderView.Fixed)
        model.modelReset.connect(self.fit_columns)
        self.fit_columns()

    def fit_columns(self):
        """Each column as wide as what it holds. Where the names would be cut, those that
        say least go: when the files were changed, then how large they are."""
        model, metrics = self.model(), QFontMetrics(text_font(FONT_BODY))
        widest = model.widest()
        name = SPACE_L + 16 + SPACE_S + metrics.horizontalAdvance(widest[NAME]) + SPACE_L
        room = self.viewport().width() - name
        for column in (TIME, FREQUENCY, SIZE, CHANGED):
            text = widest[column]
            width = metrics.horizontalAdvance(text) + SPACE_L
            room -= width if text else 0
            self.header().resizeSection(column, width)
            gives_way = column in (SIZE, CHANGED) and room < 0 and column != model.order[0]
            self.setColumnHidden(column, gives_way or not text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_columns()

    def drawRow(self, painter, option, index):
        row, chosen = index.row(), self.selectionModel().isRowSelected(index.row(), index.parent())
        if chosen or row == self._under:
            palette = theme_manager.palette
            shape = QPainterPath()
            shape.addRoundedRect(QRectF(SPACE_S, option.rect.top(), self.viewport().width() - 2 * SPACE_S, ROW), RADIUS, RADIUS)
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.fillPath(shape, QColor(palette["accent_soft" if chosen else "fill"]))
            painter.restore()
        super().drawRow(painter, option, index)
        if self._by_keys and index == self.currentIndex().siblingAtColumn(NAME) and not chosen and self.hasFocus():
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor(theme_manager.palette["edge"]), 1))
            painter.drawRoundedRect(
                QRectF(SPACE_S + 0.5, option.rect.top() + 0.5, self.viewport().width() - 2 * SPACE_S - 1, ROW - 1), RADIUS, RADIUS)
            painter.restore()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        # (not by the event's reason: a dialog that opens says it was Tab)
        self._by_keys = self._by_keys or self.window().testAttribute(Qt.WA_KeyboardFocusChange)

    def mousePressEvent(self, event):
        self._by_keys = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        self._go_under(self.indexAt(event.pos()).row())
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._go_under(-1)
        super().leaveEvent(event)

    def _go_under(self, row):
        if row != self._under:
            self._under = row
            self.viewport().update()

    def rows_chosen(self):
        """The rows chosen, in order (Qt's selectedRows needs 0.3 s for 10,000)."""
        parts = self.selectionModel().selection()
        return sorted({row for part in parts for row in range(part.top(), part.bottom() + 1)})

    def selectAll(self):
        """(Ctrl+A.) All that opens, but for the folders: one is opened by itself."""
        model, chosen = self.model(), QItemSelection()
        opens = [row for row, file in enumerate(model.rows) if file.kind in OPENS]
        if not opens or self.selectionMode() != QAbstractItemView.ExtendedSelection:
            return
        for _, together in groupby(enumerate(opens), lambda numbered: numbered[1] - numbered[0]):
            rows = [row for _, row in together]
            chosen.select(model.index(rows[0], NAME), model.index(rows[-1], CHANGED))
        self.selectionModel().select(chosen, QItemSelectionModel.ClearAndSelect)

    def keyPressEvent(self, event):
        key, held = event.key(), event.modifiers() & ~Qt.KeypadModifier
        chosen = self.rows_chosen()
        self._by_keys = True
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if len(chosen) == 1 and not held:
                self.opened.emit(self.model().rows[chosen[0]])
            else:
                self.confirmed.emit()
        elif key == Qt.Key_Backspace and not held:
            self.upRequested.emit()
        elif event.text() in ("/", "~"):
            self.typed.emit(event.text())
        elif key in (Qt.Key_Down, Qt.Key_Up) and not chosen and not held and self.currentIndex().isValid():
            # (the first press chooses the row it stands on, or the first)
            self.setCurrentIndex(self.currentIndex())
            self.selectionModel().select(
                self.currentIndex(), QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        else:
            super().keyPressEvent(event)


# --------------------------------------------------------- what stands beside it


class _Place(PlaceRow):
    """A place, also for the keys."""

    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        self.setFocusPolicy(Qt.TabFocus)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):  # (else it would press the window's main button)
            self.click()
        else:
            super().keyPressEvent(event)


class _Places(QFrame):
    """The folders to go to at once: the home folder and those pinned, and those
    images were opened from."""

    chosen = pyqtSignal(str)
    unpinned = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("Sidebar")
        self.setFixedWidth(PLACES)
        column = QVBoxLayout(self)
        column.setContentsMargins(SPACE_S, SPACE_L, 0, SPACE_S)
        self._scroll = ScrollColumn(SPACE_S)
        self._scroll.column.setSpacing(2)
        column.addWidget(self._scroll)
        self.rows = []

    def show_folders(self, home, pinned, recent, current):
        column = self._scroll.column
        while column.count():
            widget = column.takeAt(0).widget()
            if widget is not None:
                discard(widget)
        self.rows = []
        for heading, folders in (("Places", [home, *pinned]), ("Recent", recent)):
            if not folders:
                continue
            title = kicker(heading)
            title.setContentsMargins(SPACE_S, SPACE_L if self.rows else 0, 0, SPACE_XS)
            column.addWidget(title)
            for path, (where, where_end) in zip(folders, folder_places(folders)):
                at_home = path == home and heading == "Places"
                row = _Place(
                    "house" if at_home else "folder", "Home" if at_home else folder_name(path), path, path == current,
                    where="" if at_home else where, where_end=where_end)
                row.clicked.connect(partial(self.chosen.emit, path))
                if heading == "Places" and not at_home:
                    row.setContextMenuPolicy(Qt.CustomContextMenu)
                    row.customContextMenuRequested.connect(partial(self._menu, row, path))
                column.addWidget(row)
                self.rows.append(row)
        column.addStretch()

    def _menu(self, row, path, place):
        menu = QMenu(row)
        menu.addAction("Unpin from Places", partial(self.unpinned.emit, path))
        menu.exec_(row.mapToGlobal(place))
        menu.deleteLater()


class _Details(QFrame):
    """What is chosen: its picture, when it was taken and at which frequency, and
    what else its header says."""

    def __init__(self):
        super().__init__()
        self.setObjectName("Inspector")
        self.setFixedWidth(DETAILS)
        column = QVBoxLayout(self)
        column.setContentsMargins(SPACE_L, SPACE_L, 0, SPACE_S)
        self._scroll = ScrollColumn(SPACE_L)
        column.addWidget(self._scroll)
        inside = self._scroll.column
        inside.setSpacing(SPACE_M)
        self.picture = Picture(None, "image")
        self.picture.setFixedHeight(round((DETAILS - 2 * SPACE_L) * HEIGHT / WIDTH))
        inside.addWidget(self.picture)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title, self.line, self.name = QLabel(), QLabel(), QLabel()
        for label, role in ((self.title, "Heading"), (self.line, "SecondaryText"), (self.name, "Caption")):
            label.setObjectName(role)
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            words.addWidget(label)
        inside.addLayout(words)
        self.note = QLabel()
        self.note.setObjectName("SecondaryText")
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.PlainText)
        inside.addWidget(self.note)
        self._line = rule()
        inside.addWidget(self._line)
        self._table = QWidget()
        self.grid = QGridLayout(self._table)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(SPACE_M)
        self.grid.setVerticalSpacing(SPACE_XS)
        self.grid.setColumnMinimumWidth(0, 72)
        self.grid.setColumnStretch(1, 1)
        inside.addWidget(self._table)
        inside.addStretch()
        self.say(None)

    def say(self, said, hint="Choose a file to see what it is."):
        """Show ``said``; None: nothing is chosen, and the ``hint`` says how to."""
        self.said = said
        for part in (self.picture, self.title, self.name, self._line, self._table):
            part.setVisible(said is not None)
        said = said or Said("", hint)
        self.title.setText(breakable(said.title))
        for label, text in ((self.line, said.line), (self.name, breakable(said.name)), (self.note, said.note)):
            label.setText(text)
            label.setVisible(bool(text))
        while self.grid.count():
            discard(self.grid.takeAt(0).widget())
        for row, (what, value) in enumerate(said.rows):
            for column, (text, role) in enumerate(((what, "Label"), (value, ""))):
                label = QLabel(text)
                label.setObjectName(role)
                label.setTextFormat(Qt.PlainText)
                label.setWordWrap(bool(column))
                self.grid.addWidget(label, row, column, Qt.AlignTop)
        self._line.setVisible(bool(said.rows))

    def show_picture(self, image, name=""):
        self.picture.show_image(image, name)


# ---------------------------------------------------------------- the window


class OpenWindow(QDialog):
    """See the module. ``start`` is the folder to show first, or a file in it.

    ``opens`` is what is asked for: IMAGES, SESSIONS or EVERYTHING of ui/open_image.py,
    with which a folder of images may be chosen as one thing. ``several`` files may be.
    ``chosen`` has the paths after ``exec_`` has returned ``Accepted``."""

    _pictures = {}  # (path, when it was changed) -> QImage or None, for as long as the program runs

    def __init__(self, parent, title="Open", start="", opens=IMAGES, several=True):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setModal(True)
        self.setAcceptDrops(True)
        self.setMinimumSize(LEAST)
        size = saved("windows/open", QSize())
        fit_to_screen(self, *((size.width(), size.height()) if size.isValid() else SIZE_AT_FIRST))
        self.opens = opens
        self.whole = opens == EVERYTHING
        self.chosen = []
        self.folder = ""
        self.far = False  # it is on the network
        self._listing = True  # what is in the folder is not known yet
        self._back = []  # the folders come from
        self._asked = {}  # what a thread was last asked for each purpose
        self._left = False  # it was closed: nothing is asked any more
        self._inside = {}  # a folder -> what it opens as, of those that were looked into
        self._build(several)
        start = os.path.abspath(start or last_image_folder() or os.path.expanduser("~"))
        if named_as_fits(start):
            self.go_to(os.path.dirname(start), stand_on=start)
        else:
            self.go_to(start)

    # ------------------------------------------------------------ what it is made of
    def _build(self, several):
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(self._build_head())
        middle = QHBoxLayout()
        middle.setSpacing(0)
        self.places = _Places()
        self.places.chosen.connect(self.go_to)
        self.places.unpinned.connect(self._pin)
        middle.addWidget(self.places)
        self.model = FileList(self)
        self.model.order = saved("open_window/sorted_by", NAME) % len(FileList.HEADERS), saved("open_window/backwards", False)
        self.model.every = saved("open_window/all_files", False) and self.opens != SESSIONS
        self.model.taken = self.opens != SESSIONS
        self.model.hidden = saved("open_window/hidden_files", False)
        self.view = _View(several)
        self.view.setModel(self.model)
        self.view.header().setSortIndicator(
            self.model.order[0], Qt.DescendingOrder if self.model.order[1] else Qt.AscendingOrder)
        self.view.setSortingEnabled(True)
        self.view.header().sortIndicatorChanged.connect(self._sorted)
        self.view.opened.connect(self.open_file)
        self.view.confirmed.connect(self._confirm)
        self.view.upRequested.connect(self.go_up)
        self.view.typed.connect(self.path_bar.start_editing)
        self.view.customContextMenuRequested.connect(self._list_menu)
        self.view.selectionModel().selectionChanged.connect(lambda *_: self._settle())
        middle.addWidget(self.view, 1)
        self.details = _Details()
        middle.addWidget(self.details)
        whole.addLayout(middle, 1)
        whole.addWidget(self._build_foot())

        # What an empty list says, and how to see more
        self.empty = QWidget(self.view)
        column = QVBoxLayout(self.empty)
        column.setSpacing(SPACE_S)
        self.empty_text = QLabel()
        self.empty_text.setObjectName("Label")
        self.empty_text.setAlignment(Qt.AlignCenter)
        self.empty_text.setWordWrap(True)
        self.empty_text.setTextFormat(Qt.PlainText)
        self.empty_link = link_button("Show all files", lambda: self._show_all(True))
        self.empty_link.setAutoDefault(False)
        column.addWidget(self.empty_text)
        column.addWidget(self.empty_link, 0, Qt.AlignHCenter)
        self.waiting = ActivityLabel("Listing the files…", self.view)
        for part in (self.empty, self.waiting):
            part.hide()

        self._resting = QTimer(self)  # what is chosen is looked into once it has been for a moment
        self._resting.setSingleShot(True)
        self._resting.setInterval(REST_MS)
        self._resting.timeout.connect(self._look_at_it)
        self._scrolled = QTimer(self)  # and the headers of what is in sight
        self._scrolled.setSingleShot(True)
        self._scrolled.setInterval(REST_MS)
        self._scrolled.timeout.connect(self._read_headers)
        self.view.verticalScrollBar().valueChanged.connect(lambda _value: self._scrolled.start())
        self._slow = QTimer(self)
        self._slow.setSingleShot(True)
        self._slow.setInterval(SLOW_MS)
        self._slow.timeout.connect(self._say_it_goes_on)
        for keys, slot in (
            ("Ctrl+L", self.path_bar.start_editing), ("Alt+Left", self.go_back), ("Alt+Up", self.go_up),
            ("Ctrl+F", self._to_filter), ("F5", self.list_again), ("Ctrl+V", self._paste), ("Ctrl+Return", self.go),
        ):
            QShortcut(QKeySequence(keys), self, lambda slot=slot: slot())

    def _build_head(self):
        head = QFrame()
        head.setObjectName("WindowHead")
        head.setProperty("bar", "true")
        head.setFixedHeight(HEAD)
        row = QHBoxLayout(head)
        row.setContentsMargins(SPACE_M, 0, SPACE_M, 0)
        row.setSpacing(SPACE_XS)
        self.back_button = self._tool("arrow-left", "Back", "Alt+Left", self.go_back)
        self.up_button = self._tool("arrow-up", "The folder above", "Alt+Up", self.go_up)
        row.addWidget(self.back_button)
        row.addWidget(self.up_button)
        self.path_bar = PathBar()
        self.path_bar.pathChosen.connect(self._to_crumb)
        self.path_bar.pathEntered.connect(self._enter_path)
        self.path_bar.textTyped.connect(self._complete)
        self.path_bar.editingLeft.connect(lambda: self.view.setFocus(Qt.OtherFocusReason))
        row.addWidget(self.path_bar, 1)
        row.addSpacing(SPACE_XS)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter by name")
        self.filter_edit.setToolTip("Show the names that have these letters in them. * stands for anything (Ctrl+F)")
        as_search_field(self.filter_edit)
        self.filter_edit.setFixedWidth(180)
        self.filter_edit.textChanged.connect(self._filter)
        self.filter_edit.returnPressed.connect(self._to_first)
        row.addWidget(self.filter_edit)
        self.options_button = self._tool("settings-2", "What is listed", "", self._options)
        row.addWidget(self.options_button)
        return head

    def _tool(self, name, tip, keys, slot):
        button = QToolButton()
        button.setAutoRaise(True)
        button.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
        button.setToolTip(f"{tip} ({keys})" if keys else tip)
        button.setAccessibleName(tip)
        set_icon(button, name)
        button.clicked.connect(lambda: slot())
        return button

    def _build_foot(self):
        foot = QFrame()
        foot.setObjectName("WorkFoot")
        foot.setFixedHeight(FOOT)
        row = QHBoxLayout(foot)
        row.setContentsMargins(SPACE_L, 0, SPACE_L, 0)
        row.setSpacing(SPACE_S)
        self.will = ElidedLabel(role="Label", mode=Qt.ElideRight)
        row.addWidget(self.will, 1)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setObjectName("GhostButton")
        self.cancel_button.clicked.connect(self.reject)
        self.open_button = QPushButton("Open")
        self.open_button.setObjectName("PrimaryButton")
        self.open_button.clicked.connect(self.go)
        for button in (self.cancel_button, self.open_button):
            row.addWidget(button)
        self.open_button.setDefault(True)
        foot_buttons(self.cancel_button, self.open_button)
        return foot

    # -------------------------------------------------------------- where it is
    def go_to(self, folder, stand_on="", back=True):
        """Show ``folder``. ``stand_on``: the path in it that the arrows go on from."""
        folder = os.path.abspath(folder)
        if back and self.folder and folder != self.folder:
            self._back.append(self.folder)
        self._be_in(folder)
        self.filter_edit.blockSignals(True)
        self.filter_edit.clear()
        self.filter_edit.blockSignals(False)
        self.model.letters = ""
        self.model.show([])
        self._list(stand_on)
        self.view.setFocus(Qt.OtherFocusReason)

    def _be_in(self, folder):
        self.folder = folder
        self.path_bar.set_path(folder, os.path.split, os.sep)
        self.back_button.setEnabled(bool(self._back))
        self.up_button.setEnabled(os.path.dirname(folder) != folder)
        self._show_places()

    def _list(self, stand_on="", chosen=()):
        self._say_in_list(None)
        self._listing = True
        self._ask("list", chosen, partial(look_at, self.folder, stand_on, self.opens), self._listed)
        self._settle()

    def _listed(self, chosen, listed):
        self._listing = False
        if isinstance(listed, Exception):
            why = getattr(listed, "strerror", None) or listed
            self._say_in_list(self.empty, f"This folder could not be read: {why}.")
            self._inside[self.folder] = Folder()
            self._settle()
            return
        folder, stand_on, files, self.far = listed
        if folder != self.folder:  # (it is gone, or that was a file)
            self._be_in(folder)
        self.model.show(files)
        self._look_empty()
        self._choose(chosen)
        row = self.model.row_of(stand_on)
        place = self.model.index(row or 0, 0)
        self.view.selectionModel().setCurrentIndex(place, QItemSelectionModel.NoUpdate)
        if row is not None:
            self.view.scrollTo(place, QAbstractItemView.PositionAtCenter)
        self._settle()
        self._scrolled.start()
        self._ask("names", folder, lambda: [file.said() for file in files], self._named)
        folders = [file for file in files if file.kind == FOLDER][:COUNTED]
        if folders and not self.far:
            self._ask("count", folder, lambda: [what_it_holds(file.path) for file in folders], partial(self._counted, folders))

    def _named(self, _folder, _facts):
        """What the names say has been read of all files: to sort them by it does not
        hold the window up now."""
        self._ask("ready", "", get_ready, lambda *_: None)
        self.model.look_at_days()
        self.view.fit_columns()
        self.view.viewport().update()

    def _choose(self, paths):
        """Have the files at ``paths`` chosen that are in the list."""
        for row in map(self.model.row_of, paths):
            if row is not None:
                self.view.selectionModel().select(
                    self.model.index(row, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)

    def _say_it_goes_on(self):
        """The disk takes its time: say what is waited for."""
        if self._listing:
            self._say_in_list(self.waiting)
        else:
            self.will.setFullText("Looking into the folder…")

    def _counted(self, folders, _folder, counts):
        if not isinstance(counts, Exception):
            for file, holds in zip(folders, counts):
                file.holds = holds
            self.model.tell(SIZE, SIZE)

    def go_back(self):
        if self._back:
            here = self.folder
            self.go_to(self._back.pop(), stand_on=here, back=False)

    def go_up(self):
        if os.path.dirname(self.folder) != self.folder:
            self.go_to(os.path.dirname(self.folder), stand_on=self.folder)

    def _to_crumb(self, folder):
        """A folder of the path was clicked: the one come from is stood on."""
        rest = os.path.relpath(self.folder, folder)
        self.go_to(folder, stand_on="" if rest == "." else os.path.join(folder, rest.split(os.sep)[0]))

    def list_again(self):
        """The folder as it is now."""
        self._inside.clear()
        self._list(chosen=[file.path for file in self.files_chosen()])

    def _show_places(self):
        home = os.path.expanduser("~")
        recent = [folder for folder in recent_folders() if folder != home][:RECENT_FOLDERS]
        self.places.show_folders(home, self._pinned(), recent, self.folder)
        # (Tab goes as the eye does: the head, the places, the files, the foot)
        for before, after in pairwise([
            self.back_button, self.up_button, self.filter_edit, self.options_button, *self.places.rows, self.view,
            self.cancel_button, self.open_button,
        ]):
            self.setTabOrder(before, after)

    @staticmethod
    def _pinned():
        """The folders of this computer pinned here, or in the browser of a server's files."""
        value = QSettings("SolarViewer", "SolarViewer").value("remote_browser/places/local", [])
        return [str(path) for path in ([value] if isinstance(value, str) else value or [])]

    def _pin(self, folder):
        """Pin ``folder``, or take it from the places if it is among them."""
        pinned = self._pinned()
        pinned = [path for path in pinned if path != folder] if folder in pinned else [*pinned, folder]
        QSettings("SolarViewer", "SolarViewer").setValue("remote_browser/places/local", pinned)
        self._show_places()

    # ------------------------------------------------------------ a path typed
    def _enter_path(self, text):
        """The path typed, or pasted, is that of a folder: go there. Of a file: open it."""
        path = os.path.abspath(os.path.join(self.folder, path_from_text(text)))
        self._ask("path", (text, path), partial(what_is, path), self._enter)

    def _enter(self, asked, found):
        text, path = asked
        if not found or isinstance(found, Exception):
            self.path_bar.start_editing(text)
            self.path_bar.show_note("There is no such file or folder.")
        elif found == FOLDER:
            self.go_to(path)
        else:
            self._take([path])

    def _complete(self, text):
        """Offer the folders that the path typed so far can go on with."""
        head, partly = os.path.split(text)
        head = head if not head or head.endswith(os.sep) else head + os.sep
        within = os.path.join(self.folder, os.path.expanduser(head))

        def look():
            with os.scandir(within) as found:
                return sorted(
                    entry.name for entry in found
                    if entry.name.lower().startswith(partly.lower()) and entry.is_dir()
                    and (partly.startswith(".") or not entry.name.startswith(".")))[:200]

        def offer(_asked, names):
            self.path_bar.set_suggestions(text, head, [] if isinstance(names, Exception) else names)

        self._ask("complete", text, look, offer)

    def _paste(self):
        paths = copied_paths()
        if paths:
            self._enter_path(paths[0])

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        """What is dropped here is shown where it is."""
        path = next(url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile())
        event.acceptProposedAction()
        self.go_to(path)

    # --------------------------------------------------------- what is listed
    def _filter(self, letters):
        self.model.letters = letters.strip()
        self._show_again()

    def _show_again(self):
        chosen = [file.path for file in self.files_chosen()]
        self.model.show()
        self._choose(chosen)
        self.view.selectionModel().setCurrentIndex(self.model.index(0, 0), QItemSelectionModel.NoUpdate)
        self._look_empty()
        self._settle()
        self._scrolled.start()

    def _look_empty(self):
        """What the list says if there is nothing in it."""
        if self.model.rows:
            self._say_in_list(None)
            return
        others = self.model.left_out()
        if self.model.letters:
            text = f"No name here has “{self.model.letters}” in it."
        elif others and self.opens == SESSIONS:
            text, others = "There is no session here.", 0
        elif others:
            text = f"Nothing here that SolarViewer opens.\nThere {'is' if others == 1 else 'are'} {count_text(others, 'other file')}."
        else:
            text = "This folder is empty."
        self._say_in_list(self.empty, text, bool(others) and not self.model.letters)

    def _say_in_list(self, part, text="", link=False):
        self.empty_text.setText(text)
        self.empty_link.setVisible(link)
        for each in (self.empty, self.waiting):
            each.setVisible(each is part)
        self._place_words()

    def _place_words(self):
        area = QRect(0, HEAD, self.view.width(), max(0, self.view.height() - HEAD))
        for part in (self.empty, self.waiting):
            part.setFixedWidth(min(360, max(120, area.width() - 2 * SPACE_L)) if part is self.empty else part.sizeHint().width())
            part.adjustSize()
            part.move(area.center() - part.rect().center())

    def _options(self):
        menu = QMenu(self)
        for text, on, change, there in (
            ("All files", self.model.every, self._show_all, self.opens != SESSIONS),
            ("Hidden files", self.model.hidden, self._show_hidden, True),
        ):
            action = menu.addAction(text)
            action.setVisible(there)
            action.setCheckable(True)
            action.setChecked(on)
            action.toggled.connect(change)
        menu.addSeparator()
        menu.addAction("List them again", self.list_again).setShortcut("F5")
        menu.exec_(self.options_button.mapToGlobal(self.options_button.rect().bottomLeft()))
        menu.deleteLater()

    def _show_all(self, on):
        self.model.every = on
        QSettings("SolarViewer", "SolarViewer").setValue("open_window/all_files", on)
        self._show_again()

    def _show_hidden(self, on):
        self.model.hidden = on
        QSettings("SolarViewer", "SolarViewer").setValue("open_window/hidden_files", on)
        self._show_again()

    def _sorted(self, column, order):
        settings = QSettings("SolarViewer", "SolarViewer")
        settings.setValue("open_window/sorted_by", column)
        settings.setValue("open_window/backwards", order == Qt.DescendingOrder)
        self._scrolled.start()

    def _to_filter(self):
        self.filter_edit.setFocus(Qt.ShortcutFocusReason)
        self.filter_edit.selectAll()

    def _to_first(self):
        """Enter in the filter: the first of what is left is chosen."""
        if self.model.rows:
            self.view.setFocus(Qt.OtherFocusReason)
            self.view.setCurrentIndex(self.model.index(0, 0))

    def _list_menu(self, place):
        index = self.view.indexAt(place)
        path = index.data(FILE).path if index.isValid() else self.folder
        menu = QMenu(self)
        if index.isValid() and index.data(FILE).kind != OTHER:
            menu.addAction("Go into it" if index.data(FILE).kind == FOLDER else "Open", partial(self.open_file, index.data(FILE)))
        if not index.isValid() or index.data(FILE).kind == FOLDER:
            menu.addAction("Unpin from Places" if path in self._pinned() else "Pin to Places", partial(self._pin, path))
        menu.addAction("Copy path", partial(self._copy, path))
        menu.exec_(self.view.viewport().mapToGlobal(place))
        menu.deleteLater()

    @staticmethod
    def _copy(path):
        from PyQt5.QtWidgets import QApplication

        QApplication.clipboard().setText(path)

    # -------------------------------------------------------------- what is chosen
    def files_chosen(self):
        return [self.model.rows[row] for row in self.view.rows_chosen()]

    def _folder_of(self, files):
        """The folder that opening ``files``, those chosen, is about: the one chosen,
        or the one shown if nothing is chosen or all of its many images are (Ctrl+A:
        they are to be stepped through, not a tab each). Else ""."""
        if len(files) == 1 and files[0].kind == FOLDER:
            return files[0].path
        images = [file for file in files if file.kind in (CASA, IMAGE)]
        all_of_them = self.whole and MANY_FILES < len(files) == len(images) == self._images_here()
        return self.folder if all_of_them or not files else ""

    def _images_here(self):
        return sum(file.kind in (CASA, IMAGE) for file in self.model.files)

    def _settle(self):
        """The main button and the line beside it say what opening does now, and the
        column at the right what is chosen."""
        files = self.files_chosen()
        folder = self._folder_of(files)
        holds = self._inside.get(folder) if self.whole else Folder()
        verb, says, able = "Open", "", True
        if self._listing:
            able = False
        elif not files and self.model.letters:
            able, says = False, "Choose one of these, or clear the filter to open the folder" if self.model.rows else ""
        elif folder:
            if holds is None:  # (until that is known, which is soon)
                able = False
            elif not holds.images:
                able = bool(files)
                one = "session" if self.opens == SESSIONS else "file"
                hint = f"Choose a {one}, or double-click a folder to go into it" if self.model.rows else ""
                says = "Goes into this folder" if files else hint
            elif len(holds.frequencies) > 1:
                verb = f"Open {len(holds.frequencies)} frequencies"
                says = f"{holds.shown:.2f} MHz is shown first, the others are in the strip under it"
            else:
                verb = f"Open {count_text(holds.images, 'image')}"
                says = "The first is shown, the others are in the strip under it" if holds.images > 1 else ""
        elif len(files) > 1:
            able = all(file.kind in OPENS for file in files)
            verb = f"Open {count_text(len(files), one_of(files))}" if able else "Open"
            says = "Each in a tab of its own" if self.whole and able else "" if able else "A folder is opened by itself"
        elif files[0].kind == OTHER:
            able, says = False, "SolarViewer opens FITS files, CASA images, dynamic spectra and its own sessions"
        elif self.whole or self.opens == SESSIONS:
            says = {
                SPECTRUM: "Opens in the dynamic spectrum viewer", SESSION: "Opens the tabs as they were left",
                REGIONS: "Its regions are drawn on the image that is open",
            }.get(files[0].kind, "")
            beside = self._images_here() - 1
            if files[0].kind in (CASA, IMAGE) and beside > 0:
                says = f"{BESIDE} {'image' if beside == 1 else count_text(beside, 'image')} of this folder can then be stepped through"
        self.open_button.setText(verb)
        self.open_button.setEnabled(able)
        self.will.setFullText(says)
        if self._listing or (folder and holds is None):
            self._slow.start()
        else:
            self._slow.stop()
        self._resting.start()

    def _look_at_it(self):
        """What is chosen has been for a moment: say what it is."""
        files = self.files_chosen()
        folder = self._folder_of(files)
        if len(files) > 1 and not folder:
            self._forget("say")
            self._say(None, say_of_files(files))
            return
        if not folder:
            self._ask("say", files[0], partial(say_of_file, files[0]), self._say)
            return
        if self._listing or (not files and self.model.letters):
            self._forget("say")
            self._say(None, None)
        elif self.whole:
            self._ask("say", folder, partial(self._of_folder, folder), self._say_of_folder)
        else:
            self._say(None, None)

    def _of_folder(self, folder):
        """(On a thread.) What ``folder`` opens as, and what there is to say of it."""
        holds = self._inside.get(folder) or look_into(folder)
        return holds, say_of_folder(folder, holds) if holds.images else None

    def _say_of_folder(self, folder, answer):
        if isinstance(answer, Exception):
            logger.info(f"The folder {folder} could not be looked into: {answer}")
            answer = Folder(), None
        known = folder in self._inside
        self._inside[folder], said = answer
        if not known:
            self._settle()
        self._say(folder, said)

    def _say(self, _asked, said):
        if isinstance(said, Exception):
            logger.info(f"Nothing can be said of a file: {said}")
            said = None
        self.details.say(said, *(() if self.model.rows else ("",)))
        self._forget("picture")
        if said is None:
            return
        if said.note and self.will.fullText().startswith(BESIDE):
            self.will.setFullText("")  # (it will not open, so there is nothing to step to from it)
        self.details.show_picture(self._pictures.get(said.picture), said.icon)
        if said.picture and said.picture not in self._pictures:
            path, _changed = said.picture
            self._ask("picture", said, partial(_small_picture, path, self.far), self._show_picture)

    def _show_picture(self, said, picture):
        if isinstance(picture, Exception):
            logger.info(f"No picture of {said.picture[0]}: {picture}")
            picture = None
        while len(self._pictures) > 200:
            del self._pictures[next(iter(self._pictures))]
        self._pictures[said.picture] = picture
        self.details.show_picture(picture, said.icon)

    # ----------------------------------------------------------- headers, read behind
    def _read_headers(self):
        """Read the headers of the files in sight whose names do not say enough."""
        if self.far or not self.model.rows:
            return
        first = self.view.indexAt(self.view.viewport().rect().topLeft()).row()
        last = first + self.view.viewport().height() // ROW + 2
        wanted = [
            file for file in self.model.rows[max(first, 0) : last]
            if file.kind in (IMAGE, SPECTRUM, CASA) and not file.read
            and not (file.kind == IMAGE and file.said().begins and file.said().source)
        ][:READ_AT_ONCE]
        if wanted:
            self._ask("headers", self.folder, lambda: [(file, facts_of(file.path)) for file in wanted], self._know)

    def _know(self, _folder, answers):
        if not isinstance(answers, Exception):
            self.model.know(answers)
            self.view.fit_columns()
            self._read_headers()

    # ------------------------------------------------------------------- threads
    def _ask(self, purpose, key, question, slot):
        """Have a thread answer ``question()``, for ``slot(key, answer)``. What was
        asked before for the same ``purpose`` is no longer wanted."""
        self._forget(purpose)
        if self._left:
            return

        def answered(key, answer):
            if self._asked.get(purpose) is asked:  # (one on its way can no longer be stopped)
                slot(key, answer)

        asked = self._asked[purpose] = ask_in_background(key, question, answered)

    def _forget(self, purpose):
        before = self._asked.pop(purpose, None)
        if before is not None:
            before.stop()

    # -------------------------------------------------------------- opening, leaving
    def open_file(self, file):
        """A row was double-clicked, or Enter pressed on it."""
        if file.kind == FOLDER:
            self.go_to(file.path)
        elif file.kind in OPENS:
            self._take([file.path])

    def go(self):
        """The main button."""
        if not self.open_button.isEnabled():
            return
        files = self.files_chosen()
        folder = self._folder_of(files)
        if not folder:
            self._take([file.path for file in files])
        elif self.whole and self._inside[folder].images:
            self._take([folder])
        elif files:
            self.go_to(folder)

    def _confirm(self):
        """Enter, with no single row chosen: the main button. Where that has nothing to
        open, the row the arrows stand on: a folder is gone into."""
        stands_on = self.view.currentIndex()
        if self.open_button.isEnabled():
            self.go()
        elif stands_on.isValid() and not self.files_chosen() and not self._slow.isActive():
            self.open_file(stands_on.data(FILE))

    def _take(self, paths):
        self.chosen = paths
        self.accept()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            return  # (what has the keys has its own use for it: Qt would press the main button)
        if event.key() == Qt.Key_Escape and self.filter_edit.hasFocus() and self.filter_edit.text():
            self.filter_edit.clear()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        room = self.width() - LIST_LEAST
        self.details.setVisible(room >= DETAILS)
        self.places.setVisible(room >= DETAILS + PLACES)
        self.layout().activate()
        self._place_words()
        self._scrolled.start()

    def setVisible(self, visible):
        if visible:
            move_alone(self)  # (GNOME on X11 would fasten it to the viewer)
        super().setVisible(visible)

    def done(self, result):
        self._left = True
        for purpose in list(self._asked):
            self._forget(purpose)
        if not self.isMaximized():
            QSettings("SolarViewer", "SolarViewer").setValue("windows/open", self.size())
        super().done(result)


def _small_picture(path, far):
    """The small picture of the image or the spectrum ``path``, as a QImage: the one
    that is kept of a recent file, or made now. None of a large file ``far`` away."""
    kept = picture_of(path)
    if kept is not None or (far and os.path.getsize(path) > PICTURE_AT_MOST):
        return kept
    picture = picture_in_small(path).convert("RGB")
    width, height = picture.size
    return QImage(picture.tobytes(), width, height, 3 * width, QImage.Format_RGB888).copy()
