"""
The day's indices as strips on the window's time column: Kp with Hp30, Dst and
the solar wind. Each follows the day band's zoom and cursor, and whatever the
mouse does on one works as it does on the band.
"""

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QPen
from PyQt5.QtWidgets import QVBoxLayout, QWidget

from ..solar_context.realtime_data import g_scale
from ..ui.plot_window import how_to_go_about
from ..ui.styles import FONT_CAPTION, SPACE_S, SPACE_XS, text_font, theme_manager
from ..ui.value_rows import true_minus
from .day_axis import HINT, SCALE_INSET, KeptPicture, draw_curve
from .radio_spectra_tab import TimeRow

STRIP_GAP = 2
GUTTER_LINE = 15
KP_HEIGHT, KP_LOW = 50, 40  # and at least, in a low window
LABEL_HEIGHT = 14  # of a bar's
STRIP_HEIGHT, STRIP_LOW = 38, 31
GROWN = 2.5  # times that at most, in a high window
KP_MOST = 9


def kp_text(value):
    """A Kp value in the thirds it is given in: 2, 2+, 3-."""
    if not 0 <= value <= KP_MOST:  # (and not a NaN)
        return "—"
    thirds = round(value * 3)
    return f"{(thirds + 1) // 3}" + {0: "", 1: "+", 2: "-"}[thirds % 3]


def storm_tone(kp_max):
    """The one rule for a tone here: none below G1, so that a quiet day reads
    as quiet."""
    level = g_scale(kp_max)
    return "error" if level >= 3 else "warning" if level else None


def g_level(kp):
    """G1 to G5 for a Kp, "" below G1."""
    level = g_scale(kp)
    return f"G{level}" if level else ""


def points_of(values, hours, x, y, numbers, stepped):
    """For draw_curve, those ``numbers`` of ``values`` that are so many ``hours`` apart;
    ``stepped``: each is one of all the time to the next."""
    for number in numbers:
        value = values[number]
        if value is None:
            yield None
            continue
        yield QPointF(x(number * hours), y(value))
        if stepped:
            yield QPointF(x((number + 1) * hours), y(value))


class IndexStrip(TimeRow):
    """One index: its name, its reading at the cursor (or its extreme over the
    day) and its scale in the gutter, the values on the column, or a sentence."""

    def __init__(self, axis, name, unit, tip, heights=(STRIP_LOW, STRIP_HEIGHT), parent=None):
        super().__init__(axis, parent)
        self.name, self.unit = name, unit
        self.heights = tuple(height + STRIP_GAP for height in heights)  # the least, and where there is room
        self.text = ""  # what it says while it has no values
        self.trouble = False
        self.setFixedHeight(self.heights[1])
        self.setCursor(Qt.CrossCursor)
        self._tip = tip
        self._explain()
        axis.moves.changed.connect(self._explain)
        for signal in (axis.window_changed, axis.cursor_changed, axis.column_changed):
            signal.connect(self.update)

    def _explain(self):
        self.setToolTip(f"{self._tip}\n{HINT.format(how_to_go_about(self.axis.moves))}")

    def has_values(self):
        raise NotImplementedError

    def clear(self, text="", trouble=False):
        self.text, self.trouble = text, trouble
        self.update()

    def value_text_at(self, hours):
        """What it is at ``hours``, or "no data"."""
        raise NotImplementedError

    def told_at(self, hours):
        return hours, self.value_text_at(hours) if self.has_values() else "", None

    def largest(self):
        """Its extreme over the day, "" if none of its values is known."""
        raise NotImplementedError

    def reading(self):
        """The gutter's second line."""
        return self.largest() if self.axis.cursor is None else self.value_text_at(self.axis.cursor)

    def scale(self):
        """``(top, bottom)`` of the column, as text."""
        return "", ""

    def paint_row(self, painter, width, height, left, right, start, end, palette):
        painter.setRenderHint(painter.Antialiasing)
        body = QRectF(left, 0, right - left, height - STRIP_GAP - 1)
        gutter = QRectF(0, 0, left - SPACE_S, body.height())
        painter.setFont(text_font(FONT_CAPTION, "medium"))
        painter.setPen(QColor(palette["text"]))
        painter.drawText(gutter, Qt.AlignTop | Qt.AlignLeft, self.name)
        painter.setPen(QColor(palette["line"]))
        painter.drawRect(body)
        if not self.has_values():
            painter.setFont(text_font(FONT_CAPTION))
            painter.setPen(QColor(palette["warning" if self.trouble else "text_3"]))
            painter.drawText(body.adjusted(SPACE_S, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text)
            return
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_3"]))
        painter.drawText(gutter.adjusted(0, GUTTER_LINE, 0, 0), Qt.AlignTop | Qt.AlignLeft, self.reading())
        top, bottom = self.scale()
        numbers = gutter.adjusted(0, 0, SPACE_S - SCALE_INSET, 0)
        painter.drawText(numbers, Qt.AlignTop | Qt.AlignRight, top)
        painter.drawText(numbers, Qt.AlignBottom | Qt.AlignRight, bottom)
        painter.save()
        painter.setClipRect(body)
        scale = (right - left) / (end - start)
        self.paint_values(painter, body, lambda hours: left + (hours - start) * scale, palette)
        painter.restore()


class SeriesStrip(IndexStrip):
    """A curve from values at a fixed step. ``zero``: its scale holds zero, and
    the line is drawn; ``levels``: dotted lines worth having."""

    def __init__(self, axis, name, unit, tip, least, most, digits=0, zero=False, stepped=False, extreme=max,
                 levels=(), parent=None):
        super().__init__(axis, name, unit, tip, parent=parent)
        self.values = None
        self.step = 1  # minutes
        self.least, self.most = least, most  # the scale goes no narrower
        self.digits, self.zero, self.stepped, self.extreme = digits, zero, stepped, extreme
        self.levels = levels
        self.low, self.high = least, most
        self._curve = KeptPicture()

    def has_values(self):
        return self.values is not None

    def set_values(self, values, step):
        self.values, self.step, self.text = values, step, ""
        known = [value for value in values if value is not None] or [self.least]
        pad = 0.08 * ((max(known) - min(known)) or 1)
        self.low = self.least if min(known) >= self.least else min(known) - pad
        self.high = self.most if max(known) <= self.most else max(known) + pad
        self.update()

    def clear(self, text="", trouble=False):
        self.values = None
        super().clear(text, trouble)

    def _value_text(self, value):
        return true_minus(f"{value:.{self.digits}f} {self.unit}")

    def _index_at(self, hours):
        """Of the value at ``hours``: the one that is over them, or on a curve the nearest."""
        steps = hours * 60 / self.step
        return min(int(steps) if self.stepped else round(steps), len(self.values) - 1)

    def value_text_at(self, hours):
        value = self.values[self._index_at(hours)]
        return "no data" if value is None else self._value_text(value)

    def told_at(self, hours):
        if not self.has_values():
            return super().told_at(hours)
        index = self._index_at(hours)
        value = self.values[index]
        point = None if value is None else (self._height_of(value), theme_manager.palette["curve"])
        return hours if self.stepped else index * self.step / 60, self.value_text_at(hours), point

    def largest(self):
        known = [value for value in self.values if value is not None]
        word = "max" if self.extreme is max else "min"
        return f"{word} {self._value_text(self.extreme(known))}" if known else ""

    def scale(self):
        return true_minus(f"{self.high:.0f}"), true_minus(f"{self.low:.0f}")

    def _height_of(self, value):
        """Where on the strip that is."""
        bottom = self.height() - STRIP_GAP - 1
        return bottom - 2 - (value - self.low) / (self.high - self.low) * (bottom - 4)

    def paint_values(self, painter, body, x, palette):
        y = self._height_of
        for level in self.levels:
            if self.low <= level <= self.high:
                painter.setPen(QPen(QColor(palette["line"]), 1, Qt.DotLine))
                painter.drawLine(QPointF(body.left(), y(level)), QPointF(body.right(), y(level)))
        if self.zero and self.low <= 0 <= self.high:
            painter.setPen(QPen(QColor(palette["text_3"]), 1))
            painter.drawLine(QPointF(body.left(), y(0)), QPointF(body.right(), y(0)))
        there = self.axis.in_view(self.step, len(self.values))

        def curve(painter):
            painter.setPen(QPen(QColor(palette["curve"]), 1.2))
            draw_curve(painter, points_of(self.values, self.step / 60, x, y, there, self.stepped))

        self._curve.paint(painter, self, (body, x(0), x(24), self.values, self.step), curve)


class KpStrip(IndexStrip):
    """Eight bars of Kp, toned by the G scale, with Hp30's half hours over
    them: Kp says how large, Hp30 when."""

    def __init__(self, axis, parent=None):
        super().__init__(
            axis, "Kp", "",
            "Bars: Kp, every 3 hours, coloured from G1 up. Line: Hp30, the same scale every 30 minutes.",
            heights=(KP_LOW, KP_HEIGHT), parent=parent,
        )
        self.kp = self.hp30 = None
        self.top = 9.0

    def has_values(self):
        return self.kp is not None

    def set_values(self, kp, hp30):
        self.kp, self.hp30, self.text = kp, hp30, ""
        self.top = max([9.0, *(value for value in hp30 or () if value is not None)])
        self.update()

    def clear(self, text="", trouble=False):
        self.kp = self.hp30 = None
        super().clear(text, trouble)

    def scale(self):
        return f"{self.top:.0f}", "0"

    def largest(self):
        most = max((value for value in self.kp if value is not None), default=None)
        return "" if most is None else f"max {kp_text(most)} {g_level(most)}".rstrip()

    def value_text_at(self, hours):
        value = self.kp[min(int(hours // 3), 7)]
        text = "no data" if value is None else f"{kp_text(value)} {g_level(value)}".rstrip()
        half = self.hp30[min(int(hours * 2), 47)] if self.hp30 else None
        return text if half is None else f"{text}, Hp30 {half:.1f}"

    def paint_values(self, painter, body, x, palette):
        y = lambda value: body.bottom() - 1 - value / self.top * (body.height() - 2)
        painter.setFont(text_font(FONT_CAPTION))
        for index, value in enumerate(self.kp):
            if value is None:
                continue
            left, right = x(index * 3) + 1, x((index + 1) * 3) - 1
            tone = storm_tone(value)
            colour = QColor(palette[tone or "fill_hover"])
            if tone:
                colour.setAlpha(170)
            bar = QRectF(left, y(value), right - left, body.bottom() - y(value))
            painter.fillRect(bar, colour)
            label = " ".join(part for part in (kp_text(value), g_level(value)) if part)
            painter.setPen(QColor(palette["text"]))
            # Clear of the line: at the foot of the bar, or over the two of them
            # where they are low. (As a storm begins the line is both)
            near = [value, *(v for v in (self.hp30 or ())[index * 6:index * 6 + 6] if v is not None)]
            foot, over = body.bottom() - 1 - LABEL_HEIGHT, y(max(near)) - LABEL_HEIGHT
            place = foot if y(min(near)) <= foot or over < body.top() else over
            if painter.fontMetrics().horizontalAdvance(label) + SPACE_XS <= right - left:
                painter.drawText(QRectF(left, place, right - left, LABEL_HEIGHT), Qt.AlignCenter, label)
        if self.hp30:
            painter.setPen(QPen(QColor(palette["curve"]), 1))
            draw_curve(painter, points_of(self.hp30, 0.5, x, y, range(len(self.hp30)), stepped=True))


class IndicesPanel(QWidget):
    """The strips, one under the other."""

    def __init__(self, axis, parent=None):
        super().__init__(parent)
        self.kp = KpStrip(axis)
        self.dst = SeriesStrip(
            axis, "Dst", "nT", "Hourly Dst, each value over the hour it closes, from WDC Kyoto.",
            -50, 20, zero=True, stepped=True, extreme=min, levels=(-50, -100, -250),
        )
        self.speed = SeriesStrip(axis, "Wind speed", "km/s", "Solar wind speed.", 300, 600, levels=(500, 700))
        self.density = SeriesStrip(axis, "Density", "cm⁻³", "Solar wind proton density.", 0, 15, digits=1)
        self.bz = SeriesStrip(
            axis, "Bz (GSM)", "nT", "Interplanetary field, north positive. South is what drives storms.",
            -10, 10, digits=1, zero=True, extreme=min,
        )
        self.strips = (self.kp, self.dst, self.speed, self.density, self.bz)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for strip in self.strips:
            layout.addWidget(strip)

    def fit(self, height):
        """The strips together as high as ``height`` lets them be."""
        least, full = (sum(heights) for heights in zip(*(strip.heights for strip in self.strips)))
        share = min(max((height - least) / (full - least), 0), 1)
        grown = min(max(height / full, 1), GROWN)
        for strip in self.strips:
            low, high = strip.heights
            strip.setFixedHeight(int((low + share * (high - low)) * grown))
        self.layout().activate()

    def clear(self, text="", trouble=False):
        for strip in self.strips:
            strip.clear(text, trouble)
