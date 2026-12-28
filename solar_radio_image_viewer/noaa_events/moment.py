"""
What the Solar activity window says of one time of the day, or of one event, in
two lines over the day band: what it is, with the ways from there to other
windows at the right, and under it what was on, each a way to more of it.
"""

from typing import Callable, NamedTuple

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..ui.icons import set_icon
from ..ui.styles import CONTROL_SMALL, SPACE_L, SPACE_S, SPACE_XS
from ..ui.widgets import ElidedLabel, link_button

HEAD, LINE = CONTROL_SMALL, 20  # the heights of its two lines, in pixels
APART = "·"
AROUND_DOT = 6  # pixels to each side of it


class Way(NamedTuple):
    """Words that lead somewhere: what they say, their tooltip, where they go."""

    text: str
    tip: str
    go: Callable


def fill_menu(menu, ways):
    """``ways`` as the lines of a ``menu``."""
    menu.setToolTipsVisible(True)
    for way in ways:
        action = menu.addAction(way.text)
        action.setToolTip(way.tip)
        action.setEnabled(way.go is not None)
        if way.go is not None:
            action.triggered.connect(lambda _on=False, go=way.go: go())


class _Links(QWidget):
    """``ways`` in one line. Those at its end that there is no room for are in a
    menu, behind ``more`` ("%d more")."""

    def __init__(self, more, right=False):
        super().__init__()
        self._more_words, self._right = more, right
        self._ways, self._parts = [], []  # each way's button, and what stands before it
        self._made = []  # and all that there has been need of: a button, plain words and a dot for each place
        self._more = self._link("", self._show_rest)
        self._more.hide()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(LINE)

    def _link(self, text, slot):
        button = link_button(text, slot, self, flush=True)
        button.setProperty("inline", "true")
        return button

    def show_ways(self, ways):
        """Words alone, those of a way that goes nowhere, are plain."""
        ways = list(ways)
        if [(way.text, way.tip, way.go is None) for way in ways] == [(way.text, way.tip, way.go is None) for way in self._ways]:
            self._ways = ways  # (the same words: nothing moves under the pointer)
            return
        for widget in filter(None, (widget for parts in self._made for widget in parts)):
            widget.hide()
        self._ways, self._parts = ways, []
        for number, way in enumerate(ways):
            part, dot = self._place(number, plain=way.go is None)
            if part.text() != way.text:
                if way.go is not None:
                    part.setDown(False)  # (a click that has begun was for the words before)
                part.setText(way.text)
            part.setToolTip(way.tip)
            self._parts.append((part, dot))
        self._lay_out()

    def _place(self, number, plain):
        """The words at place ``number``, and the dot before them. They are there
        for the next time marked as well: to make them anew at each step of it
        costs more than all else."""
        if number == len(self._made):
            dot = QLabel(APART, self) if number else None
            if dot is not None:
                dot.setObjectName("Hint")
            self._made.append([None, None, dot])
        link, words, dot = self._made[number]
        if plain and words is None:
            words = self._made[number][1] = QLabel(self)
            words.setObjectName("SecondaryText")
        elif not plain and link is None:
            link = self._made[number][0] = self._link("", lambda _on=False: self._ways[number].go())
        return words if plain else link, dot

    def ways(self):
        return self._ways

    def _show_rest(self):
        """Those that are not seen, in a menu."""
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        fill_menu(menu, [way for way, (part, _dot) in zip(self._ways, self._parts) if part.isHidden()])
        menu.popup(self._more.mapToGlobal(self._more.rect().bottomLeft()))

    def _words_for_rest(self, shown):
        return self._more_words.replace("%d", str(len(self._parts) - shown))

    def _width(self, shown):
        """How wide the first ``shown`` are, with what stands for the rest."""
        parts = self._parts[:shown]
        width = sum(part.sizeHint().width() for part, _dot in parts)
        width += sum(dot.sizeHint().width() + 2 * AROUND_DOT for _part, dot in parts if dot is not None)
        if shown < len(self._parts):
            advance = self._more.fontMetrics().horizontalAdvance  # (its words stay: a layout asks at any time)
            width += self._more.sizeHint().width() - advance(self._more.text()) + advance(self._words_for_rest(shown))
            width += SPACE_S if shown else 0
        return width

    def sizeHint(self):
        return QSize(self._width(len(self._parts)), LINE)

    def minimumSizeHint(self):
        return QSize(self._width(0) if self._parts else 0, LINE)

    def _lay_out(self):
        shown = len(self._parts)
        while shown and self._width(shown) > self.width():
            shown -= 1
        x = self.width() - self._width(shown) if self._right else 0
        for number, (part, dot) in enumerate(self._parts):
            for widget in filter(None, (dot, part)):
                if number < shown:
                    x += AROUND_DOT if widget is dot else 0
                    widget.setGeometry(x, 0, widget.sizeHint().width(), LINE)
                    x += widget.width() + (AROUND_DOT if widget is dot else 0)
                widget.setVisible(number < shown)
        if shown < len(self._parts):
            self._more.setText(self._words_for_rest(shown))
            self._more.setGeometry(x + (SPACE_S if shown else 0), 0, self._more.sizeHint().width(), LINE)
        self._more.setVisible(shown < len(self._parts))
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._lay_out()


class Moment(QFrame):
    """``say`` puts words in it. ``leave`` is what its x does, there while an
    event is chosen."""

    def __init__(self, leave):
        super().__init__()
        self.heading = ElidedLabel(role="Strong", mode=Qt.ElideRight)
        self.heading.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.heading.setFixedHeight(HEAD)
        self.leave_button = QToolButton()
        self.leave_button.setObjectName("RowButton")
        self.leave_button.setFixedSize(HEAD, HEAD)
        set_icon(self.leave_button, "x")
        self.leave_button.clicked.connect(leave)
        self.leave_button.hide()
        self.ways = _Links("Go from here", right=True)
        self.facts = _Links("%d more")
        self.facts.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.note = ElidedLabel(role="Hint", mode=Qt.ElideRight)
        self.note.setFixedHeight(LINE)
        top = QHBoxLayout()
        top.setSpacing(SPACE_XS)
        top.addWidget(self.heading)
        top.addWidget(self.leave_button)
        top.addSpacing(SPACE_L - SPACE_XS)
        top.addWidget(self.ways, 1)
        under = QHBoxLayout()
        under.setSpacing(SPACE_L)
        under.addWidget(self.facts)
        under.addWidget(self.note, 1)
        lines = QVBoxLayout(self)
        lines.setContentsMargins(SPACE_L, SPACE_XS, SPACE_L, SPACE_S)
        lines.setSpacing(0)
        lines.addLayout(top)
        lines.addLayout(under)

    def say(self, heading, facts=(), ways=(), note="", leaves=""):
        """``heading`` over the ``facts`` (Ways, a plain one with no ``go``) and
        a ``note`` on what it means, with the ``ways`` from here. ``leaves``: the
        word for what is chosen, an "event" or a "region", which its x leaves."""
        self.heading.setFullText(heading)
        self.leave_button.setVisible(bool(leaves))
        self.leave_button.setAccessibleName(f"Leave this {leaves}")
        self.leave_button.setToolTip(f"Leave this {leaves} (Esc): what was on at the time marked shows again")
        self.facts.show_ways(facts)
        self.ways.show_ways(ways)
        self.note.setFullText(note)

    def text(self):
        """Its two lines, as one reads them."""
        return "\n".join([self.heading.fullText(), f" {APART} ".join(way.text for way in self.facts.ways())])
