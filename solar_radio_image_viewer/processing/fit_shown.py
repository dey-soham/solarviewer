"""
The fit of a source, as the process of its own does it that the window starts for
it (tools/fitting.py): CASA's imfit (imfit.py) on the file of the image or, of a
difference or a plane of a cube, on one that is written first. No Qt here.
"""

import json
import os
import pickle

from .fits_io import readable_image_path
from .imfit import run_imfit

FOUND = "found.json"  # in the folder of the process, which goes with it


def fit_shown(image, box, background, stokes, write=None):
    """What imfit finds in the pixels ``box`` of the file ``image`` ("" of its
    ``stokes`` in one that has none), as imfit.py has it, with a constant
    ``background`` under the source or without. ``write`` is what writes that
    file first: a function and its arguments, pickled, in hexadecimal digits."""
    if write is not None:
        function, arguments = pickle.loads(bytes.fromhex(write))
        function(*arguments)
    run_imfit(os.path.abspath(readable_image_path(image)), box, FOUND, background, stokes)
    with open(FOUND, encoding="utf-8") as file:
        return json.load(file)
