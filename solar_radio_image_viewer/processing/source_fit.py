"""
Where a source on the Sun is: its centroid, and a Gaussian fitted to it, with
the errors its noise gives.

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

import itertools
import math
from typing import NamedTuple, Optional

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
# A source stands out when its peak is this many times its error, or the noise:
# noise alone hardly ever is
LEAST_PEAK = 5.0
# What stands out can be this many times the area of the Gaussian that was
# fitted: that one may be a bump the noise makes on a wide source, then. Few
# are higher than this many times the noise, in the hundred beams of such a one
MUCH_WIDER = 2.0
HIGHEST_BUMP = 4.0
# The part fitted follows the size found, up to this many times
_ROUNDS = 8
# A centroid is of the pixels round the peak of at least this part of it
HALF = 0.5
# Those of a source larger than this many pixels are taken together, for its error
MOST_CELLS = 256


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
    slope: np.ndarray  # of the ground, along x and y
    # The covariance of (peak, x, y, C_xx, C_xy, C_yy, ground and its slopes
    # along x and y): the errors squared, of one standard deviation
    covariance: np.ndarray

    def at(self, x, y):
        """Its values at the pixels ``x``, ``y``, with the ground."""
        (xx, xy), (_yx, yy) = self.spread
        return _model((self.peak, self.x, self.y, xx, xy, yy, self.ground, *self.slope), x, y)[0]

    def place_errors(self, matrix):
        """The errors of the centre along the axes that ``matrix`` (2x2)
        takes x and y to."""
        return _errors(self.covariance[1:3, 1:3], matrix)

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


class Centroid(NamedTuple):
    """The middle of the pixels of a source that have at least half its peak."""

    x: float
    y: float
    covariance: Optional[np.ndarray]  # of the two; None where the noise is not known

    def place_errors(self, matrix):
        """As those of a Gaussian; None where the noise is not known."""
        return None if self.covariance is None else _errors(self.covariance, matrix)


def _errors(covariance, matrix):
    return tuple(math.sqrt(max(v, 0.0)) for v in np.diag(matrix @ covariance @ matrix.T))


def ellipse_spread(major, minor, angle):
    """The covariance of a Gaussian with these FWHM, its major axis ``angle``
    degrees from the first axis towards the second."""
    turn = math.radians(angle)
    axes = np.array([[math.cos(turn), -math.sin(turn)], [math.sin(turn), math.cos(turn)]])
    return axes @ np.diag([(major / FWHM) ** 2, (minor / FWHM) ** 2]) @ axes.T


def deconvolved(size, errors, beam):
    """The size of a source that ``beam`` smeared to ``size``, and its errors.
    A size is (major, minor, angle): the FWHM, and the direction of the major
    axis in degrees; an axis that is no wider than the beam is 0. The errors
    are CASA's: the most that it changes when ``size`` does by its ``errors``."""

    def take_beam(size):
        spread = ellipse_spread(*size) - ellipse_spread(*beam)
        (minor, major), vectors = np.linalg.eigh(spread)
        angle = math.degrees(math.atan2(vectors[1, 1], vectors[0, 1])) % 180
        return np.array([FWHM * math.sqrt(max(major, 0.0)), FWHM * math.sqrt(max(minor, 0.0)), angle])

    found = take_beam(size)
    off = np.array([
        take_beam(np.add(size, np.multiply(errors, signs))) - found
        for signs in itertools.product((-1, 1), repeat=3)
    ])
    off[:, 2] = (off[:, 2] + 90) % 180 - 90  # (179° is 2° from 1°)
    return tuple(found.tolist()), tuple(np.abs(off).max(axis=0).tolist())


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
        found, wide = None, _patch_spread(flat, known, start)
        if beam is not None:
            try:
                found = _fit_from(beam, block, known, start, beam, noise)
            except NoFit as e:
                why = why or e
        if found is None or np.linalg.det(wide) > MUCH_WIDER**2 * np.linalg.det(found.spread):
            try:
                fit = _fit_from(wide, block, known, start, beam, noise)
                if found is None or _is_bump(found, fit, block, known, noise):
                    found = fit
            except NoFit as e:
                why = why or e
        if found is not None:
            return found
    raise why


def stands_out(values, noise):
    """Whether the brightest of the pixels ``values`` (NaN: blank) is of a
    source, not of noise, whose RMS is ``noise`` (NaN: not known, it is then).
    A ``noise`` measured on the Sun is too much: noise it is only if it is that
    by the scatter of the ``values`` as well."""
    peak = float(np.nanmax(values))
    if not peak < LEAST_PEAK * noise:
        return True
    known = values[np.isfinite(values)]
    scatter = 1.4826 * float(np.median(np.abs(known - np.median(known))))  # (the standard deviation, of noise)
    return peak >= LEAST_PEAK * scatter


def centroid(block, known, at, beam=None, noise=math.nan):
    """The :class:`Centroid` of the source in ``block`` whose brightest pixel
    is ``at``, above zero: that of the pixels round it of at least half its
    value, of those that are ``known`` (a mask), each weighted by what it has
    above that half. ``beam`` and ``noise`` (RMS) are those of fit_gaussian.

    (With all of its value a pixel at the edge counts for much or not at all.
    A source that stays where it is on the Sun then seemed to go up to a
    quarter of a pixel to and fro, as the Sun moved through the pixels.)"""
    level = HALF * float(block[at])
    held = patch(known & (block >= level), at)
    # (only the part it is in is looked at, and one more pixel round it)
    corner, end = (
        [max(0, int(ends.min()) - 1) for ends in np.nonzero(held)], [int(ends.max()) + 2 for ends in np.nonzero(held)]
    )
    part = tuple(slice(*ends) for ends in zip(corner, end))
    block, known, held = block[part].astype(np.float64), known[part], held[part]
    above = block[held] - level
    total = above.sum()
    middle = [float((axis * above).sum() / total) for axis in np.nonzero(held)]
    place = [first + along for first, along in zip(corner, middle)]
    if not math.isfinite(noise) or min(block.shape) < 2:
        return Centroid(*place, None)

    from scipy.ndimage import binary_dilation

    x, y = np.meshgrid(*map(np.arange, block.shape), indexing="ij")
    off = np.stack([x - middle[0], y - middle[1]]) / total
    slopes = off * held
    # (where the peak goes the level goes, under all of them)
    slopes[:, at[0] - corner[0], at[1] - corner[1]] -= HALF * slopes.sum(axis=(1, 2))
    cell = math.ceil(max(block.shape) / MOST_CELLS)
    for axis, size in enumerate(block.shape, 1):
        slopes = np.add.reduceat(slopes, np.arange(0, size, cell), axis=axis)
    # The edge is made of whole pixels. Summed over those, a slope that ends
    # anywhere in one is off by its steepness times ½ B₂, the Bernoulli
    # polynomial of where: 1/720 is the mean of its square
    steep = sum(np.abs(slope) for slope in np.gradient(np.where(known, block, np.nan)))
    with np.errstate(invalid="ignore"):
        edge = binary_dilation(held) & (np.abs(block - level) < steep / 2)
    off_edge = (off * steep)[:, edge]
    covariance = noise**2 * _alike(slopes, beam, cell) + off_edge @ off_edge.T / 720
    return Centroid(*place, covariance)


def goes_beyond(plane, corner, inside, at, sign=1):
    """Whether a source goes on beyond the region it was looked for in: next
    to the pixels there of at least half its peak are others, outside.
    ``inside`` is a mask of the region's pixels, from ``corner`` on in the image
    ``plane``, and ``at`` the brightest of them in it; ``sign`` is -1 for a
    negative source."""
    from scipy.ndimage import binary_dilation

    first = np.maximum(np.array(corner) - 1, 0)  # (with one more pixel round it)
    begin, (wide, high) = np.array(corner) - first, inside.shape
    around = sign * plane[first[0] : corner[0] + wide + 1, first[1] : corner[1] + high + 1]
    held = np.zeros(around.shape, bool)
    held[begin[0] : begin[0] + wide, begin[1] : begin[1] + high] = inside
    at = tuple(begin + at)
    with np.errstate(invalid="ignore"):
        bright = around >= HALF * around[at]
    return bool((binary_dilation(patch(bright & held, at)) & bright & ~held).any())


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


def _is_bump(fit, wide, block, known, noise):
    """Whether the Gaussian ``fit`` is only noise on the source ``wide``: that
    is all in the block, and leaves no more than noise over where ``fit`` is.
    (A burst on the disk is more, and so is what makes a disk uneven. In a
    small region round a burst the flank of the disk can pass for a wide
    source with a bump: its middle or its sides are outside then.)"""
    reach = FWHM / 2 * np.sqrt(np.diag(wide.spread))
    if any(centre < r or centre > n - 1 - r for centre, r, n in zip((wide.x, wide.y), reach, block.shape)):
        return False
    x, y, values = _pixels(block, known, _part((fit.x, fit.y), fit.spread, block.shape))
    return np.abs(values - wide.at(x, y)).max() < HIGHEST_BUMP * noise


def _patch_spread(block, known, at):
    """A first guess of the source's covariance, from the pixels round ``at``
    above half the peak: evenly filled, an ellipse of the source's FWHM has a
    covariance of 1/16 of the FWHM squared."""
    half = (float(block[at]) + np.percentile(block[known], 10)) / 2
    x, y = np.nonzero(patch(known & (block >= min(half, block[at])), at))
    # (and a pixel is an even patch of its own: 1/12)
    return (np.cov(x, y, bias=True) + np.identity(2) / 12) * 16 / FWHM**2


def _part(middle, spread, size):
    """The part of a block of ``size`` that is fitted round a source, thinned
    when it is large: a slice along each axis."""
    sides = [max(REACH * FWHM * math.sqrt(v), 3.0) for v in np.diag(spread)]
    ends = [
        (max(math.ceil(centre - side), 0), min(math.floor(centre + side) + 1, end))
        for centre, side, end in zip(middle, sides, size)
    ]
    step = max(1, *(math.ceil((end - first) / MOST_PIXELS) for first, end in ends))
    return tuple(slice(first, end, step) for first, end in ends)


def _pixels(block, known, part):
    """The pixels x and y in a _part of ``block`` that are ``known``, and
    their values."""
    used = known[part]
    x, y = (axis[used].astype(float) for axis in np.mgrid[part])
    return x, y, block[part][used].astype(np.float64)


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
        part = _part(middle, spread, block.shape)
        if part == seen:
            break
        seen = part
        x, y, values = _pixels(block, known, part)
        if len(values) < 16:
            raise NoFit("too few pixels")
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
    # Of a source beyond the edge its flank alone is there: what the fit makes
    # of the rest is off by many times its error (a third in the peak of a
    # burst whose middle was 5 pixels out)
    if any(not -0.5 <= centre <= end - 0.5 for centre, end in zip(middle, block.shape)):
        raise NoFit("the source's middle is outside the region")

    left, slopes = _model(parameters, x, y)
    covariance = _covariance(slopes, known[part], part[0].step, beam, float(np.sum((left - values) ** 2)), noise)
    if covariance is None or peak < LEAST_PEAK * math.sqrt(covariance[0, 0]):
        raise NoFit("the source does not stand out")
    return Gaussian(peak, x0, y0, spread, ground, parameters[7:], covariance)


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
    images = np.zeros((len(slopes), *used.shape))
    images[:, used] = slopes
    alike = _alike(images, beam, step)
    # What the fit takes up of the noise is not left over
    free = max(slopes.shape[1] - float(np.trace(inverse @ alike)), slopes.shape[1] / 2)
    variance = max(left / free, noise**2 if math.isfinite(noise) else 0.0)
    covariance = variance * (inverse @ alike @ inverse)
    return covariance if np.isfinite(covariance).all() else None


def _alike(images, beam, step=1):
    """The sum over all pairs of pixels of image · likeness · image, for each
    two of ``images`` [which, x, y], of every ``step``th pixel: how alike the
    noise of the two is over the ``beam`` (None: each has its own)."""
    flat = images.reshape(len(images), -1)
    if beam is None:
        return flat @ flat.T
    from scipy.fft import fft2, next_fast_len

    # (by Fourier transform, with room for the likeness to end)
    size = [next_fast_len(2 * n) for n in images.shape[1:]]
    dx, dy = np.meshgrid(*(np.fft.fftfreq(n, 1 / n) * step for n in size), indexing="ij")
    (xx, xy), (_yx, yy) = np.linalg.inv(beam)
    likeness = fft2(np.exp(-(xx * dx * dx + 2 * xy * dx * dy + yy * dy * dy) / 4)).real
    waves = fft2(images, s=size).reshape(len(images), -1)
    return ((waves.conj() * likeness.ravel()) @ waves.T).real / likeness.size
