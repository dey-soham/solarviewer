"""
The values of an image along a line, as the Profile tool and the time-distance
maps of a series take them.

Planes are indexed [x, y], and pixel ``i`` is centred on ``i``.
"""

import math

import numpy as np


class Line:
    """A line through ``corners``, two or more points (x, y) in pixels, and
    the points along it where an image is read, both ends included: a pixel
    apart, or the little less that makes it a whole number of steps.

    ``x`` and ``y`` are those points, ``along`` how far each is from the
    start in pixels, measured along the line.
    """

    def __init__(self, corners):
        corners = np.asarray(corners, dtype=float).reshape(-1, 2)
        steps = np.hypot(*np.diff(corners, axis=0).T)
        if steps.any():  # (two corners on one another are one)
            corners, steps = corners[np.append(True, steps > 0)], steps[steps > 0]
        self.corners = corners
        self._reach = np.append(0.0, np.cumsum(steps))  # of each corner
        self.along = np.linspace(0.0, self._reach[-1], max(math.ceil(self._reach[-1]), 1) + 1)
        self.x, self.y = (np.interp(self.along, self._reach, axis) for axis in corners.T)

    def distance(self, scale_x, scale_y):
        """How far each point is along the line, for pixels ``scale_x`` by
        ``scale_y`` in size (they need not be square)."""
        steps = np.hypot(*(np.diff(self.corners, axis=0) * (scale_x, scale_y)).T)
        return np.interp(self.along, self._reach, np.append(0.0, np.cumsum(steps)))

    def across(self, width):
        """The points of a line ``width`` pixels wide: x and y as arrays
        [point along it, point across it], those across a pixel apart and
        square to the part of the line the point is on."""
        part = np.searchsorted(self._reach, self.along, side="right") - 1
        part = np.clip(part, 0, len(self.corners) - 2)
        away = np.diff(self.corners, axis=0)[part]
        length = np.hypot(*away.T)[:, np.newaxis]
        away = np.divide(away, length, out=np.zeros_like(away), where=length > 0)  # (a point has no side)
        offset = np.arange(width) - (width - 1) / 2
        return (
            self.x[:, np.newaxis] - away[:, 1:] * offset,
            self.y[:, np.newaxis] + away[:, :1] * offset,
        )


def values_at(plane, x, y):
    """The values of ``plane`` at the points ``x``, ``y`` (arrays of one
    shape), as floats: between the middles of the pixels round a point in
    proportion, and none beyond them. NaN off the image (a 0 there would be a value,
    and a false baseline under a width), and beside a blank pixel."""
    nx, ny = plane.shape
    # (the outer half of a pixel at the edge has that pixel's value)
    inside_x, inside_y = np.clip(x, 0, nx - 1), np.clip(y, 0, ny - 1)
    left, low = np.floor(inside_x).astype(int), np.floor(inside_y).astype(int)
    right, top = np.minimum(left + 1, nx - 1), np.minimum(low + 1, ny - 1)
    along_x, along_y = inside_x - left, inside_y - low
    values, least, most = np.zeros(np.shape(x)), np.full(np.shape(x), np.inf), np.full(np.shape(x), -np.inf)
    for column, part_x in ((left, 1 - along_x), (right, along_x)):
        for row, part_y in ((low, 1 - along_y), (top, along_y)):
            weight, pixel = part_x * part_y, plane[column, row]
            there = weight > 1e-9  # (a blank without weight, but for rounding, blanks nothing)
            with np.errstate(invalid="ignore"):  # (nothing times infinity)
                values += np.where(there, weight * pixel, 0.0)
            least, most = np.where(there, np.minimum(least, pixel), least), np.where(there, np.maximum(most, pixel), most)
    # (of pixels that are all the same, rounding made others, which a plot drew as high as it is)
    values = np.clip(values, least, most)
    values[(x < -0.5) | (x > nx - 0.5) | (y < -0.5) | (y > ny - 0.5)] = np.nan
    return values
