"""
The main window's menu bar, and opening images from it (Open, Open Recent).
"""

import logging
import os

from PyQt5.QtCore import QEvent, QObject, QSettings, Qt
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QAction, QApplication, QMessageBox, QWidget

from ..processing.fits_io import IMAGE, SPECTRUM
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import busy
from ..ui.errors import (
    ANNOTATION_NEEDED,
    ANNOTATIONS_NEEDED,
    COMPOSITE_NEEDED,
    CUBE_NEEDED,
    FREQUENCIES_NEEDED,
    IMAGE_NEEDED,
    IN_KELVIN,
    IN_SOLAR_XY,
    ITSELF_NEEDED,
    NOT_ON_SERVER,
    ONE_IMAGE_NEEDED,
    REGION_NEEDED,
    REGIONS_NEEDED,
    SELECTION_NEEDED,
    SERIES_NEEDED,
    show_error,
)
from ..ui.file_facts import Facts, day_text, facts_of, joined
from ..ui.qt_exit import before_qt_exit
from ..ui.recent_files import (
    ask_disk,
    clear_recent_images,
    forget_image,
    last_image_folder,
    recent_images,
    told_apart,
)
from ..ui.styles import theme_manager
from ..ui.widgets import as_typed
from .compare import INSPECTOR_SHOWN
from .composite_controls import NOT_OF_THIS, needs_of
from .file_navigation import what_to_open
from .put_it import PutIt, is_of_another
from .region_commands import REGIONS, is_region_file
from .session import SESSION
from .timeline import TIMELINE

logger = logging.getLogger(__name__)

# The switches of the menus are kept in the settings, under these names
SCROLL_ZOOM = "view/scroll_zoom"
AUTO_PRESETS = "display/auto_presets"

FACTS_WITHIN = 0.15  # s: how long a menu waits for what the files in it say of themselves

# What a command can need, in the words said where it is missing, and whether
# a pane has it (all of them need an image too)
NEEDS = {
    IMAGE_NEEDED: lambda pane: pane.current_image_data is not None,
    # (one selected, and on the image)
    REGION_NEEDED: lambda pane: pane.selected_region is not None and bool(pane.current_roi),
    REGIONS_NEEDED: lambda pane: bool(pane.regions),
    SELECTION_NEEDED: lambda pane: pane.selected_region is not None,
    SERIES_NEEDED: lambda pane: not pane.page.player.why_not(pane),
    FREQUENCIES_NEEDED: lambda pane: pane.timeline.several_frequencies,
    ANNOTATION_NEEDED: lambda pane: pane.selected_annotation is not None,
    ANNOTATIONS_NEEDED: lambda pane: pane.annotation_count() > 0,
    COMPOSITE_NEEDED: lambda pane: pane.composite is not None,
    ONE_IMAGE_NEEDED: lambda pane: pane.painted_composite() is None,
    ITSELF_NEEDED: lambda pane: pane.compared is None,
    **{why: needs_of(kind) for kind, why in NOT_OF_THIS.items()},
    CUBE_NEEDED: lambda pane: pane.plane_count > 1,
    # (what makes a new image of the file: of a difference that is another one)
    IN_SOLAR_XY: lambda pane: pane.compared is None,
    IN_KELVIN: lambda pane: pane.compared is None,
    NOT_ON_SERVER: lambda pane: not pane._is_remote_mode,
}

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

    ``_add_difference_menu``, ``_add_preset_actions``, ``_add_radial_filter_menu``,
    ``_launch_pipeline_tool``, ``_on_theme_changed``,
    ``_open_preferences_dialog``, ``_toggle_fullscreen``,
    ``_update_cache_menu_item``, ``_update_theme_action_text``,
    ``add_new_tab``, ``close_current_tab``, ``close_tab``, ``create_copy_commands``,
    ``create_region_commands``, ``create_region_file_commands``, ``create_session_commands``,
    ``disconnect_remote``,
    ``export_as_casa_image``, ``export_as_fits``, ``export_as_hpc_fits``,
    ``export_data``, ``fit_2d_gaussian``,
    ``handle_add_tab``, ``import_regions``, ``launch_data_downloader_gui``,
    ``launch_radio_data_downloader_gui``, ``offer_sessions``,
    ``open_helioviewer_browser``, ``open_session``,
    ``open_spectrum``, ``reconnect_remote``, ``save_sub_image``,
    ``save_tb_map_as_fits``, ``setup_annotate_menu``, ``setup_composite_menu``, ``show_about_dialog``,
    ``show_cache_manager``, ``show_command_palette``, ``show_coordinate_transformation_dialog``,
    ``show_create_video_dialog``, ``show_format_conversion_dialog``,
    ``show_keyboard_shortcuts``, ``show_log_console``, ``show_metadata``,
    ``show_noaa_events_viewer``, ``show_phase_shift_dialog``,
    ``show_radio_calculator``,
    ``show_remote_connection_dialog``, ``show_remote_file_browser``,
    ``show_first_steps``, ``show_time_series``, ``show_unit_conversion_dialog``, ``show_update_dialog``, ``show_whats_new``,
    ``tab_widget``,
    ``tabs``, ``toggle_theme``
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

    def _action(self, menu, text, slot, tip, shortcut=None, needs=None, settles=True):
        """Add an action to ``menu``; ``shortcut`` is a key or a list of
        them; ``needs``, one of NEEDS, what it does not work without. The pane
        goes over to the image on its screen first (settle_player), unless the
        command ``settles`` that itself, as a step does."""
        act = QAction(text, self)
        if shortcut:
            if isinstance(shortcut, (list, tuple)):
                act.setShortcuts(list(shortcut))
            else:
                act.setShortcut(shortcut)
        act.setStatusTip(tip)
        if settles:
            act.triggered.connect(lambda: self.settle_player(ends=bool(needs)))
        act.triggered.connect(slot)
        menu.addAction(act)
        if needs:
            self.needs(act, needs)
        return act

    def settle_player(self, ends):
        """Before a command: while other images pass before a pane's own
        (core/playback.py), the pane goes over to the one on its screen, for
        the command to find. It ``ends`` a movie, or only holds it."""
        pane = self.tab_widget.currentWidget()
        if pane is not None and pane.current_image_data is not None:
            player = pane.page.player
            (player.stop if ends else player.hold)()

    def _switch(self, menu, text, setting, tip):
        """Add a switch to ``menu``, on at first, kept in the settings as
        ``setting``. Preferences may have it too, in the same words."""
        act = QAction(text, self, checkable=True)
        act.setChecked(QSettings("SolarViewer", "SolarViewer").value(setting, True, type=bool))
        act.toggled.connect(lambda on: QSettings("SolarViewer", "SolarViewer").setValue(setting, on))
        act.setStatusTip(tip)
        menu.addAction(act)
        self.switches[setting] = act
        return act

    def needs(self, action, what):
        """``action`` is greyed, and says so, while the active pane lacks
        ``what`` (one of NEEDS, or several: the first of those is said)."""
        self._commands[action] = ((what,) if isinstance(what, str) else what, action.statusTip())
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
            if missing[REGION_NEEDED] and pane.selected_region is not None:
                missing[REGION_NEEDED] = pane.info_label.text()  # (there is one: off the image, or between its pixels)
            missing[SERIES_NEEDED] = pane.page.player.why_not(pane)  # (as its button under the image says)
        for action, (needs, tip) in self._commands.items():
            why = next(filter(None, (missing[what] for what in needs)), "")
            action.setEnabled(not why)
            action.setStatusTip(why or tip)
            action.setToolTip(why)
        self.offer_sessions()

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
        self.recent_menu.setToolTipsVisible(True)  # (the whole paths)

        menu.addSeparator()
        self.create_session_commands(menu)

        menu.addSeparator()
        self._action(menu, "New tab", self.handle_add_tab, "An empty tab, for another image", "Ctrl+N")
        self._action(menu, "Close tab", self.close_current_tab, "Close this tab and what it shows", "Ctrl+W")

        menu.addSeparator()
        remote = menu.addMenu("Remote server")
        self.connect_remote_act = self._action(
            remote, "Connect…", self.show_remote_connection_dialog,
            "Connect to a remote server via SSH", "Ctrl+Shift+R")
        self.reconnect_remote_act = self._action(
            remote, "Reconnect", self.reconnect_remote, "Make the lost connection to the server again")
        self.reconnect_remote_act.setVisible(False)  # until a connection is lost
        self.browse_remote_act = self._action(
            remote, "Open remote image…", self.show_remote_file_browser,
            "Open a FITS file or CASA image from the connected server")
        self.browse_remote_act.setVisible(False)  # until connected
        self.disconnect_remote_act = self._action(
            remote, "Disconnect", self.disconnect_remote, "Disconnect from the remote server")
        self.disconnect_remote_act.setVisible(False)  # until connected
        self.clear_cache_act = self._action(
            menu, "Manage cache…", self.show_cache_manager,
            "See what is cached (remote files, solar activity, etc.), and clear it")
        menu.aboutToShow.connect(self._update_cache_menu_item)

        menu.addSeparator()
        # Ctrl+S saves, as in most applications; Ctrl+E as before
        self._action(menu, "Export figure…", self.export_data,
                     "Save the plot for a paper, a slide or as it looks here (PDF, PNG, SVG, TIFF)",
                     ["Ctrl+S", "Ctrl+E"], IMAGE_NEEDED)
        export = self.image_data_menu = menu.addMenu("Export image as")
        self.needs(export.menuAction(), IMAGE_NEEDED)
        self._action(export, "FITS…", self.export_as_fits,
                     "Save the image as it is shown (in K, in Solar XY…), with all its Stokes planes",
                     "Ctrl+Shift+F", IMAGE_NEEDED)
        self._action(export, "CASA image…", self.export_as_casa_image,
                     "Save the image as a CASA image, with all its Stokes planes, in RA/Dec",
                     needs=IMAGE_NEEDED)
        self._action(export, "Plane of the cube…", self.export_plane,
                     "Save the plane shown, alone, as FITS or a CASA image, with all its Stokes planes",
                     needs=CUBE_NEEDED)
        self._action(export, "Helioprojective FITS…", self.export_as_hpc_fits,
                     "Save the Stokes product shown in helioprojective coordinates (Solar XY)",
                     "Ctrl+H", IN_SOLAR_XY)
        self._action(export, "Brightness temperature FITS…", self.save_tb_map_as_fits,
                     "Save the image in brightness temperature (K), with all its Stokes planes",
                     needs=IN_KELVIN)
        export = self.region_data_menu = menu.addMenu("Export region as")
        self.needs(export.menuAction(), REGION_NEEDED)
        self._action(export, "Sub-image…", self.save_sub_image,
                     "Save the image's part in the selected region as FITS or a CASA image",
                     "Ctrl+Shift+S", REGION_NEEDED)
        self.create_region_file_commands(export)

        menu.addSeparator()
        self._action(menu, "Preferences…", self._open_preferences_dialog,
                     "The theme and the UI scale, how images open, and what is looked for at the start",
                     "Ctrl+,")
        menu.addSeparator()
        self._action(menu, "Exit", self.leave, "Quit SolarViewer, and close its windows", "Ctrl+Q")

    def _create_view_menu(self, menubar):
        """View: theme, fullscreen, timeline, overview, scroll zoom, command
        palette, log console."""
        menu = menubar.addMenu("&View")
        self.theme_action = self._action(
            menu, "Switch to light mode", self.toggle_theme,
            "Change the theme of SolarViewer and of the windows opened from it", "Ctrl+D")
        self.fullscreen_action = self._action(
            menu, "Toggle fullscreen", self.full_screen.toggle,
            "Give this window the whole screen, or take it back", "F11")
        self._switch(
            menu, "Timeline", TIMELINE,
            "The images of a folder in time under the image, with their light curve: to play and to go through",
        ).toggled.connect(self._show_timelines)
        panel = self._switch(
            menu, "Panel at the right", INSPECTOR_SHOWN,
            "What the image is and how it is shown, beside it; without it the picture has the room")
        panel.setShortcut("I")
        panel.toggled.connect(self._show_panels)
        self.needs(panel, IMAGE_NEEDED)
        overview = self._action(
            menu, "Overview", lambda: self.tab_widget.currentWidget().toggle_overview(),
            "All the images of the folder at a glance, as small pictures in the place of the image", "O")
        self.needs(overview, NOT_ON_SERVER)  # (it ends no movie)
        self.scroll_zoom_action = self._switch(
            menu, "Scroll to zoom", SCROLL_ZOOM,
            "Zoom the image with the mouse wheel, or by scrolling or pinching on a trackpad")
        menu.addSeparator()
        self._action(
            menu, "Command palette…", self.show_command_palette,
            "Find any command, colormap, tab or file by a few letters of its name", "Ctrl+K")
        self.log_console_action = self._action(
            menu, "Log console", self.show_log_console,
            "What SolarViewer prints and logs, as it comes, and where its log file is", "Ctrl+L")

        self._update_theme_action_text()
        theme_manager.register_callback(self._on_theme_changed)

    def _show_timelines(self):
        for page in self.tabs:
            page.refresh_timelines()

    def _show_panels(self):
        for page in self.tabs:
            page.refresh_inspector()

    def _create_image_menu(self, menubar):
        """Image: what works on the image in the current tab: its details,
        display presets and filter, annotations, fits, copies of what it
        shows."""
        menu = menubar.addMenu("&Image")
        self._action(menu, "Image metadata…", self.show_metadata,
                     "The current image's header and details", "Ctrl+M", IMAGE_NEEDED)
        self._create_plane_menu(menu)

        menu.addSeparator()
        # (as the timeline under the image has them)
        play = QAction("Play the timeline", self)
        play.setStatusTip("Show the images of its folder, or the planes of the cube, one after another, or stop (Space)")
        play.triggered.connect(lambda: self.tab_widget.currentWidget().page.player.toggle())
        menu.addAction(play)
        self.needs(play, SERIES_NEEDED)
        for name, key, way in (("higher", "Alt+Up", 1), ("lower", "Alt+Down", -1)):
            self._action(
                menu, f"Same time, {name} frequency",
                lambda _on=False, way=way: self.tab_widget.currentWidget().timeline.step_frequency(way),
                f"Go to the image taken at the time of this one at the next {name} frequency, in its folder "
                "or in those beside it",
                key, FREQUENCIES_NEEDED, settles=False)  # (what plays goes on, from the image on screen)

        menu.addSeparator()
        # Presets: entries come from core/presets.py
        presets = menu.addMenu("Display presets")
        self.auto_preset_act = self._switch(
            presets, "Auto-apply instrument presets", AUTO_PRESETS,
            "Open images of known instruments (AIA, HMI, LASCO…) with their usual colormap and range")
        presets.addSeparator()
        self._add_preset_actions(presets)
        self._add_radial_filter_menu(menu)
        self._add_difference_menu(menu)
        composite = menu.addMenu("Composite")  # (core/composite_controls.py)
        self.needs(composite.menuAction(), IMAGE_NEEDED)
        self.setup_composite_menu(composite)

        # The Annotate tool's commands (tools/annotations.py)
        annotate = menu.addMenu("Annotate")
        self.needs(annotate.menuAction(), IMAGE_NEEDED)
        self.setup_annotate_menu(annotate)
        self.create_region_commands(menu.addMenu("Regions"))  # (core/region_commands.py)

        menu.addSeparator()
        self._action(menu, "Fit 2D Gaussian", self.fit_2d_gaussian,
                     "Fit a 2D Gaussian to the selected region", "Ctrl+G", REGION_NEEDED)

        menu.addSeparator()
        self.create_copy_commands(menu)

    def _create_plane_menu(self, image_menu):
        """Image > Plane of the cube: the control under the image, for the
        keyboard."""
        menu = image_menu.addMenu("Plane of the cube")
        self.needs(menu.menuAction(), CUBE_NEEDED)
        for text, by, key, tip in (
            ("Previous plane", -1, ",", "One channel, or time, back in the cube shown"),
            ("Next plane", 1, ".", "One channel, or time, on in the cube shown"),
        ):
            self._action(
                menu, text, lambda _=False, by=by: self.tab_widget.currentWidget().step_plane_by_key(by), tip, key,
                CUBE_NEEDED, settles=False,
            )
        self._action(menu, "Go to plane…", lambda: self.tab_widget.currentWidget().plane_stepper.ask(),
                     "Type the number, the frequency or the time of the plane to show", needs=CUBE_NEEDED)

    def _create_tools_menu(self, menubar):
        """Tools: making new images from images, one or a folder of them, and
        videos; the calculator."""
        menu = menubar.addMenu("&Tools")
        self._action(menu, "Solar phase centre shift…", self.show_phase_shift_dialog,
                     "Move the Sun of an image, or of a folder of images, to where it really was", "Ctrl+P")
        self._action(menu, "Transform coordinates…", self.show_coordinate_transformation_dialog,
                     "Convert images between RA/Dec and helioprojective coordinates")
        self._action(menu, "Convert units…", self.show_unit_conversion_dialog,
                     "Convert images between flux density (Jy/beam) and brightness temperature (K)")
        self._action(menu, "Convert image format…", self.show_format_conversion_dialog,
                     "Convert images between CASA image and FITS")
        menu.addSeparator()
        self._action(menu, "Time series…", self.show_time_series,
                     "Light curves, spectra, dynamic spectra, time–distance maps and source positions from the images of the folder",
                     "Ctrl+Shift+T")
        self._action(menu, "Create video…", self.show_create_video_dialog,
                     "Make a video from a sequence of images")
        self._action(menu, "Solar radio calculator…", self.show_radio_calculator,
                     "Plasma frequency and height, drifting bursts, beams and temperatures, the Sun on a date")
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
        self._action(menu, "Solar activity", self.show_noaa_events_viewer,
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
                     "Plot the gains of CASA bandpass and selfcal tables, and crossphase files")
        self._action(menu, "Log viewer",
                     lambda: self._launch_pipeline_tool("log_viewer"),
                     "View, search and follow a log: of the SIMPL pipeline, CASA, SolarViewer or any program")

    def _create_help_menu(self, menubar):
        """Help: the first steps, what is new, shortcuts, updates, about."""
        menu = menubar.addMenu("&Help")
        self._action(menu, "First steps", self.show_first_steps,
                     "Cards on the window itself show the main things, one after the other")
        self._action(menu, "What's new", self.show_whats_new,
                     "The main things new in this version, with a link to try each")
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

        path, _ = QFileDialog.getOpenFileName(
            self, "Open dynamic spectrum", last_image_folder(), SPECTRUM_FILTER
        )
        if path:
            self.open_path(path)

    def add_recent(self, menu, paths):
        """Give ``menu`` a line for each of the files ``paths``: when it was taken
        and at which frequency, and at the right its name. (What a disk that is
        slow to answer has not said by then goes by its name.)"""
        said, letters = ask_disk(facts_of, paths, None, FACTS_WITHIN), menu.fontMetrics()
        for path, (name, folder) in zip(paths, told_apart(paths)):
            facts = said.get(path, Facts())
            name = f"{name} — {folder}" if folder else name
            what = joined(facts.clock, facts.source, facts.date and day_text(facts.date, short=True))
            wide = (34 if what else 60) * letters.averageCharWidth()
            line = "\t".join(filter(None, (what, letters.elidedText(name, Qt.ElideMiddle, wide))))
            action = menu.addAction(line.replace("&", "&&"))
            action.setToolTip(as_typed(path))
            action.setStatusTip(path)
            action.triggered.connect(lambda _=False, path=path: self.open_recent_image(path))

    def _fill_recent_menu(self):
        """File > Open Recent: the images opened lately, newest first."""
        menu = self.recent_menu
        menu.clear()
        paths = recent_images()
        self.add_recent(menu, paths)
        if not paths:
            menu.addAction("No recent images").setEnabled(False)
            return
        menu.addSeparator()
        clear = menu.addAction("Clear list")
        clear.setToolTip("Forget these files; the files themselves stay")
        clear.triggered.connect(self._clear_recent)

    def _clear_recent(self):
        clear_recent_images()
        self.refresh_welcome()

    def open_recent_image(self, path):
        """Open ``path`` where it belongs (File > Open Recent)."""
        return self.open_path(path, chosen=True)

    def open_path(self, path, tab=None, new_tab=False, chosen=False):
        """Open the local ``path`` where it belongs: a dynamic spectrum in
        the dynamic spectrum viewer, a region file on the image of ``tab``,
        an image, or the first one of a folder, in ``tab``, else in the
        current tab (in a new one if that shows an image from a server or,
        with ``new_tab``, any image). One that the user has ``chosen`` does not
        take the place of an image of another instrument: it opens in a new
        tab, with a line that puts it on that one or beside it. Every way of
        opening a file comes through here or ``open_paths``. Returns whether
        it loaded (None if the user cancelled), as ``open_image_path``."""
        kind, found = self._look_into(path)
        if kind != IMAGE:
            return self._open_no_image(kind, found, tab.batch_refused if tab is not None else None, tab)
        if tab is None:
            tab = self.tab_widget.currentWidget()
            if tab is None or getattr(tab, "_is_remote_mode", False) or (new_tab and tab.imagename):
                tab = self.add_new_tab(os.path.basename(found.rstrip("/")))
        if chosen and is_of_another(tab, found):
            opened = self._open_in_own_tab(found, None, None)
            if opened:
                new = self.tab_widget.currentWidget()
                new.page.put_line = PutIt(new, tab)
            return opened
        return tab.open_image_path(found)

    def open_paths(self, paths):
        """Open each of ``paths`` (dropped on the window, or named on the
        command line) where it belongs, as ``open_path``, but the first image
        in the current tab only if that is empty, and the others each in a
        tab of its own, and region files, last, on the image shown then. Many
        are asked about first. Cancel leaves the rest unopened. What did not
        open is said at the end, in one window."""
        paths, total = sorted(paths, key=is_region_file), len(paths)
        every = total <= MANY_FILES or self._ask_about_many(total)
        if every is None:
            return
        refused = []  # why each that did not open did not, and its details
        with busy(f"Opening {total:,} files…" if every and total > 1 else "Opening the file…", self):
            for number, path in enumerate(paths, 1):
                kind, found = self._look_into(path)
                if kind == IMAGE:
                    several = ((number, total), refused) if every and total > 1 else (None, None)
                    opened = self._open_in_own_tab(found, *several)
                else:
                    opened = self._open_no_image(kind, found, refused)
                if opened is None:  # the user cancelled: the rest too
                    if every and total > number:
                        self.statusBar().showMessage(f"Cancelled: {total - number:,} more not opened", 8000)
                    break
                if opened and not every:
                    break
        if refused:
            self.say_unopened(refused, total)

    def _ask_about_many(self, count):
        """Whether to open all of ``count`` files (True), or the first image
        alone (False); None if the user cancelled."""
        title = f"Open {count:,} files?"
        box = QMessageBox(QMessageBox.Question, title, title, parent=self)
        box.setInformativeText(
            "Each image opens in a tab of its own and stays in memory. With the first "
            "one open, the keys ] and [ step through the others in its folder."
        )
        every = box.addButton(f"Open all {count:,}", QMessageBox.ActionRole)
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

    def _open_no_image(self, kind, found, refused=None, tab=None):
        """The rest of ``open_path`` for what _look_into found no image in.
        Of one of several, ``refused`` takes why there is nothing to open."""
        if kind == REGIONS:
            return self.import_regions(found, tab, refused)
        if kind == SPECTRUM:
            return self.open_spectrum(found)
        if kind == SESSION:
            return self.open_session(found, refused)
        if found is None:
            self.statusBar().showMessage("Cancelled")
            return None
        if refused is None:
            self.say_unopened([(found, None)])
        else:
            refused.append((found, None))
        return False

    def say_unopened(self, refused, total=1, title=None):
        """Why some of the ``total`` paths did not open: ``refused`` has the
        reason of each, and its details or None. With a ``title`` that stands
        over them, and the status bar keeps what it says."""
        reasons = [reason for reason, _ in refused]
        if title is None:
            title = "Nothing to open" if total == 1 else f"Could not open {len(refused):,} of {total:,} files"
            self.statusBar().showMessage(reasons[0] if total == 1 else title)
        message = "\n\n".join(reasons[:SAID_AT_ONCE])
        if len(reasons) > SAID_AT_ONCE:
            message += f"\n\nThe details list all {len(reasons):,}."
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
            tab.goes_again = True
            tab.await_image(path, at_once=True)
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
