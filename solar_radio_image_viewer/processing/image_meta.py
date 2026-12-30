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
import math
import os
import re
import threading
import warnings
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import lru_cache

import numpy as np

from .fits_io import _image_hdu_index, is_fits, mend_header, readable_image_path, sky_axes_first, why_not_read
from .solar_axes import use_standard_axes

logger = logging.getLogger(__name__)

_MAX_ENTRIES = 32
_lock = threading.Lock()
_fits_headers = OrderedDict()
_extension_headers = OrderedDict()  # (of a file's own, which its readable copy's is not)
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
    named = ", ".join(name for name in names if name.strip())
    raise ValueError(
        f"The image has no sky axes SolarViewer can show "
        f"({f'its axes are {named}' if named else 'its axes have no names'}); it needs "
        f"Right Ascension and Declination, or SOLAR-X and SOLAR-Y."
    )


_CASA_DAY_0 = "1858-11-17"  # (MJD 0: the date CASA gives an image without one)


def casa_obs_time(csys):
    """Observation time of a CASA image as an astropy Time (UTC), from its
    coordinate system (a coordsys tool, its record, or its epoch), or None if
    the image has no date: CASA then gives MJD 0, a day in 1858."""
    record = csys.torecord() if hasattr(csys, "torecord") else csys
    if not isinstance(record, dict):
        return None
    epoch = record.get("obsdate") or record
    m0 = epoch.get("m0") or {}
    try:
        mjd = float(m0["value"])
    except (KeyError, TypeError, ValueError):
        return None
    if m0.get("unit", "d") != "d" or mjd <= 0:
        return None
    from astropy.time import Time

    scale, ahead = _SCALES.get(str(epoch.get("refer")).upper(), ("utc", 0))
    return Time(mjd, ahead / 86400, format="mjd", scale=scale).utc


FRAMES = {"solar": "Solar XY", "radec": "RA/Dec"}
NO_SKY = "The image has no sky coordinates"  # (neither of these)


def header_frame(header):
    """What the sky axes of a FITS ``header`` are in: "solar" (Solar X/Y),
    "radec" or None."""
    axes = [str(header.get(key, "")).upper() for key in ("CTYPE1", "CTYPE2")]
    if any(name in axis for axis in axes for name in ("HPLN", "HPLT", "SOLAR")):
        return "solar"
    return "radec" if "RA" in axes[0] or "DEC" in axes[1] else None


def magnetograph_shows(header, filename=""):
    """What an image of HMI, MDI or GONG shows: "magnetogram", "velocity" or
    "continuum" (the brightness), by its unit, else by what its header or
    the name of its file calls it."""
    unit = str(header.get("BUNIT") or "").lower().replace(" ", "")
    if unit in ("g", "t", "mt") or unit.startswith(("gauss", "mx/", "tesla")):
        return "magnetogram"
    if unit in ("m/s", "cm/s", "km/s"):
        return "velocity"
    named = [str(header.get(key) or "") for key in ("CONTENT", "DPC_OBSR")] + [os.path.basename(filename)]
    named = " ".join(named).lower()
    for shows, words in (
        ("magnetogram", ("magnet",)),
        ("velocity", ("doppler", "velocity")),
        ("continuum", ("continuum", "intensity", "ic_", "halpha", "h-alpha")),
    ):
        if any(word in named for word in words):
            return shows
    return "continuum" if unit.startswith(("dn", "ct", "count", "adu")) else "magnetogram"


def sky_frame(path):
    """As header_frame, for the image ``path`` (None too if it cannot be read)."""
    try:
        if is_fits(path):
            return header_frame(_header_kept(path))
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
    unit = _header_kept(path).get("BUNIT") if is_fits(path) else casa_info(path).brightness_unit
    return str(unit or "").strip()


def flux_scale(unit):
    """Which of the units the viewer converts between the brightness ``unit``
    is: "jy" (Jy/beam, or mJy/beam), "k", or None for any other."""
    from .maps import is_kelvin, jansky_per_beam

    return "k" if is_kelvin(unit) else None if jansky_per_beam(unit) is None else "jy"


def unit_of_most(counts):
    """The unit that the values of several images are shown in, "" without any:
    ``counts`` says how many are in which, and it is that of most. Where as many
    are in K as in Jy/beam it is the latter: a map in K is made of an image, and
    saved beside it."""
    return max(counts, key=lambda unit: (counts[unit], flux_scale(unit) == "jy", unit), default="")


def own_view(path):
    """(sky frame, flux_scale) that the image ``path`` is in itself."""
    return sky_frame(path), flux_scale(brightness_unit(path))


def file_signature(path):
    """Identity of ``path``'s current contents, or None if it cannot be read.

    For a CASA image (a directory) this covers every file inside it, so
    rewriting the pixels or the header changes the signature.
    """

    def unread(error):  # (else a directory that may not be read is one without files)
        raise error

    try:
        if os.path.isdir(path):
            entries = []
            for root, _dirs, files in os.walk(path, onerror=unread):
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


_asked = threading.local()  # .files: path -> its signature, within disk_asked_once


@contextmanager
def disk_asked_once():
    """While the window loads and draws an image, on its thread: the disk is
    asked once what is in each file, not again at every look at its header. A
    CASA image has many files, and a network disk can be slow to answer."""
    outer = getattr(_asked, "files", None)
    _asked.files = {} if outer is None else outer
    try:
        yield
    finally:
        _asked.files = outer


def known_signature(path):
    """file_signature, without asking the disk again within disk_asked_once."""
    files = getattr(_asked, "files", None)
    if files is None or not path:
        return file_signature(path)
    path = os.path.abspath(path)
    if path not in files:
        files[path] = file_signature(path)
    return files[path]


def note_signature(signature):
    """The file was just read, with this ``signature``."""
    files = getattr(_asked, "files", None)
    if files is not None and signature is not None:
        files[signature[0]] = signature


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


def axis_units(csys):
    """The units of the x and of the y axis of the CASA coordinate system
    ``csys``: SOLAR-X and SOLAR-Y are in arcsec where the image does not say."""
    units = list(csys.units()[:2])
    if all(units):
        return units
    return [
        unit or ("arcsec" if name.upper().startswith("SOLAR") else "") for name, unit in zip(csys.names()[:2], units)
    ]


@lru_cache(maxsize=None)
def _in_degrees(unit):
    """How many degrees one ``unit`` of an axis is. (One made by CASA from nothing but
    pixels is in arcmin, written ', which astropy does not read.)"""
    from astropy import units as u

    marks = {"'": u.arcmin, '"': u.arcsec}
    return (marks.get(unit) or u.Unit(unit)).to(u.deg)


def axis_degrees(csys):
    """How many degrees one of the units of the x and of the y axis of the
    CASA coordinate system ``csys`` is."""
    return [_in_degrees(unit) for unit in axis_units(csys)]


def pixel_steps(csys):
    """How far one pixel along x and one along y go on the sky, in degrees
    along its two axes, by the CASA coordinate system ``csys``: a 2x2 matrix
    of which each is a column. The increments of an image whose pixel grid is
    turned against the sky are not the sizes of its pixels unless they are
    square: the turn holds the rest."""
    increments = csys.increment()["numeric"][0:2]
    return np.diag([float(v) * unit for v, unit in zip(increments, axis_degrees(csys))]) @ pixel_turn(csys)


def pixel_turn(csys):
    """How the pixel grid of the CASA coordinate system ``csys`` is turned
    against its axes: a 2x2 matrix that goes with its increments, whose sizes
    and signs CASA chooses (not those of the CDELT of a FITS header)."""
    on_sky = "Direction" in [str(kind) for kind in csys.coordinatetype()]
    # (CASA gives the matrix by its columns; a linear one is of all its axes)
    return np.array(csys.lineartransform("direction" if on_sky else "linear")).T[:2, :2]


def pixel_scales_deg(csys):
    """Degrees per pixel along x and y of the CASA coordinate system ``csys``,
    by the axes' own units (radians on the sky, arcsec on linear solar axes)."""
    return [float(v) for v in np.hypot(*pixel_steps(csys))]


_ARCSEC = {
    "deg": 3600.0, "degree": 3600.0, "degrees": 3600.0, "rad": math.degrees(1) * 3600,
    "arcmin": 60.0, "arcsec": 1.0, "arcsecs": 1.0, "arcseconds": 1.0,
}


def pointing(header):
    """Solar X and Y in arcsec of the middle of the image with this FITS
    ``header``; () if it is not in these, or does not say. (For thousands of
    headers: as on a flat sky, which near the Sun is less than a pixel off.)"""
    steps = sky_steps(header) if header_frame(header) == "solar" else None
    if steps is None:
        return ()
    try:
        away = [(float(header[f"NAXIS{axis}"]) + 1) / 2 - float(header.get(f"CRPIX{axis}", 0)) for axis in (1, 2)]
        start = [axis_arcsec(header, axis) * float(header.get(f"CRVAL{axis}", 0)) for axis in (1, 2)]
    except (KeyError, TypeError, ValueError):
        return ()
    middle = start + steps @ away
    return tuple(round(float(value), 3) for value in middle) if np.isfinite(middle).all() else ()


def axis_arcsec(header, axis):
    """How many arcsec the unit of the sky ``axis`` (1 or 2) of a FITS
    ``header`` has; None if it is no angle."""
    usual = "arcsec" if header_frame(header) == "solar" else "deg"
    return _ARCSEC.get(str(header.get(f"CUNIT{axis}") or usual).strip().lower())


def sky_steps(header):
    """How far in arcsec one pixel along x and one along y go along the two sky
    axes of a FITS ``header``: a 2x2 matrix of which each is a column. None if
    it does not say. (As coordinates/sky_grid.sky_wcs has it, for thousands of
    headers.)"""
    units = [axis_arcsec(header, axis) for axis in (1, 2)]
    if header_frame(header) is None or None in units:
        return None

    def matrix(name, diagonal):
        return [
            [float(header.get(f"{name}{row}_{column}", diagonal * (row == column))) for column in (1, 2)] for row in (1, 2)
        ]

    try:
        if "CD1_1" in header or "CD1_2" in header:
            return np.diag(units) @ matrix("CD", 0)
        sizes = np.diag([unit * float(header.get(f"CDELT{axis}", 1)) for axis, unit in enumerate(units, 1)])
        angle = math.radians(float(header.get("CROTA2") or 0))
        if angle and "PC1_1" not in header and "PC1_2" not in header:
            return np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]]) @ sizes
        return sizes @ matrix("PC", 1)
    except (TypeError, ValueError):  # (words, where a number should be)
        return None


def beam_in_pixels(major, minor, angle, steps, solar=False):
    """How a beam lies on the pixels of an image: its major and minor axis in
    pixels, and the angle in degrees from the x axis towards the y axis at
    which the major one is. ``angle`` is its position angle, from the north of
    the image's frame through the east: where RA grows, but where Solar X
    falls (``solar``). ``steps`` are the image's pixel_steps, in the unit of
    ``major`` and ``minor``."""
    turn, east = math.radians(angle), -1 if solar else 1
    axes = np.array(
        [[east * math.sin(turn) * major, east * math.cos(turn) * minor],
         [math.cos(turn) * major, -math.sin(turn) * minor]]
    )
    ways, sizes, _ = np.linalg.svd(np.linalg.solve(steps, axes))
    at = math.degrees(math.atan2(ways[1, 0], ways[0, 0]))
    return float(sizes[0]), float(sizes[1]), (at + 90) % 180 - 90


def world_degrees(csys, x, y):
    """The world position in degrees of pixel (x, y) of ``csys``, by the
    axes' own units and the image's projection."""
    world = csys.toworld([x, y] + [0] * (csys.naxes() - 2))["numeric"][0:2]
    return [float(v) * unit for v, unit in zip(world, axis_degrees(csys))]


def _summary(ia_tool):
    """What the viewer needs of ``ia.summary()``, which lists the beam of
    every plane besides: of a cube with 1000 channels that takes a third of a
    second, and CASA fails at it where there is no rest frequency."""
    csys = ia_tool.coordsys()
    names = csys.names()
    return {
        "axisnames": [names[world] for world in csys.axesmap(toworld=True)],
        "shape": ia_tool.shape(),
        "hasmask": any(ia_tool.maskhandler("default")),
    }


def beam_shown(ia_tool, channel=0):
    """The beam ({} without one) of the image open in ``ia_tool``: of one with
    a beam for each plane, as the cubes of tclean have, that of ``channel``
    (from 0). They are not all asked for, which takes longer the more there are."""
    return ia_tool.restoringbeam(channel=channel, polarization=0)


def _coordsys(ia_tool):
    """The coordinate system of the image open in ``ia_tool``, with the axes of
    the sky for its first two, as all who use it take them (a CASA image may
    have others before them). CASA leaves out the CROTA of axes in plain
    numbers, the roll of a LASCO or Hinode image in SOLAR-X: it is put in
    here, so that all who ask where a pixel is agree."""
    csys = ia_tool.coordsys()
    names, kinds = [str(name) for name in csys.names()], [str(kind) for kind in csys.coordinatetype()]
    if "Direction" in kinds and sky_axes(names) != (0, 1):
        sky = kinds.index("Direction")
        csys.reorder([sky] + [kind for kind in range(len(kinds)) if kind != sky])
    if not names[0].upper().startswith("SOLAR"):
        return csys
    from ..coordinates.sky_grid import sky_wcs

    try:
        path = ia_tool.name(strippath=False)  # (CASA has none for an image in double precision)
        if not is_fits(path):
            return csys
        own = sky_wcs(fits_header(path)).wcs
        if own.has_crota() and not own.has_cd():
            turn = np.array(csys.lineartransform("linear"))  # (of all its axes)
            turn[:2, :2] = own.get_pc().T
            csys.setlineartransform("linear", turn)
    except Exception as e:
        logger.info("How the pixels of an image are turned cannot be read: %s", e)
    return csys


class CasaInfo:
    """What ``ia.open`` of an image reports: summary, coordsys, beam, units."""

    def __init__(self, summary, csys_record, beam, brightness_unit):
        self.summary = summary
        self.csys_record = csys_record
        self.beam = beam
        self.brightness_unit = brightness_unit

    @classmethod
    def from_image_tool(cls, ia_tool):
        """Collect the info from an open ``casatools.image``."""
        record, said = _coordsys(ia_tool).torecord(), _said_of_the_sun(ia_tool)
        if said:
            record["said"] = said  # (a coordsys tool leaves it out)
        return cls(_summary(ia_tool), record, beam_shown(ia_tool), ia_tool.brightnessunit())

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


def casa_info_kept(imagename):
    """:class:`CasaInfo` for ``imagename`` if it was opened before and is as it was, else
    None: CASA is not asked."""
    info = _cache_get(_casa_infos, known_signature(imagename))
    return None if info is None else info.copy()


def casa_info(imagename):
    """:class:`CasaInfo` for ``imagename``, opening the image only on a cache miss.

    Raises whatever opening the image raises, or RuntimeError, as CASA does, with the
    reason why nothing can be read of it.
    """
    signature = known_signature(imagename)
    info = _cache_get(_casa_infos, signature)
    if info is None:
        from .dependencies import IA

        why, _advice = why_not_read(imagename)
        if why:
            raise RuntimeError(why)
        ia_tool = IA()
        ia_tool.open(readable_image_path(imagename))
        try:
            info = CasaInfo.from_image_tool(ia_tool)
        finally:
            ia_tool.close()
        _cache_put(_casa_infos, signature, info)
    return info.copy()


def sky_shape(imagename):
    """The size of an image file in pixels, (x, y). Raises what casa_info
    does, and ValueError for an image without sky axes."""
    summary = casa_info(imagename).summary
    x_idx, y_idx = sky_axes(summary["axisnames"])
    return int(summary["shape"][x_idx]), int(summary["shape"][y_idx])


def fits_header(imagename):
    """Primary-HDU header (an astropy ``Header``) of ``imagename``'s readable copy.

    Same as ``fits.getheader(readable_image_path(imagename))``, but the file
    is opened only on a cache miss. Raises whatever opening it raises.
    """
    return _header_kept(imagename).copy()


def _header_kept(imagename):
    """The header itself of which fits_header gives a copy: only to be read. (To copy its
    hundred lines takes longer than all that is looked up in it.)"""
    signature = known_signature(imagename)
    header = _cache_get(_fits_headers, signature)
    if header is None:
        from astropy.io import fits

        with fits.open(readable_image_path(imagename), memmap=True) as hdul:
            header = hdul[0].header.copy()
        mend_header(header)  # (of a file of which no copy could be written)
        _cache_put(_fits_headers, signature, header)
    return header


def file_header(imagename):
    """The header of the image in the FITS file ``imagename`` as it is there,
    also how its values are stored; its sky axes alone are in the words and
    the order all that reads images knows. Reads the file each time."""
    from astropy.io import fits

    with fits.open(imagename, memmap=True) as hdul:
        index = _image_hdu_index(hdul)
        header = hdul[index or 0].header.copy()
        if index is not None:
            header.extend(hdul[0].header, unique=True)
    mend_header(header)
    use_standard_axes(header)
    return sky_axes_first(header)


def image_header(imagename):
    """What the header of the image in the FITS file ``imagename`` says of it:
    that of fits_header (but for how the values are stored), read without
    unpacking a compressed image. For many files, whose copies would fill the
    disk."""
    signature = known_signature(imagename)
    header = _cache_get(_fits_headers, signature)
    if header is None:
        header = _cache_get(_extension_headers, signature)
    if header is None:
        header = file_header(imagename)
        _cache_put(_extension_headers if "XTENSION" in header else _fits_headers, signature, header)
    return header.copy()


def casa_header(folder):
    """Header text of the CASA image in ``folder``, read in a worker process
    (CASA's tools may not be used on two threads at once)."""
    from .series_pool import series_pool

    return series_pool.submit(f"{__package__}.metadata", "casa_header_text", folder).result()


# Where headers say when an image was taken: the first that gives a whole time
# counts (images of the Nancay Radioheliograph have the day in DATE-OBS and
# the time in DATE_OBS). DATE-BEG is the standard's word for the start,
# STARTOBS that of IRIS; T_OBS, of SDO and MDI, is the middle of the exposure.
# DATE is none of them: the file was written then.
_START_KEYS = "DATE-OBS", "DATE_OBS", "DATE-BEG", "DATE_BEG", "STARTOBS"
_CLOCK_KEYS = "TIME-OBS", "TIME_OBS"  # (beside a day alone: SOHO, GONG)
_OTHER_KEYS = "T_OBS", "DATE-AVG"
_DAY_NUMBER_KEYS = "MJD-OBS", "MJD_OBS", "MJD-BEG"

# The scales of time that are not UTC, as TIMESYS or the end of a text names
# them: what astropy calls each, and the seconds to add for that
_SCALES = {
    "TAI": ("tai", 0), "IAT": ("tai", 0), "GPS": ("tai", 19),
    "TT": ("tt", 0), "TDT": ("tt", 0), "ET": ("tt", 0), "TDB": ("tdb", 0),
}


def header_time(header):
    """When the image with the FITS ``header`` was taken, in UTC: "2023-03-10T
    13:25:00.3"; or the day alone, "2023-03-10", where it gives no more; or
    what it says, where that cannot be read; None where it says nothing.

    Whatever wants the time of an image asks here (utc_time makes a datetime
    of it), so that its title, the Sun's place, a series, a video and the
    lists of its events agree."""

    def texts(keys):
        found = (str(header.get(key) or "").strip() for key in keys)
        return [text for text in found if text and not text.startswith(_CASA_DAY_0)]

    scale = _scale_of(header)
    starts, clocks = texts(_START_KEYS), texts(_CLOCK_KEYS)
    joined = [f"{day}T{clock}" for day in starts for clock in clocks[:1]]
    for text in starts + joined + texts(_OTHER_KEYS):
        when = _in_utc(text, scale)
        if when is not None:
            return _written(when, text)
    days = [when for when in (utc_time(f"{text}T00:00") for text in starts) if when is not None]
    for text in texts(_DAY_NUMBER_KEYS):
        when = _of_day_number(text, scale)
        if when is not None and not (days and when == days[0]):  # (the day again)
            return _written(when)
    if days:
        return days[0].date().isoformat()
    return next(iter(starts + texts(_OTHER_KEYS)), None)


def observation_time(header, path="", plain_date=False):
    """When an image was taken as a naive UTC datetime, or None: by its FITS
    ``header`` (header_time), else by a date in the name of the file
    ``path``. A day alone is its 00:00, with ``plain_date`` a date."""
    text = header_time(header or {})
    when, day = utc_time(text), utc_time(f"{text}T00:00")
    if day is not None:  # (the header gives the day alone)
        return day.date() if plain_date else day
    return when or _time_in_name(os.path.basename((path or "").rstrip("/")), plain_date)


# Dates in file names, those with a time of day first. A fraction of the second
# stands after a point (after "_" there are numbers of other things, too)
_FRACTION = r"(?P<part>\.\d{1,6}(?![0-9A-Ya-z]))?"
_NAMED_TIMES = [re.compile(pattern) for pattern in (
    r"\d{4}[-_]\d{2}[-_]\d{2}[-_T]\d{2}[-_]\d{2}[-_]\d{2}" + _FRACTION, r"\d{8}[-_T]\d{6}" + _FRACTION,
    r"\d{4}[-_]\d{2}[-_]\d{2}", r"\d{8}",
)]


def says_the_fraction(path):
    """Whether the time in the name of the file ``path`` has a fraction of the
    second: "13_26_05.0", not "13_26_05"."""
    found = [pattern.search(os.path.basename(path)) for pattern in _NAMED_TIMES[:2]]
    return any(one and one["part"] for one in found)


def _time_in_name(name, plain_date):
    for pattern in _NAMED_TIMES:
        found = pattern.search(name)
        if found is None:
            continue
        part = found.groupdict().get("part") or ""
        digits = re.sub(r"\D", "", found[0][: len(found[0]) - len(part)])
        timed = len(digits) == 14
        try:
            when = datetime.strptime(digits, "%Y%m%d%H%M%S" if timed else "%Y%m%d")
        except ValueError:
            continue
        if part:
            when += timedelta(microseconds=round(float(part) * 1e6))
        return when.date() if plain_date and not timed else when
    return None


def _scale_of(header):
    """The scale of time a FITS ``header`` names, "" for none. That GONG's
    magnetograms have GPS time stands only in the comments of theirs."""
    said = [str(header.get(key) or "").strip().upper() for key in ("TIMESYS", "TELESCOP", "IMTYPE", "DTYPE")]
    return said[0] or ("GPS" if said[1].endswith("GONG") and said[2:] == ["MAGNETIC", "OBSERVE"] else "")


def _in_utc(text, scale):
    """The naive UTC datetime of the time ``text`` of the ``scale`` a header
    names (its TIMESYS), or of the one ``text`` names itself, as SDO's do
    ("2023.03.10_13:25:37.30_TAI"); None for what is no time."""
    named = re.fullmatch(r"(.*\d)[\s_]*(TAI|UTC?|TT|TDB|GPS)", text, re.IGNORECASE)
    if named:
        text, scale = named[1], named[2].upper()
    when = utc_time(text)
    if when is None or scale not in _SCALES or text.upper().endswith("Z"):
        return when
    from astropy.time import Time

    name, ahead = _SCALES[scale]
    return to_ten_microseconds(Time(when + timedelta(seconds=ahead), scale=name).utc.to_datetime())


def _of_day_number(text, scale):
    """The same of a modified Julian day, to the millisecond (headers seldom
    write enough digits for more)."""
    from astropy.time import Time

    try:
        day = float(text)
        if not day > 0:
            return None
        name, ahead = _SCALES.get(scale, ("utc", 0))
        when = Time(day, ahead / 86400, format="mjd", scale=name).utc.to_datetime()
    except (ValueError, OverflowError):
        return None
    return when + timedelta(microseconds=round(when.microsecond, -3) - when.microsecond)


def _written(when, text=""):
    """``when`` as headers write it, its seconds with the decimals they have
    in ``text``: or the titles of a series would change their width."""
    fraction = f"{when.microsecond:06d}"
    found = re.search(r":\d\d\.(\d+)", text)
    decimals = max(len(fraction.rstrip("0")), min(6, len(found[1])) if found else 0)
    return when.isoformat(timespec="seconds") + (f".{fraction[:decimals]}" if decimals else "")


def set_time(header, when):
    """Have the FITS ``header`` (or a dict of one) say that its image was
    taken at ``when``, a naive UTC datetime."""
    header["DATE-OBS"] = when.isoformat(timespec="microseconds")
    header["TIMESYS"] = "UTC"


_TIME = re.compile(
    r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})[T _]+(\d{1,2}):(\d{1,2})(?::(\d{1,2}(?:\.\d*)?))?"
    r"\s*(?:Z|UTC?|([+-])(\d{2}):?(\d{2}))?",
    re.IGNORECASE,
)
_NAMED_MONTH = re.compile(r"(\d{1,2})-([a-z]{3})-(\d{4}|\d\d)(?!\d)", re.IGNORECASE)  # "01-May-23"
_MONTHS = "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"


def _with_month_numbered(found):
    day, month, year = found[1], found[2].lower(), found[3]
    if month not in _MONTHS:
        return found[0]
    if len(year) == 2:
        year = ("19" if int(year) >= 50 else "20") + year
    return f"{year}-{_MONTHS.index(month) + 1}-{day}"


def utc_time(text):
    """The naive UTC datetime of a time as headers write it ("2023-03-10T
    13:25:00.3", with a space, slashes or dots, a month by its name, a zone,
    60 seconds), or None. A date alone is no time: the hour is not known."""
    text = re.sub(r"^(\d\d)/(\d\d)/(\d\d)(?!\d)", r"19\3-\2-\1", str(text or "").strip())  # (FITS before 1998)
    found = _TIME.fullmatch(_NAMED_MONTH.sub(_with_month_numbered, text, count=1))
    if found is None:
        return None
    year, month, day, hour, minute = (int(v) for v in found.groups()[:5])
    second = float(found[6] or 0)
    if hour > 24 or minute > 59 or second >= 61:
        return None
    try:
        when = datetime(year, month, day) + timedelta(hours=hour, minutes=minute, seconds=second)
        if found[7]:
            zone = timedelta(hours=int(found[8]), minutes=int(found[9]))
            when += -zone if found[7] == "+" else zone
    except (ValueError, OverflowError):  # (the 31st of February)
        return None
    return when


def record_time(csys_record):
    """The observation time of a CASA image as a naive UTC datetime, from its
    coordsys record, or None."""
    when = casa_obs_time(csys_record)
    return None if when is None else to_ten_microseconds(when.to_datetime())


def _said_of_the_sun(ia_tool):
    """What a CASA image has kept of the header of the FITS file it was made of that says
    where the Sun is in its RA/Dec, in the words of a header (observer.own_sun); {} if nothing."""
    from ..coordinates.observer import own_sun

    try:
        kept = {key.upper(): value for key, value in (ia_tool.miscinfo() or {}).items()}
        said = {key: kept[key] for key in ("SIMPLVER", "RECENTRE", "PIPELINE") if key in kept}
        lines = [str(line) for line in ia_tool.history(False) if "SolarViewer" in line]
        own = own_sun({**said, "HISTORY": lines})
    except Exception as e:  # (it can have a list under such a name)
        logger.info("What an image says beside its coordinates cannot be read: %s", e)
        return {}
    if not own.aberration and not own.for_the_earth:
        return {}
    return said if own.whose == "the pipeline" else {"RADESYS": "GCRS"}  # (as SolarViewer had it)


def with_said(record, other):
    """The coordsys ``record`` of a CASA image with what the image says of the Sun in its RA/Dec
    (_said_of_the_sun), which casa_info has put into ``other`` and no coordsys tool knows."""
    return dict(record, said=other["said"]) if other.get("said") else record


def header_of_record(csys_record):
    """What a FITS header would say of when a CASA image was taken, by which telescope
    and where that is, and of its RA/Dec (not of its pixels), by the coordsys record of the image."""
    record, said = csys_record or {}, {}
    sky = next((part for name, part in record.items() if name.startswith("direction")), {})
    if [str(name) for name in sky.get("axes", ())] == ["Right Ascension", "Declination"]:
        said.update(zip(("CTYPE1", "CTYPE2"), (f"{axis}{sky['projection']}" for axis in ("RA---", "DEC--"))))
        said.update((f"CRVAL{axis}", float(value) * _in_degrees(str(unit))) for axis, value, unit in zip((1, 2), sky["crval"], sky["units"]))
        said["RADESYS"] = str(sky["system"])
        if sky["system"] in ("J2000", "B1950"):
            said["RADESYS"], said["EQUINOX"] = ("FK5", 2000.0) if sky["system"] == "J2000" else ("FK4", 1950.0)
        said.update(record.get("said") or {})
    when = record_time(record)
    if when is not None:
        said["DATE-OBS"] = when.isoformat()
    if record.get("telescope"):
        said["TELESCOP"] = str(record["telescope"])
    place = record.get("telescopeposition") or {}
    lon, lat, radius = (float((place.get(part) or {}).get("value", 0)) for part in ("m0", "m1", "m2"))
    if radius > 6e6:  # (from the middle of the Earth: else it says no place)
        towards = math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)
        said.update((f"OBSGEO-{axis}", radius * along) for axis, along in zip("XYZ", towards))
    return said


def to_ten_microseconds(when):
    """The datetime ``when`` made of a day number or of a large number of
    seconds: in floating point these are good to some microseconds, and
    05.299999 s would be shown as 05.2."""
    return when + timedelta(microseconds=round(when.microsecond, -1) - when.microsecond)


SOON = 0.5  # seconds: two times that are no further apart are not said to be


def offset_text(seconds):
    """"+2.4 s", "−3 min 29 s", "+1 h 05 min", "+2 d 03 h", "+27 d"; "" for next
    to nothing."""
    if abs(seconds) < SOON:
        return ""
    sign, tenths = "+" if seconds > 0 else "−", round(10 * abs(seconds))
    if tenths < 600:
        return f"{sign}{tenths / 10:.1f} s"
    minutes, rest = divmod(round(abs(seconds)), 60)
    if minutes < 60:
        return f"{sign}{minutes} min {rest:02d} s"
    hours, rest = divmod(round(abs(seconds) / 60), 60)
    if hours < 24:
        return f"{sign}{hours} h {rest:02d} min"
    days, rest = divmod(round(abs(seconds) / 3600), 24)
    return f"{sign}{days} d {rest:02d} h" if days < 10 else f"{sign}{round(days + rest / 24)} d"


# What is above it (Hz; below a wavelength of 6 micrometres) is light: it goes by
# its wavelength, and nothing that is done with radio images can be done with it
LIGHT = 5e13


def _in_hertz(values, unit):
    """Radio frequencies in Hz (an array, or one), or None for what cannot be
    any. Without a unit they are Hz, as FITS has it: numbers too small for
    that are not guessed at."""
    from astropy import units as u

    unit = str(unit or "").strip()
    try:
        # (6 for MHz: a power of ten, as the Nancay Radioheliograph has it)
        scale = 10.0 ** int(unit) if unit.isdigit() else u.Unit(unit or "Hz").to(u.Hz)
        frequencies = np.asarray(values, dtype=float) * scale
    except (TypeError, ValueError):
        return None
    radio = (frequencies > (0 if unit else 1e6)) & (frequencies < LIGHT)
    return frequencies if np.all(radio) else None  # (not so of NaN)


# The other spectral axes FITS has: velocities and wavelengths (VELO-LSR and
# FELO-HEL are AIPS's)
OTHER_SPECTRAL_AXES = ("VRAD", "VELO", "VOPT", "FELO", "WAVE", "AWAV", "ZOPT", "BETA")


def _channels_of_record(channels, csys_record):
    """The ``channels`` (their numbers, from 0) of the spectral axis of a
    coordsys record, as (values, unit); (None, None) without such an axis."""
    for name, part in (csys_record or {}).items():
        if name.startswith("spectral"):
            axis = part.get("wcs")
            if axis is None:  # (channels that are not evenly spaced)
                table = part["tabular"]
                return np.interp(channels, table["pixelvalues"], table["worldvalues"]), part["unit"]
            kind = str(axis.get("ctype") or "FREQ").upper()
            if not kind.startswith("FREQ"):
                # A velocity without a rest frequency to make one of: CASA
                # says Hz of it all the same
                return None, None
            steps = (channels - axis["crpix"]) * axis["cdelt"] * axis.get("pc", 1.0)
            if kind.endswith("-LOG"):
                return axis["crval"] * np.exp(steps / axis["crval"]), part["unit"]
            return axis["crval"] + steps, part["unit"]
    return None, None


def _channels_of_header(channels, header):
    """The same from the axes of a FITS ``header``: also from one the pixels
    have lost and the header has not, as CASA reads it."""
    for axis in range(1, 10):
        kind = str(header.get(f"CTYPE{axis}", "")).strip().upper()
        if kind[:4] == "FREQ" and not kind.endswith("-LOG"):
            step = header.get(f"CDELT{axis}", header.get(f"CD{axis}_{axis}", 0.0))
            first = header[f"CRVAL{axis}"] + (1 - header.get(f"CRPIX{axis}", 1.0)) * step
            return first + channels * step, header.get(f"CUNIT{axis}")
        if kind[:4] == "FREQ" or kind[:4] in OTHER_SPECTRAL_AXES:
            from astropy.wcs import WCS, WCSSUB_SPECTRAL

            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # (what WCS puts right in the dates)
                spectral = WCS(header).sub([WCSSUB_SPECTRAL])
            if kind[:4] != "FREQ":
                spectral.wcs.sptr("FREQ-???")
            return spectral.wcs_pix2world(channels[:, None], 0)[:, 0], "Hz"
    return None, None


def _with_its_unit(text):
    """A frequency written with its unit ("17GHz", as the Nobeyama
    Radioheliograph has it), as (value, unit)."""
    found = re.fullmatch(r"\s*([\d.]+)\s*([kMG]?Hz)\s*", str(text or ""))
    return found.groups() if found else (None, None)


def _left_of_an_axis(header):
    """The value of an axis that was dropped and lost its name, in Hz."""
    for axis in (3, 4):
        if not str(header.get(f"CTYPE{axis}", "")).strip() and f"CRVAL{axis}" in header:
            return header[f"CRVAL{axis}"], None
    return None, None


def channel_frequencies(channels, header=None, csys_record=None):
    """The frequencies in Hz of the ``channels`` of an image (their numbers,
    from 0, whatever its reference channel is) as an array, or None: from its
    coordinate system (``csys_record``, a coordsys record), its FITS
    ``header``'s axes, or else, one for all of them, what an image without
    such an axis (one converted to Solar X/Y, for instance) has left of it:
    FREQ, RESTFRQ, OBSFREQ, OBS-FREQ, or the value of an axis without a name."""
    header = header if header is not None else {}
    channels = np.asarray(channels, dtype=float)
    for of_channels in (
        lambda: _channels_of_record(channels, csys_record),
        lambda: _channels_of_header(channels, header),
        lambda: (header.get("FREQ"), header.get("FREQUNIT")),
        lambda: (header.get("RESTFRQ", header.get("RESTFREQ")), "Hz"),
        lambda: (header.get("OBSFREQ"), None),
        lambda: _with_its_unit(header.get("OBS-FREQ")),
        lambda: _left_of_an_axis(header),
    ):
        try:
            frequencies = _in_hertz(*of_channels())
        except Exception as e:  # (text for a number, half an axis...)
            logger.debug("No frequency from this part of a header: %s", e)
            continue
        if frequencies is not None:
            return np.broadcast_to(frequencies, channels.shape)
    return None


def plane_frequency(header=None, csys_record=None):
    """The frequency in Hz of the plane the viewer draws of an image, or
    None: that of its first channel (see channel_frequencies). Of a cube,
    ``header`` and ``csys_record`` are those of the plane shown, which is
    their first channel (planes.header_of, planes.record_of)."""
    frequencies = channel_frequencies([0], header, csys_record)
    return None if frequencies is None else float(frequencies[0])


def channel_width(header=None, csys_record=None):
    """How wide in Hz one channel of an image is, or None: the step of the
    frequency axis of its coordinate system (``csys_record``) or of its FITS
    ``header``. An image made of a whole band is one channel as wide as that."""
    from astropy import units as u

    try:
        for name, part in (csys_record or {}).items():
            if name.startswith("spectral") and "wcs" in part:
                step, unit = part["wcs"]["cdelt"] * part["wcs"].get("pc", 1.0), part["unit"]
                return abs(float(step) * u.Unit(unit or "Hz").to(u.Hz)) or None
        for axis in range(1, 10):
            if str((header or {}).get(f"CTYPE{axis}", "")).strip().upper().startswith("FREQ"):
                step = header.get(f"CDELT{axis}", header.get(f"CD{axis}_{axis}", 0.0))
                return abs(float(step) * u.Unit(str(header.get(f"CUNIT{axis}") or "Hz")).to(u.Hz)) or None
    except (TypeError, ValueError, KeyError) as e:
        logger.debug("No width of the channels in a header: %s", e)
    return None


def exposure_time(header):
    """How long the exposure of an image was, in seconds, or None when its
    FITS ``header`` does not say."""
    for key in ("EXPTIME", "XPOSURE", "EXPOSURE"):
        try:
            seconds = float((header or {}).get(key))
        except (TypeError, ValueError):  # (without it, or words)
            continue
        if 0 < seconds < float("inf"):
            return seconds
    return None
