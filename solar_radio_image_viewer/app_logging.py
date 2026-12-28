"""
The application's log.

Modules log with ``logging.getLogger(__name__)``. Once :func:`setup` has run
(at startup), the package's records at INFO and above are written to
``sys.stderr``, which the log window shows, and every line written to stdout
or stderr, logged or printed, is also kept in a log file:
~/.solarviewer/logs/solarviewer.log, rotated at 1 MB, with 3 old files kept.
A tool the main window starts (pipeline/launch.py) is a process of its own,
with a log file of its own beside it (:func:`tool_log`).
"""

import logging
import re
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_FILE = Path.home() / ".solarviewer" / "logs" / "solarviewer.log"
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"  # (starts each line of the file, with a space after it)
# The colours and cursor moves that programs write for a terminal
TERMINAL_CODES = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

_installed = False
_log_file = LOG_FILE  # this process's (see setup)


def tool_log(tool):
    """The log file of ``tool``, started by the main window: two processes
    writing to one file would lose lines as it is rotated."""
    return LOG_FILE.with_name(f"{tool}.log")


def current_log():
    """The log file this process writes; None if it writes none."""
    return _log_file


def write_no_log():
    """A command typed in a terminal says there what it has to say: the
    application's log file is the main window's, which may be running too."""
    global _log_file
    _log_file = None


class _LineFile:
    """Appends whole lines of output to the rotating log file, with the time.
    Of a line rewritten with carriage returns (a progress bar) only its final
    state is kept."""

    def __init__(self, path):
        self.handler = RotatingFileHandler(
            path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        self.handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", TIME_FORMAT))
        self._partial = ""
        self._lock = threading.Lock()

    def write(self, text):
        with self._lock:
            lines = (self._partial + text).split("\n")
            self._partial = lines.pop()
        for line in lines:
            line = TERMINAL_CODES.sub("", line).rstrip().rsplit("\r", 1)[-1]
            if line:
                self.handler.handle(logging.makeLogRecord({"msg": line}))


class _Tee:
    """A stream (stdout or stderr) that also copies what is written to it to
    the log file."""

    def __init__(self, stream, line_file):
        self._stream = stream
        self._line_file = line_file

    def write(self, text):
        try:
            self._line_file.write(text)
        except Exception:
            pass  # the log file must never break output
        return self._stream.write(text) if self._stream else len(text)

    def flush(self):
        if self._stream:
            self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


class _StderrHandler(logging.StreamHandler):
    """Writes to whatever ``sys.stderr`` is when a record comes (the log
    window replaces it after start-up)."""

    @property
    def stream(self):
        return sys.stderr

    @stream.setter
    def stream(self, value):
        pass


def _nobody_says(record):
    """Whether no logger between that of the ``record`` and the root one writes
    it already, as astropy's and sunpy's do."""
    logger = logging.getLogger(record.name)
    while logger.parent is not None:
        if any(isinstance(handler, logging.StreamHandler) for handler in logger.handlers):
            return False
        logger = logger.parent
    return True


def setup(path=None):
    """Start the process's log (once): log records to stderr, and all output
    to the log file, ``path`` (by default the application's)."""
    global _installed, _log_file
    if _installed:
        return
    _installed = True
    _log_file = Path(path or LOG_FILE)

    package = logging.getLogger("solar_radio_image_viewer")
    package.setLevel(logging.INFO)
    handler = _StderrHandler()
    handler.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
    package.addHandler(handler)
    package.propagate = False  # (else the root logger's handler says it again)

    # The warnings of libraries. (One that sets up the root logger, as drms does when it
    # is imported, finds that done: every warning of astropy's came twice after that.)
    others = _StderrHandler()
    others.setLevel(logging.WARNING)
    others.setFormatter(logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))
    others.addFilter(_nobody_says)
    logging.getLogger().addHandler(others)

    try:
        _log_file.parent.mkdir(parents=True, exist_ok=True)
        line_file = _LineFile(_log_file)
    except OSError as e:
        package.warning(f"No log file ({e}): the window Messages of SolarViewer has everything all the same")
        return
    sys.stdout = _Tee(sys.stdout, line_file)
    sys.stderr = _Tee(sys.stderr, line_file)
