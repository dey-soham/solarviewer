"""
A notice: a few lines over the foot of the image that say what was done, such
as a file saved, with a link to what one may want next. It stops nobody: it
takes neither the keyboard nor a click beside it, and goes by itself.
"""

import os

from PyQt5.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QFrame, QGridLayout, QLabel, QSizePolicy, QToolButton

from .activity import settle_pills
from .icons import themed_icon
from .saving import show_in_folder
from .styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XS, themed
from .widgets import ElidedLabel, link_button

STAYS_MS = 8000
READ_MS = 4000  # longer for each more thing there is to read, and once the pointer leaves it
NARROWEST, WIDEST = 320, 560


class Notice(QFrame):
    """The notice of a window. ``place()`` is the widget of it at the foot of
    which it stands. What is said next takes the place of what is there."""

    def __init__(self, window, place):
        super().__init__(window)
        self.setObjectName("Notice")
        self._place = place
        self.hide()
        self._time = QTimer(self, singleShot=True, timeout=self.hide)

        self._icon = QLabel()
        self.text = ElidedLabel(role="NoticeText", mode=Qt.ElideRight)
        self.path = ElidedLabel(role="SecondaryText", mode="path")
        self.notes = QLabel()
        self.notes.setObjectName("SecondaryText")
        self.notes.setWordWrap(True)
        self.link = link_button("")
        self.link.clicked.connect(self._go)
        self._deed = None
        self.close_button = QToolButton()
        self.close_button.setObjectName("RowButton")
        self.close_button.setFixedSize(22, 22)
        self.close_button.setIconSize(QSize(12, 12))
        self.close_button.setToolTip("Close this notice (it goes by itself)")
        self.close_button.setAccessibleName("Close the notice")
        self.close_button.clicked.connect(self.hide)
        for button in (self.link, self.close_button):
            button.setFocusPolicy(Qt.NoFocus)  # (the image keeps the keyboard)

        layout = QGridLayout(self)
        layout.setContentsMargins(SPACE_M, SPACE_S, SPACE_S, SPACE_S)
        layout.setHorizontalSpacing(SPACE_S)
        layout.setVerticalSpacing(SPACE_XS // 2)
        layout.addWidget(self._icon, 0, 0, Qt.AlignVCenter)
        layout.addWidget(self.text, 0, 1)
        layout.addWidget(self.link, 0, 2)
        layout.addWidget(self.close_button, 0, 3)
        layout.addWidget(self.path, 1, 1, 1, 3)
        layout.addWidget(self.notes, 2, 1, 1, 3)
        layout.setColumnStretch(1, 1)
        self.notes.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        themed(self, self._style)
        window.installEventFilter(self)

    def _style(self, _palette):
        self._icon.setPixmap(QIcon(themed_icon("tick.svg")).pixmap(16, 16))
        self.close_button.setIcon(QIcon(themed_icon("pane_close.svg")))

    # ----------------------------------------------------------- what it says
    def saved(self, what, path, *notes):
        """``what`` ("Figure") was saved as ``path``; ``notes`` are what the
        user may not expect of the file."""
        shown, home = os.path.abspath(path), os.path.expanduser("~")
        if shown.startswith(home + os.sep):
            shown = "~" + shown[len(home):]
        self.say(f"{what} saved", *notes, path=shown, link=("Show in folder", lambda: show_in_folder(path)))

    def say(self, text, *notes, path="", link=None):
        """``text`` on a line, the ``path`` it is about on another, then the
        ``notes``. ``link`` is (what it is called, what it does)."""
        notes = list(filter(None, notes))
        self.text.setFullText(text)
        self.path.setFullText(path)
        self.path.setVisible(bool(path))
        self.notes.setText("\n".join(notes))
        self.notes.setVisible(bool(notes))
        name, self._deed = link or ("", None)
        self.link.setText(name)
        self.link.setVisible(link is not None)
        self._settle()
        self.show()
        self.raise_()
        self._time.start(STAYS_MS + READ_MS * len(notes))
        self.setAccessibleName(" ".join([text, path, *notes]))

    def said(self):
        """All it says, "" while there is no notice."""
        if self.isHidden():
            return ""
        return "\n".join(filter(None, (self.text.fullText(), self.path.fullText(), self.notes.text())))

    def _go(self):
        deed = self._deed
        self.hide()
        if deed is not None:
            deed()

    # ------------------------------------------------------------- its place
    def _settle(self):
        """As wide as what it says, within the window; in the middle of the
        foot of its place."""
        for part in (self, self.text, self.path, self.notes, self.link):
            part.ensurePolished()  # (their fonts are the style sheet's)
        window, place, layout = self.parentWidget(), self._place(), self.layout()
        over = QRect(place.mapTo(window, QPoint(0, 0)), place.size())
        left, _top, right, _bottom = layout.getContentsMargins()
        beside = left + self._icon.sizeHint().width() + SPACE_S + right
        lines = [self.path.fullText(), *self.notes.text().split("\n")]
        needed = beside + max(self.notes.fontMetrics().horizontalAdvance(line) for line in lines)
        with_link = sum(SPACE_S + part.sizeHint().width() for part in (self.link, self.close_button))
        title = beside + self.text.fontMetrics().horizontalAdvance(self.text.fullText()) + with_link
        width = min(max(needed, title, NARROWEST) + 4, WIDEST, window.width() - 2 * SPACE_L)
        height = layout.heightForWidth(width) if layout.hasHeightForWidth() else self.sizeHint().height()
        left = min(max(over.center().x() - width // 2, SPACE_L), window.width() - SPACE_L - width)
        self.setGeometry(left, max(over.bottom() - SPACE_L - height, SPACE_L), width, height)

    def moveEvent(self, event):
        super().moveEvent(event)
        settle_pills()  # (one that lies there goes above it)

    def showEvent(self, event):
        super().showEvent(event)
        settle_pills()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize and not self.isHidden():
            QTimer.singleShot(0, self._settle)  # (once what is in the window has its new place)
        return super().eventFilter(watched, event)

    # ------------------------------------------- it waits while one reads it
    def enterEvent(self, event):
        self._time.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self.isHidden():
            self._time.start(READ_MS)
        super().leaveEvent(event)
