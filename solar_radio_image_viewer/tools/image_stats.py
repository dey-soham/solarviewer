"""
The numbers of an image: what they are and are called, those of the whole
image, and the box its noise is measured in.
"""

import logging

import numpy as np

from ..dialogs.form import readable_number
from ..processing.contour_layers import forget_loaded
from ..processing.layer_geometry import radec_system
from ..processing.regions import STATISTICS, statistics
from ..processing.rms import noise_box
from ..processing.sky_view import plain_position, position_text, wcs_kind
from ..processing.stokes import uses_rms
from ..ui.busy import busy
from ..ui.errors import RADIO_NEEDED, say_image_needed
from ..ui.widgets import link_button
from .roi_stats import highest_at, pixels_left_out

logger = logging.getLogger(__name__)

FLUX, PEAK_AT, PIXELS = "Flux density", "Peak at", "Pixels"
# What is listed of an image: of the whole of it, then of its noise box and of
# its peaks over the noise there
IMAGE_STATISTICS = STATISTICS + ("Box RMS", "Box mean", "Pos. DR", "Neg. DR")
# The numbers by the names they have in files and scripts: what they are called
# here, and what they are
NUMBERS = {
    FLUX: ("Flux density", "All the radiation that comes from the region: the sum of its pixels over the size of the "
           "beam, or for an image in K by its frequency. 1 sfu is 10,000 Jy"),
    "Max": ("Peak", "The highest value"),
    PEAK_AT: ("Peak at", "Where the highest value is"),
    "Mean": ("Mean", "The average of the values"),
    "RMS": ("RMS", "Root mean square: the square root of the average of the squared values"),
    "Std dev": ("Standard deviation", "How far the values spread around their mean"),
    "Min": ("Lowest", "The lowest value"),
    "Sum": ("Sum", "All the values added up"),
    PIXELS: ("Pixels", "How many pixels have their middle in the region; blank ones have no value and count for nothing"),
    "Box RMS": ("Noise", "How much the image varies where there is no source: the RMS in the noise box"),
    "Pos. DR": ("Dynamic range", "Peak over noise: how far the brightest point stands out of the noise"),
    "Box mean": ("Mean in the box", "The average in the noise box: near 0 where there is noise alone"),
    "Neg. DR": ("Lowest / noise", "The lowest value over the noise: how deep the image goes below 0"),
}
IN_A_REGION = (FLUX, "Max", PEAK_AT, "Mean", "RMS", "Std dev", "Min", "Sum", PIXELS)
IN_AN_IMAGE = ("Max", PEAK_AT, "Box RMS", "Pos. DR", "Mean", "RMS", "Std dev", "Min", "Sum")
IN_THE_BOX = ("Box mean", "Neg. DR")
OF_THE_NOISE = ("Box RMS", "Pos. DR", *IN_THE_BOX)
SFU = 1e4  # Jy


def names_of(keys):
    """{key: its name on the pages} for the numbers ``keys``."""
    return {key: NUMBERS[key][0] for key in keys}


def tips_of(keys):
    return {key: NUMBERS[key][1] for key in keys}


def flux_unit(*fluxes):
    """(its name, how many Jy it is) of the unit that ``fluxes`` (Jy) read well
    in: solar flux units from 10,000 Jy on."""
    sizes = np.abs(np.asarray(fluxes, dtype=float))
    return ("sfu", SFU) if np.any(sizes >= SFU) else ("Jy", 1.0)


class ImageStatsMixin:
    """The numbers of the whole image, and the box its noise is measured in.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_cached_csys``, ``_cached_csys_record``, ``_cached_fits_flag``, ``_cached_fits_header``,
    ``_cached_summary``, ``can_be_reduced``, ``centre_view``, ``close_overview``, ``contour_layers``, ``current_image_data``,
    ``current_rms_box``, ``difference_title``, ``_downsample``, ``downsample_status``,
    ``_get_wcs_object``, ``image_info_label``, ``image_kind``, ``image_peak_link``, ``imagename``,
    ``image_stats_table``, ``native_view``, ``_nav_axes``, ``noise_box``, ``on_visualization_changed``, ``page``,
    ``plane_shown``, ``_refresh_metadata_cache``, ``_region_layer``, ``region_peak_link``,
    ``resolution_block``, ``selected_region``, ``show_image_summary``, ``show_status_message``, ``show_words``, ``source_path``,
    ``value_unit``, ``_view_target``
    """

    image_statistics = {}  # the values of IMAGE_STATISTICS by their names, of the image shown
    _peak_shown = None  # whose peak is marked on the picture: "image", "region" or None
    _image_peak = None  # the pixel (x, y) of the image's highest value
    _measured_size = ""  # how many pixels it has, and which of them were left out

    def show_image_stats(self):
        """Show the image's statistics, and the noise in its box."""
        data = self.current_image_data
        if data is None:
            return
        found, measured = statistics(data)
        box, note = noise_box(data, self.current_rms_box)
        inside = statistics(data[box[0] : box[1], box[2] : box[3]] if box is not None else ())[0]
        rms = inside["RMS"]
        # The dynamic range needs a noise level: not on a blank or uniform
        # zero image, and not one lost in the rounding of the brightest value
        # (relative, so that images in tiny units, MSB ~1e-10, keep theirs)
        has_noise = rms > 1e-12 * max(abs(found["Max"]), abs(found["Min"]))
        found.update({
            "Box RMS": rms,
            "Box mean": inside["Mean"],
            "Pos. DR": found["Max"] / rms if has_noise else np.nan,
            "Neg. DR": found["Min"] / rms if has_noise else np.nan,
        })
        self.image_statistics, radio = found, self.image_kind() == "radio"
        self.say_numbers(self.image_stats_table)
        self._image_peak = highest_at(data, found["Max"]) if measured else None
        self.say_peak_place(self.image_stats_table, self._image_peak)
        # (an image of light has its quiet Sun in the box, and no noise to speak of)
        self.image_stats_table.show_only([key for key in IN_AN_IMAGE if radio or key not in OF_THE_NOISE])
        self.image_stats_table.show()  # (hidden until there is an image)
        self.noise_box.setVisible(radio)
        self.noise_box.show_found(box, rms, note)
        self.show_words()
        self.mark_peak()

        width, height = data.shape
        size, blank = f"{width:,} × {height:,} px", data.size - measured
        empty = "outside the image or blank" if self.is_turned() else "blank"  # (its corners, once it is turned)
        self._measured_size = size + pixels_left_out(self) + (f", {blank:,} {empty}" if blank else "")
        self.say_what_is_measured()
        self.show_image_summary(size)
        step = getattr(self, "_downsample", 1) or 1
        self.downsample_status.setText(f"1/{step} resolution" if step > 1 else "")
        self.resolution_block.setVisible(self.can_be_reduced())

    def say_what_is_measured(self):
        """Over the numbers of the image: which plane of a cube it is, and what a
        difference is one of, and its size."""
        what = [self.plane_shown().label, self.difference_title(), self._measured_size]
        self.image_info_label.setText("\n".join(filter(None, what)))

    def say_numbers(self, table):
        """The numbers of the image that ``table`` has rows for."""
        unit = self.value_unit()
        for key, value in self.image_statistics.items():
            if key in table:
                table.say(key, readable_number(value, 6), "" if key.endswith("DR") else unit, f"{value:.9g}")

    # ----------------------------------------------------------- taken along
    def image_numbers(self):
        """The numbers of the whole image for the clipboard, in the order of the
        page Measure: see ``number_lines``."""
        radio = self.image_kind() == "radio"
        shown = [key for key in (*IN_AN_IMAGE, *IN_THE_BOX) if radio or key not in OF_THE_NOISE]
        numbers = {key: self.image_statistics[key] for key in shown if key in self.image_statistics}
        return self.number_lines(numbers, self._image_peak)

    def number_lines(self, numbers, peak_at):
        """``numbers``, {key: value}, and behind the highest value where that is: a
        line of text each, its name, its value and its unit, which a spreadsheet
        takes as cells."""
        unit = self.value_unit()
        units = {FLUX: "Jy", "Pos. DR": "", "Neg. DR": ""}
        lines = []
        for key, value in numbers.items():
            lines.append(f"{NUMBERS[key][0]}\t{value:.9g}\t{units.get(key, unit)}".rstrip())
            if key == "Max" and peak_at is not None:
                lines.append(f"{NUMBERS[PEAK_AT][0]}\t{self.plain_place(*peak_at)}")
        return lines

    # ------------------------------------------------------- the highest value
    def pixel_wcs(self):
        """The image's coordinates as the axes have them, None without any."""
        self._refresh_metadata_cache()
        header = self._cached_fits_header or {}
        return self._get_wcs_object(self._cached_fits_flag, header, self._cached_csys, self._cached_summary)

    def is_turned(self):
        """Whether the image that was read is in another sky frame than its file. It may not
        be drawn yet: ``converted_to`` tells of the one that is."""
        own = self.native_view[0] if self.native_view and self.source_path() != self.imagename else None
        return own is not None and wcs_kind(self.pixel_wcs()) != own

    def place_text(self, x, y):
        """Where the pixel (``x``, ``y``) is: on the sky, or in the image."""
        wcs, text = self.pixel_wcs(), ""
        if wcs is not None:
            try:
                text = position_text(wcs, x, y)
            except Exception as e:  # (as the readout, which has none then)
                logger.debug(f"No coordinates at ({x}, {y}): {e}")
        return text or f"pixel {x:,}, {y:,}"

    def plain_place(self, x, y):
        """The same in plain characters, with the frame it is in, for a paper, a
        script or CASA: "J2000 23h19m57.9s -3d53m50s"."""
        text = self.place_text(x, y)
        if text.startswith("pixel"):
            return text
        system = radec_system(self._cached_fits_header, self._cached_csys_record)
        return plain_position(self.pixel_wcs(), x, y, system)

    def say_peak_place(self, table, place):
        """The row of where the highest value is says ``place``, a pixel or None."""
        if place is None:
            table.say(PEAK_AT, "")
            return
        text = self.place_text(*place)
        about = "" if text.startswith("pixel") else "Pixel {:,}, {:,}".format(*place)
        table.say(PEAK_AT, text, taken=self.plain_place(*place), about=about)

    def peak_link(self, whose):
        """The button "Show" beside the highest value of the "region" or the
        "image"."""
        link = link_button("Show", lambda: self.show_peak(whose))
        link.setProperty("inline", "true")
        link.setToolTip("Mark on the picture where it is")
        link.setAccessibleName("Show where the peak is")
        return link

    def show_peak(self, whose):
        """Mark the highest value of the "region" or the "image" on the picture,
        or no longer. A view that it is not in goes there."""
        self._peak_shown = None if self._peak_shown == whose else whose
        if self._peak_shown:
            self.close_overview()  # (All images would lie over it)
        self.mark_peak()
        place, ax = self._region_layer.peak, self._nav_axes()
        if place is not None and ax is not None:
            if not all(min(ends) <= at <= max(ends) for at, ends in zip(place, self._view_target(ax))):
                self.centre_view(*place)

    def mark_peak(self):
        """The mark is where the highest value is now."""
        region = self.selected_region
        if self._peak_shown == "region" and region is None:
            self._peak_shown = None
        for whose, link in (("image", self.image_peak_link), ("region", self.region_peak_link)):
            link.setText("Hide" if self._peak_shown == whose else "Show")
        place = {
            None: lambda: None, "image": lambda: self._image_peak, "region": lambda: self.measured(region).peak_at,
        }[self._peak_shown]()
        if place != self._region_layer.peak:
            self._region_layer.peak = place
            self._region_layer.refresh()

    # -------------------------------------------------------------- the noise
    def show_rms_box_dialog(self):
        """Measure > Where the noise is measured…: its box on the picture, to
        be moved, and the section of the page Measure that tells of it."""
        if self.current_image_data is None:
            say_image_needed(self)
            return
        if not self.noise_box.isVisibleTo(self.measure_page):
            self.show_status_message(RADIO_NEEDED)
            return
        self.page.show_page("Measure")
        self.noise_box.start_moving()

    def set_rms_box(self, box):
        """Measure the noise in ``box`` = (x1, x2, y1, y2), and work out again
        what rests on it. The box is as it was if the user cancels."""
        previous = list(self.current_rms_box)
        if list(box) == previous:
            self.show_image_stats()
            return
        self._take_rms_box(box)
        with busy("Measuring the noise in the new box…", self):
            shown = self.on_visualization_changed()
        if shown:
            x1, x2, y1, y2 = box
            self.show_status_message(f"The noise is measured in X {x1} to {x2}, Y {y1} to {y2}")
        else:
            self._take_rms_box(previous)
            self.show_image_stats()
            if shown is None:
                self.show_status_message("Stopped: the noise box is as before")

    def _take_rms_box(self, box):
        """``box`` is the image's noise box, and that of its contours: those
        with a threshold over the noise are read again when next drawn."""
        self.current_rms_box = list(box)
        for layer in self.contour_layers:
            if (
                layer["source"] == "same"
                and layer.get("use_default_rms_region", True)
                and uses_rms(layer["stokes"])
            ):
                forget_loaded(layer)
