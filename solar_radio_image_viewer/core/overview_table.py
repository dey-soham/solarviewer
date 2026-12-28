"""
The images of a folder, and of those of the other frequencies beside it, by
frequency and time: the table of the page "All images" (core/overview.py).

Which images there are, and which are of one time, processing/companions.py
says. ``by_names`` asks it by what the names of the files say, as a rule all of
it, at once; ``by_headers`` by what is in them, which for ten thousand takes half
a minute. No Qt here: call them on a thread.
"""

import math
import os
from typing import NamedTuple

from ..processing.companions import NAMED, Here, look, name_frequency
from ..processing.image_meta import observation_time
from ..processing.series_frames import Frame
from ..ui.timeline import EPOCH


class Table(NamedTuple):
    """The images by frequency and time."""

    paths: list  # [row][column], "" where there is none
    frequencies: list  # of the rows in Hz, the highest first
    seconds: list  # of the columns, since EPOCH; None where no time is known
    facts: dict  # path -> its (seconds, frequency)
    around: object  # the companions.Around with what is known of them, and of those that are left out


class _Headers(Here):
    """The files of this computer, the headers of all of which are read,
    however many there are."""

    most = math.inf


class _Names(_Headers):
    """The same by their names, which say nothing of some."""

    def __init__(self, late):
        self._late = late  # how much later than in the header a time is in the name, a timedelta

    def frames(self, paths, cancelled=None):
        return [self._frame(path) for path in paths]

    def _frame(self, path):
        when, mhz = observation_time(None, path), name_frequency(path) or name_frequency(os.path.dirname(path))
        return Frame(path, when and when - self._late, mhz and mhz * 1e6)


def by_names(path, files, seen, cancelled):
    """What :func:`by_headers` gives, from the names: once ``cancelled()``, or where
    these do not say when each was taken and at what frequency, None. The image
    ``path`` is on screen, and was taken at the time ``seen``: so far are the
    names of all from the times in the headers."""
    named = observation_time(None, path)
    if None in (named, seen) or abs((named - seen).total_seconds()) > NAMED:  # (it is of something else)
        return None
    found = _table(path, files, _Names(named - seen), cancelled)
    table = found and found[0]
    return found if table is not None and all(None not in known for known in table.facts.values()) else None


def by_headers(path, files, cancelled):
    """(the :class:`Table` of the images around ``path``, why there is none),
    those of its own folder being ``files``, the pane's file list; None once
    ``cancelled()``."""
    return _table(path, files, _Headers(), cancelled)


def _table(path, files, there, cancelled):
    # (it is gone since it was opened, or on screen till one of the folder of these files is)
    if files and not (os.path.exists(path) and _folder(path) == _folder(files[0])):
        path = files[0]
    around = look(path, there, cancelled=cancelled)
    if around is None:
        return None
    series, frames = around.series, around.series.frames
    if len(series.frequencies) < 2:
        return None, around.why_alone()
    listed = {os.path.abspath(file): file for file in files}
    folder = _folder(path)
    # (as the pane has them; "" for what its filter leaves out)
    names = [
        listed.get(frame.path, "" if os.path.dirname(frame.path) == folder else frame.path) for frame in frames
    ]
    times = around.by_time()
    if not all(names):  # what is filtered are the times of its own images
        times = [(index, found) for index, found in times if any(frames[i].path in listed for i in found)]
    rows = {frequency: [""] * len(times) for frequency in reversed(series.frequencies)}
    for column, (_index, found) in enumerate(times):
        for i in found:
            rows[series.frequency_of(i)][column] = names[i]
    rows = {frequency: row for frequency, row in rows.items() if any(row)}
    if len(rows) < 2:
        return None, "The file filter leaves the images of one frequency"

    def seconds(index):
        return None if frames[index].time is None else (frames[index].time - EPOCH).total_seconds()

    facts = {name: (seconds(i), series.frequency_of(i)) for i, name in enumerate(names) if name}
    return Table(list(rows.values()), list(rows), [seconds(index) for index, _found in times], facts, around), ""


def _folder(path):
    return os.path.dirname(os.path.abspath(path))
