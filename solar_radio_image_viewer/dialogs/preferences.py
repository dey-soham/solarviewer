"""
The preferences window (Edit > Preferences…): how SolarViewer looks, how images
open, how it starts and works, and what it keeps on this computer, a page each.

There is no OK: what is changed here acts, and is kept, at once. The size of
everything and the window system wait for the next start; that is said where they
are chosen, with a link that starts SolarViewer again. What can be changed in other
places too (the theme with Ctrl+D, the look for updates in its own window) is shown
as it is now, while this window is open as well.
"""

import multiprocessing
import os
import sys
from functools import partial

import matplotlib
from PyQt5.QtCore import QEvent, QRectF, QSettings, QSize, Qt, QTimer
from PyQt5.QtGui import QImage, QPainter, QPainterPath, QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.places import menu_path
from ..processing.casa_data import LOOK_FOR_NEWER, looks_by_itself
from ..processing.example_data import one_image
from ..processing.norms import stretch_norm
from ..processing.ranges import display_range, range_found
from ..ui.app import (
    LARGEST_UI_SCALE,
    SETTINGS,
    display_scale,
    saved_window_system,
    smallest_ui_scale,
    ui_scale_in_use,
    window_system_in_use,
)
from ..ui.batch import PROCESSES
from ..ui.busy import busy
from ..ui.controls import Switch
from ..ui.geometry import fit_width_to_text
from ..ui.item_delegates import NOTE_ROLE
from ..ui.looks import (
    GAMMA_MAX,
    GAMMA_MIN,
    LOWER_RESOLUTION,
    RADIO_COLORMAPS,
    USUAL_CMAP,
    USUAL_GAMMA,
    USUAL_RANGE,
    USUAL_STRETCH,
    usual_look,
    usual_rule,
)
from ..ui.messages import Banner
from ..ui.recent_files import REOPEN_AT_START
from ..ui.saving import ALWAYS, save_folder
from ..ui.searchable_combobox import ColormapSelector
from ..ui.stretch_combo import StretchCombo
from ..ui.styles import (
    FONT_BODY,
    RADIUS,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    set_hand_cursor,
    text_font,
    theme_manager,
)
from ..ui.widgets import DecimalSpinBox, PathEdit, segmented
from ..ui.work_window import Rows, _KeepsItsSize
from ..utils.saved_settings import saved
from ..utils.update_checker import CHECK_AT_STARTUP
from .cache_manager import StoragePage
from .settings_page import Beside, SettingRow, SettingsPage, hint

# The settings
THEME, UI_SCALE, WINDOW_SYSTEM, LESS_MOVEMENT = "theme", "ui_scale_factor", "window_system", "ui/reduce_motion"

THEMES = (("Dark", theme_manager.DARK), ("Light", theme_manager.LIGHT))
WINDOW_SYSTEMS = (("Automatic", "auto"), ("X11", "x11"), ("Wayland", "wayland"))
LARGEST_SCALE = round(LARGEST_UI_SCALE * 100)  # %
SCALES = (75, 100, 125, 150, 175)  # %: the quick choices are the first four that a display can show
SAMPLE = 132  # pixels: the side of the picture that shows the look of images

# The pages, and the settings on them that the finder leads to, with what somebody may
# call them who looks for one. (The switches of the menus are found by themselves.)
PAGES = {
    "Look": {
        "Theme": "dark light appearance",
        "Size of text and controls": "ui scale bigger larger smaller letters font zoom of everything",
        "Less movement": "animation motion reduce",
    },
    "Images": {
        "How images open": "usual look default colormap stretch gamma range",
        "Read large images at a lower resolution": "fast load",
    },
    "Starting": {
        "SolarViewer opens with": "startup start page empty window last session reopen",
        "Look for a new version of SolarViewer": "startup updates check",
        "Let CASA look for newer data": "startup casadata measures download",
    },
    "Work": {
        "Images worked on at once": "processes cores parallel at a time video conversion",
        "Folder to save in": "save where output directory",
    },
    "Storage": {},
    "Advanced": {"Window system": "x11 wayland"},
}
if not sys.platform.startswith("linux"):  # (where there is one window system to choose from)
    del PAGES["Advanced"]


def _side_by_side(*widgets):
    """The ``widgets`` in one line, from the left."""
    whole = QWidget()
    line = QHBoxLayout(whole)
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(SPACE_S)
    for widget in widgets:
        line.addWidget(widget)
    if not any(widget.sizePolicy().expandingDirections() & Qt.Horizontal for widget in widgets):
        line.addStretch()
    return whole


def _rounded(image, label):
    """The QImage ``image`` as large as the square ``label``, with round corners."""
    ratio, side = label.devicePixelRatioF(), label.width()
    picture = QPixmap(round(side * ratio), round(side * ratio))
    picture.setDevicePixelRatio(ratio)
    picture.fill(Qt.transparent)
    painter = QPainter(picture)
    painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    corners = QPainterPath()
    corners.addRoundedRect(QRectF(0, 0, side, side), RADIUS, RADIUS)
    painter.setClipPath(corners)
    painter.drawImage(QRectF(0, 0, side, side), image)
    painter.end()
    return picture


class PreferencesDialog(_KeepsItsSize, QDialog):
    """SolarViewer's preferences, over its main window (``parent``)."""

    least = QSize(580, 340)

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.settings = QSettings(*SETTINGS)
        self.rows = {}  # what sets it, by the name of a setting
        self._elsewhere = []  # (what shows a setting that can be changed elsewhere, what reads it)
        self._pages = {}  # those that have been shown, by their names
        self._makers = {
            "Look": self._look_page, "Images": self._images_page, "Starting": self._starting_page,
            "Work": self._work_page, "Storage": self._storage_page, "Advanced": self._advanced_page,
        }

        self.pages = QListWidget()
        self.pages.setObjectName("NavList")
        self.pages.setAccessibleName("Pages")
        self.pages.addItems(PAGES)
        kept = QLabel("What you change is kept at once.")
        kept.setObjectName("Caption")
        kept.setWordWrap(True)
        kept.setContentsMargins(SPACE_M + 3, 0, 0, 0)  # (in line with the names of the pages: Qt puts 3 px before them)
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(168)
        column = QVBoxLayout(sidebar)
        column.setContentsMargins(SPACE_M, SPACE_L, SPACE_M, SPACE_L)
        column.addWidget(self.pages, 1)
        column.addWidget(kept)

        self.stack = QStackedWidget()
        whole = QHBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(sidebar)
        whole.addWidget(self.stack, 1)
        self.pages.currentRowChanged.connect(self._show_page)
        self.pages.setCurrentRow(0)
        theme_manager.register_callback(self._follow_theme)
        set_hand_cursor(self)
        self._open_as_left("preferences", (840, 560))

    def show_page(self, name, setting=""):
        """Show the page ``name``, one of PAGES (from then on its controls are there),
        and give the keys to one ``setting`` on it."""
        self.pages.setCurrentRow(list(PAGES).index(name))
        if setting:
            row = self.rows[setting]
            self.stack.currentWidget().ensureWidgetVisible(row)
            next(part for part in row.findChildren(QWidget) if part.focusPolicy() & Qt.TabFocus).setFocus(Qt.TabFocusReason)

    def step_tab(self, step):
        """Ctrl+Tab and Ctrl+Shift+Tab (ui/app_keys.py): the next page, or the one before."""
        self.pages.setCurrentRow((self.pages.currentRow() + step) % self.pages.count())

    def _show_page(self, row):
        name = list(PAGES)[row]
        if name not in self._pages:  # (all of them at once took as long as the rest of the window)
            page = self._pages[name] = self._makers[name]()
            self.stack.addWidget(page)
            set_hand_cursor(page)
        self.stack.setCurrentWidget(self._pages[name])
        if name == "Storage":  # (not before: there may be many files)
            self.measure_space()

    def _add(self, group, name, says, control):
        """A row of ``group`` for the setting ``name``. Returns it."""
        row = self.rows[name] = group.add(SettingRow(name, says, control))
        return row

    # ---------------------------------------------------------------- keeping

    def _keep(self, setting, value):
        self.settings.setValue(setting, value)

    def changeEvent(self, event):
        """Back here from another window, which may have changed the same setting."""
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            for show, read in self._elsewhere:
                show(read())

    def _follow_theme(self, theme):
        self.theme_buttons[theme].setChecked(True)

    def _switch(self, group, setting, name, says, on=True):
        """A row of ``group`` that switches ``setting``, which is ``on`` until it is
        switched. Returns its switch."""
        switch = Switch()
        switch.setChecked(saved(setting, on))
        switch.toggled.connect(partial(self._keep, setting))
        self._elsewhere.append((switch.setChecked, partial(saved, setting, on)))
        self._add(group, name, says, switch)
        return switch

    def _waits_for_restart(self, row):
        """The line beneath the choice of ``row`` that says that it waits for the next
        start, and has the way to have it now."""
        note = Banner()
        note.close_button.hide()
        row.beneath.addWidget(note)
        return note

    def _say_that_it_waits(self, note, waits):
        if waits:
            note.say(
                "Changes when SolarViewer starts again. What is open comes back.",
                "info", ("Restart now", partial(self._restart, note)),
            )
        else:
            note.hide()

    def _restart(self, note):
        self._say_that_it_waits(note, True)  # (still so if the closing is called off)
        QTimer.singleShot(0, self.parent().restart)

    # ------------------------------------------------------------------- Look

    def _look_page(self):
        page = SettingsPage("Look", parent=self.stack)
        group = page.add_group()

        track = segmented([name for name, _theme in THEMES])
        self.theme_buttons = dict(zip((theme for _name, theme in THEMES), track.findChildren(QPushButton)))
        self.theme_buttons[theme_manager.current_theme].setChecked(True)
        track.chosen.connect(self._take_theme)
        self._add(group, "Theme", "Of every window. Ctrl+D changes it from anywhere.", track)

        self._size_row(group)
        self.less_movement = self._switch(
            group, LESS_MOVEMENT, "Less movement",
            "Switches, menus and what folds open change at once instead of gliding.", on=False,
        )
        return page

    def _take_theme(self, index):
        theme = THEMES[index][1]
        self._keep(THEME, theme)
        with busy("Applying the theme…", self):
            theme_manager.set_theme(theme)

    def _size_row(self, group):
        """The size of everything drawn, in percent: the usual ones as words, any
        other as a number."""
        lowest = round(smallest_ui_scale(display_scale()) * 100)
        # (a saved value the display cannot show is not the one in use)
        percent = min(max(round(saved(UI_SCALE, 1.0) * 100), lowest), LARGEST_SCALE)
        self.sizes = [scale for scale in SCALES if scale >= lowest][:4]
        self.size_choice = segmented([*(f"{scale}%" for scale in self.sizes), "Other"])
        self.other_size = QSpinBox()
        self.other_size.setRange(lowest, LARGEST_SCALE)
        self.other_size.setSingleStep(5)
        self.other_size.setSuffix("%")
        self.other_size.setKeyboardTracking(False)  # (typed, it is the whole number that counts)
        self.other_size.setAccessibleName("Size in percent")
        self.other_size.setValue(percent)
        fit_width_to_text(self.other_size, "200%")
        row = self._add(
            group, "Size of text and controls",
            f"In every window. The smallest that this screen can show is {lowest}%, the largest {LARGEST_SCALE}%.",
            self.size_choice,
        )
        self.size_sample = QLabel("Text will be as large as this.")
        self.size_line = _side_by_side(self.other_size, self.size_sample)
        row.beneath.addWidget(self.size_line)
        self.size_note = self._waits_for_restart(row)
        self.size_choice.layout().itemAt(self._place_of_size(percent)).widget().setChecked(True)
        self._show_size(percent)
        self.size_choice.chosen.connect(self._size_chosen)
        self.other_size.valueChanged.connect(self._take_size)

    def _place_of_size(self, percent):
        return self.sizes.index(percent) if percent in self.sizes else len(self.sizes)

    def _size_chosen(self, index):
        if index < len(self.sizes):
            self.other_size.setValue(self.sizes[index])
        self._show_size(self.other_size.value())
        if index == len(self.sizes):
            self.other_size.setFocus(Qt.OtherFocusReason)
            self.other_size.selectAll()

    def _take_size(self, percent):
        self._keep(UI_SCALE, percent / 100)
        self._show_size(percent)

    def _show_size(self, percent):
        """How large everything will be at ``percent``, if that is not how it is."""
        times = percent / 100 / ui_scale_in_use()
        waits, other = abs(times - 1) > 0.001, self.size_choice.index() == len(self.sizes)
        self.size_sample.setFont(text_font(FONT_BODY * times))
        self.size_sample.setVisible(waits)
        self.other_size.setVisible(other)
        self.size_line.setVisible(waits or other)
        self._say_that_it_waits(self.size_note, waits)

    # ----------------------------------------------------------------- Images

    def _images_page(self):
        page = SettingsPage(
            "Images", "How the first image of a tab opens. Those after it keep the look that the tab has.", self.stack,
        )
        self.rows["How images open"] = page.add_group().add(self._usual_look())

        # Switches of the menus, in the menus' words
        from ..core.menus import AUTO_PRESETS, SCROLL_ZOOM  # (core imports the dialogs)

        group = page.add_group()
        self.switches = {}
        self._menu_switch(group, AUTO_PRESETS)
        self.lower_resolution = self._switch(
            group, LOWER_RESOLUTION[0], "Read large images at a lower resolution",
            "Those of more than 800 pixels a side open sooner. Values are then those of the pixels read.",
            on=LOWER_RESOLUTION[1],
        )
        self.lower_resolution.toggled.connect(self._open_at_lower_resolution)
        self._menu_switch(group, SCROLL_ZOOM)
        return page

    def _menu_switch(self, group, setting):
        """The switch of the menus for ``setting`` here as well."""
        action, switch = self.parent().switches[setting], Switch()
        switch.setChecked(action.isChecked())
        switch.toggled.connect(action.setChecked)  # (which keeps it)
        action.toggled.connect(switch.setChecked)
        self.switches[setting] = switch
        self._add(group, action.text(), f"{action.statusTip()}.", switch)

    def _open_at_lower_resolution(self, on):
        window = self.parent()
        window.fast_preview = on
        for pane in window.all_panes():
            if pane.current_image_data is None:
                pane.downsample_toggle.setChecked(on)

    def _usual_look(self):
        """The colormap, the stretch and the range, and what they make of an image."""
        from ..core.presets import AUTO_RANGES  # (core imports the dialogs)

        stretch, cmap, gamma = usual_look()
        self.cmap = ColormapSelector(preferred_items=RADIO_COLORMAPS)
        self.cmap.setCurrentText(cmap)
        self.stretch = StretchCombo()
        self.stretch.setCurrentText(stretch)
        self.gamma = DecimalSpinBox()
        self.gamma.setRange(GAMMA_MIN, GAMMA_MAX)
        self.gamma.setSingleStep(0.1)
        self.gamma.setValue(gamma)
        self.gamma.setToolTip("The power of the Power stretch: below 1 brings out what is faint")
        fit_width_to_text(self.gamma, "0.00")
        self.range = QComboBox()
        for rule, one in AUTO_RANGES.items():
            self.range.addItem(one.name, rule)
            self.range.setItemData(self.range.count() - 1, one.tip, NOTE_ROLE)
        self.range.setAccessibleName("Range")
        self.range.setToolTip("Range: the lowest and the highest value that the colours are spread over")
        self.range.setCurrentIndex(self.range.findData(usual_rule()))

        rows = Rows()
        rows.add("Colormap", self.cmap)
        rows.add("Stretch", self.stretch)
        gamma_row = rows.add("Gamma", self.gamma)
        rows.setAlignment(self.gamma, Qt.AlignLeft)
        rows.add("Range", self.range)
        rows.setRowStretch(rows.rowCount(), 1)

        def follow_stretch():
            rows.show_row(gamma_row, self.stretch.currentText() == "power")

        self.stretch.currentIndexChanged.connect(follow_stretch)
        follow_stretch()

        self._example = one_image()[28:-28, 28:-28]  # (the Sun and what is close to it)
        self.sample = QLabel()
        self.sample.setFixedSize(SAMPLE, SAMPLE)
        self.sample.setAccessibleName("An image in this look")
        said = QLabel("An example")
        said.setObjectName("Caption")
        choices, picture = QWidget(), QWidget()
        rows.setContentsMargins(0, 0, 0, 0)
        choices.setLayout(rows)
        column = QVBoxLayout(picture)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(SPACE_XS)
        column.addWidget(self.sample)
        column.addWidget(said, 0, Qt.AlignHCenter)
        block = QWidget()
        whole = QVBoxLayout(block)
        whole.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_M)
        whole.addWidget(Beside(choices, picture, 2 * SPACE_L))

        self.cmap.colormapSelected.connect(partial(self._take_look, USUAL_CMAP[0]))
        self.cmap.colormapSeen.connect(self._draw_sample)
        self.stretch.currentIndexChanged.connect(lambda: self._take_look(USUAL_STRETCH[0], self.stretch.currentText()))
        self.gamma.valueChanged.connect(partial(self._take_look, USUAL_GAMMA[0]))
        self.range.currentIndexChanged.connect(lambda: self._take_look(USUAL_RANGE[0], self.range.currentData()))
        self._draw_sample()
        return block

    def _take_look(self, setting, value):
        """Keep it. The tabs that are empty take it at once."""
        self._keep(setting, value)
        for pane in self.parent().all_panes():
            if pane.current_image_data is None:
                pane.take_usual_look()
        self._draw_sample()

    def _draw_sample(self, *_):
        """The example in the look that is chosen, or only pointed at in the list of
        the colormaps."""
        values = self._example
        low, high = display_range(*range_found(values, self.range.currentData(), (0, 40, 0, 40))[:2])
        norm = stretch_norm(self.stretch.currentText(), low, high, self.gamma.value(), values)
        colours = matplotlib.colormaps[self.cmap.currentText()](norm(values), bytes=True)[::-1].copy()
        image = QImage(colours.data, *values.shape[::-1], 4 * values.shape[1], QImage.Format_RGBA8888)
        self.sample.setPixmap(_rounded(image, self.sample))

    # --------------------------------------------------------------- Starting

    def _starting_page(self):
        page = SettingsPage("Starting", parent=self.stack)
        group = page.add_group()
        track = segmented(["An empty window", "The last session"])
        self.start_choices = track.findChildren(QPushButton)
        self.start_choices[saved(REOPEN_AT_START, False)].setChecked(True)
        track.chosen.connect(lambda index: self._keep(REOPEN_AT_START, bool(index)))
        self._add(
            group, "SolarViewer opens with",
            "The start page, or the tabs and images that were open when it was closed. Started with a file, it opens "
            "that. After a crash it starts empty, and offers what was open.", track,
        )
        self.check_updates = self._switch(
            group, CHECK_AT_STARTUP, "Look for a new version of SolarViewer",
            "One short question to PyPI (or, for a copy from git, to its remote) at each start. "
            f"Off: nothing is asked; {menu_path('updates')} still looks.",
        )
        itself = looks_by_itself()
        name = "Let CASA look for newer data"
        says = (
            "The tables of the Earth's rotation that coordinates are computed with, at most once a day. The start "
            "waits for the download, a minute at times. Off: they stay as they are, and coordinates of later "
            "observations lose precision."
        )
        if itself:
            self.look_for_casa_data = self._switch(group, LOOK_FOR_NEWER, name, says)
        else:
            self.look_for_casa_data = Switch()
            self.look_for_casa_data.setEnabled(False)
            self._add(
                group, name,
                "CASA is not installed." if itself is None
                else "Turned off for all that uses CASA, in its own configuration (~/.casa/config.py).",
                self.look_for_casa_data,
            )
        return page

    # ------------------------------------------------------------------- Work

    def _work_page(self):
        page = SettingsPage("Work", parent=self.stack)
        group = page.add_group()
        cores = multiprocessing.cpu_count()
        most = min(max(saved(PROCESSES, 0), 0), cores)
        self.processes_choice = segmented(["Automatic", "At most"])
        self.processes = QSpinBox()
        self.processes.setRange(1, cores)
        self.processes.setKeyboardTracking(False)
        self.processes.setAccessibleName("Images at once, at most")
        self.processes.setValue(most or max(1, cores - 1))
        fit_width_to_text(self.processes, "128")
        self.processes_choice.layout().itemAt(bool(most)).widget().setChecked(True)
        row = self._add(
            group, "Images worked on at once",
            "As a video is made, or files are converted. Automatic leaves one core of this computer free, and takes "
            "fewer where the memory is short.", self.processes_choice,
        )
        said = QLabel(f"at once, on {cores} cores")
        said.setObjectName("Label")
        self.processes_line = _side_by_side(self.processes, said)
        row.beneath.addWidget(self.processes_line)
        self.processes_line.setVisible(bool(most))  # (in its place: before, it is a window of its own for a moment)
        self.processes_choice.chosen.connect(self._processes_chosen)
        self.processes.valueChanged.connect(partial(self._keep, PROCESSES))

        always = saved(ALWAYS, "")
        self.folder_choice = segmented(["The one used last", "Always the same"])
        self.folder_choice.layout().itemAt(bool(always)).widget().setChecked(True)
        row = self._add(
            group, "Folder to save in",
            "Where saving a figure, a video, data or a session begins. Another can be chosen each time.",
            self.folder_choice,
        )
        self.folder = PathEdit(always)
        self.folder.setAccessibleName("Folder to save in")
        self.folder.editingFinished.connect(self._folder_typed)
        choose = QPushButton("Choose…")
        choose.setAutoDefault(False)
        choose.clicked.connect(self._choose_folder)
        self.folder_line = _side_by_side(self.folder, choose)
        self.folder_missing = hint("There is no such folder.")
        self.folder_missing.setProperty("tone", "error")
        self.folder_missing.hide()
        row.beneath.addWidget(self.folder_line)
        row.beneath.addWidget(self.folder_missing)
        self.folder_line.setVisible(bool(always))
        self.folder_choice.chosen.connect(self._folder_chosen)
        return page

    def _processes_chosen(self, index):
        self.processes_line.setVisible(bool(index))
        self._keep(PROCESSES, self.processes.value() if index else 0)

    def _folder_chosen(self, index):
        self.folder_line.setVisible(bool(index))
        self.folder_missing.hide()
        if index:
            self._take_folder(self.folder.text() or save_folder(os.path.expanduser("~")))
        else:
            self._keep(ALWAYS, "")

    def _folder_typed(self):
        path = os.path.abspath(os.path.expanduser(self.folder.text().strip()))
        there = os.path.isdir(path)
        self.folder_missing.setVisible(not there)
        if there:
            self._take_folder(path)
        else:
            self.folder.refuse()

    def _choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Choose the folder to save in", self.folder.text(), QFileDialog.ShowDirsOnly)
        if path:
            self._take_folder(path)

    def _take_folder(self, path):
        self.folder_missing.hide()
        self.folder.setText(path)
        self._keep(ALWAYS, path)

    # ---------------------------------------------------------------- Storage

    def _storage_page(self):
        window = self.parent()
        self.storage = StoragePage(window._format_size, self.measure_space, self.stack)
        self.storage.clearRequested.connect(lambda keys: window.clear_caches(keys, self))
        return self.storage

    def measure_space(self):
        """Say what is kept, and how much it is, once it is known."""
        self.parent().measure_caches(self._show_kept)

    def _show_kept(self, kept):
        self.storage.show_kept(kept)

    # --------------------------------------------------------------- Advanced

    def _advanced_page(self):
        """Wayland or X11, for the next start."""
        page = SettingsPage("Advanced", parent=self.stack)
        group = page.add_group()
        self.window_system = segmented([name for name, _value in WINDOW_SYSTEMS])
        chosen = [value for _name, value in WINDOW_SYSTEMS].index(saved_window_system())
        self.window_system.layout().itemAt(chosen).widget().setChecked(True)
        now = {"wayland": "Wayland", "xcb": "X11"}.get(QApplication.platformName())
        row = self._add(
            group, "Window system",
            "What draws SolarViewer's windows on the screen. Wayland gives sharper text on scaled screens, but windows "
            "get a plain title bar, and one that comes to the front may get another place. Automatic uses Wayland on "
            "GNOME when a screen is scaled." + (f" In use now: {now}." if now else ""),
            self.window_system,
        )
        if os.environ.get("QT_QPA_PLATFORM"):
            # (set by the user: the application never leaves its own there)
            row.beneath.addWidget(hint("QT_QPA_PLATFORM is set where SolarViewer starts, and wins over this."))
        self.window_system_note = self._waits_for_restart(row)
        self._say_that_it_waits(self.window_system_note, WINDOW_SYSTEMS[chosen][1] != window_system_in_use())
        self.window_system.chosen.connect(self._take_window_system)
        return page

    def _take_window_system(self, index):
        value = WINDOW_SYSTEMS[index][1]
        self._keep(WINDOW_SYSTEM, value)
        self._say_that_it_waits(self.window_system_note, value != window_system_in_use())
