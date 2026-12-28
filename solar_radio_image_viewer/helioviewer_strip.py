"""
What stands under the picture of the Sun while there is a movie: which images
it is of and how far they have come, the buttons that play it, and their times
along a band, where a click chooses one.
"""

import math
from datetime import timedelta

from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

from .helioviewer_timeline import FrameBand, Playback
from .noaa_events.day_axis import GOES_COLOUR, GUTTER, KeptPicture, decades_of, draw_curve, goes_text
from .ui.icons import set_icon
from .ui.messages import JobLine, job_bar
from .ui.styles import CONTROL_HEIGHT, FONT_CAPTION, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, set_tone, text_font, theme_manager
from .ui.widgets import ElidedLabel, link_button, with_widest_digits

PLAY = 36  # px across, as in the main window


class HelioBand(FrameBand):
    """The time band with, under its lanes, the GOES 1–8 Å curve of the
    range's day(s) when Solar Activity has saved it (no fetch here)."""

    GOES = 44  # px: room for the curve and the class letters beside it

    def __init__(self, axis=None, parent=None, inset=SPACE_L):
        self.goes = {}  # date -> one value per minute, None in a gap
        self._curve = KeptPicture()
        super().__init__(axis, parent, inset)

    def set_goes(self, curves):
        """``{day: flux}`` for the days the range touches; empty for no lane."""
        self.goes = {day: list(flux) for day, flux in (curves or {}).items() if flux}
        self._set_height()

    def _set_height(self):
        super()._set_height()
        if getattr(self, "goes", None):
            self.setFixedHeight(self.height() + self.GOES)

    def _goes_points(self):
        """``[(hours, value)]`` of the curve inside the band's range, in order."""
        points = []
        for day in sorted(self.goes):
            base = (day - self.axis.day).days * 24
            for minute, value in enumerate(self.goes[day]):
                hours = base + minute / 60
                if value is not None and value > 0 and self.axis.first <= hours <= self.axis.last:
                    points.append((hours, value))
                elif points and points[-1] is not None:
                    points.append(None)  # a gap
        return points

    def _flux_at(self, hours):
        """At the nearest minute: (its hours, the flux or None)."""
        minutes = round(hours * 60)
        flux = self.goes.get(self.axis.day + timedelta(days=minutes // 1440), ())
        value = flux[minutes % 1440] if len(flux) == 1440 else None
        return minutes / 60, value if value is not None and value > 0 else None

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.goes:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        palette = theme_manager.palette
        left, right = self.axis.x_of(self.axis.start, self), self.axis.x_of(self.axis.end, self)
        top = self.height() - 2 - self.GOES
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_3"]))
        painter.drawText(QRectF(self.inset, top, GUTTER - SPACE_S, self.LANE), Qt.AlignVCenter, "GOES 1–8 Å")
        points = self._goes_points()
        decades = decades_of(point[1] for point in points if point is not None)
        area = QRectF(left, top, right - left, self.GOES)
        if decades is None:
            painter.drawText(area, Qt.AlignCenter, "No GOES data in this range")
            painter.end()
            return
        low, high = decades
        y_of = lambda value: top + self.GOES - 1 - (math.log10(value) - low) / (high - low) * (self.GOES - 2)
        painter.setFont(text_font(FONT_CAPTION))
        last_label_y = None
        for name, power in (("A", -8), ("B", -7), ("C", -6), ("M", -5), ("X", -4)):
            if low <= power <= high:
                y = y_of(10.0 ** power)
                painter.setPen(QPen(QColor(palette["line"]), 1, Qt.DotLine))
                painter.drawLine(QPointF(left, y), QPointF(right, y))
                # The letter beside its line, kept inside the lane and clear of the one before
                label_y = min(max(y, top + 6), top + self.GOES - 6)
                if last_label_y is None or abs(label_y - last_label_y) >= 11:
                    painter.setPen(QColor(palette["text_3"]))
                    painter.drawText(QRectF(left - 14, label_y - 7, 11, 14), Qt.AlignRight | Qt.AlignVCenter, name)
                    last_label_y = label_y

        def curve(painter):
            across = self.axis.across(self)
            painter.setClipRect(area)
            painter.setPen(QPen(QColor(GOES_COLOUR), 1.2))
            draw_curve(painter, (point and QPointF(across(point[0]), y_of(point[1])) for point in points))

        self._curve.paint(painter, self, (area, self.axis.view, self.axis.whole, self.goes), curve)
        if self._pointer is not None and self.axis.moves.part is None and area.contains(QPointF(self._pointer)):
            hours, flux = self._flux_at(self.axis.hours_at(self._pointer.x(), self))
            told = (hours, "no data", None) if flux is None else (hours, goes_text(flux), (y_of(flux), GOES_COLOUR))
            self.axis.paint_told(self, painter, palette, told, self._pointer, self.RULER - 2, self.height() - 2)
        painter.end()


class MovieStrip(QFrame):
    """The strip: ``band`` with the times, ``playback`` that plays them,
    ``job`` while images are fetched, and what else is done with a movie.
    ``saved`` is sent for "Save movie…" and ``closed`` for the way back to one
    image."""

    saved = pyqtSignal()
    closed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Timeline")
        column = QVBoxLayout(self)
        column.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_S)
        column.setSpacing(SPACE_XS)

        top = QHBoxLayout()
        top.setSpacing(SPACE_S)
        self.words = ElidedLabel(role="SecondaryText", mode=Qt.ElideRight)
        self.words.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.link = link_button("", lambda: self._deed())
        self._deed = None
        self.link.hide()
        said = QWidget()
        said_row = QHBoxLayout(said)
        said_row.setContentsMargins(0, 0, 0, 0)
        said_row.setSpacing(SPACE_S)
        said_row.addWidget(self.words)
        said_row.addWidget(self.link)
        said_row.addStretch(1)
        self._bar = job_bar(self)
        self.job = JobLine(bar=self._bar)
        self.job.text.setObjectName("SecondaryText")
        self.working = False
        self._line = QStackedWidget()
        self._line.setFixedHeight(CONTROL_HEIGHT)
        for widget in (said, self.job):
            self._line.addWidget(widget)
        top.addWidget(self._line, 1)
        top.addSpacing(SPACE_S)
        self.save_button = QPushButton("Save movie…")
        self.save_button.setToolTip("As an MP4 video, a GIF or a folder of pictures (Ctrl+E)")
        self.save_button.clicked.connect(self.saved)
        top.addWidget(self.save_button)
        self.close_button = self._button("x", "Back to one image", self.closed)
        top.addWidget(self.close_button)
        column.addLayout(top)

        row = QHBoxLayout()
        row.setSpacing(0)
        self.band = HelioBand(inset=0)
        self.playback = Playback(self.band)
        self.prev_button = self._button("chevron-left", "The image before ([)", lambda: self.band.step_frame(-1))
        self.next_button = self._button("chevron-right", "The next image (])", lambda: self.band.step_frame(1))
        self.play_button = QPushButton()
        self.play_button.setObjectName("PlayButton")
        self.play_button.setFixedSize(PLAY, PLAY)
        self.play_button.clicked.connect(self.playback.toggle)
        keys = QWidget()
        buttons = QHBoxLayout(keys)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(SPACE_XS)
        for button in (self.prev_button, self.play_button, self.next_button):
            buttons.addWidget(button)
        row.addWidget(keys, 0, Qt.AlignVCenter)
        row.addSpacing(SPACE_L)
        row.addWidget(self.band, 1, Qt.AlignVCenter)
        row.addSpacing(SPACE_S)
        told = QWidget()
        lines = QVBoxLayout(told)
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(0)
        self.time_label, self.count_label = QLabel(), QLabel()
        self.time_label.setObjectName("Strong")
        self.count_label.setObjectName("Caption")
        lines.addWidget(self.time_label)
        lines.addWidget(self.count_label)
        row.addWidget(told, 0, Qt.AlignVCenter)
        column.addLayout(row)
        self.playback.changed.connect(self._playing)
        self._playing(False)
        self.tell(None)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._bar.setGeometry(0, 0, self.width(), self._bar.sizeHint().height())  # (along its upper edge)

    @staticmethod
    def _button(icon, tip, slot):
        button = QPushButton()
        button.setObjectName("IconOnlyNBGButton")
        button.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
        set_icon(button, icon)
        button.setToolTip(tip)
        button.setAccessibleName(tip.partition(" (")[0])
        button.clicked.connect(lambda: slot.emit() if hasattr(slot, "emit") else slot())
        return button

    def _playing(self, playing):
        set_icon(self.play_button, "pause" if playing else "play", 16, ink="accent_text" if playing else "text")
        self.play_button.setProperty("playing", "true" if playing else "false")
        self.play_button.style().unpolish(self.play_button)
        self.play_button.style().polish(self.play_button)
        self.play_button.setToolTip("Pause (Space or P)" if playing else "Play (Space or P)")
        self.play_button.setAccessibleName("Pause" if playing else "Play")

    def tell(self, frame, count=0):
        """Which one of ``count`` is shown."""
        self.time_label.setText(f"{frame.observed:%H:%M:%S}" if frame is not None else "")
        self.count_label.setText(f"{frame.index + 1:,} of {count:,}" if frame is not None else "")
        for label, widest in ((self.time_label, "00:00:00"), (self.count_label, f"{count:,} of {count:,}")):
            label.ensurePolished()
            label.setMinimumWidth(label.fontMetrics().horizontalAdvance(with_widest_digits(label.fontMetrics(), widest)) + 2)

    # ------------------------------------------------------------ what it says

    def say(self, text, tone=None, link=None, link_tip=""):
        """What the movie is of, or what is missing of it (``tone``), with
        ``link``, (words, what it does), for that."""
        self.words.setFullText(text)
        set_tone(self.words, tone)
        words, self._deed = link or ("", None)
        self.link.setText(words)
        self.link.setToolTip(link_tip)
        self.link.setVisible(link is not None)

    def start(self, text, stop):
        """Its images are being fetched; ``stop()`` ends that early."""
        self.working = True
        self.job.start(text, stop)
        self._line.setCurrentIndex(1)

    def go_on(self, text, done=0, total=0):
        """They have come to ``text``, ``done`` of ``total``."""
        self.job.say(text)
        self.job.progress(done, total)

    def end(self):
        self.working = False
        self.job.end()
        self._line.setCurrentIndex(0)
