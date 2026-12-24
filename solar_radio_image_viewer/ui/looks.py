"""
What an image can look like: the stretches, the colormaps offered first, and
the look of an image that no preset (core/presets.py) is for, which is chosen
in Preferences.
"""

import matplotlib
from PyQt5.QtCore import QSettings

from ..processing.colormaps import ensure_solar_colormaps

# The stretches, with what each does
STRETCHES = {
    "linear": "Linear stretch - no transformation",
    "sqrt": "Square root stretch - enhances faint features",
    "log": "Logarithmic stretch - enhances very faint features",
    "arcsinh": "Arcsinh stretch - similar to log but handles negative values",
    "power": "Power law stretch - adjustable using gamma",
    "zscale": "ZScale stretch - automatic contrast based on image statistics",
    "histeq": "Histogram equalization - enhances contrast by redistributing intensities",
}

# The colormaps offered first; a search finds the others
RADIO_COLORMAPS = (
    "viridis",
    "plasma",
    "inferno",
    "magma",
    "gist_heat",
    "hot",
    "CMRmap",
    "gnuplot2",
    "jet",
    "twilight",
)

GAMMA_MIN, GAMMA_MAX = 0.05, 3.0  # (a power of 0 or less draws nothing)

# The look of an image that no preset is for: (the setting, its value until
# one is chosen)
USUAL_STRETCH = ("display/stretch", "power")
USUAL_CMAP = ("display/colormap", "viridis")
USUAL_GAMMA = ("display/gamma", 1.0)


def usual_look():
    """(stretch, colormap, gamma) of an image that no preset is for."""
    settings = QSettings("SolarViewer", "SolarViewer")
    stretch, cmap = settings.value(*USUAL_STRETCH), settings.value(*USUAL_CMAP)
    if cmap not in matplotlib.colormaps:  # (one of sunpy's, if anything)
        ensure_solar_colormaps()
    return (
        stretch if stretch in STRETCHES else USUAL_STRETCH[1],
        cmap if cmap in matplotlib.colormaps else USUAL_CMAP[1],
        min(max(settings.value(*USUAL_GAMMA, type=float), GAMMA_MIN), GAMMA_MAX),
    )
