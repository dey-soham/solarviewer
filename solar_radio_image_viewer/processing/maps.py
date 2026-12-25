"""
Images in brightness temperature (K) from flux density (Jy/beam), and back.
"""

import os
import re
import tempfile

import numpy as np

from .fits_io import as_fits, is_fits
from .image_meta import casa_info, fits_header, header_frequency, plane_frequency

# The brightness temperature (K) of 1 Jy/beam at 1 GHz in a beam of 1 x 1 arcsec
KELVIN = 1.222e6

# Added to the output file's name for the FITS copy of a CASA image it is made from
TEMP_EXPORT_SUFFIX = ".temp_export.fits"


def beam_arcsec(beam):
    """The (major, minor) axes in arcsec of a CASA restoring beam."""
    from astropy import units as u

    # (numbers of Python's: a float32 image times one of numpy's is twice as large)
    return tuple(
        float((beam[axis]["value"] * u.Unit(beam[axis]["unit"])).to_value(u.arcsec))
        for axis in ("major", "minor")
    )


def jansky_per_beam(unit):
    """How many Jy/beam an image's ``unit`` is ("JY/BEAM" 1, "mJy/beam"
    0.001), or None if it is not a flux density per beam."""
    from astropy import units as u

    # (astropy knows Jy and beam, but not in capitals, as many images have them)
    unit = re.sub("beam", "beam", re.sub("jy", "Jy", str(unit or ""), flags=re.I), flags=re.I)
    try:
        return float(u.Unit(unit.strip()).to(u.Jy / u.beam))
    except (TypeError, ValueError):
        return None


def is_kelvin(unit):
    """Whether an image's ``unit`` is K."""
    return str(unit or "").strip().lower() == "k"


def in_unit(was, unit):
    """Whether an image whose unit is ``was`` is in ``unit`` ("K" or
    "Jy/beam") already."""
    return is_kelvin(was) if unit == "K" else jansky_per_beam(was) == 1


def kelvin_in_beam(frequency, major, minor):
    """The brightness temperature (K) of 1 Jy/beam at ``frequency`` (Hz) in a
    beam of ``major`` x ``minor`` arcsec."""
    return KELVIN / (frequency / 1e9) ** 2 / (major * minor)


def kelvin_per_jansky(imagename, header):
    """The brightness temperature (K) of 1 Jy/beam in the image, whose FITS
    header is ``header``. One frequency for a cube, its first channel's."""
    try:
        major, minor = (float(header[key]) * 3600 for key in ("BMAJ", "BMIN"))
    except (KeyError, TypeError, ValueError):
        # CASA finds the beam in the HISTORY too, where AIPS writes it
        beam = casa_info(imagename).beam
        major, minor = beam_arcsec(beam) if beam and "major" in beam else (0, 0)
    if not (major > 0 and minor > 0):
        raise ValueError("The image does not say how large its beam is (it has no BMAJ and BMIN)")
    frequency = header_frequency(header)
    if frequency is None:
        raise ValueError("The image does not say what frequency it is at")
    return kelvin_in_beam(frequency, major, minor)


def unit_factor(imagename, header, unit, cube=None):
    """What the values of the image ``imagename``, whose FITS header is
    ``header``, are multiplied by for ``unit``, "K" or "Jy/beam"; one that is
    a plane of the image ``cube`` gets the one factor of that. Raises
    ValueError, saying why in words for the user, if it cannot be converted."""
    kelvin = unit == "K"
    was = str(header.get("BUNIT", "")).strip()
    if in_unit(was, unit):
        raise ValueError(f"The image is in {was} already")
    flux = jansky_per_beam(was)
    if flux is not None and not kelvin:
        return flux  # (of mJy/beam)
    # (one that does not say its unit is taken to be in the other one)
    if was and (flux is None if kelvin else not is_kelvin(was)):
        raise ValueError(f"The image is in {was}, not in {'Jy/beam' if kelvin else 'K'}")
    if cube is None:
        factor = kelvin_per_jansky(imagename, header)
    elif is_fits(cube):
        factor = kelvin_per_jansky(cube, fits_header(cube))
    else:
        factor = kelvin_per_jansky(cube, {"FREQ": plane_frequency(None, casa_info(cube).csys_record)})
    return factor * (flux or 1) if kelvin else 1 / factor


def convert_unit(imagename, outfile, unit, cube=None):
    """Write the image ``imagename`` (a FITS file or a CASA image) in
    ``unit``, "K" or "Jy/beam", to the FITS file ``outfile``, all its planes
    (``cube``: see :func:`unit_factor`). Returns what its values were
    multiplied by. Raises ValueError, saying why in words for the user, if it
    cannot be converted."""
    from astropy.io import fits

    with as_fits(imagename, outfile + TEMP_EXPORT_SUFFIX) as path, fits.open(path) as hdul:
        header, data = hdul[0].header.copy(), np.array(hdul[0].data)
        was = str(header.get("BUNIT", "")).strip()
        factor = unit_factor(path, header, unit, cube)
        beams = [hdul["BEAMS"].copy()] if "BEAMS" in hdul else []  # (of a cube with one for each plane)

    # (how the old values were stored, and their extremes)
    for key in ("BSCALE", "BZERO", "BLANK", "DATAMIN", "DATAMAX"):
        header.remove(key, ignore_missing=True)
    header["BUNIT"] = unit
    frequency = header_frequency(header)
    if "RESTFRQ" not in header and frequency is not None:  # (the conversions of coordinates drop the frequency axis)
        header["RESTFRQ"] = frequency
    header.add_history(f"Converted from {was or 'no unit'} to {unit} with SolarViewer")
    fits.HDUList([fits.PrimaryHDU(data * factor, header), *beams]).writeto(outfile, overwrite=True)
    return factor


def _generate(imagename, outfile, data, unit):
    from astropy.io import fits

    try:
        with tempfile.TemporaryDirectory() as folder:
            written = outfile or os.path.join(folder, "map.fits")
            factor = convert_unit(imagename, written, unit)
            with fits.open(written) as hdul:
                values = np.array(hdul[0].data) if data is None else data * factor
                return values, hdul[0].header.copy()
    except Exception as e:
        return None, str(e)


def generate_tb_map(imagename, outfile=None, flux_data=None):
    """The brightness temperature map of an image in Jy/beam, written to
    ``outfile`` if given (see :func:`convert_unit`): (the image's values, or
    ``flux_data``, in K; the FITS header), or (None, why there is none)."""
    return _generate(imagename, outfile, flux_data, "K")


def generate_flux_map(imagename, outfile=None, tb_data=None):
    """The flux density map of an image in K, as :func:`generate_tb_map` is
    the other way."""
    return _generate(imagename, outfile, tb_data, "Jy/beam")
