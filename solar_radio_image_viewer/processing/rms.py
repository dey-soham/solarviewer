"""
Noise (RMS) estimation and masking pixels far from the Sun.

Planes are indexed [x, y]; an RMS box is (x1, x2, y1, y2) in those pixels.
"""

import numpy as np

from .dependencies import IA
from .fits_io import readable_image_path
from .image_data import default_rms_box
from .image_meta import casa_obs_time, sky_axes
from .stokes import casa_stokes_labels, plane_index, rms_in_box

MIN_BOX_PIXELS = 25  # a noise box with fewer measured pixels than this is not used


def estimate_rms_near_Sun(imagename, stokes="I", box=(0, 200, 0, 130)):
    """RMS of the ``stokes`` plane (first channel) of an image inside ``box``.

    Reads only that plane, found by its Stokes label.
    """
    ia_tool = IA()
    ia_tool.open(readable_image_path(imagename))
    try:
        dimension_names = [str(name) for name in ia_tool.summary()["axisnames"]]
        shape = [int(n) for n in ia_tool.shape()]
        x_idx, y_idx = sky_axes(dimension_names)

        blc = [0] * len(shape)
        trc = [n - 1 if axis in (x_idx, y_idx) else 0 for axis, n in enumerate(shape)]
        if "Stokes" in dimension_names:
            stokes_idx = dimension_names.index("Stokes")
            labels = casa_stokes_labels(ia_tool.coordsys())
            blc[stokes_idx] = trc[stokes_idx] = plane_index(labels, stokes)
        else:
            plane_index(None, stokes)  # only Stokes I without a Stokes axis
        chunk = ia_tool.getchunk(blc=blc, trc=trc)
    finally:
        ia_tool.close()

    plane = chunk[
        tuple(slice(None) if axis in (x_idx, y_idx) else 0 for axis in range(len(shape)))
    ]
    return rms_in_box(plane, box)


def _edge_bands(shape):
    """Bands along the four edges of an image indexed [x, y], as
    [x1, x2, y1, y2]: the bottom one is the box a new image gets, then the
    top, left and right."""
    nx, ny = shape
    return [
        ("bottom band", default_rms_box(shape)),
        ("top band", [int(0.05 * nx), int(0.95 * nx), int(0.80 * ny), int(0.98 * ny)]),
        ("left band", [int(0.02 * nx), int(0.20 * nx), int(0.05 * ny), int(0.95 * ny)]),
        ("right band", [int(0.80 * nx), int(0.98 * nx), int(0.05 * ny), int(0.95 * ny)]),
    ]


def _measured(data, box):
    x1, x2, y1, y2 = (int(v) for v in box)
    return int(np.isfinite(data[max(x1, 0) : max(x2, 0), max(y1, 0) : max(y2, 0)]).sum())


def noise_box(data, rms_box):
    """The box to measure the noise in, and a note when it is not the one
    asked for: ``rms_box`` when it holds at least MIN_BOX_PIXELS measured
    pixels; else the edge band holding the most (an image turned north up
    or a coronagraph's mask can leave the asked-for box blank); else
    (None, note)."""
    if _measured(data, rms_box) >= MIN_BOX_PIXELS:
        return list(rms_box), ""
    name, band = max(_edge_bands(data.shape), key=lambda item: _measured(data, item[1]))
    if _measured(data, band) >= MIN_BOX_PIXELS:
        return band, f"the set box has too few measured pixels: measured in the {name}"
    return None, "no measured pixels near the edges"


def edge_noise(data):
    """The noise of an image [x, y] that nobody set a box for: the RMS in the
    quietest of the bands along its edges, as a burst may lie in one of them.
    0 without measured pixels there."""
    bands = []
    for _, (x1, x2, y1, y2) in _edge_bands(data.shape):
        # (some of the pixels of a large image say it as well as all)
        step = max(1, int(np.sqrt((x2 - x1) * (y2 - y1) / 2e5)))
        band = data[x1:x2:step, y1:y2:step]
        bands.append(band[np.isfinite(band) & (band != 0)])  # (0 fills what was cut off)
    most = max(band.size for band in bands)
    if most < MIN_BOX_PIXELS:
        return 0.0
    # (nor does one count that is nearly blank, as an image turned north up leaves it)
    return float(min(np.sqrt(np.mean(np.square(band, dtype=float))) for band in bands if band.size > most / 2))


def sun_pixel(csys, shape):
    """Pixel (x, y) of the Sun's centre in an image with coordinate system
    ``csys`` and [x, y] ``shape``, or None if it is not inside the image (or
    cannot be worked out)."""
    try:
        names = [str(name) for name in csys.names()]
        units = list(csys.units())
        world = list(csys.referencevalue()["numeric"])
        if "SOLAR-X" in names:
            world[0] = world[1] = 0.0  # helioprojective: the Sun is the origin
        else:
            import astropy.units as u
            from astropy.coordinates import get_sun

            obs_time = casa_obs_time(csys.epoch())
            if obs_time is None:
                return None
            sun = get_sun(obs_time)
            world[0] = sun.ra.to_value(u.Unit(units[0]))
            world[1] = sun.dec.to_value(u.Unit(units[1]))
        x, y = csys.topixel(world)["numeric"][:2]
    except Exception:
        return None
    if 0 <= x < shape[0] and 0 <= y < shape[1]:
        return float(x), float(y)
    return None


def remove_pixels_away_from_sun(pix, csys, radius_arcmin=55):
    """``pix`` ([x, y]) with every pixel further than ``radius_arcmin`` from
    the Sun's centre blank (NaN); from the image's centre when the Sun is not
    in the image. Blank, not 0: a 0 is a value (0 degrees is a polarization
    angle, and a 0 counts in a mean). An array of floats is changed in place
    and returned; one of whole numbers, which cannot hold a NaN, is returned
    as a copy in floats."""
    # Use astropy's WCS for coordinate conversion
    from astropy.wcs import WCS

    w = WCS(naxis=2)
    # Check if coordinate system uses SOLAR-X (arcsec) vs RA/Dec (radians)
    axis_names = list(csys.names())
    if "SOLAR-X" in axis_names or "SOLAR-Y" in axis_names:
        w.wcs.cdelt = csys.increment()["numeric"][0:2] / 3600.0  # arcsec -> degrees
    else:
        rad_to_deg = 180.0 / np.pi
        w.wcs.cdelt = (
            csys.increment()["numeric"][0:2] * rad_to_deg
        )  # radians -> degrees
    radius_deg = radius_arcmin / 60.0
    delta_deg = abs(w.wcs.cdelt[0])
    pixel_radius = radius_deg / delta_deg

    # Around the Sun; around the image centre when the Sun is not in the image
    centre = sun_pixel(csys, pix.shape)
    cx, cy = centre if centre is not None else (pix.shape[0] / 2, pix.shape[1] / 2)
    x, y = np.ogrid[: pix.shape[0], : pix.shape[1]]
    mask = (x - cx) ** 2 + (y - cy) ** 2 > pixel_radius**2
    if pix.dtype.kind not in "fc":
        pix = pix.astype(float)
    pix[mask] = np.nan
    return pix
