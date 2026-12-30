"""
The ring round the control that has the keys, and what Enter does there.

Tab and Shift+Tab go from control to control, and where they come to has to
be seen. What is typed into says it with the accent on its own edge
(ui/styles.py), some of our widgets in a way of their own (``marks_focus =
True``), and everything else, from a button to a plot, with this ring round
it. It comes with the keyboard and goes with a click: with the mouse, nobody
needs it. It stands in for the mark of Qt's style, a shade behind the words
of a button that is hardly to be seen, and that tool buttons, sliders and
lists do not have.

A button with the ring is the one Enter presses, as Space does. Qt gives
Enter to the main button of the window instead, whatever button has the keys:
Tab to Cancel and Enter had the settings applied, or the download begun.
"""

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, QRect, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QTabBar,
    QTextEdit,
    QToolButton,
)

from .controls import Segments
from .field_names import name_field
from .qt_exit import before_qt_exit
from .styles import SPACE_XS, TAB_APART

REACH = 4  # pixels from a control's edge to the ring's outer one: its line of two, and two free between them


def marks_itself(widget):
    """Whether ``widget`` shows that it has the keys without the ring."""
    if isinstance(widget, QAbstractItemView) and widget.window().windowType() == Qt.Popup:
        return True  # (a list that has dropped down: the row the keys are on has its ground)
    if isinstance(widget, (QTextEdit, QPlainTextEdit)):
        return not widget.isReadOnly()
    if isinstance(widget, QComboBox):  # (one that only drops down is a button)
        return widget.isEditable()
    return isinstance(widget, (QLineEdit, QAbstractSpinBox)) or getattr(widget, "marks_focus", False)


def part_with_keys(widget):
    """The part of ``widget`` the keys go to: a tab, or as much as is drawn
    of a control wider than its words; for the one that is chosen of a few,
    the track they are on, along which the arrow keys go. A widget that paints
    its parts says it itself (``part_with_keys()``, and the signal
    ``keys_moved``)."""
    if hasattr(widget, "part_with_keys"):
        return widget.part_with_keys()
    track = widget.parentWidget()
    if isinstance(track, Segments) and isinstance(widget, QAbstractButton) and widget.isChecked():
        return QRect(-widget.pos(), track.size())
    if isinstance(widget, QTabBar) and widget.count():  # (its word has no room of its own beside it)
        return widget.tabRect(widget.currentIndex()).adjusted(-SPACE_XS, 0, SPACE_XS - TAB_APART, 0)
    if isinstance(widget, (QCheckBox, QRadioButton, QLabel)):
        drawn = widget.sizeHint().boundedTo(widget.size())
        return QRect(0, (widget.height() - drawn.height()) // 2, drawn.width(), drawn.height())
    return widget.rect()


def in_sight(widget, part):
    """``part`` of ``widget`` in its window's coordinates, as far as the
    window shows it: a page that scrolls cuts it off."""
    while not widget.isWindow():
        part = part.translated(widget.pos()) & widget.parentWidget().rect()
        widget = widget.parentWidget()
    return part


def main_button(window):
    """The button of ``window`` that Enter presses from anywhere in it, or None."""
    return next((button for button in window.findChildren(QPushButton) if button.isDefault()), None)


class FocusRing(QFrame):
    """The ring itself, over the contents of the window its control is in."""

    clicked = pyqtSignal()  # its control was, with the mouse

    def __init__(self, window, reach=REACH):
        super().__init__(window)
        self._reach = reach
        self.setObjectName("FocusRing")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        self._control, self._watched = None, []
        self.hide()

    def go_round(self, control):
        """Lie round ``control`` from now on, wherever it is moved or scrolled to."""
        self.leave()
        if self.parentWidget() is not control.window():
            self.setParent(control.window())
        self._control = control
        while control is not None:  # (up to the window)
            self._watched.append(control)
            control = None if control.isWindow() else control.parentWidget()
        if isinstance(self._control, QAbstractScrollArea):
            self._watched.append(self._control.viewport())  # (which is what a click comes to)
        for widget in self._watched:
            widget.installEventFilter(self)
        moved = self._moved_within()
        if moved is not None:
            moved.connect(self.settle)
        self.settle()

    def _moved_within(self):
        """The signal of its control that the keys are at another part of it, or None."""
        if isinstance(self._control, QTabBar):
            return self._control.currentChanged
        return getattr(self._control, "keys_moved", None)

    def leave(self):
        """Lie round nothing. Returns the widgets it held on to."""
        held = self._watched
        for widget in held:
            if not sip.isdeleted(widget):
                widget.removeEventFilter(self)
        if self._control is not None and not sip.isdeleted(self._control):
            moved = self._moved_within()
            if moved is not None:
                moved.disconnect(self.settle)
        self._control, self._watched = None, []
        self.hide()
        return held

    def settle(self, *_):
        """Take its place as things are now."""
        control = self._control
        if control is None or sip.isdeleted(control):
            return
        place = in_sight(control, part_with_keys(control)) if control.isVisible() else QRect()
        if place.isEmpty():
            self.hide()
            return
        reach = self._reach
        self.setGeometry(place.adjusted(-reach, -reach, reach, reach) & self.parentWidget().rect())
        self.raise_()
        self.show()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.MouseButtonPress:
            if watched is self._control or watched is self._watched[-1]:
                self.leave()
                self.clicked.emit()
        elif kind in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide):
            self.settle()
        return False


class _Keys(QObject):
    """Follows the keys through the windows of the application."""

    def __init__(self, app):
        super().__init__(app)
        self.setObjectName("FocusRingKeys")
        self._ring = self._button = None
        self._keyed = False  # it is the keyboard that is used, not the mouse
        app.focusChanged.connect(self._moved)
        before_qt_exit(self._stop)

    def _stop(self):
        QApplication.instance().focusChanged.disconnect(self._moved)
        self._leave()

    def _leave(self):
        held = []
        if self._ring is not None and not sip.isdeleted(self._ring):
            held += self._ring.leave()
        if self._button is not None and not sip.isdeleted(self._button):
            self._button.removeEventFilter(self)
        self._button = None
        return held

    def _clicked(self):
        self._keyed = False

    def _moved(self, _old, now):
        # Qt is in the middle of taking the keys from one window to another. If
        # the one they leave is closed and nobody else holds it, letting go of
        # it here would delete it under Qt's hands, which ended the program
        held = self._leave()
        QTimer.singleShot(0, lambda: held.clear())
        if now is None:  # (another application's turn)
            return
        name_field(now)
        window = now.window()
        if window.testAttribute(Qt.WA_KeyboardFocusChange):
            # Tab, or a label's key. Qt leaves it set, whatever moves the keys
            # next, and the style draws its own mark by it
            self._keyed = True
            window.setAttribute(Qt.WA_KeyboardFocusChange, False)
        elif QApplication.mouseButtons() != Qt.NoButton:
            self._keyed = False
        if self._keyed and not marks_itself(now):
            if self._ring is None or sip.isdeleted(self._ring):  # (it went with its window)
                self._ring = FocusRing(window)
                self._ring.clicked.connect(self._clicked)
            self._ring.go_round(now)
        if isinstance(now, (QPushButton, QToolButton)):
            self._button = now
            now.installEventFilter(self)

    def eventFilter(self, button, event):
        """Enter presses the button with the keys. If a click gave them to
        it, Enter stays the main button's, or the window's own if it is no
        dialog; one that only shows something has no main button."""
        if event.type() != QEvent.KeyPress or event.key() not in (Qt.Key_Return, Qt.Key_Enter):
            return False
        if event.modifiers() & ~Qt.KeypadModifier:
            return False
        window = button.window()
        if not self._keyed and (not isinstance(window, QDialog) or main_button(window) is not None):
            return False
        if not event.isAutoRepeat():
            button.click()
        return True


def keys_in_use():
    """Whether it is the keyboard that is used, not the mouse: what comes up by itself
    takes the keys then."""
    keys = QApplication.instance().findChild(QObject, "FocusRingKeys", Qt.FindDirectChildrenOnly)
    return keys is not None and keys._keyed


def start_focus_ring(app):
    """Have the ring in every window of ``app``."""
    if app.findChild(QObject, "FocusRingKeys", Qt.FindDirectChildrenOnly) is None:
        _Keys(app)
