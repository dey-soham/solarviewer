"""
Pages of the inspector that make room for their blocks in a low window.

First the space between them gives way, and that at the foot, where nothing more
is needed. Where that is not enough the page scrolls, and its long block can be
folded, if it has one: only then has its heading an arrow.
"""

import math

from PyQt5.QtCore import QEvent, pyqtSignal
from PyQt5.QtWidgets import QApplication

from .styles import SPACE_L, SPACE_M, SPACE_XL, SPACE_XS
from .widgets import ScrollPage

APART, NEAR = SPACE_XL, SPACE_L  # pixels from one block to the next: at most, and where the page scrolls
FOOT = SPACE_L  # ...and under the last one: the margin of the body
NEAREST, LEAST_FOOT = SPACE_M, SPACE_XS  # both at least, where that is all that is lacking


class SpacedPage(ScrollPage):
    """``body``, whose upright layout is to hold blocks, as do those that ``within()``
    gives: no scroll bar comes for a few pixels that are only space."""

    def __init__(self, body, within=tuple, parent=None):
        super().__init__(body, fades=True, parent=parent)
        self._within = within

    def _make_room_for_blocks(self):
        gaps = self._gaps()
        self._space(gaps, self._lacking(gaps))

    @staticmethod
    def _blocks(layout):
        """Those in sight."""
        there = (layout.itemAt(index).widget() for index in range(layout.count()))
        return [block for block in there if block is not None and not block.isHidden()]

    def _gaps(self):
        """{a layout: how many gaps there are between the blocks that it has in sight}."""
        body = self.widget()
        layouts = [body.layout(), *(one for one in self._within() if one.parentWidget().isVisibleTo(body))]
        return {layout: max(len(self._blocks(layout)) - 1, 0) for layout in layouts}

    def _lacking(self, gaps):
        """How many pixels there are too few for all of it with the blocks NEAR to each
        other; fewer than none where some are left."""
        body, wide = self.widget(), self.viewport().width()
        high = body.heightForWidth(wide) if body.hasHeightForWidth() else body.sizeHint().height()
        high -= sum(count * (layout.spacing() - NEAR) for layout, count in gaps.items())
        return high - body.layout().contentsMargins().bottom() + FOOT - self.viewport().height()

    @staticmethod
    def _to_spare(gaps):
        """How many of them the space can do without."""
        return FOOT - LEAST_FOOT + sum(gaps.values()) * (NEAR - NEAREST)

    def _space(self, gaps, lacking):
        """The blocks are as far from each other as there is room for."""
        count, gap, foot = sum(gaps.values()), NEAR, FOOT
        if lacking <= 0:
            gap = min(NEAR + -lacking // count, APART) if count else NEAR
        elif lacking <= self._to_spare(gaps):
            foot = max(FOOT - lacking, LEAST_FOOT)
            gap = NEAR - math.ceil((lacking - FOOT + foot) / count) if count else NEAR
        for layout in gaps:
            if layout.spacing() != gap:
                layout.setSpacing(gap)
        margins = self.widget().layout().contentsMargins()
        if margins.bottom() != foot:
            margins.setBottom(foot)
            self.widget().layout().setContentsMargins(margins)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._make_room_for_blocks()

    def eventFilter(self, watched, event):
        done = super().eventFilter(watched, event)
        if event.type() == QEvent.LayoutRequest and watched is self.widget():
            self._make_room_for_blocks()  # (there is more on it now, or less)
        return done


class FoldingPage(SpacedPage):
    """One of which a block can fold: ``fold`` says which, once they are on it.

    That is folded by the page where less than half of what is on it would be in
    sight. Once the user has worked its arrow it is as it was left, in windows
    that are too low for all.

    (Made with its body empty: everything that is on it already Qt would go
    through again, widget by widget, as it takes its place.)"""

    folded = pyqtSignal(bool)  # the block, by the user or the page

    def __init__(self, body, parent=None):
        super().__init__(body, parent=parent)
        self._block = None
        self._wanted = False  # something on the block is, folded or not, until the window has another height

    def fold(self, block, within=()):
        """The one that can is ``block``, a ``Section`` with a ``fold`` in the
        layout of the body itself; others may be in layouts ``within`` that."""
        self._block, self._within = block, lambda: within
        block.folded.connect(self._on_folded)
        self.follow(block)
        block.set_foldable(False)
        block.put_open(True)

    def bring(self, row):
        """``row`` into sight, with the block that it is on."""
        if self._block.isAncestorOf(row) and not self._block.is_open():
            self._wanted = True
            self._make_room_for_blocks()
            QApplication.sendPostedEvents(None, QEvent.LayoutRequest)  # (where the row is now)
        self.ensureWidgetVisible(row, 0, APART)

    # ------------------------------------------------------------- the blocks
    def _make_room_for_blocks(self):
        block = self._block
        if block is None:
            return
        gaps = self._gaps()
        # With all of them open
        lacking = self._lacking(gaps) + block.open_height() - block.sizeHint().height()
        low = lacking > self._to_spare(gaps)
        opened = not low or self._wanted or block.left_open(self._half_seen(lacking))
        if not opened:  # (what is left is no reason to stand further apart than before)
            lacking = max(lacking - block.open_height() + block.head.sizeHint().height(), 0)
        self._space(gaps, lacking)
        block.set_foldable(low)
        if opened != block.is_open():
            block.put_open(opened)
            self.folded.emit(not opened)

    def _half_seen(self, lacking):
        """Whether half of what is on the block is in sight, or more, on a page
        that is ``lacking`` so much of its height."""
        blocks = self._blocks(self.widget().layout())
        after = blocks[blocks.index(self._block) + 1 :] if self._block in blocks else []
        below = sum(NEAR + one.sizeHint().height() for one in after) + FOOT
        return lacking - below <= self._block.body.sizeHint().height() / 2

    def resizeEvent(self, event):
        if event.size().height() != event.oldSize().height():
            self._wanted = False
        super().resizeEvent(event)

    def _on_folded(self, folded):
        self._wanted = False
        self.folded.emit(folded)
