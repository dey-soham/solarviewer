"""
The card of the tool in the hand, over the picture: what the tool can be set to,
what to do with it now, and Done. The picture keeps its size under it.

A page has one card, for all of its panes: they share the tool, and the card
stands over the pane that is worked on. What it has for each tool (a ToolPart)
is made when the tool is first taken.
"""

from PyQt5.QtCore import QPoint, QRect, QSettings, Qt
from PyQt5.QtGui import QPolygonF
from PyQt5.QtWidgets import QAbstractButton, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..tools import RegionMode
from ..tools.annotation_model import moved
from ..tools.measuring import PROFILE, RULER
from ..tools.ruler import LEGS
from ..ui.controls import Glide, Switch
from ..ui.styles import SPACE_M, SPACE_S
from ..ui.widgets import segmented
from ..utils.saved_settings import saved
from .floating import Floating

MOVE, REGION, ANNOTATE = "move", "region", "annotate"

# What to do now, by the tool and how far one is with it
LINES = {
    MOVE: {
        "": "Drag to move, scroll to zoom, double-click to go closer",
        "all": "Drag the region to move it, or the picture beside it",  # (one is chosen, and all of it in view)
        "edge": "Drag to move the picture, or the region by its edge",  # (one has gone closer, into it)
    },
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
        "round it": "Drag its centre or an end, or click for another",
    },
    ANNOTATE: {
        "text": "Click where the text goes, and type",
        "arrow": "Drag from its tail to its head",
        "rectangle": "Drag to draw a box. Shift keeps it square.",
        "ellipse": "Drag to draw an oval. Shift keeps it round.",
        "typing": "Enter keeps the text, Esc drops it",
        "chosen": "Drag to move it, double-click to change it",
        "several": "Drag to move them. Shift+Click adds one, or takes one out.",
    },
}

# Arrow key -> the way it moves what is chosen
WAYS = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, 1), Qt.Key_Down: (0, -1)}

EDGE = 12  # pixels from the edge of the picture to the card
SMALL = 4  # a picture less high than so many cards has the card beside it, as far as its pane has room there
LOW = 240  # pixels: over a pane less high than that it is in one row, which may reach over the next pane
NEAR = 24  # the pointer at work this close to the card has it go to the other edge
PAD = 6  # round the controls: 28 high they make a card of 40
WORDS = 2 + SPACE_M  # from the left of a row of segments to the words of the first
NO_LIMIT = 16777215  # (Qt's QWIDGETSIZE_MAX)
RISE = 4  # pixels it comes up by as the tool is taken
RISE_MS = 160
KEEP_DRAWING = "regions/keep_drawing"


class ToolPart:
    """What the card has for one tool: ``options`` at its left, which are what
    the tool can be set to, ``look`` after them for more of those, and ``deeds``
    before Done, which is what can be done with what is drawn. ``refresh(pane)``
    has them show what is so in ``pane``."""

    alone = False  # whether the line stands without them just now

    def __init__(self):
        self.options, self.look, self.deeds = row_of(), row_of(), row_of()

    def taken(self, pane):
        """The tool has just been taken."""

    def refresh(self, pane):
        pass

    def make_narrow(self, narrow):
        """The card is on a small pane: only what has to be on it stays there."""


def row_of(*widgets):
    """``widgets`` side by side, as one."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SPACE_S)
    for widget in widgets:
        layout.addWidget(widget)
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
                ("rect_action", "Rectangle", "Rectangle (B): with Shift a square"),
                ("ellipse_action", "Ellipse", "Ellipse (E): with Shift a circle"),
            ),
            lambda name: getattr(card.pane, name).trigger(),
        )
        self.options.layout().addWidget(shapes)
        self.keep = Switch("Keep drawing")
        self.keep.setToolTip("The tool stays in the hand after a region is drawn, to draw several")
        self.keep.toggled.connect(lambda on: QSettings("SolarViewer", "SolarViewer").setValue(KEEP_DRAWING, on))
        self.deeds.layout().addWidget(self.keep)

    def taken(self, pane):
        pane.find_the_sun_ahead()  # (the page Measure gives the place of a region as soon as it is drawn)

    def refresh(self, pane):
        for name, button in self.buttons.items():
            button.setChecked(getattr(pane, name).isChecked())
        self.keep.setChecked(keeps_drawing())
        self.alone = any(layer.hint for layer in pane.series_layers)  # (its window has asked for one)


def keeps_drawing():
    """Whether the Region tool stays in the hand after a region is drawn."""
    return saved(KEEP_DRAWING, False)


class RulerPart(ToolPart):
    def __init__(self, card):
        super().__init__()
        self.legs = Switch("Δx, Δy")
        self.legs.setToolTip("Draw how far the line goes along the rows and the columns of the image")
        self.legs.toggled.connect(lambda on: self._show_legs(card, on))
        self.options.layout().addWidget(self.legs)
        self.copy = quiet("Copy", "Copy what the ruler measures: a spreadsheet takes it as cells", lambda: card.pane.copy_ruler())
        self.remove = quiet("Remove", "Remove the ruler (Delete). Undo brings it back", lambda: card.pane.remove_line(RULER))
        self.deeds.layout().addWidget(self.copy)
        self.deeds.layout().addWidget(self.remove)

    @staticmethod
    def _show_legs(card, on):
        QSettings("SolarViewer", "SolarViewer").setValue(LEGS, on)
        card.pane.refresh_measurements()

    def refresh(self, pane):
        self.legs.setChecked(pane.shows_legs())
        for button in (self.copy, self.remove):
            button.setEnabled(pane._ruler_ends is not None)


class ProfilePart(ToolPart):
    def __init__(self, card):
        super().__init__()
        ways, self.buttons = choice(
            (
                ("line", "Along a line", "The values from one end of a line to the other"),
                ("radial", "Through a centre", "The values either way from a point: from its middle outwards"),
            ),
            lambda way: card.pane.set_profile_way(way),
        )
        self.options.layout().addWidget(ways)

    def refresh(self, pane):
        self.buttons[pane._profile_method].setChecked(True)


def _annotate_part(card):
    from ..tools.annotation_ui import AnnotatePart  # (which is made of the parts here)

    return AnnotatePart(card)


PARTS = {REGION: RegionPart, RULER: RulerPart, PROFILE: ProfilePart, ANNOTATE: _annotate_part}


def quiet(word, tip, do):
    """A button without a ground until the pointer is on it."""
    button = QPushButton(word)
    button.setObjectName("GhostButton")
    button.setToolTip(tip)
    button.clicked.connect(lambda _on: do())
    return button


class ToolCard(Floating):
    """The card of a page. It stands at the upper edge of the picture, in its
    middle, or at the lower edge where it would cover what is worked on: it goes
    there, too, when the pointer comes to it with something in the hand. Dragged
    by its ground it stays where it is put; a double-click puts it back."""

    def __init__(self, page):
        super().__init__(page)
        self.setObjectName("ToolCard")
        self._tool = None
        self._parts = {}
        self._low = False  # whether it stands at the lower edge
        self._gave_way = False
        self._fitted = self._balanced = None  # what its rows were arranged for, and the line in them
        layout = QVBoxLayout(self)
        layout.setContentsMargins(PAD, PAD, PAD, PAD)
        layout.setSpacing(PAD)
        self._rows = [QHBoxLayout() for _ in range(3)]
        for row in self._rows:
            row.setSpacing(SPACE_M)
            layout.addLayout(row)
        self.line = QLabel(self)
        self.line.setObjectName("Label")
        self.done_button = QPushButton("Done", self)
        self.done_button.setToolTip("Done (Esc): back to the tool Move")
        self.done_button.clicked.connect(lambda: self.pane.end_tool())
        self._rise = Glide(self, self._lift, RISE_MS)

    # ------------------------------------------------------ what it shows
    def show_tool(self, pane):
        """What the tool in the hand of ``pane`` is and does now; away with the
        card for Move, or where there is no picture."""
        tool = pane.tool_in_hand()
        if pane is not self.pane and pane.profile_panel is not None:
            pane.profile_panel.raise_()
        self.follow(pane)
        if tool == MOVE or not self.picture_seen():
            if tool == MOVE:
                self._tool = None
            self.hide()
            return
        taken = tool != self._tool
        self._tool = tool
        part = self._parts.get(tool)
        if part is None:
            part = self._parts[tool] = PARTS[tool](self)
            for row in (part.options, part.look, part.deeds):
                row.setParent(self)
            its = [button for row in (part.options, part.look, part.deeds) for button in row.findChildren(QAbstractButton)]
            for button in (*its, self.done_button):  # (a click leaves the keys to the picture)
                button.setFocusPolicy(Qt.FocusPolicy(button.focusPolicy() & Qt.TabFocus))
            self.setTabOrder(its[-1], self.done_button)  # (last for Tab, as it stands)
        if taken:
            part.taken(pane)
        part.refresh(pane)
        for name, other in self._parts.items():
            for row in (other.options, other.look, other.deeds):
                row.setVisible(name == tool and row.layout().count() > 0 and not other.alone)
        self.line.setText(pane.tool_line())
        if taken:
            self._low = self._gave_way = False
        self._fit()
        self._balance()
        self.place()
        if not self.isVisible():
            self.show()
            self._rise.go(0.0, 1.0)
        self.raise_()

    def picture_changed(self):
        if self._tool is not None:
            self.show_tool(self.pane)

    def _rooms(self):
        """How wide the picture is, the pane, and what a single row has: all the
        panes, over one that is low."""
        canvas = self.pane.canvas
        pane, all_panes = (widget.width() - 2 * SPACE_S for widget in (canvas, self.parentWidget()))
        return self.picture_area().width(), pane, all_panes if canvas.height() < LOW else pane

    def _fit(self):
        """In the first of its arrangements that the picture has room for, or the
        pane; over a low one it rather reaches over the next in a single row than over
        most of the picture in several. The line has room for the longest there is for
        the tool: the card stays as it is while one goes from step to step."""
        part, letters = self._parts[self._tool], self.line.fontMetrics()
        lines = {*LINES[self._tool].values(), self.line.text()}
        widest = max(map(letters.horizontalAdvance, lines)) + 2
        rooms = self._rooms()
        fitted = self._tool, part.alone, widest, rooms
        if fitted == self._fitted:
            return
        self._fitted = fitted
        picture, pane, in_a_row = rooms
        in_one, in_two, in_three, folded, silent, silent_in_rows = self._arrangements(part)
        for rows, room in (
            (in_one, picture), (in_two, picture), (in_two, pane), (in_three, pane), (folded, pane), (silent, in_a_row),
            (silent_in_rows, pane),
        ):
            says = rows not in (silent, silent_in_rows)
            part.make_narrow(rows is folded or not says)
            self.line.setVisible(says)
            self.line.setAlignment(Qt.AlignVCenter | (Qt.AlignHCenter if rows is in_one else Qt.AlignLeft))
            self.line.setWordWrap(rows is folded)
            self.line.setIndent(0 if rows is in_one else WORDS)
            self.line.setMinimumSize(0 if rows is folded else widest + self.line.indent(), 0)
            self.line.setMaximumSize(NO_LIMIT, NO_LIMIT)
            self._fill(rows)
            if rows is folded and not self._fold(
                lines, max(row.sizeHint().width() for row in self._rows[:len(rows) - 1]), room - 2 * PAD
            ):
                continue
            if self.sizeHint().width() <= room:
                break
        self.resize(self.sizeHint())

    def _arrangements(self, part):
        """The rows of all that is on it: from one row to where the line is folded,
        and to where there is none, which the window's foot has then: in one row, and
        in several. None takes the room that is left over in a row."""
        options, look, deeds, line, done = part.options, part.look, part.deeds, self.line, self.done_button
        two = look.layout().count() > 0
        return (
            [[options, look, line, deeds, done]],
            [[options, look, None, done], [line, deeds]] if two else [[options, None, deeds, done], [line]],
            [[options, None, deeds, done], [look, None], [line]],
            [*([[options, None], [look, None, deeds]] if two else [[options, None, deeds]]), [line, done]],
            [[options, look, deeds, done]],
            [[options, None], [look, None], [deeds, None, done]],
        )

    def _fill(self, rows):
        for number, layout in enumerate(self._rows):
            while layout.count():
                layout.takeAt(0)
            for widget in rows[number] if number < len(rows) else ():
                if widget is None:
                    layout.addStretch(1)
                elif widget is self.line or not widget.isHidden():
                    layout.addWidget(widget, int(widget is self.line))
        self.layout().activate()

    def _fold(self, lines, rest, room):
        """The line takes two rows of text beside Done, in the width of the ``rest``
        if that will do for all the ``lines`` of the tool, or in a little more of the
        ``room``. False if they would take more of them."""
        done = WORDS + SPACE_M + self.done_button.sizeHint().width()
        widths, two = range(rest - done, max(rest, room) - done + 1), self._height(NO_LIMIT, ["A\nA"])
        width = next((width for width in widths if self._height(width, lines) <= two), None)
        if width is None:
            return False
        self.line.setFixedSize(WORDS + width, two)
        self.layout().activate()
        return True

    def _height(self, width, lines):
        """Of the highest of the ``lines``, folded in this ``width``."""
        letters, box = self.line.fontMetrics(), QRect(0, 0, width, NO_LIMIT)
        return max(letters.boundingRect(box, Qt.TextWordWrap, line).height() for line in lines)

    def _balance(self):
        """The rows of text of a line that is folded are about as long as each
        other: no word stands alone in the last."""
        width, words = self.line.minimumWidth() - WORDS, [self.line.text()]
        balanced = self.line.wordWrap(), width, *words
        if balanced == self._balanced:
            return  # (it is asked for with every step of a line that is dragged)
        self._balanced, spare = balanced, 0
        if self.line.wordWrap():
            high = self._height(width, words)
            while spare < width // 2 and self._height(width - spare - 1, words) <= high:
                spare += 1
        self.line.setContentsMargins(0, 0, spare, 0)

    def says_the_line(self):
        """Whether what is to be done now can be read on it."""
        return self.isVisible() and self.line.isVisible()

    # ------------------------------------------------------ where it stands
    def _place_at(self, low):
        """The upper left corner of the card at the upper or the lower edge: on the
        picture, or beside one so small that much of it would be under the card."""
        area, high = self.picture_area(), self.height()
        x = area.center().x() - self.width() // 2
        y = area.bottom() + 1 - EDGE - high if low else area.top() + EDGE
        if area.height() < SMALL * high:
            pane = self.over_canvas(self.pane.canvas.rect())
            if low:
                y = max(y, min(area.bottom() + 1 + EDGE, pane.bottom() + 1 - SPACE_S - high))
            else:
                y = min(y, max(area.top() - EDGE - high, pane.top() + SPACE_S))
        return self.kept_in(QPoint(x, y))

    def place(self):
        """Where it belongs now."""
        if self.pane is None or self._held is not None:
            return
        if self._free is not None:
            corner = self.free_place()
        else:
            corner = self._place_at(self._low)
            work = self.pane.worked_on()
            if work is not None:
                work, other = self.over_canvas(work), self._place_at(not self._low)
                if QRect(corner, self.size()).intersects(work) and not QRect(other, self.size()).intersects(work):
                    corner, self._low = other, not self._low
        # (the numbers beside the picture may have another width by a pixel or two)
        if (corner - self.pos()).manhattanLength() > 2 or not self.isVisible():
            self.put(corner)

    def picture_drawn(self):
        """The picture is as large as it is now: the card fits it, and stays over it."""
        self._fit()
        self._balance()
        self.place()

    def put_back(self):
        self._low = False
        self.place()

    def _lift(self, risen):
        """On its way up to its place."""
        if self._free is None and self._held is None:
            self.put(self._place_at(self._low) + QPoint(0, round(RISE * (1 - risen))))

    def keep_clear(self, place):
        """The pointer has something in the hand at ``place`` (of the widget the
        card is on): the card goes to the other edge if it is in the way. Once:
        who wants the card then can get to it."""
        if self._gave_way or not self.isVisible():
            return
        if self.geometry().adjusted(-NEAR, -NEAR, NEAR, NEAR).contains(place):
            self._gave_way, self._free = True, None
            self._low = self.geometry().center().y() < self.picture_area().center().y()
            self._rise.stop()
            self.put(self._place_at(self._low))

    def let_go(self):
        """Nothing is in the hand any more."""
        self._gave_way = False

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.pane.end_tool()
            return
        super().keyPressEvent(event)


class ToolCardMixin:
    """The tool in the hand of a pane, and the card of it.

    Part of :class:`RailMixin`; relies on the pane's attributes via ``self``.

    Host attributes/methods used:

    ``annotating``, ``annotation_checkpoint``, ``annotation_hold``,
    ``annotation_step``, ``_annot_changed``, ``_annot_undo``, ``canvas``,
    ``chosen_annotations``, ``edit_region``,
    ``_grab_at``, ``_measured_line``, ``measure_grab``, ``_nav_axes``,
    ``noise_box``, ``nudge_line``, ``page``, ``_profile_cut``, ``_profile_mode``,
    ``profile_panel``, ``profile_step``, ``region_in_view``, ``region_mode``, ``_region_layer``,
    ``_ruler_ends``, ``_ruler_mode``, ``ruler_step``, ``selected_annotation``,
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
        """What to do now with the tool in the hand, with the box of the noise, or
        for the window Light curves, in one line."""
        tool = self.tool_in_hand()
        asked = next((one.hint for one in (self.noise_box, *self.series_layers) if one.hint), "")
        if asked:
            return asked
        if tool == REGION:
            return LINES[tool]["rectangle" if self.region_mode == RegionMode.RECTANGLE else "ellipse"]
        steps = {
            MOVE: self.region_in_view, RULER: self.ruler_step, PROFILE: self.profile_step, ANNOTATE: self.annotation_step,
        }
        return LINES[tool][steps[tool]()]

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
        if page.tool_card is None and self.tool_in_hand() != MOVE:
            page.tool_card = ToolCard(page)
        if page.tool_card is not None:
            page.tool_card.show_tool(self)
        if self.profile_panel is not None and self._shown_card() is not None:
            self.profile_panel.make_way(page.tool_card.geometry())
        self._refresh_status_line()

    def tool_card_gives_way(self):
        """What the tool works on is somewhere else: its card stays off that, and the plot
        of a profile off the card."""
        card = self._shown_card()
        if card is not None:
            card.place()
            if self.profile_panel is not None:
                self.profile_panel.make_way(card.geometry())

    def _refresh_status_line(self):
        """It has the line where the picture has no room for it."""
        status_line = getattr(self.window(), "status_line", None)
        if status_line is not None:
            status_line.refresh()

    def place_tool_card(self):
        """The picture is drawn: the card stays over it, and the plot of a profile."""
        for one in (self._shown_card(), self.profile_panel):
            if one is not None:
                one.picture_drawn()
        self._refresh_status_line()

    def keep_card_clear(self, event):
        """The mouse ``event`` is of work on the picture."""
        gui = event.guiEvent
        for one in (self._shown_card(), self.profile_panel):
            if one is not None and gui is not None:
                one.keep_clear(self.canvas.mapTo(one.parentWidget(), gui.pos()))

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
        holds = self._grab_at, self.measure_grab, self.annotation_hold
        return any(hold(event) is not None for hold in holds)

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
        if tool in (RULER, PROFILE):
            return None if self._measured_line(tool) is None else tool
        if tool == ANNOTATE and self.selected_annotation is not None:
            return self.selected_annotation[1]
        return None

    def _move_chosen(self, chosen, dx, dy):
        if chosen in (RULER, PROFILE):
            self.nudge_line(chosen, dx, dy)
            return
        if chosen is self.selected_region:
            x1, y1, x2, y2 = chosen.corners
            self.edit_region(chosen, (x1 + dx, y1 + dy, x2 + dx, y2 + dy))
            return
        self.annotation_checkpoint()
        for kind, annotation in self.chosen_annotations:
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
