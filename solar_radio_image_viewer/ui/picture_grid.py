"""
Many small pictures side by side: the overview of a series of images.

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
from PyQt5.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QKeySequence,
    QPainter,
    QPen,
    QTextOption,
    QWheelEvent,
)
from PyQt5.QtWidgets import QAbstractScrollArea, QApplication, QFrame, QToolTip

from .styles import FONT_META, MONO_FAMILY, SPACE_S, SPACE_XS, theme_manager, themed

PAD = 5  # px round a picture: the ground its selection shows on
CAPTION = 17  # px under it
GAP = 2  # px between two cells, at least
TABLE_PAD = 3  # the same in a table, whose pictures stand closer
LINE = 15  # px of a line of the headings
HEAD = 2 * LINE + SPACE_XS  # px that those of the columns take
SCROLL_MS = 30  # how often it scrolls while the mouse is held beyond its edge
NOTCH = 120  # of the wheel, in eighths of a degree

ACROSS = {Qt.Key_Left: -1, Qt.Key_Right: 1}
DOWN = {Qt.Key_Up: -1, Qt.Key_Down: 1}
ENDS = {Qt.Key_Home: 0, Qt.Key_End: -1}
PAGES = {Qt.Key_PageUp: -1, Qt.Key_PageDown: 1}


class Headings(NamedTuple):
    """What stands beside and over a table of pictures."""

    rows: list  # a text for each row
    columns: list  # and for each column
    days: list  # what stands over those from a column on, "" where nothing new does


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

    @classmethod
    def in_rows(cls, numbers, size, width):
        """``numbers`` one after the other, as many beside each other as the
        ``width`` has room for, spread over it."""
        columns = max(1, (width - 2 * SPACE_XS + GAP) // (size[0] + GAP))
        across = max(size[0] + GAP, (width - 2 * SPACE_XS) // columns)
        table = np.full((max(1, -(-len(numbers) // columns)), columns), -1)
        table.flat[: len(numbers)] = numbers
        corner = SPACE_XS + (across - size[0]) // 2, SPACE_XS
        return cls(table, size, (across, size[1] + GAP), corner)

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


class PictureGrid(QAbstractScrollArea):
    """The pictures in sight, and what the user does with them.

    The ``source`` is asked for what is painted, each time: ``picture(number)``
    is a QImage, None for one that is not there yet, or in words why there is
    none; ``caption(number)`` the texts that can stand under it, the longest
    first: the first that fits does. ``why_none(number)`` is the whole of why
    there is no picture, "" if there is one.
    """

    opened = pyqtSignal(int)  # a double-click on a picture, or Enter
    selection_changed = pyqtSignal()
    looked_at = pyqtSignal(int)  # the picture under the mouse, or that the keys came to; -1: none
    moved = pyqtSignal()  # there are others in sight
    size_turned = pyqtSignal(int)  # notches of the wheel, with Ctrl
    copy_asked = pyqtSignal()  # Ctrl+C
    menu_asked = pyqtSignal(QPoint)  # what can be done with those selected, at this place of the screen

    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.NoFrame)
        self.setAccessibleName("Overview")
        self.setFocusPolicy(Qt.StrongFocus)
        self.viewport().setMouseTracking(True)
        # (the whole of it is painted here)
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent)
        self._source = source
        self._numbers = np.empty(0, int)  # in their order, or a table of them
        self._headings = None  # of a table
        self._head = 0, 0  # the room they take: width, height
        self.picture_size = 128, 128
        self.cells = Cells(np.full((1, 1), -1), (1, 1), (1, 1))
        self.current = -1  # the image on screen
        self.selected = set()
        self.cursor_at = -1  # where the keys are
        self._keyed = False  # it was the keys that moved there: it is marked
        self._anchor = -1  # where what Shift selects begins
        self._under = -1  # the picture under the mouse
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
    def arrange(self, numbers, size, headings=None):
        """Show the pictures ``numbers``, ``size`` (width, height) large: one
        after the other, or, with ``headings``, as the table [row, column]
        they are, -1 where there is none. What is no more among them is
        selected no more."""
        self._numbers, self.picture_size, self._headings = numbers, size, headings
        self._lay_out()
        there = {number for number in self.selected if self.cells.holds(number)}
        if there != self.selected:
            self.selected = there
            self.selection_changed.emit()
        if not self.cells.holds(self.cursor_at):
            self.cursor_at, self._keyed = -1, False
        if not self.cells.holds(self._anchor):
            self._anchor = -1
        if not self.cells.holds(self._under):
            self._under = -1

    def set_current(self, number):
        """The image on screen."""
        if number != self.current:
            before, self.current = self.current, number
            if self._headings is None:
                self.refresh(before)
                self.refresh(number)
            else:
                self.viewport().update()  # (its headings are marked too)

    def set_size(self, size):
        """The pictures are ``size`` large from now on."""
        if size != self.picture_size:
            self.picture_size = size
            self._lay_out()

    def refresh(self, number=None):
        """Paint a picture again, or all of them."""
        if number is None:
            self.viewport().update()
        elif self.cells.holds(number):
            self.viewport().update(self._on_view(self.cells.rect(number)).adjusted(-2, -2, 2, 2))

    def _lay_out(self):
        """Work out where the pictures stand. One of them stays where it is."""
        steady = self.steady()
        before = self._on_view(self.cells.rect(steady)).center() if steady >= 0 else None
        self._head = self._head_size()
        width, height = self.picture_size
        if self._headings is None:
            size = width + 2 * PAD, height + 2 * PAD + CAPTION
            self.cells = Cells.in_rows(self._numbers, size, self.viewport().width())
        else:
            size = width + 2 * TABLE_PAD, height + 2 * TABLE_PAD
            self.cells = Cells(self._numbers, size, size, flowing=False)
        self._set_ranges()
        if not self.touched and self.cells.holds(self._middle):
            self._centre(self._middle)
        elif steady >= 0 and self.cells.holds(steady):
            away = self._on_view(self.cells.rect(steady)).center() - before
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + away.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() + away.y())
        self.viewport().update()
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

    def _head_size(self):
        if self._headings is None:
            return 0, 0
        metrics = QFontMetricsF(self._font())
        widest = max((metrics.horizontalAdvance(text) for text in self._headings.rows), default=0)
        return math.ceil(widest) + SPACE_S + SPACE_S, HEAD

    def height_for(self, rows, height):
        """How high this is with so many rows of a table in sight, whose
        pictures are ``height`` high."""
        return HEAD + rows * (height + 2 * TABLE_PAD) + self.horizontalScrollBar().sizeHint().height()

    def _set_ranges(self):
        for bar, room, extent, step in zip(
            (self.horizontalScrollBar(), self.verticalScrollBar()), self._room(), self.cells.extent, self.cells.step
        ):
            bar.setRange(0, max(0, extent - room))
            bar.setPageStep(max(1, room))
            bar.setSingleStep(max(1, min(step // 3, 60)))

    def _room(self):
        """The width and height there are for pictures."""
        view = self.viewport()
        return max(1, view.width() - self._head[0]), max(1, view.height() - self._head[1])

    def _sight(self):
        """The part of the sheet that is in sight."""
        return QRect(self.horizontalScrollBar().value(), self.verticalScrollBar().value(), *self._room())

    def _on_view(self, rect):
        """A ``rect`` (or point) of the sheet, on the widget."""
        return rect.translated(
            self._head[0] - self.horizontalScrollBar().value(), self._head[1] - self.verticalScrollBar().value()
        )

    def _on_sheet(self, point):
        return point + QPoint(
            self.horizontalScrollBar().value() - self._head[0], self.verticalScrollBar().value() - self._head[1]
        )

    def in_sight(self, around=0):
        """The pictures in sight, the nearest to the middle first; ``around``:
        those so many views beside it, too."""
        wide, high = (round(around * room) for room in self._room())
        return self.cells.outwards(self._sight().adjusted(-wide, -high, wide, high))

    def sees(self, number):
        """Whether a picture is in sight, or some of it."""
        return self.cells.holds(number) and self._sight().intersects(self.cells.rect(number))

    def centre_on(self, number):
        """Have a picture in the middle, till the user touches the view: it
        stays there while the widget gets its size."""
        self._middle, self.touched = number, False
        if self.cells.holds(number):
            self._centre(number)

    def _touch(self):
        self.touched = True

    def _centre(self, number):
        middle, (width, height) = self.cells.rect(number).center(), self._room()
        self.horizontalScrollBar().setValue(middle.x() - width // 2)
        self.verticalScrollBar().setValue(middle.y() - height // 2)

    def bring_into_sight(self, number):
        """Scroll as far as it takes to see a picture whole."""
        if not self.cells.holds(number):
            return
        self._middle = -1
        rect, (width, height) = self.cells.rect(number), self._room()
        for bar, start, size, room in (
            (self.horizontalScrollBar(), rect.x(), rect.width(), width),
            (self.verticalScrollBar(), rect.y(), rect.height(), height),
        ):
            if start - SPACE_XS < bar.value():
                bar.setValue(start - SPACE_XS)
            elif start + size + SPACE_XS > bar.value() + room:
                bar.setValue(start + size + SPACE_XS - room)

    # ----------------------------------------------------------- the selection
    def select(self, numbers):
        """Select these pictures, and no others."""
        numbers = set(map(int, numbers))
        if numbers != self.selected:
            self.selected = numbers
            self.viewport().update()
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
        self.cursor_at = number

    # ------------------------------------------------------------- painting
    def _font(self):
        font = QFont(self.font())
        font.setPointSize(FONT_META)
        return font

    def _clock_font(self):
        font = self._font()
        font.setFamily(MONO_FAMILY)
        return font

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        palette = theme_manager.palette
        painter.fillRect(event.rect(), QColor(palette["canvas"]))
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        area = QRect(*self._head, *self._room())
        painter.setClipRect(area.intersected(event.rect()))
        for number in self.cells.within(self._sheet_part(area.intersected(event.rect()))).tolist():
            self._paint_cell(painter, palette, number, self._on_view(self.cells.rect(number)))
        if self._dragging:
            self._paint_band(painter, palette)
        painter.setClipping(False)
        if self._headings is not None:
            self._paint_headings(painter, palette)
        painter.end()

    def _sheet_part(self, rect):
        return QRect(self._on_sheet(rect.topLeft()), rect.size())

    def _paint_cell(self, painter, palette, number, cell):
        table = self._headings is not None
        pad = TABLE_PAD if table else PAD
        well = QRect(cell.topLeft() + QPoint(pad, pad), QSize(*self.picture_size))
        ground = None
        if number in self.selected:
            ground = QColor(palette["highlight"])
            ground.setAlpha(150 if table else 80)  # (in a table there is but a thin ring of it)
        elif number == self._under:
            ground = QColor(palette["text"])
            ground.setAlpha(20)
        if ground is not None:
            painter.setPen(Qt.NoPen)
            painter.setBrush(ground)
            painter.drawRoundedRect(cell, pad, pad)
        picture = self._source.picture(number)
        if isinstance(picture, QImage):
            painter.drawImage(well, picture)
        else:
            painter.fillRect(well, QColor(palette["base"]))
            if picture:
                self._paint_why(painter, palette, well, picture)
        if number == self.current:
            self._outline(painter, well, palette["highlight"], 2)
        if number == self.cursor_at and self._keyed and self.hasFocus():
            self._outline(painter, cell.adjusted(1, 1, -1, -1), palette["text_strong"], 1)
        if not table:
            self._paint_caption(painter, palette, number, QRect(cell.x(), well.bottom() + 2, cell.width(), CAPTION))

    @staticmethod
    def _outline(painter, rect, colour, width):
        painter.setPen(QPen(QColor(colour), width))
        painter.setBrush(Qt.NoBrush)
        half = width / 2
        painter.drawRoundedRect(QRectF(rect).adjusted(-half, -half, half, half), 2, 2)

    def _paint_why(self, painter, palette, well, words):
        painter.setFont(self._font())
        painter.setPen(QColor(palette["text_secondary"]))
        lines = QTextOption(Qt.AlignCenter)
        lines.setWrapMode(QTextOption.WordWrap)
        painter.drawText(QRectF(well).adjusted(SPACE_XS, 0, -SPACE_XS, 0), words, lines)

    def _paint_caption(self, painter, palette, number, line):
        painter.setFont(self._clock_font())
        metrics, texts = painter.fontMetrics(), self._source.caption(number)
        room = line.width() - 2
        text = next((text for text in texts if metrics.horizontalAdvance(text) <= room), None)
        if text is None:
            text = metrics.elidedText(texts[-1], Qt.ElideMiddle, room)
        if number == self.current:  # (as the mark on the timeline has it)
            self._paint_tag(painter, palette, line, metrics.horizontalAdvance(text))
        painter.setPen(QColor(palette["text" if number == self.current else "text_dim"]))
        painter.drawText(line, Qt.AlignCenter, text)

    @staticmethod
    def _paint_tag(painter, palette, line, width):
        tag = QRect(0, 0, min(line.width(), width + SPACE_S), LINE - 2)
        tag.moveCenter(line.center())
        painter.fillRect(tag, QColor(palette["highlight_soft"]))

    def _paint_band(self, painter, palette):
        band = self._on_view(QRect(self._press, self._on_sheet(self._mouse_at)).normalized())
        ground = QColor(palette["highlight"])
        painter.setPen(QPen(ground, 1))
        ground.setAlpha(40)
        painter.setBrush(ground)
        painter.drawRect(QRectF(band).adjusted(0.5, 0.5, -0.5, -0.5))

    def _paint_headings(self, painter, palette):
        """The headings, over the pictures that scroll under them. Those of the
        image on screen are marked."""
        (left, top), view, cells = self._head, self.viewport(), self.cells
        ground = QColor(palette["canvas"])
        painter.fillRect(QRect(0, 0, view.width(), top), ground)
        painter.fillRect(QRect(0, 0, left, view.height()), ground)
        row, column = cells.where(self.current) if cells.holds(self.current) else (-1, -1)
        sight = self._sight()
        painter.setFont(self._font())
        painter.setClipRect(QRect(0, top, left, view.height() - top))
        rows = cells.lines(1, sight.top(), sight.bottom())
        for at, text in enumerate(self._headings.rows[rows], rows.start):
            box = self._on_view(QRect(0, at * cells.step[1], 1, cells.size[1]))
            line = QRect(0, box.y(), left - SPACE_S, box.height())
            painter.setPen(QColor(palette["text" if at == row else "text_dim"]))
            painter.drawText(line, Qt.AlignRight | Qt.AlignVCenter, text)
        painter.setClipRect(QRect(left, 0, view.width() - left, top))
        painter.setFont(self._clock_font())
        metrics = painter.fontMetrics()
        columns = cells.lines(0, sight.left(), sight.right())
        end = -math.inf  # of the time written last: where columns are narrow, some go without
        for at, text in enumerate(self._headings.columns[columns], columns.start):
            box = self._on_view(QRect(at * cells.step[0], 0, cells.size[0], 1))
            line, width = QRect(box.x(), LINE, box.width(), LINE), metrics.horizontalAdvance(text)
            if line.center().x() - width / 2 < end + SPACE_XS and at != column:
                continue
            if at == column:
                self._paint_tag(painter, palette, line, width)
            painter.setPen(QColor(palette["text" if at == column else "text_dim"]))
            painter.drawText(line.adjusted(-width, 0, width, 0), Qt.AlignCenter, text)
            end = line.center().x() + width / 2
        self._paint_days(painter, palette, columns)
        painter.setClipping(False)

    def _paint_days(self, painter, palette, columns):
        """The dates, each at the column it begins at; the one that began
        before those in sight at the left."""
        left, step = self._head[0], self.cells.step[0]
        days = [(at, day) for at, day in enumerate(self._headings.days[: columns.stop]) if day]
        painter.setPen(QColor(palette["text_secondary"]))
        metrics, end = painter.fontMetrics(), math.inf
        for at, day in reversed(days):
            x = max(left, self._on_view(QRect(at * step, 0, 1, 1)).x()) + TABLE_PAD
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
        """The heading at a ``point`` of the widget, and the pictures it is of:
        "" and none where there is none."""
        beside, over, at = point.x() < self._head[0], point.y() < self._head[1], self._on_sheet(point)
        if beside == over:
            return "", []
        line = self.cells.lines(1, at.y(), at.y()) if beside else self.cells.lines(0, at.x(), at.x())
        texts = (self._headings.rows if beside else self._headings.columns)[line]
        numbers = self.cells.table[line] if beside else self.cells.table[:, line]
        return (texts[0], numbers[numbers >= 0].tolist()) if texts else ("", [])

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        self.touched, self._keyed = True, False
        keeps = event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)
        _heading, headed = self._heading_at(event.pos())
        if headed:
            self.select(self.selected | set(headed) if keeps else headed)
            return
        if event.x() < self._head[0] or event.y() < self._head[1]:
            return
        self._before_drag = frozenset(self.selected) if keeps else frozenset()
        self._press, self._mouse_at = self._on_sheet(event.pos()), event.pos()
        number = self._picture_at(event.pos())
        if number >= 0:
            self._pick(number, event.modifiers())
        elif not keeps:
            self.select(())
        self.viewport().update()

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
            headed = self._heading_at(event.pos())[1]
            self.viewport().setCursor(Qt.PointingHandCursor if headed else Qt.ArrowCursor)
            return
        self._mouse_at = event.pos()
        far = (self._on_view(QRect(self._press, QSize(1, 1))).topLeft() - event.pos()).manhattanLength()
        if self._dragging or far >= QApplication.startDragDistance():
            self._dragging = True
            self._look_at(-1)
            self._drag_on()
            if not QRect(*self._head, *self._room()).contains(event.pos()):
                self._scroll_on.start()

    def _drag_on(self):
        """What the band touches is selected."""
        self.select(self._before_drag.union(
            self.cells.within(QRect(self._press, self._on_sheet(self._mouse_at)).normalized()).tolist()
        ))
        self.viewport().update()

    def _scroll_with_drag(self):
        """The mouse is held beyond the edge: the further, the faster."""
        area, at = QRect(*self._head, *self._room()), self._mouse_at
        if not self._dragging or area.contains(at):
            self._scroll_on.stop()
            return
        for bar, low, high, here in (
            (self.horizontalScrollBar(), area.left(), area.right(), at.x()),
            (self.verticalScrollBar(), area.top(), area.bottom(), at.y()),
        ):
            bar.setValue(bar.value() + (max(0, here - high) + min(0, here - low)) // 2)
        self._drag_on()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._let_go()

    def _let_go(self):
        self._press, self._dragging = None, False
        self._scroll_on.stop()
        self.viewport().update()

    def mouseDoubleClickEvent(self, event):
        number = self._picture_at(event.pos())
        if event.button() == Qt.LeftButton and number >= 0:
            self._press = None
            self.select(())  # (it was not for this that the first click picked it)
            self.opened.emit(number)

    def _look_at(self, number):
        """The mouse is over a picture, or over none (-1)."""
        if number != self._under:
            before, self._under = self._under, number
            self.refresh(before)
            self.refresh(number)
            self.looked_at.emit(number)

    def viewportEvent(self, event):
        if event.type() == QEvent.Leave:
            self._look_at(-1)
        elif event.type() == QEvent.ToolTip:
            number = self._picture_at(event.pos())
            why = self._source.why_none(number) if number >= 0 else ""
            if why:
                QToolTip.showText(event.globalPos(), why, self.viewport(), self._on_view(self.cells.rect(number)))
            elif self._heading_at(event.pos())[1]:
                QToolTip.showText(event.globalPos(), f"Select all at {self._heading_at(event.pos())[0]}", self.viewport())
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
        return event.matches(QKeySequence.SelectAll) or bool(self.selected) and event.matches(QKeySequence.Copy)

    def keyPressEvent(self, event):
        """The keys that work on the pictures; the others are the window's."""
        key, held = event.key(), event.modifiers() & ~Qt.KeypadModifier
        if event.matches(QKeySequence.SelectAll):
            self.select_all()
        elif event.matches(QKeySequence.Copy):
            self.copy_asked.emit()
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
        self.cursor_at = to
        self.bring_into_sight(to)
        self.viewport().update()
        self.looked_at.emit(to)
        return True

    # ------------------------------------------------------------- the widget
    def scrollContentsBy(self, _dx, _dy):
        self.viewport().update()
        if self._under >= 0:  # (others came under the mouse)
            self._look_at(self._picture_at(self.viewport().mapFromGlobal(self.cursor().pos())))
        self.moved.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._headings is None and event.size().width() == event.oldSize().width():
            self._set_ranges()
            if not self.touched and self.cells.holds(self._middle):
                self._centre(self._middle)
            self.moved.emit()
        else:
            self._lay_out()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._let_go()  # (with Esc in the middle of a drag the button comes up somewhere else)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.viewport().update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.viewport().update()

    def sizeHint(self):
        return QSize(640, 480)
