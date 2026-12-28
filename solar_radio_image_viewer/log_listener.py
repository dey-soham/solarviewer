"""
Hears what is printed and logged from the start of the program on, for the window that
shows it (log_console.py), which is made when somebody asks for it.
"""

import sys
import time
from collections import deque

from PyQt5.QtCore import QObject, pyqtSignal

TIME = "%H:%M:%S"  # of a line
MOST_LINES = 20000  # that the window keeps; the log file (app_logging.py) keeps everything


class StreamRedirector:
    """A stream (stdout or stderr) that also sends what is written to it to ``signal``."""

    def __init__(self, original_stream, signal):
        self.original_stream = original_stream
        self.signal = signal

    def write(self, text):
        try:
            if self.original_stream:
                self.original_stream.write(text)
                self.original_stream.flush()
            if text:
                self.signal.text_written.emit(text)
        except Exception:
            pass  # (the log must never stop the work it tells of)
        return len(text)

    def flush(self):
        try:
            if self.original_stream:
                self.original_stream.flush()
        except Exception:
            pass

    def isatty(self):
        return getattr(self.original_stream, "isatty", lambda: False)()

    def __getattr__(self, name):
        return getattr(self.original_stream, name)


class _Listener(QObject):
    """Brings what any thread writes to the window, and keeps it, with the time it
    came, until there is one."""

    text_written = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._kept = deque(maxlen=2 * MOST_LINES)  # (print writes the end of a line by itself)
        self.text_written.connect(self._keep)
        sys.stdout = StreamRedirector(sys.stdout, self)
        sys.stderr = StreamRedirector(sys.stderr, self)

    def _keep(self, text):
        self._kept.append((time.strftime(TIME), text))

    def tell(self, window):
        """``window`` has all of it from now on."""
        if self._kept is not None:
            self.text_written.disconnect(self._keep)
            kept, self._kept = self._kept, None
            for when, text in _of_one_time(kept):
                window.append_text(text, when)
        self.text_written.connect(window.append_text)


def _of_one_time(kept):
    """What was written in the same second as one piece: many are slow to put in."""
    pieces, last = [], None
    for when, text in kept:
        if when != last and pieces:
            yield last, "".join(pieces)
            pieces = []
        last = when
        pieces.append(text)
    if pieces:
        yield last, "".join(pieces)


_listener = None


def listen():
    """From here on everything written goes to the window as well."""
    global _listener
    if _listener is None:
        _listener = _Listener()
    return _listener
