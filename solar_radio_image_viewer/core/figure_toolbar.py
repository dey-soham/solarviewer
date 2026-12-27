"""
A bar that gives way in steps where it is too narrow for all it holds, and the
one under the image: the way through the files, the layout of the page.
"""

from PyQt5.QtCore import QEvent
from PyQt5.QtWidgets import QAbstractButton, QApplication, QFrame, QHBoxLayout, QWidget

from ..ui.styles import SPACE_S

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
            else:
                width = widget.minimumSizeHint().width()
            width = min(max(width, widget.minimumWidth()), widget.maximumWidth())
        elif inner is not None:
            width, any_shown = _least_width(inner)
            if not any_shown:
                continue
        else:
            continue  # (a stretch)
        total += width
        shown += 1
    return total + max(0, shown - 1) * max(0, layout.spacing()), shown > 0


class _CanvasBar(QFrame):
    """The bar under the image, and the one above it. Too narrow for all it
    holds (a small window, a compare page's controls beside the rest), it
    gives way in steps rather than squeeze its buttons to slivers: first the
    grouped buttons stand closer (the ``tight`` look), then the ``optional``
    widgets go, a group at a time: those with a key, or a neighbour, that
    does or says the same. Wider again, they come back."""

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
        self._fitting, before = True, self._step
        try:
            need = self._need()
            if self._needs.get(self._step) != need:
                # What it holds changed: what the other steps need is not known
                self._needs = {self._step: need}
            last = len(self.optional) + 1
            while self._needs[self._step] > self.width() and self._step < last:
                self._set_step(self._step + 1)
            # Back a step when that is known to fit, or not known (then it is tried)
            while self._step > 0 and self._needs.get(self._step - 1, 0) <= self.width():
                self._set_step(self._step - 1)
                if self._needs[self._step] > self.width():
                    self._set_step(self._step + 1)
                    break
        finally:
            self._fitting = False
        if self._step != before:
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


class FigureToolbarMixin:
    """Builds the bar under the image.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
    """

    def setup_figure_toolbar(self):
        """Returns the widget."""
        bar = _CanvasBar()
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(SPACE_S)
        # Room for the page's controls (see core.compare.ImagePage, which
        # moves them into the active pane's bar)
        self.page_tools_slot, self.page_controls_slot = QHBoxLayout(), QHBoxLayout()
        for slot in (self.page_tools_slot, self.page_controls_slot):
            slot.setContentsMargins(0, 0, 0, 0)
            slot.setSpacing(SPACE_S)
        layout.addLayout(self.page_tools_slot)
        layout.addStretch()
        layout.addWidget(self.setup_navigation())
        layout.addStretch()
        layout.addLayout(self.page_controls_slot)
        composite = self.setup_composite_button()
        layout.addWidget(composite)
        # What goes first in a narrow window: the keys O, { } and C do the same,
        # the File list has the filter, the title says what the number of the
        # plane is of
        bar.optional = [
            [self._overview_btn],
            [self._first_file_btn, self._last_file_btn],
            [composite],
            [self._filter_btn],
            [self.plane_stepper.word],
        ]
        return bar
