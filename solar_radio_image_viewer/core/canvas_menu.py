"""
The menus of a right click on the picture: what one wants with what is under
the pointer, an annotation, a line of the Ruler or the Profile, a region or the
place itself, and then what one wants most often. None has more than ten entries, nor one that cannot act.
Beside the image they are about what is there, the colours or the axes; on the
pages of the panel at the right, a number, a region of the table or a switch.

A right drag zooms to a box (core/canvas.py).
"""

import logging
import math
from functools import partial

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import QAbstractScrollArea, QApplication, QMenu

from ..processing.composite_words import layer_row, picture_row
from ..processing.layer_geometry import radec_system
from ..processing.sky_view import plain_position, position_text
from ..tools.annotation_model import TEXT, describe
from ..tools.geometry import pixel_at
from ..tools.roi_stats import CLICK_PX
from ..ui.messages import toast
from ..ui.overlay_row import OverlayRow
from ..ui.popups import note
from ..ui.value_rows import NONE, TAKEN, UNIT, ValueRows, true_minus
from .menus import shown_key
from .places import COMMANDS
from .region_panel import RegionTable

logger = logging.getLogger(__name__)


class SpotMenu(QMenu):
    """The menu of a right click somewhere in the ``window``."""

    def __init__(self, parent, window):
        super().__init__(parent)
        self._window = window
        window.look_up_commands()
        self._can_act = {name for name, action in window.commands.items() if action.isEnabled()}
        window.refresh_commands()  # (what is greyed for a menu alone: its key says why)

    def entry(self, text, does, key="", said=""):
        """An entry that ``does`` something, called with nothing; ``said`` is
        shown small beside its ``text``."""
        action = self.addAction(f"{text}\t{key}" if key else text)
        action.triggered.connect(lambda _on=False: does())
        if said:
            note(action, said)
        return action

    def commands(self, *names):
        """Those of the commands ``names`` of the window that can act now, with
        the words and the keys that they have in the menu bar."""
        for name in names:
            if name in self._can_act:
                keys = COMMANDS[name].keys
                self.entry(COMMANDS[name].name, self._window.commands[name].trigger, shown_key(name) if keys else "")


class CanvasMenuMixin:
    """The right-click menus of the picture.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_annot_at``, ``annotations_can_be_held``, ``_cached_csys_record``, ``_cached_fits_header``,
    ``canvas``, ``centre_view``, ``chosen_annotations``, ``current_image_data``, ``delete_annotation``,
    ``delete_region``, ``display_page``, ``duplicate_annotation``, ``edit_annotation``, ``end_tool``, ``figure``,
    ``image_stats_table``, ``_in_kelvin``, ``info_page``, ``levels``, ``line_at``, ``measure_page``, ``_nav_axes``,
    ``_observation_datetime``, ``offer_line``, ``page``,
    ``painted_composite``, ``region_at``, ``region_can_be_held``, ``select_annotation``,
    ``select_region``, ``set_annotation_tool``, ``show_annotation_properties``,
    ``show_status_message``, ``stats_table``, ``_type_text``, ``value_unit``, ``window``
    """

    def init_canvas_menu(self):
        self._menu_press = None  # where on the canvas the right button went down
        self.canvas.mpl_connect("button_press_event", self._menu_pressed)
        self.canvas.mpl_connect("button_release_event", self._menu_released)

    def _menu_pressed(self, event):
        # (with another button held something is being dragged)
        alone = event.button == 3 and event.guiEvent.buttons() == Qt.RightButton
        self._menu_press = (event.x, event.y) if alone and self._nav_axes() is not None else None

    def _menu_released(self, event):
        """A right click, not a drag."""
        pressed, self._menu_press = self._menu_press, None
        if pressed is None or event.button != 3 or event.x is None or event.guiEvent.buttons() != Qt.NoButton:
            return
        away = max(abs(event.x - pressed[0]), abs(event.y - pressed[1]))
        if away > CLICK_PX * self.canvas.device_pixel_ratio:
            return
        # The place that the readout is of: event.x and event.y are cut to
        # whole pixels, which a screen of 125% has more of than the mouse
        place, annotation = self.canvas.mouseEventCoords(event.guiEvent), self._annot_at(event)
        line = self.line_at(event) if annotation is None else None
        # (once all that follows the mouse knows that the button is up)
        QTimer.singleShot(0, lambda: self._open_canvas_menu(*place, annotation, line))

    def _open_canvas_menu(self, at_x, at_y, annotation=None, line=None):
        """The menu, at the mouse, of the place ``at_x``, ``at_y`` on the canvas."""
        self.page.player.stop()  # (it is of the image on screen)
        # (not event.inaxes, which goes by the view drawn last: there may be a new one)
        ax = self._nav_axes()
        if ax is None:
            return
        if annotation is not None or ax.bbox.contains(at_x, at_y):
            menu = self.canvas_menu(*ax.transData.inverted().transform((at_x, at_y)), annotation, line)
        else:
            menu = self.colours_menu() if self._over_colorbar(at_x, at_y) else self.axes_menu()
        menu.exec_(QCursor.pos())
        menu.deleteLater()

    def _over_colorbar(self, at_x, at_y):
        """Whether the place on the canvas is on the colorbar or on its numbers."""
        return any(
            ax is not self._nav_axes() and ax.get_visible() and ax.get_tightbbox().contains(at_x, at_y)
            for ax in self.figure.axes
        )

    # ---------------------------------------------------------- on the image
    def canvas_menu(self, x, y, annotation=None, line=None):
        """The menu of the place (``x``, ``y``), in pixels of the image, where
        ``annotation`` (kind, annotation) is, or the ``line`` of a tool, or else,
        maybe, a region: that is selected."""
        region = self.region_at(x, y) if annotation is None and line is None else None
        bare = annotation is None and line is None and region is None
        if region is not None:
            self.select_region(region)  # (then the commands for it can act)
        menu = SpotMenu(self.canvas, self.window())
        if annotation is not None:
            self._offer_annotation(menu, annotation)
        elif line is not None:
            self.offer_line(menu, line)
        elif region is not None:
            self._offer_region(menu, region)
        self._offer_place(menu, x, y)
        if bare:
            menu.addSeparator()
        if annotation is None:
            menu.entry("Centre here", lambda: self.centre_view(x, y))
        if bare:
            menu.commands("whole image", "the sun")
            menu.addSeparator()
            menu.entry("Add text here", lambda: self._add_text_at(x, y))
        if region is None:
            menu.commands("copy picture", "save figure")
        if bare and self._observation_datetime() is not None:
            self._offer_this_time(menu)
        menu.addSeparator()
        menu.commands("find a command")
        return menu

    def _offer_annotation(self, menu, annotation):
        """What one does with the ``annotation`` under the pointer; with all that
        are chosen, if it is one of several. A tool that leaves annotations alone
        is put away where that is needed."""
        held = self.annotations_can_be_held()

        def with_it(do):
            if not held:
                self.end_tool()
                self.select_annotation(*annotation)
            do()

        if held and not any(one is annotation[1] for _kind, one in self.chosen_annotations):
            self.select_annotation(*annotation)
        several = len(self.chosen_annotations) if held else 1
        menu.addSection(f"{several} annotations" if several > 1 else describe(*annotation))
        if several == 1:
            if annotation[0] == TEXT:
                menu.entry("Edit text", lambda: with_it(self.edit_annotation))
            menu.entry("Properties…", lambda: with_it(self.show_annotation_properties))
        menu.entry("Duplicate", lambda: with_it(self.duplicate_annotation))
        if held:
            menu.entry("Delete", self.delete_annotation, shown_key("delete"))
        else:
            menu.entry("Delete", lambda: self.delete_annotation(annotation))
        menu.addSeparator()

    def _offer_region(self, menu, region):
        """What one does with the ``region`` under the pointer, which is selected."""
        menu.addSection(region.name)
        menu.entry("Show its numbers", lambda: self.page.show_page("Measure"))
        self._offer_measured(menu)

    def _offer_measured(self, menu):
        """What one does with the selected region, on the picture or in the table."""
        window = self.window()
        menu.commands("copy numbers", "fit a source")
        menu.entry("Light curve", self.show_light_curve)
        menu.entry("Name, place, size and angle…", window.show_region_editor)
        menu.entry("Delete region", self.delete_region, shown_key("delete") if self.region_can_be_held() else "")
        menu.addSeparator()

    def _offer_place(self, menu, x, y):
        """What can be copied of the place, and what that is."""
        position, shown, values = self._position_at(x, y), self._short_position_at(x, y), self._values_at(x, y)
        if "\n" in values:
            menu.entry("Copy the values", lambda: self._copy(values), said=f"{len(values.splitlines())} images")
        elif values:
            said = values.replace("-", "−", 1) if values.startswith("-") else values
            menu.entry("Copy the value", lambda: self._copy(values), said=said)
        if position:
            menu.entry("Copy the place", lambda: self._copy(position, "Place"), said=shown)

    def _offer_this_time(self, menu):
        """The Sun at the time of the image, elsewhere."""
        elsewhere = menu.addMenu("This time in")
        window = self.window()
        for name in ("solar activity", "helioviewer"):
            elsewhere.addAction(COMMANDS[name].name).triggered.connect(window.commands[name].trigger)

    # --------------------------------------------------------- on its name
    def name_menu(self, parent):
        """The menu of a right click on what the image is called: in the header
        of its page, or on the head of its pane."""
        menu = SpotMenu(parent, self.window())
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.commands("copy path")
        menu.addSeparator()
        menu.commands("image information", "find an image", "which files")
        menu.addSeparator()
        menu.commands("read again")
        return menu

    # --------------------------------------------------------- beside the image
    def colours_menu(self):
        """The menu of the colorbar."""
        menu = SpotMenu(self.canvas, self.window())
        menu.commands("all colormaps")
        menu.addSeparator()
        menu.commands("full range", "range 1-99", "range 0.1-99.9")
        menu.addSeparator()
        menu.commands("usual look", "find a command")
        return menu

    def axes_menu(self):
        """The menu of what stands round the image."""
        menu = SpotMenu(self.canvas, self.window())
        menu.commands("title and labels", "coordinate grid")
        menu.addSeparator()
        menu.commands("whole image", "the sun")
        menu.addSeparator()
        menu.commands("copy picture", "save figure", "find a command")
        return menu

    # ----------------------------------------------- on the pages of the panel
    def init_page_menus(self):
        """A right click on a page of the panel is answered as well, where there
        is something to do with what is under it."""
        for page in (self.display_page, self.measure_page, self.info_page):
            page.setContextMenuPolicy(Qt.CustomContextMenu)
            ground = page.viewport() if isinstance(page, QAbstractScrollArea) else page  # (what the place is told in)
            page.customContextMenuRequested.connect(lambda at, ground=ground: self._open_page_menu(ground, at))

    def _open_page_menu(self, ground, at):
        make = self._menu_at(ground, at)
        if make is None:
            return
        self.page.player.stop()  # (it is of the image on screen)
        menu = make()
        if menu is not None:
            menu.exec_(ground.mapToGlobal(at))
            menu.deleteLater()

    def _menu_at(self, ground, at):
        """What makes the menu of what is on a page at the place ``at`` of its
        ``ground``, None if there is nothing to do with that."""
        found = ground.childAt(at)
        while found is not None and found is not ground:
            if not found.isEnabledTo(ground):
                return None
            if isinstance(found, ValueRows):
                return partial(self._value_menu, found, found.indexAt(found.viewport().mapFrom(ground, at)))
            if isinstance(found, RegionTable):
                return partial(self._row_menu, found, found.rowAt(found.viewport().mapFrom(ground, at).y()))
            if isinstance(found, OverlayRow):
                return partial(self._overlay_menu, found)
            if found is self.levels:
                return self.colours_menu
            found = found.parentWidget()
        return None

    def _value_menu(self, rows, index):
        """Of a number, or of its name: to take it along, or all of them."""
        index = index.sibling(index.row(), max(1, index.column()))
        if index.data() in (None, "", NONE):
            return None
        menu = SpotMenu(rows, self.window())
        menu.addSection(rows.item(index.row(), 0).text())
        menu.entry("Copy the value", lambda: self._copy(index.data(TAKEN) or index.data()),
                   said=f"{true_minus(index.data())} {index.data(UNIT)}".rstrip())
        if rows is self.stats_table:
            menu.entry("Copy all numbers of the region", self.window().copy_region_numbers)
        elif rows is self.image_stats_table:
            menu.entry("Copy all numbers of the image", lambda: self.window().copy_image_numbers(self))
        return menu

    def _row_menu(self, table, row):
        """Of a region in the ``table`` of all of them, which is selected."""
        region = table.region_of(row)
        if region is None:
            return None
        self.select_region(region)
        menu = SpotMenu(table, self.window())
        menu.addSection(region.name)
        self._offer_measured(menu)
        return menu

    def _overlay_menu(self, row):
        """Of what is on the picture or not: the same as in its ``row``, by name."""
        menu = SpotMenu(row, self.window())
        shown = menu.entry(row.label.text(), row.switch.click)
        shown.setCheckable(True)
        shown.setChecked(row.switch.isChecked())
        menu.entry(f"{row.button.accessibleName()}…", row.button.click)
        return menu

    def _copy(self, text, what="Value"):
        QApplication.clipboard().setText(text)
        lines = text.splitlines()
        if len(lines) > 1:
            toast(self, f"{len(lines)} values copied")
        else:
            toast(self, f"{what} copied", text)

    def _short_position_at(self, x, y):
        """The coordinates of the place as the readout has them, or its pixel."""
        wcs = getattr(self._nav_axes(), "wcs", None)
        try:
            return position_text(wcs, x, y) if wcs is not None else self._position_at(x, y)
        except Exception as e:  # (as the readout, which has none then)
            logger.debug(f"No coordinates at ({x}, {y}): {e}")
            return ""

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
