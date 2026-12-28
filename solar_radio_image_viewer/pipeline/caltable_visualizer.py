"""
The window Calibration tables: the gains that CASA's bandpass and gaincal have
written, and crossphase files with their fit.

It finds out by itself what it is given, says in a line what that holds, and
offers what can be seen of it: a ``Quantity`` of the solutions and a ``Way`` to
see it (caltable_plots). ``caltables`` reads the tables and works out the
numbers, ``caltable_plots`` draws them.
"""

import logging
import os
import sys

from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from matplotlib.layout_engine import ConstrainedLayoutEngine
from PyQt5.QtCore import QEvent, QSettings, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QShortcut,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.shortcuts import ShortcutsDialog
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import busy
from ..ui.controls import RestOfChoice
from ..ui.empty_canvas import Small, Start
from ..ui.file_viewer import FileViewer
from ..ui.icons import as_search_field, set_icon
from ..ui.messages import toast
from ..ui.plot_moves import PlotMoves
from ..ui.plot_theme import style_figure
from ..ui.recent_files import TABLES
from ..ui.saving import ask_save_path
from ..ui.status_line import READ_ON_MS, Word
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, set_hand_cursor, theme_manager, themed
from ..ui.widgets import ElidedLabel, empty_note, segmented
from ..utils.whole_files import whole_file
from . import caltable_missing_text, caltables
from . import caltable_plots as plots

logger = logging.getLogger(__name__)

PICTURES = {".png": "PNG picture", ".pdf": "PDF", ".svg": "SVG drawing"}
LAST_FOLDER = "caltable/last_folder"  # (setting) where Open… starts
GRIDS = (1, 2, 3, 4, 5)  # plots beside and under each other on a page
FIND_MS = 250  # what is typed is looked for once the typing rests
BOTH = (plots.AMPLITUDE, plots.PHASE)
ABOUT = (
    "A calibration table holds the gains with which CASA corrects each antenna: how much too strong "
    "or weak it is, and how far its phase is off."
)
WHERE_FROM = "CASA's bandpass and gaincal write them, as folders."
ABOUT_CROSSPHASE = "A phase between X and Y for each frequency, which the SIMPL pipeline writes (.kcross or .npy)"
HOW_TO_MOVE = "Drag to move, scroll to zoom, double-click to go closer"
# (section, its rows of (keys, what they do)), in two columns
KEYS = (
    (
        ("What is shown", (
            ("T", "Amplitude or phase"),
            ("B", "Both: the phase under the amplitude"),
            *((str(number), f"{way.name}: {way.tip[:1].lower()}{way.tip[1:]}") for number, way in enumerate(plots.WAYS, 1)),
        )),
        ("Antennas", (
            ("Ctrl+F", "Find an antenna by its name or number"),
            ("]  or  PgDown", "Next page"),
            ("[  or  PgUp", "Previous page"),
            ("}", "Last page"),
            ("{", "First page"),
        )),
    ),
    (
        ("Moving in a plot", (
            ("+", "Zoom in: about the pointer, or in all plots"),
            ("-", "Zoom out"),
            ("R", "Whole plot"),
            ("Backspace", "The view before"),
            ("Arrow keys", "Pan"),
        )),
        ("With the mouse", (
            ("Scroll  or  Pinch", "Zoom about the pointer"),
            ("Drag", "Move the plot"),
            ("Right-drag", "Zoom to the box drawn"),
            ("Double-click", "Zoom in; Shift: zoom out"),
            ("Right-click", "One antenna alone, and what else can be done there"),
        )),
        ("Table and picture", (
            ("Ctrl+O", "Open a table"),
            ("F5", "Read it again"),
            ("Ctrl+S", "Save the figure"),
            ("Ctrl+C", "Copy the picture"),
            ("Esc", "Step back: from a marked antenna, from one alone, from a zoom"),
            ("Ctrl+W  or  Ctrl+Q", "Close the window"),
        )),
    ),
)
KEYS_NOTE = (
    "Flagged solutions are left blank, or grey in a map with white in it. X and Y are the first and the second "
    "polarization of a table (R and L with circular feeds, which the table does not say). Solutions that were "
    "appended to a table at a time it had already are numbered (1 of 2)."
)


class PlotArea(QStackedWidget):
    """A figure to zoom and move in or, where there is nothing to draw, why.
    ``pointed`` sends what there is to say of the place under the pointer, and
    ``left`` that it is on no plot any more."""

    pointed = pyqtSignal(list)
    left = pyqtSignal()

    def __init__(self):
        super().__init__()
        # (a margin at the right: the layout does not see that the title of a
        # small plot is wider than the plot)
        self.figure = Figure(layout=ConstrainedLayoutEngine(rect=(0, 0, 0.99, 1)))
        self.canvas = FigureCanvas(self.figure)
        self.moves = PlotMoves(self.canvas)
        self.note = empty_note("")
        self.addWidget(self.canvas)
        self.addWidget(self.note)
        self.setFocusProxy(self.canvas)
        self.canvas.mpl_connect("motion_notify_event", self._read)
        self.canvas.mpl_connect("figure_leave_event", lambda _event: self.left.emit())

    def draw(self, draw):
        """What ``draw(figure, palette)`` draws, or the reason why it does not."""
        self.figure.clear()
        self.pointed.emit([])
        try:
            draw(self.figure, theme_manager.palette)
        except caltables.NotShown as reason:
            self.figure.clear()
            self.note.setText(str(reason))
            self.setCurrentWidget(self.note)
            self.moves.begin()
            return
        style_figure(self.figure)
        self.setCurrentWidget(self.canvas)
        self.canvas.draw()
        self.moves.begin()

    def is_drawn(self):
        return self.currentWidget() is self.canvas

    def _read(self, event):
        ax = event.inaxes
        if ax is None:
            self.left.emit()
        else:
            self.pointed.emit(plots.words_at(ax, event.xdata, event.ydata))


class VisualizationApp(FileViewer):
    """See the module. What is shown is ``table`` (a CalTable) or ``crossphase``
    (as caltables.read_crossphase gives it)."""

    def __init__(self):
        super().__init__("Calibration tables", "caltables", "a calibration table", TABLES)
        self.table = self.crossphase = None
        self.quantities = (plots.AMPLITUDE,)
        # The way each kind of table was seen last: over the channels, or not
        self._ways = {True: plots.FREQUENCY, False: plots.ANTENNA}
        self._over_channels = True
        self._window = self._solution = 0  # the number of the one shown,
        self._all_windows = self._all_times = True  # where not all of them can be, or are to be
        self.grid, self.page = 3, 0
        self._grid_before = 3  # one plot of one antenna was asked for
        self._found = None  # the antenna that is marked, by its number

        self.save_button = self.add_file_step("Save figure…", self.save_figure, icon="save")
        self.save_button.setToolTip("Save figure (Ctrl+S): the plots as a picture or a PDF, for a paper or a talk")
        self.more_button = self.add_step(self._more())
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_S)
        column.setSpacing(SPACE_S)
        self.facts_label = ElidedLabel(role="Label", mode=Qt.ElideRight)
        self._facts_row = QHBoxLayout()
        self._facts_row.setSpacing(SPACE_L)
        self._facts_row.addWidget(self.facts_label, 1)
        column.addLayout(self._facts_row)
        self.choosers = self._choosers()
        self.tracks = self._tracks()
        column.addWidget(self.tracks)
        self.plot = PlotArea()
        self.canvas, self.figure = self.plot.canvas, self.plot.figure
        self.plot.pointed.connect(self._say_pointed)
        self.plot.left.connect(self._pointer_left)
        self._pointed = []
        self._reading = QTimer(self, singleShot=True, interval=READ_ON_MS)  # what was under the pointer is read
        self._reading.timeout.connect(lambda: self._say_pointed([]))
        self.plot.moves.changed.connect(self._follow_view)
        self.plot.moves.menuRequested.connect(self._show_menu)
        column.addWidget(self.plot, 1)
        column.addLayout(self._foot())
        self.set_body(body)
        body.setFocusProxy(self.plot)
        self._say_pointed([])
        missing = caltable_missing_text()
        self.offer(Small(
            "table", "No table open", missing or ABOUT, more="" if missing else WHERE_FROM, drop="or drop one here",
            start=Start("", "Open…", "The folder of a calibration table", self.choose, "Ctrl+O"),
            links=(Start("", "Open a crossphase file…", ABOUT_CROSSPHASE, self.choose_crossphase),),
        ))
        self._set_keys()
        themed(self, lambda _palette: self.redraw() if self.path is not None else None)
        set_hand_cursor(self)

    def activity_area(self):
        """What is going on is said over the plots, clear of the controls."""
        return self.plot if self.path is not None else super().activity_area()

    # ------------------------------------------------------- its four lines
    def _more(self):
        button = QToolButton()
        button.setObjectName("IconOnlyNBGButton")
        set_icon(button, "ellipsis")
        button.setAccessibleName("More")
        button.setToolTip("More: a crossphase file, the picture on the clipboard, keyboard shortcuts")
        button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(button)
        menu.aboutToShow.connect(lambda: self._fill_more(menu))
        button.setMenu(menu)
        return button

    def _fill_more(self, menu):
        menu.clear()
        menu.addAction("Open a crossphase file…", self.choose_crossphase)
        if self.path is not None:
            menu.addAction("Read it again\tF5", self.read_again)
            menu.addSeparator()
            menu.addAction("Copy picture\tCtrl+C", self.copy_picture).setEnabled(self.plot.is_drawn())
        menu.addSeparator()
        menu.addAction("Keyboard shortcuts\tF1", self.show_keys)

    def _choosers(self):
        """Which part of the table is shown, where there are several."""
        choosers = QWidget()
        row = QHBoxLayout(choosers)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_S)
        self.window_label, self.window_combo = self._chooser(
            row, "Spectral window",
            "Spectral window: a group of channels that were observed, and solved for, together",
        )
        self.time_label, self.time_combo = self._chooser(
            row, "Time (UTC)", "Time: when the solution shown is from; the table has one for each of these",
        )
        self.window_combo.currentIndexChanged.connect(lambda _: self._choose_window())
        self.time_combo.currentIndexChanged.connect(lambda _: self._choose_time())
        return choosers

    @staticmethod
    def _chooser(row, name, tip):
        """A list with its ``name`` in the ``row``, there where there are several."""
        label, combo = QLabel(name), QComboBox()
        label.setObjectName("Label")
        label.setBuddy(combo)
        combo.setAccessibleName(name)
        combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)  # (the next table's can be longer)
        combo.setToolTip(tip)
        for widget in (label, combo):
            widget.hide()
            row.addWidget(widget)
        return label, combo

    def _tracks(self):
        """What is shown, and in which way."""
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_L)
        self.quantity_track = segmented(["Amplitude", "Phase", "Both"])
        self.quantity_track.setAccessibleName("What is shown")
        for button, tip in zip(self.quantity_track.findChildren(QPushButton), (
            f"Amplitude (T): {_small(plots.AMPLITUDE.tip)}", f"Phase (T): {_small(plots.PHASE.tip)}",
            "Both (B): the phase under the amplitude",
        )):
            button.setToolTip(tip)
        self.quantity_track.chosen.connect(lambda at: self._show_quantities(((plots.AMPLITUDE,), (plots.PHASE,), BOTH)[at]))
        self.more_quantities = RestOfChoice("More")
        self.more_quantities.setToolTip("What else can be worked out of the solutions")
        self.more_quantities.chosen.connect(lambda at: self._show_quantities((self._others[at],)))
        self._others = []
        self.quantity_track.take_rest(self.more_quantities, self.more_quantities.is_on)
        row.addWidget(self.quantity_track)
        self.way_track = segmented([way.name for way in plots.WAYS])
        self.way_track.setAccessibleName("Against what")
        self.way_buttons = self.way_track.findChildren(QPushButton)
        self.way_track.chosen.connect(lambda at: self._show_way(plots.WAYS[at]))
        row.addWidget(self.way_track)
        row.addStretch()
        self._tracks_row = row
        row.addWidget(self.choosers)
        return line

    def _place_choosers(self):
        """At the end of the tracks or, where there is no room, of the line over
        them."""
        room = self.tracks.width() - self.quantity_track.sizeHint().width() - self.way_track.sizeHint().width() - 2 * SPACE_L
        row = self._tracks_row if room >= self.choosers.sizeHint().width() else self._facts_row
        if row.indexOf(self.choosers) < 0:
            row.addWidget(self.choosers)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_choosers()

    def _foot(self):
        """The antennas of the page, one to find, and closer or farther."""
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.pager = QWidget()
        pages = QHBoxLayout(self.pager)
        pages.setContentsMargins(0, 0, 0, 0)
        pages.setSpacing(0)
        self.page_label = QLabel()
        self.page_label.setObjectName("Label")
        self.page_label.setAlignment(Qt.AlignCenter)
        buttons = []
        for name, keys, icon, page in (
            ("First page", "{", "chevron-first", lambda: 0),
            ("Previous page", "[", "chevron-left", lambda: self.page - 1),
            ("Next page", "]", "chevron-right", lambda: self.page + 1),
            ("Last page", "}", "chevron-last", lambda: self.pages() - 1),
        ):
            button = QPushButton()
            button.setObjectName("IconOnlyNBGButton")
            set_icon(button, icon)
            button.setAccessibleName(name)
            button.setToolTip(f"{name} ({keys})")
            button.clicked.connect(lambda _checked, page=page: self.show_page(page()))
            buttons.append(button)
            pages.addWidget(button)
            if len(buttons) == 2:
                pages.addWidget(self.page_label)
        self.first_button, self.prev_button, self.next_button, self.last_button = buttons
        self.grid_combo = QComboBox()
        self.grid_combo.addItems([f"{n * n} per page" for n in GRIDS])
        self.grid_combo.setCurrentIndex(GRIDS.index(self.grid))
        self.grid_combo.setAccessibleName("Antennas on a page")
        self.grid_combo.setToolTip("How many antennas a page shows")
        self.grid_combo.currentIndexChanged.connect(lambda at: self._show_grid(GRIDS[at]))
        pages.addSpacing(SPACE_S)
        pages.addWidget(self.grid_combo)
        row.addWidget(self.pager)
        row.addStretch()

        self.find_field = QLineEdit()
        self.find_field.setPlaceholderText("Find an antenna")
        self.find_field.setAccessibleName("Find an antenna")
        self.find_field.setToolTip("Find an antenna (Ctrl+F): by its name or number. Enter goes to the next one")
        self.find_field.setFixedWidth(190)
        as_search_field(self.find_field)
        self._finding = QTimer(self, singleShot=True, interval=FIND_MS)
        self._finding.timeout.connect(self._find)
        self.find_field.textChanged.connect(lambda text: self._finding.start() if text else self._find())
        self.find_field.returnPressed.connect(self._find_next)
        self.find_field.installEventFilter(self)
        row.addWidget(self.find_field)
        row.addSpacing(SPACE_M - SPACE_S)
        moves = []
        for name, keys, icon, slot in (
            ("The view before", "Backspace", "undo-2", lambda: self.plot.moves.go_back()),
            ("Zoom out", "-", "zoom-out", lambda: self.plot.moves.zoom_out()),
            ("Zoom in", "+", "zoom-in", lambda: self.plot.moves.zoom_in()),
            ("Whole plot", "R", "maximize", lambda: self.plot.moves.show_whole()),
        ):
            button = QToolButton()
            set_icon(button, icon)
            button.setAccessibleName(name)
            button.setToolTip(f"{name} ({keys})")
            button.clicked.connect(lambda _checked, slot=slot: slot())
            moves.append(button)
        self.back_button, self.farther_button, self.closer_button, self.whole_button = moves
        self.zoom_track = segmented(moves)
        row.addWidget(self.zoom_track)
        return row

    def _set_keys(self):
        def of_table(slot):
            return lambda: slot() if self.table is not None else None

        for keys, slot in (
            ("]", of_table(lambda: self.show_page(self.page + 1))),
            ("[", of_table(lambda: self.show_page(self.page - 1))),
            ("}", of_table(lambda: self.show_page(self.pages() - 1))),
            ("{", of_table(lambda: self.show_page(0))),
            ("PgDown", of_table(lambda: self.show_page(self.page + 1))),
            ("PgUp", of_table(lambda: self.show_page(self.page - 1))),
            ("T", of_table(self.toggle_phase)),
            ("B", of_table(lambda: self._show_quantities(BOTH))),
            *((str(1 + at), of_table(lambda way=way: self._show_way(way))) for at, way in enumerate(plots.WAYS)),
            ("Ctrl+F", of_table(self._ask_antenna)),
            ("R", self.plot.moves.show_whole),
            ("+", self.plot.moves.zoom_in),
            ("=", self.plot.moves.zoom_in),
            ("-", self.plot.moves.zoom_out),
            ("Backspace", self.plot.moves.go_back),
            ("Ctrl+S", self.save_figure),
            ("Ctrl+C", self.copy_picture),
            ("F5", self.read_again),
            ("Esc", self.step_back),
        ):
            QShortcut(QKeySequence(keys), self, lambda slot=slot: slot() if self.path is not None else None)

    # --------------------------------------------------------------- opening
    @staticmethod
    def last_folder():
        folder = QSettings("SolarViewer", "SolarViewer").value(LAST_FOLDER, "", type=str)
        return folder if os.path.isdir(folder) else ""

    def choose(self):
        folder = QFileDialog.getExistingDirectory(self, "Open a calibration table", self.last_folder())
        if folder:
            self.openFile(folder)

    def choose_crossphase(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open a crossphase file", self.last_folder(), "Crossphase files (*.kcross *.npy);;All files (*)"
        )
        if path:
            self.openFile(path)

    def openFile(self, path):
        """Show ``path``: a calibration table, or a crossphase file. Returns
        whether it could be read; if not, what is shown stays."""
        path = os.path.abspath(os.path.expanduser(path))
        name = os.path.basename(path)
        if not os.path.exists(path):
            self.could_not_open(path, f"There is no {path}")
            return False
        is_table = os.path.isdir(path)
        missing = caltable_missing_text() if is_table else ""
        if missing:  # (the window opens without casacore: crossphase files need none)
            self.could_not_open(path, missing)
            return False
        started = []
        try:
            if is_table:
                read = run_in_thread(self, f"Reading {name}…", caltables.read_caltable, path, on_start=started.append)
            else:
                read = run_in_thread(self, f"Reading {name}…", caltables.read_crossphase, path)
        except Cancelled:
            for process in started:
                process.kill()
            self.say(f"Stopped reading {name}")
            return False
        except Exception as e:
            logger.warning("Could not read %s: %r", path, e)
            self.could_not_open(path, f"Could not open {name}. {_reason(e, is_table)}")
            return False
        QSettings("SolarViewer", "SolarViewer").setValue(LAST_FOLDER, os.path.dirname(path))
        (self.show_table if is_table else self.show_crossphase)(path, read)
        return True

    def read_again(self):
        """The file may have been written anew."""
        self.openFile(self.path)

    def show_table(self, path, table):
        """The CalTable ``table``, which was read from ``path``."""
        before, self.table, self.crossphase = self.table, table, None
        same = before is not None and before.names == table.names and list(before.antennas) == list(table.antennas)
        if not same:
            self.page, self._found = 0, None
            self._forget_find()
        self._window = self._same_choice(before, "windows", self._window, lambda t, at: t.windows[at].label())
        self._solution = self._same_choice(
            before, "times", self._solution, lambda t, at: t.time_label(at) + t.which(at)
        )
        self._over_channels = max(len(window.freq) for window in table.windows) > 1 or table.kind.startswith("B")
        self._others = plots.quantities_of(table)
        self.more_quantities.offer([(quantity.name, _small(quantity.tip)) for quantity in self._others])
        if self.quantities[0] not in (plots.AMPLITUDE, plots.PHASE, *self._others):
            self.quantities = (plots.AMPLITUDE,)
        offered = plots.ways_of(table)
        if self._ways[self._over_channels] not in offered:
            self._ways[self._over_channels] = plots.FREQUENCY if plots.FREQUENCY in offered else plots.ANTENNA
        for way, button in zip(plots.WAYS, self.way_buttons):
            button.setVisible(way in offered)
        self.facts_label.setFullText(table.facts())
        self.show_opened(path)
        self.redraw()

    def _same_choice(self, before, what, number, called):
        """The place of what was chosen in the table ``before`` among those of the
        same kind of this one, by what it is ``called``; 0 if it is not there, or
        was not chosen: that table had one only."""
        if before is None or len(getattr(before, what)) < 2:
            return 0
        name = called(before, number)
        return next((at for at in range(len(getattr(self.table, what))) if called(self.table, at) == name), 0)

    def show_crossphase(self, path, crossphase):
        """What caltables.read_crossphase has read from ``path``."""
        self.table, self.crossphase = None, crossphase
        self.facts_label.setFullText(caltables.crossphase_facts(crossphase))
        self.show_opened(path)
        self.redraw()

    # ------------------------------------------------------- what is chosen
    def way(self):
        """The way that what is chosen is seen in."""
        return plots.only_way(self.quantities[0]) or self._ways[self._over_channels]

    def choice(self):
        way = self.way()
        windows = self.table.windows
        if not (way.all_windows and self._all_windows):
            windows = [windows[self._window]]
        together = way.times == "all" or way.times == "any" and self._all_times and len(self.table.times) > 1
        return plots.Choice(windows, None if together else self._solution, self.quantities, self.grid, self.page)

    def pages(self):
        """How many pages of antennas there are, in the way they are seen."""
        if self.table is None or not self.way().paged:
            return 1
        return -(-len(self.table.antennas) // self.grid**2)

    def _show_quantities(self, quantities):
        self.quantities = quantities
        self.redraw()

    def toggle_phase(self):
        """The phase, or the amplitude again."""
        self._show_quantities((plots.AMPLITUDE if self.quantities == (plots.PHASE,) else plots.PHASE,))

    def _show_way(self, way):
        if way in plots.ways_of(self.table) and plots.only_way(self.quantities[0]) is None:
            self._ways[self._over_channels] = way
            self.redraw()

    def _choose_window(self):
        chosen = self.window_combo.currentData()
        if chosen is None:
            self._all_windows = True
        else:
            self._window = chosen
            if self.way().all_windows:
                self._all_windows = False
        self.redraw()

    def _choose_time(self):
        chosen = self.time_combo.currentData()
        if chosen is None:
            self._all_times = True
        else:
            self._solution = chosen
            if self.way().times == "any":
                self._all_times = False
        self.redraw()

    # ---------------------------------------------------------- the antennas
    def show_page(self, page):
        if 0 <= page < self.pages() and page != self.page:
            self.page = page
            self.redraw()

    def _show_grid(self, grid):
        # (the same antenna stays in view, on the page that now holds it)
        first = self.page * self.grid**2
        if self._found is not None and first <= self._found < first + self.grid**2:
            first = self._found
        self.grid, self.page = grid, first // grid**2
        self.grid_combo.blockSignals(True)
        self.grid_combo.setCurrentIndex(GRIDS.index(grid))
        self.grid_combo.blockSignals(False)
        self.redraw()

    def show_alone(self, antenna):
        """One plot, of this ``antenna``."""
        self._grid_before, self.grid, self.page = self.grid, 1, 0
        self.page = antenna
        self.grid_combo.blockSignals(True)
        self.grid_combo.setCurrentIndex(0)
        self.grid_combo.blockSignals(False)
        self.redraw()

    def _ask_antenna(self):
        self.find_field.setFocus()
        self.find_field.selectAll()

    def _antennas_called(self, text):
        """The antennas with ``text`` in their name; one that is called just so, or
        has that number, first."""
        text, table = text.strip().lower(), self.table
        found = [at for at in range(len(table.antennas)) if text and text in table.antenna_label(at).lower()]
        return sorted(found, key=lambda at: text not in (str(table.antennas[at]), table.antenna_name(at).lower()))

    def _find(self, step=0):
        """Go to the antenna that is looked for, and mark it; of several, ``step``
        further than the one that is marked."""
        self._finding.stop()
        if self.table is None:
            return
        text = self.find_field.text()
        found = self._antennas_called(text)
        at = (found.index(self._found) + step) % len(found) if self._found in found and step else 0
        self._found = found[at] if found else None
        if text.strip() and len(found) != 1:
            self.say(f"{at + 1} of {len(found)} antennas with “{text.strip()}”" if found else f"No antenna with “{text.strip()}”")
        page = self.page if self._found is None else self._found // self.grid**2
        if self.way().paged and page != self.page:
            self.page = page
            self.redraw()
        else:
            self._mark()

    def _find_next(self, step=1):
        """Enter: what was typed, else the next one. With one only it is done."""
        self._find(0 if self._finding.isActive() else step)
        if self._found is not None and len(self._antennas_called(self.find_field.text())) == 1:
            self.give_keys_back()

    def _forget_find(self):
        self.find_field.blockSignals(True)
        self.find_field.clear()
        self.find_field.blockSignals(False)
        self._finding.stop()

    def _mark(self):
        alone = self.grid == 1 and self.way().paged  # (it is all there is to see)
        plots.mark_antenna(self.figure, None if alone else self._found, theme_manager.palette["accent"])
        self.canvas.draw_idle()

    def step_back(self):
        """What was done last to what is seen is undone: the mark of an antenna,
        its plot alone, then the zoom."""
        if self._found is not None or self.find_field.text():
            self.find_field.clear()
        elif self.grid == 1 and self._grid_before != 1 and self.table is not None and self.way().paged:
            self._show_grid(self._grid_before)
        else:
            self.plot.moves.show_whole()

    def eventFilter(self, watched, event):
        if watched is self.find_field and event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Escape:
                self.find_field.clear()
                self.give_keys_back()
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and event.modifiers() & Qt.ShiftModifier:
                self._find_next(-1)
                return True
        return super().eventFilter(watched, event)

    # -------------------------------------------------------------- drawing
    def redraw(self):
        """Everything as it is chosen."""
        if self.path is None:
            return
        self._show_choices()
        pages = self.pages()
        with busy(f"Drawing page {self.page + 1} of {pages}…" if pages > 1 else "Drawing the plots…", self.plot):
            self.plot.draw(self._draw)
            if self._found is not None and self.table is not None:
                self._mark()

    def _draw(self, figure, palette):
        if self.table is None:
            plots.crossphase(figure, self.crossphase, palette)
        else:
            self.way().draw(figure, self.table, self.choice(), palette)

    def _show_choices(self):
        """The controls, for what is chosen."""
        of_table = self.table is not None
        for widget in (self.tracks, self.choosers, self.pager, self.find_field):
            widget.setVisible(of_table)
        if not of_table:
            return
        way, table = self.way(), self.table
        others = [quantity for quantity in self._others if (quantity,) == self.quantities]
        at = {(plots.AMPLITUDE,): 0, (plots.PHASE,): 1, BOTH: 2}.get(self.quantities)
        _press(self.quantity_track, at)
        self.more_quantities.choose(self._others.index(others[0]) if others else -1)
        only = plots.only_way(self.quantities[0])
        _press(self.way_track, next(at for at, one in enumerate(plots.WAYS) if one.name == way.name))
        for number, (one, button) in enumerate(zip(plots.WAYS, self.way_buttons), 1):
            button.setEnabled(only is None or one.name == way.name)
            tip = f"{one.name} ({number}): {_small(one.tip)}"
            button.setToolTip(tip if button.isEnabled() else f"{self.quantities[0].name} is seen {way.name.lower()} only\n\n{tip}")

        each = [(window.label(), at) for at, window in enumerate(table.windows)]
        all_windows, all_times = way.all_windows and self._all_windows, way.times == "any" and self._all_times
        _fill(self.window_combo, way.all_windows, each, None if all_windows else self._window, table)
        times = [] if way.times == "all" else [(table.time_label(at) + table.which(at), at) for at in range(len(table.times))]
        _fill(self.time_combo, way.times == "any", times, None if all_times else self._solution, table)
        for label, combo in ((self.window_label, self.window_combo), (self.time_label, self.time_combo)):
            label.setVisible(combo.count() > 1)
            combo.setVisible(combo.count() > 1)
        self._place_choosers()

        count, pages = len(table.antennas), self.pages()
        self.page = min(self.page, pages - 1) if way.paged else self.page
        self.pager.setVisible(way.paged)
        together = f"All {count} antennas" if count > 1 else "1 antenna"
        self.page_label.setText(f"Page {self.page + 1} of {pages}" if pages > 1 else together)
        widest = f"Page {pages} of {pages}" if pages > 1 else ""  # (the arrow stays under the pointer)
        self.page_label.setMinimumWidth(self.page_label.fontMetrics().horizontalAdvance(widest) + SPACE_S if widest else 0)
        for button, can in (
            (self.first_button, self.page > 0), (self.prev_button, self.page > 0),
            (self.next_button, self.page + 1 < pages), (self.last_button, self.page + 1 < pages),
        ):
            button.setVisible(pages > 1)
            button.setEnabled(can)

    def _follow_view(self):
        """The buttons that zoom, for the view as it is."""
        drawn = self.plot.is_drawn()
        self.zoom_track.setEnabled(drawn)
        self.back_button.setEnabled(drawn and self.plot.moves.has_before())
        self.whole_button.setEnabled(drawn and not self.plot.moves.is_whole())

    def _say_pointed(self, words):
        """What is under the pointer, or how to move."""
        self._reading.stop()
        self._pointed = words
        if words:
            self.status_line.pointed.show_words([Word(*word) for word in words])
        else:
            self.status_line.pointed.show_line(HOW_TO_MOVE if self.path is not None else "")

    def _pointer_left(self):
        """What was under it can still be read, to write it down."""
        if self._pointed and not self._reading.isActive():
            self.status_line.pointed.show_words([Word(*word) for word in self._pointed], left=True)
            self._reading.start()

    # ------------------------------------------------------ with the picture
    def _show_menu(self, at, ax):
        menu = QMenu(self)
        antenna = getattr(ax, "antenna", None)
        if antenna is not None and self.grid > 1:
            menu.addAction(f"Show {self.table.antenna_label(antenna)} alone", lambda: self.show_alone(antenna))
        elif antenna is not None and self._grid_before != 1:
            menu.addAction(f"Show {self._grid_before ** 2} per page again\tEsc", lambda: self._show_grid(self._grid_before))
        menu.addSeparator()
        before = menu.addAction("The view before\tBackspace", self.plot.moves.go_back)
        before.setEnabled(self.plot.moves.has_before())
        whole = menu.addAction("Whole plot\tR", self.plot.moves.show_whole)
        whole.setEnabled(not self.plot.moves.is_whole())
        if ax is not None:
            menu.addAction("Axes and curves…", lambda: self.plot.moves.edit(ax))
        menu.addSeparator()
        menu.addAction("Copy picture\tCtrl+C", self.copy_picture)
        menu.addAction("Save figure…\tCtrl+S", self.save_figure)
        menu.exec_(self.canvas.mapToGlobal(at))
        menu.deleteLater()

    def copy_picture(self):
        """The plots as they are seen, on the clipboard."""
        if self.plot.is_drawn():
            QApplication.clipboard().setPixmap(self.canvas.grab())
            self.say("Copied the picture")

    def picture_name(self):
        """What the picture is called: after the table and what is shown of it."""
        name = os.path.basename(self.path)
        if self.table is None:
            return name
        shown = [quantity.name for quantity in self.quantities] + [self.way().name]
        if self.pages() > 1:
            shown.append(str(self.page + 1))
        words = " ".join(shown).lower().replace("−", "-").replace("δ", "delta")
        return f"{name}_{words.replace(' ', '_')}"

    def save_figure(self):
        """The plots as they are seen, in a file."""
        if not self.plot.is_drawn():
            return
        name = os.path.join(os.path.dirname(self.path), f"{self.picture_name()}.png")
        filters = ";;".join(f"{kind} (*{suffix})" for suffix, kind in PICTURES.items())
        path, _ = ask_save_path(self, "Save figure", name, filters, *PICTURES)
        if not path:
            return
        try:
            with whole_file(path) as unfinished:
                self.figure.savefig(unfinished, format=os.path.splitext(path)[1][1:].lower())
        except OSError as e:
            self.banner.say(f"The figure could not be saved: {e.strerror or e}", "error", ("Save elsewhere…", self.save_figure))
            return
        toast(self, "Figure saved", path=path)

    def show_keys(self):
        """The keys of this window, and what the marks in its plots mean."""
        ShortcutsDialog(KEYS, self, KEYS_NOTE).exec_()


def _small(tip):
    """``tip`` as it goes on after a colon."""
    return tip[:1].lower() + tip[1:]


def _press(track, at):
    """The button ``at`` of the ``track`` is the one that is on, None: none."""
    buttons = track.findChildren(QPushButton)
    group = buttons[0].group()
    group.setExclusive(False)
    for number, button in enumerate(buttons):
        button.setChecked(number == at)
    group.setExclusive(True)
    track.follow()


def _fill(combo, together, each, chosen, table):
    """``combo`` with ``each`` (text, number) of what the ``table`` has several of,
    after "All" if they can be shown ``together``, and the one that is ``chosen``
    by its number (None: all of them)."""
    together = together and len(each) > 1
    holds = (id(table), together, len(each))
    combo.blockSignals(True)
    if getattr(combo, "holds", None) != holds:
        combo.clear()
        for text, number in [("All", None)] * together + each:
            combo.addItem(text, number)
        combo.holds = holds
    combo.setCurrentIndex(0 if chosen is None else chosen + together)
    combo.blockSignals(False)


def _reason(error, is_table):
    """Why a file could not be read, and what could."""
    if is_table:
        said = str(error)
        return f"{said}{'' if said.endswith('.') else '.'} {caltables.SHOWN}"
    reason = "It could not be read as a NumPy file."
    if isinstance(error, caltables.NotShown):
        reason = str(error)
    elif getattr(error, "strerror", None):  # (the disk's, not NumPy's)
        reason = f"{error.strerror}."
    return f"{reason} {caltables.CROSSPHASE_SHOWN}"


def main():
    """The command viewcaltable."""
    from ..ui.app import create_app
    from ..ui.qt_exit import close_on_interrupt
    from ..utils.command_line import command

    parser = command("Calibration tables: bandpasses, crossphases and self-calibration gains")
    parser.add_argument("table", nargs="?", help="A calibration table or crossphase file to open")
    args = parser.parse_args()

    app = create_app(args.theme)

    window = VisualizationApp()
    if args.table:
        window.open_first(args.table)
    window.show()
    close_on_interrupt(window)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
