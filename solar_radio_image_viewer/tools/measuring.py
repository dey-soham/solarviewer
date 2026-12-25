"""
What the Ruler and the Profile tools share: the points they take on the
image, the line that follows the mouse, giving it up with Esc, and their
marks drawn again whenever the image is.
"""

import logging
from contextlib import suppress

from PyQt5.QtCore import Qt

from ..shape_annotations import world_degrees
from .geometry import snap_to_axis
from .preview import contrast_colors, dashed_pen, halo, halo_pen, measure_preview
from .roi_stats import shift_held

logger = logging.getLogger(__name__)

GIVEN_UP = "Line given up: click the first point again"


def length_text(arcsec):
    """An angle as the Ruler writes it: 36.10″, or 52.83′ from a minute on."""
    return f"{arcsec / 60:.2f}′" if arcsec >= 60 else f"{arcsec:.2f}″"


def point_text(x, y):
    return f"{x:.1f}, {y:.1f}"


def take_off(marks):
    """The Matplotlib artists ``marks`` off their axes, and out of the list
    (those of a figure that was cleared are gone already)."""
    for mark in marks:
        with suppress(NotImplementedError, ValueError):
            mark.remove()
    marks.clear()


class MeasuringMixin:
    """The Ruler's and the Profile's points, marks and preview line.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``canvas``, ``current_image_data``, ``current_wcs``, ``imagename``,
    ``_nav_axes``, ``_clear_ruler``, ``_draw_ruler``, ``_ruler_ends``,
    ``_ruler_mode``, ``_ruler_start``, ``_clear_profile``,
    ``_draw_profile_cut``, ``_profile_cut``, ``_profile_dialog``,
    ``_profile_mode``, ``_profile_start``, ``show_status_message``,
    ``content_changed``

    A tool keeps its points, in pixels of the image, and draws its marks
    from them: a figure drawn afresh has them again, and they go with the
    sky under them as the regions do (RenderingMixin._move_marks).
    """

    distance_line = None  # that of a time-distance map (tools/distance_line.py)

    def _in_measurement_mode(self):
        """Whether the Ruler or the Profile is the tool in use."""
        return self._ruler_mode or self._profile_mode

    def _measuring_now(self):
        """Whether a ruler or profile line is being drawn: from its first
        click to its second its preview is over the canvas."""
        return self._ruler_start is not None or self._profile_start is not None

    # ----------------------------------------------------------- the mouse
    def _measure_point(self, event):
        """Where on the image the mouse at ``event`` is, in pixels; None
        anywhere else (the colorbar is a plot too, of its own numbers)."""
        ax = self._nav_axes()
        if ax is None or event.inaxes is not ax:
            return None
        return event.xdata, event.ydata

    def _measure_clicked(self, event):
        """The point a left click takes, or None."""
        return self._measure_point(event) if event.button == 1 else None

    def _line_to(self, start, point, event):
        """The line (x1, y1, x2, y2) from ``start`` to ``point``: along a
        row or a column of the image with Shift."""
        x1, y1 = start["x"], start["y"]
        if shift_held(event):
            point = snap_to_axis(x1, y1, *point)
        return x1, y1, *point

    def _following_line(self, start, event):
        """The line from ``start`` to the mouse as it moves, or None: while
        nothing is begun, off the image, or while the mouse moves the view
        (the line would be in the way)."""
        if start is None:
            return None
        gui = event.guiEvent
        if gui is not None and gui.buttons() & (Qt.MiddleButton | Qt.RightButton):
            measure_preview(self).end()
            return None
        point = self._measure_point(event)
        return self._line_to(start, point, event) if point is not None else None

    def _preview_lines(self, lines):
        """``lines``, each (start, end, width, opacity), over the image."""
        line, shadow = contrast_colors(self)
        measure_preview(self).show_lines(
            self._nav_axes(),
            [(start, end, dashed_pen(line, width, alpha)) for start, end, width, alpha in lines],
            halo_pen(shadow, 1.2),
        )

    def _on_measure_key(self, event):
        """Esc gives up the line being drawn, or the cut whose dialog is
        open: the tool waits for a first click again."""
        if event.key == "escape" and self.give_up_measuring():
            self.show_status_message(GIVEN_UP)
            self.canvas.key_taken = True  # (not the window's key as well)

    def give_up_measuring(self):
        """No line begun and not finished any more. Whether there was one."""
        ruler = self._ruler_start is not None
        cut = self._profile_start is not None or self._profile_dialog is not None
        if ruler:
            self._clear_ruler()
        if cut:
            self._clear_profile()
        return ruler or cut

    # ----------------------------------------------------------- the marks
    def _point_mark(self, x, y, marker="o", size=6, **kwargs):
        """A point on the image, in the colours that stand out on it."""
        line, shadow = contrast_colors(self)
        return self._line_mark([x], [y], marker, markersize=size, color=line, path_effects=halo(shadow, 0), **kwargs)

    def _line_mark(self, xs, ys, style, **kwargs):
        (mark,) = self._nav_axes().plot(xs, ys, style, **kwargs)
        return mark

    def measured_points(self):
        """What the tools have on the image, as (points, their names, x and
        y in turn): the ruler's ends, the profile's cut, the line of a
        time-distance map."""
        found = []
        if self._ruler_ends is not None:
            found.append((self._ruler_ends, ("x1", "y1", "x2", "y2")))
        if self._profile_cut is not None:
            found.append((self._profile_cut, ("x1", "y1", "x2", "y2")))
        if self.distance_line is not None:
            found.append(self.distance_line.marks)
        return found

    def restore_line(self, line):
        """The line of the time-distance map is ``line`` again (None: there
        is none). Returns what it was till now."""
        till_now, self.distance_line = self.distance_line, line
        self._refresh_overlays()
        self.content_changed.emit()
        return till_now

    def redraw_measurements(self):
        """The tools' marks on the image as it is drawn now, in the colours
        that stand out on it. A line begun on another image is given up, and
        what lies off this one goes."""
        if getattr(self, "_passing_image", False):
            return  # (as RoiStatsMixin.init_region_editor)
        if self._measured_image != self.imagename:
            self.give_up_measuring()
        nx, ny = self.current_image_data.shape[:2]

        def gone(line):
            """Whether a line's middle is off the image."""
            if line is None:
                return False
            x, y = (line["x1"] + line["x2"]) / 2, (line["y1"] + line["y2"]) / 2
            return not (-0.5 <= x <= nx - 0.5 and -0.5 <= y <= ny - 0.5)

        if gone(self._ruler_ends):
            self._clear_ruler()
        if gone(self._profile_cut):
            self._clear_profile()
        self._draw_ruler()
        self._draw_profile_cut()

    # ------------------------------------------------------------- the sky
    def _sky_axes(self):
        """What the image's sky coordinates are called, and their unit:
        ("Solar X", "Solar Y", "arcsec") or ("RA", "Dec", "deg")."""
        from ..core.compare_sync import frame_kind

        return ("Solar X", "Solar Y", "arcsec") if frame_kind(self) == "solar" else ("RA", "Dec", "deg")

    def _sky_point(self, x, y):
        """The sky coordinates of pixel (x, y), in the unit _sky_axes says:
        Solar X and Y either side of the Sun's centre, RA from 0 to 360°.
        Raises off the sky."""
        lon, lat = world_degrees(self.current_wcs, x, y)
        if self._sky_axes()[2] == "arcsec":
            return tuple(((v + 180) % 360 - 180) * 3600 for v in (lon, lat))
        return lon % 360, lat
