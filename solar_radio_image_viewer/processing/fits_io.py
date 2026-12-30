"""
Make FITS files CASA cannot read readable everywhere: compressed ones, those
whose image is not in the primary HDU, those of the Sun whose axes are not
named as the standard has it (see solar_axes.py), those whose first two axes
are not the sky's, and those of 64-bit whole numbers.

Many EUV products (e.g. GOES SUVI L2, SDO/AIA and HMI from JSOC) store the
image tile-compressed in extension 1 with an empty primary HDU, and any FITS
file may come gzipped. CASA reads neither, and most of SolarViewer reads
``hdul[0]``. ``readable_image_path`` returns a cached, plain copy for such
files and the original path for everything else, so readers can call it
unconditionally.
"""

import gzip
import itertools
import logging
import hashlib
import math
import os
import re
import shutil
import stat
import tempfile
import time
import zlib
from contextlib import contextmanager, suppress

from ..utils.reasons import sentence, why_failed
from ..utils.sizes import size_text
from .solar_axes import standard_axes, use_standard_axes
from .temp_files import session_folder, session_id

logger = logging.getLogger(__name__)

FITS_SUFFIXES = (".fits", ".fts", ".fit", ".fits.fz", ".fz", ".fits.gz", ".fts.gz", ".fit.gz")
# How astropy writes the header of another file: what it could read it can write, also a
# card that the standard does not allow (LASCO's history has tabs)
AS_IT_IS = "ignore"


def _own_cache():
    """The folder for the copies made of images, in /tmp. That is everybody's:
    another user of this computer can have made a folder, or a link, of that
    name, and what is in it is neither read nor cleaned up."""
    folder = os.path.join(tempfile.gettempdir(), "solarviewer_fits_cache")
    if not hasattr(os, "getuid"):
        return folder  # (Windows has a folder for the temporary files of each user)
    for name in (folder, f"{folder}_{os.getuid()}"):
        try:
            found = os.lstat(name)
        except OSError:
            return name  # (it is not there yet)
        if stat.S_ISDIR(found.st_mode) and found.st_uid == os.getuid() and os.access(name, os.W_OK | os.X_OK):
            return name
    return os.path.join(tempfile.gettempdir(), f"solarviewer_unpacked_temp_{session_id()}")


CACHE_DIR = _own_cache()
_CACHE = CACHE_DIR  # (temp_files.copies_for_now has them go elsewhere for a while)
_unpacked = 0  # the bytes put into it since it was last kept to its size

# (abspath, mtime_ns, size, gunzip) -> path returned for it, so an unchanged
# file is not reopened on every call
_resolved = {}
_told = set()  # (path, mtime_ns) of the files that were said not to be readable


def _in_cache(key, name):
    """The path in the cache of ``name``, the copy of the image ``key`` stands for."""
    return os.path.join(CACHE_DIR, hashlib.sha1(key.encode()).hexdigest()[:16], name)


def _make_room(cached):
    """Make the folder ``cached`` is to be written in. Only this user can look
    into the cache: what is private on a server, or in a folder, stays so."""
    os.makedirs(CACHE_DIR, mode=0o700, exist_ok=True)
    with suppress(OSError):
        os.chmod(CACHE_DIR, 0o700)  # (versions before 1.4 made it open to all)
    os.makedirs(os.path.dirname(cached), exist_ok=True)


def _image_hdu_index(hdul):
    """Index of the HDU holding the image, or None if it is the primary HDU."""
    if hdul[0].header.get("NAXIS", 0) >= 2:
        return None
    for i, hdu in enumerate(hdul[1:], start=1):
        if hdu.is_image and hdu.header.get("NAXIS", 0) >= 2:
            return i
    return None


def _is_gzipped(path):
    """Whether the file ``path`` is gzipped, whatever its name says."""
    with open(path, "rb") as f:
        return f.read(2) == b"\x1f\x8b"


_SKY_AXES = ("RA", "DEC"), ("HPLN", "HPLT"), ("SOLAR-X", "SOLAR-Y")
# What a header says of one axis (CTYPE1, or PV1_2) and of a pair (PC1_2)
_OF_AN_AXIS = re.compile(
    r"(NAXIS|CTYPE|CRPIX|CRVAL|CDELT|CUNIT|CROTA|CNAME|PV|PS)(\d+)(_\d+)?|(PC|CD)0*(\d+)_0*(\d+)"
)


def _sky_order(header):
    """The axes, from 0, of the image with the FITS ``header`` in the order all
    that reads images takes them in: x and y on the sky, then the others as
    they come. None if they are in it, or the sky is not among them."""
    axes = range(int(header.get("NAXIS", 0)))
    names = [str(header.get(f"CTYPE{axis + 1}") or "").strip().upper() for axis in axes]
    kinds = [name if name.startswith("SOLAR") else name.partition("-")[0] for name in names]
    for x, y in _SKY_AXES:
        if x in kinds and y in kinds:
            sky = [kinds.index(x), kinds.index(y)]
            order = sky + [axis for axis in axes if axis not in sky]
            return None if order == list(axes) else order
    return None


def sky_axes_first(header):
    """The astropy ``header`` of an image with x and y on the sky for its axes
    1 and 2, as the copy that is read of it has them (itself, if they are)."""
    order = _sky_order(header)
    if order is None:
        return header
    from astropy.io import fits

    place = {axis + 1: at for at, axis in enumerate(order, start=1)}

    def renumbered(keyword):
        found = _OF_AN_AXIS.fullmatch(keyword)
        if not found:
            return keyword
        name, axis, own, matrix, row, column = found.groups()
        if matrix:
            return f"{matrix}{place.get(int(row), row)}_{place.get(int(column), column)}"
        return f"{name}{place.get(int(axis), axis)}{own or ''}"

    cards = [fits.Card(renumbered(card.keyword), card.value, card.comment) for card in header.cards]
    moved = fits.Header(cards)
    moved.add_history(f"SolarViewer: axes put in the order {', '.join(str(moved.get(f'CTYPE{at}', '')) for at in place.values())}")
    return moved


def mend_header(header):
    """Have every line of the astropy ``header`` one that the FITS standard allows: of the
    others astropy raises, when the whole of it is read or written. AIA's have nan for a
    number, some a time without its quotes. Returns whether there was such a line."""
    from astropy.io.fits import VerifyError

    mended = False
    for place, card in enumerate(list(header.cards)):
        try:
            card.verify("exception")
        except VerifyError:
            del header[place]
            header.insert(place, _mended_card(card))
            mended = True
    return mended


def _mended_card(card):
    """``card`` with what is no value as the text it is; or, where its first word can be
    no keyword, all of it as a comment."""
    from astropy.io import fits

    line = re.sub("[^ -~]", " ", card._image).rstrip()  # (a tab is not allowed either)
    for one in (card, fits.Card.fromstring(line)):
        with suppress(fits.VerifyError):
            one.verify("silentfix")
            return fits.Card.fromstring(one.image)
    return fits.Card("COMMENT", line[:72])


def _beyond_ascii(path, size):
    """Whether the header, the first ``size`` bytes of the FITS file ``path``, has letters that
    the standard does not allow (ö, °, µ). astropy reads a ? for each, CASA ends the process."""
    with (gzip.open if _is_gzipped(path) else open)(path, "rb") as file:
        return not file.read(size).isascii()


def readable_image_path(path, gunzip=True):
    """Return a path whose image data is in the primary HDU of a plain FITS file.

    For CASA images, non-FITS files and plain FITS files that already have
    their image in the primary HDU, with a header everything can read, this is
    ``path`` itself. Otherwise the image is written (decompressed, its header in
    the standard's words) to a cache file with the same base name, which is
    reused while the source file is unchanged. With ``gunzip`` False a gzipped
    file with its image in the primary HDU is returned as it is: astropy reads
    it, CASA does not.
    """
    if not path or not os.path.isfile(path) or not (path.lower().endswith(FITS_SUFFIXES) or begins_as_fits(path)):
        return path

    try:
        stat = os.stat(path)
    except OSError:
        return path
    signature = (os.path.abspath(path), stat.st_mtime_ns, stat.st_size, gunzip)
    resolved = _resolved.get(signature)
    if resolved is not None:
        if resolved == signature[0]:
            return path
        if os.path.exists(resolved):
            _touch(resolved)
            return resolved

    resolved = _resolve(path, stat, gunzip)
    if resolved is not None:
        _resolved[signature] = resolved
        return path if resolved == signature[0] else resolved
    return path


def _resolve(path, stat, gunzip=True):
    """Absolute path of ``path`` itself, or of its cached plain copy.

    None if the file could not be read.
    """
    from astropy.io import fits

    tmp = None
    try:
        # (it is mapped into memory in any case; asked for memmap=True, astropy
        # refuses the pixels of whole numbers that BSCALE and BZERO scale)
        with fits.open(path) as hdul:
            index = _image_hdu_index(hdul)
            first = hdul[0].header
            image, mended = index is None and first.get("NAXIS", 0) >= 2, mend_header(first)
            anew = image and (mended or bool(standard_axes(first)) or _beyond_ascii(path, hdul.fileinfo(0)["datLoc"]))
            if image and (first["BITPIX"] == 64 or _sky_order(first)):
                index = 0  # (its pixels are written anew as well)
            if index is None and not anew and not (gunzip and image and _is_gzipped(path)):
                return os.path.abspath(path)

            key = f"{os.path.abspath(path)}|{stat.st_mtime_ns}|{stat.st_size}"
            name = os.path.basename(path)
            for suffix in (".fz", ".gz"):
                if name.lower().endswith(suffix):
                    name = name[: -len(suffix)]
            if not name.lower().endswith((".fits", ".fts", ".fit")):
                name += ".fits"
            cached = _in_cache(key, name)
            if os.path.exists(cached):
                _touch(cached)
                return cached

            _make_room(cached)
            # Per process, so a background read of the same file cannot clash
            tmp = f"{cached}.{os.getpid()}.part"
            if index is not None:
                _write_image_hdu(hdul, index, tmp)
            elif anew:
                _write_anew(path, tmp)
            else:
                # The file as it was before gzip, its other HDUs with it (the
                # background plane of a LASCO image is one)
                with gzip.open(path, "rb") as packed, open(tmp, "wb") as plain:
                    shutil.copyfileobj(packed, plain, 1 << 20)
            os.replace(tmp, cached)
            _keep_to_size(cached)
            return cached
    except Exception as e:
        if (path, stat.st_mtime_ns) not in _told:  # (each of its readers asks for it)
            _told.add((path, stat.st_mtime_ns))
            logger.warning(f"Could not prepare {path} for reading: {what_is_wrong(path)[0] or e}")
        if tmp is not None and os.path.exists(tmp):
            os.remove(tmp)  # (a file cut short: what was unpacked of it)
        return None


def _write_image_hdu(hdul, index, path):
    """The image HDU ``index`` of ``hdul`` as the primary HDU of a FITS file
    of its own, ``path``, with the sky's axes first and numbers CASA reads."""
    hdu = hdul[index]
    header = hdu.header.copy()
    # (the pixels BLANK stands for are read as NaN)
    for keyword in ("XTENSION", "PCOUNT", "GCOUNT", "EXTNAME", "BLANK"):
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
    mend_header(header)
    use_standard_axes(header)
    data, order = hdu.data, _sky_order(header)
    if order is not None:
        header = sky_axes_first(header)
        # (the axes of an array are those of the file the other way round)
        data = data.transpose([data.ndim - 1 - axis for axis in reversed(order)])
    if data.dtype.kind in "iu" and data.dtype.itemsize == 8:
        data = data.astype(float)
    write_with_beams(hdul, path, data, header)


def write_with_beams(hdul, path, data, header, polarization=None):
    """Write ``data`` and its ``header``, made from the image of the open FITS
    file ``hdul``, to the FITS file ``path``: with the table of the beams of a
    cube that has one for each channel, without which its header says only that
    there are some (CASAMBM). Of those the ones of its one ``polarization``
    alone (the number of the plane from 0), if ``data`` holds no other."""
    from astropy.io import fits

    hdus = [fits.PrimaryHDU(data, header)]
    if "BEAMS" in hdul:
        beams = hdul["BEAMS"].copy()
        if polarization is not None:
            beams = fits.BinTableHDU(beams.data[beams.data["POL"] == polarization], beams.header)
            beams.data["POL"] = 0
            beams.header["NPOL"] = 1
        hdus.append(beams)
    fits.HDUList(hdus).writeto(path, overwrite=True, output_verify=AS_IT_IS)


def write_scaled(hdul, path, header, factor):
    """Write the image of the open FITS file ``hdul`` with its values times
    ``factor``, and this ``header``, as write_with_beams does: a plane at a
    time, for a cube can be larger than the memory."""
    from astropy.io import fits

    if os.path.exists(path):
        os.remove(path)  # (it would be added to)
    stream = None
    try:
        for place in itertools.product(*map(range, hdul[0].shape[:-2])):
            pixels = hdul[0].section[place] * factor
            if stream is None:
                header = header.copy()
                header["BITPIX"] = -8 * pixels.itemsize
                stream = fits.StreamingHDU(path, header)
            stream.write(pixels)
    finally:
        if stream is not None:
            stream.close()
    if "BEAMS" in hdul:
        with fits.open(path, mode="append") as written:
            written.append(hdul["BEAMS"].copy())


def _write_anew(path, copy):
    """The FITS file ``path`` as ``copy``, with the header of its image in the
    standard's words, and all else as it is."""
    from astropy.io import fits

    with fits.open(path, do_not_scale_image_data=True) as hdul:
        mend_header(hdul[0].header)
        use_standard_axes(hdul[0].header)
        hdul.writeto(copy, overwrite=True, output_verify=AS_IT_IS)


def _keep_to_size(cached):
    """The cache, which ``cached`` was just put into, holds no more than it may
    while one steps through images, too: an hour of AIA's are 20 GB unpacked.
    (A copy that is wanted again after it went is made again.)"""
    global _unpacked
    from .temp_files import CACHE_MAX_BYTES, trim_cache

    if CACHE_DIR == _CACHE:
        _unpacked += os.path.getsize(cached)
        if _unpacked > CACHE_MAX_BYTES // 8:
            _unpacked = 0
            trim_cache(CACHE_DIR, max_bytes=CACHE_MAX_BYTES, spare=os.path.dirname(cached))


def _touch(path):
    """Mark a cache file as used now (old and unused ones are removed, see
    temp_files.trim_cache)."""
    try:
        os.utime(path)
    except OSError:
        pass


def casa_table_type(path):
    """What the CASA table in the folder ``path`` holds, as its table.info
    says it ("Image", "Measurement Set", "Calibration"; "table" where that
    says nothing), or "" if there is no table in it."""
    if not path:
        return ""
    try:
        with open(os.path.join(path, "table.info")) as f:
            line = f.readline()
    except (OSError, UnicodeDecodeError):
        return ""
    return line.partition("=")[2].strip() or "table"


def is_casa_image(path):
    """Whether ``path`` is a CASA image: a folder holding an image table,
    however it is named (a Measurement Set is a table too)."""
    return "Image" in casa_table_type(path)


def is_folder(entry):
    """Whether the ``entry`` that os.scandir gave is a folder, or a link to one. (Asked
    itself, it raises an error for a link that leads round in a circle or into a closed
    folder: one such would keep a whole folder from being read.)"""
    try:
        return entry.is_dir()
    except OSError:
        return False


FITS_EXTENSIONS = (".fits", ".fts", ".fit")


def named_as_fits(path):
    """Whether ``path`` is named as a FITS file: .fits, .fts or .fit in any
    case, also compressed (.gz, .fz). From the name alone, without looking
    at the disk (see ``is_fits``)."""
    name = os.path.basename(str(path or "").rstrip("/\\")).lower()
    for suffix in (".gz", ".fz"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return name.endswith(FITS_EXTENSIONS)


_SPECTRUM_NAME = re.compile(r"dyn_?spec|dspec|spectr", re.IGNORECASE)


def named_as_spectrum(name):
    """Whether the FITS file ``name`` is named as a dynamic spectrum."""
    return bool(_SPECTRUM_NAME.search(name))


def named_as_casa_image(name):
    """Whether the folder ``name`` is named as a CASA image: x.image, x.im,
    x.image.pbcor... (``is_casa_image`` looks what it is.)"""
    name = name.lower()
    return name.endswith((".image", ".im")) or ".image." in name


def is_fits(path):
    """Whether ``path`` is a FITS file by its name or by its contents. A CASA image (a
    folder) is not, even so named. The one rule for choosing between FITS and CASA
    readers. (What a file to write is goes by its name alone: ``named_as_fits``.)"""
    return (named_as_fits(path) or begins_as_fits(path)) and not is_casa_image(path)


def begins_as_fits(path):
    """Whether the file ``path`` is a FITS file by its contents, whatever it is called:
    archives and pipelines name some efz20110607.131234, or sun.fits.old."""
    try:
        with open(path, "rb") as contents:
            return contents.read(9) == b"SIMPLE  ="
    except (OSError, ValueError):  # (the latter: it can be no path)
        return False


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
    if not os.path.isfile(path) or not (named_as_fits(path) or begins_as_fits(path)):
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


def is_spectrum(header):
    """Whether the image with this FITS ``header`` is a dynamic spectrum, as
    fits_kind tells one of a file."""
    axes = {_axis_kind(header.get("CTYPE1")), _axis_kind(header.get("CTYPE2"))}
    return str(header.get("EXTNAME", "")).strip().upper() == "DYNAMIC_SPECTRUM" or axes == {"TIME", "FREQ"}


def still_being_written(path):
    """Whether the image at ``path`` is not all there yet: a pipeline or a
    copy is still writing it. A FITS file is when it changed within the last
    minute and is shorter than its headers say; a compressed file or a CASA
    image, whose sizes say nothing, when it changed in the last two seconds.
    Of one that may not be read nothing is known, nor is it waited for."""
    if not os.access(path, os.R_OK):
        return False
    try:
        if os.path.isdir(path):
            with os.scandir(path) as entries:
                changed = max((entry.stat().st_mtime for entry in entries), default=os.path.getmtime(path))
            whole = None
        else:
            changed = os.path.getmtime(path)
            whole = None if path.lower().endswith((".gz", ".fz")) else False
        age = time.time() - changed
        if whole is None:
            return age < 2
        return age < 60 and not _as_long_as_its_headers_say(path)
    except OSError:
        return False


def _as_long_as_its_headers_say(path):
    """Whether the FITS file ``path`` holds all the data its headers name
    (and names some: an empty primary HDU is written before the image)."""
    needs = _bytes_it_needs(path)
    return bool(needs) and needs <= os.path.getsize(path)


def _bytes_it_needs(path):
    """How long the FITS file ``path`` has to be to hold all the data that its
    headers name, 0 if they name none; None if one of them cannot be read."""
    from astropy.io import fits

    size = os.path.getsize(path)
    named = end = after = 0
    try:
        with open(path, "rb") as f:
            while after < size:
                f.seek(after)
                data = _bytes_of_data(fits.Header.fromfile(f))
                named += data
                end = f.tell() + data
                after = f.tell() + -(-data // 2880) * 2880  # (it ends on a block)
    except (OSError, ValueError, KeyError, TypeError):
        return None  # a header cut short
    return end if named else 0


COMING = "The file is still being written"  # (it can be tried again in a moment)


def _bytes_of_data(header):
    """How long the data are that a FITS file has after this ``header``."""
    shape = [header[f"NAXIS{n}"] for n in range(1, header["NAXIS"] + 1)]
    values = header.get("PCOUNT", 0) + (math.prod(shape) if shape else 0)
    return abs(header["BITPIX"]) // 8 * header.get("GCOUNT", 1) * values


def bytes_missing(header, size):
    """How many bytes a file of ``size`` that begins with this ``header``, a FITS image's,
    lacks for its data: 0 for none, and where that cannot be told."""
    try:
        lacks = len(header.tostring()) + _bytes_of_data(header) - size
    except (KeyError, TypeError, ValueError):
        return 0
    # (as it is written anew, the header can be a block longer than it is in the file)
    return lacks if "SIMPLE" in header and lacks > 2880 else 0


def what_is_wrong(path):
    """(why there is no image to read in the file ``path``, what to do about it),
    sentences for the user, as far as its bytes tell; "" where they do not."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            begins = f.read(512)
        if not size:
            return (f"{COMING}: it is empty so far." if still_being_written(path) else "The file is empty."), ""
        if begins.startswith(b"\x1f\x8b"):
            return _why_not_unpacked(path)
        if not begins.startswith(b"SIMPLE  ="):
            page = begins.lstrip().lower().startswith((b"<!doctype html", b"<html"))
            return "The file is a web page, whatever its name says." if page else "It is not a FITS file.", ""
        needs = _bytes_it_needs(path)
        in_header = needs is None and _ends_in_its_header(path)
        if not in_header and (needs or 0) <= size:
            return "", ""
        growing = still_being_written(path)
        if in_header:
            said = "The file is still being written." if growing else "The file is cut short: it ends within its header."
        else:
            said = not_whole(size, needs - size, growing)
        return said, "" if growing else GET_IT_AGAIN
    except OSError:
        return "", ""


GET_IT_AGAIN = "Copy or download it again."


def _ends_in_its_header(path):
    """Whether the FITS file ``path`` is over before its first header is."""
    with open(path, "rb") as f:
        while card := f.read(80):
            if card.rstrip() == b"END" or not card.isascii() or not card.decode().isprintable():
                return False  # (or it is no header that this file has)
    return True


def why_not_read(path):
    """(why nothing can be read of the file or folder ``path``, what to do about it),
    sentences for the user; "" where the readers are to try. To be asked before CASA or
    astropy gets it: about a file that does not open or is cut short they write lines of
    their own into the terminal, again each time."""
    try:
        if os.path.isdir(path):
            os.listdir(path)
        else:
            open(path, "rb").close()
    except OSError as e:
        return sentence(why_failed(e)), ""
    if is_fits(path) and readable_image_path(path) == path and not _has_a_plane(path):
        return what_is_wrong(path)
    return "", ""


def _has_a_plane(path):
    """Whether at least the first plane of the image that the FITS file ``path`` begins
    with is there. (Of a cube cut short, the planes that are can be shown.)"""
    from astropy.io import fits

    try:
        with open(path, "rb") as f:
            if f.read(9) != b"SIMPLE  =":
                return False
            f.seek(0)
            header = fits.Header.fromfile(f)
            plane = abs(header["BITPIX"]) // 8 * header["NAXIS1"] * header["NAXIS2"]
            return os.path.getsize(path) >= f.tell() + plane
    except (OSError, ValueError, KeyError, TypeError):  # (it begins with none, or its header is cut short)
        return False


def not_whole(size, lacks, growing):
    """What is said of a file of ``size`` that ``lacks`` so many bytes more, which are to
    come if it is ``growing``."""
    missing = f"{size_text(lacks)} of {size_text(size + lacks)}"
    if growing:
        return f"{COMING}: {missing} are to come."
    return f"The file is cut short: the last {missing} are missing."


def _why_not_unpacked(path):
    """As what_is_wrong, of a gzipped file."""
    try:
        with gzip.open(path, "rb") as packed:
            while packed.read(1 << 20):
                pass
    except EOFError:
        if still_being_written(path):
            return f"{COMING}.", ""
        return "The file is cut short.", GET_IT_AGAIN
    except (gzip.BadGzipFile, zlib.error):
        return "The file is damaged: it cannot be unpacked.", GET_IT_AGAIN
    return "", ""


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
    """A FITS file with ``path``'s image in the primary HDU: for a CASA
    image a FITS export of it (all axes, Stokes not moved last), for a plane
    of a cube (planes.plane_path) a file of that alone, both cached while the
    image is unchanged; else ``readable_image_path(path)`` (a gzipped file as
    it is: astropy reads it).

    For code that reads images with astropy only (such as videos); the main
    window reads CASA images with casatools instead.
    """
    from .planes import cube_of

    source, plane = cube_of(path)
    if plane is None and not is_casa_image(path):
        return readable_image_path(path, gunzip=False)
    from .image_meta import file_signature

    signature = file_signature(source), plane
    exported = _exported.get(signature)
    if exported and os.path.exists(exported):
        _touch(exported)
        return exported

    key = repr(signature)
    name = os.path.basename(os.path.normpath(path)) + ".fits"
    cached = _in_cache(key, name)
    if not os.path.exists(cached):
        _make_room(cached)
        # Per process, so a background export of the same image cannot clash
        tmp = f"{cached}.{os.getpid()}.part.fits"
        if plane is None:
            export_casa_image(path, tmp, stokeslast=False)
        else:
            from .image_parts import write_plane

            write_plane(source, tmp, plane)
        os.replace(tmp, cached)
        _keep_to_size(cached)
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


@contextmanager
def _name_for_casa(path):
    """The name under which CASA is to write the FITS file ``path``. In one with a
    bracket, its own or that of a folder ("run [2]"), it takes what follows for no
    part of the name: it gets a plain one, through a link to its folder."""
    if not set("[(") & set(path):
        yield path
        return
    with session_folder("export") as links:
        link = os.path.join(links, "to")
        os.symlink(os.path.dirname(os.path.abspath(path)), link)
        plain = os.path.join(link, f".{session_id()}.fits")
        try:
            yield plain
            os.replace(plain, path)
        finally:
            with suppress(FileNotFoundError):
                os.remove(plain)
            os.remove(link)


def write_fits(image, fits_path, stokeslast=True):
    """The open CASA ``image`` tool writes the FITS file ``fits_path``. One
    named .gz is gzipped here: CASA crashes on that name."""
    if not fits_path.lower().endswith(".gz"):
        with _name_for_casa(fits_path) as name:
            image.tofits(name, overwrite=True, stokeslast=stokeslast)
        return
    plain = f"{fits_path}.fits"
    try:
        with _name_for_casa(plain) as name:
            image.tofits(name, overwrite=True, stokeslast=stokeslast)
        with repacking(plain, fits_path) as files:
            shutil.copyfileobj(*files)
    finally:
        if os.path.exists(plain):
            os.remove(plain)


def export_casa_image(path, fits_path, stokeslast=True, box=None):
    """Write CASA image ``path`` to FITS file ``fits_path``, leaving out
    extra keywords that clash with those written from the image itself
    (``path`` is not changed): all of it, or its pixels in ``box``, the first
    and the last along each axis. With CASA's tools, which are not
    thread-safe: for a process of its own."""
    from .dependencies import IA as image

    tool = image()
    tool.open(path)
    try:
        misc = tool.miscinfo()
        region = {}
        if box is not None:
            from casatools import regionmanager

            region["region"] = regionmanager().box(*box)
        elif not any(_RESERVED_KEYWORD.match(key) for key in misc):
            write_fits(tool, fits_path, stokeslast)
            return
        copy = tool.subimage(**region)  # in memory
        try:
            copy.setmiscinfo({k: v for k, v in misc.items() if not _RESERVED_KEYWORD.match(k)})
            write_fits(copy, fits_path, stokeslast)
        finally:
            copy.close()
    finally:
        tool.close()


def history_line(text):
    """``text`` as a line of a FITS header's HISTORY, which takes ASCII only."""
    return "".join(c if " " <= c <= "~" else "?" for c in text.replace(" · ", ", "))


CARD = 72  # characters of a line of HISTORY


def history_lines(header):
    """The HISTORY of ``header`` as the lines written: one longer than a card
    goes on in the next, after a ">" if CASA wrote it."""
    text = ""
    for card in header.get("HISTORY", ()):
        card = str(card)
        if text and not text.endswith("\n") and card.startswith(">"):
            card = card[1:]
        # (a card that is full but for a blank ended in one)
        text += card.ljust(CARD) if len(card) >= CARD - 1 else f"{card}\n"
    return text.strip().split("\n") if text else []


@contextmanager
def as_fits(path, copy, plane=None):
    """The FITS file to read for the image ``path``: itself (see
    readable_image_path), or for a CASA image its export to ``copy``, which is
    gone afterwards. Of a cube the one ``plane`` with that number, if it is
    given: always such a copy (see image_parts.write_plane)."""
    if plane is None and not is_casa_image(path):
        yield readable_image_path(path)
        return
    try:
        if plane is None:
            export_casa_image(path, copy)
        else:
            from .image_parts import write_plane

            write_plane(path, copy, plane)
        yield copy
    finally:
        if os.path.exists(copy):
            os.remove(copy)
