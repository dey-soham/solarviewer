#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
The window Save video: what the main window shows, as a video. Its parts are in
video.ui; their names can still be imported from here.
"""

import logging
import os
import shutil
import sys
import tempfile
import threading

import psutil
from PyQt5.QtCore import QEvent, QSettings, QSize, Qt, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QAbstractSpinBox, QApplication, QDialog, QMenu, QPushButton

from ..processing.plot_style import (
    DEFAULT_BEAM_STYLE,
    DEFAULT_GRID_STYLE,
    DEFAULT_SCALE_BAR_STYLE,
    DEFAULT_SOLAR_DISK_STYLE,
    DEFAULT_SUN_GRID_STYLE,
    default_style,
)
from ..ui.background import Cancelled
from ..ui.controls import Choice
from ..ui.errors import ask
from ..ui.free_dialogs import free_modal_dialogs
from ..ui.messages import toast
from ..ui.saving import remember_folder, told_path
from ..ui.styles import set_hand_cursor
from ..ui.work_window import WorkWindow
from .creator import NOT_SHOWN
from .lightcurve import lightcurve_csv_path, line_plot_options
from .output import (
    cannot_save,
    existing_files,
    existing_folder,
    replace_question,
    with_extension,
)

# The window is put together from these (moved here from this module,
# whose names still import from it)
from .ui.colours import FIXED, ColoursMixin
from .ui.composite_source import CompositeSourceMixin
from .ui.contours import ContoursMixin
from .ui.file import VIDEO_FOLDER, FileMixin
from .ui.frames import FramesMixin
from .ui.helpers import (
    OUTPUT_FORMATS,
    SIZE_PRESETS,
    _format_duration,
    counted,
    is_image,
    reason_of,
    viewer_image,
    viewer_tab,
)
from .ui.images import ImagesMixin
from .ui.light_curve import LightCurveMixin
from .ui.main_window import MainWindowMixin
from .ui.overlays import OverlaysMixin
from .ui.part import PartMixin
from .ui.planner import FramePlanner
from .ui.presets import PresetsMixin
from .ui.preview import (
    PreviewImage,
    PreviewPanel,
    PreviewRenderer,
    frame_point_to_region,
    zoom_region,
)
from .ui.preview_control import PreviewMixin
from .ui.remote_source import RemoteSourceMixin
from .ui.start import StartMixin
from .ui.worker import VideoWorker

logger = logging.getLogger(__name__)


__all__ = [
    "VideoCreationDialog",
    "OUTPUT_FORMATS",
    "SIZE_PRESETS",
    "_format_duration",
    "is_image",
    "viewer_image",
    "PreviewRenderer",
    "PreviewImage",
    "frame_point_to_region",
    "zoom_region",
    "PreviewPanel",
    "VideoWorker",
]


def _what_is_missing(problems, frames):
    """What could not be drawn in some of so many ``frames``, in words: ``problems``
    has in how many of them each was found."""
    said = []
    for problem, count in problems.items():
        where = f"{count:,} of {counted(frames, 'frame')}"
        if problem.startswith(NOT_SHOWN):
            why, shows = problem[len(NOT_SHOWN):], "shows"
            if count > 1:
                why, shows = why.replace("its image", "their image", 1), "show"
            said.append(f"{where} {shows} no image: {why}")
        else:
            said.append(f"{problem} ({where})")
    return "\n".join(said)


class VideoCreationDialog(
    PreviewMixin,
    MainWindowMixin,
    ImagesMixin,
    CompositeSourceMixin,
    ContoursMixin,
    FramesMixin,
    ColoursMixin,
    PartMixin,
    OverlaysMixin,
    LightCurveMixin,
    FileMixin,
    PresetsMixin,
    RemoteSourceMixin,
    StartMixin,
    WorkWindow,
):
    """The window Save video. It begins with what the main window shows: the images
    of its folder, seen as the one there is seen."""

    TITLE = "Save video"
    least = QSize(0, 0)  # (as small as its parts let it be: with a picture that is more than of other windows)

    def __init__(self, parent=None, current_file=None):
        super().__init__(parent, self.TITLE, self.TITLE, remembers="video", size=(1200, 760), leave="Close")
        # A window of its own, beside the main one
        self.setWindowFlags(
            Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint
        )
        free_modal_dialogs(self)  # (its settings, browsers... move on their own)
        self._main_window = parent
        # (of the main window's image the file that was opened, never the
        # converted copy it may show, which is in the temporary folder)
        self.current_file = current_file if viewer_tab(parent) is None else self._viewer_file()
        self.reference_image = None  # the image of the frame shown
        self.viewer_plane = 0, None  # that of a cube the main window shows, one of how many

        # Preview: rendered in the background, shortly after settings change
        self._preview_files, self._frame_times = [], []
        self._preview_request = 0
        self._preview_shown = 0
        # Of the frame drawn (creator.process_image), with the "image" it is of
        # and the region "asked" for (_region_asked); of the one on its way, these
        self._preview_geometry = None
        self._requested = {}
        # The images that the region and the light curve's box are in pixels of
        self._region_image = self._box_image = ""
        self._last_preview_frame = None
        self._facts = []  # what kinds of images there are (frame_data.ImageFacts)
        self._grids = []  # what pixels they have (series_frames.Frame.grid)
        self._moved_in = None  # the coordinates and images of a frame that has the region at others
        self._preview_renderer = PreviewRenderer()
        self._preview_renderer.rendered.connect(self._on_preview_rendered)
        self._preview_renderer.ahead.connect(self._on_preview_ahead)
        self._preview_renderer.status.connect(self._on_preview_status)
        # Which frames: planned in the background, too
        self._planner = FramePlanner()
        self._planner.planned.connect(self._on_planned)
        self._planner.status.connect(self._on_plan_status)
        self._plan = None
        self._plan_request = 0
        self._plan_outdated = True
        self._closed = False
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.timeout.connect(self._request_preview)
        self._play_timer = QTimer(self)
        self._play_timer.timeout.connect(self._play_step)

        # The video
        self.worker = None
        self._why_no_video = ""  # what is missing for it, in words
        self._said_done = False  # the foot says where the last one is
        self._after_video = None  # closes the window, when the video has stopped

        # The overlays' styles, and the plot appearance (None: the video's
        # own look), as in the main window
        self.solar_disk_style = default_style(DEFAULT_SOLAR_DISK_STYLE)
        self.beam_style = default_style(DEFAULT_BEAM_STYLE)
        self.grid_style = default_style(DEFAULT_GRID_STYLE)
        self.sun_grid_style = default_style(DEFAULT_SUN_GRID_STYLE)
        self.scale_bar_style = default_style(DEFAULT_SCALE_BAR_STYLE)
        self.overlay_cards = {}  # the cards of these styles that were opened so far
        self.plot_settings = None

        # Images converted to the video's coordinates, while the window is open
        self._coordinate_cache = tempfile.mkdtemp(prefix=f"solarviewer-video-p{os.getpid()}-")

        self.setup_ui()
        set_hand_cursor(self)
        self._defaults = self._settings_state()
        self._start_with_view()
        self._go_on()
        # Kept, too, when the application ends with this window open
        QApplication.instance().aboutToQuit.connect(self._keep_settings)

    def setup_ui(self):
        """The preview at the left, the settings at the right: what most set in seven
        rows, the rest in blocks that say what is set in them."""
        self.preview_panel = panel = PreviewPanel()
        panel.slider.valueChanged.connect(self._on_preview_slider)
        panel.play_button.toggled.connect(self._toggle_play)
        panel.render_all_button.clicked.connect(self._render_all_frames)
        panel.stop_fetch_button.clicked.connect(self._stop_render_all)
        panel.again_button.clicked.connect(self._try_again)
        panel.image_label.dragged.connect(self._on_region_dragged)
        buttons = panel.zoom_buttons
        buttons["in"].clicked.connect(lambda: self._zoom(factor=0.5))
        buttons["out"].clicked.connect(lambda: self._zoom(factor=2.0))
        buttons["reset"].clicked.connect(lambda: self._set_region(None))
        buttons["degree"].clicked.connect(self._zoom_one_degree)
        self.set_result(self._make_start_page(panel))

        self._make_times_row()
        self._make_shows_row()
        self._make_brightness_row()
        self._make_speed_row()
        self._make_size_row()
        self._make_in_picture_row()
        self._make_save_row()

        self._make_colours_block()
        self._make_coordinates_block()
        self._make_part_block()
        self._make_overlays_block()
        self._make_light_curve_block()
        self._make_contours_block()
        self._make_difference_block()
        self._make_frames_block()
        self._make_file_block()
        self._make_images_card()
        panel.drag_left.connect(lambda: self.choose_box_btn.setChecked(False))

        settings = QMenu(self)
        for text, tip, slot in (
            ("Save settings…", "Save all settings, and the images, as a file: for this window or the command line",
             self.save_settings),
            ("Load settings…", "Set everything as in a file of saved settings", self.load_settings),
            ("Reset…", "Start anew, with what the main window shows", self._reset_settings),
        ):
            action = settings.addAction(text)
            action.setToolTip(tip)
            action.triggered.connect(slot)
        settings.setToolTipsVisible(True)
        self.settings_button = Choice("Settings", menu=settings)
        self.settings_button.setToolTip("Save them in a file, load them from one, or start anew")
        self.foot.add_lead(self.settings_button)

        self.create_btn = self.main_button
        self.create_btn.setShortcut("Ctrl+Return")
        self.cancel_button.setToolTip("Close the window (Esc); its settings are kept for the next time")

        self.height_spinbox.setValue(1080)
        self._follow_region_choices()
        self._follow_composite()
        self._offer_composite(None)
        self._watch_settings()
        self._say_will()

    def _video_options(self):
        """All settings that count, as options for create_video."""
        options = {
            # The images and their colours
            "stokes": self.stokes_combo.currentText(),
            "threshold": self.threshold_edit.value(),
            "sun_radius": self.sun_radius_edit.value(),
            "rms_box": self.rms_box,
            "colormap": self.colormap_combo.currentText(),
            "stretch": self.stretch_combo.currentText(),
            "gamma": self.gamma_spinbox.value(),
            "range_mode": self.range_mode,  # 0: one that is set, 1: each frame its own, 2: one found for all
            "colorbar": self.colorbar_check.isChecked(),
            "width": self.width_spinbox.value(),
            "height": self.height_spinbox.value(),
            "fitted": self._fitted,
            "wcs_enabled": self.wcs_coords_check.isChecked(),
            "coordinates": self.coordinates_combo.currentData(),
            "coordinate_cache": self._coordinate_cache,
            "unit": self.unit_combo.currentData(),
            **self._difference_options(),
            "radial_filter": self.radial_combo.currentData(),
            "subtract_background": self.background_check.isChecked(),
            # What lies on them
            "text_scale": self._text_scale(),
            "timestamp": self.timestamp_check.isChecked(),
            "frame_number": self.frame_number_check.isChecked(),
            "filename": self.filename_check.isChecked(),
            "line_plot": self._line_plot_settings(),
            "show_solar_disk": self.disk_is_drawn(),
            "edge_on_composites": self.edge_on_composites,
            "solar_disk_style": dict(self.solar_disk_style),
            "show_beam": self.show_beam_check.isChecked(),
            "beam_style": dict(self.beam_style),
            "show_grid": self.show_grid_check.isChecked(),
            "grid_style": dict(self.grid_style),
            "show_sun_grid": self.show_sun_grid_check.isChecked(),
            "sun_grid_style": dict(self.sun_grid_style),
            "show_scale_bar": self.show_scale_bar_check.isChecked(),
            "scale_bar_style": dict(self.scale_bar_style),
            "plot_settings": dict(self.plot_settings) if self.plot_settings else None,
            "annotations": (
                self.annotations if self.show_annotations_check.isChecked() else None
            ),
            # The part that is shown
            "region_enabled": self.region_enabled.isChecked(),
            "track_rotation": self._follows_rotation(),
            # Contours (series layers get their files per frame in _video_files)
            "contour_layers": self._layers_to_draw(),
            "contour_options": dict(self.contour_options),
            "contour_level_mode": self.contour_level_combo.currentData(),
            # Frames are drawn in worker processes, as the preview is, so
            # the app's theme doesn't change them
            "render_in_worker": True,
            # The file
            "fps": self.fps_spinbox.value(),
            "quality": self.quality_combo.currentText(),
        }
        if options["range_mode"] == FIXED:
            options.update(vmin=self.vmin_spinbox.value(), vmax=self.vmax_spinbox.value())
        elif self.range_rule:
            options["range_rule"] = self.range_rule
        else:
            options.update(
                lower_percentile=self.lower_percentile_spinbox.value(),
                upper_percentile=self.upper_percentile_spinbox.value(),
            )
        region = self._current_region()
        if region is not None:
            options.update(zip(("x_min", "x_max", "y_min", "y_max"), region), region_image=self._region_image)
        options.update(self._composite_options())
        return options

    def _take_typed(self):
        """A number that is still being typed counts as it stands: neither Ctrl+Enter nor
        closing the window leaves its field, which tells it only then."""
        field = self.focusWidget()
        if isinstance(field, QAbstractSpinBox):
            field.interpretText()

    # ---------- The video ----------

    def go(self):
        self.create_video()

    def _say_will(self):
        """The foot says what is going to be made, if anything is. (While a video is
        being made it says how far that is, and then where it is.)"""
        if self._making_video() or self._said_done:
            return
        if self._why_no_video:  # (which stands in the place of the preview)
            self._say("", self._why_no_video)
        elif self._preview_files:
            self.will(self._will_be())
            self.create_btn.setToolTip("Make the video (Ctrl+Enter)")
        else:
            self._say("", "The images are being looked for")

    def create_video(self):
        """Make the video of what is set."""
        self._take_typed()
        options = self._video_options()
        try:
            video_files, problem = self._video_files(options)
        except Cancelled:
            return
        if problem:
            return  # (it is said already)

        # What stops it is said before anything is asked
        self.output_file_edit.take_apart()
        output_file = self.output_file_edit.text()
        if not output_file or output_file.endswith(os.sep):
            self.banner.say("The video needs a name")
            self.output_file_edit.setFocus()
            return
        # The name it gets, format's extension and all, is the one asked about
        output_file = with_extension(os.path.abspath(output_file), self.format_combo.currentData())
        problem = cannot_save(output_file)
        if problem:
            self.banner.say(problem, "error", ("Choose another place…", self.browse_output_file))
            return
        suggested = self._name_is_suggested()
        self.output_file_edit.setText(output_file)
        if suggested:
            self._suggested_output = os.path.splitext(output_file)[0]

        line_plot = line_plot_options(options)
        existing = existing_files(
            output_file, len(video_files), csv=bool(line_plot and line_plot.get("csv"))
        )
        them = "it" if len(existing) == 1 else "them"
        if existing and not ask(self, *replace_question(existing), f"Replace {them}", f"Keep {them}"):
            return
        if not self._enough_disk_and_memory(output_file):
            return

        options["use_multiprocessing"] = self.multiprocessing_check.isChecked()
        options["cpu_count"] = self.cores_spinbox.value()
        self.preview_panel.play_button.setChecked(False)
        self._said_done = False
        self.start_job("Getting ready", self._cancel_video)
        self._begin_watching(video_files, options["frame_times"])
        self.worker = VideoWorker(video_files, output_file, options, remote=self.remote)
        self.worker.video_created.connect(self.on_video_creation_finished)
        self.worker.error.connect(self.on_video_creation_error)
        self.worker.cancelled.connect(self.on_video_creation_cancelled)
        self.worker.progress.connect(self.on_video_progress)
        self.worker.status.connect(self._on_video_status)
        self.worker.frame_made.connect(self._show_made)
        self.worker.finished.connect(self._on_worker_ended)
        self.worker.start()

    def _enough_disk_and_memory(self, output_file):
        """Whether to go on: asked if either is short."""
        folder = existing_folder(output_file)
        try:
            free = shutil.disk_usage(folder).free
        except OSError as e:
            logger.warning(f"Could not check disk space: {e}")
        else:
            if free < 500e6 and not ask(
                self,
                "Save it on a disk that is nearly full?",
                f"Only {free / 1e6:.0f} MB are free in {told_path(folder)}, which may be too little for the video.",
                "Save it there",
                loses=False,
            ):
                return False

        # (about 1 GB to start with, and 200 MB for each process)
        cores = self.cores_spinbox.value() if self.multiprocessing_check.isChecked() else 0
        needed = 1024**3 + cores * 200 * 1024**2
        available = psutil.virtual_memory().available
        if available >= needed:
            return True
        return ask(
            self,
            "Go on with little memory?",
            f"Only {available / 1024**3:.1f} GB of memory are free, and the video may need "
            f"{needed / 1024**3:.1f} GB"
            + (f" with {cores} frames at a time. Fewer need less: that is set under File" if cores > 1 else "")
            + ".",
            "Go on",
            loses=False,
        )

    def _begin_watching(self, files, times):
        """While the video is made the preview shows its frames as they come, out of its
        ``files`` and their ``times``. What was on its way for it is for nobody now."""
        self._plan_request += 1
        self._preview_request += 1
        self._preview_files, self._frame_times = files, times
        panel = self.preview_panel
        panel.show_idle()
        self._end_render_all()  # (the video fetches them all)
        panel.show_remote(False)
        panel.show_problems([])
        panel.slider.blockSignals(True)
        panel.slider.setRange(0, len(files) - 1)
        panel.slider.blockSignals(False)
        for widget in (panel.play_button, panel.slider, *panel.zoom_buttons.values(), self.settings_button):
            widget.setEnabled(False)

    def _end_watching(self):
        """The preview is of what is set again."""
        self.settings_button.setEnabled(True)
        if self._last_preview_frame is not None:
            self.preview_panel.show_frame(self._last_preview_frame)
        self._plan_outdated = True
        self._preview_timer.start(0)  # (which also gives its buttons back)

    def _show_made(self, number, frame):
        """Frame ``number`` has just been made."""
        if self._making_video():
            self.preview_panel.show_frame(frame)
            self.preview_panel.slider.blockSignals(True)
            self.preview_panel.slider.setValue(number)
            self.preview_panel.slider.blockSignals(False)
            self._show_place(number)
        self.worker.waited_for = True

    def _on_video_status(self, text, done, total):
        """What is being done before the frames are drawn, and after."""
        self.job_says(text)
        self.progress(done, total)

    def on_video_progress(self, done, total):
        """So many frames are in the file."""
        if done <= 0 or total <= 1 and done <= 1:
            return  # still preparing
        self.job_says("Saving the video")
        self.progress(done, total)

    def _making_video(self):
        return bool(self._job)

    def work_to_stop(self):
        """What closing the window stops, for SolarViewer to ask about as it closes."""
        return "A video is still being made" if self._making_video() and not self.worker.is_cancelled else ""

    def stop_work(self):
        """Stop it, as its Stop does: that takes until the frames being drawn are done.
        (It may have ended while this was asked about.)"""
        if self.work_to_stop():
            self.foot.job.stop_button.click()

    def _cancel_video(self):
        self.worker.cancel()

    def on_video_creation_cancelled(self):
        """The video was stopped: nothing was written."""
        self.stopped("Stopped: nothing was written or replaced")
        self._said_done = True  # (until something is set)
        self._end_watching()

    def on_video_creation_finished(self, output_file):
        """Say where the video is, and what could not be drawn in it."""
        QSettings("SolarViewer", "SolarViewer").setValue(VIDEO_FOLDER, os.path.dirname(output_file))
        remember_folder(output_file)
        made = existing_files(output_file) or [output_file]  # (several: PNG frames)
        line_plot, values = line_plot_options(self.worker.options), lightcurve_csv_path(output_file)
        with_values = bool(line_plot and line_plot.get("csv") and os.path.exists(values))
        said = "Saved as" if made == [output_file] else f"Saved {counted(len(made), 'frame')}, the first"
        if with_values:
            said = f"Saved, with {os.path.basename(values)} beside it," if made == [output_file] else said
        video = output_file if made == [output_file] else None
        self.finish(said, made[0], ("Open video", lambda: self._open_video(video)) if video else None)
        self._said_done = True
        self._end_watching()
        if self.worker.problems:
            self.banner.say(_what_is_missing(self.worker.problems, len(self.worker.files)))
        if self._after_video is not None and self._main_window is not None:
            toast(self._main_window, "Video saved", path=output_file)  # (the window closes: it was too late to stop)

    @staticmethod
    def _open_video(path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def on_video_creation_error(self, error_message):
        """Say why there is no video."""
        logger.error(f"Video: {error_message}")
        reason = reason_of(error_message.strip().partition("\n")[0])
        reason = reason[:1].upper() + reason[1:]
        text = f"The video could not be made. {reason}. Nothing was written or replaced."
        self.fail(text, ("Try again", self.create_video))
        self._end_watching()
        if self._after_video is not None and self._main_window is not None:
            toast(self._main_window, text, tone="error")

    def _on_worker_ended(self):
        if self._after_video is not None:
            self._after_video()

    # ---------- To the front, and away ----------

    def come_back(self):
        """The window was asked for again: to the front, with what it holds."""
        self._after_video = None  # (it was to close as soon as its video has stopped)
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.raise_()
        self.activateWindow()
        self._look_at_main_window()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow() and self.isVisible():
            self._look_at_main_window()

    def may_leave(self):
        """Whether the window may close now. One that makes a video asks, and closes
        when that has stopped."""
        if self.work_to_stop():
            if not ask(self, "Stop and close?", f"{self.work_to_stop()}.", "Stop and close", "Keep it open"):
                return False
            self.stop_work()
        if self.worker is None or not self.worker.isRunning():  # (it can have ended while that was asked)
            return True
        self._after_video = self.reject
        return False

    def _release(self):
        """Stop what works for this window, without waiting for any of it."""
        if self._closed:
            return
        self._closed = True
        self._keep_settings()
        QApplication.instance().aboutToQuit.disconnect(self._keep_settings)
        self._preview_timer.stop()
        self._play_timer.stop()
        self._estimate_timer.stop()
        self._preview_renderer.stop()
        self._planner.stop()
        # What is still on its way is no answer any more, nor would the window in
        # front go on saying what was being done for this one
        self._plan_request += 1
        self._preview_request += 1
        self.preview_panel.show_idle()
        remote, cache = self.remote, self._coordinate_cache

        def clean_up():
            shutil.rmtree(cache, ignore_errors=True)
            if remote is not None:
                remote.close()  # its SFTP channels (the connection stays)

        # (not a daemon: the folder goes also when the application is ending)
        threading.Thread(target=clean_up, name="video-window-clean-up").start()

    def keyPressEvent(self, event):
        """Enter ends what is typed in a field, or presses the button in
        focus: a video is made with its button (or Ctrl+Enter) only. Esc
        leaves the choice of a box on the preview before it closes the window."""
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ControlModifier:
            focused = self.focusWidget()
            if isinstance(focused, QPushButton):
                focused.click()
        elif event.key() == Qt.Key_Escape and self.choose_box_btn.isChecked():
            self.choose_box_btn.setChecked(False)
        else:
            super().keyPressEvent(event)

    def activity_area(self):
        """Where a pill says what is going on (ui.activity): over the preview."""
        panel = getattr(self, "preview_panel", None)
        return panel.image_label if panel is not None else self.result_area

    def closeEvent(self, event):
        if self.isVisible():
            super().closeEvent(event)  # (which asks reject)
            return
        self.reject()
        event.setAccepted(self._closed)

    def reject(self):
        """Close, Esc and the window's X."""
        if self.may_leave():
            self._release()
            QDialog.reject(self)


if __name__ == "__main__":
    from ..ui.app import create_app

    app = create_app()
    dialog = VideoCreationDialog()
    dialog.show()
    sys.exit(app.exec_())
