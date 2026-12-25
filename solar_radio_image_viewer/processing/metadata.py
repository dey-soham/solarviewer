"""
What a file says of its image, for the Image metadata window: its header in
plain words, sorted into sections, and the header itself.

Both kinds of image are read through a FITS header: a FITS file's own, or
the one CASA writes of its image.
"""

import logging
import math
import re
from typing import NamedTuple

from .dependencies import IA
from .fits_io import is_fits, readable_image_path
from .image_meta import fits_header
from .stokes import fits_stokes_labels, unit_name

logger = logging.getLogger(__name__)

# The sections, in the order they are shown, with their titles
SECTIONS = (
    ("observation", "Observation"),
    ("spectral", "Spectral"),
    ("beam", "Beam"),
    ("image", "Image"),
    ("processing", "Processing"),
)

_SPEED_OF_LIGHT = 299792458.0  # m/s

# The names of the axes that are not the sky's, by how their CTYPE starts,
# and what one step along them is called
_OTHER_AXES = {
    "FREQ": ("Frequency", "channel"),
    "VELO": ("Velocity", "channel"),
    "VRAD": ("Velocity", "channel"),
    "VOPT": ("Velocity", "channel"),
    "FELO": ("Velocity", "channel"),
    "BETA": ("Velocity", "channel"),
    "ZOPT": ("Redshift", "channel"),
    "WAVE": ("Wavelength", "channel"),
    "AWAV": ("Wavelength", "channel"),
    "STOKES": ("Stokes", "plane"),
    "TIME": ("Time", "time"),
}

_DATA_TYPES = {
    8: "8-bit integer",
    16: "16-bit integer",
    32: "32-bit integer",
    64: "64-bit integer",
    -32: "32-bit floating point",
    -64: "64-bit floating point",
}

_CARD = 72  # characters of a line of HISTORY
_HISTORY_SHOWN = 1500  # characters (a CASA image can have thousands of lines)


def get_image_metadata(imagename):
    """What the header of ``imagename``, a FITS file or a CASA image, says of
    it: {section: {name: text}} of the SECTIONS it says something of, and
    under "raw_header" the header itself (an astropy ``Header``).

    Raises what reading the file raises.
    """
    header = fits_header(imagename) if is_fits(imagename) else _casa_header(imagename)
    axes = _axes(header)
    told = {
        "observation": _observation(header),
        "spectral": _spectral(header, axes),
        "beam": _beam(header),
        "image": _image(header, axes),
        "processing": _processing(header),
    }
    metadata = {}
    for section, _title in SECTIONS:
        rows = {name: str(text).strip() for name, text in told[section].items() if text is not None}
        rows = {name: text for name, text in rows.items() if text}
        if rows:
            metadata[section] = rows
    metadata["raw_header"] = header
    return metadata


def format_metadata_text(metadata, name=""):
    """``metadata`` (from get_image_metadata) as text: ``name``, the
    sections, then the header as the file has it."""
    lines = [name] if name else []
    for section, title in SECTIONS:
        if section in metadata:
            lines += ["", title]
            lines += [f"  {key}: {text}" for key, text in metadata[section].items()]
    lines += ["", "Header"]
    lines += [line.rstrip() for line in metadata["raw_header"].tostring(sep="\n", padding=False).split("\n")]
    return "\n".join(lines).strip() + "\n"


# --------------------------------------------------------------- the header
def _casa_header(path):
    """The FITS header of the CASA image at ``path``, as CASA writes it."""
    from astropy.io import fits

    # DATE and ORIGIN tell of this header, written a moment ago, and not of
    # the image; and CASA loses a character where it folds a line of history
    leave = {"DATE", "ORIGIN", "HISTORY"}
    ia_tool = IA()
    ia_tool.open(readable_image_path(path))
    try:
        double = ia_tool.pixeltype() != "float"
        text = _header_of_its_like(ia_tool) if double else ia_tool.fitsheader(retstr=True)
        size = ia_tool.shape()
        if "beams" in ia_tool.restoringbeam():
            leave |= {"BMAJ", "BMIN", "BPA"}  # (one for each plane: this is an older one)
        history = [str(line) for line in ia_tool.history(list=False)]
    finally:
        ia_tool.close()
    header = fits.Header([card for card in fits.Header.fromstring(text).cards if card.keyword not in leave])
    if double:
        header["BITPIX"] = -64
        for axis, length in enumerate(size, 1):
            header[f"NAXIS{axis}"] = int(length)
    header.extend(
        (("HISTORY", line[at : at + _CARD]) for line in history for at in range(0, max(1, len(line)), _CARD)),
        end=True,
    )
    return header


def _header_of_its_like(ia_tool):
    """The FITS header of an image of one pixel with the coordinates of the
    one open in ``ia_tool``: CASA writes none of an image in double precision."""
    like = IA()
    like.fromshape(outfile="", shape=[1] * len(ia_tool.shape()), csys=ia_tool.coordsys().torecord(), log=False)
    try:
        return like.fitsheader(retstr=True)
    finally:
        like.close()


class _Axis(NamedTuple):
    number: int  # as in the header's keywords
    kind: str  # the start of its CTYPE ("RA", "FREQ", "STOKES"), "" without one
    size: int
    first: float  # its value at the first pixel
    step: float  # from one pixel to the next
    unit: str

    @property
    def last(self):
        return self.first + (self.size - 1) * self.step


def _axes(header):
    """The axes of the image whose header is ``header``, in its order."""
    axes = []
    count = int(header.get("NAXIS", 0))
    for i in range(1, count + 1):
        if f"CD{i}_{i}" in header:
            # A matrix, which may turn the image: the length of a step
            step = math.hypot(*(_number(header, f"CD{j}_{i}") for j in range(1, count + 1)))
        else:
            step = _number(header, f"CDELT{i}", 1.0)
        first = _number(header, f"CRVAL{i}") + (1 - _number(header, f"CRPIX{i}", 1.0)) * step
        unit = str(header.get(f"CUNIT{i}", "")).strip()
        axes.append(_Axis(i, _kind(header, i), int(header.get(f"NAXIS{i}", 0)), first, step, unit))
    return axes


def _kind(header, i):
    """What lies along axis ``i``, from its CTYPE: "FREQ" of "FREQ-LSR",
    "RA" of "RA---SIN", "SOLAR" of "solar-x", "" of none."""
    return re.match("[A-Z]*", str(header.get(f"CTYPE{i}", "")).strip().upper()).group()


def _sky(axes):
    """The two axes of the image drawn: those that are no other's."""
    return [axis for axis in axes if axis.kind not in _OTHER_AXES][:2]


# ------------------------------------------------------------- the sections
def _observation(header):
    exposure = _number(header, "EXPTIME")
    return {
        "Date/Time": _date_text(header),
        "Exposure": f"{exposure:g} s" if exposure else None,
        "Telescope": header.get("TELESCOP"),
        "Instrument": header.get("INSTRUME"),
        "Observer": header.get("OBSERVER"),
        "Object": header.get("OBJECT"),
    }


def _date_text(header):
    """When the image was observed, "2023-03-10 13:25:00.3 UTC", or None."""
    when = next((str(header[key]).strip() for key in ("DATE-OBS", "DATE_OBS", "STARTOBS", "T_OBS") if header.get(key)), "")
    if not when or when.startswith("1858-11-17"):  # (day 0 of CASA's dates: it has none)
        return None
    found = re.fullmatch(r"(\d{4}-\d\d-\d\d)(?:[T ]([\d:]+)(\.\d+)?Z?)?", when)
    if not found:
        return when
    day, clock, fraction = found.groups()
    if not clock:  # (SOHO keeps the two apart)
        clock = str(header.get("TIME-OBS") or "").strip()
    if not clock:
        return day
    if fraction and fraction.strip(".0"):
        clock += fraction.rstrip("0")
    return f"{day} {clock} {str(header.get('TIMESYS') or 'UTC').strip()}"


def _spectral(header, axes):
    rows = {}
    channels = next((axis for axis in axes if axis.kind == "FREQ"), None)
    if channels is not None:
        scale = _in(channels.unit or "Hz", "Hz")
        first, last = channels.first * scale, channels.last * scale
    else:
        first = last = _frequency_keyword(header)
    wavelength = _number(header, "WAVELNTH")
    if first > 0 and last > 0:
        rows["Frequency"] = _range_text(_frequency_text, first, last)
        if first == last:
            rows["Frequency (Hz)"] = f"{first:.0f}"
        rows["Wavelength"] = _range_text(_wavelength_text, _SPEED_OF_LIGHT / first, _SPEED_OF_LIGHT / last)
    elif wavelength:
        # (an image in the ultraviolet or visible: in angstroms unless it says)
        rows["Wavelength"] = f"{wavelength * _in(header.get('WAVEUNIT') or 'angstrom', 'angstrom'):g} Å"
    if channels is not None and channels.step:
        width = _frequency_text(abs(channels.step) * scale)
        if channels.size > 1:
            rows["Channels"] = f"{channels.size}, {width} apart"
        else:
            rows["Channel width"] = width
    rows["Spectral system"] = header.get("SPECSYS")
    return rows


def _frequency_keyword(header):
    """The frequency in Hz that a header without a frequency axis gives, or 0.0."""
    for i in range(header.get("NAXIS", 0) + 1, 10):
        if _kind(header, i) == "FREQ":  # (the axis of the cube the plane was cut from)
            return _number(header, f"CRVAL{i}") * _in(header.get(f"CUNIT{i}") or "Hz", "Hz")
    if _number(header, "FREQ"):
        return _number(header, "FREQ") * _in(header.get("FREQUNIT") or "Hz", "Hz")
    return _number(header, "RESTFRQ") or _number(header, "RESTFREQ")


def _beam(header):
    if header.get("CASAMBM") and "BMAJ" not in header:
        return {"Beams": "One for each plane"}
    major, minor = _number(header, "BMAJ") * 3600, _number(header, "BMIN") * 3600
    if not (major and minor):
        return {}
    area = math.pi * major * minor / (4 * math.log(2))
    return {
        "Major axis": _angle_text(major),
        "Minor axis": _angle_text(minor),
        "Position angle": f"{_number(header, 'BPA'):.1f}°" if "BPA" in header else None,
        "Beam area": f"{area:,.2f} arcsec²",
    }


def _image(header, axes):
    sky = _sky(axes)
    others = [axis for axis in axes if axis not in sky]
    rows = {}
    if sky:
        size = " × ".join(str(axis.size) for axis in sky) + " pixels"
        planes = [f"{axis.size} {_steps_called(axis)}" for axis in others if axis.size > 1]
        rows["Dimensions"] = " · ".join([size, *planes])
    for axis in others:
        name = f"{_OTHER_AXES[axis.kind][0]} axis" if axis.kind in _OTHER_AXES else f"Axis {axis.number}"
        rows[name] = _axis_text(axis, header)
    if len(sky) == 2 and all(axis.kind for axis in sky):
        rows.update(_field(header, sky))
    rows["Quantity"] = header.get("BTYPE")
    rows["Units"] = unit_name(header.get("BUNIT"))
    rows["Data type"] = _DATA_TYPES.get(header.get("BITPIX"))
    return rows


def _field(header, sky):
    """What the header says of the sky, along the two axes ``sky``."""
    solar = sky[0].kind in ("HPLN", "SOLAR")
    # (degrees unless it says, as FITS has it; the first helioprojective
    # images, "solar_x", were in arcseconds)
    to_arcsec = [_in(axis.unit or ("arcsec" if axis.kind == "SOLAR" else "deg"), "arcsec") for axis in sky]
    steps = [abs(axis.step) * scale for axis, scale in zip(sky, to_arcsec)]
    reference = [_number(header, f"CRVAL{axis.number}") * scale for axis, scale in zip(sky, to_arcsec)]
    rows = {
        "Pixel scale": f"{_pair_text(*steps)} per pixel",
        "Field of view": _pair_text(*(step * axis.size for step, axis in zip(steps, sky))),
        "Coordinate type": ", ".join(str(header.get(f"CTYPE{axis.number}", "")).strip() for axis in sky),
    }
    if solar:
        rows["Reference X"], rows["Reference Y"] = (f"{value:.2f} arcsec" for value in reference)
    else:
        if sky[0].kind == "RA":
            rows["Reference RA"], rows["Reference Dec"] = _sky_position(*(value / 3600 for value in reference))
        rows["Frame"] = header.get("RADESYS")
        rows["Equinox"] = header.get("EQUINOX")
    return rows


def _processing(header):
    return {
        "Origin": header.get("ORIGIN"),
        "WSClean version": header.get("WSCVERSI"),
        "Weighting": header.get("WSCWEIGH"),
        "Imager": header.get("IMAGER"),
        "Image type": header.get("IMAGETYP"),
        "Project": header.get("PROJECT"),
        "History": _history(header),
    }


def _history(header):
    """The header's HISTORY as the lines written: one longer than a card
    goes on in the next, after a ">" if CASA wrote it."""
    text = ""
    for card in header.get("HISTORY", ()):
        card = str(card)
        if text and not text.endswith("\n") and card.startswith(">"):
            card = card[1:]
        # (a card that is full but for a blank ended in one)
        text += card.ljust(_CARD) if len(card) >= _CARD - 1 else f"{card}\n"
    text = text.strip()
    if len(text) > _HISTORY_SHOWN:
        text = f"{text[:_HISTORY_SHOWN].rstrip()}…\nThe rest is in the header"
    return text


# --------------------------------------------------------- values as written
def _number(header, keyword, default=0.0):
    """The number ``header`` gives for ``keyword``; ``default`` for none, and
    for what is no number (a header can hold anything)."""
    try:
        value = float(header.get(keyword, default))
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) else default


def _in(unit, other):
    """What a value in ``unit`` is multiplied by to be in ``other``; 1.0 for
    a unit that is none."""
    from astropy import units as u

    try:
        return u.Unit(str(unit).strip()).to(u.Unit(other))
    except (TypeError, ValueError):
        logger.info("Unit %r of a header is not known; taken as %s", unit, other)
        return 1.0


def _frequency_text(hz):
    if hz >= 1e9:
        return f"{hz / 1e9:.4f} GHz"
    if hz >= 1e6:
        return f"{hz / 1e6:.3f} MHz"
    if hz >= 1e3:
        return f"{hz / 1e3:.2f} kHz"
    return f"{hz:.2f} Hz"


def _wavelength_text(metres):
    if metres >= 1:
        return f"{metres:.2f} m"
    if metres >= 0.01:
        return f"{metres * 100:.2f} cm"
    return f"{metres * 1000:.3f} mm"


def _angle_text(arcsec):
    if arcsec >= 3600:
        return f"{arcsec / 3600:.3f}°"
    if arcsec >= 60:
        return f"{arcsec / 60:.3f} arcmin"
    return f"{arcsec:.3f} arcsec"


def _pair_text(first, second):
    """Two angles as "a × b", the unit once when it is the same."""
    first, second = _angle_text(first), _angle_text(second)
    number, _, unit = first.partition(" ")
    if unit and second.endswith(f" {unit}"):
        first = number
    return f"{first} × {second}"


def _range_text(text, first, last):
    """From ``first`` to ``last``, each as ``text(value)`` writes it, the
    unit once when it is the same."""
    if first == last:
        return text(first)
    start, end = text(first), text(last)
    number, _, unit = start.partition(" ")
    return f"{number if end.endswith(f' {unit}') else start} to {end}"


def _steps_called(axis):
    """"channels", or what the steps along ``axis`` are."""
    if axis.kind == "STOKES":
        return "Stokes planes"
    name = _OTHER_AXES[axis.kind][1] if axis.kind in _OTHER_AXES else "plane"
    return name if axis.size == 1 else f"{name}s"


def _axis_text(axis, header):
    """What lies along ``axis``, not one of the sky's: "I, Q, U, V", or
    "5 channels, 100.000 to 140.000 MHz, 10.000 MHz apart"."""
    if axis.kind == "STOKES":
        return ", ".join(fits_stokes_labels(header))
    told = [f"{axis.size} {_steps_called(axis)}"]
    if axis.kind == "FREQ":
        scale = _in(axis.unit or "Hz", "Hz")
        step = _frequency_text(abs(axis.step) * scale)
        if axis.size > 1:
            told.append(_range_text(_frequency_text, axis.first * scale, axis.last * scale))
        if axis.step:
            told.append(f"{step} {'apart' if axis.size > 1 else 'wide'}")
    elif axis.size > 1 and axis.unit:
        if axis.kind != "TIME":  # (seconds since a day long gone say nothing)
            told.append(f"{axis.first:g} to {axis.last:g} {axis.unit}")
        told.append(f"{abs(axis.step):g} {axis.unit} apart")
    return ", ".join(told)


def _sky_position(ra, dec):
    """``ra`` and ``dec``, in degrees, as (hours, degrees) with colons."""
    from astropy.coordinates import Angle

    return (
        Angle(ra, "deg").wrap_at("360d").to_string(unit="hour", sep=":", precision=2, pad=True),
        Angle(dec, "deg").to_string(sep=":", precision=2, pad=True, alwayssign=True),
    )
