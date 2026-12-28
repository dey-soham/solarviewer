"""Pieces that the two sides of "Get data" (ui.download_window) are made of: the
small widgets, the line of time with the images on it, the wrapping log, questions
asked in the background, and the labelled wait for their first import.
:func:`abandon` also serves the window Solar activity."""

import importlib
import os
import re
import sys
import threading
from bisect import bisect_left
from datetime import timedelta
from functools import partial

from PyQt5.QtCore import QEvent, QMimeData, QObject, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QFontMetricsF, QPainter, QPen, QTextBlockFormat, QTextCharFormat, QTextCursor
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QTextEdit,
    QToolButton,
    QWidget,
)

from .background import Cancelled, run_in_thread
from .icons import set_icon
from .item_delegates import KIND_ROLE, NOTE_ROLE
from .styles import FIELD_INSET, FONT_CAPTION, SPACE_S, SPACE_XS, text_font, theme_manager
from .timeline import EPOCH, Scale
from .widgets import LinkedLabel, elided_path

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
    ``stopped``: nobody waits for it any more, or the application quits.

    It is held in _on_their_way until the answer is there. What the answer is for
    may be a closure that names this, and once a window has closed nothing else
    holds the two: cleared as garbage with the answer still in the queue of events,
    they took the application down."""

    ready = pyqtSignal(object, object)  # key, answer
    _on_their_way = set()

    def __init__(self):
        super().__init__()
        self.stopped = False
        self._on_their_way.add(self)
        QApplication.instance().aboutToQuit.connect(self.stop)

    @pyqtSlot()
    def stop(self):
        self.stopped = True

    @pyqtSlot()
    def arrived(self):
        QTimer.singleShot(0, partial(self._on_their_way.discard, self))  # (not while Qt still delivers to it)


def ask_in_background(key, question, slot):
    """Run ``question()`` in a daemon thread and call ``slot(key, answer)``
    in the GUI thread (the exception as the answer when it raised). Nothing
    is tied to the window: it can close while the archive is slow to answer.
    Returns a handle whose ``stopped`` flag drops the answer."""
    carrier = _Answer()
    carrier.ready.connect(slot)
    carrier.ready.connect(carrier.arrived)

    def run():
        try:
            answer = question()
        except Exception as e:
            answer = e
        if carrier.stopped:
            carrier._on_their_way.discard(carrier)
            return
        try:
            carrier.ready.emit(key, answer)
        except RuntimeError:  # the application has gone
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


def role_label(text="", role=None):
    """A label that looks as the ``role`` (an object name of ui.styles) says."""
    label = QLabel(text)
    if role:
        label.setObjectName(role)
    return label


def size_text(mb):
    """How large ``mb`` megabytes are, in words; None: it is not known."""
    if mb is None:
        return "size varies"
    if mb >= 1024 ** 2:
        return f"{mb / 1024 ** 2:.1f} TB"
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
    hours = minutes / 60.0
    return f"{hours:.1f} h" if hours < 48 else f"{round(hours / 24)} days"


def _short_home(path):
    home = os.path.expanduser("~")
    if path == home or path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def escaped(text):
    """``text`` as it is, within rich text."""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def in_colour(text, color):
    """``text`` as it is, in this ``color``, within rich text."""
    return f"<span style='color:{color}'>{escaped(text)}</span>"


class SteadyCombo(QComboBox):
    """A list called ``name`` that is as wide as its row gives it, whatever is
    in it: the form does not move with what is chosen, and a choice with no
    room for all of its text ends in "…"."""

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setAccessibleName(name)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(12)

    def add(self, text, value=None, note="", tip="", icon=None):
        """A choice ``text`` that stands for ``value``; ``note`` is said of it, in
        small, in the open list alone."""
        self.addItem(text, value)
        for role, said in ((NOTE_ROLE, note), (Qt.ToolTipRole, tip), (Qt.DecorationRole, icon)):
            if said:
                self.setItemData(self.count() - 1, said, role)

    def add_heading(self, text):
        """``text`` over the choices that come next; not to be chosen itself."""
        self.addItem(text)
        row = self.model().item(self.count() - 1)
        row.setData("heading", KIND_ROLE)
        row.setFlags(Qt.NoItemFlags)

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


class LinkText(LinkedLabel):
    """Rich text that wraps. The Tab key passes it by when there are no links in it."""

    def __init__(self, role=""):
        super().__init__()
        self.setObjectName(role)
        self.setTextFormat(Qt.RichText)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
        self.setFocusPolicy(Qt.NoFocus)

    def setText(self, text):
        super().setText(text)
        self.setFocusPolicy(Qt.StrongFocus if "<a " in text else Qt.NoFocus)


class FolderField(QFrame):
    """The folder of a download: the one chosen, and what is added to it in
    a muted colour. Whole in its tooltip; where that does not fit, what lies
    between the two ends is left out first. A click chooses another, and so does
    the button at its end."""

    def __init__(self, choose, parent=None):
        super().__init__(parent)
        self.setObjectName("Field")
        self._choose = choose
        self._base = self._added = ""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(FIELD_INSET, 0, 1, 0)
        layout.setSpacing(SPACE_XS)
        self.label = QLabel()
        self.label.setTextFormat(Qt.RichText)
        self.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.label)
        self.button = QToolButton()
        self.button.setObjectName("RowButton")
        self.button.setFixedSize(24, 24)
        self.button.setToolTip("Choose another folder")
        self.button.setAccessibleName("Choose another folder")
        self.button.clicked.connect(lambda: self._choose())
        set_icon(self.button, "folder-open")
        layout.addWidget(self.button)
        self.setCursor(Qt.PointingHandCursor)

    def show_folder(self, base, added):
        self._base, self._added = base, added
        self.setToolTip(f"{base}{added}\nClick to choose another folder")
        self._write()

    def _write(self):
        metrics, room = self.label.fontMetrics(), max(0, self.label.width() - 2)
        base = _short_home(self._base)
        for added in (self._added, f"{os.sep}…{os.sep}{os.path.basename(self._added)}"):
            if metrics.horizontalAdvance(base + added) <= room:
                break
        else:
            shown = elided_path(metrics, base + self._added, room)
            added = self._added if self._added and shown.endswith(self._added) else ""
            base = shown[: len(shown) - len(added)]
        palette = theme_manager.palette
        # (as dim as the rest while the form is locked)
        muted = palette["text_3" if self.isEnabled() else "text_off"]
        self.label.setText(escaped(base) + in_colour(added, muted))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._write()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange:
            self._write()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self._choose()


class Timeline(QWidget):
    """Where in a stretch of time there are images: a tick for each, over the
    hours, so that gaps are seen. The time of the one under the pointer stands
    over it.

    ``set_range(start, end)`` is the stretch and ``set_times(times)`` the images
    in it, in order; till these are known ``expect(step)`` draws a faint one
    every ``step`` seconds. Where only the one of number ``taken`` will be got,
    another is picked with a click or the arrow keys, which ``picked`` sends.
    ``set_mark(when, name)`` names a moment ("your image")."""

    picked = pyqtSignal(int)
    WORDS, TICKS, HOURS = 18, 16, 24  # px: what is said over the ticks, these, and what is under them
    REACH = 8  # px: so near to a tick the pointer is on it

    def __init__(self, parent=None):
        super().__init__(parent)
        self.start = self.end = None
        self.times = None
        self.step = None
        self.taken = None
        self.mark = None  # (when, name)
        self._under = None  # the one the pointer is on
        self._drawn = None  # (what _ticks says, for this width)
        self.setMouseTracking(True)
        self.setFixedHeight(self.WORDS + self.TICKS + self.HOURS)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName("The images across the time")

    def set_range(self, start, end):
        self.start, self.end, self._drawn = start, end, None
        self.update()

    def set_times(self, times, taken=None):
        self._show(list(times), taken, None)

    def expect(self, step):
        self._show(None, None, step)

    def _show(self, times, taken, step):
        self.times, self.taken, self.step, self._under, self._drawn = times, taken, step, None, None
        self.setFocusPolicy(Qt.StrongFocus if taken is not None else Qt.NoFocus)
        said = f"{len(times)}, from {self._text(times[0])} to {self._text(times[-1])}" if times else ""
        self.setAccessibleDescription(said if taken is None else f"{self._text(times[taken])} is taken, of {said}")
        self.update()

    def set_mark(self, when, name=""):
        self.mark = (when, name) if when is not None else None
        self.update()

    # ------------------------------------------------------- where things are
    def x_of(self, when):
        """The middle of the tick of ``when``: whole at both ends."""
        share = (when - self.start).total_seconds() / max((self.end - self.start).total_seconds(), 1)
        return 1.5 + min(max(share, 0.0), 1.0) * (self.width() - 3)

    def number_at(self, x):
        """The image whose tick is nearest to ``x`` pixels, None away from any."""
        if not self.times:
            return None
        moment = self.start + (self.end - self.start) * ((x - 1.5) / max(self.width() - 3, 1))
        after = bisect_left(self.times, moment)
        near = [number for number in (after - 1, after) if 0 <= number < len(self.times)]
        nearest = min(near, key=lambda number: abs(self.x_of(self.times[number]) - x))
        return nearest if abs(self.x_of(self.times[nearest]) - x) <= self.REACH else None

    def _text(self, when):
        """The time of an image, with its day where there are several."""
        return f"{when:%H:%M:%S}" if self.start.date() == self.end.date() else f"{when.day} {when:%b %H:%M:%S}"

    # ---------------------------------------------------- the mouse and the keys
    def _point_at(self, x):
        under = self.number_at(x) if x is not None else None
        if under != self._under:
            self._under = under
            self.setCursor(Qt.PointingHandCursor if under is not None and self.taken is not None else Qt.ArrowCursor)
            self.update()

    def mouseMoveEvent(self, event):
        self._point_at(event.x())

    def leaveEvent(self, event):
        self._point_at(None)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        number = self.number_at(event.x())
        if event.button() == Qt.LeftButton and self.taken is not None and number is not None:
            self.picked.emit(number)

    def keyPressEvent(self, event):
        steps = {Qt.Key_Left: self.taken and self.taken - 1, Qt.Key_Right: self.taken is not None and self.taken + 1,
                 Qt.Key_Home: 0, Qt.Key_End: len(self.times or ()) - 1}
        if self.taken is None or not self.times or event.key() not in steps:
            super().keyPressEvent(event)
            return
        number = min(max(steps[event.key()], 0), len(self.times) - 1)
        if number != self.taken:
            self.picked.emit(number)

    # --------------------------------------------------------------- the drawing
    def _ticks(self):
        """([(left, width)] of the ticks, whether they are too many to be told
        apart): then these are the stretches with images all along, a gap being
        more than half an image's step longer than the usual one."""
        if self.times is None:
            number = int((self.end - self.start).total_seconds() // self.step) + 1 if self.step else 0
            if number * 4 > self.width():
                return [(0, self.width())], True
            return [(int(self.x_of(self.start + timedelta(seconds=self.step * at))) - 1, 3) for at in range(number)], False
        columns = sorted({int(self.x_of(when)) for when in self.times})
        if len(columns) * 4 <= self.width():
            wide = 3 if len(columns) * 6 <= self.width() else 2
            return [(x - wide // 2, wide) for x in columns], False
        steps = [after - before for before, after in zip(self.times, self.times[1:])]
        usual = sorted(steps)[len(steps) // 2]
        gaps = [number for number, step in enumerate(steps) if step > usual * 1.5]
        ends = [int(self.x_of(self.times[number])) for number in (0, *(each for gap in gaps for each in (gap, gap + 1)), -1)]
        return [(left, right + 1 - left) for left, right in zip(ends[::2], ends[1::2])], True

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._drawn = None

    def paintEvent(self, _event):
        if self.start is None:
            return
        palette = theme_manager.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(text_font(FONT_CAPTION))
        foot = self.WORDS + self.TICKS
        self._paint_hours(painter, palette, foot + SPACE_XS)
        if self._drawn is None:
            self._drawn = self._ticks()  # (kept: it is painted at every step of the pointer)
        ticks, band = self._drawn
        colour = QColor(palette["line" if self.times is None else "text_3" if self.taken is not None else "accent_text"])
        if band and self.times is not None:
            colour.setAlphaF(0.5)  # (as ticks beside one another look, without their shimmer)
        painter.setPen(Qt.NoPen)
        painter.setBrush(colour)
        for left, wide in ticks:
            painter.drawRect(QRectF(left, self.WORDS, wide, self.TICKS))
        if self.taken is not None and self.times:
            painter.setBrush(QColor(palette["accent_text"]))
            painter.drawRect(QRectF(int(self.x_of(self.times[self.taken])) - 2, self.WORDS - 2, 5, self.TICKS + 4))
        said = None
        if self._under is not None:
            x = self.x_of(self.times[self._under])
            painter.setBrush(QColor(palette["text"]))
            painter.drawRect(QRectF(int(x) - 1, self.WORDS - 2, 3, self.TICKS + 4))
            said = self._write(painter, palette["text"], x, self._text(self.times[self._under]))
        if self.mark is not None and self.start <= self.mark[0] <= self.end:
            x = self.x_of(self.mark[0])
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["text_2"]))
            painter.drawRect(QRectF(int(x), self.WORDS - 4, 1, self.TICKS + 4 + SPACE_XS))
            self._write(painter, palette["text_2"], x, self.mark[1], beside=said)
        painter.end()

    def _write(self, painter, colour, x, text, beside=None):
        """``text`` over ``x``, within the line; not where that would run into
        ``beside``. Returns where it is."""
        wide = QFontMetricsF(painter.font()).horizontalAdvance(text) + 2
        place = QRectF(min(max(x - wide / 2, 0), self.width() - wide), 0, wide, self.WORDS - 4)
        if beside is None or not place.adjusted(-SPACE_S, 0, SPACE_S, 0).intersects(beside):
            painter.setPen(QColor(colour))
            painter.drawText(place, Qt.AlignLeft | Qt.AlignVCenter, text)
        return place

    def _hours(self, metrics):
        """[(x, text, where the text begins, how wide it is)] under the ticks. That of
        the first or last is not over the edge, but beside its tick, and "" where it
        would run into the next one there."""
        ends = [(when - EPOCH).total_seconds() for when in (self.start, self.end)]
        out = []
        for x, text in Scale(2, self.width() - 3, ends).ticks():
            x, wide = x + 1.5, metrics.horizontalAdvance(text) + 2
            out.append([x, text, min(max(x - wide / 2, 0), self.width() - wide), wide])
        for one, inner in ((0, 1), (-1, -2)) if len(out) > 2 else ():
            left, right = sorted((out[one], out[inner]))
            if left[2] + left[3] + SPACE_S > right[2]:
                out[one][1] = ""
        return out

    def _paint_hours(self, painter, palette, y):
        painter.setPen(QPen(QColor(palette["line"]), 1))
        painter.drawLine(QPointF(0, y + 0.5), QPointF(self.width(), y + 0.5))
        for x, text, left, wide in self._hours(QFontMetricsF(painter.font())):
            painter.setPen(QPen(QColor(palette["edge"]), 1))
            painter.drawLine(QPointF(x, y + 0.5), QPointF(x, y + 4))
            painter.setPen(QColor(palette["text_3"]))
            painter.drawText(QRectF(left, y + 5, wide, self.HOURS - SPACE_XS - 5), Qt.AlignLeft | Qt.AlignVCenter, text)


class QuietText(QTextEdit):
    """Small text without a frame that asks for ``lines`` lines and takes
    what more room there is."""

    def __init__(self, lines, parent=None):
        super().__init__(parent)
        self._lines = lines
        self.setObjectName("QuietLog")
        self.setReadOnly(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setLineWrapMode(QTextEdit.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setUndoRedoEnabled(False)  # (or every line ever shown is kept)
        self.document().setDocumentMargin(0)  # (in line with what is above)

    def sizeHint(self):
        return QSize(100, int((self._lines + 0.5) * self.fontMetrics().lineSpacing()))

    minimumSizeHint = sizeHint

    def createMimeDataFromSelection(self):
        """A file's name that is copied is that of the file, without the marks
        where a line may break (_write_log_line)."""
        copied = QMimeData()
        copied.setText(self.textCursor().selection().toPlainText().replace("\u200b", ""))
        return copied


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
    muted.setForeground(QColor(palette["text_3"]))
    plain.setForeground(QColor(palette["text"]))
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
