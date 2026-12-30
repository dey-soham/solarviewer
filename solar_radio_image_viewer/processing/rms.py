"""
Noise (RMS) estimation and masking pixels far from the Sun.

Planes are indexed [x, y]; a noise box is (x1, x2, y1, y2) in those pixels.
"""

import numpy as np

from .dependencies import IA
from .fits_io import readable_image_path
from .image_data import default_rms_box
from .image_meta import axis_degrees, casa_obs_time, header_frame, header_of_record, pixel_steps, sky_axes
from .regions import statistics
from .stokes import casa_stokes_labels, plane_index, rms_in_box

MIN_BOX_PIXELS = 25  # a noise box with fewer measured pixels than this is not used
# Of calm_noise: along a side as many parts, of at least so many pixels; of
# them this percentile
PARTS, MIN_SIDE, CALMEST = 24, 5, 5
# The mean of the values in a noise box is at most this many times as high as they
# are apart, or they are no noise: about 0 for a map of a Stokes parameter, 2 to 3
# for one of a polarized intensity, which is never below zero
ABOVE_ZERO = 5


def estimate_rms_near_Sun(imagename, stokes="I", box=(0, 200, 0, 130)):
    """RMS of the ``stokes`` plane (first channel) of an image inside ``box``.

    Reads only that plane, found by its Stokes label.
    """
    ia_tool = IA()
    ia_tool.open(readable_image_path(imagename))
    try:
        dimension_names = [str(name) for name in ia_tool.summary()["axisnames"]]
        shape = [int(n) for n in ia_tool.shape()]
        x_idx, y_idx = sky_axes(dimension_names)

        blc = [0] * len(shape)
        trc = [n - 1 if axis in (x_idx, y_idx) else 0 for axis, n in enumerate(shape)]
        if "Stokes" in dimension_names:
            stokes_idx = dimension_names.index("Stokes")
            labels = casa_stokes_labels(ia_tool.coordsys())
            blc[stokes_idx] = trc[stokes_idx] = plane_index(labels, stokes)
        else:
            plane_index(None, stokes)  # only Stokes I without a Stokes axis
        chunk = ia_tool.getchunk(blc=blc, trc=trc)
    finally:
        ia_tool.close()

    plane = chunk[
        tuple(slice(None) if axis in (x_idx, y_idx) else 0 for axis in range(len(shape)))
    ]
    return rms_in_box(plane, box)


def _edge_bands(shape):
    """Bands along the four edges of an image indexed [x, y], as
    [x1, x2, y1, y2]: the bottom one is the box a new image gets, then the
    top, left and right."""
    nx, ny = shape
    return [
        ("bottom band", default_rms_box(shape)),
        ("top band", [int(0.05 * nx), int(0.95 * nx), int(0.80 * ny), int(0.98 * ny)]),
        ("left band", [int(0.02 * nx), int(0.20 * nx), int(0.05 * ny), int(0.95 * ny)]),
        ("right band", [int(0.80 * nx), int(0.98 * nx), int(0.05 * ny), int(0.95 * ny)]),
    ]


def _measured(data, box):
    x1, x2, y1, y2 = (int(v) for v in box)
    return int(np.isfinite(data[max(x1, 0) : max(x2, 0), max(y1, 0) : max(y2, 0)]).sum())


def noise_box(data, rms_box):
    """The box to measure the noise in, and a note when it is not the one
    asked for: ``rms_box`` when it holds at least MIN_BOX_PIXELS measured
    pixels; else the edge band holding the most (an image turned north up
    or a coronagraph's mask can leave the asked-for box blank); else
    (None, note)."""
    if _measured(data, rms_box) >= MIN_BOX_PIXELS:
        return list(rms_box), ""
    name, band = max(_edge_bands(data.shape), key=lambda item: _measured(data, item[1]))
    if _measured(data, band) >= MIN_BOX_PIXELS:
        return band, f"the set box has too few measured pixels: measured in the {name}"
    return None, "no measured pixels near the edges"


def edge_noise(data):
    """The noise of an image [x, y] that nobody set a box for: the RMS in the
    quietest of the bands along its edges, as a burst may lie in one of them.
    0 without measured pixels there."""
    bands = []
    for _, (x1, x2, y1, y2) in _edge_bands(data.shape):
        # (some of the pixels of a large image say it as well as all)
        step = max(1, int(np.sqrt((x2 - x1) * (y2 - y1) / 2e5)))
        band = data[x1:x2:step, y1:y2:step]
        bands.append(band[np.isfinite(band) & (band != 0)])  # (0 fills what was cut off)
    most = max(band.size for band in bands)
    if most < MIN_BOX_PIXELS:
        return 0.0
    # (nor does one count that is nearly blank, as an image turned north up leaves it)
    return float(min(np.sqrt(np.mean(np.square(band, dtype=float))) for band in bands if band.size > most / 2))


def calm_noise(data):
    """The noise of an image [x, y] whose values reach to its edges and are
    hardly ever below zero, as those of an image of light do (EUV, white
    light): how much they differ from one another in the calmest of its small
    parts. 0 if in none they do."""
    step = max(1, int(np.sqrt(data.size / 1e6)))  # (some of a large image's pixels say it as well)
    data = data[::step, ::step]
    size = max(MIN_SIDE, min(data.shape) // PARTS)
    nx, ny = (n // size for n in data.shape)
    parts = data[: nx * size, : ny * size].reshape(nx, size, ny, size).swapaxes(1, 2).reshape(nx * ny, size * size)
    apart = parts[np.isfinite(parts).all(axis=1)].std(axis=1, dtype=float)
    apart = apart[apart > 0]  # (one value fills what a disk hides, or the corners)
    return float(np.percentile(apart, CALMEST)) if apart.size else 0.0


def least_noise(data, rms_box):
    """The noise of a radio image [x, y]: the RMS where noise_box has it, NaN if
    that is nowhere. Where the Sun fills the field there is no empty sky in it:
    the values there lie far above zero, and it is the calm_noise."""
    box, _note = noise_box(data, rms_box)
    if box is None:
        return np.nan
    found, _count = statistics(data[box[0] : box[1], box[2] : box[3]])
    return calm_noise(data) if found["Mean"] > ABOVE_ZERO * found["Std dev"] else found["RMS"]


def sun_pixel(csys, shape, header=None):
    """Pixel (x, y) of the Sun's centre in an image with coordinate system
    ``csys`` and [x, y] ``shape``, or None if it is not inside the image (or
    cannot be worked out). The ``header`` of a FITS file says what CASA's
    ``csys`` of it does not: that it is in Solar X/Y (the axes HPLN and HPLT
    are Right Ascension and Declination there), and its time, wherever it
    writes that (CASA knows DATE-OBS alone)."""
    try:
        world = list(csys.referencevalue()["numeric"])
        if header_frame(header or {}) == "solar" or "SOLAR-X" in [str(name) for name in csys.names()]:
            world[0] = world[1] = 0.0  # helioprojective: the Sun is the origin
        else:
            from ..coordinates.observer import image_time, radec_of, sun_axes

            obs_time = casa_obs_time(csys.epoch()) if header is None else image_time(header)
            if obs_time is None:
                return None
            sun = sun_axes(None, header or header_of_record(csys.torecord()), obs_time)[0]
            world[:2] = (v / unit for v, unit in zip(radec_of(sun), axis_degrees(csys)))
        x, y = csys.topixel(world)["numeric"][:2]
    except Exception:
        return None
    if 0 <= x < shape[0] and 0 <= y < shape[1]:
        return float(x), float(y)
    return None


def remove_pixels_away_from_sun(pix, csys, radius_arcmin=55, header=None):
    """``pix`` ([x, y]) with every pixel further than ``radius_arcmin`` from
    the Sun's centre blank (NaN); from the image's centre when the Sun is not
    in the image. Blank, not 0: a 0 is a value (0 degrees is a polarization
    angle, and a 0 counts in a mean). An array of floats is changed in place
    and returned; one of whole numbers, which cannot hold a NaN, is returned
    as a copy in floats. ``header``: see sun_pixel."""
    # Around the Sun; around the image centre when the Sun is not in the image
    centre = sun_pixel(csys, pix.shape, header)
    cx, cy = centre if centre is not None else (pix.shape[0] / 2, pix.shape[1] / 2)
    x, y = np.ogrid[: pix.shape[0], : pix.shape[1]]
    # On the sky the circle is round, whatever the shape and the turn of the pixels
    steps = pixel_steps(csys) * 60
    (along_x, both), (_, along_y) = steps.T @ steps
    away = along_x * (x - cx) ** 2 + along_y * (y - cy) ** 2
    if abs(both) > 1e-9 * (along_x + along_y):  # (pixels that are not rectangles)
        away = away + 2 * both * (x - cx) * (y - cy)
    if pix.dtype.kind not in "fc":
        pix = pix.astype(float)
    pix[away > radius_arcmin**2] = np.nan
    return pix
