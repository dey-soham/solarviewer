"""
Images on an SSH server, used on this computer.

The server needs nothing but SSH (SFTP), though one that runs commands gives
many headers and the names in several folders at once (at_once.py): its folders
are listed and matched against patterns, FITS headers (for observation times and
coordinates) are read from the start of the files without fetching the
images, and images are fetched into the RemoteFileCache when they are
needed, several at a time. Threads borrow SFTP channels from a pool the
RemoteFiles owns (one channel can't be used by two threads at once, and a
channel closed by whichever thread happens to collect it can corrupt the
connection's stream).
"""

import contextlib
import errno
import fnmatch
import gzip
import io
import json
import logging
import os
import posixpath
import queue
import stat
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import paramiko

from ..processing.fits_io import FITS_SUFFIXES, named_as_fits
from . import at_once
from .file_cache import RemoteFileCache, discard, partial_path, put_in_place, server_name
from .ssh_manager import ConnectionLost, SSHConnectionError, image_date, plain_name

logger = logging.getLogger(__name__)

BLOCK = 2880  # FITS block size

MANY = 12  # headers that are asked for by a command: it takes about as long as these do one by one


class Cancelled(Exception):
    """A fetch stopped by its ``cancelled`` callable."""


def read_header(raw, gzipped=False):
    """Header text from the start of the FITS file open as ``raw`` (binary,
    an SFTP file or a local one), read 2880-byte block by block until its
    END card: the image is never read. When the image is in the first
    extension (a tile-compressed file) that header follows, with the
    primary header's cards it lacks."""
    from astropy.io import fits

    stream = gzip.GzipFile(fileobj=raw) if gzipped else raw

    def next_header():
        data = b""
        while True:
            block = stream.read(BLOCK)
            if len(block) < BLOCK:
                raise ValueError("no END card")
            data += block
            cards = [block[i : i + 80] for i in range(0, BLOCK, 80)]
            if any(c.startswith(b"END") and c[3:].strip() == b"" for c in cards):
                return fits.Header.fromstring(data.decode("ascii", "replace"))

    primary = next_header()
    if primary.get("NAXIS", 0) >= 2 or not primary.get("EXTEND", False):
        return primary.tostring()
    # The image is in an extension (e.g. tile-compressed): the primary
    # HDU has no data, so the next header follows at once
    image = next_header()
    if image.get("ZIMAGE"):
        # Tile-compressed: the image's dimensions are the Z keywords
        # (its WCS, time and unit are plain keywords already)
        for n in range(int(image.get("ZNAXIS", 0)) + 1):
            key = "ZNAXIS" + (str(n) if n else "")
            if key in image:
                image["NAXIS" + (str(n) if n else "")] = image[key]
    for card in primary.cards:
        if card.keyword not in image and card.keyword not in (
            "SIMPLE", "BITPIX", "NAXIS", "EXTEND", "CHECKSUM", "DATASUM", "",
        ):
            image.append(card)
    return image.tostring()


def casa_header(folder):
    """Header text of the CASA image in ``folder``, read in a worker process
    (CASA's tools may not be used on two threads at once)."""
    from ..processing.series_pool import series_pool

    return series_pool.submit("solar_radio_image_viewer.processing.metadata", "casa_header_text", folder).result()


class RemoteFiles:
    """The image files of an SSH server (``connection``, an SSHConnection)."""

    def __init__(self, connection, cache=None, workers=4):
        self.connection = connection
        self.cache = cache or RemoteFileCache()
        self.workers = workers
        self._label = connection.connection_info
        self._channels = queue.LifoQueue()  # idle SFTP channels
        self._all_channels = []
        self._lock = threading.Lock()
        self._stats = {}  # remote path -> (mtime, size, is_dir)
        self._dates = {}  # CASA image -> when it last changed (image_date)
        self._casa = {}  # remote folder -> is a CASA image
        self._headers = None  # (path, mtime, size) -> header text, once read
        self._headers_file = os.path.join(str(self.cache.cache_dir), "headers.json")

    @property
    def host(self):
        """The server, as its copies are kept: "host", or "host:port"."""
        return server_name(self.connection)

    @property
    def label(self):
        """E.g. "user@server:22" (as when connected)."""
        return self._label

    # ---------- SFTP ----------

    @contextlib.contextmanager
    def _sftp(self):
        """An SFTP channel of the pool, for this thread until the block ends.
        Raises ConnectionLost, not an OSError as for a file that is not
        there, if the connection ended meanwhile."""
        sftp, broken = None, False
        try:
            sftp = self._channel()
            yield sftp
        except (EOFError, OSError, paramiko.SSHException) as e:
            # ("no such file" and "not allowed" are answers: the channel is fine)
            broken = getattr(e, "errno", None) not in (errno.ENOENT, errno.EACCES)
            if broken and not self.connection.is_connected():
                raise ConnectionLost() from e
            raise
        finally:
            if sftp is not None:
                if broken or sftp.sock.closed:
                    self._drop(sftp)
                else:
                    self._channels.put(sftp)

    def _channel(self):
        """An idle channel, or a new one. (Those of a connection that was lost
        and made again are closed.)"""
        while True:
            try:
                sftp = self._channels.get_nowait()
            except queue.Empty:
                break
            if not sftp.sock.closed:
                return sftp
            self._drop(sftp)
        self.connection.ensure_connected()
        if self.connection.transport is None:
            raise SSHConnectionError(self.connection.last_error or "Not connected to the server")
        sftp = self.connection.transport.open_sftp_client()
        with self._lock:
            self._all_channels.append(sftp)
        return sftp

    def _drop(self, sftp):
        with self._lock:
            if sftp in self._all_channels:
                self._all_channels.remove(sftp)
        try:
            sftp.close()
        except Exception:
            pass

    def close(self):
        """Close the SFTP channels (the connection stays open)."""
        with self._lock:
            channels, self._all_channels = list(self._all_channels), []
        for sftp in channels:
            try:
                sftp.close()
            except Exception:
                pass
        self._channels = queue.LifoQueue()

    def _stat(self, path, refresh=False):
        """(mtime, size, is_dir) of ``path`` on the server."""
        if refresh or path not in self._stats:
            with self._sftp() as sftp:
                attr = sftp.stat(path)
            self._stats[path] = (attr.st_mtime, attr.st_size, stat.S_ISDIR(attr.st_mode))
            self._dates.pop(path, None)
        return self._stats[path]

    def _version(self, path, refresh=False):
        """(date, size) that a copy of ``path`` is kept by. For a CASA image,
        the date of its newest file, which takes a listing of the folder."""
        mtime, size, is_dir = self._stat(path, refresh)
        if is_dir:
            if path not in self._dates:
                with self._sftp() as sftp:
                    self._dates[path] = image_date(mtime, sftp.listdir_attr(path))
            mtime = self._dates[path]
        return mtime, size

    def _map(self, work, items, cancelled=None, done=None):
        """[work(item)] of ``items``, on ``workers`` threads at once, the
        calling thread telling ``done(n)`` how many have finished. An error
        or ``cancelled()`` returning True (raises Cancelled) ends the wait at
        once: what has not started never does, and what is waiting on the
        server ends by itself, so a stalled server holds up nobody."""
        pool = ThreadPoolExecutor(min(self.workers, len(items)) or 1)
        futures = [pool.submit(work, item) for item in items]
        pending = set(futures)
        try:
            while pending:
                finished, pending = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
                for future in finished:
                    future.result()
                if done and finished:
                    done(len(items) - len(pending))
                if cancelled and cancelled():
                    raise Cancelled()
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        return [future.result() for future in futures]

    # ---------- Listing ----------

    def listdir(self, directory):
        """[(name, path, is_dir)] in ``directory``, sorted by name."""
        entries = []
        with self._sftp() as sftp:
            listing = sftp.listdir_attr(directory)
        for attr in listing:
            path = posixpath.join(directory, attr.filename)
            is_dir = stat.S_ISDIR(attr.st_mode)
            self._note(path, (attr.st_mtime, attr.st_size, is_dir))
            entries.append((attr.filename, path, is_dir))
        return sorted(entries)

    def listdirs(self, directories):
        """[listdir(directory)] of the ``directories``: by one command for all of
        them, or where the server runs none one by one, which takes several
        trips for each."""
        listed = at_once.names(self.connection, directories) if directories else []
        if listed is None:
            return self._map(self.listdir, directories)
        found = []
        for directory, there in zip(directories, listed):
            found.append(sorted((name, posixpath.join(directory, name), is_dir) for name, is_dir, _ in there))
            for name, is_dir, seen in there:  # (what has changed there is read anew)
                self._note(posixpath.join(directory, name), seen and (*seen, is_dir))
        return found

    def _note(self, path, seen):
        """What a listing said of ``path``: (date, size, whether it is a folder),
        None for what is to be asked."""
        self._dates.pop(path, None)
        if seen is None:
            self._stats.pop(path, None)
        else:
            self._stats[path] = seen

    def is_dir(self, path):
        try:
            return self._stat(path)[2]
        except OSError:
            return False

    def is_casa_image(self, path):
        """A folder holding an image table."""
        if path not in self._casa:
            try:
                with self._sftp() as sftp:
                    sftp.stat(posixpath.join(path, "table.info"))
                self._casa[path] = True
            except OSError:
                self._casa[path] = False
        return self._casa[path]

    def is_image(self, path):
        """A FITS file or a CASA image on the server."""
        try:
            is_dir = self._stat(path)[2]
        except OSError:
            return False
        if is_dir:
            return self.is_casa_image(path)
        return path.lower().endswith(FITS_SUFFIXES)

    def glob(self, directory, pattern):
        """Paths in ``directory`` whose names match ``pattern`` (sorted)."""
        return [
            path for name, path, _ in self.listdir(directory) if fnmatch.fnmatch(name, pattern)
        ]

    # ---------- Headers ----------

    def _load_headers(self):
        """The headers kept from earlier sessions, read at first use by the
        thread that needs them (the file only grows)."""
        with self._lock:
            if self._headers is not None:
                return
            try:
                with open(self._headers_file) as f:
                    saved = json.load(f)
                self._headers = {tuple(json.loads(k)): v for k, v in saved.items()}
            except (OSError, ValueError, TypeError):
                self._headers = {}

    def _save_headers(self):
        with self._lock:
            data = {json.dumps(list(k)): v for k, v in self._headers.items()}
        try:
            os.makedirs(os.path.dirname(self._headers_file), exist_ok=True)
            partial = f"{self._headers_file}.{os.getpid()}"
            with open(partial, "w") as f:
                json.dump(data, f)
            os.replace(partial, self._headers_file)
        except OSError as e:
            logger.debug(f"Headers not saved: {e}")

    def header(self, path, cancelled=None):
        """The FITS header of image ``path`` on the server (with the image
        extension's cards when the image isn't in the primary HDU), read
        without fetching the image; that of a CASA image takes its small
        files (``cancelled()`` returning True stops that: raises Cancelled).
        None if it can't be read; without the server it is not known, and
        raises."""
        from astropy.io import fits

        try:
            mtime, size, is_dir = self._stat(path)
        except OSError:
            return None
        key = (self.host, path, mtime, size)
        self._load_headers()
        text = self._headers.get(key)
        if text is None:
            try:
                text = self._read_casa_header(path, cancelled) if is_dir else self._read_header(path)
            except (Cancelled, SSHConnectionError):
                raise
            except Exception as e:
                logger.warning(f"Header of {path} not read: {e}")
                return None
            with self._lock:
                self._headers[key] = text
        return fits.Header.fromstring(text)

    def _read_header(self, path):
        """Header text from the start of a FITS file on the server."""
        with self._sftp() as sftp, sftp.open(path, "rb") as raw:
            return read_header(raw, gzipped=path.lower().endswith(".gz"))

    def _read_casa_header(self, path, cancelled=None):
        """Header text of a CASA image on the server: from its copy if there
        is one, else from its files without those of the pixels, which are
        nearly all of it."""
        copy = self.cached(path)
        if copy is not None:
            return casa_header(copy)
        tables = partial_path(self.cache.get_cache_path(self.host, path))
        os.makedirs(tables)
        try:
            with self.connection.transfer() as data, self._sftp() as sftp:
                self._copy_tree(sftp, path, tables, lambda nbytes: data(), cancelled, pixels=False)
            return casa_header(tables)
        finally:
            discard(tables)

    def headers(self, paths, progress=None, cancelled=None):
        """{path: header or None} of ``paths``, read in parallel.
        ``progress(done, total)`` is told how far it got; ``cancelled()``
        returning True stops it (the headers not read yet stay None)."""
        found = {p: None for p in paths}
        self._load_headers()
        known = len(self._headers)
        told = 0

        def one(path):
            if not (cancelled and cancelled()):
                found[path] = self.header(path, cancelled)

        def done(n):
            nonlocal told
            told = max(told, n)
            if progress:
                progress(told, len(found))

        try:
            self._read_at_once(list(found), done, cancelled)
            with contextlib.suppress(Cancelled):
                self._map(one, list(found), cancelled, done)
        finally:
            if len(self._headers) != known:
                self._save_headers()
        return found

    def _read_at_once(self, paths, done, cancelled):
        """Of the headers of ``paths`` those that are not kept yet, if they are
        many, by a command. What does not come so is left to :meth:`header`."""
        unknown = [path for path in paths if named_as_fits(path) and not self._is_kept(path)]
        if len(unknown) < MANY:
            return
        kept = len(paths) - len(unknown)
        for path, changed, size, blocks in at_once.headers(self.connection, unknown, cancelled):
            with contextlib.suppress(Exception):  # (what is wrong with it is said when it is read alone)
                text = read_header(io.BytesIO(blocks))
                with self._lock:
                    self._stats[path] = changed, size, False
                    self._headers[self.host, path, changed, size] = text
                kept += 1
                done(kept)

    def _is_kept(self, path):
        changed, size, _ = self._stats.get(path, (None, None, False))
        return (self.host, path, changed, size) in self._headers

    # ---------- Fetching ----------

    def cached(self, path, ask=True):
        """The local copy of ``path`` if it is cached and up to date, for all
        that is known if not to ``ask`` the server: whether a CASA image has
        changed takes a listing, which for hundreds of them is slow."""
        copy = self.cache.copy_of(self.host, path)
        if copy is None:
            return None
        if not ask:
            stats = self._stats.get(path)
            if stats is None or (stats[2] and path not in self._dates):
                return copy
        try:
            mtime, size = self._version(path)
        except OSError:
            return None
        local = self.cache.get_cached_path(self.host, path, mtime, size)
        return str(local) if local else None

    def unfetched(self, path):
        """A local path for ``path`` while it is not ``cached``: of its name,
        with nothing there (where its copy goes, an outdated one may be)."""
        return str(self.cache.get_cache_path("not fetched", path))

    def fetch(self, paths, progress=None, cancelled=None, checking=None):
        """{path: local copy} of ``paths`` (files or CASA folders), fetched
        into the cache (several at a time) unless cached already.

        ``progress(done_bytes, total_bytes, done_files, total_files)`` is
        told how far it got; ``cancelled()`` returning True stops it (raises
        Cancelled; files fetched so far stay cached). Before any of that each
        path is looked up on the server, which ``checking(done, total)`` is
        told of: for many files that is the longer part."""
        paths = list(dict.fromkeys(paths))
        self._map(
            lambda path: self._version(path, refresh=True), paths, cancelled,
            (lambda n: checking(n, len(paths))) if checking else None,
        )
        local = {}
        todo = []
        for path in paths:
            is_dir = self._stat(path)[2]
            mtime, size = self._version(path)
            copy = self.cached(path)
            if copy:
                local[path] = copy
            else:
                if is_dir:
                    size = self._dir_size(path, cancelled)
                todo.append((path, size, is_dir, mtime))
        total_bytes = sum(t[1] for t in todo)
        state = {"bytes": 0, "files": 0}

        def report(nbytes=0, files=0):
            data()
            with self._lock:
                state["bytes"] += nbytes
                state["files"] += files
                done_bytes, done_files = state["bytes"], state["files"]
            if progress:
                progress(done_bytes, total_bytes, done_files, len(todo))

        def one(item):
            path, size, is_dir, mtime = item
            if cancelled and cancelled():
                raise Cancelled()
            target = self.cache.get_cache_path(self.host, path)
            os.makedirs(os.path.dirname(str(target)), exist_ok=True)
            if is_dir:
                self._get_dir(path, str(target), report, cancelled)
            else:
                self._get_file(path, str(target), report, cancelled)
            with self._lock:
                self.cache.mark_cached(self.host, path, target, mtime, self._stats[path][1])
            report(files=1)
            return path, str(target)

        if todo:
            if progress:
                progress(0, total_bytes, 0, len(todo))
            with self.connection.transfer() as data:
                local.update(self._map(one, todo, cancelled))
        return local

    def _get_file(self, path, target, report, cancelled):
        partial = partial_path(target)
        seen = [0]

        def callback(transferred, _total):
            if cancelled and cancelled():
                raise Cancelled()
            report(nbytes=transferred - seen[0])
            seen[0] = transferred

        try:
            with self._sftp() as sftp:
                sftp.get(path, partial, callback=callback)
            put_in_place(partial, target)
        except BaseException:
            discard(partial)
            raise

    # ---------- Uploading ----------

    def exists(self, path):
        try:
            self._stat(path, refresh=True)
            return True
        except OSError:
            return False

    def upload(self, local, path, progress=None, cancelled=None):
        """Copy file ``local`` to ``path`` on the server (replacing it), via
        a partial file renamed at the end. ``progress(done_bytes,
        total_bytes)``; ``cancelled()`` returning True stops it (raises
        Cancelled; nothing is left on the server)."""
        partial = f"{path}.{os.getpid()}.part"

        def callback(transferred, total):
            data()
            if progress:
                progress(transferred, total)
            if cancelled and cancelled():
                raise Cancelled()

        with self.connection.transfer() as data, self._sftp() as sftp:
            try:
                sftp.put(local, partial, callback=callback)
                sftp.posix_rename(partial, path)
            except BaseException:
                with contextlib.suppress(Exception):  # (the channel may be gone)
                    sftp.remove(partial)
                raise
        self._stats.pop(path, None)

    def _get_dir(self, path, target, report, cancelled):
        partial = partial_path(target)
        os.makedirs(partial, exist_ok=True)
        try:
            with self._sftp() as sftp:
                self._copy_tree(sftp, path, partial, report, cancelled)
            put_in_place(partial, target)
        except BaseException:
            discard(partial)
            raise

    def _copy_tree(self, sftp, path, target, report, cancelled, pixels=True):
        """Copy what is in the CASA image, or folder of one, ``path`` into the
        folder ``target``; without ``pixels``, all but the files of these."""
        for attr in sftp.listdir_attr(path):
            if cancelled and cancelled():
                raise Cancelled()
            remote = posixpath.join(path, attr.filename)
            local = os.path.join(target, plain_name(attr.filename))
            if stat.S_ISDIR(attr.st_mode):
                os.makedirs(local, exist_ok=True)
                self._copy_tree(sftp, remote, local, report, cancelled, pixels)
            elif pixels or "_TSM" not in attr.filename:
                seen = [0]

                def callback(transferred, _total, seen=seen):
                    # (a CASA image keeps nearly all its data in one file)
                    if cancelled and cancelled():
                        raise Cancelled()
                    report(nbytes=transferred - seen[0])
                    seen[0] = transferred

                sftp.get(remote, local, callback=callback)

    def _dir_size(self, path, cancelled=None):
        if cancelled and cancelled():
            raise Cancelled()
        total = 0
        with self._sftp() as sftp:
            listing = sftp.listdir_attr(path)
        for attr in listing:
            if stat.S_ISDIR(attr.st_mode):
                total += self._dir_size(posixpath.join(path, attr.filename), cancelled)
            else:
                total += attr.st_size
        return total
