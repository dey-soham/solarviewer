"""
The window Save figure…: how large a figure is to be, how it is to look and in
which kind of file, with the file itself as the preview.

It is one window for every figure. What the figure is of, what is chosen for it
and what draws it is a ``Subject``: that of images, and what they have to be asked
besides, is in dialogs/export_figure.py. A plot of any window is an ``OfPlot``, if
Matplotlib draws it on the screen as well, and this is all that it takes::

    save_plot(self, OfPlot("bp.bcal · Amplitude over time", self.figure, draw), "bp.bcal_amplitude")

or, where the screen is painted by other means, ``Drawn``, which draws it for the file.

Nothing here loads CASA: the windows that are programs of their own have it too.
"""

import json
import os
import time
import warnings
from dataclasses import asdict, dataclass, field, fields

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from PyQt5.QtCore import QMimeData, QPointF, QRectF, QSettings, QSize, QSizeF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from ..processing.figure_colours import colour_figure, figure_palette, look
from ..processing.figure_files import ALSO, INCH, KINDS, MOST_PIXELS, OF_PIXELS, NoRoom, Page, kind_of
from ..processing.figure_names import break_titles
from ..ui.activity import begin_activity
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import busy, is_busy
from ..ui.controls import show_state
from ..ui.messages import NOT_SAVED, toast
from ..ui.saving import ELSEWHERE, ask_save_path, could_not_save
from ..ui.styles import (
    FONT_CAPTION,
    RADIUS_LG,
    SPACE_L,
    SPACE_S,
    SPACE_XS,
    palette_for,
    theme_manager,
    themed,
)
from ..ui.widgets import DecimalSpinBox, segmented
from ..ui.work_window import Rows, WorkWindow
from ..utils.reasons import because
from ..utils.whole_files import whole_file

DRAWING = "Drawing the figure…"
ON_SCREEN, OTHER = "screen", "other"
# Sizes: (name, width, height, text). In mm (0: as large as on the screen, as
# tall as needed) and points (0: as on the screen)
SIZES = {
    ON_SCREEN: ("As on screen", 0, 0, 0),
    "column": ("Paper, one column", 88, 0, 8),
    "page": ("Paper, two columns", 180, 0, 9),
    "slide": ("Slide, 16:9", 338.7, 190.5, 18),
    OTHER: ("Other size", None, None, None),
}
PAPERS = ("column", "page")
# Their cards: (what is under the drawing, what it is good for)
CARDS = {
    "column": ("1 column", "For a paper, as wide as one of its two columns: 88 mm, with text of 8 pt"),
    "page": ("2 columns", "For a paper, over both of its columns: 180 mm, with text of 9 pt"),
    "slide": ("Slide", "For a slide of 16:9, all of it, with text of 18 pt"),
    ON_SCREEN: ("Screen", "As large as on the screen, with the text it has there"),
}
RESOLUTIONS = (150, 300, 600)
MIME = {"PDF": "application/pdf", "SVG": "image/svg+xml"}

PAUSE_MS = 150  # before the preview follows a choice
AT_ONCE_S = 0.03  # it is drawn for so long, and the window answers in between
TYPING_MS = 500  # and what is typed
CHEQUERS = 8  # px, of what shows through a transparent ground

# In inches, with the text as on the screen. Where nobody chose a height, a plot is so
# tall at least, those over each other together so tall, and a map
CURVES_TALL, COLUMN_TALL, MAP_TALL = 0.55, 1.6, 1.2
TOO_SMALL = 0.15  # with less there is nothing to see in a plot


@dataclass
class Choices:
    """What was chosen in the window; kept for the next time."""

    size: str = ON_SCREEN
    width: float = 0.0  # mm, of OTHER
    height: float = 0.0
    text: dict = field(default_factory=dict)  # size -> points, where it was changed
    dark: bool = True
    transparent: bool = False
    shown: dict = field(default_factory=dict)  # what can be left out -> whether it is there
    kind: str = "PNG"
    dpi: int = 300

    @classmethod
    def last(cls, setting, **first):
        """Those of the last time, kept as ``setting``; the first time, what is
        on the screen, but for the ``first`` ones."""
        first = {"dark": theme_manager.is_dark, **first}
        choices, shown = cls(**first), cls(**first).shown
        try:
            kept = json.loads(QSettings("SolarViewer", "SolarViewer").value(setting, "{}"))
            for one in fields(cls):
                if type(kept.get(one.name)) is type(getattr(choices, one.name)):
                    setattr(choices, one.name, kept[one.name])
        except (TypeError, ValueError, AttributeError):
            pass  # (written by another version)
        choices.shown = {name: bool(choices.shown.get(name, on)) for name, on in shown.items()}
        if choices.size not in SIZES or choices.kind not in KINDS or choices.dpi not in RESOLUTIONS:
            return cls(**first)
        return choices

    def keep(self, setting):
        QSettings("SolarViewer", "SolarViewer").setValue(setting, json.dumps(asdict(self)))


def one_of(options, chosen, change):
    """Buttons side by side of which one is down: ``options`` [(value, text,
    tooltip)], of which ``chosen`` is; ``change(value)`` follows a click.
    Returns (their widget, value -> button)."""
    group, buttons = QButtonGroup(), {}
    for value, text, tip in options:
        button = buttons[value] = QPushButton(text)
        button.setCheckable(True)
        button.setAutoDefault(False)
        button.setToolTip(tip)
        button.setChecked(value == chosen)
        button.clicked.connect(lambda _=False, value=value: change(value))
        group.addButton(button)
    row = segmented(list(buttons.values()), stretch=True)
    group.setParent(row)
    return row, buttons


class Form(QWidget):
    """Rows of settings that come and go together."""

    def __init__(self):
        super().__init__()
        self.rows = Rows()
        self.setLayout(self.rows)


class Subject:
    """What a figure is of, what is chosen for it and what draws it: ``choices``,
    kept as ``setting``, the ``sizes`` that are offered, and what of it can be left
    out, as it ``shows`` it: (its key, its name, what that is)."""

    setting, sizes, shows = "", tuple(CARDS), ()
    choices = None
    sharp = "text and lines"  # what is so at any size in a PDF
    # What a width and a height are that nobody chose
    auto = "Automatic: as wide as on the screen", "Automatic: as tall as it is on the screen for its width, or as it needs to be"

    def sides(self):
        """The width and height chosen, in mm; 0 where they follow."""
        _name, width, height, _text = SIZES[self.choices.size]
        return (self.choices.width, self.choices.height) if width is None else (width, height)

    def text(self):
        """The size of the text, in points."""
        return self.choices.text.get(self.choices.size) or SIZES[self.choices.size][3] or self.text_on_screen()

    def text_on_screen(self):
        raise NotImplementedError

    def subject(self):
        """What the window works on, in one line."""
        raise NotImplementedError

    def page_in_steps(self):
        """A generator that draws the figure as chosen, bit by bit in the look
        that is, and returns its Page. Raises NoRoom."""
        raise NotImplementedError

    def there(self):
        """The keys of what it ``shows`` that there is to see now."""
        return [key for key, _name, _tip in self.shows]

    def tip(self, shown):
        return next(tip for key, _name, tip in self.shows if key == shown)

    def picture(self):
        """What of it is a picture in a PDF too, "" if nothing is."""
        return ""

    def no_pixels(self, kind):
        """Why there is no resolution to choose for a file of that ``kind``."""
        return f"A figure in {kind} has no pixels"

    def no_room(self):
        """What the text leaves no room for, and what to do then."""
        return "the image", "Choose a larger size, or smaller text."


class OfPlot(Subject):
    """A plot, which ``what`` names, as it is seen in ``figure`` on the screen.
    ``draw(figure, palette)`` draws the same into another one, with the same text
    and in the colours of ``palette``, which are called as those of a theme.
    ``fewer`` is what one may do there for its plots to have more room."""

    setting, shows = "plot_export", (("title", "Title", "What the plot shows, written over it"),)

    def __init__(self, what, figure, draw, fewer=""):
        self._what, self._seen, self._draw, self._fewer = what, figure, draw, fewer
        grids = [grid for ax in figure.axes if (grid := ax.get_gridspec()) is not None]
        self._rows = max((grid.nrows for grid in grids), default=1)  # of plots, over each other
        self._picture = any(ax.images for ax in figure.axes)
        self.choices = Choices.last(self.setting, shown={"title": True})

    def text_on_screen(self):
        return FONT_CAPTION

    def subject(self):
        return self._what

    def picture(self):
        return "the picture" if self._picture else ""

    def no_room(self):
        what, instead = super().no_room()
        if self._fewer:
            instead = f"Choose a larger size, smaller text, or {self._fewer}."
        return "the plots" if len(self._seen.axes) > 1 else "the plot", instead

    def page_in_steps(self):
        (width, height), dark = self.sides(), self.choices.dark
        scale, seen = self.text() / self.text_on_screen(), self._seen.get_size_inches()
        wide = width / INCH / scale or seen[0]
        tall = height / INCH / scale or wide * seen[1] / seen[0]
        layout = self._seen.get_layout_engine()
        # (at 100 dpi Matplotlib's words are up to 2% narrower than they are written)
        figure = Figure((wide, tall), dpi=300, layout=type(layout)(**layout.get()) if layout else None)
        FigureCanvasAgg(figure)
        self._draw(figure, _named_as_in_a_theme(dark))
        colour_figure(figure, dark)
        if not self.choices.shown["title"] and figure._suptitle is not None:
            figure._suptitle.set_text(" " if figure.legends else "")  # (what stands at its right keeps the line)
        enough = MAP_TALL if self._picture else max(CURVES_TALL, COLUMN_TALL / self._rows)
        yield from _laid_out(figure, enough if width and not height else 0, self._rows)
        return Page(figure, scale, dark)


class Drawn(Subject):
    """A plot that the widget ``plot`` shows on the screen, and that ``draw`` puts on an
    empty figure for its file. The first time that is on white and as wide as a page of
    a paper, as SolarViewer 1.4 has written every one. ``what`` names it in the window,
    ``title`` in the file."""

    shape = 9, 5  # its width to its height, until a height is chosen or it is to be as on the screen
    drawn_text = 10  # points, the size of the text as it is drawn
    called = "the plot"  # what the text may leave no room for
    auto = "Automatic: as wide as on the screen", "Automatic: as on the screen, or on paper as tall as suits its width"

    def __init__(self, plot, what="", title=""):
        self._plot, self._what, self._title = plot, what, title
        shown = {key: True for key, _name, _tip in self.shows}
        self.choices = Choices.last(self.setting, size="page", dark=False, shown=shown)

    def draw(self, figure, dark, **shown):
        """On the empty ``figure``, black on white or in the ``dark`` look, with those of
        the things that can be left out which are ``shown``."""
        raise NotImplementedError

    def title(self):
        return self._title

    def subject(self):
        return self._what

    def no_room(self):
        return self.called, super().no_room()[1]

    def text_on_screen(self):
        return FONT_CAPTION

    def page_in_steps(self):
        (width, height), dark, plot = self.sides(), self.choices.dark, self._plot
        scale = self.text() / self.drawn_text
        wide = width / INCH or plot.width() / plot.logicalDpiX()
        across, up = (plot.width(), plot.height()) if self.choices.size == ON_SCREEN else self.shape
        tall = height / INCH or wide * up / across
        figure = Figure((wide / scale, tall / scale), dpi=300, layout="constrained")
        FigureCanvasAgg(figure)
        self.draw(figure, dark, **self.choices.shown)
        if height:  # (a drawing with much to say makes itself taller, but not than somebody chose)
            figure.set_figheight(tall / scale)
        yield from _laid_out(figure, 0 if height else MAP_TALL if self.picture() else COLUMN_TALL)
        return Page(figure, scale, dark, self.title())


def _laid_out(figure, enough=0, rows=1):
    """Lay out the ``figure`` for its page, bit by bit. It is made taller until its lowest
    plot, of so many ``rows`` over each other, is as tall as is ``enough``. Raises NoRoom."""
    for _ in range(4):  # (of a page with no room at all it is not known how much is missing)
        yield
        narrowest, lowest = lay_out(figure)
        if lowest >= enough:
            break
        figure.set_figheight(figure.get_figheight() + (enough + 0.01 - lowest) * rows)
    if min(narrowest, lowest) < TOO_SMALL:
        raise NoRoom
    figure.set_layout_engine("none")  # (it is laid out once, for all resolutions)


def lay_out(figure):
    """Place the plots of ``figure``. Returns how wide the narrowest and how tall the
    lowest of them is, in inches, both 0 if there is no room for them."""
    layout = figure.get_layout_engine()
    for ax in figure.axes:  # (the name of an axis may be longer than a low plot, and no page is wider for it)
        ax.xaxis.label.set_wrap(True)
        ax.yaxis.label.set_wrap(True)
    with warnings.catch_warnings(record=True) as said:
        warnings.simplefilter("always")
        if layout is not None:
            layout.execute(figure)
            if break_titles(figure):
                layout.execute(figure)
    # (Matplotlib's own warns of it; one of ours, pipeline/caltable_plots.PlotLayout, knows it)
    if getattr(layout, "collapsed", False) or any("collapsed" in str(one.message) for one in said):
        return 0, 0
    return np.min([ax.bbox.size / figure.dpi for ax in figure.axes if ax.get_visible()], axis=0)


def _named_as_in_a_theme(dark):
    """The colours of figures with that look, by the names that those of a window
    have: there it is all on one ground, and written in one ink."""
    colours = figure_palette(dark)
    ground, ink = colours["plot_bg"], colours["plot_text"]
    return {
        **colours,
        **dict.fromkeys(("window", "surface", "canvas"), ground),
        **dict.fromkeys(("text", "text_2", "text_3"), ink),
        "edge": colours["border"],
        "line": colours["plot_grid"],
    }


def save_plot(parent, of, name):
    """The window for the plot ``of`` (an OfPlot, or one that is Drawn), over ``parent``. Its file has
    the ``name`` at first, a path without its ending."""
    window = FigureWindow(parent, of, lambda window: _written(window, name))
    window.exec_()
    window.deleteLater()


def _written(window, name):
    """Write the figure of ``window`` where the user says. Whether it is."""
    kinds = sorted(KINDS, key=lambda kind: kind != window.choices.kind)
    endings = [ending for kind in kinds for ending in KINDS[kind]] + [ending for ends in ALSO.values() for ending in ends]
    path, _ = ask_save_path(
        window, "Save figure", name + endings[0], ";;".join(f"{kind} files (*{KINDS[kind][0]})" for kind in kinds), *endings
    )
    if not path:
        return False
    try:
        with whole_file(path) as unfinished:
            write_page(window, path, unfinished)
    except Cancelled:
        window.stopped(NOT_SAVED)
        return False
    except (OSError, ValueError) as e:
        window.fail(because(*could_not_save(path, e)), (ELSEWHERE, window.go))
        return False
    toast(window.parent(), "Figure saved", path=path)
    return True


def write_page(window, path, file):
    """Write the figure of the FigureWindow ``window`` to ``file``, as the kind of file
    that ``path`` is. To pack a large image takes seconds: Stop raises Cancelled."""
    choices, saving = window.choices, f"Saving {os.path.basename(path)}…"
    with busy(saving, window):
        pack = window.page.drawn(kind_of(path), choices.dpi, choices.transparent)
    data = run_in_thread(window, saving, pack)
    with open(file, "wb") as whole:  # (not on the thread: stopped, it would still write it)
        whole.write(data)


class FigureWindow(WorkWindow):
    """Choose how the figure of ``of`` (a Subject) is to look, and save or copy
    it. ``save(window)`` asks for the file and writes ``window.page``; the window
    closes once it returns True."""

    def __init__(self, parent, of, save):
        super().__init__(parent, "Save figure", "Save…", remembers="figure")
        self.of, self._save = of, save
        self.page = None  # the figure drawn as chosen
        self._no_room = False  # (for what is in it, in the size chosen: then there is none)
        self._out_of_date = True  # whether it is another than is chosen now
        self._before_paper = None  # the look and the file before a paper's size was chosen
        self._steps = self._activity = None  # what draws it, or its pixels: see _go_on
        self._page_timer, self._pixels_timer, self._steps_timer = QTimer(self), QTimer(self), QTimer(self)
        for timer, draw in (
            (self._page_timer, self._draw_page), (self._pixels_timer, self._draw_pixels), (self._steps_timer, self._go_on)
        ):
            timer.setSingleShot(True)
            timer.timeout.connect(draw)

        self.preview = FigurePreview()
        self.preview.resized.connect(self._draw_pixels_soon)
        self.set_result(self.preview)
        self.buttons = {"Save…": self.main_button, "Cancel": self.cancel_button}
        self.buttons["Copy"] = self.add_action("Copy", self.copy)
        self.size_label = self.foot.will
        self._add_settings()
        self._show_choices()
        self._draw_page_soon(0)

    @property
    def choices(self):
        return self.of.choices

    # ------------------------------------------------------------ the choices
    def _add_settings(self):
        self._add_size()
        self._add_look()
        self._add_file()
        self._add_measures()
        self._add_shown()

    def _add_size(self):
        cards, row = QWidget(), QHBoxLayout()
        cards.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_XS)
        self._sizes = QButtonGroup(self)
        self.size_buttons = {}
        for size, (name, tip) in CARDS.items():
            card = self.size_buttons[size] = SizeCard(size, name)
            card.setToolTip(tip)
            card.clicked.connect(lambda _=False, size=size: self._choose_size(size))
            self._sizes.addButton(card)
            row.addWidget(card)
        self.add_row("Size", cards, wide=True)

    def _add_look(self):
        row, self.look_buttons = one_of(
            (
                (False, "Paper", "Black on white"),
                (True, "Screen", "Light on dark, for a slide or a screen"),
            ),
            None,
            lambda dark: self._choose("dark", dark),
        )
        self.add_row("Look", row)

    def _add_file(self):
        tips = {
            "PDF": f"For a paper: {self.of.sharp} are sharp at any size",
            "PNG": "A picture for a slide, a mail or a web page",
            "SVG": f"To go on with in a drawing program: {self.of.sharp} are sharp at any size",
            "TIFF": "A picture, as some journals ask for",
        }
        row, self.kind_buttons = one_of([(kind, kind, tips[kind]) for kind in KINDS], None, self._choose_kind)
        self.add_row("File type", row)

    def _add_measures(self):
        self.measures = self.add_block("Size and resolution", "size")
        self.width_spin = SideSpinBox(lambda: self.page and self.page.width * INCH)
        self.height_spin = SideSpinBox(lambda: self.page and self.page.height * INCH)
        self.text_spin = DecimalSpinBox()
        for spin, name, tip in zip((self.width_spin, self.height_spin), ("Width", "Height"), self.of.auto):
            spin.setToolTip(tip)
            spin.valueChanged.connect(self._sides_typed)
            self.measures.add_row(name, spin)
        self.text_spin.setRange(4, 72)
        self.text_spin.setDecimals(1)
        self.text_spin.setSingleStep(0.5)
        self.text_spin.setSuffix(" pt")
        self.text_spin.setToolTip("The size of the names of the axes; all other text, and the lines, go with it")
        self.text_spin.valueChanged.connect(self._text_typed)
        self.measures.add_row("Text", self.text_spin)
        self.dpi_combo = QComboBox()
        for dpi in RESOLUTIONS:
            self.dpi_combo.addItem(f"{dpi} dpi", dpi)
        self.dpi_combo.activated.connect(lambda _index: self._choose_dpi(self.dpi_combo.currentData()))
        self.measures.add_row("Resolution", self.dpi_combo)

    def _add_shown(self):
        self.shown_block = self.add_block("What is shown", "shown")
        self.shown_boxes = {}
        self._shown_grid = QGridLayout()
        self._shown_grid.setSpacing(SPACE_S)
        for key, name, _tip in self.of.shows:
            box = self.shown_boxes[key] = QCheckBox(name, self.shown_block)
            box.toggled.connect(lambda on, key=key: self._choose_shown(key, on))
        self.shown_block.body.addLayout(self._shown_grid)
        self.not_there = QLabel()
        self.not_there.setObjectName("Caption")
        self.not_there.setWordWrap(True)
        self.shown_block.body.addWidget(self.not_there)
        self.transparent_box = QCheckBox("Transparent background")
        self.transparent_box.setToolTip("Nothing behind the text and the blank pixels: for a ground of another colour")
        self.transparent_box.toggled.connect(self._choose_transparent)
        self.shown_block.body.addWidget(self.transparent_box)

    def _show_choices(self):
        """Every control as what is chosen has it."""
        self._offer_shown()
        for control, on in (
            (self.look_buttons[self.choices.dark], True),
            (self.kind_buttons[self.choices.kind], True),
            (self.transparent_box, self.choices.transparent),
            *((box, self.choices.shown[key]) for key, box in self.shown_boxes.items()),
        ):
            show_state(control, on)
        self.dpi_combo.setCurrentIndex(self.dpi_combo.findData(self.choices.dpi))
        for size, card in self.size_buttons.items():
            card.setVisible(size in self.of.sizes)
        self._show_size()
        self._follow_subject()

    def _choose(self, name, value, pause=PAUSE_MS):
        """Another choice that the figure is drawn anew for."""
        setattr(self.choices, name, value)
        self._draw_page_soon(pause)

    def _choose_size(self, size):
        paper = size in PAPERS
        if paper and self.choices.size not in PAPERS:
            # A figure for a paper is black on white, and sharp at any size:
            # both can be changed, and are as they were if it is for no paper
            self._before_paper = self.choices.dark, self.choices.kind
            self.choices.dark, self.choices.kind = False, "PDF"
        elif not paper and self._before_paper is not None:
            (self.choices.dark, self.choices.kind), self._before_paper = self._before_paper, None
        self._choose("size", size)
        self._show_choices()

    def _sides_typed(self):
        width, height = self.width_spin.value(), self.height_spin.value()
        if (width, height) != self.of.sides():
            if self.choices.size != OTHER:
                self.choices.text[OTHER] = self.of.text()
            self.choices.width, self.choices.height = width, height
            self._choose("size", OTHER, TYPING_MS)
            self._show_size()

    def _text_typed(self, points):
        self.choices.text[self.choices.size] = points
        self._draw_page_soon(TYPING_MS)
        self._show_size()

    def _choose_transparent(self, on):
        self.choices.transparent = on
        self._say_shown()
        self._draw_pixels_soon()

    def _choose_shown(self, key, on):
        self._choose("shown", {**self.choices.shown, key: on})
        self._say_shown()

    def _choose_kind(self, kind):
        self.choices.kind = kind
        self._follow_kind()

    def _choose_dpi(self, dpi):
        self.choices.dpi = dpi
        self._follow_kind()

    # ----------------------------------------------- what the choices come to
    def _show_size(self):
        """The cards and the fields show the size chosen."""
        self._sizes.setExclusive(False)  # (none is down for a size that was typed)
        for size, card in self.size_buttons.items():
            card.setChecked(size == self.choices.size)
        self._sizes.setExclusive(True)
        for spin, value in zip((self.width_spin, self.height_spin, self.text_spin), (*self.of.sides(), self.of.text())):
            if spin.value() != value:  # (not one that is being typed in: it would lose the point just typed)
                spin.blockSignals(True)
                spin.setValue(value)
                spin.blockSignals(False)
        self._follow_kind()

    def _follow_subject(self):
        """What the figure is of now, in the head."""
        self.set_subject(self.of.subject())

    def _offer_shown(self):
        """What there is to see now can be left out."""
        there, missing = self.of.there(), []
        for box in self.shown_boxes.values():
            self._shown_grid.removeWidget(box)
        for key, name, _tip in self.of.shows:
            box = self.shown_boxes[key]
            box.setEnabled(key in there)
            box.setVisible(key in there)
            box.setToolTip(self.of.tip(key))
            if key in there:
                place = there.index(key)
                self._shown_grid.addWidget(box, place // 2, place % 2)
            else:
                missing.append(name.lower())
        self.not_there.setText(f"Not on the picture now: {', '.join(missing)}" if missing else "")
        self.not_there.setVisible(bool(missing))
        self._say_shown()

    def _say_shown(self):
        left_out = [
            name.lower()
            for key, name, _tip in self.of.shows
            if self.shown_boxes[key].isEnabled() and not self.choices.shown[key]
        ]
        says = f"no {', '.join(left_out)}" if left_out else "all"
        self.shown_block.set_aside(says + (", transparent" if self.choices.transparent else ""))

    def _follow_kind(self):
        """Say what the file is to be, and whether it can be written."""
        kind, of_pixels, picture = self.choices.kind, self.choices.kind in OF_PIXELS, self.of.picture()
        self.dpi_combo.setEnabled(of_pixels or bool(picture))
        self.dpi_combo.setToolTip(
            "The pixels to an inch: 300 for print, 150 for a screen"
            if of_pixels
            else f"The pixels to an inch of {picture}: all else is sharp at any size"
            if picture
            else self.of.no_pixels(kind)
        )
        width = self.of.sides()[0]
        fine = f"{self.choices.dpi} dpi" if self.dpi_combo.isEnabled() else f"{_number(self.of.text())} pt"
        self.measures.set_aside(f"{_number(width)} mm, {fine}" if width else fine)
        problem, said = f"The text leaves no room for {self.of.no_room()[0]}" if self._no_room else "", ""
        if self.page:
            said = f"{kind} · {' × '.join(_number(side * INCH) for side in (self.page.width, self.page.height))} mm"
            if of_pixels:
                wide, tall = self.page.size_in_pixels(self.choices.dpi)
                said += f" · {wide:,} × {tall:,} pixels"
                if wide * tall > MOST_PIXELS:
                    problem = f"Too many pixels to write ({wide:,} × {tall:,}): choose a lower resolution"
        if problem:
            self.cannot(problem)
        else:
            self.will(said)
            self.main_button.setToolTip("Choose the name and the folder")
        self.buttons["Copy"].setEnabled(not problem)
        self.buttons["Copy"].setToolTip(problem or "Put the figure on the clipboard")

    # ------------------------------------------------------------- the preview
    def _draw_page_soon(self, pause=PAUSE_MS):
        self._out_of_date = True
        self._stop_drawing()
        self._page_timer.start(pause)

    def _draw_pixels_soon(self):
        self._pixels_timer.start(PAUSE_MS)

    def _draw_page(self):
        """Begin to draw the figure as chosen."""
        self._page_timer.stop()
        self._begin(self._page_and_pixels())

    def _draw_pixels(self):
        """Begin to show the figure in the pixels there are for it."""
        if self.page is not None and not self._out_of_date:
            self._begin(self._pixels())

    def _page_and_pixels(self):
        """The figure as chosen, and what the preview has of it: a generator
        that draws a bit of it each time."""
        before = self.page
        try:
            self.page = yield from self.of.page_in_steps()
            self._no_room = False
        except NoRoom:
            self.page, self._no_room = None, True
        if before is not None:
            before.clear()
        self._out_of_date = False
        self._follow_kind()
        self._follow_subject()
        if self._no_room:
            what, instead = self.of.no_room()
            self.preview.show_text(f"The text leaves no room for {what}.\n{instead}")
        else:
            yield from self._pixels()

    def _pixels(self):
        self._pixels_timer.stop()
        dpi, transparent = self.preview.dpi_for(self.page.width, self.page.height), self.choices.transparent
        chequers = palette_for("dark" if self.choices.dark else "light") if transparent else None
        self.preview.show_pixels((yield from self.page.pixels_in_steps(dpi, transparent)), chequers)

    def _begin(self, steps):
        self._stop_drawing()
        self._steps = steps
        self._activity = begin_activity(DRAWING, self, blocking=False, over=self.preview)
        self._go_on()

    def _go_on(self, for_so_long=AT_ONCE_S):
        """Go on drawing, and again once the window has done what came meanwhile."""
        if is_busy():
            self._steps_timer.start(PAUSE_MS)
            return
        steps, ends = self._steps, time.perf_counter() + for_so_long
        try:
            with look(self.choices.dark):
                while self._steps is steps and time.perf_counter() < ends:
                    next(steps)
            if self._steps is steps:
                self._steps_timer.start(0)
        except StopIteration:
            self._stop_drawing()
        except Exception:
            self._stop_drawing()
            raise

    def _stop_drawing(self):
        self._steps_timer.stop()
        if self._steps is not None:
            steps, self._steps = self._steps, None
            if not steps.gi_running:  # (what closes the window may come while a bit is drawn: _go_on ends with that)
                steps.close()
            self._activity.finish()

    def is_drawing(self):
        """Whether what the preview shows is yet to change."""
        return self._steps is not None or self._page_timer.isActive() or self._pixels_timer.isActive()

    def done(self, result):
        self.preview.blockSignals(True)  # (laid out once more as it goes, it would ask to be drawn again)
        self._page_timer.stop()
        self._pixels_timer.stop()
        self._stop_drawing()
        super().done(result)

    # ------------------------------------------------------------ what it does
    def _up_to_date(self):
        """The page as chosen, drawn now if that was still to come, or went wrong."""
        if self._out_of_date:
            if self._steps is None:
                self._draw_page()
            with busy(DRAWING, self), look(self.choices.dark):
                while self._out_of_date:
                    next(self._steps, None)
        return self.page

    def go(self):
        """Save…, and Enter."""
        if self._up_to_date() is not None and self._save(self):
            self.choices.keep(self.of.setting)
            self.accept()

    def copy(self):
        """The figure on the clipboard, as it would be in the file: of a PDF or
        an SVG that, and the picture for a program that takes no such thing."""
        if self._up_to_date() is None:
            return
        kind, dpi, transparent = self.choices.kind, self.choices.dpi, self.choices.transparent
        data, copying = QMimeData(), "Copying the figure…"
        with busy(copying, self):
            of_picture = dpi if kind in OF_PIXELS else min(dpi, self.page.most_dpi())
            data.setImageData(as_image(self.page.pixels(of_picture, transparent), of_picture))
            pack = None if kind in OF_PIXELS else self.page.drawn(kind, dpi, transparent)
        if pack is not None:
            try:
                data.setData(MIME[kind], run_in_thread(self, copying, pack))
            except Cancelled:
                self.stopped("Stopped: nothing was copied")
                return
        QApplication.clipboard().setMimeData(data)
        self.choices.keep(self.of.setting)
        if kind in OF_PIXELS:
            wide, tall = self.page.size_in_pixels(dpi)
            toast(self, f"Figure copied, {wide:,} × {tall:,} pixels")
        else:
            toast(self, f"Figure copied as {kind}", f"A program that takes no {kind} gets it as a picture.")


def _number(value):
    """``value`` to a tenth, without a zero that says nothing: "88", "71.5"."""
    return f"{value:.1f}".removesuffix(".0")


class SizeCard(QToolButton):
    """A size to choose: a drawing of what the figure is on, over its name."""

    DRAWING = QSize(44, 32)

    def __init__(self, size, name):
        super().__init__()
        self.setObjectName("SizeCard")
        self.setCheckable(True)
        self.setText(name)
        self.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setIconSize(self.DRAWING)
        self._size = size
        themed(self, self._draw)

    def _draw(self, palette):
        icon, ratio = QIcon(), 3  # (sharp at any scale of the screen)
        for state, edge, figure in (
            (QIcon.Off, palette["text_3"], palette["text_3"]),
            (QIcon.On, palette["accent_text"], palette["accent_text"]),
        ):
            pixmap = QPixmap(self.DRAWING * ratio)
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor(edge), 1.25))
            getattr(self, "_paper" if self._size in PAPERS else f"_{self._size}")(painter, QColor(figure))
            painter.end()
            icon.addPixmap(pixmap, QIcon.Normal, state)
        self.setIcon(icon)

    def _paper(self, painter, colour):
        """A page with two columns of text, and the figure over one or both."""
        painter.drawRoundedRect(QRectF(10.5, 1, 23, 30), 2, 2)
        wide = self._size == "page"
        painter.setPen(QPen(colour, 1))
        for column, left in enumerate((14, 23)):
            for top in range(5, 28, 3):
                if top > 14 or not (wide or column == 0):
                    painter.drawLine(QPointF(left, top + 0.5), QPointF(left + 7, top + 0.5))
        painter.fillRect(QRectF(14, 5, 16 if wide else 7, 9), colour)

    def _slide(self, painter, colour):
        painter.drawRoundedRect(QRectF(2, 5, 40, 22.5), 2, 2)
        painter.fillRect(QRectF(5, 8, 34, 16.5), colour)

    def _screen(self, painter, colour):
        painter.drawRoundedRect(QRectF(5, 2.5, 34, 22), 2, 2)
        painter.drawLine(QPointF(16, 29.5), QPointF(28, 29.5))
        painter.drawLine(QPointF(22, 25), QPointF(22, 29))
        painter.fillRect(QRectF(14, 6, 16, 15), colour)


class SideSpinBox(DecimalSpinBox):
    """A side of the page in mm; at 0 it is "Automatic". A step from there starts at
    ``present()``, the length it has then."""

    def __init__(self, present):
        super().__init__()
        self._present = present
        self.setRange(0, 1000)
        self.setDecimals(1)
        self.setSuffix(" mm")
        self.setSpecialValueText("Automatic")

    def stepBy(self, steps):
        if self.value() == 0 and self._present():
            self.setValue(round(self._present()) + steps)
        else:
            super().stepBy(steps)


def as_image(rgba, dpi=None):
    """A QImage of ``rgba``, (rows, columns, RGBA) bytes."""
    rows, columns = rgba.shape[:2]
    image = QImage(rgba.data, columns, rows, 4 * columns, QImage.Format_RGBA8888).copy()
    if dpi:
        for set_it in (image.setDotsPerMeterX, image.setDotsPerMeterY):
            set_it(round(dpi / INCH * 1000))
    return image


class FigurePreview(QLabel):
    """The figure as it will be written, with a thin edge: a white one ends
    where it ends. Under a transparent one there are chequers, in the colours
    of its look. Without a figure it shows its text."""

    resized = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("Label")
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(280, 200)
        self._picture = self._chequers = None

    def _room(self):
        return QRectF(self.rect()).adjusted(SPACE_L, SPACE_L, -SPACE_L, -SPACE_L)

    def dpi_for(self, width, height):
        """The resolution at which ``width`` x ``height`` inches fill it."""
        return min(self._room().width() / width, self._room().height() / height) * self.devicePixelRatioF()

    def show_pixels(self, rgba, chequers=None):
        """Show the figure ``rgba``, on ``chequers`` of a palette's colours."""
        self._picture, self._chequers = QPixmap.fromImage(as_image(rgba)), chequers
        self.setText("")
        self.update()

    def show_text(self, text):
        self._picture = None
        self.setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def paintEvent(self, event):
        palette = theme_manager.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette["fill"]))  # (a desk: neither white nor black, as the figures on it are)
        painter.drawRoundedRect(QRectF(self.rect()), RADIUS_LG, RADIUS_LG)
        painter.setRenderHint(QPainter.Antialiasing, False)
        if self._picture is not None:
            room, ratio = self._room(), self.devicePixelRatioF()
            size = QSizeF(self._picture.size()) / ratio
            scale = min(room.width() / size.width(), room.height() / size.height())
            # (pixel for pixel, but while the window is being resized)
            shown = QRectF(room.topLeft(), size if 0.99 < scale < 1.01 else size * scale)
            shown.moveCenter(room.center())
            shown.moveTopLeft(QPointF(*(round(at * ratio) / ratio for at in (shown.left(), shown.top()))))
            if self._chequers is not None:
                self._paint_chequers(painter, shown)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawPixmap(shown, self._picture, QRectF(self._picture.rect()))
            painter.setPen(QColor(palette["edge"]))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(shown.toRect().adjusted(-1, -1, 0, 0))
        painter.end()
        super().paintEvent(event)  # (its text)

    def _paint_chequers(self, painter, shown):
        painter.save()
        painter.setClipRect(shown)
        painter.fillRect(shown, QColor(self._chequers["surface"]))
        other = QColor(self._chequers["line"])
        for row in range(int(shown.height() // CHEQUERS) + 1):
            for column in range(row % 2, int(shown.width() // CHEQUERS) + 1, 2):
                painter.fillRect(
                    QRectF(shown.left() + column * CHEQUERS, shown.top() + row * CHEQUERS, CHEQUERS, CHEQUERS), other
                )
        painter.restore()
