"""
The Profile: the values of the image along a line, or through a centre either
way. The cut is drawn with the mouse (tools/measuring.py); its plot stands over
the picture (tools/profile_panel.py) and goes with it.
"""

import logging
import math
import os
from typing import NamedTuple, Optional

import numpy as np
from PyQt5.QtCore import Qt

from ..processing.fits_io import image_stem
from ..processing.line_cut import Line, values_at
from ..processing.stokes import product_unit
from ..shape_annotations import pixel_scales_deg
from ..ui.product_names import product_words
from .measuring import ENDS, PROFILE, ends_of, point_text, take_off
from .preview import contrast_colors, halo

logger = logging.getLogger(__name__)


def values_along(data, x1, y1, x2, y2, width=1):
    """The values of the image ``data`` [x, y] along the line from (x1, y1)
    to (x2, y2), in pixels: (xs, ys, values) at points a pixel or less
    apart, both ends included, each interpolated linearly between the
    middles of the pixels round it. NaN off the image, and beside a blank.
    Of a line ``width`` pixels wide the values are the means across it, of
    what is not blank there."""
    line = Line([(x1, y1), (x2, y2)])
    if width == 1:
        return line.x, line.y, values_at(data, line.x, line.y)
    across = values_at(data, *line.across(width))
    known = np.isfinite(across)
    count = known.sum(axis=1)
    total = np.where(known, across, 0).sum(axis=1)
    return line.x, line.y, np.divide(total, count, out=np.full(len(count), np.nan), where=count > 0)


def spread(values):
    """How far it is from the lowest of the ``values`` to the highest: nothing where pixels are
    all the same, and what is taken between them differs only in how it was rounded."""
    low, high = float(np.min(values)), float(np.max(values))
    return high - low if high - low > 1e-12 * max(abs(low), abs(high)) else 0.0


def full_width(distances, values):
    """The one clear peak of a cut: (the level halfway between the lowest
    and the highest value, the distances at which the cut crosses it on
    either side). ValueError says why there is none."""
    lowest, highest = np.nanmin(values), np.nanmax(values)
    peak = int(np.nanargmax(values))
    if highest - lowest < 0.2 * abs(lowest):
        raise ValueError("the peak does not stand out enough")
    if peak < len(values) * 0.05 or peak > len(values) * 0.95:
        raise ValueError("the peak is too close to an end")
    half = (highest + lowest) / 2
    crossings = np.count_nonzero(np.diff((values > half).astype(int)))
    if crossings != 2:
        raise ValueError(f"no single peak ({crossings} crossings of the half level)")
    # A peak falls off on both sides: a side that rises more often than it
    # falls is not one
    for side in (values[:peak], values[peak:][::-1]):
        if len(side) > 3 and np.count_nonzero(np.diff(side) < 0) > (len(side) - 1) * 0.5:
            raise ValueError("the values do not fall off from the peak")

    def crossing(outside, inside):
        """Where the line between two neighbouring points is at the half level."""
        if np.isnan(values[outside]):
            raise ValueError("the peak runs into blank pixels")
        part = (half - values[outside]) / (values[inside] - values[outside])
        return distances[outside] + part * (distances[inside] - distances[outside])

    left = np.flatnonzero(~(values[:peak] > half))[-1]
    right = peak + np.flatnonzero(~(values[peak:] > half))[0]
    return half, crossing(left, left + 1), crossing(right, right - 1)


class Gaussian(NamedTuple):
    """The Gaussian on a constant background that fits a cut best, each with the
    standard deviation of the fit."""

    base: tuple
    height: tuple  # over the ground
    centre: tuple
    width: tuple  # the full one, at half its height

    def at(self, distances):
        part = (np.asarray(distances) - self.centre[0]) / self.width[0]
        return self.base[0] + self.height[0] * np.exp(-4 * math.log(2) * part * part)


def fit_gaussian(distances, values):
    """The :class:`Gaussian` of a cut; ValueError says why there is none."""
    from scipy.optimize import curve_fit

    known = np.isfinite(values)
    x, y = np.asarray(distances)[known], np.asarray(values, dtype=float)[known]
    if len(x) < 5:
        raise ValueError("too few values")
    low, high = float(y.min()), float(y.max())
    if not spread(y):
        raise ValueError("all values are the same")
    reach, scale = float(np.ptp(x)), high - low
    over = x[y > (low + high) / 2]
    start = 0.0, 1.0, float(x[y.argmax()]), max(float(np.ptp(over)), reach / 50)

    def shape(x, base, height, centre, width):
        part = (x - centre) / width
        return base + height * np.exp(-4 * math.log(2) * part * part)

    try:
        # (in parts of the range: brightness temperatures are millions)
        best, covariance = curve_fit(shape, x, (y - low) / scale, p0=start, maxfev=4000)
    except RuntimeError:
        raise ValueError("none fits the values") from None
    errors = np.sqrt(np.diag(covariance))
    best[3] = abs(best[3])
    if not np.isfinite([*best, *errors]).all() or not x.min() <= best[2] <= x.max():
        raise ValueError("none fits the values")
    if best[3] > reach:  # (its foot is nowhere on the cut)
        raise ValueError("the cut is too short for one")
    return Gaussian(
        (low + best[0] * scale, errors[0] * scale), (best[1] * scale, errors[1] * scale),
        (best[2], errors[2]), (best[3], errors[3]),
    )


class Found(NamedTuple):
    """What is measured on the values of a cut."""

    peak: Optional[tuple]  # (half its height, where the cut crosses that on the left, and on the right)
    no_peak: str  # why there is none
    gaussian: Optional[Gaussian]
    no_gaussian: str  # why there is none, though it was wanted


def measure(profile, gaussian=False):
    """The full width of the one clear peak of ``profile``, and the ``gaussian``
    that fits it if that is wanted: what is :class:`Found`."""
    peak, no_peak, fitted, no_gaussian = None, "", None, ""
    try:
        if not np.isfinite(profile.values).any():
            raise ValueError("every pixel along the cut is blank, or off the image")
        peak = full_width(profile.distances, profile.values)
    except ValueError as e:
        no_peak = str(e)
    if gaussian:
        try:
            fitted = fit_gaussian(profile.distances, profile.values)
        except ValueError as e:
            no_gaussian = str(e)
    return Found(peak, no_peak, fitted, no_gaussian)


class Profile(NamedTuple):
    """The values along a cut, with what its plot and its table say of them: of
    the image it was taken from, which may not be the one on screen by then."""

    ends: tuple  # x1, y1, x2, y2 in pixels
    radial: bool  # whether its distances are from its middle
    width: int  # in pixels
    x: np.ndarray
    y: np.ndarray
    distances: np.ndarray
    unit: str  # of those: "arcsec" or "pixels"
    values: np.ndarray
    quantity: str
    value_unit: str
    sky_axes: tuple  # ("RA", "Dec", "deg") or as MeasuringMixin._sky_axes has it
    sky_ends: Optional[tuple]  # the place of either end on the sky, None off it
    image: str  # its title
    stokes: str
    stem: str  # the path of a file of it, without its ending

    @property
    def title(self):
        x1, y1, x2, y2 = self.ends
        return f"{self.image}, {product_words(self.stokes)}: pixel {point_text(x1, y1)} to {point_text(x2, y2)}"

    @property
    def short_title(self):
        """The same with a long name of the image shortened in its middle: a
        title is broken into lines at its spaces only."""
        name = self.image if len(self.image) <= 64 else f"{self.image[:38]}…{self.image[-25:]}"
        return self._replace(image=name).title


class ProfileMixin:
    """The Profile tool of a pane: cuts along a line or through a centre.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``canvas``, ``content_changed``, ``current_image_data``,
    ``current_wcs``, ``distance_line``, ``region_tool_changed``,
    ``remember_change``, ``share_tool``, ``shown_suffix``, ``shown_title``,
    ``show_status_message``, ``source_folder``, ``source_path``,
    ``stokes_combo``, ``value_unit``, ``window``, MeasuringMixin and
    RulerMixin's ``_distance_text``

    ``_profile_cut`` is the cut there is, ``{"x1", "y1", "x2", "y2", "radial",
    "plotted"}``, the last once the mouse has let go of it: a time-distance map
    takes it for its line then (analysis/subject.py). ``_profile_marks`` are the
    artists of it in a figure.
    """

    profile_panel = None  # the plot, once there was one
    profile_width = 1  # of the cut, in pixels
    _cut_reach = None  # (angle, length) of the last cut through a centre

    def _toggle_profile_mode(self, checked):
        """The Profile is taken, or put away: the cut and its plot stay."""
        self._profile_mode = checked
        if not checked:
            self.give_up_measuring()
        self.region_tool_changed()  # (the regions are left be while measuring)
        self.refresh_measurements()
        if checked:
            self.canvas.setCursor(Qt.CrossCursor)
            self.share_tool()  # (on a compare page, every pane's)

    def profile_step(self):
        """How far one is with a cut, for the line of the tool's card."""
        if self._profile_start is not None:
            return "end"
        if self._profile_method == "radial":
            return "round it" if self._profile_cut is not None else "centre"
        return "there" if self._profile_cut is not None else "begin"

    def set_profile_way(self, way):
        """Cuts go along a "line", or through a centre ("radial"): so does the
        one there is, from its first end or from its middle."""
        if way == self._profile_method:
            return
        self._profile_method = way
        self.give_up_measuring()
        cut = self._profile_cut
        if cut is not None:
            self.remember_change("Profile", cut)
            self.put_cut(ends_of(cut), way == "radial")
        self.share_tool()
        self.refresh_measurements()

    # -------------------------------------------------------------- the cut
    def cut_is_radial(self):
        """Whether the cut goes through a centre: the one there is, or the next."""
        cut = self._profile_cut
        return cut["radial"] if cut is not None else self._profile_method == "radial"

    def put_cut(self, line, radial=False, done=True):
        """The cut goes along ``line`` (x1, y1, x2, y2): its plot shows that at
        once, and says what it is once the mouse has let go (``done``)."""
        x1, y1, x2, y2 = line
        self._profile_cut = dict(zip(ENDS, line), radial=radial, plotted=done)
        if radial:
            angle = math.degrees(math.atan2(y2 - y1, x2 - x1))
            self._cut_reach = angle, math.hypot(x2 - x1, y2 - y1) / 2
        self.refresh_measurements()
        if not done:
            self._say_line(PROFILE, line)
            return
        self.content_changed.emit()  # (it is the line of a time-distance map, too)
        found = None
        if self.profile_panel is not None:
            self.profile_panel.make_way(self.profile_panel.cut_on_picture())
            found = self.profile_panel.profile
        if found is not None:
            self.show_status_message(
                f"Profile of {len(found.values)} points from pixel {point_text(x1, y1)} to {point_text(x2, y2)}"
                + ("" if found.unit == "arcsec" or not self.current_wcs else ", in pixels: it leaves the sky")
            )

    def cut_through(self, x, y):
        """The cut goes through (x, y), as long as the last one did and the way
        that went; the first one along a row, over half of what is shown."""
        if self._cut_reach is None:
            left, right = self._nav_axes().get_xlim()
            self._cut_reach = 0.0, float(max(round(abs(right - left) / 4), 1))
        angle, length = self._cut_reach
        dx, dy = length * math.cos(math.radians(angle)), length * math.sin(math.radians(angle))
        self.remember_change("Profile", self._profile_cut)
        self.put_cut((x - dx, y - dy, x + dx, y + dy), radial=True)

    def show_profile(self, x1, y1, x2, y2, radial=False):
        """The cut from (x1, y1) to (x2, y2), pixels of the image, and its plot."""
        self.remember_change("Profile", self._profile_cut)
        self.put_cut((x1, y1, x2, y2), radial)

    def set_profile_width(self, width):
        """The cut is so many pixels wide: its values are the means across it."""
        self.profile_width = width
        self.refresh_profile()

    def refresh_profile(self):
        """The plot is of the cut there is, on the image as it is now; away
        without one."""
        panel = self.profile_panel
        if self._profile_cut is None:
            if panel is not None:
                panel.hide()
            return
        if panel is None:
            from .profile_panel import ProfilePanel

            panel = self.profile_panel = ProfilePanel(self)
        panel.show_cut()

    def make_profile(self, cut):
        """The :class:`Profile` of ``cut`` on the image shown."""
        x1, y1, x2, y2 = ends = ends_of(cut)
        xs, ys, values = values_along(self.current_image_data, *ends, width=self.profile_width)
        length, unit, sky_ends = math.hypot(x2 - x1, y2 - y1), "pixels", None
        if self.current_wcs:
            try:
                sky_ends = self._sky_point(x1, y1), self._sky_point(x2, y2)
                # (the pixels need not be square)
                scale_x, scale_y = (v * 3600 for v in pixel_scales_deg(self.current_wcs))
                length, unit = math.hypot((x2 - x1) * scale_x, (y2 - y1) * scale_y), "arcsec"
            except Exception:
                logger.info("Profile in pixels: an end of the cut is off the sky", exc_info=True)
                sky_ends = None
        start = -length / 2 if cut["radial"] else 0.0
        return Profile(
            ends, cut["radial"], self.profile_width, xs, ys, np.linspace(start, start + length, len(values)), unit,
            values, *self._profile_quantity(), self._sky_axes(), sky_ends, self.shown_title(),
            self.stokes_combo.currentText(),
            os.path.join(self.source_folder(), f"{image_stem(self.source_path())}{self.shown_suffix()}_profile"),
        )

    def sky_along(self, profile):
        """The sky coordinates of the points of ``profile``, a cut of the image
        shown: an array [point, (longitude, latitude)]."""
        # (Point by point: a point off the sky raises here, where CASA's
        # toworldmany carries on and gives wrong numbers for the whole line)
        return np.array([self._sky_point(x, y) for x, y in zip(profile.x, profile.y)])

    def _profile_quantity(self):
        """What the image's values are, and their unit: ("Flux", "Jy/beam"),
        ("Brightness temperature", "K"), or a ratio or an angle by the name
        of the product, ("Vfrac", "")."""
        product, unit = self.stokes_combo.currentText(), self.value_unit()
        if product_unit(product, "Jy") != "Jy":
            return product, unit
        kind = unit.upper()
        if kind == "K":
            return "Brightness temperature", unit
        return ("Flux" if kind.startswith("JY") else "Value"), unit

    def profile_over_time(self):
        """The cut as the line of a time-distance map, on that page of the Time
        series window."""
        from .distance_line import DistanceLine

        cut = self._profile_cut
        if cut is None:
            return
        line = DistanceLine([(cut["x1"], cut["y1"]), (cut["x2"], cut["y2"])], self.profile_width)
        self.remember_change("Line", self.distance_line)
        self.distance_line = line
        self.window().show_time_series("Time–distance")

    # ----------------------------------------------------------- in a figure
    def _draw_profile_cut(self):
        """The cut on the axes of a figure, one through a centre with a star there."""
        take_off(self._profile_marks)
        cut = self._profile_cut
        if self._nav_axes() is None or cut is None:
            return
        line, shadow = contrast_colors(self)
        xs, ys = [cut["x1"], cut["x2"]], [cut["y1"], cut["y2"]]
        self._profile_marks.append(
            self._line_mark(
                xs, ys, "-", color=line, linewidth=1.5, marker="o", markersize=6, path_effects=halo(shadow, 1.5)
            )
        )
        if cut["radial"]:
            self._profile_marks.append(self._point_mark(sum(xs) / 2, sum(ys) / 2, "*", 14, zorder=10))
