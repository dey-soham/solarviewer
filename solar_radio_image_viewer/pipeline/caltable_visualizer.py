"""
The calibration table visualizer: the gains of CASA calibration tables, and
crossphase files with their fit.

A tab for each: Bandpass (gains over frequency), Crossphase, and Selfcal
(gains over the antennas and over time). ``caltables`` reads the tables and
works out the numbers, ``caltable_plots`` draws them.
"""

import os
import sys
from dataclasses import dataclass

import numpy as np
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from matplotlib.layout_engine import ConstrainedLayoutEngine
from PyQt5.QtCore import QSettings, Qt, QTimer
from PyQt5.QtGui import QColor, QKeySequence, QPalette
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QShortcut,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import busy
from ..ui.errors import show_error
from ..ui.geometry import fit_to_screen, needed_height
from ..ui.plot_theme import figure_toolbar, style_figure
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, set_hand_cursor, theme_manager, themed
from ..ui.widgets import ElidedLabel, button_bar, dialog_layout, empty_note, empty_page, kicker, vrule
from . import caltable_missing_text, caltables
from . import caltable_plots as plots
from .spectra_icons import icon as spectra_icon

PLOT_MIN_HEIGHT = 360  # a 3x3 page of plots still reads at this height
LAST_FOLDER = "caltable/last_folder"  # (setting) where Open… starts


@dataclass
class View:
    """A way to look at a table, as the View menu offers it."""

    name: str
    tip: str
    draw: object  # a function of caltable_plots
    paged: bool = False  # a plot per antenna, a page of them at a time
    modes: bool = False  # of the amplitude or the phase


BANDPASS_VIEWS = (
    View("Per antenna", "Amplitude or phase against frequency, a plot for each antenna",
         plots.per_antenna, paged=True, modes=True),
    View("Waterfall", "Amplitude or phase of all antennas and channels at once",
         plots.waterfall, modes=True),
    View("Median difference", "How far each antenna is from the median of them all",
         plots.median_deviation, modes=True),
    View("Unwrapped phase", "The phase without its jumps at 180°: a straight slope is a delay",
         plots.unwrapped, paged=True),
    View("RMS per antenna", "How much the amplitude of each antenna scatters over the channels",
         plots.rms_per_antenna),
    View("SNR heatmap", "Signal to noise of every solution, as the table has it", plots.snr),
    View("X − Y phase", "The phase between the two polarizations", plots.xy_difference),
)
SELFCAL_VIEWS = (
    View("Gain vs antenna", "Amplitude or phase of all antennas in one plot",
         plots.gain_vs_antenna, modes=True),
    View("Gain vs time", "Amplitude or phase over time, a plot for each antenna",
         plots.gain_vs_time, paged=True, modes=True),
)

# (section, rows of (name, what it does), the role of the name), in two columns
HELP = (
    (
        ("Tabs", (
            ("Bandpass", "Gains over frequency: tables of bandpass"),
            ("Crossphase", "Phase between X and Y, with a quadratic fit"),
            ("Selfcal", "Gains per antenna and over time: tables of gaincal"),
        ), "Strong"),
        ("Views of a bandpass", tuple((v.name, v.tip) for v in BANDPASS_VIEWS), "Strong"),
        ("Views of selfcal gains", tuple((v.name, v.tip) for v in SELFCAL_VIEWS), "Strong"),
    ),
    (
        ("Pages of antennas", (
            ("]", "Next page"),
            ("[", "Previous page"),
            ("}", "Last page (Shift+])"),
            ("{", "First page (Shift+[)"),
        ), "Key"),
        ("Tabs and files", (
            ("T", "Amplitude or phase"),
            ("1", "Bandpass tab"),
            ("2", "Crossphase tab"),
            ("3", "Selfcal tab"),
            ("Ctrl+O", "Open a table in the tab shown"),
            ("F1", "This help"),
            ("Ctrl+Q", "Close the window"),
        ), "Key"),
    ),
)
HELP_NOTE = (
    "Flagged solutions are left blank, or grey in a map with white in it. "
    "X and Y are the first and the second polarization "
    "of a table (R and L with circular feeds, which the table does not say). Solutions that were "
    "appended to a table at a time it had already are numbered (1 of 2). Values under "
    "the cursor show at the bottom of the window. A table or file can also be dropped on it."
)


def read_table(parent, path):
    """The CalTable of ``path``, or None if it failed (said in a message) or
    was cancelled. A process does the reading, so Cancel can stop it."""
    name = os.path.basename(str(path).rstrip("/"))
    missing = caltable_missing_text()
    if missing:  # (the window opens without casacore: crossphase files need none)
        show_error(parent, f"Could not load {name}", missing)
        return None
    started = []
    try:
        return run_in_thread(
            parent, f"Reading {name}…", caltables.read_caltable, path, on_start=started.append
        )
    except Cancelled:
        for process in started:
            process.kill()
        parent.window().statusBar().showMessage("Cancelled", 3000)
    except Exception as e:
        said = str(e)
        show_error(
            parent, f"Could not load {name}",
            f"{said}{'' if said.endswith('.') else '.'}\n\n{caltables.SHOWN}", f"{path}\n{e!r}",
        )
    return None


class PlotTab(QWidget):
    """What the tabs share: the path of what is shown, with Open…, over a
    plot, and the plot's toolbar and the tab's controls under it."""

    def __init__(self, nothing, note, open_tip):
        super().__init__()
        self.path = None  # of what is shown

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, SPACE_M, 0, 0)
        layout.setSpacing(SPACE_S)

        self.path_label = ElidedLabel(nothing, role="DetailMono", mode="path")
        self.path_label.setProperty("muted", "true")
        # Beside the path of what is shown; until there is something, in the
        # middle of the empty page
        self.open_button, self.empty_button = QPushButton("Open…"), QPushButton("Open…")
        for button in (self.open_button, self.empty_button):
            button.setToolTip(f"{open_tip} (Ctrl+O)")
            button.clicked.connect(self.choose)
        self.open_button.hide()
        self.top_row = QHBoxLayout()
        self.top_row.setSpacing(SPACE_S)
        self.top_row.addWidget(self.path_label, 1)
        self.top_row.addWidget(self.open_button)
        layout.addLayout(self.top_row)
        self.facts_label = ElidedLabel(role="Meta", mode=Qt.ElideRight)
        self.facts_label.hide()
        layout.addWidget(self.facts_label)

        # (a margin at the right: the layout does not see that the title of a
        # small plot is wider than the plot)
        self.figure = Figure(layout=ConstrainedLayoutEngine(rect=(0, 0, 0.99, 1)))
        self.canvas = FigureCanvas(self.figure)
        self.canvas.get_default_filename = self.picture_name
        self.canvas.mpl_connect("motion_notify_event", self._show_reading)
        self.canvas.mpl_connect("figure_leave_event", self._show_reading)
        self.note = empty_note(note)
        self.stack = QStackedWidget()  # the note, until there is something to plot
        self.stack.setMinimumHeight(PLOT_MIN_HEIGHT)
        self.stack.addWidget(empty_page(self.note, self.empty_button))
        self.stack.addWidget(self.canvas)
        layout.addWidget(self.stack, 1)

        # The toolbar takes the spare width, but never less than its buttons need
        self.toolbar = figure_toolbar(self.canvas, self, coordinates=False)
        # (the layout is worked out again at every drawing: moving the plots does nothing)
        self.toolbar.removeAction(self.toolbar._actions["configure_subplots"])
        self.toolbar.setMinimumWidth(self.toolbar.sizeHint().width())
        self.toolbar.setEnabled(False)
        self.controls = QHBoxLayout()
        self.controls.setSpacing(SPACE_S)
        self.controls.addWidget(self.toolbar, 1)
        layout.addLayout(self.controls)

        themed(self, self._follow_theme)

    def _follow_theme(self, palette):
        # (Matplotlib paints the canvas white under the figure, which shows
        # in a thin line at the edge at a fractional display scale)
        self.canvas.setPalette(QPalette(QColor(palette["window"])))
        if self.path is not None:
            self.redraw()

    def show_source(self, path, facts):
        """``path`` as the one shown, with ``facts`` about it."""
        self.path = str(path)
        self.open_button.show()
        self.empty_button.hide()
        QSettings("SolarViewer", "SolarViewer").setValue(
            LAST_FOLDER, os.path.dirname(os.path.abspath(self.path))
        )
        self.path_label.setFullText(self.path)
        self.path_label.setProperty("muted", "false")
        self.path_label.style().unpolish(self.path_label)
        self.path_label.style().polish(self.path_label)
        self.facts_label.setFullText(facts)
        self.facts_label.show()

    @staticmethod
    def last_folder():
        folder = QSettings("SolarViewer", "SolarViewer").value(LAST_FOLDER, "", type=str)
        return folder if os.path.isdir(folder) else ""

    def picture_name(self):
        """What the toolbar's Save calls the picture."""
        return f"{os.path.basename(self.path.rstrip('/'))}.png"

    def draw(self, view, *args):
        """Plot with ``view(figure, *args, palette)``, or show why it cannot be."""
        self.figure.clear()
        self.toolbar.update()  # (Home and Back are those of the plot now drawn)
        self.window().reading_label.setFullText("")
        try:
            view(self.figure, *args, theme_manager.palette)
        except caltables.NotShown as reason:
            self.note.setText(str(reason))
            self.stack.setCurrentIndex(0)  # (the note's page)
            self.toolbar.setEnabled(False)
            return
        style_figure(self.figure)
        self.toolbar.setEnabled(True)
        self.stack.setCurrentWidget(self.canvas)
        self.canvas.draw()

    def _show_reading(self, event):
        """What is under the cursor, in the status bar."""
        ax = event.inaxes
        self.window().reading_label.setFullText(
            ax.format_coord(event.xdata, event.ydata) if ax is not None else ""
        )


class SolutionsTab(PlotTab):
    """The gains of a calibration table: the spectral window and the solution
    shown, and the views of them, some with their antennas on pages."""

    def __init__(self, views, note, open_tip):
        super().__init__("No table open", caltable_missing_text() or note, open_tip)
        self.table = None
        self.what = "Amplitude"  # or "Phase"
        self.page = 0
        self.views = {view.name: view for view in views}

        self.window_label, self.window_combo = self._chooser(
            "Spectral window", "The group of channels whose solutions are shown"
        )
        self.time_label, self.time_combo = self._chooser(
            "Time (UTC)", "The solution shown: the table has one for each of these times"
        )

        self.mode_button = QPushButton("Show amplitude")
        self.mode_button.setMinimumWidth(self.mode_button.sizeHint().width())  # (the longer name)
        self.mode_button.setText("Show phase")  # (amplitude comes first)
        self.mode_button.clicked.connect(self.toggle_mode)
        self.controls.addWidget(self.mode_button)
        self.controls.addLayout(self._pager())
        self.controls.addWidget(vrule())
        self.grid_combo = QComboBox()
        self.grid_combo.addItems([f"{n} × {n}" for n in range(1, 6)])
        self.grid_combo.setCurrentText("3 × 3")
        self.grid_combo.currentIndexChanged.connect(self._change_grid)
        self._grid = 3
        self.view_combo = QComboBox()
        for view in views:
            self.view_combo.addItem(view.name)
            self.view_combo.setItemData(self.view_combo.count() - 1, view.tip, Qt.ToolTipRole)
        self.view_combo.currentTextChanged.connect(lambda name: self.redraw(f"Drawing {name}…"))
        for text, combo in (("Plots per page", self.grid_combo), ("View", self.view_combo)):
            label = QLabel(text)
            label.setObjectName("Label")
            self.controls.addWidget(label)
            self.controls.addWidget(combo)
        self._update_controls()

    def _chooser(self, name, tip):
        """A menu beside Open…, there when a table has several of ``name``."""
        label = QLabel(name)
        label.setObjectName("Label")
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)  # (the next table's can be longer)
        combo.setToolTip(tip)
        combo.currentIndexChanged.connect(lambda _: self.redraw())
        for widget in (label, combo):
            widget.hide()
            self.top_row.insertWidget(self.top_row.indexOf(self.open_button), widget)
        return label, combo

    def _pager(self):
        """First, previous, page / pages, next, last."""
        pager = QHBoxLayout()
        pager.setSpacing(0)
        self.page_label = QLabel()
        self.page_label.setObjectName("Hint")
        self.page_label.setAlignment(Qt.AlignCenter)
        self.page_label.setMinimumWidth(self.page_label.fontMetrics().horizontalAdvance("88 / 88"))
        buttons = {}
        for name, spoken, page in (
            ("first", "First page", lambda: 0),
            ("prev", "Previous page", lambda: self.page - 1),
            ("next", "Next page", lambda: self.page + 1),
            ("last", "Last page", lambda: self.pages() - 1),
        ):
            button = QPushButton()
            button.setObjectName("NavButton")
            button.setAccessibleName(spoken)
            button.clicked.connect(lambda _checked, page=page: self.show_page(page()))
            buttons[name] = button
            pager.addWidget(button)
            if name == "prev":
                pager.addWidget(self.page_label)
        self.first_button, self.prev_button, self.next_button, self.last_button = buttons.values()

        def tint(palette):
            for name, button in buttons.items():
                button.setIcon(spectra_icon(name, palette))

        themed(self, tint)
        return pager

    # ------------------------------------------------------------- loading

    def choose(self):
        folder = QFileDialog.getExistingDirectory(self, "Open a calibration table", self.last_folder())
        if folder:
            self.load(folder)

    def load(self, path):
        """Show the table ``path``. Returns whether it could be read; if not,
        what is shown stays."""
        table = read_table(self, path)
        if table is not None:
            self.show_table(path, table)
        return table is not None

    def show_table(self, path, table):
        self.table = table
        self.page = 0
        self.show_source(path, table.facts())
        self._fill(self.window_label, self.window_combo, self._window_choices())
        self._fill(self.time_label, self.time_combo, self._time_choices())
        self.redraw()

    @staticmethod
    def _fill(label, combo, choices):
        """``combo`` with ``choices`` [(text, what it stands for)]; what was
        chosen stays chosen if it is there again. (The one entry of a menu that
        did not show, as there was nothing to choose, was not chosen.)"""
        before = combo.currentText() if combo.count() > 1 else ""
        combo.blockSignals(True)
        combo.clear()
        for text, choice in choices:
            combo.addItem(text, choice)
        combo.setCurrentIndex(max(0, combo.findText(before)))
        combo.blockSignals(False)
        for widget in (label, combo):
            widget.setVisible(len(choices) > 1)

    def _window_choices(self):
        return [(w.label(), [w]) for w in self.table.windows]

    def _time_choices(self):
        table = self.table
        return [(table.time_label(s) + table.which(s), s) for s in range(len(table.times))]

    # ------------------------------------------------------------- drawing

    def view(self):
        return self.views[self.view_combo.currentText()]

    def pages(self):
        """How many pages of antennas there are, in the view shown."""
        if self.table is None or not self.view().paged:
            return 1
        return int(np.ceil(len(self.table.antennas) / self._grid**2))

    def redraw(self, label="Drawing the plots…"):
        if self.table is None:
            return
        choice = plots.Choice(
            self.window_combo.currentData(), self.time_combo.currentData(),
            self.what, self._grid, self.page,
        )
        with busy(label, self):
            self.draw(self.view().draw, self.table, choice)
        self._update_controls()

    def toggle_mode(self):
        """Amplitude or phase, in the views that have both."""
        if self.table is None or not self.view().modes:
            return
        self.what = "Phase" if self.what == "Amplitude" else "Amplitude"
        self.mode_button.setText("Show phase" if self.what == "Amplitude" else "Show amplitude")
        self.redraw()

    def show_page(self, page):
        if 0 <= page < self.pages() and page != self.page:
            self.page = page
            self.redraw(f"Drawing page {page + 1} of {self.pages()}…")

    def _change_grid(self):
        # (the same antenna stays in view, on the page that now holds it)
        first_antenna = self.page * self._grid**2
        self._grid = int(self.grid_combo.currentText()[0])
        self.page = first_antenna // self._grid**2
        self.redraw()

    def _update_controls(self):
        """What can be used in the view shown; the others say why not."""
        loaded, view, pages = self.table is not None, self.view(), self.pages()
        page = self.page if pages > 1 else 0
        self.page_label.setText(f"{page + 1} / {pages}")
        self.page_label.setEnabled(pages > 1)
        one_plot = "Only for views with a plot per antenna"
        back = "This is the first page" if view.paged else one_plot
        on = "This is the last page" if view.paged else one_plot
        for control, usable, tip, why in (
            (self.first_button, page > 0, "First page ({)", back),
            (self.prev_button, page > 0, "Previous page ([)", back),
            (self.next_button, page + 1 < pages, "Next page (])", on),
            (self.last_button, page + 1 < pages, "Last page (})", on),
            (self.mode_button, view.modes, "Switch between amplitude and phase (T)",
             "Only for views of either the amplitude or the phase"),
            (self.grid_combo, view.paged, "How many antennas a page shows", one_plot),
            (self.view_combo, True, view.tip, ""),
        ):
            control.setEnabled(loaded and usable)
            control.setToolTip((tip if usable else why) if loaded else "Open a table first")

    def picture_name(self):
        name = super().picture_name()[: -len(".png")]
        shown = f"{self.view().name} {self.what if self.view().modes else ''}".strip()
        page = f" {self.page + 1}" if self.pages() > 1 else ""
        return f"{name} {shown}{page}.png".lower().replace(" ", "_").replace("−", "-")


class BandpassTab(SolutionsTab):
    def __init__(self):
        super().__init__(
            BANDPASS_VIEWS, "Open a calibration table to see its solutions",
            "Open the folder of a bandpass table",
        )

    def _window_choices(self):
        # (along the frequency, all of them can be shown together)
        each = super()._window_choices()
        return [("All", self.table.windows)] + each if len(each) > 1 else each


class SelfcalTab(SolutionsTab):
    def __init__(self):
        super().__init__(
            SELFCAL_VIEWS, "Open a self-calibration table to see its solutions",
            "Open the folder of a gain table",
        )

    def _time_choices(self):
        each = super()._time_choices()
        return [("All", None)] + each if len(each) > 1 else each

    def _update_controls(self):
        super()._update_controls()
        over_time = self.table is not None and self.view().paged
        self.time_combo.setEnabled(not over_time)
        self.time_combo.setToolTip(
            "Gain vs time shows all of them" if over_time else "The solution shown, or all in one plot"
        )


class CrossphaseTab(PlotTab):
    def __init__(self):
        super().__init__(
            "No file open", "Open a crossphase file to see its fit",
            "Open a crossphase file (.kcross or .npy)",
        )
        self.crossphase = None  # as caltables.read_crossphase gives it

    def choose(self):
        file, _ = QFileDialog.getOpenFileName(
            self, "Open a crossphase file", self.last_folder(),
            "Crossphase files (*.kcross *.npy);;All files (*)",
        )
        if file:
            self.load(file)

    def load(self, path):
        """Show the file ``path``. Returns whether it could be read; if not,
        what is shown stays."""
        name = os.path.basename(path)
        try:
            crossphase = run_in_thread(self, f"Reading {name}…", caltables.read_crossphase, path)
        except Cancelled:
            self.window().statusBar().showMessage("Cancelled", 3000)
            return False
        except Exception as e:
            reason = "It could not be read as a NumPy file."
            if isinstance(e, caltables.NotShown):
                reason = str(e)
            elif getattr(e, "strerror", None):  # (the disk's, not NumPy's)
                reason = f"{e.strerror}."
            show_error(
                self, f"Could not load {name}", f"{reason}\n\n{caltables.CROSSPHASE_SHOWN}", f"{path}\n{e!r}"
            )
            return False
        self.crossphase = crossphase
        self.show_source(path, caltables.crossphase_facts(crossphase))
        self.redraw()
        return True

    def redraw(self):
        with busy("Drawing the plot…", self):
            self.draw(plots.crossphase, self.crossphase)


class VisualizationApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Calibration table visualizer")
        self.setAcceptDrops(True)
        fit_to_screen(self, 1000, 810)

        central_widget = QWidget(self)
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_S)

        self.bandpass_tab = BandpassTab()
        self.crossphase_tab = CrossphaseTab()
        self.selfcal_tab = SelfcalTab()
        self.tab_control = QTabWidget(self)
        self.tab_control.addTab(self.bandpass_tab, "Bandpass")
        self.tab_control.addTab(self.crossphase_tab, "Crossphase")
        self.tab_control.addTab(self.selfcal_tab, "Selfcal")
        help_button = QPushButton("Help")
        help_button.setObjectName("NavButton")
        help_button.setToolTip("What the views show, and the keyboard shortcuts (F1)")
        help_button.clicked.connect(self.show_shortcuts_dialog)
        corner = QWidget()
        corner_layout = QHBoxLayout(corner)
        corner_layout.setContentsMargins(0, 0, 0, SPACE_S)  # (level with the tabs' names)
        corner_layout.addWidget(help_button)
        self.tab_control.setCornerWidget(corner)
        main_layout.addWidget(self.tab_control)

        self.reading_label = ElidedLabel(mode=Qt.ElideRight)  # what the cursor is over
        self.reading_label.setIndent(SPACE_S)
        self.statusBar().addWidget(self.reading_label, 1)
        self.tab_control.currentChanged.connect(lambda _: self.reading_label.setFullText(""))

        self.setup_shortcuts()
        set_hand_cursor(self)

    def activity_area(self):
        """Where a pill says what is going on (ui.activity): over the plots."""
        return getattr(self.tab_control.currentWidget(), "stack", None)

    def setup_shortcuts(self):
        """The keys, for the tab shown (similar to the main window's)."""

        def on_solutions(action):
            tab = self.tab_control.currentWidget()
            if isinstance(tab, SolutionsTab):
                action(tab)

        for key, action in (
            ("]", lambda tab: tab.show_page(tab.page + 1)),
            ("[", lambda tab: tab.show_page(tab.page - 1)),
            ("}", lambda tab: tab.show_page(tab.pages() - 1)),
            ("{", lambda tab: tab.show_page(0)),
            ("T", lambda tab: tab.toggle_mode()),
        ):
            QShortcut(QKeySequence(key), self, lambda action=action: on_solutions(action))
        for key, tab in (("1", 0), ("2", 1), ("3", 2)):
            QShortcut(QKeySequence(key), self, lambda tab=tab: self.tab_control.setCurrentIndex(tab))
        QShortcut(QKeySequence("Ctrl+O"), self, lambda: self.tab_control.currentWidget().choose())
        QShortcut(QKeySequence("Ctrl+Q"), self, self.close)
        QShortcut(QKeySequence("F1"), self, self.show_shortcuts_dialog)

    def openFile(self, path):
        """Show ``path`` in the tab for it: a file under Crossphase, a table
        of bandpass, or with several channels in a window, under Bandpass, any
        other under Selfcal. Returns whether it could be read."""
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.exists(path):
            show_error(self, "Could not load the table", f"There is no {path}.")
            return False
        if not os.path.isdir(path):
            self.tab_control.setCurrentWidget(self.crossphase_tab)
            return self.crossphase_tab.load(path)
        table = read_table(self, path)
        if table is None:
            return False
        channels = max(len(window.freq) for window in table.windows)
        bandpass = channels > 1 or table.kind.startswith("B")
        tab = self.bandpass_tab if bandpass else self.selfcal_tab
        self.tab_control.setCurrentWidget(tab)
        tab.show_table(path, table)
        return True

    # A table or file dropped on the window opens (the first local one)
    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            QTimer.singleShot(0, lambda: self.openFile(paths[0]))

    def show_shortcuts_dialog(self):
        """What the views show, and the keyboard shortcuts."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Calibration table visualizer help")
        layout = dialog_layout(dialog)
        columns = QHBoxLayout()
        columns.setSpacing(2 * SPACE_L)
        for sections in HELP:
            grid = QGridLayout()
            grid.setHorizontalSpacing(SPACE_M)
            grid.setVerticalSpacing(SPACE_S)
            for title, rows, role in sections:
                heading = kicker(title)
                heading.setContentsMargins(0, SPACE_S if title != sections[0][0] else 0, 0, 0)
                grid.addWidget(heading, grid.rowCount(), 0, 1, 2)
                for key, text in rows:
                    name = QLabel(key)
                    name.setObjectName(role)
                    row = grid.rowCount()
                    grid.addWidget(name, row, 0, Qt.AlignLeft)
                    grid.addWidget(QLabel(text), row, 1)
            grid.setRowStretch(grid.rowCount(), 1)
            columns.addLayout(grid)
        layout.addLayout(columns)
        note = QLabel(HELP_NOTE)
        note.setObjectName("Hint")
        note.setWordWrap(True)
        layout.addWidget(note)
        box, _ = button_bar(secondary=("Close", dialog.accept), parent=dialog)
        layout.addWidget(box)
        dialog.setMinimumHeight(needed_height(dialog, dialog.sizeHint().width()))
        dialog.exec_()


def main():
    """The command viewcaltable."""
    from ..ui.app import create_app
    from ..ui.qt_exit import close_on_interrupt
    from ..utils.command_line import command

    parser = command("Calibration table visualizer: bandpasses, crossphases and self-calibration gains")
    parser.add_argument("table", nargs="?", help="A calibration table or crossphase file to open")
    args = parser.parse_args()

    app = create_app(args.theme)

    window = VisualizationApp()
    window.show()
    close_on_interrupt(window)
    if args.table:
        QTimer.singleShot(0, lambda: window.openFile(args.table))
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
