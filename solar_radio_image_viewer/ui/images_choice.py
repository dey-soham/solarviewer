"""
Which images a window works on (ui/batch_window.py): the one on screen, those of its folder,
or files that the user chose. The choice stands in the head of the window, before the
line that says how many they are and where.

A folder is listed on a thread, as one on the network can take any time, and what its
images are is read in the processes of ``series_pool``: only of some of them, spread
over the folder, for they are nearly always of one kind. Where those lack something, it
is read of all (``look_at_all``).
"""

import glob
import os
import threading
from concurrent.futures import Future, wait

from PyQt5.QtCore import QObject, QTimer, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QWidget

from ..processing.conversions import Kind, kind_of
from ..processing.fits_io import image_stem, is_casa_image, is_fits
from ..utils.words import counted
from .card import Card
from .controls import Segments
from .download_parts import ask_in_background
from .open_image import choose_folder, choose_images
from .recent_files import last_image_folder
from .saving import told_path
from .styles import SPACE_S, set_tone
from .widgets import PathEdit, link_button, segmented

ONE, FOLDER, CHOSEN = range(3)
SCAN_DELAY_MS = 300  # after the last keystroke in the folder or the names
SCAN_WAIT_S = 0.1  # a folder listed within this shows nothing of it
SCAN_POLL_MS = 50
LOOKED_AT = 60  # images of a folder, for what they are
CARD_WIDTH = 400
USUAL = "*.fits", "*.image", "*.fit*", "*.fts*"  # how images are named


def base(path):
    return os.path.basename(path.rstrip("/\\"))


def _plain(path):
    """``path`` without the slash that may stand at the end of a CASA image's."""
    return os.path.normpath(path) if path else ""


def beside(image, pattern="*.fits"):
    """The folder and the pattern of the images like ``image``, the one open
    in the main window: its folder, and the ending of its name. Without one,
    no folder and ``pattern``."""
    if not image:
        return "", pattern
    name = base(image)
    ending = name[len(image_stem(name)):] or os.path.splitext(name)[1]
    return os.path.dirname(image), f"*{ending}"


def _scan_folder(future, folder, patterns):
    """Into ``future``: the first of the ``patterns`` that images in ``folder`` match,
    these, and why nothing can be said of them, or ""."""
    folder, found = os.path.expanduser(folder), (patterns[0], [], "")
    try:
        for pattern in patterns:
            files = sorted(glob.glob(os.path.join(glob.escape(folder), pattern)))  # (one named "run [2]" is no pattern)
            files = [path for path in files if is_fits(path) or is_casa_image(path)]
            if files:
                found = pattern, files, ""
                break
        else:
            if not os.path.isdir(folder):
                found = patterns[0], [], "There is no such folder"
            elif not os.access(folder, os.R_OK | os.X_OK):
                found = patterns[0], [], "You have no permission to look into this folder"
    except (OSError, ValueError):
        pass
    future.set_result(found)


def _side_by_side(field, *buttons):
    row = QHBoxLayout()
    row.setSpacing(SPACE_S)
    row.addWidget(field, 1)
    for button in buttons:
        row.addWidget(button)
    return row


def _spread(paths, number):
    """``number`` of ``paths``, from the first to the last."""
    if len(paths) <= number:
        return list(paths)
    return [paths[round(at * (len(paths) - 1) / (number - 1))] for at in range(number)]


def _kinds(paths, lacks, cancelled):
    from ..processing.series_pool import series_pool

    module = "solar_radio_image_viewer.processing.conversions"
    return {paths[at]: kind for at, kind in series_pool.run(module, "kinds_of", paths, lacks, cancelled=cancelled) if kind is not None}


class ImagesChoice(QObject):
    """See the module. ``changed`` tells that there are others now, and ``learnt`` that
    more is known of them: ask ``files()``, ``waits()``, ``trouble()`` and ``kinds()``;
    these say what an image lacks for a conversion if the window asks for that (``lacks``)."""

    changed = pyqtSignal()
    learnt = pyqtSignal()

    def __init__(self, window, image="", lacks=True):
        super().__init__(window)
        self.window, self.image, self._lacks = window, _plain(image), lacks
        self.folder, pattern = beside(self.image)
        self.patterns = (pattern,)  # the first of them that there are images of
        self.chosen = []
        self.which = FOLDER
        self._listed_of = None  # (folder, patterns) that _listed is, or will be, of
        self._listed, self._closed = [], ""  # and why there are none, if the folder cannot be read
        self._listing = None  # the Future of it, while it is under way
        self._known = {}  # path -> its Kind
        self._before = {}  # the same, until the files have been looked at once more
        self._asked = None  # the paths whose kinds are being read
        self._reading = False  # whether some of them are not known
        self._all_of = None  # of which images each is looked at, not some of them
        self._card = None

        self.choice: Segments = segmented(("This image", "This folder", "Chosen files"))
        self._words = [self.choice.layout().itemAt(at).widget() for at in range(3)]
        for button, tip in zip(self._words, (
            "The image on screen alone", "The images of a folder: those of the image on screen, or another", "One file, or several, that you choose",
        )):
            button.setToolTip(tip)
        self._lead = window.head.add_lead(QWidget())
        lead = _side_by_side(self.choice)
        lead.setContentsMargins(0, 0, SPACE_S, 0)  # (what is chosen stands apart from the choice)
        self._lead.setLayout(lead)
        self.choice.chosen.connect(self._choose)
        self._words[FOLDER].setChecked(True)

        self._typed = QTimer(self, singleShot=True, interval=SCAN_DELAY_MS, timeout=self._take_typed)
        self._poll = QTimer(self, interval=SCAN_POLL_MS, timeout=self._look_at_listing)

    # ---------------------------------------------------------------- which they are
    def files(self):
        """The images; none yet while a slow folder is being listed."""
        if self.which == ONE:
            return [self.image] if self.image else []
        if self.which == CHOSEN:
            return self.chosen
        if not self.folder or not self.pattern:
            return []
        if (self.folder, self.patterns) != self._listed_of:
            self._list((self.folder, self.patterns))
        return self._listed

    @property
    def pattern(self):
        return self.patterns[0]

    def waits(self):
        """Whether the folder is still being listed."""
        return self.which == FOLDER and self._listing is not None

    def listing(self):
        """The Future to wait for, None if there is none."""
        return self._listing if self.waits() else None

    def none_chosen(self):
        """Whether nobody has said yet which."""
        return not (self.image if self.which == ONE else self.chosen if self.which == CHOSEN else self.folder)

    def trouble(self):
        """Why there are none, "" if there are."""
        if self.files() or self.waits():
            return ""
        if self.none_chosen():
            return "Choose the images"
        if self.which == FOLDER and not self.pattern:
            return "Say how the files are named, such as *.fits"
        if self.which == FOLDER and self._closed:
            return self._closed
        return f"No image in {base(self.folder) or self.folder} is named {self.pattern}"

    def subject(self):
        """What the window works on, in one line."""
        files = self.files()
        if self.waits():
            return f"Reading {base(self.folder)}…"
        if len(files) == 1 and self.which != FOLDER:
            return base(files[0])
        if self.which == CHOSEN and files:
            folders = {os.path.dirname(path) for path in files}
            where = f"in {base(next(iter(folders)))}" if len(folders) == 1 else f"in {len(folders)} folders"
            return f"{counted(len(files), 'image')} {where}"
        if files:
            return f"{counted(len(files), 'image')} in {base(self.folder) or self.folder}"
        return "No images yet" if self.none_chosen() else self.trouble()

    def name(self):
        """The thing for the title of the window."""
        if self.which == FOLDER:
            return base(self.folder)
        files = self.files()
        return base(files[0]) if len(files) == 1 else counted(len(files), "image") if files else ""

    # -------------------------------------------------------------- what they are
    def kinds(self):
        """The Kinds of those that were looked at so far, by path. Nothing is known
        yet of CASA images that were not opened, till they have been read."""
        files = self.files()
        looked_at = files if self._all_of == self._chosen_as() else _spread(files, LOOKED_AT)
        if files:  # (one at once: the one on screen, or the first)
            first = self.image if self.image in files else files[0]
            if first not in self._known and (first == self.image or not is_casa_image(first)):
                self._known[first] = kind_of(first, self._lacks)
            looked_at = list(dict.fromkeys((first, *looked_at)))
        unknown = [path for path in looked_at if path not in self._known]
        if unknown and self._asked != unknown:
            self._asked = unknown
            ask_in_background(unknown, lambda: _kinds(unknown, self._lacks, lambda: self._asked is not unknown), self._take_kinds)
        known, there = {**self._before, **self._known}, set(files)
        self._reading = any(path not in known for path in looked_at)
        return {path: known[path] for path in (*looked_at, *known) if path in there and path in known}

    def reading(self):
        """Whether some of those that are looked at are still to be read: at first
        ``kinds()`` knows of one alone."""
        return self._reading

    def look_at_all(self):
        """Look at each of them, not at some alone: these lack something that one of the
        others may have."""
        self._all_of = self._chosen_as()
        self.kinds()

    def _chosen_as(self):
        return self.which, self._listed_of, tuple(self.chosen)

    def _take_kinds(self, asked, kinds):
        if self._asked is not asked:
            return  # (there are other images by now)
        self._asked = None
        if isinstance(kinds, Exception):
            kinds = {}
        for path in asked:
            self._known[path] = kinds.get(path) or Kind(trouble="It could not be read")  # (its process ended on it)
        self._before = {}
        self.learnt.emit()

    def look_again(self):
        """The files may be others by now, also under the same names. (What was known of
        them holds until they have been read: what can be chosen hangs on it.)"""
        self._before, self._known = {**self._before, **self._known}, {}
        self._asked = None
        self._listed_of = None

    # ------------------------------------------------------------- listing a folder
    def _list(self, key):
        self._listed_of, self._listed, self._closed = key, [], ""
        future = self._listing = Future()
        threading.Thread(target=_scan_folder, args=(future, *key), name="batch-scan", daemon=True).start()
        wait([future], timeout=SCAN_WAIT_S)
        if not self.take_listing():
            self._poll.start()

    def take_listing(self):
        """Take the list of files, if it has come; whether it has. (One overtaken by
        another folder is dropped with its future.)"""
        if self._listing is not None:
            if not self._listing.done():
                return False
            pattern, self._listed, self._closed = self._listing.result()
            if (self.folder, self.patterns) == self._listed_of:  # (else others are wanted by now)
                self.patterns = (pattern,)
                self._listed_of = self.folder, self.patterns
                self._write_card()
        self._listing = None
        self._poll.stop()
        return True

    def _look_at_listing(self):
        if self.take_listing():
            self.changed.emit()

    # -------------------------------------------------------------- choosing others
    def offer(self):
        """The choice, the line after it and its link say what is chosen."""
        there = bool(self.image)
        self._words[ONE].setVisible(there)
        of_image = there and os.path.dirname(self.image) == self.folder
        self._words[FOLDER].setText("This folder" if of_image else "A folder")
        self._lead.setVisible(there or not self.none_chosen())
        self.choice.follow(at_once=True)
        changes = None if self.which == ONE else self.change
        self.window.set_subject(self.subject(), changes, "Change…" if not self.none_chosen() else "Choose images…")
        self.window.head.change_button.setToolTip(
            "Choose other files" if self.which == CHOSEN else "Another folder, or only some of its files")

    def choose(self, which):
        """Work on ``which`` of the three from now on."""
        self.which = which
        self._words[which].setChecked(True)
        self.changed.emit()

    def _choose(self, which):
        """The user pressed one of the three."""
        before = self.which
        if which == CHOSEN and not self.chosen and not self.choose_files():
            which = before
        elif which == FOLDER and not self.folder and not self.choose_folder():
            which = before
        self.choose(which)

    def change(self):
        """What "Change…" does."""
        if self.which == CHOSEN:
            self.choose_files()
        elif self.none_chosen():
            self.choose_folder()
        else:
            self._open_card()

    def choose_files(self):
        """Ask for files; whether some were chosen."""
        folder = os.path.dirname(self.chosen[0]) if self.chosen else self.folder
        files = choose_images(self.window, "Choose the images", folder or last_image_folder())
        if files:
            self.take_files(files)
        return bool(files)

    def choose_folder(self):
        """Ask for a folder; whether one was chosen."""
        folder = choose_folder(self.window, "Choose the folder of the images", self.folder)
        if folder:
            self.take_folder(folder)
        return bool(folder)

    def take_files(self, files):
        self.chosen = [os.path.abspath(path) for path in files]
        self.choose(CHOSEN)

    def take_folder(self, folder, pattern=None):
        """The images are those of ``folder`` that are named as ``pattern``: without
        one, as they were before, or else as images are named."""
        self.folder = os.path.abspath(os.path.expanduser(folder)) if folder else ""
        self.patterns = (pattern,) if pattern else tuple(dict.fromkeys(filter(None, (self.pattern, *USUAL))))
        self._write_card()
        self.choose(FOLDER)

    def look_at(self, image):
        """The main window shows ``image`` now."""
        image = _plain(image)
        if image == self.image:
            return
        its_folder = self.image and self.folder == os.path.dirname(self.image)
        self.image = image
        if image and (its_folder or not self.folder):
            self.folder, pattern = beside(image)
            self.patterns = (pattern,)
            self._write_card()
        if self.which == ONE and not image:
            self.which = FOLDER
            self._words[FOLDER].setChecked(True)
        self.changed.emit()

    # --------------------------------------------------------------- the card for a folder
    def _open_card(self):
        if self._card is None:
            self._make_card()
        self._write_card()
        self._say_found()
        self._card.open_at(self.window.head.change_button, "below")
        self.folder_edit.setCursorPosition(0)

    def _make_card(self):
        card = self._card = Card("Images", self.window, width=CARD_WIDTH)
        self.folder_edit = PathEdit()
        self.folder_edit.setPlaceholderText("The folder of the images")
        self.folder_edit.setToolTip("Its images are taken, not those of the folders inside it")
        browse = link_button("Choose…", lambda: card.ask(self.choose_folder), flush=True)
        browse.setToolTip("Choose another folder")
        card.add_row("Folder", _side_by_side(self.folder_edit, browse))
        self.pattern_edit = QLineEdit()
        self.pattern_edit.setPlaceholderText("*.fits, sun_*.fits, *.image")
        self.pattern_edit.setToolTip("Which of its files: * stands for any letters, ? for one")
        card.add_row("Files named", self.pattern_edit)
        self._found = QLabel()
        self._found.setObjectName("Hint")
        again = link_button("Read again", self._read_again, flush=True)
        again.setToolTip("Look into the folder once more: files may have come or gone")
        card.add_row("", _side_by_side(self._found, again))
        for edit, name in ((self.folder_edit, "Folder"), (self.pattern_edit, "Files named")):
            edit.setAccessibleName(name)
            edit.textEdited.connect(lambda _text: self._typed.start())
            edit.returnPressed.connect(self._take_typed)
        self.changed.connect(self._say_found)

    def _write_card(self):
        if self._card is not None:
            for edit, text in ((self.folder_edit, self.folder), (self.pattern_edit, self.pattern)):
                if edit.text() != text and not edit.hasFocus():
                    edit.setText(text)

    def _take_typed(self):
        self._typed.stop()
        folder = self.folder_edit.text().strip()
        self.folder, self.patterns = os.path.expanduser(folder), (self.pattern_edit.text().strip(),)
        self.changed.emit()

    def _read_again(self):
        self.look_again()
        self.changed.emit()

    def _say_found(self):
        if self._card is None:
            return
        files, trouble = self.files(), self.trouble()
        self._found.setText("Reading the folder…" if self.waits() else trouble or f"{counted(len(files), 'image')} found")
        set_tone(self._found, "warning" if trouble else None)
        self.folder_edit.setAccessibleDescription(told_path(self.folder))
