"""
Images that no pane has open, for a figure of them: each as a pane would show it.
And a pane as it would be with the image that passes over its own (GoneOver).

A worker process reads what the pane would read of the image it opens
(processing/opened_image.py), and :class:`Unopened` takes the place of the pane
that has it: in the pane's look, with its overlays and what is marked on its
own image, each where that is on this one. So what draws a pane on a figure
(core/pane_figure.py) draws an image that is not open too, by the same rules.
"""

import copy
import math
from functools import partial

from ..coordinates.sun_globe import pixels_of
from ..processing.image_data import default_rms_box, downsample_factor
from ..processing.image_meta import coordsys_from_record, pixel_scales_deg
from ..processing.opened_image import Lines, Opened, opened_image
from ..processing.pictures import Look
from ..processing.planes import record_of
from ..processing.series_frames import why
from ..processing.series_pool import series_pool
from ..processing.sky_view import limits_for
from ..processing.small_pictures import SmallPicture
from ..ui.background import Cancelled, one_wait, wait_for
from .pane_figure import Stead

MARKS = (
    "regions", "shape_annotations", "text_annotations", "arrow_annotations", "_ruler_ends", "_profile_cut", "distance_line",
)
MOST_IMAGES = 24  # of a figure
# So many pixels come to the window for one, of all its images together (4 bytes
# each): of 24 images all up to 1040 x 1040. More of them are thinned out: on a
# page of paper they would stand closer than any printer's
PIXELS = 26_000_000


def read_images(pane, asked):
    """The images ``asked`` for, [(path, what a difference is of, a
    differences.Against, or None)], each an :class:`Opened` as ``pane`` would
    have it. The window waits for them; raises Cancelled."""
    job = _how_to_open(pane, math.isqrt(PIXELS // len(asked)))
    futures = [series_pool.submit(*job(*one)) for one in asked]
    opened, label = [], f"Reading {len(asked)} images…" if len(asked) > 1 else "Reading the image…"
    try:
        with one_wait(pane.window()) as work:
            for (path, _against), future in zip(asked, futures):
                work.part(label, len(opened), len(asked))
                try:
                    opened.append(wait_for(pane.window(), label, future))
                except Cancelled:
                    raise
                except Exception as e:  # (its process ended, say)
                    opened.append(Opened(path, SmallPicture(path, error=why(e))))
    finally:
        for future in futures:
            future.cancel()
    return opened


def _how_to_open(pane, size):
    """What gives the job of the worker that reads an image as ``pane`` would,
    no more than ``size`` pixels wide or tall, from its path and what it is
    compared with."""
    look = pane.look(pane._shown_display())
    made = Look(radial=look.radial, centre=look.centre if look.radial != "off" else None, subtract=look.subtract)
    scale_bar, grid = pane.show_scale_bar_checkbox.isChecked(), pane.show_sun_grid_checkbox.isChecked()
    reading = pane.reading()
    reading = reading._replace(
        sun=reading.sun or scale_bar or grid, grid=pane.sun_grid_style["frame"] if scale_bar or grid else ""
    )
    lines = tuple(
        Lines(layer["stokes"], layer.get("threshold", 5.0), None if layer.get("use_default_rms_region", True) else layer["rms_box"])
        for layer in own_layers(pane)
    )

    def job(path, against):
        asked = path, reading._replace(against=against), size, made, _view_to(pane, path), lines
        return opened_image.__module__, opened_image.__name__, *asked

    return job


def _view_to(pane, path):
    """What ``pane`` goes on with from its image to that of the file ``path``."""
    return pane.view_to(path, pane.converted_to()[0] is not None)


def own_layers(pane):
    """The contours of the image itself, those that ``pane`` shows."""
    if not pane.show_contours_checkbox.isChecked():
        return []
    return [layer for layer in pane.contour_layers if layer.get("enabled", True) and layer["source"] == "same"]


class _Chosen:
    """What is chosen in a control of the pane."""

    def __init__(self, text):
        self._text = text

    def currentText(self):
        return self._text


class Unopened(Stead):
    """``pane`` as it would be with the image ``opened`` (an Opened that is not
    left out), in the colours of ``look`` (a pictures.Look) with the ``norm``,
    which ``others`` have too or it has for itself."""

    def __init__(self, pane, opened, look, norm, others=False):
        super().__init__(pane)
        self._look, self._norm = look, norm
        self._take_image(opened)
        if look.stretch == "histeq" and not others:  # (it goes by all the pixels, then)
            self._norm = self._norm_for(look.stretch, norm.vmin, norm.vmax, look.gamma, self.current_image_data)
        self._take_sun(opened)
        self._take_lines(opened)
        self._take_marks(opened)

    def as_drawn(self):
        """(For draw_pane.) What draw_plot is told: see pane_figure._as_drawn."""
        vmin, vmax, stretch, _gamma = self._last_norm_params
        return self._norm, self._look.cmap, stretch, vmin, vmax, self.view_limits

    def shape(self):
        """How many times as tall as wide what it shows of the image is."""
        (x0, x1), (y0, y1) = self.view_limits or ((0, side) for side in self.current_image_data.shape[:2])
        return abs((y1 - y0) / (x1 - x0))

    def scale(self):
        """What its colorbar says, for a comparison."""
        return (self.display_unit(), *self._last_norm_params)

    def facts(self):
        """What the title of the image says, each for itself."""
        header, record = self._cached_fits_header or {}, self._cached_csys_record or {}
        asked = self.shown_name(), self.planes(), self.plane, self.difference_of()
        title, _time = self._title_and_time(self._cached_fits_flag, header, record, *asked)
        return self._full_title(title, self.stokes_combo.currentText()).split(" · ")

    def _take_image(self, opened):
        """All that load_data and the first drawing find out about an image."""
        read, look = opened.read, self._look
        self.imagename = opened.shown
        self._converted_from = opened.path
        self._converted = {} if opened.shown == opened.path else {opened.native: opened.shown}
        self.native_view = opened.native
        self._planes, self.plane = opened.planes, opened.plane
        self._plane_read = read.planes, read.plane
        made = self.difference is not None
        self.compared, self.saved_as = (read.compared, None) if made else (None, read.compared)
        self.not_compared = read.refused
        self.stokes_combo = _Chosen(read.stokes)

        self.current_image_data = read.pix
        self._cached_transposed = (read.pix if opened.drawn is None else opened.drawn).T
        self.current_rms_box = default_rms_box(read.pix.shape)
        self.psf = read.psf
        self.current_header = self._cached_fits_header = opened.header
        self._cached_fits_flag = opened.header is not None
        self._current_bunit = (
            opened.header.get("BUNIT", "") if opened.header else getattr(read.info, "brightness_unit", "")
        )
        self._cached_imagename = self.imagename
        self._own_header = self._cached_wcs_obj = self._cached_wcs_of = None
        self.current_wcs = self._cached_csys = self._cached_summary = self._cached_csys_record = None
        self._full_image_shape, self._downsample = read.pix.shape, 1
        self._no_coordsys_for = None if read.csys_record is not None else self.imagename
        if read.csys_record is not None:
            self.current_wcs = coordsys_from_record(read.csys_record)
            self._cached_csys_record = record_of(read.info.csys_record, read.planes, read.plane)
            self._cached_csys = coordsys_from_record(self._cached_csys_record)
            self._cached_summary = read.info.summary
            self._full_image_shape = opened.shape
            self._downsample = downsample_factor(opened.shape, opened.target_size)

        self.closer = opened.closer
        self._radial_filter = look.radial
        self._subtract_background = look.subtract and self.has_background()
        if self._subtract_background:  # (what it is does not matter any more, but that there was one)
            self._background = self._background_key(), None if opened.drawn is None else opened.drawn
        self._last_norm_params = float(self._norm.vmin), float(self._norm.vmax), look.stretch, look.gamma
        self.composite = self._composite_drawing = self._composite_key = self.passing = None
        self._composite_marks = self._composite_over = ()

    def _take_sun(self, opened):
        """Where the Sun is on it, as SolarDiskMixin and SunOverlaysMixin know it."""
        if self.solar_disk_auto_compute:
            self.solar_disk_center = None
        self._solar_disk_guess = None
        found = None, None, "the image does not say where the Sun is"
        if opened.sun is not None:
            x, y, radius = opened.sun
            diameter = 120 * radius * pixel_scales_deg(self.current_wcs)[0]
            found = (x, y), diameter if opened.dated else None, ""
        self._sun_found = self.imagename, self.current_wcs, found
        self._globe_found = None
        if opened.globe is not None:
            globe, axes, zero = opened.globe
            wcs = self._get_wcs_object(
                self._cached_fits_flag, self._cached_fits_header or {}, self._cached_csys, self._cached_summary
            )
            place = partial(_on_globe, wcs, axes)
            self._globe_found = self.imagename, self.current_wcs, self.sun_grid_style["frame"], (globe, place, zero)

    def _take_lines(self, opened):
        """The contours: those of the image itself are its own, and those of another
        image that follows are of the one that is nearest in time to this one."""
        self.contour_layers, read = [dict(layer) for layer in self.contour_layers], iter(opened.lines)
        self.contours_drawn = ()
        for layer in own_layers(self):
            lines = next(read)
            layer.update(contour_data=None, contour_wcs=None, loaded_path=None, why_not=None)
            if isinstance(lines, str):
                layer["why_not"] = lines
                continue
            pixels, record = lines
            layer.update(contour_data=pixels, loaded_path=self.imagename)
            if record is not None:
                layer["contour_wcs"] = coordsys_from_record(record)
        for layer in self.contour_layers if self.show_contours_checkbox.isChecked() else ():
            before = layer["external_image"]
            if layer.get("enabled", True):
                self._go_to_nearest(layer)
            if layer["external_image"] != before:
                self._load_contour_layer(layer)

    def _take_marks(self, opened):
        """The view, and what is marked on the pane's image: where a step to this
        one puts them."""
        _own_marks(self)
        self._ruler_start = self._profile_start = None  # (a line that is begun is not of it)
        self._measured_image, view = self.imagename, _view_to(self.pane, opened.path)
        header = self._cached_fits_header or {}
        wcs = self._get_wcs_object(self._cached_fits_flag, header, self._cached_csys, self._cached_summary)
        there = self.current_image_data.shape[:2], wcs, self._sky_header()
        self.view_limits = limits_for(view, *there)
        self._carry_marks(view, *there)


def _own_marks(stead):
    """What is marked on the pane that ``stead`` takes the place of stays there:
    these are copies, to go where they are on another image."""
    regions, chosen, marks, homes = stead.regions, stead.selected_region, stead._all_marks(), stead._homes
    for name in MARKS:
        setattr(stead, name, copy.deepcopy(getattr(stead, name)))
    stead._homes = {
        id(own.of): homes[id(its.of)]._replace(of=own.of) for own, its in zip(stead._all_marks(), marks) if id(its.of) in homes
    }
    stead.selected_region = next((own for own, its in zip(stead.regions, regions) if its is chosen), None)
    stead._annot_undo, stead._annot_redo = [], []


class GoneOver(Stead):
    """``pane`` as it will be once it has gone over to the image that passes over
    its own, one of a movie: the view, and what is marked, are where a step to
    that puts them."""

    def __init__(self, pane):
        super().__init__(pane)
        _own_marks(self)
        picture = self._gone_to = pane.passing.picture
        view = _view_to(pane, picture.path)
        there = picture.shape, pane.curtain.wcs_of(picture), picture.header
        self._carry_marks(view, *there)
        xlim, ylim = limits_for(view, *there) or [(-0.5, side - 0.5) for side in picture.shape]
        self._view = view._replace(shape=picture.shape, xlim=xlim, ylim=ylim, zoom=None)

    def _view_shown(self, turned=False):
        return self._view

    def source_path(self, path=None):
        return self.pane.source_path(path) if path else self._gone_to.path


def _on_globe(wcs, axes, points):
    return pixels_of(wcs, points, axes)
