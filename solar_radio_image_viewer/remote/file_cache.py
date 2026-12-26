"""
Remote File Cache for SolarViewer.

Manages local caching of files downloaded from remote servers.
Cache is stored in ~/.cache/solarviewer/remote/<host>/<path>
"""

import logging
import os
import json
import posixpath
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Optional, Dict, Tuple
from dataclasses import dataclass

logger = logging.getLogger(__name__)

_PARTIAL = re.compile(r"\.(\d+)\.\d+\.part$")  # (see partial_path)


def server_name(connection):
    """The name the copies of a server's files are kept under: its host,
    and its port if that is not 22 (servers reached through tunnels are all
    "localhost", each on a port of its own)."""
    port = getattr(connection, "port", None)
    return connection.host if port in (None, 22) else f"{connection.host}:{port}"


def partial_path(target):
    """Where a copy is written while it is fetched, beside ``target``, which
    it becomes once it is whole (``put_in_place``)."""
    return f"{target}.{os.getpid()}.{threading.get_ident()}.part"


def put_in_place(partial, target):
    """The whole copy ``partial`` (a file or a folder) becomes ``target``,
    replacing what was there."""
    if os.path.isdir(target) and not os.path.islink(target):
        shutil.rmtree(target)
    elif os.path.isdir(partial) and os.path.lexists(target):
        os.remove(target)
    os.replace(partial, target)


def discard(path):
    """Delete the file or folder ``path``, as far as that goes: it is not
    wanted, and what it was left by is the error to tell."""
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, ignore_errors=True)
        return
    try:
        os.remove(path)
    except OSError:
        pass


@dataclass
class CacheEntry:
    """Metadata for a cached file."""

    remote_path: str
    local_path: str
    remote_host: str
    remote_mtime: float
    remote_size: int
    cached_time: float

    def to_dict(self) -> dict:
        return dict(vars(self))  # (asdict takes ten times as long)

    @classmethod
    def from_dict(cls, data: dict) -> "CacheEntry":
        return cls(**data)


class RemoteFileCache:
    """
    Manages local caching of remote files.

    Files are cached in ~/.cache/solarviewer/remote/<host>/<path>
    A metadata file tracks remote file info to detect changes.

    Usage:
        cache = RemoteFileCache()

        # Check if file is cached and still valid
        local_path = cache.get_cached_path(host, remote_path, remote_mtime, remote_size)

        if local_path is None:
            # Need to download
            local_path = cache.get_cache_path(host, remote_path)
            ssh_conn.download_file(remote_path, local_path)
            cache.mark_cached(host, remote_path, local_path, remote_mtime, remote_size)
    """

    DEFAULT_CACHE_DIR = Path.home() / ".cache" / "solarviewer" / "remote"
    METADATA_FILE = "cache_metadata.json"
    PIECES_DIR = "pieces"  # slices of files read in pieces (remote_fits)

    def __init__(self, cache_dir: Optional[Path] = None, in_use=tuple):
        """``in_use()`` gives the copies that are on screen (asked on the
        window's thread), which clearing the cache is to spare."""
        self.cache_dir = cache_dir or self.DEFAULT_CACHE_DIR
        self.in_use = in_use
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        if not self.cache_dir.is_symlink():
            try:  # (what only its owner may read on the server stays so here)
                self.cache_dir.chmod(0o700)
            except OSError:
                pass
        self._metadata: Dict[str, CacheEntry] = {}
        # Measuring and clearing are slow, and run off the GUI thread
        self._lock = threading.RLock()
        self._load_metadata()

    def _get_metadata_path(self) -> Path:
        return self.cache_dir / self.METADATA_FILE

    def _load_metadata(self):
        """Load cache metadata from disk."""
        meta_path = self._get_metadata_path()
        if meta_path.exists():
            try:
                with open(meta_path, "r") as f:
                    data = json.load(f)
                self._metadata = {k: CacheEntry.from_dict(v) for k, v in data.items()}
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                # Corrupted metadata, start fresh
                self._metadata = {}

    def _save_metadata(self):
        """Save cache metadata to disk."""
        meta_path = self._get_metadata_path()
        with self._lock:
            data = {k: v.to_dict() for k, v in self._metadata.items()}
            # (a full disk leaves the last list whole, and fails no download)
            partial = meta_path.with_name(f"{meta_path.name}.{os.getpid()}.part")
            try:
                with open(partial, "w") as f:
                    f.write(json.dumps(data))  # (json.dump is several times slower)
                os.replace(partial, meta_path)
            except OSError as e:
                logger.warning(f"Cache list not saved: {e}")
                try:
                    os.remove(partial)
                except OSError:
                    pass

    def _make_cache_key(self, host: str, remote_path: str) -> str:
        """Generate a unique key for a cached file."""
        return f"{host}:{remote_path}"

    def _sanitize_path(self, path: str) -> str:
        """``path`` of a server as one below a folder of the cache, never
        outside it whatever ".." a server's names hold. The name stays the
        server's: two files whose names differ only in ":" and "_" (a time
        written either way) once shared one copy."""
        safe = posixpath.normpath("/" + path).lstrip("/")
        return safe.replace(":", "_") if os.name == "nt" else safe

    def get_cache_path(self, host: str, remote_path: str) -> Path:
        """
        Get the local cache path for a remote file.

        This doesn't check if the file exists or is valid,
        just returns where it should be stored.
        """
        safe_host = host.replace(":", "_").replace("@", "_at_")
        safe_path = self._sanitize_path(remote_path)
        return self.cache_dir / safe_host / safe_path

    def get_cached_path(
        self,
        host: str,
        remote_path: str,
        remote_mtime: float,
        remote_size: int,
    ) -> Optional[Path]:
        """
        Get the cached local path if file is cached and still valid.

        Returns None if:
        - File is not cached
        - Cached file doesn't exist on disk
        - Remote file has been modified (see _up_to_date); the old copy
          stays, maybe open in a window, until the new one takes its place
        """
        entry = self._metadata.get(self._make_cache_key(host, remote_path))
        if entry is None or not os.path.exists(entry.local_path):
            return None
        if not self._up_to_date(entry, remote_mtime, remote_size):
            return None
        return Path(entry.local_path)

    @staticmethod
    def _up_to_date(entry, mtime, size):
        """Whether the copy ``entry`` is of the file as the server has it now.

        A file's date and size come from one of two places, which must agree:
        a listing made on the server gives fractions of a second, SFTP whole
        ones; and a CASA image, a folder, is as large as all its files in the
        one and as its own entry on the disk in the other, so folders go by
        their date alone."""
        if entry.remote_size < 0:
            return False  # (partly deleted: see clear_cache)
        if mtime is None or entry.remote_mtime is None:
            same_date = mtime == entry.remote_mtime
        else:
            same_date = int(entry.remote_mtime) == int(mtime)
        return same_date and (entry.remote_size == size or os.path.isdir(entry.local_path))

    def copy_of(self, host: str, remote_path: str) -> Optional[str]:
        """The copy of the remote file, if there is one, though the file may
        have changed on the server since (see get_cached_path)."""
        entry = self._metadata.get(self._make_cache_key(host, remote_path))
        if entry is None or entry.remote_size < 0 or not os.path.exists(entry.local_path):
            return None
        return entry.local_path

    def remote_source(self, local_path) -> Optional[Tuple[str, str]]:
        """(host, remote path) of the server file ``local_path`` is a
        cached copy of, or None."""
        # Asked from the GUI thread: one realpath, not one per copy
        root = os.path.realpath(self.cache_dir)
        local = os.path.realpath(str(local_path))
        if not local.startswith(root + os.sep):
            return None
        relative = os.path.relpath(local, root)
        for entry in list(self._metadata.values()):
            if os.path.relpath(entry.local_path, self.cache_dir) == relative:
                return entry.remote_host, entry.remote_path
        return None

    def mark_cached(
        self,
        host: str,
        remote_path: str,
        local_path: Path,
        remote_mtime: float,
        remote_size: int,
    ):
        """Mark a file as cached after downloading."""
        key = self._make_cache_key(host, remote_path)
        with self._lock:
            # (a ":" in a name was once stored as "_": such a copy may have
            # just been written over)
            for other, entry in list(self._metadata.items()):
                if ":" in entry.remote_path and entry.local_path == str(local_path):
                    del self._metadata[other]
            self._metadata[key] = CacheEntry(
                remote_path=remote_path,
                local_path=str(local_path),
                remote_host=host,
                remote_mtime=remote_mtime,
                remote_size=remote_size,
                cached_time=time.time(),
            )
            self._save_metadata()

    def _get_directory_size(self, path: Path) -> int:
        """Calculate total size of a directory recursively."""
        total = 0
        try:
            for entry in os.scandir(path):
                # Don't follow symlinks
                if entry.is_file(follow_symlinks=False):
                    total += entry.stat(follow_symlinks=False).st_size
                elif entry.is_dir(follow_symlinks=False):
                    total += self._get_directory_size(Path(entry.path))
        except Exception:
            pass
        return total

    def _partials(self):
        """(path, id of the process that writes it) of the copies not whole."""
        for root, folders, files in os.walk(self.cache_dir):
            for name in folders + files:
                partial = _PARTIAL.search(name)
                if partial:
                    yield os.path.join(root, name), int(partial[1])
            folders[:] = [f for f in folders if f != self.PIECES_DIR and not _PARTIAL.search(f)]

    def _remove_leftovers(self):
        """Delete what a download left a day or more ago when the application
        was killed (one that fails or is stopped deletes its own)."""
        from ..processing.temp_files import _running

        for path, process in self._partials():
            if _running(process):
                continue
            try:
                # (its process may run on another machine, which has the
                # same home folder)
                old = time.time() - os.path.getmtime(path) > 86400
            except OSError:
                continue
            if old:
                discard(path)

    def get_cache_size(self) -> Tuple[int, int]:
        """
        Get total cache size and number of files. (Slow: on a thread.)

        Returns:
            (total_bytes, file_count)
        """
        self._remove_leftovers()
        total_size = 0
        file_count = 0

        for entry in list(self._metadata.values()):
            local_path = Path(entry.local_path)
            if local_path.exists():
                try:
                    if local_path.is_dir():
                        total_size += self._get_directory_size(local_path)
                    else:
                        total_size += local_path.stat().st_size
                    file_count += 1
                except Exception:
                    pass

        return total_size, file_count

    def clear_cache(self, keep=()):
        """
        Delete the copies, but those in ``keep`` (local paths: the ones
        open in a window, which reads them again) and those being fetched.

        Raises:
            OSError: something could not be deleted. What is left stays
                counted, to be cleared again, but is no longer served: it
                may be partly gone.
        """
        # SAFETY CHECK: Ensure we are deleting a safe directory
        # We only want to delete inside ~/.cache/solarviewer/remote or similar
        resolved_path = self.cache_dir.resolve()
        safe_path_indicator = "solarviewer"

        if (
            resolved_path == Path.home().resolve()
            or resolved_path == Path("/").resolve()
        ):
            raise OSError(
                f"SAFETY ERROR: Refusing to clear cache at dangerous path: {resolved_path}"
            )

        if safe_path_indicator not in str(resolved_path) and ".cache" not in str(
            resolved_path
        ):
            raise OSError(
                f"SAFETY ERROR: Refusing to clear cache at suspicious path (missing 'solarviewer' or '.cache'): {resolved_path}"
            )
        if not self.cache_dir.exists():
            return

        from ..processing.temp_files import _running

        kept = {str(path).rstrip("/\\") for path in keep}
        # (being fetched now, here or by another of the application's windows)
        kept |= {path for path, process in self._partials() if _running(process)}
        with self._lock:
            cleared = [key for key, entry in self._metadata.items() if entry.local_path not in kept]
        # (the slices of spectra are cleared on their own: Dynamic Spectrum Slices)
        spare = {str(self.cache_dir / self.METADATA_FILE), str(self.cache_dir / self.PIECES_DIR)}
        failed = []
        self._delete_all_in(self.cache_dir, kept | spare, failed)

        # Update metadata
        with self._lock:
            for key in cleared:
                entry = self._metadata.get(key)
                if entry is not None and failed and Path(entry.local_path).exists():
                    entry.remote_size = -1  # (matches no file of the server)
                else:
                    self._metadata.pop(key, None)

            self._save_metadata()

        if failed:
            more = f" (and {len(failed) - 1:,} more)" if len(failed) > 1 else ""
            raise OSError(failed[0] + more)

    def _delete_all_in(self, folder, kept, failed):
        """Delete what ``folder`` holds, but the paths ``kept`` and the
        folders on the way to them; why anything could not be goes to
        ``failed``."""
        try:
            items = list(folder.iterdir())
        except OSError as e:
            failed.append(str(e) or type(e).__name__)
            return
        for item in items:
            path = str(item)
            if path in kept:
                continue
            try:
                if item.is_dir() and not item.is_symlink():
                    if any(k.startswith(path + os.sep) for k in kept):
                        self._delete_all_in(item, kept, failed)
                    else:
                        shutil.rmtree(item)
                else:
                    item.unlink()
            except Exception as e:
                failed.append(str(e) or type(e).__name__)
