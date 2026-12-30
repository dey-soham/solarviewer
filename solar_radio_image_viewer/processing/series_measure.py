"""
What a worker process measures of the images of a series.

``series.measure_series`` and its siblings send lists of paths here, through
``series_pool``, and get one small result back for each: the pixels stay here.
An image is read once, as the viewer reads it (``image_data.read_image``),
whatever is measured of it.
"""

import logging
import math
from functools import cached_property
from typing import NamedTuple, Optional

import numpy as np

from .fits_io import is_casa_image
from .image_data import default_rms_box, downsample_factor, read_image, read_new_image
from .image_meta import (
    axis_degrees,
    casa_info,
    coordsys_from_record,
    file_signature,
    image_header,
    world_degrees,
)
from .layer_geometry import seen_from, two_places
from .line_cut import Line, values_at
from .maps import beam_shape, flux_density, kelvin_by, kelvin_in_beam, unit_kind
from .planes import image_planes
from .regions import put_on_pixels, region_pixels, statistics
from .rms import calm_noise, least_noise, noise_box
from .series import BEHIND, BEYOND, QUANTITIES, SOURCE_QUANTITIES, UNPLACED, Row
from .series_frames import CUT_SHORT, Frame, cut_short, read_frame, turned_between, why
from .sky_view import OFF, moved_boxes, snap
from .source_fit import (
    LEAST_PEAK,
    NoFit,
    centroid,
    deconvolved,
    ellipse_spread,
    fit_gaussian,
    goes_beyond,
    stands_out,
)
from .stokes import product_unit
from .temp_files import copies_for_now

logger = logging.getLogger(__name__)

# What is positive wherever there is anything: a negative source is none
POSITIVE = ("I", "RR", "LL", "XX", "YY", "L", "Lfrac")
# An image that points further from the Sun than this (degrees) is not of it
NEAR_THE_SUN = 10


def read_headers(paths):
    """For series.read_frames: (file_signature, Frame) of each of ``paths``."""
    return [(file_signature(path), read_frame(path)) for path in paths]


# ---------------------------------------------------------------------------
# Where the Sun is
# ---------------------------------------------------------------------------


class _NoPlace(Exception):
    """Why it is not known where the Sun is in an image."""


class SunPlace(NamedTuple):
    """Where the Sun's centre is in an image, and how its pixels lie on the
    sky there."""

    x: float  # in pixels of the image as it is read
    y: float
    # Arcsec to the east and to the north for one pixel, along x and along y:
    # [[east_x, east_y], [north_x, north_y]]. In Solar X/Y east is where X
    # falls, and north is the Sun's.
    sky: np.ndarray
    solar: bool  # an image in Solar X/Y
    north: float  # position angle of the Sun's north pole (degrees), 0 in Solar X/Y
    header: dict = {}  # of the image, {} without one: it says who took it
    frame: Optional[Frame] = None  # what else it says, of the image regions are drawn on

    @property
    def axes(self):
        """Arcsec to the Sun's west and to its north for one pixel, along x and
        along y: [[west_x, west_y], [north_x, north_y]]."""
        north = math.radians(self.north)
        return np.array([[-math.cos(north), math.sin(north)], [math.sin(north), math.cos(north)]]) @ self.sky


def _is_solar(axis):
    """Whether the axis of the name ``axis`` is one of Solar X/Y."""
    return str(axis).upper().startswith("HPLN") or "SOLAR" in str(axis).upper()


class _Sky:
    """The coordinates of the pixels of an image, from its coordsys
    ``record`` and FITS ``header``."""

    def __init__(self, record, header):
        self.record, self.csys = record, coordsys_from_record(record)
        # (CASA names the axes of a FITS image in HPLN and HPLT Right
        # Ascension and Declination)
        self.solar = _is_solar(header.get("CTYPE1") or self.csys.names()[0])

    def pixel(self, lon, lat):
        """The pixel (x, y) at the longitude and latitude in degrees."""
        world = list(self.csys.referencevalue()["numeric"])
        world[:2] = (v / unit for v, unit in zip((lon, lat), axis_degrees(self.csys)))
        return tuple(float(v) for v in self.csys.topixel(world)["numeric"][:2])

    def degrees(self, x, y):
        """The longitude and latitude in degrees of the pixel (x, y)."""
        return world_degrees(self.csys, x, y)

    def matrix(self, x, y):
        """SunPlace.sky at the pixel (x, y)."""
        columns = []
        for dx, dy in ((0.5, 0), (0, 0.5)):
            (lon1, lat1), (lon2, lat2) = self.degrees(x - dx, y - dy), self.degrees(x + dx, y + dy)
            along = ((lon2 - lon1 + 180) % 360 - 180) * math.cos(math.radians((lat1 + lat2) / 2))
            columns.append((-along if self.solar else along, lat2 - lat1))
        return np.array(columns).T * 3600

    @cached_property
    def at_reference(self):
        """SunPlace.sky at the reference pixel: the size and the directions of
        the pixels as the header gives them."""
        return self.matrix(*(float(v) for v in self.csys.referencepixel()["numeric"][:2]))


def _sun_place(sky, sun, frame, who, header):
    """The SunPlace of an image: with the coordinates ``sky`` (None for none),
    the Sun at ``sun`` (a SunSeen, or None), and by its ``header`` the Frame
    ``frame``. Raises _NoPlace, whose text names the image as ``who``."""
    if sky is None:
        raise _NoPlace(f"{who} has no coordinates")
    if sky.solar:
        lon = lat = north = 0.0
    elif frame.time is None:
        raise _NoPlace(f"{who} has no time")
    elif sun is None:
        raise _NoPlace(f"it is not known where the Sun was when {who} was taken")
    else:
        lon, lat, north = sun[:3]
        lon1, lat1 = (math.radians(v) for v in sky.degrees(*sky.csys.referencepixel()["numeric"][:2]))
        lon2, lat2 = math.radians(lon), math.radians(lat)
        near = math.sin(lat1) * math.sin(lat2) + math.cos(lat1) * math.cos(lat2) * math.cos(lon1 - lon2)
        if near < math.cos(math.radians(NEAR_THE_SUN)):
            raise _NoPlace(f"{who} is not of the Sun")
    try:
        x, y = sky.pixel(lon, lat)
        place = SunPlace(x, y, sky.matrix(x, y), sky.solar, north, header)
    except Exception as e:
        logger.info("No place of the Sun in %s: %s", frame.path, e)
        raise _NoPlace(f"the Sun cannot be placed in {who}") from e
    if not np.isfinite([x, y, *place.sky.flat]).all() or abs(np.linalg.det(place.sky)) < 1e-12:
        raise _NoPlace(f"the Sun cannot be placed in {who}")
    return place


class _Move:
    """Takes the pixels of the image a region was drawn on to those of the
    same places on the Sun in another: ``start`` and ``end`` are the SunPlace
    of the two. As the viewer does with what is marked (sky_view.marks_map):
    those of the same Solar X and Y, or of the same place on its surface in an
    image that was taken at another place in space, or in the one with this
    ``frame`` turned on with it (series_frames.turned_between)."""

    def __init__(self, start, end, frame=None):
        self.start, self.end = np.array(start[:2]), np.array(end[:2])
        self.axes = start.axes, end.axes
        if frame is not None:
            before, after = map(np.linalg.solve, self.axes, turned_between(start.frame, frame))
            self.start, self.end = self.start - before, self.end + after
        self.matrix = np.linalg.solve(end.axes, start.axes)
        self.observers = two_places(start.header, end.header)

    def points(self, points):
        """``points``, an array [..., (x, y)], in the other image; NaN for what
        is behind the Sun there."""
        steps = np.asarray(points, dtype=float) - self.start
        if self.observers is None:
            return self.end + steps @ self.matrix.T
        here, there = self.observers
        solar = np.tan(np.radians(steps @ self.axes[0].T / 3600))
        towards = np.concatenate([np.ones((*solar.shape[:-1], 1)), solar], axis=-1)
        seen = seen_from(there, here, towards / np.linalg.norm(towards, axis=-1, keepdims=True))
        solar = 3600 * np.degrees(np.arctan(seen[..., 1:] / seen[..., :1]))
        return self.end + solar @ np.linalg.inv(self.axes[1]).T

    def region(self, region):
        """The RegionSpec ``region`` in the other image, on its pixels as the
        viewer puts it there (regions.put_on_pixels); None behind the Sun."""
        x1, y1, x2, y2 = region.corners
        here = (x1 + x2) / 2, (y1 + y2) / 2, abs(x2 - x1), abs(y2 - y1), region.angle
        drawn, exact = region.carried or (here, here)
        (there,) = moved_boxes(lambda xs, ys: self.points(np.stack([xs, ys], axis=-1)).T, [exact])
        if there is None:
            return None
        x, y, width, height, angle = put_on_pixels(region.shape, drawn, there)
        corners = tuple(snap(v) for v in (x - width / 2, y - height / 2, x + width / 2, y + height / 2))
        return region._replace(corners=corners, angle=angle, carried=())


# ---------------------------------------------------------------------------
# One image
# ---------------------------------------------------------------------------


class _Head(NamedTuple):
    """What is read of an image before its pixels."""

    path: str
    signature: Optional[tuple]  # file_signature of what was read
    frame: Frame
    sun: Optional[tuple]  # SunSeen, where it was asked for and is known
    turns: bool = False  # what is measured turns on with the Sun to it


def _header(path):
    return {} if is_casa_image(path) else image_header(path)


def _heads(items, suns):
    """The _Head of each of ``items``: (path, what an earlier run found of its
    Sun: (signature, SunSeen or None), or None, and if it ``turns``). With
    ``suns`` the Sun is worked out for all the others at once."""
    heads, unseen = [], []
    for at, (path, known, *turns) in enumerate(items):
        signature, frame = file_signature(path), read_frame(path)
        seen = known is not None and known[0] == signature
        heads.append(_Head(path, signature, frame, known[1] if seen else None, *turns))
        if suns and not seen and frame.time is not None:
            try:
                header = _header(path)
                record = None if header else casa_info(path).csys_record
            except Exception as e:  # (it went since: its own row says so)
                logger.info("The header of %s could not be read again: %s", path, e)
                continue
            if not _is_solar(header.get("CTYPE1")):  # (there it is at 0, 0)
                unseen.append((at, (path, header, record, frame.time)))
    if unseen:
        from ..coordinates.sun_seen import suns_seen

        with copies_for_now():  # (CASA looks for a telescope the header does not place)
            suns = suns_seen([image for _at, image in unseen])
        for (at, _image), sun in zip(unseen, suns):
            heads[at] = heads[at]._replace(sun=sun)
    return heads


def _sun_radius(head, sky):
    """How large the Sun looked to whoever took the image of ``head``, which
    has the coordinates ``sky``: its radius in arcsec, or None."""
    if head.sun is not None:
        return 3600 * head.sun.radius
    if sky is None or not sky.solar:
        return None
    from astropy.time import Time

    from ..coordinates.sun_globe import sun_radius

    try:
        return 3600 * sun_radius(_header(head.path), Time(head.frame.time) if head.frame.time else None)
    except Exception as e:
        logger.info("How large the Sun was in %s is not known: %s", head.path, e)
        return None


def _of_plane(head, planes, plane):
    """The _Head of the plane of this number of a cube with these ``planes``:
    ``head``, which is of its file, with the plane's own frequency and time,
    and the Sun at that time."""
    if not plane:
        return head
    shown, frame, sun = planes[plane], head.frame, head.sun
    own = frame._replace(frequency=shown.frequency or frame.frequency, time=shown.time or frame.time)
    if sun is not None and own.time != frame.time:
        from ..coordinates.sun_seen import sun_seen

        header = _header(head.path)
        sun = sun_seen(head.path, header, None if header else casa_info(head.path).csys_record, own.time)
    return head._replace(frame=own, sun=sun)


class _Image:
    """An image as the viewer shows it, and what turns its numbers into others."""

    def __init__(self, head, settings):
        self.notes = []
        # The box of a new image depends on its size as it is read
        factor = downsample_factor(head.frame.shape, settings.target_size)
        box = settings.rms_box or default_rms_box([-(-n // factor) for n in head.frame.shape])
        with copies_for_now():
            read = (read_image if settings.rms_box else read_new_image)(
                head.path,
                settings.stokes,
                settings.threshold,
                tuple(int(v) for v in box),
                settings.target_size,
                sun_radius=settings.sun_radius,
                plane=settings.plane,
                of_planes=settings.of_planes,
            )
            self.head = _of_plane(head, read.planes, read.plane)
        self.frame = self.head.frame
        self.first_frequency = head.frame.frequency  # of a cube: that of its file
        self.pix = read.pix
        # Every ``step``th pixel was read (one CASA cannot open is read whole)
        self.step = 1 if self.pix.shape == tuple(self.frame.shape) else factor
        self.rms_box = settings.rms_box or default_rms_box(self.pix.shape)
        self.stokes = read.stokes
        self.unit = product_unit(read.stokes, self.frame.unit)
        self._read = read._replace(pix=None)

    @cached_property
    def sky(self):
        """Its coordinates, None for an image without."""
        if self._read.csys_record is None:
            return None
        try:
            return _Sky(self._read.csys_record, self._read.header or {})
        except Exception as e:
            logger.info("No coordinates of %s: %s", self.head.path, e)
            return None

    @cached_property
    def sun(self):
        """Its SunPlace. Raises _NoPlace."""
        return _sun_place(self.sky, self.head.sun, self.frame, "this image", self._read.header or {})

    @cached_property
    def pixel_area(self):
        """Square arcsec, None without coordinates."""
        area = 0.0 if self.sky is None else abs(np.linalg.det(self.sky.at_reference))
        return area if np.isfinite(area) and area > 0 else None

    @cached_property
    def beam(self):
        """The major and minor axis (FWHM, arcsec) and position angle
        (degrees) of its beam, None without one."""
        return beam_shape(self._read.psf)

    @cached_property
    def kelvin_per_jansky(self):
        """The brightness temperature (K) of 1 Jy/beam, None where it is not
        known: of a cube one for all its planes, by the first channel and its
        beam, as the viewer converts it (processing/maps.py)."""
        beam = beam_shape(self._read.info.beam) if self._read.info is not None else self.beam
        if beam is None or not self.first_frequency:
            return None
        return kelvin_in_beam(self.first_frequency, beam[0], beam[1])

    @cached_property
    def kelvin(self):
        """The brightness temperature (K) of 1 of its unit, None where it is
        not known."""
        kind, scale = unit_kind(self.unit)
        if kind == "beam":
            return self.kelvin_per_jansky and scale * self.kelvin_per_jansky
        return scale if kind == "K" else None

    @cached_property
    def noise(self):
        """The RMS in the noise box, or where the viewer measures it when that
        is blank; NaN when it cannot be measured."""
        box, note = noise_box(self.pix, self.rms_box)
        if note:
            self.notes.append(f"Noise: {note}")
        return math.nan if box is None else statistics(self.pix[box[0] : box[1], box[2] : box[3]])[0]["RMS"]

    @property
    def least_noise(self):
        """How much its values are apart where there is nothing to see. (Of an
        image of light those in the noise box are the quiet Sun's, as they are
        where that fills the field of a radio image: that is no noise. See
        differences.pixels_compared.)"""
        return calm_noise(self.pix) if self.frame.of_light else least_noise(self.pix, self.rms_box)

    @cached_property
    def beam_spread(self):
        """The covariance of the beam in pixels, None without one."""
        if self.beam is None or self.pixel_area is None:
            return None
        to_pixels = np.linalg.inv(self.sky.at_reference[::-1])  # (from north and east)
        return to_pixels @ ellipse_spread(*self.beam) @ to_pixels.T

    @cached_property
    def sun_radius(self):
        """The Sun's apparent radius in arcsec, None where it is not known."""
        return _sun_radius(self.head, self.sky)

    def solar_xy(self, x, y):
        """Solar X and Y in arcsec of the pixel (x, y), and the matrix that
        takes a step in pixels there to one in Solar X/Y. Raises _NoPlace."""
        north = math.radians(self.sun.north)
        lon, lat = self.sky.degrees(x, y)
        if self.sun.solar:
            place = tuple(((v + 180) % 360 - 180) * 3600 for v in (lon, lat))
        else:
            from ..coordinates.sun_seen import solar_xy

            place = solar_xy(self.head.sun, lon, lat)
        to_east, to_north = self.sky.matrix(x, y)
        steps = np.array([
            to_north * math.sin(north) - to_east * math.cos(north),
            to_east * math.sin(north) + to_north * math.cos(north),
        ])
        return place, steps

    def region(self, region):
        """What the RegionSpec ``region`` holds (None: the whole image)."""
        if region is None:
            return Measured(self, self.pix, (0, 0), None)
        found = region_pixels(region.shape, region.corners, region.angle, self.pix.shape)
        if found is None:
            return Measured(self, self.pix[:0], (0, 0), None)
        (x1, x2, y1, y2), held = found
        return Measured(self, self.pix[x1:x2, y1:y2], (x1, y1), held)

    def cut_off(self, region, held):
        """How many of the pixels of ``region`` are off the image, which has
        the Measured ``held``."""
        size, pixels = np.array(self.pix.shape), held.block.shape
        if held.held is None and region is None:
            return 0
        if pixels[0] and held.corner[0] > 0 and held.corner[1] > 0 and (held.corner + np.array(pixels) < size).all():
            return 0  # (it does not touch the edge)
        # The same region on an image that has room for it
        reach = int(np.abs(region.corners).max()) + int(size.max())
        corners = [v + reach for v in region.corners]
        whole = region_pixels(region.shape, corners, region.angle, (3 * reach, 3 * reach))
        return (0 if whole is None else int(whole[1].sum())) - held.values.size


class Measured:
    """The pixels a region holds of an image: what the functions of
    ``series.QUANTITIES`` are given. NaN and None are what is not known."""

    def __init__(self, image, block, corner, held):
        self.image = image
        self.block = block  # the part of the image it is in, [x, y]
        self.corner = corner  # the pixel (x, y) that begins at
        self.held = held  # which of its pixels are held; None: all
        self.values = block.ravel(order="K") if held is None else block[held]  # (in no order)

    @cached_property
    def statistics(self):
        """{name: value}, as processing/regions.py names them."""
        return statistics(self.values)[0]

    @cached_property
    def maximum(self):
        """The Max of the statistics: without the rest of them, which take
        longer than any other part of a curve of the peak, if all is known."""
        peak = self.values.max() if self.values.size else math.nan
        return peak if math.isfinite(peak) else self.statistics["Max"]

    @cached_property
    def median(self):
        known = self.values[np.isfinite(self.values)]
        return float(np.median(known.astype(np.float64, copy=False))) if known.size else math.nan

    @cached_property
    def flux(self):
        """The flux density in Jy."""
        image = self.image
        kelvin = kelvin_by(image.head.path) if unit_kind(image.unit)[0] == "K" else None
        return flux_density(
            self.statistics["Sum"], image.unit, image.pixel_area, image.beam, image.frame.frequency, image.step**2, kelvin
        )

    @cached_property
    def brightness(self):
        """The brightness temperature in K of the maximum."""
        return self.image.kelvin and float(self.maximum) * self.image.kelvin

    @property
    def noise(self):
        return self.image.noise

    @property
    def snr(self):
        """The maximum over the noise: None where there is none (a uniform
        image), or it is lost in the rounding of the values."""
        noise, peak = self.image.noise, self.statistics["Max"]
        return peak / noise if noise > 1e-12 * max(abs(peak), abs(self.statistics["Min"])) else None

    @cached_property
    def known(self):
        """Which pixels of ``block`` are held and not blank."""
        return np.isfinite(self.block) if self.held is None else self.held & np.isfinite(self.block)

    @cached_property
    def peak_at(self):
        """The pixel (x, y) of the maximum, the first of several; (None, None)
        when all is blank."""
        if not self.known.any():
            return None, None
        x, y = np.unravel_index(np.argmax(np.where(self.known, self.block, -np.inf)), self.block.shape)
        return int(x) + self.corner[0], int(y) + self.corner[1]


# ---------------------------------------------------------------------------
# What series.py asks for
# ---------------------------------------------------------------------------


def find_suns(parts):
    """(signature, SunSeen or None) of each path of the lists ``parts``: many at
    once take little longer than one."""
    return [[(head.signature, head.sun) for head in _heads([(path, None) for path in part], True)] for part in parts]


def look_at(items, settings):
    """For the image the regions were drawn on, no pixel of which is read:
    where the Sun is in it (a SunPlace, or why it is not known), its arcsec
    per pixel along x and along y (None without coordinates), and the Sun's
    radius in arcsec (None where it is not known)."""
    who = "the image it was drawn on"
    found = []
    for head in _heads(items, True):
        place, scales, sky, header = None, None, None, {}
        if head.frame.error:
            place = f"{who} could not be read"
        else:
            factor = downsample_factor(head.frame.shape, settings.target_size)
            try:
                with copies_for_now():
                    record = casa_info(head.path).csys_record
                    planes = image_planes(head.path)
                    if settings.of_planes in (None, len(planes)) and settings.plane < len(planes):
                        head = _of_plane(head, planes, settings.plane)
                header = _header(head.path)
                sky = _Sky(record, header)
                # (every ``factor``th pixel is read, from the first)
                scales = tuple(float(v) * factor for v in np.hypot(*sky.at_reference))
            except Exception as e:
                logger.info("No coordinates of %s: %s", head.path, e)
                sky = None
            try:
                # (the workers get it: its comments are of no use there)
                said = {key: value for key, value in header.items() if isinstance(value, (str, int, float))}
                place = _sun_place(sky, head.sun, head.frame, who, said)
                place = place._replace(x=place.x / factor, y=place.y / factor, sky=place.sky * factor, frame=head.frame)
            except _NoPlace as e:
                place = str(e)
        found.append((place, scales, _sun_radius(head, sky)))
    return found


def measure_images(items, settings, start, suns, job, arguments):
    """The :class:`series.Row` of each of ``items`` (see _heads) and its
    signature. ``start``: where the Sun is in the image the regions were
    drawn on (a SunPlace), why that is not known (text), or None if they are
    not to move. ``job`` ("regions", "line" or "source") is what is measured,
    with its ``arguments``."""
    found = []
    for head in _heads(items, suns):
        row = _row(head, settings, start, suns, _JOBS[job], arguments)
        if file_signature(head.path) != head.signature:  # it was written meanwhile
            (head,) = _heads([(head.path, None, head.turns)], suns)
            row = _row(head, settings, start, suns, _JOBS[job], arguments)
            if file_signature(head.path) != head.signature:
                row = Row(head.frame, None, error="The file is being written")
        found.append((row, head.signature))
    return found


def _row(head, settings, start, suns, measure, arguments):
    """The Row of one image; what goes wrong is its ``error``."""
    if head.frame.error:
        return Row(head.frame, None, error=head.frame.error)
    try:
        image = _Image(head, settings)
        move = sun = None
        if start is not None:
            try:
                if isinstance(start, str):
                    raise _NoPlace(start)
                move = _Move(start, image.sun, image.frame if head.turns else None)
            except _NoPlace as e:
                image.notes.append(f"Not moved with the Sun: {e}")
        values, placed = measure(image, move, *arguments)
        if suns:
            try:
                sun = image.sun[:2]
            except _NoPlace:
                pass
        notes = " · ".join(image.notes)  # (before the noise of a cut: where that is from is nothing to say of its values)
        noise = _number(image.least_noise) if measure is _cut else None
        return Row(image.frame, values, image.unit, placed, sun, image.kelvin, notes, noise=noise)
    except Exception as e:
        logger.info("%s was not measured: %s", head.path, e)
        return Row(head.frame, None, error=CUT_SHORT if cut_short(head.path) else why(e))


def _number(value):
    """``value`` as a float, None for what is not known."""
    return float(value) if value is not None and math.isfinite(value) else None


def _placed(image, move, region, name):
    """The RegionSpec ``region`` as it lies in ``image``, and what it holds;
    a note says, by its ``name``, when it is off the image, or behind the Sun
    (None: it lies nowhere)."""
    if region is not None and move is not None:
        region = move.region(region)
        if region is None:
            image.notes.append(f"{name} is {BEHIND}")
            return None, Measured(image, image.pix[:0], (0, 0), None)
    held = image.region(region)
    if image.cut_off(region, held):
        image.notes.append(f"{name} is {'partly ' if held.values.size else ''}off the image")
    return region, held


def _measure_regions(image, move, regions, quantities):
    """series.measure_series: a dict {quantity: value} for each region."""
    values, placed = [], []
    for number, region in enumerate(regions, 1):
        name = "The region" if len(regions) == 1 else getattr(region, "name", "") or f"Region {number}"
        region, held = _placed(image, move, region, name)
        values.append({name: _number(QUANTITIES[name].function(held)) for name in quantities})
        placed.append(region)
    return tuple(values), tuple(placed)


def _cut(image, move, corners, width):
    """series.cut_series: the values along the line through ``corners``."""
    points = np.stack(Line(corners).across(width), axis=-1)
    if move is not None:
        points, corners = move.points(points), move.points(corners)
        points = np.where(np.isfinite(points), points, OFF)  # (behind the Sun there is no value either)
        if not np.isfinite(corners).all():
            image.notes.append(f"The line is {'' if np.isnan(corners).all() else 'partly '}{BEHIND}")
    values = values_at(image.pix, points[..., 0], points[..., 1])
    known = np.isfinite(values)
    count = known.sum(axis=1)
    total = np.where(known, values, 0).sum(axis=1, dtype=np.float64)
    along = np.divide(total, count, out=np.full(len(count), np.nan), where=count > 0)
    return along.astype(np.float32), tuple((float(x), float(y)) for x, y in corners)


def _source(image, move, region):
    """series.track_series: SOURCE_QUANTITIES of the source in ``region``."""
    region, held = _placed(image, move, region, "The region")
    found = dict.fromkeys(SOURCE_QUANTITIES)
    sign = 1
    if image.stokes not in POSITIVE and held.values.size and -held.statistics["Min"] > held.statistics["Max"]:
        sign, held = -1, Measured(image, -held.block, held.corner, held.held)

    def take(names, values, errors=None):
        for of, value, error in zip(names, values, errors or [None] * len(names)):
            found[of] = value
            if error is not None:
                found[f"{of}_error"] = error

    def place(name, x, y, errors_along=lambda matrix: None):
        """Note where something is, and with ``errors_along`` (place_errors
        of a Centroid or a Gaussian) how well that is known."""
        take((f"{name}_x", f"{name}_y"), (x, y), errors_along(np.identity(2)))
        try:
            solar, steps = image.solar_xy(x, y)
        except _NoPlace:
            return
        take((f"{name}_solar_x", f"{name}_solar_y"), solar, errors_along(steps))
        far = math.hypot(*solar)
        if name == "peak" or not far > 0:
            return
        # Away from the Sun's centre, and round it
        (along, up), errors = solar, errors_along(np.array([solar, (-solar[1], solar[0])]) / far @ steps)
        if errors is not None:
            errors = errors[0], min(math.degrees(errors[1] / far), 180.0)
        take((f"{name}_distance", f"{name}_position_angle"), (far, math.degrees(math.atan2(-along, up)) % 360), errors)

    (left, low), (x, y) = held.corner, held.peak_at
    if x is None or not held.maximum > 0:
        image.notes.append("There is no source")
    else:
        peak = float(held.maximum)
        found["peak"], found["sun_radius"] = sign * peak, image.sun_radius
        place("peak", x, y)
        pixels = held.block, held.known, (x - left, y - low), image.beam_spread, image.noise
        if not stands_out(held.values, image.noise):
            image.notes.append(f"There is no source: the peak is less than {LEAST_PEAK:g} times the noise")
        else:
            if region is not None and goes_beyond(image.pix, held.corner, held.known, (x - left, y - low), sign):
                image.notes.append(BEYOND)
            middle = centroid(*pixels)
            place("centroid", middle.x + left, middle.y + low, middle.place_errors)
            try:
                fit = fit_gaussian(*pixels)
            except NoFit as e:
                image.notes.append(f"No Gaussian was fitted: {e}")
            else:
                fit = fit._replace(x=fit.x + left, y=fit.y + low)
                found["fit_peak"], found["fit_ground"] = sign * fit.peak, sign * fit.ground
                found["fit_peak_error"] = math.sqrt(fit.covariance[0, 0])
                place("fit", fit.x, fit.y, fit.place_errors)
                take(("major_px", "minor_px", "angle_px"), fit.axes(np.identity(2))[0])
                if image.pixel_area is not None:
                    size = fit.axes(image.sky.matrix(fit.x, fit.y)[::-1])  # from north to east
                    take(("major", "minor", "angle"), *size)
                    if image.beam is not None:
                        take(("own_major", "own_minor", "own_angle"), *deconvolved(*size, image.beam))
            sun = image.head.sun  # (None in Solar X/Y, where it is at 0, 0)
            if sun is not None and not sun.placed and found["centroid_solar_x"] is not None:
                image.notes.append(UNPLACED)
    return ({name: _number(value) for name, value in found.items()},), (region,)


_JOBS = {"regions": _measure_regions, "line": _cut, "source": _source}
