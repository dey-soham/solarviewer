"""
Header and coordinate-system reads shared by everything that loads an image.

Opening a file just to look at its header, Stokes axis or coordinate names
used to happen several times per load (once per reader). The readers here
cache what one open returns, keyed by the file's signature (path, mtime and
size), so a file is read again only after it changes on disk. Callers always
get their own copy, so changing what they get back cannot leak into the cache.
"""

import copy
import logging
import os
import threading
from collections import OrderedDict

from .fits_io import is_fits, readable_image_path

logger = logging.getLogger(__name__)

_MAX_ENTRIES = 32
_lock = threading.Lock()
_fits_headers = OrderedDict()
_casa_infos = OrderedDict()

# The sky axes as CASA names them (it also names helioprojective FITS axes,
# HPLN/HPLT, Right Ascension and Declination)
_SKY_AXIS_NAMES = (("Right Ascension", "Declination"), ("SOLAR-X", "SOLAR-Y"))


def sky_axes(axis_names):
    """Indices (x, y) of the two sky axes among a CASA image's axis names."""
    names = [str(name) for name in axis_names]
    for x_name, y_name in _SKY_AXIS_NAMES:
        if x_name in names and y_name in names:
            return names.index(x_name), names.index(y_name)
    raise ValueError(
        f"The image has no sky axes SolarViewer can show (its axes are "
        f"{', '.join(names)}); it needs Right Ascension and Declination, "
        f"or SOLAR-X and SOLAR-Y."
    )


def casa_obs_time(csys):
    """Observation time of a CASA image as an astropy Time, from its
    coordinate system (a coordsys tool, its record, or its epoch), or None if
    the image has no date: CASA then gives MJD 0, a day in 1858."""
    record = csys.torecord() if hasattr(csys, "torecord") else csys
    if not isinstance(record, dict):
        return None
    m0 = (record.get("obsdate") or record).get("m0") or {}
    try:
        mjd = float(m0["value"])
    except (KeyError, TypeError, ValueError):
        return None
    if m0.get("unit", "d") != "d" or mjd <= 0:
        return None
    from astropy.time import Time

    return Time(mjd, format="mjd")


def header_frequency(header):
    """The frequency (Hz) of a FITS image's first channel, or None if its
    header names none: on its frequency axis, or in the keywords that keep
    the frequency of an image without one."""
    from astropy import units as u

    for axis in range(1, 10):
        if not str(header.get(f"CTYPE{axis}", "")).strip().upper().startswith("FREQ"):
            continue
        try:
            first = float(header[f"CRVAL{axis}"]) + (
                1 - float(header.get(f"CRPIX{axis}", 1.0))
            ) * float(header.get(f"CDELT{axis}", 0.0))
            frequency = float(u.Unit(header.get(f"CUNIT{axis}") or "Hz").to(u.Hz, first))
        except (KeyError, TypeError, ValueError):
            continue
        if frequency > 0:
            return frequency
    # (CRVAL3 and CRVAL4: left of an axis that was dropped. A code of the
    # Stokes axis there is no frequency)
    for key in ("FREQ", "RESTFRQ", "RESTFREQ", "CRVAL3", "CRVAL4"):
        try:
            frequency = float(header.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if frequency > 1e6:
            return frequency
    return None


def header_frame(header):
    """What the sky axes of a FITS ``header`` are in: "solar" (Solar X/Y),
    "radec" or None."""
    axes = [str(header.get(key, "")).upper() for key in ("CTYPE1", "CTYPE2")]
    if any(name in axis for axis in axes for name in ("HPLN", "HPLT", "SOLAR")):
        return "solar"
    return "radec" if "RA" in axes[0] or "DEC" in axes[1] else None


def sky_frame(path):
    """As header_frame, for the image ``path`` (None too if it cannot be read)."""
    try:
        if is_fits(path):
            return header_frame(fits_header(path))
        csys = casa_info(path).coordsys()
        frame = str(csys.referencecode("direction") or "").upper()
        names = [name.upper() for name in csys.names()]
        if "SUN" in frame or "SOLAR-X" in names or "SOLAR-Y" in names:
            return "solar"
        if "J2000" in frame or "RIGHT ASCENSION" in names or "DECLINATION" in names:
            return "radec"
    except Exception as e:
        logger.debug(f"No sky frame of {path}: {e}")
    return None


def brightness_unit(path):
    """The unit of the values of the image ``path`` as it names it, or ""."""
    unit = fits_header(path).get("BUNIT") if is_fits(path) else casa_info(path).brightness_unit
    return str(unit or "").strip()


def file_signature(path):
    """Identity of ``path``'s current contents, or None if it cannot be read.

    For a CASA image (a directory) this covers every file inside it, so
    rewriting the pixels or the header changes the signature.
    """
    try:
        if os.path.isdir(path):
            entries = []
            for root, _dirs, files in os.walk(path):
                for name in files:
                    full = os.path.join(root, name)
                    stat = os.stat(full)
                    entries.append(
                        (os.path.relpath(full, path), stat.st_mtime_ns, stat.st_size)
                    )
            return (os.path.abspath(path), tuple(sorted(entries)))
        stat = os.stat(path)
        return (os.path.abspath(path), stat.st_mtime_ns, stat.st_size)
    except (OSError, TypeError):
        return None


def _cache_get(cache, signature):
    if signature is None:
        return None
    with _lock:
        value = cache.get(signature)
        if value is not None:
            cache.move_to_end(signature)
        return value


def _cache_put(cache, signature, value):
    if signature is None:
        return
    with _lock:
        cache[signature] = value
        cache.move_to_end(signature)
        while len(cache) > _MAX_ENTRIES:
            cache.popitem(last=False)


def coordsys_from_record(record):
    """A new ``casatools.coordsys`` built from ``coordsys.torecord()`` output."""
    from . import dependencies  # noqa: F401  (sqlite3 goes before casatools)
    from casatools import coordsys

    csys = coordsys()
    csys.fromrecord(copy.deepcopy(record))
    return csys


class CasaInfo:
    """What ``ia.open`` of an image reports: summary, coordsys, beam, units."""

    def __init__(self, summary, csys_record, beam, brightness_unit):
        self.summary = summary
        self.csys_record = csys_record
        self.beam = beam
        self.brightness_unit = brightness_unit

    @classmethod
    def from_image_tool(cls, ia_tool, summary=None):
        """Collect the info from an open ``casatools.image``."""
        return cls(
            summary if summary is not None else ia_tool.summary(),
            ia_tool.coordsys().torecord(),
            ia_tool.restoringbeam(),
            ia_tool.brightnessunit(),
        )

    def coordsys(self):
        """A new ``casatools.coordsys`` equal to the image's."""
        return coordsys_from_record(self.csys_record)

    def copy(self):
        return copy.deepcopy(self)


def remember_casa_info(signature, info):
    """Store info read elsewhere (e.g. while reading pixels) for ``signature``."""
    _cache_put(_casa_infos, signature, info)


def remember_fits_header(signature, header):
    _cache_put(_fits_headers, signature, header)


def casa_info(imagename):
    """:class:`CasaInfo` for ``imagename``, opening the image only on a cache miss.

    Raises whatever opening the image raises.
    """
    signature = file_signature(imagename)
    info = _cache_get(_casa_infos, signature)
    if info is None:
        from .dependencies import IA

        ia_tool = IA()
        ia_tool.open(readable_image_path(imagename))
        try:
            info = CasaInfo.from_image_tool(ia_tool)
        finally:
            ia_tool.close()
        _cache_put(_casa_infos, signature, info)
    return info.copy()


def fits_header(imagename):
    """Primary-HDU header (an astropy ``Header``) of ``imagename``'s readable copy.

    Same as ``fits.getheader(readable_image_path(imagename))``, but the file
    is opened only on a cache miss. Raises whatever opening it raises.
    """
    signature = file_signature(imagename)
    header = _cache_get(_fits_headers, signature)
    if header is None:
        from astropy.io import fits

        with fits.open(readable_image_path(imagename), memmap=True) as hdul:
            header = hdul[0].header.copy()
        _cache_put(_fits_headers, signature, header)
    return header.copy()
