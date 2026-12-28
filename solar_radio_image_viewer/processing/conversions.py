"""
What can be made of an image, in one go: its brightness in another unit, its axes in
the other coordinates, one of its Stokes planes alone, a FITS file or a CASA image.
The window "Convert files" (dialogs/convert_files.py) asks for it.

The steps are taken one after the other, in the order in which the tools of
SolarViewer 1.4 had to be used one on what the other had made: turned first, then the
unit, then the kind of file. So a new file has the pixels and the numbers it had there.

For worker processes, so no Qt here.
"""

import os
import re
import shutil
from typing import NamedTuple, Optional

from .fits_io import is_casa_image, readable_image_path
from .image_meta import brightness_unit, casa_info, casa_obs_time, fits_header, flux_scale, header_frame, image_header, sky_frame
from .maps import in_unit, why_not_in
from .outputs import complete
from .planes import header_planes
from .stokes import get_available_stokes
from .workers import reason

# What the system and the libraries say of what failed, and what is said for it
IN_WORDS = (
    ("No space left on device|Not enough space on disk|Disk quota exceeded", "The disk is full"),
    (r" in (wcs|lin)set\(\)", "The coordinates in the image's header are not valid"),
    ("^No data in ", "There is no image in it"),
    ("encoded as UTF-8|surrogates not allowed", "Its name has letters that are not valid: give it another name"),
)
NO_UNIT = "The image does not say what unit it is in (it has no BUNIT)"
COPIED, IN_RADEC = "copied", "in RA/Dec"  # what a worker says of a new file

# An image that is turned to Solar XY has room for its corners: with the Sun's axis up
# to 26 degrees from the sky's, 1 to 1.8 times as many pixels
SOLAR_GROWS = 1.6


def why_not(error, image):
    """Why the work on the ``image`` (None: on something else) failed, in words for the user."""
    from .series_frames import why

    if image is not None and isinstance(error, OSError) and error.filename == image:  # (it is gone, or may not be read)
        return why(error)
    said = reason(error, image)
    return next((words for theirs, words in IN_WORDS if re.search(theirs, said)), said)


class Kind(NamedTuple):
    """What an image is, for what can be made of it."""

    casa: bool = False  # a CASA image, not a FITS file
    frame: Optional[str] = None  # "solar", "radec", or neither
    unit: str = ""  # as its header names it
    stokes: tuple = ("I",)  # the planes it has
    channels: int = 1
    pixels: tuple = (0, 0)  # along x and y
    bytes_each: int = 4  # of a pixel
    packed: bool = False  # a compressed FITS file
    trouble: str = ""  # why nothing can be said of it
    no_unit: str = ""  # why it cannot be in the other of the two units, if it cannot
    no_turn: str = ""  # why it cannot be in the other coordinates

    @property
    def scale(self):
        """Which of the units that can be converted it is in: "jy", "k" or None."""
        return flux_scale(self.unit)

    @property
    def bytes(self):
        """How large it is as a FITS file, about."""
        across, high = self.pixels
        return max(across * high * self.channels * len(self.stokes) * self.bytes_each, 2880)


def kind_of(path):
    """The Kind of the image ``path``, of which the header alone is read. A CASA image is
    asked by CASA: not on a thread."""
    path = str(path)
    if os.path.isdir(path) and not is_casa_image(path):
        return Kind(trouble="It is a folder, not an image")
    try:
        if is_casa_image(path):
            info = casa_info(path)
            shape, names = [int(size) for size in info.summary["shape"]], list(info.summary["axisnames"])
            channels = next((size for size, name in zip(shape, names) if str(name).lower() == "frequency"), 1)
            kind = Kind(True, sky_frame(path), brightness_unit(path), tuple(get_available_stokes(path)), channels, tuple(shape[:2]))
            return _with_what_it_lacks(kind, path, None, casa_obs_time(info.csys_record))
        header = image_header(path)
        if header.get("NAXIS", 0) < 2:
            raise ValueError("There is no image in it")
        kind = Kind(
            False, header_frame(header), str(header.get("BUNIT") or "").strip(), tuple(get_available_stokes(path)),
            max(1, len(header_planes(header))), (int(header.get("NAXIS1", 0)), int(header.get("NAXIS2", 0))),
            max(4, abs(int(header.get("BITPIX", -32))) // 8),
            "XTENSION" in header or path.lower().endswith((".gz", ".fz")),
        )
        return kind if kind.packed else _with_what_it_lacks(kind, path, header)  # (it would be unpacked for that)
    except Exception as e:  # (the header of a file can say anything, or it was cut off)
        return Kind(is_casa_image(path), trouble=why_not(e, path))


def _with_what_it_lacks(kind, image, header, when=None):
    """``kind``, and what the ``image`` does not say that its conversions need: a beam, a
    frequency, a time, a telescope. ``header`` is that of a FITS file; a CASA image was
    taken at ``when``."""
    from ..coordinates.observer import why_not_turned

    try:
        return kind._replace(
            no_unit=why_not_in(image, header, "Jy/beam" if kind.scale == "k" else "K") if kind.scale else "",
            no_turn=why_not_turned(image, header, when, to_solar=kind.frame == "radec") if kind.frame else "")
    except Exception:  # (then a run will tell)
        return kind


def kinds_of(paths):
    """The Kind of each of ``paths`` (for a worker process, which CASA may be asked in)."""
    return [kind_of(path) for path in paths]


class Wanted(NamedTuple):
    """What the new files are to be. None: as the image is."""

    frame: Optional[str] = None  # "solar" or "radec"
    unit: Optional[str] = None  # "K" or "Jy/beam"
    casa: bool = False  # CASA images, not FITS files


def seconds_for(kind, wanted):
    """About how long one process works on an image of this ``kind``."""
    pixels = kind.bytes / kind.bytes_each / 1e6  # (million)
    turned = wanted.frame is not None and wanted.frame != kind.frame
    in_casa = wanted.casa or kind.casa and turned  # (a task of CASA, in a process of its own)
    return 0.1 + 0.05 * pixels + (0.4 * pixels if turned else 0) + (2.5 if in_casa else 0)


def convert_image(task):
    """Worker: write of the image of the ``task`` (image, output, a Stokes plane or None
    for all of them, what is Wanted) a file that is all of that. Returns what there is to
    say of it: COPIED, where the image was that already, IN_RADEC, or ""."""
    image, output, stokes, wanted = task
    with complete(output) as part:
        return _write(image, part, stokes, wanted)


def _write(image, part, stokes, wanted):
    from .image_parts import write_as_fits

    frame, steps = sky_frame(image), []  # each a function of what it reads and what it writes
    if wanted.frame not in (None, frame):
        steps.append(lambda source, target: _turn(source, target, stokes, wanted.frame))
        frame = wanted.frame
    elif stokes is not None:
        steps.append(lambda source, target: write_as_fits(source, target, stokes))
    if wanted.unit is not None:
        was = brightness_unit(image)
        if not was:
            raise ValueError(kind_of(image).trouble or NO_UNIT)
        if not in_unit(was, wanted.unit):
            steps.append(lambda source, target: _in_unit(source, target, wanted.unit))
    if wanted.casa:
        if not steps and is_casa_image(image):
            shutil.copytree(image, part)
            return COPIED
        steps.append(_import_into_casa)
    if not steps:
        write_as_fits(image, part)
        return "" if is_casa_image(image) and wanted == Wanted() else COPIED

    source = image
    for number, step in enumerate(steps, 1):  # (what is between is beside the last, and goes with its folder)
        last = number == len(steps)
        target = part if last else os.path.join(os.path.dirname(part), f"step{number}.fits")
        step(source, target)
        if source != image:
            os.remove(source)
        source = target
    return IN_RADEC if wanted.casa and frame == "solar" else ""


def _turn(source, target, stokes, frame):
    """Write the image ``source``, or its ``stokes`` plane alone, in the coordinates
    ``frame``, the ones it is not in."""
    from ..coordinates import helioprojective

    if frame == "radec":
        helioprojective.convert_hpc_to_radec(source, target, stokes=stokes)
    elif stokes is None:
        helioprojective.convert_and_save_hpc_all_stokes(source, target)
    else:
        helioprojective.convert_and_save_hpc(source, target, Stokes=stokes)


def _in_unit(source, target, unit):
    from .maps import convert_unit

    convert_unit(source, target, unit)


def _import_into_casa(source, target):
    """Write the FITS file ``source`` as the CASA image ``target``, in RA/Dec: a CASA image
    has no Solar XY."""
    from .casa_tasks import run_casa_task

    if is_casa_image(source):
        raise ValueError("It is a CASA image already")
    fits_header(source)  # (says what is wrong with a file CASA only cannot open)
    if sky_frame(source) == "solar":
        # CASA would take Solar X/Y for the sky near RA 0, Dec 0
        from ..coordinates.helioprojective import convert_hpc_to_radec

        turned = os.path.join(os.path.dirname(target), "radec.fits")
        convert_hpc_to_radec(source, turned)
        source = turned
    run_casa_task(
        "importfits",
        fitsimage=os.path.abspath(readable_image_path(source)),
        imagename=os.path.abspath(target),
        overwrite=True,
    )
