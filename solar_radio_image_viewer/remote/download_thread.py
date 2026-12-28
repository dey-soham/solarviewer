"""
Download Thread for Remote Files.

This module provides a shared QThread implementation for downloading files
from a remote server without blocking the main UI thread.

A transfer the server sends nothing more for (a dropped connection, a file
system that hangs) is given up after TRANSFER_STALL_TIMEOUT: by itself a
read of a file over SFTP waits for ever.
"""

import threading
import time

from PyQt5.QtCore import QThread, pyqtSignal

from ..ui.saving import NO_ROOM
from .file_cache import server_name
from .ssh_manager import SSHConnection

# Seconds without any data before a transfer counts as stalled. Not a limit
# on the whole of it: a large file on a slow link takes as long as it takes.
TRANSFER_STALL_TIMEOUT = 120  # 2 minutes


def look_up(connection, cache, path):
    """(the file at ``path`` as the server has it now, its copy in ``cache``
    if that is up to date, else None). Asks the server: not on the window's
    thread."""
    info = connection.get_file_info(path)
    copy = cache.get_cached_path(server_name(connection), path, info.mtime, info.size)
    return info, str(copy) if copy else None


def why_not_fetched(error):
    """Why a file of the server could not be copied, in words that end a sentence:
    no numbers, and no paths of the cache."""
    if getattr(error, "errno", None) in NO_ROOM:
        return "the disk of this computer is full"
    why = getattr(error, "strerror", None) or str(error) or type(error).__name__
    # (only an error of this computer names a file)
    return f"its copy could not be written ({why})" if getattr(error, "filename", None) else why


class DownloadThread(QThread):
    """
    Fetches the server's file, or CASA image, ``remote_path`` into ``cache``
    without blocking UI, unless a copy that is up to date is there.

    ``info`` is the file as the server has it (what look_up found, when no
    copy was there); None to look first.

    Signals:
        progress(object, object): Emitted with (bytes_transferred, total_bytes)
        phase(str): What is going on while no bytes flow (a folder only)
        finished(str): Emitted with the local copy's path when it is there
        error(str): Emitted with error message if download fails
    """

    progress = pyqtSignal(object, object)  # (not int: Qt's stops at 2 GB)
    phase = pyqtSignal(str)
    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(
        self,
        connection: SSHConnection,
        cache,
        remote_path: str,
        info=None,
        stall_timeout: float = TRANSFER_STALL_TIMEOUT,
    ):
        super().__init__()
        self.connection = connection
        self.cache = cache
        self.remote_path = remote_path
        self.info = info
        self._is_cancelled = False
        self._stall_timeout = stall_timeout
        self._stalled = False
        self._heard = time.monotonic()  # when the transfer last went on

    def cancel(self):
        """Stop the download, wherever it is: what came of it is deleted."""
        self._is_cancelled = True
        if self.isRunning():
            self.connection.stop_transfer()

    def _going_on(self):
        self._heard = time.monotonic()
        if self._is_cancelled:
            raise InterruptedError("Download cancelled")

    def _watch(self, ended):
        """Until ``ended``: once the transfer has stalled, close the
        connection, which ends whatever waits on it."""
        while not ended.wait(min(1.0, self._stall_timeout / 4)):
            if time.monotonic() - self._heard >= self._stall_timeout:
                self._stalled = True
                self.connection.mark_lost()
                return

    def _copy(self):
        """The path of the up-to-date copy, fetched if need be."""
        connection, cache, path = self.connection, self.cache, self.remote_path
        info, copy = self.info, None
        if info is None:
            info, copy = look_up(connection, cache, path)
            self._going_on()
        if copy is not None:
            return copy

        def progress(transferred, total):
            self._going_on()
            self.progress.emit(transferred, total)

        def phase(text):
            self._going_on()
            self.phase.emit(text)

        host = server_name(connection)
        target = str(cache.get_cache_path(host, path))
        if info.is_dir:
            copy = connection.download_directory(
                path, target, progress_callback=progress, phase_callback=phase
            )
        else:
            copy = connection.download_file(path, target, progress_callback=progress)
        # (its date from before it was read: one changed meanwhile is
        # fetched again when next asked for)
        cache.mark_cached(host, path, copy, info.mtime, info.size)
        return copy

    def run(self):
        ended = threading.Event()
        self._heard = time.monotonic()
        threading.Thread(target=self._watch, args=(ended,), name="download-watch", daemon=True).start()
        try:
            copy = self._copy()
            if not self._is_cancelled:
                self.finished.emit(copy)
        except Exception as e:
            if self._is_cancelled or isinstance(e, InterruptedError):
                return  # the user stopped it: no error
            if self._stalled:
                self.error.emit(
                    f"The server sent nothing for {self._stall_timeout:.0f} seconds. "
                    "Check the network connection and try again."
                )
            else:
                self.error.emit(why_not_fetched(e))
        finally:
            ended.set()
