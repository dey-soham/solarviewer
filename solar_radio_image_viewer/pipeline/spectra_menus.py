"""
The commands of the dynamic spectrum viewer: its menus, in the order of the main
window's, their keys, and the finder over them.
"""

import os
import subprocess
import sys

from PyQt5.QtCore import QSettings, Qt
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QAction, QActionGroup, QHBoxLayout, QMenu, QWidget

from ..ui.busy import busy
from ..ui.card import Card
from ..ui.command_palette import CommandPalette, Entry, FindField
from ..ui.errors import show_error
from ..ui.recent_files import clear_recent_spectra, recent_spectra
from ..ui.stretch_combo import STRETCHES
from ..ui.styles import SPACE_XS
from ..ui.widgets import as_typed
from ..utils.own_process import own_environment
from ..utils.saved_settings import saved
from .spectra_colours import COLORMAPS, MODES, OTHER_RULES, RULES
from .spectra_common import ShortSpinBox, clock, folder_apart

BETWEEN = " > "  # in the place of a command
REMEMBERED = 20  # commands that were chosen in the finder last

# Other words that somebody may look for a command with, among them those of the menus
# and buttons that the versions before 2.0 had ("Auto-flag page", "Overview contrast")
_OF_THE_STRIP = "overview contrast percentile percentiles"
ALSO = {
    "Open…": "load file fits", "Open from a server…": "remote ssh sftp cluster", 
    "Spectrum information…": "metadata header keywords fits view telescope properties",
    "Save figure…": "export image picture plot png pdf svg paper print", "Save cleaned FITS…": "write store data flagged",
    "Remove interference and background": "clean rfi flag normalise normalize bandpass",
    "Remove interference": "rfi flag flagging clean auto-flag page", "Remove the background": "bandpass normalise normalize median quiet",
    "Interference settings…": "rfi flagging detectors convrfi sumthreshold fill",
    "Mask": "blank hide flag box", "Keep": "protect burst box", "Drift": "type iii burst speed velocity rate newkirk",
    "Profile": "light curve spectrum cross section cut plot", "Move": "pan drag hand tool",
    "Show all": "reset view whole home fit", "Compare with the original": "before after cleaned raw vs versus",
    "Revert to the original": "reset undo all clean",
    "Dynamic spectra from Measurement Sets…": "create make ms dynspec casa", "Download dynamic spectra…": "radio fetch callisto rstn wind stereo",
    "Previous page": "pages", "Next page": "pages", "Remove the selected box": "delete region mask keep",
    "Hide the selected mask's channels at all times": "extend mask to all pages",
    "Hide all masks' channels at all times": "extend masks to all pages",
    "SolarViewer's image at this time": "solar image at cursor open",
    "Images of the Sun at this time": "helioviewer aia sdo soho euv",
    "As the spectrum": _OF_THE_STRIP, "Lowest to highest": f"{_OF_THE_STRIP} minimum to maximum", "0.1–99.9%": _OF_THE_STRIP,
    "1–99%": _OF_THE_STRIP, "2–98%": _OF_THE_STRIP, "5–95%": _OF_THE_STRIP, "Percentiles…": f"{_OF_THE_STRIP} custom",
    "Every sample of a server's file": "overview from every sample on server files",
}


class _TypedTime:
    """What the finder finds of a time typed in it ("13:05"): the way there in the
    spectrum of ``viewer``, or why there is none."""

    def __init__(self, viewer):
        self._viewer = viewer

    def found(self, words):
        viewer, typed = self._viewer, " ".join(words)
        if ":" not in typed:
            return
        try:
            when = viewer._parse_time(typed)
        except ValueError:
            return
        first, last = viewer._full_time_axis[[0, -1]]
        yield 120, Entry(
            f"{clock(when, 0, viewer._runs_on())} UTC", viewer.gotoAct.text().rstrip("…"), lambda: viewer._go_to(when),
            tip="It comes to the middle of the view", lasting=False,
            why_not="" if first <= when <= last else f"That time is outside the file, which {viewer._file_span()}",
        )


def _percentile():
    field = ShortSpinBox()
    field.setRange(0, 100)
    field.setSuffix("%")
    return field


class StripCard(Card):
    """The strip of the whole file between percentiles of one's own. They act at
    once."""

    def __init__(self, viewer, percentiles):
        super().__init__("Strip of the whole file", viewer, reset=self._as_the_spectrum)
        self.reset_button.setToolTip("Draw it as the spectrum over it")
        self._viewer = viewer
        self.lowest, self.highest = _percentile(), _percentile()
        for name, field, value, tip in (
            ("Lowest", self.lowest, percentiles[0], "What is below this percentile has the first colour"),
            ("Highest", self.highest, percentiles[1], "What is above this percentile has the last colour"),
        ):
            field.setValue(value)
            field.setToolTip(tip)
            field.valueChanged.connect(self._changed)
            self.add_row(name, field)
        self._keep_apart()
        self.add_note("Percentiles of its values, each channel over its median.")

    def _keep_apart(self):
        self.lowest.setMaximum(self.highest.value() - 0.1)
        self.highest.setMinimum(self.lowest.value() + 0.1)

    def _changed(self):
        self._keep_apart()
        self._viewer._choose_strip((self.lowest.value(), self.highest.value()))

    def _as_the_spectrum(self):
        self._viewer._choose_strip(None)
        self.close()


class SpectraMenusMixin:
    """The menu bar of :class:`MainWindow`, and what is chosen in it alone.

    Host attributes/methods used:

    ``_build_image_position``, ``_copy_measured``, ``_create_tools``,
    ``_draw_strip``, ``_middle_of_view``, ``_range_rule``, ``_save_measured``,
    ``_sum_up_averaging``, ``canvas``, ``canvas_auto_downsample``,
    ``chooseStretch``, ``choose_range``, ``cleanSwitch``, ``cmapCombo``,
    ``compareOriginalCleaned``, ``current_theme``, ``deleteSelectedRegion``,
    ``emptyCanvas``, ``exportFigure``, ``hdul``, ``link``, ``loadMasks``,
    ``minimap``, ``normBtn``, ``onClearMasks``, ``onExtendMask``,
    ``onExtendSelectedMask``, ``onImageAtTime``, ``onNextPage``,
    ``onOverviewToggled``, ``onPrevPage``, ``openFile``, ``openRemote``,
    ``openRfiSettings``, ``redo``, ``revertToOriginal``, ``rfiBtn``,
    ``saveCleanedData``, ``saveCleanedToServer``, ``saveMasks``,
    ``showActivityAtTime``, ``showGoTo``, ``showHelioviewerAtTime``,
    ``showRangeControls``, ``stepBack``, ``stretchCombo``,
    ``swapTimeAndFrequency``, ``toolActs``, ``undo``, ``viewMetadata``
    """

    def _action(self, text, slot, tip, *keys, checked=None):
        """A command of a menu: its name, what it does, its tooltip there, and its
        shortcuts; ``checked``: one that is on or off, and which."""
        act = QAction(text, self, checkable=checked is not None)
        act.setShortcuts([QKeySequence(key) for key in keys])
        act.setToolTip(tip)
        if checked is None:
            act.triggered.connect(slot)
        else:
            act.setChecked(checked)
            act.toggled.connect(slot)
        return act

    def _createActions(self):
        action = self._action
        self.openAct = action("Open…", self.openFile, "A dynamic spectrum on this computer", "Ctrl+O")
        self.openRemoteAct = action(
            "Open from a server…", self.openRemote,
            "A spectrum on an SSH server, read in pieces as they are shown", "Ctrl+Shift+O",
        )
        self.downloadAct = action(
            "Download dynamic spectra…", self.downloadSpectra,
            "RSTN, e-CALLISTO, Wind, STEREO, Parker Solar Probe and others: a day or an hour of it",
        )
        self.createAct = action(
            "Dynamic spectra from Measurement Sets…", self.createSpectra, "Make them out of an interferometer's data"
        )
        self.saveAct = action(
            "Save cleaned FITS…", self.saveCleanedData,
            "The spectrum as it is cleaned here, whole or the part shown, in a new file", "Ctrl+S",
        )
        self.saveRemoteAct = action(
            "Save cleaned FITS to a server…", self.saveCleanedToServer,
            "The spectrum as it is cleaned here, in a folder of an SSH server",
        )
        self.exportAct = action(
            "Save figure…", self.exportFigure,
            "The part in view, for a paper, a slide or the web", "Ctrl+E",
        )
        self.copyPictureAct = action(
            "Copy picture", self.copyPicture, "The part in view, with its axes, on the clipboard", "Ctrl+C"
        )
        self.exitAct = action("Exit", self.close, "Close this window and those opened from it", "Ctrl+Q")

        self.undoAct = action("Undo", self.undo, "Take back the last mask, Keep box or Revert", "Ctrl+Z")
        self.redoAct = action("Redo", self.redo, "Make the change taken back again", "Ctrl+Y", "Ctrl+Shift+Z")
        # The mask or Keep box selected by a click with its tool; typing in a box
        # keeps its own Delete
        self.deleteRegionAct = action(
            "Remove the selected box", self.deleteSelectedRegion, "The mask or Keep box that is selected",
            Qt.Key_Delete, Qt.Key_Backspace,
        )
        self.deselectAct = action("Deselect", self.stepBack, "", Qt.Key_Escape)
        self.addAction(self.deselectAct)

        # As in SolarViewer: + and - zoom, R shows all; [ and ] go to the page
        # before and after (its images before and after)
        self.zoomInAct = action(
            "Zoom in", lambda: self.canvas.view.zoom_in(), "About the pointer, or the middle of the view",
            "+", "=", QKeySequence.ZoomIn,
        )
        self.zoomOutAct = action(
            "Zoom out", lambda: self.canvas.view.zoom_out(), "About the pointer, or the middle of the view",
            "-", QKeySequence.ZoomOut,
        )
        self.resetViewAct = action(
            "Show all", lambda: self.canvas.view.show_whole(), "All of the file, the page or the time range", "R", "Ctrl+0"
        )
        self.viewBeforeAct = action("The view before", lambda: self.canvas.view.go_back(), "What was in view before the last zoom or move")
        self.viewAfterAct = action("The view after", lambda: self.canvas.view.go_forward(), "Forward again, once gone back", "Shift+Backspace")
        self.prevPageAct = action("Previous page", self.onPrevPage, "The page before this one in time", "[")
        self.nextPageAct = action("Next page", self.onNextPage, "The page after this one in time", "]")
        self.gotoAct = action("Go to time…", self.showGoTo, "Type a time (UTC): it comes to the middle of the view", "Ctrl+G")
        self.rangeAct = action("Time range…", self.showRangeControls, "Show what is between two times", "Ctrl+T")
        self.smoothAct = action(
            "Average samples when zoomed out", self.canvas_auto_downsample,
            "Each pixel of the screen shows the mean of its samples, not one of them", checked=True,
        )
        self.swapAct = action("Swap time and frequency", self.swapTimeAndFrequency, "Take the image's other axis as time")
        self.overviewAct = action(
            "Every sample of a server's file", self.onOverviewToggled,
            "So that short bursts show in the strip. It reads the whole file on the server; "
            "off, the strip is made of every few-th sample. Files on this computer always use every sample",
            checked=QSettings("SolarViewer", "DynamicSpectrumViewer").value("overview_remote", False, type=bool),
        )
        self.viewMetaAct = action(
            "Spectrum information…", self.viewMetadata, "What the file says of itself, and the headers of all its parts", "Ctrl+M",
        )

        self.cleanAct = action(
            "Remove interference and background", lambda on: self.cleanSwitch.setChecked(on),
            "Take out what transmitters on the ground add, and each channel's steady background", checked=False,
        )
        self.interferenceAct = action(
            "Remove interference", lambda on: self.rfiBtn.setChecked(on),
            "The first of the two alone: spikes, narrow lines and sharp edges", checked=False,
        )
        self.backgroundAct = action(
            "Remove the background", lambda on: self.normBtn.setChecked(on),
            "The second of the two alone: each channel's median over time", checked=False,
        )
        self.rfiSettingsAct = action(
            "Interference settings…", self.openRfiSettings,
            "What counts as interference, what comes in its place, and how it is shown",
        )
        # The channels of the selected mask, or of all masks shown
        self.extendSelectedAct = action(
            "Hide the selected mask's channels at all times", self.onExtendSelectedMask,
            "From the beginning of the file to its end",
        )
        self.extendAllAct = action(
            "Hide all masks' channels at all times", self.onExtendMask,
            "Of all masks that are shown, from the beginning of the file to its end",
        )
        self.clearMasksAct = action("Clear masks", self.onClearMasks, "Remove all masks and Keep boxes")
        self.saveMasksAct = action(
            "Save masks…", self.saveMasks, "Masks and Keep boxes as times and frequencies, for this file or another"
        )
        self.loadMasksAct = action(
            "Load masks…", self.loadMasks, "Add masks and Keep boxes saved before, from this file or another"
        )
        self.compareAct = action(
            "Compare with the original", self.compareOriginalCleaned,
            "The part shown as the file has it, beside it as it would be saved", "Ctrl+Shift+C",
        )
        # (no shortcut: it takes all the work off)
        self.revertAct = action(
            "Revert to the original", self.revertToOriginal,
            "Take off all cleaning: masks, Keep boxes, interference, background and averaging",
        )

        self.copyMeasuredAct = action("Copy the measurement", self._copy_measured, "What was measured last, as text")
        self.saveMeasuredAct = action("Save the measurement…", self._save_measured, "What was measured last, as a table (CSV)")
        self.imageThenAct = action("SolarViewer's image at this time", self.onImageAtTime, "The time clicked, or under the pointer")
        self.activityThenAct = action("Solar activity at this time", self.showActivityAtTime, "Flares, radio bursts and active regions")
        self.helioviewerThenAct = action("Images of the Sun at this time", self.showHelioviewerAtTime, "What other telescopes saw then, from Helioviewer")

        self.keysAct = action("Keyboard shortcuts", self.showKeys, "The keys of this window first", "F1", "?")
        self.findAct = action("Find a command…", self.showCommands, "Everything the menus have, by its name", "Ctrl+K")
        self._create_tools()

    def _createMenuBar(self):
        menubar = self.menuBar()

        def menu(name, *entries):
            """A menu of ``entries``: actions, functions that add their own
            submenu, or None for a line between groups."""
            made = menubar.addMenu(name)
            made.setToolTipsVisible(True)
            for entry in entries:
                if entry is None:
                    made.addSeparator()
                elif isinstance(entry, QAction):
                    made.addAction(entry)
                else:
                    entry(made)
            return made

        tool = self.toolActs
        menu(
            "&File",
            self.openAct, self.openRemoteAct, self._build_recent_menu, None,
            self.downloadAct, self.createAct, None,
            self.saveAct, self.saveRemoteAct, self.exportAct, self.copyPictureAct, None,
            self.exitAct,
        )
        menu("&Edit", self.undoAct, self.redoAct, None, self.deleteRegionAct)
        # Where the view is; how the spectrum is drawn; the strip; the file
        menu(
            "&View",
            tool["pan"], self.zoomInAct, self.zoomOutAct, self.resetViewAct, self.viewBeforeAct, self.viewAfterAct, None,
            self.prevPageAct, self.nextPageAct, self.gotoAct, self.rangeAct, None,
            self._build_image_menu, self._build_frequency_axis_menu, self.swapAct, self.smoothAct, None,
            self._build_strip_menu, self._build_image_position, None,
            self.viewMetaAct,
        )
        menu(
            "&Clean",
            self.cleanAct, None,
            tool["roi"], tool["keep"], self.extendSelectedAct, self.extendAllAct, self.clearMasksAct, None,
            self.interferenceAct, self.rfiSettingsAct, self.backgroundAct, None,
            self.saveMasksAct, self.loadMasksAct, None,
            self.compareAct, self.revertAct,
        )
        menu(
            "&Measure",
            tool["cross"], tool["drift"], None,
            self.copyMeasuredAct, self.saveMeasuredAct, None,
            self.imageThenAct, self.activityThenAct, self.helioviewerThenAct,
        )
        menu("&Help", self.findAct, self.keysAct)
        self.findField = FindField(
            "Find a command", "Ctrl+K", tip="Any command, setting or colormap, by a few letters of its name; or a time, as 13:05"
        )
        self.findField.clicked.connect(self.showCommands)
        corner = QWidget()  # (which the bar puts at its upper edge, as small as it can be)
        corner.setFixedHeight(29)
        beside = QHBoxLayout(corner)
        beside.setContentsMargins(0, 3, SPACE_XS, 4)  # (and the 8 of the bar itself, as in the main window)
        beside.addWidget(self.findField)
        menubar.setCornerWidget(corner, Qt.TopRightCorner)

    @staticmethod
    def _submenu(menu, name, tip):
        made = menu.addMenu(name)
        made.setToolTipsVisible(True)
        made.menuAction().setToolTip(tip)
        return made

    # ------------------------------------------------------- the recent ones
    def _build_recent_menu(self, fileMenu):
        self.recentMenu = self._submenu(fileMenu, "Open recent", "The spectra opened lately, the last one first")
        self.recentMenu.aboutToShow.connect(self._fill_recent_menu)

    def _fill_recent_menu(self):
        """The spectra opened lately, those of the same name with the folder that
        tells them apart; and to forget them."""
        menu = self.recentMenu
        menu.clear()
        paths = recent_spectra()
        names = [os.path.basename(path) for path in paths]
        for path, name in zip(paths, names):
            shown = name if len(name) <= 60 else f"{name[:28]}…{name[-28:]}"
            if names.count(name) > 1:
                alike = [other for other in paths if other != path and os.path.basename(other) == name]
                shown += f"  ·  {folder_apart(path, alike)}"
            action = menu.addAction(shown.replace("&", "&&"))
            action.setToolTip(as_typed(path))
            action.triggered.connect(lambda _=False, p=path: self.openFile(p))
        if not paths:
            menu.addAction("No recent spectra").setEnabled(False)
            return
        menu.addSeparator()
        menu.addAction("Forget the recent files", self._clear_recent).setToolTip("Only the list: the files stay")

    def _clear_recent(self):
        clear_recent_spectra()
        if self.hdul is None:
            self.emptyCanvas.refresh()

    # --------------------------------------------------- how it is drawn
    def _build_image_menu(self, viewMenu):
        """The file's other images of the spectrum's shape (LOFAR's noise)."""
        self.imageMenu = self._submenu(
            viewMenu, "Data shown", "The spectrum, or another image in the file (such as its noise, STDDEV)"
        )

    # (setting, item, what it does)
    FREQUENCY_AXES = (
        (
            "auto", "Automatic",
            "Logarithmic for a receiver whose channels crowd toward its low frequencies over "
            "more than a decade (Wind, STEREO, Parker Solar Probe, Solar Orbiter), linear otherwise",
        ),
        ("linear", "Linear", "The same height for every MHz"),
        ("log", "Logarithmic", "The same height for every decade of frequency"),
    )

    def _frequency_axis_setting(self):
        mode = QSettings("SolarViewer", "DynamicSpectrumViewer").value("frequency_axis", "auto")
        return mode if mode in ("auto", "linear", "log") else "auto"

    def _build_frequency_axis_menu(self, viewMenu):
        """Linear, logarithmic, or whichever suits the file opened; kept for the
        next time."""
        menu = self._submenu(viewMenu, "Frequency axis", "Frequencies along a linear or a logarithmic axis")
        self.frequencyAxisActs = self._choice(
            menu, [(mode, label, tip) for mode, label, tip in self.FREQUENCY_AXES], self._set_frequency_axis
        )
        self.frequencyAxisActs[self._frequency_axis_setting()].setChecked(True)

    def _choice(self, menu, choices, choose):
        """One of ``choices`` (key, name, tooltip), each an entry of ``menu``."""
        group, acts = QActionGroup(self), {}
        for key, name, tip in choices:
            act = menu.addAction(name)
            act.setCheckable(True)
            act.setToolTip(tip)
            group.addAction(act)
            act.triggered.connect(lambda _=False, key=key: choose(key))
            acts[key] = act
        return acts

    def _set_frequency_axis(self, mode):
        QSettings("SolarViewer", "DynamicSpectrumViewer").setValue("frequency_axis", mode)
        self.frequencyAxisActs[mode].setChecked(True)
        self.canvas.set_frequency_scale(mode)
        self._sum_up_averaging()
        if self.canvas._data is None:
            return
        shown = self.canvas.frequency_scale()
        self.statusBar().showMessage(
            "A logarithmic axis needs frequencies above zero: this spectrum stays linear"
            if mode == "log" and shown != "log"
            else f"Frequency axis: {'logarithmic' if shown == 'log' else 'linear'}", 5000
        )

    # ------------------------------------------- the strip of the whole file
    STRIP_PERCENTILES = ((0.0, 100.0), (0.1, 99.9), (1.0, 99.0), (2.0, 98.0), (5.0, 95.0))

    def _strip_percentiles(self):
        """The percentiles that the strip has colours of its own between, each
        channel over its median; None (nothing was ever set) where it is drawn as
        the spectrum is."""
        settings = QSettings("SolarViewer", "DynamicSpectrumViewer")
        if not (settings.contains("overview_low") or settings.contains("overview_high")):
            return None
        try:
            low = float(settings.value("overview_low", 1.0))
            high = float(settings.value("overview_high", 99.0))
        except (TypeError, ValueError):
            return 1.0, 99.0
        return (low, high) if 0.0 <= low < high <= 100.0 else (1.0, 99.0)

    def _build_strip_menu(self, viewMenu):
        menu = self._submenu(viewMenu, "Strip of the whole file", "What the strip under the spectrum is drawn like")
        of_its_own = "Each channel over its median, in colours of its own from one percentile of its values to another"
        self.stripActs = self._choice(menu, (
            (None, "As the spectrum", "The same colours, range and cleaning as the plot over it"),
            *(((low, high), "Lowest to highest" if (low, high) == (0.0, 100.0) else f"{low:g}–{high:g}%", of_its_own)
              for low, high in self.STRIP_PERCENTILES),
            ("custom", "Percentiles…", of_its_own),
        ), self._choose_strip)
        menu.insertSeparator(self.stripActs[self.STRIP_PERCENTILES[0]])
        menu.addSeparator()
        menu.addAction(self.overviewAct)
        self._tick_the_strip()

    def _tick_the_strip(self):
        now = self._strip_percentiles()
        self.stripActs[now if now in self.stripActs else "custom"].setChecked(True)

    def _choose_strip(self, how):
        if how == "custom":
            how = self._strip_percentiles() or (1.0, 99.0)
            card = StripCard(self, how)
            card.setAttribute(Qt.WA_DeleteOnClose)
            card.open_at(self.minimap if self.minimap.isVisible() else self.canvas, "above")
        settings = QSettings("SolarViewer", "DynamicSpectrumViewer")
        if how is None:
            settings.remove("overview_low")
            settings.remove("overview_high")
        else:
            settings.setValue("overview_low", how[0])
            settings.setValue("overview_high", how[1])
        self._tick_the_strip()
        self._draw_strip()

    # ------------------------------------------------- where spectra come from
    def downloadSpectra(self):
        """The window that downloads them, on its side with the radio spectra; what
        it has got opens here."""
        from ..radio_data_downloader import launch_gui

        when = self._middle_of_view()
        try:
            launch_gui(self, when)
        except Exception as e:
            show_error(self, "Could not open Get data", "Its window could not be made.", e)

    def createSpectra(self):
        """Dynamic spectra from Measurement Sets, a program of its own: SolarViewer starts
        it if this window is one of its own, so that there is one of them."""
        if self.link.send({"start_tool": "create_dynamic_spectra"}):
            self.statusBar().showMessage("The window that makes dynamic spectra is opening", 8000)
            return
        try:
            with busy("Opening the window that makes dynamic spectra…", self):
                subprocess.Popen(
                    [sys.executable, "-m", "solar_radio_image_viewer.pipeline.launch",
                     "create_dynamic_spectra", self.current_theme],
                    start_new_session=True, env=own_environment(), cwd=os.path.expanduser("~"),
                )
        except OSError as e:
            show_error(self, "Could not open the window that makes dynamic spectra", "The program could not be started.", e)
            return
        self.statusBar().showMessage("The window that makes dynamic spectra is opening", 8000)

    # ------------------------------------------------------------- the finder
    commandPalette = None  # while it is open

    def showKeys(self):
        from ..ui.app_keys import show_keys_of

        show_keys_of(self)

    def showCommands(self):
        """The finder; the same key closes it again."""
        if self.commandPalette is not None:
            self.commandPalette.close()
            return
        self._fill_recent_menu()
        used = saved("commands_used", [], QSettings("SolarViewer", "DynamicSpectrumViewer"))
        there = self.hdul is not None
        palette = CommandPalette(
            self, self._entries(), self._run_entry, used, _TypedTime(self) if there else None,
            links=((self.keysAct.text(), self.showKeys),),
            asks="What do you want to do? A command, a colormap, a time…" if there else "What do you want to do?",
        )
        palette.closed.connect(self._palette_closed)
        self.commandPalette = palette
        self.activateWindow()

    def _palette_closed(self):
        self.commandPalette = None

    def _run_entry(self, entry):
        if entry.lasting:
            settings = QSettings("SolarViewer", "DynamicSpectrumViewer")
            before = [key for key in saved("commands_used", [], settings) if key != entry.key]
            settings.setValue("commands_used", [entry.key, *before][:REMEMBERED])
        entry.run()

    def _entries(self):
        """All that the finder finds: what the menus have, and the choices of the
        colours and the range."""
        entries = []

        def take(menu, place):
            for action in menu.actions():
                name = action.text().replace("&&", "\0").replace("&", "").replace("\0", "&")
                if action.isSeparator() or not action.isVisible():
                    continue
                if action.menu() is not None:
                    if action.isEnabled():
                        take(action.menu(), f"{place}{BETWEEN}{name}")
                    continue
                state = ""
                if action.isCheckable():
                    one_of_them = action.actionGroup() is not None or action in self.toolActs.values()
                    state = ("in use" if action.isChecked() else "") if one_of_them else ("on" if action.isChecked() else "off")
                entries.append(Entry(
                    name, place, action.trigger, tip=action.toolTip(), state=state,
                    keys=action.shortcut().toString(QKeySequence.NativeText),
                    why_not="" if action.isEnabled() else action.toolTip(),
                    also=ALSO.get(name, ""), lasting=menu is not self.recentMenu,
                ))

        for action in self.menuBar().actions():
            take(action.menu(), action.text().replace("&", ""))
        if self.hdul is None:
            return entries
        for name in COLORMAPS:
            entries.append(Entry(
                name, "Colours", lambda name=name: self.cmapCombo.setCurrentText(name), tip="Colormap", colormap=name,
                state="in use" if name == self.cmapCombo.currentText() else "", also="colormap colours",
            ))
        for key, mode in MODES.items():
            name, what = STRETCHES[key]
            entries.append(Entry(
                name, "Colours", lambda key=key: self.chooseStretch(key), tip=what,
                state="in use" if self.stretchCombo.currentText() == key else "", also="stretch scale",
            ))
        for rule, name, what in (*RULES, *OTHER_RULES):
            entries.append(Entry(
                name, "Range", lambda rule=rule: self.choose_range(rule), tip=what,
                state="in use" if rule == self._range_rule else "", also="limits range contrast percentile",
            ))
        return entries

    def _more_menu(self):
        """What the header has no button for, at the end of its steps."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        for entry in (
            self.compareAct, self.revertAct, None, self.saveRemoteAct, self.saveMasksAct, self.loadMasksAct, None,
            self.downloadAct, self.createAct, None, self.viewMetaAct,
        ):
            menu.addSeparator() if entry is None else menu.addAction(entry)
        return menu
