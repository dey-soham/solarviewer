"""
The column of tools at the left of a picture, each with its name: that of the main
window (core/rail.py), and that of the dynamic spectrum viewer.
"""

from PyQt5.QtCore import QRectF, QSize, Qt
from PyQt5.QtGui import QPainter
from PyQt5.QtWidgets import QFrame, QLayout, QSizePolicy, QVBoxLayout

from .controls import ToolButton, theme_colour
from .icons import draw_icon
from .styles import RADIUS_S, SPACE_S, SPACE_XS, theme_manager

WIDTH = 88  # of the column, with the line at its right
TOOL = QSize(80, 48)  # a button of it, 4 from both sides
ZOOM = QSize(WIDTH - 2, 28)  # the row for closer and farther, which needs all there is


def rail_tool(action, icon, word, **more):
    """The button of a tool in the column (a ToolButton, whose arguments these are)."""
    button = ToolButton(action, icon, word, **more)
    button.setFixedSize(TOOL)
    return button


class SmallTool(ToolButton):
    """A tool that is its icon alone, for what every program has (− and +)."""

    SIZE = QSize(24, ZOOM.height())

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        offered = self.isEnabled()
        if offered and (self.isDown() or self.underMouse()):
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme_colour("fill_hover" if self.isDown() else "fill"))
            painter.drawRoundedRect(QRectF(self.rect()), RADIUS_S, RADIUS_S)
        ink = "text_off" if not offered else "text" if self.underMouse() else "text_2"
        at = QRectF((self.width() - 16) / 2, (self.height() - 16) / 2, 16, 16)
        draw_icon(painter, self._icon, at, theme_manager.palette[ink])
        painter.end()


class Rail(QFrame):
    """The column. In a window too low for all of it some of its parts are left
    out, in two steps (``add``): first what the wheel and the keys do as well."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Rail")
        self.setFixedWidth(WIDTH)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, SPACE_S, 0, SPACE_S)  # (the line at the right is the other 1)
        layout.setSpacing(SPACE_XS)
        layout.setSizeConstraint(QLayout.SetNoConstraint)  # (it gives way: see minimumSizeHint)
        layout.addStretch()
        self._parts = []  # (a widget, the steps in which it is there)
        self._step = 0

    def add(self, part, steps=(0, 1, 2)):
        """``part`` under those before it, there in these ``steps``: 0 where
        there is room for all, 2 where there is least."""
        self._parts.append((part, steps))
        self.layout().insertWidget(self.layout().count() - 1, part, 0, Qt.AlignHCenter)
        part.setVisible(0 in steps)  # (not before it has its place: it would be a window of its own)

    def _need(self, step):
        """The height of what is there in this step."""
        heights = [max(part.minimumHeight(), 1) for part, steps in self._parts if step in steps]
        return sum(heights) + (len(heights) - 1) * SPACE_XS + 2 * SPACE_S

    def sizeHint(self):
        return QSize(WIDTH, self._need(0))

    def minimumSizeHint(self):
        return QSize(WIDTH, self._need(2))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        step = next((step for step in (0, 1) if self._need(step) <= self.height()), 2)
        if step != self._step:
            self._step = step
            for part, steps in self._parts:
                part.setVisible(step in steps)
