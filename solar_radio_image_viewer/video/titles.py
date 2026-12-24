"""
What is written over the image of a frame, as the main window writes it over
an image: when it was seen, at which frequency or by which instrument, and
the Stokes product shown.
"""

import os
from datetime import datetime


def time_text(when, tenths=False):
    """An observation time in words, "2023-03-10 13:25:00", with the tenths
    of its seconds if asked for; just the date for a date."""
    if not isinstance(when, datetime):
        return when.isoformat()
    text = when.strftime("%Y-%m-%d %H:%M:%S")
    return f"{text}.{when.microsecond // 100000}" if tenths else text


def has_tenths(times):
    """Whether any of ``times`` (datetimes, dates or None) has a fraction of
    a second: all of them are then written with tenths, so that the text does
    not change its length from frame to frame."""
    return any(getattr(when, "microsecond", 0) for when in times or [])


def _text(header, key):
    return str(header.get(key) or "").strip()


def _frequency(header):
    """"110.74 MHz", or "" for an image that is not at a radio frequency."""
    value, unit = header.get("FREQ"), _text(header, "FREQUNIT") or "Hz"
    if value is None:
        for axis in range(1, int(header.get("NAXIS", 0) or 0) + 1):
            if _text(header, f"CTYPE{axis}").upper().startswith("FREQ"):
                value, unit = header.get(f"CRVAL{axis}"), _text(header, f"CUNIT{axis}") or "Hz"
                break
        else:
            value, unit = header.get("RESTFRQ") or header.get("RESTFREQ"), "Hz"
    try:
        value = float(value)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    return f"{value * 1e-6:.2f} MHz" if unit == "Hz" else f"{value:.2f} {unit}"


def image_source(header):
    """The instrument of an image, with its wavelength, or the frequency of a
    radio image; "" if the header names neither."""
    telescope, instrument = _text(header, "TELESCOP"), _text(header, "INSTRUME")
    name, wavelength = "", _text(header, "WAVELNTH")
    if telescope == "SOHO" and instrument in ("LASCO", "EIT", "MDI"):
        name = f"SOHO {instrument}"
        if instrument == "LASCO":
            return f"{name} {_text(header, 'DETECTOR')}".strip()
    elif telescope in ("SDO/AIA", "SDO/HMI"):
        name = telescope
    elif telescope == "IRIS" or instrument == "SJI":
        name, wavelength = "IRIS SJI", _text(header, "TWAVE1") or wavelength
    elif "SUVI" in instrument:
        name = f"{telescope or 'GOES'} SUVI"
    elif "GONG" in telescope or "GONG" in instrument:
        return "GONG Magnetogram"
    elif telescope == "STEREO" and instrument == "SECCHI":
        spacecraft = _text(header, "OBSRVTRY") or "STEREO"
        return f"{spacecraft.replace('_', '-')} {_text(header, 'DETECTOR')}".strip()
    else:
        return _frequency(header)
    # (HMI and MDI have a wavelength too: that of the line they measure)
    return f"{name} {wavelength} Å" if wavelength and name not in ("SDO/HMI", "SOHO MDI") else name


def image_title(header, when, stokes="I", tenths=False):
    """The title of an image: "2023-03-10 13:25:00.3 UT · 110.74 MHz ·
    Stokes V", without what is not known. Stokes I goes without saying."""
    parts = [f"{time_text(when, tenths)} UT" if isinstance(when, datetime) else time_text(when)] if when else []
    parts.append(image_source(header))
    if stokes != "I":
        parts.append(f"Stokes {stokes}" if stokes in ("Q", "U", "V") else stokes)
    return " · ".join(part for part in parts if part)


def fit_lines(lines, width, size):
    """``lines`` of text of ``size`` pixels, made to fit in ``width`` pixels:
    a line of facts broken after the first one, a file name shortened in its
    middle."""
    room = max(8, int(width / (0.6 * size)))
    fitted = []
    for line in lines:
        if len(line) > room and " · " in line:
            fitted += line.split(" · ", 1)
        else:
            fitted.append(line)
    half = (room - 1) // 2
    return [f"{line[:half]}…{line[-half:]}" if len(line) > room else line for line in fitted]


def file_name(path):
    """The name of an image, a file or a CASA folder."""
    return os.path.basename(os.path.normpath(path))
