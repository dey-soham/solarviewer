"""
The files that a download brought only to make something of them.

With "Keep the files as downloaded, too" off, an archive's files make way for
what is made of them, and those that were in the folder before stay. A download
that is stopped leaves what has arrived, and the next one goes on from it: to
that one it would be a file "that was there before", and would stay for good. So
each is noted as it arrives, in the program's cache. A note holds for the file
as it came, and for a week: one that was written to since, or that has lain
there for longer, is somebody's.
"""

import hashlib
import os
import time
from contextlib import suppress
from pathlib import Path

A_NOTE_HOLDS_S = 7 * 24 * 3600


def _notes():
    return Path.home() / ".cache" / "solarviewer" / "left_files"


def _note(path):
    """The note (an empty file) on the file ``path`` as it is now."""
    is_now = os.stat(path)
    # (whole seconds: not every disk keeps the parts of one)
    said = f"{os.path.realpath(path)}\n{is_now.st_size}\n{int(is_now.st_mtime)}"
    return _notes() / hashlib.sha256(os.fsencode(said)).hexdigest()


def _holds(note):
    return time.time() - note.stat().st_mtime < A_NOTE_HOLDS_S


def is_left(path):
    """Whether the file ``path`` is there only since a download did not come to
    its end."""
    with suppress(OSError):
        return _holds(_note(path))
    return False


def only_brought(path):
    """The file ``path`` came only to make something of it. (Where that cannot
    be noted, it stays if the download is stopped.)"""
    with suppress(OSError):
        _notes().mkdir(parents=True, exist_ok=True)
        _note(path).touch()


def stays(path):
    """The file ``path`` is somebody's from now on."""
    with suppress(OSError):
        _note(path).unlink()


def make_way(paths):
    """Remove the files ``paths``, of which something has been made. The notes
    that no longer hold go, too."""
    for path in paths:
        stays(path)  # (its note)
        with suppress(OSError):
            os.remove(path)
    with suppress(OSError):
        for note in _notes().iterdir():
            if not _holds(note):
                note.unlink()
