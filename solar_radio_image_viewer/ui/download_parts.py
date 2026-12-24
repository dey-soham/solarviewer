"""Pieces both downloader windows (ui.download_window) are made of: the small
widgets, the files timeline, the wrapping log, questions asked in the
background, and the labelled wait for their first import. :func:`abandon` also
serves the solar events viewer."""

import importlib
import os
import re
import sys
import threading

from PyQt5.QtCore import QEvent, QObject, Qt, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QFont, QPainter, QTextBlockFormat, QTextCharFormat, QTextCursor
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QToolTip,
    QWidget,
)

from .background import Cancelled, run_in_thread
from .styles import theme_manager
from .widgets import segmented

LOG_LINES_SHOWN = 500  # the full log is in the log file

_abandoned = set()  # QThreads left to end by themselves


def abandon(worker):
    """Stop listening to the QThread ``worker``, tell it to stop if it can be
    told, and leave it to end by itself. Its network call may take a minute,
    too long to hold the window up for; it is kept here till then, as
    destroying a running QThread takes the application down."""
    try:
        worker.disconnect()
    except TypeError:  # nothing was connected
        pass
    if hasattr(worker, "cancel"):
        worker.cancel()
    if worker.isRunning():
        _abandoned.add(worker)
        worker.finished.connect(lambda: _abandoned.discard(worker))
        if worker.isFinished():  # before that was connected
            _abandoned.discard(worker)


def abandoned(kind):
    """How many threads of ``kind`` are still on their way out."""
    return sum(isinstance(worker, kind) for worker in list(_abandoned))


class _Answer(QObject):
    """Carries a background question's answer to the GUI thread, unless it is
    ``stopped``: nobody waits for it any more, or the application quits."""

    ready = pyqtSignal(object, object)  # key, answer

    def __init__(self):
        super().__init__()
        self.stopped = False
        QApplication.instance().aboutToQuit.connect(self.stop)

    @pyqtSlot()
    def stop(self):
        self.stopped = True


def ask_in_background(key, question, slot):
    """Run ``question()`` in a daemon thread and call ``slot(key, answer)``
    in the GUI thread (the exception as the answer when it raised). Nothing
    is tied to the window: it can close while the archive is slow to answer.
    Returns a handle whose ``stopped`` flag drops the answer."""
    carrier = _Answer()
    carrier.ready.connect(slot)

    def run():
        try:
            answer = question()
        except Exception as e:
            answer = e
        if not carrier.stopped:
            try:
                carrier.ready.emit(key, answer)
            except RuntimeError:  # the window has gone
                pass

    threading.Thread(target=run, daemon=True).start()
    return carrier


def _import_quietly(names):
    """Import ``names`` ahead of the module that needs them, which reports
    anything missing."""
    for name in names:
        try:
            importlib.import_module(name)
        except Exception:
            pass


def load_downloader(parent, label, libraries, module):
    """The window module ``module`` of a downloader, imported on first use;
    None if the user cancelled. The ``libraries`` it needs, free of Qt, are
    imported first in a thread, the window drawing and ``label`` showing: that
    is seconds of work. The module itself imports Qt, so it stays on this
    thread."""
    if module not in sys.modules:
        try:
            run_in_thread(parent, label, _import_quietly, libraries)
        except Cancelled:
            if hasattr(parent, "statusBar"):
                parent.statusBar().showMessage("Cancelled", 5000)
            return None
    return importlib.import_module(module)


def _monospace(widget):
    font = QFont(widget.font())
    font.setFamily("monospace")
    font.setStyleHint(QFont.Monospace)
    widget.setFont(font)
    return widget


def _label(text="", role=None, mono=False):
    label = QLabel(text)
    if role:
        label.setObjectName(role)
    if mono:
        _monospace(label)
    return label


def _segments(labels):
    """Checkable buttons for ``labels`` in one segmented group on a filled
    track (the header look). Returns (group, buttons)."""
    buttons = []
    for text in labels:
        button = QPushButton(text)
        button.setCheckable(True)
        button.setAutoDefault(False)
        buttons.append(button)
    return segmented(buttons, role="HeaderSegmented"), buttons


def _switch(checked=True):
    switch = QCheckBox()
    switch.setObjectName("Switch")
    switch.setChecked(checked)
    return switch


def _size_text(mb):
    if mb is None:
        return "size varies"
    if mb >= 1024:
        return f"{mb / 1024:.1f} GB"
    if mb >= 1:
        return f"{mb:.0f} MB"
    return f"{max(mb * 1024, 1):.0f} KB"


def _duration_text(seconds):
    if seconds < 90:
        return f"{max(10, int(round(seconds / 10.0)) * 10)} s"
    minutes = seconds / 60.0
    if minutes < 90:
        return f"{int(round(minutes))} min"
    return f"{minutes / 60.0:.1f} h"


def _short_home(path):
    home = os.path.expanduser("~")
    if path == home or path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def _escape(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _muted(text, color):
    return f"<span style='color:{color}'>{_escape(text)}</span>"


class SteadyCombo(QComboBox):
    """A list called ``name`` that is as wide as its row gives it, whatever is
    in it: the form does not move with what is chosen, and a choice with no
    room for all of its text ends in "…"."""

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setAccessibleName(name)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(12)

    def shown_text(self):
        """The choice as it is written, and the option it is drawn with."""
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        room = self.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self).width() - 2
        if not option.currentIcon.isNull():
            room -= option.iconSize.width() + 4  # (as the style puts them)
        option.currentText = self.fontMetrics().elidedText(option.currentText, Qt.ElideRight, room)
        return option.currentText, option

    def paintEvent(self, event):
        _text, option = self.shown_text()
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        painter.drawControl(QStyle.CE_ComboBoxLabel, option)
        painter.end()


class Timeline(QWidget):
    """One pill per expected file across the window, a solid bar when there
    are too many to tell apart; once the archive has answered, a tick
    where each file it holds falls (gaps show), its time in its tooltip."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.count = 0
        self.positions = None
        self.names = []
        self.setFixedHeight(12)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_count(self, count):
        self.count = count or 0
        self.positions = None
        self.update()

    def set_positions(self, positions, names=()):
        """Ticks at ``positions``, fractions (0 to 1) of the window, each
        with its name."""
        self.positions = [min(max(p, 0.0), 1.0) for p in positions]
        self.names = list(names)
        self.count = len(self.positions)
        self.update()

    def name_at(self, x):
        """The name of the tick nearest ``x`` pixels, None away from any."""
        if not self.positions or not self.names:
            return None
        middles = [self._left_of(p) + 2 for p in self.positions]
        nearest = min(range(self.count), key=lambda i: abs(middles[i] - x))
        return self.names[nearest] if abs(middles[nearest] - x) <= 8 else None

    def _left_of(self, position):
        """Where a tick, 4 px wide, begins: whole at both ends of the window."""
        return 1 + int(round(position * (self.width() - 6)))

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            QToolTip.showText(event.globalPos(), self.name_at(event.pos().x()) or "", self)
            return True
        return super().event(event)

    def paintEvent(self, event):
        if not self.count:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme_manager.palette["highlight_deep"]))
        width, y, h, gap = self.width(), 3, 6, 3
        if self.positions is not None:
            for p in self.positions:
                painter.drawRoundedRect(self._left_of(p), y, 4, h, 2, 2)
        elif self.count * (gap + 4) > width:  # too many to tell apart: one bar
            painter.drawRoundedRect(0, y, width, h, 3, 3)
        else:
            pill = (width - gap * (self.count - 1)) / float(self.count)
            for i in range(self.count):
                x = int(round(i * (pill + gap)))
                painter.drawRoundedRect(x, y, int(round(pill)), h, 3, 3)
        painter.end()


def render_log(view, lines):
    """Show ``lines`` (time, message, status) in the QuietLog ``view``, the
    newest first."""
    view.clear()
    cursor = QTextCursor(view.document())
    cursor.beginEditBlock()
    for i, line in enumerate(lines[:LOG_LINES_SHOWN]):
        if i:
            cursor.insertBlock()
        _write_log_line(view, cursor, line)
    cursor.endEditBlock()
    view.moveCursor(QTextCursor.Start)


def add_log_line(view, line):
    """Put ``line`` on top of the QuietLog ``view``, of which the oldest line
    goes when there are more than LOG_LINES_SHOWN. Older lines that are being
    read stay in place."""
    document, bar = view.document(), view.verticalScrollBar()
    read, height = bar.value(), document.size().height()
    cursor = QTextCursor(document)
    cursor.beginEditBlock()
    if not document.isEmpty():
        cursor.insertBlock()
        cursor.movePosition(QTextCursor.Start)
    _write_log_line(view, cursor, line)
    cursor.endEditBlock()
    bar.setValue(read + round(document.size().height() - height) if read else 0)
    if document.blockCount() > LOG_LINES_SHOWN:
        cursor.movePosition(QTextCursor.End)
        cursor.select(QTextCursor.BlockUnderCursor)
        cursor.removeSelectedText()


def _write_log_line(view, cursor, line):
    """Write ``line`` (time, message, status) in the block ``cursor`` is in.
    A long one wraps under its message (a hanging indent past the time), and
    file names may break after _ . - and /, so nothing is cut off."""
    stamp, message, status = line
    palette = theme_manager.palette
    muted, plain = QTextCharFormat(), QTextCharFormat()
    muted.setForeground(QColor(palette["text_secondary"]))
    plain.setForeground(QColor(palette["text_strong"]))
    indent = view.fontMetrics().horizontalAdvance("00:00  ")
    block = QTextBlockFormat()
    block.setLeftMargin(indent)
    block.setTextIndent(-indent)
    block.setBottomMargin(2)
    cursor.setBlockFormat(block)
    cursor.insertText(stamp + "  ", muted)
    cursor.insertText(re.sub(r"([_./-])", "\\1\u200b", str(message)), plain)
    if status:
        cursor.insertText("  " + status, muted)
