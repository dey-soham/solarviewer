"""
An image as a FITS file, whole or a part of it: one Stokes plane, the product
shown, the pixels in a region.

For the worker process (reading and writing take a while), so no Qt here.
"""

import os
import re
import shutil

import numpy as np

from .dependencies import IA
from .fits_io import (
    AS_IT_IS,
    as_fits,
    export_casa_image,
    fits_image_path,
    history_line,
    is_casa_image,
    is_fits,
    readable_image_path,
    repacking,
    write_with_beams,
)
from .image_meta import beam_shown, casa_info, plane_frequency, set_time
from .maps import beam_arcsec, converted_by, is_kelvin, kelvin_by
from .planes import casa_planes, header_of, header_planes
from .regions import region_pixels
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


def stokes_place(header, stokes):
    """Which plane along the Stokes axis of the image is its ``stokes``, from
    0; the first, if it is made from others."""
    labels = fits_stokes_labels(header)
    return labels.index(stokes) if stokes in labels else 0


def write_as_fits(imagename, outfile, stokes=None):
    """Write the image to the FITS file ``outfile``: all of it, as it is, or
    its ``stokes`` plane alone (see :func:`take_stokes`)."""
    from astropy.io import fits

    if stokes is not None:
        with as_fits(imagename, f"{outfile}.whole.fits") as path, fits.open(path) as hdul:
            header, data = take_stokes(hdul[0].header, hdul[0].data, stokes)
            write_with_beams(hdul, outfile, data, header, stokes_place(hdul[0].header, stokes))
    elif is_casa_image(imagename):
        export_casa_image(imagename, outfile)
    elif not is_fits(imagename):
        raise ValueError("It is neither a FITS file nor a CASA image")
    else:
        with repacking(imagename, outfile) as files:
            shutil.copyfileobj(*files)


def write_plane(imagename, outfile, plane, name=None):
    """Write one plane of a cube, by its number (see planes.py), with all its
    Stokes to the FITS file ``outfile``: an image like any other, with the
    frequency, the time and the beam of that plane. Nothing else of the cube
    is read. Its HISTORY says which plane it is of which file (``name``, where
    ``imagename`` is a copy of that)."""
    from astropy.io import fits

    name = name or os.path.basename(imagename.rstrip("/"))
    imagename = readable_image_path(imagename)
    if is_casa_image(imagename):
        info = casa_info(imagename)
        planes = casa_planes(info)
        box = [0] * len(info.summary["shape"]), [int(size) - 1 for size in info.summary["shape"]]
        for axis, at in zip(planes.axes, planes.place(plane)):
            box[0][axis.number - 1] = box[1][axis.number - 1] = at
        export_casa_image(imagename, outfile, box=box)
        with fits.open(outfile, memmap=False) as hdul:
            header, data = hdul[0].header, hdul[0].data
        if planes[plane].time is not None:
            set_time(header, planes[plane].time)
        many_beams = "beams" in (info.beam or {}) or "BMAJ" not in header
        # (the history of the image does not come along)
        kelvin = kelvin_by(imagename) if is_kelvin(info.brightness_unit) else None
        if kelvin:
            header.add_history(converted_by(kelvin))
    else:
        with fits.open(imagename) as hdul:
            planes = header_planes(hdul[0].header)
            header = header_of(hdul[0].header, planes, plane)
            index = [slice(None)] * header["NAXIS"]
            for axis, at in zip(planes.axes, planes.place(plane)):
                index[-axis.number] = slice(at, at + 1)
            # (.data of whole numbers that BSCALE and BZERO scale is the whole cube)
            data = hdul[0].section[tuple(index)]
        many_beams = bool(header.get("CASAMBM"))
    if many_beams:
        _give_beam(header, imagename, planes.channel(plane))
    frequency = planes[plane].frequency
    if frequency is not None and plane_frequency(header) != frequency:
        header["FREQ"], header["FREQUNIT"] = frequency, "Hz"  # (of an axis of velocities)
    for key in STORAGE_KEYS:
        header.remove(key, ignore_missing=True)
    if planes[plane].name:
        header.add_history(history_line(f"{planes[plane].label}, of {name}, written with SolarViewer"))
    fits.writeto(outfile, data, header, overwrite=True, output_verify=AS_IT_IS)


def _give_beam(header, imagename, channel):
    """The FITS ``header`` of one channel of the image ``imagename``, a cube
    with a beam for each, gets that channel's (tclean writes such cubes, and
    exportfits puts the beams in a table)."""
    ia_tool = IA()
    ia_tool.open(imagename)
    try:
        beam = beam_shown(ia_tool, channel)
    finally:
        ia_tool.close()
    header.remove("CASAMBM", ignore_missing=True)
    if beam and "major" in beam:
        header["BMAJ"], header["BMIN"] = (size / 3600 for size in beam_arcsec(beam))
        header["BPA"] = beam["positionangle"]["value"]  # (CASA gives degrees)


def _plane_header(header, stokes):
    """The FITS ``header`` for the ``stokes`` product of its image alone, a
    plane of two axes: the frequency is kept by its keyword."""
    plane = header.copy()
    frequency = plane_frequency(header)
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


def with_stokes_axis(header, data, stokes):
    """The FITS (header, data) of an image of two axes, its ``stokes`` plane,
    with an axis that says so: one without is taken for Stokes I, here and
    elsewhere. As it is if it is that, or a product no code of FITS stands
    for (a ratio, L)."""
    code = next((code for code, label in FITS_STOKES_CODES.items() if label == stokes), None)
    if stokes == "I" or code is None:
        return header, data
    header = header.copy()
    header["CTYPE3"], header["CRVAL3"], header["CDELT3"], header["CRPIX3"] = "STOKES", float(code), 1.0, 1.0
    if "WCSAXES" in header:
        header["WCSAXES"] = 3
    return header, data[np.newaxis]


def write_shown(imagename, outfile, stokes, threshold, rms_box, sun_radius, plane=0, against=None):
    """Write the ``stokes`` product of the image to the FITS file ``outfile``
    as it is shown: of a cube its ``plane`` with that number, a ratio or the
    angle where it reaches ``threshold`` times the RMS in ``rms_box`` and
    within ``sun_radius`` arcminutes of the Sun (0: anywhere). Or its
    difference from the image ``against`` (see read_image)."""
    from astropy.io import fits

    from .differences import history
    from .image_data import read_image

    read = read_image(imagename, stokes, threshold, tuple(rms_box), 0, None, sun_radius, plane, None, against)
    if against is not None and read.compared is None:
        raise ValueError(f"The two images cannot be compared any more: {read.refused}")
    if is_casa_image(imagename) or len(read.planes) > 1:
        with as_fits(imagename, f"{outfile}.plane.fits", plane) as path:
            header = fits.getheader(path)
    else:
        header = fits.getheader(fits_image_path(imagename))
        if header.get("CASAMBM"):
            _give_beam(header, fits_image_path(imagename), 0)
    header = _plane_header(header, stokes)
    header.add_history(f"Stokes product {stokes}, saved with SolarViewer")
    if against is not None:
        for line in history(read.compared):
            header.add_history(line)
        if read.compared.kind == "ratio":
            header.remove("BUNIT", ignore_missing=True)
    header, data = with_stokes_axis(header, read.pix.T, stokes)
    fits.writeto(outfile, data, header, overwrite=True, output_verify=AS_IT_IS)


def cut_region(imagename, outfile, box, region=None):
    """Write the pixels of the image in ``box`` (xlow, xhigh, ylow, yhigh;
    the high ends excluded), in all its planes, to the FITS file
    ``outfile``. Or those in ``region`` (shape, corners, angle: see
    regions.region_pixels), the others of the box that holds it blank."""
    from astropy.io import fits

    with fits.open(fits_image_path(imagename)) as hdul:
        header, data = hdul[0].header.copy(), hdul[0].data
        if region is not None:
            held = region_pixels(*region, size=(data.shape[-1], data.shape[-2]))
            if held is None:
                raise ValueError("The region holds no pixel of the image")
            box, inside = held[0], held[1].T  # (as the file has its pixels: [y, x])
        xlow, xhigh, ylow, yhigh = box
        part = np.array(data[..., ylow:yhigh, xlow:xhigh])
        if region is not None and not inside.all():
            if not np.issubdtype(part.dtype, np.floating):
                part = part.astype(np.float32)  # (an integer cannot be blank)
            part[..., ~inside] = np.nan
        for axis, low in ((1, xlow), (2, ylow)):
            header[f"CRPIX{axis}"] = float(header.get(f"CRPIX{axis}", 0.0)) - low
        for key in STORAGE_KEYS:
            header.remove(key, ignore_missing=True)
        header.add_history(f"Pixels {xlow + 1} to {xhigh}, {ylow + 1} to {yhigh} cut out with SolarViewer")
        write_with_beams(hdul, outfile, part, header)
