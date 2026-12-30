"""
Reading an image into the tab: the pixels of the chosen Stokes product,
its coordinates and header, Fast mode, and which Stokes products the image
offers.

The file is read in a worker process (ui/background) while the window keeps
drawing; the tab's state changes only once the read is complete.
"""

import logging
import os
from typing import NamedTuple

from PyQt5.QtCore import QTimer

from ..ui.activity import SHOW_AFTER_MS
from ..ui.background import Cancelled, run_in_background, wait_for
from ..ui.busy import busy
from ..processing.casa_tasks import CasaMissing
from ..processing.dependencies import CASA_AVAILABLE, NO_CASA
from ..processing.fits_io import is_fits
from ..processing.image_meta import (
    casa_info,
    coordsys_from_record,
    fits_header,
    own_view,
    plane_frequency,
    sky_shape,
)
from ..processing.maps import beam_arcsec
from ..processing.planes import header_of, info_of
from ..processing.prefetch import image_prefetcher
from ..processing.image_data import (
    ImageNotShown,
    ImageUnreadable,
    default_rms_box,
    downsample_factor,
    read_image,
    read_new_image,
)
from ..processing.stokes import StokesUnavailable, missing_planes, uses_rms
from ..tools.converted_view import what_it_lacks
from ..ui.messages import THE_PICTURE, clear_fault, fault, toast
from ..ui.product_names import product_words
from ..ui.stokes_picker import offer_products
from ..utils.reasons import because, clause, ended, why_failed
from .places import menu_path

logger = logging.getLogger(__name__)

LOWER = 800  # about so many pixels a side an image has that is read at a lower resolution
BEAM_TIP = (
    "The size that a point has in this image, as an ellipse in the lower left corner: the restoring beam. "
    "Smaller details cannot be told apart"
)
NO_BEAM = (
    "This image has no beam information" if CASA_AVAILABLE else f"The beam is read with CASA, which {NO_CASA}"
)
KNOWN = ImageNotShown, ImageUnreadable, CasaMissing  # errors that say themselves what is wrong


class NoImage(NamedTuple):
    """The image that a pane without one was to show: it is being read, or did
    not open."""

    path: str  # as the path field has it
    why: str = ""  # it did not, in a sentence
    advice: str = ""  # and in another what one can do


def why_not_shown(name, error):
    """(what to say of ``name``, an image or a Stokes of one, that ``error``
    kept from the screen, what to do about it), in sentences."""
    if isinstance(error, ImageNotShown):
        return ended(because(f"{name} cannot be shown", clause(str(error)))), error.advice
    if isinstance(error, ImageUnreadable):
        return f"{name} could not be read.", (
            "Check that it is a FITS file or a CASA image, and that it is "
            "complete (not still being copied or downloaded)."
        )
    if isinstance(error, CasaMissing):
        return f"{name} could not be read. {error}", ""
    logger.error("%s could not be shown", name, exc_info=error)
    return ended(because(f"{name} could not be shown", why_failed(error))), f"The log says more: {menu_path('messages')}."


def why_in_short(name, error):
    """The same as the end of a sentence, to go behind what did not work of ``name``."""
    if isinstance(error, ImageUnreadable) and not isinstance(error, ImageNotShown):
        return f"{name} could not be read"
    return why_failed(error)


def _casa_header(info, beam):
    """What the viewer asks of the header of an image, for a CASA image:
    from its ``info`` (as casa_info has it) and its ``beam``."""
    header = {"BUNIT": info.brightness_unit}
    if beam and "major" in beam:
        header["BMAJ"], header["BMIN"] = (size / 3600 for size in beam_arcsec(beam))
    frequency = plane_frequency(None, info.csys_record)
    if frequency is not None:
        header["CRVAL3"] = frequency
    return header


class LoadingMixin:
    """Loads the tab's image and keeps the Stokes choices to what the image has.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_against``, ``all_contour_sets``, ``_cached_imagename``, ``closed``, ``convert_first``,
    ``go_over_to_look``, ``_is_already_hpc``, ``_own_header``,
    ``current_roi``, ``downsample_toggle``, ``empty_canvas``, ``give_up_measuring``,
    ``helioviewer_btn``, ``hpc_btn``, ``imagename``, ``lacks``, ``measured_points``,
    ``noaa_events_btn``, ``open_image_path``, ``open_path``, ``open_server_place``, ``_plane_to_read``,
    ``schedule_plot``, ``session_waiting``,
    ``show_beam_checkbox``, ``show_image_stats``, ``show_status_message``,
    ``source_path``, ``stokes_combo``, ``stokes_picker``,
    ``_take_comparison``, ``_take_plane``, ``take_range``, ``tb_btn``, ``threshold``,
    ``usual_range``
    """

    batch_position = None  # (n, of) while this tab opens one of several images
    batch_refused = None  # then: takes (why it does not open, details), said with the others'
    stokes_note = ""  # why the image just opened is not in the product shown before it
    no_image = None  # a NoImage, which the pane says in the place of the start page
    goes_again = False  # made for an image, and closed if that does not open: who made it says so
    # While an image that was converted takes the place of another: the ImageRead of
    # its file as it is, by which it gets its range
    read_as_it_is = None

    def await_image(self, path, at_once=False):
        """The pane is to show the image at ``path``. Without another it says so,
        once that has taken a moment (or ``at_once``, where the start page was not
        on the screen before). None: it is not going to, after all."""
        self.no_image = NoImage(path) if path else None
        if at_once or not path:
            self.empty_canvas.refresh()
        else:
            QTimer.singleShot(SHOW_AFTER_MS, self._say_it_waits)

    def _say_it_waits(self):
        if self.no_image is not None and not self.no_image.why:
            self.empty_canvas.refresh()

    def say_why_no_image(self, path, error):
        """``error`` kept the image at ``path`` from the pane, which says why if it
        has no other. Returns whether that is all there is to say. It is not for an
        error that nobody foresaw, whose details matter; nor does the pane say it of
        one of several images, or if it goes again."""
        has_another = self.current_image_data is not None or not path
        said_elsewhere = self.batch_refused is not None or self.goes_again or self.session_waiting is not None
        says, known = not (has_another or said_elsewhere or isinstance(error, Cancelled)), isinstance(error, KNOWN)
        why = why_not_shown("It", error) if known else ("It could not be shown.", "")
        self.no_image = NoImage(path, *why) if says else None
        self.empty_canvas.refresh()
        return says and known

    def try_again(self):
        """Open the image that did not once more: it may be there now, or whole."""
        path = self.no_image.path
        if self.open_server_place(path):
            return
        if os.path.exists(path):
            self.open_path(path)
        else:
            self.open_image_path(path)  # (which says here that it is gone)

    def shown_name(self, imagename=None):
        """The name to give ``imagename`` (the tab's image): a view of it in
        another sky frame or unit goes by the file it was made from."""
        return os.path.basename((self.source_path(imagename) or "").rstrip("/"))

    def load_label(self, imagename=None):
        """What the load of ``imagename`` (the tab's image) says it is doing."""
        name = self.shown_name(imagename)
        if self.batch_position is not None:
            return f"Loading {name} ({self.batch_position[0]} of {self.batch_position[1]})…"
        return f"Loading {name}…"

    def _full_resolution(self, imagename, target_size):
        """(the [x, y] sky shape of the file, the downsample factor of the
        plane shown), from the image's cached metadata."""
        full = sky_shape(imagename)
        return full, downsample_factor(full, target_size)

    def roi_at_full_resolution(self, roi=None):
        """The ROI (xlow, xhigh, ylow, yhigh) in the file's own pixels. In
        Fast mode the plane shown is every Nth pixel, so the ROI drawn on it
        must be scaled up before CASA reads the file: from its first pixel
        to its last (the highs are past it)."""
        xlow, xhigh, ylow, yhigh = roi if roi is not None else self.current_roi
        factor = getattr(self, "_downsample", 1) or 1
        return (
            int(xlow * factor), int((xhigh - 1) * factor + 1),
            int(ylow * factor), int((yhigh - 1) * factor + 1),
        )

    def noise_box_in_full(self):
        """The noise box in the file's own pixels: where it is at the full
        resolution, so that what is saved or compared is the same at a lower one."""
        full, factor = self._full_image_shape, getattr(self, "_downsample", 1) or 1
        if factor > 1 and list(self.current_rms_box) == default_rms_box(self.current_image_data.shape):
            return tuple(default_rms_box(full))
        x1, x2, y1, y2 = self._box_in_full(factor, self.current_rms_box)
        return x1, min(x2, full[0]), y1, min(y2, full[1])

    def _box_in_full(self, factor, box):
        """The RMS ``box`` of every ``factor``th pixel in all of them: what it was made of, if it was."""
        return self._boxes_in_full.get((factor, tuple(box)), tuple(round(v * factor) for v in box))

    def _rescale_for_fast_load(self):
        """The resolution was changed and the plane shown will have other pixels:
        everything kept in its pixels goes with them, before the read takes
        the noise box and the plot the regions. Returns (the downsample factor
        to come, what puts everything back)."""
        before = getattr(self, "_downsample", 1) or 1
        full = getattr(self, "_full_image_shape", None)
        # (the astropy reader, without a coordinate system, never downsamples)
        after = before
        if full is not None and self.current_wcs is not None:
            after = downsample_factor(full, self._load_target_size())
        ratio = before / after

        rms_box, corners = list(self.current_rms_box), [(r, r.corners) for r in self.regions]
        layers = [(layer, layer.get("rms_box")) for layer in self.all_contour_sets()]
        keys = [
            (s, ("center_x", "center_y") + (("width", "height") if s.get("unit", "pixels") == "pixels" else ()))
            for s in self.shape_annotations
        ]
        keys += [(a, ("x", "y")) for a in self.text_annotations]
        keys += [(a, ("x1", "y1", "x2", "y2")) for a in self.arrow_annotations]
        keys += self.measured_points()
        marks = [(item, dict(item)) for item, _keys in keys]
        disk = self.solar_disk_center

        def restore():
            self.current_rms_box = rms_box
            self.solar_disk_center = disk
            for region, box in corners:
                region.corners = box
            for layer, box in layers:
                layer["rms_box"] = box
            for item, values in marks:
                item.update(values)

        def there(box):
            """The noise box ``box`` in the pixels to come: whole ones, so that back in all
            of them it is what it was there, not a pixel off."""
            if after == 1:
                return self._box_in_full(before, box)
            other = tuple(round(v * ratio) for v in box)
            self._boxes_in_full[after, other] = tuple(box)
            return other

        if ratio != 1:
            self.forget_annotation_history()  # (in the pixels there were)
            self.give_up_measuring()
            usual = rms_box == default_rms_box(self.current_image_data.shape)
            self.current_rms_box = default_rms_box([-(-n // after) for n in full]) if usual else list(there(rms_box))
            if disk is not None:
                self.solar_disk_center = tuple(v * ratio for v in disk)
            for region, box in corners:
                region.corners = tuple(v * ratio for v in box)
            for layer, box in layers:
                if box is not None and layer["source"] == "same":
                    layer["rms_box"] = there(box)
            for item, names in keys:
                item.update({name: item[name] * ratio for name in names if name in item})
        return after, restore

    def _pixels_read(self):
        """How many of the image's pixels are shown, in words."""
        nx, ny = self.current_image_data.shape
        full = tuple(getattr(self, "_full_image_shape", None) or (nx, ny))
        if full != (nx, ny):
            return f"{nx:,} × {ny:,} of the image's {full[0]:,} × {full[1]:,} pixels are read"
        if self.downsample_toggle.isChecked():
            return f"This image is small: all its {nx:,} × {ny:,} pixels are read"
        return f"All the image's {nx:,} × {ny:,} pixels are read"

    def _load_target_size(self):
        """The largest side, in pixels, of an image that is read at a lower resolution; 0 for none."""
        if hasattr(self, "downsample_toggle") and self.downsample_toggle.isChecked():
            return LOWER
        return 0

    def can_be_reduced(self):
        """Whether the image shown is, or could be, read at a lower resolution:
        it is large, and has a coordinate system (_rescale_for_fast_load)."""
        return self.current_wcs is not None and downsample_factor(self._full_image_shape, LOWER) > 1

    def _read_image(
        self,
        imagename,
        stokes,
        threshold,
        rms_box,
        target_size,
        fallback_stokes,
        against,
        new_image=False,
        label=None,
    ):
        """The :class:`ImageRead` of these inputs, and of the plane shown (of
        an image with as many): read ahead by the prefetcher, or now in the
        worker process (``new_image``: as read_new_image does, in one job).
        Raises Cancelled, also if the tab was closed meanwhile."""
        label = label or self.load_label(imagename)
        # Let a background read of this file finish before reading it again
        image_prefetcher.settle(
            imagename, wait=lambda future: wait_for(self, label, future)
        )
        sun_radius = self.sun_limit()
        plane = self._plane_to_read()
        read = image_prefetcher.take(
            imagename, stokes, threshold, rms_box, target_size, sun_radius, *plane, against
        )
        if read is None or (fallback_stokes is None and read.stokes != stokes):
            read = run_in_background(
                self,
                label,
                read_new_image if new_image else read_image,
                imagename,
                stokes,
                threshold,
                rms_box,
                target_size,
                fallback_stokes,
                sun_radius,
                *plane,
                against,
            )
            read.remember()
        if self.closed:
            raise Cancelled()
        if new_image and read.pix is not None and uses_rms(read.stokes):
            # Its ratios are measured against its own noise box, not the previous image's
            own = tuple(default_rms_box(read.pix.shape))
            if own not in (rms_box, read.rms_box):  # read ahead
                return self._read_image(
                    imagename, read.stokes, threshold, own, target_size, None, against, label=label
                )._replace(available=read.available)
        return read

    def load_data(
        self,
        imagename,
        stokes,
        threshold,
        auto_adjust_rms=False,
        fallback_stokes=None,
        on_read=None,
        view=(None, None),
    ):
        """Read the ``stokes`` product of ``imagename`` and make it the tab's
        image; returns the product shown.

        With ``fallback_stokes`` (for a newly opened image), an image lacking
        a plane ``stokes`` needs shows that product instead (``stokes_note``
        says so), and the Stokes choices are limited to those the image offers.

        ``on_read`` is called once the image is read, before anything of the
        tab changes (a new image: the tab takes its name then). That is first
        converted to ``view``, a sky frame and a unit, each None for its own,
        and ``on_read`` is given what convert_first gives.

        Raises Cancelled if the user cancels the read, StokesUnavailable or
        ImageUnreadable if it fails; the tab is unchanged then.
        """
        if self.current_image_data is None:
            self.await_image(imagename, at_once=self.no_image is not None)
        target_size = self._load_target_size()
        rms_box = tuple(self.current_rms_box)
        against = self._against(imagename, self._plane_to_read()[0])
        how = threshold, rms_box, target_size, fallback_stokes
        read = self._read_image(imagename, stokes, *how, against, new_image=auto_adjust_rms)
        own = read if self.source_path(imagename) == imagename else None  # (of the file as it is)
        if on_read is not None:
            of_copy = against and against._replace(source=(imagename, own.plane))
            coming = self.convert_first(
                imagename, view, own, lambda copy, label: self._read_image(copy, own.stokes, *how, of_copy, True, label)
            )
            on_read(coming)
            if coming is not None:
                imagename, read, against, self.read_as_it_is = coming.shown, coming.read, of_copy, own
        self.current_rms_box = list(rms_box)
        self._take_plane(read, own)
        self._take_comparison(read, against)
        if fallback_stokes is not None:
            self._offer_available_stokes(read.available, stokes, read.stokes)

        self._loaded_threshold = threshold
        self._loaded_sun_limit = self.sun_limit()
        pix = read.pix
        self.current_image_data = pix
        self._cached_imagename = self._own_header = None  # (its header anew too: a file may be rewritten)
        if read.csys_record is not None:
            self.current_wcs = coordsys_from_record(read.csys_record)
            self._no_coordsys_for = None
            self.psf = read.psf
            self._full_image_shape, self._downsample = self._full_resolution(
                imagename, target_size
            )
        else:
            # Read with astropy: nothing of the previous image's may remain,
            # its beam and its coordinate system (zoom to 1°, the solar disk,
            # HPC detection); and this reader does not downsample
            self.current_wcs = None
            self._no_coordsys_for = imagename
            self.psf = None
            self._full_image_shape = pix.shape
            self._downsample = 1

        if pix is not None:
            nx, ny = pix.shape  # the image is indexed [x, y]
            # Only auto adjust noise box dimensions when loading a new image:
            # a band along the bottom, inset from the sides
            if auto_adjust_rms:
                self.current_rms_box = default_rms_box(pix.shape)

            if self.solar_disk_auto_compute:
                self.solar_disk_center = None  # (found anew when it is drawn)

            # Make sure noise box is within image bounds
            if self.current_rms_box[1] > nx:
                self.current_rms_box[1] = nx
            if self.current_rms_box[3] > ny:
                self.current_rms_box[3] = ny

        try:
            if is_fits(imagename):
                self.current_header = dict(header_of(fits_header(imagename), read.planes, read.plane))
            else:
                self.current_header = _casa_header(info_of(casa_info(imagename), read.planes, read.plane), self.psf)
            self._current_bunit = str(self.current_header.get("BUNIT") or "")
        except Exception as e:
            logger.warning(f"The image's header could not be read: {e}")
            self.show_status_message(f"The image's header could not be read: {why_failed(e)}")
            self.current_header = None
            self._current_bunit = ""
        if pix is not None:
            try:
                self.show_image_stats()  # (with the unit and the coordinates of its header)
            except Exception as e:
                logger.error(f"Error showing image stats: {e}")
                self.show_status_message(f"The numbers of the image could not be worked out: {why_failed(e)}")
        self._offer_conversions(imagename, read.stokes)

        # Without a beam its switch is greyed, but stays as the user left it:
        # the next image may have one
        self.show_beam_checkbox.setEnabled(bool(self.psf))
        self.show_beam_checkbox.setToolTip(BEAM_TIP if self.psf else NO_BEAM)

        # Enable NOAA Events button when an image is loaded
        if hasattr(self, "noaa_events_btn"):
            self.noaa_events_btn.setEnabled(True)
        if hasattr(self, "helioviewer_btn"):
            self.helioviewer_btn.setEnabled(True)
        return read.stokes

    def _offer_conversions(self, path, stokes):
        """What the ``stokes`` product of the image ``path`` can be converted to, in
        the two switches of the header: nothing where the file does not say in which
        unit or coordinates it is, and no unit of a ratio or an angle. What the image
        lacks for the other unit or coordinates is said there."""
        frame, self.file_unit = own_view(path)
        self.lacks = what_it_lacks(self.source_path(path), (frame, self.file_unit), self.current_wcs)
        unit = None if uses_rms(stokes) else self.file_unit
        self.tb_btn.setEnabled(unit is not None)
        if unit is not None:
            self.tb_btn.show_state("K" if unit == "k" else "Jy/beam")
            self.tb_btn.offer(self.lacks[1])
        frame = frame if self.current_wcs is not None else None
        self.hpc_btn.setEnabled(frame is not None)
        if frame is not None:
            self.hpc_btn.show_state("Solar XY" if frame == "solar" else "RA/Dec")
            self.hpc_btn.offer(self.lacks[0])

    def on_stokes_changed(self, stokes):
        if not self.imagename:
            return

        # One piece of work for the user, from the read to the drawing
        with busy(f"Loading {product_words(stokes)}…", self):
            self._change_stokes(stokes)

    def _change_stokes(self, stokes):
        try:
            self.load_data(self.imagename, stokes, self.threshold())
            self._range_stokes = stokes
        except Exception as e:
            import traceback

            cancelled, what = isinstance(e, Cancelled), product_words(stokes)
            if cancelled:
                self.show_status_message(f"Stopped: {what} was not read")
            if isinstance(e, StokesUnavailable):
                # e.g. "The image has no Stokes Q plane (only I, V)."
                toast(self, f"{product_words(stokes, first=True)} cannot be shown", str(e), tone="warning")
            elif not cancelled:
                why, advice = why_not_shown(f"{product_words(stokes, first=True)} of {self.shown_name()}", e)
                more = "" if isinstance(e, ImageNotShown) else traceback.format_exc()
                fault(self, why, advice=advice, detail=more, about=THE_PICTURE)
            # Back to the product still on screen
            shown = getattr(self, "_range_stokes", "I")
            if self.stokes_combo.currentText() != shown:
                self.stokes_combo.blockSignals(True)
                self.stokes_combo.setCurrentText(shown)
                self.stokes_combo.blockSignals(False)
            return

        clear_fault(self, THE_PICTURE)
        if self.current_image_data is not None:
            self.go_over_to_look(None)  # (the other image may lack the product)
            dropped = self.keep_display_filters()
            dmin, dmax, _note = self.take_range(self.usual_range())
            self.plot_from_controls()

            self.show_status_message(
                self.blank_product_note()
                or dropped
                or f"{product_words(stokes, first=True)}: {self.range_words(dmin, dmax)}"
            )

    def _update_stokes_combo_state(self, available_stokes):
        """Offer the products that the image's planes ``available_stokes``
        (["I"], ["I", "Q", "U", "V"], ["RR", "LL"]...) give."""
        self.stokes_picker.offer_correlations(available_stokes)
        offer_products(self.stokes_combo, available_stokes)
        self._available_stokes = available_stokes

    def _offer_available_stokes(self, available, requested, shown):
        """Enable the Stokes choices the image offers (``available``); if
        ``requested`` could not be shown, select ``shown``, for the status bar
        to say so with the image's name (WSClean writes a file for each Stokes
        parameter: a box would come at every step through them)."""
        self._update_stokes_combo_state(available)
        self.stokes_note = ""
        if shown == requested:
            return
        missing = missing_planes(requested, available)
        if missing == [requested]:
            why = f"it has no {product_words(requested)}"
        else:
            why = f"{product_words(requested, first=True)} needs {', '.join(missing)}, which it lacks"
        self.stokes_note = f"{why}: showing {product_words(shown)}"
        self.stokes_combo.blockSignals(True)
        self.stokes_combo.setCurrentText(shown)
        self.stokes_combo.blockSignals(False)
