"""
Help > Messages of SolarViewer: what SolarViewer, its libraries and the programs it runs
print and log, as it comes, for the report of a fault. The log file has all of it too
(app_logging.py). What came before anybody asked for the window is kept for it
(log_listener.py).
"""

import re
import time

from PyQt5.QtCore import QMimeData, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QKeySequence,
    QPainter,
    QSyntaxHighlighter,
    QTextBlock,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PyQt5.QtWidgets import (
    QApplication,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QShortcut,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import app_logging
from .crash_handler import LOG_TAIL_CHARS
from .log_listener import MOST_LINES, TIME, listen
from .ui.app_keys import show_keys_of
from .ui.empty_canvas import Small, Start
from .ui.file_viewer import EmptyPage
from .ui.icons import as_search_field, set_icon
from .ui.messages import toast
from .ui.saving import show_in_folder, told_path
from .ui.status_line import StatusLine
from .ui.styles import SPACE_L, SPACE_M, set_hand_cursor, theme_manager
from .ui.widgets import ElidedLabel, link_button, linked, segmented
from .ui.work_window import ViewWindow

_CAME = QTextBlockFormat.UserProperty  # of a line: its time
_PROBLEM = re.compile(
    r"(?P<error>\[(ERROR|CRITICAL)\]|\tSEVERE\t|^Traceback|^[\w.]*(Error|Exception)\b"  # (SEVERE is CASA's word)
    r"|^During handling of the above exception|^The above exception was the direct cause)"
    r"|(?P<warning>\[WARNING\]|\tWARN\t|^WARNING|Warning:)"
)
_RANKS = {"warning": 1, "error": 2}  # of a line, in the order of LEVELS

LEVELS = (  # (the words are those of the window Log files)
    ("All", "every message"),
    ("Warnings", "warnings and errors"),
    ("Errors", "errors, each with the lines that belong to it"),
)
ABOUT = (
    "What SolarViewer, its libraries and the programs it runs say as they work. If something went wrong, {}: the "
    "latest of it goes along."
)


def came(block):
    """The time of a line, "" if it has none."""
    return block.blockFormat().stringProperty(_CAME)


def _with_text(block):
    """The lines from ``block`` on that say something."""
    while block.isValid():
        if block.length() > 1:
            yield block
        block = block.next()


class _Highlighter(QSyntaxHighlighter):
    """Problems in their colours. The state of a line is its rank: that of the problem
    whose lines go on in it."""

    def highlightBlock(self, text):
        problem, before = _PROBLEM.search(text), self.previousBlockState()
        if problem:
            look = QTextCharFormat()
            look.setForeground(QColor(theme_manager.palette[problem.lastgroup]))
            self.setFormat(0, len(text), look)
            self.setCurrentBlockState(_RANKS[problem.lastgroup])
        else:
            self.setCurrentBlockState(before if before > 0 and text[:1].isspace() else 0)


class _Times(QWidget):
    """At the left of the lines when they came, where that is another time than of the
    line above. They stay in view while the lines are moved to the side, and are not
    selected with them."""

    def __init__(self, lines):
        super().__init__(lines)
        self._lines = lines
        lines.updateRequest.connect(lambda _rect, _dy: self.update())

    def room(self):
        return self.fontMetrics().horizontalAdvance("00:00:00") + SPACE_M

    def seen(self):
        """(time, y of its baseline) of each."""
        last, times = "", []
        for block, corner in self._lines.in_view():
            line = block.layout().lineAt(0)
            if came(block) not in ("", last):
                last = came(block)
                times.append((last, corner.y() + line.y() + line.ascent()))
        return times

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setPen(QColor(theme_manager.palette["text_3"]))
        for text, y in self.seen():
            painter.drawText(QPointF(self._lines.document().documentMargin(), y), text)
        painter.end()


class _Messages(QPlainTextEdit):
    """The lines, of which some can be hidden. What is typed over them is
    ``typed``, to be searched for."""

    typed = pyqtSignal(str)
    sought = ""  # in small letters: marked wherever it stands

    def __init__(self):
        super().__init__()
        self.setObjectName("Console")
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setMaximumBlockCount(MOST_LINES)
        self.times = _Times(self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.times.setFont(self.font())
        room, lines = self.times.room(), self.viewport().geometry()
        self.setViewportMargins(room, 0, 0, 0)
        self.times.setGeometry(lines.x() - room, lines.y(), room, lines.height())

    def in_view(self):
        """(line, its corner) of each that is shown in the window now."""
        block, corner = self.firstVisibleBlock(), self.contentOffset()
        while block.isValid() and corner.y() <= self.viewport().height():
            if block.isVisible():
                yield block, corner
                corner = corner + QPointF(0, self.blockBoundingRect(block).height())
            block = block.next()

    def measure_again(self):
        """The widest of the lines is one that is shown. (Qt keeps the greatest width
        there ever was until the lines are wrapped in another way.)"""
        wrapped = self.lineWrapMode()
        self.setLineWrapMode(QPlainTextEdit.NoWrap if wrapped else QPlainTextEdit.WidgetWidth)
        self.setLineWrapMode(wrapped)

    def keyPressEvent(self, event):
        text = event.text()
        if text.strip() and text.isprintable() and not event.modifiers() & ~(Qt.ShiftModifier | Qt.KeypadModifier):
            self.typed.emit(text)
        else:
            super().keyPressEvent(event)

    def createMimeDataFromSelection(self):
        """(The lines that are hidden are not copied with those around them.)"""
        start, end = self.textCursor().selectionStart(), self.textCursor().selectionEnd()
        block, lines = self.document().findBlock(start), []
        while block.isValid() and block.position() <= end:
            if block.isVisible():
                lines.append(block.text()[max(0, start - block.position()):end - block.position()])
            block = block.next()
        copied = QMimeData()
        copied.setText("\n".join(lines))
        return copied

    def paintEvent(self, event):
        """What is searched for has a ground under it, as in the window Log files."""
        if self.sought:
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(theme_manager.palette["accent_soft_press"]))
            for block, corner in self.in_view():
                self._mark(painter, block, corner)
            painter.end()
        super().paintEvent(event)

    def _mark(self, painter, block, corner):
        text, layout = block.text().lower(), block.layout()
        at = text.find(self.sought)
        while at >= 0:
            end = at + len(self.sought)
            for line in map(layout.lineAt, range(layout.lineCount())):  # (more than one if it is wrapped)
                first, last = max(at, line.textStart()), min(end, line.textStart() + line.textLength())
                if first < last:
                    left, right = line.cursorToX(first)[0], line.cursorToX(last)[0]
                    painter.drawRoundedRect(QRectF(corner.x() + left - 1, corner.y() + line.y(), right - left + 2, line.height()), 3, 3)
            at = text.find(self.sought, end)


class LogConsole(ViewWindow):
    """One window for as long as SolarViewer runs: closed, it goes on
    listening."""

    _instance = None
    least = QSize(600, 320)

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self, parent=None):
        super().__init__("Messages of SolarViewer", "messages", parent, (900, 560))
        self._rewrite = False  # a carriage return came: what follows takes the line's place
        self._level, self._sought = 0, ""  # what is shown: the least rank, and the text
        self._since = "SolarViewer was started"  # the lines are here
        self._none = ("", "", "")  # what the page says in their place
        self.open_log = None  # shows a log file in the window Log files (the main window has that)

        self._head()
        self.text_edit = _Messages()
        self.text_edit.setAccessibleName("Messages")
        self.text_edit.typed.connect(self._search_for)
        self._highlighter = _Highlighter(self.text_edit.document())
        theme_manager.register_callback(lambda _theme: self._highlighter.rehighlight(), owner=self)
        self.text_edit.verticalScrollBar().actionTriggered.connect(self._scrolled_by_hand)
        self.none_page = EmptyPage()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.text_edit)
        self.stack.addWidget(self.none_page)
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_M)
        column.setSpacing(SPACE_M)
        column.addWidget(linked(ABOUT, [("report the problem", self.report)]))
        column.addWidget(self.stack, 1)
        self.set_view(page)
        self._foot()
        for keys, slot in (("Ctrl+F", self._to_the_search), ("Escape", self._on_escape), ("Ctrl+Q", self.close)):
            QShortcut(QKeySequence(keys), self, slot)
        QShortcut(QKeySequence(Qt.Key_Down), self.search_input, self.text_edit.setFocus, context=Qt.WidgetShortcut)
        set_hand_cursor(self)
        self.text_edit.setFocus()
        listen().tell(self)
        self._say_what_is_shown()

    # ------------------------------------------------------------- building
    def _head(self):
        self.head.subject.hide()
        self.level_track = self.head.add_lead(segmented([name for name, _what in LEVELS]))
        self.level_track.setAccessibleName("Level")
        for (name, what), button in zip(LEVELS, self.level_track.findChildren(QPushButton)):
            button.setToolTip(f"{name}: {what}")
        self.level_track.chosen.connect(lambda _rank: self._sift_all())
        self.search_input = self.head.add_lead(QLineEdit())
        self.search_input.setPlaceholderText("Search the messages")
        self.search_input.setAccessibleName("Search the messages")
        self.search_input.setToolTip(
            "Search (Ctrl+F): only the lines with this text are shown; in their time as well, if it has a colon, as 10:20"
        )
        as_search_field(self.search_input)
        self.search_input.setMinimumWidth(150)
        self.search_input.setMaximumWidth(260)
        self.head.layout().setStretchFactor(self.search_input, 100)
        self.search_input.textChanged.connect(lambda _text: self._sift_all())
        self.btn_copy = self.add_step("Copy all", self.copy_logs, "copy")
        self.add_step(self._more())

    def _more(self):
        button = QToolButton()
        button.setObjectName("IconOnlyNBGButton")
        set_icon(button, "ellipsis")
        button.setAccessibleName("More")
        button.setToolTip("More: go to new messages, wrap long lines, clear, open the log file")
        button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(button)
        menu.setToolTipsVisible(True)

        def switch(text, tip, on, slot):
            action = menu.addAction(text)
            action.setToolTip(tip)
            action.setCheckable(True)
            action.setChecked(on)
            action.toggled.connect(slot)
            return action

        self.follow_action = switch(
            "Go to new messages", "The latest stays in view, until you go further up", True, lambda _on: self._follow()
        )
        self.wrap_action = switch(
            "Wrap long lines", "They go on in the next line, not beyond the edge of the window", False, self._wrap
        )
        menu.addSeparator()
        self.clear_action = menu.addAction("Clear", self.clear_logs)
        self.clear_action.setToolTip("Empties this window. The log file keeps everything")
        self.log_action = menu.addAction("Open the log file", lambda: self.open_log(app_logging.current_log()))
        self.log_action.setToolTip("In the window Log files, with the messages of earlier days")
        menu.addSeparator()
        menu.addAction("Keyboard shortcuts\tF1", lambda: show_keys_of(self))
        menu.aboutToShow.connect(lambda: self.log_action.setVisible(self.open_log is not None))
        button.setMenu(menu)
        return button

    def _foot(self):
        log = app_logging.current_log()
        self.status_line = StatusLine()
        self.setStatusBar(self.status_line)
        self.new_button = link_button("New messages below", self._to_the_end)
        self.new_button.setObjectName("SmallLink")
        self.new_button.setToolTip("Go to them (End)")
        self.new_button.hide()
        self.path_label = ElidedLabel(f"Also in {told_path(log)}", "Caption")
        self.path_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.path_label.setToolTip(f"{log} has the messages of earlier days too")
        self.folder_button = link_button("Show in folder", lambda: show_in_folder(log))
        self.folder_button.setObjectName("SmallLink")
        self.folder_button.setToolTip("The log files, also those of earlier days and of the tools, to send with a report")
        self.status_line.add(self.new_button, self.path_label, self.folder_button)

    # --------------------------------------------------------- what comes in
    def append_text(self, text, when=None):
        """``text`` at the end, as a terminal shows it: what follows a
        carriage return (a progress bar's next state) replaces the line. It
        came at ``when``, by default now."""
        if len(text) > 1000000:
            text = text[:1000000] + "\n… (cut here: the log file has all of it)\n"
        its_time = QTextBlockFormat()
        its_time.setProperty(_CAME, when or time.strftime(TIME))
        cursor = QTextCursor(self.text_edit.document())
        cursor.movePosition(QTextCursor.End)
        first = QTextCursor(cursor)
        first.setKeepPositionOnInsert(True)
        cursor.beginEditBlock()
        for part in re.split(r"([\r\n])", app_logging.TERMINAL_CODES.sub("", text)):
            if part == "\n":
                cursor.insertBlock()
                self._rewrite = False
            elif part == "\r":
                self._rewrite = True
            elif part:
                if self._rewrite:
                    cursor.movePosition(QTextCursor.StartOfBlock, QTextCursor.KeepAnchor)
                    cursor.removeSelectedText()
                    self._rewrite = False
                if cursor.atBlockStart():
                    cursor.setBlockFormat(its_time)
                cursor.insertText(part)
        cursor.endEditBlock()
        if self._level or self._sought:
            self._sift(first.block())
        self._say_what_is_shown()
        self._follow()
        if not self.follow_action.isChecked() and any(map(QTextBlock.isVisible, _with_text(first.block()))):
            self.new_button.setVisible(self._more_below())

    def _follow(self):
        """The latest message in view, if that is wanted."""
        if self.follow_action.isChecked():
            bar = self.text_edit.verticalScrollBar()
            bar.setValue(bar.maximum())
            self.new_button.hide()

    def _more_below(self):
        bar = self.text_edit.verticalScrollBar()
        return bar.sliderPosition() < bar.maximum()

    def _to_the_end(self):
        self.follow_action.setChecked(True)
        self._follow()

    def _scrolled_by_hand(self):
        """Reading further up is not disturbed by what comes."""
        self.follow_action.setChecked(not self._more_below())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._follow()

    # ------------------------------------------------------- which are shown
    def _passes(self, block):
        if block.userState() < self._level:
            return False
        return self._sought in block.text().lower() or (":" in self._sought and self._sought in came(block))

    def _sift(self, block):
        """Of the lines from ``block`` on those are shown that pass."""
        document, start, other = self.text_edit.document(), block.position(), False
        while block.isValid():
            passes = self._passes(block)
            if passes != block.isVisible():
                block.setVisible(passes)
                other = True
            block = block.next()
        if other:
            document.markContentsDirty(start, document.characterCount() - start)

    def _sift_all(self):
        """The level or the text searched for is another one. The first line in view
        stays there, if it is still shown, or the one that comes next."""
        lines, bar = self.text_edit, self.text_edit.verticalScrollBar()
        stays = lines.firstVisibleBlock()
        self._level = self.level_track.index()
        self._sought = lines.sought = self.search_input.text().strip().lower()
        self._sift(lines.document().begin())
        lines.measure_again()
        self._say_what_is_shown()
        if self.follow_action.isChecked():
            self._follow()
        else:
            while stays.isValid() and not stays.isVisible():
                stays = stays.next()
            bar.setValue(stays.firstLineNumber() if stays.isValid() else bar.maximum())
            if not self._more_below():
                self.new_button.hide()

    def _say_what_is_shown(self):
        document = self.text_edit.document()
        shown, lines = document.lineCount(), document.blockCount()
        if not document.lastBlock().text():  # (what comes next begins there)
            lines -= 1
            shown -= document.lastBlock().isVisible()
        counted = f"{lines:,} line{'' if lines == 1 else 's'}" if lines else ""
        sifted = bool(lines and (self._level or self._sought))
        self.status_line.pointed.show_line(f"{shown:,} of {counted}" if sifted else counted)
        self.btn_copy.setEnabled(bool(lines))
        self.btn_copy.setToolTip(
            "Every message, also those not shown now, with the version" if lines else "There is no message yet"
        )
        kind = ("message", "warning", "error")[self._level]
        if not lines:
            self._say_none("scroll-text", "No messages yet", "They appear here as SolarViewer works.")
        elif shown:
            self.stack.setCurrentWidget(self.text_edit)
        elif self._sought:
            self._say_none("search", f"No {kind} with this text", f"All {counted} are still here.", "Show all")
        else:
            self._say_none("circle-check", f"No {kind}s", f"Nothing went wrong since {self._since}.", "Show all")

    def _say_none(self, icon, heading, line, show_all=""):
        start = Start("", show_all, "", self._show_all) if show_all else None
        said = Small(icon, heading, line, start=start)
        if said[:3] != self._none[:3]:
            self.none_page.offer(said)
            self._none = said
        self.stack.setCurrentWidget(self.none_page)

    def _show_all(self):
        self.level_track.findChildren(QPushButton)[0].setChecked(True)
        if self.search_input.text():
            self.search_input.clear()
        else:
            self._sift_all()
        self.text_edit.setFocus()

    def _wrap(self, on):
        self.text_edit.setLineWrapMode(QPlainTextEdit.WidgetWidth if on else QPlainTextEdit.NoWrap)
        self._follow()

    # ------------------------------------------------------------- the keys
    def _to_the_search(self):
        self.search_input.setFocus()
        self.search_input.selectAll()

    def _search_for(self, text):
        self.search_input.setFocus()
        self.search_input.setText(text)

    def _on_escape(self):
        """All messages again; with all of them there, it closes the window."""
        if self._level or self._sought:
            self._show_all()
        else:
            self.close()

    # ------------------------------------------------------------- the rest
    def clear_logs(self):
        self.text_edit.clear()
        self._rewrite = False
        self._since = "this window was cleared"
        self._say_what_is_shown()
        self._to_the_end()

    def with_times(self):
        """All lines, as they are seen: with a time where it is another one."""
        block, last, lines = self.text_edit.document().begin(), "", []
        while block.isValid():
            its = came(block)
            lines.append(f"{its if its != last else '':8}  {block.text()}" if block.text() else "")
            last = its or last
            block = block.next()
        return "\n".join(lines)

    def _version(self):
        from .dialogs.about import screen_line, version_details

        return version_details(screen_line())

    def copy_logs(self):
        """Everything, with the version in front."""
        QApplication.clipboard().setText(f"{self._version()}\n\n{self.with_times()}")
        toast(self, "Messages copied", "All of them, with the version of SolarViewer in front.")

    def for_report(self):
        """The version and the latest of them, as many as the report of a crash has."""
        latest = self.with_times()[-LOG_TAIL_CHARS:].strip()
        return f"{self._version()}\n\n```\n{latest}\n```" if latest else self._version()

    def report(self):
        from .dialogs.report import report

        report(self, self.for_report())
