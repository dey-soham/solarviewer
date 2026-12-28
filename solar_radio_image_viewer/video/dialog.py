#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
The Create Video window. Its tabs, preview and the rest are in video.ui;
their names can still be imported from here.
"""

import logging
import os
import shutil
import sys
import tempfile
import threading
import time

import psutil
from PyQt5.QtCore import Qt, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..processing.plot_style import (
    DEFAULT_BEAM_STYLE,
    DEFAULT_GRID_STYLE,
    DEFAULT_SCALE_BAR_STYLE,
    DEFAULT_SOLAR_DISK_STYLE,
    DEFAULT_SUN_GRID_STYLE,
    default_style,
)
from ..ui.background import Cancelled
from ..ui.errors import show_error
from ..ui.free_dialogs import free_modal_dialogs
from ..ui.geometry import fit_to_screen
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, set_hand_cursor
from ..ui.widgets import button_bar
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
from .ui.composite_source import CompositeSourceMixin
from .ui.contours_tab import ContoursTabMixin
from .ui.display_tab import FIXED, DisplayTabMixin
from .ui.frames_tab import FramesTabMixin
from .ui.helpers import (
    OUTPUT_FORMATS,
    SIZE_PRESETS,
    _format_duration,
    is_image,
    line_up_forms,
    viewer_image,
    viewer_tab,
)
from .ui.input_tab import InputTabMixin
from .ui.main_window import MainWindowMixin
from .ui.output_tab import OutputTabMixin
from .ui.overlays_tab import OverlaysTabMixin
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
from .ui.progress import WorkDialog
from .ui.region_tab import RegionTabMixin
from .ui.remote_source import RemoteSourceMixin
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


class VideoCreationDialog(
    PreviewMixin,
    MainWindowMixin,
    InputTabMixin,
    CompositeSourceMixin,
    ContoursTabMixin,
    FramesTabMixin,
    DisplayTabMixin,
    RegionTabMixin,
    OverlaysTabMixin,
    OutputTabMixin,
    PresetsMixin,
    RemoteSourceMixin,
    QDialog,
):
    """
    Dialog for creating videos from FITS files
    """

    def __init__(self, parent=None, current_file=None):
        super().__init__(parent)
        # Force window behavior to ensure maximize button works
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

        self.setWindowTitle("Create video")
        fit_to_screen(self, 1320, 800)

        # Preview: rendered in the background, shortly after settings change
        self._preview_files = []
        self._preview_request = 0
        self._preview_shown = 0
        # Of the frame drawn (creator.process_image), with the "image" it is of
        # and the region "asked" for (_region_asked); of the one on its way, these
        self._preview_geometry = None
        self._requested = {}
        # The images that the region and the line plot's box are in pixels of
        self._region_image = self._box_image = ""
        self._last_preview_frame = None
        self._notice = "", 0  # see show_status_message
        self._facts = []  # what kinds of images there are (frame_data.ImageFacts)
        self._grids = []  # what pixels they have (series_frames.Frame.grid)
        self._moved_in = None  # the coordinates and images of a frame that has the region at others
        self._preview_renderer = PreviewRenderer()
        self._preview_renderer.rendered.connect(self._on_preview_rendered)
        self._preview_renderer.status.connect(self._on_preview_status)
        # Which frames: planned in the background, too
        self._planner = FramePlanner()
        self._planner.planned.connect(self._on_planned)
        self._planner.status.connect(self._on_plan_status)
        self._plan = None
        self._plan_request = 0
        self._plan_outdated = True
        self._scanning = False
        self._closed = False
        self._after_video = None  # closes the window, when the video has stopped
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.timeout.connect(self._request_preview)
        self._play_timer = QTimer(self)
        self._play_timer.timeout.connect(self._play_step)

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
        """Set up the UI elements"""
        self.setSizeGripEnabled(True)
        # Settings on the left, the preview on the right
        outer_layout = QHBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        outer_layout.addWidget(splitter)
        settings_panel = QWidget()
        splitter.addWidget(settings_panel)
        self.preview_panel = PreviewPanel()
        self.preview_panel.slider.valueChanged.connect(self._on_preview_slider)
        self.preview_panel.play_button.toggled.connect(self._toggle_play)
        self.preview_panel.render_all_button.clicked.connect(self._render_all_frames)
        self.preview_panel.stop_fetch_button.clicked.connect(self._stop_render_all)
        self.preview_panel.image_label.dragged.connect(self._on_region_dragged)
        buttons = self.preview_panel.zoom_buttons
        buttons["in"].clicked.connect(lambda: self._zoom(factor=0.5))
        buttons["out"].clicked.connect(lambda: self._zoom(factor=2.0))
        buttons["reset"].clicked.connect(lambda: self._set_region(None))
        buttons["degree"].clicked.connect(self._zoom_one_degree)

        main_layout = QVBoxLayout(settings_panel)
        main_layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_S, SPACE_L)
        main_layout.setSpacing(SPACE_M)

        # (Region and Overlays follow choices of the Display tab)
        self.tab_widget = QTabWidget()
        input_tab, contours_tab = self._create_input_tab(), self._create_contours_tab()
        frames_tab, display_tab = self._create_frames_tab(), self._create_display_tab()
        region_tab, overlay_tab = self._create_region_tab(), self._create_overlay_tab()
        self._output_tab = self._create_output_tab()
        for tab, name in (
            (input_tab, "Input"),
            (contours_tab, "Contours"),
            (frames_tab, "Frames"),
            (display_tab, "Display"),
            (region_tab, "Region"),
            (overlay_tab, "Overlays"),
            (self._output_tab, "Output"),
        ):
            self.tab_widget.addTab(tab, name)
            line_up_forms(tab)  # (its groups, one label column)

        # All seven tabs fit the pane: shrunk and elided rather than scrolled
        self.tab_widget.setUsesScrollButtons(False)
        self.tab_widget.setElideMode(Qt.ElideRight)
        main_layout.addWidget(self.tab_widget)

        box, buttons = button_bar(
            primary=("Create video", self.create_video),
            secondary=("Close", self.reject),
            extras=[
                ("Save settings…", self.save_settings),
                ("Load settings…", self.load_settings),
                ("Reset", self._reset_settings),
            ],
            parent=self,
        )
        for text, tip in (
            ("Save settings…", "Save all settings (and the frames) as a file, for this window or the command line"),
            ("Load settings…", "Set everything as in a file of saved settings"),
            (
                "Reset",
                "Start anew: with what the main window shows"
                if self._main_window is not None
                else "Start anew: with the settings of a new window",
            ),
            ("Close", "Close the window (Esc); its settings are kept for the next time"),
        ):
            buttons[text].setToolTip(tip)
        self.create_btn = buttons["Create video"]
        self.create_btn.setAutoDefault(False)  # (see keyPressEvent)
        self.create_btn.setShortcut("Ctrl+Return")
        self.create_btn.setEnabled(False)
        main_layout.addWidget(box)

        splitter.addWidget(self.preview_panel)  # (last: Tab comes to it after the settings)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        settings_panel.setMinimumWidth(600)
        splitter.setSizes([640, 680])

        self._watch_settings()

    def _video_options(self):
        """The settings of all tabs that count, as options for create_video."""
        options = {
            # Display
            "stokes": self.stokes_combo.currentText(),
            "threshold": self.threshold_edit.value(),
            "sun_radius": self.sun_radius_edit.value(),
            "rms_box": self.rms_box,
            "colormap": self.colormap_combo.currentText(),
            "stretch": self.stretch_combo.currentText(),
            "gamma": self.gamma_spinbox.value(),
            "range_mode": self.range_mode_combo.currentIndex(),  # 0: Fixed Range, 1: Auto Per Frame, 2: Global Auto
            "colorbar": self.colorbar_check.isChecked(),
            "width": self.width_spinbox.value(),
            "height": self.height_spinbox.value(),
            "wcs_enabled": self.wcs_coords_check.isChecked(),
            "coordinates": self.coordinates_combo.currentData(),
            "coordinate_cache": self._coordinate_cache,
            "unit": self.unit_combo.currentData(),
            **self._difference_options(),
            "radial_filter": self.radial_combo.currentData(),
            "subtract_background": self.background_check.isChecked(),
            # Overlays
            "timestamp": self.timestamp_check.isChecked(),
            "frame_number": self.frame_number_check.isChecked(),
            "filename": self.filename_check.isChecked(),
            "line_plot": self._line_plot_settings(),
            "show_solar_disk": self.show_solar_disk_check.isChecked(),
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
            # Region
            "region_enabled": self.region_enabled.isChecked(),
            "track_rotation": self._follows_rotation(),
            # Contours (series layers get their files per frame in _video_files)
            "contour_layers": self._layers_to_draw(),
            "contour_options": dict(self.contour_options),
            "contour_level_mode": self.contour_level_combo.currentData(),
            # Frames are drawn in worker processes, as the preview is, so
            # the app's theme doesn't change them
            "render_in_worker": True,
            # Output
            "fps": self.fps_spinbox.value(),
            "quality": self.quality_combo.currentText(),
        }
        if options["range_mode"] == FIXED:
            options.update(vmin=self.vmin_spinbox.value(), vmax=self.vmax_spinbox.value())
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

    def create_video(self):
        """Create a video from the selected files"""
        try:
            options = self._video_options()
            try:
                video_files, problem = self._video_files(options)
            except Cancelled:
                self.preview_panel.show_idle("Cancelled")
                return
            if problem:
                QMessageBox.warning(self, *problem)
                return

            # What stops it is said before anything is asked
            output_file = self.output_file_edit.text().strip()
            if not output_file or output_file.endswith(os.sep):
                QMessageBox.warning(
                    self,
                    "No output file",
                    "Enter an output file for the video on the Output tab.",
                )
                return
            output_file = os.path.abspath(os.path.expanduser(output_file))
            # The name it gets, format's extension and all, is the one asked about
            typed, output_file = output_file, with_extension(output_file, self.format_combo.currentData())
            problem = cannot_save(typed) or cannot_save(output_file)
            if problem:
                show_error(self, "Cannot save the video there", problem)
                return
            self.output_file_edit.setText(output_file)

            line_plot = line_plot_options(options)
            existing = existing_files(
                output_file, len(video_files), csv=bool(line_plot and line_plot.get("csv"))
            )
            if existing and not self._confirmed(QMessageBox.question, *replace_question(existing)):
                return
            if not self._enough_disk_and_memory(output_file):
                return

            options["use_multiprocessing"] = self.multiprocessing_check.isChecked()
            options["cpu_count"] = self.cores_spinbox.value()

            # Use a worker thread for video creation
            self.worker = VideoWorker(video_files, output_file, options, remote=self.remote)
            self.worker.video_created.connect(self.on_video_creation_finished)
            self.worker.error.connect(self.on_video_creation_error)
            self.worker.cancelled.connect(self.on_video_creation_cancelled)
            self.worker.progress.connect(self.on_video_progress)
            self.worker.status.connect(self._on_video_status)
            self.worker.finished.connect(self._on_worker_ended)

            # Progress dialog: busy while preparing, then counts frames
            self.progress_dialog = WorkDialog(
                "Creating video",
                "Preparing frames…",
                self,
                cancelling_text="Cancelling… (this finishes the frames being drawn first)",
            )
            self.progress_dialog.cancel_requested.connect(self._cancel_video)
            self.progress_dialog.show()
            self._render_start = None

            # Disable the create button while processing
            self.create_btn.setEnabled(False)
            self.create_btn.setText("Creating video…")

            # Start the worker thread
            self.worker.start()

        except Exception as e:
            self._close_progress_dialog()
            show_error(
                self,
                "Could not create the video",
                "The video could not be started. Check the settings and try again.",
                e,
            )

    def _confirmed(self, box, title, text):
        """Whether the user says yes in a ``box`` (QMessageBox.question or
        warning) whose Enter is no."""
        reply = box(self, title, text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return reply == QMessageBox.Yes

    def _enough_disk_and_memory(self, output_file):
        """Whether to go on: asked if either is short."""
        folder = existing_folder(output_file)
        try:
            free = shutil.disk_usage(folder).free
        except OSError as e:
            logger.warning(f"Could not check disk space: {e}")
        else:
            if free < 500e6 and not self._confirmed(
                QMessageBox.warning,
                "Low disk space",
                f"Only {free / 1e6:.0f} MB are free in {folder}, which may be too little "
                "for the video.\n\nContinue?",
            ):
                return False

        # (about 1 GB to start with, and 200 MB for each process)
        cores = self.cores_spinbox.value() if self.multiprocessing_check.isChecked() else 0
        needed = 1024**3 + cores * 200 * 1024**2
        available = psutil.virtual_memory().available
        if available >= needed:
            return True
        return self._confirmed(
            QMessageBox.warning,
            "Low memory",
            f"Only {available / 1024**3:.1f} GB of memory are free, and the video may need "
            f"{needed / 1024**3:.1f} GB"
            + (f" on {cores} CPU cores (fewer need less: Output tab)" if cores > 1 else "")
            + ".\n\nContinue?",
        )

    def _on_video_status(self, text, done, total):
        """What is being done before frames are rendered, and after."""
        dialog = getattr(self, "progress_dialog", None)
        if dialog is not None:
            dialog.set_text(text)
            dialog.set_progress(done, total)

    def on_video_progress(self, done, total):
        """Show how many frames are written, and an estimate of the time left."""
        dialog = getattr(self, "progress_dialog", None)
        if dialog is None or getattr(self.worker, "is_cancelled", False):
            return
        if done <= 0 or total <= 1 and done <= 1:
            return  # still preparing (busy indicator)
        now = time.time()
        if self._render_start is None:
            # First frame: time the rest from here
            self._render_start = (now, done)
        start, start_done = self._render_start
        text = f"Rendering frame {done:,} of {total:,}"
        if done > start_done:
            remaining = (now - start) / (done - start_done) * (total - done)
            text += f" (about {_format_duration(remaining)} left)"
        dialog.set_progress(done, total)
        dialog.set_text(text)

    def _making_video(self):
        return getattr(self, "progress_dialog", None) is not None

    def work_to_stop(self):
        """What closing the window stops, for SolarViewer to ask about as it closes."""
        return "A video is still being made" if self._making_video() and not self.progress_dialog.cancelling else ""

    def _cancel_video(self):
        if hasattr(self, "worker") and self.worker.isRunning():
            self.worker.cancel()

    def _close_progress_dialog(self):
        dialog = getattr(self, "progress_dialog", None)
        if dialog is not None:
            dialog.finish()
            self.progress_dialog = None
        self._offer_video()
        self.create_btn.setText("Create video")

    def on_video_creation_cancelled(self):
        """The video was cancelled: nothing was written."""
        self._close_progress_dialog()
        if self._after_video is not None:
            return  # the window is closing: that is what was asked for
        QMessageBox.information(
            self,
            "Video cancelled",
            "The video was cancelled. Nothing was written or replaced.",
        )

    def on_video_creation_finished(self, output_file):
        """Say where the video is, and what could not be drawn in it."""
        self._close_progress_dialog()

        problems = self.worker.problems
        made = existing_files(output_file) or [output_file]  # (several: PNG frames)
        text = f"Saved as {made[0]}"
        if len(made) > 1:
            text += f" to {os.path.basename(made[-1])}"
        line_plot, values = line_plot_options(self.worker.options), lightcurve_csv_path(output_file)
        if line_plot and line_plot.get("csv") and os.path.exists(values):
            text += f"\nLine plot values: {values}"
        if problems:
            frames = len(self.worker.files)
            text += "\n\nSome things could not be drawn:\n" + "\n".join(
                f"• {message} ({count:,} of {frames:,} frames)"
                for message, count in problems.items()
            )
        box = QMessageBox(self._message_parent())
        box.setIcon(QMessageBox.Warning if problems else QMessageBox.Information)
        box.setWindowTitle("Video created, with problems" if problems else "Video created")
        box.setText(text)
        opens = {box.addButton("Show folder", QMessageBox.ActionRole): os.path.dirname(output_file)}
        if made == [output_file]:
            opens[box.addButton("Open video", QMessageBox.ActionRole)] = output_file
        box.addButton(QMessageBox.Close)
        box.setDefaultButton(QMessageBox.Close)
        box.exec_()
        if box.clickedButton() in opens:
            QDesktopServices.openUrl(QUrl.fromLocalFile(opens[box.clickedButton()]))

    def on_video_creation_error(self, error_message):
        """Say why there is no video (all of it, if long, in the details)."""
        self._close_progress_dialog()
        reason = error_message.strip().splitlines()[0] if error_message.strip() else "No reason was given"
        reason = reason[:1].upper() + reason[1:]
        show_error(
            self._message_parent(),
            "Could not create the video",
            f"{reason.rstrip('.')}.\n\nNothing was written or replaced. Change the settings, or try again.",
            error_message if error_message.strip() != reason else None,
        )

    def _message_parent(self):
        """Over this window, unless it closes as soon as the video has ended."""
        return self._main_window if self._after_video is not None else self

    def _on_worker_ended(self):
        if self._after_video is not None:
            self._after_video()

    def _stopping_video(self, then):
        """If a video is being made, have it stop and return True: ``then``
        runs when it has. Stopping takes until the frames being rendered are
        done, which the window must not freeze for, and the progress dialog
        says it is cancelling."""
        worker = getattr(self, "worker", None)
        if worker is None or not worker.isRunning():
            return False
        self._after_video = then
        if self._making_video():
            self.progress_dialog.reject()
        worker.cancel()
        return True

    def come_back(self):
        """The window was asked for again: to the front, with what it holds."""
        self._after_video = None  # (it was to close as soon as its video has stopped)
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.raise_()
        self.activateWindow()
        self.show_status_message(
            "This window was open: Use current view (Input tab) takes what the main window shows now"
        )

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
        leaves Choose on preview before it closes the window."""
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
        return panel.image_label if panel is not None else None

    def closeEvent(self, event):
        """Handle dialog close event"""
        if self._stopping_video(self.close):
            event.ignore()
            return
        self._release()
        event.accept()

    def reject(self):
        """Handle dialog rejection (Close button or Esc key)"""
        if self._stopping_video(self.reject):
            return
        self._release()
        super().reject()


if __name__ == "__main__":
    from ..ui.app import create_app

    app = create_app()
    dialog = VideoCreationDialog()
    dialog.show()
    sys.exit(app.exec_())
