"""
The values of one image on the pixels of a picture drawn in another's
coordinates.

Where the picture's pixels lie in the image (processing/layer_geometry.py) is
worked out at the corners of cells of 64 x 64 of them and interpolated between,
to a tenth of a pixel. Cells where that is not enough are cut into smaller
ones, and what is left then is worked out pixel by pixel: most of it lies along
the Sun's limb, where two observers see different things beside each other. The
values are taken from a copy of the image averaged down to about the picture's
resolution, so that a small picture skips nothing of a large image.

Arrays are [row, column], rows from the bottom up. A view is (x0, x1, y0, y1),
the edges of the picture in pixels of the image it is drawn in the coordinates
of (``base``), and a size (width, height) in pixels of the picture. No Qt here.
"""

import math

import numpy as np
from PIL import Image

from .layer_geometry import sees_alike, source_pixels

CELLS = 64, 16  # their sides, in pixels of the picture: the larger first
TOLERANCE = 0.1  # how far off an interpolated position may be, in the same
_SMALLEST = 8  # an image is not averaged down to fewer pixels than this


class Pyramid:
    """An image (float32 [row, column], NaN where blank) and the copies of it
    averaged over 2 x 2, 4 x 4, 8 x 8... of its pixels, each made when it is
    first asked for."""

    def __init__(self, rows):
        self.rows = np.ascontiguousarray(rows, dtype=np.float32)
        self._copies = {}

    def __reduce__(self):
        return Pyramid, (self.rows,)

    def level(self, level):
        """(the copy averaged over 2**level pixels a side, a PIL image; its
        level: a lower one for an image too small for that)."""
        level = min(level, max(0, int(math.log2(min(self.rows.shape) / _SMALLEST))))
        if level not in self._copies:
            whole = self._copies.get(0)
            if whole is None:
                whole = Image.frombuffer("F", self.rows.shape[::-1], self.rows.data, "raw", "F", 0, 1)
            self._copies[level] = whole.reduce(2**level) if level else whole
        return self._copies[level], level

    def smaller(self, most):
        """(the values averaged down to at most ``most`` pixels a side, how
        many pixels a side each of them stands for)."""
        copy, level = self.level(max(0, math.ceil(math.log2(max(self.rows.shape) / most))))
        return (np.asarray(copy) if level else self.rows), 2**level


def resample(base, place, pyramid, view, size, level=None):
    """The values of an image on a picture: float32 [row, column], NaN where
    it has none. ``place`` is the image's layer_geometry.Place and ``pyramid``
    its :class:`Pyramid`, ``base`` the Place of the image the picture is drawn
    in the coordinates of. A picture that is made in parts gives the
    :func:`level_of` the whole for each. Raises ValueError, in words for the
    user, if the one cannot be placed on the other."""
    cells, corners, rest, scale = _cells(base, place, view, size)
    copy, level = pyramid.level(_level(scale) if level is None else level)
    side = 2.0**level
    # (PIL counts from the edge of the first pixel, not from its middle)
    quads = zip(map(tuple, cells.tolist()), ((corners + 0.5) / side).reshape(-1, 8).tolist())
    values = np.array(
        copy.transform(size, Image.Transform.MESH, list(quads), Image.Resampling.BILINEAR, fillcolor=math.nan),
        dtype=np.float32,
    )
    if len(rest):
        columns = np.concatenate([np.tile(np.arange(left, right), top - low) for left, low, right, top in rest])
        rows = np.concatenate([np.repeat(np.arange(low, top), right - left) for left, low, right, top in rest])
        x, y = source_pixels(base, place, *_positions(view, size, columns + 0.5, rows + 0.5))
        values[rows, columns] = _bilinear(np.asarray(copy), (x + 0.5) / side - 0.5, (y + 0.5) / side - 0.5)
    return values


def level_of(base, place, view, size):
    """Which copy of an image (Pyramid.level) its values on a picture are
    taken from."""
    return _level(_cells(base, place, view, size)[3])


def _level(scale):
    """The same, where a pixel of the picture covers ``scale`` of the image's."""
    return max(0, math.floor(math.log2(scale) + 0.25))


def radii(base, view, size, cell=16):
    """How far each pixel of a picture is from the Sun's centre, in the Sun's
    radii: float32 [row, column]."""
    width, height = size
    columns, rows = np.meshgrid(np.arange(-(-width // cell) + 1) * cell, np.arange(-(-height // cell) + 1) * cell)
    v = base.directions(*_positions(view, size, columns, rows))
    side = np.maximum(np.hypot(v[..., 1], v[..., 2]), 1e-12)
    away = np.arctan2(side, v[..., 0]) / base.sun_angle
    # (its parts to the west and north change evenly across the centre, the distance does not)
    parts = [
        Image.fromarray((away * v[..., axis] / side).astype(np.float32)).transform(
            size, Image.Transform.AFFINE, (1 / cell, 0, 0.5, 0, 1 / cell, 0.5), Image.Resampling.BILINEAR
        )
        for axis in (1, 2)
    ]
    return np.hypot(*(np.asarray(part) for part in parts))


def _positions(view, size, across, up):
    """The positions, in pixels of the base image, of those ``across`` and
    ``up`` the picture from its lower left corner."""
    x0, x1, y0, y1 = view
    return x0 + across * (x1 - x0) / size[0], y0 + up * (y1 - y0) / size[1]


def _cells(base, place, view, size):
    """How the picture is taken from the image: the cells to interpolate in
    [n, 4] (left, low, right and top edge in the picture) with where their
    corners are in the image [n, 4, 2] (in PIL's order), those to work out
    pixel by pixel [n, 4], and how many of the image's pixels one of the
    picture's covers."""
    todo = np.array([[0, 0, *size]])
    cells, corners, scale = [], [], None
    bend = None if _alike(base, place) else _bend(base, place, view, size)
    for side in CELLS:
        todo = _cut(todo, side)
        at, off = _corners(base, place, view, size, todo, bend)
        if scale is None:
            across = np.linalg.norm(at[:, 3] - at[:, 0], axis=1) / (todo[:, 2] - todo[:, 0])
            across = across[np.isfinite(across)]
            scale = max(float(np.median(across)), 1e-9) if across.size else 1.0
        with np.errstate(invalid="ignore"):
            good = off <= TOLERANCE * scale
            # Beyond one of the image's edges. (Not of a cell the limb is in:
            # its corners may all be, and its middle not)
            beyond = ((at < -0.5).all(axis=1) | (at > np.array(place.shape) - 0.5).all(axis=1)).any(axis=1)
        beyond &= np.isfinite(off)
        cells.append(todo[good & ~beyond])
        corners.append(at[good & ~beyond])
        somewhere = np.isfinite(at).any(axis=(1, 2)) | np.isinf(off)
        todo = todo[~good & ~beyond & somewhere]
        if not len(todo):
            break
    return np.concatenate(cells), np.concatenate(corners), todo, scale


def _cut(cells, side):
    """The ``cells`` cut into cells of ``side`` pixels."""
    parts = []
    for left, low, right, top in cells:
        x, y = (edge.ravel() for edge in np.meshgrid(np.arange(left, right, side), np.arange(low, top, side)))
        parts.append(np.column_stack([x, y, np.minimum(x + side, right), np.minimum(y + side, top)]))
    return np.concatenate(parts)


def _corners(base, place, view, size, cells, bend):
    """Where the corners of the ``cells`` are in the image [n, 4, 2], and how
    far, in its pixels, their middles are from where interpolating puts them:
    infinite where the Sun's limb runs through a cell and that is not enough."""
    left, low, right, top = cells.T
    x = np.stack([left, left, right, right, (left + right) / 2], axis=1)
    y = np.stack([low, top, top, low, (low + top) / 2], axis=1)
    x, y, *limbs = source_pixels(base, place, *_positions(view, size, x, y), limbs=True)
    at = np.stack([x[:, :4], y[:, :4]], axis=-1)
    off = np.linalg.norm(at.mean(axis=1) - np.column_stack([x[:, 4], y[:, 4]]), axis=1)
    if bend is not None:
        across = np.hypot(right - left, top - low)
        for radius in limbs:
            reach = np.maximum(
                np.abs(radius[:, :4] - radius[:, 4:]).max(axis=1), np.ptp(radius[:, :4], axis=1) / math.sqrt(2)
            )
            edge = (np.abs(radius[:, 4] - 1) <= 1.1 * reach) & (_limb_error(bend, across) > TOLERANCE)
            off[edge] = np.inf
    return at, off


def _alike(base, place):
    """Whether the Sun's limb makes no edge in where the one is in the other."""
    return not (base.shows_the_sun and place.shows_the_sun) or sees_alike(base, place)


def _bend(base, place, view, size):
    """(how far the middle of the disk moves against what is beside it from
    the one observer to the other, the Sun's radius), in the picture's pixels."""
    x, y = _positions(view, size, np.array([0, 1]) + size[0] / 2, np.full(2, size[1] / 2))
    radius = base.sun_angle / float(np.linalg.norm(np.diff(base.directions(x, y), axis=0)))
    return float(np.linalg.norm(base.observer.axes()[2] - place.observer.axes()[2])) * radius, radius


def _limb_error(bend, across):
    """The most, in the picture's pixels, that interpolating is off in a cell
    ``across`` pixels wide through which the limb runs: so near to it the
    Sun's surface is only a little nearer than its centre."""
    moved, radius = bend
    into = np.minimum(1.0, across / radius)
    return moved * np.sqrt(1 - (1 - into) ** 2)


def _bilinear(rows, x, y):
    """The values of ``rows`` at the positions (x, y), NaN outside its pixels."""
    height, width = rows.shape
    values = np.full(x.shape, np.nan, dtype=np.float32)
    with np.errstate(invalid="ignore"):
        inside = (x >= -0.5) & (x <= width - 0.5) & (y >= -0.5) & (y <= height - 0.5)
    x, y = np.clip(x[inside], 0, width - 1), np.clip(y[inside], 0, height - 1)
    i, j = np.minimum(x.astype(np.intp), width - 2), np.minimum(y.astype(np.intp), height - 2)
    u, v = (x - i).astype(np.float32), (y - j).astype(np.float32)
    values[inside] = (rows[j, i] * (1 - u) + rows[j, i + 1] * u) * (1 - v) + (
        rows[j + 1, i] * (1 - u) + rows[j + 1, i + 1] * u
    ) * v
    return values
