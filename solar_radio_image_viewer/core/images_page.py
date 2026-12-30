"""
The inspector's page Images, there while a tab shows more than one image: whether
they are in one picture, side by side or one of them alone, and of those side by
side what they are, what they follow each other on, what is drawn on all of them and
their numbers. What there is to say of a composite is in the part of the page that
its pane has (ui/layer_list.py).
"""

import math

from PyQt5.QtCore import QSettings, Qt
from PyQt5.QtGui import QFontMetricsF
from PyQt5.QtWidgets import (
    QGridLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.form import readable_number
from ..processing.regions import STATISTICS
from ..tools.image_stats import (
    FLUX, IMAGE_STATISTICS, IN_A_REGION, IN_AN_IMAGE, IN_THE_BOX, OF_THE_NOISE, SFU, flux_unit, names_of, tips_of
)
from ..ui.controls import Section, Switch, show_state
from ..ui.image_rows import ImageRows, PaneLine, PaneRow
from ..ui.styles import FONT_BODY, SPACE_L, SPACE_S, SPACE_XL, text_font
from ..ui.value_rows import HEAD, ValueRows, names_width, true_minus
from ..ui.widgets import discard, field_row, keeps_its_room, link_button, quiet_button, segmented, toggle_row
from ..utils.saved_settings import saved
from .compare import MAX_PANES, goes_alone, overlay_box, pane_name
from .compare_sync import SYNC_WAYS

# How the images are looked at
TOGETHER, BESIDE, ALONE = range(3)
WAYS = "Composite", "Side by side", "One image"
WAYS_TIPS = (
    "All of them in one picture",
    "Each in a picture of its own, all moved and zoomed together",
    "The image of this tab alone, the others wait (C goes to the composite and back)",
)
FOLLOW_TIPS = {
    "view": "Move or zoom one picture, and the others show the same part of the sky",
    "cursor": "A cross at the same place in every picture, with the value there in the line at the foot",
    "frames": "A step in one picture goes to the image nearest in time in the others",
    "range": "One range for all that show the same: what is equally bright looks equally bright",
}
NOBODY_FOLLOWS = "No two of the pictures follow each other now: “Link all” has them do so again"
# What is drawn on all of the pictures at once: the pane's own switch for it, what it is called, what it does
OVERLAYS = (
    ("beam", "Beam", "Draw the beam of every image that has one"),
    ("solar_disk", "Solar disk", "Draw the edge of the Sun on every picture"),
    ("sun_grid", "Solar grid", "Draw the Sun's longitudes and latitudes on every picture"),
    ("grid", "Coordinate grid", "Draw the coordinate grid on every picture"),
    ("scale_bar", "Scale bar", "Draw a scale bar and a compass on every picture"),
)

# Their numbers in the order of the page Measure, but for places: the first four are there without being asked for
OF_A_REGION = [key for key in IN_A_REGION if key == FLUX or key in STATISTICS]
OF_AN_IMAGE = [key for key in (*IN_AN_IMAGE, *IN_THE_BOX) if key in IMAGE_STATISTICS]
ALL_NUMBERS = "compare/all_numbers", False
NO_REGION = "Draw a region on one picture: those that follow it have it too, and here are its numbers"


class OneOf(QWidget):
    """Widgets in one place, of which one is there: as high as that is (a
    QStackedWidget is as high as the highest)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._current = None

    def addWidget(self, widget):
        holder = QWidget(self)  # (what it holds hides and shows itself)
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(widget)
        holder.setVisible(self._current is None)
        self._current = self._current or widget
        self.layout().addWidget(holder)

    def currentWidget(self):
        return self._current

    def setCurrentWidget(self, widget):
        if widget is not self._current:
            before, self._current = self._current, widget
            if before is not None:
                before.parentWidget().hide()
            widget.parentWidget().show()

    def removeWidget(self, widget):
        """``widget`` is not shown here any more; as with a QStackedWidget it stays a
        child until it is deleted."""
        holder = widget.parentWidget()
        holder.hide()
        widget.destroyed.connect(holder.deleteLater)
        if widget is self._current:
            self._current = None


class _Table(ValueRows):
    """The numbers ``keys`` of a few pictures, under their letters. One without the room
    for all its digits has fewer here; a click takes them all."""

    UNITS = "unit"  # the row of them, there while the pictures have different ones

    def __init__(self, keys, letters):
        self._values = {}  # by (key, column)
        super().__init__({self.UNITS: "Unit", **names_of(keys)}, tips_of(keys), heads=letters)
        for column in range(1, self.columnCount()):
            self.item(self._rows[self.UNITS], column).setData(HEAD, True)  # (it belongs to the letter over it)

    def fill(self, pictures, shown, of_flux):
        """``pictures`` as Numbers.show_of has them; the rows of ``shown`` are there.
        ``of_flux``: (the unit of the flux densities, how many Jy it is)."""
        for column, (numbers, unit) in enumerate(pictures, start=1):
            self.say(self.UNITS, unit, column=column)
            for key in shown:
                if key != self.UNITS:
                    value = numbers.get(key, math.nan) / (of_flux[1] if key == FLUX else 1)
                    self._values[key, column] = value
                    self.say(key, self._written(key, column), taken=f"{value:.9g}", column=column)
        if FLUX in self:
            self.name(FLUX, f"{names_of([FLUX])[FLUX]}, {of_flux[0]}")
        self.show_only(shown)

    def _written(self, key, column):
        """The number with as many digits as there is room for."""
        letters, room = QFontMetricsF(text_font(FONT_BODY)), self.room(self._rows[key], column) - SPACE_S
        for digits in (6, 5, 4, 3):
            text = readable_number(self._values.get((key, column), math.nan), digits)
            if letters.horizontalAdvance(true_minus(text)) <= room:
                break
        return text

    def _fit(self):
        for key, column in self._values:
            self.item(self._rows[key], column).setText(self._written(key, column))
        super()._fit()


class Numbers(QWidget):
    """The numbers ``keys`` of each picture under its letter, the names in the order of
    the page Measure. Where the pictures have not the room beside each other they are in
    two tables, or three, one under the other."""

    LEAST = 58  # pixels: what "−123.4" needs, and the gap to the next

    def __init__(self, keys, first):
        super().__init__()
        self._keys, self._first = keys, first  # ``first``: those that are there without being asked for
        self._letters, self._pictures, self._parts, self._shown, self.tables = [], [], [], [], []
        self.all = False  # all of them are there, not the ``first`` alone
        self.in_sfu = False  # the flux densities are, however small (RegionPanelMixin.flux_unit)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)

    def show_of(self, letters, pictures):
        """For each of the ``letters`` its numbers {key: value} and what they are in, or
        ({}, "") without one. Returns the unit that all have, "" if they have not one; None
        where there is no number to show."""
        self._letters, self._pictures = letters, pictures
        self.lay_out()
        units = {unit for numbers, unit in pictures if numbers}
        return None if not self._shown else units.pop() if len(units) == 1 else ""

    def lay_out(self):
        """The tables that there is room for, with all the numbers."""
        room = (self.width() - names_width(names_of(self._keys).values())) // self.LEAST
        under = math.ceil(len(self._letters) / max(room, 1))
        each = math.ceil(len(self._letters) / max(under, 1))
        parts = [self._letters[at : at + each] for at in range(0, len(self._letters), max(each, 1))]
        if parts != self._parts:
            # (made anew at each image of a series they would take longer than it does)
            for table in self.tables:
                discard(table)
            self._parts, self.tables = parts, [_Table(self._keys, letters) for letters in parts]
            for table in self.tables:
                self.layout().addWidget(table)
                table.show()  # (at once: Qt would do it after the next painting)
        known = [numbers for numbers, _unit in self._pictures if numbers]
        of_flux = flux_unit(*(numbers[FLUX] for numbers in known if FLUX in numbers), *[SFU] * self.in_sfu)
        shown = self._shown = [
            key for key in (self._keys if self.all else self._first)
            if any(math.isfinite(numbers.get(key, math.nan)) for numbers in known)
        ]
        if shown and len({unit for numbers, unit in self._pictures if numbers}) > 1:
            shown.insert(0, _Table.UNITS)
        for number, table in enumerate(self.tables):
            table.fill(self._pictures[number * each : (number + 1) * each], shown, of_flux)

    def text(self, key, letter):
        """What it says of ``key`` under this ``letter``."""
        part = next(part for part in self._parts if letter in part)
        return self.tables[self._parts.index(part)].text(key, 1 + part.index(letter))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width() and self._letters:
            self.lay_out()


def _of_region(pane):
    """(the numbers of the region selected in ``pane``, what they are in)."""
    if pane.selected_region is None or pane.stats_table.isHidden():
        return {}, ""
    found = pane.measured(pane.selected_region)
    return {**found.statistics, **({FLUX: found.flux} if math.isfinite(found.flux) else {})}, pane.value_unit()


def _of_image(pane):
    """(the numbers of the whole image of ``pane``, what they are in)."""
    if pane.image_stats_table.isHidden():
        return {}, ""
    radio = pane.image_kind() == "radio"  # (an image of light has no noise to speak of)
    return {key: value for key, value in pane.image_statistics.items() if radio or key not in OF_THE_NOISE}, pane.value_unit()


class PanesBlock(QWidget):
    """The pictures side by side on ``page``, and what is done to all of them."""

    def __init__(self, page):
        super().__init__()
        self._page = page
        self._numbers_due = False  # they are of what was there before: read as soon as they are seen
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_XL)
        for part in (self._pictures(), self._following(), self._drawn_on_all()):
            layout.addWidget(part)

        # The numbers of each: of the region, of the whole image
        self._region_table = Numbers(OF_A_REGION, OF_A_REGION[:4])
        self._image_table = Numbers(OF_AN_IMAGE, OF_AN_IMAGE[:4])
        self._region = Section("Region", aside="")
        self._region_hint = QLabel(NO_REGION)
        self._image = Section("Whole image", aside="")
        self._image_hint = QLabel("Loads with the images")
        for section, hint, table in (
            (self._region, self._region_hint, self._region_table), (self._image, self._image_hint, self._image_table),
        ):
            hint.setObjectName("Hint")
            hint.setWordWrap(True)
            section.body.addWidget(hint)
            section.body.addWidget(table)
            layout.addWidget(section)
        self.more_button = link_button("", self._turn_all, flush=True)
        self._image.body.addWidget(self.more_button, 0, Qt.AlignLeft)
        self._show_all(saved(*ALL_NUMBERS))

    # ------------------------------------------------------------ its parts
    def _pictures(self):
        page = self._page
        self.add_button = quiet_button("Add an image…", lambda: page.add_image())
        self.add_button.setAccessibleName("Add an image beside these")
        self.add_button.setToolTip("Open one more image beside these")
        keeps_its_room(self.add_button)
        section = Section("Images side by side", action=self.add_button)
        rows = self.rows = ImageRows(PaneRow, can_move=True)
        rows.picked.connect(lambda number: page.set_active_pane(page.slots[number]))
        rows.taken.connect(lambda number: page.enlarge(page.slots[number]))
        rows.remove_wanted.connect(lambda number: page.close_pane(page.slots[number]))
        rows.menu_wanted.connect(lambda number, place: page.frames[page.slots[number]].open_menu(place))
        rows.moved.connect(page.move_pane)
        section.body.addWidget(rows)
        self.places = []
        for size, action in page._layout_actions.items():
            if size > 1:
                button = QToolButton()
                button.setDefaultAction(action)  # (its icon, its tooltip, whether it can be)
                button.setAccessibleName(f"Room for {size} images")
                self.places.append(button)
        layouts = segmented(self.places, stretch=True)
        layouts.glides = False
        self.layout_row = field_row("Layout", layouts)
        section.body.addWidget(self.layout_row)
        return section

    def _following(self):
        page = self._page
        self.all_button = quiet_button("Link all", page.sync_all)
        self.all_button.setToolTip("Those that go their own way follow the others again")
        section = Section("Follow each other on", action=self.all_button)
        self.switches = {}  # by the ways of PaneSync.on
        for key, words, _default in SYNC_WAYS:
            switch = self.switches[key] = Switch(words)
            switch.setToolTip(FOLLOW_TIPS[key])
            switch.setAccessibleName(f"Follow each other on the {words.lower()}")
            switch.toggled.connect(lambda on, key=key: page.set_sync(key, on))
        section.body.addLayout(_two_columns(self.switches.values()))
        return section

    def _drawn_on_all(self):
        page = self._page
        section = Section("On every picture")
        self.full_axes_switch, self.colorbar_switch = Switch("Axes"), Switch("Colorbar")
        self.full_axes_switch.setToolTip("Draw every picture with its axes; off, it is the image alone")
        self.full_axes_switch.toggled.connect(page.set_full_axes)
        self.colorbar_switch.setToolTip("Draw a colorbar under every picture, with the ends of its range")
        self.colorbar_switch.toggled.connect(page.set_colorbar)
        self.overlay_switches = {}  # each on while all have it
        for name, words, tip in OVERLAYS:
            switch = self.overlay_switches[name] = Switch(words)
            switch.setToolTip(tip)
            switch.clicked.connect(lambda on, name=name: page.set_overlay(name, on))
        section.body.addLayout(_two_columns(
            (self.full_axes_switch, self.colorbar_switch, *self.overlay_switches.values())
        ))
        return section

    # -------------------------------------------------------- what it says
    def showEvent(self, event):
        super().showEvent(event)
        if self._numbers_due:
            self.refresh_stats()

    def refresh(self):
        """All that it says, as the pictures are now."""
        self.refresh_rows()
        self.refresh_following()
        self.refresh_overlays()
        self.refresh_stats()

    def refresh_rows(self):
        """What the pictures are now."""
        page, lines = self._page, []
        if page.layout_size == 1:
            return
        for number, pane in enumerate(page.slots):
            if pane is not None:
                words = " · ".join(filter(None, page.told(pane)))
                lines.append(PaneLine(number, page.letter(pane), words, *goes_alone(pane, page), pane_name(pane)))
        self.rows.show_lines(lines, page.slots.index(page.active_pane) if page.active_pane is not None else None)
        self.add_button.setVisible(len(page.panes) < MAX_PANES)
        there = [button for button in self.places if button.defaultAction().isEnabled()]
        for button in self.places:
            button.setVisible(button in there)  # (one with fewer places would have no room for them all)
        self.layout_row.setVisible(len(there) > 1)

    def refresh_following(self):
        """What they follow each other on, and whether any goes its own way. (Where all
        but one do, no switch has anything to do.)"""
        page = self._page
        linked = [pane for pane in page.panes if pane.linked]
        nobody = len(linked) < 2 <= len(page.panes)
        for key, switch in self.switches.items():
            show_state(switch, page.sync.on[key])
            switch.setEnabled(not nobody)
            switch.setToolTip(NOBODY_FOLLOWS if nobody else FOLLOW_TIPS[key])
        self.all_button.setVisible(len(linked) < len(page.panes))

    def refresh_overlays(self):
        """An overlay is on here while every picture that can have it has it."""
        for name, switch in self.overlay_switches.items():
            boxes = [overlay_box(pane, name) for pane in self._page.panes]
            boxes = [box for box in boxes if box.isEnabled()]
            switch.setChecked(bool(boxes) and all(box.isChecked() for box in boxes))

    def refresh_stats(self):
        """The numbers again, a column for each picture, as the page Measure of its
        pane has them. (Tables take a while: those that nobody sees wait until they
        are seen.)"""
        page = self._page
        self._numbers_due = not self.isVisible()
        if self._numbers_due or page.layout_size == 1:
            return
        letters = [page.letter(pane) for pane in page.panes]
        self._region_table.in_sfu = any(pane.flux_unit()[1] == SFU for pane in page.panes)
        for section, table, hint, of in (
            (self._region, self._region_table, self._region_hint, _of_region),
            (self._image, self._image_table, self._image_hint, _of_image),
        ):
            pictures = [of(pane) for pane in page.panes]
            unit = table.show_of(letters, pictures)
            section.set_aside(unit or "")
            table.setVisible(unit is not None)
            hint.setVisible(unit is None)
            if table is self._region_table:
                drawn = any(numbers for numbers, _unit in pictures)
                hint.setText("There are no values in the region: its pixels are blank" if drawn else NO_REGION)
        self.more_button.setVisible(not self._image_table.isHidden() or not self._region_table.isHidden())

    def _turn_all(self):
        self._show_all(not self._image_table.all)
        QSettings("SolarViewer", "SolarViewer").setValue(ALL_NUMBERS[0], self._image_table.all)

    def _show_all(self, on):
        """All that is known of the pictures is there, or what one looks for most."""
        for table in (self._region_table, self._image_table):
            table.all = on
            table.lay_out()
        self.more_button.setText("Fewer numbers" if on else "All numbers")
        self.more_button.setToolTip(
            "Those that one looks for most" if on else "The lowest value, the spread, the sum and the like, too"
        )


def _two_columns(switches):
    """The ``switches`` in two columns, row by row."""
    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(SPACE_S)
    grid.setVerticalSpacing(0)
    for number, switch in enumerate(switches):
        grid.addWidget(toggle_row(switch), number // 2, number % 2)
    for column in range(2):
        grid.setColumnStretch(column, 1)
    return grid


class ImagesPage(QWidget):
    """The page: how the images of the tab ``page`` are looked at, then what there is
    to say and to set of them that way."""

    def __init__(self, page):
        super().__init__()
        self._page = page
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_XL)
        self.ways = segmented(WAYS, stretch=True)
        self.ways.setProperty("tight", True)  # (its words share the room there is)
        self.ways.setAccessibleName("How the images are looked at")
        self._buttons = self.ways.findChildren(QPushButton)
        for button, tip in zip(self._buttons, WAYS_TIPS):
            button.setToolTip(tip)
        self.ways.chosen.connect(self.show_as)
        layout.addWidget(self.ways)
        self.waiting = QLabel()  # (what is said of the panes that are not seen)
        self.waiting.setObjectName("Hint")
        self.waiting.setWordWrap(True)
        layout.addWidget(self.waiting)
        self.panes = PanesBlock(page)
        layout.addWidget(self.panes)
        self.composites = OneOf()  # the LayersBlock of each pane
        layout.addWidget(self.composites)
        layout.addStretch()

    def layouts_of_blocks(self):
        """Of what is on it under the ways: their parts stand as far from each other as they do."""
        return [block.layout() for block in (self.panes, self.composites.currentWidget()) if block is not None]

    def way(self):
        """How the images are looked at now."""
        page = self._page
        if page.layout_size > 1 and page.enlarged is None:
            return BESIDE
        return TOGETHER if page.active_pane is not None and page.active_pane.composite_is_on() else ALONE

    def refresh(self):
        way, pane, others = self.way(), self._page.active_pane, len(self._page.panes) - 1
        self._buttons[way].setChecked(True)
        if any(button.hasFocus() for button in self._buttons):  # (as the arrows leave them: on the one that is chosen)
            self._buttons[way].setFocus()
        self.panes.setVisible(way == BESIDE)
        waits = "The other image waits" if others == 1 else f"The other {others} images wait"
        self.waiting.setText(f"{waits}: “{WAYS[BESIDE]}” shows {'both' if others == 1 else 'all'}")
        # (that they wait as a composite, its own block says already)
        told = pane is not None and pane.composite is not None and self._all_in_composite(pane)
        self.waiting.setVisible(way == ALONE and others > 0 and not told)
        self.composites.setVisible(pane is not None and pane.composite is not None and (way != BESIDE or pane.composite_is_on()))

    def show_as(self, way):
        """Look at the images this ``way``: the same ones, if it can be."""
        page, pane = self._page, self._page.active_pane
        if way != self.way():
            {TOGETHER: self._put_together, BESIDE: self._put_beside, ALONE: self._show_alone}[way](page, pane)
        self.refresh()  # (it may not have come to it)

    @staticmethod
    def _all_in_composite(pane):
        """Whether the images of the page are all in the composite of ``pane``."""
        there = {image.path for image in (*pane.composite.layers, *pane.composite.pictures)}
        return {one.source_path() for one in pane.images_beside()} <= there

    @staticmethod
    def _put_together(page, pane):
        """In one picture: the composite that waits, where it is of these images, or
        a new one of them."""
        waits = pane.composite is not None and not pane.composite_is_on()
        if page.layout_size == 1 or waits and ImagesPage._all_in_composite(pane):
            pane.show_composite(True)
        elif pane.shown_composite() is None or page.enlarged is None:
            pane.make_composite("page")
        if page.layout_size > 1 and page.enlarged is None and pane.shown_composite() is not None:
            page.enlarge(pane)

    @staticmethod
    def _put_beside(page, pane):
        """Each in a picture of its own, the composite of them waiting."""
        images = [image for _name, image in pane.images_of_composite()]
        if page.layout_size > 1:
            pane.show_composite(False)
            pane.see_as_before()
            page.enlarge(pane)  # (all of them again)
        else:
            page.window().open_beside(pane, images, anew=True)

    @staticmethod
    def _show_alone(page, pane):
        """The image of the pane, the others waiting: whole, where the composite was."""
        if pane.composite_is_on():
            pane.show_composite(False, whole=True)
        if page.layout_size > 1 and page.enlarged is None:
            page.enlarge(pane)
