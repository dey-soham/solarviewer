"""
The places of a source through a series, as points on the image of a pane:
coloured by the time or the frequency of their images, with their errors.
"""

from typing import NamedTuple

import numpy as np
from matplotlib.artist import Artist
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D
from matplotlib.text import Text
from matplotlib.transforms import IdentityTransform
from PyQt5.QtCore import QLineF, QPointF, Qt
from PyQt5.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF

from ..tools.preview import contrast_colors, halo
from ..tools.series_layer import SeriesLayer
from .name_spots import name_spots
from .time_map import usual_step

MOST = 2000  # places of one source that are drawn
POINT = 3.6  # px, the radius of a point, and of the ring round ...
RING = 7.0  # ... that of the image on screen
MOST_NAMES = 8  # of more sources only so many have theirs, spread over them


class Trail(NamedTuple):
    """The places of one source, in order."""

    colour: str  # of its curve
    x: np.ndarray  # where on the plot's axis they are
    places: np.ndarray  # [place, 2]: Solar X and Y in arcsec, or pixels of the image; NaN where not known
    errors: np.ndarray  # of them, either way
    colours: np.ndarray  # [place, 3], bytes
    names: tuple  # what is written at the first and at the last

    def thinned(self):
        """Without those that are not known, and no more than can be told
        apart."""
        known = np.flatnonzero(np.isfinite(self.places).all(axis=1))
        if len(known) > MOST:
            known = known[np.linspace(0, len(known) - 1, MOST).round().astype(int)]
        return Trail(self.colour, *(values[known] for values in self[1:5]), self.names)

    def at(self, x):
        """Which place is at ``x``, or None."""
        if x is None or not len(self.x):
            return None
        near = int(np.argmin(np.abs(self.x - x)))
        return near if abs(self.x[near] - x) <= usual_step(self.x) / 2 else None


def _last_of_each(cells):
    """Which of the ``cells`` [n, 2] are not there again further on, in order."""
    _cells, first = np.unique(cells[::-1], axis=0, return_index=True)
    return np.sort(len(cells) - 1 - first)


def _names(trails, line, size_of, room, unit=1.0):
    """What is written beside ``trails``, (a Trail, its places [place, 2]) of
    each: (a name, its colour, its Spot) at their ends. Where there are more
    than one each is in the colour of its trail, else in that of ``line``.
    ``size_of(name)`` is its width and height, and the rest name_spots' own."""
    trails = [(trail, points) for trail, points in trails if len(points)]
    if not trails:
        return []
    middle, named, sources = np.mean([points[-1] for _trail, points in trails], axis=0), [], range(len(trails))
    if len(trails) > MOST_NAMES:
        sources = np.linspace(0, len(trails) - 1, MOST_NAMES).round().astype(int).tolist()
    for source in sources:
        trail, points = trails[source]
        ends = [(trail.names[0], points[0], points[-1])] * (len(points) > 1)
        for name, one, other in (*ends, (trail.names[1], points[-1], points[0])):
            way = one - other  # away from the other end, or if that is here from the other sources
            if np.hypot(*way) < 2 * RING * unit:
                way = one - middle if (one != middle).any() else (1.0, 0.0)
            if name:
                named.append((name, trail.colour if len(trails) > 1 else line, (size_of(name), one, way, source)))
    named.sort(key=lambda each: -np.hypot(*(each[2][1] - middle)))  # (those outermost have room away from the others)
    spots = name_spots([asked for _name, _colour, asked in named], [points for _trail, points in trails], room, unit)
    return [(name, colour, spot) for (name, colour, _asked), spot in zip(named, spots) if spot is not None]


class _Names(Artist):
    """The names of trails in a figure. Where they stand is found as it is
    drawn: it has its size only then."""

    def __init__(self, trails, line, effects):
        super().__init__()
        self._trails, self._line = trails, line  # (a Trail, its places in pixels of the image) of each
        self._look = {"path_effects": effects, "transform": IdentityTransform()}
        self.set_zorder(13)

    def draw(self, renderer):
        if not self.get_visible():
            return

        def on_figure(artist):
            artist.set_figure(self.figure)
            return artist

        def text(name, colour, at):
            return on_figure(Text(*at, name, color=colour, ha="center", va="center", parse_math=False, **self._look))

        def size_of(name):
            box = text(name, self._line, (0, 0)).get_window_extent(renderer)
            return box.width, box.height

        trails = [(trail, self.axes.transData.transform(places)) for trail, places in self._trails]
        for name, colour, spot in _names(trails, self._line, size_of, self.axes.bbox.extents, self.figure.dpi / 96):
            if spot.line is not None:
                on_figure(Line2D(*spot.line.T, color=colour, linewidth=0.8, **self._look)).draw(renderer)
            text(name, colour, spot.middle).draw(renderer)


def directions(solar):
    """Solar X and Y in arcsec [..., 2] as points from the observer: how far
    along the line to the Sun's centre, to its west and to its north
    (sun_globe.pixels_of takes them so)."""
    lon, lat = np.moveaxis(np.radians(np.asarray(solar) / 3600), -1, 0)
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=-1)


class PlacesLayer(SeriesLayer):
    """Trails on the image. Those at ``here`` on the plot's axis, the image on
    screen, and at ``pointed``, where the mouse is on the plot, have a ring."""

    here = pointed = None

    def __init__(self, pane):
        super().__init__(pane)
        self._trails, self._on_sun = (), True
        self._found = None  # (what it was found for, the trails in pixels of the image)
        self._drawn = self._kept = None  # (what the picture is of), the picture of them

    def show_trails(self, trails, on_sun=True):
        """``on_sun``: their places are in Solar X and Y, not in pixels."""
        self._trails, self._on_sun, self._found = tuple(trail.thinned() for trail in trails), on_sun, None
        self.update()

    def ring(self, **places):
        """``here`` or ``pointed`` is there now, or None."""
        vars(self).update(places)
        self.update()

    def why_not(self):
        """Why the image shown cannot have places on the Sun, or ""."""
        return self.pane._no_sun_grid()

    def shows(self):
        return bool(self._trails) and not (self._on_sun and self.why_not())

    def _on_image(self, drawing):
        """(a trail, its places, the ends of its error bars [place, bar, end])
        of each, in pixels of the image of ``drawing``."""
        image, wcs = drawing.imagename, drawing.current_wcs
        if self._found is None or self._found[0] != image or self._found[1] is not wcs:
            place = (lambda solar: drawing._globe()[1](directions(solar))) if self._on_sun else np.asarray
            ways, found = np.array([[[-1, 0], [1, 0]], [[0, -1], [0, 1]]]), []
            for trail in self._trails:
                if len(trail.x):
                    ends = trail.places[:, np.newaxis, np.newaxis] + trail.errors[:, np.newaxis, np.newaxis] * ways
                    found.append((trail, place(trail.places), place(ends)))
            self._found = image, wcs, found
        return self._found[2]

    # ------------------------------------------------------------ the look
    def paintEvent(self, _event):
        pane = self.pane
        if pane._nav_axes() is None or not self.shows():
            return
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._picture())
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setClipRect(self.axes_rect())
        line, shadow = self._colours()
        found = self._on_image(pane)
        for trail, places, _bars in found:
            of = QColor(trail.colour) if len(found) > 1 else line
            for number, width in ((trail.at(self.here), 1.8), (trail.at(self.pointed), 1.2)):
                if number is not None:
                    for colour, more in ((shadow, 2.0), (of, 0.0)):
                        painter.setPen(QPen(colour, width + more))
                        painter.drawEllipse(QPointF(*self._on_screen(places[number])), RING, RING)
        painter.end()

    def _colours(self):
        """(of what is written, of what sets it off from the image)."""
        line, shadow = (QColor(colour) for colour in contrast_colors(self.pane))
        shadow.setAlphaF(0.7)
        return line, shadow

    def _on_screen(self, points):
        """Points [..., 2] in pixels of the image in this layer's."""
        canvas = self.pane.canvas
        points = np.asarray(points)
        x, y = self.pane._nav_axes().transData.transform(points.reshape(-1, 2)).T
        return (np.stack([x, canvas.figure.bbox.height - y], axis=1) / canvas.device_pixel_ratio).reshape(points.shape)

    def _picture(self):
        """The trails on the view there is, kept till that or they are others."""
        line, shadow = self._colours()
        view = tuple(self._on_screen([(0.0, 0.0), (1.0, 1.0)]).ravel().tolist())
        drawn = self._on_image(self.pane), view, self.width(), self.height(), self.axes_rect(), line.name(), self.devicePixelRatioF()
        if self._drawn is None or self._drawn[0] is not drawn[0] or self._drawn[1:] != drawn[1:]:
            ratio = self.devicePixelRatioF()
            picture = QPixmap(round(self.width() * ratio), round(self.height() * ratio))
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.transparent)
            painter = QPainter(picture)
            painter.setFont(self.font())
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setClipRect(self.axes_rect())
            trails = [(trail, self._on_screen(places)) for trail, places, _bars in drawn[0]]
            for (trail, points), (_trail, _places, bars) in zip(trails, drawn[0]):
                self._paint_trail(painter, trail, points, self._on_screen(bars), shadow)
            self._write_names(painter, trails, line, shadow)
            painter.end()
            self._drawn, self._kept = drawn, picture
        return self._kept

    def _paint_trail(self, painter, trail, points, bars, shadow):
        """``trail`` at ``points``, the ends of its error bars at ``bars``, on
        this layer."""
        way = QColor(trail.colour)
        way.setAlphaF(0.8)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(way, 1.2))
        moves = np.append(True, (np.diff(np.floor(points / 2), axis=0) != 0).any(axis=1))
        painter.drawPolyline(QPolygonF([QPointF(*point) for point in points[moves].tolist()]))
        # A place under a later one is not to be seen, nor is a bar within its point
        top = _last_of_each(np.floor(points / 2))
        long = np.abs(bars - points[:, np.newaxis, np.newaxis]).max(axis=(2, 3)) > POINT  # (no, for one that is not known)
        colours = [QColor(*colour) for colour in trail.colours[top].tolist()]
        lines = [
            [QLineF(*one, *other) for (one, other), there in zip(two, there) if there]
            for two, there in zip(bars[top].tolist(), long[top].tolist())
        ]
        painter.setPen(QPen(shadow, 3.0))
        painter.drawLines([bar for two in lines for bar in two])
        for colour, two in zip(colours, lines):
            if two:
                painter.setPen(QPen(colour, 1.2))
                painter.drawLines(two)
        painter.setPen(Qt.NoPen)
        for radius, of in ((POINT + 0.8, [shadow] * len(top)), (POINT, colours)):  # (no edge lies over another point)
            for point, colour in zip(points[top].tolist(), of):
                painter.setBrush(colour)
                painter.drawEllipse(QPointF(*point), radius, radius)

    def _write_names(self, painter, trails, line, shadow):
        metrics, room = painter.fontMetrics(), self.axes_rect()
        room = room.left(), room.top(), room.right(), room.bottom()
        for name, colour, spot in _names(
            trails, line, lambda name: (metrics.horizontalAdvance(name), metrics.height()), room
        ):
            if spot.line is not None:
                for of, width in ((shadow, 3.0), (QColor(colour), 1.0)):
                    painter.setPen(QPen(of, width))
                    painter.drawLine(QLineF(*spot.line.ravel()))
            left, bottom = spot.middle + (-spot.size[0] / 2, spot.size[1] / 2 - metrics.descent())
            self._write(painter, name, left, bottom, QColor(colour), shadow)

    def draw_in(self, drawing, ax):
        if not self.shows() or not self.is_figure(drawing):
            return
        line, shadow = contrast_colors(drawing)
        limits = ax.get_xlim(), ax.get_ylim()
        for trail, places, bars in self._on_image(drawing):
            colours, known = trail.colours / 255, np.isfinite(bars).all(axis=(2, 3))
            ax.plot(*places.T, color=trail.colour, linewidth=0.9, alpha=0.8, zorder=11)
            ax.add_collection(LineCollection(
                bars[known], colors=colours[np.nonzero(known)[0]], linewidths=0.9, path_effects=halo(shadow, 0.9), zorder=11,
            ), autolim=False)
            for size, of in ((5.2, [shadow]), (4.0, colours)):  # (pt; no edge lies over another point)
                ax.scatter(*places.T, s=size**2, c=of, linewidths=0, zorder=12)
        ax.add_artist(_Names([(trail, places) for trail, places, _bars in self._on_image(drawing)], line, halo(shadow, 0)))
        ax.set(xlim=limits[0], ylim=limits[1])
