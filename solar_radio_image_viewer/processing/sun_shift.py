"""
What "Move the Sun to its place" (dialogs/phase_shift.py) has done in worker processes.

Where the Sun is seen in an image, and where it was in truth, is found by
coordinates/move_phasecenter.py, which also writes the moved images: these functions
hand it one image each, and tell the window what to show of it. No Qt here.
"""

import math
from typing import NamedTuple, Optional

import numpy as np

from .conversions import kind_of, why_not
from .fits_io import as_fits
from .image_meta import FRAMES, NO_SKY, header_time, sky_frame, utc_time
from .outputs import complete

ROUND = 6  # solar radii round the Sun: the part of the image that is shown
MOST = 900  # pixels of that part, along its longer side
USUAL_RADIUS = 16 / 60  # degrees: of the Sun of an image that does not say when it was taken


class Seen(NamedTuple):
    """The Sun of an image. Positions are pixels (x, y) of the image, from 0."""

    shift: dict  # what cal_solar_phaseshift found
    place: Optional[tuple]  # where the image has the true position now; None: nowhere
    radius: tuple  # of the Sun's disk, along x and y
    per_pixel: tuple  # ((x to the east, y to the east), (x to the north, y to the north)) in degrees
    picture: np.ndarray  # the values round the Sun [row, column], the first row at the bottom
    corner: tuple  # the pixel in the corner of the picture
    step: int  # pixels of the image for each of the picture
    stands_out: bool  # whether there is more than noise in the image

    @property
    def found(self):
        """Where the Sun is seen, or None."""
        x, y = self.shift["apparent_pix_x"], self.shift["apparent_pix_y"]
        return None if x is None or y is None else (x, y)

    def way(self, seen_at):
        """How far a Sun seen at the pixel ``seen_at`` is moved, in arcsec: (to the east,
        to the north), or along Solar X and Solar Y."""
        x, y = (to - at for to, at in zip(self.place, seen_at))
        return tuple(3600 * (along * x + up * y) for along, up in self.per_pixel)


def measure_reference(reference, use_gaussian, sigma, export, plane=None, look=None):
    """The shift that the image ``reference`` shows (of a cube its first plane, or the
    ``plane`` with that number), as cal_solar_phaseshift gives it. A CASA image, or a
    plane, is read as the FITS file ``export``, which is gone afterwards: what else is
    wanted of the image is ``look(FITS file, shift)``, which is returned instead."""
    from ..coordinates.move_phasecenter import SolarPhaseCenter

    try:
        with as_fits(reference, export, plane) as image:
            if sky_frame(image) is None:  # (nor has a file that is no image)
                raise ValueError(kind_of(image).trouble or NO_SKY)
            finder = SolarPhaseCenter(msname=None)
            shift = finder.cal_solar_phaseshift(imagename=image, fit_gaussian=use_gaussian, sigma=sigma)
            return look(image, shift) if look else shift
    except Exception as e:
        raise ValueError(why_not(e, reference)) from e


def see_sun(reference, use_gaussian, sigma, export, plane=None):
    """:func:`measure_reference`, and what there is to see of it: a :class:`Seen`."""
    return measure_reference(reference, use_gaussian, sigma, export, plane, _seen)


def _plane_with_the_sun(image):
    """(header, values) of the FITS file ``image``, the values as the Sun is looked for in them."""
    from astropy.io import fits

    from ..coordinates.move_phasecenter import _with_the_sun

    data, header = fits.getdata(image, header=True)
    return header, _with_the_sun(header, data)


def _stands_out(values):
    """Whether anything in the image ``values`` is brighter than its noise, as the fit
    looks for the Sun (sun_centre.gaussian_centre). Without that it fits the noise."""
    from scipy.ndimage import gaussian_filter

    from ..coordinates.sun_centre import AREA, SMOOTHING, off_source_noise

    smoothed = gaussian_filter(np.nan_to_num(np.asarray(values, dtype="f8"), nan=0.0, posinf=0.0, neginf=0.0), sigma=SMOOTHING)
    thin = max(1, max(smoothed.shape) // 300)  # (enough of the pixels for the noise, and ten times as fast)
    noise = off_source_noise(smoothed[::thin, ::thin])
    return bool(noise <= 0 or smoothed.max() > AREA * noise)  # (0: it cannot be told)


def _seen(image, shift):
    from astropy.wcs import WCS

    from ..coordinates.move_phasecenter import _in_2000

    header, values = _plane_with_the_sun(image)
    sky = WCS(header).celestial
    there = _in_2000(header, shift["true_ra"], shift["true_dec"], back=True)
    place = tuple(float(at) for at in sky.all_world2pix(*there, 0))
    if not np.isfinite(place).all():
        place = None  # (on the other side of the sky)
    wide, high = shift["grid"][2:]
    radius = _radius(header)
    radii = radius / wide, radius / high
    middles = [at for at in (place, (shift["apparent_pix_x"], shift["apparent_pix_y"])) if at and None not in at]
    corner, step, picture = _part(values, middles, radii)
    return Seen(shift, place, radii, _per_pixel(sky, place), picture, corner, step, _stands_out(values))


def _radius(header):
    """Of the Sun's disk at the time of an image, in degrees."""
    from ..coordinates.sun_globe import sun_radius

    when = utc_time(header_time(header))
    if when is None:
        return USUAL_RADIUS
    from astropy.time import Time

    return sun_radius(header, Time(when))


def _per_pixel(sky, place):
    """How far a pixel along x, and one along y, is on the sky round ``place``."""
    x, y = place or (sky.wcs.crpix[0] - 1, sky.wcs.crpix[1] - 1)
    (lon, lat), *others = (tuple(float(v) for v in sky.all_pix2world(*at, 0)) for at in ((x, y), (x + 1, y), (x, y + 1)))
    narrow = math.cos(math.radians(lat))
    return tuple(zip(*(((((one - lon + 180) % 360) - 180) * narrow, other - lat) for one, other in others)))


def _part(values, middles, radii):
    """The part of the image ``values`` round its ``middles`` that is shown, with fewer
    pixels if it has many: (its corner, how many pixels stand for one, the values)."""
    corner, sizes = [], []
    for axis, length in enumerate((values.shape[1], values.shape[0])):
        at = [middle[axis] for middle in middles] or [length / 2]
        first = max(0, min(math.floor(min(at) - ROUND * radii[axis]), length - 1))
        last = min(length, max(math.ceil(max(at) + ROUND * radii[axis]), first + 1))
        corner.append(first)
        sizes.append(last - first)
    step = max(1, math.ceil(max(sizes) / MOST))
    part = values[corner[1]:corner[1] + sizes[1], corner[0]:corner[0] + sizes[0]]
    if step > 1:
        rows, columns = (max(1, length // step) for length in part.shape)
        whole = np.asarray(part[:rows * step, :columns * step], dtype="f4")
        blocks = whole.reshape(rows, min(step, whole.shape[0]), columns, min(step, whole.shape[1]))
        with np.errstate(invalid="ignore"):
            part = np.nansum(blocks, axis=(1, 3)) / np.isfinite(blocks).sum(axis=(1, 3))
    return tuple(corner), step, np.asarray(part, dtype="f4")


def way_of(shift):
    """How far cal_solar_phaseshift moves the Sun, as :meth:`Seen.way` has it."""
    east = (shift["true_ra"] - shift["apparent_ra"] + 180) % 360 - 180
    return 3600 * east * math.cos(math.radians(shift["apparent_dec"])), 3600 * (shift["true_dec"] - shift["apparent_dec"])


def unlike(pixels, frame, shift):
    """What an image with so many ``pixels`` (along x and y) in the coordinates ``frame``
    has not as the reference image has it, in which ``shift`` was measured; "" if all."""
    reference, other = tuple(shift["grid"][:2]), "solar" if shift["is_hpc"] else "radec"
    if tuple(pixels) != reference:
        sizes = [f"{nx:,} × {ny:,}" for nx, ny in (pixels, reference)]
        return f"It has {sizes[0]} pixels, and the reference image {sizes[1]}"
    if frame is None:
        return NO_SKY
    return "" if frame == other else f"It is in {FRAMES[frame]}, and the reference image in {FRAMES[other]}"


def why_not_moved(kind, shift=None):
    """Why an image of this ``kind`` (conversions.Kind) cannot be moved, by the ``shift`` of
    another if there is one, in words for the user; "" if nothing that is known is in the way."""
    if kind.trouble or kind.frame is None:
        return kind.trouble or NO_SKY
    return unlike(kind.pixels, kind.frame, shift) if shift else ""


def shift_image(task):
    """Worker: write an image, or its Stokes plane ``stokes`` alone, with the
    Sun at its true position to a FITS file (see write_shifted)."""
    from ..coordinates.move_phasecenter import write_shifted

    image, output, stokes, shift, centre = task
    with complete(output) as part:
        write_shifted(image, part, shift, stokes, centre)
    return ""


def why_not_found(shift):
    """Why the Sun is nowhere in the image that ``shift`` was measured in, in the words of
    the window: what is measured there is called the noise, not the RMS."""
    return (shift["not_found"] or "nothing in the image is bright enough").replace("× RMS", "× the noise")


def shift_by_itself(task):
    """Worker: :func:`shift_image` by what the image itself shows. Returns how far, in
    arcsec, and what has to be said of it."""
    from ..coordinates.move_phasecenter import write_shifted

    image, output, stokes, use_gaussian, sigma, centre = task
    with complete(output) as part:
        shift, clear = measure_reference(
            image, use_gaussian, sigma, f"{part}.measured.fits",
            look=lambda fits, shift: (shift, _stands_out(_plane_with_the_sun(fits)[1])))
        if shift["apparent_pix_x"] is None or shift["apparent_pix_y"] is None:
            raise ValueError(f"The Sun was not found: {why_not_found(shift)}")
        write_shifted(image, part, shift, stokes, centre)
    said = (
        "no date: to the middle of its coordinates" if shift["assumed"]
        else "only noise, perhaps" if not clear else "a burst, perhaps" if shift["warning"] else "")
    return math.hypot(*way_of(shift)), said
