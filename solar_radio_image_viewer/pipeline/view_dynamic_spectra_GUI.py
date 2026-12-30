"""
The dynamic spectrum viewer: looks at dynamic spectra (time against
frequency) in FITS files, on this computer or on an SSH server, cleans them
of interference, measures bursts and saves the result. Specially tested with
LOFAR data.

- The spectrum (PyQtGraph) whole, in pages or between two times; the strip of
  the whole file under it.
- Cleaning, in the order it is applied: masks drawn by hand, interference
  found by itself (rfi_flagging.py), each channel's median as background.
- Measuring: light curves and spectra at a point (Profile), drift rates and
  the speeds they mean (Drift).
- Saving: the cleaned spectrum as FITS, the part in view as a figure, masks
  for other files.

This module holds the window: its parts, how the data is drawn, and what is
undone. The rest are mixins: the commands (spectra_menus), the tools
(spectra_tools), the panel (spectra_side, spectra_colours, spectra_measured),
opening, moving through the file, masks and saving (spectra_files,
spectra_navigation, spectra_masks, spectra_saving). The plots are in
spectrum_canvas.

Authors: Soham Dey, Deepan Patra (6 February 2025)
"""

import os
import sys
from html import escape
from typing import NamedTuple

import numpy as np
from PyQt5 import QtWidgets
from PyQt5.QtCore import QEvent, QSettings, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.places import menu_path
from ..processing.example_data import example_folder, make_example
from ..remote.remote_fits import Cancelled
from ..ui.app import apply_theme
from ..ui.background import run_in_thread
from ..ui.busy import busy, is_asking, when_free
from ..ui.empty_canvas import EmptyCanvas, Start
from ..ui.file_viewer import OpenField
from ..ui.free_dialogs import free_modal_dialogs
from ..ui.geometry import bring_forward
from ..ui.icons import add_icon
from ..ui.messages import fault, toast
from ..ui.open_image import copied_paths
from ..ui.recent_files import clear_recent_spectra, recent_spectra
from ..ui.saving import not_written
from ..ui.styles import FONT_CAPTION, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, set_tone, theme_manager, themed
from ..ui.styles import palette_for as get_palette
from ..ui.widgets import icon_button, more_button, segmented
from ..ui.work_window import ViewWindow
from ..utils.saved_settings import saved
from ..utils.words import counted, listed
from .image_position import ImagePositionMixin
from .spectra_colours import SpectraColoursMixin
from .spectra_common import (
    ShortSpinBox, _channel_medians, clock, rebin, set_usable, times_text, utc, value_text,
)
from .spectra_files import SpectraFilesMixin
from .spectra_masks import SpectraMasksMixin
from .spectra_measured import SpectraMeasuredMixin
from .spectra_menus import SpectraMenusMixin
from .spectra_navigation import SpectraNavigationMixin
from .spectra_saving import SpectraSavingMixin
from .spectra_side import SpectraSideMixin
from .spectra_tools import SpectraToolsMixin
from .spectrum_canvas import OverviewStrip, PyQtGraphSpectrumCanvas, StripTimes
from .viewer_link import ViewerLink

WHAT_IT_IS = (
    "A dynamic spectrum shows how bright the Sun is at each radio frequency over time. Bursts are the bright streaks in it."
)


class _FittingBar(QFrame):
    """A bar of controls in a row that gives way while it is too narrow for
    them all: it leaves out what it can do without (``spare``), one at a time,
    then the rest stands closer (its grouped buttons too, the CanvasBar role's
    ``tight`` look): last, for a button that changes its width under the
    pointer is no button to click twice."""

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
            if button.text() and not button.icon().isNull():  # (an icon with its distance from the words: set_icon)
                button.setIconSize(QSize(16 if tight else 20, 16))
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
        for widgets in self._spare:
            shown, hidden = self._belongs(widgets), widgets[0].isHidden()
            if shown and need > self.width() - (self.SLACK if hidden else 0):
                shown = False
                need -= self._takes(widgets)
            if shown == hidden:
                for widget in widgets:
                    widget.setVisible(shown)
        self._set_tight(need > self.width() - (self.SLACK if self._tight else 0))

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
    """All that cleaning and averaging do to the spectrum, as one value: what
    Revert to the original takes off, and what a saved file was made with."""

    masks: tuple = ()
    channels: frozenset = frozenset()  # masked at all times
    keeps: tuple = ()
    rfi: tuple = None  # (sensitivity, options) of the automatic flags, if on
    background: tuple = None  # (scope, method), if on
    averaged: tuple = (1, 1)  # samples in time and in frequency


class _Ground(QWidget):
    """What the plot and the strip under it stand on: that of the main window's picture."""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(theme_manager.palette["canvas"]))
        painter.end()


class _RecentSpectra:
    """The spectra opened lately, as an OpenField asks for them; there are some if
    there is another than the one that is ``open_now()``."""

    paths = staticmethod(recent_spectra)
    clear = staticmethod(clear_recent_spectra)

    def __init__(self, open_now):
        self._open_now = open_now

    def __bool__(self):
        return any(path != self._open_now() for path in recent_spectra())


class MainWindow(
    ImagePositionMixin,
    SpectraMenusMixin,
    SpectraToolsMixin,
    SpectraSideMixin,
    SpectraColoursMixin,
    SpectraMeasuredMixin,
    SpectraFilesMixin,
    SpectraMasksMixin,
    SpectraNavigationMixin,
    SpectraSavingMixin,
    ViewWindow,
):
    TITLE = "Dynamic spectrum viewer"
    least = QSize(880, 540)

    def __init__(self, theme="dark"):
        super().__init__(self.TITLE, "spectrum")
        free_modal_dialogs(self)  # (its settings, browsers... move on their own)
        # (given by what started this program)
        self.current_theme = theme if theme in ("dark", "light") else "dark"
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
        self._full_lowres_data = None  # Downsampled full spectrum in RAM
        # (every k-th sample at first; then the mean of every block of k,
        # with its maximum for the strip: _start_overview_stats)
        self._strip_peaks = None  # (time, frequency): those maxima, once they are known
        self._strip_kept = None  # (key, the data it is of, what the strip shows of that)
        self._strip_places = None  # (the file's times, where they are across the strip)
        self._overview_job = None
        self._lowres_skip = 1  # Skip factor for lowres data

        # Masks, for the whole file: [(t0, t1, f0, f1)] ranges of the file's
        # samples and channels (stop excluded), applied to each page shown
        self._masks = []
        self._mask_version = 0
        self._global_masked_freq_indices = set()  # channels masked at all times

        # Metadata storage (list of (name, header) for all HDUs)
        self._all_headers = []
        self._metadata_dialog = None  # Track the non-modal metadata window

        # Undo/Redo stacks (for the whole file): mask edits ("add", mask),
        # ("extend", channels added), ("clear", (masks, channels, keeps)),
        # and ("cleaning", (before, after)) of all of Clean
        self.undo_stack = []
        self.redo_stack = []
        self._undo_offered = None  # (the notice with Undo, what it said)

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
        self._rfi_front = False  # a burst's front may be among them
        self._fill_cache = None  # (key, the page as read, it with its flags filled)
        self._fill_job = None
        self._keeps = []  # regions the automatic flags leave alone (as masks)
        self._rfi_cache = {}  # (id of a page as read, factors) -> (page, *what rfi_flagging.search found)
        self.rfiSettingsCard = None  # (once it was open)
        self._rfi_job = None
        self._bin = (1, 1)  # samples averaged (time, frequency) for display
        self._shown_raw = None  # (data, time axis, freq axis) before averaging
        self._scale_chosen = False  # by hand: a file opened keeps it then
        self._scale_open = False  # to be chosen for the file being shown
        self._createActions()
        self._createMenuBar()
        self._createMainWidgets()
        self._createStatusBar()

        self._applyStyle()
        themed(self, self._restyle)
        self.setAcceptDrops(True)
        self._updateNavigationStats()  # (the state that it begins in)
        self.link.lost.connect(self._link_lost)
        self.link.listen(self._on_link_message)

    # ------------------------------------------------------ files dropped on it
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
        self._open_first(paths, "dropped")

    def _open_copied(self):
        """Open the file whose path is on the clipboard, copied in a terminal or a
        file manager."""
        paths = copied_paths()
        if paths:
            self._open_first([os.path.abspath(path) for path in paths], "copied")
        else:
            toast(self, "There is no path on the clipboard", "Copy that of a spectrum first, in a terminal or a file manager.",
                  tone="warning")

    def _open_first(self, paths, how):
        """Open the first of the files that were dropped or copied, of those that are there."""
        first = next(filter(os.path.exists, paths), paths[0])
        self.openFile(first)
        if len(paths) > 1 and self.current_filename == first:
            said = self.statusBar().currentMessage() or f"{os.path.basename(first)} is open"
            which = "the first" if first == paths[0] else "the first that is there"
            self.statusBar().showMessage(f"{said} · {which} of the {len(paths)} files {how}", 8000)

    # ----------------------------------------------------------- the window
    # Under the menu bar the header; under that the tools, the column with the
    # plot, the strip of the whole file and the time bar, and the panel. While no
    # spectrum is open there is the page to start from instead of all that.
    PANEL_WIDTH = 336  # at first; dragged wider or narrower, remembered
    PANEL_LIMITS = (334, 560)  # (narrower, its buttons would not fit beside the scroll bar)

    def _createMainWidgets(self):
        self.current_filename = ""
        self._palette = get_palette(self.current_theme)
        self._image_time = None  # (t, f) pointed at last, or clicked
        self._image_time_pinned = False  # by a click on the spectrum

        self.emptyCanvas = EmptyCanvas(
            self._starts, "Or drop a file anywhere", title=self.TITLE, sentence=WHAT_IT_IS, recent=recent_spectra,
            helps=self._helps,
        )
        self.emptyCanvas.pathRequested.connect(self.openFile)
        self.emptyCanvas.allRecentRequested.connect(lambda: self.emptyCanvas.open_menu(self.recentMenu))
        self.emptyCanvas.pasteRequested.connect(self._open_copied)
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.viewStack = QStackedWidget()
        self.viewStack.addWidget(self.emptyCanvas)
        self.viewStack.addWidget(page)
        self.set_view(self.viewStack)
        for banner in (self.banner, self.faults):
            banner.setProperty("over", "edges")
        self._furnish_head()
        # Each part is made in its place, in the order in which Tab goes through
        # them: what comes into another widget Qt goes through again, with all that
        # is in it
        row.addWidget(self._tool_rail(page))
        self.mainSplitter = QSplitter(Qt.Horizontal)
        self.mainSplitter.setChildrenCollapsible(False)
        row.addWidget(self.mainSplitter, 1)
        column = QWidget(self.mainSplitter)

        # The plot, as wide as that the strip of the whole file, and the time bar
        self.canvas = PyQtGraphSpectrumCanvas(self)
        self.canvas.set_frequency_scale(self._frequency_axis_setting())
        ground = _Ground()
        plot = QVBoxLayout(ground)
        plot.setContentsMargins(SPACE_S, SPACE_S, SPACE_M, SPACE_M)
        plot.setSpacing(SPACE_S)
        plot.addWidget(self.canvas, 1)
        self.minimap = OverviewStrip(self)
        self.minimap.setFixedHeight(56)
        self.minimap.seekRequested.connect(self.onMinimapSeek)
        self.minimap.resizeRequested.connect(self.onMinimapResize)
        strip = QHBoxLayout()
        strip.addWidget(self.minimap)
        plot.addLayout(strip)
        self.canvas.plotPlaced.connect(lambda left, right: strip.setContentsMargins(left, 0, right, 0))
        parts = QVBoxLayout(column)
        parts.setContentsMargins(0, 0, 0, 0)
        parts.setSpacing(0)
        parts.addWidget(ground, 1)
        parts.addWidget(self._time_bar())

        panel = self._side_panel()
        panel.setMinimumWidth(self.PANEL_LIMITS[0])
        panel.setMaximumWidth(self.PANEL_LIMITS[1])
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
        self._make_card()

        self.canvas.limitsFound.connect(self._show_limits)
        self.canvas.hoverChanged.connect(self.updateHoverInfo)
        self.canvas.cursorSample.connect(self._on_cursor_sample)
        self.canvas.samplePicked.connect(self._pin_image_time)
        self.canvas.pickTakenBack.connect(self._take_pin_back)
        self.canvas.view.changed.connect(self._offer_views)
        self.canvas.view.changed.connect(self._say_what_is_in_view)
        self.canvas.view.menuRequested.connect(self._show_plot_menu)
        self.canvas.driftMeasured.connect(self.onDriftMeasured)
        self.canvas.profileTaken.connect(self.onProfileTaken)
        self.canvas.regionClicked.connect(self._select_region_at)
        self.canvas.why_blank = self._why_blank
        self.canvas.timesInView.connect(self._on_view_moved)
        self._build_image_marks()
        self._show_steps()

    def _starts(self):
        """The ways to a spectrum, on the page that is there without one: where
        they are on that of the main window."""
        return [
            Start("folder-open", "Open…", "A dynamic spectrum on this computer", lambda: self.openFile(), "Ctrl+O"),
            Start("server", self.openRemoteAct.text(), "Only the part shown is fetched", self.openRemote, "Ctrl+Shift+O"),
            Start("cloud-download", "Download dynamic spectra…", "From RSTN, e-CALLISTO, Wind and others",
                  self.downloadSpectra),
            Start("images", "Try an example", "A type III burst, made up", self.openExample),
        ]

    def _helps(self):
        """The words under the recent files."""
        return [
            Start("", act.text(), act.toolTip(), slot)
            for act, slot in ((self.createAct, self.createSpectra), (self.keysAct, self.showKeys))
        ]

    def openExample(self):
        """The spectrum of a made-up burst; it is made the first time."""
        try:
            example = run_in_thread(self, "Making the example…", make_example)
        except Cancelled:
            return
        except OSError as e:
            fault(self, f"The example is made the first time. {not_written(e.filename or example_folder(), e)}")
            return
        self.openFile(str(example.spectrum))

    def _furnish_head(self):
        """What is open, and the next steps."""
        self.openField = OpenField("a dynamic spectrum", _RecentSpectra(lambda: self.current_filename))
        self.openField.opened.connect(self.openFile)
        self.openField.asked.connect(lambda: self.openFile())
        self.openField.left.connect(lambda: self.canvas.graphics_widget.setFocus())
        self.head.add_lead(self.openField)
        self.head.layout().setStretchFactor(self.openField, 100)
        self.saveBtn = self.add_step("Save cleaned FITS…", self.saveCleanedData, icon="spectrum")
        self.saveBtn.setToolTip("The spectrum as it is cleaned here, in a new file (Ctrl+S)")
        self.exportBtn = self.add_step("Save figure…", self.exportFigure, icon="save")
        self.exportBtn.setToolTip("The part in view, for a paper, a slide or the web (Ctrl+E)")
        self.moreBtn = self.add_step(more_button("compare with the original, masks files, spectrum information", self._more_menu()))
        self.head.hide()

    def _time_bar(self):
        """Whole file | Pages | Time range, the page length and the pager (or the
        two times of the range), the span shown, and Go to time at the right."""
        bar = _FittingBar()
        bar.setObjectName("CanvasBar")
        bar.setFixedHeight(44)
        layout = bar.layout()
        layout.setContentsMargins(SPACE_M, 0, SPACE_M, 0)
        # (the time bar is always there: navGroup is it, for the mixins)
        self.navGroup = bar

        # The part shown, as a switch; navModeCombo (hidden) holds it for the code
        self.navModeCombo = QComboBox(bar)
        self.navModeCombo.addItems(["Full Spectrum", "Windowed", "Time Range"])
        self.navModeCombo.currentTextChanged.connect(self.onNavModeChanged)
        self.navModeCombo.hide()
        self._modeButtons = {}
        group = QButtonGroup(bar)
        for text, value, tip in (
            ("Whole file", "Full Spectrum", "All of it at once"),
            ("Pages", "Windowed", "One part after the other, all of one length. The keys [ and ] turn them"),
            ("Time range", "Time Range", "What is between two times (Ctrl+T)"),
        ):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, v=value: self.navModeCombo.setCurrentText(v))
            group.addButton(button)
            self._modeButtons[value] = button
        self._modeButtons["Full Spectrum"].clicked.connect(self._show_whole_file)

        # Left: the mode and its setting (the page length, or the range's
        # times); middle: where in the file (the pager, the span shown);
        # right: Go to
        left = QHBoxLayout()
        left.setSpacing(SPACE_L)
        left.addWidget(segmented(list(self._modeButtons.values())))
        self.pagesWidget = QWidget()
        pagesLayout = QHBoxLayout(self.pagesWidget)
        pagesLayout.setContentsMargins(0, 0, 0, 0)
        pagesLayout.setSpacing(SPACE_S)
        self.navDurationSpin = ShortSpinBox()
        self.navDurationSpin.setRange(1.0, 1440.0)
        self.navDurationSpin.setDecimals(1)
        self.navDurationSpin.setValue(15.0)
        self.navDurationSpin.setSuffix(" min")
        self.navDurationSpin.setButtonSymbols(ShortSpinBox.NoButtons)
        self.navDurationSpin.setFixedWidth(80)
        self.navDurationSpin.setToolTip("How much time a page holds")
        self.navDurationSpin.valueChanged.connect(self.onNavDurationChanged)
        pagesLayout.addWidget(self.navDurationSpin)
        perPage = QLabel("per page")
        perPage.setObjectName("Caption")
        pagesLayout.addWidget(perPage)
        left.addWidget(self.pagesWidget)

        # The two times of a range
        self.rangeWidget = QWidget()
        self.rangeWidget.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        rangeLayout = QHBoxLayout(self.rangeWidget)
        rangeLayout.setContentsMargins(0, 0, 0, 0)
        rangeLayout.setSpacing(SPACE_S)
        self.rangeFromEdit, self.rangeToEdit = self._time_field(), self._time_field()
        for edit, end in ((self.rangeFromEdit, "Start"), (self.rangeToEdit, "End")):
            edit.setPlaceholderText("HH:MM:SS")
            edit.setToolTip(f"{end} of the range in UTC, as 07:45:30 or 2024-02-28 07:45:30")
            edit.returnPressed.connect(self.onShowRange)
        dash = QLabel("–")
        dash.setObjectName("Caption")
        dash.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        self.rangeShowBtn = QPushButton("Show")
        self.rangeShowBtn.setToolTip("Show what is between these times")
        self.rangeShowBtn.clicked.connect(self.onShowRange)
        for widget in (self.rangeFromEdit, dash, self.rangeToEdit, self.rangeShowBtn):
            rangeLayout.addWidget(widget)
        self.rangeWidget.setVisible(False)
        left.addWidget(self.rangeWidget)
        layout.addLayout(left)
        layout.addStretch(1)

        middle = QHBoxLayout()
        middle.setSpacing(SPACE_L)
        self.pagerWidget = QWidget()
        self.pagerWidget.setLayout(self._pager())
        middle.addWidget(self.pagerWidget)
        self.pageSpanLabel = QLabel()
        self.pageSpanLabel.setObjectName("SecondaryText")
        middle.addWidget(self.pageSpanLabel)
        layout.addLayout(middle)
        layout.addStretch(1)

        self.gotoEdit = self._time_field()
        self.gotoEdit.setPlaceholderText("Go to time…")
        self.gotoEdit.setToolTip(
            "Type a time in UTC and press Enter: it comes to the middle of the view (Ctrl+G)\n"
            "As 07:45, 07:45:30 or 2024-02-28 07:45:30"
        )
        self.gotoEdit.setMinimumWidth(120)
        self.gotoEdit.setMaximumWidth(180)
        add_icon(self.gotoEdit, "clock", "Go to time")
        self.gotoEdit.returnPressed.connect(self.onGoToTime)
        layout.addWidget(self.gotoEdit)
        # (a click in the strip goes to the first page too; the times shown are along
        # the axis; Enter does what Show does)
        bar.add_spare((self.firstBtn, self.lastBtn), perPage, self.pageSpanLabel, self.rangeShowBtn)
        return bar

    @staticmethod
    def _time_field():
        """A field for a time; one outlined as wrong is as the others are once it
        has another."""
        field = QLineEdit()
        field.textChanged.connect(lambda: set_tone(field, None))
        return field

    def _pager(self):
        """First, previous, page / pages, next, last (Pages mode)."""
        self.firstBtn = icon_button("chevron-first", "First page", self.onFirstPage)
        self.prevBtn = icon_button("chevron-left", "Previous page ([)", self.onPrevPage)
        self.nextBtn = icon_button("chevron-right", "Next page (])", self.onNextPage)
        self.lastBtn = icon_button("chevron-last", "Last page", self.onLastPage)
        self.pageLabel = QLabel()
        self.pageLabel.setAlignment(Qt.AlignCenter)
        self.pageLabel.setTextFormat(Qt.RichText)
        self._set_page_label(1, 1)
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_XS)
        layout.addWidget(self.firstBtn)
        layout.addWidget(self.prevBtn)
        layout.addWidget(self.pageLabel)
        layout.addWidget(self.nextBtn)
        layout.addWidget(self.lastBtn)
        return layout

    def _set_page_label(self, page, pages):
        """"28 / 50": the page in the text colour, the count muted."""
        muted = self._palette["text_3"]
        self.pageLabel.setText(f'&nbsp;{page} <span style="color:{muted}">/ {pages}</span>&nbsp;')

    # --------------------------------------------------- what is said of it
    def _createStatusBar(self):
        """The part shown at the left; at the right end what is taken out of it."""
        self.add_status_line()
        self.cleanStatus = QLabel()
        self.cleanStatus.setObjectName("Caption")
        self.status_line.add(self.cleanStatus)
        self._update_status_summary()

    def _part(self):
        """What is shown at a time, in a word: "page", "range" or "file"."""
        return {"Windowed": "page", "Range": "range"}.get(self._nav_mode, "file")

    def _subject(self):
        """What the file is of: "2023-03-11, 13:00 to 13:15 UTC, 20 to 80 MHz"."""
        times, freqs = self._full_time_axis, self._full_freq_axis
        said = [times_text(times[0], times[-1])]
        if freqs is None:
            said.append(counted(self._channel_count(), "channel"))
        else:
            said.append(self._frequencies(float(np.min(freqs)), float(np.max(freqs)), len(freqs)))
        if self._image_name():
            said.append(self._image_name())
        return ", ".join(said)

    @staticmethod
    def _frequencies(low, high, channels):
        """The frequencies (MHz) that so many channels reach over: "20 to 80 MHz", or of
        a receiver in space "20 kHz to 13.8 MHz"; of one channel its own, "52.53 MHz"."""
        if 0 < low < 1 <= high and channels > 1:
            return f"{1000 * low:.4g} kHz to {high:.4g} MHz"
        factor, unit = (1000.0, "kHz") if high < 1 else (1.0, "MHz")
        low, high = low * factor, high * factor
        wide = (high - low) / max(1, channels - 1)
        places = 0 if wide >= 0.5 else 1 if wide >= 0.05 else 2
        while channels > 1 and places < 4 and round(low, places) == round(high, places):
            places += 1
        low, high = round(low, places), round(high, places)
        if low == int(low) and high == int(high):
            places = 0
        return f"{low:,.{places}f} to {high:,.{places}f} {unit}" if channels > 1 else f"{low:,.{places}f} {unit}"

    def _shown_part(self):
        """How much of the file is on the plot, and in what steps."""
        start, stop = self._page_bounds(self._current_page)
        part = {
            "Windowed": f"Page {self._current_page + 1:,} of {self._total_pages:,}", "Range": "Time range",
        }.get(self._nav_mode, "Whole file")
        times, channels = self._bin
        dt = self._sample_dt() * times
        step = f"{dt:.3g} s" if dt < 60 else f"{dt / 60:.3g} min"
        samples, channels = max(1, (stop - start) // times), max(1, self._channel_count() // channels)
        samples_said, channels_said, where = counted(samples, "sample"), counted(channels, "channel"), ""
        seen = self.canvas.in_view()
        if seen is not None:  # (zoomed: the axes say other times and frequencies than the file has)
            part = "Part of the file" if self._nav_mode == "Full" else part
            first, end = self._times_in_view()
            samples_said = f"{min(samples, max(1, (end - first) // times)):,} of {samples_said}"
            if len(seen[1]) < channels:
                channels_said, where = f"{len(seen[1]):,} of {channels_said}", self._frequencies_in_view(seen[1])
        said = f"{part}, {samples_said} of {step}, {channels_said}{where}"
        if self._previewing():
            said += " · preview" if self._pending_page >= 0 else " · preview only"
        return said

    def _times_in_view(self):
        """(first, end) of the file's samples on the plot: all of the part shown, or as
        many as it was zoomed to."""
        seen = self.canvas.in_view()
        if seen is None:
            start, stop = self._page_bounds(self._current_page)
            return start, max(start + 1, stop)
        samples, last = self.canvas._layouts[0], len(self._full_time_axis) - 1
        first, end = np.searchsorted(self._full_time_axis, (samples.lo[seen[0][0]], samples.hi[seen[0][-1]]))
        first = min(int(first), last)  # (the plot may still have the file before)
        return first, max(first + 1, int(end))

    def _frequencies_in_view(self, channels):
        """" (42 to 66 MHz)", those of the ``channels`` shown; "" where the file gives none."""
        if self.canvas._freq_axis is None:
            return ""
        freqs = np.asarray(self.canvas._freq_axis)[channels]
        return f" ({self._frequencies(float(np.min(freqs)), float(np.max(freqs)), len(freqs))})"

    def _say_what_is_in_view(self):
        """The time bar and the line at the foot, of what is on the plot: "Whole file" is
        lit while that is all of it."""
        there = self.hdul is not None and self._full_time_axis is not None and len(self._full_time_axis) > 0
        zoomed = there and self.canvas.in_view() is not None
        if there:
            first, end = self._times_in_view()
            self.pageSpanLabel.setText(self._span_text(first, end - 1))
        else:
            self.pageSpanLabel.setText("")
        self.navGroup.set_wanted(self.pageSpanLabel, zoomed or self._nav_mode != "Range")  # (its fields say it, of the whole range)
        self.status_line.pointed.show_line(self._shown_part() if there else "")
        self._light_mode()

    def _cleaning_words(self):
        """What is taken out of the spectrum shown, in words; "" for nothing."""
        said = []
        if self._rfi_enabled:
            said.append("looking for interference…" if self._rfi_share is None and not self._rfi_refused
                        else f"{self._rfi_share or 0:.1%} flagged as interference")
        if self._is_bandpass_enabled:
            said.append("background divided out" if self._bandpass_method == "divide" else "background subtracted")
        return " · ".join([*said, *self._mask_words()])

    def _update_status_summary(self):
        """What the window says of the file, of the part shown and of its cleaning,
        and what can be used (after any change of them, or of the tool)."""
        if not hasattr(self, "cleanStatus"):
            return
        there = self.hdul is not None
        self.head.setVisible(there)
        self.viewStack.setCurrentIndex(1 if there else 0)
        if self.status_line.property("bare") != (not there):  # (the line over it parts nothing on the first page)
            self.status_line.setProperty("bare", not there)
            self.status_line.style().unpolish(self.status_line)
            self.status_line.style().polish(self.status_line)
        times = self._full_time_axis
        if times is not None and len(times):
            self.set_subject(self._subject())
        self._say_what_is_in_view()
        self.pagerWidget.setVisible(self._nav_mode == "Windowed")
        if not there:
            self.emptyCanvas.refresh()
        self.cleanStatus.setText(self._cleaning_words() if there else "")
        self.cleanStatus.setVisible(bool(self.cleanStatus.text()))
        self.rangeSection.set_aside(self._unit_shown() if there else "")
        for label in (self.cursorReadout.what, self.profilePanel.names["Value"]):
            label.setText(self._value_word() if there else "Value")
        self._describe_background()
        self._note_rfi()
        self._sum_up_steps()
        self._sum_up_averaging()
        self._refresh_card()
        self._update_usable()

    def _update_usable(self):
        """What there is nothing for is greyed, and its tooltip says why."""
        none = "" if self.hdul is not None else "Open a spectrum first"
        for act in (
            self.saveAct, self.saveRemoteAct, self.exportAct, self.copyPictureAct, self.loadMasksAct, self.viewMetaAct, self.zoomInAct,
            self.zoomOutAct, self.resetViewAct, self.gotoAct, self.rangeAct, self.cleanAct, self.interferenceAct,
            self.backgroundAct, self.activityThenAct, self.helioviewerThenAct, *self.toolActs.values(),
        ):
            set_usable(act, none)
        alone = none or ("" if self.link.connected else (
            f"It is shown in SolarViewer: open this window from there ({menu_path('spectrum viewer')})"))
        for control in (self.imageAtTimeBtn, self.imageThenAct):
            set_usable(control, alone)
        freqs = self._full_freq_axis
        set_usable(self.toolActs["drift"], none or (
            "This spectrum gives no frequencies to measure a drift in" if freqs is None
            else "This spectrum has one channel: a drift goes over several" if len(freqs) == 1 else ""
        ))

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
        drawn = none or ("" if self._mask_words() else "There are no masks or Keep boxes")
        for control in (self.saveMasksAct, self.clearMasksAct, self.clearMaskBtn):
            set_usable(control, drawn)
        self._update_extend_button()
        for control in (self.extendMaskBtn, self.extendAllAct):
            set_usable(control, none or ("" if self._masks else "Draw a mask first"))
        cleaning = Cleaning() if none else self._cleaning()
        set_usable(self.revertAct, none or ("" if cleaning != Cleaning() else "The spectrum is as the file has it"))
        cleaned = cleaning._replace(averaged=(1, 1), keeps=()) != Cleaning()
        set_usable(self.compareAct, none or ("" if cleaned else "Nothing is cleaned yet"))
        self.saveBtn.setVisible(cleaning._replace(keeps=()) != Cleaning())
        set_usable(
            self.bandpassScopeCombo,
            none or ("" if self._nav_mode != "Full" else "The whole file is shown: its median is the only one"),
        )
        for act, on in (
            (self.cleanAct, self.cleanSwitch.isChecked()), (self.interferenceAct, self._rfi_enabled),
            (self.backgroundAct, self._is_bandpass_enabled),
        ):
            act.blockSignals(True)
            act.setChecked(on)
            act.blockSignals(False)
        self._update_undo_actions()
        set_usable(
            self.deleteRegionAct,
            none or ("" if self._selected_region else "With the tool Mask or Keep, click a box first"),
        )
        self._offer_views()
        for act in (self.copyMeasuredAct, self.saveMeasuredAct):
            set_usable(act, none or ("" if self._measured else "Nothing is measured yet"))

    def _offer_views(self):
        """The commands that go to the view before and to the one after, while there is one.
        (Backspace is the key of the first, but while a box is selected it removes that.)"""
        self.viewBeforeAct.setShortcut("" if self._selected_region else "Backspace")
        there, view = self.hdul is not None, self.canvas.view
        set_usable(self.viewBeforeAct, "" if there and view.has_before() else "There is no view before this one")
        set_usable(self.viewAfterAct, "" if there and view.has_after() else "There is no view after this one")

    # --------------------------------------------------------- the pointer
    def updateHoverInfo(self, time_str, freq_str, val):
        """What is under the pointer, or why there is nothing."""
        if not time_str and not freq_str:
            self.cursorReadout.show_cursor("", "", "")
            return
        if val is None or np.isnan(val):
            value, more = "", self._why_blank(*self.canvas.hovered) if self.canvas.hovered else "no data"
        else:
            value, more = f"{value_text(val)} ", self._unit_shown()
        value += f'<span style="color:{self._palette["text_3"]}; font-size:{FONT_CAPTION}pt">{escape(more)}</span>'
        when = time_str if self.canvas._time_axis is None else f"{time_str} UTC"
        self.cursorReadout.show_cursor(when, freq_str, value)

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
            return "flagged as interference"
        return "no background to divide by" if self._undivided else "no data"

    # ------------------------------------------------------------ its look
    def _applyStyle(self):
        """Apply the global application theme."""
        theme_manager.set_theme(self.current_theme)
        apply_theme()
        self._restyle(get_palette(self.current_theme))

    def _restyle(self, palette):
        """The window's own colours."""
        self.current_theme = theme_manager.current_theme
        self._palette = palette
        self._set_page_label(self._current_page + 1, self._total_pages)
        self.canvas._apply_canvas_theme_colors()
        self.minimap.update()

    def activity_area(self):
        """Where it is said what is going on (ui.activity): over the spectrum."""
        canvas = getattr(self, "canvas", None)
        return canvas if canvas is not None and self.hdul is not None else super().activity_area()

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

    # ------------------------------------------------- the strip of the file
    def _strip_times(self):
        """Where the samples of the file are across the strip."""
        if self._strip_places is None or self._strip_places[0] is not self._full_time_axis:
            self._strip_places = self._full_time_axis, StripTimes(self._full_time_axis)
        return self._strip_places[1]

    def _draw_strip(self):
        """The strip of the whole file, drawn as the spectrum over it is; or, if
        that was chosen (View), in colours of its own."""
        own = self._strip_percentiles()
        if own is not None:
            self.minimap.set_percentiles(*own)
        data = self._strip_data() if own is None else None
        if data is None:
            self.minimap.show_as()
        else:
            self.minimap.show_as(self.canvas.picture_of(data), self.canvas.ground())

    def _strip_data(self):
        """The whole file as it is cleaned, in the columns of the strip: what is
        shown if that is the whole file, else the overview of it (in which there is
        no telling interference from bursts); None before there is one."""
        if self.canvas._data is None:
            return None
        if self._nav_mode == "Full" and not self._previewing():
            source = self._original_data
            key = (id(source), "shown")
        else:
            source = self._full_lowres_data if self._strip_peaks is None else self._strip_peaks
            key = (id(source), self._mask_version, self._is_bandpass_enabled, self._bandpass_method, self._bin[1])
        if source is None:
            return None
        kept = self._strip_kept
        if kept is not None and kept[0] == key and kept[1] is source:
            return kept[2]
        data, step = source, self._bin[0]
        if key[1] != "shown":
            step = self._lowres_skip
            times = self._full_time_axis[:: self._lowres_skip][: len(data)]
            data = rebin(self._apply_masks(data, times), self._bin[1], 1)
            if self._is_bandpass_enabled:
                data = self._over_background(data, _channel_medians(data))[0]
        data = self._strip_times().columns(data, step)
        self._strip_kept = (key, source, data)
        return data

    # ------------------------------------------------------ the data as drawn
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
        return self._over_background(data, self._bandpass_profile(data))

    def _over_background(self, data, profile):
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
        self._suit_range()
        self._show_rfi_extras(time_axis, freq_axis)

        self.canvas.values_name = self._colorbar_name()
        self.canvas.set_data(self._original_data, self._time_axis, self._freq_axis)
        if self._scale_open:
            self._suit_scale()
        self.canvas.draw_spectrum()
        self._show_colours()
        if not fast:
            self.canvas.renew_profiles()
            self._renew_point()
        self._let_go_elsewhere()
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
        """Show the page again (after a change of masks or settings). Not once the
        window is closed: what was looked for in the background may end after that."""
        if self._shown_raw is not None and self.hdul is not None:
            self._display_data(*self._shown_raw)

    # ------------------------------------------------------- undo and redo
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
        self._show_steps()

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
        self._withdraw_undo()
        self._apply_edit(edit)
        self._update_mask_summary()
        self._autosave_masks()
        self.undo_stack.append(edit)
        self.redo_stack.clear()
        self._update_undo_actions()
        self._redisplay()

    def _offer_undo(self, text, *notes):
        """What was done to the whole file at once, over the foot of the plot, with
        Undo; until another change is made, which that would take back then."""
        self.statusBar().clearMessage()  # (it may be about what is gone: "Undone: 1 mask now")
        self._undo_offered = toast(self, text, *notes, link=("Undo", self.undo)), text

    def _withdraw_undo(self):
        if self._undo_offered is not None:
            (notice, said), self._undo_offered = self._undo_offered, None
            if notice.accessibleName().startswith(said):  # (it may say something else by now)
                notice.hide()

    def _forget_edits(self):
        """Another file, or none: there is nothing to take back."""
        self._withdraw_undo()
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._update_undo_actions()

    def _update_undo_actions(self):
        """Undo and Redo, greyed out when there is nothing to undo or redo."""
        set_usable(self.undoAct, "" if self.undo_stack else "There is nothing to undo")
        set_usable(self.redoAct, "" if self.redo_stack else "There is nothing to redo")

    def undo(self):
        self._step_edits(self.undo_stack, self.redo_stack)

    def redo(self):
        self._step_edits(self.redo_stack, self.undo_stack)

    def _step_edits(self, taken, other):
        """The last edit of ``taken`` (the stack of Undo or of Redo) taken
        back or made again, for the ``other`` to do the reverse."""
        if not taken:
            return
        self._withdraw_undo()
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

    # -------------------------------------------- the background, averaging
    def onBandpassNorm(self, checked):
        """The Background switch: each channel's median taken out, on this
        page and every other, or left in."""
        self._redisplay_bandpass(checked, self._bandpass_scope)
        self._say_background()

    def _say_background(self):
        """(What is taken out stands in the status line for as long as it is.)"""
        said = self._undivided_text() if self._is_bandpass_enabled else "The background is in the spectrum again"
        self.statusBar().showMessage(said, 6000)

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

    def _undivided_text(self):
        """How many of the channels shown Divide leaves blank, and why ("" if
        none)."""
        if not self._undivided or self._original_data is None:
            return ""
        count = self._original_data.shape[1]
        return f"{self._undivided:,} of {count:,} channels blank: only Subtract works with a median of zero or below"

    def _apply_binning(self):
        """Show the page again averaged as the spin boxes say."""
        binning = (self.timeBinSpin.value(), self.freqBinSpin.value())
        if binning == self._bin:
            return
        self._bin = binning
        self._redisplay()
        every = " × ".join(f"{count} {what}" for count, what in zip(binning, ("time samples", "channels")) if count > 1)
        self.statusBar().showMessage(f"Averaged: every {every}" if every else "Averaging off", 5000)

    def _apply_set(self):
        """What was just set, and a number still being typed, applied now and not
        in a moment: what is saved or compared has it, all of it."""
        field = QtWidgets.QApplication.focusWidget()
        if field in (self.gammaValue, self.vminEntry, self.vmaxEntry):
            field.editingFinished.emit()  # (a key like Ctrl+E does not leave the field)
        for timer, apply in (
            (self._bin_timer, self._apply_binning), (self._rfi_timer, self._rfi_settings_changed),
            (self._gamma_timer, self._apply_gamma_change),
        ):
            if timer.isActive():
                timer.stop()
                apply()

    def _redisplay_bandpass(self, enabled, scope, method=None):
        """Show the page with its background taken out (``enabled``): the median
        over ``scope``, divided out or subtracted (``method``)."""
        self._is_bandpass_enabled = enabled
        self._bandpass_scope = scope
        if method is not None:
            self._bandpass_method = method
        self._show_steps()
        self._update_status_summary()
        # The page caches hold the data as read: redrawing is enough (a page
        # still loading is normalised when shown)
        self._redisplay()

    def _previewing(self):
        """Whether the page shown is still its quick preview (every few
        samples) while the full page loads."""
        return self._shown_raw is not None and bool(self._shown_raw[3])

    # -------------------------------------------- SolarViewer, other windows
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
        if "open" in message and is_asking():
            # (what a window here saves is the spectrum that was there as it opened)
            path = message.pop("open")
            when_free(lambda: self._on_link_message({"open": path}), self)
        if "open" in message:
            self.openFile(message["open"])
        if "images" in message:
            self._on_images(message["images"])
        if "no_image" in message:
            self._on_no_image(str(message["no_image"]))
        if "waits" in message:
            self._on_waits(bool(message["waits"]))
        if message.get("raise"):
            bring_forward(self)
        theme = message.get("theme")
        if theme in ("dark", "light") and theme != self.current_theme:
            self.current_theme = theme
            self._applyStyle()
        if message.get("close"):
            self.close()

    def _middle_of_view(self):
        """The time in the middle of the view, for the windows opened from here;
        None without a spectrum."""
        if self.canvas._data is None or self._time_axis is None:
            return None
        low, high = self.canvas.plot_item.vb.viewRange()[0]
        return utc((low + high) / 2, 0)

    # What the window that downloads spectra asks the one that it belongs to for
    def open_spectrum(self, path):
        """Show the dynamic spectrum ``path``. True if it is shown now."""
        self.openFile(path)
        return self.current_filename == path

    open_path = open_spectrum


###############################################################################
#                                  MAIN                                       #
###############################################################################


def main():
    """The command viewds."""
    from ..crash_handler import look_after
    from ..ui.app import create_app
    from ..ui.qt_exit import close_on_interrupt
    from ..utils.command_line import command
    from .launch import NAMES

    parser = command("Dynamic spectrum viewer: flag, clean, measure and save dynamic spectra")
    parser.add_argument("file", nargs="?", help="A dynamic spectrum to open")
    args = parser.parse_args()

    app = create_app(args.theme)
    w = MainWindow(theme=theme_manager.current_theme)
    w.show()
    look_after(w, NAMES["dynamic_spectrum_viewer"])
    close_on_interrupt(w)
    if args.file:
        QTimer.singleShot(0, lambda: w.openFile(args.file))
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
