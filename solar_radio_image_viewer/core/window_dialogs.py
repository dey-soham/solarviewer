"""
Opening the main window's tool windows: batch conversions, phase shift,
Create Video, the solar events viewer, image information and the log.
"""

import logging
import traceback

from PyQt5.QtCore import Qt

from ..processing.metadata import get_image_metadata
from ..processing.workers import reason
from ..ui.background import Cancelled, run_in_background
from ..ui.busy import busy
from ..ui.errors import OPEN_FAILED, say_image_needed, show_error
from ..ui.recent_files import in_own_cache
from .info_page import VIEWS

logger = logging.getLogger(__name__)

NOT_IN_A_FOLDER = (
    "The image on screen is from a server, not in a folder of this computer. "
    "Export it as FITS to work on it, or choose other images."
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

    def _show_batch(self, tool, **how):
        """Open the batch ``tool`` (a BatchWindow), which starts with the image
        on screen and its folder. Not with the copy the application keeps of
        one from a server: beside that are only those looked at so far, and
        what the tool wrote there would go with the cache."""
        image = self._current_file()
        away = bool(image) and (self.tab_widget.currentWidget()._is_remote_mode or in_own_cache(image))
        dialog = tool(self, None if away else image, **how)
        if away:
            dialog.start_note = NOT_IN_A_FOLDER
            dialog.update_summary()
        self._show_and_keep(dialog)

    def show_log_console(self):
        """What SolarViewer prints and logs, in one window for the whole run."""
        from ..log_console import LogConsole

        console = LogConsole.get_instance()
        if console.isMinimized():
            console.showNormal()
        console.show()
        console.raise_()
        console.activateWindow()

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
            dialog = ImageInfoDialog(
                self,
                metadata=metadata,
                imagename=current_tab.source_path().rstrip("/"),
                note=f"Shown {', '.join(shown)}: this is the file itself" if shown else "",
            )
            self._show_and_keep(dialog)
        except Cancelled:
            self.statusBar().showMessage("Cancelled")
        except Exception as e:
            show_error(
                self,
                "No image information",
                f"The header of {current_tab.shown_name()} could not be read.\n\n{reason(e)}",
                traceback.format_exc(),
            )

    def show_phase_shift_dialog(self, batch_mode=False):
        """Show the dialog for moving the Sun of images to its true position"""
        from ..dialogs import PhaseShiftDialog

        pane = self.tab_widget.currentWidget()
        self._show_batch(PhaseShiftDialog, batch_mode=batch_mode, plane=pane.plane_shown() if pane else None)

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
        """Show the NOAA Solar Events Viewer."""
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

    def show_unit_conversion_dialog(self):
        """Show the dialog for batch unit conversion"""
        try:
            from ..dialogs import UnitConversionDialog

            self._show_batch(UnitConversionDialog)
        except Exception:
            logger.exception("Could not open Convert units")
            show_error(self, "Could not open Convert units", OPEN_FAILED, traceback.format_exc())

    def show_radio_calculator(self):
        """The Solar radio calculator, beside the image: the one window of it."""
        from ..dialogs import RadioCalculatorDialog

        self._show_one(RadioCalculatorDialog)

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

    def show_format_conversion_dialog(self):
        """Show the dialog for batch format conversion (CASA \u2194 FITS)"""
        try:
            from ..dialogs import FormatConversionDialog

            self._show_batch(FormatConversionDialog)
        except Exception:
            logger.exception("Could not open Convert image format")
            show_error(self, "Could not open Convert image format", OPEN_FAILED, traceback.format_exc())

    def show_coordinate_transformation_dialog(self):
        """Show the dialog for batch coordinate transformation"""
        try:
            from ..dialogs import CoordinateTransformationDialog

            self._show_batch(CoordinateTransformationDialog)
        except Exception:
            logger.exception("Could not open Transform coordinates")
            show_error(self, "Could not open Transform coordinates", OPEN_FAILED, traceback.format_exc())
