"""
What the window of Open… asks of a server, as it asks it of this computer's disk
(``Disk`` in ui/open_window.py): what is in a folder, what the folders in it hold,
what a file is. Also the listing of a folder for whoever goes through its images.

All of it waits for the server, so all of it is asked on threads. A question that is no
longer wanted is ended where it waits (``Question``): its channel is closed, or a server
that has stopped answering would collect them.
"""

import json
import logging
import posixpath
import re
import shlex
import socket
import stat
import threading
import time

from PyQt5.QtCore import QSettings, QThread, pyqtSignal
from PyQt5.QtWidgets import QApplication

from ..processing.fits_io import IMAGE, SPECTRUM, bytes_missing, named_as_casa_image, not_whole
from ..ui.file_facts import Facts, by_name, of_image, of_spectrum
from ..ui.open_window import (
    CASA,
    FOLDER,
    OTHER,
    UNREAD,
    Disk,
    File,
    Folder,
    Listing,
    Said,
    about,
    as_changed,
    ends_of,
    in_two_words,
    say_by_header,
    say_of_file,
    saved_list,
    say_what_it_holds,
)
from ..utils.reasons import why_failed
from ..utils.sizes import size_text
from . import at_once
from .browser_parts import FITS, IMAGES, TABLE, header_kind, kind_of
from .file_cache import server_name
from .remote_files import RemoteFiles, read_header
from .ssh_manager import ConnectionLost, RemoteFileInfo, SSHConnectionError, close_later

logger = logging.getLogger(__name__)

# Seconds a listing or a header waits for the server to say anything.
# (The fast listing says nothing until it has walked the folder.)
SERVER_TIMEOUT = 60
LISTED_FOR = 60  # s: so long a listing is taken as what is there
TYPED_ON = 0.15  # s: a path typed on for less is not completed yet
NO_TYPES = "The server was too slow to say which of the folders are CASA images. F5 asks it again."


def base_finished(thread):
    """QThread's own finished signal of ``thread``, whose class may have
    a ``finished`` of its own (with its result)."""
    return QThread.finished.__get__(thread, QThread)


def reason_of(error):
    """``error`` in the words that the user is told, which end a sentence."""
    if isinstance(error, socket.timeout):
        return f"the server did not answer for {SERVER_TIMEOUT} s"
    return why_failed(error)


class Question:
    """What a thread asks of the server, for another thread to stop."""

    _asked = threading.local()

    def __init__(self):
        self.stopped = False
        self._waits_on = []

    @classmethod
    def now(cls):
        """The one that this thread is about."""
        return getattr(cls._asked, "now", None) or cls()

    def answer(self, asked):
        """``asked()``, on this thread."""
        self._asked.now = self
        try:
            return asked()
        finally:
            self._waits_on.clear()

    def waits_on(self, channel):
        """It is ``channel`` (or an SFTP session) that is waited on from here on.
        Returns that."""
        self._waits_on.append(channel)
        if self.stopped:
            close_later(channel)
        return channel

    def go_on(self):
        """Raises InterruptedError if it is no longer wanted."""
        if self.stopped:
            raise InterruptedError("Stopped")

    def stop(self):
        """It is no longer wanted: what it waits on is closed."""
        self.stopped = True
        for channel in list(self._waits_on):
            close_later(channel)


# ---------------------------------------------------------- what is in a folder

# For python3 (3.4 will do) on the server: what is in the folder given to it, after "OK:"
# (what does not begin so is no answer). A folder that holds a CASA table gets the type of
# that ('t', from its table.info), a CASA image the date of its newest file (as
# ssh_manager.image_date). Empty lines go out while it works, so that SERVER_TIMEOUT
# measures a stall, not how large the folder is.
_LIST = """
import os, json, sys, stat, time
path = sys.argv[1]
entries = []
BEAT = 15
last_beat = 0

def beat():
    global last_beat
    now = time.time()
    if now - last_beat >= BEAT:
        last_beat = now
        try:
            sys.stdout.write("\\n")
            sys.stdout.flush()
        except (IOError, OSError):
            os._exit(1)  # (nobody is listening any more)

def table_type(folder):
    try:
        with open(os.path.join(folder, 'table.info')) as f:
            line = f.readline()
    except (IOError, OSError, UnicodeError):
        return ''
    key, _, value = line.partition('=')
    return value.strip() if key.strip() == 'Type' else ''

def image_date(folder, date):
    try:
        names = os.listdir(folder)
    except OSError:
        return date
    for name in names:
        beat()
        if name != 'table.lock':
            try:
                date = max(date, os.lstat(os.path.join(folder, name)).st_mtime)
            except OSError:
                pass
    return date

def add_entry(name, is_dir, size, mtime):
    beat()
    entry = {'n': name, 'd': is_dir, 's': size, 'm': mtime}
    if is_dir:
        full = os.path.join(path, name)
        entry['t'] = table_type(full)
        if entry['t'] == 'Image':
            entry['m'] = image_date(full, mtime)
    entries.append(entry)

try:
    # Fast path: os.scandir (Python 3.5+) - single syscall per entry
    try:
        scanner = os.scandir(path)
    except AttributeError:
        scanner = None

    if scanner is not None:
        for e in scanner:
            try:
                s = e.stat()
                add_entry(e.name, e.is_dir(), s.st_size, s.st_mtime)
            except OSError:
                continue  # (a broken link)
    else:
        # Fallback: os.listdir + os.stat (Python 3.4)
        for name in os.listdir(path):
            full = os.path.join(path, name)
            try:
                s = os.stat(full)
            except OSError:
                continue
            add_entry(name, stat.S_ISDIR(s.st_mode), s.st_size, s.st_mtime)

    sys.stdout.write("OK:" + json.dumps(entries))
except Exception as exc:
    sys.stderr.write(str(exc))
    sys.exit(1)
"""


def entries_in(connection, folder, question=None):
    """What is in the server's ``folder``, hidden files too, the folders first, as
    [RemoteFileInfo]; and whether that is all that can be known, or came by SFTP
    after the server was too slow to say what tables the folders hold. Raises what
    is in the way. On a thread: it takes a trip to the server, and as long as its
    disk does."""
    question = question or Question.now()
    in_time = True
    try:
        entries = _entries_by_command(connection, folder, question)
    except Exception as e:
        question.go_on()
        logger.debug(f"{folder} is not listed by a command: {e}")
        in_time = not isinstance(e, socket.timeout)
        entries = _entries_by_sftp(connection, folder, question)
    question.go_on()
    return sorted(entries, key=lambda entry: (not entry.is_dir, entry.name.lower())), in_time


def _entries_by_command(connection, folder, question):
    command = f"python3 -c {shlex.quote(_LIST)} {shlex.quote(folder)}"
    _stdin, stdout, stderr = connection.exec_command(command, timeout=SERVER_TIMEOUT)
    channel = question.waits_on(stdout.channel)
    # (recv_exit_status never gives up on a server that closes its output and
    # sends no status: closing the channel ends it)
    gave_up = threading.Event()
    watchdog = threading.Timer(SERVER_TIMEOUT, lambda: (gave_up.set(), close_later(channel)))
    watchdog.daemon = True
    try:
        question.go_on()
        said = stdout.read().decode("utf-8").strip()
        stderr.read()
        watchdog.start()
        status = channel.recv_exit_status()
    finally:
        watchdog.cancel()
        close_later(channel)  # (its command may run on)
    if gave_up.is_set():
        raise socket.timeout()
    if status or not said.startswith("OK:"):
        raise SSHConnectionError("There is no python3 on the server, or it could not read the folder")
    return [
        RemoteFileInfo(
            entry["n"], posixpath.join(folder, entry["n"]), entry["d"], entry["s"], entry["m"],
            entry.get("t") if entry["d"] else None)
        for entry in json.loads(said[len("OK:"):])
    ]


def _entries_by_sftp(connection, folder, question):
    """The same without the types of the tables: the slow way, which any server has."""
    if not connection.is_connected():
        raise ConnectionLost()
    sftp = question.waits_on(connection.open_sftp())
    try:
        sftp.get_channel().settimeout(SERVER_TIMEOUT)
        return [
            RemoteFileInfo(
                seen.filename, posixpath.join(folder, seen.filename), stat.S_ISDIR(seen.st_mode), seen.st_size,
                seen.st_mtime)
            for seen in sftp.listdir_attr(folder)
        ]
    finally:
        close_later(sftp)


_listings = {}  # (the server, a folder there) -> [what is in it, when it was listed, its rows in a list or None]


_NOT_LISTED = None, 0.0, None


def _listing_of(connection, folder):
    # (a host may be several servers: by who is signed in, and by its port)
    return f"{connection.username}@{connection.host}:{connection.port}", folder


def listed_lately(connection, folder):
    """What is in the server's ``folder`` if that was listed less than a minute
    ago, else None."""
    entries, when, _rows = _listings.get(_listing_of(connection, folder), _NOT_LISTED)
    return entries if time.time() - when < LISTED_FOR else None


def keep_listing(connection, folder, entries):
    _listings[_listing_of(connection, folder)] = [entries, time.time(), None]


def forget_listings():
    _listings.clear()


def list_folder(connection, folder):
    """What is in the server's ``folder``, asked on this thread. Raises
    RuntimeError, saying why it could not be listed."""
    try:
        return entries_in(connection, folder, Question())[0]
    except Exception as e:
        raise RuntimeError(reason_of(e)) from e


class ListDirectoryThread(QThread):
    """Lists the server's folder ``path``, with what came of it as signals."""

    finished = pyqtSignal(list)  # of RemoteFileInfo, the folders first
    error = pyqtSignal(str)  # why it could not be

    def __init__(self, connection, path):
        super().__init__()
        self.connection, self.path = connection, path
        self._question = Question()

    def cancel(self):
        """It is no longer wanted: it ends where it waits, and says nothing."""
        self._question.stop()

    def run(self):
        try:
            entries, _in_time = entries_in(self.connection, self.path, self._question)
        except Exception as e:
            if not self._question.stopped:
                logger.warning(f"{self.path} could not be listed: {e}")
                self.error.emit(reason_of(e))
        else:
            self.finished.emit(entries)


def header_text(path, connection):
    """The FITS header at the start of the server's file ``path``, read
    2880-byte block by block to its END card: never the image."""
    sftp = connection.open_sftp()
    try:
        sftp.get_channel().settimeout(SERVER_TIMEOUT)
        with sftp.open(path, "rb") as raw:
            return read_header(raw, gzipped=path.lower().endswith(".gz"))
    finally:
        sftp.close()


# ----------------------------------------------------- what the window asks for

_AS_LISTED = {FITS: IMAGE, TABLE: FOLDER}  # what browser_parts.kind_of says, as the window's list has it


class ServerDisk(Disk):
    """The files of the server at the other end of ``connection``. ``cache`` has the
    copies of them that are on this computer."""

    paths = posixpath
    read_at_once = 50
    reads_named = False  # (they would have to be fetched, for each step along the list)
    counted = FOLDER, CASA
    RECENT = 6  # folders kept

    def __init__(self, connection, cache):
        self.connection, self.cache = connection, cache
        self.host = server_name(connection)
        self.files = RemoteFiles(connection, cache)
        port = connection.port
        self.key = f"remote-{connection.host}" + ("" if port in (22, None) else f"-{port}")
        self._within = {}  # a folder -> the names of those in it, for the paths typed
        self._untyped = set()  # the folders listed without what kind of tables are in them
        self._no_header = set()  # what was asked for its header since the listing, and has none that can be read
        self._one = threading.Lock()  # headers are asked for one after the other: a server has few channels

    def close(self):
        """Nothing is asked any more. (Closing a channel waits as long as the network does.)"""
        threading.Thread(target=self.files.close, name="ssh-files-close", daemon=True).start()

    # (at once)
    def home(self):
        """The home folder, "~" for as long as the server was not asked where it is."""
        return self.connection.last_home or "~"

    def whole(self, path):
        if path == "~" or path.startswith("~/"):
            path = self.home() + path[1:]
        return path if path.startswith("~") else posixpath.normpath("/" + path.lstrip("/"))

    def split(self, path):
        return ("~", "") if path == "~" else posixpath.split(path)

    def typed(self, text, folder):
        text = text.strip().strip("'\"")
        place = re.fullmatch(r"(?:[^@:/]+@)?([^@:/]+):([/~].*)", text)  # (as scp writes it, and the path field)
        if place and place[1] in (self.connection.host, self.host.split(":")[0]):
            text = place[2]
        return self.whole(text if text.startswith("~") else posixpath.join(folder, text))

    def copied(self):
        return [line for line in QApplication.clipboard().text().splitlines() if line.strip()]

    def recent(self):
        return saved_list(f"remote_browser/recent/{self.key}")

    def remember(self, folder):
        """An image was opened from ``folder``."""
        self._keep([folder, *(path for path in self.recent() if path != folder)][: self.RECENT])

    def forget_recent(self, folder=""):
        """``folder`` is taken from the recent ones, or all of them are."""
        self._keep([path for path in self.recent() if path != folder] if folder else [])

    def _keep(self, folders):
        QSettings("SolarViewer", "SolarViewer").setValue(f"remote_browser/recent/{self.key}", folders)

    def forget(self, folder):
        _listings.pop(_listing_of(self.connection, folder), None)
        self._within.clear()

    def why(self, error):
        return reason_of(error)

    def copy_of(self, file):
        """The copy here of a ``file`` of the list as it is there now, "" if there is none."""
        return str(self.cache.get_cached_path(self.host, file.path, file.changed, file.size) or "")

    # (on a thread)
    def look_at(self, path, stand_on, opens):
        path = self._from_home(path)
        try:
            entries = self._entries(path)
        except FileNotFoundError:
            path, stand_on = self._nearest(path), path
            entries = self._entries(path)
        if _is_image(path, entries):
            path, stand_on = posixpath.dirname(path), path
            entries = self._entries(path)
        return Listing(path, stand_on, self._rows(path, entries), False, NO_TYPES if path in self._untyped else "")

    def _from_home(self, path):
        """``path`` whole. Where it begins with the home folder, the server is asked for that."""
        if not self.connection.is_connected():
            raise ConnectionLost()  # (RemoteFiles would try to connect by itself, for each thing asked)
        if path.startswith("~") and not self.connection.last_home:
            return posixpath.normpath(self.connection.get_home_directory() + path[1:])
        return self.whole(path)

    def _nearest(self, path):
        """What is shown for a ``path`` that is not there: the folder it is in, if it is a
        file; the nearest one above what is gone; the home folder rather than one of all
        homes."""
        while path != "/":
            path = posixpath.dirname(path)
            if self.files.exists(path):
                break
        home = self._from_home("~")
        return home if posixpath.commonpath([home, path]) == path else path

    def _entries(self, folder):
        entries = listed_lately(self.connection, folder)
        if entries is None:
            self._no_header.clear()
            entries, in_time = entries_in(self.connection, folder)
            (self._untyped.discard if in_time else self._untyped.add)(folder)
            if in_time:
                keep_listing(self.connection, folder, entries)
        for entry in entries:  # (then none of them has to be looked up)
            self.files.note(entry.path, (int(entry.mtime), entry.size, entry.is_dir))
        return entries

    def _rows(self, folder, entries):
        """The Files of a list of ``entries``. Those of a listing that is kept are, too, with
        what was found out about them since: of 12,000 files they take a third of a second."""
        listed = _listings.get(_listing_of(self.connection, folder), _NOT_LISTED)
        rows = listed[2] if listed[0] is entries else None
        if rows is None:
            rows = list(map(self._file, entries))
            if listed[0] is entries:
                listed[2] = rows
            return rows
        for file in rows:  # (one may have been fetched meanwhile, or its copy be gone)
            if file.kind in (IMAGE, SPECTRUM, CASA):
                file.here = self.copy_of(file)
        return rows

    def _file(self, entry):
        kind = kind_of(entry)
        file = File(entry.name, entry.path, _AS_LISTED.get(kind, kind), entry.size, entry.mtime)
        if kind == TABLE:
            file.has_table(entry.table_type or "Measurement Set")  # (not looked at: by its name)
        elif kind in IMAGES:
            file.here = self.copy_of(file)
        return file

    def what_is(self, path):
        path = self._from_home(path)
        if not self.files.exists(path):
            return ""
        return FOLDER if self.files.is_dir(path) and not _is_image(path, self._entries(path)) else IMAGE

    def folders_in(self, folder):
        question = Question.now()
        if folder not in self._within:
            time.sleep(TYPED_ON)
            question.go_on()
            [names] = self.files.listdirs([self._from_home(folder)])
            self._within[folder] = [name for name, _path, is_folder in names if is_folder]
        return self._within[folder]

    def what_they_hold(self, files):
        folders = at_once.counts(self.connection, [file.path for file in files if file.kind == FOLDER])
        images = at_once.sizes(self.connection, [file.path for file in files if file.kind == CASA])
        held = []
        for file in files:
            if file.path in images:
                file.size = images[file.path]
                held.append(size_text(file.size))
            else:
                held.append(in_two_words(*folders[file.path]) if file.path in folders else "")
        return held

    def facts_of(self, files):
        if not self.connection.is_connected():
            raise ConnectionLost()  # (nothing was read of them: they are asked for again)
        # (of a CASA image its tables would have to be fetched: its name has to do)
        headers = self._headers([file.path for file in files if file.kind != CASA])
        return [_facts(file.path, headers.get(file.path)) for file in files]

    def _headers(self, paths):
        """{path: its header, None if it cannot be read}."""
        question = Question.now()
        if not self.connection.is_connected():
            return dict.fromkeys(paths)
        with self._one:
            question.go_on()
            asked = [path for path in paths if path not in self._no_header]
            headers = self.files.headers(asked, cancelled=lambda: question.stopped) if asked else {}
        question.go_on()
        if self.connection.is_connected():
            self._no_header.update(path for path in asked if headers[path] is None)
        return dict.fromkeys(paths) | headers

    def look_into(self, folder):
        from ..core.file_navigation import images_as_named, images_listed

        entries, alike = self._entries(self._from_home(folder)), []
        left = [entry.path for entry in images_listed(entries) if kind_of(entry) != SPECTRUM]
        while left:  # (those of a kind that there are most of, the first one shown)
            images = images_as_named(left[0], entries)
            alike, these = max(alike, images, key=len), set(images)
            left = [path for path in left[1:] if path not in these]
        return Folder(len(alike), (), 0.0, alike[0], ends_of(alike)) if alike else Folder()

    def say_of_folder(self, folder, holds):
        those = holds.first, *holds.ends
        facts = list(map(by_name, those))
        if not all(each.begins and each.source for each in facts):
            headers = self._headers([path for path in dict.fromkeys(those) if not named_as_casa_image(path)])
            facts = [
                read if read.kind else named
                for named, read in zip(facts, (_facts(path, headers.get(path)) for path in those))]
        copy = self.files.cached(holds.first, ask=False)
        return say_what_it_holds(folder, holds, facts[0], facts[1:], as_changed(copy) if copy else ())

    def say_of_file(self, file):
        if file.here:  # (that says all, a CASA image's header too)
            copy = File(file.name, file.here, file.kind, file.size, file.changed)
            copy.holds = file.holds
            return say_of_file(copy)
        if file.kind == CASA:
            return say_by_header(file, by_name(file.path, IMAGE), None)
        if file.kind == OTHER:
            return Said(file.name, "", "", about(file), "SolarViewer does not open files of this kind.", "file")
        header = self._headers([file.path])[file.path]
        facts = _facts(file.path, header) if header is not None else by_name(file.path)
        return say_by_header(file, facts, header, self._what_is_wrong(file, header))

    def _what_is_wrong(self, file, header):
        """Why the ``file`` will not open once it was fetched, as far as its ``header`` (None:
        it was not read) and its size tell."""
        if header is None:
            if not self.connection.is_connected():
                return ""
            return UNREAD if file.size else "The file is empty."
        lacks = 0 if file.path.lower().endswith(".gz") else bytes_missing(header, file.size)
        if not lacks:
            return ""
        # (as it was when the folder was listed, if that is known; by the clock of the server)
        listed = _listings.get(_listing_of(self.connection, posixpath.dirname(file.path)), _NOT_LISTED)[1]
        return not_whole(file.size, lacks, growing=(listed or time.time()) - file.changed < 60)

    def picture_of(self, path, far):
        return super().picture_of(path, False)  # (the copy, on this computer)


def _is_image(path, entries):
    """Whether the folder ``path`` with these ``entries`` in it is a CASA image."""
    return named_as_casa_image(posixpath.basename(path)) and any(entry.name == "table.info" for entry in entries)


def _facts(path, header):
    """The Facts of a file of the server by its ``header``, empty for None."""
    kind = None if header is None else header_kind(header.tostring())
    return of_spectrum(header) if kind == SPECTRUM else of_image(path, header) if kind == FITS else Facts()
