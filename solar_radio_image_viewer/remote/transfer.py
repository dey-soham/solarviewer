"""
Showing a file on its way from a server: how much of it has come, how fast, how
long the rest may take, and since when nothing has. FetchLine is in the foot of the
window that waits; wait_for_download is for one that waits for one file, such as the
next image of a server's folder.
"""

import os
import time
from concurrent.futures import Future

from PyQt5.QtCore import QEventLoop
from PyQt5.QtWidgets import QApplication

from ..ui.background import wait_for
from ..ui.indicator import in_words
from ..ui.messages import JobLine
from ..ui.widgets import as_typed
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


class _OnItsWay:
    """What the wait for the DownloadThread ``thread`` says (see ui.background.wait_for)."""

    def __init__(self, thread):
        self.copy = Future()  # its path, once it is there
        self._thread = thread
        self._doing = f"Fetching {os.path.basename(thread.remote_path)}…"
        self._done, self._total, self._speed, self._heard = 0, 0, Speed(), time.monotonic()
        thread.progress.connect(self._came)
        thread.phase.connect(self._does)
        thread.finished.connect(self.copy.set_result)
        thread.error.connect(self._failed)

    def _failed(self, why):
        self.copy.set_exception(RuntimeError(why))

    def _does(self, text):
        self._doing, self._heard = text, time.monotonic()

    def _came(self, done, total):
        self._does(f"Fetching {os.path.basename(self._thread.remote_path)}…")
        self._speed.note(done, self._heard)
        self._done, self._total = done, total

    def so_far(self):
        if self._thread.isFinished() and not self.copy.done():
            QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)  # (its last word may be on its way)
            if not self.copy.done():
                self.copy.set_exception(RuntimeError("the transfer ended unexpectedly"))
        done, total, quiet, speed = self._done, self._total, time.monotonic() - self._heard, self._speed.now()
        far, left = [progress_text(done, total)] if total else [], ""
        if quiet >= STALL_NOTE:
            far.append(f"nothing has come for {quiet:.0f} s")
        elif speed and done < total:
            far.append(f"{size_text(round(speed))}/s")
            left = in_words((total - done) / speed)
        # (in thousandths: bytes are too many for a bar)
        return self._doing, 1000 * done // (total or 1), 1000 if total else 0, " · ".join(far), left


def wait_for_download(parent, thread):
    """Start the DownloadThread ``thread`` and wait for it as for all that takes
    a while; returns the path of the copy. Stop raises ui.background.Cancelled at
    once, whatever the thread waits on."""
    coming = _OnItsWay(thread)
    thread.start()
    copy = wait_for(parent, coming.so_far()[0], coming.copy, on_cancel=thread.cancel, so_far=coming.so_far)
    thread.wait()  # (it has said its last word, and ends)
    return copy
