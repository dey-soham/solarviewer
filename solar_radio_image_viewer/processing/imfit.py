"""
Run CASA's ``imfit`` on an image and write the fit results as JSON.

Executed in a separate process (to avoid casatasks/PyQt5 conflicts) by
``FittingMixin.fit_2d_gaussian``:

    python -m solar_radio_image_viewer.processing.imfit \
        IMAGENAME BOX RESULT_FILE DOOFF STOKES

DOOFF is ``True`` or ``False``. The first channel is fitted: the one shown.
The JSON written to RESULT_FILE has the form
``{"success": True, "results": {...}}`` or
``{"success": False, "error": ..., "traceback": ...}``, with the ``"reason"``
in words if the image has no such plane, or CASA is missing.

The place, the peak and their errors are imfit's. What it makes of them holds
for an image in Jy/beam, in RA/Dec, with square pixels, and is worked out here
for every image:

- Size: imfit takes the axes of the ellipse it fitted from the pixels to the
  sky one by one. Unless the pixels are square, those are not its axes there.
- Angles: imfit's go from the north to where the longitude grows, the east in
  RA/Dec but the west in Solar X/Y, where it also takes the beam from the
  source as if the beam were mirrored too. Here they go through the east.
- Flux: imfit's is in K times an area for an image in K, and the sum over the
  pixels, called Jy, for a unit it does not know. Here it is in Jy, or left
  out, with ``"flux_unknown"`` saying why.
"""

import contextlib
import json
import math
import os
import sys
import tempfile

import numpy as np

from .casa_tasks import CasaMissing
from .dependencies import IA
from .fits_io import is_fits
from .image_meta import brightness_unit, casa_info, fits_header, plane_frequency
from .image_parts import write_shown
from .maps import BEAM_AREA, KELVIN, beam_arcsec, is_kelvin, jansky_per_beam, kelvin_by
from .series_measure import _Sky
from .source_fit import deconvolved
from .stokes import StokesUnavailable, casa_stokes_labels, unit_name

_AXES = ("majoraxis", "minoraxis", "positionangle")
_ARCSEC = math.degrees(1) * 3600  # in a radian


def safe_get(d, keys, default=None):
    """Safely extract nested dictionary values."""
    try:
        result = d
        for key in keys:
            if isinstance(result, (list, np.ndarray)):
                result = result[int(key)]
            elif isinstance(result, dict):
                result = result[key]
            else:
                return default
        # Convert numpy types to Python types
        if isinstance(result, np.ndarray):
            result = result.tolist()
            if len(result) == 1:
                result = result[0]
        if hasattr(result, "item"):
            result = result.item()
        return result
    except Exception:
        return default


class _Image:
    """What is read of the image before the fit, apart from its pixels."""

    def __init__(self, imagename):
        info = casa_info(imagename)
        header = fits_header(imagename) if is_fits(imagename) else {}
        self.unit = brightness_unit(imagename)
        self.beam = None  # (major, minor, angle), in arcsec and degrees
        if info.beam and "major" in info.beam:
            self.beam = (*beam_arcsec(info.beam), info.beam["positionangle"]["value"])
        self.frequency = plane_frequency(header, None if header else info.csys_record)
        self.kelvin = kelvin_by(imagename) if is_kelvin(self.unit) else None  # of 1 Jy/beam, if it was converted here
        self.sky = _Sky(info.csys_record, header)
        axes = [name.lower() for name in info.summary["axisnames"]]
        # (none for an image without a Stokes axis)
        self.stokes = casa_stokes_labels(info.coordsys()) if "stokes" in axes else None

    def flux_unknown(self):
        """Why the flux of a source in the image is not known, or ""."""
        if is_kelvin(self.unit):
            return "" if self.frequency else "the image does not say what frequency it is at"
        if jansky_per_beam(self.unit) is not None:
            return "" if self.beam else "the image does not say how large its beam is"
        if self.unit.lower() == "jy/pixel":
            return ""
        return f"the image is in {self.unit}" if self.unit else "the image does not say its unit"

    def flux(self, peak, major, minor, to_sky):
        """The flux in Jy of a Gaussian of this ``peak`` in the image's unit;
        ``to_sky`` takes its pixels to arcsec."""
        if self.kelvin and self.beam:
            return peak / self.kelvin * major * minor / (self.beam[0] * self.beam[1])
        if is_kelvin(self.unit):
            # That of a beam as large as the source, with that peak
            return peak * major * minor * (self.frequency / 1e9) ** 2 / KELVIN
        if self.unit.lower() == "jy/pixel":
            return peak * BEAM_AREA * major * minor / abs(np.linalg.det(to_sky))
        return peak * jansky_per_beam(self.unit) * major * minor / (self.beam[0] * self.beam[1])


@contextlib.contextmanager
def _plane_alone(imagename, stokes):
    """A FITS file, while the block runs, of the first channel of the
    ``stokes`` plane of an image, made from its correlations if it has no such
    plane. Without the image's unit, which imfit may not know (its values stay
    as they are)."""
    from astropy.io import fits

    with tempfile.TemporaryDirectory() as folder:
        made = os.path.join(folder, "plane.fits")
        write_shown(imagename, made, stokes, 0, (0, 1, 0, 1), 0)
        fits.delval(made, "BUNIT")
        yield made


def _fit(imagename, stokes, box, dooff, alone):
    """What imfit returns, for the image itself or its plane ``alone``."""
    from casatasks import imfit

    def errors_known(found):
        # (True for a fit that found nothing)
        return math.isfinite(safe_get(found, ["results", "component0", "peak", "error"], 0.0))

    if not alone:
        # Use box parameter (allows stokes) instead of region (doesn't allow stokes)
        found = imfit(imagename=imagename, box=box, chans="0", stokes=stokes, dooff=dooff)
        if errors_known(found):
            return found
    with _plane_alone(imagename, stokes) as plane:
        found = imfit(imagename=plane, box=box, dooff=dooff)
        if errors_known(found):
            return found
        # imfit takes the noise from what the fit leaves over in the box, and a
        # blank pixel there makes that NaN: it is given that of the others
        left = os.path.join(os.path.dirname(plane), "left")
        imfit(imagename=plane, box=box, dooff=dooff, residual=left)
        ia_tool = IA()
        ia_tool.open(left)
        try:
            values = np.squeeze(ia_tool.getchunk())
        finally:
            ia_tool.close()
        x1, y1, x2, y2 = (int(edge) for edge in box.split(","))
        rms = float(np.sqrt(np.nanmean(values[x1 : x2 + 1, y1 : y2 + 1] ** 2)))
        return imfit(imagename=plane, box=box, dooff=dooff, rms=rms)


def _size_on_sky(size, errors, to_sky):
    """The (major, minor, angle) of the ellipse whose axes in the pixels are
    those of ``size`` when each is taken to the sky by itself, and its errors.
    ``to_sky`` takes pixels to arcsec to the north and to the east."""

    def ellipse(size):
        major, minor, angle = size
        turn = math.radians(angle)
        along = np.linalg.solve(to_sky, (major * math.cos(turn), major * math.sin(turn)))
        across = np.array([-along[1], along[0]])
        across *= minor / np.hypot(*(to_sky @ across))
        axes = to_sky @ np.column_stack([along, across])
        (small, large), vectors = np.linalg.eigh(axes @ axes.T)
        return np.array([math.sqrt(large), math.sqrt(small), math.degrees(math.atan2(vectors[1, 1], vectors[0, 1])) % 180])

    found = ellipse(size)
    off = np.array([ellipse(np.add(size, step)) - found for step in np.diag(errors)])
    off[:, 2] = (off[:, 2] + 90) % 180 - 90  # (179° is 2° from 1°)
    return found, np.hypot.reduce(off)


def _in_arcsec(angle):
    """A CASA quantity that is an ``angle``, in arcsec; None for none."""
    value = safe_get(angle, ["value"])
    if value is None:
        return None
    return float(value) * (_ARCSEC if safe_get(angle, ["unit"]) == "rad" else 1.0)


def _component(comp, image):
    """The numbers of imfit's component ``comp``, found in an _Image."""
    shape = comp["shape"]
    direction = shape["direction"]
    # (the errors' arcsec are on the sky, not in RA)
    found = {
        "ra_rad": safe_get(direction, ["m0", "value"], 0),
        "dec_rad": safe_get(direction, ["m1", "value"], 0),
        "ra_err_arcsec": _in_arcsec(safe_get(direction, ["error", "longitude"])),
        "dec_err_arcsec": _in_arcsec(safe_get(direction, ["error", "latitude"])),
        "peak_flux": safe_get(comp, ["peak", "value"]),
        "peak_err": safe_get(comp, ["peak", "error"]),
        "peak_unit": unit_name(image.unit),
    }
    size = [float(safe_get(shape, [axis, "value"], 0)) for axis in _AXES]
    errors = np.nan_to_num([float(safe_get(shape, [f"{axis}error", "value"], 0)) for axis in _AXES])
    if image.sky.solar:
        size[2] = 180 - size[2]
    to_sky = image.sky.matrix(*comp["pixelcoords"])[::-1]
    size, errors = _size_on_sky(size, errors, to_sky)
    found.update(zip(("major_arcsec", "minor_arcsec", "pa_deg"), size))
    found.update(zip(("major_err", "minor_err", "pa_err"), errors))

    if image.beam:
        without, without_errors = deconvolved(size, errors, image.beam)
        found.update(zip(("deconv_major", "deconv_minor", "deconv_pa"), without))
        found.update(zip(("deconv_major_err", "deconv_minor_err", "deconv_pa_err"), without_errors))

    unknown = image.flux_unknown()
    if unknown:
        found["flux_unknown"] = unknown
    else:
        found["flux"] = image.flux(found["peak_flux"], size[0], size[1], to_sky)
        # Its error is the same part of it as in imfit's four fluxes (I, Q, U
        # and V), where all but one are 0
        fluxes, off = (np.abs(np.ravel(comp["flux"][name])) for name in ("value", "error"))
        if fluxes.max() > 0:
            found["flux_err"] = abs(found["flux"]) * (off / fluxes.max())[fluxes.argmax()]
    return found


def run_imfit(imagename, box_param, result_file, dooff, stokes_param):
    output = {"success": True, "results": {}}
    results = output["results"]
    try:
        image = _Image(imagename)
        alone = bool(image.stokes and stokes_param not in image.stokes) or bool(image.flux_unknown())
        fit_results = _fit(imagename, stokes_param, box_param, dooff, alone)

        # Extract the data we need (convert numpy types to Python types)
        if safe_get(fit_results, ["results", "component0"]):
            results.update(_component(fit_results["results"]["component0"], image))
        # Zero offset - CASA stores value in zerooff.value (ndarray) and error in zeroofferr.value (ndarray)
        for name, key in (("offset", "zerooff"), ("offset_err", "zeroofferr")):
            value = safe_get(fit_results, [key, "value"])
            if value is not None:
                results[name] = np.ravel(value)[0]
        for name, value in list(results.items()):
            if not isinstance(value, str):
                if value is None or not math.isfinite(value):
                    del results[name]  # (not known)
                else:
                    results[name] = float(value)

    except Exception as e:
        import traceback

        output = {"success": False, "error": str(e), "traceback": traceback.format_exc()}
        if isinstance(e, ImportError):  # (its tools may load where its tasks do not)
            e = CasaMissing(e)
        if isinstance(e, (StokesUnavailable, CasaMissing)):
            output["reason"] = str(e)

    with open(result_file, "w") as f:
        json.dump(output, f)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    imagename, box_param, result_file, dooff, stokes_param = argv
    run_imfit(imagename, box_param, result_file, dooff == "True", stokes_param)


if __name__ == "__main__":
    main()
