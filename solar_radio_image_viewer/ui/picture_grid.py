"""
Many small pictures side by side: all the images of a series.

It knows nothing of images or panes: its owner (core/overview.py) says how the
pictures are arranged and what each one looks like, and hears from its signals
what the user wants. A picture is meant by a number, which it keeps however
they are arranged.

``Cells`` says where each one stands: one after the other in rows as long as
there is room for, or in a table with headings. ``PictureGrid`` paints those in
sight and no others, and takes the mouse and the keys: a folder can have a
hundred thousand.
"""

import math
from typing import NamedTuple

import numpy as np
from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFontMetrics,
    QImage,
    QKeySequence,
    QPainter,
    QPen,
    QPolygonF,
    QRegion,
    QTextOption,
    QWheelEvent,
)
from PyQt5.QtWidgets import QAbstractScrollArea, QApplication, QFrame, QToolTip

from .icons import draw_icon
from .styles import (
    FONT_CAPTION,
    RADIUS_S,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    text_font,
    theme_manager,
    themed,
)

CAPTION = 18  # px of the line under a picture
CAPTIONED = 64  # px: a narrower cell has none, whatever it says
LINE = 15  # px of a line of the headings
HEAD = 2 * LINE + SPACE_XS  # px that those of the columns take
TICK, SMALL_TICK = 18, 14  # px, the round tick of one that is selected
TICKED = 32  # px: smaller ones have no room for it, and are tinted
ROOMY = 48  # px: smaller ones have less ground round them, and the smaller tick
FRAMED = 20  # px: the empty place of smaller ones has no line round it, of which there would be too many
TAG = 16  # px, the height of the words on a picture
TAGGED = 80  # px: with less a mark stands there without its word
PLATED = 32  # px: and with less it has no ground of its own
SCROLL_MS = 30  # how often it scrolls while the mouse is held beyond its edge
NOTCH = 120  # of the wheel, in eighths of a degree
ONE_BY_ONE = 200  # pictures: of so many each is painted again by itself, of more all

ACROSS = {Qt.Key_Left: -1, Qt.Key_Right: 1}
DOWN = {Qt.Key_Up: -1, Qt.Key_Down: 1}
ENDS = {Qt.Key_Home: 0, Qt.Key_End: -1}
PAGES = {Qt.Key_PageUp: -1, Qt.Key_PageDown: 1}


class Headings(NamedTuple):
    """What stands beside and over a table of pictures."""

    rows: list  # a text for each row
    columns: list  # and for each column
    days: list  # what stands over those from a column on, "" where nothing new does


class Marks(NamedTuple):
    """What stands out: the numbers of the pictures, and in a word what each is."""

    highest: frozenset = frozenset()
    word: str = ""
    apart: frozenset = frozenset()
    apart_word: str = ""


class _Plan(NamedTuple):
    """How pictures of one size stand."""

    pad: int  # px round each: the ground that shows what it is
    gap: int  # px between two of these grounds
    caption: int  # px of the line under it, 0 without one
    head: tuple  # px that what is written beside them takes, and what is over them

    @property
    def clear(self):
        """px from the ground of one to the next picture: with more of them at the edge of the
        view a sliver of that is seen there."""
        return self.pad + self.gap


class Cells:
    """Where the pictures stand: ``table`` [row, column] has their numbers, -1
    where there is none. A cell is ``size`` (width, height) large, the next
    one ``step`` further on and the first one at ``corner``, in pixels of the
    whole sheet. ``flowing``: a row goes on in the next one."""

    def __init__(self, table, size, step, corner=(0, 0), flowing=True):
        self.table, self.size, self.step, self.corner, self.flowing = table, size, step, corner, flowing
        flat = table.ravel()
        self._filled = np.flatnonzero(flat >= 0)
        self.numbers = flat[self._filled]  # those there are, row by row
        self._place = np.full(int(flat.max(initial=-1)) + 1, -1)  # of each in the flat table
        self._place[self.numbers] = self._filled

    @staticmethod
    def columns_in(width, size, gap=2):
        """How many cells ``size`` wide are beside each other in this ``width``."""
        return max(1, (width + gap) // (size + gap))

    @classmethod
    def in_rows(cls, numbers, size, width, gap=2, corner=(0, 0)):
        """``numbers`` one after the other, as many beside each other as the
        ``width`` has room for. What is left of it goes between them, as far
        as they still stand together then."""
        columns = cls.columns_in(width, size[0], gap)
        rest = width - columns * size[0]
        apart = min(rest // (columns - 1), gap + size[0] // 6) if columns > 1 else gap
        table = np.full((max(1, -(-len(numbers) // columns)), columns), -1)
        table.flat[: len(numbers)] = numbers
        return cls(table, size, (size[0] + max(gap, apart), size[1] + gap), corner)

    @property
    def extent(self):
        """The width and height of the sheet."""
        return tuple(
            2 * corner + (many - 1) * step + size
            for corner, many, step, size in zip(self.corner, reversed(self.table.shape), self.step, self.size)
        )

    def holds(self, number):
        return 0 <= number < len(self._place) and self._place[number] >= 0

    def where(self, number):
        """The (row, column) of a picture."""
        return divmod(int(self._place[number]), self.table.shape[1])

    def rect(self, number):
        row, column = self.where(number)
        return QRect(
            self.corner[0] + column * self.step[0], self.corner[1] + row * self.step[1], *self.size
        )

    def corners(self, numbers):
        """The x and the y of the cells of many, as two arrays."""
        rows, columns = np.divmod(self._place[numbers], self.table.shape[1])
        return self.corner[0] + columns * self.step[0], self.corner[1] + rows * self.step[1]

    def lines(self, axis, first, last):
        """The rows (``axis`` 1) or columns (0) that the pixels from ``first``
        to ``last`` touch, as a slice."""
        corner, step = self.corner[axis], self.step[axis]
        low = -((corner + self.size[axis] - 1 - first) // step)
        return slice(max(0, low), max(0, (last - corner) // step + 1))

    def within(self, rect):
        """The numbers of the pictures whose cells ``rect`` touches."""
        block = self.table[self.lines(1, rect.top(), rect.bottom()), self.lines(0, rect.left(), rect.right())]
        return block[block >= 0]

    def outwards(self, rect):
        """The same, the nearest to the middle of ``rect`` first."""
        found, middle = self.within(rect), rect.center()
        rows, columns = np.divmod(self._place[found], self.table.shape[1])
        across, down = (
            corner + at * step + size / 2 - centre
            for corner, at, step, size, centre in zip(
                self.corner, (columns, rows), self.step, self.size, (middle.x(), middle.y())
            )
        )
        return found[np.argsort(across**2 + down**2, kind="stable")]

    def at(self, point):
        """The picture whose cell holds the ``point``, or -1."""
        found = self.within(QRect(point, QSize(1, 1)))
        return int(found[0]) if len(found) else -1

    def beside(self, number, across, down):
        """The picture so many places from ``number``: in a row that goes on
        in the next one, or in a table the next there is that way."""
        row, column = self.where(number)
        if not self.flowing:
            line, at, way = (self.table[row], column, across) if across else (self.table[:, column], row, down)
            filled = np.flatnonzero(line >= 0)
            return int(line[filled[_within(int(np.searchsorted(filled, at)) + way, len(filled))]])
        if across:
            return int(self.numbers[_within(self._order(number) + across, len(self.numbers))])
        line = self.table[_within(row + down, len(self.table))]
        return int(line[column] if line[column] >= 0 else line[line >= 0][-1])

    def ends(self, number):
        """The first and the last picture of all, or of a table's row."""
        line = self.numbers if self.flowing else self.table[self.where(number)[0]]
        line = line[line >= 0]
        return int(line[0]), int(line[-1])

    def _order(self, number):
        return int(np.searchsorted(self._filled, self._place[number]))

    def between(self, one, other):
        """The pictures from ``one`` to ``other``: in their order, or in a
        table the block that has them at its corners."""
        if self.flowing:
            first, last = sorted((self._order(one), self._order(other)))
            return self.numbers[first : last + 1]
        (top, bottom), (left, right) = (sorted(pair) for pair in zip(self.where(one), self.where(other)))
        block = self.table[top : bottom + 1, left : right + 1]
        return block[block >= 0]


def _within(place, count):
    return min(max(place, 0), count - 1)


def _cell(size, plan):
    """The size of the cell of a picture ``size`` large."""
    return size[0] + 2 * plan.pad, size[1] + 2 * plan.pad + plan.caption


def _corner(plan):
    """Where the first cell of the rows is, on the sheet."""
    return 0 if plan.head[0] else SPACE_M - plan.pad, SPACE_M - plan.pad


class _Inks(dict):
    """The colours of the theme as they are asked for: a token, or (a token, how
    opaque it is, of 255)."""

    def __missing__(self, key):
        token, opaque = key if isinstance(key, tuple) else (key, 255)
        ink = self[key] = QColor(theme_manager.palette[token])
        ink.setAlpha(opaque)
        return ink


def _triangle(left, bottom, across):
    """The mark of what seems broken, as on the strip."""
    return QPolygonF([QPointF(left, bottom), QPointF(left + across / 2, bottom - across), QPointF(left + across, bottom)])


class PictureGrid(QAbstractScrollArea):
    """The pictures in sight, and what the user does with them.

    The ``source`` is asked for what is painted, each time: ``pictures(numbers)``
    has a QImage for each, None for one that is not there yet, or in words why
    there is none; ``caption(number)`` the texts that can stand under one, the
    longest first: the first that fits does; ``row_name(number)`` what stands
    at the beginning of the row that a picture without a caption begins.
    """

    opened = pyqtSignal(int)  # a double-click on a picture, or Enter
    selection_changed = pyqtSignal()
    looked_at = pyqtSignal(int)  # the picture under the mouse, or that the keys came to; -1: none
    moved = pyqtSignal()  # there are others in sight
    size_turned = pyqtSignal(int)  # notches of the wheel, with Ctrl
    copy_asked = pyqtSignal()  # Ctrl+C
    typed = pyqtSignal(str)  # a digit: the beginning of a time, or of a number
    menu_asked = pyqtSignal(QPoint)  # what can be done with those selected, at this place of the screen

    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.NoFrame)
        self.setAccessibleName("All images")
        self.setFocusPolicy(Qt.StrongFocus)
        self.viewport().setMouseTracking(True)
        # (the whole of it is painted here)
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent)
        self._source = source
        self._numbers = np.empty(0, int)  # in their order, or a table of them
        self._headings = None  # of a table
        self._wide = 0  # px that the widest of those of its columns takes
        self._named = False  # the rows can be named by the first picture in each
        self._plan = _Plan(4, 2, CAPTION, (0, 0))
        self._head = 0, 0  # the room that is written on: beside the pictures, and over them
        self.picture_size = 128, 128
        self.cells = Cells(np.full((1, 1), -1), (1, 1), (1, 1))
        self.current = -1  # the image on screen
        self.marks = Marks()
        self.selected = set()
        self.cursor_at = -1  # where the keys are
        self._keyed = False  # it was the keys that moved there: it is marked
        self._anchor = -1  # where what Shift selects begins
        self.under = -1  # the picture under the mouse
        self._middle = -1  # the picture that is to stand in the middle, till the view is touched
        self.touched = False  # the user has moved the view or worked with the pictures since then
        self._press = None  # where a drag began, on the sheet; None: there is none
        self._dragging = False
        self._before_drag = frozenset()  # what was selected then, and stays so
        self._mouse_at = QPoint()
        self._turned = 0  # of the wheel, in eighths of a degree
        self._scroll_on = QTimer(self, interval=SCROLL_MS)
        self._scroll_on.timeout.connect(self._scroll_with_drag)
        for bar in (self.horizontalScrollBar(), self.verticalScrollBar()):
            bar.actionTriggered.connect(self._touch)
        themed(self, lambda _palette: self.viewport().update())

    # ------------------------------------------------------------ what it shows
    def arrange(self, numbers, size, headings=None, named=False):
        """Show the pictures ``numbers``, ``size`` (width, height) large: one
        after the other, or, with ``headings``, as the table [row, column]
        they are, -1 where there is none. ``named``: where they are too small
        for a caption each row says what the first one in it is. What is no more
        among them is selected no more."""
        self._numbers, self.picture_size, self._headings, self._named = numbers, size, headings, named
        self._wide = self._widest(headings.columns) if headings is not None else 0
        self._lay_out()
        there = {number for number in self.selected if self.cells.holds(number)}
        if there != self.selected:
            self.selected = there
            self.selection_changed.emit()
        if not self.cells.holds(self.cursor_at):
            self.cursor_at, self._keyed = -1, False
        if not self.cells.holds(self._anchor):
            self._anchor = -1

    def set_current(self, number):
        """The image on screen."""
        if number != self.current:
            before, self.current = self.current, number
            self._refresh((before, number))

    def set_marks(self, marks):
        """What stands out of them."""
        if marks != self.marks:
            before, self.marks = self.marks, marks
            self._refresh(before.highest | before.apart | marks.highest | marks.apart)

    def set_size(self, size):
        """The pictures are ``size`` large from now on."""
        if size != self.picture_size:
            self.picture_size = size
            self._lay_out()

    def refresh(self, *numbers):
        """Paint these pictures again, or all of them."""
        if not 0 < len(numbers) <= ONE_BY_ONE:
            self.viewport().update()
            return
        for number in numbers:
            if self.cells.holds(number):
                self.viewport().update(self._on_view(self.cells.rect(number)).adjusted(-3, -3, 3, 3))

    def refresh_rows(self, rows):
        """Paint the pictures of these rows again."""
        for row in rows:
            down = self._on_view(QRect(0, self.cells.corner[1] + row * self.cells.step[1], 1, 1)).y()
            self.viewport().update(QRect(0, down - 3, self.viewport().width(), self.cells.size[1] + 6))

    def _refresh(self, numbers):
        """Paint these again, and what is written beside and over them."""
        if numbers:
            self.refresh(*numbers)
            self._refresh_headings()

    def _refresh_headings(self):
        view, (left, top) = self.viewport(), self._head
        if left:
            view.update(QRect(0, 0, left, view.height()))
        if top:
            view.update(QRect(0, 0, view.width(), top))

    # ------------------------------------------------------ where they stand
    def _plans(self, size, numbers, headings, named):
        """The _Plans that pictures of this ``size`` can have, the best first: with captions, if
        there is room for them, or with the name of each row beside it."""
        side = max(size)
        pad, gap = (4, 2) if side >= ROOMY else (2, 0) if side >= FRAMED else (0, 1)
        if headings is not None:
            return [_Plan(pad, gap, 0, (SPACE_M + self._widest(headings.rows) + SPACE_S, HEAD))]
        captioned, wide = _Plan(pad, gap, CAPTION, (0, 0)), size[0] + 2 * pad
        if not named or not len(numbers):
            return [captioned if wide >= CAPTIONED else captioned._replace(caption=0)]
        words = self._widest([self._source.row_name(int(number)) for number in (numbers[0], numbers[-1])])
        beside = _Plan(pad, gap, 0, (SPACE_M + words + SPACE_S, 0))
        room = wide >= max(CAPTIONED, self._widest(self._source.caption(int(numbers[0]))[-1:]) + SPACE_XS)
        return [captioned, beside] if room else [beside]

    def _planned(self, size, numbers, headings, named):
        """The first of these in which all of them are in sight, or the best."""
        plans = self._plans(size, numbers, headings, named)
        return next((plan for plan in plans if all(self._seen_in(plan, size, numbers, headings))), plans[0])

    @staticmethod
    def _widest(texts):
        metrics = QFontMetrics(text_font(FONT_CAPTION))
        return max((metrics.horizontalAdvance(text) for text in texts), default=0)

    def all_fit(self, size, numbers, headings=None, named=False, captioned=False):
        """(Whether every column, whether every row) would be in sight of
        pictures ``size`` large that are arranged so; ``captioned``: with a
        caption each, if there is room for that."""
        plans = self._plans(size, numbers, headings, named)
        return max(self._seen_in(plan, size, numbers, headings) for plan in (plans[:1] if captioned else plans))

    def _seen_in(self, plan, size, numbers, headings):
        """The same of one ``plan``."""
        cell, gap = _cell(size, plan), plan.gap
        wide, high = self.width() - plan.head[0], self.height() - plan.head[1]
        if headings is not None:
            rows, columns = numbers.shape
            across = columns * (cell[0] + gap) - gap <= wide
            high -= 0 if across else self.horizontalScrollBar().sizeHint().height()
            return across, rows * (cell[1] + gap) - gap <= high
        rows = -(-len(numbers) // Cells.columns_in(self._usable(self.width(), plan), cell[0], gap))
        return True, rows * (cell[1] + gap) - gap + 2 * _corner(plan)[1] <= high

    @staticmethod
    def _usable(width, plan):
        """What of a ``width`` the rows of pictures can take: they stand as far from the
        edges as what is written over them."""
        return width - (plan.head[0] or SPACE_M - plan.pad) - (SPACE_M - plan.pad)

    def _lay_out(self):
        """Work out where the pictures stand. One of them stays where it is."""
        steady = self.steady()
        before = self._on_view(self.cells.rect(steady)).center() if steady >= 0 else None
        plan = self._plan = self._planned(self.picture_size, self._numbers, self._headings, self._named)
        self._head, size = plan.head, _cell(self.picture_size, plan)
        if self._headings is None:
            # (with all of them in sight it needs no scroll bar, and has the room of that, too)
            all_there = self.all_fit(self.picture_size, self._numbers, None, self._named)[1]
            wide = self.width() - (0 if all_there else self.verticalScrollBar().sizeHint().width())
            self.cells = Cells.in_rows(self._numbers, size, self._usable(wide, plan), plan.gap, _corner(plan))
        else:
            step = size[0] + plan.gap, size[1] + plan.gap
            self.cells = Cells(self._numbers, size, step, flowing=False)
        self._set_ranges()
        if not self.touched and self.cells.holds(self._middle):
            self._centre(self._middle)
        elif steady >= 0 and self.cells.holds(steady):
            away = self._on_view(self.cells.rect(steady)).center() - before
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + away.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() + away.y())
        self.viewport().update()
        self._look_again()
        self.moved.emit()

    def steady(self):
        """The picture that stays where it is when they are put another way:
        the image on screen, if it is in sight, or else what is in the middle;
        -1 where there is none."""
        sight = self._sight()
        if self.cells.holds(self.current) and sight.contains(self.cells.rect(self.current).center()):
            return self.current
        near = self.in_sight()
        return int(near[0]) if len(near) else -1

    def _set_ranges(self):
        """How far they can be scrolled. That goes by the size of the whole widget: in the view that
        there is each scroll bar can be needed only for the room that the other one takes, and both stay."""
        bars, extents = (self.horizontalScrollBar(), self.verticalScrollBar()), self.cells.extent
        thick = bars[1].sizeHint().width(), bars[0].sizeHint().height()
        wide, high = self.width() - self._head[0], self.height() - self._head[1]
        across = down = False
        for _again in range(2):  # (one can be needed because of the other)
            across, down = extents[0] > wide - down * thick[0], extents[1] > high - across * thick[1]
        rooms = wide - down * thick[0], high - across * thick[1]
        for bar, room, extent, step in zip(bars, rooms, extents, self.cells.step):
            bar.setRange(0, max(0, extent - room))
            bar.setPageStep(max(1, room))
            bar.setSingleStep(max(1, min(step // 3, 60)))

    def _room(self):
        """The width and height there are for pictures."""
        view = self.viewport()
        return max(1, view.width() - self._head[0]), max(1, view.height() - self._head[1])

    def _area(self):
        """That on the widget."""
        return QRect(*self._head, *self._room())

    def _sight(self):
        """The part of the sheet that is in sight."""
        return QRect(self.horizontalScrollBar().value(), self.verticalScrollBar().value(), *self._room())

    def _on_view(self, rect):
        """A ``rect`` of the sheet, on the widget."""
        return rect.translated(
            self._head[0] - self.horizontalScrollBar().value(), self._head[1] - self.verticalScrollBar().value()
        )

    def _on_sheet(self, point):
        return point + QPoint(
            self.horizontalScrollBar().value() - self._head[0], self.verticalScrollBar().value() - self._head[1]
        )

    def place_of(self, number):
        """Where a picture is on this widget, as a QRect."""
        return self._on_view(self.cells.rect(number)).translated(self.viewport().pos())

    def in_sight(self, around=0):
        """The pictures in sight, the nearest to the middle first; ``around``:
        those so many views beside it, too."""
        wide, high = (round(around * room) for room in self._room())
        return self.cells.outwards(self._sight().adjusted(-wide, -high, wide, high))

    def sees(self, number):
        """Whether a picture is in sight, or some of it."""
        return self.cells.holds(number) and self._sight().intersects(self.cells.rect(number))

    @property
    def captioned(self):
        """Whether under each stands what it is."""
        return self._plan.caption > 0

    @property
    def sees_all(self):
        """Whether all of them are in sight."""
        return not (self.horizontalScrollBar().maximum() or self.verticalScrollBar().maximum())

    def centre_on(self, number):
        """Have a picture in the middle, till the user touches the view: it
        stays there while the widget gets its size."""
        self._middle, self.touched = number, False
        if self.cells.holds(number):
            self._centre(number)

    def _touch(self):
        self.touched = True

    def _centre(self, number):
        """Have a picture in the middle, or as near to it as they begin with a whole one."""
        middle, bars = self.cells.rect(number).center(), (self.horizontalScrollBar(), self.verticalScrollBar())
        for bar, at, room, corner, step in zip(
            bars, (middle.x(), middle.y()), self._room(), self.cells.corner, self.cells.step
        ):
            before = round((at - room // 2 - corner) / step)  # so many are out of sight
            bar.setValue(corner + before * step - self._plan.clear if before > 0 else 0)

    def bring_into_sight(self, number):
        """Scroll as far as it takes to see a picture whole."""
        if not self.cells.holds(number):
            return
        self._middle, clear = -1, max(self._plan.clear, 2)  # (the ring round it is to be whole)
        rect, (width, height) = self.cells.rect(number), self._room()
        for bar, start, size, room in (
            (self.horizontalScrollBar(), rect.x(), rect.width(), width),
            (self.verticalScrollBar(), rect.y(), rect.height(), height),
        ):
            if start - clear < bar.value():
                bar.setValue(start - clear)
            elif start + size + clear > bar.value() + room:
                bar.setValue(start + size + clear - room)

    # ----------------------------------------------------------- the selection
    def select(self, numbers):
        """Select these pictures, and no others."""
        numbers = set(map(int, numbers))
        if numbers != self.selected:
            changed, self.selected = self.selected ^ numbers, numbers
            self._refresh(changed)
            self.selection_changed.emit()

    def select_all(self):
        self.select(self.cells.numbers.tolist())

    def _pick(self, number, modifiers):
        """A click on a picture selects it alone, with Ctrl too or no more,
        and with Shift all from the one picked before."""
        if modifiers & Qt.ShiftModifier and self.cells.holds(self._anchor):
            chosen = set(self.cells.between(self._anchor, number).tolist())
            self.select(self.selected | chosen if modifiers & Qt.ControlModifier else chosen)
        else:
            self._anchor = number
            self.select(self.selected ^ {number} if modifiers & Qt.ControlModifier else {number})
        before, self.cursor_at = self.cursor_at, number
        self._refresh((before, number))

    # ------------------------------------------------------------- painting
    def paintEvent(self, event):
        painter, inks, view = QPainter(self.viewport()), _Inks(), self.viewport()
        # (smooth it would let through at its edges what was there before, where a pixel of
        # the screen is not one of the window's)
        painter.fillRect(event.rect(), inks["canvas"])
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        region, (left, top) = event.region().intersected(self._area()), self._head
        painter.setClipRegion(region)
        numbers, across, down = self._cells_at(region.rects())
        self._paint_cells(painter, inks, numbers, across, down, self._source.pictures(numbers))
        marked = self.marks.apart | self.marks.highest | {self.under}
        marked = [number for number in numbers if number in marked or number in self.selected]
        for number in marked:
            self._paint_marks(painter, inks, number, self._well(self._on_view(self.cells.rect(number))))
        if self._keyed and self.hasFocus() and self.sees(self.cursor_at):
            painter.setPen(QPen(inks["accent_text"], 2))
            painter.setBrush(Qt.NoBrush)
            round_it = QRectF(self._on_view(self.cells.rect(self.cursor_at))).adjusted(-1, -1, 1, 1)
            painter.drawRoundedRect(round_it, self._plan.pad, self._plan.pad)
        if self._dragging:
            painter.setPen(QPen(inks["accent_text"], 1))
            painter.setBrush(inks["accent_text", 40])
            painter.drawRect(QRectF(self._band()).adjusted(0.5, 0.5, -0.5, -0.5))
        painter.setClipping(False)
        if left and event.region().intersects(QRect(0, 0, left, view.height())):
            self._paint_rows(painter, inks)
        if top and event.region().intersects(QRect(0, 0, view.width(), top)):
            self._paint_columns(painter, inks)
        painter.end()

    def _cells_at(self, rects):
        """The numbers of the pictures that the ``rects`` of the widget touch, and the x
        and the y of their cells, that under the mouse and that of the image on screen
        last: their ground is a little over those of the next ones."""
        found = [self.cells.within(QRect(self._on_sheet(rect.topLeft()), rect.size())) for rect in rects]
        if not found:
            return [], [], []
        numbers = found[0] if len(found) == 1 else np.unique(np.concatenate(found))
        for last in (self.under, self.current):
            numbers = np.concatenate([numbers[numbers != last], numbers[numbers == last]])
        origin = self._on_view(QRect(0, 0, 1, 1)).topLeft()
        across, down = (at + off for at, off in zip(self.cells.corners(numbers), (origin.x(), origin.y())))
        return numbers.tolist(), across.tolist(), down.tolist()

    def _well(self, cell):
        """Where the picture is in its ``cell``."""
        return QRect(cell.x() + self._plan.pad, cell.y() + self._plan.pad, *self.picture_size)

    def _paint_cells(self, painter, inks, numbers, across, down, pictures):
        """Those of the ``numbers``. Of tiny ones there are thousands, and nearly all of
        them have nothing round them: these are painted here, in a fifth of the time."""
        (wide, high), pad, chosen, others = self.picture_size, self._plan.pad, self.selected, (self.current, self.under)
        plain, tiny, empty = not self._plan.caption, max(wide, high) < FRAMED, inks["window"]
        for number, x, y, picture in zip(numbers, across, down, pictures):
            if plain and number not in chosen and number not in others:
                if isinstance(picture, QImage):
                    painter.drawImage(QRect(x + pad, y + pad, wide, high), picture)
                    continue
                if tiny and not picture:
                    painter.fillRect(x + pad, y + pad, wide, high, empty)
                    continue
            self._paint_cell(painter, inks, number, QRect(x, y, *self.cells.size), picture)

    def _paint_cell(self, painter, inks, number, cell, picture):
        well, least, small = self._well(cell), min(self.picture_size), max(self.picture_size) < ROOMY
        current, chosen, under = number == self.current, number in self.selected, number == self.under
        ground = "accent" if current else "accent_soft" if chosen else "fill_hover" if under else ""
        if ground and small:
            wider = 2 if current else not self._plan.pad
            painter.fillRect(cell.adjusted(-wider, -wider, wider, wider), inks[ground])
        elif ground:
            painter.setPen(Qt.NoPen)
            painter.setBrush(inks[ground])
            painter.drawRoundedRect(cell, RADIUS_S, RADIUS_S)
        if isinstance(picture, QImage):
            painter.drawImage(well, picture)
        else:
            self._paint_none(painter, inks, well, picture)
        if chosen and least < TICKED:  # (there is no room for a tick)
            painter.fillRect(well, inks["accent_text", 120])
        if current and small and least >= FRAMED:  # (so that the ground is seen round one as dark)
            painter.setPen(QPen(inks["canvas"], 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(QRectF(well).adjusted(0.5, 0.5, -0.5, -0.5))
        if self._plan.caption:
            painter.setPen(inks["on_accent" if current else "text" if chosen or under else "text_2"])
            self._paint_caption(painter, number, QRect(cell.x(), well.bottom() + 1, cell.width(), CAPTION + 2))

    @staticmethod
    def _paint_none(painter, inks, well, why):
        """The frame of a picture that is still to come, or ``why`` there will be none."""
        if max(well.width(), well.height()) < FRAMED:
            painter.fillRect(well, inks["window"])
        else:
            painter.setPen(QPen(inks["line"], 1))
            painter.setBrush(inks["window"])
            painter.drawRect(QRectF(well).adjusted(0.5, 0.5, -0.5, -0.5))
        if why and min(well.width(), well.height()) < CAPTIONED:  # (the words are in its bubble)
            place = QRectF(0, 0, min(12, well.width()), min(12, well.height()))
            place.moveCenter(QRectF(well).center())
            draw_icon(painter, "x", place, theme_manager.palette["text_3"])
        elif why:
            painter.setFont(text_font(FONT_CAPTION))
            painter.setPen(inks["text_3"])
            lines = QTextOption(Qt.AlignCenter)
            lines.setWrapMode(QTextOption.WordWrap)
            painter.drawText(QRectF(well).adjusted(SPACE_XS, 0, -SPACE_XS, 0), why, lines)

    def _paint_caption(self, painter, number, line):
        painter.setFont(text_font(FONT_CAPTION))
        metrics, texts, room = painter.fontMetrics(), self._source.caption(number), line.width() - SPACE_XS
        fits = (text for text in texts if metrics.horizontalAdvance(text) <= room)
        painter.drawText(line, Qt.AlignCenter, next(fits, None) or metrics.elidedText(texts[-1], Qt.ElideMiddle, room))

    def _paint_marks(self, painter, inks, number, well):
        """What stands on a picture: whether it is selected, or can be by a click
        there, and whether it is the brightest, or seems broken."""
        side, marks, chosen = min(self.picture_size), self.marks, number in self.selected
        if side >= TICKED and (chosen or side >= CAPTIONED and number == self.under and not self._dragging):
            place = self._tick(well)
            painter.setPen(QPen(inks["knob"], 1.5))
            painter.setBrush(inks["accent"] if chosen else QColor(0, 0, 0, 90))
            painter.drawEllipse(place.adjusted(1, 1, -1, -1))
            if chosen:
                edge = place.width() // 6
                draw_icon(painter, "check", place.adjusted(edge, edge, -edge, -edge), theme_manager.palette["on_accent"])
        broken = number in marks.apart
        if not broken and number not in marks.highest:
            return
        word, ink = (marks.apart_word, inks["warning"]) if broken else (marks.word, inks["text"])
        if side < PLATED:  # (the mark alone, with a line round it: it is on a picture of any colours)
            across = 5 if side < FRAMED else 7
            left, bottom = well.left() + 1.5, well.bottom() - 0.5
            painter.setPen(QPen(inks["canvas"], 1))
        elif side < TAGGED:
            across, plate = 8 if broken else 6, QRectF(well.left() + 2, well.bottom() - 13, 12, 12)
            painter.setPen(Qt.NoPen)
            painter.setBrush(inks["overlay", 230])
            painter.drawRoundedRect(plate, RADIUS_S, RADIUS_S)
            left, bottom = plate.center().x() - across / 2, plate.center().y() + (3.5 if broken else 3)
        else:
            painter.setFont(text_font(FONT_CAPTION, "medium"))
            wide = painter.fontMetrics().horizontalAdvance(word)
            tag = QRectF(well.left() + SPACE_XS, well.bottom() + 1 - SPACE_XS - TAG, wide + 22, TAG)
            painter.setPen(Qt.NoPen)
            painter.setBrush(inks["overlay", 230])
            painter.drawRoundedRect(tag, RADIUS_S, RADIUS_S)
            painter.setPen(inks["text"])
            painter.drawText(tag.adjusted(16, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, word)
            across, left = (8 if broken else 6), tag.left() + (5 if broken else 6)
            bottom = tag.center().y() + (3.5 if broken else 3)
            painter.setPen(Qt.NoPen)
        painter.setBrush(ink)
        if broken:
            painter.drawPolygon(_triangle(left, bottom, across))
        else:
            painter.drawEllipse(QRectF(left, bottom - across, across, across))

    @staticmethod
    def _tick(well):
        """Where the round tick of a picture is."""
        tick, away = (TICK, SPACE_XS) if min(well.width(), well.height()) >= ROOMY else (SMALL_TICK, 2)
        return QRectF(well.right() + 1 - tick - away, well.top() + away, tick, tick)

    # ------------------------------------------------- what is written beside them
    def _outstanding(self):
        """{(row, column): its ground} of the image on screen and of the picture under the mouse."""
        found = {}
        for number, ground in ((self.under, "fill_hover"), (self.current, "accent")):
            if self.cells.holds(number):
                found[self.cells.where(number)] = ground
        return found

    def _paint_rows(self, painter, inks):
        """What each row is: of a table its heading, else when the first picture in it was taken."""
        (left, top), view, cells, sight = self._head, self.viewport(), self.cells, self._sight()
        painter.fillRect(QRect(0, top, left, view.height() - top), inks["canvas"])
        painter.setFont(text_font(FONT_CAPTION))
        painter.setClipRect(QRect(0, top, left, view.height() - top))
        table, rows = self._headings is not None, cells.lines(1, sight.top(), sight.bottom())
        marked = {row: ground for (row, _column), ground in self._outstanding().items()} if table else {}
        first, high = self._on_view(QRect(0, cells.corner[1], 1, 1)).y(), max(cells.size[1], LINE)
        whole = range(top, max(top, view.height() - LINE) + 1)
        for row in _some(range(rows.start, min(rows.stop, len(cells.table))), LINE, cells.step[1], marked):
            # In the middle of the row, or of one at the edge as near to that as it is seen whole
            start = first + row * cells.step[1] + (cells.size[1] - high) // 2
            places = range(max(top, start), min(view.height(), start + high) - LINE + 1)
            if not places and (row in marked or sight.top() <= row * cells.step[1] <= sight.bottom() + 1 - cells.size[1]):
                places = whole  # (lower than a line it can be seen whole at the edge, and its name not in its middle)
            if places:
                text = self._headings.rows[row] if table else self._source.row_name(int(cells.table[row, 0]))
                y = min(max(start + (high - LINE) // 2, places[0]), places[-1])
                self._write(painter, inks, QRect(0, y, left - SPACE_S, LINE), Qt.AlignRight, text, marked.get(row))
        painter.setClipping(False)

    def _paint_columns(self, painter, inks):
        """When the images of each column of a table were taken, and over that the days."""
        (_left, top), view, cells, sight = self._head, self.viewport(), self.cells, self._sight()
        painter.fillRect(QRect(0, 0, view.width(), top), inks["canvas"])
        painter.setFont(text_font(FONT_CAPTION))
        names, columns, wide = self._headings.columns, cells.lines(0, sight.left(), sight.right()), self._wide
        marked = {column: ground for (_row, column), ground in self._outstanding().items()}
        first = self._on_view(QRect(cells.size[0] // 2, 0, 1, 1)).x()
        for column in _some(range(columns.start, min(columns.stop, len(names))), wide + SPACE_M, cells.step[0], marked):
            box = QRect(first + column * cells.step[0] - wide // 2, LINE, wide, LINE)
            if column in marked:  # (one that is asked for is there, at the edge too)
                box.moveLeft(min(max(box.left(), SPACE_XS), view.width() - wide - SPACE_XS))
            elif box.right() >= view.width():
                continue
            self._write(painter, inks, box, Qt.AlignHCenter, names[column], marked.get(column))
        self._paint_days(painter, inks, columns)

    @staticmethod
    def _write(painter, inks, box, side, text, ground):
        """A heading, on a ``ground`` of its own if it stands out."""
        if ground:
            words = painter.fontMetrics().horizontalAdvance(text)
            start = box.right() + 1 - words if side == Qt.AlignRight else box.center().x() - words / 2
            under = QRectF(start, box.top(), words, LINE)
            painter.setPen(Qt.NoPen)
            painter.setBrush(inks[ground])
            painter.drawRoundedRect(under.adjusted(-SPACE_XS, 0, SPACE_XS, 0), RADIUS_S, RADIUS_S)
        painter.setPen(inks["on_accent" if ground == "accent" else "text" if ground else "text_3"])
        painter.drawText(box, side | Qt.AlignVCenter | Qt.TextDontClip, text)

    def _paint_days(self, painter, inks, columns):
        """The dates, each at the column it begins at; the one that began
        before those in sight at the left."""
        left, step = self._head[0], self.cells.step[0]
        days = [(at, day) for at, day in enumerate(self._headings.days[: columns.stop]) if day]
        painter.setPen(inks["text_3"])
        metrics, end = painter.fontMetrics(), math.inf
        for at, day in reversed(days):
            x = max(left, self._on_view(QRect(at * step, 0, 1, 1)).x()) + self._plan.pad
            width = metrics.horizontalAdvance(day)
            if x + width < end:
                painter.drawText(QRect(x, 0, width + 2, LINE), Qt.AlignLeft | Qt.AlignVCenter, day)
                end = x - SPACE_S
            if at < columns.start:
                break

    # --------------------------------------------------------------- the mouse
    @property
    def pressed(self):
        """Whether the mouse is held down on the pictures."""
        return self._press is not None

    def _picture_at(self, point):
        """The picture under a ``point`` of the widget, or -1."""
        if point.x() < self._head[0] or point.y() < self._head[1]:
            return -1
        return self.cells.at(self._on_sheet(point))

    def _heading_at(self, point):
        """(What the heading at a ``point`` of the widget is of, its pictures): ""
        and none where there is none."""
        (left, top), at = self._head, self._on_sheet(point)
        beside, over = point.x() < left, point.y() < top
        if beside == over:
            return "", []
        line = self.cells.lines(1, at.y(), at.y()) if beside else self.cells.lines(0, at.x(), at.x())
        numbers = self.cells.table[line] if beside else self.cells.table[:, line]
        numbers = numbers[numbers >= 0].tolist()
        if self._headings is None:
            return "this row" if numbers else "", numbers
        texts = (self._headings.rows if beside else self._headings.columns)[line]
        return (f"all at {texts[0]}", numbers) if texts else ("", [])

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        self.touched, self._keyed = True, False
        self.refresh(self.cursor_at)
        keeps = event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)
        _heading, headed = self._heading_at(event.pos())
        if headed:
            self.select(self.selected | set(headed) if keeps else headed)
            return
        if event.x() < self._head[0] or event.y() < self._head[1]:
            return
        number, held = self._picture_at(event.pos()), event.modifiers()
        if number >= 0 and self._on_tick(number, event.pos()):  # (one more, or one less, without a key)
            held, keeps = held | Qt.ControlModifier, True
        self._before_drag = frozenset(self.selected) if keeps else frozenset()
        self._press, self._mouse_at = self._on_sheet(event.pos()), event.pos()
        if number >= 0:
            self._pick(number, held)
        elif not keeps:
            self.select(())

    def _on_tick(self, number, point):
        """Whether the round tick of a picture is at a ``point`` of the widget: of a small
        one there is none while it is not selected."""
        well, least = self._well(self._on_view(self.cells.rect(number))), TICKED if number in self.selected else CAPTIONED
        return min(self.picture_size) >= least and self._tick(well).adjusted(-3, -3, 3, 3).contains(QPointF(point))

    def contextMenuEvent(self, event):
        """The menu is of what is selected: of the picture under the mouse (or
        where the keys are, for the menu key) alone, if that is not among them."""
        if event.reason() != event.Keyboard:
            number = self._picture_at(event.pos())
        elif self.selected:
            number = self.cursor_at if self._keyed else -1  # (a drag leaves the cursor where it was)
        else:
            number = self._start() if len(self.cells.numbers) else -1
        if number >= 0 and number not in self.selected:
            self._pick(number, Qt.NoModifier)
        if self.selected:
            self.menu_asked.emit(event.globalPos())

    def mouseMoveEvent(self, event):
        if self._press is None or not event.buttons() & Qt.LeftButton:
            self._look_at(self._picture_at(event.pos()))
            return
        far = (self._on_view(QRect(self._press, QSize(1, 1))).topLeft() - event.pos()).manhattanLength()
        if self._dragging or far >= QApplication.startDragDistance():
            before = self._band() if self._dragging else QRect()
            self._mouse_at, self._dragging = event.pos(), True
            self._look_at(-1)
            self._drag_on(before)
            if not self._area().contains(event.pos()):
                self._scroll_on.start()

    def _band(self):
        """What the drag has gone round, on the widget."""
        return self._on_view(QRect(self._press, self._on_sheet(self._mouse_at)).normalized())

    def _drag_on(self, before):
        """What the band touches is selected; ``before`` it was there."""
        self.select(self._before_drag.union(
            self.cells.within(QRect(self._press, self._on_sheet(self._mouse_at)).normalized()).tolist()
        ))
        now = self._band()
        changed = QRegion(before).xored(QRegion(now))
        for band in (before, now):  # (its edges)
            changed += QRegion(band.adjusted(-1, -1, 1, 1)).subtracted(QRegion(band.adjusted(2, 2, -2, -2)))
        self.viewport().update(changed)

    def _scroll_with_drag(self):
        """The mouse is held beyond the edge: the further, the faster."""
        area, at = self._area(), self._mouse_at
        if not self._dragging or area.contains(at):
            self._scroll_on.stop()
            return
        for bar, low, high, here in (
            (self.horizontalScrollBar(), area.left(), area.right(), at.x()),
            (self.verticalScrollBar(), area.top(), area.bottom(), at.y()),
        ):
            bar.setValue(bar.value() + (max(0, here - high) + min(0, here - low)) // 2)
        self._drag_on(area)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._let_go()

    def _let_go(self):
        if self._dragging:
            self.viewport().update(self._band().adjusted(-2, -2, 2, 2))
        self._press, self._dragging = None, False
        self._scroll_on.stop()

    def mouseDoubleClickEvent(self, event):
        number = self._picture_at(event.pos())
        if event.button() == Qt.LeftButton and number >= 0:
            if self._on_tick(number, event.pos()):  # (two clicks there: once more, once less)
                self.mousePressEvent(event)
                return
            self._press = None
            self.select(())  # (it was not for this that the first click picked it)
            self.opened.emit(number)

    def _look_at(self, number):
        """The mouse is over a picture, or over none (-1)."""
        if number != self.under:
            before, self.under = self.under, number
            self._refresh((before, number))
            self.looked_at.emit(number)

    def _look_again(self):
        """Others may have come under the mouse, which rests, or none."""
        if self.under >= 0:
            self._look_at(self._picture_at(self.viewport().mapFromGlobal(self.cursor().pos())))

    def viewportEvent(self, event):
        if event.type() == QEvent.Leave:
            self._look_at(-1)
        elif event.type() == QEvent.ToolTip:  # (of a picture its bubble says more)
            what, headed = self._heading_at(event.pos())
            if headed:
                QToolTip.showText(event.globalPos(), f"Select {what}", self.viewport())
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(event)

    def wheelEvent(self, event):
        turned = event.angleDelta()
        if event.modifiers() & Qt.ControlModifier:
            event.accept()
            self._turned += turned.y()
            notches, self._turned = int(self._turned / NOTCH), math.fmod(self._turned, NOTCH)
            if notches:
                self.size_turned.emit(notches)
            return
        self.touched = True
        if self._headings is None or turned.x():  # (two fingers say themselves which way)
            super().wheelEvent(event)
            return
        long, short = self._ways()
        bar = short if event.modifiers() & Qt.ShiftModifier and short.maximum() else long
        # (with Shift a scroll bar would go on by whole views)
        QApplication.sendEvent(bar, QWheelEvent(
            event.position(), event.globalPosition(), event.pixelDelta(), turned, event.buttons(), Qt.NoModifier,
            event.phase(), event.inverted(), event.source(),
        ))

    def _ways(self):
        """The scroll bars of a table, first that of the way it is longer than
        the view the most: its times, as a rule. The wheel and the page keys go
        that way, whatever little is out of sight on the other."""
        bars = self.horizontalScrollBar(), self.verticalScrollBar()
        return sorted(bars, key=lambda bar: -bar.maximum() / bar.pageStep())

    # ---------------------------------------------------------------- the keys
    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and self._is_ours(event):
            event.accept()
            return True
        return super().event(event)

    def _is_ours(self, event):
        # (with nothing selected Ctrl+C is the window's: it copies the image on screen)
        copies = bool(self.selected) and event.matches(QKeySequence.Copy)
        return copies or event.matches(QKeySequence.SelectAll) or self._is_digit(event)

    @staticmethod
    def _is_digit(event):
        """Whether a time begins to be typed, or a number."""
        return not event.modifiers() & ~Qt.KeypadModifier and event.text() in tuple("0123456789")

    def keyPressEvent(self, event):
        """The keys that work on the pictures; the others are the window's."""
        key, held = event.key(), event.modifiers() & ~Qt.KeypadModifier
        if event.matches(QKeySequence.SelectAll):
            self.select_all()
        elif event.matches(QKeySequence.Copy):
            self.copy_asked.emit()
        elif self._is_digit(event) and len(self.cells.numbers):
            self.typed.emit(event.text())
        elif key == Qt.Key_Space and held == Qt.ControlModifier and len(self.cells.numbers):
            self.touched = self._keyed = True
            self._pick(self._start(), Qt.ControlModifier)
        elif key in (Qt.Key_Return, Qt.Key_Enter) and not held and len(self.cells.numbers):
            self.opened.emit(self._start())
        elif held & ~(Qt.ShiftModifier | Qt.ControlModifier) or not self.go(key, held):
            event.ignore()

    def _start(self):
        """Where the keys begin: at the cursor, the image on screen, or what
        is in the middle of the view."""
        for number in (self.cursor_at, self.current, *self.in_sight()[:1].tolist()):
            if self.cells.holds(number):
                return number
        return int(self.cells.numbers[0])

    def go(self, key, held):
        """Move the cursor. Whether ``key`` is one that does."""
        if not len(self.cells.numbers) or key not in {**ACROSS, **DOWN, **ENDS, **PAGES}:
            return False
        start, cells = self._start(), self.cells
        if key in ACROSS:
            to = cells.beside(start, ACROSS[key], 0)
        elif key in DOWN:
            to = cells.beside(start, 0, DOWN[key])
        elif key in ENDS:
            to = cells.ends(start)[ENDS[key]]
        elif cells.flowing or self._ways()[0] is self.verticalScrollBar():
            to = cells.beside(start, 0, PAGES[key] * max(1, self._room()[1] // cells.step[1]))
        else:
            to = cells.beside(start, PAGES[key] * max(1, self._room()[0] // cells.step[0]), 0)
        self.touched = self._keyed = True
        if held & Qt.ShiftModifier:
            if not cells.holds(self._anchor):
                self._anchor = start
            self.select(cells.between(self._anchor, to).tolist())
        else:
            self._anchor = to
        before, self.cursor_at = self.cursor_at, to
        self.bring_into_sight(to)
        self._refresh((before, to))
        self.looked_at.emit(to)
        return True

    # ------------------------------------------------------------- the widget
    def scrollContentsBy(self, dx, dy):
        """What stays in sight is moved, and only what comes into it painted."""
        view, area = self.viewport(), self._area()
        if self._dragging or abs(dx) >= area.width() or abs(dy) >= area.height():
            view.update()
        else:
            view.scroll(dx, dy, area)
            self._refresh_headings()
        self._look_again()
        self.moved.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._lay_out()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._let_go()  # (with Esc in the middle of a drag the button comes up somewhere else)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.refresh(self.cursor_at)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.refresh(self.cursor_at)

    def sizeHint(self):
        return QSize(640, 480)


def _some(places, room, step, marked):
    """Of the ``places`` of lines ``step`` px apart those whose names have ``room``: always
    the same ones, however far it is scrolled, and those that are ``marked``."""
    every, near = max(1, math.ceil(room / step)), [place for place in marked if place in places]
    free = [at for at in places if at % every == 0 and all(abs(at - one) * step >= room for one in near)]
    return sorted(free + near)
