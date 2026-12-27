"""
The log viewer: the lines of a log file in a table, filtered and searched,
and followed while the file grows.

It can be used while the pipeline is running to monitor progress, or after a
run to analyze its log. ``log_lines`` reads the lines: a LogFileLoader those
the file has, off the window's thread, and the LogMonitorThread those that
come after.

Author: Soham Dey
Date: April 2025
"""

import csv
import glob
import html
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
    QItemSelectionModel,
    QModelIndex,
    QRect,
    QSettings,
    QSize,
    Qt,
    QThread,
    QTimer,
    pyqtSignal,
)
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QIcon, QKeySequence, QTextDocument
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QAction,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QShortcut,
    QSpinBox,
    QStackedWidget,
    QStatusBar,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..ui.activity import begin_activity
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import busy
from ..ui.controls import Switch
from ..ui.errors import show_error
from ..ui.geometry import fit_to_screen
from ..ui.icons import themed_icon
from ..ui.saving import ask_save_path
from ..ui.styles import (
    FONT_CAPTION,
    MONO_FAMILY,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    set_hand_cursor,
    set_tone,
    theme_manager,
    themed,
)
from ..ui.widgets import ElidedLabel, PathEdit, button_bar, dialog_layout, empty_page, kicker, vrule
from .log_lines import ERROR, LEVELS, LogLines, log_entry
from .spectra_common import write_replacing
from .spectra_icons import icon as line_icon

logger = logging.getLogger(__name__)

_ROOT = QModelIndex()  # the one parent of a flat table model
RANK_ROLE = Qt.UserRole  # of a row: its place in LEVELS

SEARCH_PAUSE_MS = 250  # the search runs once typing pauses this long
FILTER_BUSY_LINES = 500000  # filtering a log this long is a noticeable wait
LOAD_REPORT_LINES = 20000  # a load reports and looks for Cancel this often
TAIL_BYTES = 256  # of what was read, kept to know the file by
ROW_HEIGHT = 24
LAST_FOLDER = "log_viewer/last_folder"  # (setting) where opening a log starts

_ALIVE = set()  # running threads, which can outlive the window on a dead disk

# (section, rows of (name, what it does), the role of the name), in two columns
HELP = (
    (
        ("Filters", (
            ("Minimum level", "Hides the lines below it. A traceback goes with its error"),
            ("Search", "Keeps the lines with a text in their source, level or message;\n"
                       "in their time too, if the text has a colon (10:20)"),
            ("Regex", "The text is a regular expression: SB0(12|13) finds both"),
            ("Last", "The newest of the lines that pass the other filters"),
        ), "Strong"),
        ("While the log grows", (
            ("Auto-scroll", "Goes to new lines as they come, until you scroll up"),
            ("Auto-refresh", "Shows new lines as they are written"),
        ), "Strong"),
    ),
    (
        ("Lines", (
            ("Ctrl+F", "Search (or just type)"),
            ("Esc", "Clear the filters"),
            ("Ctrl+T", "Only the last lines, or all"),
            ("Ctrl+.", "Next error"),
            ("Ctrl+,", "Previous error"),
            ("Home", "First line"),
            ("End", "Last line"),
            ("Ctrl+C", "Copy the lines selected"),
        ), "Key"),
        ("File", (
            ("Ctrl+O", "Open a log file"),
            ("F5", "Read it again"),
            ("Ctrl+E", "Export as CSV"),
            ("F1", "This help"),
            ("Ctrl+Q", "Close the window"),
        ), "Key"),
    ),
)
HELP_NOTE = (
    "It reads logs whose lines start with a time and a level, such as those of the SIMPL "
    "pipeline, CASA and SolarViewer. A line without them is shown under the line it follows, "
    "and hidden or shown with it. To see the lines around one that was searched for, select it "
    "and clear the filters. A log file can also be dropped on the window."
)


def counted(number):
    return "1 line" if number == 1 else f"{number:,} lines"


def why_not(error):
    """Why a log file could not be read, in a sentence."""
    if isinstance(error, FileNotFoundError):
        return "There is no such file."
    if isinstance(error, IsADirectoryError):
        return "It is a folder, not a log file."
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
    the window shows stays as it is until the new file is there, and Cancel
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
            megabytes = max(1, os.path.getsize(self.path) // 1000000)
            self.task.update(done=0, total=megabytes)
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
        self.following = True  # False: the file is left alone (Auto-refresh off)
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


class LogTableWidget(QTableView):
    """The table of the lines. Each column has room for its longest text, and
    the message column the spare width as well; when they do not fit, the
    table scrolls sideways, but not because of the line selected. A long
    source, as one of CASA's that names a file, is cut before that: the
    messages have at least half of the table."""

    SOURCE, MESSAGE = 2, 3
    typed = pyqtSignal(str)  # text typed in the table: a search

    def __init__(self):
        super().__init__()
        self._needed = [0] * (self.MESSAGE + 1)  # the width of each column's texts
        self._fitted = {}  # column: the width it was given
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
        self.setColumnWidth(self.MESSAGE, max(self._needed[self.MESSAGE], self.viewport().width() - others))

    def _on_resized(self, column, _old, _new):
        if column != self.MESSAGE:
            self._fit_message_column()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def rowCount(self):
        return self.model().rowCount()

    def currentRow(self):
        return self.currentIndex().row()

    def scrollTo(self, index, hint=QAbstractItemView.EnsureVisible):
        # (the scroll bar may still end where the rows before did)
        self.executeDelayedItemsLayout()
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


def cell_width(texts, font):
    """The width of a cell with room for the longest of ``texts``."""
    return max(map(QFontMetrics(font).horizontalAdvance, texts), default=0) + 2 * TEXT_LEFT + 4


def paint_empty_cell(option, index, painter, delegate):
    """A cell's selection, hover and rule as the stylesheet draws them, with
    no text. Returns the cell's option, which has its font."""
    cell = QStyleOptionViewItem(option)
    delegate.initStyleOption(cell, index)
    cell.text = ""
    style = cell.widget.style() if cell.widget else QApplication.style()
    style.drawControl(QStyle.CE_ItemViewItem, cell, painter, cell.widget)
    return cell


class CellDelegate(QStyledItemDelegate):
    """A cell that opens to copy a part of its text; nothing in it changes."""

    def createEditor(self, parent, _option, _index):
        editor = QLineEdit(parent)
        editor.setReadOnly(True)
        return editor


class LogLevelDelegate(CellDelegate):
    """The level cell: the word, on a tone's ground for what needs attention.
    The further lines of an entry have the ground alone."""

    # by rank: (text, ground, bold)
    LOOKS = (
        ("text_3", None, False),
        ("text", None, False),
        ("text", "warning_soft", False),
        ("text", "error_soft", False),
        ("text", "error_soft", True),
    )

    def paint(self, painter, option, index):
        """Custom painting for log level cells."""
        palette = theme_manager.palette
        text, ground, bold = self.LOOKS[index.data(RANK_ROLE)]
        selected = option.state & QStyle.State_Selected
        painter.save()
        if ground and not selected:
            painter.fillRect(option.rect, QColor(palette[ground]))
        cell = paint_empty_cell(option, index, painter, self)
        if ground and selected:
            # A small indicator of the level's ground on the left
            painter.fillRect(QRect(option.rect.left(), option.rect.top(), 4, option.rect.height()), QColor(palette[ground]))

        font = QFont(cell.font)
        font.setWeight(QFont.DemiBold if bold else QFont.Normal)
        painter.setFont(font)
        painter.setPen(QColor(palette["text" if selected else text]))
        room = option.rect.adjusted(TEXT_LEFT, 0, 0, -1)  # (above the rule)
        level = painter.fontMetrics().elidedText(index.data(), Qt.ElideRight, room.width())
        painter.drawText(room, Qt.AlignVCenter, level)
        painter.restore()


class MessageDelegate(CellDelegate):
    """Custom delegate for picking out the values of a message, in one quiet
    colour, using HTML and QTextDocument."""

    def __init__(self, parent=None):
        super().__init__(parent)

        # Syntax highlighting patterns (priority-ordered - first match wins)
        # More specific patterns come first to avoid false positives
        self.patterns = [
            # 1. Quoted strings FIRST - prevent highlighting inside quotes
            (re.compile(r'("[^"]*"|\'[^\']*\')'), "string"),
            # 2. Log levels / status keywords (very specific)
            (
                re.compile(
                    r"\b(SUCCESS|FAILED|FAILURE|ERROR|WARNING|CRITICAL|INFO|DEBUG|COMPLETE|COMPLETED|DONE|OK|PASS|PASSED)\b",
                    re.IGNORECASE,
                ),
                "keyword",
            ),
            # 3. Timestamps - multiple formats
            # ISO format: 2025-06-13T10:53:47.579Z
            (
                re.compile(
                    r"\b(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)\b"
                ),
                "timestamp",
            ),
            # CASACORE format: 25-Aug-2014/12:42:00.268
            (
                re.compile(
                    r"\b(\d{1,2}-[A-Za-z]{3}-\d{4}/\d{2}:\d{2}:\d{2}(?:\.\d+)?)\b"
                ),
                "timestamp",
            ),
            # Time only: 10:53:47.579
            (re.compile(r"\b(\d{2}:\d{2}:\d{2}(?:\.\d+)?)\b"), "timestamp"),
            # Date only: 2025-06-13 or 25-Aug-2014
            (
                re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}-[A-Za-z]{3}-\d{4})\b"),
                "timestamp",
            ),
            # 4. File paths (require depth or known extensions)
            (
                re.compile(
                    r"(/[\w.-]+(?:/[\w.-]+)+|/[\w.-]+\.(?:ms|MS|fits|FITS|log|txt|py|sh|conf|json|yaml|yml|csv|h5|hdf5))"
                ),
                "path",
            ),
            # 5. LOFAR-specific: Station names with antenna type
            (re.compile(r"\b([CR]S\d{3}(?:HBA\d?|LBA)?)\b", re.IGNORECASE), "station"),
            # 6. LOFAR-specific: Subbands (SB000-SB999)
            (re.compile(r"\b(SB\d{1,3})\b", re.IGNORECASE), "subband"),
            # 7. IP addresses and ports
            (
                re.compile(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}(?::\d+)?)\b"),
                "number",
            ),
            # 8. Numbers with units - SHORT forms (space optional)
            # Note: Order matters - 'ms' before 's' so milliseconds matches first
            (
                re.compile(
                    r"\b(\d+(?:\.\d+)?\s*(?:MHz|kHz|Hz|GHz|THz|ms|μs|us|ns|s|h|min|m|km|Jy|mJy|μJy|uJy|dB|dBm|MB|GB|TB|KB|px|deg|rad|arcsec|arcmin|λ|%|Mλ|kλ))\b",
                    re.IGNORECASE,
                ),
                "number",
            ),
            # 9. Numbers with units - LONG forms (time)
            (
                re.compile(
                    r"\b(\d+(?:\.\d+)?\s*(?:seconds?|minutes?|hours?|days?|milliseconds?|microseconds?|nanoseconds?))\b",
                    re.IGNORECASE,
                ),
                "number",
            ),
            # 10. Numbers with units - LONG forms (frequency/data)
            (
                re.compile(
                    r"\b(\d+(?:\.\d+)?\s*(?:hertz|megahertz|gigahertz|kilohertz|bytes?|kilobytes?|megabytes?|gigabytes?|terabytes?))\b",
                    re.IGNORECASE,
                ),
                "number",
            ),
            # 11. Numbers with units - LONG forms (spatial)
            (
                re.compile(
                    r"\b(\d+(?:\.\d+)?\s*(?:meters?|kilometres?|kilometers?|pixels?|degrees?|radians?|wavelengths?))\b",
                    re.IGNORECASE,
                ),
                "number",
            ),
            # 12. Scientific notation (1.23e-4)
            (re.compile(r"\b(\d+\.\d+[eE][+-]?\d+)\b"), "number"),
            # 13. Percentages and ratios
            (re.compile(r"\b(\d+(?:\.\d+)?%|\d+/\d+)\b"), "number"),
            # 14. UUID/hash patterns (common in logs)
            (
                re.compile(
                    r"\b([a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})\b",
                    re.IGNORECASE,
                ),
                "hash",
            ),
            (re.compile(r"\b([a-f0-9]{32,64})\b", re.IGNORECASE), "hash"),
            # 15. Function/method names (word followed by parentheses)
            (re.compile(r"\b([a-zA-Z_]\w*)\("), "function"),
        ]
        self._html_cache = {}  # generated HTML, for as long as the theme stays
        themed(self, self._update_colors)

    def _update_colors(self, palette):
        self.colors = {"default": palette["text"], "value": palette["text"]}
        self._html_cache.clear()

    def _text_to_html(self, text):
        """Convert text to HTML with syntax highlighting. Uses cache for performance."""
        if text in self._html_cache:
            return self._html_cache[text]

        # Find all matches
        matches = []
        for pattern, ptype in self.patterns:
            for match in pattern.finditer(text):
                matches.append((match.start(), match.end(), ptype))

        # Sort by position and remove overlaps
        matches.sort(key=lambda x: x[0])
        non_overlapping = []
        last_end = 0
        for start, end, ptype in matches:
            if start >= last_end:
                non_overlapping.append((start, end, ptype))
                last_end = end

        # Build HTML
        html_parts = []
        pos = 0
        for start, end, ptype in non_overlapping:
            # Add unhighlighted text before match (escaped)
            if start > pos:
                html_parts.append(html.escape(text[pos:start]))
            # Add highlighted match
            color = self.colors["value"]
            html_parts.append(
                f'<span style="color:{color}">{html.escape(text[start:end])}</span>'
            )
            pos = end

        # Add remaining text
        if pos < len(text):
            html_parts.append(html.escape(text[pos:]))

        result = "".join(html_parts) if html_parts else html.escape(text)

        # Cache the result (limit cache size)
        if len(self._html_cache) > 5000:
            self._html_cache.clear()
        self._html_cache[text] = result

        return result

    def paint(self, painter, option, index):
        """Paint cell using QTextDocument for proper HTML rendering."""
        painter.save()
        cell = paint_empty_cell(option, index, painter, self)
        # A line can be endless: what is far beyond the right edge is left out
        room, seen = cell.widget.viewport().width() - option.rect.left(), 1000
        while seen * cell.fontMetrics.horizontalAdvance(" ") < room:
            seen *= 2
        text = index.data().expandtabs()[:seen]
        if text:
            # When selected, plain text in the selection's colour for readability
            selected = option.state & QStyle.State_Selected
            content = html.escape(text) if selected else self._text_to_html(text)
            doc = QTextDocument()
            doc.setDefaultFont(cell.font)
            doc.setDocumentMargin(0)
            # ("pre" keeps the indentation of code and columns)
            doc.setHtml(f'<div style="white-space:pre; color:{self.colors["default"]}">{content}</div>')
            painter.setClipRect(option.rect)
            # (in the middle of what the rule below leaves)
            above = (option.rect.height() - 1 - int(doc.size().height())) // 2
            painter.translate(option.rect.left() + TEXT_LEFT, option.rect.top() + above)
            doc.drawContents(painter)
        painter.restore()


class LogRows(QAbstractTableModel):
    """The rows of the table: the filtered logs of a LogTableModel. Nothing
    per cell, so that a log of millions of lines costs the window nothing."""

    KEYS = ("timestamp", "level", "source", "message")

    def __init__(self, log_model):
        super().__init__()
        self.log_model = log_model
        names = QApplication.font()
        names.setPointSize(FONT_CAPTION)
        # As logs are written: a traceback's marks stand under its code
        fixed = QFont(MONO_FAMILY, FONT_CAPTION)
        fixed.setFamilies([MONO_FAMILY])  # (or the stylesheet's families win)
        fixed.setStyleHint(QFont.Monospace)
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
            if orientation == Qt.Horizontal:
                return self.log_model.COLUMNS[section]
            return self.log_model.numbers[section]
        return super().headerData(section, orientation, role)

    def flags(self, index):
        # A cell opens in an editor to copy a part of it; nothing is changed
        return super().flags(index) | Qt.ItemIsEditable


class LogTableModel:
    """The lines of a log, and which of them the table shows."""

    COLUMNS = ["Timestamp", "Level", "Source", "Message"]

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
        table.verticalHeader().setMinimumSectionSize(ROW_HEIGHT)
        table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)

        # (kept here: a view does not own its delegates)
        self.delegates = (CellDelegate(), LogLevelDelegate(), CellDelegate(), MessageDelegate())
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
        self._widths = [0] * len(self.COLUMNS)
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


class PipelineLoggerGUI(QMainWindow):
    """Main window for the Pipeline Logger GUI application."""

    def __init__(self, theme="dark"):
        super().__init__()
        self.theme = theme
        self.help_dialog = None
        self._path = None  # the log shown
        self._loader = None  # the load under way
        self._load_task = None
        # Whether new lines scroll the table to them: not once one has gone to
        # a line further up
        self._follows = True
        # Where one last scrolled to, for when the filters change: the first
        # line in view, by its number in the log, or None: the end
        self._place = 0

        # Initialize empty queue for logs
        self.log_queue = Queue()

        # Initialize UI
        self.setWindowTitle("Log viewer")
        self.setAcceptDrops(True)
        # (as wide as the filter row needs: its layout sets that)
        self.setMinimumHeight(480)
        fit_to_screen(self, 1100, 750)

        # Create UI components
        self._create_actions()
        self._create_ui()
        themed(self, self._set_icons)
        set_hand_cursor(self)

        # Set up log monitor with no initial log file
        self.log_monitor = LogMonitorThread(self.log_queue)
        self.log_monitor.log_received.connect(self.on_log_received)
        self.log_monitor.logs_received.connect(self.on_logs_received)
        self.log_monitor.restarted.connect(self._on_restarted)

        # Start monitoring
        self.log_monitor.start()

    # ------------------------------------------------------------- building

    def _create_actions(self):
        """The commands and their keys. A key does nothing while its command
        is disabled, as its button."""
        self._tips = {}

        def action(text, tip, keys, slot):
            act = QAction(text, self)
            act.setShortcut(QKeySequence(keys))
            self._tips[act] = f"{tip} ({keys})"
            act.setToolTip(self._tips[act])
            act.triggered.connect(lambda _checked: slot())
            self.addAction(act)
            return act

        self.action_refresh = action("Refresh", "Read the log file again", "F5", self._refresh_monitor)
        self.action_export = action("Export…", "Save the lines as a CSV file", "Ctrl+E", self._export_logs)
        self.action_scroll_top = action("Top", "Go to the first line", "Home", self._scroll_to_top)
        self.action_scroll_bottom = action("Bottom", "Go to the last line", "End", self._scroll_to_bottom)
        self.action_prev_error = action("Previous error", "Previous error", "Ctrl+,", self._jump_to_prev_error)
        self.action_next_error = action("Next error", "Next error", "Ctrl+.", self._jump_to_next_error)
        self.action_help = action("Help", "What the filters do, and the keyboard shortcuts", "F1", self._show_help_dialog)
        self.action_copy = action("Copy", "Copy the lines selected", "Ctrl+C", self._copy_selected_logs)
        self.action_copy.setShortcutContext(Qt.WidgetShortcut)  # (of the table: see _create_ui)
        # With all its keys, as Ctrl+Insert: for them the table would copy one cell
        self.action_copy.setShortcuts(QKeySequence.Copy)
        for keys, slot in (
            ("Ctrl+O", self._open_log_file),
            ("Ctrl+F", self._focus_search),
            ("Escape", self._on_escape),
            ("Ctrl+T", lambda: self.tail_check.toggle()),
            ("Ctrl+Q", self.close),
        ):
            QShortcut(QKeySequence(keys), self, slot)

    def _create_ui(self):
        """Create the user interface components."""
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(self._top_bar())
        main_layout.addLayout(self._filter_row())

        # Create log table
        self.log_table = LogTableWidget()
        self.log_model = LogTableModel(self.log_table)
        self.log_model.filter_level = self.level_combo.currentText()
        self.log_table.addAction(self.action_copy)
        self.log_table.typed.connect(self._search_for)

        # In the table's place while it has no rows
        self.empty_label = ElidedLabel(role="Label")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.open_button = QPushButton("Open…")
        self.open_button.setToolTip("Choose a log file (Ctrl+O)")
        self.open_button.clicked.connect(self._open_log_file)
        self.log_stack = QStackedWidget()
        self.log_stack.addWidget(empty_page(self.empty_label, self.open_button))
        self.log_stack.addWidget(self.log_table)
        framed = QVBoxLayout()
        framed.setContentsMargins(14, 0, 14, SPACE_S)
        framed.addWidget(self.log_stack)
        main_layout.addLayout(framed, 1)

        # Context menu for table
        self.log_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.log_table.customContextMenuRequested.connect(self._show_context_menu)

        # Create status bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        # Stops a load; a load shows in the pill
        self.cancel_load_button = QPushButton("Cancel")
        self.cancel_load_button.setToolTip("Stop reading the log file")
        self.cancel_load_button.clicked.connect(self._cancel_load)
        self.cancel_load_button.setVisible(False)
        self.status_bar.addPermanentWidget(self.cancel_load_button)

        # How many lines are shown
        self.log_count_label = QLabel()
        self.log_count_label.setContentsMargins(SPACE_S, 0, SPACE_S, 0)
        self.status_bar.addPermanentWidget(self.log_count_label)

        rows = self.log_model.rows
        for signal in (rows.modelReset, rows.rowsInserted, rows.rowsRemoved):
            signal.connect(self._update_status)
        rows.modelReset.connect(self._on_selected)  # (it drops the selection without a word)
        self.log_table.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        self.log_table.selectionModel().selectionChanged.connect(self._on_selected)
        self.log_table.pressed.connect(self._on_selected)  # (on the line that is selected already)
        self._on_selected()
        self._update_status()

    def _top_bar(self):
        """The log shown, its errors and ends, and what is done with it."""
        bar = QFrame()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(48)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 0, 14, 0)
        layout.setSpacing(10)

        # As the main window's: typed or pasted and entered, or chosen with the icon
        self.path_edit = PathEdit()
        self.path_edit.setPlaceholderText("Log file")
        self.path_edit.setToolTip(
            "The log shown. Type or paste a path and press Enter, or click "
            "the icon to choose one (Ctrl+O)"
        )
        self.path_edit.setMinimumWidth(240)
        self.path_edit.returnPressed.connect(self._open_typed)
        self.path_edit.editingFinished.connect(self._on_path_left)
        self.path_edit.setAcceptDrops(False)  # (a file dropped here is for the window)
        self._browse = self.path_edit.addAction(QIcon(), QLineEdit.LeadingPosition)
        self._browse.setText("Open a log file")
        self._browse.setToolTip("Open a log file (Ctrl+O)")
        self._browse.triggered.connect(self._open_log_file)
        layout.addWidget(self.path_edit, 1)
        layout.addLayout(self._tools(self.action_refresh))
        layout.addWidget(vrule())

        self.errors_label = QLabel()
        self.errors_label.setToolTip("Lines of the level ERROR or above, among those shown")
        layout.addWidget(self.errors_label)
        layout.addLayout(self._tools(self.action_prev_error, self.action_next_error))
        layout.addLayout(self._tools(self.action_scroll_top, self.action_scroll_bottom))
        layout.addWidget(vrule())
        for act in (self.action_export, self.action_help):
            button = QToolButton()
            button.setDefaultAction(act)
            layout.addWidget(button)
        return bar

    @staticmethod
    def _tools(*actions):
        """The icons of ``actions``, side by side."""
        row = QHBoxLayout()
        row.setSpacing(2)
        for action in actions:
            button = QToolButton()
            button.setAutoRaise(True)
            button.setFixedSize(28, 28)
            button.setIconSize(QSize(16, 16))
            button.setFocusPolicy(Qt.NoFocus)
            button.setDefaultAction(action)
            button.setAccessibleName(action.text())
            row.addWidget(button)
        return row

    def _set_icons(self, palette):
        self._browse.setIcon(QIcon(themed_icon("fd_folder.svg")))
        self._search_icon.setIcon(QIcon(themed_icon("search.png")))
        for action, name in (
            (self.action_refresh, "refresh"), (self.action_prev_error, "up"), (self.action_next_error, "down"),
            (self.action_scroll_top, "top"), (self.action_scroll_bottom, "bottom"),
        ):
            action.setIcon(line_icon(name, palette))

    def _filter_row(self):
        """What is shown of the log, and how the table keeps up with it."""
        layout = QHBoxLayout()
        layout.setContentsMargins(14, SPACE_S, 14, SPACE_S)
        layout.setSpacing(SPACE_S)

        def switch(text, tip):
            box = Switch(text)
            box.setToolTip(tip)
            layout.addWidget(box)
            return box

        # Log level filter
        level_label = QLabel("Minimum level")
        level_label.setObjectName("Label")
        self.level_combo = QComboBox()
        self.level_combo.addItems(LEVELS)
        self.level_combo.setCurrentText("INFO")  # Default to INFO
        self.level_combo.setToolTip(
            "Hide the lines below this level. A line that names none counts as INFO, "
            "and the lines of a traceback as the error they are part of"
        )
        self.level_combo.currentTextChanged.connect(self._on_filter_changed)
        layout.addWidget(level_label)
        layout.addWidget(self.level_combo)

        # Search filter
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search…")
        self.search_input.setToolTip(
            "Keep the lines with this text in their source, level or message; in their "
            "time as well, if it has a colon, as 10:20 (Ctrl+F)"
        )
        self.search_input.setClearButtonEnabled(True)
        self._search_icon = self.search_input.addAction(QIcon(), QLineEdit.LeadingPosition)
        self._search_icon.setText("Search")
        self.search_input.setMinimumWidth(140)  # (room to see what is typed)
        self.search_input.textChanged.connect(self._on_search_changed)
        self.search_input.returnPressed.connect(self._apply_search)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(self._apply_search)
        layout.addWidget(self.search_input, 1)

        self.regex_check = switch(
            "Regex", "Take the text as a regular expression: SB0(12|13) finds both SB012 and SB013"
        )
        self.regex_check.toggled.connect(lambda _on: self._apply_search())
        layout.addWidget(vrule())

        # Tail mode
        self.tail_check = switch("Last", "Show only so many of the newest lines that pass the filters (Ctrl+T)")
        self.tail_check.toggled.connect(self._on_tail_mode_changed)
        self.tail_lines_spin = QSpinBox()
        self.tail_lines_spin.setRange(10, 10000)
        self.tail_lines_spin.setValue(100)
        self.tail_lines_spin.setSuffix(" lines")
        self.tail_lines_spin.setToolTip("How many lines, while Last is on")
        self.tail_lines_spin.setAccessibleName("Last lines")
        self.tail_lines_spin.setKeyboardTracking(False)  # (a number typed counts once it is whole)
        self.tail_lines_spin.setEnabled(False)
        self.tail_lines_spin.valueChanged.connect(lambda _lines: self._apply_tail_filter())
        layout.addWidget(self.tail_lines_spin)

        # Clear button
        self.clear_button = QPushButton("Clear filters")
        self.clear_button.clicked.connect(self._clear_filters)
        layout.addWidget(self.clear_button)
        layout.addWidget(vrule())

        # How the table keeps up with the file
        self.auto_scroll_check = switch(
            "Auto-scroll", "Go to new lines as they come. Scroll up and the view stays there, until you "
            "are back at the end (End)"
        )
        self.auto_scroll_check.setChecked(True)
        self.auto_scroll_check.toggled.connect(self._toggle_auto_scroll)
        self.auto_refresh_check = switch("Auto-refresh", "Show new lines as the log file grows")
        self.auto_refresh_check.setChecked(True)
        self.auto_refresh_check.toggled.connect(self._toggle_auto_refresh)
        return layout

    # -------------------------------------------------- what the window says

    def _enable(self, action, on, why):
        """Enable ``action``, or disable it and say ``why``."""
        action.setEnabled(on)
        action.setToolTip(self._tips[action] if on else why)

    def _name_file(self):
        """The log shown, in the title and the path field."""
        self.path_edit.setText(self._path or "")
        self.setWindowTitle(f"{os.path.basename(self._path)} — Log viewer" if self._path else "Log viewer")

    def _update_status(self, *_):
        """The rows or what to say in their place, the counts, and which
        commands have something to act on."""
        model = self.log_model
        total, shown = len(model.logs), len(model.filtered_logs)
        self.log_stack.setCurrentIndex(1 if shown else 0)
        self.empty_label.setFullText(self._note())
        self.open_button.setVisible(self._path is None and self._loader is None)
        if total or self._path:
            self.log_count_label.setText(
                counted(total) if shown == total else f"{shown:,} of {counted(total)}"
            )
        count = len(model.errors)
        self.errors_label.setText(f"{count:,} error{'s' if count > 1 else ''}" if count else "No errors")
        self.errors_label.setVisible(shown > 0)
        self.errors_label.setObjectName("" if count else "Hint")  # (a role's colour would win over the tone)
        set_tone(self.errors_label, "error" if count else None)

        nothing = "No line is shown" if total else "Open a log file first"
        self._enable(self.action_refresh, self._path is not None, "Open a log file first")
        for act in (self.action_export, self.action_scroll_top, self.action_scroll_bottom):
            self._enable(act, shown > 0, nothing)
        for act in (self.action_prev_error, self.action_next_error):
            self._enable(act, count > 0, "No line shown is an error" if shown else nothing)
        filtered = bool(model.filter_level != LEVELS[0] or self.search_input.text() or model.tail)
        self.clear_button.setEnabled(filtered)
        self.clear_button.setToolTip(
            "Show every line. One that is selected stays in view (Esc)" if filtered else "No filter is set"
        )

    def _note(self):
        """What stands in the place of the rows when there are none."""
        if self.log_model.logs:
            return f"No line passes the filters. Clear them to see {counted(len(self.log_model.logs))}"
        if self._path is None:
            # (while the first one is read, the pill says so)
            return "" if self._loader else "Open a log file to see its lines, or drop one here"
        name = os.path.basename(self._path)
        if self.auto_refresh_check.isChecked():
            return f"{name} is empty. Its lines show here as they are written"
        return f"{name} is empty"

    # ------------------------------------------------------- moving about

    def _on_scrolled(self, value):
        self._follows = value == self.log_table.verticalScrollBar().maximum()
        row, numbers = self.log_table.rowAt(0), self.log_model.numbers
        self._place = numbers[row] if not self._follows and 0 <= row < len(numbers) else None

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
        self.status_bar.showMessage(f"Error {place + 1:,} of {len(model.errors):,}", 3000)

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
        with self._filtering():
            self._change(change, *args, **kwargs)

    def _filtering(self, total=None):
        """The wait cursor and pill for filtering ``total`` lines (by default
        the log shown), if that is enough for it to be a wait."""
        if total is None:
            total = len(self.log_model.logs)
        if total < FILTER_BUSY_LINES:
            return nullcontext()
        return busy(f"Filtering {total:,} log lines…", self)

    def _on_filter_changed(self, level):
        """Handler for when the level filter changes."""
        self._refilter(self.log_model.set_filter_level, level)

    def _on_tail_mode_changed(self, on):
        """Handle tail mode checkbox change."""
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
        # Always get text from search input
        text = self.search_input.text()
        use_regex = self.regex_check.isChecked()
        self._refilter(self.log_model.set_filter_text, text, use_regex=use_regex)
        if use_regex and text and self.log_model._regex_pattern is None:
            self.status_bar.showMessage("Not a valid regular expression: searching for the plain text", 5000)

    def _focus_search(self):
        """Focus the search input box."""
        self.search_input.setFocus()
        self.search_input.selectAll()

    def _search_for(self, text):
        """Text typed in the table starts a search."""
        self.search_input.setFocus()
        self.search_input.setText(text)

    def _on_escape(self):
        if self.path_edit.hasFocus():  # (a path begun, not entered)
            self._name_file()
            self.log_table.setFocus()
        else:
            self._clear_filters()

    def _clear_filters(self):
        """Clear all filters."""
        controls = (self.level_combo, self.regex_check, self.tail_check)
        for control in controls:
            control.blockSignals(True)  # (the log goes through the filters once, not at each)
        self.level_combo.setCurrentText(LEVELS[0])
        self.regex_check.setChecked(False)
        self.tail_check.setChecked(False)
        for control in controls:
            control.blockSignals(False)
        self.tail_lines_spin.setEnabled(False)
        self.search_input.clear()
        self._search_timer.stop()
        self._refilter(self.log_model.clear_filters)

    # ------------------------------------------------------------ new lines

    def on_log_received(self, log_record):
        """Handler for when a new log record is received."""
        self._add([log_record])

    def on_logs_received(self, generation, log_records, unfinished=0):
        """Handler for new lines of the log file."""
        if generation == self.log_monitor.generation:  # (or sent just before another file was opened)
            self._add(log_records, unfinished)

    def _add(self, log_records, unfinished=0):
        follows = self._follows
        self.log_model.add_logs(log_records, unfinished)
        if follows and self.auto_scroll_check.isChecked():
            self.log_table.scrollToBottom()
        self._follows = follows
        self._update_status()

    def _on_restarted(self, generation):
        if generation == self.log_monitor.generation:
            name = os.path.basename(self._path)
            self.status_bar.showMessage(f"{name} was started afresh: its lines follow those it had", 8000)

    def _toggle_auto_scroll(self, on):
        """Go to the end at once, not only with the next line."""
        if on:
            self._go_to_end()

    def _go_to_end(self):
        self.log_table.scrollToBottom()
        self._follows, self._place = True, None

    def _toggle_auto_refresh(self, on):
        """Follow the log file, or leave it; new lines wait until it is on."""
        self.log_monitor.following = on
        self._update_status()
        self.status_bar.showMessage("Auto-refresh enabled" if on else "Auto-refresh disabled", 2000)

    # ------------------------------------------------------------- the file

    def _open_log_file(self):
        """Open an existing log file."""
        settings = QSettings("SolarViewer", "SolarViewer")
        folder = os.path.dirname(self._path) if self._path else settings.value(LAST_FOLDER, "", type=str)
        filename, _ = QFileDialog.getOpenFileName(
            self, "Open log file", folder, "Log files (*.log *.log.*);;All files (*)"
        )
        if filename:
            self.openFile(filename)

    def _open_typed(self):
        path = self.path_edit.text().strip().strip("'\"")
        if path:
            self.openFile(path)

    def _on_path_left(self):
        """A path typed but not entered gives way to that of the log shown.
        (One entered, or being typed while another window is looked at, stays:
        it can be corrected.)"""
        if self.focusWidget() is not self.path_edit:
            self._name_file()

    def openFile(self, filename):
        """Show a log file and follow it as it grows."""
        path = os.path.abspath(os.path.expanduser(filename))
        name = os.path.basename(path)
        self._load(
            path,
            f"{'Monitoring' if self.auto_refresh_check.isChecked() else 'Opened'} {name}",
            lambda e: show_error(self, f"Could not open {name}", why_not(e), f"{path}\n{e!r}"),
        )

    def _refresh_monitor(self):
        """Refresh the log monitor by reloading the current log file."""
        name = os.path.basename(self._path)

        def fail(error):
            if isinstance(error, FileNotFoundError):
                said = f"{name} is no longer there: the lines shown are those it had"
            else:
                said = f"Error refreshing: {why_not(error)}"
            self.status_bar.showMessage(said, 8000)

        self._load(self._path, f"Read {name} again", fail, again=True)

    def _load(self, path, done_text, fail, again=False):
        """Read ``path`` in the background; meanwhile the window works as
        before. A load under way gives way to this one. ``again``: it is the
        file shown."""
        self._end_load()
        self._load_task = begin_activity(
            f"Reading {os.path.basename(path)} (MB)…", self, blocking=False
        )
        loader = LogFileLoader(path, self._load_task)
        loader.loaded.connect(
            lambda entries, position: loader is self._loader
            and self._loaded(loader, entries, position, done_text, again)
        )
        loader.failed.connect(lambda e: loader is self._loader and self._load_failed(e, fail))
        self._loader = loader
        self.cancel_load_button.setVisible(True)
        self._update_status()
        loader.start()

    def _loaded(self, loader, entries, position, done_text, again):
        self._end_load()
        self._path = loader.path
        with self._filtering(len(entries)):
            if again:
                self._change(self.log_model.set_logs, entries, loader.unfinished)
            else:
                self.log_model.set_logs(entries, loader.unfinished)
                self.log_table.scrollToTop()  # (from where the log before stood)
                self.log_table.horizontalScrollBar().setValue(0)
                self._follows, self._place = True, 0
                if self.log_model.tail:
                    self._go_to_end()
        self.log_monitor.follow(loader.path, position, loader.tail, loader.lines, loader.begun)
        QSettings("SolarViewer", "SolarViewer").setValue(LAST_FOLDER, os.path.dirname(loader.path))
        self._name_file()
        if self.path_edit.hasFocus():
            self.log_table.setFocus()  # (what is typed next is a search)
        self.status_bar.showMessage(done_text, 5000)

    def _load_failed(self, error, fail):
        self._end_load()
        self._update_status()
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
        self.cancel_load_button.setVisible(False)

    def _cancel_load(self):
        self._end_load()
        self._update_status()
        self.status_bar.showMessage("Cancelled", 3000)

    # A log file dropped on the window opens (the first local one)
    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            QTimer.singleShot(0, lambda: self.openFile(paths[0]))

    # ------------------------------------------------------ copy and export

    def _show_context_menu(self, pos):
        """Show context menu for the log table."""
        menu = QMenu(self)
        menu.addAction(self.action_copy)
        menu.addSeparator()
        menu.addAction(self.action_export)
        menu.exec_(self.log_table.viewport().mapToGlobal(pos))

    def _copy_selected_logs(self):
        """Copy selected log entries to clipboard."""
        ranges = self.log_table.selectionModel().selection()
        text = []
        for row in sorted({row for part in ranges for row in range(part.top(), part.bottom() + 1)}):
            log = self.log_model.filtered_logs[row]
            text.append(" - ".join(filter(None, (log[key] for key in LogRows.KEYS))))
        QApplication.clipboard().setText("\n".join(text))
        self.status_bar.showMessage(f"Copied {counted(len(text))}", 3000)

    def _export_logs(self):
        """Export logs to a CSV file."""
        logs = self._logs_to_export()
        if logs is None:
            return
        suggested = f"{os.path.splitext(self._path)[0]}.csv" if self._path else ""
        filename, _ = ask_save_path(self, "Export logs", suggested, "CSV files (*.csv)", ".csv")
        if not filename:
            return
        stop = threading.Event()
        try:
            run_in_thread(
                self, f"Exporting to {os.path.basename(filename)}…",
                write_replacing, filename, lambda name: write_logs_csv(name, logs, stop), stop.is_set,
            )
            self.status_bar.showMessage(f"{counted(len(logs))} exported to {filename}", 5000)
        except Cancelled:
            stop.set()
            self.status_bar.showMessage("Export cancelled", 5000)
        except Exception as e:
            why = "There is no such folder." if isinstance(e, FileNotFoundError) else why_not(e)
            show_error(self, f"Could not write {os.path.basename(filename)}", why, f"{filename}\n{e!r}")

    def _logs_to_export(self):
        """The whole log or, as the user chooses while the filters hide some
        of it, the lines shown; None if cancelled."""
        logs, shown = self.log_model.logs, self.log_model.filtered_logs
        if len(shown) == len(logs):
            return list(logs)
        box = QMessageBox(self)
        box.setWindowTitle("Export logs")
        box.setText("Export the whole log, or only the lines shown?")
        box.setInformativeText(f"The filters let {len(shown):,} of its {counted(len(logs))} through.")
        some = box.addButton("Lines shown", QMessageBox.AcceptRole)
        whole = box.addButton("Whole log", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(some)
        box.exec_()
        return {some: list(shown), whole: list(logs)}.get(box.clickedButton())

    # ----------------------------------------------------------------- help

    def _show_help_dialog(self):
        """Show help dialog."""
        # Check if already open
        if self.help_dialog is not None:
            self.help_dialog.raise_()
            self.help_dialog.activateWindow()
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("Log viewer help")
        layout = dialog_layout(dialog)
        columns = QHBoxLayout()
        columns.setSpacing(2 * SPACE_L)
        for sections, note in zip(HELP, (HELP_NOTE, "")):
            grid = QGridLayout()
            grid.setHorizontalSpacing(SPACE_M)
            grid.setVerticalSpacing(SPACE_S)
            for title, rows, role in sections:
                heading = kicker(title)
                heading.setContentsMargins(0, SPACE_S if title != sections[0][0] else 0, 0, 0)
                grid.addWidget(heading, grid.rowCount(), 0, 1, 2)
                for key, text in rows:
                    name = QLabel(key)
                    name.setObjectName(role)
                    row = grid.rowCount()
                    grid.addWidget(name, row, 0, Qt.AlignLeft | Qt.AlignTop)
                    grid.addWidget(QLabel(text), row, 1)
            if note:
                foot = QLabel(note)
                foot.setObjectName("Hint")
                foot.setWordWrap(True)
                foot.setContentsMargins(0, SPACE_M, 0, 0)
                grid.addWidget(foot, grid.rowCount(), 0, 1, 2)
            grid.setRowStretch(grid.rowCount(), 1)
            columns.addLayout(grid)
        layout.addLayout(columns)
        box, _ = button_bar(secondary=("Close", dialog.close), parent=dialog)
        layout.addWidget(box)

        # Non-modal: the log stays usable beside it
        dialog.setAttribute(Qt.WA_DeleteOnClose)

        def on_close():
            self.help_dialog = None

        dialog.destroyed.connect(on_close)
        self.help_dialog = dialog
        dialog.show()

    def closeEvent(self, event):
        """Handle window close event."""
        self._end_load()
        self._search_timer.stop()

        # Stop the log monitor thread
        with busy("Closing the log viewer…", self):
            self.log_monitor.stop()

        # Accept the close event
        event.accept()


def main():
    """The command viewlogs."""
    import argparse

    from ..ui.app import create_app
    from ..ui.qt_exit import close_on_interrupt
    from ..utils.command_line import command

    parser = command("Log viewer: read and search the logs of pipelines, and follow them as they grow")
    parser.add_argument("logfile", nargs="?", help="A log file to open")
    parser.add_argument("-t", dest="theme", choices=("dark", "light"), help=argparse.SUPPRESS)  # (as in 1.3)
    args = parser.parse_args()

    app = create_app(args.theme)
    main_window = PipelineLoggerGUI(theme=theme_manager.current_theme)
    main_window.show()
    close_on_interrupt(main_window)

    # Open log file if specified
    if args.logfile:
        # Once the window is up, so that it shows the load
        QTimer.singleShot(0, lambda: main_window.openFile(args.logfile))

    # Start the application
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
