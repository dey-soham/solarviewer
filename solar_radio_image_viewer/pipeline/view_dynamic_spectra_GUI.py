"""
The dynamic spectrum viewer: looks at dynamic spectra (time against
frequency) in FITS files, on this computer or on an SSH server, cleans them
of interference, measures bursts and saves the result. Specially tested with
LOFAR data.

- The spectrum (PyQtGraph) whole, in pages or between two times; the overview
  strip of the whole file under it.
- Cleaning, in the order it is applied: masks drawn by hand, automatic RFI
  flags (rfi_flagging.py), each channel's median as background.
- Measuring: light curves and spectra at a point (Profile), drift rates and
  the speeds they mean (Drift).
- Saving: the cleaned spectrum as FITS, the part in view as a figure, masks
  for other files.

This module holds the window and its controls; opening, navigation, masks and
saving are mixins (spectra_files, spectra_navigation, spectra_masks,
spectra_saving), and the plots are in spectrum_canvas.

Authors: Soham Dey, Deepan Patra (6 February 2025)
"""

import os
import sys
import numpy as np
from typing import NamedTuple


from PyQt5.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QSplitter,
    QStackedWidget,
    QAction,
    QMenuBar,
    QLabel,
    QSlider,
    QComboBox,
    QPushButton,
    QSpinBox,
    QToolButton,
    QShortcut,
    QFrame,
    QLineEdit,
    QGridLayout,
    QButtonGroup,
    QCheckBox,
)
from PyQt5 import QtWidgets
from PyQt5.QtCore import QEvent, Qt, pyqtSlot, QSettings, QSize, QTimer
from PyQt5.QtGui import QCursor, QKeySequence

from ..processing.plasma import drift_rate, speed_text
from ..ui.app import apply_theme
from ..ui.busy import busy
from ..ui.styles import (
    CONTROL_HEIGHT,
    FONT_META,
    SPACE_L,
    SPACE_M,
    palette_for as get_palette,
    theme_manager,
    themed,
)
from ..dialogs.form import readable_number
from ..ui.cursor_readout import CursorReadout
from ..ui.empty_canvas import EmptyCanvas, Start
from ..ui.histogram import LevelsHistogram
from ..ui.recent_files import clear_recent_spectra, recent_spectra
from ..ui.widgets import (
    DecimalSpinBox,
    ElidedLabel,
    ScrollPage,
    as_typed,
    kicker,
    kicker_row,
    link_button,
    segmented,
    take_comma,
    vrule,
)
from .image_position import ImagePositionMixin
from .spectra_common import (
    PERCENTILES,
    _channel_medians,
    clock,
    digits_apart,
    folder_apart,
    limit_texts,
    listed,
    rebin,
    set_tip,
    set_usable,
    utc,
)
from .spectra_files import SpectraFilesMixin
from .spectra_masks import SpectraMasksMixin
from .spectra_navigation import SpectraNavigationMixin
from .spectra_saving import SpectraSavingMixin
from .spectra_icons import colormap_swatch, icon as spectra_icon
from .spectrum_canvas import OverviewStrip, PyQtGraphSpectrumCanvas, frequency_text
from .viewer_link import ViewerLink
from ..ui.free_dialogs import free_modal_dialogs
from ..ui.geometry import fit_to_screen
from ..utils.saved_settings import saved


class _ControlScroll(ScrollPage):
    """``blocks`` of controls, one under the other: as wide as they need,
    ``least`` px at the least. The scroll bar stands in their right margin,
    so nothing moves when it comes."""

    SIDE = 14  # px left and right of the blocks

    def __init__(self, blocks, least):
        self._least = least
        body = QWidget()
        body.setObjectName("PanelBody")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(self.SIDE, 16, self.SIDE, 16)
        layout.setSpacing(24)
        for block in blocks:
            layout.addWidget(block)
        layout.addStretch()
        super().__init__(body)
        self.verticalScrollBar().rangeChanged.connect(self._make_room)

    def _bar_width(self):
        return self.verticalScrollBar().sizeHint().width() if self.scrolls() else 0

    def _make_room(self):
        self.widget().layout().setContentsMargins(self.SIDE, 16, self.SIDE - self._bar_width(), 16)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.LayoutRequest and watched is self.widget():
            # (the blocks may need another width)
            self.setMinimumWidth(max(self._least, watched.minimumSizeHint().width() + self._bar_width()))
        return super().eventFilter(watched, event)


class _ImageTimeButton(QPushButton):
    """"Image at 12:25:00": as wide as any time needs, so that the bar keeps
    still while the time follows the cursor."""

    def sizeHint(self):
        def width(text):
            return self.fontMetrics().size(Qt.TextShowMnemonic, text).width()

        widest = "Image at 00:00:00".replace("0", max("0123456789", key=width))
        return super().sizeHint() + QSize(max(0, width(widest) - width(self.text())), 0)

    minimumSizeHint = sizeHint


class _FittingBar(QFrame):
    """A bar of controls in a row that gives way while it is too narrow for
    them all: they stand closer (its grouped buttons too, the CanvasBar
    role's ``tight`` look), then it leaves out what it can do without
    (``spare``), one at a time."""

    SLACK = 8  # px to spare before one comes back (it does not flicker)

    def __init__(self, parent=None):
        super().__init__(parent)
        QHBoxLayout(self).setSpacing(SPACE_L)
        self._spare = {}  # (widget, ...): whether they belong in the bar as things are
        self._tight = False
        self._saves = None  # {button: what it saves (px) when tight}, once measured

    def add_spare(self, *spare):
        """Each of ``spare``, a widget or several that go together, can be
        left out, the first of them first."""
        self._spare.update((item if isinstance(item, tuple) else (item,), True) for item in spare)

    def set_wanted(self, widget, wanted):
        """Whether the spare ``widget`` has a place in the bar now, if there
        is room."""
        self._spare[(widget,)] = bool(wanted)
        self.fit()

    def _belongs(self, widgets):
        """Whether these spare ``widgets`` have a place in the bar now (not in
        a part of it that is hidden)."""
        holder = widgets[0].parentWidget()
        return self._spare[widgets] and (holder is self or not holder.isHidden())

    @staticmethod
    def _takes(widgets):
        return sum(widget.sizeHint().width() + widget.parentWidget().layout().spacing() for widget in widgets)

    def _gain(self):
        """What standing closer saves, with what is in the bar."""
        if self._saves is None:
            return 0
        row = self.layout()
        gaps = sum(not row.itemAt(i).isEmpty() for i in range(row.count())) - 1
        buttons = sum(px for button, px in self._saves.items() if button.isVisibleTo(self))
        return buttons + (SPACE_L - SPACE_M) * gaps

    @classmethod
    def _least(cls, item):
        """The width of ``item`` of a row, a widget or a row itself, without
        what is hidden. (Added up here: a layout asked afresh posts itself
        another pass, which would ask again, for ever.)"""
        row = item.layout()
        if row is None:
            return item.minimumSize().width()
        widths = [cls._least(row.itemAt(i)) for i in range(row.count()) if not row.itemAt(i).isEmpty()]
        sides = row.contentsMargins()
        return sides.left() + sum(widths) + row.spacing() * max(0, len(widths) - 1) + sides.right()

    def _need(self):
        """The width of all that belongs in the bar, when not tight."""
        need = self._least(self.layout()) + (self._gain() if self._tight else 0)
        for widgets in self._spare:
            there = not widgets[0].isHidden() and not widgets[0].parentWidget().isHidden()
            if self._belongs(widgets) != there:
                need += -self._takes(widgets) if there else self._takes(widgets)
        return need

    def _set_tight(self, tight):
        if tight == self._tight:
            return
        self._tight = tight
        self.layout().setSpacing(SPACE_M if tight else SPACE_L)
        self.setProperty("tight", "true" if tight else "false")
        for button in self.findChildren(QPushButton):
            button.style().unpolish(button)
            button.style().polish(button)
            # (it keeps the size it worked out until told its style changed)
            QtWidgets.QApplication.sendEvent(button, QEvent(QEvent.StyleChange))
            button.updateGeometry()

    def fit(self):
        if self._saves is None:
            if not self.isVisible():
                return
            loose = {button: button.sizeHint().width() for button in self.findChildren(QPushButton)}
            self._set_tight(True)
            self._saves = {button: width - button.sizeHint().width() for button, width in loose.items()}
            self.updateGeometry()
        need = self._need()
        self._set_tight(need > self.width() - (self.SLACK if self._tight else 0))
        if self._tight:
            need -= self._gain()
        for widgets in self._spare:
            shown, hidden = self._belongs(widgets), widgets[0].isHidden()
            if shown and need > self.width() - (self.SLACK if hidden else 0):
                shown = False
                need -= self._takes(widgets)
            if shown == hidden:
                for widget in widgets:
                    widget.setVisible(shown)

    def minimumSizeHint(self):
        """The width it can do with."""
        least = self._need() - self._gain()
        least -= sum(self._takes(widgets) for widgets in self._spare if self._belongs(widgets))
        return QSize(max(0, least) if self._saves is not None else 0, super().minimumSizeHint().height())

    def showEvent(self, event):
        super().showEvent(event)
        self.fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def event(self, event):
        result = super().event(event)
        if event.type() == QEvent.LayoutRequest:  # (what is in it changed)
            self.fit()
        return result


class Cleaning(NamedTuple):
    """All that Clean and Average do to the spectrum, as one value: what
    Revert to original takes off, and what a saved file was made with."""

    masks: tuple = ()
    channels: frozenset = frozenset()  # masked at all times
    keeps: tuple = ()
    rfi: tuple = None  # (sensitivity, options) of the automatic flags, if on
    background: tuple = None  # (scope, method), if on
    averaged: tuple = (1, 1)  # samples in time and in frequency


class MainWindow(
    ImagePositionMixin,
    SpectraFilesMixin,
    SpectraMasksMixin,
    SpectraNavigationMixin,
    SpectraSavingMixin,
    QMainWindow,
):
    TITLE = "Dynamic spectrum viewer"

    def __init__(self, theme="dark"):
        super(MainWindow, self).__init__()
        free_modal_dialogs(self)  # (its settings, browsers... move on their own)
        self.setWindowTitle(self.TITLE)
        # 1440 x 900 as the screen allows; as small as a laptop's half screen
        fit_to_screen(self, 1440, 900)
        self.setMinimumSize(1000, 640)

        # Store theme from parameter (allows external theme override)
        self._external_theme = theme

        # To the SolarViewer window that launched this, if one did: it
        # shows images at the times clicked here, and sends spectra to open
        # and where its images are (listened to once this window is made)
        self.link = ViewerLink("dynamic_spectrum_viewer", self)

        # Data placeholders
        self.hdul = None  # Store FITS handle to keep memmap alive
        # A file on an SSH server: its RemoteFits (read in pieces), the
        # server's RemoteFiles, and the page reads running in the background
        self._remote = None
        self._remote_files = None
        self._remote_reads = {}  # page index -> _RemoteRead
        self._page_read = None  # the read the view waits for (on the pill)
        self._working = 0  # work being waited for (see _server_work)
        self._spectrum_index = 0  # the spectrum: the first 2-D image (its HDU, or a Plane)
        self._time_dim = 0  # the image's time axis (numpy order)
        self._orders = (None, None)  # of its time samples and channels, if the file has them in another
        self._image_index = 0  # the image shown (_image)
        self._selected_region = None  # ("mask"|"keep", region) for Delete
        self._goto_time = None  # time to center on once its page is shown
        self._images = []  # [(index, name)] of those that can be shown
        self._original_data = None  # Working data (float array with NaNs)
        self._time_axis = None
        self._freq_axis = None

        # Navigation / Paging state
        self._nav_mode = "Full"  # "Full", "Windowed" or "Range"
        self._range = None  # (start, stop) rows of the file shown in Range mode
        self._range_agreed = 0  # rows: the longest range the user has not refused
        self._current_page = 0
        self._total_pages = 1
        self._window_duration_min = 15.0
        self._page_origin = 0  # (<= 0) rows before the first page's start, when the grid is shifted
        self._full_time_axis = None  # Store the full time axis for indexing
        self._full_freq_axis = None  # Store the full freq axis
        self._is_large_file = False

        # Performance / Smoothness state
        self._data_cache = {}  # cache of {page_index: (data, time_axis)}
        self._cache_limit = 2  # Reduced from 10 for memory efficiency
        self._pending_page = -1  # Track page undergoing full-res load
        self._load = None  # the load of a page last asked for
        self._unread = None  # what the status bar says of a page that could not be read
        self._full_lowres_data = None  # Downsampled full spectrum in RAM
        # (every k-th sample at first; then the mean of every block of k,
        # with its maximum for the overview strip: _start_overview_stats)
        self._overview_job = None
        self._lowres_skip = 1  # Skip factor for lowres data

        # Masks, for the whole file: [(t0, t1, f0, f1)] ranges of the file's
        # samples and channels (stop excluded), applied to each page shown
        self._masks = []
        self._mask_version = 0
        self._global_masked_freq_indices = (
            set()
        )  # Set of freq indices to be masked globally (Extend Mask)

        # Metadata storage (list of (name, header) for all HDUs)
        self._all_headers = []
        self._metadata_dialog = None  # Track the non-modal metadata window

        # Undo/Redo stacks (for the whole file): mask edits ("add", mask),
        # ("extend", channels added), ("clear", (masks, channels, keeps)),
        # and ("cleaning", (before, after)) of all of Clean
        self.undo_stack = []
        self.redo_stack = []

        # Theme management
        self.current_theme = (
            self._external_theme
            if self._external_theme in ["dark", "light"]
            else "dark"
        )

        self._is_bandpass_enabled = False  # Persistent bandpass toggle
        self._cached_bandpass_profile = None  # Cached median for bandpass normalization
        self._bandpass_scope = "page"  # median over "page" or the whole "file"
        self._bandpass_method = "divide"  # by the median, or "subtract" it
        self._undivided = 0  # channels blank, as their median cannot be divided by
        self._rfi_enabled = False  # automatic RFI flags applied
        self._rfi_options = self._kept_rfi_options()  # (as RFI_DEFAULTS)
        self._rfi_page_flags = None  # the shown page's flags (after Keep regions)
        self._rfi_share = None  # how much of the page they cover (0..1)
        self._rfi_refused = False  # the page has values below zero: it cannot be flagged
        self._fill_cache = None  # (key, the page as read, it with its flags filled)
        self._fill_job = None
        self._keeps = []  # regions the automatic flags leave alone (as masks)
        self._rfi_cache = {}  # (id of a page as read, factors) -> (page, flags)
        self._rfi_job = None
        self._bin = (1, 1)  # samples averaged (time, frequency) for display
        self._shown_raw = None  # (data, time axis, freq axis) before averaging
        self._saved_cleaning = None  # the Cleaning the file was last saved with
        # The limits set by hand, for each kind of values, and the kind in use
        self._limits_set = {}
        self._limits_of = None
        self._scale_chosen = False  # by hand: a file opened keeps it then
        self._scale_open = False  # to be chosen for the file being shown

        self._setupLogger()
        self._createActions()
        self._createMenuBar()
        self._createMainWidgets()
        self._createStatusBar()

        self._applyStyle()
        themed(self, self._restyle)
        self.setAcceptDrops(True)
        self._updateNavigationStats()  # Ensure initial navigation state is correct
        self.link.lost.connect(self._link_lost)
        self.link.listen(self._on_link_message)

        # Gamma debouncer
        self._gamma_timer = QTimer()
        self._gamma_timer.setSingleShot(True)
        self._gamma_timer.timeout.connect(self._apply_gamma_change)
        self._pending_gamma = 1.0

    def _setupLogger(self):
        import logging

        self.logger = logging.getLogger("DynamicSpectrumViewer")
        self.logger.setLevel(logging.DEBUG)
        if not self.logger.handlers:
            ch = logging.StreamHandler()
            ch.setLevel(logging.DEBUG)
            formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
            ch.setFormatter(formatter)
            self.logger.addHandler(ch)

    # ------------------------- Actions and Menu -------------------------------
    def _action(self, text, slot, tip, *keys, checked=None):
        """A command of a menu: its name, what it does, its tooltip there,
        and its shortcuts; ``checked``: one that is on or off, and which."""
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
        self.openAct = action(
            "Open FITS…", self.openFile, "A dynamic spectrum on this computer", "Ctrl+O"
        )
        self.openRemoteAct = action(
            "Open from server…", self.openRemote,
            "A spectrum on an SSH server, read in pieces as they are shown", "Ctrl+Shift+O",
        )
        self.saveAct = action(
            "Save FITS…", self.saveCleanedData,
            "The spectrum as cleaned here, whole or the part shown, in a new file", "Ctrl+S",
        )
        self.saveRemoteAct = action(
            "Save to server…", self.saveCleanedToServer,
            "The spectrum as cleaned here, to a folder on an SSH server",
        )
        self.exportAct = action(
            "Export figure…", self.exportFigure,
            "The part in view with its axes and colorbar, as PNG, PDF or SVG", "Ctrl+E",
        )
        self.saveMasksAct = action(
            "Save masks…", self.saveMasks,
            "Masks and Keep boxes as times and frequencies, for this file or another",
        )
        self.loadMasksAct = action(
            "Load masks…", self.loadMasks, "Add masks and Keep boxes saved before, from this file or another"
        )
        self.exitAct = action("Exit", self.close, "Close the viewer and its windows", "Ctrl+Q")

        self.undoAct = action("Undo", self.undo, "Take back the last mask, Keep box or Revert", "Ctrl+Z")
        self.redoAct = action("Redo", self.redo, "Make the change taken back again", "Ctrl+Y", "Ctrl+Shift+Z")
        # Delete the selected mask or Keep region (selected by a click with
        # the Mask or Keep tool); typing in a box keeps its own Delete
        self.deleteRegionAct = action(
            "Delete region", self.deleteSelectedRegion, "Remove the mask or Keep box selected",
            Qt.Key_Delete, Qt.Key_Backspace,
        )
        self.compareAct = action(
            "Compare original vs cleaned", self.compareOriginalCleaned,
            "The part shown as the file has it, beside it as it would be saved", "Ctrl+Shift+C",
        )
        # (no shortcut: it takes all the work off)
        self.revertAct = action(
            "Revert to original", self.revertToOriginal,
            "Take off all cleaning: masks, Keep boxes, RFI flags, background and averaging",
        )
        self.deselectAct = action("Deselect", self.stepBack, "", Qt.Key_Escape)
        self.addAction(self.deselectAct)

        # As in SolarViewer: + and - zoom, R resets the view; [ and ] go to
        # the previous and next page (its previous and next file)
        self.zoomInAct = action(
            "Zoom in", lambda: self.canvas.zoom_by(0.8), "About the middle of the view", "+", "=", QKeySequence.ZoomIn
        )
        self.zoomOutAct = action(
            "Zoom out", lambda: self.canvas.zoom_by(1.25), "About the middle of the view", "-", QKeySequence.ZoomOut
        )
        self.resetViewAct = action(
            "Reset view", lambda: self.canvas.reset_view(), "All of the page, the range or the file", "R"
        )
        self.prevPageAct = action("Previous page", self.onPrevPage, "The page before this one in time", "[")
        self.nextPageAct = action("Next page", self.onNextPage, "The page after this one in time", "]")
        self.gotoAct = action(
            "Go to time…", self.showGoTo, "Type a time (UTC): the view centres on it", "Ctrl+G"
        )
        self.rangeAct = action(
            "Time range…", self.showRangeControls, "Show the data between two times", "Ctrl+T"
        )
        self.smoothAct = action(
            "Average samples when zoomed out", self.canvas_auto_downsample,
            "Each pixel of the screen shows the mean of its samples, not one of them", checked=True,
        )
        self.swapAct = action(
            "Swap time and frequency", self.swapTimeAndFrequency, "Take the image's other axis as time"
        )
        self.overviewAct = action(
            "Overview from every sample on server files", self.onOverviewToggled,
            "So that short bursts show in the strip. It reads the whole file on the server; "
            "off, the strip is made of every few-th sample. Files on this computer always use every sample",
            checked=QSettings("SolarViewer", "DynamicSpectrumViewer").value("overview_remote", False, type=bool),
        )
        self.overviewContrastActs = []  # (action, (low, high)) of the presets
        self.viewMetaAct = action(
            "View metadata…", self.viewMetadata, "The headers of all parts of the file", "Ctrl+M"
        )

    def _createMenuBar(self):
        menubar = QMenuBar(self)
        self.setMenuBar(menubar)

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

        menu(
            "&File",
            self.openAct, self.openRemoteAct, self._build_recent_menu, None,
            self.saveAct, self.saveRemoteAct, self.exportAct, None,
            self.saveMasksAct, self.loadMasksAct, None,
            self.exitAct,
        )
        menu(
            "&Edit",
            self.undoAct, self.redoAct, None,
            self.deleteRegionAct, None,
            self.compareAct, self.revertAct,
        )
        # Where the view is; how the spectrum is drawn; the strip; the file
        menu(
            "&View",
            self.zoomInAct, self.zoomOutAct, self.resetViewAct, None,
            self.prevPageAct, self.nextPageAct, self.gotoAct, self.rangeAct, None,
            self._build_image_menu, self._build_frequency_axis_menu, self.swapAct, self.smoothAct, None,
            self._build_overview_contrast_menu, self.overviewAct, None,
            self._build_image_position, None,
            self.viewMetaAct,
        )

    @staticmethod
    def _submenu(menu, name, tip):
        made = menu.addMenu(name)
        made.setToolTipsVisible(True)
        made.menuAction().setToolTip(tip)
        return made

    def _build_recent_menu(self, fileMenu):
        self.recentMenu = self._submenu(fileMenu, "Open recent", "The spectra opened lately, the last one first")
        self.recentMenu.aboutToShow.connect(self._fill_recent_menu)

    def _build_image_menu(self, viewMenu):
        """View > Data shown: the file's other images of the spectrum's
        shape (e.g. LOFAR's noise)."""
        self.imageMenu = self._submenu(
            viewMenu, "Data shown", "The spectrum, or another image in the file (e.g. its noise, STDDEV)"
        )

    # View > Frequency axis: (setting, item, what it does)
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
        """View > Frequency axis: linear, logarithmic, or whichever suits
        the file opened; kept for the next time."""
        from PyQt5.QtWidgets import QActionGroup

        menu = self._submenu(viewMenu, "Frequency axis", "Frequencies along a linear or a logarithmic axis")
        group = QActionGroup(self)
        current = self._frequency_axis_setting()
        self.frequencyAxisActs = {}
        for mode, label, tip in self.FREQUENCY_AXES:
            act = menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(mode == current)
            act.setToolTip(tip)
            group.addAction(act)
            act.triggered.connect(lambda _=False, m=mode: self._set_frequency_axis(m))
            self.frequencyAxisActs[mode] = act

    def _set_frequency_axis(self, mode):
        QSettings("SolarViewer", "DynamicSpectrumViewer").setValue("frequency_axis", mode)
        self.canvas.set_frequency_scale(mode)
        if self.canvas._data is None:
            return
        shown = self.canvas.frequency_scale()
        if mode == "log" and shown != "log":
            self.statusBar().showMessage(
                "A logarithmic axis needs frequencies above zero: this spectrum stays linear", 6000
            )
        else:
            self.statusBar().showMessage(
                f"Frequency axis: {'logarithmic' if shown == 'log' else 'linear'}", 4000
            )

    def _fill_recent_menu(self):
        """File > Open recent: the spectra opened lately, then Clear; those
        of the same name with the folder that tells them apart."""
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
        menu.addAction("Clear recent", self._clear_recent)

    def _clear_recent(self):
        clear_recent_spectra()
        if self.hdul is None:
            self.emptyCanvas.refresh()

    # A spectrum dropped on the window opens (the first local file)
    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            QTimer.singleShot(0, lambda: self._open_dropped(paths))

    def _open_dropped(self, paths):
        if self._working:
            # (work is waited for in an event loop: this comes after it)
            QTimer.singleShot(100, lambda: self._open_dropped(paths))
            return
        self.openFile(paths[0])
        if len(paths) > 1 and self.current_filename == paths[0]:
            said = self.statusBar().currentMessage()
            self.statusBar().showMessage(f"{said} · the first of the {len(paths)} files dropped", 8000)

    # -------------------------- Central Widgets ---------------------------------
    # The window, as in the Nocturne handoff (docs: DYNAMIC_SPECTRA.md): the
    # canvas column (plot, time bar, overview, tool toolbar) and the side
    # panel (Display, Clean, the cursor pinned at its foot)
    PANEL_WIDTH = 320  # at first; dragged wider or narrower, remembered
    PANEL_LIMITS = (280, 560)

    def _createMainWidgets(self):
        self.current_filename = ""
        palette = get_palette(self.current_theme)
        self._palette = palette
        self._icon_buttons = []  # (button, icon name): redrawn on a theme change
        self._image_time = None  # (t, f) the Image button asks SolarViewer for
        self._image_time_pinned = False  # by a click on the spectrum

        # The canvas column and the side panel, the panel's width dragged
        # as the screen needs (remembered)
        self.mainSplitter = QSplitter(Qt.Horizontal)
        self.mainSplitter.setObjectName("PanelSplitter")
        self.mainSplitter.setHandleWidth(5)
        self.mainSplitter.setChildrenCollapsible(False)
        self.setCentralWidget(self.mainSplitter)

        column = QWidget()
        outerLayout = QVBoxLayout(column)
        outerLayout.setContentsMargins(0, 0, 0, 0)
        outerLayout.setSpacing(0)

        # No spectrum: how to open one, with those opened lately; else the
        # plot, the time bar and the overview
        starts = [
            Start("start_spectrum.svg", "Open dynamic spectrum…", "A FITS file on this computer",
                  lambda: self.openFile(), "Ctrl+O"),
            Start("start_server.svg", "Open from server…", "A FITS file, of which only the part shown is fetched",
                  self.openRemote, "Ctrl+Shift+O"),
        ]
        self.emptyCanvas = EmptyCanvas(
            lambda: starts, "Or drop a file anywhere",
            recent=recent_spectra, icon_of=lambda path: "start_spectrum.svg",
        )
        self.emptyCanvas.pathRequested.connect(self.openFile)
        self.emptyCanvas.allRecentRequested.connect(
            lambda: self.recentMenu.exec_(QCursor.pos())
        )
        dataView = QWidget()
        columnLayout = QVBoxLayout(dataView)
        columnLayout.setContentsMargins(0, 0, 0, 0)
        columnLayout.setSpacing(0)
        self.viewStack = QStackedWidget()
        self.viewStack.addWidget(self.emptyCanvas)
        self.viewStack.addWidget(dataView)
        outerLayout.addWidget(self.viewStack, 1)

        # The plot (its frequency axis 52px wide: the time bar and the
        # overview start where the image does)
        self.canvas = PyQtGraphSpectrumCanvas(self)
        self.canvas.set_frequency_scale(self._frequency_axis_setting())
        plotWrap = QWidget()
        plotLayout = QVBoxLayout(plotWrap)
        plotLayout.setContentsMargins(8, 8, 14, 0)
        plotLayout.addWidget(self.canvas)
        columnLayout.addWidget(plotWrap, 1)
        inset = 8 + PyQtGraphSpectrumCanvas.AXIS_WIDTH

        columnLayout.addWidget(self._time_bar(inset))

        # The overview of the whole file
        self.minimap = OverviewStrip(self)
        self.minimap.setFixedHeight(64)
        self.minimap.set_percentiles(*self._overview_percentiles())
        self.minimap.seekRequested.connect(self.onMinimapSeek)
        self.minimap.resizeRequested.connect(self.onMinimapResize)
        self.overviewWrap = QWidget()
        overviewLayout = QHBoxLayout(self.overviewWrap)
        overviewLayout.setContentsMargins(inset, 0, 14, 0)
        overviewLayout.addWidget(self.minimap)
        columnLayout.addWidget(self.overviewWrap)
        columnLayout.addSpacing(8)

        self.toolBar = self._tool_toolbar()
        outerLayout.addWidget(self.toolBar)
        panel = self._side_panel()
        self.mainSplitter.addWidget(column)
        self.mainSplitter.addWidget(panel)
        self.mainSplitter.setStretchFactor(0, 1)
        self.mainSplitter.setStretchFactor(1, 0)
        width = saved("panel/width", self.PANEL_WIDTH, QSettings("SolarViewer", "DynamicSpectrumViewer"))
        width = min(max(width, self.PANEL_LIMITS[0]), self.PANEL_LIMITS[1])
        self.mainSplitter.setSizes([max(1, self.width() - width), width])
        self.mainSplitter.splitterMoved.connect(
            lambda *_: QSettings("SolarViewer", "DynamicSpectrumViewer").setValue(
                "panel/width", self.mainSplitter.sizes()[1]
            )
        )

        # Connect canvas hover signal
        self.canvas.hoverChanged.connect(self.updateHoverInfo)
        self.canvas.cursorSample.connect(self._on_cursor_sample)
        self.canvas.samplePicked.connect(self._pin_image_time)
        self.canvas.driftMeasured.connect(self.onDriftMeasured)
        self.canvas.regionClicked.connect(self._select_region_at)
        self.canvas.why_blank = self._why_blank
        self.canvas.timesInView.connect(self._on_view_moved)
        self._build_image_marks()

    def _time_bar(self, inset):
        """All | Pages | Range, the page length and the pager (or, in Range,
        the two times), the span shown, and Go to time at the right."""
        bar = _FittingBar()
        bar.setObjectName("TimeBar")
        bar.setFixedHeight(44)
        layout = bar.layout()
        layout.setContentsMargins(inset, 0, 14, 0)
        # (the time bar is always there: navGroup is it, for the mixins)
        self.navGroup = bar

        # The mode as a switch; navModeCombo (hidden) holds it for the code
        self.navModeCombo = QComboBox(bar)
        self.navModeCombo.addItems(["Full Spectrum", "Windowed", "Time Range"])
        self.navModeCombo.currentTextChanged.connect(self.onNavModeChanged)
        self.navModeCombo.hide()
        self._modeButtons = {}
        group = QButtonGroup(bar)
        for text, value, tip in (
            ("All", "Full Spectrum", "The whole file at once"),
            ("Pages", "Windowed", "A page of a set length at a time, [ and ] turning them"),
            ("Range", "Time Range", "The data between two times (Ctrl+T)"),
        ):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, v=value: self.navModeCombo.setCurrentText(v))
            group.addButton(button)
            self._modeButtons[value] = button

        # Left: the mode and its setting (the page length, or the range's
        # times); middle: where in the file (the pager, the span shown);
        # right: Go to
        left = QHBoxLayout()
        left.setSpacing(16)
        left.addWidget(segmented(list(self._modeButtons.values()), role="HeaderSegmented"))
        self.pagesWidget = QWidget()
        pagesLayout = QHBoxLayout(self.pagesWidget)
        pagesLayout.setContentsMargins(0, 0, 0, 0)
        pagesLayout.setSpacing(8)
        self.navDurationSpin = DecimalSpinBox()
        self.navDurationSpin.setRange(1.0, 1440.0)
        self.navDurationSpin.setDecimals(1)
        self.navDurationSpin.setValue(15.0)
        self.navDurationSpin.setSuffix(" min")
        self.navDurationSpin.setButtonSymbols(DecimalSpinBox.NoButtons)
        self.navDurationSpin.setFixedWidth(80)
        self.navDurationSpin.setToolTip("How much time a page holds")
        self.navDurationSpin.valueChanged.connect(self.onNavDurationChanged)
        pagesLayout.addWidget(self.navDurationSpin)
        perPage = QLabel("per page")
        perPage.setObjectName("Meta")
        pagesLayout.addWidget(perPage)
        left.addWidget(self.pagesWidget)

        # Range: the data between two times
        self.rangeWidget = QWidget()
        self.rangeWidget.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        rangeLayout = QHBoxLayout(self.rangeWidget)
        rangeLayout.setContentsMargins(0, 0, 0, 0)
        rangeLayout.setSpacing(8)
        self.rangeFromEdit = QLineEdit()
        self.rangeToEdit = QLineEdit()
        for edit, end in ((self.rangeFromEdit, "Start"), (self.rangeToEdit, "End")):
            edit.setPlaceholderText("HH:MM:SS")
            edit.setToolTip(f"{end} of the range (UTC), e.g. 07:45:30 or 2024-02-28 07:45:30")
            edit.returnPressed.connect(self.onShowRange)
        dash = QLabel("–")
        dash.setObjectName("Meta")
        dash.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        self.rangeShowBtn = QPushButton("Show")
        self.rangeShowBtn.setToolTip("Show the data between these times")
        self.rangeShowBtn.clicked.connect(self.onShowRange)
        for widget in (self.rangeFromEdit, dash, self.rangeToEdit, self.rangeShowBtn):
            rangeLayout.addWidget(widget)
        self.rangeWidget.setVisible(False)
        left.addWidget(self.rangeWidget)
        layout.addLayout(left)
        layout.addStretch(1)

        middle = QHBoxLayout()
        middle.setSpacing(16)
        self.pagerWidget = QWidget()
        self.pagerWidget.setLayout(self._pager())
        middle.addWidget(self.pagerWidget)
        self.pageSpanLabel = QLabel()
        self.pageSpanLabel.setObjectName("Mono")
        self.pageSpanLabel.setProperty("dim", "true")
        middle.addWidget(self.pageSpanLabel)
        layout.addLayout(middle)
        layout.addStretch(1)

        self.gotoEdit = QLineEdit()
        self.gotoEdit.setPlaceholderText("Go to time…")
        self.gotoEdit.setToolTip(
            "Type a time and press Enter: the view centres on it (Ctrl+G)\n"
            "07:45, 07:45:30 or 2024-02-28 07:45:30, UTC"
        )
        self.gotoEdit.setMinimumWidth(120)
        self.gotoEdit.setMaximumWidth(180)
        self._gotoIcon = self.gotoEdit.addAction(
            spectra_icon("clock", self._palette, 13), QLineEdit.LeadingPosition
        )
        self._gotoIcon.setText("Go to time")
        self.gotoEdit.returnPressed.connect(self.onGoToTime)
        layout.addWidget(self.gotoEdit)
        # (the times shown are in the status bar too, and Enter does what Show does)
        bar.add_spare(perPage, (self.firstBtn, self.lastBtn), self.pageSpanLabel, self.rangeShowBtn)
        return bar

    def _pager(self):
        """First, previous, page / pages, next, last (Pages mode)."""
        self.firstBtn = QPushButton()
        self.firstBtn.setToolTip("First page")
        self.firstBtn.clicked.connect(self.onFirstPage)
        self.prevBtn = QPushButton()
        self.prevBtn.clicked.connect(self.onPrevPage)
        self.nextBtn = QPushButton()
        self.nextBtn.clicked.connect(self.onNextPage)
        self.lastBtn = QPushButton()
        self.lastBtn.setToolTip("Last page")
        self.lastBtn.clicked.connect(self.onLastPage)
        self.prevBtn.setToolTip("Previous page ([)")
        self.nextBtn.setToolTip("Next page (])")
        for button, name in (
            (self.firstBtn, "first"), (self.prevBtn, "prev"), (self.nextBtn, "next"), (self.lastBtn, "last"),
        ):
            button.setAccessibleName(button.toolTip().split(" (")[0])
            button.setObjectName("NavButton")
            button.setIcon(spectra_icon(name, self._palette))
            self._icon_buttons.append((button, name))
        self.pageLabel = QLabel()
        self.pageLabel.setAlignment(Qt.AlignCenter)
        self.pageLabel.setTextFormat(Qt.RichText)
        self._set_page_label(1, 1)
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.firstBtn)
        layout.addWidget(self.prevBtn)
        layout.addWidget(self.pageLabel)
        layout.addWidget(self.nextBtn)
        layout.addWidget(self.lastBtn)
        return layout

    def _set_page_label(self, page, pages):
        """"28 / 50": the page in the text colour, the count muted."""
        muted = self._palette["text_secondary"]
        self.pageLabel.setText(f'&nbsp;{page} <span style="color:{muted}">/ {pages}</span>&nbsp;')

    def _tool_button(self, icon_name, text, tip, key="", checkable=True, kind=QPushButton):
        """A button of the tool bar; without a ``text``, read out as the
        first words of its tooltip. ``key``: its shortcut, a letter."""
        button = kind(text)
        button.setCheckable(checkable)
        button.setToolTip(tip)
        if not text:
            button.setAccessibleName(tip.split(" (")[0])
        if key:
            # (a button's own shortcut acts a tenth of a second late: a drag
            # begun meanwhile would go to the tool before)
            QShortcut(QKeySequence(key), self, button.click)
        button.setIcon(spectra_icon(icon_name, self._palette))
        button.setIconSize(QSize(15, 15) if text else QSize(16, 16))
        self._icon_buttons.append((button, icon_name))
        return button

    def _tool_toolbar(self):
        """Under the overview: the mouse tools (Edit: Pan, Mask, Keep;
        Measure: Profile, Drift; one at a time), Image at <time>, and zoom."""
        bar = _FittingBar()
        bar.setObjectName("CanvasBar")
        bar.setFixedHeight(44)
        layout = bar.layout()
        layout.setContentsMargins(14, 0, 14, 0)

        self.panBtn = self._tool_button(
            "pan", "Pan",
            "Drag to move, scroll to zoom: over an axis, along it only. "
            "The middle button moves the spectrum with any tool (Esc)",
        )
        self.roiButton = self._tool_button(
            "mask", "Mask", "Drag a box over what to blank; click one and press Delete to remove it (M)", "M"
        )
        self.keepBtn = self._tool_button(
            "keep", "Keep",
            "Drag a box over what the RFI flagging must leave alone; click one and press Delete to remove it (K)", "K",
        )
        self.crossBtn = self._tool_button(
            "profile", "Profile", "Click a point for its light curve and its spectrum (P)", "P"
        )
        self.driftBtn = self._tool_button(
            "drift", "Drift", "Click a burst's start, then its end, for its drift rate and speed (D)", "D"
        )
        labels = []
        self._tool_groups = []  # (greyed without a spectrum)
        for name, buttons in (
            ("Edit", [self.panBtn, self.roiButton, self.keepBtn]),
            ("Measure", [self.crossBtn, self.driftBtn]),
        ):
            group = QHBoxLayout()
            group.setSpacing(8)
            label = QLabel(name)
            label.setObjectName("Meta")
            labels.append(label)
            group.addWidget(label)
            tools = segmented(buttons)
            tools.setFixedHeight(CONTROL_HEIGHT)
            self._tool_groups.append(tools)
            group.addWidget(tools)
            layout.addLayout(group)
        self.panBtn.setChecked(True)
        self.panBtn.clicked.connect(self._choose_pan)
        for name, button in self._tools().items():
            button.toggled.connect(lambda on, n=name: self._choose_tool(n, on))
            button.toggled.connect(lambda _: self._update_tool_hint())

        layout.addWidget(vrule())

        # A command, not a mode: SolarViewer's image at the cursor's time
        # (or the time last clicked)
        self.imageAtTimeBtn = self._tool_button(
            "sun", "Image at cursor", "", checkable=False, kind=_ImageTimeButton
        )
        self.imageAtTimeBtn.clicked.connect(self.onImageAtTime)
        layout.addWidget(self.imageAtTimeBtn)
        layout.addStretch()

        zoomIn = self._tool_button("zoom_in", "", "Zoom in (+)", checkable=False)
        zoomIn.clicked.connect(lambda: self.canvas.zoom_by(0.8))
        zoomOut = self._tool_button("zoom_out", "", "Zoom out (-)", checkable=False)
        zoomOut.clicked.connect(lambda: self.canvas.zoom_by(1.25))
        reset = self._tool_button("reset", "", "Reset view (R)", checkable=False)
        reset.clicked.connect(self.canvas.reset_view)
        zoom = segmented([zoomIn, zoomOut, reset])
        zoom.setFixedHeight(CONTROL_HEIGHT)
        layout.addWidget(zoom)
        self._tool_groups.append(zoom)
        bar.add_spare(*labels)
        return bar

    def _side_panel(self):
        """Display and Clean (scrolling), the drift and the cursor pinned
        at the foot."""
        panel = QFrame()
        panel.setObjectName("Inspector")
        panel.setMaximumWidth(self.PANEL_LIMITS[1])
        panelLayout = QVBoxLayout(panel)
        panelLayout.setContentsMargins(0, 0, 0, 0)
        panelLayout.setSpacing(0)

        self.displayBlock, self.cleanBlock = self._display_block(), self._clean_block()
        self.controlScroll = _ControlScroll([self.displayBlock, self.cleanBlock], self.PANEL_LIMITS[0])
        panelLayout.addWidget(self.controlScroll, 1)

        # The drift measured (Drift tool), over the cursor
        self.driftPanel = QFrame()
        self.driftPanel.setObjectName("Pinned")
        # (rows of a name and a value, as the cursor's under it)
        driftLayout = QGridLayout(self.driftPanel)
        driftLayout.setContentsMargins(14, 10, 14, 10)
        driftLayout.setHorizontalSpacing(12)
        driftLayout.setVerticalSpacing(4)
        header, _aside = kicker_row("Drift", "Newkirk model")
        copy = link_button("Copy", self._copy_drift)
        copy.setToolTip("Copy the measurement as text, with its dates")
        header.layout().addWidget(copy)
        driftLayout.addWidget(header, 0, 0, 1, 2)
        self.driftValues = {}
        self._drift_text = ""  # what Copy copies
        tips = {
            "Fundamental": "The source's radial speed if this is emission at the plasma frequency, "
                           "in Newkirk's density model",
            "Harmonic": "The source's radial speed if this is emission at twice the plasma frequency, "
                        "in Newkirk's density model",
        }
        for row, name in enumerate(("Start", "End", "Δt", "Δf", "Drift", "Fundamental", "Harmonic"), start=1):
            label = QLabel(name)
            label.setObjectName("Hint")
            label.setMinimumWidth(label.fontMetrics().horizontalAdvance("Solar XY"))
            value = QLabel()
            value.setObjectName("Mono")
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            for part in (label, value):
                part.setToolTip(tips.get(name, ""))
            driftLayout.addWidget(label, row, 0)
            driftLayout.addWidget(value, row, 1)
            self.driftValues[name] = value
        driftLayout.setColumnStretch(1, 1)
        self.driftPanel.hide()
        panelLayout.addWidget(self.driftPanel)

        self.cursorReadout = CursorReadout(rows=("Time", "Frequency", "Intensity"), state="no spectrum")
        panelLayout.addWidget(self.cursorReadout)
        return panel

    def _field_label(self, text):
        label = QLabel(text)
        label.setObjectName("FieldLabel")
        label.setFixedWidth(64)
        return label

    def _display_block(self):
        """Colormap, Scale (and γ for Gamma), Limits (and min/max for
        Custom), Average."""
        block = QWidget()
        layout = QVBoxLayout(block)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        layout.addWidget(kicker("Display"))
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

        def addRow(label, field):
            row = grid.rowCount()
            if isinstance(label, str):
                label = self._field_label(label)
            grid.addWidget(label, row, 0)
            grid.addWidget(field, row, 1)

        self.cmapCombo = QComboBox()
        self.cmapCombo.setIconSize(QSize(36, 8))
        for name in (
            "inferno", "viridis", "plasma", "magma", "cividis", "turbo", "jet",
            "gray", "gray_r", "bone", "afmhot", "cubehelix", "Greens", "gist_heat",
        ):
            self.cmapCombo.addItem(colormap_swatch(name), name)
        self.cmapCombo.setCurrentText("inferno")
        self.cmapCombo.setToolTip("The colours of the spectrum, from its low values to its high ones")
        self.cmapCombo.currentTextChanged.connect(self.onCmapChanged)
        addRow("Colormap", self.cmapCombo)

        self._scaleButtons = {}
        group = QButtonGroup(block)
        for mode, tip in (
            ("Linear", "Colours in proportion to the values"),
            ("Log", "Equal ratios of the values in equal steps of colour: brings out faint emission the most"),
            ("Sqrt", "Brings out faint emission"),
            ("Gamma", "The values to a power you set: below 1 brings out faint emission, above 1 the bright"),
        ):
            button = QPushButton(mode)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, m=mode: self.onScaleModeChanged(m))
            group.addButton(button)
            self._scaleButtons[mode] = button
        self._scaleButtons["Linear"].setChecked(True)
        addRow("Scale", segmented(list(self._scaleButtons.values()), stretch=True, role="HeaderSegmented"))

        # γ, indented under Scale (Gamma only)
        self.gammaLabel = QLabel("γ")
        self.gammaLabel.setObjectName("Hint")
        self.gammaLabel.setContentsMargins(8, 0, 0, 0)
        self.gammaSlider = QSlider(Qt.Horizontal)
        self.gammaSlider.setObjectName("GammaSlider")
        self.gammaSlider.setRange(1, 300)
        self.gammaSlider.setValue(100)
        self.gammaSlider.setToolTip("The power: below 1 brings out faint emission, above 1 the bright")
        self.gammaSlider.valueChanged.connect(self.onGammaChanged)
        self.gammaSlider.sliderReleased.connect(self._apply_gamma_change)
        self.gammaValue = QLabel("1.00")
        self.gammaValue.setObjectName("Mono")
        self.gammaValue.setFixedWidth(36)
        self.gammaValue.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.gammaRow = QWidget()
        gammaLayout = QHBoxLayout(self.gammaRow)
        gammaLayout.setContentsMargins(0, 0, 0, 0)
        gammaLayout.setSpacing(10)
        gammaLayout.addWidget(self.gammaSlider, 1)
        gammaLayout.addWidget(self.gammaValue)
        addRow(self.gammaLabel, self.gammaRow)

        # Limits: Auto (minimum to maximum), a percentile range (click it
        # again for the others) or Custom
        self._percentile = "0.5-99.5%"
        self._limitsButtons = {}
        group = QButtonGroup(block)
        for key, text, tip in (
            ("auto", "Auto", "Colours from the lowest value to the highest"),
            ("pct", "", "Colours between these percentiles of the values. Click again for others"),
            ("custom", "Custom", "Colours between the two values you set, from the limits in use"),
        ):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, k=key: self._choose_limits(k))
            group.addButton(button)
            self._limitsButtons[key] = button
        self._percentMenu = QtWidgets.QMenu(self)
        self._percentActs = {}
        group = QtWidgets.QActionGroup(self._percentMenu)
        for option in list(PERCENTILES)[1:]:  # (the first is Auto)
            act = self._percentMenu.addAction(
                self._dash(option), lambda o=option: self._choose_percentile(o)
            )
            act.setCheckable(True)
            act.setChecked(option == self._percentile)
            group.addAction(act)
            self._percentActs[option] = act
        self._limits_choice = "pct"
        self._limitsButtons["pct"].setText(self._dash(self._percentile))
        self._limitsButtons["pct"].setChecked(True)
        addRow("Limits", segmented(list(self._limitsButtons.values()), stretch=True, role="HeaderSegmented"))

        # The values' histogram with the range on it, its markers dragged
        # to set the range by eye (as in SolarViewer's inspector); the
        # spectrum follows a drag every so often, and in full on release
        self.levels = LevelsHistogram()
        self.levels.canvas.setToolTip(
            "Drag the markers to set the limits.\nDouble-click for the lowest to the highest value (Auto)."
        )
        self.levels.rangeEdited.connect(self._on_levels_dragged)
        self.levels.rangeChanged.connect(self._on_levels_set)
        self.levels.fitRequested.connect(lambda: self._limitsButtons["auto"].click())
        self._levels_range = None
        self._levels_timer = QTimer(self)
        self._levels_timer.setSingleShot(True)
        self._levels_timer.setInterval(60)
        self._levels_timer.timeout.connect(self._apply_levels)
        grid.addWidget(self.levels, grid.rowCount(), 0, 1, 2)

        self.vminEntry = QLineEdit()
        self.vminEntry.setMinimumWidth(50)
        self.vminEntry.setPlaceholderText("Min")
        self.vminEntry.setToolTip("The value where the colours begin; Enter applies it")
        self.vminEntry.editingFinished.connect(self.onManualRangeChanged)
        self.vmaxEntry = QLineEdit()
        take_comma(self.vminEntry, self.vmaxEntry)
        self.vmaxEntry.setMinimumWidth(50)
        self.vmaxEntry.setPlaceholderText("Max")
        self.vmaxEntry.setToolTip("The value where the colours end; Enter applies it")
        self.vmaxEntry.editingFinished.connect(self.onManualRangeChanged)
        self.manualLimitsWidget = QWidget()
        manualLayout = QHBoxLayout(self.manualLimitsWidget)
        manualLayout.setContentsMargins(0, 0, 0, 0)
        manualLayout.setSpacing(6)
        manualLayout.addWidget(self.vminEntry)
        dash = QLabel("–")
        dash.setObjectName("Meta")
        manualLayout.addWidget(dash)
        manualLayout.addWidget(self.vmaxEntry)
        self.manualLimitsLabel = self._field_label("")
        addRow(self.manualLimitsLabel, self.manualLimitsWidget)
        self._show_row(self.gammaLabel, self.gammaRow, False)
        self._show_row(self.manualLimitsLabel, self.manualLimitsWidget, False)

        # Averaging: the resolution shown (and saved; flags and masks are
        # applied before it, the background after)
        self.timeBinSpin = QSpinBox()
        self.timeBinSpin.setRange(1, 10000)
        self.timeBinSpin.setPrefix("t  ×")
        self.timeBinSpin.setToolTip("Mean of every so many samples in time (in saved files too)")
        self.timeBinSpin.setAccessibleName("Average in time")
        self.freqBinSpin = QSpinBox()
        self.freqBinSpin.setRange(1, 4096)
        self.freqBinSpin.setPrefix("ν  ×")
        self.freqBinSpin.setToolTip("Mean of every so many channels (in saved files too)")
        self.freqBinSpin.setAccessibleName("Average in frequency")
        self._bin_timer = QTimer(self)
        self._bin_timer.setSingleShot(True)
        self._bin_timer.timeout.connect(self._apply_binning)
        for spin in (self.timeBinSpin, self.freqBinSpin):
            spin.valueChanged.connect(lambda _: self._bin_timer.start(400))
        averageWidget = QWidget()
        averageRow = QHBoxLayout(averageWidget)
        averageRow.setContentsMargins(0, 0, 0, 0)
        averageRow.setSpacing(6)
        averageRow.addWidget(self.timeBinSpin, 1)
        averageRow.addWidget(self.freqBinSpin, 1)
        addRow("Average", averageWidget)
        return block

    @staticmethod
    def _dash(option):
        """"0.5-99.5%" as shown: "0.5–99.5%"."""
        return option.replace("-", "–")

    def _step_card(self, number, title):
        """A numbered step of Clean: (card, header layout, body layout)."""
        card = QFrame()
        card.setObjectName("StepCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.setSpacing(8)
        dot = QLabel(str(number))
        dot.setObjectName("StepDot")
        dot.setAlignment(Qt.AlignCenter)
        dot.setFixedSize(18, 18)
        card.dot = dot
        name = QLabel(title)
        name.setObjectName("StepName")
        header.addWidget(dot)
        header.addWidget(name)
        header.addStretch()
        layout.addLayout(header)
        bodyLayout = QVBoxLayout()
        bodyLayout.setContentsMargins(26, 0, 0, 0)
        bodyLayout.setSpacing(10)
        layout.addLayout(bodyLayout)
        return card, header, bodyLayout

    @staticmethod
    def _set_on(card, on):
        """A step that is on: a hairline round it, its number filled."""
        for widget in (card, card.dot):
            widget.setProperty("on", "true" if on else "false")
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    def _clean_block(self):
        """Changes to the data, kept for the whole file and saved with it,
        in the order they are applied: masks, RFI flags, background."""
        block = QWidget()
        layout = QVBoxLayout(block)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        layout.addWidget(kicker("Clean"))

        # 1. Masks
        card, head, body = self._step_card(1, "Masks")
        self.maskSummary = ElidedLabel(role="Meta", mode=Qt.ElideRight)
        self.maskSummary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head.addWidget(self.maskSummary, 1)
        hint = QLabel(
            'Draw with <span style="font-weight:600">Mask</span> in the toolbar to blank time or frequency ranges'
        )
        hint.setToolTip("Masks hold for the whole file, and come back when it is opened again")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        body.addWidget(hint)
        # Extend: the selected mask's channels, or those of all masks shown
        self.extendSelectedAct = QAction("Extend the selected mask", self)
        self.extendSelectedAct.setToolTip("Mask its channels at all times of the file")
        self.extendSelectedAct.triggered.connect(self.onExtendSelectedMask)
        self.extendAllAct = QAction("Extend all masks shown", self)
        self.extendAllAct.setToolTip("Mask the channels of every mask shown at all times of the file")
        self.extendAllAct.triggered.connect(self.onExtendMask)
        extendMenu = QtWidgets.QMenu(self)
        extendMenu.setToolTipsVisible(True)
        extendMenu.addAction(self.extendSelectedAct)
        extendMenu.addAction(self.extendAllAct)
        self.extendMaskBtn = QToolButton()
        self.extendMaskBtn.setObjectName("GhostTool")
        self.extendMaskBtn.setPopupMode(QToolButton.MenuButtonPopup)
        self.extendMaskBtn.setMenu(extendMenu)
        self.extendMaskBtn.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.extendMaskBtn.clicked.connect(self.onExtendDefault)
        self.clearMaskBtn = QPushButton("Clear")
        self.clearMaskBtn.setObjectName("GhostButton")
        self.clearMaskBtn.setToolTip("Remove all masks and Keep boxes (Undo brings them back)")
        self.clearMaskBtn.clicked.connect(self.onClearMasks)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        buttons.addWidget(self.extendMaskBtn)
        buttons.addWidget(self.clearMaskBtn)
        buttons.addStretch()
        body.addLayout(buttons)
        layout.addWidget(card)

        # 2. RFI flagging (automatic: rfi_flagging.py), on or off for all
        # that is shown, and for the file saved
        self.rfiCard, head, body = self._step_card(2, "RFI flagging")
        self.rfiSettingsBtn = link_button("Settings…", self.openRfiSettings)
        self.rfiSettingsBtn.setToolTip("What counts as RFI, what flagged pixels become and how they show")
        head.addWidget(self.rfiSettingsBtn)
        self.rfiBtn = QCheckBox()
        self.rfiBtn.setObjectName("Switch")
        self.rfiBtn.setAccessibleName("RFI flagging")
        self.rfiBtn.setToolTip(
            "Flag interference by itself (spikes, narrow lines, sharp edges), in all that is shown and saved"
        )
        self.rfiBtn.toggled.connect(self.onRfiToggled)
        self.rfiBtn.toggled.connect(lambda on: self._set_on(self.rfiCard, on))
        head.addWidget(self.rfiBtn)
        self.rfiSlider = QSlider(Qt.Horizontal)
        self.rfiSlider.setRange(0, 100)
        self.rfiSlider.setValue(50)
        self.rfiSlider.setToolTip("How weak an outlier is flagged: strong flags more. The middle is the default")
        self.rfiSlider.setAccessibleName("Flagging, from gentle to strong")
        self._rfi_timer = QTimer(self)
        self._rfi_timer.setSingleShot(True)
        self._rfi_timer.timeout.connect(self._rfi_settings_changed)
        self.rfiSlider.valueChanged.connect(lambda _: self._rfi_timer.start(300))
        sensitivity = QHBoxLayout()
        sensitivity.setSpacing(10)
        for text in ("gentle", None, "strong"):
            if text is None:
                sensitivity.addWidget(self.rfiSlider, 1)
            else:
                end = QLabel(text)
                end.setObjectName("Meta")
                sensitivity.addWidget(end)
        body.addLayout(sensitivity)
        # How much of what is shown it flags, and what it leaves out
        self.rfiNote = QLabel()
        self.rfiNote.setObjectName("Meta")
        self.rfiNote.setWordWrap(True)
        body.addWidget(self.rfiNote)
        layout.addWidget(self.rfiCard)

        # 3. Background: each channel's median over time, divided out or
        # subtracted (the switch replaces the old Normalise button)
        self.bgCard, head, body = self._step_card(3, "Background")
        self.normBtn = QCheckBox()
        self.normBtn.setObjectName("Switch")
        self.normBtn.setAccessibleName("Background")
        self.normBtn.setToolTip("Take out each channel's median over time: the receiver's response and the quiet Sun")
        self.normBtn.toggled.connect(self.onBandpassNorm)
        head.addWidget(self.normBtn)
        self.bandpassScopeCombo = QComboBox()
        self.bandpassScopeCombo.addItem("Whole file", "file")
        self.bandpassScopeCombo.addItem("Page", "page")
        self.bandpassScopeCombo.setCurrentIndex(self.bandpassScopeCombo.findData(self._bandpass_scope))
        self.bandpassScopeCombo.setToolTip("The times the median is taken over")
        self.bandpassScopeCombo.currentIndexChanged.connect(self.onBandpassScopeChanged)
        self.bandpassMethodCombo = QComboBox()
        self.bandpassMethodCombo.addItem("Divide", "divide")
        self.bandpassMethodCombo.addItem("Subtract", "subtract")
        self.bandpassMethodCombo.setToolTip(
            "Divide: how many times the background. Subtract: how much above it, in the file's unit"
        )
        self.bandpassMethodCombo.setAccessibleName("Divide or subtract")
        self.bandpassMethodCombo.currentIndexChanged.connect(self.onBandpassMethodChanged)
        combos = QHBoxLayout()
        combos.setSpacing(6)
        combos.addWidget(self.bandpassScopeCombo, 1)
        combos.addWidget(self.bandpassMethodCombo, 1)
        body.addLayout(combos)
        self.bandpassDescription = QLabel()
        self.bandpassDescription.setObjectName("Meta")
        self.bandpassDescription.setWordWrap(True)
        body.addWidget(self.bandpassDescription)
        self._describe_background()
        layout.addWidget(self.bgCard)
        for card in (self.rfiCard, self.bgCard):
            self._set_on(card, False)

        self._update_mask_summary()
        return block

    def _describe_background(self):
        """The Background step's choice of times, named after the time bar's
        mode, and what the step does as set."""
        page = self.bandpassScopeCombo.findData("page")
        self.bandpassScopeCombo.setItemText(
            page, {"Windowed": "Page", "Range": "Range"}.get(self._nav_mode, "Whole file")
        )
        over = {"Windowed": "each page", "Range": "the range"}.get(self._nav_mode, "the whole file")
        if self._bandpass_scope == "file":
            over = "the whole file"
        does = "Divides each channel by its" if self._bandpass_method == "divide" else "Subtracts each channel's"
        blank = self._undivided_text()
        self.bandpassDescription.setText(f"{does} median over {over}" + (f"\n{blank}" if blank else ""))

    def _undivided_text(self):
        """How many of the channels shown Divide leaves blank, and why ("" if
        none)."""
        if not self._undivided or self._original_data is None:
            return ""
        count = self._original_data.shape[1]
        return f"{self._undivided:,} of {count:,} channels blank: only Subtract works with a median of zero or below"

    @staticmethod
    def _show_row(label, field, visible):
        label.setVisible(visible)
        field.setVisible(visible)

    # ------------------------------- Tools --------------------------------------
    _TOOL_HINTS = {
        "pan": "Drag to move, scroll to zoom (over an axis: that axis alone); R shows it all",
        "roi": "Drag a box over what to blank. Click a mask and press Delete to remove it",
        "keep": "Drag a box over what the RFI flagging must leave alone. Click one and press Delete to remove it",
        "cross": "Click a point for its light curve and its spectrum",
        "drift": "Click the start of a burst, then its end",
    }
    _TOOL_NAMES = {"pan": "Pan", "roi": "Mask", "keep": "Keep", "cross": "Profile", "drift": "Drift"}

    def _tools(self):
        """The tools' buttons, by name; Pan is on when none of them is."""
        return {
            "roi": self.roiButton, "keep": self.keepBtn, "cross": self.crossBtn, "drift": self.driftBtn,
        }

    def _choose_pan(self):
        for button in self._tools().values():
            button.setChecked(False)
        self.panBtn.setChecked(True)

    def _choose_tool(self, name, on):
        """The tool ``name`` switched on, the one before it off, or itself
        off again; without a spectrum none is on."""
        buttons = self._tools()
        if on and self._original_data is None:
            buttons[name].setChecked(False)
            return
        if on:
            for other, button in buttons.items():
                if other != name and button.isChecked():
                    button.setChecked(False)
        if name in ("roi", "keep"):
            self.canvas.enable_roi_selector(on, self._mask_roi_values if name == "roi" else self._keep_roi_values)
            self._show_keep_boxes()
        elif name == "cross":
            self.canvas.enable_cross_section(on)
        else:
            self.canvas.enable_drift(on)
            self._clear_drift_panel()

    def _update_tool_hint(self):
        """Pan is on when no other tool is; the status bar says how to use
        the tool chosen. (Changing tools deselects.)"""
        if getattr(self, "_selected_region", None) is not None:
            self._select_region(None)
        active = next((name for name, b in self._tools().items() if b.isChecked()), "pan")
        changed = active != getattr(self, "_active_tool", "pan")
        self._active_tool = active
        self.panBtn.setChecked(active == "pan")
        if changed:
            hint = self._TOOL_HINTS[active]
            if active == "keep" and not self._rfi_enabled:
                hint += ". It counts once RFI flagging is on"
            self.statusBar().showMessage(hint, 8000)
        if hasattr(self, "driftPanel"):
            self.driftPanel.setVisible(active == "drift" and bool(self.driftValues["Drift"].text()))
        self._update_status_summary()

    def stepBack(self):
        """Escape, one thing at a time: a time being typed, half a drift
        measurement, the region selected, the time held for the Image
        button (or marked), and last the tool."""
        typed = QtWidgets.QApplication.focusWidget()
        if isinstance(typed, QLineEdit):
            if typed is self.gotoEdit:
                typed.clear()
            elif typed in (self.rangeFromEdit, self.rangeToEdit) and self._range is not None:
                self._set_range_edits(*self._range)
            self.canvas.graphics_widget.setFocus()
        elif self.canvas.cancel_drift():
            self.statusBar().showMessage("Start point dropped: click the start of the burst again", 5000)
        elif self._selected_region is not None:
            self._select_region(None)
        elif self._image_time_pinned or self.canvas.time_marked():
            self._unpin_image_time()
        else:
            self._choose_pan()

    # ------------------------------ The cursor ----------------------------------
    def updateHoverInfo(self, time_str, freq_str, val):
        """The pinned readout: the sample under the cursor, or why none."""
        if not time_str and not freq_str:
            self.cursorReadout.set_state("off the spectrum" if self._original_data is not None else "no spectrum")
            return
        muted = self._palette["text_secondary"]
        if val is None or np.isnan(val):
            why = self._why_blank(*self.canvas.hovered) if self.canvas.hovered else "no data"
            value = f'none <span style="color:{muted}">· {why}</span>'
        else:
            value = readable_number(val)
            if self._is_bandpass_enabled:
                how = "× background" if self._bandpass_method == "divide" else "above background"
                value += f' <span style="color:{muted}">· {how}</span>'
        when = time_str if self.canvas._time_axis is None else f"{time_str} UTC"
        self.cursorReadout.show_cursor(when, freq_str, value, state="on spectrum")

    def _why_blank(self, ti, fi):
        """Why the sample shown at (``ti``, ``fi``) has no value: the file
        has none there, a mask, the RFI flags, or a median that nothing can
        be divided by."""
        if self._shown_raw is None:
            return "no data"
        raw, flags = self._shown_raw[0], self._rfi_page_flags
        time_bin, freq_bin = self._bin
        block = np.s_[ti * time_bin : (ti + 1) * time_bin, fi * freq_bin : (fi + 1) * freq_bin]
        if not np.isfinite(raw[block]).any():
            return "no data"
        t0, t1, f0, f1 = self._file_ranges(ti, ti, fi, fi)
        if any(f0 <= channel < f1 for channel in self._global_masked_freq_indices) or any(
            m[0] < t1 and t0 < m[1] and m[2] < f1 and f0 < m[3] for m in self._masks
        ):
            return "masked"
        if flags is not None and flags[block].any():
            return "flagged as RFI"
        return "no background to divide by" if self._undivided else "no data"

    # --------------------- SolarViewer's image at a time ------------------------
    def _on_cursor_sample(self, t, f):
        """The Image button follows the cursor (unless a click holds a time)."""
        if not self._image_time_pinned:
            self._set_image_time(t, f)

    def _pin_image_time(self, t, f):
        """A click on the spectrum: the Image button holds that time, marked
        on the plot, until the next click (or Escape). Not without
        SolarViewer to show an image, nor for a click that measures a drift."""
        if not self.link.connected or self.driftBtn.isChecked():
            return
        self._image_time_pinned = True
        self.canvas.mark_time(t)
        self._set_image_time(t, f)
        self.statusBar().showMessage(
            f"Image at {clock(t, 0)} is held: click elsewhere for another time, Esc to let go", 6000
        )

    def _set_image_time(self, t, f):
        self._image_time = (t, f)
        self._show_image_time()

    def _show_image_time(self):
        """The Image button: the time it asks for, in the accent when held."""
        button, held = self.imageAtTimeBtn, self._image_time_pinned
        when = clock(self._image_time[0], 0) if self._image_time and self.link.connected else ""
        button.setText(f"Image at {when}" if when else "Image at cursor")
        set_tip(
            button,
            f"Show SolarViewer's image nearest {when}, the time clicked (Esc: follow the cursor again)"
            if held
            else "Show SolarViewer's image nearest the time under the cursor. Click the spectrum to hold a time",
        )
        if button.property("held") != held:
            button.setProperty("held", held)
            button.style().unpolish(button)
            button.style().polish(button)

    def _unpin_image_time(self):
        self._image_time_pinned = False
        self.canvas.mark_time(None)
        self._show_image_time()

    def onImageAtTime(self):
        """Ask SolarViewer for its image at the time on the button."""
        if self._image_time is None:
            self.statusBar().showMessage("Point at the spectrum first", 4000)
            return
        t, f = self._image_time
        self.canvas.mark_time(t)
        self.sendTimeToViewer(t, f)

    # ---------------------------- Status Bar ------------------------------------
    def _createStatusBar(self):
        """A summary of the state: the page, the cleaning, the tool."""
        self.pageStatus = QLabel()
        self.cleanStatus = QLabel()
        self.toolStatus = QLabel()
        # (16px between the items, 12px from the window's edges)
        self.pageStatus.setContentsMargins(10, 0, 8, 0)
        self.cleanStatus.setContentsMargins(8, 0, 0, 0)
        self.toolStatus.setContentsMargins(8, 0, 10, 0)
        # The file shown (the plot has no title); a long name leaves room for
        # what the bar says (resizeEvent)
        self.fileLabel = ElidedLabel(role="FileName")
        self.fileLabel.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Preferred)
        self.statusBar().addWidget(self.pageStatus)
        self.statusBar().addWidget(self.cleanStatus)
        self.statusBar().addPermanentWidget(self.fileLabel)
        self.statusBar().addPermanentWidget(self.toolStatus)
        self._update_status_summary()

    def _part(self):
        """What is shown at a time, in a word: "page", "range" or "file"."""
        return {"Windowed": "page", "Range": "range"}.get(self._nav_mode, "file")

    def _update_status_summary(self):
        """The file's name, the span shown, the status bar's summary and
        what can be used (after any change of page, cleaning or tool)."""
        if not hasattr(self, "toolStatus"):
            return
        name = os.path.basename(self.current_filename) if self.current_filename else ""
        if name and self._image_name():
            name += f"  ·  {self._image_name()}"
        if name and self._previewing():
            name += "  ·  " + ("loading full resolution…" if self._pending_page >= 0 else "preview only")
        self.fileLabel.setFullText(name)

        times = self._full_time_axis
        span = ""
        if times is not None and len(times):
            start, stop = self._page_bounds(self._current_page)
            span = self._span_text(start, max(start, stop - 1))
        self.pageSpanLabel.setText(span)
        self.navGroup.set_wanted(self.pageSpanLabel, self._nav_mode != "Range")
        self.pagerWidget.setVisible(self._nav_mode == "Windowed")
        self.viewStack.setCurrentIndex(0 if self.hdul is None else 1)
        self.levels.setVisible(self.hdul is not None)
        if self.hdul is None:
            self.emptyCanvas.refresh()

        if times is None:
            page = "No file open"
        elif self._nav_mode == "Windowed":
            page = f"Page {self._current_page + 1} of {self._total_pages} · {span}"
        elif self._nav_mode == "Range":
            page = f"Range {span}"
        else:
            page = f"Whole file · {span}"
        self.pageStatus.setText(page)

        if self._is_bandpass_enabled:
            background = "Background ÷" if self._bandpass_method == "divide" else "Background −"
        else:
            background = "Background off"
        masks = len(self._masks)
        self.cleanStatus.setText(
            f"{background} · RFI {'on' if self._rfi_enabled else 'off'} · {masks} mask{'s' * (masks != 1)}"
        )
        self.toolStatus.setText(self._TOOL_NAMES.get(getattr(self, "_active_tool", "pan"), ""))
        self._describe_background()
        self._note_rfi()
        self._update_usable()

    def _update_usable(self):
        """What there is nothing for, greyed, its tooltip saying why."""
        none = "" if self.hdul is not None else "Open a spectrum first"
        for control in (self.displayBlock, self.cleanBlock, *self._tool_groups, self.imageAtTimeBtn):
            set_usable(control, none)
        for act in (
            self.saveAct, self.saveRemoteAct, self.exportAct, self.loadMasksAct, self.viewMetaAct,
            self.zoomInAct, self.zoomOutAct, self.resetViewAct, self.gotoAct, self.rangeAct,
        ):
            set_usable(act, none)
        if not none and not self.link.connected:
            set_usable(
                self.imageAtTimeBtn, "Shows the image at a time in SolarViewer: open this viewer from its Apps menu"
            )
        set_usable(
            self.driftBtn,
            none or ("" if self._full_freq_axis is not None else "This spectrum gives no frequencies to measure a drift in"),
        )

        # Pages
        pages = none or ("" if self._nav_mode == "Windowed" else "There are pages with Pages chosen in the time bar")
        set_usable(self.prevPageAct, pages or ("" if self._current_page > 0 else "This is the first page"))
        set_usable(
            self.nextPageAct,
            pages or ("" if self._current_page < self._total_pages - 1 else "This is the last page"),
        )

        # The file's images
        set_usable(
            self.imageMenu.menuAction(),
            none or ("" if len(self._images) > 1 else "The file has no other image of the spectrum's size"),
        )
        square = not none and len(self._full_time_axis) == self._channel_count()
        set_usable(
            self.swapAct,
            none or ("" if square else "The image's sides differ in length, so which one is time is certain"),
        )

        # Cleaning
        drawn = bool(self._masks or self._global_masked_freq_indices or self._keeps)
        set_usable(self.saveMasksAct, none or ("" if drawn else "There are no masks or Keep boxes"))
        set_usable(self.clearMaskBtn, none or ("" if drawn else "There are no masks or Keep boxes"))
        self._update_extend_button()
        set_usable(self.extendMaskBtn, none or ("" if self._masks else "Draw a mask first"))
        cleaning = Cleaning() if none else self._cleaning()
        set_usable(self.revertAct, none or ("" if cleaning != Cleaning() else "The spectrum is as the file has it"))
        set_usable(
            self.compareAct,
            none or ("" if cleaning._replace(averaged=(1, 1), keeps=()) != Cleaning() else "Nothing is cleaned yet"),
        )
        set_usable(
            self.bandpassScopeCombo,
            none or ("" if self._nav_mode != "Full" else "The whole file is shown: its median is the only one"),
        )
        self._update_undo_actions()
        set_usable(
            self.deleteRegionAct,
            none or ("" if self._selected_region else "With the Mask or Keep tool, click a mask or Keep box first"),
        )

    def _viewer_style(self, p):
        """What only this window has: the step cards, the field labels, the
        file name, the chosen tool in the accent, the toolbar's type."""
        # (a filled step's number: accent-100 on accent-700 in the dark,
        # white on the lighter accent in the light theme)
        dot_text = p["text_bright"] if self.current_theme == "dark" else p["highlight_text"]
        return f"""
            QLabel#FileName {{
                color: {p["text_dim"]};
                font-family: monospace;
            }}
            QLabel#FieldLabel {{ color: {p["text_dim"]}; font-size: 9pt; }}
            QLabel#Mono[dim="true"] {{ color: {p["text_dim"]}; font-size: 9pt; }}
            QWidget#TimeBar QLineEdit, QWidget#TimeBar QDoubleSpinBox {{
                font-size: 9pt;
                min-height: 22px;
                padding: 2px 8px;
            }}
            QWidget#TimeBar QLabel {{ font-size: 9pt; }}
            QWidget#TimeBar QPushButton#NavButton {{
                min-width: 26px;
                max-width: 26px;
                min-height: 26px;
                max-height: 26px;
                padding: 0px;
                border: none;
                color: {p["text_strong"]};
            }}
            QWidget#TimeBar QPushButton#NavButton:disabled {{ color: {p["disabled"]}; }}
            QFrame#HeaderSegmented QPushButton {{ font-size: 9pt; }}
            QFrame#HeaderSegmented QPushButton:checked:disabled,
            QFrame#CanvasBar QFrame#Segmented QPushButton:checked:disabled {{
                color: {p["disabled"]};
                border-color: {p["border"]};
            }}
            QFrame#CanvasBar QFrame#Segmented QPushButton {{
                font-size: 9pt;
                min-height: 20px;
                padding: 0px 10px;
            }}
            QFrame#CanvasBar[tight="true"] QFrame#Segmented QPushButton {{ padding: 0px 6px; }}
            QFrame#CanvasBar QFrame#Segmented QPushButton:checked:enabled {{
                color: {p["highlight"]};
                border-color: {p["highlight"]};
            }}
            QFrame#CanvasBar QPushButton {{ font-size: 9pt; }}
            QFrame#CanvasBar QPushButton[held="true"] {{
                color: {p["highlight"]};
                border-color: {p["highlight"]};
            }}
            QWidget#PanelBody {{ background-color: {p["window"]}; }}
            QSplitter#PanelSplitter::handle {{ background-color: transparent; }}
            QSplitter#PanelSplitter::handle:hover {{ background-color: {p["highlight_soft"]}; }}
            QFrame#StepCard {{
                background-color: {p["surface"]};
                border: 1px solid transparent;
                border-radius: 6px;
            }}
            QFrame#StepCard[on="true"] {{ border-color: {p["border_light"]}; }}
            QFrame#StepCard QLabel {{ background-color: transparent; }}
            QLabel#StepName {{ color: {p["text"]}; font-size: 9pt; }}
            QLabel#StepDot {{
                color: {p["text_dim"]};
                font-size: {FONT_META}pt;
                border: 1px solid {p["disabled"]};
                border-radius: 9px;
            }}
            QLabel#StepDot[on="true"] {{
                color: {dot_text};
                background-color: {p["highlight_deep"]};
                border-color: {p["highlight_deep"]};
            }}
            QLabel#FieldLabel:disabled, QLabel#StepName:disabled, QLabel#StepDot:disabled {{
                color: {p["disabled"]};
            }}
            QFrame#StepCard QPushButton {{ font-size: 9pt; }}
            QToolButton#GhostTool {{
                background-color: transparent;
                color: {p["text_secondary"]};
                border: 1px solid transparent;
                border-radius: 6px;
                padding: 4px 22px 4px 0px;
                font-size: 9pt;
                font-weight: 500;
            }}
            QToolButton#GhostTool:hover {{ background-color: {p["hover"]}; color: {p["text"]}; }}
            QToolButton#GhostTool:disabled {{ color: {p["disabled"]}; }}
            QToolButton#GhostTool::menu-button {{ border: none; width: 16px; }}
        """

    def _applyStyle(self):
        """Apply the global application theme."""
        theme_manager.set_theme(self.current_theme)
        apply_theme()
        self._restyle(get_palette(self.current_theme))

    def _restyle(self, palette):
        """The window's own colours, and the icons drawn in them."""
        self.current_theme = theme_manager.current_theme
        self._palette = palette
        self.setStyleSheet(self._viewer_style(palette))
        for button, name in self._icon_buttons:
            button.setIcon(spectra_icon(name, self._palette))
        self._gotoIcon.setIcon(spectra_icon("clock", self._palette, 13))
        self._set_page_label(self._current_page + 1, self._total_pages)
        self.canvas._apply_canvas_theme_colors()
        self.minimap.update()

        # Set hand cursor for all interactive elements programmatically
        self._setHandCursorRecursive(self)

    def _setHandCursorRecursive(self, widget):
        """Recursively set PointingHandCursor for all buttons and interactive widgets."""
        from PyQt5.QtWidgets import QAbstractButton, QComboBox, QTabBar, QMenu, QMenuBar

        # Check if this widget should have a hand cursor
        if isinstance(widget, (QAbstractButton, QComboBox, QMenu, QMenuBar)):
            widget.setCursor(Qt.PointingHandCursor)

        # For QTabWidget, we need to set it on the bar
        if isinstance(widget, QTabBar):
            widget.setCursor(Qt.PointingHandCursor)

        # Recurse into children
        for child in widget.children():
            if isinstance(child, QtWidgets.QWidget):
                self._setHandCursorRecursive(child)

    def activity_area(self):
        """Where a pill says what is going on (ui.activity): over the spectrum."""
        return getattr(self, "canvas", None)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "fileLabel"):
            self.fileLabel.setMaximumWidth(self.width() * 2 // 5)

    def closeEvent(self, event):
        if self._working:
            event.ignore()  # (its dialog holds the window, as after a moment it will)
            return
        self.hide()  # (stopping what runs, and the server, can take seconds)
        for popup in list(self.canvas._popups):  # (each leaves the list as it goes)
            popup.close()
        self.canvas.release_gl()
        self._bin_timer.stop()
        self._rfi_timer.stop()
        self._stop_remote_reads(wait=True)
        self.hdul = None  # (a page about to be read, or just read, starts no reading any more)
        if self._remote_files is not None:
            self._remote_files.close()
            self._remote_files.connection.disconnect()
        super().closeEvent(event)

    OVERVIEW_PRESETS = ((0.0, 100.0), (0.1, 99.9), (1.0, 99.0), (2.0, 98.0), (5.0, 95.0))

    def _overview_percentiles(self):
        """The overview strip's percentile limits, as remembered."""
        settings = QSettings("SolarViewer", "DynamicSpectrumViewer")
        try:
            low = float(settings.value("overview_low", 1.0))
            high = float(settings.value("overview_high", 99.0))
        except (TypeError, ValueError):
            return 1.0, 99.0
        return (low, high) if 0.0 <= low < high <= 100.0 else (1.0, 99.0)

    def _build_overview_contrast_menu(self, viewMenu):
        """View > Overview contrast: the percentiles of the strip's values
        its colours run between."""
        from PyQt5.QtWidgets import QActionGroup

        menu = self._submenu(
            viewMenu, "Overview contrast", "The percentiles of its values between which the overview strip's colours run"
        )
        group = QActionGroup(self)
        current = self._overview_percentiles()
        for low, high in self.OVERVIEW_PRESETS:
            label = "Minimum to maximum" if (low, high) == (0.0, 100.0) else f"{low:g}–{high:g}%"
            act = menu.addAction(label)
            act.setCheckable(True)
            act.setChecked((low, high) == current)
            group.addAction(act)
            act.triggered.connect(lambda _=False, lh=(low, high): self._set_overview_percentiles(*lh))
            self.overviewContrastActs.append((act, (low, high)))
        self.overviewCustomAct = menu.addAction("Custom…")
        self.overviewCustomAct.setCheckable(True)
        self.overviewCustomAct.setChecked(current not in self.OVERVIEW_PRESETS)
        group.addAction(self.overviewCustomAct)
        self.overviewCustomAct.triggered.connect(self._ask_overview_percentiles)

    def _set_overview_percentiles(self, low, high):
        settings = QSettings("SolarViewer", "DynamicSpectrumViewer")
        settings.setValue("overview_low", low)
        settings.setValue("overview_high", high)
        self.minimap.set_percentiles(low, high)

    def _ask_overview_percentiles(self):
        from PyQt5.QtWidgets import QInputDialog

        low, high = self._overview_percentiles()
        text, ok = QInputDialog.getText(
            self, "Overview contrast", "The lowest and the highest percentile", text=f"{low:g}, {high:g}"
        )
        try:
            values = [float(v) for v in text.replace("%", "").replace("–", ",").replace(";", ",").split(",")]
            valid = ok and len(values) == 2 and 0.0 <= values[0] < values[1] <= 100.0
        except ValueError:
            valid = False
        if valid:
            self._set_overview_percentiles(*values)
        else:
            if ok:
                self.statusBar().showMessage("Type two numbers from 0 to 100, the lower one first: 1, 99", 5000)
            for act, lh in self.overviewContrastActs:  # (back to what is set)
                act.setChecked(lh == self._overview_percentiles())
            self.overviewCustomAct.setChecked(self._overview_percentiles() not in self.OVERVIEW_PRESETS)

    def _bandpass_profile(self, data):
        """The median over time of each channel: of ``data`` (the page), or
        with the "file" scope of the whole file (from its overview, so the
        same on every page)."""
        overview = self._full_lowres_data
        freq_bin = self._bin[1]
        whole = self._bandpass_scope == "file" and overview is not None
        if whole:
            key = (freq_bin, self._mask_version)
            cached = self._cached_bandpass_profile
            if cached is not None and cached[0] == key:
                profile = cached[1]
            else:
                # The overview's samples, masked as the file is
                times = self._full_time_axis[:: self._lowres_skip][: len(overview)]
                masked = self._apply_masks(overview, times)
                profile = _channel_medians(rebin(masked, freq_bin, axis=1))
                self._cached_bandpass_profile = (key, profile)
            if profile.shape[0] == data.shape[1]:
                return profile
        return _channel_medians(data)

    def _without_background(self, data):
        """(``data`` with _bandpass_profile divided out or subtracted, how
        many channels that leaves blank: those whose median is zero or below
        cannot be divided by it)."""
        profile = self._bandpass_profile(data)
        if self._bandpass_method == "subtract":
            return data - np.where(np.isfinite(profile), profile, 0.0).astype(data.dtype), 0
        blank = profile <= 0
        return data / np.where(blank, np.nan, profile).astype(data.dtype), int(blank.sum())

    def _display_data(self, data, time_axis, freq_axis, fast=False):
        """Show ``data`` (a page as read, (time, freq)): with the masks,
        averaged, and normalised as set. Copies only when it must."""
        if data.size < self.LARGE_DRAW:
            self._draw_data(data, time_axis, freq_axis, fast)
        else:
            with busy("Drawing the spectrum…", self):
                self._draw_data(data, time_axis, freq_axis, fast)

    LARGE_DRAW = 10_000_000  # samples: from here a draw takes a noticeable time
    LARGE_FILE = 10_000_000  # samples: from here a file opens in pages

    def _draw_data(self, data, time_axis, freq_axis, fast):
        self._shown_raw = (data, time_axis, freq_axis, fast)
        raw = data
        data = self._apply_rfi_flags(data, time_axis, fast)
        data = self._apply_masks(data, time_axis)
        data = self._fill_flags(raw, data, time_axis)
        time_axis, freq_axis = self._binned_axes(time_axis, freq_axis)
        data = self._binned(data)
        self._undivided = 0
        if self._is_bandpass_enabled:
            data, self._undivided = self._without_background(data)
        self._original_data = data

        self._time_axis = time_axis
        self._freq_axis = freq_axis
        self._suit_limits()
        self._show_rfi_extras(time_axis, freq_axis)

        self.canvas.set_data(
            self._original_data, self._time_axis, self._freq_axis, filename=self.current_filename
        )
        if self._scale_open:
            self._suit_scale()
        self.canvas.draw_spectrum(fast=fast)
        self.levels.set_data(self._original_data, self.canvas._vmin, self.canvas._vmax)
        if not fast:
            self.canvas.renew_profiles()
        self._updateNavigationStats()
        if self._goto_time is not None and not fast:
            target, self._goto_time = self._goto_time, None
            if time_axis is not None and time_axis[0] <= target <= time_axis[-1]:
                self._center_on_time(target)

    def _binned(self, data):
        """``data`` averaged as set (Averaging)."""
        time_bin, freq_bin = self._bin
        if time_bin > 1 or freq_bin > 1:
            return rebin(rebin(data, time_bin, 0), freq_bin, 1)
        return data

    def _binned_axes(self, time_axis, freq_axis):
        time_bin, freq_bin = self._bin
        if time_axis is not None and time_bin > 1:
            time_axis = rebin(np.asarray(time_axis, np.float64), time_bin, 0)
        if freq_axis is not None and freq_bin > 1:
            freq_axis = rebin(np.asarray(freq_axis, np.float64), freq_bin, 0)
        return time_axis, freq_axis

    _NOISE_NAMES = ("STDDEV", "STDEV", "STD", "SIGMA", "NOISE", "RMS")

    def _redisplay(self):
        """Show the page again (after a change of masks or settings)."""
        if self._shown_raw is not None:
            self._display_data(*self._shown_raw)

    # ----------------------- Undo/Redo Functionality ----------------------------
    def _cleaning(self):
        """All that changes the data shown and saved, as it is now."""
        rfi = None
        if self._rfi_enabled:
            looks = ("tint", "share")  # (of the flags, not of the data)
            options = tuple((k, v) for k, v in self._rfi_options.items() if k not in looks)
            rfi = (self.rfiSlider.value(), options)
        return Cleaning(
            masks=tuple(self._masks), channels=frozenset(self._global_masked_freq_indices),
            keeps=tuple(self._keeps), rfi=rfi,
            background=(self._bandpass_scope, self._bandpass_method) if self._is_bandpass_enabled else None,
            averaged=self._bin,
        )

    def _set_cleaning(self, state):
        """Clean as ``state`` (a Cleaning) says, and the panel to match;
        nothing is drawn yet. What is off keeps its settings."""
        self._masks, self._keeps = list(state.masks), list(state.keeps)
        self._global_masked_freq_indices = set(state.channels)
        self._rfi_enabled = state.rfi is not None
        self._is_bandpass_enabled = state.background is not None
        self._bin = state.averaged
        controls = [
            (self.rfiBtn.setChecked, self.rfiBtn, self._rfi_enabled),
            (self.normBtn.setChecked, self.normBtn, self._is_bandpass_enabled),
            (self.timeBinSpin.setValue, self.timeBinSpin, self._bin[0]),
            (self.freqBinSpin.setValue, self.freqBinSpin, self._bin[1]),
        ]
        if state.rfi is not None:
            sensitivity, options = state.rfi
            self._rfi_options.update(options)
            controls.append((self.rfiSlider.setValue, self.rfiSlider, sensitivity))
        if state.background is not None:
            self._bandpass_scope, self._bandpass_method = state.background
            for combo, value in (
                (self.bandpassScopeCombo, self._bandpass_scope), (self.bandpassMethodCombo, self._bandpass_method),
            ):
                controls.append((combo.setCurrentIndex, combo, combo.findData(value)))
        for set_value, widget, value in controls:
            widget.blockSignals(True)
            set_value(value)
            widget.blockSignals(False)
        for card, on in ((self.rfiCard, self._rfi_enabled), (self.bgCard, self._is_bandpass_enabled)):
            self._set_on(card, on)

    def _mark_cleaning_saved(self):
        """The file was saved as it is cleaned now: taking that off again
        loses nothing."""
        self._saved_cleaning = self._cleaning()

    def _apply_edit(self, edit, undo=False):
        self._mask_version += 1  # (the whole-file median is computed again)
        kind, value = edit
        if kind == "cleaning":  # (before, after)
            self._set_cleaning(value[0] if undo else value[1])
            return
        if kind == "set":  # (before, after): each (masks, channels[, keeps])
            state = value[0] if undo else value[1]
            self._masks = list(state[0])
            self._global_masked_freq_indices = set(state[1])
            if len(state) > 2:
                self._keeps = list(state[2])
            return
        if kind == "keep":
            if undo:
                self._keeps.remove(value)
            else:
                self._keeps.append(value)
            return
        if kind == "add":
            if undo:
                self._masks.remove(value)
            else:
                self._masks.append(value)
        elif kind == "extend":
            if undo:
                self._global_masked_freq_indices.difference_update(value)
            else:
                self._global_masked_freq_indices.update(value)
        elif kind == "clear":
            if undo:
                self._masks = list(value[0])
                self._global_masked_freq_indices = set(value[1])
                if len(value) > 2:
                    self._keeps = list(value[2])
            else:
                self._masks = []
                self._global_masked_freq_indices = set()
                self._keeps = []

    def _do(self, edit):
        """Make an edit (undoable) and show the page with it."""
        self._apply_edit(edit)
        self._update_mask_summary()
        self._autosave_masks()
        self.undo_stack.append(edit)
        self.redo_stack.clear()
        self._update_undo_actions()
        self._redisplay()

    def _update_undo_actions(self):
        """Undo and Redo, greyed out when there is nothing to undo or redo."""
        set_usable(self.undoAct, "" if self.undo_stack else "There is no change to take back")
        set_usable(self.redoAct, "" if self.redo_stack else "There is no change taken back to make again")

    def undo(self):
        self._step_edits(self.undo_stack, self.redo_stack)

    def redo(self):
        self._step_edits(self.redo_stack, self.undo_stack)

    def _step_edits(self, taken, other):
        """The last edit of ``taken`` (the stack of Undo or of Redo) taken
        back or made again, for the ``other`` to do the reverse."""
        if not taken:
            return
        undo = taken is self.undo_stack
        edit = taken.pop()
        self._select_region(None)
        self._apply_edit(edit, undo=undo)
        self._update_mask_summary()
        self._autosave_masks()
        other.append(edit)
        self._update_undo_actions()
        self._redisplay()
        now = listed(self._mask_words()) or "no masks"
        self.statusBar().showMessage(f"{'Undone' if undo else 'Redone'}: {now} now", 5000)

    def onBandpassNorm(self, checked):
        """The Background switch: each channel's median taken out, on this
        page and every other, or left in."""
        self._redisplay_bandpass(checked, self._bandpass_scope)
        self._set_on(self.bgCard, checked)
        self._say_background()

    def _say_background(self):
        done = "divided out" if self._bandpass_method == "divide" else "subtracted"
        text = f"Background {done}" if self._is_bandpass_enabled else "Background left in"
        self.statusBar().showMessage(self._undivided_text() or text, 6000)

    def canvas_auto_downsample(self, enabled):
        self.canvas.set_auto_downsample(enabled)

    def onBandpassScopeChanged(self, index):
        scope = self.bandpassScopeCombo.itemData(index)
        if self._is_bandpass_enabled and self._shown_raw is not None:
            self._redisplay_bandpass(True, scope)
        else:
            self._bandpass_scope = scope
            self._describe_background()

    def onBandpassMethodChanged(self, index):
        method = self.bandpassMethodCombo.itemData(index)
        if self._is_bandpass_enabled and self._shown_raw is not None:
            self._redisplay_bandpass(True, self._bandpass_scope, method)
            self._say_background()
        else:
            self._bandpass_method = method
            self._describe_background()
            self._update_status_summary()

    def _apply_binning(self):
        """Show the page again averaged as the spin boxes say."""
        binning = (self.timeBinSpin.value(), self.freqBinSpin.value())
        if binning == self._bin:
            return
        self._bin = binning
        self._redisplay()
        self.statusBar().showMessage(
            "Averaging off" if binning == (1, 1)
            else f"Averaged: every {binning[0]} time samples × {binning[1]} channels", 5000
        )

    def _apply_set(self):
        """Averaging or a sensitivity just set, applied now and not in a
        moment: what is saved or compared has it, all of it."""
        for timer, apply in ((self._bin_timer, self._apply_binning), (self._rfi_timer, self._rfi_settings_changed)):
            if timer.isActive():
                timer.stop()
                apply()

    def _redisplay_bandpass(self, enabled, scope, method=None):
        """Show the page with bandpass normalisation ``enabled`` (the median
        over ``scope``, divided or subtracted by ``method``)."""
        self._is_bandpass_enabled = enabled
        self._bandpass_scope = scope
        if method is not None:
            self._bandpass_method = method
        self._describe_background()
        self._update_status_summary()
        # The page caches hold the data as read: redrawing is enough (a page
        # still loading is normalised when shown)
        self._redisplay()

    def _previewing(self):
        """Whether the page shown is still its quick preview (every few
        samples) while the full page loads."""
        return self._shown_raw is not None and bool(self._shown_raw[3])

    # ----------------------- Scale / Colormap Controls --------------------------
    @pyqtSlot(str)
    def onScaleModeChanged(self, mode):
        """The scale chosen by hand, which the files opened next keep."""
        self._scale_chosen = True
        self._scaleButtons[mode].setChecked(True)
        self.canvas.set_scale_mode(mode)
        self._show_row(self.gammaLabel, self.gammaRow, mode == "Gamma")

    def _suit_scale(self):
        """The file just opened is drawn in the Log scale if the Linear one
        would leave it black."""
        self._scale_open = False
        mode = self.canvas.suited_scale()
        self._scaleButtons[mode].setChecked(True)
        self.canvas._scale_mode = mode

    @pyqtSlot(int)
    def onGammaChanged(self, sliderValue):
        """Update gamma value - continuous label, deferred plot update on drag."""
        self._pending_gamma = sliderValue / 100.0

        # Immediate UI feedback for the label
        self.gammaValue.setText(f"{self._pending_gamma:.2f}")

        # Only update the plot immediately if NOT dragging (e.g. keyboard or track click)
        # If dragging, we wait for sliderReleased
        if not self.gammaSlider.isSliderDown():
            # Still use a tiny debounce for keyboard "repeat" events
            self._gamma_timer.start(30)

    def _apply_gamma_change(self):
        """Actually apply the gamma change to the canvas."""
        self.canvas.set_gamma(self._pending_gamma)

    @pyqtSlot(str)
    def onCmapChanged(self, cmap_name):
        self.canvas.set_cmap(cmap_name)

    def _choose_limits(self, key):
        """Auto (0-100%), the percentile range (a second click offers the
        others) or Custom (Manual: the min and max boxes)."""
        again = key == "pct" and self._limits_choice == "pct"
        self._limits_choice = key
        if again:
            button = self._limitsButtons["pct"]
            self._percentMenu.popup(button.mapToGlobal(button.rect().bottomLeft()))
            return
        if key == "custom":
            # From those last set for such values, else from those in use
            kept = self._limits_set.get(self._values_kind())
            self.canvas.set_manual_range(*(kept or (self.canvas._vmin, self.canvas._vmax)))
            self._limits_of = self._values_kind()
        option = {"auto": "0-100%", "pct": self._percentile, "custom": "Manual"}[key]
        self.onScaleRangeChanged(option)

    def _choose_percentile(self, option):
        self._percentile = option
        self._limitsButtons["pct"].setText(self._dash(option))
        self._limitsButtons["pct"].setChecked(True)
        self._percentActs[option].setChecked(True)
        self._limits_choice = "pct"
        self.onScaleRangeChanged(option)

    def _values_kind(self):
        """What the values shown are: which image, and how its background is
        taken out. Limits set for one kind mean nothing for another."""
        return self._image_index, self._bandpass_method if self._is_bandpass_enabled else ""

    def _suit_limits(self):
        """Custom limits set for other values than those about to be drawn
        (the background now divided out, another image) give way to those
        last set for these, or to the percentiles."""
        kind = self._values_kind()
        if self._limits_choice != "custom" or kind == self._limits_of:
            return
        if kind in self._limits_set:
            self._limits_of = kind
            self.canvas._vmin_manual, self.canvas._vmax_manual = self._limits_set[kind]
            return
        self._limits_choice = "pct"
        self._limitsButtons["pct"].setChecked(True)
        self._show_row(self.manualLimitsLabel, self.manualLimitsWidget, False)
        self.canvas._smart_scale = self._percentile

    def _set_limits(self, vmin, vmax):
        """Draw between two values set by hand (Limits: Custom)."""
        self._limits_of = self._values_kind()
        self._limits_set[self._limits_of] = (vmin, vmax)
        self.canvas.set_manual_range(vmin, vmax)  # (draws if already Custom)
        if self._limits_choice != "custom":
            self._limits_choice = "custom"
            self._limitsButtons["custom"].setChecked(True)
            self.onScaleRangeChanged("Manual")

    @pyqtSlot(str)
    def onScaleRangeChanged(self, scale_option):
        """The limits' choice: percentiles ("0.5-99.5%") or "Manual"."""
        self._show_row(self.manualLimitsLabel, self.manualLimitsWidget, scale_option == "Manual")
        self.canvas.set_smart_scale(scale_option)

    def _on_levels_dragged(self, vmin, vmax):
        """A histogram marker dragged: the Min and Max fields follow at
        once, the spectrum shortly after."""
        self._levels_range = (vmin, vmax)
        for entry, text in zip((self.vminEntry, self.vmaxEntry), limit_texts(vmin, vmax)):
            entry.setText(text)
        if not self._levels_timer.isActive():
            self._levels_timer.start()

    def _on_levels_set(self, vmin, vmax):
        """The marker let go: the spectrum takes the range now."""
        self._levels_timer.stop()
        self._levels_range = (vmin, vmax)
        self._apply_levels()
        self._levels_range = None

    def _apply_levels(self):
        """Draw the spectrum with the range dragged to (Limits: Custom)."""
        if self._levels_range is None or self._original_data is None:
            return
        vmin, vmax = self._levels_range
        if vmax > vmin:
            self._set_limits(vmin, vmax)

    @pyqtSlot()
    def onManualRangeChanged(self):
        """The Min and Max typed; what are no limits go back to those in use."""
        if self._original_data is None:
            return
        in_use = self.canvas._vmin, self.canvas._vmax
        shown = limit_texts(*in_use)
        typed = [self.vminEntry.text().strip(), self.vmaxEntry.text().strip()]
        if typed == shown:
            return
        try:
            # (one that was left is what it stands for, not the few digits of it that are shown)
            vmin, vmax = (limit if text == as_shown else float(text) for text, as_shown, limit in zip(typed, shown, in_use))
        except ValueError:
            vmin = vmax = np.nan
        if vmin < vmax and np.isfinite([vmin, vmax]).all():
            self._set_limits(vmin, vmax)
            return
        self.vminEntry.setText(shown[0])
        self.vmaxEntry.setText(shown[1])
        self.statusBar().showMessage("Limits are two numbers, the lower one first", 5000)

    # ------------------------------- SolarViewer --------------------------------
    def sendTimeToViewer(self, t, f=float("nan")):
        """Ask SolarViewer (which launched this) for its image nearest time
        ``t`` (MJD seconds) and, of those, frequency ``f`` (MHz)."""
        message = {"show_time": utc(t).isoformat()}
        if np.isfinite(f):
            message["freq_mhz"] = f
        if not self.link.send(message):
            self._unpin_image_time()
            self._update_status_summary()  # (greys the button)
            self.statusBar().showMessage("SolarViewer is not running any more", 5000)
            return
        at = f", {f:.2f} MHz" if np.isfinite(f) else ""
        self.statusBar().showMessage(
            f"Asked SolarViewer for its image nearest {clock(t, 0)}{at}", 5000
        )

    def _on_link_message(self, message):
        """Do as SolarViewer says: open a spectrum, come to the front, mark
        its images, say why it shows none, take its theme, or close with it."""
        if self._working and ("open" in message or message.get("close")):
            # (work is waited for in an event loop: this comes after it)
            QTimer.singleShot(100, lambda: self._on_link_message(message))
            return
        if "open" in message:
            self.openFile(message["open"])
        if "images" in message:
            self._on_images(message["images"])
        if "no_image" in message:  # (of the time it was asked for)
            self.statusBar().showMessage(str(message["no_image"]), 10000)
        if message.get("raise"):
            if self.isMinimized():
                self.showNormal()
            self.raise_()
            self.activateWindow()
        theme = message.get("theme")
        if theme in ("dark", "light") and theme != self.current_theme:
            self.current_theme = theme
            self._applyStyle()
        if message.get("close"):
            self.close()

    # -------------------------------- The drift ---------------------------------
    def onDriftMeasured(self, t1, f1, t2, f2):
        """A burst's start and end clicked: its drift, and the speeds of its
        source in Newkirk's model, in the panel (and as text, to copy)."""
        if t2 < t1:  # (clicked the other way round)
            t1, f1, t2, f2 = t2, f2, t1, f1
        d = drift_rate(t1, f1, t2, f2)
        # (in kHz where MHz would read as zero: the low-frequency receivers)
        df, rate = d["df"], d["rate"]
        span = f"{df * 1000:.3g} kHz" if abs(df) < 0.1 else f"{df:.2f} MHz"
        drift = f"{rate * 1000:.3g} kHz/s" if abs(rate) < 0.01 else f"{rate:.3f} MHz/s"
        digits, places = digits_apart(self._time_axis), digits_apart(self._freq_axis)
        shown = {
            "Start": f"{clock(t1, digits)}  {frequency_text(f1, places)}",
            "End": f"{clock(t2, digits)}  {frequency_text(f2, places)}",
            "Δt": f"{d['dt']:.{digits}f} s", "Δf": span, "Drift": drift,
            "Fundamental": speed_text(d["v_f"]), "Harmonic": speed_text(d["v_h"]),
        }
        for name, text in shown.items():
            self.driftValues[name].setText(text)
        self._drift_text = "\n".join((
            f"Drift rate in {os.path.basename(self.current_filename)}",
            f"Start\t{utc(t1, 3).isoformat(timespec='milliseconds')} UTC\t{frequency_text(f1)}",
            f"End\t{utc(t2, 3).isoformat(timespec='milliseconds')} UTC\t{frequency_text(f2)}",
            f"Drift\t{drift}",
            f"Speed, fundamental (Newkirk)\t{speed_text(d['v_f'])}",
            f"Speed, harmonic (Newkirk)\t{speed_text(d['v_h'])}",
        ))
        self._update_tool_hint()
        self.statusBar().showMessage(f"Drift: {drift}", 10000)

    def _clear_drift_panel(self):
        for value in self.driftValues.values():
            value.setText("")
        self.driftPanel.hide()

    def _forget_measurements(self):
        """Another spectrum is coming: nothing measured, and no time held."""
        self.canvas.forget_drift()
        self.canvas.forget_profiles()
        self._clear_drift_panel()
        self._image_time = None
        self._unpin_image_time()

    def _copy_drift(self):
        QtWidgets.QApplication.clipboard().setText(self._drift_text)
        self.statusBar().showMessage("Measurement copied", 3000)


###############################################################################
#                                  MAIN                                       #
###############################################################################


def main():
    """The command viewds."""
    from ..ui.app import create_app
    from ..ui.qt_exit import close_on_interrupt
    from ..utils.command_line import command

    parser = command("Dynamic spectrum viewer: flag, clean, measure and save dynamic spectra")
    parser.add_argument("file", nargs="?", help="A dynamic spectrum to open")
    args = parser.parse_args()

    app = create_app(args.theme)
    w = MainWindow(theme=theme_manager.current_theme)
    w.show()
    close_on_interrupt(w)
    if args.file:
        QTimer.singleShot(0, lambda: w.openFile(args.file))
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
