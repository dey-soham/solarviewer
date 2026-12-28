"""
The pages of the Solar activity window: their names on one track, and under it
the page that is chosen.
"""

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QGridLayout,
    QHBoxLayout,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..ui.styles import CONTROL_HEIGHT, SPACE_L, SPACE_S
from ..ui.widgets import segmented

EVENTS, LISTS, SPECTRA, IMAGES, CMES, REGIONS, INDICES = (
    "Events", "Flare lists", "Dynamic spectra", "Images", "CMEs", "Regions", "Indices"
)  # fmt: skip


class SharedLine(QWidget):
    """``first``, and at the end of its line what ``offer`` gives it; that has a
    line of its own where the window is too narrow for both. ``room`` is kept
    free for it, in pixels, if it comes and goes with what it says."""

    def __init__(self, first, room=0):
        super().__init__()
        self._first, self._offers, self._beside, self._room = first, None, None, room
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(SPACE_L)
        self._grid.setVerticalSpacing(SPACE_S)
        self._grid.setColumnStretch(1, 1)
        self._grid.addWidget(first, 0, 0)
        self._grid.setRowMinimumHeight(0, CONTROL_HEIGHT)

    def offer(self, widget):
        """``widget``, or None, is at the end of the line from now on."""
        if self._offers is not None:
            self._offers.hide()
        self._offers, self._beside = widget, None
        self._place()
        if widget is not None:
            widget.show()

    def _place(self):
        if self._offers is None:
            return
        needed = max(self._offers.sizeHint().width(), self._room)
        beside = self._first.sizeHint().width() + SPACE_L + needed <= self.width()
        if beside != self._beside:
            self._beside = beside
            self._grid.removeWidget(self._offers)
            if beside:
                self._grid.addWidget(self._offers, 0, 1, Qt.AlignRight)
            else:
                self._grid.addWidget(self._offers, 1, 0, 1, 2, Qt.AlignLeft)

    def minimumSizeHint(self):
        """As wide as the wider of the two: beside each other they would keep the
        window from getting narrower."""
        parts = [part for part in (self._first, self._offers) if part is not None]
        return QSize(max(part.minimumSizeHint().width() for part in parts), super().minimumSizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()


def _keys_by_tab_alone(widget):
    """A click on a button of ``widget`` leaves the keys where they are."""
    for button in widget.findChildren(QAbstractButton):
        button.setFocusPolicy(Qt.TabFocus)


class Pages(QWidget):
    """``names``: {the name of a page: what it shows}, in their order. Each page
    comes with ``add``; ``changed`` tells the name of the one that is on show.

    They reach to the right edge of the window. What is on them keeps SPACE_L from
    it, but for the bar of what scrolls, which stands there (ScrollPage).

    A page is best added empty and filled then: Qt works out the style of all
    that is in a widget anew each time it is moved into another one."""

    changed = pyqtSignal(str)

    def __init__(self, names):
        super().__init__()
        self.names = list(names)
        self._pages, self._offers = {}, {}
        self._idle = set()  # the pages whose own controls have nothing to choose from
        self.buttons = {}
        group = QButtonGroup(self)
        for name, tip in names.items():
            button = QPushButton(name)
            button.setAutoDefault(False)
            button.setCheckable(True)
            button.setChecked(not self.buttons)
            button.setToolTip(tip)
            group.addButton(button)
            self.buttons[name] = button
        self.track = segmented(list(self.buttons.values()))
        self.track.chosen.connect(lambda number: self._show(self.names[number]))
        _keys_by_tab_alone(self.track)
        self._bar = SharedLine(self.track)
        self._stack = QStackedWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, SPACE_L, 0)
        line.addWidget(self._bar)
        layout.addLayout(line)
        layout.addWidget(self._stack, 1)

    def add(self, name, page):
        """``page`` is the one called ``name`` from now on; returns it."""
        self._pages[name], self._offers[name] = page, None
        self._stack.addWidget(page)
        if name == self.name():
            self._show(name)
        return page

    def give(self, name, offers):
        """``offers``, a widget of the page ``name`` (what is listed on it, say),
        stands at the end of the line of names while that is on show."""
        self._offers[name] = offers
        offers.setParent(self._bar)
        offers.hide()
        _keys_by_tab_alone(offers)
        if name == self.name():
            self._bar.offer(None if name in self._idle else offers)

    def offer(self, name, there):
        """Whether the page ``name`` has its own controls at the end of the line
        of names: with nothing on it there is nothing to choose."""
        if there == (name in self._idle):
            self._idle ^= {name}
            if name == self.name():
                self._bar.offer(self._offers[name] if there else None)

    def name(self):
        """The page that is on show."""
        return self.names[max(self.track.index(), 0)]

    def page(self, name):
        return self._pages[name]

    def open(self, name):
        """Go to the page ``name``."""
        self.track.choose(self.names.index(name))

    def step(self, on):
        """The page ``on`` places on, round and round."""
        self.open(self.names[(self.names.index(self.name()) + on) % len(self.names)])

    def _show(self, name):
        self._stack.setCurrentWidget(self._pages[name])
        self._bar.offer(None if name in self._idle else self._offers[name])
        self.changed.emit(name)
