"""
Where the names of places on an image stand: next to them, over no other name
and no other place, and with a line to its place where another is as near.
"""

import math
from typing import NamedTuple, Optional

import numpy as np

CLEAR = 8.0  # px round a place that no name covers
# Where a name can stand: this way from its place (degrees from the one it is
# to go) and this far from it (px)
TURNS = np.radians([0, *(turn * side for turn in range(15, 180, 15) for side in (1, -1)), 180])
OFF = 12.0 + 14.0 * np.arange(6)
AS_NEAR = 1.6  # a place up to so many times as far from a name as its own is as near to the eye
ALONG = np.linspace(0, 1, 25)[:, np.newaxis]  # points of a line that are looked at
ENOUGH = 200  # places round one, evenly picked, that say where there are any
# What is bad about a spot, and how bad beside the others: ...
COVERS, ACROSS_A_NAME, ACROSS_A_PLACE = 4.0, 12.0, 2.0  # (each place it covers, or that its line goes over)
LINED, FURTHER = 1.0, 0.3  # (it needs a line, for each step off)


class Spot(NamedTuple):
    """Where a name stands."""

    middle: np.ndarray
    size: np.ndarray  # width and height
    line: Optional[np.ndarray]  # from its place to it: the ends [2, 2]; None: it needs none


def name_spots(names, places, room, unit=1.0):
    """The Spot of each of ``names``: (its width and height, the place it is
    of, the way it is to go from there, which of ``places`` that belongs to), or
    None where there is no room for it. ``places``: [n, 2] of each source.
    ``room``: (x0, y0, x1, y1) that names have. All are in the same pixels, of
    which ``unit`` make one of the screen."""
    room, found = np.asarray(room, dtype=float), []
    # (of places on top of one another one will do)
    cell = unit * CLEAR / 2
    places = [np.unique(np.round(np.asarray(of) / cell), axis=0) * cell for of in places]
    for size, at, way, source in names:
        at, size = np.asarray(at, dtype=float), np.asarray(size, dtype=float)
        others = [of for number, of in enumerate(places) if number != source]
        others, written = np.concatenate(others or [np.empty((0, 2))]), [spot for spot in found if spot is not None]
        inside = (at >= room[:2]).all() and (at <= room[2:]).all()
        found.append(_spot(size, at, way, places[source], others, written, room, unit) if inside else None)
    return found


def _spot(size, at, way, own, others, written, room, unit):
    half, turns = size / 2, math.atan2(way[1], way[0]) + TURNS
    ways = np.stack([np.cos(turns), np.sin(turns)], axis=1)
    reach = size + unit * (OFF[-1] + CLEAR)
    own, others = (of[(np.abs(of - at) <= reach).all(axis=1)] for of in (own, np.unique(others, axis=0)))
    own, others = (of[:: math.ceil(len(of) / ENOUGH) or 1] for of in (own, others))
    lines = [spot.line for spot in written if spot.line is not None]
    in_the_way = np.concatenate([own, others, *(start + (end - start) * ALONG for start, end in lines)])
    best, least = None, math.inf
    for step, off in enumerate(OFF):
        if least <= LINED + FURTHER * step:
            break  # (none further off is better)
        with np.errstate(divide="ignore"):  # (so far that it is clear of the place to one side, or above or below)
            middles = at + ways * ((half + unit * off) / np.abs(ways)).min(axis=1, keepdims=True)
        free = (middles - half >= room[:2]).all(axis=1) & (middles + half <= room[2:]).all(axis=1)
        for spot in written:
            free &= (np.abs(middles - spot.middle) >= half + spot.size / 2).any(axis=1)
        middles = middles[free]
        if not len(middles):
            continue
        each, distance = middles[:, np.newaxis], _apart(at, middles, half)
        lined = (_apart(others, each, half).min(axis=1, initial=np.inf) < AS_NEAR * distance) | (step > 0)
        # The line, from the edge of the place to the box
        ends = np.clip(at, middles - half, middles + half)
        starts = at + (ends - at) * (unit * CLEAR / distance)[:, np.newaxis]
        along = starts[:, np.newaxis] + (ends - starts)[:, np.newaxis] * ALONG
        far = np.abs(along[:, :, np.newaxis] - others).max(axis=3)  # (near enough to how far, and soon done)
        bad = ACROSS_A_PLACE * (far < unit * CLEAR).any(axis=1).sum(axis=1)
        for spot in written:
            bad += ACROSS_A_NAME * (_apart(along, spot.middle, spot.size / 2) < 2 * unit).any(axis=1)
        covered = (_apart(in_the_way, each, half) < unit * CLEAR).sum(axis=1)
        bad = COVERS * covered + np.where(lined, bad + LINED, 0) + FURTHER * step
        if bad.min() < least:
            one = int(np.argmin(bad))
            best, least = Spot(middles[one], size, np.stack([starts[one], ends[one]]) if lined[one] else None), bad[one]
    return best


def _apart(points, middles, half):
    """How far ``points`` [..., 2] are from the boxes round ``middles`` [..., 2]."""
    return np.hypot(*np.moveaxis(np.maximum(np.abs(points - middles) - half, 0), -1, 0))
