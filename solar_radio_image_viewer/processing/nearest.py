"""
Which image of a folder goes with the one on screen: the nearest to it in time.

An image that is put on another one, under it or beside it comes from a folder
that has more of its kind: one every 12 s, or two in a second. Which of these is
open says nothing of which belongs there. No Qt here.
"""

import os
from datetime import datetime
from math import isclose
from typing import NamedTuple, Optional

from .companions import HERE, images_in, nearest_like, usual_step


class Nearest(NamedTuple):
    """The image of a folder that is nearest in time to the one on screen."""

    path: str
    time: Optional[datetime] = None  # UTC, naive
    layers: tuple = ()  # what a radio image gives a composite: composite_choices.Open
    step: Optional[float] = None  # the usual time between two such images of the folder, in seconds


def nearest_to(when, path, layers=(), cancelled=None):
    """The :class:`Nearest` to ``when`` (UTC, naive) of the images in the folder of
    ``path`` that are of the same instrument and wavelength, or of the same radio
    frequency. ``layers``: those that the image is, or is shown with, each of which
    is followed by the nearest of its own folder. It reads headers: call it on a
    thread."""
    path = os.path.abspath(path)
    found = nearest_like(path, when, cancelled) or path
    layers = tuple(layer._replace(path=nearest_like(layer.path, when, cancelled) or layer.path) for layer in layers)
    return Nearest(found, HERE.frames([found], cancelled)[0].time, layers, step_beside(found, cancelled))


def step_beside(path, cancelled=None):
    """The usual time in seconds between two images of the folder of ``path`` that
    are of its kind, None for one alone. What is no further away than that from
    another image is as near to it as such an image can be."""
    path = os.path.abspath(path)
    images = images_in(os.path.dirname(path))
    if path not in images:
        return None
    place, most = images.index(path), HERE.most // 2
    frames = HERE.frames(images[max(0, place - most) : place + most], cancelled)
    own = next(frame for frame in frames if frame.path == path)
    alike = [frame for frame in frames if frame.origin == own.origin and _at_one(frame.frequency, own.frequency)]
    return usual_step(frame.time for frame in alike if frame.time is not None and not frame.error)


def _at_one(frequency, other):
    """Whether two images are at one frequency, or both have none."""
    return frequency == other or None not in (frequency, other) and isclose(frequency, other, rel_tol=1e-4)
