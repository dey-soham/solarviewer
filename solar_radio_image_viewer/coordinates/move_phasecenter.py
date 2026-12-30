"""
The Sun of an image at its place: where it is seen (sun_centre.py), where it was in truth, and
the image written with its coordinates moved by that. Of one image or a folder of them, and of
a Measurement Set; the window "Move the Sun to its place" asks for it, and the command line.
"""

import os
import sys
import numpy as np
import glob
from ..processing import dependencies  # noqa: F401  (sqlite3 goes before casatools)
from casatools import msmetadata, table

from astropy.io import fits
from astropy.wcs.utils import proj_plane_pixel_scales
import argparse
import multiprocessing
import shutil
from ..processing.workers import process_pool, reason
from ..processing.fits_io import as_fits, image_stem, is_casa_image, named_as_fits, readable_image_path, write_with_beams
from ..processing.image_meta import axis_arcsec, casa_info, header_frame, header_time, record_time, utc_time
from ..processing.casa_tasks import run_casa_task
from ..processing.image_parts import STORAGE_KEYS, stokes_place, take_stokes
from ..processing.layer_geometry import turn_to_2000
from ..processing.outputs import complete, output_name
from ..processing.stokes import StokesUnavailable, fits_stokes_axis, fits_stokes_labels, read_planes
from ..processing.sun_shift import unlike
from ..version import __version__
from . import sun_centre
from .observer import day_alone
from .sky_grid import sky_wcs, turned


def _copy(source, destination):
    """Copy the FITS file or CASA image ``source`` to ``destination``, where nothing is yet."""
    if os.path.isdir(source):
        shutil.copytree(source, destination, symlinks=True)
    else:
        shutil.copy(source, destination)


def _overlap(offset, n):
    """Which of a row of ``n`` pixels moved by ``offset`` stay in the image:
    (their new places, their old ones)."""
    left = max(0, n - abs(offset))
    to, start = max(0, offset), max(0, -offset)
    return slice(to, to + left), slice(start, start + left)


def centred(data, header):
    """``data`` (a FITS image, of any number of planes) with its pixels moved,
    by whole ones, so that the reference pixel of its ``header`` is the middle
    one, and that header changed to match. What comes in from outside the
    image is blank."""
    shape = data.shape[-2:]
    offsets = [n // 2 - round(header[key] - 1) for key, n in zip(("CRPIX2", "CRPIX1"), shape)]
    moved = np.full(data.shape, np.nan, data.dtype if data.dtype.kind == "f" else np.float32)
    (to_y, from_y), (to_x, from_x) = (_overlap(offset, n) for offset, n in zip(offsets, shape))
    moved[..., to_y, to_x] = data[..., from_y, from_x]
    header["CRPIX2"] += offsets[0]
    header["CRPIX1"] += offsets[1]
    header.add_history("Visually centred with SolarViewer")
    return moved


def _pixel_grid(header):
    """The pixels of a FITS image: how many along x and y, and how large, in
    degrees, however its header writes it (CDELT, or a CD or PC matrix)."""
    try:
        sizes = proj_plane_pixel_scales(sky_wcs(header))
    except Exception:  # (without sky coordinates)
        sizes = (abs(float(header.get(f"CDELT{axis}", 1.0))) for axis in (1, 2))
    return tuple(int(header[f"NAXIS{axis}"]) for axis in (1, 2)) + tuple(float(size) for size in sizes)


def _with_the_sun(header, data):
    """The plane of a FITS image to find the Sun in: Stokes I, wherever it is
    among those the image has, or their first where there is none; of a cube
    the first channel."""
    axis = fits_stokes_axis(header)

    def plane(index):
        at = [0] * (data.ndim - 2)
        if axis is not None:
            at[data.ndim - axis] = index
        return data[tuple(at)]

    try:
        return read_planes(fits_stokes_labels(header), "I", plane)["I"]
    except StokesUnavailable:
        return plane(0)


def _in_2000(header, ra, dec, back=False):
    """The position (ra, dec), in degrees, of the image with the FITS
    ``header`` in RA/Dec of the year 2000, in which the Sun's is known: the
    same but in an old image, whose RA/Dec are those of 1950, say. ``back``:
    the position in 2000 in those of the image."""
    turn = turn_to_2000(header, utc_time(header_time(header)))
    if turn is None:
        return ra, dec
    ra, dec = turned(ra, dec, turn.T if back else turn)
    return float(ra % 360), float(dec)


def _check_like(header, shift):
    """Raise ValueError if the image of the FITS ``header`` has not the pixels
    and the axes of the reference image, in which ``shift`` was measured."""
    grid, reference = _pixel_grid(header), shift["grid"]
    why = unlike(grid[:2], header_frame(header), shift)
    if why:
        raise ValueError(why)
    if not np.allclose(grid[2:], reference[2:], rtol=1e-4):
        raise ValueError("Its pixels are not as large as those of the reference image")


def _pixel_at(header, ra, dec, needed=False):
    """The pixel (x, y), from 0, of the FITS image with ``header`` that is at (ra, dec) of
    2000, or at that Solar X and Y. If the image has none there: None, or ValueError where
    it is ``needed``."""
    x, y = sky_wcs(header).all_world2pix(*_in_2000(header, ra, dec, back=True), 0)
    if np.isfinite([x, y]).all():
        return float(x), float(y)
    if needed:
        raise ValueError("The image has no pixel at that place in the sky")
    return None


def _where_it_belongs(header, shift):
    """The place, in RA and Dec of 2000 or Solar X and Y, for the pixel at which the Sun is
    seen, in the image with the FITS ``header``: the Sun's, by the ``shift`` of a reference
    image. An image that points elsewhere than that one, as those do that follow the Sun, has
    another place at the pixel where that one has the Sun's: by that it moves as far."""
    ra, dec = float(shift["true_ra"]), float(shift["true_dec"])
    if shift.get("true_pix") is None or shift.get("apparent_pix_x") is None:
        return ra, dec
    lon, lat = _in_2000(header, *(float(v) for v in sky_wcs(header).all_pix2world(*shift["true_pix"], 0)))
    east = (lon - ra + 180) % 360 - 180
    if max(abs(east), abs(lat - dec)) < 1e-7:  # (half a thousandth of an arcsec: it is the same)
        return ra, dec
    return east if shift["is_hpc"] else lon % 360, lat


def write_shifted(imagename, outfile, shift, stokes=None, centre=False):
    """Write the image ``imagename``, or its ``stokes`` plane alone, to the
    FITS file ``outfile`` with the Sun at its true position: ``shift`` says
    where that is and at which pixel the Sun is seen, as the result of
    ``cal_solar_phaseshift`` (without a pixel, it is the one the image has
    that position at). ``centre``: with the Sun moved to the middle. Raises
    ValueError for an image unlike the one the shift was measured in: the Sun
    is at another pixel of it."""
    with as_fits(imagename, f"{outfile}.whole.fits") as path, fits.open(path) as hdul:
        header, data = hdul[0].header, hdul[0].data
        if shift.get("grid") is not None:
            _check_like(header, shift)
        elif header_frame(header) == "solar":  # (a place in RA and Dec was given)
            raise ValueError("It is in Solar XY, not in RA/Dec")
        place = None if stokes is None else stokes_place(header, stokes)
        if stokes is not None:
            header, data = take_stokes(header, data, stokes)
        ra, dec = _where_it_belongs(header, shift)
        x, y = shift.get("apparent_pix_x"), shift.get("apparent_pix_y")
        if x is None or y is None:
            x, y = _pixel_at(header, ra, dec, needed=True)
        # (first: a file of 1.4's has the aberration of light in its RA/Dec no more, then)
        header.add_history(f"Phase centre shifted with SolarViewer {__version__} (ephemeris-based)")
        header["CRPIX1"], header["CRPIX2"] = float(x) + 1, float(y) + 1  # (FITS counts from 1)
        for axis, value in enumerate(_in_2000(header, ra, dec, back=True), 1):
            header[f"CRVAL{axis}"] = value * (3600 / (axis_arcsec(header, axis) or 3600))  # (Solar X and Y in arcsec)
        header.add_history(f"True solar RA={ra:.6f} deg, DEC={dec:.6f} deg")
        header.add_history(f"Apparent pixel position (0-based): ({x:.2f}, {y:.2f})")
        if centre:
            data = centred(data, header)
        for key in STORAGE_KEYS:
            header.remove(key, ignore_missing=True)
        write_with_beams(hdul, outfile, data, header, place)


def _shift_file(task):
    """Worker: one image of ``apply_shift_to_multiple_fits``. Returns why it
    failed, or None."""
    imagename, output, *how = task
    try:
        with complete(output) as part:
            write_shifted(imagename, part, *how)
    except Exception as e:
        return reason(e)
    return None


# Subprocess wrappers for casatasks to avoid segfaults
def run_casatask_subprocess(task_name, **kwargs):
    """Generic wrapper to run any casatask in a subprocess."""
    # Ensure common path keywords are absolute before passing to subprocess
    path_keywords = [
        "imagename",
        "outfile",
        "fitsimage",
        "vis",
        "outputvis",
        "fitsname",
        "infile",
        "filename",
        "mask",
    ]
    for key in path_keywords:
        if key in kwargs and kwargs[key] and isinstance(kwargs[key], str):
            kwargs[key] = os.path.abspath(kwargs[key])

    return run_casa_task(task_name, **kwargs)


def imhead_subprocess(imagename, mode="list", hdkey=None, hdvalue=None):
    """Run imhead in a subprocess."""
    kwargs = {"imagename": imagename, "mode": mode}
    if hdkey is not None:
        kwargs["hdkey"] = hdkey
    if hdvalue is not None:
        kwargs["hdvalue"] = hdvalue
    return run_casatask_subprocess("imhead", **kwargs)


def exportfits_subprocess(
    imagename, fitsimage, dropdeg=False, dropstokes=False, overwrite=True
):
    """Run exportfits in a subprocess."""
    return run_casatask_subprocess(
        "exportfits",
        imagename=imagename,
        fitsimage=fitsimage,
        dropdeg=dropdeg,
        dropstokes=dropstokes,
        overwrite=overwrite,
    )


def fixvis_subprocess(vis, outputvis, phasecenter, datacolumn="all"):
    """Run fixvis in a subprocess."""
    return run_casatask_subprocess(
        "fixvis",
        vis=vis,
        outputvis=outputvis,
        phasecenter=phasecenter,
        datacolumn=datacolumn,
    )


class SolarPhaseCenter:
    """
    Class to calculate and apply phase shifts to solar images

    This class contains methods to:
    1. Calculate the difference between solar center and phase center
    2. Apply the phase shift to align the solar center with the phase center

    Parameters
    ----------
    msname : str
        Name of the measurement set
    cellsize : float
        Cell size of the image in arcsec
    imsize : int
        Size of the image in pixels
    """

    def __init__(self, msname=None, cellsize=None, imsize=None):
        self.msname = msname
        self.cellsize = cellsize  # in arcsec
        self.imsize = imsize

    def get_observation_time(self, imagename):
        """When the FITS file or CASA image was taken, "2023-03-10T13:25:00.3"
        in UTC (or the day alone, where it says no more), or None."""
        obs_time = None
        try:
            if os.path.isdir(imagename):
                when = record_time(casa_info(imagename).csys_record)
                obs_time = when and when.isoformat()
            else:
                obs_time = header_time(fits.getheader(readable_image_path(imagename)))
        except Exception as e:
            print(f"Error extracting observation time: {e}")

        if obs_time:
            print(f"Observation time extracted: {obs_time}")
        else:
            print("Warning: Could not extract observation time from image header")

        return obs_time

    def get_solar_position(self, obs_time, imagename=None, header=None):
        """
        Get the true RA/DEC of the Sun at the given observation time using ephemeris.

        With ``imagename`` (a FITS file; ``header`` its header, read if not
        given) it is the Sun as the telescope of that image saw it, as the
        conversion to helioprojective has it (``observer.sun_radec``), so
        that the shifted image's Sun is at Solar X = Y = 0. Without one, or
        for an image that does not say where its telescope was, it is the Sun
        seen from the Earth's centre. ``self.sun_seen_from`` then names who
        saw it (None for the Earth's centre).

        Parameters
        ----------
        obs_time : str or astropy.time.Time
            Observation time as ISO format string or Time object

        Returns
        -------
        tuple (float, float)
            Solar RA and DEC in degrees
        """
        from astropy.time import Time

        from .observer import sun_radec

        if not isinstance(obs_time, Time):
            obs_time = Time(utc_time(obs_time) or obs_time, scale="utc")
        if imagename is not None and header is None:
            header = fits.getheader(readable_image_path(imagename))

        ra_deg, dec_deg, self.sun_seen_from = sun_radec(imagename, header, obs_time)

        print(
            f"True solar position (ephemeris, seen from {self.sun_seen_from or 'the centre of the Earth'}): "
            f"RA = {ra_deg:.6f} deg, DEC = {dec_deg:.6f} deg"
        )

        return ra_deg, dec_deg

    def get_phasecenter(self):
        """
        Get the phase center of the MS

        Returns
        -------
        tuple
            (radec_str, radeg, decdeg) - RA/DEC as string and degrees
        """
        if self.msname is None:
            print("Error: MS name not provided")
            return None, None, None

        ms_meta = msmetadata()
        ms_meta.open(self.msname)

        # Get field ID 0 (assuming single field)
        t = table()
        t.open(f"{self.msname}/FIELD")
        direction = t.getcol("PHASE_DIR")
        t.close()

        # Convert to degrees
        radeg = np.degrees(direction[0][0][0])
        decdeg = np.degrees(direction[0][0][1])

        # Format as strings
        ra_hms = self.deg2hms(radeg)
        dec_dms = self.deg2dms(decdeg)

        ms_meta.close()
        return [ra_hms, dec_dms], radeg, decdeg

    def deg2hms(self, ra_deg):
        """
        Convert RA from degrees to HH:MM:SS.SSS format

        Parameters
        ----------
        ra_deg : float
            RA in degrees

        Returns
        -------
        str
            RA in HH:MM:SS.SSS format
        """
        ra_hour = ra_deg / 15.0
        ra_h = int(ra_hour)
        ra_m = int((ra_hour - ra_h) * 60)
        ra_s = ((ra_hour - ra_h) * 60 - ra_m) * 60
        return f"{ra_h:02d}h{ra_m:02d}m{ra_s:.3f}s"

    def deg2dms(self, dec_deg):
        """
        Convert DEC from degrees to DD:MM:SS.SSS format

        Parameters
        ----------
        dec_deg : float
            DEC in degrees

        Returns
        -------
        str
            DEC in DD:MM:SS.SSS format
        """
        dec_sign = "+" if dec_deg >= 0 else "-"
        dec_deg = abs(dec_deg)
        dec_d = int(dec_deg)
        dec_m = int((dec_deg - dec_d) * 60)
        dec_s = ((dec_deg - dec_d) * 60 - dec_m) * 60
        return f"{dec_sign}{dec_d:02d}d{dec_m:02d}m{dec_s:.3f}s"

    def create_circular_mask(self, h, w, center=None, radius=None):
        """
        Create a circular mask for an image

        Parameters
        ----------
        h, w : int
            Height and width of the image
        center : tuple
            (x, y) center of the circle
        radius : float
            Radius of the circle

        Returns
        -------
        ndarray
            Boolean mask array (True inside circle, False outside)
        """
        if center is None:
            center = (int(w / 2), int(h / 2))
        if radius is None:
            radius = min(center[0], center[1], w - center[0], h - center[1])

        Y, X = np.ogrid[:h, :w]
        dist_from_center = np.sqrt((X - center[0]) ** 2 + (Y - center[1]) ** 2)

        mask = dist_from_center <= radius
        return mask

    def cal_solar_phaseshift(self, imagename, fit_gaussian=True, sigma=10, is_hpc=None):
        """
        Calculate the phase shift needed to align the apparent solar position with the true position.

        At low frequencies, ionospheric refraction shifts the apparent solar position.
        This method finds WHERE THE SUN APPEARS (apparent position via Gaussian/centroid,
        see ``sun_centre``) and WHERE IT SHOULD BE (true position from ephemeris, or
        (0,0) for HPC images).

        Parameters
        ----------
        imagename : str
            Name of the image
        fit_gaussian : bool
            Fit a Gaussian to the Sun to estimate the apparent center. The fit sees
            the whole patch of emission round the brightest pixel, however many
            pixels the Sun is across
        sigma : float
            If Gaussian fitting is not used, threshold for estimating center of mass:
            the emission above ``sigma`` times the noise away from the Sun
        is_hpc : bool or None
            If True, image is in helioprojective coordinates (target (0,0) Solar-X/Y).
            If False, image is in RA/Dec (target ephemeris position).
            If None, will auto-detect from image headers.

        Returns
        -------
        dict
            Dictionary containing:
            - 'true_ra': float - True solar RA in degrees (from ephemeris) or 0 for HPC
            - 'true_dec': float - True solar DEC in degrees (from ephemeris) or 0 for HPC
            - 'assumed': str or None - Why the true position is not known, and is the
              image's phase centre instead
            - 'apparent_pix_x': float - X pixel position of apparent sun center (0-based)
            - 'apparent_pix_y': float - Y pixel position of apparent sun center (0-based)
            - 'apparent_ra': float - Apparent RA in degrees (from image)
            - 'apparent_dec': float - Apparent DEC in degrees (from image)
            - 'needs_shift': bool - Whether phase shift is required
            - 'is_hpc': bool - Whether the image is in helioprojective coordinates
            - 'warning': str or None - What tells that the Gaussian was fitted to a
              burst or a bright region and not to the disk (``sun_centre.burst_sign``)
            - 'gaussian_failed': bool - The Gaussian fit failed: the centre of mass
              was taken
            - 'not_found': str or None - Why the Sun was not found in the image (the
              apparent position is then None, and 'needs_shift' says nothing)
            - 'seen_from': str or None - Whose Sun 'true_ra' and 'true_dec' are: the
              image's observatory (or "the telescope"), None for the Earth's centre
            - 'grid': tuple - The image's pixels, along x and y, and their sizes
            - 'true_pix': tuple or None - The pixel (x, y), 0-based, that the image has
              at the true position
        """
        result = {
            "true_ra": None,
            "true_dec": None,
            "assumed": None,
            "apparent_pix_x": None,
            "apparent_pix_y": None,
            "apparent_ra": None,
            "apparent_dec": None,
            "needs_shift": False,
            "is_hpc": False,
            "warning": None,
            "gaussian_failed": False,
            "not_found": None,
            "seen_from": None,
            "grid": None,
            "true_pix": None,
        }

        # Convert CASA image to FITS at the start for unified processing
        is_casa_image = os.path.isdir(imagename)
        temp_fits_file = None
        working_fits = imagename if is_casa_image else readable_image_path(imagename)

        if is_casa_image:
            print("Converting CASA image to FITS for processing...")
            image_path = os.path.dirname(os.path.abspath(imagename))
            temp_fits_file = f"{image_path}/temp_phase_calc_{os.getpid()}.fits"
            # (a failure raises: an empty result would read as no shift needed)
            exportfits_subprocess(
                imagename=imagename,
                fitsimage=temp_fits_file,
                dropdeg=False,
                dropstokes=False,
                overwrite=True,
            )
            working_fits = temp_fits_file
        # Now work exclusively with FITS file
        # (a damaged one raises: that is no image without a Sun)
        data, header = fits.getdata(working_fits, header=True)
        result["grid"] = _pixel_grid(header)

        # Auto-detect HPC if not specified
        if is_hpc is None:
            is_hpc = header_frame(header) == "solar"
            if is_hpc:
                print("Detected helioprojective coordinates (Solar-X/Y)")

        result["is_hpc"] = is_hpc

        # Get current phase center (reference RA/DEC)
        if self.msname:
            radec_str, radeg, decdeg = self.get_phasecenter()
        else:
            radeg, decdeg = _in_2000(header, header.get("CRVAL1", 0), header.get("CRVAL2", 0))

        # The cell size (arcsec) and the size of the image, if they were not given
        nx, _ny, cell, _cell_y = result["grid"]
        self.cellsize = cell * 3600.0 if self.cellsize is None else self.cellsize
        self.imsize = nx if self.imsize is None else self.imsize

        # Step 1: Get TRUE solar position
        if is_hpc:
            # For HPC images, target position is (0,0) Solar-X/Y
            print("Target position: Solar-X = 0 arcsec, Solar-Y = 0 arcsec")
            result["true_ra"] = 0.0
            result["true_dec"] = 0.0
        else:
            # For RA/Dec images, get position from ephemeris
            obs_time = self.get_observation_time(working_fits)
            if day_alone(header):
                result["assumed"] = "it gives the day it was taken, but not the time"
            elif obs_time:
                try:
                    true_ra, true_dec = self.get_solar_position(
                        obs_time, working_fits, header
                    )
                    result["true_ra"] = true_ra
                    result["true_dec"] = true_dec
                    result["seen_from"] = self.sun_seen_from
                except Exception as e:
                    result["assumed"] = f"the Sun's position at {obs_time} could not be worked out ({e})"
            else:
                result["assumed"] = "it has no observation date"
            if result["assumed"]:
                print(f"Warning: the image's phase centre is taken for the Sun's position: {result['assumed']}")
                result["true_ra"] = radeg
                result["true_dec"] = decdeg
        result["true_pix"] = _pixel_at(header, result["true_ra"], result["true_dec"])

        # Step 2: Find APPARENT solar position using image-based methods
        apparent_ra = None
        apparent_dec = None
        apparent_pix_x = None
        apparent_pix_y = None

        try:
            data_2d = _with_the_sun(header, data)

            # Method 1: a Gaussian fitted to the Sun, if requested
            if fit_gaussian:
                try:
                    fit = sun_centre.gaussian_centre(data_2d)
                    apparent_pix_x, apparent_pix_y = float(fit.x), float(fit.y)
                    print(
                        f"Gaussian fit centre: pixel ({apparent_pix_x:.2f}, {apparent_pix_y:.2f})"
                    )
                    result["warning"] = sun_centre.burst_sign(fit, self.cellsize)
                    if result["warning"]:
                        print(f"Warning: {result['warning']} {sun_centre.BURST_ADVICE}")

                except Exception as e:
                    print(f"Gaussian fitting failed: {e}, using the centre of mass")
                    result["gaussian_failed"] = True

            # Method 2: Center of mass (fallback or default): the middle of the
            # emission above the threshold, within 5 degrees of the image
            # centre. The threshold counts in the noise away from the Sun: the
            # RMS of the whole image, the Sun's own values in it, put 10 x RMS
            # near the peak of an image the Sun fills a good part of
            if apparent_pix_x is None:
                circular_mask = self.create_circular_mask(
                    data_2d.shape[0],
                    data_2d.shape[1],
                    center=(int(data_2d.shape[1] / 2), int(data_2d.shape[0] / 2)),
                    radius=int(5 / (self.cellsize / 3600.0)),
                )
                centre = sun_centre.centre_of_mass(
                    data_2d, sigma * sun_centre.threshold_noise(data_2d), circular_mask
                )
                if centre is None:
                    raise ValueError(f"no emission above {sigma:g} × RMS")
                apparent_pix_x, apparent_pix_y = float(centre[0]), float(centre[1])

            try:
                world = sky_wcs(header).wcs_pix2world([[apparent_pix_x, apparent_pix_y]], 0)[0]
                apparent_ra, apparent_dec = _in_2000(header, float(world[0]), float(world[1]))
            except Exception as e:
                print(f"Error converting pixel to world coordinates: {e}")

            if apparent_ra is not None and apparent_dec is not None:
                print(
                    f"Apparent solar position: RA = {apparent_ra:.6f} deg, DEC = {apparent_dec:.6f} deg"
                )
            print(f"Apparent pixel position: ({apparent_pix_x:.2f}, {apparent_pix_y:.2f})")

        except Exception as e:
            print(f"Error in apparent position calculation: {e}")
            result["not_found"] = reason(e)

        finally:
            # Clean up temp FITS file if we created one
            if temp_fits_file and os.path.exists(temp_fits_file):
                os.remove(temp_fits_file)

        # Store apparent position results
        result["apparent_ra"] = apparent_ra
        result["apparent_dec"] = apparent_dec
        result["apparent_pix_x"] = apparent_pix_x
        result["apparent_pix_y"] = apparent_pix_y

        # Determine if shift is needed
        if result["true_ra"] is not None and apparent_ra is not None:
            # (the two RAs can differ by a full turn: 350 and -10 deg)
            delta_ra = (result["true_ra"] - apparent_ra + 180) % 360 - 180
            offset = np.sqrt(
                (delta_ra * np.cos(np.deg2rad(apparent_dec))) ** 2
                + (result["true_dec"] - apparent_dec) ** 2
            )
            # Shift is needed if offset is more than 1 cell
            if offset > (self.cellsize / 3600.0):
                result["needs_shift"] = True
                print(f"Phase shift needed: offset = {offset * 3600:.2f} arcsec")
            else:
                print(
                    f"No significant shift needed: offset = {offset * 3600:.2f} arcsec"
                )

        return result

    def shift_phasecenter(self, imagename, ra=None, dec=None, phase_result=None, outfile=None):
        """
        Shift the coordinates of the image, in place or in the copy ``outfile``,
        so that the apparent solar position maps to the true one.

        This sets:
        - CRPIX = apparent pixel position (where sun appears due to refraction)
        - CRVAL = true RA/DEC (from ephemeris, where sun actually is)

        Parameters
        ----------
        imagename : str
            Name of the image
        ra : float, optional
            True solar RA in degrees, without a ``phase_result``: the image's
            reference pixel is then the one it has that position at
        dec : float, optional
            True solar DEC in degrees, as ``ra``
        phase_result : dict, optional
            Result from cal_solar_phaseshift() containing true and apparent positions
        outfile : str, optional
            Name of the shifted image, of the same kind, if it is not to be the
            image itself. It is there once it is shifted

        Returns
        -------
        int
            Success code 0: Successfully shifted, 2: Error
        """
        shift = phase_result or {"true_ra": ra, "true_dec": dec}
        if shift.get("true_ra") is None or shift.get("true_dec") is None:
            print("Error: No true solar position available")
            return 2
        try:
            if not os.path.isdir(imagename):
                with complete(outfile or imagename) as part:
                    write_shifted(imagename, part, shift)
            elif outfile:
                with complete(outfile.rstrip("/")) as part:
                    _copy(imagename, part)
                    self._shift_casa_image(part, shift)
            else:
                self._shift_casa_image(imagename.rstrip("/"), shift)
        except Exception as e:
            print(f"Error in shift_phasecenter: {reason(e)}")
            return 2
        print(
            f"Phase centre shifted: CRVAL = ({self.deg2hms(shift['true_ra'])}, "
            f"{self.deg2dms(shift['true_dec'])})"
        )
        return 0

    def _shift_casa_image(self, imagename, shift):
        """:meth:`shift_phasecenter` of a CASA image."""
        ra, dec = shift["true_ra"], shift["true_dec"]
        x, y = shift.get("apparent_pix_x"), shift.get("apparent_pix_y")
        with as_fits(imagename, f"{imagename}.wcs.fits") as path:
            header = fits.getheader(path)
        if shift.get("grid") is None and header_frame(header) == "solar":
            raise ValueError("It is in Solar XY, not in RA/Dec")
        if x is None or y is None:
            x, y = _pixel_at(header, ra, dec, needed=True)
        ra, dec = _in_2000(header, ra, dec, back=True)
        # CASA counts pixels from 0, and its CRVAL is in radians
        for key, value in (
            ("CRPIX1", x), ("CRPIX2", y), ("CRVAL1", np.deg2rad(ra)), ("CRVAL2", np.deg2rad(dec)),
        ):  # fmt: skip
            imhead_subprocess(imagename=imagename, mode="put", hdkey=key, hdvalue=str(float(value)))

    def shift_phasecenter_ms(self, msname, ra, dec):
        """
        Apply phase shift to a measurement set

        Parameters
        ----------
        msname : str
            Name of the measurement set
        ra : float
            RA of the new phase center in degrees
        dec : float
            DEC of the new phase center in degrees

        Returns
        -------
        int
            Success code 0: Successfully shifted, 1: Error in shifting
        """
        try:
            # Create a table tool
            t = table()

            # Get original phase center from MS
            t.open(f"{msname}/FIELD")
            orig_dir = t.getcol("PHASE_DIR")
            # Convert the new coordinates to radians
            new_ra_rad = np.deg2rad(ra)
            new_dec_rad = np.deg2rad(dec)

            # Format for display
            ra_hms = self.deg2hms(ra)
            dec_dms = self.deg2dms(dec)
            orig_ra_deg = np.degrees(orig_dir[0][0][0])
            orig_dec_deg = np.degrees(orig_dir[0][0][1])
            orig_ra_hms = self.deg2hms(orig_ra_deg)
            orig_dec_dms = self.deg2dms(orig_dec_deg)

            print(
                f"Original phase centre: RA = {orig_ra_hms} ({orig_ra_deg} deg), DEC = {orig_dec_dms} ({orig_dec_deg} deg)"
            )
            print(
                f"New phase centre: RA = {ra_hms} ({ra} deg), DEC = {dec_dms} ({dec} deg)"
            )

            # Update the phase center
            for i in range(orig_dir.shape[0]):
                orig_dir[i][0][0] = new_ra_rad
                orig_dir[i][0][1] = new_dec_rad

            # Write back to the table
            t.putcol("PHASE_DIR", orig_dir)
            t.close()

            # Update UVW coordinates to match the new phase center
            fixvis_subprocess(
                vis=msname,
                outputvis="",
                phasecenter=f"J2000 {ra_hms} {dec_dms}",
                datacolumn="all",
            )

            print("Phase centre of MS successfully updated")
            return 0
        except Exception as e:
            print(f"Error shifting phase centre in MS: {e}")
            return 1

    def apply_shift_to_multiple_fits(
        self,
        ra,
        dec,
        input_pattern,
        output_pattern=None,
        stokes=None,
        visual_center=False,
        use_multiprocessing=True,
        max_processes=None,
        phase_result=None,
    ):
        """
        Apply the same phase shift to multiple images

        Parameters
        ----------
        ra : float
            RA of the solar center in degrees, without a ``phase_result``
        dec : float
            DEC of the solar center in degrees, as ``ra``
        input_pattern : str
            Glob pattern for input files (e.g., "path/to/*.fits")
        output_pattern : str, optional
            Pattern for output files, * standing for the name of each input
            (if None, FITS files are changed in place and a CASA image gets a
            FITS file beside it)
        stokes : str, optional
            The Stokes plane to write alone (if None, all of them)
        visual_center : bool
            Whether to also move the Sun to the middle of the images
        use_multiprocessing : bool
            Whether to use multiprocessing for batch processing
        max_processes : int, optional
            Maximum number of processes to use (defaults to number of CPU cores)
        phase_result : dict, optional
            Result from cal_solar_phaseshift() to apply to all files

        Returns
        -------
        list
            List of [success_count, total_count]
        """
        files = sorted(glob.glob(input_pattern))
        if not files:
            print(f"No files found matching pattern: {input_pattern}")
            return [0, 0]
        print(f"Found {len(files)} files matching pattern: {input_pattern}")
        print(f"Applying phase shift: RA = {ra} deg, DEC = {dec} deg")
        shift = phase_result or {"true_ra": ra, "true_dec": dec}
        tasks = []
        for file in files:
            if output_pattern:
                folder, name = os.path.split(output_pattern)
                output = os.path.join(folder, output_name(name, file))
            else:
                output = file if named_as_fits(file) and os.path.isfile(file) else f"{file.rstrip('/')}.fits"
            tasks.append((file, output, shift, stokes, visual_center))
        processes = min(len(files), max_processes or multiprocessing.cpu_count())
        if use_multiprocessing and processes > 1:
            with process_pool(processes) as pool:
                failures = pool.map(_shift_file, tasks)
        else:
            failures = [_shift_file(task) for task in tasks]
        for file, failure in zip(files, failures):
            if failure:
                print(f"{file}: {failure}")
        done = failures.count(None)
        print(f"Successfully processed {done}/{len(files)} files")
        return [done, len(files)]


def _write_centred(imagename):
    """Write the image with its reference pixel, the Sun, in the middle:
    <name>_centered.fits beside it."""
    output = os.path.join(os.path.dirname(imagename), f"{image_stem(imagename)}_centered.fits")
    with as_fits(imagename, f"{output}.whole.fits") as path, fits.open(path) as hdul:
        header, data = hdul[0].header, hdul[0].data
        write_with_beams(hdul, output, centred(data, header), header)
    print(f"Created a visually centred image: {output}")


def main():
    """
    Main function to run from command line. Returns 1 if something that was
    asked for was not done, 0 otherwise
    """
    parser = argparse.ArgumentParser(
        description="Calculate and apply phase shifts to solar images"
    )
    parser.add_argument(
        "--imagename",
        type=str,
        required=False,
        help="Input image name (CASA or FITS format) for calculating phase shift",
    )
    parser.add_argument(
        "--msname", type=str, default=None, help="Measurement Set (optional)"
    )
    parser.add_argument(
        "--cellsize",
        type=float,
        default=None,
        help="Cell size in arcsec (optional, will be read from image if not provided)",
    )
    parser.add_argument(
        "--imsize",
        type=int,
        default=None,
        help="Image size in pixels (optional, will be read from image if not provided)",
    )
    parser.add_argument(
        "--stokes",
        type=str,
        default=None,
        help="With --input_pattern: the Stokes plane to write alone (default: all of them)",
    )
    parser.add_argument(
        "--fit_gaussian",
        action="store_true",
        default=False,
        help="Use Gaussian fitting for the solar centre (warns when the fit is of a burst, not the disk)",
    )
    parser.add_argument(
        "--sigma",
        type=float,
        default=10,
        help="Threshold for the centre-of-mass calculation, in units of the noise away from the Sun (default: 10)",
    )
    parser.add_argument(
        "--apply_shift",
        action="store_true",
        default=True,
        help="Apply the shift to the image (this is done without the option too)",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Output image name (if not specified, input image will be modified)",
    )
    parser.add_argument(
        "--visual_center",
        action="store_true",
        default=False,
        help="Also move the pixels, so that the Sun is in the middle: of the outputs of --input_pattern, "
        "or in a second file beside --output (*_centered.fits)",
    )

    # New arguments for batch processing
    parser.add_argument(
        "--ra",
        type=float,
        default=None,
        help="RA of the Sun's centre in degrees (J2000), with --dec: instead of looking for it in the image. "
        "An image keeps its coordinates then: its reference pixel is put at that place. (One of a pipeline that "
        "has the Sun beside its place in J2000 gets the RA/Dec of J2000)",
    )
    parser.add_argument(
        "--dec",
        type=float,
        default=None,
        help="Dec of the Sun's centre in degrees (J2000)",
    )
    parser.add_argument(
        "--apply_to_ms",
        action="store_true",
        default=False,
        help="Shift the Measurement Set of --msname too",
    )
    parser.add_argument(
        "--input_pattern",
        type=str,
        default=None,
        help="Do this to every image of this pattern, by the shift of --imagename (for example \"/path/to/*.fits\")",
    )
    parser.add_argument(
        "--output_pattern",
        type=str,
        default=None,
        help='Names of their outputs, * standing for that of each input (for example "/path/to/shifted_*.fits")',
    )

    args = parser.parse_args()
    if (args.ra is None) != (args.dec is None):
        parser.error("the Sun's centre needs both --ra and --dec")
    try:
        return _run(args)
    except Exception as e:
        print(f"Error: {reason(e)}")
        return 1


def _run(args):
    """Does what ``args``, those of the command line, ask for. Returns what the command ends with."""
    if args.output:
        args.output = args.output.rstrip("/") or args.output
        if args.imagename and (os.path.isfile(args.output) or is_casa_image(args.output)):
            was, is_now = is_casa_image(args.output), is_casa_image(args.imagename)
            if was != is_now:
                raise ValueError(f"{args.output} is {'a CASA image' if was else 'a file'}, and what would take its "
                                 f"place is {'a CASA image' if is_now else 'a file'}: give --output another name")

    # Initialize the object
    spc = SolarPhaseCenter(
        msname=args.msname, cellsize=args.cellsize, imsize=args.imsize
    )

    # Determine phase shift coordinates
    if args.ra is not None and args.dec is not None:
        # Use provided coordinates
        ra = args.ra
        dec = args.dec
        phase_result = None
        needs_shift = True
        print(f"Using provided coordinates: RA = {ra} deg, DEC = {dec} deg")
    elif args.imagename:
        # Calculate from image
        phase_result = spc.cal_solar_phaseshift(
            imagename=args.imagename, fit_gaussian=args.fit_gaussian, sigma=args.sigma
        )
        if phase_result["apparent_pix_x"] is None or phase_result["apparent_pix_y"] is None:
            # (not "no shift needed": there is nothing to tell it by)
            why = phase_result.get("not_found")
            print(
                f"Error: the Sun was not found in {args.imagename}"
                + (f" ({why})" if why else "")
                + ": nothing was shifted"
            )
            return 1
        ra, dec = phase_result["true_ra"], phase_result["true_dec"]
        needs_shift = phase_result["needs_shift"]
        print(f"Calculated solar centre: RA = {ra} deg, DEC = {dec} deg")
        print(f"Phase shift needed: {needs_shift}")
    else:
        print(
            "Error: give an image to look for the Sun in (--imagename), or its position (--ra and --dec)"
        )
        return 1

    failed = False
    # Handle MS phase shift
    if args.apply_to_ms and args.msname:
        if needs_shift:
            result = spc.shift_phasecenter_ms(args.msname, ra, dec)
            if result == 0:
                print(f"Successfully applied phase shift to MS: {args.msname}")
            else:
                print(f"Failed to apply phase shift to MS: {args.msname}")
                failed = True
        else:
            print("No phase shift needed for the MS")

    # Handle batch processing of FITS files
    if args.input_pattern:
        if needs_shift:
            success_count, total_count = spc.apply_shift_to_multiple_fits(
                ra,
                dec,
                args.input_pattern,
                args.output_pattern,
                args.stokes,
                args.visual_center,
                phase_result=phase_result,
            )
            if success_count == total_count > 0:
                print(f"Successfully applied phase shift to all {total_count} files")
            else:
                print(
                    f"Applied phase shift to {success_count} out of {total_count} files"
                )
                failed = True
        else:
            print("No phase shift needed for the image files")

    # Handle single image (original functionality)
    elif args.imagename and args.apply_shift and needs_shift:
        result = spc.shift_phasecenter(
            imagename=args.imagename,
            ra=ra,
            dec=dec,
            phase_result=phase_result,
            outfile=args.output,
        )

        if result == 0:
            print("Phase shift successfully applied")
            if args.visual_center and args.output:
                _write_centred(args.output)
        else:
            print("Error applying phase shift")
            failed = True
    elif args.imagename and args.output and not needs_shift:
        # User requested output file but no shift needed
        with complete(args.output) as part:
            _copy(args.imagename, part)
        print(f"No phase shift needed. Copied original image to {args.output}")

        # If visual centering was requested but no shift needed, still create it
        if args.visual_center:
            _write_centred(args.output)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
