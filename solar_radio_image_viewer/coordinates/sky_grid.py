"""
Resampling an image onto the pixels of another one on the sky.

The conversions between RA/Dec and helioprojective coordinates
(helioprojective.py) give an image the pixels of a new one with the north of
its new frame up. RA/Dec and Solar X/Y are both directions as one observer
sees them, so the one frame is the other one turned: ``turn`` here, a 3 x 3
matrix (observer.solar_axes). All the rest is what the header says of the old
pixels: their size and unit, a turn or a mirroring of their own (CROTA2, a PC
or a CD matrix) and the projection. astropy reads that, so that a pixel lands
where its header puts it, whichever way it is written.
"""

import re
import warnings
from concurrent.futures import ThreadPoolExecutor

import numpy as np

# The mapping between two images is so smooth that it is worked out for one
# pixel in this many, each way, and interpolated between those
MAP_STEP = 16
# Rows of the new image made at once, and by how many threads (scipy lets go
# of Python's lock)
BLOCK_ROWS = 256
THREADS = 4
# How some headers write the units of the sky axes, which astropy does not read
# ("ARCSEC" of LASCO is read in small letters)
_UNITS = {"arcsecs": "arcsec", "arcseconds": "arcsec", "degree": "deg", "degrees": "deg"}
# What a header says of the axes of an image
_COORDINATES = re.compile(
    r"(WCSAXES|(NAXIS|CTYPE|CRPIX|CRVAL|CDELT|CUNIT|CROTA)\d*|(PC|CD|PV)\d+_\d+|(PC|CD)\d{6}"
    r"|LONPOLE|LATPOLE|RADESYS|RADECSYS|EQUINOX|EPOCH)$"
)


def sky_wcs(header):
    """The first two axes of an image as an astropy WCS in degrees.

    ``header`` may be a plain dict: only what it says of the axes is read
    (all of it takes astropy several times as long). SOLAR-X and SOLAR-Y,
    which are plain numbers to astropy, are read as helioprojective. A sky
    axis without a unit is in degrees, as FITS has it, but in arcseconds in a
    solar image, as those that leave it out are. Raises ValueError for an
    image without sky coordinates."""
    from astropy.io import fits
    from astropy.wcs import WCS, FITSFixedWarning

    header = fits.Header([(key, value) for key, value in header.items() if _COORDINATES.match(key)])
    for key in ("RADESYS", "RADECSYS"):
        if str(header.get(key)).strip().upper() == "B1950":  # (as some call what the standard has as FK4)
            header[key] = "FK4"
    for axis, solar in ((1, "HPLN-TAN"), (2, "HPLT-TAN")):
        name = str(header.get(f"CTYPE{axis}", "")).strip().upper()
        unit = str(header.get(f"CUNIT{axis}", "")).strip().lower()
        unit = _UNITS.get(unit, unit)
        if unit in ("arcsec", "deg"):
            header[f"CUNIT{axis}"] = unit
        if name.startswith("SOLAR"):
            header[f"CTYPE{axis}"] = solar
        elif not name.startswith(("HPLN", "HPLT")):
            continue
        if not str(header.get(f"CUNIT{axis}", "")).strip():
            header[f"CUNIT{axis}"] = "arcsec"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FITSFixedWarning)
        wcs = WCS(header, naxis=2)
    if not wcs.has_celestial:
        raise ValueError("The image has no sky coordinates")
    return wcs


def turned(lon, lat, turn):
    """The position (degrees) in the frame ``turn`` makes of the one of
    (lon, lat), the longitude within 180 degrees of 0."""
    lon, lat = np.deg2rad(lon), np.deg2rad(lat)
    x, y, z = np.tensordot(turn, [np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], 1)
    return np.rad2deg(np.arctan2(y, x)), np.rad2deg(np.arctan2(z, np.hypot(x, y)))


def _between(source, target, turn):
    """Where pixels of the image of ``source`` are in the image of
    ``target``: a function of arrays x and y, giving the same (NaN off the
    sky). ``turn`` makes a direction in the frame of ``target`` of one in the
    frame of ``source``."""

    def place(x, y):
        world = source.wcs_pix2world(np.column_stack([np.ravel(x), np.ravel(y)]), 0)
        lon, lat = turned(world[:, source.wcs.lng], world[:, source.wcs.lat], turn)
        world[:, target.wcs.lng], world[:, target.wcs.lat] = lon, lat
        pixels = target.wcs_world2pix(world, 0)
        return pixels[:, 0].reshape(np.shape(x)), pixels[:, 1].reshape(np.shape(x))

    return place


def north_up(source, shape, turn, ctype, reference):
    """The WCS and the [y, x] shape of a new image with north up that holds
    the whole of an image (of ``shape``, with the WCS ``source``), the middle
    of the one on the middle of the other, and square pixels as fine as its.

    ``ctype`` names the axes, ``reference`` is the position (degrees) of the
    reference pixel, and ``turn`` makes a direction in the new frame of one
    in the old."""
    from astropy.wcs import WCS
    from astropy.wcs.utils import proj_plane_pixel_scales

    step = float(min(proj_plane_pixel_scales(source)))
    target = WCS(naxis=2)
    target.wcs.ctype = ctype
    target.wcs.cunit = "deg", "deg"
    target.wcs.crval = reference
    target.wcs.crpix = 1.0, 1.0
    # (RA grows to the left, Solar X to the right)
    target.wcs.cdelt = (-step if ctype[0].startswith("RA") else step), step
    target.wcs.set()

    height, width = shape
    x, y = (width - 1) / 2, (height - 1) / 2
    (x, right_x, up_x), (y, right_y, up_y) = _between(source, target, turn)(
        np.array([x, x + 1, x]), np.array([y, y, y + 1])
    )
    if not np.isfinite([x, y, right_x, right_y, up_x, up_y]).all():
        raise ValueError("The middle of the image is not on the sky")
    # (a hair less, for an image that is north up already to keep its size)
    new_width = int(np.ceil(abs(right_x - x) * width + abs(up_x - x) * height - 1e-3))
    new_height = int(np.ceil(abs(right_y - y) * width + abs(up_y - y) * height - 1e-3))
    target.wcs.crpix = (new_width - 1) / 2 - x + 1, (new_height - 1) / 2 - y + 1
    target.wcs.set()
    return target, (new_height, new_width)


def _without_blanks(plane):
    """``plane`` as floats with its blank pixels filled, and where they are
    (None without any). Filled with the nearest value: a spline through a
    jump to 0 would ripple into the image."""
    from scipy.ndimage import distance_transform_edt

    plane = plane.astype(np.result_type(plane.dtype, np.float32))
    blank = ~np.isfinite(plane)
    if not blank.any():
        return plane, None
    if not blank.all():
        plane = plane[tuple(distance_transform_edt(blank, return_distances=False, return_indices=True))]
    return plane, blank


def resample(planes, source, target, turn, shape):
    """``planes`` (a list of [y, x] arrays) of the image with the WCS
    ``source`` on the pixels of an image of ``shape`` with the WCS
    ``target``, whose frame ``turn`` makes of the source's.

    The values are interpolated with cubic splines, and kept within those the
    plane has. A new pixel is blank (NaN) where its middle is on no pixel of
    the old image or on a blank one."""
    from scipy.interpolate import RectBivariateSpline
    from scipy.ndimage import map_coordinates, spline_filter

    place = _between(target, source, np.transpose(turn))
    height, width = np.shape(planes[0])
    columns = np.arange(shape[1])
    nodes_y, nodes_x = (np.linspace(-1, n, max(4, n // MAP_STEP)) for n in shape)
    coarse = place(*np.meshgrid(nodes_x, nodes_y))
    if np.isfinite(coarse).all():
        splines = [RectBivariateSpline(nodes_y, nodes_x, values) for values in coarse]

        def positions(rows):
            return [spline(rows, columns) for spline in splines]

    else:  # (part of the new image is off the sky)

        def positions(rows):
            return place(*np.meshgrid(columns, rows))

    prepared, resampled = [], []
    for plane in planes:
        plane, blank = _without_blanks(plane)
        resampled.append(np.full(shape, np.nan, plane.dtype))
        if blank is None or not blank.all():
            coefficients = spline_filter(plane, 3, output=plane.dtype, mode="mirror")
            prepared.append((coefficients, plane.min(), plane.max(), blank, resampled[-1]))

    def fill(first):
        rows = np.arange(first, min(first + BLOCK_ROWS, shape[0]))
        x, y = positions(rows)
        on_image = (x > -0.5) & (x < width - 0.5) & (y > -0.5) & (y < height - 0.5)
        x, y = x[on_image], y[on_image]
        if not x.size:
            return
        # (a position on the very edge must not round to the pixel past it)
        nearest = np.rint(y).astype(int).clip(0, height - 1), np.rint(x).astype(int).clip(0, width - 1)
        for coefficients, lowest, highest, blank, new in prepared:
            values = map_coordinates(
                coefficients, (y, x), order=3, prefilter=False, mode="mirror", output=new.dtype
            )
            np.clip(values, lowest, highest, out=values)
            if blank is not None:
                values[blank[nearest]] = np.nan
            new[first : first + BLOCK_ROWS][on_image] = values

    with ThreadPoolExecutor(THREADS) as pool:
        list(pool.map(fill, range(0, shape[0], BLOCK_ROWS)))
    return resampled


def trimmed(planes, wcs):
    """``planes`` without the rows and columns round them that are blank in
    all of them, and ``wcs`` as it is for those."""
    seen = np.any([np.isfinite(plane) for plane in planes], axis=0)
    rows, columns = np.flatnonzero(seen.any(axis=1)), np.flatnonzero(seen.any(axis=0))
    if not rows.size:
        raise ValueError("Every pixel of the image is blank")
    bottom, top, left, right = rows[0], rows[-1] + 1, columns[0], columns[-1] + 1
    wcs = wcs.deepcopy()
    wcs.wcs.crpix = wcs.wcs.crpix - [left, bottom]
    wcs.wcs.set()
    return [plane[bottom:top, left:right] for plane in planes], wcs
