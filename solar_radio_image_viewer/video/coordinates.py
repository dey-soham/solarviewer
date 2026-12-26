"""
Videos in helioprojective or RA/Dec coordinates, whatever the images are in,
and of a plane of a cube.

Images are converted the way the main window converts an image (its RA/Dec |
Solar XY control): RA/Dec images to helioprojective with all Stokes kept, and
helioprojective ones back to RA/Dec. A plane of a cube other than its first is
read from a file of its own. These files are kept in a cache folder, shared by
the preview, the worker processes and later videos, so each is made once.
"""

import hashlib
import logging
import os
import shutil
import tempfile
from contextlib import contextmanager

from ..processing.fits_io import fits_image_path
from ..processing.image_meta import file_signature, fits_header
from ..processing.workers import is_damaged

logger = logging.getLogger(__name__)

# Video coordinate choices: the images' own, helioprojective, RA/Dec
COORDINATES = ("native", "hpc", "radec")
COORDINATE_NAMES = {
    "native": "As in the images",
    "hpc": "Helioprojective (Solar X/Y)",
    "radec": "RA/Dec",
}


class FrameError(ValueError):
    """An image that cannot be shown as it was asked for. The message says
    why, going on from ``image``, which says which one: "its image" "has no
    Stokes V plane"."""

    def __init__(self, why, image="its image"):
        super().__init__(why)
        self.image = image


class ConversionError(FrameError):
    """An image that can't be converted to the chosen coordinates."""


def why_unreadable(path, error):
    """What a FrameError says of an image that could not be read. Without the
    file's name, which is said where the message is shown: frames that fail
    the same way are then counted as one problem."""
    if not os.path.exists(path):
        return "is not there"
    if is_damaged(str(error)):
        return "is not a FITS file, or a damaged one"
    text = str(error).splitlines()[0].strip(" .") if str(error).strip() else type(error).__name__
    if os.path.basename(os.path.normpath(path)) in text:
        logger.warning(f"{path}: {error}")
        text = getattr(error, "strerror", None) or type(error).__name__
    return f"could not be read ({text})"


def coordinate_type(header):
    """'hpc', 'radec' or 'other': the sky coordinates of a FITS header."""
    ctype = str((header or {}).get("CTYPE1", "")).upper()
    if "HPLN" in ctype or "SOLAR" in ctype:
        return "hpc"
    if ctype.startswith("RA"):
        return "radec"
    return "other"


def frame_file(path, options):
    """The FITS file to read for frame image ``path``: ``path`` itself (or
    its FITS export, for a CASA image), or a copy converted to
    ``options["coordinates"]``; of a cube the plane of the number
    ``options["plane"]`` (of any image the first, without). Raises FrameError."""
    target, cache_dir = options.get("coordinates") or "native", options.get("coordinate_cache")
    if target != "native" and not cache_dir:
        raise ConversionError("could not be converted (there is no folder for converted images)")
    try:
        if options.get("plane"):
            path = plane_file(path, options["plane"], cache_dir)
        if target == "native":
            return fits_image_path(path)
    except Exception as e:
        raise FrameError(why_unreadable(path, e))
    return converted_file(path, target, cache_dir)


def plane_file(path, plane, cache_dir):
    """A FITS file in ``cache_dir`` of the ``plane`` (its number) of the cube
    ``path`` alone (made now if needed)."""
    from ..processing.image_parts import write_plane

    out = _file_in(cache_dir, path, f"plane {plane}")
    if not os.path.exists(out):
        with _made_whole(out) as partial:
            write_plane(path, partial, plane)
    return out


def _file_in(cache_dir, path, what):
    """The file in ``cache_dir`` for ``what`` is made of the image ``path``:
    another one once that has changed."""
    key = f"{file_signature(path)}|{what}"
    return os.path.join(cache_dir, hashlib.sha1(key.encode()).hexdigest()[:20] + ".fits")


@contextmanager
def _made_whole(out):
    """A name to write the file ``out`` under, which is its own once it is
    whole: other processes may be making the same one. Nothing is left of one
    that was not written."""
    folder, name = os.path.split(out)
    os.makedirs(folder, exist_ok=True)
    partial = os.path.join(folder, f".{os.getpid()}-{name}")
    try:
        yield partial
        if os.path.exists(partial):
            os.replace(partial, out)
    finally:
        if os.path.exists(partial):
            os.remove(partial)


def converted_file(path, target, cache_dir):
    """``path`` in coordinates ``target`` ("hpc" or "radec"): ``path``
    itself (as FITS) if it already is, else the converted copy in
    ``cache_dir`` (made now if needed)."""
    try:
        source = fits_image_path(path)
        own = coordinate_type(fits_header(source))
    except Exception as e:
        raise ConversionError(why_unreadable(path, e))
    if own == target:
        return source
    if own not in ("hpc", "radec"):
        raise ConversionError("has no sky coordinates to convert")

    out = _file_in(cache_dir, path, target)
    if os.path.exists(out):
        return out

    from ..coordinates import helioprojective

    convert = (
        helioprojective.convert_and_save_hpc_all_stokes if target == "hpc" else helioprojective.convert_hpc_to_radec
    )
    try:
        with _made_whole(out) as partial:
            if not convert(source, partial, overwrite=True):
                raise ValueError("it could not be converted")
    except Exception as e:
        logger.warning(f"Converting {path} failed: {e}")
    if not os.path.exists(out):
        raise ConversionError(
            "could not be converted to helioprojective coordinates "
            "(that needs its time and the telescope's position)"
            if target == "hpc"
            else "could not be converted to RA/Dec coordinates"
        )
    return out


@contextmanager
def conversion_cache(options):
    """Make sure ``options`` has a folder for converted images while in the
    block; a folder made here is removed afterwards."""
    cache_dir = options.get("coordinate_cache")
    if cache_dir and os.path.isdir(cache_dir):
        yield options
        return
    cache_dir = tempfile.mkdtemp(prefix=f"solarviewer-video-p{os.getpid()}-")
    try:
        yield dict(options, coordinate_cache=cache_dir)
    finally:
        shutil.rmtree(cache_dir, ignore_errors=True)
