"""
Videos in helioprojective or RA/Dec coordinates, whatever the images are in.

Images are converted the way the main window converts an image (its RA/Dec |
Solar XY control): RA/Dec images to helioprojective with all Stokes kept, and
helioprojective ones back to RA/Dec. Converted files are kept in a cache
folder, shared by the preview, the worker processes and later videos, so
each image is converted once.
"""

import hashlib
import logging
import os
import shutil
import tempfile
from contextlib import contextmanager, suppress

from ..processing.fits_io import fits_image_path
from ..processing.planes import cube_of
from ..processing.workers import is_damaged
from ..utils.reasons import why_failed

logger = logging.getLogger(__name__)

# Video coordinate choices: the images' own, helioprojective, RA/Dec
COORDINATES = ("native", "hpc", "radec")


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
    if not os.path.exists(cube_of(path)[0]):
        return "is not there"
    if is_damaged(str(error)):
        return "is not a FITS file, or a damaged one"
    text = str(error).splitlines()[0].strip(" .") if str(error).strip() else type(error).__name__
    if os.path.basename(os.path.normpath(path)) in text:
        logger.warning(f"{path}: {error}")
        text = why_failed(error) if getattr(error, "errno", None) else type(error).__name__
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
    """The FITS file to read for frame image ``path``: ``path`` itself (or a
    FITS file of it, for a CASA image and a plane of a cube), or a copy
    converted to ``options["coordinates"]``. Raises FrameError."""
    target = options.get("coordinates") or "native"
    if target == "native":
        try:
            return fits_image_path(path)
        except Exception as e:
            raise FrameError(why_unreadable(path, e))
    cache_dir = options.get("coordinate_cache")
    if not cache_dir:
        raise ConversionError("could not be converted (there is no folder for converted images)")
    return converted_file(path, target, cache_dir)


def converted_file(path, target, cache_dir, again=False):
    """``path`` in coordinates ``target`` ("hpc" or "radec"): ``path``
    itself (as FITS) if it already is, else the converted copy in
    ``cache_dir`` (made now if needed). An image that could not be converted
    is only tried ``again`` if asked to: every frame of it asks for it."""
    from ..processing.image_meta import fits_header, file_signature

    # (of the user's own file: the time of one unpacked or exported from it is that of its last use)
    signature = file_signature(cube_of(path)[0])
    try:
        source = fits_image_path(path)
        own = coordinate_type(fits_header(source))
    except Exception as e:
        raise ConversionError(why_unreadable(path, e))
    if own == target:
        return source
    if own not in ("hpc", "radec"):
        raise ConversionError("has no sky coordinates to convert")

    key = f"{os.path.abspath(path)}|{signature}|{target}"
    name = hashlib.sha1(key.encode()).hexdigest()[:20] + ".fits"
    out = os.path.join(cache_dir, name)
    if os.path.exists(out):
        return out
    failed = ConversionError(
        "could not be converted to helioprojective coordinates "
        "(that needs its time and the telescope's position)"
        if target == "hpc"
        else "could not be converted to RA/Dec coordinates"
    )
    note = f"{out}.failed"
    if os.path.exists(note) and not again:
        raise failed

    os.makedirs(cache_dir, exist_ok=True)
    # Written under a name of its own, then renamed: other processes may be
    # converting the same image
    partial = os.path.join(cache_dir, f".{os.getpid()}-{name}")
    try:
        if target == "hpc":
            from ..coordinates.helioprojective import convert_and_save_hpc_all_stokes

            done = convert_and_save_hpc_all_stokes(source, partial, overwrite=True)
        else:
            from ..coordinates.helioprojective import convert_hpc_to_radec

            done = convert_hpc_to_radec(source, partial, overwrite=True)
    except Exception as e:
        done = False
        logger.warning(f"Converting {path} failed: {e}")
    if not done or not os.path.exists(partial):
        if os.path.exists(partial):
            os.remove(partial)
        with suppress(OSError):  # (a full disk, say, which is why it failed: then it is tried again)
            open(note, "w").close()
        raise failed
    os.replace(partial, out)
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
