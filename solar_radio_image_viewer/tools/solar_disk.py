"""
Solar disk overlay: where the Sun is on the image shown, and its drawing.
"""

import logging
import math
import threading
from contextlib import suppress

from matplotlib.lines import Line2D
from matplotlib.patches import Circle

from ..coordinates.sun_globe import sun_radius
from ..processing.dependencies import NO_COORDINATES
from ..processing.image_meta import casa_obs_time, header_of_record, plane_frequency
from ..processing.layer_geometry import needs_casa, of_another_year, place_of
from ..processing.plot_style import USUAL_DIAMETER
from ..processing.sun_artists import PlasmaLevels, remove_from
from ..utils.reasons import why_failed

logger = logging.getLogger(__name__)

# Of an image that a version until 1.4 converted from RA/Dec
BESIDE = "In this file it is up to 30″ beside that, as an earlier version of SolarViewer converted it: convert the original image again\n"


def _find_the_sun(header, path):
    with suppress(ValueError):  # (the image has no coordinates, or none that can be used)
        if not needs_casa(header):  # (which may not be asked on a thread)
            place_of(header, path=path)


class SolarDiskMixin:
    """Solar disk overlay: centre/diameter detection and drawing.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_cached_csys``, ``_cached_csys_record``, ``_cached_fits_flag``,
    ``_cached_fits_header``, ``_cached_summary``, ``current_image_data``,
    ``current_wcs``, ``degrees_per_pixel``, ``_get_wcs_object``, ``give_shade``, ``imagename``,
    ``disk_is_drawn``, ``_is_already_hpc``, ``overlay_cards``,
    ``_refresh_metadata_cache``, ``restyle_overlay``, ``show_status_message``,
    ``solar_disk_auto_compute``, ``solar_disk_center``,
    ``solar_disk_diameter_arcmin``, ``solar_disk_style``, ``with_shade``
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
        from ..coordinates.observer import beside_the_sun, day_alone, own_sun, radec_of, sun_axes, sun_radec

        self._refresh_metadata_cache()
        header = self._cached_fits_header or {}
        wcs = self._get_wcs_object(self._cached_fits_flag, header, self._cached_csys, self._cached_summary)
        diameter, size = None, "No observation date: the diameter is the usual one"
        no_date = "the image has no observation date"
        try:
            when = self._observed_at(header)
        except ValueError:
            when, no_date = None, "the image's observation date cannot be read"
            size = "The observation date cannot be read: the diameter is the usual one"
        try:
            if when is not None:
                diameter = 2 * 60 * sun_radius(header, when)
                size = f"Apparent diameter {diameter:.2f}′ on {when.iso[:19]}"
            if self.current_wcs is not None and self._is_already_hpc():
                # (the other axes, frequency and Stokes, at their references)
                world = list(self.current_wcs.referencevalue()["numeric"])
                world[:2] = 0.0, 0.0
                centre = tuple(float(v) for v in self.current_wcs.topixel(world)["numeric"][:2])
                beside = BESIDE if beside_the_sun(header) else ""
                return centre, diameter, f"The Sun's centre is at Solar X = Y = 0\n{beside}{size}"
            if wcs is None:
                return None, diameter, NO_COORDINATES
            if when is None:
                return None, None, no_date
            if day_alone(header):
                return None, diameter, "the image gives the day of its observation, but not the time"
            # (as the telescope saw it, so that the disk is where the Solar
            # XY view of this image has its (0, 0))
            ra, dec = radec_of(sun_axes(self.imagename, header, when)[0])
            centre = tuple(float(v) for v in wcs.wcs_world2pix(ra, dec, 0))
            place = f"Sun RA {ra:.4f}°, Dec {dec:.4f}°".replace("-", "−")
            own = own_sun(header or header_of_record(self._cached_csys_record), when)
            year = of_another_year(header, self._cached_csys_record)
            if own.on_reference and math.dist(centre, wcs.wcs.crpix[:2] - 1) < 0.01:
                return centre, diameter, f"{place}{f' ({year})' * bool(year)}: at the reference pixel, where {own.whose} has it\n{size}"
            seen_from = "" if own.for_the_earth else sun_radec(self.imagename, header, when)[2]
            whose = f", as {own.whose} has it" if own.for_the_earth else ""
            return centre, diameter, f"{place} ({f'{year}, ' * bool(year)}seen from {seen_from or 'the centre of the Earth'}{whose})\n{size}"
        except Exception as e:
            logger.warning(f"The Sun on {self.imagename}: {e}")
            return None, diameter, f"the Sun could not be looked for: {why_failed(e)}"

    def find_the_sun_ahead(self):
        """Works out on a thread what the place of a region, a composite and the contours
        of another image ask of the image shown: where the Sun was, as its telescope saw
        it. For the first image of an hour that takes a tenth of a second, for the first
        of all a third; once it is known, nothing."""
        header = self._cached_fits_header
        if header:
            threading.Thread(target=_find_the_sun, args=(header, self.imagename), name="find-the-sun", daemon=True).start()

    def _observed_at(self, header):
        """When the image was observed (a Time; the start of the day if it
        gives the day alone), or None if it does not say."""
        from ..coordinates.observer import observed_at

        when = observed_at(header)
        return casa_obs_time(self.current_wcs) if when is None and self.current_wcs else when

    def image_frequency(self):
        """The radio frequency (MHz) of the image shown, or None if it is not
        at one or does not say."""
        self._refresh_metadata_cache()
        header = self._cached_fits_header if self._cached_fits_flag else None
        frequency = plane_frequency(header, self._cached_csys_record)
        return None if frequency is None else frequency / 1e6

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
                "its settings can put it on the Sun"
            )

    def _draw_solar_disk(self, ax):
        """Place the disk on the image, and draw it on ``ax`` if it is shown,
        in place of the one there."""
        # (placed even if it is not drawn: circles in solar radii, the
        # settings and the radial filter go by it)
        if self.solar_disk_auto_compute or self.solar_disk_center is None:
            self._compute_solar_disk_center(self.current_image_data.shape)
        for card in self.overlay_cards.values():
            if card.isVisible() and hasattr(card, "show_image"):  # (a movie goes on under it)
                card.show_image()
        for artist in [a for a in (*ax.patches, *ax.lines) if getattr(a, "_solar_disk", False)]:
            artist.remove()
        remove_from(ax, PlasmaLevels)
        x, y = self.solar_disk_center
        if not self.disk_is_drawn():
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
            if self.disk_is_outside((x, y)):
                self.show_status_message("The solar disk is outside this image")
            self._say_if_disk_is_a_guess()
        except Exception as e:
            logger.error(f"Error drawing solar disk: {e}")
            self.show_status_message(f"Solar disk not drawn: {why_failed(e)}")

    def disk_radius(self):
        """The radius of the disk placed on the image, in its pixels."""
        if self.current_wcs:
            return self.solar_disk_diameter_arcmin / 120.0 / self.degrees_per_pixel()[0]
        return min(self.current_image_data.shape) / 8

    def disk_is_outside(self, centre):
        """Whether the disk, with its ``centre`` (x, y) there, is beside the
        image shown, all of it. More than 90° from the image it has no place on
        its sky at all: its centre is not a number then."""
        if not all(map(math.isfinite, centre)):
            return True
        beside = [max(-at, at - size, 0) for at, size in zip(centre, self.current_image_data.shape)]
        return math.hypot(*beside) > self.disk_radius()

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
            self.give_shade(artist, style["color"])
        return drawn

    def plasma_levels(self, x, y, radius, frequency):
        """The plasma levels of an image at ``frequency`` (MHz, or None) round
        the disk of this centre and radius (pixels); None if there are none."""
        if not frequency or not self.solar_disk_style["plasma_levels"]:
            return None
        return PlasmaLevels((x, y), radius, frequency, self.with_shade(self.solar_disk_style))
