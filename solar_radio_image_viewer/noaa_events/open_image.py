"""
The image that is open in the main window, for the Solar activity window: when
it was taken, which of its folder is nearest to a time, and showing that one.
"""

import re
from datetime import datetime, timedelta

from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from ..ui.busy import busy
from ..ui.timeline import EPOCH

FOLLOW_MS = 150  # at most this often, as images are played


def parsed(text):
    """The datetime of an image's time as the program writes it, "2023-03-10T
    13:25:00.3", None for a day alone or anything else."""
    found = re.match(r"(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)(\.\d+)?", str(text or ""))
    if found is None:
        return None
    try:
        when = datetime.fromisoformat(f"{found[1]}T{found[2]}")
    except ValueError:
        return None
    return when + timedelta(microseconds=round(float(found[3] or 0) * 1e6))


class OpenImage(QObject):
    """``changed`` says that another image is on screen, or none."""

    changed = pyqtSignal()

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._wait = QTimer(self, singleShot=True, interval=FOLLOW_MS, timeout=self.changed)
        host = self._host()
        if hasattr(host, "windowTitleChanged"):  # (its title names the image, whatever brought it)
            host.windowTitleChanged.connect(self._look_soon)

    def _look_soon(self):
        if not self._wait.isActive():
            self._wait.start()

    def _host(self):
        """The main window that the window belongs to, None without one."""
        parent = self._window.parent()
        if parent is None:
            return None
        host = parent if hasattr(parent, "tab_widget") else parent.window()
        return host if hasattr(host, "tab_widget") else None

    @property
    def can_be(self):
        """Whether there is a main window that could have one."""
        return self._host() is not None

    def _pane(self):
        """The pane that has one now (whichever this window was opened from)."""
        host = self._host()
        pane = host.tab_widget.currentWidget() if host is not None else None
        return pane if pane is not None and pane.source_path() else None

    def there(self):
        """Whether there is one."""
        return self._pane() is not None

    def when(self):
        """When the one on screen was taken; None without one, or if nothing
        says its time of day. Nothing is read from the disk."""
        on_screen = getattr(self._pane(), "image_on_screen", None)
        return parsed(on_screen()[2]) if on_screen is not None else None

    def read_when(self):
        """The same as its file tells it: a plain date, for one that says no
        more, as in its name."""
        pane = self._pane()
        if pane is None:
            return None
        with busy("Reading the observation time…", self._window):
            return pane._observation_datetime()

    def _timeline(self):
        return getattr(self._pane(), "timeline", None)

    def nearest(self, when):
        """When the one of its folder nearest to ``when`` was taken: the one on
        screen, if nothing is known of the others."""
        timeline = self._timeline()
        step = None if timeline is None else timeline.nearest((when - EPOCH).total_seconds())
        seconds = None if step is None else timeline.time_of(step)
        return self.when() if seconds is None else EPOCH + timedelta(seconds=seconds)

    def span(self):
        """When the first and the last of its folder were taken, None if there
        are no others, or nothing is known of them."""
        timeline = self._timeline()
        steps = [] if timeline is None else timeline.steps
        if len(steps) < 2:
            return None
        ends = [timeline.time_of(step) for step in (steps[0], steps[-1])]
        return None if None in ends else tuple(EPOCH + timedelta(seconds=seconds) for seconds in ends)

    def show(self, when):
        """The main window comes forward with the one taken at ``when``."""
        self._host()._tool_link_server().show_time(when.isoformat())

    def open_spectrum(self, path):
        """The main window's Dynamic spectrum shows the file ``path``."""
        self._host().open_spectrum(path)
