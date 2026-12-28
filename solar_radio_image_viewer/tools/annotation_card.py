"""
What an annotation can be set to, on a card beside it: what it says, how it
looks, and where it is, in the coordinates of the image's axes.
"""

import math

from PyQt5.QtCore import QRect, Qt, pyqtSignal
from PyQt5.QtGui import QPolygonF
from PyQt5.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QSpinBox, QWidget

from ..dialogs.form import color_combo, line_style_combo, swatch_icon, width_spin
from ..processing.region_files import degrees_text, hours_text
from ..processing.sky_view import in_degrees, pixel_scales, unit_scales, wcs_kind
from ..ui.card import Card
from ..ui.controls import Switch
from ..ui.styles import SPACE_S, set_tone, theme_manager
from ..ui.typed_position import angle_in, both_in, number_in
from ..ui.widgets import DecimalSpinBox, inline_unit, segmented
from .annotation_model import (
    ARROW,
    CASING_TIP,
    COLORS,
    DEFAULTS,
    EVEN,
    EVEN_ONE,
    SHAPE,
    TEXT,
    TURNS,
    casing_name,
    describe,
)

WIDTH = 340
# The names of the two coordinates of a place, by the frame of the axes, and how
# each is written
NAMES = {
    "radec": ("RA", "Dec"), "solar": ("Solar X", "Solar Y"), "degrees": ("Longitude", "Latitude"), "pixels": ("X", "Y"),
}
WRITTEN = {
    "radec": ("written as 23:19:49.6, or in degrees", "written as -4:08:42.7, or in degrees"),
    "solar": ("a number, in arcsec",) * 2,
    "degrees": ("a number, in degrees",) * 2,
    "pixels": ("a number, in pixels of the image, counted from 0",) * 2,
}


def _choose(combo, value):
    """``combo`` at ``value``; a colour that it has not (of an older session, or
    from the system's own window) joins it."""
    if combo.findData(value) < 0:
        combo.addItem(swatch_icon(value, theme_manager.palette["text_3"]), str(value).capitalize(), value)
    combo.setCurrentIndex(combo.findData(value))


class PlaceFields(QWidget):
    """A place on the image of ``pane`` in two fields, in the coordinates of its
    axes; in pixels where it has none. What is pasted into one may be both of
    them. ``of`` says whose place it is ("the first letter")."""

    placed = pyqtSignal(float, float)  # in pixels of the image
    refused = pyqtSignal(str)  # what is wrong with what was typed; "" once nothing is

    def __init__(self, pane, of):
        super().__init__()
        self._wcs = getattr(pane._nav_axes(), "wcs", None)
        self.kind = "pixels" if self._wcs is None else wcs_kind(self._wcs) or "degrees"
        unit = {"degrees": "°", "pixels": "px", "solar": "″"}.get(self.kind)
        if self.kind == "solar" and in_degrees(self._wcs):
            unit = "°"
        self._in_a_degree = 3600.0 if unit == "″" else 1.0  # (of what the fields have)
        pixel = 1.0
        if self._wcs is not None:
            pixel = min(pixel_scales(self._wcs)) * (3600.0 if self.kind == "radec" else self._in_a_degree)
        self._decimals = max(0, math.ceil(-math.log10(pixel / 10))) if pixel > 0 else 0  # (to a tenth of a pixel)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        self.fields = []
        for name, how in zip(NAMES[self.kind], WRITTEN[self.kind]):
            field = QLineEdit()
            field.setAccessibleName(f"{name} of {of}")
            field.setToolTip(f"{name} of {of}: {how}")
            field.editingFinished.connect(self._typed)
            if unit is not None:
                inline_unit(field, unit)
            layout.addWidget(field, 1)
            self.fields.append(field)
        self._place, self._texts = (0.0, 0.0), ["", ""]  # (what the fields say, and how they say it)

    def show_place(self, x, y):
        """The fields say where the pixel (x, y) is."""
        place = (x, y)
        if self._wcs is not None:
            degrees = zip(self._wcs.pixel_to_world_values(x, y), unit_scales(self._wcs))
            lon, lat = (float(value) * scale for value, scale in degrees)
            place = (lon + 180) % 360 - 180 if self.kind == "solar" else lon % 360, lat
        if self.kind == "radec":
            texts = hours_text(place[0], self._decimals, "::"), degrees_text(place[1], self._decimals, "::")
        else:
            texts = (f"{value * self._in_a_degree:.{self._decimals}f}" for value in place)
        self._place, self._texts = place, [text.replace("-", "−").removeprefix("+") for text in texts]
        for field, text in zip(self.fields, self._texts):
            field.setText(text)
            field.setCursorPosition(0)
            set_tone(field, None)

    def _typed(self):
        texts = [field.text().strip() for field in self.fields]
        if texts == self._texts:
            return
        pasted = next((both_in(text) for text, was in zip(texts, self._texts) if text != was and both_in(text)), None)
        place = []
        for index, text in enumerate(pasted or texts):
            try:
                place.append(self._read(index, text))
            except Exception:  # (astropy has many of its own)
                set_tone(self.fields[index], "error")
                self.refused.emit(f"{NAMES[self.kind][index]} is {WRITTEN[self.kind][index]}")
                return
        if self._wcs is not None:
            world = (value / scale for value, scale in zip(place, unit_scales(self._wcs)))
            place = [float(value) for value in self._wcs.world_to_pixel_values(*world)]
        if not all(map(math.isfinite, place)):
            self.refused.emit("The image does not reach there")
            return
        self.refused.emit("")
        self.placed.emit(*place)
        self.show_place(*place)

    def _read(self, index, text):
        """What the ``text`` of a field says, in degrees or in pixels. (One that
        was left alone says what it did, which has more digits.)"""
        if text == self._texts[index]:
            return self._place[index]
        text = text.replace("−", "-")
        value = angle_in(text, hours=index == 0) if self.kind == "radec" else number_in(text) / self._in_a_degree
        if index and self._wcs is not None and abs(value) > 90:
            raise ValueError(text)
        return value


class AnnotationCard(Card):
    """What the annotation chosen in ``pane`` can be set to. It takes each change
    at once; all of them are one step to undo, which Esc takes back."""

    def __init__(self, pane):
        self.pane = pane
        self.kind, self.annotation = pane.selected_annotation
        super().__init__(self._title(), pane.window(), reset=self._reset, width=WIDTH)
        self.reset_button.setToolTip("Back to how it looks at first")
        self._changed = False  # whether anything was: there is a step to undo then
        self._filling = False
        self._fills = []  # what has each field show what is so
        self._beside = None  # a widget where the annotation is, which the card stands at
        {TEXT: self._text, ARROW: self._arrow, SHAPE: self._shape}[self.kind]()
        self.note = self.add_note("")
        self.note.hide()
        self._fill()

    def _title(self):
        return "Text" if self.kind == TEXT else describe(self.kind, self.annotation)

    # ------------------------------------------------------------ its rows
    def _text(self):
        self.text_edit = self._words("text", "What it says")
        self.text_edit.editingFinished.connect(self._fill)  # (it cannot say nothing)
        self.add_row("Text", self.text_edit)
        self._colour("Of the letters")
        self.size_box = self._number(QSpinBox(), "fontsize", 6, 72, " pt", "How large the letters are")
        self.bold_button = self._pressed("Bold", "fontweight", "bold")
        self.italic_button = self._pressed("Italic", "fontstyle", "italic")
        self._row("Size", self.size_box, segmented([self.bold_button, self.italic_button]))
        self.ground_combo = self._colours("background", "Behind the letters", none="None")
        self.add_row("Background", self.ground_combo)
        self._place("Position", "the first letter", "x", "y")

    def _arrow(self):
        self._colour("Of the arrow")
        self.width_box = self._number(width_spin(2.0), "linewidth", 0.5, 10, " pt", "How wide its line is")
        self.add_row("Line", self.width_box)
        self.head_box = self._number(QSpinBox(), "head_width", 4, 60, " pt", "How large its head is")
        self.add_row("Head", self.head_box)
        self._place("From", "its tail", "x1", "y1")
        self._place("To", "its head", "x2", "y2")

    def _shape(self):
        self.box_button, self.oval_button = QPushButton("Box"), QPushButton("Oval")
        for button, kind in ((self.box_button, "rectangle"), (self.oval_button, "ellipse")):
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.clicked.connect(lambda _on, kind=kind: self._take_type(kind, self.even_switch.isChecked()))
        self.even_switch = Switch("Square")
        self.even_switch.setToolTip("As wide as it is high, and so while it is sized")
        self.even_switch.toggled.connect(lambda on: self._take_type(self._family(), on))
        self._row("Shape", segmented([self.box_button, self.oval_button]), self.even_switch)
        self._fills.append(self._fill_type)
        self._colour("Of its line and its label")
        self.line_combo = line_style_combo("-", "Of its line")
        self.line_combo.activated.connect(lambda _at: self._take(linestyle=self.line_combo.currentData()))
        self._fills.append(lambda: _choose(self.line_combo, self.annotation.get("linestyle", "-")))
        self.width_box = self._number(width_spin(1.5), "linewidth", 0.5, 10, " pt", "How wide its line is")
        self._row("Line", self.line_combo, self.width_box)
        self.fill_combo = self._colours("facecolor", "Within its line", none="None")
        self.add_row("Fill", self.fill_combo)
        self.opacity_box = self._number(
            QSpinBox(), "alpha", 5, 100, "%", "How solid it is over the picture", times=100, step=10
        )
        self.add_row("Opacity", self.opacity_box)
        self.label_edit = self._words("label", "Written beside its middle")
        self.label_edit.setPlaceholderText("None")
        self.add_row("Label", self.label_edit)
        self._place("Centre", "its middle", "center_x", "center_y")

        located = self.pane.current_wcs is not None
        kept_so = not located or self.annotation.get("unit", "pixels") == "arcsec"
        self._in_an_arcsec = 1.0 if kept_so else self.pane.pixels_per_arcsec()  # (of what the sides are kept in)
        self.side_boxes = []
        for key, tip in (("width", "How wide it is, along its own axis"), ("height", "How high it is, across that")):
            box = DecimalSpinBox()
            box.setRange(0.1, 1e7)
            box.setDecimals(1)
            box.setSuffix("″" if located else " px")
            box.setAccessibleName(key.capitalize())
            box.setToolTip(tip + (", in arcsec" if located else ", in pixels"))
            box.setKeyboardTracking(False)
            box.valueChanged.connect(lambda value, key=key: self._take_side(key, value))
            self.side_boxes.append(box)
        self._row("Size", *self.side_boxes)
        self.angle_box = self._number(
            DecimalSpinBox(), "angle", -360, 360, "°", "How far it is turned, anticlockwise", step=5
        )
        self.angle_box.setDecimals(1)
        self.angle_label = self.add_row("Angle", self.angle_box)
        self._fills.append(self._fill_sides)

    # ---------------------------------------------------------- its fields
    def _row(self, name, *fields):
        """``fields`` side by side."""
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        for field in fields:
            row.addWidget(field, 0 if isinstance(field, Switch) else 1)
        self.add_row(name, row).setBuddy(fields[0])

    def _words(self, key, tip):
        field = QLineEdit()
        field.setToolTip(tip)
        field.textEdited.connect(lambda text: self._take(**{key: text}) if text.strip() or key != "text" else None)

        def fill():
            if field.text() != self.annotation.get(key, ""):
                field.setText(self.annotation.get(key, ""))

        self._fills.append(fill)
        return field

    def _colour(self, tip):
        self.color_combo = self._colours("color", tip)
        self.casing_switch = Switch("Dark edge")
        self.casing_switch.setToolTip(CASING_TIP)
        self.casing_switch.toggled.connect(lambda on: self._take(casing=on))
        self._row("Colour", self.color_combo, self.casing_switch)

        def fill():
            self.casing_switch.setText(casing_name(self.annotation["color"]))
            self.casing_switch.setChecked(bool(self.annotation.get("casing")))

        self._fills.append(fill)

    def _colours(self, key, tip, none=None):
        combo = color_combo(COLORS, None, tip)
        if none is not None:
            combo.insertItem(0, none)

        def fill():
            value = self.annotation.get(key)
            _choose(combo, None if none is not None and value == "none" else value)

        combo.activated.connect(lambda _at: self._take_colour(key, combo.currentData()))
        self._fills.append(fill)
        return combo

    def _number(self, box, key, least, most, suffix, tip, times=1, step=None):
        box.setRange(least, most)
        box.setSuffix(suffix)
        box.setToolTip(tip)
        box.setKeyboardTracking(False)  # (a number half typed changes nothing)
        if step is not None:
            box.setSingleStep(step)
        usual, whole = DEFAULTS[self.kind][key], isinstance(box, QSpinBox)
        box.valueChanged.connect(lambda value: self._take(**{key: value / times if times != 1 else value}))

        def fill():
            value = self.annotation.get(key, usual) * times
            box.setValue(round(value) if whole else value)

        self._fills.append(fill)
        return box

    def _pressed(self, word, key, value):
        button = QPushButton(word)
        button.setCheckable(True)
        button.clicked.connect(lambda on: self._take(**{key: value if on else "normal"}))
        self._fills.append(lambda: button.setChecked(self.annotation.get(key) == value))
        return button

    def _place(self, name, of, x, y):
        fields = PlaceFields(self.pane, of)
        fields.placed.connect(lambda px, py: self._take(**{x: px, y: py}))
        fields.refused.connect(self._say)
        self.add_row(name, fields).setBuddy(fields.fields[0])
        self._fills.append(lambda: fields.show_place(self.annotation[x], self.annotation[y]))
        setattr(self, f"{x}_fields", fields)

    def _fill(self):
        """Every field shows what is so."""
        self._filling = True
        try:
            for fill in self._fills:
                fill()
        finally:
            self._filling = False
        self.set_title(self._title())

    def _say(self, problem):
        self.note.setText(problem)
        set_tone(self.note, "error" if problem else None)
        self.note.setVisible(bool(problem))

    # --------------------------------------------------------- the shape's
    def _family(self):
        return "rectangle" if self.annotation["type"] in ("rectangle", "square") else "ellipse"

    def _fill_type(self):
        box = self._family() == "rectangle"
        (self.box_button if box else self.oval_button).setChecked(True)
        self.even_switch.setText("Square" if box else "Circle")
        self.even_switch.setChecked(self.annotation["type"] in EVEN)

    def _take_type(self, family, even):
        if self._filling:
            return
        width = self.annotation["width"]
        self._take(
            type=EVEN_ONE[family] if even else family, height=width if even else self.annotation.get("height", width)
        )
        self.annotation.pop("was_square", None)  # (of an image that is turned)
        self._fill()

    def _fill_sides(self):
        for box, key in zip(self.side_boxes, ("width", "height")):
            box.setValue(self.annotation.get(key, self.annotation["width"]) / self._in_an_arcsec)
        self.side_boxes[1].setVisible(self.annotation["type"] not in EVEN)
        for widget in (self.angle_label, self.angle_box):
            widget.setVisible(self.annotation["type"] in TURNS)

    def _take_side(self, key, value):
        value *= self._in_an_arcsec
        self._take(**({"width": value, "height": value} if self.annotation["type"] in EVEN else {key: value}))

    # ------------------------------------------------------------ changing
    def _take(self, **what):
        """The annotation is changed as the user has set a field."""
        if self._filling:
            return
        if not self._changed:
            self._changed = True
            self.pane.annotation_checkpoint()
        self.annotation.update(what)
        self.pane.annotation_edited(self.kind, self.annotation, by=self)

    def _take_colour(self, key, color):
        if key == "facecolor":
            self._take(fill=color is not None, facecolor=color or "none")
        else:
            self._take(**{key: color})
        self._fill()  # (its edge is the other of dark and light, it may be)

    def _reset(self):
        """(What it says, and how it lies, stays.)"""
        look = {key: value for key, value in DEFAULTS[self.kind].items() if key not in ("unit", "angle", "label")}
        self._take(**look)
        self._fill()

    # ---------------------------------------------------- coming and going
    def open_beside_it(self):
        """Beside the annotation on the canvas."""
        canvas = self.pane.canvas
        outline = QPolygonF(self.pane.annotation_outline(self.kind, self.annotation))
        box = outline.boundingRect().toAlignedRect().adjusted(-SPACE_S, -SPACE_S, SPACE_S, SPACE_S) & canvas.rect()
        self._beside = QWidget(canvas)
        self._beside.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._beside.setGeometry(box if not box.isEmpty() else QRect(canvas.rect().center(), canvas.rect().center()))
        self._beside.show()
        self.open_at(self._beside, "right")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self._changed:
            self._changed = False
            self.pane.take_back_annotation(by=self)
        super().keyPressEvent(event)  # (which puts it away)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.pane.annotation_card_gone(self)
        if self._beside is not None:
            self._beside.deleteLater()
            self._beside = None
        self.deleteLater()
