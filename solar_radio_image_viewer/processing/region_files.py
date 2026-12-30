"""
Region files: the regions of an image as CASA (.crtf) and SAOImage DS9 (.reg)
write them.

:func:`region_text` is such a file of RegionSpecs, in the pixels of the image,
in RA/Dec or in Solar X/Y. :func:`read_regions` puts what a file has, in
whatever coordinates, on an :class:`Image`, and counts what it cannot take:
SolarViewer's regions are rectangles and ellipses, turned ones too.

What a line means to the two programs. Of CASA this was tried with casatools;
DS9's is as its reference manual has it:

- Both take the pixels whose middle is in an outline or on it, as SolarViewer
  does (regions.py). CASA counts pixels from 0, DS9 from 1.
- An angle on the sky starts at the west and goes to the north: in an image
  with north up and east left, as in its pixels, from x to y. DS9 has angles
  and sizes from the image as a whole, CASA those of a box from the sky at its
  middle; and the sides of that are not quite straight in the pixels.
- CASA's ellipse has the angle from the image's y axis, wherever north is, and
  its sizes in pixels as large as the reference pixel. (Written here it is one
  only where north is up, and so it is read again from the north, in an image
  that is turned or in Solar X/Y, too.) Its box between two corners on the sky
  has sides along right ascension and declination.
- A polygon is the same to every program. So a rectangle on the sky is one in
  CASA's file, and in both what the pixels, not square or mirrored, would make
  another shape of. One that is a rectangle or an ellipse is read as that.
- DS9 has no name for Solar X/Y: they are "wcs", the coordinates of an image
  that has them, and a comment says so.
"""

import math
import os
import re
from collections import Counter
from typing import NamedTuple

import numpy as np

from .regions import region_pixels, region_reach
from .series import RegionSpec
from .sky_view import in_sixtieths, other_frame, snap

CASA, DS9 = "CASA", "DS9"
PROGRAMS = {".crtf": CASA, ".reg": DS9}  # by the end of a file's name
# What the coordinates of a file are called in it, and in a message
FRAMES = {"pixels": "pixels", "radec": "RA/Dec (J2000)", "solar": "Solar XY"}
_SAYS_SOLAR = re.compile(r"#.*\bsolar x/?y\b", re.I)  # (DS9 has no name for it: the heading says so)

_OURS = "Written by SolarViewer"  # (at the head of the files)
_ARCSEC = math.degrees(1) * 3600
# An outline that another program draws this near to ours (pixels) is the same
_SAME = 0.05
# A polygon is a rectangle or an ellipse if its corners are as near to one, and
# by so much of its size: the sides of a rectangle are not quite straight in an
# image of another projection. What a file calls a box may be further off
_OF_ITS_SIZE, _OF_A_BOX = 0.002, 0.02
# A polygon of an ellipse has this many corners, and one read at least LEAST
_CORNERS, _LEAST = 360, 32
# An edge may go through the middles of pixels, and these belong to the region.
# So that they do by way of the sky, too, it is a hair (pixels) further out
# there, more than numbers are rounded by. (Read again, snap() takes that back)
_HAIR, _ROUNDED = 2e-4, 1e-4
_PIXEL_DECIMALS = 6  # (a file in pixels has the outline as it is)
# CASA (6.7) also takes pixels whose middles are this near (pixels) outside an
# ellipse, or a polygon; and there by so much of the number of their row, too
_NEAR_ELLIPSE, _NEAR_POLYGON, _NEAR_ROW = 2e-4, 4e-4, 1e-5


def program_of(path):
    """The program the region file ``path`` is of, by its name; None of another file."""
    return PROGRAMS.get(os.path.splitext(str(path))[1].lower())


# ------------------------------------------------------------------ the image


class Image:
    """The image regions are of, or are put on: its pixels, and where they are
    on the sky. ``shape`` [x, y] are the pixels shown, every ``step``-th of the
    file's (at a lower resolution); ``place`` is their layer_geometry.Place, or None and
    ``why`` ("has no coordinates"), and ``header`` that of a FITS file. With
    ``converted`` they are not the file's: it is shown in another sky frame."""

    def __init__(
        self, name, shape, place=None, header=None, step=1, why="has no coordinates", converted=False
    ):
        self.name, self.shape, self.place, self.step = name, tuple(shape), place, step
        self.header, self.converted = header or {}, converted
        self._why = why
        self._steps = {}

    @property
    def own_frame(self):
        """The coordinates of the image itself."""
        if self.place.kind == "solar" or self.place.equinox is None:
            return self.place.kind
        from astropy.wcs.utils import wcs_to_celestial_frame

        return wcs_to_celestial_frame(self.place.wcs)  # (of 1950, say)

    def without(self, frame):
        """Why the image has no place for coordinates in ``frame``, as the end
        of "The image ..."; "" if it has."""
        if frame == "pixels":
            shown = {"radec": "RA/Dec", "solar": "Solar XY"}.get(self.place and self.place.kind)
            return f"is shown in {shown}, which gives it others" if self.converted else ""
        if self.place is None:
            return self._why
        if frame == "solar":
            return "" if self.place.shows_the_sun else self.place.why
        no_time = self.place.kind == "solar" and self.place.observer is None
        return "does not say when it was taken" if no_time else ""

    def sky(self, frame, x, y):
        """The coordinates in ``frame`` of the pixels (x, y), in degrees, or
        the pixels of the file: "pixels", "radec" of 2000, "solar", or a frame
        of astropy or its name. (An image in RA/Dec that is shown in Solar XY gives
        its places those of its file, wherever that has the Sun.)"""
        if frame == "pixels":
            return np.asarray(x) * self.step, np.asarray(y) * self.step
        v = self.place.directions(x, y, sky=frame != "solar")
        lon = np.degrees(np.arctan2(v[..., 1], v[..., 0]))
        lat = np.degrees(np.arctan2(v[..., 2], np.hypot(v[..., 0], v[..., 1])))
        if frame == "solar":
            return lon, lat
        if self.place.kind == "solar":
            lon, lat = other_frame(lon, lat, "solar", self.header, own=self.converted)
        if frame != "radec":
            from astropy.coordinates import SkyCoord

            there = SkyCoord(lon, lat, unit="deg", frame="icrs").transform_to(frame).spherical
            lon, lat = there.lon.deg, there.lat.deg
        return lon, lat

    def pixels(self, frame, lon, lat):
        """The pixels (x, y) of the coordinates in ``frame``, NaN where the
        image cannot have them."""
        if frame == "pixels":
            return np.asarray(lon) / self.step, np.asarray(lat) / self.step
        if frame not in ("radec", "solar"):
            from astropy.coordinates import SkyCoord

            there = SkyCoord(lon, lat, unit="deg", frame=frame).icrs
            frame, lon, lat = "radec", there.ra.deg, there.dec.deg
        if frame == "radec" and self.place.kind == "solar":
            lon, lat = other_frame(np.asarray(lon), np.asarray(lat), "radec", self.header, own=self.converted)
        return self.place.pixels(_unit(lon, lat), sky=frame == "radec")

    @property
    def decimals(self):
        """Those of an arcsecond that a position on the sky is written with."""
        pixel = math.sqrt(abs(np.linalg.det(self.steps(self.own_frame))))
        return max(0, math.ceil(-math.log10(pixel * _ROUNDED)))

    def steps(self, frame, at=None):
        """The matrix that takes a step in pixels to one on the sky, in arcsec
        to the west and to the north of ``frame``: at the pixel ``at``, or
        (None) at the image's reference pixel. Of "pixels": to those of the file."""
        if frame == "pixels":
            return np.eye(2) * self.step
        key = str(frame) if at is None else None
        if key in self._steps:
            return self._steps[key]
        x, y = np.subtract(self.place.wcs.wcs.crpix, 1) if at is None else at
        aside = np.array([0, -0.5, 0.5, 0, 0])
        middle, left, right, below, above = _unit(*self.sky(frame, x + aside, y + aside[[0, 3, 4, 1, 2]]))
        west = np.cross([0.0, 0.0, 1.0], middle)
        west /= np.linalg.norm(west) * (1 if frame == "solar" else -1)  # (Solar X grows to the west, RA to the east)
        north = [0.0, 0.0, 1.0] - middle[2] * middle
        north /= np.linalg.norm(north)
        found = np.array([west, north]) @ np.column_stack([right - left, above - below]) * _ARCSEC
        if key is not None:
            self._steps[key] = found
        return found


def _unit(lon, lat):
    """The unit vectors [..., 3] of directions in degrees."""
    lon, lat = np.radians(lon), np.radians(lat)
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=-1)


# -------------------------------------------------------------------- writing


def region_text(program, frame, regions, image):
    """A region file for ``program`` of ``regions`` (RegionSpecs, in the pixels
    of ``image``), in the coordinates ``frame`` (one of FRAMES)."""
    line = casa_line if program == CASA else _ds9_line
    where = "its pixels, counted from " + "01"[program == DS9] if frame == "pixels" else FRAMES[frame]
    if frame == "solar":
        where += f", degrees from the centre of the Sun{_seen(image)}"
    head = {CASA: ["#CRTFv0"], DS9: ["# Region file format: DS9 version 4.1"]}[program]
    head.append(f"# Regions of {_one_line(image.name)}, in {where}. {_OURS}")
    if program == DS9:
        head.append({"pixels": "image", "radec": "fk5", "solar": "wcs"}[frame])
    return "\n".join([*head, *(line(region, image, frame) for region in regions)]) + "\n"


def _seen(image):
    """When ``image`` was taken, for a file in Solar X/Y: they are of that time."""
    from .image_meta import header_time

    when = header_time(image.header) if image.header else None
    return f" at {str(when)[:19].replace('T', ' ')} UTC" if when else ""


def _one_line(text):
    return " ".join(str(text).split())


def _sides(region, by=0.0):
    """The middle of a region, and the steps from there to the middle of its
    right side and of its upper one, which are half its width and half its
    height (pixels). With its outline moved out ``by`` pixels."""
    x1, y1, x2, y2 = region.corners
    turn = math.radians(region.angle)
    along, up = (x2 - x1) / 2 + by, (y2 - y1) / 2 + by
    return (
        np.array([(x1 + x2) / 2, (y1 + y2) / 2]),
        np.array([math.cos(turn), math.sin(turn)]) * along,
        np.array([-math.sin(turn), math.cos(turn)]) * up,
    )


def _moved(region, image, by, near):
    """How far the outline of ``region`` is moved out (pixels) in a file, for
    a program that takes what is ``near`` it, too, to take the same pixels:
    ``by``, or in where that would take more of them."""
    def held(by):
        x1, y1, x2, y2 = region.corners
        found = region_pixels(region.shape, (x1 - by, y1 - by, x2 + by, y2 + by), region.angle, image.shape)
        return 0 if found is None else np.count_nonzero(found[1])

    own, inwards = held(0), -near - _HAIR
    return inwards if held(by + near + _ROUNDED) > own == held(inwards - _ROUNDED) else by


def _places(region, image, frame, points):
    """``points`` [n, 2] of a region (pixels) in ``frame``: a list of (x, y)."""
    x, y = image.sky(frame, *np.transpose(points))
    if not np.isfinite([x, y]).all():
        raise ValueError(f"{region.name or 'A region'} reaches beyond the sky, so it has no place in {FRAMES[frame]}")
    return list(zip(x.tolist(), y.tolist()))


def _polygon(region, image, frame, near=0.0):
    """The corners of a region, or of a polygon round an ellipse: a list of
    (x, y) in ``frame``."""
    middle, along, up = _sides(region, _moved(region, image, _HAIR, near))
    if region.shape == "rect":
        points = [-along - up, along - up, along + up, up - along]
    else:
        t = np.linspace(0, 2 * np.pi, _CORNERS, endpoint=False)
        points = (np.outer(np.cos(t), along) + np.outer(np.sin(t), up)) / math.cos(math.pi / _CORNERS)
    return _places(region, image, frame, middle + points)


def _keeps(steps, region, upright=False):
    """Whether a grid of these ``steps`` keeps the shape of ``region``: its
    pixels are square and it is not mirrored, nor (``upright``) turned, as
    near as makes no difference to an outline as large."""
    reach = max(region.corners[2] - region.corners[0], region.corners[3] - region.corners[1]) / 2
    area = np.linalg.det(steps)
    if area <= 0 or np.abs(steps.T @ steps / area - np.eye(2)).max() * reach > _SAME:
        return False
    return not upright or abs(math.atan2(steps[1, 0], steps[0, 0])) * reach < _SAME


def _measured(steps, along, up):
    """(width, height, angle in degrees) of a region with these ``_sides`` on
    a grid of these ``steps``."""
    along, up = steps @ along, steps @ up
    return 2 * np.linalg.norm(along), 2 * np.linalg.norm(up), math.degrees(math.atan2(along[1], along[0]))


def casa_line(region, image, frame):
    """A region as a line of a CASA region file, which is also how CASA's
    tasks are given one."""
    in_pixels, label = frame == "pixels", _quoted(region.name, "\"'")
    end = ("" if in_pixels else ", coord=J2000") + (f", label={label}" if label else "")
    near = _NEAR_POLYGON + _NEAR_ROW * image.shape[1]

    def place(x, y):
        if in_pixels:
            return f"[{_number(x)}pix, {_number(y)}pix]"
        return f"[{hours_text(x, image.decimals, 'hms')}, {degrees_text(y, image.decimals, 'dms')}]"

    if region.shape == "rect":
        if in_pixels and not region.angle:
            middle, along, up = _sides(region, _moved(region, image, 0, near))
            low, high = _places(region, image, frame, [middle - along - up, middle + along + up])
            return f"box[{place(*low)}, {place(*high)}]{end}"
        plain = False
    elif in_pixels:
        steps = np.eye(2) if image.place is None else image.steps(image.own_frame)
        plain = _keeps(steps if np.linalg.det(steps) > 0 else steps * [1, -1], region)  # (mirrored or not)
    else:
        plain = _keeps(image.steps(frame), region, upright=True)
    if not plain:
        return f"poly[{', '.join(place(*corner) for corner in _polygon(region, image, frame, near))}]{end}"
    middle, along, up = _sides(region, _moved(region, image, 0 if in_pixels else _HAIR, _NEAR_ELLIPSE))
    unit, decimals = ("pix", _PIXEL_DECIMALS) if in_pixels else ("arcsec", image.decimals)
    width, height, angle = _measured(image.steps(frame), along, up)
    half = f"{_number(width / 2, decimals)}{unit}", f"{_number(height / 2, decimals)}{unit}"
    ((x, y),) = _places(region, image, frame, [middle])
    if half[0] == half[1]:
        return f"circle[{place(x, y)}, {half[0]}]{end}"
    return f"ellipse[{place(x, y)}, [{', '.join(half)}], {_number(angle - 90, 5)}deg]{end}"


def _ds9_line(region, image, frame):
    """A region as a line of a DS9 region file."""
    in_pixels, steps = frame == "pixels", image.steps(frame)
    text = _quoted(region.name, "{\"'")
    end = f" # text={text}" if text else ""

    def place(x, y):
        if frame == "radec":
            return f"{hours_text(x, image.decimals, '::')},{degrees_text(y, image.decimals, '::')}"
        if in_pixels:
            return f"{_number(x + 1)},{_number(y + 1)}"
        return f"{_number(x, image.decimals + 4)},{_number(y, image.decimals + 4)}"  # (degrees)

    if not _keeps(steps, region):
        return f"polygon({','.join(place(*corner) for corner in _polygon(region, image, frame))}){end}"
    middle, along, up = _sides(region, _moved(region, image, 0 if in_pixels else _HAIR, 0))
    unit, decimals = ("", _PIXEL_DECIMALS) if in_pixels else ('"', image.decimals)
    width, height, angle = _measured(steps, along, up)
    ((x, y),) = _places(region, image, frame, [middle])
    if region.shape == "rect":
        sizes = f"{_number(width, decimals)}{unit},{_number(height, decimals)}{unit}"
        return f"box({place(x, y)},{sizes},{_number(angle, 5)}){end}"
    half = f"{_number(width / 2, decimals)}{unit}", f"{_number(height / 2, decimals)}{unit}"
    if half[0] == half[1]:
        return f"circle({place(x, y)},{half[0]}){end}"
    return f"ellipse({place(x, y)},{','.join(half)},{_number(angle, 5)}){end}"


def _number(value, decimals=_PIXEL_DECIMALS):
    text = f"{value:.{decimals}f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def hours_text(ra, decimals, marks):
    """Right ascension: "23h19m57.9012s", or with the ``marks`` "::"
    "23:19:57.9012". (A second is 15 arcsec: one decimal more)"""
    text = in_sixtieths(ra % 360 / 15, decimals + 1, (*marks, ""))
    return "0" + text[2:] if text.startswith("24") else text  # (rounded up to a whole turn)


def degrees_text(dec, decimals, marks):
    """Degrees, with their sign: "+3d53m50.1s", or "+3:53:50.1"."""
    return f"{'-' if dec < 0 else '+'}{in_sixtieths(abs(dec), decimals, (*marks, ''))}"


def _quoted(name, marks):
    """``name`` in the first of the quotes ``marks`` that it does not have
    itself; "" for none. (Neither program knows a way to write them in it.)"""
    name = _one_line(name)
    ends = {"{": "}"}
    mark = next((mark for mark in marks if mark not in name and ends.get(mark, mark) not in name), None)
    if mark is None:
        mark = marks[0]
        name = name.replace(mark, "").replace(ends.get(mark, mark), "")
    return f"{mark}{name}{ends.get(mark, mark)}" if name else ""


# -------------------------------------------------------------------- reading


class Found(NamedTuple):
    """What a region file has for an image."""

    regions: list  # RegionSpecs, in the pixels of the image shown
    left_out: Counter  # {what it is, in words, one of it and several: how many}


class _LeftOut(Exception):
    """A region that is not taken: one, and several, in words."""


NOT_UNDERSTOOD = "line that could not be read", "lines that could not be read"
OFF_THE_IMAGE = "region off the image", "regions off the image"
_POLYGON = "polygon", "polygons"
_RING = "ring", "rings"
_SECTOR = "sector", "sectors"
_LINE = "line drawn", "lines drawn"
_POINT = "point", "points"
_TEXT = "text", "texts"
_EXCLUDED = "region to exclude", "regions to exclude"
_JOINED = "region cut by another", "regions cut by others"
_ANNOTATION = "annotation", "annotations"
_SKEWED = "box that is no rectangle in this image", "boxes that are no rectangles in this image"


def read_regions(path, image, most=math.inf):
    """What the region file ``path`` has for ``image``: :class:`Found`, not
    more than ``most`` regions. ValueError, saying why in words, for a file
    that is none."""
    with open(path, encoding="utf-8-sig", errors="replace") as file:
        lines = file.read().splitlines()
    first = next((line for line in lines if line.strip()), "")
    # (Without its heading a file is CASA's by the brackets of its regions, whatever its name)
    casa = first.lstrip().upper().startswith("#CRTF") or any(_CASA_REGION.match(line.strip()) for line in lines)
    placing = _Placing(image, most)
    (_read_casa if casa else _read_ds9)(lines, placing)
    if not placing.regions and not set(placing.left_out) - {NOT_UNDERSTOOD}:
        raise ValueError("There is no region in it that DS9 or CASA would know")
    return Found(placing.regions, placing.left_out)


def _slant(along, up):
    """How far (pixels) from square the ``_sides`` of a region are, at the end
    of the shorter one."""
    longer, shorter = sorted((np.linalg.norm(along), np.linalg.norm(up)), reverse=True)
    return abs(along @ up) / longer if shorter else 0.0


class _Placing:
    """Puts the regions of a file on an image, one after the other."""

    def __init__(self, image, most):
        self.image, self._most = image, most
        self.regions = []
        self.left_out = Counter()

    def take(self, read, *line):
        """What ``read`` makes of a ``line``: it calls one of the methods
        below for a region, and raises _LeftOut for what is not one."""
        if len(self.regions) >= self._most:
            self.left_out[f"region after the first {self._most:,}", f"regions after the first {self._most:,}"] += 1
            return
        try:
            region = read(*line, self)
        except _LeftOut as e:
            self.left_out[e.args] += 1
        except (ValueError, IndexError, KeyError):
            self.left_out[NOT_UNDERSTOOD] += 1
        else:
            if region is not None:
                self.regions.append(region)

    def check(self, frame):
        """Raises _LeftOut if the image has no place for ``frame``."""
        why = self.image.without(frame)
        if why:
            where = {"solar": "in Solar XY", "pixels": "in pixels"}.get(frame, "on the sky")
            what = f"{where} (the image {why})"
            raise _LeftOut(f"region {what}", f"regions {what}")

    def box(self, shape, frame, middle, sizes, angle, name, by="image"):
        """A box or an ellipse at ``middle`` (in ``frame``), with the full
        ``sizes``, each (value, "arcsec" or "pixels"), and the ``angle`` from
        the west to the north, or from x to y in pixels. The sky is that of the
        "image" as a whole, or ``by`` "middle" as it is there; ``by`` "pixels"
        the angle is from x to y all the same."""
        x, y = self._pixel(frame, middle)
        in_pixels = "pixels" in (frame, by)
        steps = None if in_pixels else self.image.steps(frame, (x, y) if by == "middle" else None)
        sides = []
        for (size, unit), turn in zip(sizes, (angle, angle + 90)):
            way = np.array([math.cos(math.radians(turn)), math.sin(math.radians(turn))])
            if not in_pixels:
                way = np.linalg.solve(steps, way)
            if unit == "pixels":  # (those of the file)
                way /= np.linalg.norm(way) * self.image.step
            elif in_pixels:  # (as many arcseconds as there are that way)
                self.check("radec")
                way /= np.linalg.norm(self.image.steps(self.image.own_frame) @ way)
            sides.append(way * size / 2)
        return self._region(shape, (x, y), *sides, name)

    def corners(self, frame, points, name, box=False):
        """A polygon with its ``points`` in ``frame``, if it is a rectangle or
        an ellipse. With ``box`` they are the corners of what is called one."""
        self.check(frame)
        points = np.column_stack(self.image.pixels(frame, *np.array(points, dtype=float).T))
        if not np.isfinite(points).all():
            raise _LeftOut(*OFF_THE_IMAGE)
        if len(points) > 3 and np.abs(points[0] - points[-1]).max() < 1e-3:
            points = points[:-1]  # (closed)
        middle, count = points.mean(axis=0), len(points)
        if count == 4:
            # (its corners go round: half of what two sides are on average)
            along = (points[1] + points[2] - points[0] - points[3]) / 4
            up = (points[2] + points[3] - points[0] - points[1]) / 4
            drawn = [-along - up, along - up, along + up, up - along]
        elif count >= _LEAST:
            t = np.linspace(0, 2 * np.pi, count, endpoint=False)
            along, up = np.cos(t) @ (points - middle) * 2 / count, np.sin(t) @ (points - middle) * 2 / count
            drawn = np.outer(np.cos(t), along) + np.outer(np.sin(t), up)
            inside = math.cos(math.pi / count)  # (the ellipse its sides touch)
            along, up = along * inside, up * inside
        else:
            raise _LeftOut(*_POLYGON)
        size = 2 * max(np.linalg.norm(along), np.linalg.norm(up))
        near = 10 * _SAME + _OF_A_BOX * size if box else _SAME + _OF_ITS_SIZE * size
        if np.abs(points - middle - drawn).max() > near or (count == 4 and _slant(along, up) > near):
            raise _LeftOut(*(_SKEWED if box else _POLYGON))
        return self._region("rect" if count == 4 else "ellipse", middle, along, up, name, near)

    def _pixel(self, frame, middle):
        self.check(frame)
        x, y = (float(v) for v in self.image.pixels(frame, *middle))
        if not (math.isfinite(x) and math.isfinite(y)):
            raise _LeftOut(*OFF_THE_IMAGE)
        return x, y

    def _region(self, shape, middle, along, up, name, near=10 * _SAME):
        """The RegionSpec with these ``_sides``, if it is on the image, and
        ``near`` enough (pixels) to a rectangle."""
        width, height = 2 * np.linalg.norm(along), 2 * np.linalg.norm(up)
        if not (width > 0 and height > 0 and math.isfinite(width + height)):
            raise ValueError("no size")
        slant = _slant(along, up)
        if shape == "rect" and slant > near:
            raise _LeftOut(*_SKEWED)
        if shape == "ellipse" and slant > 1e-3:  # (its axes are others than it was given with)
            ways, halves, _ = np.linalg.svd(np.column_stack([along, up]))
            along, (width, height) = ways[:, 0], 2 * halves
        angle = math.degrees(math.atan2(along[1], along[0]))
        if shape == "rect":  # (halfway to what its other sides say)
            across = math.degrees(math.atan2(up[1], up[0]))
            angle += ((across - angle) % 180 - 90) / 2
        # Upright is upright: turned by less than shows at its ends, or by a quarter
        quarters = round(angle / 90)
        round_one = shape == "ellipse" and math.isclose(width, height, rel_tol=1e-6)
        if round_one or math.radians(abs(angle - 90 * quarters)) * max(width, height) / 2 < 0.005:
            angle = 0.0
            if quarters % 2:
                width, height = height, width
        x, y, width, height = (snap(float(v) * 2) / 2 for v in (*middle, width, height))
        corners = [x - width / 2, y - height / 2, x + width / 2, y + height / 2]
        if not angle:
            corners = [snap(v) for v in corners]
        region = RegionSpec(shape, tuple(corners), snap(angle), _one_line(name))
        (cx, cy), (reach_x, reach_y) = region_reach(region.shape, region.corners, region.angle)
        nx, ny = self.image.shape
        if cx + reach_x <= -0.5 or cx - reach_x >= nx - 0.5 or cy + reach_y <= -0.5 or cy - reach_y >= ny - 0.5:
            raise _LeftOut(*OFF_THE_IMAGE)
        return region


# What the numbers of both formats look like
_REAL = r"[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?"
_SIXTIETHS = r"([+-]?)(\d+){0}(\d+(?:\.\d*)?)(?:{1}(\d+(?:\.\d*)?))?{2}"


def _matched(pattern, text):
    """The match of all of ``text``; ValueError if it is something else."""
    found = pattern.fullmatch(text)
    if found is None:
        raise ValueError(text)
    return found


def _of_sixtieths(sign, whole, minutes, seconds):
    value = int(whole) + float(minutes) / 60 + float(seconds or 0) / 3600
    return -value if sign == "-" else value


# ------------------------------------------------------------------------ DS9

_DS9_FRAMES = {
    "image": "pixels", "physical": "physical", "fk5": "radec", "j2000": "radec", "icrs": "radec", "fk4": "fk4",
    "b1950": "fk4", "galactic": "galactic", "ecliptic": "barycentricmeanecliptic", "wcs": "own", "linear": "own",
}
_DS9_UNKNOWN = re.compile(r"wcs[a-z0-9]|detector|amplifier$")
_DS9_LEFT_OUT = {
    "polygon": _POLYGON, "annulus": _RING, "point": _POINT, "text": _TEXT,
    **dict.fromkeys(("line", "vector", "ruler", "segment", "projection", "compass"), _LINE),
    **dict.fromkeys(("panda", "cpanda", "epanda", "bpanda", "pie"), _SECTOR),
}
# What DS9 writes as a comment for programs that do not know it
_DS9_COMMENT = re.compile(r"#\s*(vector|text|ruler|compass|projection|segment)\s*\(\s*[-+.\d]", re.I)
_DS9_REGION = re.compile(r"([+\-!]?)\s*([a-z]+)\s*(?:\(([^)]*)\)|[\s,]([^|&]*))\s*(.*)", re.I)
_DS9_PART = re.compile(r"""(?:=\s*(?:\{[^}]*\}|"[^"]*"|'[^']*')|[^;])+""")
_DS9_TEXT = re.compile(r"""\btext\s*=\s*(?:\{([^}]*)\}|"([^"]*)"|'([^']*)')""", re.I)
_DS9_NUMBER = re.compile(rf"({_REAL})([\"'drpi]?)", re.I)
_COLONS = re.compile(_SIXTIETHS.format(":", ":", ""))
_LETTERS = re.compile(_SIXTIETHS.format("([hd])", "m", "s?"), re.I)


def _read_ds9(lines, placing):
    system = "physical"
    solar = any(_SAYS_SOLAR.match(line.lstrip()) for line in lines)
    for line in lines:
        if line.lstrip().startswith("#"):
            drawn = _DS9_COMMENT.match(line.strip())
            if drawn:
                placing.left_out[_DS9_LEFT_OUT[drawn[1].lower()]] += 1
            continue
        for part in _DS9_PART.findall(line):
            word, rest = (*part.split(None, 1), "", "")[:2]
            if word.lower() in ("", "global", "tile"):
                continue
            part = part.strip()
            if word.lower() in _DS9_FRAMES or _DS9_UNKNOWN.match(word.lower()):
                system, part = word.lower(), rest.strip()
            if part and not part.startswith("#"):
                placing.take(_ds9_region, part, "solar" if solar and system in ("wcs", "linear") else system)


def _ds9_region(part, system, placing):
    """The RegionSpec of a command of a DS9 file, with coordinates in ``system``."""
    drawn, _mark, properties = part.partition("#")
    sign, shape, inside, bare, after = _matched(_DS9_REGION, drawn.strip()).groups()
    shape, given = shape.lower(), re.split(r"[\s,]+", (inside if inside is not None else bare).strip())
    if shape not in ("circle", "ellipse", "box", "rotbox", *_DS9_LEFT_OUT):
        raise ValueError(shape)
    if sign in ("-", "!"):
        raise _LeftOut(*_EXCLUDED)
    if given[0].lower().startswith("point"):  # ("circle point 10 10": how a point is drawn)
        raise _LeftOut(*_POINT)
    if after.strip(" |"):
        raise _LeftOut(*(_JOINED if "&" in after or "|" in after else NOT_UNDERSTOOD))
    if _DS9_UNKNOWN.match(system):
        what = f"in the coordinates “{system}” of DS9"
        raise _LeftOut(f"region {what}", f"regions {what}")
    text = _DS9_TEXT.search(properties)
    name = next((part for part in text.groups() if part is not None), "") if text else ""
    coordinates = _Ds9Numbers(system, placing.image)
    if shape == "polygon":
        points = [coordinates.place(*given[at : at + 2]) for at in range(0, len(given) - 1, 2)]
        return placing.corners(points[0][0], [point for _frame, point in points], name)
    if shape in _DS9_LEFT_OUT:
        raise _LeftOut(*_DS9_LEFT_OUT[shape])
    frame, middle = coordinates.place(*given[:2])
    placing.check(frame)
    if shape == "circle":
        sizes, angle, rest = [given[2]] * 2, "0", given[3:]
    else:
        sizes, angle, rest = given[2:4], (given[4:] or ["0"])[0], given[5:]
    if rest:  # (more radii, or sizes)
        raise _LeftOut(*_RING)
    sizes = [coordinates.length(size) for size in sizes]
    if shape in ("circle", "ellipse"):
        sizes = [(2 * size, unit) for size, unit in sizes]
    turn, unit = _matched(_DS9_NUMBER, angle).groups()
    turn = math.degrees(float(turn)) if unit == "r" else float(turn)
    return placing.box("rect" if "box" in shape else "ellipse", frame, middle, sizes, turn, name)


class _Ds9Numbers:
    """The numbers of a DS9 file with coordinates in ``system``."""

    def __init__(self, system, image):
        self.frame = "pixels" if system == "physical" else _DS9_FRAMES.get(system, system)
        if self.frame == "own":
            self.frame = "radec" if image.place is None else image.own_frame
        self._image = image
        self._physical = system == "physical"

    def place(self, x, y):
        """(the frame, the coordinates) of a position, in degrees or in pixels
        of the file from 0."""
        frame, values = self.frame, []
        for axis, text in enumerate((x, y)):
            letters, colons = _LETTERS.fullmatch(text), _COLONS.fullmatch(text)
            if letters:
                sign, whole, mark, minutes, seconds = letters.groups()
                value, on_sky = _of_sixtieths(sign, whole, minutes, seconds) * (15 if mark in "hH" else 1), True
            elif colons:
                in_hours = axis == 0 and frame not in ("solar", "galactic", _DS9_FRAMES["ecliptic"])
                value, on_sky = _of_sixtieths(*colons.groups()) * (15 if in_hours else 1), True
            else:
                number, unit = _matched(_DS9_NUMBER, text).groups()
                value, unit = float(number), unit.lower()
                on_sky = unit in ("d", "r") or (not unit and frame != "pixels")
                if unit == "r":
                    value = math.degrees(value)
                elif not on_sky:
                    value = self._pixel(value, axis, unit == "p" or (not unit and self._physical))
            values.append(value)
        if on_sky:
            return ("radec" if frame == "pixels" else frame), values  # (a position in hours is none in pixels)
        return "pixels", values

    def _pixel(self, value, axis, physical):
        """A pixel counted from 1 as one counted from 0. The ``physical`` ones
        are those of the image this one was cut out of, if its header says so."""
        if physical:
            value = value * self._header(f"LTM{axis + 1}_{axis + 1}", 1.0) + self._header(f"LTV{axis + 1}", 0.0)
        return value - 1

    def _header(self, key, usual):
        try:
            return float(self._image.header[key]) or usual
        except (KeyError, TypeError, ValueError):
            return usual

    def length(self, text):
        """(its size, "arcsec" or "pixels")."""
        number, unit = _matched(_DS9_NUMBER, text).groups()
        number, unit = float(number), unit.lower()
        if unit in ("i", "p") or (not unit and self.frame == "pixels"):
            if unit == "p" or (not unit and self._physical):
                number *= abs(self._header("LTM1_1", 1.0))
            return number, "pixels"
        return number * {'"': 1, "'": 60, "r": _ARCSEC}.get(unit, 3600), "arcsec"


# ----------------------------------------------------------------------- CASA

_CASA_FRAMES = {
    "J2000": "radec", "ICRS": "radec", "B1950": "fk4", "GALACTIC": "galactic", "ECLIPTIC": "barycentricmeanecliptic",
    "SUPERGAL": "supergalactic",
}
_CASA_SHAPES = "box", "centerbox", "rotbox", "circle", "ellipse", "poly", "annulus"
_CASA_LEFT_OUT = {"line": _LINE, "vector": _LINE, "text": _TEXT, "symbol": _POINT}
_CASA_REGION = re.compile(r"([+-]?)\s*(ann\s+)?([a-z]+)\s*(\[.*)", re.I)
_CASA_SYSTEM = re.compile(r"\bcoord\s*=\s*(\w+)", re.I)
_CASA_LABEL = re.compile(r"""\blabel\s*=\s*(?:"([^"]*)"|'([^']*)'|([^,\s]*))""", re.I)
_CASA_NUMBER = re.compile(rf"({_REAL})\s*([a-z\"']+)", re.I)
_CASA_UNITS = {
    "deg": 3600.0, "rad": _ARCSEC, "arcmin": 60.0, "'": 60.0, "arcsec": 1.0, '"': 1.0, "mas": 1e-3,
}
_CASA_HOURS = re.compile(_SIXTIETHS.format("[:h]", "[:m]", "s?"), re.I)
_CASA_DEGREES = re.compile(r"([+-]?)(\d+)(?:\.(\d+)\.(\d+(?:\.\d*)?)|d(\d+)[m'](\d+(?:\.\d*)?)[s\"]?)", re.I)


def _read_casa(lines, placing):
    system = None  # (what the last global line says)
    ours = any(line.startswith("#") and _OURS in line for line in lines)
    for line in map(str.strip, lines):
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("global"):
            found = _CASA_SYSTEM.search(line)
            system = found[1] if found else system
            continue
        placing.take(_casa_region, line, system, ours)


def _casa_region(line, system, ours, placing):
    """The RegionSpec of a line of a CASA region file, one of ``ours`` or not."""
    sign, annotation, shape, rest = _matched(_CASA_REGION, line).groups()
    shape = shape.lower()
    if shape not in (*_CASA_SHAPES, *_CASA_LEFT_OUT):
        raise ValueError(shape)
    if shape in _CASA_LEFT_OUT:
        raise _LeftOut(*_CASA_LEFT_OUT[shape])
    if annotation:
        raise _LeftOut(*_ANNOTATION)
    if sign == "-":
        raise _LeftOut(*_EXCLUDED)
    if shape == "annulus":
        raise _LeftOut(*_RING)
    given, settings = _lists(rest)
    label = _CASA_LABEL.search(settings)
    name = next((part for part in label.groups() if part is not None), "") if label else ""
    # (what "coord=" in a label says is nobody's)
    said = _CASA_SYSTEM.search(settings.replace(label[0], "") if label else settings)
    system = (said[1] if said else system or "").upper()
    if system and system not in _CASA_FRAMES:
        what = f"in the coordinates {system} of CASA"
        raise _LeftOut(f"region {what}", f"regions {what}")
    # Of an image in Solar X/Y none is CASA's own: what does not say is in J2000
    solar = placing.image.place is None or placing.image.own_frame == "solar"
    sky = _CASA_FRAMES[system] if system else "radec" if solar else placing.image.own_frame

    def place(pair):
        (x, x_kind), (y, y_kind) = _casa_number(pair[0]), _casa_number(pair[1], declination=True)
        if (x_kind == "pixels") != (y_kind == "pixels"):
            raise ValueError(pair)
        return ("pixels", (x, y)) if x_kind == "pixels" else (sky, (x / 3600, y / 3600))

    if shape == "poly":
        points = [place(pair) for pair in given]
        return placing.corners(points[0][0], [point for _frame, point in points], name)
    if shape == "box":
        (frame, (x1, y1)), (_frame, (x2, y2)) = map(place, given)
        return placing.corners(frame, [(x1, y1), (x2, y1), (x2, y2), (x1, y2)], name, box=True)
    frame, middle = place(given[0])
    placing.check(frame)
    if shape == "circle":
        sizes, angle = [_casa_number(given[1])] * 2, 0.0
    else:
        sizes, angle = [_casa_number(size) for size in given[1]], 0.0
        if shape != "centerbox":
            angle, unit = _casa_number(given[2])
            if unit == "pixels":
                raise ValueError(given[2])
            angle /= 3600
    if shape in ("circle", "ellipse"):
        sizes = [(2 * size, unit) for size, unit in sizes]
        if shape == "circle":
            return placing.box("ellipse", frame, middle, sizes, 0.0, name)
        return placing.box("ellipse", frame, middle, sizes, angle + 90, name, by="image" if ours or solar else "pixels")
    if frame == "pixels" and placing.image.place is not None:
        # CASA turns a box from the sky's north, in pixels too
        x, y = placing.image.pixels(frame, *middle)
        own = placing.image.own_frame
        way = np.linalg.solve(
            placing.image.steps(own, (x, y)), [math.cos(math.radians(angle)), math.sin(math.radians(angle))]
        )
        angle = math.degrees(math.atan2(way[1], way[0]))
    return placing.box("rect", frame, middle, sizes, angle, name, by="middle")


def _lists(text):
    """The nested lists ``text`` begins with, of texts, and what comes after."""
    open_lists = [[]]
    for token in re.finditer(r"[\[\]]|[^\[\],]+", text):
        if token[0] == "[":
            open_lists.append([])
        elif token[0] == "]":
            inner = open_lists.pop()
            open_lists[-1].append(inner)
            if len(open_lists) == 1:
                return inner, text[token.end() :]
        elif token[0].strip():
            open_lists[-1].append(token[0].strip())
    raise ValueError(text)


def _casa_number(text, declination=False):
    """(a number, "pixels"), or an angle in arcsec and "arcsec"."""
    degrees = _CASA_DEGREES.fullmatch(text)
    if degrees:
        sign, whole, *parts = degrees.groups()
        minutes, seconds = (part for part in parts if part is not None)
        return _of_sixtieths(sign, whole, minutes, seconds) * 3600, "arcsec"
    hours = _CASA_HOURS.fullmatch(text)
    if hours:
        if declination:  # (to CASA these are hours: what is meant is not known)
            raise ValueError(text)
        return _of_sixtieths(*hours.groups()) * 15 * 3600, "arcsec"
    number, unit = _matched(_CASA_NUMBER, text).groups()
    if unit.lower() in ("pix", "pixel", "pixels"):
        return float(number), "pixels"
    return float(number) * _CASA_UNITS[unit.lower()], "arcsec"
