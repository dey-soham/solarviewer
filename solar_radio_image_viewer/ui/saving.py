"""
Saving a file where the user says, and showing where it is.

Whatever is saved, the dialog that asks for the place starts in the folder of
what was saved last; before anything was, in that of the data. Preferences can
name one folder for it all.
"""

import errno
import os
import re
import shutil

from PyQt5.QtCore import QBuffer, QSettings, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QFileDialog

from ..processing.fits_io import is_casa_image
from ..processing.stokes import IN_TITLES
from ..utils.reasons import FULL, NO_FOLDER, NO_ROOM, NO_WRITING, NOT_ALLOWED, why_failed
from ..utils.saved_settings import saved
from ..utils.whole_files import LEAST_FREE, whole_file
from ..utils.words import told_path
from .busy import asking
from .errors import ask
from .recent_files import ask_disk

FOLDER = "save/folder"  # (setting) of what was saved last
ALWAYS = "save/always"  # (setting) the one that everything is saved in; "": that of what was saved last
ELSEWHERE = "Save elsewhere…"  # the link behind what could not be saved: it asks for another place

TIME = re.compile(r"(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d) UTC")
MHZ = re.compile(r"([\d.]+) MHz")
# What a title says that a name need not, or says in signs that not every
# keyboard has: fractions of a second, "Channel 3 / 5", "40.0–120.0 MHz"
SHORTER = (
    (r"(:\d\d)\.\d+", r"\1"), (r"^(\w+ \d+) / \d+$", r"\1"), ("–", "-"), ("−", "minus"), (",", ""),
    *((rf"\b{said}\b", product) for product, said in IN_TITLES.items()),  # (a name has no "/")
)
NOT_IN_NAMES = re.compile(r'[\\/:*?"<>|\s]+')  # (of files, on any system)


def save_folder(first="", last=None):
    """Where a dialog that saves starts: the folder that Preferences have for it,
    or that of what was saved last (``last``, of something that goes by itself), if it
    is still there, else ``first``."""
    folders = saved(ALWAYS, ""), last or saved(FOLDER, "")
    there = ask_disk(os.path.isdir, [folder for folder in folders if folder])
    return next((folder for folder in folders if there.get(folder)), first)


def remember_folder(path):
    """The next dialog that saves starts in the folder of ``path``."""
    QSettings("SolarViewer", "SolarViewer").setValue(FOLDER, os.path.dirname(os.path.abspath(path)))


def times_between(titles, to=" to "):
    """From when to when the images were taken that have these ``titles``, each a list of
    facts, "2023-03-10 13:25:00 to 13:29:54 UTC"; "" if all are of one time, or none says it."""
    times = [match for title in titles for fact in title if (match := TIME.fullmatch(re.sub(*SHORTER[0], fact)))]
    if len({match[0] for match in times}) < 2:
        return ""
    first, last = (when(times, key=lambda match: match[0]) for when in (min, max))
    return f"{first[1]} {first[2]}" + (f"{to}{last[2]}" if first[1] == last[1] else f" to {last[1]} {last[2]}") + " UTC"


def telling_name(titles, to_the_second=True):
    """The name, without an extension, of a file with images that have these
    ``titles``, each a list of facts: when they were taken, then what they have
    in common, "2023-03-10 13.26.41 UTC 110.74 MHz", or of several "2023-03-10
    13.25.00-13.29.54 UTC 110.74 MHz 6 images". "" if one says no time: the
    name of its file says more, then. Not ``to_the_second``: with the parts of
    one, as of images that come faster."""
    for long, short in SHORTER if to_the_second or len(titles) > 1 else SHORTER[1:]:
        titles = [[re.sub(long, short, fact) for fact in title] for title in titles]
    if not all(any(re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d", fact) for fact in title) for title in titles):
        return ""
    facts = [fact for fact in titles[0] if all(fact in title for title in titles)]
    if len(titles) > 1:
        if ends := times_between(titles, to="-"):
            facts.insert(0, ends)
        frequencies = {float(match[1]): match[1] for title in titles for fact in title if (match := MHZ.fullmatch(fact))}
        if len(frequencies) > 1:
            facts.append(f"{frequencies[min(frequencies)]}-{frequencies[max(frequencies)]} MHz")
        facts.append(f"{len(titles)} images")
    name = re.sub(r"(?<=\d):(?=\d)", ".", " ".join(facts))
    return NOT_IN_NAMES.sub(lambda found: " " if found[0].isspace() else "_", name).strip(" .")


def may_replace(parent, path):
    """Whether what is at ``path`` may be replaced, as the user says."""
    name = os.path.basename(path.rstrip("/"))
    return ask(parent, f"Replace {name}?", "What is there under this name would be lost.", "Replace it", "Keep it")


def ask_another_name(parent, title, why):
    """The name typed cannot be taken: ``title`` says what has it, ``why`` what that
    means. Whether the user is to be asked for another."""
    return ask(parent, title, why, "Choose another name…", harmless=True)


def ask_save_path(parent, title, name, filters, *suffixes):
    """Where the user says to save, and the filter chosen; ``("", "")`` for
    nowhere. It starts with ``name`` (or, for a folder, without one) in the
    folder of what was saved last, or in that which ``name`` has if nothing was.
    A name without one of ``suffixes`` gets that of the filter, or else the
    first: the file dialog has asked about the name as typed only, so this asks
    before a file that bears the full one is replaced."""
    folder, name = (name, "") if os.path.isdir(name) else os.path.split(name)
    name = os.path.join(save_folder(folder), name)
    while True:
        with asking():
            path, chosen = QFileDialog.getSaveFileName(parent, title, name, filters)
        if not path:
            return path, chosen
        remember_folder(path)
        if path.lower().endswith(suffixes):
            return path, chosen
        path += next((suffix for suffix in suffixes if f"*{suffix})" in chosen), suffixes[0])
        if not os.path.exists(path) or may_replace(parent, path):
            return path, chosen
        name = path


def save_image(image, path, kind):
    """The QImage ``image`` as the file ``path`` of ``kind`` ("PNG"), whole or
    not at all: raises OSError if it could not be written. (Qt would say that
    it was, of one that no longer fitted on the disk.)"""
    data = QBuffer()
    data.open(QBuffer.WriteOnly)
    if not image.save(data, kind):
        raise OSError(f"It cannot be written as {kind}")
    with whole_file(path) as unfinished, open(unfinished, "wb") as file:
        file.write(data.data())


def why_not_written(error, path):
    """Why ``path`` could not be written, in plain words that end a sentence:
    "the disk is full". A program that writes for this one, as an encoder,
    says only that it has ended: so the disk is looked at as well (one of the
    network that does not answer is not waited for)."""
    path = str(path)
    return ask_disk(lambda path: _by_the_disk(error, path), [path]).get(path) or why_failed(error, writing=True)


def _by_the_disk(error, path):
    folder = os.path.dirname(os.path.abspath(path))
    number = getattr(error, "errno", None)
    there = os.path.isdir(folder)  # (if not, it may be that one that could not be made)
    if number in NO_ROOM or there and shutil.disk_usage(folder).free < LEAST_FREE:
        return FULL
    if number in NOT_ALLOWED or there and not os.access(folder, os.W_OK):
        return NO_WRITING
    if not there and number != errno.ENOTDIR:
        return NO_FOLDER
    return why_failed(error, writing=True)


def could_not_save(path, error):
    """(what is said of a ``path`` that could not be written, why): "sun.png could not
    be saved", "the disk is full". With it goes a link to ELSEWHERE."""
    path = path.rstrip("/")
    return f"{os.path.basename(path)} could not be saved", why_not_written(error, path)


def not_written(path, error):
    """That the file ``path`` could not be written, and why, in a sentence."""
    return f"{told_path(path)} could not be written: {why_not_written(error, path)}."


def no_writing_in(folder):
    """What is said of a ``folder`` in which nothing can be saved."""
    return f"Files cannot be written in {told_path(folder)}"


def show_in_folder(path):
    """Open the folder holding ``path`` in the system's file manager."""
    folder = path if os.path.isdir(path) and not is_casa_image(path) else os.path.dirname(os.path.abspath(path))
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
