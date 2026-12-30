"""
Matplotlib canvas setup plus zoom, pan and mouse interaction.
"""

import logging
import math
import time

import numpy as np
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.colors import to_hex
from matplotlib.figure import Figure
from PyQt5.QtCore import QEvent, QObject, QPointF, QRect, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QCursor, QImage, QPainter, QPalette, QRegion
from PyQt5.QtWidgets import QWidget

from ..dialogs.form import readable_number
from ..processing.dependencies import NO_COORDINATES
from ..processing.sky_view import position_text
from ..tools import RegionMode
from ..tools.geometry import pixel_at
from ..tools.roi_stats import CanvasOverlay, RegionLayer
from ..ui.errors import say_image_needed
from .curtain import Curtain
from .picture_names import PictureNamesMixin
from .picture_notes import PictureNotesMixin
from .places import menu_path

logger = logging.getLogger(__name__)

# Zoom per wheel notch, per zoom button or + / - key press (two presses
# for a doubling), and per double-click
WHEEL_ZOOM = 1.2
STEP_ZOOM = 1.4
DOUBLE_CLICK_ZOOM = 2.0
# How long an animated zoom or key pan takes, in seconds
GLIDE_SECONDS = 0.15
# Zoom out no further than the image filling 1/MAX_ZOOM_OUT of the view
MAX_ZOOM_OUT = 2.0
# Zoom in no further than this many image pixels across the view
MIN_VIEW_PIXELS = 5
# The image keeps covering at least this fraction of the view when panned
MIN_IMAGE_IN_VIEW = 0.2
# A right-drag box smaller than this (screen pixels) does not zoom
MIN_ZOOM_BOX = 5
# Arrow keys pan by this fraction of the view
KEY_PAN_FRACTION = 0.1
# The cursor readout's state while the mouse is off the image
READOUT_HINT = "off the image"
# Arrow key -> (x, y) pan steps; Right shows more of the image to the right
_ARROW_PAN_STEPS = {
    Qt.Key_Left: (-1, 0),
    Qt.Key_Right: (1, 0),
    Qt.Key_Up: (0, 1),
    Qt.Key_Down: (0, -1),
}
# Tool key -> the canvas bar's tool it chooses: H the hand (Pan), B a box
# (Rectangle; R resets the view), E Ellipse, L a line (the Ruler), P Profile,
# A Annotate
TOOL_KEYS = {
    Qt.Key_H: "pan_action",
    Qt.Key_B: "rect_action",
    Qt.Key_E: "ellipse_action",
    Qt.Key_L: "ruler_action",
    Qt.Key_P: "profile_action",
    Qt.Key_A: "annotate_action",
}
# Redraw properly once the view has been still this long, in milliseconds
SETTLE_MS = 200
# Size of the coarse picture under the preview's newly exposed edges
OVERVIEW_PIXELS = 768


class _ViewPreview(QWidget):
    """A picture of the plot area, moved and scaled to follow the view.

    A Matplotlib redraw runs on the CPU and takes ~100 ms, too slow to follow
    the mouse. While the view moves this widget sits over the plot area showing
    the last drawn picture where the new view puts it, over a coarse picture
    of the image around it for the edges that come into view; the real redraw
    waits until the view settles.
    """

    def __init__(self, canvas):
        super().__init__(canvas)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_OpaquePaintEvent)  # (nothing under it is painted with it)
        self.hide()
        self._pixmap = None
        self._fill = QColor()
        self._target = QRectF()
        self._overview = None
        self._overview_target = QRectF()

    def show_picture(self, pixmap, rect, fill, overview):
        self._pixmap = pixmap
        self._fill = fill
        self._overview = overview
        self.setGeometry(rect)
        self.show()
        self.raise_()

    def set_target(self, target, overview_target):
        """Draw the pictures into these rects (this widget's coordinates)."""
        self._target = target
        self._overview_target = overview_target
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        # In the pixels of the screen, where a picture that is only moved (each has
        # rounding errors) is put down as it is: scaled by a hair it takes ten times as long
        ratio = self.devicePixelRatioF()
        painter.scale(1 / ratio, 1 / ratio)
        whole = QRect(0, 0, math.ceil(self.width() * ratio), math.ceil(self.height() * ratio))
        target, size = _scaled(self._target, ratio), self._pixmap.size()
        at = target.topLeft().toPoint()
        moved = max(abs(target.x() - at.x()), abs(target.y() - at.y()), abs(target.width() - size.width()),
                    abs(target.height() - size.height())) < 0.01
        covered = QRect(at, size) if moved else _inside(target)
        painter.setClipRegion(QRegion(whole) - QRegion(covered))
        painter.fillRect(whole, self._fill)
        if self._overview is not None:
            painter.drawImage(_scaled(self._overview_target, ratio), self._overview, QRectF(self._overview.rect()))
        painter.setClipping(False)
        if moved:
            painter.drawPixmap(QRect(at, size), self._pixmap)
        else:
            painter.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))
        painter.end()


def _scaled(rect, by):
    return QRectF(rect.topLeft() * by, rect.size() * by)


def _inside(rect):
    """The whole pixels that the QRectF ``rect`` covers."""
    left, top = math.ceil(rect.left()), math.ceil(rect.top())
    return QRect(left, top, math.floor(rect.right()) - left, math.floor(rect.bottom()) - top)


class _ImageCanvas(FigureCanvas):
    """The figure canvas, taking keyboard focus when clicked or scrolled on.

    It acts on the view keys itself and passes every other key on to the
    window too (Matplotlib's canvas would swallow them), so the window's own
    keys keep working while the image has focus. A tool that used the key
    sets ``key_taken``: the window does not get that one (Enter, which
    changes the selected annotation, is the window's "redraw").
    """

    key_taken = False
    plotting = False  # while the pane draws its image anew, which ends with a draw of this

    def __init__(self, figure, view_key_handler, not_seen=None):
        super().__init__(figure)
        self._view_key_handler = view_key_handler
        self._not_seen = not_seen or (lambda: False)
        self.setFocusPolicy(Qt.WheelFocus)
        self.mpl_connect("resize_event", self._no_row_less)  # (the first that hears of it)

    def _no_row_less(self, _event):
        """The figure has its size in inches: times the dots per inch 476 rows
        may be 475.99999999999994, which Matplotlib before 3.11 cuts to 475,
        and the last row of the canvas stayed blank."""
        figure = self.figure
        figure.set_size_inches(*((side + 1e-6) / figure.dpi for side in figure.bbox.max), forward=False)

    def draw_idle(self):
        # No draw of the old plot at a new size while a plot is scheduled
        # (a pane changing to or from compact as its layout changes): the
        # plot draws, and a draw of this image costs a good fraction of a
        # second on the window's thread. Nor one of a pane without an image
        if self._not_seen():
            return
        super().draw_idle()

    def _draw_idle(self):
        # Asked for before the plot under way began (by a new size, say), and
        # its turn comes in the middle of that, with half of the figure there
        if self.plotting and self._draw_pending:
            QTimer.singleShot(0, self._draw_idle)
            return
        super()._draw_idle()

    def draw(self):
        self._draw_pending = False  # (it is what was asked for till now, too)
        super().draw()

    def paintEvent(self, event):
        """The figure as it is drawn, straight from where it was drawn. (Matplotlib
        copies it for that first, and with a finer screen a second time, each time
        something on it is painted anew.)"""
        self._draw_idle()  # (if it is to be drawn)
        if not hasattr(self, "renderer"):
            # (Nothing was drawn yet, but it is this widget that says it paints all of itself:
            # till then it has the colour that the figure will have)
            painter = QPainter(self)
            painter.fillRect(event.rect(), QColor(to_hex(self.figure.get_facecolor())))
            painter.end()
            return
        drawn = self.renderer.buffer_rgba()
        high, wide = drawn.shape[:2]
        painter = QPainter(self)
        painter.eraseRect(event.rect())
        # (At a scale such as 125% the figure can be a pixel short of the canvas: no line of another colour there)
        painter.fillRect(event.rect(), QColor.fromRgbF(*self.figure.get_facecolor()))
        painter.scale(1 / self.device_pixel_ratio, 1 / self.device_pixel_ratio)
        top = int(self.figure.bbox.height) - high  # (drawn for another height it stands at the foot)
        painter.drawImage(0, top, QImage(drawn, wide, high, QImage.Format_RGBA8888))
        # (Not left to Python: an error that the drawing above has caught may keep this
        # call, and all that is in it, till the garbage is collected. The widget has other
        # memory to be painted in by then, and a painter still at work in the old one ends
        # the program.)
        painter.end()

    def keyPressEvent(self, event):
        if self._view_key_handler(event):
            return
        self.key_taken = False
        super().keyPressEvent(event)
        if self.key_taken:
            return
        event.ignore()


class _CanvasFilter(QObject):
    """Sends trackpad pinch gestures on the canvas to the tab's zoom, and has it
    say what is there when the pointer rests."""

    def __init__(self, tab):
        super().__init__(tab.canvas)
        self._tab = tab

    def eventFilter(self, obj, event):
        if (
            event.type() == QEvent.NativeGesture
            and event.gestureType() == Qt.ZoomNativeGesture
        ):
            self._tab._on_pinch(event)
            return True
        if event.type() == QEvent.ToolTip:
            self._tab.say_name_at(event)
            return True
        return False


def _wheel_steps(event):
    """Wheel notches scrolled, fractions of one on trackpads; positive is up."""
    gui = getattr(event, "guiEvent", None)
    if gui is not None and hasattr(gui, "angleDelta"):
        return gui.angleDelta().y() / 120
    return event.step


def _format_value(value, unit):
    """A pixel value for the cursor readout, e.g. ``-30.42 Jy/beam``."""
    if np.ma.is_masked(value) or not np.isfinite(value):
        return "no data"
    return f"{readable_number(value)} {unit}".strip()


def _keep_overlap(lim, lo, hi):
    """``lim`` shifted to overlap ``[lo, hi]`` by MIN_IMAGE_IN_VIEW of its width."""
    v0, v1 = lim
    lo, hi = min(lo, hi), max(lo, hi)
    if not v1 > v0:
        return lim
    need = min(MIN_IMAGE_IN_VIEW * (v1 - v0), hi - lo)
    if v1 < lo + need:
        shift = lo + need - v1
    elif v0 > hi - need:
        shift = hi - need - v0
    else:
        return lim
    return (v0 + shift, v1 + shift)


class CanvasMixin(PictureNotesMixin, PictureNamesMixin):
    """Canvas creation, zoom buttons, scroll/pinch zoom, drag panning and mouse handlers.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``annotating``, ``annotation_cursor``, ``annotation_overlays``,
    ``annotation_picture_stale``, ``composite_field``,
    ``composite_or_image``, ``composite_overview``, ``content_changed``, ``cursor_readout``,
    ``image_plot``, ``init_annotations``, ``init_canvas_menu``, ``init_region_editor``,
    ``init_measuring``, ``_in_measurement_mode``, ``_is_panning``, ``mark_composite``,
    ``measure_cursor``, ``_measure_layer``, ``move_beam``, ``nudge_chosen``, ``_overview``, ``overview_open``,
    ``own_label``, ``painted_composite``, ``place_tool_card``, ``_profile_method``,
    ``_profile_mode``, ``profile_action``, ``ruler_action``, ``_ruler_mode``,
    ``show_status_message``, ``takes_hold``, ``_toggle_ruler_mode``,
    ``_view_anim``, ``whole_extent``, ``window``, ``_zoom_timer``
    """

    series_layers = ()  # what the window Light curves has over the image (tools/series_layer.py)

    def setup_canvas(self, parent_layout):
        self.figure = Figure(figsize=(5, 5), dpi=100)
        self.current_image_data = None
        self.canvas = _ImageCanvas(
            self.figure, self.handle_view_key, lambda: self.current_image_data is None or self._plot_pending()
        )

        # No style sheet on the canvas: one makes Qt drop Matplotlib's
        # WA_OpaquePaintEvent, and then every cursor readout update repaints
        # the whole canvas, which made the Ruler and Profile preview lines lag.
        # Gaps while resizing are filled with the palette's Window colour:
        # Matplotlib sets a white palette, so take the theme's instead (an
        # empty palette inherits it, and follows theme changes).
        self.canvas.setPalette(QPalette())
        parent_layout.addWidget(self.canvas, 1)

        self.current_wcs = None
        self.psf = None
        self.current_roi = None
        self.regions = []  # see tools/roi_stats.py
        self.selected_region = None
        self._measured_data = None
        self._region_press_at = None
        self.imagename = None

        self.canvas.mpl_connect("motion_notify_event", self.on_mouse_move)
        self.canvas.mpl_connect("scroll_event", self._on_mouse_scroll)
        self.canvas.mpl_connect("button_press_event", self._on_mouse_press)
        self.canvas.mpl_connect("button_release_event", self._on_mouse_release)
        self.canvas.mpl_connect("button_press_event", self._region_press)
        self.canvas.mpl_connect("motion_notify_event", self._region_motion)
        self.canvas.mpl_connect("button_release_event", self._region_release)
        self.canvas.mpl_connect("key_press_event", self._on_region_key)
        self.init_measuring()  # (the Ruler's and the Profile's lines: tools/measuring.py)

        self._canvas_filter = _CanvasFilter(self)
        self.canvas.installEventFilter(self._canvas_filter)

        # Moving views show a picture until they settle; see _ViewPreview
        self._view_preview = _ViewPreview(self.canvas)
        self.canvas.view_preview = self._view_preview  # (the ruler's line waits for it)
        # Pictures of other images, passing before this one (core/playback.py)
        self.curtain = Curtain(self)
        # The regions, over everything else on the canvas
        self._region_layer = RegionLayer(self)
        self.init_canvas_menu()  # (before the annotations: whether one is under a click it has to know first)
        # ...and the Annotate tool's handles (tools/annotations.py)
        self.init_annotations()
        self.init_notes()
        self._mouse_at = None  # the mouse on the canvas (its pixels), while over the image
        self._cursor_at = None  # the position on the image that the readout is of
        self._drawn_view = None
        self._preview_source = None
        self._overview_source = None
        self._settle_timer = QTimer(self.canvas)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.setInterval(SETTLE_MS)
        self._settle_timer.timeout.connect(self._settle_view)
        self.canvas.mpl_connect("draw_event", self._on_canvas_drawn)
        self.canvas.mpl_connect("figure_leave_event", lambda event: self._mouse_left())
        # A resized canvas gets margins for its new size before it is drawn
        self.canvas.mpl_connect("resize_event", lambda event: self.relayout_for_size())

        self.show_empty_state()

    def _show_canvas_page(self, shown=True):
        """The canvas in place of the empty state (or back). An overview of the
        folder stays while images come and go behind it."""
        if shown:
            self.no_image = None
        stack = getattr(self, "_canvas_stack", None)
        if stack is not None and not (shown and self.overview_open()):
            stack.setCurrentIndex(1 if shown else 0)
            stack.layout().activate()  # (the canvas has its size now: an image is drawn next)
            if self.page is not None:
                self.page.show_frame()  # (an image has more round it than the start page)

    def canvas_shown(self):
        """Whether an image (or the overview of its folder) is in the place of
        the empty state."""
        return self._canvas_stack.currentIndex() > 0

    def prepare_unseen(self):
        """An image is to be drawn in this pane before it is on screen (in a
        tab behind the others): the canvas is there, and as fine as the
        screen. Matplotlib asks for that only as the canvas is first shown,
        and would then draw the image a second time."""
        self._show_canvas_page()
        self.canvas._update_pixel_ratio()

    def show_empty_state(self):
        """There is no image: the welcome page is in the canvas's place."""
        self._show_canvas_page(False)
        empty = getattr(self, "empty_canvas", None)
        if empty is not None:
            empty.refresh()
        self._mouse_at = self._cursor_at = None
        readout = getattr(self, "cursor_readout", None)
        if readout is not None:
            readout.set_state("no image")
        if hasattr(self, "show_image_context"):
            self.show_image_context(None)
        if hasattr(self, "zoom_label"):
            self.zoom_label.setText("—")

    def set_region_mode(self, mode_id, everywhere=True):
        """Pan, Rectangle or Ellipse. On a compare page the tool is the
        page's (``everywhere``): every pane takes it, so a drag means the
        same in each and the regions look the same in each."""
        self.region_mode = mode_id
        action = {
            RegionMode.PAN: "pan_action",
            RegionMode.RECTANGLE: "rect_action",
            RegionMode.ELLIPSE: "ellipse_action",
        }[mode_id]
        if hasattr(self, action):
            # (the Ruler or Profile, if checked, goes off with it)
            getattr(self, action).setChecked(True)
        # Disable ruler mode when switching to ROI/Pan
        if hasattr(self, "_ruler_mode") and self._ruler_mode:
            self._toggle_ruler_mode(False)
            if hasattr(self, "ruler_action"):
                self.ruler_action.setChecked(False)
        # ...and the Annotate tool
        if self.annotating and hasattr(self, "annotate_action"):
            self.annotate_action.setChecked(False)

        # Re-init region editor if we have an axis
        if hasattr(self, "figure") and self.figure.axes:
            self.init_region_editor()
        else:
            self.region_tool_changed()

        if everywhere:
            self.share_tool()

    def share_tool(self):
        """On a compare page the tool is the page's, whichever pane is
        active: the other panes take this pane's."""
        page = getattr(self, "page", None)
        if page is None or page.sharing_tool:
            return
        page.sharing_tool = True
        try:
            for pane in page.panes:
                if pane is not self:
                    pane.take_tool(self)
        finally:
            page.sharing_tool = False

    def take_tool(self, other):
        """Use ``other``'s tool: Pan, Rectangle, Ellipse, the Ruler, the
        Profile in its way (line or radial), or Annotate."""
        if other.annotating:
            if not self.annotating:
                self.annotate_action.setChecked(True)
        elif other._ruler_mode:
            if not self._ruler_mode:
                self.ruler_action.setChecked(True)
        elif other._profile_mode:
            self._profile_method = other._profile_method
            if not self._profile_mode:
                self.profile_action.setChecked(True)
            self.refresh_measurements()
        elif self.region_mode != other.region_mode or self._in_measurement_mode() or self.annotating:
            self.set_region_mode(other.region_mode, everywhere=False)

    # ------------------------------------------------------------------
    # Zoom and pan commands (buttons, menus, keys)
    # ------------------------------------------------------------------

    def zoom_in(self):
        self._step_zoom(1 / STEP_ZOOM, "Zoomed in")

    def zoom_out(self):
        self._step_zoom(STEP_ZOOM, "Zoomed out")

    def _step_zoom(self, factor, message):
        """Zoom about the mouse if it is over the image, else the view centre."""
        ax = self._nav_axes()
        if ax is None:
            return
        self._zoom_about(ax, factor, self._cursor_data_position(ax), animate=True)
        self.show_status_message(message)

    def centre_view(self, x, y):
        """Move the view to have the place (``x``, ``y``) in its middle."""
        ax = self._nav_axes()
        if ax is not None:
            self.remember_view()
            self._animate_view(
                ax, *((at - (high - low) / 2, at + (high - low) / 2) for at, (low, high) in zip((x, y), self._view_target(ax)))
            )

    def zoom_60arcmin(self, about=None):
        """Show one degree by one of the sky, about the middle of the view or
        the place ``about``."""
        ax = self._nav_axes()
        if ax is None:
            return
        if self.current_wcs is None:
            self.show_status_message(f"No 1° × 1° to show: {NO_COORDINATES}")
            return
        from ..shape_annotations import pixel_scales_deg

        limits = []
        about = about or [sum(ends) / 2 for ends in self._view_target(ax)]
        for middle, scale in zip(about, pixel_scales_deg(self.current_wcs)):
            limits.append((middle - 0.5 / scale, middle + 0.5 / scale))
        self.remember_view()
        self._animate_view(ax, *limits)
        self.show_status_message("Showing 1° × 1°")

    def reset_view(self, show_status_message=True, animate=False):
        """Reset the view to show the full image, of a composite the part it
        began with."""
        ax = self._nav_axes()
        if ax is None:
            return
        self._zoomed = None  # (of an image shown whole for want of the zoom before it: marks.py)

        # The image's pixels are centred on integers, so it spans N-1 + a pixel
        nx, ny = self.current_image_data.shape[:2]
        xlim, ylim = self.composite_field() or ((-0.5, nx - 0.5), (-0.5, ny - 0.5))
        if animate:
            self.remember_view()
            self._animate_view(ax, xlim, ylim)
        else:
            self._stop_view_anim()
            self._set_view(ax, xlim, ylim)
            self._settle_view()

        if show_status_message:
            self.show_status_message("Showing the whole image")

    def _plot_put_off(self):
        """Whether the last plot asked for waits: for what it needs, or for
        the canvas to have any room."""
        return getattr(self, "_plot_after_preparing", False) or getattr(self, "_plot_after_room", False)

    def _plot_pending(self):
        """Whether a plot is scheduled (``schedule_plot``) and not yet drawn."""
        if self._plot_put_off():
            return True
        timer = getattr(self, "_plot_timer", None)
        return timer is not None and timer.isActive()

    def handle_view_key(self, event):
        """Act on a view key (R, 1, C, +/-, arrows, which move what is chosen
        with its tool) or a tool key (TOOL_KEYS). True if it was one."""
        if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            return False
        key = event.key()
        if self.nudge_chosen(event):
            return True
        if key == Qt.Key_R:
            self.reset_view(animate=True)
        elif key == Qt.Key_1:
            self.zoom_60arcmin()
        elif key == Qt.Key_C:
            self.composite_or_image()
        elif key in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom_in()
        elif key == Qt.Key_Minus:
            self.zoom_out()
        elif key in _ARROW_PAN_STEPS and self.overview_open():
            self._overview.grid.go(key, event.modifiers())
        elif key in _ARROW_PAN_STEPS:
            if not self.step_by_arrow(event):
                self.pan_view(*_ARROW_PAN_STEPS[key])
        elif key in TOOL_KEYS and self.current_image_data is None:
            say_image_needed(self)  # (what is in the hand is not to be seen without one)
        elif key in TOOL_KEYS:
            # As its button: on a compare page, every pane's (a chosen tool
            # stays chosen)
            getattr(self, TOOL_KEYS[key]).trigger()
        else:
            return False
        return True

    def pan_view(self, x_steps, y_steps):
        """Glide the view by KEY_PAN_FRACTION of its size per step (arrow keys)."""
        ax = self._nav_axes()
        if ax is None:
            return
        xlim, ylim = self._view_target(ax)
        dx = (xlim[1] - xlim[0]) * KEY_PAN_FRACTION * x_steps
        dy = (ylim[1] - ylim[0]) * KEY_PAN_FRACTION * y_steps
        self._animate_view(
            ax, (xlim[0] + dx, xlim[1] + dx), (ylim[0] + dy, ylim[1] + dy)
        )

    # ------------------------------------------------------------------
    # View changes
    # ------------------------------------------------------------------

    def _nav_axes(self):
        """The image's axes, or None if there is no image to navigate."""
        if self.current_image_data is None or self.image_plot is None:
            return None
        return self.image_plot.axes

    def _view_target(self, ax):
        """Where the view is heading: the glide's end if gliding, else the view."""
        if self._view_anim is not None and self._view_anim["ax"] is ax:
            return self._view_anim["xlim"], self._view_anim["ylim"]
        return ax.get_xlim(), ax.get_ylim()

    def _cursor_data_position(self, ax):
        """Data position of the mouse if it is over the axes, else the view centre."""
        pos = self.canvas.mapFromGlobal(QCursor.pos())
        if self.canvas.rect().contains(pos):
            x, y = self.canvas.mouseEventCoords(pos)
            if ax.bbox.contains(x, y):
                return tuple(ax.transData.inverted().transform((x, y)))
        xlim, ylim = self._view_target(ax)
        return ((xlim[0] + xlim[1]) / 2, (ylim[0] + ylim[1]) / 2)

    def _zoom_about(self, ax, factor, anchor, animate):
        """Scale the view by ``factor`` (>1 zooms out), keeping ``anchor`` in place."""
        xlim, ylim = self._view_target(ax)
        factor = self._limit_zoom_factor(xlim, ylim, factor)
        if factor == 1:
            return
        x, y = anchor
        new_xlim = (x + (xlim[0] - x) * factor, x + (xlim[1] - x) * factor)
        new_ylim = (y + (ylim[0] - y) * factor, y + (ylim[1] - y) * factor)
        if animate:
            self._animate_view(ax, new_xlim, new_ylim)
        else:
            self._stop_view_anim()
            self._set_view(ax, new_xlim, new_ylim)

    def _init_box_zoom(self, ax):
        """Right-drag draws a box on ``ax`` and zooms to it, whichever tool
        is chosen."""
        from matplotlib.widgets import RectangleSelector

        old = getattr(self, "_zoom_box", None)
        if old is not None:
            old.disconnect_events()
        self._zoom_box = RectangleSelector(
            ax,
            self._zoom_to_box,
            button=[3],
            useblit=True,
            minspanx=MIN_ZOOM_BOX,
            minspany=MIN_ZOOM_BOX,
            spancoords="pixels",
            props={"facecolor": "white", "edgecolor": "white", "alpha": 0.25},
        )

    def _zoom_to_box(self, press, release):
        """Zoom so the dragged box fills the view (grown to the view's shape)."""
        ax = self._nav_axes()
        if ax is None or ax is not self._zoom_box.ax:
            return
        if None in (press.xdata, press.ydata, release.xdata, release.ydata):
            return
        # The selector reports a click as well, once it has made a box before
        if min(abs(release.x - press.x), abs(release.y - press.y)) <= MIN_ZOOM_BOX:
            return
        xlim, ylim = self._view_target(ax)
        w, h = abs(xlim[1] - xlim[0]), abs(ylim[1] - ylim[0])
        box_w = abs(release.xdata - press.xdata)
        box_h = abs(release.ydata - press.ydata)
        factor = self._limit_zoom_factor(xlim, ylim, max(box_w / w, box_h / h))
        cx = (press.xdata + release.xdata) / 2
        cy = (press.ydata + release.ydata) / 2
        # The same orientation as before (an axis may run backwards)
        half_x = (xlim[1] - xlim[0]) * factor / 2
        half_y = (ylim[1] - ylim[0]) * factor / 2
        self.remember_view()
        self._animate_view(ax, (cx - half_x, cx + half_x), (cy - half_y, cy + half_y))

    def _limit_zoom_factor(self, xlim, ylim, factor):
        """``factor`` reduced so the view stays between the zoom limits."""
        x1, x2, y1, y2 = self.image_plot.get_extent()
        img_w, img_h = abs(x2 - x1), abs(y2 - y1)
        w, h = abs(xlim[1] - xlim[0]), abs(ylim[1] - ylim[0])
        if not (w > 0 and h > 0 and img_w > 0 and img_h > 0):
            return factor
        if factor > 1:
            left, right, bottom, top = self.whole_extent()
            most = MAX_ZOOM_OUT / min(w / (right - left), h / (top - bottom))
            return min(factor, max(1.0, most))
        rows, cols = self.image_plot.get_size()
        least = MIN_VIEW_PIXELS * max(img_w / cols / w, img_h / rows / h)
        return max(factor, min(1.0, least))

    def _keep_image_in_view(self, xlim, ylim):
        """The limits shifted so that the image still covers part of the view."""
        x1, x2, y1, y2 = self.whole_extent()
        return _keep_overlap(xlim, x1, x2), _keep_overlap(ylim, y1, y2)

    def _set_view(self, ax, xlim, ylim):
        """Show ``xlim``/``ylim`` (kept partly on the image), moving the beam along."""
        xlim, ylim = self._keep_image_in_view(xlim, ylim)
        self._apply_limits(ax, xlim, ylim)

    def _apply_limits(self, ax, xlim, ylim):
        ax.set_xlim(xlim)
        ax.set_ylim(ylim)
        self.move_beam(ax)
        self._preview_view(ax)
        self._refresh_overlays()

    def _refresh_overlays(self):
        """The regions, what the window Light curves shows here and the
        Annotate tool's handles, where the view and the image put them now."""
        CanvasOverlay.refresh(self._region_layer)  # (its own tells others, too, that the regions are not the same)
        for layer in self.series_layers:
            layer.refresh()
        if self._measure_layer is not None:
            self._measure_layer.refresh()
        self.refresh_annotation_layer()
        self.place_tool_card()
        self.place_notes()

    def _preview_view(self, ax):
        """Show the new view as the last drawn picture, redrawing once it settles."""
        self._settle_timer.start()
        # (it is hidden with the canvas, while the overview is in its place)
        if self._view_preview.isHidden() and not self._start_preview(ax):
            self.canvas.draw_idle()
            return

        # Where the pictured data range lies in the new view
        xl, xr, yb, yt = self._preview_source
        (cx0, cx1), (cy0, cy1) = ax.get_xlim(), ax.get_ylim()
        bx0, by0, bw, bh = ax.bbox.bounds
        fig_h = self.canvas.figure.bbox.height
        dpr = self.canvas.device_pixel_ratio
        origin = self._view_preview.geometry().topLeft()

        def to_widget(x, y):
            px = bx0 + (x - cx0) / (cx1 - cx0) * bw
            py = fig_h - (by0 + (y - cy0) / (cy1 - cy0) * bh)
            return QPointF(px / dpr - origin.x(), py / dpr - origin.y())

        target = QRectF(to_widget(xl, yt), to_widget(xr, yb))
        overview_target = QRectF()
        if self._overview_source is not None:
            oxl, oxr, oyb, oyt = self._overview_source
            overview_target = QRectF(to_widget(oxl, oyt), to_widget(oxr, oyb))
        self._view_preview.set_target(target, overview_target)

    def _start_preview(self, ax):
        """Take the picture of the plot area. False if there is none to take."""
        dpr = self.canvas.device_pixel_ratio
        bx0, by0, bw, bh = ax.bbox.bounds
        fig_h = self.canvas.figure.bbox.height
        # All that is inside the frame, which stays put: a pixel left out, and an edge of
        # the picture would stay with it
        left, top, right, foot = (round(edge / dpr, 3) for edge in self._inside_the_frame(ax))
        left, top, right, foot = math.ceil(left), math.ceil(top), math.floor(right), math.floor(foot)
        rect = QRect(left, top, right - left, foot - top)
        if rect.width() <= 0 or rect.height() <= 0:
            return False

        # Grabbing finishes any pending draw first, which updates _drawn_view;
        # the regions stay out of the picture (they follow the view
        # themselves), as does what else lies over the canvas
        layers = [
            self._region_layer, *self.series_layers, self._measure_layer, *self.annotation_overlays(), *self.notes_on_picture(),
        ]
        over = [w for w in layers if w is not None and w.isVisible()]
        for widget in over:
            widget.hide()
        pixmap = self.canvas.grab(rect)
        for widget in over:
            widget.show()
        drawn = self._drawn_view
        if drawn is None or drawn[0] is not ax:
            return False
        (dx0, dx1), (dy0, dy1) = drawn[1], drawn[2]
        if not (dx1 != dx0 and dy1 != dy0):
            return False

        # The data range the picture shows
        def to_data(px, py):
            return (
                dx0 + (px * dpr - bx0) / bw * (dx1 - dx0),
                dy0 + (fig_h - py * dpr - by0) / bh * (dy1 - dy0),
            )

        xl, yt = to_data(rect.left(), rect.top())
        xr, yb = to_data(rect.left() + rect.width(), rect.top() + rect.height())
        self._preview_source = (xl, xr, yb, yt)
        overview, self._overview_source = self._overview_picture(ax)
        self._view_preview.show_picture(
            pixmap, rect, QColor.fromRgbF(*ax.get_facecolor()), overview
        )
        self._refresh_overlays()
        return True

    def _inside_the_frame(self, ax):
        """The plot area without the line round it, in pixels of the screen: its left and
        its top edge, its right and its foot. (Matplotlib draws a line on whole pixels: it
        rounds the place, and one of an odd width is half a pixel right of that and below.)"""
        frame = ax.coords.frame if hasattr(ax, "coords") else ax.spines["left"]
        wide = frame.get_linewidth() * self.figure.dpi / 72
        aside = math.floor(wide + 0.5) % 2 / 2
        high = int(self.figure.bbox.height)
        x0, y0, x1, y1 = ax.bbox.extents
        left, top, right, foot = (math.floor(edge + 0.5) + aside for edge in (x0, high - y1, x1, high - y0))
        return tuple(math.floor(edge + 0.5) for edge in (left + wide / 2, top + wide / 2, right - wide / 2, foot - wide / 2))

    def _overview_picture(self, ax):
        """A coarse picture of the image within a view's width/height of the view,
        and the data range it covers; (None, None) if there is none to make."""
        im = self.image_plot
        A = im.get_array()
        # (nor of the image that is not the one on screen: core/playback.py)
        if A is None or A.ndim != 2 or im.origin != "lower" or self.passing is not None:
            return None, None
        if self.painted_composite() is not None:
            return self.composite_overview(ax)
        rows, cols = A.shape
        x1, x2, y1, y2 = im.get_extent()
        dx, dy = (x2 - x1) / cols, (y2 - y1) / rows
        (vx0, vx1), (vy0, vy1) = sorted(ax.get_xlim()), sorted(ax.get_ylim())
        w, h = vx1 - vx0, vy1 - vy0
        j0 = int(np.clip(np.floor((vx0 - w - x1) / dx), 0, cols))
        j1 = int(np.clip(np.ceil((vx1 + w - x1) / dx), 0, cols))
        i0 = int(np.clip(np.floor((vy0 - h - y1) / dy), 0, rows))
        i1 = int(np.clip(np.ceil((vy1 + h - y1) / dy), 0, rows))
        if j1 <= j0 or i1 <= i0:
            return None, None

        step = max(1, int(np.ceil(max(j1 - j0, i1 - i0) / OVERVIEW_PIXELS)))
        rgba = im.to_rgba(A[i0:i1:step, j0:j1:step], bytes=True)
        # Image rows run bottom-up, QImage rows top-down
        rgba = np.ascontiguousarray(rgba[::-1])
        height, width = rgba.shape[:2]
        image = QImage(
            rgba.data, width, height, 4 * width, QImage.Format_RGBA8888
        ).copy()
        # Each sample stands for the step x step block it starts
        source = (
            x1 + j0 * dx,
            x1 + (j0 + width * step) * dx,
            y1 + i0 * dy,
            y1 + (i0 + height * step) * dy,
        )
        return image, source

    def _settle_view(self):
        """Redraw properly; the picture goes away when the drawing is done.
        The page hears of the settled view (the other panes may follow)."""
        self._settle_timer.stop()
        if not self._view_preview.isHidden():
            self.mark_composite()
            self.canvas.draw_idle()
        page = getattr(self, "page", None)
        if page is not None:
            page.sync.view_settled(self)

    def view_moves(self):
        """Whether the view is on its way: glides, is dragged, or has yet to
        be drawn where it came to."""
        return self._is_panning or any(
            timer.isActive() for timer in (self._zoom_timer, self._settle_timer)
        ) or not self._view_preview.isHidden()

    def _on_canvas_drawn(self, event):
        ax = self._nav_axes()
        self._drawn_view = (ax, ax.get_xlim(), ax.get_ylim()) if ax else None
        self.curtain.redrawn()
        self._view_preview.hide()
        self.annotation_picture_stale()
        self.find_legend(ax)
        self.say_what_is_shown()
        self._refresh_overlays()
        self.content_changed.emit()
        self._show_zoom(ax)
        self._refresh_cursor()
        page = getattr(self, "page", None)
        if page is not None:
            page.pane_drawn(self)

    def _mouse_left(self):
        """The mouse left the canvas. (What was under it can be read a while
        longer, and a click on the next image's button refreshes it.)"""
        self._mouse_at = None
        self._cursor_left()
        self.cursor_readout.pointer_left()

    def _cursor_left(self):
        """The mouse left the image: no crosshair in the other panes."""
        page = getattr(self, "page", None)
        if page is not None:
            page.sync.cursor_left()

    def mouse_position(self):
        """The position on the image that is under the mouse, or None."""
        ax = self._nav_axes()
        if ax is None or self._mouse_at is None:
            return None
        x, y = self._mouse_at
        x0, y0, x1, y1 = ax.bbox.extents  # (empty in a pane that has no size yet)
        if not (x0 < x1 and y0 < y1 and x0 <= x <= x1 and y0 <= y <= y1):
            return None
        return tuple(ax.transData.inverted().transform((x, y)))

    def _refresh_cursor(self):
        """The readout again, of the image as it is drawn now (another file,
        plane, unit or view): of what is under the mouse, or, once the mouse
        has left, of the position it named last."""
        ax = self._nav_axes()
        if ax is None or self._mouse_at is None and self._cursor_at is None:
            return
        at = self.mouse_position()
        if at is None and self._mouse_at is None and pixel_at(*self._cursor_at, self.current_image_data.shape):
            at = self._cursor_at
        if at is not None:
            self._show_cursor_at(ax, *at)
        else:
            self._no_cursor()

    def _no_cursor(self):
        """Nothing to read out: the mouse is not over the image."""
        self._cursor_at = None
        if self.composite is not None:
            self.show_layer_values()
        self.cursor_readout.set_state(READOUT_HINT)

    def _show_zoom(self, ax):
        """The toolbar's zoom readout: the image's width over the view's."""
        label = getattr(self, "zoom_label", None)
        if label is None:
            return
        if ax is None or self.current_image_data is None:
            label.setText("—")
            return
        width = self.current_image_data.shape[0]  # planes are [x, y]
        x0, x1 = ax.get_xlim()
        shown = abs(x1 - x0)
        if shown > 0 and width:
            label.setText(f"{round(100 * width / shown):d}%")

    def _animate_view(self, ax, xlim, ylim):
        """Glide to ``xlim``/``ylim`` over GLIDE_SECONDS, easing out. Not to a
        place that this image's sky does not have: its pixels are no numbers."""
        xlim, ylim = self._keep_image_in_view(xlim, ylim)
        if not np.isfinite([*xlim, *ylim]).all():
            return
        self._view_anim = {
            "ax": ax,
            "from": (ax.get_xlim(), ax.get_ylim()),
            "xlim": xlim,
            "ylim": ylim,
            "start": time.perf_counter(),
        }
        if not self._zoom_timer.isActive():
            self._zoom_timer.start(16)

    def _perform_zoom_step(self):
        """Timer callback: move the view along the glide by elapsed time."""
        anim = self._view_anim
        if anim is None or self._nav_axes() is not anim["ax"]:
            # Finished, or the figure was redrawn for another image
            self._stop_view_anim()
            self._settle_view()
            return

        t = min(1.0, (time.perf_counter() - anim["start"]) / GLIDE_SECONDS)
        ease = 1 - (1 - t) ** 3
        (from_x, from_y) = anim["from"]
        xlim = [a + (b - a) * ease for a, b in zip(from_x, anim["xlim"])]
        ylim = [a + (b - a) * ease for a, b in zip(from_y, anim["ylim"])]
        self._apply_limits(anim["ax"], xlim, ylim)

        if t >= 1:
            self._stop_view_anim()

    def _stop_view_anim(self):
        """Stop a glide where it is."""
        self._zoom_timer.stop()
        self._view_anim = None

    def end_glide(self):
        """The view is where it is going to, and so are the panes that follow it:
        what is copied or saved right after a command shows none on its way."""
        ax = self._nav_axes()
        if ax is None:
            return
        if self._view_anim is not None:
            goal = self._view_target(ax)
            self._stop_view_anim()
            self._apply_limits(ax, *goal)
        if self._settle_timer.isActive():
            self._settle_view()

    # ------------------------------------------------------------------
    # Mouse
    # ------------------------------------------------------------------

    def _in_pan_mode(self):
        return (
            getattr(self, "region_mode", None) == RegionMode.PAN
            and not self._in_measurement_mode()
            and not self.annotating
        )

    def on_mouse_move(self, event):
        ax = self._nav_axes()
        over = ax is not None and event.inaxes is ax  # (the colorbar is axes too)
        self._mouse_at = tuple(ax.transData.transform((event.xdata, event.ydata))) if over else None
        if self._is_panning:
            self._pan_to_mouse(event)
            return

        if self.current_image_data is None:
            self.cursor_readout.set_state("no image")
            return

        if not over:
            self._no_cursor()
            self.canvas.setCursor(Qt.ArrowCursor)
            self._cursor_left()
            return

        cursor = self.region_cursor(event)  # (in the order in which a press goes to them)
        if cursor is None:
            cursor = self.measure_cursor(event)
        if cursor is None:
            cursor = self.annotation_cursor(event)
        if cursor is None:
            cursor = Qt.OpenHandCursor if self._in_pan_mode() else Qt.CrossCursor
        self.canvas.setCursor(cursor)

        page = getattr(self, "page", None)
        if page is not None:
            page.sync.cursor_moved(self, event.xdata, event.ydata)
        self._show_cursor_at(ax, event.xdata, event.ydata)

    def _show_cursor_at(self, ax, x, y):
        """The readout of the position (``x``, ``y``): the pixel it is in,
        its sky coordinates and that pixel's value, with the unit. Off the
        image (its border, a view wider than it) there are the coordinates
        alone."""
        self._cursor_at = x, y
        if self.composite is not None:
            self.show_layer_values(x, y)
        world = ""
        if hasattr(ax, "coords"):  # (an image without a sky frame has only its pixels)
            try:
                world = position_text(ax.wcs, x, y)
            except Exception as e:
                logger.debug(f"No coordinates at ({x}, {y}): {e}")
        pixel = pixel_at(x, y, self.current_image_data.shape)
        if pixel is None:
            self.cursor_readout.show_cursor("", world, "", state=READOUT_HINT)
            return
        if self.passing is not None:  # (the values are of the pane's own image)
            self.cursor_readout.show_cursor(f"{pixel[0]}, {pixel[1]}", world, "")
            return
        value = _format_value(self.current_image_data[pixel], self.value_unit())
        # With a radial filter drawn, or the background taken away, the
        # image's own value comes first and the drawn one after it (a
        # composite is of the images as they are)
        drawn = self.display_data()
        if drawn is not self.current_image_data and self.painted_composite() is None:
            mark = {"off": "less background", "ratio": "× median"}.get(self.radial_filter, "σ")
            value = f"{value}  ({_format_value(drawn[pixel], '')} {mark})"
        self.cursor_readout.show_cursor(f"{pixel[0]}, {pixel[1]}", world, value, state=self.own_label())

    def _on_mouse_press(self, event):
        """Start a drag pan (middle button, or left in Pan mode); double-click zooms."""
        ax = self._nav_axes()
        if ax is None or event.inaxes is not ax:
            return

        pan_mode = self._in_pan_mode()
        if event.button == 1 and pan_mode and self.takes_hold(event):
            return  # (of something drawn, not of the picture)
        if event.button == 1 and pan_mode and event.dblclick:
            shift = "shift" in getattr(event, "modifiers", ())
            factor = DOUBLE_CLICK_ZOOM if shift else 1 / DOUBLE_CLICK_ZOOM
            self._zoom_about(ax, factor, (event.xdata, event.ydata), animate=True)
            return

        if event.button == 2 or (event.button == 1 and pan_mode):
            self._stop_view_anim()
            self._is_panning = True
            self._pan_button = event.button
            self._pan_last_px = (event.x, event.y)
            self.canvas.setCursor(Qt.ClosedHandCursor)

    def _pan_to_mouse(self, event):
        """Move the view with the mouse so the grabbed point stays under it."""
        ax = self._nav_axes()
        if ax is None or event.x is None:
            self._is_panning = False
            return

        dx_px = event.x - self._pan_last_px[0]
        dy_px = event.y - self._pan_last_px[1]
        self._pan_last_px = (event.x, event.y)
        if not (dx_px or dy_px):
            return

        xlim, ylim = ax.get_xlim(), ax.get_ylim()
        dx = dx_px * (xlim[1] - xlim[0]) / ax.bbox.width
        dy = dy_px * (ylim[1] - ylim[0]) / ax.bbox.height
        self._set_view(ax, (xlim[0] - dx, xlim[1] - dx), (ylim[0] - dy, ylim[1] - dy))

    def _on_mouse_release(self, event):
        """Finish a drag pan."""
        if not self._is_panning or event.button != self._pan_button:
            return

        self._is_panning = False
        self._settle_view()

        if event.inaxes:
            self.canvas.setCursor(
                Qt.OpenHandCursor if self._in_pan_mode() else Qt.CrossCursor
            )
        else:
            self.canvas.setCursor(Qt.ArrowCursor)

    def _scroll_zooms(self):
        """Whether scrolling and pinching zoom the image (a switch of
        Preferences, which stays off once it is switched off: the status bar
        says so)."""
        switch = getattr(self.window(), "scroll_zoom_action", None)
        if switch is None or switch.isChecked():
            return True
        self.show_status_message(f"Scroll to zoom is off ({menu_path('preferences')}, Images)", timeout=2000, flush=False)
        return False

    def _on_mouse_scroll(self, event):
        """Zoom about the mouse: a glide per wheel notch, directly for trackpads."""
        if not self._scroll_zooms():
            return

        ax = self._nav_axes()
        if ax is None or event.inaxes is not ax:
            return

        steps = _wheel_steps(event)
        if not steps:
            return

        # Trackpads send many small steps; gliding each would lag behind the fingers
        animate = abs(steps) >= 1 and not self._is_panning
        self._zoom_about(
            ax, WHEEL_ZOOM ** -steps, (event.xdata, event.ydata), animate=animate
        )

    def _on_pinch(self, event):
        """Trackpad pinch: zoom about the fingers."""
        if not self._scroll_zooms():
            return
        ax = self._nav_axes()
        if ax is None:
            return
        x, y = self.canvas.mouseEventCoords(event)
        if not ax.bbox.contains(x, y):
            return
        anchor = tuple(ax.transData.inverted().transform((x, y)))
        factor = 1 / max(0.1, 1 + event.value())
        self._zoom_about(ax, factor, anchor, animate=False)
