"""
Finished pictures of images, made in worker processes.

The main window takes a fraction of a second to load and draw an image. Where
images come and go faster than that (a series played, a key held, the timeline
dragged along), and for the small ones of a list, it shows pictures made here:
:func:`image_picture` reads an image as the window reads a new one, colours
and draws it as the window would, in the same place on the figure, pixel for
pixel, and sends back the pixels, with what else is needed to name the image
and to put its beam and the Sun's disk on it.

No Qt here, and nothing of the window: this runs in processes of their own
(``series_pool.submit``). The window has only the names of it (Place, Look...),
before it opens: astropy's times and places, 0.5 s, are loaded when used.
"""

import logging
import math
import os
import tempfile
from contextlib import contextmanager
from typing import NamedTuple, Optional, Union

import numpy as np

from ..coordinates.sun_globe import globe_seen, meridian_zero, no_frame, sun_radius
from ..utils.reasons import cannot_be_read
from .display_resolution import draw_at_screen_resolution
from .fits_io import SPECTRUM, fits_kind, still_being_written
from .image_data import default_rms_box, read_background, read_new_image
from .image_meta import (
    beam_in_pixels,
    casa_obs_time,
    coordsys_from_record,
    header_frame,
    pixel_scales_deg,
    pixel_steps,
    sky_shape,
)
from .image_parts import write_plane
from .maps import beam_arcsec, convert_unit
from .norms import difference_norm, stretch_norm
from .planes import Planes, header_of, plane_to_show
from .plot_style import USUAL_DIAMETER, clear_figure
from .ranges import about_no_change, display_range, range_found
from .series_frames import why
from .sky_view import nearby_size
from .stokes import SUN_RADIUS_ARCMIN, product_unit, uses_rms
from .temp_files import copies_for_now, session_id

logger = logging.getLogger(__name__)


class Reading(NamedTuple):
    """How an image is read: as ``image_data.read_new_image`` is asked to."""

    stokes: str = "I"
    threshold: float = 10.0  # of the ratios, times the noise
    # Where that is measured, (x1, x2, y1, y2): a new image's own box, if this
    # is another (given, it spares reading the image twice)
    rms_box: tuple = (0, 200, 0, 130)
    target_size: int = 0  # downsampled to about this many pixels, 0: not
    sun_radius: float = SUN_RADIUS_ARCMIN  # arcmin round the Sun the ratios are given in
    # The view it is converted to: ("solar" or "radec", "k" or "jy"), None for
    # what stays as the file has it
    view: tuple = (None, None)
    sun: bool = False  # whether to find the Sun on it, which takes as long as reading it
    grid: str = ""  # ...and its globe, for a solar grid in this frame: "stonyhurst" or "carrington"
    # Of a cube the plane of this number, one of so many: of an image with
    # another number of them the first
    plane: int = 0
    of_planes: int = 1
    against: Optional[tuple] = None  # what it is shown less, a differences.Against; None: itself


class Look(NamedTuple):
    """How it is coloured."""

    cmap: str = "viridis"
    stretch: str = "linear"
    gamma: float = 1.0
    range: Union[str, tuple] = "minmax"  # (vmin, vmax), or a way to find them: compute_range's,
    in_view: bool = False  # in the image as it is shown converted, not in the file as it is
    radial: str = "off"  # the radial filter (processing/radial_filter.py)
    centre: Optional[tuple] = None  # what its rings are round, in pixels; None: the Sun (Reading.sun)
    subtract: bool = False  # less the background plane the file carries
    # What is behind the image: the colours of the figure, of the axes and of
    # the line round them, and that line's width
    paper: tuple = ("white", "white", "none", 0)


class Place(NamedTuple):
    """Where on the figure it is, and which part of it is shown."""

    size: tuple  # the figure's, in inches
    dpi: float
    pixels: tuple  # those of its canvas, (columns, rows), as the canvas counts them: see whole_pixels
    box: tuple  # of the axes: left, bottom, right and top, as parts of the figure
    xlim: Optional[tuple] = None  # None: the whole image
    ylim: Optional[tuple] = None
    # What the limits are of: an image of another shape, or in another sky
    # frame ("solar", "radec", "" for none; None: it does not matter), is not
    # drawn there
    shape: Optional[tuple] = None
    frame: Optional[str] = None
    # The view is of an image turned to another sky frame, whose size changes
    # a little from one to the next: they are shown about their middles
    turned: bool = False
    # The limits are counted from the Sun's middle, with which the view goes
    # from image to image (sky_view.goes_with_the_sun)
    sun: bool = False


class Picture(NamedTuple):
    """An image as it is on the screen, or why it is not."""

    path: str
    pixels: Optional[np.ndarray] = None  # [row, column, RGBA] in the pixel_box of its place
    place: Optional[Place] = None
    range: Optional[tuple] = None  # (vmin, vmax), as it is drawn
    norm: object = None  # the scale it is drawn in, for its colorbar
    # Of the image: what names it, its beam, and the Sun on it
    header: dict = {}  # of a FITS file, else {}
    csys_record: Optional[dict] = None
    stokes: str = "I"  # the product shown (Stokes I where the one asked for is missing)
    unit: str = ""  # of its values
    planes: Planes = Planes()  # what a cube holds, and
    plane: int = 0  # which of them it is
    compared: Optional[tuple] = None  # of a difference: what it is of, a differences.Compared
    beam: Optional[tuple] = None  # width, height (pixels) and angle of its ellipse
    sun: Optional[tuple] = None  # x, y and radius in pixels, where asked for and known
    # What its solar grid is of, where asked for and known: the globe
    # (sun_globe.Globe), the Sun's axes on an RA/Dec image's sky (None on one
    # in Solar X/Y), and the longitude the grid has for Stonyhurst's 0
    globe: Optional[tuple] = None
    shift: tuple = (0, 0)  # how far its pixels lie from those of the place's limits
    shape: tuple = ()  # how many the image has along x and y, as it was read
    # Of a composite (composite_pictures.py): how it is drawn, a composite_rules.Facts;
    # over the image its contours, and over all else there its names, its beams and
    # the key, as over_image has them; the boxes of these on the figure, where nothing
    # else is to be written; the key beside the image: (row, column, its pixels) there
    facts: Optional[tuple] = None
    lines: Optional[tuple] = None
    marks: Optional[tuple] = None
    taken: tuple = ()
    key: Optional[tuple] = None
    # There is no picture: the window has to draw the image itself (it is not
    # one for this Place)
    whole: bool = False
    refused: str = ""  # ...as there is no difference to show, and why
    error: str = ""  # there is no picture: why the image is passed over
    coming: bool = False  # ...for now: the file is still being written

    @property
    def left_out(self):
        """Why a movie goes on without it, "" if it does not."""
        return self.error or self.refused


def image_picture(path, reading, look, place):
    """The :class:`Picture` of the image ``path``, read as ``reading`` says and
    drawn in ``look`` at ``place``. It never raises: ``error`` says what is
    wrong with an image that cannot be shown."""
    return picture_by(_picture, path, reading, look, place)


def picture_by(draw, path, reading, *how):
    """The :class:`Picture` of the image ``path`` that ``draw(path, shown, factor,
    reading, *how)`` makes: of ``shown``, the image itself or, for a view it is
    converted to, a copy whose values are ``factor`` times its own."""
    try:
        wrong = unreadable(path)
        if wrong:
            return Picture(path, **wrong)
        planes, plane = plane_to_show(path, reading.plane, reading.of_planes)
        reading = reading._replace(plane=plane, of_planes=len(planes))
        with copies_for_now(), _converted(path, reading) as (shown, factor):
            return draw(path, shown, factor, reading, *how)._replace(planes=planes, plane=plane)
    except Exception as e:
        logger.info(f"No picture of {path}: {e}")
        return Picture(path, error=why(e))


def unreadable(path):
    """Why the file ``path`` has no picture, as the fields of a Picture that
    say so; {} if it can have one."""
    if lost := cannot_be_read(path):
        return {"error": lost}
    if still_being_written(path):
        return {"error": "it is still being written", "coming": True}
    if fits_kind(path) == SPECTRUM:
        return {"error": "it is a dynamic spectrum"}
    return {}


def _picture(path, shown, factor, reading, look, place):
    read, facts = image_at(place, path, shown, reading, look)
    if facts.whole:
        return facts
    ax = axes_at(place, look.paper)
    image, shown_range = put_image(ax, read, facts, shown, factor, reading, look)
    show_view(ax, facts)
    pixels = drawn_apart(ax.figure, (ax.figure.patch, ax.patch, image))
    made = facts._replace(pixels=pixels[box_of(place)].copy(), range=shown_range, norm=image.norm)
    clear_figure(ax.figure)  # (or the images before would stay in this process for a while: half a GB of large ones)
    return made


def image_at(place, path, shown, reading, look):
    """(the ImageRead of ``shown``, its Picture without the pixels) of the image
    ``path`` for ``place``: ``whole``, if it is not one for that."""
    read = _read(shown, reading, path)
    if read.refused:
        return read, Picture(path, whole=True, refused=read.refused)
    facts, frame = _facts(path, shown, read, reading.sun or look.radial != "off", reading.grid)
    shift = _shift(read, facts.header, place) if place.frame in (None, frame) else None
    if shift is None:
        return read, facts._replace(whole=True)
    return read, facts._replace(place=place, shift=shift, shape=tuple(read.pix.shape))


def _shift(read, header, place):
    """How far the pixels of the image ``read`` with the ``header`` lie from
    those of the limits of ``place`` (as sky_view's limits_for has it), or None
    if it is no view of it."""
    from .series_measure import _Sky

    shape = read.pix.shape
    if place.shape is None:
        return 0, 0
    if tuple(shape) != tuple(place.shape) and not (place.turned and nearby_size(place, shape)):
        return None
    if place.sun:
        middle = _Sky(read.csys_record, header).pixel(0.0, 0.0)
        return middle if all(map(math.isfinite, middle)) else None
    return tuple((new - old) / 2 for new, old in zip(shape, place.shape))


def _read(shown, reading, path):
    """The ImageRead of ``shown``: of the image ``path``, or of a converted
    copy of the plane that is to be shown."""
    plane, against = reading.plane, reading.against
    if shown != path:
        against = against and against._replace(source=(path, plane))
        plane = 0
    return read_new_image(
        shown, reading.stokes, reading.threshold, tuple(reading.rms_box), reading.target_size,
        "I", reading.sun_radius, plane, against=against,
    )


@contextmanager
def _converted(path, reading):
    """The image ``path`` in the view asked for, and what its values were
    multiplied by: itself, or a temporary copy of it, turned first and then
    given its unit, as the window makes it (tools/converted_view.py). Of a
    cube the copy holds the plane to be shown alone."""
    frame, unit = reading.view
    if frame is None and unit is None:
        yield path, 1
        return
    from ..coordinates import helioprojective

    # (named as the window's are, for what a killed process leaves behind)
    with tempfile.TemporaryDirectory(prefix=f"solarviewer_hpc_temp_{session_id()}_") as folder:
        shown, factor, of = path, 1, reading.plane if reading.of_planes > 1 else None
        if frame is not None:
            turned = os.path.join(folder, "turned.fits")
            turn = (
                helioprojective.convert_and_save_hpc_all_stokes if frame == "solar"
                else helioprojective.convert_hpc_to_radec
            )
            turn(shown, turned, plane=of)
            shown = turned
        elif of is not None:
            shown = os.path.join(folder, "plane.fits")
            write_plane(path, shown, of)
        if unit is not None:
            scaled = os.path.join(folder, "scaled.fits")
            # (all the planes of a cube are multiplied by one factor)
            factor = convert_unit(shown, scaled, "K" if unit == "k" else "Jy/beam", None if of is None else path)
            shown = scaled
        yield shown, factor


# ---------------------------------------------------------------------------
# What is known of the image
# ---------------------------------------------------------------------------


def _facts(path, shown, read, with_sun, grid):
    """The Picture of the image ``read`` from ``shown``, without its pixels,
    and the image's sky frame, as a Place has it."""
    from .series_measure import _Sky

    header = header_of(dict(read.header), read.planes, read.plane) if read.header is not None else {}
    unit = header.get("BUNIT") if header else getattr(read.info, "brightness_unit", "")
    facts = Picture(
        path, header=header, csys_record=read.csys_record, stokes=read.stokes, compared=read.compared,
        unit="" if _is_ratio(read.compared) else product_unit(read.stokes, unit),
    )
    if read.csys_record is None:
        return facts._replace(beam=_beam(read.psf, np.diag([-1, 1]) / 3600)), ""
    sky = _Sky(read.csys_record, header)
    scale = pixel_scales_deg(sky.csys)[0]
    sun, globe = _sun(shown, header, sky, scale, grid) if with_sun or grid else (None, None)
    facts = facts._replace(beam=_beam(read.psf, pixel_steps(sky.csys), sky.solar), sun=sun, globe=globe)
    return facts, header_frame(header) if header else "solar" if sky.solar else "radec"


def _beam(psf, steps, solar=False):
    """The beam's ellipse, as the window draws it: (width, height, angle)."""
    if not psf or "major" not in psf:
        return None
    major, minor = beam_arcsec(psf)
    angle = psf["positionangle"]["value"]
    angle = float(angle[0] if isinstance(angle, list) else angle)
    return beam_in_pixels(float(major) / 3600, float(minor) / 3600, angle, steps, solar)


def _sun(path, header, sky, scale, grid):
    """(the Sun on the image, its globe), as a Picture has them; None for what
    is not known (as tools/solar_disk.py has it for the image shown)."""
    try:
        record = sky.csys.torecord()
        when = _observed(header, record)
        if sky.solar:
            lon, lat, axes = 0.0, 0.0, None
        else:
            from ..coordinates.observer import day_alone
            from ..coordinates.sun_seen import axes_of, sun_seen

            # (the Sun moves by a degree in a day)
            timed = when is not None and not day_alone(header)
            seen = sun_seen(path, header, record, when.to_datetime()) if timed else None
            if seen is None:
                return None, None
            lon, lat, axes = seen.ra, seen.dec, axes_of(seen)
        x, y = sky.pixel(lon, lat)
        if not (math.isfinite(x) and math.isfinite(y)):
            return None, None
        if when is None:
            return (x, y, USUAL_DIAMETER / 120 / scale), None
        globe = None
        if grid and not no_frame(grid, header):
            globe = globe_seen(header, when)
            globe = globe, axes, meridian_zero(globe, when) if grid == "carrington" else 0.0
        return (x, y, sun_radius(header, when) / scale), globe
    except Exception as e:
        logger.info(f"The Sun on {path}: {e}")
        return None, None


def _observed(header, record):
    """When the image was observed (a Time; the start of the day if it gives
    the day alone), or None if it does not say or that cannot be read."""
    from ..coordinates.observer import observed_at

    try:
        when = observed_at(header)
    except ValueError:
        return None
    return casa_obs_time(record) if when is None else when


# ---------------------------------------------------------------------------
# Drawing it
# ---------------------------------------------------------------------------


def _drawn(path, read, look, facts):
    """The values drawn: the image's, less its background and filtered if the
    look says so (the window's display_data)."""
    data = read.pix
    if look.subtract and str(facts.header.get("BKGEXT") or "").strip():
        step = max(1, round(sky_shape(path)[0] / data.shape[0])) if read.info is not None else 1
        plane = read_background(path, step)
        if plane is not None and plane.shape == data.shape:
            data = (data - plane).astype(np.float32)
    if look.radial != "off":
        from .radial_filter import apply

        data = apply(data, look.radial, _centre(data.shape, look, facts))
    return data


def _centre(shape, look, facts):
    """What the radial filter's rings are round (the window's _radial_centre)."""
    middle = (shape[0] - 1) / 2, (shape[1] - 1) / 2
    sun = look.centre or (facts.sun and facts.sun[:2])
    if sun and math.dist(sun, middle) < 3 * math.hypot(*shape):  # (false of NaN)
        return sun
    if facts.csys_record is None:
        return middle
    x, y = (float(v) for v in coordsys_from_record(facts.csys_record).referencepixel()["numeric"][:2])
    return (x, y) if 0 <= x < shape[0] and 0 <= y < shape[1] else middle


def whole_pixels(figure):
    """(columns, rows) of the canvas of a ``figure``: its size in inches times
    the dots per inch, cut to whole numbers."""
    return figure.canvas.get_width_height(physical=True)


def pixel_box(place):
    """The figure's pixels a picture for ``place`` covers: the first and last
    column, the first and last row (the lasts excluded, rows from the top)."""
    width, height = (side * place.dpi for side in place.size)
    (columns, rows), (left, bottom, right, top) = place.pixels, place.box
    return (
        max(0, math.floor(left * width)), min(columns, math.ceil(right * width)),
        max(0, rows - math.ceil(top * height)), min(rows, rows - math.floor(bottom * height)),
    )


def _is_ratio(compared):
    return compared is not None and compared.kind == "ratio"


def _range(data, look, rms_box, compared):
    """The range ``data`` is drawn in: the one ``look`` has, or finds (as
    PresetsMixin.range_by does). That of a difference (``compared``) reaches
    as far to both sides of no change."""
    low, high = look.range if isinstance(look.range, tuple) else range_found(data, look.range, rms_box)[:2]
    if compared is not None and isinstance(look.range, str):
        low, high = about_no_change(low, high, _is_ratio(compared), look.stretch)
    return display_range(low, high)


def axes_at(place, paper):
    """The axes of a figure like the window's at ``place``, with nothing on
    them; ``paper`` as a Look has it."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.transforms import Bbox

    figure = Figure(figsize=place.size, dpi=place.dpi, facecolor=paper[0])
    FigureCanvasAgg(figure)
    ax = figure.add_axes(Bbox.from_extents(place.box))
    ax.patch.set(facecolor=paper[1], edgecolor=paper[2], linewidth=paper[3])
    return ax


def put_image(ax, read, facts, shown, factor, reading, look):
    """Have the image on ``ax`` as the window draws it. Returns it (an
    AxesImage) and the range (vmin, vmax) it is in."""
    from matplotlib.path import Path

    path, compared = facts.path, read.compared
    # The noise is measured where the window does: in another image where it usually
    # is (a box moved by hand is of the image shown, and in the pixels of its view)
    box = reading.rms_box if look.in_view else default_rms_box(read.pix.shape)
    if isinstance(look.range, str) and shown != path and not look.in_view:
        # The window finds the range in the file as it is, then converts it
        own = _read(path, reading, path).pix
        low, high = _range(own, look, default_rms_box(own.shape), compared)
        if not (uses_rms(read.stokes) or _is_ratio(compared)):
            low, high = low * factor, high * factor
        look = look._replace(range=(low, high))
    data = _drawn(shown, read, look, facts)
    vmin, vmax = _range(data, look, box, compared)
    _know(look.cmap)
    norm = look.stretch, vmin, vmax, look.gamma, data
    norm = stretch_norm(*norm) if compared is None else difference_norm(*norm, _is_ratio(compared))
    image = ax.imshow(
        data.T, origin="lower", cmap=look.cmap, norm=norm, interpolation="nearest", aspect="auto"
    )
    draw_at_screen_resolution(image)
    # Cut off at a path, as the window's: at a box Matplotlib 3.10 draws a
    # column more at the edge
    image.set_clip_path(Path([(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)]), ax.transAxes)
    return image, (vmin, vmax)


def show_view(ax, facts):
    """``ax`` shows the part of the image of ``facts`` that its place says."""
    place, shift = facts.place, facts.shift
    if place.xlim is not None:
        ax.set_xlim([limit + shift[0] for limit in place.xlim])
        ax.set_ylim([limit + shift[1] for limit in place.ylim])


def renderer_apart(figure):
    """To draw on a canvas like that of the ``figure`` with nothing on it. The
    labels with raised letters (hours, minutes) that were worked out for its
    own canvas are not worked out again: that takes as long as all the rest."""
    from matplotlib.backends.backend_agg import RendererAgg

    renderer = RendererAgg(*whole_pixels(figure), figure.dpi)
    own = getattr(figure.canvas, "renderer", None)
    if own is not None:
        renderer.mathtext_parser = own.mathtext_parser
    return renderer


def drawn_apart(figure, artists):
    """The pixels of a canvas like that of the ``figure`` with the ``artists``
    alone, on nothing."""
    renderer = renderer_apart(figure)
    for artist in artists:
        artist.draw(renderer)
    return np.asarray(renderer.buffer_rgba())


def box_of(place):
    """The rows and the columns of :func:`pixel_box`."""
    left, right, top, bottom = pixel_box(place)
    return slice(top, bottom), slice(left, right)


def pixels_in(box, shape):
    """The rows and columns of a figure's pixels, an array of this ``shape``,
    that are in or just round the ``box`` (a Bbox of its display's points; None
    for nothing)."""
    if box is None or not np.isfinite(box.extents).all():
        return slice(0, 0), slice(0, 0)
    (height, width), (x0, y0, x1, y1) = shape[:2], box.extents
    return (
        slice(int(np.clip(height - y1 - 1, 0, height)), int(np.clip(height - y0 + 2, 0, height))),
        slice(int(np.clip(x0 - 1, 0, width)), int(np.clip(x1 + 2, 0, width))),
    )


def over_image(drawn, place):
    """What the pixels ``drawn`` apart, on nothing, have over the image at
    ``place``: the rows and columns of it in the picture, the colour times the
    opacity there, and what is let through (of 255)."""
    drawn = drawn[box_of(place)]
    rows, columns = np.nonzero(drawn[..., 3])
    opacity = drawn[rows, columns, 3].astype(np.uint16)[:, None]
    return rows, columns, drawn[rows, columns, :3] * opacity + 127, 255 - opacity


def _know(cmap):
    """Have Matplotlib know the colormap called ``cmap`` (the Sun's are sunpy's)."""
    import matplotlib

    if cmap not in matplotlib.colormaps:
        from .colormaps import ensure_solar_colormaps

        ensure_solar_colormaps()
