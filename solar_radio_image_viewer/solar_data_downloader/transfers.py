"""
The transfers of the solar data downloader: parfive, whose files have their
names only once they are whole.

parfive writes a file under its name from the first byte on, and takes a file
that is there for a complete one. So the half of an image that a killed
download left, or the page a server sent in place of one, was never asked for
again. Here a file is written beside its name and gets it when it proves to
be a whole image, and one that is there is kept only if it is one.
"""

import os
from functools import partial
from pathlib import Path

import parfive
from parfive.utils import default_name

from ..utils import left_files
from ..utils.whole_files import check_whole, final_name, is_whole, name_until_whole


class _Unfinished:
    """What parfive asks for the name of a file: the one that ``name`` gives
    if that file is there and whole, else one to write it under until it is.
    ``taken`` are those being written."""

    def __init__(self, name, taken):
        self.name = name
        self.taken = taken

    def __call__(self, resp, url):
        path = Path(self.name(resp, url))
        if is_whole(path):
            return path
        unfinished = Path(name_until_whole(path))
        while unfinished in self.taken:  # (the archive lists a file twice)
            unfinished = unfinished.with_name(unfinished.name + "_")
        self.taken.add(unfinished)
        unfinished.unlink(missing_ok=True)  # (of a download that was killed)
        return unfinished


class Downloader(parfive.Downloader):
    """parfive's, whose files have their names once they are whole. It hears
    of each that has arrived through its ``config``."""

    # What is to stay of the files: True (all), or the names of those that do.
    # The others are brought only to be prepared (solar_data_downloader)
    to_stay = True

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
        results.data = [str(final_name(path)) for path in results]
        if self.to_stay is True:  # (also one that a stopped download left)
            for path in results:
                left_files.stays(path)
        return results

    def _arrived(self, path, _url, error):
        """All of the file ``path`` is there, or it failed. One refused here
        fails, and parfive removes it."""
        self._taken.discard(path)
        if error is not None or path == final_name(path):
            return
        if path in self._unwritten:
            raise self._unwritten[path]
        check_whole(path)
        whole = final_name(path)
        os.replace(path, whole)
        self.brought(whole)

    @classmethod
    def brought(cls, path):
        """The file ``path`` of a download is here, whole."""
        if cls.to_stay is not True and os.path.basename(path) not in cls.to_stay:
            left_files.only_brought(path)

    def _get_main_pb(self, total):
        """parfive's bar, of how many files are here. It leaves out those that come
        within a tenth of a second of another, and the window counts by it."""
        bar = super()._get_main_pb(total)
        if self.config.progress:
            bar.mininterval = 0
        return bar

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
