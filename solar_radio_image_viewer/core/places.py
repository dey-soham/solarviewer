"""
What the main window can do, by name: where each thing is, what it is called
there, its keys, and what else somebody may look for it as.

This is the one table of it. The menus (core/menus.py) take their words and
their keys from here, the finder (core/window_commands.py) and the list of keys
(core/help.py) what they say of a command, "Where is it now?" (core/moved.py)
its new places, and every text that tells the user where something is says
``menu_path("preferences")`` and not "Edit > Preferences…": what moves, or gets
another name, does so in one line here. tests/test_documents.py holds the table
against the window itself.

It imports nothing, so that ``ui/`` and ``processing/`` can use it as well.
"""

from typing import NamedTuple

BETWEEN = " > "  # a menu and what is in it, in every text
# The menu bar, with the letters that open the menus together with Alt
MENUS = ("&File", "&Edit", "&View", "&Image", "&Measure", "&Time", "&Combine", "T&ools", "&Help")


class Command(NamedTuple):
    """``place`` is where it is, its own name last: "File > Open…" in the
    menus, "Display > Range > Min" on a page of the inspector. The first of its
    ``keys`` is the one shown beside it. ``also``: everyday words for it.
    ``first``: those that mean it before anything else, whatever has them in its
    name ("save" is Save figure… before Save session…). ``full``: what the finder
    calls it, where its name says it only under that of its menu ("FITS…")."""

    place: str
    keys: tuple = ()
    also: str = ""
    first: tuple = ()
    full: str = ""

    @property
    def name(self):
        return self.place.split(BETWEEN)[-1]


# Keys that the picture has itself (core/canvas.py, core/playback.py, ...). A
# menu shows them and does not take them: a key that two things wait for does
# nothing in Qt.
ON_THE_PICTURE = frozenset(
    ("Space", "R", "1", "+", "=", "-", "C", "D", "H", "B", "E", "L", "P", "A", "[", "]", "{", "}", "Delete", "Backspace")
)

COMMANDS = {
    # ------------------------------------------------------------------ File
    "open": Command("File > Open…", ("Ctrl+O", "Ctrl+Shift+O"),
                    "load import file folder image fits casa cube dynamic spectrum"),
    "recent files": Command("File > Open recent", (), "history last bookmark"),
    "forget recent files": Command("File > Open recent > Forget the recent files", (), "clear list history"),
    "open session": Command("File > Open session…", (), "load workspace bookmark"),
    "reopen session": Command("File > Reopen last session", (), "restore crash workspace bookmark"),
    "get data": Command("File > Get data"),
    "download images": Command("File > Get data > Download solar images…", (),
                               "fetch jsoc vso fido euv aia hmi sdo soho stereo suvi iris lasco eit mdi euvi cor1 cor2"),
    "download spectra": Command("File > Get data > Download dynamic spectra…", (),
                                "fetch radio callisto learmonth san vito palehua sagamore hill holloman rstn ovro lwa type iii bursts wind waves stereo parker solar probe orbiter rpw"),
    "solar activity": Command("File > Get data > Solar activity", (),
                              "goes x-ray xray noaa eovsa stix hek flares cme donki events active regions sunspots list catalog "
                              "kp norp yamagawa hiras orfees nda viewsolaractivity radio images pictures of a day download sundish",
                              ("goes", "radio images", "radio image", "download radio images", "images of a day", "images of the day",
                               "radio images of a day", "radio images of the day")),
    "helioviewer": Command("File > Get data > Images of the Sun (Helioviewer)", (), "browser aia sdo soho stereo jhelioviewer heliobrowser"),
    "connect": Command("File > Connect to a server…", ("Ctrl+Shift+R",), "remote ssh sftp cluster host user login password key"),
    "server": Command("File > Server", (), "remote ssh"),
    "reconnect": Command("File > Server > Connect again", (), "remote ssh lost reconnect"),
    "open from server": Command("File > Server > Open from the server…", (), "remote ssh browse folder"),
    "create there": Command("File > Server > Create a dynamic spectrum there…", (), "remote ssh make dynspec measurement set"),
    "other server": Command("File > Server > Connect to another server…", (), "remote ssh cluster host change switch"),
    "disconnect": Command("File > Server > Disconnect", (), "remote ssh"),
    "save figure": Command("File > Save figure…", ("Ctrl+S", "Ctrl+E"),
                           "export plot print picture image png pdf svg tiff paper slide publication white background snapshot",
                           ("save", "save image", "save picture", "export", "print")),
    "save image data": Command("File > Save image data"),
    "save fits": Command("File > Save image data > FITS…", ("Ctrl+Shift+F",), "export write file",
                         full="Save image data as FITS…"),
    "save casa image": Command("File > Save image data > CASA image…", (), "export write file",
                               full="Save image data as a CASA image…"),
    "save channel": Command("File > Save image data > This channel of the cube…", (), "export write file plane image data fits casa",
                            full="Save this channel of the cube…"),
    "save solar xy": Command("File > Save image data > FITS in Solar XY…", ("Ctrl+H",), "export write helioprojective hpc",
                             full="Save image data as FITS in Solar XY…"),
    "save kelvin": Command("File > Save image data > FITS in K…", (), "export write brightness temperature tb kelvin",
                           full="Save image data as FITS in K…"),
    "save part": Command("File > Save image data > The part in the region…", ("Ctrl+Shift+S",),
                         "export write crop cut out sub-image image data fits casa", full="Save the part in the region…"),
    "save region files": Command("File > Save regions", (), "export write crtf reg ds9 casa file"),
    "save regions": Command("File > Save regions > All regions…", (), "export write crtf reg ds9 casa csv excel table numbers file",
                            full="Save all regions…"),
    "save region casa": Command("File > Save regions > The selected one, for CASA…", ("Ctrl+R",), "export write crtf file",
                                full="Save the selected region for CASA…"),
    "save region ds9": Command("File > Save regions > The selected one, for DS9…", (), "export write reg file saoimage",
                               full="Save the selected region for DS9…"),
    "save video": Command("File > Save video…", (), "create export movie animation film mp4 gif avi"),
    "save session": Command("File > Save session…", (), "store workspace bookmark"),
    "read again": Command("File > Read again", (), "reload refresh file"),
    "new tab": Command("File > New tab", ("Ctrl+N",), "window second"),
    "close tab": Command("File > Close tab", ("Ctrl+W",), "remove"),
    "exit": Command("File > Exit", ("Ctrl+Q",), "quit close leave"),
    # ------------------------------------------------------------------ Edit
    "undo": Command("Edit > Undo", ("Ctrl+Z",), "back mistake restore"),
    "redo": Command("Edit > Redo", ("Ctrl+Shift+Z", "Ctrl+Y"), "again"),
    "copy picture": Command("Edit > Copy picture", ("Ctrl+C",), "clipboard image screenshot snapshot", ("copy",)),
    "copy numbers": Command("Edit > Copy numbers", (), "clipboard table values statistics flux peak excel"),
    "copy as python": Command("Edit > Copy as Python", (), "clipboard script code matplotlib astropy"),
    "copy path": Command("Edit > Copy path", (), "file name folder clipboard where is the file"),
    "paste path": Command("Edit > Paste path", ("Ctrl+V",), "clipboard open file"),
    "preferences": Command("Edit > Preferences…", ("Ctrl+,",), "settings options configure defaults",
                           ("settings", "options", "configure")),
    "storage": Command("Edit > Storage…", (),
                       "cache clear delete free disk full space memory downloads kept copies manage"),
    # ------------------------------------------------------------------ View
    "whole image": Command("View > Whole image", ("R", "Ctrl+0"), "reset view zoom fit to window home full all", ("reset",)),
    "the sun": Command("View > The Sun", (), "zoom to disk solar", ("sun",)),
    "one degree": Command("View > 1° × 1°", ("1",), "zoom degree sky"),
    "zoom in": Command("View > Zoom in", ("+", "=", "Ctrl++", "Ctrl+="), "closer larger magnify enlarge"),
    "zoom out": Command("View > Zoom out", ("-", "Ctrl+-"), "farther smaller"),
    "zoom to a box": Command("View > Zoom to a box", (), "right drag rectangle magnify"),
    "pixels one to one": Command("View > Pixels one to one", (), "zoom 1:1 actual size 100"),
    "view before": Command("View > Back to the view before", (), "zoom undo previous last", ("back",)),
    "all images": Command("View > All images", ("O",),
                          "overview thumbnails gallery grid mosaic contact sheet small pictures sort order by peak time "
                          "brightest first find the burst", ("sort", "order", "burst", "find burst", "find the burst", "brightest")),
    "timeline": Command("View > Strip under the picture", (), "timeline light curve time axis bar"),
    "ra dec": Command("View > RA/Dec", (), "frame equatorial sky j2000", full="Coordinates in RA/Dec"),
    "solar xy": Command("View > Solar XY", (), "frame helioprojective hpc x/y arcsec rotate north up convert",
                        full="Coordinates in Solar XY"),
    "inspector": Command("View > Panel at the right", ("I",), "inspector sidebar settings hide fold away more room"),
    "dark theme": Command("View > Dark theme", ("Ctrl+D",), "light mode night colours appearance"),
    "full screen": Command("View > Full screen", ("F11",), "fullscreen maximize presentation larger everything only"),
    # ----------------------------------------------------------------- Image
    "image information": Command("Image > Image information…", ("Ctrl+M",),
                                 "metadata fits header keywords wcs properties telescope instrument beam size frequency "
                                 "pixel observation date time"),
    "stokes": Command("Image > Stokes", (), "polarization polarisation product"),
    "jy/beam": Command("Image > Jy/beam", (), "unit flux density", full="Values in Jy/beam"),
    "kelvin": Command("Image > K", (), "unit brightness temperature tb kelvin", ("kelvin", "brightness temperature", "tb"),
                      "Values in K"),
    "colormap": Command("Image > Colormap", (), "colour color map palette lut"),
    "all colormaps": Command("Image > Colormap > All colormaps…", (),
                             "search colour color map palette lut looks of instruments invert inverted reverse",
                             ("colour", "colours", "color", "colors", "colormap", "colour map", "color map", "palette")),
    "aia look": Command("Image > Colormap > AIA 171 Å", ("F8",), "preset look instrument sdo euv"),
    "magnetogram look": Command("Image > Colormap > HMI magnetogram", ("F9",), "preset look instrument sdo"),
    "stretch": Command("Image > Stretch", (), "scale contrast brightness faint gamma brighter too dark"),
    "range": Command("Image > Range", (), "levels contrast brightness scale limits"),
    "full range": Command("Image > Range > Full", ("F5",),
                          "auto autoscale minimum maximum contrast colour range levels limits darker too bright"),
    "range 1-99": Command("Image > Range > 1–99%", ("F6",),
                          "percentile contrast colour range levels limits clip brighter too dark"),
    "range 0.1-99.9": Command("Image > Range > 0.1–99.9%", ("F7",), "percentile contrast colour range levels limits clip"),
    "range 5-95": Command("Image > Range > 5–95%", (), "percentile contrast colour range levels limits clip"),
    "range above 0": Command("Image > Range > 1–99.7% above 0", (), "percentile positive euv aia contrast colour range levels limits clip"),
    "range by noise": Command("Image > Range > Median ± 3 × noise", (), "sigma rms contrast colour range levels limits clip"),
    "zscale": Command("Image > Range > ZScale", (), "iraf ds9 automatic autoscale stretch contrast background"),
    "same range": Command("Image > Range > Same range for all images", (),
                          "one keep lock next images each its own brightness scale movie contrast"),
    "usual look": Command("Image > Usual look", (), "reset display default colormap stretch range"),
    "on the picture": Command("Image > On the picture", (), "overlay overlays show"),
    "beam": Command("Image > On the picture > Beam", (), "overlay remove ellipse size resolution psf"),
    "solar disk": Command("Image > On the picture > Solar disk", (), "overlay remove limb circle sun edge"),
    "solar grid": Command("Image > On the picture > Solar grid", (),
                          "overlay remove longitude latitude heliographic stonyhurst carrington sun"),
    "coordinate grid": Command("Image > On the picture > Coordinate grid", (), "overlay remove lines axes axis"),
    "contours": Command("Image > On the picture > Contours", (), "overlay remove levels lines isophotes", ("contour",)),
    "scale bar": Command("Image > On the picture > Scale bar", (), "overlay remove size arcmin compass north"),
    "title and labels": Command("Image > Title, labels and fonts…", (),
                                "plot style axis axes tick label caption bigger text font size margins colorbar",
                                ("title", "label", "labels", "font", "fonts", "axis", "axes", "colorbar")),
    "even out": Command("Image > Even out the fall-off with distance", (),
                        "radial filter nrgf fnrgf sigma corona coronagraph median flatten"),
    "subtract background": Command("Image > Even out the fall-off with distance > Subtract background", (),
                                   "f corona stray light lasco cor1 cor2 k corona"),
    # --------------------------------------------------------------- Measure
    "move": Command("Measure > Move", ("H",), "pan hand drag tool"),
    "region": Command("Measure > Region", ("B",), "rectangle box square select area draw tool"),
    "region ellipse": Command("Measure > Region, ellipse", ("E",), "circle round select area draw tool"),
    "ruler": Command("Measure > Ruler", ("L",), "distance length angle separation tool"),
    "profile": Command("Measure > Profile", ("P",), "cut slice line cross section plot tool"),
    "annotate": Command("Measure > Annotate", ("A",), "marker label mark draw shapes tool"),
    "annotate text": Command("Measure > Text", ("Ctrl+T",), "annotate label write marker"),
    "annotate arrow": Command("Measure > Arrow", ("Ctrl+Shift+A",), "annotate marker point"),
    "fit a source": Command("Measure > Fit a source", ("Ctrl+G",),
                            "2d gaussian imfit size position centroid flux source", ("fit", "gaussian")),
    "delete": Command("Measure > Delete", ("Delete", "Backspace"), "remove region annotation"),
    "delete regions": Command("Measure > Delete all regions", (), "remove clear"),
    "region names": Command("Measure > Names on the picture", (), "region label", full="Names of the regions on the picture"),
    "load regions": Command("Measure > Regions from a file…", (), "import open load crtf reg ds9 casa"),
    "noise box": Command("Measure > Where the noise is measured…", (), "rms box noise sigma move", ("sigma",)),
    # ------------------------------------------------------------------ Time
    "play": Command("Time > Play", ("Space",), "movie animate animation start stop pause blink film"),
    "previous image": Command("Time > Previous image", ("[",), "back before file step blink"),
    "next image": Command("Time > Next image", ("]",), "forward after file step blink"),
    "first image": Command("Time > First image", ("{",), "start begin file"),
    "last image": Command("Time > Last image", ("}",), "end newest latest file"),
    "higher frequency": Command("Time > Next higher frequency", ("Alt+Up",), "same time up band channel"),
    "lower frequency": Command("Time > Next lower frequency", ("Alt+Down",), "same time down band channel"),
    "previous channel": Command("Time > Previous channel", (",",), "plane cube back frequency"),
    "next channel": Command("Time > Next channel", (".",), "plane cube frequency"),
    "go to channel": Command("Time > Go to a channel…", (), "plane cube frequency number"),
    "find an image": Command("Time > Find an image…", ("Ctrl+F",), "file list playlist search time number go to jump folder"),
    "which files": Command("Time > Which files…", (), "file filter pattern only some folder"),
    "new images": Command("Time > Show new images as they are written", (), "follow the folder live watch"),
    "light curves": Command("Time > Light curves and spectra…", ("Ctrl+Shift+T",),
                            "lightcurve time series flux dynamic spectrum plot slit velocity speed source position centroid "
                            "evolution power law index straight line find the burst", ("light curve", "lightcurve")),
    # --------------------------------------------------------------- Combine
    "composite": Command("Combine > Composite…", ("C",),
                         "combine stack overlay layers superimpose superpose blend rgb multi frequency frequencies on top of put over "
                         "under together opacity transparency"),
    "this image alone": Command("Combine > This image alone", ("C",), "composite off hide"),
    "close composite": Command("Combine > Close the composite", (), "remove end layers"),
    "side by side": Command("Combine > Side by side", (), "compare split layout panels panes"),
    "one image": Command("Combine > Side by side > One image", (), "single layout pane close panes"),
    "two images": Command("Combine > Side by side > Two", (), "compare split panel pane layout link sync follow together",
                          ("compare",), "Two images side by side"),
    "three images": Command("Combine > Side by side > Three", (), "panel pane layout row", full="Three images side by side"),
    "four images": Command("Combine > Side by side > Four", (), "compare split panel pane layout grid", full="Four images side by side"),
    "six images": Command("Combine > Side by side > Six", (), "panel pane layout grid", full="Six images side by side"),
    "other images beside": Command("Combine > Side by side > With other images…", (), "open file add compare beside panel pane",
                                   full="Side by side with other images…"),
    "image itself": Command("Combine > The image itself", (), "difference off end"),
    "running difference": Command("Combine > Minus the image before", ("D",), "running difference subtract change",
                                  first=("subtract", "difference", "running difference")),
    "running over": Command("Combine > Minus the image some time before…", (), "running difference subtract seconds"),
    "base difference": Command("Combine > Minus the first image", (), "base difference subtract"),
    "base ratio": Command("Combine > Divided by the first image", (), "base ratio divide"),
    "minus this image": Command("Combine > Minus this image", (), "base difference subtract use as reference"),
    "minus another image": Command("Combine > Minus another image…", (), "base difference subtract choose reference"),
    # ----------------------------------------------------------------- Tools
    "spectrum viewer": Command("Tools > Dynamic spectrum viewer", (),
                               "dynspec type iii burst clean mask rfi flag spectrogram waterfall drift rate viewds"),
    "create spectra": Command("Tools > Dynamic spectra from Measurement Sets…", (), "create make ms dynspec spectrogram waterfall createds"),
    "calibration tables": Command("Tools > Calibration tables", (),
                                  "visualizer caltable gaintable gain bandpass selfcal spectral window bad flagged antennas viewcaltable"),
    "convert files": Command("Tools > Convert files…", (), "conversion transform batch folder many images"),
    "move the sun": Command("Tools > Move the Sun to its place…", ("Ctrl+P",),
                            "solar phase centre center shift align offset wrong position gaussian fit of mass"),
    "calculator": Command("Tools > Solar radio calculator…", (),
                          "plasma frequency density height ephemeris type iii burst drift rate brightness temperature baseline resolution "
                          "sfu solar flux units jansky gyrofrequency magnetic field p angle b0 l0 carrington rotation",
                          first=("burst speed", "speed of a burst", "speed of a type iii burst")),
    "log files": Command("Tools > Log files", (), "log viewer pipeline casa simpl viewlogs"),
    # ------------------------------------------------------------------ Help
    "first steps": Command("Help > First steps", (), "tutorial manual guide introduction learn how tour help"),
    "example": Command("Help > Try an example", (), "sample demo test data practice learn play around"),
    "find a command": Command("Help > Find a command…", ("Ctrl+K",), "command palette search help"),
    "keyboard shortcuts": Command("Help > Keyboard shortcuts", ("F1", "?"), "keys hotkeys mouse gestures manual guide help"),
    "what's new": Command("Help > What's new", (), "whats changes release notes news version"),
    "where is it now": Command("Help > Where is it now?", (), "old names 1.3 1.4 before moved renamed gone missing help"),
    "messages": Command("Help > Messages of SolarViewer", ("Ctrl+L",), "log console terminal errors output fault crash"),
    "report": Command("Help > Report a problem…", (), "bug fault crash error issue github help"),
    "updates": Command("Help > Check for updates…", (), "new version upgrade install"),
    "about": Command("Help > About SolarViewer", (), "version license licence fonts icons author credits"),
}

# Those that are choices of one thing, by what is chosen: a page's layouts, by how
# many images there is room for, and the differences, by their kind (core/difference.py)
LAYOUTS = {1: "one image", 2: "two images", 3: "three images", 4: "four images", 6: "six images"}
DIFFERENCES = {
    "": "image itself", "running": "running difference", "running over": "running over", "base": "base difference",
    "ratio": "base ratio",
}
# ... and all there are: one of them is in use, and the others are not "off"
CHOICES = frozenset((
    *LAYOUTS.values(), *DIFFERENCES.values(), "minus this image", "minus another image", "jy/beam", "kelvin", "ra dec", "solar xy",
    "full range", "range 1-99", "range 0.1-99.9", "range 5-95", "range above 0", "range by noise", "zscale",
    "move", "region", "region ellipse", "ruler", "profile", "annotate",
))
# What "Convert files" can be opened for (dialogs/convert_files.py), as the finder calls it
CONVERSIONS = {
    "unit": "Convert the units of files…", "frame": "Convert the coordinates of files…", "format": "Convert the format of files…",
}


def menu_path(name):
    """Where the command ``name`` is, as a text says it: "File > Open…"."""
    return COMMANDS[name].place


def menu_path_and_key(name):
    """The same with its key: "File > Open… (Ctrl+O)"."""
    command = COMMANDS[name]
    return f"{command.place} ({command.keys[0]})"


def window_keys(name):
    """The keys of the command ``name`` that its menu entry takes itself."""
    return [key for key in COMMANDS[name].keys if key not in ON_THE_PICTURE]
