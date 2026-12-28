"""
What is drawn of the Sun's geometry over an image, as Matplotlib artists: the
solar grid with its labels, the scale bar with its compass, the plasma levels
with their names.

All of them go by what is on screen: where the view is and how large the Sun
is in it. They find that out when they are drawn, so that a zoom, a smaller
pane or a file of another resolution needs nothing more.

Nothing is written on a place that is taken: by a beam, a legend, a key or a
text on the image or any artist of the axes marked ``_keep_clear`` (the beams
of a composite are); then the scale bar finds its place, then the names of the
plasma levels, then those of the grid.

No Qt here: the frames of videos are drawn with them in worker processes.
"""

import math
from functools import lru_cache
from itertools import permutations
from typing import NamedTuple

import numpy as np
from matplotlib.artist import Artist
from matplotlib.backends.backend_agg import RendererAgg
from matplotlib.collections import LineCollection
from matplotlib.colors import to_rgba
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties
from matplotlib.legend import Legend
from matplotlib.lines import Line2D
from matplotlib.offsetbox import AnchoredOffsetbox
from matplotlib.patches import Circle, Ellipse, PathPatch
from matplotlib.path import Path
from matplotlib.patheffects import AbstractPathEffect, Normal, SimpleLineShadow, withStroke
from matplotlib.text import Text
from matplotlib.transforms import IdentityTransform

from ..coordinates.sun_globe import EQUATOR, R_SUN_M, from_observer, globe_grid, latitude_name, longitude_name
from .plasma import HARMONICS, emission_height

LABEL_PT = 7.5  # the size of what is written on the image
CASING = 0.72  # how wide the casing of a line is at each side, in points: a pixel of the window


def _over(colors, ground):
    """``colors`` (..., 4) laid over the ``ground`` (..., 3)."""
    alpha = colors[..., 3:]
    return colors[..., :3] * alpha + ground * (1 - alpha)


def _luminance(color):
    return np.dot(color[:3], (0.2126, 0.7152, 0.0722))


def outline_of(color):
    """Black or white, whichever a line in ``color`` stands out against."""
    return "black" if _luminance(to_rgba(color)) > 0.4 else "white"


def ground_at(ax, points):
    """The colours (n, 3) of what is under the ``points`` (n, 2) of ``ax``,
    in its own coordinates: its images, and the plot's ground where they are
    not or have no value."""
    ground = np.ones((len(points), 3))
    for behind in (ax.figure.get_facecolor(), ax.get_facecolor()):
        ground = _over(np.array(to_rgba(behind)), ground)
    for image in ax.images:
        # (a composite is on the screen in its image's place: composite_look.draw_as)
        composite = image.seen_instead() if hasattr(image, "seen_instead") else None
        values, (left, right, bottom, top) = composite or (image.get_array(), image.get_extent())
        column = np.floor((points[:, 0] - left) / (right - left) * values.shape[1])
        row = np.floor((points[:, 1] - bottom) / (top - bottom) * values.shape[0])
        on = (column >= 0) & (column < values.shape[1]) & (row >= 0) & (row < values.shape[0])
        there = values[row[on].astype(int), column[on].astype(int)]
        if values.ndim == 2:
            there = image.to_rgba(there)
        elif there.dtype == np.uint8:
            there = there / 255
        ground[on] = _over(there, ground[on]) if there.shape[1] == 4 else there
    return ground


def _halo(color, width, alpha=0.55):
    return [withStroke(linewidth=width, foreground=outline_of(color), alpha=alpha)]


def casing(color, width, alpha):
    """Path effects: a line in ``color``, ``width`` points wide, has a thin dark
    one along both sides (a dark line a light one), so that it is seen on every
    colormap."""
    return _halo(color, width + 2 * CASING, alpha)


def shade(color, alpha):
    """The same for a line one sees through, which would be darkened by what is
    under it: a thin dark one along one side."""
    return [SimpleLineShadow(offset=(CASING, -CASING), shadow_color=outline_of(color), alpha=alpha), Normal()]


class _Kept(AbstractPathEffect):
    """Keeps the outline of a text that is drawn, in place of drawing it."""

    outline = None

    def draw_path(self, renderer, gc, tpath, affine, rgbFace):
        self.outline = affine.transform_path(tpath)


class _Word(NamedTuple):
    """How large a text is, in pixels, and its outline about its middle."""

    width: float
    height: float
    outline: Path


@lru_cache(maxsize=1000)
def _word(text, font, pt):
    """The :class:`_Word` of ``text`` in the ``font`` (FontProperties) where a
    point is ``pt`` pixels. Kept, as making it takes longer than drawing it."""
    kept, renderer = _Kept(), RendererAgg(1, 1, 72 * pt)
    words = Text(
        0, 0, text, fontproperties=font, ha="center", va="center", transform=IdentityTransform(), path_effects=[kept]
    )
    words.set_figure(Figure(dpi=72 * pt))
    words.draw(renderer)
    box = words.get_window_extent(renderer)
    return _Word(box.width, box.height, kept.outline)


def _in_the_way(artist):
    """Whether nothing is to be written on ``artist``: a beam (the ellipses
    the user drew are marked), a legend, a key, a text, or what is marked to be
    kept clear."""
    if getattr(artist, "_keep_clear", False) or isinstance(artist, (Legend, AnchoredOffsetbox)):
        return True
    if isinstance(artist, Text):
        return bool(artist.get_text())
    beam = isinstance(artist, Ellipse) and not isinstance(artist, Circle)
    return beam and not getattr(artist, "_shape_annotation", False)


def boxes_in_the_way(ax, renderer):
    """The boxes (x0, y0, x1, y1) on screen of all that is in the way on ``ax``."""
    artists = (*ax.patches, *ax.lines, *ax.texts, *ax.artists, ax.get_legend())
    return [
        tuple(artist.get_window_extent(renderer).extents)
        for artist in artists
        if artist is not None and artist.get_visible() and _in_the_way(artist)
    ]


def _is_clear(box, taken):
    """Whether ``box`` (x0, y0, x1, y1) overlaps none of those ``taken``."""
    x0, y0, x1, y1 = box
    return all(x1 <= a or x0 >= c or y1 <= b or y0 >= d for a, b, c, d in taken)


def _are_clear(boxes, taken):
    """Which of the ``boxes`` (n, 4) overlap none of those ``taken``."""
    x0, y0, x1, y1 = boxes.T
    clear = np.ones(len(boxes), dtype=bool)
    for a, b, c, d in taken:
        clear &= (x1 <= a) | (x0 >= c) | (y1 <= b) | (y0 >= d)
    return clear


def how_far(drawn, x, y, transform=None, filled=False):
    """How far on screen (x, y) is from the lines of ``drawn``: an artist of one
    path, or a Path that ``transform`` puts there. Of one that is ``filled``
    all within is no distance away."""
    path, transform = (drawn, transform) if transform is not None else (drawn.get_path(), drawn.get_transform())
    if filled and path.contains_point((x, y), transform):
        return 0.0
    lines = path.to_polygons(transform, closed_only=False)
    if not lines:
        return math.inf
    # (all at once: the contours of a noisy image are of some ten thousand lines)
    points = np.concatenate(lines) - (x, y)
    of_one = np.ones(len(points) - 1, dtype=bool)
    of_one[np.cumsum([len(line) for line in lines[:-1]], dtype=int) - 1] = False
    start, along = points[:-1][of_one], np.diff(points, axis=0)[of_one]
    at = np.clip(-(start * along).sum(axis=1) / np.maximum((along**2).sum(axis=1), 1e-12), 0, 1)
    return float(np.hypot(*(start + at[:, None] * along).T).min(initial=math.inf))


class OnScreen(Artist):
    """An artist that puts lines and words where they belong on screen, in
    pixels of what it is drawn to. Where that is, ``_settle`` says; it is
    asked again only for another view or size, or with other places taken."""

    zorder = 2
    turn = 0  # the lower ones find their places first
    LETTERS_PT = LABEL_PT

    _settled_for = None  # (what for, the answer)

    def on(self, ax):
        """This artist, on ``ax``: it leaves the figure's margins as they are."""
        self.set_in_layout(False)
        return ax.add_artist(self)

    def _settle(self, renderer, taken):
        """Where everything goes, clear of the boxes ``taken``."""
        raise NotImplementedError

    def _takes(self, settled):
        """The boxes of what it writes, by what ``_settle`` gave."""
        raise NotImplementedError

    def _settled(self, renderer):
        """What ``_settle`` gives for the view as it is now, clear of what is
        in the way on the axes and of its own kind that come before it."""
        ax = self.axes
        view = renderer.points_to_pixels(1.0), ax.bbox.bounds, ax.get_xlim(), ax.get_ylim()
        taken = boxes_in_the_way(ax, renderer)
        kind = [each for each in ax.artists if isinstance(each, OnScreen) and each.get_visible()]
        before = sorted((each for each in kind if each.turn < self.turn), key=lambda each: each.turn)
        for each in (*before, self):
            if each._settled_for is None or each._settled_for[0] != (view, taken):
                each._settled_for = (view, taken), each._settle(renderer, taken)
            taken = taken + each._takes(each._settled_for[1])
        return self._settled_for[1]

    def boxes(self, renderer):
        """The boxes (x0, y0, x1, y1) on screen of what it writes."""
        return self._takes(self._settled(renderer))

    def about(self, x, y, near):
        """What a tooltip says at (x, y) on screen, if this is drawn there, up to
        ``near`` pixels away; "" elsewhere."""
        return self._about(self._settled_for[1], x, y, near) if self.get_visible() and self._settled_for else ""

    def _about(self, settled, x, y, near):
        raise NotImplementedError

    def _written(self, words, pt, color, halo, alpha=None):
        """An artist that writes the ``words`` [(what, x, y), ...], each with
        its middle there on screen: all at once, as one by one they take
        several times as long. ``pt`` is a point in pixels."""
        outlines = [word.outline for word in self._outlined([text for text, _x, _y in words], pt)]
        path = Path.make_compound_path(*(
            Path(outline.vertices + (x, y), outline.codes) for outline, (_text, x, y) in zip(outlines, words)
        ))
        written = PathPatch(
            path, facecolor=color, alpha=alpha, linewidth=0, joinstyle="round", path_effects=halo,
            transform=IdentityTransform(),
        )
        written.set_figure(self.figure)
        written.set_clip_box(self.axes.bbox)
        return written

    def _outlined(self, texts, pt):
        """The :class:`_Word` of each of the ``texts`` in this artist's letters."""
        font = FontProperties(size=self.LETTERS_PT)
        return [_word(text, font, pt) for text in texts]

    def _sizes_of(self, texts, pt):
        """The width and the height on screen of each of the ``texts``, (n, 2)."""
        return np.array([(word.width, word.height) for word in self._outlined(texts, pt)])

    def _draw_line(self, renderer, xs, ys, **style):
        line = Line2D(xs, ys, transform=IdentityTransform(), **style)
        line.set_figure(self.figure)
        line.draw(renderer)


def _all_but(view, boxes):
    """The ``view`` (a Bbox) without the ``boxes`` (x0, y0, x1, y1) in it, as
    a path to clip to."""
    x0, y0, x1, y1 = view.extents
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    for a, b, c, d in boxes:  # (the other way round: they are holes)
        corners += [(a, b), (a, d), (c, d), (c, b), (a, b)]
    return Path(corners, [Path.MOVETO, Path.LINETO, Path.LINETO, Path.LINETO, Path.CLOSEPOLY] * (len(boxes) + 1))


class _NamesOf(Artist):
    """The names of a NamedLines artist, which are drawn later than it."""

    zorder = 4  # (over the contours, a composite's too: a line through a name makes it hard to read)
    _solar_disk = True  # (see NamedLines)

    def __init__(self, lines):
        super().__init__()
        self._lines = lines
        self.set_in_layout(False)

    def draw(self, renderer):
        lines = self._lines
        if lines.get_visible():
            # (the lines were drawn just before it, and have found the places)
            *_found, written = lines._settled_for[1] if lines._settled_for else lines._settled(renderer)
            written.draw(renderer)


class NamedLines(OnScreen):
    """Lines that have names, and are open where one stands on them."""

    zorder = 1.5  # (under the contours, which are of the data)
    _solar_disk = True  # (they lie where the image has the Sun: core/curtain.py)

    def __init__(self, style):
        """``style`` has their "color" and "alpha", and how strong the "shade"
        of the lines is, if they have one."""
        super().__init__()
        self._names = _NamesOf(self)
        self._shade = shade(style["color"], style["shade"]) if style.get("shade") else None
        if self._shade:
            self.zorder = 1.4  # (on the screen under the coordinate grid, as in the pictures that pass there)
        self._look = style["color"], _halo(style["color"], 1.6, 0.75), min(1.0, style["alpha"] + 0.35)

    def on(self, ax):
        ax.add_artist(self._names)
        return super().on(ax)

    def remove(self):
        self._names.remove()
        super().remove()

    def _find(self, renderer, taken):
        """(The lines, the names [(what, x, y), ...] with their middles, the
        boxes of these), clear of ``taken``."""
        raise NotImplementedError

    def _settle(self, renderer, taken):
        lines, names, boxes = self._find(renderer, taken)
        around = _all_but(self.axes.bbox, boxes)
        for line in lines:
            line.set_clip_path(around, IdentityTransform())
            if self._shade:
                line.set_path_effects(self._shade)
        return lines, names, boxes, self._written(names, renderer.points_to_pixels(1.0), *self._look)

    def _takes(self, settled):
        return settled[2]

    def draw(self, renderer):
        if self.get_visible():
            for line in self._settled(renderer)[0]:
                line.draw(renderer)

    def draw_named(self, renderer, above):
        """Draw the lines, and their names with the renderer ``above``, which
        may be the same."""
        self.draw(renderer)
        self._names.draw(above)


# ------------------------------------------------------------- the solar grid
# How far apart the lines are, in degrees, where that is left to the grid: by
# the disk's radius on screen, up to so many points
AUTO_SPACING = ((60, 30), (250, 15), (1200, 10), (math.inf, 5))
# The least radius, in points, of a disk with labels on it
LEAST_LABELLED = 45


class SunGrid(NamedLines):
    """Lines of heliographic longitude and latitude on the Sun's disk, and
    its limb. Each line has its name on it, halfway between two lines that
    cross it: those of the meridians in a row and those of the parallels in a
    column, as near to the middle of what is in view as can be. A name whose
    place is taken, or out of view, stands at the next along its line."""

    turn = 2

    def __init__(self, globe, place, style, zero=0.0, limb=True):
        """``globe`` is a sun_globe.Globe and ``place`` gives the pixels of
        its points on the image; ``style`` is as DEFAULT_SUN_GRID_STYLE of
        plot_style, and ``zero`` as in sun_globe.globe_grid."""
        super().__init__(style)
        self._globe, self._place, self._zero = globe, place, zero
        self._style, self._limb = style, limb
        self._grids = {}  # by their spacing: (GlobeGrid, its LineCollection, the pixels of its places)

    def marks(self):
        """The pixels on the image of three points of the globe, seen or not,
        that turn with the grid: where they are the same, so is the grid."""
        return self._place(from_observer(self._globe, np.subtract([0, 90, 0], self._zero), [0, 0, 90]))

    def _grid(self, spacing):
        if spacing not in self._grids:
            grid = globe_grid(self._globe, spacing, self._zero)
            lines = [*grid.lines, *([grid.limb] if self._limb else [])]
            ends = np.cumsum([len(line) for line in lines])[:-1]
            width = self._style["linewidth"]
            drawn = LineCollection(
                np.split(self._place(np.concatenate(lines)), ends),
                colors=self._style["color"],
                linewidths=[width] * len(grid.lines) + [1.5 * width],
                alpha=self._style["alpha"],
                transform=self.axes.transData,
            )
            drawn.set_figure(self.figure)
            self._grids[spacing] = grid, drawn, self._place(grid.lon_places), self._place(grid.lat_places)
        return self._grids[spacing]

    def _on_screen(self, pixels):
        """``pixels`` (..., 2) of the image where they are on screen."""
        return self.axes.transData.transform(pixels.reshape(-1, 2)).reshape(pixels.shape)

    def _find(self, renderer, taken):
        ends = np.array([[self._globe.distance, 0.0, 0.0], [self._globe.distance, 0.0, 1.0]])
        centre, pole = self._on_screen(self._place(ends))
        radius = math.hypot(*(pole - centre))
        points = radius / renderer.points_to_pixels(1.0)
        if not math.isfinite(points):
            return [], [], []
        spacing = self._style["spacing"]
        if spacing == "auto":
            spacing = next(apart for most, apart in AUTO_SPACING if points <= most)
        grid, lines, *places = self._grid(spacing)
        names, boxes = [], list(taken)
        if self._style["labels"] and points >= LEAST_LABELLED:
            carrington = self._style["frame"] == "carrington"
            lons = [longitude_name(lon, carrington) for lon in grid.lons]
            lats = [latitude_name(lat) for lat in grid.lats]
            places = [self._on_screen(pixels) for pixels in places]
            view = self.axes.bbox
            seen = [at[((at > view.min) & (at < view.max)).all(axis=-1)] for at in places]
            if any(map(len, seen)):
                middle = np.concatenate(seen).mean(axis=0)
                for at, values, words in zip(places, (grid.lons, grid.lats), (lons, lats)):
                    names += self._name(renderer, at, np.array(values), words, spacing, middle, (centre, radius), boxes)
        return [lines], names, boxes[len(taken):]

    def _about(self, settled, x, y, near):
        for drawn in settled[0]:
            if min(how_far(path, x, y, drawn.get_transform()) for path in drawn.get_paths()) <= near:
                spacing = next(apart for apart, (_grid, lines, *_places) in self._grids.items() if lines is drawn)
                if self._style["frame"] == "carrington":
                    zero = "These longitudes (Carrington) turn with the Sun"
                else:
                    zero = "Longitude 0° faces the Earth (Stonyhurst)"
                return f"Solar grid: longitude and latitude on the Sun, {spacing}° apart\n\n{zero}"
        return ""

    def _name(self, renderer, at, values, words, spacing, middle, disk, boxes):
        """The ``words`` of the lines at the ``values``, each at one of the
        places ``at`` (line, place, 2; four from one crossing line to the next)
        of its line on screen; ``boxes`` are taken, and get theirs. All of the
        lines have a name if there is room, or every second, third... of them,
        at round degrees."""
        view, pt = self.axes.bbox, renderer.points_to_pixels(1.0)
        sizes = self._sizes_of(words, pt) + 3 * pt
        # (Half of the room each has, wherever on its line. All have the widest's,
        # for even rows, but the equator's long name: that does not thin out the rest)
        usual = sizes[[word != EQUATOR for word in words]].max(axis=0)
        half = np.maximum(sizes, usual)[:, None] / 2
        away = np.hypot(*np.moveaxis(at - middle, -1, 0))
        in_view = ((at - half >= view.min) & (at + half <= view.max)).all(axis=-1)
        in_view[:, ::4] = False  # (the crossings)
        if not in_view.any():
            return []
        order = np.arange(at.shape[1])
        halfway = order % 4 == 2
        good = in_view & halfway if in_view[:, halfway].any() else in_view
        row = np.where(good, away, np.inf).min(axis=0).argmin()
        order = order[np.lexsort((np.abs(order - row), ~halfway))]
        steps = (np.abs(np.diff(at[:, row], axis=0)) / (half[1:] + half[:-1])[:, 0]).max(axis=-1)
        widest = np.nanmax(steps) if np.isfinite(steps).any() else 1.0
        every = next((n for n in (1, 2, 3) if n * widest >= 1), 6)

        # A name has room where the disk's edge and the next lines are clear
        # of it, and on one side at least the next name, too. (Halfway between
        # them the lines that cross its own are as far as they can be.)
        centre, radius = disk
        has_room = np.hypot(*np.moveaxis(np.abs(at - centre) + half, -1, 0)) < radius
        if every == 1:
            apart = np.abs(np.diff(at, axis=0))  # (NaN beside a line that is not seen there)
            has_room[1:] &= ~(apart < half[1:]).all(axis=-1)
            has_room[:-1] &= ~(apart < half[:-1]).all(axis=-1)
        roomy = (np.abs(at[every:] - at[:-every]) >= half[every:] + half[:-every]).any(axis=-1)
        beside = np.zeros_like(has_room)
        beside[every:] |= roomy
        beside[:-every] |= roomy
        has_room &= beside
        for q in (1, 3):
            for crossing in (at[:, :-1:4], at[:, 4::4]):
                in_view[:, q::4] &= ~(np.abs(at[:, q::4] - crossing) < half).all(axis=-1)

        names, fits = [], has_room & in_view
        for i in np.argsort(away[:, row]):
            if values[i] % (every * spacing) or in_view[i, row] and not has_room[i, row]:
                continue  # (they crowd at the disk's edge: the lines beside it say enough)
            width, height = sizes[i].tolist()
            for x, y in at[i, order[fits[i, order]]].tolist():
                box = x - width / 2, y - height / 2, x + width / 2, y + height / 2
                if _is_clear(box, boxes):
                    boxes.append(box)
                    names.append((words[i], x, y))
                    break
        return names


# ------------------------------------------- the scale bar and its compass
ARC = "arc"
RADII = "radii"
MEGAMETRES = "mm"


def _round_below(most):
    """The largest of 1, 2, 5, 10, 20... (0.5, 0.2...) that is not above ``most``."""
    power = 10.0 ** math.floor(math.log10(most))
    return next(n for n in (5, 2, 1) if n * power <= most * (1 + 1e-9)) * power


def _number(value):
    return f"{value:,.0f}" if value >= 1 else f"{value:g}"


def round_length(most, unit, radius=None):
    """The longest round length on the sky up to ``most`` (degrees) in
    ``unit`` (ARC, RADII or MEGAMETRES; None: solar radii from 1 on, else
    minutes or seconds of arc): (degrees, "10 arcmin"). ``radius`` is the
    Sun's, in degrees; without one there are only minutes and seconds."""
    if radius and unit is None and most >= radius:
        unit = RADII
    if radius and unit == RADII:
        radii = _round_below(most / radius)
        return radii * radius, f"{_number(radii)} R☉"
    if radius and unit == MEGAMETRES:
        per_degree = R_SUN_M / 1e6 / radius
        length = _round_below(most * per_degree)
        return length / per_degree, f"{_number(length)} Mm"
    if most >= 1:
        length = _round_below(most)
        return length, f"{_number(length)}°"
    arcsec = most * 3600
    if arcsec >= 300:
        minutes = max(n for n in (5, 10, 20, 30) if n * 60 <= arcsec)
        return minutes / 60, f"{minutes} arcmin"
    length = _round_below(arcsec)
    return length / 3600, f"{_number(length)} arcsec"


class ScaleBar(OnScreen):
    """A bar of a round length on the sky in a corner of the view, and a
    compass over it with the sky's north and east at the middle of the view."""

    zorder = 6
    # Of the view's width, at most; between it and the corner, as the beam's
    LONGEST = 0.22
    MARGIN = 0.05
    LETTERS_PT = LABEL_PT + 1
    GAP_PT = 3

    def __init__(self, degrees, compass, style, radius=None, axis=None):
        """``degrees`` a pixel is wide; ``compass(x, y)`` gives the directions
        (dx, dy) of north and east at a pixel, on the image; ``style`` is as
        DEFAULT_SCALE_BAR_STYLE of plot_style; ``radius`` is the Sun's in
        degrees and ``axis`` the direction of its north, if known."""
        super().__init__()
        self._degrees, self._compass = degrees, compass
        self._radius, self._axis = radius, axis
        self._unit = None if style["unit"] == "auto" else style["unit"]
        self._corner = style["corner"]
        self._with_compass = style["compass"]
        self._color = style["color"]

    def _inks(self, boxes):
        """The colour to draw in over each of the ``boxes`` on screen: one for
        all of them, unless what they are over is as different as an image and
        the plot's ground beside it."""
        if self._color != "auto":
            return [self._color] * len(boxes)
        within = np.stack(np.meshgrid(np.linspace(0, 1, 7), np.linspace(0, 1, 7)), axis=-1).reshape(-1, 2)
        points = np.concatenate([(x0, y0) + within * (x1 - x0, y1 - y0) for x0, y0, x1, y1 in boxes])
        ground = ground_at(self.axes, self.axes.transData.inverted().transform(points))
        light = [_luminance(each.mean(axis=0)) for each in np.split(ground, len(boxes))]
        if max(light) - min(light) < 0.25:
            light = [sum(light) / len(light)] * len(light)
        # (white unless what is there is bright: with its outline it is seen
        # on half tones too, and does not change from frame to frame there)
        return ["black" if each > 0.6 else "white" for each in light]

    def _line(self, renderer, xs, ys, ink, width, **more):
        self._draw_line(
            renderer, xs, ys, color=ink, linewidth=width, path_effects=_halo(ink, width + 1.4), **more
        )

    def _place(self, renderer, width, height, taken):
        """The lower left corner of the ``width`` x ``height`` that is drawn,
        and whether that is clear of what is there: in its corner of the view,
        or as near to that as is clear."""
        view = self.axes.bbox
        up, right = self._corner.startswith("upper"), self._corner.endswith("right")
        margin = self.MARGIN * view.width, self.MARGIN * view.height
        x = view.x1 - margin[0] - width if right else view.x0 + margin[0]
        y = view.y1 - margin[1] - height if up else view.y0 + margin[1]
        gap = renderer.points_to_pixels(6.0)
        beside = [x, *(x0 - gap - width if right else x1 + gap for x0, _y0, x1, _y1 in taken)]
        above = [y, *(y0 - gap - height if up else y1 + gap for _x0, y0, _x1, y1 in taken)]
        near = gap - 0.01  # (so far from the next is far enough)
        for _away, a, b in sorted((abs(a - x) + abs(b - y), a, b) for a in beside for b in above):
            inside = view.x0 <= a and a + width <= view.x1 and view.y0 <= b and b + height <= view.y1
            if inside and _is_clear((a - near, b - near, a + width + near, b + height + near), taken):
                return (a, b), True
        return (x, y), False

    def _needles(self, renderer, letter):
        """The compass, about where its lines meet: [(name, where its line
        ends, where its name is), ...], on screen; ``letter`` is half of what
        a name takes there."""
        if not self._with_compass:
            return []
        ax, pt = self.axes, renderer.points_to_pixels(1.0)
        length = min(20 * pt, 0.07 * min(ax.bbox.width, ax.bbox.height))
        middle = sum(ax.get_xlim()) / 2, sum(ax.get_ylim()) / 2
        needles = [*zip("NE", self._compass(*middle), (length, length))]
        if self._axis is not None:
            needles.append(("☉", self._axis, 1.25 * length))
        origin = ax.transData.transform(middle)
        found = []
        for name, direction, tip in needles:
            on_screen = ax.transData.transform(np.add(middle, direction)) - origin
            long = math.hypot(*on_screen)
            if not (math.isfinite(long) and long > 0):
                continue
            way, away = on_screen / long, tip + pt + letter
            # (The Sun's north can be as good as the sky's, or beside it in a small
            # pane: its name is then farther out, and its line ends at the "N")
            for _name, _tip, at in found:
                while np.abs(away * way - at).max() < 2 * letter:
                    away += 0.5 * pt
                if abs(way[0] * at[1] - way[1] * at[0]) < letter and way @ at > 0:
                    tip = min(tip, way @ at - letter)
            found.append((name, tip * way, away * way))
        return found

    def _settle(self, renderer, taken):
        """All that is drawn, and where: (its box on screen, where in that the
        compass begins, the length of the bar in pixels, the words over it,
        half of what they take together, the needles of the compass as [(name,
        where its line ends, where its name is), ...] from the point the last
        item is)."""
        box, xlim = self.axes.bbox, self.axes.get_xlim()
        pt = renderer.points_to_pixels(1.0)
        on_screen = box.width / (abs(xlim[1] - xlim[0]) * self._degrees)  # pixels in a degree
        degrees, words = round_length(self.LONGEST * box.width / on_screen, self._unit, self._radius)
        length = degrees * on_screen
        text_width, text_height = self._sizes_of([words], pt)[0]
        under = (2 + self.GAP_PT) * pt + text_height  # (the bar and its words)
        letter = 0.5 * (self.LETTERS_PT + 1) * pt

        # (without the compass where only the bar has room beside a beam)
        for needles in (self._needles(renderer, letter), []):
            # The compass's lines are from (0, 0): the box they take with their names
            names = np.array([at for _name, _tip, at in needles] or [(0.0, 0.0)])
            low = np.minimum(names.min(axis=0) - letter, 0)
            high = np.maximum(names.max(axis=0) + letter, 0)
            compass_width, compass_height = high - low if needles else (0.0, 0.0)
            width = max(length, text_width, compass_width)
            height = under + (self.GAP_PT * pt + compass_height if needles else 0)
            (x, y), clear = self._place(renderer, width, height, taken)
            if clear:
                break
        right = self._corner.endswith("right")
        start = np.array([
            x + width - high[0] if right else x - low[0], y + under + self.GAP_PT * pt - low[1]
        ])
        return (
            (x, y, x + width, y + height), y + under, length, words, max(length, text_width) / 2, needles, start
        )

    def _takes(self, settled):
        x0, y0, x1, y1 = box = settled[0]
        view = self.axes.bbox
        # (what stood between it and its corner would look like words of its own)
        x0, x1 = (x0, view.x1) if self._corner.endswith("right") else (view.x0, x1)
        y0, y1 = (y0, view.y1) if self._corner.startswith("upper") else (view.y0, y1)
        return [box, (x0, y0, x1, y1)]

    def _about(self, settled, x, y, near):
        (x0, y0, x1, y1), over, length, words, *_compass = settled
        if not (x0 - near <= x <= x1 + near and y0 - near <= y <= y1 + near):
            return ""
        if y > over:
            sun = " The dashed line is to the Sun's north (☉)" if self._axis is not None else ""
            return f"Compass: north (N) and east (E) on the sky.{sun}"
        if not self._radius:
            return f"Scale bar: {words} on the sky"
        xlim = self.axes.get_xlim()
        degrees = length * abs(xlim[1] - xlim[0]) * self._degrees / self.axes.bbox.width
        few = lambda value: f"{float(f'{value:.3g}'):,g}"
        there = f"{few(degrees / self._radius * R_SUN_M / 1e6)} Mm"
        if words.endswith("R☉"):
            more = f"{few(60 * degrees)}′ on the sky, {there}. R☉ is the radius of the Sun"
        elif words.endswith("Mm"):
            more = f"At the distance of the Sun, {few(60 * degrees)}′ on the sky"
        else:
            more = f"{there} at the distance of the Sun, whose radius is {60 * self._radius:.1f}′"
        return f"Scale bar: {words}\n\n{more}"

    def draw(self, renderer):
        if not self.get_visible():
            return
        pt = renderer.points_to_pixels(1.0)
        (x0, y0, x1, y1), over, length, words, half, needles, start = self._settled(renderer)
        # (the bar and its words are at the corner's side, the words' middle over the bar's)
        middle = x1 - half if self._corner.endswith("right") else x0 + half

        ink, *its = self._inks([(x0, y0, x1, over), (x0, over, x1, y1)][:1 + bool(needles)])
        self._line(
            renderer, [middle - length / 2, middle + length / 2], [y0 + pt, y0 + pt], ink, 2.0,
            solid_capstyle="butt",
        )
        words_middle = (y0 + (2 + self.GAP_PT) * pt + over) / 2
        self._written([(words, middle, words_middle)], pt, ink, _halo(ink, 1.8)).draw(renderer)
        of_the_sky = [start + tip for name, tip, _at in needles if name != "☉"]
        if of_the_sky:
            # (one line: the outline of a second would lie on the first where they meet)
            self._line(renderer, *zip(of_the_sky[0], start, *of_the_sky[1:]), *its, 1.4)
        for name, tip, at in needles:
            if name == "☉":
                self._line(renderer, *zip(start, start + tip), *its, 0.9, linestyle=(0, (3, 1.5)))
            # (each for itself: Matplotlib then draws an E on whole pixels)
            self._written([(name, *(start + at))], pt, *its, _halo(*its, 1.8)).draw(renderer)


# ------------------------------------------------------- the plasma levels
def level_names(frequency, harmonic, height, model, times):
    """What is written at a plasma level, "110.7 MHz F · 1.21 R☉ · Newkirk ×1",
    and what in a pane too narrow for that, "F · 1.21 R☉"."""
    letter = next(letter for number, letter, _name in HARMONICS if number == harmonic)
    decimals = max(0, 3 - math.floor(math.log10(frequency)))
    short = f"{letter} · {height:.2f} R☉"
    return f"{frequency:.{decimals}f} MHz {short} · {model} ×{times:g}", short


class PlasmaLevels(NamedLines):
    """The circles about the Sun's centre where the corona's plasma radiates
    at a frequency. Each has its name over or under it, or beside it at the
    end of a line from it; none lies on any of the circles, where it would be
    taken for the name of that."""

    turn = 1
    NO_NAME, INSIDE, SHORT = 10000, 1000, 500  # what these cost, as _places counts
    # The places it tries for a name: over and under the circle, not only in
    # the middle, and inside of it; and beside it, at these angles
    OUTWARD, UP, ASIDE = (each.ravel() for each in np.meshgrid((1, -1), (1, -1), np.linspace(-0.9, 0.9, 13)))
    ANGLES = np.arange(-180, 180, 2)
    BESIDE = np.cos(np.radians(ANGLES)), np.sin(np.radians(ANGLES))

    def __init__(self, centre, radius, frequency, style):
        """``centre`` and ``radius`` are those of the solar disk, in pixels of
        the image; ``frequency`` is in MHz; ``style`` is the disk's (as
        DEFAULT_SOLAR_DISK_STYLE of plot_style)."""
        super().__init__(style)
        model, times = style["density_model"], style["density_times"]
        self._levels = []  # (its circle, its name, its short name)
        for harmonic in style["plasma_levels"]:
            height = emission_height(frequency, harmonic, model, times)
            if height is None:
                continue
            circle = Circle(
                centre, radius * height, fill=False, edgecolor=style["color"], alpha=style["alpha"],
                linewidth=0.6 * style["linewidth"], linestyle="-" if harmonic == 1 else ":",
            )
            self._levels.append((circle, *level_names(frequency, harmonic, height, model, times)))
        self._disk = Circle(centre, radius)

    def on(self, ax):
        for circle, *_names in self._levels:
            circle.set_figure(ax.figure)
            circle.set_transform(ax.transData)
        return super().on(ax)

    def _find(self, renderer, taken):
        to_screen = self.axes.transData.transform
        centre = to_screen(self._disk.center)
        scale = abs(to_screen(np.add(self._disk.center, (1.0, 0.0)))[0] - centre[0])
        circles = [circle for circle, *_names in self._levels]
        radii = scale * np.array([circle.radius for circle in (self._disk, *circles)])
        places = []  # of each its (costs, boxes, boxes of the words, names), the best first
        for number, (_circle, *names) in enumerate(self._levels, 1):
            # (one above the other, however near the circles are)
            first = 30 * number - 10
            of_each = [self._places(renderer, name, radii, number, first, centre, taken) for name in names]
            cost, boxes, words = map(np.concatenate, zip(*of_each))
            which = np.repeat((0, 1), [len(costs) for costs, *_boxes in of_each])
            cost += self.SHORT * which
            best = np.argsort(cost, kind="stable")
            places.append((cost[best], boxes[best], words[best], np.array(names)[which[best]]))

        def in_turn(order):
            """What it costs, and the place of each, if they choose in this ``order``."""
            total, chosen = 0, {}
            for number in order:
                cost, boxes, words, names = places[number]
                clear = _are_clear(boxes, [box for box, _words, _name in chosen.values()])
                if clear.any():
                    at = clear.argmax()
                    total += cost[at]
                    chosen[number] = tuple(boxes[at].tolist()), tuple(words[at].tolist()), str(names[at])
                else:
                    total += self.NO_NAME
            return total, chosen

        _cost, chosen = min(map(in_turn, permutations(range(len(places)))), key=lambda found: found[0])
        lines, names, boxes = list(circles), [], []
        for number, (box, words, name) in chosen.items():
            (x0, y0, x1, y1), circle = words, circles[number]
            names.append((name, (x0 + x1) / 2, (y0 + y1) / 2))
            boxes.append(words)
            if box != words:
                line = Line2D(
                    (box[0], x0) if box[0] < x0 else (x1, box[2]), [(y0 + y1) / 2] * 2, transform=IdentityTransform(),
                    color=circle.get_edgecolor(), linewidth=circle.get_linewidth(), linestyle=circle.get_linestyle(),
                )
                line.set_figure(self.figure)
                lines.append(line)
        return lines, names, boxes

    def _about(self, _settled, x, y, near):
        name = next((name for circle, name, _short in self._levels if how_far(circle, x, y) <= near), "")
        return name and (
            f"Plasma level: {name}\n\nAt this height the corona radiates at this frequency, "
            "by a model of its density. F is the fundamental, H the harmonic"
        )

    def _places(self, renderer, name, radii, number, first, centre, taken):
        """Where the ``name`` of a circle can be, that with this ``number``
        among the ``radii`` about the ``centre``, the disk's before them: in
        view and clear of the boxes ``taken``. Returns their costs, the boxes
        that it takes, and those of its words in these, without the line. The
        best are near to ``first`` degrees up from the right, at a short line
        or at none, and outside of the circle."""
        view, pt = self.axes.bbox, renderer.points_to_pixels(1.0)
        radius, disk, others = radii[number], radii[0], np.delete(radii, [0, number])
        gap = 3 * pt
        width, height = (self._sizes_of([name], pt)[0] + gap) / 2

        # Over and under the circle (from here on the Sun's centre is at 0, 0)
        outward, up, aside = self.OUTWARD, self.UP, self.ASIDE
        over_corner = np.sqrt(np.maximum(radius**2 - ((1 + np.abs(aside)) * width) ** 2, 0))
        over = aside * width, up * (np.where(outward > 0, radius, over_corner) + outward * (height + gap / 2))
        over_cost = np.abs(90 * up - first) + 40 * np.abs(aside) + self.INSIDE * (outward < 0)

        # Beside it, a line away: past the circle itself, or past one that is
        # farther out as well
        x, y = (radius * each for each in self.BESIDE)
        past = np.array([[radius], *([other] for other in others if other > radius)])
        reach = np.sqrt(np.maximum(past**2 - np.maximum(np.abs(y) - height, 0) ** 2, 0))  # (at the words' heights)
        line = np.maximum(reach + gap / 2 - np.abs(x), 6 * pt)
        beside = np.where(x < 0, -1, 1) * (np.abs(x) + line + width), np.broadcast_to(y, line.shape)
        beside_cost = np.abs((self.ANGLES - first + 180) % 360 - 180) + 2 * line / pt

        x, y = (np.concatenate([a, b.ravel()]) for a, b in zip(over, beside))
        cost = np.concatenate([over_cost, beside_cost.ravel()])
        line = np.concatenate([np.zeros(len(over_cost)), line.ravel()])
        nearest = np.hypot(np.maximum(np.abs(x) - width, 0), np.maximum(np.abs(y) - height, 0))
        farthest = np.hypot(np.abs(x) + width, np.abs(y) + height)
        outside = nearest > radius
        free = (nearest > disk) & (outside | (farthest < radius))
        for other in others:
            # (without a line, one near by on the name's other side could be the one that is meant)
            between = (line == 0) & (outside == (other > radius))
            free &= np.maximum(nearest - other, other - farthest) > np.where(between, 2 * height, 0)

        words = np.column_stack([x - width, y - height, x + width, y + height]) + np.tile(centre, 2)
        boxes = words.copy()
        boxes[:, 0] -= np.where(x > 0, line, 0)
        boxes[:, 2] += np.where(x < 0, line, 0)
        free &= (boxes[:, :2] >= view.min + gap).all(axis=1) & (boxes[:, 2:] <= view.max - gap).all(axis=1)
        free &= _are_clear(boxes, taken)
        return cost[free], boxes[free], words[free]


def remove_from(ax, *kinds):
    """Take the artists of these ``kinds`` (SunGrid, ScaleBar, PlasmaLevels)
    off ``ax``; all of them if none is named."""
    for artist in list(ax.artists):
        if isinstance(artist, kinds or OnScreen):
            artist.remove()
