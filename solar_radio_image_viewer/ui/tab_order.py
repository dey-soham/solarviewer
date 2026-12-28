"""
Tab goes through a window in the order one reads it.

Qt goes by the order in which the controls were made. That is the same thing
in a window that is built once, from its top to its foot, and it is not in
one that changes: what is made later (the panes of a page, the images of a
composite, the curves of a series) comes after everything else, though it
stands in the middle. :class:`ReadingOrder` has such a window go by where its
controls are.
"""

from PyQt5.QtCore import QRect, Qt
from PyQt5.QtWidgets import QApplication, QScrollArea, QWidget

LEEWAY = 3  # pixels by which a row may reach into the next one


def as_one_reads(boxes):
    """``boxes``, pairs of a QRect and what is in it, row after row and each
    row from left to right. Where something stands beside a stack of rows, as
    a panel does, the one at the left comes first, whole."""
    if len(boxes) < 2:
        return boxes
    for start, end in ((QRect.top, QRect.bottom), (QRect.left, QRect.right)):
        parts, reached = [], None
        for box in sorted(boxes, key=lambda box: start(box[0])):
            if reached is None or start(box[0]) > reached - LEEWAY:
                parts.append([])
                reached = end(box[0])
            parts[-1].append(box)
            reached = max(reached, end(box[0]))
        if len(parts) > 1:
            return [box for part in parts for box in as_one_reads(part)]
    return sorted(boxes, key=lambda box: (box[0].top(), box[0].left()))  # (one lies over the other)


def stops(window, now=None):
    """The controls of ``window`` that Tab comes to, as one reads them, and
    among them ``now``, the one that has the keys: it may just have been
    hidden or greyed, and its place says which is the next."""
    every = QApplication.styleHints().tabFocusBehavior() == Qt.TabFocusAllControls
    policy = Qt.TabFocus if every else Qt.StrongFocus

    def within(widget, seen):
        boxes = []
        for child in widget.children():
            if not isinstance(child, QWidget) or child.isWindow():
                continue
            shown = seen and not child.isHidden()
            if not shown and child is not now and not (now is not None and child.isAncestorOf(now)):
                continue
            found = within(child, shown)
            takes = shown and child.isEnabled() and child.focusPolicy() & policy == policy
            if child is now or takes and child.focusProxy() is None:
                found.insert(0, child)
            if found:
                boxes.append((child.geometry(), found))
        return [stop for _place, found in as_one_reads(boxes) for stop in found]

    return within(window, True)


class ReadingOrder:
    """A window (this class comes before its Qt one) whose controls Tab and
    Shift+Tab go through as one reads them."""

    came_by_tab = None  # the control that they came to last

    def focusNextPrevChild(self, forward):
        now = self.focusWidget()
        order = stops(self, now)
        if not order or order == [now]:
            return False
        place = order.index(now) if now in order else -1 if forward else 0
        if now is order[-1] and not (now.isVisible() and now.isEnabled()):
            forward = False  # (it has gone, with nothing after it: the first of the window is far from there)
        following = self.came_by_tab = order[(place + (1 if forward else -1)) % len(order)]
        following.setFocus(Qt.TabFocusReason if forward else Qt.BacktabFocusReason)
        page = following.parentWidget()
        while page is not None and not page.isWindow():
            if isinstance(page, QScrollArea):
                page.ensureWidgetVisible(following)
            page = page.parentWidget()
        return True
