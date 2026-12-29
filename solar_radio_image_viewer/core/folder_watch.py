"""
Noticing that something was written into a folder, or into one of several.
"""

from PyQt5.QtCore import QFileSystemWatcher, QObject, QTimer, pyqtSignal

BURST_MS = 300  # files written together are one change
POLL_MS = 5000


class FolderWatch(QObject):
    """Says when one of its ``folders`` may hold something new: at once where
    the system tells, and every few seconds in any case, since it tells nothing
    of a network disk."""

    changed = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.folders = ()  # those watched
        self._system = None  # a QFileSystemWatcher, of which the system has only so many
        self._soon = QTimer(self, singleShot=True, interval=BURST_MS)
        self._soon.timeout.connect(self.changed)
        self._slowly = QTimer(self, interval=POLL_MS)
        self._slowly.timeout.connect(self.changed)

    def watch(self, *folders):
        self.stop()
        if self._system is None:
            self._system = QFileSystemWatcher(self)
            self._system.directoryChanged.connect(self._told)
        self.folders = folders
        self._system.addPaths(folders)
        self._slowly.start()

    def stop(self):
        if self._system is not None and self._system.directories():
            self._system.removePaths(self._system.directories())
        self.folders = ()
        self._soon.stop()
        self._slowly.stop()

    def look_again(self):
        """One of the folders was away and is there again: the system tells of the one that
        went, if of any."""
        if self.folders:
            self._system.removePaths(self.folders)
            self._system.addPaths(self.folders)

    def _told(self, _folder):
        # (not put off by each file more: of many in a row it tells as they come)
        if self.folders and not self._soon.isActive():
            self._soon.start()
