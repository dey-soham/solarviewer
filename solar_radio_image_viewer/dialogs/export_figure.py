"""
File > Export figure…: how the figure of an image, or of all the images of a
compare page, is to look in a file, with the file itself as the preview. That
of images selected in the overview is dialogs/export_selection.py.
"""

import json
import os
import time
from dataclasses import asdict, dataclass, field, fields
from tempfile import TemporaryDirectory

from PyQt5.QtCore import QMimeData, QPointF, QRectF, QSettings, QSize, QSizeF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.figure_page import INCH, NoRoom, page_in_steps
from ..core.pane_figure import Shown, look, there_is
from ..processing.figure_files import KINDS, MOST_PIXELS, OF_PIXELS
from ..ui.activity import begin_activity
from ..ui.busy import busy, is_busy
from ..ui.geometry import fit_to_screen
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, palette_for, set_hand_cursor, set_tone, theme_manager
from ..ui.widgets import DecimalSpinBox, ScrollPage, button_bar, dialog_layout, segmented
from .form import field_label, form_block

SETTING = "figure_export"
LONGEST = "Resolution"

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
RESOLUTIONS = (150, 300, 600)
MIME = {"PDF": "application/pdf", "SVG": "image/svg+xml"}

PAUSE_MS = 150  # before the preview follows a choice
AT_ONCE_S = 0.03  # it is drawn for so long, and the window answers in between
TYPING_MS = 500  # and what is typed
CHEQUERS = 8  # px, of what shows through a transparent ground

SHOWN = (
    ("title", "Title", "The time of the image, what took it and its frequency", "The plot style leaves the title out"),
    ("axes", "Axes", "The coordinates round the image: ticks, numbers and names", ""),
    ("colorbar", "Colorbar", "The colours' values, beside the image; of a composite its key", ""),
    ("beam", "Beam", "The beam in the corner of the image", "No beam is shown on the screen"),
    (
        "overlays",
        "Overlays",
        "All that is over the image on the screen: grids, the solar disk, contours, the scale bar,\n"
        "annotations and measured lines",
        "Nothing is over the image on the screen",
    ),
    ("regions", "Regions", "The regions drawn, with their names if they have them on the image", "No region is drawn"),
)


@dataclass
class Choices:
    """What was chosen in the dialog; kept for the next time."""

    whole_page: bool = False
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


class ExportFigureDialog(QDialog):
    """Choose how the figure of ``pane`` is to look, and save or copy it.

    ``places`` are the panes of its page that have an image, as
    figure_page.draw_page takes them. ``save(dialog)`` asks for the file and
    writes ``dialog.page``; the dialog closes once it returns True."""

    setting, sizes = SETTING, SIZES

    def __init__(self, parent, pane, places, save):
        super().__init__(parent)
        self.setWindowTitle("Export figure")
        self.pane, self.places, self._save = pane, places, save
        self.choices = self._last_choices()
        self.page = None  # the figure drawn as chosen
        self._no_room = False  # (for the image, in the size chosen: then there is none)
        self._out_of_date = True  # whether it is another than is chosen now
        self._steps = self._activity = None  # what draws it, or its pixels: see _go_on
        self._page_timer, self._pixels_timer, self._steps_timer = QTimer(self), QTimer(self), QTimer(self)
        for timer, draw in (
            (self._page_timer, self._draw_page), (self._pixels_timer, self._draw_pixels), (self._steps_timer, self._go_on)
        ):
            timer.setSingleShot(True)
            timer.timeout.connect(draw)

        layout = dialog_layout(self)
        columns = QHBoxLayout()
        columns.setSpacing(SPACE_L)
        layout.addLayout(columns, 1)

        left = QVBoxLayout()
        left.setSpacing(SPACE_S)
        self.preview = FigurePreview()
        self.preview.resized.connect(self._draw_pixels_soon)
        self.size_label = QLabel()
        self.size_label.setObjectName("Meta")
        self.size_label.setAlignment(Qt.AlignCenter)
        left.addWidget(self.preview, 1)
        left.addWidget(self.size_label)
        columns.addLayout(left, 1)

        settings = QWidget()
        right = QVBoxLayout(settings)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(SPACE_L)
        if len(places) > 1:
            self._add_what(right)
        self._add_size(right)
        self._add_look(right)
        self._add_shown(right)
        self._add_file(right)
        right.addStretch()
        self.settings_page = SettingsPage(settings)
        columns.addWidget(self.settings_page)

        box, self.buttons = button_bar(
            primary=("Save…", self._on_save), secondary=("Cancel", self.reject), extras=[("Copy", self.copy)]
        )
        layout.addWidget(box)
        set_hand_cursor(self)
        self._show_size()
        self._offer_shown()
        self._follow_kind()
        self.setMinimumSize(760, 560)
        fit_to_screen(self, 1000, 660)
        self._draw_page_soon(0)

    # ------------------------------------------------------------ the choices
    def _last_choices(self):
        return Choices.last(self.setting)

    def _one_of(self, options, chosen, change):
        """Buttons of which one is down: ``options`` [(value, text, tooltip)]."""
        group = QButtonGroup(self)
        buttons = {}
        for value, text, tip in options:
            button = buttons[value] = QPushButton(text)
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setToolTip(tip)
            button.setChecked(value == chosen)
            button.clicked.connect(lambda _=False, value=value: change(value))
            group.addButton(button)
        row = QHBoxLayout()
        row.addWidget(segmented(list(buttons.values())))
        row.addStretch()
        return row, buttons

    def _add_what(self, layout):
        grid = form_block(layout, "What", longest=LONGEST)
        row, self.what_buttons = self._one_of(
            (
                (False, "This pane", "The image of the pane that is active"),
                (True, f"All {len(self.places)} panes", "The images of the page as one figure, laid out as they are"),
            ),
            self.choices.whole_page,
            self._choose_what,
        )
        self.letters_box = QCheckBox("Letters")
        self.letters_box.setChecked(self.choices.letters)
        self.letters_box.toggled.connect(lambda on: self._choose("letters", on))
        grid.addLayout(row, 0, 0, 1, 2)
        grid.addWidget(self.letters_box, 1, 0, 1, 2)
        self._offer_letters()

    def _add_size(self, layout):
        grid = form_block(layout, "Size", longest=LONGEST)
        self.size_combo = QComboBox()
        for key, (name, *_sides) in self.sizes.items():
            self.size_combo.addItem(name, key)
        self.size_combo.setToolTip("How large the figure is; the text has a size that suits it")
        self.size_combo.activated.connect(lambda _index: self._choose_size(self.size_combo.currentData()))
        self.width_spin = SideSpinBox(lambda: self.page and self.page.width * INCH)
        self.height_spin = SideSpinBox(lambda: self.page and self.page.height * INCH)
        self.text_spin = DecimalSpinBox()
        for spin, name, tip in (
            (self.width_spin, "Width", "Auto: the image is as large as on the screen"),
            (self.height_spin, "Height", "Auto: as tall as the image needs"),
        ):
            spin.setToolTip(tip)
            spin.setAccessibleName(name)
            spin.valueChanged.connect(self._sides_typed)
        self.text_spin.setRange(4, 72)
        self.text_spin.setDecimals(1)
        self.text_spin.setSingleStep(0.5)
        self.text_spin.setSuffix(" pt")
        self.text_spin.setToolTip("The size of the names of the axes; all other text, and the lines, go with it")
        self.text_spin.valueChanged.connect(self._text_typed)
        grid.addWidget(self.size_combo, 0, 0, 1, 2)
        for row, (name, spin) in enumerate(
            (("Width", self.width_spin), ("Height", self.height_spin), ("Text", self.text_spin)), start=1
        ):
            grid.addWidget(field_label(name), row, 0)
            grid.addWidget(spin, row, 1)

    def _add_look(self, layout):
        grid = form_block(layout, "Look", longest=LONGEST)
        row, self.look_buttons = self._one_of(
            (
                (False, "Paper", "Black on white"),
                (True, "Screen", "Light on dark, for a slide or a screen"),
            ),
            self.choices.dark,
            lambda dark: self._choose("dark", dark),
        )
        self.transparent_box = QCheckBox("Transparent background")
        self.transparent_box.setToolTip("Nothing behind the text and the blank pixels: for a ground of another colour")
        self.transparent_box.setChecked(self.choices.transparent)
        self.transparent_box.toggled.connect(self._choose_transparent)
        grid.addLayout(row, 0, 0, 1, 2)
        grid.addWidget(self.transparent_box, 1, 0, 1, 2)

    def _add_shown(self, layout):
        grid = form_block(layout, "Shown")
        grid.setColumnStretch(0, 1)
        self.shown_boxes = {}
        for place, (key, name, _tip, _why) in enumerate(SHOWN):
            box = self.shown_boxes[key] = QCheckBox(name)
            box.setChecked(self.choices.shown[key])
            box.toggled.connect(lambda on, key=key: self._choose_shown(key, on))
            grid.addWidget(box, place // 2, place % 2)

    def _add_file(self, layout):
        grid = form_block(layout, "File", longest=LONGEST)
        tips = {
            "PDF": "For a paper: text, lines and image are sharp at any size",
            "PNG": "A picture for a slide, a mail or a web page",
            "SVG": "To go on with in a drawing program: text, lines and image are sharp at any size",
            "TIFF": "A picture, as some journals ask for",
        }
        row, self.kind_buttons = self._one_of(
            [(kind, kind, tips[kind]) for kind in KINDS], self.choices.kind, self._choose_kind
        )
        self.dpi_combo = QComboBox()
        for dpi in RESOLUTIONS:
            self.dpi_combo.addItem(f"{dpi} dpi", dpi)
        self.dpi_combo.setCurrentIndex(self.dpi_combo.findData(self.choices.dpi))
        self.dpi_combo.activated.connect(lambda _index: self._choose_dpi(self.dpi_combo.currentData()))
        grid.addLayout(row, 0, 0, 1, 2)
        grid.addWidget(field_label(LONGEST), 1, 0)
        grid.addWidget(self.dpi_combo, 1, 1)

    def _choose(self, name, value, pause=PAUSE_MS):
        """Another choice that the figure is drawn anew for."""
        setattr(self.choices, name, value)
        self._draw_page_soon(pause)

    def _choose_what(self, whole_page):
        self._choose("whole_page", whole_page)
        self._offer_letters()
        self._offer_shown()

    def _choose_size(self, size):
        if size == OTHER and self.choices.size != OTHER:
            # It starts as the one before, with a width to change
            width, height = self._sides()
            width = width or (round(self.page.width * INCH) if self.page else 0)
            self.choices.width, self.choices.height = float(width), float(height)  # (as Choices.last takes them)
            self.choices.text[OTHER] = self._text()
        self._choose("size", size)
        self._show_size()

    def _sides_typed(self):
        width, height = self.width_spin.value(), self.height_spin.value()
        if (width, height) != self._sides():
            if self.choices.size != OTHER:
                self.choices.text[OTHER] = self._text()
            self.choices.width, self.choices.height = width, height
            self._choose("size", OTHER, TYPING_MS)
            self._show_size()

    def _text_typed(self, points):
        self.choices.text[self.choices.size] = points
        self._draw_page_soon(TYPING_MS)

    def _choose_transparent(self, on):
        self.choices.transparent = on
        self._draw_pixels_soon()

    def _choose_shown(self, key, on):
        self._choose("shown", {**self.choices.shown, key: on})

    def _choose_kind(self, kind):
        self.choices.kind = kind
        self._follow_kind()

    def _choose_dpi(self, dpi):
        self.choices.dpi = dpi
        self._follow_kind()

    # ----------------------------------------------- what the choices come to
    def _sides(self):
        """The width and height chosen, in mm; 0 where they follow."""
        _name, width, height, _text = self.sizes[self.choices.size]
        return (self.choices.width, self.choices.height) if width is None else (width, height)

    def _text(self):
        """The size of the text, in points."""
        own = self.choices.text.get(self.choices.size) or self.sizes[self.choices.size][3]
        return own or self.pane.plot_settings["axis_label_fontsize"]

    def panes(self):
        """The panes to draw: pane -> (row, column)."""
        whole = len(self.places) > 1 and self.choices.whole_page
        return self.places if whole else {self.pane: (0, 0)}

    def _words(self):
        """The Words of the page, None where the panes have their titles."""
        return None

    def _show_size(self):
        """The fields show the size chosen."""
        self.size_combo.setCurrentIndex(self.size_combo.findData(self.choices.size))
        for spin, value in zip((self.width_spin, self.height_spin, self.text_spin), (*self._sides(), self._text())):
            if spin.value() != value:  # (not one that is being typed in: it would lose the point just typed)
                spin.blockSignals(True)
                spin.setValue(value)
                spin.blockSignals(False)

    def _offer_letters(self):
        several = self.choices.whole_page
        self.letters_box.setEnabled(several)
        self.letters_box.setToolTip("(a), (b)… in the corner of each image" if several else "One image needs no letter")

    def _offer_shown(self):
        """What there is on the panes to show can be left out."""
        there = [there_is(pane) for pane in self.panes()]
        for key, _name, tip, why in SHOWN:
            box = self.shown_boxes[key]
            box.setEnabled(any(getattr(one, key) for one in there))
            box.setToolTip(tip if box.isEnabled() else why)

    def _follow_kind(self):
        """Say how large the file is to be, and whether it can be written."""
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
        problem = "The text leaves no room for the image" if self._no_room else ""
        said = ""
        if self.page:
            sides = (f"{side * INCH:.1f}".removesuffix(".0") for side in (self.page.width, self.page.height))
            said = f"{' × '.join(sides)} mm"
            if of_pixels:
                wide, tall = self.page.size_in_pixels(self.choices.dpi)
                said += f" · {wide:,} × {tall:,} px"
                if wide * tall > MOST_PIXELS:
                    problem = "Too many pixels to write: choose a lower resolution"
                    said += f" · {problem}"
        self.size_label.setText(said)
        set_tone(self.size_label, "warning" if problem else None)
        for name, tip in (("Save…", "Choose the name and the folder (Enter)"), ("Copy", "Put the figure on the clipboard")):
            self.buttons[name].setEnabled(not problem)
            self.buttons[name].setToolTip(problem or tip)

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
        (width, height), before = self._sides(), self.page
        try:
            self.page = yield from page_in_steps(
                self.panes(),
                self._text(),
                width,
                height,
                self.choices.dark,
                Shown(**self.choices.shown),
                self.choices.letters,
                words=self._words(),
            )
            self._no_room = False
        except NoRoom:
            self.page, self._no_room = None, True
        if before is not None:
            before.clear()
        self._out_of_date = False
        self._follow_kind()
        if self._no_room:
            self.preview.show_text(f"The text leaves no room for the image.\n{self._more_room()}")
        else:
            yield from self._pixels()

    def _more_room(self):
        return "Choose a larger size, or smaller text."

    def _pixels(self):
        self._pixels_timer.stop()
        dpi, transparent = self.preview.dpi_for(self.page.width, self.page.height), self.choices.transparent
        chequers = palette_for("dark" if self.choices.dark else "light") if transparent else None
        self.preview.show_pixels((yield from self.page.pixels_in_steps(dpi, transparent)), chequers)

    def _begin(self, steps):
        self._stop_drawing()
        self._steps = steps
        self._activity = begin_activity("Drawing the figure…", self, blocking=False, over=self.preview)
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
            with busy("Drawing the figure…", self), look(self.choices.dark):
                while self._out_of_date:
                    next(self._steps, None)
        return self.page

    def _on_save(self):
        if self._up_to_date() is not None and self._save(self):
            self.choices.keep(self.setting)
            self.accept()

    def copy(self):
        """The figure on the clipboard, as it would be in the file: of a PDF or
        an SVG that, and the picture for a program that takes no such thing."""
        if self._up_to_date() is None:
            return
        kind, dpi, transparent = self.choices.kind, self.choices.dpi, self.choices.transparent
        data = QMimeData()
        with busy("Copying the figure…", self):
            of_picture = dpi if kind in OF_PIXELS else min(dpi, self.page.most_dpi())
            data.setImageData(as_image(self.page.pixels(of_picture, transparent), of_picture))
            if kind not in OF_PIXELS:
                with TemporaryDirectory() as folder:
                    path = os.path.join(folder, "figure")
                    self.page.write(path, kind, dpi, transparent)
                    with open(path, "rb") as file:
                        data.setData(MIME[kind], file.read())
        QApplication.clipboard().setMimeData(data)
        self.choices.keep(self.setting)
        self._follow_kind()  # (the size alone: it may say so already)
        self.size_label.setText(f"{self.size_label.text()} · Copied")


class SettingsPage(ScrollPage):
    """The choices beside the preview: as wide as they are, and scrolled in a
    window too low for all of them."""

    def __init__(self, body):
        super().__init__(body)
        self.verticalScrollBar().rangeChanged.connect(self._keep_clear)

    def _keep_clear(self, lowest, highest):
        """A gap to the scroll bar; without one they end where the buttons
        under them do."""
        self.setViewportMargins(0, 0, SPACE_S if highest > lowest else 0, 0)

    def sizeHint(self):
        return self.widget().sizeHint() + QSize(SPACE_S + self.verticalScrollBar().sizeHint().width(), 0)

    def minimumSizeHint(self):
        return QSize(self.sizeHint().width(), 0)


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
    """The figure as it will be written, on a ground of the theme, with a thin
    edge: a white one ends where it ends. Under a transparent one there are
    chequers, in the colours of its look. Without a figure it shows its text."""

    resized = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("Hint")
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(320, 240)
        self._picture = self._chequers = None

    def _room(self):
        return QRectF(self.rect()).adjusted(SPACE_M, SPACE_M, -SPACE_M, -SPACE_M)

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
        painter.setPen(QColor(palette["border"]))
        painter.setBrush(QColor(palette["surface"]))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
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
            painter.setPen(QColor(palette["border"]))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(shown.toRect().adjusted(-1, -1, 0, 0))
        painter.end()
        super().paintEvent(event)  # (its text)

    def _paint_chequers(self, painter, shown):
        painter.save()
        painter.setClipRect(shown)
        painter.fillRect(shown, QColor(self._chequers["surface"]))
        other = QColor(self._chequers["border"])
        for row in range(int(shown.height() // CHEQUERS) + 1):
            for column in range(row % 2, int(shown.width() // CHEQUERS) + 1, 2):
                painter.fillRect(
                    QRectF(shown.left() + column * CHEQUERS, shown.top() + row * CHEQUERS, CHEQUERS, CHEQUERS), other
                )
        painter.restore()
