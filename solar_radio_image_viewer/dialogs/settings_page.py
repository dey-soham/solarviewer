"""
The parts of a page of settings (dialogs/preferences.py, dialogs/cache_manager.py):
a ``SettingsPage`` has a title and groups; in a group, on a common ground, stands a
``SettingRow`` for each setting: what it is called and, in small, what it does, and
at the right the control. Where a page is narrow that goes under the name.
"""

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..ui.controls import Switch
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SPACE_XS
from ..ui.widgets import ScrollPage, kicker, rule

WIDEST = 640  # pixels: the eye still finds the control that belongs to the words


def hint(text):
    """A sentence that explains, over as many lines as it needs."""
    label = QLabel(text)
    label.setObjectName("Hint")
    label.setWordWrap(True)
    return label


class Beside(QWidget):
    """``words``, and at their right the ``control`` that belongs to them. It goes
    under them where there is no room for both in a line."""

    def __init__(self, words, control, gap=SPACE_L):
        super().__init__()
        self._words, self._control, self._gap = words, control, gap
        self._line = QBoxLayout(QBoxLayout.LeftToRight, self)
        self._line.setContentsMargins(0, 0, 0, 0)
        self._line.addWidget(words, 1)
        self._line.addWidget(control)

    def minimumSizeHint(self):
        wider = max(part.minimumSizeHint().width() for part in (self._words, self._control))
        return QSize(wider, super().minimumSizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        both = self._words.minimumSizeHint().width() + self._gap + self._control.sizeHint().width()
        beside = both <= self.width()
        self._line.setDirection(QBoxLayout.LeftToRight if beside else QBoxLayout.TopToBottom)
        self._line.setSpacing(self._gap if beside else self._gap // 4)
        self._line.setContentsMargins(0, 0, 0, 0 if beside else SPACE_XS)
        self._line.setAlignment(self._control, Qt.AlignVCenter if beside else Qt.AlignLeft)


class SettingRow(QWidget):
    """The setting ``name``, what it does (``says``), and its ``control``: a switch at
    the right of the words, a click on which switches it too; anything wider at the
    right of the name, with the words under both. What follows from the choice, or
    belongs to it, goes ``beneath``: widgets over the whole width."""

    def __init__(self, name, says, control):
        super().__init__()
        self.beneath = QVBoxLayout(self)
        self.beneath.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_M)
        self.beneath.setSpacing(SPACE_S)
        self.name, self.says, self.control = QLabel(name), hint(says), control
        self.name.setObjectName("Strong")
        control.setAccessibleName(name)
        control.setAccessibleDescription(says)
        words = QVBoxLayout()
        if isinstance(control, Switch):
            self.name.setWordWrap(True)
            words.setSpacing(SPACE_XS // 2)
            words.addWidget(self.name)
            words.addWidget(self.says)
            line = QHBoxLayout()
            line.setSpacing(SPACE_L)
            line.addLayout(words, 1)
            line.addWidget(control, 0, Qt.AlignVCenter)
            self.beneath.addLayout(line)
        else:
            words.setSpacing(0)
            words.addWidget(Beside(self.name, control))
            words.addWidget(self.says)
            self.beneath.addLayout(words)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if isinstance(self.control, Switch) and event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.control.click()


class SettingsGroup(QWidget):
    """Rows on a common ground, a line between each and the next, under a
    ``heading`` if they have one."""

    def __init__(self, heading=""):
        super().__init__()
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, SPACE_S if heading else 0, 0, 0)
        whole.setSpacing(SPACE_S)
        if heading:
            whole.addWidget(kicker(heading))
        ground = QFrame()
        ground.setObjectName("Card")
        whole.addWidget(ground)
        self._rows = QVBoxLayout(ground)
        self._rows.setContentsMargins(0, SPACE_XS, 0, SPACE_XS)
        self._rows.setSpacing(0)

    def add(self, row):
        """``row``, a widget with margins of its own, under those before it. Returns it."""
        if self._rows.count():
            line = QHBoxLayout()
            line.setContentsMargins(SPACE_L, 0, SPACE_L, 0)
            line.addWidget(rule())
            self._rows.addLayout(line)
        self._rows.addWidget(row)
        return row


class SettingsPage(ScrollPage):
    """A page with its ``title``, a sentence on what it ``says`` of all of it, and
    groups. (Given its ``parent`` at once it opens sooner: put there when it is
    filled, all that is on it is dressed a second time.)"""

    def __init__(self, title, says="", parent=None):
        body = QWidget()
        body.setMaximumWidth(WIDEST + 2 * SPACE_XL)
        self.column = QVBoxLayout(body)
        self.column.setContentsMargins(SPACE_XL, SPACE_L, SPACE_XL, SPACE_XL)
        self.column.setSpacing(SPACE_M)
        self.title = QLabel(title)
        self.title.setObjectName("Title")
        self.says = hint(says)
        if not says:
            self.says.hide()  # (never shown here: a window of its own for a moment, as it is in none yet)
        head = QVBoxLayout()
        head.setSpacing(SPACE_XS)
        head.addWidget(self.title)
        head.addWidget(self.says)
        self.column.addLayout(head)
        self.column.addStretch(1)
        super().__init__(body, fades=True, parent=parent)

    def add(self, widget):
        """``widget`` under all that is on the page. Returns it."""
        self.column.insertWidget(self.column.count() - 1, widget)
        return widget

    def add_group(self, heading=""):
        """An empty group, to be filled."""
        return self.add(SettingsGroup(heading))
