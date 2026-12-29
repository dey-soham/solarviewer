"""
Where the images on screen in SolarViewer are in the dynamic spectrum.

A line at the time of each image and a mark at its frequency: a box as long
as the exposure and as high as the band, or a ring where the header does not
say or the box would be too small to see. The active image's line is bright
and says its time, the others' are faint; with several, the letters of their
panes stand at the marks. The images of a composite have rings in their
colours. Where the active image is beyond the part shown, an
arrow at that edge says so, and a click on it goes there. The line can be
dragged: SolarViewer shows the image nearest to where it is.

SolarViewer says which images these are (core/tool_link.py, "images");
:class:`ImagePositions` draws them on the canvas, and
:class:`ImagePositionMixin` is the window's part of it.
"""

import math
from datetime import datetime
from typing import NamedTuple, Optional

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import QObject, QPointF, QRectF, QSettings, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QAbstractButton, QApplication

from ..core.places import menu_path
from ..ui.busy import AGAIN_MS, is_asking
from ..ui.messages import notice_of
from ..ui.styles import palette_for
from ..utils.saved_settings import saved
from .spectra_common import clock, digits_apart, set_tip, set_usable, utc
from .spectrum_canvas import crosses_days, frequency_text, mark_colour, tick_font

DAY_0 = datetime(1858, 11, 17)  # of the days the times are counted in
NO_IMAGE = "No image of that time"
WAITS = "SolarViewer waits for an answer"
WAITS_FOR = "A window is open there that asks you something. The image comes once that is answered or closed."


class ShownImage(NamedTuple):
    """An image on screen, as SolarViewer tells of it."""

    time: Optional[float]  # MJD seconds, as those of a spectrum; None: it does not say
    frequency: Optional[float] = None  # MHz
    bandwidth: Optional[float] = None  # MHz
    exposure: Optional[float] = None  # s
    letter: str = ""  # of its pane, with several
    colour: str = ""  # "#rrggbb", in a composite
    layer: bool = False  # another image of the composite its pane shows


def read_images(told):
    """The :class:`ShownImage` of each of a message's "images", the active
    one's first; what makes no sense in them is left out."""

    def number(value):
        return float(value) if isinstance(value, (int, float)) and 0 < value < math.inf else None

    images = []
    for one in told if isinstance(told, list) else []:
        if not isinstance(one, dict):
            continue
        try:
            when = (datetime.fromisoformat(one["time"]).replace(tzinfo=None) - DAY_0).total_seconds()
        except (KeyError, TypeError, ValueError):
            when = None
        numbers = (number(one.get(name)) for name in ("freq_mhz", "bandwidth_mhz", "exposure_s"))
        colour = str(one.get("colour") or "")
        images.append(ShownImage(
            when, *numbers, str(one.get("letter") or ""), colour if QColor.isValidColor(colour) else "",
            one.get("layer") is True,
        ))
    return images


def why_unmarked(images, times):
    """Why the active one of ``images`` has no mark in a spectrum with the
    ``times`` (MJD seconds, or None), or "" if it has one: a sentence."""
    if not images:
        return "SolarViewer shows no image now"
    if times is None or not len(times):
        return "This spectrum has no times"
    when = images[0].time
    if when is None:
        return "The image in SolarViewer does not say when it was taken"
    if times[0] // 86400 <= when // 86400 <= times[-1] // 86400:
        return ""
    return f"The image in SolarViewer is of {utc(when):%Y-%m-%d}, this spectrum of {utc(times[0]):%Y-%m-%d}"


def image_label(image, times, dated):
    """"Image 13:25:00", or "Image A 13:25:00" with several: no finer than
    the ``times`` of the spectrum shown; ``dated``: they run into another day."""
    digits = min(digits_apart(times, 0), 2)  # (none for samples a second or more apart)
    return " ".join(filter(None, ("Image", image.letter, clock(image.time, digits, dated))))


def _chip_colours(light):
    """(ground, text) of a small label over an image, ``light`` or dark: as
    the crosshair's."""
    over = palette_for("light" if light else "dark")
    ground = QColor(over["canvas"])
    ground.setAlphaF(0.86)
    return ground, QColor(over["text"])


class _Marks(pg.GraphicsObject):
    """The lines, marks and labels of ``images`` in the plot, drawn in pixels
    whatever the zoom. The active one's line can be dragged, unless the
    canvas' own tool needs the drag."""

    dragged = pyqtSignal(float, bool)  # to that time; whether it is still held

    GRAB = 5  # px either side of the line
    RING = 9  # px across; a box is drawn once it is larger
    TOP = 4  # px from the plot's edge to the labels
    PAD = 5  # px left and right in a label

    def __init__(self, canvas):
        super().__init__()
        self._canvas = canvas
        self.images = []
        self._label = ""  # what the active one's line says
        self._over = False  # the mouse is on the line, or drags it
        self.setZValue(40)  # (over the masks' boxes, under the crosshair)
        self.setCursor(Qt.SizeHorCursor)

    def set_images(self, images, label):
        self.images, self._label = images, label
        self.prepareGeometryChange()
        self.setVisible(bool(images))
        self.update()

    # -------------------------------------------------- where it is
    def viewTransformChanged(self):
        super().viewTransformChanged()  # (viewRect is another now)
        self.prepareGeometryChange()

    def boundingRect(self):
        return self.viewRect()

    def shape(self):
        """The active line, as wide as it is easily grabbed."""
        path = QPainterPath()
        pixel = self.pixelVectors()[0] if self.images else None
        if pixel is not None and not self._canvas.roi_active:
            view, grab = self.viewRect(), self.GRAB * abs(pixel.x())
            path.addRect(QRectF(self.images[0].time - grab, view.top(), 2 * grab, view.height()))
        return path

    # -------------------------------------------------- dragging the line
    def hoverEvent(self, event):
        over = bool(self.images) and not event.isExit() and event.acceptDrags(Qt.LeftButton)
        if over != self._over:
            self._over = over
            self.update()

    def mouseDragEvent(self, event):
        if event.button() != Qt.LeftButton or not self.images:
            event.ignore()
            return
        event.accept()
        self.dragged.emit(float(self.mapToParent(event.pos()).x()), not event.isFinish())

    # -------------------------------------------------- drawing
    def places(self):
        """[(time, frequency or None, letters)] of the marks: one for all the
        images that share it."""
        places = {}
        for image in self.images:
            places.setdefault((image.time, image.frequency), []).append(image.letter)
        return [(when, freq, " ".join(sorted(filter(None, letters)))) for (when, freq), letters in places.items()]

    def _box(self, image, to_px):
        """The exposure and the band of ``image`` in pixels, or None where
        they are not known or too small to see."""
        if not (image.frequency and image.bandwidth and image.exposure):
            return None
        half = min(image.bandwidth / 2, 0.999 * image.frequency)
        low, high = (self._canvas._y_of(image.frequency + side) for side in (-half, half))
        box = to_px.mapRect(QRectF(image.time, low, image.exposure, high - low))
        return box if max(box.width(), box.height()) > self.RING else None

    def paint(self, painter, *_):
        if not self.images:
            return
        canvas = self._canvas
        light = canvas._image_is_light
        colour = QColor(mark_colour(light))
        casing = QColor(Qt.white if light else Qt.black)
        to_px = painter.transform()
        painter.resetTransform()
        painter.setFont(tick_font())
        view = to_px.mapRect(self.viewRect())
        around = view.adjusted(-10, -10, 10, 10)  # (nothing is drawn farther out: Qt fails far away)
        active = self.images[0]

        def shade(alpha, base=colour):
            shaded = QColor(base)
            shaded.setAlphaF(alpha)
            return shaded

        # The lines, each once however many images share it; the active last. The
        # images of a composite have one where it stands apart from the others
        # (most were taken within seconds), in their colours
        lines = {image.time: "" for image in self.images if not image.layer}
        for image in self.images:
            if image.layer and all(abs(to_px.m11() * (image.time - when)) > self.RING for when in lines):
                lines[image.time] = image.colour
        for when in sorted(lines, key=lambda t: t == active.time):
            x = to_px.map(QPointF(when, 0)).x()
            if not around.left() <= x <= around.right():
                continue
            x = round(x)
            strong, its = when == active.time, QColor(lines[when] or colour)
            wide = 2 if strong and self._over else 1
            painter.fillRect(QRectF(x - 1, view.top(), wide + 2, view.height()), shade(0.35 if strong else 0.15, casing))
            painter.fillRect(QRectF(x, view.top(), wide, view.height()), shade(1.0 if strong else 0.5, its))

        painter.setRenderHint(QPainter.Antialiasing)
        low, high = canvas._extent[2], canvas._extent[2] + canvas._extent[3]
        painter.setBrush(Qt.NoBrush)
        for image in reversed(self.images):
            if image.frequency is None or not low <= canvas._y_of(image.frequency) <= high:
                continue
            bright = image.colour or (image.time, image.frequency) == (active.time, active.frequency)
            strength, its = 1.0 if bright else 0.6, QColor(image.colour or colour)
            mark = self._box(image, to_px)
            draw = painter.drawRect
            if mark is not None:
                mark = mark.intersected(around)
            else:
                at = to_px.map(QPointF(image.time, canvas._y_of(image.frequency)))
                mark = QRectF(round(at.x()) + 0.5 - self.RING / 2, at.y() - self.RING / 2, self.RING, self.RING)
                draw = painter.drawEllipse
            if not mark.intersects(around):
                continue
            for pen in (QPen(shade(0.45 * strength, casing), 3.5), QPen(shade(strength, its), 1.5)):
                painter.setPen(pen)
                draw(mark)

        self._paint_labels(painter, to_px, view, light, low, high)

    def _paint_labels(self, painter, to_px, view, light, low, high):
        """The active image's time at the top of its line; with several
        images the letters of their panes, at their marks or, of one without
        a frequency here, under that."""
        metrics = QFontMetricsF(painter.font())
        ground, ink = _chip_colours(light)
        height = metrics.height() + 2
        active = self.images[0]

        def chip(text, when, y, away=0):
            """``text`` on its ground beside the line at ``when`` (``away`` px
            from it), right of it or, where the plot ends there, left."""
            x = to_px.map(QPointF(when, 0)).x()
            if not view.left() - 1 <= x <= view.right() + 1:
                return
            x = round(x) + away
            width = metrics.horizontalAdvance(text) + 2 * self.PAD
            left = x + 4 if x + 4 + width <= view.right() else x - 3 - width
            box = QRectF(left, y, width, height)
            painter.setPen(Qt.NoPen)
            painter.setBrush(ground)
            painter.drawRoundedRect(box, 3, 3)
            painter.setPen(ink)
            painter.drawText(box, Qt.AlignCenter, text)

        chip(self._label, active.time, view.top() + self.TOP)
        row = 0
        for when, freq, letters in self.places():
            if not letters:
                continue
            if freq is not None and low <= self._canvas._y_of(freq) <= high:
                y = to_px.map(QPointF(when, self._canvas._y_of(freq))).y()
                if view.top() <= y <= view.bottom():
                    chip(letters, when, y - height / 2, away=self.RING // 2)
            elif letters != active.letter:
                row += 1
                chip(letters, when, view.top() + self.TOP + row * (height + 2))


class EdgeArrow(QAbstractButton):
    """At an edge of the plot, that the image is beyond it: its time and an
    arrow that way."""

    PAD = 6

    def __init__(self, canvas):
        super().__init__(canvas)
        self._canvas = canvas
        self.after = False  # beyond the right edge
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)  # (the keys stay the plot's)
        self.hide()

    def sizeHint(self):
        metrics = QFontMetricsF(tick_font())
        return QSize(math.ceil(metrics.horizontalAdvance(self.text())) + 2 * self.PAD + 12, math.ceil(metrics.height()) + 4)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(tick_font())
        light = self._canvas._image_is_light
        ground, ink = _chip_colours(light)
        painter.setPen(Qt.NoPen)
        painter.setBrush(ground)
        painter.drawRoundedRect(QRectF(self.rect()), 3, 3)
        if not self.isEnabled():
            ink.setAlphaF(0.7)
        box = QRectF(self.rect()).adjusted(self.PAD, 0, -self.PAD, 0)
        painter.setPen(ink)
        painter.drawText(box, Qt.AlignVCenter | (Qt.AlignLeft if self.after else Qt.AlignRight), self.text())
        # The arrow
        x, y, way = (box.right() - 4, box.center().y(), 1) if self.after else (box.left() + 4, box.center().y(), -1)
        colour = QColor(mark_colour(light))
        if not self.isEnabled():
            colour.setAlphaF(0.7)
        width = 2.2 if self.underMouse() and self.isEnabled() else 1.6
        painter.setPen(QPen(colour, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPolyline(QPointF(x - way * 2, y - 4), QPointF(x + way * 2, y), QPointF(x - way * 2, y + 4))
        painter.end()

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)


class ImagePositions(QObject):
    """The images' marks on ``canvas``, and the arrow at its edge."""

    dragged = pyqtSignal(float, bool)  # the line, to that time; whether it is still held
    wanted = pyqtSignal(float)  # the arrow was clicked: to that time

    def __init__(self, canvas):
        super().__init__(canvas)
        self._canvas = canvas
        self._images = []  # those of the spectrum's days, the active one's first
        self._span = (0.0, 0.0)  # the first and last time of the whole file
        self.marks = _Marks(canvas)
        self.marks.dragged.connect(self.dragged)
        canvas.plot_item.vb.addItem(self.marks, ignoreBounds=True)
        self.arrow = EdgeArrow(canvas)
        self.arrow.clicked.connect(lambda: self._images and self.wanted.emit(self._images[0].time))
        canvas.drawn.connect(self._refresh)
        canvas.plot_item.vb.sigRangeChanged.connect(lambda *_: self._place_arrow())
        canvas.plot_item.vb.sigResized.connect(lambda *_: self._place_arrow())

    def show_images(self, images, span):
        """Mark ``images``, the active one's first (none: no marks), in a file
        that runs from ``span[0]`` to ``span[1]``."""
        self._images, self._span = list(images), span
        self._refresh()

    def in_view(self):
        """Whether the active image's time is in the part shown."""
        low, high = self._canvas.plot_item.vb.viewRange()[0]
        return bool(self._images) and low <= self._images[0].time <= high

    def _refresh(self):
        canvas = self._canvas
        drawn, label = self._images if canvas._data is not None and canvas._extent is not None else [], ""
        if drawn:
            label = image_label(drawn[0], canvas._time_axis, crosses_days(canvas._time_axis))
            self.marks.setToolTip(self._told(drawn[0]))
            self.arrow.setText(label)
        self.marks.set_images(drawn, label)
        self._place_arrow()

    def _told(self, image):
        """What the line is of, in full."""
        letter = f" {image.letter}" if image.letter else ""
        parts = [f"SolarViewer's image{letter}: {clock(image.time, 1, crosses_days(self._canvas._time_axis))} UTC"]
        if image.frequency is not None:
            parts.append(frequency_text(image.frequency, 2))
        others = "\nThe rings in colour are the other images of its composite" * any(i.layer for i in self._images)
        return ", ".join(parts) + f".{others}\nDrag the line, and SolarViewer shows the image nearest to it"

    def _place_arrow(self):
        """The arrow, while the active image is beyond the part shown."""
        canvas, arrow = self._canvas, self.arrow
        if not self.marks.images or self.in_view():
            arrow.hide()
            return
        when = self._images[0].time
        first, last = self._span
        arrow.after = when > canvas.plot_item.vb.viewRange()[0][1]
        arrow.setEnabled(first <= when <= last)
        if arrow.isEnabled():
            arrow.setToolTip("SolarViewer's image is there: click to go to it")
        else:
            arrow.setToolTip(f"SolarViewer's image is from {'after' if arrow.after else 'before'} this file")
        arrow.resize(arrow.sizeHint())
        view = canvas.graphics_widget.mapFromScene(canvas.plot_item.vb.sceneBoundingRect()).boundingRect()
        corner = canvas.graphics_widget.mapTo(canvas, view.topRight() if arrow.after else view.topLeft())
        x = corner.x() - arrow.width() - _Marks.TOP if arrow.after else corner.x() + _Marks.TOP
        arrow.move(x, corner.y() + _Marks.TOP)
        arrow.update()
        arrow.show()
        arrow.raise_()


class ImagePositionMixin:
    """The images on screen in SolarViewer, marked in the window's spectrum.

    Mixed into :class:`MainWindow`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_action``, ``_full_time_axis``, ``_go_to``, ``_strip_times``,
    ``_update_status_summary``, ``_working``, ``canvas``, ``link``, ``minimap``
    """

    IMAGE_TIP = "A line at the time of the image on screen in SolarViewer, with a mark at its frequency"
    FOLLOW_TIP = "When the image's time leaves the part shown, that moves along"
    ASK_MS = 100  # a line dragged along asks for an image that often at most

    def _build_image_position(self, viewMenu):
        """View > Image position, Follow the image: kept for the next time."""
        settings = QSettings("SolarViewer", "DynamicSpectrumViewer")
        self._shown_images = []  # the ShownImage of each on screen in SolarViewer
        self._told_images = []  # what it told of them last
        self._images_later = QTimer(self, singleShot=True, interval=AGAIN_MS, timeout=self._take_images)
        self.imagePositionAct, self.followImageAct = (
            self._action(
                name, lambda on, key=key: self._set_image_position(key, on), tip,
                checked=saved(key, usual, settings),
            )
            for name, key, usual, tip in (
                ("Image position", "image_position", True, self.IMAGE_TIP),
                ("Follow the image", "follow_image", False, self.FOLLOW_TIP),
            )
        )
        viewMenu.addActions((self.imagePositionAct, self.followImageAct))

    def _build_image_marks(self):
        """The marks, once there is a canvas."""
        self.imageMarks = ImagePositions(self.canvas)
        self.imageMarks.wanted.connect(lambda when: self._go_to(when, mark=False))
        self.imageMarks.dragged.connect(self._drag_image)
        self._dragged_to = None  # a time dragged to that SolarViewer is not yet asked for
        self._asking = QTimer(self)
        self._asking.setSingleShot(True)
        self._asking.setInterval(self.ASK_MS)
        self._asking.timeout.connect(self._ask_dragged)

    def _set_image_position(self, key, on):
        QSettings("SolarViewer", "DynamicSpectrumViewer").setValue(key, on)
        self._show_image_positions()
        self._follow_image()

    def _on_images(self, told):
        """SolarViewer has other images on screen (a message's "images")."""
        self._told_images = told
        self._take_images()

    def _take_images(self):
        """Show where they are, and follow them: not while a window here asks where to save
        the spectrum, or how, which is about what was on show as it opened."""
        if is_asking():
            self._images_later.start()
            return
        self._images_later.stop()
        self._shown_images = read_images(self._told_images)
        self._show_image_positions()
        self._follow_image()

    def _show_image_positions(self):
        """Mark the images, or say in the menu why there is no mark (after a
        change of them, of the file or of the setting)."""
        times = self._full_time_axis
        why = why_unmarked(self._shown_images, times)
        images = []
        if not why and self.imagePositionAct.isChecked():
            images = [image for image in self._shown_images if not why_unmarked([image], times)]
        span = (float(times[0]), float(times[-1])) if times is not None and len(times) else (0.0, 0.0)
        self.imageMarks.show_images(images, span)
        # In the strip of the whole file (the first and the last sample last a while, too)
        marks = [(self._strip_times().place(image.time), image is images[0]) for image in images if not image.layer]
        self.minimap.set_image_times([(place, active) for place, active in marks if 0 <= place <= 1])
        away = "" if self.link.connected else (
            f"It is of SolarViewer's image: open this window from there ({menu_path('spectrum viewer')})")
        set_usable(self.imagePositionAct, away)
        set_usable(
            self.followImageAct, away or ("" if self.imagePositionAct.isChecked() else "Turn on Image position first")
        )
        set_tip(self.imagePositionAct, f"{self.IMAGE_TIP}\n{why}" if why else self.IMAGE_TIP)

    def _follow_image(self):
        """Move the part shown to where the active image is, if it is asked to
        follow and the image has left it. Not under the hand: while a button
        of the mouse is down the view stays."""
        if not (self.followImageAct.isChecked() and self.imageMarks.marks.images) or self._working:
            return
        when = self._shown_images[0].time
        if self.imageMarks.in_view() or QApplication.mouseButtons() != Qt.NoButton:
            return
        if self._full_time_axis[0] <= when <= self._full_time_axis[-1]:
            self._go_to(when, mark=False)

    # ---------------------------------------------- dragging the line
    def _drag_image(self, when, held):
        """The line was dragged to the time ``when``; not ``held``: let go
        there. SolarViewer is asked for the image, the newest time only."""
        times = self._full_time_axis
        self._dragged_to = (float(np.clip(when, times[0], times[-1])), held)
        if not held:
            self._asking.stop()
        if not self._asking.isActive():
            self._ask_dragged()

    def _ask_dragged(self):
        if self._dragged_to is None:
            return
        (when, held), self._dragged_to = self._dragged_to, None
        message = {"show_time": utc(when).isoformat(), "passing": held}
        if self._shown_images and self._shown_images[0].frequency is not None:
            message["freq_mhz"] = self._shown_images[0].frequency  # (another of the same)
        if self.link.send(message) and held:
            self._asking.start()

    def _on_no_image(self, why):
        """SolarViewer shows no image of the time it was asked for, and ``why``;
        "" once it does again."""
        self._say_of_image(NO_IMAGE, why)

    def _on_waits(self, waits):
        """The image asked for comes after what a window of SolarViewer asks the
        user (``waits``), or it does not wait for that any more."""
        self._say_of_image(WAITS, WAITS_FOR if waits else "")

    def _say_of_image(self, what, why):
        """Say ``what`` became of the image asked for and ``why``, "" once it is so no
        more: over the plot, where one looks while the line is dragged."""
        said = notice_of(self)
        if why:
            self.statusBar().clearMessage()  # (that it was asked)
            said.say(what, why, tone="info")
        elif said.said().startswith(what):
            said.hide()

    def _link_lost(self):
        """SolarViewer is gone, and its images with it."""
        self._on_images([])
        self._update_status_summary()
