"""
A page of the inspector that makes room for its blocks in a low window.

First the space between them gives way. Where that is not enough the page
scrolls, and its long block can be folded: only then has its heading an arrow.
"""

from PyQt5.QtCore import QEvent, QTimer, pyqtSignal
from PyQt5.QtWidgets import QApplication

from .styles import SPACE_L, SPACE_XL
from .widgets import ScrollPage

APART, NEAR = SPACE_XL, SPACE_L  # pixels from one block to the next: at most, and at least
GROWING_MS = 1000  # a block that is opened has its height by then, on a busy computer too


class FoldingPage(ScrollPage):
    """``body``, whose upright layout is to hold blocks. Once they are on it,
    ``fold`` says which of them can fold.

    That is folded by the page where less than half of what is on it would be in
    sight. Once the user has worked its arrow it is as it was left, in windows
    that are too low for all.

    (Made with its body empty: everything that is on it already Qt would go
    through again, widget by widget, as it takes its place.)"""

    folded = pyqtSignal(bool)  # the block, by the user or the page

    def __init__(self, body, parent=None):
        super().__init__(body, fades=True, parent=parent)
        self._block = None
        self._wanted = False  # something on the block is, folded or not, until the window has another height
        self._growing = None  # what the user has just opened
        self._growing_until = QTimer(self)
        self._growing_until.setSingleShot(True)
        self._growing_until.setInterval(GROWING_MS)
        self.verticalScrollBar().rangeChanged.connect(self._follow)

    def fold(self, block, within=()):
        """The one that can is ``block``, a ``Section`` with a ``fold`` in the
        layout of the body itself; others may be in layouts ``within`` that."""
        self._block, self._layouts = block, (self.widget().layout(), *within)
        block.folded.connect(self._on_folded)
        self.follow(block)
        block.set_foldable(False)
        block.put_open(True)

    def follow(self, block):
        """Keep ``block`` in sight as it grows when the user opens it."""
        block.folded.connect(lambda folded: self._begin_to_follow(None if folded else block))

    def bring(self, row):
        """``row`` into sight, with the block that it is on."""
        if self._block.isAncestorOf(row) and not self._block.is_open():
            self._wanted = True
            self._make_room_for_blocks()
            QApplication.sendPostedEvents(None, QEvent.LayoutRequest)  # (where the row is now)
        self.ensureWidgetVisible(row, 0, APART)

    # ------------------------------------------------------------- the blocks
    def _make_room_for_blocks(self):
        body, block, room = self.widget(), self._block, self.viewport().height()
        shown = [
            [item.widget() for item in map(layout.itemAt, range(layout.count()))
             if item.widget() is not None and not item.widget().isHidden()]
            for layout in self._layouts if layout is body.layout() or not layout.parentWidget().isHidden()
        ]
        gaps = sum(max(len(blocks) - 1, 0) for blocks in shown)
        now = self._layouts[0].spacing()
        high = body.heightForWidth(self.viewport().width()) if body.hasHeightForWidth() else body.sizeHint().height()
        # All of them open, and as near to each other as they come
        high += block.open_height() - block.sizeHint().height() - gaps * (now - NEAR)
        low = high > room
        gap = NEAR if low or not gaps else min(NEAR + (room - high) // gaps, APART)
        if gap != now:
            for layout in self._layouts:
                layout.setSpacing(gap)
        block.set_foldable(low)
        opened = not low or self._wanted or block.left_open(self._half_seen(shown[0], high - room))
        if opened != block.is_open():
            block.put_open(opened)
            self.folded.emit(not opened)

    def _half_seen(self, blocks, lacking):
        """Whether half of what is on the block is in sight, or more, on a page
        that is ``lacking`` so much of its height."""
        after = blocks[blocks.index(self._block) + 1 :] if self._block in blocks else []
        below = sum(NEAR + one.sizeHint().height() for one in after)
        below += self.widget().layout().contentsMargins().bottom()
        return lacking - below <= self._block.body.sizeHint().height() / 2

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().height() != event.oldSize().height():
            self._wanted = False
        if self._block is not None:
            self._make_room_for_blocks()

    def eventFilter(self, watched, event):
        done = super().eventFilter(watched, event)
        if event.type() == QEvent.LayoutRequest and watched is self.widget() and self._block is not None:
            self._make_room_for_blocks()  # (there is more on it now, or less)
        return done

    # ------------------------------------------------- what the user opens
    def _on_folded(self, folded):
        self._wanted = False
        self.folded.emit(folded)

    def _begin_to_follow(self, block):
        self._growing = block
        self._growing_until.start()

    def _follow(self, *_):
        if self._growing is not None and self._growing_until.isActive():
            self.ensureWidgetVisible(self._growing, 0, NEAR)
