"""
The keys of the main window belong to its picture.

Space plays, and R, B, H, ] and the others act on the image, whatever was used
last: a button, a switch, a slider, a tab of the inspector or an entry of a list
does what it does, and the picture has the keys again once the mouse has let go;
but a field that the click has opened, to be typed into, has them. The picture
has them after Enter in a field, too. What is typed into keeps them while one
types, so do lists and tables, which have a use for them, and words of which some
are selected, to be copied. Who came to a field with Tab stays there: the next Tab
goes on from it.

What is still being typed counts for whatever is asked for next, by a key, in a menu
or with the mouse: take_what_is_typed().
"""

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, Qt, QTimer
from PyQt5.QtGui import QKeySequence, QMouseEvent, QWindow
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)

from ..ui.command_palette import CommandPalette
from ..ui.widgets import PathEdit

# What has a use for the keys after a click on it
KEEPS = (QLineEdit, QAbstractSpinBox, QTextEdit, QPlainTextEdit, QAbstractItemView, CommandPalette)


def take_what_is_typed():
    """What is still being typed in a field counts, as if that was left, as Enter, Tab and
    most clicks do. The key of a command (Ctrl+S) does not, nor does a click on a button that
    leaves the keys where they are: what is saved then would be what it was before."""
    field = QApplication.focusWidget()
    if hasattr(field, "end_typing"):  # (a text on the picture, where its field is)
        field.end_typing()
    elif isinstance(field, QAbstractSpinBox):
        field.interpretText()
    elif isinstance(field, QLineEdit) and field.isModified():
        field.editingFinished.emit()


def _is_selected(widget):
    """Whether some of the words of ``widget`` are selected."""
    return isinstance(widget, QLabel) and widget.hasSelectedText()


def _release_of(press):
    """The end of the click that began with ``press``, at the same place. (An image that was
    read again for what was typed takes a while: the wait window was before the button as the
    mouse let go, and Qt gives that to nobody. The button stayed down, and nothing was clicked.)"""
    return QMouseEvent(
        QEvent.MouseButtonRelease, press.localPos(), press.windowPos(), press.screenPos(),
        press.button(), Qt.NoButton, press.modifiers(),
    )


class KeysHome(QObject):
    """Gives the keys of ``window`` back to its picture. It looks at what happens
    only while something else in the window has them."""

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._looks = False
        self._popup = None  # what a click has opened: the keys are its own until it goes
        self._had = None  # what had the keys as the mouse let go
        self._pressed = False  # the mouse was pressed over a window: what is under it there hears of it next
        self._click = QTimer(self, singleShot=True, interval=0, timeout=self._clicked)  # until all that it does is done
        QApplication.instance().focusChanged.connect(self._follow)

    def _picture(self):
        """What has the keys of the image shown, None without one."""
        pane = self._window.tab_widget.currentWidget()
        if pane is None or not pane.canvas_shown():
            return None
        return pane.canvas.focusProxy() or pane.canvas  # (all images at a glance stand in for it)

    def _follow(self, _before, _now):
        if sip.isdeleted(self._window):
            return  # (what is in it goes before this does)
        picture, has = self._picture(), self._window.focusWidget()
        if has is not self._window.came_by_tab:
            self._window.came_by_tab = None  # (left since: who comes back with the mouse came with that)
        elif has is not None and self._click.isActive():  # (Qt went on to it, as the button clicked is gone or greyed)
            self.give_back()
            has = self._window.focusWidget()
        away = self._pressed or picture is not None and has is not None and has is not picture
        if away != self._looks:
            self._looks = away
            app = QApplication.instance()
            (app.installEventFilter if away else app.removeEventFilter)(self)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.MouseButtonPress:
            if isinstance(watched, QWindow):
                self._pressed = True
            elif isinstance(watched, QWidget):
                if self._is_elsewhere(watched):
                    take_what_is_typed()
                if self._pressed:
                    if QApplication.mouseButtons() == Qt.NoButton:
                        QApplication.postEvent(watched, _release_of(event))
                    self._pressed = False
                    self._follow(None, None)
        elif kind == QEvent.MouseButtonRelease:
            if isinstance(watched, QWidget) and self._is_ours(watched):
                self._let_go(watched)
        elif kind == QEvent.Hide and watched is self._popup:
            self._let_go(watched)
        elif kind == QEvent.ShortcutOverride and event.matches(QKeySequence.Copy) and _is_selected(watched):
            event.accept()  # (Ctrl+C copies these words: elsewhere it copies the picture)
            return True
        return False

    def _is_elsewhere(self, widget):
        """Whether ``widget`` is in the window but neither what has the keys nor a part
        of it (the arrows of a number), or what that is a part of."""
        has = self._window.focusWidget()
        return has is not None and widget.window() is self._window and not (
            widget is has or has.isAncestorOf(widget) or widget.isAncestorOf(has)
        )

    def _let_go(self, widget):
        """The mouse has let go of ``widget``: now the click does what it does. (A menu
        that goes as one of its entries is clicked is part of the same click.)"""
        if not self._click.isActive():
            has, whose = self._window.focusWidget(), widget.window().parentWidget()
            goes_on = whose is not None and has in (whose, whose.focusProxy())  # (with Paste or Select all, in its own menu)
            self._had = None if goes_on else has
            self._click.start()

    def _clicked(self):
        had, now = self._had, self._window.focusWidget()
        self._had = None
        if now is not had and (isinstance(now, KEEPS) or _is_selected(now)):
            self._popup = None  # (it was opened to be typed into, or one goes on with it)
        else:
            self.give_back()

    def _is_ours(self, widget):
        """Whether the keys go home after a click on ``widget``: a control of the
        window that has no use for them, or what has popped up over it."""
        window = widget.window()
        if window is not self._window:
            return window.windowType() == Qt.Popup
        while widget is not window:
            if isinstance(widget, KEEPS) or _is_selected(widget):
                return False
            widget = widget.parentWidget()
        return True

    def give_back(self):
        """The picture has the keys, now or once what is open over it has gone."""
        self._popup = QApplication.activePopupWidget()
        if self._popup is not None or QApplication.mouseButtons() != Qt.NoButton:
            return
        picture = self._picture()
        if picture is not None and not sip.isdeleted(picture):
            picture.setFocus(Qt.OtherFocusReason)

    def entered(self):
        """Enter was pressed in a field, which has taken it, unless what it says
        is wrong and has to be mended. (Where a path is entered the keys go with
        the image that it opens.)"""
        field = self._window.focusWidget()
        if field is self._window.came_by_tab or isinstance(field, PathEdit) or field.property("tone") == "error":
            return
        quiet = field.blockSignals(True)  # (left, it would say once more that it was edited, and all be drawn again)
        self.give_back()
        field.blockSignals(quiet)
