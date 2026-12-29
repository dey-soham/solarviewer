"""
An image as a pane has it that opened it, read in a worker process: for a
figure of images that no pane has open (core/unopened.py).

What the window reads of an image it opens, and what it works out from that
before it draws or while it does (the filter, the contours of the image itself,
where the Sun is), is read and worked out here by the same functions. No Qt
here, and nothing of the window.
"""

import logging
import math
from typing import NamedTuple, Optional

import numpy as np

from .casa_tasks import read_contour_stokes
from .image_data import ImageRead, default_rms_box, downsample_factor, read_image
from .image_meta import header_of_record, own_view, sky_shape
from .layer_geometry import Place
from .pictures import _converted, _drawn, _facts, _observed, _read, unreadable
from .planes import Planes, header_of, plane_to_show
from .radial_filter import MODES
from .series_frames import why
from .sky_view import limits_for, marks_map
from .small_pictures import SmallPicture, _exported, _summed_up
from .stokes import missing_planes
from .temp_files import copies_for_now
from .workers import reason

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
    # Of an image thinned out more than the pane would: finer pixels of the part
    # on the canvas, as they are drawn [y, x], and their extent in those read
    closer: Optional[tuple] = None
    header: Optional[dict] = None  # of the plane read, None of a CASA image
    native: tuple = (None, None)  # the frame and the unit of the image itself (own_view)
    planes: Planes = Planes()  # what the file holds, and
    plane: int = 0  # which of them it is (a converted copy has no other)
    drawn: Optional[np.ndarray] = None  # what is drawn, where that is not the pixels read
    sun: Optional[tuple] = None  # as a pictures.Picture has it, and
    globe: Optional[tuple] = None  # this too
    dated: bool = False  # whether it says when it was taken: else the Sun has its usual size
    lines: tuple = ()  # of each Lines asked for: (its pixels, its coordsys record), or why it has none

    @property
    def left_out(self):
        return self.values.left_out


def opened_image(path, reading, size, look, view, lines=()):
    """The :class:`Opened` of ``path``, read as ``reading`` (a pictures.Reading)
    says, but for no more than ``size`` pixels a side, and filtered as ``look``
    (a pictures.Look) does. ``view`` (a sky_view.KeptView) is what the pane goes
    on with from its own image to this one. It never raises."""
    try:
        wrong = unreadable(path)
        if wrong:
            return Opened(path, SmallPicture(path, **wrong))
        planes, plane = plane_to_show(path, reading.plane, reading.of_planes)
        reading = reading._replace(plane=plane, of_planes=len(planes))
        with copies_for_now(), _converted(path, reading) as (shown, _factor):
            fewer = reading._replace(target_size=min(reading.target_size or size, size))
            opened = _opened(path, shown, fewer, look, view, lines)
            if opened.shape is not None and downsample_factor(opened.shape, size) > 1 and not reading.target_size:
                opened = _by_all_pixels(path, shown, reading, size, look, view, opened)
            return opened._replace(planes=planes, plane=plane, native=own_view(path))
    except Exception as e:
        logger.info(f"{path} cannot be shown: {e}")
        return Opened(path, SmallPicture(path, error=why(e)))


def _opened(path, shown, reading, look, view, lines):
    read = _read(shown, reading, path)
    if read.refused:
        return Opened(path, SmallPicture(path, refused=read.refused))
    header = header_of(dict(read.header), read.planes, read.plane) if read.header is not None else None
    facts, _frame = _facts(path, shown, read, reading.sun or look.radial != "off", reading.grid)
    drawn, unit = _drawn(shown, read, _centred(look, view, shown, read), facts), facts.unit
    if look.radial != "off":
        unit = MODES[look.radial][1]
    elif drawn is not read.pix:
        unit = f"{unit} less background".strip()
    values = SmallPicture(
        path, None, (0.0, 1.0), *_summed_up(drawn, read.rms_box or reading.rms_box), read.stokes, unit, read.compared
    )
    return Opened(
        path, values, shown, read, sky_shape(shown) if read.csys_record is not None else None,
        reading.target_size, header=header,
        drawn=None if drawn is read.pix else drawn,
        sun=facts.sun, globe=facts.globe, dated=_observed(header or {}, read.csys_record) is not None,
        lines=tuple(_read_lines(shown, read, reading, layer) for layer in lines),
    )


def _by_all_pixels(path, shown, reading, size, look, view, opened):
    """``opened``, which has every n-th pixel of an image with more than ``size``
    a side, with what goes by all of them: its ``values``, and what is ``closer``,
    if there are finer pixels among no more than ``size``."""
    read = _read(shown, reading, path)
    facts, _frame = _facts(path, shown, read, look.radial != "off", "")
    drawn = _drawn(shown, read, _centred(look, view, shown, read), facts)
    sample, for_zscale, noise = _summed_up(drawn, read.rms_box or reading.rms_box)
    step, limits = downsample_factor(opened.shape, size), limits_for(view, *_place(shown, read))
    opened = opened._replace(values=opened.values._replace(sample=sample, for_zscale=for_zscale, noise=noise))
    if limits is None:
        return opened
    parts = [
        (max(0, math.floor(min(ends))), min(side, math.ceil(max(ends)) + 1)) for ends, side in zip(limits, opened.shape)
    ]
    every = downsample_factor([end - start for start, end in parts], size)
    if every == step or any(start >= end for start, end in parts):  # (none, or it is beside the canvas)
        return opened
    pixels = np.ascontiguousarray(drawn[tuple(slice(start, end, every) for start, end in parts)].T)
    extent = [
        (start + (at - 0.5) * every) / step
        for (start, _end), count in zip(parts, reversed(pixels.shape)) for at in (0, count)
    ]
    return opened._replace(closer=(pixels, tuple(extent)))


def _place(path, read):
    """What limits_for and marks_map ask of the image ``read``: the shape of its
    pixels, their 2D WCS (None without coordinates) and its header."""
    from ..coordinates.sky_grid import sky_wcs

    shape, header, wcs = tuple(read.pix.shape), dict(read.header or {}), None
    if read.csys_record is not None:
        try:
            whole = Place(sky_wcs(header or _exported(path)), "", sky_shape(path))
            wcs = whole.every(downsample_factor(whole.shape, max(shape))).wcs
        except ValueError as e:
            logger.info(f"No coordinates of {path}: {e}")
    return shape, wcs, header or header_of_record(read.csys_record)


def _centred(look, view, path, read):
    """``look``, with the filter round the middle that the user gave the Sun on the
    pane's image: at its Solar X and Y, as the pane goes on with it (core/marks.py)."""
    if not look.centre:
        return look
    try:
        move = marks_map(view._replace(still=False), *_place(path, read), on_surface=False)
        there = look.centre if move is None else tuple(float(at[0]) for at in move(*([at] for at in look.centre)))
    except ValueError as e:
        logger.info(f"It is not known where the Sun is put on {path}: {e}")
        return look
    return look._replace(centre=there if all(map(math.isfinite, there)) else None)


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
        return reason(e, path)
