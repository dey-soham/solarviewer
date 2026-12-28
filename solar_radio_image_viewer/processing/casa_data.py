"""
What CASA does about its own data while its tools are imported, told to a
listener.

CASA keeps the tables it computes with (the "measures": Earth orientation,
leap seconds, ephemerides; and the rest of its "casarundata") in
``~/.casa/data``. When casatools is first imported in a process it looks,
once a day, for newer ones on its servers and downloads what is new before
the import goes on (casaconfig's ``do_auto_updates``). That can hold the
start-up for a minute or more, and CASA says nothing meanwhile.

Inside ``told`` the slow steps of that (asking a server what it has, the
download) are reported to a listener, the splash screen's; what they took is
kept for a note after the start (``start_note``). The listener is also told
when CASA begins to replace what it has: a program that ends in the middle of
that leaves tables cut short, which no program can use and which CASA neither
repairs nor replaces again.

Nothing of what CASA does is changed: its own functions run, wrapped. With a
casaconfig laid out differently nothing is reported, and it runs as ever.

Preferences can turn the look off (``LOOK_FOR_NEWER``, heard as the
application is made, before CASA loads; see the package's ``configure_casa``),
for SolarViewer only: CASA's own configuration is left alone. The processes
that a window starts do not look in any case.
"""

import functools
import glob
import importlib
import inspect
import logging
import os
import tarfile
import time
from contextlib import contextmanager

from ..core.places import menu_path
from ..utils.words import told_path

logger = logging.getLogger(__name__)

LOOK_FOR_NEWER = "casa/look_for_newer"  # the setting: whether CASA may look, yes until turned off
HOW_TO_STOP = f"To turn that off: {menu_path('preferences')} > Starting."
# Shown while the start waits for it
HINT = "CASA looks for newer data once a day, as it starts. " + HOW_TO_STOP

CHECK, REPLACE, DOWNLOAD, IDLE = "check", "replace", "download", "idle"

# casaconfig's functions that wait for a server: (module, function, which)
_SLOW = (
    ("casaconfig.private.data_available", "data_available", CHECK),
    ("casaconfig.private.measures_available", "measures_available", CHECK),
    ("casaconfig.private.get_data_lock", "get_data_lock", REPLACE),
    ("casaconfig.private.do_untar_url", "do_untar_url", DOWNLOAD),
)

# What this process's start waited for
downloads = []  # (what, megabytes unpacked, seconds)
checks = []  # seconds, of each time a server was asked what it has


def looks_by_itself():
    """Whether CASA would look for newer data as its own configuration
    (~/.casa/config.py) has it; None without CASA."""
    try:
        from casaconfig.private import config_defaults  # (the files as read)
    except Exception:
        return None
    # (its other switch, data_auto_update, does nothing without this one)
    return bool(config_defaults.measures_auto_update)


def data_name(file_name):
    """What a file CASA downloads holds, in words: its measures tables
    (``WSRT_Measures_….ztar``) or the rest of its data (``casarundata-…``)."""
    return "measures tables" if "measures" in str(file_name).lower() else "data"


def describe(event, what="", megabytes=0.0):
    """``(what holds the start up, how far it is, a hint)`` for an event
    heard in ``told``; empty strings when nothing holds it up any more."""
    if event == CHECK:
        return "Checking for newer CASA data…", "", HINT
    if event == DOWNLOAD:
        return f"Downloading CASA's {what or 'data'}…", f"{megabytes:,.0f} MB" if megabytes >= 1 else "", HINT
    return "", "", ""


def duration(seconds):
    """``seconds`` as "48 s" or "1 min 12 s"."""
    seconds = int(round(seconds))
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60} min {seconds % 60} s"


def start_note(least=5.0):
    """``(what CASA's look for newer data cost this start, how to turn it
    off)``, a sentence each without its full stop and with: for the log and
    the status bar once the window is up. Empty strings if nothing was
    downloaded and it took under ``least`` seconds."""
    if downloads:
        what = " and ".join(dict.fromkeys(name for name, _megabytes, _seconds in downloads))
        megabytes = sum(m for _name, m, _seconds in downloads)
        size = f"{megabytes:,.0f} MB in " if megabytes >= 1 else ""
        took = duration(sum(s for _name, _megabytes, s in downloads) + sum(checks))
        did = f"CASA downloaded new {what} as it started ({size}{took})"
    elif sum(checks) >= least:
        did = f"CASA took {duration(sum(checks))} to look for newer data as it started"
    else:
        return "", ""
    return did, f"It looks once a day. {HOW_TO_STOP}"


def folder_to_make(error):
    """The folder CASA keeps its tables in, where ``error``, which its import
    ended with, is that there is none yet, as on a computer where it was only
    just installed. None of any other error."""
    if type(error).__name__ != "AutoUpdatesNotAllowed" or not type(error).__module__.startswith("casaconfig"):
        return None
    from casaconfig import config

    folder = os.path.expanduser(config.measurespath)
    return None if os.path.lexists(folder) else folder


def why_no_start(error):
    """What to do about ``error``, which CASA's import ended with, if it is
    one of casaconfig's own: CASA has its tables nowhere, and could not get
    them. "" for any other error."""
    if not type(error).__module__.startswith("casaconfig"):
        return ""
    from casaconfig import config

    folder = _place_of_tables(config)
    kind = type(error).__name__
    if kind in ("AutoUpdatesNotAllowed", "NotWritable"):
        return (
            f"CASA keeps the tables it computes with in {folder}, a folder that has to exist and be yours. "
            "Make it and start SolarViewer again: CASA then downloads them, about 870 MB."
        )
    if kind in ("NoNetwork", "RemoteError"):
        return (
            f"CASA could not download the tables it computes with, and has none in {folder} yet. "
            "Connect to the internet and start SolarViewer again."
        )
    if kind in ("NoReadme", "BadReadme", "BadLock"):
        if _lock_says(os.path.expanduser(config.measurespath)) is None:
            return (
                f"Another program is downloading the tables CASA computes with, to {folder}. "
                "Start SolarViewer again when it has finished."
            )
        # (what is left of a download that was ended half way; CASA goes
        # neither on with it nor over it, at this start or any later one)
        return _broken_off(config)
    return f"CASA cannot use the tables it computes with, in {folder}. The details say what is wrong with them."


def _place_of_tables(config):
    return told_path(os.path.expanduser(config.measurespath or ""))


def _broken_off(config):
    # (CASA fills an empty folder as it loads only with both of its switches on)
    looks = config.measures_auto_update and config.data_auto_update
    then = "start SolarViewer again" if looks else "run python -m casaconfig --update-all"
    return (
        f"CASA cannot use the tables it computes with, in {_place_of_tables(config)}: a download of them seems to have "
        f"been broken off. Empty that folder and {then}: CASA then downloads them anew, about 870 MB."
    )


def _lock_says(folder):
    """Who replaces CASA's tables in ``folder``, or was ended while it did, as
    CASA's lock there has it; "" if nobody. None while a program is at it."""
    try:
        import fcntl

        with open(os.path.join(folder, "data_update.lock")) as lock:
            fcntl.lockf(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return lock.read()
    except BlockingIOError:
        return None
    except (ImportError, OSError, ValueError):  # (no such lock, or not CASA's)
        return ""


def _written_since_locked(folder):
    """Whether a measures table in ``folder`` was written since CASA's lock
    was: by the time that unpacking does not set back to the archive's."""
    locked = os.stat(os.path.join(folder, "data_update.lock")).st_mtime_ns
    return any(
        os.stat(path).st_ctime_ns >= locked
        for of in ("geodetic", "ephemerides")
        for path in glob.iglob(os.path.join(glob.escape(folder), of, "*", "*"))
    )


def cut_short():
    """``(which download was broken off, what to do)`` where CASA has loaded
    with tables that were being replaced when their program was killed, or the
    computer went off; ("", "") otherwise. CASA says in its lock who replaces
    them, and takes a readme away before it writes: both stay so, and it neither
    repairs such tables nor looks for newer ones any more. The readme of the
    measures tables goes before their download is asked for: where that failed
    at once, the tables are whole."""
    try:
        from casaconfig import config

        folder = os.path.expanduser(config.measurespath)
        which = _lock_says(folder)
        if not which:
            return "", ""
        if os.path.exists(os.path.join(folder, "readme.txt")) and (
            os.path.exists(os.path.join(folder, "geodetic", "readme.txt")) or not _written_since_locked(folder)
        ):
            return "", ""
    except Exception:  # (no CASA, or no folder of its own)
        return "", ""
    return which, (
        _broken_off(config) + " SolarViewer shows and measures images without them; other work with CASA may fail."
    )


def until_replaced():
    """What Ctrl+C waits for while CASA replaces its tables ("SolarViewer ends
    when ..."), and the way out, as a server that takes a request and does not
    answer puts it off for ever. What that costs is said here, before it is done."""
    from casaconfig import config

    return (
        f"CASA has replaced its tables. Ctrl+\\ ends it now, but then {_place_of_tables(config)} has to be emptied, "
        "and CASA downloads them all anew, about 870 MB"
    )


def _checking(original, report, state):
    """``original`` (asks a server what it has), reported while it runs."""

    @functools.wraps(original)
    def wrapper(*args, **kwargs):
        outer = not state["depth"]  # (measures_available calls itself, for each of its sites)
        started = time.monotonic()
        state["depth"] += 1
        report(CHECK)
        try:
            return original(*args, **kwargs)
        finally:
            state["depth"] -= 1
            if outer:
                checks.append(time.monotonic() - started)
            if not state["depth"]:
                report(IDLE)

    return wrapper


def _downloading(original, report, state):
    """``original`` (casaconfig's ``do_untar_url``: downloads an archive and
    unpacks it as it comes), reported while it runs with the megabytes
    unpacked so far. Those are counted where casaconfig lets a caller look
    at each file unpacked, its ``extraction_filter``; what that filter
    decides is not changed."""
    try:
        signature = inspect.signature(original)
    except (TypeError, ValueError):
        signature = None

    @functools.wraps(original)
    def wrapper(*args, **kwargs):
        # (the archive's name: the second argument)
        what = data_name(kwargs.get("tarfile_name", args[1] if len(args) > 1 else ""))
        count = {"bytes": 0, "told": 0.0}
        try:
            bound = signature.bind(*args, **kwargs)
            if "extraction_filter" in signature.parameters:
                # (None is what casaconfig itself replaces with this)
                keep = bound.arguments.get("extraction_filter") or getattr(
                    tarfile, "data_filter", lambda member, path: member
                )

                def counted(member, path):
                    kept = keep(member, path)
                    try:
                        if kept is not None:
                            count["bytes"] += int(getattr(kept, "size", 0) or 0)
                        now = time.monotonic()
                        if now - count["told"] >= 0.2:
                            count["told"] = now
                            report(DOWNLOAD, what, count["bytes"] / 1e6)
                    except Exception:  # (counting must never stop the unpacking)
                        pass
                    return kept

                bound.arguments["extraction_filter"] = counted
                args, kwargs = bound.args, bound.kwargs
        except Exception:  # a casaconfig with other arguments: no megabytes
            pass
        started = time.monotonic()
        state["depth"] += 1
        report(DOWNLOAD, what, 0.0)
        try:
            result = original(*args, **kwargs)
            downloads.append((what, count["bytes"] / 1e6, time.monotonic() - started))
            return result
        finally:
            state["depth"] -= 1
            if not state["depth"]:
                report(IDLE)

    return wrapper


def _replacing(original, report, _state):
    """``original`` (casaconfig's ``get_data_lock``, with which it begins to
    replace what it has), reported once the lock is its own, before it writes
    into it. Until then it looks for a network, and waits for another program
    that has the lock: nothing is cut short by an end there. Not where nothing
    was there to replace: after a first download that was broken off CASA does
    not load, and ``why_no_start`` says what to do."""

    @functools.wraps(original)
    def wrapper(*args, **kwargs):
        if "pull_data" in (*args, *kwargs.values()):  # (which of its functions asks)
            return original(*args, **kwargs)
        reported = []

        def opens(*args, **kwargs):
            import fcntl  # (not on Windows, where CASA is not either)

            lock = open(*args, **kwargs)
            fcntl.lockf(lock, fcntl.LOCK_EX)  # (as ``original`` does next: it has it then)
            reported.append(report(REPLACE))
            return lock

        module = importlib.import_module("casaconfig.private.get_data_lock")
        module.open = opens  # (goes before Python's own there; the lock is all it opens)
        try:
            lock = original(*args, **kwargs)
        finally:
            del module.open
        if not reported:  # (a casaconfig that opens it in another way)
            report(REPLACE)
        return lock

    return wrapper


_WRAPPERS = {CHECK: _checking, REPLACE: _replacing, DOWNLOAD: _downloading}


@contextmanager
def told(listener):
    """Inside, ``listener(event, what, megabytes)`` hears what CASA's look
    for newer data does (as casatools is imported there):

    - ``CHECK``: a server is asked what it has;
    - ``REPLACE``: CASA begins to replace what it has. It has done so when the
      import is over;
    - ``DOWNLOAD``: ``what`` ("measures tables", "data") is being
      downloaded, ``megabytes`` of it unpacked so far (repeated as they
      grow);
    - ``IDLE``: neither any more.

    The listener is called on the thread that imports; what it raises is
    dropped.
    """
    state = {"depth": 0}

    def report(event, what="", megabytes=0.0):
        try:
            listener(event, what, megabytes)
        except Exception:
            logger.debug("A listener of CASA's data update failed", exc_info=True)

    wrapped = []
    try:
        import casaconfig

        for module_name, name, kind in _SLOW:
            try:
                # (casaconfig itself imports some of them only when it downloads)
                module = importlib.import_module(module_name)
            except Exception:
                continue
            original = getattr(module, name, None)
            if not callable(original):
                continue
            wrapper = _WRAPPERS[kind](original, report, state)
            # (casaconfig's functions import these when called, from either place)
            for owner in (module, casaconfig):
                if getattr(owner, name, None) is original:
                    setattr(owner, name, wrapper)
                    wrapped.append((owner, name, original))
    except Exception:  # CASA is not installed, or its configuration does not load
        pass
    try:
        yield
    finally:
        for owner, name, original in reversed(wrapped):
            setattr(owner, name, original)
