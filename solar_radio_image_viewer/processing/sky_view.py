"""
The view (zoom and pan) of one image, kept for the image that replaces it
in its pane: the next file of a series, or the same image converted
(Jy/beam | K, RA/Dec | Solar XY).

``KeptView`` is what the pane showed, ``limits_for`` the axes limits that
show the same in the new image: the same pixels of an image with pixels
like its own (in Solar XY the same part of the Sun, wherever it was pointed),
the same part of the sky of one with others (as another frequency of a series
can have) or in the other sky frame.
``marks_map`` is where the pixels of the old image lie in the new one,
for what is marked on it (regions, annotations) to stay on the sky, and
``moved_boxes`` the marks moved by it. ``keeps_view`` wraps a method that
replaces the image with a conversion of it. ``position_text`` writes the
sky position under a pixel, ``label_sky_axes`` what is written at the axes.
"""

import logging
import math
from functools import lru_cache, wraps
from typing import NamedTuple, Optional

import numpy as np

logger = logging.getLogger(__name__)

# An image wider than this (degrees) is that of a heliospheric imager. (Those
# of LASCO C3, 16 degrees wide, are read in arcseconds by custom)
WIDE_FIELD = 18
# marks_map's answer for an image that is only passed through
PASSING = "passing"
# The x and the y, in pixels, of what is marked where the image has no place for
# it (core/marks.py): further off than any image is wide
OFF = -1e6
# How far to either side of the middle of what is marked moved_boxes looks, in
# pixels: near the limb the Sun's surface has another slant half a pixel away. But
# at the limb itself it is seen edge on, and a hair of it is as long as can be from
# elsewhere: where that makes a mark more than twice as large, half a pixel tells
HAIR, HALF = 1 / 256, 1 / 2


class KeptView(NamedTuple):
    """The view of an image, for the one that replaces it."""

    shape: tuple  # of the image, [x, y]
    xlim: tuple
    ylim: tuple
    # Of an image converted to another sky frame, during a step to the
    # next file (which is loaded as it is, then converted as this was) or plane
    turned: bool
    kind: Optional[str]  # its sky frame (wcs_kind)
    wcs: object  # its 2D WCS, or None
    header: dict  # its FITS header, {} without one
    another: bool = False  # whether a file of another time may replace it
    # It, or the image that replaces it, is one of those that go along with the Sun's
    # rotation (series_frames.turn_along): what it shows is on the Sun's surface...
    turns: bool = False
    still: bool = False  # ...and stays at its pixels, for both go along side by side
    # As long as nobody moves it: the KeptView of the image that was zoomed in on,
    # from which it goes on to the next (zoom_left). The image itself may be shown
    # whole, for want of what that shows
    zoom: object = None
    path: str = ""  # the file of the image, "" if it was converted to other coordinates
    along: bool = False  # whether that itself goes along with the rotation


def wcs_kind(wcs):
    """The sky frame of a 2D WCS: "radec", "solar", or None."""
    if wcs is None:
        return None
    try:
        ctype = str(wcs.wcs.ctype[0]).upper()
    except Exception:
        return None
    if ctype.startswith("RA"):
        return "radec"
    if ctype.startswith("HPLN") or ctype.startswith("SOLAR"):
        return "solar"
    return None


def in_degrees(wcs):
    """Whether Solar X/Y of the image of ``wcs`` are written in degrees: in
    arcseconds those of a heliospheric imager have six digits."""
    return bool(wcs.pixel_shape) and max(np.multiply(wcs.pixel_shape, pixel_scales(wcs))) > WIDE_FIELD


def axis_names(kind, unit="arcsec"):
    """What the two sky axes of an image are called, by the ``kind`` of the
    first (its CTYPE); ``unit``: of its Solar X/Y."""
    kind = str(kind).upper()
    if kind.startswith(("HPLN", "SOLAR")):
        names = "Solar X", "Solar Y"
    elif kind.startswith(("CRLN", "HGLN")):
        whose = "Carrington" if kind.startswith("CRLN") else "Stonyhurst"
        names, unit = (f"{whose} longitude", f"{whose} latitude"), "deg"
    elif kind.startswith("GLON"):
        return "Galactic longitude", "Galactic latitude"
    else:
        return "Right Ascension (J2000)", "Declination (J2000)"
    return tuple(f"{name} ({unit})" for name in names) if unit in ("arcsec", "arcmin", "deg") else names


def label_sky_axes(ax, unit="arcsec"):
    """Write at the axes of the WCSAxes ``ax`` what they are, and their tick
    labels: right ascension in hours, Solar X/Y in plain arcseconds (or
    degrees: ``in_degrees``), each no more precise than its ticks are apart,
    whatever the zoom. ``unit``: of Solar X/Y that are mere numbers to the WCS."""
    import astropy.units as u

    kind = str(ax.wcs.wcs.ctype[0]).upper()
    if kind.startswith("HPL"):
        unit = "deg" if in_degrees(ax.wcs) else "arcsec"
    for coord, name in zip(ax.coords, axis_names(kind, unit)):
        # (by the axis, wherever it stands: declination is along the bottom of an
        # image turned on its side. For set_xlabel all ticks are worked out anew)
        coord.set_axislabel(name)
        if coord.coord_type in ("longitude", "latitude"):
            if kind.startswith("HPL"):
                coord.set_format_unit(u.Unit(unit), decimal=True, show_decimal_unit=False)
            elif kind.startswith(("CRL", "HGL")):
                coord.set_format_unit(u.deg, decimal=True, show_decimal_unit=False)
            elif kind.startswith("RA") and coord.coord_type == "longitude":
                coord.set_format_unit(u.hourangle)
        coord.set_ticklabel(exclude_overlapping=True)


@lru_cache(maxsize=None)
def _degrees(unit):
    """How many degrees one ``unit`` of an axis (astropy's) is; 1 of what is no angle."""
    from astropy import units as u

    try:
        return float(u.Unit(str(unit) or "deg").to(u.deg))
    except Exception:
        return 1.0


def unit_scales(wcs):
    """Degrees per world unit of the first two axes."""
    return [_degrees(unit) for unit in list(wcs.wcs.cunit)[:2]]


def pixel_scales(wcs):
    """Degrees per pixel along x and y."""
    from astropy.wcs.utils import proj_plane_pixel_scales

    scales = proj_plane_pixel_scales(wcs)
    sx, sy = unit_scales(wcs)
    return abs(float(scales[0])) * sx, abs(float(scales[1])) * sy


def _decimals(step):
    """The decimals that tell two numbers half a ``step`` apart."""
    return max(0, math.ceil(-math.log10(step / 2))) if step > 0 else 0


def _signed(value, decimals):
    return f"{value:.{decimals}f}".replace("-", "−")


def in_sixtieths(value, decimals, marks):
    """``value`` (hours or degrees) in sixtieths, each part followed by its
    mark: "23h19m57.9s", "3°53′50″"."""
    parts = round(value * 3600 * 10**decimals)
    seconds, fraction = divmod(parts, 10**decimals)
    whole, minutes, seconds = seconds // 3600, seconds // 60 % 60, seconds % 60
    fraction = f".{fraction:0{decimals}d}" if decimals else ""
    return f"{whole}{marks[0]}{minutes:02d}{marks[1]}{seconds:02d}{fraction}{marks[2]}"


def position_text(wcs, x, y):
    """The sky position at pixel (x, y) as the cursor's readout gives it, to
    about half a pixel of the image: "23h19m57.9s −3°53′50″", or on the Sun
    "−123.4″, 456.7″" (far from it "−12.34°, 5.67°": ``in_degrees``), either
    side of its centre. "" off the sky."""
    lon, lat = (
        float(value) * scale for value, scale in zip(wcs.pixel_to_world_values(x, y), unit_scales(wcs))
    )
    if not (math.isfinite(lon) and math.isfinite(lat)):
        return ""
    kind, step = wcs_kind(wcs), min(pixel_scales(wcs)) * 3600
    if kind == "solar":
        lon, lat = ((value + 180) % 360 - 180 for value in (lon, lat))
        if not in_degrees(wcs):
            return ", ".join(f"{_signed(value * 3600, _decimals(step))}″" for value in (lon, lat))
    if kind != "radec":
        return ", ".join(f"{_signed(value, _decimals(step / 3600))}°" for value in (lon, lat))
    hours = in_sixtieths(lon % 360 / 15, _decimals(step / 15), "hms")
    if hours.startswith("24h"):  # (rounded up to a whole turn)
        hours = "0h" + hours[3:]
    return f"{hours} {'−' if lat < 0 else ''}{in_sixtieths(abs(lat), _decimals(step), '°′″')}"


def plain_position(wcs, x, y, system):
    """The same for a paper, a script or CASA: in plain characters, the frame
    named, RA/Dec by their ``system`` ("J2000"): "J2000 23h19m57.9s
    -3d53m50s", "Solar X -123.4 arcsec, Solar Y 456.7 arcsec"."""
    text, kind = position_text(wcs, x, y).replace("−", "-"), wcs_kind(wcs)
    if not text or kind == "radec":
        return text and f"{system} {text.translate(str.maketrans('°′″', 'dms'))}"
    names = ("Solar X", "Solar Y") if kind == "solar" else [str(name)[:4] for name in wcs.wcs.ctype]
    values = text.replace("″", " arcsec").replace("°", " deg").split(", ")
    return ", ".join(f"{name} {value}" for name, value in zip(names, values))


def other_frame(lon, lat, kind, header):
    """The sky positions (lon, lat: degrees, numbers or arrays) of the sky
    frame ``kind`` in the other one: RA/Dec to helioprojective, or back
    (as arrays of the same shape). ``header`` is the
    helioprojective image's: its time, and its observer if it names one
    (else the Earth's centre), as the conversion of the image itself takes
    them (coordinates/helioprojective.py)."""
    import astropy.units as u
    from astropy.coordinates import GCRS, SkyCoord
    from sunpy.coordinates import Helioprojective, sun

    from ..coordinates.observer import _observer_from_header, image_time

    obstime = image_time(header)
    observer = _observer_from_header(header, obstime)
    if observer is not None:
        radec = GCRS(obstime=obstime, obsgeoloc=observer.cartesian.without_differentials())
        distance = observer.hcrs.distance
    else:
        observer = "earth"
        radec = GCRS(obstime=obstime)
        distance = sun.earth_distance(obstime)
    solar = Helioprojective(obstime=obstime, observer=observer)
    # At the Sun's distance: both frames look from the observer, so the
    # direction is the same at any, and a position needs one to be moved
    if kind == "radec":
        point = SkyCoord(lon * u.deg, lat * u.deg, distance=distance, frame=radec).transform_to(solar)
        return np.asarray(point.Tx.deg, dtype=float), np.asarray(point.Ty.deg, dtype=float)
    point = SkyCoord(lon * u.deg, lat * u.deg, distance=distance, frame=solar).transform_to(radec)
    return np.asarray(point.ra.deg, dtype=float), np.asarray(point.dec.deg, dtype=float)


def _whole(view):
    """Whether ``view`` is of the whole image (as it opens, or reset)."""
    full = ((-0.5, view.shape[0] - 0.5), (-0.5, view.shape[1] - 0.5))
    return all(
        abs(shown - whole) <= 0.01
        for limits, edges in zip((view.xlim, view.ylim), full)
        for shown, whole in zip(sorted(limits), edges)
    )


def _equinox(header):
    """What makes RA/Dec of the year 2000 of those of the image with the FITS
    ``header`` (see layer_geometry), None if they are that: those of an old
    image are of 1950. Without a header (a CASA image) they are taken to be it."""
    from ..coordinates.sky_grid import sky_wcs
    from .image_meta import header_frame, header_time, utc_time
    from .layer_geometry import to_j2000

    if not header or header_frame(header) != "radec":
        return None
    try:
        return to_j2000(sky_wcs(header), utc_time(header_time(header)))
    except ValueError:  # (of the day, say, in which nothing here is converted)
        return None


def _place(shape, wcs, header):
    """The layer_geometry.Place of an image of ``shape``, drawn with ``wcs``."""
    from .image_meta import header_frame
    from .layer_geometry import place_of

    if header_frame(header) is None:  # (a CASA image, by image_meta.header_of_record)
        return place_of(header, shape, wcs)
    # (its axes are drawn without the equinox in its header; at a lower resolution it has every so many of its pixels)
    return place_of(header).every(max(1, round(header["NAXIS1"] / shape[0])))


def _sky_map(view, shape, wcs, header, on_surface=True):
    """Where pixels of the image ``view`` was of are in the image of
    ``shape`` and ``wcs``: a function of arrays of pixel positions (xs,
    ys), giving them as arrays (NaN off the sky, and where the Sun is before
    them). In the same sky frame, and of ``another`` image: the same places on
    the Sun, as each was seen."""
    from ..coordinates.sky_grid import turned
    from .layer_geometry import onto, two_places

    if wcs_kind(wcs) == view.kind or view.another:  # (on the Sun, which moves on)
        old, new = _place(view.shape, view.wcs, view.header), _place(shape, wcs, header)
        alike = not on_surface or two_places(view.header, header) is None
        before, after = _turned_on(view, wcs, header) if on_surface else ((0, 0), (0, 0))

        def go(xs, ys):
            xs, ys = (np.asarray(values, dtype=float) + by for values, by in zip((xs, ys), before))
            return tuple(values + by for values, by in zip(onto(old, new, xs, ys, alike), after))

        return go

    solar_header, sky_header = (header, view.header) if wcs_kind(wcs) == "solar" else (view.header, header)
    old_units, new_units = unit_scales(view.wcs), unit_scales(wcs)
    equinox = _equinox(sky_header)

    def move(xs, ys):
        xs, ys = np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)
        lon, lat = view.wcs.pixel_to_world_values(xs, ys)
        lon, lat = (np.asarray(v, dtype=float) * unit for v, unit in zip((lon, lat), old_units))
        if equinox is not None and view.kind == "radec":
            lon, lat = turned(lon, lat, equinox)
        lon, lat = other_frame(lon, lat, view.kind, solar_header)
        if equinox is not None and view.kind != "radec":
            lon, lat = turned(lon, lat, equinox.T)
        x, y = wcs.world_to_pixel_values(lon / new_units[0], lat / new_units[1])
        return np.asarray(x, dtype=float), np.asarray(y, dtype=float)

    return move


def _turned_on(view, wcs, header):
    """How far what is marked on the image ``view`` was of turns on with the Sun
    to that of ``wcs`` and ``header``, if one of the two goes along with it: so many
    pixels along x and y in the image it leaves, and in the one it comes to
    (series_frames.turned_between)."""
    from .series_frames import header_frame

    if not (view.turns and view.kind == wcs_kind(wcs) == "solar"):
        return (0, 0), (0, 0)
    return pixels_turned(header_frame("", view.header), view.wcs, header_frame("", header), wcs)


def pixels_turned(one, wcs, other, other_wcs):
    """The same between two images in Solar XY, the Frame of each and its 2D WCS."""
    from .series_frames import turned_between

    return tuple(
        tuple(np.linalg.solve(np.diag(unit_scales(its)) @ its.pixel_scale_matrix * 3600, arcsec))
        for its, arcsec in zip((wcs, other_wcs), turned_between(one, other))
    )


def nearby_size(view, shape):
    """Whether an image of ``shape`` is within a pixel or two in a
    hundred of the size of the one ``view`` was of."""
    return all(abs(new - old) <= 0.02 * old for new, old in zip(shape, view.shape))


def _resized(view, shape):
    """Whether an image of ``shape`` is of another size than the one ``view``
    was of: but for the pixel or two that those of a ``turned`` view differ by,
    and those of a ``still`` one (series_frames.same_size)."""
    if view.still and not view.turned:
        return any(abs(new - old) > 2 for new, old in zip(shape, view.shape))
    return shape != tuple(view.shape) and not (view.turned and nearby_size(view, shape))


def _other_pixels(view, shape, wcs):
    """Whether the image of ``shape`` and ``wcs``, in the same sky frame as
    the one ``view`` was of, has other pixels: as another frequency of a
    series can, more or fewer of them, or larger or smaller ones, or turned.
    The same pixels are another place on the sky in it."""
    if view.wcs is None or not view.kind or wcs_kind(wcs) != view.kind:
        return False
    # (alike: from the middle to the edge none gets half a pixel away from where it was)
    return _resized(view, shape) or _pixels_apart(view.wcs, wcs) * max(shape) > 1


def _pixels_apart(old, new):
    """How far the pixels of two 2D WCS lie from alike on the sky, one step along
    x or y: as a part of the size of one."""
    old, new = (np.diag(unit_scales(wcs)) @ wcs.pixel_scale_matrix for wcs in (old, new))
    return float(np.abs(new - old).max() / np.abs(new).max())


def _other_sun(view, wcs, header):
    """Whether the Sun lies otherwise in the image of ``wcs`` and ``header`` than
    in that ``view`` was of, both in Solar XY, but for where its middle is: it is
    turned, or of another size, by however little (from image to image that adds
    up), or was seen from another place in space, or it turned on under ``view``."""
    from .layer_geometry import two_places

    if view.still or not (view.kind == wcs_kind(wcs) == "solar") or view.wcs is None:
        return False
    return view.turns or _pixels_apart(view.wcs, wcs) > 1e-9 or two_places(view.header, header) is not None


def _same_sky(view, shape, wcs, header):
    """The limits that show, in the image of ``wcs`` (in the other sky
    frame than ``view``'s, or with other pixels), the part of the sky
    ``view`` shows: about the same position, as wide and as high on the
    sky. None if that cannot be found, or none of the image is there."""
    from .layer_geometry import two_places

    try:
        centre = ((view.xlim[0] + view.xlim[1]) / 2, (view.ylim[0] + view.ylim[1]) / 2)
        # (all of the Sun in view stays all of the Sun, wherever it is seen from)
        on_surface = two_places(view.header, header) is None or not _has_the_sun(view)
        x, y = _sky_map(view, shape, wcs, header, on_surface)([centre[0]], [centre[1]])
        x, y = float(x[0]), float(y[0])
        old, new = pixel_scales(view.wcs), pixel_scales(wcs)
        half_w = (view.xlim[1] - view.xlim[0]) / 2 * old[0] / new[0]
        half_h = (view.ylim[1] - view.ylim[0]) / 2 * old[1] / new[1]
    except Exception:
        logger.debug("Could not keep the view in the other sky frame", exc_info=True)
        return None
    if not all(math.isfinite(value) for value in (x, y, half_w, half_h)) or not (half_w and half_h):
        return None
    limits = (x - half_w, x + half_w), (y - half_h, y + half_h)
    return limits if _on_image(limits, shape) else None


def _has_the_sun(view):
    """Whether all of the Sun's disk is in ``view``, of an image in Solar XY."""
    if wcs_kind(view.wcs) != "solar":
        return False
    sun = _place(view.shape, view.wcs, view.header)
    return has_the_sun(sun, (view.xlim, view.ylim))


def has_the_sun(place, limits):
    """Whether all of the Sun's disk is within the ``limits``, along x and y, of
    the image in Solar XY of the layer_geometry.Place ``place``."""
    if place.observer is None:
        return False
    reach = (math.degrees(place.sun_angle) / scale for scale in pixel_scales(place.wcs))
    return all(
        min(ends) <= at - by and max(ends) >= at + by for ends, at, by in zip(limits, place.sun_centre(), reach)
    )


def suns_middle(wcs):
    """The pixel (x, y) of the Sun's middle in the image of ``wcs``, None for
    one that is not in Solar XY."""
    if wcs_kind(wcs) != "solar":
        return None
    x, y = (float(value) for value in wcs.world_to_pixel_values(0, 0))
    return (x, y) if math.isfinite(x) and math.isfinite(y) else None


def goes_with_the_sun(view):
    """Whether ``view`` moves with the Sun from image to image (limits_for)."""
    return not (view.still or _whole(view)) and suns_middle(view.wcs) is not None


def _on_image(limits, shape):
    """Whether any of an image of ``shape`` is within the axes ``limits``."""
    return all(min(ends) <= size - 0.5 and max(ends) >= -0.5 for ends, size in zip(limits, shape))


def _shift(view, shape, wcs):
    """How many pixels further along x and y the places that ``view`` showed
    are in the image of ``shape`` and ``wcs``, in pixels like those of its own:
    in Solar XY as far as the Sun's middle is, for the Sun moves on through
    images that are all of one place in RA/Dec (a ``still`` one stays); else as
    far as that of a ``turned`` image is. None if the image is of another size."""
    if _resized(view, shape):
        return None
    if view.still and not view.turned:
        return 0, 0
    before, now = suns_middle(view.wcs), suns_middle(wcs)
    if before and now and not view.still:
        # (each step as it is, however small: many of them add up)
        return tuple(new - old if abs(new - old) > 1e-9 else 0 for new, old in zip(now, before))
    return tuple((new - old) / 2 for new, old in zip(shape, view.shape))


def zoom_left(view, limits, wcs):
    """The KeptView that a later image goes on from, as that of ``wcs`` does from
    ``view`` with the ``limits`` that limits_for gave; None if that is this image.
    In Solar XY it is the one that was zoomed in on: from image to image a little
    would add up, round and round a series. In RA/Dec, where the pixels stay the
    same wherever the Sun is, only if this image has none of that."""
    first = view.zoom or view
    if not first.another or _whole(first) or not first.kind or first.kind != wcs_kind(wcs):
        return None
    return first._replace(zoom=None) if limits is None or first.kind == "solar" else None


def limits_for(view, shape, wcs=None, header=None):
    """The axes limits (xlim, ylim) that show, in an image of ``shape``
    (its 2D ``wcs`` and FITS ``header``), what ``view`` showed of the image
    before it, or None for the whole image:

    - an image of the same size in the same sky frame: the same limits, in
      Solar XY moved with the Sun;
    - a ``turned`` view (of an image reprojected to another sky frame,
      whose size changes by a pixel or two from one file to the next as
      the Sun's axis turns): the limits moved with the image's middle, in
      Solar XY with the Sun;
    - an image with other pixels, or in the other sky frame (the same one,
      converted), or of a Sun that is turned or was seen from another place in
      space: the same part of the sky, on the Sun of its surface but where all
      of that is in view, unless the view was of the whole image.
    """
    shape, kind = tuple(shape), wcs_kind(wcs)
    same = view.still and not _resized(view, shape)  # (the pixels are shown that the last image has there)
    if view.zoom is not None and (_whole(view) or view.another and kind == view.kind == "solar" and not same):
        view = view.zoom
    if view.kind and kind and kind != view.kind:
        # (the file a step through converted images passes, as it is and
        # unseen, on the way to its own conversion: nobody's view)
        if view.turned or view.wcs is None or _whole(view):
            return None
        return _same_sky(view, shape, wcs, header or {})
    if _other_pixels(view, shape, wcs) or _other_sun(view, wcs, header or {}):
        return None if _whole(view) else _same_sky(view, shape, wcs, header or {})
    shift = _shift(view, shape, wcs)
    if shift is None or (any(shift) or shape != tuple(view.shape)) and _whole(view):
        return None
    limits = tuple(tuple(edge + by for edge in ends) for ends, by in zip((view.xlim, view.ylim), shift))
    return limits if not any(shift) or _on_image(limits, shape) else None


def marks_map(view, shape, wcs=None, header=None, on_surface=True):
    """Where the pixels of the image ``view`` was of lie in the image of
    ``shape`` (its 2D ``wcs`` and FITS ``header``) that replaces it, for
    what is marked on it (regions, annotations) to stay where it is on
    the sky: a function of arrays of pixel positions (xs, ys), giving
    them as arrays. None where they lie as they did, and PASSING for the
    file a step through converted images loads as it is, unseen, before
    converting it: the marks wait for the converted image.

    As ``limits_for`` has the view: the same pixels in the same sky
    frame (in Solar XY moved with the Sun, else with the image's middle for a
    ``turned`` view), the same sky positions in the other one, and where the
    pixels are others; for an image that was taken at another place in space the
    same places on the Sun (NaN for those that are behind it, there), or if not
    ``on_surface`` the same Solar X and Y.
    """
    shape, kind = tuple(shape), wcs_kind(wcs)
    if view.kind and kind and kind != view.kind:
        if view.turned:
            return PASSING
        return _sky_map(view, shape, wcs, header or {}, on_surface) if view.wcs is not None else None
    if _other_pixels(view, shape, wcs) or _other_sun(view, wcs, header or {}):
        return _sky_map(view, shape, wcs, header or {}, on_surface)
    dx, dy = _shift(view, shape, wcs) or (0, 0)
    if dx or dy:
        return lambda xs, ys: (np.asarray(xs, dtype=float) + dx, np.asarray(ys, dtype=float) + dy)
    return None


def snap(value, within=1e-3):
    """``value`` as the integer it is within ``within`` of, else itself:
    a trip by way of the sky lands a hair off a pixel (and a whole
    degree), and statistics truncate."""
    nearest = round(value)
    return float(nearest) if abs(value - nearest) < within else value


def _side(x, y, at, beside):
    """The side (x, y) that a pixel in the middle of a mark, (x[0], y[0]), comes to have,
    by the points ``beside`` that on either side, ``at`` and the next: by one of them
    where the other has no place, NaN where neither has."""
    low, high = (one if math.isfinite(x[one] + y[one]) else 0 for one in (at, at + 1))
    apart = beside * ((low > 0) + (high > 0)) or math.nan
    return (x[high] - x[low]) / apart, (y[high] - y[low]) / apart


def _of_pixels(along, across, width, height, angle):
    """The width, the height and the angle of a box, as moved_boxes has it, whose
    pixels come to have the sides ``along`` and ``across``, (x, y) each."""
    longer, higher = math.hypot(*along), math.hypot(*across)
    if width:
        angle = math.degrees(math.atan2(along[1], along[0]))
        higher = abs(along[0] * across[1] - along[1] * across[0]) / longer if longer else 0.0
    elif height:
        angle = math.degrees(math.atan2(across[1], across[0])) - 90
    return width * longer, height * higher, angle


def moved_boxes(move, boxes):
    """``boxes`` (each a centre x, y, a width and a height in pixels, and
    an angle in degrees anticlockwise) where ``move`` (a ``marks_map``)
    puts them: a list of the same, each turned and sized as the pixels in
    its middle are; None for one that cannot be placed. Where they come to
    lie aslant (seen from elsewhere, or not square) a box goes along with its
    width and holds as much as before: the way back leads to the same box."""
    if not boxes:
        return []
    xs, ys = [], []
    for cx, cy, _width, _height, angle in boxes:
        t = math.radians(angle)
        xs.append(cx)
        ys.append(cy)
        for beside in (HAIR, HALF):  # to either side of its middle, along its width and its height
            dx, dy = beside * math.cos(t), beside * math.sin(t)
            xs += [cx - dx, cx + dx, cx + dy, cx - dy]
            ys += [cy - dy, cy + dy, cy - dx, cy + dx]
    xs, ys = move(xs, ys)
    moved = []
    for index, (_cx, _cy, *box) in enumerate(boxes):
        x, y = ([float(value) for value in values[9 * index : 9 * index + 9]] for values in (xs, ys))
        if not all(map(math.isfinite, x[:5] + y[:5])):
            moved.append(None)
            continue
        by_hair, by_half = (
            _of_pixels(_side(x, y, at, beside), _side(x, y, at + 2, beside), *box) for at, beside in ((1, HAIR), (5, HALF))
        )
        at_limb = math.hypot(*by_hair[:2]) > 2 * math.hypot(*by_half[:2])  # (not if half a pixel away has no place)
        width, height, angle = by_half if at_limb else by_hair
        moved.append((x[0], y[0], width, height, snap(angle)))
    return moved


# The shape annotations with both sides always the same, and those that can be turned
EVEN, TURNS = ("circle", "square"), ("ellipse", "rectangle")
# What was a square is one again with its sides so near to the axes (degrees), and so alike
UPRIGHT, ALIKE = 0.05, 0.005


def place_of_shape(shape):
    """The box of a ``shape`` annotation (tools/annotation_model.py), as
    ``moved_boxes`` takes it."""
    # (a size in arcsec stays: only how it lies changes)
    sized, even = shape.get("unit", "pixels") != "arcsec", shape["type"] in EVEN
    width = shape["width"] if sized else 10.0
    height = shape.get("height", shape["width"]) if sized else 10.0
    # (a square is drawn upright, but may be turned by next to nothing: put_shape)
    angle = 0.0 if shape["type"] == "circle" else shape.get("angle", 0.0) or 0.0
    return shape["center_x"], shape["center_y"], width, width if even else height, angle


def put_shape(shape, box):
    """The ``shape`` annotation goes to ``box``, one that ``moved_boxes`` gave.
    A square is drawn upright: turned, it is a rectangle, till it is back."""
    shape["center_x"], shape["center_y"], width, height, angle = box
    upright = abs((angle + 45) % 90 - 45) <= UPRIGHT
    if shape["type"] == "square" and not upright:
        shape.update(type="rectangle", height=shape["width"], was_square=True)
    elif shape.get("was_square") and upright and abs(width - height) <= ALIKE * max(width, height):
        shape["type"] = "square"
        del shape["was_square"]
    if shape["type"] in EVEN:  # (it holds as much as before, there and back)
        width = height = math.sqrt(width * height)
    if shape.get("unit", "pixels") != "arcsec":
        shape["width"] = width
        if "height" in shape:
            shape["height"] = height
    if shape["type"] != "circle":
        shape["angle"] = angle


def keeps_view(method):
    """The image ``method`` (of a pane) leaves shown, a conversion of the one
    it started with, keeps its view: see ``limits_for``. Inside a step to
    another file, the view the step keeps stays the one kept."""

    @wraps(method)
    def wrapper(self, *args, **kwargs):
        if getattr(self, "_step_view", None) is not None:
            return method(self, *args, **kwargs)
        self._step_view = self._view_shown()
        try:
            return method(self, *args, **kwargs)
        finally:
            self._step_view = None
            self._marks_carried = None

    return wrapper
