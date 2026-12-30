"""Where the telescope of an image was, and the Sun as it saw it.

The conversion to helioprojective (helioprojective.py) looks at the Sun from
the telescope's site, not from the Earth's centre: the two directions differ
by the Sun's parallax, up to 8.8 arcsec. ``sun_radec`` gives the RA and Dec
that its centre had for the telescope, in J2000, as a catalogue would have them.
``sun_axes`` gives the Sun in the RA/Dec that an image has, which can be others
(``own_sun``): by these the conversion goes, as does whatever else places the
Sun in an RA/Dec image, such as the solar disk drawn on it.

Nothing here loads CASA, sunpy or matplotlib until it is used: the viewer's
window imports this module.
"""

import logging
import os
import re
import threading
from concurrent.futures import BrokenExecutor, CancelledError
from typing import NamedTuple

import astropy.units as u
import numpy as np
from astropy.coordinates import (
    GCRS,
    CartesianRepresentation,
    EarthLocation,
    HeliocentricMeanEcliptic,
    SkyCoord,
    get_body_barycentric_posvel,
)
from astropy.io import fits
from astropy.time import Time

from ..processing.fits_io import readable_image_path
from ..processing.image_meta import casa_info, casa_info_kept, header_frame, header_of_record, header_time, utc_time

logger = logging.getLogger(__name__)


def IA():
    """A CASA image tool."""
    from ..processing.dependencies import IA as tool

    return tool()


KNOWN_OBSERVATORIES = ("LOFAR", "MWA", "MEERKAT", "GMRT", "UGMRT")
# What a file written here says of how it came to its RA/Dec: with the version since 2.0
RADEC_HISTORY = "Converted from Helioprojective to RA/Dec with SolarViewer"
ORIGIN = "Solar Radio Image Viewer"  # of its files in Solar XY: with the version since 2.0, too
# What it did to an image, in the words of the HISTORY of its files: converted it to the one or the other, or moved the Sun
_STEP = re.compile(
    r"Converted to [Hh]elioprojective (?P<solar>coordinates(?= on \d{4}-| with SolarViewer)|with SolarViewer \d)|"
    r"Converted from Helioprojective to RA/Dec (?P<radec>(?:by|with) SolarViewer (?:\d|\(rotated))|"
    r"Phase cent(?:re|er) shifted with SolarViewer (?P<moved>\d|\(ephemeris)"
)
# The folders that SIMPL has WSClean work in, whose command is in the HISTORY of its images: those of
# the last round, and those of the rounds before it (img_c0), which say nothing else of SIMPL
_SIMPL = re.compile(r"/simpl_\d+_\d+|/chunks/T\d+_F[\d.]+/img(?:_c\d+)?/")
OBSERVER_KEYS = ("HGLN_OBS", "HGLT_OBS", "DSUN_OBS")
_ECLIPTIC_KEYS = ("HAEX_OBS", "HAEY_OBS", "HAEZ_OBS")
_CARRINGTON_KEYS = ("CRLN_OBS", "CRLT_OBS", "DSUN_OBS")
_SUN_RADIUS = 6.957e8  # metres
_SDO_AWAY = 0.03  # degrees: its orbit is within 0.017 of the Earth, as the Sun sees it
_OLD_CARRINGTON = 0.0819  # degrees that Carrington's longitude is too high by in the headers of SDO's first years
_POLE = 286.13, 63.87  # degrees: the RA and Dec (J2000) that the Sun's north points to (IAU 2015, sunpy's too)
_LIGHT = 299792458.0  # metres a second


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
    GCRS. EarthLocation.get_gcrs reads the table of the Earth's rotation
    first, up to a second in each process: this takes UTC for UT1 instead, up
    to 400 m or 0.0006 arcsec of where the Sun is."""
    import erfa

    tt = times.tt.jd1, times.tt.jd2
    sky = erfa.pnm06a(*tt)
    earth = erfa.rz(erfa.gst06(times.utc.jd1, times.utc.jd2, *tt, sky), sky)
    place = np.zeros(3) if site is None else np.array([axis.to_value(u.m) for axis in site.geocentric])
    place = place @ earth  # (the inverse turn of each time)
    return SkyCoord(GCRS(CartesianRepresentation(place.T, unit=u.m), obstime=times))


def angles_of(place, obstime):
    """The OBSERVER_KEYS of who was at ``place`` (as in_space has it) at ``obstime``."""
    from sunpy.coordinates import HeliographicStonyhurst

    place = place.transform_to(HeliographicStonyhurst(obstime=obstime))
    return [float(place.lon.deg), float(place.lat.deg), float(place.radius.to_value(u.m))]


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
        place = SkyCoord(CartesianRepresentation(*ecliptic, unit=u.m), frame=HeliocentricMeanEcliptic(obstime=obstime))
        return angles_of(place, obstime)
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
    return observer.transform_to(GCRS(obstime=obstime))


def _telescope_name(header, casa_name):
    """The telescope's name as the image has it: its TELESCOP, or the name
    CASA gives it (a CASA image has no header); None for an image with
    neither."""
    for name in (header.get("TELESCOP"), casa_name):
        name = "" if name is None else str(name).strip()
        if name and name.upper() not in ("UNKNOWN", "NONE", "N/A"):
            return name
    return None


def _history(header):
    """The lines of the HISTORY in the FITS ``header``. CASA writes twenty or so at each step: there
    can be thousands, for which astropy takes half as long by the cards as by the keyword."""
    if isinstance(header, fits.Header):
        return [str(card.value) for card in header.cards if card.keyword == "HISTORY"]
    lines = header.get("HISTORY") or ()
    return lines.split("\n") if isinstance(lines, str) else [str(line) for line in lines]


def telling(header):
    """The lines of the HISTORY in the FITS ``header`` by which own_sun and left_by_earlier go: few, to keep."""
    lines = _history(header)
    simpl = _SIMPL.search("".join(lines))  # (WSClean cuts its command at the end of a line)
    return ([simpl[0]] if simpl else []) + [line for line in lines if _STEP.search(line)]


def was_in_solar_xy(header):
    """Whether the image with ``header`` is one convert_hpc_to_radec wrote."""
    return any(RADEC_HISTORY in line for line in _history(header))


def names_its_observer(header):
    """...and is as its observer saw it, wherever its telescope is: all are, but
    for what CASA makes of them. It leaves out who that was: the telescope is
    then all there is to go by."""
    by_casa = str(header.get("ORIGIN")).strip().startswith("CASA")
    return was_in_solar_xy(header) and (OBSERVER_KEYS[0] in header or not by_casa)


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
    lat, long, height, named = _casa_telescope(readable_image_path(fits_file)) if fits_file else [None] * 4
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
        POS = site_in_header(header)  # (CASA, which does not know GCRS, says nothing of an image in it)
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
    if not fits_file:
        return telescope_site(None, header)  # (not kept: of the image itself CASA may know more)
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


def from_the_sun(observer):
    """Where ``observer`` (a place in GCRS, or several) is from the Sun's
    centre, in metres along the axes of RA/Dec: [..., 3]."""
    return np.moveaxis(observer.hcrs.cartesian.xyz.to_value(u.m), 0, -1)


def solar_axes(observer, obstime):
    """Where the Sun's centre, the Sun's west and its north are at ``obstime``
    for ``observer`` (a place in GCRS; None: the Earth's centre): three unit
    vectors in RA/Dec, the rows of the matrix that makes a direction in
    Solar X/Y (x towards the Sun, y west, z north) of one in RA/Dec. Several
    times, with a place for each, take little longer than one: a matrix each.

    They are those of the images in J2000 or ICRS that CASA and WSClean make: in
    these a source is where it would be seen from an Earth at rest, without the
    aberration of light. (That is in GCRS, and in astropy's get_sun, and moves the
    Sun by 20.5 arcsec: see without_aberration.) What the Sun moves in the 8
    minutes that its light takes, 0.01 arcsec, is left out."""
    centre = -from_the_sun(in_space(None, obstime) if observer is None else observer)
    centre /= np.linalg.norm(centre, axis=-1, keepdims=True)
    pole = direction_of(*_POLE)
    north = pole - np.sum(centre * pole, axis=-1, keepdims=True) * centre
    north /= np.linalg.norm(north, axis=-1, keepdims=True)
    # (north up, west is to the right: against the sense of RA)
    return np.stack([centre, np.cross(centre, north), north], axis=-2)


# How the RA/Dec are that a file has, or had before it came to be in Solar XY (left_by_earlier)
AS_IT_CAME, AS_SEEN, OF_2000 = "as it came", "as seen", "of 2000"


def left_by_earlier(header):
    """How the RA/Dec are of the file with the FITS ``header``, or, if it is in Solar XY, were before that; and
    what SolarViewer did to it, step by step: [("solar", "radec" or "moved", how it says so)].

    The versions up to 1.4 took all RA/Dec to have the aberration of light in them. So it is in those that they made
    of true Solar XY, or moved the Sun in: AS_SEEN. An image that came with others got a Solar XY that is up to 20
    arcsec beside, and there and back it was AS_IT_CAME. Those since then write true Solar XY, and RA/Dec OF_2000.

    1.0 to 1.3 left no word of it in an image of two axes that they took to Solar XY, but their ORIGIN. CASA puts its own
    in the place of that, but keeps the unit of the frequency that they wrote, if the image gave one, and "Unknown" for the
    instrument, if it named none."""
    steps = [(found.lastgroup, found[found.lastgroup]) for line in _history(header) if (found := _STEP.search(line))]
    converted = [to for to, _how in steps if to != "moved"]
    solar = converted[0] == "radec" if converted else header_frame(header) == "solar"
    origin = str(header.get("ORIGIN")).strip()
    theirs = header.get("FREQUNIT") == "Hz" or header.get("INSTRUME") == "Unknown"
    lost = "solar" not in converted and (origin == ORIGIN or origin.startswith("CASA") and theirs)
    kind = AS_SEEN if solar and not lost else AS_IT_CAME
    for to, how in steps:
        since, solar = how[-1].isdigit(), solar if to == "moved" else to == "solar"
        if since or to == "moved":
            kind = OF_2000 if since and not solar else AS_SEEN
    return kind, steps


def beside_the_sun(header):
    """Whether the places in the image in Solar XY with the FITS ``header`` are up to 20 arcsec beside where they
    belong, because an earlier version converted it."""
    return left_by_earlier(header)[0] != AS_SEEN


class OwnSun(NamedTuple):
    """How the RA/Dec of an image have the Sun, where that is not as in a catalogue of J2000,
    seen from its telescope."""

    aberration: bool = False  # with the aberration of light: as much as 20.5 arcsec further on
    for_the_earth: bool = False  # as the Earth's centre would see it, up to 9 arcsec beside
    on_reference: bool = False  # its centre is on the reference pixel, whatever has it there
    whose: str = ""  # who reckoned it for the Earth's centre


def own_sun(header, when=None):
    """The :class:`OwnSun` of the image with the FITS ``header``, taken at ``when``. What says
    J2000 or ICRS may have it otherwise all the same:

    - the files that SolarViewer up to 1.4 converted from Solar XY, or moved the Sun in to
      where it had it then (left_by_earlier). 1.0 had it for the Earth's centre, and so had 1.2
      where it moved it, in the words of 1.3 and 1.4: the reference pixel tells;
    - the images of pipelines that calibrate the Sun to be where they reckon it, for the
      Earth's centre, and move it to the reference pixel: SIMPL of LOFAR (by astropy's
      get_body; RECENTRE is what it went by, "none" if it moved nothing, as in the rounds
      before the last, whose images have no word of it), P-AIRCARS of MWA
      (get_sun) and MeerSOLAR of MeerKAT (Horizons, without the aberration). That holds
      until SolarViewer has moved the Sun in such a file."""
    if str(header.get("RADESYS") or header.get("RADECSYS")).strip().upper() == "GCRS":
        return OwnSun(aberration=True)
    kind, steps = left_by_earlier(header)
    how = [how for to, how in steps if to != "solar"]
    if how:
        if how[-1].startswith("by"):
            return OwnSun(kind == AS_SEEN, True, whose="SolarViewer 1.0")
        if kind == AS_SEEN and "ephemeris" in how[-1] and _points_to_the_sun(header, when):
            return OwnSun(True, True, True, "SolarViewer 1.2")
        if kind == AS_IT_CAME and _came_from_a_pipeline(header, steps, when):
            return OwnSun(True, True, whose="the pipeline")
        return OwnSun(aberration=kind == AS_SEEN)
    if "SIMPLVER" in header or _SIMPL.search("".join(_history(header))):
        return OwnSun(True, True, str(header.get("RECENTRE") or "none").strip().lower() != "none", "the pipeline")
    pipeline = str(header.get("PIPELINE") or "").strip().upper()
    if pipeline in ("P-AIRCARS", "MEERSOLAR"):
        return OwnSun(pipeline == "P-AIRCARS", True, True, "the pipeline")
    return OwnSun()


def _came_from_a_pipeline(header, steps, when=None, axes=None):
    """Whether the image with the FITS ``header``, which has the RA/Dec it came with (left_by_earlier, whose ``steps``
    these are), came from a pipeline that has the Sun as SIMPL has it (own_sun). The keywords that say so are lost
    on the way to Solar XY; the folders of SIMPL in the HISTORY are not. Where that is lost, too, and for MWA, whose
    P-AIRCARS leaves no word there, it is a guess: it did if the reference pixel is where they put it. (1.3 and 1.4 put
    it on the Sun as the telescope saw it, in all images that they took back to RA/Dec: nothing tells in those, and near
    the zenith, where the two places are one, all are guessed to be a pipeline's.)"""
    if _SIMPL.search("".join(_history(header))):
        return True
    lost = "solar" not in [to for to, _how in steps]
    return (lost or str(header.get("TELESCOP")).strip().upper() == "MWA") and _points_to_the_sun(header, when, axes)


def _points_to_the_sun(header, when=None, axes=None):
    """Whether the reference pixel of the image with the FITS ``header`` is, within an arcsecond, where
    astropy's get_sun has the Sun ``when`` it was taken: for the Earth's centre, with the aberration of
    light. ``axes``: those that made the image's Solar XY of RA/Dec."""
    from ..processing.image_meta import header_time, utc_time
    from ..processing.layer_geometry import _for_the_earth, points_to

    when = when or utc_time(header_time(header))
    if when is None:
        return False
    there = points_to(header)
    return (there if axes is None else there @ axes) @ _for_the_earth(Time(when), True) > np.cos(np.deg2rad(1 / 3600))


def without_aberration(direction, obstime):
    """The matrix that takes the aberration of light out of RA/Dec near the
    ``direction`` (a unit vector) at ``obstime``: everything there is seen up to
    20.5 arcsec further on in the direction the Earth goes in, and turned back."""
    from scipy.spatial.transform import Rotation

    going = get_body_barycentric_posvel("earth", obstime)[1].xyz.to_value(u.m / u.s) / _LIGHT
    return Rotation.from_rotvec(np.cross(going, direction)).as_matrix()


def axes_of_solar_xy(header, obstime):
    """The Sun's axes (see solar_axes) for the observer of an image in Solar XY,
    by its FITS ``header``: they make RA/Dec of its places. A file that SolarViewer
    up to 1.4 made of an image in RA/Dec has a Solar X that is 20 arcsec too small,
    as the aberration was not in that image: it goes back to the RA/Dec it had. (Those
    of a pipeline's image, which had the Sun elsewhere, go to J2000.)"""
    from ..processing.layer_geometry import _for_the_earth, least_turn

    axes = solar_axes(_observer_from_header(header, obstime), obstime)
    kind, steps = left_by_earlier(header)
    if kind == AS_SEEN:
        return axes
    before = axes @ without_aberration(axes[0], obstime)
    if kind == AS_IT_CAME and _came_from_a_pipeline(header, steps, obstime, before):
        return before @ least_turn(axes[0], _for_the_earth(obstime, True))
    return before


# In an image in Solar XY: where the one in RA/Dec that it was made of has the Sun, if that is not its place in J2000
SUN_KEYS = ("SUN_RA", "SUN_DEC")


def own_axes(axes, header):
    """The Sun's ``axes`` in J2000 in the RA/Dec of the image that the one in Solar XY with
    the FITS ``header`` was made of: a place has the same numbers in both."""
    from ..processing.layer_geometry import least_turn

    try:
        own = direction_of(*(float(header[key]) for key in SUN_KEYS))
    except (KeyError, TypeError, ValueError):
        return axes
    return axes @ least_turn(own, axes[0])


def radec_of(direction):
    """RA and Dec, in degrees, of a direction given as a vector."""
    x, y, z = direction
    return float(np.rad2deg(np.arctan2(y, x)) % 360), float(np.rad2deg(np.arctan2(z, np.hypot(x, y))))


def direction_of(ra, dec):
    """The direction at ``ra`` and ``dec``, in degrees, as a unit vector."""
    ra, dec = np.deg2rad(ra), np.deg2rad(dec)
    return np.array([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)])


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

    It is the Sun as ``convert_to_hpc`` has it, seen from the telescope the
    image names (``_seen_from``). For an image that does not say where the telescope was
    (the conversion refuses it) it is the Sun seen from the Earth's centre,
    and the name is None. Without a path the header alone can say it. The RA
    and Dec are of J2000, whatever those of the image are (``sun_axes`` for these)."""
    return _sun_for(image, header, obstime)[0]


def sun_axes(image, header, obstime):
    """The Sun's axes (see solar_axes) for the image that ``sun_radec`` gives
    the Sun's centre for, whose arguments these are: in the image's own RA/Dec,
    to go to its pixels with (layer_geometry.turn_to_2000)."""
    from ..processing.layer_geometry import turn_to_2000

    axes = _sun_for(image, header, obstime)[1]
    turn = turn_to_2000(header or said_by_casa(image), obstime, axes[0], guess=True)
    return axes if turn is None else axes @ turn


def said_by_casa(image):
    """What a FITS header would say of the RA/Dec of the CASA ``image``, {} without one. On a thread
    beside the main one a process asks (see _by_casa), but of an image that was opened before."""
    from ..processing.planes import cube_of

    if not image:
        return {}
    image = cube_of(image)[0]
    info = casa_info_kept(image)
    if info is None and threading.current_thread() is not threading.main_thread():
        from ..processing.series_pool import series_pool

        return series_pool.submit(__name__, "said_by_casa", image).result()
    return header_of_record((casa_info(image) if info is None else info).csys_record)


def _sun_for(image, header, obstime):
    """(sun_radec's answer, the axes it is from)."""
    from ..processing.planes import cube_of

    try:
        image, _plane = cube_of(image)  # (the plane of a cube is not a file)
        key = (os.path.abspath(image), os.path.getmtime(image), obstime.isot)
    except (OSError, TypeError):
        image = key = None
    if key in _sun_seen:
        return _sun_seen[key]
    try:
        axes, name = _quietly(_axes_seen, image, header if header is not None else {}, obstime)
        name = name or "the telescope"
    except Exception as e:
        logger.info("The Sun as seen from the Earth's centre for %s: %s", image, e)
        axes, name = solar_axes(None, obstime), None
    answer = (*radec_of(axes[0]), name), axes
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
