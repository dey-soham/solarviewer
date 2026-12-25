"""
View > Command palette… (Ctrl+K), and what it finds in the main window.

Nothing is told to it. The commands are those of the menus at that moment, and
the switches and buttons those of the inspector: one that is added there is
found from then on. The rest is what the active pane can show (its Stokes
products, stretches, colormaps, units), its tools, the layouts, the open tabs,
the recent files, and the images of the open folder by a part of their name.
"""

import os
import re

import matplotlib
from PyQt5.QtCore import QSettings
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QAbstractButton, QCheckBox, QLabel, QPushButton

from ..ui.command_palette import CommandPalette, Entry, FolderFiles
from ..ui.errors import IMAGE_NEEDED
from ..ui.recent_files import recent_images, told_apart
from ..ui.stokes_picker import MEANINGS
from ..ui.stretch_combo import STRETCHES
from .session import SUFFIX

# The settings' name of what was used last, by the entries' keys, and how many
LAST_USED = "palette/last_used"
REMEMBERED = 30

# The units and the frames, by the words somebody may look for them with
SPELLED_OUT = {
    "Jy/beam": "Jy/beam · flux density",
    "K": "K · brightness temperature",
    "RA/Dec": "RA/Dec · equatorial",
    "Solar XY": "Solar XY · helioprojective",
}


class CommandPaletteMixin:
    """The command palette of the window.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``menuBar``, ``open_recent_image``, ``recent_menu``, ``tab_widget``
    """

    command_palette = None  # while it is open

    def show_command_palette(self):
        """View > Command palette…; the same key closes it again."""
        if self.command_palette is not None:
            self.command_palette.close()
            return
        pane = self.tab_widget.currentWidget()
        used = QSettings("SolarViewer", "SolarViewer").value(LAST_USED, [], type=list)
        files = FolderFiles(pane._file_list, os.path.basename, pane.open_listed) if pane._file_list else None
        palette = CommandPalette(self, window_entries(self), used, files)
        palette.closed.connect(lambda: setattr(self, "command_palette", None))
        palette.chosen.connect(self._run_entry)
        self.command_palette = palette
        self.activateWindow()  # (to be typed in: the tutorial opens it from a window of its own)

    @staticmethod
    def _run_entry(entry):
        """Do what was chosen in the palette, and remember it."""
        if entry.lasting:
            settings = QSettings("SolarViewer", "SolarViewer")
            before = [key for key in settings.value(LAST_USED, [], type=list) if key != entry.key]
            settings.setValue(LAST_USED, [entry.key, *before][:REMEMBERED])
        entry.run()


def window_entries(window):
    """All that the palette finds in the main ``window`` now, but for the
    images of the open folder (FolderFiles)."""
    page, pane = window.tab_widget.currentPage(), window.tab_widget.currentWidget()
    entries = []
    for action in window.menuBar().actions():
        entries += _of_menu(action.menu(), _plain(action.text()), window.recent_menu)
    entries += _of_tools(pane)
    entries += _of_header(pane)
    entries += _of_choices(pane)
    entries += _of_inspector(pane.display_page, "Display")
    entries += _of_inspector(pane.statistics_page, "Statistics")
    if page.layout_size > 1:
        entries += _of_inspector(page._compare_panel, "Compare")
    entries += [
        Entry(action.text(), "Layout", action.trigger, tip="Of this tab's images",
              why_not="" if action.isEnabled() else action.toolTip(), state="in use" if action.isChecked() else "")
        for action in page._layout_actions.values()
    ]
    entries += _of_tabs(window)
    entries += _of_recent_files(window)
    return entries + _of_colormaps(pane)


def _plain(text):
    """The text of an action without the mark of its key ("&File")."""
    return re.sub("&(.)", r"\1", text)


def _said(tip):
    """The lines of a tooltip, as words."""
    lines = tip.replace("<br>", "\n").strip().splitlines()
    return [" ".join(re.sub("<[^>]+>", "", line).split()) for line in lines]


# --------------------------------------------------------------- the menu bar
def _of_menu(menu, place, passed_over, reason=""):
    """The commands in ``menu`` and its sub-menus but ``passed_over``; none
    acts with a ``reason`` why not."""
    menu.aboutToShow.emit()  # (some are filled, or greyed, only as they open)
    entries = []
    for action in menu.actions():
        name, inner = _plain(action.text()), action.menu()
        if action.isSeparator() or not action.isVisible() or inner is passed_over:
            continue
        why_not = reason or ("" if action.isEnabled() else _why_not(action))
        if inner is not None:
            entries += _of_menu(inner, f"{place} › {name}", passed_over, why_not)
            continue
        state = ""
        if action.isCheckable():
            one_of = action.actionGroup() is not None and action.actionGroup().isExclusive()
            state = ("in use" if one_of else "on") if action.isChecked() else "" if one_of else "off"
        keys = action.shortcut().toString(QKeySequence.NativeText)
        entries.append(Entry(name, place, action.trigger, action.statusTip(), keys, why_not, state))
    return entries


def _why_not(action):
    """Why a greyed ``action`` cannot act, which its tooltip says."""
    tip = action.toolTip()  # (its text, with none of its own)
    return tip if tip != _plain(action.text()).rstrip(".") else "Not now"


# -------------------------------------------------------------- the active pane
def _of_tools(pane):
    """The tools and the buttons of the bar under the image. Their tooltips
    say it all: "Rectangle (B): drag to draw a region"."""
    entries = []
    for place, widgets in (
        ("Tools under the image", (pane.pan_action, pane.rect_action, pane.ellipse_action, pane.ruler_action,
                                   pane.profile_action, pane.annotate_action)),
        ("Zoom", tuple(pane._zoom_tips)),
        ("Files of the folder", (pane._first_file_btn, pane._prev_file_btn, pane._next_file_btn,
                                 pane._last_file_btn, pane._filter_btn, pane._playlist_btn)),
    ):
        for widget in widgets:
            lines = _said(widget.toolTip())
            name, _, tip = lines[0].partition(": ")
            named = re.fullmatch(r"(.*) \((.{1,2})\)", name.removesuffix(", once an image is open"))
            name, keys = named.groups() if named else (name.removesuffix(", once an image is open"), "")
            why_not = "" if widget.isEnabled() else IMAGE_NEEDED if pane.current_image_data is None else tip or lines[-1]
            state = "in use" if widget.isCheckable() and widget.isChecked() else ""
            run = widget.click if isinstance(widget, QAbstractButton) else widget.trigger
            entries.append(Entry(name, place, run, tip or lines[0], keys, why_not, state))
    return entries


def _of_header(pane):
    """The inspector's header: what the image is in, and the windows about
    its time."""
    entries = []
    for control, place in ((pane.tb_btn, "Unit"), (pane.hpc_btn, "Coordinates")):
        for button in control.findChildren(QPushButton):
            tip = " ".join(_said(button.toolTip()))
            entries.append(Entry(
                SPELLED_OUT.get(button.text(), button.text()), place, button.click, tip,
                why_not=_why_greyed(pane, button), state="in use" if button.isChecked() else ""))
    for button in (pane.noaa_events_btn, pane.helioviewer_btn):
        name, _, tip = button.toolTip().partition(" — ")
        entries.append(Entry(name, "About this image", button.click, tip, why_not=_why_greyed(pane, button)))
    return entries


def _why_greyed(pane, widget):
    """Why ``widget`` of the ``pane`` cannot act; "" if it can. Its tooltip
    says so in its last line."""
    if widget.isEnabledTo(pane.page):
        return ""
    return IMAGE_NEEDED if pane.current_image_data is None else _said(widget.toolTip())[-1]


def _of_choices(pane):
    """The Stokes products and the stretches."""
    entries, needed = [], IMAGE_NEEDED if pane.current_image_data is None else pane.why_no_colours()
    combo = pane.stokes_combo
    for index in range(combo.count()):
        item, name = combo.model().item(index), combo.itemText(index)
        meaning = MEANINGS.get(name, "")  # ("Stokes V: circular polarization")
        text = meaning.replace(": ", " · ", 1) if meaning.startswith("Stokes") and len(name) == 1 else (
            " · ".join(filter(None, (name, meaning.split(":")[0]))))
        entries.append(Entry(
            text, "Stokes", lambda name=name: combo.setCurrentText(name), item.toolTip(),
            why_not=needed or ("" if item.isEnabled() else item.toolTip()),
            state="in use" if name == combo.currentText() else ""))
    for key, (name, tip) in STRETCHES.items():
        entries.append(Entry(
            name, "Stretch", lambda key=key: pane.stretch_combo.setCurrentText(key), tip, why_not=needed,
            state="in use" if key == pane.stretch_combo.currentText() else ""))
    return entries


def _of_colormaps(pane):
    """Every colormap there is. (Sunpy's are there a moment after the start.)"""
    needed = IMAGE_NEEDED if pane.current_image_data is None else pane.why_no_colours()
    now = pane.cmap_combo.currentText()
    return [
        Entry(name, "Colormap", lambda name=name: pane.cmap_combo.setCurrentText(name),
              "The colours from the lowest value to the highest", why_not=needed,
              state="in use" if name == now else "", colormap=name)
        for name in sorted(list(matplotlib.colormaps), key=str.lower)
    ]


def _of_inspector(root, tab):
    """The switches and the buttons that ``root``, the inspector's ``tab``,
    shows now, under the headings of their blocks."""
    entries = []
    for widget in root.findChildren(QAbstractButton):
        switch = isinstance(widget, QCheckBox)
        if not widget.isVisibleTo(root) or not (switch or (
            isinstance(widget, QPushButton) and not widget.isCheckable() and widget.menu() is None
        )):
            continue
        lines = _said(widget.toolTip()) or [""]
        # (a settings button is a mark alone: "Grid settings: its colour and lines")
        mark = not widget.text()
        name = widget.accessibleName() or widget.text() or lines[0].partition(":")[0]
        opens = (mark or widget.text().endswith("…")) and not name.endswith("…")
        entries.append(Entry(
            name + "…" * opens, f"{tab} › {_heading(widget, root)}", widget.click, " ".join(lines),
            why_not="" if widget.isEnabledTo(root) else lines[-1],
            state=("on" if widget.isChecked() else "off") if switch else ""))
    return entries


def _heading(widget, root):
    """The heading of the block of ``root`` that ``widget`` is in."""
    block = widget.parentWidget()
    while block is not root and not block.findChild(QLabel, "Kicker"):
        block = block.parentWidget()
    heading = block.findChild(QLabel, "Kicker")
    return heading.text().capitalize() if heading is not None else ""


# --------------------------------------------------------------- tabs and files
def _of_tabs(window):
    tabs = window.tab_widget
    entries = []
    for index, page in enumerate(window.tabs):
        shown = page.active_pane
        entries.append(Entry(
            tabs.tabText(index), "Open tab", lambda page=page: tabs.setCurrentWidget(page),
            shown.source_path() if shown.imagename else "", state="shown" if page is tabs.currentPage() else "",
            lasting=False))
    return entries


def _of_recent_files(window):
    paths = recent_images()
    return [
        Entry(f"{name} — {folder}" if folder else name, "Recent session" if path.endswith(SUFFIX) else "Recent image",
              lambda path=path: window.open_recent_image(path), path, lasting=False)
        for path, (name, folder) in zip(paths, told_apart(paths))
    ]
