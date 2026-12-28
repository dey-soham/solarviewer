"""
A notice (a toast): a card over the foot of the picture that says what was
done, such as a file saved, with a button for what one may want next. It stops
nobody: it takes neither the keyboard nor a click beside it, and goes by itself
unless the pointer is on it. Say something with one through ``ui.messages.toast``.
"""

from PyQt5.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PyQt5.QtWidgets import QFrame, QGraphicsOpacityEffect, QGridLayout, QLabel, QSizePolicy, QToolButton

from .activity import settle_pills
from .controls import Glide
from .geometry import uncovered
from .icons import IconLabel, set_icon
from .saving import show_in_folder, told_path
from .styles import CONTROL_HEIGHT, SPACE_L, SPACE_M, SPACE_S
from .widgets import ElidedLabel, link_button

STAYS_MS = 6000
READ_MS = 4000  # longer for each more thing there is to read, and once the pointer leaves it
COMES_MS, GOES_MS = 200, 160
RISES = 12  # so far below its place it begins, in pixels
NARROWEST, USUAL, WIDEST = 360, 560, 640  # (a file named by its time and frequency is whole in the last)
ENOUGH = 480  # of room in its place for it to stay within that
TONE_ICONS = {"success": "circle-check", "info": "info", "warning": "triangle-alert", "error": "circle-alert"}


class Notice(QFrame):
    """The notice of a window. ``place()`` is the widget of it at the foot of
    which it stands. What is said next takes the place of what is there."""

    def __init__(self, window, place):
        super().__init__(window)
        self.setObjectName("Notice")
        self._place = place
        self._at = QPoint()  # its place, and how far it is there, from 0 to 1
        self._there = 1.0
        self._leaving = False
        self._stays = None  # so long, in ms; None: until it is closed
        self._deed = None
        self.hide()
        self._time = QTimer(self, singleShot=True, timeout=self._leave)
        self._glide = Glide(self, self._come)
        self._glide.finished.connect(self._ended)
        self._veil = QGraphicsOpacityEffect(self)
        self._veil.setEnabled(False)  # (but while it comes and goes)
        self.setGraphicsEffect(self._veil)

        self._icon = IconLabel(size=20)
        self.text = ElidedLabel(role="NoticeText", mode=Qt.ElideRight)
        self.path = ElidedLabel(role="SecondaryText", mode="path")
        self.notes = QLabel()
        self.notes.setObjectName("SecondaryText")
        self.notes.setTextFormat(Qt.PlainText)
        self.notes.setWordWrap(True)
        self.notes.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.link = link_button("", self._go)
        self.link.setFixedHeight(CONTROL_HEIGHT)
        self.close_button = QToolButton()
        self.close_button.setObjectName("RowButton")
        self.close_button.setFixedSize(24, 24)
        self.close_button.setToolTip("Close (it goes by itself)")
        self.close_button.setAccessibleName("Close")
        self.close_button.clicked.connect(self.hide)
        for button in (self.link, self.close_button):
            button.setFocusPolicy(Qt.NoFocus)  # (the image keeps the keyboard)

        layout = QGridLayout(self)
        layout.setContentsMargins(SPACE_M, SPACE_S, SPACE_S, SPACE_S)
        layout.setHorizontalSpacing(0)
        layout.setVerticalSpacing(0)
        layout.addWidget(self._icon, 0, 0, 2, 1, Qt.AlignVCenter)
        layout.addWidget(self.text, 0, 2, Qt.AlignBottom)
        layout.addWidget(self.path, 1, 2, Qt.AlignTop)
        layout.addWidget(self.link, 0, 4, 2, 1, Qt.AlignVCenter)
        layout.addWidget(self.close_button, 0, 5, 2, 1, Qt.AlignVCenter)
        layout.addWidget(self.notes, 2, 2, 1, 4)
        layout.setColumnMinimumWidth(1, SPACE_M)
        layout.setColumnMinimumWidth(3, SPACE_S)
        layout.setColumnStretch(2, 1)
        set_icon(self.close_button, "x", 16)
        window.installEventFilter(self)

    # ----------------------------------------------------------- what it says
    def saved(self, what, path, *notes):
        """``what`` ("Figure") was saved as ``path``; ``notes`` are what the
        user may not expect of the file."""
        self.say(f"{what} saved", *notes, path=path)

    def say(self, text, *notes, path="", link=None, tone="success"):
        """``text`` on a line, the ``path`` of the file it is about on another,
        with "Show in folder", then the ``notes``. ``link`` is (a verb, what it
        does) in the place of that. An "error" stays until it is closed."""
        notes = list(filter(None, notes))
        if path and link is None:
            link = "Show in folder", lambda: show_in_folder(path)
        self._stays = None if tone == "error" else STAYS_MS + READ_MS * len(notes)
        self._icon.show_icon(TONE_ICONS[tone], ink=tone)
        self.text.setFullText(text)
        self.path.setFullText(told_path(path))
        self.path.setVisible(bool(path))
        self.layout().setAlignment(self.text, Qt.AlignBottom if path else Qt.AlignVCenter)
        self.layout().setRowMinimumHeight(0, 20 if path else 28)
        self.layout().setRowMinimumHeight(1, 20 if path else 0)
        self.notes.setText("\n".join(notes))
        self.notes.setVisible(bool(notes))
        name, self._deed = link or ("", None)
        self.link.setText(name)
        self.link.setVisible(link is not None)
        self.setAccessibleName(" ".join(filter(None, [text, path, *notes])))
        there = not self.isHidden() and not self._leaving
        self._settle()
        self.show()
        self.raise_()
        if not there:
            self._enter()
        self._begin()
        if self.window().isMinimized():
            self._time.stop()  # (it begins as it can be seen: showEvent)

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

    # -------------------------------------------------------- it comes and goes
    def _begin(self):
        """Its time runs, from the start."""
        self._time.stop()
        if self._stays is not None:
            self._time.start(self._stays)

    def _enter(self):
        self._leaving = False
        self._glide.setDuration(COMES_MS)
        self._come(0)
        self._glide.go(0, 1)

    def _leave(self):
        self._leaving = True
        self._glide.setDuration(GOES_MS)
        self._glide.go(1, 0)
        if self._glide.state() == Glide.Stopped:  # (nothing is to move)
            self._ended()

    def _come(self, there):
        self._there = there
        self._veil.setOpacity(there)
        self._veil.setEnabled(there < 1)
        self.move(self._at + QPoint(0, round((1 - there) * RISES)))

    def _ended(self):
        if self._leaving:
            self.hide()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._time.stop()
        self._glide.stop()
        self._leaving = False
        self._there = 1.0
        self._veil.setEnabled(False)

    # ------------------------------------------------------------- its place
    def _settle(self):
        """As wide as what it says (at least NARROWEST, where its place is),
        within the window; in the middle of the foot of its place."""
        parts = (self.text, self.path, self.notes, self.link)
        for part in (self, *parts):
            part.ensurePolished()  # (their fonts are the style sheet's)
        window, place, layout = self.parentWidget(), self._place(), self.layout()
        over = QRect(place.mapTo(window, QPoint(0, 0)), uncovered(place).size())
        margins, edge = layout.contentsMargins(), self.contentsRect().left()  # (that of its border)
        before = edge + margins.left() + self._icon.width() + SPACE_M
        after = SPACE_S + self.close_button.width() + margins.right() + edge
        if not self.link.isHidden():
            after += self.link.sizeHint().width()
        lines = [self.text.sizeHint().width()]
        if not self.path.isHidden():
            lines.append(self.path.sizeHint().width())
        needed = before + max(lines) + after
        if not self.notes.isHidden():
            wide = max(map(self.notes.fontMetrics().horizontalAdvance, self.notes.text().split("\n")))
            needed = max(needed, before + wide + 4 + margins.right() + edge)
        least = min(NARROWEST, over.width() - 2 * SPACE_S)
        room = over.width() - 2 * SPACE_L
        most = min(WIDEST, room if room >= ENOUGH else USUAL)  # (its place shows at both sides of the widest)
        width = min(max(needed, least), most, window.width() - 2 * SPACE_L)
        layout.invalidate()
        layout.activate()
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else layout.totalSizeHint().height()
        left = min(max(over.center().x() - width // 2, SPACE_L), window.width() - SPACE_L - width)
        self._at = QPoint(left, max(over.bottom() - SPACE_L - height, SPACE_L))
        self.resize(width, height)
        self._come(self._there)

    def moveEvent(self, event):
        super().moveEvent(event)
        settle_pills()  # (one that lies there goes above it)

    def showEvent(self, event):
        super().showEvent(event)
        settle_pills()
        self._begin()  # (also when its window was minimized, and is there again)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize and not self.isHidden():
            QTimer.singleShot(0, self._settle)  # (once what is in the window has its new place)
        return super().eventFilter(watched, event)

    # ------------------------------------------- it waits while one reads it
    def enterEvent(self, event):
        self._time.stop()
        if self._leaving:
            self._enter()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self.isHidden() and self._stays is not None:
            self._time.start(READ_MS)
        super().leaveEvent(event)
