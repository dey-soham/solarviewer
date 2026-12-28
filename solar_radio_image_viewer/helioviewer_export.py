"""
Saving from Images of the Sun (Helioviewer): the current frame, the animation as
MP4 or GIF, the frames as PNG files, the science-data script and the
Helioviewer link. Every file written gets a JSON sidecar that says exactly
which archive images it holds and how they were asked for.

Everything shown, named or written uses a frame's **observed** time, the
archive's own, never the grid time asked for. A difference is the one the
window shows, also where the frame it subtracts is not among those exported.
Outcomes go through the window's ``say()`` line with a "Show in folder" link.
"""

import dataclasses
import json
import logging
import os
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PyQt5.QtCore import QSettings, Qt, QRect
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QVBoxLayout,
    QWidget,
)

from . import helioviewer_api as hv
from .helioviewer_data import frame_before
from .helioviewer_timeline import Playback
from .ui.app import SETTINGS
from .ui.busy import busy
from .ui.controls import Switch
from .ui.errors import show_error
from .ui.geometry import fit_to_screen
from .ui.messages import toast
from .ui.saving import ask_save_path, show_in_folder
from .ui.styles import MONO_FAMILY, SPACE_S
from .ui.widgets import button_bar, dialog_layout, kicker, segmented
from .utils.saved_settings import saved
from .utils.whole_files import whole_file
from .version import __version__
from .video.ui.progress import Job, run_with_dialog

logger = logging.getLogger(__name__)

KINDS = ("MP4", "GIF", "PNG frames")
RANGES = ("All", "Band zoom", "Cursor to end")
FPS_CHOICES = Playback.FPS  # the playback's rates, so the dialog's prefilled speed is one of them
DIFF_MODES = ("None", "Running", "Base")
MOST_ID_FAILURES = 2  # consecutive failed id look-ups before the rest are left blank
IMAGE_NOTE = "Helioviewer display values (8-bit, log-scaled), not DN"
COORDINATES_NOTE = (
    "x0, y0: centre of the field in Helioviewer's normalized arcsec (the Sun 959.63 arcsec in radius), "
    "Solar Y positive north; the request URL's y0 is Helioviewer's, positive south"
)
NOT_HELIOVIEWER = "Not from Helioviewer: the OVRO-LWA movie has no archive images behind it"
ON_ITS_WAY = "Another image is being fetched: wait for it, or stop it"
LAZY_KEPT = 2  # frame images an export keeps decoded at once, besides the base of a difference
SHOWN = "PNG image as shown (*.png)"  # Save frame's choices, when the window draws or subtracts anything
PLAIN = "PNG image of the archive's frame alone (*.png)"


class _Stop(Exception):
    """The export was cancelled."""


# ---------------------------------------------------------------- names and stamps


def stamp_text(name, observed, note=""):
    """What is printed on a frame: ``AIA 171 2024-05-14 16:49:57 UTC``, with
    ``note`` after it when the frame has one (an OVRO-LWA movie's name)."""
    text = f"{name} {observed:%Y-%m-%d %H:%M:%S} UTC"
    return f"{text} · {note}" if note else text


def name_time(observed):
    """A time as it goes in a file name: ``20240514_164957``."""
    return f"{observed:%Y%m%d_%H%M%S}"


def file_stem(name, prefix="helioviewer"):
    """``helioviewer_AIA_171`` for ``AIA 171``, ``helioviewer_AIA_171_LASCO_C2``
    for a composite's ``AIA 171 + LASCO C2`` (``prefix`` says where the
    frames came from: ``ovro`` for an OVRO-LWA movie's)."""
    return f"{prefix}_{hv.safe_name(name.replace(' + ', ' ')) or 'frame'}"


def frame_files(stem, frames):
    """A PNG file name for each frame, by its observed time. The repeats of
    an image (a step finer than the archive) are counted, so that each frame
    keeps a file: ``…_160021.png``, ``…_160021_02.png``."""
    times = [name_time(frame.observed) for frame in frames]
    most = max(Counter(times).values(), default=1)
    seen, names = Counter(), []
    for when in times:
        seen[when] += 1
        names.append(f"{stem}_{when}.png" if seen[when] == 1 else f"{stem}_{when}_{seen[when]:0{max(2, len(str(most)))}d}.png")
    return names


def new_folder(parent, name):
    """Make the folder ``name`` in ``parent``, or ``name_2``, ``name_3``… when
    there are files in it: an earlier export is neither replaced nor mixed
    with this one. Its path."""
    path, number = os.path.join(parent, name), 1
    while os.path.exists(path) and not (os.path.isdir(path) and not os.listdir(path)):
        number += 1
        path = os.path.join(parent, f"{name}_{number}")
    os.makedirs(path, exist_ok=True)
    return path


def range_name(frames):
    """``20240514_160021-162933``: the first and last observed times."""
    first, last = frames[0].observed, frames[-1].observed
    return f"{name_time(first)}-{last:%H%M%S}" if first.date() == last.date() else f"{name_time(first)}-{name_time(last)}"


def sidecar_path(path):
    """The JSON beside ``path``: ``movie.mp4.json``, or ``frames.json`` in a folder."""
    path = Path(path)
    return path / "frames.json" if path.is_dir() else path.with_name(path.name + ".json")


def sidecar(kind, path, frames, source, export=None, files=None, subtracted=None, note="", images=None):
    """What a sidecar records: the app, the file, how the export was made
    (``export``), and every frame's provenance (``Frame.provenance``), with
    its file name when each frame is a file of its own, and the time of the
    image ``subtracted`` from it (a frame or None each) in a difference.
    ``images`` says what the pixels are (Helioviewer's screenshots unless
    the host says otherwise)."""
    rows = []
    for i, frame in enumerate(frames):
        row = frame.provenance()
        if files is not None and i < len(files):
            row = {"file": files[i], **row}
        if subtracted is not None:
            row["subtracted"] = subtracted[i].observed.strftime(hv.HEADER_TIME) + "Z" if subtracted[i] is not None else None
        rows.append(row)
    data = {
        "app": f"SolarViewer {__version__}",
        "written": datetime.now(timezone.utc).strftime(hv.HEADER_TIME) + "Z",
        "kind": kind,
        "file": Path(path).name,
        "source": source,
        "images": images or f"Helioviewer.org takeScreenshot · {IMAGE_NOTE}",
        "times": "observed: the archive image's own time (UTC); requested: the grid time asked for",
        "coordinates": COORDINATES_NOTE,
    }
    if export is not None:
        data["export"] = export
    if note:
        data["note"] = note
    data["frames"] = rows
    return data


def write_sidecar(path, data):
    """Write ``data`` as the JSON beside ``path``; the sidecar's path."""
    target = sidecar_path(path)
    with whole_file(str(target)) as unfinished, open(unfinished, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, default=str)
    return target


def fetch_ids(frames, progress=None, cancelled=None):
    """Fill in the archive image id of every frame that lacks one, one
    ``getClosestImage`` per distinct observed time (frames sharing an image
    share the answer). Stops asking after ``MOST_ID_FAILURES`` failures in a
    row, or when ``cancelled()``; returns what the sidecar should note of
    that ("" when every id is known). Runs on the export's thread."""
    missing = {}
    for frame in frames:
        if frame.image_id is None:
            missing.setdefault((frame.source_id, frame.observed), []).append(frame)
    failures = unknown = 0
    for number, ((source_id, observed), group) in enumerate(missing.items(), 1):
        if cancelled is not None and cancelled():
            return "image ids: incomplete, the export was cancelled while looking them up"
        if progress is not None:
            progress(f"Looking up image ids: {number:,} of {len(missing):,}", number, len(missing))
        try:
            found = hv.closest(source_id, observed)
        except Exception as e:
            logger.warning("No image id for %s at %s: %s", source_id, observed, e)
            failures += 1
            unknown += 1
            if failures >= MOST_ID_FAILURES:
                return "image ids: incomplete, Helioviewer did not answer"
            continue
        failures = 0
        if found.id is None:
            unknown += 1
            continue
        for frame in group:
            frame.image_id = found.id
    return f"image ids: incomplete, {unknown:,} of {len(missing):,} could not be found" if unknown else ""


# ---------------------------------------------------------------- images (QImage: these run on a thread)


def _rgb_array(image):
    """``image`` as an array of rows of RGB pixels."""
    import numpy as np

    image = image.convertToFormat(QImage.Format_RGB888)
    width = image.width()
    height = image.height()
    ptr = image.bits()
    ptr.setsize(image.byteCount())
    # Handle scanline stride (bytesPerLine) to avoid skewing
    arr = np.frombuffer(ptr, np.uint8).reshape((height, image.bytesPerLine()))
    # Slice out the padding bytes at the end of each scanline
    return arr[:, : width * 3].reshape((height, width, 3)).copy()


def difference_image(current, reference):
    """Pixel-wise grayscale difference of two QImages, or None if their sizes
    differ."""
    import numpy as np

    if current.size() != reference.size():
        return None
    height, width = current.height(), current.width()
    # Current minus reference, 128 for "no change"
    diff = _rgb_array(current).astype(np.int16) - _rgb_array(reference).astype(np.int16)
    diff = (diff * 2.5 + 128).clip(0, 255)
    gray_arr = np.mean(diff, axis=2).astype(np.uint8)
    result = QImage(gray_arr.data, width, height, width, QImage.Format_Grayscale8)
    return result.copy()  # copy() ensures memory safety


def stamp_font(height):
    """The stamp's font: monospace, sized to the image (6 to 22 pt)."""
    font = QFont(MONO_FAMILY, max(6, min(22, int(height * 0.030))))
    font.setStyleHint(QFont.Monospace)
    font.setBold(True)
    return font


def stamped_image(image, timestamp_text, show_bg=True):
    """Copy of ``image`` with ``timestamp_text`` at its bottom left, in
    monospace sized to the image, on a translucent dark box if ``show_bg``."""
    result = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.TextAntialiasing)
    font = stamp_font(result.height())
    painter.setFont(font)
    font_size = font.pointSize()
    metrics = painter.fontMetrics()
    text_rect = metrics.boundingRect(timestamp_text)
    padding_h = max(4, font_size)
    padding_v = max(2, font_size // 2)
    margin = max(4, font_size // 2)
    bg_rect = QRect(
        margin,
        result.height() - text_rect.height() - padding_v * 2 - margin,
        text_rect.width() + padding_h * 2,
        text_rect.height() + padding_v * 2,
    )
    if show_bg:
        painter.fillRect(bg_rect, QColor(0, 0, 0, 100))
    painter.setPen(QPen(QColor(255, 255, 255)))
    painter.drawText(
        bg_rect.adjusted(padding_h, padding_v, -padding_h, -padding_v),
        Qt.AlignLeft | Qt.AlignVCenter,
        timestamp_text,
    )
    painter.end()
    return result


def painted_image(image, frame, painter_fn):
    """Copy of ``image`` with the window's overlays drawn on it by
    ``painter_fn(painter, frame, width, height)``, the same painter the
    view uses, in the image's own pixels."""
    result = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.Antialiasing)
    try:
        painter_fn(painter, frame, result.width(), result.height())
    finally:
        painter.end()
    return result


class LazyImages:
    """The QImages of an export, one at a time: a frame with a file on disk
    is read from it when asked for (on the export's thread), so the export
    never holds more than a few decoded frames, whatever the plan's size;
    a frame with no file (OVRO-LWA's, or one the disk refused) is given
    decoded. The base of a difference, asked for again and again, is kept.

    ``extra`` frames are not exported, only subtracted from those that are:
    they have the positions after the last one and are not counted."""

    def __init__(self, frames, ready=None, keep=LAZY_KEPT, pinned=None, context=(), extra=()):
        self.frames = list(frames)
        self.extra = list(extra)
        self.context = list(context) or self.frames  # every frame, for a repeat's original
        self.ready = dict(ready or {})  # position → QImage already decoded
        self.keep = max(1, int(keep))
        self.pinned = pinned  # the base's position, kept once read
        self._recent = {}  # index of the frame that has the image → QImage, the last few used

    def __len__(self):
        return len(self.frames)

    def __iter__(self):
        for i in range(len(self.frames)):
            yield self[i]

    def __getitem__(self, i):
        if not 0 <= i < len(self.frames) + len(self.extra):
            raise IndexError(i)
        if i in self.ready:
            return self.ready[i]
        frame = self.frames[i] if i < len(self.frames) else self.extra[i - len(self.frames)]
        original = frame.index if frame.duplicate_of is None else frame.duplicate_of
        image = self._recent.pop(original, None)
        if image is None:
            image = _read_frame_file(frame, self.context)
        if i == self.pinned:
            self.ready[i] = image
            return image
        self._recent[original] = image
        while len(self._recent) > self.keep:
            del self._recent[next(iter(self._recent))]
        return image


def _file_path(frame, frames=()):
    """The PNG on disk of ``frame`` or of the frame it repeats, or None."""
    path = getattr(frame, "path", None)
    if not path and frame.duplicate_of is not None and 0 <= frame.duplicate_of < len(frames):
        path = getattr(frames[frame.duplicate_of], "path", None)
    return path if path and os.path.exists(path) else None


def _read_frame_file(frame, frames=()):
    path = _file_path(frame, frames)
    if not path:
        raise Exception(f"The frame of {frame.observed:%H:%M:%S} UTC is no longer on disk")
    image = QImage(path)
    if image.isNull():
        raise Exception(f"The cached frame {os.path.basename(path)} could not be read")
    return image


def composed_frames(images, frames, stamps, refs=None, overlay=None):
    """Each of ``images`` as the export shows it: the difference from the one
    at its position in ``refs`` (None for no differences at all; None in it
    for an image with nothing to subtract, which comes out neutral grey),
    the overlays of ``overlay`` (a painter, or None), then its stamp of
    ``stamps`` ("" for none). An RGB array each. ``frames`` are the records
    the overlay painter reads."""
    for i, image in enumerate(images):
        if refs is not None:
            if refs[i] is None:
                gray = QImage(image.size(), QImage.Format_RGB32)
                gray.fill(QColor(128, 128, 128))
                image = gray
            else:
                difference = difference_image(image, images[refs[i]])
                if difference is not None:
                    image = difference
        if overlay is not None and i < len(frames):
            image = painted_image(image, frames[i], overlay)
        if i < len(stamps) and stamps[i]:
            # No box on a difference, where it would read as a feature
            image = stamped_image(image, stamps[i], show_bg=refs is None)
        yield _rgb_array(image)


def _partial_path(file_path):
    """Written first, so that a cancelled export leaves any earlier file there."""
    stem, ext = os.path.splitext(str(file_path))
    return f"{stem}.part{ext}"


def write_gif(images, stamps, refs, file_path, duration_ms, progress, cancelled, frames=(), overlay=None):
    """Write the frames as an animated GIF with the given speed. Raises _Stop
    if ``cancelled()``."""
    try:
        from PIL import Image
    except ImportError:
        raise Exception("Pillow is needed to write a GIF. Install it with: pip install Pillow")

    total = len(images)
    rows = composed_frames(images, frames, stamps, refs, overlay)

    # Pillow takes the frames as they come, and quantizes each as it does
    # (the longest part), so these counts are how far it really is
    def later_frames():
        for number, frame in enumerate(rows, 2):
            if cancelled():
                raise _Stop()
            progress(f"Encoding frame {number:,} of {total:,}", number, total)
            yield Image.fromarray(frame)
        progress("Writing the GIF file…")

    partial = _partial_path(file_path)
    try:
        Image.fromarray(next(rows)).save(
            partial,
            format="GIF",
            save_all=True,
            append_images=later_frames(),
            duration=duration_ms,
            loop=0,
        )
        if cancelled():
            raise _Stop()
        os.replace(partial, file_path)
    finally:
        if os.path.exists(partial):
            os.remove(partial)


def write_mp4(images, stamps, refs, file_path, fps, progress, cancelled, frames=(), overlay=None):
    """Write the frames as an H.264 MP4 video (with imageio's ffmpeg writer,
    as Create Video does). Raises _Stop if ``cancelled()``."""
    import imageio

    total = len(images)
    progress("Starting the encoder…")
    partial = _partial_path(file_path)
    out = imageio.get_writer(
        partial,
        format="FFMPEG",
        fps=fps,
        codec="libx264",
        quality=None,
        pixelformat="yuv420p",
        macro_block_size=1,
        output_params=["-crf", "18"],
    )
    try:
        try:
            for number, arr in enumerate(composed_frames(images, frames, stamps, refs, overlay), 1):
                if cancelled():
                    raise _Stop()
                progress(f"Encoding frame {number:,} of {total:,}", number, total)
                height, width = arr.shape[:2]
                # H.264 (yuv420p) needs even sizes
                out.append_data(arr[: height - height % 2, : width - width % 2])
            progress("Finishing the video file…")
        finally:
            out.close()
        if cancelled():
            raise _Stop()
        os.replace(partial, file_path)
    finally:
        if os.path.exists(partial):
            os.remove(partial)


def write_frames(images, stamps, refs, folder, names, progress, cancelled, frames=(), overlay=None):
    """Write the frames as PNG files ``names`` in ``folder``, composed as
    the animation would be. Cancelled, the files so far stay. Returns the
    names written."""
    from PIL import Image

    written = []
    total = len(images)
    for number, (arr, name) in enumerate(zip(composed_frames(images, frames, stamps, refs, overlay), names), 1):
        with whole_file(os.path.join(folder, name)) as unfinished:
            Image.fromarray(arr).save(unfinished, format="PNG")
        written.append(name)
        progress(f"Saving frames: {number:,} of {total:,}", number, total)
        if cancelled():  # (after the frame: a composed frame is kept, not thrown away)
            break
    return written


# ---------------------------------------------------------------- the dialog


@dataclasses.dataclass
class ExportSettings:
    """What the export dialog was told."""

    kind: str = "MP4"  # MP4, GIF, PNG frames
    fps: int = 4
    stamp: bool = True
    overlays: bool = False
    difference: bool = False
    which: str = "All"  # All, Band zoom, Cursor to end

    def as_dict(self):
        return dataclasses.asdict(self)


def _settings():
    return QSettings(*SETTINGS)


def remembered_settings(fps=None):
    """The last export's choices, ``fps`` (the playback's) over the saved one."""
    store = _settings()
    kind = store.value("helioviewer/export/kind", "MP4")
    which = store.value("helioviewer/export/range", "All")
    saved_fps = saved("helioviewer/export/fps", 4, store)
    return ExportSettings(
        kind=kind if kind in KINDS else "MP4",
        fps=int(fps) if fps else (saved_fps if saved_fps in FPS_CHOICES else 4),
        stamp=store.value("helioviewer/export/stamp", True, type=bool),
        overlays=store.value("helioviewer/export/overlays", False, type=bool),
        difference=store.value("helioviewer/export/difference", False, type=bool),
        which=which if which in RANGES else "All",
    )


def remember_settings(settings):
    store = _settings()
    store.setValue("helioviewer/export/kind", settings.kind)
    store.setValue("helioviewer/export/fps", settings.fps)
    store.setValue("helioviewer/export/stamp", settings.stamp)
    store.setValue("helioviewer/export/overlays", settings.overlays)
    store.setValue("helioviewer/export/difference", settings.difference)
    store.setValue("helioviewer/export/range", settings.which)


def _switch(text, on, enabled=True, tip=""):
    box = Switch(text)
    box.setChecked(bool(on) and enabled)
    box.setEnabled(enabled)
    if tip:
        box.setToolTip(tip)
    return box


class ExportDialog(QDialog):
    """One dialog for every export: the format, the speed, what is drawn
    on the frames, and which frames. ``candidates`` maps each of ``RANGES``
    to the frames it would export (a range with none is left out);
    ``diff_mode`` is the window's difference mode ("None" for none, then
    ``no_difference`` says why) and ``has_overlays`` whether it can draw its
    overlays on a frame."""

    def __init__(self, parent, candidates, settings, diff_mode="None", has_overlays=False, zoomed=False, no_difference="No difference is on in the window"):
        super().__init__(parent)
        self.setWindowTitle("Export")
        self.setWindowModality(Qt.WindowModal)
        self.candidates = candidates
        self.ranges = [name for name in RANGES if candidates.get(name) and (name != "Band zoom" or zoomed)]
        if not self.ranges:
            self.ranges = ["All"]
        layout = dialog_layout(self)

        layout.addWidget(kicker("Format"))
        self.kind = segmented(list(KINDS))
        self.kind.setToolTip("MP4 for talks and the web, GIF where a video cannot go (256 colours), PNG frames for a folder of images")
        self.kind.choose(KINDS.index(settings.kind) if settings.kind in KINDS else 0)
        layout.addWidget(self.kind)

        speed = QHBoxLayout()
        speed.setSpacing(SPACE_S)
        self.speed_label = QLabel("Speed")
        speed.addWidget(self.speed_label)
        self.fps = segmented([f"{n} fps" for n in FPS_CHOICES])
        self.fps.choose(FPS_CHOICES.index(settings.fps) if settings.fps in FPS_CHOICES else 2)
        speed.addWidget(self.fps)
        speed.addStretch()
        layout.addLayout(speed)

        layout.addWidget(kicker("On the frames"))
        switches = QWidget()
        column = QVBoxLayout(switches)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(SPACE_S)
        self.stamp = _switch("Time stamp", settings.stamp, tip="The instrument and the observed time, UTC, in monospace at the bottom left")
        self.overlays = _switch(
            "Overlays as shown", settings.overlays, has_overlays,
            "The limb, axes, events and radio field as the window draws them" if has_overlays else "The window has no overlays on",
        )
        diff_on = diff_mode in DIFF_MODES and diff_mode != "None"
        self.difference = _switch(
            f"Apply difference ({diff_mode})" if diff_on else "Apply difference", settings.difference, diff_on,
            "Each frame minus the one the window subtracts from it" if diff_on else no_difference,
        )
        for box in (self.stamp, self.overlays, self.difference):
            column.addWidget(box)
        layout.addWidget(switches)

        layout.addWidget(kicker("Frames"))
        self.which = segmented(self.ranges)
        self.which.setToolTip("The frames that are in; Band zoom takes those of the part of the time band shown")
        self.which.choose(self.ranges.index(settings.which) if settings.which in self.ranges else 0)
        layout.addWidget(self.which)
        self.count = QLabel()
        self.count.setObjectName("Hint")
        layout.addWidget(self.count)

        box, self.buttons = button_bar(primary=("Export", self.accept), secondary=("Cancel", self.reject), parent=self)
        layout.addWidget(box)
        self.kind.chosen.connect(lambda _i: self._refresh())
        self.which.chosen.connect(lambda _i: self._refresh())
        self._refresh()
        fit_to_screen(self, 440, self.sizeHint().height())

    def frames(self):
        """The frames the chosen range exports."""
        return list(self.candidates.get(self.which.text(), []))

    def _refresh(self):
        frames = self.frames()
        animation = self.kind.text() != "PNG frames"
        self.fps.setEnabled(animation)
        self.speed_label.setEnabled(animation)
        self.fps.setToolTip("Frames a second: at first the speed the window plays at" if animation else "A folder of images has no speed")
        if not frames:
            text = "No frame has loaded yet"
        elif len(frames) == 1:
            text = f"1 frame · {frames[0].observed:%H:%M:%S} UTC"
        else:
            text = f"{len(frames):,} frames · {frames[0].observed:%H:%M:%S}–{frames[-1].observed:%H:%M:%S} UTC"
        if animation and len(frames) < 2:
            text += " · an animation needs at least 2"
        self.count.setText(text)
        self.buttons["Export"].setEnabled(bool(frames) and (not animation or len(frames) >= 2))

    def settings(self):
        return ExportSettings(
            kind=self.kind.text(),
            fps=FPS_CHOICES[self.fps.index()],
            stamp=self.stamp.isChecked(),
            overlays=self.overlays.isChecked() and self.overlays.isEnabled(),
            difference=self.difference.isChecked() and self.difference.isEnabled(),
            which=self.which.text(),
        )

    @classmethod
    def ask(cls, parent, candidates, settings, **kwargs):
        """Run the dialog; ``(settings, frames)`` or ``(None, [])`` if cancelled."""
        dialog = cls(parent, candidates, settings, **kwargs)
        try:
            if dialog.exec_() != QDialog.Accepted:
                return None, []
            return dialog.settings(), dialog.frames()
        finally:
            dialog.deleteLater()


# ---------------------------------------------------------------- the mixin


class HelioviewerExportMixin:
    """Saves frames and animations from the browser, and hands frames to
    the viewer. Mixed into the browser window; relies on its attributes via
    ``self``.

    Host interface (what the window must provide):

    ``export_frames()``
        The plan's frames (``helioviewer_data.Frame``) in order. A ready
        frame carries its ``pixmap``; a duplicate may leave it None, the
        original's is used. Frames without an image are left out of exports.
    ``current_frame_index()``
        The index (into ``export_frames()``) of the frame shown.
    ``source_name()``
        What the frames show, "AIA 171": stamps and file names.
    ``instrument_name()`` → the instrument whose archive images they are, for
        "Use in viewer" (optional; what the frames show is a composite when
        a second layer is on)
    ``say(text, link=None)``
        The window's note line; ``link`` is ``(label, callable)`` for a link
        after the text ("Show in folder").
    ``diff_mode()`` → "None" | "Running" | "Base" and ``diff_base()`` → index
        (optional; no difference without them)
    ``band_zoom()`` → ``(start, end)`` naive UTC or None
        (optional; the "Band zoom" range)
    ``overlay_painter()`` → ``fn(painter, frame, width, height)`` or None
        (optional; "Overlays as shown")
    ``fps()`` → the playback speed (optional; the dialog's prefilled speed)
    ``frame_note(frame)`` → text after the time in stamps (optional;
        OVRO-LWA's "from the 2024-05-14 movie")
    ``file_prefix()`` → the first word of file names (optional; "helioviewer"
        unless the frames are OVRO-LWA's: "ovro")
    ``images_note()`` → what the sidecar says the pixels are (optional;
        Helioviewer's screenshots unless the host says otherwise)
    ``frames_are_helioviewer()`` → False when the frames shown are another
        archive's (OVRO-LWA's movie): no link, no FITS, no script (optional)
    ``opener()`` → the widget the window was opened from, or the viewer's
        main window: where "Use in viewer" puts a frame (optional)
    ``original_side()`` → how many pixels across the archive's images of the
        instrument are (optional; None when that is not known)
    ``_close_after_export`` and ``close()``
        The window's close deferred until an export's dialog has gone.
    ``begin_job(key, text, stop)``, ``end_job(key)``
        What is said while a FITS file comes, with its Stop.
    ``fits_failed(what, error, again)``, ``fits_changed()``
        It did not come; it is on its way, or no longer.

    What the window calls: ``save_current_frame`` (Ctrl+S), ``export_animation``
    (Ctrl+E), ``batch_download`` (the same, PNG frames first),
    ``copy_helioviewer_link``, ``science_data_script``, ``save_menu_of_frames()``
    (the QMenu of its "Save") and ``use_in_viewer_menu()`` (that of the button
    that puts the frame into the viewer).
    """

    _use_menu = _save_menu = None
    fetching_fits = False  # a FITS file is on its way

    # --- what the host has

    def _host(self, name, default=None):
        method = getattr(self, name, None)
        if method is None:
            return default
        try:
            return method()
        except Exception as e:  # a host hook must never stop an export
            logger.warning("Helioviewer export: %s() failed: %s", name, e)
            return default

    def _frames(self):
        return list(self._host("export_frames", []) or [])

    def _name(self):
        return str(self._host("source_name", "") or "Helioviewer")

    def _instrument_name(self):
        return str(self._host("instrument_name", "") or self._name())

    def _stem(self):
        return file_stem(self._name(), str(self._host("file_prefix", "") or "helioviewer"))

    def _diff_mode(self):
        """``(mode, why none)``: the window's difference mode, "None" when it
        has none on or the frame to subtract is not there to be exported."""
        mode = str(self._host("diff_mode", "None") or "None")
        if mode == "Base":
            frames, base = self._frames(), int(self._host("diff_base", 0) or 0)
            if not 0 <= base < len(frames) or not self._has_image(frames[base], frames):
                return "None", "The base frame has no image yet"
        return (mode, "") if mode in DIFF_MODES else ("None", "")

    def _references(self, frames, diff_mode):
        """The frame that the window subtracts from each of ``frames`` in
        ``diff_mode``, or None; it may be one that is not exported."""
        if diff_mode == "None":
            return [None] * len(frames)
        every = self._frames()
        if diff_mode == "Base":
            base = every[int(self._host("diff_base", 0) or 0)]
            return [base if frame.observed != base.observed else None for frame in frames]
        before = [frame_before(every, frame.index, lambda f: self._has_image(f, every)) for frame in frames]
        return [None if index is None else every[index] for index in before]

    def _images(self, frames, subtracted=None):
        """The images of ``frames`` (read one at a time on the export's
        thread, from their files; a frame without one is decoded here), and
        for each the position of the one ``subtracted`` from it, or None:
        what ``composed_frames`` takes. None for the positions without a
        difference."""
        every = self._frames()
        wanted = list(frames)
        refs, pinned = None, None
        if subtracted is not None:
            places = {frame.index: i for i, frame in enumerate(wanted)}
            for frame in subtracted:
                if frame is not None and frame.index not in places:
                    places[frame.index] = len(wanted)
                    wanted.append(frame)
            refs = [None if frame is None else places[frame.index] for frame in subtracted]
            used = {ref for ref in refs if ref is not None}
            pinned = used.pop() if len(used) == 1 else None  # (a base, asked for by every frame)
        ready = {}
        with busy(f"Preparing {len(frames):,} frame{'s' if len(frames) != 1 else ''}…", self):
            for i, frame in enumerate(wanted):
                if _file_path(frame, every) is None:
                    ready[i] = self._image_of(frame, every).toImage()
        return LazyImages(frames, ready, pinned=pinned, context=every, extra=wanted[len(frames):]), refs

    def _sidecar(self, kind, path, frames, **kwargs):
        return sidecar(kind, path, frames, self._name(), images=self._host("images_note"), **kwargs)

    def _stamp(self, frame):
        note = ""
        if hasattr(self, "frame_note"):
            note = self.frame_note(frame) or ""
        return stamp_text(self._name(), frame.observed, note)

    def _image_of(self, frame, frames):
        """The frame's pixmap in memory, or the pixmap of the frame it repeats."""
        pixmap = frame.pixmap
        if pixmap is None and frame.duplicate_of is not None and 0 <= frame.duplicate_of < len(frames):
            pixmap = frames[frame.duplicate_of].pixmap
        return pixmap if pixmap is not None and not pixmap.isNull() else None

    def _has_image(self, frame, frames):
        """Whether the frame can be exported: its pixmap is in memory, or its
        file is on disk (a frame dropped from memory, read again in the job)."""
        return self._image_of(frame, frames) is not None or _file_path(frame, frames) is not None

    def _from_helioviewer(self):
        return bool(self._host("frames_are_helioviewer", True))

    def export_candidates(self):
        """The frames with an image, by range: every one, those within the
        band's zoom, those from the current frame on."""
        frames = self._frames()
        loaded = [frame for frame in frames if self._has_image(frame, frames)]
        out = {"All": loaded}
        zoom = self._host("band_zoom")
        if zoom:
            start, end = zoom
            out["Band zoom"] = [frame for frame in loaded if start <= frame.observed <= end]
        current = int(self._host("current_frame_index", 0) or 0)
        out["Cursor to end"] = [frame for frame in loaded if frame.index >= current]
        return out

    def current_export_frame(self):
        """The frame shown, with an image; None if there is none."""
        frames = self._frames()
        current = int(self._host("current_frame_index", 0) or 0)
        for frame in frames:
            if frame.index == current and self._has_image(frame, frames):
                return frame
        return None

    def _no_image(self):
        """Why the frame shown gives nothing to save or to open."""
        return "This frame has no image" if self._frames() else "Load a frame first"

    def _said(self, text, path=None):
        """``say`` the outcome, with "Show in folder" when there is a file."""
        link = ("Show in folder", lambda p=path: show_in_folder(p)) if path else None
        self.say(text, link)

    def _after_job(self):
        """Whether a close was asked for during the job (and done now)."""
        if getattr(self, "_close_after_export", False):
            self.close()
            return True
        return False

    # --- the actions

    def save_current_frame(self):
        """Save the frame shown as a PNG, with its sidecar: as it is shown,
        with the window's difference and overlays, or, chosen in the file
        dialog, the archive's frame alone."""
        frame = self.current_export_frame()
        if frame is None:
            self.say(self._no_image())
            return
        diff_mode, _ = self._diff_mode()
        subtracted = self._references([frame], diff_mode)
        painter = self._host("overlay_painter")
        drawn = painter is not None or subtracted[0] is not None
        default_name = f"{self._stem()}_{name_time(frame.observed)}.png"
        file_path, chosen = ask_save_path(self, "Save frame", default_name, f"{SHOWN};;{PLAIN}" if drawn else "PNG image (*.png)", ".png")
        if not file_path:
            return
        if chosen == PLAIN:
            subtracted, painter = [None], None
        difference = subtracted[0] is not None  # (else there is no picture of one: the frame itself is saved)
        images, refs = self._images([frame], subtracted if difference else None)
        export = {"overlays": painter is not None, "difference": difference}

        def work(progress, cancelled):
            progress(f"Saving {os.path.basename(file_path)}…")
            write_frames(images, [""], refs, os.path.dirname(file_path), [os.path.basename(file_path)], lambda *a: None, lambda: False, [frame], painter)
            note = fetch_ids([frame], progress, cancelled)
            write_sidecar(file_path, self._sidecar("png", file_path, [frame], export=export, subtracted=subtracted if difference else None, note=note))
            return file_path

        outcome = run_with_dialog(self, "Saving the frame", "Saving the frame…", work)
        if self._after_job():
            return
        if outcome.error:
            show_error(self, "Could not save the frame", "The image could not be saved. Check the path and its permissions.", outcome.error)
        elif outcome.result:
            self._said(f"Saved {os.path.basename(file_path)}", file_path)

    def batch_download(self):
        """Every frame as a PNG file: the export dialog, PNG frames first."""
        self.export_animation(kind="PNG frames")

    def export_animation(self, kind=None):
        """Export the frames as an MP4, a GIF or PNG files, as the dialog says."""
        candidates = self.export_candidates()
        if not candidates["All"]:
            self.say("No frame has loaded yet")
            return
        before = remembered_settings(self._host("fps"))
        asked = dataclasses.replace(before, kind=kind) if kind in KINDS else before
        diff_mode, why_none = self._diff_mode()
        painter = self._host("overlay_painter")
        reason = {"no_difference": why_none} if why_none else {}
        settings, frames = ExportDialog.ask(
            self, candidates, asked, diff_mode=diff_mode, has_overlays=painter is not None, zoomed=bool(self._host("band_zoom")), **reason
        )
        if settings is None:
            return
        # (a switch that was off for want of anything to draw says nothing of the next export)
        remember_settings(dataclasses.replace(
            settings,
            overlays=settings.overlays if painter is not None else before.overlays,
            difference=settings.difference if diff_mode != "None" else before.difference,
        ))
        export = self._export_frames_to_folder if settings.kind == "PNG frames" else self._export_movie
        export(settings, frames, painter if settings.overlays else None, diff_mode if settings.difference else "None")

    def _prepare(self, settings, frames, diff_mode):
        """The images of an export, the positions of those to subtract, the
        stamps, and what its sidecar says of it all."""
        subtracted = self._references(frames, diff_mode) if diff_mode != "None" else None
        images, refs = self._images(frames, subtracted)
        stamps = [self._stamp(frame) if settings.stamp else "" for frame in frames]
        return images, refs, stamps, {"export": settings.as_dict(), "subtracted": subtracted}

    def _export_movie(self, settings, frames, painter, diff_mode):
        ext = settings.kind.lower()
        default_name = f"{self._stem()}_{range_name(frames)}.{ext}"
        file_filter = "GIF image (*.gif)" if ext == "gif" else "MP4 video (*.mp4)"
        file_path, _ = ask_save_path(self, "Export animation", default_name, file_filter, f".{ext}")  # (the encoder goes by it)
        if not file_path:
            return
        images, refs, stamps, record = self._prepare(settings, frames, diff_mode)

        def work(progress, cancelled):
            if ext == "gif":
                write_gif(images, stamps, refs, file_path, int(1000 / settings.fps), progress, cancelled, frames, painter)
            else:
                write_mp4(images, stamps, refs, file_path, float(settings.fps), progress, cancelled, frames, painter)
            note = fetch_ids(frames, progress, cancelled)
            write_sidecar(file_path, self._sidecar(ext, file_path, frames, note=note, **record))
            return file_path

        outcome = run_with_dialog(self, "Exporting animation", "Exporting animation…", work)
        if self._after_job():
            return
        if outcome.cancelled and not outcome.result:
            self.say("Export cancelled")
        elif outcome.error:
            show_error(self, "Could not export the animation", "The animation could not be written. Check the path and the free disk space.", outcome.error)
        else:
            self._said(f"Exported {len(frames):,} frames to {os.path.basename(file_path)}", file_path)

    def _export_frames_to_folder(self, settings, frames, painter, diff_mode):
        dir_path = QFileDialog.getExistingDirectory(self, "Choose a folder for the frames")
        if not dir_path:
            return
        name = f"{self._stem()}_{range_name(frames)}"
        try:
            folder = new_folder(dir_path, name)
        except OSError as e:
            show_error(self, "Could not create the folder", f"The folder {name} could not be created in:\n{dir_path}", e)
            return
        images, refs, stamps, record = self._prepare(settings, frames, diff_mode)
        names = frame_files(self._stem(), frames)

        def work(progress, cancelled):
            written = write_frames(images, stamps, refs, folder, names, progress, cancelled, frames, painter)
            kept = frames[: len(written)]
            note = "" if len(written) == len(frames) else f"cancelled after {len(written):,} of {len(frames):,} frames"
            note = " · ".join(n for n in (note, fetch_ids(kept, progress, cancelled)) if n)
            write_sidecar(folder, self._sidecar("png frames", folder, kept, files=written, note=note, **record))
            return len(written)

        outcome = run_with_dialog(self, "Saving frames", "Saving frames…", work)
        if self._after_job():
            return
        if outcome.error:
            show_error(self, "Could not save the frames", f"Saving the frames to this folder failed:\n{folder}", outcome.error)
        elif outcome.cancelled:
            self._said(f"Cancelled · {outcome.result or 0:,} of {len(frames):,} frames saved", folder)
        else:
            self._said(f"Saved {outcome.result} frame{'s' if outcome.result != 1 else ''} to {os.path.basename(folder)}", folder)

    def copy_helioviewer_link(self):
        """The current frame's view on helioviewer.org, to the clipboard."""
        frame = self.current_export_frame()
        frames = self._frames()
        if frame is None:
            current = int(self._host("current_frame_index", 0) or 0)
            frame = next((f for f in frames if f.index == current), None)
        if frame is None:
            self.say("No frame to link to yet")
            return
        if not self._from_helioviewer() or not getattr(frame, "from_helioviewer", True):
            self.say(NOT_HELIOVIEWER)
            return
        QApplication.clipboard().setText(frame.link)
        self.say(f"Helioviewer link copied · {frame.observed:%H:%M:%S} UTC")

    def science_data_script(self):
        """A sunpy script (VSO) that downloads the science data behind the
        loaded frames, from Helioviewer, saved where the user says."""
        frames = [frame for frame in self._frames() if getattr(frame, "from_helioviewer", True)]
        if not frames or not self._from_helioviewer():
            self.say("Load Helioviewer frames first: the script covers their time range" if self._from_helioviewer() else NOT_HELIOVIEWER)
            return
        start, end = min(f.observed for f in frames), max(f.observed for f in frames)
        if end <= start:
            end = start + timedelta(seconds=1)
        source_ids = list(dict.fromkeys(frame.source_id for frame in frames))
        image_scale = frames[0].image_scale
        default_name = f"{self._stem()}_{range_name(frames)}_sunpy.py"
        file_path, _ = ask_save_path(self, "Save the science-data script", default_name, "Python script (*.py)", ".py")
        if not file_path:
            return

        trouble = []

        def work(progress, cancelled):
            progress("Asking Helioviewer for the script…")
            try:
                text = hv.sci_script(source_ids, start, end, image_scale)
            except Exception as e:
                trouble.append(e)
                raise
            if cancelled():
                return None
            with whole_file(file_path) as unfinished, open(unfinished, "w", encoding="utf-8") as f:
                f.write(text)
            return file_path

        outcome = run_with_dialog(self, "Science-data script", "Asking Helioviewer for the script…", work, wait=False)
        if self._after_job():
            return
        if outcome.cancelled:
            self.say("Cancelled")
        elif outcome.error:
            why = hv.explained(trouble[0]) if trouble else "The script could not be saved. Check the folder and its permissions."
            show_error(self, "Could not get the script" if trouble else "Could not save the script", why, outcome.error)
        elif outcome.result:
            self._said(f"Script saved: {os.path.basename(file_path)}", file_path)

    # --- the viewer

    def use_in_viewer_menu(self):
        """The ways of the current frame into the viewer, as a FITS file, other
        than the main one. Made once, as the other menu; the entries follow the
        frame and the viewer when it opens."""
        self._make_menus()
        return self._use_menu

    def save_menu_of_frames(self):
        """What can be saved of the frames, and how."""
        self._make_menus()
        return self._save_menu

    def _make_menus(self):
        if self._use_menu is not None:
            return
        from . import helioviewer_use as use

        into, save = self._use_menu, self._save_menu = QMenu("Use in viewer", self), QMenu("Save", self)
        actions = self._use_actions = {
            "contour": into.addAction("As contours on my image", lambda: self._use(use.add_contour_layer)),
            "beside": into.addAction("Beside my image", lambda: self._use(use.open_beside)),
            "tab": into.addAction("In a tab of its own", lambda: self._use(use.open_as_new_tab)),
        }
        into.addSeparator()
        full = actions["full"] = into.addAction("Full size")  # (how many pixels that is: _refresh_use_menu)
        full.setCheckable(True)
        full.setChecked(_settings().value("helioviewer/fits_full_size", False, type=bool))
        full.toggled.connect(lambda on: _settings().setValue("helioviewer/fits_full_size", on))
        actions["picture"] = save.addAction("Picture…\tCtrl+S", self.save_current_frame)
        actions["movie"] = save.addAction("Movie…\tCtrl+E", lambda: self.export_animation())
        actions["pictures"] = save.addAction("Every image as a picture…", self.batch_download)
        save.addSeparator()
        actions["save"] = save.addAction("FITS file…", lambda: self._use(use.save_fits))
        save.addAction(full)  # (of that file too)
        save.addSeparator()
        actions["script"] = save.addAction("Script for the science data (SunPy)…", self.science_data_script)
        actions["link"] = save.addAction("Copy the link to helioviewer.org", self.copy_helioviewer_link)
        for menu in (into, save):
            menu.setToolTipsVisible(True)  # (they say why an entry is off)
            menu.aboutToShow.connect(self._refresh_use_menu)

    def _refresh_use_menu(self):
        from . import helioviewer_use as use

        opener = self._host("opener")
        actions = self._use_actions
        elsewhere = "" if self._from_helioviewer() else NOT_HELIOVIEWER
        no_picture = "" if self.current_export_frame() is not None else self._no_image()
        no_frame = elsewhere or no_picture or (ON_ITS_WAY if self.fetching_fits else "")
        no_movie = "" if len(self.export_candidates()["All"]) > 1 else "There is one image so far: make a movie first"
        side = self._host("original_side") or 0
        small = side >> hv.halvings(side)
        actions["full"].setText(f"Full size ({side} px)" if side else "Full size")
        why_whole = f"The archive's images of {self._instrument_name()} are {side} px across: they always come whole" if side and small == side else ""
        for key, why_not, tip in (
            ("tab", no_frame or use.why_not_tab(opener), "The archive's image of this time in a tab of its own"),
            ("beside", no_frame or use.why_not_beside(opener), "The two images in one tab, side by side, both in Solar X and Y"),
            ("contour", no_frame or use.why_not_contours(opener), "Its contours drawn over the radio image"),
            ("picture", no_picture, "The picture as it is shown, as a PNG file"),
            ("movie", no_picture or no_movie, "As an MP4 video or a GIF"),
            ("pictures", no_picture or no_movie, "A PNG file each, in a folder"),
            ("save", no_frame, "The archive's image of this time as a FITS file, with its coordinates"),
            ("full", elsewhere or why_whole, f"The archive's image as it is; otherwise one of {small or hv.SMALL_SIDE} px, quicker to fetch and open"),
            ("script", elsewhere or ("" if self._frames() else "Load frames first: the script covers their time range"),
             "A Python script that downloads the original science data behind the loaded frames"),
            ("link", elsewhere or ("" if self._frames() else "There is no image yet"), "The same view on helioviewer.org, to the clipboard"),
        ):
            actions[key].setEnabled(not why_not)
            actions[key].setToolTip(why_not or tip)

    def _use(self, action, **more):
        """Do ``action`` of ``helioviewer_use`` with the frame shown, once the
        archive's image of it has come: the window can be used meanwhile."""
        from . import helioviewer_use as use

        frame, name = self.current_export_frame(), self._instrument_name()
        if frame is None:
            self.say(self._no_image())
            return
        if not self._from_helioviewer() or not getattr(frame, "from_helioviewer", True):
            self.say(NOT_HELIOVIEWER)
            return
        opener = self._host("opener")
        if action is use.save_fits:
            where = use.ask_where(self, frame, name)
            if not where:
                return
            done = lambda path: use.save_fits(path, where, self.say, self)
        else:
            why_not = use.why_not(action, opener)
            if why_not:
                self.say(why_not)
                return
            done = lambda path: self._into_viewer(action, path, frame, name, more)
        full = self._use_actions["full"]
        whole = full.isChecked() or not full.isEnabled()  # (off: the archive's own are no larger)
        self._fetch_fits(frame, name, whole, done, again=lambda: self._use(action, **more))

    def _into_viewer(self, action, path, frame, name, more):
        """Put the FITS file into the viewer. What does that returns something:
        that window comes forward then, and says it."""
        from . import helioviewer_use as use
        from .noaa_events.widgets import bring_up

        said, opener = [], self._host("opener")
        why_not = use.why_not(action, opener)  # (things have changed while it came, perhaps)
        done = None if why_not else action(opener, path, frame, name, lambda *words: said.append(words), **more)
        viewer = use.main_window(opener) if done else None
        if viewer is not None:
            bring_up(viewer)
            toast(viewer, *(words[0] for words in said[-1:]))
            return
        for words in [(why_not,)] if why_not else said:
            self.say(*words)

    def _fetch_fits(self, frame, name, whole, done, again):
        """The archive's image of ``frame`` as a FITS file, from this computer
        or fetched on a thread, a Stop beside what is said of it; then
        ``done(path)``. ``again`` is what "Try again" does when it did not come."""
        there = hv.fits_path(name, frame.observed, whole)
        if there.exists():
            done(hv.fits_for(frame, name, whole))
            return
        stopped = threading.Event()

        def check():
            if stopped.is_set():
                raise _Stop

        def work(_progress):
            try:
                return hv.fits_for(frame, name, whole, check=check), None
            except _Stop:
                return None, None
            except Exception as e:
                logger.warning("No FITS for %s at %s (id %s): %r", name, frame.observed, frame.image_id, e)
                return None, e

        def stop():
            stopped.set()
            self._set_fetching(False)

        def came(outcome):
            if stopped.is_set():
                return
            path, error = outcome
            self.end_job("fits")
            self._set_fetching(False)
            if error is None:
                done(path)
            else:
                self.fits_failed(f"The FITS file of {name} at {frame.observed:%H:%M:%S}", error, again)

        job = Job(work)
        job.done.connect(came)
        self.begin_job("fits", f"Fetching the FITS file of {name} at {frame.observed:%H:%M:%S}…", stop)
        self._set_fetching(True)
        job.start()

    def _set_fetching(self, on):
        """Another FITS file is not asked for while one is on its way."""
        self.fetching_fits = on
        self.fits_changed()
