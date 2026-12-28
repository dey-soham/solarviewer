"""
The image of a frame: its Stokes product in the video's coordinates and unit,
and what is drawn of it, which is what the main window draws of it (less the
background it carries, radially filtered).

Planes here have rows = y, as frames draw them. No Qt: frames are read in
worker processes.
"""

import logging
import math
from typing import NamedTuple

import numpy as np

from ..processing.fits_io import fits_image_path
from ..processing.image_meta import fits_header, flux_scale
from ..processing.radial_filter import MODES, apply
from ..processing.planes import cube_of
from ..processing.stokes import (
    SUN_RADIUS_ARCMIN,
    fits_stokes_axis,
    fits_stokes_labels,
    missing_planes,
    offered_planes,
    product_unit,
    read_planes,
    stokes_product,
    unit_name,
    uses_rms,
)
from ..ui.product_names import product_words
from .coordinates import FrameError, coordinate_type, frame_file, why_unreadable

logger = logging.getLogger(__name__)

# The numerator of a ratio reaches this many times the RMS where it is shown
THRESHOLD = 10

# The units a video can be in: the images' own, or converted as the main
# window's Jy/beam | K control converts them
UNITS = {"native": "As in the images", "k": "K", "jy": "Jy/beam"}


class ImageFacts(NamedTuple):
    """What there is in an image, which decides which settings mean something
    for it."""

    stokes: tuple  # the planes it offers ("I", "V", "RR"...)
    coordinates: str  # see coordinate_type
    unit: str
    background: bool  # it carries the background to take from it (BKGEXT)


def image_header(path):
    """The header of image ``path``, read from its FITS export for a CASA
    image."""
    return fits_header(fits_image_path(path))


def image_facts(header):
    """The ImageFacts of an image with ``header``."""
    return ImageFacts(
        tuple(offered_planes(fits_stokes_labels(header)) or ["I"]),
        coordinate_type(header),
        unit_name(header.get("BUNIT")),
        bool(str(header.get("BKGEXT", "") or "").strip()),
    )


def why_no_product(stokes, available):
    """Why an image offering the planes ``available`` has no ``stokes``
    product, as a FrameError says it; "" if it has."""
    missing = missing_planes(stokes, available)
    if not missing:
        return ""
    only = f"(only {', '.join(available)})"
    if missing == [stokes]:
        return f"has no Stokes {stokes} plane {only}"
    return f"has no Stokes {' or '.join(missing)} plane {only}, which {product_words(stokes)} is made from"


def why_no_unit(unit, own):
    """Why an image in the unit ``own`` cannot be shown in ``unit`` (of
    UNITS), as a FrameError says it; "" if it can."""
    if unit == "native" or flux_scale(own):
        return ""
    if own:
        return f"is in {own}, which cannot be converted to {UNITS[unit]}"
    return f"does not say its unit, so it cannot be converted to {UNITS[unit]}"


def converts_unit(options):
    """Whether a video's images are to be in another unit than their own (the
    ratios and the angle have none)."""
    return (options.get("unit") or "native") != "native" and not uses_rms(options.get("stokes", "I"))


def unit_factor(path, unit):
    """What the values of image ``path`` are multiplied by to be in ``unit``
    ("k" or "jy"), and that unit as it is written."""
    from ..processing import maps

    # (the file's own header: a converted copy lacks the frequency)
    source, (cube, plane) = fits_image_path(path), cube_of(path)
    header = fits_header(source)
    own = unit_name(header.get("BUNIT"))
    why = why_no_unit(unit, own)
    if why:
        raise FrameError(why)
    if flux_scale(own) == unit:
        return 1.0, own
    try:
        # (all planes of a cube by one factor, as in the main window)
        factor = maps.unit_factor(source, header, UNITS[unit], None if plane is None else cube)
    except ValueError as reason:
        raise FrameError(f"cannot be converted to {UNITS[unit]} ({reason})")
    return factor, UNITS[unit]


def unit_apart(path, _options, before, after):
    """What the values of image ``path`` in the unit ``before`` (of UNITS) are multiplied
    by to be in the unit ``after``."""
    own, now = (1.0 if unit == "native" else unit_factor(path, unit)[0] for unit in (before, after))
    return now / own


def load_frame_data(path, options, source=None):
    """(plane, header) of frame image ``path``: the Stokes product
    options["stokes"] in the video's coordinates and unit (options
    "coordinates" and "unit"). The header's BUNIT is the plane's unit.
    Raises FrameError, saying why there is none. ``source``: the file to read
    in its place, where it was laid on the pixels of another image.

    The ratios and the angle are the main window's: given where they reach
    options["threshold"] times the RMS in options["rms_box"] (None: its box
    for a newly opened image) and within options["sun_radius"] arcminutes of
    the Sun, and blank elsewhere.
    """
    source = source or frame_file(path, options)
    stokes = options.get("stokes", "I")
    try:
        header = fits_header(source)
        why = why_no_product(stokes, image_facts(header).stokes)
        if why:
            raise FrameError(why)
        read = _read_ratio if uses_rms(stokes) else _read_planes
        plane = read(source, header, stokes, options)
        unit = product_unit(stokes, header.get("BUNIT"))
        if converts_unit(options):
            factor, unit = unit_factor(path, options["unit"])
            plane = plane * plane.dtype.type(factor)
    except FrameError:
        raise
    except Exception as e:
        raise FrameError(why_unreadable(source, e))
    header["BUNIT"] = unit
    return plane, header


def _read_planes(source, header, stokes, options):
    """A plane of the file, or L from two of them: the first channel, in the
    file's precision."""
    from astropy.io import fits

    labels, axis = fits_stokes_labels(header), fits_stokes_axis(header)
    with fits.open(source) as hdul:
        data = hdul[0].data
        if data is None or data.ndim < 2:
            raise FrameError("has no pixels")

        def read_plane(index):
            # (numpy's axes are the file's reversed)
            where = [0] * (data.ndim - 2)
            if index is not None:
                where[data.ndim - axis] = index
            plane = data[tuple(where)]
            return np.array(plane, dtype=np.result_type(plane.dtype.newbyteorder("="), np.float32))

        planes = read_planes(labels, stokes, read_plane)
    return stokes_product(stokes, planes, 0, None)


def _read_ratio(source, header, stokes, options):
    """A ratio or the angle, read as the main window reads it."""
    from ..processing.image_data import default_rms_box, read_image

    box = options.get("rms_box") or default_rms_box((header["NAXIS1"], header["NAXIS2"]))
    read = read_image(
        source,
        stokes,
        float(options.get("threshold", THRESHOLD)),
        tuple(box),
        target_size=0,
        sun_radius=float(options.get("sun_radius", SUN_RADIUS_ARCMIN)),
    )
    return read.pix.T


def why_blank(stokes, options):
    """What is said of an image whose ``stokes`` product has no values."""
    if uses_rms(stokes):
        threshold = options.get("threshold", THRESHOLD)
        return f"has nothing above the threshold ({threshold:g} σ) for {product_words(stokes)}"
    return "is blank"


def drawn_data(path, options, data, header, report=None):
    """(what is drawn of frame image ``path``, its unit). ``data`` is the
    plane read and ``header`` its header (see load_frame_data): drawn is that
    less the background the image carries (options["subtract_background"]),
    normalised radially (options["radial_filter"], see processing.
    radial_filter), as the main window does it. ``report(message)`` hears of
    an image without a background."""
    unit = header.get("BUNIT", "")
    if options.get("subtract_background"):
        from ..processing.image_data import read_background

        background = read_background(frame_file(path, options))
        if background is not None and background.T.shape == data.shape:
            if converts_unit(options):
                background = background * unit_factor(path, options["unit"])[0]
            data = (data - background.T).astype(np.float32)
            unit = f"{unit} less background".strip()
        elif report:
            report("Background not subtracted: the image carries none")
    mode = options.get("radial_filter") or "off"
    if mode != "off":
        # (the filter's arrays are x first)
        data = apply(data.T, mode, _filter_centre(path, header, data.shape)).T
        unit = MODES[mode][1]
    return data, unit


def _filter_centre(path, header, shape):
    """(x, y) that the rings of the radial filter are around, in pixels: the
    Sun, where the solar disk is drawn. Where that is not known, or far from
    the image (one of another source), the reference pixel; the middle if
    that is off the image."""
    from .overlays import solar_disk_pixels

    rows, columns = shape
    middle = (columns - 1) / 2, (rows - 1) / 2
    try:
        sun = solar_disk_pixels(header, path)[:2]
    except Exception as e:  # (no coordinates, or no time)
        logger.debug(f"{path}: the radial filter does not know where the Sun is: {e}")
    else:
        if math.dist(sun, middle) < 3 * math.hypot(columns, rows):
            return sun
    try:
        x, y = float(header["CRPIX1"]) - 1, float(header["CRPIX2"]) - 1
    except (KeyError, TypeError, ValueError):
        return middle
    return (x, y) if 0 <= x < columns and 0 <= y < rows else middle
