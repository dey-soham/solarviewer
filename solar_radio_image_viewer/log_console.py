"""
Help > Messages of SolarViewer: what SolarViewer, its libraries and the programs it runs
print and log, as it comes. The log file has all of it too (app_logging.py).
"""

import re
import sys
import time
from pathlib import Path

from PyQt5.QtCore import QObject, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QColor, QDesktopServices, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
)

from . import app_logging
from .ui.controls import Switch
from .ui.geometry import fit_to_screen
from .ui.styles import SPACE_S, set_hand_cursor, theme_manager
from .ui.widgets import ElidedLabel, dialog_layout, foot_buttons, link_button

# The time in front of a line, or the room it takes where it is the time of
# the line above
_TIME = "%H:%M:%S  "
_NO_TIME = " " * len(time.strftime(_TIME))
_PROBLEM = re.compile(
    r"(?P<error>\[(ERROR|CRITICAL)\]|^Traceback|^\w*(Error|Exception)\b)|(?P<warning>\[WARNING\]|^WARNING|Warning:)"
)


class LogSignal(QObject):
    """Brings text written on any thread to the window."""

    text_written = pyqtSignal(str)


class StreamRedirector:
    """A stream (stdout or stderr) that also sends what is written to it to ``signal``."""

    def __init__(self, original_stream, signal):
        self.original_stream = original_stream
        self.signal = signal

    def write(self, text):
        try:
            if self.original_stream:
                self.original_stream.write(text)
                self.original_stream.flush()
            if text:
                self.signal.text_written.emit(text)
        except Exception:
            pass  # (the log must never stop the work it tells of)
        return len(text)

    def flush(self):
        try:
            if self.original_stream:
                self.original_stream.flush()
        except Exception:
            pass

    def isatty(self):
        return getattr(self.original_stream, "isatty", lambda: False)()

    def __getattr__(self, name):
        return getattr(self.original_stream, name)


class _Highlighter(QSyntaxHighlighter):
    """Problems in their colours, the times behind the text."""

    def highlightBlock(self, text):
        palette = theme_manager.palette
        self._paint(0, len(_NO_TIME), palette["text_3"])
        problem = _PROBLEM.search(text[len(_NO_TIME):])
        if problem:
            self._paint(len(_NO_TIME), len(text), palette[problem.lastgroup])

    def _paint(self, start, end, color):
        look = QTextCharFormat()
        look.setForeground(QColor(color))
        self.setFormat(start, end - start, look)


class LogConsole(QDialog):
    """One window for as long as SolarViewer runs: closed, it goes on
    listening."""

    _instance = None
    # The window keeps the last lines only; the log file keeps everything
    MAX_LINES = 20000

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Messages of SolarViewer")
        fit_to_screen(self, 800, 600)
        # A window that can be maximised, on every desktop
        self.setWindowFlags(Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.setMinimumSize(480, 280)  # room for a few lines and the buttons
        self._time = ""  # that of the last line that has one
        self._rewrite = False  # a carriage return came: what follows takes the line's place
        layout = dialog_layout(self)

        self.text_edit = QPlainTextEdit()
        self.text_edit.setReadOnly(True)
        self.text_edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text_edit.setMaximumBlockCount(self.MAX_LINES)
        self.text_edit.setObjectName("Console")
        self.text_edit.setPlaceholderText("Messages appear here as SolarViewer works")
        self._highlighter = _Highlighter(self.text_edit.document())
        theme_manager.register_callback(lambda _theme: self._highlighter.rehighlight(), owner=self)
        layout.addWidget(self.text_edit, 1)

        log = app_logging.current_log()
        kept = QHBoxLayout()
        kept.setSpacing(SPACE_S)
        self.path_label = ElidedLabel(f"Also in {str(log).replace(str(Path.home()), '~', 1)}", "Hint")
        self.path_label.setToolTip(str(log))
        kept.addWidget(self.path_label, 1)
        self.folder_button = link_button(
            "Show folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(log.parent))), flush=True
        )
        self.folder_button.setToolTip("The log files, to send with a report: those of earlier days and of the tools too")
        kept.addWidget(self.folder_button)
        layout.addLayout(kept)

        self.btn_clear = QPushButton("Clear")
        self.btn_clear.setToolTip("Empty this window; the log file keeps everything")
        self.btn_clear.clicked.connect(self.clear_logs)
        self.btn_copy = QPushButton("Copy all")
        self.btn_copy.setToolTip("Put everything shown here on the clipboard, for a report")
        self.btn_copy.clicked.connect(self.copy_logs)
        self.btn_close = QPushButton("Close")
        self.btn_close.setToolTip("Close this window; it goes on listening")
        self.btn_close.clicked.connect(self.close)
        self.auto_scroll_switch = Switch("Auto-scroll")
        self.auto_scroll_switch.setChecked(True)
        self.auto_scroll_switch.setToolTip(
            "Keep the latest message in view (scrolling up turns it off, scrolling to the end on)"
        )
        self.auto_scroll_switch.toggled.connect(self._follow)
        self.text_edit.verticalScrollBar().actionTriggered.connect(self._scrolled_by_hand)

        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        for button in (self.btn_clear, self.btn_copy, self.btn_close, self.folder_button):
            button.setAutoDefault(False)  # (Enter emptied the window)
        foot_buttons(self.btn_clear, self.btn_copy, self.btn_close)
        row.addWidget(self.btn_clear)
        row.addWidget(self.btn_copy)
        row.addSpacing(SPACE_S)
        row.addWidget(self.auto_scroll_switch)
        row.addStretch()
        row.addWidget(self.btn_close)
        layout.addLayout(row)
        set_hand_cursor(self)

        # From here on everything written goes to the window as well
        self.log_signal = LogSignal()
        self.log_signal.text_written.connect(self.append_text)
        self.stdout_orig = sys.stdout
        self.stderr_orig = sys.stderr
        sys.stdout = StreamRedirector(self.stdout_orig, self.log_signal)
        sys.stderr = StreamRedirector(self.stderr_orig, self.log_signal)

    def append_text(self, text):
        """``text`` at the end, as a terminal shows it: what follows a
        carriage return (a progress bar's next state) replaces the line."""
        if len(text) > 1000000:
            text = text[:1000000] + "\n… (cut here: the log file has all of it)\n"
        cursor = QTextCursor(self.text_edit.document())
        cursor.beginEditBlock()
        cursor.movePosition(QTextCursor.End)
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
                    part = self._time_in_front() + part
                cursor.insertText(part)
        cursor.endEditBlock()
        self._follow()

    def _time_in_front(self):
        now = time.strftime(_TIME)
        new, self._time = now != self._time, now
        return now if new else _NO_TIME

    def _follow(self):
        """The latest message in view, if that is wanted."""
        if self.auto_scroll_switch.isChecked():
            bar = self.text_edit.verticalScrollBar()
            bar.setValue(bar.maximum())

    def _scrolled_by_hand(self):
        """Reading further up is not disturbed by what comes."""
        bar = self.text_edit.verticalScrollBar()
        self.auto_scroll_switch.setChecked(bar.sliderPosition() >= bar.maximum())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._follow()

    def clear_logs(self):
        self.text_edit.clear()
        self._time = ""
        self._rewrite = False

    def copy_logs(self):
        QApplication.clipboard().setText(self.text_edit.toPlainText())
        self.btn_copy.setText("Copied")
        QTimer.singleShot(1500, self._copied)  # (a lambda would be called after the window is gone, too)

    def _copied(self):
        self.btn_copy.setText("Copy all")
