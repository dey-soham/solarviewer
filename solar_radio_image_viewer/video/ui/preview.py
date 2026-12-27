"""
The Create Video window's preview: rendering frames in a worker process,
the frame shown (drag a box on it), and its panel.
"""

import logging
import multiprocessing
import os
import threading
from collections import OrderedDict
from concurrent.futures import as_completed
from concurrent.futures.process import BrokenProcessPool

import numpy as np
from PyQt5.QtCore import QObject, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...processing.image_meta import file_signature
from ...processing.planes import cube_of
from ...remote.browser_parts import ElidedLabel, WrappedLabel, icon
from ...ui.activity import ActivityLabel
from ...ui.icons import launcher_icon
from ...ui.styles import SPACE_L, SPACE_M, SPACE_S, set_tone, theme_manager
from ...ui.widgets import as_typed, segmented

logger = logging.getLogger(__name__)

# So much of the height of a frame in the smallest window can go to what is said under it
SHARED = 120
# Rendered frames are kept up to this much memory (100 frames of 1000 x 1000)
FRAMES_KEPT_BYTES = 300e6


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
    look is quick.
    """

    # request id, RGB frame or None, problems (without a frame: why there is
    # none), geometry (see creator.process_image)
    rendered = pyqtSignal(int, object, object, object)
    status = pyqtSignal(int, str, int, int)  # request id, what is being done, done, total

    def __init__(self):
        super().__init__()
        self._condition = threading.Condition()
        self._request = None
        self._stopped = False
        self._scans = OrderedDict()  # (scan, key) -> what it gave (see creator.scan_keys)
        # (setup key, frame index) -> (frame, problems, geometry)
        self._frames = OrderedDict()
        self._executor = None  # one worker process, started on first use
        self._converted = {}  # (coordinates, cache folder) -> images converted
        # Images on a server (RemoteFiles): fetched as previewed (the first,
        # middle and last frames, and those shown), or all with render_all
        self.remote = None
        self.render_all = False
        self.all_fetched = False
        self.fetched_frames = 0  # frames with a local copy (read by the window)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def request(self, request_id, files, index, options):
        """Render frame ``index``; replaces any request not yet started."""
        with self._condition:
            self._request = (request_id, list(files), index, dict(options))
            self._condition.notify()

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

    def _run(self):
        from ..creator import NothingToShow

        while True:
            with self._condition:
                while self._request is None and not self._stopped:
                    self._condition.wait()
                if self._stopped:
                    self._frames.clear()  # (the window may be kept after it closed)
                    self._scans.clear()
                    return
                request, self._request = self._request, None
            request_id = request[0]
            try:
                frame, problems, geometry = self._render(*request)
            except NothingToShow as e:
                frame, problems, geometry = None, [str(e)], {}
            except Exception as e:
                if isinstance(e, BrokenProcessPool) and self._executor is not None:
                    # A worker died reading the frames: a new one next time
                    self._executor.shutdown(wait=False, cancel_futures=True)
                    self._executor = None
                if self._superseded():
                    continue  # what is newer takes over; this one's work stops
                logger.error(f"Preview failed: {e}")
                self._say(request_id, f"Preview failed: {e}")
                frame, problems, geometry = None, [], {}
            if not self._stopped:
                self.rendered.emit(request_id, frame, problems, geometry)

    def _render(self, request_id, files, index, options):
        from ...processing.workers import process_pool_executor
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
            self._say(request_id, "Starting the preview renderer…")
            # Frames are rendered one at a time; reading all of them (range,
            # line plot, steady levels) uses all the processes
            self._workers = max(1, min(4, multiprocessing.cpu_count() - 1))
            self._executor = process_pool_executor(
                self._workers, preload=["solar_radio_image_viewer.video.creator"]
            )
        self._convert(request_id, files, index, options)
        scans = {(SCANS[scan], scan, key) for scan, key in scan_keys(files, options).items()}
        # The workers keep contour images between frames (one video id)
        options = dict(options, video_id=f"preview-{id(self)}")
        for option, *scan in scans:
            if tuple(scan) in self._scans:
                options[option] = self._scans[tuple(scan)]

        def progress(done, total):
            # A newer request that needs this scan, too, now waits for it; any
            # other does not
            newer = self._request
            if self._stopped or (
                newer is not None and not asked.items() <= scan_keys(newer[1], newer[3]).items()
            ):
                return False
            waiting = request_id if newer is None else newer[0]
            self._say(waiting, f"Reading frames: {done:,} of {total:,}", done, total)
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

        self._say(request_id, "Rendering…")
        try:
            _, frame, problems, geometry = self._executor.submit(
                process_image_wrapper, (files[index], index, options, global_stats)
            ).result()
        except Exception:
            # A broken worker: start a new one next time
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None
            raise
        self._keep_frame(frame_key, (frame, problems, geometry))
        return frame, problems, geometry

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
                request_id,
                f"Fetching from {remote.label}: {fetched:,} of {count:,} images "
                f"({done / 1e6:,.0f} of {total / 1e6:,.0f} MB)",
                int(done / 1e6),
                int(total / 1e6),
            )

        def fetch(paths):
            missing = [path for path in paths if not remote.cached(path)]
            if missing:
                remote.fetch(
                    missing,
                    progress=report,
                    cancelled=self._superseded,
                    checking=lambda done, total: self._say(
                        request_id,
                        f"Checking the images on {remote.label}: {done:,} of {total:,}",
                        done,
                        total,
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
        images = f"{len(todo):,} image{'s' if len(todo) > 1 else ''}"
        if target == "native":
            text = f"Reading {images} (CASA)"
        else:
            name = "helioprojective" if target == "hpc" else "RA/Dec"
            text = f"Converting {images} to {name} coordinates"
        self._say(request_id, f"{text}…")
        converted = self._converted.setdefault((target, cache_dir), set())
        futures = {self._executor.submit(_convert_one, (p, target, cache_dir)): p for p in todo}
        try:
            for count, future in enumerate(as_completed(futures), 1):
                if not future.cancelled():
                    converted.add(futures[future])
                self._say(request_id, f"{text}: {count:,} of {len(todo):,}", count, len(todo))
                if self._superseded():
                    raise RuntimeError("Superseded")
        finally:
            for future in futures:
                future.cancel()


class PreviewImage(QLabel):
    """The preview frame, as it will be written: on a ground of the theme,
    with a thin edge, so that a white frame ends where it ends. Dragging a box
    on it emits ``dragged`` with the box in pixels of the frame (left, top,
    right, bottom). Without a frame it shows its text."""

    dragged = pyqtSignal(float, float, float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.frame_size = None  # (width, height) of the frame shown
        self._frame = None  # the frame, a QPixmap
        self._fitted = None  # it, in the size it is shown
        self._start = None  # (widget point, frame point) where the drag began
        self._box = None  # QRect being dragged, in widget pixels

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
        room = QRectF(self.rect()).adjusted(SPACE_M, SPACE_M, -SPACE_M, -SPACE_M)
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

    def paintEvent(self, event):
        palette = theme_manager.palette
        painter = QPainter(self)
        painter.setPen(QColor(palette["border"]))
        painter.setBrush(QColor(palette["surface"]))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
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
        painter.setPen(QColor(palette["border"]))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(shown.toRect().adjusted(-1, -1, 0, 0))
        if self._box is not None:
            colour = QColor(palette["highlight"])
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


class _Line(ElidedLabel):
    """One line, shortened in its middle where it does not fit, so that the
    preview keeps its size; all of it is in its tooltip."""

    def __init__(self):
        super().__init__(mode=Qt.ElideMiddle)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(as_typed(text))


class PreviewPanel(QWidget):
    """The video frame being previewed, with a frame slider and Play."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_S, SPACE_L, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_S)

        header_row = QHBoxLayout()
        header_row.setSpacing(SPACE_M)
        self.title = QLabel("Preview")
        self.title.setObjectName("SectionTitle")
        header_row.addWidget(self.title)
        # In its place, what a drag on the frame is for when it is not for the
        # region (on two lines where the window is small)
        self.drag_hint = QLabel()
        self.drag_hint.setWordWrap(True)
        set_tone(self.drag_hint, "warning")
        self.drag_hint.hide()
        header_row.addWidget(self.drag_hint, 1)
        header_row.addStretch()
        # Zoom buttons as in the main window; they set the video's region
        self.zoom_buttons = {}
        self._zoom_icons = {}
        self._zoom_tips = {}
        self.play_button = QToolButton()
        for name, picture, title, tip in (
            ("in", "zoom_in.png", "Zoom in", "show the middle half of the region"),
            ("out", "zoom_out.png", "Zoom out", "show twice the region"),
            ("reset", "reset.png", "Whole image", "show all of it, no region"),
            ("degree", "zoom_60arcmin.png", "1° × 1°", "show 1° × 1° around the middle of the region"),
        ):
            button = QToolButton()
            button.setAutoRaise(True)
            button.setIconSize(QSize(16, 16))
            button.setAccessibleName(title)
            self._zoom_icons[name] = picture
            self._zoom_tips[name] = f"{title}: {tip}"
            self.zoom_buttons[name] = button
        header_row.addWidget(segmented(list(self.zoom_buttons.values())))
        layout.addLayout(header_row)
        self.set_zoomable(False)
        self._update_icons()
        theme_manager.register_callback(self._update_icons)

        self.image_label = PreviewImage()
        self.image_label.setObjectName("Hint")
        self.image_label.setWordWrap(True)
        self.image_label.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setMinimumSize(320, 240 - SHARED)
        self.image_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout.addWidget(self.image_label, 1)

        self.status_label = ActivityLabel(parent=self, label=_Line())
        self.status_label.label.setObjectName("SecondaryText")
        layout.addWidget(self.status_label)

        # How far along, when that is known (images fetched, frames read)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("ThinProgress")
        self.progress_bar.setTextVisible(False)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)

        # What could not be drawn on the frame shown
        self.problems_label = WrappedLabel()
        set_tone(self.problems_label, "warning")
        self.problems_label.hide()
        layout.addWidget(self.problems_label)

        # Images on a server: what the preview shows so far, and all of it
        remote_row = QHBoxLayout()
        self.remote_note = QLabel()
        self.remote_note.setObjectName("SecondaryText")
        self.remote_note.setWordWrap(True)
        remote_row.addWidget(self.remote_note, 1)
        self.render_all_button = QPushButton("Render all frames")
        self.render_all_button.setToolTip(
            "Fetch every frame's images from the server, so all frames can be\n"
            "previewed and played (they stay cached for the video)"
        )
        remote_row.addWidget(self.render_all_button)
        self.stop_fetch_button = QPushButton("Stop")
        self.stop_fetch_button.setToolTip(
            "Stop fetching: frames fetched so far stay cached for next time"
        )
        self.stop_fetch_button.hide()
        remote_row.addWidget(self.stop_fetch_button)
        layout.addLayout(remote_row)
        self.show_remote(False)

        controls = QHBoxLayout()
        self.play_button.setCheckable(True)
        self.play_button.setAutoRaise(True)
        self.play_button.setCursor(Qt.PointingHandCursor)
        self.play_button.setIconSize(QSize(15, 15))
        self.play_button.setAccessibleName("Play")
        self.play_button.toggled.connect(self._update_icons)
        self.set_playable("There are no frames to play")
        controls.addWidget(self.play_button)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 0)
        self.slider.setEnabled(False)  # until the frames are known
        self.slider.setToolTip("Frame to preview (arrow keys step one frame)")
        self.slider.setAccessibleName("Frame")
        controls.addWidget(self.slider, 1)
        self.frame_label = QLabel()
        self.frame_label.setObjectName("DetailMono")
        self.frame_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.frame_label.setMinimumWidth(110)
        controls.addWidget(self.frame_label)
        layout.addLayout(controls)

        self.show_message("Choose the images on the Input tab to see the video's frames here")

    def minimumSizeHint(self):
        """With room for a frame 240 px high. What is said under it takes its lines
        from that, so that the window does not grow for it."""
        smallest, said = super().minimumSizeHint(), self.problems_label
        line = said.minimumSizeHint().height() + SPACE_S if said.isVisibleTo(self) else 0
        return QSize(smallest.width(), smallest.height() - line + SHARED)

    def show_working(self, text, done=0, total=0):
        """Something is under way for the preview: ``text``, a spinner, and a
        bar if ``done`` of ``total`` is known."""
        self.status_label.start(text)
        if total > 0:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(min(done, total))
        self.progress_bar.setVisible(total > 0)

    def show_idle(self, text=None):
        """Nothing is under way any more; ``text`` replaces what was said."""
        self.status_label.stop(self.status_label.text() if text is None else text)
        self.progress_bar.hide()

    def show_remote(self, on, all_fetched=False, fetched=0, total=0):
        """The note (and Render All button) for images on a server."""
        self.remote_note.setVisible(on and not all_fetched)
        self.render_all_button.setVisible(on and not all_fetched)
        if all_fetched or not on:
            self.stop_fetch_button.hide()
        self.remote_note.setText(
            f"Preview of {fetched:,} of {total:,} frames (the first, middle and last, "
            "and those you go to); the range and line plot use these until all "
            "are rendered. The video uses all frames."
        )

    def set_playable(self, reason=""):
        """Offer Play, or say in its tooltip why not."""
        if reason:
            self.play_button.setChecked(False)
        self.play_button.setEnabled(not reason)
        self.play_button.setToolTip(
            reason
            or ("Pause" if self.play_button.isChecked() else "Play the preview at the video's frame rate")
        )

    def set_zoomable(self, shown, on_sky=False):
        """Enable the zoom buttons for a frame that is ``shown``, the 1° × 1°
        one if its image is ``on_sky``; else their tooltips say why not."""
        for name, button in self.zoom_buttons.items():
            reason = "" if shown else "There is no frame to zoom yet"
            if shown and name == "degree" and not on_sky:
                reason = "1° × 1° needs images with sky coordinates"
            button.setEnabled(not reason)
            button.setToolTip(reason or self._zoom_tips[name])

    def ask_for_drag(self, text):
        """Say, in the header, what the next drag on the frame is for ("" for
        a region, as always)."""
        self.drag_hint.setText(text)
        self.drag_hint.setVisible(bool(text))
        self.title.setVisible(not text)
        self._tell_drag()

    def _tell_drag(self):
        frame = self.image_label.frame_size is not None
        self.image_label.setToolTip(
            (self.drag_hint.text() or "Drag a box to show only that part of the image") if frame else ""
        )

    def show_frame(self, frame):
        self.image_label.show_frame(frame)
        self._tell_drag()

    def show_message(self, text):
        self.image_label.show_text(text)
        self._tell_drag()

    def show_problems(self, problems):
        """List what could not be drawn (or hide the list if nothing)."""
        self.problems_label.setText("\n".join(message for message in problems))
        self.problems_label.setVisible(bool(problems))

    def _update_icons(self, *_):
        """Icons for the current (light or dark) theme."""
        for name, button in self.zoom_buttons.items():
            button.setIcon(launcher_icon(self._zoom_icons[name]))
        self.play_button.setIcon(
            icon("pause" if self.play_button.isChecked() else "play", theme_manager.palette)
        )

    def release(self):
        """Stop following theme changes (the window is closing)."""
        theme_manager.unregister_callback(self._update_icons)
