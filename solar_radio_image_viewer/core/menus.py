"""
The main window's menu bar, and opening images from it (Open, Open Recent).
"""

import logging
import os

from PyQt5.QtCore import QEvent, QObject, Qt
from PyQt5.QtWidgets import QAction, QApplication, QMessageBox, QWidget
from ..processing.fits_io import IMAGE, SPECTRUM
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import busy
from ..ui.errors import show_error
from ..ui.recent_files import (
    clear_recent_images,
    forget_image,
    last_image_folder,
    recent_images,
    told_apart,
)
from ..ui.styles import (
    theme_manager,
)
from .file_navigation import what_to_open

logger = logging.getLogger(__name__)

# Opened at once, more files than this are asked about first. Of those that
# do not open, this many are said in the window: it has to fit the screen
MANY_FILES = 12
SAID_AT_ONCE = 6


def tab_step(key, modifiers):
    """The tabs a key press moves on: 1 for Ctrl+Tab or Ctrl+PgDown, -1 for
    Ctrl+Shift+Tab or Ctrl+PgUp, else 0. Ctrl+Shift+Tab comes as Tab or as
    Backtab, with Shift or without, as the system sends it."""
    if not modifiers & Qt.ControlModifier or modifiers & (Qt.AltModifier | Qt.MetaModifier):
        return 0
    if key == Qt.Key_Tab:
        return -1 if modifiers & Qt.ShiftModifier else 1
    return {Qt.Key_Backtab: -1, Qt.Key_PageDown: 1, Qt.Key_PageUp: -1}.get(key, 0)


class TabKeys(QObject):
    """The tab keys of ``window``, taken from its key presses before the
    widget with the keyboard has them. Not shortcuts: a desktop matches
    Ctrl+Shift+Tab against both Ctrl+Shift+Tab and Ctrl+Backtab, and a key
    that matches two shortcuts is ambiguous to Qt, which then does nothing."""

    def __init__(self, window):
        super().__init__(window)
        self._window = window

    def eventFilter(self, receiver, event):
        if event.type() == QEvent.KeyPress and isinstance(receiver, QWidget):
            step = tab_step(event.key(), event.modifiers())
            if step and receiver.window() is self._window:
                self._window.step_tab(step)
                return True
        return False


class MenusMixin:
    """Builds the menu bar and opens images chosen from the File menu.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_add_preset_actions``, ``_add_radial_filter_menu``, ``_launch_pipeline_tool``, ``_on_theme_changed``,
    ``_open_preferences_dialog``, ``_toggle_fullscreen``,
    ``_update_cache_menu_item``, ``_update_theme_action_text``,
    ``add_new_tab``, ``close_current_tab``, ``close_tab``, ``disconnect_remote``,
    ``export_as_casa_image``, ``export_as_fits``, ``export_as_hpc_fits``,
    ``export_casa_region``, ``export_data``, ``fit_2d_gaussian``,
    ``handle_add_tab``, ``launch_data_downloader_gui``,
    ``launch_radio_data_downloader_gui``, ``open_helioviewer_browser``,
    ``open_spectrum``,
    ``save_sub_image``, ``save_tb_map_as_fits``, ``show_about_dialog``,
    ``setup_annotate_menu``,
    ``show_cache_manager``, ``show_coordinate_transformation_dialog``,
    ``show_create_video_dialog``, ``show_format_conversion_dialog``,
    ``show_keyboard_shortcuts``, ``show_log_console``, ``show_metadata``,
    ``show_noaa_events_viewer``, ``show_phase_shift_dialog``,
    ``show_remote_connection_dialog``, ``show_remote_file_browser``,
    ``show_unit_conversion_dialog``, ``show_update_dialog``, ``tab_widget``,
    ``tabs``, ``toggle_theme``
    """

    def create_menus(self):
        """File · View · Image · Tools · Download · Apps · Help."""
        menubar = self.menuBar()
        self._create_file_menu(menubar)
        self._create_view_menu(menubar)
        self._create_image_menu(menubar)
        self._create_tools_menu(menubar)
        self._create_download_menu(menubar)
        self._create_apps_menu(menubar)
        self._create_help_menu(menubar)
        self._create_tab_keys()

    def _create_tab_keys(self):
        """Ctrl+Tab and Ctrl+Shift+Tab (or Ctrl+PgDown and Ctrl+PgUp) step
        through the image tabs, from the last round to the first. The tabs
        are a strip and a stack of pages (DocumentTabs), not a QTabWidget,
        which would do this by itself (TabKeys)."""
        QApplication.instance().installEventFilter(TabKeys(self))

    def step_tab(self, step):
        """Show the tab ``step`` places on (1: the next, -1: the one
        before), round from one end to the other."""
        count = self.tab_widget.count()
        if count > 1:
            self.tab_widget.setCurrentIndex((self.tab_widget.currentIndex() + step) % count)

    def _action(self, menu, text, slot, tip, shortcut=None):
        """Add an action to ``menu``; ``shortcut`` is a key or a list of them."""
        act = QAction(text, self)
        if shortcut:
            if isinstance(shortcut, (list, tuple)):
                act.setShortcuts(list(shortcut))
            else:
                act.setShortcut(shortcut)
        act.setStatusTip(tip)
        act.triggered.connect(slot)
        menu.addAction(act)
        return act

    def _create_file_menu(self, menubar):
        """File: open, tabs, remote server, export, preferences, quit."""
        menu = menubar.addMenu("&File")
        # Ctrl+Shift+O opened FITS files when they had their own item
        self._action(menu, "Open image…", self.open_image,
                     "Open a FITS file or CASA image (a dynamic spectrum opens in its viewer)",
                     ["Ctrl+O", "Ctrl+Shift+O"])
        # The same opening, under a name that says spectra are welcome
        self._action(menu, "Open dynamic spectrum…", self.open_dynamic_spectrum,
                     "Open a dynamic spectrum FITS file in the dynamic spectrum viewer")
        self.recent_menu = menu.addMenu("Open recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        self.recent_menu.setToolTipsVisible(True)  # (the whole paths)

        menu.addSeparator()
        self._action(menu, "New tab", self.handle_add_tab, "Open a new image tab", "Ctrl+N")
        self._action(menu, "Close tab", self.close_current_tab, "Close the current tab", "Ctrl+W")

        menu.addSeparator()
        remote = menu.addMenu("Remote server")
        self.connect_remote_act = self._action(
            remote, "Connect…", self.show_remote_connection_dialog,
            "Connect to a remote server via SSH", "Ctrl+Shift+R")
        self.browse_remote_act = self._action(
            remote, "Open remote image…", self.show_remote_file_browser,
            "Open a FITS file or CASA image from the connected server")
        self.browse_remote_act.setVisible(False)  # until connected
        self.disconnect_remote_act = self._action(
            remote, "Disconnect", self.disconnect_remote, "Disconnect from the remote server")
        self.disconnect_remote_act.setVisible(False)  # until connected
        self.clear_cache_act = self._action(
            menu, "Manage cache…", self.show_cache_manager,
            "View and manage cached data (remote files, NOAA events, etc.)")
        menu.aboutToShow.connect(self._update_cache_menu_item)

        menu.addSeparator()
        # Ctrl+S saves, as in most applications; Ctrl+E as before
        self._action(menu, "Export figure…", self.export_data,
                     "Save the figure as an image (PNG, PDF, SVG…)", ["Ctrl+S", "Ctrl+E"])
        export = menu.addMenu("Export image as")
        self._action(export, "FITS…", self.export_as_fits,
                     "Save the image's data as a FITS file", "Ctrl+Shift+F")
        self._action(export, "CASA image…", self.export_as_casa_image,
                     "Save the image's data as a CASA image")
        self._action(export, "Helioprojective FITS…", self.export_as_hpc_fits,
                     "Save the image in helioprojective coordinates as FITS", "Ctrl+H")
        self._action(export, "Brightness temperature FITS…", self.save_tb_map_as_fits,
                     "Convert the image to brightness temperature (K) and save it as FITS")

        menu.addSeparator()
        self._action(menu, "Preferences…", self._open_preferences_dialog,
                     "Application preferences (UI scale, etc.)", "Ctrl+,")
        menu.addSeparator()
        self._action(menu, "Exit", self.close, "Exit the application", "Ctrl+Q")

    def _create_view_menu(self, menubar):
        """View: theme, fullscreen, scroll zoom, log console."""
        menu = menubar.addMenu("&View")
        self.theme_action = self._action(
            menu, "Switch to light mode", self.toggle_theme,
            "Toggle between dark and light themes", "Ctrl+D")
        self.fullscreen_action = self._action(
            menu, "Toggle fullscreen", self._toggle_fullscreen, "Toggle fullscreen mode", "F11")
        self.scroll_zoom_action = QAction("Interactive scroll zoom", self, checkable=True)
        self.scroll_zoom_action.setChecked(True)
        self.scroll_zoom_action.setStatusTip("Enable/disable zooming with the mouse wheel")
        menu.addAction(self.scroll_zoom_action)
        menu.addSeparator()
        self.log_console_action = self._action(
            menu, "Log console", self.show_log_console, "Show the application's log", "Ctrl+L")

        self._update_theme_action_text()
        theme_manager.register_callback(self._on_theme_changed)

    def _create_image_menu(self, menubar):
        """Image: what works on the image in the current tab: its details,
        display presets and filter, annotations, fits and the selected
        region."""
        menu = menubar.addMenu("&Image")
        self._action(menu, "Image metadata…", self.show_metadata,
                     "The current image's header and details", "Ctrl+M")

        menu.addSeparator()
        # Presets: entries come from core/presets.py
        presets = menu.addMenu("Display presets")
        self.auto_preset_act = QAction("Auto-apply instrument presets", self, checkable=True)
        self.auto_preset_act.setChecked(True)
        self.auto_preset_act.setStatusTip(
            "Automatically apply colormaps and limits for known instruments (AIA, LASCO, etc.)"
        )
        presets.addAction(self.auto_preset_act)
        presets.addSeparator()
        self._add_preset_actions(presets)
        self._add_radial_filter_menu(menu)

        # The Annotate tool's commands (tools/annotations.py)
        self.setup_annotate_menu(menu.addMenu("Annotate"))

        menu.addSeparator()
        self._action(menu, "Fit 2D Gaussian", self.fit_2d_gaussian,
                     "Fit a 2D Gaussian to the selected region", "Ctrl+G")

        menu.addSeparator()
        self._action(menu, "Export region as sub-image…", self.save_sub_image,
                     "Save the selected region as a new CASA image", "Ctrl+Shift+S")
        self._action(menu, "Export region as CASA region…", self.export_casa_region,
                     "Save the selected region as a CASA region file", "Ctrl+R")

    def _create_tools_menu(self, menubar):
        """Tools: making new images from images, one or a folder of them."""
        menu = menubar.addMenu("&Tools")
        self._action(menu, "Solar phase center shift…", self.show_phase_shift_dialog,
                     "Move an image, or a folder of images, to the true solar center", "Ctrl+P")
        self._action(menu, "Transform coordinates…", self.show_coordinate_transformation_dialog,
                     "Convert images between RA/Dec and helioprojective coordinates")
        self._action(menu, "Convert units…", self.show_unit_conversion_dialog,
                     "Convert images between flux density (Jy/beam) and brightness temperature (K)")
        self._action(menu, "Convert image format…", self.show_format_conversion_dialog,
                     "Convert images between CASA image and FITS")
        menu.addSeparator()
        self._action(menu, "Create video…", self.show_create_video_dialog,
                     "Make a video from a sequence of images")
        return menu

    def _create_download_menu(self, menubar):
        """Download: data from the archives."""
        menu = menubar.addMenu("&Download")
        self._action(menu, "Solar data…", self.launch_data_downloader_gui,
                     "Download solar images (SDO, SOHO, STEREO, GOES, IRIS) and prepare them")
        self._action(menu, "Radio spectra…", self.launch_radio_data_downloader_gui,
                     "Download radio spectra (RSTN, e-CALLISTO, OVRO-LWA, Wind, STEREO, Parker Solar Probe, Solar Orbiter) as FITS")

    def _create_apps_menu(self, menubar):
        """Apps: the other windows SolarViewer ships."""
        menu = menubar.addMenu("&Apps")
        self._action(menu, "Solar activity viewer", self.show_noaa_events_viewer,
                     "Flares, active regions and other solar activity of a day")
        self._action(menu, "Helioviewer browser", self.open_helioviewer_browser,
                     "Browse solar images from Helioviewer")
        menu.addSeparator()
        self._action(menu, "Dynamic spectrum viewer",
                     lambda: self._launch_pipeline_tool("dynamic_spectrum_viewer", "Dynamic Spectrum Viewer"),
                     "View and clean dynamic spectra FITS files")
        self._action(menu, "Create dynamic spectra…",
                     lambda: self._launch_pipeline_tool("create_dynamic_spectra", "Dynamic Spectra Creator"),
                     "Create dynamic spectra FITS from MS files")
        self._action(menu, "Calibration table visualizer",
                     lambda: self._launch_pipeline_tool("caltable_visualizer", "Calibration Table Visualizer"),
                     "Visualize bandpass, selfcal, and crossphase calibration tables")
        self._action(menu, "Log viewer",
                     lambda: self._launch_pipeline_tool("log_viewer", "Log Viewer"),
                     "View and filter pipeline log files")

    def _create_help_menu(self, menubar):
        """Help: shortcuts, updates, about."""
        menu = menubar.addMenu("&Help")
        self._action(menu, "Keyboard shortcuts", self.show_keyboard_shortcuts,
                     "Show keyboard shortcuts", "F1")
        self._action(menu, "Check for updates…", self.show_update_dialog,
                     "Check for application updates")
        menu.addSeparator()
        self._action(menu, "About SolarViewer", self.show_about_dialog,
                     "Show information about this application")

    def open_image(self):
        """Open a FITS file or CASA image in the current tab (File menu)."""
        current_tab = self.tab_widget.currentWidget()
        if current_tab:
            current_tab.select_file_or_directory()

    def open_dynamic_spectrum(self):
        """File > Open Dynamic Spectrum: choose a FITS file, opened where it
        belongs (a spectrum in the Dynamic Spectrum Viewer)."""
        from PyQt5.QtWidgets import QFileDialog

        from ..ui.open_image import SPECTRUM_FILTER

        path, _ = QFileDialog.getOpenFileName(
            self, "Open dynamic spectrum", last_image_folder(), SPECTRUM_FILTER
        )
        if path:
            self.open_path(path)

    def _fill_recent_menu(self):
        """File > Open Recent: the images opened lately, newest first."""
        menu = self.recent_menu
        menu.clear()
        paths = recent_images()
        width = 60 * menu.fontMetrics().averageCharWidth()
        for path, (name, folder) in zip(paths, told_apart(paths)):
            name = menu.fontMetrics().elidedText(name, Qt.ElideMiddle, width)
            text = f"{name} — {folder}" if folder else name
            action = menu.addAction(text.replace("&", "&&"))
            action.setToolTip(path)
            action.setStatusTip(path)
            action.triggered.connect(lambda _=False, p=path: self.open_recent_image(p))
        if not paths:
            menu.addAction("No recent images").setEnabled(False)
            return
        menu.addSeparator()
        clear = menu.addAction("Clear list")
        clear.setToolTip("Forget these files; the files themselves stay")
        clear.triggered.connect(clear_recent_images)

    def open_recent_image(self, path):
        """Open ``path`` where it belongs (File > Open Recent)."""
        return self.open_path(path)

    def open_path(self, path, tab=None):
        """Open the local ``path`` where it belongs: a dynamic spectrum in
        the Dynamic Spectrum Viewer, an image, or the first one of a folder,
        in ``tab``, else in the current tab (in a new one if that shows an
        image from a server). Every way of opening a file comes through here
        or ``open_paths``. Returns whether it loaded (None if the user
        cancelled), as ``open_image_path``."""
        kind, found = self._look_into(path)
        if kind != IMAGE:
            return self._open_no_image(kind, found, tab.batch_refused if tab is not None else None)
        if tab is None:
            tab = self.tab_widget.currentWidget()
            if tab is None or getattr(tab, "_is_remote_mode", False):
                tab = self.add_new_tab(os.path.basename(found.rstrip("/")))
        return tab.open_image_path(found)

    def open_paths(self, paths):
        """Open each of ``paths`` (dropped on the window, or named on the
        command line) where it belongs, as ``open_path``, but the first image
        in the current tab only if that is empty, and the others each in a
        tab of its own. Many are asked about first. Cancel leaves the rest
        unopened. What did not open is said at the end, in one window."""
        total = len(paths)
        every = total <= MANY_FILES or self._ask_about_many(total)
        if every is None:
            return
        refused = []  # why each that did not open did not, and its details
        with busy(f"Opening {total} files…" if every and total > 1 else "Opening the file…", self):
            for number, path in enumerate(paths, 1):
                kind, found = self._look_into(path)
                if kind == IMAGE:
                    several = ((number, total), refused) if every and total > 1 else (None, None)
                    opened = self._open_in_own_tab(found, *several)
                else:
                    opened = self._open_no_image(kind, found, refused)
                if opened is None:  # the user cancelled: the rest too
                    if every and total > number:
                        self.statusBar().showMessage(f"Cancelled: {total - number} more not opened", 8000)
                    break
                if opened and not every:
                    break
        if refused:
            self.say_unopened(refused, total)

    def _ask_about_many(self, count):
        """Whether to open all of ``count`` files (True), or the first image
        alone (False); None if the user cancelled."""
        title = f"Open {count} files?"
        box = QMessageBox(QMessageBox.Question, title, title, parent=self)
        box.setInformativeText(
            "Each image opens in a tab of its own and stays in memory. With the first "
            "one open, the keys ] and [ step through the others in its folder."
        )
        every = box.addButton(f"Open all {count}", QMessageBox.ActionRole)
        first = box.addButton("Open the first", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(first)
        for button in (every, first):  # (a box as narrow as its text would cut theirs)
            button.ensurePolished()
            button.setMinimumWidth(button.sizeHint().width())
        box.exec_()
        chosen = box.clickedButton()
        return True if chosen is every else False if chosen is first else None

    def _look_into(self, path):
        """What opening ``path`` means (file_navigation.what_to_open): reads
        its headers, however slow the disk. (None, None) if the user
        cancelled."""
        name = os.path.basename(path.rstrip("/")) or path
        try:
            kind, found = run_in_thread(self, f"Opening {name}…", what_to_open, path)
        except Cancelled:
            return None, None
        if kind is None:
            forget_image(path)
        return kind, found

    def _open_no_image(self, kind, found, refused=None):
        """The rest of ``open_path`` for what _look_into found no image in.
        Of one of several, ``refused`` takes why there is nothing to open."""
        if kind == SPECTRUM:
            return self.open_spectrum(found)
        if found is None:
            self.statusBar().showMessage("Cancelled")
            return None
        if refused is None:
            self.say_unopened([(found, None)])
        else:
            refused.append((found, None))
        return False

    def say_unopened(self, refused, total=1):
        """Why some of the ``total`` paths did not open: ``refused`` has the
        reason of each, and its details or None."""
        title = "Nothing to open" if total == 1 else f"Could not open {len(refused)} of {total} files"
        reasons = [reason for reason, _ in refused]
        self.statusBar().showMessage(reasons[0] if total == 1 else title)
        message = "\n\n".join(reasons[:SAID_AT_ONCE])
        if len(reasons) > SAID_AT_ONCE:
            message += f"\n\nThe details list all {len(reasons)}."
            in_details = refused
        else:
            in_details = [(reason, details) for reason, details in refused if details]
        show_error(self, title, message, "\n\n".join("\n".join(filter(None, item)) for item in in_details))

    def _open_in_own_tab(self, path, position, refused):
        """Open the image ``path`` in the current tab if that is empty, else
        in a new one, which goes again if the image does not load. Where it
        is one of several: ``position`` (n, of), and ``refused``, the list
        that takes why it does not open."""
        before = self.tab_widget.currentPage()
        tab = self.tab_widget.currentWidget()
        added = tab is None or bool(tab.imagename)
        if added:
            tab = self.add_new_tab(os.path.basename(path.rstrip("/")))
        tab.batch_position, tab.batch_refused = position, refused
        try:
            shown = tab.open_image_path(path)
        finally:
            tab.batch_position = tab.batch_refused = None
        if added and not shown and tab.page in self.tabs:
            self.close_tab(self.tabs.index(tab.page))
            if before in self.tabs:
                self.tab_widget.setCurrentWidget(before)
        return shown
