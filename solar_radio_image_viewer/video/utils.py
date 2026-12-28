"""
The contour layers of video frames.
"""

import logging
import os
from collections import OrderedDict

import numpy as np
from astropy.wcs import WCS

from ..processing.image_meta import file_signature, observation_time
from ..processing.planes import image_planes, plane_path
from ..processing.stokes import uses_rms
from ..utils.reasons import why_failed
from .coordinates import FrameError, coordinate_type
from .frame_data import image_header, load_frame_data

logger = logging.getLogger(__name__)


def _image_wcs(header):
    """The sky coordinates of an image's pixels, or None."""
    try:
        return WCS(header, naxis=2)
    except Exception:
        return None


class FrameContours:
    """Draws the contour layers of video frames.

    Layers are those of the main viewer (see processing.contour_layers),
    with one more kind of source for videos: ``"series"``, whose file for
    each frame is in ``layer["frame_files"]``. A ``"same"`` layer contours
    the frame's own image, an ``"external"`` one a fixed file. The last few
    contour images read are kept, so a fixed one is read once.
    """

    KEPT = 6

    def __init__(self):
        self._images = OrderedDict()  # how it was read -> (data, header), or why not

    def draw(
        self,
        ax,
        options,
        frame_idx,
        image_path,
        image_header,
        image_data,
        region_origin=(0, 0),
        report=None,
    ):
        """Draw the layers of the video's ``options`` for frame ``frame_idx``
        on ``ax``, which shows ``image_path``: ``image_data`` is its full
        image as read, before any region is cut out (``region_origin`` is the
        region's lower left corner). ``report(message)`` hears of layers that
        could not be drawn.
        """
        from ..processing.contour_layers import contour_layer_name, contour_legend, legend_handles

        legend_options = options.get("contour_options") or {}
        scales = options.get("contour_level_scales") or {}
        handles = []
        for layer in options.get("contour_layers") or []:
            if not layer.get("enabled", True) or not layer_file(layer, frame_idx, image_path):
                continue

            name = contour_layer_name(layer, "Image")

            def problem(reason, name=name):
                message = f"Contours {name} not drawn: {reason}"
                logger.warning(f"Frame {frame_idx + 1}: {message}")
                if report:
                    report(message)

            try:
                data, header = self.layer_data(
                    layer, frame_idx, image_path, image_header, image_data, options
                )
            except FrameError as e:
                problem(f"the image {e}")
                continue
            if not np.isfinite(data).any():
                problem(
                    "no pixel is above the threshold"
                    if uses_rms(layer.get("stokes", "I"))
                    else "the image is blank"
                )
                continue
            file = layer_file(layer, frame_idx, image_path)
            images = (header, file), (image_header, image_path)
            drawn = self._draw_layer(
                ax, layer, data, images, image_data.shape, region_origin, problem, scales.get(layer.get("id"))
            )
            if not legend_options.get("legend_show_negative", False):
                drawn = [sign for sign in drawn if sign == "pos"]
            if layer.get("source") == "series":  # (each frame has a file of its own)
                layer = dict(layer, source="external", external_image=file)
            handles.extend(legend_handles(layer, drawn, image_name="Image"))

        if handles and legend_options.get("show_legend", True):
            contour_legend(ax, handles, legend_options, observation_time(image_header, image_path, plain_date=True))

    def layer_data(self, layer, frame_idx, image_path, header, image_data, options):
        """(data, header) of what ``layer`` contours on frame ``frame_idx``,
        whose image ``image_path`` was read as ``image_data`` and ``header``
        with the video's ``options``: of another image in its own coordinates,
        rows = y. (None, None) if the layer has no image there; raises
        FrameError if it can't be read."""
        path = layer_file(layer, frame_idx, image_path)
        if not path:
            return None, None
        stokes = layer.get("stokes", "I")
        same = path == image_path
        if same and stokes == options.get("stokes", "I") and not uses_rms(stokes):
            return image_data, header

        # Read as the main window reads it, with the layer's own threshold
        # and noise box
        asked = {
            "stokes": stokes,
            "threshold": layer.get("threshold", 5.0),
            "coordinate_cache": options.get("coordinate_cache"),
        }
        if "sun_radius" in options:
            asked["sun_radius"] = options["sun_radius"]
        if same:
            asked.update(coordinates=options.get("coordinates"), unit=options.get("unit"))
            shape = image_data.shape
        else:
            if layer.get("source") == "external" and layer.get("plane"):
                path = plane_path(path, layer["plane"], image_planes(path).kind)
            try:
                own = image_header(path)
            except Exception:
                own = {}  # (load_frame_data says why)
            shape = own.get("NAXIS2", 0), own.get("NAXIS1", 0)
        asked["rms_box"] = _rms_box(layer, shape)
        return self._read(path, asked)

    def _read(self, path, asked):
        # (a file changed, or fetched from a server since, is read again)
        key = (path, file_signature(path), repr(asked))
        if key in self._images:
            self._images.move_to_end(key)
        else:
            try:
                self._images[key] = load_frame_data(path, asked)
            except FrameError as e:
                logger.warning(f"Contour image {os.path.basename(path)} {e}")
                self._images[key] = e
            while len(self._images) > self.KEPT:
                self._images.popitem(last=False)
        found = self._images[key]
        if isinstance(found, FrameError):
            raise found
        return found

    def _draw_layer(
        self,
        ax,
        layer,
        data,
        images,
        target_shape,
        region_origin,
        problem,
        scale=None,
    ):
        """Draw one layer; returns the signs ("pos"/"neg") drawn. ``images``
        are the (header, path) of what it contours and of the frame's image.
        Calls ``problem(reason)`` if it can't be drawn."""
        from ..processing.contour_mapping import draw_mapped_contours

        try:
            mapping = _mapping(images, data.shape, target_shape)
        except Exception as e:
            problem(f"they cannot be placed on the image: {why_failed(e)}")
            return []

        # Trace large contour images on at most about 2048 x 2048 pixels
        step = max(1, int(np.ceil(max(data.shape) / 2048.0)))
        drawn = []
        for sign, levels in zip(("pos", "neg"), frame_levels(layer, data, scale)):
            if not levels:
                continue
            try:
                cs = draw_mapped_contours(
                    ax,
                    data,
                    mapping,
                    step=step,
                    offset=region_origin,
                    levels=levels,
                    colors=layer.get(f"{sign}_color", "white"),
                    linewidths=layer.get(f"{sign}_linewidth", 1.0),
                    linestyles=layer.get(f"{sign}_linestyle", "-" if sign == "pos" else "--"),
                )
                if layer.get("show_labels", False):
                    ax.clabel(cs, inline=True, fontsize=8, fmt="%.2g")
                drawn.append(sign)
            except Exception as e:
                problem(f"the {'negative' if sign == 'neg' else 'positive'} levels could not be drawn: {why_failed(e)}")
        return drawn


def _mapping(images, shape, target_shape):
    """The function that takes pixels of the contours to those of the frame's
    image, None if they are the same. ``images``: see _draw_layer; the shapes
    are (rows, columns). Raises, saying why, if there is none."""
    from astropy.wcs import WCSCOMPARE_ANCILLARY

    from ..processing.contour_mapping import mapping_by_frames, mapping_onto
    from ..processing.layer_geometry import place_of

    if "other" not in (coordinate_type(header) for header, _path in images):
        return mapping_onto(*(place_of(header, path=path) for header, path in images))
    contours, target = (_image_wcs(header) for header, _path in images)
    same_size = shape == tuple(target_shape)
    if contours is None or target is None:
        if same_size:
            return None
        raise ValueError("the images differ in size and have no coordinates to align them")
    if same_size and target.wcs.compare(contours.wcs, cmp=WCSCOMPARE_ANCILLARY, tolerance=1e-6):
        return None
    return mapping_by_frames(contours, target, shape[::-1])


def layer_file(layer, frame_idx, image_path):
    """The file a contour layer draws on frame ``frame_idx``, or None."""
    source = layer.get("source", "same")
    if source == "series":
        frame_files = layer.get("frame_files") or []
        return frame_files[frame_idx] if frame_idx < len(frame_files) else None
    if source == "external":
        return layer.get("external_image") or None
    return image_path


def _rms_box(layer, shape):
    """The noise box of ``layer`` in an image of ``shape`` (rows, columns): the
    one chosen, else that of an image newly opened in the main window."""
    from ..processing.contour_layers import rms_box_of
    from ..processing.image_data import default_rms_box

    return rms_box_of(layer, default_rms_box(shape[::-1]))


def level_scale(layer, data):
    """What ``layer``'s levels are relative to in ``data`` (rows = y): the
    peak |value| for fraction levels, the RMS for sigma levels, else None."""
    from ..processing.contour_layers import box_rms

    kind = layer.get("level_type")
    if not np.isfinite(data).any():
        return None
    if kind == "fraction":
        return float(np.nanmax(np.abs(data)))
    if kind == "sigma":
        return float(box_rms(data.T, _rms_box(layer, data.shape)))
    return None


def frame_levels(layer, data, scale=None):
    """(positive, negative) levels of ``layer`` for ``data`` (rows = y), as
    the main viewer works them out (its data is x-first, hence the .T).
    ``scale`` (see level_scale) fixes the peak / RMS the levels are
    relative to, e.g. the same in every frame."""
    from ..processing.contour_layers import contour_levels

    layer = dict(layer, rms_box=_rms_box(layer, data.shape))
    if scale is None:
        return contour_levels(layer, data.T)
    if layer.get("level_type") == "sigma":
        return contour_levels(layer, data.T, rms=scale)
    return contour_levels(layer, data.T, abs_max=scale)
