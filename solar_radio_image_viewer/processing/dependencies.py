"""
Optional heavy dependencies (CASA, astropy) and their availability flags.

Import ``IA`` and ``CASA_AVAILABLE`` from here rather than importing casatools
directly, so CASA logging is configured once. (Whoever does loads CASA, which
takes a second: in a program that can do without it, only where it is needed.)
``CASA_ERROR`` is why there is no CASA, if there is none: calling ``IA`` then
raises CasaMissing (casa_tasks), which says so. ``NO_CASA`` is that in words
to go after "CASA" or "CASA, which": "is not installed" or "does not load".
"""

import logging

from .. import leave_removed_folder

logger = logging.getLogger(__name__)

# casatools loads its own libsqlite3, which lacks symbols Python's sqlite3
# needs; imported after it, sqlite3 fails, and sunpy with it. CASA itself does
# not need it, so this failing says nothing about CASA.
try:
    import sqlite3  # noqa: F401
except ImportError:
    pass

# Try to import CASA tools (casatasks now run via subprocess)
try:
    # Suppress CASA logging warnings before importing casatools
    import os as _os

    _os.environ["CASA_LOGLEVEL"] = "ERROR"
    _os.environ["CASARC"] = "/dev/null"
    leave_removed_folder()

    from casatools import image as IA

    # Note: casatasks (immath) is now run via subprocess - see run_immath_subprocess()

    # Configure CASA logging to suppress warnings
    try:
        from casatools import logsink

        _casalog = logsink()
        _casalog.setlogfile("/dev/null")  # Redirect CASA logs to null
        _casalog.setglobal(True)
        # Filter out WARN and INFO level messages
        _casalog.filter("ERROR")
    except Exception:
        pass

    CASA_AVAILABLE = True
    CASA_ERROR = NO_CASA = ""
except ImportError as e:
    CASA_AVAILABLE = False
    CASA_ERROR = str(e)
    # (installed, it may lack a library of the system's: OpenSSL on Ubuntu 24.04)
    NO_CASA = "is not installed" if getattr(e, "name", None) == "casatools" else "does not load"

    def IA():
        from .casa_tasks import CasaMissing

        raise CasaMissing(CASA_ERROR)

    logger.warning(
        f"CASA is not installed or does not load ({CASA_ERROR}): FITS images are shown "
        "without coordinates, and CASA images not at all. To install it: "
        "pip install casatools casatasks"
    )

# Why the image shown has no place on the sky: within a sentence, and as one of its own
NO_COORDINATES = (
    "the image has no sky coordinates" if CASA_AVAILABLE else f"coordinates are read with CASA, which {NO_CASA}"
)
NO_SKY = NO_COORDINATES[:1].upper() + NO_COORDINATES[1:]

try:
    import astropy  # noqa: F401

    ASTROPY_AVAILABLE = True
except ImportError as e:
    logger.warning(f"astropy is not installed or does not load ({e}): FITS files cannot be read")
    ASTROPY_AVAILABLE = False
