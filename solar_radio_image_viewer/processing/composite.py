"""
Composites: several images of the Sun in one picture.

A :class:`Composite` says which images they are and how they are drawn. Its
layers give colours and contours (radio images at several frequencies or
times, channels of the EUV, Stokes I and V); its pictures lie under those (an
image of the EUV, one of a coronagraph). It is small and plain: it can be saved
with a session and sent to another process. To draw one::

    images = read_images(composite)
    drawing = Drawing(composite, images, place, time)
    drawing.prepare(view, size)

    drawing.pixels(view, size)    # the picture of a part of the sky
    drawing.lines()               # its contours
    drawing.facts                 # what it is drawn with: composite_words says it

``place`` is that of the image whose axes it is drawn in
(``layer_geometry.place_of``). The first three lines belong on a thread, or in a
worker process: they read files and take up to some tenths of a second. The
others then take some hundredths. :func:`frame_picture` does all of it for a
finished picture, in a worker process.

What of a composite is None follows from its images, by the rules of
``composite_rules``.

Arrays are [row, column], rows from the bottom up. A view is (x0, x1, y0, y1),
its edges in pixels of the image it is drawn in the axes of, and a size (width,
height) in pixels of the picture. No Qt here.
"""

import math
from functools import cached_property
from multiprocessing import parent_process
from typing import NamedTuple, Optional

import numpy as np

from .colour_mixing import (
    MINUS,
    PLUS,
    UNPOLARIZED,
    Below,
    Changed,
    Signed,
    Strongest,
    Table,
    below,
    mix,
    palette,
    side_by_side,
)
from .composite_images import bright_part, contour, keep_only_used, read_images, worked_out
from .composite_rules import Range, facts_of
from .image_meta import image_header
from .instruments import MAGNETOGRAPHS, detect_instrument, is_browse_image, is_coronagraph
from .layer_geometry import beam_on, onto, place_of, source_pixels
from .resampling import level_of, radii, resample

# As many colours can be told apart as areas, and as many as contours
MOST_COLOURS, MOST_LINES, MOST_PICTURES = 8, 12, 3
# Where a coronagraph sees the corona, in solar radii
CORONAGRAPHS = {"C2": (2.3, 6.3), "C3": (3.8, 30.0), "COR1": (1.5, 4.0), "COR2": (2.6, 15.0)}
SEAM = 2.5  # the dark line round a finer picture in a coarser one, in pixels
FADE = 3, 8  # an image of one of several times fades out from the second to the first, in sigma
FIELD, MARGIN = 0.25, 0.08  # the view at first: every source down to this part of its peak, so much round it
CASING, CASING_ALPHA = 2.07, 0.6  # a contour's dark edge: how many times as wide as it is, and how dark
DASHES = 4.5, 3  # of a contour below 0, times its width
AT_ONCE = 6_000_000  # pixels: a larger picture is made in parts, and what it was made of is not kept
ON_A_SCREEN = 20_000_000  # pixels: a larger picture is for print, and not kept itself


# ------------------------------------------------------------------ the model


class Layer(NamedTuple):
    """An image that gives colour and contours."""

    path: str  # "" while there is none, at a time without an image
    stokes: str = "I"
    # Which plane of a cube, by its number from 0: counted along the first of
    # its axes that are neither the sky's nor Stokes, then along the next
    plane: int = 0
    frequency: Optional[float] = None  # Hz; None: what the file says of it
    offset: float = 0  # how long after the composite's time an image is wanted, in seconds (of "times")
    colour: str = ""  # "#rrggbb", given by new_composite
    shown: bool = True
    # Where its colour starts and where it is full, in the unit of its image
    low: Optional[float] = None
    high: Optional[float] = None
    # Of another series than that of the image on screen: one of its files, to
    # find the others by
    like: str = ""
    source: str = ""  # as that of a picture


class Picture(NamedTuple):
    """An image under the colours, as :func:`pictures_of` makes them."""

    path: str  # "" while there is none
    ring: tuple = (None, None)  # what is shown of it, from and to in solar radii
    low: Optional[float] = None  # where it is black and at its brightest, in the unit of its image
    high: Optional[float] = None
    gamma: float = 0.5
    top: float = 0.85  # its brightest, 0 to 1: dimmed, so that the colours over it lead
    filter: str = ""  # a radial filter (radial_filter.MODES), "" for none
    shown: bool = True
    source: str = ""  # Helioviewer's name of its instrument ("AIA 171"), for one that is from there


class Composite(NamedTuple):
    """Several images in one picture. ``kind`` says how they are mixed:

    - "frequencies": each in its colour, as strong as it is against its peak;
    - "times": the same at several times, on one scale, grey where nothing
      changed;
    - "channels": pictures that fill the frame, such as three channels of the
      EUV, each on its own range, balanced to grey on the disk;
    - "polarization": Stokes I and V of one image: the light is that of I, the
      colour how much of it is V, and with which sign.
    """

    kind: str
    layers: tuple  # of Layer: the lowest frequency, the longest wavelength or the first time first
    pictures: tuple = ()  # of Picture, the finest first: it lies on the others
    colour: bool = True
    contours: bool = True
    # From what part of its peak an image is coloured, and at what parts of it
    # it has contours; of Stokes V, at how many times its noise
    floor: Optional[float] = None
    levels: Optional[tuple] = None
    scale: str = "own"  # each image to its own peak, or "one": all to the highest, in K
    # A Range for each layer, then for each picture, kept whatever the images
    # are: in a video, while playing (from Drawing.ranges)
    held: Optional[tuple] = None
    every: bool = False  # it is of every frequency there is: one that is written later joins it

    def with_files(self, files):
        """The same composite of other images: ``files`` has a path for each
        layer and then for each picture, None for one without an image."""
        files = [path or "" for path in files]
        layers, pictures = files[: len(self.layers)], files[len(self.layers) :]
        return self._replace(
            layers=tuple(layer._replace(path=path) for layer, path in zip(self.layers, layers)),
            pictures=tuple(picture._replace(path=path) for picture, path in zip(self.pictures, pictures)),
        )


def new_composite(kind, layers, pictures=(), **settings):
    """The :class:`Composite` of these ``layers``, those of "frequencies" in
    their order, each in the colour of its place among them unless it has one.
    ``settings`` are the other fields. Raises ValueError, in words for the user,
    for more images than can be told apart."""
    if kind == "frequencies":
        layers = sorted(layers, key=lambda layer: layer.frequency or math.inf)
    composite = Composite(kind, tuple(layers), tuple(pictures), **settings)
    most = MOST_COLOURS if composite.colour else MOST_LINES
    if len(composite.layers) > most:
        raise ValueError(f"At most {most} images can be told apart {'by colour' if composite.colour else 'as contours'}")
    if len(composite.pictures) > MOST_PICTURES:
        raise ValueError(f"At most {MOST_PICTURES} images can lie under the colours")
    colours = palette(max(1, len(composite.layers)))
    return composite._replace(
        layers=tuple(layer._replace(colour=layer.colour or c) for layer, c in zip(composite.layers, colours))
    )


def pictures_of(paths):
    """A :class:`Picture` for each of the images ``paths``, as they lie under
    the colours: the finest first, one of the whole disk to the edge of its
    frame, a coronagraph's where it sees the corona and radially filtered,
    unless it was made to be looked at already. Raises what reading a header
    raises, and ValueError, in words, for an image without coordinates."""
    found = []
    for path in paths:
        header = image_header(path)
        instrument, variant = detect_instrument(header, path) or ("", "")
        place = place_of(header)  # (as from the Earth's centre: near enough, and CASA is not asked)
        if is_coronagraph(header, path):
            filter = "" if is_browse_image(header) else "nrgf"
            picture = Picture(path, CORONAGRAPHS.get(variant, (None, None)), gamma=1.0, top=0.75, filter=filter)
        else:
            ring = (None, _whole_disk(place)) if instrument else (None, None)
            picture = Picture(path, ring, gamma=1.0 if instrument in MAGNETOGRAPHS else 0.5)
        pixel = np.linalg.norm(np.diff(place.directions([0, 1], [0, 0]), axis=0))
        found.append((float(pixel), picture))
    return tuple(picture for _, picture in sorted(found, key=lambda item: item[0]))


def picture_from(source):
    """The :class:`Picture` of an instrument of Helioviewer, by its name there,
    until its image has come."""
    ring = CORONAGRAPHS.get(source.partition("-")[0].rpartition(" ")[2])
    return Picture("", ring, gamma=1.0, top=0.75, source=source) if ring else Picture("", source=source)


def in_order(pictures):
    """The ``pictures`` as they lie on each other, the finest first: a part of
    the disk, the whole of it, and the coronagraphs from the inside out."""
    return tuple(sorted(pictures, key=lambda picture: tuple(edge or 0 for edge in picture.ring)))


def _whole_disk(place):
    """How far round the Sun an image goes, in solar radii (two decimals), None
    if some of the disk is not on it."""
    if not place.shows_the_sun:
        return None
    x, y = place.sun_centre()
    on_it = -0.5 <= x <= place.shape[0] - 0.5 and -0.5 <= y <= place.shape[1] - 0.5
    nearest = float(np.nanmin(place.radius(*_edges(place))))
    return math.floor(100 * nearest) / 100 if on_it and nearest > 1 else None


VERSION = 1  # of what as_saved gives


def as_saved(composite):
    """The ``composite`` as plain values, for a session."""
    return {
        "version": VERSION,
        **composite._asdict(),
        "layers": [layer._asdict() for layer in composite.layers],
        "pictures": [picture._asdict() for picture in composite.pictures],
    }


def from_saved(saved):
    """The composite that :func:`as_saved` gave, also once it was JSON, which
    has lists for tuples. Raises ValueError, in words for the user, for one that
    cannot be read."""
    fields = dict(saved)
    if fields.pop("version", VERSION) > VERSION:
        raise ValueError("The composite was saved by a newer version of SolarViewer")
    try:
        fields["layers"] = tuple(Layer(**layer) for layer in fields["layers"])
        fields["pictures"] = tuple(
            Picture(**{**picture, "ring": tuple(picture["ring"])}) for picture in fields["pictures"]
        )
        if fields["levels"] is not None:
            fields["levels"] = tuple(fields["levels"])
        if fields["held"] is not None:
            fields["held"] = tuple(values and Range(*values) for values in fields["held"])
        return Composite(**fields)
    except (KeyError, TypeError) as e:
        raise ValueError("The composite that was saved is not complete") from e


# ---------------------------------------------------------------- the drawing


class Line(NamedTuple):
    """The contour of a layer at one level."""

    layer: int  # its number
    level: float  # in the unit of its image
    colour: str
    width: float  # in points
    dashed: bool  # it is below 0
    paths: list  # arrays [n, 2] of pixels (x, y) of the image shown, NaN where the Sun hides them


class Drawing:
    """A composite with its images, to be drawn in the axes of an image. It
    does not change: another composite, or other images, are another Drawing,
    which costs little where the images are the same.

    ``images`` are those of :func:`read_images`, ``place`` is the Place of the
    image whose axes they are, and ``time`` that image's (UTC, naive), for the
    title; None: that of the highest frequency. ``threads``: whether it may use
    several; in a worker process, one of many, it may not."""

    def __init__(self, composite, images, place, time=None, threads=True):
        self.composite, self.place, self._threads = composite, place, threads
        self.facts = facts_of(composite, images, place, time)
        drawn = self.facts.layers + self.facts.pictures
        self._images = [None if facts.error else image for image, facts in zip(images, drawn)]
        self._made = ()  # ((view, size), the picture of it) of the last two that pixels() was asked for

    @property
    def paints(self):
        """Whether it has a picture (:meth:`pixels`), in the place of the image
        shown; contours alone lie over that image."""
        return self.facts.paints

    @property
    def ranges(self):
        """The Range of each layer and then of each picture as they are drawn
        now, None of one that is not: for ``Composite.held``. None too of
        contours without a colour. They are at parts of the peak that each image
        has: at the levels of one time they are gone where a source is weaker,
        and round far too much where it is stronger."""
        layers = [drawn.range if self.composite.colour else None for drawn in self.facts.layers]
        return *layers, *(drawn.range for drawn in self.facts.pictures)

    def prepare(self, view=None, size=None):
        """Work out beforehand what takes the most time, for :meth:`lines` and
        for :meth:`pixels` of this ``view`` and ``size``: on a thread, so that
        the window then draws at once. It is kept for a while."""
        self.lines()
        if view is not None and self.paints:
            self.pixels(view, size)

    # -------------------------------------------------- the picture

    def pixels(self, view, size):
        """The picture of the ``view`` in ``size`` pixels: uint8 [row, column,
        RGBA], opaque, black where there is nothing. The last ones are kept, as
        one is drawn again for every mark on it: leave it as it is."""
        view, size = tuple(float(edge) for edge in view), (max(1, int(size[0])), max(1, int(size[1])))
        for asked, picture in self._made:
            if asked == (view, size):
                return picture
        make = self._mixed if self.facts.coloured else self._own_colours
        picture = make(view, size, self._threads)
        if size[0] * size[1] <= ON_A_SCREEN:
            self._made = ((view, size), picture), *self._made[:1]
        return picture

    def _mixed(self, view, size, threads):
        """The picture with the colours of the layers."""
        images, light = self._light
        under = self._under(view, size, threads) if self.facts.under else None
        width, height = size
        if width * height <= AT_ONCE:
            values = side_by_side(lambda image: self._values(image, view, size), images, threads)
            return mix(values, light, under, threads)
        # In parts, for the memory that all its images take at once
        levels = [level_of(self.place, image.place, view, size) for image in images]
        picture = np.empty((height, width, 4), np.uint8)
        rows, step = max(64, AT_ONCE // 2 // width), (view[3] - view[2]) / height
        for low in range(0, height, rows):
            high = min(height, low + rows)
            part = *view[:2], view[2] + low * step, view[2] + high * step
            values = side_by_side(
                lambda of: resample(self.place, of[0].place, of[0].pyramid, part, (width, high - low), of[1]),
                list(zip(images, levels)),
                threads,
            )
            strip = Below(*(plane[low:high] for plane in under)) if under else None
            picture[low:high] = mix(values, light, strip, threads)
        return picture

    @cached_property
    def _light(self):
        """(the images that give colour, what makes light of their values)"""
        composite, layers, shown = self.composite, self.facts.layers, self.facts.coloured
        images = [self._images[i] for i in shown]
        if composite.kind == "polarization":
            table = _table(layers[0], UNPOLARIZED)
            if len(shown) == 1:
                return images, Strongest([table])
            return images, Signed(table, (layers[0].sigma, layers[1].sigma), layers[1].range.high)
        colours = [composite.layers[i].colour or UNPOLARIZED for i in shown]
        # (the noise of a picture that fills its frame is not known: where
        # nothing changed its colours add up to grey by themselves)
        if composite.kind == "times" and all(image.radio for image in images):
            tables = [_table(layers[i], colour, FADE) for i, colour in zip(shown, colours)]
            return images, Changed(tables, max(layers[i].sigma for i in shown))
        return images, Strongest([_table(layers[i], colour) for i, colour in zip(shown, colours)])

    def _values(self, image, view, size):
        """The values of an ``image`` on a picture."""
        return self._kept(
            ("values", image.key), view, size, lambda: resample(self.place, image.place, image.pyramid, view, size)
        )

    def _kept(self, key, view, size, make):
        """What ``make()`` makes for a picture, or has made for the same."""
        if size[0] * size[1] > AT_ONCE:
            return make()
        return worked_out.get((*key, self.place, view, size), make)

    def _under(self, view, size, threads):
        """The Below of the pictures."""

        def make():
            return below(self._one_on_another(view, size, threads, lambda i, strength: strength * self._top(i)))

        return self._kept(("under", *self._looks()), view, size, make)

    def _own_colours(self, view, size, threads):
        """The pictures without colours over them, each in the colormap of its
        instrument: the finest as bright as that has it."""

        def shade(i, strength):
            image = self._images[len(self.composite.layers) + i]
            colours = colormaps[image.colormap if image.colormap in colormaps else "gray"](strength)
            return colours[..., :3].astype(np.float32) * (1 if i == self.facts.under[0] else self._top(i))

        def make():
            picture = np.zeros((size[1], size[0], 4), np.uint8)
            if self.facts.under:
                picture[..., :3] = self._one_on_another(view, size, threads, shade) * 255 + 0.5
            picture[..., 3] = 255
            return picture

        from matplotlib import colormaps

        from .colormaps import ensure_solar_colormaps

        ensure_solar_colormaps()
        return self._kept(("own colours", *self._looks()), view, size, make)

    def _top(self, i):
        return self.composite.pictures[i].top

    def _looks(self):
        """What the looks of the pictures depend on."""
        count, facts = len(self.composite.layers), self.facts
        return [
            (self._images[count + i].key, self.composite.pictures[i].ring, self._top(i), facts.pictures[i].range)
            for i in facts.under
        ]

    def _one_on_another(self, view, size, threads, shade):
        """The pictures shown, each in its ring, the finer on the coarser with
        a dark line between them. ``shade(number, strength)`` makes of each what
        is seen, 0 to 1, of its strength, 0 where it is black to 1."""
        count, numbers, place = len(self.composite.layers), self.facts.under, self.place
        values = side_by_side(lambda i: self._values(self._images[count + i], view, size), numbers, threads)
        rings = [self.composite.pictures[i].ring for i in numbers]
        away = None
        if place.shows_the_sun and any(any(ring) for ring in rings):
            away = radii(place, view, size)
            # A pixel, in solar radii: the edges are one and a half of them soft
            x, y = view[0] + np.array([0, 1]) * (view[1] - view[0]) / size[0], np.full(2, (view[2] + view[3]) / 2)
            pixel = float(np.linalg.norm(np.diff(place.directions(x, y), axis=0))) / place.sun_angle

        def beyond(radius):
            return np.clip((away - radius) / (1.5 * pixel) + 0.5, 0, 1)

        seen = None
        for i, strength, ring in zip(reversed(numbers), reversed(values), reversed(rings)):
            low, high, gamma = _apart(self.facts.pictures[i].range)
            here = np.isfinite(strength).astype(np.float32)
            strength = np.clip((np.nan_to_num(strength, nan=low) - low) / (high - low), 0, 1) ** gamma
            inner, outer = ring if away is not None else (None, None)
            if inner:
                here *= beyond(inner)
            if outer:
                here *= 1 - beyond(outer)
                if seen is not None:
                    seen = seen * _for(seen, beyond(outer + SEAM * pixel))
            shaded = shade(i, strength)
            here = _for(shaded, here)
            seen = shaded * here if seen is None else seen * (1 - here) + shaded * here
        return seen.astype(np.float32, copy=False)

    # -------------------------------------------------- the contours

    def lines(self):
        """The contours of the layers shown, a :class:`Line` for each level
        that is met."""
        composite, found = self.composite, []
        for i, (layer, drawn) in enumerate(zip(composite.layers, self.facts.layers)):
            for level in drawn.levels if layer.shown else ():
                paths = self._line(self._images[i], level)
                if not paths:
                    continue
                if composite.kind == "polarization":
                    colour = PLUS if level > 0 else MINUS
                else:
                    colour = layer.colour or UNPOLARIZED
                found.append(Line(i, level, colour, 1.2 if len(drawn.levels) > 1 else 1.5, level < 0, paths))
        return found

    def _line(self, image, level):
        """The contour of an ``image``, in pixels of the image shown."""

        def make():
            paths = contour(image, level)
            if not paths:
                return []
            x, y = onto(image.place, self.place, *np.concatenate(paths).T)
            return np.split(np.column_stack([x, y]), np.cumsum([len(path) for path in paths])[:-1])

        return worked_out.get(("line", image.key, level, self.place), make)

    def beam(self, number):
        """The beam of a layer as it lies on the image shown: [n, 2] of its
        pixels round (0, 0), None if it is not known."""
        beam = self.facts.layers[number].beam
        return None if beam is None else beam_on(self.place, self._images[number].place, beam)

    # -------------------------------------------------- places and values

    def values_at(self, x, y):
        """The value of each layer and then of each picture at the pixel (x, y)
        of the image shown, in the unit of its image (``facts``): None where it
        has none, or none that was measured."""
        return [
            image and image.value_at(*(float(at) for at in source_pixels(self.place, image.place, x, y)))
            for image in self._images
        ]

    def extent(self):
        """The view that holds everything in the composite; None if nothing is
        drawn."""
        rings = [None] * len(self.composite.layers) + [drawn.ring[1] for drawn in self.facts.pictures]
        return _round([self._frame(image, ring) for image, ring in zip(self._images, rings) if image is not None])

    def field(self):
        """The view to begin with, a square: the Sun's disk and every source
        down to a quarter of its peak, but no more than the images cover; round
        a coronagraph's picture, all of that. None if nothing is drawn."""
        composite, place, facts = self.composite, self.place, self.facts
        outer = max((facts.pictures[i].ring[1] or 0 for i in facts.under), default=0)
        if outer > 2 and place.shows_the_sun:
            return _square(_box(*place.limb(radius=outer)), 0.01)
        shown = [self._images[i] for i, drawn in enumerate(facts.layers) if not drawn.error and composite.layers[i].shown]
        if composite.kind == "polarization":
            shown = shown[:1]
        if composite.kind == "channels" or not shown:
            whole = self.extent()
            return whole and _square(whole)
        boxes = [_box(*place.limb())] if place.shows_the_sun else []
        boxes += [_box(*onto(image.place, place, *bright_part(image, FIELD))) for image in shown]
        return _within(_square(_round(boxes), MARGIN), _square(_round([self._frame(image) for image in shown])))

    def _frame(self, image, outer=None):
        """The view that holds an ``image``, and of a picture no more than its
        ring; None if no edge of it is to be seen."""
        box = _box(*onto(image.place, self.place, *_edges(image.place)))
        if outer and self.place.shows_the_sun:
            ring = _box(*self.place.limb(radius=outer))
            box = ring if box is None else tuple(f(*edges) for f, edges in zip((max, min, max, min), zip(box, ring)))
        return box


def _apart(range_):
    """A Range whose ends are apart: nothing in an image may be above its noise."""
    return range_._replace(high=max(range_.high, range_.low + 1e-6 * max(abs(range_.low), 1e-30)))


def _table(drawn, colour, fade=None):
    """The Table of a layer; ``fade``: from what to what, in its noise."""
    low, high, gamma = _apart(drawn.range)
    fade = [part * drawn.sigma for part in fade] if fade and drawn.sigma else None
    return Table(low, high, colour, gamma, fade)


def _for(picture, weight):
    """A ``weight`` [row, column] to multiply a ``picture`` with, which may
    have colours."""
    return weight[..., None] if picture.ndim == 3 else weight


def _edges(place, count=33):
    """Pixels (x, y) all along the edges of an image."""
    x, y = (np.linspace(-0.5, size - 0.5, count) for size in place.shape)
    return (
        np.concatenate([x, x, np.full(count, x[0]), np.full(count, x[-1])]),
        np.concatenate([np.full(count, y[0]), np.full(count, y[-1]), y, y]),
    )


def _box(x, y):
    """The view that holds the points (x, y) that are not NaN; None without any."""
    known = np.isfinite(x) & np.isfinite(y)
    if not known.any():
        return None
    return float(x[known].min()), float(x[known].max()), float(y[known].min()), float(y[known].max())


def _round(boxes):
    """The view that holds the ``boxes`` that are not None; None without any."""
    boxes = [box for box in boxes if box is not None]
    if not boxes:
        return None
    left, right, bottom, top = zip(*boxes)
    return min(left), max(right), min(bottom), max(top)


def _square(box, margin=0.0):
    """The square round the middle of ``box`` that holds it, at each side
    ``margin`` of that wider."""
    half = max(box[1] - box[0], box[3] - box[2]) * (0.5 + margin)
    x, y = (box[0] + box[1]) / 2, (box[2] + box[3]) / 2
    return x - half, x + half, y - half, y + half


def _within(view, most):
    """The square ``view`` moved into the square ``most``, or that if it is the smaller."""
    side = min(view[1] - view[0], most[1] - most[0])
    x, y = (min(max(view[i], most[i]), most[i + 1] - side) for i in (0, 2))
    return x, x + side, y, y + side


# --------------------------------------------------------- a finished picture


def frame_picture(composite, files, place, view, size, time=None, points=None):
    """A finished picture, for playing, videos and small pictures: (uint8 [row,
    column, RGBA], its Facts) of the ``composite`` with the images ``files`` (see
    ``Composite.with_files``), read here and drawn as :class:`Drawing` does.

    ``points`` is how many pixels of the picture a point is, for the contours to
    be drawn into it; None: without them. Where neither a colour nor a picture
    is drawn it is transparent: contours alone lie over the image shown. It is
    made for a worker process: on one thread, and what goes in and comes out is
    plain. What a picture was made of is kept there until the next one, so that
    an image that stays the same is read once. Why a file could not be read is
    in the Facts."""
    composite = composite.with_files(files)
    drawing = Drawing(composite, read_images(composite, here=True), place, time, threads=False)
    if drawing.paints:
        picture = drawing.pixels(view, size)
    else:
        picture = np.zeros((size[1], size[0], 4), np.uint8)
    lines = drawing.lines() if points else []
    if parent_process() is not None:
        keep_only_used()
    return _with_lines(picture, lines, view, points) if lines else picture, drawing.facts


def _with_lines(picture, lines, view, points):
    """The ``picture`` of a ``view`` with ``lines`` drawn into it, as
    composite_look draws them on axes."""
    from matplotlib.backends.backend_agg import RendererAgg
    from matplotlib.colors import to_rgba
    from matplotlib.path import Path
    from matplotlib.transforms import Affine2D

    height, width = picture.shape[:2]
    renderer = RendererAgg(width, height, 72 * points)
    pixels = np.asarray(renderer.buffer_rgba())
    pixels[...] = picture[::-1]  # (its rows run down)
    x0, x1, y0, y1 = view
    place = Affine2D().translate(-x0, -y0).scale(width / (x1 - x0), height / (y1 - y0))
    for line in lines:
        path = Path.make_compound_path(*(Path(vertices) for vertices in line.paths))
        for times, colour in ((CASING, to_rgba("black", CASING_ALPHA)), (1, to_rgba(line.colour))):
            gc = renderer.new_gc()
            gc.set_linewidth(times * line.width * points)
            gc.set_foreground(colour, isRGBA=True)
            gc.set_joinstyle("round")
            gc.set_capstyle("butt" if line.dashed else "round")
            if line.dashed:
                gc.set_dashes(0, [part * line.width for part in DASHES])
            renderer.draw_path(gc, path, place)
            gc.restore()
    return pixels[::-1].copy()
