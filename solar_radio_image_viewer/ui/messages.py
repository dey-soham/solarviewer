"""
How the program says something, one way for each kind (none of them stops
anybody):

- ``toast``: something is done and its result is elsewhere (a file saved, a
  region deleted that Undo brings back). Over the foot of the image.
- ``say``: what one sees anyway ("Zoomed to the Sun"). In the status line, for
  a few seconds.
- ``Banner``: something is wrong or missing in this window, with the way out.
  It stays until that is dealt with, or closed.

What takes a while is a job (ui.busy, ui.activity), and a question
(ui.errors.ask) is only for what would be lost.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QToolButton

from .icons import set_icon
from .notice import Notice
from .styles import SPACE_M, SPACE_S, set_tone

SAID_MS = 6000
_ICONS = {"info": "info", "success": "circle-check", "warning": "triangle-alert", "error": "circle-alert"}


def toast(widget, text, *notes, path="", link=None):
    """Say ``text`` over the foot of the window ``widget`` is in. ``path`` is
    the file it is about, shown under it, with "Show in folder"; ``link`` is
    (a verb, what it does) in the place of that. Returns the notice."""
    window = widget.window()
    notice = getattr(window, "_notice", None)
    if notice is None:
        place = getattr(window, "_image_area", None) or (lambda: window)
        notice = window._notice = Notice(window, place)
    if path and link is None:
        notice.saved(text, path, *notes)
    else:
        notice.say(text, *notes, path=path, link=link)
    return notice


def say(widget, text, ms=SAID_MS):
    """Say ``text`` in the status line of the window ``widget`` is in."""
    window = widget.window()
    if hasattr(window, "statusBar"):
        window.statusBar().showMessage(text, ms)


class Banner(QFrame):
    """A line at the top of what it is about. ``say(text, tone, link)`` shows
    it; ``link`` is (a verb, what it does)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("MessageBanner")
        self.setAttribute(Qt.WA_StyledBackground)
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE_M, SPACE_S, SPACE_S, SPACE_S)
        row.setSpacing(SPACE_S)
        self._icon = QLabel()
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.link = QPushButton()
        self.link.setObjectName("LinkButton")
        self.link.clicked.connect(self._go)
        self.close_button = QToolButton()
        self.close_button.setObjectName("RowButton")
        self.close_button.setToolTip("Close")
        set_icon(self.close_button, "x", 14)
        self.close_button.clicked.connect(self.hide)
        for widget, stretch in ((self._icon, 0), (self.text, 1), (self.link, 0), (self.close_button, 0)):
            row.addWidget(widget, stretch)
        self._deed = None
        self.hide()

    def say(self, text, tone="warning", link=None):
        from .icons import icon_pixmap
        from .styles import theme_manager

        set_tone(self, tone)
        self._icon.setPixmap(icon_pixmap(_ICONS[tone], 16, theme_manager.palette[tone]))
        self.text.setText(text)
        name, self._deed = link or ("", None)
        self.link.setText(name)
        self.link.setVisible(link is not None)
        self.show()

    def _go(self):
        deed = self._deed
        self.hide()
        if deed is not None:
            deed()
