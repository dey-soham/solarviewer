"""
The preview of the window Save video: rendering frames in a worker process,
the frame shown (drag a box on it), and what is under it to go through them.
"""

import logging
import multiprocessing
import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import as_completed
from concurrent.futures.process import BrokenProcessPool

import numpy as np
from PyQt5.QtCore import QObject, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...processing.image_meta import file_signature
from ...processing.planes import cube_of
from ...ui.activity import begin_activity
from ...ui.icons import set_icon
from ...ui.messages import Banner
from ...ui.styles import (
    CONTROL_HEIGHT,
    RADIUS_LG,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    set_tone,
    theme_manager,
)
from ...ui.widgets import WrappedLabel, link_button, with_widest_digits
from ...utils.sizes import progress_text
from ...utils.words import counted
from .helpers import reason_of

logger = logging.getLogger(__name__)

# So much of the height of a frame in the smallest window can go to what is said under it
SHARED = 120
# Rendered frames are kept up to this much memory (100 frames of 1000 x 1000)
FRAMES_KEPT_BYTES = 300e6
AT_ONCE = -1  # the id of a request for something to see while the frames are looked for
LONG_S = 0.4  # reading all images is not over in a moment, if it has gone on for so many seconds


def _setup_key(files, options):
    """What a preview's frames depend on (not which one is shown)."""
    # (the times follow from the files)
    return repr((files, sorted((k, repr(v)) for k, v in options.items() if k != "frame_times")))


class PreviewRenderer(QObject):
    """Renders preview frames in a background thread, newest request first.

    Frames are made by the video code itself (prepare_video_options,
    process_image), in a worker process like the video's frames, so the
    preview frame is exactly the video frame (this process's matplotlib
    settings follow the app's theme). What was read of all frames (the global
    range, the line plot's curves, steady contour levels) and recent frames
    are kept, so stepping through frames, replaying them and changing their
    look is quick. If the range of all takes long to find, the frame comes in
    that of its own image first, as in the main window (``ahead``).
    """

    # request id, RGB frame or None, problems (without a frame: why there is
    # none), geometry (see creator.process_image)
    rendered = pyqtSignal(int, object, object, object)
    ahead = pyqtSignal(int, object, object)  # request id, frame, geometry: until ``rendered``
    status = pyqtSignal(int, str, int, int)  # request id, what is being done, done, total

    def __init__(self):
        super().__init__()
        self._condition = threading.Condition()
        self._request = None
        self._stopped = False
        self._forget_all = False
        self._scans = OrderedDict()  # (scan, key) -> what it gave (see creator.scan_keys)
        # (setup key, frame index) -> (frame, problems, geometry)
        self._frames = OrderedDict()
        self._executor = None  # the worker processes
        self._converted = {}  # (coordinates, cache folder) -> images converted
        # Images on a server (RemoteFiles): fetched as previewed (the first,
        # middle and last frames, and those shown), or all with render_all
        self.remote = None
        self.render_all = False
        self.all_fetched = False
        self.fetched_frames = 0  # frames with a local copy (read by the window)
        self.failure = ""  # why the frame rendered last could not be, if it is no fault of its image
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def request(self, request_id, files, index, options):
        """Render frame ``index``; replaces any request not yet started."""
        with self._condition:
            self._request = (request_id, list(files), index, dict(options))
            self._condition.notify()

    def forget(self):
        """Read everything again next time ("Read again": images were changed in place)."""
        with self._condition:
            self._forget_all = True

    def stop(self):
        with self._condition:
            self._stopped = True
            self._condition.notify()
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)

    def _superseded(self):
        """Whether the work going on is for nobody any more: stop what can be
        stopped (fetching, reading all frames, converting)."""
        return self._stopped or self._request is not None

    def _say(self, request_id, text, done=0, total=0):
        self.status.emit(request_id, text, done, total)

    def _start_workers(self):
        """Frames are drawn one at a time; reading all of them (range, line plot,
        steady levels) uses all the processes."""
        from ...processing.workers import import_modules, process_pool_executor

        drawing = "solar_radio_image_viewer.video.creator"
        workers = max(1, min(4, multiprocessing.cpu_count() - 1))
        self._executor = process_pool_executor(workers, preload=[drawing])
        for _ in range(workers):
            self._executor.submit(import_modules, (drawing,))

    def _run(self):
        from ..creator import NothingToShow

        try:  # (that takes a second or two: they start while the images are being looked for)
            self._start_workers()
        except Exception as e:  # (the window has closed again, or the first frame will say why)
            logger.debug(f"The preview's processes did not start: {e}")
            self._executor = None
        while True:
            with self._condition:
                while self._request is None and not self._stopped:
                    self._condition.wait()
                if self._stopped:
                    self._frames.clear()  # (the window may be kept after it closed)
                    self._scans.clear()
                    if self._executor is not None:
                        self._executor.shutdown(wait=False, cancel_futures=True)
                    return
                request, self._request = self._request, None
                if self._forget_all:
                    self._forget_all = False
                    self._frames.clear()
                    self._scans.clear()
                    self._converted.clear()
            request_id, self.failure = request[0], ""
            try:
                frame, problems, geometry = self._render(*request)
            except NothingToShow as e:
                frame, problems, geometry = None, [str(e).rstrip(".")], {}
            except Exception as e:
                if isinstance(e, BrokenProcessPool) and self._executor is not None:
                    # A worker died reading the frames: a new one next time
                    self._executor.shutdown(wait=False, cancel_futures=True)
                    self._executor = None
                if self._superseded():
                    continue  # what is newer takes over; this one's work stops
                logger.error(f"Preview failed: {e}")
                self.failure = reason_of(e)
                frame, problems, geometry = None, [], {}
            if self._stopped:
                continue
            if request_id != AT_ONCE:
                self.rendered.emit(request_id, frame, problems, geometry)
            elif geometry:
                self.ahead.emit(request_id, frame, geometry)

    def _render(self, request_id, files, index, options):
        from ..creator import (
            SCANS,
            calculate_global_stats,
            prepare_video_options,
            process_image_wrapper,
            scan_keys,
        )
        from ..region import chosen_images

        asked = scan_keys(files, options)
        if self.remote is not None:
            files, options = self._fetch(request_id, files, index, options)
        # (what the region was chosen on need not be a frame: it can go, and come back, meanwhile)
        chosen = [file_signature(cube_of(path)[0]) for path in chosen_images(options, files)]
        options = dict(options, _chosen_files=chosen)

        frame_key = (_setup_key(files, options), index)
        if frame_key in self._frames:
            self._frames.move_to_end(frame_key)
            return self._frames[frame_key]

        if self._executor is None:
            self._start_workers()
        if not self._frames:
            self._say(request_id, "Getting ready to draw…")
        self._convert(request_id, files, index, options)
        scans = {(SCANS[scan], scan, key) for scan, key in scan_keys(files, options).items()}
        # The workers keep contour images between frames (one video id)
        options = dict(options, video_id=f"preview-{id(self)}")
        for option, *scan in scans:
            if tuple(scan) in self._scans:
                options[option] = self._scans[tuple(scan)]

        only_range = [option for option, *_ in scans if option not in options] == [SCANS["range"]]
        begun = time.monotonic()
        drawn_for = own = None  # the request whose frame is being drawn in its own range, and that

        def progress(done, total):
            nonlocal drawn_for, own
            # A newer request that needs this scan, too, now waits for it; any
            # other does not
            newer = self._request
            if self._stopped or (
                newer is not None and not asked.items() <= scan_keys(newer[1], newer[3]).items()
            ):
                return False
            waiting = newer or (request_id, files, index, options)
            self._say(waiting[0], "Reading the images…", done, total)
            long = 2 * done < total and time.monotonic() - begun > LONG_S
            if only_range and long and waiting[0] != drawn_for and (newer is None or self.remote is None):
                drawn_for, own = waiting[0], self._draw_alone(*waiting[1:])
            elif own is not None and own.done():
                (_, frame, _, geometry), own = own.result(), None
                if geometry:  # (what is wrong with it is said when that range is there)
                    self.ahead.emit(drawn_for, frame, geometry)
            return True

        options = prepare_video_options(files, options, self._executor, progress)
        global_stats = calculate_global_stats(files, options)
        for option, *scan in scans:
            self._scans[tuple(scan)] = options.get(option)
            self._scans.move_to_end(tuple(scan))
        while len(self._scans) > 12:
            self._scans.popitem(last=False)
        if self._superseded():
            raise RuntimeError("Superseded")

        self._say(request_id, "Drawing the image…")
        try:
            _, frame, problems, geometry = self._executor.submit(
                process_image_wrapper, (files[index], index, options, global_stats)
            ).result()
        except Exception:
            # A broken worker: start a new one next time
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None
            raise
        if geometry:  # (what is to be said of the range that all have goes with each)
            geometry = {**geometry, "of_all": global_stats if options.get("range_mode") == 2 else None}
        self._keep_frame(frame_key, (frame, problems, geometry))
        return frame, problems, geometry

    def _draw_alone(self, files, index, options):
        """The frame ``index`` in the range of its own image: a Future of what
        process_image_wrapper gives."""
        from ..creator import prepare_video_options, process_image_wrapper

        options = prepare_video_options(files, {**options, "range_mode": 1})
        return self._executor.submit(process_image_wrapper, (files[index], index, options, None))

    def _keep_frame(self, key, rendered):
        self._frames[key] = rendered
        kept = sum(frame.nbytes for frame, _, _ in self._frames.values() if frame is not None)
        while kept > FRAMES_KEPT_BYTES and len(self._frames) > 1:
            frame, _, _ = self._frames.popitem(last=False)[1]
            kept -= frame.nbytes if frame is not None else 0

    def _fetch(self, request_id, files, index, options):
        """Fetch from the server what this preview needs (the sample frames
        and frame ``index``, or all of them with render_all, and what the region
        was chosen on); (files, options) with the local copies (where not
        fetched yet: paths that can't be read)."""
        from ..remote_video import fetch_chosen, frame_paths, localize, sample_indices

        remote = self.remote
        indices = range(len(files)) if self.render_all else sorted(
            set(sample_indices(len(files))) | {index}
        )

        def report(done, total, fetched, count):
            self._say(
                request_id, f"Fetching from {remote.label} ({progress_text(done, total)})…", fetched, count
            )

        def fetch(paths):
            missing = [path for path in paths if not remote.cached(path)]
            if missing:
                remote.fetch(
                    missing,
                    progress=report,
                    cancelled=self._superseded,
                    checking=lambda done, total: self._say(
                        request_id, f"Checking the images on {remote.label}…", done, total
                    ),
                )

        fetch(frame_paths(files, options, indices))
        fetch_chosen(files, options, fetch)

        def copy_of(path):
            return remote.cached(path, ask=False)

        self.all_fetched = all(map(copy_of, frame_paths(files, options, range(len(files)))))
        self.fetched_frames = sum(bool(copy_of(p)) for p in files)

        def local_of(path):
            return copy_of(path) or remote.unfetched(path)

        local_files, options = localize(files, options, local_of)
        available = sum(os.path.exists(p) for p in local_files)
        # With more frames fetched, the range and line plot are worked out again
        return local_files, dict(options, _fetched_frames=available)

    def _convert(self, request_id, files, index, options):
        """Convert the images this preview reads to the video's coordinates,
        and export CASA images to FITS, in the worker (not in the app): the
        first and shown frames, or all of them where all are read (see
        creator.scan_keys), and what the region was chosen on."""
        from ..composite import frames_to_scan
        from ..creator import _convert_one, files_to_convert, scan_keys
        from ..region import chosen_images

        target = options.get("coordinates") or "native"
        scans = set(scan_keys(files, options))
        if scans - {"composite"}:
            indices = range(len(files))
        else:  # (of a composite one frame is read, unless all have one range)
            indices = sorted({0, index}.union(frames_to_scan(options) if scans else ()))
        others = options.get("difference_files") or []
        paths = files_to_convert(
            [*(files[i] for i in indices), *chosen_images(options, files)],
            [others[i] for i in indices if i < len(others)], target,
        )
        cache_dir = options.get("coordinate_cache")
        todo = [p for p in paths if p not in self._converted.get((target, cache_dir), set())]
        if not todo:
            return
        if target == "native":
            text = "Reading the CASA images…"
        else:
            text = f"Converting the images to {'Solar XY' if target == 'hpc' else 'RA/Dec'}…"
        self._say(request_id, text)
        converted = self._converted.setdefault((target, cache_dir), set())
        futures = {self._executor.submit(_convert_one, (p, target, cache_dir)): p for p in todo}
        try:
            for count, future in enumerate(as_completed(futures), 1):
                if not future.cancelled():
                    converted.add(futures[future])
                self._say(request_id, text, count, len(todo))
                if self._superseded():
                    raise RuntimeError("Superseded")
        finally:
            for future in futures:
                future.cancel()


class PreviewImage(QLabel):
    """The preview frame, as it will be written: on a desk neither white nor
    black, with a thin edge, so that a white frame ends where it ends. Dragging a box
    on it emits ``dragged`` with the box in pixels of the frame (left, top,
    right, bottom). Without a frame it shows its text, and ``under`` that what
    can be done about it. ``over`` is a line that can lie on it, at its top."""

    dragged = pyqtSignal(float, float, float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.frame_size = None  # (width, height) of the frame shown
        self._frame = None  # the frame, a QPixmap
        self._fitted = None  # it, in the size it is shown
        self._start = None  # (widget point, frame point) where the drag began
        self._box = None  # QRect being dragged, in widget pixels
        self.over = self.under = None

    def show_frame(self, frame):
        """Show ``frame``, rows of RGB pixels."""
        frame = np.ascontiguousarray(frame)
        height, width = frame.shape[:2]
        image = QImage(frame.data, width, height, 3 * width, QImage.Format_RGB888)
        self._frame, self._fitted = QPixmap.fromImage(image.copy()), None
        self.frame_size = (width, height)
        self.setText("")
        self.setCursor(Qt.CrossCursor)  # (a box can be dragged)
        self.update()

    def show_text(self, text):
        self._frame = self._fitted = self.frame_size = self._start = self._box = None
        self.unsetCursor()
        self.setText(text)

    def pixmap(self):
        """The frame shown, or None."""
        return self._frame

    def frame_rect(self):
        """Where the frame is: whole, in the middle, clear of the edges."""
        width, height = self.frame_size
        room = QRectF(self.rect()).adjusted(SPACE_L, SPACE_L, -SPACE_L, -SPACE_L)
        scale = min(room.width() / width, room.height() / height)
        shown = QRectF(0, 0, width * scale, height * scale)
        shown.moveCenter(room.center())
        return QRectF(shown.toAlignedRect())  # (whole pixels: a sharp edge)

    def _frame_point(self, pos):
        """Point of the frame at widget position ``pos``."""
        shown = self.frame_rect()
        return (
            (pos.x() - shown.left()) * self.frame_size[0] / shown.width(),
            (pos.y() - shown.top()) * self.frame_size[1] / shown.height(),
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.frame_size:
            # In frame pixels now: the preview may be resized while dragging
            self._start = (event.pos(), self._frame_point(event.pos()))
            self._box = QRect(event.pos(), QSize())
            self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._start is not None:
            self._box = QRect(self._start[0], event.pos()).normalized()
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._start is not None and event.button() == Qt.LeftButton:
            (start, (x0, y0)), self._start, self._box = self._start, None, None
            self.update()
            if (event.pos() - start).manhattanLength() >= 6:  # not a click
                x1, y1 = self._frame_point(event.pos())
                self.dragged.emit(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        super().mouseReleaseEvent(event)

    def place_over(self):
        """The line over the picture is as wide as it needs to be, in the middle."""
        if self.over is None or self.over.isHidden():
            return
        width = min(self.over.wanted_width(), self.width() - 2 * SPACE_M)
        self.over.resize(width, self.over.heightForWidth(width))
        self.over.move((self.width() - width) // 2, SPACE_M)

    def place_under(self):
        if self.under is None or self.under.isHidden():
            return
        said = self.fontMetrics().boundingRect(self.contentsRect(), Qt.AlignCenter | Qt.TextWordWrap, self.text())
        self.under.adjustSize()
        self.under.move((self.width() - self.under.width()) // 2, said.bottom() + SPACE_S)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_over()
        self.place_under()

    def paintEvent(self, event):
        palette = theme_manager.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette["fill"]))
        painter.drawRoundedRect(QRectF(self.rect()), RADIUS_LG, RADIUS_LG)
        painter.setRenderHint(QPainter.Antialiasing, False)
        if self._frame is not None:
            self._draw_frame(painter, palette)
        painter.end()
        super().paintEvent(event)  # (its text)

    def _draw_frame(self, painter, palette):
        shown = self.frame_rect()
        ratio = self.devicePixelRatioF()
        size = (shown.size() * ratio).toSize()
        if self._fitted is None or self._fitted.size() != size:
            self._fitted = self._frame.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        painter.drawPixmap(shown, self._fitted, QRectF(self._fitted.rect()))
        painter.setPen(QColor(palette["edge"]))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(shown.toRect().adjusted(-1, -1, 0, 0))
        if self._box is not None:
            colour = QColor(palette["accent_text"])
            painter.setPen(QPen(colour, 2, Qt.DashLine))
            colour.setAlpha(40)
            painter.setBrush(colour)
            painter.drawRect(self._box)


def frame_point_to_region(geometry, x, y):
    """Point (x, y) of a rendered frame (pixels from its top left) in pixels
    of its image, which those of a region chosen on it are."""
    left, top, right, bottom = geometry["axes"]
    (x_lo, x_hi), (y_lo, y_hi) = geometry["xlim"], geometry["ylim"]
    data_x = x_lo + (x - left) / (right - left) * (x_hi - x_lo)
    data_y = y_lo + (bottom - y) / (bottom - top) * (y_hi - y_lo)
    origin_x, origin_y = geometry["origin"]
    return data_x + origin_x, data_y + origin_y


def zoom_region(bounds, whole, factor=None, size=None):
    """Region (x_min, x_max, y_min, y_max, inclusive) around the middle of
    ``bounds`` (None: the ``whole``, all there is to see), ``factor`` times its
    size or ``size`` (width, height) pixels, kept inside the whole. None if it
    would show all of it."""
    x_min, x_max, y_min, y_max = bounds or whole
    if size is None:
        size = ((x_max - x_min + 1) * factor, (y_max - y_min + 1) * factor)
    new = []
    for low, high, length, first, last in (
        (x_min, x_max, size[0], *whole[:2]), (y_min, y_max, size[1], *whole[2:])
    ):
        length = int(round(min(max(length, 2), last - first + 1)))
        start = int(round((low + high) / 2 - (length - 1) / 2))
        start = max(first, min(start, last + 1 - length))
        new += [start, start + length - 1]
    return None if new == list(whole) else tuple(new)


class DragHint(Banner):
    """Over the picture: what a drag on it is for now, when it is not to zoom. Its
    link leaves that: it needs no cross beside it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.close_button.hide()

    def wanted_width(self):
        words = self.text.fontMetrics().horizontalAdvance(self.text.text())
        return self.sizeHint().width() + words + 2


class PreviewPanel(QWidget):
    """The video frame being previewed, large, and under it Play, a slider through
    the frames, when the one that is seen was taken and which it is, and the buttons
    that zoom."""

    drag_left = pyqtSignal()  # it is not for what it was asked for any more

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._work = None  # what is under way for the preview, an ui.activity.Activity

        self.image_label = PreviewImage()
        self.image_label.setObjectName("Label")
        self.image_label.setWordWrap(True)
        self.image_label.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setMinimumSize(320, 240 - SHARED)
        self.image_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout.addWidget(self.image_label, 1)
        self.drag_hint = self.image_label.over = DragHint(self.image_label)
        self.again_button = self.image_label.under = link_button("Try again", parent=self.image_label)
        self.again_button.setToolTip("Read again what could not be read")
        self.again_button.hide()

        # What could not be drawn on the frame shown
        self.problems_label = WrappedLabel()
        self.problems_label.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, 0)
        set_tone(self.problems_label, "warning")
        self.problems_label.hide()
        layout.addWidget(self.problems_label)

        # Images on a server: what the preview shows so far, and all of it
        self.remote_row = QWidget()
        remote_row = QHBoxLayout(self.remote_row)
        remote_row.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, 0)
        remote_row.setSpacing(SPACE_S)
        self.remote_note = QLabel()
        self.remote_note.setObjectName("Hint")
        self.remote_note.setWordWrap(True)
        self.remote_note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        remote_row.addWidget(self.remote_note, 1)
        self.render_all_button = link_button("Fetch all")
        self.render_all_button.setToolTip(
            "Fetch the images of every frame from the server, so that all can be\n"
            "seen and played here (they are kept for the video)"
        )
        self.stop_fetch_button = link_button("Stop")
        self.stop_fetch_button.setToolTip("Stop fetching: what is here so far is kept for next time")
        self.stop_fetch_button.hide()
        remote_row.addWidget(self.render_all_button)
        remote_row.addWidget(self.stop_fetch_button)
        layout.addWidget(self.remote_row)
        self.show_remote(False)

        controls = QHBoxLayout()
        controls.setContentsMargins(SPACE_M, SPACE_S, SPACE_S, SPACE_S)
        controls.setSpacing(SPACE_S)
        self.play_button = QPushButton()
        self.play_button.setObjectName("PlayButton")
        self.play_button.setAutoDefault(False)
        self.play_button.setCheckable(True)
        self.play_button.toggled.connect(self._show_playing)
        controls.addWidget(self.play_button)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 0)
        self.slider.setEnabled(False)  # until the frames are known
        self.slider.setToolTip("The frame that is seen (the arrow keys go from one to the next)")
        self.slider.setAccessibleName("Frame")
        self.slider.setMinimumWidth(6 * SPACE_L)  # (else it is a handle alone in the smallest window)
        controls.addWidget(self.slider, 1)
        controls.addSpacing(SPACE_XS)
        # When it was taken, and which of how many it is
        self._words = QWidget()
        words = QVBoxLayout(self._words)
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(0)
        self.time_label, self.frame_label = QLabel(), QLabel()
        for label, role in ((self.time_label, "Strong"), (self.frame_label, "Caption")):
            label.setObjectName(role)
            label.setTextFormat(Qt.PlainText)
            words.addWidget(label)
        controls.addWidget(self._words)
        rule = QFrame()
        rule.setObjectName("VRule")
        rule.setFixedHeight(CONTROL_HEIGHT - SPACE_S)
        controls.addSpacing(SPACE_XS)
        controls.addWidget(rule)
        # As in the main window; they set the part of the image that the video shows
        self.zoom_buttons, self._zoom_tips = {}, {}
        for name, icon, title, tip in (
            ("out", "zoom-out", "Zoom out", "twice as much of the image"),
            ("in", "zoom-in", "Zoom in", "the middle half of what is seen"),
            ("reset", "maximize", "Whole image", "all there is of it"),
            ("degree", "sun", "1° × 1°", "a degree of the sky, around the middle of what is seen"),
        ):
            button = QToolButton()
            button.setObjectName("IconOnlyNBGButton")
            button.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
            set_icon(button, icon, 16)
            button.setAccessibleName(title)
            self._zoom_tips[name] = f"{title}: {tip}"
            self.zoom_buttons[name] = button
            controls.addWidget(button)
        layout.addLayout(controls)
        self._why_not_playable = ""
        self.set_playable("There is nothing to play yet")
        self.set_zoomable(False)
        self.show_place()

    def minimumSizeHint(self):
        """With room for a frame 240 px high. What is said under it takes its lines
        from that, so that the window does not grow for it."""
        smallest, said = super().minimumSizeHint(), self.problems_label
        line = said.minimumSizeHint().height() if said.isVisibleTo(self) else 0
        return QSize(smallest.width(), smallest.height() - line + SHARED)

    # --- what is under way, and what is wrong

    def show_working(self, text, done=0, total=0, stop=None):
        """Something is under way for the preview: ``text``, over the picture, with
        how far it is if ``done`` of ``total`` is known, and Stop if ``stop()``
        ends it. (Nothing is said of what is over at once.)"""
        if self._work is None:
            self._work = begin_activity(text, self, blocking=False, over=self.image_label, stop=stop)
        self._work.update(text, done, total)

    def show_idle(self):
        """Nothing is under way any more."""
        if self._work is not None:
            self._work.finish()
            self._work = None

    def working(self):
        """What is under way, in words, "" for nothing."""
        return self._work.text if self._work is not None else ""

    def show_problems(self, problems):
        """List what could not be drawn (or hide the list if nothing)."""
        self.problems_label.setText("\n".join(message for message in problems))
        self.problems_label.setVisible(bool(problems))

    # --- images on a server

    def show_remote(self, on, all_fetched=False, fetched=0, total=0):
        """How many of the images on a server are here, and what fetches all."""
        missing = on and not all_fetched
        self.remote_row.setVisible(missing)
        if not missing:
            self.stop_fetch_button.hide()
        self.remote_note.setText(
            f"{fetched:,} of {counted(total, 'image')} are here, and the brightness goes by these. The video fetches the rest"
        )

    # --- going through the frames

    def show_place(self, time="", which="", tip=""):
        """The frame that is seen: its ``time``, ``which`` of how many it is, and
        its file as the tooltip."""
        for label, text in ((self.time_label, time), (self.frame_label, which)):
            label.setText(text)
            label.setVisible(bool(text))
            label.setToolTip(tip)
            label.ensurePolished()
            label.setMinimumWidth(label.fontMetrics().horizontalAdvance(with_widest_digits(label.fontMetrics(), text)))
        self._words.setVisible(bool(time or which))

    def set_playable(self, reason=""):
        """Offer Play, or say in its tooltip why not."""
        self._why_not_playable = reason
        if reason:
            self.play_button.setChecked(False)
        self.play_button.setEnabled(not reason)
        self._show_playing()

    def _show_playing(self, *_):
        button, playing = self.play_button, self.play_button.isChecked()
        set_icon(button, "pause" if playing else "play", 16, ink="accent_text" if playing else "text")
        button.setAccessibleName("Pause" if playing else "Play")
        button.setToolTip(
            self._why_not_playable or ("Pause" if playing else "Play it here, as fast as the video goes")
        )
        if button.property("playing") != playing:
            button.setProperty("playing", playing)
            button.style().unpolish(button)
            button.style().polish(button)

    def set_zoomable(self, shown, on_sky=False):
        """Enable the zoom buttons for a frame that is ``shown``, the 1° × 1°
        one if its image is ``on_sky``; else their tooltips say why not."""
        for name, button in self.zoom_buttons.items():
            reason = "" if shown else "There is no frame to zoom yet"
            if shown and name == "degree" and not on_sky:
                reason = "1° × 1° needs images with sky coordinates"
            button.setEnabled(not reason)
            button.setToolTip(reason or self._zoom_tips[name])

    # --- the picture

    def ask_for_drag(self, text):
        """Say, over the picture, what the next drag on it is for ("" for
        a part of the image, as always)."""
        if text:
            self.drag_hint.say(text, "info", ("Leave it", self.drag_left.emit))
            self.drag_hint.raise_()
            self.image_label.place_over()
        else:
            self.drag_hint.hide()
        self._tell_drag()

    def _tell_drag(self):
        frame = self.image_label.frame_size is not None
        asked = "" if self.drag_hint.isHidden() else self.drag_hint.text.text()
        self.image_label.setToolTip((asked or "Drag a box to show only that part of the image") if frame else "")

    def show_frame(self, frame):
        self.image_label.show_frame(frame)
        self.again_button.hide()
        self._tell_drag()

    def show_message(self, text, again=False):
        """``text`` in the place of the picture; it may come if one tries ``again``."""
        self.image_label.show_text(text)
        self.again_button.setVisible(again)
        self.image_label.place_under()
        self._tell_drag()
