"""
View > Zoom to a box: the next drag over the picture, with the left button, is
what one with the right button always is (core/canvas.py): it draws the box that
then fills the view. For who has not found that out, or has a trackpad.
"""

from PyQt5.QtCore import QEvent, QObject, QPoint, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QApplication

from ..tools.roi_stats import CLICK_PX
from .tool_card import MOVE

_WAITING = "NextDrag"  # the name of the one that waits, among the canvas's children


def zoom_to_next_box(pane):
    """The next drag over the picture of ``pane`` zooms to its box. Asked for
    again before that, it does not any more."""
    waiting = pane.canvas.findChild(_NextDrag, _WAITING)
    if waiting is not None:
        waiting.end()
        return
    pane.close_overview()  # (it is a box on the image)
    _NextDrag(pane)


class _NextDrag(QObject):
    """Has the canvas of ``pane`` take the next drag for one of the right button."""

    def __init__(self, pane):
        super().__init__(pane.canvas)
        self.setObjectName(_WAITING)
        self._pane = pane
        self._pressed = None  # where the button went down, as long as it is not dragged
        self._dragging = False
        pane.canvas.installEventFilter(self)
        pane.canvas.setCursor(Qt.CrossCursor)
        pane.canvas.setFocus()
        pane.show_status_message("Drag a box over what you want to see larger. Esc leaves it")

    def end(self):
        canvas = self._pane.canvas
        canvas.removeEventFilter(self)
        self.setObjectName("")
        self.deleteLater()
        canvas.setCursor(Qt.OpenHandCursor if self._pane.tool_in_hand() == MOVE else Qt.CrossCursor)

    def eventFilter(self, canvas, event):
        kind = event.type()
        if kind == QEvent.CursorChange and canvas.cursor().shape() != Qt.CrossCursor and not self._dragging:
            canvas.setCursor(Qt.CrossCursor)  # (the tool in the hand has another as the mouse moves)
        if kind == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.end()
            self._pane.show_status_message("Not zoomed")
            return True
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._pressed = QPoint(event.pos())
            return True
        if kind == QEvent.MouseMove and event.buttons() == Qt.LeftButton and self._pressed is not None:
            if not self._dragging and (event.pos() - self._pressed).manhattanLength() > CLICK_PX:
                self._dragging = True
                self._pass_on(QEvent.MouseButtonPress, self._pressed, event)
            if self._dragging:
                self._pass_on(QEvent.MouseMove, event.pos(), event)
            return True
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and self._pressed is not None:
            self._pressed = None  # (a click: it still waits for a drag)
            if self._dragging:
                self._pass_on(QEvent.MouseButtonRelease, event.pos(), event)
                self.end()
            return True
        if kind == QEvent.MouseButtonDblClick:
            return True
        return False

    def _pass_on(self, kind, place, event):
        """The canvas gets the ``event`` as one of the right button."""
        canvas = self._pane.canvas
        button = Qt.NoButton if kind == QEvent.MouseMove else Qt.RightButton
        held = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.RightButton
        QApplication.sendEvent(canvas, QMouseEvent(kind, place, canvas.mapToGlobal(place), button, held, event.modifiers()))
