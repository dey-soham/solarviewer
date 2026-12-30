"""
The regions of a pane: rectangles and ellipses drawn on the picture, moved,
resized and turned there, and measured.
"""

import copy
import itertools
import logging
import math
import os
import re
from typing import NamedTuple, Optional

import numpy as np
from PyQt5.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import QWidget

from ..shape_annotations import pixel_scales_deg, world_degrees
from ..dialogs.form import name_in_title, readable_number
from ..processing.fits_io import image_stem
from ..processing.regions import put_on_pixels, region_pixels
from ..processing.sky_view import OFF, snap
from ..ui.product_names import product_words
from ..ui.saving import NOT_IN_NAMES
from ..ui.styles import DARK_TOKENS
from ..utils.words import counted
from .fitting import ellipse_outline
from .geometry import HANDLES, TURN_STEP, handle_points, outline_distance
from .geometry import turned as _turned
from .histogram import Histogram
from .preview import contrast_colors

logger = logging.getLogger(__name__)

NO_REGION_HINT = "Draw a region to measure a part of the image"
# A drag shorter than this (screen pixels) either way is a click
CLICK_PX = 3
# The selected region's handles: their size, and how near the mouse must be
# to grab one, and to take hold of a line (screen pixels)
HANDLE_PX = 8
HANDLE_GRAB_PX = 8
GRAB_PX = 6
# The selected region's round handle, which turns it: how far out from its
# box it is (screen pixels); Shift turns it by TURN_STEP
TURN_PX = 22
PEAK_PX = 8  # the ring round the highest value, from its middle
# The accent of what is chosen on the picture, one light enough for a dark
# casing round it in either theme: the picture has none
CHOSEN = QColor(DARK_TOKENS["accent_text"])
CASING = QColor(0, 0, 0, 150)
# What a region is called until the user names it, and how long a name may be
NUMBERED = re.compile(r"Region \d+")
LONGEST_NAME = 60
_keys = itertools.count(1)
_turn_cursors = {}


def _place(centre, width, height, turn=""):
    """Where a region is, in words: its ``centre`` in the image's frame, and
    its size in arcsec."""
    return f"Centre: {centre}\nSize: {width:.1f}″ × {height:.1f}″{turn}"


def blank_count(size, measured):
    """What is said after a count of ``size`` pixels of those without a value:
    ", 37 blank", ", all blank", or ""."""
    if measured == size:
        return ""
    return ", all blank" if not measured else f", {size - measured:,} blank"


def pixel_count(size, measured):
    """How many pixels, and how many of them are blank: "1,681 pixels, 37 blank"."""
    return counted(size, "pixel") + blank_count(size, measured)


def pixels_left_out(tab):
    """What is said beside a count of pixels where a large image was read at a
    lower resolution (the Sum is of those read alone): ", one in 9 read", or ""."""
    step = getattr(tab, "_downsample", 1) or 1
    return f", one in {step**2} read" if step > 1 else ""


def highest_at(data, highest):
    """The pixel (x, y) of ``data`` [x, y] that is its ``highest`` value, the
    first as they lie in memory."""
    turned = data.flags.f_contiguous and not data.flags.c_contiguous
    rows = data.T if turned else data  # (as they lie in memory: else a large image takes ten times as long)
    x, y = (int(at) for at in np.unravel_index(int(np.argmax(rows.ravel() == highest)), rows.shape))
    return (y, x) if turned else (x, y)


def nearest_handle(shown, mouse, reach):
    """The number of the handle nearest to the point ``mouse`` among those
    ``shown`` (as CanvasOverlay.shown_handles has them), None if none is
    within ``reach`` pixels."""
    near = [(math.hypot(point.x() - mouse.x(), point.y() - mouse.y()), number) for number, point in shown]
    return min(near)[1] if near and min(near)[0] <= reach else None


def shift_held(event):
    """Whether Shift is down for the Matplotlib mouse ``event``: by the
    mouse event itself, so that it counts wherever the keyboard focus is."""
    gui = getattr(event, "guiEvent", None)
    if gui is not None and hasattr(gui, "modifiers"):
        return bool(gui.modifiers() & Qt.ShiftModifier)
    return "shift" in (event.key or "")


class RegionMode:
    RECTANGLE = 0
    ELLIPSE = 1
    PAN = 2


def _box(corners):
    """``corners`` (x1, y1, x2, y2) in order: low x and y first."""
    x1, y1, x2, y2 = (float(v) for v in corners)
    return (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))


def _centre(corners):
    x1, y1, x2, y2 = corners
    return ((x1 + x2) / 2, (y1 + y2) / 2)


class Region:
    """A rectangle or ellipse on a pane: ``shape`` ("rect" or "ellipse") in
    the box with ``corners`` (x1, y1, x2, y2), in pixels of the image,
    turned ``angle`` degrees anticlockwise about the box's centre. Its
    copies in linked panes share its ``key`` and its ``name``. One that the
    image has no place for is ``away``: core/marks.py."""

    __slots__ = ("shape", "corners", "key", "angle", "name", "away", "changes", "_carried")

    def __init__(self, shape, corners, key=None, angle=0.0, name="", carried=()):
        self.shape = shape
        self.corners = _box(corners)
        self.key = key if key is not None else next(_keys)
        self.angle = float(angle)
        self.name = name
        self.away = None
        self.changes = 0  # how often it was put elsewhere, or made another, but by carry()
        # (the box it was drawn with, where that is now, the box it has for that)
        self._carried = (*carried, self.box) if carried else None

    @property
    def box(self):
        """Its middle x and y, its width, height and angle."""
        x1, y1, x2, y2 = self.corners
        return *_centre(self.corners), x2 - x1, y2 - y1, self.angle

    @property
    def exact_box(self):
        """The same where it really is: a rectangle that lies on pixels was put
        on the nearest ones of the image it was carried to."""
        return self._carried[1] if self._came_from_elsewhere() else self.box

    @property
    def carried(self):
        """What a series.RegionSpec says of that: the box it was drawn with and
        its ``exact_box``, () where it is that. (Without the last digits: they
        are others on the way back.)"""
        if not self._came_from_elsewhere():
            return ()
        drawn, exact = (tuple(round(v, 4) for v in box) for box in self._carried[:2])
        return () if drawn == exact else (drawn, exact)

    def _came_from_elsewhere(self):
        """Whether it has the box still that it was given when it was carried."""
        return self._carried is not None and self._carried[2] == self.box

    def carry(self, exact):
        """To where its ``exact_box`` is in another image; None: it keeps its
        place in the pixels. What it holds is found from the box it was drawn
        with: put on pixels by those of each image on the way, it would end up
        some of them away from there."""
        if exact is None:
            self._carried = None
            return
        drawn = self._carried[0] if self._came_from_elsewhere() else self.box
        x, y, width, height, angle = put_on_pixels(self.shape, drawn, exact)
        self.corners = tuple(snap(v) for v in (x - width / 2, y - height / 2, x + width / 2, y + height / 2))
        self.angle = angle
        self._carried = drawn, exact, self.box

    @property
    def place(self):
        """All of where it is, for ``put``."""
        return self.corners, self.angle, self._carried

    def put(self, place, away=None):
        """To the ``place`` of a region, one that is ``away`` or not."""
        corners, angle, carried = place
        self.corners, self.angle, self.away = _box(corners), float(angle), away
        self._carried = tuple(tuple(map(float, box)) for box in carried) if carried else None

    def leave(self, away):
        """Off the image, which has no place for it, with what it takes to come
        back (``away``)."""
        x1, y1, x2, y2 = self.corners
        self.put(((OFF, OFF, OFF + x2 - x1, OFF + y2 - y1), self.angle, None), {**away, "was": self.place})

    def come_back(self):
        """To where it was before it left."""
        self.put(self.away["was"])

    def outline(self):
        """The outline as points (pixels of the image), not closed."""
        return region_outline(self.shape, self.corners, self.angle)

    def contains(self, x, y):
        x1, y1, x2, y2 = self.corners
        cx, cy = _centre(self.corners)
        ((x, y),) = _turned([(x, y)], (cx, cy), -self.angle)  # (into its own frame)
        if self.shape == "rect":
            return x1 <= x <= x2 and y1 <= y <= y2
        a, b = (x2 - x1) / 2, (y2 - y1) / 2
        return a > 0 and b > 0 and ((x - cx) / a) ** 2 + ((y - cy) / b) ** 2 <= 1

    def on_image(self, size):
        """Whether any of it is on an image of ``size`` [x, y] pixels: it holds
        one of them, or is so thin that it lies between them there."""
        xs, ys = zip(*self.outline())
        x1, y1, x2, y2 = self.corners
        there = max(xs) > -0.5 and min(xs) < size[0] - 0.5 and max(ys) > -0.5 and min(ys) < size[1] - 0.5
        thin = min(x2 - x1, y2 - y1) < math.sqrt(2)  # (a circle as wide as that always holds one)
        return there and (thin or region_pixels(self.shape, self.corners, self.angle, size) is not None)

    def area(self):
        x1, y1, x2, y2 = self.corners
        return (x2 - x1) * (y2 - y1)


def free_name(wanted, taken):
    """``wanted`` as the name of one more region beside those with the names
    ``taken``: as it is, or with a number: "Flare (2)". For "" the first
    "Region 3" that is free, as for one of these that is not."""
    wanted = " ".join(wanted.split())[:LONGEST_NAME].rstrip()
    if wanted and wanted not in taken:
        return wanted
    if not wanted or NUMBERED.fullmatch(wanted):
        names = (f"Region {number}" for number in itertools.count(1))
    else:
        stem = re.sub(r" \(\d+\)$", "", wanted)
        names = (f"{stem} ({number})" for number in itertools.count(2))
    return next(name for name in names if name not in taken)


def go_by_name(regions):
    """Whether the ``regions`` are called by their names: to tell several
    apart, or because the user gave one."""
    return len(regions) > 1 or any(not NUMBERED.fullmatch(region.name) for region in regions)


def names_shown(pane):
    """Whether the names of the regions of ``pane`` are written on its image:
    if they go by them, unless Measure > Names on the picture is off."""
    switch = getattr(pane.window(), "region_names_action", None)
    return (switch is None or switch.isChecked()) and go_by_name(pane.regions)


def name_place(outline, view, size, gap, clear=(), taken=()):
    """Where the name of a region stands: (left, bottom) of a text of ``size``
    (width, height), ``gap`` over the left end of its ``outline`` (points), or
    under it where there is no room in ``view`` or one of the points ``clear``
    is in the way, or else in it, as high as can be; off the ``taken`` places of
    other names, each (left, bottom, right, top) as ``view`` is, with up counting
    up. None if it is out of view, or there is no place left for it."""
    (xs, ys), (x1, y1, x2, y2), (width, height) = np.transpose(outline), view, size
    if xs.min() > x2 or xs.max() < x1 or ys.min() > y2 or ys.max() < y1:
        return None
    x = max(x1 + gap, min(xs.min(), x2 - gap - width))
    # The outline over and under the text is at its lowest and highest at a
    # corner or at an end of the text
    beside = [ys[(xs >= x) & (xs <= x + width)]]
    with np.errstate(divide="ignore", invalid="ignore"):
        for end in (x, x + width):
            along = (end - xs) / (np.roll(xs, -1) - xs)  # (of the side after each corner)
            crossed = (along >= 0) & (along <= 1)
            beside.append((ys + along * (np.roll(ys, -1) - ys))[crossed])
    beside = np.concatenate(beside)
    others = np.reshape(taken, (-1, 4))
    others = others[(others[:, 0] < x + width + gap) & (others[:, 2] > x - gap)]

    def lowest_there(y):
        """Where what is in the way of a name at ``y`` begins, None if nothing is."""
        there = others[(others[:, 1] < y + height) & (others[:, 3] > y)]
        return there[:, 1].min() if len(there) else None

    for y in (beside.max() + gap, beside.min() - gap - height) if beside.size else ():
        in_the_way = any(-gap < cx - x < width + gap and -gap < cy - y < height + gap for cx, cy in clear)
        if y1 <= y <= y2 - height and not in_the_way and lowest_there(y) is None:
            return x, y
    y, lowest = min(ys.max(), y2) - gap - height, max(ys.min(), y1)
    while (under := lowest_there(y)) is not None:
        y = under - gap - height
        if y < lowest:
            return None
    return x, y


def grabbed_nothing(press):
    """Whether a press with Move took hold of no region: it was the picture's."""
    return press["grab"] is None and not press["draws"]


def region_outline(shape, corners, angle=0.0, scale=None):
    """The outline of a region as points, not closed; to be drawn at a
    ``scale`` (pixels of the screen to one of the image) no more of them than
    a round one needs to look round."""
    x1, y1, x2, y2 = corners
    if shape == "rect":
        points = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    else:
        cx, cy, a, b = (x1 + x2) / 2, (y1 + y2) / 2, abs(x2 - x1) / 2, abs(y2 - y1) / 2
        # (between two points an arc is off the straight line by 5 x radius / points²)
        count = 120 if scale is None else min(120, 8 + int(7 * math.sqrt(max(a, b) * scale)))
        t = np.linspace(0, 2 * np.pi, count, endpoint=False)
        points = list(zip(cx + a * np.cos(t), cy + b * np.sin(t)))
    return _turned(points, _centre(corners), angle)


def resized(corners, handle, x, y, angle=0.0):
    """The box ``corners`` (of a region turned by ``angle``) with the sides
    that ``handle`` moves taken to (x, y) and the others where they are; it
    may turn over."""
    x1, y1, x2, y2 = corners
    centre = _centre(corners)
    # In the region's own frame, where its box is upright
    ((x, y),) = _turned([(x, y)], centre, -angle)
    xs, ys = [x1, x2], [y1, y2]
    hx, hy = HANDLES[handle]
    if hx is not None:
        xs[hx] = x
    if hy is not None:
        ys[hy] = y
    if not angle:
        return (xs[0], ys[0], xs[1], ys[1])
    # The box's new centre, back in the image, turned about the old one
    ((cx, cy),) = _turned([((xs[0] + xs[1]) / 2, (ys[0] + ys[1]) / 2)], centre, angle)
    half_w, half_h = abs(xs[1] - xs[0]) / 2, abs(ys[1] - ys[0]) / 2
    return (cx - half_w, cy - half_h, cx + half_w, cy + half_h)


def turned_to(region, start, now, snap=False):
    """``region``'s angle once its round handle is dragged from ``start``
    to ``now`` (pixels of the image), in TURN_STEP steps with ``snap``; in
    (-180, 180]."""
    cx, cy = _centre(region.corners)
    angle = region.angle + math.degrees(
        math.atan2(now[1] - cy, now[0] - cx) - math.atan2(start[1] - cy, start[0] - cx)
    )
    if snap:
        angle = round(angle / TURN_STEP) * TURN_STEP
    angle = -((-angle + 180) % 360 - 180)  # (-180, 180]
    return 0.0 if abs(angle) < 1e-9 else angle


def turn_cursor(dpr):
    """The cursor over the round handle: a curved arrow, light over dark."""
    key = round(dpr * 100)
    cursor = _turn_cursors.get(key)
    if cursor is not None:
        return cursor
    size = 24
    pixmap = QPixmap(round(size * dpr), round(size * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    # Three quarters of a circle, from the top round to the left, clockwise
    arc = QPainterPath()
    box = QRectF(5.5, 5.5, 13, 13)
    arc.arcMoveTo(box, 90)
    arc.arcTo(box, 90, -270)
    # Its head at the left, pointing up
    head = QPolygonF([QPointF(5.5, 7.5), QPointF(2.0, 12.5), QPointF(9.0, 12.5)])
    for colour, width in ((QColor(0, 0, 0, 200), 3.6), (QColor(255, 255, 255), 1.6)):
        painter.setPen(QPen(colour, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(arc)
        painter.setBrush(colour)
        painter.drawPolygon(head)
    painter.end()
    cursor = _turn_cursors[key] = QCursor(pixmap)  # (the hot spot in the middle)
    return cursor


class CanvasOverlay(QWidget):
    """A layer over a pane's canvas, the size of it, that the mouse goes
    through: what is drawn on it in Qt lies over the image where it is in
    pixels of the image, and is painted again without the Matplotlib figure
    being drawn."""

    def __init__(self, tab):
        super().__init__(tab.canvas)
        self._tab = tab
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        tab.canvas.installEventFilter(self)
        self.setGeometry(tab.canvas.rect())
        self.show()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self.setGeometry(watched.rect())
        return False

    def refresh(self):
        """Paint again (what is on it, the view or the image changed)."""
        self.raise_()
        self.update()  # (the whole layer: a part would repaint a part of the canvas)

    def to_widget(self, points):
        """Points in pixels of the image to this layer's (logical) pixels."""
        tab = self._tab
        ax = tab._nav_axes()
        dpr = tab.canvas.device_pixel_ratio
        fig_h = tab.canvas.figure.bbox.height
        return [QPointF(px / dpr, (fig_h - py) / dpr) for px, py in ax.transData.transform(points)]

    def from_display(self, px, py):
        """A point in Matplotlib's display pixels in this layer's."""
        canvas = self._tab.canvas
        dpr = canvas.device_pixel_ratio
        return QPointF(px / dpr, (canvas.figure.bbox.height - py) / dpr)

    def axes_rect(self):
        """The plot area in this layer's pixels: what is drawn is kept to it."""
        x0, y0, w, h = self._tab._nav_axes().bbox.bounds
        return QRectF(self.from_display(x0, y0 + h), self.from_display(x0 + w, y0))

    def _write(self, painter, text, x, y, line, halo):
        """``text`` from (x, y) on this layer, legible on any image."""
        name = QPainterPath()
        name.addText(x, y, self.font(), text)
        painter.strokePath(name, QPen(halo, 3.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.fillPath(name, line)

    def shown_handles(self, corners, angle=0.0):
        """The handles shown on a box ``corners`` turned by ``angle``, as
        (index, point in this layer); the side handles only when the box is
        long enough on screen for them."""
        points = self.to_widget(handle_points(corners, angle))
        width = math.hypot(points[1].x() - points[0].x(), points[1].y() - points[0].y())
        height = math.hypot(points[3].x() - points[0].x(), points[3].y() - points[0].y())
        room = 4 * HANDLE_PX
        shown = []
        for index, point in enumerate(points):
            hx, hy = HANDLES[index]
            if (hx is None and width < room) or (hy is None and height < room):
                continue
            shown.append((index, point))
        return shown

    def turn_handle(self, corners, angle):
        """Where a region's round handle is in this layer, and the middle of
        the side of its box it stands out from: the side at the top when
        the region is upright."""
        cx, cy = _centre(corners)
        x1, y1, x2, y2 = corners
        low, high = self.to_widget([(cx, y1), (cx, y2)])
        top = y2 if high.y() <= low.y() else y1  # (an axis may run either way)
        centre, foot = self.to_widget(_turned([(cx, cy), (cx, top)], (cx, cy), angle))
        dx, dy = foot.x() - centre.x(), foot.y() - centre.y()
        length = math.hypot(dx, dy)
        if length < 1e-6:
            dx, dy, length = 0.0, -1.0, 1.0
        return QPointF(foot.x() + dx / length * TURN_PX, foot.y() + dy / length * TURN_PX), foot

    @staticmethod
    def draw_handle(painter, at, line, round_=False):
        """A handle to drag: white, with an edge in the colour ``line`` of what
        it belongs to and a dark casing, so that it is seen on any picture."""
        painter.setBrush(Qt.NoBrush)
        shape = painter.drawEllipse if round_ else painter.drawRect
        half = HANDLE_PX / 2
        painter.setPen(QPen(CASING, 1.0))
        shape(QRectF(at.x() - half - 0.5, at.y() - half - 0.5, HANDLE_PX + 1, HANDLE_PX + 1))
        painter.setPen(QPen(line, 1.5))
        painter.setBrush(Qt.white)
        half -= 0.75
        shape(QRectF(at.x() - half, at.y() - half, 2 * half, 2 * half))

    @staticmethod
    def draw_reading(painter, at):
        """The place whose value is read off a plot of what is along a line."""
        painter.setPen(QPen(CASING, 1.0))
        painter.setBrush(Qt.white)
        painter.drawEllipse(at, 6.0, 6.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(CHOSEN)
        painter.drawEllipse(at, 4.0, 4.0)

    def draw_handles(self, painter, corners, angle, line, indexes=None, knob=True):
        """The handles of a box (those in ``indexes``, or all that show),
        and with ``knob`` the round one that turns it, on a stalk."""
        if knob:
            knob_at, foot = self.turn_handle(corners, angle)
            for colour, width in ((CASING, 3.2), (line, 1.2)):
                painter.setPen(QPen(colour, width, Qt.SolidLine, Qt.FlatCap))
                painter.drawLine(foot, knob_at)
        for index, point in self.shown_handles(corners, angle):
            if indexes is None or index in indexes:
                self.draw_handle(painter, point, line)
        if knob:
            self.draw_handle(painter, knob_at, line, round_=True)


class RegionMark(NamedTuple):
    """How a region is drawn while the window Light curves measures it."""

    colour: str  # its curve's
    name: str
    placed: Optional[tuple] = None  # (corners, angle) where it is measured in this image, if elsewhere


class RegionLayer(CanvasOverlay):
    """A pane's regions, drawn in Qt over its canvas.

    Drawing, selecting, moving or deleting a region, or moving the view,
    repaints this layer alone; the Matplotlib figure is never redrawn for
    it. Each region is a thin line over a soft halo, in the colours that
    contrast with the image. With the Region tool, and with Move, the
    selected region is in the accent, with handles to resize it and a round
    one to turn it; with the other tools it is a little stronger than others
    there are. Several have their names on them. The noise
    box is on it, dashed, while it is moved, and the highest value where it is
    asked for. While the window with the light curves is open, the regions have
    the colours and the names of its curves (``region_marks`` of the pane).
    """

    def __init__(self, tab):
        super().__init__(tab)
        self.preview = None  # (shape, corners) of a region being drawn
        self.edited = None  # (region, corners, angle) of a region being moved, resized or turned
        self.rms_box = None  # (x1, x2, y1, y2) while it is moved
        self.peak = None  # the pixel (x, y) of the highest value, while it is marked
        self._marks_seen = None  # the region_marks that the page Measure has the colours of
        self._words = {}  # the names painted last, as pictures: a halo takes its time
        tab.canvas.region_layer = self  # (the canvas's other overlays raise it)

    def refresh(self):
        super().refresh()
        if self._tab.region_marks is not self._marks_seen:
            self._marks_seen = self._tab.region_marks
            self._tab.colours_changed()
        if self.preview is None and self.edited is None:  # (what the mouse has is told of once it is let go)
            self._tab.content_changed.emit()

    def paintEvent(self, event):
        tab = self._tab
        ax = tab._nav_axes()
        if ax is None or not (tab.regions or self.preview or self.rms_box or self.peak):
            return
        clip, (left, right) = self.axes_rect(), ax.get_xlim()
        scale = clip.width() / abs(right - left)
        line, halo = (QColor(c) for c in contrast_colors(tab))
        selected = tab.selected_region if tab.region_can_be_held() else None
        edited, *edited_at = self.edited or (None,)
        marks = tab.region_marks or {}

        def drawn_at(region):
            return edited_at if region is edited else (region.corners, region.angle)

        def colour_of(region):
            mark = marks.get(region.key)
            if mark is None or mark.placed is not None:
                return CHOSEN if region is selected else line
            return QColor(mark.colour)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setClipRect(clip)
        chosen = tab.selected_region if len(tab.regions) > 1 else None
        outlines = {}
        for region in tab.regions:
            if region is not selected and not region.away:
                points = region_outline(region.shape, *drawn_at(region), scale)
                outlines[region] = self._outline(painter, points, colour_of(region), halo, strong=region is chosen)
        stalk = ()
        if selected is not None and not selected.away:
            (corners, angle), own = drawn_at(selected), colour_of(selected)
            points = region_outline(selected.shape, corners, angle, scale)
            outlines[selected] = self._outline(painter, points, own, CASING, strong=True)
            if selected.shape == "ellipse":
                # The box the handles are on, faintly
                faint = QColor(own)
                faint.setAlphaF(0.35)
                painter.setPen(QPen(faint, 1.0))
                painter.setBrush(Qt.NoBrush)
                painter.drawPolygon(QPolygonF(self.to_widget(region_outline("rect", corners, angle))))
            # Its handles, and the round one that turns it on a stalk from its box
            self.draw_handles(painter, corners, angle, own)
            knob, foot = self.turn_handle(corners, angle)
            stalk = knob, (knob + foot) / 2, foot
        named, words, self._words = names_shown(tab), self._words, {}
        written = []  # where names are already
        for region, points in outlines.items():
            mark = marks.get(region.key) or (RegionMark(line.name(), region.name) if named else None)
            if mark is None:
                continue
            if mark.placed is not None:  # (its curve is of the pixels there)
                points = self._outline(painter, region_outline(region.shape, *mark.placed), QColor(mark.colour), halo)
            clear = stalk if region is selected else ()
            self._draw_name(painter, mark, points, halo, clear, words, written, needed=region is chosen)
        if tab.passing is None:
            for region, ellipse in tab.fits.ellipses(tab.current_image_data):
                self._draw_source(painter, ellipse, colour_of(region), CASING if region is selected else halo)
        if self.preview is not None:
            self._outline(painter, region_outline(*self.preview), CHOSEN, CASING, strong=True, filled=True)
        if self.rms_box is not None:
            self._draw_rms_box(painter)
        if self.peak is not None:
            self._draw_peak(painter)
        painter.end()

    def _draw_source(self, painter, ellipse, ink, halo):
        """The source fitted in a region where it is half as high as its peak: an
        ellipse with its two axes, which no region has."""
        middle, along, across = ellipse
        self._outline(painter, ellipse_outline(ellipse), ink, halo)
        axes = self.to_widget([middle - along, middle + along, middle - across, middle + across])
        for colour, width in ((halo, 2.6), (ink, 1.0)):
            pen = QColor(colour)
            pen.setAlphaF(0.55 if colour is halo else 0.85)
            painter.setPen(QPen(pen, width, Qt.SolidLine, Qt.FlatCap))
            painter.drawLine(axes[0], axes[1])
            painter.drawLine(axes[2], axes[3])

    def _draw_rms_box(self, painter):
        """The noise box round its pixels, with its name and its handles."""
        x1, x2, y1, y2 = (v - 0.5 for v in self.rms_box)
        box = QRectF(*self.to_widget([(x1, y1), (x2, y2)])).normalized()
        painter.setBrush(Qt.NoBrush)
        for colour, width in ((CASING, 3.2), (CHOSEN, 1.6)):
            pen = QPen(colour, width, Qt.CustomDashLine, Qt.FlatCap)
            pen.setDashPattern([5 / width, 4 / width])  # (the same dashes, whatever the width)
            painter.setPen(pen)
            painter.drawRect(box)
        at = box.left() + 8, box.top() + 8 + painter.fontMetrics().ascent()
        self._write(painter, "Noise", *at, CHOSEN, CASING)
        self.draw_handles(painter, (x1, y1, x2, y2), 0.0, CHOSEN, knob=False)

    def _draw_peak(self, painter):
        """A ring round the pixel of the highest value, with a line from each
        side: what is in it stays to be seen."""
        (middle,) = self.to_widget([self.peak])
        painter.setBrush(Qt.NoBrush)
        for colour, width in ((CASING, 3.4), (CHOSEN, 1.6)):
            painter.setPen(QPen(colour, width, Qt.SolidLine, Qt.FlatCap))
            painter.drawEllipse(middle, PEAK_PX, PEAK_PX)
            for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
                way = QPointF(dx, dy)
                painter.drawLine(middle + way * PEAK_PX, middle + way * (PEAK_PX + 6))

    def _draw_name(self, painter, mark, points, halo, clear, words, written, needed):
        """The name of a region beside its outline ``points``, off the points
        ``clear`` and the names ``written``, of which it is one then; from the
        pictures ``words`` if it is among them. Where they leave it no room it
        is left out, or over them if it is ``needed``."""
        letters, view = painter.fontMetrics(), painter.clipBoundingRect()
        width = letters.horizontalAdvance(mark.name)
        around = (
            [(point.x(), -point.y()) for point in points],
            (view.left(), -view.bottom(), view.right(), -view.top()),
            (width, letters.ascent()), 5, [(point.x(), -point.y()) for point in clear],
        )
        place = name_place(*around, written)
        if place is None and needed:
            place = name_place(*around)
        if place is None:
            return
        x, y, tail = *place, letters.descent()
        written.append((x, y - tail, x + width, y + letters.ascent() + tail))
        room, ratio = 2, self.devicePixelRatioF()  # (round the letters, for the halo)
        key = mark.name, mark.colour, halo.name(), self.font().key(), ratio
        picture = words.get(key)
        if picture is None:
            picture = QPixmap(*(math.ceil((length + 2 * room) * ratio) for length in (width, letters.height())))
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.transparent)
            on_it = QPainter(picture)
            on_it.setRenderHint(QPainter.Antialiasing)
            self._write(on_it, mark.name, room, room + letters.ascent(), QColor(mark.colour), halo)
            on_it.end()
        self._words[key] = picture
        painter.drawPixmap(QPointF(place[0] - room, -place[1] - letters.ascent() - room), picture)

    def _outline(self, painter, points, line, halo, strong=False, filled=False):
        """A region's outline: a thin line over a soft halo; ``strong`` (the
        selected region) is a little heavier, and ``filled`` (while one is
        drawn) faintly filled. Returns its points on this layer."""
        points = self.to_widget(points)
        path = QPainterPath()
        path.addPolygon(QPolygonF(points))
        path.closeSubpath()
        width = 1.6 if strong else 1.2
        if filled:
            fill = QColor(line)
            fill.setAlphaF(0.1)
            painter.fillPath(path, fill)
        shadow = QColor(halo)
        shadow.setAlphaF(0.55)
        painter.strokePath(path, QPen(shadow, width + 2.0, Qt.SolidLine, Qt.RoundCap, Qt.MiterJoin))
        colour = QColor(line)
        colour.setAlphaF(1.0 if strong else 0.85)
        painter.strokePath(path, QPen(colour, width, Qt.SolidLine, Qt.RoundCap, Qt.MiterJoin))
        return points


class RoiStatsMixin:
    """ROI selection (rectangle/ellipse), ROI statistics and what the ROI histogram is of.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``annotation_hold``, ``annotations_can_be_held``, ``_annot_press_at``, ``canvas``,
    ``chosen_annotations``, ``close_overview``, ``content_changed``,
    ``current_image_data``, ``current_wcs``, ``_downsample``,
    ``end_tool``, ``export_region_btn``, ``fit_gaussian_btn``, ``fits``, ``flux_of``,
    ``histogram_btn``, ``homes_go_over``, ``info_label``, ``_is_already_hpc``,
    ``keep_card_clear``, ``measure_grab``, ``_measure_press``, ``_nav_axes``, ``noise_box``, ``own_label``,
    ``page``, ``_profile_quantity``, ``put_region_tool_away``, ``refresh_region_list``,
    ``_refresh_status_line``, ``refresh_tool_card``, ``region_drawn``, ``region_held``, ``_region_layer``, ``region_mode``,
    ``_region_uses``, ``regions``, ``remember_change``, ``say_undoable``,
    ``select_annotation``, ``selected_region``, ``settings_windows``, ``show_flux``,
    ``shown_title``, ``show_status_message``, ``stats_table``,
    ``stokes_combo``, ``timeline``, ``tool_in_hand``, ``window``
    """

    region_marks = None  # {key of a region: RegionMark} while the window Light curves is open

    def show_roi_stats(self, found):
        """Show what is ``found`` in the selected region (region_panel.Measured),
        and of the active pane in short in the status line."""
        self.show_region_numbers(found)
        self.stats_table.show()  # (hidden until there are statistics)
        blank = "" if found.values else "Every pixel in the region is blank"
        for button, why in ((self.histogram_btn, blank), (self.fit_gaussian_btn, self.fits.why_not(self.selected_region))):
            button.setEnabled(not why)
            button.setToolTip(why or self._region_uses[button])
        page = getattr(self, "page", None)
        if page is None or page.active_pane is self:  # (not a pane whose region only follows)
            self.show_status_message(self.region_in_short(found))

    def region_in_short(self, found):
        """"Region: 841 pixels · mean 1,752 · sum 1,473,220 · RMS 1,844 Jy/beam"."""
        name = self.selected_region.name if go_by_name(self.regions) else "Region"
        own = self.own_label()  # (beside a composite)
        count = pixel_count(found.pixels, found.values) + pixels_left_out(self)
        says = f"{name} of {own}: {count}" if own else f"{name}: {count}"
        if found.values:
            says += "".join(
                f" · {name} {readable_number(found.statistics[key], digits)}"
                # (the sum as on the page Measure: rounded to a thousand it looked like another number)
                for name, key, digits in (("mean", "Mean", 4), ("sum", "Sum", 6), ("RMS", "RMS", 4))
            )
            says += f" {self.value_unit()}".rstrip()  # (of all three: a sum without one is taken for a flux density)
        return says

    def region_histogram(self, region):
        """The Histogram of the pixels in ``region``, without the blank ones;
        None if there are no others."""
        data, name = self.current_image_data, self.shown_title()
        (x1, x2, y1, y2), held = region_pixels(region.shape, region.corners, region.angle, data.shape)
        values = data[x1:x2, y1:y2][held].astype(float)
        values = values[np.isfinite(values)]  # (a ratio can be inf too)
        if not values.size:
            return None
        shape = "ellipse in " if region.shape == "ellipse" else "turned rectangle in " if region.angle else ""
        title, short = (
            f"{image}, {product_words(self.stokes_combo.currentText())}: {shape}pixel {x1}, {y1} to {x2 - 1}, {y2 - 1}"
            for image in (name, name_in_title(self, name, 380))
        )
        named = NOT_IN_NAMES.sub("_", region.name)  # ("AR 13234/36" is no folder)
        stem = f"{image_stem(self.source_path())}{self.shown_suffix()}_{named}_histogram"
        return Histogram(values, *self._profile_quantity(), title, short, os.path.join(self.source_folder(), stem))

    # ------------------------------------------------------------------
    # The regions: drawn with the Rectangle and Ellipse tools, kept until
    # deleted; the selected one's statistics are shown
    # ------------------------------------------------------------------

    # A change the user makes comes with ``follow``: it can be undone, and
    # the panes following this one get it too. Their copies are changed
    # without it.

    def add_region(self, shape, corners, key=None, angle=0.0, follow=True, select=True, name=""):
        """Add a ``shape`` region in the box with ``corners``, turned by
        ``angle``, and with ``select`` select it. One the user makes gets a
        ``name`` that no other has (:func:`free_name`)."""
        if self.current_image_data is None or None in corners:
            return None
        if follow:
            name = free_name(name, [region.name for region in self.regions])
        region = Region(shape, corners, key, angle, name)
        if follow:
            self._region_checkpoint(region.key)
        self.regions.append(region)
        self.regions.sort(key=lambda one: one.key)  # (one that comes back does to where it was)
        if select:
            self.select_region(region, follow=False)
        else:
            self._region_layer.refresh()
            self._refresh_region_controls()
        if follow:
            self._tell_followers("region_added", region)
        return region

    def edit_region(self, region, corners, angle=None, follow=True, name=None):
        """``region`` moved or resized to the box ``corners`` (and turned to
        ``angle``, or called ``name``, if given), and measured again."""
        now = _box(corners), region.angle if angle is None else float(angle), region.name if name is None else name
        if follow and now != (region.corners, region.angle, region.name):
            self._region_checkpoint(region.key)
        if now[0] != region.corners:
            region.away = None  # (it was put on the image)
        region.changes += now[:2] != (region.corners, region.angle)
        region.corners, region.angle, region.name = now
        if region is self.selected_region:
            self._measure_selected()
        else:
            self._refresh_region_controls()
        self._region_layer.refresh()
        if follow:
            self._tell_followers("region_changed", region)

    def add_regions(self, specs):
        """Add the regions ``specs`` (processing/series.py's), as one step of
        the history, each with a name that no other has, and select the first."""
        self.close_overview()  # (they are seen on the image)
        names = {region.name for region in self.regions}
        made = []
        for spec in specs:
            made.append(Region(spec.shape, spec.corners, None, spec.angle, free_name(spec.name, names)))
            names.add(made[-1].name)
        if not made:
            return
        self._region_checkpoint(*(region.key for region in made))
        for region in made:
            self.regions.append(region)
            self._tell_followers("region_added", region, False)
        self.select_region(made[0])

    def rename_region(self, region, name):
        """Call ``region`` ``name``, or "Region" with a number (""). Returns
        what it is called then, as :func:`free_name` has it."""
        others = [other.name for other in self.regions if other is not region]
        name = free_name(name, others)
        if name != region.name:
            self.edit_region(region, region.corners, name=name)
        return name

    def select_region(self, region, follow=True):
        """Select ``region`` (or nothing, None): its statistics are shown."""
        if region is not None and self.chosen_annotations and self.tool_in_hand() == "move":
            self.select_annotation(None)  # (what Delete takes is one thing)
        self.selected_region = region
        self._measure_selected()
        self._region_layer.refresh()
        if follow:
            self._tell_followers("region_selected", region)

    def delete_region(self, region=None, follow=True):
        """Delete ``region`` (the selected one by default)."""
        region = region or self.selected_region
        if region not in self.regions:
            return
        if follow:
            self._region_checkpoint(region.key)
        self._take_region_off(region)
        if follow:
            self._tell_followers("region_deleted", region.key)
            self.say_undoable(f"{region.name} deleted" if NUMBERED.fullmatch(region.name) is None else "Region deleted")

    def clear_regions(self):
        """Delete every region."""
        keys = [region.key for region in self.regions]
        if not keys:
            return
        self._region_checkpoint(*keys)
        for region in list(self.regions):
            self._take_region_off(region)
            self._tell_followers("region_deleted", region.key)
        self.say_undoable("Region deleted" if len(keys) == 1 else f"{len(keys)} regions deleted")

    def region_by_key(self, key):
        return next((region for region in self.regions if region.key == key), None)

    def _take_region_off(self, region):
        self.regions.remove(region)
        if region is self.selected_region:
            self.select_region(None, follow=False)
        else:
            self._region_layer.refresh()
            self._refresh_region_controls()

    def _tell_followers(self, what, *args):
        """``what`` (region_added, region_changed, region_selected or
        region_deleted) happened here: the panes following this one do it too."""
        page = getattr(self, "page", None)
        if page is not None:
            getattr(page.sync, what)(self, *args)

    def _region_checkpoint(self, *keys):
        """The regions with ``keys`` are about to be added, changed or
        deleted: how they are goes into the history (tools/annotations.py)."""
        self.remember_change("Region", self._regions_as_they_are(keys))

    def _regions_as_they_are(self, keys):
        """What restore_regions goes back to: copies of the regions with
        ``keys``, {key: Region, or None for one there is not}, and the key of
        the selected one."""
        kept = {key: copy.copy(self.region_by_key(key)) for key in keys}
        return kept, self.selected_region and self.selected_region.key

    def restore_regions(self, kept):
        """The regions ``kept`` names are as it has them again, here and in
        the panes following this one. Returns how they were till now."""
        regions, selected = kept
        till_now = self._regions_as_they_are(regions)
        for key, was in regions.items():
            region = self.region_by_key(key)
            if was is not None:
                self.put_region(was)
                told = "region_added" if region is None else "region_changed"
                self._tell_followers(told, self.region_by_key(key))
            elif region is not None:
                self._take_region_off(region)
                self._tell_followers("region_deleted", key)
        self.homes_go_over()
        self.select_region(self.region_by_key(selected))
        return till_now

    def put_region(self, like, select=False):
        """The region with the key of ``like`` (a Region) is as that is, away
        too, in this pane alone; one that is not there is added."""
        region = self.region_by_key(like.key)
        if region is None:
            region = copy.copy(like)
            self.regions.append(region)
            self.regions.sort(key=lambda one: one.key)
        else:
            region.changes += (like.box, like.away) != (region.box, region.away)
            region.name = like.name
            region.put(like.place, like.away)
        if select:
            self.selected_region = region
        if region is self.selected_region:
            self._measure_selected()
        else:
            self._refresh_region_controls()
        self._region_layer.refresh()

    def _measure_selected(self):
        """The selected region's statistics, from the image as it is now."""
        self._measured_data = self.current_image_data
        region = self.selected_region
        if region is None or self.current_image_data is None:
            self.current_roi = None
            self._hide_roi_stats()
        else:
            self._region_stats(region)
        self._refresh_region_controls()
        self.timeline.renew_curve()
        page = getattr(self, "page", None)
        if page is not None:
            page.regions_changed()

    def _hide_roi_stats(self):
        self.stats_table.hide()
        for button in self._region_uses:
            button.setEnabled(False)
            button.setToolTip("There is no pixel of the image in the region")
        if self.selected_region is not None:
            self.info_label.setText(
                f"The selected region is {self.selected_region.away['why']}."
                if self.selected_region.away
                else "The selected region is off the image."
                if self.current_image_data is None or not self.selected_region.on_image(self.current_image_data.shape)
                else "The selected region lies between the pixels: no pixel has its middle in it. Make it larger."
            )
            return
        count = len(self.regions)
        self.info_label.setText(
            "Select a region in the table, or click one on the picture."
            if count else NO_REGION_HINT
        )

    def _refresh_region_controls(self):
        """The regions, or which is selected, are others."""
        self.refresh_region_list()
        self.noise_box.show_region()
        self.mark_peak()
        self._refresh_status_line()  # (which says what a drag would move)

    def region_tool_changed(self):
        """Another tool: the regions are drawn (and offered for editing)
        as it wants."""
        if not hasattr(self, "_region_layer"):
            return  # (still being built)
        self._region_press_at = None
        self._region_layer.preview = self._region_layer.edited = None
        if self.tool_in_hand() != "move":
            self.noise_box.stop_moving()
        self._region_layer.refresh()
        self._refresh_region_controls()
        if self.chosen_annotations and not self.annotations_can_be_held():
            self.select_annotation(None)
        self.refresh_tool_card()

    def init_region_editor(self):
        """After a plot or a change of tool: the regions painted again, and
        measured again if the image changed under them. (One that is off this
        image stays: the next may reach there, as the last one did.)"""
        if self.regions and self._measured_data is not self.current_image_data:
            self._measure_selected()
        self.region_tool_changed()

    def _region_tool(self):
        """Whether the Rectangle or Ellipse tool is the one in use."""
        return self.tool_in_hand() == "region"

    def region_can_be_held(self):
        """Whether the selected region has its handles: with its tool, and with
        Move."""
        return self.tool_in_hand() in ("region", "move")

    # ------------------------------------------------------------------
    # The mouse. With the Rectangle or Ellipse tool a drag draws a region, in
    # another one, too, a click selects one, and the selected one is dragged by
    # its edge to move it, by its handles to resize it and by its round handle
    # to turn it. With Move a click selects one, too, and a drag in the selected
    # one moves it while all of it is in view. Who has gone closer, into it,
    # drags the picture there, as everywhere else, and moves it by its edge
    # ------------------------------------------------------------------

    def _grab_at(self, event):
        """What of the selected region the mouse at ``event`` would take:
        ("turn", None), ("handle", index), ("move", None), or None. The noise
        box lies over it while that is moved: ("noise", what of it)."""
        region = self.selected_region
        ax = self._nav_axes()
        if ax is None or event.x is None or not self.region_can_be_held():
            return None
        dpr = self.canvas.device_pixel_ratio
        fig_h = self.canvas.figure.bbox.height
        mouse = QPointF(event.x / dpr, (fig_h - event.y) / dpr)
        of_noise = self.noise_box.grab_at(mouse, event.xdata, event.ydata)
        if of_noise is not None:
            return ("noise", of_noise)
        if region is None or region.away:
            return None
        layer = self._region_layer
        knob, _foot = layer.turn_handle(region.corners, region.angle)
        if math.hypot(knob.x() - mouse.x(), knob.y() - mouse.y()) <= HANDLE_GRAB_PX:
            return ("turn", None)
        handle = nearest_handle(layer.shown_handles(region.corners, region.angle), mouse, HANDLE_GRAB_PX)
        if handle is not None:
            return ("handle", handle)
        outline = [(point.x(), point.y()) for point in layer.to_widget(region.outline())]
        held = outline_distance((mouse.x(), mouse.y()), outline) <= GRAB_PX
        if not held and not self._region_tool():  # (with that a drag in it draws another one there)
            inside = event.xdata is not None and region.contains(event.xdata, event.ydata)
            held = inside and self._inside_holds(event)
        return ("move", None) if held else None

    def _inside_holds(self, event):
        """Whether the selected region goes with a drag in it with Move: if all of
        it is in view, and no line or annotation is under the mouse, which would
        lie under it out of reach. (A double click goes closer, there too.)"""
        return (
            self.region_in_view() == "all" and not event.dblclick
            and self.measure_grab(event) is None and self.annotation_hold(event) is None
        )

    def region_in_view(self):
        """What the view has of the selected region: "all" of it, a part of its
        "edge", or "": neither."""
        region, layer = self.selected_region, self._region_layer
        if region is None or region.away or self._nav_axes() is None:
            return ""
        view, outline = layer.axes_rect(), QPolygonF(layer.to_widget(region.outline()))
        if view.adjusted(-1, -1, 1, 1).contains(outline.boundingRect()):  # (one drawn to the edge of the picture is)
            return "all"
        path = QPainterPath()
        path.addPolygon(outline)
        path.closeSubpath()
        return "edge" if path.intersects(view) and not path.contains(view) else ""

    def region_cursor(self, event):
        """The cursor for the mouse at ``event``: a move, resize or turn
        cursor over the selected region, else None (the tool's own)."""
        if not self.region_can_be_held():
            return None
        press = self._region_press_at
        grab = press["grab"] if press is not None else self._grab_at(event)
        if grab is None:
            return None
        if "move" in grab:
            return Qt.SizeAllCursor
        if grab[0] == "turn":
            return turn_cursor(self.canvas.device_pixel_ratio)
        # The way the handle pulls on screen: out from the middle along the
        # region's own axes, the corners at 45° (an axis may run backwards)
        corners, angle = (
            (self.noise_box.corners(self.current_rms_box), 0.0) if grab[0] == "noise"
            else (self.selected_region.corners, self.selected_region.angle)
        )
        hx, hy = HANDLES[grab[1]]
        pull = (0 if hx is None else 2 * hx - 1, 0 if hy is None else 2 * hy - 1)
        ((dx, dy),) = _turned([pull], (0.0, 0.0), angle)
        cx, cy = _centre(corners)
        (px0, py0), (px1, py1) = self._nav_axes().transData.transform([(cx, cy), (cx + dx, cy + dy)])
        way = math.degrees(math.atan2(py1 - py0, px1 - px0)) % 180  # (display y runs up)
        return (Qt.SizeHorCursor, Qt.SizeBDiagCursor, Qt.SizeVerCursor, Qt.SizeFDiagCursor)[int((way + 22.5) // 45) % 4]

    def region_at(self, x, y):
        """The region that the place (``x``, ``y``) of the image is in, the
        smallest if they overlap, or None."""
        hits = [region for region in reversed(self.regions) if region.contains(x, y)]
        return min(hits, key=Region.area) if hits else None

    def _region_press(self, event):
        ax = self._nav_axes()
        if event.button != 1 or ax is None or event.inaxes is not ax or not self.region_can_be_held():
            return
        self._region_press_at = dict(
            x=event.x, y=event.y, data=(event.xdata, event.ydata), grab=self._grab_at(event), dragging=False,
            draws=self._region_tool(),
        )

    def _region_motion(self, event):
        press = self._region_press_at
        if press is None or event.x is None:
            return
        if not press["dragging"]:
            away = max(abs(event.x - press["x"]), abs(event.y - press["y"]))
            if away <= CLICK_PX * self.canvas.device_pixel_ratio:
                return
            press["dragging"] = True
        grab = press["grab"]
        if grabbed_nothing(press):
            return  # (the picture is dragged)
        x, y = self._data_in_axes(event)
        x0, y0 = press["data"]
        layer = self._region_layer
        self.keep_card_clear(event)
        if grab is None:
            if shift_held(event):  # a square or a circle
                side = max(abs(x - x0), abs(y - y0))
                x = x0 + np.copysign(side, x - x0)
                y = y0 + np.copysign(side, y - y0)
            shape = "rect" if self.region_mode == RegionMode.RECTANGLE else "ellipse"
            layer.preview = (shape, (x0, y0, x, y))
        elif grab[0] == "noise":
            self.noise_box.drag(grab[1], (x0, y0), (x, y))
            return
        else:
            region = self.selected_region
            if region is None:
                return  # (deleted meanwhile, with the Delete key)
            corners, angle = region.corners, region.angle
            if grab[0] == "move":
                x1, y1, x2, y2 = corners
                corners = (x1 + x - x0, y1 + y - y0, x2 + x - x0, y2 + y - y0)
            elif grab[0] == "turn":
                angle = turned_to(region, (x0, y0), (x, y), snap=shift_held(event))
            else:
                corners = resized(corners, grab[1], x, y, angle)
            layer.edited = (region, corners, angle)
            self.region_held()
        layer.refresh()

    def _data_in_axes(self, event):
        """The mouse's position in pixels of the image, kept to the axes."""
        ax = self._nav_axes()
        box = ax.bbox
        px = min(max(event.x, box.x0), box.x1)
        py = min(max(event.y, box.y0), box.y1)
        return ax.transData.inverted().transform((px, py))

    def _big_enough(self, corners):
        """Whether a box is more than a click across on screen."""
        ax = self._nav_axes()
        (px1, py1), (px2, py2) = ax.transData.transform([corners[:2], corners[2:]])
        return min(abs(px2 - px1), abs(py2 - py1)) > CLICK_PX * self.canvas.device_pixel_ratio

    def _region_release(self, event):
        if event.button != 1:
            return  # (another button, in the middle of a drag)
        press, self._region_press_at = self._region_press_at, None
        if press is None:
            return
        self._held_soon.stop()  # (it is measured as it is let go, and what is said after that stays)
        layer = self._region_layer
        preview, layer.preview = layer.preview, None
        edited, layer.edited = layer.edited, None
        self.card_can_come_back()
        if press["grab"] is not None and press["grab"][0] == "noise":
            self.noise_box.let_go()
            return
        if press["dragging"]:
            if preview is not None and self._big_enough(preview[1]):
                done = self.put_region_tool_away()  # (first: what is said last is what the region holds)
                self.add_region(*preview)
                self.region_drawn(done)
            elif grabbed_nothing(press):
                pass  # (the picture was dragged)
            elif edited is not None and edited[0] not in self.regions:
                pass  # (deleted meanwhile, with the Delete key: that is the last change)
            elif edited is not None and (press["grab"][0] != "handle" or self._big_enough(edited[1])):
                self.edit_region(*edited)
            else:
                self.region_held()
                layer.refresh()  # (too thin to be a region)
            return
        if press["grab"] is not None and press["grab"][0] in ("handle", "turn"):
            return  # (a click on a handle)
        if self._measure_press is not None or self._annot_press_at is not None:
            return  # (a click with Move on a line or an annotation, which lies in it)
        # A click: the region under it, or with the Region tool none
        region = self.region_at(*press["data"])
        if region is not self.selected_region and (region is not None or press["draws"]):
            self.select_region(region)

    def _on_region_key(self, event):
        """With the Region tool, or with Move, Delete or Backspace deletes the
        selected region. Esc drops what is being dragged; else it ends the
        tool, and with Move nothing is selected any more."""
        if not self.region_can_be_held():
            return
        layer, window = self._region_layer, self.window()
        if event.key == "escape":
            if self.noise_box.moving:
                self._region_press_at = None
                if not self.noise_box.put_back():
                    self.noise_box.stop_moving()
            elif layer.preview is not None or layer.edited is not None:
                self._region_press_at = layer.preview = layer.edited = None
                self.region_held()
                layer.refresh()
            elif self._region_tool():
                self.end_tool()
            elif self.selected_region is not None and not (self.page.player.playing or window.isFullScreen()):
                self.select_region(None)
                return
            else:
                return  # (it ends the movie, or the full screen)
        elif event.key in ("delete", "backspace") and self.selected_region is not None:
            self.delete_region()
        else:
            return
        self.canvas.key_taken = True  # (not the window's key as well)

    def _region_stats(self, region):
        """Show the statistics of ``region``: of the pixels whose middles
        are in it (processing/regions.py)."""
        data = self.current_image_data
        found = region_pixels(region.shape, region.corners, region.angle, data.shape)
        if found is None:
            self.current_roi = None
            self._hide_roi_stats()
            return
        self.current_roi = found[0]  # the box its pixels are in, for the fit and the exports
        self.show_roi_stats(self.measured(region))

    def _region_place(self, region):
        """Where ``region`` is, in two lines: the middle and the size of what is
        drawn, on the sky or, without coordinates, in pixels."""
        x1, y1, x2, y2 = region.corners
        x, y = _centre(region.corners)
        width, height = x2 - x1, y2 - y1
        # (turned half a turn, either shape is the same: over -90 to 90°)
        turn = f", rotated {90 - (90 - region.angle) % 180:.1f}°" if region.angle else ""
        in_pixels = f"Centre: pixel {x:.1f}, {y:.1f}\nSize: {width:.1f} × {height:.1f} pixels{turn}"
        if not self.current_wcs:
            return in_pixels
        try:
            lon, lat = world_degrees(self.current_wcs, x, y)
            if self._is_already_hpc():
                # (either can come in 0 to 360°)
                lon, lat = (((v + 180) % 360 - 180) * 3600 for v in (lon, lat))
                centre = f"Solar X {lon:.1f}″, Solar Y {lat:.1f}″"
            else:
                import astropy.units as u
                from astropy.coordinates import SkyCoord

                sky = SkyCoord(ra=lon * u.deg, dec=lat * u.deg)
                centre = (
                    f"RA {sky.ra.to_string(unit=u.hour, sep=':', precision=1)}, "
                    f"Dec {sky.dec.to_string(sep=':', precision=1)}"
                )
            # Its size along its own axes, as it is turned
            per_x, per_y = (v * 3600 for v in pixel_scales_deg(self.current_wcs))
            t = math.radians(region.angle)
            width *= math.hypot(per_x * math.cos(t), per_y * math.sin(t))
            height *= math.hypot(per_x * math.sin(t), per_y * math.cos(t))
        except Exception as e:
            logger.warning(f"No sky position of the region: {e}")
            return in_pixels
        return _place(centre, width, height, turn)
