"""
A composite (processing/composite.py) in Matplotlib axes: its picture, its
contours with their names, its key, the beams and the Sun's limb.

On the axes of an ``image`` (imshow's), which are those of the ``place`` that
the ``drawing`` was made for::

    draw_as(image, lambda: drawing)   # the composite in the image's place
    draw_over(axes, drawing)          # the contours and the limb
    axes.set_title(title(drawing.facts))   # (of composite_words)
    key = Key(axes, drawing, dark)
    left, right = key.fit(left, right, bottom, top)   # the margins of the axes
    marks = draw_marks(axes, drawing)

The marks, names and beams, stand where the view puts them: when that has
changed they are removed and drawn again, and ``key.settle()`` finds the key
its place on the image. What the window has is what a file gets; there the key
has the room it needs (:meth:`Key.stand`). No Qt here.
"""

import math
import re
from functools import lru_cache
from itertools import product, zip_longest

import numpy as np

from .colour_mixing import MINUS, PLUS, UNPOLARIZED, Signed, Table, at_its_brightest, mix
from .composite import CASING, CASING_ALPHA, DASHES
from .composite_words import NONE_THERE, beams_texts, names_beside, short_number, words

CONTOURS = 3  # their zorder: over what is drawn on the Sun, under the names there
SIZE = 8.5  # of the key's text and of the names, in points
INK, INK_SOFT = "#e9e9ed", "#a7aabd"  # of what lies on the image
# (its text, what stands back, a warning: as the plot's axes and ui/styles.py have them)
_INKS = {True: ("#e9e9ed", "#9397ab", "#fbbf24"), False: ("#1d1f2b", "#676a7c", "#a15904")}
_GROUND = "#161826"  # behind a key on the image
_NO_IMAGE_RAMP = "#2a2d3f"
_GAP, _EDGE = 12, 10  # points between the image and the key beside it, and the figure's edge
_ENOUGH = 0.98  # of the image's size is left where the key stands beside it
MOST_NAMES = 5  # contours have their names beside them up to so many
_MOST_BEAM = 0.6  # of the view: a wider beam is not drawn, but said to be there
_CLEAR_BEAM = 0.36  # of the view: the names keep out of one up to so wide, and only off the line of a wider one
_MOST_KEY = 0.25  # of a small image: names that would cover more of it are a line of colours
_CORNERS = "upper right", "upper left", "lower right"  # for the names (the lower left has the beams)
_LITTLE = 0.15  # a corner no busier than this beside the quietest will do (1: all white)
_IN_LINES = 8  # how busy it is inside a contour: a source is small in the view, over most of one it does not stay
_TAKEN = 100  # how busy it is under the legend of the pane's contours: there it would hide that


# ------------------------------------------------------------------ the picture


def draw_as(image, get_drawing):
    """Make the AxesImage ``image`` draw what ``get_drawing()`` gives, a
    composite's Drawing, over the whole of its axes: at the resolution asked for,
    on the screen and in a file. Where that is None, or a Drawing of contours
    alone, it draws itself, as before."""
    itself = image.make_image

    def make_image(renderer, magnification=1.0, unsampled=False):
        from matplotlib.transforms import Affine2D

        drawing = get_drawing()
        if drawing is None or not drawing.paints:
            return itself(renderer, magnification, unsampled)
        left, bottom, _, _ = _whole_pixels(image.axes, magnification)
        return drawing.pixels(*view_of(image.axes, magnification)), left, bottom, Affine2D()

    def seen_instead():
        drawing = get_drawing()
        if drawing is None or not drawing.paints:
            return None
        view, size = view_of(image.axes)
        return drawing.pixels(view, size), view

    image.make_image = make_image
    image.seen_instead = seen_instead  # (for sun_artists.ground_at: the colours on the screen, and their extent)
    image.set_interpolation("nearest")  # (with "none" a PDF would not say how fine it wants it)


def view_of(axes, magnification=1.0):
    """(view, size) of the picture that ``axes`` need: what ``Drawing.pixels``
    is asked for when they are drawn, and ``Drawing.prepare`` can make before."""
    if axes.get_axes_locator() is None:
        axes.apply_aspect()  # (else done when they are drawn)
    left, bottom, right, top = _whole_pixels(axes, magnification)
    box, (x0, x1), (y0, y1) = axes.bbox, axes.get_xlim(), axes.get_ylim()
    across, up = (x1 - x0) / box.width, (y1 - y0) / box.height
    view = (
        x0 + (left - box.x0) * across,
        x0 + (right - box.x0) * across,
        y0 + (bottom - box.y0) * up,
        y0 + (top - box.y0) * up,
    )
    size = max(1, round((right - left) * magnification)), max(1, round((top - bottom) * magnification))
    return tuple(float(edge) for edge in view), size


def _whole_pixels(axes, magnification):
    """The edges of the ``axes`` in the figure, on the screen those of the
    pixels they reach into."""
    box = axes.bbox
    if magnification != 1:  # (a file of points: their edges are where they are)
        return box.x0, box.y0, box.x1, box.y1
    return math.floor(box.x0), math.floor(box.y0), math.ceil(box.x1), math.ceil(box.y1)


# ------------------------------------------------------------------- the artists


def needs_limb(drawing):
    """Whether it is known where the Sun is on the picture of a composite, and
    none of the images in it shows its disk: ``draw_over`` draws the limb."""
    facts = drawing.facts
    if not drawing.paints or not drawing.place.shows_the_sun:
        return False
    disk_seen = any(facts.composite.pictures[i].ring[0] is None for i in facts.under)
    return not (disk_seen or any(not facts.layers[i].radio for i in facts.coloured))


def draw_over(axes, drawing, limb=True):
    """The contours of a composite, and the Sun's ``limb`` on a picture that
    does not show it. Returns the artists."""
    from matplotlib.collections import LineCollection
    from matplotlib.patheffects import Normal, Stroke

    made = []
    for line in drawing.lines():
        dashes = dict(linestyles=[(0, DASHES)], capstyle="butt") if line.dashed else dict(capstyle="round")
        artist = LineCollection(
            line.paths, colors=[line.colour], linewidths=line.width, joinstyle="round", zorder=CONTOURS, **dashes
        )
        casing = Stroke(linewidth=CASING * line.width, foreground="black", alpha=CASING_ALPHA)
        artist.set_path_effects([casing, Normal()])
        made.append(axes.add_collection(artist, autolim=False))
    if limb and needs_limb(drawing):
        style = dict(color="white", linestyle=(0, (5, 4)), linewidth=1.2, alpha=0.6, zorder=2.9)
        made += axes.plot(*drawing.place.limb(), scalex=False, scaley=False, **style)
    return _of_a_composite(made)


def _of_a_composite(artists):
    """The ``artists``, known as those of a composite (to core/curtain.py)."""
    for artist in artists:
        artist._of_composite = True
    return artists


def draw_marks(axes, drawing, beams=True, names=True, size=SIZE):
    """What stands where the view puts it: the beams, lower left, and up to
    MOST_NAMES names beside their contours. Returns the artists, to be removed
    before they are drawn for another view."""
    made = _draw_beams(axes, drawing, size) if beams else []
    return _of_a_composite(made + (_draw_names(axes, drawing, size, made) if names else []))


def _draw_beams(axes, drawing, size):
    """The beams one in another, each in its layer's colour and turned as its
    image is: all of up to three, the largest and the smallest of more. Those
    of one size are one, and white if that is all there is. Of those too large
    for this view it says so: the largest ring would pass for the largest beam."""
    from matplotlib.patheffects import Normal, Stroke

    layers, facts = drawing.composite.layers, drawing.facts
    beams = [i for i in facts.shown if facts.layers[i].beam and i not in facts.unseen]
    beams.sort(key=lambda i: -facts.layers[i].beam[0] * facts.layers[i].beam[1])
    one = facts.composite.kind != "frequencies"
    if one:
        beams = beams[:1]  # (at one frequency they are nearly the same)
    if not beams:
        return []
    (x0, x1), (y0, y1) = axes.get_xlim(), axes.get_ylim()
    rings, larger = [], []
    for i in beams:
        ring = drawing.beam(i)
        if np.ptp(ring, axis=0).max() > _MOST_BEAM * min(abs(x1 - x0), abs(y1 - y0)):
            larger.append(i)
        elif not any(np.abs(ring - other).max() < 0.03 * np.ptp(other, axis=0).max() for other, _ in rings):
            rings.append((ring, layers[i].colour))
    if len(rings) == 1 and not larger and (one or len(beams) > 1):
        rings = [(rings[0][0], INK)]
    texts = beams_texts(facts, len(rings), larger)
    if len(rings) > 3:
        rings = [rings[0], rings[-1]]
    wide, tall = np.max([np.ptp(ring, axis=0) for ring, _ in rings], axis=0) / 2 if rings else (0, 0)
    box, point = axes.get_window_extent(), axes.figure.dpi / 72
    across, up = (x1 - x0) / box.width * point, (y1 - y0) / box.height * point  # (of a point)
    x = x0 + 12 * across + math.copysign(max(wide, 14 * abs(across)), across)
    y = y0 + 22 * up + math.copysign(tall, up)
    word = next((text for text in texts if _width(text, size - 0.5) < box.width / point - 16), texts[-1])
    middle = x0 + max((x - x0) / across, 8 + _width(word, size - 0.5) / 2) * across
    made, still = [], dict(scalex=False, scaley=False, zorder=5)
    for ring, colour in rings:
        made += axes.plot(x + ring[:, 0], y + ring[:, 1], color="black", linewidth=2.4, alpha=0.45, **still)
        made += axes.plot(x + ring[:, 0], y + ring[:, 1], color=colour, linewidth=1.0, linestyle=(0, (3, 2)), **still)
    for line in made:
        line._keep_clear = True  # (for the scale bar and the names on the Sun: see sun_artists)
    style = dict(color="#d5d7e2", fontsize=size - 0.5, ha="center", va="baseline", zorder=5)
    made.append(axes.text(middle, y0 + 9 * up, word, **style))
    made[-1].set_path_effects([Stroke(linewidth=2, foreground="black", alpha=0.5), Normal()])
    return made


def _draw_names(axes, drawing, size, beams):
    """The frequency of each layer beside its contour, of all those in the view
    or of none: a name missing among the others would look like a mistake. Off
    the ``beams``, the artists of _draw_beams."""
    from matplotlib.patheffects import Stroke
    from matplotlib.transforms import Bbox

    names = names_beside(drawing.facts)
    if not 1 < len(names) <= MOST_NAMES:
        return []
    outlines = {}
    for line in drawing.lines():
        for path in line.paths:
            path = axes.transData.transform(path)
            # (in parts, where the Sun hides some of it)
            for part in np.split(path, np.flatnonzero(np.isnan(path).any(axis=1))):
                part = part[~np.isnan(part).any(axis=1)]
                if len(part) > 8:
                    outlines.setdefault(line.layer, []).append(part)
    point = axes.figure.dpi / 72
    sizes = {i: np.array([_width(name, size, "medium"), size]) * point for i, name in names.items()}
    frame, boxes, lines = axes.get_window_extent(), [], []
    for beam in beams:
        box = beam.get_window_extent()
        if hasattr(beam, "get_xydata") and max(box.size) > _CLEAR_BEAM * min(frame.size):
            lines.append(_along(axes.transData.transform(beam.get_xydata()), frame, 3 * point))
        else:
            boxes.append(box)
    taken = [((box.p0 + box.p1) / 2, box.size / 2) for box in ([Bbox.union(boxes)] if boxes else [])]
    places = _places_beside(axes, drawing, outlines, sizes, point, taken, lines)
    made = []
    for i, place in places.items():
        x, y = axes.transData.inverted().transform(place)
        colour, font = drawing.composite.layers[i].colour, _font(names[i], size, "medium")
        style = dict(color=colour, fontproperties=font, ha="center", va="center_baseline")
        # (the dark edge is a text of its own beneath: in a PDF the name stays a text)
        edge = axes.text(x, y, names[i], zorder=10.9, **style)
        edge.set_path_effects([Stroke(linewidth=2.6, foreground="black", alpha=0.75)])
        made += [edge, axes.text(x, y, names[i], zorder=11, **style)]
    return made


def _places_beside(axes, drawing, outlines, sizes, point, taken=(), lines=()):
    """{number: where its name of ``sizes`` has its middle}, on the screen, of
    the layers whose ``outlines`` are in the view, off what is ``taken``
    [(middle, half its size)] and off the other ``lines`` there; empty if there is
    not for each a place where its own is the nearest."""
    from matplotlib.path import Path

    frame, light = axes.get_window_extent(), _light(axes, drawing)
    # (how much light lies under a name: from sums over the picture)
    sums = np.pad(light.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)))
    cells = np.array(light.shape[::-1])
    limb = np.empty((0, 2))
    if drawing.place.shows_the_sun:
        limb = _along(axes.transData.transform(np.column_stack(drawing.place.limb())), frame, 3 * point)
    points = {i: [_along(path, frame, 3 * point) for path in paths] for i, paths in outlines.items()}
    in_view = lambda along: ((along > frame.min) & (along < frame.max)).all(axis=1).any()
    # The largest contour of each that is in the view: its name stands beside that
    wide = {
        i: max((np.ptp(path, axis=0).prod(), k) for k, path in enumerate(paths) if in_view(points[i][k]))
        for i, paths in outlines.items()
        if any(map(in_view, points[i]))
    }
    placed, found = list(taken), {}
    # How far a name is from the other contours and from its own, and whether it
    # is outside its source: less and less is asked, always that its own is the nearest
    for others, mine, outside in ((6, 2, True), (3, 2, False), (2, 0, False)):
        for i in sorted(wide, key=wide.get, reverse=True):
            if i in found:
                continue
            own = wide[i][1]
            line = points[i][own]
            line = line[:: -(-len(line) // 120)]
            away = line - outlines[i][own].mean(axis=0)
            away /= np.maximum(np.linalg.norm(away, axis=1), 1e-6)[:, None]
            half = sizes[i] / 2
            # (just clear of the line there, or a little nearer)
            clear = away * ((half + 4 * point) / np.maximum(np.abs(away), 1e-6)).min(axis=1)[:, None]
            ways = [clear, away * (half + 4 * point)]
            at = np.concatenate([line + side * way for way in ways for side in ((1,) if outside else (1, -1))])
            at = at[((at - half >= frame.min + 5 * point) & (at + half <= frame.max - 5 * point)).all(axis=1)]
            to_own = _gap(at, half, points[i][own])
            at, to_own = at[to_own > mine * point], to_own[to_own > mine * point]
            corners = at[:, None] + half * [(-1, -1), (0, -1), (1, -1), (-1, 1), (0, 1), (1, 1)]
            inside = lambda path: Path(path).contains_points(corners.reshape(-1, 2)).reshape(-1, 6).any(axis=1)
            nearest, covers = np.full(len(at), 1e9), np.zeros(len(at))
            for j, paths in outlines.items():
                for k, path in enumerate(paths):
                    if (j, k) != (i, own):
                        nearest = np.minimum(nearest, _gap(at, half, points[j][k]))
                        covers += inside(path)
            for along in lines:
                nearest = np.minimum(nearest, _gap(at, half, along))
            fits = nearest > np.maximum(others * point, to_own)
            for other, other_half in placed:
                nearest = np.minimum(nearest, (np.abs(at - other) - half - other_half).max(axis=1))
            fits &= nearest > others * point
            covers += 0.7 * (_gap(at, half, limb) < 3 * point)
            if outside:
                fits &= ~inside(outlines[i][own])
            if not fits.any():
                continue
            low, high = ((edge - frame.min) / frame.size * cells for edge in (at - half, at + half))
            (x0, y0), (x1, y1) = low.clip(0, cells - 1).astype(int).T, high.clip(0, cells - 1).astype(int).T + 1
            under = (sums[y1, x1] - sums[y0, x1] - sums[y1, x0] + sums[y0, x0]) / ((x1 - x0) * (y1 - y0))
            worth = np.minimum(nearest, 40 * point) - 30 * point * covers - 40 * point * under
            best = at[np.argmax(np.where(fits, worth, -np.inf))]
            found[i] = best
            placed.append((best, half))
    return found if len(found) == len(wide) else {}


def _along(path, frame, step):
    """Points about every ``step`` along the parts of a ``path`` near the ``frame``."""
    start, end = path[:-1], path[1:]
    near = ((np.maximum(start, end) > frame.min - 60) & (np.minimum(start, end) < frame.max + 60)).all(axis=1)
    start, way = start[near], (end - start)[near]
    long = np.linalg.norm(way, axis=1)
    count = np.maximum(1, np.ceil(long / step)).astype(int)
    which, first = np.repeat(np.arange(len(count)), count), np.cumsum(count) - count
    part = (np.arange(len(which)) - first[which]) / count[which]
    # (of vertices that lie closer some only)
    far = (np.cumsum(long) - long)[which] + part * long[which]
    return (start[which] + way[which] * part[:, None])[np.diff(np.floor(far / step), prepend=-1) > 0]


def _gap(at, half, points):
    """How far each of the boxes round ``at`` [n, 2], ``half`` its size to each
    side, is from the nearest of the ``points`` [m, 2]."""
    if not len(points):
        return np.full(len(at), 1e9)
    beyond = np.maximum(np.abs(at[:, None] - points[None]) - half, 0)
    return np.sqrt((beyond**2).sum(axis=-1).min(axis=1, initial=np.inf))


def _light(axes, drawing, size=200):
    """How bright the image shown is, 0 to 1: [row, column], small."""
    (x0, x1), (y0, y1) = axes.get_xlim(), axes.get_ylim()
    if drawing.paints:
        return drawing.pixels((x0, x1, y0, y1), (size, size))[..., :3].max(axis=-1) / 255
    light = np.zeros((size, size))
    image = axes.images[0] if axes.images else None
    if image is None or image.get_array().ndim != 2:
        return light
    # (contours alone, over an image that draws itself)
    rows, (left, right, bottom, top) = image.get_array(), image.get_extent()
    x = (np.linspace(x0, x1, size) - left) / (right - left) * rows.shape[1]
    y = (np.linspace(y0, y1, size) - bottom) / (top - bottom) * rows.shape[0]
    across, up = (np.flatnonzero((at >= 0) & (at < count)) for at, count in ((x, rows.shape[1]), (y, rows.shape[0])))
    if across.size and up.size:
        values = rows[np.ix_(y[up].astype(int), x[across].astype(int))]
        light[np.ix_(up, across)] = image.to_rgba(values)[..., :3].max(axis=-1)
    return light


# ----------------------------------------------------------------------- the key


class Key:
    """The key of a composite on the ``axes``: beside the image where the
    colorbar of an image is, or on it where there is no room. ``dark``: the
    theme of the axes round it; ``kelvin`` as of :func:`words`; ``size`` of its
    text in points; ``inside``: on the image in any case, as where it has a
    colorbar beside it.

    It stands in the first of four ways that leaves the image nearly its size
    (:meth:`fit`): whole; without the peaks; the names alone; the names on the
    image, in the quietest corner of the view (:meth:`settle`). In a pane so
    small that they would cover the picture, the colours of the frequencies are
    in one line from the lowest to the highest.

    From one image of a series to the next it says other numbers. For nothing to
    move with them it takes ``room`` for the widest there have been, those of the
    key before it (its ``taken``, () before the first; None: no more than it
    needs), and where the image leaves it that for those to come too (``others``:
    composite_words.as_in_others). It stays in the ``corner`` of the one before
    while no other is much quieter, with ``stays`` in any case."""

    def __init__(
        self, axes, drawing, dark=False, kelvin=False, size=SIZE, inside=False, room=None, corner=None, stays=False,
        others=(),
    ):
        self.axes, self.drawing, self.dark, self.size, self.inside = axes, drawing, dark, size, inside
        self.kelvin, self.corner, self.stays = kelvin, corner, stays
        facts = drawing.facts
        self.words = words(facts, kelvin)
        needs = [self._needs(self.words, room is not None)]
        if room is not None:
            # (and for what it says while the series is played, in the ranges of one image)
            played = facts._replace(composite=facts.composite._replace(held=drawing.ranges))
            needs += self._needs(words(played, kelvin), True), room
        self.taken = self.room = _widest(needs)
        if room is not None:
            self.room = _widest([self.taken, *(self._needs(words(other, kelvin), True) for other in others)])
        self.columns = 0  # of those beside the image: 3, 2 or 1, 0 where the names are on it
        self.below = False  # those are not beside the image, but under its axes
        self.apart = False  # and as wide as its figure lets it be, however wide the image is
        self.after = 0  # points: what stands between the image and them, as the colorbar of one under contours
        self.corners = _CORNERS  # of the image, where the names may stand
        self._artist = None

    def fit(self, left, right, bottom, top, still=False):
        """Stand beside the image if there is room between these margins of the
        axes (fractions of the figure, as subplots_adjust has them; ``right`` is
        that without a key), else on it. ``still``: only if there is as much room
        at both its sides that it stays where it is, as large as it is. Returns
        the margins left and right to set."""
        width, height = self.axes.figure.get_size_inches() * 72
        (x0, x1), (y0, y1) = self.axes.get_xlim(), self.axes.get_ylim()
        tall = (top - bottom) * height * abs((x1 - x0) / (y1 - y0))  # (as wide as the height lets the image be)
        self.columns = 0
        if not self.inside:
            enough = (1 if still else _ENOUGH) * min((right - left) * width, tall)
            for columns, room in product((3, 2, 1), (self.room, self.taken)):
                edge = 1 - (self.width(columns, room) + _EDGE) / width
                before = left + max(right - edge, 0) if still else left
                if min((edge - before) * width, tall) >= enough:
                    self.columns, self.room, left, right = columns, room, before, min(edge, right) if still else edge
                    break
        self.settle()
        return left, right

    def settle(self):
        """Draw it, on the image in the corner where it hides the least of the
        view as it is now."""
        self.remove()
        if self.columns:
            self._artist = self._under_the_axes() if self.below else self._beside(self.columns)
            return
        share = self._on_image(1)
        frequencies = self.drawing.facts.composite.kind == "frequencies" and len(self.words.layers) > 1
        if frequencies and share[0] * share[1] > _MOST_KEY:
            self.remove()
            share = self._on_image(0)
            if share[0] > 1:  # (nor is there room for that)
                self.remove()
                return
        if self.corner is None or not self.stays:
            self.corner = _quiet_corner(self._to_be_seen(), share, self.corners, self.corner)
        self._artist.loc = self._artist.codes[self.corner]

    @property
    def artists(self):
        """Its artist, in a list: none where there is no room for it."""
        return [] if self._artist is None else [self._artist]

    @property
    def beside(self):
        """Its artist while it stands beside the image, None while on it."""
        return self._artist if self.columns else None

    def needs_more_than(self, room, columns):
        """Whether with so many ``columns`` it is wider beside the image than one
        that took ``room``."""
        return bool(columns) and self._widths(columns)[1] > self._widths(columns, room)[1] + 1e-6

    def remove(self):
        if self._artist is not None:
            self._artist.remove()
            self._artist = None

    def stand(self, columns, below=False, after=0, apart=False):
        """Stand beside the image with so many ``columns``, whatever room there
        is, ``after`` so many points for what is there too, or whole ``below`` the
        axes; with 0 on the image. (For a page and for the frames of a video,
        which are laid out round it.) Below them it begins where the image does; or,
        ``apart``, as far to the left of that as it takes to be within the figure, with
        the rows of many images in two columns: the image is not made smaller for it."""
        self.columns, self.below, self.after, self.apart = columns, below, after, apart
        self.settle()

    def leave_out(self, told):
        """Do not say how the images are scaled where the text ``told`` does, which stands
        under a figure for several of them; with "" say it (again)."""
        words_ = words(self.drawing.facts, self.kelvin)
        if told and (words_.short in told or all(line in told for line in words_.foot)):
            words_ = words_._replace(short="")
        if words_ != self.words:
            self.words = words_
            self.taken = self.room = self._needs(words_)
            self.settle()

    @property
    def small_print(self):
        """How the lines under its colours are written, where it is not on the image."""
        return dict(color=_INKS[self.dark][1], fontsize=self.size - 0.5, linespacing=1.35)

    def width(self, columns, room=None):
        """How far beside the image it reaches with so many ``columns``, in points;
        ``room``: with that of another, which has the same rows."""
        return _GAP + self._widths(columns, room)[1]

    def _beside(self, columns):
        from matplotlib.offsetbox import AnnotationBbox

        box = self._box(columns, *_INKS[self.dark])
        return self._add(
            AnnotationBbox(box, (1, 1), xycoords="axes fraction", xybox=(self.after + _GAP, 0), boxcoords="offset points",
                           box_alignment=(0, 1), frameon=False, pad=0, annotation_clip=False)
        )

    def _under_the_axes(self):
        from matplotlib.offsetbox import AnnotationBbox

        axes = self.axes
        axes.apply_aspect()
        # (under the ticks and what is written there)
        low = axes.get_tightbbox(axes.figure.canvas.get_renderer()).y0 - axes.get_window_extent().y0
        at, box = 0, self._box(3, *_INKS[self.dark])
        if self.apart:
            page, scale = axes.figure.bbox, 72 / axes.figure.dpi
            wide = self.wide_below(page.width * scale)
            box = self._box_below(page.width * scale, max(wide, axes.bbox.width * scale))
            at = min(0, (page.x1 - axes.bbox.x0) * scale - _PAGE_EDGE - wide)
        made = self._add(
            AnnotationBbox(box, (0, 0), xycoords="axes fraction", xybox=(at, low * 72 / axes.figure.dpi - 8),
                           boxcoords="offset points", box_alignment=(0, 1), frameon=False, pad=0, annotation_clip=False)
        )
        made.set_in_layout(not self.apart)
        return made

    def _on_image(self, columns):
        """Put it there. Returns how much of the axes it takes, across and up,
        with the space to their edges."""
        from matplotlib.offsetbox import AnchoredOffsetbox

        self._artist = AnchoredOffsetbox(
            "upper right", child=self._box(columns, INK, INK_SOFT, INK_SOFT, small=True),
            pad=0.75, borderpad=0.9, prop=dict(size=self.size + 0.5),
        )
        self._artist.patch.set(facecolor=_GROUND, edgecolor="none", alpha=0.74)
        self._artist.patch.set_boxstyle("round", pad=0, rounding_size=0.45)
        self._add(self._artist)
        axes = self.axes.get_window_extent()
        box = self._artist.get_window_extent(self.axes.figure.canvas.get_renderer())
        return (axes.x1 - box.x0) / axes.width, (axes.y1 - box.y0) / axes.height

    def _add(self, artist):
        artist.set_zorder(12)
        artist.set_clip_on(False)
        return self.axes.add_artist(*_of_a_composite([artist]))

    def _to_be_seen(self):
        """[row, column] over the view, small: how bright it is, much more
        inside the contours, and most of all where the axes have a legend or
        the user has written on them."""
        from matplotlib.path import Path

        (x0, x1), (y0, y1) = self.axes.get_xlim(), self.axes.get_ylim()
        light = _light(self.axes, self.drawing)
        size = 40
        busy = light.reshape(size, len(light) // size, size, -1).mean(axis=(1, 3))
        middles = (np.arange(size) + 0.5) / size
        cells = np.stack(np.meshgrid(x0 + middles * (x1 - x0), y0 + middles * (y1 - y0)), axis=-1).reshape(-1, 2)
        for line in self.drawing.lines():
            for path in line.paths:
                path = path[np.isfinite(path).all(axis=1)][:: max(1, len(path) // 60)]
                busy[Path(path).contains_points(cells).reshape(size, size)] += _IN_LINES
        labels = (text for text in self.axes.texts if getattr(text, "_text_annotation", False))
        for written in filter(None, (self.axes.get_legend(), *labels)):
            box = written.get_window_extent(self.axes.figure.canvas.get_renderer()).get_points()
            (left, low), (right, high) = np.clip(self.axes.transAxes.inverted().transform(box), 0, 1) * size
            busy[int(low) : math.ceil(high), int(left) : math.ceil(right)] += _TAKEN
        return busy

    # --- its box

    def _rows(self, words_=None):
        """[(what makes its colours, "" for none, or None for a heading; [name, offset, value]; far)]"""
        words_ = words_ or self.words
        rows = [(self._picture_ramp(i), row[:3], row.far) for i, row in words_.pictures]
        if self._polarized():
            return rows  # (the patch says what colour and light are)
        if any(words_.heading):
            rows.append((None, (words_.heading[0], "", words_.heading[1]), False))
        return rows + [(self._layer_ramp(i), row[:3], False) for i, row in words_.layers]

    def _polarized(self):
        """Whether both Stokes I and V of an image are drawn."""
        facts = self.drawing.facts
        return facts.composite.kind == "polarization" and facts.coloured == [0, 1]

    def _layer_ramp(self, i):
        facts = self.drawing.facts
        if i not in facts.shown:
            return _NO_IMAGE_RAMP
        if facts.composite.kind == "polarization":
            return UNPOLARIZED if i == 0 else (MINUS, PLUS)
        if i in facts.unseen:
            return ""
        colour = facts.composite.layers[i].colour or UNPOLARIZED
        return at_its_brightest(colour) if i in facts.coloured else _Line(colour)

    def _picture_ramp(self, i):
        facts = self.drawing.facts
        if i not in facts.under:
            return _NO_IMAGE_RAMP
        top = facts.composite.pictures[i].top
        if facts.coloured:
            return "#" + 3 * f"{round(255 * top):02x}"
        return facts.pictures[i].colormap or "gray"

    def _needs(self, words_, any_digits=False):
        """The widths of what ``words_`` say, in points: of each of the three
        columns of the rows, of the lines under them, of the one line; with
        ``any_digits`` room for what they say of the other images of a series:
        numbers of as many digits, and that there is none."""
        rows, small = self._rows(words_), self.size - 0.5

        def wide(text, size, weight="normal"):
            return _width(re.sub(r"\d", _WIDEST_DIGIT, text) if any_digits else text, size, weight)

        # (sooner or later one of them has none)
        columns = self._columns(rows, wide, wide(NONE_THERE, self.size) if any_digits else 0.0)
        return *columns, max((wide(line, small) for line in words_.foot), default=0.0), wide(words_.short, small)

    def _columns(self, rows, wide=None, least=0.0):
        """The widths of the three columns of these ``rows``, in points, of the values
        at ``least`` that; ``wide`` measures a text."""
        wide, small = wide or _width, self.size - 0.5
        columns = [
            max((wide(texts[k], self.size, _WEIGHTS[k]) for ramp, texts, _ in rows if ramp is not None), default=0.0)
            for k in range(3)
        ]
        columns[2] = max(columns[2], least)
        for name, _, value in (texts for ramp, texts, _ in rows if ramp is None):
            # (a heading of the values may reach over the columns before them, up to one of the names)
            before = sum(w + _COLUMN_GAP for w in columns[:2] if w)
            columns[2] = max(columns[2], wide(value, small) + (wide(name, small) + _COLUMN_GAP if name else 0) - before)
        return columns

    def _widths(self, columns, room=None):
        """(of each column of the rows, of the whole box), in points: in its
        ``room``, or another."""
        room = room or self.room
        widths, foot = room[:columns], room[3 if columns == 3 else 4]
        return widths, max(_wide(widths) if self._rows() else 0, _PATCH[0] if self._polarized() else 0, foot)

    def _box(self, columns, ink, soft, warning, small=False, foot=None):
        """All of it, or with fewer ``columns``; with none the layers are the
        line of their colours, under the names of the pictures."""
        from matplotlib.offsetbox import VPacker

        rows, widths = [row for row in self._rows() if columns == 3 or row[0] is not None], self._widths(max(columns, 1))[0]
        if columns == 0:
            rows = rows[: len(self.words.pictures)]
            parts = [self._table(rows, widths, ink, soft, warning)] if rows else []
            return VPacker(children=[*parts, self._line_of_colours(ink)], align="left", pad=0, sep=6)
        parts = []
        if rows:
            parts.append(self._table(rows, widths, ink, soft, warning))
        if self._polarized():
            parts.append(_polarized_patch(self.drawing.facts.layers[1].range.high, ink, soft, self.size, small))
        foot = foot or (self.words.foot if columns == 3 else [self.words.short] if self.words.short else [])
        if foot and not (small and self._polarized()):  # (the small patch says it)
            parts.append(self._foot(foot, soft))
        return VPacker(children=parts, align="left", pad=0, sep=6)

    def _foot(self, lines, soft):
        """The ``lines`` under the rows, each as far from the last as the next is from it
        (the lines of one text are not: a "p" in one takes the next further down)."""
        from matplotlib.offsetbox import DrawingArea
        from matplotlib.text import Text

        size = self.size - 0.5
        step, own = 1.6 * size, 1.2 * size
        foot = DrawingArea(max(_width(line, size) for line in lines), (len(lines) - 1) * step + own)
        for number, line in enumerate(reversed(lines)):
            foot.add_artist(Text(0, number * step + 0.25 * size, line, color=soft, fontsize=size, va="baseline"))
        return foot

    def wide_below(self, room):
        """How wide it is under the axes, in points, where it may have so much ``room``."""
        parts = self._halves(room)
        if not parts:
            return self._widths(3)[1]
        pictures, *halves = parts
        rows = sum(_wide(self._columns(half)) for half in halves) + _HALVES_GAP
        return max(rows, _wide(self._columns(pictures)) if pictures else 0, self.room[3])

    def _halves(self, room):
        """(the rows of the pictures, the first half of those of the layers, the others),
        each half with the heading, where there are many and both have ``room`` beside
        each other; None: all are under each other."""
        rows, count = self._rows(), len(self.words.pictures)
        pictures, heading = rows[:count], [row for row in rows if row[0] is None]
        layers = [row for row in rows[count:] if row[0] is not None]
        if len(layers) < _MANY:
            return None
        middle = (len(layers) + 1) // 2
        halves = [*heading, *layers[:middle]], [*heading, *layers[middle:]]
        wide = sum(_wide(self._columns(half)) for half in halves) + _HALVES_GAP
        return (pictures, *halves) if wide <= room - 2 * _PAGE_EDGE else None

    def _box_below(self, room, across):
        """All of it, as wide as ``room`` points at most, and what is said under the rows
        on as few lines as it takes ``across``."""
        from matplotlib.offsetbox import HPacker, VPacker

        (ink, soft, warning), parts, foot = _INKS[self.dark], self._halves(room), []
        for said in self.words.foot:
            if foot and _width(f"{foot[-1]} · {said}", self.size - 0.5) <= across:
                foot[-1] += f" · {said}"
            else:
                foot.append(said)
        if not parts:
            return self._box(3, ink, soft, warning, foot=foot)
        pictures, *halves = [self._table(rows, self._columns(rows), ink, soft, warning) if rows else None for rows in parts]
        rows = HPacker(children=halves, align="top", pad=0, sep=_HALVES_GAP)
        parts = [pictures, rows, self._foot(foot, soft) if foot else None]
        return VPacker(children=[part for part in parts if part], align="left", pad=0, sep=6)

    def _line_of_colours(self, ink):
        """The colours of the layers side by side, as along an axis, with the
        lowest and the highest frequency at its ends."""
        from matplotlib.offsetbox import DrawingArea
        from matplotlib.patches import Rectangle
        from matplotlib.text import Text

        layers = self.words.layers[::-1]
        low, high = layers[0][1].name, layers[-1][1].name
        if low.split()[-1] == high.split()[-1]:
            low = low.rpartition(" ")[0] or low  # (the unit once)
        each, y, gap = min(6, _LINE / len(layers)), 0.81 * self.size, 5
        start = _width(low, self.size, _WEIGHTS[0]) + gap
        end = start + each * len(layers) - 1 + gap
        line = DrawingArea(end + _width(high, self.size, _WEIGHTS[0]), 2 * y)
        for k, (i, _row) in enumerate(layers):
            place = (start + k * each, y - _RAMP[1] / 2 - 0.5), each - 1, _RAMP[1]
            line.add_artist(Rectangle(*place, facecolor=str(self._layer_ramp(i)) or "none", edgecolor="none"))
        for x, name in ((0, low), (end, high)):
            style = dict(color=ink, fontproperties=_font(name, self.size, _WEIGHTS[0]), va="center_baseline")
            line.add_artist(Text(x, y, name, **style))
        return line

    def _table(self, rows, widths, ink, soft, warning):
        """The ``rows``, each of an image: its colours, its name, when it was taken, its
        peak; or as many of these columns as have ``widths``."""
        from matplotlib.offsetbox import DrawingArea
        from matplotlib.text import Text

        size, line = self.size, 1.62 * self.size
        table = DrawingArea(_wide(widths), len(rows) * line)
        for number, (ramp, texts, far) in enumerate(rows):
            y, x = (len(rows) - number - 0.5) * line, _RAMP[0] + 8
            if ramp:
                table.add_artist(_ramp(table, ramp, y))
            for k, (text, width) in enumerate(zip(texts, widths)):
                if text:
                    # (names from the left, figures to the right)
                    at, side = (x, "left") if k == 0 else (x + width, "right")
                    colour = soft if ramp in (None, "", _NO_IMAGE_RAMP) else (warning if far else soft) if k == 1 else ink
                    font = _font(text, size - (ramp is None) * 0.5, _WEIGHTS[k])
                    style = dict(color=colour, fontproperties=font, ha=side, va="center_baseline")
                    table.add_artist(Text(at, y, text, **style))
                x += width + _COLUMN_GAP if width else 0
        return table


_RAMP = 24, 7  # points: the bar of an image's colours
_LINE = 48  # and the most that a line of many images' colours is long
_COLUMN_GAP = 11
_HALVES_GAP = 18  # and between the two halves of the rows of many images
_MANY = 5  # so many are in two halves under a narrow image
_PAGE_EDGE = 2  # points: that keeps from the edge of its figure
_WEIGHTS = "medium", "normal", "normal"  # of the names, the offsets, the values
_WIDEST_DIGIT = "4"  # in the application's font
_PATCH = 134, 34  # points: that of Stokes V and I


def _wide(columns):
    """How wide the rows of a key with these ``columns`` are, in points."""
    return _RAMP[0] + 8 + sum(width + _COLUMN_GAP for width in columns if width) - _COLUMN_GAP


def _widest(needs):
    """The widths of what every one of the ``needs`` has room in."""
    return tuple(map(max, zip_longest(*needs, fillvalue=0.0)))


def _width(text, size, weight="normal"):
    """How wide a ``text`` is, in points."""
    from matplotlib import rcParams

    return _measured(text, size, weight, tuple(rcParams["font.family"])) if text else 0.0


@lru_cache(maxsize=4096)
def _measured(text, size, weight, _family):
    from matplotlib.textpath import text_to_path

    return text_to_path.get_text_width_height_descent(text, _font(text, size, weight), False)[0]


def _font(text, size, weight="normal"):
    """The font of a ``text``: the plots' own. The medium weight is asked of its
    first family alone, as Matplotlib logs a warning for every one without it."""
    from matplotlib import rcParams
    from matplotlib.font_manager import FontProperties

    family = rcParams["font.family"][0]
    if weight == "medium" and _characters_of_medium(family).issuperset(map(ord, text)):
        return FontProperties(family=family, size=size, weight=weight)
    return FontProperties(size=size)


@lru_cache(maxsize=4)
def _characters_of_medium(family):
    """What can be written in the medium weight of a font ``family``: nothing if it has none."""
    from matplotlib.font_manager import FontProperties, findfont, fontManager, get_font

    if not any(font.name == family and font.weight == 500 for font in fontManager.ttflist):
        return frozenset()
    return frozenset(get_font(findfont(FontProperties(family=family, weight=500))).get_charmap())


def _ramp(area, colour, y):
    """The colours of an image from its faintest to its brightest: from black
    to ``colour`` ("#rrggbb"), or a colormap; of one with a sign from the first
    of two such colours through black to the second. Of one that has contours
    alone (a _Line) a piece of them."""
    from matplotlib.colors import to_rgb

    from .colormaps import named_or_grey

    t = np.linspace(0, 1, 64)
    if isinstance(colour, _Line):
        return _line(colour, y - 0.5)
    if isinstance(colour, tuple):
        below, above = map(to_rgb, colour)
        rgb = np.maximum(1 - 2 * t, 0)[:, None] * below + np.maximum(2 * t - 1, 0)[:, None] * above
    elif colour.startswith("#"):
        rgb = t[:, None] * to_rgb(colour)
    else:
        rgb = named_or_grey(colour)(t)[:, :3]
    return _small_image(area, (0, y - _RAMP[1] / 2 - 0.5, _RAMP[0], _RAMP[1]), np.broadcast_to(rgb, (2, 64, 3)))


class _Line(str):
    """The colour ("#rrggbb") of an image of which only contours are drawn."""


def _line(colour, y):
    from matplotlib.lines import Line2D
    from matplotlib.patheffects import Normal, Stroke

    line = Line2D((1, _RAMP[0] - 1), (y, y), color=str(colour), linewidth=1.8, solid_capstyle="round")
    line.set_path_effects([Stroke(linewidth=1.8 * CASING, foreground="black", alpha=CASING_ALPHA), Normal()])
    return line


def _small_image(area, place, rgb):
    """An image in a box of the key: ``place`` is (left, bottom, width, height) in points."""
    from matplotlib.image import BboxImage
    from matplotlib.transforms import Bbox, TransformedBbox

    box = TransformedBbox(Bbox.from_bounds(*place), area.get_transform())
    image = BboxImage(box, interpolation="bilinear", origin="lower")
    image.set_data(rgb)
    return image


def _polarized_patch(full, ink, soft, size, small):
    """What the colours of Stokes I and V say: V/I from left to right, I upwards."""
    from matplotlib.offsetbox import DrawingArea
    from matplotlib.text import Text

    width, height = (96, 20) if small else (_PATCH[0] - 4, _PATCH[1])
    light, part = np.meshgrid(np.linspace(0, 1, 48), np.linspace(-full, full, 129), indexing="ij")
    values = [light.astype(np.float32), (light * part).astype(np.float32)]
    colours = mix(values, Signed(Table(0, 1, UNPOLARIZED), (0, 0), full), threads=False)
    area = DrawingArea(width + 4, height + 38)
    area.add_artist(_small_image(area, (0, 26, width, height), colours[..., :3]))
    middle, end = width / 2, f"{short_number(100 * full)}%"
    for x, y, text, colour, side in (
        (middle, height + 30, "V/I, light is I" if small else "V/I", soft, "center"),
        (0, 16, f"−{end}", ink, "left"),
        (middle, 16, "0", ink, "center"),
        (width, 16, f"+{end}", ink, "right"),
        (0, 5, "V < 0", soft, "left"),
        (width, 5, "V > 0", soft, "right"),
    ):
        area.add_artist(Text(x, y, text, color=colour, fontsize=size - (colour == soft) * 0.5, ha=side, va="baseline"))
    return area


def _quiet_corner(busy, share, corners, before=None):
    """The one of the ``corners`` of the view where a key that takes the
    ``share`` (across, up) of it hides the least of what is ``busy``, or that
    where it was ``before`` if it hides little more there. (To the beams at the
    lower left a wide one at the lower right would reach.)"""
    size = len(busy)
    across, up = (min(size, max(1, round(size * part))) for part in share)
    hides = {
        "upper right": busy[-up:, -across:].mean(),
        "upper left": busy[-up:, :across].mean() * 1.02 + 1e-3,
        "lower right": busy[:up, -across:].mean() * 1.05 + 2e-3 if share[0] < 0.55 else math.inf,
    }
    best = min(corners, key=hides.get)
    return before if before in corners and hides[before] < hides[best] + _LITTLE else best
