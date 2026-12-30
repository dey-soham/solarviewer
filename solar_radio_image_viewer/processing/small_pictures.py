"""
Small pictures of images, many at a time: the overview of a folder
(core/overview.py).

They are made in worker processes, as the finished pictures of
``pictures.py`` are, of images read as the window reads them. But what comes
back is not coloured: it is the values under the pixels of the picture, and
what a range is found from in all the values of the image. The window gives
them their colours (:func:`norm_of`, :func:`coloured`), each picture by itself
or many in one range, and others at once, without an image being read again.

A picture shows the part of the sky that is on the canvas, whatever pixels
its own image has: another size, other coordinates (layer_geometry.py). So no
file is converted for it, which takes ten times as long as all the rest. An
image that was taken from another place in space is shown as a step to it shows
it: not as from here, which would leave half of it blank.

No Qt here, and nothing of the window.
"""

import logging
import math
from functools import partial
from typing import NamedTuple, Optional, Union

import numpy as np

from .fits_io import fits_image_path
from .image_data import default_rms_box, downsample_factor
from .image_meta import fits_header
from .layer_geometry import Place, observatory, of_two_places, onto, place_of, source_pixels
from .maps import in_unit, unit_factor
from .norms import difference_norm, stretch_norm, zscale_samples
from .pictures import _drawn, _facts, _is_ratio, _know, _read, unreadable
from .planes import header_of, plane_to_show
from .radial_filter import MODES
from .ranges import PERCENTILES, about_no_change, compute_range, display_range
from .regions import statistics
from .rms import noise_box
from .series_frames import Frame, header_frame, why
from .sky_view import has_the_sun, pixel_scales, pixels_turned
from .stokes import product_unit, uses_rms
from .temp_files import copies_for_now

logger = logging.getLogger(__name__)

# So many values stand for all those of an image: with one in a thousand of
# them between each and the next, a range from the 0.1 to the 99.9 percentile
# is found as in the image itself
SAMPLE = 1001
MANY = 4_000_000  # values: of an image with more, some are looked at for that
FOR_ZSCALE = 600  # as norms.stretch_norm has it
# Of images in one range so many, as a part of them all, may go beyond either end
# of it: one that is damaged would darken all the others
BEYOND = 0.01
UNITS = {"k": "K", "jy": "Jy/beam"}  # what Reading.view calls "k" and "jy"
# What a FITS header says of the pixels of an image, but for where on the sky
# the reference pixel is
GRID = (
    "CTYPE1", "CTYPE2", "CRPIX1", "CRPIX2", "CDELT1", "CDELT2", "CUNIT1", "CUNIT2", "CROTA2",
    "PC1_1", "PC1_2", "PC2_1", "PC2_2", "CD1_1", "CD1_2", "CD2_1", "CD2_2",
)


class View(NamedTuple):
    """What the pictures show: the part of the sky that is on the canvas."""

    size: tuple  # of a picture: (width, height) in pixels
    xlim: tuple  # the limits of the axes, in pixels of the image on the canvas
    ylim: tuple
    shape: tuple  # of that image, [x, y]
    grid: tuple = ()  # and its grid_of; (): it is a converted one, no file has such a grid
    # Where its pixels are (place_shown), for the images of another grid:
    # without it their pictures come back with nothing but ``elsewhere``
    sky: Union[None, Place, str] = None
    # What its header says, for an image to which what is seen turns on with the Sun
    # from that one, as from one cut-out that goes along with it to another...
    frame: Optional[Frame] = None
    # ...and whether it is seen at the same pixels there, whatever the grid is
    # (sky_view.KeptView has both)
    still: bool = False


class SmallPicture(NamedTuple):
    """An image in small, without colours, or why there is none."""

    path: str
    pixels: Optional[np.ndarray] = None  # [row from the top, column], packed: see values
    packing: tuple = (0.0, 1.0)  # what was taken off them, and what they were divided by then
    # What a range is found from, in all the values that are drawn: SAMPLE of
    # them, sorted and evenly spread, those ZScale looks at, and the noise
    sample: Optional[np.ndarray] = None
    for_zscale: Optional[np.ndarray] = None
    noise: float = 0.0
    stokes: str = "I"  # the product shown (Stokes I where the one asked for is missing)
    unit: str = ""  # of its values: the image's, or the filter's
    compared: Optional[tuple] = None  # of a difference: what it is of, a differences.Compared
    elsewhere: bool = False  # it has another grid, and the view does not say where its sky is
    refused: str = ""  # there is no difference to show, and why
    error: str = ""  # there is no picture: what is the matter with the image
    coming: bool = False  # ...for now: the file is still being written

    @property
    def values(self):
        """What is under its pixels, NaN beside the image. (Of the 16 bits
        they are kept in, some come out as the next colour of the colormap.)"""
        less, by = self.packing
        return self.pixels.astype(np.float32) * np.float32(by) + np.float32(less)

    @property
    def peak(self):
        """The highest value of the image, None if it has none."""
        return float(self.sample[-1]) if self.sample is not None and len(self.sample) else None

    @property
    def kind(self):
        """What its values are: those of one kind can share a range."""
        return self.stokes, self.unit, self.compared and self.compared.kind

    @property
    def left_out(self):
        """Why there is no picture, "" if there is one."""
        blank = self.sample is not None and not len(self.sample)
        return self.error or self.refused or ("Every pixel is blank" if blank else "")


def grid_of(header, record=None):
    """The grid of an image by its FITS ``header``, or, of a CASA image, by the
    ``record`` of its coordinates: images with the same one are stepped through
    pixel by pixel. (In those of two spacecraft the same pixels are not the same
    place on the Sun.)"""
    if header:
        return *(header.get(key) for key in GRID), observatory(header)
    sky = next((part for name, part in (record or {}).items() if name.startswith("direction")), {})
    return tuple(str(np.asarray(sky.get(key)).tolist()) for key in ("projection", "crpix", "cdelt", "pc", "units"))


def place_shown(path, header, most):
    """The ``sky`` of a View, the layer_geometry.Place of the image on the canvas,
    "" if its coordinates cannot be read, and its ``frame``. It is of the file
    ``path`` with this FITS ``header`` ({}: a CASA image), and has ``most`` pixels
    along its longer side as it is drawn. (The Sun in it takes the first time half
    a second to find: this is for a worker process, too.)"""
    try:
        place = place_of(header or _exported(path), path=path)
    except ValueError as e:
        logger.info(f"Nothing can be put on {path}: {e}")
        return "", None
    return place.every(downsample_factor(place.shape, most)), header_frame(path, header) if header else None


def small_picture(path, reading, look, view):
    """The :class:`SmallPicture` of the image ``path``, read as ``reading`` (a
    pictures.Reading) says, where ``view`` is; ``look`` (a pictures.Look) says
    whether its background is taken away, and which filter it is drawn
    through. It never raises."""
    try:
        wrong = unreadable(path)
        if wrong:
            return SmallPicture(path, **wrong)
        planes, plane = plane_to_show(path, reading.plane, reading.of_planes)
        with copies_for_now():
            return _small(path, reading._replace(plane=plane, of_planes=len(planes)), look, view)
    except Exception as e:
        logger.info(f"No small picture of {path}: {e}")
        return SmallPicture(path, error=why(e))


def _small(path, reading, look, view):
    read = _read(path, reading, path)
    if read.refused:
        return SmallPicture(path, refused=read.refused)
    header = header_of(dict(read.header), read.planes, read.plane) if read.header is not None else {}
    same = tuple(read.pix.shape) == view.shape and grid_of(header, read.csys_record) == view.grid
    same = same or view.still and all(abs(new - old) <= 2 for new, old in zip(read.pix.shape, view.shape))
    if not same and view.sky is None:
        return SmallPicture(path, elsewhere=True)
    move = _same_pixels if same else _from_canvas(path, read, header, view)
    read, unit = _in_its_unit(path, read, header, reading)
    data = read.pix
    if look.radial != "off" or look.subtract:
        facts, _frame = _facts(path, path, read, look.radial != "off", "")
        if look.centre and move is not None:
            # (it goes with the middle of the Sun, not with what is before that)
            by_sky = move if view.frame is None else _from_canvas(path, read, header, view._replace(frame=None))
            look = look._replace(centre=tuple(float(c) for c in by_sky(*look.centre)))
        data = _drawn(path, read, look, facts)
        if look.radial != "off":
            unit = MODES[look.radial][1]
        elif data is not read.pix:
            unit = f"{unit} less background".strip()
    values = _under(data, *(_whole(data.shape, view.size) if move is None else move(*_pixels(view))))
    pixels, packing = _packed(values)
    # (that of the reading is in the pixels of the view: turned for that, the image has others)
    box = read.rms_box or (default_rms_box(data.shape) if reading.view[0] else reading.rms_box)
    sample, for_zscale, noise = _summed_up(data, box)
    return SmallPicture(path, pixels, packing, sample, for_zscale, noise, read.stokes, unit, read.compared)


def _in_its_unit(path, read, header, reading):
    """The image ``read`` in the unit it is viewed in, and that unit."""
    if _is_ratio(read.compared):
        return read, ""
    unit = str((header.get("BUNIT") if header else getattr(read.info, "brightness_unit", "")) or "")
    wanted = UNITS.get(reading.view[1])
    if wanted and not in_unit(unit, wanted) and not uses_rms(read.stokes):
        cube = path if reading.of_planes > 1 else None
        factor = unit_factor(path, header or _exported(path), wanted, cube)
        read, unit = read._replace(pix=read.pix * np.float32(factor)), wanted
    return read, product_unit(read.stokes, unit)


# ------------------------------------------------------------- what it shows


def _pixels(view):
    """The middles of the pixels of a picture, in those of the image on the
    canvas: arrays x and y, [row from the top, column]."""
    width, height = view.size
    x = view.xlim[0] + (np.arange(width) + 0.5) / width * (view.xlim[1] - view.xlim[0])
    y = view.ylim[1] - (np.arange(height) + 0.5) / height * (view.ylim[1] - view.ylim[0])
    return np.meshgrid(x, y)


def _whole(shape, size):
    """The same for all of an image of ``shape``, as large as there is room."""
    (width, height), (nx, ny) = size, shape
    step = max(nx / width, ny / height)
    x = (nx - 1) / 2 + (np.arange(width) - (width - 1) / 2) * step
    y = (ny - 1) / 2 - (np.arange(height) - (height - 1) / 2) * step
    return np.meshgrid(x, y)


def _same_pixels(x, y):
    """What _from_canvas gives for an image on the same grid: as for a step to
    it, what is seen of it are the same pixels."""
    return x, y


def _from_canvas(path, read, header, view):
    """What takes the pixels (x, y) of the image on the canvas to those of the
    one ``read``, which has another grid: those with the same point of the
    Sun, or of the sky. None if it has no place there: all of it is shown."""
    if not view.sky:
        return _same_pixels if tuple(read.pix.shape) == view.shape else None
    try:
        own = place_of(header or _exported(path), path=path)
        own = own.every(downsample_factor(own.shape, max(read.pix.shape)))
        source_pixels(view.sky, own, 0.0, 0.0)  # (it raises where the two do not go together)
    except ValueError as e:
        logger.info(f"All of {path} is shown: {e}")
        return None
    turned_on = _turned_on(view, own, header_frame(path, header) if header else None)
    # (a view turned to other coordinates turns its picture, too)
    if view.grid and view.sky.kind == own.kind and of_two_places(view.sky, own):
        return _as_a_step(view, own, *turned_on)
    return partial(_on_the_sun, view.sky, own, *turned_on)


def _turned_on(view, own, frame):
    """How many pixels what is on the canvas turns on with the Sun to the image of the
    Place ``own`` and its ``frame``: in those of the canvas, and in its own."""
    if view.frame is None or frame is None:
        return (0, 0), (0, 0)
    return pixels_turned(view.frame, view.sky.wcs, frame, own.wcs)


def _on_the_sun(base, own, first, then, x, y):
    """layer_geometry.source_pixels, with _turned_on."""
    there = source_pixels(base, own, np.add(x, first[0]), np.add(y, first[1]))
    return tuple(at + by for at, by in zip(there, then))


def _as_a_step(view, own, first, then):
    """The same as a step to the image has it (sky_view.limits_for): the same place
    on the Sun in the middle (or, of a view of all of that, the same Solar X and Y),
    and as much of the sky round it. None, for all of it, of a view of a whole image,
    and where it has none of that."""
    limits, sides = (view.xlim, view.ylim), zip((view.xlim, view.ylim), view.shape)
    if all(abs(min(ends) + 0.5) <= 0.01 and abs(max(ends) - size + 0.5) <= 0.01 for ends, size in sides):
        return None
    middle = [sum(ends) / 2 for ends in limits]
    there = onto(view.sky, own, *np.add(middle, first), alike=has_the_sun(view.sky, limits))
    there = [float(at) + by for at, by in zip(there, then)]
    larger = np.divide(pixel_scales(view.sky.wcs), pixel_scales(own.wcs))
    reach = [abs(ends[1] - ends[0]) / 2 * by for ends, by in zip(limits, larger)]
    if not all(-0.5 - by <= at <= size - 0.5 + by for at, by, size in zip(there, reach, own.shape)):
        return None  # (not a number, too)
    return partial(_shifted, middle, there, larger)


def _shifted(middle, there, larger, x, y):
    return tuple(at + by * (np.asarray(value) - here) for value, here, at, by in zip((x, y), middle, there, larger))


def the_same_place(old, new):
    """Whether two views, each with its ``sky``, show the same place of the Sun, or of
    the sky, to half a pixel of the pictures."""
    x, y = np.meshgrid(old.xlim, old.ylim)
    try:
        there = _on_the_sun(new.sky, old.sky, *_turned_on(new, old.sky, old.frame), *np.meshgrid(new.xlim, new.ylim))
    except ValueError:
        return False
    pixel = max(old.xlim[1] - old.xlim[0], old.ylim[1] - old.ylim[0]) / max(old.size)
    away = np.hypot(there[0] - x, there[1] - y)
    return bool((away < 0.6 * pixel).all())  # (a NaN is nowhere)


def _exported(path):
    """The FITS header of a CASA image."""
    return fits_header(fits_image_path(path))


def _under(data, x, y):
    """The values of ``data`` [x, y] in the pixels that hold the positions
    (``x``, ``y``), NaN beside them: as the canvas draws an image."""
    with np.errstate(invalid="ignore"):
        inside = (x >= -0.5) & (x < data.shape[0] - 0.5) & (y >= -0.5) & (y < data.shape[1] - 0.5)
    values = np.full(x.shape, np.nan)
    values[inside] = data[np.floor(x[inside] + 0.5).astype(int), np.floor(y[inside] + 0.5).astype(int)]
    return values


def _packed(values):
    """``values`` in 16 bits each, and their packing (see SmallPicture)."""
    there = np.isfinite(values)
    if not there.any():
        return np.full(values.shape, np.nan, np.float16), (0.0, 1.0)
    less = float(np.median(values[there]))
    by = float(np.abs(values[there] - less).max()) or 1.0
    return np.where(there, (values - less) / by, np.nan).astype(np.float16), (less, by)


def _summed_up(data, rms_box):
    """What a range is found from: the ``sample``, ``for_zscale`` and ``noise``
    of a SmallPicture."""
    step = math.ceil(math.sqrt(max(1, data.size / MANY)))
    some = data[::step, ::step]
    some = np.sort(some[np.isfinite(some)]).astype(np.float32)
    if step > 1 and len(some):
        # (picked out first, as those above, it takes half a second for an image of 4096 x 4096 pixels: more than reading it)
        there = np.isfinite(data)
        some[0], some[-1] = data.min(where=there, initial=math.inf), data.max(where=there, initial=-math.inf)
    if len(some) > SAMPLE:
        some = some[np.linspace(0, len(some) - 1, SAMPLE).round().astype(int)]
    box = noise_box(data, rms_box)[0]
    noise = statistics(data[box[0] : box[1], box[2] : box[3]])[0]["RMS"] if box else 0.0
    return some, zscale_samples(data, FOR_ZSCALE).astype(np.float32), noise


# ------------------------------------------------- its colours, in the window


def norm_of(pictures, look, rule):
    """The norm that ``pictures`` (all of one ``kind``) are drawn with, one
    range for all of them, in the stretch of ``look``. ``rule`` is the range,
    (vmin, vmax), or a way to find it, one of ``compute_range``'s."""
    first, alone, sample = pictures[0], len(pictures) == 1, None
    ratio = _is_ratio(first.compared)
    low, high = rule if isinstance(rule, tuple) else _range_of_all(pictures, rule)
    if first.compared is not None and isinstance(rule, str):
        low, high = about_no_change(low, high, ratio, look.stretch)
    if look.stretch == "zscale" and alone:
        sample = first.for_zscale
    elif look.stretch in ("zscale", "histeq"):  # (those that are fitted to the values)
        sample = first.sample if alone else _all_in_one([picture.sample for picture in pictures])
    norm = look.stretch, *display_range(low, high), look.gamma, sample
    return stretch_norm(*norm) if first.compared is None else difference_norm(*norm, ratio)


def _all_in_one(samples):
    """The ``sample`` of many images together. The least and the greatest value
    of each stand for half as many as the others do: here only what is between
    them counts."""
    return np.concatenate([(sample[1:] + sample[:-1]) / 2 if len(sample) > 1 else sample for sample in samples])


def _range_of_all(pictures, rule):
    """One range for all of ``pictures``: that of each, by the ``rule``, is
    within it, but for a few. (Between two percentiles of all their values
    together a burst is not: it is a small part of a few of many images, and
    was as bright as the quiet Sun.)"""
    ranges = [_range(picture, rule) for picture in pictures if len(picture.sample)]
    if not ranges:
        return math.nan, math.nan
    lows, highs = np.sort(np.array(ranges), axis=0).T
    beyond = int(BEYOND * len(ranges))
    return float(lows[beyond]), float(highs[-1 - beyond])


def _range(picture, rule):
    """The range of an image, as the window finds it (PresetsMixin._range_found)."""
    sample = picture.sample
    if rule == "median_rms" and picture.noise:
        middle, reach = float(np.median(sample)), 3 * picture.noise
        return middle - reach, middle + reach
    if rule in PERCENTILES:  # (in order as they are: a tenth of the time compute_range takes)
        low, high = np.interp(np.array(PERCENTILES[rule]) / 100 * (len(sample) - 1), np.arange(len(sample)), sample)
    else:
        low, high = compute_range(sample, rule)
    return (low, high) if high > low else compute_range(sample, "minmax")


def coloured(picture, norm, cmap):
    """The colours of a picture [row from the top, column, RGBA], clear where
    there is no image."""
    import matplotlib

    _know(cmap)
    return matplotlib.colormaps[cmap](norm(np.ma.masked_invalid(picture.values)), bytes=True)
