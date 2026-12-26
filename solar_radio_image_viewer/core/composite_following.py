"""
The composite of a pane whose folder is followed (core/timeline.py): an image
that belongs to it and is written while it is on screen joins it, and the one
of a new time is shown once its images are there.

Its images may be in other folders than the pane's own, one for each frequency:
those are watched too. What came is found out, and read, on a thread, so that
the window has only to draw it.
"""

import logging
import os
import threading
import time
from statistics import median
from typing import NamedTuple, Optional

from PyQt5 import sip
from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal

from ..processing.companions import HERE, files_of, look, of_channels
from ..processing.fits_io import still_being_written
from ..processing.image_meta import file_signature
from ..ui.busy import is_busy
from .folder_watch import FolderWatch
from .playback import hands_off

logger = logging.getLogger(__name__)

SOON_MS = 300  # after a drawing, and again while the user is in the middle of something
WRITTEN_MS = 1000  # what is still being written, or waited for, is looked at again after this long
WAIT_S = 10  # the other images of a new time are waited for this long, and longer while such keep coming
SAID_S = 2  # ... which the status bar says after this long
MOST_NEWER = 50  # of so many of the last new times it is found out whether their images are there


class Came(NamedTuple):
    """What there is by now for a composite, and for the times after its own."""

    around: object  # the companions.Around of its image
    composite: Optional[object] = None  # it with what has come, None if nothing has
    joined: tuple = ()  # the numbers in that of the images it was without
    next: Optional[str] = None  # the image that is to be shown after its own, None for none yet
    lacks: tuple = ()  # the numbers of those of its images that the last of the newer ones is still without
    growing: bool = False  # something is still being written


def what_came(composite, read, path, around, folder, newer, cancelled=None):
    """The :class:`Came` of the ``composite`` that is on screen with the image
    ``path``. ``read``: its images as they were read (read_images); ``around``:
    the companions.Around it was made from, None if its images are to be looked
    for, in ``folder`` or beside it; ``newer``: the images that are to be shown
    after that one. It waits for the disk: call it on a thread. None once
    ``cancelled()``."""
    from ..processing.composite_choices import with_frequencies
    from ..processing.composite_images import read_images

    around = look(path, HERE, folder, cancelled) if around is None else around.at(path, cancelled)
    if around is None:
        return None
    drawn, growing, files = {}, False, []  # (drawn: file -> its signature as it was read)
    nearest = files_of(composite, around, cancelled=cancelled)
    for image, before, found in zip((*composite.layers, *composite.pictures), read, nearest):
        # (what is there stays: the user may have chosen another than the nearest)
        file = image.path or found or ""
        if not isinstance(before, str):
            drawn[file] = before.key[0]
        if file and drawn.get(file) != file_signature(file) and still_being_written(file):
            file, growing = image.path, True
        files.append(file)
    now = composite.with_files(files)
    if composite.every and not of_channels(composite.layers):
        there = set(around.files_for(composite.layers))
        new = [one for one in around.spectrum() if one.path not in there]
        whole = [one for one in new if not still_being_written(one.path)]
        now, growing = with_frequencies(now, whole), growing or len(whole) < len(new)

    came, images = Came(around), (*now.layers, *now.pictures)
    if any(image.path and drawn.get(image.path) != file_signature(image.path) for image in images):
        # (they are kept: the window then has them at once)
        now_read = read_images(now, cancelled)
        if now_read is None:
            return None
        other = [n for n, one in enumerate(now_read) if not isinstance(one, str) and drawn.get(images[n].path) != one.key[0]]
        if other:
            joined = tuple(n for n in other if images[n].path not in drawn)
            came = came._replace(composite=now, joined=joined)

    # The images it has now are waited for at the next time, not one it is without already
    wanted = {} if composite.kind == "channels" else {
        n: layer for n, (layer, before) in enumerate(zip(composite.layers, read))
        if layer.shown and not layer.like and not isinstance(before, str)
    }
    return _after(came, wanted, newer, cancelled)._replace(growing=growing)


def _after(came, wanted, newer, cancelled):
    """``came`` with which of the images ``newer`` is next: the last one that
    has beside it an image for each of the layers ``wanted`` (by their numbers),
    but for those that come no more."""
    for path in reversed(newer):
        there = came.around.at(path, cancelled)
        if there is None:
            break
        files = there.files_for(wanted.values())
        lacks = [n for n, file in zip(wanted, files) if not file or still_being_written(file)]
        if _age(path) > WAIT_S:
            lacks = [n for n in lacks if _keep_coming(there.series, wanted[n].frequency)]
        if not lacks:
            return came._replace(next=path)
        if path == newer[-1]:
            came = came._replace(lacks=tuple(lacks))
    return came


def _age(path):
    """How long ago (seconds) the file came into its folder. (Not when it was
    written: a copy says when the original was.)"""
    try:
        return abs(time.time() - os.stat(path).st_ctime)  # (of a clock that is ahead: long ago)
    except OSError:
        return float("inf")


def _keep_coming(series, frequency):
    """Whether images at ``frequency`` are still being written: the last one
    came no longer ago than twice the time there was between the last ones."""
    ages = [_age(series.frames[index].path) for index in series.times(frequency)[-4:]]
    usual = median(abs(a - b) for a, b in zip(ages, ages[1:])) if len(ages) > 1 else 0
    return bool(ages) and ages[-1] < max(WAIT_S, 2 * usual)


class _Look(NamedTuple):
    """What is looked at on a thread."""

    composite: object
    path: str
    newer: tuple


class CompositeFollowing(QObject):
    """Has the composite of a ``pane`` keep up with the folders of its images,
    while its ``timeline`` follows that of the pane's own."""

    _looked = pyqtSignal(object, object, object)  # (the _Look, the changes of its folders, a Came or None), from a thread

    def __init__(self, timeline, pane):
        super().__init__(timeline)
        self._timeline, self._pane = timeline, pane
        self._watch = FolderWatch(self)
        self._watch.changed.connect(self._look)
        self._soon = QTimer(self, singleShot=True)
        self._soon.timeout.connect(self._look)
        self._looked.connect(self._take, Qt.QueuedConnection)
        self._going = self._stop = None  # the _Look that goes on, and an Event that ends it
        self._again = False  # something changed meanwhile
        self._seen = None  # what the last was of, where nothing is left to be seen until a folder changes
        self._next = None  # the image to be shown after the one on screen
        self._waits = None, 0.0  # (the image on screen while a newer one lacks some of its composite, since when)

    def renew(self):
        """The pane was drawn anew, or its folder is followed from now on, or
        no more."""
        if self._follows():
            self._soon.start(SOON_MS)
        else:
            self.close()

    def close(self):
        """Nothing is watched any more."""
        self._watch.stop()
        self._soon.stop()
        if self._stop is not None:
            self._stop.set()
        self._going = self._stop = self._seen = self._next = None

    def _follows(self):
        return self._timeline.following and self._pane.shown_composite() is not None

    def newest(self, newer):
        """Which of the images ``newer`` than that on screen is to be shown now:
        the last one or, of a composite, the last whose images are there. None
        while it waits for them: it then says when they are
        (timeline.show_newest)."""
        if not self._follows():
            return newer[-1]
        if self._next in newer:
            return self._next
        self._look()
        return None

    def _goes_over(self):
        """Whether the picture of an image passes that is the pane's own next."""
        return self._pane.passing is not None and not self._pane.page.player.playing

    def _look(self):
        """Find out what has come."""
        pane = self._pane
        if not self._follows():
            return
        if self._going is not None:
            self._again = True
            return
        if is_busy() or not hands_off() or pane.overview_open() or self._goes_over():
            self._soon.start(SOON_MS)
            return
        newer = tuple(self._timeline.newer()[-MOST_NEWER:])
        asked = self._going = _Look(pane.composite, pane.composite_files()[1], newer)
        stop = self._stop = threading.Event()
        folders, seen, read = self._watch.folders, self._seen, pane.composite_images
        around, folder = pane.composite_around, pane.composite_folder

        def run():
            changes, came = HERE.changes(folders), None
            try:
                if (asked, changes) != seen:
                    came = what_came(asked.composite, read, asked.path, around, folder, asked.newer, stop.is_set)
            except Exception:
                logger.exception("What has come for a composite could not be looked at")
                came = Came(around, next=asked.newer[-1] if asked.newer else None)
            if not sip.isdeleted(self):
                self._looked.emit(asked, changes, came)

        threading.Thread(target=run, name="follow-composite", daemon=True).start()

    def _take(self, asked, changes, came):
        if asked is not self._going:
            return
        self._going, again, self._again = None, self._again, False
        pane, player = self._pane, self._pane.page.player
        if came is None and not again:
            return
        if came is None or asked[:2] != (pane.composite, pane.composite_files()[1]) or is_busy() or not hands_off():
            self._soon.start(SOON_MS)
            return
        if came.around is not None:
            before, pane.composite_around = pane.composite_around, came.around
            if before is None or before.series is not came.around.series:
                player.steps_changed(pane)  # (the pictures of its other images are made of what is there)
            self._watch_folders()
        self._next = came.next
        if again or came.growing or came.lacks:
            self._soon.start(SOON_MS if again else WRITTEN_MS)
        elif came.composite is None:
            self._seen = asked, changes
        if came.next is not None:
            self._timeline.show_newest()
        elif player.playing or self._goes_over():
            pass  # (the pane is drawn anew when that ends, and this found again)
        elif came.composite is not None:
            if pane.set_composite(came.composite, came.around, anew=True):
                self._say_joined(came.joined)
        elif came.lacks:
            self._say_waiting(asked, came)

    def _watch_folders(self):
        """The folders where an image may come that belongs to the composite."""
        pane = self._pane
        others = [os.path.dirname(layer.like) for layer in pane.composite.layers if layer.like]
        folders = tuple(dict.fromkeys([*pane.composite_around.watched, *others]))
        if folders != self._watch.folders:
            self._watch.watch(*folders)

    def _say_joined(self, numbers):
        """Images with these ``numbers`` are in the composite from now on."""
        if numbers:
            what = f"{len(numbers)} images have" if len(numbers) > 1 else f"{self._pane.layer_name(numbers[0])} has"
            self._pane.show_status_message(f"{what} joined the composite")

    def _say_waiting(self, asked, came):
        """The last of the newer images is not shown yet, and why."""
        now, (path, since) = time.monotonic(), self._waits
        if path != asked.path:
            self._waits = asked.path, now
        elif now - since > SAID_S:
            self._waits = asked.path, float("inf")  # (once is enough)
            series, numbers = came.around.series, came.lacks
            when = series.frames[series.index_of(asked.newer[-1])].time
            what = f"{len(numbers)} more of its images are" if len(numbers) > 1 else f"{self._pane.layer_name(numbers[0])} is"
            self._pane.show_status_message(f"{when:%H:%M:%S} is shown once {what} there")
