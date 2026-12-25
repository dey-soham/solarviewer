"""
The range of an image's values its colours are spread over: the main
window's and the videos'.
"""

import numpy as np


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
    if mode == "zero_max":
        return 0.0, float(np.nanmax(data))
    if mode == "zero_p99.5":
        # 99.5 percentile avoids hot pixels
        return 0.0, float(np.nanpercentile(data, 99.5))
    if mode == "p1_99":
        return np.nanpercentile(data, 1), np.nanpercentile(data, 99)
    if mode == "p01_999":
        return np.nanpercentile(data, 0.1), np.nanpercentile(data, 99.9)
    if mode == "p5_95":
        return np.nanpercentile(data, 5), np.nanpercentile(data, 95)
    if mode == "median_rms":
        median_val = np.nanmedian(data)
        rms_val = np.sqrt(np.nanmean((data - median_val) ** 2))
        return median_val - 3 * rms_val, median_val + 3 * rms_val
    raise ValueError(f"Unknown range mode: {mode!r}")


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
