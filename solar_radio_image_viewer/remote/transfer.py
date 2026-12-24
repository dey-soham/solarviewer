"""
Showing a file on its way from a server: how much of it has come, how long
the rest may take, and since when nothing has.
"""

import time

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget

from ..ui.download_parts import _duration_text
from .browser_parts import ElidedLabel, progress_text

# Seconds without data before a download says so
STALL_NOTE = 5


class TimeLeft:
    """About how long a transfer still takes, going by how fast the last
    seconds of it came."""

    SECONDS = 15  # looked back
    LEAST = 5  # seconds left that are worth saying

    def __init__(self):
        self._seen = []  # (when, the bytes there then), one a second
        self._text = ""

    def text(self, done, total):
        """" · ≈ 40 s left", or nothing (too early to tell, or almost done)."""
        now = time.monotonic()
        if not self._seen or now - self._seen[-1][0] >= 1:
            self._seen = self._seen[-self.SECONDS:] + [(now, done)]
            since, before = self._seen[0]
            left = 0
            if len(self._seen) > 3 and done > before:
                left = (total - done) * (now - since) / (done - before)
            self._text = f" · ≈ {_duration_text(left)} left" if left > self.LEAST else ""
        return self._text


class TransferLine(QWidget):
    """What is fetched and how much of it has come, over a thin bar. Between
    ``start`` and ``stop`` it follows the signals of a DownloadThread:
    connect them to ``on_progress`` and ``on_phase``."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        line = QHBoxLayout()
        line.setSpacing(12)
        self.label = ElidedLabel(mode=Qt.ElideMiddle)
        self.label.setObjectName("Meta")
        line.addWidget(self.label, 1)
        self.amount = QLabel()
        self.amount.setObjectName("DetailMono")
        self.amount.setProperty("muted", "true")
        line.addWidget(self.amount)
        layout.addLayout(line)
        self.bar = QProgressBar()
        self.bar.setObjectName("ThinProgress")
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)
        self._clock = QTimer(self)  # nothing comes: for how long
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._say)
        self._name = ""
        self._phase = None  # what a folder's download is doing before any bytes
        self._come = ""  # how much of it is here
        self._left = TimeLeft()
        self._heard = 0.0  # when the server last sent something

    def start(self, name):
        """The file ``name`` is about to be fetched."""
        self._name = name
        self._phase, self._come, self._left = None, "", TimeLeft()
        self._heard = time.monotonic()
        self.label.setToolTip(name)
        self.amount.setText("")
        self.bar.setRange(0, 0)  # (moving until the size is known)
        self._say()
        self._clock.start()

    def stop(self):
        self._clock.stop()

    def on_phase(self, text):
        self._phase = text
        self._heard = time.monotonic()
        self._say()

    def on_progress(self, done, total):
        """``done`` of ``total`` bytes are here (of a whole folder, for a
        CASA image)."""
        self._phase = None
        self._heard = time.monotonic()
        self._say()
        if total > 0:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(1000 * done / total))
            self._come = progress_text(done, total)
            self.amount.setText(self._come + self._left.text(done, total))

    def _say(self):
        """What is going on, and if nothing has come for a while how long (a
        stalled transfer is given up only after two minutes)."""
        text = self._phase or f"Downloading {self._name}"
        quiet = time.monotonic() - self._heard
        if quiet >= STALL_NOTE:
            text += f" · no data for {quiet:.0f} s"
            self.amount.setText(self._come)  # (with no guess at the time left)
        self.label.setText(text)
