"""
The file of the video: where it goes and what it is called, how fast it runs, its
format and quality, and about how large it is going to be.
"""

import multiprocessing
import os
import re

from PyQt5.QtCore import QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...ui.batch import PROCESSES
from ...ui.recent_files import in_own_cache
from ...ui.saving import NOT_IN_NAMES, SHORTER, save_folder, told_path
from ...ui.styles import SPACE_XS
from ...ui.widgets import ElidedLabel, as_typed, link_button
from ...utils.saved_settings import saved
from ..creator import QUALITY_CRF
from ..output import EXTENSIONS, H264_EXTENSIONS, with_extension, with_format
from .helpers import OUTPUT_FORMATS, _format_duration, beside, counted, enable_with_reason, offer
from .progress import Job

VIDEO_FOLDER = "video/folder"  # (setting) of the last video
NAME_OF_1_4 = "output_video"  # as it proposed
# What a difference adds to the name of its video
MINUS = {"running": "minus the image before", "base": "minus the base", "ratio": "divided by the base"}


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


def _size_in_words(size):
    """About how large a file of ``size`` bytes is."""
    if size < 1e5:
        return "less than 0.1 MB"
    return f"about {size / 1e6:.1f} MB" if size < 1e9 else f"about {size / 1e9:.1f} GB"


def of_times(times):
    """From when to when ``times`` go, as a file is named: "2023-03-10 13.25-13.29",
    with the seconds where it is all in one minute; "" if they are not known."""
    known = [when for when in times if hasattr(when, "hour")]
    if not known:
        return ""
    first, last = min(known), max(known)
    if first == last:
        return f"{first:%Y-%m-%d %H.%M.%S}"
    if first.date() != last.date():
        return f"{first:%Y-%m-%d %H.%M} to {last:%Y-%m-%d %H.%M}"
    clock = "%H.%M.%S" if f"{first:%H%M}" == f"{last:%H%M}" else "%H.%M"
    return f"{first:%Y-%m-%d} {first.strftime(clock)}-{last.strftime(clock)}"


class SaveAs(QWidget):
    """Where a file goes: its name, to be typed, and over it what it is (its
    ending) and in which folder, with what changes them (``browse()``). ``text()``
    is the whole path, as of a field that has it; one that is typed or pasted as
    the name counts as a whole, and so does an ending."""

    textChanged = pyqtSignal(str)

    def __init__(self, browse):
        super().__init__()
        self._folder = self._name = self._ending = self._said = self._tip = ""
        self.name_edit = QLineEdit()
        self.name_edit.setAccessibleName("Name of the video")
        self.name_edit.textChanged.connect(self._tell)
        self.name_edit.editingFinished.connect(self.take_apart)
        self.kind_label = QLabel()
        self.kind_label.setObjectName("Caption")
        self.folder_label = ElidedLabel(role="Caption", mode="path")
        self.change_button = link_button("Change…", browse, flush=True)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(SPACE_XS)
        self._where = QHBoxLayout()
        self._where.setSpacing(SPACE_XS)
        self._where.addWidget(self.kind_label)
        self._where.addWidget(self.folder_label, 1)
        self._where.addWidget(self.change_button)
        column.addLayout(self._where)
        column.addWidget(self.name_edit)
        self.setFocusProxy(self.name_edit)

    def take_name(self, label):
        """``label`` ("Save as") begins the line over the name: "Save as MP4 in ~/videos"."""
        self._where.insertWidget(0, label)

    def text(self):
        name = self.name_edit.text().strip()
        if not name:
            return ""
        path = name if name.startswith("~") or os.path.isabs(name) else os.path.join(self._folder, name)
        return path if path.endswith(os.sep) or not self._ending else with_extension(path, self._ending)

    def setText(self, path):
        """``path`` is where it goes."""
        folder, name = os.path.split(path)
        stem, ending = os.path.splitext(name)
        if ending.lower() in EXTENSIONS:
            name, self._ending = stem, ending
        self._folder, self._name = folder or self._folder, name
        self.name_edit.blockSignals(True)
        self.name_edit.setText(name)
        self.name_edit.setCursorPosition(0)
        self.name_edit.blockSignals(False)
        kind = "PNG frames" if self._ending.lower() == ".png" else self._ending[1:].upper().replace("WEBM", "WebM")
        self.kind_label.setText(f"{kind} in" if self._folder else kind)
        where = told_path(self._folder)
        self.folder_label.setFullText("your home folder" if where == "~" else where)
        self._tell()

    def _tell(self, *_):
        said, self._said = self._said, self.text()
        self.folder_label.setToolTip(as_typed(self._said))
        self.name_edit.setToolTip("\n".join(filter(None, [os.path.basename(self._said), self._tip])))
        if self._said != said:
            self.textChanged.emit(self._said)

    def take_apart(self):
        """A path was typed as the name, or an ending with it: each goes to its place.
        (A folder alone is where the video goes, as it is called already.)"""
        name = self.name_edit.text().strip()
        path = os.path.expanduser(name)
        if os.path.isabs(path) and os.path.isdir(path):
            self.setText(os.path.join(path, self._name + self._ending))
        elif os.sep in name or os.path.splitext(name)[1].lower() in EXTENSIONS:
            self.setText(os.path.expanduser(self.text()))

    def setToolTip(self, tip):
        """What there is to say of the name, after all of it: it can be too long for its field."""
        self._tip = tip
        self._tell()


class FileMixin:
    """The video's file. Mixed into VideoCreationDialog."""

    def _make_speed_row(self):
        self.fps_spinbox = QSpinBox()
        self.fps_spinbox.setRange(1, 60)
        self.fps_spinbox.setKeyboardTracking(False)
        self.fps_spinbox.setAccessibleName("Images a second")
        self.fps_spinbox.valueChanged.connect(
            lambda number: self.fps_spinbox.setSuffix(f" image{'' if number == 1 else 's'} a second")
        )
        self.fps_spinbox.setValue(10)
        self.add_row("Speed", self.fps_spinbox)

    def _make_save_row(self):
        self.output_file_edit = SaveAs(self.browse_output_file)
        self.output_file_edit.setToolTip(
            "The name of the video. It follows what is chosen until you type one. With\n"
            "an ending such as .gif you also choose the format"
        )
        self.output_file_edit.change_button.setToolTip("Choose the folder, the name and the format of the video")
        self.output_file_edit.textChanged.connect(self._sync_format_to_path)
        self._suggested_output = ""  # without its ending
        self.output_file_edit.take_name(self.add_row("Save as", self.output_file_edit, wide=True))

    def _make_file_block(self):
        block = self._file_block = self.add_block("File", "file")
        self.format_combo = QComboBox()
        offer(self.format_combo, OUTPUT_FORMATS)
        self.format_combo.setToolTip(
            "MP4 plays almost everywhere; WebM is smaller for the same quality;\n"
            "PNG frames saves each frame as name_0001.png, name_0002.png, …"
        )
        self.format_combo.currentIndexChanged.connect(self._on_format_changed)
        block.add_row("Format", self.format_combo)

        self.quality_combo = QComboBox()
        self.quality_combo.addItems(list(QUALITY_CRF))
        self.quality_combo.setCurrentText("High")
        self._quality_words = block.add_row("Quality", self.quality_combo)
        block.add_row("Width", self.width_spinbox)
        block.add_row("Height", self.height_spinbox)

        self._estimate = None  # (settings, frame, bytes of that frame alone)
        self._estimate_job = None
        self._estimate_timer = QTimer(self)
        self._estimate_timer.setSingleShot(True)
        self._estimate_timer.setInterval(400)
        self._estimate_timer.timeout.connect(self._start_estimate)

        max_cores = multiprocessing.cpu_count()
        self.multiprocessing_check = QCheckBox("Several")
        self.multiprocessing_check.setChecked(True)
        self.multiprocessing_check.setToolTip(
            "Draw several frames at a time, one on each of so many cores of the\n"
            "processor: faster, and more memory (about 200 MB for each)"
        )
        self.cores_spinbox = QSpinBox()
        self.cores_spinbox.setRange(1, max_cores)
        chosen = saved(PROCESSES, 0)  # (in the preferences; 0: as many as fit)
        self.cores_spinbox.setValue(chosen if chosen > 0 else max(1, max_cores - 1))
        self.cores_spinbox.setSuffix(" frames")
        self.cores_spinbox.setAccessibleName("Frames at a time")
        block.add_row("At a time", beside(self.multiprocessing_check, (self.cores_spinbox, 1)))

        def follow_cores(on):
            enable_with_reason(
                self.cores_spinbox,
                on,
                f"How many frames are drawn at a time (this computer has {max_cores} cores)",
                "Frames are drawn one at a time",
            )

        self.multiprocessing_check.toggled.connect(follow_cores)
        follow_cores(True)
        self.fps_spinbox.valueChanged.connect(self._file_chosen)
        self.output_file_edit.textChanged.connect(self._file_chosen)
        for combo in (self.quality_combo, self.format_combo):
            combo.currentIndexChanged.connect(self._follow_format)
            combo.currentIndexChanged.connect(self._file_chosen)
        self._follow_format()

    def _follow_format(self, *_):
        """What the format chosen makes of the speed and the quality."""
        ext, quality = self.format_combo.currentData(), self.quality_combo.currentText().lower()
        has_quality = ext not in (".gif", ".png")
        enable_with_reason(
            self.quality_combo,
            has_quality,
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
        name = "PNG frames" if ext == ".png" else ext[1:].upper().replace("WEBM", "WebM")
        said = f"{name}, {quality}" + ("" if quality == "lossless" else " quality") if has_quality else name
        self._file_block.set_aside(said)

    # ---------- Its name ----------

    def _name_is_suggested(self):
        """Whether the video is called as proposed: nobody typed another name."""
        path = self.output_file_edit.text()
        return not path or os.path.splitext(path)[0] == self._suggested_output

    def _suggest_output(self):
        """Until somebody types a name, the video's says what it is: of which
        images, when they were taken, what of them is shown. It goes in the
        folder of the last video, or where was saved last, or in that of the images;
        or in the home folder: for images on a server, for those of the application's
        cache, which clearing the cache deletes, and where nothing can be written."""
        if not self._name_is_suggested():
            return
        folder = self.input_directory_edit.text().strip()
        if self.image_single_radio.isChecked():
            folder = os.path.dirname(self.single_image_edit.text().strip())
        if self.remote is not None or in_own_cache(folder) or not os.access(folder, os.W_OK):
            folder = os.path.expanduser("~")
        last = saved(VIDEO_FOLDER, "")
        folder = save_folder(folder, last if last and os.access(last, os.W_OK) else None)
        self._suggested_output = os.path.join(folder, self._telling_name())
        self.output_file_edit.setText(self._suggested_output + self.format_combo.currentData())

    def _telling_name(self):
        """"FREQ_110.74MHz 2023-03-10 13.25-13.29": what the video is, for its file."""
        plan = self._plan
        if plan is None:
            return "Video"
        if self._shows_composite():  # (of more than the images it is made around: their folder is one of several)
            parts = [self.viewer_composite["name"]]
        else:
            if self.image_single_radio.isChecked():
                of = os.path.splitext(os.path.basename(self.single_image_edit.text().strip()))[0]
            else:
                of = os.path.basename(self.input_directory_edit.text().strip().rstrip("/"))
            number, _, unit = plan.source.partition(" ")
            says_it = unit == "MHz" and number in of  # (the folder has the frequency in its name)
            stokes = self.stokes_combo.currentText()
            parts = [of, "" if says_it else plan.source, "" if stokes == "I" else f"Stokes {stokes}"]
        parts += [of_times(plan.updates.get("frame_times") or plan.span), MINUS.get(self._difference(), "")]
        name = " ".join(filter(None, parts))
        for long, short in (*SHORTER, (" · ", " ")):
            name = re.sub(long, short, name)
        name = NOT_IN_NAMES.sub(lambda found: " " if found[0].isspace() else "_", name)
        return name.strip(" .")[:120] or "Video"

    def browse_output_file(self, *_):
        """Choose the folder, the name and the format."""
        filters = {ext: f"{text} (*{ext})" for text, ext in OUTPUT_FORMATS}
        # (Save video asks before it replaces a file)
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
        """Give the video's file the ending of the chosen format."""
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
            self._file_chosen()

    # ---------- What it is going to be ----------

    def _file_chosen(self, *_):
        """Another video would be saved now than the one that may just have been:
        the foot says what."""
        self._said_done = False
        self._update_estimate()

    def _will_be(self):
        """What is going to be made, in words: how many images, how long, how
        large; "" while there is no frame that says so."""
        images, frame = len(self._preview_files), self._last_preview_frame
        if not images or frame is None:
            return ""
        ext, fps = self.format_combo.currentData(), self.fps_spinbox.value()
        height, width = frame.shape[:2]
        said = [counted(images, "image")]
        if ext != ".png":
            fps = min(fps, 50) if ext == ".gif" else fps  # (see creator's GIF writer)
            said.append(_format_duration(images / fps))
        said.append(f"{width} × {height} px")
        if self._estimate is not None and self._estimate[0] == self._estimate_settings() and self._estimate[2]:
            said.append(_size_in_words(self._estimate_size(self._estimate[2], images)))
        return " · ".join(said)

    def _update_estimate(self, *_):
        """The foot says what is going to be made. How large the file is comes from
        encoding the frame in the preview, which is done in the background once the
        settings and the frame stay put (so not while playing)."""
        self._say_will()
        frame = self._last_preview_frame
        if not self._preview_files or frame is None or self._preview_geometry is None:  # (one without its image says nothing)
            self._estimate_timer.stop()
            return
        fresh = self._estimate is not None and self._estimate[:2] == (self._estimate_settings(), id(frame))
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
