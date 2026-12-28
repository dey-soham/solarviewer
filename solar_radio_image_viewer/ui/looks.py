"""
What an image can look like: the colormaps offered first, and the look of an
image that no preset (core/presets.py) is for, which is chosen in Preferences.
"""

import matplotlib

from ..processing.colormaps import DIVERGING, ensure_solar_colormaps
from ..processing.ranges import RULES
from ..utils.saved_settings import saved
from .stretch_combo import STRETCHES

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
# ... and for a difference, of which grey is the custom
DIFFERENCE_COLORMAPS = (DIVERGING, "gray", "RdBu_r", "PuOr_r", "PiYG_r", "seismic")

GAMMA_MIN, GAMMA_MAX = 0.05, 3.0  # (a power of 0 or less draws nothing)

# The look of an image that no preset is for: (the setting, its value until
# one is chosen)
USUAL_STRETCH = ("display/stretch", "power")
USUAL_CMAP = ("display/colormap", "viridis")
USUAL_GAMMA = ("display/gamma", 1.0)
USUAL_RANGE = ("display/range", "minmax")  # (a rule of processing.ranges.compute_range)
# Whether large images open at a lower resolution
LOWER_RESOLUTION = ("display/lower_resolution", False)
# The colormap of differences: the one last chosen for one
DIFFERENCE_CMAP = ("display/difference_colormap", DIVERGING)
# ... and the rule (of processing.ranges.compute_range) for the range they open
# in: from its minimum to its maximum, a few pixels that changed much, hot ones
# perhaps, would leave the rest without any colour
DIFFERENCE_RANGE = "p01_999"


def usual_look():
    """(stretch, colormap, gamma) of an image that no preset is for."""
    stretch = saved(*USUAL_STRETCH)
    stretch, gamma = as_shown(
        stretch if stretch in STRETCHES else USUAL_STRETCH[1], min(max(saved(*USUAL_GAMMA), GAMMA_MIN), GAMMA_MAX)
    )
    return stretch, _colormap(USUAL_CMAP), gamma


def usual_rule():
    """The rule for the range of an image that no preset is for."""
    rule = saved(*USUAL_RANGE)
    return rule if rule in RULES else USUAL_RANGE[1]


def as_shown(stretch, gamma):
    """(stretch, gamma) as the controls have them: Linear is Power with a gamma
    of 1, and goes by that name."""
    if stretch == "linear" or (stretch == "power" and gamma == 1):
        return "linear", 1.0
    return stretch, gamma


def difference_look(ratio=False):
    """(stretch, colormap, gamma) a difference opens with. A ratio's scale is
    logarithmic: twice as much and half as much are as far from no change."""
    return "log" if ratio else "linear", _colormap(DIFFERENCE_CMAP), 1.0


def _colormap(setting):
    """The colormap a setting has, or its value until one is chosen."""
    cmap = saved(*setting)
    if cmap not in matplotlib.colormaps:  # (one of sunpy's, if anything)
        ensure_solar_colormaps()
    return cmap if cmap in matplotlib.colormaps else setting[1]
