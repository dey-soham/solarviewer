"""
The colormaps that Matplotlib does not have itself: one for differences, and
the solar ones (sdoaia171, soholasco2, goes-rsuvi94, ...) from sunpy.

Importing ``sunpy.visualization.colormaps`` registers them with matplotlib but
takes about a second (it pulls in sunpy's coordinates and pandas), so it is
done on first use, or in the background once the main window is shown,
instead of at startup.
"""

import threading

import matplotlib
from matplotlib.colors import LinearSegmentedColormap

# For what lies about zero: blue below, orange above, and no change a grey
# that neither theme makes glare (the white, or black, middle of Matplotlib's
# own does in one of them)
DIVERGING = "diverging"
matplotlib.colormaps.register(
    LinearSegmentedColormap.from_list(DIVERGING, [
        "#cdeaf6", "#9adcfb", "#6bcafe", "#3bb7fe", "#00a3fb", "#008ff2", "#0d7cdf", "#356dbc", "#636363",
        "#b6442b", "#d54200", "#e75500", "#f27000", "#f78e2f", "#f7ac62", "#f6c894", "#f3e2cb",
    ], 512),
    force=True,
)  # fmt: skip

_lock = threading.Lock()
_loaded = False


def ensure_solar_colormaps():
    """Register sunpy's solar colormaps with matplotlib (only the first call
    does any work). Returns False if sunpy is not available."""
    global _loaded
    if _loaded:
        return True
    with _lock:
        if not _loaded:
            try:
                import sunpy.visualization.colormaps  # noqa: F401  (registers)
            except ImportError:
                return False
            _loaded = True
    return True


def named_or_grey(name):
    """The colormap ``name``, "" for none: grey where there is none. The first
    solar one waits until they are all there."""
    if name and name not in matplotlib.colormaps:
        ensure_solar_colormaps()
    return matplotlib.colormaps[name if name in matplotlib.colormaps else "gray"]
