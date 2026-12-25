"""
Contour overlays: settings, loading contour data, drawing.

A tab draws up to ten contour layers, each from the current image or
another file with its own Stokes, levels and style, plus a legend.

Contours from another image are traced on that image's own pixel grid and
the lines are mapped onto the base image through both images' WCS.

Reading or converting a contour image takes seconds, so it runs in another
process and can be cancelled: opening or stepping to an image loads its layers
before the draw, see :meth:`ContoursMixin.prepare_contours`. A layer that a draw
still finds without data is loaded there, as a draw cannot wait in an event loop
(a queued redraw would run in the middle of it).
"""

import logging
import os

import numpy as np

from ..dialogs.form import readable_number, settings_applied
from ..processing.casa_tasks import (
    HPC_MODULE,
    CasaTask,
    CasaTaskError,
    read_contour_stokes,
)
from ..processing.fits_io import is_fits
from ..processing.contour_mapping import (
    PixelToPixel,
    check_mapping,
    contour_artists,
    pixel_mapping,
    same_pixel_grid,
    transformable_wcs,
    view_kept,
)
from ..processing.contour_layers import (
    box_rms,
    contour_layer_name,
    contour_levels,
    forget_loaded,
    legend_handles,
    merge_contour_layers,
)
from ..processing.image_data import default_rms_box, downsample_factor, read_image
from ..processing.image_meta import casa_info, coordsys_from_record, fits_header, sky_shape
from ..processing.stokes import get_available_stokes, missing_planes
from ..ui.background import Cancelled, run_in_background
from ..ui.busy import busy
from .exports import wait_for_task

logger = logging.getLogger(__name__)


def _gone(path):
    return f"{os.path.basename(path.rstrip('/'))} is not there any more"


class ContoursMixin:
    """Contour settings dialog, contour data loading and drawing.

    A tab draws up to ``MAX_CONTOUR_LAYERS`` contour layers
    (``contour_layers``, see :func:`new_contour_layer`), with options shared
    by all of them in ``contour_options``.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_build_display_wcs``, ``_cached_csys``, ``_cached_fits_flag``,
    ``_cached_fits_header``, ``_cached_summary``, ``_cached_wcs_obj``,
    ``contour_layers``, ``_contour_conversions``, ``contour_options``,
    ``current_image_data``, ``current_rms_box``,
    ``_get_coordinate_system_from_image``, ``imagename``,
    ``_load_target_size``, ``on_checkbox_changed``, ``_overlay_rows``,
    ``settings_window``, ``settings_windows``, ``show_contours_checkbox``,
    ``show_status_message``, ``_temp_file_id``, ``window``
    """

    _contours_drawing = False  # draw_contours is running
    _contours_loading = False  # layers are being loaded, waiting in an event loop
    _contour_notes = ()  # what to say of the contours as they are drawn

    def contour_note(self):
        """Which contours are not on the image, or not where they belong,
        and why: for whoever has the last word after a drawing. "" if all is
        well."""
        return " · ".join(self._contour_notes) if self.show_contours_checkbox.isChecked() else ""

    def _not_drawn(self, layer, why):
        """``layer`` is not drawn; returns the signs it was drawn in: none."""
        self._note_contours(f"Contours of {contour_layer_name(layer)} not drawn: {why}")
        return []

    def _note_contours(self, message):
        logger.warning(message)
        self._contour_notes = [*self._contour_notes, message]

    def invalidate_contours(self):
        """Forget all layers' loaded contour data (e.g. the base image changed),
        so they are loaded again when next drawn."""
        for layer in self.contour_layers:
            forget_loaded(layer)

    def prepare_contours(self):
        """Load the enabled layers that have no data, off the GUI thread, so
        that the draw after this has only to draw. False if the user
        cancelled: those layers still have no data."""
        if self._contours_loading or self._contours_drawing:
            return True
        layers = [
            layer
            for layer in self.contour_layers
            if layer.get("enabled", True) and layer.get("contour_data") is None
        ]
        self._contours_loading = True
        try:
            for index, layer in enumerate(layers, start=1):
                step = f" ({index} of {len(layers)})" if len(layers) > 1 else ""
                self._load_contour_layer(layer, step)
        except Cancelled:
            return False
        finally:
            self._contours_loading = False
        return True

    def _contours_cancelled(self):
        """The user cancelled loading: the switch goes off, or the next draw
        would load the layers all over again."""
        box = self.show_contours_checkbox
        box.blockSignals(True)
        box.setChecked(False)
        box.blockSignals(False)
        for row in self._overlay_rows:
            row.refresh()
        self.show_status_message("Contours cancelled")

    def on_contours_switched(self, state):
        """The Contours switch: what it needs is loaded before it is drawn."""
        if state and self.current_image_data is not None and not self.prepare_contours():
            self._contours_cancelled()
            return
        self.on_checkbox_changed()

    def _contour_job(self, label, fn, *args, **kwargs):
        """``fn(*args, **kwargs)`` in the worker process; while drawing, here,
        ``label`` saying what the wait is."""
        if self._contours_drawing:
            with busy(label, self):
                return fn(*args, **kwargs)
        return run_in_background(self, label, fn, *args, **kwargs)

    def _convert_contour_image(self, label, task, source, target):
        """The function ``task`` of coordinates.helioprojective converts
        ``source`` to ``target``, in a process of its own. Whether it did;
        the process is only waited for, under ``label`` while drawing."""
        kwargs = dict(
            input_fits_file=os.path.abspath(source),
            output_fits_file=os.path.abspath(target),
            overwrite=True,
        )
        job = CasaTask(task, None, kwargs, HPC_MODULE)
        try:
            if self._contours_drawing:
                with busy(label, self):
                    return job.run()
            return wait_for_task(self, label, job)
        except CasaTaskError as e:
            logger.error(f"Could not convert the contour image: {e}")
            return False

    def show_contour_settings(self):
        """The contour settings, beside the image."""
        from ..dialogs import ContourSettingsDialog

        self.settings_window(
            "contours",
            lambda: ContourSettingsDialog(
                self, self.contour_layers, self.contour_options, apply=self._apply_contour_settings
            ),
        )

    def _apply_contour_settings(self):
        """Take the contour settings and draw them. A layer whose source
        changed is read first; if the user cancels, all is as it was."""
        dialog = self.settings_windows["contours"]
        before = self.contour_layers, self.contour_options
        self.contour_layers = merge_contour_layers(self.contour_layers, dialog.get_layers())
        self.contour_options = dialog.get_options()
        if self.show_contours_checkbox.isChecked():
            if not self.prepare_contours():
                self.contour_layers, self.contour_options = before
                self.show_status_message("Cancelled")
                return
            self.on_visualization_changed(reload_data=False)
        self.show_status_message(
            self.contour_note() or settings_applied("Contours", "Contour settings", self.show_contours_checkbox)
        )

    def load_contour_data(self, layer=None):
        """Load the contour data of ``layer``, or of every enabled layer."""
        if self._contours_loading:
            return
        layers = [layer] if layer is not None else [
            each for each in self.contour_layers if each.get("enabled", True)
        ]
        self._contours_loading = True
        try:
            for each in layers:
                self._load_contour_layer(each)
        except Cancelled:
            self._contours_cancelled()
        finally:
            self._contours_loading = False

    def _load_contour_layer(self, layer, step=""):
        """Read the plane ``layer`` draws; ``step`` follows its name in what
        the wait says. Where there is none, its ``why_not`` says why. Raises
        Cancelled if the user cancels."""
        forget_loaded(layer)
        try:
            path = self.imagename if layer["source"] == "same" else layer["external_image"]
            if not path:
                raise ValueError("no image is chosen for it")
            if not os.path.exists(path):
                raise ValueError(_gone(path))
            available = get_available_stokes(path)
            if missing_planes(layer["stokes"], available):
                raise ValueError(f"its image has only Stokes {', '.join(available)}")
            label = f"Reading contours of {contour_layer_name(layer)}{step}…"
            plane = layer["stokes"], layer.get("threshold", 5.0)
            if layer["source"] == "same" and self.current_wcs is None:
                # (without sky coordinates: read as the image itself was)
                box = self._layer_rms_box(layer, path)
                read = self._contour_job(label, read_image, path, *plane, box, 0, None, self.sun_limit())
                layer.update(contour_data=read.pix, loaded_path=path)
                return
            if layer["source"] != "same":
                path = self._resolve_contour_image(path, step)
            data, csys = self._load_contour_stokes(
                label, path, *plane, self._layer_rms_box(layer, path), self._load_target_size()
            )
            layer.update(contour_data=data, contour_wcs=csys, loaded_path=path)
        except Cancelled:
            raise
        except Exception as e:
            layer["why_not"] = str(e) or type(e).__name__

    def _layer_rms_box(self, layer, path):
        """The box the noise of ``layer`` is measured in, in the pixels read
        of its file ``path`` (in Fast load every n-th): the image's RMS box for the
        contours of the image itself, for those of another image the box that
        one would open with; unless the layer has a box of its own (in the
        pixels of the image shown, or of that other image)."""
        own = None if layer.get("use_default_rms_region", True) else layer["rms_box"]
        if layer["source"] == "same":
            return tuple(own or self.current_rms_box)
        size = sky_shape(path)
        factor = downsample_factor(size, self._load_target_size())
        if own:
            return tuple(round(v / factor) for v in own)
        return tuple(default_rms_box([-(-n // factor) for n in size]))

    def _resolve_contour_image(self, external_image, step=""):
        """Path of the contour image to load, converting its coordinate system
        (RA/Dec <-> helioprojective) to match the base image if needed.

        Conversions are kept per source file (all Stokes are converted at
        once), so layers from the same file share one.
        """
        # Detect coordinate systems of base image and contour image
        base_csys_type = self._get_coordinate_system_from_image(self.imagename)
        contour_csys_type = self._get_coordinate_system_from_image(external_image)
        if (
            base_csys_type == "unknown"
            or contour_csys_type == "unknown"
            or base_csys_type == contour_csys_type
        ):
            return external_image

        cached = self._contour_conversions.get(external_image)
        if cached and os.path.exists(cached):
            if self._get_coordinate_system_from_image(cached) == base_csys_type:
                return cached
            # Converted for a base image in another coordinate system
            try:
                os.remove(cached)
            except Exception:
                pass
        self._contour_conversions.pop(external_image, None)

        # Create temp file for coordinate-transformed contour
        import hashlib
        import tempfile

        source_id = hashlib.sha1(os.path.abspath(external_image).encode()).hexdigest()[:8]
        transformed_path = os.path.join(
            tempfile.gettempdir(),
            f"sv_contour_transformed_{self._temp_file_id}_{source_id}.fits",
        )

        name = os.path.basename(external_image.rstrip("/"))
        transform_success = False
        try:
            if base_csys_type == "hpc" and contour_csys_type == "radec":
                # Convert RA/Dec contour to HPC (all Stokes for full flexibility)
                transform_success = self._convert_contour_image(
                    f"Reprojecting {name} to helioprojective coordinates{step}…",
                    "convert_and_save_hpc_all_stokes",
                    external_image,
                    transformed_path,
                )
            elif base_csys_type == "radec" and contour_csys_type == "hpc":
                # Convert HPC contour to RA/Dec
                transform_success = self._convert_contour_image(
                    f"Reprojecting {name} to RA/Dec{step}…",
                    "convert_hpc_to_radec",
                    external_image,
                    transformed_path,
                )
        except Cancelled:
            if os.path.exists(transformed_path):
                os.remove(transformed_path)  # what the stopped job had written
            raise

        if transform_success and os.path.exists(transformed_path):
            self._contour_conversions[external_image] = transformed_path
            return transformed_path
        # (its contours are mapped onto the image as they are drawn, or that
        # says why they cannot be)
        logger.warning(f"{external_image} could not be reprojected for its contours")
        return external_image

    def remove_contour_conversions(self):
        """Delete the temporary converted contour images."""
        for path in self._contour_conversions.values():
            try:
                if os.path.exists(path):
                    os.remove(path)
            except Exception:
                pass
        self._contour_conversions.clear()

    def _load_contour_stokes(
        self, label, image_path, stokes, threshold, rms_box, target_size
    ):
        """Contour data for a Stokes product (I/Q/U/V, X/I, L, Lfrac, PANG):
        returns (data, the image's coordsys)."""
        pix, record = self._contour_job(
            label,
            read_contour_stokes,
            image_path,
            stokes,
            threshold,
            rms_box,
            target_size,
            self.sun_limit(),  # (the tab's: the layers have none of their own)
        )
        return pix, coordsys_from_record(record)

    def draw_contours(self, ax):
        """Draw every enabled contour layer, and their legend."""
        options = self.contour_options
        layers = [layer for layer in self.contour_layers if layer.get("enabled", True)]

        handles = []
        self._contour_notes = []
        self._contours_drawing = True
        try:
            with busy("Drawing contours…", self) as task:
                for index, layer in enumerate(layers):
                    task.update(label=f"Drawing contours of {contour_layer_name(layer)}…")
                    if len(layers) > 1:
                        task.update(done=index, total=len(layers))
                    step = f" ({index + 1} of {len(layers)})" if len(layers) > 1 else ""
                    drawn = self._draw_contour_layer(ax, layer, step)
                    if not options.get("legend_show_negative", False):
                        drawn = [sign for sign in drawn if sign == "pos"]
                    handles.extend(legend_handles(layer, drawn))
        finally:
            self._contours_drawing = False

        if handles and options.get("show_legend", True):
            legend = ax.legend(
                handles=handles,
                loc=options.get("legend_loc", "upper right"),
                fontsize=options.get("legend_fontsize", 8),
                framealpha=0.6,
            )
            legend.set_zorder(10)
            legend._own_contour = all(layer["source"] == "same" for layer in layers)
        if self._contour_notes:
            self.show_status_message(self.contour_note())

    def _draw_contour_layer(self, ax, layer, step=""):
        """Draw one layer; returns the signs ("pos"/"neg") it drew. ``step``
        follows its name if it has to be loaded first."""
        if layer.get("contour_data") is None:
            if self._contours_loading:
                return []  # (a redraw in the wait: the draw after it has them)
            # (one that failed before would only fail again, blocking the window)
            if not layer.get("why_not"):
                self._load_contour_layer(layer, step)
        if layer.get("contour_data") is None:
            return self._not_drawn(layer, layer.get("why_not"))

        # OPTIMIZATION: Fast path for same-image contours
        # When contour source is the current image, skip expensive metadata loading
        # since the data is already aligned
        is_same_image = layer["source"] == "same"
        # (its header is read again to place it)
        if not is_same_image and not os.path.exists(layer["loaded_path"]):
            return self._not_drawn(layer, _gone(layer["external_image"]))

        try:
            fits_flag, header, csys, summary = self._contour_source_metadata(layer, is_same_image)
            image_wcs_obj = getattr(self, "_cached_wcs_obj", None)

            contour_data = layer["contour_data"]
            if not np.isfinite(contour_data).any():
                # (a ratio or an angle with nothing above its threshold)
                return self._not_drawn(layer, "it has no pixel above its threshold")
            abs_max = np.nanmax(np.abs(contour_data))

            rms = None
            if layer["level_type"] == "sigma":
                rms = box_rms(contour_data, self._layer_rms_box(layer, layer["loaded_path"]))
            pos_levels, neg_levels = contour_levels(layer, contour_data, abs_max, rms)
            low, high = np.nanmin(contour_data), np.nanmax(contour_data)
            if not [level for level in pos_levels + neg_levels if low < level < high]:
                return self._not_drawn(
                    layer, f"none of its levels is among its values, {readable_number(low)} to {readable_number(high)}"
                )

            transform = None
            if not is_same_image and image_wcs_obj is not None:
                transform = self._contour_transform(
                    layer, contour_data, fits_flag, header, csys, summary, image_wcs_obj
                )
            elif not is_same_image:
                self._note_contours(
                    f"Contours of {contour_layer_name(layer)} are drawn pixel on pixel: "
                    "the image shown has no sky coordinates to place them by"
                )
            if transform is None:
                return self._draw_aligned_contours(ax, layer, contour_data, pos_levels, neg_levels)
            return self._draw_transformed_contours(
                ax, layer, contour_data, transform, pos_levels, neg_levels
            )
        except Exception as e:
            logger.exception(f"Error drawing contours ({contour_layer_name(layer)}): {e}")
            return self._not_drawn(layer, e)

    def _draw_aligned_contours(self, ax, layer, contour_data, pos_levels, neg_levels):
        """Draw contours whose pixel grid is the base image's.

        Returns the signs ("pos"/"neg") that were drawn."""
        contour_data = self._downsample_contour_for_display(contour_data)
        display_contour_data = contour_data.transpose()
        # Pixel centres in base-image pixels (the image's pixel i is centred on i)
        ds_factor = self._contour_ds_factor
        rows = np.arange(display_contour_data.shape[0]) * ds_factor
        cols = np.arange(display_contour_data.shape[1]) * ds_factor
        args = (cols, rows, display_contour_data)
        drawn = []
        for levels, sign, label in (
            (pos_levels, "pos", "positive"),
            (neg_levels, "neg", "negative"),
        ):
            if self._draw_contour_set(ax, layer, args, {}, levels, sign, label):
                drawn.append(sign)
        return drawn

    def _draw_transformed_contours(
        self, ax, layer, contour_data, transform, pos_levels, neg_levels
    ):
        """Trace contours on the contour image's own pixel grid and map the
        lines onto the base image with ``transform``.

        Returns the signs ("pos"/"neg") that were drawn."""
        display_contour_data = contour_data.transpose()
        step = 1
        if self.contour_options.get("downsample", True):
            step = max(1, int(np.ceil(max(display_contour_data.shape) / 2048.0)))
        rows = np.arange(0, display_contour_data.shape[0], step)
        cols = np.arange(0, display_contour_data.shape[1], step)
        args = (cols, rows, display_contour_data[::step, ::step])
        kwargs = {"transform": transform + ax.transData}

        clip = None
        if not self.contour_options.get("show_full_extent", True):
            # Only within the base image extended by 25% on each side. A clip
            # box, so the usual clipping to the axes still applies too
            from matplotlib.transforms import Bbox, TransformedBbox

            width, height = self.current_image_data.shape
            clip = TransformedBbox(
                Bbox(
                    [
                        [-0.25 * width - 0.5, -0.25 * height - 0.5],
                        [1.25 * width - 0.5, 1.25 * height - 0.5],
                    ]
                ),
                ax.transData,
            )

        vertices = []
        drawn = []
        for levels, sign, label in (
            (pos_levels, "pos", "positive"),
            (neg_levels, "neg", "negative"),
        ):
            cs = self._draw_contour_set(ax, layer, args, kwargs, levels, sign, label)
            if cs is not None:
                drawn.append(sign)
                for artist in contour_artists(cs):
                    if clip is not None:
                        artist.set_clip_box(clip)
                    vertices.extend(p.vertices for p in artist.get_paths())

        vertices = np.concatenate(vertices) if vertices else np.empty((0, 2))
        width, height = self.current_image_data.shape
        inside = (
            np.isfinite(vertices).all(axis=1)
            & (vertices[:, 0] >= -0.5)
            & (vertices[:, 0] <= width - 0.5)
            & (vertices[:, 1] >= -0.5)
            & (vertices[:, 1] <= height - 0.5)
        )
        if len(vertices) and not inside.any():
            return self._not_drawn(
                layer, "none falls on this image. Are the two of the same part of the sky, at about the same time?"
            )
        return drawn

    def _draw_contour_set(self, ax, layer, args, kwargs, levels, sign, label):
        """Draw one set of contour levels; sign is "pos" or "neg".

        ``args``/``kwargs`` give the data (and coordinates/transform) for
        ``ax.contour``. Returns the ContourSet, or None.
        """
        if not levels or len(levels) == 0:
            return None
        style = dict(
            levels=levels,
            colors=layer.get(f"{sign}_color", "white"),
            linewidths=layer.get(f"{sign}_linewidth", 1.0),
            linestyles=layer.get(f"{sign}_linestyle", "-" if sign == "pos" else "--"),
        )
        try:
            # Contours never change which part of the image is shown (and the
            # view must be right at once: status messages let queued redraws
            # run in the middle of drawing)
            with view_kept(ax):
                cs = ax.contour(*args, **kwargs, **style)

            # Add contour labels if enabled
            labels = ax.clabel(cs, inline=True, fontsize=8, fmt="%.2g") if layer.get("show_labels", False) else []
            if layer["source"] == "same":
                for artist in (*contour_artists(cs), *labels):
                    artist._own_contour = True  # (of this image: core/curtain.py)
            return cs

        except Exception as e:
            logger.error(f"Error drawing {label} contours: {e}, levels: {levels}")
            self._note_contours(f"The {label} contours of {contour_layer_name(layer)} not drawn: {e}")
            return None

    def _contour_source_metadata(self, layer, is_same_image):
        """FITS header / CASA coordsys of the layer's contour source image:
        (fits_flag, header, csys, summary)."""
        fits_flag = False
        header = None
        csys = None
        summary = None

        if is_same_image:
            # Use cached metadata from plot_image - no need to reload
            fits_flag = self._cached_fits_flag
            header = self._cached_fits_header or {}
            csys = self._cached_csys
            summary = self._cached_summary
        else:
            # External image - need to load metadata
            # (the coordinate-transformed copy if one was loaded)
            contour_imagename = layer.get("loaded_path") or layer["external_image"]

            if is_fits(contour_imagename):
                fits_flag = True
                try:
                    header = dict(fits_header(contour_imagename))
                except Exception as e:
                    logger.error(f"Error getting contour FITS header: {e}")
                    header = {}

            info = casa_info(contour_imagename)
            csys = info.coordsys()
            summary = info.summary
        return fits_flag, header, csys, summary

    def _contour_transform(
        self, layer, contour_data, fits_flag, header, csys, summary, image_wcs_obj
    ):
        """Mapping from contour-image pixels to base-image pixels.

        None if the two share a pixel grid (contours can be drawn as they are),
        else a matplotlib Transform. Raises ValueError if the contour image's
        coordinates can't be mapped onto the base image.
        """
        try:
            contour_wcs = self._build_display_wcs(
                layer["contour_wcs"], fits_flag, header, csys, summary
            )
        except Exception as e:
            contour_wcs = None
            logger.error(f"Could not read the contour image's coordinates: {e}")
        if contour_wcs is None:
            raise ValueError("the coordinates of its image could not be read")

        if same_pixel_grid(contour_wcs, image_wcs_obj) and (
            contour_data.shape == self.current_image_data.shape
        ):
            return None

        base_header = getattr(self, "_cached_fits_header", None)
        mapping = pixel_mapping(
            transformable_wcs(contour_wcs, header),
            transformable_wcs(image_wcs_obj, base_header),
        )
        try:
            check_mapping(mapping, contour_data.shape)
        except Exception as e:
            # Without observation time and observer for both images: treat the
            # two coordinate frames as the same
            mapping = pixel_mapping(
                transformable_wcs(contour_wcs, None),
                transformable_wcs(image_wcs_obj, None),
            )
            try:
                check_mapping(mapping, contour_data.shape)
            except Exception as e2:
                raise ValueError(f"their coordinates cannot be mapped onto the image ({e2})") from e2
            # Drawn, but not where they would be with both observers known
            logger.warning(f"Contours mapped without observer information: {e}")
            self._note_contours(
                f"Contours of {contour_layer_name(layer)} placed without the "
                "observation times and observer positions, which could not be "
                "used: they may be offset"
            )
        return PixelToPixel(mapping)

    def _downsample_contour_for_display(self, contour_data):
        """Downsample large contour data that is aligned with the base image."""
        # Handle manual downsampling for "Same Image" or aligned images
        # This ensures large images are still downsampled for performance
        self._contour_ds_factor = 1  # Default
        if self.contour_options.get("downsample", True):
            max_dim = max(contour_data.shape)
            if max_dim > 2048:
                factor = int(np.ceil(max_dim / 2048.0))
                logger.info(
                    f"Downsampling aligned contour by {factor}x (original size: {contour_data.shape})"
                )
                # Simple slicing is sufficient for aligned data
                contour_data = contour_data[::factor, ::factor]
                self._contour_ds_factor = factor
        return contour_data
