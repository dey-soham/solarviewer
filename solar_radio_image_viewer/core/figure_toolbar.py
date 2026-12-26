"""
The bar under the image: the tools at the left (one on at a time), the
file navigation in the middle, the zoom group at the right.
"""

import logging
from PyQt5.QtWidgets import (
    QAbstractButton,
    QAction,
    QActionGroup,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QWidget,
)
from PyQt5.QtCore import QEvent, QPointF, QSize, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from ..ui.errors import ITSELF_NEEDED
from ..ui.icons import get_resource_path, launcher_icon
from ..ui.styles import SPACE_S, themed
from ..ui.widgets import segmented
from ..tools import (
    RegionMode,
)
from ..tools.annotation_ui import tool_icon
from .composite_controls import BUTTON_TIP
from .planes import PlaneStepper
from .playback import APART

logger = logging.getLogger(__name__)

ICON_SIZE = QSize(16, 16)
NAV_ICON = 14  # the file navigation's icons, which share the bar's narrowest gap
NAV_WIDTH = 22  # of a file navigation button

# The file navigation's marks: lines on a 16px grid, drawn as the SVG icons are
NAV_MARKS = {
    "first": (((11, 4), (7, 8), (11, 12)), ((4.5, 4), (4.5, 12))),
    "prev": (((10, 4), (6, 8), (10, 12)),),
    "next": (((6, 4), (10, 8), (6, 12)),),
    "last": (((5, 4), (9, 8), (5, 12)), ((11.5, 4), (11.5, 12))),
}


def _nav_icon(marks, palette):
    """An icon of ``marks`` in the theme, greyed while its button is disabled."""
    icon = QIcon()
    for mode, colour in ((QIcon.Normal, "text_strong"), (QIcon.Disabled, "disabled")):
        for scale in (1, 2):
            pixmap = QPixmap(NAV_ICON * scale, NAV_ICON * scale)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.scale(pixmap.width() / 16, pixmap.height() / 16)
            painter.setPen(QPen(QColor(palette[colour]), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            for line in marks:
                painter.drawPolyline(*[QPointF(x, y) for x, y in line])
            painter.end()
            icon.addPixmap(pixmap, mode)
    return icon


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

    Host attributes/methods used:

    ``compared``, ``_on_first_file``, ``_on_last_file``, ``plane_stepper``,
    ``setup_composite_button``, ``_show_filter_dialog``, ``_show_playlist_dialog``, ``step_by_button``,
    ``step_plane``, ``_toggle_annotate_mode``, ``toggle_overview``,
    ``_toggle_profile_mode``, ``_toggle_ruler_mode``, ``reset_view``,
    ``set_region_mode``, ``zoom_60arcmin``, ``zoom_in``, ``zoom_out``
    """

    def _tool_action(self, icon, tip, slot=None, checkable=False):
        action = QAction(QIcon(icon), "", self)
        action.setToolTip(tip)
        if checkable:
            action.setCheckable(True)
        if slot is not None:
            action.triggered.connect(slot)
        return action

    @staticmethod
    def _nav_button(name, slot, marks=None):
        """One of the file buttons; its tooltip comes with the file list
        (_update_nav_buttons)."""
        button = QToolButton()
        button.setAutoRaise(True)
        button.setFixedWidth(NAV_WIDTH)
        button.setIconSize(QSize(NAV_ICON, NAV_ICON))
        button.setAccessibleName(name)
        button.clicked.connect(slot)
        if marks is not None:
            themed(button, lambda palette: button.setIcon(_nav_icon(marks, palette)))
        return button

    @staticmethod
    def _tool_button(action):
        button = QToolButton()
        button.setDefaultAction(action)
        button.setAccessibleName(action.toolTip().partition(" (")[0])  # ("Pan", "Rectangle")
        button.setIconSize(ICON_SIZE)
        button.setAutoRaise(True)
        return button

    def setup_figure_toolbar(self):
        """The bar under the image: tools, zoom, file navigation. Returns
        the widget."""
        bar = _CanvasBar()
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(SPACE_S)
        action_group = QActionGroup(self)

        # The tools: pan (the default), regions, the ruler, the profile and
        # the annotations
        self.pan_action = self._tool_action(
            get_resource_path("assets/pan.png"),
            "Pan (H): drag, or middle-drag in any mode. Scroll to zoom, arrows to move",
            lambda: self.set_region_mode(RegionMode.PAN),
            checkable=True,
        )
        self.pan_action.setChecked(True)
        self.rect_action = self._tool_action(
            get_resource_path("assets/rectangle_selection.png"),
            "Rectangle (B): drag to draw a region (Shift: a square)",
            lambda: self.set_region_mode(RegionMode.RECTANGLE),
            checkable=True,
        )
        self.ellipse_action = self._tool_action(
            get_resource_path("assets/ellipse_selection.png"),
            "Ellipse (E): drag to draw a region (Shift: a circle)",
            lambda: self.set_region_mode(RegionMode.ELLIPSE),
            checkable=True,
        )
        self.ruler_action = self._tool_action(
            launcher_icon("ruler.png"),
            "Ruler (L): click two points to measure the angle between them",
            checkable=True,
        )
        self.ruler_action.toggled.connect(self._toggle_ruler_mode)
        self.profile_action = self._tool_action(
            launcher_icon("profile.png"),
            "Profile (P): plot the values along a line, or through a point",
            checkable=True,
        )
        self.profile_action.toggled.connect(self._toggle_profile_mode)
        self.annotate_action = self._tool_action(
            QIcon(),
            "Annotate (A): put text, arrows and shapes on the image, and change them",
            checkable=True,
        )
        self.annotate_action.toggled.connect(self._toggle_annotate_mode)
        themed(bar, lambda palette: self.annotate_action.setIcon(tool_icon("annotate", palette)))
        tools = [
            self.pan_action,
            self.rect_action,
            self.ellipse_action,
            self.ruler_action,
            self.profile_action,
            self.annotate_action,
        ]
        for action in tools:
            action_group.addAction(action)
        self._tool_tips = {action: action.toolTip() for action in tools}
        layout.addWidget(segmented([self._tool_button(action) for action in tools]))
        # Room for the page's controls that go with the tools (see
        # core.compare.ImagePage, which moves them into the active pane's bar)
        self.page_tools_slot = QHBoxLayout()
        self.page_tools_slot.setContentsMargins(0, 0, 0, 0)
        self.page_tools_slot.setSpacing(SPACE_S)
        layout.addLayout(self.page_tools_slot)
        layout.addStretch()

        # File navigation, in the middle
        nav = QHBoxLayout()
        nav.setSpacing(0)
        self._first_file_btn = self._nav_button(
            "First file in the folder", self._on_first_file, NAV_MARKS["first"]
        )
        self._prev_file_btn = self._nav_button(
            "Previous file in the folder", lambda: self.step_by_button("prev"), NAV_MARKS["prev"]
        )
        self._file_pos_label = QLabel("—/—")
        self._file_pos_label.setObjectName("Meta")
        self._file_pos_label.setAlignment(Qt.AlignCenter)
        # Room for a count like 12/345, the text centred in it so a short
        # one leaves no gap before the next button
        self._file_pos_label.setMinimumWidth(
            self._file_pos_label.fontMetrics().horizontalAdvance("00/000") + 8
        )
        self._next_file_btn = self._nav_button(
            "Next file in the folder", lambda: self.step_by_button("next"), NAV_MARKS["next"]
        )
        self._last_file_btn = self._nav_button(
            "Last file in the folder", self._on_last_file, NAV_MARKS["last"]
        )
        self._filter_btn = self._nav_button("File filter", self._show_filter_dialog)
        self._playlist_btn = self._nav_button("File list", self._show_playlist_dialog)
        self._overview_btn = self._nav_button("Overview", self.toggle_overview)
        self._overview_btn.setCheckable(True)
        self._overview_btn.setProperty(APART, True)
        for button, icon in (
            (self._filter_btn, "filter.svg"), (self._playlist_btn, "fd_list.svg"), (self._overview_btn, "overview.svg"),
        ):
            themed(
                button,
                lambda _palette, button=button, icon=icon: button.setIcon(launcher_icon(icon, NAV_ICON)),
            )
        self._update_nav_buttons()
        for widget in (
            self._first_file_btn,
            self._prev_file_btn,
            self._file_pos_label,
            self._next_file_btn,
            self._last_file_btn,
            self._filter_btn,
            self._playlist_btn,
            self._overview_btn,
        ):
            nav.addWidget(widget)
        layout.addLayout(nav)
        # Of a cube, its planes too
        plane_buttons = [
            self._nav_button("Previous plane", lambda: self.step_by_button("prev", "plane"), NAV_MARKS["prev"]),
            self._nav_button("Next plane", lambda: self.step_by_button("next", "plane"), NAV_MARKS["next"]),
        ]
        self.plane_stepper = PlaneStepper(*plane_buttons, self)
        layout.addWidget(self.plane_stepper)
        layout.addStretch()

        # Zoom at the right: in, how far in, out, reset, one degree
        self.zoom_in_action = self._tool_action(
            get_resource_path("assets/zoom_in.png"), "Zoom in (+)", self.zoom_in
        )
        self.zoom_out_action = self._tool_action(
            get_resource_path("assets/zoom_out.png"), "Zoom out (-)", self.zoom_out
        )
        self.reset_view_action = self._tool_action(
            get_resource_path("assets/reset.png"),
            "Reset view: the whole image (R)",
            lambda: self.reset_view(show_status_message=True, animate=True),
        )
        self.zoom_60arcmin_action = self._tool_action(
            get_resource_path("assets/zoom_60arcmin.png"),
            "Zoom to 1° × 1°: about the middle of the view (1)",
            self.zoom_60arcmin,
        )
        self._zoom_tips = {
            action: action.toolTip()
            for action in (
                self.zoom_in_action,
                self.zoom_out_action,
                self.reset_view_action,
                self.zoom_60arcmin_action,
            )
        }
        composite = self.setup_composite_button()
        self.offer_tools(False)
        self.zoom_label = QLabel("—")
        self.zoom_label.setToolTip("How far the image is zoomed in: 100% shows all its width")
        self.zoom_label.setMinimumWidth(self.zoom_label.fontMetrics().horizontalAdvance("0000%"))
        self.zoom_label.setAlignment(Qt.AlignCenter)
        zoom_buttons = [
            self._tool_button(self.zoom_in_action),
            self.zoom_label,
            self._tool_button(self.zoom_out_action),
            self._tool_button(self.reset_view_action),
            self._tool_button(self.zoom_60arcmin_action),
        ]
        layout.addWidget(segmented(zoom_buttons))
        # A movie goes on while the view is changed; a step sees to it itself
        for button in (*zoom_buttons, self._prev_file_btn, self._next_file_btn, *plane_buttons):
            button.setProperty(APART, True)
        # What goes first in a narrow window: the keys O, { }, 1 and C do the
        # same, the File list has the filter, the title says what the number of
        # the plane is of, and + and - zoom, as the wheel does
        bar.optional = [
            [self._overview_btn],
            [self._first_file_btn, self._last_file_btn],
            [zoom_buttons[-1], self.zoom_label],
            [composite],
            [self._filter_btn],
            [self.plane_stepper.word],
            [zoom_buttons[0], zoom_buttons[2]],
        ]
        # Room at the right end for the page's layout controls
        self.page_controls_slot = QHBoxLayout()
        self.page_controls_slot.setContentsMargins(0, 0, 0, 0)
        self.page_controls_slot.setSpacing(SPACE_S)
        layout.addLayout(self.page_controls_slot)
        layout.addWidget(composite)
        return bar

    def offer_tools(self, offered):
        """The tools, the zoom buttons and that for a composite, greyed while
        there is no image to use them on."""
        for action, tip in (*self._tool_tips.items(), *self._zoom_tips.items()):
            action.setEnabled(offered)
            action.setToolTip(tip if offered else f"{tip}\nOpen an image first")
        self.composite_action.setEnabled(offered and self.compared is None)
        why = "" if self.composite_action.isEnabled() else ITSELF_NEEDED if offered else "Open an image first"
        self.composite_action.setToolTip("\n".join(filter(None, (BUTTON_TIP, why))))
