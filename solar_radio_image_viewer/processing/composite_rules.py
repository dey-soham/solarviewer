"""
What each image of a composite (processing/composite.py) is drawn with: where
its colour starts, where it is full, at which levels it has contours.

:func:`facts_of` works it out of the composite and its images: what the
composite leaves open (None) follows from the images by the rules here. The
picture is drawn with these numbers, and its key and title are written from
them, so that they say what is seen. No Qt here.
"""

import math
from datetime import datetime
from typing import NamedTuple, Optional

import numpy as np

from .composite_images import LayerImage, most_polarized, span
from .layer_geometry import source_pixels
from .maps import jansky_per_beam

# From what part of its peak a radio image has a colour: on black, and over a
# picture, which is to be seen beside the sources
COLOUR_FROM, COLOUR_FROM_OVER = 0.10, 0.20
STOKES_I_FROM, STOKES_I_GAMMA = 0.03, 0.7  # Stokes I beside V: the disk is to be seen too
ABOVE_NOISE = 5  # nothing below this many times its noise is coloured, and V has its contours there
LEVELS_OF_ONE, LEVELS = (0.3, 0.5, 0.7, 0.9), (0.5,)  # contours, in parts of the peak: of one image alone, of several
CLEAR = 10  # a contour is drawn where its level is this many times the noise
TIMES_GAMMA = 0.5  # the square root, for the same at several times
MIDDLE = 0.36  # how bright the middle of the disk is made in each of several channels
FULL = 0.05, 0.1, 0.2, 0.5, 1.0  # V/I at full colour: the first that holds the image's

NO_IMAGE = "No image at this time"
EMPTY = "There is nothing above 0 in the image"


class Range(NamedTuple):
    """The values an image is drawn from and to."""

    low: float
    high: float
    gamma: float = 1.0


class Drawn(NamedTuple):
    """How an image of a composite is drawn, in numbers."""

    error: str = ""  # why it is not drawn; what follows may be empty then
    name: str = ""  # what took it: "AIA 171 Å"
    time: Optional[datetime] = None  # UTC, naive
    frequency: Optional[float] = None  # Hz
    unit: str = ""  # of its values, of the peak, the noise and the levels
    peak: float = math.nan  # (of Stokes V that furthest from 0)
    sigma: float = 0.0  # its noise, 0 if it is not known
    range: Optional[Range] = None  # from where its colour starts to where it is full; of Stokes V in parts of I
    levels: tuple = ()  # of the contours it has
    beam: Optional[tuple] = None  # major and minor axis in arcsec, position angle in degrees
    kelvin: Optional[float] = None  # what makes a brightness temperature (K) of its values, None if not known
    ring: tuple = (None, None)  # what is seen of a picture, from and to in solar radii
    colormap: str = ""  # that of its instrument, or another that was chosen; "" if it has none
    radio: bool = True  # sources on noise, not a picture that fills its frame
    browse: bool = False  # its values are those of a picture of 8 bits, not measured ones


class Facts(NamedTuple):
    """How a composite is drawn, in numbers: what its key, its title and the
    list of its layers say. Plain, without an image: it can be kept, and sent
    to another process."""

    composite: tuple  # the Composite
    time: Optional[datetime]  # what its title gives and offsets are counted from, UTC, naive
    layers: tuple  # a Drawn for each layer
    pictures: tuple  # and for each picture
    one_scale: bool  # the layers are full at one value: all in one unit, or in K

    @property
    def shown(self):
        """The numbers of the layers to be seen. (Stokes I beside V is light
        alone, without contours.)"""
        shown = [i for i, drawn in enumerate(self.layers) if self.composite.layers[i].shown and not drawn.error]
        light = self.composite.colour or self.composite.kind != "polarization"
        return shown if light else [i for i in shown if i != 0]

    @property
    def coloured(self):
        """The numbers of the layers that give colour. Without any the pictures
        have their own colours, not grey."""
        shown = self.shown
        if not self.composite.colour or (self.composite.kind == "polarization" and 0 not in shown):
            return []  # (without Stokes I there is no light)
        return shown

    @property
    def lineless(self):
        """Of several frequencies with contours the numbers of those that have
        none: at its levels their source is not clear of the noise."""
        if self.composite.kind != "frequencies" or not self.composite.contours:
            return []
        return [i for i in self.shown if not self.layers[i].levels]

    @property
    def unseen(self):
        """The numbers of the layers of which nothing is on the image: of
        contours alone those that have none."""
        return [i for i in self.lineless if i not in self.coloured]

    @property
    def under(self):
        """The numbers of the pictures to be seen, the finest first."""
        return [i for i, drawn in enumerate(self.pictures) if self.composite.pictures[i].shown and not drawn.error]

    @property
    def paints(self):
        """Whether there is a picture in the place of the image shown; contours
        alone lie over that image."""
        return bool(self.coloured or self.under)


def facts_of(composite, images, place, time=None):
    """The :class:`Facts` of a ``composite`` with its ``images`` (those of
    composite_images.read_images), drawn in the axes of the image at ``place``.
    ``time`` is the one for its title, None that of the last layer: the
    highest frequency."""
    count = len(composite.layers)
    # (what is read may be another channel of a cube than the layer was made of)
    frequencies = [getattr(image, "frequency", None) or layer.frequency for layer, image in zip(composite.layers, images)]
    problems = [_problem(image, place, composite.kind == "polarization" and i == 1) for i, image in enumerate(images)]
    images = [None if problem else image for image, problem in zip(images, problems)]
    held = composite.held if composite.held and len(composite.held) == len(images) else [None] * len(images)
    held = [Range(*values) if values and np.isfinite(values).all() else None for values in held]

    pictures, finer = [], 0.0
    for picture, image, problem, kept in zip(composite.pictures, images[count:], problems[count:], held[count:]):
        measured = image and span(image, picture.ring)
        if not measured:
            pictures.append(Drawn(error=problem or EMPTY))
            continue
        shown = _typed(picture, kept or Range(*measured[:2], picture.gamma))
        # (it is seen from where a finer one that lies on it ends)
        inner, outer = picture.ring
        colours = picture.colormap or image.colormap
        pictures.append(_drawn(image, range=shown, ring=(max(inner or 0, finer) or None, outer), colormap=colours))
        if picture.shown and outer:
            finer = max(finer, outer)
    over = any(picture.shown and not drawn.error for picture, drawn in zip(composite.pictures, pictures))

    ranges, one_scale = _ranges(composite, images[:count], frequencies, over)
    layers = []
    for i, (layer, image) in enumerate(zip(composite.layers, images)):
        if image is None:
            layers.append(Drawn(error=problems[i], frequency=frequencies[i]))
            continue
        of_v = composite.kind == "polarization" and i == 1
        shown = _typed(layer, held[i] or ranges[i])
        layers.append(
            _drawn(
                image,
                range=shown,
                frequency=frequencies[i],
                peak=_furthest_from_0(image.pyramid.rows) if of_v else image.peak,
                kelvin=image.kelvin(frequencies[i])[0],
                levels=_levels(composite, image, image.peak if composite.kind == "times" else shown.high, of_v),
            )
        )
    if time is None:
        times = [drawn.time for drawn in pictures[::-1] + layers if drawn.time is not None]
        time = times[-1] if times else None
    return Facts(composite, time, tuple(layers), tuple(pictures), one_scale)


def why_not_one_scale(composite, images):
    """Why the ``images`` (of composite_images.read_images) of ``composite``
    cannot be drawn on one scale, naming the first in the way; "" if they can.
    Of several frequencies that is brightness temperature: a flux density per
    beam says nothing beside that of another beam."""
    if composite.kind != "frequencies":
        return "" if composite.kind == "times" else "Only images at several frequencies or times go on one scale"
    read = [
        (image, image.frequency or layer.frequency)
        for layer, image in zip(composite.layers, images)
        if layer.shown and isinstance(image, LayerImage)
    ]
    units = {image.unit for image, _ in read}
    if len(units) == 1 and jansky_per_beam(*units) is None:
        return ""
    for image, frequency in read:
        problem = image.kelvin(frequency)[1]
        if problem:
            return f"The image{f' at {frequency_text(frequency)}' if frequency else ''} {problem}"
    return ""


def frequency_text(frequency, decimals=1):
    """A ``frequency`` (Hz) as "110.7 MHz", from 1 GHz on as "1.4 GHz", below
    1 MHz as "300.0 kHz"."""
    size, unit = (1e9, "GHz") if frequency >= 1e9 else (1e6, "MHz") if frequency >= 1e6 else (1e3, "kHz")
    return f"{frequency / size:.{decimals}f} {unit}"


def _problem(image, place, of_v):
    """Why an ``image`` of read_images is not drawn at ``place``, "" if it is.
    ``of_v``: it is the Stokes V of a Stokes I, whose sign is shown."""
    if isinstance(image, str):
        return image or NO_IMAGE
    if math.isnan(image.peak):
        return "The image is blank"
    if image.peak <= 0 and not (of_v or image.filtered):
        return EMPTY
    try:
        source_pixels(place, image.place, 0, 0)
    except ValueError as e:
        return str(e)
    return ""


def _drawn(image, **more):
    """The Drawn of an ``image``, with what its header says."""
    said = "name", "time", "frequency", "unit", "peak", "sigma", "beam", "colormap", "radio", "browse"
    return Drawn(**{**{name: getattr(image, name) for name in said}, **more})


def _furthest_from_0(rows):
    low, high = float(np.nanmin(rows)), float(np.nanmax(rows))
    return high if high >= -low else low


def _typed(layer, rule):
    """The Range of a layer or a picture: what it says itself, else the ``rule``."""
    low = rule.low if layer.low is None else layer.low
    high = rule.high if layer.high is None else layer.high
    return Range(float(low), float(high), rule.gamma)


def _ranges(composite, images, frequencies, over):
    """(the Range of each layer by the rules, None without an image; whether
    they are all on one scale). ``over``: a picture lies under them."""
    kind = composite.kind
    if kind == "channels":
        return [image and _balanced(layer, image) for layer, image in zip(composite.layers, images)], False
    shown = [i for i, layer in enumerate(composite.layers) if layer.shown and images[i]]
    if kind == "times":
        range_ = _of_times(composite, [images[i] for i in shown] or [image for image in images if image], over)
        return [range_] * len(images), True
    tops, one_scale = [image and image.peak for image in images], False
    if kind == "frequencies" and composite.scale == "one" and len(shown) > 1:
        one_scale = not why_not_one_scale(composite, images)
    if one_scale:
        factors = [image and image.kelvin(frequency)[0] for image, frequency in zip(images, frequencies)]
        if None in (factors[i] for i in shown):
            factors = [1.0] * len(images)  # (all are in one unit, no flux density per beam)
        highest = max(tops[i] * factors[i] for i in shown)
        tops = [highest / factor if factor else top for factor, top in zip(factors, tops)]
    ranges = [image and _to_the_top(composite, image, top, over) for image, top in zip(images, tops)]
    if kind == "polarization" and len(images) > 1 and images[1]:
        ranges[1] = _of_v(*images[:2])
    return ranges, one_scale


def _to_the_top(composite, image, top, over):
    """The Range of a radio image that is full at ``top``."""
    of_i = composite.kind == "polarization"
    gamma = STOKES_I_GAMMA if of_i else 1.0
    if composite.floor is not None:
        return Range(composite.floor * top, top, gamma)
    least = STOKES_I_FROM if of_i else COLOUR_FROM_OVER if over else COLOUR_FROM
    return Range(max(least * top, ABOVE_NOISE * image.sigma), top, gamma)


def _of_times(composite, images, over):
    """The one Range of the same at several times: from 0, or over a picture
    from where it leaves that to be seen, to the highest peak of all; of
    pictures that fill their frame, what holds the range of each."""
    high = max((image.peak for image in images), default=1.0)
    low = COLOUR_FROM_OVER * high if over else 0.0
    spans = [] if any(image.radio for image in images) else [span(image) for image in images]
    if spans and all(spans):
        low, high = min(low for low, _, _ in spans), max(high for _, high, _ in spans)
    return Range(low if composite.floor is None else composite.floor * high, high, TIMES_GAMMA)


def _balanced(layer, image):
    """The Range of one of several channels: the middle of the disk is as
    bright in each, so that together it is grey."""
    low, high, middle = span(image) or (0.0, 1.0, math.nan)
    low, high, _ = _typed(layer, Range(low, high))
    part = (middle - low) / (high - low) if high > low else 0
    gamma = min(max(math.log(MIDDLE) / math.log(part), 0.3), 1.2) if 0 < part < 1 else 0.5
    return Range(low, high, gamma)


def _of_v(i, v):
    """The Range of Stokes ``v`` beside Stokes ``i``: V/I at full colour."""
    most = most_polarized(i, v, ABOVE_NOISE) if i else 0.0
    full = next((full for full in FULL if full >= most), FULL[-1])
    return Range(-full, full)


def _levels(composite, image, high, of_v):
    """The levels of the contours of a layer, parts of ``high``, in its unit:
    of where it is full, or at one of several times, which are all full at the
    same, of its peak."""
    parts = composite.levels
    if not composite.contours or (parts is None and composite.kind in ("times", "channels")):
        return ()
    if composite.kind == "polarization":
        if not (of_v and image.sigma):
            return ()
        return tuple(sign * part * image.sigma for part in parts or (ABOVE_NOISE,) for sign in (-1, 1))
    if parts is None:
        parts = LEVELS_OF_ONE if sum(layer.shown for layer in composite.layers) == 1 else LEVELS
    # (a level of 0 is that of the empty sky)
    return tuple(part * high for part in parts if part * high >= CLEAR * image.sigma and part * high > 0)
