"""
A window of settings beside the picture, which is its preview: each change is
drawn at once. "Done" and the window's X leave everything as it is set; Cancel
and Esc take back what was changed since the window was opened, Esc after a
question, as it is pressed by accident too.

The same window may ask for settings and nothing else (``live`` False: Create
video, with ``exec_()``): then nothing is done before "Done".
"""

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QAbstractSpinBox, QLineEdit

from .busy import is_busy
from .errors import ask
from .work_window import WorkWindow

TYPED_MS = 350  # after the last key, what was typed is drawn


class LiveWindow(WorkWindow):
    """A subclass calls ``changed()`` for what is chosen and ``typing()`` while
    something is typed, and says in ``draw()`` how it is drawn, in
    ``is_changed()`` whether anything is other than it was, and in
    ``take_back()`` how that comes back. ``what`` it is about ("The contours")."""

    def __init__(self, parent, title, what, remembers, size, live):
        super().__init__(parent, title, "Done", remembers=remembers, size=size)
        self.live, self._what = live, what
        self.filling = False  # the fields are being set, by nobody
        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(TYPED_MS)
        self._typed.timeout.connect(self._typing_paused)
        if live:
            self.cancel_button.setToolTip("Everything as it was before this window was opened")
        self.will("")

    def will(self, text):
        super().will(text)
        self.main_button.setToolTip("Close this window: everything stays as it is set now")

    # --------------------------------------------------------- for a subclass
    def draw(self):
        """The picture is as the fields say."""
        raise NotImplementedError

    def is_changed(self):
        raise NotImplementedError

    def take_back(self):
        raise NotImplementedError

    # -------------------------------------------------------------- a change
    def changed(self, *_):
        """A field was set."""
        if not self.filling:
            self._typed.stop()
            self.draw()

    def typing(self, *_):
        """Something is being typed: drawn once no key was pressed for a moment."""
        if not self.filling:
            self._typed.start()

    def take_typed(self):
        """What has been typed is drawn now: the field is left, or the window."""
        if self._typed.isActive():
            self.changed()

    def _typing_paused(self):
        if is_busy():  # (a file is being read: after that)
            self._typed.start()
        else:
            self.changed()

    # ----------------------------------------------------------- to leave it
    def go(self):
        """Done: it stays as it is."""
        self.take_typed()
        self.accept()

    def closeEvent(self, event):
        """(The window's X puts the window away and nothing else.)"""
        if self.live:
            self.go()
        else:
            super().closeEvent(event)

    def reject(self):
        """Cancel, and Esc."""
        self._typed.stop()
        if self.live and self.is_changed():
            self.take_back()
        super().reject()

    def keyPressEvent(self, event):
        """Enter in a field takes what is typed there, and does not close the window."""
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and isinstance(self.focusWidget(), (QLineEdit, QAbstractSpinBox)):
            return
        if event.key() == Qt.Key_Escape and self.live and self.is_changed():
            if not ask(
                self, "Take the changes back?", f"{self._what} will be as before this window was opened.",
                "Take them back", "Keep them",
            ):  # fmt: skip
                self.go()
                return
        super().keyPressEvent(event)
