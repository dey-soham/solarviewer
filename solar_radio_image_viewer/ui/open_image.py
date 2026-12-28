"""
Asking for a file to open: an image (a FITS file, or a CASA image, which is a
folder), a dynamic spectrum, which is a FITS file too, a folder of images or a saved
session. One window asks for them all (ui/open_window.py).
"""

import os

from PyQt5.QtCore import QUrl
from PyQt5.QtWidgets import QApplication, QDialog

# What the window is asked for: images and dynamic spectra, saved sessions, or whatever
# the main window opens, regions and a folder of images among it
IMAGES, SESSIONS, EVERYTHING = "images", "sessions", "everything"
MANY_FILES = 12  # more than this many are not opened in a tab each without a question


def path_from_text(text):
    """The path that ``text``, typed or pasted, names: without the quotes a
    shell or a file manager puts round it, a file:// address as its path, "~"
    as the home folder and $DATA as what the environment says it is."""
    text = text.strip().strip("'\"")
    if text.startswith("file:"):
        return QUrl(text).toLocalFile()
    return os.path.expanduser(os.path.expandvars(text))


def copied_paths():
    """The paths on the clipboard: of the files copied in a file manager, or
    each line of a text as one."""
    copied = QApplication.clipboard().mimeData()
    paths = [url.toLocalFile() for url in copied.urls() if url.isLocalFile()]
    return paths or [path_from_text(line) for line in copied.text().splitlines() if line.strip()]


def _choose(parent, title, start, opens, several=True):
    """The paths chosen in the window, [] if it was cancelled."""
    from .open_window import OpenWindow  # (loaded when it is first asked for)

    window = OpenWindow(parent, title, start, opens, several)
    try:
        return window.chosen if window.exec_() == QDialog.Accepted else []
    finally:
        window.deleteLater()


def choose_to_open(parent, start=""):
    """What the user wants to see: the paths of images, dynamic spectra and saved
    sessions, or of one folder of images; [] if cancelled. ``start`` is the folder to
    begin in, or a file in it."""
    return _choose(parent, "Open", start, EVERYTHING)


def choose_image(parent, caption="Open image or dynamic spectrum", directory=""):
    """A FITS file or CASA image chosen by the user, or "" if cancelled."""
    return next(iter(choose_images(parent, caption, directory, several=False)), "")


def choose_images(parent, caption, directory="", several=True):
    """The FITS files and CASA images chosen by the user; [] if cancelled."""
    return _choose(parent, caption, directory, IMAGES, several)


def choose_session(parent, start=""):
    """A saved session chosen by the user, or "" if cancelled. ``start`` is a folder, or
    the session to stand on."""
    return next(iter(_choose(parent, "Open session", start, SESSIONS, several=False)), "")
