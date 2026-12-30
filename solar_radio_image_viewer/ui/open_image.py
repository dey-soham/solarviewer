"""
Asking for a file to open: an image (a FITS file, or a CASA image, which is a
folder), a dynamic spectrum, which is a FITS file too, a folder of images or a saved
session. One window asks for them all (ui/open_window.py).
"""

import os

from PyQt5.QtCore import QUrl
from PyQt5.QtWidgets import QApplication, QDialog

# What the window is asked for: images and dynamic spectra, a folder of images, saved
# sessions, or whatever the main window opens, regions and a folder of images among it
IMAGES, A_FOLDER, SESSIONS, EVERYTHING = "images", "a folder", "sessions", "everything"
MANY_FILES = 12  # more than this many are not opened in a tab each without a question
MOST_PATHS = 50  # so many lines are taken for paths by their looks: more may be a text about something


def path_from_text(text):
    """The path that ``text``, typed or pasted, names: without the quotes a
    shell or a file manager puts round it, a file:// address as its path, "~"
    as the home folder and $DATA as what the environment says it is."""
    text = text.strip().strip("'\"")
    if text.startswith("file:"):
        return QUrl(text).toLocalFile()
    return os.path.expanduser(os.path.expandvars(text))


def copied_paths(any_text=False):
    """The paths that were copied: files in a file manager, or lines of text that name
    one each (of many lines, as a terminal lists a folder, one of the first has to be
    there). None of a text that is something else, unless ``any_text`` will do: the
    name of a folder in the one that is shown."""
    copied = QApplication.clipboard().mimeData()
    if copied is None:
        return []
    if copied.hasUrls():
        return [url.toLocalFile() for url in copied.urls() if url.isLocalFile()]
    paths = [path_from_text(line) for line in copied.text().splitlines() if line.strip()]
    if any_text or not all(map(_looks_like_path, paths)):
        return paths if any_text else []
    return paths if len(paths) <= MOST_PATHS or any(map(os.path.exists, paths[:MOST_PATHS])) else []


def _looks_like_path(text):
    """Whether ``text`` can be meant as a path: it is there, or is written as one."""
    return bool(text) and len(text) < 4096 and (os.sep in text or os.path.exists(text))


def _choose(parent, title, start, opens, several=True, verb="Open", within=False):
    """The paths chosen in the window, [] if it was cancelled. ``verb``: what is done
    with them then. ``within``: see choose_folder."""
    from .open_window import OpenWindow  # (loaded when it is first asked for)

    window = OpenWindow(parent, title, start, opens, several, verb=verb, within=within)
    try:
        return window.chosen if window.exec_() == QDialog.Accepted else []
    finally:
        window.deleteLater()


def choose_to_open(parent, start=""):
    """What the user wants to see: the paths of images, dynamic spectra and saved
    sessions, or of one folder of images; [] if cancelled. ``start`` is the folder to
    begin in, or a file in it."""
    return _choose(parent, "Open", start, EVERYTHING)


def choose_image(parent, caption, directory="", verb="Choose"):
    """A FITS file or CASA image chosen by the user, or "" if cancelled. ``verb``: what
    is done with it then, for the main button."""
    return next(iter(choose_images(parent, caption, directory, verb, several=False)), "")


def choose_images(parent, caption, directory="", verb="Choose", several=True):
    """The FITS files and CASA images chosen by the user; [] if cancelled."""
    return _choose(parent, caption, directory, IMAGES, several, verb)


def choose_folder(parent, caption, start="", within=False):
    """A folder of images chosen by the user, or "" if cancelled. ``start`` is the folder
    to begin in, or a file in it. ``within``: images in the folders of it will do, too."""
    return next(iter(_choose(parent, caption, start, A_FOLDER, False, "Use this folder", within)), "")


def choose_session(parent, start=""):
    """A saved session chosen by the user, or "" if cancelled. ``start`` is a folder, or
    the session to stand on."""
    return next(iter(_choose(parent, "Open session", start, SESSIONS, several=False)), "")
