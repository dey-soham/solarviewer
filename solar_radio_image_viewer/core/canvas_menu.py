"""
The menu of a right click on the image: what one wants at that spot, or with
the region that is there.

A right drag zooms to a box (core/canvas.py), and with the Annotate tool an
annotation has a menu of its own (tools/annotations.py).
"""

import logging
import math

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import QApplication, QMenu

from ..processing.composite_words import layer_row, picture_row
from ..processing.image_meta import pixel_scales_deg
from ..processing.layer_geometry import radec_system
from ..processing.sky_view import plain_position
from ..tools.geometry import pixel_at
from ..tools.roi_stats import CLICK_PX
from ..ui.messages import toast

logger = logging.getLogger(__name__)


class CanvasMenuMixin:
    """The right-click menu of the image.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_annot_at``, ``annotations_can_be_held``, ``_cached_csys_record``,
    ``_cached_fits_header``, ``canvas``, ``centre_view``,
    ``current_image_data``, ``current_wcs``, ``delete_region``,
    ``_in_kelvin``, ``inspector_tabs``, ``_nav_axes``,
    ``_observation_datetime``, ``open_helioviewer_with_time``, ``page``,
    ``painted_composite``, ``region_at``, ``_region_tool``, ``reset_view``,
    ``select_region``, ``set_annotation_tool``,
    ``show_noaa_events_for_current_image``, ``show_status_message``,
    ``_type_text``, ``value_unit``, ``window``, ``zoom_60arcmin``
    """

    def init_canvas_menu(self):
        self._menu_press = None  # where on the canvas the right button went down, on the image
        self.canvas.mpl_connect("button_press_event", self._menu_pressed)
        self.canvas.mpl_connect("button_release_event", self._menu_released)

    def _menu_pressed(self, event):
        # (event.inaxes goes by the view drawn last: there may be a new one;
        # and with another button held something is being dragged)
        ax = self._nav_axes()
        alone = event.button == 3 and event.guiEvent.buttons() == Qt.RightButton
        self._menu_press = (event.x, event.y) if alone and ax is not None and ax.bbox.contains(event.x, event.y) else None

    def _menu_released(self, event):
        """A right click, not a drag, on nothing that has a menu itself."""
        pressed, self._menu_press = self._menu_press, None
        if pressed is None or event.button != 3 or event.x is None or event.guiEvent.buttons() != Qt.NoButton:
            return
        away = max(abs(event.x - pressed[0]), abs(event.y - pressed[1]))
        if away > CLICK_PX * self.canvas.device_pixel_ratio:
            return
        if not (self.annotations_can_be_held() and self._annot_at(event)):
            # The place that the readout is of: event.x and event.y are cut to
            # whole pixels, which a screen of 125% has more of than the mouse
            place = self.canvas.mouseEventCoords(event.guiEvent)
            # (once all that follows the mouse knows that the button is up)
            QTimer.singleShot(0, lambda: self._open_canvas_menu(*place))

    def _open_canvas_menu(self, at_x, at_y):
        """The menu, at the mouse, of the place ``at_x``, ``at_y`` on the canvas."""
        self.page.player.stop()  # (it is of the image on screen)
        ax = self._nav_axes()
        if ax is not None:
            menu = self.canvas_menu(*ax.transData.inverted().transform((at_x, at_y)))
            menu.exec_(QCursor.pos())
            menu.deleteLater()

    def canvas_menu(self, x, y):
        """The menu of the place (``x``, ``y``), in pixels of the image. The
        region there is selected."""
        window, region = self.window(), self.region_at(x, y)
        menu = QMenu(self.canvas)

        def entry(text, does, key=""):
            menu.addAction(f"{text}\t{key}" if key else text).triggered.connect(lambda: does())

        if region is not None:
            self.select_region(region)
            entry("Show statistics", lambda: self.page.show_page("Measure"))
            entry("Edit region…", window.show_region_editor)
            entry("Copy numbers", window.copy_region_numbers)
            entry("Delete region", self.delete_region, "Del" if self.region_can_be_held() else "")
            menu.addSeparator()

        position, values = self._position_at(x, y), self._values_at(x, y)
        if position:
            entry("Copy coordinates", lambda: self._copy(position))
        if values:
            entry("Copy values" if "\n" in values else "Copy value", lambda: self._copy(values))
        menu.addSeparator()
        entry("Centre here", lambda: self.centre_view(x, y))
        if self._wider_than_a_degree():
            entry("Zoom to 1° here", lambda: self.zoom_60arcmin((x, y)))
        entry("Reset view", lambda: self.reset_view(animate=True), "R")
        menu.addSeparator()
        if region is None:
            entry("Add text here", lambda: self._add_text_at(x, y))
        entry("Copy picture", window.copy_picture, "Ctrl+C")
        if region is None and self._observation_datetime() is not None:
            menu.addSeparator()
            entry("Show this time in Helioviewer", self.open_helioviewer_with_time)
            entry("Show this time in Solar activity", self.show_noaa_events_for_current_image)
        return menu

    def _wider_than_a_degree(self):
        """Whether 1° is a part of the image, not the image in the middle of nothing."""
        if self.current_wcs is None:
            return False
        sides = zip(self.current_image_data.shape, pixel_scales_deg(self.current_wcs))
        return max(count * scale for count, scale in sides) > 1

    def _copy(self, text):
        QApplication.clipboard().setText(text)
        lines = text.splitlines()
        if len(lines) > 1:
            toast(self, f"{len(lines)} values copied")
        else:
            toast(self, "Copied", text)

    def _position_at(self, x, y):
        """The coordinates of the place as the axes have them, in plain text,
        with their frame; without any, the pixel."""
        wcs = getattr(self._nav_axes(), "wcs", None)
        if wcs is not None:
            try:
                return plain_position(wcs, x, y, radec_system(self._cached_fits_header, self._cached_csys_record))
            except Exception as e:  # (as the readout, which has none then)
                logger.debug(f"No coordinates at ({x}, {y}): {e}")
        pixel = pixel_at(x, y, self.current_image_data.shape)
        return "" if pixel is None else f"Pixel {pixel[0]}, {pixel[1]}"

    def _values_at(self, x, y):
        """The value of the pixel there, with its unit; in the colours of a
        composite those of all its images, a line each. "" if there is none."""
        drawing = self.painted_composite()
        if drawing is None:
            pixel = pixel_at(x, y, self.current_image_data.shape)
            return "" if pixel is None else _value(self.current_image_data[pixel], self.value_unit())
        facts, kelvin, lines = drawing.facts, self._in_kelvin(), []
        rows = [
            *((layer_row(facts, i), drawn) for i, drawn in enumerate(facts.layers)),
            *((picture_row(facts, i), drawn) for i, drawn in enumerate(facts.pictures)),
        ]
        for (row, drawn), value in zip(rows, drawing.values_at(x, y)):
            if value is not None:
                in_kelvin = kelvin and drawn.kelvin
                text = _value(value * drawn.kelvin, "K") if in_kelvin else _value(value, drawn.unit)
                lines += [f"{row.name}\t{text}"] if text else []
        return "\n".join(lines)

    def _add_text_at(self, x, y):
        """Type a text there, with the Annotate tool."""
        self.set_annotation_tool("text")
        self._type_text(x, y)


def _value(value, unit):
    """A pixel's ``value`` with its unit, "" of a blank one."""
    return f"{value:.7g} {unit}".rstrip() if math.isfinite(value) else ""
