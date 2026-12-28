"""
Removing SolarViewer's leftover temporary files.

Each window session writes temporary images (HPC / RA-Dec views, Tb and
flux maps, video frame conversions) and deletes them when it closes; a
crash or a killed process leaves them behind, and the shared cache of
readable FITS copies (fits_io.CACHE_DIR) is not emptied. Versions before
1.4 wrote converted contour images too. clean_temp_files removes files of
SolarViewer processes that are no longer running, and keeps the cache
within an age and a size.

Session file names carry the process id ("p<pid>-"), see session_id. So do
the copies for the cache that are not whole yet (fits_io), and
the hidden folders beside the user's own files, in which an export or a video
is written until it is complete (folder_beside): what is left of one goes when
a file of that name is next written there (remove_abandoned).
"""

import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from contextlib import contextmanager

from ..utils.sizes import size_text

logger = logging.getLogger(__name__)

# Cache entries unused for longer, and the cache size kept to
CACHE_MAX_AGE_DAYS = 30
CACHE_MAX_BYTES = 2 * 1024**3

SOCKET_FOLDER = 70  # characters: the longest path of a folder that sockets fit in

# Session files with names from before process ids were in them
OLD_SESSION_FILES_AGE_HOURS = 24

# Temporary files and folders of a SolarViewer process, and its process id
_SESSION_ITEM = re.compile(
    r"^(?:sv_contour_transformed_|solarviewer_[a-z]+_temp_|solarviewer-video-)"
    r"p(?P<pid>\d+)-"
    r"|^temp_hpc(?:_all)?.*_(?P<pid2>\d+)\.fits$"
    r"|^solarviewer_radec_export_(?P<pid3>\d+)\.fits$"
)
# What fits_io has written of a copy for the cache, and the process
_PART = re.compile(r"\.(\d+)\.part(?:\.fits)?$")
# The same, named before they carried a process id
_OLD_SESSION_ITEM = re.compile(
    r"^(?:sv_contour_transformed_|solarviewer_(?:hpc|radec|tb|flux)_temp_)[0-9a-f]{8}[_.]"
    r"|^solarviewer-video-(?!p\d+-)"
)


def session_id():
    """A unique id for one session's temporary file names: "p<pid>-<hex>",
    so the files of processes no longer running can be told apart."""
    return f"p{os.getpid()}-{uuid.uuid4().hex[:8]}"


def session_folder(kind):
    """A folder for temporary files of a ``kind`` ("export"), removed at the
    end of the ``with`` it is for; if the process is killed, by the next one."""
    return tempfile.TemporaryDirectory(
        prefix=f"solarviewer_{kind}_temp_p{os.getpid()}-", ignore_cleanup_errors=True
    )


def private_folder(name):
    """The folder ``name`` for temporary files, made if it is not there. Only
    this user can look into it: /tmp is everybody's, and an image need not be."""
    folder = os.path.join(tempfile.gettempdir(), name)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    return folder


def socket_folder():
    """The folder for the sockets through which the processes of SolarViewer talk
    to each other: that of the other temporary files, or /tmp where its path is too
    long. Of a socket's it takes 107 characters at most (103 on macOS), and the name
    in it can have 32: a job on a cluster often has a TMPDIR of more than that."""
    folder = tempfile.gettempdir()
    if len(os.fsencode(folder)) > SOCKET_FOLDER and os.access("/tmp", os.W_OK | os.X_OK):
        return "/tmp"
    return folder


def _hidden(name):
    """How the names begin of the folders the file ``name`` is written in."""
    stem = os.path.splitext(name)[0].encode("utf-8", "ignore")[:80]
    return f".{stem.decode('utf-8', 'ignore')}.p"


def folder_beside(path):
    """A new hidden folder beside ``path``, to write that in until it is
    complete: a rename then puts it in its place."""
    folder, name = os.path.split(path)
    return tempfile.mkdtemp(prefix=f"{_hidden(name)}{os.getpid()}-", dir=folder)


def remove_abandoned(path):
    """Remove the folders beside ``path`` of a SolarViewer that ended while it
    wrote that."""
    folder, name = os.path.split(path)
    try:
        entries = os.listdir(folder)
    except OSError:
        return  # (one that can be written in, and not listed)
    for entry in entries:
        match = re.match(re.escape(_hidden(name)) + r"(\d+)-", entry)
        if match and not _running(int(match.group(1))):
            shutil.rmtree(os.path.join(folder, entry), ignore_errors=True)


@contextmanager
def copies_for_now():
    """While it is open, the copies fits_io makes of compressed images are not
    kept in its cache but removed at the end: for a process that reads image
    after image, whose copies would fill the disk before the cache is next
    cleaned (not for one that reads on several threads)."""
    from . import fits_io

    cache = fits_io.CACHE_DIR
    fits_io.CACHE_DIR = os.path.join(tempfile.gettempdir(), f"solarviewer_unpacked_temp_{session_id()}")
    try:
        yield
    finally:
        shutil.rmtree(fits_io.CACHE_DIR, ignore_errors=True)
        fits_io.CACHE_DIR = cache


def _running(pid):
    try:
        import psutil

        return psutil.pid_exists(pid)
    except ImportError:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True


def size_of(path):
    """How many bytes the file ``path`` has, or all files in the folder."""
    if os.path.isdir(path) and not os.path.islink(path):
        return sum(
            os.path.getsize(os.path.join(root, name))
            for root, _dirs, files in os.walk(path)
            for name in files
            if os.path.exists(os.path.join(root, name))
        )
    return os.path.getsize(path)


def _remove(path):
    """Remove a file or folder; its size in bytes (0 if it couldn't be)."""
    try:
        size = size_of(path)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
        return size
    except OSError as e:
        logger.debug(f"Could not remove {path}: {e}")
        return 0


def _names_in(folder):
    try:
        return os.listdir(folder)
    except OSError:
        return []


def remove_files_of(gone, temp_dir=None, cache_dir=None):
    """Remove the temporary files of the processes that are ``gone(pid)``, and what
    they had written of copies for the cache. Returns (items removed, bytes
    freed)."""
    from .fits_io import CACHE_DIR

    temp_dir, cache_dir = temp_dir or tempfile.gettempdir(), cache_dir or CACHE_DIR
    left = []
    for name in _names_in(temp_dir):
        match = _SESSION_ITEM.match(name)
        if match and gone(int(next(filter(None, match.groups())))):
            left.append(os.path.join(temp_dir, name))
    for entry in _names_in(cache_dir):
        folder = os.path.join(cache_dir, entry)
        parts = [(_PART.search(name), name) for name in _names_in(folder)]
        left += [os.path.join(folder, name) for part, name in parts if part and gone(int(part[1]))]
    return _remove_all(left)


def _remove_all(paths):
    """Remove files and folders; (how many went, the bytes they had)."""
    removed = freed = 0
    for path in paths:
        size = _remove(path)
        if size or not os.path.exists(path):
            removed, freed = removed + 1, freed + size
    return removed, freed


def clean_temp_files(
    temp_dir=None,
    cache_dir=None,
    cache_max_age_days=CACHE_MAX_AGE_DAYS,
    cache_max_bytes=CACHE_MAX_BYTES,
    now=None,
):
    """Remove leftover temporary files: those of SolarViewer processes no
    longer running (old-style names: after a day), and cache entries unused
    for ``cache_max_age_days`` or beyond ``cache_max_bytes`` (least
    recently used first). Returns (items removed, bytes freed)."""
    from .fits_io import CACHE_DIR

    temp_dir = temp_dir or tempfile.gettempdir()
    cache_dir = cache_dir or CACHE_DIR
    now = time.time() if now is None else now

    def is_old(path):
        try:
            return now - os.path.getmtime(path) >= OLD_SESSION_FILES_AGE_HOURS * 3600
        except OSError:
            return False

    old = [os.path.join(temp_dir, name) for name in _names_in(temp_dir) if _OLD_SESSION_ITEM.match(name)]
    went = [
        remove_files_of(lambda pid: pid != os.getpid() and not _running(pid), temp_dir, cache_dir),
        _remove_all(filter(is_old, old)),
        trim_cache(cache_dir, cache_max_age_days, cache_max_bytes, now),
    ]
    removed, freed = map(sum, zip(*went))
    if removed:
        logger.info(f"Removed {removed} leftover temporary files ({size_text(freed)})")
    return removed, freed


def trim_cache(cache_dir, max_age_days=CACHE_MAX_AGE_DAYS, max_bytes=CACHE_MAX_BYTES, now=None, spare=None):
    """Remove the entries of the cache of readable copies that were not used for
    ``max_age_days`` and, the least recently used first, those beyond
    ``max_bytes``, but not the entry ``spare``. Returns (entries removed,
    bytes freed)."""
    now = time.time() if now is None else now
    removed = freed = 0
    # One folder per source file, used when its file was last read (fits_io
    # touches it)
    entries = []
    try:
        for name in os.listdir(cache_dir):
            path = os.path.join(cache_dir, name)
            try:
                used = max(
                    [os.path.getmtime(path)]
                    + [os.path.getmtime(os.path.join(path, f)) for f in os.listdir(path)]
                    if os.path.isdir(path)
                    else [os.path.getmtime(path)]
                )
                entries.append([used, size_of(path), path])
            except OSError:
                continue
    except OSError:
        pass
    entries.sort()  # least recently used first
    total = sum(size for _, size, _ in entries)
    for used, size, path in entries:
        if path != spare and (now - used > max_age_days * 86400 or total > max_bytes):
            freed_here = _remove(path)
            if freed_here or not os.path.exists(path):
                removed += 1
                freed += freed_here
                total -= size
    return removed, freed


def clean_temp_files_in_background():
    """clean_temp_files in a background thread (at start up)."""
    import threading

    thread = threading.Thread(target=clean_temp_files, name="clean-temp-files", daemon=True)
    thread.start()
    return thread
