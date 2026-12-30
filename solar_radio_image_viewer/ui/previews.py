"""
The small pictures of the recent files on the start page (ui/empty_canvas.py).

One is made as its file is opened, from what is on the screen then, on a
thread; of a file that has none (the version that opened it made another kind,
or it changed since) from the file itself, an image in a worker process. It is kept in
the cache folder for as long as the file is in a recent list
(ui/recent_files.py), and not shown once the file has changed. Images on a
server have none: they are in no list.
"""

import hashlib
import logging
import os
import threading
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

WIDTH, HEIGHT = 336, 192  # pixels: twice what is shown, for screens as fine as that
SUFFIX = "-wide.png"
MADE_OF = 768  # pixels along the longer side of what one is made of, of which it is a part
MOST_BYTES = 300e6  # a file larger than that is not read for its picture


def previews_folder():
    """Where they are kept (a cache of its own in Preferences, Storage)."""
    return Path.home() / ".cache" / "solarviewer" / "previews"


def file_of(path, suffix=SUFFIX):
    """The file that is kept of the file ``path``: its picture."""
    return previews_folder() / (hashlib.sha1(path.encode("utf-8", "replace")).hexdigest() + suffix)


def preview_of(path):
    """The file with the picture of ``path``, None if there is none of it as
    it is now. Asks the disk."""
    picture = file_of(path)
    try:
        return str(picture) if picture.stat().st_mtime >= os.path.getmtime(path) else None
    except OSError:
        return None


def keep_preview(path, draw, listed):
    """Keep the picture of the file ``path`` that ``draw()``, called on a
    thread, returns (a PIL image or a QImage), and of all others only those
    of the files that ``listed()`` names then."""

    def keep():
        write(path, draw)
        keep_only(listed())

    threading.Thread(target=keep, name="preview", daemon=True).start()


def write(path, draw):
    """Write the picture ``draw()`` returns as that of the file ``path``.
    Returns whether it is there."""
    target = file_of(path)
    # (its own: opened twice in a row, a file has two threads at it)
    partial = target.with_suffix(f".{os.getpid()}-{threading.get_ident()}.part")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if draw().save(str(partial), "PNG") is False:  # (a QImage does not raise)
            raise OSError(f"{partial} could not be written")
        os.replace(partial, target)
        return True
    except Exception as e:
        # (for a full disk one line is enough, for each image opened)
        logger.warning(f"No small picture of {path} could be kept: {e}", exc_info=not isinstance(e, OSError))
        _remove(partial)
        return False


def keep_only(paths):
    """Remove what is kept of all files but ``paths``."""
    kept = {file_of(path, suffix).name for path in paths for suffix in (SUFFIX, ".json")}
    try:
        with os.scandir(previews_folder()) as entries:
            gone = [entry.path for entry in entries if entry.name.endswith((".png", ".json")) and entry.name not in kept]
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
    step = max(1, min(values.shape[:2]) // (2 * WIDTH))
    # (a small copy: the image itself may have gone before the thread is at it)
    sample = np.ma.filled(np.ma.array(values[::step, ::step], dtype="f4", copy=True), np.nan)
    return lambda: draw_preview(sample, norm, cmap)


def draw_preview(values, norm, cmap):
    """A picture, WIDTH by HEIGHT pixels, of the bright part of ``values``
    [row, column], the first row at its bottom, in the colours they are
    shown in."""
    from PIL import Image

    shades = np.ma.filled(np.ma.asarray(norm(np.ma.masked_invalid(values)), dtype="f4"), np.nan)
    colours = cmap(np.ma.masked_invalid(shades[bright_part(shades)]), bytes=True)[::-1]
    return Image.fromarray(np.ascontiguousarray(colours[..., :3])).resize((WIDTH, HEIGHT), Image.LANCZOS)


def bright_part(shades):
    """The part of ``shades`` (0 to 1, NaN where there is nothing), as two
    slices and in the shape of a picture, that has what is bright in it, and
    as much again around: the Sun in an image of the whole sky would be a dot.
    As much as there is where the bright pixels are all over."""
    height, width = shades.shape
    filled = np.nan_to_num(shades, nan=0.0)
    side, middle = min(height, width), (height / 2, width / 2)
    bright = filled > max(0.25, (np.median(filled) + filled.max()) / 2)
    if bright.any():
        # (a few pixels furthest out do not count: noise, a hot pixel)
        rows, columns = (np.percentile(where, (2, 98)) for where in np.nonzero(bright))
        spread = max(rows[1] - rows[0], columns[1] - columns[0]) + 1
        middle = rows.mean(), columns.mean()
        side = min(side, max(2 * spread, side / 6))
    shape = WIDTH / HEIGHT
    down = min(side, width / shape)
    slices = []
    for at, length, taken in zip(middle, (height, width), (down, down * shape)):
        taken = max(1, min(length, round(taken)))
        start = int(min(max(0, at - taken / 2), length - taken))
        slices.append(slice(start, start + taken))
    return tuple(slices)


def make_preview(path):
    """Make the picture of the image or the dynamic spectrum ``path`` from its file.
    Returns whether it is there. It waits for that: on a thread."""
    try:
        if os.path.getsize(path) > MOST_BYTES:
            return False
        picture = picture_in_small(path)
    except Exception as e:  # (of a file of any kind, damaged perhaps)
        logger.info(f"No small picture of {path}: {e}")
        return False
    return write(path, lambda: picture)


def picture_in_small(path):
    """The picture of the image or the dynamic spectrum in the file ``path``, a PIL
    image, in the colours it would open in. Raises where there is none. An image is
    read in a worker process, which is waited for: on a thread."""
    from ..processing.fits_io import SPECTRUM, fits_kind

    return draw_spectrum(path) if fits_kind(path) == SPECTRUM else draw_preview(*image_in_small(path, MADE_OF))


def draw_spectrum(path):
    """The picture of a dynamic spectrum, as its viewer keeps one of a file it has
    open: the time goes to the right, the low frequencies are at the bottom, each
    channel is seen against its median, and the range is the one that bursts show in
    beside channels with interference. Of a large file some of the samples are read."""
    import matplotlib
    from astropy.io import fits
    from PIL import Image

    from ..pipeline.spectra_common import dark_in_linear, log_steepness
    from ..pipeline.spectra_range import range_of

    # (values that are scaled as they are read, astropy reads all at once: _some_samples scales its own)
    values, columns_are_times, upwards = _some_samples(
        fits.open(path, memmap=True, lazy_load_hdus=True, do_not_scale_image_data=True))
    values = values if columns_are_times else values.T
    values = values[::-1] if upwards else values
    values = values[np.isfinite(values).any(axis=1)]  # (a channel with nothing in it is no black line)
    medians = np.nanmedian(values, axis=1, keepdims=True)
    values = values - medians if (medians <= 0).any() else values / medians
    finite = values[np.isfinite(values)]
    low, high = range_of(values.T)
    shades = np.clip((values - low) / ((high - low) or 1), 0, 1)
    if dark_in_linear(finite, low, high):
        steep = log_steepness(low, high)
        shades = np.log1p(steep * shades) / np.log1p(steep)
    colours = matplotlib.colormaps["inferno"](np.nan_to_num(shades), bytes=True)[..., :3]
    return Image.fromarray(np.ascontiguousarray(colours)).resize((WIDTH, HEIGHT), Image.LANCZOS)


def _some_samples(hdul):
    """(some of the samples of the spectrum in ``hdul``, whether its columns are the
    times, whether its frequencies go up from its first to its last)."""
    with hdul:
        named = {str(hdu.header.get("EXTNAME", "")).strip().upper(): hdu for hdu in hdul}
        hdu = named.get("DYNAMIC_SPECTRUM") or next(
            hdu for hdu in hdul if hdu.is_image and hdu.header.get("NAXIS", 0) >= 2)
        data, header = hdu.data, hdu.header
        while data.ndim > 2:
            data = data[0]
        first, second = (str(header.get(f"CTYPE{axis}", "")).upper() for axis in (1, 2))
        columns_are_times = "TIME" in first or "FREQ" in second
        band = named.get("FREQ_AXIS")
        if band is not None:
            upwards = band.data["FREQ_MHz"][0] <= band.data["FREQ_MHz"][-1]
        else:
            upwards = float(header.get(f"CDELT{2 if columns_are_times else 1}", 1) or 1) > 0
        steps = [max(1, length // (2 * WIDTH)) for length in data.shape]
        kept = data[:: steps[0], :: steps[1]]
        values = (np.array(kept, dtype="f8") * header.get("BSCALE", 1) + header.get("BZERO", 0)).astype("f4")
        if "BLANK" in header and kept.dtype.kind in "iu":
            values[kept == header["BLANK"]] = np.nan
        if "NODATA" in header:
            values[values == float(header["NODATA"])] = np.nan
        return values, columns_are_times, upwards


def get_ready():
    """Have a process start that will read images for their pictures: it takes a
    second or two, and they are wanted soon."""
    from ..processing import small_pictures
    from ..processing.series_pool import series_pool

    series_pool.submit(small_pictures.__name__, "grid_of", {})


class NoPicture(ValueError):
    """There is none of an image: its words say why, to the user. ``coming``: for now, as the
    file is still being written."""

    def __init__(self, why, coming=False):
        super().__init__(why)
        self.coming = coming


def image_in_small(path, most):
    """(values, norm, colormap) of the image in the file ``path``: its values [row,
    column], the first row at the bottom, some ``most`` pixels along its longer side,
    and how they are coloured as it opens. Raises NoPicture, saying why, where there
    is none. It waits for a worker process: on a thread."""
    import matplotlib

    from ..core.presets import get_preset, resolve_cmap
    from ..processing import small_pictures
    from ..processing.image_meta import image_header
    from ..processing.instruments import detect_instrument
    from ..processing.pictures import Look, Reading
    from ..processing.series_pool import series_pool
    from .looks import usual_look

    stretch, cmap, gamma = usual_look()
    rule = "minmax"
    try:
        match = detect_instrument(image_header(path), path)
    except Exception:  # (a CASA image)
        match = None
    if match is not None:
        preset = get_preset(*match)
        stretch, cmap, gamma, rule = preset.stretch, resolve_cmap(preset, cmap), preset.gamma or gamma, "p01_999"
    look = Look(cmap, stretch, gamma, rule)
    everything = small_pictures.View((most, most), (0, 1), (0, 1), (0, 0), sky="")
    small = series_pool.submit(small_pictures.__name__, "small_picture", path, Reading(), look, everything).result()
    if small.left_out:
        raise NoPicture(small.left_out, small.coming)
    values = small.values[::-1]
    there = np.isfinite(values)  # (the picture is a square: the image in it need not be)
    rows, columns = np.flatnonzero(there.any(axis=1)), np.flatnonzero(there.any(axis=0))
    values = values[rows[0] : rows[-1] + 1, columns[0] : columns[-1] + 1]
    return values, small_pictures.norm_of([small], look, rule), matplotlib.colormaps[cmap]
