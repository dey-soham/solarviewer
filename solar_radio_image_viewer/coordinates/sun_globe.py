"""The Sun's globe on an image: where a heliographic longitude and latitude
is, and the lines of a grid of them.

Everything follows from where the image's observer stood: its heliographic
longitude and latitude and its distance (``globe_seen``: the Earth's, by
sunpy, unless the header names another observer). From there the direction of
a point of the surface, along the Sun's own axes, is Solar X/Y; for an RA/Dec
image it is turned with the axes the Sun's centre comes from
(``observer.sun_axes``). So the globe is where the solar disk is, in RA/Dec
and in the Solar XY view of the same image alike.

Nothing here loads CASA, sunpy or matplotlib until it is used.
"""

import math
from typing import NamedTuple

import numpy as np

from ..processing.sky_view import unit_scales, wcs_kind

R_SUN_M = 6.957e8  # (the IAU's, and sunpy's)
AU_M = 1.495978707e11
ECLIPTIC_KEYS = ("HEC_X", "HEC_Y", "HEC_Z")  # where SOHO's EIT has itself, in km
SPACINGS = (5, 10, 15, 30)
STEP = 1.0  # between the points of a line, in degrees


class Globe(NamedTuple):
    """Where the observer of an image stood around the Sun."""

    lon: float  # its Stonyhurst longitude in degrees: 0 for the Earth
    lat: float  # its heliographic latitude, the B0 angle
    distance: float  # from the Sun's centre, in solar radii


def _numbers(header, *keys):
    """The values of ``keys`` in ``header``, None unless all are numbers."""
    try:
        values = [float(header[key]) for key in keys]
    except (KeyError, TypeError, ValueError):
        return None
    return values if all(map(math.isfinite, values)) else None


def _metres_in(header):
    """How far from the Sun's centre the observer was, in metres, as the
    header says it: that itself, where the spacecraft was, or how large it
    saw the Sun. None if it does not."""
    distance = _numbers(header, "DSUN_OBS")
    if distance:
        return distance[0]
    place = _numbers(header, *ECLIPTIC_KEYS)
    if place:
        return math.hypot(*place) * 1e3
    for key in ("RSUN_OBS", "RSUN"):  # (all SOHO's LASCO says)
        arcsec = _numbers(header, key)
        if arcsec and 500 < arcsec[0] < 2000:
            return R_SUN_M / math.sin(math.radians(arcsec[0] / 3600))
    return None


def sun_distance(header, when):
    """How far the observer of the image with the FITS ``header`` (any
    mapping, empty for a CASA image) was from the Sun's centre, in solar
    radii: as the header has it, else the Earth's distance at ``when`` (a
    Time)."""
    metres = _metres_in(header)
    if metres and 0.03 < metres / AU_M < 10:
        return metres / R_SUN_M
    from sunpy.coordinates.sun import earth_distance

    return float(earth_distance(when).to_value("m")) / R_SUN_M


def sun_radius(header, when):
    """The Sun's apparent radius in degrees for the observer of an image."""
    return math.degrees(math.asin(1 / sun_distance(header, when)))


def globe_seen(header, when):
    """The :class:`Globe` of the image with ``header`` taken at ``when``."""
    distance = sun_distance(header, when)
    stonyhurst = _numbers(header, "HGLN_OBS", "HGLT_OBS")
    if stonyhurst:
        return Globe(*stonyhurst, distance)
    carrington = _numbers(header, "CRLN_OBS", "CRLT_OBS")
    if carrington:
        lon = carrington[0] - meridian_zero(Globe(0.0, carrington[1], distance), when)
        return Globe((lon + 180) % 360 - 180, carrington[1], distance)
    place = _numbers(header, *ECLIPTIC_KEYS)
    if place:
        import astropy.units as u
        from astropy.coordinates import HeliocentricMeanEcliptic, SkyCoord
        from sunpy.coordinates import HeliographicStonyhurst

        x, y, z = place * u.km
        seen = SkyCoord(
            x=x, y=y, z=z, representation_type="cartesian", frame=HeliocentricMeanEcliptic(obstime=when)
        ).transform_to(HeliographicStonyhurst(obstime=when))
        return Globe(float(seen.lon.deg), float(seen.lat.deg), distance)
    from sunpy.coordinates.sun import B0

    return Globe(0.0, float(B0(when).to_value("deg")), distance)


def meridian_zero(globe, when):
    """The Carrington longitude (degrees) of the Stonyhurst longitude 0, as
    the observer of ``globe`` saw it at ``when``: the L0 angle, for the Earth."""
    import astropy.units as u
    from astropy.coordinates import SkyCoord
    from sunpy.coordinates import HeliographicCarrington, HeliographicStonyhurst

    # (the Sun turns while its light is on the way, less for a nearer observer)
    seen = SkyCoord(
        globe.lon * u.deg, globe.lat * u.deg, globe.distance * R_SUN_M * u.m,
        frame=HeliographicStonyhurst(obstime=when),
    ).transform_to(HeliographicCarrington(observer="self", obstime=when))
    return (float(seen.lon.deg) - globe.lon) % 360


def position_angle(when):
    """The angle P in degrees, as sunpy has it: how far the Sun's north is turned from the
    Earth's, through east, as seen from the Earth."""
    from sunpy.coordinates.sun import P

    from ..processing.astropy_tables import days_about

    with days_about(when):  # (it asks where the Earth's pole is, to 0.0001 degrees)
        return float(P(when).to_value("deg"))


def no_frame(frame, header):
    """Why a grid of ``frame`` cannot be on the image with the FITS
    ``header``, or ""."""
    from .observer import day_alone

    if frame == "carrington" and day_alone(header):
        return (
            "the image gives the day of its observation, but not the time, "
            "and Carrington longitudes change by 13° in a day"
        )
    return ""


def from_observer(globe, lon, lat, height=1.0):
    """The points at Stonyhurst ``lon`` and ``lat`` (degrees, arrays) and
    ``height`` (in solar radii from the centre) as the observer has them: an
    array (..., 3) of how far they are along the line to the Sun's centre, to
    the Sun's west and to its north, in solar radii."""
    turn, lat = np.radians(np.asarray(lon, dtype=float) - globe.lon), np.radians(lat)
    tilt = math.radians(globe.lat)
    out = np.cos(lat) * np.cos(turn)  # (in the plane of the equator, towards the observer)
    towards = np.sin(lat) * math.sin(tilt) + out * math.cos(tilt)
    west = np.cos(lat) * np.sin(turn)
    north = np.sin(lat) * math.cos(tilt) - out * math.sin(tilt)
    return np.stack(
        np.broadcast_arrays(globe.distance - height * towards, height * west, height * north), axis=-1
    )


def pixels_of(wcs, points, axes=None):
    """The pixels (..., 2) of ``points``, as from_observer has them, on the
    image with the 2D ``wcs``; NaN off its sky. An RA/Dec image needs the
    ``axes`` of the Sun it has (observer.solar_axes)."""
    points = np.asarray(points, dtype=float)
    if wcs_kind(wcs) != "solar":
        points = points @ axes  # (along RA/Dec's)
    x, y, z = np.moveaxis(points, -1, 0)
    lon, lat = np.degrees(np.arctan2(y, x)), np.degrees(np.arctan2(z, np.hypot(x, y)))
    scales = unit_scales(wcs)
    px, py = wcs.wcs_world2pix(np.ravel(lon) / scales[0], np.ravel(lat) / scales[1], 0)
    return np.stack([px, py], axis=-1).reshape(*lon.shape, 2)


def globe_on(image, header, when, wcs):
    """The :class:`Globe` that the image with ``header`` and the 2D ``wcs``
    (the file ``image``, or None) saw at ``when``, and what gives the pixels
    of its points on it: a function of points as from_observer has them."""
    from .observer import sun_axes

    axes = None if wcs_kind(wcs) == "solar" else sun_axes(image, header, when)
    return globe_seen(header, when), lambda points: pixels_of(wcs, points, axes)


def north_of(place):
    """The direction (dx, dy) on an image of the Sun's north, from what gives
    the pixels of a globe's points on it (globe_on)."""
    centre, north = place(np.array([[AU_M / R_SUN_M, 0.0, 0.0], [AU_M / R_SUN_M, 0.0, 1.0]]))
    return tuple(north - centre)


def compass_at(wcs, x, y):
    """The directions (dx, dy) on the image with the 2D ``wcs`` of north and
    of east at its pixel (x, y): the sky's, in Solar X/Y the Sun's. At the
    reference pixel, where that one is off the sky."""
    west = -1.0 if wcs_kind(wcs) == "solar" else 1.0  # (Solar X grows to the west)
    for at in ((x, y), np.array(wcs.wcs.crpix[:2]) - 1):
        lon, lat = (float(value) for value in wcs.wcs_pix2world(*at, 0))
        if math.isfinite(lon) and math.isfinite(lat):
            break
    step = 1e-3 / unit_scales(wcs)[1]
    across = west * step / max(math.cos(math.radians(lat * unit_scales(wcs)[1])), 1e-6)
    px, py = wcs.wcs_world2pix([lon, lon + across], [lat + step, lat], 0)
    return tuple((float(px[n] - at[0]), float(py[n] - at[1])) for n in (0, 1))


def _parallel(globe, lat, edge):
    """The Stonyhurst longitudes of the parallel ``lat`` that the observer
    sees, a point every STEP: up to the limb, where it is exactly."""
    tilt = math.radians(globe.lat)
    across = math.cos(math.radians(lat)) * math.cos(tilt)
    half = (edge - math.sin(math.radians(lat)) * math.sin(tilt)) / across if across > 1e-9 else math.inf
    if half >= 1:
        return np.array([])
    half = 180.0 if half <= -1 else math.degrees(math.acos(half))
    return globe.lon + np.linspace(-half, half, 2 * math.ceil(half / STEP) + 1)


def _meridian(globe, lon, edge, top):
    """The latitudes of the meridian ``lon`` that the observer sees, between
    -``top`` and ``top``."""
    tilt, turn = math.radians(globe.lat), math.radians(lon - globe.lon)
    size = math.hypot(math.sin(tilt), math.cos(tilt) * math.cos(turn))
    if size <= edge:
        return np.array([])
    middle = math.degrees(math.atan2(math.sin(tilt), math.cos(tilt) * math.cos(turn)))
    half = math.degrees(math.acos(edge / size))
    low, high = max(middle - half, -top), min(middle + half, top)
    if low >= high:
        return np.array([])
    return np.linspace(low, high, math.ceil((high - low) / STEP) + 1)


class GlobeGrid(NamedTuple):
    """The lines of a grid on the globe, as from_observer has their points."""

    lines: list  # of arrays (n, 3): the meridians, then the parallels
    limb: np.ndarray  # (n, 3)
    lons: list  # the longitudes with a meridian, in the grid's own frame
    lats: list  # the latitudes with a parallel
    # Four places on each line for every one that crosses it, from a crossing
    # on (its name may stand at the others): (line, place, 3), NaN if not seen
    lon_places: np.ndarray
    lat_places: np.ndarray


def globe_grid(globe, spacing, zero=0.0):
    """The :class:`GlobeGrid` with a line every ``spacing`` degrees that the
    observer of ``globe`` sees. ``zero`` is the longitude the Stonyhurst
    longitude 0 has in the grid's frame (meridian_zero, for Carrington's)."""
    edge = 1 / globe.distance  # (a point is seen if it is more than this towards the observer)
    lats = list(range(-90 + spacing, 90, spacing))
    # (from the far side round to it: the seen ones are in order, east to west)
    first = math.ceil((globe.lon + zero - 180) / spacing)
    all_lons = [spacing * n for n in range(first, first + round(360 / spacing))]
    lines, lons = [], []
    for lon in all_lons:
        # (at a pole only one in 30 degrees: the others would run together)
        seen = _meridian(globe, lon - zero, edge, 90 if lon % 30 == 0 else lats[-1])
        if len(seen):
            lines.append(from_observer(globe, lon - zero, seen))
            lons.append(lon)
    parallels = [(lat, _parallel(globe, lat, edge)) for lat in lats]
    lines += [from_observer(globe, seen, lat) for lat, seen in parallels if len(seen)]

    def places(lon, lat):
        points = from_observer(globe, np.subtract(lon, zero), lat)
        points[globe.distance - points[..., 0] <= edge] = np.nan
        return points

    # (on the side facing the observer, that is where there is room for names)
    near = [lon for lon in all_lons if abs(lon - zero - globe.lon) <= 90]
    lon_places = places(np.reshape(lons, (-1, 1)), np.arange(4 * len(lats) - 3) * spacing / 4 + lats[0])
    lat_places = places(np.arange(4 * len(near) - 3) * spacing / 4 + near[0], np.reshape(lats, (-1, 1)))
    # (the limb: where the line of sight touches the surface)
    around, size = np.radians(np.arange(0, 360 + STEP, STEP)), math.sqrt(1 - edge**2)
    limb = np.stack(
        [np.full(len(around), globe.distance - edge), size * np.sin(around), size * np.cos(around)], axis=-1
    )
    return GlobeGrid(lines, limb, lons, lats, lon_places, lat_places)


EQUATOR = "Equator"  # (a longitude has the name "0°")


def longitude_name(lon, carrington=False):
    """``lon`` as a grid's label: "E30", "W15", "0°"; Carrington's "210°"."""
    if carrington:
        return f"{lon % 360:.0f}°"
    lon = (lon + 180) % 360 - 180
    return f"{'W' if lon > 0 else 'E'}{abs(lon):.0f}" if lon % 180 else f"{abs(lon):.0f}°"


def latitude_name(lat):
    """``lat`` as a grid's label: "N15", "S30", EQUATOR."""
    return f"{'N' if lat > 0 else 'S'}{abs(lat):.0f}" if lat else EQUATOR
