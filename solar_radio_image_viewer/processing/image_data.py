"""
Reading pixel data (one Stokes plane, optional thresholding) from FITS/CASA images.

Planes are indexed [x, y] (CASA's axis order; the viewer draws them
transposed), and a noise box is (x1, x2, y1, y2) in the same pixels. Of a cube
one plane is read (processing/planes.py), never the whole of it.
"""

import logging
import os
from typing import NamedTuple, Optional

import numpy as np

from ..utils.reasons import sentence, why_failed
from .casa_tasks import CasaMissing
from .dependencies import CASA_AVAILABLE, CASA_ERROR, IA
from .fits_io import is_casa_image, is_fits, readable_image_path, what_is_wrong
from .image_meta import (
    CasaInfo,
    beam_shown,
    casa_info,
    coordsys_from_record,
    file_signature,
    fits_header,
    note_signature,
    remember_casa_info,
    remember_fits_header,
    sky_axes,
)
from .planes import Planes, PlaneUnavailable, header_of, image_planes, place_of, plane_to_show, record_of
from .stokes import (
    SUN_RADIUS_ARCMIN,
    StokesUnavailable,
    casa_stokes_labels,
    fallback_product,
    fits_stokes_axis,
    fits_stokes_labels,
    get_available_stokes,
    missing_planes,
    read_planes,
    stokes_product,
    uses_rms,
)

logger = logging.getLogger(__name__)


class ImageUnreadable(Exception):
    """Neither CASA nor the FITS reader can read an image file."""


class ImageNotShown(ImageUnreadable):
    """A file that cannot be opened at all, or that holds no image the viewer
    can show. Its text says why, as a sentence for the user, and ``advice`` in
    another what one can do, if anything."""

    def __init__(self, why, advice=""):
        super().__init__(why, advice)  # (as it is sent from one process to another)
        self.advice = advice

    def __str__(self):
        return self.args[0]


class ImageRead(NamedTuple):
    """Everything a load reads from an image file (see :func:`read_image`),
    in a form a worker process can send back."""

    signature: Optional[tuple]  # file_signature() of the file read
    stokes: str  # the Stokes product read
    available: list  # the Stokes planes the image has (get_available_stokes)
    pix: np.ndarray  # the product's pixels, [x, y]
    # coordsys.torecord(), the plane read its first (planes.record_of); None
    # from the FITS reader
    csys_record: Optional[dict]
    psf: Optional[dict]  # restoring beam of the plane read; None from the FITS reader
    info: Optional[CasaInfo]  # what ia.open reports; None from the FITS reader
    header: Optional[object]  # primary header of a FITS file
    rms_box: Optional[tuple] = None  # the box chosen by read_new_image, if it did
    planes: Planes = Planes()  # what a cube holds
    plane: int = 0  # the one read, its number among them
    # Of a difference: what the image was compared with, a differences.Compared
    # (or was when it was saved as one, see saved_difference), or why it was not
    # and the pixels are its own
    compared: Optional[tuple] = None
    refused: str = ""

    def remember(self):
        """Cache the metadata read with the pixels in this process, so the
        viewer's header and coordinate readers need not open the file again."""
        if self.signature is None:
            return
        note_signature(self.signature)
        if self.info is not None:
            remember_casa_info(self.signature, self.info)
        if self.header is not None:
            remember_fits_header(self.signature, self.header)


def downsample_factor(sky_shape, target_size):
    """The factor that brings the larger sky dimension of ``sky_shape`` down
    to about ``target_size`` pixels (1 for no downsampling)."""
    if target_size > 0 and max(sky_shape) > target_size:
        return max(1, int(np.ceil(max(sky_shape) / target_size)))
    return 1


def _finite(pixels):
    """``pixels``, changed in place, with the infinite ones blank: they are no
    brightness, and one of them would be the whole range, or every peak."""
    pixels[np.isinf(pixels)] = np.nan
    return pixels


def get_pixel_values_from_image(
    imagename,
    stokes,
    thres,
    rms_box=(0, 200, 0, 130),
    downsample=1,
    target_size=0,
    sun_radius=SUN_RADIUS_ARCMIN,
    plane=0,
):
    """
    Retrieve pixel values from a CASA image or FITS file.

    Only the planes the product needs are read: their Stokes planes, of one
    channel (or time), and with ``downsample`` every Nth pixel.

    Parameters:
      imagename : str
         Path to the CASA image directory or FITS file.
      stokes : str
         The stokes parameter to extract ("I", "Q", "U", "V", "L", "Lfrac",
         "Vfrac", "Q/I", "U/I", "U/V", "PANG", or a correlation the image
         holds: "RR", "LL", "XX"...).
      thres : float
         Threshold, in units of the RMS, for the derived parameters.
      rms_box : tuple, optional
         Region (x1, x2, y1, y2), in the pixels returned, for RMS estimation.
      downsample : int, optional
         Fixed factor by which to downsample. Default is 1 (no downsampling).
         If target_size is set, this is ignored.
      target_size : int, optional
         Target maximum dimension in pixels. If > 0, downsample factor is calculated
         automatically to achieve approximately this size. Default is 0 (disabled).
      sun_radius : float, optional
         How far from the Sun's centre, in arcminutes, the derived ratios and
         the angle are given (blank further out). 0: over the whole image.
      plane : int, optional
         Which plane of a cube, by its number from 0 (see planes.py).

    Returns:
      pix : numpy.ndarray
         The extracted pixel data.
      csys : object
         Coordinate system object from CASA, the plane read its first.
      psf : object
         Beam information from CASA, of the plane read.

    Raises:
      StokesUnavailable: If the image has no plane the product needs.
      PlaneUnavailable: If it is no cube, or one of fewer planes.
      ImageNotShown: If it is no image of the sky, or of real numbers.
      RuntimeError: For errors in reading the image.
    """

    if not CASA_AVAILABLE:
        raise CasaMissing(CASA_ERROR)

    signature = file_signature(imagename)
    try:
        ia_tool, readable = IA(), readable_image_path(imagename)
        ia_tool.open(readable)
    except Exception as e:
        raise RuntimeError(f"Failed to open image {imagename}: {e}")

    try:
        info = CasaInfo.from_image_tool(ia_tool)
        # Spare the viewer's header/coordsys readers another open of this file
        remember_casa_info(signature, info.copy())
        if "complex" in ia_tool.pixeltype():
            raise ImageNotShown(
                "Its pixels are complex numbers: SolarViewer shows images of real numbers."
            )
        dimension_names = [str(name) for name in info.summary["axisnames"]]
        shape = [int(n) for n in info.summary["shape"]]
        try:
            x_idx, y_idx = sky_axes(dimension_names)
        except ValueError as e:
            if is_casa_image(imagename):
                raise ImageNotShown(str(e)) from e
            raise  # (the FITS reader shows it in pixels)
        # CASA takes the memory for a plane before it looks whether the file has it: of one that
        # is cut short, or has a damaged header, that can be more than the computer has
        if os.path.isfile(readable) and shape[x_idx] * shape[y_idx] > os.path.getsize(readable):
            raise RuntimeError("the file is shorter than its header says")

        # Calculate smart downsample factor based on image dimensions
        if target_size > 0:
            downsample = downsample_factor((shape[x_idx], shape[y_idx]), target_size)

        csys = info.coordsys()
        stokes_idx = (
            dimension_names.index("Stokes") if "Stokes" in dimension_names else None
        )
        labels = casa_stokes_labels(csys) if stokes_idx is not None else None
        # Where the plane lies along the axes that are neither sky nor Stokes
        others = [axis for axis in range(len(shape)) if axis not in (x_idx, y_idx, stokes_idx)]
        place = dict(zip(others, place_of(plane, [shape[axis] for axis in others])))
        beam = info.beam
        if any(shape[axis] > 1 for axis in others):
            csys = coordsys_from_record(record_of(info.csys_record, image_planes(imagename), plane))
            if "Frequency" in dimension_names:
                beam = beam_shown(ia_tool, place[dimension_names.index("Frequency")])
        # getchunk returns float64 even for a float32 image: keep it float32
        # (half the memory)
        single = ia_tool.pixeltype() == "float"
        # (that of a FITS file is of its blank pixels, which read as NaN)
        masked = info.summary["hasmask"] and is_casa_image(imagename)

        def read_plane(index):
            """The Stokes plane at ``index``, of this channel, as [x, y]."""
            # The one channel, or time, of every axis but the sky axes ...
            blc = [place.get(axis, 0) for axis in range(len(shape))]
            trc = [n - 1 if axis in (x_idx, y_idx) else place.get(axis, 0) for axis, n in enumerate(shape)]
            # ... this Stokes plane, and every ``downsample``th pixel on the sky
            if index is not None:
                blc[stokes_idx] = trc[stokes_idx] = index
            inc = [1] * len(shape)
            inc[x_idx] = inc[y_idx] = downsample
            sky = tuple(slice(None) if axis in (x_idx, y_idx) else 0 for axis in range(len(shape)))
            pixels = ia_tool.getchunk(blc=blc, trc=trc, inc=inc)[sky]
            if masked:
                # What the mask leaves out is no part of the image: tclean masks
                # all that lies outside the primary beam, whatever is there
                good = ia_tool.getchunk(blc=blc, trc=trc, inc=inc, getmask=True)[sky]
                pixels = np.where(good, pixels, np.nan)
            if x_idx > y_idx:
                pixels = pixels.T
            return _finite(pixels.astype(np.float32) if single else pixels)

        planes = read_planes(labels, stokes, read_plane)

        # Adjust coordinate system for downsampled data
        if downsample > 1:
            # Get current increment and reference pixel
            current_inc = csys.increment()
            current_refpix = csys.referencepixel()

            # Scale increment (pixel size) by downsample factor
            new_inc_vals = [v * downsample for v in current_inc["numeric"]]
            csys.setincrement(value=new_inc_vals)

            # Adjust reference pixel position (divide by downsample factor)
            new_refpix_vals = [(v / downsample) for v in current_refpix["numeric"]]
            csys.setreferencepixel(value=new_refpix_vals)
    except (RuntimeError, ImageNotShown):
        raise
    except Exception as e:
        raise RuntimeError(f"This CASA image could not be read: {e}")
    finally:
        ia_tool.close()

    header = None
    if uses_rms(stokes) and is_fits(imagename):  # (the Sun is where it was at the time of the plane)
        header = header_of(fits_header(imagename), image_planes(imagename), plane)
    pix = stokes_product(stokes, planes, thres, rms_box, csys, sun_radius, header)
    return pix, csys, beam


def read_fits_stokes(imagename, stokes, thres, rms_box=(0, 200, 0, 130), plane=0):
    """
    The ``stokes`` product of a FITS file read with astropy, for files CASA
    cannot read. Returns an [x, y] plane like get_pixel_values_from_image,
    computed the same way.
    """
    from astropy.io import fits

    with fits.open(readable_image_path(imagename)) as hdul:
        header = hdul[0].header
        data = hdul[0].data
        labels = fits_stokes_labels(header)
        stokes_axis = fits_stokes_axis(header)
        # NumPy axes are the FITS axes reversed: the last two are y, x
        others = [data.ndim - axis for axis in range(3, data.ndim + 1) if axis != stokes_axis]
        place = dict(zip(others, place_of(plane, [data.shape[axis] for axis in others])))

        def read_plane(plane_idx):
            """The Stokes plane at ``plane_idx``, of this channel (or
            time), as [x, y]."""
            index = [place.get(axis, 0) for axis in range(data.ndim - 2)] + [slice(None), slice(None)]
            if stokes_axis is not None:
                index[data.ndim - stokes_axis] = plane_idx
            return _finite(np.array(data[tuple(index)], dtype=float).T)

        planes = read_planes(labels, stokes, read_plane)
    return stokes_product(stokes, planes, thres, rms_box)


def read_background(imagename, downsample=1):
    """The background plane a prepared coronagraph image carries (the
    extension its primary header's BKGEXT names: the F corona and stray
    light under a LASCO image, see solar_data_downloader/
    LASCO_CALIBRATION.md), as [x, y] float32 sampled every ``downsample``th
    pixel like the image; None when the file has none."""
    from astropy.io import fits

    with fits.open(readable_image_path(imagename)) as hdul:
        name = str(hdul[0].header.get("BKGEXT", "")).strip()
        if not name or name not in hdul or hdul[name].data is None:
            return None
        plane = np.array(hdul[name].data, dtype=np.float32)
    if plane.ndim != 2:
        return None
    step = max(int(downsample or 1), 1)
    return np.ascontiguousarray(plane.T[::step, ::step])


def default_rms_box(shape):
    """The noise box of a newly opened [x, y] image: a band along the
    bottom, inset from the sides."""
    nx, ny = shape[:2]
    return [int(0.05 * nx), int(0.95 * nx), int(0.02 * ny), int(0.20 * ny)]


def _why_not_read(imagename):
    """(why nothing can be read of the file or folder ``imagename``, what to do about
    it), sentences for the user; "" where the readers are to try. CASA and astropy write
    lines of their own to the terminal about a file that does not open or is cut short,
    and again each time: so they do not get it."""
    try:
        if os.path.isdir(imagename):
            os.listdir(imagename)
        else:
            open(imagename, "rb").close()
    except OSError as e:
        return sentence(why_failed(e)), ""
    if is_fits(imagename) and readable_image_path(imagename) == imagename and not _has_a_plane(imagename):
        return what_is_wrong(imagename)
    return "", ""


def _has_a_plane(path):
    """Whether at least the first plane of the image that the FITS file ``path`` begins
    with is there. (Of a cube cut short, the planes that are can be shown.)"""
    from astropy.io import fits

    try:
        with open(path, "rb") as file:
            header = fits.Header.fromfile(file)
            plane = abs(header["BITPIX"]) // 8 * header["NAXIS1"] * header["NAXIS2"]
            return os.path.getsize(path) >= file.tell() + plane
    except (OSError, ValueError, KeyError, TypeError):  # (it begins with none, or its header is cut short)
        return False


def read_new_image(
    imagename,
    stokes,
    threshold,
    rms_box,
    target_size,
    fallback_stokes=None,
    sun_radius=SUN_RADIUS_ARCMIN,
    plane=0,
    of_planes=None,
    against=None,
):
    """:func:`read_image` for a newly opened image, whose ratios are measured
    against its own noise box: its shape is known only once read, so such a
    product is read again, in this one job (one wait, one Cancel)."""
    read = read_image(
        imagename, stokes, threshold, rms_box, target_size, fallback_stokes, sun_radius, plane, of_planes, against
    )
    if read.pix is None or not uses_rms(read.stokes):
        return read
    box = default_rms_box(read.pix.shape)
    if box == list(rms_box):
        return read
    return read_image(
        imagename, read.stokes, threshold, tuple(box), target_size, None, sun_radius, read.plane, None, against
    )._replace(available=read.available, rms_box=tuple(box))


def read_image(
    imagename,
    stokes,
    threshold,
    rms_box,
    target_size,
    fallback_stokes=None,
    sun_radius=SUN_RADIUS_ARCMIN,
    plane=0,
    of_planes=None,
    against=None,
):
    """
    Read what the viewer shows of ``imagename``, as an :class:`ImageRead`:
    the ``stokes`` product's pixels (downsampled to about ``target_size``
    pixels if that is not 0), its coordinates, beam and header. A ratio or
    the angle is given within ``sun_radius`` arcminutes of the Sun's centre
    (0: over the whole image).

    Of a cube the plane with the number ``plane`` is read (see planes.py):
    as fast as the first, and nothing else of it. With ``of_planes`` that is
    one of so many: of an image that has another number of them (the next of
    a series) the first is read.

    With ``against``, a :class:`differences.Against`, the pixels are those of
    the image less another one, where the two can be compared.

    Every file access of a load happens here, so that it can run in a worker
    process (see ``ui/background`` and ``processing/prefetch``). If the image
    lacks a plane ``stokes`` needs and ``fallback_stokes`` is given, that
    product is read instead, or the first the image offers if it lacks
    that too (an image of LL alone shows LL). FITS files CASA cannot read
    are read with astropy, without coordinates or beam.

    Raises StokesUnavailable, PlaneUnavailable, ImageUnreadable if neither
    reader can read it, ImageNotShown if it does not open or there is no image
    to show in it, or CasaMissing for a CASA image where there is no CASA.
    """
    signature = file_signature(imagename)
    why, advice = _why_not_read(imagename)
    if why:
        raise ImageNotShown(why, advice)
    available = get_available_stokes(imagename)
    planes, plane = plane_to_show(imagename, plane, of_planes)
    if fallback_stokes is not None and missing_planes(stokes, available):
        stokes = fallback_product(fallback_stokes, available)
    try:
        pix, csys, psf = get_pixel_values_from_image(
            imagename,
            stokes,
            threshold,
            rms_box=rms_box,
            target_size=target_size,
            sun_radius=sun_radius,
            plane=plane,
        )
        csys_record = csys.torecord()
        info = casa_info(imagename)  # cached by the read above
    except (StokesUnavailable, PlaneUnavailable, ImageNotShown):
        # The image lacks a plane this product needs: say so, rather than
        # showing another plane under this one's name
        raise
    except Exception as e:
        if is_casa_image(imagename):
            if isinstance(e, CasaMissing):
                raise
            raise ImageUnreadable(f"CASA cannot read it: {e}") from e
        from astropy.io import fits

        # FITS files CASA cannot read
        csys_record = psf = info = None
        try:
            pix = read_fits_stokes(imagename, stokes, threshold, rms_box, plane)
        except (StokesUnavailable, PlaneUnavailable):
            raise
        except Exception as fits_err:
            # Last resort: the raw pixels of a 2D image, as [x, y]
            try:
                raw = np.squeeze(fits.getdata(readable_image_path(imagename)))
            except IndexError:
                raw = np.empty(0)  # a FITS file without data
            except Exception as e2:
                why, advice = what_is_wrong(imagename)
                raise ImageNotShown(why, advice) if why else ImageUnreadable(
                    f"Neither CASA nor the FITS reader can read it. CASA: {e}. "
                    f"FITS: {e2}"
                ) from e2
            if raw.ndim != 2:
                why, advice = what_is_wrong(imagename)
                raise ImageNotShown(
                    why or "It is a FITS file, but there is no image of two dimensions in it.", advice
                ) from fits_err
            logger.warning(f"Only the pixels of {imagename} could be read: {fits_err}")
            pix = raw.T

    header = None
    if is_fits(imagename):
        try:
            header = fits_header(imagename)
        except Exception:
            pass
    from .differences import compare, saved_difference

    read = ImageRead(
        signature, stokes, available, pix, csys_record, psf, info, header, planes=planes, plane=plane,
        compared=saved_difference(header),
    )
    if against is None:
        return read
    return compare(read, against, imagename, threshold, rms_box, target_size, sun_radius)
