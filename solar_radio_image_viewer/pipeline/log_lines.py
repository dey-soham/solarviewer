"""
The lines of log files: when each was written, by what, and how bad it is
(no Qt here).

``LogLines`` turns the lines of a log, in their order, into LogRecords. It
knows these forms:

    2026-01-01 10:20:30,123 - INFO - name - message    (the older SIMPL pipeline's)
    2026-01-01 10:20:30,123 - name - INFO - message
    2026-01-01 10:20:30,123 - INFO - message
    2026-01-01 10:20:30 INFO    name: message          (the SIMPL pipeline's)
    2026-01-01 10:20:30 [INFO] message                 (SolarViewer's own)
    2026-01-01 10:20:30<tab>INFO<tab>name<tab>message  (CASA's)
    2026-01-01 10:20:30 message
    [INFO] message
    INFO: message

No line is left out. One of any other form (of a traceback, or the output of
a program the pipeline ran) is a further line of the entry above it: it has
no time, level or name of its own, and the rank of that entry.
"""

import re
from copy import copy
from datetime import datetime

LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
INFO, WARNING, ERROR = 1, 2, 3  # (their ranks: places in LEVELS)

# What logs call them: Python, CASA (SEVERE, INFO1…) and others
RANKS = {
    name: rank
    for rank, names in enumerate((
        "DEBUG DEBUG1 DEBUG2 DEBUGGING TRACE VERBOSE",
        "INFO INFO1 INFO2 INFO3 INFO4 INFO5 NOTICE SUCCESS",
        "WARNING WARN",
        "ERROR SEVERE",
        "CRITICAL FATAL",
    ))
    for name in names.split()
}

TRACEBACK = "Traceback (most recent call last):"

_NAMES = sorted(RANKS, key=len, reverse=True)
_LEVEL = "|".join(_NAMES)
_TIMED = re.compile(
    r"\[?((\d{4}[-/]\d\d[-/]\d\d[ T])?\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?)\]?"
    r"(?:[ \t](?:[-|:][ \t]+)?|(?=\[)|$)(.*)"
)
_TABBED = re.compile(rf"({_LEVEL})\t([^\t]*)(?:\t(.*)|$)")
_BRACKETED = re.compile(rf"\[({_LEVEL})\]:?[ \t]*(.*)", re.IGNORECASE)
_NAMED = re.compile(rf"({_LEVEL})[ \t]+([\w.<>-]+):(?:[ \t]+(.*)|$)")
_PLAIN = re.compile(rf"({_LEVEL})(?::[ \t]*|[ \t]+(?:\|[ \t]+)?|$)(.*)")
# In any case, but for "debug: false" and the like, one of a program's settings:
# as a level it would hide the lines after it too
_LOUD = "|".join(name for name in _NAMES if RANKS[name] >= INFO)
_COLON = re.compile(rf"({_LEVEL}|(?i:{_LOUD})):[ \t]*(.*)")
_ESCAPES = re.compile(r"\x1b(?:\[[0-9;?]*[@-~]|\][^\x07]*\x07|[@-Z\\^_])")  # (colours, for a terminal)


class LogRecord:
    """One line of a log."""

    def __init__(self, level, name, message, timestamp=None, rank=None):
        self.level = level  # as the log calls it
        self.name = name
        self.message = message
        self.timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S") if timestamp is None else timestamp
        self.rank = rank_of(level, INFO) if rank is None else rank


def rank_of(level, other=None):
    """The place in LEVELS of what a log calls ``level``; ``other`` for no
    level."""
    return RANKS.get(level.strip().upper(), other)


def log_entry(record):
    """A LogRecord as the table's model keeps it."""
    return {
        "timestamp": record.timestamp,
        "level": record.level,
        "source": record.name,
        "message": record.message,
        "rank": record.rank,
    }


def parse_log_line(line):
    """The LogRecord of a line that has a time or a level of its own; None
    for any other."""
    text = line.rstrip()
    if " - " in text and text[:1].isdigit():
        # (an empty message leaves the dash before it at the end)
        record = _between_dashes(f"{text} " if text.endswith(" -") else text)
        if record is not None:
            return record
    timed = _TIMED.match(text)
    if timed is None:
        found = _BRACKETED.match(text) or _COLON.match(text)
        return LogRecord(found[1], "", found[2], "") if found else None

    time, date, rest = timed.groups()
    found = _TABBED.match(rest) or _NAMED.match(rest)
    if found:
        return LogRecord(found[1], found[2].strip(), found[3] or "", time)
    found = _BRACKETED.match(rest) or _PLAIN.match(rest) or _COLON.match(rest)
    if found:
        return LogRecord(found[1], "", found[2], time)
    # (without a date, "12:30:45.6 +45:10:20" may as well be a place in the sky)
    return LogRecord("", "", rest, time) if date else None


def _between_dashes(text):
    """The LogRecord of "TIME - LEVEL - NAME - MESSAGE", of the same with the
    name first or without one; None for a line without a level there."""
    parts = text.split(" - ", 3)
    if len(parts) > 2 and rank_of(parts[1]) is not None:
        # (a name has no blanks: what has some is a message with a dash in it)
        named = len(parts) == 4 and " " not in parts[2]
        name, message = parts[2:] if named else ("", " - ".join(parts[2:]))
        return LogRecord(parts[1].strip(), name, message.rstrip(), parts[0])
    if len(parts) == 4 and rank_of(parts[2]) is not None:
        return LogRecord(parts[2].strip(), parts[1], parts[3].rstrip(), parts[0])
    return None


class LogLines:
    """Turns the lines of one log into LogRecords. They are to come in their
    order: what a line belongs to depends on those before it."""

    def __init__(self):
        self._rank = INFO  # of the entry that a further line belongs to
        self._traceback = False  # inside one, until the line naming the exception

    def records(self, raw):
        """The LogRecords of ``raw``, the bytes up to a line feed: one, but
        for what a carriage return ends, which can be entries too. Of a line
        written over and over (a progress) only the last state is kept."""
        # A log can start with a byte order mark and, if it was emptied while
        # its program went on writing, with a hole: zeros
        text = raw.decode("utf-8", "replace").lstrip("\0\ufeff").rstrip("\r\n")
        if "\x1b" in text:
            text = _ESCAPES.sub("", text)
        if "\r" not in text:
            return [self._placed(parse_log_line(text), text)]
        found, state = [], None
        for part in text.split("\r"):
            record = parse_log_line(part)
            if record is None:
                state = part if part.strip() else state
                continue
            if state is not None:
                found.append(self._placed(None, state))
                state = None
            found.append(self._placed(record, part))
        if state is not None:
            found.append(self._placed(None, state))
        return found

    def begun(self, raw):
        """The LogRecords of ``raw``, a line without its end: it may still be
        written, so what follows is to be read as if it had not come yet."""
        return copy(self).records(raw)

    def _placed(self, record, text):
        """``record`` (None for a further line, ``text``) with its rank."""
        if record is not None and record.level:
            self._rank, self._traceback = record.rank, False
            return record
        if record is None:
            record = LogRecord("", "", text.rstrip(), "")
        if record.message.startswith(TRACEBACK):
            self._traceback = True
            if self._rank < WARNING:
                # Of an exception that nothing caught, or logged as less than it is
                record.level, self._rank = LEVELS[ERROR], ERROR
        elif self._traceback:
            # Its code is indented; the line after that names the exception
            self._traceback = record.message[:1] in ("", " ", "\t")
        elif record.timestamp:
            self._rank = INFO  # (an entry of its own, which doesn't say its level)
        record.rank = self._rank
        return record
