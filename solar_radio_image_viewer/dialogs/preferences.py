"""
The preferences window (Edit > Preferences…): how the windows look, how
images open, what is looked for at the start, and what is kept on this computer.
"""

import os
import sys

from PyQt5.QtCore import QSettings, Qt, QTimer
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.places import menu_path
from ..processing.casa_data import LOOK_FOR_NEWER, looks_by_itself
from ..ui.app import LARGEST_UI_SCALE, SETTINGS, display_scale, saved_window_system, smallest_ui_scale
from ..ui.busy import busy
from ..ui.controls import Switch
from ..ui.errors import ask
from ..ui.geometry import available_size, fit_width_to_text, needed_height
from ..ui.looks import (
    GAMMA_MAX,
    GAMMA_MIN,
    RADIO_COLORMAPS,
    USUAL_CMAP,
    USUAL_GAMMA,
    USUAL_STRETCH,
    usual_look,
)
from ..ui.recent_files import REOPEN_AT_START
from ..ui.searchable_combobox import ColormapSelector
from ..ui.stretch_combo import StretchCombo
from ..ui.styles import (
    CONTROL_HEIGHT,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    set_hand_cursor,
    theme_manager,
)
from ..ui.widgets import DecimalSpinBox, ScrollPage, button_bar, dialog_layout, segmented
from ..utils.saved_settings import saved
from ..utils.update_checker import CHECK_AT_STARTUP
from .form import field_label, form_block

THEME, UI_SCALE, WINDOW_SYSTEM = "theme", "ui_scale_factor", "window_system"  # the settings

THEMES = (("Dark", theme_manager.DARK), ("Light", theme_manager.LIGHT))
WINDOW_SYSTEM_CHOICES = (
    ("Automatic", "auto"),
    ("X11 (XWayland)", "x11"),
    ("Wayland", "wayland"),
)
LARGEST_SCALE = round(LARGEST_UI_SCALE * 100)  # %
SCALES = (75, 100, 125, 150, 175)  # the quick choices, %

LONGEST = "Window system"  # the longest row name of the tabs, so that their fields line up

# The tabs, and what somebody who looks for one in the finder may call what it has
TABS = {
    "Appearance": "theme dark light size bigger larger smaller text letters font zoom of everything ui scale window system x11 wayland",
    "Images": "usual look colormap stretch gamma instruments presets scroll zoom timeline strip",
    "Startup": "start last session reopen updates casa data newer download",
    "Storage": "cache clear delete free disk full space downloads kept copies previews masks",
}


class PreferencesDialog(QDialog):
    """SolarViewer's preferences, over its main window (``parent``).

    OK keeps what was changed here and nothing else: the theme, the menus'
    switches and the check for updates can be changed in other places while
    this window is open. The UI scale and the window system wait for the next
    start, so OK then offers a restart.
    """

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.setMinimumWidth(480)
        self.settings = QSettings(*SETTINGS)
        self._choices = []  # (setting, what gives its value here, that value as the window opened)

        layout = dialog_layout(self)
        self.tabs = QTabWidget()
        for name, make in zip(TABS, (self._appearance_tab, self._images_tab, self._startup_tab, self._storage_tab)):
            self.tabs.addTab(make(), name)
        self.tabs.currentChanged.connect(self._tab_shown)
        layout.addWidget(self.tabs, 1)
        box, _ = button_bar(primary=("OK", self._save_and_close), secondary=("Cancel", self.reject))
        layout.addWidget(box)
        set_hand_cursor(self)

    def showEvent(self, event):
        """As tall as its hints need at its least width, and never shorter."""
        super().showEvent(event)
        if event.spontaneous():  # (back from being minimised)
            return
        height = needed_height(self, self.minimumWidth())
        room = int(available_size(self).height() * 0.9)
        if height > room:
            # A large scale on a small screen, which is changed here: the tabs
            # scroll, and OK stays on the screen
            for index in range(self.tabs.count()):
                name, page = self.tabs.tabText(index), self.tabs.widget(index)
                self.tabs.removeTab(index)
                self.tabs.insertTab(index, ScrollPage(page), name)
            self.tabs.setCurrentIndex(0)
            height = room
        self.setMinimumHeight(height)
        self.resize(self.width(), height)

    def show_tab(self, name):
        """Show the tab ``name``, one of TABS."""
        self.tabs.setCurrentIndex(list(TABS).index(name))

    # --------------------------------------------------------------- the tabs

    @staticmethod
    def _tab():
        """An empty tab and its layout, its rows clear of the tab bar."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, SPACE_M, 0, 0)
        layout.setSpacing(SPACE_L)
        return tab, layout

    @staticmethod
    def _name(text):
        """A row's name, level with the first line of what is beside it."""
        label = field_label(text)
        label.setMinimumHeight(CONTROL_HEIGHT)
        return label

    @staticmethod
    def _hint(text):
        label = QLabel(text)
        label.setObjectName("Hint")
        label.setWordWrap(True)
        return label

    def _appearance_tab(self):
        tab, layout = self._tab()
        grid = form_block(layout, longest=LONGEST)

        grid.addWidget(field_label("Theme"), 0, 0)
        self.theme_buttons = {}
        for name, theme in THEMES:
            button = QPushButton(name)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setAutoDefault(False)
            button.setToolTip(f"The {theme} theme, in every window (Ctrl+D switches between the two)")
            self.theme_buttons[theme] = button
        self.theme_buttons[theme_manager.current_theme].setChecked(True)
        grid.addWidget(segmented(self.theme_buttons.values()), 0, 1, Qt.AlignLeft)
        self._keep(THEME, lambda: next(t for t, b in self.theme_buttons.items() if b.isChecked()))

        grid.addWidget(self._name("UI scale"), 1, 0, Qt.AlignTop)
        grid.addLayout(self._scale_choice(), 1, 1)

        waiting = "The UI scale changes when SolarViewer starts again."
        if sys.platform.startswith("linux"):
            grid.addWidget(self._name("Window system"), 2, 0, Qt.AlignTop)
            grid.addLayout(self._window_system_choice(), 2, 1)
            waiting = "The UI scale and the window system change when SolarViewer starts again."
        layout.addWidget(self._hint(waiting))
        layout.addStretch()
        return tab

    def _scale_choice(self):
        """The size of everything drawn, in percent."""
        lowest = round(smallest_ui_scale(display_scale()) * 100)
        # (a saved value the display cannot show is not the one in use)
        percent = round(saved(UI_SCALE, 1.0) * 100)
        tip = f"The size of text and controls in every window, from {lowest}% to {LARGEST_SCALE}%"

        self.scale_slider = QSlider(Qt.Horizontal)
        self.scale_slider.setRange(lowest, LARGEST_SCALE)
        self.scale_slider.setSingleStep(5)
        self.scale_slider.setPageStep(10)
        self.scale_slider.setTickInterval(25)
        self.scale_slider.setTickPosition(QSlider.TicksBelow)
        self.scale_slider.setValue(percent)
        self.scale_slider.setToolTip(tip)
        self.scale_spinbox = QSpinBox()
        self.scale_spinbox.setRange(lowest, LARGEST_SCALE)
        self.scale_spinbox.setSingleStep(5)
        self.scale_spinbox.setSuffix("%")
        self.scale_spinbox.setValue(percent)
        self.scale_spinbox.setToolTip(tip)
        fit_width_to_text(self.scale_spinbox, "200%")

        self.scale_buttons = {}
        for scale in SCALES:
            if scale < lowest:
                continue
            button = QPushButton(f"{scale}%")
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setToolTip("The usual size" if scale == 100 else f"{scale}% of the usual size")
            button.clicked.connect(lambda _checked, scale=scale: self._show_scale(scale))
            self.scale_buttons[scale] = button

        self.scale_slider.valueChanged.connect(self._show_scale)
        self.scale_spinbox.valueChanged.connect(self._show_scale)
        self._show_scale(self.scale_spinbox.value())
        self._keep(UI_SCALE, lambda: self.scale_spinbox.value() / 100)

        block = QVBoxLayout()
        block.setSpacing(SPACE_S)
        row = QHBoxLayout()
        row.setSpacing(SPACE_M)
        row.addWidget(self.scale_slider, 1)
        row.addWidget(self.scale_spinbox)
        block.addLayout(row)
        block.addWidget(segmented(self.scale_buttons.values()), 0, Qt.AlignLeft)
        block.addWidget(self._hint(f"The smallest this display can show is {lowest}%."))
        return block

    def _show_scale(self, percent):
        """``percent`` in the slider, the box and the quick choices."""
        for widget in (self.scale_slider, self.scale_spinbox):
            widget.blockSignals(True)
            widget.setValue(percent)
            widget.blockSignals(False)
        for scale, button in self.scale_buttons.items():
            button.setChecked(scale == percent)

    def _window_system_choice(self):
        """Wayland or X11, for the next start."""
        self.window_system = QComboBox()
        for label, value in WINDOW_SYSTEM_CHOICES:
            self.window_system.addItem(label, value)
        self.window_system.setCurrentIndex(self.window_system.findData(saved_window_system()))
        self.window_system.setToolTip("What draws SolarViewer's windows on the screen")
        self._keep(WINDOW_SYSTEM, self.window_system.currentData)

        block = QVBoxLayout()
        block.setSpacing(SPACE_S)
        row = QHBoxLayout()
        row.setSpacing(SPACE_M)
        row.addWidget(self.window_system)
        now = {"wayland": "Wayland", "xcb": "X11"}.get(QApplication.platformName())
        if now:
            in_use = QLabel(f"In use now: {now}")
            in_use.setObjectName("Hint")
            row.addWidget(in_use)
        row.addStretch()
        block.addLayout(row)
        block.addWidget(self._hint(
            "Wayland gives sharper text on scaled screens, but windows get a plain title bar and "
            "cannot bring themselves to the front. Automatic uses Wayland on GNOME when a screen "
            "is scaled."
        ))
        if os.environ.get("QT_QPA_PLATFORM"):
            # (set by the user: the application never leaves its own there)
            block.addWidget(self._hint("QT_QPA_PLATFORM is set where SolarViewer starts, and wins over this."))
        return block

    def _images_tab(self):
        tab, layout = self._tab()
        stretch, cmap, gamma = usual_look()
        grid = form_block(layout, "How an image opens", longest=LONGEST)

        grid.addWidget(field_label("Colormap"), 0, 0)
        self.cmap = ColormapSelector(preferred_items=RADIO_COLORMAPS)
        self.cmap.setCurrentText(cmap)
        self.cmap.setToolTip("The colormap an image opens with")
        grid.addWidget(self.cmap, 0, 1)
        self._keep(USUAL_CMAP[0], self.cmap.currentText)

        grid.addWidget(field_label("Stretch"), 1, 0)
        self.stretch = StretchCombo()
        self.stretch.setCurrentText(stretch)
        self.stretch.setToolTip("The stretch an image opens with")
        self._keep(USUAL_STRETCH[0], self.stretch.currentText)
        self.gamma = DecimalSpinBox()
        self.gamma.setRange(GAMMA_MIN, GAMMA_MAX)
        self.gamma.setSingleStep(0.1)
        self.gamma.setValue(gamma)
        fit_width_to_text(self.gamma, "0.00")
        self._keep(USUAL_GAMMA[0], self.gamma.value)
        gamma_label = field_label("Gamma")
        gamma_label.setMinimumWidth(0)

        def follow_stretch():
            power = self.stretch.currentText() == "power"
            gamma_label.setEnabled(power)
            self.gamma.setEnabled(power)
            self.gamma.setToolTip(
                "The power of the Power stretch: below 1 brings out what is faint"
                if power
                else "Only the Power stretch has a gamma"
            )

        self.stretch.currentIndexChanged.connect(follow_stretch)
        follow_stretch()
        row = QHBoxLayout()
        row.setSpacing(SPACE_M)
        row.addWidget(self.stretch, 1)
        row.addWidget(gamma_label)
        row.addWidget(self.gamma)
        grid.addLayout(row, 1, 1)
        grid.addWidget(self._hint(
            "In a new tab, or after an image that had the look of its instrument. The next images of a "
            "tab keep what the tab shows."
        ), 2, 1)

        # Switches of the menus, in the menus' words
        from ..core.menus import AUTO_PRESETS, SCROLL_ZOOM, TIMELINE  # (core imports the dialogs)

        self.switches = {}
        for setting in (AUTO_PRESETS, SCROLL_ZOOM, TIMELINE):
            action = self.parent().switches[setting]
            self.switches[setting] = self._switch(
                layout, setting, action.text(), f"{action.statusTip()}.", action.isChecked()
            )
        layout.addStretch()
        return tab

    def _startup_tab(self):
        tab, layout = self._tab()
        grid = form_block(layout, longest=LONGEST)
        grid.addWidget(self._name("Start with"), 0, 0, Qt.AlignTop)
        self.start_choices = []
        for text, tip in (
            ("An empty window", "The start page, with the recent files and the last session to open from"),
            ("The last session", "The tabs and images that were open when SolarViewer was last closed, as they were"),
        ):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setAutoDefault(False)
            button.setToolTip(tip)
            self.start_choices.append(button)
        reopens = self.settings.value(REOPEN_AT_START, False, type=bool)
        self.start_choices[reopens].setChecked(True)
        self._keep(REOPEN_AT_START, self.start_choices[1].isChecked)
        grid.addWidget(segmented(self.start_choices), 0, 1, Qt.AlignLeft)
        grid.addWidget(self._hint(
            "Started with a file, SolarViewer opens that. After a crash it starts empty, and offers what was open."
        ), 1, 1)

        self.check_updates = self._switch(
            layout,
            CHECK_AT_STARTUP,
            "Check for updates when SolarViewer starts",
            "One short question to PyPI (or, for a copy from git, to its remote) at each start. "
            f"Off: nothing is asked; {menu_path('updates')} still looks.",
        )
        itself = looks_by_itself()
        self.look_for_casa_data = self._switch(
            layout,
            LOOK_FOR_NEWER,
            "Let CASA look for newer data as SolarViewer starts",
            "Its tables of the Earth's rotation, at most once a day: the start waits for the "
            "download, a minute at times. Off: they stay as they are, and coordinates of later "
            "observations lose precision."
            if itself
            else "CASA is not installed."
            if itself is None
            else "Turned off for all that uses CASA, in its own configuration (~/.casa/config.py).",
            None if itself else False,
        )
        self.look_for_casa_data.setEnabled(bool(itself))
        layout.addStretch()
        return tab

    def _storage_tab(self):
        tab, layout = self._tab()
        grid = form_block(layout, longest=LONGEST)
        grid.addWidget(field_label("Space in use"), 0, 0)
        self.space = QLabel()
        clear = QPushButton("See what it is…")
        clear.setToolTip("What is kept, how much each of it takes, and to clear some or all of it")
        clear.setAutoDefault(False)
        clear.clicked.connect(self.parent().show_cache_manager)
        row = QHBoxLayout()
        row.setSpacing(SPACE_M)
        row.addWidget(self.space)
        row.addWidget(clear)
        row.addStretch()
        grid.addLayout(row, 0, 1)
        grid.addWidget(self._hint(
            "Files opened from servers, pictures of the Sun and other downloads, previews, and the masks drawn on "
            "dynamic spectra are kept on this computer: the next time they are there at once. What is cleared is "
            "fetched or made again when it is needed. Only masks are gone for good."
        ), 1, 1)
        layout.addStretch()
        return tab

    def _tab_shown(self, index):
        if self.tabs.tabText(index) == "Storage":  # (not before: there may be many files)
            self.measure_space()

    def measure_space(self):
        """Say how much is kept, once it is known."""
        self.space.setText(self.space.text() or "Measuring…")
        self.parent().measure_caches(self._say_space)

    def _say_space(self, size):
        self.space.setText(size or "Could not be measured")

    def _switch(self, layout, setting, text, hint, on=None):
        """A switch added to ``layout`` with what it does under it; ``on``: as
        the setting has it, if not given."""
        switch = Switch(text)
        switch.setToolTip(hint)
        switch.setChecked(self.settings.value(setting, True, type=bool) if on is None else on)
        self._keep(setting, switch.isChecked)
        block = QVBoxLayout()
        block.setSpacing(SPACE_XS)
        block.addWidget(switch)
        block.addWidget(self._hint(hint))
        layout.addLayout(block)
        return switch

    # ---------------------------------------------------------------- keeping

    def _keep(self, setting, value):
        """``value()`` is what is chosen here for ``setting``."""
        self._choices.append((setting, value, value()))

    def _save_and_close(self):
        """Keep what was changed here, and put it to work."""
        changed = {setting: value() for setting, value, before in self._choices if value() != before}
        for setting, value in changed.items():
            if setting in self.switches:
                self.parent().switches[setting].setChecked(value)  # (which keeps it)
            else:
                self.settings.setValue(setting, value)
        if THEME in changed:
            with busy("Applying the theme…", self):
                theme_manager.set_theme(changed[THEME])
        if {USUAL_CMAP[0], USUAL_STRETCH[0], USUAL_GAMMA[0]} & set(changed):
            for pane in self.parent().all_panes():
                if pane.current_image_data is None:
                    pane.take_usual_look()

        waiting = []
        if UI_SCALE in changed:
            waiting.append(f"the UI scale to {round(changed[UI_SCALE] * 100)}%")
        if WINDOW_SYSTEM in changed:
            waiting.append(f"the window system to {self.window_system.currentText()}")
        restart = waiting and ask(
            self,
            "Restart SolarViewer now?",
            f"Starting again changes {' and '.join(waiting)}. The images that are open come back.",
            "Restart now",
            "Later",
            loses=False,
        )
        self.accept()
        if restart:
            QTimer.singleShot(0, self.parent().restart)
