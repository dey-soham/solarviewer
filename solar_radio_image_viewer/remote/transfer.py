"""
Showing a file on its way from a server: how much of it has come, how fast, how
long the rest may take, and since when nothing has. FetchLine is in the foot of the
window that waits; wait_for_download is for one that waits for one file, such as the
next image of a server's folder.
"""

import os
import time

from PyQt5.QtCore import QEventLoop, Qt, QTimer
from PyQt5.QtWidgets import QApplication, QDialog

from ..ui import background
from ..ui.activity import begin_activity
from ..ui.busy import waiting
from ..ui.indicator import in_words
from ..ui.messages import JobLine
from ..ui.widgets import as_typed, dialog_layout
from .browser_parts import progress_text, size_text

# Seconds without a sign of life before a job on the server says so
STALL_NOTE = 5


class Speed:
    """How fast a transfer goes, by the last seconds of it: a network is not as
    fast all the time."""

    SECONDS = 15  # looked back
    AFTER = 3  # s: it is not told from less

    def __init__(self):
        self._seen = []  # (when, the bytes there then), one a second

    def note(self, done, now):
        """``done`` bytes are here."""
        if not self._seen or now - self._seen[-1][0] >= 1:
            self._seen = self._seen[-self.SECONDS:] + [(now, done)]

    def now(self):
        """Bytes a second, 0 if that is not known yet."""
        if not self._seen:
            return 0
        (since, before), (when, done) = self._seen[0], self._seen[-1]
        return (done - before) / (when - since) if when - since >= self.AFTER else 0


class FetchLine(JobLine):
    """What is fetched, how much of it has come, how fast, and about how long the
    rest takes. From ``fetch`` to ``end`` it follows a DownloadThread: connect the
    signals of that to ``on_progress`` and ``on_phase``. For what else the server is
    waited for there is ``start``, as of any JobLine."""

    _name = ""  # of the file that is fetched

    def _begin(self, text):
        self._speed, self._heard, self._name = Speed(), time.monotonic(), ""
        self.text.setToolTip("")
        super()._begin(text)

    def fetch(self, name, stop):
        """The file ``name`` is about to be fetched; ``stop()`` gives that up."""
        self.start(f"Fetching {name}", stop)
        self._name = name
        self.text.setToolTip(as_typed(name))

    def on_phase(self, text):
        """What is done before any bytes come, as for a folder."""
        self._heard = time.monotonic()
        self.say(text)

    def on_progress(self, done, total):
        """``done`` of ``total`` bytes are here (of a whole folder, for a CASA image)."""
        self._heard = time.monotonic()
        self._speed.note(done, self._heard)
        self.say(f"Fetching {self._name}")
        self.progress(done, total)

    def _say_how_far(self):
        quiet, speed = time.monotonic() - self._heard, self._speed.now()
        far = [progress_text(self._done, self._total)] if self._total else []
        if quiet >= STALL_NOTE and self._stop is not None:
            far.append(f"nothing has come for {quiet:.0f} s" if self._name else f"{quiet:.0f} s")
        elif speed and self._done < self._total:
            far += [f"{size_text(round(speed))}/s", in_words((self._total - self._done) / speed)]
        self.far.setText(" · ".join(far))
        self.bar.setVisible(bool(self._total))
        self.bar.setRange(0, 1000)  # (bytes are too many for it)
        self.bar.setValue(int(1000 * self._done / self._total) if self._total else 0)


class DownloadDialog(QDialog):
    """The file ``name`` on its way, and Stop."""

    def __init__(self, name, parent=None):
        super().__init__(parent.window() if parent is not None else None)
        self.setWindowTitle("Fetching from the server")
        self.setWindowModality(Qt.WindowModal)
        self.setMinimumWidth(560)
        layout = dialog_layout(self)
        self.transfer = FetchLine()
        self.transfer.fetch(name, self.reject)
        layout.addWidget(self.transfer)


@waiting()  # (nothing else is to begin meanwhile)
def wait_for_download(parent, thread):
    """Start the DownloadThread ``thread`` and wait for it, the window of
    ``parent`` drawing meanwhile; returns the path of the copy. As every wait
    of the application (see ui.background): a short one shows in the pill
    alone, a longer one has a window with Stop, which raises
    InterruptedError at once, whatever the thread waits on."""
    name = os.path.basename(thread.remote_path)
    ended, stopped = {}, []
    thread.finished.connect(lambda copy: ended.update(copy=copy))
    thread.error.connect(lambda reason: ended.update(error=reason))
    dialog = DownloadDialog(name, parent)
    dialog.rejected.connect(lambda: stopped.append(True))
    thread.progress.connect(dialog.transfer.on_progress)
    thread.phase.connect(dialog.transfer.on_phase)
    thread.start()
    app = QApplication.instance()
    due = time.monotonic() + background.SHOW_AFTER_MS / 1000
    poll = QTimer()  # wakes the waiting below to look at the thread
    try:
        with begin_activity(f"Fetching {name}…", parent, blocking=False):
            while not thread.wait(10) and time.monotonic() < due:
                app.processEvents(QEventLoop.ExcludeUserInputEvents)
        if not (ended or thread.isFinished()):
            poll.start(20)
            loop = QEventLoop()
            with background.only_dialog(dialog):
                dialog.show()
                while not (ended or stopped or thread.isFinished()):
                    loop.processEvents(QEventLoop.AllEvents | QEventLoop.WaitForMoreEvents)
    finally:
        poll.stop()
        dialog.transfer.end()
        dialog.hide()
        dialog.deleteLater()
    if stopped and not ended:
        thread.cancel()
        raise InterruptedError(f"Stopped: {name} was not fetched")
    thread.wait()
    app.processEvents(QEventLoop.ExcludeUserInputEvents)  # (its last word may be on its way)
    if "copy" not in ended:
        raise RuntimeError(ended.get("error", "the transfer ended unexpectedly"))
    return ended["copy"]
