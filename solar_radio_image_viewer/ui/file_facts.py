"""
What a file is, in the few words a list has room for: when it was taken and at
which frequency, or by which instrument ("13:26:41 UTC", "110.74 MHz", "AIA 171 Å",
"10 Mar 2023"). For the recent files (ui/empty_canvas.py) and for the window of
Open… (ui/open_image.py).

Headers alone are read, which waits for the disk: ask on a thread. CASA may not
be asked on two of them at once, so that of a CASA image there is what was kept as
it was opened (ui/previews.py), or what its name says. No Qt here, and no CASA until
an image is asked about: the spectrum viewer, a program of its own, starts without.
"""

import json
import logging
import os
import re
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple, Optional

from ..processing.example_data import MADE_UP, example_folder
from ..processing.fits_io import IMAGE, SPECTRUM, fits_kind, is_casa_image, named_as_fits
from ..processing.image_meta import (
    casa_info,
    header_of_record,
    header_time,
    image_header,
    observation_time,
    plane_frequency,
    utc_time,
)
from ..processing.instruments import short_name

logger = logging.getLogger(__name__)

MONTHS = (
    "January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
    "November", "December",
)
_NAMED_FOR_A_FREQUENCY = re.compile(r"\d\s*MHz", re.IGNORECASE)  # (a folder)


class Facts(NamedTuple):
    """What the header of a file says of it, or its name. Empty where neither does."""

    kind: str = ""  # fits_io's IMAGE or SPECTRUM; "": it is not known, or it is neither
    begins: Optional[datetime] = None  # naive, UTC
    ends: Optional[datetime] = None  # of a dynamic spectrum
    day: Optional[date] = None  # where the header has no more than that
    source: str = ""  # its frequency, or what took it
    size: tuple = ()  # (nx, ny) in pixels
    unit: str = ""  # as the header has it (stokes.unit_name writes it)
    stokes: tuple = ()  # the planes it has: ("I", "V")

    @property
    def clock(self):
        """When it was taken: "13:26:41 UTC", of a spectrum "13:00–13:15 UTC", to the
        nearest minute as in its window, "" if that is not known."""
        if self.begins is None:
            return ""
        if self.ends is None:
            return f"{self.begins:%H:%M:%S} UTC"
        return "{:%H:%M}–{:%H:%M} UTC".format(*(at + timedelta(seconds=30) for at in (self.begins, self.ends)))

    @property
    def date(self):
        """The day it was taken, None if that is not known."""
        return self.day if self.begins is None else self.begins.date()


def day_text(day, short=False):
    """A date as it is written here: "10 March 2023", or ``short`` "10 Mar 2023".
    (By strftime a month would be in the language of the desktop.)"""
    month = MONTHS[day.month - 1]
    return f"{day.day} {month[:3] if short else month} {day.year}"


def joined(*facts):
    """The ``facts`` there are, on one line."""
    return " · ".join(filter(None, facts))


def band_text(ends):
    """From which frequency to which (MHz): "20–80 MHz", "" for None."""
    if ends is None:
        return ""
    low, high = (f"{mhz:.0f}" if mhz >= 10 else f"{mhz:.2g}" for mhz in ends)
    return f"{low}–{high} MHz" if low != high else f"{ends[0]:.4g}–{ends[1]:.4g} MHz"


def folder_text(path):
    """The folder ``path`` is in, as short as it still tells something: its own name
    with that of the one it is in. A folder named for a frequency says what the file
    says itself: the one it is in stands for it. Of the example it says that it is one."""
    folder = os.path.dirname(os.path.abspath(path))
    if folder == os.path.expanduser("~"):
        return "~"
    if example_folder() in Path(path).parents:
        return MADE_UP
    if _NAMED_FOR_A_FREQUENCY.search(os.path.basename(folder)):
        folder = os.path.dirname(folder)
    parts = [part for part in folder.split(os.sep) if part]
    return os.sep.join(parts[-2:]) or folder


def facts_of(path):
    """The :class:`Facts` of the file, or the CASA image, ``path`` as it is now.
    It never raises: what cannot be read is known by its name alone."""
    try:
        stat = os.stat(path)
    except OSError:
        return Facts()
    return _facts(path, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=4096)
def _facts(path, _changed, _size):
    try:
        if is_casa_image(path):
            return _kept(path) or by_name(path, IMAGE)
        kind = fits_kind(path)
        if kind == IMAGE:
            return of_image(path, image_header(path))
        if kind == SPECTRUM:
            return _of_spectrum(path)
    except Exception as e:  # (a header can hold anything)
        logger.info(f"Nothing can be said of {path}: {e}")
        return by_name(path)
    return by_name(path) if named_as_fits(path) else Facts()


def by_name(path, kind=""):
    """What the name of a file says of it, or that of its folder of its frequency."""
    from ..processing.companions import name_frequency

    when, frequency = observation_time(None, path, plain_date=True), name_frequency(path)
    frequency = frequency or name_frequency(os.path.dirname(path))
    timed = isinstance(when, datetime)
    return Facts(
        kind, when if timed else None, day=None if timed else when,
        source="" if frequency is None else f"{frequency:.2f} MHz",
    )


def of_image(path, header):
    """What the ``header`` of the image ``path`` says of it."""
    from ..processing.stokes import fits_stokes_labels, offered_planes

    frequency = plane_frequency(header)
    begins, day = _taken(header)
    return Facts(
        IMAGE, begins, None, day, short_name(header, path) if frequency is None else f"{frequency * 1e-6:.2f} MHz",
        (int(header.get("NAXIS1", 0)), int(header.get("NAXIS2", 0))), str(header.get("BUNIT") or "").strip(),
        tuple(offered_planes(fits_stokes_labels(header)) or ()) if frequency is not None else (),
    )


def _taken(header):
    """(the time, None) of a header, or (None, the day) if it has no more."""
    text = header_time(header)
    begins, midnight = utc_time(text), utc_time(f"{text}T00:00")
    return begins, midnight.date() if begins is None and midnight is not None else None


def _of_spectrum(path):
    """Of a dynamic spectrum: from when to when, and from which frequency to which,
    where its headers say so (or, of SolarViewer's own, the tables of its axes)."""
    from astropy.io import fits

    with fits.open(path, memmap=True, lazy_load_hdus=True) as hdul:
        named = {str(hdu.header.get("EXTNAME", "")).strip().upper(): hdu for hdu in hdul}
        header = (named.get("DYNAMIC_SPECTRUM") or hdul[0]).header
        band = named.get("FREQ_AXIS")
        ends = None if band is None else (float(band.data["FREQ_MHz"].min()), float(band.data["FREQ_MHz"].max()))
        return of_spectrum(header, ends)


def of_spectrum(header, ends=None):
    """What the ``header`` of a dynamic spectrum says of it. ``ends``: its frequencies (MHz),
    where another table has them."""
    begins, day = _taken(header)
    until = utc_time(str(header.get("DATE-END") or header.get("DATE_END") or ""))
    size = int(header.get("NAXIS1", 0) or 0), int(header.get("NAXIS2", 0) or 0)
    return Facts(
        SPECTRUM, begins, until if begins and until and until > begins else None, day,
        band_text(ends or _axis(header, "FREQ")), size if all(size) else (), str(header.get("BUNIT") or "").strip(),
    )


def _axis(header, named):
    """The ends, in MHz, of the first axis of a ``header`` whose name has ``named`` in it."""
    for axis in (1, 2):
        if named not in str(header.get(f"CTYPE{axis}", "")).upper():
            continue
        unit = (str(header.get(f"CUNIT{axis}") or "") or str(header[f"CTYPE{axis}"])).upper()
        scale = next((scale for word, scale in (("GHZ", 1e3), ("MHZ", 1.0), ("KHZ", 1e-3)) if word in unit), 1e-6)
        step, count = float(header.get(f"CDELT{axis}", 0) or 0), int(header.get(f"NAXIS{axis}", 0) or 0)
        first = float(header.get(f"CRVAL{axis}", 0) or 0) + (1 - float(header.get(f"CRPIX{axis}", 1) or 1)) * step
        ends = sorted((first * scale, (first + (count - 1) * step) * scale))
        return tuple(ends) if step and ends[0] > 0 else None
    return None


# --------------------------------------- of a CASA image, kept as it is opened


def _file_of(path):
    from .previews import file_of

    return file_of(path, ".json")


def keep_facts(path):
    """Keep what the CASA image ``path``, which the window has just opened, says of
    itself. (On the window's thread: CASA is asked, or was.) Where that does not go,
    a full disk say, its name will have to do."""
    try:
        info = casa_info(path)
        header = header_of_record(info.csys_record)
        frequency = plane_frequency(None, info.csys_record)
        begins, day = _taken(header)
        source = short_name(header, path) if frequency is None else f"{frequency * 1e-6:.2f} MHz"
        kept = [begins and begins.isoformat(), day and day.isoformat(), source, str(info.brightness_unit or "").strip()]
        target = _file_of(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(kept), encoding="utf-8")
    except Exception as e:
        logger.warning(f"What {path} says of itself could not be kept: {e}", exc_info=not isinstance(e, OSError))
    _facts.cache_clear()


def _kept(path):
    """What was kept of the CASA image ``path`` as it is now, None if nothing was."""
    try:
        kept = _file_of(path)
        if kept.stat().st_mtime < os.path.getmtime(path):
            return None
        begins, day, source, *unit = json.loads(kept.read_text(encoding="utf-8"))
        begins, day = begins and datetime.fromisoformat(begins), day and date.fromisoformat(day)
        return Facts(IMAGE, begins, None, day, source, unit="".join(unit))
    except (OSError, ValueError, TypeError):
        return None
