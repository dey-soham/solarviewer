"""
What every plot of the program has round it, whatever draws it: the buttons that zoom
and their keys, the menu of a click with the right button, "Save figure…", and at the
foot of the window what is under the pointer or, while that is elsewhere, how to move.

``PlotWindow`` is a window with all of that round one plot::

    class Flux(PlotWindow):
        def __init__(self, table):
            super().__init__("Flux", "flux")
            canvas = FigureCanvasQTAgg(figure)
            self.set_plot(canvas, PlotMoves(canvas))

        def words_at(self, ax, x, y):   # of a place on the plot, as status_line.Word has them
            return [("", "13:26:41", "UTC"), ("Flux", "2.1 × 10⁻⁶", "W/m²")]

        def save_figure(self):
            save_plot(self, OfPlot(...), "flux")

A window with more round its plots than that takes the parts one by one. What moves a
plot is called its moves: see plot_moves.PlotMoves for what they can do.
"""

from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QApplication, QMenu, QShortcut, QToolButton

from .icons import set_icon
from .messages import say
from .plot_moves import place_of
from .status_line import StatusLine, UnderPointer
from .widgets import segmented
from .work_window import ViewWindow

HOW_TO_MOVE = "Drag to move, scroll to zoom, double-click to go closer"
# The buttons: a name, the keys (the tooltip has the first), an icon, and what of the moves it is
ZOOMS = (
    ("The view before", ("Backspace",), "undo-2", "go_back"),
    ("Zoom out", ("-",), "zoom-out", "zoom_out"),
    ("Zoom in", ("+", "="), "zoom-in", "zoom_in"),
    ("Whole plot", ("R", "Home"), "maximize", "show_whole"),
)


def zoom_buttons(moves):
    """The four of them, on a track. The first and the last can be pressed while there
    is a view to go back to, and while the whole is not in view."""
    buttons = {}
    for name, keys, icon, does in ZOOMS:
        button = buttons[does] = QToolButton()
        set_icon(button, icon)
        button.setAccessibleName(name)
        button.setToolTip(f"{name} ({keys[0]})")
        button.clicked.connect(lambda _checked, does=does: getattr(moves, does)())

    def follow():
        buttons["go_back"].setEnabled(moves.has_before())
        buttons["show_whole"].setEnabled(not moves.is_whole())

    moves.changed.connect(follow)
    follow()
    return segmented(list(buttons.values()))


def zoom_keys(window, moves):
    """Their keys, all over the ``window``."""
    for _name, keys, _icon, does in ZOOMS:
        for key in keys:
            QShortcut(QKeySequence(key), window, getattr(moves, does))


def add_moves(menu, moves, ax=None):
    """What there is to do with the view, in the ``menu`` of a place on a plot: on
    ``ax`` of Matplotlib its limits, names and curves can be set, too."""
    before = menu.addAction("The view before\tBackspace", moves.go_back)
    before.setEnabled(moves.has_before())
    whole = menu.addAction("Whole plot\tR", moves.show_whole)
    whole.setEnabled(not moves.is_whole())
    if ax is not None:
        menu.addAction("Axes and curves…", lambda: moves.edit(ax))


class PlotWindow(ViewWindow):
    """See the module."""

    figure_tip = "as it is in view, for a paper, a slide or the web"

    def __init__(self, title, remembers, parent=None, size=(1200, 640)):
        super().__init__(title, remembers, parent, size)
        self.status_line = StatusLine()
        self.setStatusBar(self.status_line)
        self.pointed = UnderPointer(self.status_line, HOW_TO_MOVE)
        self.canvas = self.moves = None

    def set_plot(self, canvas, moves):
        """``canvas`` fills the window, and ``moves`` moves what it shows."""
        self.canvas, self.moves = canvas, moves
        self.add_step(zoom_buttons(moves))
        save = self.add_step("Save figure…", self.save_figure, main=True)
        save.setToolTip(f"Save figure (Ctrl+S): {self.figure_tip}")
        self.set_view(canvas)
        canvas.setFocus()  # (it takes the arrow keys)
        zoom_keys(self, moves)
        for keys, slot in (("Ctrl+S", self.save_figure), ("Ctrl+C", self.copy_picture)):
            QShortcut(QKeySequence(keys), self, slot)
        moves.menuRequested.connect(self._show_menu)

    def read_figure(self):
        """Have ``words_at`` say what is under the pointer, on a canvas of Matplotlib."""
        self.canvas.mpl_connect("motion_notify_event", self._read)
        self.canvas.mpl_connect("figure_leave_event", lambda _event: self.pointed.leave())

    def _read(self, event):
        words = self.words_at(event.inaxes, *place_of(event)) if event.inaxes is not None else ()
        if words:
            self.pointed.say(words)
        else:
            self.pointed.leave()

    def _show_menu(self, at, ax):
        menu = QMenu(self)
        self.fill_menu(menu, ax)
        menu.exec_(self.canvas.mapToGlobal(at))
        menu.deleteLater()

    def fill_menu(self, menu, _ax):
        add_moves(menu, self.moves)
        self.add_files(menu)

    def add_files(self, menu):
        menu.addSeparator()
        menu.addAction("Copy picture\tCtrl+C", self.copy_picture)
        menu.addAction("Save figure…\tCtrl+S", self.save_figure)

    def copy_picture(self):
        """The plot as it is seen, on the clipboard."""
        QApplication.clipboard().setPixmap(self.canvas.grab())
        say(self, "Copied the picture")

    # -------------------------------------------------------- for the subclasses
    def words_at(self, ax, x, y):
        """What there is to say of a place on ``ax``, a tuple as of a Word for each thing."""
        raise NotImplementedError

    def save_figure(self):
        raise NotImplementedError
