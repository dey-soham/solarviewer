"""
Which of a few levels are drawn, those of contours for one: a small chip for
each, with a ground while it is, and a "+" at the end to type others.
"""

import math
import re

from PyQt5.QtCore import QEvent, QRegExp, Qt, pyqtSignal
from PyQt5.QtGui import QRegExpValidator
from PyQt5.QtWidgets import QLineEdit, QPushButton, QWidget

from .controls import OnceLetGo
from .icons import set_icon
from .styles import CONTROL_HEIGHT, SPACE_XS

NARROWEST = 27  # a chip: ten of them stand in one line of a card
_NUMBER = re.compile(r"[-−]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?|[-−]?\.\d+")


class LevelChips(QWidget):
    """``set_levels(levels, usual)`` shows the ``levels``, pressed, among the
    ``usual`` ones, in their order; ``written(level)`` is how one is written
    (without its unit, which stands elsewhere), ``level_of(number)`` the level that
    such a number is. A click takes one away or adds it, "+" opens a field for
    others. ``changed`` is for what the user does."""

    changed = pyqtSignal()

    def __init__(self, written, level_of=float, parent=None):
        super().__init__(parent)
        self._written, self._level_of = written, level_of
        self._chips = {}  # level -> its button
        self._add = QPushButton()
        self._add.setObjectName("LevelChip")
        set_icon(self._add, "plus")
        self._add.setToolTip("Other levels")
        self._add.setAccessibleName("Other levels")
        self._add.setParent(self)
        self._add.clicked.connect(self._ask)
        self._field = QLineEdit(self)
        self._field.setAccessibleName("Other levels")
        self._field.setToolTip("One level, or several with commas between. Enter adds them")
        self._field.setValidator(QRegExpValidator(QRegExp(r"[-−+\d.,;eE ]*"), self))  # (what is in no number is not taken)
        self._field.hide()
        self._field.returnPressed.connect(self._take)
        self._field.editingFinished.connect(self._finished)
        self._field.installEventFilter(self)
        self._leave = OnceLetGo(self._left, self)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    # ------------------------------------------------------- which are there
    def levels(self):
        """Those that are drawn, from the lowest."""
        return [level for level, chip in sorted(self._chips.items()) if chip.isChecked()]

    def set_levels(self, levels, usual=()):
        self._put_field_away()
        self._show(levels, {*levels, *usual})

    def _show(self, pressed, all_of_them):
        """(A level that had a chip keeps it: the keys may be in that.)"""
        before, self._chips = self._chips, {}
        for level in sorted(all_of_them):
            chip = self._chips[level] = before.pop(level, None) or self._new_chip()
            chip.setText(self._written(level))
            chip.setChecked(level in pressed)
            chip.show()
        for chip in before.values():
            chip.hide()
            chip.deleteLater()
        before = self._in_front()
        for part in (*self._chips.values(), self._add, self._field):
            if before is not None:
                QWidget.setTabOrder(before, part)
            before = part
        self._place()
        self.updateGeometry()

    def _in_front(self):
        """What the Tab key goes to the first of them from, if there is anything: a
        chip made later would come after all else in the window."""
        widget = self._add.previousInFocusChain()
        while widget is not self._add:
            if widget is not self and not self.isAncestorOf(widget) and widget.focusPolicy() & Qt.TabFocus:
                return widget
            widget = widget.previousInFocusChain()
        return None

    def _new_chip(self):
        chip = QPushButton(self)
        chip.setObjectName("LevelChip")
        chip.setCheckable(True)
        chip.clicked.connect(self.changed)
        return chip

    # ------------------------------------------------------------ the field
    def _ask(self):
        self._add.hide()
        self._field.clear()
        self._field.show()
        self._place()
        self.updateGeometry()
        self._field.setFocus()

    def _take(self):
        numbers = (float(number.replace("−", "-")) for number in _NUMBER.findall(self._field.text()))
        typed = {self._level_of(number) for number in numbers if math.isfinite(number)}  # ("1e400" is not)
        levels, usual = self.levels(), set(self._chips)
        self._put_field_away()
        if typed - set(levels):
            self._show(typed.union(levels), usual | typed)
            self.changed.emit()

    def _finished(self):
        """The key of a command (Ctrl+S) leaves the field where it is: what was typed
        counts for that (core.keys_home.take_what_is_typed)."""
        if self._field.hasFocus():  # (as the field is left, that comes before the click)
            self._take()

    def _left(self):
        """The keys are elsewhere: what was typed counts."""
        if not self._field.isHidden():
            self._take()

    def _put_field_away(self):
        """The "+" is there again, and has the keys if no other control has taken them."""
        had = self.window().focusWidget() is self._field
        self._field.hide()
        self._add.show()
        if had:
            self._add.setFocus()
        self._place()
        self.updateGeometry()

    def hideEvent(self, event):
        """The card that this is on was put away, with a click beside it: what was typed
        counts, as for whoever goes on in the card. (The keys go from the field then as
        they do for its menu: that tells nothing.)"""
        super().hideEvent(event)
        if self.window().windowType() == Qt.Popup and not self.window().isVisible():
            self._left()

    def eventFilter(self, watched, event):
        """Esc in the field leaves the field, not the card it is in; so does going
        elsewhere, with what was typed in it."""
        if event.type() == QEvent.ShortcutOverride and event.key() == Qt.Key_Escape:
            event.accept()
        elif event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self._put_field_away()
            return True
        elif event.type() == QEvent.FocusOut and watched.isVisible() and event.reason() != Qt.PopupFocusReason:
            self._leave()
        return super().eventFilter(watched, event)

    # ------------------------------------------------------- where they stand
    def _cells(self, width):
        """(how many stand in a line, how wide each is): all are of one width."""
        metrics = self._add.fontMetrics()
        texts = [chip.text() for chip in self._chips.values()]
        least = max([NARROWEST, *(metrics.horizontalAdvance(text) + 2 * SPACE_XS for text in texts)])
        across = max(1, (width + SPACE_XS) // (least + SPACE_XS))
        if len(texts) + 1 <= across:  # (few stay small)
            return across, least
        return across, (width - (across - 1) * SPACE_XS) // across

    def _places(self, width):
        """(the parts, where each is) for this ``width``."""
        across, cell = self._cells(width)
        parts = [*self._chips.values(), self._add]
        found = []
        for number, part in enumerate(parts):
            row, column = divmod(number, across)
            found.append((part, column * (cell + SPACE_XS), row * (CONTROL_HEIGHT + SPACE_XS), cell))
        if self._field.isVisibleTo(self):  # (in the place of the "+", wider than that)
            _add, x, y, _cell = found.pop()
            wide = min(max(3 * cell, 72), width)
            if x + wide > width:
                x, y = 0, y + CONTROL_HEIGHT + SPACE_XS
            found.append((self._field, x, y, wide))
        return found

    def _place(self):
        for part, x, y, wide in self._places(max(self.width(), NARROWEST)):
            part.setGeometry(x, y, wide, CONTROL_HEIGHT)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return max(y for _part, _x, y, _wide in self._places(width)) + CONTROL_HEIGHT

    def sizeHint(self):
        hint = super().sizeHint()
        width = max(self.width(), 10 * NARROWEST + 9 * SPACE_XS)
        hint.setWidth(width)
        hint.setHeight(self.heightForWidth(width))
        return hint

    def minimumSizeHint(self):
        hint = self.sizeHint()
        hint.setWidth(3 * NARROWEST)
        return hint
