"""
Make FITS files whose image is not in the primary HDU readable everywhere.

Many EUV products (e.g. GOES SUVI L2, SDO/AIA and HMI from JSOC) store the
image tile-compressed in extension 1 with an empty primary HDU. CASA cannot
read those, and most of SolarViewer reads ``hdul[0]``. ``readable_image_path``
returns a cached, uncompressed single-HDU copy for such files and the original
path for everything else, so readers can call it unconditionally.
"""

import gzip
import logging
import hashlib
import os
import re
import shutil
import tempfile
from contextlib import contextmanager

logger = logging.getLogger(__name__)

FITS_SUFFIXES = (".fits", ".fts", ".fit", ".fits.fz", ".fz", ".fits.gz", ".fts.gz")

CACHE_DIR = os.path.join(tempfile.gettempdir(), "solarviewer_fits_cache")

# (abspath, mtime_ns, size) -> path returned for it, so an unchanged file is
# not reopened on every call
_resolved = {}


def _image_hdu_index(hdul):
    """Index of the HDU holding the image, or None if it is the primary HDU."""
    if hdul[0].header.get("NAXIS", 0) >= 2:
        return None
    for i, hdu in enumerate(hdul[1:], start=1):
        if hdu.is_image and hdu.header.get("NAXIS", 0) >= 2:
            return i
    return None


def readable_image_path(path):
    """Return a path whose image data is in the primary HDU of a plain FITS file.

    For CASA images, non-FITS files and FITS files that already have their
    image in the primary HDU this is ``path`` itself. Otherwise the image HDU
    is written (decompressed) to a cache file with the same base name, which
    is reused while the source file is unchanged.
    """
    if not path or not os.path.isfile(path) or not path.lower().endswith(FITS_SUFFIXES):
        return path

    try:
        stat = os.stat(path)
    except OSError:
        return path
    signature = (os.path.abspath(path), stat.st_mtime_ns, stat.st_size)
    resolved = _resolved.get(signature)
    if resolved is not None:
        if resolved == signature[0]:
            return path
        if os.path.exists(resolved):
            return resolved

    resolved = _resolve(path, stat)
    if resolved is not None:
        _resolved[signature] = resolved
        return path if resolved == signature[0] else resolved
    return path


def _resolve(path, stat):
    """Absolute path of ``path`` itself, or of its cached single-HDU copy.

    None if the file could not be read.
    """
    from astropy.io import fits

    try:
        with fits.open(path, memmap=True) as hdul:
            index = _image_hdu_index(hdul)
            if index is None:
                return os.path.abspath(path)

            key = f"{os.path.abspath(path)}|{stat.st_mtime_ns}|{stat.st_size}"
            name = os.path.basename(path)
            for suffix in (".fz", ".gz"):
                if name.lower().endswith(suffix):
                    name = name[: -len(suffix)]
            if not name.lower().endswith((".fits", ".fts", ".fit")):
                name += ".fits"
            cache_dir = os.path.join(
                CACHE_DIR, hashlib.sha1(key.encode()).hexdigest()[:16]
            )
            cached = os.path.join(cache_dir, name)
            if os.path.exists(cached):
                _touch(cached)
                return cached

            hdu = hdul[index]
            header = hdu.header.copy()
            for keyword in ("XTENSION", "PCOUNT", "GCOUNT", "EXTNAME"):
                header.remove(keyword, ignore_missing=True)
            # Keep primary-header metadata that the image header lacks
            for card in hdul[0].header.cards:
                if card.keyword not in header and card.keyword not in (
                    "SIMPLE",
                    "BITPIX",
                    "NAXIS",
                    "EXTEND",
                    "CHECKSUM",
                    "DATASUM",
                    "",
                ):
                    header.append(card)

            os.makedirs(cache_dir, exist_ok=True)
            # Per process, so a background read of the same file cannot clash
            tmp = f"{cached}.{os.getpid()}.part"
            fits.PrimaryHDU(data=hdu.data, header=header).writeto(tmp, overwrite=True)
            os.replace(tmp, cached)
            return cached
    except Exception as e:
        logger.warning(f"Could not prepare {path} for reading: {e}")
        return None


def _touch(path):
    """Mark a cache file as used now (old and unused ones are removed, see
    temp_files.clean_temp_files)."""
    try:
        os.utime(path)
    except OSError:
        pass


def is_casa_image(path):
    """Whether ``path`` is a CASA image (a directory holding an image table)."""
    return bool(path) and os.path.isfile(os.path.join(path, "table.info"))


FITS_EXTENSIONS = (".fits", ".fts", ".fit")


def is_fits(path):
    """Whether ``path`` is named as a FITS file: .fits, .fts or .fit in any
    case, also compressed (.gz, .fz). A CASA image (a folder) is not, even
    so named. The one rule for choosing between FITS and CASA readers."""
    if not path:
        return False
    name = os.path.basename(str(path).rstrip("/\\")).lower()
    for suffix in (".gz", ".fz"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return name.endswith(FITS_EXTENSIONS) and not is_casa_image(path)


def image_stem(path):
    """The name of the image ``path`` without its extension: "sun" for
    sun.fits, sun.fits.gz and sun.image. The dots of a name such as
    sun_110.74MHz are no extension, nor is the .residual of sun.residual,
    which lies beside sun.image."""
    name = os.path.basename(str(path).rstrip("/\\"))
    return re.sub(r"\.(fits|fts|fit)(\.gz|\.fz)?$|\.(image|im)$", "", name, flags=re.I) or name


IMAGE = "image"
SPECTRUM = "spectrum"


def fits_kind(path):
    """What ``path`` holds, from its headers alone: ``IMAGE`` (a FITS image
    or CASA image, shown in a tab), ``SPECTRUM`` (a dynamic spectrum, for
    the Dynamic Spectrum Viewer) or None (neither, or unreadable).

    A spectrum is recognised as the Dynamic Spectrum Viewer reads one: a
    TIME_AXIS or FREQ_AXIS extension, an EXTNAME of DYNAMIC_SPECTRUM, TIME
    and FREQ as the first two axes of an image, or a table with TIME and
    FREQ columns. Any other image of two or more axes is an image, with or
    without a WCS.
    """
    if is_casa_image(path):
        return IMAGE
    if not is_fits(path) or not os.path.isfile(path):
        return None
    from astropy.io import fits

    has_image = False
    try:
        with fits.open(path, memmap=True, lazy_load_hdus=True) as hdul:
            for hdu in hdul:
                header = hdu.header
                name = str(header.get("EXTNAME", "")).strip().upper()
                if name in ("TIME_AXIS", "FREQ_AXIS", "DYNAMIC_SPECTRUM"):
                    return SPECTRUM
                if hdu.is_image:
                    if header.get("NAXIS", 0) < 2:
                        continue
                    axes = {
                        _axis_kind(header.get("CTYPE1")),
                        _axis_kind(header.get("CTYPE2")),
                    }
                    if axes == {"TIME", "FREQ"}:
                        return SPECTRUM
                    has_image = True
                else:
                    columns = {
                        _axis_kind(header.get(f"TTYPE{i}"))
                        for i in range(1, int(header.get("TFIELDS", 0)) + 1)
                    }
                    if {"TIME", "FREQ"} <= columns:
                        return SPECTRUM
    except Exception as e:
        logger.debug(f"Not a readable FITS file {path}: {e}")
        return None
    return IMAGE if has_image else None


def _axis_kind(ctype):
    """"TIME" or "FREQ" if an axis or column name says so, else the name."""
    name = str(ctype or "").strip().upper()
    for kind in ("TIME", "FREQ"):
        if kind in name:
            return kind
    return name


# CASA image signature -> its FITS export, as for _resolved
_exported = {}


def fits_image_path(path):
    """A plain FITS file with ``path``'s image in the primary HDU: for a CASA
    image a FITS export of it (all axes, Stokes not moved last; cached
    while the image is unchanged), else ``readable_image_path(path)``.

    For code that reads images with astropy only (such as videos); the main
    window reads CASA images with casatools instead.
    """
    if not is_casa_image(path):
        return readable_image_path(path)
    from .image_meta import file_signature

    signature = file_signature(path)
    exported = _exported.get(signature)
    if exported and os.path.exists(exported):
        _touch(exported)
        return exported

    key = repr(signature)
    name = os.path.basename(os.path.normpath(path)) + ".fits"
    cache_dir = os.path.join(CACHE_DIR, hashlib.sha1(key.encode()).hexdigest()[:16])
    cached = os.path.join(cache_dir, name)
    if not os.path.exists(cached):
        os.makedirs(cache_dir, exist_ok=True)
        # Per process, so a background export of the same image cannot clash
        tmp = f"{cached}.{os.getpid()}.part.fits"
        export_casa_image(path, tmp, stokeslast=False)
        os.replace(tmp, cached)
    _exported[signature] = cached
    return cached


def casa_observation_date(path):
    """Observation date (ISO string) of CASA image ``path``, or None, read
    from its coordinates without exporting the image."""
    from .dependencies import IA as image

    tool = image()
    try:
        tool.open(path)
        obsdate = tool.coordsys().torecord().get("obsdate") or {}
    finally:
        tool.close()
    mjd = (obsdate.get("m0") or {}).get("value")
    if not mjd or mjd <= 0:  # no date: CASA gives MJD 0
        return None
    from astropy.time import Time

    return Time(mjd, format="mjd").isot


# Keywords CASA writes itself from the image's coordinates and beam; when
# also in an image's extra keywords (miscinfo, e.g. copied from a FITS
# header) CASA refuses to export it
_RESERVED_KEYWORD = re.compile(
    r"^(SIMPLE|BITPIX|NAXIS\d*|EXTEND|BSCALE|BZERO|BLANK|CTYPE\d+|CRVAL\d+|CRPIX\d+"
    r"|CDELT\d+|CROTA\d*|CUNIT\d+|PC\d+_\d+|CD\d+_\d+|PV\d+_\d+|PS\d+_\d+"
    r"|LONPOLE|LATPOLE|EQUINOX|EPOCH|RADESYS|BMAJ|BMIN|BPA|BUNIT|BTYPE|DATE-OBS"
    r"|OBSGEO-[XYZ]|TELESCOP|OBSERVER|RESTFRQ|RESTFREQ|SPECSYS|VELREF)$",
    re.IGNORECASE,
)


@contextmanager
def repacking(source, copy):
    """(reader, writer) of the bytes to copy the FITS file ``source`` to
    ``copy``, which is gzipped if its name says so (.gz), whether the source
    is or not."""
    zipped = [path.lower().endswith(".gz") for path in (source, copy)]
    read, write = (gzip.open if gz and zipped[0] != zipped[1] else open for gz in zipped)
    with read(source, "rb") as reader, write(copy, "wb") as writer:
        yield reader, writer


def write_fits(image, fits_path, stokeslast=True):
    """The open CASA ``image`` tool writes the FITS file ``fits_path``. One
    named .gz is gzipped here: CASA crashes on that name."""
    if not fits_path.lower().endswith(".gz"):
        image.tofits(fits_path, overwrite=True, stokeslast=stokeslast)
        return
    plain = f"{fits_path}.fits"
    try:
        image.tofits(plain, overwrite=True, stokeslast=stokeslast)
        with repacking(plain, fits_path) as files:
            shutil.copyfileobj(*files)
    finally:
        if os.path.exists(plain):
            os.remove(plain)


def export_casa_image(path, fits_path, stokeslast=True):
    """Write CASA image ``path`` to FITS file ``fits_path``, leaving out
    extra keywords that clash with those written from the image itself
    (``path`` is not changed). With CASA's tools, which are not thread-safe:
    for a process of its own."""
    from .dependencies import IA as image

    tool = image()
    tool.open(path)
    try:
        misc = tool.miscinfo()
        if not any(_RESERVED_KEYWORD.match(key) for key in misc):
            write_fits(tool, fits_path, stokeslast)
            return
        copy = tool.subimage()  # in memory
        try:
            copy.setmiscinfo({k: v for k, v in misc.items() if not _RESERVED_KEYWORD.match(k)})
            write_fits(copy, fits_path, stokeslast)
        finally:
            copy.close()
    finally:
        tool.close()


@contextmanager
def as_fits(path, copy):
    """The FITS file to read for the image ``path``: itself (see
    readable_image_path), or for a CASA image its export to ``copy``, which is
    gone afterwards."""
    if not is_casa_image(path):
        yield readable_image_path(path)
        return
    try:
        export_casa_image(path, copy)
        yield copy
    finally:
        if os.path.exists(copy):
            os.remove(copy)
