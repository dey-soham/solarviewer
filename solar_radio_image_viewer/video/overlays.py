"""
Solar disk, beam, coordinate grid, Sun grid and scale bar on video frames,
drawn like the main window draws them (styles from processing.plot_style),
but worked out from each frame's own FITS header, so they follow the frames.

Each function calls ``report(message)`` when it cannot draw, so the Create
Video window can say why something is missing.
"""

import logging

import numpy as np
from matplotlib.patches import Circle, Ellipse

from ..coordinates.sky_grid import sky_wcs
from ..coordinates.sun_globe import compass_at, globe_on, meridian_zero, no_frame, north_of, sun_radius
from ..processing.image_meta import beam_in_pixels, plane_frequency
from ..processing.sun_artists import PlasmaLevels, ScaleBar, SunGrid
from .coordinates import coordinate_type

logger = logging.getLogger(__name__)


def _header_wcs(header):
    """The 2D WCS of ``header`` in degrees, or None without sky coordinates."""
    try:
        return sky_wcs(header)
    except Exception:
        return None


def _pixel_scale_deg(wcs):
    """Size of a pixel along x in degrees."""
    from astropy.wcs.utils import proj_plane_pixel_scales

    return float(abs(proj_plane_pixel_scales(wcs)[0]))


def _when_and_wcs(header):
    """When the image with ``header`` was observed (a Time) and its WCS;
    raises ValueError saying why the Sun cannot be found on it."""
    from ..coordinates.observer import day_alone, observed_at

    when = observed_at(header)
    if when is None:
        raise ValueError("no observation date in the header")
    wcs = _header_wcs(header)
    if wcs is None:
        raise ValueError("no coordinates in the header")
    kind = coordinate_type(header)
    if kind == "other":
        raise ValueError("coordinates neither helioprojective nor RA/Dec")
    if kind == "radec" and day_alone(header):
        raise ValueError("the header gives the day of the observation, but not the time")
    return when, wcs


def solar_disk_pixels(header, image=None):
    """(x, y, radius) of the solar disk in pixels of the image with
    ``header`` (the file ``image``, if known: it names the telescope that saw
    the Sun); raises ValueError saying why it can't be found.

    As in the main window: the centre is helioprojective (0, 0), or the
    Sun's RA/Dec at the observation time as the image's telescope saw it
    (``observer.sun_radec``), and the radius the Sun's apparent radius at
    that time (``sun_globe.sun_radius``).
    """
    when, wcs = _when_and_wcs(header)
    if coordinate_type(header) == "hpc":
        x, y = wcs.wcs_world2pix(0.0, 0.0, 0)
    else:
        from ..coordinates.observer import sun_radec

        ra, dec, _ = sun_radec(image, header, when)
        x, y = wcs.wcs_world2pix(ra, dec, 0)
    radius = sun_radius(header, when) / _pixel_scale_deg(wcs)
    if not np.isfinite([x, y, radius]).all():
        raise ValueError("the Sun is not in this image's field of view")
    return float(x), float(y), float(radius)


def draw_solar_disk(ax, header, style, region_origin=(0, 0), report=None, image=None):
    """Draw the solar disk (and centre marker, and plasma levels) on frame
    axes ``ax``."""
    try:
        x, y, radius = solar_disk_pixels(header, image)
    except Exception as e:
        if report:
            report(f"Solar disk not drawn: {e}")
        return
    x -= region_origin[0]
    y -= region_origin[1]
    ax.add_patch(
        Circle(
            (x, y),
            radius,
            fill=False,
            edgecolor=style["color"],
            linestyle=style["linestyle"],
            linewidth=style["linewidth"],
            alpha=style["alpha"],
        )
    )
    if style.get("show_center", True):
        cross = radius / 20
        for xs, ys in (([x - cross, x + cross], [y, y]), ([x, x], [y - cross, y + cross])):
            ax.plot(xs, ys, color=style["color"], linewidth=1.5, alpha=style["alpha"])
    if style["plasma_levels"]:
        frequency = plane_frequency(header)
        if frequency is not None:
            PlasmaLevels((x, y), radius, frequency / 1e6, style).on(ax)
        elif report:
            report("Plasma levels not drawn: the image is not at a radio frequency")


def beam_pixels(header):
    """(major, minor, angle) of the restoring beam in pixels and degrees
    (Ellipse angle); raises ValueError saying why there is none."""
    try:
        major, minor = float(header["BMAJ"]), float(header["BMIN"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("the image has no beam size (BMAJ/BMIN) in its header")
    position_angle = float(header.get("BPA", 0.0) or 0.0)
    wcs = _header_wcs(header)
    if wcs is None:
        raise ValueError("no coordinates to size the beam")
    return beam_in_pixels(
        major, minor, position_angle, wcs.pixel_scale_matrix, coordinate_type(header) == "hpc"
    )


def draw_beam(ax, header, style, report=None):
    """Draw the beam in the lower left corner of the view, as the main
    window does."""
    try:
        major, minor, angle = beam_pixels(header)
    except Exception as e:
        if report:
            report(f"Beam not drawn: {e}")
        return
    (x0, x1), (y0, y1) = ax.get_xlim(), ax.get_ylim()
    ax.add_patch(
        Ellipse(
            (x0 + (x1 - x0) * 0.05 + major / 2, y0 + (y1 - y0) * 0.05 + minor / 2),
            width=major,
            height=minor,
            angle=angle,
            fill=True,
            edgecolor=style.get("edgecolor", "black"),
            linewidth=style.get("linewidth", 1.5),
            facecolor=style.get("facecolor", "white"),
            alpha=style.get("alpha", 0.4),
        )
    )


def draw_grid(ax, style, report=None):
    """Coordinate grid (needs WCS axes, as in the main window)."""
    if not hasattr(ax, "coords"):
        if report:
            report("Coordinate grid not drawn: the axes show no coordinates on the sky")
        return
    ax.coords.grid(
        True,
        color=style.get("color", "white"),
        alpha=style.get("alpha", 0.5),
        linestyle=style.get("linestyle", "--"),
    )


def draw_sun_grid(ax, header, style, region_origin=(0, 0), limb=True, report=None, image=None):
    """Draw the lines of heliographic longitude and latitude on the disk,
    with its ``limb`` if the style has that."""
    try:
        when, wcs = _when_and_wcs(header)
        globe, place = globe_on(image, header, when, wcs)
        if not np.isfinite(north_of(place)).all():
            raise ValueError("the Sun is not in this image's field of view")
        if why_not := no_frame(style["frame"], header):
            raise ValueError(why_not)
        zero = meridian_zero(globe, when) if style["frame"] == "carrington" else 0.0
    except Exception as e:
        if report:
            report(f"Sun grid not drawn: {e}")
        return
    SunGrid(globe, lambda points: place(points) - region_origin, style, zero, limb and style["limb"]).on(ax)


def draw_scale_bar(ax, header, style, region_origin=(0, 0), report=None, image=None):
    """Draw a bar of a round length and a compass in a corner of the view;
    without the Sun's size and axis where the header has no date."""
    kind, wcs = coordinate_type(header), _header_wcs(header)
    if wcs is None or kind == "other":
        if report:
            report("Scale bar not drawn: the image has no coordinates on the sky")
        return
    radius = axis = None
    try:
        when, _ = _when_and_wcs(header)
        radius = sun_radius(header, when)
        if kind == "radec":
            axis = north_of(globe_on(image, header, when, wcs)[1])
    except Exception as e:
        logger.debug(f"The scale bar does without the Sun: {e}")
    ScaleBar(
        _pixel_scale_deg(wcs), lambda x, y: compass_at(wcs, x + region_origin[0], y + region_origin[1]),
        style, radius, axis,
    ).on(ax)
