"""
The card of the tool in the hand, over the picture: what the tool can be set to,
what to do with it now, and Done. The picture keeps its size under it.

A page has one card, for all of its panes: they share the tool, and the card
stands over the pane that is worked on. What it has for each tool (a ToolPart)
is made when the tool is first taken.
"""

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPoint, QRect, QRectF, QSettings, Qt
from PyQt5.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QWidget

from ..tools import RegionMode
from ..tools.annotation_model import moved
from ..ui.controls import Glide, Switch
from ..ui.styles import RADIUS_LG, SPACE_L, SPACE_S, set_hand_cursor, theme_manager
from ..ui.widgets import segmented
from ..utils.saved_settings import saved

MOVE, REGION, RULER, PROFILE, ANNOTATE = "move", "region", "ruler", "profile", "annotate"

# What to do now, by the tool and how far one is with it
LINES = {
    MOVE: {"": "Drag to move, scroll to zoom, double-click to go closer"},
    REGION: {
        "rectangle": "Drag on the picture. Shift keeps it square.",
        "ellipse": "Drag on the picture. Shift keeps it round.",
    },
    RULER: {
        "begin": "Click where the line begins",
        "end": "Click where it ends. Shift keeps it level or upright.",
        "there": "Drag an end to change it, or click for another line",
    },
    PROFILE: {
        "begin": "Click where the line begins",
        "end": "Click where it ends. Shift keeps it level or upright.",
        "there": "Drag an end to change it, or click for another line",
        "centre": "Click on the centre",
        "round it": "Drag an end or the centre, or click for another centre",
    },
    ANNOTATE: {
        "text": "Click where the text goes, and type",
        "arrow": "Drag from its tail to its head",
        "rectangle": "Drag to draw a box. Shift keeps it square.",
        "ellipse": "Drag to draw an oval. Shift keeps it round.",
        "chosen": "Drag to move it, double-click to change it",
    },
}

# Arrow key -> the way it moves what is chosen
WAYS = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, 1), Qt.Key_Down: (0, -1)}

EDGE = 12  # pixels from the edge of the picture to the card
NEAR = 24  # the pointer at work this close to the card has it go to the other edge
PAD = 6  # round the controls: 28 high they make a card of 40
RISE = 4  # pixels it comes up by as the tool is taken
RISE_MS = 160
KEEP_DRAWING = "regions/keep_drawing"


class ToolPart:
    """What the card has for one tool: ``options`` at its left, which are what
    the tool can be set to, and ``deeds`` before Done, which is what can be done
    with what is drawn. ``refresh(pane)`` has them show what is so in ``pane``."""

    alone = False  # whether the line stands without them just now

    def __init__(self):
        self.options, self.deeds = _row(), _row()

    def refresh(self, pane):
        pass


def _row():
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SPACE_S)
    return row


def choice(named, choose):
    """Segments of the words ``named`` ((key, word, tip), ...), of which a click
    chooses one: ``choose(key)``. Returns them, and the buttons by their keys."""
    buttons = {}
    for key, word, tip in named:
        button = buttons[key] = QPushButton(word)
        button.setCheckable(True)
        button.setAutoExclusive(True)
        button.setToolTip(tip)
        button.clicked.connect(lambda _on, key=key: choose(key))
    return segmented(list(buttons.values())), buttons


class RegionPart(ToolPart):
    def __init__(self, card):
        super().__init__()
        shapes, self.buttons = choice(
            (
                ("rect_action", "Rectangle", "Rectangle (B)"),
                ("ellipse_action", "Ellipse", "Ellipse (E)"),
            ),
            lambda name: getattr(card.pane, name).trigger(),
        )
        self.options.layout().addWidget(shapes)
        self.keep = Switch("Keep drawing")
        self.keep.setToolTip("The tool stays in the hand after a region is drawn, to draw several")
        self.keep.toggled.connect(lambda on: QSettings("SolarViewer", "SolarViewer").setValue(KEEP_DRAWING, on))
        self.deeds.layout().addWidget(self.keep)

    def refresh(self, pane):
        for name, button in self.buttons.items():
            button.setChecked(getattr(pane, name).isChecked())
        self.keep.setChecked(keeps_drawing())
        self.alone = any(layer.hint for layer in pane.series_layers)  # (its window has asked for one)


def keeps_drawing():
    """Whether the Region tool stays in the hand after a region is drawn."""
    return saved(KEEP_DRAWING, False)


def _part(tool, card):
    """What the card has for ``tool``."""
    if tool == REGION:
        return RegionPart(card)
    return ToolPart()


class ToolCard(QFrame):
    """The card of a page. It stands at the upper edge of the picture, in its
    middle, or at the lower edge where it would cover what is worked on: it goes
    there, too, when the pointer comes to it with something in the hand. Dragged
    by its ground it stays where it is put; a double-click puts it back."""

    def __init__(self, page):
        super().__init__(page._grid_host)
        self.setObjectName("ToolCard")
        self.pane = None  # whose tool it shows
        self._tool = None
        self._parts = {}
        self._low = False  # whether it stands at the lower edge
        self._free = None  # where it was dragged to: parts of the room there is for it
        self._gave_way = False
        self._held = None  # by the mouse: where, on it
        self._dragged = False
        grid = self._grid = QGridLayout(self)
        grid.setContentsMargins(PAD, PAD, PAD, PAD)
        grid.setHorizontalSpacing(SPACE_L)
        grid.setVerticalSpacing(PAD)
        grid.setColumnStretch(1, 1)
        self.line = QLabel()
        self.line.setObjectName("Label")
        self.line.setAlignment(Qt.AlignCenter)
        self.done_button = QPushButton("Done")
        self.done_button.setToolTip("Done (Esc): back to the tool Move")
        self.done_button.clicked.connect(lambda: self.pane.end_tool())
        grid.addWidget(self.done_button, 0, 3)
        self._rise = Glide(self, self._lift, RISE_MS)
        self.setCursor(Qt.ArrowCursor)
        self.hide()

    # ------------------------------------------------------ what it shows
    def show_tool(self, pane):
        """What the tool in the hand of ``pane`` is and does now; away with the
        card for Move, or where there is no picture."""
        tool = pane.tool_in_hand()
        seen = pane.canvas.isVisibleTo(self.parentWidget()) and pane.current_image_data is not None
        self._follow(pane)
        if tool in (MOVE, ANNOTATE) or not seen:
            self._put_away(for_good=tool == MOVE)
            return
        taken = tool != self._tool
        self._tool = tool
        part = self._parts.get(tool)
        if part is None:
            part = self._parts[tool] = _part(tool, self)
            self._grid.addWidget(part.options, 0, 0)
            self._grid.addWidget(part.deeds, 0, 2)
            set_hand_cursor(self)
            for button in self.findChildren(QPushButton):
                button.setFocusPolicy(Qt.TabFocus)  # (a click leaves the keys to the picture)
        part.refresh(pane)
        for name, other in self._parts.items():
            for row in (other.options, other.deeds):
                row.setVisible(name == tool and row.layout().count() > 0 and not other.alone)
        self.line.setText(pane.tool_line())
        if taken:
            self._low = self._gave_way = False
        self._fit(tool)
        self.place()
        if not self.isVisible():
            self.show()
            self._rise.go(0.0, 1.0)
        self.raise_()

    def _put_away(self, for_good):
        if for_good:
            self._tool = None
        if self.isVisible():
            self.hide()
            self._repaint()

    def _follow(self, pane):
        if pane is self.pane:
            return
        if self.pane is not None and not sip.isdeleted(self.pane.canvas):
            self.pane.canvas.removeEventFilter(self)
        self.pane = pane
        pane.canvas.installEventFilter(self)

    def _fit(self, tool):
        """All in one row, or where the pane has no room for that the line under
        the rest. The line has the width of the longest there is for the tool:
        the card stays as it is while one goes from step to step."""
        letters = self.line.fontMetrics()
        widest = max(letters.horizontalAdvance(line) for line in {*LINES[tool].values(), self.line.text()})
        self.line.setMinimumWidth(widest + 2)
        room = self.pane.canvas.width() - 2 * SPACE_S
        for under in (False, True):
            self._grid.removeWidget(self.line)
            self._grid.addWidget(self.line, *((1, 0, 1, 4) if under else (0, 1)))
            self._grid.activate()
            if self.sizeHint().width() <= room:
                break
        self.resize(self.sizeHint())

    # ------------------------------------------------------ where it stands
    def _area(self):
        """The picture in the pane, in the places of the widget the card is on."""
        canvas = self.pane.canvas
        area = canvas.rect()
        if self.pane._nav_axes() is not None:
            area = self.pane._region_layer.axes_rect().toAlignedRect() & area
        return area.translated(canvas.mapTo(self.parentWidget(), QPoint(0, 0)))

    def _place_at(self, low):
        """The upper left corner of the card at the upper or the lower edge."""
        area, host = self._area(), self.parentWidget().rect()
        x = area.center().x() - self.width() // 2
        y = area.bottom() + 1 - EDGE - self.height() if low else area.top() + EDGE
        return self._kept_in(QPoint(x, y), host)

    def _kept_in(self, corner, host):
        right, foot = host.width() - SPACE_S - self.width(), host.height() - SPACE_S - self.height()
        return QPoint(max(SPACE_S, min(corner.x(), right)), max(SPACE_S, min(corner.y(), foot)))

    def place(self):
        """Where it belongs now."""
        if self.pane is None or self._held is not None:
            return
        host = self.parentWidget().rect()
        if self._free is not None:
            across, down = self._free
            corner = self._kept_in(QPoint(
                round(across * (host.width() - self.width())), round(down * (host.height() - self.height()))
            ), host)
        else:
            corner = self._place_at(self._low)
            work = self.pane.worked_on()
            if work is not None:
                work = work.translated(self.pane.canvas.mapTo(self.parentWidget(), QPoint(0, 0)))
                other = self._place_at(not self._low)
                if QRect(corner, self.size()).intersects(work) and not QRect(other, self.size()).intersects(work):
                    corner, self._low = other, not self._low
        # (the numbers beside the picture may have another width by a pixel or two)
        if (corner - self.pos()).manhattanLength() > 2 or not self.isVisible():
            self.move(corner)
            self._repaint()

    def _lift(self, risen):
        """On its way up to its place."""
        corner = self._place_at(self._low) if self._free is None else self.pos()
        self.move(corner + QPoint(0, round(RISE * (1 - risen))) if self._free is None else corner)
        self._repaint()

    def keep_clear(self, place):
        """The pointer has something in the hand at ``place`` (of the widget the
        card is on): the card goes to the other edge if it is in the way. Once:
        who wants the card then can get to it."""
        if self._gave_way or not self.isVisible():
            return
        if self.geometry().adjusted(-NEAR, -NEAR, NEAR, NEAR).contains(place):
            self._gave_way, self._free = True, None
            self._low = self.geometry().center().y() < self._area().center().y()
            self._rise.stop()
            self.move(self._place_at(self._low))
            self._repaint()

    def let_go(self):
        """Nothing is in the hand any more."""
        self._gave_way = False

    def _repaint(self):
        """All of the canvas under it: of a part the edges would show on a
        screen with a fractional scale."""
        if self.pane is not None:
            self.pane.canvas.update()

    # ---------------------------------------------------------- the events
    def eventFilter(self, _canvas, event):
        """The canvas has another size, or goes behind another page."""
        if event.type() in (QEvent.Resize, QEvent.Show, QEvent.Hide) and self._tool is not None and self.pane is not None:
            self.show_tool(self.pane)
        return False

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._held, self._dragged = event.pos(), False

    def mouseMoveEvent(self, event):
        if self._held is not None and event.buttons() & Qt.LeftButton:
            self._rise.stop()
            self._dragged = True
            self.move(self._kept_in(self.mapToParent(event.pos() - self._held), self.parentWidget().rect()))
            self._repaint()

    def mouseReleaseEvent(self, event):
        self._held = None
        if self._dragged:
            host = self.parentWidget()
            self._free = (
                self.x() / max(1, host.width() - self.width()), self.y() / max(1, host.height() - self.height())
            )

    def mouseDoubleClickEvent(self, event):
        self._free, self._low, self._held = None, False, None
        self.place()

    def wheelEvent(self, event):
        event.accept()  # (not one of the inspector or the page)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.pane.end_tool()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(theme_manager.palette["line"]), 1))
        painter.setBrush(QColor(theme_manager.palette["overlay"]))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), RADIUS_LG, RADIUS_LG)


class ToolCardMixin:
    """The tool in the hand of a pane, and the card of it.

    Part of :class:`RailMixin`; relies on the pane's attributes via ``self``.

    Host attributes/methods used:

    ``annotating``, ``annotation_checkpoint``, ``annotation_step``,
    ``_annot_changed``, ``_annot_undo``, ``canvas``, ``edit_region``,
    ``_grab_at``, ``_nav_axes``, ``page``, ``_profile_cut``, ``_profile_mode``,
    ``profile_step``, ``region_mode``, ``_region_layer``, ``_ruler_ends``,
    ``_ruler_mode``, ``ruler_step``, ``selected_annotation``,
    ``selected_annotation_outline``, ``selected_region``, ``series_layers``,
    ``set_region_mode``
    """

    def tool_in_hand(self):
        """One of MOVE, REGION, RULER, PROFILE and ANNOTATE."""
        if self.annotating:
            return ANNOTATE
        if self._ruler_mode:
            return RULER
        if self._profile_mode:
            return PROFILE
        return MOVE if self.region_mode == RegionMode.PAN else REGION

    def tool_line(self):
        """What to do now with the tool in the hand, in one line."""
        tool = self.tool_in_hand()
        if tool == REGION:
            asked = next((layer.hint for layer in self.series_layers if layer.hint), "")
            return asked or LINES[tool]["rectangle" if self.region_mode == RegionMode.RECTANGLE else "ellipse"]
        step = {RULER: self.ruler_step, PROFILE: self.profile_step, ANNOTATE: self.annotation_step}.get(tool)
        return LINES[tool][step() if step else ""]

    def worked_on(self):
        """The box, on the canvas, round what the tool in the hand works on;
        None for nothing."""
        tool, layer, region = self.tool_in_hand(), self._region_layer, self.selected_region
        if self._nav_axes() is None:
            return None
        points = []
        if tool == REGION and region is not None and not region.away:
            points = [*layer.to_widget(region.outline()), layer.turn_handle(region.corners, region.angle)[0]]
        elif tool in (RULER, PROFILE):
            line = self._ruler_ends if tool == RULER else self._profile_cut
            if line is not None:
                points = layer.to_widget([(line["x1"], line["y1"]), (line["x2"], line["y2"])])
        elif tool == ANNOTATE:
            points = self.selected_annotation_outline()
        if not points:
            return None
        return QPolygonF(points).boundingRect().toAlignedRect().adjusted(-SPACE_S, -SPACE_S, SPACE_S, SPACE_S)

    def refresh_tool_card(self):
        """The tool, or what is to be done with it, is another."""
        page = getattr(self, "page", None)
        if page is None or page.active_pane is not self:
            return
        if page.put_line is not None and self.tool_in_hand() != MOVE:
            page.put_line.leave()  # (it stands where the card comes)
        if page.tool_card is None:
            if self.tool_in_hand() == MOVE:
                return
            page.tool_card = ToolCard(page)
        page.tool_card.show_tool(self)

    def place_tool_card(self):
        """The picture is drawn: the card stays over it."""
        card = self._shown_card()
        if card is not None:
            card.place()

    def keep_card_clear(self, event):
        """The mouse ``event`` is of work on the picture."""
        card = self._shown_card()
        gui = event.guiEvent
        if card is not None and gui is not None:
            card.keep_clear(self.canvas.mapTo(card.parentWidget(), gui.pos()))

    def card_can_come_back(self):
        card = self._shown_card()
        if card is not None:
            card.let_go()

    def _shown_card(self):
        page = getattr(self, "page", None)
        card = page.tool_card if page is not None else None
        return card if card is not None and card.pane is self and card.isVisible() else None

    def end_tool(self):
        """Back to the tool Move, in every pane of the page."""
        self.set_region_mode(RegionMode.PAN)
        self.canvas.setFocus()

    def takes_hold(self, event):
        """Whether a press there with the tool Move takes hold of something
        drawn, instead of the picture."""
        return self._grab_at(event) is not None

    _nudged = None  # (what the arrow keys moved last, the change that was before the first of them)

    def nudge_chosen(self, event):
        """An arrow key moves what is chosen with its tool in the hand by a
        pixel of the image, with Shift by ten: all the presses in a row are one
        change to undo. False if the key is no arrow, or nothing is chosen."""
        way, ax = WAYS.get(event.key()), self._nav_axes()
        if way is None or ax is None:
            return False
        chosen = self._chosen_with_tool()
        if chosen is None:
            return False
        step = 10 if event.modifiers() & Qt.ShiftModifier else 1
        by = [
            step * part * (1 if high > low else -1)
            for part, (low, high) in zip(way, (ax.get_xlim(), ax.get_ylim()))
        ]
        before = self._annot_undo[-1] if self._annot_undo else None
        self._move_chosen(chosen, *by)
        if self._nudged is not None and self._nudged[0] is chosen and self._nudged[1] is before:
            del self._annot_undo[-1]
        else:
            self._nudged = chosen, self._annot_undo[-1]
        return True

    def _chosen_with_tool(self):
        """What is chosen of the things that the tool in the hand draws."""
        tool = self.tool_in_hand()
        if tool == REGION:
            region = self.selected_region
            return region if region is not None and not region.away else None
        if tool == ANNOTATE and self.selected_annotation is not None:
            return self.selected_annotation[1]
        return None

    def _move_chosen(self, chosen, dx, dy):
        if chosen is self.selected_region:
            x1, y1, x2, y2 = chosen.corners
            self.edit_region(chosen, (x1 + dx, y1 + dy, x2 + dx, y2 + dy))
            return
        kind, annotation = self.selected_annotation
        self.annotation_checkpoint()
        moved(kind, annotation, dx, dy)
        self._annot_changed()

    def put_region_tool_away(self):
        """A region is being drawn, to its end: the tool goes back to Move,
        unless several are to be drawn or something else has asked for it
        (which puts its own tool back). Whether it did."""
        if keeps_drawing() or any(layer.hint for layer in self.series_layers):
            return False
        self.set_region_mode(RegionMode.PAN)
        return True
