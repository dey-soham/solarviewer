"""
Where the commands of the versions before 2.0 are now, for "Where is it now?"
(dialogs/where_is_it.py) and for the finder, which knows them by their old names
too (core/window_commands.py): all 239 of 1.4, and what 1.3 had under another
name.

tests/test_nothing_is_lost.py holds this against the lists of what 1.4 and 1.3
had, and against the window: every one of them has its place, and its keys.
"""

from typing import NamedTuple

from .places import BETWEEN, COMMANDS, CONVERSIONS

PAGE = "Page "  # what the place of something in the panel at the right begins with


class Now(NamedTuple):
    """What is no command of the menus: what it is called, where it is, and, if
    it is a control that can be pointed at itself, its attribute in the pane;
    ``keys`` that do some of it."""

    name: str
    place: str
    part: str = ""
    keys: tuple = ()


class Moved(NamedTuple):
    """``key`` is what the list of 1.4's commands calls it, ``name`` what it was
    called there, ``place`` where it was; ``now``: a command of core.places, by
    its name there, or a Now."""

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
    def there_for(self):
        """What it is there for, if it is not always there."""
        if not isinstance(self.now, Now):
            return ""
        place = self.now.place
        return next((THERE_FOR[what] for what in (self.now.part, place, place.split(BETWEEN)[0]) if what in THERE_FOR), "")


# Places that are in no menu
HEADER = "Over the picture"
STRIP = "The strip under the picture"
STATUS = "The status line"
MOUSE = "Mouse on the picture"
RIGHT = "Right click on the picture"
RIGHT_ANNOTATION = "Right click on an annotation"
CARD = "The card of the tool Annotate, over the picture"
TABS = "The tabs"
OVERVIEW = "All images (O)"
START = "The start page"
WINDOW = "The window"
PICTURE = "The picture"
POLARIZATION = "Page Display > Polarization"
COLOURS = "Page Display > Colours"
RANGE = "Page Display > Range"
ON_PICTURE = "Page Display > On the picture"
SETTINGS = f"{ON_PICTURE}, the mark in its row"
READING = "Page Display > Reading"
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
A_PANE, AN_EMPTY_PANE = "The head of a pane", "An empty pane"
RIGHT_TAB = "Right click on a tab"

# What to point at for places that begin so, a command or a part of the pane: the
# way to what is not there now, as a page that comes with several images
SHOWN_BY = {
    OVERVIEW: "all images", COMPOSITES: "composite", CONVERT: "convert files", CARD: "annotate", START: "new tab",
    PREFERENCES: "preferences", STRIP: "timeline.strip", STATUS: "window.status_line", TABS: "tabs", PANEL: "inspector",
    IMAGES: "composite", **dict.fromkeys((PANES, FOLLOW, ON_EVERY, A_PANE, AN_EMPTY_PANE), "two images"),
    RIGHT_TAB: "tabs", REGION: "draw_block",
    **dict.fromkeys((RIGHT, RIGHT_ANNOTATION, MOUSE, PICTURE, WINDOW), "canvas"),
}

# What these are there for, which are not always there: by a part, or a page
THERE_FOR = {
    "stokes_picker": MORE_STOKES, POLARIZATION: "a ratio or an angle of the polarization", REGION: "a region",
    REGIONS: "several regions",
    "timeline.strip": "the images of a folder", "Page Time": "the images of a folder",
    **dict.fromkeys((PANES, FOLLOW, ON_EVERY, A_PANE, AN_EMPTY_PANE), "several images side by side"),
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
    ("pan-keys", "Arrow keys: move the image", "Image", Now("Arrow keys: move the picture", PICTURE)),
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
    ("fast-load", "Fast load", "Inspector > Display > Image", Now("Read large images at a lower resolution", READING, "downsample_toggle")),
    ("reload", "Reload", "Inspector > Display > Image", "read again"),
    ("redraw", "Enter: redraw the image", "Image", Now("Enter: draw the picture again", PICTURE)),
    ("fullscreen", "Toggle fullscreen", "View", "full screen"),
    # ------------------------------------------------------- how it is shown
    ("colormap", "Colormap", "Bar over the image", "colormap"),
    ("colormap-search", "Search all colormaps (magnifier)", "Bar over the image", "all colormaps"),
    ("stretch", "Stretch", "Bar over the image", "stretch"),
    ("range-histogram", "Histogram with two handles", "Inspector > Display > Intensity range",
     Now("The histogram of the values", RANGE, "levels")),
    ("range-min", "Min", "Inspector > Display > Intensity range", Now("Min", RANGE, "vmin_entry")),
    ("range-max", "Max", "Inspector > Display > Intensity range", Now("Max", RANGE, "vmax_entry")),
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
     Now("Solar radii, undo, delete all", CARD)),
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
    ("play-order", "Loop, Back and forth, Once", "Timeline > …", Now("At the end: Loop, Back and forth, Once", PLAY)),
    ("play-range", "One range", "Timeline > …", "same range"),
    ("follow-folder", "Follow the folder", "Timeline > …", "new images"),
    ("time-series", "Time series…", "Tools", "light curves"),
    # --------------------------------------------- more than one image
    ("layout-one", "One image", "Bar under the image", "one image"),
    ("layout-two", "Two images side by side", "Bar under the image", "two images"),
    ("layout-four", "Up to four images in a grid", "Bar under the image", "four images"),
    ("layout-six", "Up to six images in two rows of three", "Bar under the image", "six images"),
    ("pane-add", "Add image…", "Empty pane of the page", Now("Open… or drop an image here", AN_EMPTY_PANE)),
    ("pane-choose", "Click on a pane", "Pane of the page", Now("Click on a pane", A_PANE, "frame.header")),
    ("pane-close", "Close pane", "Header of a pane", Now("Close pane", A_PANE, "frame.close_button")),
    ("pane-link", "Follow the other panes", "Header of a pane", Now("Follow the other panes", A_PANE, "frame.link_button")),
    ("sync", "How the panes follow each other (chain, A B)", "Bar under the image", Now("Follow each other on", FOLLOW)),
    ("sync-view", "Zoom & pan", "Panes follow each other on", Now("Place", FOLLOW)),
    ("sync-cursor", "Cursor crosshair", "Panes follow each other on", Now("Pointer", FOLLOW)),
    ("sync-frames", "Frame stepping", "Panes follow each other on", Now("Time", FOLLOW)),
    ("sync-range", "Intensity range", "Panes follow each other on", "same range"),
    ("sync-all", "Sync all", "Panes follow each other on", Now("Link all", FOLLOW)),
    ("apply-all", "Apply to all panes", "Inspector, under its header", Now("Apply to all panes", f"{PANEL}, over its pages")),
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
     Now("Right click", "The picture, a region, an annotation, the strip, a tab, an image of a composite")),
))

# What 1.3 called otherwise: its name there, its place, and the one of 1.4 that it became
PRESETS, OVERLAYS = "Image > Display presets", "Inspector > Display > Overlays"
IN_1_3 = tuple(Moved(key, name, place, {one.key: one.now for one in MOVED}[key]) for name, place, key in (
    ("Open file…", "Start page", "open-image"),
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
    ("Divide by radial median, Sigma from radial median, Sigma from Fourier background (FNRGF)",
     f"{PRESETS} > Radial filter", "radial-filter"),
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
    "range-keep": "It finds one range that suits all images. To keep the numbers of this one, press Enter in Min or Max first.",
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
    "zoom-1deg": "1°×1°",
    "stretch": "linear sqrt log power arcsinh histeq histogram eq. equalize zscale",
    **dict.fromkeys(("previous-file", "next-file"), "directory"),
}

# All that anything was called, the names of 1.3 after those of 1.4 for the same
BEFORE = tuple(one for then in MOVED for one in (then, *(older for older in IN_1_3 if older.key == then.key)))
