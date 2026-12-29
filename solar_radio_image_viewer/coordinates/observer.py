"""Where the telescope of an image was, and the Sun as it saw it.

The conversion to helioprojective (helioprojective.py) looks at the Sun from
the telescope's site, not from the Earth's centre: the two directions differ
by the Sun's parallax, up to 8.8 arcsec. ``sun_radec`` gives the Sun's RA and
Dec as that conversion has them (the direction it makes Solar X = Y = 0), for
whatever else places the Sun in an RA/Dec image: the phase centre shift and
the solar disk drawn on an image.

Nothing here loads CASA, sunpy or matplotlib until it is used: the viewer's
window imports this module.
"""

import logging
import os
import threading
from concurrent.futures import BrokenExecutor, CancelledError

import astropy.units as u
import numpy as np
from astropy.coordinates import (
    GCRS,
    CartesianDifferential,
    CartesianRepresentation,
    EarthLocation,
    HeliocentricMeanEcliptic,
    SkyCoord,
)
from astropy.io import fits
from astropy.time import Time

from ..processing.fits_io import readable_image_path
from ..processing.image_meta import header_time, utc_time

logger = logging.getLogger(__name__)


def IA():
    """A CASA image tool."""
    from ..processing.dependencies import IA as tool

    return tool()


KNOWN_OBSERVATORIES = ("LOFAR", "MWA", "MEERKAT", "GMRT", "UGMRT")
RADEC_HISTORY = "Converted from Helioprojective to RA/Dec with SolarViewer"
OBSERVER_KEYS = ("HGLN_OBS", "HGLT_OBS", "DSUN_OBS")
_ECLIPTIC_KEYS = ("HAEX_OBS", "HAEY_OBS", "HAEZ_OBS")
_CARRINGTON_KEYS = ("CRLN_OBS", "CRLT_OBS", "DSUN_OBS")
_SUN_RADIUS = 6.957e8  # metres
_SDO_AWAY = 0.03  # degrees: its orbit is within 0.017 of the Earth, as the Sun sees it
_OLD_CARRINGTON = 0.0819  # degrees that Carrington's longitude is too high by in the headers of SDO's first years
EARTH_TURNS = 7.292115e-5  # radians a second


def _header_site(header):
    """Where the FITS ``header`` says the telescope was (its OBSGEO-X, -Y and
    -Z), or None if it says nothing that can be: a station's place in its
    array, say. From the Earth's centre that is its radius or more, though one
    of the three may be small (LOFAR is 461 km from the plane of Greenwich)."""
    try:
        place = [float(header[f"OBSGEO-{axis}"]) for axis in "XYZ"]
    except (KeyError, TypeError, ValueError):
        return None
    if not np.linalg.norm(place) > 6e6:  # (nor NaN)
        return None
    return EarthLocation.from_geocentric(*place, unit=u.m)


def get_Earthlocation(fits_file="", lat=None, long=None, height=None, observatory=None):
    if not fits_file or os.path.isdir(fits_file):
        header = {}  # no file, or a CASA image: it has no OBSGEO keywords to read
    else:
        fits_file = readable_image_path(fits_file)
        header = fits.getheader(fits_file)
    POS = None
    if observatory is not None:
        if observatory.upper() == "LOFAR":
            lat = "52:55:53.90"
            long = "06:51:56.95"
            height = 50.16
        elif observatory.upper() == "MWA":
            lat = "-26:42:12.09"
            long = "116:40:14.84"
            height = 375.75
        elif observatory.upper() == "MEERKAT":
            lat = "-30:42:47.36"
            long = "21:26:38.09"
            height = 1050.82
        elif observatory.upper() == "GMRT" or observatory.upper() == "UGMRT":
            lat = "19:05:26.21"
            long = "74:02:59.90"
            height = 639.68
        else:
            logger.warning("The observatory %s is not known: trying the latitude and longitude", observatory)
    if lat is not None and long is not None and height is not None:
        POS = EarthLocation.from_geodetic(lon=long, lat=lat, height=height)

    if lat is None or long is None or height is None:
        POS = _header_site(header)
        if POS is None and "OBSGEO-X" in header:
            logger.warning("Invalid telescope position in the header: looking the observatory up")
            try:
                lat, long, height, observatory = _casa_telescope(fits_file)
                POS = EarthLocation.from_geodetic(lon=long, lat=lat, height=height)
            except Exception as e:
                logger.error(f"{str(e)}")
        # (no OBSGEO keywords: not an error, _seen_from has a backup)
    return POS


def day_alone(header):
    """Whether the FITS ``header`` gives the day its image was taken, but not
    the time."""
    text = header_time(header)
    return utc_time(text) is None and utc_time(f"{text}T00:00:00") is not None


def observed_at(header):
    """When the image with the FITS ``header`` was observed (a Time; the start
    of the day if it gives the day alone, see day_alone), or None if it does
    not say: for the solar disk and what is drawn with it. Raises ValueError
    for a date that cannot be read."""
    text = header_time(header)
    return None if text is None else Time(utc_time(text) or text)


def image_time(header):
    """When the image with the FITS ``header`` was taken (a Time), its day and
    its time together or written apart. Raises ValueError, which says why, for
    one that does not say, or gives the day alone: the Sun moves by a degree
    in one."""
    text = header_time(header)
    if text is None:
        raise ValueError("The image does not say when it was taken (it has no DATE-OBS)")
    if day_alone(header):
        raise ValueError(
            f"The image gives the day it was taken, {text}, but not the time: "
            "the Sun moves by a degree in a day"
        )
    when = utc_time(text)
    if when is None:
        raise ValueError(f"The time of the image cannot be read (its DATE-OBS is {text})")
    return Time(when)


def in_space(site, times):
    """Where the ``site`` on the Earth (an EarthLocation; None: the Earth's
    centre) is at ``times`` (a Time, of one time or several): a SkyCoord in
    GCRS, with its velocity. EarthLocation.get_gcrs reads the table of the
    Earth's rotation first, up to a second in each process: this takes UTC for
    UT1 instead, up to 400 m or 0.0006 arcsec of where the Sun is."""
    import erfa

    tt = times.tt.jd1, times.tt.jd2
    sky = erfa.pnm06a(*tt)
    earth = erfa.rz(erfa.gst06(times.utc.jd1, times.utc.jd2, *tt, sky), sky)
    place = np.zeros(3) if site is None else np.array([axis.to_value(u.m) for axis in site.geocentric])
    place = place @ earth  # (the inverse turn of each time)
    speed = np.cross(EARTH_TURNS * earth[..., 2, :], place)
    moving = CartesianDifferential(speed.T, unit=u.m / u.s)
    return SkyCoord(GCRS(CartesianRepresentation(place.T, unit=u.m, differentials=moving), obstime=times))


def _at_rest(position, obstime):
    """``position`` (of a GCRS frame) as an observer, without a velocity:
    only a telescope's site gives one."""
    return SkyCoord(
        position.with_differentials(CartesianDifferential([0, 0, 0] * u.km / u.s)),
        frame=GCRS(obstime=obstime),
    )


def observer_angles(header, obstime):
    """Where the observer of the image with the FITS ``header``, taken at
    ``obstime``, was, if it says: its OBSERVER_KEYS (Stonyhurst's longitude and
    latitude in degrees, the distance from the Sun in metres); else None.

    SDO's place is best known by where in the ecliptic it is, as sunpy has it
    too: the angles beside that, in images of AIA, put the Sun up to 50 arcsec
    off in RA and Dec. Those of HMI, and AIA's synoptic ones, have Carrington's
    longitude instead."""

    def numbers(keys, far=lambda place: place[-1]):
        """Those of the ``keys``, if they are there and ``far`` from the Sun."""
        try:
            place = [float(header[key]) for key in keys]
        except (KeyError, TypeError, ValueError):
            return None
        return place if np.isfinite(place).all() and far(place) > _SUN_RADIUS else None

    angles = numbers(OBSERVER_KEYS)
    if not str(header.get("TELESCOP", "")).startswith("SDO"):
        return angles
    ecliptic, carrington = numbers(_ECLIPTIC_KEYS, np.linalg.norm), numbers(_CARRINGTON_KEYS)
    if ecliptic:
        from sunpy.coordinates import HeliographicStonyhurst

        place = SkyCoord(CartesianRepresentation(*ecliptic, unit=u.m), frame=HeliocentricMeanEcliptic(obstime=obstime))
        place = place.transform_to(HeliographicStonyhurst(obstime=obstime))
        return [float(place.lon.deg), float(place.lat.deg), float(place.radius.to_value(u.m))]
    if angles or not carrington:
        return angles
    from sunpy.coordinates import sun

    # (it is that of T_OBS: the Sun turns by more than SDO is away in two minutes)
    middle = utc_time(header_time({"T_OBS": header.get("T_OBS")}))
    longitude = (carrington[0] - sun.L0(obstime if middle is None else Time(middle)).deg + 180) % 360 - 180
    if longitude > _SDO_AWAY:
        longitude -= _OLD_CARRINGTON
    return [float(longitude), *carrington[1:]] if abs(longitude) < _SDO_AWAY else None


def _observer_from_header(header, obstime):
    """The observer of the image with the FITS ``header`` in GCRS, or None if
    it does not say where that was (see observer_angles)."""
    angles = observer_angles(header, obstime)
    if angles is None:
        return None
    from sunpy.coordinates import HeliographicStonyhurst

    lon, lat, distance = angles
    observer = SkyCoord(lon * u.deg, lat * u.deg, distance * u.m, frame=HeliographicStonyhurst(obstime=obstime))
    return _at_rest(observer.transform_to(GCRS(obstime=obstime)).cartesian, obstime)


def _telescope_name(header, casa_name):
    """The telescope's name as the image has it: its TELESCOP, or the name
    CASA gives it (a CASA image has no header); None for an image with
    neither."""
    for name in (header.get("TELESCOP"), casa_name):
        name = "" if name is None else str(name).strip()
        if name and name.upper() not in ("UNKNOWN", "NONE", "N/A"):
            return name
    return None


def names_its_observer(header):
    """Whether the image with ``header`` is one convert_hpc_to_radec wrote:
    it is as its observer saw it, wherever its telescope is."""
    return any(RADEC_HISTORY in str(line) for line in header.get("HISTORY", []))


def _seen_from(fits_file, header, obstime):
    """The observer of the image in GCRS, and the name of its telescope
    (None for an image that names none)."""
    # What convert_hpc_to_radec wrote is as its observer saw it, which is
    # the Earth's centre for a file from before it recorded that
    if names_its_observer(header):
        observer = _observer_from_header(header, obstime)
        if observer is None:
            observer = in_space(None, obstime)
        return observer, header.get("TELESCOP")
    site, name = telescope_site(fits_file, header)
    return in_space(site, obstime), name


def _casa_telescope(image):
    """What CASA has of the telescope of ``image``: extract_telescope_position
    of its summary. CASA fails at the summary of an image with a beam for each
    plane but no rest frequency (see image_meta._summary): what it says of the
    telescope is then written from the coordinate system, where it has it from."""
    ia_tool = IA()
    ia_tool.open(image)
    try:
        said = ia_tool.summary(list=False, verbose=True)
    except RuntimeError:
        record = ia_tool.coordsys().torecord()
        said = {"messages": [f"Telescope: {record.get('telescope')}"]}
        if "telescopeposition" in record:
            lon, lat, radius = (record["telescopeposition"][part]["value"] for part in ("m0", "m1", "m2"))
            place = np.array([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)]) * radius
            said["messages"].append(f"Telescope position: [{'m, '.join(map(str, place))}m] (ITRF)")
    finally:
        ia_tool.close()
    return extract_telescope_position(said)


def telescope_site(fits_file, header):
    """Where the telescope of the image was, an EarthLocation, and its name
    (None for an image that names none). Raises RuntimeError for an image
    that does not say."""
    lat, long, height, named = _casa_telescope(readable_image_path(fits_file))
    # (the places kept here are of these observatories only; any other is
    # still named in what is returned, so the Solar X/Y file keeps its name)
    observatory = named if str(named).upper() in KNOWN_OBSERVATORIES else None
    POS = get_Earthlocation(fits_file=fits_file, observatory=observatory)
    if POS is None and None not in (lat, long, height):
        # The backup: the image names a telescope CASA knows the place of (the
        # VLA, ALMA, OVRO-LWA...) and has no OBSGEO keywords, as a CASA image
        # never has. It is what CASA writes in them when it exports to FITS.
        POS = EarthLocation.from_geodetic(lon=long, lat=lat, height=height)
        logger.info("No telescope position in the header of %s: using CASA's (%s, %s, %.0f m)", fits_file, lat, long, height)
    if POS is None:
        raise RuntimeError(NO_SITE)
    return POS, observatory or _telescope_name(header, named)


NO_SITE = "The image does not say where the telescope was"
# What of a FITS header says where its telescope was
SITE_KEYS = (
    "TELESCOP", "OBSGEO-X", "OBSGEO-Y", "OBSGEO-Z", "OBSGEO-L", "OBSGEO-B", "OBSGEO-H",
)
# Those values, or a CASA image and its time of change -> what telescope_site says; None for NO_SITE
_telescopes = {}


def _keep(known, key, value):
    """``value`` for ``key`` in ``known``, which the one that came first leaves once there
    are 64. (Another thread may be at it, too.)"""
    if len(known) >= 64:
        known.pop(list(known)[0], None)
    known[key] = value


def _telescope_of(fits_file, header):
    """``telescope_site``, once for all images whose headers say the same of
    their telescope, and for each CASA image: CASA opens the image for it,
    unless its header says well enough where that was."""
    if header:
        said = tuple(str(header.get(name)) for name in SITE_KEYS)
    else:
        said = os.path.abspath(fits_file), os.path.getmtime(fits_file)
    if said not in _telescopes:
        site = site_in_header(header)
        try:
            found = _by_casa(fits_file, header) if site is None else (site, _telescope_name(header, None))
        except RuntimeError as e:
            if str(e) != NO_SITE:
                raise
            found = None
        _keep(_telescopes, said, found)
    if _telescopes[said] is None:
        raise RuntimeError(NO_SITE)
    return _telescopes[said]


def _by_casa(fits_file, header):
    """``telescope_site``, on a thread beside the main one by one of the processes that a
    series is read in: CASA may not be used on two threads at once."""
    if threading.current_thread() is threading.main_thread():
        return telescope_site(fits_file, header)
    from ..processing.series_pool import series_pool

    return series_pool.submit(__name__, "_quietly", telescope_site, fits_file, header).result()


def find_telescope(image, header):
    """Have it known where the telescope of ``image`` was, if it says so: to call before
    ``sun_radec`` on a thread beside the main one. Raises an error of concurrent.futures if
    the process that asks CASA ends over it, which to ``sun_radec`` is an image that does not
    say, once and for all."""
    from ..processing.planes import cube_of

    try:
        if not names_its_observer(header):
            _telescope_of(cube_of(image)[0], header)
    except (BrokenExecutor, CancelledError):
        raise
    except Exception as e:
        logger.info("Where the telescope of %s was is not known: %s", image, e)


def site_in_header(header):
    """Where the telescope was, if the FITS ``header`` says so well enough for
    telescope_site to go by it: that place, without CASA; else None."""
    name = str(header.get("TELESCOP") or "").strip()
    if name.upper() in KNOWN_OBSERVATORIES:
        return get_Earthlocation(observatory=name)
    return _header_site(header)


def solar_axes(observer, obstime):
    """Where the Sun's centre, the Sun's west and its north are at ``obstime``
    for ``observer`` (a place in GCRS; None: the Earth's centre): three unit
    vectors in RA/Dec, the rows of the matrix that makes a direction in
    Solar X/Y (x towards the Sun, y west, z north) of one in RA/Dec. Several
    times, with a place for each, take little longer than one: a matrix each."""
    from sunpy.coordinates import Helioprojective

    if observer is None:
        observer = in_space(None, obstime)
    times = np.atleast_1d(obstime)
    count = len(times)
    twice = np.tile(np.arange(count), 2)
    observer, times = np.atleast_1d(observer)[twice], times[twice]
    # The centre and a point north of it (at the Sun's distance: a position
    # needs one to be moved to the other frame)
    points = SkyCoord(
        np.zeros(2 * count) * u.deg,
        np.repeat([0, 0.1], count) * u.deg,
        distance=observer.hcrs.distance,
        frame=Helioprojective(observer=observer, obstime=times),
    ).transform_to(
        GCRS(
            obstime=times,
            obsgeoloc=observer.cartesian.without_differentials(),
            obsgeovel=observer.velocity.to_cartesian(),
        )
    )
    centre, north = points.represent_as("unitspherical").to_cartesian().xyz.value.T.reshape(2, count, 3)
    north = north - np.sum(north * centre, axis=1, keepdims=True) * centre
    north /= np.linalg.norm(north, axis=1, keepdims=True)
    # (north up, west is to the right: against the sense of RA)
    axes = np.stack([centre, np.cross(centre, north), north], axis=1)
    return axes[0] if obstime.isscalar else axes


def radec_of(direction):
    """RA and Dec, in degrees, of a direction given as a vector."""
    x, y, z = direction
    return float(np.rad2deg(np.arctan2(y, x)) % 360), float(np.rad2deg(np.arctan2(z, np.hypot(x, y))))


def solar_north_angle(axes):
    """The position angle of the Sun's north, in degrees east of celestial
    north, from ``axes`` (see solar_axes): the P angle, as the image's
    observer has it, from the north of the image's RA and Dec (J2000)."""
    centre, _west, north = axes
    east = np.cross([0, 0, 1], centre)
    up = np.cross(centre, east)
    return float(np.rad2deg(np.arctan2(north @ east, north @ up)))


_sun_seen = {}  # (image, its time of change, obstime) -> _sun_for's answer
_silent = threading.local()  # (by threads: more than one may ask)
logger.addFilter(lambda _record: not getattr(_silent, "now", False))


def _quietly(call, *args):
    """``call(*args)`` without what it logs: the conversion says once which
    observatory it matched, a disk drawn on every image and every frame of a
    video would say it each time."""
    before, _silent.now = getattr(_silent, "now", False), True
    try:
        return call(*args)
    finally:
        _silent.now = before


def sun_radec(image, header, obstime):
    """The RA and Dec (degrees) of the Sun's centre at ``obstime`` (a Time)
    for the image at the path ``image`` with the FITS ``header`` (any mapping;
    empty for a CASA image), and who saw it: the telescope's name, "the
    telescope" for one with a position and no name, or None.

    It is the Sun as ``convert_to_hpc`` has it: seen from the telescope the
    image names (``_seen_from``), the direction that conversion makes
    Solar X = Y = 0. For an image that does not say where the telescope was
    (the conversion refuses it), or without a path, it is the Sun seen from
    the Earth's centre, and the name is None."""
    return _sun_for(image, header, obstime)[0]


def sun_axes(image, header, obstime):
    """The Sun's axes in RA/Dec (see solar_axes) for the image that
    ``sun_radec`` gives the Sun's centre for, whose arguments these are."""
    axes = _sun_for(image, header, obstime)[1]
    return solar_axes(None, obstime) if axes is None else axes


def _sun_for(image, header, obstime):
    """(sun_radec's answer, the axes it is from: None for the Sun seen from
    the Earth's centre)."""
    from ..processing.planes import cube_of

    try:
        image, _plane = cube_of(image)  # (the plane of a cube is not a file)
        key = (os.path.abspath(image), os.path.getmtime(image), obstime.isot)
    except (OSError, TypeError):
        key = None
    if key in _sun_seen:
        return _sun_seen[key]
    axes = None
    if key is not None:
        try:
            axes, name = _quietly(_axes_seen, image, header if header is not None else {}, obstime)
        except Exception as e:
            logger.info("The Sun as seen from the Earth's centre for %s: %s", image, e)
    if axes is None:
        from astropy.coordinates import get_sun

        sun = get_sun(obstime)
        answer = (float(sun.ra.deg), float(sun.dec.deg), None), None
    else:
        answer = (*radec_of(axes[0]), name or "the telescope"), axes
    if key is not None:
        _keep(_sun_seen, key, answer)
    return answer


def why_not_turned(image, header, when, to_solar):
    """Why the image at the path ``image`` cannot be turned to Solar XY
    (``to_solar``), or from that to RA/Dec, in words for the user; "" if it
    can. ``header`` is its FITS header; a CASA image has none, and was taken
    at ``when`` (a Time; None if it does not say)."""
    try:
        when = image_time(header) if header else when
    except ValueError as e:
        return str(e)
    if when is None:
        return "The image does not say when it was taken"
    if to_solar and not _says_where_it_was(image, header or {}):
        return NO_SITE
    return ""


def _says_where_it_was(image, header):
    """Whether the image says where its telescope, or its observer, was: known
    without the Sun's place, which takes a tenth of a second at the first
    image."""
    if names_its_observer(header) or site_in_header(header) is not None:
        return True
    try:
        _telescope_of(image, header)
    except Exception as e:
        logger.info("Where the telescope of %s was is not known: %s", image, e)
        return False
    return True


def _axes_seen(image, header, obstime):
    """The Sun's axes (see solar_axes) as who took the image saw them, and the
    name of its telescope (None for an image that names none)."""
    if names_its_observer(header):
        observer, name = _seen_from(image, header, obstime)
        return solar_axes(observer, obstime), name
    from .sun_seen import axes_from

    site, name = _telescope_of(image, header)
    return axes_from(site, obstime), name


def itrf_to_geodetic(x, y, z, scale_factor=1.0):
    """
    Convert ITRF (International Terrestrial Reference Frame) coordinates to geodetic coordinates.

    ITRF coordinates are Earth-centered, Earth-fixed Cartesian coordinates.
    Typical ITRF coordinates are in the range of millions of meters from the Earth's center.
    For example, a point on the Earth's surface might have ITRF coordinates like:
    X = 4075539.5, Y = 931735.8, Z = 4801629.6 (in meters)

    Parameters
    ----------
    x : float
        X coordinate in meters.
    y : float
        Y coordinate in meters.
    z : float
        Z coordinate in meters.
    scale_factor : float, optional
        Scale factor to apply to the coordinates. Default is 1.0.
        This is useful if the coordinates are provided in different units.

    Returns
    -------
    lat : str
        Latitude in the format "DD:MM:SS.SS".
    long : str
        Longitude in the format "DD:MM:SS.SS".
    height : float
        Height in meters above the WGS84 ellipsoid.

    Examples
    --------
    >>> lat, long, height = itrf_to_geodetic(4075539.5, 931735.8, 4801629.6)
    >>> print(lat, long, height)
    '49:08:42.04' '12:52:38.85' 669.13
    """
    try:
        # Apply scale factor if provided
        x = x * scale_factor
        y = y * scale_factor
        z = z * scale_factor

        # Use astropy's EarthLocation for the conversion if available
        try:
            # Create EarthLocation object from ITRF coordinates
            location = EarthLocation.from_geocentric(x, y, z, unit=u.m)

            # Get latitude and longitude in degrees
            lat_deg = location.lat.deg
            lon_deg = location.lon.deg
            height = location.height.value  # in meters

        except Exception as e:
            logger.error(f"Error {str(e)}. Falling back to manual calculation.")
            # Fall back to manual calculation if astropy is not available
            # WGS84 ellipsoid parameters
            a = 6378137.0  # semi-major axis in meters
            f = 1 / 298.257223563  # flattening
            b = a * (1 - f)  # semi-minor axis
            e_sq = 1 - (b / a) ** 2  # eccentricity squared

            # Calculate longitude (easy)
            longitude = np.arctan2(y, x)

            # Iterative calculation of latitude and height
            p = np.sqrt(x**2 + y**2)

            # Initial guess
            latitude = np.arctan2(z, p * (1 - e_sq))

            # Iterative improvement
            for _ in range(5):  # Usually converges in a few iterations
                N = a / np.sqrt(1 - e_sq * np.sin(latitude) ** 2)
                height = p / np.cos(latitude) - N
                latitude = np.arctan2(z, p * (1 - e_sq * N / (N + height)))

            # Convert to degrees
            lat_deg = np.degrees(latitude)
            lon_deg = np.degrees(longitude)

        # Convert decimal degrees to DD:MM:SS.SS format
        def decimal_to_dms(decimal_degrees):
            is_negative = decimal_degrees < 0
            decimal_degrees = abs(decimal_degrees)

            degrees = int(decimal_degrees)
            decimal_minutes = (decimal_degrees - degrees) * 60
            minutes = int(decimal_minutes)
            seconds = (decimal_minutes - minutes) * 60

            # Format as DD:MM:SS.SS
            dms = f"{degrees:02d}:{minutes:02d}:{seconds:05.2f}"

            # Add negative sign if needed
            if is_negative:
                dms = f"-{dms}"

            return dms

        lat_str = decimal_to_dms(lat_deg)
        lon_str = decimal_to_dms(lon_deg)

        return lat_str, lon_str, height

    except Exception as e:
        logger.error(f"Error converting ITRF to geodetic: {str(e)}")
        import traceback

        traceback.print_exc()
        return None, None, None


def extract_telescope_position(metadata_dict):
    """
    Extract telescope position from metadata dictionary and convert to latitude, longitude, and height.

    Parameters
    ----------
    metadata_dict : dict
        Metadata dictionary containing telescope position information.

    Returns
    -------
    lat : str
        Latitude in the format "DD:MM:SS.SS".
    long : str
        Longitude in the format "DD:MM:SS.SS".
    height : float
        Height in meters above the WGS84 ellipsoid.
    observatory : str
        Observatory name if available, otherwise None.

    Examples
    --------
    >>> metadata = {'messages': [
    ...     'Telescope position: [-2.55945e+06m, 5.09537e+06m, -2.84906e+06m] (ITRF)',
    ...     'Telescope: MWA'
    ... ]}
    >>> lat, lon, height, observatory = extract_telescope_position(metadata)
    >>> print(lat, lon, height, observatory)
    '-26:42:11.95' '116:40:14.93' 377.8 'MWA'
    """
    try:
        # Extract telescope position from messages
        telescope_position = None
        observatory = None

        if "messages" in metadata_dict:
            for message in metadata_dict["messages"]:
                # Look for telescope position in the message
                if "Telescope position:" in message:
                    # Extract the position string
                    pos_start = message.find("Telescope position:") + len(
                        "Telescope position:"
                    )
                    pos_end = (
                        message.find("(ITRF)") if "(ITRF)" in message else len(message)
                    )
                    telescope_position = message[pos_start:pos_end].strip()

                # Look for telescope/observatory name
                for line in message.split("\n"):
                    if "Telescope" in line and ":" in line and "position" not in line:
                        parts = line.split(":")
                        if len(parts) > 1:
                            observatory = parts[1].strip()
                            break

        # If observatory is still None, check if it's directly in the metadata
        if observatory is None and "observatory" in metadata_dict:
            observatory = metadata_dict["observatory"]

        if telescope_position is None:
            logger.info("The telescope's position is not in the header")
            return None, None, None, observatory

        # Extract the ITRF coordinates
        # Remove brackets and 'm' units, then split by comma
        telescope_position = telescope_position.replace("[", "").replace("]", "")
        coords = telescope_position.split(",")

        if len(coords) != 3:
            logger.error(f"Invalid telescope position format: {telescope_position}")
            return None, None, None, observatory

        # Parse the coordinates
        x = float(coords[0].replace("m", "").strip())
        y = float(coords[1].replace("m", "").strip())
        z = float(coords[2].replace("m", "").strip())
        if abs(x) < 1e6 and abs(y) < 1e6 and abs(z) < 1e6:
            # (LOFAR's images have a station's place in the array here)
            logger.info(f"Not a position on the Earth: {telescope_position}")
            if observatory.upper() == "LOFAR":
                logger.info("Observatory matched with LOFAR")
                lat = "52:55:53.90"
                lon = "06:51:56.95"
                height = 50.16
            elif observatory.upper() == "MWA":
                logger.info("Observatory matched with MWA")
                lat = "-26:42:12.09"
                lon = "116:40:14.84"
                height = 375.75
            elif observatory.upper() == "MEERKAT":
                logger.info("Observatory matched with MEERKAT")
                lat = "-30:42:47.36"
                lon = "21:26:38.09"
                height = 1050.82
            elif observatory.upper() == "GMRT" or observatory.upper() == "UGMRT":
                logger.info("Observatory matched with uGMRT")
                lat = "19:05:26.21"
                lon = "74:02:59.90"
                height = 639.68
            else:
                logger.info("%s is not one of the known telescopes", observatory)
                return None, None, None, observatory
        else:
            # Convert ITRF coordinates to latitude, longitude, and height
            lat, lon, height = itrf_to_geodetic(x, y, z)

        return lat, lon, height, observatory

    except Exception as e:
        logger.error(f"Error extracting telescope position: {str(e)}")
        import traceback

        traceback.print_exc()
        return None, None, None, None
