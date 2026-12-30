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

One whose numbers can be saved says so in ``numbers_tip``, and has ``save_numbers`` and
``copy_numbers``.

A window with more round its plots than that takes the parts one by one. What moves a
plot is called its moves: see plot_moves.PlotMoves for what they can do. ``MovesOnTop`` are
those of the one plot of several that is on top.
"""

from PyQt5.QtCore import QObject, QPoint, pyqtSignal
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QHBoxLayout, QMenu, QShortcut, QToolButton, QWidget

from .icons import set_icon
from .messages import copy_picture
from .plot_moves import KEY_PAN_FRACTION, place_of
from .status_line import UnderPointer
from .styles import CONTROL_HEIGHT
from .work_window import ViewWindow

HOW_TO_MOVE = "Drag to move, scroll to zoom, double-click to go closer"
HOW_TO_TAKE = "Drag over a part to see only that, scroll to zoom, double-click to go closer"
# The ways to another view: a name, the keys (a tooltip has the first), the icon of its
# button if it has one, and what of the moves it is
ZOOMS = (
    ("The view before", ("Backspace",), "undo-2", "go_back"),
    ("The view after", ("Shift+Backspace",), "", "go_forward"),
    ("Zoom out", ("-",), "zoom-out", "zoom_out"),
    ("Zoom in", ("+", "="), "zoom-in", "zoom_in"),
    ("Whole plot", ("R", "Home"), "maximize", "show_whole"),
)
ZOOM_KEYS = {QKeySequence(key)[0]: does for _name, keys, _icon, does in ZOOMS for key in keys}


class MovesOnTop(QObject):
    """For the buttons, the keys and the menu of a window with several plots: ``on_top()`` is
    what moves the one that is on top now, one of ``every``. A turn to another plot is told
    by ``changed.emit()``."""

    changed = pyqtSignal()
    rested = pyqtSignal()
    menuRequested = pyqtSignal(QPoint, object)

    def __init__(self, every, on_top, parent):
        super().__init__(parent)
        self._on_top = on_top
        for moves in every:
            for signal in ("changed", "rested", "menuRequested"):
                getattr(moves, signal).connect(getattr(self, signal))

    def __getattr__(self, name):
        return getattr(self._on_top(), name)


def how_to_go_about(moves):
    """What can be done with the mouse, of a plot that ``moves`` (AxisMoves) move."""
    return HOW_TO_TAKE if moves.is_whole() else HOW_TO_MOVE


def zoom_buttons(moves):
    """The four of them side by side, on no track: that would say "one of these". The first
    and the last can be pressed while there is a view to go back to, and while the whole is
    not in view."""
    group, buttons = QWidget(), {}
    row = QHBoxLayout(group)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(0)
    for name, keys, icon, does in ZOOMS:
        if not icon:
            continue
        button = buttons[does] = QToolButton()
        button.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
        set_icon(button, icon)
        button.setAccessibleName(name)
        button.setToolTip(f"{name} ({keys[0]})")
        button.clicked.connect(lambda _checked, does=does: getattr(moves, does)())
        row.addWidget(button)

    def follow():
        buttons["go_back"].setEnabled(moves.has_before())
        buttons["show_whole"].setEnabled(not moves.is_whole())

    moves.changed.connect(follow)
    follow()
    return group


def zoom_keys(window, moves, but=()):
    """Their keys, all over the ``window``, ``but`` those that do something else there."""
    for _name, keys, _icon, does in ZOOMS:
        for key in keys:
            if key not in but:
                QShortcut(QKeySequence(key), window, lambda does=does: getattr(moves, does)())


def add_moves(menu, moves, ax=None, keys=True, whole="Whole plot"):
    """What there is to do with the view, in the ``menu`` of a place on a plot: on
    ``ax`` of Matplotlib its limits, names and curves can be set, too. ``keys``: whether
    the plot has a window of its own, whose keys they are; ``whole``: what all of it is called."""
    before = menu.addAction("The view before" + "\tBackspace" * keys, moves.go_back)
    before.setEnabled(moves.has_before())
    if moves.has_after():
        menu.addAction("The view after" + "\tShift+Backspace" * keys, moves.go_forward)
    all_of_it = menu.addAction(whole + "\tR" * keys, moves.show_whole)
    all_of_it.setEnabled(not moves.is_whole())
    if ax is not None:
        menu.addAction(f"Axes and {'colours' if ax.images else 'curves'}…", lambda: moves.edit(ax))


def add_files(menu, copy_picture, save_figure, copy_numbers=None, save_numbers=None, keys=True):
    """What can be taken along of a plot, in its ``menu``."""
    menu.addSeparator()
    if copy_numbers is not None:
        menu.addAction("Copy numbers" + "\tCtrl+C" * keys, copy_numbers)
    menu.addAction("Copy picture" + "\tCtrl+C" * (keys and copy_numbers is None), copy_picture)
    if save_numbers is not None:
        menu.addAction("Save numbers…", save_numbers)
    menu.addAction("Save figure…" + "\tCtrl+S" * keys, save_figure)


class PlotWindow(ViewWindow):
    """See the module."""

    figure_tip = "as it is in view, for a paper, a slide or the web"
    numbers_tip = ""  # which numbers can be saved, if any can
    edits = False  # whether its axes and curves can be set in Matplotlib's form

    def __init__(self, title, remembers, parent=None, size=(1200, 640)):
        super().__init__(title, remembers, parent, size)
        self.add_status_line()
        self.pointed = UnderPointer(self.status_line, HOW_TO_MOVE)
        self.canvas = self.moves = None

    def set_plot(self, canvas, moves, view=None):
        """``canvas`` fills the window, or stands in the ``view`` that does, and ``moves`` moves
        what it shows."""
        self.canvas, self.moves = canvas, moves
        zooms = self.add_step(zoom_buttons(moves))
        self.head.spare(*zooms.findChildren(QToolButton)[1:3])  # (out and in: the wheel does that, and the keys)
        if self.numbers_tip:
            self.add_step("Save numbers…", self.save_numbers, icon="table").setToolTip(self.numbers_tip)
        save = self.add_step("Save figure…", self.save_figure, icon="save")
        save.setToolTip(f"Save figure (Ctrl+S): {self.figure_tip}")
        self.set_view(canvas if view is None else view)
        canvas.setFocus()  # (it takes the arrow keys)
        zoom_keys(self, moves)
        copy = self.copy_numbers if self.numbers_tip else self.copy_picture
        for keys, slot in (("Ctrl+S", self.save_figure), ("Ctrl+C", copy)):
            QShortcut(QKeySequence(keys), self, slot)
        moves.menuRequested.connect(self._show_menu)

    def go_along(self, *plots):
        """These are gone along on one axis (plot_moves.AxisMoves), with the keys Left and Right
        too, and say with ``pointed`` themselves what is under the pointer. Esc leaves."""
        for plot in plots:
            plot.pointed.connect(self.pointed.follow)
        self.moves.changed.connect(lambda: self.pointed.explain(how_to_go_about(self.moves)))
        for key, slot in (
            ("Left", lambda: self.moves.move(-KEY_PAN_FRACTION)), ("Right", lambda: self.moves.move(KEY_PAN_FRACTION)),
            ("Esc", self.escape),
        ):
            QShortcut(QKeySequence(key), self, slot)

    def escape(self):
        """Give up a drag, else leave."""
        if not self.moves.cancel():
            self.close()

    def read_figure(self):
        """Have ``words_at`` say what is under the pointer, on a canvas of Matplotlib."""
        self.canvas.mpl_connect("motion_notify_event", self._read)
        self.canvas.mpl_connect("figure_leave_event", lambda _event: self.pointed.leave())

    def _read(self, event):
        self.pointed.follow(self.words_at(event.inaxes, *place_of(event)) if event.inaxes is not None else ())

    def _show_menu(self, at, of):
        """``of``: the axes under the pointer, on a canvas of Matplotlib; or the widget that
        ``at`` is on."""
        menu = QMenu(self)
        add_moves(menu, self.moves, of if self.edits else None)
        numbers = (self.copy_numbers, self.save_numbers) if self.numbers_tip else ()
        add_files(menu, self.copy_picture, self.save_figure, *numbers)
        menu.exec_((of if isinstance(of, QWidget) else self.canvas).mapToGlobal(at))
        menu.deleteLater()

    def copy_picture(self):
        """The plot as it is seen, on the clipboard."""
        copy_picture(self, self.canvas.grab())

    # -------------------------------------------------------- for the subclasses
    def words_at(self, ax, x, y):
        """What there is to say of a place on ``ax``, a tuple as of a Word for each thing."""
        raise NotImplementedError

    def save_figure(self):
        raise NotImplementedError

    def save_numbers(self):
        raise NotImplementedError

    def copy_numbers(self):
        raise NotImplementedError
