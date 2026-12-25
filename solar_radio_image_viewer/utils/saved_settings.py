"""
What is saved in the settings, read so that none of it can stop SolarViewer.

PyQt raises for a value that is not of the type asked for. A settings file that
was edited by hand, cut off or written by another version may hold one, and
SolarViewer would not start, and could not say why. Such a value counts as not
chosen.
"""

import math

from PyQt5.QtCore import QSettings


def saved(key, default, settings=None):
    """What is saved for ``key``, of the type of ``default``; ``default`` if
    nothing is, or nothing that can be read as that. ``settings``: others than
    the application's own."""
    if settings is None:
        settings = QSettings("SolarViewer", "SolarViewer")
    if settings.value(key) is None:  # (Qt has a 0 for that, or an empty list)
        return default
    try:
        value = settings.value(key, default, type=type(default))
    except TypeError:
        return default
    if isinstance(value, float) and not math.isfinite(value):
        return default
    return value if isinstance(value, type(default)) else default
