"""
The range of an image's values its colours are spread over: the main
window's and the videos'.
"""

import numpy as np

from .regions import statistics
from .rms import noise_box

PERCENTILES = {"p01_999": (0.1, 99.9), "p1_99": (1, 99), "p5_95": (5, 95)}
RULES = "minmax", *PERCENTILES, "above_0", "median_rms"  # what compute_range knows by its name
PICTURE = 1, 99.7  # of what a picture that fills its frame, as those of the EUV do, has above 0
LARGE = 1_000_000  # pixels: from as many on the percentiles are found the quicker way


def _percentiles(data, percents):
    """The ``percents`` of ``data``, as np.nanpercentile has them. To put a
    large image in order takes that a quarter of a second: here it is done
    with the ends alone, which a sample of the pixels says where to begin."""
    data = np.asarray(data)
    if data.size < LARGE:
        return tuple(np.nanpercentile(data, percents))
    data = data.ravel(order="K")
    count = data.size - np.count_nonzero(np.isnan(data))
    sample = data[:: data.size // 100_003]
    found = []
    for percent in percents:
        low = percent < 50
        near = np.nanpercentile(sample, 2 * percent if low else 2 * percent - 100)
        end = data[data <= near] if low else data[data >= near]
        # The place it has among those, between two of them
        place = percent / 100 * (count - 1) - (0 if low else count - end.size)
        below = int(place)
        if not 0 <= place < end.size - 1:  # (the sample misled)
            return tuple(np.nanpercentile(data, percents))
        end.partition((below, below + 1))
        one, next_one = float(end[below]), float(end[below + 1])
        found.append(one + (next_one - one) * (place - below))
    return tuple(found)


def _median(data):
    """np.nanmedian of ``data`` as it lies in memory: in rows, a large image
    takes three times as long."""
    return np.nanmedian(np.asarray(data).ravel(order="K"))


def compute_range(data, mode):
    """Return ``(vmin, vmax)`` for ``data`` using a named range mode.

    ``mode`` may also be a ``(vmin, vmax)`` tuple, which is returned as-is.
    A blank image has none: (NaN, NaN), which ``display_range`` makes (0, 1).
    """
    if isinstance(mode, tuple):
        return mode
    if not np.isfinite(data).any():
        # A blank image (a ratio with nothing above its threshold): no range
        return float("nan"), float("nan")
    if mode == "minmax":
        return float(np.nanmin(data)), float(np.nanmax(data))
    if mode in PERCENTILES:
        return _percentiles(data, PERCENTILES[mode])
    if mode == "above_0":
        # As a composite draws a picture (composite_images.span): averaged down,
        # so that a few hot pixels do not count
        from .resampling import Pyramid

        values = Pyramid(data).smaller(512)[0] if np.ndim(data) == 2 else data  # (some of its values)
        values = values[values > 0]
        return tuple(float(v) for v in np.percentile(values, PICTURE)) if values.size else compute_range(data, "minmax")
    if mode == "median_rms":
        median_val = _median(data)
        rms_val = np.sqrt(np.nanmean((data - median_val) ** 2))
        return median_val - 3 * rms_val, median_val + 3 * rms_val
    raise ValueError(f"Unknown range mode: {mode!r}")


def range_found(data, mode, rms_box):
    """(vmin, vmax) of ``data`` by a compute_range ``mode`` as the window has
    it, and what it was found by: one in σ takes the noise in the ``rms_box``,
    as all else in σ ("box_rms"), or without any there the spread of the whole
    image; one with nothing between its ends is the whole range ("minmax")."""
    if mode == "median_rms":
        box = noise_box(data, rms_box)[0]
        noise = statistics(data[box[0] : box[1], box[2] : box[3]])[0]["RMS"] if box else 0
        if noise:
            median = float(_median(data))
            return median - 3 * noise, median + 3 * noise, "box_rms"
    vmin, vmax = compute_range(data, mode)
    if vmax <= vmin:
        return *compute_range(data, "minmax"), "minmax"
    return vmin, vmax, mode


def about_no_change(vmin, vmax, ratio=False, stretch="linear"):
    """The range ``vmin`` to ``vmax`` of a difference, made to reach as far to
    both sides of no change: about 0, and of a ``ratio`` about 1 (by as large
    a factor on a logarithmic ``stretch``)."""
    if not np.isfinite([vmin, vmax]).all():
        return vmin, vmax
    if not ratio:
        most = max(abs(vmin), abs(vmax))
        return -most, most
    if stretch == "log":
        most = max(vmax, 1 / vmin if vmin > 0 else 1.0, 1.0)
        return 1 / most, most
    most = max(abs(vmin - 1), abs(vmax - 1))
    return 1 - most, 1 + most


def display_range(vmin, vmax):
    """Make ``(vmin, vmax)`` usable as a colour range: finite, with vmax > vmin.

    A constant map (vmin and vmax alike in their first six digits, which is
    as much as the range's fields say) gets a small range centred on its
    value; an all-NaN map (e.g. Lfrac, Vfrac or PANG with everything below
    the threshold) gets (0, 1).
    """
    vmin, vmax = float(vmin), float(vmax)
    if not (np.isfinite(vmin) and np.isfinite(vmax)):
        return 0.0, 1.0
    if vmax - vmin <= 1e-6 * max(abs(vmin), abs(vmax)):
        pad = abs(vmin) * 0.01 if vmin != 0 else 1.0
        return vmin - pad, vmin + pad
    return vmin, vmax
