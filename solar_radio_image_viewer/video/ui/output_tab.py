"""
Output tab: file, format, quality and the size estimate.
"""

import multiprocessing
import os

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QLabel,
    QPushButton,
    QSpinBox,
)

from ...ui.recent_files import in_own_cache
from ...ui.widgets import PathEdit
from ..creator import QUALITY_CRF
from ..output import H264_EXTENSIONS, with_extension, with_format
from .helpers import (
    OUTPUT_FORMATS,
    _format_duration,
    controls_row,
    enable_with_reason,
    form_group,
    hint,
    tab_page,
)
from .progress import Job


def encoded_size(frame, ext, options):
    """Bytes of ``frame`` encoded alone in format ``ext`` (or None). Runs a
    video encoder, so it takes up to a second: not for the GUI thread."""
    import tempfile

    from ..creator import ensure_even_dimensions, video_writer

    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "estimate" + ext)
            with video_writer(path, options) as writer:
                writer.append_data(ensure_even_dimensions(frame))
            return sum(os.path.getsize(os.path.join(tmp, p)) for p in os.listdir(tmp))
    except Exception:
        return None


class OutputTabMixin:
    """Output tab: file, format, quality and the size estimate. Mixed into VideoCreationDialog."""

    def _create_output_tab(self):
        """Output tab: file name, fps, quality, multiprocessing. Returns the tab's scroll area."""
        scroll, layout = tab_page()

        _, form = form_group("Output file", layout)
        self.output_file_edit = PathEdit()
        self.output_file_edit.setToolTip(
            "The video's file. Its extension goes with the format: changing one changes the other"
        )
        browse = QPushButton("Browse…")
        browse.setToolTip("Choose the folder, the name and the format of the video")
        browse.clicked.connect(self.browse_output_file)
        form.addRow(hint("File"), controls_row((self.output_file_edit, 1), browse))

        self.format_combo = QComboBox()
        for text, ext in OUTPUT_FORMATS:
            self.format_combo.addItem(text, ext)
        self.format_combo.setToolTip(
            "MP4 plays almost everywhere; WebM is smaller for the same quality;\n"
            "PNG frames saves each frame as name_0001.png, name_0002.png, …"
        )
        self.format_combo.currentIndexChanged.connect(self._on_format_changed)
        self.output_file_edit.textChanged.connect(self._sync_format_to_path)
        self._suggested_output = ""  # without its extension
        form.addRow(hint("Format"), self.format_combo)

        _, form = form_group("Video settings", layout)
        self.fps_spinbox = QSpinBox()
        self.fps_spinbox.setRange(1, 60)
        self.fps_spinbox.setValue(10)
        self.fps_spinbox.setKeyboardTracking(False)
        form.addRow(hint("Frames per second"), self.fps_spinbox)

        self.quality_combo = QComboBox()
        self.quality_combo.addItems(list(QUALITY_CRF))
        self.quality_combo.setCurrentText("High")
        form.addRow(hint("Quality"), self.quality_combo)

        self.estimate_label = QLabel()
        self.estimate_label.setObjectName("SecondaryText")
        self.estimate_label.setWordWrap(True)
        self.estimate_label.setToolTip(
            "The size is worked out from the frame in the preview, so it is rough"
        )
        form.addRow(hint("Result"), self.estimate_label)
        self._estimate = None  # (settings, frame, bytes of that frame alone)
        self._estimate_job = None
        self._estimate_timer = QTimer(self)
        self._estimate_timer.setSingleShot(True)
        self._estimate_timer.setInterval(400)
        self._estimate_timer.timeout.connect(self._start_estimate)
        self.fps_spinbox.valueChanged.connect(self._update_estimate)
        self.quality_combo.currentIndexChanged.connect(self._update_estimate)
        self.format_combo.currentIndexChanged.connect(self._update_estimate)

        _, form = form_group("Performance", layout)
        self.multiprocessing_check = QCheckBox("Draw several frames at a time")
        self.multiprocessing_check.setChecked(True)
        self.multiprocessing_check.setToolTip(
            "One on each of the CPU cores below: faster, and more memory\n"
            "(about 200 MB for each core)"
        )
        form.addRow(hint(""), self.multiprocessing_check)

        max_cores = multiprocessing.cpu_count()
        self.cores_spinbox = QSpinBox()
        self.cores_spinbox.setRange(1, max_cores)
        self.cores_spinbox.setValue(max(1, max_cores - 1))
        form.addRow(hint("CPU cores"), self.cores_spinbox)

        def follow_cores(on):
            enable_with_reason(
                self.cores_spinbox,
                on,
                f"How many frames are drawn at a time (this computer has {max_cores} cores)",
                "Frames are drawn one at a time",
            )

        self.multiprocessing_check.toggled.connect(follow_cores)
        follow_cores(True)
        self.format_combo.currentIndexChanged.connect(self._follow_format)
        self._follow_format()
        layout.addStretch()
        return scroll

    def _follow_format(self, *_):
        """What the format chosen makes of the video settings."""
        ext = self.format_combo.currentData()
        enable_with_reason(
            self.quality_combo,
            ext not in (".gif", ".png"),
            "Low: smallest files, visible blocks on fine structure\n"
            "Medium: good for sharing\n"
            "High: hard to tell from the frames themselves\n"
            "Lossless: exact pixels, large files (MP4 lossless may not play everywhere)",
            "PNG frames keep every pixel as it is" if ext == ".png" else "A GIF has 256 colours and no quality to choose",
        )
        tip = "How fast the video goes, in the preview's Play too"
        if ext == ".gif":
            tip += "\n(a GIF counts in hundredths of a second: most players show 50 at most)"
        elif ext == ".png":
            tip = "For the preview's Play and the length below: PNG frames have no speed of their own"
        self.fps_spinbox.setToolTip(tip)

    def _suggest_output(self, folder):
        """Until a file is chosen, the video goes in ``folder``, that of its
        images, or in the home folder: for a server's images, for those of
        the application's cache, which clearing the cache deletes, and where
        nothing can be written."""
        edit = self.output_file_edit
        if edit.text() and os.path.splitext(edit.text())[0] != self._suggested_output:
            return
        if self.remote is None and not os.path.isdir(folder):
            return  # (half typed)
        if self.remote is not None or in_own_cache(folder) or not os.access(folder, os.W_OK):
            folder = os.path.expanduser("~")
        self._suggested_output = os.path.join(folder, "output_video")
        edit.setText(self._suggested_output + self.format_combo.currentData())

    def browse_output_file(self):
        """Browse for output file"""
        filters = {ext: f"{text} (*{ext})" for text, ext in OUTPUT_FORMATS}
        # (Create video asks before it replaces a file)
        filepath, chosen = QFileDialog.getSaveFileName(
            self,
            "Save video as",
            os.path.expanduser(self.output_file_edit.text().strip() or "~"),
            ";;".join([*filters.values(), "All files (*)"]),
            filters[self.format_combo.currentData()],
            QFileDialog.DontConfirmOverwrite,
        )
        if filepath:
            ext = next((e for e, f in filters.items() if f == chosen), self.format_combo.currentData())
            self.output_file_edit.setText(with_extension(filepath, ext))

    def _on_format_changed(self, _index):
        """Give the output file the chosen format's extension."""
        path = self.output_file_edit.text().strip()
        if path and not path.endswith(os.sep):
            self.output_file_edit.setText(with_format(path, self.format_combo.currentData()))

    def _sync_format_to_path(self, path):
        ext = os.path.splitext(path)[1].lower()
        # (.mov and .mkv are written like MP4)
        index = self.format_combo.findData(ext)
        if index < 0 and ext in H264_EXTENSIONS:
            index = self.format_combo.findData(".mp4")
        if index >= 0 and index != self.format_combo.currentIndex():
            self.format_combo.blockSignals(True)
            self.format_combo.setCurrentIndex(index)
            self.format_combo.blockSignals(False)
            self._follow_format()
            self._update_estimate()

    def _update_estimate(self, *_):
        """Duration, frame count and size, and a rough file size from
        encoding the frame in the preview, which is done in the background
        once the settings and frame stay put (so not while playing)."""
        frames = len(self._preview_files)
        frame = getattr(self, "_last_preview_frame", None)
        if not frames or frame is None:
            self._estimate_timer.stop()
            self.estimate_label.setText("")
            return
        ext, fps = self.format_combo.currentData(), self.fps_spinbox.value()
        height, width = frame.shape[:2]
        text = f"{frames:,} frame{'s' if frames > 1 else ''}"
        if ext != ".png":
            fps = min(fps, 50) if ext == ".gif" else fps  # (see creator's GIF writer)
            text += f", {_format_duration(frames / fps)} at {fps} fps"
        text += f", {width:,} × {height:,} px"
        settings = self._estimate_settings()
        if self._estimate is not None and self._estimate[0] == settings and self._estimate[2]:
            size = self._estimate_size(self._estimate[2], frames)
            text += (
                f"; roughly {size / 1e6:.1f} MB"
                if size < 1e9
                else f"; roughly {size / 1e9:.1f} GB"
            )
        self.estimate_label.setText(text)
        fresh = self._estimate is not None and self._estimate[:2] == (settings, id(frame))
        if not fresh and not self._play_timer.isActive():
            self._estimate_timer.start()

    def _estimate_settings(self):
        frame = self._last_preview_frame
        return (
            self.format_combo.currentData(),
            self.fps_spinbox.value(),
            self.quality_combo.currentText(),
            frame.shape,
        )

    def _start_estimate(self):
        if self._estimate_job is not None:
            return  # when it ends, _update_estimate comes back here
        frame = self._last_preview_frame
        settings = self._estimate_settings()
        ext, fps, quality, _ = settings
        options = {"fps": fps, "quality": quality}
        job = Job(lambda _progress: encoded_size(frame, ext, options))
        job.done.connect(lambda size: self._on_estimated(settings, id(frame), size))
        job.failed.connect(lambda _: self._on_estimated(settings, id(frame), None))
        job.finished.connect(self._on_estimate_ended)
        self._estimate_job = job
        job.start()

    def _on_estimated(self, settings, frame_id, size):
        self._estimate = (settings, frame_id, size)

    def _on_estimate_ended(self):
        self._estimate_job = None
        if not self._closed:
            self._update_estimate()

    def _estimate_size(self, one, frames):
        """Rough output size in bytes, from a frame encoded alone (or as PNG)
        taking ``one``, times the frames; later video frames take about half
        as much, as solar images change little from frame to frame."""
        if self.format_combo.currentData() in (".png", ".gif"):
            return one * frames
        return one * (1 + 0.5 * (frames - 1))
