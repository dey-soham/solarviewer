"""
The small pictures of the recent files on the welcome page (ui/empty_canvas.py).

One is made as its file is opened, from what is on the screen then, on a
thread. It is kept in the cache folder for as long as the file is in a recent
list (ui/recent_files.py), and not shown once the file has changed. Images on
a server have none: they are in no list.
"""

import hashlib
import logging
import os
import threading
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

SIZE = 96  # pixels: more than twice what is shown, for screens as fine as that
SUFFIX = ".png"


def previews_folder():
    """Where they are kept (a cache of its own in File > Manage cache…)."""
    return Path.home() / ".cache" / "solarviewer" / "previews"


def _file_of(path):
    return previews_folder() / (hashlib.sha1(path.encode("utf-8", "replace")).hexdigest() + SUFFIX)


def preview_of(path):
    """The file with the picture of ``path``, None if there is none of it as
    it is now. Asks the disk."""
    picture = _file_of(path)
    try:
        return str(picture) if picture.stat().st_mtime >= os.path.getmtime(path) else None
    except OSError:
        return None


def keep_preview(path, draw, listed):
    """Keep the picture of the file ``path`` that ``draw()``, called on a
    thread, returns (a PIL image or a QImage), and of all others only those
    of the files that ``listed()`` names then."""

    def keep():
        target = _file_of(path)
        # (its own: opened twice in a row, a file has two threads at it)
        partial = target.with_suffix(f".{os.getpid()}-{threading.get_ident()}.part")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if draw().save(str(partial), "PNG") is False:  # (a QImage does not raise)
                raise OSError(f"{partial} could not be written")
            os.replace(partial, target)
        except Exception as e:
            # (for a full disk one line is enough, for each image opened)
            logger.warning(f"No small picture of {path} could be kept: {e}", exc_info=not isinstance(e, OSError))
            _remove(partial)
        keep_only(listed())

    threading.Thread(target=keep, name="preview", daemon=True).start()


def keep_only(paths):
    """Remove the pictures of all files but ``paths``."""
    kept = {_file_of(path).name for path in paths}
    try:
        with os.scandir(previews_folder()) as entries:
            gone = [entry.path for entry in entries if entry.name.endswith(SUFFIX) and entry.name not in kept]
    except OSError:
        return  # (none was made yet)
    for picture in gone:
        _remove(picture)


def _remove(picture):
    try:
        os.remove(picture)
    except OSError:
        pass  # (it is not there, or cannot be removed: a cache)


def drawer(artist):
    """What draws the picture of what the image ``artist`` (Matplotlib's, its
    first row at the bottom; or None) shows now, for ``keep_preview``. None if
    it shows no values in a colormap."""
    if artist is None or np.ndim(artist.get_array()) != 2:
        return None
    values, norm, cmap = artist.get_array(), artist.norm, artist.cmap
    step = max(1, min(values.shape[:2]) // (4 * SIZE))
    # (a small copy: the image itself may have gone before the thread is at it)
    sample = np.ma.filled(np.ma.array(values[::step, ::step], dtype="f4", copy=True), np.nan)
    return lambda: draw_preview(sample, norm, cmap)


def draw_preview(values, norm, cmap):
    """A square picture, SIZE pixels wide, of the bright part of ``values``
    [row, column], the first row at its bottom, in the colours they are
    shown in."""
    from PIL import Image

    shades = np.ma.filled(np.ma.asarray(norm(np.ma.masked_invalid(values)), dtype="f4"), np.nan)
    colours = cmap(np.ma.masked_invalid(shades[bright_part(shades)]), bytes=True)[::-1]
    return Image.fromarray(colours).resize((SIZE, SIZE), Image.LANCZOS)


def bright_part(shades):
    """The square of ``shades`` (0 to 1, NaN where there is nothing), as two
    slices, that has what is bright in it, and as much again around: the Sun
    in an image of the whole sky would be a dot. All that fits a square where
    the bright pixels are all over."""
    height, width = shades.shape
    filled = np.nan_to_num(shades, nan=0.0)
    side, middle = min(height, width), (height / 2, width / 2)
    bright = filled > max(0.25, (np.median(filled) + filled.max()) / 2)
    if bright.any():
        # (a few pixels furthest out do not count: noise, a hot pixel)
        rows, columns = (np.percentile(where, (2, 98)) for where in np.nonzero(bright))
        spread = max(rows[1] - rows[0], columns[1] - columns[0]) + 1
        middle = rows.mean(), columns.mean()
        side = int(min(side, max(2 * spread, side / 6)))
    starts = (int(min(max(0, at - side / 2), length - side)) for at, length in zip(middle, (height, width)))
    return tuple(slice(start, start + side) for start in starts)
