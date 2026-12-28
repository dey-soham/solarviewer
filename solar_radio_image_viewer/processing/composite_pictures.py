"""
Finished pictures of composites, made in worker processes: what pictures.py
makes of an image by itself, of an image with others in one picture
(composite.py). :func:`composite_picture` draws with the functions the window
draws with (composite_look.py), so that what passes over its canvas is what it
has once that rests, pixel for pixel: the picture, the contours and the Sun's
limb, the names, the beams and the key.

No Qt here.
"""

import logging
from multiprocessing import parent_process
from typing import NamedTuple, Optional

import numpy as np

from .companions import on_plane, with_own
from .composite import Drawing
from .composite_images import _fits_of, keep_only_used, read_images
from .composite_look import Key, draw_as, draw_marks, draw_over
from .fits_io import still_being_written
from .image_data import downsample_factor
from .image_meta import fits_header, header_time, record_time, utc_time
from .layer_geometry import place_of
from .pictures import (
    axes_at,
    box_of,
    drawn_apart,
    image_at,
    over_image,
    picture_by,
    pixels_in,
    put_image,
    show_view,
)
from .planes import plane_to_show
from .plot_style import clear_figure, font_params
from .sun_artists import boxes_in_the_way

logger = logging.getLogger(__name__)


class Dress(NamedTuple):
    """What the window draws with a composite, and how."""

    dark: bool  # the theme
    kelvin: bool  # the peaks are in K
    limb: bool  # the Sun's, unless an overlay has it
    beams: bool
    size: float  # of the key's text, in points
    columns: int  # of the key beside the image; 0: it is on the image
    room: tuple  # that the key takes at least, and
    corner: Optional[str]  # the one it is in on the image: see composite_look.Key
    moves: bool  # a movie goes on: the key stays in its corner, and no names are beside the contours


def composite_picture(path, reading, look, place, composite, dress, own=None):
    """The pictures.Picture of the image ``path`` with the ``composite`` that is
    drawn in its place or over it, whose images are those it names; ``own``:
    which of them the image before was (companions.with_own). ``reading``,
    ``look`` and ``place`` are as for ``pictures.image_picture``. It is ``whole``
    also where the image has no composite, which the window then says, and where
    the key needs more room than the window has given it: that has to make some
    first."""
    from matplotlib import style

    if composite.colour or any(picture.shown for picture in composite.pictures):
        # (the image itself is not seen: only the key says what its unit is)
        reading = reading._replace(view=(reading.view[0], None))
    try:
        with style.context(["fast", font_params()]):  # (lines are simplified as in the window)
            return picture_by(_picture, path, reading, look, place, composite, dress, own)
    finally:
        if parent_process() is not None:
            keep_only_used()


def _picture(path, shown, factor, reading, look, place, composite, dress, own):
    read, facts = image_at(place, path, shown, reading, look)
    if facts.whole:
        return facts
    try:
        composite, its = with_own(composite, own, path), _place_of(shown, read, facts, reading)
    except ValueError as e:
        logger.info(f"{path} is shown without the composite: {e}")
        return facts._replace(whole=True)
    composite = on_plane(composite, *plane_to_show(path, reading.plane, reading.of_planes))
    when = utc_time(header_time(facts.header)) if facts.header else record_time(facts.csys_record)
    images = read_images(composite, here=True)
    drawing = Drawing(composite, images, its, when, threads=False)
    ax, shown_range, norm = axes_at(place, look.paper), None, None
    if drawing.paints:
        ax.set_facecolor("black")
        image = ax.imshow(np.zeros((1, 1)), aspect="auto")
        draw_as(image, lambda: drawing)
    else:
        image, shown_range = put_image(ax, read, facts, shown, factor, reading, look)
        norm = image.norm
    show_view(ax, facts)

    lines = draw_over(ax, drawing, limb=dress.limb)
    key = Key(
        ax, drawing, dark=dress.dark, kelvin=dress.kelvin, size=dress.size, room=dress.room, corner=dress.corner,
        stays=dress.moves,
    )
    if key.needs_more_than(dress.room, dress.columns):
        return facts._replace(whole=True)
    key.stand(dress.columns)
    marks, figure = draw_marks(ax, drawing, beams=dress.beams, names=not dress.moves), ax.figure
    base, beside = [figure.patch, ax.patch, image], None
    (base if key.columns else marks).extend(key.artists)
    taken = tuple(boxes_in_the_way(ax, figure.canvas.get_renderer()))
    drawn = drawn_apart(figure, base)
    if key.columns:
        rows, columns = pixels_in(key.beside.get_tightbbox(figure.canvas.get_renderer()), drawn.shape)
        beside = rows.start, columns.start, drawn[rows, columns].copy()
    lines, marks = (
        over_image(drawn_apart(figure, sorted(some, key=lambda artist: artist.get_zorder())), place)
        for some in (lines, marks)
    )
    made = facts._replace(
        pixels=drawn[box_of(place)].copy(), range=shown_range, norm=norm, beam=None, facts=drawing.facts,
        lines=lines, marks=marks, taken=taken, key=beside,
        coming=any(one.path and still_being_written(one.path) for one in composite.layers + composite.pictures),
    )
    clear_figure(figure)
    return made


def _place_of(shown, read, facts, reading):
    """The layer_geometry.Place of the image that is drawn, as the window has it
    (ContoursMixin.shown_place)."""
    if facts.header:
        its = place_of(facts.header, path=shown)
    else:  # (of CASA)
        with _fits_of(shown, read.plane) as (source, _plane):
            its = place_of(fits_header(source), path=source)
    return its.every(downsample_factor(its.shape, reading.target_size))
