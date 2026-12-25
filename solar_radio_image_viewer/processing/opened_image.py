"""
An image as a pane has it that opened it, read in a worker process: for a
figure of images that no pane has open (core/unopened.py).

What the window reads of an image it opens, and what it works out from that
before it draws or while it does (the view, the filter, the contours of the
image itself, where the Sun is), is read and worked out here by the same
functions. No Qt here, and nothing of the window.
"""

import logging
import math
from typing import Callable, NamedTuple, Optional

import numpy as np

from .casa_tasks import read_contour_stokes
from .image_data import ImageRead, default_rms_box, read_image
from .image_meta import own_view, sky_shape
from .pictures import _converted, _drawn, _facts, _observed, _read, unreadable
from .planes import Planes, header_of, plane_to_show
from .radial_filter import MODES
from .series_frames import why
from .small_pictures import SmallPicture, _from_canvas, _same_pixels, _summed_up, grid_of, place_shown
from .stokes import missing_planes
from .temp_files import copies_for_now

logger = logging.getLogger(__name__)


class Lines(NamedTuple):
    """A layer of contours of the image itself, as it is read for it."""

    stokes: str
    threshold: float
    box: Optional[tuple]  # the noise is measured in this one, None: the image's own


class Opened(NamedTuple):
    """An image, and all that drawing it takes; or why there is none."""

    path: str
    # What its range is found from (a small_pictures.SmallPicture, without
    # pixels), or why it cannot be shown
    values: SmallPicture
    # The file it was read from: its own, or for a view it is converted to a
    # copy, which is gone by now
    shown: str = ""
    read: Optional[ImageRead] = None
    shape: Optional[tuple] = None  # of the file, whose every n-th pixel is read
    target_size: int = 0  # ...for so many (a pictures.Reading's)
    header: Optional[dict] = None  # of the plane read, None of a CASA image
    native: tuple = (None, None)  # the frame and the unit of the image itself (own_view)
    planes: Planes = Planes()  # what the file holds, and
    plane: int = 0  # which of them it is (a converted copy has no other)
    drawn: Optional[np.ndarray] = None  # what is drawn, where that is not the pixels read
    # What takes the pixels (x, y) of the image on the canvas to its own; None
    # where they are the same ones, or it has no place there
    move: Optional[Callable] = None
    limits: Optional[tuple] = None  # (xlim, ylim) of the part of the sky on the canvas; None: all of it
    sun: Optional[tuple] = None  # as a pictures.Picture has it, and
    globe: Optional[tuple] = None  # this too
    dated: bool = False  # whether it says when it was taken: else the Sun has its usual size
    lines: tuple = ()  # of each Lines asked for: (its pixels, its coordsys record), or why it has none

    @property
    def left_out(self):
        return self.values.left_out


def opened_image(path, reading, look, view, canvas, lines=()):
    """The :class:`Opened` of ``path``, read as ``reading`` (a pictures.Reading)
    says and filtered as ``look`` (a pictures.Look) does. ``view`` (a
    small_pictures.View) is what the canvas shows of its own image, the file
    and the FITS header of which are ``canvas``. It never raises."""
    try:
        wrong = unreadable(path)
        if wrong:
            return Opened(path, SmallPicture(path, **wrong))
        planes, plane = plane_to_show(path, reading.plane, reading.of_planes)
        reading = reading._replace(plane=plane, of_planes=len(planes))
        with copies_for_now(), _converted(path, reading) as (shown, _factor):
            opened = _opened(path, shown, reading, look, view, canvas, lines)
            return opened._replace(planes=planes, plane=plane, native=own_view(path))
    except Exception as e:
        logger.info(f"{path} cannot be shown: {e}")
        return Opened(path, SmallPicture(path, error=why(e)))


def _opened(path, shown, reading, look, view, canvas, lines):
    read = _read(shown, reading, path)
    if read.refused:
        return Opened(path, SmallPicture(path, refused=read.refused))
    header = header_of(dict(read.header), read.planes, read.plane) if read.header is not None else None
    facts, _frame = _facts(path, shown, read, reading.sun or look.radial != "off", reading.grid)
    drawn, unit = _drawn(shown, read, look, facts), facts.unit
    if look.radial != "off":
        unit = MODES[look.radial][1]
    elif drawn is not read.pix:
        unit = f"{unit} less background".strip()
    values = SmallPicture(
        path, None, (0.0, 1.0), *_summed_up(drawn, read.rms_box or reading.rms_box), read.stokes, unit, read.compared
    )
    move, limits = _from_view(shown, read, header or {}, view, canvas)
    return Opened(
        path, values, shown, read, sky_shape(shown) if read.csys_record is not None else None,
        reading.target_size, header,
        drawn=None if drawn is read.pix else drawn,
        move=move, limits=limits,
        sun=facts.sun, globe=facts.globe, dated=_observed(header or {}, read.csys_record) is not None,
        lines=tuple(_read_lines(shown, read, reading, layer) for layer in lines),
    )


def _from_view(path, read, header, view, canvas):
    """The ``move`` and the ``limits`` of an Opened, which show of the image
    what ``view`` shows of its own: the same point in the middle, and as much of
    the sky round it."""
    same = None, (view.xlim, view.ylim)
    if tuple(read.pix.shape) == view.shape and grid_of(header, read.csys_record) == view.grid:
        return same
    if view.sky is None:
        view = view._replace(sky=place_shown(*canvas, max(view.shape)))
    move = _from_canvas(path, read, header, view)
    if move is None:
        return None, None
    if move is _same_pixels:
        return same
    middle = [sum(limits) / 2 for limits in (view.xlim, view.ylim)]
    x, y = move(middle[0] + np.array([0, 1, 0]), middle[1] + np.array([0, 0, 1]))
    # (how many of its pixels are as long as one of the canvas's)
    scale = math.sqrt(abs((x[1] - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (y[1] - y[0])))
    if not (math.isfinite(scale) and scale > 0):
        return None, None
    limits = [
        tuple(float(at + scale * (limit - centre)) for limit in ends)
        for at, centre, ends in zip((x[0], y[0]), middle, (view.xlim, view.ylim))
    ]
    return move, tuple(limits)


def _read_lines(path, read, reading, lines):
    """What the ``lines`` of the image are drawn from, as the window loads it
    (core/contours.py)."""
    try:
        if missing_planes(lines.stokes, read.available):
            raise ValueError(f"its image has only Stokes {', '.join(read.available)}")
        box = tuple(lines.box or default_rms_box(read.pix.shape))
        asked = path, lines.stokes, lines.threshold, box
        if read.csys_record is None:
            return read_image(*asked, 0, None, reading.sun_radius, read.plane).pix, None
        return read_contour_stokes(*asked, reading.target_size, reading.sun_radius, read.plane)
    except Exception as e:
        return str(e) or type(e).__name__
