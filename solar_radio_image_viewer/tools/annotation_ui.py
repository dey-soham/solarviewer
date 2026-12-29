"""
What the Annotate tool shows over the picture: the frames and handles of the
annotations that are chosen (a layer over the canvas), what its card has (what
to draw, its colour and size, and what can be done with what is chosen), and the
field text is typed into where it goes.

The annotations themselves are drawn by Matplotlib with the image
(``shape_annotations.py``); how the mouse works them is in
``tools/annotations.py``, the card beside one in ``tools/annotation_card.py``.
"""

from matplotlib.colors import to_hex
from PyQt5.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import (
    QColorDialog,
    QLineEdit,
    QMenu,
    QPushButton,
    QStyle,
    QStyleOptionFrame,
    QToolButton,
)

from ..core.tool_card import ToolPart, choice
from ..processing.sun_artists import outline_of
from ..shape_annotations import sun_has_a_place
from ..ui.icons import TILE, draw_tile, set_icon, tile_icon
from ..ui.styles import RADIUS_S, SPACE_S, SPACE_XL, SPACE_XS, theme_manager, themed
from .annotation_model import (
    ARROW,
    CASING_TIP,
    COLORS,
    EVEN,
    SHAPE,
    SOLAR_RADII,
    TOOL_NAMES,
    TOOLS,
    TURNS,
    casing_name,
    shape_angle,
    shape_box,
    size_of,
)
from .annotations import next_style, shared
from .geometry import box_outline
from .roi_stats import CASING, CHOSEN, CanvasOverlay

ICON = 16
FRAME = 4  # pixels from a text to the frame round it
GROUND = 190  # of 255: how much a field on the picture hides of it


# ---------------------------------------------------------------------------
# What is chosen
# ---------------------------------------------------------------------------

class AnnotationLayer(CanvasOverlay):
    """What is chosen of the annotations, over the canvas: a shape in its box
    with the squares that size it and the round one that turns it, an arrow with
    a round handle at each end, a text in a frame. Of several each has its frame
    alone. Painted in Qt: the Matplotlib figure is not drawn again for them."""

    def paintEvent(self, _event):
        pane = self._tab
        chosen = pane.chosen_annotations
        if not chosen or pane._nav_axes() is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setClipRect(self.axes_rect())
        for kind, one in chosen:
            if kind == SHAPE:
                self._shape(painter, one, len(chosen) == 1)
            elif kind == ARROW:
                for at in self.to_widget([(one["x1"], one["y1"]), (one["x2"], one["y2"])]):
                    self.draw_handle(painter, at, CHOSEN, round_=True)
            else:
                rect = self.text_rect(one)
                if rect is not None:
                    self._frame(painter, QPolygonF(rect.adjusted(-FRAME, -FRAME, FRAME, FRAME)))
        painter.end()

    def _shape(self, painter, shape, alone):
        corners, angle = shape_box(shape, self._tab.pixels_per_arcsec()), shape_angle(shape)
        self._frame(painter, QPolygonF(self.to_widget(box_outline(corners, angle))))
        if alone:
            self.draw_handles(
                painter, corners, angle, CHOSEN,
                indexes=(0, 1, 2, 3) if shape.get("type") in EVEN else None,
                knob=shape.get("type") in TURNS,
            )

    @staticmethod
    def _frame(painter, polygon):
        painter.setBrush(Qt.NoBrush)
        for colour, width in ((CASING, 3.0), (CHOSEN, 1.2)):
            painter.setPen(QPen(colour, width, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin))
            painter.drawPolygon(polygon)

    def text_rect(self, text):
        """Where a text annotation is drawn, in this layer's pixels; None
        before it has been drawn."""
        box = self._tab.annotation_text_box(text)
        if box is None:
            return None
        x0, y0, x1, y1 = box
        return QRectF(self.from_display(x0, y1), self.from_display(x1, y0))


# ---------------------------------------------------------------------------
# On the tool's card
# ---------------------------------------------------------------------------

class AnnotatePart(ToolPart):
    """What a press draws, circles round the Sun, the colour and the size of
    what is chosen and of the next ones; Undo, Delete, and a menu of the rest."""

    TIPS = {
        "text": "Text: click on the picture and type",
        "arrow": "Arrow: drag from its tail to its head. Shift points it in steps of 15°",
        "rectangle": "Box: drag to draw one. Shift makes it a square",
        "ellipse": "Oval: drag to draw one. Shift makes it round",
    }
    SIZE_NAMES = {"S": "Small", "M": "Medium", "L": "Large"}

    def __init__(self, card):
        super().__init__()
        self._card = card
        tools, self.tool_buttons = choice(
            [(name, word, self.TIPS[name]) for name, word in TOOL_NAMES.items()],
            lambda name: card.pane.set_annotation_tool(name),
        )
        self.sizes, self.size_buttons = choice(
            [(name, name, f"{word}: what is chosen, and the next ones") for name, word in self.SIZE_NAMES.items()],
            lambda name: card.pane.set_annotation_size(name),
        )
        self.sizes.setProperty("letters", "true")
        for name, button in self.size_buttons.items():
            button.setAccessibleName(f"Size {self.SIZE_NAMES[name].lower()}")
        self.radii_button = _opens("Solar radii", self._radii_menu())
        self.radii_button.setToolTip("Draw a circle round the Sun, so many solar radii large")
        self.color_button = _opens("", self._color_menu())
        self.color_button.setToolTip("Colour: of what is chosen, and of the next ones")
        self.color_button.setAccessibleName("Colour")
        self.color_button.setProperty("swatch", "true")
        self.color_button.setIconSize(QSize(SPACE_S + ICON, ICON))
        self.color_button.setFixedWidth(SPACE_S + ICON + SPACE_XL)  # (Qt has room for a word beside the arrow)
        self._color = None
        self.options.layout().addWidget(tools)
        for widget in (self.radii_button, self.color_button, self.sizes):
            self.look.layout().addWidget(widget)

        self.undo_button = _icon_button("undo-2", "Undo (Ctrl+Z)", lambda: card.pane.undo_annotation())
        self.delete_button = _icon_button("trash-2", "Delete what is chosen (Delete)", lambda: card.pane.delete_annotation())
        self.more_button = _icon_button("ellipsis", "More: redo, duplicate, properties, delete all")
        self.more_button.setPopupMode(QToolButton.InstantPopup)
        self.more_button.setMenu(self._more_menu())
        for button in (self.undo_button, self.delete_button, self.more_button):
            self.deeds.layout().addWidget(button)
        self.deeds.layout().setSpacing(2)
        themed(self.color_button, lambda _palette: self._show_color())

    def make_narrow(self, narrow):
        self.radii_button.setVisible(not narrow)
        self.radii_action.setVisible(narrow)
        self.look.layout().setSpacing(SPACE_XS if narrow else SPACE_S)

    def _radii_menu(self):
        menu = QMenu(self.options)
        why = menu.addAction("The Sun is not on this image")
        why.setEnabled(False)
        circles = [menu.addAction(f"{multiplier:g} R☉") for multiplier in SOLAR_RADII]
        for multiplier, action in zip(SOLAR_RADII, circles):
            action.triggered.connect(
                lambda _on, multiplier=multiplier: self._card.pane.add_radius_circle(float(multiplier))
            )

        def look():
            there = sun_has_a_place(self._card.pane)
            why.setVisible(not there)
            for action in circles:
                action.setEnabled(there)

        menu.aboutToShow.connect(look)
        return menu

    def _color_menu(self):
        menu = QMenu(self.options)
        self.color_actions = {}
        for color in COLORS:
            action = self.color_actions[color] = menu.addAction(color.capitalize())
            action.triggered.connect(lambda _on, color=color: self._card.pane.set_annotation_look(color=color))
        menu.addAction("Other…").triggered.connect(lambda: self._other_color())
        menu.addSeparator()
        self.casing_action = menu.addAction("Dark edge")
        self.casing_action.setCheckable(True)
        self.casing_action.setToolTip(CASING_TIP)
        self.casing_action.triggered.connect(lambda on: self._card.pane.set_annotation_look(casing=on))
        menu.setToolTipsVisible(True)

        def swatches(palette):
            for color, action in self.color_actions.items():
                action.setIcon(tile_icon(color, palette["text_3"]))

        themed(menu, swatches)
        return menu

    def _other_color(self):
        color = QColorDialog.getColor(QColor(self._color), self._card.window(), "Colour of annotations")
        if color.isValid():
            self._card.pane.set_annotation_look(color=color.name())

    def _more_menu(self):
        """(The keys are the window's own: these only name them. Of two live
        actions with one key Qt would refuse both.)"""
        menu, pane = QMenu(self.deeds), lambda: self._card.pane
        self.redo_action = menu.addAction("Redo\tCtrl+Shift+Z")
        self.redo_action.triggered.connect(lambda: pane().redo_annotation())
        self.radii_action = menu.addMenu(self.radii_button.menu())  # (where there is no room for the button)
        self.radii_action.setText(self.radii_button.text())
        menu.addSeparator()
        self.properties_action = menu.addAction("Properties…")
        self.properties_action.triggered.connect(lambda: pane().show_annotation_properties())
        self.duplicate_action = menu.addAction("Duplicate")
        self.duplicate_action.triggered.connect(lambda: pane().duplicate_annotation())
        menu.addSeparator()
        self.all_action = menu.addAction("Select all")
        self.all_action.triggered.connect(lambda: pane().select_all_annotations())
        self.clear_action = menu.addAction("Delete all")
        self.clear_action.triggered.connect(lambda: pane().clear_annotations())
        return menu

    def refresh(self, pane):
        chosen, any_there = pane.chosen_annotations, bool(pane.annotation_count())
        self.tool_buttons[pane.annotation_tool].setChecked(True)
        kind, look = pane.selected_annotation or (TOOLS[pane.annotation_tool][0], None)
        if look is None:
            look = next_style(kind)
        size = size_of(kind, look)
        for name, button in self.size_buttons.items():
            button.setAutoExclusive(False)  # (else one is always on, though the size was typed)
            button.setChecked(name == size)
            button.setAutoExclusive(True)
        self.sizes.follow()  # (which finds the one that is on now that they are a choice again)
        self._color = look.get("color") or shared()["color"]
        self.casing_action.setText(casing_name(self._color))
        self.casing_action.setChecked(bool(look.get("casing")))
        self._show_color()
        for button, on in (
            (self.undo_button, bool(pane._annot_undo)), (self.delete_button, bool(chosen)),
            (self.redo_action, bool(pane._annot_redo)), (self.properties_action, len(chosen) == 1),
            (self.duplicate_action, bool(chosen)), (self.all_action, any_there), (self.clear_action, any_there),
        ):
            button.setEnabled(on)

    def _show_color(self):
        """The swatch, where the word of a button would begin: before an icon
        Qt leaves no room in one that has a menu."""
        if self._color is None:
            return
        ratio = self.color_button.devicePixelRatioF()
        room = QPixmap(round((SPACE_S + ICON) * ratio), round(ICON * ratio))
        room.setDevicePixelRatio(ratio)
        room.fill(Qt.transparent)
        painter = QPainter(room)
        inset = (ICON - TILE) / 2
        draw_tile(painter, QRectF(SPACE_S + inset, inset, TILE, TILE), [self._color], theme_manager.palette["text_3"])
        painter.end()
        self.color_button.setIcon(QIcon(room))


def _opens(word, menu):
    button = QPushButton(word)
    button.setObjectName("NavButton")
    button.setProperty("opens", "true")
    button.setMenu(menu)
    return button


def _icon_button(icon, tip, do=None):
    button = QToolButton()
    button.setAutoRaise(True)
    button.setToolTip(tip)
    button.setAccessibleName(tip.split(":")[0].split(" (")[0])
    if do is not None:
        button.clicked.connect(lambda _on: do())
    set_icon(button, icon, ICON)
    return button


# ---------------------------------------------------------------------------
# Typing text where it goes
# ---------------------------------------------------------------------------

class TextEditor(QLineEdit):
    """The field a text annotation is typed into, on the image where the
    text will be and in the colours it will have. Enter keeps what was typed,
    as does a click elsewhere; Esc drops it."""

    finished = pyqtSignal(bool)  # whether to keep what was typed
    MIN_WIDTH = 150

    def __init__(self, canvas):
        super().__init__(canvas)
        self.setPlaceholderText("Type, then Enter")
        self.setCursor(Qt.IBeamCursor)
        self._done = True
        self.clicked_away = False  # whether something else has the keys, as it was clicked
        self.textChanged.connect(self._fit)
        self.hide()

    def start(self, at, text, look, pixel_size):
        """Show the field with ``text`` so that its first letter stands at
        ``at`` (the canvas's pixels), as an annotation of this ``look``, in
        letters ``pixel_size`` high."""
        ground = QColor(to_hex(look.get("background") or outline_of(look["color"])))
        self.setStyleSheet(
            "QLineEdit, QLineEdit:hover, QLineEdit:focus {"
            f"font-size: {max(9, round(pixel_size))}px; "
            f"font-weight: {700 if look.get('fontweight') == 'bold' else 400}; "
            f"font-style: {'italic' if look.get('fontstyle') == 'italic' else 'normal'}; "
            f"color: {to_hex(look['color'])}; "
            f"background: rgba({ground.red()}, {ground.green()}, {ground.blue()}, {GROUND}); "
            f"border: 1px solid {CHOSEN.name()}; border-radius: {RADIUS_S}px; padding: 0px {SPACE_S}px;}}"
        )
        self._done = self.clicked_away = False
        self.setText(text)
        self.ensurePolished()
        self._fit()
        metrics = self.fontMetrics()
        height = self.height()
        left = self.textMargins().left() + self._padding() + 2
        baseline = (height + metrics.ascent() - metrics.descent()) / 2
        self.move(round(at.x() - left), round(at.y() - baseline))
        self.show()
        self.raise_()
        self.setFocus(Qt.MouseFocusReason)
        self.selectAll()

    def _padding(self):
        option = QStyleOptionFrame()
        self.initStyleOption(option)
        return self.style().subElementRect(QStyle.SE_LineEditContents, option, self).left()

    def _fit(self):
        metrics = self.fontMetrics()
        words = self.text() or self.placeholderText()
        height = max(self.sizeHint().height(), metrics.height() + 8)
        self.resize(max(self.MIN_WIDTH, metrics.horizontalAdvance(words) + 2 * self._padding() + 16), height)

    def active(self):
        return not self._done

    def finish(self, keep=True):
        if self._done:
            return
        self._done = True
        self.hide()
        self.finished.emit(keep)

    def end_typing(self):
        """A command is to have the picture as it is with what was typed
        (core/keys_home.take_what_is_typed)."""
        self.finish(True)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.finish(True)
        elif event.key() == Qt.Key_Escape:
            self.finish(False)
        else:
            super().keyPressEvent(event)
        event.accept()  # (the image's keys are not for what is typed)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() != Qt.PopupFocusReason:  # (its own menu, to paste)
            self.clicked_away = event.reason() == Qt.MouseFocusReason
            self.finish(True)
