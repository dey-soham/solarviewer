#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
A video made of many images (:func:`create_video`): in which order and at what times they are
its frames, their common range, drawing them in worker processes, and writing the file. The
window Save video asks for it (dialog.py), and ``python -m`` of this module does without one.
"""

import os
import re
import numpy as np
from bisect import bisect_left
from collections import deque
from contextlib import contextmanager, suppress
from functools import lru_cache
from typing import NamedTuple
import matplotlib
import matplotlib.pyplot as plt
from matplotlib.colors import Normalize
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg as FigureCanvas
import imageio
import time
from multiprocessing import cpu_count
import warnings
import logging

# Import custom norms
from ..processing.norms import (
    SqrtNorm,
    AsinhNorm,
    PowerNorm as CustomPowerNorm,
    ZScaleNorm,
    HistEqNorm,
    difference_norm,
    log_norm,
)
from ..processing.colormaps import ensure_solar_colormaps
from ..processing.composite_look import draw_as, needs_limb
from ..processing.differences import WORDS, in_words, saved_difference
from ..processing.fits_io import casa_observation_date, fits_image_path, is_casa_image
from ..processing.image_meta import fits_header, observation_time
from ..processing.instruments import image_source
from ..processing.layer_geometry import radec_system
from ..processing.planes import cube_of, image_planes
from ..processing.plot_style import (
    DEFAULT_PLOT_SETTINGS,
    apply_plot_settings,
    drop_outside_ticks,
    font_params,
    plain_numbers,
    recolour,
    reset_settings,
    strip_beside,
    title_height,
)
from ..processing.ranges import about_no_change, display_range, range_found
from ..processing.sky_view import label_sky_axes
from ..processing.sun_artists import remove_from
from ..processing.workers import process_pool_executor
from ..utils.reasons import why_failed
from ..utils.whole_files import full_disk_told
from .composite import (
    draw_beams,
    draw_composite,
    drawing_of,
    frames_to_scan,
    key_of,
    let_go,
    paints,
    problems_of,
    scan,
    shared_by_all,
    title_of,
)
from .coordinates import (
    FrameError,
    conversion_cache,
    converted_file,
    coordinate_type,
    frame_file,
    why_unreadable,
)
from .frame_data import (
    converts_unit,
    drawn_data,
    image_facts,
    image_header,
    load_frame_data,
    unit_factor,
    why_blank,
    why_no_product,
)
from .frame_difference import apply_difference, compare, is_ratio, name_of
from .output import H264_EXTENSIONS, StagedFiles, check_video, png_frame, with_extension
from .lightcurve import (
    COLORS,
    LEGEND_PT,
    MAX_CURVES,
    LightCurves,
    curve_label,
    curve_unit,
    curve_value,
    curves_of,
    line_plot_options,
    lightcurve_csv_path,
    sum_scale,
)
from .region import (
    boxes_in_coordinates,
    chosen_images,
    crop_region,
    cut_out,
    own_image,
    placed,
    say_what_is_off,
    settle_chosen,
    way_of_annotations,
)
from .titles import file_name, fit_lines, has_tenths, image_title
from .utils import FrameContours, frame_levels, layer_file, level_scale

logger = logging.getLogger(__name__)


def _quiet_warnings():
    """Hide matplotlib's and astropy's user warnings (header fixes and the
    like, repeated for every frame). Only in processes this module runs:
    worker processes and the command line, never the app importing it."""
    warnings.filterwarnings("ignore", category=UserWarning, module="matplotlib")
    warnings.filterwarnings("ignore", category=UserWarning, module="astropy")


def ensure_even_dimensions(image):
    """
    Ensure image has even dimensions by padding if necessary.
    This is required for video codecs like H.264 that require dimensions divisible by 2.

    Parameters
    ----------
    image : numpy.ndarray
        Input image array

    Returns
    -------
    numpy.ndarray
        Image with even dimensions
    """
    height, width = image.shape[:2]
    pad_height = 0 if height % 2 == 0 else 1
    pad_width = 0 if width % 2 == 0 else 1

    if pad_height > 0 or pad_width > 0:
        # Pad to make dimensions even
        return np.pad(image, ((0, pad_height), (0, pad_width), (0, 0)), mode="edge")
    return image


def canvas_to_rgb_array(canvas):
    """What is drawn on ``canvas``, [row, column, RGB]: a copy, as the canvas
    (and its buffer) is used again for the next frame."""
    return np.ascontiguousarray(np.asarray(canvas.buffer_rgba())[:, :, :3])


def _dots_per_inch(width, height, options):
    """Letters and lines keep their size relative to a frame of ``width`` by
    ``height`` pixels, that of 100 dots per inch for one of 1000 by 1000, but
    stay legible in a small one; options["text_scale"] times larger, for a video
    that is seen from afar."""
    return 100 * max(0.7, (width * height) ** 0.5 / 1000) * options.get("text_scale", 1)


def _frame_figure_of(width, height, options):
    """An empty figure ``width`` by ``height`` pixels."""
    dpi = _dots_per_inch(width, height, options)
    # (a bit over the size: a canvas is as many whole pixels as fit in it)
    fig = Figure(figsize=((width + 0.01) / dpi, (height + 0.01) / dpi), dpi=dpi)
    return fig, FigureCanvas(fig)


@contextmanager
def _frame_style():
    """Matplotlib's own settings with the main window's letters, whatever
    those of the process are that draws (the application's follow its theme)."""
    with matplotlib.rc_context():
        reset_settings()
        matplotlib.rcParams.update(font_params())
        yield


def create_error_frame(options, reason, frame_idx=0, name=""):
    """The frame standing in for one that cannot be shown, saying why: the
    video keeps its length, and the time its pace."""
    import textwrap

    width, height = options.get("frame_size") or frame_size(options, (1, 1))
    with _frame_style():
        fig, canvas = _frame_figure_of(width, height, options)
        letter = 11 * fig.dpi / 72  # pixels
        fig.text(
            0.5, 0.52, f"Frame {frame_idx + 1} not shown", ha="center", va="bottom",
            fontsize=12, weight="bold", color="#333333",
        )
        room = max(12, int(width * 0.86 / (0.6 * letter)))
        text = textwrap.fill(reason[:1].upper() + reason[1:], room)
        if name:
            text = f"{text}\n{fit_lines([name], width * 0.86, letter)[0]}"
        fig.text(
            0.5, 0.49, text, ha="center", va="top", fontsize=11, linespacing=1.5,
            color="#666666", parse_math=False,
        )
        canvas.draw()
        return canvas_to_rgb_array(canvas)


def _time_header(path):
    """A header with the observation time of image ``path`` (for a CASA
    image just DATE-OBS, read without exporting it)."""
    if is_casa_image(path):
        return {"DATE-OBS": casa_observation_date(path)}
    return image_header(path)


def time_sort_key(filepath, when):
    """Sort key ordering files by observation time (then name): that of a file with
    the time ``when``, or without one (None), which comes last, by modification time."""
    if when is not None:
        return (0, when, filepath)
    return (1, os.path.getmtime(filepath), filepath)


def name_sort_key(filepath):
    """Sort key ordering files by name as one counts: image_2 before
    image_10."""
    parts = re.split(r"(\d+)", os.path.basename(os.path.normpath(filepath)).lower())
    # (numbers are every second part)
    return [(int(part), part) if i % 2 else part for i, part in enumerate(parts)], filepath


def frame_size(options, data_shape, beside=0):
    """(width, height) of video frames in pixels, both even.

    The Width/Height options if set; a missing one follows the image's
    aspect ratio, and with neither the longer side is 1000 pixels. ``beside``
    is how wide the key of a composite is, in points: a width that is not set is
    so much larger, as the image would be small beside it. With the option
    "fitted" the missing one is such that the image fills the frame, but for what
    is written round it.
    """
    width, height = options.get("width", 0), options.get("height", 0)
    rows, cols = data_shape[:2]
    aspect = cols / rows if rows else 1.0
    if options.get("fitted") and not (width > 0 and height > 0):
        return _fitted_size(width, height, aspect, beside, options)
    if width <= 0 and height <= 0:
        height = 1000 / max(aspect, 1)
    wide = width <= 0
    if wide:
        width = height * aspect
    if height <= 0:
        height = width / aspect
    for _ in range(5 if beside else 0):  # (its letters grow with the frame)
        key = beside * _dots_per_inch(width, height, options) / 72
        if wide:
            width = height * aspect + key
        elif options.get("height", 0) <= 0:
            height = max(width - key, width / 2) / aspect
    return _even(width, height)


def _curve_names_pt(settings, options):
    """How large the names of the light curves are written: where letters are larger, to
    be read from afar, as large as those of the ticks."""
    return settings["axis_tick_fontsize"] if options.get("text_scale", 1) > 1 else LEGEND_PT


def _even(width, height):
    return max(2, int(round(width / 2)) * 2), max(2, int(round(height / 2)) * 2)


def _fitted_size(width, height, aspect, beside, options):
    """frame_size where a side is not set, and is to be as long as the image needs,
    which is ``aspect`` times as wide as high. A light curve under it is no
    narrower than the image would be without its axes."""
    settings = dict(DEFAULT_PLOT_SETTINGS, **(options.get("plot_settings") or {}))
    lines = bool(settings["title"]) + sum(bool(options.get(line)) for line in ("timestamp", "frame_number", "filename"))
    line_plot = line_plot_options(options)
    of_height, neither = width <= 0, width <= 0 and height <= 0
    height = 1000 if neither else height if of_height else width / aspect
    width = height * aspect if of_height else width
    for _ in range(12):  # (letters grow with the frame)
        px = _dots_per_inch(width, height, options) / 72
        colorbar = options.get("colorbar", False) and not paints(options)
        margins, _, under = _margins(settings, px, options.get("wcs_enabled", False), colorbar)
        across = margins["left"] + margins["right"]
        if beside:  # (points: the key of a composite stands after its colorbar)
            bar = margins["right"] / px - 12 if colorbar else 0
            across = margins["left"] + max(margins["right"], (bar + beside + MARGIN_PT) * px)
        down = margins["bottom"] + (title_height(settings, lines) + MARGIN_PT) * px
        if line_plot:
            names = 1.6 * _curve_names_pt(settings, options) * px if len(line_plot["curves"]) > 1 else 0
            down += under + height * line_plot["height"] / 100 + names
        if of_height:
            width = max((height - down) * aspect + across, height * aspect)
        else:
            height = max((width - across) / aspect + down, 0.3 * width)
        if neither:
            longer = max(width, height)
            width, height = 1000 * width / longer, 1000 * height / longer
    return _even(width, height)


def get_norm(stretch_type, vmin, vmax, gamma=1.0, data=None):
    """Create a normalization object based on the stretch type. ZScale and
    histogram equalization are fitted to ``data``, the image, when it is
    given (before its colorbar is made)."""
    norm = _new_norm(stretch_type, vmin, vmax, gamma)
    if data is not None and hasattr(norm, "fit"):
        norm.fit(data)
    return norm


def _new_norm(stretch_type, vmin, vmax, gamma=1.0):
    stretch_type = stretch_type.lower()

    if stretch_type == "linear":
        return Normalize(vmin=vmin, vmax=vmax)

    elif stretch_type == "log":
        return log_norm(vmin, vmax)  # (as in the main window)

    elif stretch_type == "sqrt":
        return SqrtNorm(vmin=vmin, vmax=vmax)

    elif stretch_type == "power":
        return CustomPowerNorm(vmin=vmin, vmax=vmax, gamma=gamma)

    elif stretch_type == "arcsinh":
        return AsinhNorm(vmin=vmin, vmax=vmax)

    elif stretch_type == "zscale":
        return ZScaleNorm(vmin=vmin, vmax=vmax)

    elif stretch_type in ("histeq", "histogram equalization"):  # (the second in settings of 1.3)
        return HistEqNorm(vmin=vmin, vmax=vmax)

    else:
        # Default to linear if unknown
        logger.warning(f"Unknown stretch type: {stretch_type}, defaulting to linear")
        return Normalize(vmin=vmin, vmax=vmax)


def _frame_contour_file(options, frame_idx):
    """The file of the first contour layer that has its own files, drawn on
    frame ``frame_idx``, or None (for the Contour: overlay)."""
    for layer in options.get("contour_layers") or []:
        if layer.get("enabled", True) and layer.get("source") in ("series", "external"):
            return layer_file(layer, frame_idx, None)
    return None


def reference_shape(path, options):
    """(rows, columns) of frame image ``path``, for a worker process. Raises
    ValueError if it can't be read."""
    try:
        header = fits_header(frame_file(path, options))
        return header["NAXIS2"], header["NAXIS1"]
    except FrameError as e:
        raise ValueError(f"{file_name(path)} {e}.")
    except Exception as e:
        raise ValueError(f"{file_name(path)} {why_unreadable(path, e)}.")


def reference_boxes(path, options, before, boxes, files):
    """(where ``boxes`` of the image ``path`` in the coordinates ``before`` are in
    those of ``options``: region.boxes_in_coordinates; the place in the video's
    ``files`` of the image that they are in pixels of then, None if that is no
    frame). If ``path`` cannot be read it is the first, as in the video. For a worker
    process. Raises ValueError if no image can be read."""
    asked = dict(options, coordinates=before)
    first, problem = _first_frame(files, asked), None
    own = own_image(path, files, asked, first)[0]
    for image in dict.fromkeys((own[0], first[0])):
        try:
            return boxes_in_coordinates(image, options, before, boxes), files.index(image) if image in files else None
        except FrameError as e:
            problem = problem or e
    raise problem


def frame_values(i, path, options, image, header, report=None):
    """(what frame ``i`` draws of its image ``path``, the unit of it, in a
    difference movie the differences.Compared, else None): the image read,
    ``image`` with ``header``, less its background and filtered as chosen
    (frame_data.drawn_data), and compared with that of
    options["difference_files"], drawn the same way. Raises FrameError."""
    data, unit = drawn_data(path, options, image, header, report)
    others = options.get("difference_files")
    if not others:
        return data, unit, None
    data, compared = compare(path, data, header, others[i], options, report)
    return data, "" if compared.kind == "ratio" else unit, compared


def percentile_range(data, options):
    """(low, high) of ``data`` between the percentiles chosen: the range of a
    frame that has its own."""
    return tuple(
        float(v)
        for v in np.nanpercentile(
            data, (options.get("lower_percentile", 0), options.get("upper_percentile", 100))
        )
    )


def range_by_rule(whole, options):
    """(low, high) of the image ``whole`` by options["range_rule"], a rule of the
    main window for its range, as that has it: of all of the image, whatever part
    of it is shown, and within its values."""
    from ..processing.image_data import default_rms_box

    least, most = float(np.nanmin(whole)), float(np.nanmax(whole))
    box = options.get("rms_box") or default_rms_box(whole.T.shape)
    low, high = range_found(whole.T, options["range_rule"], box)[:2]
    low, high = max(float(low), least), min(float(high), most)
    return (low, high) if high > low else (least, most)


def _own_range(data, whole, options):
    """(low, high) of a frame that has its own: by a rule, of the image ``whole``,
    or between the percentiles of ``data``, the part of it that is shown."""
    return range_by_rule(whole, options) if options.get("range_rule") else percentile_range(data, options)


def _colour_range(data, whole, options, of_all):
    """(vmin, vmax) of a frame drawing ``data``, a part of ``whole``: as typed
    (either way round), its own, or that ``of_all`` frames."""
    mode = options.get("range_mode", 1)
    if mode == 0:
        low, high = np.nanmin(data), np.nanmax(data)
        return display_range(*sorted((options.get("vmin", low), options.get("vmax", high))))
    low, high = of_all[:2] if mode == 2 and of_all else _own_range(data, whole, options)
    return display_range(*_about_no_change(low, high, options))


def _about_no_change(low, high, options):
    """The range ``low`` to ``high``, of a difference made to reach as far to
    both sides of no change: brightening and dimming look alike."""
    if not options.get("difference_files"):
        return low, high
    return about_no_change(low, high, is_ratio(options), options.get("stretch", "linear").lower())


NOT_SHOWN = "Frame not shown: "  # begins the problem of a frame that is an error frame


def process_image(
    file_path,
    options,
    global_stats=None,
    frame_contours=None,
    frame_idx=0,
    problems=None,
    geometry=None,
):
    """Process a FITS image and return a frame for the video.

    Messages about what could not be drawn (contours that can't be placed,
    an image without a beam, ...) are added to the list ``problems``. The
    dict ``geometry`` is filled with where the image is in the frame (see
    _frame_geometry), so a point of the frame can be found in the image, and
    with the "range" (low, high) of its colours.
    """

    def report(message):
        if problems is not None and message not in problems:
            problems.append(message)

    name = file_name(file_path)

    def not_shown(reason):
        logger.warning(f"Frame {frame_idx + 1} ({name}) not shown: {reason}")
        report(NOT_SHOWN + reason)
        return create_error_frame(options, reason, frame_idx, name)

    try:
        # The image, in the video's coordinates and unit, and what is drawn
        # of it (contours are of the image, not of a difference)
        painted = paints(options)
        try:
            image, header = load_frame_data(file_path, options)
            data, unit, compared = image, header["BUNIT"], None
            if not painted:  # (else it is seen in a composite, if there is something in it)
                if not np.isfinite(image).any():
                    raise FrameError(why_blank(options.get("stokes", "I"), options))
                if np.nanmax(image) == np.nanmin(image):
                    raise FrameError("has the same value everywhere")
                data, unit, compared = frame_values(frame_idx, file_path, options, image, header, report)
        except FrameError as e:
            return not_shown(f"{e.image} {e}")

        # The region shown, and its lower left corner in the full image (for
        # WCS and contours)
        whole = data
        drawing = None
        try:
            if painted:
                # (it may reach beyond the image: nothing of that is seen itself)
                x_min, x_max, y_min, y_max = placed(options, "region", header, report)
                data = np.broadcast_to(np.float32(0), (y_max - y_min + 1, x_max - x_min + 1))
                region_origin = x_min, y_min
            else:
                data, region_origin = crop_region(data, options, header, report)
            if options.get("composite"):
                drawing = drawing_of(
                    file_path, options, frame_idx, header, (region_origin, data.shape[::-1])
                )
                if painted and not drawing.paints:
                    raise FrameError("of its composite is there", "none of the images")
        except FrameError as e:
            return not_shown(f"{e.image} {e}")
        if not np.isfinite(data).any():
            return not_shown("the region shown is blank")
        for problem in problems_of(drawing.facts) if drawing else ():
            report(problem)
        width, height = options.get("frame_size") or frame_size(options, data.shape)
        with _frame_style():
            return _draw_frame(
                file_path, options, frame_idx, image, header, whole, data, unit, region_origin,
                (width, height), global_stats, frame_contours, report, geometry, drawing, compared,
            )
    except Exception as e:
        logger.exception(f"Error drawing the frame of {file_path}")
        _frame_figures.clear()  # may be half drawn
        return not_shown(f"it could not be drawn ({why_failed(e).rstrip(' .')})")


def _draw_frame(
    file_path, options, frame_idx, image, header, whole, data, unit, region_origin, size,
    global_range, frame_contours, report, geometry, drawing=None, compared=None,
):
    """The frame of ``size`` showing ``data`` (in ``unit``): the region at
    ``region_origin`` of ``whole``, which is what is drawn of the image
    ``file_path`` (read as ``image`` with ``header``). ``drawing``: that of a
    composite, over it or in its place; ``compared``: of a difference, the
    two images. See process_image."""
    show_axes = options.get("wcs_enabled", False)
    frame_wcs = _region_wcs(header, data.shape, region_origin) if show_axes else None
    line_plot = line_plot_options(options)
    # (as the main window's plot, unless it was customised there)
    settings = dict(DEFAULT_PLOT_SETTINGS, **(options.get("plot_settings") or {}))
    painted = drawing is not None and drawing.paints

    # The previous frame's figure when this one has the same layout
    # (building axes and colorbar is a third of a frame's time)
    frame = _frame_figure(
        (*size, frame_wcs is not None, line_plot["height"] if line_plot else 0, data.shape,
         bool(options.get("colorbar", False)), painted, repr(settings),  # (colours and fonts a figure keeps)
         options.get("text_scale", 1)),
        frame_wcs,
        options,
    )
    fig, ax = frame.fig, frame.ax
    frame.drawing = drawing

    vmin, vmax = (0, 1) if painted else _colour_range(data, whole, options, global_range)
    stretch = "linear" if painted else options.get("stretch", "linear").lower()
    # (fitted, where it is, to the whole image as the main window has it, [x, y])
    norm = get_norm(stretch, vmin, vmax, options.get("gamma", 1.0), whole.T)
    if compared is not None:
        norm = difference_norm(stretch, vmin, vmax, options.get("gamma", 1.0), whole.T, is_ratio(options))
    cmap = options.get("colormap", "viridis")
    if cmap not in plt.colormaps():
        ensure_solar_colormaps()
    if frame.img is None:
        # (what gets its colours are the pixels of the frame, not first all those of the image: of one of
        # 4096 x 4096 pixels that is half a GB in each of the processes, and the frame is the same)
        frame.img = ax.imshow(
            data, cmap=cmap, norm=norm, origin="lower", interpolation="none", interpolation_stage="data"
        )
        if painted:
            draw_as(frame.img, lambda: frame.drawing)
    else:
        frame.img.set_data(data)
        recolour(frame.img, norm, cmap)
        frame.img.set_extent((-0.5, data.shape[1] - 0.5, -0.5, data.shape[0] - 0.5))
    if drawing is not None:
        draw_composite(ax, drawing, options)

    if options.get("contour_layers"):
        try:
            (frame_contours or FrameContours()).draw(
                ax, options, frame_idx, file_path, header, image, region_origin, report
            )
        except Exception as e:
            logger.exception("Error drawing contours")
            report(f"Contours not drawn: {why_failed(e)}")

    # Solar disk, beam, grids and scale bar, styled as in the main window
    beams = options.get("show_beam") and drawing is not None  # (of all its images, once the axes are placed)
    overlays = dict(options, show_beam=False) if beams else options
    _draw_plot_overlays(ax, header, overlays, region_origin, report, file_path)
    if line_plot:
        say_what_is_off(options, header, report)
        with suppress(FrameError):  # (nor does the image show its place on the Sun)
            _draw_curve_box(ax, line_plot, placed(options, "box", header, report), region_origin)

    if show_axes:
        _label_axes(ax, header, frame_wcs, data.shape, region_origin)
    else:
        ax.set_xticks([])
        ax.set_yticks([])

    title = _frame_title(file_path, header, options, frame_idx, drawing, compared)
    ax.set_title("\n".join(([settings["title"]] if settings["title"] else []) + title))
    if options.get("colorbar", False):
        if not painted:
            frame.colorbar(vmin, vmax, is_ratio(options))
        if drawing is not None:
            frame.key = key_of(drawing, options, ax)
    # Labels, fonts, colours, ticks and borders as in the main window's light
    # theme (the title is on the axes already)
    apply_plot_settings(
        ax, frame.cbar, dict(settings, title=""), fig, bunit=unit, on_error=report
    )

    # The line plot under the image
    light_curves = options.get("light_curves")
    if light_curves is not None and frame.timeline_ax is not None:
        light_curves.draw(frame.timeline_ax, options.get("current_frame", 0), settings, _curve_names_pt(settings, options))

    frame.place(settings, show_axes)
    if beams:
        draw_beams(ax, drawing)
    frame.canvas.draw()
    if geometry is not None:
        geometry.update(_frame_geometry(fig, ax, header, options, region_origin, data.shape))
        if painted:
            geometry["range"] = None
        else:  # (ZScale has found its own)
            geometry["range"] = (norm.vmin, norm.vmax) if stretch == "zscale" else (vmin, vmax)
        geometry["needs_edge"] = drawing is not None and needs_limb(drawing)
    return canvas_to_rgb_array(frame.canvas)


def _region_wcs(header, shape, region_origin):
    """The coordinates of the pixels shown of an image with ``header``: those
    ``shape`` (rows, columns) at ``region_origin``. None without coordinates
    on the sky."""
    from astropy.wcs import WCS

    if coordinate_type(header) == "other" and not str(header.get("CTYPE1", "")).startswith(("GLON", "CRLN", "HGLN")):
        return None
    try:
        wcs = WCS(header, naxis=2)
    except Exception as e:
        logger.warning(f"No coordinates on the axes: {e}")
        return None
    # (its size, too, of two axes: with those of frequency and Stokes still in
    # it, a cut is taken as one of an image a pixel large)
    wcs.pixel_shape = header["NAXIS1"], header["NAXIS2"]
    left, bottom = (max(0, start) for start in region_origin)
    shown = wcs[bottom : bottom + shape[0], left : left + shape[1]]
    # (that of a composite may begin outside the image, where a slice counts from its other end)
    shown.wcs.crpix += left - region_origin[0], bottom - region_origin[1]
    shown.pixel_shape = shape[::-1]
    return shown


def _label_axes(ax, header, wcs, shape, region_origin):
    """Name the axes of a frame as the main window names them, with ticks no
    more precise than they are apart; pixels of the whole image without
    coordinates on the sky (``wcs`` None)."""
    if wcs is None:
        from matplotlib.ticker import FixedLocator, FuncFormatter, MaxNLocator

        for axis, first, length in zip((ax.xaxis, ax.yaxis), region_origin, shape[::-1]):
            # (the region's first pixel is drawn at 0)
            ticks = MaxNLocator(8, integer=True).tick_values(first, first + length - 1) - first
            axis.set_major_locator(FixedLocator(ticks[(ticks >= 0) & (ticks < length)]))
            axis.set_major_formatter(FuncFormatter(lambda x, _, first=first: f"{x + first:.0f}"))
        ax.set_xlabel("Pixel X")
        ax.set_ylabel("Pixel Y")
        return

    label_sky_axes(ax, str(header.get("CUNIT1") or "arcsec").lower(), radec_system(header))


def _frame_title(path, header, options, frame_idx, drawing=None, compared=None):
    """The lines over the image of a frame: those chosen among its time (with
    what it was seen by, or what the ``drawing`` of a composite shows), its
    number and its file; of a difference those of the two images
    ``compared``. With contours from files of their own, the lines say which
    image is which."""
    lines = []
    contour_file = _frame_contour_file(options, frame_idx)
    image = "Image: " if contour_file else ""
    if options.get("timestamp", False):
        tenths = options.get("time_tenths", False)
        when = observation_time(header, path, plain_date=True)
        what = when, options.get("stokes", "I"), tenths
        if drawing is None:
            cube, plane = cube_of(path)
            held = image_planes(cube) if plane is not None else None
            of_cube = (held.title(plane), held.frequency_text(plane)) if held else ("", "")
            of = compared or saved_difference(header)
            title = image_title(header, *what, *of_cube, in_words(of) if of else None)
        else:
            title = title_of(drawing.facts, header, *what)
        lines.append(f"{image}{title or 'time not known'}")
        if contour_file:
            try:
                contour_header = _time_header(contour_file)
            except Exception:
                contour_header = None
            when = observation_time(contour_header, contour_file, plain_date=True)
            lines.append(
                f"Contours: {image_title({}, when, 'I', tenths) if when else file_name(contour_file)}"
            )
    if options.get("frame_number", False):
        lines.append(f"Frame {options.get('current_frame', 0) + 1:,} of {options.get('total_frames', 0):,}")
    if options.get("filename", False):
        other = f" {WORDS[compared.kind]} {file_name(name_of(compared.other))}" if compared else ""
        lines.append(f"{image}{file_name(path)}{other}")
        if contour_file:
            lines.append(f"Contours: {file_name(contour_file)}")
    return lines


# In points: what is left free at the edges of a frame, and the colorbar's
# distance from the image and its width (the main window's)
MARGIN_PT = 9
CB_GAP_PT = 9
CB_WIDTH_PT = 13


def _margins(settings, px, show_axes, colorbar):
    """(what is written round the image takes to its "left" and "right" and at its
    "bottom", what the ticks and the name of an axis take left of any axes, what under
    them), in pixels, ``px`` to a point: worked out from the sizes of the letters."""
    free = MARGIN_PT * px
    tick, label = settings["axis_tick_fontsize"], settings["axis_label_fontsize"]
    beside = (tick * 0.65 * 8 + label * 2.0) * px + free
    under = (tick * 1.4 + label * 1.6) * px + free
    margins = {
        "left": beside if show_axes else free,
        "bottom": under if show_axes else free,
        "right": free,
    }
    if colorbar:
        ticks, name = settings["colorbar_tick_fontsize"], settings["colorbar_label_fontsize"]
        margins["right"] = (CB_GAP_PT + CB_WIDTH_PT + ticks * 0.62 * 6 + name * 1.8 + 12) * px
    return margins, beside, under


class _FrameFigure:
    """A frame's figure, axes, image and colorbar, kept for the next frame
    of the same layout."""

    def __init__(self, width, height, use_wcs, plot_height, frame_wcs, options):
        self.fig, self.canvas = _frame_figure_of(width, height, options)
        # (``place`` puts the axes where they belong)
        self.ax = self.fig.add_axes(
            [0.1, 0.1, 0.8, 0.8], label="image", projection=frame_wcs if use_wcs else None
        )
        # The line plot under the image, ``plot_height`` % of the frame
        self.plot_height = plot_height
        self.timeline_ax = (
            self.fig.add_axes([0.1, 0.1, 0.8, 0.1], label="line plot") if plot_height else None
        )
        self.img = None
        self.cbar = None
        self.drawing = self.key = None  # of a composite: its composite.Drawing, its composite_look.Key

    def clear(self, frame_wcs):
        """Back to the state of a new figure, keeping the axes, image and
        colorbar: what frames draw on top goes."""
        from matplotlib.transforms import Bbox

        ax = self.ax
        if self.key is not None:
            self.key.remove()
            self.key = None
        if frame_wcs is not None:
            ax.reset_wcs(frame_wcs)
        # (one at a time: removing contours removes their labels from ax.texts)
        for artists in (ax.collections, ax.patches, ax.lines, ax.texts):
            for artist in list(artists):
                artist.remove()
        remove_from(ax)  # (not all of ax.artists: WCS axes keep their own there)
        if ax.get_legend() is not None:
            ax.get_legend().remove()
        ax.dataLim = Bbox.null()
        ax.ignore_existing_data_limits = True
        if hasattr(ax, "coords"):  # (without working the ticks out for it, as below)
            for coord in ax.coords:
                coord.set_axislabel("")
        else:
            ax.set_xlabel("")
            ax.set_ylabel("")
        if self.timeline_ax is not None:
            self.timeline_ax.clear()

    def colorbar(self, vmin, vmax, ratio=False):
        """The colorbar beside the image, as tall as the image is drawn, for
        the image's colours of now, which span ``vmin`` to ``vmax``; of a
        ``ratio`` with its numbers as one says them."""
        if self.cbar is None:
            cax = self.fig.add_axes([0.9, 0.1, 0.02, 0.8], label="colorbar")
            cax.set_axes_locator(strip_beside(self.ax, CB_GAP_PT, CB_WIDTH_PT))
            self.cbar = self.fig.colorbar(self.img, cax=cax)
        else:
            self.cbar.update_normal(self.img)
            self.cbar.ax.yaxis.get_offset_text().set_visible(True)
        if ratio:
            plain_numbers(self.cbar)
        if self.cbar.ax.get_yscale() != "linear":
            drop_outside_ticks(self.cbar, vmin, vmax)

    def place(self, settings, show_axes):
        """Give the image, and the line plot under it, the frame less the
        room their titles, tick labels and colorbar take. That is worked out
        from the font sizes, so it is the same in every frame of a video, or
        is what the main window's margins were set to."""
        width, height = self.fig.bbox.size
        px = self.fig.dpi / 72.0  # pixels per point
        free = MARGIN_PT * px
        margins, beside, under = _margins(settings, px, show_axes, self.cbar is not None)
        bar = margins["right"] / px - 12 if self.cbar is not None else 0  # (points: a key stands after it)
        custom = {
            side: settings[f"pad_{side}"]
            for side in ("left", "right", "top", "bottom")
            if settings[f"pad_{side}"] != DEFAULT_PLOT_SETTINGS[f"pad_{side}"]
            and not settings["use_tight_layout"]
        }
        if "left" in custom:
            margins["left"] = custom["left"] * width
        if "right" in custom:
            margins["right"] = (1 - custom["right"]) * width
        if "bottom" in custom:
            margins["bottom"] = custom["bottom"] * height

        # The title, centred over the image: in lines that fit in the frame
        letter = settings["title_fontsize"] * px
        said = 0
        if self.key is not None:
            tall = height * (1 - self.plot_height / 100) - margins["bottom"] - title_height(settings) * px - free
            said, margins["right"] = self._room_for_key(margins, bar, tall)
        middle = (margins["left"] + width - margins["right"]) / 2
        title = self.ax.get_title()
        if title:
            room = 2 * (min(middle, width - middle) - free / 2)
            title = "\n".join(fit_lines(title.split("\n"), room, letter))
            self.ax.title.set_text(title)
        lines = title.count("\n") + 1 if title else 0
        margins["top"] = (
            (1 - custom["top"]) * height if "top" in custom else title_height(settings, lines) * px + free
        )

        floor = 0.0
        if self.timeline_ax is not None:
            floor = under + height * self.plot_height / 100
            self._put(self.timeline_ax, max(margins["left"], beside), under, width - 2 * free, floor)
            self._keep_in_frame([self.timeline_ax])
            legend = self.timeline_ax.get_legend()
            if legend is not None:  # (over the plot)
                floor += legend.get_window_extent(self.canvas.get_renderer()).height + 2 * px
        bottom = floor + margins["bottom"]
        # (a small frame with large letters still shows its image)
        room = height - bottom - margins["top"]
        if room < 0.3 * height:
            bottom = max(floor, bottom - (0.3 * height - room))
        self._put(self.ax, margins["left"], bottom, width - margins["right"], height - margins["top"])
        self._keep_in_frame([self.ax] + ([self.cbar.ax] if self.cbar is not None else []), floor)
        if self.key is not None:
            self.key.stand(said, after=bar)

    def _room_for_key(self, margins, bar, tall):
        """(how many columns of a composite's key stand beside the image, 0 for
        its names on it; the right margin then): as many as leave the image half
        of the frame, or nearly the size it has without. ``bar``: the points that
        its colorbar takes; ``tall``: how high the image can be."""
        width, px = self.fig.bbox.width, self.fig.dpi / 72.0
        rows, columns = self.img.get_array().shape

        def right(said):
            need = (bar + self.key.width(said) + MARGIN_PT) * px if said else 0
            return max(margins["right"], need)

        def size(said):
            return min(width - margins["left"] - right(said), tall * columns / rows)

        enough = min(0.98 * size(0), width / 2)
        said = next((said for said in (3, 2, 1) if size(said) >= enough), 0)
        return said, right(said)

    def _put(self, ax, left, bottom, right, top):
        """Place ``ax`` between these pixels of the frame, at least a few
        apart."""
        width, height = self.fig.bbox.size
        right, top = max(right, left + 16), max(top, bottom + 16)
        ax.set_position([left / width, bottom / height, (right - left) / width, (top - bottom) / height])

    def _keep_in_frame(self, axes, floor=0.0):
        """Make the first of ``axes`` smaller where its labels, or those of
        the others beside it, stick out of the frame (long tick labels, large
        letters), or below ``floor``."""
        from matplotlib.transforms import Bbox

        renderer = self.canvas.get_renderer()
        width, height = self.fig.bbox.size
        pad = 2 * self.fig.dpi / 72.0
        for _ in range(3):  # (the image keeps its shape: it may not fill its place)
            try:
                boxes = [
                    ax.get_tightbbox(renderer, bbox_extra_artists=(), for_layout_only=True)
                    for ax in axes
                ]
            except Exception as e:
                logger.debug(f"Could not measure a frame's labels: {e}")
                return
            box = Bbox.union([b for b in boxes if b is not None])
            over = (
                pad - box.x0, floor + pad - box.y0, box.x1 - (width - pad), box.y1 - (height - pad)
            )
            if max(over) <= 0.5:
                return
            left, bottom, right, top = (max(0.0, amount) for amount in over)
            place = axes[0].get_position(original=True)
            self._put(
                axes[0], place.x0 * width + left, place.y0 * height + bottom,
                place.x1 * width - right, place.y1 * height - top,
            )


# The last frame's figure in this process: (layout key, _FrameFigure)
_frame_figures = {}


def _frame_figure(key, frame_wcs, options):
    """A figure for a frame of layout ``key`` (frame size, WCS axes or not,
    line plot height (0: none), data shape, colorbar, a composite's picture or
    not, plot settings, how large its letters are): the previous frame's, cleared,
    if it had the same layout, else a new one."""
    reuse = options.get("reuse_figures", True)
    frame = _frame_figures.get(key) if reuse else None
    if frame is None:
        width, height, use_wcs, plot_height = key[:4]
        frame = _FrameFigure(width, height, use_wcs, plot_height, frame_wcs, options)
        _frame_figures.clear()
        if reuse:
            _frame_figures[key] = frame
    else:
        frame.clear(frame_wcs)
    return frame


def _frame_geometry(fig, ax, header, options, region_origin, shape):
    """Where the image is in a rendered frame: the axes box in frame pixels
    (left, top, right, bottom, from the top left corner), the axes limits in
    pixels of the region shown, its lower left corner in the full image, the
    pixels (x_min, x_max, y_min, y_max) of that which it is, as it has ``shape``,
    and what there is of the image; the "region" (region.Chosen); and, as
    "region_image", what there is of the image that it is in pixels of (see _extent)."""
    box = ax.get_window_extent()
    height = fig.bbox.height
    x, y = (int(v) for v in region_origin)
    region = (options.get("chosen") or {}).get("region")
    return {
        "axes": (box.x0, height - box.y1, box.x1, height - box.y0),
        "xlim": tuple(float(v) for v in ax.get_xlim()),
        "ylim": tuple(float(v) for v in ax.get_ylim()),
        "origin": (x, y),
        "shown": (x, x + shape[1] - 1, y, y + shape[0] - 1),
        **_extent(header, options),
        "region": region,
        "region_image": _extent(fits_header(region.own or region.file), options) if region else None,
    }


def _extent(header, options):
    """What there is of the image with ``header``: its "image_shape" (rows and
    columns), "whole", the first and the last pixels, across and up, of all there
    is to see, the "pixel_scale_deg" (None without sky coordinates), and the "header"."""
    columns, rows = header["NAXIS1"], header["NAXIS2"]
    whole, scale = None, None
    with suppress(ValueError):  # (it is not known where that of a composite is on this image)
        whole = placed(options, "whole", header)
    try:
        from astropy.wcs.utils import proj_plane_pixel_scales

        from ..coordinates.sky_grid import sky_wcs

        scale = tuple(float(abs(v)) for v in proj_plane_pixel_scales(sky_wcs(header)))
    except Exception:
        pass
    return {
        "image_shape": (rows, columns),
        "whole": whole or (0, columns - 1, 0, rows - 1),
        "pixel_scale_deg": scale,
        "header": header,
    }


def _draw_plot_overlays(ax, header, options, region_origin, report, image=None):
    """Solar disk, beam, coordinate grid, solar grid and scale bar, if chosen
    (video.overlays), and the main window's annotations (video.annotations).
    ``image`` is the frame's file, if it has one."""
    from ..processing.plot_style import (
        DEFAULT_BEAM_STYLE,
        DEFAULT_GRID_STYLE,
        DEFAULT_SCALE_BAR_STYLE,
        DEFAULT_SOLAR_DISK_STYLE,
        DEFAULT_SUN_GRID_STYLE,
    )
    from .overlays import draw_beam, draw_grid, draw_scale_bar, draw_solar_disk, draw_sun_grid

    header = header or {}
    if options.get("show_solar_disk"):
        style = dict(DEFAULT_SOLAR_DISK_STYLE, **(options.get("solar_disk_style") or {}))
        draw_solar_disk(ax, header, style, region_origin, report, image)
    if options.get("show_beam"):
        style = dict(DEFAULT_BEAM_STYLE, **(options.get("beam_style") or {}))
        draw_beam(ax, header, style, report)
    if options.get("show_grid"):
        style = dict(DEFAULT_GRID_STYLE, **(options.get("grid_style") or {}))
        draw_grid(ax, style, report)
    if options.get("show_sun_grid"):
        style = dict(DEFAULT_SUN_GRID_STYLE, **(options.get("sun_grid_style") or {}))
        limb = not options.get("show_solar_disk")  # (else that has it)
        draw_sun_grid(ax, header, style, region_origin, limb, report, image)
    if options.get("show_scale_bar"):
        style = dict(DEFAULT_SCALE_BAR_STYLE, **(options.get("scale_bar_style") or {}))
        draw_scale_bar(ax, header, style, region_origin, report, image)
    if options.get("annotations"):
        from .annotations import draw_annotations

        way = way_of_annotations(options, header, report)
        draw_annotations(ax, options["annotations"], header, region_origin, report, way)


def _draw_curve_box(ax, line_plot, box, region_origin):
    """The ``box`` of the line plot (None: no curve is of one) on the image, if
    it is to be shown."""
    from matplotlib.patches import Rectangle

    if box is None or not line_plot.get("show_box", True):
        return
    x_min, x_max, y_min, y_max = box
    ax.add_patch(
        Rectangle(
            (x_min - region_origin[0] - 0.5, y_min - region_origin[1] - 0.5),
            x_max - x_min + 1, y_max - y_min + 1, fill=False,
            edgecolor=COLORS[curves_of(line_plot, "box")[0] % len(COLORS)], linewidth=1.5, linestyle="--",
        )
    )


def calculate_global_stats(files, options):
    """(vmin, vmax) over all frames for the Global Auto range (None in the
    other modes): worked out by prepare_video_options, else read now."""
    if options.get("range_mode", 1) != 2 or paints(options):
        return None
    if "global_range" not in options:
        results = _scan_frames(files, options, {"range"})
        broken = _broken(files, results, options, options.get("beside_files"))
        options["global_range"] = _global_range(results, broken)
    return options["global_range"]


class RangeOfAll(NamedTuple):
    """The one range of all frames, and what is to be said of it."""

    low: float
    high: float
    left_out: int = 0  # so many images, which are broken
    vanish: bool = False  # what is no burst cannot be seen in it, on a linear scale


def _global_range(results, broken=None):
    """The RangeOfAll that holds those of the frames, None without any. One found
    by a rule is as in the main window (core/image_range.py): the frames ``broken``
    do not count for it (None: it is found without a rule)."""
    # (a frame of NaNs has no range, and would blank every other frame)
    there = [
        r for place, r in enumerate(results)
        if r.get("range") and np.all(np.isfinite(r["range"])) and place not in (broken or ())
    ]
    if not there:
        return None
    low, high, vanish = min(r["range"][0] for r in there), max(r["range"][1] for r in there), False
    if broken is not None:
        from ..core.image_range import VANISHES

        vanish = len(there) > 2 and high > VANISHES * max(0.0, float(np.median([r["peak"] for r in there])))
    return RangeOfAll(low, high, len(broken or ()), vanish)


def _broken(files, results, options, beside=None, executor=None, progress=None):
    """The places of the frames whose image is broken, as its peak stands out of those of
    the images before and after it (light_curve.standing_out); None where no rule of the
    main window finds the range. Of a few images of a folder those that seem broken are
    compared with the two ``beside`` them there, {path: (before, after)}, which are read
    for it: from one of the few to the next a burst can well come and go."""
    if not options.get("range_rule"):
        return None
    from ..core.light_curve import STANDS_OUT, standing_out
    from ..ui.timeline import EPOCH

    def peaks(results):
        return [result.get("most", np.nan) for result in results]

    def seconds(times):
        return [np.nan if when is None else (when - EPOCH).total_seconds() for when in times]

    most, taken = np.full((2, len(files), 3), np.nan)  # of each the image before it, its own, and that after it
    most[:, 1] = peaks(results)
    taken[:, 1] = seconds(options.get("frame_times") or _by_worker(executor, file_times, files))
    seem = []
    if beside:
        seem = [*standing_out(most[:, 1], np.ones(len(files), bool))]
        # (which says it neither of the first and the last, nor of any where there are fewer than five)
        size = np.abs(most[:, 1])
        for place in range(len(files)) if len(files) < 5 else (0, len(files) - 1):
            others = np.delete(size, place)
            others = others[np.isfinite(others)]
            if files[place] in beside and others.size and size[place] > STANDS_OUT * np.median(others):
                seem.append(place)
    if seem:
        paths, at = [path for place in seem for path in beside[files[place]]], np.ix_(seem, (0, 2))
        others = options.get("difference_files")
        if others:  # (they are compared with the image that it is)
            options = dict(options, difference_files=[others[place] for place in seem for _path in range(2)])
        read = _scan_frames(paths, options, {"range"}, executor, progress)
        times = _by_worker(executor, file_times, paths)
        most[at], taken[at] = (np.reshape(of, (-1, 2)) for of in (peaks(read), seconds(times)))
    found = standing_out(most.ravel(), np.ones(most.size, bool), taken.ravel())
    return [place // 3 for place in found if place % 3 == 1]


class _Cancelled(Exception):
    pass


# What one read of every frame can give (see _scan_frames), and the option
# that prepare_video_options puts it in
SCANS = {
    "range": "global_range",
    "levels": "contour_level_scales",
    "curves": "light_curves",
    "composite": "composite_shared",
}

# Options that nothing read from the images depends on: they say how a frame
# looks, or how the video is made of the frames
_LOOK_OPTIONS = {
    "annotations", "beam_style", "colorbar", "colormap", "contour_options", "cpu_count",
    "filename", "fitted", "fps", "frame_number", "frame_times", "gamma", "grid_style", "height",
    "plot_settings", "quality", "render_in_worker", "scale_bar_style", "show_beam", "show_grid",
    "show_scale_bar", "show_solar_disk", "show_sun_grid", "solar_disk_style", "edge_on_composites", "stretch",
    "sun_grid_style", "text_scale", "timestamp", "use_multiprocessing", "vmax", "vmin", "wcs_enabled",
    "width",
}
_LAYER_LOOK = {
    f"{sign}_{what}" for sign in ("pos", "neg") for what in ("color", "linewidth", "linestyle")
} | {"label", "show_labels"}
_REGION_OPTIONS = {
    "region_enabled", "region_image", "x_min", "x_max", "y_min", "y_max", "track_rotation", "_chosen_files",
}


def scan_keys(files, options):
    """{scan of SCANS: key} for the scans the video of ``files`` needs. A scan
    with the same key gives the same, so that the preview reads the frames
    again only for settings that change what is read."""
    line_plot = line_plot_options(options)
    needs = set()
    if options.get("composite"):
        needs.add("composite")
    if options.get("range_mode", 1) == 2 and not paints(options):
        needs.add("range")
    if options.get("contour_level_mode", "frame") != "frame" and any(
        layer.get("enabled", True) and layer.get("level_type") in ("fraction", "sigma")
        for layer in options.get("contour_layers") or []
    ):
        needs.add("levels")
    if line_plot:
        needs.add("curves")

    layers = [
        {k: v for k, v in layer.items() if k not in _LAYER_LOOK}
        for layer in options.get("contour_layers") or []
        if layer.get("enabled", True)
    ]
    levels = layers, options.get("contour_level_mode")
    rule = options.get("range_rule")
    of_their_own = {
        "range": rule or (options.get("lower_percentile"), options.get("upper_percentile")),
        "levels": levels,
        "curves": (line_plot["curves"], line_plot["box"], line_plot["box_image"], levels) if line_plot else None,
        "composite": (  # (with the letters of its key, of which it says how wide it is)
            options.get("composite"), options.get("composite_files"), options.get("range_mode"),
            (options.get("plot_settings") or {}).get("colorbar_tick_fontsize"),
        ),
    }
    elsewhere = _LOOK_OPTIONS | {
        "composite", "composite_files", "composite_gaps", "composite_shared", "contour_layers",
        "contour_level_mode", "line_plot", "lower_percentile", "range_mode", "range_rule", "upper_percentile",
    }
    of_whole_images = {"levels", "composite", *(["range"] if rule else [])}
    keys = {}
    for need in needs:
        left_out = elsewhere | _REGION_OPTIONS if need in of_whole_images else elsewhere
        shared = sorted((k, repr(v)) for k, v in options.items() if k not in left_out)
        keys[need] = repr((files, shared, of_their_own[need]))
    return keys


def _by_worker(executor, fn, *args):
    """``fn(*args)``, by one of ``executor``'s worker processes if given: the window draws
    and saves in threads, and casatools, which reads CASA images and is asked where a
    telescope is, is not thread-safe."""
    return fn(*args) if executor is None else executor.submit(fn, *args).result()


def _scan_frames(files, options, needs, executor=None, progress=None):
    """Read every frame once (in ``executor``'s worker processes if given)
    for what the whole video needs: ``needs`` among "range" (the frame's
    colour range, as Auto Per Frame would give), "curves" (the values of
    the line plot's curves options["_curves_now"], see _curve_values),
    "levels" (each contour layer's peak or RMS, see level_scale; of the first
    frame only with contour_level_mode "first") and "composite" (see
    composite.scan; of one frame unless all have one range). Returns one dict
    per frame.

    ``progress(done, total)`` is told how far it got; returning False
    cancels (raises _Cancelled).
    """
    first_only = options.get("contour_level_mode") == "first"
    composites = frames_to_scan(options) if "composite" in needs else ()
    tasks = []
    for i, path in enumerate(files):
        frame_needs = set(needs)
        if first_only and i > 0:
            frame_needs.discard("levels")
        if i not in composites:
            frame_needs.discard("composite")
        if frame_needs:
            tasks.append((i, path, options, frame_needs))

    results, todo, futures = [{} for _ in files], deque(tasks), deque()
    try:
        for count in range(1, len(tasks) + 1):
            if executor is None:
                i, result = _scan_one(todo.popleft())
            else:  # (few wait at a time: a frame that is asked for meanwhile comes between them)
                while todo and len(futures) < 32:
                    futures.append(executor.submit(_scan_one, todo.popleft()))
                i, result = futures.popleft().result()
            results[i] = result
            if progress and progress(count, len(tasks)) is False:
                raise _Cancelled()
    finally:
        for future in futures:
            future.cancel()
    return results


def _scan_one(args):
    """See _scan_frames (in a worker)."""
    _quiet_warnings()
    i, path, options, needs = args
    result = {}
    if not os.path.exists(cube_of(path)[0]):
        return i, result  # e.g. not fetched from a server yet
    if "composite" in needs:
        try:
            result["composite"] = scan(path, options, i)
        except Exception as e:  # (its frame says so)
            logger.warning(f"The composite of {file_name(path)}: {e}")
        let_go()
    if not needs - {"composite"}:
        return i, result
    try:
        data, header = load_frame_data(path, options)
    except FrameError as e:
        logger.warning(f"{file_name(path)} {e}")
        return i, result

    if "levels" in needs:
        scales = result["levels"] = {}
        contours = _worker_frame_contours(options)
        for layer in options.get("contour_layers") or []:
            if not layer.get("enabled", True) or layer.get("level_type") not in ("fraction", "sigma"):
                continue
            try:
                layer_data, _ = contours.layer_data(layer, i, path, header, data, options)
                if layer_data is not None:
                    scales[layer.get("id")] = level_scale(layer, layer_data)
            except Exception as e:
                logger.warning(f"Contour levels of frame {i + 1}: {e}")

    if "curves" in needs:
        result["curves"] = _curve_values(i, path, data, header, options)

    if "range" in needs:
        try:
            drawn = frame_values(i, path, options, data, header)[0]
            if options.get("range_rule"):
                result["range"] = range_by_rule(drawn, options)
                least, result["peak"] = float(np.nanmin(drawn)), float(np.nanmax(drawn))
                result["most"] = max(abs(least), abs(result["peak"]))
            else:
                result["range"] = percentile_range(crop_region(drawn, options, header)[0], options)
        except Exception as e:
            logger.warning(f"Range of frame {i + 1}: {e}")
    return i, result


def make_frame_contours(options):
    """The FrameContours drawing a video's contour layers, or None."""
    return FrameContours() if options.get("contour_layers") else None


# In a worker process: the FrameContours of the video being made, kept
# between frames so a fixed contour image is read (and converted) once
_worker_contours = {"key": None, "contours": None}


def _worker_frame_contours(options):
    """This process's FrameContours for the video of ``options`` (kept
    between its frames, so contour images are read once)."""
    key = options.get("video_id")
    if _worker_contours["key"] != key or _worker_contours["contours"] is None:
        _worker_contours.update(key=key, contours=FrameContours())
    return _worker_contours["contours"]


def process_image_wrapper(args):
    """
    Wrapper function for process_image to use with multiprocessing.
    Takes a tuple of (file_path, index, options, global_stats) and returns
    (index, processed_frame, problems, geometry); see process_image.
    """
    # Configure matplotlib for non-interactive backend to avoid thread safety issues
    import matplotlib

    matplotlib.use("Agg")  # Use non-interactive backend

    _quiet_warnings()
    file_path, idx, options, global_stats = args
    problems, geometry = [], {}
    try:
        options = dict(options, current_frame=idx)
        result = process_image(
            file_path,
            options,
            global_stats,
            frame_contours=_worker_frame_contours(options),
            frame_idx=idx,
            problems=problems,
            geometry=geometry,
        )
        if options.get("composite"):
            let_go()
        return idx, result, problems, geometry
    except Exception as e:
        logger.error(f"Error processing frame {idx} ({file_path}): {e}")
        return idx, None, [*problems, f"Frame left out: {why_failed(e)}"], geometry


def _frames_in_order(files, options, global_stats, frame_contours, executor=None, workers=1):
    """Render the frames, yielding (index, frame, problems) in order as they
    are ready (problems: see process_image).

    In ``executor`` (with ``workers`` processes) up to two frames per
    process are rendered ahead, so memory stays bounded; closing the
    generator (e.g. on cancel) stops submitting frames and drops those not
    started. Without one, frames are rendered here.
    """
    if executor is None:
        for i, file_path in enumerate(files):
            problems = []
            frame = process_image(
                file_path,
                dict(options, current_frame=i),
                global_stats,
                frame_contours=frame_contours,
                frame_idx=i,
                problems=problems,
            )
            yield i, frame, problems
        return

    logger.info(f"Rendering frames with {workers} processes")
    pending = {}
    try:
        next_to_submit = 0
        for i in range(len(files)):
            while next_to_submit < len(files) and next_to_submit < i + 2 * workers:
                pending[next_to_submit] = executor.submit(
                    process_image_wrapper,
                    (files[next_to_submit], next_to_submit, options, global_stats),
                )
                next_to_submit += 1
            _, frame, problems, _ = pending.pop(i).result()
            yield i, frame, problems
    finally:
        for future in pending.values():
            future.cancel()


def file_times(paths):
    """Observation time (datetime or None) of each file."""
    times = []
    for path in paths:
        try:
            times.append(observation_time(_time_header(path), path))
        except Exception:
            times.append(observation_time(None, path))
    return times


def _nearest_files(times, series_files, series_times):
    """For each of ``times``, the file of ``series_files`` nearest in time,
    and how many seconds after it the file was seen, negative for before
    (None when times are unknown: then by order)."""
    known = sorted((t, f) for t, f in zip(series_times, series_files) if t is not None)
    stamps = [t for t, _ in known]
    files, gaps = [], []
    for i, when in enumerate(times):
        if when is None or not known:
            files.append(series_files[min(i, len(series_files) - 1)])
            gaps.append(None)
            continue
        j = bisect_left(stamps, when)
        # The nearer of the neighbours either side (the earlier one on a tie)
        candidates = [k for k in (j - 1, j) if 0 <= k < len(known)]
        k = min(candidates, key=lambda k: abs(stamps[k] - when))
        files.append(known[k][1])
        gaps.append((stamps[k] - when).total_seconds())
    return files, gaps


def frame_plan(
    image_files, image_is_series, layers, start=None, end=None, every=1, excluded=(),
    times_of=None,
):
    """Which image and contour files make each frame of a video.

    Frames follow the image series; with a fixed image, the first contour
    layer that is a series (``layer["series_files"]``), or one frame.
    ``start``/``end`` (datetimes) and ``every`` select frames, and frames
    whose driving file is in ``excluded`` are left out. Each series layer
    gets, for every frame, its file nearest in observation time.
    ``times_of(paths)`` gives the observation times (default file_times;
    e.g. from the headers of files on a server).

    Returns a dict with ``image_files``, ``times``, ``driver_files`` (the
    files frames follow), ``layers`` (copies, ``frame_files`` filled in for
    series layers) and ``gaps`` (per series layer id: how many seconds after
    each frame its contour file was seen).
    """
    series_layers = [
        layer for layer in layers
        if layer.get("enabled", True) and layer.get("source") == "series" and layer.get("series_files")
    ]
    if image_is_series:
        driver = list(image_files)
    elif series_layers:
        driver = list(series_layers[0]["series_files"])
    else:
        driver = list(image_files[:1])
    times_of = times_of or file_times
    times = times_of(driver)

    keep = []
    for i, (path, when) in enumerate(zip(driver, times)):
        if path in excluded:
            continue
        if when is not None and ((start and when < start) or (end and when > end)):
            continue
        keep.append(i)
    keep = keep[:: max(1, int(every))]
    driver = [driver[i] for i in keep]
    times = [times[i] for i in keep]
    if image_is_series:
        image = driver
    else:
        image = [image_files[0]] * len(driver) if image_files else []

    driver_layer = series_layers[0] if not image_is_series and series_layers else None
    planned, gaps = [], {}
    for layer in layers:
        layer = dict(layer)
        if layer.get("source") == "series" and layer.get("series_files"):
            if driver_layer is not None and layer.get("id") == driver_layer.get("id"):
                # The layer frames follow
                layer["frame_files"] = list(driver)
                gaps[layer.get("id")] = [0.0 if t is not None else None for t in times]
            else:
                layer["frame_files"], gaps[layer.get("id")] = _nearest_files(
                    times, layer["series_files"], times_of(layer["series_files"])
                )
        planned.append(layer)
    return {
        "image_files": image,
        "times": times,
        "driver_files": driver,
        "layers": planned,
        "gaps": gaps,
    }


def _layers_from_contour_mode(options):
    """Turn the options of the former contour modes (contour_video_enabled,
    contour_mode A/B/C with contour_files / fixed_contour_file) into one
    contour layer, for callers that still use them."""
    if not options.get("contour_video_enabled") or options.get("contour_layers"):
        return
    from ..processing.contour_layers import new_contour_layer

    width = options.get("linewidth", 1.0)
    layer = new_contour_layer(
        0,
        label="Contours",
        level_type=options.get("level_type", "fraction"),
        pos_levels=options.get("pos_levels", [0.1, 0.3, 0.5, 0.7, 0.9]),
        neg_levels=options.get("neg_levels", [0.1, 0.3, 0.5, 0.7, 0.9]),
        pos_color=options.get("pos_color", "white"),
        neg_color=options.get("neg_color", "cyan"),
        pos_linewidth=width,
        neg_linewidth=width,
        stokes=options.get("stokes", "I"),
    )
    if options.get("contour_mode", 0) == 1:  # B: one fixed contour file
        layer.update(source="external", external_image=options.get("fixed_contour_file", ""))
    else:  # A, C: one contour file per frame
        layer.update(source="series", frame_files=list(options.get("contour_files", [])))
    options["contour_layers"] = [layer]
    options.setdefault("contour_options", {"show_legend": False})


# Quality presets: x264/VP9 constant rate factor (lower is better)
QUALITY_CRF = {"Low": 30, "Medium": 24, "High": 19, "Lossless": 0}


def _crf(quality):
    """CRF for a quality preset name, or for the former 1-10 scale."""
    if isinstance(quality, str):
        return QUALITY_CRF.get(quality, QUALITY_CRF["High"])
    return int(round(34 - 16 * (min(max(quality, 1), 10) - 1) / 9))  # 1 -> 34, 10 -> 18


@contextmanager
def video_writer(output_file, options):
    """The writer of a video's frames (``append_data(frame)``), closed at
    the end of the block."""
    writer = _new_writer(output_file, options)
    try:
        yield writer
        writer.close()
    except BaseException:
        # (imageio leaves its encoder running after an error, and makes a GIF that
        # could not be written once more each time that this is closed, or goes)
        getattr(getattr(writer, "instance", None), "images_to_write", []).clear()
        with suppress(Exception):
            writer.close()
        raise


def _new_writer(output_file, options):
    """The writer for the file's extension: .mp4/.avi and the like (H.264),
    .webm (VP9), .gif, or .png (frames as name_0001.png, name_0002.png, ...)."""
    fps = options.get("fps", 15)
    ext = os.path.splitext(output_file)[1].lower()
    crf = _crf(options.get("quality", "High"))
    if ext == ".png":
        return _PngFrames(output_file)
    if ext == ".gif":
        # imageio's Pillow GIF writer takes the frame time in ms (since 2.28;
        # the older GIF-PIL writer took fps). The file holds hundredths of a
        # second, and what shows it takes less than two for a tenth.
        major, minor = (int(part) for part in imageio.__version__.split(".")[:2])
        if (major, minor) >= (2, 28):
            return imageio.get_writer(
                output_file, format="GIF", duration=max(20, 1000 / fps), loop=0
            )
        return imageio.get_writer(output_file, format="GIF", fps=min(50, fps), subrectangles=True)
    if ext == ".webm":
        params = ["-crf", str(crf), "-b:v", "0"] + (["-lossless", "1"] if crf == 0 else [])
        return imageio.get_writer(
            output_file, format="FFMPEG", fps=fps, codec="libvpx-vp9", quality=None,
            pixelformat="yuv420p", macro_block_size=1, output_params=params,
        )
    if ext not in H264_EXTENSIONS:
        raise ValueError(f"no video format for {ext or 'a name without extension'}")
    # Lossless keeps full colour (yuv444p), which not every player can show
    return imageio.get_writer(
        output_file, format="FFMPEG", fps=fps, codec="libx264", quality=None,
        pixelformat="yuv444p" if crf == 0 else "yuv420p", macro_block_size=1,
        output_params=["-crf", str(crf)],
    )


class _PngFrames:
    """Writes each frame as a numbered PNG next to ``name.png``."""

    def __init__(self, output_file):
        self._output_file = output_file
        self._written = 0

    def append_data(self, frame):
        self._written += 1
        imageio.imwrite(png_frame(self._output_file, self._written), frame)

    def close(self):
        pass


class NothingToShow(ValueError):
    """No image of a video can be shown as chosen; the message says why."""


def _first_frame(files, options):
    """(path, FITS file, header) of the first image that can be shown: the
    frame size comes from it; those that can't are reported when drawn. Raises
    NothingToShow if none can."""
    problem = None
    for path in files:
        try:
            source = frame_file(path, options)
            header = fits_header(source)
            why = why_no_product(options.get("stokes", "I"), image_facts(header).stokes)
            if not why:
                if converts_unit(options):
                    unit_factor(path, options["unit"])
                return path, source, header
        except FrameError as e:
            why = str(e)
        except Exception as e:
            why = why_unreadable(path, e)
        problem = problem or f"{file_name(path)} {why}"
    raise NothingToShow(f"No image can be shown: {problem}." if problem else "There are no images.")


def prepare_video_options(files, options, executor=None, scan_progress=None):
    """Fill in ``options`` with what all frames of a video share: the frame
    count, the region (with even dimensions), the frame size, how times are
    written, and from one read of every frame (see _scan_frames; in
    ``executor``'s processes if given, telling ``scan_progress``) the global
    colour range, the line plot's curves and steady contour levels, unless
    ``options`` has them already. Used for the video and its preview, so the
    preview frame is the video frame. Returns ``options``.
    """
    _layers_from_contour_mode(options)
    options["total_frames"] = len(files)
    neighbours = options.pop("beside_files", None)  # (for _broken: they need not go to the workers with each frame)
    first = _by_worker(executor, _first_frame, files, options)
    header = first[-1]
    shape = header["NAXIS2"], header["NAXIS1"]

    if options.get("composite") and "composite_shared" not in options:
        found = _scan_frames(files, options, {"composite"}, executor, scan_progress)
        found = [one["composite"] for one in found if "composite" in one]
        options["composite_shared"] = shared_by_all(found, options, shape)

    try:
        settle_chosen(files, options, first)
    except FrameError as e:
        raise NothingToShow(f"{e.image} {e}.")
    if "region" in options["chosen"]:
        x_min, x_max, y_min, y_max = options["chosen"]["region"].box
        shape = y_max - y_min + 1, x_max - x_min + 1
        logger.info(f"Region: {shape[1]}x{shape[0]} pixels")

    # One frame size for the whole video, from the first image (or region)
    if "frame_size" not in options:
        keyed = options.get("composite") and options.get("colorbar", False)
        beside = options["composite_shared"]["beside"] if keyed else 0
        options["frame_size"] = frame_size(options, shape, beside)
        logger.info(f"Frame size: {options['frame_size'][0]}x{options['frame_size'][1]}")

    line_plot = line_plot_options(options)
    if options.get("timestamp") or line_plot:
        # (given when they are known already, e.g. from the headers on a server)
        options["frame_times"] = options.get("frame_times") or _by_worker(executor, file_times, files)
        options["time_tenths"] = has_tenths(options["frame_times"])

    # One read of every frame for the global range, the line plot and steady
    # contour levels, whichever are needed and not there yet
    needs = {need for need in scan_keys(files, options) if SCANS[need] not in options}
    later = []
    # (a composite has several images: the curves are of the one it is made round)
    labels = _curve_labels(line_plot, options, image_source(header)) if line_plot else []
    if line_plot and "curves" not in needs:
        options["light_curves"] = options["light_curves"].drawn_as(line_plot, labels)
    elif line_plot:
        curves = line_plot["curves"][:MAX_CURVES]
        # Inside-contour values with steady levels need those levels first
        if "levels" in needs:
            later = [
                k for k, c in enumerate(curves)
                if c.get("source") != "image" and c.get("area") == "contour"
            ]
        options["_line_plot"] = line_plot
        options["_curves_now"] = [k for k in range(len(curves)) if k not in later]

    if needs:
        logger.info(f"Reading all {len(files)} frames for: {', '.join(sorted(needs))}")
        results = _scan_frames(files, options, needs, executor, scan_progress)
        if "range" in needs:
            broken = _broken(files, results, options, neighbours, executor, scan_progress)
            options["global_range"] = _global_range(results, broken)
        if "levels" in needs:
            options["contour_level_scales"] = _steady_level_scales(
                options.get("contour_layers") or [], results, options["contour_level_mode"]
            )
        if "curves" in needs:
            options["light_curves"] = _light_curves(
                files, options, line_plot, labels, results, later, executor, scan_progress
            )

    return options


def _curve_values(i, path, data, header, options):
    """(values, units) of the line plot curves options["_curves_now"] in
    frame ``i`` (image ``path`` with ``data``, before any difference or
    filter); NaN for the other curves and where a value can't be had."""
    line_plot = options["_line_plot"]
    curves = line_plot["curves"][:MAX_CURVES]
    values, units = [np.nan] * len(curves), [""] * len(curves)
    layers = {layer.get("id"): layer for layer in options.get("contour_layers") or []}

    @lru_cache(maxsize=None)
    def part_of_image(area):
        """What the image has of the line plot's box, or of the region shown."""
        if area == "box":
            box = placed(options, "box", header)
            return box and cut_out(data, box)[0]
        return crop_region(data, options, header)[0]

    for k in options.get("_curves_now", range(len(curves))):
        curve = curves[k]
        quantity = curve.get("quantity", "max")
        try:
            if curve.get("source", "image") == "image":
                part, image_header = part_of_image(curve.get("area")), header
                if part is None:  # (there is no box)
                    continue
            else:
                layer = layers.get(curve.get("source"))
                if layer is None or not layer.get("enabled", True):
                    continue
                contours = _worker_frame_contours(options)
                part, image_header = contours.layer_data(layer, i, path, header, data, options)
                if part is None:
                    continue
                if curve.get("area") == "contour":
                    scale = (options.get("contour_level_scales") or {}).get(layer.get("id"))
                    positive, _ = frame_levels(layer, part, scale)
                    part = part[part >= positive[0]] if positive else part[:0]
            value = curve_value(part, quantity)
            if quantity == "sum":
                factor, unit = sum_scale(image_header)
                value *= factor
            else:
                unit = curve_unit(quantity, image_header)
            values[k], units[k] = value, unit
        except Exception as e:
            logger.warning(f"Line plot value {k + 1} of frame {i + 1}: {e}")
    return values, units


def _curve_labels(line_plot, options, own):
    """The names of the line plot's curves. ``own``: what the image is from,
    which is said where others are shown with it."""
    from ..processing.contour_layers import contour_layer_name

    names = {
        layer.get("id"): contour_layer_name(layer, "Image")
        for layer in options.get("contour_layers") or []
    }
    if options.get("composite") and own:
        names["image"] = own
    return [curve_label(curve, names) for curve in line_plot["curves"][:MAX_CURVES]]


def _light_curves(files, options, line_plot, labels, results, later, executor, progress):
    """The LightCurves of the line plot, its curves called ``labels``, from the
    frames' scan ``results``, reading the frames again for the curves ``later``
    (inside a contour, with steady levels just worked out)."""
    light_curves = LightCurves(line_plot, labels, options["frame_times"], len(files))
    for i, result in enumerate(results):
        if "curves" in result:
            light_curves.set_frame(i, *result["curves"], only=options["_curves_now"])
    if later:
        options["_curves_now"] = later
        for i, result in enumerate(_scan_frames(files, options, {"curves"}, executor, progress)):
            if "curves" in result:
                light_curves.set_frame(i, *result["curves"], only=later)
    for key in ("_curves_now", "_line_plot"):
        options.pop(key, None)
    return light_curves


def _steady_level_scales(layers, results, mode):
    """Layer id -> the peak / RMS all frames' levels are relative to: the
    first frame's (mode "first"), or over all frames (mode "all") the
    highest peak (fraction levels) or the median RMS (sigma levels)."""
    scales = {}
    for layer in layers:
        key = layer.get("id")
        values = [r["levels"][key] for r in results if key in r.get("levels", {})]
        values = [v for v in values if v is not None and np.isfinite(v)]
        if not values:
            continue
        if mode == "first":
            scales[key] = values[0]
        elif layer.get("level_type") == "sigma":
            scales[key] = float(np.median(values))
        else:
            scales[key] = float(max(values))
    return scales


def _convert_frames(files, options, progress_callback=None, status_callback=None, executor=None):
    """Convert the frames, and what their region was chosen on, to the video's
    coordinates, or export CASA images to FITS (also those of a difference,
    which are laid on converted frames as they are), up front, in parallel if
    allowed; the frames then read the copies. Frames that can't be converted
    are left for process_image to report. Returns False if cancelled through
    ``progress_callback``."""
    target = options.get("coordinates") or "native"
    chosen = chosen_images(options, files)
    paths = files_to_convert([*files, *chosen], options.get("difference_files") or [], target)
    if not paths:
        return True
    cache_dir = options.get("coordinate_cache")
    if target == "native":
        what = "Reading CASA images"
    else:
        what = f"Converting the images to {'Solar XY' if target == 'hpc' else 'RA/Dec'}"

    def done(count):
        if status_callback:
            status_callback(what, count, len(paths))
        return not progress_callback or progress_callback(0, len(files))

    if not done(0):
        return False
    if executor is not None:
        futures = [executor.submit(_convert_one, (p, target, cache_dir)) for p in paths]
        try:
            for count, future in enumerate(futures, 1):
                future.result()
                if not done(count):
                    return False
        finally:
            for future in futures:
                future.cancel()
    else:
        for count, path in enumerate(paths, 1):
            _convert_one((path, target, cache_dir))
            if not done(count):
                return False
    return True


def files_to_convert(files, others, target):
    """Those of the frame images ``files`` and of the images ``others`` they
    are compared with that _convert_one is for, each once."""
    if target != "native":
        return list(dict.fromkeys(files))
    return [path for path in dict.fromkeys([*files, *others]) if is_casa_image(path)]


def _convert_one(args):
    """Convert one frame image, or export a CASA image (target "native"), in
    a worker; failures are reported when the frame is drawn."""
    _quiet_warnings()
    path, target, cache_dir = args
    try:
        if target == "native":
            fits_image_path(path)
        else:
            converted_file(path, target, cache_dir, again=True)
    except Exception as e:
        logger.warning(f"{file_name(path)} {e}")


def create_video(
    files, output_file, options, progress_callback=None, problems=None, status_callback=None,
    frame_callback=None,
):
    """
    Create a video from a list of images.

    Parameters
    ----------
    files : list
        List of file paths to FITS files or CASA images, or of names of the
        planes of cubes (processing.planes.plane_path), one for each frame.
    output_file : str
        Output file path for the video.
    options : dict
        Dictionary of options:
        - stokes : Stokes product shown (I, Q, U, V, L, Lfrac, Vfrac, Q/I, RR...)
        - threshold, rms_box, sun_radius : where the ratios are given (see
          frame_data.load_frame_data)
        - coordinates : "native", "hpc" or "radec"
        - unit : "native", "k" or "jy"
        - subtract_background, radial_filter : as in the main window (see
          frame_data.drawn_data)
        - difference : "none", "running", "base" or "ratio", with
          difference_steps, difference_seconds and difference_base : see
          frame_difference.apply_difference
        - colormap : Matplotlib colormap name
        - stretch : linear, log, sqrt, power, arcsinh, zscale or histeq
        - gamma : of the power stretch
        - range_mode : 0: vmin to vmax; 1: each frame's own; 2: all frames'
        - vmin, vmax : the range of mode 0
        - lower_percentile, upper_percentile : what modes 1 and 2 span, of the
          part of the image that is shown
        - range_rule : for these in place of the percentiles, a rule of the main
          window ("minmax", "p1_99"...), found from the whole image; mode 2 then
          leaves out broken images, as that does
        - beside_files : of a few images of a folder, {path: (the one before it there,
          the one after it)}, which tell whether it is broken
        - region_enabled, x_min, x_max, y_min, y_max : only these pixels
          (inclusive) of the images
        - region_image : the image, a frame or not, whose pixels these are
          (without it the first); in Solar XY, and where the pixels are of
          another size, the others are shown at the same place on the Sun
        - track_rotation : the region moves with the Sun's rotation
        - timestamp, frame_number, filename : lines over the image
        - show_solar_disk, show_beam, show_grid, show_sun_grid, show_scale_bar
          (and solar_disk_style...), annotations, plot_settings, wcs_enabled
          (axes with coordinates), colorbar : as in the main window
        - contour_layers, contour_options, contour_level_mode : see
          processing.contour_layers and prepare_video_options
        - composite, composite_files, composite_gaps : each frame's image with
          others of its time in one picture, or as contours over it, see
          video.composite
        - line_plot : see lightcurve.default_line_plot
        - fps : frames per second
        - quality : Low, Medium, High or Lossless
        - width, height : frame size in pixels (0: from the other, or the
          longer side 1000)
        - fitted : one that is 0 is as long as the image needs with its axes, its
          colorbar and its title (else as the shape of the image has it, which
          leaves it smaller than the frame)
        - text_scale : how many times larger letters and lines are (1)
        - use_multiprocessing : draw frames in several processes
        - cpu_count : how many (default: number of cores - 1)
    progress_callback : callable, optional
        Callback function for progress updates. Takes two parameters:
        - current_frame : int, Current frame number
        - total_frames : int, Total number of frames
        Returns:
        - continue_processing : bool, Whether to continue processing
    problems : dict, optional
        Filled with what could not be drawn (see process_image), each
        message with the number of frames it applies to.
    status_callback : callable, optional
        Told what is being prepared before frames are drawn, such as
        converting the images to the video's coordinates, and that the
        file is being finished after them, as (text, done, total); 0, 0
        when how far it got is not known.
    frame_callback : callable, optional
        Given each frame that is written, as (its number from 0, rows of RGB
        pixels).

    Returns
    -------
    output_file : str or None
        Path to the created video file (``output_file``, with .mp4 added to
        a name without a video's extension), or None if progress_callback
        cancelled it. A video that is cancelled or fails leaves nothing
        behind, and an earlier one of that name as it was.
    """
    with conversion_cache(options) as options:
        return _create_video(
            files, output_file, options, progress_callback, problems, status_callback, frame_callback
        )


def _create_video(files, output_file, options, progress_callback, problems, status_callback, frame_callback):
    """create_video, with a folder for converted frames if needed."""
    start_time = time.time()
    try:
        # Call progress callback once at the beginning to indicate initialization
        if progress_callback:
            progress_callback(0, 1)  # This will trigger the UI to show initial progress

        if not files:
            raise ValueError("No input files provided")

        if not output_file:
            raise ValueError("No output file specified")

        output_file = with_extension(output_file)
        files, options = apply_difference(files, options)

        # One pool of worker processes converts, reads and renders the frames
        # (none: all here); render_in_worker renders even without
        # multiprocessing in a worker, whose matplotlib settings are the
        # defaults, not those of the app (whose theme changes them)
        num_cores = options.get("cpu_count", max(1, cpu_count() - 1))
        parallel = options.get("use_multiprocessing", False) and num_cores > 1 and len(files) > 1
        workers = num_cores if parallel else (1 if options.get("render_in_worker") else 0)
        options = dict(options, video_id=f"{os.getpid()}-{time.time()}")
        staged = StagedFiles(output_file)
        try:
            executor = (
                process_pool_executor(workers, preload=["solar_radio_image_viewer.video.creator"])
                if workers
                else None
            )
            with full_disk_told(output_file):  # (FFmpeg says no more than that it ended)
                try:
                    _render_video(
                        files, staged.path, options, progress_callback, problems, status_callback,
                        frame_callback, executor, workers,
                    )
                finally:
                    if executor is not None:
                        executor.shutdown(wait=True, cancel_futures=True)
                staged.put_in_place()
        finally:
            staged.discard()
        logger.info(f"Video created: {output_file} in {time.time() - start_time:.2f}s")
        return output_file

    except _Cancelled:
        logger.info("Video creation cancelled by user")
        return None
    except Exception as e:
        logger.error(f"Error creating video: {e}")
        raise


def _render_video(
    files, output_file, options, progress_callback, problems, status_callback, frame_callback, executor, workers
):
    """Draw the frames, with the worker pool ``executor`` if there is one,
    and write the video's files. Raises _Cancelled."""
    if not _convert_frames(files, options, progress_callback, status_callback, executor):
        raise _Cancelled()

    def scan_progress(done, total):
        if status_callback:
            status_callback("Reading the images", done, total)
        return not progress_callback or progress_callback(0, total)

    options = prepare_video_options(files, options, executor, scan_progress)
    total_frames = options["total_frames"]
    logger.info(f"Creating video from {total_frames} files...")

    # Contour drawing (worker processes make their own)
    frame_contours = make_frame_contours(options)

    # Calculate global stats if needed
    global_stats = calculate_global_stats(files, options)

    # Render and write the frames in order, one at a time
    render_start = time.time()
    written = shown = 0
    why_not = None  # the first reason why a frame is an error frame
    frames = _frames_in_order(
        files, options, global_stats, frame_contours, executor, max(workers, 1)
    )
    try:
        with video_writer(output_file, options) as writer:
            for i, frame, frame_problems in frames:
                missing = [m[len(NOT_SHOWN):] for m in frame_problems if m.startswith(NOT_SHOWN)]
                for message in frame_problems:
                    if problems is not None:
                        problems[message] = problems.get(message, 0) + 1
                if frame is not None:
                    writer.append_data(ensure_even_dimensions(frame))
                    if frame_callback:
                        frame_callback(i, frame)
                    written += 1
                    shown += not missing
                    why_not = why_not or (missing[0] if missing else None)
                else:
                    logger.warning(f"Could not process frame {i} ({files[i]})")
                if progress_callback and not progress_callback(i + 1, total_frames):
                    raise _Cancelled()
            if not written:
                raise RuntimeError("no frame could be drawn")
            if not shown:
                raise NothingToShow(f"None of the frames can be shown: {why_not}")
            # Closing the writer can take as long as a good many frames
            if status_callback:
                status_callback("Finishing the file", 0, 0)
    finally:
        frames.close()
    check_video(output_file, written)

    render_time = time.time() - render_start
    logger.info(
        f"Rendered {written} of {total_frames} frames in {render_time:.2f}s "
        f"({total_frames / render_time if render_time > 0 else 0:.2f} frames/sec)"
    )

    # The line plot's values, next to the video
    line_plot = line_plot_options(options)
    if line_plot and line_plot.get("csv") and options.get("light_curves") is not None:
        options["light_curves"].write_csv(lightcurve_csv_path(output_file), files)


def main(argv=None):
    """Command line:
    python -m solar_radio_image_viewer.video.creator OUTPUT FILE.fits [FILE.fits ...]
    python -m solar_radio_image_viewer.video.creator --preset SETTINGS.json OUTPUT
    (settings saved in the window Save video make the same video)
    """
    import argparse
    import json

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    _quiet_warnings()

    parser = argparse.ArgumentParser(
        prog="python -m solar_radio_image_viewer.video.creator",
        description="Make a video from FITS images.",
    )
    parser.add_argument("--preset", help="settings saved in the window Save video")
    parser.add_argument("output", help="video file (.mp4, .webm, .gif, .avi or .png frames)")
    parser.add_argument("files", nargs="*", help="FITS images, one per frame")
    args = parser.parse_args(argv)

    if args.preset:
        try:
            with open(args.preset) as f:
                preset = json.load(f)
            video = preset.get("video")
        except (OSError, ValueError, AttributeError) as e:
            parser.error(f"cannot read the preset: {e}")
        if not video:
            parser.error("the preset has no frames (its settings had a problem when saved)")
        if video.get("server"):
            parser.error(
                f"the preset's images are on {video['server']}: make this video in the "
                "window Save video (it fetches them)"
            )
        # (the first 1.4 said beside the options which image the region is of, and the box with it)
        files, options = video["files"], {"region_image": preset.get("region_image"), **video["options"]}
        if options.get("line_plot"):
            options["line_plot"] = {"box_image": options["region_image"], **options["line_plot"]}
        if args.files:
            parser.error("give either --preset or files, not both")
    elif args.files:
        files = sorted(args.files, key=name_sort_key)
        options = {"width": 0, "height": 0, "fps": 10, "timestamp": True, "colorbar": True}
    else:
        parser.error("give FITS files or --preset")
    problems = {}
    try:
        created = create_video(files, args.output, options, problems=problems)
    except (OSError, ValueError) as e:  # (no image can be shown, no place to write...)
        parser.exit(1, f"No video: {e}\n")
    for message, count in problems.items():
        print(f"Warning: {message} ({count} of {len(files)} frames)")
    return 0 if created else 1


if __name__ == "__main__":
    import sys

    sys.exit(main())
