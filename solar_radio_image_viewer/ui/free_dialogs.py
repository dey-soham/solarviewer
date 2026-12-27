"""
What every dialog of the application gets as it opens.

A message box gets the look of the program's (``ui.errors.dress``), whoever
made it: Qt makes some itself, such as the question of its file dialog whether
to replace a file.

A modal dialog moves on its own: GNOME attaches it to the window it belongs
to, where it opens glued to that window's title bar and can't be moved apart
from it. The modal dialogs of a window passed to ``free_modal_dialogs`` are
let go of it as they open: still modal and opened over it, but moved around
freely, as the other windows of the application are. Short questions (message
boxes, input prompts) and file pickers stay attached, as is usual for them.
"""

from PyQt5.QtCore import QEvent, QObject
from PyQt5.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox

from .errors import dress
from .qt_exit import before_qt_exit

_ROOT = "freesModalDialogs"  # (property of the windows registered)
_ATTACHED = (QMessageBox, QInputDialog, QFileDialog)


class _Watch(QObject):
    def eventFilter(self, obj, event):
        if event.type() != QEvent.Show:
            return False
        if isinstance(obj, QMessageBox):
            dress(obj)
        elif (
            isinstance(obj, QDialog)
            and not isinstance(obj, _ATTACHED)
            and obj.isWindow()
            and obj.isModal()
            and _registered(obj.parentWidget())
        ):
            handle = obj.windowHandle()
            if handle is not None:
                handle.setTransientParent(None)
        return False


def _registered(widget):
    while widget is not None:
        if widget.property(_ROOT):
            return True
        widget = widget.parentWidget()
    return False


_watch = None


def watch_dialogs(app):
    """See to the dialogs of ``app`` from now on."""
    global _watch
    if _watch is None:
        _watch = _Watch(app)
        app.installEventFilter(_watch)
        # Destroying windows at exit must not run this filter (see qt_exit)
        before_qt_exit(_stop_watching)


def free_modal_dialogs(window):
    """Let the modal dialogs opened from ``window`` (or its children) be
    moved apart from it."""
    window.setProperty(_ROOT, True)
    watch_dialogs(QApplication.instance())


def _stop_watching():
    app = QApplication.instance()
    if _watch is not None and app is not None:
        app.removeEventFilter(_watch)
