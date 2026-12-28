"""
The name of an axis that stays where it is.

astropy's axes put the name of an axis beside the longest number of the moment,
so that it jumps while one zooms. This one has its place. (A module of its own:
it is loaded with the first image, as astropy's axes are.)
"""

from astropy.visualization.wcsaxes.axislabels import AxisLabels
from matplotlib.transforms import Bbox


class StillName(AxisLabels):
    """The name of an axis, its middle so many points from the image as ``away``
    has for that side ("l", "r", "b", "t"). A number that comes nearer than
    ``gap`` points pushes it out; where the figure ends before it, it is left
    out rather than cut."""

    away, gap = {}, 0.0
    _pads = {}

    def draw(self, renderer, bboxes, ticklabels_bbox, *rest, **more):
        self._pads = {}
        boxes = [box for of in ticklabels_bbox.values() for side in of.values() for box in side if box is not None]
        if boxes:
            image, numbers, page = self._frame.parent_axes.bbox, Bbox.union(boxes), self.get_figure().bbox
            size, point = (renderer.points_to_pixels(points) for points in (self.get_size(), 1.0))
            for side, at, out in ("l", 0, -1), ("b", 1, -1), ("r", 2, 1), ("t", 3, 1):
                if side not in self.get_visible_axes():
                    continue
                reach, end = (out * (box.extents[at] - image.extents[at]) for box in (numbers, page))
                place = max(self.away.get(side, 0.0) * point, reach + self.gap * point + size / 2)
                if place + size / 2 > end:
                    return
                self._pads[side] = (place - reach) / size
        super().draw(renderer, bboxes, ticklabels_bbox, *rest, **more)

    def get_minpad(self, axis):
        """How far it is from the numbers, of its size: as astropy asks."""
        return self._pads.get(axis, 1)


def keep_still(ax, across, down, gap):
    """Have the names of the axes of the WCSAxes ``ax`` stay ``across`` points
    from the image where they are beside it, ``down`` points where they are
    under or over it, and ``gap`` points clear of the numbers."""
    for coord in ax.coords:
        # (older versions of astropy have it without the underscore)
        name = getattr(coord, "_axislabels", None) or coord.axislabels
        name.__class__ = StillName
        name.away, name.gap = {"l": across, "r": across, "b": down, "t": down}, gap
