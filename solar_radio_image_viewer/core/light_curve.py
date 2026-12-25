"""
The light curve over a timeline: what the images along it measure, found in
the background by the series engine (processing/series.py).
"""

import logging
import threading
import time
from collections import OrderedDict
from typing import NamedTuple, Optional

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QObject, pyqtSignal

from ..processing.series import QUANTITIES, RegionSpec, Settings, measure_series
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


class Of(NamedTuple):
    """What the images are measured of."""

    settings: Settings  # as the viewer shows them
    region: Optional[RegionSpec]  # None: the whole image
    frequency: Optional[float]  # of the images
    cube: str = ""  # the file they are planes of, if they are


class Curve:
    """What is known of the images ``steps`` (paths, or the numbers of a
    cube's planes), in their order."""

    def __init__(self, steps, before=None):
        self.steps = steps
        self.values = {name: np.full(len(steps), np.nan) for name in CURVES}
        self.done = np.zeros(len(steps), bool)  # (an image that cannot be measured is done, too)
        self.unit = ""  # of the images' values
        if before is not None:  # the curve of the same, before there were other images
            self.unit = before.unit
            places = {step: place for place, step in enumerate(before.steps)}
            for place, step in enumerate(steps):
                if step in places:
                    self.done[place] = before.done[places[step]]
                    for name, values in self.values.items():
                        values[place] = before.values[name][places[step]]

    def unit_of(self, name):
        return QUANTITIES[name].unit(self.unit)


class LightCurve(QObject):
    """Measures the images along a timeline, all of CURVES at once, on a
    thread of its own: a few spread over the whole of it first, then those
    between them, so that the curve is there early and gets finer. What is
    measured is kept, and gone on with where it was left."""

    grown = pyqtSignal(object)  # the Curve of which more is known

    def __init__(self, parent):
        super().__init__(parent)
        self._curves = OrderedDict()  # Of -> its Curve, the one asked for last at the end
        self._run = None  # what stands for the measuring that goes on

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

    def measure(self, what, steps):
        """Find what is not known yet of a curve, and nothing else any more."""
        curve = self.of(what, steps)
        missing = np.flatnonzero(~curve.done)
        run = self._run = object() if len(missing) else None
        if run is not None:
            order = missing[_spread(len(missing))].tolist()
            threading.Thread(
                target=self._measure, args=(run, what, curve, order), name="light-curve", daemon=True
            ).start()

    def rest(self):
        """Measure nothing for now."""
        self._run = None

    def forget(self):
        """The images are others under their names: nothing is known of them."""
        self.rest()
        self._curves.clear()

    def _measure(self, run, what, curve, order):
        """On a thread: measure the images of ``curve`` at the places ``order``."""
        told = time.monotonic()

        def took(index, row):
            nonlocal told
            place = order[index]
            if row.values is not None:
                for name, value in row.values[0].items():
                    curve.values[name][place] = np.nan if value is None else value
                curve.unit = row.unit
            curve.done[place] = True
            if time.monotonic() - told > TELL_S:
                told = time.monotonic()
                tell()

        def tell():
            if self._run is run and not sip.isdeleted(self):
                self.grown.emit(curve)

        def measure(paths, settings, took):
            # (a process stays free, for the pictures of the images)
            measure_series(
                paths, settings, [what.region], tuple(CURVES),
                workers=max(1, WORKERS - 1), on_result=took, cancelled=lambda: self._run is not run,
            )

        try:
            if not what.cube:
                measure([curve.steps[place] for place in order], what.settings, took)
            for index, place in enumerate(order if what.cube else ()):
                if self._run is not run:
                    break
                of_plane = what.settings._replace(plane=curve.steps[place])
                measure([what.cube], of_plane, lambda _at, row, index=index: took(index, row))
        except Exception:
            logger.exception("The light curve of the timeline could not be measured")
        tell()


def _spread(count):
    """The numbers from 0 to below ``count`` in an order in which its
    beginning, however short, is spread over all of them."""
    step = 1 << max(0, (count - 1).bit_length() - 5)
    order = [np.arange(0, count, step)]
    while step > 1:
        step //= 2
        order.append(np.arange(step, count, 2 * step))
    return np.concatenate(order)
