"""
An image of another instrument than the one on screen does not take its place.

Opened with Open… or dropped, it has a tab of its own, with a line over it that
puts it on top of the other, beside it or in its place, or leaves it there.

Nor do the example and an image of the user's own take each other's place once
something is marked on the one on screen: that would go along to the other.
"""

import os

from PyQt5 import sip
from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton

from ..processing.example_data import is_of_example
from ..processing.image_meta import image_header, plane_frequency
from ..processing.instruments import detect_instrument
from ..ui.background import Cancelled, run_in_thread
from ..ui.icons import set_icon
from ..ui.styles import SPACE_L, SPACE_S, SPACE_XS
from .header import what_is_shown

RADIO = "radio"  # all radio telescopes are of one kind: their images are compared
EDGE = 12  # pixels from the edge of the picture to the line, as the card of a tool


def _instrument(header, path, frequency):
    found = None if frequency is not None else detect_instrument(header, path)
    return RADIO if found is None else found[0]


def _of_file(path):
    """The instrument of the image ``path``, RADIO unless its header or its name
    tells of another. Reads the header, so on a thread."""
    if os.path.isdir(path):  # (a CASA image)
        return RADIO
    header = image_header(path)
    return _instrument(header, path, plane_frequency(header))


def is_of_another(pane, path):
    """Whether the image ``path`` is of another instrument than the one that is
    alone on the page of ``pane``. (Among several images the one chosen gives its
    place, whatever comes.)"""
    if pane.current_image_data is None or len(pane.page.panes) > 1:
        return False
    try:
        new = run_in_thread(pane, f"Opening {os.path.basename(path)}…", _of_file, path)
    except (Cancelled, OSError, ValueError, KeyError):  # (opening it says what is wrong)
        return False
    return new != _instrument(pane.current_header or {}, pane.source_path(), pane.image_frequency())


def would_take_marks_along(pane, path):
    """Whether something is marked on the image that is alone on the page of ``pane``,
    and of that and the image ``path`` one is of the example, the other the user's own."""
    page = getattr(pane, "page", None)
    if page is None or len(page.panes) > 1 or pane.current_image_data is None:
        return False
    return is_of_example(pane.source_path()) != is_of_example(path) and pane.has_marks()


class PutIt(QFrame):
    """The line over the image of ``pane``, which came in a tab of its own
    because of the one in ``other``. It goes with what one does next: another
    image, a tool, or the other image gone."""

    def __init__(self, pane, other):
        super().__init__(pane.page._grid_host)
        self.setObjectName("OverlayCard")
        self._pane, self._other = pane, other
        self._path = pane.source_path()
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE_L, 6, 6, 6)
        row.setSpacing(SPACE_XS)
        words = self._words = QLabel()
        words.setObjectName("Label")
        row.addWidget(words)
        row.addSpacing(SPACE_S)
        self.buttons = [self._button(*of) for of in (
            ("On top", "Both images in one picture, with {}", self._on_top),
            ("Side by side", "Beside {}, in the same tab", self._beside),
            ("In place of the other", "In the tab of {}, which it takes the place of", self._instead),
        )]
        for button in self.buttons:
            row.addWidget(button)
        close = self.close_button = QToolButton()
        close.setObjectName("RowButton")
        close.setFixedSize(24, 24)
        close.setToolTip("Leave it in a tab of its own")
        close.setAccessibleName("Close")
        close.clicked.connect(self.leave)
        set_icon(close, "x", 16)
        row.addWidget(close)
        for button in (*self.buttons, close):
            button.setFocusPolicy(Qt.TabFocus)  # (a click leaves the keys to the picture)
        self.setCursor(Qt.ArrowCursor)
        self.parentWidget().installEventFilter(self)
        self.refresh()
        self.show()
        self._place()

    def _button(self, word, tip, deed):
        button = QPushButton(word)
        button.setObjectName("GhostButton")
        button.setProperty("tip", tip)
        button.clicked.connect(deed)
        return button

    # ------------------------------------------------------ whether it stands
    def refresh(self):
        """What there is on screen has changed."""
        if not self._stands():
            self.leave()
            return
        name = self._name = what_is_shown(self._other).first
        for button in self.buttons:
            button.setToolTip(button.property("tip").format(name))
        self._place()

    def _stands(self):
        other = self._other
        return (
            not sip.isdeleted(other) and not other.page.closed and other.current_image_data is not None
            and self._pane.source_path() == self._path
        )

    def leave(self):
        """The image stays where it is."""
        self._pane.page.put_line = None
        self.hide()
        self.deleteLater()
        self._pane.canvas.update()  # (all of it: of a part, the edges would show on a screen with a fractional scale)

    def eventFilter(self, _host, event):
        if event.type() == QEvent.Resize:
            self._place()
        elif event.type() == QEvent.Show:
            self.refresh()  # (the other may have gone meanwhile)
        return False

    def _place(self):
        """In the middle at the top; it names the other image where there is room for that."""
        room = self.parentWidget().width()
        for words in (f"Put it with {self._name}", "Put it"):
            self._words.setText(words)
            self.adjustSize()
            if self.width() <= room - 2 * EDGE:
                break
        self.move(max(0, (room - self.width()) // 2), EDGE)
        self.raise_()

    # -------------------------------------------------------- what it does
    def _on_top(self):
        self._put(lambda: self._other.put_on_top(self._path))

    def _beside(self):
        self._put(lambda: self._other.put_beside(self._path))

    def _instead(self):
        self._put(lambda: self._other.open_image_path(self._path))

    def _put(self, work):
        """Show the other's tab and do ``work`` there; if that has worked, this
        one is not needed any more, else it is as it was."""
        window, page = self.window(), self._pane.page
        self.setEnabled(False)  # (once is enough)
        window.tab_widget.setCurrentWidget(self._other.page)
        done = work()
        if sip.isdeleted(page) or page.closed:
            return
        if done:
            window.close_tab(window.tabs.index(page))
        else:
            said = window.statusBar().currentMessage()  # (why it was not done)
            window.tab_widget.setCurrentWidget(page)
            window.statusBar().showMessage(said)
            self.setEnabled(True)
