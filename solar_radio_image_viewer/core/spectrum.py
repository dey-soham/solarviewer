"""
What there is across the strip: the frequencies of the images, or the channels of
a cube, and what the strip's curve shows of each at the moment on screen, which is
a spectrum. A list goes to them by it (dialogs/frequency_list.py), on the page Time
and over the strip.

The images of that moment are measured as those along the strip are, by the same
engine, with the same numbers: only while such a list is in sight, once nothing has
moved for a moment. What was measured last stays till then, with its own time; but
not what was measured of another region, or of another Stokes product.
"""

import logging
import os
import re
import threading
from bisect import bisect_left
from datetime import datetime
from typing import NamedTuple

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal

from ..processing.companions import images_in
from ..processing.image_meta import observation_time
from ..processing.series_frames import Frame, Series, read_frames
from ..ui.busy import is_busy
from ..ui.timeline import FREQUENCY_STEPS, in_powers, is_logarithmic
from ..utils.words import counted
from .finding import frequency_typed
from .light_curve import LightCurve

logger = logging.getLogger(__name__)

REST_MS = 600  # nothing has moved for so long, and it is measured
NEAR = 4  # images on each side of the one that has the time, or the place: enough to tell how far apart they are
_NUMBERS = re.compile(r"\d+")


class _Moment(NamedTuple):
    """The images of one moment, and what is known of them."""

    curve: object  # light_curve.Curve
    which: list  # of the frequencies each of its steps is at
    missing: set  # those of the frequencies that have none
    when: str  # as the strip has it
    of: tuple  # what of them is measured (PaneTimeline.chosen)


def taken_with(path, folders):
    """([the image in each of the ``folders`` (MHz, folder), one for each frequency,
    that was taken with the image ``path``: None if none was, "" where it is not
    known], [how many there are in each]). Of a folder those are looked at that are
    called like it but for the numbers: their names say when or, if its own does
    not, the headers of a few that have its place. It waits for the disk."""
    path, when = os.path.abspath(path), observation_time(None, path)
    each = [_images_like(path, folder) for _mhz, folder in folders]
    place = next((images.index(path) for images in each if path in images), 0)
    frames, there = [], {}
    for (mhz, folder), images in zip(folders, each):
        if when is not None:
            at = bisect_left(images, when, key=lambda image: observation_time(None, image) or datetime.min)
        else:
            namesake = os.path.join(folder, os.path.basename(path))
            at = images.index(namesake) if namesake in images else place
        near = images[max(0, at - NEAR) : at + NEAR + 1]
        read = read_frames(near) if when is None else [Frame(image, observation_time(None, image)) for image in near]
        read = [frame._replace(frequency=1e6 * mhz) for frame in read if frame.time is not None]
        there[folder] = None if read else ""
        frames += read
    series = Series(frames)
    index = series.index_of(path)
    for other in () if index is None else series.spectrum(index):
        there[os.path.dirname(series.frames[other].path)] = series.frames[other].path
    return ["" if index is None else there[folder] for _mhz, folder in folders], list(map(len, each))


def _images_like(path, folder):
    """Those in ``folder`` whose names are that of ``path`` but for the numbers, or
    all where there are none."""
    images, like = images_in(folder), _less_numbers(path)
    return [image for image in images if _less_numbers(image) == like] or images


def _less_numbers(path):
    return _NUMBERS.sub("#", os.path.basename(path))


class Spectrum(QObject):
    """What there is across the strip of ``pane``: ``names``, the lowest first, the
    ``current`` of them on screen, and the ``values`` of each. ``kind`` is what
    one is called."""

    changed = pyqtSignal()  # another is on screen, there are others, or more is known of them
    kind = "Frequency"
    # What the arrows beside it do (ui.timeline.Arrows.tell)
    steps = FREQUENCY_STEPS

    def __init__(self, pane):
        super().__init__(pane)
        self._pane = pane
        self._watching = set()  # the lists in sight
        self._curve = LightCurve(self)  # (one of its own: the strip's goes on meanwhile)
        self._curve.grown.connect(self._grown)
        self._shown = self._coming = None  # a _Moment, and the one that is being measured
        self._wanted = None  # what that is for (see _what_for)
        self._names = None  # those the _Moment shown is of
        self._written = pane.timeline.written
        self.counts = []  # how many images there are at each, where that is known
        self._rests = QTimer(self, singleShot=True, interval=REST_MS)
        self._rests.timeout.connect(self._measure)
        pane.timeline.changed.connect(self.follow)
        pane.timeline.measured.connect(self.follow)

    # ----------------------------------------------------------- what there is
    def names(self):
        """What each is called."""
        raise NotImplementedError

    def current(self):
        """Which of them is on screen, -1 for none."""
        raise NotImplementedError

    def beside(self):
        """What else is said of each, or ""."""
        raise NotImplementedError

    def go_to(self, which):
        raise NotImplementedError

    def step(self, way):
        """To the next one up (1), or down (-1)."""
        raise NotImplementedError

    def asked_for(self):
        """What can be typed to find one."""
        raise NotImplementedError

    def find(self, text):
        """Which of them ``text`` means, as somebody types it. Raises ValueError
        that says what can be typed."""
        raise NotImplementedError

    def _look_up(self):
        """Find out which images are of the moment on screen: ``_take`` gets them."""
        raise NotImplementedError

    # ------------------------------------------------------------ its values
    def watch(self, who, on):
        """The list ``who`` is in sight, or is not any more."""
        (self._watching.add if on else self._watching.discard)(who)
        if on:
            self.follow()
        elif not self._watching:
            self._rests.stop()
            self._curve.rest()
            self._wanted = None

    def values(self):
        """(the value of each of the ``names``, NaN where none is known; their unit;
        when that was, as the strip has it)."""
        line, count = self._pane.timeline, len(self.names())
        values, unit, when = np.full(count, np.nan), "", ""
        if self._shown is not None and max(self._shown.which) < count:
            values[self._shown.which], unit = line.values_of(self._shown.curve)
            when = self._shown.when
        return values, unit, when

    @property
    def scaling(self):
        return self._pane.timeline.scaling

    def words(self, when, unit, in_powers):
        """What the ``values`` are: "Peak, whole image, at 13:19:57 in Jy/beam"."""
        name, of = self._pane.timeline.curve_words
        if unit:
            return f"{name}, {of},{f' at {when}' if when else ''} in {unit}{' · log' * in_powers}"
        if self._pane.page.player.playing:
            return f"{name}, {of}: measured once the images stop"
        return f"{name}, {of}: being measured" if self._to_come() else ""

    def in_short(self, when, unit, in_powers):
        """That beside a heading, and shorter: "Peak at 13:19:57, Jy/beam", "Peak at 13:19:57"."""
        if not unit:
            return ["Being measured" if self._to_come() and not self._pane.page.player.playing else ""]
        name = self._pane.timeline.curve_words[0] + (f" at {when}" if when else "")
        return [f"{name}, {unit}{' · log' * in_powers}", name]

    def _to_come(self):
        return self._rests.isActive() or self._curve.measuring

    def missing(self):
        """Which of the ``names`` have no image of the moment the ``values`` are of."""
        return set() if self._shown is None else self._shown.missing

    def _what_for(self):
        """What the values depend on: they are asked for anew when it is another."""
        pane, line = self._pane, self._pane.timeline
        return pane.source_path(), pane.plane, line.what, line.written

    def follow(self):
        """Another image is on screen, or the strip shows something else of it."""
        if not self._watching:
            return
        names, wanted = self.names(), self._what_for()
        if names != self._names:
            self._names, self._shown, self._coming, self.counts = names, None, None, []
        chosen = self._pane.timeline.chosen
        self._shown, self._coming = (
            moment if moment is not None and moment.of == chosen else None for moment in (self._shown, self._coming)
        )
        if wanted != self._wanted:
            self._wanted = wanted
            self._rests.start()
        self.changed.emit()

    def _measure(self):
        pane = self._pane
        if pane.closed or not self._watching:
            return
        if is_busy() or pane.page.player.playing or pane.passing is not None:
            self._rests.start()
            return
        if self._written != pane.timeline.written:  # (files hold others than they did)
            self._written = pane.timeline.written
            self._curve.forget()
        self._look_up()

    def _take(self, steps, planes=False):
        """``steps`` are the images of the moment on screen, one for each of the names
        (None: none, "": not known), or the numbers of ``planes``."""
        line, self._coming = self._pane.timeline, None
        which = [at for at, step in enumerate(steps) if step not in (None, "")]
        curve = line.measure_too(self._curve, [steps[at] for at in which], planes) if which else None
        if curve is None:
            self._shown = None
            self.changed.emit()
            return
        missing = {at for at, step in enumerate(steps) if step is None}
        self._coming = _Moment(curve, which, missing, line.time_on_screen(), line.chosen)
        self._grown(curve)

    def _grown(self, curve):
        """More of a Curve is known. Once all is, or in the place of nothing, it is
        what is shown."""
        if self._coming is None or curve is not self._coming.curve:
            return
        if self._shown is None or self._coming.curve.done.all():
            self._shown = self._coming
        if self._shown is self._coming:
            self.changed.emit()


def heights(values, scaling):
    """(how long the bar of each of the ``values`` is, from 0 to 1, NaN without a
    value; whether they are logarithmic): scaled as the strip's curve is."""
    known = values[np.isfinite(values)]
    if not len(known) or known.max() <= 0:
        return np.full(len(values), np.nan), False
    if not is_logarithmic(known, scaling):
        return np.clip(values / known.max(), 0, 1), False
    values, known = in_powers(values, known), in_powers(known, known)
    least, most = known.min(), known.max()
    return (values - least) / (most - least) if most > least else np.where(np.isnan(values), values, 1.0), True


def across(planes):
    """Which of the axes of a cube is the one across the strip, which goes along the
    times: the first that has frequencies, or else is not one of times. None for
    an image that is no cube, and for one of times alone."""
    there = [at for at, axis in enumerate(planes.axes) if axis.epoch is None]
    return min(there, key=lambda at: planes.axes[at].frequencies is None, default=None)


class Frequencies(Spectrum):
    """Those there are images at, in the folder or in those beside it."""

    _found = pyqtSignal(object, object, object)  # (what it was asked for, what taken_with gives), from a thread

    def __init__(self, pane):
        super().__init__(pane)
        self._found.connect(self._take_found, Qt.QueuedConnection)

    def names(self):
        return self._pane.timeline.frequency_names()

    def current(self):
        return self._pane.timeline.frequency_choices()[1]

    def beside(self):
        """How many images there are, where they are not as many at each."""
        several = len(set(self.counts)) > 1
        return [counted(count, "image") for count in self.counts] if several else [""] * len(self.names())

    def go_to(self, which):
        self._pane.timeline.go_to_frequency(which)

    def step(self, way):
        self._pane.timeline.step_frequency(way)

    def asked_for(self):
        return "Frequency in MHz"

    def find(self, text):
        there, mhz = self._pane.timeline.frequency_choices()[0], frequency_typed(text)
        if mhz is None:
            raise ValueError("Type a frequency in MHz, such as 110.7")
        return min(range(len(there)), key=lambda which: abs(there[which] - mhz))

    def _look_up(self):
        line = self._pane.timeline
        folders, path, asked = line.folders_of_frequencies(), self._pane.source_path(), self._wanted
        if not folders:
            self.counts = line.counts_at_frequencies()
            self._take(line.of_this_moment())
        elif line.on_server:  # (only the image on screen is here)
            self.counts = []
        else:
            def look():
                try:
                    found = taken_with(path, folders)
                except Exception:
                    logger.exception("The images of the other frequencies could not be looked for")
                    return
                if not sip.isdeleted(self):
                    self._found.emit(asked, *found)

            threading.Thread(target=look, name="look-for-moment", daemon=True).start()

    def _take_found(self, asked, steps, counts):
        if asked is self._wanted and not self._pane.closed and len(steps) == len(self.names()):
            self.counts = counts
            self._take(steps)


class Channels(Spectrum):
    """Those of the cube on screen, all of one time. They may run down in the file:
    here the lowest is the first all the same."""

    def __init__(self, pane):
        super().__init__(pane)
        self._named = None, []  # (the Planes, their names) that were asked for last

    def _axis(self):
        """(the Planes on screen, which of their axes the channels are along or None,
        its steps from the lowest up)."""
        pane = self._pane
        planes = pane.planes() if pane.passing is None else pane.passing.picture.planes
        which = across(planes)
        axis = None if which is None else planes.axes[which]
        up = range(0 if axis is None else axis.size)
        runs_down = axis is not None and axis.values is not None and axis.values[0] > axis.values[-1]
        return planes, which, up[::-1] if runs_down else up

    def on_screen(self):
        """(that axis, where along it is what is on screen), (None, -1) for none."""
        planes, which, _up = self._axis()
        return (None, -1) if which is None else (planes.axes[which], planes.place(self._pane.plane_on_screen())[which])

    @property
    def kind(self):
        axis, _at = self.on_screen()
        return "Channel" if axis is None else axis.kind

    def names(self):
        planes, which, up = self._axis()
        if self._named[0] is not planes:
            axis = None if which is None else planes.axes[which]
            self._named = planes, [axis.text(at) or f"{axis.kind} {at + 1:,}" for at in up]
        return self._named[1]

    def current(self):
        up, (_axis, at) = self._axis()[2], self.on_screen()
        return up.index(at) if at in up else -1

    def _numbers(self):
        """The number of the plane at each of them, as the other axes of the one on
        screen have it."""
        planes, which, up = self._axis()
        if which is None:
            return []
        place = planes.place(self._pane.plane_on_screen())
        return [planes.number([*place[:which], at, *place[which + 1 :]]) for at in up]

    def beside(self):
        """Its number, where it is called by its frequency."""
        planes, which, up = self._axis()
        named = which is None or planes.axes[which].values is None
        return ["" if named else f"{at + 1:,}" for at in up]

    def go_to(self, which):
        self._pane.go_to_plane(self._numbers()[which])

    def step(self, way):
        if self._alone():  # (there may be a picture of it already)
            self._pane.step_by_button("next" if way == self._axis()[2].step else "prev", "plane")
        elif 0 <= self.current() + way < len(self.names()):
            self.go_to(self.current() + way)

    @property
    def steps(self):
        kind, keys = self.kind.lower(), ".," if self._alone() else ("", "")  # (they go through all the planes)
        on, back = (f"Next {kind}", keys[0], "last"), (f"Previous {kind}", keys[1], "first")
        return (on, back) if self._axis()[2].step > 0 else (back, on)

    def _alone(self):
        """Whether the cube has no other planes than these."""
        return len(self._axis()[0].axes) == 1

    def asked_for(self):
        asked = self._pane.planes().asked_for
        return asked[0].upper() + asked[1:]

    def find(self, text):
        planes, which, up = self._axis()
        return up.index(planes.place(planes.find(text, self._pane.plane_on_screen()))[which])

    def values(self):
        if not self._along_strip():
            return super().values()
        line, up = self._pane.timeline, self._axis()[2]  # (its curve has them already)
        known = line.strip.track.values
        return np.full(len(up), np.nan) if known is None else np.array(known, float)[list(up)], line.unit, ""

    def missing(self):
        return set() if self._along_strip() else super().missing()

    def _along_strip(self):
        return self._pane.timeline.has_all_planes and self._alone()

    def _look_up(self):
        if not self._along_strip():
            self._take(self._numbers(), planes=True)
