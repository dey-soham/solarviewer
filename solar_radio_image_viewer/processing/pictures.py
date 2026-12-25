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
from .display_resolution import draw_at_screen_resolution
from .fits_io import SPECTRUM, fits_kind, still_being_written
from .image_data import read_background, read_new_image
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
from .plot_style import USUAL_DIAMETER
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
    grid: str = ""  # ...and its globe, for a Sun grid in this frame: "stonyhurst" or "carrington"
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
    # What its Sun grid is of, where asked for and known: the globe
    # (sun_globe.Globe), the Sun's axes on an RA/Dec image's sky (None on one
    # in Solar X/Y), and the longitude the grid has for Stonyhurst's 0
    globe: Optional[tuple] = None
    shift: tuple = (0, 0)  # how far its pixels lie from those of the place's limits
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
    try:
        wrong = unreadable(path)
        if wrong:
            return Picture(path, **wrong)
        planes, plane = plane_to_show(path, reading.plane, reading.of_planes)
        reading = reading._replace(plane=plane, of_planes=len(planes))
        with copies_for_now(), _converted(path, reading) as (shown, factor):
            return _picture(path, shown, factor, reading, look, place)._replace(planes=planes, plane=plane)
    except Exception as e:
        logger.info(f"No picture of {path}: {e}")
        return Picture(path, error=why(e))


def unreadable(path):
    """Why the file ``path`` has no picture, as the fields of a Picture that
    say so; {} if it can have one."""
    if not os.path.exists(path):
        return {"error": "the file is not there any more"}
    if still_being_written(path):
        return {"error": "it is still being written", "coming": True}
    if fits_kind(path) == SPECTRUM:
        return {"error": "it is a dynamic spectrum"}
    return {}


def _picture(path, shown, factor, reading, look, place):
    read = _read(shown, reading, path)
    if read.refused:
        return Picture(path, whole=True, refused=read.refused)
    facts, frame = _facts(path, shown, read, reading.sun or look.radial != "off", reading.grid)
    shift = _shift(read.pix.shape, place)
    if shift is None or (place.frame is not None and frame != place.frame):
        return facts._replace(whole=True)
    facts = facts._replace(shift=shift)
    if isinstance(look.range, str) and shown != path and not look.in_view:
        # The window finds the range in the file as it is, then converts it
        low, high = _range(_read(path, reading, path).pix, look, reading.rms_box, read.compared)
        if not (uses_rms(read.stokes) or _is_ratio(read.compared)):
            low, high = low * factor, high * factor
        look = look._replace(range=(low, high))
    data = _drawn(shown, read, look, facts)
    shown_range = _range(data, look, reading.rms_box, read.compared)
    pixels, norm = _draw(data, look, shown_range, place, shift, read.compared)
    return facts._replace(pixels=pixels, place=place, range=shown_range, norm=norm)


def _shift(shape, place):
    """How many pixels the view of ``place`` moves on an image of ``shape``
    (as sky_view's limits_for has it), or None if it is no view of it."""
    if place.shape is None or tuple(shape) == tuple(place.shape):
        return 0, 0
    if place.turned and nearby_size(place, shape):
        return tuple((new - old) / 2 for new, old in zip(shape, place.shape))
    return None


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


def pixel_box(place):
    """The figure's pixels a picture for ``place`` covers: the first and last
    column, the first and last row (the lasts excluded, rows from the top)."""
    width, height = (side * place.dpi for side in place.size)
    left, bottom, right, top = place.box
    return (
        max(0, math.floor(left * width)), min(int(width), math.ceil(right * width)),
        max(0, int(height) - math.ceil(top * height)), min(int(height), int(height) - math.floor(bottom * height)),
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


def _draw(data, look, shown_range, place, shift, compared):
    """The pixels of the axes with the image in them, in the range (vmin,
    vmax) ``shown_range``, and the norm it is drawn with."""
    from matplotlib.backends.backend_agg import RendererAgg
    from matplotlib.figure import Figure
    from matplotlib.transforms import Bbox

    vmin, vmax = shown_range
    figure = Figure(figsize=place.size, dpi=place.dpi, facecolor=look.paper[0])
    ax = figure.add_axes(Bbox.from_extents(place.box))
    ax.patch.set(facecolor=look.paper[1], edgecolor=look.paper[2], linewidth=look.paper[3])
    _know(look.cmap)
    norm = look.stretch, vmin, vmax, look.gamma, data
    norm = stretch_norm(*norm) if compared is None else difference_norm(*norm, _is_ratio(compared))
    image = ax.imshow(
        data.T, origin="lower", cmap=look.cmap, norm=norm, interpolation="nearest", aspect="auto"
    )
    draw_at_screen_resolution(image)
    if place.xlim is not None:
        ax.set_xlim([limit + shift[0] for limit in place.xlim])
        ax.set_ylim([limit + shift[1] for limit in place.ylim])

    # (what is no whole pixel of a figure's size counts for where the axes are)
    renderer = RendererAgg(*figure.bbox.size, place.dpi)
    for artist in (figure.patch, ax.patch, image):
        artist.draw(renderer)
    left, right, top, bottom = pixel_box(place)
    return np.asarray(renderer.buffer_rgba())[top:bottom, left:right].copy(), norm


def _know(cmap):
    """Have Matplotlib know the colormap called ``cmap`` (the Sun's are sunpy's)."""
    import matplotlib

    if cmap not in matplotlib.colormaps:
        from .colormaps import ensure_solar_colormaps

        ensure_solar_colormaps()
