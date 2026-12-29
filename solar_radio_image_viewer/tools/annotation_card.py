"""
What an annotation can be set to, on a card beside it: what it says, how it
looks, and where it is, in the coordinates of the image's axes.
"""

from PyQt5.QtCore import QPoint, QRect, Qt
from PyQt5.QtGui import QPolygonF
from PyQt5.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QSpinBox, QWidget

from ..core.floating import covered, middle_of
from ..dialogs.form import color_combo, line_style_combo, width_spin
from ..ui.card import Card
from ..ui.controls import Switch
from ..ui.icons import tile_icon
from ..ui.slider_field import SliderField
from ..ui.styles import SPACE_S, set_tone, theme_manager
from ..ui.widgets import DecimalSpinBox, segmented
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
from .place_fields import PlaceFields

WIDTH = 340


def _choose(combo, value):
    """``combo`` at ``value``; a colour that it has not (of an older session, or
    from the system's own window) joins it."""
    if combo.findData(value) < 0:
        combo.addItem(tile_icon(value, theme_manager.palette["text_3"]), str(value).capitalize(), value)
    combo.setCurrentIndex(combo.findData(value))


class AnnotationCard(Card):
    """What the annotation chosen in ``pane`` can be set to. It takes each change
    at once; all of them are one step to undo, which Esc takes back."""

    takes_back = True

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
        self.alpha_slider = SliderField(5, 100, 5, "%", "Opacity", usual=round(100 * DEFAULTS[SHAPE]["alpha"]))
        self.alpha_slider.setToolTip("How solid it is over the picture")
        self.alpha_slider.changed.connect(lambda value: self._take(alpha=value / 100))
        self._fills.append(lambda: self.alpha_slider.set_value(100 * self.annotation.get("alpha", DEFAULTS[SHAPE]["alpha"])))
        self.add_row("Opacity", self.alpha_slider)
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

    def _number(self, box, key, least, most, suffix, tip, step=None):
        box.setRange(least, most)
        box.setSuffix(suffix)
        box.setToolTip(tip)
        box.setKeyboardTracking(False)  # (a number half typed changes nothing)
        if step is not None:
            box.setSingleStep(step)
        usual, whole = DEFAULTS[self.kind][key], isinstance(box, QSpinBox)
        box.valueChanged.connect(lambda value: self._take(**{key: value}))

        def fill():
            value = self.annotation.get(key, usual)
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

    def place_at(self, widget, side="right", apart=SPACE_S):
        """On the side of the annotation where it covers least of that, and of the
        middle of the picture."""
        canvas, places = self.pane.canvas, []
        corner = canvas.mapToGlobal(QPoint(0, 0))
        middle = middle_of(self.pane._region_layer.axes_rect().toAlignedRect() & canvas.rect()).translated(corner)
        itself = QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size())
        for side in ("right", "left", "below", "above"):
            super().place_at(widget, side, apart)
            box = self.geometry()
            places.append((covered(box, itself), covered(box, middle), len(places), self.pos()))
        self.move(min(places)[3])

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
