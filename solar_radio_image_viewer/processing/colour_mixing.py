"""
Several images mixed into one picture, in which the colour says which of them
is the strongest and the brightness how strong it is.

Each image has a colour C and at every pixel a strength, 0 where it is blank or
has nothing to show and 1 at its brightest::

    a = clip((value - low) / (high - low), 0, 1) ** gamma

Their light is added (as light adds: linear, not as sRGB writes it), the
stronger ones counting for much more::

    S = sum(a ** 3.5 * C)    K = sRGB(S / its largest channel)    m = max(a)

On black a pixel is K * m. Over a grey picture it is glass and light: the
picture keeps its light and shade and takes the hue of K as strongly as m, and
where it is dark over a stretch of sky the colours shine themselves::

    seen  = (the picture's lightness L in Oklab, the hue of K by m)
    g     = 0.25 + 0.75 * (1 - clip(blur(L) / 0.5, 0, 1))
    pixel = 1 - (1 - seen) * (1 - K * m * g)

A picture is worked out with tables, some rows at a time on several threads:
within one level of 255 of these formulas.

Arrays are [row, column], rows from the bottom up. No Qt here.
"""

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from typing import NamedTuple

import numpy as np

# The colours of images in their order, by how many there are: the lowest
# frequency, the longest wavelength or the first time is red. (Told apart by
# colour-blind readers too, as far as so many can be, and in this order in grey.)
PALETTE = {
    1: ("#ff9c30",),
    2: ("#ff9c30", "#38d5ff"),
    3: ("#ee3536", "#abff86", "#0e84fe"),
    4: ("#ee5d48", "#fbcc01", "#00f7fe", "#6094f1"),
    5: ("#ee4443", "#efa703", "#b3ffa9", "#1ccdf0", "#4f7cf8"),
    6: ("#f1373e", "#f79b59", "#f0e649", "#63ffe8", "#0cc0ef", "#4b7aff"),
    7: ("#f4353d", "#f68d5b", "#f7c513", "#bafea4", "#18eef4", "#3eb7f9", "#4d7cff"),
    8: ("#f52034", "#f18161", "#eeba4f", "#fcee04", "#9dffb8", "#2ee3f0", "#0cb1f6", "#4c7bff"),
}
# Where a polarized source is not, where V is above 0 and where it is below
UNPOLARIZED, PLUS, MINUS = "#f2f2f5", "#ff4a36", "#3a8bff"

POWER = 3.5  # how much the stronger images win the colour
GLOW = 0.25  # what a colour shines of its own light where the picture under it has something to show
KNEE = 0.5  # the lightness of the picture, over a stretch of sky, from which it does no more than that
STRETCH = 0.02  # that stretch: of the height of the picture
FAINTEST = 1 / 400  # what is fainter leaves the picture under it as it is

_STEPS = 65_536  # of the table of an image
_ROWS = 64  # worked out at a time
_THREADS = min(8, os.cpu_count() or 1)
_REST = 180  # seconds with nothing to do after which they end
_pool = None
_used = 0.0  # when they were last given something
_lock = threading.Lock()


# ------------------------------------------------------------------- colours


def _from_srgb(value):
    return np.where(value <= 0.04045, value / 12.92, ((np.maximum(value, 0.04045) + 0.055) / 1.055) ** 2.4)


def _to_srgb(light):
    return np.where(light <= 0.0031308, 12.92 * light, 1.055 * np.maximum(light, 0.0031308) ** (1 / 2.4) - 0.055)


# From linear light to the cone responses and from their cube roots to Oklab
# (Ottosson 2020)
_CONES = np.array([
    [0.4122214708, 0.5363325363, 0.0514459929],
    [0.2119034982, 0.6806995451, 0.1073969566],
    [0.0883024619, 0.2817188376, 0.6299787005],
])
_OKLAB = np.array([
    [0.2104542553, 0.7936177850, -0.0040720468],
    [1.9779984951, -2.4285922050, 0.4505937099],
    [0.0259040371, 0.7827717662, -0.8086757660],
])
_LIGHT, _ROOTS = np.linalg.inv(_CONES), np.linalg.inv(_OKLAB)
_LUMINANCE = 0.2126, 0.7152, 0.0722


def linear(colour):
    """The three channels of ``colour`` ("#rrggbb") in linear light, 0 to 1."""
    return _from_srgb(np.array([int(colour[i : i + 2], 16) for i in (1, 3, 5)]) / 255)


def contrast(one, other):
    """How well one colour is seen on the other (their channels, 0 to 1):
    from 1, not at all, to 21, black on white. A line wants 3, words 4.5."""
    dark, light = sorted(float(_from_srgb(np.asarray(colour)) @ _LUMINANCE) + 0.05 for colour in (one, other))
    return light / dark


def at_its_brightest(colour):
    """The ``colour`` ("#rrggbb") as a picture on black has it where its image
    is the brightest: a dark one that was chosen shines as bright as others."""
    light = linear(colour)
    return "#" + "".join(f"{round(255 * float(v)):02x}" for v in _to_srgb(light / max(light.max(), 1e-12)))


def _oklab(light):
    return np.cbrt(light @ _CONES.T) @ _OKLAB.T


def _from_oklab(lab):
    return np.clip((lab @ _ROOTS.T) ** 3 @ _LIGHT.T, 0, 1)


def palette(count):
    """The colours ("#rrggbb") of ``count`` images in their order: up to eight
    that were chosen, more of them evenly along the way through those eight."""
    if count in PALETTE:
        return list(PALETTE[count])
    stops = np.stack([_oklab(linear(colour)) for colour in PALETTE[8]])
    along = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(stops, axis=0), axis=1))])
    lab = np.column_stack([np.interp(np.linspace(0, along[-1], count), along, axis) for axis in stops.T])
    return ["#" + "".join(f"{round(255 * float(v)):02x}" for v in rgb) for rgb in _to_srgb(_from_oklab(lab))]


def seen_best_on(colormap):
    """Of the colours of two images the one ("#rrggbb") for the lines of a single image over
    a picture in ``colormap`` (part of it, 0 to 1 -> red, green, blue): orange, which that
    image has where the picture is grey, or the other where that is as gold as AIA 171 Å."""
    ground = [_oklab(_from_srgb(np.array(colormap(part)[:3]))) for part in (0.45, 0.6, 0.75, 0.9)]

    def nearest(colour):
        return min(float(np.linalg.norm(_oklab(linear(colour)) - one)) for one in ground)

    return max(PALETTE[2], key=nearest)


# The curves of sRGB and the cube root as tables of light from 0 to 1
_TO_SRGB = _to_srgb(np.linspace(0, 1, 4096)).astype(np.float32)
_LIGHTNESS = np.cbrt(_from_srgb(np.linspace(0, 1, 4096))).astype(np.float32)  # (in Oklab, of a grey in sRGB)
_CUBE_ROOT = np.cbrt(np.linspace(0, 1, 65_536)).astype(np.float32)


def _look_up(table, x):
    """``table`` at ``x`` (0 to 1; what is beyond counts as that)."""
    at = x * (len(table) - 1)
    at += 0.5
    np.clip(at, 0, len(table) - 1, out=at)
    return np.take(table, at.astype(np.int32), mode="clip")


def smooth(t):
    """0 up to t = 0, 1 from t = 1 on, and a soft step between."""
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


# ---------------------------------------------------------- what an image gives


@lru_cache(maxsize=16)
def _ramp(gamma):
    """(the strengths from 0 to 1, how much each counts for the colour)"""
    strength = np.linspace(0, 1, _STEPS - 1) ** gamma
    return strength.astype(np.float32), (strength**POWER).astype(np.float32)


class Table:
    """The light and the strength an image gives by its values: from ``low``,
    where it starts, to ``high``, its brightest, in the ``colour`` "#rrggbb".
    With ``fade`` (from, to) it also fades out softly between those two values
    (a square root would end in a hard edge there)."""

    def __init__(self, low, high, colour, gamma=1.0, fade=None):
        low, high = float(low), float(high)
        strength, share = _ramp(float(gamma))
        if fade is not None:
            left = smooth((np.linspace(low, high, _STEPS - 1) - fade[0]) / (fade[1] - fade[0]))
            strength, share = strength * left, share * left**POWER
        self.light = linear(colour)
        self.rows = np.zeros((_STEPS, 4), np.float32)  # (the first is that of a blank pixel)
        for channel, light in enumerate(self.light):
            self.rows[1:, channel] = share * np.float32(light)
        self.rows[1:, 3] = strength
        self._scale = (_STEPS - 2) / (high - low)
        self._offset = 1.5 - low * self._scale

    def index(self, values):
        """The row of each of the ``values``."""
        with np.errstate(over="ignore", invalid="ignore"):  # (of a range without a width)
            at = values * self._scale
            at += self._offset
        np.clip(at, 1, _STEPS - 1, out=at)
        np.fmax(at, 0, out=at)  # (a NaN is none)
        return at.astype(np.intp)


class Strongest:
    """Images of which the strongest gives the colour: of several frequencies,
    or channels. ``tables`` has the :class:`Table` of each. With ``grey`` it is
    grey where all are as strong: what their colours lack for that, as where one
    of three is not there, is added as far as the faintest of them goes."""

    def __init__(self, tables, grey=False):
        self.tables, self._lack = tables, None
        light = sum(table.light for table in tables)
        if grey and light.min() < 0.97 * light.max():  # (those of three add up to it)
            self._lack = (light.max() - light).astype(np.float32)

    def __call__(self, values):
        """(the light in red, green and blue, the largest of them 1; the
        strength) from the ``values`` of the images."""
        light = np.zeros((*values[0].shape, 4), np.float32)
        strongest = np.zeros(values[0].shape, np.float32)
        faintest = None if self._lack is None else np.ones_like(strongest)
        one = np.empty_like(light)
        for table, value in zip(self.tables, values):
            np.take(table.rows, table.index(value), axis=0, out=one, mode="clip")
            np.maximum(strongest, one[..., 3], out=strongest)
            if faintest is not None:
                np.minimum(faintest, one[..., 3], out=faintest)
            light += one
        light = [np.ascontiguousarray(light[..., channel]) for channel in range(3)]
        if faintest is not None:
            faintest **= POWER
            for channel, lack in zip(light, self._lack):
                channel += lack * faintest
        largest = np.maximum(np.maximum(light[0], light[1]), light[2])
        np.maximum(largest, 1e-12, out=largest)
        for channel in light:
            channel /= largest
        return light, strongest


class Changed(Strongest):
    """One source at several times: as the strongest gives it, but grey where
    the images differ by no more than their noise ``sigma`` makes them, fully
    coloured from twice that."""

    def __init__(self, tables, sigma):
        super().__init__(tables, grey=True)
        self.sigma = float(sigma)

    def __call__(self, values):
        light, strongest = super().__call__(values)
        values = [np.nan_to_num(value) for value in values]
        spread = np.maximum.reduce(values) - np.minimum.reduce(values)
        change = smooth((spread / self.sigma - 3) / 3) if self.sigma > 0 else (spread > 0).astype(np.float32)
        for channel in light:
            channel -= 1
            channel *= change
            channel += 1
        return light, strongest


class Signed:
    """Stokes I and V of one image: the light is that of I, the colour the
    part of it that is V and its sign, full at ``full`` (0.2 is 20%), and none
    where V does not stand out of its noise. ``table`` is that of I;
    ``noise`` that of I and of V."""

    def __init__(self, table, noise, full):
        self.table, self.full = table, float(full)
        self.noise = tuple(float(sigma) for sigma in noise)
        none, plus, minus = (_oklab(linear(colour)) for colour in (UNPOLARIZED, PLUS, MINUS))
        t = np.linspace(-1, 1, 2049)[:, None]
        self._light = _from_oklab(none + np.where(t >= 0, plus - none, minus - none) * abs(t)).astype(np.float32)

    def __call__(self, values):
        i, v = (np.nan_to_num(value) for value in values)
        part = np.where(i > 5 * self.noise[0], v / np.maximum(i, 1e-30), 0)
        colour = np.clip(part / self.full, -1, 1)
        if self.noise[1] > 0:
            colour *= smooth((np.abs(v) / self.noise[1] - 2) / 3)
        light = np.take(self._light, (colour * 1024 + 1024.5).astype(np.int32), axis=0, mode="clip")
        strength = np.take(self.table.rows[:, 3], self.table.index(values[0]), mode="clip")
        return [light[..., channel] for channel in range(3)], strength


# ------------------------------------------------------------------ the picture


class Below(NamedTuple):
    """A grey picture that colours lie over: see :func:`below`."""

    grey: np.ndarray  # 0 to 1, as sRGB has it
    lightness: np.ndarray  # of Oklab
    average: np.ndarray  # that over a stretch of sky


def below(grey):
    """The :class:`Below` of the picture ``grey`` (0 to 1): what of it does not
    change with the colours over it."""
    from PIL import Image
    from scipy.ndimage import gaussian_filter

    lightness = _look_up(_LIGHTNESS, grey)
    height, width = grey.shape
    # (averaged on a copy an eighth the size: it has no detail)
    small = Image.fromarray(lightness).resize((max(1, width // 8), max(1, height // 8)), Image.Resampling.BOX)
    average = gaussian_filter(np.asarray(small), STRETCH * height / 8, truncate=2.0)
    average = Image.fromarray(average).resize((width, height), Image.Resampling.BILINEAR)
    return Below(grey, lightness, np.asarray(average))


def mix(values, colours, under=None, threads=True):
    """The picture of several images: uint8 [row, column, RGBA], opaque.

    ``values`` are those of each image on it (float32 [row, column], NaN where
    it is blank), ``colours`` what makes light of them: a :class:`Strongest`,
    :class:`Changed` or :class:`Signed`. ``under`` is the :class:`Below` of a
    picture they lie over, None for black. ``threads``: whether to use several
    (in a worker process, one of many, it should not)."""
    height, width = values[0].shape
    picture = np.empty((height, width, 4), np.uint8)
    picture[..., 3] = 255

    def work_out(low):
        rows = slice(low, low + _ROWS)
        light, strength = colours([value[rows] for value in values])
        if under is None:
            _on_black(picture[rows], light, strength)
        else:
            _over(picture[rows], light, strength, *(part[rows] for part in under))

    side_by_side(work_out, range(0, height, _ROWS), threads)
    return picture


def side_by_side(function, items, threads=True):
    """[function(item) for each of the ``items``], on several threads. Not to
    be called from one of them."""
    global _pool, _used
    if not threads or len(items) < 2:
        return [function(item) for item in items]
    with _lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(_THREADS, thread_name_prefix="composite")
            _look_later(_REST)
        _used = time.monotonic()
        results = _pool.map(function, items)  # (all of them are handed in now)
    return list(results)


def _look_later(seconds):
    clock = threading.Timer(seconds, _end_if_resting)
    clock.daemon = True
    clock.start()


def _end_if_resting():
    """End the threads if they had nothing to do for long enough: the next
    picture starts new ones."""
    global _pool
    with _lock:
        left = _used + _REST - time.monotonic()
        if left > 0:
            _look_later(left)
            return
        pool, _pool = _pool, None
    pool.shutdown(wait=False)  # (what they were given they still do)


def _on_black(picture, light, strength):
    scale = strength * 255
    for channel, linear_light in enumerate(light):
        shown = _look_up(_TO_SRGB, linear_light)
        shown *= scale
        shown += 0.5
        picture[..., channel] = shown


def _over(picture, light, strength, grey, lightness, average):
    shown = grey * 255
    shown += 0.5
    for channel in range(3):
        picture[..., channel] = shown
    reached = np.flatnonzero((strength > FAINTEST).any(axis=0))
    if not reached.size:
        return
    # (of the columns the colours reach only)
    columns = slice(reached[0], reached[-1] + 1)
    strength, lightness, average = strength[:, columns], lightness[:, columns], average[:, columns]
    light = [channel[:, columns] for channel in light]
    seen = _glass(light, strength, lightness)
    glow = average * (-1 / KNEE)
    glow += 1
    np.clip(glow, 0, 1, out=glow)
    glow *= 1 - GLOW
    glow += GLOW
    glow *= strength
    on = strength > FAINTEST
    for channel in range(3):
        dark = 1 - _look_up(_TO_SRGB, seen[channel])
        shine = _look_up(_TO_SRGB, light[channel])
        shine *= glow
        dark *= 1 - shine
        dark *= -255
        dark += 255.5
        np.copyto(picture[:, columns, channel], dark.astype(np.uint8), where=on)


def _glass(light, strength, lightness):
    """The linear light of a grey of this ``lightness`` that has taken the hue
    of ``light`` as strongly as ``strength`` says."""
    roots = _times(_CONES, light)
    k, a, b = _times(_OKLAB, [_look_up(_CUBE_ROOT, root) for root in roots])
    # (a grey much lighter or darker than the colour can take less of its hue)
    share = np.where(
        lightness > k, (1 - lightness) / np.maximum(1 - k, 1e-6), lightness / np.maximum(k, 1e-6)
    )
    np.clip(share, 0, 1, out=share)
    share *= strength
    a *= share
    b *= share
    roots = _times(_ROOTS, [lightness, a, b])
    for root in roots:
        root *= root * root
    light = _times(_LIGHT, roots)
    luminance = _times([_LUMINANCE], light)[0]
    np.clip(luminance, 0, 1, out=luminance)
    most = np.maximum(np.maximum(light[0], light[1]), light[2])
    least = np.minimum(np.minimum(light[0], light[1]), light[2])
    beyond = (most > 1) | (least < 0)
    if beyond.any():
        # Colours no screen can show, brought in towards the grey of their luminance
        y, most, least = luminance[beyond], most[beyond], least[beyond]
        k = np.minimum(
            np.where(most > 1, (1 - y) / np.maximum(most - y, 1e-6), 1),
            np.where(least < 0, y / np.maximum(y - least, 1e-6), 1),
        )
        for channel in light:
            channel[beyond] = y + (channel[beyond] - y) * k
    return light


def _times(matrix, planes):
    """The ``matrix`` times the vectors whose parts are the ``planes``."""
    out = []
    for row in matrix:
        total = planes[0] * float(row[0])
        for factor, plane in zip(row[1:], planes[1:]):
            total += plane * float(factor)
        out.append(total)
    return out
