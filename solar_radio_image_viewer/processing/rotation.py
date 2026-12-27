"""
Where the Sun's rotation takes what is seen on it.

For thousands of images, by what their headers say (``image_meta.pointing``):
without sunpy, and to a hundredth of a degree. All latitudes are taken to turn as
fast as those of the active regions do.
"""

import math

import numpy as np

# How fast the Sun turns, as it is seen from the Earth, in radians a second
TURNS = math.radians(13.2) / 86400
_RADIUS = 6.957e8  # of the Sun, in metres
_AU = 149_597_870_700.0
# What headers call the latitude at the middle of the disk, and the radius of the
# Sun in arcsec
_LATITUDE = "HGLT_OBS", "CRLT_OBS", "SOLAR_B0"
_SEEN_RADIUS = "RSUN_OBS", "RSUN_ARC"


def seen_from(header, when):
    """From where the image with this FITS ``header``, taken at ``when`` (UTC,
    naive), shows the Sun: the Stonyhurst longitude and latitude in degrees, and
    the Sun's radius in arcsec there; for what it does not say, those of the Earth."""
    lat, radius = _from_the_earth(when)
    lat = next((value for value in _numbers(header, _LATITUDE) if abs(value) <= 90), lat)
    away = [value for value in _numbers(header, ("DSUN_OBS",)) if value > _RADIUS]
    if away:
        radius = 3600 * math.degrees(math.asin(_RADIUS / away[0]))
    else:
        radius = next((value for value in _numbers(header, _SEEN_RADIUS) if 100 < value < 100_000), radius)
    return next(_numbers(header, ("HGLN_OBS",)), 0.0), lat, radius


def _numbers(header, names):
    """The numbers that the ``header`` has under ``names``."""
    for name in names:
        try:
            value = float(header[name])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(value):
            yield value


def _from_the_earth(when):
    """The latitude at the middle of the disk in degrees, and the Sun's radius
    in arcsec, as seen from the Earth (J. Meeus, Astronomical Algorithms,
    chapters 25 and 29)."""
    days = (when.toordinal() - 730120.5) + (when.hour + when.minute / 60 + when.second / 3600) / 24  # since J2000
    anomaly = math.radians(357.52911 + 0.98560028 * days)
    centre = 1.914602 * math.sin(anomaly) + 0.019993 * math.sin(2 * anomaly) + 0.000289 * math.sin(3 * anomaly)
    longitude = 280.46646 + 0.98564736 * days + centre - 0.00569
    node = 75.76 + 0.01397 * days / 365.25
    lat = math.asin(math.sin(math.radians(longitude - node)) * math.sin(math.radians(7.25)))
    distance = 1.000001018 * (1 - 0.016708634**2) / (1 + 0.016708634 * math.cos(anomaly + math.radians(centre)))
    return math.degrees(lat), 3600 * math.degrees(math.asin(_RADIUS / (_AU * distance)))


def turned(x, y, seen, seconds, onto):
    """What was at Solar X and Y (``x``, ``y``) in arcsec as it was ``seen`` from
    one place (:func:`seen_from`), in those ``onto`` another, ``seconds`` later.
    NaN for what is not on the disk. All of it can be arrays."""
    (lon, lat, radius), (other_lon, other_lat, other_radius) = seen, onto
    x, y, tilt, other = x / radius, y / radius, np.radians(lat), np.radians(other_lat)
    with np.errstate(invalid="ignore"):
        towards = np.sqrt(1 - x**2 - y**2)
        north = y * np.cos(tilt) + towards * np.sin(tilt)
        across = np.sqrt(1 - north**2)
    length = np.arctan2(x, towards * np.cos(tilt) - y * np.sin(tilt)) + np.radians(np.subtract(lon, other_lon)) + TURNS * seconds
    return (
        other_radius * across * np.sin(length),
        other_radius * (north * np.cos(other) - across * np.cos(length) * np.sin(other)),
    )


def go_along(places, seen, seconds):
    """Whether images go along with the Sun's rotation, as cut-outs do that
    follow an active region: the ``places`` (Solar X and Y in arcsec) of their
    middles, as ``seen`` from where each was taken, at so many ``seconds``, are
    nearer to where the rotation takes the middle of one than to where that was.
    Whole images are not, nor those of one place in the sky, through which the
    Sun moves fifteen times as fast."""
    places, seen, seconds = (np.asarray(values, dtype=float) for values in (places, seen, seconds))
    if len(places) < 2:
        return False
    # (from the one nearest to the middle of the disk: by the limb one place is
    # hardly told from the next)
    own = np.argmin(np.hypot(*places.T) / seen[:, 2])
    there = np.transpose(turned(*places[own], seen[own], seconds - seconds[own], seen.T))
    if not np.isfinite(there).all():  # (they look past the Sun)
        return False
    return bool(np.hypot(*(places - there).T).sum() < np.hypot(*(there - places[own]).T).sum() / 2)
