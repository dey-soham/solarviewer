"""
Help > Find a command… (Ctrl+K), and what it finds in the main window.

The commands are those of the menus (core/menus.py), whether or not they can act
now: one that cannot says why. Each is found by its name, by the name and the
place it had in 1.4 (core/moved.py), and by the everyday words that
core/places.py has beside it. The switches and buttons are those of the
inspector: one that is added there is found from then on. The rest is what the
active pane can show (its Stokes products, stretches, colormaps, the looks of
instruments), the numbers to type, the open tabs, the recent files, and the
images of the open folder by their time, their number or a part of their name.
"""

import os
import re
from dataclasses import replace
from functools import partial

import matplotlib
from PyQt5.QtCore import QSettings
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QAbstractButton, QCheckBox, QLabel, QLineEdit, QPushButton, QWidget

from ..processing.combine_choices import BESIDE, COMPOSITE, SIDE_BY_SIDE
from ..processing.composite_choices import TITLES
from ..processing.series import QUANTITIES
from ..ui.command_palette import CommandPalette, Entry, FindField, FolderFiles
from ..ui.controls import Section
from ..ui.errors import IMAGE_NEEDED, ITSELF_NEEDED
from ..ui.recent_files import recent_images, told_apart
from ..ui.searchable_combobox import ColormapSelector
from ..ui.product_names import product_name
from ..ui.stokes_picker import MEANINGS
from ..ui.stretch_combo import STRETCHES, ZSCALE
from ..utils.saved_settings import saved
from .compare import IMAGES, PAGES
from .composite_controls import NOT_OF_THIS, needs_of
from .light_curve import CURVES
from .menus import shown_key
from .moved import ALL_OF_CONTOURS, BEAM, BEFORE, CONTOURS, DISK, DRAWN, GRID, IN_PICTURE, KNOWN_BY, ON_EVERY, PREFERENCES, REGION, Now
from .moved import TITLES as TITLES_AND_LABELS
from .places import BETWEEN, CHOICES, COMMANDS, CONVERSIONS, menu_path
from .pointing import bring_up
from .presets import INSTRUMENTS
from .session import SUFFIX
from .timeline import SCALINGS

# The settings' name of what was used last, by the entries' keys, and how many
LAST_USED = "palette/last_used"
REMEMBERED = 30

# What else what is in no menu may be looked for as, by what it is called here:
# the sections of the pages, their numbers, the tabs and the products
ALSO = {
    "Mean": "average",
    "Rename tab…": "title caption",
    "Display": "colours brightness histogram contrast range overlays",
    "Measure": "statistics numbers values mean average rms sum std minimum maximum peak position brightest pixel",
    "Info": "header metadata file path observation date time telescope beam",
    "Image": "telescope time exposure frequency bandwidth wavelength unit pixels field pixel size beam",
    "The Sun at this time": "position centre distance radius size north pole angle p b0 l0 carrington longitude latitude",
    "Range": "brightness scale histogram contrast levels limits intensity vmin vmax min max gamma brighter darker "
             "too bright dark",
    "Colours": "colormap stretch palette contrast brightness",
    "On the picture": "overlays beam grid disk contours scale bar",
    "Resolution": "fast load large pixels lower reduced",
    "Whole image": "statistics numbers values mean average rms sum std minimum maximum peak position where brightest pixel "
                   "dynamic range signal to noise snr sun",
    "Flux density": "integrated total sfu jy",
    "Follow each other on the place": "sync link zoom pan view",
    "Follow each other on the pointer": "sync link cursor crosshair",
    "Follow each other on the time": "sync link frames steps",
    "Follow each other on the range": "sync link intensity brightness scale",
    "What is this?": "what do the words mean explain peak rms noise dynamic range flux density",
    "Lowest value": "min minimum vmin range level limit colour",
    "Highest value": "max maximum vmax range level limit colour",
    "Gamma": "contrast faint brightness power brighter darker too bright dark",
    "L/I · how much of the light is linearly polarized": "lfrac fraction",
    "V/I · how much of the light is circularly polarized": "vfrac fraction",
    "Angle · which way the light is polarized, in degrees": "pang polarization angle",
}
# ... and what is in another window
ALSO_THERE = {
    "Drift": "rate speed velocity of a burst type ii iii", "Speed (F)": "drift rate velocity of a burst", "By antenna": "bad flagged",
}
# What stands before the names in these places (or one of them), that do not say themselves what they are of
OF = {
    f"{ALL_OF_CONTOURS} > Key": "Key of the contours", CONTOURS: "Contours", DISK: "Solar disk", BEAM: "Beam", GRID: "Coordinate grid",
    f"{REGION} > Fitted source > Background": "Background of the fit", IN_PICTURE: "Composite", DRAWN: "Composite",
    ON_EVERY: "On every picture", f"{TITLES_AND_LABELS} > Each text by itself > Its numbers": "Colorbar",
}
# What the stretches were called, in 1.3, in 1.4 and elsewhere: the words of the terminal
STRETCH_ALSO = {"histeq": "histogram eq. equalize equalise equalization equalisation", "arcsinh": "asinh sinh"}
# The rows of the card "Combine" that are found by themselves, by their kind, and what else they may be looked for as
IN_ONE = {
    "frequencies": "multi frequency spectrum rgb colours", "euv": "aia radio overlay superimpose under sdo suvi",
    "corona": "lasco soho cor radio aia coronagraph cme", "radio": "overlay superimpose contours", "channels": "aia rgb colours",
    "contours": "overlay levels", "times": "three rgb colours motion", "stokes": "circular polarization",
    "page": "side by side panes into one overlay",
}
IN_FULL = {"radio": "Radio images over this one"}  # what the card has as "Radio over it", under the image that is meant
BESIDE_IT = {
    "spectrum": "multi frequency four six panels", "three": "panels series evolution", "peak": "burst evolution panels",
    "next": "compare two panes",
}
# What new files can be made of files for: what else that may be looked for as, and
# the words that mean nothing else
CONVERT = {
    "unit": ("units jy/beam k kelvin brightness temperature flux density", ("jy/beam to k", "k to jy/beam", "jy to k", "k to jy")),
    "frame": ("transform ra/dec solar xy helioprojective hpc",
              ("ra/dec to solar xy", "solar xy to ra/dec", "radec to hpc", "hpc to radec")),
    "format": ("image fits casa importfits exportfits", ("fits to casa", "casa to fits")),
}
# What is done most: this the finder has before anything is typed, after what was used lately
OFTEN = frozenset((
    "open", "download images", "connect", "save figure", "save video", "copy picture", "the sun", "all images", "range 1-99",
    "same range", "region", "fit a source", "find an image", "light curves", "composite", "two images", "running difference",
    "spectrum viewer", "first steps", "example", "keyboard shortcuts", "where is it now",
))
# and what one begins with, while there is no image
AT_START = frozenset((
    "open", "reopen session", "connect", "download images", "download spectra", "solar activity", "helioviewer",
    "spectrum viewer", "first steps", "example", "keyboard shortcuts", "where is it now",
))
# What a word means before anything else, though something else is called so: 1.4
# had a tab Statistics, the strip's curve can be the mean, a stretch is Histogram
FIRST = {
    "Measure": ("statistics", "stats", "numbers", "max value", "min value", "maximum value", "minimum value"),
    "Lowest value": ("min", "vmin"),
    "Highest value": ("max", "vmax"),
    "Whole image": ("mean", "average", "rms", "sum", "std", "standard deviation", "peak"),
    "The histogram of the values": ("histogram",),
    "Range": ("min max", "vmin vmax", "minimum maximum"),
    "Flux density and the other numbers of the region": ("flux", "flux density", "integrated flux", "total flux"),
    "Recent image": ("recent", "recent images", "recent files", "open recent"),  # (by their place)
}
# Menus of which every entry is listed otherwise: as a choice, or a recent file
OTHERWISE = ("stokes", "stretch", "colormap", "recent files")
# In the strip's menu or on a page, but the menus of the window have them by other names
ELSEWHERE = ("Copy", "Hide the strip", "All header entries…", "Download images of this time…", "Light curve", "Delete all",
             "Save regions…", "Move the box…")
PANEL = COMMANDS["inspector"].name  # where the pages are
# Where what is done leaves a movie alone, or sees to it itself. Elsewhere it is
# done to the image one sees, as with the mouse (core/playback.py). (The commands
# of the menus see to it themselves.)
PAGE_TIME, STRIP = "Page Time", "The strip under the picture"
WHILE_IT_PLAYS = (STRIP, PAGE_TIME, "Open tab", PANEL, *(menu_path(name).split(BETWEEN)[0] for name in ("open", "undo", "timeline",
                  "stokes", "move", "play", "composite", "calculator", "about")))


def _as_typed(names):
    """``names`` as the finder compares them."""
    return tuple(name.lower().rstrip("…").replace("–", "-") for name in names)


def _once(one, names=()):
    """What ``one`` was called, of its ``names`` or of these. What was one of several things in another
    window ("Remove") and is in this one now is known by that word, among others, and was not called so."""
    return _as_typed((names or one.names)[:None if one.key or one.window else 1])


def _as_they_were():
    """What 1.4 and 1.3 called what this window has, where they had it, and what else that was known by:
    {the name of a command, or what is called so now: (the names, the places, the words)},
    each as a tuple."""
    said = {}
    for one in BEFORE:
        if one.window:
            continue
        names, places, words = said.setdefault(one.now.name if isinstance(one.now, Now) else one.now, ([], [], []))
        names += _once(one)
        places.append(one.place.lower())
        words += (*_as_typed(one.names), KNOWN_BY.get(one.key, "").lower())
    return {now: tuple(map(tuple, of_it)) for now, of_it in said.items()}


_BEFORE = _as_they_were()


class CommandPaletteMixin:
    """The finder of the window.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``commands``, ``_commands``, ``look_up_commands``, ``open_recent_image``,
    ``remote_connection``, ``settle_player``, ``show_keyboard_shortcuts``,
    ``show_where_is_it``, ``tab_widget``, ``tabs``
    """

    command_palette = None  # while it is open

    def make_find_field(self):
        """The field at the end of the menu bar that opens it."""
        self.find_field = FindField(COMMANDS["find a command"].name.rstrip("…"), shown_key("find a command"))
        self.find_field.clicked.connect(self.show_command_palette)
        return self.find_field

    def show_command_palette(self):
        """Help > Find a command…; the same key closes it again."""
        if self.command_palette is not None:
            self.command_palette.close()
            return
        used = saved(LAST_USED, [])
        palette = CommandPalette(self, window_entries(self), self._run_entry, used, folder_files(self), links=(
            (COMMANDS["where is it now"].name, self.show_where_is_it),
            (COMMANDS["keyboard shortcuts"].name, self.show_keyboard_shortcuts),
        ))
        palette.closed.connect(self._palette_closed)
        self.command_palette = palette
        self.activateWindow()  # (to be typed in: the tutorial opens it from a window of its own)

    def find_command(self, words):
        """The finder with ``words`` in it, from a window that has nothing for them."""
        if self.command_palette is None:
            self.show_command_palette()
        self.command_palette.field.setText(words)

    def _palette_closed(self):
        self.command_palette = None
        self.refresh_commands()  # (what was greyed for it: its key says so itself)

    def _run_entry(self, entry):
        """Do what was chosen in the finder, and remember it."""
        if entry.place.split(BETWEEN)[0] not in WHILE_IT_PLAYS:
            self.settle_player(ends=False)
        if entry.lasting:
            before = [key for key in saved(LAST_USED, []) if key != entry.key]
            QSettings("SolarViewer", "SolarViewer").setValue(LAST_USED, [entry.key, *before][:REMEMBERED])
        entry.run()


def folder_files(window):
    """The images of the open folder, for the finder; None if there are none. Their
    numbers and times are those along the strip, as the header has them: of the images
    at one frequency, in the order they were taken. (That is not always the one of
    their names, which the list has.)"""
    pane = window.tab_widget.currentWidget()
    if not pane._file_list:
        return None
    along, line = {}, pane.timeline
    if line.wanted and not line.along_planes:
        along = {"steps": line.steps, "times": [line.time_of(step, own=True) for step in line.steps]}
    return FolderFiles(pane._file_list, os.path.basename, pane.open_listed, **along)


def window_entries(window):
    """All that the finder finds in the main ``window`` now, but for the
    images of the open folder (FolderFiles)."""
    page, pane = window.tab_widget.currentPage(), window.tab_widget.currentWidget()
    window.look_up_commands()
    commands = _of_commands(window)
    named = {text for entry in commands for text in (entry.text, entry.name)}
    entries = _of_timeline(page, pane, named)
    entries += _of_choices(pane)
    entries += _of_looks(pane)
    entries += _of_combinations(pane)
    entries += _of_conversions(window)
    entries += _of_light_curves(window, pane)
    entries += _of_fields(page, pane)
    entries += _of_inspector_tabs(page)
    entries += _of_sections(page, pane)
    of_pages = []
    for index, (name, attribute) in enumerate(PAGES):
        if page.inspector_tabs.isTabVisible(index):
            of_pages += _of_inspector(getattr(pane, attribute), f"Page {name}")
    if page.layout_size > 1:
        of_pages += _of_inspector(page._compare_panel, f"Page {IMAGES}")
    entries += [entry for entry in of_pages if entry.text not in named and entry.text not in ELSEWHERE]  # (a command has them)
    entries += _of_preferences(window)
    entries += _of_tabs(window)
    for entry in entries:
        _give_words(entry, entry.name or entry.text, ALSO.get(entry.text, ""))
    entries = commands + entries
    return entries + _of_what_is_shown(window, entries) + _of_recent_files(window) + _of_colormaps(pane)


def _give_words(entry, now, also=""):
    """``entry`` is found by what was called otherwise before and is ``now``, and by where it was."""
    names, places, words = _BEFORE.get(now, ((), (), ()))
    entry.once += names
    entry.also = " ".join(filter(None, (entry.also, also, *names, *words)))
    entry.was = " ".join(filter(None, (entry.was, *places)))


def _plain(text):
    """The text of an action without the mark of its key ("&File"), and what
    stands after it."""
    return re.sub("&(.)", r"\1", text.partition("\t")[0])


def _said(tip):
    """The lines of a tooltip, as words."""
    lines = tip.replace("<br>", "\n").strip().splitlines()
    return [" ".join(re.sub("<[^>]+>", "", line).split()) for line in lines]


# --------------------------------------------------------------- the commands
def _of_commands(window):
    """The commands of the menus, in their order, those that a menu does not
    show now too."""
    entries = []
    often = AT_START if window.tab_widget.currentWidget().current_image_data is None else OFTEN
    for name, action in window.commands.items():
        command = COMMANDS[name]
        if action.menu() is not None:
            if name not in OTHERWISE:  # (what it has that is no command: the ways to even out)
                for entry in _of_menu(action.menu(), command.place, but=window.commands.values()):
                    entry.also = command.also
                    _give_words(entry, name)
                    entries.append(entry)
            continue
        needs, tip = window._commands.get(action, ((), action.statusTip()))
        state = ""
        if action.isCheckable():  # (a way to look at the images is no switch either: it is on, or it is not)
            chosen = "in use" if name in CHOICES else "on"
            state = chosen if action.isChecked() else "" if name in CHOICES or name in ("all images", "full screen") else "off"
        keys = shown_key(name) if command.keys else ""
        text, first = _plain(action.text()), command.first
        if command.full and text == command.name:
            text, first = command.full, (*first, command.name.lower().rstrip("…"))
        entry = Entry(
            text, command.place.rpartition(BETWEEN)[0], action.trigger, tip, keys, window.why_not(name), state,
            also=command.also, first=first, name=command.name, often=name in often)
        _give_words(entry, name)
        entries.append(entry)
    return entries


def _of_what_is_shown(window, entries):
    """What there was before that is none of the ``entries``: gestures, what a right
    click offers, what is about several images, what other windows have. These show
    where they are now: one for each, though "Where is it now?" has several in some rows."""
    there = {}  # what has it: by its name, and by that and its place
    for entry in entries:
        for text in {entry.text.rstrip("…"), entry.name.rstrip("…")}:
            there.setdefault((text, entry.place), []).append(entry)
            if entry.place != "Stretch":  # (the stretch Histogram is not that of a region)
                there.setdefault(text, []).append(entry)
    rows = {}  # by what it is called and where it is now: [(it, the names it had, those of them that are its own), ...]
    for row in BEFORE:
        things = row.one_by_one if isinstance(row.now, Now) else ()
        for one, names in things:
            # (one of several is still that of its place: the disk on every picture is not that on this one)
            name = one.new_name if len(things) == 1 else _with_what_it_is_of(one)
            own = names[1:] or names if len(things) > 1 else names  # (the first is that of its whole row)
            have_it = there.get(name.rstrip("…")) or there.get((one.new_name.rstrip("…"), one.new_place))
            if one.window or not have_it:
                rows.setdefault((one.new_name, one.new_place.removesuffix(": …")), []).append((one, names, own))  # (in a card's menu or on it)
            elif len(things) > 1:  # (what was alone in its row they know: _give_words)
                for entry in have_it:
                    entry.once += _once(one, names)
                    entry.also = " ".join((entry.also, *_as_typed(own)))
    return [
        Entry(_with_what_it_is_of(one), one.new_place, lambda one=one: window.say_place(one), "Shows where it is",
              also=" ".join((*(name for _one, _names, own in of_it for name in _as_typed(own)), KNOWN_BY.get(one.key, "").lower(),
                             ALSO_THERE.get(one.new_name, "") if one.window else "")),
              first=FIRST.get(one.new_name, ()), once=tuple(name for then, names, _own in of_it for name in _once(then, names)),
              was=one.place.lower(), name=one.new_name if _with_what_it_is_of(one) != one.new_name else "", shows=True,
              elsewhere=bool(one.window))
        for of_it in rows.values() for one in (of_it[0][0],)
    ]


def _with_what_it_is_of(one):
    """What the finder calls ``one``: "Contours: the same below zero", of "The same below zero"."""
    name = one.new_name
    of = next((of for place, of in OF.items() if f"{one.new_place}{BETWEEN}{name}".startswith(place)), "")
    if not of or of.lower().rstrip("s") in name.lower():
        return name
    return f"{of}: {name[0].lower() if name[1:2].islower() else name[0]}{name[1:]}"


# ------------------------------------------------------- a menu that is a choice
def _of_menu(menu, place, reason="", but=()):
    """The entries of ``menu`` and its sub-menus, ``but`` for those actions; none
    acts with a ``reason`` why not."""
    menu.aboutToShow.emit()  # (some are filled, or greyed, only as they open)
    entries, but = [], list(but)
    for action in menu.actions():
        name, inner = _plain(action.text()), action.menu()
        if action.isSeparator() or not action.isVisible() or action in but:
            continue
        why_not = reason or ("" if action.isEnabled() else _own_tip(action) or "Not now")
        if inner is not None:
            entries += _of_menu(inner, f"{place}{BETWEEN}{name}", why_not)
            continue
        state = ""
        if action.isCheckable():
            one_of = action.actionGroup() is not None and action.actionGroup().isExclusive()
            state = ("in use" if one_of else "on") if action.isChecked() else "" if one_of else "off"
        keys = action.shortcut().toString(QKeySequence.NativeText)
        entries.append(Entry(name, place, action.trigger, action.statusTip() or _own_tip(action), keys, why_not, state))
    return entries


def _own_tip(action):
    """The tooltip of ``action``, "" if it has none of its own (Qt gives its
    text then)."""
    tip = action.toolTip()
    return tip if tip != _plain(action.text()).rstrip(".") else ""


# -------------------------------------------------------------- the active pane
def _of_timeline(page, pane, named):
    """What the strip under the picture and the page Time have to choose, but for
    what the menus of the window have too (``named``)."""
    strip, spectrum = pane.timeline.strip, pane.frequencies
    if not strip.isVisibleTo(page):
        return []
    entries = _of_menu(strip.speed_menu, f"{PAGE_TIME}{BETWEEN}Play")
    for entry in entries:
        entry.also, entry.first = "faster slower fps", ("speed", "fps", "faster", "slower")
    entries += [
        Entry(name, f"{PAGE_TIME}{BETWEEN}{spectrum.kind}", partial(spectrum.go_to, which),
              "The image of the same time there", state="in use" if which == spectrum.current() else "")
        for which, name in enumerate(spectrum.names()) if len(spectrum.names()) > 1
    ]
    # ("Mean" alone does not say of what)
    curves = {QUANTITIES[name].label for name in CURVES} | {"Of the whole image", "Of the selected region"}
    scales = {text for _name, text, _tip in SCALINGS}
    for entry in _of_menu(strip.more_button.menu(), STRIP):
        if entry.text in curves:
            entry.place, entry.also = f"{PAGE_TIME}{BETWEEN}Curve in the strip", "light"
        elif entry.text in scales:  # ("Linear" is the stretch of the image before anything else)
            entry = replace(entry, text=f"{entry.text} scale", place=f"{PAGE_TIME}{BETWEEN}Curve in the strip")
        if entry.text not in ELSEWHERE and entry.text not in named:
            entries.append(entry)
    return entries + [
        Entry(button.text(), f"{PAGE_TIME}{BETWEEN}Play", button.click, button.toolTip(),
              state="in use" if button.isChecked() else "", also="play movie")
        for button in pane._goes_group.buttons()
    ]


def _why_greyed(pane, widget, line=-1):
    """Why ``widget`` of the ``pane`` cannot act; "" if it can. Its tooltip
    says so in this ``line``, the last or the first."""
    if widget.isEnabledTo(pane.page):
        return ""
    return IMAGE_NEEDED if pane.current_image_data is None else _said(widget.toolTip())[line]


def _of_preferences(window):
    """The settings in the preferences, and the switches that are nowhere else."""
    from ..dialogs.preferences import PAGES  # (which imports this folder)

    return [
        Entry(name, f"{PREFERENCES}{BETWEEN}{page}", partial(window._open_preferences_dialog, page, name), also=words)
        for page, settings in PAGES.items() for name, words in settings.items()
    ] + [
        Entry(action.text(), f"{PREFERENCES}{BETWEEN}Images", action.trigger, action.statusTip(),
              state="on" if action.isChecked() else "off")
        for action in window.switches.values() if action not in window.commands.values()
    ]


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
        if key == ZSCALE:  # (a command, among those for the range)
            continue
        also = f"{COMMANDS['stretch'].also} {key} {STRETCH_ALSO.get(key, '')}"
        entries.append(Entry(
            name, "Stretch", lambda key=key: pane.choose_stretch(key), tip, why_not=needed,
            state="in use" if key == pane.stretch_combo.currentText() else "", also=also))
    return entries


def _of_looks(pane):
    """The usual looks of the instruments, but for the two that are commands."""
    needed = IMAGE_NEEDED if pane.current_image_data is None else pane.why_no_colours() or (
        ITSELF_NEEDED if pane.compared is not None else "")
    commands = {COMMANDS[name].name for name in ("aia look", "magnetogram look")}
    return [
        Entry(preset.label, "Looks of instruments", lambda name=name, variant=variant: pane.apply_instrument_preset(name, variant),
              "The colormap, the stretch and the range usual for such an image", why_not=needed,
              also="preset display presets euv")
        for name, instrument in INSTRUMENTS.items() if instrument.offered
        for variant, preset in instrument.presets.items() if preset.label not in commands
    ]


def _of_combinations(pane):
    """What can be made of the image and others: the card opens at that row,
    which says of which images."""
    needed = IMAGE_NEEDED if pane.current_image_data is None else ""

    def why_not(kind):
        """(From a difference the card goes back to the images themselves.)"""
        return needed or ("" if pane.compared is not None or needs_of(kind)(pane) else NOT_OF_THIS[kind])

    in_one, beside = (f"Combine{BETWEEN}{part}" for part in ("Composite", "Side by side"))  # (the parts of the card)
    return [
        Entry(IN_FULL.get(kind, TITLES[kind]), in_one, lambda kind=kind: pane.open_combine_card(COMPOSITE, kind),
              "Several images in one picture", why_not=why_not(kind), also=also, name=TITLES[kind])
        for kind, also in IN_ONE.items()
    ] + [
        Entry(SIDE_BY_SIDE[kind], beside, lambda kind=kind: pane.open_combine_card(BESIDE, kind),
              "Several images beside one another", why_not=needed, also=also)
        for kind, also in BESIDE_IT.items()
    ]


def _of_conversions(window):
    """The window Convert files, with what is to be changed chosen."""
    return [
        Entry(name, menu_path("convert files"), lambda what=what: window.show_convert_files(what),
              window.commands["convert files"].statusTip(), also=CONVERT[what][0], first=CONVERT[what][1])
        for what, name in CONVERSIONS.items()
    ]


def _of_light_curves(window, pane):
    """The dynamic spectrum that the images make: a page of Light curves and spectra, whose name does not say so."""
    return [Entry(
        "Dynamic spectrum of these images", menu_path("light curves"), partial(window.show_time_series, "Dynamic spectrum"),
        "What the whole image or a region measures, against time and frequency",
        why_not=IMAGE_NEEDED if pane.current_image_data is None else "", also="dynspec burst folders frequencies",
    )]


def _of_fields(page, pane):
    """The numbers to type: the keyboard goes to the field, its number
    selected."""

    def type_in(field):
        page.show_page("Display")
        field.setFocus()
        field.selectAll()

    weak, levels = f"Page Display{BETWEEN}Polarization", f"Page Display{BETWEEN}Range"
    return [
        # (a composite has its own ranges: those of the image are not even shown then)
        Entry(name, place, lambda field=field: type_in(field), " ".join(_said(field.toolTip())),
              why_not=_why_greyed(pane, field, 0) or pane.why_no_colours(), state=f"{field.text()}{unit}")
        for name, place, field, unit in (
            ("Blank where weaker than", weak, pane.threshold_entry, " σ"),
            ("Blank further from the Sun than", weak, pane.sun_limit_entry, "′"),
            ("Lowest value", levels, pane.vmin_entry, ""), ("Highest value", levels, pane.vmax_entry, ""),
            ("Gamma", f"Page Display{BETWEEN}Colours", pane.gamma_entry, ""),
        )
    ]


def _of_inspector_tabs(page):
    """The tabs of the inspector."""
    tabs = page.inspector_tabs
    return [
        Entry(tabs.tabText(index), PANEL, lambda index=index: _show_page(page, index),
              f"The page {tabs.tabText(index)}, at the right of the picture",
              state="shown" if index == tabs.currentIndex() else "", first=FIRST.get(tabs.tabText(index), ()))
        for index in range(tabs.count()) if tabs.isTabVisible(index)
    ]


def _show_page(page, index):
    page.unfold_inspector(True)
    page.inspector_tabs.setCurrentIndex(index)


def _of_sections(page, pane):
    """The sections of the inspector's pages, which show several things at once:
    their numbers, a histogram. The page is shown, opened and scrolled to them."""
    entries = []
    for index, (name, attribute) in enumerate(PAGES):
        root = getattr(pane, attribute)
        if not page.inspector_tabs.isTabVisible(index):
            continue
        for heading in root.findChildren(QWidget):
            if heading.objectName() in ("Heading", "FoldHeading") and heading.isVisibleTo(root) and heading.text():
                entries.append(Entry(
                    heading.text(), f"Page {name}", lambda heading=heading: _go_to(page, heading),
                    f"On the page {name}, at the right of the picture", first=FIRST.get(heading.text(), ())))
    return entries


def _go_to(page, heading):
    """Show the section under ``heading``, opened, as much of it as there is room for."""
    if isinstance(heading, QAbstractButton):  # (it folds the section away)
        heading.setChecked(True)
    bring_up(page, heading.parentWidget())
    bring_up(page, heading)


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
        name = widget.accessibleName() or widget.text()  # ("Follow each other on the place", of the switch "Place")
        if not name:  # (a link that has nothing to lead to now)
            continue
        opens = (not widget.text() or widget.text().endswith("…")) and not name.endswith("…")  # (a mark opens settings)
        tip = " ".join(lines)
        entries.append(Entry(
            name + "…" * opens, BETWEEN.join(filter(None, (tab, _heading(widget, root)))), widget.click,
            "" if tip == name else tip,  # (that of a mark is its name)
            why_not="" if widget.isEnabledTo(root) else lines[-1],
            state=("on" if widget.isChecked() else "off") if switch else "", name=_plain(widget.text())))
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
        if block.findChild(QLineEdit, "HeadingField"):  # (the name of the region, to be changed there)
            return "Region"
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
              lambda path=path: window.open_recent_image(path), path, also="open", first=FIRST["Recent image"],
              path=path, lasting=False)
        for path, (name, folder) in zip(paths, told_apart(paths))
    ]
