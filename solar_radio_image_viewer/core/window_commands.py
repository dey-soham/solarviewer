"""
View > Command palette… (Ctrl+K), and what it finds in the main window.

Nothing is told to it. The commands are those of the menus at that moment, and
the switches and buttons those of the inspector: one that is added there is
found from then on. The rest is what the active pane can show (its Stokes
products, stretches, colormaps, units), its tools, its timeline, the numbers to
type, the layouts, the open tabs, the recent files, and the images of the open
folder by a part of their name.
"""

import os
import re

import matplotlib
from PyQt5.QtCore import QSettings
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QAbstractButton, QCheckBox, QLabel, QPushButton

from ..processing.series import QUANTITIES
from ..ui.command_palette import CommandPalette, Entry, FolderFiles
from ..ui.controls import Section
from ..ui.errors import IMAGE_NEEDED
from ..ui.recent_files import recent_images, told_apart
from ..ui.searchable_combobox import ColormapSelector
from ..ui.product_names import product_name
from ..ui.stokes_picker import MEANINGS
from ..ui.stretch_combo import STRETCHES
from ..utils.saved_settings import saved
from .compare import PAGES, PANES
from .light_curve import CURVES
from .session import SUFFIX
from .timeline import SCALINGS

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
PLAY = "Play the timeline"
# What else some of them may be looked for as, by what they are called here
ALSO = {
    PLAY: "movie animate start stop pause images folder cube",
    "Create video…": "movie animation film mp4 gif",
    "Open image…": "folder",
    "Export figure…": "save print picture png pdf svg paper",
    "CASA region file…": "crtf save",
    "DS9 region file…": "reg save",
    "Import…": "regions crtf reg ds9 casa open load",
    "Export all…": "regions crtf reg ds9 casa save",
    "Edit…": "region position size angle centre center",
    "Clear all": "regions delete remove",
    "Copy picture": "clipboard image screenshot",
    "Copy as Python": "clipboard script code matplotlib",
    "Overview": "thumbnails gallery grid mosaic contact sheet all images",
    "Reopen last session": "restore crash",
    "Rename tab…": "title caption",
    "Sub-image…": "crop cut out",
    "Preferences…": "settings options",
    "Log console": "terminal messages",
    "Keyboard shortcuts": "keys",
    "What's new": "whats changes release notes news",
    "About SolarViewer": "version bug report",
    "Whole image": "zoom out fit home reset view",
    "The Sun": "zoom solar disk full disk",
    "1° × 1°": "zoom to 1 degree sky",
    "Pixels one to one": "zoom 1:1 actual size",
    "Back to the view before": "zoom undo previous",
    "Move": "pan hand drag",
    "First image": "file start",
    "Last image": "file end",
    "Next image": "file",
    "Previous image": "file back",
    "Next plane": "cube channel frequency",
    "Previous plane": "cube channel frequency back",
    "Go to plane…": "cube channel frequency",
    "Show new images as they are written": "live watch follow the folder",
    "One range": "play each image own brightness scale movie",
    "Find an image…": "file list playlist search",
    "Which files…": "file filter pattern",
    "Same range for all images": "keep lock the range for the next images brightness",
    "Read again": "refresh reload",
    "Read large images at a lower resolution": "fast load preview downsample",
    "Reset the display": "usual look range",
    "Title and labels…": "plot style font text size axis background margins ticks",
    "Solar grid": "sun heliographic stonyhurst carrington longitude latitude",
    "Image metadata…": "wcs info properties",
    "Solar phase centre shift…": "center",
    "Transform coordinates…": "convert",
    "Convert image format…": "fits casa",
    "Time series…": "light curves spectra dynamic spectrum flux plot slit velocity source position centroid",
    "Solar radio calculator…": "ephemeris",
    "Solar activity": "goes x-ray xray noaa eovsa stix flares cme events active regions sunspots catalog",
    "Solar data…": "jsoc vso fido euv",
    "Radio spectra…": "callisto learmonth rstn ovro lwa type iii bursts",
    "Create dynamic spectra…": "measurement set ms dynspec",
    "Calibration table visualizer": "caltable gaintable gain bandpass",
    "Rectangle": "box region",
    "Ellipse": "circle region",
    "Ruler": "distance length measure",
    "Profile": "slice cut",
    "Composite": "rgb combine superpose overlay blend multi frequency frequencies layers",
    "Solar disk": "limb",
    "Two images side by side": "compare split",
    "Up to four images in a grid": "compare split",
    "Up to six images in two rows of three": "compare split",
    "Switch to light mode": "dark theme",
    "Switch to dark mode": "light theme",
    "K · brightness temperature": "kelvin tb",
    "Solar XY · helioprojective": "x/y arcsec",
    "L/I · how much of the light is linearly polarized": "lfrac fraction",
    "V/I · how much of the light is circularly polarized": "vfrac fraction",
    "Angle · which way the light is polarized, in degrees": "pang polarization angle",
    "Measure": "statistics numbers",
    "Min": "minimum lowest",
    "Max": "maximum highest",
}
# In the timeline's menu, but the menus of the window have them by other names
ELSEWHERE = ("Hide timeline",)
# On the pages of the inspector, and found by other names too
REPEATED = ("Search all colormaps", "All header entries…", "Solar activity…", "Images of the Sun…", "Save video…")
# Where what is done leaves a movie alone, or sees to it itself. Elsewhere it is
# done to the image one sees, as with the mouse (core/playback.py)
WHILE_IT_PLAYS = ("Timeline", "Zoom", "Files of the folder", "Open tab", "Inspector", "View")


class CommandPaletteMixin:
    """The command palette of the window.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_commands``, ``menuBar``, ``open_recent_image``, ``recent_menu``,
    ``_session_tips``, ``settle_player``, ``tab_widget``, ``tabs``
    """

    command_palette = None  # while it is open

    def show_command_palette(self):
        """View > Command palette…; the same key closes it again."""
        if self.command_palette is not None:
            self.command_palette.close()
            return
        pane = self.tab_widget.currentWidget()
        used = saved(LAST_USED, [])
        files = FolderFiles(pane._file_list, os.path.basename, pane.open_listed) if pane._file_list else None
        palette = CommandPalette(self, window_entries(self), self._run_entry, used, files)
        palette.closed.connect(lambda: setattr(self, "command_palette", None))
        self.command_palette = palette
        self.activateWindow()  # (to be typed in: the tutorial opens it from a window of its own)

    def _run_entry(self, entry):
        """Do what was chosen in the palette, and remember it."""
        if entry.place.split(" › ")[0] not in WHILE_IT_PLAYS:
            self.settle_player(ends=False)
        if entry.lasting:
            before = [key for key in saved(LAST_USED, []) if key != entry.key]
            QSettings("SolarViewer", "SolarViewer").setValue(LAST_USED, [entry.key, *before][:REMEMBERED])
        entry.run()


def window_entries(window):
    """All that the palette finds in the main ``window`` now, but for the
    images of the open folder (FolderFiles)."""
    page, pane = window.tab_widget.currentPage(), window.tab_widget.currentWidget()
    # (a greyed command's status tip says what it lacks)
    does = {action: tip for action, (_needs, tip) in window._commands.items()} | window._session_tips
    entries = []
    for action in window.menuBar().actions():
        entries += _of_menu(action.menu(), _plain(action.text()), does, passed_over=window.recent_menu)
    entries += _of_timeline(page, pane, {entry.text for entry in entries})
    entries += _of_tools(pane)
    entries += _of_header(pane)
    entries += _of_choices(pane)
    entries += _of_fields(page, pane)
    entries += _of_inspector_tabs(page)
    for index, (name, attribute) in enumerate(PAGES):
        if page.inspector_tabs.isTabVisible(index):
            entries += _of_inspector(getattr(pane, attribute), name)
    if page.layout_size > 1:
        entries += _of_inspector(page._compare_panel, PANES)
        entries += _of_synced(page)
    entries += [
        Entry(action.text(), "Layout", action.trigger, tip="Of this tab's images",
              why_not="" if action.isEnabled() else action.toolTip(), state="in use" if action.isChecked() else "")
        for action in page._layout_actions.values()
    ]
    entries += _of_tabs(window)
    entries += _of_recent_files(window)
    for entry in entries:
        entry.also = entry.also or ALSO.get(entry.text, "")
        if entry.text == PLAY:  # (its key is the image's, not the menu's)
            entry.keys, entry.state = "Space", "playing" if page.player.playing else ""
    return entries + _of_colormaps(pane)


def _plain(text):
    """The text of an action without the mark of its key ("&File")."""
    return re.sub("&(.)", r"\1", text)


def _said(tip):
    """The lines of a tooltip, as words."""
    lines = tip.replace("<br>", "\n").strip().splitlines()
    return [" ".join(re.sub("<[^>]+>", "", line).split()) for line in lines]


# --------------------------------------------------------------- the menu bar
def _of_menu(menu, place, does=None, passed_over=None, reason=""):
    """The commands in ``menu`` and its sub-menus but ``passed_over``, with
    what each ``does`` where its own tip may not say so; none acts with a
    ``reason`` why not."""
    menu.aboutToShow.emit()  # (some are filled, or greyed, only as they open)
    entries = []
    for action in menu.actions():
        name, inner = _plain(action.text()), action.menu()
        if action.isSeparator() or not action.isVisible() or (inner is not None and inner is passed_over):
            continue
        why_not = reason or ("" if action.isEnabled() else _why_not(action))
        if inner is not None:
            entries += _of_menu(inner, f"{place} › {name}", does, passed_over, why_not)
            continue
        state = ""
        if action.isCheckable():
            one_of = action.actionGroup() is not None and action.actionGroup().isExclusive()
            state = ("in use" if one_of else "on") if action.isChecked() else "" if one_of else "off"
        keys = action.shortcut().toString(QKeySequence.NativeText)
        tip = (does or {}).get(action) or action.statusTip() or _own_tip(action)
        entries.append(Entry(name, place, action.trigger, tip, keys, why_not, state))
    return entries


def _own_tip(action):
    """The tooltip of ``action``, "" if it has none of its own (Qt gives its
    text then)."""
    tip = action.toolTip()
    return tip if tip != _plain(action.text()).rstrip(".") else ""


def _why_not(action):
    """Why a greyed ``action`` cannot act, which its tooltip says."""
    return _own_tip(action) or "Not now"


# -------------------------------------------------------------- the active pane
def _of_timeline(page, pane, in_menus):
    """What the timeline under the image has to choose, but for the commands
    the menus of the window have too (their names, ``in_menus``)."""
    strip = pane.timeline.strip
    if not strip.isVisibleTo(page):
        return []
    entries = _of_menu(strip.speed_menu, "Timeline › Speed")
    for entry in entries:
        entry.also = "faster slower"
    if strip.frequency_button.isVisibleTo(strip):
        entries += _of_menu(strip.frequency_menu, "Timeline › Frequency")
    # ("Mean" alone does not say of what)
    curves = {QUANTITIES[name].label for name in CURVES} | {"Of the whole image", "Of the selected region"}
    scales = {text for _name, text, _tip in SCALINGS}
    for entry in _of_menu(strip.more_button.menu(), "Timeline"):
        if entry.text in curves:
            entry.place, entry.also = "Timeline › Curve", "light"
        elif entry.text in scales:
            entry.place = "Timeline › Scale of the curve"
        if entry.text not in ELSEWHERE and entry.text not in in_menus:
            entries.append(entry)
    return entries + [
        Entry(button.text(), "Time › At the end", button.click, button.toolTip(), state="in use" if button.isChecked() else "",
              also="play movie")
        for button in pane._goes_group.buttons()
    ]


def _of_tools(pane):
    """The tools beside the image, the ways to zoom, and the buttons of the bar
    under it. Their tooltips say it all: "Rectangle (B): drag to draw a region"."""
    entries = []
    for place, widgets in (
        ("Tools beside the image", (pane.pan_action, pane.rect_action, pane.ellipse_action, pane.ruler_action,
                                    pane.profile_action, pane.annotate_action, pane.composite_action)),
        ("Zoom", tuple(pane._zoom_tips)),
        ("Files of the folder", (pane._first_file_btn, pane._prev_file_btn, pane._next_file_btn,
                                 pane._last_file_btn, pane._filter_btn, pane._playlist_btn)),
    ):
        for widget in widgets:
            lines = _said(widget.toolTip())
            name, _, tip = lines[0].partition(": ")
            named = re.fullmatch(r"(.*) \((.{1,2}|Ctrl\+.)\)", name.removesuffix(", once an image is open"))
            name, keys = named.groups() if named else (name.removesuffix(", once an image is open"), "")
            button = isinstance(widget, QAbstractButton)
            if button and name != widget.accessibleName():  # (it says only that its server is not connected)
                name, tip = widget.accessibleName(), ""
            why_not = "" if widget.isEnabled() else IMAGE_NEEDED if pane.current_image_data is None else (
                lines[-1] if len(lines) > 1 else tip or lines[0])
            state = "in use" if widget.isCheckable() and widget.isChecked() else ""
            run = widget.click if button else widget.trigger
            entries.append(Entry(name, place, run, tip or lines[0], keys, why_not, state))
    return entries


def _of_header(pane):
    """What the image is in, which the header has, and the windows about its
    time, which are on the page Info."""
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


def _why_greyed(pane, widget, line=-1):
    """Why ``widget`` of the ``pane`` cannot act; "" if it can. Its tooltip
    says so in this ``line``, the last or the first."""
    if widget.isEnabledTo(pane.page):
        return ""
    return IMAGE_NEEDED if pane.current_image_data is None else _said(widget.toolTip())[line]


def _of_choices(pane):
    """The Stokes products and the stretches."""
    entries, needed = [], IMAGE_NEEDED if pane.current_image_data is None else pane.why_no_colours()
    combo = pane.stokes_combo
    for index in range(combo.count()):
        item, name = combo.model().item(index), combo.itemText(index)
        meaning = MEANINGS.get(name, "")  # ("Stokes V: circular polarization")
        if meaning.startswith("Stokes") and len(name) == 1:
            text = meaning.replace(": ", " · ", 1)
        else:  # ("V/I · how much of the light is circularly polarized", "Q/I · Stokes Q as a part of I")
            what = meaning.split(":")[0]
            what = what if what.startswith("Stokes") else what[:1].lower() + what[1:]
            text = " · ".join(filter(None, (product_name(name), what)))
        entries.append(Entry(
            text, "Stokes", lambda name=name: combo.setCurrentText(name), item.toolTip(),
            why_not=needed or ("" if item.isEnabled() else item.toolTip()),
            state="in use" if name == combo.currentText() else ""))
    for key, (name, tip) in STRETCHES.items():
        entries.append(Entry(
            name, "Stretch", lambda key=key: pane.choose_stretch(key), tip, why_not=needed,
            state="in use" if key == pane.stretch_combo.currentText() else ""))
    return entries


def _of_fields(page, pane):
    """The numbers to type: the keyboard goes to the field, its number
    selected."""

    def type_in(field):
        page.show_page("Display")
        field.setFocus()
        field.selectAll()

    polarization, levels = "Display › Polarization", "Display › Range"
    return [
        # (a composite has its own ranges: those of the image are not even shown then)
        Entry(name, place, lambda field=field: type_in(field), " ".join(_said(field.toolTip())),
              why_not=_why_greyed(pane, field, 0) or pane.why_no_colours(), state=f"{field.text()}{unit}")
        for name, place, field, unit in (
            ("Threshold", polarization, pane.threshold_entry, " σ"),
            ("Within", polarization, pane.sun_limit_entry, "′"),
            ("Min", levels, pane.vmin_entry, ""), ("Max", levels, pane.vmax_entry, ""),
            ("Gamma", "Display › Colours", pane.gamma_entry, ""),
        )
    ]


def _of_inspector_tabs(page):
    """The tabs of the inspector."""
    tabs = page.inspector_tabs
    return [
        Entry(tabs.tabText(index), "Inspector", lambda index=index: tabs.setCurrentIndex(index),
              f"The {tabs.tabText(index)} tab of the inspector", state="shown" if index == tabs.currentIndex() else "")
        for index in range(tabs.count()) if tabs.isTabVisible(index)
    ]


def _of_synced(page):
    """What the panes of the page follow each other on."""
    popover = page.sync_popover
    popover.refresh()
    return [
        Entry(_plain(switch.text()), "Panes follow each other on", switch.click,
              "The panes of this tab do it together", state="on" if switch.isChecked() else "off", also="sync link")
        for switch in popover.switches.values()
    ]


def _of_colormaps(pane):
    """Every colormap there is, the usual ones first. (Sunpy's are there a
    moment after the start.)"""
    needed = IMAGE_NEEDED if pane.current_image_data is None else pane.why_no_colours()
    now, usual = pane.cmap_combo.currentText(), pane.cmap_combo.preferred_items
    return [
        Entry(name, "Colormap", lambda name=name: pane.cmap_combo.setCurrentText(name),
              "The colours from the lowest value to the highest", why_not=needed,
              state="in use" if name == now else "", colormap=name, also="reversed" if name.endswith("_r") else "")
        for name in dict.fromkeys([*usual, *sorted(matplotlib.colormaps, key=str.lower)])
    ]


def _of_inspector(root, tab):
    """The switches and the buttons that ``root``, the inspector's ``tab``,
    shows now, under the headings of their blocks."""
    entries = []
    for widget in root.findChildren(QAbstractButton):
        switch = isinstance(widget, QCheckBox)
        if not _is_there(widget, root) or not (switch or (
            isinstance(widget, QPushButton) and not widget.isCheckable() and widget.menu() is None
        )) or isinstance(widget.parentWidget(), ColormapSelector):  # (every colormap is an entry of its own)
            continue
        lines = _said(widget.toolTip()) or [""]
        # (a settings button is a mark alone: "Grid settings: its colour and lines")
        mark = not widget.text()
        name = widget.accessibleName() or widget.text() or lines[0].partition(":")[0]
        if name in REPEATED:
            continue
        opens = (mark or widget.text().endswith("…")) and not name.endswith("…")
        entries.append(Entry(
            name + "…" * opens, f"{tab} › {_heading(widget, root)}", widget.click, " ".join(lines),
            why_not="" if widget.isEnabledTo(root) else lines[-1],
            state=("on" if widget.isChecked() else "off") if switch else ""))
    return entries


def _is_there(widget, root):
    """Whether ``root`` shows the ``widget``, or would with its section open."""
    while widget is not root:
        parent = widget.parentWidget()
        if widget.isHidden() and not (isinstance(parent, Section) and widget is parent.content):
            return False
        widget = parent
    return True


def _heading(widget, root):
    """The heading of the block of ``root`` that ``widget`` is in."""
    block = widget.parentWidget()
    while block is not root and not isinstance(block, Section) and not block.findChild(QLabel, "Heading"):
        block = block.parentWidget()
    if isinstance(block, Section):
        return block.heading.text()
    heading = block.findChild(QLabel, "Heading")
    return heading.text() if heading is not None else ""


# --------------------------------------------------------------- tabs and files
def _of_tabs(window):
    tabs = window.tab_widget
    entries = []
    for index, page in enumerate(window.tabs):
        path = page.active_pane.source_path() if page.active_pane.imagename else ""
        entries.append(Entry(
            tabs.tabText(index), "Open tab", lambda page=page: tabs.setCurrentWidget(page), path,
            state="shown" if page is tabs.currentPage() else "", path=path, lasting=False))
    # (what a right-click on the current one offers)
    bar = tabs.tabBar()
    return entries + [
        Entry("Rename tab…", "Tabs", lambda: bar.ask_name(bar.currentIndex()), "Give this tab a name of your own"),
        Entry("Close the other tabs", "Tabs", lambda: bar.close_others(bar.currentIndex()),
              "Close all tabs but this one", why_not="" if len(window.tabs) > 1 else "No other tab is open"),
    ]


def _of_recent_files(window):
    paths = recent_images()
    return [
        Entry(f"{name} — {folder}" if folder else name, "Recent session" if path.endswith(SUFFIX) else "Recent image",
              lambda path=path: window.open_recent_image(path), path, also="open", path=path, lasting=False)
        for path, (name, folder) in zip(paths, told_apart(paths))
    ]
