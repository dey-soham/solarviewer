"""
Images in brightness temperature (K) from flux density (Jy/beam), and back;
and the flux density of a part of an image.
"""

import math
import os
import re
import tempfile
from functools import lru_cache

import numpy as np

from .dependencies import IA
from .fits_io import as_fits, is_fits, write_scaled
from .image_meta import casa_info, fits_header, known_signature, plane_frequency
from .planes import header_planes

# The brightness temperature (K) of 1 Jy/beam at 1 GHz in a beam of 1 x 1 arcsec
KELVIN = 1.222e6
# The solid angle of a beam in units of the product of its two FWHM
BEAM_AREA = math.pi / (4 * math.log(2))

# What the HISTORY of an image converted here says of it (see kelvin_by)
_BY = re.compile(r"1 Jy/beam is ([\d.]+(?:e[+-]\d+)?) K\b")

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


def beam_shape(beam):
    """The major and minor axis (FWHM, arcsec) and position angle (degrees)
    of a CASA ``beam``, or None."""
    try:
        major, minor = beam_arcsec(beam)
        return (major, minor, float(beam["positionangle"]["value"])) if major > 0 and minor > 0 else None
    except (KeyError, TypeError, ValueError):
        return None


@lru_cache(maxsize=64)  # (asked with each step, each menu that opens and of each image of a folder; astropy reads the words anew each time)
def jansky_per_beam(unit):
    """How many Jy/beam an image's ``unit`` is ("JY/BEAM" 1, "mJy/beam"
    0.001), or None if it is not a flux density per beam."""
    from astropy import units as u

    # (astropy knows Jy and beam, but not in capitals, as many images have them:
    # MJY is a thousandth there, not a million)
    unit = re.sub(r"beam|\bbm\b", "beam", str(unit or ""), flags=re.I)
    unit = re.sub(r"\b([MUK]?)JY\b", lambda found: f"{found[1].lower()}Jy", unit)
    unit = re.sub(r"jy", "Jy", unit, flags=re.I)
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


@lru_cache(maxsize=64)
def unit_kind(unit):
    """What an image's ``unit`` is ("beam", "K" or "pixel" for Jy/beam, K,
    Jy/pixel), and how many of those it is: ("beam", 0.001) for "mJy/beam".
    (None, 0.0) for any other."""
    from astropy import units as u

    flux = jansky_per_beam(unit)  # (in capitals too, as the viewer's K has it)
    if flux is not None:
        return "beam", flux
    if is_kelvin(unit) or unit.upper() == "KELVIN":
        return "K", 1.0
    for kind, base in (("K", u.K), ("pixel", u.Jy / u.pix)):
        try:
            return kind, float(u.Unit(unit).to(base))
        except (ValueError, TypeError):  # (it is no unit, or another)
            continue
    return None, 0.0


def flux_density(total, unit, pixel_area, beam=None, frequency=None, pixels_each=1, kelvin=None):
    """The flux density (Jy) of pixels whose values, in ``unit``, add up to
    ``total``; None where it cannot be known. Of each pixel ``pixel_area`` is
    the size on the sky (square arcsec; None: not known), ``beam`` the major
    and minor axis (arcsec) and ``frequency`` (Hz) those of its plane, and
    ``pixels_each`` how many of its file it stands for. ``kelvin`` is what
    1 Jy/beam was made in an image in K, where that is known (see kelvin_by):
    else what it is at that frequency."""
    kind, scale = unit_kind(unit)
    total = total * scale
    if kind == "K" and kelvin and beam:
        kind, total = "beam", total / kelvin
    if kind == "pixel":
        return total * pixels_each
    if kind == "beam" and beam and pixel_area:
        return total * pixel_area / (BEAM_AREA * beam[0] * beam[1])
    if kind == "K" and frequency and pixel_area:
        # (in Jy/beam of any beam, whose size drops out)
        return total * pixel_area / (BEAM_AREA * kelvin_in_beam(frequency, 1, 1))
    return None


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
    frequency = plane_frequency(header)
    if frequency is None:
        raise ValueError("The image does not say what frequency it is at")
    return kelvin_in_beam(frequency, major, minor)


@lru_cache(maxsize=64)
def _kelvin_by(signature):
    path = signature[0]
    if is_fits(path):
        lines = fits_header(path).get("HISTORY", ())
    else:
        ia_tool = IA()
        ia_tool.open(path)
        try:
            lines = ia_tool.history(list=False)
        finally:
            ia_tool.close()
    found = [by for by in (_BY.search(str(line)) for line in lines) if by]
    return float(found[-1][1]) if found else None


def kelvin_by(imagename):
    """What 1 Jy/beam was made in the image ``imagename``, which is in K, if
    it was converted here, as its HISTORY says; else None. All the channels of
    a cube got the factor of the first, which the frequency and the beam of
    another do not tell."""
    signature = known_signature(imagename)
    return None if signature is None else _kelvin_by(signature)


def another_unit(was, unit):
    """What is said of an image in ``was``, neither Jy/beam nor K, that is to be in ``unit``."""
    return f"The image is in {was}, not in {'Jy/beam' if unit == 'K' else 'K'}"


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
        raise ValueError(another_unit(was, unit))
    if cube is not None:
        imagename, header = cube, _header_of(cube)
    # (back by what it was converted by)
    factor = (not kelvin and kelvin_by(imagename)) or kelvin_per_jansky(imagename, header)
    return factor * (flux or 1) if kelvin else 1 / factor


def in_other_unit(value, factor):
    """``value`` in a unit ``factor`` times as small. Back again it is what it was:
    700, not 700.0000000000001."""
    value *= factor
    round_one = float(f"{value:.12g}")
    return round_one if math.isclose(value, round_one, rel_tol=1e-14) else value


def why_not_in(imagename, header, unit):
    """Why the values of the image ``imagename`` cannot be given in ``unit``,
    "K" or "Jy/beam", in words for the user; "" if they can. ``header`` is its
    FITS header (None: it is a CASA image)."""
    try:
        unit_factor(imagename, header or _header_of(imagename), unit)
    except ValueError as e:
        return str(e)
    return ""


def _header_of(cube):
    """What the header of the image ``cube`` says that its factor needs."""
    return fits_header(cube) if is_fits(cube) else {"FREQ": plane_frequency(None, casa_info(cube).csys_record)}


def converted_by(kelvin):
    """The words of HISTORY that ``kelvin_by`` finds."""
    return f"1 Jy/beam is {kelvin:.9g} K"


def _history(was, unit, factor, first=None):
    """The lines of HISTORY on values converted from the unit ``was`` to
    ``unit`` by a ``factor``: the one of the channel at ``first`` Hz, if they
    are of a cube."""
    lines = [f"Converted from {was or 'no unit'} to {unit} with SolarViewer"]
    if unit == "K" or jansky_per_beam(was) is None:  # (else from mJy/beam)
        by = converted_by(factor / (jansky_per_beam(was) or 1) if unit == "K" else 1 / factor)
        lines.append(f"{by}, all channels by the first ({first / 1e6:.6f} MHz)" if first else by)
    return lines


def convert_unit(imagename, outfile, unit, cube=None):
    """Write the image ``imagename`` (a FITS file or a CASA image) in
    ``unit``, "K" or "Jy/beam", to the FITS file ``outfile``, all its planes
    (``cube``: see :func:`unit_factor`). Returns what its values were
    multiplied by. Raises ValueError, saying why in words for the user, if it
    cannot be converted."""
    from astropy.io import fits

    with as_fits(imagename, outfile + TEMP_EXPORT_SUFFIX) as path, fits.open(path) as hdul:
        header = hdul[0].header.copy()
        was = str(header.get("BUNIT", "")).strip()
        factor = unit_factor(path, header, unit, cube)
        # (how the old values were stored, and their extremes)
        for key in ("BSCALE", "BZERO", "BLANK", "DATAMIN", "DATAMAX"):
            header.remove(key, ignore_missing=True)
        header["BUNIT"] = unit
        frequency = plane_frequency(header)
        if "RESTFRQ" not in header and frequency is not None:  # (the conversions of coordinates drop the frequency axis)
            header["RESTFRQ"] = frequency
        of = header if cube is None else _header_of(cube)
        first = plane_frequency(of) if cube is not None or len(header_planes(header)) > 1 else None
        for line in _history(was, unit, factor, first):
            header.add_history(line)
        write_scaled(hdul, outfile, header, factor)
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
