"""
The images opened recently (File > Open Recent), and the folder the last one
came from, kept in the application's settings between sessions; and, in a
list of their own, the dynamic spectra opened in the spectrum viewer. A small
picture of each may be kept with them (ui/previews.py). The windows for other
files have a RecentList each.
"""

import os
import tempfile
import threading

from PyQt5.QtCore import QSettings

from ..processing.fits_io import is_casa_image
from . import file_facts, previews

MAX_RECENT = 30
# The setting, true or false, that SolarViewer starts with what was open last
REOPEN_AT_START = "startup/reopen_last_session"
# How long to wait for the disks the files are on (s)
LOOK_FOR = 0.3
_unanswered = set()  # the folders whose disk a thread still waits for


def _settings():
    return QSettings("SolarViewer", "SolarViewer")


def _stored(key="recent_images"):
    value = _settings().value(key, [])
    if isinstance(value, str):  # QSettings returns a one-item list as a string
        value = [value]
    return [str(path) for path in value or []]


def ask_disk(what, paths, later=None, wait=None):
    """``what(path)`` for each of ``paths``, by path. A network folder out of
    reach does not answer, and the window would hang on it: what is not
    known after LOOK_FOR (or ``wait`` s) is left out, and comes to
    ``later(path, value)``, called on a thread, if it is known at last. Until
    the disk has answered nothing in that folder is asked for again: every
    start page would wait for it."""
    known, waiting, lock = {}, [True], threading.Lock()
    asked = [(path, os.path.dirname(path)) for path in paths]
    asked = [(path, folder) for path, folder in asked if folder not in _unanswered]

    def ask():
        for path, folder in asked:
            _unanswered.add(folder)
            try:
                value = what(path)
            finally:
                _unanswered.discard(folder)
            with lock:
                in_time = waiting[0]
                if in_time:
                    known[path] = value
            if not in_time and later is not None:
                later(path, value)

    asking = threading.Thread(target=ask, name="recent-files", daemon=True)
    asking.start()
    asking.join(LOOK_FOR if wait is None else wait)
    with lock:
        waiting[0] = False
    return known


def _there(paths):
    """Those of ``paths`` that exist, as far as is known (opening one says
    so if it does not)."""
    known = ask_disk(os.path.exists, paths) if paths else {}
    return [path for path in paths if known.get(path, True)]


def told_apart(paths):
    """The file name of each of ``paths``, with for those that share one as
    much of the folder as tells them apart, else "": pipelines give the
    images of every run the same names ("image.fits", "run_1/imaging")."""
    paths = [path.rstrip("/\\") for path in paths]
    names = [os.path.basename(path) or path for path in paths]
    folders = [os.path.dirname(path).split(os.sep) for path in paths]
    told = []
    for name, folder in zip(names, folders):
        alike = [other for its_name, other in zip(names, folders) if its_name == name]
        depth = 1
        while depth < len(folder) and len({tuple(other[-depth:]) for other in alike}) < len(alike):
            depth += 1
        told.append((name, os.sep.join(folder[-depth:]) if len(alike) > 1 else ""))
    return told


def recent_images():
    """The recently opened images that still exist, most recent first."""
    return _there(_stored())


def recent_folders():
    """The folders that images and dynamic spectra were opened from lately, the last
    first. The disk is not asked whether they are still there."""
    return list(dict.fromkeys(
        os.path.dirname(path) for path in _stored() + _stored("recent_spectra") if not path.endswith(".svsession")
    ))


def in_own_cache(path):
    """Whether ``path`` is a file the application keeps for itself (one
    downloaded from a server or from Helioviewer, or made for the time it is
    open), which nobody would look for or save beside."""
    root = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    own = os.path.join(root, "solarviewer") + os.sep, os.path.join(tempfile.gettempdir(), "solarviewer_")
    return os.path.abspath(path).startswith(own)


def _put_first(path, key="recent_images"):
    # (files gone since are dropped first, so they do not take up the slots)
    paths = [path] + _there([p for p in _stored(key) if p != path])
    _settings().setValue(key, paths[:MAX_RECENT])


def remember_image(path):
    """Put the local image ``path`` (FITS file or CASA image folder) first in
    the recent list, and remember its folder."""
    path = os.path.abspath(path.rstrip("/\\") or path)
    if in_own_cache(path):
        return
    _put_first(path)
    _settings().setValue("last_image_folder", os.path.dirname(path))


def remember_session(path):
    """Put the saved session ``path`` first in the images' list. (Where it is
    says nothing of where images are.)"""
    _put_first(os.path.abspath(path))


def forget_image(path):
    """Take ``path`` off the recent list (it could not be opened)."""
    path = os.path.abspath(path)
    settings = _settings()
    settings.setValue("recent_images", [p for p in _stored() if p != path])


def clear_recent_images():
    _settings().remove("recent_images")
    previews.keep_only(_listed())


def _listed():
    """The files of both lists: those a picture is kept of."""
    return _stored("recent_images") + _stored("recent_spectra")


def keep_picture(path, draw):
    """Keep the small picture of the file ``path`` that ``draw()`` makes (on a
    thread; None: nothing to draw), for as long as it is in a list; and what a
    CASA image says of itself, which cannot be read on a thread."""
    path = os.path.abspath(path.rstrip("/\\") or path)
    if path not in _listed():
        return
    if is_casa_image(path):
        file_facts.keep_facts(path)
    if draw is not None:
        previews.keep_preview(path, draw, _listed)


def recent_spectra():
    """The dynamic spectra opened recently that still exist, most recent first."""
    return _there(_stored("recent_spectra"))


def is_recent_spectrum(path):
    """Whether ``path`` was opened as a dynamic spectrum lately."""
    return path in _stored("recent_spectra")


def remember_spectrum(path):
    """Put the local dynamic spectrum ``path`` first in its recent list."""
    if not in_own_cache(path):
        _put_first(os.path.abspath(path), "recent_spectra")


def forget_spectrum(path):
    """Take ``path`` off the recent spectra (it could not be opened)."""
    path = os.path.abspath(path)
    _settings().setValue("recent_spectra", [p for p in _stored("recent_spectra") if p != path])


def clear_recent_spectra():
    _settings().remove("recent_spectra")
    previews.keep_only(_listed())


class RecentList:
    """The files of another kind that were opened lately, the last one first, kept
    as the setting ``key``."""

    def __init__(self, key):
        self._key = key

    def paths(self):
        """Those that still exist."""
        return _there(_stored(self._key))

    def __bool__(self):
        """Whether there are any, as far as is known without asking the disk."""
        return bool(_stored(self._key))

    def remember(self, path):
        """Put ``path`` first."""
        _put_first(os.path.abspath(path), self._key)

    def forget(self, path):
        """Take ``path`` off the list (it could not be opened)."""
        path = os.path.abspath(path)
        _settings().setValue(self._key, [p for p in _stored(self._key) if p != path])

    def clear(self):
        _settings().remove(self._key)


TABLES, LOGS = RecentList("recent_tables"), RecentList("recent_logs")


def last_image_folder():
    """The folder of the last image opened, if it still exists, else ""."""
    folder = str(_settings().value("last_image_folder", "") or "")
    return folder if folder and ask_disk(os.path.isdir, [folder]).get(folder) else ""
