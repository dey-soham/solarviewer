"""
The tools, in a column at the left of the image, each with its name: one of
them is in the hand. Under them the ways to look: the whole image, the Sun,
closer and farther.
"""

from PyQt5.QtCore import QPoint, QSize, Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QAction, QActionGroup, QFrame, QHBoxLayout, QLabel, QMenu, QToolButton, QVBoxLayout

from ..tools import RegionMode
from ..ui.controls import ToolButton
from ..ui.errors import ITSELF_NEEDED
from ..ui.icons import get_resource_path, launcher_icon, set_icon
from ..ui.styles import SPACE_S, SPACE_XS
from ..ui.widgets import rule
from .composite_controls import BUTTON_TIP
from .playback import APART, ENDS_MOVIE


class RailMixin:
    """Builds the tools of a pane.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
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
    def _tool_button(action):
        button = QToolButton()
        button.setDefaultAction(action)
        button.setAccessibleName(action.toolTip().partition(" (")[0])  # ("Pan", "Rectangle")
        button.setIconSize(QSize(16, 16))
        button.setAutoRaise(True)
        return button

    def setup_tools(self):
        """The actions of the tools and of the zoom."""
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

    def setup_rail(self):
        """The column at the left of the image. Returns the widget."""
        self.setup_tools()
        rail = QFrame()
        rail.setObjectName("Rail")
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(SPACE_XS, SPACE_S, SPACE_XS, SPACE_S)
        layout.setSpacing(SPACE_XS)
        self.region_button = ToolButton(self.rect_action, "region", "Region", more=True)
        self.region_button.moreRequested.connect(self._offer_region_shapes)
        self.rect_action.toggled.connect(lambda on: on and self._hold_region_tool(self.rect_action, "region"))
        self.ellipse_action.toggled.connect(lambda on: on and self._hold_region_tool(self.ellipse_action, "region-ellipse"))
        for button in (
            ToolButton(self.pan_action, "hand", "Move"),
            self.region_button,
            ToolButton(self.ruler_action, "ruler", "Ruler"),
            ToolButton(self.profile_action, "profile", "Profile"),
            ToolButton(self.annotate_action, "pencil", "Annotate"),
        ):
            layout.addWidget(button)
        layout.addWidget(rule())
        whole, sun = (
            ToolButton(self.reset_view_action, "maximize", "Whole image"),
            ToolButton(self.zoom_60arcmin_action, "sun", "The Sun"),
        )
        layout.addWidget(whole)
        layout.addWidget(sun)
        self.zoom_label = QLabel("—")
        self.zoom_label.setToolTip("How far the image is zoomed in: 100% shows all its width")
        self.zoom_label.setMinimumWidth(self.zoom_label.fontMetrics().horizontalAdvance("0000%"))
        self.zoom_label.setAlignment(Qt.AlignCenter)
        zoom = QHBoxLayout()
        zoom.setSpacing(0)
        closer, farther = QToolButton(), QToolButton()
        for button, action, icon in ((farther, self.zoom_out_action, "minus"), (closer, self.zoom_in_action, "plus")):
            button.setObjectName("RowButton")
            button.setAccessibleName(action.toolTip().partition(" (")[0])
            button.setToolTip(action.toolTip())
            button.setFixedSize(QSize(24, 24))
            button.clicked.connect(action.trigger)
            set_icon(button, icon, 14)
        zoom.addWidget(farther)
        zoom.addWidget(closer)
        zoom.setAlignment(Qt.AlignCenter)
        layout.addLayout(zoom)
        layout.addWidget(self.zoom_label)
        layout.addStretch()
        # A movie goes on while the view is changed
        for button in (whole, sun, closer, farther):
            button.setProperty(APART, True)
        rail.setProperty(ENDS_MOVIE, True)  # (with a tool one begins something else)
        return rail

    def _hold_region_tool(self, action, icon):
        """The rail's one button for regions is the shape chosen last."""
        self.region_button.setDefaultAction(action)
        self.region_button.set_tool(icon, "Region")

    def _offer_region_shapes(self):
        menu = QMenu(self.region_button)
        for name, action in (("Rectangle", self.rect_action), ("Ellipse", self.ellipse_action)):
            menu.addAction(name).triggered.connect(action.trigger)
        menu.exec_(self.region_button.mapToGlobal(QPoint(self.region_button.width(), 0)))

    def offer_tools(self, offered):
        """The tools, the zoom buttons and that for a composite, greyed while
        there is no image to use them on."""
        for action, tip in (*self._tool_tips.items(), *self._zoom_tips.items()):
            action.setEnabled(offered)
            action.setToolTip(tip if offered else f"{tip}\nOpen an image first")
        self.composite_action.setEnabled(offered and self.compared is None)
        why = "" if self.composite_action.isEnabled() else ITSELF_NEEDED if offered else "Open an image first"
        self.composite_action.setToolTip("\n".join(filter(None, (BUTTON_TIP, why))))
