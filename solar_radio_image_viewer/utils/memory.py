"""Memory that was let go of, for the rest of the computer."""

import ctypes
import sys


def give_memory_back():
    """The system has the memory again of what was dropped, which glibc
    keeps for this process: hundreds of megabytes after a dozen images on a
    large screen. (It takes some hundredths of a second.)"""
    trim = getattr(ctypes.CDLL(None), "malloc_trim", None) if sys.platform.startswith("linux") else None
    if trim is not None:
        trim(0)
