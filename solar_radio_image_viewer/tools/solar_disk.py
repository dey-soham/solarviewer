"""
Solar disk overlay: where the Sun is on the image shown, and its drawing.
"""

import logging
import math

from matplotlib.lines import Line2D
from matplotlib.patches import Circle

from ..coordinates.sun_globe import sun_radius
from ..dialogs.form import settings_applied
from ..processing.image_meta import casa_obs_time, plane_frequency
from ..processing.plot_style import USUAL_DIAMETER
from ..processing.sun_artists import PlasmaLevels, remove_from
from ..shape_annotations import pixel_scales_deg
from ..ui.errors import say_image_needed

logger = logging.getLogger(__name__)

DATE_KEYS = ("DATE-OBS", "DATE_OBS", "STARTOBS", "T_OBS", "DATE")  # (DATE is when the file was written)


class SolarDiskMixin:
    """Solar disk overlay: centre/diameter detection, settings dialog and drawing.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_cached_csys``, ``_cached_csys_record``, ``_cached_fits_flag``,
    ``_cached_fits_header``, ``_cached_summary``, ``canvas``,
    ``current_image_data``, ``current_wcs``,
    ``_draw_sun_overlays``, ``_get_wcs_object``, ``imagename``,
    ``_is_already_hpc``, ``_nav_axes``, ``radial_filter``,
    ``_refresh_metadata_cache``, ``schedule_plot``, ``settings_window``,
    ``settings_windows``, ``show_solar_disk_checkbox``,
    ``show_status_message``,
    ``solar_disk_auto_compute``, ``solar_disk_center``,
    ``solar_disk_diameter_arcmin``, ``solar_disk_style``
    """

    _sun_found = None  # (the image's path and coordinate system, sun_on_image of it)
    _solar_disk_guess = None  # why the disk is at the image centre, if it is for want of better

    def sun_on_image(self):
        """The Sun on the image shown, by its coordinates and its observation
        time: (its centre in pixels (x, y), its apparent diameter in arcmin,
        in words where that is). What is not known is None, and the words
        then say why."""
        known = self._sun_found
        if known is None or known[0] != self.imagename or known[1] is not self.current_wcs:
            known = self._sun_found = (self.imagename, self.current_wcs, self._find_sun())
        return known[2]

    def _find_sun(self):
        self._refresh_metadata_cache()
        header = self._cached_fits_header or {}
        wcs = self._get_wcs_object(self._cached_fits_flag, header, self._cached_csys, self._cached_summary)
        diameter, size = None, "No observation date: the diameter is the usual one"
        no_date = "the image has no observation date"
        try:
            when = self._observed_at(header)
        except ValueError:
            when, no_date = None, "the image's observation date cannot be read"
        try:
            if when is not None:
                diameter = 2 * 60 * sun_radius(header, when)
                size = f"Apparent diameter {diameter:.2f}′ on {when.iso[:19]}"
            if self.current_wcs is not None and self._is_already_hpc():
                # (the other axes, frequency and Stokes, at their references)
                world = list(self.current_wcs.referencevalue()["numeric"])
                world[:2] = 0.0, 0.0
                centre = tuple(float(v) for v in self.current_wcs.topixel(world)["numeric"][:2])
                return centre, diameter, f"The Sun's centre is at Solar X = Y = 0\n{size}"
            if wcs is None:
                return None, diameter, "the image has no sky coordinates"
            if when is None:
                return None, None, no_date
            from ..coordinates.observer import day_alone, sun_radec

            if day_alone(header):
                return None, diameter, "the image gives the day of its observation, but not the time"
            # (as the telescope saw it, so that the disk is where the Solar
            # XY view of this image has its (0, 0))
            ra, dec, seen_from = sun_radec(self.imagename, header, when)
            centre = tuple(float(v) for v in wcs.wcs_world2pix(ra, dec, 0))
            seen_from = seen_from or "the centre of the Earth"
            return centre, diameter, f"Sun RA {ra:.4f}°, Dec {dec:.4f}° (seen from {seen_from})\n{size}"
        except Exception as e:
            logger.warning(f"The Sun on {self.imagename}: {e}")
            return None, diameter, f"finding the Sun failed: {e}"

    def _observed_at(self, header):
        """When the image was observed (a Time; the start of the day if it
        gives the day alone), or None if it does not say."""
        from astropy.time import Time

        from ..processing.image_meta import header_time
        from ..processing.series_frames import utc_time

        date = header_time(header) or next((header[key] for key in DATE_KEYS if header.get(key)), None)
        if date is not None:
            return Time(utc_time(date) or str(date).replace("/", "-"))
        return casa_obs_time(self.current_wcs) if self.current_wcs else None

    def image_frequency(self):
        """The radio frequency (MHz) of the image shown, or None if it is not
        at one or does not say."""
        self._refresh_metadata_cache()
        header = self._cached_fits_header if self._cached_fits_flag else None
        frequency = plane_frequency(header, self._cached_csys_record)
        return None if frequency is None else frequency / 1e6

    def image_date(self):
        """When the image shown was observed (a Time), or None if it does not
        say, or not in words that can be read."""
        self._refresh_metadata_cache()
        try:
            return self._observed_at(self._cached_fits_header or {})
        except ValueError:
            return None

    def _compute_solar_disk_center(self, shape):
        """Place the solar disk where the Sun is on the image (of ``shape``),
        in its size on that day. Where that is not known it goes to the
        image centre, and ``_solar_disk_guess`` says why."""
        centre, diameter, words = self.sun_on_image()
        self._solar_disk_guess = None if centre else words
        self.solar_disk_center = centre or ((shape[0] - 1) / 2, (shape[1] - 1) / 2)
        self.solar_disk_diameter_arcmin = diameter or USUAL_DIAMETER

    def _say_if_disk_is_a_guess(self, what="Solar disk"):
        """When ``what`` is drawn at the image centre for want of the Sun's
        position, say so in the status bar."""
        if self._solar_disk_guess and self.solar_disk_auto_compute:
            self.show_status_message(
                f"{what} drawn at the image centre ({self._solar_disk_guess}): "
                "set the Sun's centre in the solar disk settings"
            )

    def set_solar_disk_center(self):
        """The solar disk's settings, beside the image."""
        if self.current_image_data is None:
            say_image_needed(self)
            return
        from ..dialogs.solar_disk_style import SolarDiskDialog

        self.settings_window("solar disk", lambda: SolarDiskDialog(self, apply=self._apply_solar_disk))

    def _apply_solar_disk(self, style, own):
        """Draw the disk in ``style``, at the user's ``own`` ((x, y), diameter
        in arcmin), or if that is None where the image says the Sun is."""
        self.solar_disk_style.update(style)
        self.solar_disk_auto_compute = own is None
        if own is not None:
            self.solar_disk_center, self.solar_disk_diameter_arcmin = own
        ax = self._nav_axes()
        if ax is not None:
            self._draw_solar_disk(ax)
            self._draw_sun_overlays(ax)  # (the Sun grid lies on the disk)
            self.canvas.draw_idle()
            if self.radial_filter != "off":
                self.schedule_plot()  # (its rings are around the disk's centre)
        if not (self.show_solar_disk_checkbox.isChecked() and self.solar_disk_auto_compute and self._solar_disk_guess):
            self.show_status_message(
                settings_applied("Solar disk", "Solar disk settings", self.show_solar_disk_checkbox)
            )

    def _draw_solar_disk(self, ax):
        """Place the disk on the image, and draw it on ``ax`` if it is shown,
        in place of the one there."""
        # (placed even if it is not drawn: circles in solar radii, the
        # settings and the radial filter go by it)
        if self.solar_disk_auto_compute or self.solar_disk_center is None:
            self._compute_solar_disk_center(self.current_image_data.shape)
        window = self.settings_windows.get("solar disk")
        if window is not None:
            window.show_image()
        for artist in [a for a in (*ax.patches, *ax.lines) if getattr(a, "_solar_disk", False)]:
            artist.remove()
        remove_from(ax, PlasmaLevels)
        x, y = self.solar_disk_center
        if not self.show_solar_disk_checkbox.isChecked():
            return
        if not (math.isfinite(x) and math.isfinite(y)):
            self.show_status_message("No solar disk drawn: the Sun is not on this image's sky")
            return
        try:
            for artist in self.disk_artists(x, y, self.disk_radius()):
                ax.add_artist(artist)
            levels = self.plasma_levels(x, y, self.disk_radius(), self.image_frequency())
            if levels is not None:
                levels.on(ax)
            self._say_if_disk_is_a_guess()
        except Exception as e:
            logger.error(f"Error drawing solar disk: {e}")
            self.show_status_message(f"Error drawing solar disk: {e}")

    def disk_radius(self):
        """The radius of the disk placed on the image, in its pixels."""
        if self.current_wcs:
            return self.solar_disk_diameter_arcmin / 120.0 / pixel_scales_deg(self.current_wcs)[0]
        return min(self.current_image_data.shape) / 8

    def disk_artists(self, x, y, radius):
        """The disk of this centre and radius (pixels), for some axes to add."""
        style = self.solar_disk_style
        drawn = [Circle(
            (x, y), radius, fill=False, edgecolor=style["color"], linestyle=style["linestyle"],
            linewidth=style["linewidth"], alpha=style["alpha"],
        )]
        if style.get("show_center", True):
            arm = radius / 20
            for xs, ys in (([x - arm, x + arm], [y, y]), ([x, x], [y - arm, y + arm])):
                drawn.append(Line2D(xs, ys, color=style["color"], linewidth=1.5, alpha=style["alpha"]))
        for artist in drawn:
            artist._solar_disk = True
        return drawn

    def plasma_levels(self, x, y, radius, frequency):
        """The plasma levels of an image at ``frequency`` (MHz, or None) round
        the disk of this centre and radius (pixels); None if there are none."""
        if not frequency or not self.solar_disk_style["plasma_levels"]:
            return None
        return PlasmaLevels((x, y), radius, frequency, self.solar_disk_style)
