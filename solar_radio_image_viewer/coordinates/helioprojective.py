"""
Images from RA/Dec to helioprojective coordinates (Solar X/Y) and back.

An image is turned so that the north of its new frame is up: the Sun's, or
the sky's. Both frames are directions as the image's observer sees them
(observer.py finds it), so what is needed is where the Sun's centre and its
north are for that observer, and where the image's own header puts its pixels
(sky_grid.py).

The functions that write a file return True. An image that cannot be
converted is an exception, whose text says why in words for the user.

Runs from the command line too:
``python -m solar_radio_image_viewer.coordinates.helioprojective convert in.fits out.fits``
"""

import importlib.util
import logging
import os
import re
import sys
from contextlib import contextmanager
from functools import cache
from typing import NamedTuple

import astropy.units as u
import numpy as np
from astropy.coordinates import EarthLocation, SkyCoord
from astropy.io import fits
from astropy.time import Time

from ..processing.casa_tasks import CasaMissing
from ..processing.dependencies import CASA_AVAILABLE, CASA_ERROR

# casatasks (immath, exportfits) are now run via subprocess to avoid memory issues

try:
    from sunpy.coordinates import Helioprojective

    sunpy_imported = True
except ImportError:
    sunpy_imported = False

from ..processing.fits_io import history_line, is_fits, readable_image_path
from ..processing.image_meta import casa_info, header_time, plane_frequency
from ..processing.image_parts import take_stokes, with_stokes_axis, write_plane
from ..processing.layer_geometry import to_j2000
from ..processing.plot_style import reset_settings
from ..processing.temp_files import session_folder
from ..processing.stokes import (
    fits_stokes_axis,
    fits_stokes_labels,
    product_unit,
    read_planes,
    stokes_product,
    uses_rms,
)
from .observer import (  # noqa: F401  (they were here: old imports still find them)
    KNOWN_OBSERVATORIES,
    OBSERVER_KEYS,
    RADEC_HISTORY,
    _at_rest,
    _observer_from_header,
    _seen_from,
    extract_telescope_position,
    get_Earthlocation,
    image_time,
    in_space,
    itrf_to_geodetic,
    observer_angles,
    radec_of,
    solar_axes,
    solar_north_angle,
)
from .sky_grid import north_up, resample, sky_wcs, trimmed, turned

logger = logging.getLogger(__name__)


def _need_sunpy():
    if not sunpy_imported:
        raise RuntimeError("Converting coordinates needs SunPy, which is not installed")


@cache
def _header_writers():
    """SunPy's ``make_fitswcs_header`` and ``header_to_fits``, without its maps: with those
    comes all that reads, turns and draws them, which takes longer to load than an image
    takes to be converted, in each process that converts some."""
    import sunpy

    try:
        from sunpy.io._fits import header_to_fits

        path = os.path.join(sunpy.__path__[0], "map", "header_helper.py")
        spec = importlib.util.spec_from_file_location("sunpy_header_helper", path)
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        return helper.make_fitswcs_header, header_to_fits
    except (ImportError, OSError, AttributeError) as e:  # (another SunPy may have them elsewhere)
        logger.info("SunPy's maps are loaded for their headers: %s", e)
        from sunpy.map import make_fitswcs_header, mapbase

        return make_fitswcs_header, mapbase.header_to_fits


class SolarImage(NamedTuple):
    """An image in Solar X/Y: its pixels, and its header. A file of it has the header that
    SunPy's map of it would have."""

    data: np.ndarray
    header: fits.Header

    @property
    def fits_header(self):
        from sunpy.util import MetaDict

        return _header_writers()[1](MetaDict(self.header))


@contextmanager
def _as_fits(image, name, plane=None, original=None):
    """The FITS file to read for ``image``: itself, or for a CASA image an
    export of it (named ``name``), gone afterwards. Or an export of the one
    ``plane`` of a cube with that number (processing/planes), which says that
    it is of the file ``original``, where ``image`` is a copy."""
    image = readable_image_path(image)
    if is_fits(image) and plane is None:
        yield image
        return
    with session_folder("export") as folder:
        exported = os.path.join(folder, f"{name}.fits")
        if plane is None:
            yield convert_casaimage_to_fits(imagename=image, fitsname=exported)
        else:
            write_plane(image, exported, plane, original)
            yield exported


def _is_solar(wcs):
    return wcs.wcs.ctype[0].startswith(("HPLN", "HPLT"))


def _observer_of(fits_file, header, obstime, lat, long, height, observatory):
    """The observer of the image in GCRS and the name of its telescope: at the
    place the caller gives (an observatory SolarViewer knows, or a latitude,
    longitude and height), else where the image says it was."""
    if observatory is not None or None not in (lat, long, height):
        place = get_Earthlocation(fits_file, lat, long, height, observatory)
        if place is not None:
            return in_space(place, obstime), observatory or header.get("TELESCOP")
    return _seen_from(fits_file, header, obstime)


def convert_to_hpc(
    fits_file,
    Stokes="I",
    thres=10,
    lat=None,
    long=None,
    height=None,
    observatory=None,
    rms_box=(0, 200, 0, 130),
    sun_radius_arcmin=60,
):
    """
    Convert a FITS file to helioprojective coordinates: the ``Stokes`` product
    as a sunpy map, the image's CASA coordinate system and its beam.

    A ratio (Lfrac, Vfrac...) or the polarization angle is given within
    ``sun_radius_arcmin`` of the Sun's centre and blank further out; 0 gives
    it over the whole image. The telescope is where the image says, unless
    ``observatory`` (one of KNOWN_OBSERVATORIES) or ``lat``, ``long`` and
    ``height`` say otherwise.
    """
    images, csys, psf = convert_to_hpc_planes(
        fits_file, [Stokes], thres, lat, long, height, observatory, rms_box, sun_radius_arcmin
    )
    import sunpy.map

    # Not Map(), whose class for the instrument may want what's not here:
    # AIA's a wavelength, which an RA/Dec image from before may not have
    return sunpy.map.GenericMap(*images[0]), csys, psf


def convert_to_hpc_planes(
    fits_file,
    stokes_list,
    thres=10,
    lat=None,
    long=None,
    height=None,
    observatory=None,
    rms_box=(0, 200, 0, 130),
    sun_radius_arcmin=60,
):
    """
    Like :func:`convert_to_hpc`, for several Stokes products of one image,
    whose file is read and whose geometry is worked out once: ``(images, csys,
    psf)`` with a :class:`SolarImage` per entry of ``stokes_list``. Of a cube,
    the first channel.
    """
    _need_sunpy()
    if not CASA_AVAILABLE:
        raise CasaMissing(CASA_ERROR)
    fits_file = readable_image_path(fits_file)
    info = casa_info(fits_file)
    psf, csys = info.beam, info.coordsys()

    with fits.open(fits_file) as hdul:
        header, data = hdul[0].header, hdul[0].data
        source = sky_wcs(header)
        if _is_solar(source):
            raise ValueError("The image is in Solar XY already")
        labels, stokes_axis = fits_stokes_labels(header), fits_stokes_axis(header)

        def read_plane(plane_index):
            """The Stokes plane at ``plane_index``, first channel, as [x, y]."""
            index = [0] * (data.ndim - 2)
            if stokes_axis is not None:
                index[data.ndim - stokes_axis] = plane_index
            return np.array(data[tuple(index)]).T

        products = [
            stokes_product(
                stokes,
                read_planes(labels, stokes, read_plane),
                thres,
                rms_box,
                csys,
                sun_radius_arcmin=sun_radius_arcmin,
                header=header,
            ).T  # [y, x], the order of the FITS data
            for stokes in stokes_list
        ]

    obstime = image_time(header)
    equinox = to_j2000(source, obstime)
    observer, telescope = _observer_of(
        fits_file, header, obstime, lat, long, height, observatory
    )
    axes = solar_axes(observer, obstime)
    if equinox is not None:
        axes = axes @ equinox  # (in the RA/Dec of the image: those of 1950, of an old one)
    # The new image's reference is the image's own, where it is on the Sun's sky
    reference = turned(*source.wcs.crval[[source.wcs.lng, source.wcs.lat]], axes)
    grid, shape = north_up(source, products[0].shape, axes, ("HPLN-TAN", "HPLT-TAN"), reference)
    solar_header = _solar_header(
        header, grid, shape, obstime, observer, telescope, psf, solar_north_angle(axes)
    )

    planes = []
    for stokes, product in zip(stokes_list, products):
        if stokes == "PANG":
            # -90 degrees is the same angle as 90, and halfway between them is
            # not 0: it is the angle's direction that can be interpolated
            planes += [np.cos(np.deg2rad(2 * product)), np.sin(np.deg2rad(2 * product))]
        else:
            planes.append(product)
    planes = iter(resample(planes, source, grid, axes, shape))
    images = []
    for stokes in stokes_list:
        plane = next(planes)
        if stokes == "PANG":
            plane = np.rad2deg(np.arctan2(next(planes), plane)) / 2
        plane_header = solar_header.copy()
        plane_header["STOKES"] = stokes
        if uses_rms(stokes):  # (a ratio or an angle)
            plane_header["BUNIT"] = product_unit(stokes, None)
        elif "BUNIT" in header:
            plane_header["BUNIT"] = header["BUNIT"]
        images.append(SolarImage(plane, plane_header))
    return images, csys, psf


def _beam(header, psf=None):
    """The major and minor axis and the position angle of the beam, in
    degrees, as the header has them or else CASA (``psf``: it finds them in
    the HISTORY too); None without any."""
    try:
        return float(header["BMAJ"]), float(header["BMIN"]), float(header.get("BPA", 0))
    except (KeyError, TypeError, ValueError):
        pass
    if psf and "major" in psf:
        parts = (psf[name] for name in ("major", "minor", "positionangle"))
        return tuple(u.Quantity(part["value"], part["unit"]).to_value(u.deg) for part in parts)
    return None


def _go_on(new, header):
    """The HISTORY of ``header`` goes on in the ``new`` one. (That of a LASCO
    image has tabs, which can be read but not written.)"""
    for line in header.get("HISTORY", []):
        new.add_history(history_line(str(line).replace("\t", " ")))


def _solar_header(header, grid, shape, obstime, observer, telescope, psf, north_angle):
    """The FITS header of an image with the ``header`` of an RA/Dec one, on
    the pixels ``grid`` (a WCS, with the image's ``shape``) in Solar X/Y."""
    frequency = plane_frequency(header)
    lon, lat = grid.wcs.crval
    solar_header = fits.Header(
        _header_writers()[0](
            shape,
            SkyCoord(
                lon * u.deg, lat * u.deg, frame=Helioprojective(observer=observer, obstime=obstime)
            ),
            reference_pixel=(grid.wcs.crpix - 1) * u.pix,
            scale=grid.wcs.cdelt * u.deg / u.pix,
            wavelength=None if frequency is None else (frequency * u.Hz).to(u.MHz).round(2),
            observatory=telescope,
        )
    )
    solar_header["DATE-OBS"] = header_time(header)
    solar_header["TELESCOP"] = telescope
    solar_header["INSTRUME"] = header.get("INSTRUME", "Unknown")
    solar_header["OBJECT"] = "Sun"
    solar_header["ORIGIN"] = "Solar Radio Image Viewer"
    if frequency is not None:
        solar_header["FREQ"] = frequency
        solar_header["FREQUNIT"] = "Hz"
        # (sunpy reads this one in small letters from a file, and draws no map whose unit it
        # does not know: "mhz" is none, and this is MHz to it)
        solar_header["WAVEUNIT"] = "megahertz"
    else:
        for key in ("WAVELNTH", "TWAVE1", "WAVEUNIT"):  # (an EUV image's, and one of IRIS)
            if key in header:
                solar_header[key] = header[key]
    solar_header["WCSNAME"] = "Helioprojective"
    beam = _beam(header, psf)
    if beam is not None:
        solar_header["BMAJ"], solar_header["BMIN"], angle = beam
        solar_header["BPA"] = angle - north_angle  # (from the north of the image's frame)
    _go_on(solar_header, header)
    solar_header.add_history(f"Converted to helioprojective coordinates on {Time.now().isot}")
    return solar_header


def convert_casaimage_to_fits(
    imagename=None, fitsname="temp.fits", dropdeg=False, overwrite=True
):
    """
    Convert a CASA image to a FITS file.
    Runs exportfits in a subprocess to avoid memory issues with casatasks.
    """
    if imagename is None:
        raise ValueError("imagename is required")

    from ..processing.casa_tasks import run_casa_task

    imagename = os.path.abspath(imagename)
    fitsname = os.path.abspath(fitsname)

    # Run exportfits in a separate process to avoid segfault
    run_casa_task(
        "exportfits",
        imagename=imagename,
        fitsimage=fitsname,
        overwrite=overwrite,
        dropdeg=dropdeg,
    )

    return fitsname


def convert_and_save_hpc(
    input_fits_file,
    output_fits_file,
    Stokes="I",
    thres=10,
    lat=None,
    long=None,
    height=None,
    observatory=None,
    overwrite=True,
    temp_suffix="",
    sun_radius_arcmin=60,
    rms_box=(0, 200, 0, 130),
    plane=None,
    original=None,
):
    """
    Convert one Stokes product of an image to helioprojective coordinates and
    save it as a FITS file.

    Parameters
    ----------
    input_fits_file : str
        Path to the input FITS file or CASA image.
    output_fits_file : str
        Path to save the output FITS file.
    Stokes : str, optional
        Stokes parameter to use. Default is "I".
    thres : float, optional
        The threshold of a ratio or of the polarization angle, in units of
        the RMS. Default is 10.
    lat, long : str or float, optional
        The observer's latitude and longitude, as "-26:42:11.95" or in
        degrees, and
    height : float, optional
        its height in meters: where the image says, if left out.
    observatory : str, optional
        One of KNOWN_OBSERVATORIES instead of a position.
    overwrite : bool, optional
        Whether to overwrite the output file if it exists. Default is True.
    temp_suffix : str, optional
        Suffix to add to temporary files to avoid conflicts. Default is "".
    sun_radius_arcmin : float, optional
        How far from the Sun's centre, in arcminutes, a ratio (Lfrac, Vfrac...)
        or the polarization angle is given; blank further out. 0 gives it over
        the whole image. Default is 60.
    rms_box : tuple, optional
        The box (x1, x2, y1, y2) of pixels its RMS, that the threshold counts
        in, is measured in.
    plane : int, optional
        Which plane of a cube, by its number from 0 (see
        processing/planes.py). Default is the first.
    original : str, optional
        The name of the file the HISTORY says the plane is of, where the
        input is a converted copy of that. Default is the input's.
    """
    with _as_fits(input_fits_file, f"temp_hpc{temp_suffix}", plane, original) as image:
        (solar,), _, _ = convert_to_hpc_planes(
            image,
            [Stokes],
            thres=thres,
            lat=lat,
            long=long,
            height=height,
            observatory=observatory,
            rms_box=rms_box,
            sun_radius_arcmin=sun_radius_arcmin,
        )
    header, data = with_stokes_axis(solar.fits_header, solar.data, Stokes)
    fits.writeto(output_fits_file, data, header, overwrite=overwrite)
    return True


def convert_and_save_hpc_all_stokes(
    input_fits_file,
    output_fits_file,
    thres=10,
    lat=None,
    long=None,
    height=None,
    observatory=None,
    overwrite=True,
    temp_suffix="",
    plane=None,
):
    """
    Convert an image to helioprojective coordinates with all its Stokes
    planes, and save it as a FITS file with its Stokes axis (one of Stokes I
    alone has none). The parameters are :func:`convert_and_save_hpc`'s.
    """
    with _as_fits(input_fits_file, f"temp_hpc_all{temp_suffix}", plane) as image:
        header = fits.getheader(image)
        # The planes by their labels: an image may hold I and V, or LL alone
        labels = fits_stokes_labels(header) or ["I"]
        images, _, _ = convert_to_hpc_planes(
            image,
            labels,
            thres=thres,
            lat=lat,
            long=long,
            height=height,
            observatory=observatory,
        )
    data, solar_header = images[0].data, images[0].fits_header
    if len(images) > 1:
        data = np.stack([solar.data for solar in images])
        del solar_header["STOKES"]  # (of one plane)
        solar_header["CTYPE3"] = "STOKES"
        axis = fits_stokes_axis(header)
        for key in ("CRVAL", "CDELT", "CRPIX"):
            solar_header[f"{key}3"] = header.get(f"{key}{axis}", 1.0)
    else:
        solar_header, data = with_stokes_axis(solar_header, data, labels[0])
    fits.writeto(output_fits_file, data, solar_header, overwrite=overwrite)
    return True


# What a helioprojective image's header says that holds for its RA/Dec copy
_KEPT_KEYS = (
    "BUNIT", "TELESCOP", "INSTRUME", "FREQ", "FREQUNIT", "OBJECT", "ORIGIN",
    "STOKES", "RESTFRQ", "WAVELNTH", "TWAVE1", "WAVEUNIT", *OBSERVER_KEYS,
)  # fmt: skip


def convert_hpc_to_radec(
    input_fits_file,
    output_fits_file,
    overwrite=True,
    stokes=None,
    plane=None,
):
    """
    Convert a helioprojective (Solar-X/Y) image back to RA/Dec coordinates,
    with all its planes, and save it as a FITS file: celestial north up, the
    Sun's centre at the reference pixel.

    Parameters
    ----------
    input_fits_file : str
        Path to the input helioprojective image.
    output_fits_file : str
        Path to save the output RA/Dec FITS file.
    overwrite : bool, optional
        Whether to overwrite the output file if it exists. Default is True.
    stokes : str, optional
        The Stokes plane to convert alone. Default is all of them.
    plane : int, optional
        The plane of a cube to convert alone, by its number from 0 (see
        processing/planes.py). Default is all of them.
    """
    _need_sunpy()
    with _as_fits(input_fits_file, "temp_hpc_radec", plane) as image, fits.open(image) as hdul:
        header, data = hdul[0].header.copy(), np.array(hdul[0].data)
    if stokes is not None:
        header, data = take_stokes(header, data, stokes)
    source = sky_wcs(header)
    if not _is_solar(source):
        raise ValueError(
            "The image is not in Solar XY "
            f"(its axes are {header.get('CTYPE1')} and {header.get('CTYPE2')})"
        )
    obstime = image_time(header)
    # The Sun as the image's observer saw it: 8 arcsec from where the Earth's
    # centre does, for a telescope on the ground with the Sun low
    axes = solar_axes(_observer_from_header(header, obstime), obstime)
    north_angle = solar_north_angle(axes)
    grid, shape = north_up(
        source, data.shape[-2:], axes.T, ("RA---SIN", "DEC--SIN"), radec_of(axes[0])
    )
    planes = resample(list(data.reshape((-1, *data.shape[-2:]))), source, grid, axes.T, shape)
    planes, grid = trimmed(planes, grid)

    radec_header = fits.Header()
    for key in _KEPT_KEYS:
        if key in header:
            radec_header[key] = header[key]
    angles = observer_angles(header, obstime)
    if angles is not None:  # (of SDO and SOHO too, which give their place in other ways)
        radec_header.update(zip(OBSERVER_KEYS, angles))
    radec_header["DATE-OBS"] = header_time(header)
    beam = _beam(header)
    if beam is not None:
        radec_header["BMAJ"], radec_header["BMIN"], angle = beam
        radec_header["BPA"] = angle + north_angle  # (from the north of the image's frame)
    if "RESTFRQ" not in header and (frequency := plane_frequency(header)) is not None:
        radec_header["RESTFRQ"] = frequency
    for axis in range(3, data.ndim + 1):
        for key in ("CTYPE", "CRVAL", "CDELT", "CRPIX", "CUNIT"):
            if f"{key}{axis}" in header:
                radec_header[f"{key}{axis}"] = header[f"{key}{axis}"]
    for axis in (1, 2):
        for key in ("CTYPE", "CUNIT", "CRPIX", "CDELT", "CRVAL"):
            value = getattr(grid.wcs, key.lower())[axis - 1]
            radec_header[f"{key}{axis}"] = str(value) if key in ("CTYPE", "CUNIT") else float(value)
    radec_header["RADESYS"] = "ICRS"
    radec_header["EQUINOX"] = 2000.0
    _go_on(radec_header, header)
    radec_header.add_history(f"{RADEC_HISTORY} (rotated {-north_angle:.2f} deg)")
    fits.writeto(
        output_fits_file,
        np.reshape(planes, (*data.shape[:-2], *planes[0].shape)),
        radec_header,
        overwrite=overwrite,
    )
    return True


def plot_helioprojective_map(
    fits_file,
    output_file="helioprojective_map.png",
    cmap="viridis",
    figsize=(14, 12),
    dpi=300,
    show_limb=True,
    show_grid=True,
    **kwargs,
):
    """
    Plot a FITS file in helioprojective coordinates and save it to a file.

    Parameters
    ----------
    fits_file : str
        Path to the FITS file.
    output_file : str, optional
        Path to save the output image. Default is "helioprojective_map.png".
    cmap : str, optional
        Colormap to use for the plot. Default is "viridis".
    figsize : tuple, optional
        Figure size in inches. Default is (14, 12).
    dpi : int, optional
        DPI for the saved image. Default is 300.
    show_limb : bool, optional
        Whether to show the solar limb. Default is True.
    show_grid : bool, optional
        Whether to show coordinate grid lines. Default is True.
    **kwargs : dict
        Additional keyword arguments to pass to convert_to_hpc.

    Returns
    -------
    solar : sunpy.map.Map
        The helioprojective map.
    """
    import matplotlib.pyplot as plt

    solar, _, _ = convert_to_hpc(fits_file, **kwargs)
    with plt.rc_context():
        reset_settings()
        plt.rcParams.update({"axes.linewidth": 1.4, "font.size": 12})
        # Create a figure with a specific size
        fig = plt.figure(figsize=figsize)

        # Create a SunPy plot with proper helioprojective coordinates
        ax = fig.add_subplot(111, projection=solar)

        # Plot the map with proper coordinate axes and customized appearance
        im = solar.plot(axes=ax, cmap=cmap, title=False)

        # Add a colorbar with a label
        cbar = plt.colorbar(im, ax=ax, label="Intensity")
        cbar.ax.tick_params(labelsize=12)

        # Add grid lines for helioprojective coordinates if requested
        if show_grid:
            ax.grid(color="white", linestyle="--", alpha=0.7)

        # Add a limb (solar edge) overlay if requested
        if show_limb:
            solar.draw_limb(axes=ax, color="white", alpha=0.5, linewidth=1.5)

        # Set title with observation information
        wavelength_str = f"{solar.wavelength.value:.2f} {solar.wavelength.unit}"
        title = f"Helioprojective Coordinate Map\n{wavelength_str} - {solar.date.strftime('%Y-%m-%d %H:%M:%S')}"
        ax.set_title(title, fontsize=16)

        # Add coordinate labels with larger font
        ax.set_xlabel("Helioprojective Longitude (arcsec)", fontsize=14)
        ax.set_ylabel("Helioprojective Latitude (arcsec)", fontsize=14)
        ax.tick_params(labelsize=12)

        # Adjust layout to make room for labels
        plt.tight_layout()

        # Save the figure with high resolution
        plt.savefig(output_file, dpi=dpi, bbox_inches="tight")
    logger.info(f"Map saved to {output_file} with proper helioprojective coordinates")
    return solar


def geodetic_to_itrf(lat, lon, height):
    """
    Convert geodetic coordinates to ITRF (International Terrestrial Reference Frame) coordinates.

    Parameters
    ----------
    lat : str or float
        Latitude in the format "DD:MM:SS.SS" or decimal degrees.
    lon : str or float
        Longitude in the format "DD:MM:SS.SS" or decimal degrees.
    height : float
        Height in metres above the WGS84 ellipsoid.

    Returns
    -------
    x : float
        X coordinate in metres.
    y : float
        Y coordinate in metres.
    z : float
        Z coordinate in metres.

    Examples
    --------
    >>> x, y, z = geodetic_to_itrf("49:08:42.04", "12:52:38.85", 669.13)
    >>> print(f"{x:.1f}, {y:.1f}, {z:.1f}")
    '4075539.5, 931735.8, 4801629.6'
    """
    try:
        # Convert lat/lon from string to decimal degrees if needed
        if isinstance(lat, str):
            lat = dms_to_decimal(lat)
        if isinstance(lon, str):
            lon = dms_to_decimal(lon)

        # Use astropy's EarthLocation for the conversion if available
        try:
            # Create EarthLocation object from geodetic coordinates
            location = EarthLocation.from_geodetic(lon, lat, height * u.m)

            # Get ITRF coordinates
            x = location.x.value
            y = location.y.value
            z = location.z.value

        except Exception as e:
            logger.error(f"Error {str(e)}. Falling back to manual calculation.")
            # Convert to radians
            lat_rad = np.radians(lat)
            lon_rad = np.radians(lon)

            # WGS84 ellipsoid parameters
            a = 6378137.0  # semi-major axis in meters
            f = 1 / 298.257223563  # flattening
            e_sq = 2 * f - f**2  # eccentricity squared

            # Calculate N (radius of curvature in the prime vertical)
            N = a / np.sqrt(1 - e_sq * np.sin(lat_rad) ** 2)

            # Calculate ECEF coordinates
            x = (N + height) * np.cos(lat_rad) * np.cos(lon_rad)
            y = (N + height) * np.cos(lat_rad) * np.sin(lon_rad)
            z = (N * (1 - e_sq) + height) * np.sin(lat_rad)

        return x, y, z

    except Exception as e:
        logger.error(f"Error converting geodetic to ITRF: {str(e)}")
        import traceback

        traceback.print_exc()
        return None, None, None


def dms_to_decimal(dms_str):
    """
    Convert a coordinate string in DD:MM:SS.SS format to decimal degrees.

    Parameters
    ----------
    dms_str : str
        Coordinate string in the format "DD:MM:SS.SS" or "-DD:MM:SS.SS".

    Returns
    -------
    float
        Coordinate in decimal degrees.
    """
    try:
        # Check if the string is negative
        is_negative = dms_str.startswith("-")
        if is_negative:
            dms_str = dms_str[1:]  # Remove the negative sign

        # Split the string into degrees, minutes, and seconds
        parts = dms_str.split(":")
        if len(parts) != 3:
            raise ValueError(
                f"Invalid DMS format: {dms_str}. Expected format: DD:MM:SS.SS"
            )

        degrees = float(parts[0])
        minutes = float(parts[1])
        seconds = float(parts[2])

        # Convert to decimal degrees
        decimal = degrees + minutes / 60 + seconds / 3600

        # Apply negative sign if needed
        if is_negative:
            decimal = -decimal

        return decimal

    except Exception as e:
        logger.error(f"Error converting DMS to decimal: {str(e)}")
        raise


def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="Convert an image to helioprojective coordinates and save it as a FITS file"
    )
    subparsers = parser.add_subparsers(dest="command", required=True, help="Command to execute")

    # Subparser for the convert command
    convert_parser = subparsers.add_parser(
        "convert", help="Convert an image to helioprojective coordinates"
    )
    convert_parser.add_argument("input_file", help="Path to the input FITS file or CASA image")
    convert_parser.add_argument("output_file", help="Path to save the output FITS file")
    convert_parser.add_argument(
        "--stokes", default="I", help="I, Q, U, V, L, Lfrac, Vfrac, Q/I, U/I, U/V or PANG (default: I)"
    )
    convert_parser.add_argument(
        "--threshold", type=float, default=10, help="Lfrac, Vfrac, Q/I, U/I, U/V and PANG are blank where the "
        "polarized emission is below this many times the RMS (default: 10)",
    )
    convert_parser.add_argument(
        "--sun-radius",
        type=float,
        default=60,
        help="How far from the Sun's centre, in arcminutes, a ratio (Lfrac, Vfrac...) "
        "or the polarization angle is given; 0 for the whole image (default: 60)",
    )
    convert_parser.add_argument(
        "--observatory",
        help=f"Where the telescope was, if the image does not say: {', '.join(KNOWN_OBSERVATORIES)}",
    )
    convert_parser.add_argument(
        "--lat", type=str.strip, help="or its latitude (for example -26:42:11.95; with --long and --height)"
    )
    convert_parser.add_argument("--long", type=str.strip, help="its longitude (for example 116:40:14.93)")
    convert_parser.add_argument("--height", type=float, help="and its height in metres")
    convert_parser.add_argument(
        "--no-overwrite",
        action="store_true",
        help="Do not overwrite the output file if it exists",
    )

    # Subparser for the itrf command
    itrf_parser = subparsers.add_parser(
        "itrf", help="Convert ITRF coordinates to geodetic coordinates"
    )
    itrf_parser.add_argument("x", type=float, help="X coordinate in metres")
    itrf_parser.add_argument("y", type=float, help="Y coordinate in metres")
    itrf_parser.add_argument("z", type=float, help="Z coordinate in metres")
    itrf_parser.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="Scale factor to apply to the coordinates (default: 1.0)",
    )

    # Subparser for the geodetic command
    geodetic_parser = subparsers.add_parser(
        "geodetic", help="Convert geodetic coordinates to ITRF coordinates"
    )
    geodetic_parser.add_argument(
        "lat", type=str.strip, help="Latitude in the format DD:MM:SS.SS or decimal degrees"
    )
    geodetic_parser.add_argument(
        "lon", type=str.strip, help="Longitude in the format DD:MM:SS.SS or decimal degrees"
    )
    geodetic_parser.add_argument(
        "height", type=float, help="Height in metres above the WGS84 ellipsoid"
    )

    # (a latitude south of the equator, "-26:42:11.95", is no option)
    args = parser.parse_args([f" {word}" if re.match(r"-\d+:", word) else word for word in sys.argv[1:]])
    try:
        if args.command == "convert":
            convert_and_save_hpc(
                args.input_file,
                args.output_file,
                Stokes=args.stokes,
                thres=args.threshold,
                sun_radius_arcmin=args.sun_radius,
                lat=args.lat,
                long=args.long,
                height=args.height,
                observatory=args.observatory,
                overwrite=not args.no_overwrite,
            )
            print(f"Saved {args.output_file}")
        elif args.command == "itrf":
            lat, lon, height = itrf_to_geodetic(args.x, args.y, args.z, args.scale)
            print(f"Latitude: {lat}")
            print(f"Longitude: {lon}")
            print(f"Height: {height:.2f} m")
            print(f"\nAs options of convert:\n--lat {lat} --long {lon} --height {height:.2f}")
        else:
            x, y, z = geodetic_to_itrf(_degrees(args.lat), _degrees(args.lon), args.height)
            print("ITRF Coordinates:")
            print(f"X: {x:.3f} m")
            print(f"Y: {y:.3f} m")
            print(f"Z: {z:.3f} m")
    except Exception as e:
        sys.exit(f"Conversion failed: {e}")


def _degrees(text):
    """A latitude or longitude typed in decimal degrees as a number."""
    try:
        return float(text)
    except ValueError:
        return text


if __name__ == "__main__":
    main()
