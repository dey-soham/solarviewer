"""
The window Log files: the lines of a log in a table, by level and by what is
searched for, and followed while the file grows.

It can be used while the pipeline is running to monitor progress, or after a
run to analyze its log. ``log_lines`` reads the lines: a LogFileLoader those
the file has, off the window's thread, and the LogMonitorThread those that
come after.

Author: Soham Dey
Date: April 2025
"""

import csv
import glob
import logging
import os
import re
import sys
import threading
import time
from bisect import bisect_left, bisect_right
from contextlib import nullcontext
from heapq import nlargest
from queue import Empty, Queue

from PyQt5.QtCore import (
    QAbstractTableModel,
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QPointF,
    QRect,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QThread,
    QTimer,
    pyqtSignal,
)
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QFontMetricsF, QKeySequence, QPainter, QTextLayout, QTextOption
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QAction,
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QShortcut,
    QSpinBox,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..app_logging import LOG_FILE
from ..ui.activity import begin_activity
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import busy
from ..ui.card import Card
from ..ui.controls import Switch
from ..ui.empty_canvas import Small, Start
from ..ui.errors import message_box
from ..ui.file_viewer import EmptyPage, FileViewer
from ..ui.icons import as_search_field, set_icon
from ..ui.messages import toast
from ..ui.recent_files import LOGS
from ..ui.saving import ask_save_path
from ..ui.styles import (
    FONT_CAPTION,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    mono_font,
    set_hand_cursor,
    set_tone,
    text_font,
    theme_manager,
)
from ..ui.widgets import link_button, quiet_button, segmented
from ..utils.saved_settings import saved
from .log_lines import ERROR, INFO, LEVELS, LogLines, log_entry
from .spectra_common import write_replacing

logger = logging.getLogger(__name__)

_ROOT = QModelIndex()  # the one parent of a flat table model
RANK_ROLE = Qt.UserRole  # of a row: its place in LEVELS

SEARCH_PAUSE_MS = 250  # the search runs once typing pauses this long
FILTER_BUSY_LINES = 500000  # filtering a log this long is a noticeable wait
LOAD_REPORT_LINES = 20000  # a load reports and looks for Stop this often
TAIL_BYTES = 256  # of what was read, kept to know the file by
ROW_HEIGHT = 24
MOST_LINES = 20  # that one message goes on over, where long ones are wrapped
LAST_LINES = 100  # shown while only the last are, until another number is set
LAST_FOLDER = "log_viewer/last_folder"  # (setting) where opening a log starts
WRAP = "log_viewer/wrap"  # (setting) whether long messages are wrapped

# What a level is called on its track, and what is seen with it
TRACK = (
    ("All", "every line, those too that only help to find faults in a program (DEBUG)"),
    ("Info", "all lines but the DEBUG ones, which only help to find faults in a program"),
    ("Warnings", "warnings and errors"),
    ("Errors", "errors, each with all the lines that belong to it"),
    ("Critical", "only what stopped a program (CRITICAL or FATAL)"),
)
ABOUT = "A log is what a program wrote while it worked: what it did, when, and what went wrong."
WHICH = (
    "Those of the SIMPL pipeline, of CASA and of SolarViewer are read with their times and levels, "
    "and any other text as it stands."
)
OWN_LOG = "What SolarViewer itself has written, to look for what went wrong in it"
FOLLOWS = "New lines are shown as they are written"
DOES_NOT_FOLLOW = "New lines are not shown: “Follow” is off"

_ALIVE = set()  # running threads, which can outlive the window on a dead disk


def counted(number):
    return "1 line" if number == 1 else f"{number:,} lines"


def why_not(error, deed="read it"):
    """Why a log file could not be read, or a table not written, in a sentence."""
    if isinstance(error, IsADirectoryError):
        return "It is a folder."
    if isinstance(error, PermissionError):
        return f"You have no permission to {deed}."
    said = getattr(error, "strerror", None) or str(error) or type(error).__name__
    return said if said.endswith(".") else f"{said}."


# ----------------------------------------------------------- reading the file


def renamed_logs(log_file):
    """The files that ``log_file`` may have been renamed to, the newest first:
    a program that keeps its logs short makes it run.log.1, which becomes
    run.log.2 the next time, and so on. Those not numbered come last."""

    def place(path):
        ending = path.rpartition(".")[2]
        return (0, int(ending)) if ending.isdecimal() else (1, ending)

    return sorted(glob.glob(f"{glob.escape(log_file)}.*"), key=place)


def lines_from(path, start=0):
    """The lines, as bytes, that the file ``path`` has from byte ``start`` on."""
    with open(path, "rb") as f:
        f.seek(start)
        return f.readlines()


class LogFileLoader(QThread):
    """Reads a whole log file and hands over its entries at the end, so what
    the window shows stays as it is until the new file is there, and Stop
    (``stop``) leaves it alone. ``task`` is the Activity to report to."""

    loaded = pyqtSignal(object, object)  # entries, how many bytes the whole lines have
    failed = pyqtSignal(object)

    def __init__(self, path, task):
        super().__init__()
        self.path = path
        self.task = task
        self.stop = False
        # What the monitor goes on with
        self.lines = LogLines()
        self.tail = b""  # the end of the whole lines
        self.begun = b""  # a last line without its end: maybe it is still written
        self.unfinished = 0  # how many of the entries are of that one
        _ALIVE.add(self)
        self.finished.connect(lambda: _ALIVE.discard(self))

    def run(self):
        try:
            megabytes = os.path.getsize(self.path) // 1000000
            if megabytes > 1:
                name = os.path.basename(self.path)
                self.task.update(label=f"Reading {name}, {megabytes:,} MB…", done=0, total=megabytes)
            entries = []
            count = 0
            with open(self.path, "rb") as f:
                # A log emptied while its program goes on writing starts with
                # a hole: zeros, as many as it had bytes
                while not self.stop and f.peek() and not f.peek().strip(b"\0"):
                    f.seek(len(f.peek()), os.SEEK_CUR)
                position = f.tell()
                if b"\0" in f.peek().lstrip(b"\0") or position and not f.peek():
                    raise ValueError("It is not a text file.")
                for raw in f:
                    if not raw.endswith(b"\n"):
                        self.begun = raw
                        begun = [log_entry(record) for record in self.lines.begun(raw)]
                        self.unfinished = len(begun)
                        entries.extend(begun)
                        break
                    position += len(raw)
                    self.tail = (self.tail + raw)[-TAIL_BYTES:]
                    entries.extend(map(log_entry, self.lines.records(raw)))
                    count += 1
                    if count % LOAD_REPORT_LINES == 0:
                        if self.stop:
                            return
                        self.task.update(done=position // 1000000)
        except Exception as e:
            self.failed.emit(e)
        else:
            self.loaded.emit(entries, position)


class LogMonitorThread(QThread):
    """Thread for monitoring log queue and emitting signals when new logs arrive."""

    log_received = pyqtSignal(object)  # Signal emitted when new log is received
    # New lines of the file, together: a line at a time would flood the window.
    # Generation, list of LogRecord, how many of the last are of a line without
    # its end: they give way to the next ones, which have it as far as it got
    logs_received = pyqtSignal(object, object, object)
    restarted = pyqtSignal(object)  # generation: the lines to come are a new file's

    def __init__(self, log_queue, parent=None, log_file=None):
        super().__init__(parent)
        self.log_queue = log_queue
        self.log_file = log_file
        self.running = True
        self.last_file_position = 0  # the end of its whole lines
        self._tail = b""  # what the file has just before that position
        self._begun = b""  # and after it: a line without its end
        self._changed = None  # when the file was changed, at the last look
        self._lines = LogLines()
        self.last_file_check = 0
        self.file_check_interval = 0.5  # Check file every 0.5 seconds
        self.following = True  # False: the file is left alone (Follow is off)
        self.generation = 0  # bumped when another file or position is set
        self._lock = threading.Lock()  # never held during a read
        _ALIVE.add(self)
        self.finished.connect(lambda: _ALIVE.discard(self))

    def run(self):
        """Main thread loop to check for new logs."""
        while self.running:
            try:
                # Get log record from queue with timeout
                log_record = self.log_queue.get(block=True, timeout=0.1)
                self.log_received.emit(log_record)
            except Empty:
                # No logs in queue, check if we should monitor file directly
                current_time = time.time()
                if (
                    self.following
                    and self.log_file
                    and os.path.exists(self.log_file)
                    and (current_time - self.last_file_check)
                    >= self.file_check_interval
                ):
                    self.last_file_check = current_time
                    self._check_log_file()

                # Small sleep to reduce CPU usage
                time.sleep(0.01)
            except Exception as e:
                logger.warning(f"Error in log monitor thread: {e}")

    def _check_log_file(self):
        """Check if the log file has changed and process new entries."""
        try:
            with self._lock:
                generation = self.generation
                log_file = self.log_file
                position = self.last_file_position
                tail = self._tail
                seen = self._begun
                lines = self._lines

            state = os.stat(log_file)
            size = position + len(seen)
            restarted = state.st_size < size  # cut back or started afresh
            if state.st_size == size and state.st_mtime_ns == self._changed:
                return

            records = []
            with open(log_file, "rb") as f:
                if not restarted:
                    f.seek(position - len(tail))
                    # (or another file is in its place, as long already)
                    restarted = f.read(len(tail + seen)) != tail + seen
                if restarted:
                    # All of it is new, after what the one before still got
                    for raw in self._left_behind(log_file, position, tail, seen) or [seen]:
                        records.extend(lines.records(raw) if raw else ())
                    position, tail, lines = 0, b"", LogLines()

                # Read new lines
                f.seek(position)
                new_lines = f.readlines()

            # A last line without its end may be one that is being written: it
            # is shown as far as it goes, and read again as it goes on
            begun = b"" if not new_lines or new_lines[-1].endswith(b"\n") else new_lines.pop()
            added = b"".join(new_lines)

            with self._lock:
                if generation != self.generation:
                    return  # another file now: these lines belong to no one
                self.last_file_position = position + len(added)
                self._tail = (tail + added)[-TAIL_BYTES:]
                self._begun = begun
                self._changed = state.st_mtime_ns
                self._lines = lines

            if restarted:
                self.restarted.emit(generation)
            for raw in new_lines:
                records.extend(lines.records(raw))
            if records or begun != seen:
                unfinished = lines.begun(begun) if begun else []
                self.logs_received.emit(generation, records + unfinished, len(unfinished))
        except Exception as e:
            logger.warning(f"Error checking log file: {e}")

    @staticmethod
    def _left_behind(log_file, position, tail, seen):
        """The lines that ``log_file`` got from ``position`` on, if it was
        renamed since the last look and a new file is in its place. It is known
        by ``tail`` and ``seen``: what it had before that position, and there."""
        paths = renamed_logs(log_file) if tail or seen else []
        for place, path in enumerate(paths):
            try:
                with open(path, "rb") as f:
                    f.seek(position - len(tail))
                    if f.read(len(tail + seen)) != tail + seen:
                        continue
                lines = lines_from(path, position)
                if path.rpartition(".")[2].isdecimal():
                    # Renamed more than once: those with lower numbers follow on it
                    changed = os.path.getmtime(path)
                    for later in reversed(paths[:place]):
                        if os.path.getmtime(later) >= changed:
                            lines += lines_from(later)
                return lines
            except OSError as e:
                logger.warning(f"Could not read {path}: {e}")
        return []

    def follow(self, log_file, position, tail=b"", lines=None, begun=b""):
        """Monitor ``log_file`` from byte ``position`` on, where ``tail`` is
        what it has before that, ``lines`` the LogLines that read it, and
        ``begun`` a line without its end that it has there."""
        with self._lock:
            self.log_file = log_file
            self.last_file_position = position
            self._tail = tail
            self._begun = begun
            self._changed = None
            self._lines = lines or LogLines()
            self.generation += 1

    def stop(self):
        """Stop the thread. A read stuck on a dead network disk does not hold
        up the window closing: the thread ends when the read does."""
        self.running = False
        self.wait(2000)


# ------------------------------------------------------------------ the table


class LineNumbers(QHeaderView):
    """The number of each line in the log, beside the first line of its row."""

    def __init__(self):
        super().__init__(Qt.Vertical)
        self.setSectionsClickable(True)
        self.setMinimumSectionSize(ROW_HEIGHT)
        self.setDefaultSectionSize(ROW_HEIGHT)

    def sizeHint(self):
        """Room for the number of the last line of the log, shown or not: the lines
        stay where they are as the filters change."""
        lines = len(self.model().log_model.logs) if self.model() is not None else 0
        digits = max(3, len(str(lines)))
        return QSize(QFontMetrics(text_font(FONT_CAPTION)).horizontalAdvance("0" * digits) + 2 * SPACE_S, ROW_HEIGHT)

    def paintSection(self, painter, rect, row):
        palette = theme_manager.palette
        painter.save()
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_3"]))
        number = str(self.model().headerData(row, Qt.Vertical))
        painter.drawText(rect.adjusted(0, 0, -SPACE_S, ROW_HEIGHT - 1 - rect.height()), Qt.AlignRight | Qt.AlignVCenter, number)
        painter.restore()


class LogTableWidget(QTableView):
    """The table of the lines. Each column has room for its longest text, and
    the message column the spare width as well; when they do not fit, the
    table scrolls sideways, but not because of the line selected. A long
    source, as one of CASA's that names a file, is cut before that: the
    messages have at least half of the table. ``wrapped``: a message that is
    too long goes on in further lines of its row instead."""

    SOURCE, MESSAGE = 2, 3
    typed = pyqtSignal(str)  # text typed in the table: a search

    def __init__(self):
        super().__init__()
        self.setAccessibleName("The lines of the log")
        self.wrapped = False
        self.over = -1  # the row under the pointer
        self._fits_rows = False  # it is about to
        self._needed = [0] * (self.MESSAGE + 1)  # the width of each column's texts
        self._fitted = {}  # column: the width it was given
        self.setVerticalHeader(LineNumbers())
        self.horizontalHeader().sectionResized.connect(self._on_resized)

    def fit_columns(self, widths):
        """To call with the width each column's texts need. (Qt would measure
        those of the first thousand rows, and cut a longer one further down.)"""
        self._needed = [min(width, self.horizontalHeader().maximumSectionSize()) for width in widths]
        self._fit()

    def _fit(self):
        header, room = self.horizontalHeader(), self.viewport().width()
        for column, width in enumerate(self._needed[: self.MESSAGE]):
            if column == self.SOURCE and sum(self._needed) > room:
                before = sum(header.sectionSize(column) for column in range(self.SOURCE))
                width = min(width, room // 2 - before)
            width = max(width, header.sectionSizeHint(column))
            had = header.sectionSize(column)
            drawn = self._fitted.get(column, had) != had  # by the user, who is right
            self._fitted[column] = width
            if not drawn:
                self.setColumnWidth(column, width)
        self._fit_message_column()

    def _fit_message_column(self):
        header = self.horizontalHeader()
        others = sum(header.sectionSize(column) for column in range(self.MESSAGE))
        needed = LEAST_MESSAGE if self.wrapped else self._needed[self.MESSAGE]
        self.setColumnWidth(self.MESSAGE, max(needed, self.viewport().width() - others))

    def _on_resized(self, column, _old, _new):
        if column != self.MESSAGE:
            self._fit_message_column()

    def resizeEvent(self, event):
        bar = self.verticalScrollBar()
        at_end = 0 < bar.maximum() == bar.value()
        super().resizeEvent(event)
        self._fit()
        if at_end:  # (which stays in view as the window gets smaller)
            self.scrollToBottom()

    def rowCount(self):
        return self.model().rowCount()

    def currentRow(self):
        return self.currentIndex().row()

    def viewportEvent(self, event):
        """The row under the pointer is lit, and not one cell of it."""
        kind = event.type()
        if kind in (QEvent.HoverEnter, QEvent.HoverMove, QEvent.HoverLeave):
            row = -1 if kind == QEvent.HoverLeave else self.rowAt(event.pos().y())
            before, self.over = self.over, row
            for one in {before, row} - {-1} if row != before else ():
                self.viewport().update(0, self.rowViewportPosition(one), self.viewport().width(), self.rowHeight(one))
        return super().viewportEvent(event)

    # --- the rows of wrapped messages
    def set_wrapped(self, on):
        """Whether long messages go on in further lines."""
        self.wrapped = on
        self.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)  # (every row has that height again)
        self._fit_message_column()
        self.updateGeometries()

    def updateGeometries(self):
        super().updateGeometries()
        self._fit_rows_in_view()

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        if dy:
            self._fit_rows_in_view()

    def _fit_rows_in_view(self):
        """The rows in view as high as their messages need. (Those of a long
        log all at once would take minutes: a row that comes into view has its
        height then. The table scrolls by rows, so that the first one in view
        stays where it is.)"""
        if not self.wrapped or self._fits_rows or self.model() is None:
            return
        self._fits_rows, bar = True, self.verticalScrollBar()
        try:
            for _ in range(5):  # (higher ones push others out of view, lower ones let some in)
                at_end = bar.value() == bar.maximum() > 0
                if not self._fit_rows(*((self.rowCount() - 1, -1) if at_end else (bar.value(), 1))):
                    break
                super().updateGeometries()  # (so far it scrolls now)
                if at_end:
                    bar.setValue(bar.maximum())
        finally:
            self._fits_rows = False

    def _fit_rows(self, row, step):
        """The row ``row`` and those after it, or for a ``step`` of -1 before
        it, as high as they need to be, until they fill the view. Returns
        whether one of them had another height."""
        header, room, changed = self.verticalHeader(), self.viewport().height(), False
        header.setUpdatesEnabled(False)  # (else each would work out where all the rows are)
        while room > 0 and 0 <= row < self.rowCount():
            height = self._height_of(row)
            if height != header.sectionSize(row):
                header.resizeSection(row, height)
                changed = True
            room -= height
            row += step
        header.setUpdatesEnabled(True)
        return changed

    def _height_of(self, row):
        index = self.model().index(row, self.MESSAGE)
        width = self.columnWidth(self.MESSAGE) - 2 * TEXT_LEFT
        layout = laid_out(index.data(), index.data(Qt.FontRole), width, MOST_LINES)
        return ROW_HEIGHT + round(height_of(layout) - layout.lineAt(0).height())

    # --- where it stands
    def scrollTo(self, index, hint=QAbstractItemView.EnsureVisible):
        # (the scroll bar may still end where the rows before did)
        self.executeDelayedItemsLayout()
        if self.wrapped and self._fit_rows(index.row(), -1):  # (which tells how far to go for it)
            super().updateGeometries()
        # Capture current horizontal scroll position
        h_val = self.horizontalScrollBar().value()
        # Perform standard scroll (handles vertical positioning smoothly)
        super().scrollTo(index, hint)
        # Force horizontal scrollbar back to its original position
        self.horizontalScrollBar().setValue(h_val)

    def keyboardSearch(self, text):
        # (Qt would go to the next row whose first cell starts with it. The
        # space bar is no search: nearly every line has a space)
        if text.isprintable() and text.strip():
            self.typed.emit(text)


TEXT_LEFT = SPACE_S + 3  # of a cell's text, under its column's title
LEAST_MESSAGE = 200  # pixels: narrower, a wrapped message would be a tower of words


def cell_width(texts, font):
    """The width of a cell with room for the longest of ``texts``."""
    return max(map(QFontMetrics(font).horizontalAdvance, texts), default=0) + 2 * TEXT_LEFT + 4


def laid_out(text, font, width, most=1):
    """``text`` as it is painted: a QTextLayout of one line or, for ``most`` > 1,
    of as many lines of ``width`` pixels as it takes. What is beyond that is left
    out: a line of a log can be endless."""
    text = text.expandtabs()
    seen = most * (int(width / max(1, QFontMetricsF(font).horizontalAdvance(" "))) + 1)
    layout = QTextLayout(text[: max(seen, 200)], font)
    option = QTextOption()
    option.setWrapMode(QTextOption.NoWrap if most == 1 else QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    top = 0.0
    for _ in range(most):
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(1e6 if most == 1 else max(width, 1))
        line.setPosition(QPointF(0, top))
        top += line.height()
    layout.endLayout()
    last = layout.lineAt(layout.lineCount() - 1)
    if most > 1 and last.textStart() + last.textLength() < len(text):
        return laid_out(text[: last.textStart() + last.textLength() - 2].rstrip() + "…", font, width, most)
    return layout


def height_of(layout):
    last = layout.lineAt(layout.lineCount() - 1)
    return last.y() + last.height()


def paint_empty_cell(option, index, painter, delegate):
    """A cell's selection, hover and rule as the stylesheet draws them, with
    no text. Returns the cell's option, which has its font."""
    cell = QStyleOptionViewItem(option)
    delegate.initStyleOption(cell, index)
    cell.text = ""
    over = cell.widget is not None and index.row() == cell.widget.over
    cell.state = cell.state | QStyle.State_MouseOver if over else cell.state & ~QStyle.State_MouseOver
    style = cell.widget.style() if cell.widget else QApplication.style()
    style.drawControl(QStyle.CE_ItemViewItem, cell, painter, cell.widget)
    # (the style's own rule leaves a notch between one cell and the next)
    painter.fillRect(cell.rect.adjusted(0, cell.rect.height() - 1, 0, 0), QColor(theme_manager.palette["line"]))
    return cell


class TextDelegate(QStyledItemDelegate):
    """The text of a cell in the colour ``ink``, with what is searched for marked
    in it: ``found(text)`` has where that is, as (start, end) of each. A cell opens
    to copy a part of its text; nothing in it changes."""

    def __init__(self, ink, found):
        super().__init__()
        self._ink, self._found = ink, found

    def createEditor(self, parent, _option, _index):
        editor = QLineEdit(parent)
        editor.setReadOnly(True)
        return editor

    def _layout(self, option, index):
        """The text as it is painted in the QRect of ``option``."""
        room = option.rect.width() - 2 * TEXT_LEFT
        return laid_out(QFontMetrics(option.font).elidedText(index.data(), Qt.ElideRight, room), option.font, room)

    def paint(self, painter, option, index):
        palette = theme_manager.palette
        painter.save()
        cell = paint_empty_cell(option, index, painter, self)
        layout = self._layout(cell, index)
        painter.setClipRect(option.rect)
        # (its first line in the middle of a row of one, over the rule)
        above = (ROW_HEIGHT - 1 - layout.lineAt(0).height()) // 2
        place = QPointF(option.rect.left() + TEXT_LEFT, option.rect.top() + above)
        self._mark(painter, layout, place, QColor(palette["accent_soft_press"]))
        painter.setPen(QColor(palette[self._ink]))
        layout.draw(painter, place)
        painter.restore()

    def _mark(self, painter, layout, place, colour):
        """A ground under each place in the text that is searched for."""
        found = self._found(layout.text())
        if not found:
            return
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(colour)
        for line in map(layout.lineAt, range(layout.lineCount())):
            first, last = line.textStart(), line.textStart() + line.textLength()
            for start, end in found:
                if start < last and end > first:
                    left, right = (line.cursorToX(at)[0] for at in (max(start, first), min(end, last)))
                    painter.drawRoundedRect(
                        QRectF(place.x() + left - 1, place.y() + line.y() - 1, right - left + 2, line.height() + 2), 3, 3
                    )


class MessageDelegate(TextDelegate):
    """The message: as far as it can be seen, or in several lines."""

    def _layout(self, option, index):
        table = option.widget
        if table.wrapped:
            return laid_out(index.data(), option.font, option.rect.width() - 2 * TEXT_LEFT, MOST_LINES)
        return laid_out(index.data(), option.font, table.viewport().width() - option.rect.left())


class LevelDelegate(TextDelegate):
    """The level: the word, on a ground of its tone for what needs attention,
    which goes on beside all the further lines of that entry."""

    # by rank: (the ink of the word, the ground, whether it is strong)
    LOOKS = (
        ("text_3", None, False),
        ("text_2", None, False),
        ("warning", "warning_soft", False),
        ("error", "error_soft", False),
        ("error", "error_soft", True),
    )

    def __init__(self):
        super().__init__("text", lambda _text: ())

    def paint(self, painter, option, index):
        palette, rect = theme_manager.palette, option.rect
        ink, ground, strong = self.LOOKS[index.data(RANK_ROLE)]
        painter.save()
        cell = paint_empty_cell(option, index, painter, self)
        if ground and option.state & QStyle.State_Selected:  # (whose own ground stays: the tone is at the edge)
            painter.fillRect(QRect(rect.left(), rect.top(), 4, rect.height()), QColor(palette[ink]))
        elif ground:
            painter.fillRect(rect.adjusted(0, 0, 0, -1), QColor(palette[ground]))
        font = QFont(cell.font)
        font.setWeight(QFont.DemiBold if strong else QFont.Normal)
        painter.setFont(font)
        painter.setPen(QColor(palette[ink]))
        room = QRect(rect.left() + TEXT_LEFT, rect.top(), rect.width() - TEXT_LEFT, ROW_HEIGHT - 1)
        painter.drawText(room, Qt.AlignVCenter, QFontMetrics(font).elidedText(index.data(), Qt.ElideRight, room.width()))
        painter.restore()


class LogRows(QAbstractTableModel):
    """The rows of the table: the filtered logs of a LogTableModel. Nothing
    per cell, so that a log of millions of lines costs the window nothing."""

    KEYS = ("timestamp", "level", "source", "message")
    TITLES = ("Time", "Level", "Source", "Message")

    def __init__(self, log_model):
        super().__init__()
        self.log_model = log_model
        # As logs are written: a traceback's marks stand under its code
        fixed, names = mono_font(FONT_CAPTION), text_font(FONT_CAPTION)
        self.fonts = (fixed, names, names, fixed)

    def rowCount(self, parent=_ROOT):
        return 0 if parent.isValid() else len(self.log_model.filtered_logs)

    def columnCount(self, parent=_ROOT):
        return 0 if parent.isValid() else len(self.KEYS)

    def data(self, index, role=Qt.DisplayRole):
        if role in (Qt.DisplayRole, Qt.EditRole):
            return self.log_model.filtered_logs[index.row()][self.KEYS[index.column()]]
        if role == Qt.ToolTipRole and index.column() == LogTableWidget.SOURCE:
            source = index.data()
            cut = cell_width([source], index.data(Qt.FontRole)) > self.log_model.table.columnWidth(index.column())
            return source if cut else None
        if role == Qt.FontRole:
            return self.fonts[index.column()]
        if role == RANK_ROLE:
            return self.log_model.filtered_logs[index.row()]["rank"]
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            return self.TITLES[section] if orientation == Qt.Horizontal else self.log_model.numbers[section]
        return super().headerData(section, orientation, role)

    def flags(self, index):
        # A cell opens in an editor to copy a part of it; nothing is changed
        return super().flags(index) | Qt.ItemIsEditable


class LogTableModel:
    """The lines of a log, and which of them the table shows."""

    COLUMNS = ["Timestamp", "Level", "Source", "Message"]  # of the CSV files

    def __init__(self, table_widget):
        self.table = table_widget
        self.logs = []
        self.filtered_logs = []
        self.numbers = []  # of the lines shown, in the log (from 1)
        self.errors = []  # the numbers of the errors among them
        self._widths = [0] * len(self.COLUMNS)  # that their texts need
        self.filter_level = "DEBUG"  # Show all by default
        self.tail = 0  # show only the last so many that pass the filters (0: all)
        self.filter_text = ""
        self.use_regex = False  # Regex search mode
        self._regex_pattern = None  # Compiled regex pattern
        self._searched = None  # what is searched for, as a pattern to mark it with
        self._looked_at = 0  # how many of the lines went through the filters
        # The number of the last of those with a time or level, that entry and
        # whether it is shown: further lines may follow
        self._entry = 0, None, False
        # A last line without its end, which gives way to the next lines added:
        # both as they were before it, and how many rows it has
        self._before_unfinished = self._looked_at, self._entry
        self._unfinished_rows = 0
        self._setup_table()

    def _setup_table(self):
        """Configure the table widget."""
        self.rows = LogRows(self)
        table = self.table
        table.setModel(self.rows)
        # A selection of its own, always empty: to paint itself the header asks
        # whether whole columns are selected, row by row of a log of millions
        table.horizontalHeader().setSelectionModel(QItemSelectionModel(self.rows, table))
        table.setShowGrid(False)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setTabKeyNavigation(False)  # (Tab goes on to the next control, not from cell to cell)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        # (not on any key: typing is a search)
        table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        # (kept here: a view does not own its delegates)
        self.delegates = (
            TextDelegate("text_2", self.found_in), LevelDelegate(),
            TextDelegate("text_2", self.found_in), MessageDelegate("text", self.found_in),
        )
        for column, delegate in enumerate(self.delegates):
            table.setItemDelegateForColumn(column, delegate)

    # ---------------------------------------------------------------- lines

    def add_logs(self, log_records, unfinished=0):
        """Add new log records to the model, in one update of the table. The
        last ``unfinished`` of them are of a line without its end: the next
        ones added take their place, as those here do of the ones before."""
        entries = [log_entry(log_record) for log_record in log_records]
        self._looked_at, self._entry = self._before_unfinished
        self.logs[self._looked_at :] = entries
        first = max(0, len(self.numbers) - self._unfinished_rows)
        self._put_in(first, *self._through_filters(entries, unfinished))
        excess = len(self.filtered_logs) - self.tail if self.tail else 0
        if excess > 0:
            self.rows.beginRemoveRows(_ROOT, 0, excess - 1)
            del self.filtered_logs[:excess], self.numbers[:excess]
            del self.errors[: bisect_left(self.errors, self.numbers[0])]
            self.rows.endRemoveRows()

    def set_logs(self, entries, unfinished=0):
        """Replace all logs with ``entries``, the last ``unfinished`` of them
        of a line without its end."""
        self.logs = entries
        self._widths = [0] * len(self.COLUMNS)
        self._show_passing(unfinished)

    def _show_passing(self, unfinished=None):
        """Put all the lines through the filters and into the table."""
        if unfinished is None:  # (the lines are those it had)
            unfinished = len(self.logs) - self._before_unfinished[0]
        self._looked_at, self._entry = 0, (0, None, False)
        numbers, passing = self._through_filters(self.logs, unfinished)
        self.rows.beginResetModel()
        self.filtered_logs, self.numbers, self.errors = [], [], []
        self._show(numbers[-self.tail :], passing[-self.tail :])  # (from 0 on: all)
        self.rows.endResetModel()
        self._widths[LogTableWidget.MESSAGE] = 0  # (the others stay as wide: nothing jumps)
        self._fit_columns(self.filtered_logs)

    def _put_in(self, first, numbers, entries):
        """``entries``, with those ``numbers``, as the rows from ``first`` on,
        in the place of those there (which stay selected)."""
        had, has = len(self.numbers), first + len(numbers)
        if has < had:
            self.rows.beginRemoveRows(_ROOT, has, had - 1)
        elif has > had:
            self.rows.beginInsertRows(_ROOT, had, has - 1)
        del self.filtered_logs[first:], self.numbers[first:]
        del self.errors[bisect_right(self.errors, self.numbers[-1] if self.numbers else 0) :]
        self._show(numbers, entries)
        if has < had:
            self.rows.endRemoveRows()
        elif has > had:
            self.rows.endInsertRows()
        last = min(had, has) - 1
        if last >= first:
            self.rows.dataChanged.emit(self.rows.index(first, 0), self.rows.index(last, len(self.COLUMNS) - 1))
            self.rows.headerDataChanged.emit(Qt.Vertical, first, last)
        self._fit_columns(entries)

    def _show(self, numbers, entries):
        self.filtered_logs.extend(entries)
        self.numbers.extend(numbers)
        self.errors.extend(
            number for number, entry in zip(numbers, entries) if entry["rank"] >= ERROR and entry["level"]
        )

    def _fit_columns(self, entries):
        """Room in the columns for the texts of ``entries`` too."""
        widths = []
        for key, font, widest in zip(LogRows.KEYS, self.rows.fonts, self._widths):
            texts = {entry[key] for entry in entries} if key in ("level", "source") else ()
            if not texts and entries:
                # All characters are as wide, but for some of other alphabets:
                # of the lines with any, those that may be the widest are measured
                texts = [entry[key].expandtabs() for entry in entries]
                others = (text for text in texts if not text.isascii())
                texts = [max(texts, key=len), *nlargest(20, others, key=lambda t: len(t.encode("utf-8", "replace")))]
            strong = QFont(font)
            strong.setWeight(QFont.DemiBold if key == "level" else QFont.Normal)
            widths.append(max(widest, cell_width(texts, strong)))
        if widths != self._widths:
            self._widths = widths
            self.table.fit_columns(widths)

    # -------------------------------------------------------------- filters

    def set_tail(self, lines):
        """Show only the last ``lines`` logs that pass the filters (0: all)."""
        self.tail = lines
        self._show_passing()

    def set_filter_level(self, level):
        """Set the minimum log level filter."""
        self.filter_level = level
        self._show_passing()

    def set_filter_text(self, text, use_regex=False):
        """Set the text filter."""
        self._set_text(text, use_regex)
        self._show_passing()

    def clear_filters(self):
        """Show every line."""
        self.filter_level, self.tail = LEVELS[0], 0
        self._set_text("", False)
        self._show_passing()

    def _set_text(self, text, use_regex):
        self.filter_text = text.lower()
        self.use_regex = use_regex
        self._regex_pattern = None
        if use_regex and text:
            try:
                self._regex_pattern = re.compile(text, re.IGNORECASE)
            except re.error:
                pass
        self._searched = self._regex_pattern or (re.compile(re.escape(text), re.IGNORECASE) if text else None)

    def found_in(self, text):
        """Where in ``text`` is what is searched for: (start, end) of each."""
        if self._searched is None:
            return []
        return [found.span() for found in self._searched.finditer(text) if found.end() > found.start()]

    def _finder(self):
        """Whether an entry has the text searched for, as a function of it
        and of when it was written; None while there is no search."""
        if not self.filter_text:
            return None
        if self._regex_pattern is not None:
            found = self._regex_pattern.search
        else:
            wanted = self.filter_text

            def found(text):
                return wanted in text.lower()

        # (any other number is part of the time of many a line)
        a_time = ":" in self.filter_text or re.search(r"\d{4}-\d", self.filter_text)
        return lambda entry, when: (
            found(entry["message"]) or found(entry["source"]) or found(entry["level"]) or a_time and found(when)
        )

    def _through_filters(self, entries, unfinished):
        """``_passing`` for ``entries``, the last ``unfinished`` of which are
        of a line without its end."""
        whole = len(entries) - unfinished
        numbers, passing = self._passing(entries[:whole])
        self._before_unfinished = self._looked_at, self._entry
        more_numbers, more = self._passing(entries[whole:])
        self._unfinished_rows = len(more)
        return numbers + more_numbers, passing + more

    def _passing(self, entries):
        """The numbers of those of ``entries`` that the filters let through,
        and themselves: two lists, as millions of pairs take several times as
        long. They follow on the lines looked at before. A further line with
        the text searched for brings the line it belongs to, which says when
        it was."""
        least, found = LEVELS.index(self.filter_level), self._finder()
        own_number, own, own_shown = self._entry
        numbers, passing = [], []
        for number, entry in enumerate(entries, self._looked_at + 1):
            further = not (entry["timestamp"] or entry["level"])
            if not further:
                own_number, own, own_shown = number, entry, False
            if entry["rank"] < least or not (found is None or found(entry, own["timestamp"] if own else "")):
                continue
            if not further:
                own_shown = True
            elif own is not None and not own_shown:
                numbers.append(own_number)
                passing.append(own)
                own_shown = True
            numbers.append(number)
            passing.append(entry)
        self._looked_at += len(entries)
        self._entry = own_number, own, own_shown
        return numbers, passing

    def row_of(self, number):
        """The row of the line ``number`` of the log or, if the filters hide
        it, of the first after it (which may be past the last row)."""
        return bisect_left(self.numbers, number)


def write_logs_csv(filename, logs, stop=None):
    """Write ``logs`` to a CSV file, until the event ``stop`` is set."""
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, quoting=csv.QUOTE_ALL, lineterminator="\n")
        writer.writerow(LogTableModel.COLUMNS)

        # Write data
        for number, log in enumerate(logs):
            if stop is not None and number % LOAD_REPORT_LINES == 0 and stop.is_set():
                return
            writer.writerow([log["timestamp"], log["level"], log["source"], log["message"]])


# ----------------------------------------------------------------- the window


class PipelineLoggerGUI(FileViewer):
    """The window. ``log_model`` holds the lines, and which of them are shown;
    ``log_monitor`` brings those that are written after the log was read."""

    def __init__(self):
        super().__init__("Log files", "logs", "a log file", LOGS)
        self._loader = None  # the load under way
        self._load_task = None
        # Whether new lines scroll the table to them: not once one has gone to
        # a line further up
        self._follows = True
        # Where one last scrolled to, for when the filters change: the first
        # line in view, by its number in the log, or None: the end
        self._place = 0
        self._unseen = 0  # how many lines have come below it since
        self._noted = None  # what the table's place says while it has no rows

        self._make_actions()
        self.search_input = self._search_field()
        self.search_input.installEventFilter(self)
        self.head.add_lead(self.search_input)
        self.head.layout().setStretchFactor(self.search_input, 40)
        self.save_button = self.add_file_step("Save as CSV…", self.action_export.trigger, icon="save")
        self._with_file.append(self.search_input)
        self.search_input.hide()
        self.more_button = self.add_step(self._more())

        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_S)
        column.setSpacing(SPACE_S)
        self.shown_card = self._shown_card()
        column.addLayout(self._filter_row())
        column.addWidget(self._lines(), 1)
        self.set_body(body)
        body.setFocusProxy(self.log_table)
        self._make_status()
        self.offer(self._start_page())
        self._update_status()
        set_hand_cursor(self)

        # Set up log monitor with no initial log file
        self.log_queue = Queue()
        self.log_monitor = LogMonitorThread(self.log_queue)
        self.log_monitor.log_received.connect(self.on_log_received)
        self.log_monitor.logs_received.connect(self.on_logs_received)
        self.log_monitor.restarted.connect(self._on_restarted)

        # Start monitoring
        self.log_monitor.start()

    # ------------------------------------------------------------- building
    def _make_actions(self):
        """The commands and their keys. A key does nothing while its command
        is disabled, as its button."""
        self._tips = {}

        def action(text, tip, slot, *keys, icon=""):
            act = QAction(text, self)
            if icon:
                set_icon(act, icon)
            act.setShortcuts([QKeySequence(key) for key in keys])
            self._tips[act] = f"{text.rstrip('…')} ({act.shortcut().toString()}): {tip}"
            act.setToolTip(self._tips[act])
            act.triggered.connect(lambda _checked: slot())
            self.addAction(act)
            return act

        self.action_refresh = action("Read it again", "the whole file, from its start", self._refresh_monitor, "F5")
        self.action_export = action(
            "Save as CSV…", "the lines as a table, for a spreadsheet or a script", self._export_logs, "Ctrl+S", "Ctrl+E"
        )
        self.action_scroll_top = action("First line", "the beginning of the log", self._scroll_to_top, "Home", icon="chevron-top")
        self.action_scroll_bottom = action(
            "Last line", "the end of the log, which stays in view as new lines come", self._scroll_to_bottom, "End",
            icon="chevron-bottom",
        )
        self.action_prev_error = action(
            "Previous error", "before the line selected", self._jump_to_prev_error, "Ctrl+,", icon="chevron-up"
        )
        self.action_next_error = action(
            "Next error", "after the line selected", self._jump_to_next_error, "Ctrl+.", icon="chevron-down"
        )
        # With all its keys, as Ctrl+Insert: for them the table would copy one cell
        self.action_copy = action("Copy lines", "the lines selected", self._copy_selected_logs, *QKeySequence.keyBindings(QKeySequence.Copy))
        self.action_copy.setShortcutContext(Qt.WidgetShortcut)  # (of the table: see _lines)
        for keys, slot in (
            ("Ctrl+F", self._focus_search),
            ("Escape", self._on_escape),
            ("Ctrl+T", lambda: self.tail_check.toggle()),
        ):
            QShortcut(QKeySequence(keys), self, lambda slot=slot: slot() if self.path is not None else None)

    def _search_field(self):
        field = QLineEdit()
        field.setAccessibleName("Search the lines")
        field.setPlaceholderText("Search the lines")
        field.setToolTip(
            "Search (Ctrl+F): only the lines with this text in their source, level or message are shown; "
            "in their time as well, if it has a colon, as 10:20"
        )
        as_search_field(field)
        field.setMinimumWidth(150)  # (room to see what is typed)
        field.setMaximumWidth(260)
        field.textChanged.connect(self._on_search_changed)
        field.returnPressed.connect(self._apply_search)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(self._apply_search)
        return field

    def _more(self):
        button = QToolButton()
        button.setObjectName("IconOnlyNBGButton")
        set_icon(button, "ellipsis")
        button.setAccessibleName("More")
        button.setToolTip("More: read the log again, copy lines, keyboard shortcuts")
        button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(button)
        menu.aboutToShow.connect(lambda: self._fill_more(menu))
        button.setMenu(menu)
        return button

    def _fill_more(self, menu):
        menu.clear()
        if self.path is not None:
            menu.addAction(self.action_refresh)
            menu.addAction(self.action_copy)
            menu.addSeparator()
        elif LOG_FILE.is_file():
            menu.addAction("SolarViewer's own log", self._open_own_log)
            menu.addSeparator()
        menu.addAction("Keyboard shortcuts\tF1", self.show_keys)

    def _filter_row(self):
        """Which lines are shown and, at the right, the errors among them."""
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.level_track = segmented([name for name, _what in TRACK])
        self.level_track.setAccessibleName("Level")
        for (name, what), button in zip(TRACK, self.level_track.findChildren(QPushButton)):
            button.setToolTip(f"{name}: {what}")
        self.level_track.choose(INFO)
        self.level_track.chosen.connect(lambda _rank: self._on_filter_changed())
        row.addWidget(self.level_track)
        self.shown_button = quiet_button("More", lambda: self.shown_card.open_at(self.shown_button, "below"))
        set_icon(self.shown_button, "settings-2")
        self.shown_button.setToolTip("More: follow the log, wrap long lines, only the last lines, regular expressions")
        row.addWidget(self.shown_button)
        self.clear_button = quiet_button("Show all", self._clear_filters)
        self.clear_button.setToolTip("Show all (Esc): every line of the log. One that is selected stays in view")
        row.addWidget(self.clear_button)
        row.addStretch()

        self.errors_label = QLabel()
        self.errors_label.setContentsMargins(SPACE_XS, 0, SPACE_XS, 0)
        self.errors_label.setToolTip("Lines of the level ERROR or worse, among those shown")
        steps = [self._step(act) for act in (
            self.action_scroll_top, self.action_prev_error, self.action_next_error, self.action_scroll_bottom
        )]
        self._error_steps = steps[1:3]
        self._steps = QWidget()
        go = QHBoxLayout(self._steps)
        go.setContentsMargins(0, 0, 0, 0)
        go.setSpacing(0)
        for widget in (*steps[:2], self.errors_label, *steps[2:]):
            go.addWidget(widget)
        row.addWidget(self._steps)
        return row

    @staticmethod
    def _step(action):
        button = QToolButton()
        button.setObjectName("IconOnlyNBGButton")
        button.setDefaultAction(action)
        button.setAccessibleName(action.text())
        return button

    def _shown_card(self):
        """What few change of how the lines are shown."""
        card = Card("How the lines are shown", self, reset=self._as_at_first)

        def switch(text, tip, on=False, beside=None):
            box = Switch(text)
            box.setChecked(on)
            whole = QWidget()
            column = QVBoxLayout(whole)
            column.setContentsMargins(0, 0, 0, SPACE_XS)
            column.setSpacing(0)
            row = QHBoxLayout()
            row.addWidget(box)
            row.addStretch()
            if beside is not None:
                row.addWidget(beside)
            column.addLayout(row)
            note = QLabel(tip)
            note.setObjectName("Hint")
            note.setWordWrap(True)
            note.setContentsMargins(box.TRACK.width() + SPACE_S, 0, 0, 0)  # (under the words)
            column.addWidget(note)
            card.add_wide(whole)
            box.setAccessibleDescription(tip)
            return box

        self.auto_refresh_check = switch("Follow", "Shows new lines as they are written", on=True)
        self.auto_refresh_check.toggled.connect(self._toggle_auto_refresh)
        self.auto_scroll_check = switch(
            "Go to new lines", "The end of the log stays in view, until you go to a line further up", on=True
        )
        self.auto_scroll_check.toggled.connect(self._toggle_auto_scroll)
        self.wrap_check = switch(
            "Wrap long lines", "They go on in the next line, instead of beyond the edge of the window", on=saved(WRAP, False)
        )
        self.wrap_check.toggled.connect(self._toggle_wrap)
        self.tail_lines_spin = QSpinBox()
        self.tail_lines_spin.setRange(10, 10000)
        self.tail_lines_spin.setValue(LAST_LINES)
        self.tail_lines_spin.setSuffix(" lines")
        self.tail_lines_spin.setToolTip("How many lines, while only the last are shown")
        self.tail_lines_spin.setAccessibleName("How many of the last lines")
        self.tail_lines_spin.setKeyboardTracking(False)  # (a number typed counts once it is whole)
        self.tail_lines_spin.setEnabled(False)
        self.tail_lines_spin.valueChanged.connect(lambda _lines: self._apply_tail_filter())
        self.tail_check = switch(
            "Only the last", "Of those with the level and the text searched for (Ctrl+T)", beside=self.tail_lines_spin
        )
        self.tail_check.toggled.connect(self._on_tail_mode_changed)
        self.regex_check = switch(
            "Regular expressions", "The search takes its text as one: SB0(12|13) finds SB012 and SB013"
        )
        self.regex_check.toggled.connect(lambda _on: self._apply_search())
        return card

    def _lines(self):
        """The table and, in its place while it has no rows, why not."""
        self.log_table = LogTableWidget()
        self.log_model = LogTableModel(self.log_table)
        self.log_model.filter_level = LEVELS[INFO]
        self.log_table.addAction(self.action_copy)
        self.log_table.typed.connect(self._search_for)
        self.log_table.set_wrapped(self.wrap_check.isChecked())
        self.log_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.log_table.customContextMenuRequested.connect(self._show_context_menu)
        self.note_page = EmptyPage()
        self.log_stack = QStackedWidget()
        self.log_stack.addWidget(self.note_page)
        self.log_stack.addWidget(self.log_table)

        rows = self.log_model.rows
        for signal in (rows.modelReset, rows.rowsInserted, rows.rowsRemoved):
            signal.connect(self._update_status)
        rows.modelReset.connect(self._on_selected)  # (it drops the selection without a word)
        self.log_table.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        self.log_table.selectionModel().selectionChanged.connect(self._on_selected)
        self.log_table.pressed.connect(self._on_selected)  # (on the line that is selected already)
        self._on_selected()
        return self.log_stack

    def _make_status(self):
        """At the right end of the status line: the lines that came, and how many are shown."""
        self.new_lines_button = link_button("", self._scroll_to_bottom)
        self.new_lines_button.setToolTip("Go to them (End)")
        self.new_lines_button.hide()
        self.log_count_label = QLabel()
        self.log_count_label.setObjectName("Caption")
        self.status_line.add(self.new_lines_button, self.log_count_label)

    def _start_page(self):
        own = LOG_FILE.is_file()
        return Small(
            "scroll-text", "No log open", ABOUT, more=WHICH, drop="or drop one here",
            start=Start("", "Open…", "A log file", self.choose, "Ctrl+O"),
            links=(Start("", "SolarViewer's own log", OWN_LOG, self._open_own_log),) if own else (),
        )

    # -------------------------------------------------- what the window says
    def _enable(self, action, on, why):
        """Enable ``action``, or disable it and say ``why``."""
        action.setEnabled(on)
        action.setToolTip(self._tips[action] if on else why)

    def _update_status(self, *_):
        """The rows or what to say in their place, the counts, and which
        commands have something to act on."""
        model = self.log_model
        total, shown, count = len(model.logs), len(model.filtered_logs), len(model.errors)
        self.log_stack.setCurrentIndex(1 if shown else 0)
        if not shown and self.path is not None:
            self._note()
        if self.path is not None:
            some = f"Last {shown:,}" if model.tail and shown == model.tail else f"{shown:,}"
            self.log_count_label.setText(counted(total) if shown == total else f"{some} of {counted(total)}")
        self.clear_button.setVisible(shown < total)
        self.errors_label.setText(f"{count:,} error{'s' if count > 1 else ''}" if count else "No errors")
        self.errors_label.setObjectName("" if count else "Hint")  # (a role's colour would win over the tone)
        set_tone(self.errors_label, "error" if count else None)
        self._steps.setVisible(shown > 0)
        for step in self._error_steps:
            step.setVisible(count > 0)
        nothing = "No line is shown" if total else "Open a log first"
        self._enable(self.action_refresh, self.path is not None, "Open a log first")
        for act in (self.action_export, self.action_scroll_top, self.action_scroll_bottom):
            self._enable(act, shown > 0, nothing)
        self.save_button.setEnabled(shown > 0)
        self.save_button.setToolTip(self.action_export.toolTip())
        for act in (self.action_prev_error, self.action_next_error):
            self._enable(act, count > 0, "No line shown is an error" if shown else nothing)
        self.status_line.pointed.show_line(
            "" if self.path is None else FOLLOWS if self.auto_refresh_check.isChecked() else DOES_NOT_FOLLOW
        )
        self._say_new()

    def _say_new(self):
        self.new_lines_button.setVisible(self._unseen > 0)
        self.new_lines_button.setText(f"{self._unseen:,} new line{'s' if self._unseen > 1 else ''}")

    def _note(self):
        """Say in the place of the rows why there are none."""
        name, total = os.path.basename(self.path), len(self.log_model.logs)
        follows = self.auto_refresh_check.isChecked()
        if (name, total > 0, follows) == self._noted:  # (more of them that are hidden come one by one)
            return
        self._noted = name, total > 0, follows
        if total:
            self.note_page.offer(Small(
                "search", "No line to show", "The log has lines, but none with this level and this text.",
                start=Start("", "Show all", "Every line of the log", self._clear_filters, "Esc"),
            ))
        else:
            line = "Its lines are shown here as they are written." if follows else DOES_NOT_FOLLOW + "."
            self.note_page.offer(Small("scroll-text", f"{name} is empty", line))

    # ------------------------------------------------------- moving about
    def _on_scrolled(self, value):
        self._follows = value == self.log_table.verticalScrollBar().maximum()
        row, numbers = self.log_table.rowAt(0), self.log_model.numbers
        self._place = numbers[row] if not self._follows and 0 <= row < len(numbers) else None
        if self._follows and self._unseen:
            self._unseen = 0
            self._say_new()

    def _on_selected(self, *_):
        selection = self.log_table.selectionModel()
        self._enable(self.action_copy, selection.hasSelection(), "Select a line first")
        if selection.hasSelection():
            self._follows = selection.isRowSelected(self.log_table.rowCount() - 1, _ROOT)

    def _scroll_to_top(self):
        """Scroll to the first row."""
        if self.log_table.rowCount() > 0:
            self.log_table.scrollToTop()
            self.log_table.selectRow(0)

    def _scroll_to_bottom(self):
        """Scroll to the last row."""
        if self.log_table.rowCount() > 0:
            self._go_to_end()
            self.log_table.selectRow(self.log_table.rowCount() - 1)

    def _jump_to_next_error(self):
        """Go to the next ERROR or CRITICAL log entry, or round to the first."""
        self._go_to_error(lambda errors, number: bisect_right(errors, number) % len(errors))

    def _jump_to_prev_error(self):
        """Go to the previous ERROR or CRITICAL log entry, or round to the last."""
        self._go_to_error(lambda errors, number: (bisect_left(errors, number) - 1) % len(errors))

    def _go_to_error(self, which):
        model, row = self.log_model, self.log_table.currentRow()
        place = which(model.errors, model.numbers[row] if row >= 0 else 0)
        self._select(model.row_of(model.errors[place]))
        self.say(f"Error {place + 1:,} of {len(model.errors):,}")

    def _select(self, row):
        """Select a row, in the middle of the view: what led to an error is
        above it, its traceback below."""
        self.log_table.selectRow(row)
        self._show_row(row, QAbstractItemView.PositionAtCenter)

    def _show_row(self, row, where):
        row = min(row, self.log_table.rowCount() - 1)
        self.log_table.scrollTo(self.log_model.rows.index(row, 0), where)

    def _change(self, change, *args, **kwargs):
        """Fill the table anew with ``change``, a method of the model, and
        come back to where it stood: to the end if it was there, else to the
        line selected, else to where one last scrolled (or to the lines after
        them, if they are gone)."""
        table, model = self.log_table, self.log_model
        follows, place = self._follows, self._place
        row = table.currentRow() if table.selectionModel().hasSelection() else -1
        selected = model.numbers[row] if row >= 0 else None
        change(*args, **kwargs)
        row = len(model.numbers) if selected is None else model.row_of(selected)
        beside = row < len(model.numbers)  # the line selected, or one after it
        if beside and model.numbers[row] == selected:
            table.selectRow(row)
        if place is None and (follows or not beside):
            table.scrollToBottom()
        elif beside:
            self._show_row(row, QAbstractItemView.PositionAtCenter)
        else:
            self._show_row(model.row_of(place), QAbstractItemView.PositionAtTop)
        self._follows, self._place = follows, place

    # ------------------------------------------------------------ filtering
    def _refilter(self, change, *args, **kwargs):
        """Change the filters with ``change``, a method of the model."""
        self.say("")  # (what was said last, "Error 1 of 2", was of other lines)
        with self._filtering():
            self._change(change, *args, **kwargs)

    def _filtering(self, total=None):
        """The wait cursor and pill for filtering ``total`` lines (by default
        the log shown), if that is enough for it to be a wait."""
        if total is None:
            total = len(self.log_model.logs)
        if total < FILTER_BUSY_LINES:
            return nullcontext()
        self.level_track.follow(at_once=True)
        return busy(f"Looking through {total:,} lines…", self)

    def _on_filter_changed(self):
        """Another level is chosen."""
        self._refilter(self.log_model.set_filter_level, LEVELS[self.level_track.index()])

    def _on_tail_mode_changed(self, on):
        """Only the last lines are to be shown, or all again."""
        self.tail_lines_spin.setEnabled(on)
        self._apply_tail_filter()
        if on:
            self._go_to_end()  # (the newest lines are what is asked for)

    def _apply_tail_filter(self):
        """Show only the last N lines (Tail), or all of them."""
        self._refilter(
            self.log_model.set_tail, self.tail_lines_spin.value() if self.tail_check.isChecked() else 0
        )

    def _on_search_changed(self, _text):
        """Handler for when the search text changes: it waits for a pause in
        the typing, every key would filter the whole log."""
        self._search_timer.start(SEARCH_PAUSE_MS)

    def _apply_search(self):
        self._search_timer.stop()
        self._say_search()
        # Always get text from search input
        text = self.search_input.text()
        use_regex = self.regex_check.isChecked()
        self._refilter(self.log_model.set_filter_text, text, use_regex=use_regex)
        if use_regex and text and self.log_model._regex_pattern is None:
            self.say("Not a valid regular expression: searching for the plain text")

    def _say_search(self):
        self.search_input.setPlaceholderText("Regular expression" if self.regex_check.isChecked() else "Search the lines")

    def _focus_search(self):
        """Focus the search input box."""
        self.search_input.setFocus()
        self.search_input.selectAll()

    def _search_for(self, text):
        """Text typed in the table starts a search."""
        self.search_input.setFocus()
        self.search_input.setText(text)

    def eventFilter(self, watched, event):
        """Down, in the search field, goes to the lines."""
        if watched is self.search_input and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Down:
            if self.log_table.rowCount():
                self._apply_search()
                self.log_table.setFocus()
                return True
        return super().eventFilter(watched, event)

    def _on_escape(self):
        self._clear_filters()
        if self.search_input.hasFocus():
            self.give_keys_back()

    def _clear_filters(self):
        """Clear all filters."""
        controls = self.regex_check, self.tail_check
        for control in controls:
            control.blockSignals(True)  # (the log goes through the filters once, not at each)
        self.regex_check.setChecked(False)
        self.tail_check.setChecked(False)
        self.search_input.clear()  # (it has its cross taken away by its own signal)
        for control in controls:
            control.blockSignals(False)
        self._press_level(0)
        self.tail_lines_spin.setEnabled(False)
        self._search_timer.stop()
        self._say_search()
        self._refilter(self.log_model.clear_filters)

    def _press_level(self, rank):
        """The word of this level is the one that is chosen, without a filter for it."""
        self.level_track.findChildren(QPushButton)[rank].setChecked(True)

    def _as_at_first(self):
        """What the card holds as it is when the window is new."""
        self.auto_refresh_check.setChecked(True)
        self.auto_scroll_check.setChecked(True)
        for box in (self.wrap_check, self.tail_check, self.regex_check):
            box.setChecked(False)
        self.tail_lines_spin.setValue(LAST_LINES)

    def _toggle_wrap(self, on):
        QSettings("SolarViewer", "SolarViewer").setValue(WRAP, on)
        follows, place, table = self._follows, self._place, self.log_table
        top = table.rowAt(0)
        table.set_wrapped(on)
        if follows and place is None:
            table.scrollToBottom()
        elif top >= 0:
            self._show_row(top, QAbstractItemView.PositionAtTop)
        self._follows, self._place = follows, place

    # ------------------------------------------------------------ new lines
    def on_log_received(self, log_record):
        """Handler for when a new log record is received."""
        self._add([log_record])

    def on_logs_received(self, generation, log_records, unfinished=0):
        """Handler for new lines of the log file."""
        if generation == self.log_monitor.generation:  # (or sent just before another file was opened)
            self._add(log_records, unfinished)

    def _add(self, log_records, unfinished=0):
        follows, last = self._follows, self.log_model.numbers[-1] if self.log_model.numbers else 0
        self.log_model.add_logs(log_records, unfinished)
        if follows and self.auto_scroll_check.isChecked():
            self.log_table.scrollToBottom()
            self._unseen = 0
        else:
            self._unseen += len(self.log_model.numbers) - bisect_right(self.log_model.numbers, last)
        self._follows = follows
        self._update_status()

    def _on_restarted(self, generation):
        if generation == self.log_monitor.generation:
            name = os.path.basename(self.path)
            self.say(f"{name} was started afresh: its lines follow those it had")

    def _toggle_auto_scroll(self, on):
        """Go to the end at once, not only with the next line."""
        if on:
            self._go_to_end()

    def _go_to_end(self):
        self.log_table.scrollToBottom()
        self._follows, self._place, self._unseen = True, None, 0
        self._say_new()

    def _toggle_auto_refresh(self, on):
        """Follow the log file, or leave it; new lines wait until it is on."""
        self.log_monitor.following = on
        self.auto_scroll_check.setEnabled(on)
        self._update_status()

    # ------------------------------------------------------------- the file
    def choose(self):
        folder = os.path.dirname(self.path) if self.path else saved(LAST_FOLDER, "")
        filename, _ = QFileDialog.getOpenFileName(
            self, "Open a log", folder, "Log files (*.log *.log.*);;All files (*)"
        )
        if filename:
            self.openFile(filename)

    def _open_own_log(self):
        self.openFile(str(LOG_FILE))

    def openFile(self, filename):
        """Show a log file and follow it as it grows."""
        path = os.path.abspath(os.path.expanduser(filename))
        name = os.path.basename(path)

        def fail(error):
            gone = isinstance(error, FileNotFoundError)
            self.could_not_open(path, f"There is no {path}" if gone else f"Could not open {name}. {why_not(error)}", gone)

        self._load(path, f"Opened {name}", fail)

    def _refresh_monitor(self):
        """Refresh the log monitor by reloading the current log file."""
        path, name = self.path, os.path.basename(self.path)

        def fail(error):
            if isinstance(error, FileNotFoundError):
                said = f"{name} is no longer there. The lines shown are those it had."
            else:
                said = f"Could not read {name} again. {why_not(error)}"
            self.banner.say(said, "warning", ("Try again", lambda: self._load(path, done, fail, again=True)))

        done = f"Read {name} again"
        self._load(path, done, fail, again=True)

    def _load(self, path, done_text, fail, again=False):
        """Read ``path`` in the background; meanwhile the window works as
        before. A load under way gives way to this one. ``again``: it is the
        file shown."""
        self._end_load()
        self._load_task = begin_activity(
            f"Reading {os.path.basename(path)}…", self, blocking=False, stop=self._stop_load
        )
        loader = LogFileLoader(path, self._load_task)
        loader.loaded.connect(
            lambda entries, position: loader is self._loader
            and self._loaded(loader, entries, position, done_text, again)
        )
        loader.failed.connect(lambda e: loader is self._loader and self._load_failed(e, fail))
        self._loader = loader
        loader.start()

    def _loaded(self, loader, entries, position, done_text, again):
        self._end_load()
        self._unseen = 0
        with self._filtering(len(entries)):
            if again:
                self._change(self.log_model.set_logs, entries, loader.unfinished)
            else:
                self.path = loader.path
                self.log_model.set_logs(entries, loader.unfinished)
                self.log_table.scrollToTop()  # (from where the log before stood)
                self.log_table.horizontalScrollBar().setValue(0)
                self._follows, self._place = True, 0
                if self.log_model.tail:
                    self._go_to_end()
        self.log_monitor.follow(loader.path, position, loader.tail, loader.lines, loader.begun)
        QSettings("SolarViewer", "SolarViewer").setValue(LAST_FOLDER, os.path.dirname(loader.path))
        self.show_opened(loader.path)
        self._update_status()
        self.say(done_text)

    def _load_failed(self, error, fail):
        self._end_load()
        fail(error)

    def _end_load(self):
        """Forget the load under way; if it still runs it stops by itself, or
        with the read that holds it up."""
        loader, self._loader = self._loader, None
        if loader is not None:
            loader.stop = True
        task, self._load_task = self._load_task, None
        if task is not None:
            task.finish()

    def _stop_load(self):
        name = os.path.basename(self._loader.path)
        self._end_load()
        self.open_field.restore()
        self.nothing_opened()
        self.say(f"Stopped reading {name}")

    # -------------------------------------------------------- copy and save
    def _show_context_menu(self, pos):
        """What can be done with the line that was clicked."""
        menu = QMenu(self)
        if len(self.log_model.filtered_logs) < len(self.log_model.logs):
            menu.addAction("Show the lines around it\tEsc", self._clear_filters)
        menu.addAction(self.action_copy)
        menu.addSeparator()
        menu.addAction(self.action_export)
        menu.exec_(self.log_table.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def _copy_selected_logs(self):
        """Copy selected log entries to clipboard."""
        ranges = self.log_table.selectionModel().selection()
        text = []
        for row in sorted({row for part in ranges for row in range(part.top(), part.bottom() + 1)}):
            log = self.log_model.filtered_logs[row]
            text.append(" - ".join(filter(None, (log[key] for key in LogRows.KEYS))))
        QApplication.clipboard().setText("\n".join(text))
        self.say(f"Copied {counted(len(text))}")

    def _export_logs(self):
        """Save the lines as a CSV file."""
        logs = self._logs_to_export()
        if logs is None:
            return
        suggested = f"{os.path.splitext(self.path)[0]}.csv"
        filename, _ = ask_save_path(self, "Save as CSV", suggested, "CSV files (*.csv)", ".csv")
        if not filename:
            return
        name, stop = os.path.basename(filename), threading.Event()
        try:
            run_in_thread(
                self, f"Saving {name}…",
                write_replacing, filename, lambda partial: write_logs_csv(partial, logs, stop), stop.is_set,
            )
        except Cancelled:
            stop.set()
            self.say(f"Stopped saving {name}")
        except Exception as e:
            logger.warning("Could not write %s: %r", filename, e)
            why = "There is no such folder." if isinstance(e, FileNotFoundError) else why_not(e, "write there")
            self.banner.say(f"Could not save {name}. {why}", "error", ("Save elsewhere…", self._export_logs))
        else:
            toast(self, f"{counted(len(logs))} saved", path=filename)

    def _logs_to_export(self):
        """The whole log or, as the user chooses while the filters hide some
        of it, the lines shown; None if cancelled."""
        if self._search_timer.isActive():  # (what was just typed counts)
            self._apply_search()
        logs, shown = self.log_model.logs, self.log_model.filtered_logs
        if len(shown) == len(logs):
            return list(logs)
        box = message_box(
            self, QMessageBox.Question, "Save which lines?",
            f"{len(shown):,} of the {counted(len(logs))} of the log are shown.", buttons=QMessageBox.NoButton,
        )
        some = box.addButton("Save those shown", QMessageBox.AcceptRole)
        whole = box.addButton("Save the whole log", QMessageBox.AcceptRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.setDefaultButton(some)
        box.exec_()
        return {some: list(shown), whole: list(logs)}.get(box.clickedButton())

    def closeEvent(self, event):
        """Handle window close event."""
        self._end_load()
        self._search_timer.stop()

        # Stop the log monitor thread
        with busy("Closing…", self):
            self.log_monitor.stop()

        # Accept the close event
        event.accept()


def main():
    """The command viewlogs."""
    import argparse

    from ..ui.app import create_app
    from ..ui.qt_exit import close_on_interrupt
    from ..utils.command_line import command

    parser = command("Log files: read and search the logs of pipelines, and follow them as they grow")
    parser.add_argument("logfile", nargs="?", help="A log file to open")
    parser.add_argument("-t", dest="theme", choices=("dark", "light"), help=argparse.SUPPRESS)  # (as in 1.3)
    args = parser.parse_args()

    app = create_app(args.theme)
    window = PipelineLoggerGUI()
    if args.logfile:
        window.open_first(args.logfile)
    window.show()
    close_on_interrupt(window)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
