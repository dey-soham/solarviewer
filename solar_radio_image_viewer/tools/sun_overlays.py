"""
The solar grid (lines of heliographic longitude and latitude on the disk) and
the scale bar with its compass, of the image shown: their drawing
(processing/sun_artists.py).

The grid is of the globe the image's observer saw (coordinates/sun_globe.py)
and lies on the solar disk: moved and sized with it, if the user placed that.
"""

import math

import numpy as np

from ..coordinates.sun_globe import compass_at, from_observer, globe_on, meridian_zero, no_frame, north_of
from ..processing.dependencies import NO_COORDINATES
from ..processing.image_meta import header_of_record, header_time, pixel_scales_deg
from ..processing.sky_view import wcs_kind
from ..processing.sun_artists import ScaleBar, SunGrid, remove_from
from .disk_switch import DiskSwitchMixin

SUN_GRID_TIP = "Lines of heliographic longitude and latitude on the Sun's disk"
SCALE_BAR_TIP = "A bar of a round length, and which way north and east are"
GRID_TIP = "Lines of equal coordinate over the picture"


class SunOverlaysMixin(DiskSwitchMixin):
    """The solar grid and the scale bar: their drawing.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_cached_fits_header``, ``_cached_wcs_obj``, ``current_wcs``,
    ``disk_is_outside``, ``imagename``, ``_observed_at``, ``scale_bar_style``,
    ``on_checkbox_changed``, ``show_grid_checkbox``, ``show_scale_bar_checkbox``,
    ``show_solar_disk_checkbox``, ``show_sun_grid_checkbox``, ``shown_composite``,
    ``solar_disk_auto_compute``, ``solar_disk_center``,
    ``solar_disk_diameter_arcmin``, ``sun_grid_style``, ``sun_on_image``
    """

    _globe_found = None  # (the image's path, coordinate system and grid frame, its globe)

    def _no_sun(self):
        """Why the image shown does not say where the Sun is on its sky, and
        how large, or ""."""
        centre, diameter, words = self.sun_on_image()
        if centre is None:
            return words
        if diameter is None:  # (in Solar X/Y the centre is known without a date)
            unread = header_time(self._cached_fits_header or {}) is not None
            return "the image's observation date cannot be read" if unread else "the image has no observation date"
        return "" if all(map(math.isfinite, centre)) else "the Sun is not on this image's sky"

    def _no_sun_grid(self):
        """Why the image shown can have no solar grid, or ""."""
        unknown = self._no_sun()
        if unknown:
            return unknown
        placed = None if self.solar_disk_auto_compute else self.solar_disk_center
        if self.disk_is_outside(placed or self.sun_on_image()[0]):
            return "the Sun is outside it"
        return no_frame(self.sun_grid_style["frame"], self._cached_fits_header or {})

    def _globe(self):
        """The globe of the image shown (a sun_globe.Globe), what gives the
        pixels of its points, and the longitude its grid has for Stonyhurst's 0."""
        key = self.imagename, self.current_wcs, self.sun_grid_style["frame"]
        known = self._globe_found
        if known is None or known[0] != key[0] or known[1] is not key[1] or known[2] != key[2]:
            when = self._observed_at(self._cached_fits_header or {})
            # (what a CASA image says is known: it can be gone by now)
            header = self._cached_fits_header or header_of_record(self._cached_csys_record)
            globe, place = globe_on(self.imagename, header, when, self._cached_wcs_obj)
            zero = meridian_zero(globe, when) if key[2] == "carrington" else 0.0
            known = self._globe_found = (*key, (globe, place, zero))
        return known[3]

    def _on_the_disk(self, globe, place):
        """``place``, which gives the pixels of points of the ``globe``, on the
        solar disk where the user moved and sized that."""
        if self.solar_disk_auto_compute:
            return place
        centre = place(np.array([globe.distance, 0.0, 0.0]))
        size = self.solar_disk_diameter_arcmin / (120 * math.degrees(math.asin(1 / globe.distance)))
        return lambda points: self.solar_disk_center + size * (place(points) - centre)

    def sun_grid(self, globe, place, zero):
        """The solar grid of an image, whose ``globe`` and the rest are as
        _globe gives them."""
        # (the solar disk has the limb, where that is drawn)
        limb = self.sun_grid_style["limb"] and not self.disk_is_drawn()
        return SunGrid(globe, self._on_the_disk(globe, place), self.as_a_grid(self.sun_grid_style), zero, limb)

    def on_the_sun(self, lon, lat):
        """Where the Sun's surface at the Stonyhurst ``lon`` and ``lat`` (degrees,
        arrays) is on the image shown, one that a solar grid can be on: its pixels
        (n, 2), and how far before the limb it is for the image's observer, in
        solar radii: less than 0 behind it."""
        globe, place, _zero = self._globe()
        points = from_observer(globe, lon, lat)
        return self._on_the_disk(globe, place)(points), globe.distance - points[..., 0] - 1 / globe.distance

    # --------------------------------- the disk's switch (tools/disk_switch.py)
    @property
    def disk_switch(self):
        return self.show_solar_disk_checkbox

    def composite_needs_edge(self):
        from ..processing.composite_look import needs_limb

        drawing = self.shown_composite()
        return drawing is not None and needs_limb(drawing)

    def grid_has_edge(self):
        return self.show_sun_grid_checkbox.isChecked() and self.sun_grid_style["limb"] and not self._no_sun_grid()

    def draw_disk(self):
        self.on_checkbox_changed()

    def _draw_sun_overlays(self, ax):
        """The solar grid and the scale bar on ``ax``, those that are shown, in
        place of the ones there. A switch is greyed, saying why, for an image
        that cannot have what it shows."""
        remove_from(ax, SunGrid, ScaleBar)
        no_grid = self._no_sun_grid()
        no_scale = "" if self.current_wcs and self._cached_wcs_obj is not None else NO_COORDINATES
        for switch, tip, why_not in (
            (self.show_sun_grid_checkbox, SUN_GRID_TIP, no_grid),
            (self.show_scale_bar_checkbox, SCALE_BAR_TIP, no_scale),
            (self.show_grid_checkbox, GRID_TIP, no_scale),
        ):
            switch.setEnabled(not why_not)
            switch.setToolTip(f"Not for this image: {why_not}" if why_not else tip)
        if not no_grid and self.show_sun_grid_checkbox.isChecked():
            self.sun_grid(*self._globe()).on(ax)
        if not no_scale and self.show_scale_bar_checkbox.isChecked():
            self._draw_scale_bar(ax, not self._no_sun())

    def _draw_scale_bar(self, ax, sun_known):
        wcs = self._cached_wcs_obj
        ScaleBar(
            pixel_scales_deg(self.current_wcs)[0],
            lambda x, y: compass_at(wcs, x, y),
            dict(self.scale_bar_style),
            radius=self.solar_disk_diameter_arcmin / 120 if sun_known else None,
            axis=north_of(self._globe()[1]) if sun_known and wcs_kind(wcs) == "radec" else None,
        ).on(ax)
