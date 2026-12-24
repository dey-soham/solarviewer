"""
What is drawn of the Sun's geometry over an image, as Matplotlib artists: the
Sun grid with its labels, the scale bar with its compass, the plasma levels.

The labels and the scale bar go by what is on screen: where the view is and
how large the Sun is in it. They find that out each time they are drawn, so
that a zoom, a smaller pane or a file of another resolution needs nothing
more. An artist of the axes that is not to be drawn over is marked
``_keep_clear`` (the beam and a legend are kept clear of without that).

No Qt here: the frames of videos are drawn with them in worker processes.
"""

import math

import numpy as np
from matplotlib.artist import Artist
from matplotlib.collections import LineCollection
from matplotlib.colors import to_rgba
from matplotlib.lines import Line2D
from matplotlib.patches import Ellipse
from matplotlib.patheffects import withStroke
from matplotlib.text import Text
from matplotlib.transforms import Bbox, IdentityTransform

from ..coordinates.sun_globe import R_SUN_M, globe_grid, latitude_name, longitude_name

LABEL_PT = 7.5  # the size of what is written on the image
# Under the contours (2), which are of the data; the scale bar over all but a
# legend (10)
GRID_ZORDER = 1.5
BAR_ZORDER = 6


def _over(colors, ground):
    """``colors`` (..., 4) laid over the ``ground`` (..., 3)."""
    alpha = colors[..., 3:]
    return colors[..., :3] * alpha + ground * (1 - alpha)


def outline_of(color):
    """Black or white, whichever a line in ``color`` stands out against."""
    return "black" if np.dot(to_rgba(color)[:3], (0.2126, 0.7152, 0.0722)) > 0.4 else "white"


def ground_at(ax, points):
    """The colours (n, 3) of what is under the ``points`` (n, 2) of ``ax``,
    in its own coordinates: its images, and the plot's ground where they are
    not or have no value."""
    ground = np.ones((len(points), 3))
    for behind in (ax.get_figure(root=False).get_facecolor(), ax.get_facecolor()):
        ground = _over(np.array(to_rgba(behind)), ground)
    for image in ax.images:
        values = image.get_array()
        left, right, bottom, top = image.get_extent()  # (origin "lower")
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


def _add(ax, artist, zorder):
    """``artist``, one of those below, on ``ax``: it is known as such, to be
    taken away again, and leaves the figure's margins as they are."""
    artist.set_zorder(zorder)
    artist.set_in_layout(False)
    artist._sun_overlay = True
    return artist


def remove_sun_overlays(ax):
    """Take the Sun grid and the scale bar off ``ax``."""
    for artist in list(ax.artists):
        if getattr(artist, "_sun_overlay", False):
            artist.remove()


class _OnScreen(Artist):
    """An artist that puts lines and words where they belong on screen, in
    pixels of what it is drawn to."""

    def _draw_text(self, renderer, text, x, y, **style):
        words = Text(x, y, text, transform=IdentityTransform(), **style)
        words.set_figure(self.get_figure(root=False))
        words.set_clip_box(self.axes.bbox)
        words.draw(renderer)

    def _draw_line(self, renderer, xs, ys, **style):
        line = Line2D(xs, ys, transform=IdentityTransform(), **style)
        line.set_figure(self.get_figure(root=False))
        line.draw(renderer)

    def _size_of(self, renderer, text, **style):
        words = Text(0, 0, text, transform=IdentityTransform(), **style)
        words.set_figure(self.get_figure(root=False))
        box = words.get_window_extent(renderer)
        return box.width, box.height


# ------------------------------------------------------------- the Sun grid
# How far apart the lines are, in degrees, where that is left to the grid: by
# the disk's radius on screen, up to so many points
AUTO_SPACING = ((60, 30), (250, 15), (math.inf, 10))
# The least radius, in points, of a disk with labels on it
LEAST_LABELLED = 45


class SunGrid(_OnScreen):
    """Lines of heliographic longitude and latitude on the Sun's disk, and
    its limb. The longitudes are written along one of the parallels and the
    latitudes along one of the meridians: the equator and the meridian 0 if
    they are well in view, else those nearest to the middle of it."""

    def __init__(self, globe, place, style, zero=0.0, limb=True):
        """``globe`` is a sun_globe.Globe and ``place`` gives the pixels of
        its points on the image; ``zero`` is as in sun_globe.globe_grid."""
        super().__init__()
        self._globe, self._place, self._zero = globe, place, zero
        self._style, self._limb = style, limb
        self._grids = {}  # by their spacing: (GlobeGrid, its LineCollection, its crossings)
        self._words = dict(
            color=style["color"],
            alpha=min(1.0, style["alpha"] + 0.35),
            fontsize=LABEL_PT,
            path_effects=_halo(style["color"], 1.6),
        )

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
            drawn.set_figure(self.get_figure(root=False))
            drawn.set_clip_box(self.axes.bbox)
            self._grids[spacing] = grid, drawn, self._place(grid.crossings)
        return self._grids[spacing]

    def _radius(self, renderer):
        """The disk's on screen, in points."""
        ends = np.array([[self._globe.distance, 0.0, 0.0], [self._globe.distance, 0.0, 1.0]])
        centre, pole = self.axes.transData.transform(self._place(ends))
        return math.hypot(*(pole - centre)) / renderer.points_to_pixels(1.0)

    def draw(self, renderer):
        radius = self._radius(renderer)
        if not self.get_visible() or not math.isfinite(radius):
            return
        spacing = self._style["spacing"]
        if spacing == "auto":
            spacing = next(apart for most, apart in AUTO_SPACING if radius <= most)
        grid, lines, crossings = self._grid(spacing)
        lines.draw(renderer)
        if self._style["labels"] and radius >= LEAST_LABELLED:
            self._draw_labels(renderer, grid, crossings)

    def _draw_labels(self, renderer, grid, crossings):
        at = self.axes.transData.transform(crossings.reshape(-1, 2)).reshape(crossings.shape)
        box = self.axes.bbox
        with np.errstate(invalid="ignore"):
            seen = (at > (box.x0, box.y0)).all(axis=-1) & (at < (box.x1, box.y1)).all(axis=-1)
        if not seen.any():
            return
        at[~seen] = np.nan
        i, j = _labelled_lines(at, seen, np.array(grid.lons), np.array(grid.lats))
        carrington = self._style["frame"] == "carrington"
        lons = [longitude_name(lon, carrington) for lon in grid.lons]
        lats = [latitude_name(lat) for lat in grid.lats]
        if lats[j] == lons[i]:
            lats[j] = ""  # (one "0°" where the two cross)
        gap = renderer.points_to_pixels(2.0)
        self._write(renderer, at[:, j], lons, i, (gap, -gap), ha="left", va="top")
        self._write(renderer, at[i], lats, j, (gap, gap), ha="left", va="bottom")

    def _write(self, renderer, along, names, start, offset, **aligned):
        """The ``names`` of the points ``along`` a line, both ways from the
        one at ``start``, as far as there is room between them: for every one,
        or every second, third... one of them."""
        room = 1.25 * np.array(self._size_of(renderer, "W30", fontsize=LABEL_PT))
        steps = np.abs(np.diff(along, axis=0)) / room
        widest = np.nanmax(steps) if np.isfinite(steps).any() else 1.0
        every = next((n for n in (1, 2, 3) if n * widest >= 1), 6)
        for way in (range(start, len(along), every), range(start, -1, -every)):
            last = np.full(2, np.nan)
            for index in way:
                if not np.isfinite(along[index]).all() or (np.abs(along[index] - last) < room).all():
                    break  # (the edge of the view, or the limb where they crowd)
                last = along[index]
                if index != start or way.step > 0:
                    self._draw_text(renderer, names[index], *(last + offset), **aligned, **self._words)


def _labelled_lines(at, seen, lons, lats):
    """The indices of the meridian and of the parallel to write along, of
    those crossing at the points ``at`` on screen, where ``seen``."""
    away = np.hypot(*np.moveaxis(at - at[seen].mean(axis=0), -1, 0))
    away[~seen] = np.inf
    chosen = []
    for values, axis in ((lons, 1), (lats, 0)):
        nearest = away.min(axis=axis)
        zero = np.flatnonzero(values == 0)
        well_in = len(zero) and nearest[zero[0]] < 0.5 * away[seen].max()
        chosen.append(int(zero[0]) if well_in else int(nearest.argmin()))
    return chosen


def draw_sun_grid(ax, globe, place, style, zero=0.0, limb=True):
    """A SunGrid (see there) on ``ax``, in ``style`` (as
    plot_style.DEFAULT_SUN_GRID_STYLE)."""
    ax.add_artist(_add(ax, SunGrid(globe, place, style, zero, limb), GRID_ZORDER))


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


class ScaleBar(_OnScreen):
    """A bar of a round length on the sky in a corner of the view, and a
    compass over it with the sky's north and east at the middle of the view."""

    # Of the view's width, at most; between it and the corner, as the beam's
    LONGEST = 0.22
    MARGIN = 0.05

    def __init__(self, degrees, compass, style, radius=None, axis=None):
        """``degrees`` a pixel is wide; ``compass(x, y)`` gives the directions
        (dx, dy) of north and east at a pixel, on the image; ``radius`` is the
        Sun's in degrees and ``axis`` the direction of its north, if known."""
        super().__init__()
        self._degrees, self._compass = degrees, compass
        self._radius, self._axis = radius, axis
        self._unit = None if style["unit"] == "auto" else style["unit"]
        self._corner = style["corner"]
        self._with_compass = style["compass"]
        self._color = style["color"]

    def _ink(self, box):
        """The colour to draw in, over the ``box`` on screen."""
        if self._color != "auto":
            return self._color
        xs, ys = np.meshgrid(np.linspace(box.x0, box.x1, 7), np.linspace(box.y0, box.y1, 7))
        points = self.axes.transData.inverted().transform(np.column_stack([xs.ravel(), ys.ravel()]))
        return outline_of(np.clip(ground_at(self.axes, points).mean(axis=0), 0, 1))

    def _line(self, renderer, xs, ys, ink, width, **more):
        self._draw_line(
            renderer, xs, ys, color=ink, linewidth=width, path_effects=_halo(ink, width + 1.4), **more
        )

    def _obstacles(self, renderer):
        """The boxes on screen of what the bar must not stand on."""
        ax = self.axes
        clear = [
            patch for patch in ax.patches
            if isinstance(patch, Ellipse)  # (the beam: the other ellipses are marked)
            and not any(getattr(patch, mark, False) for mark in ("_solar_disk", "_shape_annotation"))
        ]
        clear += [artist for artist in ax.get_children() if getattr(artist, "_keep_clear", False)]
        if ax.get_legend() is not None:
            clear.append(ax.get_legend())
        return [artist.get_window_extent(renderer) for artist in clear if artist.get_visible()]

    def _place(self, renderer, width, height):
        """The lower left corner of the ``width`` x ``height`` that is drawn:
        in its corner of the view, or as little beside it as leaves what is
        there clear."""
        box = self.axes.bbox
        margin = self.MARGIN * box.width, self.MARGIN * box.height
        up, right = self._corner.startswith("upper"), self._corner.endswith("right")
        x = box.x1 - margin[0] - width if right else box.x0 + margin[0]
        y = box.y1 - margin[1] - height if up else box.y0 + margin[1]
        gap = renderer.points_to_pixels(6.0)
        for other in self._obstacles(renderer):
            here = Bbox.from_bounds(x - gap, y - gap, width + 2 * gap, height + 2 * gap)
            if not here.overlaps(other):
                continue
            above = other.y0 - gap - height if up else other.y1 + gap
            beside = other.x0 - gap - width if right else other.x1 + gap
            fits = box.y0 <= above and above + height <= box.y1
            if fits and abs(above - y) <= abs(beside - x):
                y = above
            else:
                x = beside
        return x, y

    def _needles(self, renderer):
        """The compass: [(name, direction on screen, length in pixels)]."""
        if not self._with_compass:
            return []
        ax = self.axes
        length = min(renderer.points_to_pixels(20.0), 0.07 * min(ax.bbox.width, ax.bbox.height))
        middle = sum(ax.get_xlim()) / 2, sum(ax.get_ylim()) / 2
        needles = [("N", length), ("E", length)]
        directions = list(self._compass(*middle))
        if self._axis is not None:
            needles.append(("☉", 1.25 * length))
            directions.append(self._axis)
        origin = ax.transData.transform(middle)
        found = []
        for (name, size), direction in zip(needles, directions):
            on_screen = ax.transData.transform(np.add(middle, direction)) - origin
            long = math.hypot(*on_screen)
            if math.isfinite(long) and long > 0:
                found.append((name, on_screen / long, size))
        return found

    def draw(self, renderer):
        ax, box = self.axes, self.axes.bbox
        shown = abs(ax.get_xlim()[1] - ax.get_xlim()[0])
        if not self.get_visible() or not (shown > 0 and box.width > 0):
            return
        pt = renderer.points_to_pixels(1.0)
        on_screen = box.width / (shown * self._degrees)  # pixels in a degree
        degrees, words = round_length(self.LONGEST * box.width / on_screen, self._unit, self._radius)
        length = degrees * on_screen
        text_width, text_height = self._size_of(renderer, words, fontsize=LABEL_PT + 1)

        # The compass's lines from (0, 0), and the box they take with their names
        needles, letter = self._needles(renderer), 0.5 * (LABEL_PT + 4) * pt
        tips = np.array([way * size for _name, way, size in needles] or [(0.0, 0.0)])
        names = np.array([way * (size + letter) for _name, way, size in needles] or [(0.0, 0.0)])
        low = np.minimum(names.min(axis=0) - letter * 0.8, 0)
        high = np.maximum(names.max(axis=0) + letter * 0.8, 0)
        compass_width, compass_height = high - low if needles else (0.0, 0.0)

        width = max(length, text_width, compass_width)
        gap = 3 * pt
        height = 2 * pt + gap + text_height + (gap + compass_height if needles else 0)
        x, y = self._place(renderer, width, height)
        ink = self._ink(Bbox.from_bounds(x, y, width, height))
        text = dict(color=ink, fontsize=LABEL_PT + 1, path_effects=_halo(ink, 1.8))
        right = self._corner.endswith("right")
        middle = x + width - max(length, text_width) / 2 if right else x + max(length, text_width) / 2
        self._line(
            renderer, [middle - length / 2, middle + length / 2], [y + pt, y + pt], ink, 2.0,
            solid_capstyle="butt",
        )
        self._draw_text(renderer, words, middle, y + 2 * pt + gap, ha="center", va="bottom", **text)
        if not needles:
            return
        start = np.array([
            (x + width - high[0]) if right else (x - low[0]),
            y + 2 * pt + 2 * gap + text_height - low[1],
        ])
        for (name, _way, _size), tip, at in zip(needles, tips, names):
            thin = name == "☉"
            self._line(
                renderer, *zip(start, start + tip), ink, 0.9 if thin else 1.4,
                linestyle=(0, (3, 1.5)) if thin else "-",
            )
            self._draw_text(renderer, name, *(start + at), ha="center", va="center", **text)


def draw_scale_bar(ax, degrees, compass, style, radius=None, axis=None):
    """A ScaleBar (see there) on ``ax``, in ``style`` (as
    plot_style.DEFAULT_SCALE_BAR_STYLE)."""
    ax.add_artist(_add(ax, ScaleBar(degrees, compass, style, radius, axis), BAR_ZORDER))
