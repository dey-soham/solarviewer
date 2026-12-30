"""
The light curve over a timeline: what the images along it measure, found in
the background by the series engine (processing/series.py).
"""

import logging
import threading
import time
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple, Optional

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QObject, Qt, pyqtSignal

from ..processing.image_meta import file_signature, unit_of_most
from ..processing.series import QUANTITIES, RegionSpec, Settings, measure_series, same_places
from ..processing.series_pool import WORKERS

logger = logging.getLogger(__name__)

# What it can show, of QUANTITIES, and what a menu says of each
CURVES = {
    "max": "The highest value of each image",
    "mean": "The mean of its values",
    "flux": "The sum of its values over the area of the beam, in Jy",
    "tb": "The temperature its highest value stands for, by the beam and the frequency",
    "rms": "The root mean square of its values",
}
TELL_S = 0.2  # how often a curve that grows is said to have grown
KEPT = 12  # curves kept, of regions and frequencies looked at before
STANDS_OUT = 10  # so many times the values of both images beside it: of a broken image, not of the Sun
NEAR_S = 25  # if these were taken within so many seconds of it: in more a burst can come and go


def standing_out(values, done, times=None):
    """The places of ``values`` (NaN: none) that stand out of all the others, as
    the peak of a broken image does: no burst has come and gone from one image to
    the next, some seconds later. They set no scale. Of a series that is not all
    ``done`` (a bool for each) those between two that are. Of images that were taken
    further apart (``times``, in seconds, NaN: not known) nobody can tell."""
    size, known = np.abs(values), np.flatnonzero(np.isfinite(values))
    if len(known) < 5:
        return ()
    these, to_come = size[known], np.concatenate([[0], np.cumsum(~done)])
    others = np.maximum(np.maximum(these[:-2], these[2:]), np.median(these))
    whole = to_come[known[2:]] == to_come[known[:-2]]
    if times is not None:
        far = np.abs(np.diff(times[known])) > NEAR_S
        whole &= ~(far[:-1] | far[1:])
    return tuple(known[1:-1][whole & (these[1:-1] > STANDS_OUT * others)].tolist())


class Of(NamedTuple):
    """What the images are measured of."""

    settings: Settings  # as the viewer shows them
    region: Optional[RegionSpec]  # None: the whole image
    frequency: object  # of the images, or their origin (series_frames.Frame), None for neither
    # The region is drawn on an image in Solar XY, or turned to other coordinates:
    # it stays at its place on the Sun, and its corners are from the middle of
    # that (in RA/Dec of the image)
    turned: bool = False
    cube: str = ""  # the file they are planes of, if they are
    grid: Optional[tuple] = None  # Frame.grid of the file it is drawn on, if it is on one
    along: bool = False  # that goes along with the Sun's rotation (series_frames.turn_along)...
    elsewhere: frozenset = frozenset()  # ...as others do round another place (Series.centred_elsewhere)

    def is_there(self, frame):
        """Whether the region, drawn on a file, is at the same pixels of an image
        with this Frame."""
        return frame.origin not in self.elsewhere and same_places(self.grid, frame.grid, self.along)


class Curve:
    """What is known of the images ``steps`` (paths, or the numbers of a
    cube's planes), in their order."""

    def __init__(self, steps, before=None, but=()):
        self.steps = steps
        self.values = {name: np.full(len(steps), np.nan) for name in CURVES}
        self.done = np.zeros(len(steps), bool)  # (an image that cannot be measured is done, too)
        self.units = [None] * len(steps)  # of the values of each image, None until they are known
        if before is not None:  # the curve of the same, before there were other images (``but`` some)
            places = {step: place for place, step in enumerate(before.steps) if step not in but}
            for place, step in enumerate(steps):
                if step in places:
                    self.done[place] = before.done[places[step]]
                    self.units[place] = before.units[places[step]]
                    for name, values in self.values.items():
                        values[place] = before.values[name][places[step]]

    def unit_of(self, name):
        """The unit of ``name``, by that of most images' values."""
        return QUANTITIES[name].unit(unit_of_most(Counter(unit for unit in self.units if unit is not None)))

    def in_one_unit(self, name):
        """The values of ``name`` in its one unit: NaN for an image in another,
        such as a map in K exported beside the images in Jy/beam."""
        unit, own = self.unit_of(name), QUANTITIES[name].unit
        return np.where([of is None or own(of) == unit for of in self.units], self.values[name], np.nan)


class LightCurve(QObject):
    """Measures the images along a timeline, all of CURVES at once, on a
    thread of its own: a few spread over the whole of it first, then those
    between them, so that the curve is there early and gets finer. What is
    measured is kept, and gone on with where it was left."""

    grown = pyqtSignal(object)  # the Curve of which more is known
    _ended = pyqtSignal(object, object)  # a run and its Curve, from a thread

    def __init__(self, parent):
        super().__init__(parent)
        self._curves = OrderedDict()  # Of -> its Curve, the one asked for last at the end
        self._run = None  # what stands for the measuring that goes on
        self._ended.connect(self._finish, Qt.QueuedConnection)

    @property
    def measuring(self):
        return self._run is not None

    def of(self, what, steps):
        """The Curve of ``what`` (an :class:`Of`) for the images ``steps``, as
        far as it is known."""
        curve = self._curves.pop(what, None)
        if curve is None or curve.steps is not steps:
            curve = Curve(steps, curve)
        self._curves[what] = curve
        while len(self._curves) > KEPT:
            self._curves.popitem(last=False)
        return curve

    def measure(self, what, steps, turned=None, file=None, goes_along=lambda path: False):
        """Find what is not known yet of a curve, and nothing else any more.
        For a region that is ``turned``: (the image it is drawn on, the region
        in the pixels of that); for another the ``file`` it is drawn on. The same
        pixels of an image of another size, such as one saved in Solar X/Y
        beside the others, are another place: it is found there by the Sun, with
        whose rotation it turns on to an image that ``goes_along`` with it, as from
        one (Of.along). (That is asked on a thread.)"""
        curve = self.of(what, steps)
        missing = np.flatnonzero(~curve.done)
        run = self._run = object() if len(missing) else None
        if run is not None:
            order = missing[spread(len(missing))].tolist()
            threading.Thread(
                target=self._measure, args=(run, what, curve, order, turned, file, goes_along), name="light-curve",
                daemon=True,
            ).start()

    def rest(self):
        """Measure nothing for now."""
        self._run = None

    def forget(self, steps=None):
        """The images ``steps`` (None: all of them) are others under their
        names: nothing is known of them."""
        self.rest()
        if steps is None:
            self._curves.clear()
        for what, curve in list(self._curves.items()):
            # (another Curve: a thread that read them before still writes into this one)
            self._curves[what] = Curve(curve.steps, curve, but=curve.steps if what.cube in steps else steps)

    def _finish(self, run, curve):
        if self._run is run:
            self._run = None
        self.grown.emit(curve)

    def _measure(self, run, what, curve, order, turned, file, goes_along):
        """On a thread: measure the images of ``curve`` at the places ``order``."""
        told, region, drawn_on, lost, others = time.monotonic(), what.region, None, [], []
        if turned is not None:
            drawn_on, region = turned
        drawn = drawn_on and file_signature(drawn_on)

        def took(index, row):
            nonlocal told
            place = order[index]
            if drawn_on is None and row.values is not None and not what.is_there(row.frame):
                others.append(place)
                return
            if drawn_on is not None and row.note.startswith("Not moved"):
                lost.append(place)  # (it is not known where the region is in it)
            elif row.values is not None and not row.error:  # (one cut short has no value, and is in no unit)
                curve.units[place] = row.unit
                for name, value in row.values[0].items():
                    curve.values[name][place] = np.nan if value is None else value
            curve.done[place] = True
            if time.monotonic() - told > TELL_S:
                told = time.monotonic()
                tell()

        def tell():
            if self._run is run and not sip.isdeleted(self):
                self.grown.emit(curve)

        def measure(paths, settings, took, workers):
            if self._run is run:
                measure_series(
                    paths, settings, [region], tuple(CURVES),
                    reference=drawn_on, follow_sun=drawn_on is not None,
                    turning=[path for path in paths if what.along or goes_along(path)] if drawn_on is not None else (),
                    workers=workers, on_result=took, cancelled=lambda: self._run is not run,
                )

        def measure_plane(index):
            settings = what.settings._replace(plane=curve.steps[order[index]])
            measure([what.cube], settings, lambda _at, row: took(index, row), 1)

        at_once = max(1, WORKERS - 1)  # (a process stays free, for the pictures of the images)
        try:
            if what.cube:
                with ThreadPoolExecutor(at_once, "light-curve") as planes:
                    list(planes.map(measure_plane, range(len(order))))
            else:
                measure([curve.steps[place] for place in order], what.settings, took, at_once)
        except Exception:
            logger.exception("The curve in the strip could not be measured")
        if others and self._run is run:
            return self._measure(run, what, curve, others, (file, region), file, goes_along)
        if lost and file_signature(drawn_on) != drawn:
            curve.done[lost] = False  # (another image was turned in the place of that one meanwhile)
        if not sip.isdeleted(self):
            self._ended.emit(run, curve)


def spread(count):
    """The numbers from 0 to below ``count`` in an order in which its
    beginning, however short, is spread over all of them."""
    step = 1 << max(0, (count - 1).bit_length() - 5)
    order = [np.arange(0, count, step)]
    while step > 1:
        step //= 2
        order.append(np.arange(step, count, 2 * step))
    return np.concatenate(order)
