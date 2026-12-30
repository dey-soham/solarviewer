"""
The curves of the window Light curves and spectra on screen: drawn as fine as the
pixels are, each with its name beside it where there is room, with the image on
the picture marked, and a readout under the mouse. They are moved and zoomed along
their axis as every plot is (ui/moved_plot.py).
"""

import math
from dataclasses import dataclass, field, replace

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import QLineF, QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QWidget

from ..dialogs.form import readable_number
from ..pipeline.spectra_profile import line_in_view
from ..pipeline.spectrum_canvas import FrequencyAxisItem, TimeAxisItem, log_ticks
from ..ui.moved_plot import MovedPlot
from ..ui.plot_theme import name_style, style_plot
from ..ui.styles import FONT_CAPTION, RADIUS, SPACE_S, SPACE_XS, text_font, theme_manager, themed
from ..ui.value_axis import ValueAxis, raised_html
from ..ui.value_rows import true_minus
from ..utils.words import superscript
from .time_map import spans

# px, of a curve; of the whole image's, which is wider: a region's that is equal lies on it, and both are seen
LINE, WIDE = 1.8, 4.0
POINT = 6  # px across, of a point
NEAR = 8  # px from the mark, or from a point, that count as on it
ROOM = 0.06  # of the values' range, above and below
NAMED = 6  # curves have their names beside them, at most: more are told apart in the list
PALE = 0.2  # how much of the other curves is seen while one of them is pointed out


def even_texts(values, spacing):
    """``values`` that are ``spacing`` apart, with just as many digits as tell
    them apart."""
    digits = max(0, math.ceil(-math.log10(spacing) - 1e-9)) if spacing > 0 else 0
    if abs(round(spacing, digits) - spacing) > 0.01 * spacing:
        digits += 1  # (2.5, 5.0 and 7.5, as Matplotlib has them in a figure)
    return [f"{value:,.{digits}f}" for value in values]


def key_pen(curve):
    """For the short piece of a line that is the key to ``curve``, before its name."""
    pen = QPen(QColor(curve.colour), 2.4)
    pen.setCapStyle(Qt.FlatCap if curve.dashed else Qt.RoundCap)
    if curve.dashed:
        pen.setDashPattern([2, 1.2])
    return pen


def sharp(x):
    """The middle of the pixel that ``x`` is in, where a thin line is not blurred."""
    return math.floor(x) + 0.5


@dataclass
class Curve:
    """Values along the plot's axis."""

    name: str
    colour: str
    positions: np.ndarray  # on the axis, ascending
    values: np.ndarray  # NaN where there is none
    gaps: np.ndarray = None  # of the steps from one to the next: nothing was measured there
    dashed: bool = False
    behind: bool = False  # it stands back: the whole image's, among regions
    joined: bool = True  # a line through the points
    dotted: bool = True  # the points themselves, while there is room for them
    errors: np.ndarray = None  # of the values, either way: NaN where they are not known
    places: np.ndarray = field(default=None, repr=False)  # what each point is, for whoever drew it
    apart: tuple = ()  # the numbers of the points that set no scale: of broken images (core/light_curve.standing_out)

    def __post_init__(self):
        if self.gaps is None:
            self.gaps = np.zeros(max(0, len(self.positions) - 1), bool)

    @property
    def broken(self):
        """x and y with the line broken where nothing was measured."""
        cut = np.flatnonzero(self.gaps) + 1
        return np.insert(self.positions, cut, np.nan), np.insert(self.values, cut, np.nan)

    def inside(self, low, high):
        """The points from one place on the axis to another, a slice."""
        return slice(int(np.searchsorted(self.positions, low, "left")), int(np.searchsorted(self.positions, high, "right")))

    def between(self, low, high):
        """Their values."""
        return self.values[self.inside(low, high)]

    def set_scale(self, low, high):
        """Whether each of them has a say in how long the axis is: all that are
        known, but those ``apart``, if there are others."""
        inside = self.inside(low, high)
        known = np.isfinite(self.values)
        some = known.copy()
        some[list(self.apart)] = False
        return some[inside] if some[inside].any() else known[inside]

    def past(self, points):
        """The same without those ``points``: it goes from the one before to the
        one after."""
        if not points:
            return self
        kept = np.delete(np.arange(len(self.positions)), points)
        gaps = np.logical_or.reduceat(self.gaps[: kept[-1]], kept[:-1]) if len(kept) > 1 else np.zeros(0, bool)
        return replace(self, positions=self.positions[kept], values=self.values[kept], gaps=gaps, apart=())

    def error_bars(self, low, high):
        """(x, y) of the bars of the points from ``low`` to ``high``: the two
        ends of each, one after the other."""
        part = self.inside(low, high)
        values, errors = self.values[part], self.errors[part]
        known = np.isfinite(values) & np.isfinite(errors)
        ends = np.stack([values - errors, values + errors], axis=-1)[known]
        return np.repeat(self.positions[part][known], 2), ends.ravel()


@dataclass
class Reading:
    """What there is at a place on the axis: ``title`` says which, and
    ``lines`` are (curve, value, its text)."""

    x: float
    title: str
    lines: list


def _reach(track, left, right, joined):
    """(the highest, the lowest) place of a curve, whose ``track`` is (x, y) in
    pixels, from ``left`` to ``right``; None where it is not there. It is a line, if
    its points are ``joined``."""
    x, y = track
    there = y[slice(*np.searchsorted(x, (left, right)))]
    if joined and len(x) and right >= x[0] and left <= x[-1]:
        there = np.concatenate([there, np.interp((max(left, x[0]), min(right, x[-1])), x, y)])
    return (float(there.min()), float(there.max())) if len(there) else None


class _Upright:
    """An axis at a side, whose values are all written within it: the edge of
    the plot would cut one at its very end in half."""

    def generateDrawSpecs(self, painter):
        specs = super().generateDrawSpecs(painter)
        if specs is None:
            return None
        (axis, ticks, texts), high = specs, self.size().height()
        texts = [
            (rect.translated(0, max(0, -rect.top()) - max(0, rect.bottom() - high)), flags, text)
            for rect, flags, text in texts
        ]
        return axis, ticks, texts


class Values(_Upright, ValueAxis):
    """The values: large and small ones in powers of ten, which the axis's
    name says (``power``)."""

    APART = 44  # px from a value to the next, at least

    def __init__(self, side="left"):
        super().__init__(side)
        self.enableAutoSIPrefix(False)
        self.logarithmic, self.power = False, 0
        self.empty = True  # no value is known: there is nothing to say

    def labelString(self):
        """Its name in HTML, the power of ten large enough to be read."""
        style = "; ".join(f"{name}: {value}" for name, value in self.labelStyle.items())
        return f"<span style='{style}'>{raised_html(self.labelText, FONT_CAPTION)}</span>"

    def tickSpacing(self, minVal, maxVal, size):
        least = abs(maxVal - minVal) * self.APART / max(size, 1)
        if not least > 0:
            return super().tickSpacing(minVal, maxVal, size)
        power = 10.0 ** math.floor(math.log10(least))
        return [(next(m * power for m in (1, 2, 5, 10) if m * power >= least), 0)]

    def tickValues(self, minVal, maxVal, size):
        if not self.logarithmic:
            return super().tickValues(minVal, maxVal, size)
        ticks = log_ticks(*sorted((minVal, maxVal)), size, apart=26)
        return [(1.0, [math.log10(value) for value in ticks])]

    def tickStrings(self, values, scale, spacing):
        if self.empty:
            return [""] * len(values)
        if self.logarithmic:
            return [readable_number(10.0**value, 6) for value in values]
        texts = even_texts([value / 10.0**self.power for value in values], spacing / 10.0**self.power)
        return list(map(true_minus, texts))


class _Labelled:
    """An axis that tells where its ``labels`` are, as rectangles in the scene."""

    labels = ()

    def generateDrawSpecs(self, painter):
        specs = super().generateDrawSpecs(painter)
        self.labels = [self.mapRectToScene(rect) for rect, _flags, _text in specs[2]] if specs is not None else []
        return specs


class _Times(_Labelled, TimeAxisItem):
    pass


class _Frequencies(_Labelled, FrequencyAxisItem):
    pass


class FrequenciesUp(_Upright, FrequencyAxisItem):
    """The frequencies in the place of the values."""

    empty = True  # as that of the values

    def __init__(self):
        super().__init__("left")

    def tickStrings(self, values, scale, spacing):
        return [""] * len(values) if self.empty else super().tickStrings(values, scale, spacing)


class Marks(QWidget):
    """What lies over the curves of ``plot`` and moves over them: the mark
    of the image on screen with its time, the readout under the mouse, the
    part being chosen. It keeps a picture of the plot to draw them on: the
    curves need not be drawn again for each step of the mouse."""

    KNOB = 5  # px, the radius of the mark's, as on the timeline
    ROW, NAME = 17, 200  # px, of the readout: a row, and how long a name may be there
    STRIP, KEY = 5, 24  # px, of the colours along the edge: how high, and how wide that of a frequency is at most
    AWAY = 4  # px, of the mark of a point beyond the scale: half its width, and how far it is from the edge
    HALO = 2  # px round a name, in which nothing else is seen
    PIECE, BEFORE = 12, 18  # px, of the key to a curve before its name: how long, and what room it has

    def __init__(self, plot):
        super().__init__(plot.viewport())
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self._plot = plot
        self._picture = None  # of the plot
        self._named = []  # where the names of the curves stand on it
        plot.scene().changed.connect(self.draw_anew)
        self.mark, self.mark_text = None, ""
        self.reading = self.pointer = self.chosen = None
        self.band = None  # (from, to) of the points that count for something
        self._keys = None  # (show_keys)
        self.setGeometry(plot.viewport().rect())
        self.show()

    def draw_anew(self, *_):
        """The plot is another."""
        self._picture = None
        self.update()

    def show_keys(self, keys):
        """The colours that what is at some places on the axis has on the
        image are along the top edge: (the places, their colours [place, 3] in
        bytes), or None."""
        if keys is not None or self._keys is not None:
            self._keys = keys
            self.draw_anew()

    def _plot_picture(self):
        ratio = self.devicePixelRatioF()
        if self._picture is None or self._picture.size() != self.size() * ratio:
            picture = QPixmap(self.size() * ratio)
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.transparent)  # (the view leaves out its last row)
            self._plot.scene().prepareForPaint()  # (as pyqtgraph's own view does)
            painter = QPainter(picture)
            self._plot.render(painter, QRectF(self.rect()), self.rect())
            self._paint_still(painter)
            painter.end()
            self._picture = picture
        return self._picture

    def _paint_still(self, painter):
        """What belongs to the plot, and does not go with the mouse."""
        if self._keys is not None:
            self._paint_keys(painter)
        painter.setRenderHint(QPainter.Antialiasing)
        self._paint_beyond(painter)
        self._paint_names(painter)
        painter.setOpacity(1)

    def paintEvent(self, _event):
        painter, palette, ground = QPainter(self), theme_manager.palette, self._plot.ground()
        painter.fillRect(self.rect(), QColor(palette["window"]))
        painter.drawPixmap(0, 0, self._plot_picture())
        painter.setRenderHint(QPainter.Antialiasing)
        if self.band is not None and self.chosen is None:
            self._paint_part(painter, palette, ground, self.band)
        if self.chosen is not None:
            self._paint_part(painter, palette, ground, self.chosen)
        self._paint_more(painter, palette, ground)
        low, high = self._plot.view
        if self.mark is not None and low <= self.mark <= high:
            self._paint_mark(painter, palette, ground)
        if self.reading is not None and self.pointer is not None and self.chosen is None:
            self._paint_reading(painter, palette, ground)
        painter.end()

    def _paint_keys(self, painter):
        (x, colours), screen, ground = self._keys, self._plot._screen, self._plot.ground()
        low, high = self._plot.in_sight
        left, wide = screen(low).x(), (screen(high).x() - screen(low).x()) / (high - low)
        starts, ends = (left + wide * (edge - low) for edge in spans(x))
        if not self._plot.along_time:  # (the times run on, and their colours with them)
            middles = left + wide * (np.asarray(x) - low)
            starts, ends = np.maximum(starts, middles - self.KEY / 2), np.minimum(ends, middles + self.KEY / 2)
        ends = np.maximum(ends, starts + 1)
        columns = np.arange(math.ceil(ground.left()), math.floor(ground.right())) + 0.5
        at = np.maximum(np.searchsorted(starts, columns, "right") - 1, 0)
        there = (columns >= starts[at]) & (columns < ends[at])
        strip = np.zeros((len(columns), 4), np.uint8)
        strip[there] = np.insert(colours[at[there]], 3, 255, axis=1)
        painter.drawImage(
            QRectF(columns[0] - 0.5, ground.top(), len(columns), self.STRIP),
            QImage(strip.tobytes(), len(columns), 1, 4 * len(columns), QImage.Format_RGBA8888),
        )

    def _paint_beyond(self, painter, edge=Qt.NoPen):
        """An arrow at the edge towards each point that is beyond the scale, as
        the timeline has it."""
        painter.setPen(edge)
        painter.setBrush(QColor(theme_manager.palette["warning"]))
        for box, above in self._arrows():
            tip, foot = (box.top(), box.bottom()) if above else (box.bottom(), box.top())
            painter.drawPolygon(
                QPointF(box.center().x(), tip), QPointF(box.left(), foot), QPointF(box.right(), foot),
            )

    def _arrows(self):
        """(where it is, whether it points up) of each."""
        ground, away, high = self._plot.ground(), self.AWAY, 1.7 * self.AWAY
        return [
            (QRectF(
                self._plot._screen(x).x() - away, ground.top() + away if above else ground.bottom() - away - high, 2 * away, high,
            ), above)
            for x, above in self._plot.beyond
        ]

    def _paint_names(self, painter):
        """The name of each curve beside it, after a piece of its line: written in its colour
        most of them would be too pale to read."""
        font, palette, self._named = text_font(FONT_CAPTION, "medium"), theme_manager.palette, []
        metrics = QFontMetricsF(font)
        for curve, box in self.names(font):
            self._named.append(box)
            line, name, pen = box.top() + metrics.ascent(), QPainterPath(), key_pen(curve)
            name.addText(box.left() + self.BEFORE, line, font, curve.name)
            key = QLineF(box.left() + 1, line - metrics.xHeight() / 2, box.left() + 1 + self.PIECE, line - metrics.xHeight() / 2)
            painter.setOpacity(PALE if self._plot.pointed_out not in (None, curve) else 1)
            halo = QPen(QColor(palette["surface"]), 2 * self.HALO, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.strokePath(name, halo)
            painter.fillPath(name, QColor(palette["text"]))
            halo.setWidthF(pen.widthF() + 2 * self.HALO)
            for stroke in (halo, pen):
                painter.setPen(stroke)
                painter.drawLine(key)

    def names(self, font=None):
        """(a curve, where its name stands) of those that have room for it: as far
        to the right as there is, over or under the curve, away from all others."""
        plot, metrics = self._plot, QFontMetricsF(font or text_font(FONT_CAPTION, "medium"))
        ground, found = plot.ground().adjusted(SPACE_S, SPACE_XS, -SPACE_S, -SPACE_XS), []
        named = [curve for curve in plot.curves if curve.name]
        if not 1 < len(named) <= NAMED:
            return found  # (the only one needs none)
        tracks = [(curve, plot.track_of(curve)) for curve in plot.curves]
        arrows = [box for box, _above in self._arrows()]
        nameless = []  # those that found none, so far
        for curve in named:
            size = self.BEFORE + metrics.horizontalAdvance(curve.name), metrics.height()
            box = self._room_beside(tracks, curve, size, ground, [*arrows, *(taken for _curve, taken in found)], nameless)
            if box is not None:
                found.append((curve, box))
            else:
                nameless.append(curve)
        return found

    def _room_beside(self, tracks, curve, size, ground, taken, nameless):
        """Where the name of ``curve``, of that ``size``, has room: the QRectF
        farthest to the right where the curve is level, or None. Where another lies
        on the curve, whose name it could be as well, it is only without another place,
        and not at all if that is one of the ``nameless``, which are drawn over it."""
        (width, height), best = size, None
        away = POINT / 2 + self.HALO  # (it covers none of the points)
        (mine,) = (track for other, track in tracks if other is curve)
        others = []
        for other, track in tracks:
            if other is not curve:
                # (a line through its own points, which has no name, is none that it could be taken for)
                near = 2 * away if other.name or other.colour != curve.colour else 0
                others.append((track, other.joined, near if any(other is one for one in nameless) else away - 0.5, near))
        for right in np.arange(ground.right(), ground.left() + width, -width / 3):
            left = right - width
            reach = _reach(mine, left - away, right + away, curve.joined)
            if reach is None:
                continue
            over = [
                (found, *gaps) for track, joined, *gaps in others
                if (found := _reach(track, left - away, right + away, joined)) is not None
            ]
            for top in (reach[0] - away - height, reach[1] + away):
                box = QRectF(left, top, width, height)
                apart = box.adjusted(-SPACE_S, 0, SPACE_S, 0)  # (two names in a row are two)
                if not ground.contains(box) or any(apart.intersects(other) for other in taken):
                    continue
                gaps = [(max(high - box.bottom(), box.top() - low), least, near) for (high, low), least, near in over]
                if any(gap < least for gap, least, _near in gaps):
                    continue
                cost = (ground.right() - right) / 8 + reach[1] - reach[0] + 1000 * any(gap < near for gap, _least, near in gaps)
                if best is None or cost < best[0]:
                    best = cost, box
        return best and best[1]

    def _paint_more(self, painter, palette, ground):
        """What else is on the plot, under the mark."""

    def _paint_part(self, painter, palette, ground, part):
        left, right = (self._plot._screen(x).x() for x in part)
        fill = QColor(palette["accent_text"])
        fill.setAlphaF(0.16 if part is self.chosen else 0.09)
        painter.fillRect(QRectF(left, ground.top(), right - left, ground.height()), fill)
        painter.setPen(QPen(QColor(palette["accent_text"]), 1))
        for x in (sharp(left), sharp(right)):
            painter.drawLine(QPointF(x, ground.top()), QPointF(x, ground.bottom()))

    def _upright(self, painter, x, ground):
        """A line at ``x`` from the top to the foot, which goes behind the names of the curves."""
        top = ground.top() + 1
        for box in sorted(self._named, key=QRectF.top):
            if box.left() - self.HALO <= x <= box.right() + self.HALO:
                painter.drawLine(QPointF(x, top), QPointF(x, box.top()))
                top = box.bottom()
        painter.drawLine(QPointF(x, top), QPointF(x, ground.bottom()))

    def _paint_mark(self, painter, palette, ground):
        """As the timeline marks the image on screen."""
        x = sharp(self._plot._screen(self.mark).x())
        painter.setPen(QPen(QColor(palette["text"]), 1))
        self._upright(painter, x, ground)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette["text"]))
        painter.drawEllipse(QPointF(x, ground.bottom()), self.KNOB, self.KNOB)
        if not self.mark_text:
            return
        metrics = QFontMetricsF(text_font(FONT_CAPTION))
        width, height = metrics.horizontalAdvance(self.mark_text) + 2 * SPACE_XS, metrics.height() + 2
        left = min(max(x - width / 2, 0), self.width() - width)
        box = QRectF(left, ground.bottom() + self.KNOB + 1, width, height)
        for label in self._plot.getAxis("bottom").labels:  # (none is half under it)
            label = QRectF(self._plot.mapFromScene(label).boundingRect()).adjusted(-1, 0, 1, 0)
            if label.intersects(box.adjusted(-SPACE_XS, 0, SPACE_XS, 0)):
                painter.fillRect(label, QColor(palette["window"]))
        painter.setBrush(QColor(palette["accent_soft"]))
        painter.drawRoundedRect(box, 3, 3)
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text"]))
        painter.drawText(box, Qt.AlignCenter, self.mark_text)

    def _paint_reading(self, painter, palette, ground):
        reading, plot = self.reading, self._plot
        x = plot._screen(reading.x).x()
        line = QColor(palette["text"])
        line.setAlphaF(0.3)  # (the mark is the stronger one)
        painter.setPen(QPen(line, 1))
        self._upright(painter, sharp(x), ground)
        for curve, value, _text in reversed(reading.lines):  # (the first on top, as the curves are)
            height = float(plot._heights(np.array([value]))[0])
            if math.isfinite(height):
                painter.setPen(QPen(QColor(palette["window"]), 2))
                painter.setBrush(QColor(curve.colour))
                painter.drawEllipse(plot._screen(reading.x, height), POINT / 2 + 1, POINT / 2 + 1)
        under = plot.curve_under(self.pointer)
        lines = self._lines_with_room(reading.lines, ground, under)
        rows, lit = [], next((at for at, (curve, *_rest) in enumerate(lines) if curve is under), None)
        for curve, _value, text in lines:
            pen = plot._pen(curve)
            pen.setWidthF(2.0)
            rows.append((pen, curve.name, text))
        if len(lines) < len(reading.lines):
            rows.append((None, f"and {len(reading.lines) - len(lines)} more", ""))
        self._paint_box(painter, palette, ground, x, reading.title, rows, lit if len(reading.lines) > 1 else None)

    def _lines_with_room(self, lines, ground, under):
        """As many of the reading's ``lines`` as the plot is high for: that of the curve
        ``under`` the pointer, and those of the nearest to it."""
        room = max(1, int((ground.height() - 4 * SPACE_XS - 2) / self.ROW) - 1)  # (under the title)
        if len(lines) <= room:
            return lines
        plot, away = self._plot, []
        heights = plot._heights(np.array([value for _curve, value, _text in lines])).tolist()
        for at, ((curve, *_rest), height) in enumerate(zip(lines, heights)):
            far = abs(plot._screen(0, height).y() - self.pointer.y()) if math.isfinite(height) else math.inf
            away.append((curve is not under, far, at))
        return [lines[at] for at in sorted(at for *_far, at in sorted(away)[: max(1, room - 1)])]

    def _paint_box(self, painter, palette, ground, x, title, rows, lit=None):
        """What there is at ``x``: a ``title`` over ``rows`` of (the pen of the
        line that is a key to it, or None; a name; a text), of which one may be ``lit``."""
        font = text_font(FONT_CAPTION)
        metrics = QFontMetricsF(font)
        rows = [(pen, metrics.elidedText(name, Qt.ElideRight, self.NAME), text) for pen, name, text in rows]
        name_width = max((metrics.horizontalAdvance(name) for _pen, name, _text in rows), default=0)
        text_width = max((metrics.horizontalAdvance(text) for _pen, _name, text in rows), default=0)
        key = 14 if any(pen is not None for pen, _name, _text in rows) else -SPACE_S
        inner = key + SPACE_S + name_width + 2 * SPACE_S + text_width
        width = max(inner, metrics.horizontalAdvance(title)) + 2 * SPACE_S
        height = self.ROW * (1 + len(rows)) + 2 * SPACE_XS + 2
        left = x + 14 if x + 14 + width <= ground.right() else x - 14 - width
        top = min(max(self.pointer.y() - height / 2, ground.top() + SPACE_XS), ground.bottom() - height - SPACE_XS)
        box = QRectF(max(left, 0), max(top, 0), width, height)
        painter.setPen(QPen(QColor(palette["line"]), 1))
        painter.setBrush(QColor(palette["overlay"]))
        painter.drawRoundedRect(box, RADIUS, RADIUS)
        row = QRectF(box.left() + SPACE_S, box.top() + SPACE_XS + 1, width - 2 * SPACE_S, self.ROW)
        painter.setFont(font)
        painter.setPen(QColor(palette["text"]))
        painter.drawText(row, Qt.AlignLeft | Qt.AlignVCenter, title)
        for at, (pen, name, text) in enumerate(rows):
            row.translate(0, self.ROW)
            if at == lit:
                painter.fillRect(QRectF(box.left() + 1, row.top(), box.width() - 2, self.ROW), QColor(palette["accent_soft"]))
            if pen is not None:
                painter.setPen(pen)
                painter.drawLine(QPointF(row.left(), row.center().y()), QPointF(row.left() + key, row.center().y()))
            painter.setPen(QColor(palette["text" if at == lit else "text_3"]))
            painter.drawText(row.adjusted(key + SPACE_S, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, name)
            painter.setPen(QColor(palette["text"]))
            painter.drawText(row, Qt.AlignRight | Qt.AlignVCenter, text)


class SeriesPlot(MovedPlot):
    """Curves over the times of images, or over their frequencies. Its owner is asked by
    ``tell(x)`` for the Reading at a place, and hears of what the user does. Hear of
    ``clicked`` and ``let_go`` by queued connections: opening an image takes a while, in
    which pyqtgraph must not be in the middle of an event."""

    clicked = pyqtSignal(float, object)  # where on the axis; (curve, which of its points) if on one
    over, values_axis = Marks, Values  # the classes of what lies over it, and of the axis at its left
    dragged = pyqtSignal(float)  # the mark, to there
    let_go = pyqtSignal(float)  # and where it was let go
    part_chosen = pyqtSignal(object)  # (from, to) of the axis that somebody has come to rest at; None: all of it
    points_taken = pyqtSignal(float, float)  # from there to there, by a drag
    takes_points = False  # that is what the left button does, and it does not move the plot
    pointed = pyqtSignal(object)  # where on the axis the readout is; None: there is none

    def __init__(self, along_time=True):
        axis = (_Times if along_time else _Frequencies)("bottom")
        axis.enableAutoSIPrefix(False)
        super().__init__({"bottom": axis, "left": self.values_axis()})
        for side in ("bottom", "left"):
            self.getAxis(side).setZValue(-1)  # (their grid is under the curves)
        self.setMouseEnabled(False, False)
        self.along_time = along_time
        self.tell = lambda *place: None
        self.curves = ()
        self.whole = self.view = (0.0, 1.0)  # of the axis: all of it, and the part in view
        self.logarithmic = False
        self._name, self._unit = "", ""
        self.values_label, self.power = "", 0  # the name of the values' axis, and the power of ten it says
        self._out = None  # the curve that is pointed out, in the list of them
        self._lines, self._points, self._bars = [], [], []  # the items the curves are drawn with, used again
        self._dragging = None  # "mark", or where the points being taken begin
        self.marks = self.over(self)
        self.scene().sigMouseMoved.connect(self._hover)
        self.getViewBox().sigResized.connect(self._draw)
        self.moves.rested.connect(lambda: self.part_chosen.emit(None if self.moves.is_whole() else self.view))
        themed(self, self._restyle)

    # -------------------------------------------------------- what it shows
    def show_curves(self, curves, whole, view=None):
        """Draw ``curves`` over the axis that goes from ``whole[0]`` to ``whole[1]``, the
        part ``view`` of it in view (see ``take_axis``)."""
        self.curves = tuple(curves)
        self.take_axis(whole, view)
        self._draw()

    def take_axis(self, whole, view=None):
        """The axis goes over the ``whole``, with the part ``view`` of it in view. None:
        that is the plot's own affair, and what was in view stays; and so it does while
        somebody moves it."""
        if whole != self.whole:
            self.whole, self.view = whole, view or whole
        elif view is not None and not self.moves.moving:
            self.view = view

    def look_at(self, low, high):
        """(ui/plot_moves.py)"""
        self.view = low, high
        self._draw()

    def name_values(self, name, unit, logarithmic):
        """What the values are: "Peak", "Jy/beam", and whether their axis is
        logarithmic."""
        self._name, self._unit, self.logarithmic = name, unit, logarithmic

    def name_axis(self, text):
        axis = self.getAxis("bottom")
        axis.setLabel(text, **name_style(theme_manager.palette))

    def _heights(self, values):
        """Where on the plot ``values`` are."""
        if not self.logarithmic:
            return values
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where(values > 0, np.log10(np.where(values > 0, values, 1.0)), np.nan)

    @property
    def in_sight(self):
        """(from, to) on the axis at the edges of the plot: a little beyond
        the part in view."""
        low, high = self.view
        room = 0.01 * (high - low) or 0.5
        return low - room, high + room

    def _draw(self, *_):
        low, high = self.view
        box = self.getViewBox()
        box.setXRange(*self.in_sight, padding=0)
        self._fit_values()
        self._draw_curves(low, high, max(100, int(box.width())))
        self.marks.draw_anew()
        self._read_again()
        self.moves.follow()

    def _draw_curves(self, low, high, columns):
        while len(self._lines) < len(self.curves):
            line, points = pg.PlotCurveItem(connect="finite", antialias=True), pg.ScatterPlotItem(pen=None)
            bars = pg.PlotCurveItem(connect="pairs")
            for item in (line, points, bars):
                self.addItem(item, ignoreBounds=True)
            self._lines.append(line)
            self._points.append(points)
            self._bars.append(bars)
        for at, (line, points, bars) in enumerate(zip(self._lines, self._points, self._bars)):
            curve = self.curves[at] if at < len(self.curves) else None
            line.setVisible(curve is not None)
            points.setVisible(curve is not None)
            bars.setVisible(curve is not None and curve.errors is not None)
            if curve is None:
                continue
            curve = curve.past([point for point, _above in self._beyond(curve)])
            drawn = replace(curve, values=self._heights(curve.values))
            inside = curve.inside(low, high)
            count = inside.stop - inside.start
            if curve.errors is not None:
                # (thinner than the curve, or they are a band where they stand close)
                colour = QColor(curve.colour)
                colour.setAlphaF(0.55 if count * 4 < columns else 0.3)
                bars.setData(*curve.error_bars(low, high), pen=pg.mkPen(colour, width=1))
            x = y = np.array([])
            if curve.joined:
                x, y = line_in_view(drawn, self.in_sight, columns)
                # Piece by piece, as thick lines are drawn many times faster (the
                # dashes need the whole of it). Several values in each column of
                # pixels make a band, whose edge needs no smoothing
                line.setSegmentedLineMode("off" if curve.dashed else "on")
            line.setData(x, y, pen=self._pen(curve), antialias=count <= 2 * columns)
            if not curve.dotted:
                points.setData([], [])
            elif not curve.joined or count * (POINT + 1) < columns:
                x, y = drawn.positions[inside], drawn.values[inside]
                known = np.isfinite(y)
                size = POINT if count * (POINT + 1) < 2 * columns else 4
                points.setData(x[known], y[known], size=size, brush=pg.mkBrush(curve.colour))
            else:
                # Those between two that are not known have no line to show them
                known = np.isfinite(np.concatenate([[np.nan], y, [np.nan]]))
                alone = np.flatnonzero(known[1:-1] & ~known[:-2] & ~known[2:])
                points.setData(x[alone], y[alone], size=3, brush=pg.mkBrush(curve.colour))
        self._order()

    @property
    def pointed_out(self):
        """The curve that stands out of the others, or None."""
        return self._out if any(curve is self._out for curve in self.curves) else None

    def point_out(self, curve):
        """``curve`` stands out of the others, which are pale; None: none does."""
        if curve is not self._out:
            self._out = curve
            self._order()

    def _order(self):
        """The first of the curves lies on top, and the one that is pointed out over all."""
        out, stands = self.pointed_out, True
        for at, (curve, line, points, bars) in enumerate(zip(self.curves, self._lines, self._points, self._bars)):
            if out is not None and curve.name:  # (a line through its points has none, and comes after it)
                stands = curve is out
            depth = -2 * at - (200 if curve.behind else 0) + (1000 if out is not None and stands else 0)
            for item, over in ((line, 0), (points, 1), (bars, -0.5)):
                item.setZValue(depth + over)
                item.setOpacity(1 if stands else PALE)
        self.marks.draw_anew()

    @staticmethod
    def _pen(curve):
        pen = QPen(QColor(curve.colour), WIDE if curve.behind else LINE)
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        if curve.dashed:
            pen.setCapStyle(Qt.FlatCap)
            pen.setDashPattern([4, 3])
        return pen

    def _fit_values(self):
        """The values' axis is as long as those in view need, always."""
        low = high = None
        for curve in self.curves:
            values = self._heights(curve.between(*self.view))
            known = np.isfinite(values) & curve.set_scale(*self.view)
            values = values[known]
            if len(values):
                over = 0
                if curve.errors is not None:  # (a few far longer than the others would leave the curve flat)
                    over = np.nan_to_num(curve.errors[curve.inside(*self.view)][known])
                    over = np.minimum(over, max(np.ptp(values), 2 * np.median(over)))
                bottom, top = (values - over).min(), (values + over).max()
                low = bottom if low is None else min(low, bottom)
                high = top if high is None else max(high, top)
        axis = self.getAxis("left")
        axis.empty = low is None
        if axis.empty:
            low, high = (0.0, 1.0)
        room = ROOM * (high - low) or (0.2 if self.logarithmic else 0.05 * abs(high) or 1.0)
        self.getViewBox().setYRange(float(low - room), float(high + room), padding=0)
        self.values_label, self.power = self.name_scale(axis, self._name, self._unit, low, high, self.logarithmic)

    def label_of(self, name):
        """The label of the values' axis with ``name`` for them, as a file calls them."""
        return name + self.values_label[len(self._name) :]

    @staticmethod
    def name_scale(axis, name, unit, low, high, logarithmic):
        """The ``axis`` has values from ``low`` to ``high`` (their logarithms, if
        it is ``logarithmic``) of that ``name``, in ``unit``. Returns (what it is
        called, the power of ten that it says)."""
        size, power = max(abs(low), abs(high)), 0
        if not logarithmic and size > 0 and not 1e-2 <= size < 1e5:
            power = 3 * math.floor(math.log10(size) / 3)
        unit = " ".join(filter(None, (f"10{superscript(power)}" if power else "", unit)))
        called = f"{name} ({unit})" if unit else name
        axis.logarithmic, axis.power = logarithmic, power
        axis.picture = None
        axis.setLabel(called, **name_style(theme_manager.palette))
        return called, power

    # -------------------------------------------------------- the image on screen
    def set_mark(self, x, text=""):
        """Mark ``x``, the image on the viewer's screen, as ``text``; None:
        it is not on this axis."""
        self.marks.mark, self.marks.mark_text = x, text
        self.marks.update()

    def _screen(self, x, y=0.0):
        """A place on the plot in this widget's pixels."""
        return self.viewportTransform().map(self.getViewBox().mapViewToScene(QPointF(x, y)))

    def track_of(self, curve):
        """(x, y) in this widget's pixels of the points of ``curve`` in view."""
        curve = curve.past([point for point, _above in self._beyond(curve)])
        inside, ground = curve.inside(*self.view), self.ground()
        (left, right), (bottom, top) = self.getViewBox().viewRange()
        x, heights = curve.positions[inside], self._heights(curve.values[inside])
        known = np.isfinite(heights)
        x = ground.left() + (x[known] - left) * ground.width() / (right - left or 1.0)
        y = ground.bottom() - (heights[known] - bottom) * ground.height() / (top - bottom or 1.0)
        return x, y

    def curve_under(self, point):
        """The curve that has a name and passes nearest to ``point``, in this widget's
        pixels, or None where none is near."""
        found = None
        for curve in self.curves:
            if not curve.name:
                continue
            track = self.track_of(curve)
            reach = _reach(track, point.x() - NEAR / 2, point.x() + NEAR / 2, curve.joined)
            if reach is None:
                continue
            away = max(0, reach[0] - point.y(), point.y() - reach[1]), abs(float(np.interp(point.x(), *track)) - point.y())
            if away[0] <= NEAR and (found is None or away < found[0]):
                found = away, curve
        return found and found[1]

    def _beyond(self, curve):
        """(which point it is, whether it is above) of each point of ``curve``
        that set no scale, and has no place on that."""
        bottom, top = self.getViewBox().viewRange()[1]
        heights = self._heights(curve.values[list(curve.apart)]).tolist()
        return [(point, height > top) for point, height in zip(curve.apart, heights) if not bottom <= height <= top]

    @property
    def beyond(self):
        """(where it is on the axis, whether it is above) of each such point in
        view, of any curve."""
        low, high = self.view
        found = {(float(curve.positions[at]), above) for curve in self.curves for at, above in self._beyond(curve)}
        return sorted((x, above) for x, above in found if low <= x <= high)

    # -------------------------------------------------------- the mouse
    def _on_mark(self, scene_position):
        """Whether the mark is under the mouse."""
        mark = self.marks.mark
        if mark is None or not self.view[0] <= mark <= self.view[1]:
            return False
        return abs(self._screen(mark).x() - self.mapFromScene(scene_position).x()) <= NEAR

    def _cursor_at(self, scene_position):
        on_mark = self._dragging == "mark" or not self.moves.pulls and self._on_mark(scene_position)
        return Qt.SizeHorCursor if on_mark else super()._cursor_at(scene_position)

    def _hover(self, scene_position):
        inside = self.getViewBox().sceneBoundingRect().contains(scene_position)
        self.viewport().setCursor(self._cursor_at(scene_position) if inside else Qt.ArrowCursor)
        self.marks.pointer = QPointF(self.mapFromScene(scene_position)) if inside else None
        self._read_again()

    def _read_again(self):
        """Say what there is under the mouse now."""
        at = self.marks.pointer
        there = at is not None and self.curves
        self.marks.reading = reading = self.tell(self._at(self.mapToScene(at.toPoint()))) if there else None
        self.pointed.emit(reading and reading.x)
        self.marks.update()

    def leaveEvent(self, event):
        self.marks.pointer = None
        self._read_again()
        super().leaveEvent(event)

    def click(self, ev):
        if ev.button() == Qt.LeftButton and not ev.double():
            self.clicked.emit(self._at(ev.scenePos()), self._point_at(ev.scenePos()))
        else:
            super().click(ev)

    def _point_at(self, scene_position):
        """(curve, which of its points) under the mouse, or None."""
        here, found = self.mapFromScene(scene_position), None
        for curve in self.curves:
            x = self._at(scene_position)
            near = int(np.clip(np.searchsorted(curve.positions, x), 0, max(0, len(curve.positions) - 1)))
            for at in range(max(0, near - 3), min(len(curve.positions), near + 4)):
                height = float(self._heights(np.array([curve.values[at]]))[0])
                if math.isfinite(height):
                    place = self._screen(curve.positions[at], height)
                    far = math.hypot(place.x() - here.x(), place.y() - here.y())
                    if far <= NEAR and (found is None or far < found[0]):
                        found = far, curve, at
        return found and found[1:]

    def drag(self, ev):
        """The mark follows the mouse from where it is. Elsewhere the left button takes the
        points it goes over, where they are wanted for something; or it is as in every plot."""
        if ev.isStart():
            start, left = ev.buttonDownScenePos(), ev.button() == Qt.LeftButton
            self._dragging = "mark" if left and self._on_mark(start) else self._at(start) if left and self.takes_points else None
        held, ends, (low, high) = self._dragging, ev.isFinish(), self.view
        if held is None:
            super().drag(ev)
            return
        if ends:
            self._dragging = None
        x = min(max(self._at(ev.scenePos()), low), high)
        if held == "mark":
            (self.let_go if ends else self.dragged).emit(x)
            return
        part = tuple(sorted((min(max(held, low), high), x)))
        self.show_part(None if ends else part)
        if ends and part[1] > part[0]:
            self.points_taken.emit(*part)

    def show_part(self, part):
        self.marks.chosen = part
        self.marks.update()

    @property
    def mark_held(self):
        """Whether the user has the mark in hand."""
        return self._dragging == "mark"

    def keyPressEvent(self, event):
        event.ignore()  # (the keys are the window's: the view would eat the arrows)

    # -------------------------------------------------------- the look
    def _restyle(self, palette):
        """In the theme, as the dynamic spectrum viewer's profiles, with a grid."""
        style_plot(self, palette)
        for side in ("left", "bottom"):
            axis = self.getAxis(side)
            axis.setTickPen(pg.mkPen(palette["line"], width=1))
            axis.setStyle(tickAlpha=None)
            axis.setGrid(130)
        self.marks.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "marks"):
            self.marks.setGeometry(self.viewport().rect())
