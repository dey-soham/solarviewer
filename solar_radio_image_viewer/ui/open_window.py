"""
The window in which files are chosen (``open_image`` has the functions that ask
with it): a folder of this computer, with the time and the frequency of each image
in it, and at the right what is chosen, as a small picture with what its header says.

A folder of images opens as one ("Open 208 images": the first is shown, the others
are a step away), and so does one of folders named for their frequencies ("Open 48
frequencies"). A double-click goes into it.

The disk is asked on threads: for the names first, which come at once, then for the
headers of the files in sight whose names do not say when and at which frequency
they were taken: of all of these, where the list is sorted by that. Of a disk on the
network only the header of the file that is chosen is read.

All that the window asks of the disk goes through a ``Disk``. A server's files are asked
for by the same names (remote/server_files.py) and shown in the same window
(remote/remote_file_browser.py).
"""

import contextlib
import copy
import fnmatch
import logging
import os
import re
from datetime import datetime
from functools import partial
from itertools import groupby, islice, pairwise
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

from ..processing.fits_io import (
    IMAGE,
    SPECTRUM,
    casa_table_type,
    is_casa_image,
    is_folder,
    named_as_casa_image,
    named_as_fits,
    named_as_spectrum,
    still_being_written,
    what_is_wrong,
)
from ..processing.image_meta import observation_time
from ..processing.temp_files import size_of
from ..remote.browser_parts import (
    ColumnSplitter,
    HeaderDialog,
    PathBar,
    PlaceRow,
    ScrollColumn,
    elide_name,
    folder_name,
    folder_places,
    header_rows,
    where_it_differs,
)
from ..utils.reasons import clause, sentence, why_failed
from ..utils.saved_settings import saved
from ..utils.sizes import size_text
from ..utils.words import counted
from .activity import ActivityLabel, begin_activity
from .download_parts import ask_in_background
from .empty_canvas import Picture, picture_of
from .file_facts import Facts, by_name, day_text, facts_of, joined, of_image
from .geometry import fit_to_screen, move_alone
from .icons import as_search_field, draw_icon, set_icon
from .open_image import A_FOLDER, EVERYTHING, IMAGES, MANY_FILES, SESSIONS, copied_paths, path_from_text
from .messages import toast
from .previews import HEIGHT, WIDTH, NoPicture, get_ready, picture_in_small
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
from .widgets import ElidedLabel, as_typed, breakable, discard, foot_buttons, kicker, link_button, rule
from .work_window import closes_with_its_key

logger = logging.getLogger(__name__)

# What a row is (with fits_io's IMAGE and SPECTRUM)
FOLDER, CASA, SESSION, REGIONS, OTHER = "folder", "casa", "session", "regions", "other"
ICONS = {
    FOLDER: "folder", CASA: "image", IMAGE: "image", SPECTRUM: "spectrum", SESSION: "app-window", REGIONS: "region",
    OTHER: "file",
}
TABLES = {"Measurement Set": "Measurement Set", "Calibration": "calibration table"}  # by their type: in words
OPENS = (CASA, IMAGE, SPECTRUM, SESSION, REGIONS)
KINDS = {  # of files, by what is asked for
    IMAGES: (CASA, IMAGE, SPECTRUM), A_FOLDER: (CASA, IMAGE), SESSIONS: (SESSION,), EVERYTHING: OPENS,
}
NAME, TIME, FREQUENCY, SIZE, CHANGED = range(5)
WORDS = "words"  # what the column of sizes has in place of a number: the kind of a folder

SIZE_AT_FIRST = 1200, 700
LEAST = QSize(560, 400)
PLACES, DETAILS = 192, 264  # pixels: the columns at its sides
PLACES_LIMITS = 150, 480  # as far as the first of them can be dragged
LIST_LEAST = 420  # the list has less before a column at its side goes
ROW, HEAD, FOOT = 30, 48, 52
RECENT_FOLDERS = 8
FILE = Qt.UserRole + 1
READ_AT_ONCE = 8  # headers: they come to the list so many at a time
COUNTED = 400  # folders, and CASA images: of so many of a list it is counted what they hold
REST_MS = 60  # a file chosen for so long is looked into: going along the list asks nothing
SLOW_MS = 300  # what takes longer is said to be going on
AGAIN_MS = 2000  # a file that is still being written is looked at again after so long
UNREAD = "Its header could not be read."
BESIDE = "The other"  # how the line about an image's neighbours begins
WHAT_OPENS = "SolarViewer opens FITS files, CASA images, dynamic spectra and its own sessions"
LONGEST_NAME = 60  # characters: a longer name is cut in its middle, and takes no column's place
PICTURE_AT_MOST = 30e6  # bytes of a file on the network, to be read for its picture
UNPACKED_AT_MOST = 30e6  # and of a compressed one, to find out whether it can be unpacked
# The kinds of disk whose files come over the network, by the beginnings of their names
_FAR = ("nfs", "cifs", "smb", "afp", "webdav", "davfs", "ftp", "fuse.sshfs", "fuse.rclone", "fuse.gvfs")

_ROOT = QModelIndex()  # the one parent of a flat table model


# ---------------------------------------------------- what is asked of the disk


class File:
    """A row of the list: a file, or a folder."""

    __slots__ = ("name", "path", "kind", "size", "changed", "facts", "read", "began", "holds", "here", "table")

    def __init__(self, name, path, kind, size, changed):
        self.name, self.path, self.kind, self.size, self.changed = name, path, kind, size, changed
        self.facts = None  # its Facts: what its name says, or once that is ``read`` its header
        self.read = False
        self.began = None  # its exposure, by its header, where ``facts`` are what its name says: that can be the middle
        self.holds = ""  # of a folder: "208 images"; how large a CASA image is, where that is known
        self.here = ""  # of a server's file: the copy of it on this computer
        self.table = False  # a folder that holds a table of CASA, and no image

    def has_table(self, kind):
        """The folder holds a table of CASA of this ``kind``, and no image."""
        self.table, self.holds = True, TABLES.get(kind, "CASA table")

    @property
    def icon(self):
        return "table" if self.table else ICONS[self.kind]

    def said(self):
        """What is known of it."""
        if self.facts is None:
            self.facts = Facts() if self.kind in (SESSION, OTHER) else by_name(self.path)
        return self.facts

    def seen(self):
        """The same to be shown: with the time of its header, where that was read."""
        return self.said() if self.began is None else self.said()._replace(begins=self.began)


class Listing(NamedTuple):
    """A folder as it was found on the disk."""

    folder: str
    stand_on: str  # the path in it that the arrows go on from
    files: list
    far: bool  # it is on the network
    lacks: str = ""  # what could not be found out about them


class Folder(NamedTuple):
    """What a folder opens as."""

    images: int = 0  # so many, to step through
    frequencies: tuple = ()  # MHz: there are so many of them at each of these
    shown: float = 0.0  # the one of these that is shown
    first: str = ""  # the image that is shown
    ends: tuple = ()  # the first and the last of them in time, as far as their names tell


class Said(NamedTuple):
    """What the column at the right says."""

    title: str
    line: str = ""
    name: str = ""
    rows: tuple = ()  # of (what, its value)
    note: str = ""  # what is the matter with it
    icon: str = "image"
    picture: tuple = ()  # the file to have the picture of: its path, and when it was changed
    header: str = ""  # the whole of it, to be read in a window of its own
    facts: Facts | None = None  # where the list is to know them: a file is FITS by its contents, not by its name, or ``now``
    now: tuple = ()  # its size, and when it was changed, if that was since it was listed
    growing: bool = False  # it is still being written


class Disk:
    """What the window asks about files: here of those of this computer."""

    key = "local"  # what is kept of it in the settings is kept under this
    paths = os.path
    read_at_once = READ_AT_ONCE
    reads_named = True  # also the headers of images whose names say when that was: it can be the middle of the exposure
    counted = FOLDER, CASA  # what it is asked how much there is in

    # (at once)
    def whole(self, path):
        """``path``, of this disk, as a whole one."""
        return os.path.abspath(path)

    def split(self, path):
        """(the folder that ``path`` is in, its name there)."""
        return os.path.split(path)

    def typed(self, text, folder):
        """The whole path that ``text`` names, typed or pasted while ``folder`` is shown."""
        return os.path.abspath(os.path.join(folder, path_from_text(text)))

    def copied(self):
        """What is on the clipboard, for paths or names in the folder shown, a list."""
        return copied_paths(any_text=True)

    def home(self):
        return os.path.expanduser("~")

    def recent(self):
        """The folders that images were opened from, the last one first."""
        return recent_folders()

    def forget(self, folder):
        """``folder`` is to be listed anew."""

    def why(self, error):
        """``error``, which an answer was, in the words that the user is told."""
        return why_failed(error)

    # (on a thread: it may have to wait)
    def look_at(self, path, stand_on, opens):
        return look_at(path, stand_on, opens)

    def what_is(self, path):
        return what_is(path)

    def folders_in(self, folder):
        """The names of the folders in ``folder``."""
        with os.scandir(folder) as found:
            return [entry.name for entry in found if is_folder(entry)]

    def what_they_hold(self, files):
        """What is in each of these folders, in two words; of a CASA image how large it is."""
        return [how_large(file) if file.kind == CASA else what_it_holds(file.path) for file in files]

    def facts_of(self, files):
        """The Facts of each of ``files``, by its header."""
        return list(map(_facts_of, files))

    def look_into(self, folder):
        return look_into(folder)

    def say_of_folder(self, folder, holds):
        return say_of_folder(folder, holds)

    def say_of_file(self, file):
        now = copy.copy(file)  # (it may have grown since it was listed)
        if file.kind != CASA:
            with contextlib.suppress(OSError):  # (or be gone, which is said)
                stat = os.stat(file.path)
                now.size, now.changed = stat.st_size, stat.st_mtime
        said = say_of_file(now)
        if (now.size, now.changed) == (file.size, file.changed):
            return said
        return said._replace(facts=facts_of(file.path), now=(now.size, now.changed))

    def picture_of(self, path, far):
        return _small_picture(path, far)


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
                table = casa_table_type(entry.path) if entry.is_dir() else ""
                kind, stat = _kind(entry, table, opens), entry.stat()
            except OSError:
                continue  # (a link to what is gone)
            files.append(File(entry.name, entry.path, kind, stat.st_size, stat.st_mtime))
            if table and kind == FOLDER:
                files[-1].has_table(table)
    return files


def _kind(entry, table, opens):
    if entry.is_dir() and "Image" not in table:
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
    """What is in ``folder``, by the names there, in two words."""
    images = spectra = folders = files = 0
    try:
        with os.scandir(folder) as found:
            for entry in found:
                if entry.name.startswith("."):
                    continue
                within = is_folder(entry)
                if (named_as_casa_image if within else named_as_fits)(entry.name):
                    of_time = not within and named_as_spectrum(entry.name)
                    images, spectra = images + (not of_time), spectra + of_time
                elif within:
                    folders += 1
                else:
                    files += 1
    except OSError:
        return ""
    return in_two_words(images, spectra, folders, files)


def how_large(image):
    """The size of the CASA ``image`` in words: that of all there is in it, which is its size from now on."""
    try:
        image.size = size_of(image.path)
    except OSError:  # (it is being written, or deleted)
        return ""
    return size_text(image.size)


def bytes_of(file):
    """How many bytes ``file`` has, None where that is not known: of a folder, and of a CASA
    image until they were counted."""
    return None if file.kind == FOLDER or (file.kind == CASA and not file.holds) else file.size


def in_two_words(images, spectra, folders, files):
    """What there is in a folder: "208 images", "2 dynamic spectra", "48 folders", "empty"."""
    if images and spectra:
        return f"{counted(images, 'image')}, {counted(spectra, 'spectrum', 'spectra')}"
    for count, *one in (
        (images, "image"), (spectra, "dynamic spectrum", "dynamic spectra"), (folders, "folder"), (files, "file")
    ):
        if count:
            return counted(count, *one)
    return "empty"


def _facts_of(file):
    """What the header of the ``file`` of the list says of it. (That of a CASA image a process
    of its own reads, which facts_of does not wait for.)"""
    facts = facts_of(file.path)
    if file.kind == CASA and not (facts.begins and facts.source):
        try:
            return of_image(file.path, _header_of(file))
        except Exception as e:  # (as say_of_file)
            logger.info(f"The header of {file.path} could not be read: {e}")
    return facts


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
    return Folder(len(images), tuple(mhz for mhz, _ in beside), shown, first, ends_of(images))


def ends_of(images):
    """The first and the last of the ``images`` of a folder in time, as far as their names
    tell: by the times in them, else by their numbers, of which 9 is before 10. (Their
    headers are not read for that: there can be thousands.)"""
    times = {path: observation_time(None, path) for path in images}
    timed = None not in times.values()

    def when(path):
        parts = re.split(r"(\d+)", os.path.basename(path).lower())
        numbered = [int(part) if at % 2 else part for at, part in enumerate(parts)]
        return (times[path], numbered) if timed else numbered

    return min(images, key=when), max(images, key=when)


def say_of_folder(path, holds):
    """The :class:`Said` of the folder ``path``, which opens as ``holds``."""
    facts = facts_of(holds.first)
    return say_what_it_holds(
        path, holds, facts, list(map(facts_of, holds.ends)), as_changed(holds.first) if facts.kind else ())


def say_what_it_holds(path, holds, facts, ends, picture):
    """The same with the ``facts`` of the image that is shown first, those of its ``ends`` and
    the ``picture`` to show."""
    name, times = folder_name(path), ("Time (UTC)", times_text(ends))
    day = facts.date and day_text(facts.date)
    source = facts.source if {each.source for each in ends} <= {facts.source} else ""  # (one can be of another)
    if len(holds.frequencies) > 1:
        low, high = holds.frequencies[0], holds.frequencies[-1]
        rows = ("Frequency", f"{low:.2f} to {high:.2f} MHz"), ("Images", f"{holds.images:,} at each"), times
        return Said(f"{len(holds.frequencies)} frequencies", day or "", name, _known(rows), "", "images", picture)
    return Said(
        counted(holds.images, "image"), joined(source, day), name, _known((times,)), "", "images", picture)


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
    sources, sizes = {file.said().source for file in files}, list(map(bytes_of, files))
    return Said(
        counted(len(files), one_of(files)), sources.pop() if len(sources) == 1 else "", "",
        _known((
            ("Time (UTC)", times_text([file.seen() for file in files])),
            ("Together", "" if None in sizes else size_text(sum(sizes))),
        )), "", "images")


def as_changed(path):
    """``path``, and when it was changed: its picture is that of the file as it was then."""
    try:
        return path, os.stat(path).st_mtime_ns
    except OSError:
        return path, 0


def about(file):
    """What the disk says of ``file``."""
    size = joined("CASA image", file.holds) if file.kind == CASA else size_text(file.size)
    return ("File", size), ("Changed", full_day(file.changed))


def say_of_file(file):
    """The :class:`Said` of ``file``, by its header."""
    if file.kind == SESSION:
        return _say_of_session(file)
    if file.kind == REGIONS:
        return Said(file.name, f"Regions, as {_program_of(file.name)} writes them", "", about(file), "", "region")
    facts, header, note, picture = facts_of(file.path), None, "", as_changed(file.path)
    if file.kind == OTHER and not facts.kind:
        return Said(file.name, "", "", about(file), "SolarViewer does not open files of this kind.", "file")
    try:
        header = _header_of(file)
    except Exception as e:  # (a header can hold anything, and a file what is none)
        logger.info(f"The header of {file.path} could not be read: {e}")
        note = sentence(why_failed(e)) if getattr(e, "errno", None) else UNREAD
    if header is not None and file.kind == CASA:
        facts = of_image(file.path, header)
    note = _what_is_wrong(file, header) or note
    said = say_by_header(file, facts, header, note, picture)
    if note and still_being_written(file.path):
        said = said._replace(growing=True)
    elif note and header is not None and facts.kind:  # (what is missing may come after the image, which opens then)
        said = said._replace(picture=picture)
    return said._replace(facts=facts) if file.kind == OTHER else said


def _what_is_wrong(file, header):
    """Why the ``file`` does not open, and what to do about it, as opening it says, "" where
    its bytes do not tell. ``header``: None if that could not be read."""
    packed = file.path.lower().endswith(".gz")
    if file.kind == CASA or packed and (header is not None or file.size > UNPACKED_AT_MOST):
        return ""  # (of a compressed file whose header could be read all was unpacked for that)
    return " ".join(filter(None, what_is_wrong(file.path)))


def sentence_about(name, why):
    """What is wrong with a file, a sentence such as "The file is cut short: ...", with its ``name``."""
    said = re.sub(r"^(The file|It)\b", lambda _: name, why)
    return said if said != why else f"{name}: {clause(why)}."


def say_by_header(file, facts, header, note="", picture=()):
    """The same of an image, or a spectrum, by its ``facts`` and its ``header``, None if
    that is not known (the ``note`` says why)."""
    if header is not None and not facts.kind:
        note = note or "There is no image in it."
    day = facts.date and day_text(facts.date)
    return Said(
        facts.clock or file.name, joined(facts.source, day), file.name if facts.clock else "",
        (*(rows_of_header(header, facts) if header is not None else ()), *about(file)), note,
        ICONS[facts.kind or file.kind], () if note else picture,
        header.tostring() if header is not None else "")


def say_of_row(file):
    """The same by what the list has of it: of a folder that is only gone into, and of
    a file for as long as the disk has not answered."""
    if file.kind == FOLDER:
        return Said(file.name, file.holds, "", (("Changed", full_day(file.changed)),), "", file.icon)
    return say_by_header(file, file.seen(), None)


def _header_of(file):
    from astropy.io.fits import Header

    from ..processing.image_meta import casa_header, image_header

    return Header.fromstring(casa_header(file.path)) if file.kind == CASA else image_header(file.path)


def rows_of_header(header, facts):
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


def _say_of_session(file):
    from ..core.session import SUFFIX, Files, SessionError, images_in, read_session, summary

    name = file.name[: -len(SUFFIX)]
    try:
        session = read_session(file.path)
    except SessionError as e:
        return Said(name, "Session", "", about(file), str(e), "app-window")
    files = Files(os.path.dirname(file.path))  # (they may have been moved with it)
    first = next((str(files.find(image)) for image in images_in(session) if not image.get("server")), "")
    return Said(name, joined("Session", summary(session)), "", about(file), "", "app-window", first and as_changed(first))


def one_of(files):
    """What each of ``files`` can be called."""
    return "image" if all(file.kind in (CASA, IMAGE) for file in files) else "file"


def _known(rows):
    return tuple((what, value) for what, value in rows if value)


def saved_list(key):
    """The paths that are saved for ``key``."""
    value = QSettings("SolarViewer", "SolarViewer").value(key, [])
    return [str(path) for path in ([value] if isinstance(value, str) else value or [])]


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
        self.in_order = True  # nothing was learned since they were sorted that they are sorted by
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
        if role == Qt.ToolTipRole and column == SIZE and file.here:
            return "A copy is on this computer, which opens at once"
        return None

    def _text(self, file, column):
        if column == NAME:
            return file.name
        if column == SIZE:
            return file.holds if file.kind in (FOLDER, CASA) else size_text(file.size)
        if column == CHANGED:
            return short_day(file.changed)
        facts = file.seen()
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
            self._know_again(files)
            self.files = files
        self.rows = [file for file in self.files if self._shown(file)]
        self._sort()
        self._widest = None
        self.endResetModel()

    def _know_again(self, files):
        """What was read of a file holds for that one of ``files`` which is the same still. (Of a
        CASA image its folder does not say that.)"""
        read = {(file.path, file.size, file.changed): file for file in self.files if file.read and file.kind != CASA}
        for file in files:
            before = read.get((file.path, file.size, file.changed))
            if before is not None:
                file.facts, file.kind, file.began, file.read = before.facts, before.kind, before.began, True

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
        # (what has no time, no frequency or no size stands last whichever way they go)
        known = {
            NAME: lambda file: (0, ()),
            TIME: lambda file: self._time(file),
            FREQUENCY: lambda file: _place_of(file.said().source),
            SIZE: lambda file: (1, ()) if bytes_of(file) is None else (0, (bytes_of(file),)),
            CHANGED: lambda file: (0, (file.changed,)),
        }[column]
        self.rows.sort(key=lambda file: file.name.lower(), reverse=backwards and column == NAME)
        if column != NAME:
            self.rows.sort(key=lambda file: known(file)[1], reverse=backwards)
            self.rows.sort(key=lambda file: known(file)[0])
        self.rows.sort(key=lambda file: file.kind != FOLDER)
        self.in_order = True

    @staticmethod
    def _time(file):
        facts = file.said()
        when = facts.begins or (facts.day and datetime(facts.day.year, facts.day.month, facts.day.day))
        return (1, ()) if when is None else (0, (when,))

    def row_of(self, path):
        return next((row for row, file in enumerate(self.rows) if file.path == path), None)

    def tells(self, row):
        """Where the name in a ``row`` differs from those above and below it (see elide_name)."""
        name = self.rows[row].name
        return (where_it_differs(name, [file.name for file in self.rows[max(row - 1, 0):row + 2] if file.name != name]),)

    def know(self, answers):
        """The headers of some files were read: ``answers`` has (File, its Facts)."""
        learned = False
        for file, facts in answers:
            by_name, file.read = not file.read and _says_enough(file), True
            if by_name and facts.kind == IMAGE:
                file.began = facts.begins  # (the order stays that of the names: those out of sight have no other)
            elif facts.kind or facts.begins or facts.source:
                file.facts, learned = facts, True
                file.kind = facts.kind if facts.kind and file.kind != CASA else file.kind
        self.in_order = self.in_order and not (learned and self.order[0] in (TIME, FREQUENCY))
        self.look_at_days()
        self._widest = None
        self.tell(TIME, CHANGED)

    def count(self, answers):
        """What is in some folders is known: ``answers`` has (File, what it holds)."""
        for file, holds in answers:
            file.holds = holds
        self.in_order = self.in_order and self.order[0] != SIZE
        self._widest = None
        self.tell(SIZE, SIZE)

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
        dated = any(file.kind == FOLDER and file.said().day for file in self.files)
        time = (
            "28 Mar, 28:28:28" if self.days else "28 Mar 2028" if dated
            else "28:28–28:28" if SPECTRUM in kinds else "Time (UTC)")
        at_one = taken or self.taken and any(file.said().source for file in self.files)  # (folders say theirs)
        this_year = datetime(datetime.now().year, 1, 1).timestamp()
        older = any(file.changed < this_year for file in self.files)
        return {
            NAME: max((file.name for file in self.rows), key=len, default="")[:LONGEST_NAME],
            TIME: time if taken else "", FREQUENCY: "888.88 MHz" if at_one else "",
            SIZE: max(
                "888.8 MB" + (" MM" if any(file.here for file in self.files) else ""),
                "888 images" if FOLDER in kinds else "", *(file.holds for file in self.files if file.holds[:1].isdigit()),
                key=len),
            WORDS: max((file.holds for file in self.files if not file.holds[:1].isdigit()), key=len, default=""),
            CHANGED: "28 Mar 2028" if older else "Changed ↓",
        }

    def tell(self, first, last):
        if self.rows:
            self.dataChanged.emit(self.index(0, first), self.index(len(self.rows) - 1, last))


def _unread(files, at_most, named=False):
    """The first of ``files``, ``at_most`` so many (None: all), whose names do not say when and
    at which frequency they were taken, and whose headers were not read; ``named``: those whose
    names do."""
    return list(islice((
        file for file in files
        if file.kind in (IMAGE, SPECTRUM, CASA) and not file.read and _says_enough(file) == named), at_most))


def _says_enough(file):
    """Whether the name of an image says when and at which frequency it was taken."""
    return file.kind == IMAGE and bool(file.said().begins and file.said().source)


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
        ink = palette["text_off" if not self.isEnabled() else "text_2" if sorted_by else "text_3"]
        painter.setFont(font)
        painter.setPen(QColor(ink))
        inside, text = _inside(rect, column), self.model().headerData(column, Qt.Horizontal)
        painter.drawText(inside, Qt.AlignLeft | Qt.AlignVCenter, text)
        if sorted_by:
            name = "chevron-down" if self.sortIndicatorOrder() == Qt.DescendingOrder else "chevron-up"
            left = inside.left() + QFontMetrics(font).horizontalAdvance(text) + 2
            draw_icon(painter, name, QRect(left, inside.center().y() - 6, 14, 14), ink)
        painter.restore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.fillRect(0, self.height() - 1, self.width(), 1, QColor(theme_manager.palette["line"]))
        painter.end()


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
            draw_icon(painter, file.icon, place, palette[ink if there else "text_off"])
            rect.setLeft(rect.left() + 16 + SPACE_S)
            text = elide_name(text, metrics, rect.width(), index.model().tells(index.row()))
        elif column == SIZE and file.kind == FOLDER and metrics.horizontalAdvance(text) > rect.width():
            text = ""  # (what kind of folder it is, in words: there or not, but not cut)
        else:
            text = metrics.elidedText(text, Qt.ElideRight, rect.width())
        ink = ("text" if opens else "text_3") if column == NAME else "text_2" if column < SIZE or chosen else "text_3"
        painter.setPen(QColor(palette[ink if there else "text_off"]))
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, text)
        if column == SIZE and file.here:  # (nothing of it has to be fetched)
            place = QRect(rect.left() + metrics.horizontalAdvance(text) + SPACE_XS, rect.center().y() - 6, 14, 14)
            draw_icon(painter, "check", place, palette["success" if there else "text_off"])
        painter.restore()


class _View(QTreeView):
    """The list. Enter and a double-click open a row, Backspace goes to the folder
    above, and a path can be typed at once."""

    opened = pyqtSignal(object)  # a File
    confirmed = pyqtSignal()  # Enter, with nothing chosen
    upRequested = pyqtSignal()
    typed = pyqtSignal(str)  # the beginning of a path
    resized = pyqtSignal()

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
        size = self.header().sectionSize(SIZE)
        words = metrics.horizontalAdvance(widest[WORDS]) + SPACE_L - size
        left = self.viewport().width() - name - sum(map(self.header().sectionSize, (TIME, FREQUENCY, SIZE, CHANGED)))
        if size and 0 < words <= left:
            self.header().resizeSection(SIZE, size + words)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_columns()
        self.resized.emit()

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

    def choose(self, rows):
        """Choose these ``rows``, which are in order, and no others. (At once: thousands of them,
        one by one, take minutes.)"""
        model, chosen = self.model(), QItemSelection()
        for _, together in groupby(enumerate(rows), lambda numbered: numbered[1] - numbered[0]):
            part = [row for _, row in together]
            chosen.select(model.index(part[0], NAME), model.index(part[-1], CHANGED))
        self.selectionModel().select(chosen, QItemSelectionModel.ClearAndSelect)

    def selectAll(self):
        """(Ctrl+A.) All that opens, but for the folders: one is opened by itself."""
        opens = [row for row, file in enumerate(self.model().rows) if file.kind in OPENS]
        if opens and self.selectionMode() == QAbstractItemView.ExtendedSelection:
            self.choose(opens)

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


class Place(PlaceRow):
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
        self.setMinimumWidth(PLACES_LIMITS[0])
        self.setMaximumWidth(PLACES_LIMITS[1])
        column = QVBoxLayout(self)
        column.setContentsMargins(SPACE_S, SPACE_L, 0, SPACE_S)
        self._scroll = ScrollColumn(SPACE_S)
        self._scroll.column.setSpacing(2)
        column.addWidget(self._scroll)
        self.rows = []
        self.menu_of = None  # what a right click on a recent folder offers: menu_of(menu, path) fills it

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
            title.show()  # (at once, as each row: Qt would do it after the next painting)
            # (where the others are is told by what tells them apart: that home is elsewhere says nothing)
            where_they_are = folder_places(folders) if heading == "Recent" else [("", False), *folder_places(pinned)]
            for path, (where, where_end) in zip(folders, where_they_are):
                at_home = path == home and heading == "Places"
                row = Place(
                    "house" if at_home else "folder", "Home" if at_home else folder_name(path), path, path == current,
                    where=where, where_end=where_end)
                row.clicked.connect(partial(self.chosen.emit, path))
                fill = self._offer_unpin if heading == "Places" else self.menu_of
                if fill is not None and not at_home:
                    row.setContextMenuPolicy(Qt.CustomContextMenu)
                    row.customContextMenuRequested.connect(partial(self._menu, fill, row, path))
                column.addWidget(row)
                row.show()
                self.rows.append(row)
        column.addStretch()

    def _offer_unpin(self, menu, path):
        menu.addAction("Unpin from Places", partial(self.unpinned.emit, path))

    @staticmethod
    def _menu(fill, row, path, place):
        menu = QMenu(row)
        fill(menu, path)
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
        self.header_link = link_button("All header entries…", self._show_header, flush=True)
        inside.addWidget(self.header_link, 0, Qt.AlignLeft)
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
                label.show()  # (at once: Qt would do it after the next painting, which had no numbers)
        self._line.setVisible(bool(said.rows))
        self.header_link.setVisible(bool(said.header))

    def _show_header(self):
        HeaderDialog(self.said.name or self.said.title, self.said.header, self.window()).exec_()

    def show_picture(self, image, name=""):
        self.picture.show_image(image, name)


# ---------------------------------------------------------------- the window


class OpenWindow(QDialog):
    """See the module. ``start`` is the folder to show first, or a file in it.

    ``opens`` is what is asked for: IMAGES, A_FOLDER of images (or with images ``within`` the
    folders of it), SESSIONS or EVERYTHING of ui/open_image.py, with which a folder of images may
    be chosen, too. ``several`` files may be.
    ``chosen`` has the paths after ``exec_`` has returned ``Accepted``. They are of the
    ``disk``, this computer's unless one is given."""

    _pictures = {}  # (path, when it was changed) -> QImage, why there is none, or None: for as long as the program runs

    def __init__(self, parent, title="Open", start="", opens=IMAGES, several=True, disk=None, verb="Open", within=False):
        super().__init__(parent)
        self.disk, self.verb, self.within = disk or Disk(), verb, within
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setModal(True)
        self.setAcceptDrops(True)
        self.setMinimumSize(LEAST)
        size = saved("windows/open", QSize())
        fit_to_screen(self, *((size.width(), size.height()) if size.isValid() else SIZE_AT_FIRST))
        self.opens = opens
        self.whole = opens in (EVERYTHING, A_FOLDER)  # a folder is looked into
        self.chosen = []
        self.folder = ""
        self.far = False  # it is on the network
        self._lacks = ""  # what could not be found out about the files in it
        self._listing = True  # what is in the folder is not known yet
        self._back = []  # the folders come from
        self._asked = {}  # what a thread was last asked for each purpose
        self._being_read = []  # the files whose headers a thread reads just now
        self._until_sorted = None  # what says that they are read (an Activity), while the list waits for all of them
        self._growing = False  # the file that is chosen is still being written
        self._to_read = 0  # so many it waited for as that began
        self._left = False  # it was closed: nothing is asked any more
        self._inside = {}  # a folder -> what it opens as, of those that were looked into
        self._build(several)
        self.begin_at(start)

    def begin_at(self, start):
        """Show the folder ``start``, or that of the file ``start``. "": the one that an
        image was opened from last."""
        start = self.disk.whole(start or last_image_folder() or self.disk.home())
        if named_as_fits(start):
            self.go_to(self.disk.paths.dirname(start), stand_on=start)
        else:
            self.go_to(start)

    # ------------------------------------------------------------ what it is made of
    def _build(self, several):
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        self.head = self._build_head()
        whole.addWidget(self.head)
        self.columns = ColumnSplitter()
        self.places = _Places()
        self.places.chosen.connect(self.go_to)
        self.places.unpinned.connect(self._pin)
        self.columns.addWidget(self.places)
        kept = saved("remote_browser/places_width", PLACES)
        self._places_width = min(max(kept, PLACES_LIMITS[0]), PLACES_LIMITS[1]) if kept > 0 else PLACES
        self.columns.splitterMoved.connect(lambda *_: self._keep_width(self.columns.sizes()[0]))
        self.columns.resetRequested.connect(lambda: self._keep_width(PLACES))
        rest = QWidget()
        middle = QHBoxLayout(rest)
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(0)
        self.columns.addWidget(rest)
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
        self.list_column = QVBoxLayout()
        self.list_column.setSpacing(0)
        self.list_column.addWidget(self.view, 1)
        middle.addLayout(self.list_column, 1)
        self.details = _Details()
        middle.addWidget(self.details)
        whole.addWidget(self.columns, 1)
        self.foot = self._build_foot()
        whole.addWidget(self.foot)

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
        column.addWidget(self.empty_text)
        column.addWidget(self.empty_link, 0, Qt.AlignHCenter)
        self.waiting = ActivityLabel("Listing the files…", self.view)
        self.waiting.start()  # (it turns while it is there to be seen)
        self.in_list = [self.empty, self.waiting]  # the widgets that stand in the list while it is empty
        for part in self.in_list:
            part.hide()
        self.view.resized.connect(self._place_words)

        self._resting = QTimer(self)  # what is chosen is looked into once it has been for a moment
        self._resting.setSingleShot(True)
        self._resting.setInterval(REST_MS)
        self._resting.timeout.connect(self._look_at_it)
        self._again = QTimer(self)  # one that is still being written is looked into again
        self._again.setSingleShot(True)
        self._again.setInterval(AGAIN_MS)
        self._again.timeout.connect(self._look_again)
        self._late = QTimer(self)  # till the disk has answered the list says what it has of it
        self._late.setSingleShot(True)
        self._late.setInterval(SLOW_MS)
        self._late.timeout.connect(self._say_what_is_known)
        self._scrolled = QTimer(self)  # and the headers of what is in sight
        self._scrolled.setSingleShot(True)
        self._scrolled.setInterval(REST_MS)
        self._scrolled.timeout.connect(self._read_headers)
        self.view.verticalScrollBar().valueChanged.connect(lambda _value: self._scrolled.start())
        self._slow = QTimer(self)
        self._slow.setSingleShot(True)
        self._slow.setInterval(SLOW_MS)
        self._slow.timeout.connect(self._say_it_goes_on)
        self.shortcuts = [
            QShortcut(QKeySequence(keys), self, lambda slot=slot: slot())
            for keys, slot in (
                ("Ctrl+L", self.path_bar.start_editing), ("Alt+Left", self.go_back), ("Alt+Up", self.go_up),
                ("Alt+Home", self.go_home), ("Ctrl+F", self._to_filter), ("F5", self.list_again),
                ("Ctrl+V", self._paste), ("Ctrl+Return", self.go),
            )
        ]
        closes_with_its_key(self)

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
        self.open_button = QPushButton(self.verb)
        self.open_button.setObjectName("PrimaryButton")
        self.open_button.clicked.connect(self.go)
        for button in (self.cancel_button, self.open_button):
            row.addWidget(button)
        self.open_button.setDefault(True)
        foot_buttons(self.cancel_button, self.open_button)
        return foot

    # -------------------------------------------------------------- where it is
    def go_to(self, folder, stand_on="", back=True, chosen=()):
        """Show ``folder``. ``stand_on``: the path in it that the arrows go on from;
        ``chosen``: those that are chosen there."""
        folder = self.disk.whole(folder)
        if back and self.folder and folder != self.folder:
            self._back.append(self.folder)
        self._be_in(folder)
        self.filter_edit.blockSignals(True)
        self.filter_edit.clear()
        self.filter_edit.blockSignals(False)
        self.model.letters = ""
        self.model.show([])
        self.view.scrollToTop()
        self._list(stand_on, chosen)
        self.view.setFocus(Qt.OtherFocusReason)

    def _be_in(self, folder):
        self.folder = folder
        self.path_bar.set_path(folder, self.disk.split, self.disk.paths.sep)
        self.back_button.setEnabled(bool(self._back))
        self.up_button.setEnabled(self._above() != folder)
        self._show_places()

    def _list(self, stand_on="", chosen=()):
        self._say_in_list(None)
        self._listing = True
        self._forget("headers")  # (there can be thousands left to read, for a list that goes)
        self._say_what_it_waits_for(0)
        self._being_read = []
        self._ask("list", chosen, partial(self.disk.look_at, self.folder, stand_on, self.opens), self._listed)
        self._settle()

    def _listed(self, chosen, listed):
        self._listing = False
        if isinstance(listed, Exception):
            self._inside[self.folder] = Folder()
            self._could_not_list(listed)
            self._settle()
            return
        folder, stand_on, files, self.far, self._lacks = listed
        if folder != self.folder:  # (it is gone, or that was a file)
            self._be_in(folder)
        stood_at = max(self.view.currentIndex().row(), 0)
        self.model.show(files)
        self._look_empty()
        self._choose(chosen)
        row = self.model.row_of(stand_on)
        self._stand_on(min(stood_at, len(self.model.rows) - 1) if row is None else row, row is not None)
        self._settle()
        self._scrolled.start()
        self._ask("names", folder, lambda: [file.said() for file in files], self._named)
        to_count = [file for file in files if file.kind in self.disk.counted and not file.holds][:COUNTED]
        if to_count and not self.far:
            self._ask("count", folder, partial(self.disk.what_they_hold, to_count), partial(self._counted, to_count))

    def _could_not_list(self, error):
        """The folder could not be read: say why in the list's place."""
        self.model.show([])
        self._say_in_list(self.empty, f"This folder could not be read: {self.disk.why(error)}.")

    def _named(self, _folder, _facts):
        """What the names say has been read of all files: to sort them by it does not
        hold the window up now."""
        self._ask("ready", "", get_ready, lambda *_: None)
        self.model.look_at_days()
        self.view.fit_columns()
        self.view.viewport().update()

    def _choose(self, paths):
        """Have the files at ``paths`` chosen that are in the list."""
        paths = set(paths)
        self.view.choose([row for row, file in enumerate(self.model.rows) if file.path in paths])

    def _stand_on(self, row, to_be_seen=True):
        """The arrows go on from ``row``. The list goes to it if it is out of sight and is ``to_be_seen``."""
        place = self.model.index(row, 0)
        self.view.setAutoScroll(False)  # (it would go there by itself, to have it at the edge)
        self.view.selectionModel().setCurrentIndex(place, QItemSelectionModel.NoUpdate)
        self.view.setAutoScroll(True)
        if to_be_seen and not self._in_sight(place):
            self.view.scrollTo(place, QAbstractItemView.PositionAtCenter)

    def _in_sight(self, place):
        # (its middle: as far as Qt itself goes to a row, a pixel of it can be cut)
        return self.view.viewport().rect().contains(self.view.visualRect(place).center())

    def _put_in_order(self):
        """Sort the list anew if more is known by now of what it is sorted by. What is chosen stays in
        sight; with nothing chosen the arrows stay at the row they were at."""
        if self.model.in_order:
            return
        place, (column, backwards) = self.view.currentIndex(), self.model.order
        row, seen = place.row(), self._in_sight(place)
        chosen = self.view.selectionModel().isRowSelected(row, _ROOT)
        self.model.sort(column, Qt.DescendingOrder if backwards else Qt.AscendingOrder)
        self._stand_on(self.view.currentIndex().row() if chosen else row, chosen and seen)

    def _say_it_goes_on(self):
        """The disk takes its time: say what is waited for, in the list while that is empty."""
        if self._listing and not self.model.rows:
            self._say_in_list(self.waiting)
        else:
            self.will.setFullText(self.waiting.text() if self._listing else "Looking into the folder…")

    def _counted(self, files, _folder, counts):
        if not isinstance(counts, Exception):
            self.model.count(zip(files, counts))
            self.view.fit_columns()
            self._put_in_order()

    def go_back(self):
        if self._back:
            here = self.folder
            self.go_to(self._back.pop(), stand_on=here, back=False)

    def _above(self):
        """The folder above the one shown: this one again if there is none."""
        return self.disk.split(self.folder)[0]

    def go_up(self):
        if self._above() != self.folder:
            self.go_to(self._above(), stand_on=self.folder)

    def go_home(self):
        self.go_to(self.disk.home())

    def _to_crumb(self, folder):
        """A folder of the path was clicked: the one come from is stood on."""
        paths = self.disk.paths
        rest = paths.relpath(self.folder, folder)
        self.go_to(folder, stand_on="" if rest == "." else paths.join(folder, rest.split(paths.sep)[0]))

    def list_again(self):
        """The folder as it is now."""
        self._inside.clear()
        self.disk.forget(self.folder)
        chosen, stands_on = self.files_chosen(), self.view.currentIndex().data(FILE)
        self._list(stands_on.path if stands_on in chosen else "", [file.path for file in chosen])

    def _show_places(self):
        home, pinned = self.disk.home(), self._pinned()
        recent = [folder for folder in self.disk.recent() if folder not in (home, *pinned)][:RECENT_FOLDERS]
        self.places.show_folders(home, pinned, recent, self.folder)
        for before, after in pairwise(self._in_order()):
            self.setTabOrder(before, after)

    def _in_order(self):
        """What Tab goes through, as the eye does: the head, the places, the files, the foot."""
        return [
            self.back_button, self.up_button, self.filter_edit, self.options_button, *self.places.rows, self.view,
            self.details.header_link, self.cancel_button, self.open_button,
        ]

    def _keep_width(self, width):
        """The column of the places is ``width`` pixels wide now, and the next time."""
        self._places_width = min(width, self.width() - LIST_LEAST - DETAILS)
        QSettings("SolarViewer", "SolarViewer").setValue("remote_browser/places_width", self._places_width)
        self._give_room()

    def _pinned(self):
        """The folders of the disk that are pinned."""
        return saved_list(f"remote_browser/places/{self.disk.key}")

    def _pin(self, folder):
        """Pin ``folder``, or take it from the places if it is among them."""
        pinned = self._pinned()
        pinned = [path for path in pinned if path != folder] if folder in pinned else [*pinned, folder]
        QSettings("SolarViewer", "SolarViewer").setValue(f"remote_browser/places/{self.disk.key}", pinned)
        self._show_places()

    # ------------------------------------------------------------ a path typed
    def _enter_path(self, text):
        """The path typed, or pasted, is that of a folder: go there. Of a file: open it."""
        path = self.disk.typed(text, self.folder)
        self._forget("complete")  # (what it could go on with, coming later, would hide what is said of it)
        written = self.path_bar.edit.text()

        def answer(asked, found):
            if not self.path_bar.editing or self.path_bar.edit.text() == written:  # (if not, it was typed on since)
                self._enter(asked, found)

        self._ask("path", (text, path), partial(self.disk.what_is, path), answer)

    def _enter(self, asked, found):
        text, path = asked
        if not found or isinstance(found, Exception):
            self.path_bar.start_editing(text)
            self.path_bar.show_note(
                f"It could not be looked for: {self.disk.why(found)}." if found else "There is no such file or folder.")
        elif found == FOLDER:
            self.go_to(path)
        elif self.opens == A_FOLDER:
            self.go_to(self.disk.paths.dirname(path), stand_on=path)
        else:
            self._take([path])

    def _complete(self, text):
        """Offer the folders that the path typed so far can go on with."""
        paths = self.disk.paths
        head, partly = paths.split(text)
        head = head if not head or head.endswith(paths.sep) else head + paths.sep
        within = self.disk.typed(head, self.folder)

        def look():
            return sorted(
                name for name in self.disk.folders_in(within)
                if name.lower().startswith(partly.lower()) and (partly.startswith(".") or not name.startswith(".")))[:200]

        def offer(_asked, names):
            self.path_bar.set_suggestions(text, head, [] if isinstance(names, Exception) else names)

        self._ask("complete", text, look, offer)

    def _paste(self):
        """Go to the path that was copied, or open its file; of several files all, with the
        folders among them where folders are opened."""
        copied, several = self.disk.copied(), self.view.selectionMode() == self.view.ExtendedSelection
        if len(copied) > 1 and several:
            paths = [self.disk.typed(text, self.folder) for text in copied]
            self._ask("path", (copied[0], paths), lambda: list(map(self.disk.what_is, paths)), self._enter_all)
        elif copied:
            self._enter_path(copied[0])

    def _enter_all(self, asked, kinds):
        """Several paths were copied, which are of these ``kinds`` (what_is): those that are
        there are opened. Without a file among them it is as if the first had been copied alone."""
        first, paths = asked
        if isinstance(kinds, Exception) or IMAGE not in kinds:
            self._enter_path(first)
            return
        opened = (IMAGE, FOLDER) if self.opens == EVERYTHING else (IMAGE,)
        self._take([path for path, kind in zip(paths, kinds) if kind in opened])
        gone, folders, parent = kinds.count(""), kinds.count(FOLDER) if FOLDER not in opened else 0, self.parentWidget()
        said = [f"{gone:,} of the {len(paths):,} copied files {'is' if gone == 1 else 'are'} not there"] if gone else []
        if folders:
            said.append(f"{counted(folders, 'folder')} left out")
        if said and parent is not None:
            toast(parent, " · ".join(said), tone="warning")

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        """What is dropped here is shown where it is, and chosen there."""
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        event.acceptProposedAction()
        several = self.view.selectionMode() == self.view.ExtendedSelection
        self.go_to(paths[0], chosen=paths if several else paths[:1])

    # --------------------------------------------------------- what is listed
    def _filter(self, letters):
        self.model.letters = letters.strip()
        self._show_again()

    def _show_again(self):
        chosen, stands_on = self.files_chosen(), self.view.currentIndex().data(FILE)
        self.model.show()
        self.view.scrollToTop()
        self._choose(file.path for file in chosen)
        self._stand_on(self.model.row_of(stands_on.path) or 0 if stands_on in chosen else 0)
        self._look_empty()
        self._settle()
        self._scrolled.start()

    def _look_empty(self):
        """What the list says if there is nothing in it."""
        if self.model.rows:
            self._say_in_list(None)
            return
        if self._listing:
            self._say_in_list(self.waiting)
            return
        others = self.model.left_out()
        if self.model.letters:
            text = f"No name here has “{self.model.letters}” in it."
        elif others and self.opens == SESSIONS:
            text, others = "There is no session here.", 0
        elif others:
            text = f"Nothing here that SolarViewer opens.\nThere {'is' if others == 1 else 'are'} {counted(others, 'other file')}."
        else:
            text = "This folder is empty."
        self._say_in_list(self.empty, text, bool(others) and not self.model.letters)

    def _say_in_list(self, part, text="", link=False):
        self.empty_text.setText(text)
        self.empty_link.setVisible(link)
        for each in self.in_list:
            each.setVisible(each is part)
        self._place_words()

    def _place_words(self):
        area = self.view.viewport().geometry()
        for part in self.in_list:
            room = min(360, max(120, area.width() - 2 * SPACE_L))
            width = part.sizeHint().width() if part is self.waiting else room
            part.setFixedSize(width, part.heightForWidth(width) if part.hasHeightForWidth() else part.sizeHint().height())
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
            into = index.data(FILE).kind == FOLDER
            menu.addAction("Go into it" if into else self.verb, partial(self.open_file, index.data(FILE)))
            if into and self.opens == A_FOLDER:
                menu.addAction(self.verb, partial(self._take, [path]))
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
        they are to be stepped through, not a tab each), or where a folder is asked
        for. Else ""."""
        if len(files) == 1 and files[0].kind == FOLDER:
            return files[0].path
        if self.opens == A_FOLDER:
            return self.folder
        images = [file for file in files if file.kind in (CASA, IMAGE)]
        all_of_them = self.whole and MANY_FILES < len(files) == len(images) == self._images_here()
        return self.folder if all_of_them or not files else ""

    def _images_here(self):
        """How many images Ctrl+A chooses, with nothing in the filter."""
        return sum(
            file.kind in (CASA, IMAGE) and (self.model.hidden or not file.name.startswith("."))
            for file in self.model.files)

    def _beside(self, image):
        """How many others of the folder are stepped through with ``image``: those named like it."""
        from ..core.file_navigation import _own_pattern

        like_it = re.compile(fnmatch.translate(_own_pattern(image.path))).match
        return sum(
            file.kind in (CASA, IMAGE) and like_it(file.name) is not None
            and not file.name.startswith(".")
            for file in self.model.files if file.path != image.path
        )

    def _settle(self):
        """The main button and the line beside it say what opening does now, and the
        column at the right what is chosen."""
        self._again.stop()
        self._growing = False
        files = self.files_chosen()
        folder = self._folder_of(files)
        holds = self._inside.get(folder) if self.whole else Folder()
        verb, able, says = self.what_it_does(files, folder, holds)
        self.open_button.setText(verb)
        self.open_button.setEnabled(able)
        self.will.setFullText(says)
        if self._listing or (folder and holds is None):
            self._slow.start()
        else:
            self._slow.stop()
        self._resting.start()

    def what_it_does(self, files, folder, holds):
        """(the words on the main button, whether it can be pressed, the line beside it)
        with ``files`` chosen, or with ``folder``, which opens as ``holds`` (None as long as
        that is not known)."""
        verb, says, able = self.verb, "", True
        if self._listing:
            able = False
        elif self.opens == A_FOLDER:
            if holds is not None:
                several, inside = len(holds.frequencies), counted(holds.images, "image") if holds.images else "no images"
                if several > 1 and self.within:
                    inside = f"images of {several} frequencies"
                elif holds.images and not self.within and self.disk.paths.dirname(holds.first) != folder:
                    inside = f"no images, but {counted(several or 1, 'folder')} of images in it"
                says = f"{self.disk.paths.basename(folder) or folder}: {inside}"
        elif not files and self.model.letters:
            able, says = False, "Choose one of these, or clear the filter to open the folder" if self.model.rows else ""
        elif folder:
            if holds is None:  # (until that is known, which is soon)
                able = False
            elif not holds.images:
                verb, able = "Open" if files else verb, bool(files)
                one = "a session" if self.opens == SESSIONS else "a file" if self.verb == "Open" else "an image"
                hint = f"Choose {one}, or double-click a folder to go into it" if self.model.rows else ""
                says = "Goes into this folder" if files else hint
            elif len(holds.frequencies) > 1:
                verb = f"Open {len(holds.frequencies)} frequencies"
                says = f"{holds.shown:.2f} MHz is shown first, the others are in the strip under it"
            else:
                verb = f"Open {counted(holds.images, 'image')}"
                says = "The first is shown, the others are in the strip under it" if holds.images > 1 else ""
        elif len(files) > 1:
            able = all(file.kind in OPENS for file in files)
            verb = f"{verb} {counted(len(files), one_of(files))}" if able else verb
            says = "Each in a tab of its own" if self.whole and able else ""
            if not able:
                says = "A folder is opened by itself" if any(file.kind == FOLDER for file in files) else WHAT_OPENS
        elif files[0].kind == OTHER:
            able, says = False, WHAT_OPENS
        elif self.whole or self.opens == SESSIONS:
            says = {
                SPECTRUM: "Opens in the dynamic spectrum viewer", SESSION: "Opens the tabs as they were left",
                REGIONS: "Its regions are drawn on the image that is open",
            }.get(files[0].kind, "")
            beside = self._beside(files[0]) if files[0].kind in (CASA, IMAGE) else 0
            if beside:
                says = f"{BESIDE} {'image' if beside == 1 else counted(beside, 'image')} of this folder can then be stepped through"
        return verb, able, says

    def _look_at_it(self):
        """What is chosen has been for a moment: say what it is."""
        files = self.files_chosen()
        folder = self._folder_of(files)
        if len(files) > 1 and not folder:
            self._forget("say")
            self._say(None, say_of_files(files))
            return
        if not folder:
            self._late.start()
            self._ask("say", files[0], partial(self.disk.say_of_file, files[0]), self._say)
            return
        if self._listing or (not files and self.model.letters):
            self._forget("say")
            self._say(None, None)
        elif self.whole:
            self._late.start()
            self._ask("say", folder, partial(self._of_folder, folder), self._say_of_folder)
        else:
            self._say(None, say_of_row(files[0]) if files else None)

    def _look_again(self):
        """The file that is chosen was still being written: it may be whole by now."""
        for file in self.files_chosen()[:1]:
            self._ask("say", file, partial(self.disk.say_of_file, file), self._say)

    def _say_what_is_known(self):
        files = self.files_chosen()
        said = say_of_row(files[0]) if len(files) == 1 else None
        self.details.say(said, self._hint())
        self.details.show_picture(None, said.icon if said else "")

    def _of_folder(self, folder):
        """(On a thread.) What ``folder`` opens as, and what there is to say of it."""
        holds = self._inside.get(folder) or self.disk.look_into(folder)
        return holds, self.disk.say_of_folder(folder, holds) if holds.images else None

    def _say_of_folder(self, folder, answer):
        if isinstance(answer, Exception):
            logger.info(f"The folder {folder} could not be looked into: {answer}")
            answer = Folder(), None
        known = folder in self._inside
        self._inside[folder], said = answer
        if not known:
            self._settle()
        files = self.files_chosen()
        self._say(folder, say_of_row(files[0]) if said is None and files else said)

    def _say(self, asked, said):
        self._late.stop()
        if isinstance(said, Exception):
            logger.info(f"Nothing can be said of {asked.path}: {said}")
            said = say_of_row(asked)
        if said is not None and said.facts is not None:
            if said.now:
                asked.size, asked.changed = said.now
            self._know([asked], self.folder, [said.facts])
            self._settle()
            self._resting.stop()  # (what it is follows here)
        self._forget("picture")
        if said is None:
            self.details.say(None, self._hint())
            return
        if self._growing and not said.growing:  # (that it can be opened, and stepped from, was not said)
            self._settle()
            self._resting.stop()
        self._growing = said.growing
        if said.growing:
            self._again.start()
        self._tell(said)
        if said.picture and said.picture not in self._pictures:
            path, _changed = said.picture
            self._ask("picture", said, partial(self.disk.picture_of, path, self.far), self._show_picture)

    def _tell(self, said):
        """The column at the right says what ``said`` does, with the picture, or why there is
        none, once that is known."""
        picture, of_folder = self._pictures.get(said.picture), said.icon == "images"
        if isinstance(picture, str):
            why = sentence_about(os.path.basename(said.picture[0]), picture) if of_folder else picture
            said, picture = said._replace(note=said.note or why), None
        self.details.say(said, self._hint())
        if said.note and picture is None:  # (it will not open, so there is nothing to step to from it)
            says = "" if of_folder else self.will.fullText().partition(BESIDE)[0].rstrip(". ")
            self.will.setFullText(says or ("" if self.details.isVisible() else said.note))
        self.details.show_picture(picture, said.icon)

    def _hint(self):
        """What the column at the right says while there is nothing to say of what is chosen."""
        rows = self.model.rows
        if not rows or self.files_chosen():
            return ""
        folders, others = sum(file.kind == FOLDER for file in rows), self.model.left_out()
        there = [counted(count, one) for count, one in ((folders, "folder"), (len(rows) - folders, "file")) if count]
        hidden = f"\n{counted(others, 'other file')} not listed" if others else ""
        lacks = f"\n\n{self._lacks}" if self._lacks else ""
        return f"{', '.join(there)}{hidden}\n\nChoose one to see what it is.{lacks}"

    def _show_picture(self, said, picture):
        if isinstance(picture, Exception):
            logger.info(f"No picture of {said.picture[0]}: {picture}")
            if getattr(picture, "coming", False):  # (a compressed file tells by nothing else that it is not all there)
                self._again.start()
                return
            picture = sentence(str(picture)) if isinstance(picture, NoPicture) else None
        while len(self._pictures) > 200:
            del self._pictures[next(iter(self._pictures))]
        self._pictures[said.picture] = picture
        if said.note and isinstance(picture, QImage):
            self._settle()  # (it opens for all that)
            self._resting.stop()
        self._tell(said)

    # ----------------------------------------------------------- headers, read behind
    def _read_headers(self):
        """Read the headers of files whose names do not say enough: of those in sight, and then,
        where the list is sorted by what they say, of all others. Whether there are any."""
        unread = []  # of those that the list has to know to be in order
        if not self.far and self.model.order[0] in (TIME, FREQUENCY):
            unread = _unread(self.model.rows, None)
        self._say_what_it_waits_for(len(unread))
        if self.far or not self.model.rows:
            return False
        first = self.view.indexAt(self.view.viewport().rect().topLeft()).row()
        last = first + self.view.viewport().height() // ROW + 2
        in_sight, at_once = self.model.rows[max(first, 0) : last], self.disk.read_at_once
        wanted = _unread(in_sight, at_once) or unread[: 10 * at_once]  # (nobody sees these come)
        wanted = wanted or (_unread(in_sight, at_once, named=True) if self.disk.reads_named else [])
        if wanted and wanted != self._being_read:
            self._being_read = wanted
            self._ask("headers", self.folder, partial(self.disk.facts_of, wanted), partial(self._know, wanted))
        return bool(wanted)

    def _say_what_it_waits_for(self, left):
        """The list cannot be put in order before ``left`` more headers are read: say so over it."""
        if not left:
            if self._until_sorted is not None:
                self._until_sorted.finish()
                self._until_sorted = None
            return
        what = "Reading the times…" if self.model.order[0] == TIME else "Reading the frequencies…"
        if self._until_sorted is None:
            self._to_read = left
            self._until_sorted = begin_activity(what, self, blocking=False, over=self.view)
        self._to_read = max(self._to_read, left)
        self._until_sorted.update(what, self._to_read - left, self._to_read)

    def _know(self, files, _folder, facts):
        self._being_read = []
        if not isinstance(facts, Exception):
            chosen = [(file, file.kind) for file in self.files_chosen()]
            self.model.know(zip(files, facts))
            if any(file.kind != kind for file, kind in chosen):  # (what was taken for an image is a spectrum)
                self._settle()
            self.view.fit_columns()
            if self._read_headers():
                return
        self._say_what_it_waits_for(0)
        self._put_in_order()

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
            self._take([self.folder if self.opens == A_FOLDER else file.path])

    def go(self):
        """The main button."""
        if not self.open_button.isEnabled():
            return
        files = self.files_chosen()
        folder = self._folder_of(files)
        if not folder:
            self._take([file.path for file in files])
        elif self.opens == A_FOLDER or self.whole and self._inside[folder].images:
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
        if event.key() == Qt.Key_Down and self.filter_edit.hasFocus():
            self._to_first()
            return
        super().keyPressEvent(event)

    def _give_room(self):
        """Each column has its room, as far as the list keeps enough."""
        room, had = self.width() - LIST_LEAST, self.details.isVisibleTo(self)
        self.details.setVisible(room >= DETAILS)
        if had != (room >= DETAILS) and self.details.said is not None:
            self._settle()  # (what is the matter with a file stands in the foot where there is no column)
        width = min(self._places_width, room - DETAILS)
        self.places.setVisible(width >= min(self._places_width, PLACES))
        if width > 0:
            self.columns.setSizes([width, self.width() - width - self.columns.handleWidth()])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._give_room()
        self._scrolled.start()

    def setVisible(self, visible):
        if visible:
            move_alone(self)  # (GNOME on X11 would fasten it to the viewer)
        super().setVisible(visible)

    def done(self, result):
        self._left = True
        for purpose in list(self._asked):
            self._forget(purpose)
        self._say_what_it_waits_for(0)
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
