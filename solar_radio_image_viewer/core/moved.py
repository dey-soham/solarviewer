"""
Where the commands of the versions before 2.0 are now, for "Where is it now?"
(dialogs/where_is_it.py) and for the finder, which knows them by their old names
too (core/window_commands.py): all 239 of the main window of 1.4, what 1.3 had
under another name, and the buttons, menus and settings of the other windows.

tests/test_nothing_is_lost.py holds this against the lists of what 1.4 and 1.3
had, and against the window: every one of them has its place, and its keys.
"""

import re
from functools import cache
from typing import NamedTuple

from .places import BETWEEN, COMMANDS, CONVERSIONS

PAGE = "Page "  # what the place of something in the panel at the right begins with
_BETWEEN_NAMES = re.compile(r", | \(|\)|: | \| ")
_BETWEEN_THINGS = re.compile(r", (?![^()]*\))")  # (a comma in brackets is between the choices of one)
# The names with a comma of their own. In the others it is between the things of one row ("Follow it, Forget the job")
ONE_THING = frozenset((
    "Stokes I, Q, U, V", "Arrow keys: move the picture, once zoomed in", "Shift+drag: a square, a circle", "Name, place, size and angle",
    "Arrows, Home, End, Page, scroll", "Click, Ctrl+click, drag: select images", "Before, now and after", "Lines at, %",
    "Ctrl+Tab, Ctrl+PgDown: the next tab", "Save a plot too, as PNG", "SWPC forecast, today only", "Sharpen, about a minute per image",
    "Keep the files as downloaded, too", "Look again, for newer images too", "Labels, fonts", "Save the numbers too, as a CSV file",
    "X, from and to", "Y, from and to", "Mark it, but leave it in",
))


class Now(NamedTuple):
    """What is no command of the menus: what it is called, where it is, and, if
    it is a control that can be pointed at itself, its attribute in the pane;
    ``keys`` that do some of it."""

    name: str
    place: str
    part: str = ""
    keys: tuple = ()


class Moved(NamedTuple):
    """``key`` is what the list of 1.4's commands calls it ("" for what is in
    another window), ``name`` what it was called there, ``place`` where it was;
    ``now``: a command of core.places, by its name there, or a Now."""

    key: str
    name: str
    place: str
    now: object

    @property
    def new_name(self):
        """What it is called, all of it: "Four images side by side", of the entry "Four"."""
        if isinstance(self.now, Now):
            return self.now.name
        command = COMMANDS[self.now]
        return command.full or command.name

    @property
    def new_place(self):
        """Where it is, without its own name."""
        return self.now.place if isinstance(self.now, Now) else COMMANDS[self.now].place.rpartition(BETWEEN)[0]

    @property
    def keys(self):
        return self.now.keys if isinstance(self.now, Now) else COMMANDS[self.now].keys

    @property
    def shown_by(self):
        """What can be pointed at for it (core/pointing.py), the best first: a
        command of core.places, a part of the pane, or a place on a page of the
        panel ("Page Display > Range")."""
        if not isinstance(self.now, Now):
            return [self.now]
        ways = sorted(filter(self.now.place.startswith, SHOWN_BY), key=len, reverse=True)  # (the nearest first)
        return [what for what in (*self.itself, *(SHOWN_BY[way] for way in ways)) if what]

    @property
    def itself(self):
        """Those of ``shown_by`` that are the thing, and not the way to it."""
        if not isinstance(self.now, Now):
            return [self.now]
        return [self.now.part, self.now.place if self.now.place.startswith(PAGE) else ""]

    @property
    def remark(self):
        """What it does otherwise than it did under its old name, if that matters."""
        return NOT_AS_BEFORE.get(self.key, "")

    @property
    def window(self):
        """The command that opens the window it is in, "" for the main window."""
        if not isinstance(self.now, Now):
            return ""
        return next((WINDOWS[title] for title in WINDOWS if self.now.place.startswith(title)), "")

    @property
    def names(self):
        """What it was called; choices by each of them too ("Jy/beam | K"), and what was in
        another window, where a row can have several things: "Scale (Linear, Log)", "Scale",
        "Linear" and "Log"."""
        several = self.name.split(" | ") if self.key else (one for one in _BETWEEN_NAMES.split(self.name) if one.strip("…"))
        return tuple(dict.fromkeys((self.name, *several)))

    @property
    def stayed(self):
        """Whether it is where it was, and is called what it was called."""
        return (self.name.rstrip("…"), self.place) == (self.new_name.rstrip("…"), self.new_place)

    @property
    @cache  # (the finder asks for those of all rows each time that it opens)
    def one_by_one(self):
        """What it is now, each thing of its row by itself, with the names that it had: of "Re-attach, Forget
        job" this for "Follow it", with "Re-attach", and for "Forget the job", with "Forget job"."""
        things, rest = [], self.new_name.split(", ") if isinstance(self.now, Now) else []
        while rest:
            many = next((many for many in range(len(rest), 0, -1) if ", ".join(rest[:many]) in ONE_THING), 1)
            things.append(", ".join(rest[:many]))
            rest = rest[many:]
        if len(things) < 2:
            return [(self, self.names)]
        of_all, old = (self.name,), _BETWEEN_THINGS.split(self.name)
        if len(old) == 1 and self.name.count(", ") == len(things) - 1:  # ("Cursor (Time, Frequency, Intensity)")
            of_it, _, old = self.name.rstrip(")").partition(" (")
            of_all, old = (self.name, of_it), old.split(", ")
        if len(old) == len(things):
            its = [(one,) for one in old]
        else:  # by a word that both have ("Show phase", "Phase"): what shares none with any can be each of them
            others = [one for one in old if not any(_words(one) & _words(thing) for thing in things)]
            its = [[one for one in old if one in others or _words(one) & _words(thing)] or old for thing in things]
        return [
            (self._replace(now=self.now._replace(name=thing, keys=() if at else self.now.keys)),  # (they are the first one's)
             tuple(dict.fromkeys((*of_all, *names, *(part for name in names for part in _BETWEEN_NAMES.split(name) if part.strip("…"))))))
            for at, (thing, names) in enumerate(zip(things, its))]

    @property
    def there_for(self):
        """What it is there for, if it is not always there."""
        if not isinstance(self.now, Now):
            return ""
        place = self.now.place
        return next((THERE_FOR[what] for what in (self.now.part, place, place.split(BETWEEN)[0]) if what in THERE_FOR), "")


def _words(name):
    return set(re.findall(r"\w{3,}", name.lower()))


# Places that are in no menu
HEADER = "Over the picture"
STRIP = "The strip under the picture"
STATUS = "The status line"
MOUSE = "Mouse on the picture"
RIGHT = "Right click on the picture"
RIGHT_ANNOTATION = "Right click on an annotation"
CARD, PROFILE_CARD = (f"The card of the tool {tool}, over the picture" for tool in ("Annotate", "Profile"))
TABS = "The tabs"
OVERVIEW = "All images (O)"
START = "The start page"
WINDOW = "The window"
PICTURE = "The picture"
POLARIZATION = "Page Display > Polarization"
COLOURS = "Page Display > Colours"
RANGE = "Page Display > Range"
ON_PICTURE = "Page Display > On the picture"
SETTINGS = f"{ON_PICTURE}, the settings button in its row"
RESOLUTION = "Page Display > Resolution"
WHOLE, REGION, REGIONS = "Page Measure > Whole image", "Page Measure > Region", "Page Measure > Regions"
PLAY, CURVE = "Page Time > Play", "Page Time > Curve in the strip"
IMAGES = "Page Images"
PANES, FOLLOW, ON_EVERY = (f"Page Images > {section}" for section in (
    "Images side by side", "Follow each other on", "On every picture"))
IN_PICTURE, DRAWN = "Page Images > Images in this picture", "Page Images > How they are drawn"
COMPOSITES = COMMANDS["composite"].place
CONVERT = COMMANDS["convert files"].place
PREFERENCES = COMMANDS["preferences"].place
PANEL = "The panel at the right"
MORE_STOKES = "an image with more than Stokes I"
A_PICTURE, AN_EMPTY_PLACE = "The head of a picture", "An empty place"
RIGHT_TAB = "Right click on a tab"

# The other windows, each called as its command is, and that command
WINDOWS = {
    COMMANDS[name].name.rstrip("…"): name for name in (
        "spectrum viewer", "create spectra", "calibration tables", "log files", "solar activity", "helioviewer", "save video",
        "light curves", "convert files", "move the sun", "image information", "title and labels", "connect", "messages",
    )
}
(SPECTRUM, FROM_SETS, CALIBRATION, LOGS, ACTIVITY, SUN_IMAGES, VIDEO, CURVES,
 FILES, SUN_PLACE, INFORMATION, TITLES, SERVER, MESSAGES) = WINDOWS
GET_IMAGES, GET_SPECTRA, SERVER_FILES = "Get data > Solar images", "Get data > Dynamic spectra", "Open, the files of the server"
WINDOWS |= {GET_IMAGES: "download images", GET_SPECTRA: "download spectra", SERVER_FILES: "open from server"}

# What to point at for places that begin so, a command or a part of the pane: the
# way to what is not there now, as a page that comes with several images
SHOWN_BY = {
    **WINDOWS,
    OVERVIEW: "all images", COMPOSITES: "composite", CONVERT: "convert files", CARD: "annotate", PROFILE_CARD: "profile",
    START: "new tab", PREFERENCES: "preferences", COMMANDS["storage"].place: "storage", STRIP: "timeline.strip", STATUS: "window.status_line", TABS: "tabs", PANEL: "inspector",
    IMAGES: "composite", **dict.fromkeys((PANES, FOLLOW, ON_EVERY, A_PICTURE, AN_EMPTY_PLACE), "two images"),
    RIGHT_TAB: "tabs", REGION: "draw_block",
    **dict.fromkeys((RIGHT, RIGHT_ANNOTATION, MOUSE, PICTURE, WINDOW), "canvas"),
}

# What these are there for, which are not always there: by a part, or a page
THERE_FOR = {
    "stokes_picker": MORE_STOKES, POLARIZATION: "a ratio or an angle of the polarization", REGION: "a region",
    RESOLUTION: "an image of more than 800 pixels a side",
    REGIONS: "several regions",
    "timeline.strip": "the images of a folder", "Page Time": "the images of a folder",
    **dict.fromkeys((PANES, FOLLOW, ON_EVERY, A_PICTURE, AN_EMPTY_PLACE), "several images side by side"),
    IMAGES: "a composite", **dict.fromkeys((TABS, RIGHT_TAB), "several tabs"),
}

MOVED = tuple(Moved(*one) for one in (
    # ------------------------------------------------------------ to open
    ("open-image", "Open image…", "File", "open"),
    ("open-path", "Image shown (the path field)", "Bar over the image", Now("File", "Page Info", "dir_entry")),
    ("paste-path", "Paste path", "Start page", "paste path"),
    ("drop-files", "Drop files anywhere", "Window", Now("Drop files anywhere", WINDOW)),
    ("open-recent", "Open recent", "File", "recent files"),
    ("all-recent", "All recent files", "Start page", Now("All recent files", START)),
    ("clear-recent", "Clear list", "File > Open recent", "forget recent files"),
    ("open-session", "Open session…", "File", "open session"),
    ("reopen-session", "Reopen last session", "File", "reopen session"),
    ("connect", "Connect…", "File > Remote server", "connect"),
    ("reconnect", "Reconnect to (server)", "File > Remote server", "reconnect"),
    ("open-remote", "Open remote image…", "File > Remote server", "open from server"),
    ("disconnect", "Disconnect", "File > Remote server", "disconnect"),
    ("download-solar", "Solar data…", "Download", "download images"),
    ("download-spectra", "Radio spectra…", "Download", "download spectra"),
    ("solar-activity", "Solar activity", "Apps", "solar activity"),
    ("helioviewer", "Helioviewer browser", "Apps", "helioviewer"),
    ("open-spectrum", "Open dynamic spectrum…", "File", "open"),
    # ------------------------------------------------------------- to look
    ("zoom-in", "Zoom in", "Bar under the image", "zoom in"),
    ("zoom-out", "Zoom out", "Bar under the image", "zoom out"),
    ("reset-view", "Reset view", "Bar under the image", "whole image"),
    ("zoom-1deg", "Zoom to 1° × 1°", "Bar under the image", "one degree"),
    ("scroll-zoom", "Scroll or pinch", "Mouse on the image", Now("Scroll or pinch: zoom", MOUSE)),
    ("double-click-zoom", "Double-click: zoom in", "Mouse on the image, with the Pan tool",
     Now("Double-click: zoom in", f"{MOUSE}, with the tool Move")),
    ("zoom-box", "Right-drag: zoom to a box", "Mouse on the image", "zoom to a box"),
    ("pan-tool", "Pan", "Bar under the image", "move"),
    ("pan-keys", "Arrow keys: move the image", "Image", Now("Arrow keys: move the picture, once zoomed in", PICTURE)),
    ("scroll-zoom-switch", "Scroll to zoom", "View", Now("Scroll to zoom", f"{PREFERENCES} > Images")),
    ("centre-here", "Centre here", "Right click on the image", Now("Centre here", RIGHT)),
    ("frame", "RA/Dec | Solar XY", "Inspector, its header", Now("RA/Dec | Solar XY", HEADER, "hpc_btn")),
    ("unit", "Jy/beam | K", "Inspector, its header", Now("Jy/beam | K", HEADER, "tb_btn")),
    ("stokes", "Stokes I, Q, U, V", "Bar over the image", Now("Stokes I, Q, U, V", HEADER, "stokes_picker")),
    ("stokes-more", "More (Stokes products)", "Bar over the image", Now("Stokes: more", HEADER, "stokes_picker")),
    ("stokes-threshold", "Threshold", "Bar over the image",
     Now("Blank where weaker than", POLARIZATION, "threshold_entry")),
    ("stokes-within", "Within", "Bar over the image",
     Now("Blank further from the Sun than", POLARIZATION, "sun_limit_entry")),
    ("metadata", "Image metadata…", "Image", "image information"),
    ("cursor-readout", "Cursor (pixel, coordinates, value)", "Inspector, its foot",
     Now("What is under the pointer", STATUS)),
    ("statistics-image", "Image (Min, Max, Mean, Std dev, Sum, RMS, Box RMS, Pos. DR, Neg. DR)", "Inspector > Statistics",
     Now("The numbers of the whole image", WHOLE, "image_stats_table")),
    ("inspector-tabs", "Display | Statistics | Compare", "Inspector, its tabs",
     Now("Display | Measure | Time | Images | Info", PANEL)),
    ("fast-load", "Fast load", "Inspector > Display > Image", Now("Read large images at a lower resolution", RESOLUTION, "downsample_toggle")),
    ("reload", "Reload", "Inspector > Display > Image", "read again"),
    ("redraw", "Enter: redraw the image", "Image", Now("Enter: draw the picture again", f"{PICTURE} (Space plays the images)")),
    ("fullscreen", "Toggle fullscreen", "View", "full screen"),
    # ------------------------------------------------------- how it is shown
    ("colormap", "Colormap", "Bar over the image", "colormap"),
    ("colormap-search", "Search all colormaps (magnifier)", "Bar over the image", "all colormaps"),
    ("stretch", "Stretch", "Bar over the image", "stretch"),
    ("range-histogram", "Histogram with two handles", "Inspector > Display > Intensity range",
     Now("The histogram of the values", RANGE, "levels")),
    ("range-min", "Min", "Inspector > Display > Intensity range", Now("Lowest value", RANGE, "vmin_entry")),
    ("range-max", "Max", "Inspector > Display > Intensity range", Now("Highest value", RANGE, "vmax_entry")),
    ("gamma", "Gamma", "Inspector > Display > Intensity range", Now("Gamma", COLOURS, "gamma_entry")),
    ("range-auto", "Auto", "Inspector > Display > Intensity range", "full range"),
    ("range-1-99", "1–99%", "Inspector > Display > Intensity range", "range 1-99"),
    ("range-01-999", "0.1–99.9%", "Inspector > Display > Intensity range", "range 0.1-99.9"),
    ("range-5-95", "5–95%", "Image > Display presets", "range 5-95"),
    ("range-3sigma", "Median ± 3σ", "Image > Display presets", "range by noise"),
    ("range-keep", "Keep for next images", "Inspector > Display > Intensity range", "same range"),
    ("range-reset", "Reset", "Inspector > Display > Intensity range", "usual look"),
    ("plot-style", "Plot style…", "Inspector > Display > Overlays", "title and labels"),
    ("overlay-beam", "Beam", "Inspector > Display > Overlays", "beam"),
    ("overlay-beam-settings", "Beam settings (gear)", "Inspector > Display > Overlays",
     Now("Beam settings…", SETTINGS, "show_beam_checkbox")),
    ("overlay-grid", "Coordinate grid", "Inspector > Display > Overlays", "coordinate grid"),
    ("overlay-grid-settings", "Coordinate grid settings (gear)", "Inspector > Display > Overlays",
     Now("Coordinate grid settings…", SETTINGS, "show_grid_checkbox")),
    ("overlay-disk", "Solar disk", "Inspector > Display > Overlays", "solar disk"),
    ("overlay-disk-settings", "Solar disk settings (gear), Plasma levels", "Inspector > Display > Overlays",
     Now("Solar disk settings…", SETTINGS, "show_solar_disk_checkbox")),
    ("overlay-sun-grid", "Sun grid", "Inspector > Display > Overlays", "solar grid"),
    ("overlay-sun-grid-settings", "Sun grid settings (gear)", "Inspector > Display > Overlays",
     Now("Solar grid settings…", SETTINGS, "show_sun_grid_checkbox")),
    ("overlay-contours", "Contours", "Inspector > Display > Overlays", "contours"),
    ("overlay-contours-settings", "Contour settings (gear)", "Inspector > Display > Overlays",
     Now("Contour settings…", SETTINGS, "show_contours_checkbox")),
    ("overlay-scale-bar", "Scale bar", "Inspector > Display > Overlays", "scale bar"),
    ("overlay-scale-bar-settings", "Scale bar settings (gear)", "Inspector > Display > Overlays",
     Now("Scale bar settings…", SETTINGS, "show_scale_bar_checkbox")),
    ("presets-auto-apply", "Auto-apply instrument presets", "Image > Display presets",
     Now("Give images of known instruments their usual look", f"{PREFERENCES} > Images")),
    ("preset-aia", "AIA (94–4500 Å)", "Image > Display presets",
     Now("Looks of instruments: AIA", f"{COLOURS} > Colormap", "cmap_combo", COMMANDS["aia look"].keys)),
    ("preset-hmi", "HMI (Magnetogram, Continuum, Doppler velocity)", "Image > Display presets",
     Now("Looks of instruments: HMI", f"{COLOURS} > Colormap", "cmap_combo", COMMANDS["magnetogram look"].keys)),
    ("preset-eit", "SOHO/EIT (171–304 Å)", "Image > Display presets",
     Now("Looks of instruments: SOHO/EIT", f"{COLOURS} > Colormap", "cmap_combo")),
    ("preset-lasco", "SOHO/LASCO (C2, C3)", "Image > Display presets",
     Now("Looks of instruments: SOHO/LASCO", f"{COLOURS} > Colormap", "cmap_combo")),
    ("preset-iris", "IRIS SJI (1330–2832 Å)", "Image > Display presets",
     Now("Looks of instruments: IRIS SJI", f"{COLOURS} > Colormap", "cmap_combo")),
    ("preset-suvi", "GOES SUVI (94–304 Å)", "Image > Display presets",
     Now("Looks of instruments: GOES SUVI", f"{COLOURS} > Colormap", "cmap_combo")),
    ("preset-stereo", "STEREO (EUVI, COR1, COR2)", "Image > Display presets",
     Now("Looks of instruments: STEREO", f"{COLOURS} > Colormap", "cmap_combo")),
    ("radial-filter", "Radial filter", "Image", "even out"),
    ("subtract-background", "Subtract background", "Image > Radial filter", "subtract background"),
    ("rms-box", "RMS box…", "Inspector > Display > Image", "noise box"),
    # ---------------------------------------------------------- to measure
    ("region-rectangle", "Rectangle", "Bar under the image", "region"),
    ("region-ellipse", "Ellipse", "Bar under the image", "region ellipse"),
    ("shift-draw", "Shift+drag: a square, a circle", "Mouse on the image, with a drawing tool",
     Now("Shift+drag: a square, a circle", f"{MOUSE}, with a drawing tool")),
    ("ruler", "Ruler", "Bar under the image", "ruler"),
    ("profile", "Profile", "Bar under the image", "profile"),
    ("annotate", "Annotate", "Bar under the image", "annotate"),
    ("annotate-text", "Text", "Image > Annotate", "annotate text"),
    ("annotate-arrow", "Arrow", "Image > Annotate", "annotate arrow"),
    ("annotate-rectangle", "Rectangle", "Image > Annotate", Now("Box", CARD)),
    ("annotate-ellipse", "Ellipse", "Image > Annotate", Now("Oval", CARD)),
    ("annotate-circles", "Solar radius circle (1–10 R☉)", "Image > Annotate", Now("Solar radii", CARD)),
    ("annotate-edit", "Edit selected…", "Image > Annotate",
     Now("Edit text, Properties…", f"{RIGHT_ANNOTATION}, or a double-click on it")),
    ("annotate-colour", "Colour (of an annotation)", "Strip over the image while Annotate is on", Now("Colour", CARD)),
    ("annotate-duplicate", "Duplicate", "Right click on an annotation", Now("Duplicate", RIGHT_ANNOTATION)),
    ("annotate-delete", "Delete selected", "Image > Annotate", "delete"),
    ("annotate-clear", "Delete all…", "Image > Annotate", Now("Delete all", f"{CARD}: …")),
    ("annotate-more", "Solar radius circles, undo, delete all (…)", "Strip over the image while Annotate is on",
     Now("Solar radii, Undo, Delete all", CARD)),
    ("undo", "Undo", "Image > Annotate", "undo"),
    ("redo", "Redo", "Image > Annotate", "redo"),
    ("region-table", "Regions (the table)", "Inspector > Statistics", Now("All regions with their numbers", REGIONS, "region_table")),
    ("region-edit", "Edit…", "Image > Regions", Now("Name, place, size and angle", REGION)),
    ("region-delete", "Delete", "Inspector > Statistics > Region", "delete"),
    ("region-clear", "Clear all…", "Image > Regions", "delete regions"),
    ("region-names", "Names on the image", "Image > Regions", "region names"),
    ("region-import", "Import…", "Image > Regions", "load regions"),
    ("region-histogram", "Histogram", "Inspector > Statistics > Region", Now("Histogram", REGION, "histogram_btn")),
    ("region-gaussian", "Fit 2D Gaussian", "Image", "fit a source"),
    ("region-copy", "Copy", "Inspector > Statistics > Region", "copy numbers"),
    ("region-numbers", "Region (Min, Max, Mean, Std dev, Sum, RMS, Flux density)", "Inspector > Statistics",
     Now("Flux density and the other numbers of the region", REGION, "stats_table")),
    ("copy-coordinates", "Copy coordinates", "Right click on the image", Now("Copy the place", RIGHT)),
    ("copy-value", "Copy value", "Right click on the image", Now("Copy the value", RIGHT)),
    ("escape", "Esc", "Window", Now("Esc: leave what is under way", WINDOW)),
    # -------------------------------------------------- through a folder
    ("play", "Play", "Timeline", "play"),
    ("speed", "10 fps", "Timeline", Now("Images/s", PLAY)),
    ("timeline-track", "Timeline (the curve)", "Timeline", Now("The curve: click or drag along it", STRIP, "timeline.strip")),
    ("timeline-mark", "Shift+drag on the timeline", "Timeline", Now("Shift+drag: play this part only", STRIP, "timeline.strip")),
    ("frequency", "60.93 MHz", "Timeline, its right end", Now("The frequency", STRIP, "timeline.strip")),
    ("frequency-up", "Same time, higher frequency", "Image", "higher frequency"),
    ("frequency-down", "Same time, lower frequency", "Image", "lower frequency"),
    ("previous-file", "Previous file in the folder", "Bar under the image", "previous image"),
    ("next-file", "Next file in the folder", "Bar under the image", "next image"),
    ("first-file", "First file in the folder", "Bar under the image", "first image"),
    ("last-file", "Last file in the folder", "Bar under the image", "last image"),
    ("file-filter", "File filter", "Bar under the image", "which files"),
    ("file-list", "File list", "Bar under the image", "find an image"),
    ("overview", "Overview", "Bar under the image", "all images"),
    ("overview-ways", "Times | Times and frequencies", "Overview, its bar", Now("By time | By time and frequency", OVERVIEW)),
    ("overview-order", "By time, By peak, By change", "Overview, its bar", Now("Earliest first, Brightest first, Largest change first", OVERVIEW)),
    ("overview-range", "One range", "Overview, its bar", "same range"),
    ("overview-size", "Size of the pictures", "Overview, its bar", Now("Smaller, Larger, Fit all", OVERVIEW)),
    ("overview-open", "Double-click a picture", "Overview", Now("Double-click a picture", OVERVIEW)),
    ("overview-keys", "Arrows, Home, End, Page, scroll", "Overview", Now("Arrows, Home, End, Page, scroll", OVERVIEW)),
    ("overview-select", "Click, Ctrl+click, drag", "Overview", Now("Click, Ctrl+click, drag: select images", OVERVIEW)),
    ("plane-previous", "Previous plane", "Image > Plane of the cube", "previous channel"),
    ("plane-next", "Next plane", "Image > Plane of the cube", "next channel"),
    ("plane-go", "Go to plane…", "Image > Plane of the cube", "go to channel"),
    ("timeline-switch", "Timeline", "View", "timeline"),
    ("timeline-menu", "Timeline menu (…)", "Timeline", Now("The strip's menu", STRIP, "timeline.strip")),
    ("curve-quantity", "Peak, Mean, Flux density, Peak brightness temperature, RMS", "Timeline > …", Now("Value", CURVE)),
    ("curve-region", "Of the selected region", "Timeline > …", Now("Measured: whole image or region", CURVE)),
    ("play-order", "Loop, Back and forth, Once", "Timeline > …", Now("Loop, Back and forth, Once", PLAY)),
    ("play-range", "One range", "Timeline > …", "same range"),
    ("follow-folder", "Follow the folder", "Timeline > …", "new images"),
    ("time-series", "Time series…", "Tools", "light curves"),
    # --------------------------------------------- more than one image
    ("layout-one", "One image", "Bar under the image", "one image"),
    ("layout-two", "Two images side by side", "Bar under the image", "two images"),
    ("layout-four", "Up to four images in a grid", "Bar under the image", "four images"),
    ("layout-six", "Up to six images in two rows of three", "Bar under the image", "six images"),
    ("pane-add", "Add image…", "Empty pane of the page", Now("Open… or drop an image here", AN_EMPTY_PLACE)),
    ("pane-choose", "Click on a pane", "Pane of the page", Now("Click on a picture", A_PICTURE, "frame.header")),
    ("pane-close", "Close pane", "Header of a pane", Now("Close this picture", A_PICTURE, "frame.close_button")),
    ("pane-link", "Follow the other panes", "Header of a pane", Now("Follow the other pictures", A_PICTURE, "frame.link_button")),
    ("sync", "How the panes follow each other (chain, A B)", "Bar under the image", Now("Follow each other on", FOLLOW)),
    ("sync-view", "Zoom & pan", "Panes follow each other on", Now("Place", FOLLOW)),
    ("sync-cursor", "Cursor crosshair", "Panes follow each other on", Now("Pointer", FOLLOW)),
    ("sync-frames", "Frame stepping", "Panes follow each other on", Now("Time", FOLLOW)),
    ("sync-range", "Intensity range", "Panes follow each other on", "same range"),
    ("sync-all", "Sync all", "Panes follow each other on", Now("Link all", FOLLOW)),
    ("apply-all", "Apply to all panes", "Inspector, under its header", Now("Apply to all pictures", f"{PANEL}, over its pages")),
    ("compare-axes", "Axes", "Inspector > Compare > Display", Now("Axes", ON_EVERY)),
    ("compare-colorbar", "Colorbar", "Inspector > Compare > Display", Now("Colorbar", ON_EVERY)),
    ("compare-overlays", "Solar disk, Coordinate grid, Sun grid, Scale bar", "Inspector > Compare > Display",
     Now("Solar disk, Coordinate grid, Solar grid, Scale bar", ON_EVERY)),
    ("overview-compare", "Compare", "Overview, its foot", Now("Side by side", OVERVIEW)),
    ("overview-composite", "Composite", "Overview, its foot", Now("Composite", OVERVIEW)),
    ("difference-off", "Off", "Image > Difference", "image itself"),
    ("difference-running", "Running", "Image > Difference", "running difference"),
    ("difference-over", "Running over…", "Image > Difference", "running over"),
    ("difference-base", "Base", "Image > Difference", "base difference"),
    ("difference-ratio", "Ratio to base", "Image > Difference", "base ratio"),
    ("difference-set-base", "Use this image as the base", "Image > Difference", "minus this image"),
    ("difference-choose-base", "Choose the base…", "Image > Difference", "minus another image"),
    ("composite", "Composite", "Bar under the image", "composite"),
    ("composite-frequencies", "All frequencies at this time", "Image > Composite", Now("All frequencies at this time", COMPOSITES)),
    ("composite-contours", "Contours of every frequency", "Image > Composite", Now("Contours of every frequency", COMPOSITES)),
    ("composite-euv", "Over an EUV image…", "Image > Composite", Now("Over an EUV image", COMPOSITES)),
    ("composite-corona", "Inside a coronagraph image…", "Image > Composite", Now("Inside a coronagraph image", COMPOSITES)),
    ("composite-radio", "Radio over it…", "Image > Composite", Now("Radio over it", COMPOSITES)),
    ("composite-channels", "Three EUV channels", "Image > Composite", Now("Three EUV channels", COMPOSITES)),
    ("composite-times", "Three times", "Image > Composite", Now("Before, now and after", COMPOSITES)),
    ("composite-stokes", "Stokes I and V", "Image > Composite", Now("Stokes I and V", COMPOSITES)),
    ("composite-page", "The images of this page", "Image > Composite", Now("The images of this page", COMPOSITES)),
    ("composite-files", "Choose images…", "Image > Composite", Now("Choose images…", COMPOSITES)),
    ("composite-toggle", "Composite or one image", "Image > Composite", "this image alone"),
    ("composite-close", "Close composite", "Image > Composite", "close composite"),
    ("layer-add", "Add image…", "Inspector > Display > Layers", Now("Add an image…", IN_PICTURE)),
    ("layer-reset", "Reset", "Inspector > Display > Layers", Now("Reset", DRAWN)),
    ("layer-choose", "Click on a layer", "Inspector > Display > Layers", Now("Double-click its row", IN_PICTURE)),
    ("layer-hide", "Hide it (eye)", "Inspector > Display > Layers", Now("The eye in its row", IN_PICTURE)),
    ("layer-colour", "Another colour…", "Inspector > Display > Layers", Now("Any other colour…", IN_PICTURE)),
    ("layer-open", "Open in a new tab", "Right click on a layer", Now("Open in a new tab", f"{IN_PICTURE}, right click on its row")),
    ("layer-remove", "Take out", "Right click on a layer", Now("The cross in its row", IN_PICTURE)),
    ("layer-from", "Colour from (10%)", "Inspector > Display > Layers", Now("Colour from", DRAWN)),
    ("layer-contours", "Contours at (50%)", "Inspector > Display > Layers", Now("Lines at, %", DRAWN)),
    ("layer-scale", "Each to its own peak | One scale", "Inspector > Display > Layers", Now("100% is", DRAWN)),
    # -------------------------------------------------- to keep and publish
    ("export-figure", "Export figure…", "File", "save figure"),
    ("copy-picture", "Copy picture", "Image", "copy picture"),
    ("copy-python", "Copy as Python", "Image", "copy as python"),
    ("export-fits", "FITS…", "File > Export image as", "save fits"),
    ("export-casa", "CASA image…", "File > Export image as", "save casa image"),
    ("export-plane", "Plane of the cube…", "File > Export image as", "save channel"),
    ("export-hpc", "Helioprojective FITS…", "File > Export image as", "save solar xy"),
    ("export-tb", "Brightness temperature FITS…", "File > Export image as", "save kelvin"),
    ("export-subimage", "Sub-image…", "File > Export region as", "save part"),
    ("export-crtf", "CASA region file…", "File > Export region as", "save region casa"),
    ("export-ds9", "DS9 region file…", "File > Export region as", "save region ds9"),
    ("export-regions", "Export all…", "Image > Regions", "save regions"),
    ("regions-copy-table", "Copy table", "Inspector > Statistics > Regions", Now("Copy the table", REGIONS)),
    ("regions-save-table", "Save table…", "Inspector > Statistics > Regions", "save regions"),
    ("create-video", "Create video…", "Tools", "save video"),
    ("overview-figure", "Figure…", "Overview, its foot", Now("Save figure…", OVERVIEW)),
    ("overview-names", "Copy names", "Overview, its foot", Now("Copy names", OVERVIEW)),
    ("save-session", "Save session…", "File", "save session"),
    # ----------------------------------------------- tools and the window
    ("phase-shift", "Solar phase centre shift…", "Tools", "move the sun"),
    ("transform", "Transform coordinates…", "Tools", Now(CONVERSIONS["frame"], CONVERT)),
    ("convert-units", "Convert units…", "Tools", Now(CONVERSIONS["unit"], CONVERT)),
    ("convert-format", "Convert image format…", "Tools", Now(CONVERSIONS["format"], CONVERT)),
    ("calculator", "Solar radio calculator…", "Tools", "calculator"),
    ("spectrum-viewer", "Dynamic spectrum viewer", "Apps", "spectrum viewer"),
    ("create-spectra", "Create dynamic spectra…", "Apps", "create spectra"),
    ("caltable", "Calibration table visualizer", "Apps", "calibration tables"),
    ("log-viewer", "Log viewer", "Apps", "log files"),
    ("new-tab", "New tab", "File", "new tab"),
    ("close-tab", "Close tab", "File", "close tab"),
    ("choose-tab", "(a tab)", "Tab strip", Now("Ctrl+Tab, Ctrl+PgDown: the next tab", TABS)),
    ("rename-tab", "Rename…", "Right click on a tab", Now("Rename tab…", RIGHT_TAB)),
    ("close-others", "Close the others", "Right click on a tab", Now("Close the other tabs", RIGHT_TAB)),
    ("all-tabs", "All open tabs", "Tab strip, when they do not all fit", Now("All open tabs", TABS)),
    ("preferences", "Preferences…", "File", "preferences"),
    ("theme", "Switch to light mode", "View", "dark theme"),
    ("palette", "Command palette…", "View", "find a command"),
    ("cache", "Manage cache…", "File", "storage"),
    ("log-console", "Log console", "View", "messages"),
    ("whats-new", "What's new", "Help", "what's new"),
    ("shortcuts", "Keyboard shortcuts", "Help", "keyboard shortcuts"),
    ("updates", "Check for updates…", "Help", "updates"),
    ("about", "About SolarViewer", "Help", "about"),
    ("quit", "Exit", "File", "exit"),
    ("right-click", "Right click", "Image, region, annotation, timeline, layer, tab, overview",
     Now("Right click", "The picture, what is on it, the strip, a tab, a row of a composite")),
))

# What 1.3 called otherwise: its name there, its place, and the one of 1.4 that it became
PRESETS, OVERLAYS = "Image > Display presets", "Inspector > Display > Overlays"
IN_1_3 = tuple(Moved(key, name, place, {one.key: one.now for one in MOVED}[key]) for name, place, key in (
    ("Open file…", "Start page", "open-image"),
    ("Space: redraw the image", "Image", "redraw"),
    ("Solar activity viewer", "Apps", "solar-activity"),
    ("1° × 1° Zoom", "Bar under the image", "zoom-1deg"),
    ("Interactive scroll zoom", "View", "scroll-zoom-switch"),
    ("Auto min/max", PRESETS, "range-auto"),
    ("Auto percentile (1%,99%)", PRESETS, "range-1-99"),
    ("Auto percentile (0.1%,99.9%)", PRESETS, "range-01-999"),
    ("Auto percentile (5%,95%)", PRESETS, "range-5-95"),
    ("Auto median ± 3×RMS", PRESETS, "range-3sigma"),
    ("Grid", OVERLAYS, "overlay-grid"),
    ("Grid settings (gear)", OVERLAYS, "overlay-grid-settings"),
    ("Customize solar disk (gear)", OVERLAYS, "overlay-disk-settings"),
    ("AIA presets", PRESETS, "preset-aia"),
    ("HMI preset", PRESETS, "preset-hmi"),
    ("SOHO/EIT presets", PRESETS, "preset-eit"),
    ("SOHO/LASCO presets", PRESETS, "preset-lasco"),
    ("IRIS SJI presets", PRESETS, "preset-iris"),
    ("GOES SUVI presets", PRESETS, "preset-suvi"),
    ("STEREO presets", PRESETS, "preset-stereo"),
    ("Divide by radial median, Sigma from radial median", f"{PRESETS} > Radial filter", "radial-filter"),
    ("Sigma from Fourier background (FNRGF)", f"{PRESETS} > Radial filter", "radial-filter"),
    ("Subtract the F corona and stray light", "Inspector > Display", "subtract-background"),
    ("Reload image", "Inspector > Display > Loading", "reload"),
    ("Clear all", "Inspector > Statistics > Regions", "region-clear"),
    ("Fit Gaussian", "Inspector > Statistics > Region", "region-gaussian"),
    ("Export region as sub-image…", "Image", "export-subimage"),
    ("Export region as CASA region…", "Image", "export-crtf"),
    ("Solar phase center shift…", "Tools", "phase-shift"),
))

# What does something else now than under its old name, and the way to have what it did
NOT_AS_BEFORE = {
    "play-range": "It is off at first: each image of a movie has its own range. On, one range suits all images. To play them "
    "in the range of the first, as before, press Enter in one of the two fields of the range, then play.",
    "zoom-1deg": "Zoom to 1° here, of the right click, takes two steps now: Centre here, on a right click, and then this.",
    "pan-keys": "While the whole image is shown, Left and Right go to the image before and after, Up and Down to the next frequency.",
    "range-keep": "It finds one range that suits all images. To keep the numbers of this one, press Enter in one of its two fields first.",
}

# What else they were known by, to look for them with: what was in their menus and lists
# ("131 Å", of AIA), and other words of 1.3 in their tips
KNOWN_BY = {
    "preset-aia": "94 Å 131 Å 171 Å 193 Å 211 Å 304 Å 335 Å 1600 Å 1700 Å 4500 Å",
    "preset-eit": "171 Å 195 Å 284 Å 304 Å",
    "preset-iris": "1330 Å 1400 Å 2796 Å 2832 Å",
    "preset-suvi": "94 Å 131 Å 171 Å 195 Å 284 Å 304 Å",
    "annotate-circles": "1 R☉ 1.5 R☉ 2 R☉ 2.5 R☉ 3 R☉ 5 R☉ 10 R☉",
    "stokes-more": "derived L Lfrac Vfrac Q/I U/I U/V PANG",
    "zoom-1deg": "1°×1° zoom to 1° here",
    "stretch": "linear sqrt log arcsinh power zscale histeq histogram eq. equalize equalization",
    "connect": "not connected ssh", "updates": "update available", "annotate-edit": "edit text properties",
    **dict.fromkeys(("previous-file", "next-file"), "directory"),
    # (what README called what it can do)
    "create-video": "time-lapse videos preview mode", "download-spectra": "radio data downloader", "annotate": "custom annotations",
    "transform": "coordinate transformations", "spectrum-viewer": "dynamic spectra", "region-ellipse": "selection",
}

# What was in the other windows, by their titles then: what belongs together in one row
VIEWER, CREATE, TABLES, LOG_VIEWER = (
    "Dynamic spectrum viewer", "Create dynamic spectra", "Calibration table visualizer", "Log viewer")
BROWSER, CREATE_VIDEO, SERIES = "Helioviewer browser", "Create video", "Time series"
SOLAR_DATA, RADIO_SPECTRA = "Download solar data", "Download radio spectra"
CONTOUR_SETTINGS, STYLE, OLD_SERVER, OLD_FILES = (
    "Contour settings", "Plot style", "Connect to remote server", "Open remote image")
CONVERTERS = "Convert units, Convert image format, Transform coordinates"
CONTOURS, DISK, BEAM, GRID = (
    f"{ON_PICTURE}, the settings button of {overlay}" for overlay in ("Contours", "Solar disk", "Beam", "Coordinate grid"))
ALL_OF_CONTOURS = f"{CONTOURS} > All settings…"
INTERFERENCE = f"{SPECTRUM} > Clean > Interference settings…"
_ROWS = {
    CONTOURS: "show_contours_checkbox", DISK: "show_solar_disk_checkbox", BEAM: "show_beam_checkbox", GRID: "show_grid_checkbox"}


def _row_of(place):
    return next((part for mark, part in _ROWS.items() if place.startswith(mark)), "")


IN_WINDOWS = tuple(Moved("", name, place, Now(now, where, _row_of(where), tuple(keys))) for name, place, now, where, *keys in (
    ("Open FITS…, Open from server…", f"{VIEWER} > File", "Open…, Open from a server…", f"{SPECTRUM} > File", "Ctrl+O"),
    ("Open file, Paste path", f"{VIEWER}, while it is empty", "Open…, Paste a path", f"{SPECTRUM}, while it is empty"),
    ("Save FITS…", f"{VIEWER} > File", "Save cleaned FITS…", f"{SPECTRUM} > File", "Ctrl+S"),
    ("Save to server…", f"{VIEWER} > File", "Save cleaned FITS to a server…", f"{SPECTRUM} > File"),
    ("Export figure…", f"{VIEWER} > File", "Save figure…", f"{SPECTRUM} > File", "Ctrl+E"),
    ("Save masks…, Load masks…", f"{VIEWER} > File", "Save masks…, Load masks…", f"{SPECTRUM} > Clean"),
    ("Delete region", f"{VIEWER} > Edit", "Remove the selected box", f"{SPECTRUM} > Edit", "Delete"),
    ("View metadata…", f"{VIEWER} > View", "Spectrum information…", f"{SPECTRUM} > View", "Ctrl+M"),
    ("Go to time…, Time range…", f"{VIEWER} > View", "Go to time…, Time range…", f"{SPECTRUM} > View", "Ctrl+G"),
    ("Previous page, Next page", f"{VIEWER} > View", "Previous page, Next page", f"{SPECTRUM} > View", "["),
    ("Frequency axis, Data shown", f"{VIEWER} > View", "Frequency axis, Data shown", f"{SPECTRUM} > View"),
    ("Swap time and frequency", f"{VIEWER} > View", "Swap time and frequency", f"{SPECTRUM} > View"),
    ("Average samples when zoomed out", f"{VIEWER} > View", "Average samples when zoomed out", f"{SPECTRUM} > View"),
    ("Reset view", f"{VIEWER} > View", "Show all", f"{SPECTRUM} > View", "R"),
    ("Overview contrast", f"{VIEWER} > View", "Strip of the whole file", f"{SPECTRUM} > View"),
    ("Overview from every sample on server files", f"{VIEWER} > View", "Every sample of a server's file",
     f"{SPECTRUM} > View > Strip of the whole file"),
    ("Compare original vs cleaned", f"{VIEWER} > Tools", "Compare with the original", f"{SPECTRUM} > Clean", "Ctrl+Shift+C"),
    ("Revert to original", f"{VIEWER} > Tools", "Revert to the original", f"{SPECTRUM} > Clean"),
    ("Colormap", f"{VIEWER} > Display", "Colormap", f"{SPECTRUM} > Colours"),
    ("Scale (Linear, Log, Sqrt, Gamma)", f"{VIEWER} > Display", "Stretch", f"{SPECTRUM} > Colours"),
    ("Limits: Auto", f"{VIEWER} > Display", "Full", f"{SPECTRUM} > Colours > Range"),
    ("Limits: Custom (Min, Max)", f"{VIEWER} > Display", "By hand", f"{SPECTRUM} > Colours > Range > More"),
    ("Average", f"{VIEWER} > Display", "Times, Channels", f"{SPECTRUM} > Averaging and axis"),
    ("RFI flagging, Auto-flag page", f"{VIEWER} > Clean", "Remove interference", f"{SPECTRUM} > Clean"),
    ("RFI flagging: Settings…", f"{VIEWER} > Clean", "Interference settings…", f"{SPECTRUM} > Clean"),
    ("Spikes and narrow lines (ConvRFI), Sharp edges too, Faint lasting narrowband RFI (SumThreshold)", f"{VIEWER} > RFI flagging: Settings…",
     "Spikes and narrow lines, Sharp edges, Faint lines that last", f"{INTERFERENCE} > What counts as interference"),
    ("Fill gaps between flags, Whole channel if flagged over, Whole time if flagged over", f"{VIEWER} > RFI flagging: Settings…",
     "Gaps of up to, Channels with more than, Times with more than", f"{INTERFERENCE} > What goes with it"),
    ("Flagged pixels (Fill, Reach)", f"{VIEWER} > RFI flagging: Settings…", "Fill with, As far as", f"{INTERFERENCE} > In its place"),
    ("Flags as a tint over the data, Each channel's flagged share", f"{VIEWER} > RFI flagging: Settings…",
     "Mark it, but leave it in, How much of each channel", f"{INTERFERENCE} > On the plot"),
    ("Background (Whole file, Page, Divide, Subtract)", f"{VIEWER} > Clean", "Remove the background",
     f"{SPECTRUM} > Clean; how: its Steps, at the right"),
    ("Extend to all pages", f"{VIEWER} > Clean > Masks", "Hide at all times", f"{SPECTRUM} > Clean > Steps, at the right"),
    ("Extend the selected mask, Extend all masks on this page", f"{VIEWER} > Clean > Masks",
     "Hide the selected mask's channels at all times", f"{SPECTRUM} > Clean"),
    ("Clear", f"{VIEWER} > Clean > Masks", "Clear masks", f"{SPECTRUM} > Clean"),
    ("All, Pages, Range", f"{VIEWER}, under the spectrum", "Whole file, Pages, Time range", f"{SPECTRUM}, under the spectrum"),
    ("Pan", f"{VIEWER}, its toolbar", "Move", f"{SPECTRUM}, its tools at the left", "H"),
    ("Mask, Keep, Profile, Drift", f"{VIEWER}, its toolbar", "Mask, Keep, Profile, Drift", f"{SPECTRUM}, its tools at the left"),
    ("Image at cursor", f"{VIEWER}, its toolbar", "SolarViewer's image at this time", f"{SPECTRUM} > Measure"),
    ("Drift: Fundamental, Harmonic", f"{VIEWER} > Drift", "Speed (F), Speed (H)", f"{SPECTRUM} > Measured"),
    ("Cursor (Time, Frequency, Intensity)", VIEWER, "Time, Frequency, Value", f"{SPECTRUM}, at the bottom of its panel"),
    ("Save CSV…, Save plot…", f"{VIEWER}, the window of a profile", "Save numbers…, Save figure…", f"{SPECTRUM}, the window of a profile"),

    ("Run on, Connect to a server…", f"{CREATE} > Data", "Run on, Connect…", FROM_SETS),
    ("Folder of Measurement Sets…, One or more MS…", f"{CREATE} > Data", "Choose a folder…, Several Measurement Sets…",
     f"{FROM_SETS} > Data"),
    ("Output", f"{CREATE} > Data", "Save as", FROM_SETS),
    ("Also save a plot (PNG)", f"{CREATE} > Data", "Save a plot too, as PNG", f"{FROM_SETS} > Files"),
    ("Download the result to this computer when done", f"{CREATE} > Data", "Copy the result to this computer", f"{FROM_SETS} > Files"),
    ("Time bin", f"{CREATE} > Spectrum", "Time bin", FROM_SETS),
    ("Columns (One column per subband, Every channel)", f"{CREATE} > Spectrum", "Frequency bin", FROM_SETS),
    ("Average, Frequency, Time (UTC)", f"{CREATE} > Spectrum", "Average, Frequency (MHz), Time (UTC)", f"{FROM_SETS} > Range and averaging"),
    ("Product (Stokes I, XX, YY)", f"{CREATE} > Visibilities", "Product", FROM_SETS),
    ("UV range", f"{CREATE} > Visibilities", "By their length", f"{FROM_SETS} > Baselines"),
    ("Use all baselines (no UV cut)", f"{CREATE} > Visibilities", "All of them", f"{FROM_SETS} > Baselines"),
    ("Use only autocorrelations", f"{CREATE} > Visibilities", "None: autocorrelations", f"{FROM_SETS} > Baselines"),
    ("Overwrite existing FITS and PNG files without asking", f"{CREATE} > Processing", "Replace files without asking",
     f"{FROM_SETS} > Files"),
    ("Run as (Run now, Slurm job), CPUs, Read block, Container", f"{CREATE} > Processing", "Run as, CPUs, Read block, Container",
     f"{FROM_SETS} > How it runs"),
    ("Slurm partition, Slurm memory, Slurm time limit", f"{CREATE} > Processing", "Partition, Memory, Time limit",
     f"{FROM_SETS} > How it runs"),
    ("Create dynamic spectrum, Stop, Keep checking", CREATE, "Create dynamic spectrum, Stop, Keep checking", f"{FROM_SETS}, at the bottom"),
    ("Hide log", CREATE, "Log", f"{FROM_SETS}, near the bottom"),
    ("Re-attach, Forget job", CREATE, "Follow it, Forget the job", f"{FROM_SETS}, the card of an earlier job"),
    ("Open in dynamic spectrum viewer, Retry download", CREATE, "Open it, Copy it again", f"{FROM_SETS}, at the bottom"),

    ("Load…", TABLES, "Open…", f"{CALIBRATION}, its first line", "Ctrl+O"),
    ("Bandpass, Selfcal", f"{TABLES}, its tabs", "Open…", f"{CALIBRATION}: it finds the kind of table by itself"),
    ("Crossphase", f"{TABLES}, its tabs", "Open a crossphase file…", f"{CALIBRATION} > ⋯"),
    ("Show phase, Show amplitude", TABLES, "Amplitude, Phase, Both", f"{CALIBRATION}, over the plots", "T"),
    ("Per antenna", f"{TABLES} > View", "Over frequency", f"{CALIBRATION}, over the plots", "1"),
    ("Gain vs time, Gain vs antenna, Waterfall", f"{TABLES} > View", "Over time, By antenna, Waterfall", f"{CALIBRATION}, over the plots"),
    ("Median difference", f"{TABLES} > View", "Δ amplitude, Δ phase", f"{CALIBRATION} > More"),
    ("SNR heatmap, RMS per antenna", f"{TABLES} > View", "Signal to noise, Scatter", f"{CALIBRATION} > More"),
    ("Unwrapped phase", f"{TABLES} > View", "Unwrapped phase", f"{CALIBRATION} > More"),
    ("Closure phases", f"{TABLES} > View", "X − Y phase", f"{CALIBRATION} > More (closure phases are always zero)"),
    ("Plots per page (2x2, 3x3, 4x4, 5x5)", TABLES, "As many as fit", f"{CALIBRATION}, at the bottom"),
    ("Help", f"{TABLES}, {LOG_VIEWER}", "Keyboard shortcuts", f"{CALIBRATION} > ⋯; {LOGS} > ⋯", "F1"),
    ("Home, Back, Forward", f"{TABLES}, Matplotlib's buttons", "Whole plot, The view before, The view after",
     f"{CALIBRATION}, right click on a plot", "R"),
    ("Pan, Zoom", f"{TABLES}, Matplotlib's buttons", "Drag, Scroll, Right-drag", f"{CALIBRATION}, on a plot"),
    ("Save, Subplots, Customize", f"{TABLES}, Matplotlib's buttons", "Save figure…", f"{CALIBRATION}, its first line", "Ctrl+S"),

    ("Search in logs", LOG_VIEWER, "Search the lines", f"{LOGS}, over the lines", "Ctrl+F"),
    ("Minimum level (DEBUG, INFO, WARNING, ERROR, CRITICAL)", LOG_VIEWER, "All, Info, Warnings, Errors, Critical", f"{LOGS}, over the lines"),
    ("Copy selected", f"{LOG_VIEWER}, right click on a line", "Copy lines", f"{LOGS}, right click on a line", "Ctrl+C"),
    ("Regular expression, Only the last", LOG_VIEWER, "Regular expressions, Only the last", f"{LOGS} > More"),
    ("Auto-scroll, Auto-refresh", LOG_VIEWER, "Go to new lines, Follow", f"{LOGS} > More"),
    ("Clear filters", LOG_VIEWER, "Show all", f"{LOGS}, there while lines are hidden", "Esc"),
    ("Export…", LOG_VIEWER, "Save as CSV…", f"{LOGS}, its first line", "Ctrl+S"),
    ("Refresh", LOG_VIEWER, "Read again", f"{LOGS} > ⋯", "F5"),
    ("Top, Bottom, Previous error, Next error", LOG_VIEWER, "First line, Last line, Previous error, Next error", f"{LOGS}, over the lines"),

    ("Fetch", ACTIVITY, "Fetch again", f"{ACTIVITY}, at the upper right; a day comes by itself", "F5"),
    ("From image", ACTIVITY, "Back to 13:25:00", f"{ACTIVITY}, over the day: the time of your image"),
    ("Events (Day's events, Flare lists)", f"{ACTIVITY}, its tabs", "Events, Flare lists", f"{ACTIVITY}, its pages"),
    ("X-ray, H-alpha, Radio, CME, Other", f"{ACTIVITY} > Events", "X-ray, H-alpha, Radio, CME, Other", f"{ACTIVITY} > Events"),
    ("Radio spectra", f"{ACTIVITY}, its tabs", "Dynamic spectra", f"{ACTIVITY}, its pages"),
    ("Context images", f"{ACTIVITY}, its tabs", "Images", f"{ACTIVITY}, its pages"),
    ("STIX, HEK", f"{ACTIVITY} > Flare lists", "STIX, HEK", f"{ACTIVITY} > Flare lists"),
    ("Regions and indices", f"{ACTIVITY}, its tabs", "Regions, Indices", f"{ACTIVITY}, its pages"),
    ("CMEs", f"{ACTIVITY}, its tabs", "CMEs", f"{ACTIVITY}, its pages"),
    ("Geomagnetic activity (daily), Solar wind (daily)", f"{ACTIVITY} > Regions and indices",
     "Geomagnetic activity (daily), Solar wind (daily)", f"{ACTIVITY} > Indices"),
    ("Solar indices (daily)", f"{ACTIVITY} > Regions and indices", "Solar indices (daily)", f"{ACTIVITY} > Indices"),
    ("SWPC forecast, today only", f"{ACTIVITY} > Regions and indices", "SWPC forecast, today only", f"{ACTIVITY} > Indices"),
    ("Open plot", ACTIVITY, "X-ray curve", f"{ACTIVITY}, beside the day"),
    ("Whole day", ACTIVITY, "Whole day", f"{ACTIVITY}, beside the day", "R"),
    ("Aligned, Originals", f"{ACTIVITY} > Radio spectra", "One time axis, As published", f"{ACTIVITY} > Dynamic spectra"),
    ("Lanes, Sources…", f"{ACTIVITY} > Radio spectra", "Observatories…", f"{ACTIVITY} > Dynamic spectra"),
    ("Save stack…, Save all…", f"{ACTIVITY} > Radio spectra", "Save picture…, Save all…", f"{ACTIVITY} > Dynamic spectra"),
    ("Get e-CALLISTO FITS…", f"{ACTIVITY} > Radio spectra", "Get e-CALLISTO spectra…", f"{ACTIVITY} > Dynamic spectra"),
    ("Open large, Save…, Copy image, Open source page", f"{ACTIVITY} > Radio spectra, right click on a spectrum",
     "Open large, Save…, Copy picture, Open source page", f"{ACTIVITY} > Dynamic spectra, right click on a spectrum"),
    ("Open the day's imaging movie, Open EOVSA browser", f"{ACTIVITY} > Radio spectra, right click on a spectrum",
     "Open the day's imaging movie, Open EOVSA browser", f"{ACTIVITY} > Dynamic spectra, right click on OVRO-LWA or EOVSA"),
    ("Save the day's FITS…", f"{ACTIVITY} > Radio spectra, right click on a spectrum",
     "Save the day's FITS", f"{ACTIVITY} > Dynamic spectra, right click on a spectrum"),
    ("Show spectrum of the burst at 13:25", f"{ACTIVITY} > Radio spectra, right click on a burst", "Show spectrum of the burst at 13:25",
     f"{ACTIVITY} > Dynamic spectra, right click on a burst"),
    ("Play in the Helioviewer browser, Open in web browser", f"{ACTIVITY} > Context images, right click on an image",
     "Play in Images of the Sun, Open in the web browser", f"{ACTIVITY} > Images, right click on an image"),
    ("View high resolution, Save high-res…", f"{ACTIVITY} > Context images, right click on an image",
     "Open large, Save image…", f"{ACTIVITY} > Images, right click on an image"),
    ("EUV and X-ray, Chromosphere and magnetic", f"{ACTIVITY} > Context images",
     "EUV and X-ray, Chromosphere and magnetic", f"{ACTIVITY} > Images"),
    ("Coronagraphs, Other viewpoints", f"{ACTIVITY} > Context images", "Coronagraphs, Other viewpoints", f"{ACTIVITY} > Images"),
    ("Show images at 12:00", f"{ACTIVITY} > Context images", "Show images at 12:00", f"{ACTIVITY} > Images"),
    ("Browse around 13:25", f"{ACTIVITY} > Context images", "Images of the Sun", f"{ACTIVITY}, over the day"),

    ("Instrument", SOLAR_DATA, "Instrument", GET_IMAGES),
    ("Cadence (Every image, 1 min, 5 min, 15 min)", SOLAR_DATA, "How often", GET_IMAGES),
    ("Time range (Start, End)", SOLAR_DATA, "From, To", f"{GET_IMAGES} > When, UTC"),
    ("Source (VSO, JSOC export, Email registered at JSOC)", SOLAR_DATA, "Archive", GET_IMAGES),
    ("Processing, Options", SOLAR_DATA, "Prepare for SolarViewer", GET_IMAGES),
    ("PSF deconvolution", f"{SOLAR_DATA} > Options", "Sharpen, about a minute per image", f"{GET_IMAGES} > Prepare for SolarViewer"),
    ("Degradation correction", f"{SOLAR_DATA} > Options", "Make up for sensitivity lost since launch",
     f"{GET_IMAGES} > Prepare for SolarViewer"),
    ("Normalise to counts/s", f"{SOLAR_DATA} > Options", "Counts per second", f"{GET_IMAGES} > Prepare for SolarViewer"),
    ("Keep downloaded files", f"{SOLAR_DATA} > Options", "Keep the files as downloaded, too", f"{GET_IMAGES} > Prepare for SolarViewer"),
    ("Save to", SOLAR_DATA, "Save in", GET_IMAGES),
    ("Run in background", SOLAR_DATA, "Continue in the background", f"{GET_IMAGES}, while it downloads"),
    ("Opens in SolarViewer when done", SOLAR_DATA, "Open when done", f"{GET_IMAGES}, at the bottom"),
    ("Show folder, Open in SolarViewer", SOLAR_DATA, "Show in folder, Open", f"{GET_IMAGES}, once it is done"),
    ("Save to", RADIO_SPECTRA, "Save in", GET_SPECTRA),
    ("Opens in Dynamic Spectrum Viewer when done", RADIO_SPECTRA, "Open when done", f"{GET_SPECTRA}, at the bottom"),
    ("Run in background, Show folder, Open spectrum", RADIO_SPECTRA, "Continue in the background, Show in folder, Open",
     f"{GET_SPECTRA}, at the bottom"),
    ("Source", RADIO_SPECTRA, "Source, Station", GET_SPECTRA),
    ("Time range, Whole day", RADIO_SPECTRA, "Range, Whole day", GET_SPECTRA),
    ("Processing (Clean the spectrum), Options", RADIO_SPECTRA, "Processing", GET_SPECTRA),
    ("Flag bad channels", f"{RADIO_SPECTRA} > Options", "Fill in bad channels", f"{GET_SPECTRA} > Processing"),
    ("Flag calibration periods", f"{RADIO_SPECTRA} > Options", "Leave out the calibrations", f"{GET_SPECTRA} > Processing"),
    ("Divide by each channel's median", f"{RADIO_SPECTRA} > Options", "Divide by each channel's median", f"{GET_SPECTRA} > Processing"),
    ("Use its observing day", RADIO_SPECTRA, "Take its observing day", f"{GET_SPECTRA}, where a time has no data"),

    ("Load", BROWSER, "Look again, for newer images too", f"{SUN_IMAGES}: it loads by itself", "Ctrl+L"),
    ("From image", BROWSER, "Back to it", f"{SUN_IMAGES}, beside the time"),
    ("Start, End, Span, Step", BROWSER, "From, To, Span, Images", f"{SUN_IMAGES} > Movie"),
    ("Play", BROWSER, "Make a movie", f"{SUN_IMAGES}, under the picture", "Space"),
    ("Field of view, Radio map, Reframe, Full field", BROWSER, "Field", f"{SUN_IMAGES} > View", "G"),
    ("None, Running, Base, Base = radio time", BROWSER, "Nothing, The image before, The first image, The image at my time",
     f"{SUN_IMAGES} > Difference > Subtract"),
    ("Set base here", BROWSER, "The image shown now", f"{SUN_IMAGES} > Difference > Subtract"),
    ("Overlays: Limb, Axes", BROWSER, "Solar disk, Axes and scale bar", f"{SUN_IMAGES} > On the picture"),
    ("Overlays: Events, Radio map", BROWSER, "Active regions and flares, Field of my image", f"{SUN_IMAGES} > On the picture"),
    ("Overlay (Ctrl+click another instrument)", BROWSER, "Lay over it", f"{SUN_IMAGES} > Second instrument"),
    ("Save frame", BROWSER, "Picture…", f"{SUN_IMAGES} > Save", "Ctrl+S"),
    ("Export…", BROWSER, "Movie…, Every image as a picture…", f"{SUN_IMAGES} > Save", "Ctrl+E"),
    ("Time stamp, Overlays as shown, Apply difference", f"{BROWSER} > Export…",
     "Name and time, What is drawn on the picture, The difference that is shown", f"{SUN_IMAGES} > Save > Movie…"),
    ("Save FITS…, Science-data script (sunpy/VSO)…", f"{BROWSER} > Use in viewer", "FITS file…, Script for the science data (SunPy)…",
     f"{SUN_IMAGES} > Save"),
    ("Copy Helioviewer link", BROWSER, "Copy the link to helioviewer.org", f"{SUN_IMAGES} > Save"),
    ("Open beside the radio image", f"{BROWSER} > Use in viewer", "Beside it", f"{SUN_IMAGES}, its first line"),
    ("Open as new tab, Add as contour layer", f"{BROWSER} > Use in viewer", "In a tab of its own, As contours on my image",
     f"{SUN_IMAGES}, the arrow at Put under my image"),

    ("Full size (4096 px)", f"{BROWSER} > Use in viewer", "Full size", f"{SUN_IMAGES}, the arrow at Put under my image"),

    ("Use current view", CREATE_VIDEO, "Take it over", f"{VIDEO}, once the main window shows another picture"),
    ("Image series, Single image", f"{CREATE_VIDEO} > Input", "Video of", f"{VIDEO}, its first line: Change…"),
    ("Folder, Pattern, Sort by, Scan", f"{CREATE_VIDEO} > Input", "Folder, Files, In order of, Read again", f"{VIDEO}, its first line: Change…"),
    ("From, To, Use every … frame", f"{CREATE_VIDEO} > Frames", "Times", VIDEO),
    ("Include all frames", f"{CREATE_VIDEO} > Frames", "Take all again", f"{VIDEO} > Leave out images"),
    ("Colormap, Stretch, Gamma", f"{CREATE_VIDEO} > Display", "Colormap, Stretch, Gamma", f"{VIDEO} > Colours"),
    ("Show colorbar", f"{CREATE_VIDEO} > Display", "Colorbar", f"{VIDEO} > Around the image"),
    ("Display presets (Auto min/max, AIA 171Å preset, HMI preset)", f"{CREATE_VIDEO} > Display", "Range, Colormap", f"{VIDEO} > Colours"),
    ("Reference image", f"{CREATE_VIDEO} > Display", "By hand, Lowest value, Highest value", f"{VIDEO} > Colours (the image is the one in the preview)"),
    ("Range scaling (Fixed range, Auto per frame, Global auto)", f"{CREATE_VIDEO} > Display", "Brightness", VIDEO),
    ("Values (Min, Max), Percentiles", f"{CREATE_VIDEO} > Display", "Range", f"{VIDEO} > Colours"),
    ("Difference (Running, Base)", f"{CREATE_VIDEO} > Display", "Minus the image before, Minus the first image", f"{VIDEO} > Difference"),
    ("Coordinate system", f"{CREATE_VIDEO} > Display", "Coordinates", f"{VIDEO} > Unit and coordinates"),
    ("Show WCS coordinates in video", f"{CREATE_VIDEO} > Display", "Coordinates on the axes", f"{VIDEO} > Unit and coordinates"),
    ("Frame settings (Size, Preset)", f"{CREATE_VIDEO} > Display", "Size", VIDEO),
    ("Edit layers…, Remove all, Levels from", f"{CREATE_VIDEO} > Contours", "Add contours…, Remove all, Levels of", f"{VIDEO} > Contours"),
    ("Enable region selection, X range, Y range", f"{CREATE_VIDEO} > Region", "A part", f"{VIDEO} > Part of the image"),
    ("Quick presets (Center 25%, Center 50%, Center 75%)", f"{CREATE_VIDEO} > Region", "The middle", f"{VIDEO} > Part of the image"),
    ("Follow solar rotation", f"{CREATE_VIDEO} > Region", "Go with the Sun's rotation", f"{VIDEO} > Part of the image"),
    ("Solar disk, Beam, Coordinate grid, Style…", f"{CREATE_VIDEO} > Overlays", "Solar disk, Beam, Coordinate grid",
     f"{VIDEO} > On the picture, the settings button in their rows"),
    ("Add timestamp", f"{CREATE_VIDEO} > Overlays", "Time", f"{VIDEO} > Around the image"),
    ("Add frame number, Add filename", f"{CREATE_VIDEO} > Overlays", "Frame number, Name of the file", f"{VIDEO} > On the picture"),
    ("Main window annotations, Copy from main window", f"{CREATE_VIDEO} > Overlays", "Annotations", f"{VIDEO} > On the picture"),
    ("Plot appearance", f"{CREATE_VIDEO} > Overlays", "Labels, fonts", f"{VIDEO} > On the picture"),
    ("Line plot, Add curve", f"{CREATE_VIDEO} > Overlays", "Light curve, Add a curve", VIDEO),
    ("X axis, Y axis, Log scale", f"{CREATE_VIDEO} > Overlays > Line plot", "Along, Values, Log", f"{VIDEO} > Light curve"),
    ("Choose on preview, Show the box in the video", f"{CREATE_VIDEO} > Overlays > Line plot",
     "Choose…, Outline the box in the video", f"{VIDEO} > Light curve"),
    ("Save the values as a CSV file next to the video", f"{CREATE_VIDEO} > Overlays > Line plot",
     "Save the numbers too, as a CSV file", f"{VIDEO} > Light curve"),
    ("Output file", f"{CREATE_VIDEO} > Output", "Save as", VIDEO),
    ("Format (MP4, WebM, GIF, AVI, PNG frames), Quality", f"{CREATE_VIDEO} > Output", "Format, Quality", f"{VIDEO} > File"),
    ("Width, Height", f"{CREATE_VIDEO} > Display", "Width, Height", f"{VIDEO} > File"),
    ("Frames per second", f"{CREATE_VIDEO} > Output", "Speed", VIDEO),
    ("Performance (Use multiprocessing, CPU cores)", f"{CREATE_VIDEO} > Output", "At a time", f"{VIDEO} > File"),
    ("Render all frames", f"{CREATE_VIDEO}, under the preview", "Fetch all", f"{VIDEO}, under the picture"),
    ("Save settings…, Load settings…", CREATE_VIDEO, "Save settings…, Load settings…", f"{VIDEO} > Settings, at the bottom"),

    ("Time–distance", f"{SERIES}, its pages", "Along a line", f"{CURVES}, its pages"),
    ("Source position", f"{SERIES}, its pages", "Position of the source", f"{CURVES}, its pages"),
    ("From, To", SERIES, "From, To", f"{CURVES} > Change…"),
    ("As measured | ÷ median", SERIES, "Divided by the median", CURVES),
    ("Export figure…, Save data…", SERIES, "Save figure…, Save numbers…", f"{CURVES}, its first line", "Ctrl+S"),
    ("Whole range", SERIES, "Show all times", CURVES),
    ("Running difference", f"{SERIES} > Time–distance", "Minus the image before", f"{CURVES} > Along a line"),

    ("Host, Port, Username", OLD_SERVER, "Address, Port, User name", f"{SERVER} > New server"),
    ("SSH agent, Key file, Password", f"{OLD_SERVER} > Sign in with", "Password, Use a key instead", SERVER),
    ("Import (Hosts in ~/.ssh/config)", OLD_SERVER, "Add servers of ~/.ssh/config…", SERVER),
    ("Remember in system keyring, Save to list, Name", OLD_SERVER, "Remember it on this computer, Save this server, Name", SERVER),
    ("Saved servers, Test connection", OLD_SERVER, "Saved servers, Test connection", SERVER),
    ("Remote, Local", OLD_FILES, "This computer", f"{SERVER_FILES}, at the top"),
    ("Images only, Hidden files", OLD_FILES, "All files, Hidden files", f"{SERVER_FILES}, beside the search: What is listed"),
    ("Read header, Full header…", OLD_FILES, "All header entries…", f"{SERVER_FILES}, at the right"),
    ("Pin to Places, Recent", OLD_FILES, "Pin to Places, Recent", f"{SERVER_FILES}, at the left"),
    ("Copy path, Unpin from Places", f"{OLD_FILES}, right click", "Copy path, Unpin from Places", f"{SERVER_FILES}, right click"),
    ("Remove from Recent, Clear Recent", f"{OLD_FILES}, right click", "Remove from Recent, Clear Recent", f"{SERVER_FILES}, right click"),
    ("Connect, Rename, Duplicate, Copy ssh command, Delete…", f"{OLD_SERVER}, right click on a server",
     "Connect, Rename…, Duplicate, Copy ssh command, Delete…", f"{SERVER}, right click on a saved server"),

    ("Observation, Spectral, Beam, Image, Processing, All", "Image metadata, its tabs",
     "Observation, Spectral, Beam, Image, Processing, Header", f"{INFORMATION}, side by side"),
    ("Filter headers…, Copy to clipboard", "Image metadata", "Find a name or a value, Copy all", INFORMATION),

    ("Title, X axis, Y axis, Colorbar", f"{STYLE} > Text", "Title, X axis, Y axis, Colorbar", TITLES),
    ("Scale all", f"{STYLE} > Text", "Text size", TITLES),
    ("Axis labels, Axis ticks, Colorbar ticks", f"{STYLE} > Text", "Axis names, Axis numbers, Its numbers", f"{TITLES} > Each text by itself"),
    ("Plot background, Figure background, Text", f"{STYLE} > Style", "Behind image, Around image, Text", f"{TITLES} > Colours"),
    ("Tick marks (Direction, Length, Width), Border, Border width", f"{STYLE} > Style", "Ticks, Frame", f"{TITLES} > Ticks and frame"),
    ("Fit margins automatically, Left, Right, Top, Bottom", f"{STYLE} > Padding",
     "As much as the text needs, Left, Right, Top, Bottom", f"{TITLES} > Margins"),
    ("Horizontal gap, Vertical gap", f"{STYLE} > Padding", "Margins", f"{TITLES} (the gaps changed nothing)"),
    ("Reset to defaults", STYLE, "Reset", TITLES),

    ("Layers (Add, Duplicate, Remove)", CONTOUR_SETTINGS, "Sets of contours", ALL_OF_CONTOURS),
    ("Current image, External, Series", f"{CONTOUR_SETTINGS} > Source", "This image, Another image…", CONTOURS),
    ("Path, Folder, Pattern", f"{CONTOUR_SETTINGS} > Source", "Image, Folder, Files", ALL_OF_CONTOURS),
    ("Threshold (σ)", f"{CONTOUR_SETTINGS} > Source", "Blank where weaker than", ALL_OF_CONTOURS),
    ("Level type (Fraction, Sigma, Absolute)", f"{CONTOUR_SETTINGS} > Levels", "% of peak, × noise, Values", CONTOURS),
    ("5 levels, 3 levels, Dense", f"{CONTOUR_SETTINGS} > Levels", "Levels", CONTOURS),
    ("Colour, Style, Width", f"{CONTOUR_SETTINGS} > Appearance", "Colour, Line", ALL_OF_CONTOURS),
    ("Contour labels", f"{CONTOUR_SETTINGS} > Appearance", "Values on the lines", ALL_OF_CONTOURS),
    ("Negative contours", f"{CONTOUR_SETTINGS} > Appearance", "The same below zero", CONTOURS),
    ("Show legend, Include negative contours", CONTOUR_SETTINGS, "Shown on the picture, Those below zero too", f"{ALL_OF_CONTOURS} > Key"),
    ("Label, Font size", CONTOUR_SETTINGS, "Name, Text", f"{ALL_OF_CONTOURS} > Key"),
    ("Use default region, X min, X max, Y min, Y max", f"{CONTOUR_SETTINGS} > RMS", "The image's noise box, X, from and to, Y, from and to",
     f"{ALL_OF_CONTOURS} > Noise"),
    ("Full extent, Downsample", CONTOUR_SETTINGS, "As far as they go, Every other pixel", f"{ALL_OF_CONTOURS} > Large images"),
    ("Compute from the FITS header", "Solar disk settings > Position", "By the image, By hand", f"{DISK} > Place"),
    ("Centre X, Centre Y, Diameter", "Solar disk settings > Position", "Centre, Diameter", f"{DISK} > Place"),
    ("Colour, Line style, Line width, Opacity", "Solar disk settings > Style", "Colour, Line, Opacity", DISK),
    ("Show centre marker (+)", "Solar disk settings > Style", "Cross at its centre", DISK),
    ("Edge colour, Edge width, Fill colour, Opacity", "Beam settings", "Edge, Fill, Opacity", BEAM),
    ("Colour, Line style, Opacity", "Grid settings", "Colour, Line, Opacity", GRID),

    ("X1, X2, Y1, Y2", "RMS box settings", "Move the box…", f"{WHOLE} > Noise"),
    ("Bins, Log scale, Fit", "Region histogram", "Bars, Logarithmic counts, Compare with", f"{REGION} > Histogram > Large…"),
    ("Line, Radial", "Profile cut method", "Along a line, Through a centre", PROFILE_CARD),
    ("Flux profile, Save CSV…", "Flux profile", "Profile, Save numbers…", PROFILE_CARD),
    ("Fit result, Size (FWHM)", "Fit result", "Fitted source", REGION),
    ("Fit offset, Zero background", "Fit result", "Fitted, Zero", f"{REGION} > Fitted source > Background"),
    ("Helioviewer frames, Dynamic spectrum slices", "Manage cache", "Images of the Sun, Parts of dynamic spectra", "Edit > Storage…"),
    ("Start X, Start Y, End X, End Y, Centre, Angle, Length, Extract profile", "Profile cut coordinates, Radial profile settings",
     "Position…", PROFILE_CARD),
    ("UI scale", "Preferences", "Size of text and controls", f"{PREFERENCES} > Look"),
    ("Window system (Automatic, X11, Wayland)", "Preferences", "Window system", f"{PREFERENCES} > Advanced, on Linux"),
    ("Check for updates when SolarViewer starts", "Preferences", "Look for a new version of SolarViewer", f"{PREFERENCES} > Starting"),
    ("Clear selected", "Cache manager", "Clear, Clear all…", COMMANDS["storage"].place),
    ("Clear, Auto-scroll", "Log console", "Clear, Go to new messages", f"{MESSAGES} > ⋯"),
    ("Copy all", "Log console", "Copy all", MESSAGES),

    ("Folder, Matching", CONVERTERS, "Folder, Files named", f"{FILES}, its first line: Change…"),
    ("You'll get", CONVERTERS, "You will get", FILES),
    ("Convert to (Brightness temperature, Flux density)", "Convert units", "Unit", FILES),
    ("Convert to (FITS, CASA image)", "Convert image format", "File format", FILES),
    ("Convert to (Helioprojective, RA/Dec)", "Transform coordinates", "Coordinates", FILES),
    ("Save to, Names", CONVERTERS, "Save in, Names", FILES),
    ("Speed: Several images at once", CONVERTERS, "Images worked on at once", f"{PREFERENCES} > Work"),
    ("Show folder", CONVERTERS, "Show in folder", f"{FILES}, once it is done"),
    ("Stokes: All four", "Transform coordinates", "Stokes", FILES),
    ("One image, A folder, Matching", "Solar phase centre shift", "This image, This folder, Files named",
     f"{SUN_PLACE}, its first line: Change…"),
    ("Names, Save to, Stokes, Show folder", "Solar phase centre shift", "Names, Save in, Stokes, Show in folder", SUN_PLACE),
    ("Gaussian fit, Centre of mass, Threshold", "Solar phase centre shift > Method", "Gaussian fit, Centre of mass, Threshold",
     f"{SUN_PLACE} > Find the Sun by"),
    ("Reference", "Solar phase centre shift", "The one shown", f"{SUN_PLACE} > Find it in"),
    ("Move the Sun to the image centre", "Solar phase centre shift", "Put the Sun in the middle", SUN_PLACE),
    ("Apply shift", "Solar phase centre shift", "Move the Sun", SUN_PLACE),
))

# All that anything was called, the names of 1.3 after those of 1.4 for the same
BEFORE = (*(one for then in MOVED for one in (then, *(older for older in IN_1_3 if older.key == then.key))), *IN_WINDOWS)

# The headings that the list has them under, and what the places begin with that they had
PLACES_BEFORE = {
    **{f"The menu {menu}": (menu,) for menu in ("File", "Image", "View", "Tools", "Apps", "Download", "Help")},
    "The bars over and under the image": ("Bar over", "Bar under", "Strip over"),
    "The inspector": ("Inspector",),
    "The timeline": ("Timeline",),
    "The mouse on the image": ("Mouse on", "Right click on the image", "Right click on an annotation", "Right click on a layer"),
    "Images side by side": ("Pane", "Empty pane", "Header of a pane"),
    "The overview": ("Overview",),
    "The start page, the tabs and the window": ("Start page", "Tab strip", "Right click on a tab", "Window"),
}
SMALL_WINDOWS, FEW = "Smaller windows", 4  # those that have fewer rows are under one heading


def by_place():
    """``BEFORE`` by the places that they had: [(heading, its records), ...], what was in
    another window under the title of that; but for what is where it was, by its old name:
    "File > New tab" beside "File > New tab" tells nothing."""
    under, of_windows = {heading: [] for heading in PLACES_BEFORE}, {}
    for one in BEFORE:
        if one.stayed:
            continue
        if one.key:
            heading = next(heading for heading, begins in PLACES_BEFORE.items() if one.place.startswith(begins))
            under[heading].append(one)
        else:
            of_windows.setdefault(re.split(" > |, ", one.place)[0], []).append(one)
    under |= {title: rows for title, rows in of_windows.items() if len(rows) >= FEW}
    under[SMALL_WINDOWS] = [one for rows in of_windows.values() if len(rows) < FEW for one in rows]
    # (what was in one menu stands together, in the order of the table)
    places = {place: at for at, place in reversed(list(enumerate(one.place for one in BEFORE)))}
    return [(heading, sorted(rows, key=lambda one: places[one.place])) for heading, rows in under.items() if rows]
