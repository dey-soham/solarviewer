"""
Small windows that say or ask one thing, as the boxes of ui.errors look, for what a
box cannot do: something is typed in them, something is copied out of them, or they
go on to say something else.
"""

from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from .activity import Spinner
from .icons import IconLabel, set_icon
from .notice import TONE_ICONS
from .styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SPACE_XS, set_mono
from .widgets import WrappedLabel, joined

SIGN = 20  # pixels


class SnugDialog(QDialog):
    """A window that asks something, as those of ui.errors look: its subject as a
    heading, what there is to say of it, what the answer takes (add it to
    ``body``), and the buttons. It is as tall as its wrapped lines need at the
    width it has: Qt itself sees only to the width, and squeezes them. Without a
    ``heading``, its body begins with what says how things are (a Statement)."""

    def __init__(self, title, heading="", text="", parent=None, wide=400):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, SPACE_L)
        layout.setSpacing(0)
        if heading:
            self.heading = WrappedLabel(heading, "Heading")
            layout.addWidget(self.heading)
            layout.addSpacing(SPACE_S)
        self.body = QVBoxLayout()
        self.body.setSpacing(SPACE_M)
        layout.addLayout(self.body, 1)
        layout.addSpacing(SPACE_XL)
        if text:
            self.body.addWidget(WrappedLabel(text))
        self.setMinimumWidth(min(wide, 400))
        self.resize(wide, 0)  # (no taller than it needs)

    def event(self, event):
        done = super().event(event)
        if event.type() in (QEvent.LayoutRequest, QEvent.Resize) and self.layout() is not None:
            was, least = self.minimumHeight(), max(0, self.layout().totalHeightForWidth(self.width()))
            self.setMinimumHeight(least)
            if self.height() == was > least:  # (nobody made it taller: it goes with what it says)
                self.resize(self.width(), least)
        return done


class Statement(QWidget):
    """How things are, in plain words: a sign of what kind that is, or a ring that
    turns as long as something goes on, the words themselves as a heading, and what
    there is to add under them. More can be put under that, in ``words``."""

    def __init__(self):
        super().__init__()
        self.sign = IconLabel(size=SIGN)
        self.spinner = Spinner(SIGN - 4)
        self.heading = WrappedLabel(role="Heading")
        self.text = WrappedLabel()
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_M)
        for sign in (self.sign, self.spinner):
            row.addWidget(sign, 0, Qt.AlignTop)
        self.words = QVBoxLayout()
        self.words.setSpacing(SPACE_S)
        self.words.addWidget(self.heading)
        self.words.addWidget(self.text)
        row.addLayout(self.words, 1)

    def say(self, heading, text, sign="info", ink=None):
        """``sign`` is a tone ("success", "info", "warning", "error"), or an icon in an ``ink``."""
        self.spinner.hide()
        self.sign.show_icon(TONE_ICONS.get(sign, sign), ink=ink or sign)
        self.sign.show()
        self._put(heading, text)

    def work(self, heading, text):
        """Something goes on that takes a while."""
        self.sign.hide()
        self.spinner.show()
        self._put(heading, text)

    def _put(self, heading, text):
        self.heading.setText(heading)
        self.text.setText(text)
        self.text.setVisible(bool(text))

    @property
    def running(self):
        return not self.spinner.isHidden()


class ToCopy(QFrame):
    """A line of text to compare or to paste, with a button that copies it. One that
    ``wraps`` takes as many lines as it needs."""

    def __init__(self, text="", tip="Copy it", wraps=False):
        super().__init__()
        self.setObjectName("Field")
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE_S + 2, SPACE_XS if wraps else 0, 1, SPACE_XS if wraps else 0)
        row.setSpacing(SPACE_XS)
        self.label = set_mono(QLabel(), small=True)
        self.label.setTextFormat(Qt.PlainText)
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.label.setSizePolicy(self.label.sizePolicy().Ignored, self.label.sizePolicy().verticalPolicy())
        self.label.setWordWrap(wraps)
        row.addWidget(self.label, 1)
        self.button = QToolButton()
        self.button.setObjectName("RowButton")
        self.button.setFixedSize(24, 24)
        self.button.setToolTip(tip)
        self.button.setAccessibleName(tip)
        self.button.clicked.connect(self._copy)
        row.addWidget(self.button, 0, Qt.AlignTop if wraps else Qt.AlignVCenter)
        self.setText(text)

    def text(self):
        return self._text

    def setText(self, text):
        self._text = text
        self.label.setText(joined(text, "-"))  # ("--" ended a line, "upgrade" began the next)
        set_icon(self.button, "copy")

    def _copy(self):
        QGuiApplication.clipboard().setText(self.text())
        set_icon(self.button, "check", ink="success")
