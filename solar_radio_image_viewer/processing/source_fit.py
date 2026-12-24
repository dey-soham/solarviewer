"""
A Gaussian fitted to a source on the Sun, with the errors its noise gives.

A source mostly sits on the disk, brighter on one side of it than on the
other. On a flat ground a fit then takes in the disk and ends beside the
source, so the ground may slope here, and only the pixels near the source are
fitted: as near as the beam is wide at first, then as the source turns out to
be.

In an image an interferometer made, neighbouring pixels have much the same
noise: it is as wide as the beam. Errors worked out as if each pixel had its
own are too small, by about the square root of the pixels in a beam. Here they
follow from how alike the noise of two pixels is: for white noise smoothed with
a beam of covariance B that is exp(-d B⁻¹ d / 4) at the distance d (Condon
1997, PASP 109, 166).

Arrays are indexed [x, y], and everything is in pixels.
"""

import math
from typing import NamedTuple

import numpy as np

# FWHM of a Gaussian in units of its standard deviation
FWHM = 2 * math.sqrt(2 * math.log(2))
# How far from the source pixels are fitted, in FWHM. Further out the Sun is
# rarely an even slope any more (a burst at the limb came out twice as large
# with 1.0); nearer, a source is hardly told from the ground
REACH = 0.75
# Those pixels are thinned to at most this many along each axis: a wide
# source has no details to miss
MOST_PIXELS = 96
# A source stands out when its peak is this many times its error: noise alone
# hardly ever is
LEAST_PEAK = 5.0
# The part fitted follows the size found, up to this many times
_ROUNDS = 8


class NoFit(Exception):
    """Why no Gaussian was fitted."""


class Gaussian(NamedTuple):
    """``peak`` · exp(-½ d C⁻¹ d) at the distance d from (``x``, ``y``), on a
    ground that is ``ground`` there and may slope."""

    peak: float
    x: float
    y: float
    spread: np.ndarray  # C: [[xx, xy], [xy, yy]]
    ground: float
    # The covariance of (peak, x, y, C_xx, C_xy, C_yy, ground and its slopes
    # along x and y): the errors squared, of one standard deviation
    covariance: np.ndarray

    def place_errors(self, matrix):
        """The errors of the centre along the axes that ``matrix`` (2x2)
        takes x and y to."""
        covariance = matrix @ self.covariance[1:3, 1:3] @ matrix.T
        return tuple(math.sqrt(max(v, 0.0)) for v in np.diag(covariance))

    def axes(self, matrix):
        """(major, minor, angle) and their errors, along the axes that
        ``matrix`` (2x2) takes x and y to: the FWHM, and the direction of the
        major axis from the first of those towards the second, in degrees from
        0 to 180, whose error is 90 when it cannot be told."""
        (a, b), (c, d) = matrix
        # What the matrix does to (C_xx, C_xy, C_yy)
        turn = np.array([[a * a, 2 * a * b, b * b], [a * c, a * d + b * c, b * d], [c * c, 2 * c * d, d * d]])
        errors = turn @ self.covariance[3:6, 3:6] @ turn.T
        (minor, major), vectors = np.linalg.eigh(matrix @ self.spread @ matrix.T)
        (p, q), (r, s) = vectors[:, 1], vectors[:, 0]  # along the major and the minor axis

        def error(slope):
            return math.sqrt(max(slope @ errors @ slope, 0.0))

        turned = error(np.array([p * r, p * s + q * r, q * s]))
        apart = major - minor
        return (
            (FWHM * math.sqrt(major), FWHM * math.sqrt(minor), math.degrees(math.atan2(q, p)) % 180),
            (
                FWHM / (2 * math.sqrt(major)) * error(np.array([p * p, 2 * p * q, q * q])),
                FWHM / (2 * math.sqrt(minor)) * error(np.array([r * r, 2 * r * s, s * s])),
                min(math.degrees(turned / apart), 90.0) if apart > 0 else 90.0,
            ),
        )


def ellipse_spread(major, minor, angle):
    """The covariance of a Gaussian with these FWHM, its major axis ``angle``
    degrees from the first axis towards the second."""
    turn = math.radians(angle)
    axes = np.array([[math.cos(turn), -math.sin(turn)], [math.sin(turn), math.cos(turn)]])
    return axes @ np.diag([(major / FWHM) ** 2, (minor / FWHM) ** 2]) @ axes.T


def fit_gaussian(block, known, at, beam=None, noise=0.0):
    """The :class:`Gaussian` of the source in ``block`` whose brightest pixel
    is ``at``, from the pixels that are ``known`` (a mask). If none fits there
    (``at`` can be the flank of the disk, brighter than the source on it), of
    the one that stands out most from an even slope.

    ``beam`` is the covariance of the beam in pixels (ellipse_spread), None for
    noise that differs from pixel to pixel. ``noise`` is the RMS of the noise
    where there is no source: the errors are worked out from it, or from what
    the fit leaves over when that is more.

    Raises NoFit when there is no source to fit, or no Gaussian fits it.
    """
    why = None
    for flat, start in _starts(block, known, at):
        for spread in (beam, _patch_spread(flat, known, start)):
            if spread is not None:
                try:
                    return _fit_from(spread, block, known, start, beam, noise)
                except NoFit as e:
                    why = why or e
    raise why


def patch(mask, at):
    """Which pixels of ``mask`` hang together with the one at ``at``."""
    from scipy.ndimage import label

    patches, _count = label(mask)
    return patches == patches[at]


def _starts(block, known, at):
    """Where to look for the source: ``block`` and ``at``, then the block less
    the even slope under it and the pixel that is brightest there."""
    yield block, at
    x, y = np.nonzero(known)
    values = block[known].astype(np.float64)
    even = np.stack([np.ones(len(x)), x - x.mean(), y - y.mean()], axis=1)
    some = slice(None, None, 1 + len(x) // 20_000)  # (enough for a slope)
    used, slope = np.ones(len(values[some]), dtype=bool), None
    for _round in range(3):  # (what stands out does not count for the slope)
        slope = np.linalg.lstsq(even[some][used], values[some][used], rcond=None)[0]
        above = values[some] - even[some] @ slope
        used = above <= max(np.median(above) + above[used].std(), above.min())
    flat = np.full(block.shape, np.nan)
    flat[known] = values - even @ slope
    yield flat, np.unravel_index(np.nanargmax(flat), flat.shape)


def _patch_spread(block, known, at):
    """A first guess of the source's covariance, from the pixels round ``at``
    above half the peak: evenly filled, an ellipse of the source's FWHM has a
    covariance of 1/16 of the FWHM squared."""
    half = (float(block[at]) + np.percentile(block[known], 10)) / 2
    x, y = np.nonzero(patch(known & (block >= min(half, block[at])), at))
    # (and a pixel is an even patch of its own: 1/12)
    return (np.cov(x, y, bias=True) + np.identity(2) / 12) * 16 / FWHM**2


def _model(parameters, x, y):
    """What is fitted, at the pixels ``x``, ``y``, and its slopes with each of
    the ``parameters`` (those of Gaussian.covariance)."""
    peak, x0, y0, xx, xy, yy, ground, up_x, up_y = parameters
    det = xx * yy - xy * xy
    dx, dy = x - x0, y - y0
    u, v = (yy * dx - xy * dy) / det, (xx * dy - xy * dx) / det  # C⁻¹ d
    shape = np.exp(-0.5 * np.minimum(dx * u + dy * v, 1400.0))
    source = peak * shape
    along_u, along_v = source * u, source * v
    slopes = np.array([
        shape, along_u - up_x, along_v - up_y,
        0.5 * along_u * u, along_u * v, 0.5 * along_v * v,
        np.ones_like(source), dx, dy,
    ])
    return source + ground + up_x * dx + up_y * dy, slopes


def _is_ellipse(parameters):
    _peak, _x, _y, xx, xy, yy = parameters[:6]
    return xx > 0 and xx * yy > xy * xy


@np.errstate(all="ignore")  # (a step far off can overflow: what comes of it is looked at)
def _fit_from(spread, block, known, at, beam, noise):
    """fit_gaussian with the first guess ``spread`` of the covariance."""
    from scipy.optimize import leastsq

    parameters = seen = None
    middle = at
    for _round in range(_ROUNDS):
        # The part of the block round the source, thinned
        sides = [max(REACH * FWHM * math.sqrt(v), 3.0) for v in np.diag(spread)]
        ends = [
            (max(math.ceil(centre - side), 0), min(math.floor(centre + side) + 1, size))
            for centre, side, size in zip(middle, sides, block.shape)
        ]
        step = max(1, *(math.ceil((end - first) / MOST_PIXELS) for first, end in ends))
        if (ends, step) == seen:
            break
        seen = ends, step
        window = tuple(slice(first, end, step) for first, end in ends)
        used = known[window]
        if np.count_nonzero(used) < 16:
            raise NoFit("too few pixels")
        x, y = (axis[used].astype(float) for axis in np.mgrid[window])
        values = block[window][used].astype(np.float64)
        if parameters is None:
            ground = float(np.percentile(values, 10))
            peak = float(block[at]) - ground
            parameters = [peak, *at, spread[0, 0], spread[0, 1], spread[1, 1], ground, 0.0, 0.0]
        beyond = np.full(len(values), 1e3 * (np.abs(values).max() + 1e-30))  # (a step too far is taken back)

        parameters, _cov, _info, _message, code = leastsq(
            lambda p: _model(p, x, y)[0] - values if _is_ellipse(p) else beyond,
            parameters,
            Dfun=lambda p: _model(p, x, y)[1],
            col_deriv=True,
            full_output=True,
            ftol=1e-9,
            xtol=1e-9,
            maxfev=100,
        )
        if code not in (1, 2, 3, 4) or not np.isfinite(parameters).all():
            raise NoFit("the fit did not settle")
        peak, x0, y0, xx, xy, yy, ground = (float(v) for v in parameters[:7])
        if peak <= 0 or not _is_ellipse(parameters):
            raise NoFit("nothing stands out")
        middle, spread = (x0, y0), np.array([[xx, xy], [xy, yy]])
        off = np.array(at) - middle
        if off @ np.linalg.solve(spread, off) > (FWHM / 2) ** 2:
            raise NoFit("the brightest pixel is not in it")
        minor, major = np.sqrt(np.linalg.eigvalsh(spread)) * FWHM
        if major > max(block.shape):
            raise NoFit("the source is wider than the region")
        if minor < 1:
            raise NoFit("the source is narrower than a pixel")

    left, slopes = _model(parameters, x, y)
    covariance = _covariance(slopes, used, step, beam, float(np.sum((left - values) ** 2)), noise)
    if covariance is None or peak < LEAST_PEAK * math.sqrt(covariance[0, 0]):
        raise NoFit("the source does not stand out")
    return Gaussian(peak, x0, y0, spread, ground, covariance)


def _covariance(slopes, used, step, beam, left, noise):
    """The covariance of the parameters whose ``slopes`` [parameter, pixel]
    were fitted to the pixels ``used`` (a mask), every ``step``th: the least
    squares give each pixel the same weight, while the noise is alike over
    the ``beam``. ``left`` is the sum of the squares of what is left over.
    None when they cannot be told apart."""
    try:
        inverse = np.linalg.inv(slopes @ slopes.T)
    except np.linalg.LinAlgError:
        return None
    alike = slopes @ slopes.T
    if beam is not None:
        from scipy.fft import fft2, next_fast_len

        # The sum over all pairs of pixels of slope · likeness · slope, by
        # Fourier transform (with room for the likeness to end)
        size = [next_fast_len(2 * n) for n in used.shape]
        dx, dy = np.meshgrid(*(np.fft.fftfreq(n, 1 / n) * step for n in size), indexing="ij")
        (xx, xy), (_yx, yy) = np.linalg.inv(beam)
        likeness = fft2(np.exp(-(xx * dx * dx + 2 * xy * dx * dy + yy * dy * dy) / 4)).real
        images = np.zeros((len(slopes), *used.shape))
        images[:, used] = slopes
        waves = fft2(images, s=size).reshape(len(slopes), -1)
        alike = ((waves.conj() * likeness.ravel()) @ waves.T).real / likeness.size
    # What the fit takes up of the noise is not left over
    free = max(slopes.shape[1] - float(np.trace(inverse @ alike)), slopes.shape[1] / 2)
    variance = max(left / free, noise**2 if math.isfinite(noise) else 0.0)
    covariance = variance * (inverse @ alike @ inverse)
    return covariance if np.isfinite(covariance).all() else None
