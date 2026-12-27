"""
Where an image of the Sun is, for headers that say it in words of their own.

The standard (Thompson 2006, A&A 449, 791) calls the axes HPLN and HPLT and
gives angles. Older archives write "Solar-X", or nothing at all, the Nobeyama
Radioheliograph "solar-west"; the pixels of the Nancay Radioheliograph and of
SOLIS are sized in solar radii; GONG has the limb it found. Neither CASA nor
astropy makes Solar X and Y of those.

``standard_axes`` says it in the standard's words, and fits_io writes them
into the copy of such an image that is read in its place: whatever reads an
image then finds the axes it knows. So it does with an image of any sky that
lies on its side, of which CASA finds no axes unless a PC matrix says so. No Qt
here.
"""

import math
import re
from collections import ChainMap

# "Solar-X", "solar_x", "SOLX", "solar-west"
_SOLAR = re.compile(r"sol(?:ar)?[-_ ]?(?:(x|west)|(y|north))", re.IGNORECASE)
_ARCSEC = {"arcsec": 1.0, "arcsecs": 1.0, "arcseconds": 1.0, "arcmin": 60.0, "deg": 3600.0, "degree": 3600.0, "degrees": 3600.0}
_RADII = "solrad", "rsun", "r_sun", "solar radii"
# What only the header of an image of the Sun has
_OF_THE_SUN = "SOLAR_R", "SOLAR_B0", "RSUN_OBS", "HGLT_OBS"


def _number(header, *keys):
    """The value of the first of ``keys`` that is a number, else None."""
    for key in keys:
        try:
            value = float(header[key])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(value):
            return value
    return None


def _radius(header):
    """The Sun's apparent radius in arcsec when the image was taken, or None
    without a time."""
    from ..coordinates.sun_globe import sun_radius
    from .image_meta import header_time

    when = header_time(header)
    if not when:
        return None
    from astropy.time import Time

    try:
        return sun_radius(header, Time(when)) * 3600
    except ValueError:  # (a time written in a way of its own)
        return None


def _scale(header, axis):
    """What one of the unit of the axis with this number is in arcsec, None
    if that is unknown."""
    unit = str(header.get(f"CUNIT{axis}") or "").strip().lower()
    if unit in _RADII:
        return _radius(header)
    if unit:
        return _ARCSEC.get(unit)
    # The radius of the disk in pixels makes one, or an angle, with their size
    disk, step = _number(header, "SOLAR_R"), _number(header, f"CDELT{axis}")
    if disk and step and abs(disk * abs(step) - 1) < 0.05:
        return _radius(header)
    return 1.0


def _turn(header):
    """The CROTA2 of an image whose header has the turn of its pixels under
    another name, else None."""
    if any(key in header for key in ("CROTA2", "PC1_1", "PC1_2", "CD1_1")):
        return None
    turn = _number(header, "CROTA1", "CROTA")
    if turn is None and str(header.get("INSTRUME")).strip() == "EIT":  # (SOHO flew upside down at times)
        turn = _number(header, "SC_ROLL")
    return turn


_CD, _PC = (tuple(f"{name}{row}_{column}" for row in (1, 2) for column in (1, 2)) for name in ("CD", "PC"))
_TURNS = "CROTA1", "CROTA2", *_CD, *_PC


def _on_its_side(header):
    """The keywords that say that the pixels of the image with this ``header``
    are turned by a quarter, as CASA can read it: by a PC matrix of 1 and -1.
    None for those that have to go; {} for any other image."""
    if not header.get("CTYPE1") or "CD3_3" in header:
        return {}
    steps, turn = [_number(header, key) for key in ("CDELT1", "CDELT2")], _number(header, "CROTA2")
    cd, pc = ([_number(header, key) for key in keys] for keys in (_CD, _PC))
    if any(cd):
        along, right, up, across = (part or 0.0 for part in cd)
    elif not all(steps):
        return {}
    elif pc != [None] * 4:
        # (one that is left out is 1 on the diagonal, as astropy writes a turn that is next to none)
        pc = [none if part is None else part for part, none in zip(pc, (1.0, 0.0, 0.0, 1.0))]
        if abs(pc[1]) == abs(pc[2]) == 1:
            return {}
        along, right, up, across = (step * part for step, part in zip((steps[0], steps[0], steps[1], steps[1]), pc))
    elif turn is not None and abs(math.cos(math.radians(turn))) < 1e-6:
        side = round(math.sin(math.radians(turn)))
        along, right, up, across = 0.0, -side * steps[1], side * steps[0], 0.0
    else:
        return {}
    if not (right and up) or max(abs(along), abs(across)) > 1e-6 * min(abs(right), abs(up)):
        return {}
    said = dict.fromkeys(key for key in _TURNS if key in header)
    turned = 0.0, math.copysign(1, right), math.copysign(1, up), 0.0
    return {**said, "CDELT1": abs(right), "CDELT2": abs(up), **dict(zip(_PC, turned))}


def standard_axes(header):
    """The keywords that say where the image with the FITS ``header`` (any
    mapping) is, in words that all that reads images knows, and None for those
    that have to go. {} for a header that can be read as it is."""
    found = _solar_axes(header)
    return {**found, **_on_its_side(ChainMap(found, header))}


def _solar_axes(header):
    """...in the standard's words: Solar X and Y in arcsec. {} for a header
    that has them, for one of anything but Solar X and Y, and for one that does
    not say enough."""
    names = [str(header.get(key) or "").strip() for key in ("CTYPE1", "CTYPE2")]
    steps = [_number(header, key) for key in ("CDELT1", "CDELT2")]
    solar = [found and found.lastindex for found in map(_SOLAR.fullmatch, names)] == [1, 2]
    if names == ["GONGX", "GONGY"]:
        radius = _number(header, "SOLAR-R") or math.degrees(_number(header, "SEMIDIAM") or 0) * 3600
        disk = [_number(header, key) for key in ("FNDLMBMI", "FNDLMBMA")]
        if not radius or not all(disk):
            return {}
        steps, scales = [radius / size for size in disk], [1.0, 1.0]
    elif solar or (names == ["", ""] and any(key in header for key in _OF_THE_SUN) and header.get("CUNIT1")):
        scales = [_scale(header, axis) for axis in (1, 2)]
        if names == ["SOLAR-X", "SOLAR-Y"] and str(header.get("CUNIT1") or "arcsec").strip().lower() in _ARCSEC:
            return {}
    else:
        return {}
    middle = [_number(header, key) for key in ("CRPIX1", "CRPIX2")]
    if None in middle or not all(steps) or not all(scales):
        return {}
    found = {"CTYPE1": "HPLN-TAN", "CTYPE2": "HPLT-TAN"}
    for axis, (step, scale) in enumerate(zip(steps, scales), start=1):
        found[f"CUNIT{axis}"] = "arcsec"
        found[f"CDELT{axis}"] = step * scale
        found[f"CRVAL{axis}"] = (_number(header, f"CRVAL{axis}") or 0.0) * scale
    turn = _turn(header)
    if turn is not None:
        found["CROTA2"] = turn
    return found


def use_standard_axes(header):
    """Put the astropy ``header``'s sky axes into words all know, with a
    line of HISTORY on what they were. Whether there was anything to do."""
    found = standard_axes(header)
    if not found:
        return False
    named = "CTYPE1" in found
    was = ", ".join(
        f"{key} = {header[key]!r}" for key in ("CTYPE1", "CDELT1", "CUNIT1") * named + _TURNS if key in header
    )
    for key, value in found.items():
        if value is None:
            header.remove(key, ignore_missing=True)
        else:
            header[key] = (value, "")
    now = "axes written as Solar X and Y in arcsec" if named else "their turn written as a PC matrix"
    header.add_history(f"SolarViewer: {now}; they had {was}")
    return True
