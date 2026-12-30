"""
The table of what a window makes that writes a new file of each of many images
(ui/batch_window.py): the image, the new file, and what has become of it: made, there
already, or why not. It takes thousands of rows.
"""

import os
from typing import NamedTuple

from PyQt5.QtCore import QAbstractTableModel, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetrics, QKeySequence, QPainter, QPainterPath
from PyQt5.QtWidgets import QAbstractItemView, QApplication, QFrame, QHeaderView, QMenu, QStyle, QStyledItemDelegate, QTreeView

from ..processing.fits_io import image_stem
from ..remote.browser_parts import elide_name, where_it_differs, where_they_differ
from .icons import draw_icon
from .saving import show_in_folder
from .styles import CONTROL_HEIGHT, FONT_BODY, FONT_CAPTION, RADIUS, SPACE_M, SPACE_S, text_font, theme_manager
from .widgets import as_typed

IMAGE, OUTPUT = range(2)  # the columns
HEADERS = "Image", "New file"
ROW = CONTROL_HEIGHT
SIGN = 16  # px: the icon at the end of a row

# What has become of a new file, or will not come of it
PLANNED, THERE, WAITS, MADE, SKIPPED, FAILED, CANNOT = "", "there", "waits", "made", "skipped", "failed", "cannot be"
WITHOUT = FAILED, CANNOT  # there is none: its row says why
SIGNS = {MADE: ("check", "success"), FAILED: ("circle-alert", "error"), CANNOT: ("circle-alert", "warning")}  # the icon and its ink
INKS = {THERE: "text_2", WAITS: "text_3", SKIPPED: "text_3", FAILED: "error", CANNOT: "warning"}  # of its name (else "text")


class Line(NamedTuple):
    """One row. ``said`` is a word on the new file ("copied"), or why there is none."""

    image: str
    output: str = ""
    state: str = PLANNED
    said: str = ""

    def text(self):
        """The row as text, for the clipboard."""
        return "\t".join(filter(None, (self.image, self.output, self.state if self.state != PLANNED else "", self.said)))


def _name(path):
    return os.path.basename(path.rstrip("/\\"))


def _put_before(line):
    """How many letters the name of the new file has before that of its image: "tb_"."""
    return max(_name(line.output).find(image_stem(_name(line.image))), 0)


class _Lines(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.lines = []

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.lines)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        return HEADERS[section] if orientation == Qt.Horizontal and role == Qt.DisplayRole else None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        line = self.lines[index.row()]
        if role == Qt.UserRole:
            return line
        if role == Qt.DisplayRole:
            if index.column() == IMAGE:
                return _name(line.image)
            return line.said if line.state in WITHOUT else _name(line.output)
        if role == Qt.ToolTipRole:
            path = line.image if index.column() == IMAGE else line.output
            return as_typed("\n".join(filter(None, (path, index.column() == OUTPUT and line.said))))
        if role == Qt.AccessibleDescriptionRole and index.column() == OUTPUT:
            return line.said or line.state
        return None


class _Head(QHeaderView):
    """The names of the columns, over a line."""

    def __init__(self, parent):
        super().__init__(Qt.Horizontal, parent)
        self.setSectionsClickable(False)
        self.setStretchLastSection(False)

    def sizeHint(self):
        return QSize(super().sizeHint().width(), ROW)

    def paintSection(self, painter, rect, column):
        painter.save()
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(theme_manager.palette["text_3"]))
        painter.drawText(_inside(rect), Qt.AlignLeft | Qt.AlignVCenter, HEADERS[column])
        painter.restore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.fillRect(SPACE_S, self.height() - 1, self.width() - 2 * SPACE_S, 1, QColor(theme_manager.palette["line"]))
        painter.end()


def _inside(rect):
    """The part of a cell that its text has."""
    return rect.adjusted(SPACE_S, 0, -SPACE_S, 0)


class _Cell(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(80, ROW)

    def paint(self, painter, option, index):
        palette, line, rect = theme_manager.palette, index.data(Qt.UserRole), _inside(option.rect)
        ink, text = INKS.get(line.state, "text"), index.data() or ""
        painter.save()
        if index.column() == IMAGE:
            ink = "text" if line.state in (FAILED, MADE) else "text_2"
        else:
            sign, sign_ink = SIGNS.get(line.state, ("", ""))
            if sign:
                draw_icon(painter, sign, QRect(rect.right() + 1 - SIGN, rect.center().y() - SIGN // 2 + 1, SIGN, SIGN), palette[sign_ink])
            if sign or self.parent().signs:  # (their place is kept, so that what is said stands in line)
                rect.setRight(rect.right() - SIGN - SPACE_S)
            if line.said and line.state not in WITHOUT:
                small = text_font(FONT_CAPTION)
                painter.setFont(small)
                painter.setPen(QColor(palette["text_3"]))
                painter.drawText(rect, Qt.AlignRight | Qt.AlignVCenter, line.said)
                rect.setRight(rect.right() - QFontMetrics(small).horizontalAdvance(line.said) - SPACE_M)
        font = text_font(FONT_BODY)
        metrics = QFontMetrics(font)
        painter.setFont(font)
        painter.setPen(QColor(palette[ink if option.state & QStyle.State_Enabled else "text_off"]))
        as_name = index.column() == IMAGE or line.state not in WITHOUT
        if not as_name:
            text = metrics.elidedText(text, Qt.ElideRight, rect.width())
        elif metrics.horizontalAdvance(text) > rect.width():
            keeps = _put_before(line) if index.column() == OUTPUT else 0
            text = elide_name(text, metrics, rect.width(), self.parent().tells(index.row(), index.column()), keeps)
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.restore()


class FilesTable(QTreeView):
    """``show_lines(lines)`` fills it, ``put(row, line)`` says what has become of
    one. ``opened`` sends the new file that a double-click or Enter was on. Ctrl+C
    copies the rows chosen, or all of them."""

    opened = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("FileList")
        self.setHeader(_Head(self))
        self.setItemDelegate(_Cell(self))
        self.signs = False  # whether rows have an icon at their end
        self._tells = {}  # column -> where all the names in it differ
        self._lines = _Lines(self)
        self.setModel(self._lines)
        self.header().setMinimumSectionSize(60)
        self.header().setSectionResizeMode(IMAGE, QHeaderView.Fixed)
        self.header().setSectionResizeMode(OUTPUT, QHeaderView.Stretch)
        self._image_has = 1.0  # the part of the width that is the image's
        self.setRootIsDecorated(False)
        self.setItemsExpandable(False)
        self.setIndentation(0)
        self.setUniformRowHeights(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(ROW)
        self.setFrameShape(QFrame.NoFrame)
        self.setMouseTracking(True)
        self.setAccessibleName("The images and the new files")
        self.doubleClicked.connect(lambda index: self._open(index.row()))
        self._under = -1  # the row under the pointer
        self._follows = True  # the run is kept in sight, until the user looks elsewhere
        self._come_to = 0  # the row that it has come to
        self.verticalScrollBar().sliderPressed.connect(self._look_elsewhere)

    # -------------------------------------------------------------- what is in it
    def show_lines(self, lines, signs=False):
        """The rows are ``lines``. Where the table is ``signs``, their icons have a
        place of their own."""
        self.signs = signs
        self._follows, self._come_to = True, 0
        self._lines.beginResetModel()
        self._lines.lines = list(lines)
        self._lines.endResetModel()
        self._tells = {}
        self.setColumnHidden(OUTPUT, not any(line.output or line.said for line in self._lines.lines))
        # (why there is no new file is a sentence)
        without = any(line.state in WITHOUT for line in self._lines.lines)
        self._image_has = 1.0 if self.isColumnHidden(OUTPUT) else 0.4 if without else 0.5
        self._share_the_width()
        self.verticalScrollBar().setValue(0)

    def _share_the_width(self):
        self.header().resizeSection(IMAGE, round(self._image_has * self.viewport().width()))

    def resizeEvent(self, event):
        self._share_the_width()
        super().resizeEvent(event)

    def lines(self):
        return self._lines.lines

    def tells(self, row, column):
        """Where the name in a ``column`` of a ``row`` differs from all the others there,
        and from those above and below it (see elide_name)."""
        if column not in self._tells:
            self._tells[column] = where_they_differ([_name(line[column]) for line in self.lines() if line[column]])
        beside = [_name(line[column]) for line in self.lines()[max(row - 1, 0):row + 2]]
        return self._tells[column], where_it_differs(_name(self.lines()[row][column]), beside)

    def put(self, row, line):
        self._lines.lines[row] = line
        self._lines.dataChanged.emit(self._lines.index(row, IMAGE), self._lines.index(row, OUTPUT))
        if line.state in (MADE, FAILED):
            # (never back up: images are worked on side by side, and one of the first may be done late)
            self._come_to = max(self._come_to, min(row + 2, len(self._lines.lines) - 1))
            if self._follows:
                self.scrollTo(self._lines.index(self._come_to, IMAGE))

    def _look_elsewhere(self):
        self._follows = False

    def wheelEvent(self, event):
        self._look_elsewhere()
        super().wheelEvent(event)

    # ----------------------------------------------------------- the mouse and keys
    def _chosen(self):
        return sorted({index.row() for index in self.selectionModel().selectedIndexes()})

    def _open(self, row):
        if 0 <= row < len(self.lines()) and self.lines()[row].state in (MADE, THERE, SKIPPED):
            self.opened.emit(self.lines()[row].output)

    def copy(self):
        rows = self._chosen() or range(len(self.lines()))
        QApplication.clipboard().setText("\n".join(self.lines()[row].text() for row in rows))

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Copy):
            self.copy()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter) and self._chosen():
            self._open(self._chosen()[0])
        elif event.key() == Qt.Key_Escape:
            event.ignore()  # (the window's)
        else:
            self._look_elsewhere()
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        row = self.indexAt(event.pos()).row()
        if row < 0:
            return
        line, menu = self.lines()[row], QMenu(self)
        there = line.state in (MADE, THERE, SKIPPED)
        menu.addAction("Open in a new tab", lambda: self._open(row)).setEnabled(there)
        menu.addAction("Show in folder", lambda: show_in_folder(line.output if there else line.image))
        menu.addAction("Copy", self.copy)
        menu.exec_(event.globalPos())
        menu.deleteLater()

    def mouseMoveEvent(self, event):
        self._go_under(self.indexAt(event.pos()).row())
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._go_under(-1)
        super().leaveEvent(event)

    def _go_under(self, row):
        if row != self._under:
            self._under = row
            self.viewport().update()

    def drawRow(self, painter, option, index):
        chosen = self.selectionModel().isRowSelected(index.row(), index.parent())
        if chosen or index.row() == self._under:
            shape = QPainterPath()
            shape.addRoundedRect(QRectF(0, option.rect.top(), self.viewport().width(), ROW), RADIUS, RADIUS)
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.fillPath(shape, QColor(theme_manager.palette["accent_soft" if chosen else "fill"]))
            painter.restore()
        super().drawRow(painter, option, index)
