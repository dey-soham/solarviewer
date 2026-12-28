"""
What the window "Dynamic spectra from Measurement Sets"
(pipeline/dynamic_spectra_dialog.py) is made of: the line under a field, the pages
of its large part, the picture of what the data covers, the plot that came out, and
the card of a job left on a server.
"""

from PyQt5.QtCore import QPointF, QRectF, QSizeF, Qt
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from ..ui.activity import Spinner
from ..ui.icons import IconLabel
from ..ui.styles import (
    FONT_CAPTION,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XL,
    SPACE_XS,
    set_tone,
    text_font,
    theme_manager,
)
from ..ui.widgets import ElidedLabel, ScrollPage, kicker, quiet_button
from ..ui.work_window import NAMES

SIGNS = {"warning": "triangle-alert", "error": "circle-alert"}


def stacked(*widgets, apart=SPACE_XS):
    """The ``widgets`` one under the other, as one."""
    whole = QWidget()
    column = QVBoxLayout(whole)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(apart)
    for widget in widgets:
        column.addWidget(widget)
    return whole


def from_to(first, last):
    """Two fields for the ends of a range, "to" between them."""
    whole = QWidget()
    row = QHBoxLayout(whole)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(SPACE_S)
    to = QLabel("to")
    to.setObjectName("Label")
    row.addWidget(first, 1)
    row.addWidget(to)
    row.addWidget(last, 1)
    return whole


class FieldNote(QLabel):
    """The line under a field: what there is to say of what it holds or, in the
    place of that and in red, what is wrong with it. Not there while there is
    neither."""

    def __init__(self):
        super().__init__()
        self.setObjectName("Hint")
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)  # (a path in it can be copied)
        self._said, self._wrong = ("", None), ""
        self.hide()

    def say(self, text, tone=None):
        self._said = text, tone
        self._write()

    def refuse(self, text):
        """The field is wrong, as ``text`` says; "" when it no longer is."""
        self._wrong = text
        self._write()

    def wrong(self):
        return self._wrong

    def _write(self):
        text, tone = (self._wrong, "error") if self._wrong else self._said
        self.setText(text)
        if self.property("tone") != tone:
            set_tone(self, tone)
        self.setVisible(bool(text))


class Facts(QWidget):
    """What is known of a thing, a line for each: its name, and what it is."""

    def __init__(self):
        super().__init__()
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(SPACE_M)
        self._grid.setVerticalSpacing(SPACE_S)
        self._grid.setColumnMinimumWidth(0, NAMES)
        self._grid.setColumnStretch(1, 1)
        self.rows = []  # [(its name, what it is), ...], labels, used again

    def say(self, facts):
        """``facts``: [(name, text, tooltip), ...]."""
        while len(self.rows) < len(facts):
            name, value = QLabel(), QLabel()
            name.setObjectName("Label")
            value.setTextFormat(Qt.PlainText)
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            at = len(self.rows)
            self._grid.addWidget(name, at, 0, Qt.AlignTop)
            self._grid.addWidget(value, at, 1)
            self.rows.append((name, value))
        for at, (name, value) in enumerate(self.rows):
            called, text, tip = facts[at] if at < len(facts) else ("", "", "")
            name.setText(called)
            value.setText(text)
            for label in (name, value):
                label.setToolTip(tip)
                label.setVisible(bool(called))
        self.setVisible(bool(facts))


class Remark(QWidget):
    """Something to know, or to look at, about what one will get or has got: a
    sign that says how bad it is, and the words."""

    def __init__(self, text, tone=None, tip=""):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_S)
        if tone in SIGNS:
            row.addWidget(IconLabel(SIGNS[tone], 16, tone), 0, Qt.AlignTop)
        self.label = QLabel(text)
        self.label.setTextFormat(Qt.PlainText)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.label.setToolTip(tip)
        row.addWidget(self.label, 1)


class Page(ScrollPage):
    """A page of the large part: its heading, with a short note at the right; the
    one ``figure`` that leads; ``text``, a line or a few on it; what can be done
    about it (``add_action``). What is added to ``column`` comes under these."""

    def __init__(self, heading=""):
        body = QWidget()
        self.column = QVBoxLayout(body)
        self.column.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, SPACE_XL)
        self.column.setSpacing(SPACE_L)
        self.heading, self.note = kicker(heading), QLabel()
        self.note.setObjectName("Caption")
        head = QHBoxLayout()
        head.setSpacing(SPACE_S)
        head.addWidget(self.heading)
        head.addStretch(1)
        head.addWidget(self.note)
        self.column.addLayout(head)
        self.figure = QLabel()
        self.figure.setObjectName("Title")
        self.figure.setTextFormat(Qt.PlainText)
        self.figure.setWordWrap(True)
        self.spinner = Spinner(16)
        self.spinner.hide()
        self.text = QLabel()
        self.text.setTextFormat(Qt.PlainText)
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.sign = IconLabel("triangle-alert", 16, "warning")
        self.sign.hide()
        leads = QHBoxLayout()
        leads.setSpacing(SPACE_S)
        leads.addWidget(self.spinner, 0, Qt.AlignVCenter)
        leads.addWidget(self.figure, 1)
        words = QHBoxLayout()
        words.setSpacing(SPACE_S)
        words.addWidget(self.sign, 0, Qt.AlignTop)
        words.addWidget(self.text, 1)
        said = QVBoxLayout()
        said.setSpacing(SPACE_XS)
        said.addLayout(leads)
        said.addLayout(words)
        self.column.addLayout(said)
        self._actions = QWidget()
        actions = QHBoxLayout(self._actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(SPACE_S)
        actions.addStretch(1)
        self._actions.hide()
        self.column.addWidget(self._actions)
        super().__init__(body, fades="surface")

    def set_foot(self, height):
        """The room left under what is in it, in pixels."""
        margins = self.column.contentsMargins()
        margins.setBottom(height)
        self.column.setContentsMargins(margins)

    def add_action(self, verb, slot):
        """A button of the page, seen once ``offer`` names it. Returns it."""
        button = QPushButton(verb)
        button.setAutoDefault(False)
        button.clicked.connect(lambda: slot())
        button.hide()
        row = self._actions.layout()
        row.insertWidget(row.count() - 1, button)
        return button

    def offer(self, *buttons):
        """Of its actions these can be done now."""
        row = self._actions.layout()
        for button in (row.itemAt(at).widget() for at in range(row.count() - 1)):
            button.setVisible(button in buttons)
        self._actions.setVisible(bool(buttons))

    def say(self, figure, text="", tone=None):
        """The ``figure`` that leads and the ``text`` under it, with a sign before it
        in the colour of the ``tone`` "warning" or "error"."""
        self.figure.setText(figure)
        self.figure.setVisible(bool(figure))
        self.text.setText(text)
        self.text.setVisible(bool(text))
        self.text.setProperty("tone", tone)  # (told by the sign: a paragraph in yellow is hard to read)
        self.sign.setVisible(bool(text) and tone in SIGNS)
        if tone in SIGNS:
            self.sign.show_icon(SIGNS[tone], ink=tone)


def on_pixels(painter, rect):
    """``rect`` with its edges on whole pixels of the screen, and at least one
    wide and high: what is filled has sharp edges then."""
    to_screen = painter.deviceTransform()
    there = to_screen.mapRect(QRectF(rect))
    left, top = round(there.left()), round(there.top())
    size = max(1, round(there.right()) - left), max(1, round(there.bottom()) - top)
    return to_screen.inverted()[0].mapRect(QRectF(left, top, *size))


class Coverage(QWidget):
    """What the data covers, drawn as the spectrum will be: time to the right,
    frequency upwards, and a block for each piece of the band of each Measurement
    Set. What the ranges chosen leave out is only outlined, and what no data
    covers stays empty."""

    AXIS = 18  # px, under it, for the times
    LEAST, MOST = 96, 190  # px: its height with them

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(self.LEAST)
        self.setMaximumHeight(self.MOST)
        self.blocks, self.whole, self.used = [], None, None
        self._marks = ("", ""), ("", "")
        theme_manager.register_callback(lambda _theme: self.update(), owner=self)

    def show_data(self, blocks, used, times, frequencies):
        """``blocks``: (first time, last, lowest frequency, highest) of each piece;
        ``used``: the same of what the spectrum takes of them; ``times`` and
        ``frequencies``: what is written at the two ends of each side."""
        self.blocks, self.used = blocks, used
        firsts, lasts, lows, highs = zip(*blocks) if blocks else ((0,), (1,), (0,), (1,))
        self.whole = min(firsts), max(lasts), min(lows), max(highs)
        self._marks = times, frequencies
        self.setAccessibleName(f"The data, {times[0]} to {times[1]}, {frequencies[0]} to {frequencies[1]}")
        self.update()

    def _place(self, room, block):
        """The rectangle of ``block`` in ``room``."""
        t0, t1, f0, f1 = self.whole
        wide, high = max(t1 - t0, 1e-9), max(f1 - f0, 1e-9)
        left = room.left() + room.width() * (block[0] - t0) / wide
        right = room.left() + room.width() * (block[1] - t0) / wide
        top = room.bottom() - room.height() * (block[3] - f0) / high
        foot = room.bottom() - room.height() * (block[2] - f0) / high
        return QRectF(left, top, right - left, foot - top)

    def paintEvent(self, _event):
        if not self.blocks:
            return
        palette = theme_manager.palette
        painter = QPainter(self)
        painter.setFont(text_font(FONT_CAPTION))
        metrics = painter.fontMetrics()
        (first, last), (low, high) = self._marks
        side = max(metrics.horizontalAdvance(low), metrics.horizontalAdvance(high)) + SPACE_S
        ground = QRectF(side, 0, self.width() - side, self.height() - self.AXIS)
        painter.fillRect(on_pixels(painter, ground), QColor(palette["field"]))
        blocks = [on_pixels(painter, self._place(ground, block)) for block in self.blocks]
        for block in blocks:
            painter.fillRect(block, QColor(palette["fill"]))
        if self.used is not None:
            taken = on_pixels(painter, self._place(ground, self.used))
            for block in blocks:
                painter.fillRect(block & taken, QColor(palette["accent_soft"]))
            ratio = self.devicePixelRatioF()
            line = max(1, round(ratio)) / ratio
            for edge in (QRectF(taken.left(), taken.top(), taken.width(), line),
                         QRectF(taken.left(), taken.bottom() - line, taken.width(), line),
                         QRectF(taken.left(), taken.top(), line, taken.height()),
                         QRectF(taken.right() - line, taken.top(), line, taken.height())):
                painter.fillRect(edge, QColor(palette["accent_text"]))
        painter.setPen(QColor(palette["text_3"]))
        text = metrics.height()
        painter.drawText(QRectF(0, 0, side - SPACE_S, text), Qt.AlignRight | Qt.AlignTop, high)
        painter.drawText(QRectF(0, ground.bottom() - text, side - SPACE_S, text), Qt.AlignRight | Qt.AlignBottom, low)
        foot = QRectF(ground.left(), ground.bottom() + 2, ground.width(), self.AXIS - 2)
        painter.drawText(foot, Qt.AlignLeft | Qt.AlignVCenter, first)
        painter.drawText(foot, Qt.AlignRight | Qt.AlignVCenter, last)
        painter.end()


class PlotPicture(QWidget):
    """The plot that came out, as large as there is room for."""

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(160)
        self.setAccessibleName("The plot of the dynamic spectrum")
        self._image = self._fitted = None

    def show_image(self, image):
        """``image``: a QImage, or None for none."""
        self._image, self._fitted = image, None
        self.setVisible(image is not None)
        self.update()

    def paintEvent(self, _event):
        if self._image is None:
            return
        scale = self.devicePixelRatioF()
        room = self.size() * scale
        if self._fitted is None or self._fitted[0] != room:
            fitted = self._image.scaled(room, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            fitted.setDevicePixelRatio(scale)
            self._fitted = room, fitted
        painter = QPainter(self)
        picture = self._fitted[1]
        painter.drawImage(on_pixels(painter, QRectF(QPointF(0, 0), QSizeF(picture.size()) / scale)).topLeft(), picture)
        painter.end()


class EarlierJob(QFrame):
    """A job that was started on the server before and whose result has not been
    fetched: what it makes, how it stands, and what can be done."""

    def __init__(self, follow, forget):
        super().__init__()
        self.setObjectName("Tile")
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE_M, SPACE_S, SPACE_S, SPACE_S)
        row.setSpacing(SPACE_M)
        row.addWidget(IconLabel("server", 16, "text_2"))
        self.name = ElidedLabel(role="Strong")
        self.state = ElidedLabel(role="Caption", mode=Qt.ElideRight)
        row.addWidget(stacked(self.name, self.state, apart=0), 1)
        self.follow_button = QPushButton("Follow it")
        self.follow_button.setToolTip("Follow the job again")
        self.follow_button.setAutoDefault(False)
        self.follow_button.clicked.connect(lambda: follow())
        self.forget_button = quiet_button("Forget", lambda: forget())
        buttons = QHBoxLayout()
        buttons.setSpacing(SPACE_XS)
        buttons.addWidget(self.follow_button)
        buttons.addWidget(self.forget_button)
        row.addLayout(buttons)

    def say(self, name, state):
        self.name.setFullText(name)
        self.state.setFullText(state)
