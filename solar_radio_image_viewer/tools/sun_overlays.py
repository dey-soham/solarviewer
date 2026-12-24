"""
The Sun grid (lines of heliographic longitude and latitude on the disk) and
the scale bar with its compass, of the image shown: their settings windows
and their drawing (processing/sun_artists.py).

The grid is of the globe the image's observer saw (coordinates/sun_globe.py)
and lies on the solar disk: moved and sized with it, if the user placed that.
"""

import math

import numpy as np

from ..coordinates.sun_globe import compass_at, globe_seen, meridian_zero, pixels_of
from ..processing.image_meta import pixel_scales_deg
from ..processing.sky_view import wcs_kind
from ..processing.sun_artists import draw_scale_bar, draw_sun_grid, remove_sun_overlays

SUN_GRID_TIP = "Lines of heliographic longitude and latitude on the Sun's disk"
SCALE_BAR_TIP = "A bar of a round length, and which way north and east are"


class SunOverlaysMixin:
    """The Sun grid and the scale bar: their settings and drawing.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_cached_fits_header``, ``_cached_wcs_obj``, ``current_wcs``,
    ``imagename``, ``_observed_at``, ``scale_bar_style``,
    ``settings_window``, ``show_scale_bar_checkbox``,
    ``show_solar_disk_checkbox``, ``show_sun_grid_checkbox``,
    ``solar_disk_auto_compute``, ``solar_disk_center``,
    ``solar_disk_diameter_arcmin``, ``sun_grid_style``, ``sun_on_image``
    """

    _globe_found = None  # (the image's path, coordinate system and grid frame, its globe)

    def show_sun_grid_settings(self):
        from ..dialogs import SunGridSettingsDialog

        self.settings_window("sun grid", lambda: SunGridSettingsDialog(self, self.sun_grid_style))

    def show_scale_bar_settings(self):
        from ..dialogs import ScaleBarSettingsDialog

        self.settings_window("scale bar", lambda: ScaleBarSettingsDialog(self, self.scale_bar_style))

    def _no_sun_grid(self):
        """Why the image shown can have no Sun grid, or ""."""
        centre, diameter, words = self.sun_on_image()
        if centre is None:
            return words
        if diameter is None:
            return "the image has no observation date"
        return "" if all(map(math.isfinite, centre)) else "the Sun is not on this image's sky"

    def _globe(self):
        """The globe of the image shown (a sun_globe.Globe), the longitude the
        grid counts Stonyhurst's 0 as, and the Sun's axes in RA/Dec."""
        key = self.imagename, self.current_wcs, self.sun_grid_style["frame"]
        known = self._globe_found
        if known is None or known[0] != key[0] or known[1] is not key[1] or known[2] != key[2]:
            from ..coordinates.observer import sun_axes

            header = self._cached_fits_header or {}
            when = self._observed_at(header)
            globe = globe_seen(header, when)
            zero = meridian_zero(globe, when) if key[2] == "carrington" else 0.0
            solar = wcs_kind(self._cached_wcs_obj) == "solar"
            axes = None if solar else sun_axes(self.imagename, header, when)
            known = self._globe_found = (*key, (globe, zero, axes))
        return known[3]

    def _on_the_disk(self, axes):
        """What gives the pixels of a globe's points (sun_globe.pixels_of) on
        the image shown: where its solar disk is, also one the user placed."""
        wcs = self._cached_wcs_obj
        if self.solar_disk_auto_compute:
            return lambda points: pixels_of(wcs, points, axes)
        centre, diameter, _words = self.sun_on_image()
        size = self.solar_disk_diameter_arcmin / diameter
        return lambda points: self.solar_disk_center + size * (pixels_of(wcs, points, axes) - centre)

    def _draw_sun_overlays(self, ax):
        """The Sun grid and the scale bar on ``ax``, those that are shown, in
        place of the ones there. A switch is greyed, saying why, for an image
        that cannot have what it shows."""
        remove_sun_overlays(ax)
        no_grid = self._no_sun_grid()
        no_scale = "" if self.current_wcs and self._cached_wcs_obj is not None else "the image has no sky coordinates"
        for switch, tip, why_not in (
            (self.show_sun_grid_checkbox, SUN_GRID_TIP, no_grid),
            (self.show_scale_bar_checkbox, SCALE_BAR_TIP, no_scale),
        ):
            switch.setEnabled(not why_not)
            switch.setToolTip(f"Not for this image: {why_not}" if why_not else tip)
        if not no_grid and self.show_sun_grid_checkbox.isChecked():
            globe, zero, axes = self._globe()
            # (the solar disk has the limb, where that is drawn)
            limb = self.sun_grid_style["limb"] and not self.show_solar_disk_checkbox.isChecked()
            draw_sun_grid(ax, globe, self._on_the_disk(axes), dict(self.sun_grid_style), zero, limb)
        if not no_scale and self.show_scale_bar_checkbox.isChecked():
            self._draw_scale_bar(ax, not no_grid)

    def _draw_scale_bar(self, ax, sun_known):
        wcs = self._cached_wcs_obj
        axis = None
        if sun_known and wcs_kind(wcs) == "radec":
            place = self._on_the_disk(self._globe()[2])
            centre, north = place(np.array([[200.0, 0.0, 0.0], [200.0, 0.0, 1.0]]))
            axis = tuple(north - centre)
        draw_scale_bar(
            ax,
            pixel_scales_deg(self.current_wcs)[0],
            lambda x, y: compass_at(wcs, x, y),
            dict(self.scale_bar_style),
            radius=self.solar_disk_diameter_arcmin / 120 if sun_known else None,
            axis=axis,
        )
