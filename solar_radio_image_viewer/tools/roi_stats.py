"""
ROI statistics tool for SolarViewer.
"""

import itertools
import logging
import math

import numpy as np
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from PyQt5.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QWidget,
)

from ..shape_annotations import pixel_scales_deg, world_degrees
from ..dialogs.form import canvas_ground, field_label, readable_number, stat_row
from ..processing.regions import region_pixels, statistics
from ..ui.busy import busy
from ..ui.geometry import fit_to_screen
from ..ui.plot_theme import style_figure
from ..ui.styles import FONT_SMALL, SPACE_M, set_hand_cursor, theme_manager
from ..ui.widgets import button_bar, dialog_layout
from .geometry import HANDLES, TURN_STEP, handle_points
from .geometry import turned as _turned
from .preview import contrast_colors

logger = logging.getLogger(__name__)

# The histogram redraws this long after the last change of its bins
HISTOGRAM_SETTLE_MS = 150
# The most points the Poisson curve is worked out at
POISSON_POINTS = 2000
NO_REGION_HINT = "No selection. Draw a rectangle or ellipse on the image."
# A drag shorter than this (screen pixels) either way is a click
CLICK_PX = 3


def _place(centre, width, height, turn=""):
    """What the Statistics tab says of where a region is: its ``centre`` in
    the image's frame, and its size in arcsec."""
    return f"Centre: {centre}\nSize: {width:.1f}″ × {height:.1f}″{turn}"


def pixel_count(size, measured):
    """How many pixels, and how many of them are blank: "1,681 pixels, 37 blank"."""
    text = f"{size:,} pixel{'s' * (size != 1)}"
    if measured == size:
        return text
    return text + (", all blank" if not measured else f", {size - measured:,} blank")


def shift_held(event):
    """Whether Shift is down for the Matplotlib mouse ``event``: by the
    mouse event itself, so that it counts wherever the keyboard focus is."""
    gui = getattr(event, "guiEvent", None)
    if gui is not None and hasattr(gui, "modifiers"):
        return bool(gui.modifiers() & Qt.ShiftModifier)
    return "shift" in (event.key or "")
# The selected region's handles: their size, and how near the mouse must be
# to grab one (screen pixels)
HANDLE_PX = 7
GRAB_PX = 6
# The selected region's round handle, which turns it: how far out from its
# box it is and its radius (screen pixels); Shift turns it by TURN_STEP
TURN_PX = 22
TURN_RADIUS = 4.5
_keys = itertools.count(1)
_turn_cursors = {}


class RegionMode:
    RECTANGLE = 0
    ELLIPSE = 1
    PAN = 2


def _box(corners):
    """``corners`` (x1, y1, x2, y2) in order: low x and y first."""
    x1, y1, x2, y2 = (float(v) for v in corners)
    return (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))


def _centre(corners):
    x1, y1, x2, y2 = corners
    return ((x1 + x2) / 2, (y1 + y2) / 2)


class Region:
    """A rectangle or ellipse on a pane: ``shape`` ("rect" or "ellipse") in
    the box with ``corners`` (x1, y1, x2, y2), in pixels of the image,
    turned ``angle`` degrees anticlockwise about the box's centre. Its
    copies in linked panes share its ``key``."""

    __slots__ = ("shape", "corners", "key", "angle")

    def __init__(self, shape, corners, key=None, angle=0.0):
        self.shape = shape
        self.corners = _box(corners)
        self.key = key if key is not None else next(_keys)
        self.angle = float(angle)

    def outline(self, corners=None, angle=None):
        """The outline as points (pixels of the image), closed; in the box
        ``corners`` turned by ``angle`` instead of its own if given (while
        it is dragged)."""
        return region_outline(self.shape, corners or self.corners, self.angle if angle is None else angle)

    def contains(self, x, y):
        x1, y1, x2, y2 = self.corners
        cx, cy = _centre(self.corners)
        ((x, y),) = _turned([(x, y)], (cx, cy), -self.angle)  # (into its own frame)
        if self.shape == "rect":
            return x1 <= x <= x2 and y1 <= y <= y2
        a, b = (x2 - x1) / 2, (y2 - y1) / 2
        return a > 0 and b > 0 and ((x - cx) / a) ** 2 + ((y - cy) / b) ** 2 <= 1

    def on_image(self, size):
        """Whether any of it can be on an image of ``size`` [x, y] pixels."""
        xs, ys = zip(*self.outline())
        return max(xs) > -0.5 and min(xs) < size[0] - 0.5 and max(ys) > -0.5 and min(ys) < size[1] - 0.5

    def area(self):
        x1, y1, x2, y2 = self.corners
        return (x2 - x1) * (y2 - y1)


def region_outline(shape, corners, angle=0.0):
    x1, y1, x2, y2 = corners
    if shape == "rect":
        points = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    else:
        t = np.linspace(0, 2 * np.pi, 120, endpoint=False)
        cx, cy, a, b = (x1 + x2) / 2, (y1 + y2) / 2, abs(x2 - x1) / 2, abs(y2 - y1) / 2
        points = list(zip(cx + a * np.cos(t), cy + b * np.sin(t)))
    return _turned(points, _centre(corners), angle)


def resized(corners, handle, x, y, angle=0.0):
    """The box ``corners`` (of a region turned by ``angle``) with the sides
    that ``handle`` moves taken to (x, y) and the others where they are; it
    may turn over."""
    x1, y1, x2, y2 = corners
    centre = _centre(corners)
    # In the region's own frame, where its box is upright
    ((x, y),) = _turned([(x, y)], centre, -angle)
    xs, ys = [x1, x2], [y1, y2]
    hx, hy = HANDLES[handle]
    if hx is not None:
        xs[hx] = x
    if hy is not None:
        ys[hy] = y
    if not angle:
        return (xs[0], ys[0], xs[1], ys[1])
    # The box's new centre, back in the image, turned about the old one
    ((cx, cy),) = _turned([((xs[0] + xs[1]) / 2, (ys[0] + ys[1]) / 2)], centre, angle)
    half_w, half_h = abs(xs[1] - xs[0]) / 2, abs(ys[1] - ys[0]) / 2
    return (cx - half_w, cy - half_h, cx + half_w, cy + half_h)


def turned_to(region, start, now, snap=False):
    """``region``'s angle once its round handle is dragged from ``start``
    to ``now`` (pixels of the image), in TURN_STEP steps with ``snap``; in
    (-180, 180]."""
    cx, cy = _centre(region.corners)
    angle = region.angle + math.degrees(
        math.atan2(now[1] - cy, now[0] - cx) - math.atan2(start[1] - cy, start[0] - cx)
    )
    if snap:
        angle = round(angle / TURN_STEP) * TURN_STEP
    angle = -((-angle + 180) % 360 - 180)  # (-180, 180]
    return 0.0 if abs(angle) < 1e-9 else angle


def turn_cursor(dpr):
    """The cursor over the round handle: a curved arrow, light over dark."""
    key = round(dpr * 100)
    cursor = _turn_cursors.get(key)
    if cursor is not None:
        return cursor
    size = 24
    pixmap = QPixmap(round(size * dpr), round(size * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    # Three quarters of a circle, from the top round to the left, clockwise
    arc = QPainterPath()
    box = QRectF(5.5, 5.5, 13, 13)
    arc.arcMoveTo(box, 90)
    arc.arcTo(box, 90, -270)
    # Its head at the left, pointing up
    head = QPolygonF([QPointF(5.5, 7.5), QPointF(2.0, 12.5), QPointF(9.0, 12.5)])
    for colour, width in ((QColor(0, 0, 0, 200), 3.6), (QColor(255, 255, 255), 1.6)):
        painter.setPen(QPen(colour, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(arc)
        painter.setBrush(colour)
        painter.drawPolygon(head)
    painter.end()
    cursor = _turn_cursors[key] = QCursor(pixmap)  # (the hot spot in the middle)
    return cursor


class CanvasOverlay(QWidget):
    """A layer over a pane's canvas, the size of it, that the mouse goes
    through: what is drawn on it in Qt lies over the image where it is in
    pixels of the image, and is painted again without the Matplotlib figure
    being drawn."""

    def __init__(self, tab):
        super().__init__(tab.canvas)
        self._tab = tab
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        tab.canvas.installEventFilter(self)
        self.setGeometry(tab.canvas.rect())
        self.show()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self.setGeometry(watched.rect())
        return False

    def refresh(self):
        """Paint again (what is on it, the view or the image changed)."""
        self.raise_()
        self.update()  # (the whole layer: a part would repaint a part of the canvas)

    def to_widget(self, points):
        """Points in pixels of the image to this layer's (logical) pixels."""
        tab = self._tab
        ax = tab._nav_axes()
        dpr = tab.canvas.device_pixel_ratio
        fig_h = tab.canvas.figure.bbox.height
        return [QPointF(px / dpr, (fig_h - py) / dpr) for px, py in ax.transData.transform(points)]

    def from_display(self, px, py):
        """A point in Matplotlib's display pixels in this layer's."""
        canvas = self._tab.canvas
        dpr = canvas.device_pixel_ratio
        return QPointF(px / dpr, (canvas.figure.bbox.height - py) / dpr)

    def axes_rect(self):
        """The plot area in this layer's pixels: what is drawn is kept to it."""
        x0, y0, w, h = self._tab._nav_axes().bbox.bounds
        return QRectF(self.from_display(x0, y0 + h), self.from_display(x0 + w, y0))

    def shown_handles(self, corners, angle=0.0):
        """The handles shown on a box ``corners`` turned by ``angle``, as
        (index, point in this layer); the side handles only when the box is
        long enough on screen for them."""
        points = self.to_widget(handle_points(corners, angle))
        width = math.hypot(points[1].x() - points[0].x(), points[1].y() - points[0].y())
        height = math.hypot(points[3].x() - points[0].x(), points[3].y() - points[0].y())
        room = 4 * HANDLE_PX
        shown = []
        for index, point in enumerate(points):
            hx, hy = HANDLES[index]
            if (hx is None and width < room) or (hy is None and height < room):
                continue
            shown.append((index, point))
        return shown

    def turn_handle(self, corners, angle):
        """Where a region's round handle is in this layer, and the middle of
        the side of its box it stands out from: the side at the top when
        the region is upright."""
        cx, cy = _centre(corners)
        x1, y1, x2, y2 = corners
        low, high = self.to_widget([(cx, y1), (cx, y2)])
        top = y2 if high.y() <= low.y() else y1  # (an axis may run either way)
        centre, foot = self.to_widget(_turned([(cx, cy), (cx, top)], (cx, cy), angle))
        dx, dy = foot.x() - centre.x(), foot.y() - centre.y()
        length = math.hypot(dx, dy)
        if length < 1e-6:
            dx, dy, length = 0.0, -1.0, 1.0
        return QPointF(foot.x() + dx / length * TURN_PX, foot.y() + dy / length * TURN_PX), foot

    def draw_handles(self, painter, corners, angle, line, halo, indexes=None, knob=True):
        """The handles of a box (those in ``indexes``, or all that show),
        and with ``knob`` the round one that turns it, on a stalk."""
        if knob:
            knob_at, foot = self.turn_handle(corners, angle)
            painter.setPen(QPen(halo, 3.0, Qt.SolidLine, Qt.FlatCap))
            painter.drawLine(foot, knob_at)
            painter.setPen(QPen(line, 1.0, Qt.SolidLine, Qt.FlatCap))
            painter.drawLine(foot, knob_at)
        painter.setPen(QPen(halo, 1.0))
        painter.setBrush(line)
        half = HANDLE_PX / 2
        for index, point in self.shown_handles(corners, angle):
            if indexes is None or index in indexes:
                painter.drawRect(QRectF(point.x() - half, point.y() - half, HANDLE_PX, HANDLE_PX))
        if knob:
            painter.drawEllipse(knob_at, TURN_RADIUS, TURN_RADIUS)


class RegionLayer(CanvasOverlay):
    """A pane's regions, drawn in Qt over its canvas.

    Drawing, selecting, moving or deleting a region, or moving the view,
    repaints this layer alone; the Matplotlib figure is never redrawn for
    it. Each region is a thin line over a soft halo, in the colours that
    contrast with the image. With the Rectangle or Ellipse tool, the
    selected region is drawn stronger, faintly filled, with handles to
    resize it and a round one to turn it; with the other tools every region
    looks the same. The RMS box is on it, dashed, while its window is open.
    """

    def __init__(self, tab):
        super().__init__(tab)
        self.preview = None  # (shape, corners) of a region being drawn
        self.edited = None  # (region, corners, angle) of a region being moved, resized or turned
        self.rms_box = None  # (x1, x2, y1, y2) while its window is open
        tab.canvas.region_layer = self  # (the canvas's other overlays raise it)

    def paintEvent(self, event):
        tab = self._tab
        ax = tab._nav_axes()
        if ax is None or not (tab.regions or self.preview or self.rms_box):
            return
        clip = self.axes_rect()
        line, halo = (QColor(c) for c in contrast_colors(tab))
        selected = tab.selected_region if tab._region_tool() else None
        edited, edited_corners, edited_angle = self.edited or (None, None, None)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setClipRect(clip)
        for region in tab.regions:
            if region is not selected:
                if region is edited:
                    points = region.outline(edited_corners, edited_angle)
                else:
                    points = region.outline()
                self._outline(painter, points, line, halo, strong=False)
        if selected is not None:
            if selected is edited:
                corners, angle = edited_corners, edited_angle
            else:
                corners, angle = selected.corners, selected.angle
            self._outline(painter, selected.outline(corners, angle), line, halo, strong=True)
            if selected.shape == "ellipse":
                # The box the handles are on, faintly
                faint = QColor(line)
                faint.setAlphaF(0.35)
                painter.setPen(QPen(faint, 1.0))
                painter.setBrush(Qt.NoBrush)
                painter.drawPolygon(QPolygonF(self.to_widget(region_outline("rect", corners, angle))))
            # Its handles, and the round one that turns it on a stalk from its box
            self.draw_handles(painter, corners, angle, line, halo)
        if self.preview is not None:
            self._outline(painter, region_outline(*self.preview), line, halo, strong=True)
        if self.rms_box is not None:
            self._draw_rms_box(painter, line, halo)
        painter.end()

    def _draw_rms_box(self, painter, line, halo):
        """The RMS box round its pixels, with its name."""
        x1, x2, y1, y2 = (v - 0.5 for v in self.rms_box)
        box = QRectF(*self.to_widget([(x1, y1), (x2, y2)])).normalized()
        painter.setBrush(Qt.NoBrush)
        for colour, width in ((halo, 3.2), (line, 1.4)):
            painter.setPen(QPen(colour, width, Qt.CustomDashLine, Qt.FlatCap))
            pen = painter.pen()
            pen.setDashPattern([5 / width, 4 / width])  # (the same dashes, whatever the width)
            painter.setPen(pen)
            painter.drawRect(box)
        name = QPainterPath()
        name.addText(box.left() + 6, box.top() + 6 + painter.fontMetrics().ascent(), self.font(), "RMS box")
        painter.strokePath(name, QPen(halo, 3.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.fillPath(name, line)

    def _outline(self, painter, points, line, halo, strong):
        """A region's outline: a thin line over a soft halo; ``strong`` (the
        selected region, or one being drawn) is a little heavier and
        faintly filled."""
        path = QPainterPath()
        path.addPolygon(QPolygonF(self.to_widget(points)))
        path.closeSubpath()
        width = 1.6 if strong else 1.2
        if strong:
            fill = QColor(line)
            fill.setAlphaF(0.1)
            painter.fillPath(path, fill)
        shadow = QColor(halo)
        shadow.setAlphaF(0.55)
        painter.strokePath(path, QPen(shadow, width + 2.0, Qt.SolidLine, Qt.RoundCap, Qt.MiterJoin))
        colour = QColor(line)
        colour.setAlphaF(1.0 if strong else 0.85)
        painter.strokePath(path, QPen(colour, width, Qt.SolidLine, Qt.RoundCap, Qt.MiterJoin))


class RoiStatsMixin:
    """ROI selection (rectangle/ellipse), ROI statistics and the ROI histogram.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``canvas``, ``current_image_data``, ``current_wcs``, ``info_label``,
    ``_in_measurement_mode``, ``_is_already_hpc``, ``_nav_axes``, ``parent``,
    ``region_mode``, ``_region_layer``, ``region_links_dot``,
    ``remember_change``, ``settings_windows``, ``_region_uses``, ``regions``,
    ``selected_region``, ``show_status_message``, ``stats_table``
    """

    def show_roi_stats(self, roi, place=""):
        """Show the statistics of a region's pixels ``roi``, under what
        says where it is (``place``)."""
        self._roi_values = roi  # (for the histogram: an ellipse's pixels, not its box's)
        found, measured = statistics(roi)
        count = pixel_count(np.size(roi), measured)
        self.info_label.setText(f"{place} · {count}" if place else count)
        for row, value in enumerate(found.values()):
            self.stats_table.item(row, 1).setText(readable_number(value, 6))
        self.stats_table.show()  # (hidden until there are statistics)
        self.export_region_btn.show()
        for button, tip in self._region_uses.items():
            button.setEnabled(measured > 0)
            button.setToolTip(tip if measured else "Every pixel in the region is blank")
            button.show()

        if self.window():
            says = f"Region: {count}"
            if measured:
                says += "".join(
                    f" · {name} {readable_number(found[key])}"
                    for name, key in (("mean", "Mean"), ("sum", "Sum"), ("RMS", "RMS"))
                )
            self.show_status_message(says)

    def _show_roi_histogram(self):
        """Show histogram of pixel values in current ROI with fitting options"""
        if self.current_roi is None or self.current_image_data is None:
            QMessageBox.warning(self, "No region", "Draw a region first, with the Rectangle or Ellipse tool")
            return

        # The pixels the statistics are of
        roi_flat = np.asarray(self._roi_values, dtype=float).ravel()
        roi_flat = roi_flat[np.isfinite(roi_flat)]  # (a ratio can be inf too)

        if roi_flat.size == 0:
            QMessageBox.warning(self, "Empty region", "The region has no valid pixels in it")
            return

        with busy("Preparing the histogram…", self):
            from scipy.optimize import curve_fit
            from scipy.stats import poisson

        # Calculate statistics
        mean_val = np.mean(roi_flat)
        median_val = np.median(roi_flat)
        std_val = np.std(roi_flat)
        min_val = np.min(roi_flat)
        max_val = np.max(roi_flat)

        # Create dialog - resizable
        dialog = QDialog(self)
        dialog.setWindowTitle("Region histogram")
        set_hand_cursor(dialog)
        dialog.setMinimumSize(600, 400)
        fit_to_screen(dialog, 800, 650)
        layout = dialog_layout(dialog)

        # Create figure
        # (constrained: the labels stay in the figure at any window size)
        fig = Figure(figsize=(8, 5), layout="constrained")
        canvas = FigureCanvas(fig)
        canvas_ground(canvas)
        layout.addWidget(canvas, stretch=1)  # Make canvas expand

        # Controls row 1
        controls_layout1 = QHBoxLayout()
        controls_layout1.setSpacing(SPACE_M)

        # Number of bins
        controls_layout1.addWidget(field_label("Bins"))
        bins_spin = QSpinBox()
        bins_spin.setRange(10, 500)
        bins_spin.setValue(50)
        controls_layout1.addWidget(bins_spin)

        # Log scale checkbox
        log_check = QCheckBox("Log scale")
        controls_layout1.addWidget(log_check)

        # Show statistics checkbox
        stats_check = QCheckBox("Show statistics")
        stats_check.setChecked(True)
        controls_layout1.addWidget(stats_check)

        controls_layout1.addStretch()
        layout.addLayout(controls_layout1)

        # Controls row 2 - Fitting options
        controls_layout2 = QHBoxLayout()
        controls_layout2.setSpacing(SPACE_M)
        controls_layout2.addWidget(field_label("Fit"))

        gaussian_check = QCheckBox("Gaussian")
        controls_layout2.addWidget(gaussian_check)

        poisson_check = QCheckBox("Poisson")
        controls_layout2.addWidget(poisson_check)

        controls_layout2.addStretch()

        # Update button
        update_btn = QPushButton("Update")
        controls_layout2.addWidget(update_btn)

        layout.addLayout(controls_layout2)

        # Statistics
        stat_row(
            [
                ("Min", f"{min_val:.6g}"),
                ("Max", f"{max_val:.6g}"),
                ("Mean", f"{mean_val:.6g}"),
                ("Median", f"{median_val:.6g}"),
                ("Std dev", f"{std_val:.6g}"),
                ("Pixels", f"{roi_flat.size:,}"),
            ],
            layout,
        )

        # Fit results label
        fit_label = QLabel()
        fit_label.setObjectName("Mono")
        fit_label.setStyleSheet(f"font-size: {FONT_SMALL}pt;")
        fit_label.setWordWrap(True)
        fit_label.hide()
        layout.addWidget(fit_label)

        # Close button
        box, _ = button_bar(secondary=("Close", dialog.accept))
        layout.addWidget(box)

        def gaussian(x, amp, mean, sigma):
            return amp * np.exp(-((x - mean) ** 2) / (2 * sigma**2))

        def update_histogram():
            with busy("Drawing the histogram…", dialog):
                draw_histogram()

        def draw_histogram():
            fig.clear()
            ax = fig.add_subplot(111)

            n_bins = bins_spin.value()
            use_log = log_check.isChecked()
            show_stats = stats_check.isChecked()
            fit_gaussian = gaussian_check.isChecked()
            fit_poisson = poisson_check.isChecked()

            # Plot histogram
            counts, bins_edges, patches = ax.hist(
                roi_flat,
                bins=n_bins,
                color=theme_manager.palette["highlight"],
                edgecolor=theme_manager.palette["highlight_soft"],
                alpha=0.7,
                density=False,
            )

            # Bin centers for fitting
            bin_centers = (bins_edges[:-1] + bins_edges[1:]) / 2
            bin_width = bins_edges[1] - bins_edges[0]

            fit_results = []

            # Gaussian fit
            if fit_gaussian:
                try:
                    # Initial guesses
                    p0 = [np.max(counts), mean_val, std_val]
                    popt, pcov = curve_fit(
                        gaussian, bin_centers, counts, p0=p0, maxfev=5000
                    )
                    perr = np.sqrt(np.diag(pcov))

                    # Plot fit
                    x_fit = np.linspace(min_val, max_val, 300)
                    y_fit = gaussian(x_fit, *popt)
                    ax.plot(x_fit, y_fit, "r-", linewidth=2, label="Gaussian fit")

                    # Calculate chi-square
                    y_pred = gaussian(bin_centers, *popt)
                    mask = counts > 0
                    chi2 = np.sum((counts[mask] - y_pred[mask]) ** 2 / counts[mask])
                    dof = np.sum(mask) - 3  # degrees of freedom
                    chi2_red = chi2 / dof if dof > 0 else np.nan

                    fit_results.append(
                        f"Gaussian: Amp={popt[0]:.4g}±{perr[0]:.2g}, "
                        f"Mean={popt[1]:.4g}±{perr[1]:.2g}, "
                        f"σ={popt[2]:.4g}±{perr[2]:.2g} | "
                        f"χ²={chi2:.2f}, Red. χ²={chi2_red:.3f}"
                    )
                except Exception as e:
                    fit_results.append(f"Gaussian fit failed: {str(e)}")

            # Poisson fit (for count-like data)
            if fit_poisson:
                try:
                    # Poisson is discrete - scale to match histogram
                    lambda_est = mean_val
                    if lambda_est > 0:
                        # At most a curve's worth of points: on a map in K
                        # every integer in the range would not fit in memory
                        low, high = max(0, int(min_val)), int(max_val)
                        x_poisson = np.unique(
                            np.linspace(low, high, min(high - low + 1, POISSON_POINTS)).round()
                        )
                        y_poisson = (
                            poisson.pmf(x_poisson, lambda_est)
                            * len(roi_flat)
                            * bin_width
                        )
                        ax.plot(
                            x_poisson,
                            y_poisson,
                            "g-",
                            linewidth=2,
                            label=f"Poisson (λ={lambda_est:.2f})",
                        )

                        # Chi-square for Poisson
                        y_pred_p = (
                            poisson.pmf(bin_centers.astype(int), lambda_est)
                            * len(roi_flat)
                            * bin_width
                        )
                        mask = counts > 0
                        chi2_p = np.sum(
                            (counts[mask] - y_pred_p[mask]) ** 2 / counts[mask]
                        )
                        dof_p = np.sum(mask) - 1
                        chi2_red_p = chi2_p / dof_p if dof_p > 0 else np.nan

                        fit_results.append(
                            f"Poisson: λ={lambda_est:.4g} (from data mean) | "
                            f"χ²={chi2_p:.2f}, Red. χ²={chi2_red_p:.3f}"
                        )
                    else:
                        fit_results.append("Poisson fit: λ must be positive")
                except Exception as e:
                    fit_results.append(f"Poisson fit failed: {str(e)}")

            # Add statistics lines
            if show_stats:
                ax.axvline(
                    mean_val,
                    color="red",
                    linewidth=2,
                    linestyle="-",
                    label=f"Mean: {mean_val:.4g}",
                )
                ax.axvline(
                    median_val,
                    color="green",
                    linewidth=2,
                    linestyle="--",
                    label=f"Median: {median_val:.4g}",
                )
                ax.axvline(
                    mean_val - std_val,
                    color="orange",
                    linewidth=1.5,
                    linestyle=":",
                    label="Mean±σ",
                )
                ax.axvline(
                    mean_val + std_val, color="orange", linewidth=1.5, linestyle=":"
                )

            if fit_gaussian or fit_poisson or show_stats:
                ax.legend(loc="upper right", fontsize=9)

            if use_log:
                ax.set_yscale("log")

            ax.set_xlabel("Pixel value")
            ax.set_ylabel("Count")
            ax.set_title(f"Region histogram ({roi_flat.size:,} pixels)")
            ax.grid(True, alpha=0.3)

            style_figure(fig)
            canvas.draw()

            # Update fit label
            fit_label.setText("\n".join(fit_results))
            fit_label.setVisible(bool(fit_results))

        # Holding the Bins arrows must not queue a redraw per step
        settle = QTimer(dialog)
        settle.setSingleShot(True)
        settle.setInterval(HISTOGRAM_SETTLE_MS)
        settle.timeout.connect(update_histogram)

        # Connect signals
        update_btn.clicked.connect(update_histogram)
        bins_spin.valueChanged.connect(lambda _: settle.start())
        log_check.stateChanged.connect(update_histogram)
        stats_check.stateChanged.connect(update_histogram)
        gaussian_check.stateChanged.connect(update_histogram)
        poisson_check.stateChanged.connect(update_histogram)

        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.show()

        # Initial plot
        update_histogram()
        # (its bars are in the accent, so all of it is drawn again)
        theme_manager.register_callback(lambda _theme: draw_histogram(), owner=dialog)

    # ------------------------------------------------------------------
    # The regions: drawn with the Rectangle and Ellipse tools, kept until
    # deleted; the selected one's statistics are shown
    # ------------------------------------------------------------------

    # A change the user makes comes with ``follow``: it can be undone, and
    # the panes following this one get it too. Their copies are changed
    # without it.

    def add_region(self, shape, corners, key=None, angle=0.0, follow=True, select=True):
        """Add a ``shape`` region in the box with ``corners``, turned by
        ``angle``, and with ``select`` select it."""
        if self.current_image_data is None or None in corners:
            return None
        region = Region(shape, corners, key, angle)
        if follow:
            self._region_checkpoint(region.key)
        self.regions.append(region)
        if select:
            self.select_region(region, follow=False)
        else:
            self._region_layer.refresh()
            self._refresh_region_controls()
        if follow:
            self._tell_followers("region_added", region)
        return region

    def edit_region(self, region, corners, angle=None, follow=True):
        """``region`` moved or resized to the box ``corners`` (and turned to
        ``angle``, if given), and measured again."""
        corners = _box(corners)
        angle = region.angle if angle is None else float(angle)
        if follow and (corners, angle) != (region.corners, region.angle):
            self._region_checkpoint(region.key)
        region.corners, region.angle = corners, angle
        if region is self.selected_region:
            self._measure_selected()
        self._region_layer.refresh()
        if follow:
            self._tell_followers("region_changed", region)

    def select_region(self, region, follow=True):
        """Select ``region`` (or nothing, None): its statistics are shown."""
        self.selected_region = region
        self._measure_selected()
        self._region_layer.refresh()
        if follow:
            self._tell_followers("region_selected", region)

    def delete_region(self, region=None, follow=True):
        """Delete ``region`` (the selected one by default)."""
        region = region or self.selected_region
        if region not in self.regions:
            return
        if follow:
            self._region_checkpoint(region.key)
        self._take_region_off(region)
        if follow:
            self._tell_followers("region_deleted", region.key)
            self.show_status_message("Region deleted (Ctrl+Z brings it back)")

    def clear_regions(self):
        """Delete every region."""
        keys = [region.key for region in self.regions]
        if not keys:
            return
        self._region_checkpoint(*keys)
        for region in list(self.regions):
            self._take_region_off(region)
            self._tell_followers("region_deleted", region.key)
        self.show_status_message(
            "Region deleted (Ctrl+Z brings it back)" if len(keys) == 1 else "Regions deleted (Ctrl+Z brings them back)"
        )

    def _confirm_clear_regions(self):
        count = len(self.regions)
        if count and QMessageBox.question(
            self,
            "Delete regions",
            f"Delete {'the region' if count == 1 else f'all {count} regions'} on this image?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) == QMessageBox.Yes:
            self.clear_regions()

    def region_by_key(self, key):
        return next((region for region in self.regions if region.key == key), None)

    def _take_region_off(self, region):
        self.regions.remove(region)
        if region is self.selected_region:
            self.select_region(None, follow=False)
        else:
            self._region_layer.refresh()
            self._refresh_region_controls()

    def _tell_followers(self, what, *args):
        """``what`` (region_added, region_changed, region_selected or
        region_deleted) happened here: the panes following this one do it too."""
        page = getattr(self, "page", None)
        if page is not None:
            getattr(page.sync, what)(self, *args)

    def _region_checkpoint(self, *keys):
        """The regions with ``keys`` are about to be added, changed or
        deleted: how they are goes into the history (tools/annotations.py)."""
        self.remember_change("Region", self._regions_as_they_are(keys))

    def _regions_as_they_are(self, keys):
        """What restore_regions goes back to: where the regions with ``keys``
        are, {key: (shape, corners, angle), or None for one there is not},
        and the key of the selected one."""
        found = {key: self.region_by_key(key) for key in keys}
        places = {key: region and (region.shape, region.corners, region.angle) for key, region in found.items()}
        return places, self.selected_region and self.selected_region.key

    def restore_regions(self, kept):
        """The regions ``kept`` names are as it has them again, here and in
        the panes following this one. Returns how they were till now."""
        places, selected = kept
        till_now = self._regions_as_they_are(places)
        for key, place in places.items():
            region = self.region_by_key(key)
            if place is None:
                if region is not None:
                    self._take_region_off(region)
                    self._tell_followers("region_deleted", key)
                continue
            shape, corners, angle = place
            if region is None:
                region = self.add_region(shape, corners, key, angle, follow=False, select=False)
                self._tell_followers("region_added", region)
            else:
                self.edit_region(region, corners, angle, follow=False)
                self._tell_followers("region_changed", region)
        self.select_region(self.region_by_key(selected))
        return till_now

    def _measure_selected(self):
        """The selected region's statistics, from the image as it is now."""
        self._measured_data = self.current_image_data
        region = self.selected_region
        if region is None or self.current_image_data is None:
            self.current_roi = None
            self._hide_roi_stats()
        else:
            self._region_stats(region)
        self._refresh_region_controls()
        page = getattr(self, "page", None)
        if page is not None:
            page.regions_changed()

    def _hide_roi_stats(self):
        for widget in (self.stats_table, self.histogram_btn, self.fit_gaussian_btn,
                       self.export_region_btn):
            widget.hide()
        if self.selected_region is not None:
            self.info_label.setText(
                "The selected region is off the image."
                if self.current_image_data is None or not self.selected_region.on_image(self.current_image_data.shape)
                else "The selected region lies between the pixels: no pixel has its middle in it. Make it larger."
            )
            return
        count = len(self.regions)
        self.info_label.setText(
            f"{count} region{'s' * (count != 1)}. Select one with the Rectangle or "
            "Ellipse tool." if count else NO_REGION_HINT
        )

    def _refresh_region_controls(self):
        """Delete and Clear all, beside the Region heading, with the
        Rectangle or Ellipse tool only: the other tools leave the regions be."""
        editing = self._region_tool()
        delete = editing and self.selected_region is not None
        clear = editing and bool(self.regions)
        self.delete_region_btn.setVisible(delete)
        self.region_links_dot.setVisible(delete and clear)
        self.clear_regions_btn.setVisible(clear)
        window = self.settings_windows.get("RMS box")
        if window is not None:  # (it can take the selected region's box)
            window.show_region()

    def region_tool_changed(self):
        """Another tool: the regions are drawn (and offered for editing)
        as it wants."""
        if not hasattr(self, "_region_layer"):
            return  # (still being built)
        self._region_press_at = None
        self._region_layer.preview = self._region_layer.edited = None
        self._region_layer.refresh()
        self._refresh_region_controls()

    def init_region_editor(self, ax):
        """After a plot or a change of tool: the regions painted again, and
        measured again if the image changed under them (those no longer on
        the image go)."""
        if getattr(self, "_passing_image", False):
            # A file loaded as it is on the way to its conversion, unseen
            # (a step through converted images): the regions are placed
            # on, and measured in, the image it becomes
            return
        data = self.current_image_data
        if self.regions and self._measured_data is not data:
            for region in list(self.regions):
                if data is None or not region.on_image(data.shape):
                    self.delete_region(region, follow=False)
            self._measure_selected()
        self.region_tool_changed()

    def _region_tool(self):
        """Whether the Rectangle or Ellipse tool is the one in use."""
        return (
            getattr(self, "region_mode", RegionMode.PAN) in (RegionMode.RECTANGLE, RegionMode.ELLIPSE)
            and not self._in_measurement_mode()
            and not getattr(self, "annotating", False)
        )

    # ------------------------------------------------------------------
    # The mouse, with the Rectangle or Ellipse tool: a drag draws a region,
    # a click selects one; the selected one is dragged to move it, by its
    # handles to resize it and by its round handle to turn it
    # ------------------------------------------------------------------

    def _grab_at(self, event):
        """What of the selected region the mouse at ``event`` would take:
        ("turn", None), ("handle", index), ("move", None), or None."""
        region = self.selected_region
        ax = self._nav_axes()
        if region is None or ax is None or event.x is None:
            return None
        dpr = self.canvas.device_pixel_ratio
        fig_h = self.canvas.figure.bbox.height
        mouse = QPointF(event.x / dpr, (fig_h - event.y) / dpr)
        layer = self._region_layer
        knob, _foot = layer.turn_handle(region.corners, region.angle)
        if math.hypot(knob.x() - mouse.x(), knob.y() - mouse.y()) <= GRAB_PX + 2:
            return ("turn", None)
        near = [
            (math.hypot(point.x() - mouse.x(), point.y() - mouse.y()), index)
            for index, point in layer.shown_handles(region.corners, region.angle)
        ]
        if near and min(near)[0] <= GRAB_PX:
            return ("handle", min(near)[1])
        if event.xdata is not None and region.contains(event.xdata, event.ydata):
            return ("move", None)
        return None

    def region_cursor(self, event):
        """The cursor for the mouse at ``event``: a move, resize or turn
        cursor over the selected region, else None (the tool's own)."""
        if not self._region_tool():
            return None
        press = self._region_press_at
        grab = press["grab"] if press is not None else self._grab_at(event)
        if grab is None:
            return None
        if grab[0] == "move":
            return Qt.SizeAllCursor
        if grab[0] == "turn":
            return turn_cursor(self.canvas.device_pixel_ratio)
        # The way the handle pulls on screen: out from the middle along the
        # region's own axes, the corners at 45° (an axis may run backwards)
        region = self.selected_region
        hx, hy = HANDLES[grab[1]]
        pull = (0 if hx is None else 2 * hx - 1, 0 if hy is None else 2 * hy - 1)
        ((dx, dy),) = _turned([pull], (0.0, 0.0), region.angle)
        cx, cy = _centre(region.corners)
        (px0, py0), (px1, py1) = self._nav_axes().transData.transform([(cx, cy), (cx + dx, cy + dy)])
        way = math.degrees(math.atan2(py1 - py0, px1 - px0)) % 180  # (display y runs up)
        return (Qt.SizeHorCursor, Qt.SizeBDiagCursor, Qt.SizeVerCursor, Qt.SizeFDiagCursor)[int((way + 22.5) // 45) % 4]

    def _region_press(self, event):
        ax = self._nav_axes()
        if event.button != 1 or ax is None or event.inaxes is not ax or not self._region_tool():
            return
        self._region_press_at = dict(
            x=event.x, y=event.y, data=(event.xdata, event.ydata), grab=self._grab_at(event), dragging=False
        )

    def _region_motion(self, event):
        press = self._region_press_at
        if press is None or event.x is None:
            return
        if not press["dragging"]:
            if max(abs(event.x - press["x"]), abs(event.y - press["y"])) <= CLICK_PX:
                return
            press["dragging"] = True
        x, y = self._data_in_axes(event)
        x0, y0 = press["data"]
        layer = self._region_layer
        grab = press["grab"]
        if grab is None:
            if shift_held(event):  # a square or a circle
                side = max(abs(x - x0), abs(y - y0))
                x = x0 + np.copysign(side, x - x0)
                y = y0 + np.copysign(side, y - y0)
            shape = "rect" if self.region_mode == RegionMode.RECTANGLE else "ellipse"
            layer.preview = (shape, (x0, y0, x, y))
        else:
            region = self.selected_region
            if region is None:
                return  # (deleted meanwhile, with the Delete key)
            corners, angle = region.corners, region.angle
            if grab[0] == "move":
                x1, y1, x2, y2 = corners
                corners = (x1 + x - x0, y1 + y - y0, x2 + x - x0, y2 + y - y0)
            elif grab[0] == "turn":
                angle = turned_to(region, (x0, y0), (x, y), snap=shift_held(event))
            else:
                corners = resized(corners, grab[1], x, y, angle)
            layer.edited = (region, corners, angle)
        layer.refresh()

    def _data_in_axes(self, event):
        """The mouse's position in pixels of the image, kept to the axes."""
        ax = self._nav_axes()
        box = ax.bbox
        px = min(max(event.x, box.x0), box.x1)
        py = min(max(event.y, box.y0), box.y1)
        return ax.transData.inverted().transform((px, py))

    def _big_enough(self, corners):
        """Whether a box is more than a click across on screen."""
        ax = self._nav_axes()
        (px1, py1), (px2, py2) = ax.transData.transform([corners[:2], corners[2:]])
        return min(abs(px2 - px1), abs(py2 - py1)) > CLICK_PX

    def _region_release(self, event):
        press, self._region_press_at = self._region_press_at, None
        if press is None or event.button != 1:
            return
        layer = self._region_layer
        preview, layer.preview = layer.preview, None
        edited, layer.edited = layer.edited, None
        if press["dragging"]:
            if preview is not None and self._big_enough(preview[1]):
                self.add_region(*preview)
            elif edited is not None and (press["grab"][0] != "handle" or self._big_enough(edited[1])):
                self.edit_region(*edited)
            else:
                layer.refresh()  # (too thin to be a region)
            return
        if press["grab"] is not None and press["grab"][0] in ("handle", "turn"):
            return  # (a click on a handle)
        # A click: the region under it (the smallest, if they overlap), or none
        x, y = press["data"]
        hits = [region for region in reversed(self.regions) if region.contains(x, y)]
        region = min(hits, key=Region.area) if hits else None
        if region is not self.selected_region:
            self.select_region(region)
        if region is not None:
            self.show_status_message(
                f"{'Ellipse' if region.shape == 'ellipse' else 'Rectangle'} selected: drag it to "
                "move it, its handles to resize it and the round one to rotate it "
                f"(Shift: {TURN_STEP}° steps); Delete removes it, Esc deselects"
            )

    def _on_region_key(self, event):
        """With the Rectangle or Ellipse tool, Delete or Backspace deletes
        the selected region and Esc deselects it (or drops a drag)."""
        if not self._region_tool():
            return
        layer = self._region_layer
        if event.key == "escape":
            if layer.preview is not None or layer.edited is not None:
                self._region_press_at = layer.preview = layer.edited = None
                layer.refresh()
            elif self.selected_region is not None:
                self.select_region(None)
        elif event.key in ("delete", "backspace") and self.selected_region is not None:
            self.delete_region()

    def _region_stats(self, region):
        """Show the statistics of ``region``: of the pixels whose middles
        are in it (processing/regions.py)."""
        data = self.current_image_data
        found = region_pixels(region.shape, region.corners, region.angle, data.shape)
        if found is None:
            self.current_roi = None
            self._hide_roi_stats()
            return
        (x1, x2, y1, y2), held = found
        # The box its pixels are in, for the fit and the exports
        self.current_roi = (x1, x2, y1, y2)
        self.show_roi_stats(data[x1:x2, y1:y2][held], self._region_place(region))

    def _region_place(self, region):
        """What the Statistics tab says of where ``region`` is: the middle
        and the size of what is drawn, on the sky or, without coordinates,
        in pixels."""
        x1, y1, x2, y2 = region.corners
        x, y = _centre(region.corners)
        width, height = x2 - x1, y2 - y1
        # (turned half a turn, either shape is the same: over -90 to 90°)
        turn = f", rotated {90 - (90 - region.angle) % 180:.1f}°" if region.angle else ""
        in_pixels = f"Centre: pixel {x:.1f}, {y:.1f}\nSize: {width:.1f} × {height:.1f} pixels{turn}"
        if not self.current_wcs:
            return in_pixels
        try:
            lon, lat = world_degrees(self.current_wcs, x, y)
            if self._is_already_hpc():
                # (either can come in 0 to 360°)
                lon, lat = (((v + 180) % 360 - 180) * 3600 for v in (lon, lat))
                centre = f"Solar X {lon:.1f}″, Solar Y {lat:.1f}″"
            else:
                import astropy.units as u
                from astropy.coordinates import SkyCoord

                sky = SkyCoord(ra=lon * u.deg, dec=lat * u.deg)
                centre = (
                    f"RA {sky.ra.to_string(unit=u.hour, sep=':', precision=1)}, "
                    f"Dec {sky.dec.to_string(sep=':', precision=1)}"
                )
            # Its size along its own axes, as it is turned
            per_x, per_y = (v * 3600 for v in pixel_scales_deg(self.current_wcs))
            t = math.radians(region.angle)
            width *= math.hypot(per_x * math.cos(t), per_y * math.sin(t))
            height *= math.hypot(per_x * math.sin(t), per_y * math.cos(t))
        except Exception as e:
            logger.warning(f"No sky position of the region: {e}")
            return in_pixels
        return _place(centre, width, height, turn)
