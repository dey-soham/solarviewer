"""
Rendering the image tab: plot_image and its drawing steps.
"""

import logging
import math
import re
import weakref
from contextlib import contextmanager

import matplotlib
import numpy as np
from matplotlib.axes import Axes
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import LogNorm
from matplotlib.patches import Ellipse

from ..processing.norms import difference_norm, stretch_norm
from ..processing.image_meta import beam_in_pixels, casa_info, fits_header
from ..processing.image_meta import header_time, pixel_steps, pixel_turn, plane_frequency, record_time
from ..processing.instruments import image_source
from ..processing.planes import header_of, info_of
from ..processing.stokes import product_title
from ..processing.differences import Words, in_words
from ..processing.colormaps import ensure_solar_colormaps
from ..processing.contour_layers import colour_legend, contour_layer_settings
from ..processing.display_resolution import draw_at_screen_resolution
from ..processing.plot_style import beam_ellipse, clear_figure
from ..processing.radial_filter import range_through
from ..processing.ranges import display_range
from ..processing.regions import with_its_pixels
from .canvas import READOUT_HINT
from .loading import why_in_short
from ..processing.sky_view import (
    PASSING,
    KeptView,
    label_sky_axes,
    limits_for,
    marks_map,
    moved_boxes,
    snap,
    wcs_kind,
)
from ..processing.fits_io import is_fits, readable_image_path
from ..ui.background import Cancelled, run_in_background
from ..ui.busy import busy
from ..ui.errors import ITSELF_NEEDED
from ..ui.styles import theme_manager

logger = logging.getLogger(__name__)


def _place_along(norm, value, low, high):
    """Where ``value`` is along a colorbar of ``norm`` that goes from ``low``
    to ``high``: 0 to 1."""
    try:
        return float(norm(value))
    except Exception:
        return (value - low) / (high - low)


def _spread_ticks(norm, vmin, vmax, most):
    """Round values between ``vmin`` and ``vmax``, no two closer along a
    colorbar of ``norm`` than a ``most``-th part of it."""
    from matplotlib.ticker import LogLocator, MaxNLocator

    low, high = min(vmin, vmax), max(vmin, vmax)
    if not (high > low):
        return [low]
    # Histogram equalized: round values at even steps along it
    even = getattr(norm, "even_ticks", None)
    ticks = even(most) if callable(even) else None
    if ticks and len(ticks) >= 2:
        return ticks
    if isinstance(norm, LogNorm) and low > 0:
        # Powers of ten, and within one or two of them 2 and 5 times those
        subs = (1.0,) if high / low >= 100 else (1.0, 2.0, 5.0)
        candidates = LogLocator(subs=subs).tick_values(low, high)
    else:
        candidates = MaxNLocator(nbins=most * 2).tick_values(low, high)
    candidates = [t for t in candidates if low <= t <= high]
    kept, last = [], None
    for tick in candidates:
        place = _place_along(norm, tick, low, high)
        if last is None or place - last >= 1.0 / most - 1e-6:  # (0.6 less 0.4 is a little under 0.2)
            kept.append(tick)
            last = place
    return kept or [low, high]


def _plain_number(value):
    """``value`` in few plain figures: 6119, 552.7, -6.66, 0, 1.5e+06."""
    if value == 0:
        return "0"
    if 0.01 <= abs(value) < 1e5:
        text = f"{value:.4g}"
        return text if "e" not in text else f"{value:.0f}"
    return f"{value:.2g}"


def _pixel_rotation(csys):
    """The 2x2 PC matrix of an image's first two axes (how its pixel grid is
    turned against the sky, as LASCO's is by its roll), or None when it is
    the identity or cannot be read. The reference pixel, value and increment
    of ``csys`` say nothing of it, so a display WCS built from them alone
    needs it too."""
    try:
        pc = pixel_turn(csys)
    except Exception as e:
        logger.debug("How the pixels are turned cannot be read: %s", e)
        return None
    if np.allclose(pc, np.eye(2), atol=1e-9) or not np.all(np.isfinite(pc)):
        return None
    return pc


def _strip_above(ax, gap_pt, height_pt):
    """An axes locator: a strip ``height_pt`` tall and the width of ``ax``,
    ``gap_pt`` over it as drawn (the box its image settles into, once
    its aspect is applied), in the figure's coordinates."""
    from matplotlib.transforms import Bbox

    def locate(_axes, _renderer):
        ax.apply_aspect()
        box, px = ax.bbox, ax.figure.dpi / 72.0  # (a saved figure has another)
        strip = Bbox.from_extents(
            box.x0, box.y1 + gap_pt * px, box.x1, box.y1 + (gap_pt + height_pt) * px
        )
        return ax.figure.transSubfigure.inverted().transform_bbox(strip)

    return locate


# What the pill and Cancel dialog say of a filter being worked out
RADIAL_LABELS = {
    "ratio": "Dividing by the radial median…",
    "nrgf": "Working out the radial filter (NRGF)…",
    "fnrgf": "Working out the radial filter (FNRGF)…",
}
NO_BACKGROUND = "The background in {} cannot be read"

# The colorbar of a pane of a compare page: a strip over the image, its
# height and its gap from the image, in points
COMPACT_CB_HEIGHT_PT = 6
COMPACT_CB_GAP_PT = 5
COMPACT_CB_TICKS = 5  # at most this many values along it
# The colorbar of a single image: its gap from the image and its width
CB_GAP_PT = 9
CB_WIDTH_PT = 13


def _drawn_range(norm, stretch, vmin, vmax):
    """The range the image is drawn with: ZScale's own and a logarithm's,
    which has no zero, else ``vmin``-``vmax`` (the Min and Max of the
    inspector)."""
    if stretch in ("zscale", "log") and norm.scaled():
        return norm.vmin, norm.vmax
    return vmin, vmax


class RenderingMixin:
    """Draws the current image: norm, WCS axes, title, colorbar, styling, beam, layout.

    plot_image() is the entry point; it reuses the existing image in place
    (_try_fast_redraw) when only the colormap/normalization changed.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``arrow_annotations``, ``beam_style``, ``canvas``, ``compared``,
    ``composite_field``, ``composite_title``, ``contour_layers``,
    ``current_image_data``, ``current_wcs``, ``difference_of``, ``difference_title``,
    ``draw_composite_over``, ``draw_contours``,
    ``_draw_solar_disk``, ``_draw_sun_overlays``, ``figure``,
    ``grid_style``, ``_image_filters``, ``imagename``,
    ``init_region_editor``, ``is_ratio``, ``_labels_were_of``, ``limits_asked``,
    ``make_room_for_key``, ``mark_composite``, ``marks_asked``, ``measured_points``,
    ``paint_composite``, ``painted_composite``,
    ``plot_settings``, ``psf``, ``redraw_measurements``, ``shape_annotations``,
    ``show_beam_checkbox``, ``show_solar_disk_checkbox``,
    ``show_status_message``, ``shown_composite``, ``solar_disk_auto_compute``,
    ``solar_disk_center``, ``solar_disk_style``, ``source_path``,
    ``sun_on_image``, ``take_range``, ``text_annotations``, ``usual_range``, ``_view_target``
    """

    # What stands round the image of a plot that is not compact (a figure that
    # is saved may do without: core/pane_figure.py)
    plot_axes = True
    plot_colorbar = True

    def _get_render_state(self):
        """
        Capture the current structural state of the plot.
        Returns a dict of values that, if changed, require a full redraw.
        """
        state = {
            "data_id": (
                id(self.current_image_data)
                if self.current_image_data is not None
                else None
            ),
            "shape": self.current_image_data.shape[:2] if self.current_image_data is not None else None,
            "wcs_id": id(self.current_wcs) if self.current_wcs else None,
            "fits_flag": self._cached_fits_flag,
            # Overlay states
            "show_beam": self.show_beam_checkbox.isChecked(),
            "show_grid": self.show_grid_checkbox.isChecked(),
            "show_solar_disk": self.show_solar_disk_checkbox.isChecked(),
            "show_sun_grid": self.show_sun_grid_checkbox.isChecked(),
            "show_scale_bar": self.show_scale_bar_checkbox.isChecked(),
            "show_contours": self.show_contours_checkbox.isChecked(),
            "compact": self.compact_plot,
            "pane_axes": self.pane_axes,
            "pane_colorbar": self.pane_colorbar,
            "radial_filter": self.radial_filter,
            "radial_centre": self._radial_centre() if self.radial_filter != "off" else None,
            "background_subtracted": self.background_subtracted,
            "composite": self.shown_composite(),
        }

        # Settings snapshots (identity of loaded contour data tracked separately)
        state["contour_data_id"] = tuple(
            id(layer.get("contour_data")) for layer in self.contour_layers
        )
        state["contour_settings"] = str(
            [contour_layer_settings(layer) for layer in self.contour_layers]
        ) + str(self.contour_options)

        state["grid_settings"] = str(self.grid_style)
        state["beam_settings"] = str(self.beam_style)
        state["solar_disk_settings"] = str(self.solar_disk_style)
        state["sun_overlay_settings"] = str((self.sun_grid_style, self.scale_bar_style))
        state["plot_settings"] = str(self.plot_style())
        state["shape_annotations"] = str(self.shape_annotations)
        state["text_annotations"] = str(self.text_annotations)
        state["arrow_annotations"] = str(self.arrow_annotations)

        return state

    # ------------------------------------------------------ radial filter
    @property
    def radial_filter(self):
        """How the drawn image is normalised radially: 'off', 'ratio',
        'nrgf' or 'fnrgf' (core/radial_filter.py). The data keep their
        values."""
        return getattr(self, "_radial_filter", "off")

    def _radial_centre(self):
        """What the radial filter's rings are around, in the image's pixels
        (x, y): the Sun, where the solar disk has it. Where that is not
        known, or far from the image (one of another source), the reference
        pixel; the middle if that is off the image."""
        nx, ny = self.current_image_data.shape
        middle = (nx - 1) / 2, (ny - 1) / 2
        sun = self.sun_on_image()[0] if self.solar_disk_auto_compute else self.solar_disk_center
        if sun is not None and math.dist(sun, middle) < 3 * math.hypot(nx, ny):  # (false of NaN)
            return sun
        try:
            x, y = (float(v) for v in self.current_wcs.referencepixel()["numeric"][:2])
        except Exception:
            return middle
        return (x, y) if 0 <= x < nx and 0 <= y < ny else middle

    # The background plane a prepared coronagraph image carries (the F
    # corona and stray light under it, LASCO_CALIBRATION.md) can be taken
    # away from what is drawn, leaving the K corona
    @property
    def background_subtracted(self):
        return bool(getattr(self, "_subtract_background", False))

    def has_background(self):
        """Whether the file carries a background plane (BKGEXT in its
        header names the extension), one that can be read, as far as that was
        tried."""
        header = getattr(self, "current_header", None) or {}
        if self.current_image_data is None or not str(header.get("BKGEXT", "") or "").strip():
            return False
        return not self._background_read() or self._background[1] is not None

    def _background_key(self):
        return (self.imagename, getattr(self, "_downsample", 1) or 1, self.current_image_data.shape)

    def _background_read(self):
        """Whether the background plane of the image is at hand."""
        cached = getattr(self, "_background", None)
        return cached is not None and cached[0] == self._background_key()

    def _read_background(self, run=lambda fn, *args: fn(*args)):
        """Read the background plane and keep it, ``run(fn, *args)`` being
        how the reader is called."""
        from ..processing.image_data import read_background

        key = self._background_key()
        try:
            plane = run(read_background, self.imagename, key[1])
        except Cancelled:
            raise
        except Exception as e:
            logger.warning(f"Background plane of {self.imagename} not read: {e}")
            plane = None
        if plane is not None and plane.shape != key[2]:
            logger.warning(f"Background plane {plane.shape} does not fit the image {key[2]}")
            plane = None
        self._background = (key, plane)

    def background_data(self):
        """The background plane sampled like the image, read once per
        file; None when there is none or it does not fit the image."""
        if not self.has_background():
            return None
        if not self._background_read():
            self._read_background()
        return self._background[1]

    def _unfiltered_display_data(self, subtract=None):
        """The image, or the image less its background (``subtract``, by
        default as chosen)."""
        data = self.current_image_data
        if subtract is None:
            subtract = self.background_subtracted
        if data is None or not subtract:
            return data
        plane = self.background_data()
        if plane is None:
            return data
        cached = getattr(self, "_subtracted", None)
        if cached is None or cached[0]() is not data or cached[1] is not plane:
            cached = self._subtracted = (weakref.ref(data), plane, (data - plane).astype(np.float32))
        return cached[2]

    def display_data(self):
        """The array drawn: the image, less its background when that is
        subtracted, radially filtered when a filter is on."""
        data = self._unfiltered_display_data()
        if data is None or self.radial_filter == "off":
            return data
        mode, centre = self.radial_filter, self._radial_centre()
        cache = self._radial_filter_cache()
        if cache.holds(data, mode, centre):
            return cache.get(data, mode, centre)
        # Not prepared (see prepare_display_data)
        with busy(RADIAL_LABELS[mode], self):
            return cache.get(data, mode, centre)

    def _radial_filter_cache(self):
        from .radial_filter import RadialFilterCache

        cache = getattr(self, "_radial_cache", None)
        if cache is None:
            cache = self._radial_cache = RadialFilterCache()
        return cache

    def prepare_display_data(self, radial=None, subtract=None):
        """What drawing with these choices (by default the current ones) needs
        and is slow, done in the worker process, where the window keeps
        drawing and it can be cancelled (raising Cancelled): reading the
        background plane and the radial filter, which took 11 s on a
        4096 x 4096 image.

        This runs the event loop, so it comes before drawing, from what the
        user did: never from a paint, a resize or a draw callback. There,
        display_data() does the same work where it stands."""
        radial = self.radial_filter if radial is None else radial
        subtract = self.background_subtracted if subtract is None else subtract
        with self._plots_put_off():
            if subtract and self.has_background() and not self._background_read():
                label = f"Reading the background of {self.shown_name()}…"
                self._read_background(
                    lambda fn, *args: run_in_background(self, label, fn, *args)
                )
            if radial == "off":
                return
            from ..processing.radial_filter import apply

            cache = self._radial_filter_cache()
            # (Again if the image was replaced meanwhile)
            while self.current_image_data is not None:
                data = self._unfiltered_display_data(subtract)
                centre = self._radial_centre()
                if cache.holds(data, radial, centre):
                    break
                filtered = run_in_background(
                    self, RADIAL_LABELS[radial], apply, data, radial, centre
                )
                cache.put(data, radial, centre, filtered)

    @contextmanager
    def _plots_put_off(self):
        """While what the drawing needs is worked out: a plot that a timer asks
        for in that wait is drawn once it has ended."""
        self._preparing_display = True
        try:
            yield
        finally:
            self._preparing_display = False
            if getattr(self, "_plot_after_preparing", False):
                self._plot_after_preparing = False
                self.schedule_plot(getattr(self, "_plot_done", None))

    def keep_display_filters(self):
        """After the image changed: prepare the filters that are on for it.
        Cancelling or a failure turns them off (the image they were on has
        gone). Returns None, or then what to tell the user when the drawing
        has ended, as its own messages would cover it."""
        wanted = self.background_subtracted and self.has_background()
        try:
            self.prepare_display_data()
            if not wanted or self.has_background():
                return None
            why = NO_BACKGROUND.format(self.shown_name())
        except Cancelled:
            why = "Filter cancelled"
        except Exception as e:
            logger.error(f"Display filter failed: {e}")
            why = f"Filter failed ({e})"
        self.set_background_subtraction(False, redraw=False)
        self.set_radial_filter("off", redraw=False)
        return f"{why}: it is off, and the image is drawn as it is"

    def value_unit(self):
        """The unit of the image's values: the file's for a Stokes plane,
        none for a ratio (Vfrac, Q/I..., or one image over another), degrees
        for PANG."""
        from ..processing.stokes import product_unit, unit_name

        if self.is_ratio():
            return ""
        unit = getattr(self, "_current_bunit", "") or ""
        combo = getattr(self, "stokes_combo", None)
        return product_unit(combo.currentText(), unit) if combo is not None else unit_name(unit)

    def display_unit(self):
        """The unit of what is drawn: the image's (less the background),
        or the filter's."""
        from .radial_filter import MODES

        if self.radial_filter != "off":
            return MODES[self.radial_filter][1]
        unit = self.value_unit()
        if self.background_subtracted and self.background_data() is not None:
            return f"{unit} less background" if unit else "less background"
        return unit

    def set_background_subtraction(self, on, redraw=True):
        """Draw the image less the background plane it carries (``on``),
        or as it is. Nothing happens to a file without one. The range is
        chosen afresh for what is now drawn. ``redraw`` False only records
        the choice (a preset draws itself)."""
        on = bool(on) and self.has_background()
        changed = on != self.background_subtracted
        if redraw and changed:
            try:
                self.prepare_display_data(subtract=on)
                if on and not self.has_background():
                    self.show_status_message(NO_BACKGROUND.format(self.shown_name()))
                    on = redraw = False
            except Cancelled:
                self.show_status_message("Background subtraction cancelled")
                on, redraw = self.background_subtracted, False
            except Exception as e:
                logger.error(f"Background subtraction failed: {e}")
                self.show_status_message(f"Background subtraction failed: {why_in_short(self.shown_name(), e)}")
                on, redraw = self.background_subtracted, False
        self._subtract_background = on
        box = getattr(self, "background_checkbox", None)
        if box is not None:
            box.blockSignals(True)
            box.setChecked(on)
            box.blockSignals(False)
        label = getattr(self, "range_unit_label", None)
        if label is not None and self.current_image_data is not None:
            label.setText(self.display_unit())
        self.show_radial_row()
        if not redraw or not changed or self.current_image_data is None:
            return
        with busy(self._draw_label(), self):
            vmin, vmax, _note = self.take_range(range_through(self.radial_filter))
            stretch = self.stretch_combo.currentText() if hasattr(self, "stretch_combo") else "linear"
            cmap = self.cmap_combo.currentText() if hasattr(self, "cmap_combo") else "viridis"
            self.plot_image(vmin, vmax, stretch, cmap, self._current_gamma())
        if self.window():
            self.show_status_message("Background subtracted: the K corona is drawn" if on else "Background kept: the total brightness is drawn")

    def on_background_toggled(self, checked):
        """The Display tab's background switch."""
        self.set_background_subtraction(checked)

    def set_radial_filter(self, mode, redraw=True):
        """Draw the image normalised radially in ``mode`` (or not, 'off').
        The range is chosen afresh for what is now drawn, since the old
        one was in another unit. ``redraw`` False only records the choice
        (a preset draws itself)."""
        from .radial_filter import MODES

        if mode not in MODES:
            raise ValueError(f"unknown radial filter {mode!r}")
        changed = mode != self.radial_filter
        if redraw and changed:
            try:
                self.prepare_display_data(radial=mode)
            except Cancelled:
                self.show_status_message("Radial filter cancelled")
                mode, redraw = self.radial_filter, False
            except Exception as e:
                logger.error(f"Radial filter failed: {e}")
                self.show_status_message(f"Radial filter failed: {why_in_short(self.shown_name(), e)}")
                mode, redraw = self.radial_filter, False
        self._radial_filter = mode
        combo = getattr(self, "radial_combo", None)
        if combo is not None:
            combo.blockSignals(True)
            combo.setCurrentIndex(list(MODES).index(mode))
            combo.blockSignals(False)
        label = getattr(self, "range_unit_label", None)
        if label is not None and self.current_image_data is not None:
            label.setText(self.display_unit())
        self.show_radial_row()
        if not redraw or not changed or self.current_image_data is None:
            return
        with busy(self._draw_label(), self):
            # (a coronagraph image shown as it is needs its tails cut)
            vmin, vmax, _note = self.take_range(range_through(mode) if self.is_coronagraph() else self.usual_range())
            stretch = self.stretch_combo.currentText() if hasattr(self, "stretch_combo") else "linear"
            cmap = self.cmap_combo.currentText() if hasattr(self, "cmap_combo") else "viridis"
            self.plot_image(vmin, vmax, stretch, cmap, self._current_gamma())
        if self.window():
            name = MODES[mode][0]
            self.show_status_message(f"Radial filter: {name.lower() if mode != 'off' else 'off'}")

    def on_radial_filter_changed(self, index):
        """The Display tab's radial filter choice."""
        from .radial_filter import MODES

        self.set_radial_filter(list(MODES)[index])

    def is_coronagraph(self):
        """Whether the image shown is a coronagraph's (LASCO, COR), the
        images the radial filter is made for."""
        from ..processing.instruments import is_coronagraph

        return self.current_image_data is not None and is_coronagraph(
            getattr(self, "current_header", {}) or {}, self.source_path() or ""
        )

    def show_radial_row(self):
        """The Display tab's radial filter row: shown for coronagraph
        images and while a filter is on, hidden otherwise (the Presets
        menu offers the filter for any image)."""
        row = getattr(self, "radial_row", None)
        if row is None:
            return
        row.setVisible(self.current_image_data is not None and (self.radial_filter != "off" or self.is_coronagraph()))
        background_row = getattr(self, "background_row", None)
        if background_row is not None:
            background_row.setVisible(self.has_background())
        for widget, tip in getattr(self, "_image_filters", {}).items():
            widget.setEnabled(self.compared is None)
            widget.setToolTip(tip if self.compared is None else ITSELF_NEEDED)

    def _draw_label(self):
        name = self.shown_name()
        position = self.batch_position
        of = f" ({position[0]} of {position[1]})" if position is not None else ""
        return f"Drawing {name}{of}…" if name else f"Drawing{of}…"

    def plot_image(self, *args, **kwargs):
        """Draw the image (see _plot_image), with the wait cursor until it
        is on screen; the page hears of the range shown (the linked panes
        may take it, core/compare_sync.py)."""
        if getattr(self, "_preparing_display", False):
            # A timer, in the wait for what this needs: when that has ended
            self._plot_after_preparing = True
            return
        if not (self.canvas.width() and self.canvas.height()):
            # A pane of a page that is being laid out, which has no room yet:
            # when it has some (relayout_for_size)
            self._plot_after_room = True
            return
        self.canvas.plotting = True
        try:
            with busy(self._draw_label(), self):
                dropped = self.keep_display_filters()
                if dropped:
                    # The range asked for is the filter's, not the image's
                    args = (None, None) + args[2:]
                    kwargs.pop("vmin_val", None)
                    kwargs.pop("vmax_val", None)
                self._plot_image(*args, **kwargs)
        finally:
            self.canvas.plotting = False
        # The unit by the range boxes is that of what is drawn (the Stokes
        # product chosen, a filter)
        label = getattr(self, "range_unit_label", None)
        if label is not None and self.current_image_data is not None:
            label.setText(self.display_unit())
        page = getattr(self, "page", None)
        params = getattr(self, "_last_norm_params", None)
        if page is not None and params is not None and self.current_image_data is not None:
            page.sync.range_changed(self, params[0], params[1])
        if dropped:
            self._plot_done = None
            self.show_status_message(dropped)

    def _plot_image(
        self,
        vmin_val=None,
        vmax_val=None,
        stretch="linear",
        cmap="viridis",
        gamma=1.0,
        interpolation="nearest",
        preserve_view=True,
    ):
        if isinstance(cmap, str) and cmap not in matplotlib.colormaps:
            ensure_solar_colormaps()

        self._refresh_metadata_cache()

        # Use cached values
        fits_flag = self._cached_fits_flag
        header = self._cached_fits_header
        csys = self._cached_csys
        summary = self._cached_summary
        csys_record = self._cached_csys_record

        # Null-safe fallbacks for header and csys_record
        if header is None:
            header = {}
        if csys_record is None:
            csys_record = {}

        if self.current_image_data is None:
            return

        data = self.display_data()

        self._update_transposed_cache(data)

        stored_xlim = None
        stored_ylim = None
        if preserve_view and self.figure.axes:
            try:
                stored_xlim, stored_ylim = self._view_to_keep(data.shape[:2])
            except Exception:
                stored_xlim = None
                stored_ylim = None

        # Determine vmin/vmax
        if vmin_val is None:
            vmin_val = np.nanmin(data)
        if vmax_val is None:
            vmax_val = np.nanmax(data)
        vmin_val, vmax_val = display_range(vmin_val, vmax_val)
        self._show_canvas_page()
        self._sync_levels(data, vmin_val, vmax_val)

        norm = self._norm_for(stretch, vmin_val, vmax_val, gamma, data)
        if self._try_fast_redraw(
            norm, cmap, stretch, gamma, vmin_val, vmax_val, preserve_view
        ):
            return

        # The state this drawing is of, taken now: a setting can change
        # while it is drawn (loading hands the event loop a turn, and a
        # compare page may set the pane compact then), and a drawing
        # recorded as what it is not would never be done again
        state = self._get_render_state()
        clear_figure(self.figure)
        # Fresh norm for the new image (the one above may be attached to the old one)
        norm = self._norm_for(stretch, vmin_val, vmax_val, gamma, data)

        wcs_obj = self._get_wcs_object(fits_flag, header, csys, summary)

        # The view of the image this one replaces (the file before it in
        # a series, or itself before it was converted), where this one
        # has it: sky_view's limits_for
        kept_view = getattr(self, "_step_view", None)
        if kept_view is not None and stored_xlim is None:
            limits = self.limits_asked() or limits_for(kept_view, data.shape[:2], wcs_obj, header)
            if limits is not None:
                stored_xlim, stored_ylim = limits
        # ...and what is marked on it, where that lies on this one
        self._carry_marks(kept_view or self._marks_from, data.shape[:2], wcs_obj, header)
        self._marks_from = None

        limits = None if stored_xlim is None or stored_ylim is None else (stored_xlim, stored_ylim)
        ax = self.draw_plot(norm, cmap, stretch, vmin_val, vmax_val, limits, interpolation)

        self.init_region_editor(ax)
        self._init_box_zoom(ax)

        # Draw now rather than when idle, so it happens under the wait cursor
        self.canvas.draw()

        if self.cursor_readout.state_label.text() == "no image":
            self.cursor_readout.set_state(READOUT_HINT)

        # Save state for next update
        self._last_rendered_state = state

        self._last_norm_params = (vmin_val, vmax_val, stretch, gamma)
        # What that range is of, as drawn (a view being converted names
        # its new unit before the new image is loaded)
        self._shown_key = self.range_key()

    def draw_plot(self, norm, cmap, stretch, vmin, vmax, limits=None, interpolation="nearest"):
        """Draw what the pane shows on its figure, which is empty: the image,
        what is written round it, and all that lies over it. ``limits`` ((x0,
        x1), (y0, y1)) is the view, None the whole image. Returns the axes.

        All that a pane draws is drawn here, and only that: what is about the
        screen (the canvas, the tools) comes after it. A figure that is saved
        is drawn by it too (core/pane_figure.py)."""
        fits_flag = self._cached_fits_flag
        header, csys_record = self._cached_fits_header or {}, self._cached_csys_record or {}
        wcs_obj = self._get_wcs_object(fits_flag, header, self._cached_csys, self._cached_summary)
        ax, im = self._draw_image_axes(
            wcs_obj, self._cached_transposed, cmap, norm, interpolation, fits_flag, header, csys_record
        )
        draw_at_screen_resolution(im)
        self.paint_composite(im)
        if limits is None:
            limits = self.composite_field()

        if limits is not None:
            ax.set_xlim(limits[0])
            ax.set_ylim(limits[1])
        # (a line drawn over the edge of the image does not widen the view)
        ax.set_autoscale_on(False)

        self._set_plot_title(ax, fits_flag, header, csys_record)

        # The colorbar's range: ZScale finds its own, from the image
        bar_min, bar_max = _drawn_range(norm, stretch, vmin, vmax)
        cb = self._add_colorbar(ax, im, stretch, bar_min, bar_max)

        self._apply_plot_customization(ax, cb)
        if self.compact_plot:
            self._make_compact(ax, cb, bar_min, bar_max)
        elif not self.plot_axes:
            self._hide_axes(ax)

        self.draw_composite_over(ax)
        self._draw_beam(ax)

        self._draw_solar_disk(ax)
        self._draw_sun_overlays(ax)

        # Draw shape, text, and arrow annotations
        from ..shape_annotations import draw_annotations

        draw_annotations(self, ax)
        for layer in self.series_layers:
            layer.draw_in(self, ax)

        # Draw contours if enabled
        if (
            hasattr(self, "show_contours_checkbox")
            and self.show_contours_checkbox.isChecked()
        ):
            self.draw_contours(ax)

        self.redraw_measurements()
        self._apply_layout_settings()
        return ax

    def _norm_for(self, *args):
        """The norm what is shown is drawn with (_make_norm's arguments)."""
        return self._make_norm(*args) if self.difference_of() is None else difference_norm(*args, self.is_ratio())

    @staticmethod
    def _make_norm(stretch, vmin, vmax, gamma, data=None):
        """Matplotlib normalization for a stretch name. ZScale and histeq
        are fitted to ``data``, the image to be drawn, when it is given."""
        return stretch_norm(stretch, vmin, vmax, gamma, data)

    def _refresh_metadata_cache(self):
        """Reload FITS header / CASA coordsys for self.imagename if it changed."""
        # Lazy load image metadata - only refresh when imagename changes
        if self._cached_imagename != self.imagename:
            # Cache miss - need to reload metadata
            self._cached_fits_flag = False
            self._cached_fits_header = None
            self._cached_csys = None
            self._cached_summary = None
            self._cached_csys_record = None

            if is_fits(self.imagename):
                from astropy.io import fits

                try:
                    self._cached_fits_flag = True
                    self._cached_fits_header = dict(header_of(fits_header(self.imagename), *self._plane_read))
                except Exception:
                    try:
                        self._cached_fits_header = dict(fits.getheader(readable_image_path(self.imagename)))
                    except Exception as e2:
                        logger.error(f"Error getting header: {e2}")
                        self.show_status_message(f"The image's header could not be read: {e2}")
                        self._cached_fits_flag = False

            # (No coordinate system loaded: CASA could not read the file, and
            # would take as long to say so again)
            if self._no_coordsys_for != self.imagename:
                try:
                    info = info_of(casa_info(self.imagename), *self._plane_read)
                    self._cached_csys = info.coordsys()
                    self._cached_summary = info.summary
                    self._cached_csys_record = info.csys_record
                except Exception as e:
                    logger.error(f"Error getting image metadata: {e}")
                    self.show_status_message(f"The image's coordinates could not be read: {e}")

            self._cached_imagename = self.imagename

    def _update_transposed_cache(self, data):
        """Cache data.T."""
        if not hasattr(self, "_cached_data_id") or self._cached_data_id != id(data):
            self._cached_transposed = data.transpose()
            self._cached_data_id = id(data)

    def _try_fast_redraw(
        self, norm, cmap, stretch, gamma, fp_vmin, fp_vmax, preserve_view
    ):
        """Update the existing image in place if the plot structure is unchanged.

        Must run before figure.clear(). Returns True if the redraw was handled.
        """
        # FAST PATH OPTIMIZATION: Update existing plot if structure hasn't changed
        # MUST BE DONE BEFORE figure.clear()
        current_state = self._get_render_state()

        can_fast_path = (
            hasattr(self, "image_plot")
            and self.image_plot is not None
            and self.figure.axes
            and preserve_view
        )

        if can_fast_path:
            if self._last_rendered_state == current_state:
                # Success! Update and Return.
                try:
                    self.image_plot.set_cmap(cmap)
                    self.image_plot.set_norm(norm)
                    norm_params = (fp_vmin, fp_vmax, stretch, gamma)

                    if hasattr(self, "colorbar") and self.colorbar:
                        self.scale_colorbar(self.colorbar, self.image_plot, stretch, fp_vmin, fp_vmax)

                    """if last_norm_params != norm_params:
                        if hasattr(self, "colorbar") and self.colorbar:
                            self.colorbar.update_normal(self.image_plot)
                            if stretch in ("power", "histeq", "sqrt", "arcsinh", "log"):
                                try:
                                    ticks = self.colorbar.ax.get_yticks()
                                    valid_ticks = [t for t in ticks if fp_vmin <= t <= fp_vmax]
                                    if len(valid_ticks) >= 2:
                                        self.colorbar.ax.set_yticks(valid_ticks)
                                except Exception:
                                    pass
                    """

                    self.redraw_measurements()

                    # Cache new params
                    self._last_norm_params = norm_params
                    self._shown_key = self.range_key()

                    self.canvas.draw()
                    return True
                except Exception as e:
                    logger.debug(f"Fast path update failed: {e}")
            else:
                # Debugging Mismatch (Optional log, keeping it minimal)
                pass
        return False

    def scale_colorbar(self, bar, mappable, stretch, vmin, vmax):
        """Give the colorbar ``bar`` the scale of ``mappable``, drawn with
        ``stretch`` from ``vmin`` to ``vmax``."""
        from ..processing.plot_style import plain_numbers, scaled_unit

        # update_normal gives the colorbar its ticks afresh, so a compare
        # pane's strip is styled again, and the power of ten found again that
        # the ticks beside an image are counted in
        bar.update_normal(mappable)
        if self.compact_plot and self.pane_colorbar:
            self._style_compact_colorbar(bar, *_drawn_range(mappable.norm, stretch, vmin, vmax))
            return
        if not self.plot_style().get("colorbar_label"):
            bar.set_label(scaled_unit(bar, self.display_unit()))
        if self.is_ratio():
            plain_numbers(bar)
        if stretch in ("power", "histeq", "sqrt", "arcsinh", "log"):
            try:
                from ..processing.plot_style import drop_outside_ticks

                drop_outside_ticks(bar, vmin, vmax)
            except Exception:
                pass

    def _view_to_keep(self, shape):
        """The limits that show, in the image of ``shape`` to be drawn now, the
        part of it that is seen: Fast load reads it in larger or smaller pixels."""
        # (where it is going, if it glides: the axes it does that on are gone)
        limits = self._view_target(self.figure.axes[0])
        drawn = self._last_rendered_state.get("shape", shape)
        if drawn == shape:
            return limits
        return [
            tuple((edge + 0.5) * now / before - 0.5 for edge in edges)
            for edges, before, now in zip(limits, drawn, shape)
        ]

    def _view_shown(self, turned=False):
        """The view of the image shown, for the one that replaces it to
        keep (sky_view's KeptView), or None without an image."""
        ax = self._nav_axes() if self.current_image_data is not None else None
        if ax is None:
            return None
        wcs = getattr(ax, "wcs", None)
        if wcs is not None and getattr(wcs, "naxis", 0) < 2:
            wcs = None
        return KeptView(
            self.current_image_data.shape[:2],
            *self._view_target(ax),
            turned,
            wcs_kind(wcs),
            wcs,
            dict(getattr(self, "current_header", None) or {}),
        )

    def _carry_marks(self, view, shape, wcs, header):
        """What is marked on the image the pane showed (``view``'s: the
        regions, the shape, text and arrow annotations, the ruler's and the
        profile's lines, all placed in pixels) goes where it lies on the
        image drawn now, of ``shape``,
        ``wcs`` and ``header``: sky_view's marks_map. Once for a view; an
        image only passed through leaves the marks for the next."""
        self._passing_image = False
        if view is None or getattr(self, "_marks_carried", None) is view:
            return
        try:
            move = marks_map(view, shape, wcs, header)
            if move is PASSING:
                self._passing_image = True
                return
            self._marks_carried = view
            move = self.marks_asked() or move
            if move is not None:
                self._move_marks(move)
        except ValueError as e:  # (an image without a time, say)
            logger.info("The regions and annotations stay at their pixels: %s", e)
        except Exception:
            logger.warning("Could not keep the regions and annotations on the sky", exc_info=True)
            self._marks_carried = view

    _marks_from = None  # the view of the image that a file just opened replaces
    marks_moved = 0  # how often: a region is the same one, in other pixels

    def _move_marks(self, move):
        """The regions, annotations, measured lines and the solar disk where
        ``move`` (a marks_map) puts them, turned and sized as the pixels
        under them are.
        One that cannot be placed stays as it is."""
        self.marks_moved += 1
        self.forget_annotation_history()
        regions = list(getattr(self, "regions", []))
        boxes = [
            ((x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1, region.angle)
            for region in regions
            for x1, y1, x2, y2 in [region.corners]
        ]
        for region, before, box in zip(regions, boxes, moved_boxes(move, boxes)):
            if box is not None:
                cx, cy, width, height, angle = with_its_pixels(before, box) if region.shape == "rect" else box
                region.corners = tuple(
                    snap(value)
                    for value in (cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2)
                )
                region.angle = angle

        shapes = list(getattr(self, "shape_annotations", []))
        boxes = []
        for shape in shapes:
            # (a size in arcsec stays: only how it lies changes)
            sized = shape.get("unit", "pixels") != "arcsec"
            width = shape["width"] if sized else 10.0
            height = shape.get("height", shape["width"]) if sized else 10.0
            turns = shape["type"] in ("ellipse", "rectangle")
            boxes.append((
                shape["center_x"],
                shape["center_y"],
                width,
                height if turns else width,
                shape.get("angle", 0.0) if turns else 0.0,
            ))
        for shape, box in zip(shapes, moved_boxes(move, boxes)):
            if box is None:
                continue
            cx, cy, width, height, angle = box
            shape["center_x"], shape["center_y"] = cx, cy
            if shape.get("unit", "pixels") != "arcsec":
                shape["width"] = width
                if "height" in shape:
                    shape["height"] = height if shape["type"] in ("ellipse", "rectangle") else width
            if shape["type"] == "square" and abs(angle) % 90 > 1e-6:
                # A square is drawn upright: turned, it is a rectangle
                shape["type"] = "rectangle"
                shape["height"] = shape["width"]
            if shape["type"] in ("ellipse", "rectangle"):
                shape["angle"] = angle

        texts = list(getattr(self, "text_annotations", []))
        disk = None
        if self.solar_disk_center is not None and not self.solar_disk_auto_compute:
            disk = dict(zip("xy", self.solar_disk_center))  # (placed by the user)
            texts.append(disk)
        lines = [(line, ("x1", "y1", "x2", "y2")) for line in getattr(self, "arrow_annotations", [])]
        lines += self.measured_points()
        points = [(text, "x", "y") for text in texts]
        points += [(line, *pair) for line, names in lines for pair in zip(names[::2], names[1::2])]
        if points:
            xs, ys = move([mark[kx] for mark, kx, _ky in points], [mark[ky] for mark, _kx, ky in points])
            for (mark, kx, ky), x, y in zip(points, xs, ys):
                if np.isfinite(x) and np.isfinite(y):
                    mark[kx], mark[ky] = float(x), float(y)
        if disk is not None:
            self.solar_disk_center = disk["x"], disk["y"]

    def _settle_marks(self, view):
        """A step through converted images ended on the file as it is (its
        conversion failed, or was cancelled): what was marked on the
        converted image before it goes where it lies on this one, and the
        regions are measured."""
        ax = self._nav_axes()
        if ax is None or view is None:
            return
        try:
            move = marks_map(
                view._replace(turned=False),
                self.current_image_data.shape[:2],
                getattr(ax, "wcs", None),
                getattr(self, "current_header", None) or {},
            )
            if callable(move):
                self._move_marks(move)
        except Exception:
            logger.warning("Could not keep the regions and annotations on the sky", exc_info=True)
        self.init_region_editor(ax)
        self.schedule_plot()

    def _get_wcs_object(self, fits_flag, header, csys, summary):
        """Build (and cache per current_wcs) a 2D astropy WCS for plotting."""
        # (the object itself: an id can come round again once it is freed)
        if getattr(self, "_cached_wcs_of", None) is not self.current_wcs:
            self._cached_wcs_obj, self._cached_wcs_of = None, self.current_wcs
            if self.current_wcs:
                try:
                    self._cached_wcs_obj = self._build_display_wcs(
                        self.current_wcs, fits_flag, header, csys, summary
                    )
                except Exception as e:
                    logger.error(f"Error creating WCS: {e}")
                    self.show_status_message(f"The image's coordinates could not be read: {e}")
        return getattr(self, "_cached_wcs_obj", None)

    def _build_display_wcs(self, csys_tool, fits_flag, header, csys, summary):
        """2D astropy WCS for an image's pixel grid, from its CASA coordsys
        ``csys_tool`` (as loaded, so including any downsampling) and its FITS
        header / full coordsys / summary. None if the projection is unsupported.
        """
        from astropy.wcs import WCS

        ref_val = csys_tool.referencevalue()["numeric"][0:2]
        ref_pix = csys_tool.referencepixel()["numeric"][0:2]
        increment = csys_tool.increment()["numeric"][0:2]
        wcs_obj = WCS(naxis=2)
        wcs_obj.wcs.crpix = [
            ref_pix[0] + 1,
            ref_pix[1] + 1,
        ]  # CASA 0-indexed -> FITS 1-indexed
        temp_flag = False
        if fits_flag:
            if (
                header["CTYPE1"] == "HPLN-TAN"
                or header["CTYPE1"] == "RA---SIN"
                or header["CTYPE1"] == "RA---TAN"
            ):
                wcs_obj.wcs.crval = [
                    ref_val[0] * 180 / np.pi,
                    ref_val[1] * 180 / np.pi,
                ]
                wcs_obj.wcs.cdelt = [
                    increment[0] * 180 / np.pi,
                    increment[1] * 180 / np.pi,
                ]
                temp_flag = True
            elif header["CTYPE1"] == "SOLAR-X":
                wcs_obj.wcs.crval = ref_val
                wcs_obj.wcs.cdelt = increment
                # The axis unit (arcsec, as a rule): a linear axis gets none
                # by itself, and other panes need it to line up with this one
                try:
                    wcs_obj.wcs.cunit = [str(u) for u in csys_tool.units()[:2]]
                except Exception:
                    pass
                temp_flag = True
        if not temp_flag:
            if "Right Ascension" in summary["axisnames"]:
                wcs_obj.wcs.crval = [
                    ref_val[0] * 180 / np.pi,
                    ref_val[1] * 180 / np.pi,
                ]
                wcs_obj.wcs.cdelt = [
                    increment[0] * 180 / np.pi,
                    increment[1] * 180 / np.pi,
                ]
            else:
                wcs_obj.wcs.crval = ref_val
                wcs_obj.wcs.cdelt = increment
        try:
            if fits_flag:
                try:
                    wcs_obj.wcs.ctype = [
                        header["CTYPE1"],
                        header["CTYPE2"],
                    ]
                except Exception as e:
                    logger.error(f"Error getting projection: {e}")
                    self.show_status_message(f"The image's projection could not be read: {e}")
                    wcs_obj = None
            elif (csys.projection()["type"] == "SIN") and (
                "Right Ascension" in summary["axisnames"]
            ):
                wcs_obj.wcs.ctype = [
                    "RA---SIN",
                    "DEC--SIN",
                ]
            elif (csys.projection()["type"] == "TAN") and (
                "Right Ascension" in summary["axisnames"]
            ):
                wcs_obj.wcs.ctype = [
                    "RA---TAN",
                    "DEC--TAN",
                ]

            else:
                projection = csys.projection()["type"]
                logger.error(f"Unsupported projection: {projection}")
                self.show_status_message(f"The projection {projection} is not supported: the axes are in pixels")
                wcs_obj = None

        except Exception as e:
            logger.error(f"Error getting projection: {e}")
            self.show_status_message(f"The image's projection could not be read: {e}")
            wcs_obj = None
        rotation = _pixel_rotation(csys_tool)
        if wcs_obj is not None and rotation is not None:
            wcs_obj.wcs.pc = rotation
        return wcs_obj

    def _draw_image_axes(
        self,
        wcs_obj,
        transposed_data,
        cmap,
        norm,
        interpolation,
        fits_flag,
        header,
        csys_record,
    ):
        """Create the axes (WCS-aware if possible), draw the image, set axis labels."""
        # Plot with or without WCS
        if wcs_obj is not None:
            try:
                wcs_obj.pixel_shape = transposed_data.shape[::-1]
                ax = self.figure.add_subplot(111, projection=wcs_obj)
                # Matplotlib's imshow directly: WCSAxes.imshow only adds
                # handling for PIL images, behind a version check that scans
                # every installed package's metadata on each call
                im = Axes.imshow(
                    ax,
                    transposed_data,
                    origin="lower",
                    cmap=cmap,
                    norm=norm,
                    interpolation=interpolation,
                )
                self.image_plot = im
                label_sky_axes(ax, self._solar_unit(fits_flag, header, csys_record))
                if (
                    hasattr(self, "show_grid_checkbox")
                    and self.show_grid_checkbox.isChecked()
                ):
                    ax.coords.grid(
                        True,
                        color=self.grid_style.get("color", "white"),
                        alpha=self.grid_style.get("alpha", 0.5),
                        linestyle=self.grid_style.get("linestyle", "--"),
                    )
                else:
                    ax.coords.grid(False)
                ax.tick_params(axis="both", which="major", labelsize=10)
            except Exception as e:
                logger.error(f"Error setting up WCS axes: {e}")
                self.show_status_message(f"Coordinates not drawn: {e}")
                clear_figure(self.figure)  # (the WCS axes may have been made)
                ax = self.figure.add_subplot(111)
                im = ax.imshow(
                    transposed_data,
                    origin="lower",
                    cmap=cmap,
                    norm=norm,
                    interpolation=interpolation,
                    aspect="equal",
                )
                self.image_plot = im
                ax.set_xlabel("Pixel X")
                ax.set_ylabel("Pixel Y")
        else:
            ax = self.figure.add_subplot(111)
            im = ax.imshow(
                transposed_data,
                origin="lower",
                cmap=cmap,
                norm=norm,
                interpolation=interpolation,
                aspect="equal",
            )
            self.image_plot = im
            ax.set_xlabel("Pixel X")
            ax.set_ylabel("Pixel Y")
        return ax, im

    @staticmethod
    def _solar_unit(fits_flag, header, csys_record):
        """The unit of the image's axes, if they are Solar X/Y in plain numbers."""
        if fits_flag:
            return str(header.get("CUNIT1") or "arcsec").lower()
        return csys_record["linear0"]["units"][0] if "linear0" in csys_record else ""

    @staticmethod
    def _title_time(time):
        """An observation time ("2023-03-10T13:25:00.3") as the title gives
        it: "2023-03-10 13:25:00.3 UTC", or as it is when it is no such time."""
        text = str(time).strip().rstrip("Z").replace("T", " ", 1)
        return f"{text} UTC" if re.match(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", text) else text

    @staticmethod
    def _full_title(title, product):
        """``title`` with the Stokes product shown."""
        return " · ".join(filter(None, [title, product_title(product)]))

    def _set_plot_title(self, ax, fits_flag, header, csys_record):
        """Title with observation time, frequency / instrument."""
        if self.current_image_data is None:
            return
        title, image_time = self._title_and_time(
            fits_flag, header, csys_record, self.shown_name(), self.planes(), self.plane, self.difference_of()
        )
        full = self._full_title(title, self.stokes_combo.currentText())
        if self.shown_composite() is not None:
            title = full = self.composite_title(full, image_time)
        self.plot_title = title
        ax.set_title("" if self.compact_plot else self._fit_title(full))
        self.show_observation_time(image_time)

    def _title_and_time(self, fits_flag, header, csys_record, name, planes, plane, compared):
        """What the plot's title says of the image called ``name``, whose
        FITS header and CASA record these are, and its observation time
        (None if it has none). It is the ``plane`` of its ``planes``, and of
        a difference ``compared`` says of what."""
        if self.current_image_data is None:
            return name or "No Image", None
        try:
            header = header if fits_flag else {}
            image_time = header_time(header)
            if not fits_flag and (when := record_time(csys_record)) is not None:
                image_time = when.isoformat(timespec="milliseconds")
            if image_time:
                image_time = re.sub(r"(:\d\d\.\d)\d+$", r"\1", image_time)  # (to a tenth of a second)
            frequency = plane_frequency(header, csys_record)
            if frequency is not None:
                frequency = planes.frequency_text(plane) or f"{frequency * 1e-6:.2f} MHz"
            words = in_words(compared) if compared is not None else Words()
            when = words.times or (self._title_time(image_time) if image_time else "")
            source = image_source(header, words.frequencies or frequency or "")
            title = " · ".join(filter(None, [when, source]))
            facts = [title or ("" if words.files else name), words.files, words.planes or planes.title(plane)]
            return " · ".join(filter(None, facts)) or "No Image", image_time
        except Exception as e:
            logger.error(f"No time and frequency for the title: {e}")
            self.show_status_message("The time and frequency of the image could not be read: the title is its name")
            return name or "No Image", None

    def _add_colorbar(self, ax, im, stretch, vmin_val, vmax_val):
        """Add the colorbar (dropping out-of-range ticks for non-linear
        stretches); a slim one, close to the image, for a compact plot. The
        picture of a composite has a key instead (make_room_for_key)."""
        wanted = self.pane_colorbar if self.compact_plot else self.plot_colorbar
        if not wanted or self.painted_composite() is not None:
            self.colorbar = None
            return None
        if self.compact_plot:
            # A strip over the image, as wide as the image: placed by a
            # locator from the box the image settles into (its aspect is
            # fixed) each time it is drawn
            cax = ax.inset_axes([0.0, 0.0, 1.0, 1.0])
            cax.set_axes_locator(_strip_above(ax, COMPACT_CB_GAP_PT, COMPACT_CB_HEIGHT_PT))
            cb = self.figure.colorbar(im, cax=cax, orientation="horizontal")
            if stretch in ("power", "histeq", "sqrt", "arcsinh", "log"):
                from ..processing.plot_style import drop_outside_ticks

                drop_outside_ticks(cb, vmin_val, vmax_val)
            self.colorbar = cb
            return cb
        from ..processing.plot_style import drop_outside_ticks, plain_numbers, strip_beside

        # Beside the image and as tall as it, whatever box its aspect gives
        # it in the window (its place in the figure is the locator's)
        cax = self.figure.add_axes([0.9, 0.1, 0.02, 0.8], label="colorbar")
        cax.set_axes_locator(strip_beside(ax, CB_GAP_PT, CB_WIDTH_PT))
        cb = self.figure.colorbar(im, cax=cax)
        if self.is_ratio():
            plain_numbers(cb)
        # For non-linear stretches, only the ticks within the range
        if stretch in ("power", "histeq", "sqrt", "arcsinh", "log"):
            drop_outside_ticks(cb, vmin_val, vmax_val)
        self.colorbar = cb
        return cb

    def _make_compact(self, ax, cb, vmin_val, vmax_val):
        """The plot as a pane of a compare page shows it: the image alone
        by default (the pane's header says what the image is, so never a
        title), its ticks and labels when the page's Axes switch is on,
        and with the Colorbar switch a strip under it marked with the
        range's ends."""
        ax.set_title("")
        if not self.pane_axes:
            self._hide_axes(ax)
        if cb is not None:
            self._style_compact_colorbar(cb, vmin_val, vmax_val)

    @staticmethod
    def _hide_axes(ax):
        """No ticks, numbers and names round the image."""
        coords = getattr(ax, "coords", None)
        if coords is not None:
            for coord in coords:
                coord.set_axislabel("")
                coord.set_ticklabel_visible(False)
                coord.set_ticks_visible(False)
        else:
            ax.set_xlabel("")
            ax.set_ylabel("")
            ax.set_xticks([])
            ax.set_yticks([])

    def _style_compact_colorbar(self, cb, vmin_val, vmax_val):
        """The strip's values over it: a few round ones within the range,
        spread along the strip (so not crowded where a stretch packs the
        values), in plain figures."""
        from matplotlib.ticker import FuncFormatter

        ax = self.image_plot.axes
        cb.set_label("")
        cb.ax.xaxis.set_ticks_position("top")
        cb.ax.xaxis.set_label_position("top")
        size_pt = max(7, self.plot_settings.get("colorbar_tick_fontsize", 10) - 2)
        ticks = self._ticks_that_fit(ax, cb, vmin_val, vmax_val, size_pt)
        cb.set_ticks(ticks)
        cb.ax.xaxis.set_major_formatter(FuncFormatter(lambda value, _pos: _plain_number(value)))
        cb.ax.tick_params(labelsize=size_pt, length=2, pad=2)
        cb.ax.minorticks_off()
        # A value at an end of the strip kept within it (a label may have been
        # at one with the range or the size before)
        low, high = min(vmin_val, vmax_val), max(vmin_val, vmax_val)
        for tick, label in zip(ticks, cb.ax.get_xticklabels()):
            place = _place_along(cb.norm, tick, low, high) if high > low else 0.0
            label.set_horizontalalignment("left" if place < 0.05 else "right" if place > 0.95 else "center")

    def _ticks_that_fit(self, ax, cb, vmin_val, vmax_val, size_pt):
        """As many of the strip's values as their labels have room for
        along the image's width, at ``size_pt``."""
        px = self.figure.dpi / 72.0
        width, height = self.figure.get_size_inches() * self.figure.dpi
        box = ax.get_position(original=True)
        shape = self.image_plot.get_array().shape if self.image_plot is not None else (1, 1)
        # The image's width once it settles into its box, keeping its aspect
        strip_px = min(box.width * width, box.height * height * shape[1] / max(shape[0], 1))
        ticks = [vmin_val]
        for most in range(COMPACT_CB_TICKS, 1, -1):
            ticks = _spread_ticks(cb.norm, vmin_val, vmax_val, most)
            widest = max(len(_plain_number(tick)) for tick in ticks) * 0.62 * size_pt * px
            if len(ticks) * (widest + 8 * px) <= strip_px:
                break
        return ticks

    def _axes_bottom_pt(self):
        """The room the tick labels and axis label under the axes take,
        in points."""
        ps = self.plot_settings
        return ps.get("axis_tick_fontsize", 10) * 1.4 + ps.get("axis_label_fontsize", 12) * 1.6 + 9

    def _labels_are_of(self):
        """What the labels typed in the plot style name, as shown now: each
        holds as long as that stays."""
        self._refresh_metadata_cache()
        frame = wcs_kind(self._get_wcs_object(
            self._cached_fits_flag, self._cached_fits_header or {}, self._cached_csys, self._cached_summary
        ))
        # (a composite is another picture than the one image it is made around)
        of = "composite" if self.shown_composite() is not None else self.difference_title()
        plane = f"plane {self.plane}" if self.plane_count > 1 else ""
        title = " ".join(filter(None, [self.source_path(), plane, of]))
        return {"title": title, "colorbar_label": self.display_unit(), "xlabel": frame, "ylabel": frame}

    def plot_style(self):
        """``plot_settings``, less the labels that would misname what is
        shown: a title typed for another image or another plane of the cube, a
        colorbar label for another unit, axis labels for the other sky frame."""
        style = dict(self.plot_settings)
        for label, now in self._labels_are_of().items():
            if self._labels_were_of.get(label, now) != now:
                style[label] = ""
        return style

    def set_plot_style(self, settings):
        """Draw the plot with ``settings``; the labels in them are of what is
        shown. Another image's own, which they do not have, are kept for it."""
        kept, were_of = self.plot_settings, dict(self._labels_were_of)
        self.plot_settings = dict(settings)
        for label, now in self._labels_are_of().items():
            if not settings[label] and were_of.get(label, now) != now:
                self.plot_settings[label] = kept[label]
            else:
                self._labels_were_of[label] = now
        self.schedule_plot("Plot style applied")

    @property
    def plot_is_dark(self):
        """Whether the plot has the colours of the dark theme."""
        return theme_manager.is_dark

    def _apply_plot_customization(self, ax, cb):
        """Apply the plot style: labels, fonts, colors, ticks, borders."""
        from ..processing.plot_style import apply_plot_settings

        def on_error(message):
            logger.error(f"{message}")
            self.show_status_message(message)

        apply_plot_settings(
            ax,
            cb,
            self.plot_style(),
            self.figure,
            dark=self.plot_is_dark,
            bunit=self.display_unit() or None,
            on_error=on_error,
        )

    def recolour(self):
        """The theme has changed: the plot in its colours, by the rules it is
        drawn by (those chosen in the plot style stay)."""
        if self.image_plot is not None and self.image_plot.axes is not None:
            ax, cb = self.image_plot.axes, self.colorbar
            self._apply_plot_customization(ax, cb)
            if self.compact_plot:
                vmin, vmax, stretch, _gamma = self._last_norm_params
                self._make_compact(ax, cb, *_drawn_range(self.image_plot.norm, stretch, vmin, vmax))
            if self.shown_composite() is not None:
                self._apply_layout_settings()  # (its key is of the theme)
            if ax.get_legend() is not None:
                colour_legend(ax.get_legend())  # (of the contours)
        else:
            self.figure.set_facecolor(matplotlib.rcParams["figure.facecolor"])
        self.canvas.draw_idle()

    def _draw_beam(self, ax):
        """Draw the restoring beam ellipse if enabled. (Those of a composite
        are among its marks: mark_composite.)"""
        if self.psf and self.show_beam_checkbox.isChecked() and self.shown_composite() is None:
            try:
                if isinstance(self.psf["major"]["value"], list):
                    major_deg = float(self.psf["major"]["value"][0]) / 3600.0
                else:
                    major_deg = float(self.psf["major"]["value"]) / 3600.0

                if isinstance(self.psf["minor"]["value"], list):
                    minor_deg = float(self.psf["minor"]["value"][0]) / 3600.0
                else:
                    minor_deg = float(self.psf["minor"]["value"]) / 3600.0

                if isinstance(self.psf["positionangle"]["value"], list):
                    pa_deg = float(self.psf["positionangle"]["value"][0])
                else:
                    pa_deg = float(self.psf["positionangle"]["value"])

                # (without coordinates a pixel counts as an arcsecond)
                steps = pixel_steps(self.current_wcs) if self.current_wcs else np.diag([-1, 1]) / 3600
                major_pix, minor_pix, pa_deg = beam_in_pixels(
                    major_deg, minor_deg, pa_deg, steps, wcs_kind(getattr(ax, "wcs", None)) == "solar"
                )

                ax.add_patch(self.beam_ellipse(ax, major_pix, minor_pix, pa_deg))
                self.beam_properties = {
                    "major_pix": major_pix,
                    "minor_pix": minor_pix,
                    "pa_deg": pa_deg,
                    "margin": 0.05,
                }
            except Exception as e:
                logger.error(f"Error drawing beam: {e}")
                self.show_status_message(f"Beam not drawn: {e}")

    def _update_beam_position(self, ax):
        # Don't draw beam if no PSF or beam properties
        if (
            not self.psf
            or not hasattr(self, "beam_properties")
            or not self.beam_properties
            or self.shown_composite() is not None
        ):
            return

        for patch in list(ax.patches):
            if (
                isinstance(patch, Ellipse)
                and not getattr(patch, "_shape_annotation", False)
                and not getattr(patch, "_solar_disk", False)
            ):
                patch.remove()

        major_pix = self.beam_properties["major_pix"]
        minor_pix = self.beam_properties["minor_pix"]
        pa_deg = self.beam_properties["pa_deg"]
        ax.add_patch(self.beam_ellipse(ax, major_pix, minor_pix, pa_deg))

    def beam_ellipse(self, ax, major_pix, minor_pix, pa_deg):
        """A beam of this size (pixels) and angle, in the lower left corner
        of the view."""
        return beam_ellipse(ax, major_pix, minor_pix, pa_deg, self.beam_style)

    # ---- A quick picture of a display range while it is dragged: the
    # image at a few hundred pixels a side (the norm is applied to every
    # pixel on each draw, and that is what takes the time), drawn over a
    # saved picture of everything else and blitted whole (never a part of
    # the canvas: at a fractional display scale that lands askew). The
    # overlays above the image are drawn again so they stay on top; the
    # colorbar waits for the full draw when the drag ends.
    PREVIEW_PIXELS = 400

    def begin_range_preview(self):
        """Start previewing: the image artist shows a reduced copy of its
        array in the same place, and the rest of the figure is saved.
        Returns False if there is no image."""
        im = self.image_plot
        if im is None or self.current_image_data is None or not self.figure.axes:
            return False
        full = im.get_array()
        extent = im.get_extent()
        step = max(1, int(np.ceil(max(full.shape[:2]) / self.PREVIEW_PIXELS)))
        if step > 1:
            self._swap_preview_array(im, full[::step, ::step], extent)
        ax = im.axes
        # The overlays drawn again above the image: not the axes' own
        # background patch, nor the WCS frame artist, which paints that
        # patch again (its grid, if on, stays under the preview)
        skip = {im, ax.patch}
        frame = getattr(getattr(ax, "coords", None), "frame", None)
        if frame is not None:
            skip.add(getattr(frame, "patch", None))
        above = [
            a
            for a in ax.get_children()
            if a not in skip
            and a.get_zorder() > im.get_zorder()
            and type(a).__name__ != "_WCSAxesArtist"
        ]
        above.sort(key=lambda a: a.get_zorder())  # (as a whole draw has them)
        try:
            # Drawn into the buffer only (not the Qt canvas's draw, which
            # would put the figure without its image on screen)
            im.set_visible(False)
            FigureCanvasAgg.draw(self.canvas)
            background = self.canvas.copy_from_bbox(self.figure.bbox)
        except Exception as e:
            logger.debug(f"Range preview without blitting: {e}")
            background = None
        finally:
            im.set_visible(True)
        self._range_preview = (full, extent, background, above)
        # The preview as it is now, so the buffer holds a whole picture
        # again before anything repaints the canvas
        self._blit_preview()
        return True

    def preview_range(self, vmin, vmax):
        """Draw the preview with this range (the stretch and gamma as set)."""
        if getattr(self, "_range_preview", None) is None:
            return
        vmin, vmax = display_range(vmin, vmax)
        # (histeq equalizes on the whole image, as the full draw will)
        full = self._range_preview[0]
        norm = self._norm_for(self.stretch_combo.currentText(), vmin, vmax, self._current_gamma(), full)
        self.image_plot.set_norm(norm)
        self._blit_preview()

    def _blit_preview(self):
        """The saved picture, the image and the overlays above it, on screen."""
        _full, _extent, background, above = self._range_preview
        if background is None:
            self.canvas.draw()
            return
        im = self.image_plot
        try:
            self.canvas.restore_region(background)
            ax = im.axes
            ax.draw_artist(im)
            for artist in above:
                ax.draw_artist(artist)
            self.canvas.blit(self.figure.bbox)
        except Exception as e:
            logger.debug(f"Range preview blit failed, drawing whole: {e}")
            self.canvas.draw()

    def end_range_preview(self):
        """The full image again (the caller draws it with the final range)."""
        preview = getattr(self, "_range_preview", None)
        if preview is None:
            return
        self._range_preview = None
        full, extent, _background, _above = preview
        self._swap_preview_array(self.image_plot, full, extent)

    @staticmethod
    def _swap_preview_array(im, array, extent):
        """Give ``im`` ``array`` over the same ``extent``: the view is not
        reset to the whole image (which setting an extent does when the
        axes autoscale)."""
        ax = im.axes
        was = ax.get_autoscale_on()
        ax.set_autoscale_on(False)
        try:
            im.set_data(array)
            im.set_extent(extent)
        finally:
            ax.set_autoscale_on(was)

    def _sync_levels(self, data, vmin_val, vmax_val):
        """The inspector's histogram shows this image and range."""
        levels = getattr(self, "levels", None)
        if levels is None:
            return
        # Known by a weak reference, not id(): a new array often gets a
        # freed one's id, and the histogram stayed the last image's
        known = getattr(self, "_levels_data_ref", None)
        if known is None or known() is not data:
            self._levels_data_ref = weakref.ref(data)
            levels.set_data(data, vmin_val, vmax_val)
        else:
            levels.set_range(vmin_val, vmax_val)

    def plot_margins(self):
        """The margins of the figure: the user's (the plot style's), or
        those made for the fonts and the size of the canvas."""
        pads = self._margins_for_fonts()
        if not self.plot_settings.get("use_tight_layout", True) and not self.compact_plot:
            # (the colorbar stands to the right of the image: it keeps its room)
            room = pads["pad_right"]
            pads = {key: self.plot_settings[key] for key in pads}
            pads["pad_right"] = min(pads["pad_right"], room)
        return pads

    def _apply_layout_settings(self):
        """Set the figure's margins, again whenever the canvas is resized."""
        margins = {key[len("pad_"):]: pad for key, pad in self.plot_margins().items()}
        if self.shown_composite() is not None:
            margins = self.make_room_for_key(margins)
        self.figure.subplots_adjust(**margins)
        self.mark_composite()

    def _fit_title(self, title):
        """``title`` on two lines (the time, then the rest) when the canvas
        is too narrow for it on one: Matplotlib centres a title over the
        axes and would cut a long one off at both sides."""
        width = self.figure.get_size_inches()[0] * self.figure.dpi
        size = self.plot_settings.get("title_fontsize", 12) * self.figure.dpi / 72.0
        if " · " in title and len(title) * size * 0.62 > width * 0.7:
            return title.replace(" · ", "\n", 1)
        return title

    def _margins_for_fonts(self):
        """Subplot margins (fractions of the figure) leaving room for the
        title above, the tick labels and axis label left and below, and the
        colorbar's tick labels and label on the right, at the current font
        sizes and canvas size."""
        ps = self.plot_settings
        width, height = self.figure.get_size_inches() * self.figure.dpi
        px = self.figure.dpi / 72.0  # pixels per point
        edge = self.figure.dpi / 100.0  # pixels per one of a screen that is not scaled
        if self.compact_plot:
            # No title; the tick labels and axis labels only when the axes
            # are shown; over the image the colorbar strip and its values
            # when it is shown
            tick = ps.get("axis_tick_fontsize", 10)
            label = ps.get("axis_label_fontsize", 12)
            left_px = (tick * 0.65 * 8 + label * 2.0) * px + 12 * edge if self.pane_axes else 6 * edge
            bottom_px = self._axes_bottom_pt() * px + 3 * edge if self.pane_axes else 6 * edge
            top_px = 6 * edge
            if self.pane_colorbar:
                cb_tick = max(7, ps.get("colorbar_tick_fontsize", 10) - 2)
                top_px += (COMPACT_CB_GAP_PT + COMPACT_CB_HEIGHT_PT + 2 + cb_tick * 1.4) * px + 2 * edge
            return {
                "pad_left": min(0.35, left_px / max(width, 1)),
                "pad_right": max(0.6, 1 - 8 * edge / max(width, 1)),
                "pad_top": max(0.6, 1 - top_px / max(height, 1)),
                "pad_bottom": min(0.4, bottom_px / max(height, 1)),
            }
        tick = ps.get("axis_tick_fontsize", 10)
        label = ps.get("axis_label_fontsize", 12)
        title = ps.get("title_fontsize", 12)
        cb_tick = ps.get("colorbar_tick_fontsize", 10)
        cb_label = ps.get("colorbar_label_fontsize", 10)
        axes = self.figure.axes[0] if self.figure.axes else None
        title_lines = axes.get_title().count("\n") + 1 if axes is not None else 1
        top_px = title * 1.5 * title_lines * px + 10 * edge
        bottom_px = (tick * 1.4 + label * 1.6) * px + 12 * edge
        left_px = (tick * 0.65 * 8 + label * 2.0) * px + 12 * edge
        right_px = (CB_GAP_PT + CB_WIDTH_PT + cb_tick * 0.62 * 6 + cb_label * 1.8 + 6) * px + 8 * edge
        return {
            "pad_left": min(0.35, left_px / max(width, 1)),
            "pad_right": max(0.6, 1 - right_px / max(width, 1)),
            "pad_top": max(0.7, 1 - top_px / max(height, 1)),
            "pad_bottom": min(0.3, bottom_px / max(height, 1)),
        }

    def relayout_for_size(self):
        """Margins again for a canvas of a new size (the resize hook), the
        title on as many lines as it needs there, and as many values over a
        compact plot as there is room for."""
        if getattr(self, "_plot_after_room", False) and self.canvas.width() and self.canvas.height():
            self._plot_after_room = False
            self.schedule_plot(getattr(self, "_plot_done", None))
        if self.current_image_data is not None and self.figure.axes:
            title = self.figure.axes[0].title
            if not self.plot_style()["title"]:  # (one that was typed is as it was typed)
                title.set_text(self._fit_title(title.get_text().replace("\n", " · ", 1)))
            self._apply_layout_settings()
            bar = getattr(self, "colorbar", None)
            if bar is not None and bar.orientation == "horizontal":  # (the strip over a compact plot)
                vmin, vmax, stretch, _gamma = self._last_norm_params
                self._style_compact_colorbar(bar, *_drawn_range(self.image_plot.norm, stretch, vmin, vmax))
