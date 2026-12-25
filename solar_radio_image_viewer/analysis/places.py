"""
The places of a source through a series, as points on the image of a pane:
coloured by the time or the frequency of their images, with their errors.
"""

from typing import NamedTuple

import numpy as np
from matplotlib.collections import LineCollection
from PyQt5.QtCore import QLineF, QRectF, Qt
from PyQt5.QtGui import QColor, QPainter, QPen, QPolygonF

from ..tools.preview import contrast_colors, halo
from ..tools.series_layer import SeriesLayer
from .time_map import usual_step

MOST = 2000  # places of one source that are drawn
POINT = 3.6  # px, the radius of a point, and of the ring round ...
RING = 7.0  # ... that of the image on screen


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

    @staticmethod
    def _names(trail, points):
        """(a name, where it stands, the direction away from the others) at
        the ends of the ``points`` [place, 2] of ``trail``."""
        if len(points) > 1:
            for name, one, other in zip(trail.names, points[[0, -1]], points[[-1, 0]]):
                way = one - other
                yield name, one, way / (np.hypot(*way) or 1.0)

    # ------------------------------------------------------------ the look
    def paintEvent(self, _event):
        pane = self.pane
        if not self._trails or pane._nav_axes() is None or self._on_sun and self.why_not():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setClipRect(self.axes_rect())
        line, shadow = (QColor(colour) for colour in contrast_colors(pane))
        shadow.setAlphaF(0.7)
        written = []
        for trail, places, bars in self._on_image(pane):
            self._paint_trail(painter, trail, places, bars, line, shadow, written)
            for number, width in ((trail.at(self.here), 1.8), (trail.at(self.pointed), 1.2)):
                if number is not None:
                    painter.setBrush(Qt.NoBrush)
                    for colour, more in ((shadow, 2.0), (line, 0.0)):
                        painter.setPen(QPen(colour, width + more))
                        painter.drawEllipse(self.to_widget(places[[number]])[0], RING, RING)
        painter.end()

    def _paint_trail(self, painter, trail, places, bars, line, shadow, written):
        """``written`` are the rectangles of the names that are there."""
        points = self.to_widget(places)
        way = QColor(trail.colour)
        way.setAlphaF(0.8)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(way, 1.2))
        painter.drawPolyline(QPolygonF(points))
        known = np.isfinite(bars).all(axis=(2, 3))
        ends = self.to_widget(bars[known].reshape(-1, 2)) if known.any() else []
        lines = [QLineF(one, other) for one, other in zip(ends[::2], ends[1::2])]
        painter.setPen(QPen(shadow, 3.0))
        painter.drawLines(lines)
        colours = [QColor(*colour) for colour in trail.colours.tolist()]
        for bar, number in zip(lines, np.nonzero(known)[0].tolist()):
            painter.setPen(QPen(colours[number], 1.2))
            painter.drawLine(bar)
        painter.setPen(QPen(shadow, 1.0))
        for point, colour in zip(points, colours):
            painter.setBrush(colour)
            painter.drawEllipse(point, POINT, POINT)
        metrics = painter.fontMetrics()
        for name, at, way in self._names(trail, np.array([(point.x(), point.y()) for point in points])):
            wide, (x, y) = metrics.horizontalAdvance(name), at + 12 * way
            box = QRectF(x - (wide if way[0] < 0 else 0), y - metrics.height() / 2, wide, metrics.height())
            while name and any(box.intersects(other) for other in written):
                box.translate(0, metrics.height())
            written.append(box)
            self._write(painter, name, box.left(), box.bottom() - metrics.descent(), line, shadow)

    def draw_in(self, drawing, ax):
        if not self._trails or not self.is_figure(drawing) or self._on_sun and self.why_not():
            return
        line, shadow = contrast_colors(drawing)
        limits = ax.get_xlim(), ax.get_ylim()
        for trail, places, bars in self._on_image(drawing):
            colours, known = trail.colours / 255, np.isfinite(bars).all(axis=(2, 3))
            ax.plot(*places.T, color=trail.colour, linewidth=0.9, alpha=0.8, zorder=11)
            ax.add_collection(LineCollection(
                bars[known], colors=colours[np.nonzero(known)[0]], linewidths=0.9, path_effects=halo(shadow, 0.9), zorder=11,
            ), autolim=False)
            ax.scatter(*places.T, s=16, c=colours, edgecolors=shadow, linewidths=0.6, zorder=12)
            for name, at, (dx, dy) in self._names(trail, places):
                ax.annotate(
                    name, at, (9 * dx, 9 * dy), textcoords="offset points", ha="right" if dx < 0 else "left", va="center",
                    color=line, path_effects=halo(shadow, 0), zorder=12, annotation_clip=True,
                )
        ax.set(xlim=limits[0], ylim=limits[1])
