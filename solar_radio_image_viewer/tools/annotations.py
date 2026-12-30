"""
The Annotate tool: text, arrows and shapes put on the image with the mouse,
and changed there.

With the tool in the hand its card says what a press on the image draws: a
click places text, typed where it goes; a drag draws an arrow or a shape. With
it, and with Move, a click on an annotation chooses it (Shift: one more): it is
dragged to move it, by its handles to resize or turn it, double-clicked to
change it (a text's words where they are, anything else on a card beside it),
and Delete removes it.

Every change can be undone. The history (``remember_change``) is the
pane's, and holds the changes to its regions (``tools/roi_stats.py``) and to
the measured lines (``tools/measuring.py``) too.

What an annotation is is in ``tools/annotation_model.py``; what the tool
shows over the picture in ``tools/annotation_ui.py``, the card beside an
annotation in ``tools/annotation_card.py``; how annotations are drawn in
``shape_annotations.py``.
"""

import copy
import itertools
import json
import logging
import math
import time
from typing import NamedTuple

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.font_manager import FontProperties
from PyQt5.QtCore import QSettings, Qt

from ..ui.errors import say_image_needed
from ..ui.messages import toast
from .annotation_model import (
    ARROW,
    DEFAULT_COLOR,
    EVEN,
    LISTS,
    SHAPE,
    SIZES,
    TEXT,
    TOOLS,
    TURNS,
    describe,
    moved,
    new_arrow,
    new_shape,
    new_text,
    set_shape_box,
    shape_angle,
    shape_box,
    shape_outline,
    snapshot,
    style_of,
)
from .geometry import (
    HANDLES,
    even_box,
    inside,
    outline_distance,
    resized_box,
    segment_distance,
    snapped_end,
    turned,
    turned_angle,
)
from .place_names import boxes_for_names
from .roi_stats import CLICK_PX, GRAB_PX, HANDLE_GRAB_PX, shift_held, turn_cursor

logger = logging.getLogger(__name__)

# How many changes can be undone
HISTORY = 100
_numbers = itertools.count()
# A press this soon after typed text was kept by clicking away from it only
# ends the typing (seconds)
TYPING_ENDED_S = 0.3
# The radius of the ring round a named place: on the sky, and in points at least
RING_ARCSEC, LEAST_RING = 100, 5
AROUND_NAME = 2.5  # the points that are left free round its name

# What the next annotation is drawn with and looks like: the same in every
# pane and tab, and kept between sessions
_SETTINGS_KEY = "annotations/next"
_shared = {"tool": "text", "color": DEFAULT_COLOR, "casing": True, "styles": {TEXT: {}, ARROW: {}, SHAPE: {}}}
_shared_read = False


class Change(NamedTuple):
    """A change that can be undone or redone."""

    number: int  # later changes have higher ones, whichever pane they are of
    what: str  # "Annotation", "Region", "Line" (of a time-distance map), "Ruler" or "Profile"
    kept: object  # what to go back to


def shared():
    """The tool and the look of the next annotation, read from the settings
    the first time."""
    global _shared_read
    if not _shared_read:
        _shared_read = True
        try:
            kept = json.loads(QSettings("SolarViewer", "SolarViewer").value(_SETTINGS_KEY, "") or "{}")
            if kept.get("tool") in TOOLS:
                _shared["tool"] = kept["tool"]
            if isinstance(kept.get("color"), str) and kept["color"]:
                _shared["color"] = kept["color"]
            _shared["casing"] = bool(kept.get("casing", True))
            for kind in (TEXT, ARROW, SHAPE):
                if isinstance(kept.get("styles", {}).get(kind), dict):
                    _shared["styles"][kind] = kept["styles"][kind]
        except Exception:
            logger.debug("The annotation settings could not be read", exc_info=True)
    return _shared


def _keep_shared():
    try:
        QSettings("SolarViewer", "SolarViewer").setValue(_SETTINGS_KEY, json.dumps(_shared))
    except Exception:
        logger.debug("The annotation settings could not be kept", exc_info=True)


def next_style(kind):
    """The look of the next annotation of ``kind``."""
    state = shared()
    return {**state["styles"][kind], "color": state["color"], "casing": state["casing"]}


class AnnotationsMixin:
    """A pane's annotations and the Annotate tool on its canvas.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``annotate_action``, ``arrow_annotations``, ``canvas``, ``card_can_come_back``,
    ``_data_in_axes``, ``end_tool``, ``figure``, ``homes_go_over``, ``homes_of``, ``keep_card_clear``,
    ``_measure_press``, ``_nav_axes``, ``page``, ``refresh_tool_card``,
    ``_region_press_at``, ``region_tool_changed``, ``restore_cut``,
    ``restore_line``, ``restore_regions``, ``restore_ruler``, ``selected_region``,
    ``select_region``, ``shape_annotations``, ``share_tool``,
    ``show_status_message``, ``show_the_sun``, ``text_annotations``,
    ``tool_in_hand``, ``_view_target``
    """

    annotating = False  # whether the Annotate tool is the one in use
    chosen_annotations = ()  # (kind, annotation) of each
    _annot_press_at = None
    _annot_live = None
    _annot_editor = None
    _annot_card = None  # what the one chosen can be set to, while that is open
    _annotation_layer = None

    def init_annotations(self):
        """The tool's layer over the canvas, and its ears on the mouse."""
        from .annotation_ui import AnnotationLayer

        self._annotation_layer = AnnotationLayer(self)
        self._annot_undo, self._annot_redo = [], []
        self._annot_editing = None  # the text annotation being typed again, or None for a new one
        self.canvas.mpl_connect("button_press_event", self._annot_press)
        self.canvas.mpl_connect("motion_notify_event", self._annot_motion)
        self.canvas.mpl_connect("button_release_event", self._annot_release)
        self.canvas.mpl_connect("key_press_event", self._annot_key)

    # ------------------------------------------------------------------
    # What the pane holds
    # ------------------------------------------------------------------

    @property
    def selected_annotation(self):
        """(kind, annotation) of the one that was chosen last, or None."""
        return self.chosen_annotations[-1] if self.chosen_annotations else None

    @selected_annotation.setter
    def selected_annotation(self, one):
        self.chosen_annotations = [] if one is None else [one]

    def annotation_lists(self):
        return {kind: getattr(self, name) for kind, name in LISTS.items()}

    def annotation_count(self):
        return sum(len(items) for items in self.annotation_lists().values())

    def pixels_per_arcsec(self):
        """How many pixels of the image an arcsec is (1 without a
        coordinate system: sizes in arcsec are then taken as pixels)."""
        from ..shape_annotations import _get_pixel_scale_deg

        degrees = _get_pixel_scale_deg(self)
        return 1.0 if not degrees else 1.0 / (degrees * 3600.0)

    def add_text_annotation(self, x, y, text, **style):
        """Add text at (x, y), in pixels of the image; returns it."""
        annotation = new_text(x, y, text, {**next_style(TEXT), **style})
        return self._add_annotation(TEXT, annotation)

    def add_arrow_annotation(self, x1, y1, x2, y2, **style):
        """Add an arrow from (x1, y1) to its head at (x2, y2); returns it."""
        annotation = new_arrow(x1, y1, x2, y2, {**next_style(ARROW), **style})
        return self._add_annotation(ARROW, annotation)

    def add_shape_annotation(self, shape_type, corners, **style):
        """Add a ``shape_type`` in the box ``corners``; returns it."""
        annotation = new_shape(shape_type, corners, {**next_style(SHAPE), **style})
        return self._add_annotation(SHAPE, annotation)

    def _add_annotation(self, kind, annotation, select=False):
        self.annotation_checkpoint()
        getattr(self, LISTS[kind]).append(annotation)
        if select and self.annotations_can_be_held():
            self.select_annotation(kind, annotation)
        self._annot_changed()
        return annotation

    def add_radius_circle(self, multiplier):
        """A dashed circle ``multiplier`` solar radii round the Sun's centre."""
        from ..shape_annotations import solar_radius_circle

        shape = solar_radius_circle(self, multiplier)
        if shape is None:
            if self.current_image_data is not None:
                self.show_status_message("The Sun is not on this image's part of the sky: no circle was added")
            return None
        shape.update(color=shared()["color"], casing=shared()["casing"])
        self._add_annotation(SHAPE, shape, select=True)
        self.show_status_message(f"Circle at {multiplier:g} R☉ added")
        return shape

    def name_places(self, places):
        """A ring round each of ``places``, (x, y, its name) in pixels of the
        image, with the name beside it, in the place of those it had: one change
        to undo. If none of them is in view, that goes to the Sun."""
        ax = self._nav_axes()
        if not any(ax.viewLim.contains(x, y) for x, y, _name in places):
            self.show_the_sun()
        # (on the screen as it will be once the view is where it goes)
        corner, far = np.transpose(self._view_target(ax))
        scale, points = ax.bbox.size / (far - corner), self.figure.dpi / 72
        room = AROUND_NAME * points
        on_screen = lambda *at: (np.array(at) - corner) * scale

        def size(text):
            """How large a text is on the screen, with the room round it."""
            font = FontProperties(size=text["fontsize"], weight=text["fontweight"], style=text["fontstyle"])
            width = self.canvas.get_renderer().get_text_width_height_descent(text["text"], font, False)[0]
            return width + 2 * room, 0.75 * text["fontsize"] * points + 2 * room

        self.annotation_checkpoint()
        self.chosen_annotations = []
        names = [name for _x, _y, name in places]
        for items in (self.shape_annotations, self.text_annotations):
            items[:] = [one for one in items if one.get("of") not in names]
        taken = []
        for shape in self.shape_annotations:
            if not shape.get("away"):
                x0, y0, x1, y1 = shape_box(shape, self.pixels_per_arcsec())
                ends = on_screen(x0, y0), on_screen(x1, y1)
                taken.append((*np.minimum(*ends), *np.maximum(*ends)))
        for text in self.text_annotations:
            if not text.get("away"):
                at = on_screen(text["x"], text["y"]) - room
                taken.append((*at, *(at + size(text))))

        ring = max(RING_ARCSEC * self.pixels_per_arcsec(), LEAST_RING * points / abs(scale[0]))
        texts = [new_text(x, y, name, {**next_style(TEXT), "of": name}) for x, y, name in places]
        rings = [(*on_screen(x, y), ring * abs(scale[0])) for x, y, _name in places]
        boxes = boxes_for_names(rings, [size(text) for text in texts], (0, 0, *ax.bbox.size), taken, room)
        for (x, y, name), text, box in zip(places, texts, boxes):
            text["x"], text["y"] = ((np.array(box[:2]) + room) / scale + corner).tolist()
            look = {**next_style(SHAPE), "fill": False, "of": name}
            self.shape_annotations.append(new_shape("circle", (x - ring, y - ring, x + ring, y + ring), look))
            self.text_annotations.append(text)
        self._annot_changed()

    # ------------------------------------------------------------------
    # Drawing them
    # ------------------------------------------------------------------

    def redraw_annotations(self):
        """The annotations drawn again as they are now; the image under
        them is not."""
        ax = self._nav_axes()
        if ax is None or self.current_image_data is None:
            return
        from ..shape_annotations import draw_annotations

        draw_annotations(self, ax)
        # (what the figure shows now: a plot with nothing else changed
        # need not draw it all again)
        state = getattr(self, "_last_rendered_state", None)
        if isinstance(state, dict):
            for name in LISTS.values():
                state[name] = str(getattr(self, name))
        self.canvas.draw_idle()

    def _annot_changed(self, by=None):
        """An annotation was added, changed or removed (``by``: the card that
        did it, and so knows)."""
        self.redraw_annotations()
        self._annot_chosen(by)

    def _annot_chosen(self, by=None):
        """Others are chosen, or those that are have changed: the handles and
        the tool's card, and the one beside the annotation, which is of one."""
        self.refresh_annotation_layer()
        self.refresh_tool_card()
        card = self._annot_card
        if card is not None and card is not by:
            card.close()

    def refresh_annotation_layer(self):
        """The handles, where the annotation is in the view as it is now."""
        if self._annotation_layer is not None:
            self._annotation_layer.refresh()

    def annotation_text_box(self, annotation):
        """Where a text annotation is drawn, (x0, y0, x1, y1) in
        Matplotlib's display pixels; None if it is not drawn."""
        from ..shape_annotations import annotation_artists

        ax = self._nav_axes()
        if ax is None:
            return None
        for artist in annotation_artists(ax, annotation):
            try:
                box = artist.get_window_extent(self.canvas.get_renderer())
            except Exception:
                return None
            pad = 0.0
            if annotation.get("background"):
                # (its ground's padding: 0.3 of the letters' height)
                pad = 0.3 * float(annotation.get("fontsize", 12)) * self.figure.dpi / 72
            return (box.x0 - pad, box.y0 - pad, box.x1 + pad, box.y1 + pad)
        return None

    # ------------------------------------------------------------------
    # Undo
    # ------------------------------------------------------------------

    def remember_change(self, what, kept):
        """``what`` ("Annotation", "Region" and others: Change) is about to be
        changed: ``kept``, how it is now, is what undoing goes back to."""
        self._withdraw_undo()
        self._annot_undo.append(Change(next(_numbers), what, kept))
        del self._annot_undo[:-HISTORY]
        self._annot_redo.clear()

    def forget_change(self, kept):
        """The change that ``kept`` was remembered for has been taken back."""
        if self._annot_undo and self._annot_undo[-1].kept is kept:
            self._annot_undo.pop()

    def say_undoable(self, text, *notes, link=None):
        """What was done, over the foot of the picture, with Undo: the last
        change there is; or with the ``link`` Redo, if that was taken back.
        ``notes`` are lines under it."""
        self.window().statusBar().clearMessage()  # (it may be about what is gone)
        self.page.undo_offered = toast(self, text, *notes, link=link or ("Undo", self.undo_annotation)), text

    def _withdraw_undo(self):
        """The notice with Undo, or Redo, goes: that would be of another change
        now, or of none."""
        page = getattr(self, "page", None)
        if page is not None and page.undo_offered is not None:
            (notice, said), page.undo_offered = page.undo_offered, None
            if notice.accessibleName().startswith(said):  # (it may say something else by now)
                notice.hide()

    def annotation_checkpoint(self):
        """Remember the annotations as they are, before a change to them."""
        self.remember_change("Annotation", snapshot(self.annotation_lists()))

    _history_off = 0.0  # how far the annotations and regions were moved at most since it began, in pixels

    def carry_annotation_history(self, move):
        """They go where ``move`` (sky_view's marks_map) puts them. The history
        stays as long as that is the same place: images pointed at the Sun are
        some thousandths of a pixel from one another in Solar XY."""
        if not (self._annot_undo or self._annot_redo):
            self._history_off = 0.0
            return
        nx, ny = self.current_image_data.shape[:2]
        ends = np.array([(0, 0, nx, nx), (0, ny, 0, ny)], dtype=float)
        self._history_off += float(np.hypot(*(np.array(move(*ends)) - ends)).max())
        if not self._history_off < 0.5:
            self.forget_annotation_history()

    def forget_annotation_history(self):
        """The annotations and regions were placed afresh (another image,
        another frame): what they were before is no longer where to go back to."""
        if self._annot_undo or self._annot_redo:
            self._withdraw_undo()
        self._annot_undo.clear()
        self._annot_redo.clear()
        self._history_off = 0.0

    def _annot_restore(self, kept):
        """The annotations are as ``kept`` (a snapshot) has them again, and
        the same ones are chosen. Returns how they were till now."""
        till_now, lists = snapshot(self.annotation_lists()), self.annotation_lists()
        places = [
            (kind, number)
            for kind, chosen in self.chosen_annotations
            for number, one in enumerate(lists[kind]) if one is chosen
        ]
        homes = self.homes_of([one for items in lists.values() for one in items])
        for kind, items in lists.items():
            items[:] = copy.deepcopy(kept[kind])
        self.homes_go_over(homes)
        self.chosen_annotations = [(kind, lists[kind][at]) for kind, at in places if at < len(lists[kind])]
        return till_now

    def undo_annotation(self):
        """Undo the last change to the annotations or the regions."""
        self._go_back("_annot_undo", "_annot_redo", "undo", "Undone", ("Redo", self.redo_annotation))

    def redo_annotation(self):
        """Make the change that was undone last again."""
        self._go_back("_annot_redo", "_annot_undo", "redo", "Redone", ("Undo", self.undo_annotation))

    def _go_back(self, history, other, do, said, link):
        """The last change in ``history`` is taken back, into the ``other``. What
        it was is told over the picture, with the way back: it may be on a page
        that is not in front, and not what the user had in mind."""
        from ..core.last_change import done  # (which knows the tools from here)

        if self._annot_press_at is not None or self._region_press_at is not None:
            return  # (in the middle of a drag, which Esc drops)
        pane, change = self._last_change(history)
        if change is None:
            # (it may have been pressed for the colours, or a switch)
            its_use = ": Ctrl+Z is for regions and annotations" if do == "undo" else ""
            self.show_status_message(f"Nothing to {do}{its_use}")
            return
        text = f"{said}: {done(self, back=do == 'undo')}"
        getattr(pane, history).remove(change)
        restore = {
            "Region": pane.restore_regions, "Line": pane.restore_line, "Ruler": pane.restore_ruler,
            "Profile": pane.restore_cut,
        }.get(change.what, pane._annot_restore)
        getattr(pane, other).append(Change(next(_numbers), change.what, restore(change.kept)))
        self._annot_changed()
        self.say_undoable(text, link=link)

    def _last_change(self, history):
        """(pane, change): the last change in this pane's ``history``, or a
        later one to the regions made in a pane that follows it: they share
        those. (this pane, None) if there is none."""
        found = [(self, change) for change in getattr(self, history)[-1:]]
        page = getattr(self, "page", None)
        if page is not None:
            for pane in page.sync.followers(self):
                found += [(pane, change) for change in getattr(pane, history) if change.what == "Region"][-1:]
        return max(found, key=lambda item: item[1].number, default=(self, None))

    # ------------------------------------------------------------------
    # The tool
    # ------------------------------------------------------------------

    @property
    def annotation_tool(self):
        """What a press on the image draws: text, arrow, rectangle or ellipse."""
        return shared()["tool"]

    def set_annotation_tool(self, name):
        """Turn the Annotate tool on, drawing ``name``."""
        if name not in TOOLS:
            return
        shared()["tool"] = name
        _keep_shared()
        if self.annotating:
            self.select_annotation(None)  # (what is said is how to draw one)
        else:
            self.annotate_action.setChecked(True)  # (-> _toggle_annotate_mode)

    def _toggle_annotate_mode(self, checked):
        self.annotating = checked
        if checked:
            self.canvas.setCursor(Qt.CrossCursor)
            page = getattr(self, "page", None)
            if page is None or page.active_pane is self:  # (not a pane that only takes the page's tool)
                self.canvas.setFocus()  # (for Delete, Enter and Esc)
            self.share_tool()  # (on a compare page, every pane's)
        else:
            self._end_typing()
            self.chosen_annotations = []
        self._annot_press_at = self._annot_live = None
        self.region_tool_changed()  # (the regions are left be meanwhile; and the tool's card)
        self._annot_chosen()

    def annotations_can_be_held(self):
        """Whether a press takes hold of an annotation: with their tool, and
        with Move, as it does of a region and of a measured line."""
        return self.tool_in_hand() in ("annotate", "move")

    def annotation_overlays(self):
        """What is over the canvas for the annotations: kept out of pictures of it."""
        return [] if self._annotation_layer is None else [self._annotation_layer]

    # ------------------------------------------------------------------
    # Selecting and changing
    # ------------------------------------------------------------------

    def select_annotation(self, kind=None, annotation=None, more=False):
        """Choose ``annotation``, or none; with ``more`` besides those that are
        chosen, or not any more if it was one of them."""
        others = [one for one in self.chosen_annotations if one[1] is not annotation] if more else []
        if annotation is not None and not (more and len(others) < len(self.chosen_annotations)):
            others.append((kind, annotation))
        self.chosen_annotations = others
        if others and self.tool_in_hand() == "move":  # (what Delete takes is one thing)
            self._choose_line(None)
            if self.selected_region is not None:
                self.select_region(None)
        self._annot_chosen()

    def select_all_annotations(self):
        self.chosen_annotations = [
            (kind, one) for kind, items in self.annotation_lists().items() for one in items if not one.get("away")
        ]
        self._annot_chosen()

    def delete_annotation(self, selected=None):
        """Delete the chosen annotations, or the one ``selected``."""
        gone = [
            (kind, one) for kind, one in ([selected] if selected is not None else self.chosen_annotations)
            if any(item is one for item in getattr(self, LISTS[kind]))
        ]
        if not gone:
            self.show_status_message("No annotation is selected")
            return
        self.annotation_checkpoint()
        for kind, annotation in gone:
            items = getattr(self, LISTS[kind])
            items[:] = [item for item in items if item is not annotation]
        said = f"{describe(*gone[0])} deleted" if len(gone) == 1 else f"{len(gone)} annotations deleted"
        self.chosen_annotations = []
        self._annot_changed()
        self.say_undoable(said)

    def duplicate_annotation(self):
        """The chosen ones once more, a little to the right and down on screen."""
        ax = self._nav_axes()
        if not self.chosen_annotations or ax is None:
            return
        dpr = self.canvas.device_pixel_ratio
        (x0, y0), (x1, y1) = ax.transData.inverted().transform([(0, 0), (14 * dpr, -14 * dpr)])
        twins = copy.deepcopy(list(self.chosen_annotations))
        self.annotation_checkpoint()
        for kind, twin in twins:
            moved(kind, twin, x1 - x0, y1 - y0)
            getattr(self, LISTS[kind]).append(twin)
        self.chosen_annotations = twins
        self._annot_changed()

    def clear_annotations(self):
        """Delete every annotation of this image; Undo brings them back."""
        count = self.annotation_count()
        if not count:
            self.show_status_message("There are no annotations on this image")
            return
        self.annotation_checkpoint()
        for name in LISTS.values():
            getattr(self, name).clear()
        self.chosen_annotations = []
        self._annot_changed()
        self.say_undoable("Annotation deleted" if count == 1 else f"{count} annotations deleted")

    def set_annotation_look(self, **look):
        """``look`` (color, casing) for the chosen annotations, and for the
        next ones of every kind."""
        shared().update(look)
        _keep_shared()
        self._change_chosen(lambda _kind: look)

    def set_annotation_size(self, name):
        """The size ``name`` ("S", "M" or "L") for the chosen annotations, and
        for the next ones of their kind; without any, of what the tool draws."""
        kinds = {kind for kind, _one in self.chosen_annotations} or {TOOLS[self.annotation_tool][0]}
        for kind in kinds:
            shared()["styles"][kind] = {**shared()["styles"][kind], **SIZES[kind][name]}
        _keep_shared()
        self._change_chosen(lambda kind: SIZES[kind][name])

    def _change_chosen(self, look_of):
        """The chosen annotations take ``look_of(kind)``, as one step to undo."""
        others = [
            (kind, one) for kind, one in self.chosen_annotations
            if any(one.get(key) != value for key, value in look_of(kind).items())
        ]
        if not others:
            self.refresh_tool_card()
            return
        self.annotation_checkpoint()
        for kind, one in others:
            one.update(look_of(kind))
        self._annot_changed()

    def annotation_edited(self, kind, annotation, by=None):
        """``annotation`` was changed on its card: it is drawn so, and the
        next of its kind will look like it."""
        state = shared()
        state["styles"][kind] = style_of(kind, annotation)
        if annotation.get("color"):
            state["color"] = annotation["color"]
        _keep_shared()
        self._annot_changed(by=by)

    def edit_annotation(self):
        """Change the selected annotation: a text's words where they are,
        anything else on its card."""
        selected = self.selected_annotation
        if selected is None:
            self.show_status_message("Click an annotation first, to select it")
        elif selected[0] == TEXT:
            self._type_text(selected[1]["x"], selected[1]["y"], selected[1])
        else:
            self.show_annotation_properties()

    def show_annotation_properties(self):
        """What the selected annotation can be set to, on a card beside it."""
        from .annotation_card import AnnotationCard

        if self.selected_annotation is None:
            self.show_status_message("Click an annotation first, to select it")
            return
        self.selected_annotation = self.selected_annotation  # (of several that one alone)
        self._annot_chosen()
        self._annot_card = AnnotationCard(self)
        self._annot_card.open_beside_it()

    def take_back_annotation(self, by):
        """What the card ``by`` has changed is as it was: Esc on it."""
        if self._annot_undo:  # (a film that went on may have led to another view, which has none)
            self._annot_restore(self._annot_undo.pop().kept)
            self._annot_changed(by=by)

    def annotation_card_gone(self, card):
        if self._annot_card is card:
            self._annot_card = None

    def annotation_step(self):
        """How far one is with the tool, for the line of its card."""
        if self._annot_editor is not None and self._annot_editor.active():
            return "typing"
        chosen = len(self.chosen_annotations)
        return "several" if chosen > 1 else "chosen" if chosen else self.annotation_tool

    def selected_annotation_outline(self):
        """Points round the chosen annotations, on the canvas; none without one."""
        if self._nav_axes() is None:
            return []
        return [point for kind, one in self.chosen_annotations for point in self.annotation_outline(kind, one)]

    def annotation_outline(self, kind, annotation):
        """Points round ``annotation``, on the canvas."""
        layer = self._annotation_layer
        if kind == TEXT:
            box = self.annotation_text_box(annotation)
            return [] if box is None else [layer.from_display(x, y) for x in box[::2] for y in box[1::2]]
        if kind == ARROW:
            return layer.to_widget([(annotation["x1"], annotation["y1"]), (annotation["x2"], annotation["y2"])])
        return layer.to_widget(shape_outline(annotation, self.pixels_per_arcsec()))

    # ------------------------------------------------------------------
    # Typing text on the image
    # ------------------------------------------------------------------

    def _type_text(self, x, y, existing=None):
        """Show the field to type text at (x, y), pixels of the image: a
        new one, or ``existing`` again."""
        from ..shape_annotations import annotation_artists
        from .annotation_ui import TextEditor

        ax = self._nav_axes()
        if ax is None:
            return
        if self._annot_editor is None:
            self._annot_editor = TextEditor(self.canvas)
            self._annot_editor.finished.connect(self._typing_finished)
        editor = self._annot_editor
        editor.finish(True)
        look = existing if existing is not None else {**new_text(0, 0, ""), **next_style(TEXT)}
        self._annot_editing = existing
        self._annot_typing_at = (float(x), float(y))
        if existing is not None:
            # Its drawing goes while it is typed over
            for artist in annotation_artists(ax, existing):
                artist.set_visible(False)
            self.canvas.draw_idle()
        dpr = self.canvas.device_pixel_ratio
        (at,) = self._annotation_layer.to_widget([(x, y)])
        editor.start(
            at,
            existing["text"] if existing is not None else "",
            look,
            float(look.get("fontsize", 12)) * self.figure.dpi / 72 / dpr,
        )
        self.refresh_tool_card()  # (what the keys do now)

    def _end_typing(self):
        if self._annot_editor is not None:
            self._annot_editor.finish(True)

    def _typing_finished(self, keep):
        editor = self._annot_editor
        self._annot_typing_ended = time.monotonic()
        words = editor.text().strip()
        existing, self._annot_editing = self._annot_editing, None
        if existing is None:
            if keep and words:
                x, y = self._annot_typing_at
                annotation = new_text(x, y, words, next_style(TEXT))
                self.annotation_checkpoint()
                self.text_annotations.append(annotation)
                self.selected_annotation = (TEXT, annotation)
        elif keep and not words:
            self.delete_annotation((TEXT, existing))
        elif keep and words != existing.get("text"):
            self.annotation_checkpoint()
            existing["text"] = words
        self._annot_changed()
        if self.annotations_can_be_held() and not editor.clicked_away:
            self.canvas.setFocus()

    # ------------------------------------------------------------------
    # Picking with the mouse
    # ------------------------------------------------------------------

    def _annot_tolerance(self):
        return GRAB_PX * self.canvas.device_pixel_ratio

    def _annot_display(self, points):
        return [tuple(p) for p in self._nav_axes().transData.transform(points)]

    def _annot_hit(self, kind, annotation, point, tolerance):
        """Whether ``point`` (display pixels) is on ``annotation``. (With Move
        the picture is dragged in a shape that is filled, too.)"""
        if kind == ARROW:
            tail, head = self._annot_display(
                [(annotation["x1"], annotation["y1"]), (annotation["x2"], annotation["y2"])]
            )
            return segment_distance(point, tail, head) <= tolerance
        if kind == TEXT:
            box = self.annotation_text_box(annotation)
            if box is None:
                return False
            x0, y0, x1, y1 = box
            return x0 - 3 <= point[0] <= x1 + 3 and y0 - 3 <= point[1] <= y1 + 3
        outline = self._annot_display(shape_outline(annotation, self.pixels_per_arcsec()))
        if outline_distance(point, outline) <= tolerance:
            return True
        return self.annotating and bool(annotation.get("fill")) and inside(point, outline)

    def _annot_at(self, event):
        """The annotation under the mouse, the one drawn on top first:
        (kind, annotation) or None."""
        if event.x is None or self._nav_axes() is None:
            return None
        point, tolerance = (event.x, event.y), self._annot_tolerance()
        for kind in (ARROW, TEXT, SHAPE):
            for annotation in reversed(getattr(self, LISTS[kind])):
                try:
                    if self._annot_hit(kind, annotation, point, tolerance):
                        return kind, annotation
                except Exception:
                    logger.debug("An annotation could not be picked", exc_info=True)
        return None

    def _annot_grab(self, event):
        """What of the chosen annotations the mouse at ``event`` would take:
        of one that is alone ("end", 0 or 1) of an arrow, or ("handle", index)
        or ("turn", None) of a shape; ("move", None) of them all; or None."""
        if event.x is None or self._nav_axes() is None:
            return None
        if len(self.chosen_annotations) == 1:
            grab = self._annot_handle(*self.chosen_annotations[0], (event.x, event.y))
            if grab is not None:
                return grab
        return None if self._chosen_at(event) is None else ("move", None)

    def _annot_handle(self, kind, annotation, point):
        """The handle of ``annotation`` that is at ``point`` (display pixels)."""
        layer = self._annotation_layer
        mouse = layer.from_display(*point)

        def far(at):
            return math.hypot(at.x() - mouse.x(), at.y() - mouse.y())

        if kind == ARROW:
            ends = layer.to_widget([(annotation["x1"], annotation["y1"]), (annotation["x2"], annotation["y2"])])
            index = min((1, 0), key=lambda index: far(ends[index]))  # (the head, where they meet)
            return ("end", index) if far(ends[index]) <= HANDLE_GRAB_PX else None
        if kind != SHAPE:
            return None
        corners, angle = shape_box(annotation, self.pixels_per_arcsec()), shape_angle(annotation)
        if annotation.get("type") in TURNS and far(layer.turn_handle(corners, angle)[0]) <= HANDLE_GRAB_PX:
            return ("turn", None)
        even = annotation.get("type") in EVEN
        near = [(far(at), index) for index, at in layer.shown_handles(corners, angle) if not even or index < 4]
        return ("handle", min(near)[1]) if near and min(near)[0] <= HANDLE_GRAB_PX else None

    def annotation_hold(self, event):
        """What a press at ``event`` takes hold of: (what of it: _annot_grab,
        the annotation, or None for those that are chosen); None for nothing."""
        if not self.annotations_can_be_held():
            return None
        grab = self._annot_grab(event)
        if grab is not None:
            return grab, None
        hit = self._annot_at(event)
        return None if hit is None else (("move", None), hit)

    def annotation_cursor(self, event):
        """The cursor for the mouse at ``event``: what a press would do; None
        where that is another tool's."""
        press = self._annot_press_at
        if press is not None and press["grab"] is not None:
            grab = press["grab"]
        else:
            hold = self.annotation_hold(event)
            if hold is None:
                if not self.annotating:
                    return None
                return Qt.IBeamCursor if self.annotation_tool == "text" else Qt.CrossCursor
            grab = hold[0]
        if grab[0] == "move":
            return Qt.SizeAllCursor
        if grab[0] in ("end", "draw"):
            return Qt.CrossCursor
        if grab[0] == "turn":
            return turn_cursor(self.canvas.device_pixel_ratio)
        # The way the handle pulls on screen (an axis may run backwards)
        shape = self.selected_annotation[1]
        hx, hy = HANDLES[grab[1]]
        pull = (0 if hx is None else 2 * hx - 1, 0 if hy is None else 2 * hy - 1)
        ((dx, dy),) = turned([pull], (0.0, 0.0), shape_angle(shape))
        cx, cy = shape["center_x"], shape["center_y"]
        (px0, py0), (px1, py1) = self._annot_display([(cx, cy), (cx + dx, cy + dy)])
        way = math.degrees(math.atan2(py1 - py0, px1 - px0)) % 180
        return (Qt.SizeHorCursor, Qt.SizeBDiagCursor, Qt.SizeVerCursor, Qt.SizeFDiagCursor)[
            int((way + 22.5) // 45) % 4
        ]

    # ------------------------------------------------------------------
    # The mouse and the keys
    # ------------------------------------------------------------------

    def _annot_press(self, event):
        ax = self._nav_axes()
        if (
            not self.annotations_can_be_held() or ax is None or event.inaxes is not ax
            or self.current_image_data is None
        ):
            return
        typing_ended = time.monotonic() - getattr(self, "_annot_typing_ended", 0.0) < TYPING_ENDED_S
        if self._annot_editor is not None and self._annot_editor.active():
            self._end_typing()
            typing_ended = True
        if event.button != 1 or self._taken_already():  # (a right click opens a menu: core/canvas_menu.py)
            return
        more, hold = shift_held(event), self.annotation_hold(event)
        grab, hit = hold if hold is not None else (None, None)
        if hit is not None:
            self.select_annotation(*hit, more=more)
        elif grab is None and self.tool_in_hand() == "move":
            if self.chosen_annotations and not more:
                self.select_annotation(None)
            return  # (the picture is dragged)
        if event.dblclick and grab is None:
            return
        self._annot_press_at = dict(
            x=event.x,
            y=event.y,
            data=(event.xdata, event.ydata),
            grab=grab,
            dragging=False,
            opens=event.dblclick,  # (once the button is up: a card has the mouse from then on)
            only_ends_typing=typing_ended and grab is None,
            # (one of those chosen, clicked with Shift, is let go)
            lets_go=self._chosen_at(event) if more and grab == ("move", None) and hit is None else None,
        )

    def _chosen_at(self, event):
        point, tolerance = (event.x, event.y), self._annot_tolerance()
        return next((one for one in self.chosen_annotations if self._annot_hit(*one, point, tolerance)), None)

    def _taken_already(self):
        """Whether the press is of a region or of a measured line, which lie over
        the annotations."""
        region = self._region_press_at
        return self._measure_press is not None or region is not None and region["grab"] is not None

    def _annot_begin_drag(self, press):
        """The first move of a drag: on nothing, a new arrow or shape is
        begun; on what is chosen, that is about to change. False if
        the drag is of nothing."""
        scale = self.pixels_per_arcsec()
        if press["grab"] is None:
            kind, shape_type = TOOLS[self.annotation_tool]
            if kind == TEXT or press["only_ends_typing"]:
                return False
            x0, y0 = press["data"]
            self.annotation_checkpoint()
            if kind == ARROW:
                annotation = new_arrow(x0, y0, x0, y0, next_style(ARROW))
            else:
                annotation = new_shape(shape_type, (x0, y0, x0, y0), next_style(SHAPE))
            getattr(self, LISTS[kind]).append(annotation)
            self.selected_annotation = (kind, annotation)
            press["grab"] = ("draw", None)
        else:
            self.annotation_checkpoint()
        press["start"] = copy.deepcopy([one for _kind, one in self.chosen_annotations])
        kind, annotation = self.selected_annotation
        if kind == SHAPE:
            press["box"] = (shape_box(annotation, scale), shape_angle(annotation))
        return True

    def _annot_motion(self, event):
        press = self._annot_press_at
        if press is None or event.x is None:
            return
        if not press["dragging"]:
            away = max(abs(event.x - press["x"]), abs(event.y - press["y"]))
            if away <= CLICK_PX * self.canvas.device_pixel_ratio or not self._annot_begin_drag(press):
                return
            press["dragging"] = True
        if not self.chosen_annotations:
            return  # (deleted meanwhile)
        x, y = (float(v) for v in self._data_in_axes(event))
        if press["grab"][0] == "move":
            self._annot_move(press, x, y, shift_held(event))
        else:
            self._annot_shape(press, x, y, shift_held(event))
        self.keep_card_clear(event)
        self._annot_draw_live()
        self._annotation_layer.refresh()

    def _annot_move(self, press, x, y, straight):
        """What is chosen goes with the mouse, to (x, y): ``straight`` along
        the rows or the columns alone."""
        dx, dy = x - press["data"][0], y - press["data"][1]
        if straight:
            dx, dy = (dx, 0.0) if abs(dx) >= abs(dy) else (0.0, dy)
        for (kind, one), start in zip(self.chosen_annotations, press["start"]):
            one.update(copy.deepcopy(start))
            moved(kind, one, dx, dy)

    def _annot_shape(self, press, x, y, even):
        """The one that is chosen is drawn, sized or turned by the mouse at
        (x, y): ``even`` with equal sides, or in steps of 15°."""
        (kind, annotation), (start,) = self.selected_annotation, press["start"]
        (grab, index), (x0, y0), scale = press["grab"], press["data"], self.pixels_per_arcsec()
        if kind == ARROW:
            index = 1 if grab == "draw" else index
            other = (start["x1"], start["y1"]) if index == 1 else (start["x2"], start["y2"])
            if even:
                x, y = snapped_end(other[0], other[1], x, y)
            annotation[f"x{index + 1}"], annotation[f"y{index + 1}"] = x, y
        elif grab == "draw":
            box = even_box(x0, y0, x, y) if even else (x0, y0, x, y)
            set_shape_box(annotation, box, pixels_per_arcsec=scale)
        elif grab == "turn":
            corners, angle = press["box"]
            annotation["angle"] = turned_angle(corners, angle, (x0, y0), (x, y), snap=even)
        else:
            corners, angle = press["box"]
            even = even or annotation.get("type") in EVEN
            set_shape_box(annotation, resized_box(corners, index, x, y, angle, even), pixels_per_arcsec=scale)

    def _annot_release(self, event):
        if event.button != 1:
            return
        press, self._annot_press_at = self._annot_press_at, None
        if press is None:
            return
        self.card_can_come_back()
        if press["dragging"]:
            self._annot_live = None
            if not self.chosen_annotations:
                pass  # (deleted meanwhile)
            elif press["grab"][0] == "draw" and not self._annot_big_enough(*self.selected_annotation):
                # Too small to be meant: as if nothing had been drawn
                self._annot_drop(press)
            elif [one for _kind, one in self.chosen_annotations] == press["start"] and self._annot_undo:
                self._annot_undo.pop()  # (moved back to where it was)
            self._annot_changed()
        elif press["opens"]:
            self.edit_annotation()
        elif press["lets_go"] is not None:
            self.select_annotation(*press["lets_go"], more=True)
        elif press["grab"] is not None or press["only_ends_typing"]:
            pass
        elif self.annotation_tool == "text":
            self.select_annotation(None)
            self._type_text(*press["data"])
        elif self.chosen_annotations:
            self.select_annotation(None)

    def _annot_drop(self, press):
        """The drag that began with ``press`` has changed nothing. (If images went on
        meanwhile there may be no way back, forget_annotation_history: what was moved
        stays where the mouse had it then, and what was begun goes all the same.)"""
        begun = press["grab"][0] == "draw"
        if self._annot_undo:
            self._annot_restore(self._annot_undo.pop().kept)
        elif begun:
            for items in self.annotation_lists().values():
                items[:] = [one for one in items if not any(one is chosen for _kind, chosen in self.chosen_annotations)]
        if begun:
            self.chosen_annotations = []

    def _annot_big_enough(self, kind, annotation):
        """Whether a drawn arrow or shape is more than a click across on
        screen."""
        least = CLICK_PX * self.canvas.device_pixel_ratio
        if kind == ARROW:
            (x1, y1), (x2, y2) = self._annot_display(
                [(annotation["x1"], annotation["y1"]), (annotation["x2"], annotation["y2"])]
            )
            return math.hypot(x2 - x1, y2 - y1) > 2 * least
        x1, y1, x2, y2 = shape_box(annotation, self.pixels_per_arcsec())
        (px1, py1), (px2, py2) = self._annot_display([(x1, y1), (x2, y2)])
        return min(abs(px2 - px1), abs(py2 - py1)) > least

    def _annot_key(self, event):
        """Delete or Backspace deletes the chosen annotations, Enter changes
        the one there is. Esc drops a drag, or lets go of what is chosen, or
        else puts the Annotate tool away."""
        if not self.annotations_can_be_held() or getattr(self.canvas, "key_taken", False):
            return
        press = self._annot_press_at
        if event.key == "escape":
            if press is not None and press["dragging"]:
                self._annot_press_at = self._annot_live = None
                self._annot_drop(press)
                self._annot_changed()
            elif self.annotating:
                if self.chosen_annotations:
                    self.select_annotation(None)
                else:
                    self.end_tool()
            elif self.chosen_annotations and not (self.page.player.playing or self.window().isFullScreen()):
                self.select_annotation(None)
                return
            else:
                return  # (it ends the movie, or the full screen)
        elif press is not None or not self.chosen_annotations:
            return
        elif event.key in ("delete", "backspace"):
            self.delete_annotation()
        elif event.key in ("enter", "return"):
            self.edit_annotation()
        else:
            return
        self.canvas.key_taken = True  # (not the window's key as well)

    # ------------------------------------------------------------------
    # Following the mouse: what is dragged alone is drawn, over a picture
    # of the rest of the figure
    # ------------------------------------------------------------------

    def _annot_begin_live(self):
        from ..shape_annotations import annotation_artists

        ax = self._nav_axes()
        artists = [artist for _kind, one in self.chosen_annotations for artist in annotation_artists(ax, one)]
        background = None
        try:
            for artist in artists:
                artist.set_visible(False)
            # Into the buffer only (not the Qt canvas's draw, which would
            # put the figure without the annotation on screen)
            FigureCanvasAgg.draw(self.canvas)
            background = self.canvas.copy_from_bbox(self.figure.bbox)
        except Exception as e:
            logger.debug(f"Annotation drawn without blitting: {e}")
        finally:
            for artist in artists:
                artist.set_visible(True)
        self._annot_live = {"ax": ax, "background": background, "stale": False}

    def annotation_picture_stale(self):
        """The figure was drawn afresh: the picture under a dragged
        annotation is no longer what is behind it."""
        if self._annot_live is not None:
            self._annot_live["stale"] = True

    def _annot_draw_live(self):
        """The chosen annotations as they are now."""
        from ..shape_annotations import redraw_annotation

        ax = self._nav_axes()
        live = self._annot_live
        if live is None or live["stale"] or live["ax"] is not ax:
            self._annot_begin_live()
            live = self._annot_live
        artists = [artist for kind, one in self.chosen_annotations for artist in redraw_annotation(self, ax, kind, one)]
        if live["background"] is None:
            self.canvas.draw()
            return
        try:
            # (the whole figure: a part lands askew at a fractional scale)
            self.canvas.restore_region(live["background"])
            for artist in artists:
                ax.draw_artist(artist)
            self.canvas.blit(self.figure.bbox)
        except Exception as e:
            logger.debug(f"Annotation blit failed, drawing whole: {e}")
            self.canvas.draw()


class AnnotationCommandsMixin:
    """The main window's commands on annotations, on the pane in use.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_action``, ``refresh_commands``, ``tab_widget``
    """

    def _annotation_pane(self):
        """The pane in use, if it has an image to annotate."""
        pane = self.tab_widget.currentWidget()
        if pane is None or pane.current_image_data is None:
            say_image_needed(self)
            return None
        return pane

    def annotate_with(self, tool):
        """Turn the Annotate tool on, drawing ``tool`` (text, arrow,
        rectangle, ellipse)."""
        pane = self._annotation_pane()
        if pane is not None:
            pane.close_overview()  # (it goes on the image)
            pane.set_annotation_tool(tool)
            pane.canvas.setFocus()

    def annotation_command(self, name, *args):
        """``name`` of the pane's annotation commands (add_radius_circle,
        edit_annotation, delete_annotation, clear_annotations,
        undo_annotation, redo_annotation)."""
        pane = self._annotation_pane()
        if pane is not None:
            getattr(pane, name)(*args)
