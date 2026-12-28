"""
Garbage is collected on the thread of the windows, and on no other.

Python looks for garbage (objects that nothing but each other refers to) on
whichever thread makes one object too many: a worker's as well as the
windows'. It then asks every object what it refers to, and for a QObject PyQt5
looks that up in its table of connections, without a lock. The thread of the
windows may just be adding to that table, as it does hundreds of times for a
new tab or dialog: once in a while the program ended there with a segmentation
fault. So Python's own collecting is off in a process with windows, and a
timer on their thread does what Python would have done by then, by the same
measures. (The worker processes have no windows, and collect as ever.)

Now and then all there is is gone through. What the libraries consist of, a
quarter of a million objects that stay, is left out of that: with it the
windows stood still for 0.15 s each time, a movie on them too. What went is
then given back to the system.
"""

import gc

from PyQt5.QtCore import QObject, Qt, QTimer
from PyQt5.QtWidgets import QApplication

from ..utils.memory import give_memory_back
from .qt_exit import before_qt_exit

EVERY_MS = 500
FIRST_MS = 5000  # (the start makes a quarter of a million objects, which stay)
FEW = 60_000  # objects: for fewer new ones all there is is not gone through (a step to the next image leaves 8,500)


def _how_many(*generations):
    """The number of objects in these ``generations`` of Python's. Counted within one
    call, during which no other thread runs: with a list of them at hand, the tuple
    that a thread was just making had an owner too many, and its work ended with a
    SystemError."""
    return sum(map(len, map(gc.get_objects, generations)))


class GarbageCollector(QObject):
    """Collects while the event loop of ``app`` runs."""

    def __init__(self, app):
        super().__init__(app)
        self.setObjectName("GarbageCollector")
        self._young = 0  # how often Python would have gone through the youngest objects since the older ones' turn
        self._old, self._come = 0, 0  # the objects that were left of all, and those that have come to them since
        self._timer = QTimer(self)
        self._timer.setInterval(EVERY_MS)
        self._timer.timeout.connect(self.collect)
        QTimer.singleShot(FIRST_MS, self._timer.start)
        gc.disable()
        before_qt_exit(self._timer.stop)

    def collect(self):
        """Do what Python would have done since the last time."""
        made, (least, passes, *_) = gc.get_count()[0], gc.get_threshold()
        if not 0 < least < made:
            return
        self._young += made // least
        if self._young <= passes or QApplication.mouseButtons():  # (nothing that takes long while the user drags)
            gc.collect(0)
            return
        self._young = 0
        reached = _how_many(0, 1)
        enough = max(self._old // 4, FEW)  # (a quarter: Python's own measure for going through all there is)
        if self._come + reached > enough:
            # Many of those that came have gone by themselves since: in a movie nearly all
            self._come = _how_many(2) - self._old
        if self._come + reached > enough:
            gc.collect()
            give_memory_back()
            self._old, self._come = _how_many(2), 0
        else:
            self._come += reached - gc.collect(1)


def start_collecting(app):
    """Have garbage collected on the thread of ``app`` from now on."""
    if app.findChild(QObject, "GarbageCollector", Qt.FindDirectChildrenOnly) is None:
        GarbageCollector(app)
        keep_what_is_loaded()


def keep_what_is_loaded():
    """All objects there are stay, and are not gone through any more: to call
    once libraries are loaded, before a window is made (none of its objects
    would ever go)."""
    gc.freeze()
