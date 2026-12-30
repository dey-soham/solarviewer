"""
The tools of the dynamic spectrum viewer: the column at the left of the plot, and
over the plot the card of the one in the hand, which says what to do with it now.

And what there is elsewhere at the time under the pointer, or at the one clicked:
SolarViewer's image, the Sun's activity, Helioviewer.
"""

from types import SimpleNamespace
from typing import NamedTuple

import numpy as np
from PyQt5.QtCore import QPoint, QRect, Qt
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.floating import Floating
from ..ui.busy import busy
from ..ui.controls import Glide
from ..ui.messages import not_opened, toast
from ..ui.rail import TOOL, ZOOM, Rail, SmallTool, rail_tool
from ..ui.styles import SPACE_M
from ..ui.widgets import quiet_button, rule
from .spectra_common import clock, digits_apart, set_tip, utc


class Tool(NamedTuple):
    word: str  # under its icon, and in the menus
    icon: str
    key: str
    does: str  # after its name, in its tooltip
    line: str  # what to do with it, on its card


MOVE = "pan"  # the tool that has no card
TOOLS = {
    MOVE: Tool(
        "Move", "hand", "H",
        "drag the spectrum, scroll to zoom, double-click to go closer. With every tool the middle button "
        "drags it and the right one draws a box to zoom to; over an axis they go along that axis alone", "",
    ),
    "roi": Tool(
        "Mask", "region-blank", "M",
        "hide a part. What is in the box you drag is left out of the picture and of the file saved",
        "Drag a box over what to hide",
    ),
    "keep": Tool(
        "Keep", "region-keep", "K",
        "protect a part. What is in the box you drag is never taken for interference",
        "Drag a box over what is no interference, such as a burst",
    ),
    "cross": Tool(
        "Profile", "profile", "P",
        "the light curve and the spectrum through a point",
        "Click a point for its light curve and its spectrum",
    ),
    "drift": Tool(
        "Drift", "drift", "D",
        "how fast a burst drifts down in frequency, and how fast its source moves out from the Sun",
        "Draw a line along a burst, or click its two ends",
    ),
}

EDGE, PAD = 12, 6  # pixels: from the edge of the plot to the card, and round what is on it
NEAR = 24  # the pointer at work this close to the card has it go to the other edge
RISE, RISE_MS = 4, 160  # pixels it comes up by as the tool is taken
NO_LIMIT = 16777215  # (Qt's QWIDGETSIZE_MAX)


class SpectrumCard(Floating):
    """The card of the tool in the hand, over the plot: a line that says what to
    do now, what can be done with what is there, and Done. (The main window's is
    core/tool_card.py; this one looks and behaves the same.)"""

    def __init__(self, canvas, done):
        super().__init__(SimpleNamespace(_grid_host=canvas))
        self.setObjectName("ToolCard")
        self._canvas, self._done = canvas, done
        self._tool = None
        self._low = self._gave_way = False  # at the lower edge; gone there for the pointer
        column = QVBoxLayout(self)
        column.setContentsMargins(PAD, PAD, PAD, PAD)
        column.setSpacing(PAD)
        self._rows = [QHBoxLayout() for _ in range(2)]
        for row in self._rows:
            row.setSpacing(SPACE_M)
            column.addLayout(row)
        self.line = QLabel(self)
        self.line.setObjectName("Label")
        self.deeds = []  # the buttons before Done that are there now
        self.done_button = QPushButton("Done", self)
        self.done_button.setToolTip("Done (Esc): back to the tool Move")
        self.done_button.setFocusPolicy(Qt.TabFocus)  # (a click leaves the keys to the plot)
        self.done_button.clicked.connect(lambda: done())
        self._rise = Glide(self, self._lift, RISE_MS)
        canvas.installEventFilter(self)

    def deed(self, words, tip, do):
        """A button that can stand on it."""
        button = quiet_button(words, lambda: do(), self)
        button.setToolTip(tip)
        button.setFocusPolicy(Qt.TabFocus)
        button.hide()
        return button

    def show_tool(self, tool, line, deeds, lines=()):
        """``line`` says what to do with ``tool``, ``deeds`` are the buttons for
        what is there. It has room for the widest of the ``lines`` there are for
        the tool: it stays as it is while one goes from step to step."""
        if tool == MOVE or not self.picture_seen():
            self._tool = None if tool == MOVE else tool
            self.hide()
            return
        taken = tool != self._tool or self.isHidden()
        if tool != self._tool:
            self._low = self._gave_way = False
        self._tool = tool
        for button in {*self.deeds, *deeds}:
            button.setVisible(button in deeds)
        self.deeds = list(deeds)
        self.line.setText(line)
        self._widest = max(map(self.line.fontMetrics().horizontalAdvance, {line, *lines})) + 2
        self._fit()
        self.place()
        if taken:
            self.show()
            self._rise.go(0.0, 1.0)
        self.raise_()

    def _fit(self):
        """In one row if the plot has room for that, else in two, the line in as
        many rows of words as it needs."""
        room = self.picture_area().width() - 2 * PAD
        beside = [*self.deeds, self.done_button]
        needs = sum(button.sizeHint().width() + SPACE_M for button in beside) + 2 * PAD
        one = self._widest + needs <= room
        folded = not one and self._widest + 2 * PAD > room
        for number, row in enumerate(self._rows):
            while row.count():
                row.takeAt(0)
            if one:
                widgets = [self.line, *beside] if number == 0 else []
            else:
                widgets = [self.line] if number == 0 else [None, *beside]
            for widget in widgets:
                if widget is None:
                    row.addStretch(1)
                else:
                    row.addWidget(widget, int(widget is self.line))
        self.line.setWordWrap(folded)
        self.line.setAlignment(Qt.AlignVCenter | (Qt.AlignHCenter if one else Qt.AlignLeft))
        self.line.setContentsMargins(PAD, 0, 0 if one else PAD, 0)
        width = room - 2 * PAD if folded else self._widest + PAD
        self.line.setMinimumWidth(max(1, width))
        self.line.setMaximumWidth(max(1, width) if folded else NO_LIMIT)
        self.layout().activate()
        height = self.layout().heightForWidth(width + 2 * PAD) if folded else self.sizeHint().height()
        self.resize(self.sizeHint().width(), height)

    # ------------------------------------------------------ where it stands
    def picture_area(self):
        """The spectrum itself, in the places of the canvas."""
        view, box = self._canvas.graphics_widget, self._canvas.plot_item.vb.sceneBoundingRect()
        return QRect(view.mapFromScene(box.topLeft()), view.mapFromScene(box.bottomRight()))

    def picture_seen(self):
        return self._canvas._data is not None and self._canvas.isVisibleTo(self._canvas.window())

    def picture_changed(self):
        if self._tool is not None and self.picture_seen():
            self._fit()
            self.place()

    def repaint_picture(self):
        self._canvas.graphics_widget.viewport().update()

    def _place_at(self, low):
        area = self.picture_area()
        x = area.center().x() - self.width() // 2
        return self.kept_in(QPoint(x, area.bottom() + 1 - EDGE - self.height() if low else area.top() + EDGE))

    def place(self):
        if self._held is None:
            self.put(self._place_at(self._low) if self._free is None else self.free_place())

    def put_back(self):
        self._low = False
        self.place()

    def _lift(self, risen):
        if self._free is None and self._held is None:
            self.put(self._place_at(self._low) + QPoint(0, round(RISE * (1 - risen))))

    def keep_clear(self, scene_x, scene_y):
        """The pointer is at work there: the card goes to the other edge if it
        is in the way. Once: who wants the card then can get to it."""
        if self._gave_way or self.isHidden():
            return
        at = self._canvas.graphics_widget.mapFromScene(scene_x, scene_y)
        if self.geometry().adjusted(-NEAR, -NEAR, NEAR, NEAR).contains(at):
            self._gave_way, self._free = True, None
            self._low = self.geometry().center().y() < self.picture_area().center().y()
            self._rise.stop()
            self.put(self._place_at(self._low))

    def let_go(self):
        """Nothing is in the hand any more."""
        self._gave_way = False


class SpectraToolsMixin:
    """The tools of :class:`MainWindow`, and what there is at the time pointed at.

    Host attributes/methods used:

    ``_copy_measured``, ``_drift_rate``, ``_file_ranges``,
    ``_global_masked_freq_indices``, ``_hide_always``, ``_image_time``,
    ``_image_time_pinned``, ``_keep_roi_values``, ``_mask_roi_values``,
    ``_original_data``, ``_range``, ``_rfi_enabled``, ``_select_region``,
    ``_selected_region``, ``_set_range_edits``, ``_show_keep_boxes``,
    ``_time_axis``, ``_unit_shown``, ``_update_status_summary``,
    ``_why_blank``, ``activityBtn``, ``atTimeLabel``,
    ``atTimeNote``, ``canvas``, ``deleteSelectedRegion``, ``gotoEdit``,
    ``helioviewerBtn``, ``imageAtTimeBtn``, ``onExtendSelectedMask``,
    ``rangeFromEdit``, ``rangeToEdit``, ``resetViewAct``, ``rfiBtn``,
    ``sendTimeToViewer``, ``zoomInAct``, ``zoomOutAct``
    """

    # ------------------------------------------------------------- the column
    def _create_tools(self):
        """The tools as commands, for the column and the menus."""
        self.toolActs = {}
        for name, tool in TOOLS.items():
            act = QAction(tool.word, self, checkable=True)
            act.setShortcut(tool.key)
            act.setToolTip(f"{tool.word} ({tool.key}): {tool.does}")
            self.toolActs[name] = act
        self.toolActs[MOVE].setChecked(True)
        self._active_tool = MOVE

    def _tool_rail(self, page):
        """The column of the tools, and of the ways to look, on ``page``."""
        rail = Rail(page)
        self._rail_buttons = {}
        for name, tool in TOOLS.items():
            if name in ("roi", "cross"):  # (after Move, which changes nothing; and before what measures)
                rail.add(self._rail_line())
            button = self._rail_buttons[name] = rail_tool(self.toolActs[name], tool.icon, tool.word)
            rail.add(button)
        self.panBtn, self.roiButton, self.keepBtn, self.crossBtn, self.driftBtn = self._rail_buttons.values()
        for name, button in self._rail_buttons.items():
            act = self.toolActs[name]
            button.toggled.connect(act.setChecked)
            if name == MOVE:
                act.triggered.connect(self._choose_pan)
            else:
                act.toggled.connect(lambda on, n=name: self._choose_tool(n, on))
        rail.add(self._rail_line(), steps=(0, 1))
        self.wholeBtn = rail_tool(self.resetViewAct, "maximize", "Show all")
        rail.add(self.wholeBtn, steps=(0, 1))
        zoom = QWidget()
        zoom.setFixedSize(ZOOM)
        row = QHBoxLayout(zoom)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        name = QLabel("Zoom")
        name.setObjectName("Caption")
        name.setAlignment(Qt.AlignCenter)
        farther, closer = (
            SmallTool(act, icon, word)
            for act, icon, word in ((self.zoomOutAct, "minus", "Zoom out"), (self.zoomInAct, "plus", "Zoom in"))
        )
        for part, stretch in ((farther, 0), (name, 1), (closer, 0)):
            row.addWidget(part, stretch)
        rail.add(zoom, steps=(0,))
        return rail

    @staticmethod
    def _rail_line():
        line = rule()
        line.setFixedWidth(TOOL.width())
        return line

    def _make_card(self):
        """The card of the tool in the hand, and what can stand on it."""
        card = self.toolCard = SpectrumCard(self.canvas, self._choose_pan)
        self._card_remove = card.deed("Remove", "Remove the box that is selected (Delete). Undo brings it back",
                                      self.deleteSelectedRegion)
        self._card_extend = card.deed("At all times", "Hide its channels at all times of the file",
                                      self.onExtendSelectedMask)
        self._card_flag = card.deed("Remove interference", "Keep works only while interference is removed. Press here to remove it",
                                    lambda: self.rfiBtn.setChecked(True))
        self._card_copy = card.deed("Copy", "Copy the measurement as text, with its dates", self._copy_measured)
        self.canvas.workingAt.connect(card.keep_clear)
        self.canvas.workOver.connect(card.let_go)
        self.canvas.driftBegun.connect(self._refresh_card)

    # --------------------------------------------------------- the one in hand
    def _tools(self):
        """The tools' buttons, by name; Move is on when none of them is."""
        return {name: button for name, button in self._rail_buttons.items() if name != MOVE}

    def _choose_pan(self):
        for name in self._tools():
            self.toolActs[name].setChecked(False)
        self.toolActs[MOVE].setChecked(True)
        self.canvas.graphics_widget.setFocus()

    def _choose_tool(self, name, on):
        """The tool ``name`` taken, and the one before it put away; or itself
        put away. Without a spectrum none is taken."""
        if on and self._original_data is None:
            self.toolActs[name].setChecked(False)
            return
        if on:
            for other in self._tools():
                if other != name:
                    self.toolActs[other].setChecked(False)
        if name in ("roi", "keep"):
            self.canvas.enable_roi_selector(on, self._mask_roi_values if name == "roi" else self._keep_roi_values)
            self._show_keep_boxes()
        elif name == "cross":
            self.canvas.enable_cross_section(on)
        else:
            self.canvas.enable_drift(on)
        self._active_tool = next((n for n in self._tools() if self.toolActs[n].isChecked()), MOVE)
        self.toolActs[MOVE].setChecked(self._active_tool == MOVE)
        if self._selected_region is not None:
            self._select_region(None)
        self._refresh_card()
        self._update_status_summary()

    def _refresh_card(self):
        """What is to be done with the tool in the hand is another."""
        if getattr(self, "toolCard", None) is None:
            return
        name = self._active_tool
        tool, chosen, deeds = TOOLS[name], self._selected_region is not None, []
        line, lines = tool.line, [tool.line]
        if name in ("roi", "keep"):
            lines.append("Selected: Delete removes it")
            if chosen:
                line = lines[-1]
                deeds = [self._card_remove, *([self._card_extend] if name == "roi" else [])]
            elif name == "keep" and not self._rfi_enabled:
                deeds = [self._card_flag]
        elif name == "drift":
            lines.append("Let go where it ends" if self.canvas.drawing else "Now click where it ends")
            step = len(self.canvas._drift_points)
            if step == 1:
                line = lines[-1]
            elif step == 2:
                line = f"{self._drift_rate}. Draw along another burst, or click its ends"
                deeds = [self._card_copy]
        self.toolCard.show_tool(name, line, deeds, lines)

    def stepBack(self):
        """Escape, one thing at a time: a drag, a time being typed, half a drift
        measurement, the box selected, the time held, and last the tool."""
        typed = QApplication.focusWidget()
        if self.canvas.view.cancel():
            return  # (a drag)
        if isinstance(typed, QLineEdit):
            if typed is self.gotoEdit:
                typed.clear()
            elif typed in (self.rangeFromEdit, self.rangeToEdit) and self._range is not None:
                self._set_range_edits(*self._range)
            self.canvas.graphics_widget.setFocus()
        elif self.canvas.cancel_drift():
            self._refresh_card()
        elif self._selected_region is not None:
            self._select_region(None)
        elif self._image_time_pinned or self.canvas.time_marked():
            self._unpin_image_time()
        else:
            self._choose_pan()

    def _show_plot_menu(self, at):
        """What there is to do with the spectrum, by a click with the right button."""
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.setToolTipsVisible(True)
        if self.canvas.sample_at(at) is not None:
            self._offer_sample(menu, at)
            menu.addSeparator()
        menu.addActions([self.viewBeforeAct, *([self.viewAfterAct] if self.viewAfterAct.isEnabled() else []), self.resetViewAct])
        menu.addSeparator()
        if self._selected_region is not None:
            menu.addActions([self.deleteRegionAct, *([self.extendSelectedAct] if self._active_tool == "roi" else [])])
            menu.addSeparator()
        menu.addActions([self.copyPictureAct, self.exportAct])
        view = self.canvas.graphics_widget
        menu.popup(view.viewport().mapToGlobal(view.mapFromScene(at)))

    def _offer_sample(self, menu, at):
        """In the ``menu`` of a right click what one may want with the sample there, at
        ``at`` of the scene."""
        ti, fi = self.canvas.sample_at(at)
        text = self._sample_text(ti, fi)
        menu.addAction("Copy time, frequency and value", lambda: self._copy_sample(text))
        curves = menu.addAction("Light curve and spectrum here", lambda: self._profiles_at(at))
        curves.setToolTip("The values along time and along frequency through this point, in a window")
        first, end = self._file_ranges(ti, ti, fi, fi)[2:]
        channels = frozenset(range(first, end)) - self._global_masked_freq_indices
        if channels:
            hide = menu.addAction(
                "Mask this channel" if len(channels) == 1 else f"Mask these {len(channels)} channels",
                lambda: self._hide_always(channels),
            )
            hide.setToolTip("Hide it at all times of the file. Undo brings it back")

    def _sample_text(self, ti, fi):
        """Sample (``ti``, ``fi``) of what is shown, for the clipboard: its time with the day,
        its frequency and its value, which a table takes as three cells."""
        when, frequency = self.canvas._sample_labels(ti, fi)
        if self._time_axis is not None:
            digits, unit = (6, "microseconds") if digits_apart(self._time_axis) > 3 else (3, "milliseconds")
            when = f"{utc(self._time_axis[ti], digits).isoformat(timespec=unit)} UTC"
        value = self.canvas._data[ti, fi]
        value = f"{value:.6g} {self._unit_shown()}".rstrip() if np.isfinite(value) else self._why_blank(ti, fi)
        return "\t".join((when, frequency, value))

    def _copy_sample(self, text):
        QApplication.clipboard().setText(text)
        toast(self, "Time, frequency and value copied", text.replace("\t", " · "))

    def _profiles_at(self, at):
        sample = self.canvas.sample_at(at)  # (what is shown may be another since the click)
        if sample is not None:
            self.canvas.show_profiles(*sample)

    # ----------------------------------------- what there is at a time elsewhere
    def _on_cursor_sample(self, t, f):
        """The time follows the pointer, unless a click holds one."""
        if not self._image_time_pinned:
            self._set_image_time(t, f)

    def _pin_image_time(self, t, f):
        """A click on the spectrum holds that time, marked on the plot, until the
        next click, or Esc. (Not one that measures a drift.)"""
        if self._active_tool == "drift":
            return
        self._held_before = self._image_time if self._image_time_pinned else None
        self._image_time_pinned = True
        self.canvas.mark_time(t)
        self._set_image_time(t, f)
        self.statusBar().showMessage(f"{clock(t, 0)} is held. Click elsewhere for another time, Esc lets it go", 6000)

    def _take_pin_back(self):
        """The click was the first of a double-click: what was held before it is held again."""
        if self._held_before is None:
            self._unpin_image_time()
        else:
            self._pin_image_time(*self._held_before)
        self.statusBar().clearMessage()

    def _set_image_time(self, t, f):
        self._image_time = (t, f)
        self._show_image_time()

    def _show_image_time(self):
        """The time that the links at the foot of the panel go to."""
        held = self._image_time_pinned
        when = clock(self._image_time[0], 0) if self._image_time else ""
        self.atTimeLabel.setText(f"At {when}" if when else "At this time")
        self.atTimeNote.setText("held, Esc lets it go" if held else "")
        at = f"at {when}, the time clicked" if held else "at the time under the pointer. Click the spectrum to hold a time"
        for button, what in (
            (self.imageAtTimeBtn, "SolarViewer's image"), (self.activityBtn, "Flares, radio bursts and active regions"),
            (self.helioviewerBtn, "Images of the Sun from other telescopes"),
        ):
            set_tip(button, f"{what} {at}")

    def _unpin_image_time(self):
        self._image_time_pinned = False
        self.canvas.mark_time(None)
        self._show_image_time()

    def _time_wanted(self):
        """The time held or pointed at last; None, and why, if there is none."""
        if self._image_time is None:
            self.statusBar().showMessage("Point at the spectrum first: the time under the pointer is taken", 5000)
            return None
        self.canvas.mark_time(self._image_time[0])
        return self._image_time

    def onImageAtTime(self):
        """Ask SolarViewer for its image at that time."""
        wanted = self._time_wanted()
        if wanted is not None:
            self.sendTimeToViewer(*wanted)

    def showActivityAtTime(self):
        """The day's flares, bursts and active regions, with that time marked."""
        def show(when):
            from ..noaa_events import show_noaa_events_viewer

            show_noaa_events_viewer(self, when)

        self._open_at_time("Solar activity", show)

    def showHelioviewerAtTime(self):
        """The Sun as other telescopes saw it at that time."""
        def show(when):
            from ..helioviewer_browser import open_helioviewer

            open_helioviewer(self, at=when)

        self._open_at_time("Images of the Sun", show)

    def _open_at_time(self, name, show):
        wanted = self._time_wanted()
        if wanted is None:
            return
        try:
            with busy(f"Opening {name}…", self):
                show(utc(wanted[0]).replace(tzinfo=None))
        except Exception:
            not_opened(self, name)
