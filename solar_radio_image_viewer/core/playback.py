"""
Playing a series of images on the canvas, and stepping through it at once.

A pane loads and draws an image whole in a fraction of a second. Where images
come faster than that (a series played, a key held, the timeline dragged
along), finished pictures of them, made ahead by worker processes
(processing/pictures.py), pass over its canvas (core/curtain.py), and once
they rest the pane goes over to the one on screen, by an ordinary step. So a
pane has one image at any time, whole, if not always the one on screen:
whatever wants to work on the image brings the two together first
(``Player.settle``; ``Player.eventFilter`` for what the user does).

``Player``, one for a page of panes, knows which images come next, when, and
in which panes. Where the pictures come from it leaves to a source, one for
each pane: see ``FolderPictures``, whose methods are all it asks for, and
core/composite_playback.py for a pane that shows a composite.
"""

import ctypes
import logging
import math
import os
import sys
import time
from collections import OrderedDict
from concurrent.futures import CancelledError
from concurrent.futures.process import BrokenProcessPool
from itertools import chain, islice, takewhile, zip_longest
from typing import NamedTuple, Optional

from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from PyQt5.QtCore import QCoreApplication, QEvent, QObject, QSettings, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLineEdit,
    QScrollBar,
    QWidget,
)

from ..processing.differences import saved_difference
from ..processing.fits_io import IMAGE
from ..processing.pictures import Look, Picture, Reading, image_picture, pixel_box
from ..processing.series_frames import why
from ..processing.series_pool import WORKERS, series_pool
from ..ui.activity import begin_activity
from ..ui.busy import is_busy
from ..ui.errors import SERIES_NEEDED
from ..ui.looks import DIFFERENCE_RANGE, usual_look
from ..ui.qt_exit import before_qt_exit
from ..utils.saved_settings import saved
from .presets import detect_instrument, get_preset, resolve_cmap

logger = logging.getLogger(__name__)

SPEEDS = (2, 5, 10, 15, 25)  # images a second
GOES = ("loop", "back", "once")  # at the end: from the start again, back and forth, or it stops
PLANES = "plane"  # what a step goes through that is none through the files (Player.step)
SPEED, GOING = ("timeline/fps", 10), ("timeline/goes", "loop")  # the settings, and their first values
ONE_RANGE = "timeline/one_range", True

# The pictures kept, in bytes: while images play, and once they have rested
MEMORY, MEMORY_AT_REST = 256 << 20, 64 << 20
RESTED_MS = 30_000
AT_ONCE = WORKERS + 2  # the pictures being made at a time: enough that no process waits for one
COMING_MS = 2000  # a file still being written is looked at again after this long

SECONDS_AHEAD = 2  # of a movie, read before they are shown
STEPS_AHEAD = 12  # and of the images a held key comes to
# The images ahead that are made ready while the pane rests: with the one
# behind, as many as there are processes. Each has made its first picture then,
# which takes it a second or two, and a movie begins at once
READY = max(3, WORKERS - 1)
REST_MS = 250  # after the last quick step the pane goes over to the image
# So long after the last of the images gone to (s), or the pointer on the
# timeline, the next one is still made ready: who works on one image pays nothing
GOING_S = 120
BRIEF_S = 0.5  # steps that go on for longer: the numbers of the pane's own image are put away
CALM_MS = 300  # after the last change of the look, or of the view, a movie goes on
PAUSE_MS = 20  # between the parts of what is prepared while a pane rests
LONG_MS = 800  # waiting for an image for longer than this is said

# What the user works, among the widgets: the rest can be pressed without effect
WORKED = (
    QAbstractButton, QAbstractItemView, QAbstractSlider, QAbstractSpinBox, QComboBox, QLineEdit,
    FigureCanvasQTAgg,
)
TURNED = (QAbstractSlider, QAbstractSpinBox, QComboBox)  # by the wheel
TYPED = (QLineEdit, QAbstractSpinBox)
WATCHED = (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.KeyPress, QEvent.Wheel)
# The property of a widget that leaves the image alone, with all it holds:
# pressed, it does not stop a movie
APART = "leavesImageAlone"


class PictureStore(QObject):
    """The pictures made in worker processes: those somebody wants, and of
    the others as many as there is room for.

    A job is what makes one, ``(module, function, *arguments)``
    (``series_pool.submit``), and the key it is kept under: asked for again
    with the same arguments, the picture is there at once."""

    made = pyqtSignal(object)  # the job whose picture is there now
    cleared = pyqtSignal()  # they were forgotten, and all that was found from them is out of date
    _ended = pyqtSignal(object, object)  # a job and its future, from a thread

    def __init__(self):
        super().__init__()
        self._pictures = OrderedDict()  # job -> its Picture, the one used last at the end
        self._bytes = 0
        self._wanted = {}  # who -> jobs, the most urgent first
        self._making = set()
        self._outdated = set()  # those of _making whose file was written again meanwhile
        self._no_room = set()  # jobs wanted whose pictures had to go for more urgent ones
        self._lost = set()  # jobs that were in the processes when one of them ended
        self._rested = QTimer(self, singleShot=True, interval=RESTED_MS)
        # The start of SolarViewer imports this module on a thread that then
        # ends: there no picture would ever arrive, and no timer go off
        app = QCoreApplication.instance()
        if app is not None:
            self.moveToThread(app.thread())
        self._ended.connect(self._take, Qt.QueuedConnection)
        self._rested.timeout.connect(self._rest)

    def want(self, who, jobs):
        """``who`` wants the pictures of ``jobs``, the most urgent first, and
        no longer what it asked for before."""
        self._wanted[who] = list(jobs)
        if not jobs:
            del self._wanted[who]
        self._no_room.clear()
        self._rested.start()
        self._send()

    def get(self, job):
        """The picture of ``job``, or None while it is not there."""
        picture = self._pictures.get(job)
        if picture is not None:
            self._pictures.move_to_end(job)
        return picture

    def forget(self, job):
        """Drop the picture of ``job``: wanted, it is made again."""
        picture = self._pictures.pop(job, None)
        if picture is not None:
            self._bytes -= _size(picture)

    def clear(self):
        """Forget them all: any file may hold another image under its name."""
        self._pictures.clear()
        self._bytes = 0
        self._outdated.update(self._making)
        self.cleared.emit()

    def forget_files(self, paths):
        """The files ``paths`` (a set) were written again under their names:
        what was made of them, by itself or with others, is made again."""
        for job in [job for job in self._pictures if _is_of(job, paths)]:
            self.forget(job)
        self._outdated.update(job for job in self._making if _is_of(job, paths))
        self._send()
        self.cleared.emit()

    def _send(self):
        """Have the most urgent ones made that are not there, those of each
        who wants some in turn."""
        for job in filter(None, chain.from_iterable(zip_longest(*self._wanted.values()))):
            if len(self._making) >= AT_ONCE:
                return
            if job in self._making or job in self._pictures or job in self._no_room:
                continue
            # (one whose process ended goes alone: it takes no other with it)
            if self._making and (job in self._lost or self._making & self._lost):
                continue
            self._making.add(job)
            try:
                future = series_pool.submit(*job)
            except Exception as e:
                logger.warning(f"No picture can be made: {e}")
                self._making.discard(job)
                self._keep(job, Picture("", error=why(e)))
                continue
            future.add_done_callback(lambda done, job=job: self._ended.emit(job, done))

    def _take(self, job, future):
        self._making.discard(job)
        if job in self._outdated:
            self._outdated.discard(job)
            self._send()
            return
        try:
            picture = future.result()
        except CancelledError:
            return  # (the application is closing)
        except BrokenProcessPool as e:
            picture = Picture("", error=why(e)) if job in self._lost else None
            self._lost.add(job)
        except Exception as e:
            picture = Picture("", error=why(e))
        if picture is not None:
            self._lost.discard(job)
            self._keep(job, picture)
            self.made.emit(job)
            if picture.coming:
                QTimer.singleShot(COMING_MS, lambda: self._look_again(job))
        self._send()

    def _look_again(self, job):
        self.forget(job)
        self._send()

    def _keep(self, job, picture):
        self._pictures[job] = picture
        self._bytes += _size(picture)
        self._make_room(MEMORY)

    def _rest(self):
        """Nobody has wanted anything for a while."""
        self._make_room(MEMORY_AT_REST)
        _give_memory_back()

    def _make_room(self, limit):
        """Drop pictures till the rest take no more than ``limit`` bytes: of
        those nobody wants the one used longest ago first, then the least
        urgent."""
        if self._bytes <= limit:
            return
        wanted = OrderedDict.fromkeys(chain.from_iterable(self._wanted.values()))
        for job in [*(job for job in self._pictures if job not in wanted), *reversed(wanted)]:
            if self._bytes <= limit:
                return
            self.forget(job)
            if job in wanted:
                self._no_room.add(job)  # (or it would be made to be dropped, again and again)


def _is_of(job, paths):
    """Whether one of the files ``paths`` is anywhere in a ``job``."""
    return any(
        _is_of(part, paths) if isinstance(part, tuple) else isinstance(part, str) and part in paths for part in job
    )


def _size(picture):
    parts = [picture.pixels]
    for more in ("lines", "marks", "key"):  # (of a composite)
        parts += getattr(picture, more, None) or ()
    return sum(part.nbytes for part in parts if hasattr(part, "nbytes")) or 1000


def _passed_over(name, picture):
    """What the status bar says of an image that cannot be shown."""
    return f"Passed over {name}: {picture.left_out}"


def _give_memory_back():
    """The system has the memory again of what was dropped, which glibc
    keeps for this process."""
    trim = getattr(ctypes.CDLL(None), "malloc_trim", None) if sys.platform.startswith("linux") else None
    if trim is not None:
        trim(0)


pictures = PictureStore()


class Passing(NamedTuple):
    """An image on the screen of a pane that keeps another."""

    step: object  # which one, as the pane's source has it
    path: str
    picture: Picture
    title: str  # as the pane's plot_title
    full_title: str  # as it stands over the plot
    time: Optional[str]  # as its observation_time
    # The display it is in (a _shown_display), None: the one it opens with
    display: Optional[tuple]
    held: object  # what the pane's source was asked to keep


class FolderPictures:
    """Where the next picture of ``pane`` comes from while it shows the images
    of a folder, or of the cube it shows.

    A player asks a source for nothing but these methods, and
    ``PlaybackMixin.picture_source`` says which source a pane has: something
    else to play (a composite) is another class with them. A step is what the
    source says it is, here the path of an image as the pane's file list has
    it, or the number of a plane of the cube. So is what is kept of one image
    for the next (``held``), here a display (a _shown_display)."""

    def __init__(self, pane):
        self._pane = pane
        self.renew()

    def leave(self):
        """The pane is closed, or shows something else: nobody asks any more."""

    def renew(self):
        """The pane was drawn anew: its pictures are for this drawing, and in
        its look."""
        self._ways = {}  # (held, whether of a plane) -> how the pictures are made
        self._against = {}  # step -> what its image is compared with, for a difference
        self._stand = {}  # (step, held) -> whether its picture stands in the drawing
        self._words = {}  # step -> its title, the whole of it, and its time

    def steps(self):
        """The steps there are to play, in their order."""
        return self._pane.timeline.steps

    def here(self):
        """The step the pane is at itself, or None."""
        if self._pane.timeline.along_planes:
            return self._pane.plane
        files, place = self._pane._file_list, self._pane._file_list_index
        return files[place] if 0 <= place < len(files) else None

    def _image(self, step):
        """(the path of the image that ``step`` is, which plane of it)."""
        pane = self._pane
        return (pane.source_path(), step) if isinstance(step, int) else (step, pane.plane)

    def name(self, step):
        """What the status bar calls it."""
        if isinstance(step, int):
            return self._pane.planes()[step].name
        return os.path.basename(step.rstrip("/"))

    def beside(self, leader, step, turn, left):
        """The step that goes with ``step`` of the source ``leader``, a pane
        that was at the frequency ``left`` before: its image nearest in time,
        or ``turn``, the next one here (PaneTimeline.beside)."""
        shows = [
            (pane.stokes_combo.currentText(), pane.difference, pane.composite_is_on()) for pane in (self._pane, leader._pane)
        ]
        return self._pane.timeline.beside(leader._pane.timeline, step, turn, left, twice=shows[0] == shows[1])

    # --- what is kept from one image to the next
    def kept(self, going, one_range=True):
        """What the next images are shown in: the display of the one shown, if
        they are to be compared by eye (``going``: in a movie, or as the
        timeline's mark is dragged along, in ``one_range``) or the user has
        locked it; None: each in the one it opens with."""
        return self._pane._shown_display() if (going and one_range) or self._pane.range_locked else None

    def at_rest(self, held):
        """What the pane goes over to an image in that was shown in ``held``,
        once nothing moves any more."""
        return held

    def rest(self):
        """Nothing moves any more, and the pane has the image on its screen."""

    def shows(self, step, held):
        """Whether the pane has the image of ``step`` itself, in ``held``, as
        its file is now."""
        return (
            held is not None and step == self.here() and held == self._pane._shown_display()
            and not self._pane.timeline.outdated
        )

    def kept_after(self, held):
        """What is kept from there on, the pane having gone over to an image
        in ``held``. (Differences follow an image that was shown itself.)"""
        pane, shown = self._pane, self._pane._shown_display()
        return shown if held and shown and pane.look_of(shown) != pane.look_of(held) else held

    # --- the pictures
    def job(self, step, held=None):
        """What makes the picture of ``step`` (for PictureStore): as the pane
        would draw it, in the display ``held`` or, with none, as the image
        opens by itself. None while it is not known yet what a difference is
        of (the headers of the images are being read)."""
        pane, (path, plane) = self._pane, self._image(step)
        way = held, isinstance(step, int)
        if way not in self._ways:
            self._ways[way] = pane.reading(), pane.look(*way), pane.curtain.place
        reading, look, place = self._ways[way]
        if pane.difference is not None:
            if step not in self._against:
                if not pane._known_beside(path):
                    return None
                self._against[step] = pane._against(path, plane, ahead=True)
            reading = reading._replace(against=self._against[step])
        reading = reading._replace(plane=plane)
        return image_picture.__module__, image_picture.__name__, path, reading, look, place

    def stands(self, step, picture, held=None):
        """Whether ``picture`` can stand in the pane's drawing; if not, the
        pane has to go over to the step to show it."""
        if (step, held) not in self._stand:
            pane = self._pane
            self._stand[step, held] = pane.curtain.fits(picture) and (
                held is not None or pane.preset_for(picture.header, self._image(step)[0]) == pane.preset_for()
            )
        return self._stand[step, held]

    def passing(self, step, picture, held=None):
        """The :class:`Passing` of a picture, with all that names it."""
        pane, path = self._pane, self._image(step)[0]
        if step not in self._words:
            title, when = pane._title_and_time(
                bool(picture.header), picture.header, picture.csys_record, os.path.basename(path.rstrip("/")),
                picture.planes, picture.plane, picture.compared,
            )
            self._words[step] = title, pane._full_title(title, pane.stokes_combo.currentText()), when
        return Passing(step, path, picture, *self._words[step], held, held)

    def go_over(self, step, held=None):
        """The pane goes over to ``step``, as in any step, in the display
        ``held`` if there is one. Whether it did."""
        pane = self._pane
        if isinstance(step, int):
            return bool(pane.show_plane(step, held))
        place = pane.place_in_list(step)
        if place < 0:
            return False
        if not pane._is_remote_mode and not os.path.exists(step):
            pane.show_status_message(f"{os.path.basename(step.rstrip('/'))} is not there any more")
            pane.refresh_file_list()  # (a step would come back to it, again and again)
            return False
        seen = pane.passing is not None and pane.passing.step == step
        return bool(pane._load_file_index(place, kind=IMAGE if seen else None, display=held))


class Player(QObject):
    """Plays the images of a page, in its active pane and in those that step
    with it, and shows the images stepped to at once.

    ``play``, ``stop`` and ``toggle`` are what the button and Space do;
    ``step``, ``go_to``, ``scrub`` and ``let_go`` go to other images.
    ``settle`` has every pane go over to the image on its screen, and
    ``hold`` does too, the movie going on once the user is done.
    """

    changed = pyqtSignal()  # whether it plays, how fast, where to at the end, or which part
    moved = pyqtSignal(object)  # the pane with another image on its screen

    def __init__(self, page):
        super().__init__(page)
        self._page = page
        fps, goes = saved(*SPEED), saved(*GOING)
        self.fps = fps if fps in SPEEDS else SPEED[1]
        self.goes = goes if goes in GOES else GOING[1]
        self.one_range = saved(*ONE_RANGE)  # all that pass, in that of the one on screen; or each in its own
        self.playing = False
        self.part = None  # the steps (first, last) between which it plays; None: all
        self._sources = {}  # pane -> where its pictures come from
        self._held = {}  # pane played (the leading one first) -> what is kept for the movie (its source's kept)
        self._steps, self._places = [], {}  # the leading pane's, and where each is
        self._low = self._high = 0  # the first and the last of them that it plays
        self._at = 0  # which of them is on screen
        self._start = {}  # pane -> where it was in its own steps when the movie began
        self._onward = 1  # -1: backwards
        self._way = 1, False  # the last step's: on or back (-1), along the track or by the list
        self._due = 0.0  # when the next image is
        self._late = False  # it is due, and not there yet
        self._waiting = None  # the activity that says so
        self._holding = False  # the movie stands still for a moment
        self._scrub_to = None  # the place the timeline's mark is dragged to
        self._asked = {}  # job -> the place its picture was asked for in this drag
        self._went = -math.inf  # when the user last went to another image
        self._passed_over = set()  # files said not to open
        self._to_say = ""  # of one that steps went past, once they rest
        self._settling = False
        self._closed = False
        self._watching = False
        self._timer = QTimer(self, singleShot=True, timerType=Qt.PreciseTimer)
        self._timer.timeout.connect(self._advance)
        self._rest = QTimer(self, singleShot=True, interval=REST_MS)
        self._rest.timeout.connect(self._rested)
        self._ready = QTimer(self, singleShot=True, interval=CALM_MS)
        self._ready.timeout.connect(self._make_ready)
        self._preparing = QTimer(self, singleShot=True, interval=PAUSE_MS)
        self._preparing.timeout.connect(self._prepare)
        self._nearer = QTimer(self, singleShot=True, interval=PAUSE_MS)
        self._nearer.timeout.connect(self._show_nearest)
        self._long = QTimer(self, singleShot=True, interval=LONG_MS)
        self._long.timeout.connect(self._say_waiting)
        pictures.made.connect(self._made)

    # ------------------------------------------------------------- playing
    def panes(self):
        """The panes that are played, the leading one first."""
        return list(self._held)

    def why_not(self, pane):
        """Why the images of ``pane`` cannot be played, "" where they can."""
        if pane is None or pane.current_image_data is None:
            return "Open an image first"
        if pane._is_remote_mode and not pane.timeline.along_planes:
            return "These images are on a server: each has to be fetched before it is shown"
        if len(self.source(pane).steps()) < 2:
            why = SERIES_NEEDED
            if pane.plane_count > 1:
                return f"{why}: , and . step through the {pane.planes().kind.lower()}s of the cube"
            if len(pane.timeline.frequencies) > 1:
                return f"{why} at this frequency: Alt+Up and Alt+Down go to the others"
            return why
        return ""

    def toggle(self):
        """Play, or stop."""
        if self.playing:
            self.stop()
        else:
            self.play()

    def play(self):
        pane = self._page.active_pane
        why = self.why_not(pane)
        if why:
            if pane is not None:
                pane.show_status_message(why)
            return
        self.settle()
        self._begin((pane, *self._followers(pane)))
        if not self._low <= self._at <= self._high or (self.goes == "once" and self._at == self._high):
            self._at = self._low - 1  # (its first image comes next)
        self.playing, self._holding, self._onward = True, False, 1
        self._passed_over.clear()
        self._watch(True)
        self.changed.emit()
        self._read_ahead()
        self._due = time.monotonic()
        self._timer.start(0)

    def stop(self, why=""):
        """No more images: the panes go over to those on their screens.
        ``why`` is said in the status bar, if it is not the user's doing."""
        played = self._cease()
        self.settle()
        if played:
            self.changed.emit()
        if why and self._page.active_pane is not None:
            self._page.active_pane.show_status_message(why)

    def hold(self):
        """The look of the image is about to be changed: the panes go over to
        the images on their screens, and a movie goes on once that is done."""
        self.settle()
        if self.playing:
            self._begin_again()

    def _begin_again(self):
        """The movie goes on from here in a moment, with the panes as they are then."""
        self._holding = True
        self._wait(False)
        self._timer.start(CALM_MS)

    def _cease(self):
        """Nothing moves any more. Whether it played."""
        played, self.playing = self.playing, False
        self._wait(False)
        self._scrub_to = None
        self._timer.stop()
        self._rest.stop()
        if played:
            pictures.want(self, [])
        return played

    def set_fps(self, fps):
        self.fps = fps
        QSettings("SolarViewer", "SolarViewer").setValue(SPEED[0], fps)
        self.changed.emit()

    def set_goes(self, goes):
        """Where it goes at the end: one of GOES."""
        self.goes, self._onward = goes, 1
        self._ahead_is_other()
        QSettings("SolarViewer", "SolarViewer").setValue(GOING[0], goes)
        self.changed.emit()

    def set_one_range(self, on):
        """All images that play, or pass under the timeline's mark, are in the
        range of the one on screen (``on``), or each in its own."""
        self.one_range = on
        QSettings("SolarViewer", "SolarViewer").setValue(ONE_RANGE[0], on)
        self.hold()  # (those read ahead are in the other)
        self.changed.emit()

    def why_one_range(self, pane):
        """Why the images of ``pane`` play in one range whatever the user has
        chosen, "" where they need not."""
        if pane.range_locked:
            return "Keep for next images is on: every image is in the range that is kept"
        if len({pane, *self._followers(pane)}.intersection(self._page.sync.in_range())) > 1:
            return "The panes that play together share one intensity range"
        return ""

    def _kept_going(self, pane):
        """What the images of ``pane`` are in that play, or pass under the mark."""
        return self.source(pane).kept(True, self.one_range or bool(self.why_one_range(self.panes()[0])))

    def set_part(self, part):
        """Play between the steps ``part`` (first, last), all with None: a
        movie goes on there."""
        self.part = part
        self._find_part()
        self._ahead_is_other()
        self.changed.emit()

    def _begin(self, panes):
        """Take the images and the displays of ``panes`` for what comes."""
        for pane in panes:
            if pane._plot_pending():
                pane.plot_from_controls()
        one_range = self.one_range or bool(self.why_one_range(panes[0]))
        self._held = {pane: self.source(pane).kept(True, one_range) for pane in panes}
        self._start = {}
        for pane in panes:
            source = self.source(pane)
            steps, here = source.steps(), pane.passing.step if pane.passing is not None else source.here()
            self._start[pane] = steps.index(here) if here in steps else 0
        self._take_steps()
        self._at = self._start[panes[0]]

    def _take_steps(self):
        """The leading pane's steps, as they are now."""
        self._steps = self.source(next(iter(self._held))).steps()
        self._places = {step: place for place, step in enumerate(self._steps)}
        self._find_part()

    def _find_part(self):
        """Between which of the steps it plays."""
        leader = next(iter(self._held), None)
        part = None if leader is None else leader.timeline.places_of(self.part)
        self._low, self._high = part or (0, len(self._steps) - 1)

    def _after(self, place, onward):
        """(the place that comes after ``place``, which way it goes on from
        there), None where the movie ends. (From outside the part that is
        played, one marked meanwhile, it goes to its first image.)"""
        low, high = self._low, self._high
        outside = not low <= place <= high
        place += onward
        if low <= place <= high:
            return place, onward
        if self.goes == "loop" or low == high or outside:
            return low, 1
        if self.goes == "back":
            return (high - 1, -1) if onward > 0 else (low + 1, 1)
        return None

    def _advance(self):
        """The next image is due: show it if it is there. If not it is shown
        when it comes (_made), and those after it as much later: the speed
        gives way, not the window, and no image comes before its turn."""
        if not self.playing:
            return
        if self._settling or is_busy() or not self._still():
            self._timer.start(40)
            return
        if self._holding:
            self._holding = False
            at, leader = self._at, self.panes()[0]
            self._begin((leader, *self._followers(leader)))
            self._at = at if at < 0 else self._at
            self._read_ahead()
        after = self._after(self._at, self._onward)
        if after is None:
            self.stop()
            return
        frame = self._frame(after[0])
        if any(picture is None for _step, picture in frame.values()):
            self._wait(True)
            return
        begun = time.monotonic()
        self._wait(False)
        self._at, self._onward = after
        leader = next(iter(frame))
        if frame[leader][1].left_out:
            self._pass_over(*frame[leader])
        else:
            self._show(frame)
        if not self.playing:
            return
        self._read_ahead()
        now = time.monotonic()
        self._due = max(self._due + 1 / self.fps, now)
        # (however many panes there are to show, the window has its turn)
        self._timer.start(round(1000 * max(self._due - now, 0.25 * (now - begun))))

    def _wait(self, late):
        """The image that is due is not there yet (``late``), or it is."""
        if late and not self._late:
            self._long.start()
        elif not late:
            self._long.stop()
            if self._waiting is not None:
                self._waiting.finish()
                self._waiting = None
        self._late = late

    def _say_waiting(self):
        self._waiting = begin_activity("Reading the images…", self._page.window(), blocking=False)

    def _still(self):
        """Whether nothing moves the view of the panes that play, nor (while
        the movie holds) changes their look."""
        if any(pane.view_moves() for pane in self._held):
            return False
        return not self._holding or (
            hands_off() and not any(pane._plot_pending() for pane in self._held)
        )

    def _frame(self, place):
        """What each pane shows with the leading one's step at ``place``:
        pane -> (step, its picture or None)."""
        leader = next(iter(self._held))
        frame = {}
        for pane, held in self._held.items():
            step = self._steps[place] if pane is leader else self._beside(pane, place)
            frame[pane] = step, pictures.get(self.source(pane).job(step, held))
        return frame

    def _beside(self, pane, place):
        """The step of ``pane`` that goes with the leading pane's at
        ``place``: the nearest in time, or, where that does not tell, the one
        as many on."""
        leader, steps = next(iter(self._held)), self.source(pane).steps()
        turn = steps[min(max(self._start[pane] + place - self._start[leader], 0), len(steps) - 1)]
        return self.source(pane).beside(self.source(leader), self._steps[place], turn, leader.timeline.frequency)

    def _show(self, frame):
        for pane, (step, picture) in frame.items():
            if not picture.left_out:
                self._put(pane, step, picture, self._held.get(pane))

    def _put(self, pane, step, picture, held):
        """``picture``, of ``step``, is on the screen of ``pane`` from now on:
        in front of its image, or as its image where it has to be."""
        source = self.source(pane)
        if source.stands(step, picture, held):
            pane.show_passing(source.passing(step, picture, held), brief=self._rest_comes())
            self._watch(True)
        else:
            self._go_over({pane: (step, held)})
            now = self.source(pane)  # (a composite may have ended with the image before)
            kept = source.kept_after(held) if now is source else self._kept_going(pane)
            if pane in self._held and kept != held:
                self._held[pane] = kept
        self.moved.emit(pane)

    def _rest_comes(self):
        """Whether a pane goes over to the image it is shown now in a moment,
        unless more come: a step, and no movie or drag."""
        return not self.playing and self._scrub_to is None

    def _pass_over(self, step, picture):
        """The image of ``step`` cannot be shown: the movie goes on without
        it, or, if none can be, ends."""
        leader = next(iter(self._held))
        known, name = step in self._passed_over, self.source(leader).name(step)
        self._passed_over.add(step)
        played = self._steps[self._low:self._high + 1]
        if self._passed_over.issuperset(played):
            self.stop(f"None of the images can be shown: {name}: {picture.left_out}")
            return
        if not known:
            leader.show_status_message(_passed_over(name, picture), flush=False)
        self._due = time.monotonic() - 1 / self.fps  # (the next one in its place)

    def _read_ahead(self):
        """Have the images made that come next: as many as the speed asks for
        and the memory has room for."""
        size = 0
        for pane in self._held:
            left, right, top, bottom = pixel_box(pane.curtain.place)
            size += 4 * (right - left) * (bottom - top)
        count = min(
            max(READY, SECONDS_AHEAD * self.fps), self._high - self._low + 1, max(1, int(0.8 * MEMORY // size))
        )
        jobs, at = [], (self._at, self._onward)
        for _ in range(count):
            at = self._after(*at)
            if at is None:
                break
            for pane, held in self._held.items():
                step = self._steps[at[0]] if pane is self.panes()[0] else self._beside(pane, at[0])
                jobs.append(self.source(pane).job(step, held))
        pictures.want(self, jobs)

    def _ahead_is_other(self):
        """Other images come next in a movie than were read ahead."""
        if self.playing and not self._holding:
            self._read_ahead()
            if self._late:
                self._timer.start(0)  # (the picture may be there already, and nothing more tells of it)

    def _made(self, job):
        """A picture is there: the one that is waited for, perhaps."""
        if self._late:
            self._advance()
        elif self._scrub_to is not None:
            self._show_nearest(self._asked.get(job))
        else:
            self._preparing.start()

    # ---------------------------------------------------- to other images
    def step(self, pane, kind, through="file"):
        """The step ``kind`` ("prev" or "next") of ``pane`` through its file
        list, and of the panes that step with it, or ``through`` the planes of
        its cube, by pictures that are there already; the panes go over to the
        images when the steps rest. Whether that could be: if not, an ordinary
        step is to be taken, as it is through the planes while other panes
        come along, and to another file from a cube with its own planes along
        its timeline."""
        way = {"prev": -1, "next": 1}.get(kind)
        planes, passing = through == PLANES, pane.passing
        if self.playing:
            self.stop()
        elif passing is not None and isinstance(passing.step, int) != planes and not is_busy():
            self.settle()  # (it goes on from the file, or the plane, on its screen)
        together = self._page.sync.stepping_with(pane)
        if together if planes else any(
            one.timeline.along_planes or not self._can_pass(one) for one in (pane, *together)
        ):
            return False  # (one that cannot, as its images come from a server, would stay behind)
        return self._step(pane, way, along=PLANES if planes else False)

    def step_along(self, pane, way):
        """A step of ``pane`` along its timeline, on (1) or back (-1)."""
        if not self._step(pane, way, along=True) and not is_busy():
            step = next(iter(self._ahead(pane, way, along=True)), None)
            if step is not None:
                self.go_to(pane, step)

    def _step(self, pane, way, along):
        if self.playing:
            self.stop()
        if self._rest.isActive():
            self._rest.start()  # (not in the middle of this one)
        if way is None or is_busy() or self._settling or not self._can_pass(pane):
            return False
        self._way = way, along
        frame = {}
        followers = self._followers(pane)
        for one in (pane, *followers):
            held = self._kept(one)
            if self._opens_first(one, followers):
                return False
            found = self._found(one, held) if one is pane else self._found_beside(one, held, pane, frame[pane][0])
            if found is None:
                if one is pane:
                    return False
                continue
            step, picture = found
            if picture is None:
                self._want_steps((pane, *followers), STEPS_AHEAD)
                return False
            frame[one] = step, picture, held
            if one is pane:
                self._note_passed_over(pane, step, held)
        self._show_steps(frame)
        self._want_steps((pane, *followers), STEPS_AHEAD)
        return True

    def _note_passed_over(self, pane, to, held):
        """A step of ``pane`` goes ``to`` an image past others that cannot be
        shown: each is said once."""
        for step in takewhile(lambda step: step != to, self._ahead(pane, *self._way)):
            if step not in self._passed_over:
                self._passed_over.add(step)
                source = self.source(pane)
                self._to_say = _passed_over(source.name(step), pictures.get(source.job(step, held)))

    def _show_steps(self, frame):
        """The panes show pictures, pane -> (step, picture, held), and go over
        to the images when no more come for a moment."""
        for pane, (step, picture, held) in frame.items():
            self._put(pane, step, picture, held)
        self._rest.start()

    def _ahead(self, pane, way, along):
        """The images that come after the one on the screen of ``pane``, or
        before it (``way`` -1): ``along`` its timeline, by its file list, or
        the PLANES of its cube."""
        if not along and not pane.timeline.along_planes:
            return (pane._file_list[place] for place in pane._places_ahead("next" if way > 0 else "prev"))
        if along == PLANES:
            steps, place = range(pane.plane_count), pane.plane_on_screen()
        else:
            steps, place = pane.timeline.steps, pane.timeline.place_on_screen()
        if place < 0:
            return iter(())
        return (steps[at] for at in (range(place + 1, len(steps)) if way > 0 else range(place - 1, -1, -1)))

    def _found(self, pane, held):
        """(step, its picture or None) of the first image a step of ``pane``
        comes to, None at the end."""
        for step in self._ahead(pane, *self._way):
            picture = pictures.get(self.source(pane).job(step, held))
            if picture is None or not picture.error:
                return step, picture
        return None

    def _found_beside(self, pane, held, leader, to):
        """(step, its picture or None) that ``pane`` comes to as ``leader``
        goes to its step ``to``; None where it stays, being there already, or
        before one that cannot be shown."""
        found, source = self._found(pane, held), self.source(pane)
        there = pane.passing.step if pane.passing is not None else source.here()
        turn = there if found is None else found[0]
        step = source.beside(self.source(leader), to, turn, leader.timeline.frequency)
        if step == turn:
            return found
        picture = pictures.get(source.job(step, held))
        return None if step == there or (picture is not None and picture.error) else (step, picture)

    def _opens_first(self, pane, followers):
        """Whether ``pane`` has to open the next image before the others can
        show theirs: they take the range it opens in. (Not that of an image
        which the picture of a composite covers.)"""
        opens = self._kept(pane) is None and pane.painted_composite() is None
        return bool(followers) and opens and self._page.sync.on["range"]

    def _kept(self, pane):
        """What the next image of ``pane`` is stepped to in: None if it opens
        by itself."""
        return self.source(pane).kept(False)

    def about_to_go(self):
        """The user is at what goes to other images."""
        rested = time.monotonic() - self._went > GOING_S
        self._went = time.monotonic()
        if rested:
            self._ready.start()

    def _to_come(self, pane, leader, way, along, count):
        """The steps ``pane`` comes to with the next ``count`` of ``leader``."""
        own, theirs = (list(islice(self._ahead(one, way, along), count)) for one in (pane, leader))
        if pane is leader:
            return own
        source, of, left = self.source(pane), self.source(leader), leader.timeline.frequency
        own += [own[-1] if own else source.here()] * len(theirs)
        beside = [source.beside(of, step, turn, left) for step, turn in zip(theirs, own)]
        return [step for step in beside if step is not None]

    def _want_steps(self, panes, count):
        """Have the images of the next ``count`` steps of ``panes``, the first
        of which leads, made ready, and those of one the other way."""
        way, along = self._way
        lists = []
        for pane in panes:
            source, held = self.source(pane), self._kept(pane)
            for towards, many in ((way, count), (-way, 1)):
                lists.append([source.job(step, held) for step in self._to_come(pane, panes[0], towards, along, many)])
        pictures.want(self, [job for job in chain.from_iterable(zip_longest(*lists)) if job])

    def _make_ready(self):
        """The active pane rests: the images beside its own are made, for the
        next step to show at once."""
        pane = self._page.active_pane
        if not self._resting(pane):
            return
        self._want_steps((pane, *self._followers(pane)), READY)
        # (and those Alt+Up and Alt+Down go to, and . and , in a cube)
        others = [step for step in (pane.timeline.at_next_frequency(way) for way in (1, -1)) if step]
        others += [plane for plane in (pane.plane + 1, pane.plane - 1) if 0 <= plane < pane.plane_count]
        self.expect(pane, others)
        self._preparing.start()

    def _prepare(self):
        """With the picture for the next step there, the canvas is made ready
        for it too: a part at a time, for the window to stay free."""
        pane = self._page.active_pane
        if not self._resting(pane) or not hands_off():
            return
        step, picture = self._found(pane, self._kept(pane)) or (None, None)
        if picture is None or not self.source(pane).stands(step, picture, self._kept(pane)):
            return
        found = {pane: (step, picture)}
        for one in self._followers(pane):
            found[one] = self._found_beside(one, self._kept(one), pane, step) or (None, None)
        if any(one.curtain.prepare(picture) for one, (_step, picture) in found.items()):
            self._preparing.start()

    def _resting(self, pane):
        """Whether ``pane`` is on screen, with its own image and nothing going
        on, and other images were gone to not long ago: the time to get ready
        for the next step."""
        if self._closed or self.playing or self._scrub_to is not None or not self._page.isVisible():
            return False
        if time.monotonic() - self._went > GOING_S:
            return False
        if is_busy():
            self._ready.start()  # (once that is done)
            return False
        return self._can_pass(pane)

    def expect(self, pane, steps):
        """The user may go to these ``steps`` of ``pane`` next: have their
        pictures made, in the display they would come in. Returns those that
        are there, None for the others."""
        if not self._can_pass(pane):
            return [None] * len(steps)
        held = self._held.get(pane) if self.playing or self._scrub_to is not None else self._kept(pane)
        jobs = [self.source(pane).job(step, held) for step in steps]
        pictures.want((self, "expected"), jobs)
        return [pictures.get(job) for job in jobs]

    def _can_pass(self, pane):
        """Whether pictures can pass before the image of ``pane``."""
        return (
            pane is not None and pane.current_image_data is not None
            and pane.curtain.place is not None
            and (not pane._is_remote_mode or pane.timeline.along_planes)
        )

    def go_to(self, pane, step, on=False):
        """``pane`` goes to the image of ``step``, those that step with it to
        the images beside it: by pictures, if they are there. A movie ends, or
        plays ``on`` from there."""
        on = self._cease() and on
        self._begin((pane, *self._followers(pane)))
        self.changed.emit()
        frame = {}
        for one, where in (self._frame_at(step) if step in self._places else {pane: step}).items():
            held = self._kept(one)
            frame[one] = where, pictures.get(self.source(one).job(where, held)), held
        there = all(picture is not None and not picture.error for _step, picture, _held in frame.values())
        if there and not self._opens_first(pane, len(frame) > 1):
            self._show_steps(frame)
        else:
            self._go_over({one: (where, held) for one, (where, _picture, held) in frame.items()})
            self.moved.emit(pane)
            self._rest.start()  # (for a pane that showed another, and did not come along)
        if on:
            self.play()

    def scrub(self, pane, step):
        """The timeline's mark is dragged to ``step``: the image nearest to it
        that is there is on screen, the display staying as it was."""
        if not self._can_pass(pane):
            return  # (it goes there once the mark is let go)
        if self._scrub_to is None:
            if self._cease():
                self.changed.emit()
            self._begin((pane, *self._followers(pane)))
            self._asked = {}
        if step in self._places:
            self._scrub_to = self._places[step]
            self._want_around_mark()
            self._show_nearest()

    @property
    def scrubbing(self):
        """Whether a mark is dragged along the images."""
        return self._scrub_to is not None

    @property
    def going_over(self):
        """Whether a pane goes over to another image this very moment: what a
        timer or a signal calls now comes in the middle of it."""
        return self._settling

    def _want_around_mark(self):
        """Have the pictures of the images around the mark made, that at it
        first."""
        to, jobs = self._scrub_to, []
        pane = next(iter(self._held))
        for place in (to, to + 1, to - 1, to + 2, to - 2, to + 3, to - 3):
            if not 0 <= place < len(self._steps):
                continue
            for one, held in self._held.items():
                beside = self._steps[place] if one is pane else self._beside(one, place)
                jobs.append(self.source(one).job(beside, held))
                self._asked[jobs[-1]] = place
        pictures.want(self, jobs)

    def _show_nearest(self, came=None):
        """Show the image nearest to the one the mark is at, if it is nearer
        than the one on screen, or that one's picture is of another view.
        Dragged quickly the mark is far on by now from the place ``came``,
        whose picture just did: the images follow it."""
        to = self._scrub_to
        if to is None:
            return  # (let go meanwhile)
        if self._settling:
            # An image is being opened: another opened in the middle of that
            # would leave the pane with the name of one and the pixels of the other
            self._nearer.start()
            return
        old = any(pane.passing is not None and pane.passing.picture.place != pane.curtain.place for pane in self._held)
        far = abs(to - self._at) + old
        places = [place for off in range(min(far, 30)) for place in {to - off, to + off}]
        if came is not None and 30 <= abs(to - came) < far:
            places.append(came)
        for place in places:
            if not 0 <= place < len(self._steps):
                continue
            frame = self._frame(place)
            if any(picture is None or picture.left_out for _step, picture in frame.values()):
                continue
            # (one that has to be opened to be on screen would hold up the mark)
            if place != came or all(
                self.source(pane).stands(*found, self._held[pane]) for pane, found in frame.items()
            ):
                self._at = place
                self._show(frame)
                return

    def let_go(self, pane, step):
        """The timeline's mark is let go at ``step``. Dragged past one that
        cannot be read, or let go there, the image on screen stays."""
        if self._scrub_to is None:
            self.go_to(pane, step)
            return
        self._scrub_to = None
        picture = self._frame(self._places[step])[pane][1] if step in self._places else None
        if step not in self._places or (picture is not None and picture.error):
            self.settle()
            if picture is not None:
                pane.show_status_message(_passed_over(self.source(pane).name(step), picture), flush=False)
            return
        frame = self._frame_at(step)
        self._go_over({pane: (where, self.source(pane).at_rest(self._held[pane])) for pane, where in frame.items()})
        self.moved.emit(next(iter(self._held)))

    def _frame_at(self, step):
        """The step of each pane with the leading one at ``step``."""
        place = self._at = self._places[step]
        return {
            pane: step if index == 0 else self._beside(pane, place)
            for index, pane in enumerate(self._held)
        }

    # ------------------------------------------------- the panes whole again
    def settle(self):
        """Every pane with another image on its screen goes over to it."""
        if self._settling or self._closed:
            return
        self._rest.stop()
        up = {pane: (pane.passing.step, pane.passing.held) for pane in self._page.panes if pane.passing}
        if not self.playing:
            up = {pane: (step, self.source(pane).at_rest(held)) for pane, (step, held) in up.items()}
        if up:
            self._go_over(up)
        if not self.playing:
            for source in list(self._sources.values()):
                source.rest()
            self._watch(False)
        self._ready.start()

    def _settle_when_free(self):
        """``settle()``, once nothing else is under way: an image being opened
        comes before those of the other panes."""
        if is_busy():
            QTimer.singleShot(50, self._settle_when_free)
        elif not (self.playing or self.scrubbing or self._rest.isActive()):
            self.settle()  # (what began meanwhile sees to them itself: a movie, a mark dragged, a quick step)

    def _rested(self):
        """The steps rest: the panes go over to where they led."""
        if is_busy():
            self._rest.start()  # (in the middle of something else)
            return
        self.settle()
        pane, message, self._to_say = self._page.active_pane, self._to_say, ""
        if message and pane is not None:
            pane.show_status_message(message, flush=False)

    def _go_over(self, wanted):
        """The panes go over to other images: ``wanted`` is pane -> (step,
        what is kept, or None). One that cannot shows its own again."""
        settling, self._settling = self._settling, True
        self._went = time.monotonic()
        try:
            with self._page.sync.at_once(wanted):
                for pane, (step, held) in wanted.items():
                    source = self.source(pane)
                    if not source.shows(step, held):
                        source.go_over(step, held)
                    if pane.passing is not None:
                        pane.show_own()
        finally:
            self._settling = settling

    def went_over(self, pane):
        """``pane`` has another image from now on. If that is not the
        player's doing, a movie ends there, the other panes going over to the
        images on their screens in a moment."""
        self._went = time.monotonic()
        if self._settling:
            return
        if self._cease():
            self.changed.emit()
        QTimer.singleShot(0, self._settle_when_free)

    def redrawn(self, pane):
        """``pane`` was drawn anew: the pictures for it are others now."""
        before = self._sources.get(pane)
        if before is not None:
            source = self._sources[pane] = pane.picture_source(before)
            if source is not before and pane in self._held:
                # A composite was begun, or has ended: what was kept is not of what is shown now
                self._held[pane] = None
                if self.playing and not self._settling:
                    self._begin_again()
        pane.timeline.redrawn()
        self.ask_again(pane)

    def ask_again(self, pane):
        """The pictures ``pane`` needs are others than before, for what is
        going on or for the next step: or it is known now what they are of."""
        if self._scrub_to is not None:
            self._want_around_mark()
            if not self._settling:
                self._show_nearest()
        elif not self.playing:
            self._ready.start()
        elif pane in self._held and not self._settling:
            self._ahead_is_other()

    def steps_changed(self, pane):
        """The images along the timeline of ``pane`` are others now, or in
        another order; what each is compared with, too."""
        if pane in self._sources:
            self._sources[pane].renew()
        if self._held and pane is next(iter(self._held)):
            before, last = self._steps, len(self._steps) - 1
            self._take_steps()

            def now(place):
                """Where the image is that was at ``place``."""
                step = before[place] if 0 <= place <= last else None
                return self._places.get(step, min(place, len(self._steps) - 1))

            self._at, self._asked = now(self._at), {}
            if self._scrub_to is not None:
                self._scrub_to = now(self._scrub_to)
            if self.playing and len(self._steps) < 2:
                self.stop()
        self.ask_again(pane)

    def source(self, pane):
        """Where the pictures of ``pane`` come from."""
        source = self._sources.get(pane)
        if source is None:
            source = self._sources[pane] = pane.picture_source()
        return source

    def _followers(self, leader):
        """The panes that step with ``leader`` (compare_sync's "frames"), but
        those whose folder has no image that can be read any more."""
        together = self._page.sync.stepping_with(leader)
        return [pane for pane in together if self._can_pass(pane) and self.source(pane).steps()]

    def pane_chosen(self, pane):
        """``pane`` is the active one from now on: a movie of others ends, and
        one that it plays along in goes by its images, those of the timeline
        that is shown now."""
        if not self.playing or pane is self.panes()[0]:
            return
        if pane not in self._held:
            self.stop()
            return
        self._held = {pane: self._held.pop(pane), **self._held}
        self.hold()

    def followers_changed(self):
        """The panes that step together may be others now: a movie goes on
        with those that do."""
        if self.playing:
            leader, *others = self.panes()
            if set(self._followers(leader)) != set(others):
                self.hold()

    def forget(self, pane):
        """``pane`` is closed."""
        if pane in self._held:
            self._cease()
            self._held.pop(pane)
            self.changed.emit()
            QTimer.singleShot(0, self._settle_when_free)
        if pane in self._sources:
            self._sources.pop(pane).leave()

    def leave(self):
        """The page is out of sight, or closed: nothing plays there."""
        if self._cease():
            self.changed.emit()
        QTimer.singleShot(0, self._settle_when_free)

    def close(self):
        """The page is closed: whatever is still to come finds nothing to do."""
        self._closed = True
        self._cease()
        self._ready.stop()
        self._preparing.stop()
        self._watch(False)
        for source in self._sources.values():
            source.leave()
        self._held, self._sources = {}, {}
        for who in (self, (self, "expected")):
            pictures.want(who, [])

    # -------------------------------------------------------- in a session
    def state(self, files):
        """How it plays, as a session keeps it (core/session.py)."""
        named = [files.name(step) if isinstance(step, str) else step for step in self.part or ()]
        return {
            "images_a_second": self.fps, "at_the_end": self.goes, "one_range": self.one_range, "part": named or None
        }

    def restore(self, state, files):
        """Play as ``state`` says, from ``state``. What is not in it, or not
        to be read, stays as it is."""
        names = "images_a_second", "at_the_end", "one_range", "part"
        fps, goes, one_range, part = (state.get(name) for name in names)
        if fps in SPEEDS:
            self.fps = fps
        if goes in GOES:
            self.goes = goes
        if isinstance(one_range, bool):
            self.one_range = one_range
        if isinstance(part, list) and len(part) == 2:
            self.part = tuple(files.find(step) if isinstance(step, dict) else step for step in part)
        self.changed.emit()

    # ---------------------------------------------- what the user does then
    def _watch(self, on):
        """See what the user does (eventFilter) while images pass, and only
        then."""
        if on != self._watching:
            self._watching = on
            app = QApplication.instance()
            if on:
                app.installEventFilter(self)
                _watching.add(self)
                # ("Loaded …" is said of the image before)
                self._page.active_pane.show_status_message("", flush=False)
            else:
                app.removeEventFilter(self)
                _watching.discard(self)

    def eventFilter(self, watched, event):
        """While other images than the panes' own are on screen, a press or a
        key on what works on the image has the panes go over to them first:
        it finds the image that is on screen. What changes its look holds the
        movie for that moment, what does more ends it."""
        if event.type() not in WATCHED or self._settling or not isinstance(watched, QWidget):
            return False
        if self.playing and event.type() == QEvent.KeyPress and self._pauses(watched, event):
            self.stop()
            self._page.active_pane.canvas.setFocus()  # (for the key to play on)
            return True
        before = self._before(watched, event)
        if before is not None:
            before()
        return False

    def _pauses(self, widget, event):
        """Whether a key is the Space that stops a movie: whatever button has
        the keyboard, but not where it is typed."""
        return (
            event.key() == Qt.Key_Space and event.modifiers() == Qt.NoModifier
            and widget.window() is self._page.window() and not isinstance(widget, TYPED)
        )

    def _before(self, widget, event):
        """What to do before ``widget`` gets ``event``: hold, stop, or None."""
        page, wheel = self._page, event.type() == QEvent.Wheel
        pane = next((pane for pane in page.panes if widget is pane.canvas), None)
        if pane is not None:
            draws = event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton
            return self.stop if draws and not pane._in_pan_mode() else None
        if not isinstance(widget, TURNED if wheel else WORKED) or isinstance(widget, QScrollBar):
            return None
        if _is_apart(widget):
            return None
        window = widget.window()
        if window is not page.window():
            # (the settings of a pane, its profile: windows over it)
            own = any(page is above or page.isAncestorOf(above) for above in _above(window))
            return self.stop if own and window.windowType() in (Qt.Window, Qt.Dialog) else None
        if not page.isAncestorOf(widget):
            return None  # (the menus, whose commands see to it themselves, the tabs)
        in_bar = any(pane.canvas_bar.isAncestorOf(widget) for pane in page.panes)
        return self.stop if in_bar or isinstance(widget, TYPED) else self.hold


def hands_off():
    """Whether the user is in the middle of nothing: no button held down, no
    menu open, no question to answer."""
    return not (
        QApplication.mouseButtons() or QApplication.activePopupWidget() or QApplication.activeModalWidget()
    )


_watching = set()  # the players that see what the user does


def _above(widget):
    while widget is not None:
        yield widget
        widget = widget.parentWidget()


def _is_apart(widget):
    return any(above.property(APART) for above in _above(widget))


def _at_exit():
    """No filter of ours is on the application when it is taken down (see
    ui/qt_exit.py)."""
    for player in list(_watching):
        player._watch(False)


before_qt_exit(_at_exit)


class PlaybackMixin:
    """The other images that pass before a pane's own: how their pictures are
    to look, and what names the image on screen meanwhile.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``background_subtracted``, ``canvas``, ``composite_to_come``, ``converted_to``,
    ``current_image_data``, ``current_rms_box``,
    ``curtain``, ``difference``, ``difference_of``, ``dir_entry``, ``figure``, ``_file_list``,
    ``_file_list_index``, ``_file_pos_label``, ``image_info_label``,
    ``image_plot``, ``image_stats_table``, ``image_summary_values``,
    ``_last_norm_params``, ``layer_numbers``, ``levels``, ``_levels_data_ref``,
    ``_load_target_size``, ``look_to_come``, ``name_layers``, ``observation_time``, ``page``, ``painted_composite``,
    ``plane``, ``plane_count``, ``planes``, ``plane_stepper``, ``plot_title``,
    ``_presets_automatic``, ``radial_filter``, ``_refresh_cursor``,
    ``saved_as``, ``shown_composite``, ``show_solar_disk_checkbox``, ``show_sun_grid_checkbox``,
    ``solar_disk_auto_compute``, ``solar_disk_center``, ``source_path``,
    ``stats_table``, ``stokes_combo``, ``sun_grid_style``, ``sun_limit``,
    ``_sync_levels``, ``threshold``, ``timeline``
    """

    passing = None  # the Passing on screen before the pane's own image
    _passing_since = 0.0
    _put_away = ()  # (a cell of the inspector, what it said of the pane's own image)
    _places = (None, {})  # a file list, and where each path is in it

    def picture_source(self, before=None):
        """Where the pictures come from that a player shows in this pane as it
        is drawn now (the methods of FolderPictures): from where they came
        ``before``, renewed, if it still shows the like."""
        kind = FolderPictures
        if self.shown_composite() is not None or self.composite_to_come():
            from .composite_playback import CompositePictures as kind
        if type(before) is kind:
            before.renew()
            return before
        if before is not None:
            before.leave()
        return kind(self)

    # ------------------------------------------------- how they are to look
    def reading(self):
        """How the next image is read, for a picture of it."""
        return Reading(
            self.stokes_combo.currentText(), self.threshold(), tuple(self.current_rms_box),
            self._load_target_size() or 0, self.sun_limit(), self.converted_to(),
            self.show_solar_disk_checkbox.isChecked() and self.solar_disk_auto_compute,
            self.sun_grid_style["frame"] if self.show_sun_grid_checkbox.isChecked() else "",
            self.plane, self.plane_count,
        )

    def look(self, held=None, plane=False):
        """How the next image is drawn: as the one shown, in the display
        ``held`` (a _shown_display), or, with nothing kept, as it opens (see
        _show_new_image). The next ``plane`` of the cube shown is drawn as
        this one, a range that was found from its pixels found anew."""
        _vmin, _vmax, stretch, gamma = self._last_norm_params
        cmap = self.image_plot.get_cmap().name
        another = self.look_to_come()
        if another is not None:
            (stretch, cmap, gamma), held = another, None
        radial, subtract, shown = self.radial_filter, self.background_subtracted, held and held[1:]
        if held is None and plane and another is None:
            shown = self.range_rule or self._shown_display()[1:]
        elif held is None:
            radial, subtract = "off", False
            shown = "minmax" if self.difference is None and self.saved_as is None else DIFFERENCE_RANGE
            match = self.preset_for()
            if match is not None:
                preset = get_preset(*match)
                stretch, cmap = preset.stretch, resolve_cmap(preset, cmap)
                gamma = gamma if preset.gamma is None else preset.gamma
                radial, subtract, shown = preset.radial, preset.background, preset.range
            elif getattr(self, "_was_preset_image", False) and self.difference is None:
                stretch, cmap, gamma = usual_look()
        patch = self.image_plot.axes.patch
        paper = (self.figure.get_facecolor(), patch.get_facecolor(), patch.get_edgecolor())
        return Look(
            cmap, stretch, float(gamma), shown, plane, radial,
            None if self.solar_disk_auto_compute else self.solar_disk_center, subtract,
            (*(tuple(float(part) for part in colour) for colour in paper), float(patch.get_linewidth())),
        )

    def preset_for(self, header=None, path=None):
        """The preset an image opens with (detect_instrument), or None: the
        image shown, or that of ``header``, at ``path``. No difference opens
        with one."""
        if not self._presets_automatic() or self.difference is not None:
            return None
        if path is None:
            header, path = getattr(self, "current_header", None), self.source_path()
        return None if saved_difference(header) else detect_instrument(header or {}, path)

    # -------------------------------------------- the image that is on screen
    def show_passing(self, passing, brief=False):
        """The image ``passing`` is on screen, before the pane's own;
        ``brief``: only for a moment, as far as one can tell."""
        first, self.passing = self.passing is None, passing
        self.curtain.show(passing.picture, passing.full_title)
        self._name_on_screen()
        if passing.picture.range is not None:
            self.show_range(*passing.picture.range)
        if first:
            self._refresh_cursor()
            self._passing_since = time.monotonic()
        if not self._put_away and not (brief and time.monotonic() - self._passing_since < BRIEF_S):
            self._put_numbers_away()

    def _put_numbers_away(self):
        """The statistics and the histogram are of the pane's own image: the
        inspector does not say them of others."""
        tables = self.image_stats_table, self.stats_table
        cells = [table.item(row, 1) for table in tables for row in range(table.rowCount())]
        values, times = self.layer_numbers()
        cells += (self.image_info_label, *self.image_summary_values.values(), *values)
        self._put_away = [(cell, cell.text()) for cell in (*cells, *times)]
        for cell in cells:
            cell.setText("—")
        for cell in times:
            cell.setText("")
        self.image_info_label.setText("Measured once the images stop")
        self.levels.set_data(None, nothing="")
        self._levels_data_ref = None
        self.page.regions_changed()  # (the tables of the Compare tab)

    def end_passing(self):
        """The pane shows its own image from its next drawing on: the one it
        goes over to, whose numbers come with it."""
        self.passing = None
        self._put_away = ()
        self.curtain.open()

    def show_own(self):
        """The pane's own image is on screen again, and gives the names and
        the numbers."""
        put_away = self._put_away
        self.end_passing()
        self.canvas.draw_idle()
        self._name_on_screen()
        self.show_range(*self._last_norm_params[:2])
        if put_away:
            for cell, text in put_away:
                cell.setText(text)
            self._sync_levels(self.current_image_data, *self._last_norm_params[:2])
            self.page.regions_changed()

    def image_on_screen(self):
        """(path, title, observation time) of the image that is on screen:
        the pane's own or, while a series is played or stepped through, the
        one before it. It can change 25 times a second."""
        if self.passing is not None:
            return self.passing.path, self.passing.title, self.passing.time
        return self.source_path(), self.plot_title, self.observation_time

    def compared_on_screen(self):
        """What the difference that is on screen is of (a
        differences.Compared), None of an image itself."""
        return self.difference_of() if self.passing is None else self.passing.picture.compared

    def _name_on_screen(self):
        """The path field, the position in the list, the plane of a cube, the
        tab and the pane's header name the image on screen."""
        self.dir_entry.setText(self.image_on_screen()[0])
        if self.plane_count > 1:
            if self.passing is None:
                self.plane_stepper.show_planes(self.planes(), self.plane)
            else:
                self.plane_stepper.show_planes(self.passing.picture.planes, self.passing.picture.plane)
        self._file_pos_label.setText(f"{self.place_on_screen() + 1:,}/{len(self._file_list):,}")
        self.name_layers()
        self.timeline.show_place()
        self.page.pane_passes(self)

    def place_on_screen(self):
        """Where the image on screen is in the file list, or -1."""
        return self._file_list_index if self.passing is None else self.place_in_list(self.passing.path)

    def place_in_list(self, path):
        """Where ``path``, written as in the file list, is in it, or -1."""
        if self._places[0] is not self._file_list:
            self._places = self._file_list, {path: place for place, path in enumerate(self._file_list)}
        return self._places[1].get(path, -1)
