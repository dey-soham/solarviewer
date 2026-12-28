"""
Playing a composite, and stepping through a series with one: where the pictures
come from that the player (core/playback.py) shows in a pane which has a
composite on screen.

They are made in worker processes as those of single images are, by what the
pane draws a composite with (processing/composite_pictures.py). While they pass
to be compared by eye, in a movie or under the timeline's mark, every image of
the composite keeps the range it was drawn in; once they rest the pane has the
image as after any step, each in its own.

Which images belong to a step is known from the headers that were read when the
composite was made, without a look at the disk. What they do not say (files that
came since, the picture of the Sun nearest in time) is found out on a thread.
"""

import logging
import os
import threading
import time
from typing import NamedTuple, Optional

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal

from ..processing.companions import HERE, files_of, look, own_image
from ..processing.composite_pictures import composite_picture
from .playback import FolderPictures

logger = logging.getLogger(__name__)

TELL_S = 0.1  # what a thread finds is told of after this long, the first at once


class Held(NamedTuple):
    """What the pictures of a composite keep from one to the next."""

    display: Optional[tuple] = None  # of the pane's own image, where that is seen: a _shown_display
    # Of the images of the composite, in a movie: Composite.held, or () where each has its own
    ranges: Optional[tuple] = None


class CompositePictures(FolderPictures):
    """Where the next picture of a pane comes from while it shows a composite."""

    def __init__(self, pane):
        self._of = self._around = self._search = None
        self._files = {}  # step -> those of the composite's images there, as Composite.with_files takes them
        self._asked = {}  # the steps they are looked for of, the one asked for first at the front
        super().__init__(pane)

    def renew(self):
        super().renew()
        self._jobs = {}  # (step, held) -> what makes its picture
        pane, drawing = self._pane, self._pane.shown_composite()
        if drawing is None:
            return  # (it is being made for another image: this is asked again once that is drawn)
        composite, around, facts = pane.composite, pane.composite_around, drawing.facts
        # What the files known are of, whichever images are shown now
        layers = [(layer.frequency, layer.offset, layer.stokes, layer.like) for layer in composite.layers]
        names = [drawn.name for drawn in facts.layers + facts.pictures]
        # (and where those are that are the nearest of their kind: a nearer one may have come)
        nearest = (composite.layers if composite.kind == "channels" else ()) + composite.pictures
        folders = [os.path.dirname(image.path) for image in nearest]
        of = around and around.series, composite.kind, layers, names, folders, HERE.changes(folders)
        if of != self._of:
            self.leave()
            self._of, self._around = of, around

    def leave(self):
        if self._search is not None:
            self._search.stop()
        self._search, self._files, self._asked = None, {}, {}

    # --- what is kept from one image to the next
    def kept(self, going, step=None):
        if going:
            self.renew()  # (for what came to the folders since it was drawn)
        display, drawing = super().kept(going, step), self._pane.shown_composite()
        ranges = (drawing.ranges if self._pane.range_locked else ()) if going and drawing is not None else None
        return Held(display, ranges) if display or ranges is not None else None

    def at_rest(self, held):
        return Held(held.display) if held and held.display else None

    def rest(self):
        self._pane.hold_composite(None)

    def shows(self, step, held):
        return held is not None and super().shows(step, held.display) and held.ranges == self._pane.composite_ranges

    def kept_after(self, held):
        return held and held._replace(display=super().kept_after(held.display))

    # --- the pictures
    def job(self, step, held=None):
        if (step, held) not in self._jobs:
            if self._pane.shown_composite() is None:
                return None  # (it is made for the image that is converted just now)
            files = self._files_at(step)
            if files is None:
                return None
            display, ranges = held or Held()
            _module, _name, *how = super().job(step, display)
            composite = self._pane.composite.with_files(files)._replace(held=ranges)
            own = None if isinstance(step, int) else own_image(self._pane.composite, self._pane.composite_files()[1])
            dress = self._pane.composite_dress(moves=ranges is not None)
            self._jobs[step, held] = composite_picture.__module__, composite_picture.__name__, *how, composite, dress, own
        return self._jobs[step, held]

    def stands(self, step, picture, held=None):
        if self._pane.painted_composite() is None:
            return super().stands(step, picture, held and held.display)
        if (step, held) not in self._stand:
            self._stand[step, held] = self._pane.curtain.fits(picture)
        return self._stand[step, held]

    def passing(self, step, picture, held=None):
        passing = super().passing(step, picture, held and held.display)
        title = self._pane.composite_title(passing.full_title, passing.time, picture)
        return passing._replace(title=title, full_title=title, held=held)

    def go_over(self, step, held=None):
        pane, (display, ranges) = self._pane, held or Held()
        if super().shows(step, display):
            pane.hold_composite(ranges)  # (nothing but its ranges are others)
            return True
        before, pane.composite_ranges = pane.composite_ranges, ranges
        if super().go_over(step, display):
            return True
        pane.composite_ranges = before
        return False

    # --- the files of a step
    def _files_at(self, step):
        """Those of the composite's images at ``step``; None while they are not
        known, and looked for."""
        composite = self._pane.composite
        if isinstance(step, int):  # (another plane of the cubes there are)
            return [image.path for image in composite.layers + composite.pictures]
        if step not in self._files:
            others = composite.kind == "channels" or composite.pictures or any(layer.like for layer in composite.layers)
            around = self._around.beside(step) if self._around is not None and not others else None
            if around is None:
                self._look_for(step)
                return None
            self._files[step] = around.files_for(composite.layers)
        return self._files[step]

    def _look_for(self, step):
        self._asked.setdefault(step)
        if self._search is None:
            self._search = _Search()
            self._search.found.connect(self._take, Qt.QueuedConnection)
            # (with the others that are asked for in this moment)
            QTimer.singleShot(0, self._search_now)

    def _search_now(self):
        pane = self._pane
        if self._search is not None and self._asked and pane.composite is not None:  # (closed in this moment)
            self._search.start(pane.composite, list(self._asked), self._around, pane.composite_files()[0], pane.composite_folder)

    def _take(self, search, files, around):
        """The ``search`` has found the ``files`` of some steps, and ``around``
        them what there is by now; None: that was all."""
        if search is not self._search:
            return  # (it is of a composite that is no more)
        if around is None:
            self._search = None
        else:
            self._around = around
            self._files.update(files)
            self._asked = {step: None for step in self._asked if step not in files}
        self._pane.page.player.ask_again(self._pane)


class _Search(QObject):
    """Finds the files of a composite at other steps, on a thread."""

    found = pyqtSignal(object, object, object)  # (this, step -> files, the companions.Around of the last of them)
    _running: set = set()  # kept from the garbage collector until they end

    def __init__(self):
        super().__init__()
        self._stop = threading.Event()

    def start(self, composite, steps, around, files, folder):
        """``around`` is what is known (a companions.Around), or None: then the
        images are looked for among the ``files``, in the ``folder`` or beside
        the image."""
        _Search._running.add(self)
        run = lambda: self._run(composite, steps, around, files, folder)
        threading.Thread(target=run, name="look-around", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _run(self, composite, steps, around, files, folder):
        found, told, stop = {}, 0.0, self._stop.is_set
        try:
            for step in steps:
                try:
                    around = look(step, files, folder, stop) if around is None else around.at(step, stop)
                    if around is None:
                        return
                    found[step] = files_of(composite, around, cancelled=stop)
                except Exception:
                    logger.exception(f"What belongs with {step} could not be looked for")
                    found[step] = [None] * len(composite.layers + composite.pictures)
                if time.monotonic() - told > TELL_S:
                    self.found.emit(self, found, around)
                    found, told = {}, time.monotonic()
            if found:
                self.found.emit(self, found, around)
        finally:
            self.found.emit(self, {}, None)
            _Search._running.discard(self)
