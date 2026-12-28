"""
The full screen (F11): the picture alone, without the menus, the header, the
tools, the inspector and the status line. The strip comes over its foot while the
pointer is there. F11 or Esc brings the window back.
"""

from PyQt5.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import QWIDGETSIZE_MAX, QApplication

from ..ui.messages import toast

HIDES = "The full screen hides it: F11 or Esc brings it back"  # of a part of the window
NEAR = 80  # pixels from the foot of the screen, where the pointer brings the strip
LOOKS_MS = 100  # how often it is looked where the pointer is


class FullScreen(QObject):
    """The full screen of the main ``window``. ``on``: its picture is alone."""

    def __init__(self, window):
        super().__init__(window)
        self.on = False
        self._way_back = None  # the notice that says how to leave it
        self._window = window
        self._pointer = QTimer(self, interval=LOOKS_MS, timeout=self._look)
        window.installEventFilter(self)

    def toggle(self):
        window = self._window
        self._stand(not self.on)
        # (what else it is, maximized say, it is again after)
        state = window.windowState() & ~Qt.WindowFullScreen
        window.setWindowState(state | Qt.WindowFullScreen if self.on else state)
        if self.on:
            self._way_back = toast(window, "F11 or Esc brings the window back", tone="info")

    def _stand(self, on):
        """The picture is alone, or has all that stands round it again."""
        self.on = on
        window = self._window
        # (hidden, the menus would take the keys of all commands with them)
        window.menuBar().setMaximumHeight(0 if on else QWIDGETSIZE_MAX)
        window.statusBar().setVisible(not on)
        for page in window.tabs:
            page.show_frame()
        if not on and self._way_back is not None and "Esc" in self._way_back.said():
            self._way_back.hide()
        (self._pointer.start if on else self._pointer.stop)()
        window.refresh_commands()  # (a part of the window put away meanwhile would only be missed afterwards)

    def _look(self):
        page = self._window.tab_widget.currentPage()
        if page is None or QApplication.mouseButtons() != Qt.NoButton or QApplication.activePopupWidget() is not None:
            return  # (it is being dragged, or its menu is open)
        foot = QRect(page.mapToGlobal(QPoint(0, page.height() - NEAR)), page.size())
        page.float_strip(foot.contains(QCursor.pos()))

    def eventFilter(self, window, event):
        """The desktop can end a full screen, too."""
        if event.type() == QEvent.WindowStateChange and self.on and not window.isFullScreen():
            QTimer.singleShot(0, lambda: self.on and not window.isFullScreen() and self._stand(False))
        return False
