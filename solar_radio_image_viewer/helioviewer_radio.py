"""
The image open in the viewer, as the window with the images of the Sun has it:
when it was taken and what it is called, where its field and the region drawn
on it lie on the Sun, and its contours there.

All of that is in true arcsec of Solar X/Y as seen from the Earth, which is
what ``helioviewer_view.Scene`` draws. An image in RA/Dec has it too: each of
its pixels is taken to the Sun by its direction (``layer_geometry.Place``).
"""

import dataclasses
import logging
import math
from datetime import datetime, time
from typing import List, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

MOST_PIXELS = 1024  # along a side of the image that contours are drawn of: more are none on a picture of the Sun
EDGE_POINTS = 9  # on each edge of the field: straight in RA/Dec, it is not quite in Solar X/Y
AROUND = 1.5  # a region is shown with a quarter of its size at each side
LEAST_AROUND = 60.0  # arcsec, the least that is shown round a region


@dataclasses.dataclass(frozen=True)
class Outline:
    """A line on the Sun: a contour, in its layer's colour."""

    points: np.ndarray  # (n, 2), Solar X and Y in true arcsec
    colour: str = "white"
    dashed: bool = False


@dataclasses.dataclass
class OpenImage:
    """What is known of the image open in the viewer. What it cannot say (an
    image without coordinates has no field) is None or empty."""

    name: str = ""  # "110.74 MHz"
    when: Optional[datetime] = None
    kind: str = "radio"  # to a composite: "radio", or already a picture of the Sun, "euv" or "corona"
    field: Optional[np.ndarray] = None  # (n, 2), its edges round
    view: Optional[Tuple[float, float, float, float]] = None  # what holds the part of it in view: x1, y1, x2, y2
    region: Optional[Tuple[float, float, float, float]] = None  # what holds the region drawn on it: x1, y1, x2, y2
    contours: List[Outline] = dataclasses.field(default_factory=list)
    placed: bool = True  # False while nobody has worked out where it lies: the last four are to come


def on_the_sun(place, x, y):
    """Solar X and Y, in arcsec, of the pixels (x, y) of the image that lies at
    ``place``: an array (n, 2)."""
    towards, west, north = np.moveaxis(place.directions(x, y), -1, 0)
    return np.degrees(np.stack([np.arctan2(west, towards), np.arctan2(north, np.hypot(towards, west))], axis=-1)) * 3600


def box_round(points):
    """``(x1, y1, x2, y2)``: the box that holds the finite ones of ``points``."""
    points = points[np.isfinite(points).all(axis=1)]
    return (*points.min(axis=0).tolist(), *points.max(axis=0).tolist())


def _round_edges(x1, y1, x2, y2):
    """Points round the box, the first of them again at the end: (x, y)."""
    along = np.linspace(0, 1, EDGE_POINTS)[:-1]
    x = np.concatenate([x1 + (x2 - x1) * along, np.full(len(along), x2), x2 + (x1 - x2) * along, np.full(len(along), x1), [x1]])
    y = np.concatenate([np.full(len(along), y1), y1 + (y2 - y1) * along, np.full(len(along), y2), y2 + (y1 - y2) * along, [y1]])
    return x, y


def _field_of(place):
    width, height = place.shape
    points = on_the_sun(place, *_round_edges(-0.5, -0.5, width - 0.5, height - 0.5))
    return points if np.isfinite(points).all() else None


def _view_of(pane, place):
    """The part of the image that the pane shows now, zoomed in or not."""
    axes = pane.image_plot.axes
    (x1, x2), (y1, y2) = sorted(axes.get_xlim()), sorted(axes.get_ylim())
    width, height = place.shape
    x1, x2, y1, y2 = max(x1, -0.5), min(x2, width - 0.5), max(y1, -0.5), min(y2, height - 0.5)
    points = on_the_sun(place, *_round_edges(x1, y1, x2, y2))
    return box_round(points) if x2 > x1 and y2 > y1 and np.isfinite(points).any() else None


def _region_of(pane, place):
    region = getattr(pane, "selected_region", None) or next(iter(getattr(pane, "regions", ())), None)
    if region is None or region.away:
        return None
    x1, y1, x2, y2 = region.corners
    points = on_the_sun(place, *_round_edges(x1, y1, x2, y2))
    return box_round(points) if np.isfinite(points).any() else None


def _own_layer(pane):
    """(the settings that the pane draws contours of its own image with, the values it
    has them of): what it has read for them, which is the image itself while a
    difference is shown, or another Stokes product; else the image shown."""
    from .processing.contour_layers import new_contour_layer

    layer = next((layer for layer in pane.contour_layers if layer.get("source") == "same"), None) or new_contour_layer()
    read = layer.get("contour_data")
    return layer, pane.current_image_data if read is None else read


def _contours_of(pane, place):
    """The contours of the image shown, at the levels and in the colours that
    the pane has for them."""
    from contourpy import contour_generator

    from .processing.contour_layers import box_rms, contour_levels, rms_box_of

    layer, data = _own_layer(pane)
    noise = box_rms(data, rms_box_of(layer, pane.current_rms_box)) if layer["level_type"] == "sigma" else None
    every = max(1, math.ceil(max(data.shape) / MOST_PIXELS))
    seen = np.ma.masked_invalid(data[::every, ::every]).T  # (the pane has its images as [x, y])
    draw = contour_generator(z=seen)
    lines = []
    for levels, sign in zip(contour_levels(layer, data, rms=noise), ("pos", "neg")):
        colour, dashed = layer[f"{sign}_color"], layer[f"{sign}_linestyle"] != "-"
        for level in levels:
            for line in draw.lines(level):
                points = on_the_sun(place, line[:, 0] * every, line[:, 1] * every)
                lines.append(Outline(points[np.isfinite(points).all(axis=1)], colour, dashed))
    return [line for line in lines if len(line.points) > 1]


def time_of(pane):
    """When the image of ``pane`` was taken, or None."""
    try:
        when = pane._observation_datetime()
    except Exception as e:
        logger.warning("Could not read the image's time: %s", e)
        return None
    if when is not None and not isinstance(when, datetime):
        when = datetime.combine(when, time())
    return when


def state_of(pane):
    """What the answer of :func:`look_at` depends on: while it is the same, so
    is that."""
    layer, data = _own_layer(pane)
    look = [layer.get(key) for key in (
        "level_type", "pos_levels", "neg_levels", "pos_color", "neg_color", "pos_linestyle", "neg_linestyle", "use_default_rms_region",
        "rms_box",
    )]  # fmt: skip
    if layer["level_type"] == "sigma":
        look.append(tuple(pane.current_rms_box))
    region = getattr(pane, "selected_region", None) or next(iter(getattr(pane, "regions", ())), None)
    axes = pane.image_plot.axes if getattr(pane, "image_plot", None) is not None else None
    view = axes and (axes.get_xlim(), axes.get_ylim())
    return id(pane.current_image_data), id(data), pane.imagename, repr(look), region and (tuple(region.corners), region.away), view


def name_of(pane) -> OpenImage:
    """What can be said at once of the image that is open in ``pane``."""
    found = OpenImage(when=time_of(pane), placed=False)
    try:
        found.name, found.kind = pane.own_name(), pane.image_kind()
    except Exception as e:
        logger.info("What the open image is called is not known: %s", e)
    return found


def look_at(pane) -> OpenImage:
    """All of the :class:`OpenImage` of the image that is open in ``pane``:
    the first time where it lies takes a third of a second."""
    found = name_of(pane)
    found.placed = True
    try:
        place = pane.shown_place()
        if place.shows_the_sun:
            found.field, found.view, found.region = _field_of(place), _view_of(pane, place), _region_of(pane, place)
            if found.kind == "radio":
                found.contours = _contours_of(pane, place)
    except Exception as e:  # (an image without coordinates, or with odd ones: its time will do)
        logger.info("Where the open image lies on the Sun is not known: %s", e)
    return found


def around(box):
    """The part of the Sun shown round the region in ``box``, as such a box."""
    x1, y1, x2, y2 = box
    x, y = (x1 + x2) / 2, (y1 + y2) / 2
    half = max((x2 - x1) * AROUND, (y2 - y1) * AROUND, LEAST_AROUND) / 2
    return x - half, y - half, x + half, y + half
