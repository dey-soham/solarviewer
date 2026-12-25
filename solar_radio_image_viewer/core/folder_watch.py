"""
Noticing that something was written into a folder.
"""

from PyQt5.QtCore import QFileSystemWatcher, QObject, QTimer, pyqtSignal

BURST_MS = 300  # files written together are one change
POLL_MS = 5000


class FolderWatch(QObject):
    """Says when a ``folder`` may hold something new: at once where the system
    tells, and every few seconds in any case, since it tells nothing of a
    network disk."""

    changed = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.folder = None  # the one watched, or None
        self._system = QFileSystemWatcher(self)
        self._system.directoryChanged.connect(self._told)
        self._soon = QTimer(self, singleShot=True, interval=BURST_MS)
        self._soon.timeout.connect(self.changed)
        self._slowly = QTimer(self, interval=POLL_MS)
        self._slowly.timeout.connect(self.changed)

    def watch(self, folder):
        self.stop()
        self.folder = folder
        self._system.addPath(folder)
        self._slowly.start()

    def stop(self):
        if self.folder is not None:
            self._system.removePath(self.folder)
        self.folder = None
        self._soon.stop()
        self._slowly.stop()

    def _told(self, _folder):
        # (not put off by each file more: of many in a row it tells as they come)
        if self.folder is not None and not self._soon.isActive():
            self._soon.start()
