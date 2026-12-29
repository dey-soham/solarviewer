"""
The files a job on many images writes: what they are called, and writing each
in full before it takes its place, so that a job stopped half-way leaves no
half-written file under a good name (which the next one, told to skip what is
there, would take for a result).

For worker processes, so no Qt here.
"""

import os
import shutil
from contextlib import contextmanager

from ..utils.whole_files import beside, full_disk_told
from .fits_io import image_stem, is_casa_image, named_as_fits

CASA_EXTENSIONS = (".image", ".im")


def output_name(pattern, path, casa=False):
    """The name ``pattern`` gives the output made from the image ``path``:
    ``*`` stands for the image's name without its extension. A pattern without
    one goes before it: centered.fits gives centered_<name>.fits. The name
    ends as a FITS file's does, or with ``casa`` as a CASA image's."""
    if "*" in pattern:
        name = pattern.replace("*", image_stem(path))
    else:
        prefix = image_stem(pattern)
        name = f"{prefix}_{image_stem(path)}{pattern[len(prefix):]}"
    if casa:
        return name if name.lower().endswith(CASA_EXTENSIONS) else f"{image_stem(name)}.image"
    return name if named_as_fits(name) else f"{image_stem(name)}.fits"


def with_plane(path, stokes):
    """``path`` for a file of the ``stokes`` plane alone: sun_Q.fits."""
    folder, name = os.path.split(path)
    stem = image_stem(name)
    return os.path.join(folder, f"{stem}_{stokes}{name[len(stem):]}")


def _part_folder(path):
    folder, name = os.path.split(os.path.abspath(path))
    return os.path.join(folder, beside(f".{name}", ".part"))


def discard_part(path):
    """Remove what a job that failed or was stopped had written of ``path``."""
    folder = _part_folder(path)
    replaced = os.path.join(folder, "replaced")
    if os.path.lexists(replaced) and not os.path.lexists(path):
        os.replace(replaced, path)  # (it ended between the two renames of complete)
    shutil.rmtree(folder, ignore_errors=True)


@contextmanager
def complete(path):
    """Where to write the file or CASA image ``path``: under its own name (the
    writers go by the extension) in a hidden folder beside it, which is also
    the place for temporary files. Once written, it is moved to its place."""
    if os.path.isdir(path) and not is_casa_image(path):
        raise ValueError(f"There is a folder called {os.path.basename(path)}")
    folder = _part_folder(path)
    discard_part(path)
    try:
        os.makedirs(folder)
    except OSError as e:  # (it names the hidden folder)
        raise OSError(e.errno, e.strerror, os.path.dirname(folder)) from e
    part = os.path.join(folder, os.path.basename(path))
    try:
        with full_disk_told(path):
            yield part
            if os.path.lexists(path) and (os.path.isdir(part) or os.path.isdir(path)):
                # (a rename does not replace a CASA image, which is a folder)
                os.replace(path, os.path.join(folder, "replaced"))
            os.replace(part, path)
    finally:
        discard_part(path)
