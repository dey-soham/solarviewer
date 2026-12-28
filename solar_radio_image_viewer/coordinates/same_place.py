"""
One image laid on the pixels of another, so that the two can be compared
pixel by pixel (processing/differences.py).

Images of the Sun are laid on one another by the Sun: what two telescopes, or
two times, or the two sky frames see at one Solar X and Y comes to one pixel.
Each is taken to Solar X/Y as it is when it is converted (helioprojective.py),
at its own time and from where its own telescope was. Images of anything else
are laid by the sky.
"""

import os

import numpy as np
from astropy.io import fits

from ..processing.differences import NotAlike
from ..processing.fits_io import AS_IT_IS, is_fits
from ..processing.image_meta import fits_header, header_time, utc_time
from ..processing.image_parts import _plane_header, write_plane
from ..processing.planes import header_of, header_planes
from ..processing.series_measure import NEAR_THE_SUN
from ..processing.stokes import fits_stokes_axis
from ..processing.temp_files import session_folder
from .sky_grid import _between, resample, sky_wcs
from .sun_seen import suns_seen


def lay_on(imagename, plane, other, other_plane, outfile):
    """Write the ``plane`` (its number) of the image ``imagename``, with all
    its Stokes planes, on the pixels of the image ``other``, as they lie at
    the time of its ``other_plane``, to the FITS file ``outfile``. Returns by
    what it was laid there, "the Sun" or "the sky". Raises NotAlike if the one
    points elsewhere than the other."""
    name = os.path.basename(imagename.rstrip("/"))
    with session_folder("reference") as folder:
        own = os.path.join(folder, "plane.fits")
        write_plane(imagename, own, plane)
        with fits.open(own, memmap=False) as hdul:
            header, data = hdul[0].header, hdul[0].data
        grid_header = _header_of(other, other_plane, folder)
        source, grid = sky_wcs(header), sky_wcs(grid_header)
        to_sun, to_sun_there = _solar_axes(own, header, source), _solar_axes(other, grid_header, grid)
    by_sun = to_sun is not None and to_sun_there is not None
    if not by_sun and (_is_solar(source) or _is_solar(grid)):
        raise NotAlike(f"it is not known where the Sun was when {name} was taken")
    turn = to_sun_there.T @ to_sun if by_sun else np.identity(3)

    height, width = data.shape[-2:]
    shape = int(grid_header["NAXIS2"]), int(grid_header["NAXIS1"])
    x, y = _between(grid, source, turn.T)(np.array([(shape[1] - 1) / 2]), np.array([(shape[0] - 1) / 2]))
    if not (abs(x[0] - (width - 1) / 2) <= width / 2 and abs(y[0] - (height - 1) / 2) <= height / 2):
        raise NotAlike(f"{name} points elsewhere")
    laid = np.stack(resample(list(data.reshape((-1, height, width))), source, grid, turn, shape))

    new = _plane_header(grid_header, "I")
    del new["STOKES"]
    new["BUNIT"] = header.get("BUNIT", "")
    axis = fits_stokes_axis(header)
    if axis is not None:
        new["CTYPE3"] = "STOKES"
        for key in ("CRVAL", "CDELT", "CRPIX"):
            new[f"{key}3"] = header.get(f"{key}{axis}", 1.0)
    fits.writeto(outfile, laid if axis is not None else laid[0], new, overwrite=True, output_verify=AS_IT_IS)
    return "the Sun" if by_sun else "the sky"


def _header_of(imagename, plane, folder):
    """The FITS header of the ``plane`` of an image: of a CASA image that of
    an export of it, made in ``folder``."""
    if is_fits(imagename):
        header = fits_header(imagename)
        return header_of(header, header_planes(header), plane)
    exported = os.path.join(folder, "grid.fits")
    write_plane(imagename, exported, plane)
    return fits.getheader(exported)


def _is_solar(wcs):
    return wcs.wcs.ctype[0].startswith(("HPLN", "HPLT"))


def _solar_axes(imagename, header, wcs):
    """The matrix that makes a direction in Solar X/Y of one in the frame of
    an image, as observer.solar_axes has it; None for an image that is not of
    the Sun, or does not say when it was taken."""
    if _is_solar(wcs):
        return np.identity(3)
    when = utc_time(header_time(header))
    if when is None:
        return None
    sun = suns_seen([(imagename, header, None, when)])[0]
    if sun is None:
        return None
    centre = _direction(sun.ra, sun.dec)
    if _direction(*wcs.wcs.crval[[wcs.wcs.lng, wcs.wcs.lat]]) @ centre < np.cos(np.deg2rad(NEAR_THE_SUN)):
        return None
    east, north = _direction(sun.ra + 90, 0), np.deg2rad(sun.north)
    pole = np.cos(north) * np.cross(centre, east) + np.sin(north) * east
    return np.array([centre, np.cross(centre, pole), pole])


def _direction(ra, dec):
    """The unit vector to a position in degrees."""
    ra, dec = np.deg2rad(ra), np.deg2rad(dec)
    return np.array([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)])
