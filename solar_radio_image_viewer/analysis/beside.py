"""
The images at other frequencies: a pipeline writes each frequency into a
folder of its own, named for it (FREQ_110.74MHz), side by side.
"""

import fnmatch
import os
from typing import NamedTuple

from ..processing.companions import frequency_folders, images_in, name_frequency


class Beside(NamedTuple):
    """The folders of several frequencies beside each other."""

    folders: tuple
    files: tuple  # the images in them


def look_beside(folder, pattern):
    """The Beside that ``folder`` is one of, with the images there that match
    the glob ``pattern``; None if it is not named for a frequency, or alone.
    It waits for the disk: call it on a thread."""
    if name_frequency(folder) is None:
        return None
    found = {}
    for _mhz, one in frequency_folders(os.path.dirname(folder)):
        images = [image for image in images_in(one) if fnmatch.fnmatch(os.path.basename(image), pattern)]
        if images:
            found[one] = images
    if len(found) < 2 or folder not in found:
        return None
    return Beside(tuple(sorted(found)), tuple(sorted(image for images in found.values() for image in images)))
