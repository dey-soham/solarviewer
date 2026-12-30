"""
The fit of a source: the 2D Gaussian that CASA's imfit finds in a region, with a
constant background under it or without. It stays with its region: once neither
that nor the image has changed for a moment, it is made anew, by a process of its
own (processing/fit_shown.py) while the window goes on.

What is found is told on the page Measure (core/fit_block.py), and drawn on the
picture with the regions (roi_stats.RegionLayer).
"""

import logging
import math
import os
import pickle
import subprocess
import threading

import numpy as np
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from ..core.places import menu_path
from ..dialogs.form import readable_number
from ..processing.casa_tasks import CasaMissing, CasaTask
from ..processing.dependencies import NO_SKY
from ..processing.regions import region_pixels
from ..processing.stokes import CORRELATIONS, STANDARD_STOKES
from ..ui.busy import is_busy
from ..ui.errors import say_image_needed, say_region_needed

logger = logging.getLogger(__name__)

FITTER = "solar_radio_image_viewer.processing.fit_shown"
SHOWN = "shown.fits"  # what the pane shows, where its image's own file does not have just that
LONGEST_S = 120  # a fit that takes longer is given up
PAUSE_MS = 400  # what has not changed for so long stays, for now
AT_ONCE = 2  # fits of all the panes: each is a process of its own
# What is left over is measured in at most this many pixels along each side
MOST_PIXELS = 400
# A background is far below what is there from these parts of the peak on: below all values of the region, or below zero.
# (What it adds to the flux is three to four times as much, in parts of that: the source comes out higher and wider.)
FAR_BELOW_ALL, FAR_BELOW_ZERO = 0.02, 0.05
BELOW_ALL, BELOW_ZERO = "every value in the region", "zero"
# What a source that was found has, of the numbers of processing/imfit.py
SOURCE = {"ra_rad", "dec_rad", "peak_flux", "major_arcsec", "minor_arcsec", "pa_deg"}

# Why there is none to look for, which is known without CASA
BLANK = "There is nothing to fit: every pixel in the region is blank"
ALL_THE_SAME = "There is no source in the region: all its values are the same"
TOO_SMALL = "The region is too small to fit a source in. Draw it around the source, a little larger than it."
NOT_SETTLED = "Did not settle: draw the region closer around the source."
NOTHING_FOUND = "Did not settle: draw the region closer around the source, or set the background to zero."
FAILED = "The source could not be fitted. Draw the region around a single source, a little larger than it."
TOO_LONG = "The fit took too long. Draw a smaller region, around a single source."
WRITTEN_AGAIN = (
    "The file was written again after it was opened, and no longer holds what is on the screen. "
    f"{menu_path('read again')} shows what it holds now."
)
STOPPED = "CASA's imfit ended without a result."

_running = set()  # the CasaTasks of all the panes


def imfit_box(roi, shape=None):
    """CASA ``box`` string ("blcx,blcy,trcx,trcy") for an ROI (xlow, xhigh,
    ylow, yhigh) of an image indexed [x, y] with ``shape`` (nx, ny).

    The highs are exclusive; the box keeps one pixel clear of the ROI's edge.
    Raises ValueError if nothing is left inside.
    """
    xlow, xhigh, ylow, yhigh = roi
    # Shrink by 1 pixel safety margin (exclusive -> inclusive -> shrink)
    xlow, ylow = xlow + 1, ylow + 1
    xhigh, yhigh = xhigh - 2, yhigh - 2
    # Clamp to image dimensions to prevent out-of-bounds errors
    if shape is not None:
        nx, ny = shape
        xlow, xhigh = (max(0, min(v, nx - 1)) for v in (xlow, xhigh))
        ylow, yhigh = (max(0, min(v, ny - 1)) for v in (ylow, yhigh))
    if xhigh <= xlow:
        raise ValueError("xhigh <= xlow")
    if yhigh <= ylow:
        raise ValueError("yhigh <= ylow")
    return f"{xlow},{ylow},{xhigh},{yhigh}"


def with_error(value, error):
    """"40.20 ± 0.23": ``value`` to the digits its ``error`` leaves it, or by
    itself when the error is not known."""
    if not error:
        return readable_number(value)
    if abs(value) < 1e7 and 1e-5 <= error < 1e7:
        decimals = max(0, 1 - math.floor(math.log10(error)))
        return f"{value:,.{decimals}f} ± {error:,.{decimals}f}".replace("-", "−")
    return f"{readable_number(value)} ± {readable_number(error, 2)}"


def angle_text(arcsec, error=None):
    """An angle in arcsec (and its ``error``) in degrees, minutes or seconds of
    arc, whichever reads best: the number, the sign after it, and the number
    with all its digits ("8.160", "′", "8.16")."""
    size, sign = next(((size, sign) for size, sign in ((3600, "°"), (60, "′")) if arcsec >= size), (1, "″"))
    text = with_error(arcsec / size, error / size) if error else f"{arcsec / size:.3f}"
    return text, sign, f"{arcsec / size:.9g}"


def _place(region):
    """Where ``region`` is, as processing.regions has it."""
    return region.shape, region.corners, region.angle


def ellipse_outline(ellipse, count=73):
    """The points (x, y) of an ``ellipse`` (its middle and its two half axes)."""
    middle, along, across = ellipse
    turn = np.linspace(0, 2 * np.pi, count)
    return middle + np.outer(np.cos(turn), along) + np.outer(np.sin(turn), across)


def _sunk(found, values):
    """What the background ``found`` under a source came out far below, of the
    ``values`` it was fitted to: BELOW_ALL, BELOW_ZERO or "". A source that is no
    Gaussian (the Sun has a flat top) in a region with little around it is
    followed best with a background that is nowhere in the image."""
    level, peak = found.get("offset", 0.0), found["peak_flux"]
    if peak < 0:  # (darker than what is around it: all the other way round)
        level, peak, values = -level, -peak, -values
    if level < -FAR_BELOW_ALL * peak and level < np.nanmin(values):
        return BELOW_ALL
    return BELOW_ZERO if level < -FAR_BELOW_ZERO * peak else ""


class Fit:
    """The source looked for in a region: with what, in what, and what was found."""

    def __init__(self):
        self.background = True  # a constant one is fitted, too, else there is none
        self.put_away()

    def put_away(self):
        """What was found is of something that is no longer there."""
        self.image = self.place = None  # what it is of: the values shown, and where the region is in them
        self.product = ""  # the Stokes product fitted, where it is another than the one shown
        self.numbers = None  # what was found (processing/imfit.py), None: nothing, or not yet
        self.problem = self.details = ""  # why nothing was, in words, and what the program said
        self.ellipse = None  # where it is half as high as its peak, in pixels shown: its middle and its two half axes
        self.settled = True  # it is a source of the region
        self.is_cut = False  # the region has less of it than what is half as high as its peak
        self.sunk = ""  # what its background came out far below, BELOW_ALL or BELOW_ZERO: the source is not as large
        self.left = None  # the RMS of what it leaves over, None where that is not known

    @property
    def waits(self):
        """Whether it is being looked for, or is to be."""
        return self.numbers is None and not self.problem

    def is_of(self, image, region):
        return self.image is image and self.place == _place(region)


class SourceFits(QObject):
    """The fits asked for in the regions of ``pane``, one after another."""

    changed = pyqtSignal()  # one says something else
    _ended = pyqtSignal(object, object)  # (a CasaTask, what it found or its exception), from its thread

    def __init__(self, pane):
        super().__init__(pane)
        self._pane = pane
        self._fits = {}  # by the keys of the regions (one that was deleted may come back)
        self._task = self._key = None  # the one under way, and its region's key
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.timeout.connect(self._start_next)
        self._ended.connect(self._take)

    # ------------------------------------------------------- what is asked for
    def of(self, region):
        """The Fit asked for in ``region``, or None."""
        return None if region is None else self._fits.get(region.key)

    def fit(self, region):
        """Look for the source in ``region``: now, and whenever that or the
        image is another."""
        fit = self._fits.setdefault(region.key, Fit())
        if self._task is None or self._key != region.key:
            fit.put_away()
            self._stop()  # (that of another region comes after this one)
        self.changed.emit()
        self._soon.start(0)

    def set_background(self, region, fitted):
        """Fit the source in ``region`` with a constant background or with none."""
        fit = self._fits[region.key]
        if fit.background != fitted:
            fit.background = fitted
            self._stop()
            self.fit(region)

    def remove(self, region):
        if self._key == region.key:
            self._stop()
        del self._fits[region.key]
        self.changed.emit()
        self._soon.start(0)

    def asked(self, region):
        """What a session keeps of the fit in ``region``, None without one: what was
        found is found again."""
        fit = self.of(region)
        return fit and {"background": fit.background}

    def ask_again(self, region, asked):
        """The fit of a session, as it was ``asked`` for: made once the image is there."""
        fit = self._fits[region.key] = Fit()
        fit.background = asked.get("background") is not False

    def take_keys(self, keys):
        """The regions have other keys, {the one before: the one now}."""
        self._fits = {keys.get(key, key): fit for key, fit in self._fits.items()}
        self._key = keys.get(self._key, self._key)

    def follow(self):
        """The regions, or the image, may be others: what was found in what is no
        longer there is put away, and looked for anew in a moment."""
        late, waits = False, False
        for region in self._pane.regions if self._fits else ():
            fit = self._fits.get(region.key)
            if fit is not None and fit.image is not None and not fit.is_of(self._pane.current_image_data, region):
                if self._key == region.key:
                    self._stop()
                fit.put_away()
                late = True
            waits = waits or fit is not None and fit.waits
        if late:
            self.changed.emit()
        if waits:
            self._soon.start(PAUSE_MS)

    def close(self):
        """The pane goes."""
        self._soon.stop()
        self._stop()
        self._fits.clear()  # (they have the image, too)

    def why_not(self, region):
        """Why there is no source to look for in ``region`` of the image shown,
        "" if there can be one. (CASA would say something else, ten seconds
        later, or find a source of nothing.)"""
        if self._pane.current_wcs is None:  # (it is looked for on the sky)
            return NO_SKY
        if self._product()[1]:
            return ""  # (the values shown are of something else)
        found = self._pane.measured(region)
        if not found.values:
            return BLANK
        return ALL_THE_SAME if found.statistics["Min"] == found.statistics["Max"] else ""

    def _product(self):
        """(the Stokes product that CASA is to fit; the same, if it is another than
        the one shown, else ""). It fits only the planes an image has: of L, V/I and
        the like that is Stokes I. (The file of a difference holds what is shown alone)"""
        shown = self._pane.stokes_combo.currentText()
        if self._pane.compared is not None:
            return "", ""
        product = shown if shown in (*STANDARD_STOKES, *CORRELATIONS) else "I"
        return product, product if product != shown else ""

    # ------------------------------------------------------------ the process
    def _start_next(self):
        pane = self._pane
        due = [region for region in pane.regions if not region.away and region.key in self._fits]
        due = [region for region in due if self._fits[region.key].waits]
        if self._task is not None or not due or pane.current_image_data is None:
            return
        if len(_running) >= AT_ONCE or is_busy() or pane.page.player.playing or pane.passing is not None:
            self._soon.start(PAUSE_MS)
            return
        self._start(pane.selected_region if pane.selected_region in due else due[0])

    def _start(self, region):
        pane, fit = self._pane, self._fits[region.key]
        fit.image, fit.place = pane.current_image_data, _place(region)
        held = region_pixels(*fit.place, fit.image.shape)
        if pane.written_again() is not None:  # (CASA would fit another image)
            self._cannot(fit, WRITTEN_AGAIN)
            return
        try:
            if held is None:
                raise ValueError("no pixel in it")
            # CASA fits the file itself: at a lower resolution fewer pixels are shown
            box = imfit_box(pane.roi_at_full_resolution(held[0]), pane._full_image_shape)
        except ValueError as e:
            logger.info("No box to fit in: %s", e)
            self._cannot(fit, TOO_SMALL)
            return
        why = self.why_not(region)
        if why:
            self._cannot(fit, f"{why}.")
            return
        product, fit.product = self._product()
        writer = pane.writer_of_shown(SHOWN)
        self._key = region.key
        self._task = task = CasaTask("fit_shown", LONGEST_S, {
            "image": SHOWN if writer else os.path.abspath(pane.imagename), "box": box, "background": fit.background,
            "stokes": product, "write": writer and pickle.dumps((writer[0], writer[1:])).hex(),
        }, FITTER)
        _running.add(task)
        threading.Thread(target=self._run, args=(task,), name="fit", daemon=True).start()

    def _cannot(self, fit, why):
        """The source is not looked for: ``why``. The next one may be."""
        fit.problem = why
        self.changed.emit()
        self._soon.start(0)

    def _run(self, task):
        """On a thread, which waits for the process."""
        try:
            found = task.run()
        except Exception as e:
            found = e
        if not task.stopped:
            try:
                self._ended.emit(task, found)
            except RuntimeError:
                pass  # the pane has gone at this moment

    def _stop(self):
        task, self._task, self._key = self._task, None, None
        if task is not None:
            task.stop()
            _running.discard(task)

    def _take(self, task, found):
        """The process has ended with what it ``found``."""
        if task is not self._task:
            return
        region = next((one for one in self._pane.regions if one.key == self._key), None)
        fit, self._task, self._key = self._fits[self._key], None, None
        _running.discard(task)
        if isinstance(found, Exception):
            fit.problem = TOO_LONG if isinstance(found, subprocess.TimeoutExpired) else STOPPED
            if isinstance(found, CasaMissing):
                fit.problem = str(found)
            fit.details = str(found)
            logger.warning("The fit of a source failed: %s", found)
        elif not found["success"]:
            fit.problem = found.get("reason") or FAILED
            fit.details = f"{found['error']}\n\n{found['traceback']}".strip()
            logger.warning("The fit of a source failed: %s", fit.details)
        elif not SOURCE <= found["results"].keys():  # (with a background, that can be all it finds)
            fit.problem = NOTHING_FOUND if fit.background else NOT_SETTLED
        else:
            fit.numbers = found["results"]
            self._look_at(fit)
            if region is not None:
                from ..core.fit_block import log_source  # (which has the words of a fit from here)

                log_source(self._pane, region, fit)
        self.changed.emit()
        self._soon.start(0)

    def _look_at(self, fit):
        """Where the source found is on the picture, whether it is one of its
        region, and what it leaves over there."""
        from ..core.region_commands import region_image  # (which has the numbers of a region from here)

        found, image = fit.numbers, region_image(self._pane)
        if image.place is None:
            return  # (its coordinates are of no use to the picture)
        frame, turn = image.own_frame, math.radians(found["pa_deg"])
        x, y = (float(v) for v in image.pixels(frame, math.degrees(found["ra_rad"]), math.degrees(found["dec_rad"])))
        if not (math.isfinite(x) and math.isfinite(y)):
            fit.settled = False
            return
        # (steps on the sky are to the west and to the north; the angle goes from the north through the east)
        to_pixels = np.linalg.inv(image.steps(frame, at=(x, y)))
        along = to_pixels @ (-math.sin(turn), math.cos(turn)) * found["major_arcsec"] / 2
        across = to_pixels @ (-math.cos(turn), -math.sin(turn)) * found["minor_arcsec"] / 2
        fit.ellipse = np.array([x, y]), along, across
        x1, x2, y1, y2 = region_pixels(*fit.place, fit.image.shape)[0]
        fit.settled = (
            x1 - 0.5 <= x <= x2 - 0.5 and y1 - 0.5 <= y <= y2 - 0.5
            and math.hypot(*along) <= math.hypot(x2 - x1, y2 - y1)
        )
        reach = np.hypot(along, across)  # (of the ellipse from its middle, in x and in y)
        fit.is_cut = bool(np.any(2 * reach > (x2 - x1, y2 - y1)))
        if fit.product or not np.hypot(*across) > 0:
            return
        fit.sunk = _sunk(found, fit.image[x1:x2, y1:y2])
        every = math.ceil(max(x2 - x1, y2 - y1) / MOST_PIXELS)
        at_x, at_y = np.mgrid[x1:x2:every, y1:y2:every]
        # (in half axes from the middle)
        u, v = np.tensordot(np.linalg.inv(np.column_stack([along, across])), [at_x - x, at_y - y], axes=1)
        left = fit.image[at_x, at_y] - found["peak_flux"] * np.exp2(-(u * u + v * v)) - found.get("offset", 0.0)
        left = left[np.isfinite(left)]
        fit.left = float(np.sqrt(np.mean(left * left))) if left.size else None

    # ----------------------------------------------------------- for the picture
    def ellipses(self, image):
        """[(region, its ellipse)] of the sources found in ``image``, the values
        that a picture shows."""
        found = ((region, self._fits[region.key]) for region in self._pane.regions if region.key in self._fits)
        return [(region, fit.ellipse) for region, fit in found if fit.ellipse and fit.settled and fit.image is image]


class FittingMixin:
    """Fits the source in the selected region of the active pane.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``tab_widget``
    """

    def fit_2d_gaussian(self):
        """Measure > Fit a source: in the selected region, at once. What is found
        is told on the page Measure."""
        pane = self.tab_widget.currentWidget()
        if not pane or not pane.imagename:
            say_image_needed(self)
            return
        if pane.selected_region is None or not pane.current_roi:
            say_region_needed(self)
            return
        pane.page.player.stop()  # (it is of the image on screen)
        pane.page.show_page("Measure")
        pane.fits.fit(pane.selected_region)
        pane.show_fit_block()
