"""
Files that have their names only once they are whole: a download can be
stopped at any moment and a server can answer with a page of its own, and
half an image, or none, would be taken for the image from then on.
"""

import errno
import gzip
import os
import re
import shutil
import tarfile
import zlib
from contextlib import contextmanager, suppress
from glob import escape, glob
from pathlib import Path

from .reasons import NO_ROOM

LEAST_FREE = 1 << 20  # bytes: with less a disk is full
UNFINISHED = ".unfinished"  # ends the name of a file while it is written
# A variable of the environment, with the number of a process that somebody may
# have to end: a download's. That number follows in the names of what it and the
# processes it starts are writing, so that their halves can be told from those
# of a film, or of another download, on its way into the same folder
WRITER = "SOLARVIEWER_WRITER"
LONGEST = 255  # bytes, that the name of a file may have on a disk
# How a CDF file (version 3) begins, as it is and packed as a whole
CDF, PACKED_CDF = b"\xcd\xf3\x00\x01\x00\x00\xff\xff", b"\xcd\xf3\x00\x01\xcc\xcc\x00\x01"


def beside(path, ending):
    """``path`` with ``ending``, for what is written there first. Where that is
    longer than a name may be, it goes without the beginning of the file's own."""
    folder, name = os.path.split(path)
    room = LONGEST - len(ending)
    if len(os.fsencode(name)) > room:
        name = os.fsencode(name)[-room:].decode(errors="ignore")
    return os.path.join(folder, name + ending)


def name_until_whole(path):
    """What the file ``path`` is called while it is written. With a number in
    that name (WRITER) nothing would be written over the half that a process
    killed earlier has left of the same file: it goes here."""
    writer = os.environ.get(WRITER)
    if not writer:
        return beside(path, UNFINISHED)
    own = beside(path, f"{UNFINISHED}-{writer}")
    for half in glob(escape(beside(path, UNFINISHED)) + "*"):
        if not half.startswith(own):  # (the archive may list a file twice)
            with suppress(OSError):
                os.remove(half)
    return own


def halves_of(writer, folder):
    """What the process with the number ``writer``, and those it started, were
    writing in ``folder`` when they ended."""
    ending = re.compile(rf"{re.escape(UNFINISHED)}-{writer}_*$")
    names = os.listdir(folder) if os.path.isdir(folder) else ()
    return [os.path.join(folder, name) for name in names if ending.search(name)]


def _is_full(folder):
    try:
        return shutil.disk_usage(folder).free < LEAST_FREE
    except OSError:  # (it is not there, or its disk is gone: which is what went wrong)
        return False


@contextmanager
def full_disk_told(path):
    """If the disk is full by the time that writing ``path`` fails, the error says so.
    The program or the library that writes often knows only that it ended, or how many
    bytes went in. To go inside whatever removes what was written so far: once that is
    gone there is room again."""
    try:
        yield
    except (OSError, RuntimeError) as e:  # (CASA's is a RuntimeError; what a Cancel raises is neither)
        if getattr(e, "errno", None) in NO_ROOM or not _is_full(os.path.dirname(os.path.abspath(path))):
            raise
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(path)) from e


@contextmanager
def whole_file(path, overwrite=True):
    """A name to write to in place of ``path``, which gets the file once it
    is complete."""
    if not overwrite and os.path.exists(path):
        raise FileExistsError(f"{path} exists")
    unfinished = name_until_whole(path)
    try:
        with full_disk_told(path):
            yield unfinished
            os.replace(unfinished, path)
    finally:
        if os.path.exists(unfinished):
            os.remove(unfinished)


def final_name(path):
    """The Path a file has once it is whole (its own, if it is)."""
    path = Path(path)
    return path.with_name(path.name.split(UNFINISHED)[0])


class NotWhole(Exception):
    """What is wrong with a file that is no image, or the half of one."""


def holds_its_data(hdus):
    """Whether the file of ``hdus`` (as opened without decompressing images)
    is long enough for all that its headers say it holds."""
    # (without the padding of the last block, which some files lack)
    ends = [hdu.fileinfo()["datLoc"] + hdu.size for hdu in hdus if hdu.size]
    return bool(ends) and max(ends) <= os.path.getsize(hdus.filename())


def _end_of_cdf(file):
    """Where a CDF file says that it ends. Its first record names the place
    of the second, which holds the end or, in a packed file, is the last."""
    packed = file.read(8) == PACKED_CDF
    file.seek(20)
    second = int.from_bytes(file.read(8), "big")
    file.seek(second if packed else second + 36)
    number = file.read(8)
    if len(number) < 8:
        return float("inf")
    return int.from_bytes(number, "big") + (second if packed else 0)


def check_whole(path):
    """Raise NotWhole if ``path`` (a FITS file, as it is or gzipped, a tar of
    them, a CDF file, or a table) is cut off, or something else that came in
    its place."""
    cut = NotWhole("it was cut off on the way")
    ending = final_name(path).suffix.lower()
    with open(path, "rb") as file:
        start = file.read(512)
    try:
        if start.startswith(b"SIMPLE"):
            from astropy.io import fits  # (which takes longer to load than the windows that save a table)

            with fits.open(path, disable_image_compression=True) as hdus:
                if not holds_its_data(hdus):
                    raise cut
        elif start.startswith(b"\x1f\x8b"):
            with gzip.open(path) as file:
                while file.read(1 << 20):
                    pass
        elif start.startswith((CDF, PACKED_CDF)):
            with open(path, "rb") as file:
                if _end_of_cdf(file) > os.path.getsize(path):
                    raise cut
        elif start[257:262] == b"ustar" or ending == ".tar":
            with tarfile.open(path) as tar:
                tar.getmembers()
        elif start.lstrip().startswith(b"<"):
            raise NotWhole("a web page came in place of the file")
        elif not start:
            raise cut
        elif ending in (".fits", ".fts", ".fit", ".gz"):
            raise NotWhole("what came is not an image")
    except (OSError, EOFError, zlib.error, tarfile.TarError) as e:
        raise cut from e


def is_whole(path):
    """Whether the file ``path`` is there, and whole."""
    try:
        check_whole(path)
        return True
    except (OSError, NotWhole):
        return False
