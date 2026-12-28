"""
The tools, in a column at the left of the picture, each with its name: one of
them is in the hand. Under them the ways to look: the whole image, the Sun,
closer and farther.
"""

from PyQt5.QtCore import QPoint, QRectF, QSize, Qt
from PyQt5.QtGui import QPainter
from PyQt5.QtWidgets import (
    QAction,
    QActionGroup,
    QFrame,
    QHBoxLayout,
    QLayout,
    QMenu,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..processing.dependencies import NO_COORDINATES
from ..processing.plot_style import USUAL_DIAMETER
from ..shape_annotations import pixel_scales_deg
from ..tools import RegionMode
from ..ui.controls import ToolButton, _colour
from ..ui.errors import ITSELF_NEEDED
from ..ui.icons import icon_pixmap
from ..ui.styles import FONT_CAPTION, RADIUS_S, SPACE_S, SPACE_XS, text_font, theme_manager
from ..ui.widgets import rule
from .composite_controls import BUTTON_TIP
from .playback import APART, ENDS_MOVIE
from .tool_card import ToolCardMixin

WIDTH = 88  # of the column, with the line at its right
TOOL = QSize(80, 48)  # a button of it, 4 from both sides
ZOOM = QSize(WIDTH - 2, 28)  # the row with the per cent, which needs all there is

SUN_RADII = 1.15  # from the Sun's middle to the edge of the view "The Sun"
# A radio image shows more of the Sun than its disk: this far, in arcminutes, and
# this far from the middle of an image that does not say where the Sun is
RADIO_SUN = 30


class _SmallTool(ToolButton):
    """A tool that is its icon alone, for what every program has (− and +)."""

    SIZE = QSize(24, ZOOM.height())

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        offered = self.isEnabled()
        if offered and (self.isDown() or self.underMouse()):
            painter.setPen(Qt.NoPen)
            painter.setBrush(_colour("fill_hover" if self.isDown() else "fill"))
            painter.drawRoundedRect(QRectF(self.rect()), RADIUS_S, RADIUS_S)
        ink = "text_off" if not offered else "text" if self.underMouse() else "text_2"
        pixmap = icon_pixmap(self._icon, 14, theme_manager.palette[ink], ratio=3)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        at = QRectF((self.width() - 14) / 2, (self.height() - 14) / 2, 14, 14)
        painter.drawPixmap(at, pixmap, QRectF(pixmap.rect()))


class ZoomButton(QToolButton):
    """How close the picture is ("100%": all its width is in view). Pressed, it
    opens the ways to zoom."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ZoomButton")
        self.setText("—")
        self.setAccessibleName("Zoom")
        self.setToolTip("Zoom: how close the picture is; at 100% all its width is in view. Click for the ways to zoom")
        self.setFixedSize(ZOOM.width() - 2 * _SmallTool.SIZE.width(), ZOOM.height())

    def shown(self):
        """The text as there is room for it: of a thousand per cent and more,
        how many times that is ("12.4×")."""
        number = self.text().rstrip("%")
        return f"{int(number) / 100:.3g}×" if number.isdigit() and len(number) > 3 else self.text()

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        offered = self.isEnabled()
        if offered and (self.isDown() or self.underMouse()):
            painter.setPen(Qt.NoPen)
            painter.setBrush(_colour("fill_hover" if self.isDown() else "fill"))
            painter.drawRoundedRect(QRectF(self.rect()), RADIUS_S, RADIUS_S)
        painter.setFont(text_font(FONT_CAPTION, "medium"))
        painter.setPen(_colour("text_off" if not offered else "text" if self.underMouse() else "text_2"))
        painter.drawText(self.rect(), Qt.AlignCenter, self.shown())


class Rail(QFrame):
    """The column. In a window too low for all of it the row with the per cent
    goes first (the wheel and the keys do the same), then the Ruler and the
    Profile stand behind one button."""

    def __init__(self):
        super().__init__()
        self.setObjectName("Rail")
        self.setFixedWidth(WIDTH)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, SPACE_S, 0, SPACE_S)  # (the line at the right is the other 1)
        layout.setSpacing(SPACE_XS)
        layout.setSizeConstraint(QLayout.SetNoConstraint)  # (it gives way: see minimumSizeHint)
        layout.addStretch()
        self._parts = []  # (a widget, the steps in which it is there)
        self._step = 0

    def add(self, part, steps=(0, 1, 2)):
        """``part`` under those before it, there in these ``steps``: 0 where
        there is room for all, 2 where there is least."""
        self._parts.append((part, steps))
        self.layout().insertWidget(self.layout().count() - 1, part, 0, Qt.AlignHCenter)
        part.setVisible(0 in steps)  # (not before it has its place: it would be a window of its own)

    def _need(self, step):
        """The height of what is there in this step."""
        heights = [max(part.minimumHeight(), 1) for part, steps in self._parts if step in steps]
        return sum(heights) + (len(heights) - 1) * SPACE_XS + 2 * SPACE_S

    def sizeHint(self):
        return QSize(WIDTH, self._need(0))

    def minimumSizeHint(self):
        return QSize(WIDTH, self._need(2))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        step = next((step for step in (0, 1) if self._need(step) <= self.height()), 2)
        if step != self._step:
            self._step = step
            for part, steps in self._parts:
                part.setVisible(step in steps)


class RailMixin(ToolCardMixin):
    """Builds the tools of a pane, and goes to the places they show.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_animate_view``, ``canvas``, ``compared``, ``composite``, ``composite_action``,
    ``current_image_data``, ``current_wcs``, ``disk_is_outside``, ``image_frequency``,
    ``_nav_axes``, ``reset_view``, ``set_region_mode``, ``show_status_message``,
    ``solar_disk_auto_compute``, ``solar_disk_center``,
    ``solar_disk_diameter_arcmin``, ``sun_on_image``, ``_toggle_annotate_mode``,
    ``_toggle_profile_mode``, ``_toggle_ruler_mode``, ``_view_target``,
    ``zoom_60arcmin``, ``_zoom_about``, ``zoom_in``, ``zoom_out``
    """

    _view_before = None  # (the image's shape, the limits of the view) to go back to

    def _tool_action(self, tip, slot=None, checkable=False):
        action = QAction("", self)
        action.setToolTip(tip)
        if checkable:
            action.setCheckable(True)
        if slot is not None:
            action.triggered.connect(lambda _checked=False: slot())
        return action

    @staticmethod
    def _tool_button(action):
        button = QToolButton()
        button.setDefaultAction(action)
        button.setAccessibleName(action.toolTip().partition(" (")[0])  # ("Composite")
        button.setIconSize(QSize(16, 16))
        button.setAutoRaise(True)
        return button

    def setup_tools(self):
        """The actions of the tools and of the ways to look. Their tooltips say
        it all, "Rectangle (B): drag …": the palette reads them, too."""
        self.pan_action = self._tool_action(
            "Move (H): drag the picture, scroll to zoom, double-click to go closer. "
            "The middle button drags it with every tool",
            lambda: self.set_region_mode(RegionMode.PAN),
            checkable=True,
        )
        self.pan_action.setChecked(True)
        self.rect_action = self._tool_action(
            "Rectangle (B): drag on the picture to draw a region, and see what is in it (Shift: a square)",
            lambda: self.set_region_mode(RegionMode.RECTANGLE),
            checkable=True,
        )
        self.ellipse_action = self._tool_action(
            "Ellipse (E): drag on the picture to draw a region, and see what is in it (Shift: a circle)",
            lambda: self.set_region_mode(RegionMode.ELLIPSE),
            checkable=True,
        )
        self.ruler_action = self._tool_action(
            "Ruler (L): how far apart two places are on the sky. Click them, or drag from one to the other",
            checkable=True,
        )
        self.ruler_action.toggled.connect(self._toggle_ruler_mode)
        self.profile_action = self._tool_action(
            "Profile (P): the values along a line. Click its ends, or drag from one to the other",
            checkable=True,
        )
        self.profile_action.toggled.connect(self._toggle_profile_mode)
        self.annotate_action = self._tool_action(
            "Annotate (A): put text, arrows and shapes on the picture, and change them",
            checkable=True,
        )
        self.annotate_action.toggled.connect(self._toggle_annotate_mode)
        tools = (
            self.pan_action,
            self.rect_action,
            self.ellipse_action,
            self.ruler_action,
            self.profile_action,
            self.annotate_action,
        )
        one_of = QActionGroup(self)
        for action in tools:
            one_of.addAction(action)
        self._tool_tips = {action: action.toolTip() for action in tools}

        self.zoom_in_action = self._tool_action("Zoom in (+): closer to what is under the pointer", self.zoom_in)
        self.zoom_out_action = self._tool_action("Zoom out (-): farther away", self.zoom_out)
        self.reset_view_action = self._tool_action(
            "Whole image (R): all of it, as large as there is room for",
            lambda: self.reset_view(show_status_message=True, animate=True),
        )
        self.sun_action = self._tool_action(
            "The Sun: its whole disk, with a margin round it", self.show_the_sun
        )
        self.zoom_60arcmin_action = self._tool_action(
            "1° × 1° (1): one degree of the sky, round the middle of the view", self.zoom_60arcmin
        )
        self.one_to_one_action = self._tool_action(
            "Pixels one to one: a pixel of the image on each one of the screen", self.show_pixels_one_to_one
        )
        self.view_before_action = self._tool_action(
            "Back to the view before: where the picture was before it went to one of these", self.show_view_before
        )
        self._zoom_tips = {
            action: action.toolTip()
            for action in (
                self.zoom_in_action,
                self.zoom_out_action,
                self.reset_view_action,
                self.sun_action,
                self.zoom_60arcmin_action,
                self.one_to_one_action,
                self.view_before_action,
            )
        }

    def setup_rail(self):
        """The column at the left of the picture. Returns the widget."""
        self.setup_tools()
        rail = Rail()

        def tool(action, icon, word, **more):
            button = ToolButton(action, icon, word, **more)
            button.setFixedSize(TOOL)
            return button

        rail.add(tool(self.pan_action, "hand", "Move"))
        self.region_button = tool(self.rect_action, "region", "Region")
        rail.add(self.region_button)
        rail.add(tool(self.ruler_action, "ruler", "Ruler"), steps=(0, 1))
        rail.add(tool(self.profile_action, "profile", "Profile"), steps=(0, 1))
        self.more_tools_action = self._tool_action("More tools: the Ruler and the Profile")
        self.more_tools_button = tool(self.more_tools_action, "ellipsis", "More", more=True)
        self.more_tools_button.clicked.connect(self._offer_more_tools)
        self.more_tools_button.moreRequested.connect(self._offer_more_tools)
        rail.add(tool(self.annotate_action, "pencil", "Annotate"))
        rail.add(self.more_tools_button, steps=(2,))
        line = rule()
        line.setFixedWidth(TOOL.width())
        rail.add(line)
        whole = tool(self.reset_view_action, "maximize", "Whole image")
        sun = tool(self.sun_action, "sun", "The Sun")
        rail.add(whole)
        rail.add(sun)

        self.zoom_label = ZoomButton()
        self.zoom_label.clicked.connect(self._offer_ways_to_zoom)
        row = QWidget()
        row.setFixedSize(ZOOM)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        farther = _SmallTool(self.zoom_out_action, "minus", "Zoom out")
        closer = _SmallTool(self.zoom_in_action, "plus", "Zoom in")
        for part in (farther, self.zoom_label, closer):
            layout.addWidget(part)
        rail.add(row, steps=(0,))

        # One button for both shapes of a region: the one chosen last
        self.rect_action.toggled.connect(lambda on: on and self._hold_region_tool(self.rect_action, "region"))
        self.ellipse_action.toggled.connect(
            lambda on: on and self._hold_region_tool(self.ellipse_action, "region-ellipse")
        )
        for action, icon, word in ((self.ruler_action, "ruler", "Ruler"), (self.profile_action, "profile", "Profile")):
            action.toggled.connect(
                lambda on, action=action, icon=icon, word=word: self._hold_more_tool(on, action, icon, word)
            )
        # A movie goes on while the view is changed
        for button in (whole, sun, row):
            button.setProperty(APART, True)
        rail.setProperty(ENDS_MOVIE, True)  # (with a tool one begins something else)
        return rail

    def _hold_region_tool(self, action, icon):
        self.region_button.setDefaultAction(action)
        self.region_button.set_tool(icon, "Region")

    def _hold_more_tool(self, on, action, icon, word):
        """The button for what there is no room for is the tool in the hand, if
        it is one of these."""
        if on:
            self.more_tools_button.setDefaultAction(action)
            self.more_tools_button.set_tool(icon, word)
        elif self.more_tools_button.defaultAction() is action:
            self.more_tools_button.setDefaultAction(self.more_tools_action)
            self.more_tools_button.set_tool("ellipsis", "More")

    def _offer_more_tools(self):
        menu = QMenu(self.more_tools_button)
        for word, key, action in (("Ruler", "L", self.ruler_action), ("Profile", "P", self.profile_action)):
            entry = menu.addAction(f"{word}\t{key}")
            entry.setCheckable(True)
            entry.setChecked(action.isChecked())
            entry.triggered.connect(action.trigger)
        self._open_beside(menu, self.more_tools_button)

    def ways_to_zoom(self, parent=None):
        """The menu of the per cent."""
        menu = QMenu(parent or self.zoom_label)
        ways = (
            ("Whole image\tR", self.reset_view_action),
            ("The Sun", self.sun_action),
            ("1° × 1°\t1", self.zoom_60arcmin_action),
            ("Pixels one to one", self.one_to_one_action),
            None,
            ("Back to the view before", self.view_before_action),
        )
        for way in ways:
            if way is None:
                menu.addSeparator()
                continue
            words, action = way
            entry = menu.addAction(words)
            entry.triggered.connect(action.trigger)
            why_not = "" if action is not self.view_before_action or self._view_to_go_back_to() else (
                "The picture has not gone to one of these yet"
            )
            if action in (self.sun_action, self.zoom_60arcmin_action) and self.current_wcs is None:
                why_not = NO_COORDINATES[:1].upper() + NO_COORDINATES[1:]
            entry.setEnabled(not why_not)
            entry.setToolTip(why_not)
        menu.setToolTipsVisible(True)
        return menu

    def _offer_ways_to_zoom(self):
        self._open_beside(self.ways_to_zoom(), self.zoom_label)

    @staticmethod
    def _open_beside(menu, button):
        menu.exec_(button.mapToGlobal(QPoint(button.width() + SPACE_S, 0)))
        menu.deleteLater()

    def offer_tools(self, offered):
        """The tools, the zoom buttons and that for a composite, greyed while
        there is no image to use them on."""
        for action, tip in (*self._tool_tips.items(), *self._zoom_tips.items()):
            action.setEnabled(offered)
            action.setToolTip(tip if offered else f"{tip}\nOpen an image first")
        self.zoom_label.setEnabled(offered)
        self.more_tools_action.setEnabled(offered)
        self.composite_action.setEnabled(offered and self.compared is None)
        why = "" if self.composite_action.isEnabled() else ITSELF_NEEDED if offered else "Open an image first"
        self.composite_action.setToolTip("\n".join(filter(None, (BUTTON_TIP, why))))

    # ---------------------------------------------------------- where to look
    def remember_view(self):
        """The view is about to go to another place at once: this one is where
        "Back to the view before" goes."""
        ax = self._nav_axes()
        if ax is not None:
            self._view_before = self.current_image_data.shape, self._view_target(ax)

    def _view_to_go_back_to(self):
        """The limits of the view before, or None; those of an image of other
        pixels mean nothing here."""
        if self._view_before is None or self.current_image_data is None:
            return None
        shape, limits = self._view_before
        return limits if shape == self.current_image_data.shape else None

    def show_view_before(self):
        """Back to where the picture was; and from there back again."""
        ax, limits = self._nav_axes(), self._view_to_go_back_to()
        if ax is None:
            return
        if limits is None:
            self.show_status_message("There is no view to go back to: the picture has not gone to another place yet")
            return
        self.remember_view()
        self._animate_view(ax, *limits)
        self.show_status_message("Back to the view before")

    def show_the_sun(self):
        """The whole disk of the Sun with a margin round it. A radio image
        shows at least a degree by one round it, for there the Sun is larger
        than its disk; and round its own middle, if it does not say where the
        Sun is."""
        ax = self._nav_axes()
        if ax is None:
            return
        if self.current_wcs is None:
            self.show_status_message(f"The Sun's place is not known: {NO_COORDINATES}")
            return
        if self.solar_disk_auto_compute or self.solar_disk_center is None:
            centre, diameter, _words = self.sun_on_image()
        else:
            centre, diameter = self.solar_disk_center, self.solar_disk_diameter_arcmin
        found = centre is not None and not self.disk_is_outside(centre)
        least = RADIO_SUN if not found or self._shows_radio() else 0
        reach = max(SUN_RADII * (diameter or USUAL_DIAMETER) / 2, least) / 60
        middle = centre if found else [(count - 1) / 2 for count in self.current_image_data.shape]
        self.remember_view()
        self._animate_view(ax, *(
            (at - reach / scale, at + reach / scale) for at, scale in zip(middle, pixel_scales_deg(self.current_wcs))
        ))
        self.show_status_message(
            "Zoomed to the Sun" if found
            else "The Sun is not on this image: 1° × 1° round its middle" if centre is not None
            else "The image does not say where the Sun is: 1° × 1° round its middle"
        )

    def _shows_radio(self):
        """Whether there is a radio image in the picture."""
        return self.image_frequency() is not None or any(
            layer.frequency for layer in getattr(self.composite, "layers", ())
        )

    def show_pixels_one_to_one(self):
        """Each pixel of the image as one of the screen, about the middle of the
        view."""
        ax = self._nav_axes()
        if ax is None:
            return
        limits = self._view_target(ax)
        self.remember_view()
        factor = ax.bbox.width / abs(limits[0][1] - limits[0][0])
        self._zoom_about(ax, factor, [sum(ends) / 2 for ends in limits], animate=True)
        self.show_status_message("Pixels one to one")
