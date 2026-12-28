"""
The window of its own for one kind of file, such as calibration tables or logs:

    +--------------------------------------------------------------+
    | [/data/run_12/bandpass.bcal            v]      Save figure…  |  head
    |                                                              |
    |   the file, or a page that says what the window is for       |
    |                                                              |
    | what is under the pointer                 what has been done |  status line
    +--------------------------------------------------------------+

``FileViewer`` is that window. The path of what is open stands at the left of its
head, in an ``OpenField``: another one is typed or pasted over it, chosen with
the folder before it, or taken from those opened lately, at its end. Until there
is a file the page says what the window shows, and offers those files too. A
subclass fills it::

    class Tables(FileViewer):
        def __init__(self):
            super().__init__("Calibration tables", "caltables", "a calibration table", recent_files.TABLES)
            self.set_body(self.plots)
            self.offer(Small("table", "No table open", "A calibration table holds…", start))

        def choose(self):                 # the folder in the field, "Open…", Ctrl+O
            path = ...
            if path:
                self.openFile(path)

        def openFile(self, path):         # however it was chosen
            table = read(path)            # (and if that fails: self.could_not_open(path, why))
            self.show_opened(path)

``openFile`` can also leave the reading to a thread, and say what became of it
when that is known.
"""

import os

from PyQt5.QtCore import QEvent, QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QLineEdit, QMenu, QShortcut, QStackedWidget, QWidget

from .app_keys import show_keys_of
from .empty_canvas import SmallForm
from .icons import add_icon, icon
from .messages import say
from .open_image import path_from_text
from .recent_files import told_apart
from .status_line import StatusLine
from .styles import SPACE_XS
from .tab_order import ReadingOrder
from .widgets import PathEdit, as_typed
from .work_window import ViewWindow

RECENT = 12  # in the menu of the field, at most
WIDEST = 640  # pixels: a longer path is shortened in its middle


class OpenField(PathEdit):
    """The path of what is open, to have another one in its place. ``opened`` asks
    for a path that was entered, or is one of the ``recent`` (a RecentList),
    ``asked`` for a window to choose one in; ``left`` says that Esc put the path
    back that was there. ``what`` is what it opens, "a log file"."""

    opened = pyqtSignal(str)
    asked = pyqtSignal()
    left = pyqtSignal()

    def __init__(self, what, recent):
        super().__init__()
        self._recent = recent
        self.setPlaceholderText(f"The path of {what}")
        self.setAccessibleName(f"The path of {what}")
        self.setToolTip("Type or paste the path of another one, and press Enter")
        self.setMinimumWidth(200)
        self.setMaximumWidth(WIDEST)
        self.setAcceptDrops(False)  # (a file that is dropped here is for the window)
        browse = add_icon(self, "folder-open", "Open")
        browse.setToolTip(f"Open (Ctrl+O): choose {what}")
        browse.triggered.connect(self.asked)
        self._lately = self.addAction(icon("chevron-down", 14, "text_3"), QLineEdit.TrailingPosition)
        self._lately.setText("Opened lately")
        self._lately.setToolTip("Opened lately (Down)")
        self._lately.triggered.connect(self.show_recent)
        self._lately.setVisible(bool(recent))
        self.returnPressed.connect(self._enter)
        self.editingFinished.connect(self._leave)

    def setText(self, path):
        super().setText(path)
        self._lately.setVisible(bool(self._recent))

    def _enter(self):
        path = path_from_text(self.text())
        if path:
            self.opened.emit(path)

    def _leave(self):
        """A path that was begun, and not entered, gives way to that of what is
        shown. (One that was entered stays: it can be corrected. So does one that is
        being typed while another window is looked at.)"""
        if self.window().focusWidget() is not self:
            self.restore()

    def event(self, event):
        # (else the window would take the key, whose Esc is about what it shows)
        if event.type() == QEvent.ShortcutOverride and event.key() == Qt.Key_Escape:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.restore()
            self.left.emit()
        elif event.key() == Qt.Key_Down and self._lately.isVisible():
            self.show_recent()
        else:
            super().keyPressEvent(event)

    def recent_menu(self):
        """Those that were opened lately, but for the one that is shown."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)  # (the whole paths)
        paths = [path for path in self._recent.paths() if path != self._given][:RECENT]
        for path, (name, folder) in zip(paths, told_apart(paths)):
            text = f"{name} — {folder}" if folder else name
            text = menu.fontMetrics().elidedText(text, Qt.ElideMiddle, max(self.width() - 80, 240))
            action = menu.addAction(text.replace("&", "&&"))
            action.setToolTip(as_typed(path))
            action.triggered.connect(lambda _=False, path=path: self.opened.emit(path))
        if not paths:
            menu.addAction("No others opened lately").setEnabled(False)
        menu.addSeparator()
        clear = menu.addAction("Forget the recent files")
        clear.setToolTip("Only the list: the files stay")
        clear.triggered.connect(self._clear)
        return menu

    def show_recent(self):
        menu = self.recent_menu()
        menu.setMinimumWidth(self.width())
        menu.exec_(self.mapToGlobal(QPoint(0, self.height() + SPACE_XS)))
        menu.deleteLater()

    def _clear(self):
        self._recent.clear()
        self._lately.setVisible(False)


class EmptyPage(QWidget):
    """The page while there is nothing to show: an ``empty_canvas.Small`` in its
    middle, which says why, and what to do."""

    def __init__(self):
        super().__init__()
        self.form = SmallForm(self)
        self._offers = False

    def offer(self, small):
        self.form.offer(small)
        self._offers = True
        self.form.fit(self.size())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._offers:
            self.form.fit(event.size())


class FileViewer(ReadingOrder, ViewWindow):
    """See the module. ``title`` is that of the window while nothing is open,
    ``remembers`` the name its size is kept by, ``what`` one of the files it shows,
    in words, and ``recent`` the RecentList of them."""

    def __init__(self, title, remembers, what, recent, size=(1200, 760)):
        super().__init__(title, remembers, size=size)
        self.path = None  # of what is shown
        self._name, self._recent, self._small = title, recent, None
        self._with_file = []  # what is in the head only once something is shown
        self.open_field = OpenField(what, recent)
        self.open_field.opened.connect(self._open)
        self.open_field.asked.connect(self.choose)
        self.open_field.left.connect(self.give_keys_back)
        self.head.subject.hide()  # (the path says it)
        self.head.add_lead(self.open_field)
        self.head.layout().setStretchFactor(self.open_field, 100)
        self.status_line = StatusLine()
        self.setStatusBar(self.status_line)
        self.empty_page = EmptyPage()
        self.empty_page.form.pathRequested.connect(self._open)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.empty_page)
        self._blank = QWidget()  # while the file that the window was started with is read
        self.stack.addWidget(self._blank)
        self.set_view(self.stack)
        self.setAcceptDrops(True)
        for keys, slot in (("Ctrl+O", self.choose), ("Ctrl+Q", self.close)):
            QShortcut(QKeySequence(keys), self, lambda slot=slot: slot())

    # ------------------------------------------------------------ to fill it
    def set_body(self, widget):
        """``widget`` is the page once something is open."""
        self.body = widget
        self.stack.addWidget(widget)

    def add_file_step(self, *args, **kwargs):
        """As ``add_step``, there once something is shown."""
        step = self.add_step(*args, **kwargs)
        step.setVisible(self.path is not None)
        self._with_file.append(step)
        return step

    def offer(self, small):
        """What the page says while nothing is open, with those opened lately."""
        self._small = small
        if self.path is None:
            paths = self._recent.paths()
            others = [(path, f"{name} — {folder}" if folder else name) for path, (name, folder) in zip(paths, told_apart(paths))]
            self.empty_page.offer(small._replace(others=tuple(others), called="Opened lately"))

    def choose(self):
        """Ask for a file, and show it."""
        raise NotImplementedError

    def openFile(self, path):
        """Show ``path``."""
        raise NotImplementedError

    def show_keys(self):
        """The keys of this window, and the others after them (F1)."""
        show_keys_of(self)

    def give_keys_back(self):
        """The keys go to what is shown."""
        self.stack.currentWidget().setFocus()

    # ------------------------------------------------------ what became of it
    def _open(self, path):
        self.openFile(path)

    def open_first(self, path):
        """Show the ``path`` that the window is started with, once it is there
        itself: until then it does not say that nothing is open."""
        self.open_field.setText(path)
        self.stack.setCurrentWidget(self._blank)
        QTimer.singleShot(0, lambda: self.openFile(path))

    def showEvent(self, event):
        super().showEvent(event)
        if self.focusWidget() is None or self.focusWidget() is self.open_field:
            self.give_keys_back()  # (not to the path: whoever wants to type one clicks there)

    def show_opened(self, path):
        """``path`` is what the page shows from now on."""
        self.path = path
        self._recent.remember(path)
        self.banner.hide()
        self.faults.hide()
        self.say("")  # (what was said last, that it was stopped, was before this)
        self.setWindowTitle(f"{os.path.basename(path)} — {self._name}")
        keys_elsewhere = self.open_field.hasFocus() or self.stack.currentWidget() is not self.body
        self.open_field.setText(path)
        for step in self._with_file:
            step.show()
        self.stack.setCurrentWidget(self.body)
        if keys_elsewhere or self.focusWidget() is None:  # (else they stay, as in a search)
            self.give_keys_back()

    def could_not_open(self, path, why, gone=False):
        """Say ``why`` the file ``path`` is not shown; what was, still is. ``gone``:
        there is no such file, or none any more."""
        if gone:
            self._recent.forget(path)
            self.offer(self._small)
        if self.open_field.hasFocus():
            self.open_field.refuse()
        self.say("")
        self.banner.say(why, "error", ("Open another…", self.choose))
        self.nothing_opened()

    def nothing_opened(self):
        """The file that was asked for is not shown, whatever the reason: with none
        before it, the page says again what can be opened."""
        if self.path is None:
            self.stack.setCurrentWidget(self.empty_page)

    def say(self, text):
        say(self, text)

    # ------------------------------------------- a file dropped on the window
    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        """The first one of this computer opens."""
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            QTimer.singleShot(0, lambda: self._open(paths[0]))
