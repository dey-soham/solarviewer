"""
A bar that gives way in steps where it is too narrow for all it holds.
"""

from PyQt5.QtCore import QEvent
from PyQt5.QtWidgets import QAbstractButton, QApplication, QFrame, QSizePolicy, QWidget


def _least_width(layout):
    """(the least width ``layout`` needs, whether it holds anything shown):
    worked out from its widgets as they are now. Qt's own answer is kept
    from before a style change until the event loop has turned."""
    margins = layout.contentsMargins()
    total, shown = margins.left() + margins.right(), 0
    for index in range(layout.count()):
        item = layout.itemAt(index)
        widget, inner = item.widget(), item.layout()
        if widget is not None:
            if widget.isHidden():
                continue
            if widget.layout() is not None:
                own = widget.contentsMargins()  # (its border)
                width = _least_width(widget.layout())[0] + own.left() + own.right()
            else:  # (as the layout has it: one that may not shrink needs all that it asks for)
                shrinks = widget.sizePolicy().horizontalPolicy() & QSizePolicy.ShrinkFlag
                width = (widget.minimumSizeHint() if shrinks else widget.sizeHint()).width()
            width = min(max(width, widget.minimumWidth()), widget.maximumWidth())
        elif inner is not None:
            width, any_shown = _least_width(inner)
            if not any_shown:
                continue
        else:  # (a stretch needs nothing, a space all of its width, whatever is beside it)
            total += item.minimumSize().width()
            continue
        total += width
        shown += 1
    return total + max(0, shown - 1) * max(0, layout.spacing()), shown > 0


class _CanvasBar(QFrame):
    """Too narrow for all it holds, it gives way in steps rather than squeeze
    its buttons to slivers: first the grouped buttons stand closer (the ``tight``
    look), then the ``optional`` widgets go, a group at a time: those with a key,
    or a neighbour, that does or says the same. Wider again, they come back."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("CanvasBar")
        self.optional = []  # groups of widgets (or what else has setVisible), the first to go first
        self._step = 0
        self._needs = {}  # step -> the width the bar needs at it, where known
        self._fitting = False

    def _need(self):
        return _least_width(self.layout())[0]

    def _set_step(self, step):
        tight = step >= 1
        if bool(self.property("tight")) != tight:
            self.setProperty("tight", tight)
            for button in self.findChildren(QAbstractButton):
                self.style().unpolish(button)
                self.style().polish(button)
                # (a button keeps the size it worked out until it is told
                # its style changed)
                QApplication.sendEvent(button, QEvent(QEvent.StyleChange))
                button.updateGeometry()
        for index, group in enumerate(self.optional):
            for part in group:
                part.setVisible(step < index + 2)
        self._step = step
        self._needs[step] = self._need()

    def fit(self):
        if self._fitting or self.layout() is None:
            return
        self._fitting, tried = True, False
        try:
            need = self._need()
            if self._needs.get(self._step) != need:
                # What it holds changed: what the other steps need is not known
                self._needs = {self._step: need}
            last = len(self.optional) + 1
            while self._needs[self._step] > self.width() and self._step < last:
                self._set_step(self._step + 1)
                tried = True
            # Back a step when that is known to fit, or not known (then it is tried)
            while self._step > 0 and self._needs.get(self._step - 1, 0) <= self.width():
                self._set_step(self._step - 1)
                tried = True
                if self._needs[self._step] > self.width():
                    self._set_step(self._step + 1)
                    break
        finally:
            self._fitting = False
        if tried:  # (also if all is as before: what was there for a moment has squeezed the others)
            self._lay_out()

    def _lay_out(self):
        """Give the buttons the room their new look takes at once, the inner
        layouts first (an outer one asks them only once they are done). Qt
        comes to it after the image is drawn for its new size: till then they
        would stand squeezed, or apart, in the room they had."""
        for widget in reversed(self.findChildren(QWidget)):
            if widget.layout() is not None:
                widget.layout().activate()
        self.layout().activate()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def showEvent(self, event):
        super().showEvent(event)
        self.fit()

    def event(self, event):
        done = super().event(event)
        if event.type() == QEvent.LayoutRequest:
            self.fit()
        return done
