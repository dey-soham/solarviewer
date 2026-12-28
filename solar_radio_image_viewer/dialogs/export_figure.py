"""
Save figure…: how the figure of an image, of all the images of a page, or of
those chosen among all images is to look in a file, with the file itself as the
preview. What only images that were chosen have to be asked is in
dialogs/export_selection.py.
"""

import json
import os
import time
from dataclasses import asdict, dataclass, field, fields
from tempfile import TemporaryDirectory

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

from ..core.exports import facts_of
from ..core.figure_page import INCH, NoRoom, page_in_steps
from ..core.pane_figure import Shown, look, there_is
from ..processing.figure_files import KINDS, MOST_PIXELS, OF_PIXELS
from ..processing.figure_words import told_apart
from ..ui.activity import begin_activity
from ..ui.busy import busy, is_busy
from ..ui.messages import toast
from ..ui.styles import (
    RADIUS_LG,
    SPACE_L,
    SPACE_S,
    SPACE_XS,
    palette_for,
    set_hand_cursor,
    theme_manager,
    themed,
)
from ..ui.widgets import DecimalSpinBox, as_typed, segmented
from ..ui.work_window import Rows, WorkWindow

SETTING = "figure_export"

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

SHOWN = (
    ("title", "Title", "The time of the image, what took it and its frequency"),
    ("axes", "Axes", "The coordinates round the image: ticks, numbers and names"),
    ("colorbar", "Colorbar", "The colours' values, beside the image; of a composite its key"),
    ("beam", "Beam", "The beam in the corner of the image"),
    (
        "overlays",
        "Overlays",
        "All that is over the image on the screen: grids, the solar disk, contours, the scale bar,\n"
        "annotations and measured lines",
    ),
    ("regions", "Regions", "The regions drawn, with their names if they have them on the image"),
)

# How all the images of a page stand in the figure
AS_THERE, IN_A_ROW, IN_A_COLUMN = "page", "row", "column"
CHOSEN = "chosen"  # what it is of: the images chosen among all


@dataclass
class Choices:
    """What was chosen in the window; kept for the next time."""

    whole_page: bool = False
    panels: str = AS_THERE  # of a whole page
    letters: bool = True
    times: bool = True  # in the images of a selection
    size: str = ON_SCREEN
    width: float = 0.0  # mm, of OTHER
    height: float = 0.0
    text: dict = field(default_factory=dict)  # size -> points, where it was changed
    dark: bool = True
    transparent: bool = False
    shown: dict = field(default_factory=lambda: Shown()._asdict())
    kind: str = "PNG"
    dpi: int = 300

    @classmethod
    def last(cls, setting=SETTING, **first):
        """Those of the last time, kept as ``setting``; the first time, what is
        on the screen, but for the ``first`` ones."""
        first = {"dark": theme_manager.is_dark, **first}
        choices = cls(**first)
        try:
            kept = json.loads(QSettings("SolarViewer", "SolarViewer").value(setting, "{}"))
            for one in fields(cls):
                if type(kept.get(one.name)) is type(getattr(choices, one.name)):
                    setattr(choices, one.name, kept[one.name])
        except (TypeError, ValueError, AttributeError):
            pass  # (written by another version)
        choices.shown = {name: bool(choices.shown.get(name, on)) for name, on in Shown()._asdict().items()}
        if choices.size not in SIZES or choices.kind not in KINDS or choices.dpi not in RESOLUTIONS:
            return cls(**first)
        return choices

    def keep(self, setting=SETTING):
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
    """What the figure is of, and what is chosen for it: ``pane``, the first
    whose image is in it, ``choices``, kept as ``setting``, the ``sizes`` that
    are offered, and ``form``, the settings that only this has."""

    setting, sizes = SETTING, tuple(CARDS)
    pane = choices = form = None

    def sides(self):
        """The width and height chosen, in mm; 0 where they follow."""
        _name, width, height, _text = SIZES[self.choices.size]
        return (self.choices.width, self.choices.height) if width is None else (width, height)

    def text(self):
        """The size of the text, in points."""
        own = self.choices.text.get(self.choices.size) or SIZES[self.choices.size][3]
        return own or self.pane.plot_settings["axis_label_fontsize"]

    def panes(self):
        """The panes to draw: pane -> (row, column)."""
        raise NotImplementedError

    def words(self):
        """The Words of the page, None where the panes have their titles."""
        return None

    def says(self):
        """What is set in ``form``, in a few words; None while there is nothing to set."""
        return None

    def title_tip(self):
        return SHOWN[0][2]

    def more_room(self):
        """What to do if the text leaves none for the images."""
        return "Choose a larger size, or smaller text."


class OfPage(Subject):
    """The image of ``pane``, or those of all the panes of its page: ``places``
    are those that have one, pane -> (row, column)."""

    def __init__(self, pane, places):
        self.pane, self.places = pane, places
        self.choices = Choices.last(self.setting)

    def several(self):
        return len(self.places) > 1 and self.choices.whole_page

    def panes(self):
        if not self.several():
            return {self.pane: (0, 0)}
        if self.choices.panels == AS_THERE:
            return self.places
        in_order = sorted(self.places, key=self.places.get)
        return {pane: (0, at) if self.choices.panels == IN_A_ROW else (at, 0) for at, pane in enumerate(in_order)}

    def subject(self):
        """What the window works on, in one line."""
        facts = [facts_of(pane) for pane in self.panes()]
        if len(facts) == 1:
            return " · ".join(facts[0])
        return " · ".join(filter(None, [f"{len(facts)} images", told_apart(facts).title]))

    def make_form(self, choose):
        """Its own settings; ``choose(name, value)`` takes one of the choices."""
        self.form = form = Form()
        row, self.panels_buttons = one_of(
            (
                (AS_THERE, "As they are", "The images as they stand on the page"),
                (IN_A_ROW, "Side by side", "One row"),
                (IN_A_COLUMN, "Stacked", "One below the other"),
            ),
            self.choices.panels,
            lambda panels: choose("panels", panels),
        )
        self.letters_box = QCheckBox("Letters (a), (b)…")
        self.letters_box.setToolTip("In the corner of each image, for the caption to name them by")
        self.letters_box.setChecked(self.choices.letters)
        self.letters_box.toggled.connect(lambda on: choose("letters", on))
        form.rows.add("Images", row, wide=True)
        form.rows.add("Corners", self.letters_box)
        return form

    def says(self):
        if not self.several():
            return None
        how = {IN_A_ROW: "side by side", IN_A_COLUMN: "stacked"}.get(self.choices.panels, "as they are")
        return how + (", letters" if self.choices.letters else "")

    def more_room(self):
        if self.several() and self.choices.panels != AS_THERE:
            return "Choose a larger size, smaller text, or the images as they are."
        return super().more_room()


class ExportFigureDialog(WorkWindow):
    """Choose how the figure of ``pane`` is to look, and save or copy it.

    ``places`` are the panes of its page that have an image, as
    figure_page.draw_page takes them, and ``chosen`` the images chosen among all
    of the folder (an export_selection.OfChosen), if some are.
    ``save(window)`` asks for the file and writes ``window.page``; the window
    closes once it returns True."""

    def __init__(self, parent, pane, places, save, chosen=None):
        super().__init__(parent, "Save figure", "Save…", remembers="figure")
        self.of_page, self.of_chosen, self._save = OfPage(pane, places) if places else None, chosen, save
        self.of = chosen or self.of_page
        self.page = None  # the figure drawn as chosen
        self._no_room = False  # (for the image, in the size chosen: then there is none)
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

        self._add_what()
        self._add_size()
        self._add_look()
        self._add_file()
        self._add_measures()
        self._add_shown()
        self.panels = self.add_block("Panels", "panels")
        for of in filter(None, (self.of_page, self.of_chosen)):
            self.panels.body.addWidget(of.make_form(self._choose_of_panels))
        set_hand_cursor(self)
        self._show_choices()
        said, why = chosen.cannot_be_shown() if chosen is not None else ("", "")
        if said:
            self.banner.say(said)
            self.banner.text.setToolTip(as_typed(why))
        self._draw_page_soon(0)

    @property
    def choices(self):
        return self.of.choices

    @property
    def pane(self):
        return self.of.pane

    # ------------------------------------------------------------ the choices
    def _add_what(self):
        options = []
        if self.of_page is not None:
            options.append((False, "This image", "The image of the pane that is active"))
            count = len(self.of_page.places)
            if count > 1:
                options.append((True, f"All {count} panes", "The images of the page as one figure"))
        if self.of_chosen is not None:
            count = len(self.of_chosen.images)
            options.append((CHOSEN, f"{count} chosen", f"The {count} images chosen among all images"))
        if len(options) > 1:
            row, self.what_buttons = one_of(options, self._what(), self._choose_what)
            self.add_row("What", row, wide=True)

    def _what(self):
        return CHOSEN if self.of is self.of_chosen else self.of.several()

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
            "PDF": "For a paper: text, lines and image are sharp at any size",
            "PNG": "A picture for a slide, a mail or a web page",
            "SVG": "To go on with in a drawing program: text, lines and image are sharp at any size",
            "TIFF": "A picture, as some journals ask for",
        }
        row, self.kind_buttons = one_of([(kind, kind, tips[kind]) for kind in KINDS], None, self._choose_kind)
        self.add_row("File type", row)

    def _add_measures(self):
        self.measures = self.add_block("Size and resolution", "size")
        self.width_spin = SideSpinBox(lambda: self.page and self.page.width * INCH)
        self.height_spin = SideSpinBox(lambda: self.page and self.page.height * INCH)
        self.text_spin = DecimalSpinBox()
        for spin, name, tip in (
            (self.width_spin, "Width", "Auto: the image is as large as on the screen"),
            (self.height_spin, "Height", "Auto: as tall as the image needs"),
        ):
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
        for key, name, _tip in SHOWN:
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
            control.blockSignals(True)
            control.setChecked(on)
            control.blockSignals(False)
        self.dpi_combo.setCurrentIndex(self.dpi_combo.findData(self.choices.dpi))
        for size, card in self.size_buttons.items():
            card.setVisible(size in self.of.sizes)
        self._show_size()
        self._follow_panels()

    def _choose(self, name, value, pause=PAUSE_MS):
        """Another choice that the figure is drawn anew for."""
        setattr(self.choices, name, value)
        self._draw_page_soon(pause)

    def _choose_what(self, what):
        self.of = self.of_chosen if what is CHOSEN else self.of_page
        if what is not CHOSEN:
            self.choices.whole_page = what
        self._show_choices()
        self._draw_page_soon()

    def _choose_of_panels(self, name=None, value=None):
        """Another choice among those that the images themselves offer."""
        if name is not None:
            setattr(self.choices, name, value)
        self._follow_panels()
        self._draw_page_soon()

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
    def panes(self):
        """The panes to draw: pane -> (row, column)."""
        return self.of.panes()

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

    def _follow_panels(self):
        """The block of the panels is of what the figure is of now."""
        says = self.of.says()
        self.panels.setVisible(says is not None)
        self.panels.set_aside(says or "")
        for of in filter(None, (self.of_page, self.of_chosen)):
            of.form.setVisible(of is self.of)
        self.set_subject(self.of.subject())

    def _offer_shown(self):
        """What there is on the panes to show can be left out."""
        there = [there_is(pane) for pane in self.panes()]
        offered = [key for key, *_ in SHOWN if any(getattr(one, key) for one in there)]
        for key, box in self.shown_boxes.items():
            self._shown_grid.removeWidget(box)
            box.setEnabled(key in offered)
            box.setVisible(key in offered)
        for place, key in enumerate(offered):
            self._shown_grid.addWidget(self.shown_boxes[key], place // 2, place % 2)
        for key, _name, tip in SHOWN:
            self.shown_boxes[key].setToolTip(self.of.title_tip() if key == "title" else tip)
        missing = [name.lower() for key, name, _tip in SHOWN if key not in offered]
        self.not_there.setText(f"Not on the picture now: {', '.join(missing)}" if missing else "")
        self.not_there.setVisible(bool(missing))
        self._say_shown()

    def _say_shown(self):
        left_out = [
            name.lower()
            for key, name, _tip in SHOWN
            if self.shown_boxes[key].isEnabled() and not self.choices.shown[key]
        ]
        says = f"no {', '.join(left_out)}" if left_out else "all"
        self.shown_block.set_aside(says + (", transparent" if self.choices.transparent else ""))

    def _follow_kind(self):
        """Say what the file is to be, and whether it can be written."""
        kind, of_pixels = self.choices.kind, self.choices.kind in OF_PIXELS
        composite = any(pane.painted_composite() is not None for pane in self.panes())
        self.dpi_combo.setEnabled(of_pixels or composite)
        self.dpi_combo.setToolTip(
            "The pixels to an inch: 300 for print, 150 for a screen"
            if of_pixels
            else "The pixels to an inch of the composite's picture: all else is sharp at any size"
            if composite
            else f"A figure in {kind} has no pixels but the image's own"
        )
        width = self.of.sides()[0]
        fine = f"{self.choices.dpi} dpi" if self.dpi_combo.isEnabled() else f"{_number(self.of.text())} pt"
        self.measures.set_aside(f"{_number(width)} mm, {fine}" if width else fine)
        problem, said = "The text leaves no room for the image" if self._no_room else "", ""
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
        (width, height), before = self.of.sides(), self.page
        try:
            self.page = yield from page_in_steps(
                self.panes(),
                self.of.text(),
                width,
                height,
                self.choices.dark,
                Shown(**self.choices.shown),
                self.choices.letters,
                words=self.of.words(),
            )
            self._no_room = False
        except NoRoom:
            self.page, self._no_room = None, True
        if before is not None:
            before.clear()
        self._out_of_date = False
        self._follow_kind()
        self._follow_panels()
        if self._no_room:
            self.preview.show_text(f"The text leaves no room for the image.\n{self.of.more_room()}")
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
        self._activity = begin_activity("Drawing the figure", self, blocking=False, over=self.preview)
        self._go_on()

    def _go_on(self, for_so_long=AT_ONCE_S):
        """Go on drawing, and again once the window has done what came meanwhile."""
        if is_busy():
            self._steps_timer.start(PAUSE_MS)
            return
        ends = time.perf_counter() + for_so_long
        try:
            with look(self.choices.dark):
                while time.perf_counter() < ends:
                    next(self._steps)
        except StopIteration:
            self._stop_drawing()
        except Exception:
            self._stop_drawing()
            raise
        else:
            self._steps_timer.start(0)

    def _stop_drawing(self):
        self._steps_timer.stop()
        if self._steps is not None:
            self._steps = self._steps.close()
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
        """The page as chosen, drawn now if that was still to come."""
        if self._out_of_date:
            if self._page_timer.isActive():
                self._draw_page()
            with busy("Drawing the figure", self), look(self.choices.dark):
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
        data = QMimeData()
        with busy("Copying the figure", self):
            of_picture = dpi if kind in OF_PIXELS else min(dpi, self.page.most_dpi())
            data.setImageData(as_image(self.page.pixels(of_picture, transparent), of_picture))
            if kind not in OF_PIXELS:
                with TemporaryDirectory() as folder:
                    path = os.path.join(folder, "figure")
                    self.page.write(path, kind, dpi, transparent)
                    with open(path, "rb") as file:
                        data.setData(MIME[kind], file.read())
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
    """A side of the page in mm; at 0 it is "Auto". A step from there starts at
    ``present()``, the length it has then."""

    def __init__(self, present):
        super().__init__()
        self._present = present
        self.setRange(0, 1000)
        self.setDecimals(1)
        self.setSuffix(" mm")
        self.setSpecialValueText("Auto")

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
