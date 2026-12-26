"""
The images of a composite (processing/composite.py): reading them, keeping
those read last, and what is measured in one of them.

Arrays are [row, column], rows from the bottom up; positions are pixels
(x, y), whole in their middles. No Qt here.
"""

import logging
import math
import os
import threading
import weakref
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from tempfile import TemporaryDirectory
from typing import Optional

import numpy as np

from .fits_io import fits_image_path, is_casa_image
from .image_meta import file_signature, header_time, image_header, plane_frequency, utc_time
from .image_parts import write_plane
from .instruments import colormap_of, detect_instrument, is_browse_image, short_name
from .layer_geometry import Place, needs_casa, place_of
from .maps import is_kelvin, jansky_per_beam, kelvin_in_beam
from .planes import header_of, header_planes, image_planes
from .resampling import Pyramid, radii
from .rms import edge_noise
from .series_frames import CUT_SHORT, LOST, cut_short, why
from .series_pool import series_pool
from .stokes import (
    fits_stokes_axis,
    fits_stokes_labels,
    product_unit,
    read_planes,
    stokes_product,
    uses_rms,
)
from .temp_files import session_id

logger = logging.getLogger(__name__)

PERCENTILES = 1, 99.7  # the range of a picture that fills its frame, of what it has above 0
ISLAND = 0.15  # a closed contour smaller than this part of the beam is noise


@dataclass(frozen=True, eq=False)
class LayerImage:
    """An image of a composite as it was read. It does not change."""

    key: tuple  # tells it from every other, and from what its file was before it changed
    stokes: str
    pyramid: Pyramid  # its values: pyramid.rows is float32 [row, column], NaN where it is blank
    place: Place
    time: Optional[datetime] = None  # UTC, naive
    frequency: Optional[float] = None  # Hz
    unit: str = ""
    beam: Optional[tuple] = None  # its major and minor axis in arcsec, its position angle in degrees
    name: str = ""  # what took it: "AIA 171 Å"
    colormap: str = ""  # that of its instrument, "" if it has none
    browse: bool = False  # its values are those of a picture of 8 bits, not measured ones
    filtered: bool = False  # radially: its values are no longer in its unit

    @property
    def radio(self):
        """Whether it is a radio image: sources on noise, not a picture that
        fills its frame, as those of the EUV do."""
        return self.frequency is not None or self.beam is not None

    @cached_property
    def peak(self):
        """Its largest value, NaN if it is blank."""
        return float(np.fmax.reduce(self.pyramid.rows, axis=None))

    @cached_property
    def sigma(self):
        """Its noise, 0 if there is nothing to measure it in."""
        return edge_noise(self.pyramid.rows.T)

    def value_at(self, x, y):
        """Its value at the position (x, y); None outside, where it is blank,
        and of an image without measured values."""
        rows = self.pyramid.rows
        if self.browse or self.filtered:
            return None
        if not (-0.5 <= x < rows.shape[1] - 0.5 and -0.5 <= y < rows.shape[0] - 0.5):  # (nor a NaN)
            return None
        value = float(rows[math.floor(y + 0.5), math.floor(x + 0.5)])
        return value if math.isfinite(value) else None

    def kelvin(self, frequency):
        """(what makes a brightness temperature in K of its values at this
        ``frequency``, "") or (None, why that is not known, as the end of "The
        image ...")."""
        if is_kelvin(self.unit):
            return 1.0, ""
        flux = jansky_per_beam(self.unit)
        if flux is None:
            return None, f"is in {self.unit}, not in Jy/beam or K" if self.unit else "does not say what unit it is in"
        if self.beam is None:
            return None, "does not say how large its beam is"
        if not frequency:
            return None, "does not say what frequency it is at"
        return flux * kelvin_in_beam(frequency, *self.beam[:2]), ""


# ------------------------------------------------------------ what is kept


class _Kept:
    """What was read or worked out last, up to ``most`` bytes of it, and every
    image that something else holds: a composite of many large ones would else
    read them all again at each change, and have them twice."""

    def __init__(self, most):
        self._most, self._bytes = most, 0
        self._values = OrderedDict()  # key -> (value, its bytes)
        self._held = weakref.WeakValueDictionary()  # key -> an image
        self._used = set()  # the keys asked for since keep_only_used()
        self._lock = threading.Lock()

    def find(self, key):
        """The value of the ``key``, None if it is not here."""
        with self._lock:
            if key not in self._values:
                return self._held.get(key)
            self._values.move_to_end(key)
            self._used.add(key)
            return self._values[key][0]

    def keep(self, key, value):
        """Keep the ``value``, and return it."""
        size = _bytes(value)
        with self._lock:
            self._bytes += size - self._values.pop(key, (None, 0))[1]
            self._values[key] = value, size
            self._used.add(key)
            if isinstance(value, LayerImage):
                self._held[key] = value
            while self._bytes > self._most and len(self._values) > 1:
                self._drop(next(iter(self._values)))
        return value

    def keep_only_used(self):
        """Let go of what was not asked for since this was last called."""
        with self._lock:
            for key in [key for key in self._values if key not in self._used]:
                self._drop(key)
            self._used.clear()

    def _drop(self, key):
        self._bytes -= self._values.pop(key)[1]
        self._used.discard(key)

    def get(self, key, make):
        """The value of the ``key``, made by ``make()`` if it is not here."""
        value = self.find(key)
        # (two threads may both make one: they make the same)
        return self.keep(key, make()) if value is None else value

    def clear(self):
        with self._lock:
            self._values.clear()
            self._held.clear()
            self._used.clear()
            self._bytes = 0


def _bytes(value):
    if isinstance(value, LayerImage):
        return value.pyramid.rows.nbytes * 4 // 3  # (with the smaller copies of it)
    if isinstance(value, (tuple, list)):
        return 100 + sum(map(_bytes, value))
    return getattr(value, "nbytes", 100)


_images = _Kept(400_000_000)
worked_out = _Kept(250_000_000)  # what the drawing of a composite works out of them


def forget():
    """Let go of everything kept: no composite is shown any more."""
    _images.clear()
    worked_out.clear()


def keep_only_used():
    """Let go of what was not used since the last call: for a worker process
    after each of its pictures. It is one of many, and all would keep as much
    as the window's process does."""
    _images.keep_only_used()
    worked_out.keep_only_used()


# --------------------------------------------------------------------- reading


def read_images(composite, cancelled=None, here=False):
    """The images of ``composite``, of each layer and then of each picture: a
    :class:`LayerImage`, or a str that says why there is none ("" for one
    without a file).

    To be called on a thread or in a worker process. CASA may not be used on a
    thread: what needs it, CASA images and telescopes that only it knows the
    place of, is read by the processes of ``series_pool``; not with ``here``,
    where this is a worker process itself. Images read before are kept for a
    while and not read again. Returns None as soon as ``cancelled()`` says
    that nobody waits for them any more."""
    wanted = [(layer.path, layer.stokes, layer.plane, "") for layer in composite.layers]
    wanted += [(picture.path, "I", 0, picture.filter) for picture in composite.pictures]
    read, by_casa = {}, []
    for one in dict.fromkeys(wanted):
        if cancelled is not None and cancelled():
            return None
        if not one[0]:
            read[one] = ""
        elif not here and _images.find(_key(*one)) is None and _is_for_casa(one[0]):
            by_casa.append(one)
        else:
            read[one] = _read(one)
    if by_casa:
        for place, image in series_pool.run(__name__, "read_several", by_casa, cancelled=cancelled):
            if isinstance(image, LayerImage):
                _images.keep(image.key, image)
            read[by_casa[place]] = LOST if image is None else image
    return [read[one] for one in wanted] if all(one in read for one in wanted) else None


def read_several(wanted):
    """What :func:`read_images` has read in a worker process. (It keeps them:
    the worker does not.)"""
    return [_read(one, keep=False) for one in wanted]


def _read(one, keep=True):
    path = one[0]
    try:
        return _images.get(_key(*one), lambda: _read_file(*one)) if keep else _read_file(*one)
    except Exception as e:
        logger.info("%s has no place in a composite: %s", path, e)
        return CUT_SHORT if cut_short(path) else why(e)


def _key(path, stokes, plane, filter):
    return file_signature(path), stokes, plane, filter


def _is_for_casa(path):
    try:
        return is_casa_image(path) or needs_casa(image_header(path))
    except Exception:  # (why, is said when it is read)
        return False


def _read_file(path, stokes, plane, filter):
    """The :class:`LayerImage` of a file; a CASA image is read from its FITS
    export, which CASA makes. Raises what reading raises."""
    from astropy.io import fits

    with _fits_of(path, plane) as (source, number):
        with fits.open(source) as hdul:
            header = hdul[0].header
            if len(hdul[0].shape) < 2:
                raise ValueError("There is no image in the file")
            # (.data of a cube of scaled whole numbers is all of it, unpacked)
            rows, planes = _plane(header, hdul[0].section, stokes, number), header_planes(header)
            beam = _beam(hdul, planes.channel(number))
        # (in a cube of times the Sun moves on, against the stars)
        header = header_of(header, planes, number)
        place = place_of(header, path=source)
    if filter:
        from .radial_filter import apply

        rows = apply(rows.T, filter, place.sun_centre()).T
    instrument = detect_instrument(header, path)
    return LayerImage(
        key=_key(path, stokes, plane, filter),
        stokes=stokes,
        pyramid=Pyramid(rows),
        place=place,
        time=utc_time(header_time(header)),
        frequency=planes[number].frequency or plane_frequency(header),
        unit=product_unit(stokes, header.get("BUNIT")),
        beam=beam,
        name=short_name(header, path),
        colormap=colormap_of(*instrument) if instrument else "",
        browse=is_browse_image(header),
        filtered=bool(filter),
    )


@contextmanager
def _fits_of(path, plane):
    """(the FITS file to read for an image, the number of the ``plane`` in it):
    of a cube of CASA's a copy of that plane alone, as it may have thousands."""
    if not is_casa_image(path) or len(image_planes(path)) < 2:
        yield fits_image_path(path), plane
        return
    # (named as the window's copies are, for what a killed process leaves behind)
    with TemporaryDirectory(prefix=f"solarviewer_unpacked_temp_{session_id()}_") as folder:
        copy = os.path.join(folder, "plane.fits")
        write_plane(path, copy, plane)
        yield copy, 0


def _plane(header, data, stokes, plane):
    """The ``stokes`` product of one plane of a FITS image, [row, column]."""
    if uses_rms(stokes):
        raise ValueError(f"{stokes} is a ratio or an angle, which a composite cannot show")
    labels, stokes_axis = fits_stokes_labels(header), fits_stokes_axis(header)
    count, at, rest = len(data.shape), {}, plane
    for axis in range(3, count + 1):
        if axis != stokes_axis:
            rest, at[axis] = divmod(rest, data.shape[count - axis])
    if rest:
        raise ValueError(f"The image has no plane {plane + 1}")

    def read_plane(index):
        place = {**at, stokes_axis: index}
        with np.errstate(over="ignore"):
            # (numpy has the axes of the file the other way round)
            rows = np.array(data[tuple(place[axis] for axis in range(count, 2, -1))], dtype=np.float32)
        rows[np.isinf(rows)] = np.nan  # (no brightness: one pixel of it would be the peak)
        return rows

    return stokes_product(stokes, read_planes(labels, stokes, read_plane), 0, None)


def _beam(hdul, channel):
    """The LayerImage.beam of a FITS image. One with a beam for each
    ``channel``, as tclean makes them, has a table of them."""
    from astropy import units as u

    header, wanted = hdul[0].header, (("BMAJ", u.arcsec), ("BMIN", u.arcsec), ("BPA", u.deg))
    try:
        if "BMAJ" not in header and "BEAMS" in hdul:
            beams = hdul["BEAMS"]
            row = beams.data[beams.data["CHAN"] == channel][0]
            beam = [float(row[key]) * u.Unit(beams.columns[key].unit).to(unit) for key, unit in wanted]
        else:
            beam = [float(header.get(key, 0)) * u.deg.to(unit) for key, unit in wanted]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    major, minor, angle = beam
    return (major, minor, angle) if 0 < major < math.inf and 0 < minor < math.inf and math.isfinite(angle) else None


# ------------------------------------------------------- measured in an image


def span(image, ring=(None, None)):
    """(low, high, the median of the disk) of a picture that fills its frame:
    its range by PERCENTILES of what it has above 0 within the ``ring`` (from
    and to in solar radii). A filtered one has values below 0 as well; the range
    of one that is as much below 0 as above, a magnetogram, is even about 0.
    None if there is nothing in it."""
    return worked_out.get(("span", image.key, ring), lambda: _span(image, ring)) or None


def _span(image, ring):
    values, side = image.pyramid.smaller(512)
    rows, columns = values.shape
    used, away = np.isfinite(values), 0.0
    if image.place.shows_the_sun:
        away = radii(image.place, (-0.5, columns * side - 0.5, -0.5, rows * side - 0.5), (columns, rows))
        used &= (away > (ring[0] or -1)) & (away < (ring[1] or math.inf))
    inside, disk = values[used], values[used & (away < 0.95)]
    if not image.filtered and np.count_nonzero(inside < 0) > 0.25 * inside.size:
        high = float(np.percentile(np.abs(inside), PERCENTILES[1]))
        low = -high
    else:
        inside = inside if image.filtered else inside[inside > 0]
        if not inside.size:
            return ()
        low, high = (float(value) for value in np.percentile(inside, PERCENTILES))
    return low, high, float(np.median(disk)) if disk.size else math.nan


def most_polarized(i, v, clear):
    """The largest |V/I| of Stokes ``i`` and ``v`` of an image, where I is above
    a tenth of its peak and V above ``clear`` times its noise; 0 if it is
    nowhere."""

    def measure():
        light, part = i.pyramid.rows, np.abs(v.pyramid.rows)
        with np.errstate(invalid="ignore"):
            seen = (light > 0.1 * i.peak) & (part > clear * v.sigma)
        return float((part[seen] / light[seen]).max()) if seen.any() else 0.0

    return worked_out.get(("polarized", i.key, v.key, clear), measure)


def contour(image, level):
    """The contour of an image at ``level``: arrays [n, 2] of its pixels
    (x, y). Closed ones too small for its beam are noise and left out."""
    return worked_out.get(("contour", image.key, level), lambda: _contour(image, level))


def _contour(image, level):
    from contourpy import contour_generator

    # (a very large image is traced on 2048 pixels, as the viewer's own contours)
    rows, side = image.pyramid.smaller(2048)
    box = _bounds(rows >= level if level > 0 else rows <= level)
    if box is None:
        return []
    # (of the part of the image it lies in only)
    left, bottom = max(0, box[0] - 1), max(0, box[2] - 1)
    part = rows[bottom : box[3] + 2, left : box[1] + 2]
    if min(part.shape) < 2:
        return []
    least = 0.0
    if image.beam is not None:
        pixel = abs(np.linalg.det(image.place.wcs.pixel_scale_matrix)) * 3600**2 * side**2  # (arcsec squared)
        least = ISLAND * math.pi / 4 * image.beam[0] * image.beam[1] / pixel
    found = []
    for path in contour_generator(z=part, name="serial").lines(level):
        x, y = path.T
        if abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) / 2 >= least:
            found.append((path + (left + 0.5, bottom + 0.5)) * side - 0.5)
    return found


def bright_part(image, share, main, clear):
    """The corners, pixels (x, y), of the box that holds the sources of an image
    down to this ``share`` of its peak, or to ``clear`` times its noise: the
    strongest, and those that reach ``main`` of the peak and are as clear.
    (At low frequencies the weaker ones far out are noise and sidelobes.)"""
    from scipy.ndimage import label

    rows, side = image.pyramid.smaller(1024)
    peak, noise = float(np.fmax.reduce(rows, axis=None)), clear * image.sigma
    parts, _count = label(rows >= min(max(share * peak, noise), main * peak), np.ones((3, 3)))
    sources = np.unique(parts[rows >= min(max(main * peak, noise), peak)])
    left, right, bottom, top = _bounds(np.isin(parts, sources))
    x, y = np.array([left, left, right, right]), np.array([bottom, top, bottom, top])
    return (x + 0.5) * side - 0.5, (y + 0.5) * side - 0.5


def _bounds(mask):
    """(first column, last column, first row, last row) with any of the ``mask``, or None."""
    rows, columns = np.flatnonzero(mask.any(axis=1)), np.flatnonzero(mask.any(axis=0))
    return (columns[0], columns[-1], rows[0], rows[-1]) if rows.size else None
