"""
What a pane's composite (core/composite.py) has from Helioviewer: the images of
an instrument nearest in time to that of the pane.

An image that is from there has its name there for a ``source``, and no file
until it has come. It is fetched when the user asks for it, on a thread, and
the window can be used meanwhile: its row on the page Images says that it is
on its way, or why it did not come. What comes when the composite has gone, or
has no place for it any more, is dropped.
"""

import logging
import threading
from datetime import timedelta
from types import SimpleNamespace

from PyQt5.QtCore import QObject, Qt, pyqtSignal

from ..processing.companions import NEAR
from ..processing.composite_words import offset_text, source_name
from ..ui.activity import begin_activity
from ..ui.busy import is_busy
from ..utils.reasons import because, clause
from .playback import hands_off

logger = logging.getLogger(__name__)

MOST_APART = timedelta(days=1)  # an image further away in time is not taken
AGAIN_MS = 200  # an image that has come waits so long at a time until the window is free for it


class NoneNear(Exception):
    """Helioviewer has no image within MOST_APART."""


class _Stopped(Exception):
    """Nobody waits for the image any more."""


def nearest_image(name, when, stopped=lambda: False):
    """The file of the image nearest ``when`` (UTC, naive) of the instrument
    ``name`` of Helioviewer, fetched from there unless it was before. Without a
    network it is one that was fetched before, if that is near. Raises what its
    requests do, and NoneNear, in words. ``stopped()``: nobody waits for it any
    more."""
    from .. import helioviewer_api as hv
    from ..helioviewer_catalog import KNOWN_SOURCES, named

    def check():
        if stopped():
            raise _Stopped()

    source = named(KNOWN_SOURCES, name).source_id
    try:
        found = hv.closest(source, when)
        check()
        if found.date is None:
            raise hv.HelioviewerError("Helioviewer does not say when its image was taken")
        if abs(found.date - when) > MOST_APART:
            raise NoneNear(_none_near(when, found.date))
        frame = SimpleNamespace(index=0, source_id=source, observed=found.date, image_id=found.id)
        return str(hv.fits_for(frame, name, check=check))
    except Exception as e:
        kept = _kept(name, when) if hv.no_way_there(e) else None
        if kept is None:
            raise
        logger.info("Helioviewer cannot be reached (%s): %s was fetched before", e, kept)
        return kept


def _none_near(when, nearest):
    away = offset_text((nearest - when).total_seconds())
    way = "later" if nearest > when else "earlier"
    return (
        f"Helioviewer has no image of it within a day of {when:%H:%M:%S}. "
        f"The nearest is {away[1:]} {way}: another instrument may have one"
    )


def _kept(name, when):
    """The file of the image of the instrument nearest ``when`` that was fetched
    before, None if there is none NEAR to it."""
    from .. import helioviewer_api as hv
    from ..processing.image_meta import observation_time

    folder = hv.fits_folder()
    timed = [(observation_time(None, str(path)), str(path)) for path in folder.glob(f"{hv.safe_name(name)}_*.fits")]
    away = [(abs((time - when).total_seconds()), path) for time, path in timed if time is not None]
    seconds, path = min(away, default=(NEAR + 1, None))
    return path if seconds <= NEAR else None


class _Fetch(QObject):
    """The image of ``source`` nearest ``when``, fetched on a thread while its
    pane goes on: ``ended(self)`` on the window's thread, with ``picture`` (a
    composite.Picture) or the ``trouble``: (in two words, the whole of it)."""

    ended = pyqtSignal(object)
    _running: set = set()  # kept from the garbage collector until they end

    def __init__(self, source, when):
        super().__init__()
        self.source, self.when = source, when
        self.picture, self.trouble, self.activity = None, ("", ""), None
        self._stop = threading.Event()

    def start(self):
        _Fetch._running.add(self)
        self.ended.connect(_Fetch._running.discard)
        threading.Thread(target=self._run, name="fetch-picture", daemon=True).start()

    def stop(self):
        self._stop.set()
        self.activity.finish()

    def _run(self):
        from ..processing.composite import pictures_of

        try:
            path = nearest_image(self.source, self.when, self._stop.is_set)
            self.picture = pictures_of([path])[0]._replace(source=self.source)
        except _Stopped:
            pass
        except Exception as e:
            logger.info("No image of %s: %r", self.source, e)
            self.trouble = _in_words(e)
        self.ended.emit(self)


def _in_words(error):
    """(in two words, the whole of it) of why an image did not come."""
    from .. import helioviewer_api as hv

    if isinstance(error, NoneNear):
        return "none that day", f"{error}."
    return "no answer" if hv.not_the_image(error) else "not fetched", hv.explained(error)


def _stop_words(source):
    """What is said once the image of ``source`` is not waited for any longer."""
    return f"Stopped: {source_name(source)} was not fetched"


class CompositePicturesMixin:
    """The images of a pane's composite that are from Helioviewer.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``call_later``, ``composite``, ``_composite_drawing``, ``page``,
    ``remove_layer``, ``set_composite``, ``show_layers``, ``show_status_message``,
    ``shown_composite``, ``_time_of_image``
    """

    _fetching: dict = {}  # source -> the _Fetch that brings its image
    _not_fetched: dict = {}  # source -> its trouble

    def fetch_images(self):
        """Have what the composite is still without fetched, as the user has
        asked for it."""
        for image in (*self.composite.layers, *self.composite.pictures):
            if image.source and not image.path and image.source not in self._fetching:
                self.fetch_image(image.source)

    def fetch_image(self, source):
        """Have the image of the instrument ``source`` that is nearest in time
        now fetched for the composite, which has another one or none yet."""
        self.stop_fetching(source)
        fetch = _Fetch(source, self._time_of_image())
        fetch.activity = begin_activity(
            f"Fetching {source_name(source)} from Helioviewer…", self, blocking=False, stop=lambda: self._give_up(source)
        )
        fetch.ended.connect(self._fetched, Qt.QueuedConnection)
        self._fetching = {**self._fetching, source: fetch}
        fetch.start()
        self.show_layers()

    def stop_fetching(self, source):
        """The image of ``source`` is wanted no more."""
        fetch = self._fetching.get(source)
        if fetch is not None:
            fetch.stop()
        self._fetching = {name: other for name, other in self._fetching.items() if name != source}
        self._not_fetched = {name: trouble for name, trouble in self._not_fetched.items() if name != source}

    def _give_up(self, source):
        """The Stop of its pill was pressed."""
        images = (*self.composite.layers, *self.composite.pictures) if self.composite is not None else ()
        row = next((number for number, image in enumerate(images) if image.source == source), None)
        if row is None:
            self.stop_fetching(source)
            self.show_status_message(_stop_words(source))
        else:
            self.leave_image(row)

    def leave_image(self, number):
        """The image of a row is not waited for any longer: one that has none before it
        leaves the composite, and the notice with its Undo says so."""
        image = (*self.composite.layers, *self.composite.pictures)[number]
        self.stop_fetching(image.source)
        if image.path:
            self.show_layers()
            self.show_status_message(_stop_words(image.source))
        else:
            self.remove_layer(number, _stop_words(image.source))

    def _end_fetching(self):
        """No image is wanted any more."""
        for source in list(self._fetching):
            self.stop_fetching(source)
        self._not_fetched = {}

    def _fetched(self, fetch):
        """An image has come, or will not: its composite has it from now on, if
        that is still there."""
        if self._fetching.get(fetch.source) is not fetch:
            return
        if is_busy() or not hands_off() or self.page.player.playing:
            self.call_later(AGAIN_MS, lambda: self._fetched(fetch))
            return
        name = source_name(fetch.source)
        self.stop_fetching(fetch.source)
        if fetch.picture is None:
            self._not_fetched = {**self._not_fetched, fetch.source: fetch.trouble}
            self.show_layers()
            self.show_status_message(because(f"{name} could not be fetched", clause(fetch.trouble[1])))
            return
        composite = _with_picture(self.composite, fetch.picture)
        if self.shown_composite() is None:  # (it is made with it once it is to be seen)
            self.composite, self._composite_drawing = composite, None
        elif self.set_composite(composite):
            self.show_status_message(f"{name} has come from Helioviewer")

    def fetching_words(self, image):
        """(what the row of an ``image`` from Helioviewer says instead of its
        time, that in a sentence, what can be done about it, "" while it is on
        its way), None where it says what that of any other does."""
        source = image.source
        if source in self._fetching:
            when = f"{self._fetching[source].when:%H:%M:%S}"
            return "fetching…", f"The {source_name(source)} image nearest {when} is on its way from Helioviewer", ""
        if not source or image.path:
            return None
        if source in self._not_fetched:
            return *self._not_fetched[source], "Try again"
        return "not fetched", "Its image is not on this computer", "Fetch it from Helioviewer"


def _with_picture(composite, picture):
    """The ``composite`` with the ``picture`` that has come in its place."""
    from ..processing.composite import in_order

    return composite._replace(
        layers=tuple(
            layer._replace(path=picture.path) if layer.source == picture.source else layer
            for layer in composite.layers
        ),
        pictures=in_order(
            picture._replace(shown=there.shown) if there.source == picture.source else there
            for there in composite.pictures
        ),
    )
