"""
The axis of a pyqtgraph plot whose values may be written with a power of ten,
"4.97 × 10⁷". The raised digits of a font are half as large as the others: at
the size of a tick value 10⁷ and 10⁵ look the same. Here they are drawn larger.
"""

import re
from html import escape

import pyqtgraph as pg
from PyQt5.QtCore import QPointF, Qt
from PyQt5.QtGui import QFont, QFontMetricsF

RAISED = re.compile("[⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+")
LARGER = 3  # pt, than the text they are in


def _larger(font):
    font = QFont(font)
    font.setPointSizeF(font.pointSizeF() + LARGER)
    return font


def value_width(text, font):
    """How wide a value is drawn, in px."""
    power = "".join(RAISED.findall(text))
    rest = RAISED.sub("", text)
    return QFontMetricsF(font).horizontalAdvance(rest) + QFontMetricsF(_larger(font)).horizontalAdvance(power)


def raised_html(text, size):
    """``text``, written in ``size`` pt, in HTML with its raised digits larger."""
    return RAISED.sub(lambda found: f"<span style='font-size: {size + LARGER}pt'>{found.group()}</span>", escape(text))


class ValueAxis(pg.AxisItem):
    """An axis that draws them so in the values at its ticks."""

    NAME_ROOM = 5  # px between its name and the values, which pyqtgraph lets touch

    def _updateWidth(self):
        super()._updateWidth()
        if self.fixedWidth is None and self.isVisible() and self.label.isVisible():
            wide = self.minimumWidth() + self.NAME_ROOM
            self.setMaximumWidth(wide)
            self.setMinimumWidth(wide)

    def drawPicture(self, p, axisSpec, tickSpecs, textSpecs):
        powers = [(RAISED.search(text), rect, flags) for rect, flags, text in textSpecs]
        plain = [spec for spec, (found, *_place) in zip(textSpecs, powers) if found is None]
        super().drawPicture(p, axisSpec, tickSpecs, plain)
        font = p.font()
        metrics, larger = QFontMetricsF(font), _larger(font)
        for found, rect, flags in powers:
            if found is None:
                continue
            rest = found.string[: found.start()]
            left = rect.right() - value_width(found.string, font) if flags & Qt.AlignRight else rect.left()
            foot = rect.center().y() + (metrics.ascent() - metrics.descent()) / 2
            p.setFont(font)
            p.drawText(QPointF(left, foot), rest)
            p.setFont(larger)
            p.drawText(QPointF(left + metrics.horizontalAdvance(rest), foot), found.group())
        p.setFont(font)
