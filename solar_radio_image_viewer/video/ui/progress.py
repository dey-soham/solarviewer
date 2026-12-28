"""
A long job in the background, which outlives the window that began it.
"""

from PyQt5.QtCore import QThread, pyqtSignal

_jobs = set()  # those running: a QThread must outlive its run, whatever became of its window


class Job(QThread):
    """Runs ``work(progress)`` in the background, ``progress(text, done=0,
    total=0)`` saying how it goes."""

    done = pyqtSignal(object)
    failed = pyqtSignal(str)
    progress = pyqtSignal(str, int, int)

    def __init__(self, work):
        super().__init__()
        self.work = work
        self.finished.connect(self._ended)

    def start(self):
        _jobs.add(self)
        super().start()

    def _ended(self):
        _jobs.discard(self)

    def _report(self, text, done=0, total=0):
        self.progress.emit(text, done, total)

    def run(self):
        try:
            self.done.emit(self.work(self._report))
        except Exception as e:
            self.failed.emit(str(e))
