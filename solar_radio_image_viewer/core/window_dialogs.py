"""
Opening the main window's tool windows: batch conversions, phase shift,
Save video, Solar activity, image information and the log.
"""

import logging
import traceback

from PyQt5.QtCore import Qt

from ..processing.metadata import format_metadata_text, get_image_metadata
from ..processing.workers import reason
from ..ui.background import Cancelled, run_in_background
from ..ui.busy import busy
from ..ui.errors import OPEN_FAILED, say_image_needed, show_error
from ..ui.geometry import bring_forward
from ..ui.recent_files import in_own_cache
from .info_page import VIEWS
from .places import menu_path

logger = logging.getLogger(__name__)

NOT_IN_A_FOLDER = (
    "The image on screen is on a server. To work on it, save it on this computer first:\n"
    f"{menu_path('save fits')}"
)


class WindowDialogsMixin:
    """Opens the tool windows from the menus (each kept until it is closed).

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_open_dialogs``, ``_show_one``, ``tab_widget``
    """

    def _show_and_keep(self, dialog):
        """Show ``dialog``, a window of its own, and keep it until it is closed."""
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.destroyed.connect(
            lambda: (
                self._open_dialogs.remove(dialog)
                if dialog in self._open_dialogs
                else None
            )
        )
        self._open_dialogs.append(dialog)
        dialog.show()

    def _current_file(self):
        """The image file open in the current tab, or None."""
        current_tab = self.tab_widget.currentWidget()
        return current_tab.source_path() if current_tab else None

    def file_on_screen(self):
        """The image open in the current tab, for a window that works on it and on those
        of its folder, or None. Not the copy that the application keeps of one from a
        server: beside that are only those looked at so far, and what such a window wrote
        there would go with the cache."""
        image = self._current_file()
        away = bool(image) and (self.tab_widget.currentWidget()._is_remote_mode or in_own_cache(image))
        return None if away else image

    def _show_batch(self, tool, **how):
        """Show the window ``tool`` (a BatchWindow) with the image on screen and those of
        its folder: the one that is open, or a new one."""
        image = self.file_on_screen()
        note = NOT_IN_A_FOLDER if self._current_file() and not image else ""
        there = next((one for one in self._open_dialogs if isinstance(one, tool)), None)
        if there is not None:
            there.begin_with(image, **how)
        self._show_one(tool, lambda: tool(self, image, note=note, **how))

    def show_log_console(self):
        """What SolarViewer prints and logs, in one window for the whole run."""
        from ..log_console import LogConsole

        console = LogConsole.get_instance()
        console.open_log = self.show_log
        bring_forward(console)

    def show_metadata(self):
        current_tab = self.tab_widget.currentWidget()
        if not current_tab or not current_tab.imagename:
            say_image_needed(self)
            return

        try:
            metadata = run_in_background(
                self,
                f"Reading the header of {current_tab.shown_name()}…",
                get_image_metadata,
                current_tab.source_path(),
            )
            from ..dialogs import ImageInfoDialog

            # (what is shown may be the file converted, one plane of it, a difference)
            views = [VIEWS[view] for view in current_tab.converted_to() if view]
            what = [current_tab.plane_shown().label, current_tab.difference_title()]
            shown = [f"is {', '.join(filter(None, what))}"] if any(what) else []
            if views:
                shown.append(f"converted to {' and '.join(views)}")
            image = current_tab.source_path().rstrip("/")
            note = f"Shown {', '.join(shown)}: this is the file itself" if shown else ""
            same = image, format_metadata_text(metadata, image), note
            there = next((one for one in self._open_dialogs if isinstance(one, ImageInfoDialog) and one.shown == same), None)
            if there is not None:  # (of two files there are two, to be read side by side)
                bring_forward(there)
                return
            self._show_and_keep(ImageInfoDialog(self, metadata=metadata, imagename=image, note=note))
        except Cancelled:
            self.statusBar().showMessage("Cancelled")
        except Exception as e:
            show_error(
                self,
                "No image information",
                f"The header of {current_tab.shown_name()} could not be read.\n\n{reason(e)}",
                traceback.format_exc(),
            )

    def plane_on_screen(self):
        """The Plane (processing/planes.py) of the image in the current tab that is shown."""
        pane = self.tab_widget.currentWidget()
        return pane.plane_shown() if pane else None

    def show_phase_shift_dialog(self):
        """Show the window that moves the Sun of images to its place."""
        from ..dialogs import PhaseShiftDialog

        self._show_batch(PhaseShiftDialog, plane=self.plane_on_screen())

    def show_create_video_dialog(self, only=None, limits=None):
        """Show the dialog for creating videos from FITS files: the one that is
        open, which keeps its settings, or a new one. ``only``: the images of
        a folder (their paths) that the video is to be made of; ``limits``: the
        range they are all in here."""
        try:
            if getattr(self, "_video_dialog", None) is not None and self._video_dialog.isVisible():
                if not self._closing_after:  # (else it is about to close, and this window after it)
                    self._video_dialog.come_back()
            else:
                with busy("Opening Save video…", self):
                    from ..video.dialog import VideoCreationDialog

                    self._video_dialog = video = VideoCreationDialog(self, self._current_file())

                    def gone():
                        if self._video_dialog is video:
                            self._video_dialog = None

                    video.destroyed.connect(gone)
                    self._show_and_keep(video)
            if only:
                self._video_dialog.take_only(only, limits)
        except Exception:
            logger.exception("Could not open Save video")
            show_error(self, "Could not open Save video", OPEN_FAILED, traceback.format_exc())

    def show_noaa_events_viewer(self):
        """Show the window Solar activity."""
        try:
            from ..noaa_events import show_noaa_events_viewer

            # The date and time of the open image, if there is one
            current_tab = self.tab_widget.currentWidget()
            with busy("Reading the observation date…", self):
                when = current_tab._observation_datetime() if current_tab else None

            # Show the viewer
            self._noaa_events_viewer = show_noaa_events_viewer(self, when)

        except Exception:
            logger.exception("Could not open Solar activity")
            show_error(self, "Could not open Solar activity", OPEN_FAILED, traceback.format_exc())

    def show_convert_files(self, what=""):
        """The window that makes new files of the image on screen, or of those of its
        folder. ``what``: what is to be changed ("unit", "frame" or "format")."""
        try:
            from ..dialogs import ConvertFiles

            self._show_batch(ConvertFiles, what=what)
        except Exception:
            logger.exception("Could not open Convert files")
            show_error(self, "Could not open Convert files", OPEN_FAILED, traceback.format_exc())

    def show_radio_calculator(self):
        """The Solar radio calculator, beside the image: the one window of it."""
        from ..dialogs import RadioCalculatorDialog
        from ..ui.geometry import stand_beside

        def made():
            window = RadioCalculatorDialog(self)
            stand_beside(window, self)
            return window

        self._show_one(RadioCalculatorDialog, made)

    def show_time_series(self, page=None, region=None, quantity=None):
        """Light curves and more of the images of the folder, beside them: the one
        window of it. It shows the ``page`` of that name if there is one, or the light
        curve of that ``region`` alone (its key; "whole": of the whole image), in that
        ``quantity`` ("flux")."""
        try:
            with busy("Opening Light curves and spectra…", self):
                from ..analysis.window import PAGES, TimeSeriesWindow
            self._show_one(TimeSeriesWindow)
            found = next(one for one in self._open_dialogs if isinstance(one, TimeSeriesWindow))
            if page in [one.name for one in PAGES]:
                found.show_page_called(page)
            elif region is not None or quantity is not None:
                found.show_curve_of(region, quantity)
        except Exception:
            logger.exception("Could not open Light curves and spectra")
            show_error(self, "Could not open Light curves and spectra", OPEN_FAILED, traceback.format_exc())
