"""
The main window's menu bar, and opening images from it (Open…, Open recent).

What a command is called, where it stands and which keys it has is in one table
(core/places.py). Here is what each does and what it needs. What cannot act now
is greyed and says why; what is about something that this image has not (a
second channel, a polarization, a composite) is not there at all.
"""

import os
from functools import partial

from PyQt5.QtCore import QEvent, QObject, QSettings, Qt, QTimer
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QAction, QActionGroup, QApplication, QMenu, QMessageBox

from ..processing.combine_choices import MOST_BESIDE, NO_ROOM
from ..processing.dependencies import NO_SKY
from ..processing.fits_io import IMAGE, SPECTRUM
from ..processing.stokes import CORRELATIONS
from ..tools.sun_overlays import GRID_TIP, SCALE_BAR_TIP, SUN_GRID_TIP
from ..ui.background import Cancelled, run_in_thread
from ..ui.app_keys import start_app_keys
from ..ui.busy import busy
from ..ui.errors import (
    BACKGROUND_NEEDED,
    COMPOSITE_NEEDED,
    CUBE_NEEDED,
    FREQUENCIES_NEEDED,
    IMAGE_NEEDED,
    IN_KELVIN,
    IN_SOLAR_XY,
    ITSELF_NEEDED,
    NOT_ON_SERVER,
    ONE_IMAGE_NEEDED,
    PLACE_NEEDED,
    POLARIZATION_NEEDED,
    RADIO_NEEDED,
    REGION_NEEDED,
    REGIONS_NEEDED,
    SELECTED_NEEDED,
    SERIES_NEEDED,
    SERVER_NEEDED,
    UNIT_NEEDED,
    VALUES_NEEDED,
    message_box,
    show_warning,
)
from ..ui.messages import THE_IMAGE, fault
from ..ui.file_facts import Facts, day_text, facts_of, joined
from ..ui.open_image import MANY_FILES
from ..ui.product_names import product_name
from ..ui.recent_files import (
    ask_disk,
    clear_recent_images,
    forget_image,
    recent_images,
    told_apart,
)
from ..ui.stokes_picker import BASE, MEANINGS
from ..ui.stretch_combo import STRETCHES, ZSCALE
from ..ui.styles import theme_manager
from ..ui.widgets import as_typed
from ..utils.saved_settings import saved
from ..utils.words import files_not_opened
from .compare import INSPECTOR_SHOWN
from .copying import AS_PYTHON
from .difference import OVER, Difference
from .file_navigation import what_to_open
from .full_screen import HIDES
from .image_range import SAME_RANGE_TIP
from .keys_home import take_what_is_typed
from .last_change import deed
from .places import COMMANDS, DIFFERENCES, LAYOUTS, MENUS, ON_THE_PICTURE, window_keys
from .pointing import bring_up
from .presets import AUTO_RANGES
from .put_it import PutIt, is_of_another, would_take_marks_along
from .radial_filter import MODES
from .region_commands import REGION_NAMES, REGIONS, is_region_file
from .session import SESSION
from .timeline import TIMELINE
from .zoom_box import zoom_to_next_box

# The switches of the menus and of Preferences are kept in the settings, under
# these names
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
    SERIES_NEEDED: lambda pane: not pane.page.player.why_not(pane),
    FREQUENCIES_NEEDED: lambda pane: pane.timeline.several_frequencies,
    COMPOSITE_NEEDED: lambda pane: pane.composite is not None,
    ONE_IMAGE_NEEDED: lambda pane: pane.painted_composite() is None,
    ITSELF_NEEDED: lambda pane: pane.compared is None,
    CUBE_NEEDED: lambda pane: pane.plane_count > 1,
    POLARIZATION_NEEDED: lambda pane: len(pane._available_stokes) > 1,
    UNIT_NEEDED: lambda pane: pane.file_unit is not None,
    VALUES_NEEDED: lambda pane: _offered(pane.tb_btn),
    PLACE_NEEDED: lambda pane: _offered(pane.hpc_btn),
    BACKGROUND_NEEDED: lambda pane: pane.has_background(),
    # (what makes a new image of the file: of a difference that is another one)
    IN_SOLAR_XY: lambda pane: pane.compared is None,
    IN_KELVIN: lambda pane: pane.compared is None,
    NOT_ON_SERVER: lambda pane: not pane._is_remote_mode,
    HIDES: lambda pane: not pane.page.stands_alone(),
}
# What an image has or has not. Without it the commands that are about it are not
# in the menus: of most images they would be greyed for ever. (The finder has
# them, and says what they need: core/window_commands.py.)
THERE_OR_NOT = frozenset((
    FREQUENCIES_NEEDED, COMPOSITE_NEEDED, CUBE_NEEDED, POLARIZATION_NEEDED, UNIT_NEEDED, VALUES_NEEDED, PLACE_NEEDED,
    BACKGROUND_NEEDED,
))

# Commands about a server, which are there only while there is one, and why there is
# no need of the one that connects again
OF_A_SERVER = ("open from server", "reconnect", "create there", "other server", "disconnect")
NO_NEED = {"connected": "The connection to the server is there", "reconnecting": "The connection is being made again"}

NONE_OPENED = "No image was opened yet"
# The rules for the range, by the mode of core/presets.py
RANGES = {
    "minmax": "full range", "p1_99": "range 1-99", "p01_999": "range 0.1-99.9", "p5_95": "range 5-95",
    "above_0": "range above 0", "median_rms": "range by noise", ZSCALE: "zscale",
}
# What lies on the picture: its command, and the switch of the pane that it is
ON_PICTURE = {
    "beam": "show_beam_checkbox",
    "solar disk": "show_solar_disk_checkbox",
    "solar grid": "show_sun_grid_checkbox",
    "coordinate grid": "show_grid_checkbox",
    "contours": "show_contours_checkbox",
    "scale bar": "show_scale_bar_checkbox",
}


def _offered(control):
    """Whether a ``control`` of a pane is not greyed by itself (the whole window
    is, while it works on something)."""
    return control.isEnabledTo(control.parentWidget())


def shown_key(name):
    """The key of the command ``name`` as a menu shows it ("Del"; a minus is as
    wide as the plus over it)."""
    return QKeySequence(COMMANDS[name].keys[0]).toString(QKeySequence.NativeText).replace("-", "−")


def _with_key(name):
    """What the entry of the command ``name`` says. A key that the picture has
    itself is written there; any other the entry shows because it takes it."""
    command = COMMANDS[name]
    own = command.keys and command.keys[0] in ON_THE_PICTURE
    return f"{command.name}\t{shown_key(name)}" if own else command.name


def why_greyed(control):
    """Why a ``control`` of a pane (a button, a switch or an action) cannot act,
    as the last line of its tooltip has it; "" if it can."""
    offered = control.isEnabled() if isinstance(control, QAction) else _offered(control)
    lines = [line for line in control.toolTip().replace("<br>", "\n").splitlines() if line.strip()]
    return "" if offered else lines[-1] if lines else "Not now"


def why_no_step(pane, kind):
    """Why there is no image to step to ("prev", "next", "first" or "last")."""
    ahead = kind in ("next", "last")
    if any(True for _place in pane._places_ahead(kind)) or (ahead and pane._steps_look_again()):
        return ""
    if len(pane._file_list) < 2:
        return "There is no other image in the folder"
    return f"This is the {'last' if ahead else 'first'} image"


def difference_kind(pane):
    """Which of DIFFERENCES the ``pane`` shows; of one from an image that was chosen, "this" while
    that is on its screen, else "other"."""
    difference = pane.difference
    if difference is None:
        return ""
    if difference.kind != "running" and difference.base:
        return "this" if difference.base == pane.source_path() else "other"
    return OVER if difference.kind == "running" and difference != Difference("running") else difference.kind


def stokes_note(name):
    """What the Stokes product ``name`` is, in a few words for beside it."""
    first, _, second = MEANINGS.get(name, "").partition(": ")
    words = second if len(name) == 1 and first == f"Stokes {name}" else first
    return words if words.startswith("Stokes") else words[:1].lower() + words[1:]


def all_in(menu):
    """The actions in ``menu`` and in its submenus."""
    for action in menu.actions():
        yield action
        if action.menu() is not None:
            yield from all_in(action.menu())


def _why_no_sky(pane):
    return "" if pane.current_wcs is not None else NO_SKY


def _group_of_stokes(name):
    """The planes of the image, what is made of them, or the correlations."""
    return "correlation" if name in CORRELATIONS else "plane" if name in BASE else "product"


# Of the files that do not open, this many are said in the window: it has to fit the screen
SAID_AT_ONCE = 6


class RecentMore(QObject):
    """Of a ``menu`` that has recent files: the right button on one opens what else can be
    done with it. (A menu itself takes that for a choice, as it does the left one.)
    ``open_apart(path)`` opens a file in a tab of its own."""

    def __init__(self, menu, open_apart):
        super().__init__(menu)
        self._menu, self._open_apart = menu, open_apart
        self.more = None  # while it is open
        menu.installEventFilter(self)

    def eventFilter(self, _menu, event):
        if event.type() not in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease) or event.button() != Qt.RightButton:
            return False
        action = self._menu.actionAt(event.pos())
        path = action.data() if action is not None else None
        if path and event.type() == QEvent.MouseButtonRelease:
            self._offer(path, event.globalPos())
        return bool(path)

    def _offer(self, path, at):
        self.more = more = QMenu(self._menu)
        apart = more.addAction("Open in a new tab")
        try:
            chosen = more.exec_(at)
        finally:
            self.more = None
            more.deleteLater()
        if chosen is apart:
            for _ in range(5):  # (this menu, and those it hangs on)
                if QApplication.activePopupWidget() is None:
                    break
                QApplication.activePopupWidget().close()
            QTimer.singleShot(0, partial(self._open_apart, path))


class MenusMixin:
    """Builds the menu bar and opens images chosen from the File menu.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_launch_pipeline_tool``, ``_on_theme_changed``, ``_open_preferences_dialog``, ``_shown_state``,
    ``_pane_to_compare``, ``_say_region_names``, ``_show_difference``, ``_show_region_names``, ``full_screen``, ``leave``,
    ``add_new_tab``, ``annotate_with``, ``annotation_command``, ``choose_regions``, ``choose_session``,
    ``clear_regions``, ``_close_composite``, ``close_current_tab``, ``close_tab``, ``copy_as_python``,
    ``copy_numbers``, ``copy_path``, ``copy_picture``, ``disconnect_remote``, ``export_all_regions``, ``export_casa_region``,
    ``export_ds9_region``, ``export_as_casa_image``,
    ``export_as_fits``, ``export_as_hpc_fits``, ``export_data``, ``export_plane``, ``fit_2d_gaussian``,
    ``handle_add_tab``, ``import_regions``, ``launch_data_downloader_gui``, ``launch_radio_data_downloader_gui``,
    ``offer_sessions``, ``open_helioviewer_browser``, ``open_session``, ``open_spectrum``, ``paste_path``,
    ``reconnect_remote``, ``refresh_welcome``, ``reopen_last_session``, ``save_session``, ``save_sub_image``,
    ``save_tb_map_as_fits``, ``show_about_dialog``, ``show_cache_manager``, ``show_command_palette``,
    ``show_convert_files``, ``show_create_video_dialog``, ``show_keyboard_shortcuts``, ``show_log_console``,
    ``show_metadata``, ``show_noaa_events_viewer``, ``show_phase_shift_dialog``, ``show_radio_calculator``,
    ``show_remote_connection_dialog``, ``show_remote_file_browser``, ``show_report``, ``show_first_steps``,
    ``show_time_series``, ``show_update_dialog``, ``show_whats_new``, ``tab_widget``, ``tabs``, ``toggle_theme``
    """

    def create_menus(self):
        """The menus, by what one wants to do."""
        self._commands = {}  # what an action needs, and its own status tip
        self.commands = {}  # the actions, by their names in core.places
        self.switches = {}  # those that are kept in the settings, by the setting
        # What is looked up as a menu opens, for the active pane: whether an action
        # has a tick, what it is called, what it does and why it cannot act now
        self._ticks, self._words, self._tips, self._reasons = {}, {}, {}, {}
        self._headings = []  # (the heading of a group, what the group is about: one of THERE_OR_NOT)
        for title, fill in zip(MENUS, (
            self._fill_file_menu, self._fill_edit_menu, self._fill_view_menu, self._fill_image_menu,
            self._fill_measure_menu, self._fill_time_menu, self._fill_combine_menu, self._fill_tools_menu,
            self._fill_help_menu,
        )):
            menu = self.menuBar().addMenu(title)
            menu.setToolTipsVisible(True)  # (a greyed command's says why)
            fill(menu)
            menu.aboutToShow.connect(partial(self.look_up_commands, menu))
            # (what was greyed for the menu: its key says so itself)
            menu.aboutToHide.connect(self.refresh_commands)
        # These two are in Preferences alone (and found by Ctrl+K)
        self.scroll_zoom_action = self._switch(
            None, "Scroll to zoom", SCROLL_ZOOM,
            "Zoom the picture with the mouse wheel, or by scrolling or pinching on a trackpad")
        self.auto_preset_act = self._switch(
            None, "Give images of known instruments their usual look", AUTO_PRESETS,
            "Open images of AIA, HMI, LASCO and the like with the colormap and the range usual for them")
        start_app_keys(QApplication.instance())  # (these windows too, in a program that has not begun with create_app)
        self.pane_changed.connect(self.place_keys_card)
        theme_manager.register_callback(self._on_theme_changed)

    def step_tab(self, step):
        """Show the tab ``step`` places on (1: the next, -1: the one
        before), round from one end to the other. (The tabs are a strip and a
        stack of pages, not a QTabWidget, which has keys for this: ui/app_keys.py.)"""
        count = self.tab_widget.count()
        if count > 1:
            self.tab_widget.setCurrentIndex((self.tab_widget.currentIndex() + step) % count)

    # ------------------------------------------------- how a command is made
    def _add(self, menu, name, slot, tip, needs=None, settles=True, tick=None, why=None, words=None):
        """Add the command ``name`` of the table in core.places to ``menu``.
        ``needs``: what it does not work without, one of NEEDS or several.
        What is being typed is taken first, and the pane goes over to the
        image on its screen (settle_player), unless the command ``settles``
        that itself, as a step does. ``tick``,
        ``why`` and ``words`` are asked with the active pane as the menu opens:
        whether the command has a tick, why it cannot act now ("" if it can),
        and what it is called; ``tip`` may be asked so too."""
        action = self.commands[name] = QAction(_with_key(name), self)
        action.setObjectName(name)
        if callable(tip):
            self._tips[action] = tip
        else:
            action.setStatusTip(tip)
        action.setShortcuts([QKeySequence(key) for key in window_keys(name)])
        action.triggered.connect(take_what_is_typed)
        if settles:
            action.triggered.connect(lambda _on=False: self.settle_player(ends=bool(needs)))
        action.triggered.connect(lambda _on=False: slot())
        menu.addAction(action)
        if needs or why is not None:  # (what is greyed for a reason is offered again once that is gone)
            self.needs(action, needs or ())
        for asked, answers in ((tick, self._ticks), (why, self._reasons), (words, self._words)):
            if asked is not None:
                answers[action] = asked
        action.setCheckable(tick is not None)
        return action

    def _submenu(self, menu, name, needs=None):
        """The submenu ``name`` of the table, in ``menu``."""
        inner = menu.addMenu(COMMANDS[name].name)
        inner.setToolTipsVisible(True)
        action = self.commands[name] = inner.menuAction()
        action.setObjectName(name)
        if needs:
            self.needs(action, needs)
        return inner

    def _heading(self, menu, text="", of=None):
        """A line in ``menu`` between two groups, with the ``text`` over the
        second if it has one. It goes with a group that is there only for an
        image that has what it is ``of``."""
        line = menu.addSection(text) if text else menu.addSeparator()
        if of is not None:
            self._headings.append((line, of))

    def _switch(self, menu, name, setting, tip):
        """A switch that is on at first and kept in the settings as ``setting``;
        in ``menu`` by its ``name`` in the table, or, for Preferences, by itself."""
        action = QAction(_with_key(name) if name in COMMANDS else name, self, checkable=True)
        action.setObjectName(name)
        action.setChecked(saved(setting, True))
        action.toggled.connect(lambda on: QSettings("SolarViewer", "SolarViewer").setValue(setting, on))
        action.setStatusTip(tip)
        if menu is not None:
            self.commands[name] = action
            action.setShortcuts([QKeySequence(key) for key in window_keys(name)])
            menu.addAction(action)
        self.switches[setting] = action
        return action

    def _pressing(self, attribute):
        """What a command does that is a switch or a button of the pane, by its
        ``attribute`` there, and whether it is on and why it is greyed."""
        return {
            "slot": lambda: getattr(self.tab_widget.currentWidget(), attribute).click(),
            "tick": lambda pane: getattr(pane, attribute).isChecked(),
            "why": lambda pane: why_greyed(getattr(pane, attribute)),
        }

    def _with_pane(self, do):
        """``do`` with the active pane, for a command."""
        return lambda: do(self.tab_widget.currentWidget())

    # ------------------------------------------------ what they need, and are
    def settle_player(self, ends):
        """Before a command: while other images pass before a pane's own
        (core/playback.py), the pane goes over to the one on its screen, for
        the command to find. It ``ends`` a movie, or only holds it."""
        pane = self.tab_widget.currentWidget()
        if pane is not None and pane.current_image_data is not None:
            player = pane.page.player
            (player.stop if ends else player.hold)()

    def needs(self, action, what):
        """``action`` is greyed, and says so, while the active pane lacks
        ``what`` (one of NEEDS, or several: the first of those is said)."""
        self._commands[action] = ((what,) if isinstance(what, str) else tuple(what), action.statusTip())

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
        missing[HIDES] = HIDES if self.full_screen.on else ""  # (this has nothing to do with an image)
        for action, (needs, tip) in self._commands.items():
            why = next(filter(None, (missing[what] for what in needs)), "")
            action.setEnabled(not why)
            action.setStatusTip(why or tip)
            action.setToolTip(why)
            action.setVisible(not any(missing[what] for what in needs if what in THERE_OR_NOT))
        for line, what in self._headings:
            line.setVisible(not missing[what])
        self.offer_sessions()

    def offer_in(self, menu, *names):
        """The commands ``names`` in another ``menu`` as well, with the words, the
        keys and the ticks that they have in the menu bar (look_up_commands comes first)."""
        menu.setToolTipsVisible(True)
        menu.addActions([self.commands[name] for name in names])

    def look_up_commands(self, menu=None):
        """What the menus are not told of when it changes: the ticks, what a
        command is called now, and why some cannot act. Of those in ``menu``,
        as it opens, or of all of them, for who reads them otherwise."""
        pane = self.tab_widget.currentWidget()
        if pane is None:
            return
        wanted = None if menu is None else set(all_in(menu))

        def looked_up(answers):
            return ((action, ask(pane)) for action, ask in answers.items() if wanted is None or action in wanted)

        for action, tip in looked_up(self._tips):
            action.setStatusTip(tip)
            if action in self._commands:
                self._commands[action] = (self._commands[action][0], tip)
        self.refresh_commands()
        for action, ticked in looked_up(self._ticks):
            action.setChecked(bool(ticked))
        for action, words in looked_up(self._words):
            action.setText(words)
        for action, why in looked_up({action: why for action, why in self._reasons.items() if action.isEnabled()}):
            if why:
                action.setEnabled(False)
                action.setStatusTip(why)
                action.setToolTip(why)

    def explain_shortcut(self, event):
        """Qt passes the key of a greyed command on as any other: say in the
        status bar what the command needs. Whether it was one."""
        pressed = QKeySequence(int(event.modifiers()) | event.key())
        for action in self._commands:
            if not action.isEnabled() and pressed in action.shortcuts():
                self.statusBar().showMessage(action.statusTip(), 8000)
                return True
        return False

    def why_not(self, name):
        """Why the command ``name`` cannot act now, "" if it can."""
        if name in OF_A_SERVER:  # (hidden, not greyed: they say no more than what they do)
            if not self._shown_state:
                return SERVER_NEEDED
            return NO_NEED.get(self._shown_state, "") if name == "reconnect" else ""
        action = self.commands[name]
        return "" if action.isEnabled() else action.statusTip()

    # ---------------------------------------------------------------- File
    def _fill_file_menu(self, menu):
        add = partial(self._add, menu)
        add("open", self.open_image,
            "Open an image (FITS or CASA), a dynamic spectrum, a region file or a session")
        self.recent_menu = self._submenu(menu, "recent files")
        self._add(self.recent_menu, "forget recent files", self._clear_recent, "Only the list: the files stay",
                  why=lambda pane: "" if recent_images() else NONE_OPENED)
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        add("open session", self.choose_session, "Open a saved session: its tabs and images, as they were")
        self.reopen_session_act = add(
            "reopen session", self.reopen_last_session, "Open what was open when SolarViewer was last closed")

        menu.addSeparator()
        data = self._submenu(menu, "get data")
        self._add(data, "download images", self.launch_data_downloader_gui,
                  "Download images of the Sun (SDO, SOHO, STEREO, GOES, IRIS) and prepare them")
        self._add(data, "download spectra", self.launch_radio_data_downloader_gui,
                  "Download dynamic spectra (RSTN, e-CALLISTO, OVRO-LWA, Wind, STEREO, Parker Solar Probe, "
                  "Solar Orbiter) as FITS")
        self._add(data, "solar activity", self.show_noaa_events_viewer,
                  "Flares, coronal mass ejections, active regions and X-rays of a day, and its images in radio and EUV")
        self._add(data, "helioviewer", self.open_helioviewer_browser,
                  "Images of SDO, SOHO, STEREO and more over a time range, from Helioviewer")
        self.connect_remote_act = add(
            "connect", partial(self.show_remote_connection_dialog, then_open=True),
            "Open the images on another computer, over SSH")
        self.server_menu = self._submenu(menu, "server")
        self.reconnect_remote_act = self._add(
            self.server_menu, "reconnect", self.reconnect_remote, "Make the lost connection to the server again")
        self.browse_remote_act = self._add(
            self.server_menu, "open from server", self.show_remote_file_browser,
            "Open images from the server you are connected to")
        self.create_there_act = self._add(
            self.server_menu, "create there", partial(self._launch_pipeline_tool, "create_dynamic_spectra"),
            "Make a dynamic spectrum from Measurement Sets that are on the server, without copying them")
        self._add(
            self.server_menu, "other server", partial(self.show_remote_connection_dialog, then_open=True),
            "Sign in to another server, in the place of this one")
        self.disconnect_remote_act = self._add(
            self.server_menu, "disconnect", self.disconnect_remote, "End the connection to the server")
        for action in (self.server_menu.menuAction(), *self.server_menu.actions()):
            action.setVisible(False)  # (until there is one: remote_mode._show_connection_state)

        menu.addSeparator()
        add("save figure", self.export_data,
            "Save the picture for a paper, a slide or as it looks here (PDF, PNG, SVG, TIFF)", IMAGE_NEEDED)
        data = self._submenu(menu, "save image data", IMAGE_NEEDED)
        for name, slot, tip, needs, why in (
            ("save fits", self.export_as_fits,
             "Save the image as it is shown (in K, in Solar XY…), with all its Stokes planes", IMAGE_NEEDED, None),
            ("save casa image", self.export_as_casa_image,
             "Save the image as a CASA image, with all its Stokes planes, in RA/Dec", IMAGE_NEEDED, None),
            ("save channel", self.export_plane,
             "Save the channel shown, alone, as FITS or a CASA image, with all its Stokes planes", CUBE_NEEDED, None),
            ("save solar xy", self.export_as_hpc_fits,
             "Save the Stokes product shown in helioprojective coordinates (Solar XY)", (IN_SOLAR_XY, PLACE_NEEDED),
             lambda pane: pane.why_not_in("solar")),
            ("save kelvin", self.save_tb_map_as_fits,
             "Save the image in brightness temperature (K), with all its Stokes planes", (IN_KELVIN, UNIT_NEEDED),
             lambda pane: pane.why_not_in("k")),
            ("save part", self.save_sub_image,
             "Save the part of the image in the selected region, as FITS or a CASA image", REGION_NEEDED, None),
        ):
            self._add(data, name, slot, tip, needs, why=why)
        files = self._submenu(menu, "save region files", REGIONS_NEEDED)
        self._add(files, "save regions", self.export_all_regions,
                  "All the regions on this image in one file: for CASA, for DS9, or a table of their numbers (CSV)",
                  REGIONS_NEEDED)
        self._add(files, "save region casa", self.export_casa_region,
                  "The outline of the selected region, for the tasks of CASA", REGION_NEEDED)
        self._add(files, "save region ds9", self.export_ds9_region,
                  "The outline of the selected region, for SAOImage DS9", REGION_NEEDED)
        add("save video", self.show_create_video_dialog, "Make a video of the images of the folder, or of others")
        self.save_session_act = add(
            "save session", self.save_session, "Save everything that is open, and how it is shown, to come back to")
        self._session_tips = {act: act.statusTip() for act in (self.save_session_act, self.reopen_session_act)}

        menu.addSeparator()
        add("read again", self._with_pane(lambda pane: pane.reload_image()),
            "Read the file of the image again, which may have changed since", IMAGE_NEEDED)
        menu.addSeparator()
        add("new tab", self.handle_add_tab, "An empty tab, for another image")
        add("close tab", self.close_current_tab, "Close this tab and what it shows")
        add("exit", self.leave, "Quit SolarViewer, and close its windows")

    # ---------------------------------------------------------------- Edit
    def _fill_edit_menu(self, menu):
        add = partial(self._add, menu)
        # (not greyed but while the menu is open: their keys work without it, and
        # nobody tells that there is something to undo now)
        for name, back, does, nothing, tip in (
            ("undo", True, "undo_annotation", "There is nothing to undo",
             "Take back the last change to the regions, the annotations or the line"),
            ("redo", False, "redo_annotation", "There is nothing to redo", "Do again what was undone last"),
        ):
            add(name, partial(self.annotation_command, does), tip, IMAGE_NEEDED,
                words=lambda pane, name=name, back=back: f"{COMMANDS[name].name} {deed(pane, back)}".rstrip(),
                why=lambda pane, back=back, nothing=nothing: "" if deed(pane, back) else nothing)
        menu.addSeparator()
        add("copy picture", self.copy_picture,
            "Put the picture on the clipboard as it is shown, twice as sharp", IMAGE_NEEDED)
        add("copy numbers", self.copy_numbers,
            "Copy the numbers of the selected region, or of the whole image, as a table", IMAGE_NEEDED)
        self.copy_python_action = add(
            "copy as python", self.copy_as_python, AS_PYTHON, IMAGE_NEEDED, why=self.why_not_as_python)
        add("copy path", self.copy_path, "Copy where the file of the image is, for a terminal or a script", IMAGE_NEEDED)
        add("paste path", self.paste_path, "Open the file whose path was copied, in a terminal or a file manager")
        menu.addSeparator()
        add("preferences", self._open_preferences_dialog,
            "The theme, the size of everything, how images open, how SolarViewer starts, and where it saves")
        add("storage", self.show_cache_manager,
            "What SolarViewer keeps on this computer, how much room it takes, and clearing it")

    # ---------------------------------------------------------------- View
    def _fill_view_menu(self, menu):
        add = partial(self._add, menu, settles=False)  # (a movie goes on while the view changes)

        def look(name, action, tip, **more):
            add(name, self._with_pane(lambda pane: getattr(pane, action).trigger()), tip, IMAGE_NEEDED, **more)

        look("whole image", "reset_view_action", "All of the image, as large as there is room for")
        look("the sun", "sun_action", "The whole disk of the Sun, with a margin round it", why=_why_no_sky)
        look("one degree", "zoom_60arcmin_action", "One degree of the sky, round the middle of the view", why=_why_no_sky)
        look("pixels one to one", "one_to_one_action", "A pixel of the image on each one of the screen")
        look("zoom in", "zoom_in_action", "Closer. The mouse wheel does it at the pointer")
        look("zoom out", "zoom_out_action", "Farther away")
        add("zoom to a box", self._with_pane(zoom_to_next_box),
            "Drag a box over what you want to see larger. A drag with the right button does it at any time", IMAGE_NEEDED)
        look("view before", "view_before_action", "Where the picture was before it went to another place at once",
             why=lambda pane: "" if pane._view_to_go_back_to() else "The picture has not gone to another place yet")

        menu.addSeparator()
        add("all images", self._with_pane(lambda pane: pane.toggle_overview()),
            "All the images of the folder at a glance, as small pictures in the place of the image",
            (IMAGE_NEEDED, NOT_ON_SERVER), settles=False, tick=lambda pane: pane.overview_open())  # (it ends no movie)
        strip = self._switch(
            menu, "timeline", TIMELINE,
            "The images of the folder in time under the picture, with their light curve: to play and to go through")
        strip.toggled.connect(self._show_timelines)
        self.needs(strip, HIDES)

        self._heading(menu, "Coordinates", of=PLACE_NEEDED)
        for name in ("ra dec", "solar xy"):
            self._add_conversion(menu, name, "hpc_btn", PLACE_NEEDED)

        menu.addSeparator()
        panel = self._switch(
            menu, "inspector", INSPECTOR_SHOWN,
            "How the image is shown, its numbers and what is known of it. Without the panel the picture has its room")
        panel.toggled.connect(self._show_panels)
        self.needs(panel, (IMAGE_NEEDED, HIDES))
        self.theme_action = self._add(
            menu, "dark theme", self.toggle_theme, "Light on dark, in this window and in those opened from it",
            tick=lambda pane: theme_manager.is_dark)
        add(
            "full screen", self.full_screen.toggle, "The picture alone, on the whole screen",
            tick=lambda pane: self.full_screen.on)

    def _add_conversion(self, menu, name, control, needs):
        """The command ``name`` has the image in another unit or frame, one of
        the two that the ``control`` of the pane shows."""
        label = COMMANDS[name].name

        def convert(pane):
            shown = getattr(pane, control).current_label()
            if shown and shown != label:
                getattr(pane, control).clicked.emit()

        to, tip = {
            "ra dec": ("radec", "The image in equatorial coordinates (right ascension and declination)"),
            "solar xy": ("solar", "The image in helioprojective coordinates, with the Sun's north up"),
            "jy/beam": ("jy", "The values as a flux density in every beam"),
            "kelvin": ("k", "The values as a brightness temperature"),
        }[name]
        self._add(menu, name, self._with_pane(convert), tip, (IMAGE_NEEDED, needs),
                  tick=lambda pane: getattr(pane, control).current_label() == label, why=lambda pane: pane.why_not_in(to))

    def _show_timelines(self):
        for page in self.tabs:
            page.refresh_timelines()

    def _show_panels(self):
        for page in self.tabs:
            page.refresh_inspector()

    # --------------------------------------------------------------- Image
    def _fill_image_menu(self, menu):
        add = partial(self._add, menu)
        add("image information", self.show_metadata,
            "The telescope, the time, the beam and the size of the image, and all of its header", IMAGE_NEEDED)

        self._heading(menu, of=POLARIZATION_NEEDED)
        self._stokes_menu = self._submenu(menu, "stokes", (IMAGE_NEEDED, POLARIZATION_NEEDED))
        self._stokes_menu.aboutToShow.connect(self._fill_stokes_menu)
        self._heading(menu, "Values in", of=VALUES_NEEDED)
        for name in ("jy/beam", "kelvin"):
            self._add_conversion(menu, name, "tb_btn", VALUES_NEEDED)

        menu.addSeparator()
        # (a composite has colours of its own, a difference a look of its own)
        self._colormap_menu = self._submenu(menu, "colormap", (IMAGE_NEEDED, ONE_IMAGE_NEEDED))
        self._colormaps_from = self._colormap_menu.addSeparator()  # (the maps on offer stand before it)
        for name, look in (("aia look", ("AIA", 171)), ("magnetogram look", ("HMI", "B"))):
            self._add(self._colormap_menu, name, self._with_pane(lambda pane, look=look: pane.apply_instrument_preset(*look)),
                      "The colormap, the stretch and the range usual for such an image",
                      (IMAGE_NEEDED, ITSELF_NEEDED, ONE_IMAGE_NEEDED))
        self._colormap_menu.addSeparator()
        self._add(self._colormap_menu, "all colormaps", self._with_pane(self._offer_colormaps),
                  "Every colormap there is, to find one by its name", (IMAGE_NEEDED, ONE_IMAGE_NEEDED))
        self._colormap_menu.aboutToShow.connect(self._fill_colormap_menu)

        self._stretch_menu = self._submenu(menu, "stretch", (IMAGE_NEEDED, ONE_IMAGE_NEEDED))
        for key, (name, tip) in STRETCHES.items():
            if key == ZSCALE:  # (which finds its range itself, and stands among the ranges)
                continue
            action = self._stretch_menu.addAction(name)
            action.setCheckable(True)
            action.setStatusTip(tip)
            action.triggered.connect(lambda _on=False, key=key: self._choose("stretch", key))
            self._ticks[action] = lambda pane, key=key: pane.stretch_combo.currentText() == key

        ranges = self._submenu(menu, "range", IMAGE_NEEDED)
        for mode, name in RANGES.items():
            tip = "A range found in the background of the image, with a linear stretch" if mode == ZSCALE else AUTO_RANGES[mode].tip
            self._add(ranges, name, self._with_pane(lambda pane, mode=mode: pane.choose_range(mode)), tip,
                      (IMAGE_NEEDED, ONE_IMAGE_NEEDED), tick=lambda pane, mode=mode: pane._rule_in_use() == mode)
        ranges.addSeparator()
        self._add(ranges, "same range", **self._pressing("keep_range_switch"), tip=SAME_RANGE_TIP, needs=IMAGE_NEEDED)
        add("usual look", self._with_pane(lambda pane: pane.reset_display()),
            "The colormap, the stretch, the gamma and the range that are usual for this kind of image", (IMAGE_NEEDED, ONE_IMAGE_NEEDED))

        menu.addSeparator()
        over = self._submenu(menu, "on the picture", IMAGE_NEEDED)
        tips = {
            "beam": "The beam of the image in a corner: the smallest thing that it can show",
            "solar disk": "The outline of the Sun, where the coordinates of the image have it",
            "solar grid": SUN_GRID_TIP,
            "coordinate grid": GRID_TIP,
            "contours": "Lines of equal brightness, of this image or of another",
            "scale bar": SCALE_BAR_TIP,
        }
        for name, attribute in ON_PICTURE.items():
            self._add(over, name, **self._pressing(attribute), tip=tips[name], needs=IMAGE_NEEDED)
        add("title and labels", self._with_pane(lambda pane: pane.show_plot_customization_dialog()),
            "The title of the picture, what is written at its axes, its fonts, ticks and margins", IMAGE_NEEDED)

        menu.addSeparator()
        even = self._submenu(menu, "even out", IMAGE_NEEDED)
        self.radial_filter_actions, ways = {}, QActionGroup(self)  # (one of them is in use)
        tips = {
            "off": "The image as it is",
            "ratio": "Divided by the median brightness at each distance from the Sun",
            "nrgf": "Standard deviations from the median at each distance from the Sun "
                    "(normalizing radial graded filter, Morgan, Habbal and Woo 2006)",
            "fnrgf": "Standard deviations from a background that varies round the Sun, too "
                     "(Fourier normalizing radial graded filter, Druckmüllerová, Morgan and Habbal 2011)",
        }
        for mode, (name, _) in MODES.items():
            action = self.radial_filter_actions[mode] = ways.addAction(even.addAction(name))
            action.setCheckable(True)
            action.setStatusTip(tips[mode])
            action.triggered.connect(lambda _on=False, mode=mode: self._apply_to_current_tab("set_radial_filter", mode))
            self._ticks[action] = lambda pane, mode=mode: pane.radial_filter == mode
            self.needs(action, (IMAGE_NEEDED, ITSELF_NEEDED, ONE_IMAGE_NEEDED))
        self._heading(even, of=BACKGROUND_NEEDED)
        self._add(
            even, "subtract background",
            self._with_pane(lambda pane: pane.set_background_subtraction(not pane.background_subtracted)),
            "The image of LASCO, COR1 or COR2 less the F corona and the stray light stored with it: the K corona is left",
            (IMAGE_NEEDED, ITSELF_NEEDED, ONE_IMAGE_NEEDED, BACKGROUND_NEEDED), tick=lambda pane: pane.background_subtracted)

    def _choose(self, what, name):
        """Have the pane show the Stokes product, the stretch or the colormap ``name``."""
        self.settle_player(ends=False)
        pane = self.tab_widget.currentWidget()
        ways = {
            "stokes": pane.stokes_combo.setCurrentText, "stretch": pane.choose_stretch, "colormap": pane.cmap_combo.setCurrentText}
        ways[what](name)

    def _fill_stokes_menu(self):
        """What the planes of the image give: those of the polarization, and
        what is made of them. What is not in the image is greyed."""
        menu, combo = self._stokes_menu, self.tab_widget.currentWidget().stokes_combo
        menu.clear()
        for index in range(combo.count()):
            item, name = combo.model().item(index), combo.itemText(index)
            if index and _group_of_stokes(name) != _group_of_stokes(combo.itemText(index - 1)):
                menu.addSeparator()
            action = menu.addAction(product_name(name))
            action.setProperty("note", stokes_note(name))
            action.setCheckable(True)
            action.setChecked(name == combo.currentText())
            action.setEnabled(item.isEnabled())
            action.setStatusTip(item.toolTip())
            action.setToolTip("" if item.isEnabled() else item.toolTip())
            action.triggered.connect(lambda _on=False, name=name: self._choose("stokes", name))

    def _offer_colormaps(self, pane):
        """The list of them all, under its box on the page Display."""
        bring_up(pane.page, pane.cmap_combo)
        QTimer.singleShot(0, pane.cmap_combo.open_card)  # (once the page is laid out)

    def _fill_colormap_menu(self):
        """The colormaps offered first (of a difference they are others), and
        the one in use, if it is none of these."""
        menu, combo = self._colormap_menu, self.tab_widget.currentWidget().cmap_combo
        for action in menu.actions():
            if action is self._colormaps_from:
                break
            menu.removeAction(action)
            action.deleteLater()
        now = combo.currentText()
        for name in dict.fromkeys([*combo.preferred_items, now]):
            action = QAction(name, menu, checkable=True)
            action.setChecked(name == now)
            action.setStatusTip("The colours from the lowest value to the highest")
            action.triggered.connect(lambda _on=False, name=name: self._choose("colormap", name))
            menu.insertAction(self._colormaps_from, action)

    # ------------------------------------------------------------- Measure
    def _fill_measure_menu(self, menu):
        add = partial(self._add, menu)
        for name, tool, tip in (
            ("move", "pan_action", "Drag the picture, scroll to zoom, double-click to go closer"),
            ("region", "rect_action", "Drag on the picture to draw a rectangle, and see what is in it (Shift: a square)"),
            ("region ellipse", "ellipse_action", "Drag on the picture to draw an ellipse, and see what is in it (Shift: a circle)"),
            ("ruler", "ruler_action", "How far apart two places are on the sky"),
            ("profile", "profile_action", "The values along a line"),
            ("annotate", "annotate_action", "Text, arrows, boxes and ovals on the picture"),
        ):
            add(name, self._with_pane(lambda pane, tool=tool: getattr(pane, tool).trigger()), tip, IMAGE_NEEDED,
                tick=lambda pane, tool=tool: getattr(pane, tool).isChecked())
        self._heading(menu, "Annotations")
        add("annotate text", partial(self.annotate_with, "text"), "Click on the picture where it goes, and type", IMAGE_NEEDED)
        add("annotate arrow", partial(self.annotate_with, "arrow"), "Drag from its tail to its head", IMAGE_NEEDED)
        self._heading(menu, "Regions")
        add("fit a source", self.fit_2d_gaussian,
            "Fit a 2D Gaussian to the source in the selected region: its place, its size and its flux", REGION_NEEDED,
            why=lambda pane: pane.fits.why_not(pane.selected_region))
        add("delete", self.delete_selected, "Delete what is selected: a region, a measured line, annotations", IMAGE_NEEDED,
            words=self._words_of_delete, why=lambda pane: "" if self._selected(pane)[0] else SELECTED_NEEDED)
        add("delete regions", self.clear_regions, "Delete every region on this image", REGIONS_NEEDED)
        self.region_names_action = self._switch(
            menu, "region names", REGION_NAMES,
            "Write the names of the regions beside them where there are several, here and in figures")
        self.region_names_action.toggled.connect(self._show_region_names)
        self.region_names_action.triggered.connect(self._say_region_names)
        add("load regions", self.choose_regions, "Put the regions of a CASA (.crtf) or DS9 (.reg) file on this image",
            IMAGE_NEEDED)
        menu.addSeparator()
        add("noise box", self._with_pane(lambda pane: pane.show_rms_box_dialog()),
            "Move the box, away from the source, in which the noise of the image is measured", IMAGE_NEEDED,
            why=lambda pane: RADIO_NEEDED if pane.noise_box.isHidden() else "")

    @staticmethod
    def _selected(pane):
        """What Delete takes: (its name, what deletes it), ("", None) for nothing.
        One kind of thing is chosen at a time."""
        chosen, line = len(pane.chosen_annotations), pane.line_in_hand()
        if chosen:
            return "annotation" if chosen == 1 else f"{chosen} annotations", pane.delete_annotation
        if line is not None:
            return line, partial(pane.remove_line, line)
        return ("region", pane.delete_region) if pane.selected_region is not None else ("", None)

    def _words_of_delete(self, pane):
        words = f"{COMMANDS['delete'].name} {self._selected(pane)[0]}".rstrip()
        return f"{words}\t{shown_key('delete')}"

    def delete_selected(self):
        """Measure > Delete."""
        _what, delete = self._selected(self.tab_widget.currentWidget())
        if delete is not None:
            delete()
        else:
            self.statusBar().showMessage(SELECTED_NEEDED, 8000)

    # ---------------------------------------------------------------- Time
    def _fill_time_menu(self, menu):
        add = partial(self._add, menu, settles=False)  # (what plays goes on, from the image on screen)
        add("play", self._with_pane(lambda pane: pane.page.player.toggle()),
            "Show the images of the folder, or the channels of the cube, one after another, or stop", SERIES_NEEDED,
            words=lambda pane: f"{'Stop' if pane.page.player.playing else COMMANDS['play'].name}\t{shown_key('play')}")
        menu.addSeparator()
        for name, kind, step in (
            ("previous image", "prev", lambda pane: pane.step_by_button("prev")),
            ("next image", "next", lambda pane: pane.step_by_button("next")),
            ("first image", "first", lambda pane: pane._on_first_file()),
            ("last image", "last", lambda pane: pane._on_last_file()),
        ):
            add(name, self._with_pane(step), "Of those of the folder, in the order of their names or of their times",
                IMAGE_NEEDED, why=lambda pane, kind=kind: why_no_step(pane, kind))
        self._heading(menu, of=FREQUENCIES_NEEDED)
        for name, way in (("higher frequency", 1), ("lower frequency", -1)):
            add(name, self._with_pane(lambda pane, way=way: pane.timeline.step_frequency(way)),
                "The image taken at the same time, in this folder or in those beside it", FREQUENCIES_NEEDED)
        self._heading(menu, of=CUBE_NEEDED)
        for name, by in (("previous channel", -1), ("next channel", 1)):
            add(name, self._with_pane(lambda pane, by=by: pane.step_plane_by_key(by)),
                "Of those in the file, a cube of several frequencies or times", CUBE_NEEDED)
        add("go to channel", self._with_pane(lambda pane: pane.plane_stepper.ask()),
            "Type its number, its frequency or its time", CUBE_NEEDED)
        menu.addSeparator()
        add("find an image", self._with_pane(lambda pane: pane.find_image()),
            "By its time, its number, its frequency or a part of its name", IMAGE_NEEDED)
        add("which files", self._with_pane(lambda pane: pane.which_files()),
            "Which files of the folder to go through, by a part of their names", IMAGE_NEEDED)
        add("new images", self._with_pane(lambda pane: pane.timeline.follow(not pane.timeline.following)),
            "Go on to each new image as it is written into the folder", IMAGE_NEEDED,
            tick=lambda pane: pane.timeline.following,
            why=lambda pane: "" if pane.timeline.following else pane.timeline.why_not_follow())
        menu.addSeparator()
        self._add(menu, "light curves", self.show_time_series,
                  "The flux, the peak, the size and the place of a source through the folder, spectra, time–distance maps")

    # ------------------------------------------------------------- Combine
    def _fill_combine_menu(self, menu):
        add = partial(self._add, menu)
        key = shown_key("composite")
        add("composite", self._with_pane(lambda pane: pane.offer_composites()),
            "Several images in one picture, each at its place on the Sun: frequencies in colours, radio on an EUV image",
            IMAGE_NEEDED,
            # (with a composite the key goes between that and the image)
            words=lambda pane: COMMANDS["composite"].name + (f"\t{key}" if pane.composite is None else ""))
        add("this image alone", self._with_pane(lambda pane: pane.composite_or_image()),
            "This image without the others of the composite, and the composite again",
            (IMAGE_NEEDED, COMPOSITE_NEEDED), tick=lambda pane: pane.composite is not None and pane.shown_composite() is None)
        add("close composite", self._close_composite, "This image alone from now on, as it was before the composite",
            (IMAGE_NEEDED, COMPOSITE_NEEDED))
        menu.addSeparator()
        beside = partial(self._add, self._submenu(menu, "side by side"))
        for size, name in LAYOUTS.items():
            beside(name, self._with_pane(lambda pane, size=size: pane.page._layout_actions[size].trigger()),
                   "One picture in the window" if size == 1 else f"Room for {size} pictures, which can be moved together",
                   tick=lambda pane, size=size: pane.page.layout_size == size,
                   why=lambda pane, size=size: why_greyed(pane.page._layout_actions[size]))
        beside("other images beside", self._with_pane(lambda pane: pane.choose_beside()),
               "Choose them from any folder: each has a picture of its own, beside this one", IMAGE_NEEDED,
               why=lambda pane: NO_ROOM if len(pane.page.panes) >= MOST_BESIDE else "")
        self._heading(menu, "Difference")
        self.difference_actions = {}
        for kind, name in DIFFERENCES.items():
            self.difference_actions[kind] = add(
                name, partial(self._choose_difference, kind), {
                    "": "The image, and not its difference from another",
                    "running": "The image minus the one before it in time, at the same frequency (running difference)",
                    OVER: "The image minus the one so many images, or seconds, before it (running difference)",
                    "base": lambda pane: f"The image minus {pane.first_in_words()} (base difference)",
                    "ratio": lambda pane: f"The image divided by {pane.first_in_words()} (base ratio), blank where that is only noise",
                }[kind], IMAGE_NEEDED, settles=False, tick=lambda pane, kind=kind: difference_kind(pane) == kind)
        for name, kind, choose, tip in (
            ("minus this image", "this", "use_as_base", "Show the other images of the folder minus the one shown now"),
            ("minus another image", "other", "choose_base",
             "Show the images of the folder minus one that you choose, such as a mean of quiet times"),
        ):
            add(name, lambda choose=choose: getattr(self._pane_to_compare(), choose)(), tip, IMAGE_NEEDED, settles=False,
                tick=lambda pane, kind=kind: difference_kind(pane) == kind and pane.difference.kind != "ratio")

    def _choose_difference(self, kind):
        """Show the difference ``kind``. The one from the image before is on or
        off, as its key has it; that from the first is of the first, whichever
        was chosen before."""
        shown = difference_kind(self.tab_widget.currentWidget())
        if kind in ("base", "ratio"):
            self._pane_to_compare().compare_with("", ratio=kind == "ratio")
        else:
            self._show_difference("" if kind == shown == "running" else kind)

    # --------------------------------------------------------------- Tools
    def _fill_tools_menu(self, menu):
        add = partial(self._add, menu)
        for name, tool, tip in (
            ("spectrum viewer", "dynamic_spectrum_viewer", "Look at dynamic spectra (FITS files), clean them and measure bursts"),
            ("create spectra", "create_dynamic_spectra", "Make a dynamic spectrum (FITS) from Measurement Sets, here or on a server"),
            ("calibration tables", "caltable_visualizer", "Plot the gains of CASA bandpass and selfcal tables, and crossphase files"),
        ):
            add(name, partial(self._launch_pipeline_tool, tool), tip)
        menu.addSeparator()
        add("convert files", self.show_convert_files,
            "New files of one image or of many: in K or Jy/beam, in Solar XY or RA/Dec, of one Stokes plane, as FITS files or CASA images")
        add("move the sun", self.show_phase_shift_dialog,
            "New files of one image or of many with the Sun where it was in truth (solar phase centre shift)")
        menu.addSeparator()
        add("calculator", self.show_radio_calculator,
            "Plasma frequency and height, drifting bursts, beams and temperatures, the Sun on a date")
        add("log files", partial(self._launch_pipeline_tool, "log_viewer"),
            "Read, search and follow a log: of the SIMPL pipeline, of CASA or of any program")

    # ---------------------------------------------------------------- Help
    def _fill_help_menu(self, menu):
        add = partial(self._add, menu)
        add("first steps", self.show_first_steps,
            "Cards on the window itself show the main things, one after the other")
        add("find a command", self.show_command_palette,
            "Any command, setting, colormap, tab or image by a few letters of its name")
        add("keyboard shortcuts", self.show_keyboard_shortcuts, "Every key and mouse gesture, with a field to find one")
        add("example", self._with_pane(lambda pane: pane.open_example()),
            "Images of a made-up burst at several frequencies, and its spectrum, to try things on")
        menu.addSeparator()
        add("what's new", self.show_whats_new, "The main new things, a picture of each, and where they are")
        add("where is it now", self.show_where_is_it,
            "What you know from an earlier version: what it is called now, and where it is")
        menu.addSeparator()
        add(
            "messages", self.show_log_console, "What SolarViewer prints and logs, as it comes, and where its log file is")
        add("report", self.show_report,
            "Your words, the version and the latest messages, to paste into a page on GitHub: nothing is sent by itself")
        add("updates", self.show_update_dialog, "See whether there is a newer version, and install it")
        add("about", self.show_about_dialog, "Its version, what it runs on, who made it, and the licences")

    # ------------------------------------------------------------- opening
    def open_image(self):
        """Open a FITS file or CASA image in the current tab (File menu)."""
        current_tab = self.tab_widget.currentWidget()
        if current_tab:
            current_tab.select_file_or_directory()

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
            action.setData(path)
            action.setToolTip(as_typed(f"{path}\nRight click: open it in a new tab"))
            action.setStatusTip(f"{path} · right click: open it in a new tab")
            action.triggered.connect(lambda _=False, path=path: self.open_recent_image(path))
        if menu.findChild(RecentMore) is None:
            RecentMore(menu, partial(self.open_path, new_tab=True))

    def _fill_recent_menu(self):
        """File > Open recent: the images opened lately, newest first."""
        menu = self.recent_menu
        menu.clear()
        paths = recent_images()
        self.add_recent(menu, paths)
        if not paths:
            menu.addAction(NONE_OPENED).setEnabled(False)
        menu.addSeparator()
        menu.addAction(self.commands["forget recent files"])

    def _clear_recent(self):
        clear_recent_images()
        self.refresh_welcome()

    def open_recent_image(self, path):
        """Open ``path`` where it belongs (File > Open recent)."""
        return self.open_path(path, chosen=True)

    def open_path(self, path, tab=None, new_tab=False, chosen=False):
        """Open the local ``path`` where it belongs: a dynamic spectrum in
        the dynamic spectrum viewer, a region file on the image of ``tab``,
        an image, or the first one of a folder, in ``tab``, else in the
        current tab (in a new one if that shows an image from a server or,
        with ``new_tab``, any image). One that the user has ``chosen`` does not
        take the place of an image of another instrument: it opens in a new
        tab, with a line that puts it on that one or beside it. What is marked on
        the example does not go to an image of the user's own, nor the other way
        round: that opens in a new tab, too. Every way of
        opening a file comes through here or ``open_paths``. Returns whether
        it loaded (None if the user cancelled), as ``open_image_path``."""
        kind, found = self._look_into(path)
        if kind != IMAGE:
            return self._open_no_image(kind, found, tab.batch_refused if tab is not None else None, tab)
        if tab is None:
            tab = self.tab_widget.currentWidget()
            if tab is None or getattr(tab, "_is_remote_mode", False) or (new_tab and tab.imagename):
                tab = self.add_new_tab(os.path.basename(found.rstrip("/")))
        another = chosen and is_of_another(tab, found)
        if another or would_take_marks_along(tab, found):
            opened = self._open_in_own_tab(found, None, None)
            if opened and another:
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
                    if every and (left := total - number):
                        self.statusBar().showMessage(f"Stopped: {left:,} more {'was' if left == 1 else 'were'} not opened", 8000)
                    break
                if opened and not every:
                    break
        if refused:
            self.say_unopened(refused, total)

    def _ask_about_many(self, count):
        """Whether to open all of ``count`` files (True), or the first image
        alone (False); None if the user cancelled."""
        title = f"Open {count:,} files?"
        box = message_box(
            self, QMessageBox.Question, title,
            "Each image opens in a tab of its own and stays in memory. With the first "
            "one open, the keys ] and [ step through the others in its folder.",
            buttons=QMessageBox.NoButton,
        )
        every = box.addButton(f"Open all {count:,}", QMessageBox.ActionRole)
        first = box.addButton("Open the first", QMessageBox.AcceptRole)
        stop = box.addButton("Cancel", QMessageBox.RejectRole)
        stop.setObjectName("GhostButton")
        box.setDefaultButton(first)
        box.setEscapeButton(stop)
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
            self.statusBar().showMessage("Stopped: nothing was opened")
            return None
        if refused is None:
            self.say_unopened([(found, None)])
        else:
            refused.append((found, None))
        return False

    def say_unopened(self, refused, total=1, title=None):
        """Why some of the ``total`` paths did not open: ``refused`` has the
        reason of each, and its details or None. Of one the banner has it; of
        several how many they are (or the ``title``), and a list behind that."""
        reasons = [reason for reason, _ in refused]
        if title is None:
            title = "" if total == 1 else files_not_opened(len(refused), total)
        if len(reasons) == 1:
            said = (title, reasons[0]) if title else (reasons[0], "")
            fault(self, *said, detail=refused[0][1], about=THE_IMAGE)
            return

        def show():
            message = "\n\n".join(reasons[:SAID_AT_ONCE])
            if len(reasons) > SAID_AT_ONCE:
                message += f"\n\nThe details list all {len(reasons):,}."
                in_details = refused
            else:
                in_details = [(reason, details) for reason, details in refused if details]
            show_warning(self, title, message, "\n\n".join("\n".join(filter(None, item)) for item in in_details))

        fault(self, title, link=("Show why…", show), about=THE_IMAGE)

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
            said = self.statusBar().currentMessage()  # (why it goes again)
            self.close_tab(self.tabs.index(tab.page))
            if before in self.tabs:
                self.tab_widget.setCurrentWidget(before)
            self.statusBar().showMessage(said)
        return shown
