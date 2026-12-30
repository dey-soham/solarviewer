"""
The window of a tool that makes a new file of one image, or of each of many: "Convert
files" and "Move the Sun to its place" (dialogs/convert_files.py, phase_shift.py).

:class:`BatchWindow` is a work window (ui/work_window.py). Its head says which images it
works on, and has the choice of others (ui/images_choice.py). At the left is what one
will get: how many files, about how large, where, and a table with the new name of each
image. At the right, under the settings of the tool, are the folder and the names. No run
writes over what is there without asking. While one goes on, in worker processes
(ui/batch.py), the table says what has become of each image, and Stop keeps those that
are done.
"""

import os
import re
import shutil
from functools import partial
from typing import NamedTuple, Optional

from PyQt5.QtCore import QEvent, QRect, Qt, QTimer
from PyQt5.QtGui import QPainter
from PyQt5.QtWidgets import (
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..processing.fits_io import FITS_EXTENSIONS, image_stem
from ..processing.outputs import CASA_EXTENSIONS, output_name, with_plane
from ..processing.stokes import STANDARD_STOKES
from ..processing.workers import reason
from ..remote.browser_parts import elide_name
from ..utils.reasons import because, clause
from ..utils.sizes import size_text
from ..utils.words import counted, roughly, told_path
from .activity import Spinner
from .background import Cancelled, run_in_background, run_in_thread, wait_for
from .batch import BatchRunner, discard_output, existing_outputs, processes_at_once, stokes_planes
from .controls import OnceLetGo, RestOfChoice
from .download_parts import LinkText, ask_in_background, escaped, in_colour, role_label
from .errors import ask, message_box
from .files_table import CANNOT, FAILED, MADE, SKIPPED, THERE, WAITS, FilesTable, Line
from .geometry import bring_forward
from .icons import draw_icon, icon
from .images_choice import FOLDER, ImagesChoice, base
from .notice import TONE_ICONS
from .start_page import StartPage
from .styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SPACE_XS, set_tone, theme_manager, themed
from .widgets import PathEdit, as_typed, elided_path, hint, kicker, segmented
from .work_window import NAMES, WorkWindow

SETTLE_MS = 300  # after the last keystroke in the folder or the names of the new files
FILES = "file", "files"
READING = "Reading the images…"  # till it is known what they are
START, READY = range(2)  # the pages at the left
SMALL = 420, 360  # px: a page narrower or lower than this has less in it
TOGETHER, APART = "All", "Apart"  # how the Stokes planes of an image are written; or it is one plane alone


class Place(NamedTuple):
    """What was found where the new files go."""

    there: frozenset = frozenset()  # those that are there already
    new: bool = False  # the folder will be made
    free: float = float("inf")  # bytes on its disk
    trouble: str = ""  # why nothing could be written


def look_at_place(tasks):
    """What is there of the outputs of the (image, output, ...) ``tasks``, and whether
    there is room. Not on the window's thread: the disk may be on the network."""
    folder = there = os.path.dirname(os.path.abspath(tasks[0][1]))
    try:
        outputs = frozenset(existing_outputs(tasks))
        one = len({os.path.dirname(output) for _image, output, *_ in tasks}) == 1
        while not os.path.isdir(there):
            there = os.path.dirname(there)
        return Place(outputs, one and not os.path.lexists(folder), shutil.disk_usage(there).free)
    except Exception as e:
        return Place(trouble=reason(e))


class Waits(NamedTuple):
    """Why a run cannot begin: what stands in the place of the number of files ("" for
    that number itself) and under it, and in the foot what to do."""

    count: str
    said: str = ""
    to_do: str = ""
    tone: Optional[str] = "warning"
    busy: bool = False
    heading: str = ""  # what the number is of, where that is not what one will get


class NameEdit(PathEdit):
    """The name of a new file: one too long is shown with both its ends."""

    shorten = staticmethod(lambda metrics, name, width: elide_name(name, metrics, width))


class FittedText(LinkText):
    """A text, and ``asides`` after it: (words, tone), muted without a tone. An aside is in
    one piece: one that has no room begins the next line, and the dot before it ends this
    one. The text may be a function that shortens the names in it to a line of so many
    pixels, ``text(metrics, room)``: it is written anew for each width."""

    SIGN = 16  # px

    def __init__(self):
        super().__init__()
        self._said = "", (), theme_manager.palette
        self._warns = False

    def say(self, text, asides, palette):
        self._said = text, asides, palette
        self._write()

    def warn(self, on):
        """It is a warning, which the sign before it says, not its colour alone."""
        self._warns = on
        _left, top, right, bottom = self.getContentsMargins()
        self.setContentsMargins(self.SIGN + SPACE_S if on else 0, top, right, bottom)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._warns:
            painter = QPainter(self)
            top = self.contentsRect().top() + (self.fontMetrics().height() - self.SIGN) // 2
            draw_icon(painter, TONE_ICONS["warning"], QRect(0, top, self.SIGN, self.SIGN), self._said[2]["warning"])
            painter.end()

    def _write(self):
        text, asides, palette = self._said
        metrics, room = self.fontMetrics(), self.contentsRect().width() - SPACE_XS
        words = [escaped(text(metrics, room) if callable(text) else text)]
        for said, tone in asides:
            if said:
                words[-1] += in_colour("\u00a0·", palette["text_3"])
                whole = metrics.horizontalAdvance(said) <= room  # (else it takes several lines)
                words.append(in_colour(said.replace(" ", "\u00a0") if whole else said, palette[tone or "text_3"]))
        self.setText(" ".join(words).replace("\n", "<br>"))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._write()


_FOLDER = re.compile(r"(?<!\S)(~|[A-Za-z]:)?[/\\].*?(?= is a file, not a folder$|$)")


def with_short_path(said, metrics, room):
    """``said``, why nothing can be written into a folder. If that is too long for a line of
    so many pixels, the path in it has a line to itself, shortened to it (``elided_path``)."""
    path = _FOLDER.search(said)
    if path is None or metrics.horizontalAdvance(said) <= room:
        return said
    lines = said[:path.start()].strip(), elided_path(metrics, path.group(), room), said[path.end():].strip()
    return "\n".join(filter(None, lines))


class FolderText(FittedText):
    """Where the new files go, or why nothing can be saved there. The path of a folder is
    in one line: one too long for it is shortened (``elided_path``) and whole in the
    tooltip."""

    def say_folder(self, text, aside, tone, palette):
        def shortened(metrics, room):
            if tone and not aside:
                shown = with_short_path(text, metrics, room)
            else:
                shown = elided_path(metrics, text, room - metrics.horizontalAdvance(f"\u00a0· {aside}" if aside else ""))
                if aside and not shown.endswith(os.path.basename(text)):
                    shown = elided_path(metrics, text, room - metrics.horizontalAdvance("\u00a0·"))
            self.setToolTip("" if shown.replace("\n", " ") == text else as_typed(text))
            return shown

        self.say(shortened, [(aside, tone)], palette)


class FilesPage(QWidget):
    """What a run is going to make, and then what it has made: one figure that counts,
    what else there is to say of it, and the table of the files.

    What stands at the left before a run is such a page or another one with the same
    ``say_ready``, ``say_problem``, ``say_waits``, ``say_cannot`` and ``put``."""

    ROWS = "Folder", "Not possible", "There already", "Left out"

    def __init__(self, parent=None):
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, SPACE_XL, 0, SPACE_S)
        column.setSpacing(SPACE_L)
        words = QVBoxLayout()
        words.setContentsMargins(SPACE_XL, 0, SPACE_XL, 0)
        words.setSpacing(SPACE_L)
        self.heading = kicker("You will get")
        words.addWidget(self.heading)
        head = QVBoxLayout()
        head.setSpacing(SPACE_XS)
        first = QHBoxLayout()
        first.setSpacing(SPACE_S)
        self.count = role_label(role="Title")
        self.spinner = Spinner(16)
        first.addWidget(self.count)
        first.addWidget(self.spinner, 0, Qt.AlignVCenter)
        first.addStretch()
        head.addLayout(first)
        self.said = role_label()
        self.said.setWordWrap(True)
        head.addWidget(self.said)
        words.addLayout(head)
        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACE_M)
        grid.setVerticalSpacing(SPACE_S)
        grid.setColumnMinimumWidth(0, NAMES)
        grid.setColumnStretch(1, 1)
        self.values = {}
        for row, name in enumerate(self.ROWS):
            label, value = role_label(name, "Label"), FolderText() if name == "Folder" else FittedText()
            grid.addWidget(label, row, 0, Qt.AlignTop)
            grid.addWidget(value, row, 1)
            self.values[name] = label, value
        words.addLayout(grid)
        column.addLayout(words)
        self.table = FilesTable(self)
        table = QVBoxLayout()
        table.setContentsMargins(SPACE_L, 0, SPACE_L, 0)  # (its own words are SPACE_S further in: under those above)
        table.addWidget(self.table)
        column.addLayout(table, 1)
        self._put = {}  # name -> (what is said, what is said beside it, its tone)
        self._small = False  # whether there is room for a part of it only
        themed(self, self._write)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        small = self.width() < SMALL[0] or self.height() < SMALL[1]
        if small != self._small:
            self._small = small
            self._write()

    def say(self, heading, count, said="", tone=None, busy=False):
        self.heading.setText(heading)
        self.count.setText(count)
        self.spinner.setVisible(busy)
        set_tone(self.said, tone)
        self.said.setText(said)
        self.said.setVisible(bool(said))

    def say_ready(self, count, said, _tasks, reading):
        """A run makes ``count`` files, by the (image, output, plane) ``_tasks``, or fewer
        while it is still ``reading`` what the images are; ``said`` is what else there is to
        say of them."""
        self.say("You will get", count, said, busy=reading)

    def say_problem(self, count, said, tone):
        """It would, but for what is ``said``."""
        self.say("You will get", count, said, tone)

    def say_waits(self, count, said, tone, busy):
        """It is not known what it makes, or there is nothing to make."""
        self.say("You will get", count, said, tone, busy)

    def say_cannot(self, cannot):
        """Of some images there will be no new file: ``cannot`` {image: why not}, which the
        table has beside each."""
        number = len(cannot)
        self.put(
            "Not possible", counted(number, "image") if number else "",
            "the reason stands beside it" if number == 1 else "the reason stands beside each", "warning")

    def put(self, name, text="", aside="", tone=None):
        """``text`` after its ``name``, and ``aside`` in a muted colour; the row is
        not there without. A ``tone`` is that of the aside, if there is one."""
        self._put[name] = text, aside, tone
        for widget in self.values[name]:
            widget.setVisible(bool(text))
        set_tone(self.values[name][1], None if aside else tone)
        self.values[name][1].warn(tone == "warning" and bool(text) and not aside)
        self._write()

    def _write(self, palette=None):
        palette = palette or theme_manager.palette
        for name, (text, aside, tone) in self._put.items():
            value = self.values[name][1]
            if name == "Folder":
                value.say_folder(text, aside, tone, palette)
            else:
                value.say(text, [] if self._small else [(aside, tone)], palette)


class BatchWindow(WorkWindow):
    """See the module. A subclass adds its rows, then calls ``add_places()`` and at last
    ``refresh()``, and says what a run is: ``follow()`` keeps its rows in step with the
    images, ``idle()`` is what still has to be chosen, ``suggested()`` the folder and names
    for the new files, ``run(tasks)`` hands ``start_batch`` its worker."""

    NAME = ""  # as the menu calls it
    VERB, DOING, DONE = "Convert", "Converting", "converted"
    AGAIN, GO_ON = "Convert again", "Convert the rest"  # the main button after a run, and after one that was stopped
    WHAT_FOR = ""  # shown while there are no images
    WHAT_TO_CHOOSE = ""  # in the foot, while it is idle()
    LACKS = True  # whether it matters what the images lack for a conversion

    def __init__(self, parent, image, remembers, note="", size=(1080, 680)):
        """It begins with ``image``, that on screen; ``note``: why it cannot."""
        super().__init__(parent, self.NAME, self.VERB, remembers, size)
        self.start_note = note
        self.made_images = []  # by the last run, in the order of its images
        self._runner = None
        self._rows_of = []  # the row of each task of the run
        self._left = []  # of the last run: (task, row) of those that are not made
        self._to_replace = frozenset()  # the files that the user said may be replaced
        self._goes_on = False  # the main button takes them up
        self._leaves_after = False
        self._starts = False  # a run is being made ready: nothing changes what it was asked for
        self._ran = False  # the page is about a finished run, until something changes
        self._suggested = "", ""  # for the folder and the names, last
        self._place = Place()
        self._looked_at = self._look = None  # which outputs the last look was at, and its handle
        self.left_out = 0  # of the images of the folder: made by an earlier run
        self._facts, self._large = "", None  # what is said of the new files, and how large they are
        self.images = ImagesChoice(self, image, self.LACKS)
        self.images.changed.connect(self.refresh)
        self.images.learnt.connect(self._learnt)

        self.pages = QStackedWidget()  # (in its place before it is filled: what changes its parents is styled anew)
        self.set_result(self.pages)
        self.files_page = FilesPage(self.pages)
        self.table = self.files_page.table
        self.table.opened.connect(self.open_in_viewer)
        self.start_page = StartPage(
            self.WHAT_FOR, self.images.choose_folder, self.images.choose_files, self.images.take_folder, self.pages)
        self.pages.addWidget(self.start_page)
        self.ready_page = self.make_ready_page()
        for page in dict.fromkeys((self.ready_page, self.files_page)):
            self.pages.addWidget(page)
        self._settle = QTimer(self, singleShot=True, interval=SETTLE_MS, timeout=self.refresh)
        self._refresh_once_let_go = OnceLetGo(self.refresh, self)

    def make_ready_page(self):
        """What is at the left once there are images (see FilesPage)."""
        return self.files_page

    def page_of_run(self, lines):
        """What is at the left while a run makes the ``lines``, and after it."""
        return self.files_page

    # -------------------------------------------------- the folder and the names
    def add_places(self):
        """The rows that say where the new files go and what they are called."""
        self.out_dir_edit = PathEdit()
        self.out_dir_edit.setPlaceholderText("A folder")
        self.out_dir_edit.setToolTip(
            "The folder of the new files, which is made if it is not there. A name alone is a folder\n"
            "inside that of the images")
        browse = self.out_dir_edit.addAction(icon("folder-open"), QLineEdit.TrailingPosition)
        browse.setText("Choose another folder")
        browse.triggered.connect(self.choose_output_folder)
        for button in self.out_dir_edit.findChildren(QToolButton):
            button.setToolTip("Choose another folder")
            button.setCursor(Qt.PointingHandCursor)
        self.output_pattern_edit = NameEdit()
        self.add_row("Save in", self.out_dir_edit)
        self.names_note = hint()
        self._names_label = self.add_row("Names", self.output_pattern_edit, note=self.names_note)
        for edit, name in ((self.out_dir_edit, "Save in"), (self.output_pattern_edit, "Names of the new files")):
            edit.setAccessibleName(name)
            edit.textChanged.connect(self._settle_soon)
            edit.editingFinished.connect(partial(self._typed, edit))

    def _settle_soon(self, _text):
        if self._runner is None:
            self._settle.start()

    def _typed(self, edit):
        """Enter was pressed in ``edit`` (which is the main button too, if this allows
        it), or the keys are elsewhere: what is in it counts at once, or just before the
        click that took them away does what it does."""
        if self._settle.isActive() or not edit.text().strip():
            self._settle.start()
            self._refresh_once_let_go()

    def choose_output_folder(self):
        start = os.path.expanduser(self.out_dir_edit.text().strip())
        if not os.path.isabs(start):
            start = os.path.join(self._images_folder(), start)
        while start and not os.path.isdir(start) and start != os.path.dirname(start):
            start = os.path.dirname(start)
        folder = QFileDialog.getExistingDirectory(self, "Choose the folder for the new files", start)
        if folder:
            self.out_dir_edit.setText(folder)
            self.refresh()
        return bool(folder)

    def _images_folder(self):
        files = self.images.files()
        return os.path.dirname(files[0]) if files else self.images.folder

    def _the_one(self):
        """The image whose new file has the very name given: the one on screen, or the only
        one chosen. "" for several, and for a folder, which may hold more tomorrow."""
        files = () if self.images.which == FOLDER else self.images.files()
        return files[0] if len(files) == 1 else ""

    def _suggest(self):
        """Propose the folder and the names that go with what is chosen. What the user
        gave in place of an earlier proposal is left alone, and so is a field that was
        emptied to type into."""
        folder, names = self.suggested()
        one = self._the_one()
        if one:
            names = names.replace("*", image_stem(one))
        self._names_label.setText("Name" if one else "Names")
        self.output_pattern_edit.setToolTip(
            "What the new file is called" if one else "What the new files are called: * stands for the name of each image")
        note = "" if one else "* is the name of the image"
        if self.stokes() == APART:
            ends = [f"_{plane}" for plane in self._planes]
            note = "This name" if one else "* is the image's name"
            note += f", then {ends[0]} to {ends[-1]}" if len(ends) > 2 else f", then {' or '.join(ends)}"
        self.names_note.setText(note)
        self.names_note.setVisible(bool(note))
        folders = {os.path.dirname(path) for path in self.images.files()} or {self.images.folder}
        if len(folders) == 1:  # (else each new file goes into this folder beside its own image)
            folder = os.path.normpath(os.path.join(next(iter(folders)), folder))
        for edit, before, text in zip((self.out_dir_edit, self.output_pattern_edit), self._suggested, (folder, names)):
            now = edit.text().strip()
            if edit.text() != text and (now == before or not now) and (now or not edit.hasFocus()):
                was = edit.blockSignals(True)
                edit.setText(text)
                edit.setCursorPosition(0)  # (a long one is seen from its beginning)
                edit.blockSignals(was)
        self._suggested = folder, names

    def output_dir_for(self, folder):
        """Where the new files of the images in ``folder`` go: the folder given, or one of
        that name inside theirs."""
        return os.path.join(folder, os.path.expanduser(self.out_dir_edit.text().strip()))

    def outputs_for(self, paths):
        """What a run makes of each of the images ``paths`` (which may be thousands), by
        the folder and names given."""
        names, inside, called = self.output_pattern_edit.text().strip(), "", None
        if "*" not in names and self._the_one():  # (this is the name of its file, but for the ending)
            inside, called = os.path.split(names)
            names = f"*{called[len(image_stem(called)):]}"
        casa, folders = self.makes_casa_images(), {}
        # (most say how the file ends: then all that output_name does is this)
        plain = "*" in names and names.lower().endswith(CASA_EXTENSIONS if casa else FITS_EXTENSIONS)
        outputs = []
        for path in paths:
            folder, name = os.path.split(path)
            if folder not in folders:
                folders[folder] = os.path.join(self.output_dir_for(folder), inside)
            name = names.replace("*", image_stem(called or name)) if plain else output_name(names, called or path, casa)
            outputs.append(os.path.join(folders[folder], name))
        return outputs

    # -------------------------------------------------------------- the Stokes planes
    def add_stokes(self):
        """The row that says which planes are written; it is there for images that have
        several (``follow_stokes``)."""
        self.stokes_track = segmented((TOGETHER, APART))
        self.stokes_track.setAccessibleName("Stokes")
        self.stokes_alone = RestOfChoice("Only")
        self.stokes_track.take_rest(self.stokes_alone, self.stokes_alone.is_on)
        self.stokes_note = hint()
        self.stokes_label = self.add_row("Stokes", self.stokes_track, note=self.stokes_note)
        self._planes = ()  # those there are, of which one can be chosen alone
        self._stokes_wish = TOGETHER  # what the user chose last: these images may not have it
        self.stokes_track.chosen.connect(self._stokes_chosen)
        self.stokes_alone.chosen.connect(self._plane_chosen)

    def follow_stokes(self, kinds):
        planes = [plane for plane in STANDARD_STOKES if any(plane in kind.stokes for kind in kinds)]
        several = any(len(kind.stokes) > 1 for kind in kinds)
        self.show_row(self.stokes_label, several)
        if planes != self._planes:
            self._planes = planes
            self.stokes_alone.offer([(f"Only {plane}", "") for plane in planes])
        there = several and self._stokes_wish in (TOGETHER, APART, *planes)
        self._show_stokes(self._stokes_wish if there else TOGETHER)

    def _stokes_chosen(self, at):
        self._wish_for_stokes((TOGETHER, APART)[at])

    def _plane_chosen(self, number):
        self._wish_for_stokes(self._planes[number])

    def _wish_for_stokes(self, how):
        self._stokes_wish = how
        self._show_stokes(how)
        self.refresh()

    def _show_stokes(self, how):
        """``how`` as ``stokes()`` gives it: for one plane alone none of the words before it."""
        words = {self.stokes_track.layout().itemAt(at).widget(): way for at, way in enumerate((TOGETHER, APART))}
        group = next(iter(words)).group()
        group.setExclusive(False)
        for button, way in words.items():
            button.setChecked(way == how)
        group.setExclusive(True)
        self.stokes_alone.choose(self._planes.index(how) if how in self._planes else -1)
        self.stokes_note.setText({TOGETHER: "All planes in one file", APART: "A file for each plane"}.get(how, "That plane alone"))

    def stokes(self):
        """How the planes are written: TOGETHER or APART; or the one of STANDARD_STOKES that is."""
        if self.stokes_alone.is_on():
            return self.stokes_alone.text().split()[-1]
        return APART if self.stokes_track.index() == 1 else TOGETHER

    # ---------------------------------------------------------- what a subclass says
    def makes_casa_images(self):
        """Whether a run makes CASA images, not FITS files."""
        return False

    def follow(self, kinds):
        """The images are of these ``kinds`` (conversions.Kind), as far as is known."""

    def idle(self):
        """In a sentence what there is to choose, as long as nothing would be done to the
        images; else ""."""
        return ""

    def suggested(self):
        """The folder inside that of the images, and the names, for the new files."""
        raise NotImplementedError

    def facts(self, files, tasks):
        """What there is to say of the new files, in a line."""
        return ""

    def bytes_made(self, kinds, files):
        """How large the new files are together, about; None: not known."""
        return None

    def why_not(self, kind):
        """Why nothing can be made of an image of this ``kind`` by what is chosen, in words
        for the user; "" if nothing that is known is in the way."""
        return kind.trouble

    def run(self, tasks):
        """Start on the (image, output, Stokes plane or None) ``tasks``."""
        raise NotImplementedError

    # --------------------------------------------------------- what a run would make
    def outputs(self, files):
        """(image, output, its Stokes plane or None for all) for each file that a run
        makes of ``files``, as far as the planes of each are known."""
        stokes = self.stokes()
        if stokes != APART:
            plane = None if stokes == TOGETHER else stokes
            return [(path, output, plane) for path, output in zip(files, self.outputs_for(files))]
        kinds = self.images.kinds()
        usual = next(iter(kinds.values())).stokes if kinds else ("I",)
        return self._apart(files, {path: kinds[path].stokes if path in kinds else usual for path in files})

    def _apart(self, files, planes):
        """``outputs`` where each of the ``planes`` {image: those it has} is a file."""
        return [
            (path, with_plane(output, plane), plane)
            for path, output in zip(files, self.outputs_for(files))
            for plane in planes[path]
        ]

    def _without_made(self, files):
        """``files`` without those that an earlier run made of others of them: with
        the names it gives (and any choice of Stokes), in the folder it saves to or
        beside the image."""
        self.left_out = 0
        if self.images.which != FOLDER or self._places_problem():
            return files
        there = {os.path.abspath(path) for path in files}
        names, made = {os.path.basename(path) for path in there}, set()
        begins = os.path.basename(self.output_pattern_edit.text().strip().partition("*")[0])
        begins = begins and image_stem(begins)
        if not any(name.startswith(begins) for name in names):
            return files  # (nothing here is called as what a run makes)
        for path, output in zip(there, self.outputs_for(there)):
            folder, name = os.path.split(os.path.abspath(output))
            if name == os.path.basename(path):
                continue  # (the image's own name: nothing to tell the two by)
            given = {name, *(with_plane(name, stokes) for stokes in STANDARD_STOKES)} & names
            for place in (folder, os.path.dirname(path)):
                made |= {os.path.join(place, name) for name in given} & there
        self.left_out = len(made)
        return [path for path in files if os.path.abspath(path) not in made] if made else files

    def files(self):
        """The images that a run takes."""
        return self._without_made(self.images.files())

    def cannot_be(self):
        """{image: why nothing can be made of it by what is chosen}, once it is known what
        they are: each of them, where these are of several kinds. (A run tries all of them
        the same: they may be others by then.)"""
        kinds = self.images.kinds()
        cannot = {image: why for image, kind in kinds.items() if (why := self.why_not(kind))}
        if cannot and len(kinds) < len(self.images.files()):
            self.images.look_at_all()
        return {} if self.images.reading() else cannot

    def _places_problem(self):
        """What is missing of the folder and the names, if anything is."""
        if not self.out_dir_edit.text().strip():
            return "Choose a folder to save in"
        if not self.output_pattern_edit.text().strip():
            return "Name the new files: * is the name of the image"
        return ""

    def _names_problem(self, tasks):
        """Why the names of the new files will not do: one is that of an image, or two
        are the same."""
        read = {os.path.abspath(image) for image, *_ in tasks}
        made = {}
        for image, output, *_ in tasks:
            output = os.path.abspath(output)
            if output in read:
                return "The new file would replace the image" if len(read) == 1 else "The new files would replace the images"
            if output in made:
                return f"{base(made[output])} and {base(image)} would both be saved as {base(output)}"
            made[output] = image
        return ""

    def _what_waits(self, found, files, kinds, tasks):
        """Why a run cannot begin yet, as a Waits, or None if it can."""
        images = self.images
        if images.waits():
            return Waits("Reading the folder…", busy=True)
        if not files:
            left = "An earlier run made all of them" if found else images.trouble()
            return Waits("No images", left, "Choose other images")
        nothing_known = all(kind.trouble for kind in kinds)
        if nothing_known and (not kinds or images.reading()):
            return Waits(READING, busy=True)
        if nothing_known:
            unread = f"{base(files[0])}: {kinds[0].trouble}" if len(files) == 1 else f"None of them can be read. {base(files[0])}: {kinds[0].trouble}"
            return Waits("No images", unread, "Choose other images")
        if self.idle():
            return Waits(counted(len(files), "image"), self.idle(), self.WHAT_TO_CHOOSE, None, heading="You have")
        if self._places_problem():
            return Waits("", "", self._places_problem())
        problem = self._names_problem(tasks)
        return Waits("", problem, "Choose another folder, or other names") if problem else None

    def refresh(self, *_):
        """Something has changed: say what the next run would make."""
        if self._runner is not None or self._starts:
            return
        self._settle.stop()
        if self._ran:  # (the run may have added to the folder, or somebody else has)
            self._ran = self._goes_on = False
            self.banner.hide()
            self._looked_at = None
        images = self.images
        images.offer()
        name = images.name()
        self.setWindowTitle(f"{name} — {self.NAME}" if name else self.NAME)
        self.show_settings(not images.none_chosen())
        if images.none_chosen():
            self.pages.setCurrentIndex(START)
            self.start_page.look(self.start_note)
            self.main_button.setText(self.VERB)
            self._say("", "Choose the images first")
            return
        self.pages.setCurrentIndex(READY)
        kinds = list(images.kinds().values())
        if kinds:
            self.follow(kinds)
        self._suggest()
        found, files, cannot = images.files(), self.files(), self.cannot_be()
        tasks = [] if self._places_problem() else self.outputs(files)
        waits = self._what_waits(found, files, kinds, tasks)
        # (of one image alone it is said in the place of the number)
        cannot = {path: cannot[path] for path in files if path in cannot} if len(files) > 1 else {}
        can, tasks = [path for path in files if path not in cannot], [task for task in tasks if task[0] not in cannot]
        if waits is None and not can:
            why = f"Not one of them can be {self.DONE}. {base(files[0])}: {cannot[files[0]]}"
            waits = Waits("No files", why, "Choose other images, or something else")
        self._say_ready(can, tasks, kinds, waits, cannot)
        self.main_button.setText(self.verb(can or files))
        if waits is not None:
            self.cannot(waits.to_do or waits.count)
            return
        self.will(self.promise(files))
        self._look_at_place(tasks)

    def _learnt(self):
        """More is known of the images. (What a run has made stays on the page: it may have
        been over sooner.)"""
        if not self._ran:
            self.refresh()

    def verb(self, files):
        """The words of the main button."""
        if not files:
            return self.VERB
        return f"{self.VERB} {'the image' if len(self.images.files()) == 1 else counted(len(files), 'image')}"

    def promise(self, files):
        """What stands in the foot."""
        return "The image itself stays as it is" if len(files) == 1 else "The images themselves stay as they are"

    def _say_ready(self, files, tasks, kinds, waits, cannot):
        """The page says what one will get of the ``files``, or what is in the way; and of
        which others nothing, ``cannot`` {image: why not}."""
        page = self.ready_page
        noun = ("CASA image", "CASA images") if self.makes_casa_images() else ("FITS file", "FITS files")
        self._facts = self.facts(files, tasks)
        # (a line ends between two of them, not in one)
        said = "\u00a0· ".join(part.replace(" ", "\u00a0") for part in (self._facts, *self._how_large(kinds, files)) if part)
        said = said[:1].upper() + said[1:]
        if waits is None:
            page.say_ready(counted(len(tasks), *noun), said, tasks, self.images.reading())
        elif waits.heading:
            page.say(waits.heading, waits.count, waits.said, waits.tone)
        elif waits.count:
            page.say_waits(waits.count, waits.said, waits.tone, waits.busy)
        else:
            page.say_problem(counted(len(tasks or files), *noun), waits.said or said, waits.tone if waits.said else None)
        self._say_folder(files if waits is None else [])
        page.put("There already")
        page.say_cannot(cannot if files else {})  # (else it is said of all)
        left = self.left_out
        page.put("Left out", counted(left, "image") if left else "", "an earlier run made it" if left == 1 else "an earlier run made them")
        lines = [Line(image, output) for image, output, *_ in tasks] if waits is None else [Line(path) for path in files]
        self.table.show_lines([Line(image, said=why, state=CANNOT) for image, why in cannot.items()] + lines)

    def _say_folder(self, images, aside="", tone=None):
        """Where the new files of ``images`` go: one folder, or one of that name in each of theirs."""
        folders = sorted({self.output_dir_for(folder) for folder in {os.path.dirname(image) for image in images}})
        page = self.pages.currentWidget()
        if len(folders) > 1:
            page.put("Folder", self.out_dir_edit.text().strip(), aside or "in the folder of each image", tone)
        else:
            page.put("Folder", told_path(folders[0]) if folders else "", aside, tone)

    def _how_large(self, kinds, files):
        """How large the new files are together and how long they take, about."""
        self._large = self.bytes_made(kinds, files) if kinds and files else None
        if self._large is None:
            return ()
        return f"about {size_text(self._large)}", roughly(self.seconds(kinds, files))

    def seconds(self, kinds, files):
        """About how long a run takes."""
        return 0

    # ------------------------------------------------------------ where they go
    def _look_at_place(self, tasks):
        """See what is there already, and whether there is room, on a thread."""
        key = tuple((image, output) for image, output, *_ in tasks)
        if key == self._looked_at:
            self._say_place(self._place)
            return
        self._looked_at, self._place = key, Place()
        if self._look is not None:
            self._look.stopped = True
        self._look = ask_in_background(key, partial(look_at_place, list(tasks)), self._take_place)

    def _take_place(self, key, place):
        if key != self._looked_at or self._runner is not None or self._ran:
            return
        self._place = place if isinstance(place, Place) else Place()
        self._say_place(self._place)

    def _say_place(self, place):
        page, images = self.ready_page, [image for image, _output in self._looked_at]
        if place.trouble:
            page.put("Folder", place.trouble, tone="warning")
            self.cannot("Choose another folder to save in")
            return
        if place.free < (self._large or 0):
            self._say_folder(images, f"its disk has room for {size_text(place.free)} only", "warning")
        elif place.new:
            self._say_folder(images, "a new folder")
        there, total = len(place.there), len(self._looked_at)
        if not there:
            return
        page.put(
            "There already", "The file" if there == total == 1 else f"All {there:,} files" if there == total > 2 else
            "Both files" if there == total else f"{there:,} of the {total:,} files", "you will be asked whether to replace them"
            if there > 1 else "you will be asked whether to replace it")
        self.table.show_lines(
            line._replace(state=THERE, said="there already") if line.output in place.there else line for line in self.table.lines())

    # ---------------------------------------------------------------------- the run
    def ready(self):
        """Look at the folder once more; whether a run can start."""
        self._settle.stop()
        self.images.look_again()
        self.refresh()
        if self.images.listing() is not None:
            try:
                wait_for(self, "Reading the folder…", self.images.listing())
            except Cancelled:
                return False
            self.images.take_listing()
            self.refresh()
        return self.main_button.isEnabled()

    def go(self):
        if self._goes_on:
            self._take_up()
        elif self._runner is None and not self._starts and self.ready():
            self._starts = True
            try:
                tasks = self.outputs_to_make(self.files())
                if tasks:
                    self.run(tasks)
            finally:
                self._starts = False
            if not tasks:
                self.refresh()  # (more may be known of the images by now)

    def outputs_to_make(self, images):
        """What a run makes of ``images``, as (image, output, its Stokes plane
        or None for all) for each file, once it is sure that they can be
        written and the user has said, if some are there already, whether to
        replace or skip those. None: the run is off."""
        try:
            if self.stokes() == APART:
                planes = run_in_background(self, "Reading which Stokes planes the images have…", stokes_planes, images)
                tasks = self._apart(images, planes)
            else:
                tasks = self.outputs(images)
        except Cancelled:
            return None
        except Exception as e:
            self.fail(reason(e), ("Another folder…", self.choose_output_folder))
            return None
        self._to_replace = frozenset()
        skipped = self._to_skip(tasks)
        if skipped is None:
            return None
        self._lines = lines = [
            Line(image, output, SKIPPED, "there already") if output in skipped else Line(image, output, WAITS)
            for image, output, *_ in tasks]
        self._rows_of = [row for row, line in enumerate(lines) if line.state == WAITS]
        return [tasks[row] for row in self._rows_of]

    def _to_skip(self, tasks):
        """Which of the outputs of ``tasks`` are left as they are: they are there already,
        and the user said so, who may have them replaced as well. None: the run is off."""
        try:
            there = run_in_thread(self, "Looking at the folder…", existing_outputs, tasks) - self._to_replace
        except Cancelled:
            return None
        except Exception as e:
            self.fail(reason(e), ("Another folder…", self.choose_output_folder))
            return None
        cannot = self.cannot_be()  # (none of these is counted: there will be no file of it)
        total = sum(image not in cannot or output in there for image, output, *_ in tasks)
        answer = self.ask_to_replace(there, total) if there else "skip"
        if answer == "replace":
            self._to_replace |= there
        return {"replace": set(), "skip": there}.get(answer)

    def ask_to_replace(self, there, total):
        """Ask what to do about the outputs ``there`` already, of ``total``:
        "replace" or "skip" them, or None: do nothing."""
        n = len(there)
        one, some = n == 1, n < total
        path = next(iter(there))
        folder = told_path(os.path.dirname(path))
        if total == 1:
            text = f"It is in {folder} already."
        elif some:
            text = f"{n:,} of the {total:,} files {'is' if one else 'are'} there already, in {folder}."
        else:
            text = f"{'Both' if n == 2 else f'All {n:,}'} files are there already, in {folder}."
        them = "it" if one else "them"
        box = message_box(
            self, QMessageBox.Question, f"Replace {base(path) if one else f'{n:,} files'}?", as_typed(text),
            buttons=QMessageBox.NoButton)
        replace = box.addButton(f"Replace {them}", QMessageBox.AcceptRole)
        replace.setObjectName("DangerButton")
        skip = box.addButton(f"Skip {them}", QMessageBox.YesRole) if some else None  # (it stands after the others)
        leave = box.addButton("Cancel", QMessageBox.RejectRole)
        leave.setObjectName("GhostButton" if some else "PlainButton")
        box.setDefaultButton(skip or leave)
        box.setEscapeButton(leave)
        box.exec_()
        if box.clickedButton() is replace:
            return "replace"
        return "skip" if skip is not None and box.clickedButton() is skip else None

    def start_batch(self, worker, tasks):
        """Run ``worker`` on the (image, output, ...) ``tasks``, those that
        outputs_to_make gave, each with what else the worker is to know."""
        self._begin(worker, tasks, self._lines)

    def _begin(self, worker, tasks, lines):
        """``lines`` is the table, of which the ``tasks`` are to make the rows in
        ``_rows_of``."""
        self._worker, self._goes_on, self._leaves_after = worker, False, False
        self._failed = {}  # of the tasks: why it could not be done
        self._made = sum(line.state == MADE for line in lines)
        self._total = sum(line.state != SKIPPED for line in lines)
        page = self.page_of_run(lines)
        self.pages.setCurrentWidget(page)
        for name in FilesPage.ROWS:
            page.put(name)
        self._say_folder([line.image for line in lines])
        self.table.show_lines(lines, signs=True)
        self.start_job(self.DOING, self.stop_batch)
        runner = self._runner = BatchRunner(worker, tasks, processes_at_once(), parent=self, cleanup=discard_output)
        runner.result.connect(self._on_result)
        runner.error.connect(self._on_error)
        runner.finished.connect(self._on_finished)
        self._say_run()
        runner.start()

    def batch_running(self):
        return self._runner is not None

    def stop_batch(self):
        if self._runner is not None:
            self._runner.abort()

    def _say_run(self):
        self._say_count(self.DOING)
        self.progress(self._made + len(self._failed), self._total)

    def _say_count(self, heading):
        failed = f"{len(self._failed):,} could not be {self.DONE}" if self._failed else ""
        self.files_page.say(
            heading, f"{self._made:,} of {counted(self._total, *FILES)}", " · ".join(filter(None, (self._facts, failed))))

    def _on_result(self, index, value):
        self._made += 1
        self._take(index, MADE, value if isinstance(value, str) else "")

    def _on_error(self, index, message):
        self._failed[index] = message
        self._take(index, FAILED, message)

    def _take(self, index, state, said):
        row = self._rows_of[index]
        self.table.put(row, self.table.lines()[row]._replace(state=state, said=said))
        self._say_run()

    def _on_finished(self):
        runner, self._runner = self._runner, None
        runner.wait()  # "finished" comes just before the thread ends
        runner.deleteLater()
        self._ran = True
        lines = self.table.lines()
        # What is not made is what the next run takes up, if it is to go on. What failed
        # comes first in the table: with the rest all is well
        left = [(task, row) for task, row in zip(runner.tasks, self._rows_of) if lines[row].state != MADE]
        if self._failed:
            order = sorted(range(len(lines)), key=lambda row: lines[row].state != FAILED)
            self.table.show_lines([lines[row] for row in order], signs=True)
            now_at = {row: at for at, row in enumerate(order)}
            left = [(task, now_at[row]) for task, row in left]
        self._left = left
        self.made_images = [line.output for line in lines if line.state == MADE]
        self.main_button.setText(self.AGAIN)
        if any(line.state == WAITS for line in lines):  # (else it was stopped as it ended)
            self._stopped()
        elif self.made_images:
            self._done()
        else:
            self._not_one()
        if self._leaves_after:
            self.reject()

    def _stopped(self):
        self._say_count("Stopped")
        self._goes_on = bool(self.made_images)
        self.stopped("What was done by then is kept" if self._goes_on else "Stopped")
        if self._goes_on:
            self.main_button.setText(self.GO_ON)
            self.cancel_button.setText("Close")  # (there is nothing that it would take back)

    def _done(self):
        made, failed = counted(len(self.made_images), *FILES), len(self._failed)
        self.files_page.say("Done", f"{len(self.made_images):,} of {counted(self._total, *FILES)}" if failed else made, self._facts)
        path = self.made_images[0] if len(self.made_images) == 1 else os.path.dirname(self.made_images[0])
        folders = len(set(map(os.path.dirname, self.made_images)))  # (the first of them stands beside it)
        said = f"{made} saved in {folders} folders" if folders > 1 else f"{made} saved"
        self.finish(said, path, self.way_on())
        if failed:
            them = base(self._left[0][0][0]) if failed == 1 else f"{failed:,} of the {self._total:,} files"
            self.banner.say(self._could_not(them), "warning", self._again())

    def _not_one(self):
        self.files_page.say("Not done", f"None of the {counted(self._total, *FILES)}" if self._total > 1 else "No file", self._facts)
        them = base(self._left[0][0][0]) if self._total == 1 else f"The {self._total:,} files"
        self.fail(self._could_not(them), self._again())

    def _could_not(self, them):
        """That the run made nothing of ``them``, and why."""
        why = set(self._failed.values())
        if len(why) == 1:
            return because(f"{them} could not be {self.DONE}", clause(why.pop()))
        return f"{them} could not be {self.DONE}: the reason stands beside each."

    def _again(self):
        return "Try again", self._take_up

    def _take_up(self):
        """Work on what is left of the last run: what failed, or what it had not come to.
        (Some of it may be there by now, made by somebody else.)"""
        if self._starts:
            return
        self._starts = True
        try:
            skipped = self._to_skip([task for task, _row in self._left])
        finally:
            self._starts = False
        if skipped is None:
            return
        lines, left = list(self.table.lines()), []
        for task, row in self._left:
            if task[1] in skipped:
                lines[row] = lines[row]._replace(state=SKIPPED, said="there already")
            else:
                lines[row] = lines[row]._replace(state=WAITS, said="")
                left.append((task, row))
        if not left:
            self.refresh()
            return
        self._rows_of = [row for _task, row in left]
        self._begin(self._worker, [task for task, _row in left], lines)

    # -------------------------------------------------------------- what it has made
    def way_on(self):
        """What the accented button does once the run is over, (a verb, what it does), or None."""
        return ("Open in a new tab", self.open_result) if hasattr(self.parent(), "open_path") else None

    def open_result(self):
        """Open the first image the run made in a new tab of the main window."""
        self.open_in_viewer(self.made_images[0])

    def open_in_viewer(self, path):
        window = self.parent()
        if hasattr(window, "open_path"):
            window.open_path(path, window.add_new_tab(base(path)))
            bring_forward(window, stays=True)

    # ------------------------------------------------------------------- to leave it
    def event(self, event):
        if event.type() == QEvent.WindowActivate:
            self._look_at_main_window()
        return super().event(event)

    def begin_with(self, image):
        """The window was asked for once more, with ``image`` on screen."""
        if self._runner is None:
            self._ran = True  # (what it says of a run is over)
            self.images.look_at(image)
            self.refresh()

    def _look_at_main_window(self):
        """The image on screen may be another by now. (Not once the window has made
        something: what is on screen then is likely that.)"""
        shown = getattr(self.parent(), "file_on_screen", None)
        if shown is not None and self._runner is None and not self.made_images:
            self.images.look_at(shown())

    def work_to_stop(self):
        """What closing the window stops, for SolarViewer to ask about as it closes."""
        if self._runner is None or self._runner.aborted:
            return ""
        return f"{super().work_to_stop()}: {self._made:,} of {counted(self._total, *FILES)} done (they stay)"

    def may_leave(self):
        """Whether the window may close now. One that is at work asks, and closes when
        that has stopped."""
        if self._runner is None:
            return super().may_leave()
        if self.work_to_stop():
            if not ask(self, "Stop and close?", f"{self.work_to_stop()}.", "Stop and close", "Keep it open"):
                return False
            self.stop_work()
        self._leaves_after = self._runner is not None
        return not self._leaves_after
