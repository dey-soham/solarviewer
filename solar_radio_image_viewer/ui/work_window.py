"""
The frame of a window that works on one thing. Every window that writes files,
gets data or shows a plot of its own has the same four parts, so that somebody
who knows one of them knows them all:

    +--------------------------------------------------------------+
    | 59 images · 110.74 MHz · 13:22:08 to 13:29:59   Change…      |  head
    |                                          |  Speed   [10 fps] |
    |          the result: a preview,          |  Title   [      ] |  at most
    |          a plot, a table, or             |  ...              |  seven rows
    |          "You will get" in words         |  > Size    1080p  |  then blocks,
    |                                          |  > Labels  all    |  closed
    | 59 frames, about 6 s, 1080 x 1080          Cancel  Save video |  foot
    +--------------------------------------------------------------+

``WorkWindow`` is that frame, to be filled::

    class SaveVideo(WorkWindow):
        def __init__(self, parent, images):
            super().__init__(parent, "Save video", "Save video…", remembers="video")
            self.set_subject("59 images · 110.74 MHz · 13:22:08 to 13:29:59", self._choose_images)
            self.set_result(self.preview)             # any widget, or a YouWillGet
            self.add_row("Speed", self.speed_combo)   # what most people set, seven rows at most
            block = self.add_block("Frame rate and size", "rate", says="10 fps, 1080p")
            block.add_row("Frames", self.fps_spin)    # what few people set
            self.will("59 frames, about 6 s, 1080 × 1080 pixels")

        def go(self):                                 # the main button, and Enter
            self.start_job("Saving the video", self.worker.stop)

- Say what is going to happen with ``will()`` whenever a setting changes, and
  what a closed block holds with its ``set_aside()``, in a few words.
  ``cannot(why)`` greys the main button and says in the same place what is missing.
- While it works: ``start_job(text, stop)``, ``progress(done, total)`` and
  ``job_says(text)``. The settings are locked meanwhile, and Stop stands where
  the main button was. Then one of three: ``finish("Video saved", path,
  next=("Play it", self.play))``, after which the accent is on what comes next;
  ``fail(text, link)``, a banner with the way out; or ``stopped(text)``.
- What is wrong with a setting is said in ``self.banner``, a ui.messages.Banner,
  and what the program works out for itself over the result (ui.activity finds
  it by itself, given a widget of the window).
- Esc, Ctrl+W and the window's own X leave it. While a job goes on they ask
  first, and where ``would_be_lost()`` says that something would be lost.
- It opens as large as ``size`` says, at most OPENS_AT and no larger than the
  screen has room for, and the next time as it was left (``remembers`` is the
  name for that, and for which blocks were open).

There is no title in it (the window's own says it), no tab and no third level:
what does not fit in seven rows and a few blocks belongs in another window.

``WorkSides`` is a window with a choice at the left of its head ("Solar
images | Dynamic spectra"), and under it a ``WorkSide`` for each: all of the above but
the head, with a foot and a job of its own.

``ViewWindow`` is the form for a viewer, which makes nothing: ``set_subject()``
says what is open in it, after what chooses that (``head.add_lead()``: a day and
its arrows), ``add_step()`` puts its next steps at the right of the same line,
``set_view()`` fills the rest, and there is no foot. Ctrl+W closes it.
"""

from PyQt5.QtCore import QElapsedTimer, QEvent, QSettings, QSize, Qt
from PyQt5.QtGui import QIcon, QKeySequence
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMainWindow,
    QPushButton,
    QShortcut,
    QSizePolicy,
    QSpacerItem,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..utils.saved_settings import saved
from .controls import Section
from .errors import ask
from .geometry import fit_to_screen
from .icons import IconLabel, set_icon
from .messages import Banner, JobLine, job_bar
from .saving import show_in_folder, told_path
from .styles import CONTROL_HEIGHT, SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SPACE_XS
from .status_line import StatusLine
from .tab_order import ReadingOrder
from .widgets import ElidedLabel, NameLabel, ScrollPage, as_typed, link_button, segmented

OPENS_AT = QSize(1200, 760)  # the largest it opens
LEAST = QSize(720, 440)
COLUMN = 320  # the settings, in pixels
NAMES = 88  # and of these their names, at least
HEAD, FOOT = 48, 52
LEAST_PATH = 60  # px: less of the path of what was made says nothing


def set_role(button, role):
    """``button`` has ``role`` ("PrimaryButton") from now on."""
    if button.objectName() != role:
        button.setObjectName(role)
        button.style().unpolish(button)
        button.style().polish(button)


class Rows(QGridLayout):
    """Settings one under the other, each after its name, all fields in line."""

    def __init__(self):
        super().__init__()
        self.setContentsMargins(0, 0, 0, 0)
        self.setHorizontalSpacing(SPACE_M)
        self.setVerticalSpacing(SPACE_S)
        self.setColumnMinimumWidth(0, NAMES)
        self.setColumnStretch(1, 1)

    def add(self, name, field, wide=False, note=None):
        """``field`` (a widget or a layout) after its ``name``, or, if it is as
        ``wide`` as all the rows, under it. ``note`` is a line of small text under
        the field, about it. Returns the name's label."""
        label, row = NameLabel(name), self.rowCount()
        label.rows, label.over = self, None  # (whose it is: to look for it among all that is in a window takes milliseconds)
        only_words = isinstance(field, QLabel) and not wide
        about = only_words and not name  # (words about the rows over them, as near to those as they are to each other)
        label.least = 0 if about else CONTROL_HEIGHT
        if only_words and not about:  # (which may be several lines: the name stands beside the first)
            _as_in_a_field(label)
            _as_in_a_field(field)
        if note is not None:
            label.setMinimumHeight(CONTROL_HEIGHT)  # (it stands beside the field, not between that and the note)
            label.setBuddy(field)
            self.addWidget(label, row, 0, Qt.AlignTop)
            self.addWidget(_with_note(field, note, self.parentWidget()), row, 1)
            return label
        if wide:
            both = QVBoxLayout()
            both.setSpacing(SPACE_XS)  # (a name is nearer to its own field than to the one above)
            self.addLayout(both, row, 0, 1, 2)
            both.addWidget(label)
            (both.addLayout if isinstance(field, QLayout) else both.addWidget)(field)
            label.over = field
        else:
            self.addWidget(label, row, 0, Qt.AlignTop if only_words else Qt.Alignment())
            self.setRowMinimumHeight(row, label.least)
            (self.addLayout if isinstance(field, QLayout) else self.addWidget)(field, row, 1)
        if not isinstance(field, QLayout):
            label.setBuddy(field)
        return label

    def show_row(self, label, shown):
        """The row that ``label`` names, a widget in one line or under its name,
        is there only while ``shown``: what it sets has a meaning."""
        if label.over is not None:
            for widget in (label, label.over):
                widget.setVisible(shown)
            return
        row = self.getItemPosition(self.indexOf(label))[0]
        for widget in (label, self.itemAtPosition(row, 1).widget()):
            widget.setVisible(shown)
        self.setRowMinimumHeight(row, label.least if shown else 0)


def _as_in_a_field(words):
    """The label ``words`` has as much over and under it as what is in a field."""
    words.ensurePolished()  # (before that it has another font)
    spare = CONTROL_HEIGHT - words.fontMetrics().height()
    words.setContentsMargins(0, spare // 2, 0, spare - spare // 2)


def _with_note(field, note, parent):
    both = QWidget(parent)
    column = QVBoxLayout(both)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(SPACE_XS)
    column.addWidget(field)
    column.addWidget(note)
    return both


class Block(Section):
    """Settings under a heading, closed until somebody opens it, which ``says``
    beside its title what is set in it."""

    def __init__(self, title, says, fold, parent=None):
        said = ElidedLabel(says, role="Caption", mode=Qt.ElideRight)
        said.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        said.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        super().__init__(title, action=said, fold=fold, parent=parent)
        self.aside = said
        self._rows = None

    def set_aside(self, text):
        self.aside.setFullText(text)

    def add_row(self, name, field, wide=False, note=None):
        """As WorkWindow.add_row, in this block."""
        if self._rows is None:
            self._rows = Rows()
            self.body.addLayout(self._rows)
        return self._rows.add(name, field, wide, note)

    def show_row(self, label, shown):
        """As WorkWindow.show_row, in this block."""
        self._rows.show_row(label, shown)


class WindowHead(QFrame):
    """The first line of a window: at the left what it works on, or what is
    open in it, and what changes that; at the right its next steps."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("WindowHead")
        self.setFixedHeight(HEAD)
        self.subject = ElidedLabel(role="Strong")
        self.subject.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.change_button = link_button("Change…", self._change)
        self.change_button.hide()
        self._changes = None
        self._icons = []  # of the steps: (the button, set_icon's name, its ink)
        self._spare = ()
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(SPACE_L, 0, SPACE_L, 0)
        self._row.setSpacing(SPACE_S)
        self._row.addWidget(self.subject)
        self._row.addWidget(self.change_button)
        self._row.addStretch(1)

    def set_subject(self, text, change=None, verb="Change…"):
        """What the window works on, in one line; ``change()`` is what the
        link after it does."""
        self.subject.setFullText(text)
        self._changes = change
        self.change_button.setText(verb)
        self.change_button.setVisible(change is not None)

    def add_lead(self, widget):
        """``widget`` before the subject, after any other: what chooses it."""
        self._row.insertWidget(self._row.indexOf(self.subject), widget)
        return widget

    def add_step(self, step, slot=None, icon=None, main=False):
        """A next step at the right end: a widget, or the words of a button
        that does ``slot``, with an ``icon`` where there is room for it; ``main``
        for the one that most people came for. Returns it."""
        if isinstance(step, str):
            button = QPushButton(step)
            button.setObjectName("PrimaryButton" if main else "")
            button.setAutoDefault(False)
            button.clicked.connect(lambda: slot())
            if icon is not None:
                ink = "on_accent" if main else "text_2"
                set_icon(button, icon, ink=ink)
                self._icons.append((button, icon, ink))
            step = button
        self._row.addWidget(step)
        return step

    def spare(self, *widgets):
        """These are not shown while there is no room for all that stands here: what they do
        can be done in another way, and the subject is to be read."""
        self._spare = widgets

    def event(self, event):
        done = super().event(event)
        if event.type() in (QEvent.Resize, QEvent.LayoutRequest):
            self._make_room()
        return done

    def _make_room(self):
        """The subject is to be read: where there is no room for all, the icons of the
        steps go first, and then what can be spared."""
        bare = any(button.icon().isNull() for button, *_ in self._icons)
        hidden = [widget for widget in self._spare if widget.isHidden()]
        # (Qt gives an icon 4 pixels beside its own)
        icons = sum(button.iconSize().width() + 4 for button, *_ in self._icons if not button.isHidden())
        spared = sum(widget.sizeHint().width() + widget.parentWidget().layout().spacing() for widget in hidden)
        whole = self.sizeHint().width() + (icons if bare else 0) + spared
        with_icons = whole <= self.width()
        with_all = whole - (0 if with_icons else icons) <= self.width()
        if with_icons == bare:
            for button, name, ink in self._icons:
                set_icon(button, name, ink=ink) if with_icons else button.setIcon(QIcon())
        if self._spare and with_all == bool(hidden):
            for widget in self._spare:
                widget.setVisible(with_all)
                widget.parentWidget().updateGeometry()
            self._row.activate()  # (at once: else one sees the subject cut short first)

    def _change(self):
        self._changes()


class YouWillGet(QFrame):
    """The result in words, for what has no preview: ``say(*lines)``, each
    (what, a note on it), such as ("59 frames", "one for each image")."""

    def __init__(self, heading="You will get", parent=None):
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, SPACE_XL)
        column.setSpacing(SPACE_L)
        self.heading = QLabel(heading)
        self.heading.setObjectName("Heading")
        column.addWidget(self.heading)
        self._lines = QVBoxLayout()
        self._lines.setSpacing(SPACE_M)
        column.addLayout(self._lines)
        column.addStretch()

    def say(self, *lines):
        while self._lines.count():
            self._lines.takeAt(0).widget().deleteLater()
        for what, note in lines:
            line = QWidget(self)
            pair = QVBoxLayout(line)
            pair.setContentsMargins(0, 0, 0, 0)
            pair.setSpacing(SPACE_XS // 2)
            for text, role in ((what, "Strong"), (note, "SecondaryText")):
                label = QLabel(text, line)  # (shown before it is there, it would be a window for a moment)
                label.setObjectName(role)
                label.setTextFormat(Qt.PlainText)
                label.setWordWrap(True)
                label.setVisible(bool(text))
                pair.addWidget(label)
            self._lines.addWidget(line)


class _Done(QWidget):
    """What came of a job, where that is, and the way there. Without room for all of
    it the path gives way first."""

    def __init__(self):
        super().__init__()
        self.path = ""
        self.setMinimumWidth(1)  # (it gives way before the buttons do)
        self.said = ElidedLabel(role="Strong")
        self.where = ElidedLabel(role="Label", mode="path")
        for label in (self.said, self.where):
            label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.folder_link = link_button("Show in folder", lambda: show_in_folder(self.path))
        self.close_line = QToolButton()
        self.close_line.setObjectName("RowButton")
        self.close_line.setFixedSize(24, 24)
        self.close_line.setToolTip("Close this line")
        self.close_line.setAccessibleName("Close this line")
        set_icon(self.close_line, "x", 16)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_S)
        for widget in (IconLabel("circle-check", ink="success"), self.said, self.where, self.folder_link, self.close_line):
            row.addWidget(widget)
        row.addStretch(1)

    def say(self, text, path):
        self.path = path
        self.said.setFullText(text)
        self.where.setFullText(told_path(path))
        self.folder_link.setVisible(bool(path))
        self.folder_link.setToolTip(as_typed(path))
        self._fit()

    def _fit(self):
        for widget in (self.said, self.folder_link):
            widget.ensurePolished()  # (their fonts are the style sheet's)
        whole = min(self.said.sizeHint().width(), COLUMN)
        rest = 16 + whole + self.folder_link.sizeHint().width() + self.close_line.width() + 4 * SPACE_S
        shown = bool(self.path) and self.width() - rest >= LEAST_PATH
        self.where.setVisible(shown)
        self.said.setMinimumWidth(whole if shown else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class _Foot(QFrame):
    """The last line: what is going to happen, how far it is, or what came of
    it, and what to press."""

    def __init__(self, verb, leave):
        super().__init__()
        self.setObjectName("WorkFoot")
        self.setFixedHeight(FOOT)
        self.will = ElidedLabel(role="Label", mode=Qt.ElideRight)
        self.why = IconLabel("info", ink="text_3")  # before it, where it is what the main button waits for
        self._waits = False
        self._began = QElapsedTimer()  # since Stop has come
        self._began.start()
        self.bar = job_bar(self)  # (along its upper edge)
        self.job = JobLine(bar=self.bar)

        self.done = _Done()
        self.said, self.where = self.done.said, self.done.where
        self.folder_link, self.close_line = self.done.folder_link, self.done.close_line
        self.close_line.clicked.connect(self.ready)

        self._leave = leave
        self.cancel_button = QPushButton(leave)
        self.cancel_button.setObjectName("GhostButton")
        self.next_button = QPushButton()
        self.next_button.setObjectName("PrimaryButton")
        self.next_button.clicked.connect(self._go_on)
        self._deed = None
        self.main_button = QPushButton(verb)
        self.main_button.setObjectName("PrimaryButton")
        self.actions = []
        for button in (self.job.stop_button, self.cancel_button, self.next_button, self.main_button):
            button.setProperty("foot", "true")
            button.setAutoDefault(False)
            button.installEventFilter(self)

        self._enters = self.main_button  # what Enter presses
        self._leads = QWidget()  # what stands before what is said
        leads = QHBoxLayout(self._leads)
        leads.setContentsMargins(0, 0, SPACE_L, 0)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(SPACE_L, 0, SPACE_L, 0)
        self._row.setSpacing(SPACE_S)
        self._row.addWidget(self._leads)
        self._row.addWidget(self.why)
        for widget in (self.will, self.job, self.done):
            self._row.addWidget(widget, 1)
        self._before_buttons = QSpacerItem(SPACE_S, 0)
        self._row.addItem(self._before_buttons)
        self._buttons = QWidget()
        self._buttons.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)  # (their words stay whole)
        buttons = QHBoxLayout(self._buttons)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(SPACE_S)
        for button in (self.cancel_button, self.main_button, self.next_button):
            buttons.addWidget(button)
        self._row.addWidget(self._buttons)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.bar.setGeometry(0, 0, self.width(), self.bar.sizeHint().height())

    def eventFilter(self, button, event):
        """The second half of a double click presses nothing: what stands there by then may be
        another button, Stop or Close. (If the pointer has moved meanwhile, it is a press like
        any other: Stop takes none so soon.)"""
        kind = event.type()
        if kind == QEvent.MouseButtonPress and button is self.job.stop_button:
            return self._began.elapsed() < QApplication.doubleClickInterval()
        return kind == QEvent.MouseButtonDblClick or super().eventFilter(button, event)

    def add_action(self, verb, slot):
        button = QPushButton(verb)
        button.setObjectName("GhostButton")  # (no louder than Cancel beside it)
        button.setProperty("foot", "true")
        button.setAutoDefault(False)
        button.clicked.connect(lambda: slot())
        row = self._buttons.layout()
        row.insertWidget(row.indexOf(self.cancel_button), button)
        self.actions.append(button)
        return button

    def add_lead(self, widget):
        """``widget`` at the left end, before what is said there, until the job
        is done: a switch ("Open when done")."""
        self._leads.layout().addWidget(widget)
        self._leads.show()

    def say(self, text, waits=False):
        """``text`` is what is going to happen, or what the main button ``waits`` for."""
        self.will.setFullText(text)
        self._waits = waits and bool(text)
        self.why.setVisible(self._waits and not self.will.isHidden())

    def take_enter(self):
        """Enter presses the main button, or what comes after it. (In a window
        with two sides that of the one that is seen.)"""
        if self.isVisibleTo(self.window()):
            self._enters.setDefault(False)  # (a dialog hears only of a change)
            self._enters.setDefault(True)

    def _show(self, line, *buttons):
        for each in (self.will, self.job, self.done):
            each.setVisible(each is line)
        self.why.setVisible(line is self.will and self._waits)
        self._leads.setVisible(line is not self.done and self._leads.layout().count() > 0)
        for button in (*self.actions, self.cancel_button, self.main_button, self.next_button):
            button.setVisible(button in buttons)
        self._buttons.setVisible(bool(buttons))
        self._before_buttons.changeSize(SPACE_S if buttons else 0, 0)  # (the last button ends where the settings do)
        self._row.invalidate()

    def _close_at_the_end(self, last):
        """The button in the accent stands at the right end: once nothing comes next,
        that is Close."""
        row = self._buttons.layout()
        if last != (row.indexOf(self.cancel_button) > row.indexOf(self.main_button)):
            row.removeWidget(self.cancel_button)
            row.insertWidget(row.indexOf(self.main_button) + int(last), self.cancel_button)

    def ready(self):
        self.cancel_button.setText(self._leave)
        self._close_at_the_end(False)
        set_role(self.cancel_button, "GhostButton")
        set_role(self.main_button, "PrimaryButton")
        self._show(self.will, *self.actions, self.cancel_button, self.main_button)
        self._enters = self.main_button
        self.take_enter()

    def at_work(self, text, stop):
        self.job.start(text, stop)
        self._began.start()
        self._show(self.job)

    def over(self):
        self.job.end()
        self.ready()

    def finished(self, text, path, go_on):
        self.job.end()
        self.done.say(text, path)
        name, self._deed = go_on or ("", None)
        self.next_button.setText(name)
        self.cancel_button.setText("Close")
        self._close_at_the_end(not go_on)
        set_role(self.main_button, "" if go_on else "GhostButton")
        set_role(self.cancel_button, "GhostButton" if go_on else "PrimaryButton")
        self._show(self.done, *self.actions, self.cancel_button, self.main_button, *([self.next_button] if go_on else []))
        self._enters = self.next_button if go_on else self.cancel_button
        self.take_enter()
        return self._enters

    def _go_on(self):
        self._deed()


def _under(rest, *banners):
    """``rest`` (a layout) under the ``banners``, with a space between them only
    while those say something."""
    column, above = QVBoxLayout(), QVBoxLayout()
    column.setSpacing(SPACE_M)
    above.setContentsMargins(SPACE_L, 0, SPACE_L, 0)
    above.setSpacing(SPACE_S)
    for banner in banners:
        above.addWidget(banner)
    column.addLayout(above)
    column.addLayout(rest, 1)
    return column


def layout_with_foot(window):
    """The layout of a ``window`` that only shows something, and the row of its foot. That is as
    the foot of those that work: the hand finds Close at one place."""
    whole, layout, foot = QVBoxLayout(window), QVBoxLayout(), QFrame()
    whole.setContentsMargins(0, 0, 0, 0)
    whole.setSpacing(0)
    layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, 0)
    layout.setSpacing(SPACE_M)
    foot.setObjectName("WorkFoot")
    foot.setFixedHeight(FOOT)
    row = QHBoxLayout(foot)
    row.setContentsMargins(SPACE_L, 0, SPACE_L, 0)
    row.setSpacing(SPACE_S)
    whole.addLayout(layout, 1)
    whole.addWidget(foot)
    return layout, row


def closes_with_its_key(window):
    """Ctrl+W closes ``window``, as it does a tab of the main one."""
    QShortcut(QKeySequence("Ctrl+W"), window, window.close)


class _KeepsItsSize:
    """Of a window: it opens as large as it was left, and its key closes it."""

    least = LEAST  # (that of one which stands beside the picture is smaller)

    def _open_as_left(self, name, size):
        closes_with_its_key(self)
        self._size_as_left(name, size, self.least)

    def _size_as_left(self, name, size, least):
        """As large as it was left under this ``name``, or ``size``: a window that has a part
        more at times has a size with it and one without."""
        self._size_key = f"windows/{name}"
        self.setMinimumSize(least)
        if self.isMaximized() or self.isFullScreen():
            return
        left = saved(self._size_key, QSize())
        size = left if left.isValid() else QSize(*size).boundedTo(OPENS_AT)
        fit_to_screen(self, size.width(), size.height())

    def hideEvent(self, event):
        super().hideEvent(event)
        if not (self.isMaximized() or self.isFullScreen()):
            QSettings("SolarViewer", "SolarViewer").setValue(self._size_key, self.size())


class _WorkParts:
    """All that is under the head: the banner, the result, the settings and the
    foot, and the job they are for."""

    def _furnish(self, whole, verb, remembers, leave="Cancel"):
        """Put the parts in ``whole``, a column with the head in it, if there is
        one. ``verb`` is that of the main button, which ``go()`` answers, and
        ``leave`` that of the button that closes the window."""
        self._remembers = remembers
        self.banner = Banner()
        self.result_area = QFrame()
        self.result_area.setObjectName("WorkResult")
        inside = QVBoxLayout(self.result_area)
        inside.setContentsMargins(0, 0, 0, 0)

        self.column = QWidget()
        self._blocks = QVBoxLayout(self.column)
        self._blocks.setContentsMargins(0, 0, SPACE_L, 0)  # (the scroll bar stands in the margin)
        self._blocks.setSpacing(SPACE_L)
        self._rows = Rows()
        self.rows = {}  # name -> (its label, its field)
        self.blocks = {}  # name -> its Section
        self._blocks.addLayout(self._rows)
        self._blocks.addStretch(1)
        self.settings = ScrollPage(self.column, fades=True, wide=COLUMN + SPACE_L)

        self.foot = _Foot(verb, leave)
        self.main_button, self.cancel_button = self.foot.main_button, self.foot.cancel_button
        self.main_button.clicked.connect(lambda: self.go())
        self.cancel_button.clicked.connect(lambda: self.window().reject())
        self._job = ""  # what goes on
        self._stop = None

        self._middle = middle = QHBoxLayout()
        middle.setContentsMargins(SPACE_L, 0, 0, SPACE_L)
        middle.setSpacing(SPACE_XL)
        middle.addWidget(self.result_area, 1)
        middle.addWidget(self.settings)
        whole.addLayout(_under(middle, self.banner), 1)
        whole.addWidget(self.foot)

    # ------------------------------------------------------------ to fill it
    def set_result(self, widget):
        """``widget`` is the result, in the large part at the left."""
        self.result_area.layout().addWidget(widget)

    def show_settings(self, shown):
        """The settings are there only while ``shown``: while there is nothing yet that
        the window could work on, there is nothing to set either."""
        self.settings.setVisible(shown)
        self._middle.setContentsMargins(SPACE_L, 0, 0 if shown else SPACE_L, SPACE_L)  # (their margin has the scroll bar)

    def show_result(self, shown):
        """The large part at the left is there only while ``shown``: without it the settings
        take all the room."""
        self.result_area.setVisible(shown)
        self.settings.set_wide(COLUMN + SPACE_L if shown else None)

    def add_row(self, name, field, wide=False, note=None):
        """One of the few things that most people set: ``field`` (a widget or
        a layout) after its ``name``, or, if it is as ``wide`` as the column,
        under it. ``note``, a label, says something about it under it. Returns the
        name's label."""
        label = self._rows.add(name, field, wide, note)
        self.rows[name] = label, field
        return label

    def show_row(self, label, shown):
        """The row that ``label`` names is there only while ``shown``: what it sets
        has a meaning."""
        label.rows.show_row(label, shown)

    def add_block(self, title, name, says=""):
        """A block of what few people set, closed until somebody opens it, and
        then as it was left. ``says`` is what is set in it, which stands beside
        its title: keep it so with ``set_aside()``. Returns the Block: fill it
        with ``add_row()``, or its ``body``, a layout."""
        block = self.blocks[name] = Block(title, says, f"{self._remembers}/{name}")
        self._blocks.insertWidget(self._blocks.count() - 1, block)
        self.settings.follow(block)
        return block

    def add_action(self, verb, slot):
        """Another thing to do with the result ("Copy"), in the foot. Returns
        its button."""
        return self.foot.add_action(verb, slot)

    def go(self):
        """What the main button does."""
        raise NotImplementedError

    # ------------------------------------------------------ what its foot says
    def will(self, text):
        """What is going to happen, in the foot: "59 frames, about 6 s"."""
        self._say(text)

    def _say(self, text, why_not=""):
        self.foot.say(text, bool(why_not))
        if why_not and self.focusWidget() is self.main_button:  # (Qt would give it to another control)
            self.setFocus()
        self.main_button.setEnabled(not why_not)
        self.main_button.setToolTip(why_not)
        if not self._job:
            self.foot.ready()
            if self.focusWidget() is self and not why_not:  # (it waited for this)
                self.main_button.setFocus()

    def cannot(self, why):
        """The main button waits, and the foot says ``why``: what is missing, or
        wrong, and what to do."""
        self._say(why, why)

    def start_job(self, text, stop=None):
        """``text`` ("Saving the video") is under way; ``stop()`` ends it, after
        which the window says ``stopped()``."""
        self._job, self._stop = text, stop
        self.banner.hide()
        self._lock(True)
        self.foot.at_work(text, stop)
        self.setFocus()  # (not on Stop: a second Enter would press it)

    def progress(self, done, total):
        """The job is at ``done`` of ``total``."""
        self.foot.job.progress(done, total)

    def job_says(self, text):
        """The job has come to ``text`` ("Adding the sound")."""
        self.foot.job.say(text)

    def _lock(self, locked):
        """What a job was asked stays as it is until it is over."""
        self.settings.setEnabled(not locked)

    def _job_over(self):
        self._job, self._stop = "", None
        self._lock(False)

    def _not_done(self):
        self._job_over()
        self.foot.over()
        self.main_button.setFocus()

    def finish(self, text, path="", next=None):
        """The job is done: ``text`` ("Video saved") stands in the foot until
        it is closed or a setting changes, with the ``path`` of what it made, if
        anything, and "Show in folder". The accent goes to ``next``, (a verb,
        what it does), or to Close."""
        self._job_over()
        self.foot.finished(text, path, next).setFocus()

    def fail(self, text, link=None, stays=False):
        """The job failed: ``text`` says what happened and what to do, ``link``
        is (a verb, what it does), and with ``stays`` that only shows something
        (as in Banner.say). What was set is as it was."""
        self._not_done()
        self.banner.say(text, "error", link, stays)

    def stopped(self, text="Stopped"):
        """The job has been stopped: ``text`` says what is left of it."""
        self._not_done()
        self.foot.say(text)

    # -------------------------------------------------------------- to leave it
    def work_to_stop(self):
        """What closing the window stops, for SolarViewer to ask about as it closes."""
        return f"{self._job} is still under way" if self._job else ""

    def stop_work(self):
        if self._stop is not None:
            self._stop()

    def activity_area(self):
        """Where ui.activity and ui.messages.toast say something."""
        return self.settings if self.result_area.isHidden() else self.result_area


class WorkWindow(_WorkParts, _KeepsItsSize, ReadingOrder, QDialog):
    """See the module. ``title`` is the window's, ``verb`` that of its main
    button, which ``go()`` answers, ``leave`` that of the button which closes it:
    "Close" where what is set is kept for the next time."""

    def __init__(self, parent, title, verb, remembers, size=(1080, 680), leave="Cancel"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.head = WindowHead()
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(self.head)
        self._furnish(whole, verb, remembers, leave)
        self.foot.ready()  # (in the dialog by now, which else does not know its default button)
        self._open_as_left(remembers, size)

    def set_subject(self, text, change=None, verb="Change…"):
        """What the window works on, in one line; ``change()`` is what "Change…"
        after it does."""
        self.head.set_subject(text, change, verb)

    def _lock(self, locked):
        super()._lock(locked)
        self.head.change_button.setEnabled(not locked)

    # -------------------------------------------------------------- to leave it
    def would_be_lost(self):
        """For a window in which something is made that is not kept anywhere:
        the question to ask before it closes, as ``ui.errors.ask`` takes it
        ("Throw the masks away?", what would be lost, "Throw them away",
        "Keep them"), or None."""
        return None

    def may_leave(self):
        """Whether the window may close, having asked if need be."""
        if self.work_to_stop():
            if not ask(self, "Stop and close?", f"{self.work_to_stop()}.", "Stop and close", "Keep it open"):
                return False
            self.stop_work()
            return True
        lost = self.would_be_lost()
        return lost is None or ask(self, *lost)

    def reject(self):
        """Esc, Cancel and the window's X."""
        if self.may_leave():
            super().reject()

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():
            # (as long as the button waits, none of the others has the keyboard)
            (self.main_button if self.main_button.isEnabled() else self).setFocus()


class WorkSide(_WorkParts, QWidget):
    """One side of a WorkSides: a WorkWindow without a head and a title. What is
    set on it is kept while the window is closed, which is why that is "Close"."""

    def __init__(self, verb, remembers):
        super().__init__()
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        self._furnish(whole, verb, remembers, leave="Close")

    def showEvent(self, event):
        super().showEvent(event)
        self.foot.take_enter()


class WorkSides(_KeepsItsSize, ReadingOrder, QDialog):
    """A window with a side for each of the ``choices`` at the left of its head.
    ``make_side(number)`` gives the WorkSide of one, or None if there is none to
    be had, when it is wanted for the first time."""

    def __init__(self, title, choices, remembers, parent=None, size=(1080, 680)):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.head = WindowHead()
        self.choice = self.head.add_lead(segmented(choices))
        self.choice.chosen.connect(self.show_side)
        self.sides = {}  # number -> its WorkSide, once it was wanted
        self._pages = QStackedWidget()
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(self.head)
        whole.addWidget(self._pages, 1)
        self._open_as_left(remembers, size)

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous() and self.side() is not None:
            self.side().main_button.setFocus()

    def make_side(self, number):
        raise NotImplementedError

    def side(self):
        """The one that is seen, None before the first."""
        return self._pages.currentWidget()

    def show_side(self, number):
        """Go over to the side ``number``. Returns it, or None where there is
        none to be had: then the one before stays."""
        side = self.sides.get(number)
        if side is None:
            side = self.make_side(number)
            if side is not None:
                self.sides[number] = side
                self._pages.addWidget(side)
                side.foot.ready()
        if side is not None:
            self._pages.setCurrentWidget(side)
        for shown, each in self.sides.items():
            if each is self.side():
                self.choice.choose(shown)
        return side

    def activity_area(self):
        """Where ui.activity and ui.messages.toast say something."""
        return self.side().result_area if self.side() is not None else self


class ViewWindow(_KeepsItsSize, ReadingOrder, QMainWindow):
    """A window that shows something of its own and makes nothing: a header with
    what is open in it and its next steps, and under it the ``view``."""

    def __init__(self, title, remembers, parent=None, size=(1200, 760)):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.head = WindowHead()
        self.head.setProperty("bar", "true")
        self.set_subject, self.add_step = self.head.set_subject, self.head.add_step
        # What there is to say of what the window shows, and what went wrong with something else in it
        self.banner, self.faults = Banner(), Banner()
        for banner in (self.banner, self.faults):
            banner.setProperty("under", "line")
        body = QWidget()
        whole = QVBoxLayout(body)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(self.head)
        self._place = QVBoxLayout()
        beneath = _under(self._place, self.banner, self.faults)
        beneath.setSpacing(0)  # (a view keeps away from what is over it by itself)
        whole.addLayout(beneath, 1)
        self.setCentralWidget(body)
        self.view = None
        self._open_as_left(remembers, size)

    def set_view(self, widget):
        """``widget`` fills the window under its header."""
        self.view = widget
        self._place.addWidget(widget)

    def add_status_line(self):
        """``status_line`` at the foot of the window, for what is under the pointer
        and what is said: its words begin where those of the header do."""
        self.status_line = StatusLine(sides=SPACE_L)
        self.setStatusBar(self.status_line)

    def activity_area(self):
        """Where ui.activity and ui.messages.toast say something."""
        return self.view or self
