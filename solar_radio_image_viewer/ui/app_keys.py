"""
The keys that are the same in every window of SolarViewer: F1 has its keyboard
shortcuts, those of the window it is pressed in first, and Ctrl+C copies the words
that are selected in a label. In the main window, those that step from tab to tab.
"""

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, Qt
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QApplication, QLabel, QWidget

from .qt_exit import before_qt_exit


def tab_step(key, modifiers):
    """The tabs a key press moves on: 1 for Ctrl+Tab or Ctrl+PgDown, -1 for
    Ctrl+Shift+Tab or Ctrl+PgUp, else 0. Ctrl+Shift+Tab comes as Tab or as
    Backtab, with Shift or without, as the system sends it."""
    if not modifiers & Qt.ControlModifier or modifiers & (Qt.AltModifier | Qt.MetaModifier):
        return 0
    if key == Qt.Key_Tab:
        return -1 if modifiers & Qt.ShiftModifier else 1
    return {Qt.Key_Backtab: -1, Qt.Key_PageDown: 1, Qt.Key_PageUp: -1}.get(key, 0)


def show_keys_of(window):
    """The keyboard shortcuts beside ``window``, its own first."""
    from ..core.keys import WINDOWS
    from ..dialogs.shortcuts import ShortcutsDialog

    if isinstance(window, ShortcutsDialog):
        return
    dialog = window.findChild(ShortcutsDialog, options=Qt.FindDirectChildrenOnly)
    if dialog is None:
        dialog = ShortcutsDialog(window, window=WINDOWS.get(type(window).__name__, ""))
        dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()


class AppKeys(QObject):
    """Takes them from the key presses of the application, before the widget with
    the keyboard has them: as a filter on that widget, wherever the keyboard goes.
    (On the whole application it would be asked 15,000 times for a new tab, which
    takes a quarter longer with that.) The tab keys are not shortcuts: a desktop
    matches Ctrl+Shift+Tab against both Ctrl+Shift+Tab and Ctrl+Backtab, and a key
    that matches two shortcuts is ambiguous to Qt, which then does nothing. Nor is
    F1: a window that has a use of its own for it (the main window's menu has it)
    takes it before."""

    def __init__(self, app):
        super().__init__(app)
        self.setObjectName("AppKeys")
        app.focusChanged.connect(self._follow)
        app.focusWindowChanged.connect(self._look)
        self._look()
        # (destroying the windows at exit must not run it: see qt_exit)
        before_qt_exit(lambda: sip.isdeleted(self) or sip.delete(self))

    def _look(self, _window=None):
        """Another window is in front. One in which nothing has the keyboard gets
        the keys itself."""
        self._follow(None, QApplication.focusWidget())

    def _follow(self, before, now):
        """The keyboard goes from ``before`` to ``now``: None for nothing."""
        if before is not None:
            before.removeEventFilter(self)
        if now is None:
            now = QApplication.activeWindow()
        if now is not None:
            now.installEventFilter(self)

    def eventFilter(self, receiver, event):
        if event.type() == QEvent.ShortcutOverride:
            if isinstance(receiver, QLabel) and receiver.hasSelectedText() and event.matches(QKeySequence.Copy):
                event.accept()
                return True
        elif event.type() == QEvent.KeyPress and isinstance(receiver, QWidget):
            if event.key() == Qt.Key_F1 and not event.modifiers():
                window = receiver.window()
                if window.windowType() != Qt.Popup:
                    show_keys_of(window)
                    return True
            step = tab_step(event.key(), event.modifiers())
            step_tab = getattr(receiver.window(), "step_tab", None) if step else None
            if step_tab is not None:
                step_tab(step)
                return True
        return False


def start_app_keys(app):
    """Have these keys in every window of ``app``."""
    if app.findChild(QObject, "AppKeys", Qt.FindDirectChildrenOnly) is None:
        AppKeys(app)
