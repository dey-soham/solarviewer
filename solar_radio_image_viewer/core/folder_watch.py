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
        self._told_of = ()  # those of them that the system took on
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
        self._ask_system()
        self._slowly.start()

    def stop(self):
        if self._system is not None and self._system.directories():
            self._system.removePaths(self._system.directories())
        self.folders = self._told_of = ()
        self._soon.stop()
        self._slowly.stop()

    @property
    def lost(self):
        """Whether the system no longer tells of one of the folders: it was taken away, and
        another of its name may be there."""
        return bool(self._told_of) and not set(self._told_of).issubset(self._system.directories())

    def look_again(self):
        """One of the folders was away and is there again: the system tells of the one that
        went, if of any."""
        if self.folders:
            self._system.removePaths(self.folders)
            self._ask_system()

    def _ask_system(self):
        self._system.addPaths(self.folders)
        self._told_of = self._system.directories()  # (it can have too many already, and take on none)

    def _told(self, _folder):
        # (not put off by each file more: of many in a row it tells as they come)
        if self.folders and not self._soon.isActive():
            self._soon.start()
