"""
Sessions: all that was open in the window and how it was shown, to come back to.

A session is a JSON file to read (File > Save session…), with a version number.
It holds the window's tabs; of a tab its name, layout and panes; of a pane the
file it shows and one entry for each thing that was arranged. Every feature
adds its own: ``pane_entry(name, save, restore, shown)``, below.

SolarViewer keeps two kinds by itself (``KeptSessions``): what was open when it
was last closed, and what is open now, for when it does not get to closing.

No Qt here. What the application's own entries are is in
``core/session_panes.py``, the window's part in ``core/session_window.py``.
"""

import json
import logging
import math
import os
import socket
import threading
import time
from pathlib import Path, PurePath
from typing import Callable, NamedTuple, Optional

from ..ui.saving import no_writing_in, told_path
from ..utils.reasons import NO_WRITING, capital, ended, why_failed
from ..utils.words import counted

logger = logging.getLogger(__name__)

FORMAT = "SolarViewer session"
# Raised only when a file could no longer be read by an older SolarViewer:
# entries it does not know, it keeps and passes over (and what it asks for is
# still written)
VERSION = 1
SUFFIX = ".svsession"
SESSION = "session"  # what kind of file it is (file_navigation.what_to_open)
# A line of the file is no longer than this, where it can be broken
LINE = 100
# Of the sessions that were cut short, so many are offered, for so long (s)
OFFERED, OFFERED_FOR = 3, 7 * 86400


class SessionError(Exception):
    """Why a session cannot be read or written, for the user."""


# ---------------------------------------------------------------- the entries
class PaneEntry(NamedTuple):
    save: Callable
    restore: Optional[Callable]
    shown: Optional[Callable]


PANE_ENTRIES = {}  # name -> PaneEntry, in the order they are restored in


def pane_entry(name, save, restore=None, shown=None):
    """Sessions keep one thing more of every pane, as the entry ``name``:

    - ``save(pane, files)`` returns what to write, or None for nothing: plain
      values (dicts, lists, words, numbers, true or false), which come back
      with tuples as lists. A file is written as ``files.name(path)`` gives it.
    - ``restore(pane, saved, files)`` puts that on a pane that is empty, before
      its image is read: the image is drawn once, with all of it. It draws
      nothing itself. ``files.find(named)`` is where a file is now.
    - ``shown(pane, saved, files)`` is called once the image is shown, for what
      needs it.

    A pane whose file has no such entry stays as a new one is. What one of the
    three raises is logged and said (``files.notes``), and the rest goes on."""
    PANE_ENTRIES[name] = PaneEntry(save, restore, shown)


def pane_state(pane, files):
    """The entries of ``pane``, by name: those of a newer SolarViewer that
    came with its image (``pane.session_unknown``) as they were."""
    path, unknown = pane.session_unknown
    state = dict(unknown) if path == pane.image_on_screen()[0] else {}
    for name, entry in PANE_ENTRIES.items():
        try:
            saved = plain(entry.save(pane, files))
            json.dumps(saved, allow_nan=False)
        except Exception:
            logger.warning(f"The session goes without the {name} of {pane.source_path()}", exc_info=True)
            files.notes.append(f"The “{name}” of {os.path.basename(pane.source_path())} could not be saved.")
            continue
        if saved is not None:
            state[name] = saved
    return state


def restore_pane(pane, state, files, shown=False):
    """Put the entries of ``state`` on ``pane``: those for an empty pane, or,
    with ``shown``, those for one whose image is there."""
    for name, entry in PANE_ENTRIES.items():
        put = entry.shown if shown else entry.restore
        if put is None or state.get(name) is None:
            continue
        try:
            put(pane, state[name], files)
        except Exception:
            image = os.path.basename(state["file"]["path"])
            logger.warning(f"The {name} of {image} in a session could not be restored", exc_info=True)
            note = f"The “{name}” that the session has of {image} could not be read."
            if note not in files.notes:  # (nor before its image was there)
                files.notes.append(note)


def unknown_entries(state):
    """What ``state`` holds that no feature here knows."""
    return {name: saved for name, saved in state.items() if name not in PANE_ENTRIES and name != "file"}


def plain(value):
    """``value`` as JSON has it: tuples as lists, NumPy's numbers as Python's,
    and what is no number (NaN, infinity) as null."""
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


# ------------------------------------------------------------------ the files
class Files:
    """How a session names the files of this computer: by the whole path, and
    by the one from the ``folder`` the session is in, so that it opens again
    after the folder was moved, or on somebody else's computer. (A session
    kept by the application itself is in no folder of the user's: None.)"""

    def __init__(self, folder=None):
        self.folder = os.path.abspath(folder) if folder else None
        self.notes = []  # what is not as it was, or could not be saved: to say at the end
        self._there = {}  # path -> whether it is there, where that was looked up

    def name(self, path):
        """``path`` as the session has it."""
        path = os.path.abspath(path)
        named = {"path": path}
        if self.folder:
            try:
                named["beside"] = PurePath(os.path.relpath(path, self.folder)).as_posix()
            except ValueError:
                pass  # (on another drive of Windows)
        return named

    def find(self, named):
        """Where the file that ``name`` gave ``named`` for is now; its old path
        if it is nowhere (see ``is_there``)."""
        path, beside = named.get("path") or "", named.get("beside")
        if self.folder and path and not os.path.isabs(path):  # (written by hand: beside the session)
            path = os.path.normpath(os.path.join(self.folder, path))
        if not self.folder or not beside or not isinstance(beside, str):
            return path
        near = os.path.normpath(os.path.join(self.folder, beside))
        # A file in the session's own folder goes where that goes, copies too;
        # one outside it has stayed where it was, unless it is gone from there
        inside = not beside.startswith("..")
        first, second = (near, path) if inside else (path, near)
        return next((place for place in (first, second) if place and self.is_there(place)), path or near)

    def is_there(self, path):
        """Whether there is a ``path``. Asks the disk only for one that
        ``look_up`` did not."""
        if path not in self._there:
            self._there[path] = os.path.exists(path)
        return self._there[path]

    def look_up(self, session):
        """Look for every file ``session`` names, so that ``find`` does not
        have to: a disk of a network may take its time (so on a thread)."""
        if isinstance(session, dict):
            if isinstance(session.get("path"), str) and "server" not in session:
                self.find(session)
            session = session.values()
        elif not isinstance(session, list):
            return
        for item in session:
            self.look_up(item)


def name_anew(value, old, new):
    """``value``, a session or a part of one whose files ``old`` finds, with
    them named as ``new`` does: it goes into another session."""
    if isinstance(value, dict):
        if isinstance(value.get("path"), str) and "server" not in value:
            rest = {key: item for key, item in value.items() if key != "beside"}
            return {**rest, **new.name(old.find(value))}
        return {key: name_anew(item, old, new) for key, item in value.items()}
    if isinstance(value, list):
        return [name_anew(item, old, new) for item in value]
    return value


def read_session(path):
    """The session in the file ``path``. Raises SessionError, which says why
    it cannot be read."""
    name = os.path.basename(path)
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise SessionError(f"There is no {told_path(path)}.") from None
    except (OSError, UnicodeDecodeError) as e:
        raise SessionError(f"{name} could not be read: {why_failed(e)}.") from None
    try:
        # (NaN and Infinity are not JSON, but Python reads them: null, as plain() has them)
        session = json.loads(text, parse_constant=lambda _name: None)
    except ValueError as e:
        logger.info("%s is no JSON: %s", path, e)
        raise SessionError(f"{name} is not a SolarViewer session, or it was cut short.") from None
    version = session.get("version") if isinstance(session, dict) else None
    if not isinstance(version, int) or session.get("format") != FORMAT:
        raise SessionError(f"{name} is not a SolarViewer session.")
    if version > VERSION:
        by = session.get("saved_by")
        raise SessionError(
            f"{name} was saved by a newer SolarViewer{f' ({by})' if by else ''}. Update SolarViewer to open it."
        )
    if not isinstance(session.get("tabs"), list):
        raise SessionError(f"{name} holds no tabs.")
    for number, tab in enumerate(session["tabs"], 1):
        if not _is_a_tab(tab):
            raise SessionError(f"{name} cannot be opened: its tab {number} is not as SolarViewer writes one.")
    return session


def _is_a_tab(tab):
    """Whether ``tab`` has what opening it goes by (someone may have changed
    the file). What is in the entries of a pane, each entry sees to itself."""

    def right(holder, **kinds):
        return isinstance(holder, dict) and all(
            isinstance(holder[name], kind) for name, kind in kinds.items() if holder.get(name) is not None
        )

    return (
        right(tab, layout=int, active_pane=int, linked_by=dict, playing=dict)
        and isinstance(tab.get("panes"), list)
        and all(
            right(pane, file=dict) and right(pane.get("file") or {}, path=str, server=str)
            for pane in tab["panes"] if pane is not None
        )
    )


def write_session(path, session):
    """Write ``session`` to the file ``path``: whole, or not at all. Raises
    OSError."""
    partial = f"{path}.{os.getpid()}.part"
    try:
        # (a byte that is no UTF-8, in the name of a file from an old disk, is written as JSON can have it, \udcfc, and is
        # that byte again when it is read)
        Path(partial).write_text(as_text(session) + "\n", encoding="utf-8", errors="backslashreplace")
        os.replace(partial, path)
    except OSError:
        try:
            os.remove(partial)
        except OSError:
            pass
        raise


def as_text(value, indent=0, before=0):
    """``value`` as JSON to be read: an entry to a line, and on one line what
    fits there after the ``before`` characters it has already."""
    line = json.dumps(value, ensure_ascii=False, allow_nan=False)
    if indent + before + len(line) < LINE or not value or not isinstance(value, (dict, list)):
        return line
    pad = " " * (indent + 2)
    if isinstance(value, dict):
        named = ((f"{json.dumps(key, ensure_ascii=False)}: ", item) for key, item in value.items())
        rows = [name + as_text(item, indent + 2, len(name)) for name, item in named]
    else:
        rows = [as_text(item, indent + 2) for item in value]
    start, end = ("{", "}") if isinstance(value, dict) else ("[", "]")
    return start + "\n" + ",\n".join(pad + row for row in rows) + "\n" + " " * indent + end


def images_in(session):
    """The ``file`` of every pane of ``session`` that shows one."""
    return [
        pane["file"]
        for tab in session["tabs"]
        for pane in tab["panes"]
        if pane and pane.get("file") and pane["file"].get("path")
    ]


def summary(session):
    """What ``session`` holds, in words: "3 images in 2 tabs"."""
    images, tabs = len(images_in(session)), len(session.get("tabs", []))
    words = counted(images, "image")
    return words if tabs < 2 else f"{words} in {tabs} tabs"


# ------------------------------------------------- those kept by themselves
class KeptSessions:
    """What SolarViewer keeps by itself, in ``folder``:

    - ``last.svsession``, what was open when it was last closed, and
      ``last-2.svsession``, that of another SolarViewer that ran at the same
      time and was closed before;
    - for each SolarViewer running, ``<computer>-<process>.svsession``, what is
      open in it now. It holds the lock of the ``.lock`` of that name for as
      long as it runs, whichever way it ends: a session nobody holds the lock
      of is one that was cut short (a crash, a power cut). It is offered, until
      it is opened again or old, to the next one started, which takes its lock
      over.

    ``keep`` may be called from a thread."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.last, self.last_too = (self.folder / f"{stem}{SUFFIX}" for stem in ("last", "last-2"))
        self._since = time.time()
        self._writing = threading.Lock()
        self._held = {}  # stem -> its open lock file, or None where there are no locks
        self._own = None  # this one's stem, once there is a file of it
        self._closed = False
        self._some_closed = False  # whether there is one of the last closing: it stays
        self.cut_short = []  # the paths of the sessions to offer, the newest first
        self.open_again = set()  # the paths of those that were opened since

    def take_over(self):
        """Find the sessions that were cut short, and hold them."""
        for path in self.folder.glob(f"*{SUFFIX}"):
            if path not in (self.last, self.last_too) and path.stem not in self._held and self._hold(path.stem):
                self.cut_short.append(path)
        for lock in self.folder.glob("*.lock"):
            # (one that ended before it had anything to keep)
            if lock.stem not in self._held and not os.path.exists(lock.with_suffix(SUFFIX)) and self._hold(lock.stem):
                self._let_go(lock.stem, remove=True)
        self.cut_short.sort(key=_written_at, reverse=True)
        for path in self.cut_short[:]:
            if self.cut_short.index(path) >= OFFERED or time.time() - _written_at(path) > OFFERED_FOR:
                self.cut_short.remove(path)
                self._let_go(path.stem, remove=True)

    def to_reopen(self):
        """The paths of what was open last, the newest first: the sessions
        that were cut short, and those of the last closing."""
        closed = [path for path in (self.last, self.last_too) if os.path.exists(path)]
        return sorted([*self.cut_short, *closed], key=_written_at, reverse=True)

    def any_to_reopen(self):
        """Whether there is any. The commands ask with every image that comes, and
        the folder may be on a network: it is not looked into once this is known."""
        self._some_closed = self._some_closed or any(map(os.path.exists, (self.last, self.last_too)))
        return self._some_closed or bool(self.cut_short)

    def taken(self, path):
        """The session in the file ``path`` is open again: it was not lost."""
        self.open_again.add(path)
        if path in self.cut_short:
            self.cut_short.remove(path)

    def keep(self, session):
        """``session`` is what is open now. Raises SessionError."""
        with self._writing:
            if self._closed:
                return
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                if self._own is None:
                    stem = f"{socket.gethostname()}-{os.getpid()}-{time.time_ns()}"
                    self._hold(stem)
                    self._own = stem
                write_session(self.folder / f"{self._own}{SUFFIX}", session)
            except OSError as e:
                why = why_failed(e, writing=True)
                raise SessionError(ended(no_writing_in(self.folder) if why == NO_WRITING else capital(why))) from None

    def close(self, session=None):
        """SolarViewer is closed, with ``session`` open: that is the last one
        now. With None, nothing was open: the one before stays."""
        with self._writing:
            self._closed = True
            if session is not None:
                self.folder.mkdir(parents=True, exist_ok=True)
                if _written_at(self.last) > self._since:
                    os.replace(self.last, self.last_too)  # (another one's, closed while this one ran)
                else:
                    self.last_too.unlink(missing_ok=True)
                write_session(self.last, session)
            done_with = {self._own, *(path.stem for path in self.open_again)}
            for stem in list(self._held):
                self._let_go(stem, remove=stem in done_with)

    def _hold(self, stem):
        """Take the lock of the session ``stem``. False if the SolarViewer it
        is of runs."""
        try:
            import fcntl
        except ImportError:  # (Windows)
            fcntl = None
        lock = None
        if fcntl is not None:
            try:
                lock = open(self.folder / f"{stem}.lock", "a")
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                lock.close()
                return False
            except OSError:  # (a folder one may not write to, a disk of a network that has no locks)
                if lock is not None:
                    lock.close()
                lock = None
        if lock is None and _may_run(stem):
            return False
        self._held[stem] = lock
        return True

    def _let_go(self, stem, remove):
        lock = self._held.pop(stem)
        if remove:
            for suffix in (SUFFIX, ".lock"):
                try:
                    (self.folder / f"{stem}{suffix}").unlink()
                except OSError:
                    pass
        if lock is not None:
            lock.close()


def _may_run(stem):
    """Whether the SolarViewer that the session ``stem`` is of may run, as far
    as can be told without its lock: one on another computer, which has the
    same folder over the network, may."""
    import psutil

    computer, _, pid = stem.rpartition("-")[0].rpartition("-")
    if computer and computer != socket.gethostname():
        return True
    return pid.isdigit() and int(pid) != os.getpid() and psutil.pid_exists(int(pid))


def _written_at(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0
