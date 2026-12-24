"""
An image as a FITS file, whole or a part of it: one Stokes plane, the product
shown, the pixels in a region.

For the worker process (reading and writing take a while), so no Qt here.
"""

import gzip
import re
import shutil

import numpy as np

from .fits_io import as_fits, export_casa_image, fits_image_path, is_casa_image, is_fits
from .image_meta import header_frequency
from .stokes import (
    FITS_STOKES_CODES,
    fits_stokes_axis,
    fits_stokes_labels,
    product_unit,
    read_planes,
)

# How the values of the file read were stored, and their extremes: not so in
# one written from the values
STORAGE_KEYS = ("BSCALE", "BZERO", "BLANK", "DATAMIN", "DATAMAX")


def take_stokes(header, data, stokes):
    """The image with its ``stokes`` plane alone, all its channels: its FITS
    (header, data). Raises StokesUnavailable if it has no such plane, and
    cannot make it as I is made from RR and LL."""
    labels, axis = fits_stokes_labels(header), fits_stokes_axis(header)
    if axis is None:
        return header.copy(), read_planes(labels, stokes, lambda _index: data)[stokes]
    along = data.ndim - axis
    plane = read_planes(labels, stokes, lambda index: np.take(data, [index], axis=along))[stokes]
    header = header.copy()
    header[f"CRVAL{axis}"] = float(next(code for code, label in FITS_STOKES_CODES.items() if label == stokes))
    header[f"CRPIX{axis}"] = header[f"CDELT{axis}"] = 1.0
    header[f"NAXIS{axis}"] = 1
    return header, plane


def write_as_fits(imagename, outfile, stokes=None):
    """Write the image to the FITS file ``outfile``: all of it, as it is, or
    its ``stokes`` plane alone (see :func:`take_stokes`)."""
    from astropy.io import fits

    if stokes is not None:
        with as_fits(imagename, f"{outfile}.whole.fits") as path, fits.open(path) as hdul:
            header, data = take_stokes(hdul[0].header, hdul[0].data, stokes)
            fits.writeto(outfile, data, header, overwrite=True)
    elif is_casa_image(imagename):
        export_casa_image(imagename, outfile)
    elif not is_fits(imagename):
        raise ValueError("It is neither a FITS file nor a CASA image")
    elif imagename.lower().endswith(".gz") and not outfile.lower().endswith(".gz"):
        with gzip.open(imagename, "rb") as packed, open(outfile, "wb") as copy:
            shutil.copyfileobj(packed, copy)
    else:
        shutil.copyfile(imagename, outfile)


def _plane_header(header, stokes):
    """The FITS ``header`` for the ``stokes`` product of its image alone, a
    plane of two axes: the frequency is kept by its keyword."""
    plane = header.copy()
    frequency = header_frequency(header)
    for key in list(plane):
        axes = re.fullmatch(
            r"(?:NAXIS|CTYPE|CRVAL|CDELT|CRPIX|CUNIT|CROTA)(\d)|(?:PC|CD)0*(\d)_0*(\d)", key
        )
        if axes and any(axis and int(axis) > 2 for axis in axes.groups()):
            plane.remove(key)
    for key in STORAGE_KEYS:
        plane.remove(key, ignore_missing=True)
    if "WCSAXES" in plane:
        plane["WCSAXES"] = 2
    if frequency is not None:
        plane["RESTFRQ"] = frequency
    plane["STOKES"] = stokes
    plane["BUNIT"] = product_unit(stokes, header.get("BUNIT"))
    return plane


def write_shown(imagename, outfile, stokes, threshold, rms_box, sun_radius):
    """Write the ``stokes`` product of the image to the FITS file ``outfile``
    as it is shown: of its first channel, a ratio or the angle where it
    reaches ``threshold`` times the RMS in ``rms_box`` and within
    ``sun_radius`` arcminutes of the Sun (0: anywhere)."""
    from astropy.io import fits

    from .image_data import get_pixel_values_from_image

    values, _csys, _psf = get_pixel_values_from_image(
        imagename, stokes, threshold, tuple(rms_box), sun_radius=sun_radius
    )
    header = _plane_header(fits.getheader(fits_image_path(imagename)), stokes)
    header.add_history(f"Stokes product {stokes}, saved with SolarViewer")
    fits.writeto(outfile, values.T, header, overwrite=True)


def _region_mask(shape, corners, angle, nx, ny):
    """The pixels whose middles are in a region ("rect" or "ellipse" in the
    box ``corners``, turned ``angle`` degrees anticlockwise), as the box
    (xlow, xhigh, ylow, yhigh; the high ends excluded) that holds them and a
    mask [y, x] of it."""
    x1, y1, x2, y2 = corners
    cx, cy, half_w, half_h = (x1 + x2) / 2, (y1 + y2) / 2, (x2 - x1) / 2, (y2 - y1) / 2
    cos_t, sin_t = np.cos(np.radians(angle)), np.sin(np.radians(angle))
    if shape == "ellipse":
        reach = np.hypot(half_w * cos_t, half_h * sin_t), np.hypot(half_w * sin_t, half_h * cos_t)
    else:
        reach = (
            half_w * abs(cos_t) + half_h * abs(sin_t),
            half_w * abs(sin_t) + half_h * abs(cos_t),
        )
    xlow, ylow = (max(0, int(np.ceil(c - r))) for c, r in zip((cx, cy), reach))
    xhigh, yhigh = (min(n, int(np.floor(c + r)) + 1) for c, r, n in zip((cx, cy), reach, (nx, ny)))
    ys, xs = np.ogrid[ylow:yhigh, xlow:xhigh]
    along = (xs - cx) * cos_t + (ys - cy) * sin_t
    across = (ys - cy) * cos_t - (xs - cx) * sin_t
    if shape == "ellipse":
        inside = (along / half_w) ** 2 + (across / half_h) ** 2 <= 1
    else:
        inside = (np.abs(along) <= half_w) & (np.abs(across) <= half_h)
    return (xlow, xhigh, ylow, yhigh), inside


def cut_region(imagename, outfile, box, region=None):
    """Write the pixels of the image in ``box`` (xlow, xhigh, ylow, yhigh;
    the high ends excluded), in all its planes, to the FITS file
    ``outfile``. Or those in ``region`` (shape, corners, angle: see
    ``_region_mask``), the others of the box that holds it blank."""
    from astropy.io import fits

    with fits.open(fits_image_path(imagename), memmap=True) as hdul:
        header, data = hdul[0].header.copy(), hdul[0].data
        if region is not None:
            box, inside = _region_mask(*region, nx=data.shape[-1], ny=data.shape[-2])
        xlow, xhigh, ylow, yhigh = box
        part = np.array(data[..., ylow:yhigh, xlow:xhigh])
    if not part.size:
        raise ValueError("The region holds no pixel of the image")
    if region is not None and not inside.all():
        if not np.issubdtype(part.dtype, np.floating):
            part = part.astype(np.float32)  # (an integer cannot be blank)
        part[..., ~inside] = np.nan
    for axis, low in ((1, xlow), (2, ylow)):
        header[f"CRPIX{axis}"] = float(header.get(f"CRPIX{axis}", 0.0)) - low
    for key in STORAGE_KEYS:
        header.remove(key, ignore_missing=True)
    header.add_history(f"Pixels {xlow + 1} to {xhigh}, {ylow + 1} to {yhigh} cut out with SolarViewer")
    fits.writeto(outfile, part, header, overwrite=True)
