"""
Ruler (distance measurement) tool for SolarViewer.
"""

import logging
import math

from PyQt5.QtCore import Qt

from ..shape_annotations import pixel_scales_deg
from .measuring import length_text, point_text, take_off
from .preview import contrast_colors, halo, measure_preview

logger = logging.getLogger(__name__)


class RulerMixin:
    """Ruler / angular distance measurement tool.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``canvas``, ``current_wcs``, ``imagename``, ``_measured_image``,
    ``refresh_tool_card``, ``region_tool_changed``, ``share_tool``, ``show_status_message``, and
    MeasuringMixin

    A measurement is drawn as a right-angled triangle: the measured line is
    the hypotenuse, and the legs show its horizontal and vertical parts, each
    labelled with its length. It is drawn in the colours that contrast with
    the colormap (see :func:`contrast_colors`).

    ``_ruler_start`` is the first click of a line, ``{"x", "y"}``, until the
    second; ``_ruler_ends`` the line measured last, ``{"x1", "y1", "x2",
    "y2"}``; ``_ruler_marks`` what is drawn of either.
    """

    def _toggle_ruler_mode(self, checked):
        """Toggle ruler mode for distance measurement"""
        self._ruler_mode = checked
        self.region_tool_changed()  # (the regions are left be while measuring)
        for cid in self._ruler_cids:
            self.canvas.mpl_disconnect(cid)
        self._ruler_cids = []
        if not checked:
            self._clear_ruler()
            self.show_status_message("Ruler off")
            return
        self.canvas.setCursor(Qt.CrossCursor)
        self._ruler_cids = [
            self.canvas.mpl_connect("button_press_event", self._ruler_on_click),
            self.canvas.mpl_connect("motion_notify_event", self._ruler_on_motion),
        ]
        self.share_tool()  # (on a compare page, every pane's)
        self.show_status_message(
            "Ruler: click two points to measure between them (Shift: along a row or a column)"
        )

    def ruler_step(self):
        """How far one is with a line, for the line of the tool's card."""
        if self._ruler_start is not None:
            return "end"
        return "there" if self._ruler_ends is not None else "begin"

    def _clear_ruler(self):
        """No line, whole or half drawn."""
        self._ruler_start = self._ruler_ends = None
        take_off(self._ruler_marks)
        self.refresh_tool_card()
        measure_preview(self).end()
        self.canvas.draw_idle()

    def _ruler_on_click(self, event):
        """The first click of a line, or the second, which measures it."""
        point = self._measure_clicked(event)
        if point is None:
            return
        if self._ruler_start is None:
            self._ruler_ends = None
            self._ruler_start = {"x": point[0], "y": point[1]}
            self._measured_image = self.imagename
            self._draw_ruler()
            self.canvas.draw_idle()
            self.show_status_message(
                f"From pixel {point_text(*point)}: click the second point "
                "(Shift: along a row or a column, Esc: give it up)"
            )
            return
        line = self._line_to(self._ruler_start, point, event)
        if line[:2] == line[2:]:
            return  # (a double click is one point)
        self._ruler_start = None
        self._ruler_ends = dict(zip(("x1", "y1", "x2", "y2"), line))
        measure_preview(self).end()
        self._draw_ruler()
        self.canvas.draw_idle()
        self.show_status_message(
            f"{self._distance_text(*line)} from pixel {point_text(*line[:2])} to {point_text(*line[2:])}"
        )
        self._log_distance(*line)

    def _ruler_on_motion(self, event):
        """The triangle follows the mouse from the first click to the second."""
        line = self._following_line(self._ruler_start, event)
        if line is None:
            return
        x1, y1, x2, y2 = line
        lines = [((x1, y1), (x2, y2), 1.2, 1.0)]
        if x1 != x2 and y1 != y2:
            lines += [((x1, y1), (x2, y1), 0.8, 0.9), ((x2, y1), (x2, y2), 0.8, 0.9)]
        self._preview_lines(lines)
        dx, dy = self._leg_texts(*line)
        self.show_status_message(
            f"{self._distance_text(*line)}, Δx {dx}, Δy {dy}: click the second point "
            "(Shift: along a row or a column, Esc: give it up)",
            flush=False,
        )

    # ------------------------------------------------------------ the marks
    def _draw_ruler(self):
        """The first point of a line, or the line measured, on the image."""
        take_off(self._ruler_marks)
        self.refresh_tool_card()
        if self._nav_axes() is None:
            return
        if self._ruler_start is not None:
            self._ruler_marks.append(self._point_mark(self._ruler_start["x"], self._ruler_start["y"]))
        elif self._ruler_ends is not None:
            self._ruler_marks += self._triangle_marks(**self._ruler_ends)

    def _triangle_marks(self, x1, y1, x2, y2):
        """The measured line with its length by its middle, on the side away
        from the legs, and the legs with theirs."""
        ax = self._nav_axes()
        line, shadow = contrast_colors(self)
        marks = [
            self._line_mark(
                [x1, x2],
                [y1, y2],
                "-o",
                color=line,
                linewidth=1.5,
                markersize=6,
                path_effects=halo(shadow, 1.5),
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

        offset, ha, va = _distance_label_placement(x1, y1, x2, y2)
        label(self._distance_text(x1, y1, x2, y2), (x1 + x2) / 2, (y1 + y2) / 2, offset, ha, va, 10)
        if x1 == x2 or y1 == y2:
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


def _distance_label_placement(x1, y1, x2, y2):
    """Offset (points) and alignment putting the distance label beside the
    midpoint on the far side from the right-angle corner, so it keeps clear
    of the legs and their labels; above a horizontal line, right of a vertical one."""
    away_x = (x1 + x2) / 2 - x2  # from the corner (x2, y1) to the midpoint
    away_y = (y1 + y2) / 2 - y1
    if away_x == 0:
        return (6, 0), "left", "center"  # vertical line
    if away_y == 0:
        return (0, 6), "center", "bottom"  # horizontal line
    dx, dy = (6 if away_x > 0 else -6), (6 if away_y > 0 else -6)
    return (dx, dy), ("left" if dx > 0 else "right"), ("bottom" if dy > 0 else "top")
