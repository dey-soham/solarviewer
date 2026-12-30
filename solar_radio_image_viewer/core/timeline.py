"""
The timeline under a pane's image: the images of its folder in time, or the
planes of the cube it shows.

``PaneTimeline`` knows a pane and what the series engine says of its images
(processing/series.py), and has the strip (ui/timeline.py) show it. What the
user does there goes to the page's player (core/playback.py), which asks here
in turn for the order of the images and when they were taken.
"""

import logging
import math
import os
import posixpath
import threading
import time

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QObject, QSettings, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import QActionGroup, QMenu

from ..dialogs.form import readable_number
from ..processing.companions import HERE, folders_beside, name_frequency, of_that_time
from ..processing.fits_io import is_casa_image, still_being_written
from ..processing.image_meta import observation_time
from ..processing.series import QUANTITIES, RegionSpec, Settings
from ..processing.series_frames import (
    Frame,
    Series,
    header_frame,
    pixel_sizes,
    read_frame,
    read_frames,
    same_places,
    signatures,
    turn_along,
)
from ..processing.series_pool import WORKERS
from ..processing.sky_view import suns_middle
from ..processing.stokes import uses_rms
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import is_busy, is_free
from ..ui.document_tabs import own_parts
from ..ui.errors import SELECTION_NEEDED
from ..ui.timeline import EPOCH, Bubble, TimelineStrip, time_text
from ..utils.reasons import why_failed
from ..utils.saved_settings import saved
from .compare_sync import frame_kind, to_pixel
from .composite_following import CompositeFollowing
from .file_navigation import more_beside
from .finding import find, how_chosen, none_left, on_either_side
from .folder_watch import FolderWatch
from .light_curve import CURVES, LightCurve, Of, standing_out
from .marks import before_it_left
from .places import COMMANDS, menu_path
from .playback import APART, SPEEDS, pictures

logger = logging.getLogger(__name__)

TIMELINE = "view/timeline"  # the setting of View > Strip under the picture
# What the curve shows, whether of the selected region, and how: the settings,
# and their first values
CURVE, OF_REGION, SCALING = ("timeline/curve", "max"), ("timeline/curve_of_region", True), ("timeline/scale", "auto")
OF_REGION_TIP = "The curve is of the region selected on the picture, and of the whole image while there is none"
MEASURE_MS = 600  # the images are measured once nothing has moved for this long
MANY = 200  # images: of so many it is said that their times are being read
NAMES_AT_ONCE = 1000  # files whose names are read before their folder is shown, in some 20 ms: more are on a thread
WHOLE, NAME_WIDTH = "whole image", 24  # what the curve is of; a region's name in no more letters
SHORT_NAME = 9  # ... and on the page Time, where it stands beside another word
GROWING_MS = 1000  # a file still being written is looked at again after this long
# While images play, or their folder is followed, some may be written again
# under their names: their files are looked at after so long (s), or after so
# many times what a look takes, which a slow disk would do little else but answer
LOOK_S, LOOK_REST = 5, 100
# How long an image waits to be drawn for word of others beside it (s): drawing
# it a second time, in less room, would take three times that
BESIDE_S = 0.05

# How the curve stands over its base line: (as the setting has it, in the menu, its tip)
SCALINGS = (
    ("auto", "Automatic", "Logarithmic where the highest point is more than 20 times the middle one, else linear"),
    ("linear", "Linear", "Twice the value is twice as high"),
    ("log", "Logarithmic", "Ten times the value is one step higher: faint and bright times can be read together"),
)


def timeline_shown():
    """Whether View > Strip under the picture is on."""
    return saved(TIMELINE, True)


class Line:
    """The images along the track, in the order of ``times`` (a datetime or
    None for each). ``steps`` says which they are, as a player has it, ``gaps``
    has the places after which images are missing, and ``untimed`` those of the
    images that stand at the time of another, as their own is not known."""

    exact = True  # the times are those of the images: not put between those of a few

    def __init__(self, steps, times, gaps=()):
        self.steps, self.gaps = steps, gaps
        self.places = {step: place for place, step in enumerate(steps)}
        self._own_parts = {}  # the first of several taken at one time -> what each has of its own in its name
        self.times, self.untimed = None, frozenset()  # in seconds
        if any(time is not None for time in times):
            seconds = np.array([np.nan if time is None else (time - EPOCH).total_seconds() for time in times])
            # An image without a time is put with the one before it
            known = np.flatnonzero(~np.isnan(seconds))
            self.untimed = frozenset(np.flatnonzero(np.isnan(seconds)).tolist())
            before = np.searchsorted(known, np.arange(len(seconds)), side="right") - 1
            self.times = seconds[known[np.maximum(before, 0)]]

    @classmethod
    def of_series(cls, series, frequency, growing=()):
        """The images of ``series`` at ``frequency`` (None: those without
        one); its ``indices`` are their places in the series, by which
        analysis/model.py has their values. What is no image is not among them,
        nor are the files ``growing``."""
        frames = series.frames
        indices = series.times(frequency)
        if frequency is None and series.frequencies:
            indices = [index for index in indices if series.frequency_of(index) is None]
        indices = [index for index in indices if not frames[index].error and frames[index].path not in growing]
        times = [frames[index].time for index in indices]
        places = {index: place for place, index in enumerate(indices)}
        gaps = [places[after] - 1 for _before, after in series.gaps(among=indices)]
        line = cls([frames[index].path for index in indices], times, gaps)
        line.indices = np.array(indices, int)
        return line

    @classmethod
    def between(cls, steps, known):
        """The images ``steps``, of which the times of a few are ``known`` (place
        -> datetime), the others evenly between them. None where those are not
        in the order of time."""
        places = sorted(place for place, when in known.items() if when is not None)
        times = [(known[place] - EPOCH).total_seconds() for place in places]
        if len(places) < 2 or min(np.diff(times)) <= 0:
            return None
        line = cls(steps, ())
        line.times, line.exact = np.interp(np.arange(len(steps)), places, times), False
        return line

    def time_of(self, step, own=False):
        """When an image was taken, in seconds, or None. ``own``: none for one that
        stands at the time of another."""
        place = self.places.get(step) if self.exact else None
        unknown = place is None or self.times is None or own and place in self.untimed
        return None if unknown else float(self.times[place])

    def own_part(self, step):
        """What tells the image by its name from the others that were taken when it was."""
        when = self.time_of(step, own=True)
        if when is None:
            return ""
        first, after = (int(np.searchsorted(self.times, when, side)) for side in ("left", "right"))
        if first not in self._own_parts:
            names = {os.path.basename(self.steps[place].rstrip("/")) for place in range(first, after) if place not in self.untimed}
            self._own_parts[first] = own_parts(names) if len(names) > 1 else {}
        return self._own_parts[first].get(os.path.basename(step.rstrip("/")), "")

    def nearest(self, when):
        """The image nearest in time to ``when`` (seconds), None without times."""
        if when is None or self.times is None or not self.exact:
            return None
        near = on_either_side(self.times, when, self.untimed)
        return self.steps[min(near, key=lambda place: abs(self.times[place] - when))]


def by_names(files):
    """The Series of ``files`` as their names have it, or None where these do not
    say when each was taken, and at what time of its day."""
    times = [observation_time(None, path) for path in files]
    if None in times or not any(when.hour or when.minute or when.second for when in times):
        return None
    megahertz = [name_frequency(path) for path in files]
    return Series([
        Frame(path, when, at and 1e6 * at) for path, when, at in zip(files, times, megahertz)
    ])


def _much_the_same(what, was):
    """Whether two Of have one region, but for a tenth of a pixel: the images of a
    series can be turned, or scaled, by next to nothing against one another."""
    if None in (what, was) or not (what.region and was.region) or not (what.turned and was.turned):
        return False
    (x1, y1, x2, y2), turn = was.region.corners, abs(what.region.angle - was.region.angle)
    off = max(abs(one - other) for one, other in zip(what.region.corners, was.region.corners))
    return what._replace(region=was.region) == was and off + math.hypot(x2 - x1, y2 - y1) / 2 * math.radians(turn) < 0.1


class PaneTimeline(QObject):
    """The timeline of ``pane``: its ``strip``, and the ``steps`` along it,
    the images at the frequency of the one on screen by the time they were
    taken (as the file list has them, until their headers are read). Of
    images without a frequency they are all, but beside a composite those of
    the instrument, or the wavelength, of that one: the others of each time are
    in it. While the pane shows a cube of times, or any cube with no image
    beside it, they are the numbers of its planes."""

    changed = pyqtSignal()  # another image is on screen, or there are others along it
    measured = pyqtSignal()  # more of the curve is known
    # From threads: (which reading of the headers it is, their Series, which files are still
    # being written, file -> its file_signature of those read), and (the files looked at, that
    # of each, how many seconds it took)
    _read = pyqtSignal(object, object, object, object)
    _few_read = pyqtSignal(object, object)  # (which reading it is, what _read_few found)
    _named = pyqtSignal(object, object)  # (which reading, the Series by_names)
    _few_times = pyqtSignal(object, object)  # (which reading, place -> the time of a few)
    _looked = pyqtSignal(object, object, float)
    _folders_found = pyqtSignal(object, object)  # (what they were asked for as, companions.folders_beside)

    def __init__(self, pane):
        super().__init__(pane)
        self._pane = pane
        self._files = []  # the pane's file list, as last seen
        self._series = None  # of those files, or those before them, None until read
        self._along = None  # till then the Frame.grid of those that go along with the Sun's rotation
        self._along_left = set()  # those of them that the pane has gone on from
        self._signed = {}  # absolute path -> the file_signature of what was read of it
        self._opened = None  # that of the image the pane has read
        self._tried = None  # that of the last one shown because it was written again
        self._found = set()  # files found to be written again since
        self._anew = set()  # and those whose headers are to be read again
        self._reading = self._look = None  # what stands for the reading of headers, and the look at the files, under way
        self._look_took = 0.0  # seconds, the last
        self._look_soon = QTimer(self, singleShot=True)
        self._look_soon.timeout.connect(self._look_at_files)
        self._growing = set()  # those not all there yet
        self._growing_soon = QTimer(self, singleShot=True, interval=GROWING_MS)
        self._growing_soon.timeout.connect(self._read_series)
        self._lines = {}  # (frequency, origin) -> Line
        self._by_names = self._between = None  # till the headers are read: the Series by_names, or a Line between a few
        self._line = None  # the one on the track
        self._ordered = None, False  # (a Line, its own_order)
        self._frequency = self._origin = None  # and what it is of
        self._with_composite = False  # whether the pane had a composite on screen then
        self._cube = None  # the cube whose planes are on the track: (its file, how many it has)
        self._on_track = []  # the steps the strip was given
        # [whether there are images beside the one just read, _folders where there are none], till its folder is listed
        self._beside = None
        self._looking = None  # the thread that finds that out while it is read, and its list
        self._folders, self._folders_asked = [], None  # [(MHz, folder)] of other frequencies, beside the images' own
        self._elsewhere = {}  # image of one of those -> when it was taken, in seconds
        self._player = None
        self._hovered, self._seen = -1, False  # the place under the mouse, and whether its picture is shown
        self.written = 0  # how often its files were written anew
        self._read.connect(self._take_series, Qt.QueuedConnection)
        self._few_read.connect(self._take_few, Qt.QueuedConnection)
        self._named.connect(self._take_names, Qt.QueuedConnection)
        self._few_times.connect(self._take_few_times, Qt.QueuedConnection)
        self._looked.connect(self._take_look, Qt.QueuedConnection)
        self._folders_found.connect(self._take_folders, Qt.QueuedConnection)
        name = saved(*CURVE)
        self.quantity = name if name in CURVES else CURVE[1]  # what the curve is of the images (CURVES)
        self._by_region = saved(*OF_REGION)
        scaling = saved(*SCALING)
        self._scaling = scaling if scaling in [name for name, *_said in SCALINGS] else SCALING[1]
        self._of = None  # what the curve is of
        self._region_was = None  # (its key, how often it was changed) of the region it is of
        self._peaks_asked = False  # they are wanted while the strip is hidden, too
        self._kelvin = False  # and whether it is in K, as the pane has its images turned to that
        self.unit = ""  # of the curve
        self._curve = LightCurve(self)
        self._curve.grown.connect(self._show_curve)
        self._measure_soon = QTimer(self, singleShot=True, interval=MEASURE_MS)
        self._measure_soon.timeout.connect(self._measure)
        self._watch = FolderWatch(self)
        self._watch.changed.connect(lambda: pane.refresh_file_list())
        self._watch.changed.connect(lambda: self._look_in(LOOK_REST * self._look_took))
        self._away = ""  # why there is nothing new in the folder that is followed: it "is not there", say
        self._to_follow = False  # (as a session has it, once there is a folder)
        self._newest_after = None  # the image on screen, while a newer one is to be shown after it
        self._outlived = None  # or, where its file is gone, those there were with it: any other is newer
        self._brought = None  # the newer one that the pane is on its way to
        self._newest_soon = QTimer(self, singleShot=True, interval=300)
        self._newest_soon.timeout.connect(self.show_newest)
        self._composite = CompositeFollowing(self, pane)

        self.strip = strip = TimelineStrip(SPEEDS, pane.place_of_page("strip"))
        strip.setProperty(APART, True)
        strip.play_asked.connect(lambda: self._player.toggle())
        strip.fps_chosen.connect(lambda fps: self._player.set_fps(fps))
        strip.frequency_stepped.connect(self.step_frequency)
        strip.place_asked.connect(lambda: pane.find_image())
        strip.appeared.connect(self._measure_soon.start)
        strip.vanished.connect(self._curve.rest)
        track = strip.track
        track.went_to.connect(lambda place: self._player.go_to(pane, self.steps[place]))
        track.dragged.connect(lambda place: self._player.scrub(pane, self.steps[place]))
        track.let_go.connect(lambda place: self._player.let_go(pane, self.steps[place]))
        track.wheeled.connect(lambda way: self._player.step_along(pane, way))
        track.part_marked.connect(self._mark_part)
        track.hovered.connect(self._look_at)
        pictures.made.connect(self._picture_made)
        strip.more_button.setMenu(self._build_menu())
        strip.set_scaling(self._scaling)

    # ---------------------------------------------- what a player asks for
    @property
    def steps(self):
        """The images there are to play, as the pane's file list has them, or
        the numbers of the planes, in their order."""
        return self._files if self._line is None else self._line.steps

    @property
    def along_planes(self):
        """Whether they are the planes of the cube the pane shows."""
        return self._cube is not None

    @property
    def own_order(self):
        """Whether the image before or after one is another here than in the
        file list, which has them by name and at every frequency. (An image alone
        at its frequency has none here: from that the list goes on.)"""
        if self._line is None or self._line is not self._ordered[0]:
            line, series = self._line, self._series
            listed = self._files if series is None or self.along_planes else [
                frame.path for frame in series.frames if not frame.error and frame.path not in self._growing
            ]
            self._ordered = line, line is not None and len(line.steps) > 1 and line.steps != listed
        return self._ordered[1]

    def place(self, step):
        """Where an image is among them, or -1."""
        return self._pane.place_in_list(step) if self._line is None else self._line.places.get(step, -1)

    def place_on_screen(self):
        """Where the image on screen is among them, or -1."""
        if self._line is None:
            return self._pane.place_on_screen()  # (known: nothing to look up)
        step = self._on_screen()
        return -1 if step is None else self.place(step)

    def time_of(self, step, own=False):
        """When an image was taken, in seconds, or None (see Line.time_of)."""
        return None if self._line is None else self._line.time_of(step, own)

    def clock_of(self, step):
        """The time of the day of an image with the digits of the strip, "" if that is not known."""
        when = self.time_of(step, own=True)
        return "" if when is None else time_text(when, self.strip.track.decimals)

    def own_part(self, step):
        """What the name of an image has that tells it from the others of its time, at one
        frequency (one observation, cleaned in several ways); "" of one that is alone at its time."""
        return "" if self._line is None or self.along_planes else self._line.own_part(step)

    def nearest(self, when):
        """The image nearest in time to ``when`` (seconds), None without times."""
        return None if self._line is None else self._line.nearest(when)

    def name_of(self, step):
        """What is said for an image along the track: its time, of a channel its
        frequency, or its number."""
        place = self.place(step)
        return self.strip.when_text(place) if self.strip.has_name(place) else f"{self.kind} {place + 1:,}"

    @property
    def has_all_planes(self):
        """Whether the planes of a cube are along it, all of them in their order."""
        return self.along_planes and list(self.steps) == list(range(self._pane.plane_count))

    @property
    def kind(self):
        """What one of those along it is called: "image", or of a cube of one time
        "channel", or "plane"."""
        planes = self._pane.planes()
        return "image" if planes.in_time or not self.along_planes else planes.kind.lower()

    def places_of(self, part):
        """The places here of the images ``part`` (first, last) of a series,
        the lower one first. For images at another frequency, of the folder or
        of one beside it: those nearest to them in time, for a part marked on
        one frequency is the same time at any. None if it is nowhere here."""
        if part is None:
            return None
        places = sorted(self.place(step) for step in part)
        if places[0] >= 0:
            return tuple(places)
        times = [self._when(step) for step in part]
        if self._line is None or self._line.times is None or None in times:
            return None
        first, last = sorted(self._line.places[self._line.nearest(when)] for when in times)
        if first == last:  # (the images here are further apart than that)
            first, last = max(0, first - 1), min(len(self.steps) - 1, last + 1)
        return first, last

    def _when(self, step):
        """When the image ``step`` was taken, in seconds: one of the folder, or
        of that of another frequency. None if that is not known."""
        when = self._in_folder(step)[0]
        if when is None and isinstance(step, str) and os.path.dirname(step) in (folder for _mhz, folder in self._folders):
            if step not in self._elsewhere:
                time = HERE.frames([step])[0].time
                self._elsewhere[step] = time and (time - EPOCH).total_seconds()
            when = self._elsewhere[step]
        return when

    def _in_folder(self, step):
        """(when an image of the folder was taken, in seconds, its frequency
        in Hz), whichever it is, with None for what is not known."""
        index = None if self._series is None or isinstance(step, int) else self._series.index_of(step)
        if index is None:
            return None, None
        time = self._series.frames[index].time
        return time and (time - EPOCH).total_seconds(), self._series.frequency_of(index)

    # ------------------------------------------- beside those of another pane
    def beside(self, other, step, turn, left, twice):
        """The image here that goes with the image ``step`` of the timeline
        ``other``, which was at the frequency ``left`` before: the nearest to
        it in time. It is ``turn``, whose turn it is by the order of the files
        (at their end the one on screen), where the time does not tell:

        - it is not known, or the images were taken at other times altogether:
          two bursts side by side;
        - several here are of that time: the rounds of a calibration;
        - ``other`` goes on to another frequency, and here there are several;
        - both go through one series, and would show each image ``twice``: they
          stay as far apart in it as they are."""
        when, frequency = other._in_folder(step)
        if when is None:
            when = other.time_of(step)
        near = self.nearest(when)
        if near is None or (frequency != left and len(self.frequencies) > 1):
            return turn
        mine, theirs = self._line.times, other._line and other._line.times
        first, last = (when, when) if theirs is None else (theirs[0], theirs[-1])
        if mine[-1] < first or last < mine[0]:
            return turn
        if twice and (self._cube == other._cube if isinstance(step, int) else step in self._line.places):
            return turn
        return turn if self.time_of(turn) == self.time_of(near) else near

    @property
    def frequency(self):
        """What the images along it were taken at, in Hz, or None."""
        return self._frequency

    @property
    def of_one_kind(self):
        """Whether they are the images at one frequency, or of one instrument."""
        return self._frequency is not None or self._origin is not None

    @property
    def what(self):
        """What the curve is of (light_curve.Of), None while there is none."""
        return self._of

    @property
    def chosen(self):
        """What the user has measured of the images: the same after a step, another once
        the region, or what is shown of the images, was changed."""
        settings = self._of and self._of.settings
        return self._region_was, settings and (settings.stokes, settings.threshold, settings.sun_radius)

    @property
    def curve_words(self):
        """What the curve shows, and of what: ("Peak", "whole image")."""
        return QUANTITIES[self.quantity].label, self._region_name()

    @property
    def scaling(self):
        """How the curve is drawn, one of SCALINGS."""
        return self._scaling

    @property
    def measures(self):
        """Whether the images are measured, or will be, for the curve."""
        return self._of is not None and not self._curve.of(self._of, self.steps).done.all()

    @property
    def highest_word(self):
        """What the highest point of the curve is called."""
        return "Brightest" if self.quantity == "max" else "Highest"

    @property
    def left_out(self):
        """What to say of each file of the list that has no place here."""
        frames = () if self._series is None or self.along_planes else self._series.frames
        return [
            f"{os.path.basename(frame.path.rstrip('/'))}: {frame.error}"
            for frame in frames if frame.error and frame.path not in self._growing
        ]

    # ---------------------------------------------------- the images there are
    def join(self, player):
        """The pane is in a page now, whose player plays its images."""
        self._player = player
        player.changed.connect(self._show_player)
        player.moved.connect(self._images_move)
        self._show_player()

    def close(self):
        """The pane is closed."""
        self._files, self._reading, self._folders_asked = [], None, None
        for timer in (self._measure_soon, self._growing_soon, self._newest_soon, self._look_soon):
            timer.stop()
        self._watch.stop()
        self._pane.one_range.close()
        self._composite.close()
        self._curve.forget()

    def look_beside(self, path):
        """The pane is to open ``path``: whether there are more images beside
        it, or folders of other frequencies, is found out meanwhile, on a
        thread. None: it did not open."""
        self._beside = self._looking = None
        if path is None:
            return
        beside = []

        def look():
            try:
                more = more_beside(path)
                beside.extend((more, [] if more else folders_beside(path)))
            except OSError:
                pass  # (listing the folder will tell)

        thread = threading.Thread(target=look, name="look-beside", daemon=True)
        self._looking = thread, beside
        thread.start()

    def make_room(self):
        """The image to open is read, its planes with it, and drawn next: in the
        room the strip will leave it once its folder is listed, so that it is
        drawn once."""
        if self._looking is not None:
            # (from here on it counts: till now there was the image before)
            (thread, self._beside), self._looking = self._looking, None
            thread.join(BESIDE_S)
        if self._find_cube():
            self._arrange()
        elif self.along_planes:
            self.show_place()  # (each channel has a line of its own)
        if self._beside and self._player is not None:
            self._pane.page.refresh_timelines()

    def show_place(self):
        """The file list, or the image on screen, may be another."""
        pane = self._pane
        if pane._file_list is not self._files:
            self._take_files()
        step = self._on_screen()
        if step != self._newest_after:
            # (one that was brought is followed by what came while it was on its way)
            self._newest_after = step if step is not None and step == self._brought else None
            self._brought = None
            if step is not None:
                self._outlived = None  # (the user went to one that is there, or a newer was brought)
            if self.newer():
                self._newest_soon.start()
        if self._line is not None and step is not None and step not in self._line.places:
            self._arrange()  # (it is at another frequency)
        self.strip.set_current(self.place_on_screen())
        self._show_base()
        if not self.strip.playing:  # (as long as images play they stay as they were when that began)
            pane.refresh_step_buttons()
        if len(self._files) == 1 and not self.along_planes and self._player is not None:
            pane.page.refresh_timelines()  # (one goes to the last that is left of a folder, and no further)
        self.changed.emit()

    def _show_base(self):
        """Where the image stands that is taken away from the one on screen."""
        pane, step, path = self._pane, self._on_screen(), ""
        if pane.difference is not None and isinstance(step, str) and pane._known_beside(step):
            against = pane._against(step, pane.plane, ahead=True)
            path = against.path if against is not None else ""
        self.strip.track.set_base(self.place(path) if path else -1)

    def take_planes(self, signature):
        """The pane has read another image, or plane, and draws it next. The
        ``signature`` (file_signature) is that of its file, None for a copy
        in another view of one read before."""
        if signature is not None:
            self._opened = signature
            if self._signed.get(signature[0], signature) != signature:  # (it was written again)
                self._signed[signature[0]] = signature
                self._found.update(path for path in self._files if os.path.abspath(path) == signature[0])
                self._look_in(0)  # (others were too, perhaps)
        self.make_room()

    def _find_cube(self):
        """Whether the planes of the cube shown are gone through, or the
        images beside it. Returns whether that is another cube, or none any
        more."""
        planes, before = self._pane.planes(), self._cube
        through = planes.in_time or (len(planes) > 1 and not self._others)
        self._cube = (self._pane.source_path(), len(planes)) if through else None
        if self._cube == before:
            return False
        if self._player is not None and self._player.part is not None and isinstance(self._player.part[0], int):
            self._player.set_part(None)  # (it was of the planes of another)
        return True

    def _on_screen(self):
        """The image on screen, as the file list has it, or the number of the
        plane; or None."""
        pane = self._pane
        if self.along_planes:
            return pane.plane if pane.passing is None else pane.passing.step
        return self._file_at(pane.place_on_screen())

    def _file_at(self, place):
        return self._files[place] if 0 <= place < len(self._files) else None

    def time_on_screen(self):
        """When the image on screen was taken, as the strip has it, or ""."""
        place = self.place_on_screen()
        return self.strip.when_text(place) if self.strip.timed and place >= 0 and self.strip.has_name(place) else ""

    def own_name(self):
        """What the pane's own image is called along the track, whichever is on
        screen: its time, or its number; "" if it is not there."""
        pane = self._pane
        step = pane.plane if self.along_planes else self._file_at(pane._file_list_index)
        return self.name_of(step) if self.place(step) >= 0 else ""

    def _take_files(self):
        """There are other files: what their headers say is read on a thread.
        Till then they are in the order of the list, unless only some came or
        went."""
        was_there, last = self.strip_wanted, self._last_on_screen()
        pane, beside, self._beside = self._pane, self._beside, None
        before, self._files = self._files, pane._file_list
        if self.following and (pane._is_remote_mode or (pane._file_base_dir,) != self._watch.folders):
            self._follow_it(False)
        elif self.following and last and last not in self._files and not os.path.exists(last):
            self._outlived = frozenset(before)  # (as when a new run empties its folder)
        if self._to_follow and pane._can_look_again():
            self._to_follow = False
            self._follow_it(True)
        others = self._find_cube()
        if was_there and self._awaits_folder() and not self.along_planes:
            self._beside = [True, []]  # (the strip stays till it is known what else is there)
        self._reading = None
        if self._series is None or set(before).isdisjoint(self._files):
            self._series, self._along, self._lines, others = None, None, {}, True
            self._signed, self._found, self._anew = {}, set(), set()
            self._by_names = by_names(self._files) if 1 < len(self._files) <= NAMES_AT_ONCE else None
            self._between = None
        self._look_for_folders(beside[1] if beside else ())
        if others:
            self._arrange()
        if pane._is_remote_mode:
            if len(self._files) > 1:
                self._ask_for_few()
        elif len(self._files) > 1 or self._series is not None or self._files and (
            self._folders or self._outlived or self._filter()
        ):  # (of several one may be left, or none; or each frequency has one, or it is a new one, or all a filter leaves)
            self._read_series()

    def _last_on_screen(self):
        """The last file on the strip, if it is the one on screen, else ""."""
        steps = self._on_track
        return steps[-1] if steps and not self.along_planes and self.strip.track.current == len(steps) - 1 else ""

    def _awaits_folder(self):
        """Whether the folder of the image is being listed, on a server."""
        return self._pane._is_remote_mode and self._pane.folder_awaited and not self._files

    def _ask_for_few(self):
        """Of images on a server no more headers are read than it takes to know
        whether they go along with the Sun's rotation."""
        from ..remote.remote_files import RemoteFiles

        window, at = self._pane.window(), self._pane.place_on_screen()
        connection = getattr(window, "remote_connection", None)
        if self._along is not None or at < 0 or connection is None or not self._frame_on_screen().seen:
            return
        remote = RemoteFiles(connection, window.remote_cache)
        self._reading = object()

        def frames(paths):
            return [header_frame(path, header) for path, header in remote.headers(paths).items() if header]

        threading.Thread(
            target=self._read_few, args=(self._reading, self._files, at, frames), name="read-few-headers", daemon=True
        ).start()

    def _read_few(self, reading, files, at, frames):
        """On a thread: whether the images go along with the Sun's rotation, by
        that at the place ``at`` of the ``files``, those beside it, and the first,
        the middle and the last. ``frames`` gives the Frames of some."""
        try:
            few = [place for place in sorted({at - 1, at, at + 1, 0, len(files) // 2, len(files) - 1}) if 0 <= place < len(files)]
            found = frames([files[place] for place in few])
            if len(found) == len(few) and len({frame.frequency for frame in found}) == 1 and not sip.isdeleted(self):
                self._few_times.emit(reading, dict(zip(few, (frame.time for frame in found))))
            own = next((frame for frame in found if frame.path == files[at]), None)
            if own is None or not own.seen:
                return
            along = turn_along([frame for frame in found if same_places(frame.grid, own.grid, along=True)])
        except Exception as e:  # (the server is gone, say)
            logger.info(f"It is not known whether the images follow the Sun's rotation: {e}")
            return
        if along and not sip.isdeleted(self):
            self._few_read.emit(reading, own.grid)

    def _take_few(self, reading, grid):
        if reading is self._reading:
            self._along = grid
            self._pane.curtain.series_known()

    def _take_names(self, reading, named):
        if reading is self._reading and self._series is None and named is not None:
            self._by_names = named
            self._arrange()

    def _take_few_times(self, reading, times):
        if reading is self._reading and self._series is None and self._line is None:
            self._between = Line.between(self._files, times)
            if self._between is not None:
                self._arrange()

    def _read_series(self):
        # (of the files known already nothing is asked again)
        out = self._growing | self._anew
        known = {} if self._series is None else {
            frame.path: frame for frame in self._series.frames if not frame.error and frame.path not in out
        }
        self._reading, at = object(), -1 if known else self._pane.place_on_screen()
        threading.Thread(
            target=self._read_headers, args=(self._reading, self._files, known, at), name="read-series", daemon=True
        ).start()

    def _read_headers(self, reading, files, known, at):
        """On a thread: the Series of ``files``, ``known`` having the frames of
        some of them. That of the place ``at`` is on screen (-1: none is)."""
        if not known and len(files) > NAMES_AT_ONCE and not sip.isdeleted(self):
            self._named.emit(reading, by_names(files))
        if 0 <= at < len(files) and not is_casa_image(files[at]):  # (all of them can take a while)
            self._read_few(
                reading, files, at, lambda paths: [read_frame(path) for path in paths if not is_casa_image(path)]
            )
        new = [path for path in files if path not in known]

        def cancelled():
            return self._reading is not reading

        try:
            signed = signatures(new, cancelled)
            growing = {path for path in new if still_being_written(path)}
            # (a process stays free, for the pictures of the images)
            frames = read_frames(new, max(1, WORKERS - 1), cancelled=cancelled, signed=signed)
            read = dict(zip(new, frames))
            series = Series([known.get(path) or read[path] for path in files])
        except Exception:
            logger.exception("The headers of the images could not be read")
            return
        if not sip.isdeleted(self):
            self._read.emit(reading, series, growing, dict(zip(new, signed)))

    def _take_series(self, reading, series, growing, signed):
        if reading is not self._reading:
            return  # (others are being read by now)
        last = (self._series is not None or self.along_planes) and self.place_on_screen() == len(self.steps) - 1
        self._series, self._growing, self._lines = series, growing, {}
        self._by_names = self._between = None
        self._signed.update((one[0], one) for one in signed.values() if one is not None)
        self._anew = (self._anew - set(signed)).intersection(self._files)
        self._pane.know_beside(self._files, series)
        self._pane.curtain.series_known()
        if growing:
            self._growing_soon.start()
        self._arrange()
        if last and self.following:
            self._newest_after = self._on_screen()
        self.show_newest()
        self._pane.content_changed.emit()

    @property
    def growing(self):
        """The files, as the file list has them, that are not all there yet."""
        return self._growing

    # -------------------------------------- files written again under their names
    @property
    def outdated(self):
        """Whether the file of the pane's image was written again since the
        pane has read it."""
        opened = self._opened
        return opened is not None and self._signed.get(opened[0], opened) != opened

    @property
    def opened(self):
        """The file_signature of the file of the pane's image, as it was when the pane
        has read it. None if it was only converted."""
        opened = self._opened
        own = opened is not None and opened[0] == os.path.abspath(self._pane.source_path())
        return opened if own else None

    def _plays(self):
        """Whether its images are played."""
        return self._player is not None and self._player.playing and self._pane in self._player.panes()

    def _look_in(self, seconds):
        """Look at the files in so long, unless that comes sooner."""
        if not 0 <= self._look_soon.remainingTime() <= 1000 * seconds:
            self._look_soon.start(round(1000 * seconds))

    def _look_at_files(self):
        """Whether the files still hold what was read of them is found out
        on a thread."""
        found, self._found = self._found, set()
        if found:
            self._take_anew(found)
        if self._look is not None or self._series is None:
            return
        files = self._look = self._files

        def look():
            began = time.monotonic()
            found = signatures(files, cancelled=lambda: self._files is not files)
            if not sip.isdeleted(self):
                self._looked.emit(files, found, time.monotonic() - began)

        threading.Thread(target=look, name="look-at-files", daemon=True).start()

    def _take_look(self, files, found, seconds):
        self._look, self._look_took = None, seconds
        others = {
            path: now for path, now in zip(files, found)
            if now is not None and self._signed.get(now[0], now) != now and path not in self._growing
        }
        if others and files is self._files:
            self._signed.update((now[0], now) for now in others.values())
            self._take_anew(set(others))
        if self.following or self._plays():
            self.show_newest()
            self._look_in(max(LOOK_S, LOOK_REST * seconds))

    def _take_anew(self, paths):
        """The files ``paths`` hold others than they did: what was made of
        them is made again."""
        self._anew |= paths
        self.written += 1
        self._curve.forget(paths)
        pictures.forget_files(paths)
        self._player.steps_changed(self._pane)  # (the titles are of those before)
        self._read_series()

    def _arrange(self):
        """Have the images at the frequency of the one on screen on the
        track, or the planes of the cube."""
        series, step = self._series, self._on_screen()
        before = self._frequency
        self._frequency = self._origin = None
        self._with_composite = self._pane.composite_is_on()
        if self.along_planes:
            self._line = Line(*self._pane.planes().series_of(step))
        elif series is None:
            self._line = self._between if self._by_names is None else self._line_by_names(step)
        else:
            index = None if step is None else series.index_of(step)
            if index is None or series.frames[index].error:
                # (the filter leaves that out, or its file is gone: those at its frequency, if there are any)
                index = next(iter(series.times(before) or series.times()), None)
            self._frequency = None if index is None else series.frequency_of(index)
            if index is not None and self._frequency is None and self._with_composite:
                self._origin = series.frames[index].origin or None
            self._line = self._line_at(self._frequency, self._origin)
        self._show_track()
        self._show_frequencies()

    def _line_by_names(self, step):
        """The images by the times in their names, at the frequency of the one on
        screen, whose header says how far off the names are. So they stand where
        they are on the track from the first moment, while the headers are read."""
        named, pane = self._by_names, self._pane
        index = named.index_of(step) if step is not None else None
        line = Line.of_series(named, None if index is None else named.frequency_of(index))
        if index is not None and step == pane.source_path():
            seen = observation_time(pane.current_header, step)
            line.times = line.times + (seen - named.frames[index].time).total_seconds()
        return line

    def _line_at(self, frequency, origin=None):
        of, series = (frequency, origin), self._series
        if of not in self._lines:
            if origin is not None:
                series = Series([frame for frame in series.frames if frame.origin == origin])
            self._lines[of] = Line.of_series(series, frequency, self._growing)
        return self._lines[of]

    def _show_track(self):
        """The track is of other images."""
        line, name = self._line, None
        if self.along_planes:
            planes, steps = self._pane.planes(), self.steps
            timeless = f"{self.kind}s of the cube"
            if planes[steps[0]].value and not planes.in_time:
                timeless, name = self.kind, lambda place: planes[steps[place]].value
        elif not self.steps and self._filter():
            timeless = "none"
        elif line is not None and line.exact:
            timeless = "without times"
        elif self.on_server:
            timeless = "on a server"
        else:  # (of few images they are known at once)
            timeless = "reading the times…" if len(self.steps) >= MANY else " "
        track, before, self._on_track = self.strip.track, self._on_track, self.steps
        digits = self.strip.decimals
        marked_from = -1 if track.marking is None else self.place(before[track.marking])
        self.strip.set_series(
            len(self.steps), line and line.times, line.gaps if line else (), timeless, not line or line.exact, name,
            self._alone(), line.untimed if line else (),
        )
        if marked_from >= 0:
            track.marking = marked_from
        self.strip.set_left_out(self.left_out)
        self.strip.set_current(self.place_on_screen())
        self._show_base()
        if self._player is not None:
            self._player.steps_changed(self._pane)
            self._pane.page.series_changed()
            if self.strip.decimals != digits:
                self._pane.digits_changed()
        self._show_player()
        self.renew_curve()
        track.look_again()
        self.changed.emit()

    def _alone(self):
        """What the strip says of an image that has none beside it in time. (It is
        there for that of another pane, or for the other frequencies.)"""
        if self._awaits_folder():
            return f"Listing {self._pane._folder_name()}…"
        chosen = self._filter()
        if chosen and not self.steps:
            return none_left(chosen)
        if len(self.steps) != 1 or self.along_planes:
            return ""
        if chosen:
            return f"The only image {how_chosen(chosen)}"  # (its folder can have others)
        if not self.strip_wanted:
            return "The only image in its folder"
        at = self.frequency_choices()[1]
        return f"The only image at {self.frequency_names()[at]}" if at >= 0 else ""

    def _filter(self):
        """The filter that says which files of the folder are gone through, "" for all
        (or where there is no folder: nothing is open, or its server is not connected)."""
        pane = self._pane
        listed = pane.current_image_data is not None and not pane._folder_unlisted
        return pane.files_chosen() if listed and not self.along_planes else ""

    @property
    def _others(self):
        """Whether there are images beside the one shown: as its folder is
        listed (one is enough where that shown is gone from there), or,
        while it opens, as was found out meanwhile."""
        if self._beside:
            return self._beside[0]
        return len(self._files) > 1 or (len(self._files) == 1 and self._pane.place_on_screen() < 0)

    @property
    def wanted(self):
        """Whether there are images to go through."""
        return self.along_planes or self._others

    @property
    def strip_wanted(self):
        """Whether the strip is there, and the page Time: for those, or where the folder
        has one image alone for the other frequencies, each of which has a folder, or
        while a filter leaves out all others: with the strip went what undoes that."""
        return self.wanted or bool(self._beside[1] if self._beside else self._folders or self._filter())

    @property
    def on_server(self):
        """Whether the images are on a server: only the one shown is here,
        with all its planes."""
        return self._pane._is_remote_mode and not self.along_planes

    # ------------------------------------------------- following the folder
    @property
    def following(self):
        return bool(self._watch.folders)

    def follow(self, on):
        """Images written into the folder come onto the track as they are
        whole, and are shown while the last one is on screen; so do those of
        the panes that step with this one, each its own folder's."""
        for pane in (self._pane, *self._pane.page.sync.stepping_with(self._pane)):
            pane.timeline._follow_it(on)
        folder = self._pane._folder_name()
        self._pane.show_status_message(
            f"Images written into {folder} are added as they come, and shown while the last one is on screen"
            if on else f"{folder} is not followed any more"
        )

    def _follow_it(self, on):
        self._newest_after = self._outlived = self._brought = None
        self._away = ""
        if on:
            self._watch.watch(self._pane._file_base_dir)
            self._pane.refresh_file_list()
            self._look_at_files()
        else:
            self._watch.stop()
        self._composite.renew()
        self._say_note()
        self._pane.show_time_page()

    def folder_looked_at(self, why_not):
        """The folder was listed again, or could not be: ``why_not`` ("is not there"). One that is
        followed is followed on: it may be on a disk of the network, which comes back."""
        if not self.following:
            return
        if not why_not and (self._away or self._watch.lost):  # (one made anew at once was never seen to be away)
            self._watch.look_again()
        if why_not == self._away:
            return
        self._away, folder = why_not, self._pane._folder_name()
        if why_not:
            said = f"The folder {folder} {why_not} at the moment: images written into it are added once it is back"
        else:
            said = f"The folder {folder} is back: images written into it are added as they come"
        self._say_note()
        if self._pane.isVisible():  # (it comes by itself: of a tab behind it would stand over what is said of the one in front)
            self._pane.show_status_message(said)

    def newer(self):
        """The images that came after that on screen, and are to be shown after
        it: none once the user has gone elsewhere, all that came since if its
        file is gone."""
        if self._outlived is not None:
            return [step for step in self.steps if step not in self._outlived]
        return [] if self._newest_after is None else self.steps[self.place(self._newest_after) + 1 :]

    def show_newest(self):
        """The last image, if one came after that on screen (with a composite,
        the last whose other images are there), or this one as it was written
        again: once nothing is under way."""
        newer = self.newer()
        again = not newer and self._is_whole_again()
        if not (newer or again) or self._player.playing:
            return
        if not is_free():
            self._newest_soon.start()
        elif again:
            self._tried = self._signed[self._opened[0]]
            self._player.go_to(self._pane, self._on_screen())
        else:
            step = self._composite.newest(newer)
            if step is not None:
                self._brought = step
                self._player.go_to(self._pane, step)

    def _is_whole_again(self):
        """Whether the image on screen was written again in the folder that is
        followed, is all there, and was not tried yet."""
        if not (self.following and self.outdated) or self._pane.passing is not None:
            return False
        here = self._on_screen()
        return self._signed[self._opened[0]] != self._tried and here not in self._anew and self.place(here) >= 0

    # ------------------------------------------------------ the light curve
    def redrawn(self):
        """The pane was drawn anew."""
        if self._frequency is None and self._with_composite != self._pane.composite_is_on():
            self._arrange()
        self._pane.one_range.follow()
        self.renew_curve()
        self._composite.renew()

    def renew_curve(self):
        """The curve may be of something else now: of other images, or of
        these shown another way (another Stokes), or of another region."""
        what, kelvin, region = self._what_it_is_of(), self._pane.converted_to()[1] == "k", self._region()[0]
        known, self._region_was = self._region_was, region and (region.key, region.changes)
        if known == self._region_was and _much_the_same(what, self._of):
            what = self._of
        if what != self._of or kelvin != self._kelvin or self.strip.track.values is None:
            self._of, self._kelvin = what, kelvin
            self._curve.rest()
            self._show_curve()
            self._measure_soon.start()
        else:
            self._show_caption()  # (a difference is shown now, or none)
            self._show_base()
            if self._hovered >= 0:
                self._show_bubble()  # (in the look of the images now)
            if what is not None and not (self._curve.measuring or self._curve.of(what, self.steps).done.all()):
                self._measure_soon.start()  # (some were left)

    def _what_it_is_of(self, planes=None):
        """The light_curve.Of of the curve, None while there is nothing to measure;
        or of the ``planes`` (their numbers) of the cube on screen."""
        pane = self._pane
        if planes is None and self.along_planes:
            planes = self.steps
        if self._series is None and planes is None or pane.current_image_data is None:
            return None
        reading, usual = pane.reading(), Settings()
        settings = Settings(
            reading.stokes, reading.threshold, reading.rms_box if uses_rms(reading.stokes) else usual.rms_box,
            reading.sun_radius, reading.target_size,
            plane=reading.plane if planes is None else planes[0],  # (of a cube each in its turn)
            of_planes=reading.of_planes,
        )
        (region, file, view), turned, grid, along = self._region(), False, None, False
        if region is not None:
            corners, angle, middle, along = region.corners, region.angle, self._middle(planes), self.turns_along
            if file is not None:
                along = self.goes_along(file)
                middle = None if along else suns_middle(view.wcs)
            if middle is None:
                grid = self._grid_of(file or (self._on_screen() if planes is None else None))
            else:  # (where it really is: put on the pixels of each image it is a part of one beside that)
                turned, (x, y, width, height, angle) = True, region.exact_box
                x, y = x - middle[0], y - middle[1]
                corners = (x - width / 2, y - height / 2, x + width / 2, y + height / 2)
                corners, angle = tuple(round(value, 4) for value in corners), round(angle, 4)
            region = RegionSpec(region.shape, corners, angle, carried=() if turned else region.carried)
        cube, along = pane.source_path() if planes is not None else "", along and grid is not None
        elsewhere = frozenset()
        if along and self._series is not None:
            elsewhere = self._series.centred_elsewhere(file or self._on_screen())
        return Of(settings, region, self._frequency or self._origin, turned, cube, grid, along, elsewhere)

    def _region(self):
        """The region the curve is of, or None. One that the image on screen has no
        place for, as it was on the last that had one: with that image's file and
        KeptView, else None and None."""
        region = self._pane.selected_region if self._by_region else None
        return region is not None and region.away and before_it_left(region) or (region, None, None)

    @property
    def turns_along(self):
        """Whether the image on screen is one of several that go along with the
        Sun's rotation (series_frames.turn_along): the view, and what is marked
        on it, stay at their pixels."""
        if self._series is not None:
            index = self._series.index_of(self._pane.source_path() or "")
            return index is not None and self._series.turns_along(index)
        if self._along is None:
            return False
        frame = self._frame_on_screen()
        return bool(frame.seen) and same_places(frame.grid, self._along, along=True)

    def goes_along(self, path):
        """Whether the image ``path`` is known to be such a one: by the headers of
        these files, or since it was on screen."""
        index = self._series.index_of(path) if self._series is not None and path else None
        if index is not None:
            return self._series.turns_along(index)
        return path in self._along_left or path == self._pane.source_path() and self.turns_along

    def go_on(self, path, other):
        """How what is marked on the image ``path`` goes on to the ``other``: (whether
        it turns on with the Sun, for one of the two goes along with that; whether
        it stays at its pixels, for both do, side by side)."""
        turns = self.goes_along(path), self.goes_along(other)
        beside = all(turns) and (self._series is None or self._series.side_by_side(path, other))
        return any(turns), bool(path) and (path == other or beside)

    def points_elsewhere(self, path, other):
        """Whether two images in Solar XY are known to have their middles at two
        places, further than a pixel from each other."""
        frames = [self._series.frame_of(one) for one in (path, other)] if self._series is not None else [None]
        if any(frame is None or not frame.pointing for frame in frames):
            return False
        return math.dist(*(frame.pointing for frame in frames)) > min(pixel_sizes(frames[0].grid))

    def leaves_it(self):
        """The pane goes on from the image on screen: from any other it is to come
        back to it the way it went."""
        if self.turns_along:
            self._along_left.update({self._pane.source_path(), self._on_screen()} - {None, ""})

    def _frame_on_screen(self):
        """The Frame of the pane's image, an empty one for a CASA image."""
        path = self._pane.source_path() or ""
        return Frame(path) if not path or is_casa_image(path) else read_frame(path)

    def _grid_of(self, step):
        """What pixels a file has (Frame.grid), None if it is not known."""
        frames = () if self._series is None else self._series.frames
        return next((frame.grid for frame in frames if frame.path == step), None)

    def _middle(self, planes):
        """What the marks on the pane's image are moved with from one image to
        the next (sky_view.marks_map), or to other ``planes`` of it, in its pixels:
        the Sun's middle in Solar XY, else that of the image, if it is turned to
        other coordinates. None: they stay at their pixels."""
        pane, converted = self._pane, self._pane.converted_to()[0] is not None
        if frame_kind(pane) == "solar" and (converted or planes is None) and not self.turns_along:
            return to_pixel(pane, 0, 0)
        nx, ny = pane.current_image_data.shape
        return (nx / 2, ny / 2) if converted else None

    def files_written_anew(self):
        """The files may hold others than they did, and the pane reads its own
        again: what was made of them is made again."""
        pictures.clear()
        self.written += 1
        self._signed = {}
        self._curve.forget()
        self._of = None
        self.renew_curve()
        if self._series is not None:
            self._anew.update(self._files)
            self._read_series()

    def _images_move(self, _pane):
        """While images go by, the processes make pictures of them."""
        self.give_way()

    def give_way(self):
        """The processes have something more urgent to do than the curve."""
        self._curve.rest()
        self._measure_soon.start()

    def peaks(self):
        """(the highest value of each of the ``steps``, of the region the curve
        is of if it is of one; whether it is known by now), None while there
        is nothing to measure."""
        if self._of is None:
            return None
        curve = self._curve.of(self._of, self.steps)
        return curve.values["tb"] if self._in_kelvin() else curve.in_one_unit("max"), curve.done

    def ask_peaks(self, asked):
        """Have them measured, whether the strip shows a curve or not."""
        self._peaks_asked = asked
        if asked:
            self._measure_soon.start()

    def _measure(self):
        if self._of is None or not (self.strip.isVisible() or self._peaks_asked):
            return
        if is_busy() or self._player.playing or self._pane.passing is not None:
            self._measure_soon.start()
        else:
            self._curve.measure(self._of, self.steps, *self._drawn_on(self._of))

    def _drawn_on(self, what):
        """What the region of ``what`` was drawn on, as LightCurve.measure asks for it."""
        (region, file, _view), turned = self._region(), None
        if what.turned and region is not None:
            turned = file or self._pane.imagename, RegionSpec(
                region.shape, region.corners, region.angle, carried=region.carried
            )
        return turned, file or self._on_screen(), self.goes_along

    def measure_too(self, light_curve, steps, planes=False):
        """Have the ``light_curve`` of somebody else measure the images ``steps``, or
        ``planes`` of the one on screen, as the strip's own is. Returns its Curve;
        None while there is nothing to measure."""
        what = self._what_it_is_of(steps if planes else None)
        if what is None:
            return None
        what = what._replace(frequency=tuple(steps))
        light_curve.measure(what, steps, *self._drawn_on(what))
        return light_curve.of(what, steps)

    def _show_curve(self, grown=None):
        """The curve, as far as it is known, and what it is of."""
        curve = None if self._of is None else self._curve.of(self._of, self.steps)
        if grown is not None and grown is not curve:
            return  # (it was asked for before this one)
        if curve is None:  # (their headers are read first, or they are not here)
            self.strip.set_curve(None if self.on_server else np.full(len(self.steps), np.nan), 0.0)
        else:
            values, self.unit = self.values_of(curve)
            times = None if self._line is None else self._line.times
            done = float(curve.done.mean()) if len(curve.done) else 0.0  # (none are left of a folder, say)
            self.strip.set_curve(values, done, standing_out(values, curve.done, times))
        self._show_caption()
        self._say_note()
        self._pane.show_time_page()
        if self._hovered >= 0:
            self._show_bubble()
        self.measured.emit()

    def _show_caption(self):
        """What the curve is of, at its beginning."""
        strip, pane, curve = self.strip, self._pane, None if self._of is None else self._curve.of(self._of, self.steps)
        if self.on_server or not self.steps:
            strip.set_caption("")  # (there is none; a folder's only file may be one still being written)
            return
        (name, of), tip = self.curve_words, CURVES[self.quantity]
        if curve and curve.done.all() and not np.isfinite(strip.track.values).any():
            region, image = pane.selected_region if self._of.region is not None else None, pane.current_image_data
            if region is not None and image is not None and not region.on_image(image.shape):
                of, tip = "the region is off", f"{tip}: the selected region is off these images"
            else:
                of, tip = "cannot be told", f"{tip}: these images do not give it"
        else:
            if self._of is not None and self._of.region is not None:
                tip += "\nThe region stays at its place on the Sun from image to image" if self._of.turned else (
                    "\nThe region has the same pixels in every image; in Solar XY it stays at its place on the Sun"
                )
            if pane.converted_to()[0] is not None:
                tip += (
                    "\nIt is measured in the files' own pixels: turned to this view, as the "
                    "page Measure has this image, the values differ a little"
                )
        if pane.compared is not None:
            of += f", not the {pane.difference_name()}"
            tip += f"\nThe images are measured, not the {pane.difference_name()} on screen"
        elif pane.shown_composite() is not None:
            # (of one frequency at several times it is of all of them; and one of several is called as the strip has it)
            kind = pane.composite.kind
            own = pane.own_name() if kind == "times" else self.frequency_name() if kind == "frequencies" else ""
            own = " · ".join(filter(None, (own or pane.own_label(product=False), pane.own_product())))
            name += f" of {own}"
            tip += f"\nIt is of {own} alone, not of the composite"
        strip.set_caption(f"{name}, {of}", tip)

    def _say_note(self):
        """What else is to say of the images, at the right end over the curve."""
        track, said = self.strip.track, []
        if track.apart:
            count, which = len(track.apart), self.name_of(self.steps[track.apart[0]])
            said.append(f"1 image left out of the scale: {which}" if count == 1 else f"{count:,} images left out of the scale")
        if self.following:
            said.append(f"The folder {self._away} at the moment" if self._away else "New images are shown as they come")
        track.set_note(" · ".join(said))

    def values_of(self, curve):
        """What is shown of a Curve, and its unit: K where the images are turned to
        that (a ratio stays one)."""
        if self.quantity in ("max", "mean", "rms") and self._in_kelvin():
            with np.errstate(divide="ignore", invalid="ignore"):  # (by the beam of each)
                return curve.values[self.quantity] * (curve.values["tb"] / curve.values["max"]), "K"
        return curve.in_one_unit(self.quantity), curve.unit_of(self.quantity)

    def _in_kelvin(self):
        return self._kelvin and self._of is not None and not uses_rms(self._of.settings.stokes)

    def _region_name(self):
        """What of the images is measured, in two or three words."""
        if self._of is None or self._of.region is None:
            return WHOLE
        return self._name_among_regions() or "region"

    def _name_among_regions(self):
        """What the selected region is called where there are others, else ""."""
        region, regions = self._pane.selected_region, self._pane.regions
        if len(regions) < 2 or region not in regions:
            return ""
        return region.name if len(region.name) <= NAME_WIDTH else f"{region.name[:NAME_WIDTH - 1].rstrip()}…"

    def state(self):
        """What its curve shows and whether the folder is followed, as a
        session keeps it."""
        if not (self.wanted or self.following):
            return None
        return {
            "curve": self.quantity, "of_region": self._by_region, "scale": self._scaling, "following": self.following
        }

    def restore(self, state):
        """Show it, once there are images. What is not in ``state`` stays."""
        if state.get("curve") in CURVES:
            self.quantity = state["curve"]
        self._by_region = bool(state.get("of_region", self._by_region))
        if state.get("scale") in [name for name, *_said in SCALINGS]:
            self._scaling = state["scale"]
            self.strip.set_scaling(self._scaling)
        self._to_follow = bool(state.get("following"))

    def _choose_curve(self, name):
        self.quantity = name
        QSettings("SolarViewer", "SolarViewer").setValue(CURVE[0], name)
        self._show_curve()

    def _choose_region(self, on):
        if not on and self._pane.selected_region is None:
            return  # (it is of the whole image as it is: nothing is said of the regions to come)
        self._by_region = on
        QSettings("SolarViewer", "SolarViewer").setValue(OF_REGION[0], on)
        self.renew_curve()

    def _choose_scaling(self, scaling):
        self._scaling = scaling
        QSettings("SolarViewer", "SolarViewer").setValue(SCALING[0], scaling)
        self.strip.set_scaling(scaling)

    # ------------------------------------------------------ under the mouse
    def _look_at(self, place):
        """The mouse is over an image of the track (-1: over none): a bubble
        says which it is, and shows it once there is a picture of it. That is
        the one a click then puts on screen."""
        self._hovered = place
        if place < 0:
            self.strip.hide_bubble()
            self._player.expect(self._pane, [])
        else:
            self._player.about_to_go()
            self._show_bubble()

    def _show_bubble(self):
        place, track = self._hovered, self.strip.track
        step = self.steps[place]
        picture = self._player.expect(self._pane, [step])[0]
        self._seen = picture is not None
        lines = [self.strip.number_text(place)]
        if self.along_planes:
            lines += [self._pane.planes()[step].value] * (not self.strip.named)
        elif not self.strip.timed or track.alike(place):
            lines.append(os.path.basename(step.rstrip("/")))
        if picture is not None and picture.error:
            lines.insert(0, "cannot be read")
        elif track.values is not None and np.isfinite(track.values[place]):
            lines.insert(0, f"{readable_number(track.values[place])} {self.unit}".strip())
        if self.strip.named:
            lines.insert(0, self.strip.when_text(place))
        if place in track.apart:
            lines.append("left out of the curve's scale")
        if place == track.base:
            lines.append("taken away from the others")
        if track.at_highest:
            lines.append("The highest point: a click goes there")
        side = round(Bubble.PICTURE * track.devicePixelRatioF())
        self.strip.show_bubble(place, lines, picture and in_small(picture, side), not self.on_server)

    def _picture_made(self, _job):
        if self._hovered >= 0 and not self._seen:
            self._show_bubble()

    # --------------------------------------------------- what the user does
    def _show_player(self):
        """The buttons as the player is."""
        player, strip = self._player, self.strip
        if player is None:
            return
        playing = player.playing and self._pane in player.panes()
        if playing and not strip.playing:
            strip.track.look_away()  # (the bubble would be in front of the movie)
            self._look_at_files()
        if playing != strip.playing:
            strip.set_playing(playing)
            self._pane.refresh_step_buttons()
        strip.set_playable(player.why_not(self._pane))
        strip.set_fps(player.fps)
        strip.track.set_part(self.places_of(player.part))
        self._pane.show_time_page()

    def mark_part_here(self, on):
        """A part of the images round the one on screen is played, a third of them,
        whose ends can be dragged from there; or all again."""
        if on:
            count = len(self.steps)
            long = max(1, count // 3)
            first = min(max(0, self.place_on_screen() - long // 2), count - 1 - long)
            self._mark_part((first, first + long))
        else:
            self._mark_part(None)

    def mark_part_typed(self, end, text):
        """What was typed for the first (``end`` 0) or the last (1) image of the
        part that is played: a time, a number, or of a channel its frequency."""
        place, ends = self._place_typed(text), list(self.strip.track.part)
        if place < 0:
            self._pane._part_fields.put_back()
            ways = "a time such as 13:27 or " if self.strip.timed else "a frequency in MHz or " if self.strip.named else ""
            self._pane.show_status_message(
                f"“{text}” is none of these {self.kind}s: type {ways}a number from 1 to {len(self.steps):,}"
            )
            return
        ends[end] = place
        if ends[0] == ends[1]:  # (one image is no movie)
            ends[1 - end] += 1 if (end == 0 and place < len(self.steps) - 1) or place == 0 else -1
        self._mark_part(tuple(sorted(ends)))

    def _place_typed(self, text):
        """The place of the image that is meant by it, -1 for none."""
        strip, here = self.strip, self.place_on_screen()
        times = strip.track.times if strip.timed else None
        place = find(text, len(self.steps), times, here, untimed=strip.untimed).place
        if place < 0 and strip.named and not strip.timed:
            try:
                place = self.place(self._pane.planes().find(text, self.steps[here]))
            except ValueError:  # (it is none of them)
                pass
        return place

    def _mark_part(self, part):
        """Only the images from one place to another are played, or all."""
        if part is not None and self.on_server:
            self._pane.show_status_message(self._player.why_not(self._pane))
            return
        self._player.set_part(part and tuple(self.steps[place] for place in part))
        if part is None:
            say = "Play goes through all the images"
        else:
            say = f"Play goes through images {part[0] + 1:,} to {part[1] + 1:,} only (double-click the strip for all)"
        self._pane.show_status_message(say)

    # --------------------------------------------------- the other frequencies
    @property
    def frequencies(self):
        """The frequencies (Hz) there are images at in the folder, the lowest
        first; none until their headers are read."""
        return self._series.frequencies if self._series is not None and not self.along_planes else ()

    @property
    def several_frequencies(self):
        """Whether there are images at others than that of the one on screen,
        in its folder or in those beside it."""
        return len(self.frequencies) > 1 or bool(self._folders)

    def frequency_choices(self):
        """(The frequencies in MHz there are images at, the lowest first; which of
        them is on screen, or -1): those of the folder or, where that has one alone,
        of those beside it."""
        frequencies = self.frequencies
        if len(frequencies) > 1 or not self._folders:
            at = frequencies.index(self._frequency) if self._frequency in frequencies else -1
            return [hertz / 1e6 for hertz in frequencies], at
        return [mhz for mhz, _folder in self._folders], self._own_folder()

    def frequency_names(self):
        """What those are called, in the same order."""
        return frequency_names([mhz * 1e6 for mhz in self.frequency_choices()[0]])

    def of_this_moment(self):
        """The image taken with the one on screen at each of the ``frequencies`` of
        the folder, None where there is none; [] while that is not known."""
        index = self._series.index_of(self._on_screen() or "") if self.frequencies else None
        if index is None:
            return []
        there = {self._series.frequency_of(at): self._series.frames[at].path for at in self._series.spectrum(index)}
        return [there.get(frequency) for frequency in self.frequencies]

    def counts_at_frequencies(self):
        """How many images there are at each of the ``frequencies``."""
        return [len(self._line_at(frequency).steps) for frequency in self.frequencies]

    def folders_of_frequencies(self):
        """[(MHz, folder)] of the images' own and of those beside it, the lowest
        first, where each frequency has one; [] where one has several, or none."""
        return [] if len(self.frequencies) > 1 else self._folders

    def frequency_name(self):
        """That of the images along the track, "" where they have none."""
        return "" if self.along_planes or self._frequency is None else _mhz(self._frequency)

    def _show_frequencies(self):
        """Those to choose from are in the strip."""
        self.strip.set_frequencies(self.frequency_names(), self.frequency_choices()[1])

    def _own_folder(self):
        """Which of the folders the images are in, -1 for none."""
        paths = posixpath if self._pane._is_remote_mode else os.path
        if self._files:
            own = paths.dirname(paths.abspath(self._files[0]))
        elif self._awaits_folder():
            own = paths.abspath(self._pane._remote_base_dir)
        else:
            return -1
        return next((at for at, (_mhz, folder) in enumerate(self._folders) if folder == own), -1)

    @property
    def folders(self):
        """The folders of the other frequencies, beside that of its images."""
        return [folder for _mhz, folder in self._folders]

    def _look_for_folders(self, known=()):
        """The pane goes through the images of another folder, or others came to
        it: which frequencies have a folder beside it is found out on a thread.
        ``known``: those found while the image was read, if any were."""
        if self._own_folder() < 0:
            self._folders, self._folders_asked = list(known), None
        if not self._files:
            return
        files = self._pane.composite_files()[0] if self._pane._is_remote_mode else HERE
        asked, path = object(), self._files[0]
        self._folders_asked = asked

        def look():
            try:
                found = folders_beside(path, files)
            except Exception as e:  # (as when a server is gone: those that are known are there still)
                logger.info(f"The folders of other frequencies could not be looked for: {e}")
                return
            if not sip.isdeleted(self):
                self._folders_found.emit(asked, found)

        threading.Thread(target=look, name="look-for-folders", daemon=True).start()

    def _take_folders(self, asked, found):
        if asked is not self._folders_asked or found == self._folders:
            return
        self._folders = found
        if found and self._reading is None and self._series is None and not self._pane._is_remote_mode:
            self._read_series()  # (of an image alone in its folder: the strip is there for the others)
        self.strip.track.alone = self._alone()
        self.strip.track.update()
        self._show_frequencies()
        self._show_player()  # (a part of a session can be of images in one of them)
        if self._player is not None:
            self._pane.page.series_changed()  # (the menu has them now)

    def at_frequency(self, which):
        """The image at the time of the one on screen, or the nearest to it
        there is, at one of the frequencies (counted from the lowest)."""
        line, place = self._line_at(self._series.frequencies[which]), self.place_on_screen()
        if not line.steps or place < 0:
            return None
        return line.nearest(self.time_of(self.steps[place])) or line.steps[min(place, len(line.steps) - 1)]

    def at_next_frequency(self, way):
        """The same at the next frequency up (``way`` 1) or down (-1), None
        where there is none. One that would not open is passed over from then on,
        if there is another."""
        if self._line is None or self._frequency is None:
            return None
        which, count = self._series.frequencies.index(self._frequency), len(self._series.frequencies)
        steps = map(self.at_frequency, _others_of(count, which, way))
        first = next(steps, None)
        if first is None or not self._pane.is_passed_over(first):
            return first
        return next((step for step in steps if step is not None and not self._pane.is_passed_over(step)), first)

    def step_frequency(self, way):
        """Go to that image, or to the one in the next of the folders beside.
        Images that play go on there."""
        step, most = self.at_next_frequency(way), "highest" if way > 0 else "lowest"
        if step is not None:
            self._player.go_to(self._pane, step, on=True)
        elif len(self.frequencies) < 2 and self._folders:
            which = self._own_folder()
            if 0 <= which + way < len(self._folders):
                self._pane.step_when_ready(lambda: self._go_to_folder(*_others_of(len(self._folders), which, way)))
            else:
                self._pane.show_status_message(f"{self.frequency_names()[which]} is the {most} frequency there is")
        elif self._frequency is not None:
            self._pane.show_status_message(f"{_mhz(self._frequency)} is the {most} frequency in its folder")

    def go_to_frequency(self, which):
        """Go to the image of the same time at one of the frequencies, counted from
        the lowest. Images that play go on there."""
        if len(self.frequencies) < 2 and self._folders:
            if which != self._own_folder():
                self._go_to_folder(which)
            return
        step = self.at_frequency(which)
        if step is not None:
            self._player.go_to(self._pane, step, on=True)

    def _go_to_folder(self, which, *beyond):
        """The pane goes to the image of the same time in another of the folders
        beside, and through that from then on: past one that would not open to
        the first ``beyond`` that is not known not to."""
        pane, names, folders, first = self._pane, self.frequency_names(), self._folders, None
        plays, follows = self._plays(), self.following
        self._player.stop()  # (on the image on screen)
        files, path = pane.composite_files()
        for at in (which, *beyond):
            name, look = names[at], f"Looking for the image at {names[at]}…"
            try:
                found = run_in_thread(pane, look, of_that_time, path, folders[at][1], files)
            except Cancelled:
                return
            except (OSError, ValueError) as e:  # (the second: what a server says)
                pane.show_status_message(f"The folder of {name} could not be read: {why_failed(e)}")
                return
            if pane.closed:
                return
            if found is None or not pane.is_passed_over(found):
                break
            first = first or found
        else:
            found = first
        if found is None:
            pane.show_status_message(f"The folder of {name} has no image any more")
            self._look_for_folders()
            return
        self._to_follow = follows
        went = pane.go_to_file(found)
        self._to_follow = False
        if pane.closed:
            return
        if follows and not self.following:  # (it is where it was)
            self._follow_it(True)
        if went and plays:
            self._player.play()

    def _build_menu(self):
        """What the strip's curve shows, a choice of one in each group."""
        menu = QMenu(self.strip)
        menu.setToolTipsVisible(True)
        short = {"tb": "Peak temperature"}
        self.curves = _choice(menu, "Curve", [
            (name, QUANTITIES[name].label, short.get(name), tip) for name, tip in CURVES.items()
        ], self._choose_curve)
        self.measured_in = _choice(menu, "Measured", [
            (False, "Of the whole image", "Whole image", "The curve is of all of each image"),
            (True, "Of the selected region", "Region", OF_REGION_TIP),
        ], self._choose_region)
        self.scalings = _choice(
            menu, "Scale", [(name, text, {"log": "Log"}.get(name), tip) for name, text, tip in SCALINGS],
            self._choose_scaling
        )
        menu.addSeparator()
        large = menu.addAction(COMMANDS["light curves"].name)
        large.setToolTip("This curve in a window of its own, with its numbers")
        large.triggered.connect(lambda _on: self.show_in_window())
        hide = menu.addAction("Hide the strip")
        hide.setToolTip(f"{menu_path('timeline')} shows it again")
        hide.triggered.connect(lambda _on: self._pane.window().switches[TIMELINE].setChecked(False))
        menu.aboutToShow.connect(self.refresh_choices)
        return menu

    def show_in_window(self):
        """The window Light curves and spectra, with the curve that the strip has."""
        region = self._pane.selected_region if self._by_region else None
        self._pane.window().show_time_series(region=region.key if region else "whole", quantity=self.quantity)

    def refresh_choices(self):
        """The menu, and the page Time, say how things are."""
        self.curves[self.quantity].setChecked(True)
        self.scalings[self._scaling].setChecked(True)
        name, of_it = self._name_among_regions(), self.measured_in[True]
        there = self._pane.selected_region is not None
        of_it.setText(f"Of {name}" if name else "Of the selected region")
        of_it.setIconText(name if 0 < len(name) <= SHORT_NAME else "Region")
        of_it.setEnabled(there)
        of_it.setToolTip(OF_REGION_TIP if there else SELECTION_NEEDED)
        self.measured_in[self._by_region and there].setChecked(True)

    def why_not_follow(self):
        """Why the folder cannot be followed, "" where it can."""
        if self.along_planes:
            return f"These are the {self.kind}s of a cube: a folder of images can be followed"
        if not self._pane._can_look_again():
            return (
                "These images are on a server, whose folder is not watched: "
                "Next image (]) at the end of it looks there for newer ones"
            )
        return ""


def _choice(menu, heading, entries, choose):
    """A choice of one in ``menu``, under a ``heading``: for each entry (what
    it stands for, its text, a shorter one for the page Time or None, its tip) its
    action; ``choose`` gets what it stands for."""
    menu.addSection(heading)
    group, actions = QActionGroup(menu), {}
    for what, text, short, tip in entries:
        action = actions[what] = group.addAction(text)
        action.setIconText(short or text)
        action.setCheckable(True)
        action.setToolTip(tip)
        action.triggered.connect(lambda _on, what=what: choose(what))
        menu.addAction(action)
    return actions


def in_small(picture, side):
    """A QImage of a :class:`Picture`, no wider and no higher than ``side``."""
    if picture.pixels is None:
        return None
    pixels = np.ascontiguousarray(picture.pixels)
    height, width = pixels.shape[:2]
    image = QImage(pixels.data, width, height, 4 * width, QImage.Format_RGBA8888)
    return image.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def _others_of(count, which, way):
    """Which there are of ``count`` beyond ``which`` one ``way`` (1 up, -1 down), the next first."""
    return range(which + way, count if way > 0 else -1, way)


def _mhz(frequency, digits=2):
    return f"{frequency / 1e6:.{digits}f} MHz"


def frequency_names(frequencies):
    """The frequencies (Hz) in MHz, with as many digits as tell them apart
    (two at least, as the title has it)."""
    for digits in range(2, 7):
        names = [_mhz(frequency, digits) for frequency in frequencies]
        if len(set(names)) == len(names):
            break
    return names
