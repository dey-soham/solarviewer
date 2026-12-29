"""
The pixels a region of an image holds, and the statistics of pixels.

Planes are indexed [x, y], and pixel ``i`` is centred on ``i``, as it is
drawn: a region holds the pixels whose middle is inside its outline or on it,
whatever its shape and however it is turned. Without Qt, so that a process of
its own measures what the window does.
"""

import math

import numpy as np

# How near its outline a pixel's middle still counts as on it (pixels): the
# mouse lands on the middle of a pixel only to within rounding
HAIR = 1e-6
# What is listed of a region and of an image, in this order
STATISTICS = ("Min", "Max", "Mean", "Std dev", "Sum", "RMS")


def _between(low, high, size):
    """The pixels of an axis of ``size`` whose middles are from ``low`` to
    ``high``: the first and the end (excluded), the same when there is none."""
    first = min(size, max(0, math.ceil(low - HAIR)))
    return first, max(first, min(size, math.floor(high + HAIR) + 1))


def region_reach(shape, corners, angle):
    """The middle (x, y) of a region, and how far it reaches from there along
    x and along y; what it is, as :func:`region_pixels` has it."""
    x1, y1, x2, y2 = corners
    half_w, half_h = abs(x2 - x1) / 2, abs(y2 - y1) / 2
    cos_t, sin_t = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    if shape == "ellipse":
        reach = math.hypot(half_w * cos_t, half_h * sin_t), math.hypot(half_w * sin_t, half_h * cos_t)
    else:
        reach = half_w * abs(cos_t) + half_h * abs(sin_t), half_w * abs(sin_t) + half_h * abs(cos_t)
    return ((x1 + x2) / 2, (y1 + y2) / 2), reach


def _along_pixels(box):
    """(x, y, how far across, how far up) of a rectangle whose edges run along
    the columns and rows of pixels, to a quarter of one, else None."""
    x, y, width, height, angle = box
    quarters = round(angle / 90)
    if abs(math.radians(angle - 90 * quarters)) * max(width, height) / 2 >= 0.25:
        return None
    return (x, y, height, width) if quarters % 2 else (x, y, width, height)


def _on_pixels(x, y, across, up):
    """Whether the edges go through the middles of pixels, as those of a
    rectangle drawn with the mouse do."""
    ends = np.array((x - across / 2, x + across / 2, y - up / 2, y + up / 2))
    return bool(np.abs(ends - np.rint(ends)).max() < 1e-3)


def _whole(value):
    """``value`` as a whole number, a half always up: half a pixel is often what
    a box is off by, and comes out a hair to one side of it in one way of
    working it out and to the other in another."""
    return math.floor(value + 0.5 + 1e-6)


def with_its_pixels(box, moved):
    """Where a rectangle goes that a turn of the image, or pixels of another
    size, take from ``box`` to ``moved`` (each its middle x and y, width, height
    and angle), for it to hold what it held. One that lies on pixels holds those
    its edges go through too, and so reaches half a pixel further on each side
    than it says: one of 13 by 13 had a seventh less flux, turned. It lies on
    pixels again where it comes to lie along them."""
    x, y, width, height, angle = moved
    before, after = _along_pixels(box), _along_pixels(moved)
    upright = 90.0 * round(angle / 90)
    if before is not None and _on_pixels(*before):
        scales = [now / then for now, then in ((width, box[2]), (height, box[3])) if then] or [1.0]
        width, height = width + scales[0], height + scales[-1]
        if after is not None:
            width, height = max(1, _whole(width)) - 1, max(1, _whole(height)) - 1
            across, up = _along_pixels((x, y, width, height, upright))[2:]
            x, y, angle = _whole(x - across / 2) + across / 2, _whole(y - up / 2) + up / 2, upright
    elif after is not None and _on_pixels(x, y, after[2] - 1, after[3] - 1):
        width, height, angle = width - 1, height - 1, upright
    return x, y, width, height, angle


def put_on_pixels(shape, drawn, exact):
    """The box a region has in another image: it was ``drawn`` with one box in
    its own, and that is ``exact`` there (each its middle x and y, width, height
    and angle). Where the pixels are alike (its edges would move by less than a
    quarter of one) it moves by whole ones, so that it holds as many as before:
    a light curve must not jump each time an edge passes over a pixel. Else a
    rectangle lies on pixels as it did (:func:`with_its_pixels`)."""
    if np.hypot(*(_half_sides(exact) - _half_sides(drawn))).sum() < 0.25:
        return *(then + _whole(now - then) for now, then in zip(exact[:2], drawn[:2])), *drawn[2:]
    return with_its_pixels(drawn, exact) if shape == "rect" else tuple(exact)


def _half_sides(box):
    """Half the width and half the height of a box, each as a column (x, y)."""
    _x, _y, width, height, angle = box
    cos_t, sin_t = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return np.array([[cos_t, -sin_t], [sin_t, cos_t]]) * (width / 2, height / 2)


def region_pixels(shape, corners, angle, size):
    """The pixels a region holds of an image of ``size`` [x, y]: the box they
    are in (x1, x2, y1, y2; the ends excluded), and which of the box's pixels
    they are, a mask [x, y]. None when it holds none.

    ``shape`` is "rect" or "ellipse"; ``corners`` (x1, y1, x2, y2) are those
    of its box, before it is turned ``angle`` degrees anticlockwise about its
    middle.
    """
    (centre_x, centre_y), (reach_x, reach_y) = region_reach(shape, corners, angle)
    half_w, half_h = abs(corners[2] - corners[0]) / 2, abs(corners[3] - corners[1]) / 2
    cos_t, sin_t = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    left, right = _between(centre_x - reach_x, centre_x + reach_x, size[0])
    low, high = _between(centre_y - reach_y, centre_y + reach_y, size[1])

    x, y = np.ogrid[left:right, low:high]
    along = (x - centre_x) * cos_t + (y - centre_y) * sin_t  # (the region's own axes)
    across = (y - centre_y) * cos_t - (x - centre_x) * sin_t
    half_w, half_h = half_w + HAIR, half_h + HAIR
    if shape == "ellipse":
        held = (along / half_w) ** 2 + (across / half_h) ** 2 <= 1
    else:
        held = (np.abs(along) <= half_w) & (np.abs(across) <= half_h)
    columns, rows = np.flatnonzero(held.any(axis=1)), np.flatnonzero(held.any(axis=0))
    if not columns.size:
        return None
    first, last, bottom, top = (int(v) for v in (columns[0], columns[-1], rows[0], rows[-1]))
    box = (left + first, left + last + 1, low + bottom, low + top + 1)
    return box, held[first : last + 1, bottom : top + 1]


def statistics(values):
    """The STATISTICS of ``values``, by name, and how many of them are
    measured: a blank pixel (NaN, or the infinity of a ratio) counts for
    nothing. NaN for each when none is."""
    # (as they lie in memory: in rows, those of a large image take ten times as long)
    values = np.asarray(values, dtype=np.float64).ravel(order="K")
    measured = np.isfinite(values)
    count = int(np.count_nonzero(measured))
    if not count:
        return dict.fromkeys(STATISTICS, math.nan), 0
    if count < values.size:
        values = values[measured]
    total, least, most = float(values.sum()), float(values.min()), float(values.max())
    found = (
        least,
        most,
        total / count,
        float(values.std()) if most > least else 0.0,  # (rounding has a little more than that)
        total,
        math.sqrt(float(np.square(values).sum()) / count),
    )
    return dict(zip(STATISTICS, found)), count
