"""
A few keys on the picture, for the first days: a small card in its corner, put
there and taken away with the switch in Help > Keyboard shortcuts.
"""

from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtWidgets import QFrame, QGridLayout, QLabel, QToolButton

from ..ui.icons import set_icon
from ..ui.styles import CONTROL_SMALL, SPACE_M, SPACE_S, SPACE_XS
from ..ui.widgets import key_caps
from .keys import ON_A_CARD, row_of
from .places import menu_path

EDGE = 12  # pixels from the corner of the picture, as the card of a tool


class KeysCard(QFrame):
    """Of the ``window``: it stands over the images of the page shown.
    ``put_away`` is what its cross does."""

    def __init__(self, window, put_away):
        super().__init__(window)
        self.setObjectName("OverlayCard")
        self.setFocusPolicy(Qt.NoFocus)
        self._over = None  # the area it stands in
        grid = QGridLayout(self)
        grid.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_M)
        grid.setHorizontalSpacing(SPACE_M)
        grid.setVerticalSpacing(SPACE_XS)
        title = QLabel("Keys")
        title.setObjectName("Heading")
        grid.addWidget(title, 0, 0)
        cross = QToolButton()
        cross.setObjectName("RowButton")
        cross.setFixedSize(CONTROL_SMALL, CONTROL_SMALL)
        cross.setFocusPolicy(Qt.NoFocus)
        cross.setAccessibleName("Close")
        cross.setToolTip(f"Put this away. {menu_path('keyboard shortcuts')} has it again")
        set_icon(cross, "x")
        cross.clicked.connect(put_away)
        grid.addWidget(cross, 0, 1, Qt.AlignRight)
        for number, name in enumerate(ON_A_CARD, 1):
            row = row_of(name)
            grid.addWidget(key_caps(row.keys[:1]), number, 0)
            words = QLabel(row.text)
            words.setObjectName("Label")
            grid.addWidget(words, number, 1)
        self.adjustSize()

    def stand_over(self, area):
        """In the upper left corner of ``area``, the picture's or the pictures';
        away where that is too small for it."""
        if area is not self._over:
            if self._over is not None:
                self._over.removeEventFilter(self)
            self._over = area
            if area is not None:
                area.installEventFilter(self)
        if area is None or area.width() < 2 * self.width() or area.height() < self.height() + 2 * EDGE:
            self.hide()
            return
        self.move(area.mapTo(self.parentWidget(), area.rect().topLeft()).x() + EDGE,
                  area.mapTo(self.parentWidget(), area.rect().topLeft()).y() + EDGE)
        self.setVisible(area.isVisible())
        self.raise_()

    def eventFilter(self, area, event):
        if event.type() in (QEvent.Resize, QEvent.Move, QEvent.Show, QEvent.Hide):
            self.stand_over(area)
        return False
