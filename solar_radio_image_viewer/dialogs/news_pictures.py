"""
The pictures of What's new (dialogs/whats_new.py): each shows in small what a thing
is about. They are drawn, in the colours of the theme where they show the program
itself, so that they are sharp on every screen and need no file.

A function of ``PICTURES`` draws one on a plan of ``PLAN``, with the pen off.
"""

import math

import numpy as np
from matplotlib import colormaps
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PyQt5.QtWidgets import QWidget

from ..processing.colour_mixing import palette as frequency_colours
from ..ui.sketches import SKY, disk, glow
from ..ui.styles import RADIUS, theme_manager

PLAN = 208, 117  # pixels, 16 by 9
WIDTH, HEIGHT = PLAN


class Picture(QWidget):
    """The picture ``kind``, one of PICTURES."""

    def __init__(self, kind):
        super().__init__()
        self._draw = PICTURES[kind]
        self.setFixedSize(*PLAN)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        frame = QPainterPath()
        frame.addRoundedRect(QRectF(0.5, 0.5, WIDTH - 1, HEIGHT - 1), RADIUS, RADIUS)
        painter.setClipPath(frame)
        painter.setPen(Qt.NoPen)
        self._draw(painter, theme_manager.palette)
        painter.setClipping(False)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(theme_manager.palette["line"]), 1))
        painter.drawPath(frame)
        painter.end()


# ------------------------------------------------------------ what they share
def _box(painter, place, colour, radius=0.0):
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(colour))
    painter.drawRoundedRect(QRectF(*place), radius, radius)


def _line(painter, colour, points, width=1.2):
    """A line through the ``points``; nothing is filled."""
    painter.setPen(QPen(QColor(colour), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(Qt.NoBrush)
    painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))
    painter.setPen(Qt.NoPen)


def _values(painter, place, values, colormap):
    """``values``, from 0 to 1, in the colours of a map."""
    rgb = (255 * colormaps[colormap](values)[..., :3]).astype(np.uint8).copy()
    tall, wide = values.shape
    painter.drawImage(QRectF(*place), QImage(rgb.data, wide, tall, 3 * wide, QImage.Format_RGB888))


def _radio(painter, place, x, y, radius, strength=1.0):
    """A radio image: the quiet Sun in its middle, and a source at (x, y), as parts of
    its size."""
    _left, _top, wide, tall = place
    size = min(wide, tall)
    down, along = np.mgrid[0:tall, 0:wide] / size
    quiet = 0.16 / (1 + np.exp((np.hypot(along - 0.5 * wide / size, down - 0.5 * tall / size) - 0.42) / 0.05))
    source = np.exp(-(((along - x * wide / size) / radius) ** 2 + ((down - y * tall / size) / radius) ** 2) / 2)
    _values(painter, place, np.clip(0.04 + quiet + 0.95 * strength * source, 0, 1), "viridis")


def _burst(x, peak, rise=0.03, fall=0.12):
    """How bright a burst is at ``x`` that is brightest at ``peak``, from 0 to 1."""
    return math.exp((x - peak) / rise) if x < peak else math.exp(-(x - peak) / fall)


def _curve(place, *bursts, floor=0.06):
    """The points of a light curve in ``place``: ``bursts`` are (peak, height)."""
    left, top, wide, tall = place
    points = []
    for step in range(int(wide) + 1):
        x = step / wide
        bright = floor + max(height * _burst(x, peak) for peak, height in bursts)
        points.append((left + step, top + tall * (1 - min(bright, 1))))
    return points


# --------------------------------------------------------------- the pictures
def _window(painter, colours):
    """The main window: tools, picture, strip, and the panel at the right."""
    _box(painter, (0, 0, WIDTH, HEIGHT), colours["surface"])
    _box(painter, (10, 6, 22, 7), colours["fill_press"], 2)
    _box(painter, (38, 6, 40, 3), colours["text_2"], 1.5)
    _box(painter, (38, 11, 26, 2), colours["text_3"], 1)
    _box(painter, (WIDTH - 54, 6, 22, 7), colours["fill_press"], 2)
    _box(painter, (WIDTH - 29, 6, 19, 7), colours["fill_press"], 2)
    for n in range(6):
        _box(painter, (7, 22 + 14 * n, 10, 10), colours["accent"] if n == 0 else colours["fill_press"], 2.5)
    _radio(painter, (24, 19, 122, 74), 0.58, 0.42, 0.26)
    _line(painter, colours["text_3"], _curve((38, 98, 100, 12), (0.3, 0.55), (0.62, 0.9), (0.8, 0.5)), 1)
    _line(painter, colours["accent_text"], [(100, 96), (100, 112)], 1.4)
    left = 154
    for n, wide in enumerate((11, 14, 9)):
        _box(painter, (left + 16 * n, 21, wide, 2.5), colours["text"] if n == 0 else colours["text_3"], 1)
    _box(painter, (left, 26, 11, 1.4), colours["accent_text"], 0.7)
    for n, tall in enumerate((3, 6, 12, 19, 15, 10, 7, 5, 3.5, 2.5, 2, 1.5)):
        _box(painter, (left + 3.8 * n, 52 - tall, 3, tall), colours["text_3"])
    for n in range(4):
        y = 63 + 12 * n
        _box(painter, (left, y + 1, (20, 26, 17, 23)[n], 2.5), colours["text_2"], 1)
        on = n in (0, 2)
        _box(painter, (left + 36, y - 0.5, 10, 5.5), colours["accent"] if on else colours["fill_press"], 2.75)
        disk(painter, left + (43 if on else 39), y + 2.25, 1.8, (0, "#ffffff"), (1, "#ffffff"))


def _composite(painter, _colours):
    """The Sun in EUV, and over its limb a burst at six frequencies."""
    _box(painter, (0, 0, WIDTH, HEIGHT), SKY)
    disk(painter, 78, 70, 66, (0, "#c98f2c"), (0.7, "#c98f2c"), (0.78, "#7a5216"), (1, "#00000000"))
    disk(painter, 78, 70, 50, (0, "#6b4511"), (0.8, "#8f6119"), (1, "#e0ae48"))
    for x, y, radius in ((62, 58, 9), (92, 82, 7), (60, 88, 5)):
        glow(painter, x, y, radius, "#f0c060", 0.55)
    colours = list(reversed(frequency_colours(6)))
    for n, colour in enumerate(colours):
        glow(painter, 118 + 11.5 * n, 60 - 7.2 * n, 9 + 2.1 * n, colour, 0.92)
    for n, colour in enumerate(colours):
        _box(painter, (142 + 9 * n, 99, 6, 6), colour, 1.5)


def _strip(painter, colours):
    """The picture, and under it the strip: play, the curve, and where one is."""
    _radio(painter, (0, 0, WIDTH, HEIGHT), 0.6, 0.34, 0.2)
    top = 70
    _box(painter, (0, top, WIDTH, HEIGHT - top), colours["surface"])
    disk(painter, 22, top + 23, 10, (0, colours["accent"]), (1, colours["accent"]))
    painter.setBrush(QColor(colours["on_accent"]))
    painter.drawPolygon(QPolygonF([QPointF(19, top + 18), QPointF(19, top + 28), QPointF(27, top + 23)]))
    points = _curve((44, top + 8, 150, 30), (0.16, 0.35), (0.42, 0.95), (0.6, 0.5), (0.82, 0.28))
    under = QPolygonF([QPointF(44, top + 38), *(QPointF(x, y) for x, y in points), QPointF(194, top + 38)])
    ground = QColor(colours["text_3"])
    ground.setAlpha(50)
    painter.setBrush(ground)
    painter.drawPolygon(under)
    _line(painter, colours["text_2"], points, 1.3)
    _line(painter, colours["accent_text"], [(107, top + 5), (107, top + 39)], 1.8)
    disk(painter, 107, top + 5, 3, (0, colours["accent_text"]), (1, colours["accent_text"]))


def _all_images(painter, colours):
    """Small pictures by time, along, and frequency, down: a burst drifts through them."""
    _box(painter, (0, 0, WIDTH, HEIGHT), colours["window"])
    columns, rows, gap = 7, 4, 3
    wide, tall = (WIDTH - 16 - gap * (columns - 1)) / columns, (HEIGHT - 16 - gap * (rows - 1)) / rows
    for row in range(rows):
        for column in range(columns):
            bright = _burst(column / columns, (1.4 + 0.75 * row) / columns, 0.07, 0.22)
            _radio(painter, (8 + column * (wide + gap), 8 + row * (tall + gap), wide, tall),
                   0.42 + 0.07 * row, 0.58 - 0.07 * row, 0.24 + 0.05 * row, 0.22 + 0.78 * bright)
    chosen = QRectF(8 + 3 * (wide + gap), 8 + 2 * (tall + gap), wide, tall).adjusted(-1.5, -1.5, 1.5, 1.5)
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(QColor(colours["accent_text"]), 2))
    painter.drawRoundedRect(chosen, 2, 2)
    painter.setPen(Qt.NoPen)


def _curves(painter, colours):
    """Light curves of three frequencies over their dynamic spectrum."""
    _box(painter, (0, 0, WIDTH, HEIGHT), colours["surface"])
    left, wide = 14, WIDTH - 28
    for n, colour in enumerate(colours["curve_colors"][:3]):
        _line(painter, colour, _curve((left, 8, wide, 44), (0.2 + 0.05 * n, 0.5 - 0.08 * n), (0.5 + 0.07 * n, 0.95 - 0.16 * n)), 1.5)
    _line(painter, colours["edge"], [(left, 54), (left + wide, 54)], 1)
    x, y = np.meshgrid(np.linspace(0, 1, 180), np.linspace(0, 1, 44))
    bright = np.full_like(x, 0.12)
    for peak, height in ((0.2, 0.5), (0.5, 0.88)):
        late = x - peak - 0.16 * y ** 1.6
        bright += height * np.where(late < 0, np.exp(late / 0.02), np.exp(-late / (0.05 + 0.09 * y)))
    _values(painter, (left, 61, wide, 46), np.clip(bright, 0, 1), "inferno")


def _measure(painter, colours):
    """A region round a source, and the numbers in it."""
    _radio(painter, (0, 0, WIDTH, HEIGHT), 0.31, 0.5, 0.3)
    region = QRectF(26, 18, 78, 81)
    painter.setBrush(Qt.NoBrush)
    for colour, wide in (("#70000000", 4), ("#aea4ff", 2)):  # (as it is drawn on a picture, in both themes)
        painter.setPen(QPen(QColor(colour), wide))
        painter.drawEllipse(region)
    painter.setPen(QPen(QColor("#5040c4"), 1))
    painter.setBrush(QColor("#ffffff"))
    for x, y in ((0, 0.5), (1, 0.5), (0.5, 0), (0.5, 1)):
        painter.drawRect(QRectF(region.left() + x * region.width() - 2.5, region.top() + y * region.height() - 2.5, 5, 5))
    _box(painter, (120, 16, 76, 85), colours["surface"], RADIUS)
    _box(painter, (129, 25, 30, 4), colours["text"], 2)
    for n, (name, number) in enumerate(((24, 20), (14, 26), (20, 17), (17, 22))):
        _box(painter, (129, 39 + 14 * n, name, 3), colours["text_3"], 1.5)
        _box(painter, (187 - number, 39 + 14 * n, number, 3), colours["text_2"], 1.5)


def _figure(painter, colours):
    """A page with a figure of two panels, over another one."""
    _box(painter, (0, 0, WIDTH, HEIGHT), colours["fill_press"])
    for place, paper in (((66, 7, 122, 120), "#e4e6eb"), ((22, 15, 150, 112), "#ffffff")):
        _box(painter, (place[0] - 1, place[1] - 1, place[2] + 2, place[3]), "#50000000", 2.5)
        _box(painter, place, paper, 2)
    for n, left in enumerate((38, 104)):
        _radio(painter, (left, 26, 54, 54), 0.45 + 0.12 * n, 0.55 - 0.12 * n, 0.22 + 0.05 * n)
        _line(painter, "#3a3a44", [(left, 26), (left, 80), (left + 54, 80), (left + 54, 26), (left, 26)], 0.8)
        for tick in range(5):
            _line(painter, "#3a3a44", [(left + 5 + 11 * tick, 80), (left + 5 + 11 * tick, 82.5)], 0.8)
            _line(painter, "#3a3a44", [(left - 2.5, 75 - 11 * tick), (left, 75 - 11 * tick)], 0.8)
        _box(painter, (left + 17, 86, 20, 2.2), "#6a6a76", 1)
    for n, wide in enumerate((120, 114, 74)):
        _box(painter, (38, 95 + 7 * n, wide, 2.2), "#b9bac4", 1)


def _data(painter, colours):
    """The Sun as other telescopes saw it, on the X-rays of the day."""
    _box(painter, (0, 0, WIDTH, HEIGHT), colours["surface"])
    size, top = 42, 10
    for n in range(4):
        left = 10 + n * (size + 6.6)
        painter.save()
        path = QPainterPath()
        path.addRoundedRect(QRectF(left, top, size, size), 3, 3)
        painter.setClipPath(path, Qt.IntersectClip)
        _box(painter, (left, top, size, size), SKY)
        x, y = left + size / 2, top + size / 2
        if n == 0:  # (SDO/AIA 171 Å)
            disk(painter, x, y, 19, (0, "#8a5d17"), (0.72, "#b98228"), (0.8, "#8a5d17"), (1, "#00000000"))
            glow(painter, x - 5, y - 4, 5, "#ffd98a", 0.8)
            glow(painter, x + 7, y + 5, 3.5, "#ffd98a", 0.7)
        elif n == 1:  # (304 Å)
            disk(painter, x, y, 17, (0, "#a3321a"), (0.82, "#d1512c"), (0.88, "#8a2a14"), (1, "#00000000"))
            glow(painter, x + 4, y - 5, 4, "#ffb08a", 0.8)
        elif n == 2:  # (sunspots)
            disk(painter, x, y, 15.5, (0, "#e9e2d2"), (0.75, "#cfc5ae"), (1, "#8f8672"))
            for spot, tall, radius in ((-5, -4, 1.6), (-2.4, -3.4, 1.0), (6, 5, 1.4)):
                disk(painter, x + spot, y + tall, radius, (0, "#2a241c"), (1, "#5a5142"))
        else:  # (a coronagraph)
            disk(painter, x, y, 26, (0, "#4a76c8"), (0.45, "#33589f"), (1, "#0a1226"))
            glow(painter, x + 11, y - 9, 11, "#9fc2ff", 0.75)
            disk(painter, x, y, 8.5, (0, "#0a1226"), (1, "#0a1226"))
            painter.setPen(QPen(QColor("#ffffff"), 0.8))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(x, y), 4.2, 4.2)
            painter.setPen(Qt.NoPen)
        painter.restore()
    _line(painter, colours["edge"], [(10, 106), (WIDTH - 10, 106)], 1)
    _line(painter, colours["info"],
          _curve((10, 62, WIDTH - 20, 42), (0.12, 0.3), (0.38, 0.95), (0.7, 0.45), floor=0.1), 1.5)
    _line(painter, colours["accent_text"], [(82, 60), (82, 106)], 1.4)


PICTURES = {
    "window": _window, "composite": _composite, "strip": _strip, "all images": _all_images,
    "curves": _curves, "measure": _measure, "figure": _figure, "data": _data,
}
