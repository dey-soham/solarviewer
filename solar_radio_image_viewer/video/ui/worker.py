"""
Making the video in a background thread.
"""

import time

from PyQt5.QtCore import QThread, pyqtSignal

from ...ui.saving import why_not_written
from ...utils.reasons import because, why_failed
from ...utils.sizes import progress_text

SHOW_S = 0.2  # so long after a frame was shown as it was made comes the next that is


class VideoWorker(QThread):
    """Makes the video in the background; cancel() stops it after the frame
    being written (no file is left behind). Once all frames are written it
    is too late: the video gets finished, and video_created says so."""

    video_created = pyqtSignal(str)  # output file
    error = pyqtSignal(str)
    cancelled = pyqtSignal()
    progress = pyqtSignal(int, int)  # frames written, total frames
    status = pyqtSignal(str, int, int)  # what is being done, done, total (0, 0: unknown)
    frame_made = pyqtSignal(int, object)  # some of the frames, to look at: its number, RGB pixels

    def __init__(self, files, output_file, options, remote=None):
        super().__init__()
        # Images on a server (RemoteFiles): fetched first, then the video is
        # made here from the local copies
        self.remote = remote
        self.files = files
        self.output_file = output_file
        self.options = options
        self.is_cancelled = False
        # What could not be drawn: message -> number of frames
        self.problems = {}
        self.waited_for = True  # the frame sent last has been shown (the window says so)

    def run(self):
        from ..creator import create_video

        def on_progress(done, total):
            self.progress.emit(done, total)
            return not self.is_cancelled

        shown = 0

        def on_frame(number, frame):
            nonlocal shown
            if self.waited_for and time.monotonic() - shown >= SHOW_S:
                self.waited_for, shown = False, time.monotonic()
                self.frame_made.emit(number, frame)

        files, options = self.files, self.options
        if self.remote is not None:
            from ...remote.remote_files import Cancelled

            try:
                files, options = self._fetch(files, options)
            except Cancelled:
                self.cancelled.emit()
                return
            except Exception as e:
                self.error.emit(because(f"the images could not be fetched from {self.remote.label}", why_failed(e)))
                return
        try:
            result = create_video(
                files,
                self.output_file,
                options,
                progress_callback=on_progress,
                problems=self.problems,
                status_callback=self.status.emit,
                frame_callback=on_frame,
            )
        except Exception as e:
            if self.is_cancelled:
                self.cancelled.emit()
            else:
                self.error.emit(why_not_written(e, self.output_file))
            return
        if result is None:
            self.cancelled.emit()
        else:
            self.video_created.emit(result)

    def _fetch(self, files, options):
        """Fetch every frame's images from the server (unless cached);
        (files, options) with the local copies."""
        from ..remote_video import fetch_chosen, frame_paths, localize

        remote = self.remote

        def report(done, total, fetched, count):
            self.status.emit(
                f"Fetching from {remote.label} ({progress_text(done, total)})", fetched, count
            )

        def fetch(paths):
            return remote.fetch(
                paths,
                progress=report,
                cancelled=lambda: self.is_cancelled,
                checking=lambda done, total: self.status.emit(f"Checking the images on {remote.label}", done, total),
            )

        self.status.emit(f"Checking the images on {remote.label}", 0, 0)
        local = fetch(frame_paths(files, options, range(len(files))))
        fetch_chosen(files, options, lambda paths: local.update(fetch(paths)))
        return localize(files, options, lambda path: local.get(path, path))

    def cancel(self):
        self.is_cancelled = True

