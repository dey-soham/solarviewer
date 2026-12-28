"""
The Ruler: the angle on the sky between two points of the image, how that is in
solar radii and megametres where the Sun is on it, and the way it goes.
"""

import logging
import math

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from ..processing.plasma import R_SUN_KM
from ..shape_annotations import pixel_scales_deg, world_degrees
from ..ui.messages import toast
from ..utils.saved_settings import saved
from .measuring import ENDS, RULER, ends_of, length_text, point_text, take_off
from .preview import contrast_colors, halo

logger = logging.getLogger(__name__)

LEGS = "ruler/legs"  # the setting: whether how far a line goes along rows and columns is drawn
THROUGH = 0.2  # a line that passes the Sun's centre by less of its radius goes through it


def position_angle(start, end, to_west=False):
    """The way from ``start`` to ``end``, places on the sky (longitude and
    latitude in degrees), as an angle from north through east, 0 to 360°.
    ``to_west``: the longitude grows to the west, as Solar X does."""
    (lon1, lat1), (lon2, lat2) = (tuple(map(math.radians, place)) for place in (start, end))
    across = lon2 - lon1
    east = math.sin(across) * math.cos(lat2)
    north = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(across)
    return math.degrees(math.atan2(-east if to_west else east, north)) % 360


def _three_digits(value):
    """``value`` as "1.50", "10.4" or "1,050": with the zeros at its end, for
    a text that stands still while an end of the line is dragged."""
    decimals = 2 - math.floor(math.log10(value)) if value else 2
    return f"{round(value, decimals):,.{max(0, decimals)}f}"


class RulerMixin:
    """The Ruler of a pane.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``canvas``, ``current_wcs``, ``disk_is_outside``, ``region_tool_changed``,
    ``share_tool``, ``shown_title``, ``show_status_message``,
    ``sun_on_image``, and MeasuringMixin

    The line is painted over the picture (measuring.MeasureLayer) with its
    length at its middle. In a figure (core/pane_figure.py) it is drawn by
    Matplotlib: ``_ruler_marks`` are the artists of that.
    """

    def _toggle_ruler_mode(self, checked):
        """The Ruler is taken, or put away: the line it has measured stays."""
        self._ruler_mode = checked
        if not checked:
            self.give_up_measuring()
        self.region_tool_changed()  # (the regions are left be while measuring)
        self.refresh_measurements()
        if checked:
            self.canvas.setCursor(Qt.CrossCursor)
            self.share_tool()  # (on a compare page, every pane's)

    def ruler_step(self):
        """How far one is with a line, for the line of the tool's card."""
        if self._ruler_start is not None:
            return "end"
        return "there" if self._ruler_ends is not None else "begin"

    def put_ruler(self, line, done=True):
        """The ruler lies along ``line`` (x1, y1, x2, y2); ``done`` once the
        mouse has let go of it: then it says what it measures."""
        self._ruler_ends = dict(zip(ENDS, line))
        self.refresh_measurements()
        if not done:
            self._say_line(RULER, line)
            return
        text = f"{self._distance_text(*line)} from pixel {point_text(*line[:2])} to {point_text(*line[2:])}"
        angle = self._sky_angle(*line)
        self.show_status_message(
            text if angle is None else f"{text}; position angle {angle:.1f}°, from north through east"
        )

    @staticmethod
    def shows_legs():
        """Whether how far the line goes along the rows and the columns is drawn."""
        return saved(LEGS, False)

    # ----------------------------------------------------------- the lengths
    def _angular_lengths(self, x1, y1, x2, y2):
        """(Δx, Δy, distance) of a line in arcsec, by the image's pixel
        scales; None without sky coordinates."""
        if not self.current_wcs:
            return None
        try:
            scale_x, scale_y = (v * 3600 for v in pixel_scales_deg(self.current_wcs))
        except Exception:
            logger.warning("The image's pixel scale could not be read", exc_info=True)
            return None
        dx, dy = abs(x2 - x1) * scale_x, abs(y2 - y1) * scale_y
        return dx, dy, math.hypot(dx, dy)

    def _sky_angle(self, x1, y1, x2, y2):
        """The position angle of the line from its begin to its end, in degrees
        from north through east; None off the sky."""
        if not self.current_wcs:
            return None
        try:
            start, end = (world_degrees(self.current_wcs, x, y) for x, y in ((x1, y1), (x2, y2)))
            return position_angle(start, end, to_west=self._sky_axes()[0] == "Solar X")
        except Exception:
            logger.debug("The way of a line is not known", exc_info=True)
            return None

    def _lengths_on_sun(self, arcsec):
        """A length on the sky in (solar radii, megametres), at the distance of
        the Sun's centre; None where the Sun is not on the image."""
        centre, diameter, _where = self.sun_on_image()
        if centre is None or not diameter or self.disk_is_outside(centre):
            return None
        radii = arcsec / (diameter * 30)
        return radii, radii * R_SUN_KM / 1000

    def _distance_text(self, x1, y1, x2, y2):
        pixels = f"{math.hypot(x2 - x1, y2 - y1):.1f} px"
        lengths = self._angular_lengths(x1, y1, x2, y2)
        return pixels if lengths is None else f"{length_text(lengths[2])} ({pixels})"

    def _leg_texts(self, x1, y1, x2, y2):
        """The lengths of a line's horizontal and vertical parts."""
        lengths = self._angular_lengths(x1, y1, x2, y2)
        if lengths is None:
            return f"{abs(x2 - x1):.1f} px", f"{abs(y2 - y1):.1f} px"
        return length_text(lengths[0]), length_text(lengths[1])

    def ruler_texts(self, line):
        """What stands at the line: its length and its position angle, and its
        length on the Sun where that is on the image."""
        lengths, angle = self._angular_lengths(*line), self._sky_angle(*line)
        if lengths is None:
            x1, y1, x2, y2 = line
            return [f"{math.hypot(x2 - x1, y2 - y1):.1f} px"]
        texts = [length_text(lengths[2]) + (f" · PA {angle:.1f}°" if angle is not None else "")]
        on_sun = self._lengths_on_sun(lengths[2])
        if on_sun is not None:
            texts.append(f"{_three_digits(on_sun[0])} R☉ · {_three_digits(on_sun[1])} Mm")
        return texts

    def ruler_table(self):
        """What the ruler measures, as text: a name, a number and its unit in
        each line, which a spreadsheet takes as cells."""
        line = ends_of(self._ruler_ends)
        x1, y1, x2, y2 = line
        lengths, angle = self._angular_lengths(*line), self._sky_angle(*line)
        rows = []
        if lengths is not None:
            rows.append(("Length", lengths[2], "arcsec"))
            for value, unit in zip(self._lengths_on_sun(lengths[2]) or (), ("R☉", "Mm")):
                rows.append(("Length", value, unit))
        rows.append(("Length", math.hypot(x2 - x1, y2 - y1), "px"))
        if angle is not None:
            rows.append(("Position angle", angle, "deg from north through east"))
        for name, value, pixels in zip(("Δx", "Δy"), lengths or (None, None), (x2 - x1, y2 - y1)):
            rows.append((name, abs(pixels), "px") if value is None else (name, value, "arcsec"))
        table = [f"Ruler on {self.shown_title()}", *(f"{name}\t{value:.9g}\t{unit}" for name, value, unit in rows)]
        for name, x, y in (("Begins at", x1, y1), ("Ends at", x2, y2)):
            table.append(f"{name}\t{x:.2f}\t{y:.2f}\tpx")
            if lengths is not None:
                try:
                    first, second = self._sky_point(x, y)
                    axis_x, axis_y, unit = self._sky_axes()
                    table.append(f"{name}\t{first:.9g}\t{second:.9g}\t{axis_x}, {axis_y} ({unit})")
                except Exception:
                    logger.debug("An end of the ruler is off the sky", exc_info=True)
        return "\n".join(table) + "\n"

    def copy_ruler(self):
        """Copy, on the tool's card."""
        if self._ruler_ends is not None:
            QApplication.clipboard().setText(self.ruler_table())
            toast(self, "Distance copied")

    def _log_distance(self, x1, y1, x2, y2):
        """The measurement as a table in the log console."""
        lengths = self._angular_lengths(x1, y1, x2, y2)
        pixels = abs(x2 - x1), abs(y2 - y1), math.hypot(x2 - x1, y2 - y1)
        print("\n" + "=" * 60)
        print("              LINE DISTANCE MEASUREMENT")
        print("=" * 60)
        head = f"  {'Point':<12} {'X (px)':<12} {'Y (px)':<12}"
        if lengths is not None:
            first, second, unit = self._sky_axes()
            head += f" {f'{first} ({unit})':<17} {f'{second} ({unit})':<17}"
        print(head)
        print("-" * 60)
        for name, x, y in (("Start", x1, y1), ("End", x2, y2)):
            row = f"  {name:<12} {x:<12.2f} {y:<12.2f}"
            if lengths is not None:
                try:
                    row += " {:<17.4f} {:<17.4f}".format(*self._sky_point(x, y))
                except Exception:
                    row += f" {'off the sky':<17}"
            print(row)
        print("-" * 60)
        for k, name in enumerate(("ΔX", "ΔY", "Distance")):
            row = f"  {name:<12} {pixels[k]:>12.2f} px"
            if lengths is not None:
                row += f" {lengths[k]:>14.2f} arcsec"
                if lengths[k] >= 60:
                    row += f" {lengths[k] / 60:>10.2f} arcmin"
            print(row)
        print("=" * 60 + "\n")

    # ----------------------------------------------------- the words at it
    def side_for_words(self, x1, y1, x2, y2):
        """The way from the line to its words, (to the right, up): away from its
        legs where they are shown, else from the Sun (or the middle of what is
        shown, where that is not known), which the words would cover. By a
        line through that they stand above, or to the right if it is upright."""
        if self.shows_legs() and x1 != x2 and y1 != y2:
            return x1 - x2, y2 - y1  # (the right angle is at the end's x and the begin's y)
        right, up = y1 - y2, x2 - x1
        if up < 0 or (up == 0 and right < 0):
            right, up = -right, -up
        centre, diameter, _words = self.sun_on_image()
        if centre is not None and diameter and not self.disk_is_outside(centre):
            radius = diameter / 120 / pixel_scales_deg(self.current_wcs)[0]
        else:
            ax = self._nav_axes()
            spans = ax.get_xlim(), ax.get_ylim()
            centre, radius = [sum(span) / 2 for span in spans], abs(spans[0][1] - spans[0][0]) / 4
        towards = (centre[0] - (x1 + x2) / 2) * right + (centre[1] - (y1 + y2) / 2) * up
        if towards > THROUGH * radius * math.hypot(right, up):
            return -right, -up
        return right, up

    # ----------------------------------------------------------- in a figure
    def _draw_ruler(self):
        """The line on the axes of a figure, as the screen has it."""
        take_off(self._ruler_marks)
        if self._nav_axes() is not None and self._ruler_ends is not None:
            self._ruler_marks += self._line_marks(*ends_of(self._ruler_ends))

    def _line_marks(self, x1, y1, x2, y2):
        """The measured line with what it measures by its middle, on the side
        away from its legs, and those with theirs if they are shown."""
        ax = self._nav_axes()
        line, shadow = contrast_colors(self)
        marks = [
            self._line_mark(
                [x1, x2], [y1, y2], "-o", color=line, linewidth=1.5, markersize=6, path_effects=halo(shadow, 1.5)
            )
        ]

        def label(text, x, y, offset, ha, va, size):
            marks.append(
                ax.annotate(
                    text,
                    (x, y),
                    xytext=offset,
                    textcoords="offset points",
                    ha=ha,
                    va=va,
                    fontsize=size,
                    color=line,
                    bbox=dict(boxstyle="round,pad=0.25", facecolor=shadow, alpha=0.6, edgecolor="none"),
                    annotation_clip=True,
                )
            )

        placed = _label_placement(*self.side_for_words(x1, y1, x2, y2))
        label("\n".join(self.ruler_texts((x1, y1, x2, y2))), (x1 + x2) / 2, (y1 + y2) / 2, *placed, 10)
        if x1 == x2 or y1 == y2 or not self.shows_legs():
            return marks  # (along a row or a column there are no legs)

        # The right angle is at the end's x and the start's y; the labels sit
        # on the outer sides of the legs, away from the hypotenuse
        marks.append(
            self._line_mark(
                [x1, x2, x2], [y1, y1, y2], "--", color=line, linewidth=0.8, path_effects=halo(shadow, 0.8)
            )
        )
        dx, dy = self._leg_texts(x1, y1, x2, y2)
        below = y2 > y1  # the hypotenuse is above the horizontal leg
        label(dx, (x1 + x2) / 2, y1, (0, -6 if below else 6), "center", "top" if below else "bottom", 8)
        right = x2 > x1  # the hypotenuse is left of the vertical leg
        label(dy, x2, (y1 + y2) / 2, (6 if right else -6, 0), "left" if right else "right", "center", 8)
        return marks


def _label_placement(right, up):
    """The offset (points) and the alignment that put a label beside the middle
    of a line, on the side of it that is so far to the ``right`` and ``up``."""
    dx, dy = (0 if not way else 6 if way > 0 else -6 for way in (right, up))
    return (dx, dy), {6: "left", 0: "center", -6: "right"}[dx], {6: "bottom", 0: "center", -6: "top"}[dy]
