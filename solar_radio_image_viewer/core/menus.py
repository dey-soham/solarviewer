"""
The main window's menu bar, and opening images from it (Open, Open Recent).
"""

import logging
import os

from PyQt5.QtCore import QEvent, QObject, QSettings, Qt
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QAction, QApplication, QWidget

from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import ANNOTATION_NEEDED, ANNOTATIONS_NEEDED, IMAGE_NEEDED, REGION_NEEDED
from ..ui.qt_exit import before_qt_exit
from ..ui.styles import theme_manager

logger = logging.getLogger(__name__)

# The switches of the menus are kept in the settings, under these names
SCROLL_ZOOM = "view/scroll_zoom"
AUTO_PRESETS = "display/auto_presets"

# What a command can need, in the words said where it is missing, and whether
# a pane has it (all of them need an image too)
NEEDS = {
    IMAGE_NEEDED: lambda pane: pane.current_image_data is not None,
    # (one selected, and on the image)
    REGION_NEEDED: lambda pane: pane.selected_region is not None and bool(pane.current_roi),
    ANNOTATION_NEEDED: lambda pane: pane.annotating and pane.selected_annotation is not None,
    ANNOTATIONS_NEEDED: lambda pane: pane.annotation_count() > 0,
}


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
    """The tab keys of the main window, taken from the application's key
    presses before the widget with the keyboard has them. Not shortcuts: a
    desktop matches Ctrl+Shift+Tab against both Ctrl+Shift+Tab and
    Ctrl+Backtab, and a key that matches two shortcuts is ambiguous to Qt,
    which then does nothing."""

    def eventFilter(self, receiver, event):
        if event.type() == QEvent.KeyPress and isinstance(receiver, QWidget):
            step = tab_step(event.key(), event.modifiers())
            window = receiver.window() if step else None
            if isinstance(window, MenusMixin):
                window.step_tab(step)
                return True
        return False


_tab_keys = None  # the one on the application


def _drop_tab_keys():
    app = QApplication.instance()
    if _tab_keys is not None and app is not None:
        app.removeEventFilter(_tab_keys)


class MenusMixin:
    """Builds the menu bar and opens images chosen from the File menu.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_add_preset_actions``, ``_launch_pipeline_tool``, ``_on_theme_changed``,
    ``_open_preferences_dialog``, ``_toggle_fullscreen``,
    ``_update_cache_menu_item``, ``_update_theme_action_text``,
    ``add_new_tab``, ``close_current_tab``, ``disconnect_remote``,
    ``export_as_casa_image``, ``export_as_fits``, ``export_as_hpc_fits``,
    ``export_casa_region``, ``export_data``, ``fit_2d_gaussian``,
    ``handle_add_tab``, ``launch_data_downloader_gui``,
    ``launch_radio_data_downloader_gui``, ``open_helioviewer_browser``,
    ``save_sub_image``, ``save_tb_map_as_fits``, ``setup_annotate_menu``,
    ``show_about_dialog``, ``show_cache_manager``,
    ``show_coordinate_transformation_dialog``,
    ``show_create_video_dialog``, ``show_format_conversion_dialog``,
    ``show_keyboard_shortcuts``, ``show_log_console``, ``show_metadata``,
    ``show_noaa_events_viewer``, ``show_phase_shift_dialog``,
    ``show_remote_connection_dialog``, ``show_remote_file_browser``,
    ``show_unit_conversion_dialog``, ``show_update_dialog``, ``tab_widget``,
    ``toggle_theme``
    """

    def create_menus(self):
        """File · View · Image · Tools · Download · Apps · Help."""
        self._commands = {}  # what an action needs, and its own status tip
        self.switches = {}  # the actions of the menus' switches, by their settings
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
        global _tab_keys
        if _tab_keys is None:
            _tab_keys = TabKeys()
            QApplication.instance().installEventFilter(_tab_keys)
            # Destroying the windows at exit must not run it (see qt_exit)
            before_qt_exit(_drop_tab_keys)

    def step_tab(self, step):
        """Show the tab ``step`` places on (1: the next, -1: the one
        before), round from one end to the other."""
        count = self.tab_widget.count()
        if count > 1:
            self.tab_widget.setCurrentIndex((self.tab_widget.currentIndex() + step) % count)

    def _action(self, menu, text, slot, tip, shortcut=None, needs=None):
        """Add an action to ``menu``; ``shortcut`` is a key or a list of
        them; ``needs``, one of NEEDS, what it does not work without."""
        act = QAction(text, self)
        if shortcut:
            if isinstance(shortcut, (list, tuple)):
                act.setShortcuts(list(shortcut))
            else:
                act.setShortcut(shortcut)
        act.setStatusTip(tip)
        act.triggered.connect(slot)
        menu.addAction(act)
        if needs:
            self.needs(act, needs)
        return act

    def _switch(self, menu, text, setting, tip):
        """Add a switch to ``menu``, on at first, kept in the settings as
        ``setting``. Preferences has it too, in the same words."""
        act = QAction(text, self, checkable=True)
        act.setChecked(QSettings("SolarViewer", "SolarViewer").value(setting, True, type=bool))
        act.toggled.connect(lambda on: QSettings("SolarViewer", "SolarViewer").setValue(setting, on))
        act.setStatusTip(tip)
        menu.addAction(act)
        self.switches[setting] = act
        return act

    def needs(self, action, what):
        """``action`` is greyed, and says so, while the active pane lacks
        ``what`` (one of NEEDS)."""
        self._commands[action] = (what, action.statusTip())
        # (a menu passes over its greyed entries, so the status bar does not
        # say their tip: a tooltip does. The other entries have none.)
        for menu in action.associatedWidgets():
            menu.setToolTipsVisible(True)

    def refresh_commands(self):
        """Offer the commands that have what they need in the active pane;
        the others are greyed, and say what is missing in the place of what
        they do. Called when the tab, the pane, its image or its region
        changes."""
        pane = self.tab_widget.currentWidget()
        if pane is None or not NEEDS[IMAGE_NEEDED](pane):
            missing = dict.fromkeys(NEEDS, IMAGE_NEEDED)
        else:
            missing = {what: "" if has(pane) else what for what, has in NEEDS.items()}
        for action, (what, tip) in self._commands.items():
            action.setEnabled(not missing[what])
            action.setStatusTip(missing[what] or tip)
            action.setToolTip(missing[what])

    def explain_shortcut(self, event):
        """Qt passes the key of a greyed command on as any other: say in the
        status bar what the command needs. Whether it was one."""
        pressed = QKeySequence(int(event.modifiers()) | event.key())
        for action in self._commands:
            if not action.isEnabled() and pressed in action.shortcuts():
                self.statusBar().showMessage(action.statusTip(), 8000)
                return True
        return False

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

        menu.addSeparator()
        self._action(menu, "New tab", self.handle_add_tab, "An empty tab, for another image", "Ctrl+N")
        self._action(menu, "Close tab", self.close_current_tab, "Close this tab and what it shows", "Ctrl+W")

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
            "View and manage cached data (remote files, solar activity, etc.)")
        menu.aboutToShow.connect(self._update_cache_menu_item)

        menu.addSeparator()
        # Ctrl+S saves, as in most applications; Ctrl+E as before
        self._action(menu, "Export figure…", self.export_data,
                     "Save the figure as an image (PNG, PDF, SVG…)", ["Ctrl+S", "Ctrl+E"], IMAGE_NEEDED)
        export = menu.addMenu("Export image as")
        self.needs(export.menuAction(), IMAGE_NEEDED)
        self._action(export, "FITS…", self.export_as_fits,
                     "Save the image's data as a FITS file", "Ctrl+Shift+F", IMAGE_NEEDED)
        self._action(export, "CASA image…", self.export_as_casa_image,
                     "Save the image's data as a CASA image", needs=IMAGE_NEEDED)
        self._action(export, "Helioprojective FITS…", self.export_as_hpc_fits,
                     "Save the image in helioprojective coordinates as FITS", "Ctrl+H", IMAGE_NEEDED)
        self._action(export, "Brightness temperature FITS…", self.save_tb_map_as_fits,
                     "Convert the image to brightness temperature (K) and save it as FITS",
                     needs=IMAGE_NEEDED)

        menu.addSeparator()
        self._action(menu, "Preferences…", self._open_preferences_dialog,
                     "The theme and the UI scale, how images open, and what is looked for at the start",
                     "Ctrl+,")
        menu.addSeparator()
        self._action(menu, "Exit", self.close, "Quit SolarViewer, and close its windows", "Ctrl+Q")

    def _create_view_menu(self, menubar):
        """View: theme, fullscreen, scroll zoom, log console."""
        menu = menubar.addMenu("&View")
        self.theme_action = self._action(
            menu, "Switch to light mode", self.toggle_theme,
            "Change the theme of SolarViewer and of the windows opened from it", "Ctrl+D")
        self.fullscreen_action = self._action(
            menu, "Toggle fullscreen", self._toggle_fullscreen,
            "Give this window the whole screen, or take it back", "F11")
        self.scroll_zoom_action = self._switch(
            menu, "Scroll to zoom", SCROLL_ZOOM,
            "Zoom the image with the mouse wheel, or by scrolling or pinching on a trackpad")
        menu.addSeparator()
        self.log_console_action = self._action(
            menu, "Log console", self.show_log_console,
            "What SolarViewer prints and logs, as it comes, and where its log file is", "Ctrl+L")

        self._update_theme_action_text()
        theme_manager.register_callback(self._on_theme_changed)

    def _create_image_menu(self, menubar):
        """Image: what works on the image in the current tab: its details,
        display presets, annotations, fits and the selected region."""
        menu = menubar.addMenu("&Image")
        self._action(menu, "Image metadata…", self.show_metadata,
                     "The current image's header and details", "Ctrl+M", IMAGE_NEEDED)

        menu.addSeparator()
        # Presets: entries come from core/presets.py
        presets = menu.addMenu("Display presets")
        self.auto_preset_act = self._switch(
            presets, "Auto-apply instrument presets", AUTO_PRESETS,
            "Open images of known instruments (AIA, HMI, LASCO…) with their usual colormap and range")
        presets.addSeparator()
        self._add_preset_actions(presets)

        # The Annotate tool's commands (tools/annotations.py)
        annotate = menu.addMenu("Annotate")
        self.needs(annotate.menuAction(), IMAGE_NEEDED)
        self.setup_annotate_menu(annotate)

        menu.addSeparator()
        self._action(menu, "Fit 2D Gaussian", self.fit_2d_gaussian,
                     "Fit a 2D Gaussian to the selected region", "Ctrl+G", REGION_NEEDED)

        menu.addSeparator()
        self._action(menu, "Export region as sub-image…", self.save_sub_image,
                     "Save the selected region as a new CASA image", "Ctrl+Shift+S", REGION_NEEDED)
        self._action(menu, "Export region as CASA region…", self.export_casa_region,
                     "Save the selected region as a CASA region file", "Ctrl+R", REGION_NEEDED)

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
                     "Solar images of SDO, SOHO, STEREO and more over a time range, from Helioviewer")
        menu.addSeparator()
        self._action(menu, "Dynamic spectrum viewer",
                     lambda: self._launch_pipeline_tool("dynamic_spectrum_viewer"),
                     "Look at dynamic spectra (FITS files), clean them and measure bursts")
        self._action(menu, "Create dynamic spectra…",
                     lambda: self._launch_pipeline_tool("create_dynamic_spectra"),
                     "Make a dynamic spectrum (FITS) from Measurement Sets, here or on a server")
        self._action(menu, "Calibration table visualizer",
                     lambda: self._launch_pipeline_tool("caltable_visualizer"),
                     "Visualize bandpass, selfcal, and crossphase calibration tables")
        self._action(menu, "Log viewer",
                     lambda: self._launch_pipeline_tool("log_viewer"),
                     "View and filter pipeline log files")

    def _create_help_menu(self, menubar):
        """Help: shortcuts, updates, about."""
        menu = menubar.addMenu("&Help")
        self._action(menu, "Keyboard shortcuts", self.show_keyboard_shortcuts,
                     "Every key and mouse gesture of this window, with a field to find one", "F1")
        self._action(menu, "Check for updates…", self.show_update_dialog,
                     "See whether there is a newer version, and install it")
        menu.addSeparator()
        self._action(menu, "About SolarViewer", self.show_about_dialog,
                     "Its version, what it runs on, and where to report a problem")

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
        from ..ui.recent_files import last_image_folder

        path, _ = QFileDialog.getOpenFileName(
            self, "Open dynamic spectrum", last_image_folder(), SPECTRUM_FILTER
        )
        if path:
            self.open_path(path)

    def _fill_recent_menu(self):
        """File > Open Recent: the images opened lately, newest first."""
        from ..ui.recent_files import clear_recent_images, recent_images

        menu = self.recent_menu
        menu.clear()
        paths = recent_images()
        for path in paths:
            name = os.path.basename(path.rstrip("/")) or path
            action = menu.addAction(name)
            action.setToolTip(path)
            action.setStatusTip(path)
            action.triggered.connect(lambda _=False, p=path: self.open_recent_image(p))
        if not paths:
            menu.addAction("No recent images").setEnabled(False)
            return
        menu.addSeparator()
        menu.addAction("Clear list").triggered.connect(clear_recent_images)

    def open_recent_image(self, path):
        """Open ``path`` where it belongs (File > Open Recent)."""
        return self.open_path(path)

    def open_path(self, path, tab=None):
        """Open the local ``path`` where it belongs: a dynamic spectrum in
        the Dynamic Spectrum Viewer, an image in ``tab``, else in the current
        tab (in a new one if that shows an image from a server). Every way
        of opening a file comes through here. Returns whether it loaded
        (None if the user cancelled), as ``open_image_path``."""
        from ..processing.fits_io import SPECTRUM, fits_kind

        # Reads the file's headers, however slow the disk or long the file
        name = os.path.basename(path.rstrip("/"))
        try:
            kind = run_in_thread(self, f"Opening {name}…", fits_kind, path)
        except Cancelled:
            self.statusBar().showMessage("Cancelled")
            return None
        if kind == SPECTRUM:
            return self.open_spectrum(path)
        if tab is None:
            tab = self.tab_widget.currentWidget()
            if tab is None or getattr(tab, "_is_remote_mode", False):
                tab = self.add_new_tab(os.path.basename(path.rstrip("/")))
        return tab.open_image_path(path)
