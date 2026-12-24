"""
The transfers of the solar data downloader: parfive, whose files have their
names only once they are whole.

parfive writes a file under its name from the first byte on, and takes a file
that is there for a complete one. So the half of an image that a killed
download left, or the page a server sent in place of one, was never asked for
again. Here a file is written beside its name and gets it when it proves to
be a whole image, and one that is there is kept only if it is one.
"""

import gzip
import os
import tarfile
import zlib
from functools import partial
from pathlib import Path

import parfive
from astropy.io import fits
from parfive.utils import default_name

from .lasco_calibration import UNFINISHED


class NotWhole(Exception):
    """What is wrong with a file that is no image, or the half of one."""


def _whole_name(path):
    """The name a file gets once it is whole (its own, if it is)."""
    path = Path(path)
    return path.with_name(path.name.split(UNFINISHED)[0])


def check_whole(path):
    """Raise NotWhole if ``path`` (a FITS file, as it is or gzipped, or a tar
    of them) is cut off, or something else that was sent in its place."""
    cut = NotWhole("it was cut off on the way")
    ending = _whole_name(path).suffix.lower()
    with open(path, "rb") as file:
        start = file.read(512)
    try:
        if start.startswith(b"SIMPLE"):
            with fits.open(path, disable_image_compression=True) as hdus:
                # (without the padding of the last block, which some files lack)
                ends = [hdu.fileinfo()["datLoc"] + hdu.size for hdu in hdus if hdu.size]
            if not ends or max(ends) > os.path.getsize(path):
                raise cut
        elif start.startswith(b"\x1f\x8b"):
            with gzip.open(path) as file:
                while file.read(1 << 20):
                    pass
        elif start[257:262] == b"ustar" or ending == ".tar":
            with tarfile.open(path) as tar:
                tar.getmembers()
        elif start.lstrip().startswith(b"<"):
            raise NotWhole("a web page came in place of the image")
        elif not start:
            raise cut
        elif ending in (".fits", ".fts", ".fit", ".gz"):
            raise NotWhole("what came is not an image")
    except (OSError, EOFError, zlib.error, tarfile.TarError) as e:
        raise cut from e


class _Unfinished:
    """What parfive asks for the name of a file: the one that ``name`` gives
    if that file is there and whole, else one to write it under until it is.
    ``taken`` are those being written."""

    def __init__(self, name, taken):
        self.name = name
        self.taken = taken

    def __call__(self, resp, url):
        path = Path(self.name(resp, url))
        try:
            check_whole(path)
            return path
        except (OSError, NotWhole):
            pass
        unfinished = path.with_name(path.name + UNFINISHED)
        while unfinished in self.taken:  # (the archive lists a file twice)
            unfinished = unfinished.with_name(unfinished.name + "_")
        self.taken.add(unfinished)
        unfinished.unlink(missing_ok=True)  # (of a download that was killed)
        return unfinished


class Downloader(parfive.Downloader):
    """parfive's, whose files have their names once they are whole. It hears
    of each that has arrived through its ``config``."""

    def __init__(self, *args, config, **kwargs):
        config.done_callbacks = (*config.done_callbacks, self._arrived)
        super().__init__(*args, config=config, **kwargs)
        self._taken = set()  # the names being written
        self._unwritten = {}  # why a file could not be written, by its name

    def enqueue_file(self, url, path=None, filename=None, **kwargs):
        if isinstance(filename, _Unfinished):  # (tried again, maybe by another downloader)
            name = filename.name
        elif callable(filename):
            name = filename
        elif filename:
            whole = Path(path or ".") / filename
            name = lambda _resp, _url: whole  # noqa: E731
        else:
            name = partial(default_name, Path(path or "."))
        super().enqueue_file(url, filename=_Unfinished(name, self._taken), **kwargs)

    def download(self):
        results = super().download()
        results.data = [str(_whole_name(path)) for path in results]
        return results

    def _arrived(self, path, _url, error):
        """All of the file ``path`` is there, or it failed. One refused here
        fails, and parfive removes it."""
        self._taken.discard(path)
        if error is not None or path == _whole_name(path):
            return
        if path in self._unwritten:
            raise self._unwritten[path]
        check_whole(path)
        os.replace(path, _whole_name(path))

    async def _write_worker(self, queue, file_pb, filepath):
        """parfive's. It waits until all that arrives is written, for ever if
        it cannot be (the disk is full): that file fails here."""
        self._unwritten.pop(filepath, None)
        try:
            await super()._write_worker(queue, file_pb, filepath)
        except OSError as error:
            self._unwritten[filepath] = error
            queue.put = partial(_refuse, error)  # what is still to come
            while True:  # what is there
                await queue.get()
                queue.task_done()


async def _refuse(error, _chunk):
    raise error
