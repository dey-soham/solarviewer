"""
The tutorial (HelpMixin.show_tutorial; in no menu for now): SolarViewer
explained, one thing at a time, in a window that stays open beside the main one.

The text is data, in ``SECTIONS`` below: topics made of blocks (a paragraph,
numbered steps, a list, keys, a tip, the drawing of the main window), which the
code at the end of the file draws. To change what the tutorial says, change the
data; tests/test_tutorial.py holds it against the running program.

Inline markup in the text:

- ``**Range**``: a name the window shows, in bold
- ```Ctrl+O```: a key, drawn as a key cap
- ``%%solarviewer image.fits%%``: something to type, in the fixed font
- ``{File > Open…}``: a command in the main window's menus, in bold;
  ``{File > Open…|Ctrl+O}`` with its key (more keys after more bars)
- ``{Page Display > Range}``: a part of a page of the panel at the right, read
  as "**Range** on the page **Display**"
- ``{ds:View > Go to time…|Ctrl+G}``: a command in the menus of another window
  (``OTHER_WINDOWS`` says which)
- ``[[contours]]``, ``[[contours|lines of equal brightness]]``: a link to
  another topic, by its id, named by its title or by the words given
"""

import html
import math
import re
from collections import namedtuple
from functools import cached_property, lru_cache

from PyQt5.QtCore import QEvent, QPointF, QRectF, QSettings, QSize, Qt
from PyQt5.QtGui import QColor, QKeySequence, QLinearGradient, QPainter, QPen, QPolygonF, QRadialGradient
from PyQt5.QtWidgets import (
    QAbstractSlider,
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QShortcut,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .core.keys import GROUPS as KEY_GROUPS
from .core.keys import ON_A_CARD, native, row_of
from .core.moved import BEFORE, PAGE, Now
from .core.places import BETWEEN, COMMANDS, MENUS
from .dialogs.try_it import TryIt
from .ui.icons import as_search_field, draw_icon
from .ui.styles import (
    FONT_CAPTION,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XL,
    WEIGHT_MEDIUM,
    strong,
    text_font,
    theme_manager,
)
from .ui.tab_order import ReadingOrder
from .ui.widgets import LinkedLabel, ScrollPage, empty_note, foot_buttons, joined, key_caps, units_kept
from .ui.work_window import FOOT, _KeepsItsSize
from .utils.saved_settings import saved

# ---------------------------------------------------------------------------
# The blocks a topic is made of
# ---------------------------------------------------------------------------

Section = namedtuple("Section", "id group title blocks window also places", defaults=("main", "", ()))
Section.__doc__ = """A topic of the tutorial. ``window`` is "main" when it is
about the main window (its keys are then checked against those of the main
window), else "other". ``also``: what else it is looked for as; the everyday
words and the old names of the commands and of the parts of the pages that it
names are known by themselves (``Names``), and so are those of what is at the
``places`` given, which begin as in core/places.py or core/moved.py: "Combine >
Two", "The strip"."""

Para = namedtuple("Para", "text")
Heading = namedtuple("Heading", "text")
Tip = namedtuple("Tip", "text")
Steps = namedtuple("Steps", "items")  # numbered; items are str or Item
Bullets = namedtuple("Bullets", "items")  # items are str or Item
Item = namedtuple("Item", "text target")
Item.__doc__ = """A line with a link at its end. ``target``: a command, by its
place in the menus, which "Try it" does, or a part of a page of the panel
("Page Display > Range"), to which "Show me" points."""
Keys = namedtuple("Keys", "rows")  # of core/keys.py: a Row each, or the name of a command
Figure = namedtuple("Figure", "legend")  # of the main window: [(title, text)], numbered as in the drawing

# The windows whose menu paths the text gives as {scope:Menu > Item}, and
# the modules that build those menus (the tests look for the names there)
OTHER_WINDOWS = {
    "ds": ("Dynamic spectrum viewer", ("pipeline/spectra_menus.py", "pipeline/image_position.py")),
}

GROUPS = (
    "Getting started",
    "Images",
    "Combine images",
    "Measure and annotate",
    "Save and convert",
    "Other windows",
    "Reference",
)

# Where the last topic read is kept, to open there next time
SETTINGS = ("SolarViewer", "SolarViewer")
LAST_SECTION_KEY = "tutorial/section"


def _keys_of(title):
    """The rows of the group of keys with this ``title`` in core/keys.py."""
    return next(group.rows for group in KEY_GROUPS if group.title == title)


# ---------------------------------------------------------------------------
# What the tutorial says
# ---------------------------------------------------------------------------

_PARTS_OF_THE_WINDOW = (
    ("The menus", "All that SolarViewer can do. The field at their end finds any of it by its name (`Ctrl+K`). With "
                  "more than one image open, their [[opening|tabs]] stand before it."),
    ("Over the picture", "At the left **Open…**, and when the picture was taken, at which frequency: a click there has "
                         "all that is known of it. Then what of it is shown: the [[stokes|polarization]], the "
                         "[[coordinates|unit and the coordinates]]."),
    ("Combine and Save", "This image with others ([[composites]], [[comparing]], [[differences]]), and the picture as a "
                         "figure, a copy or a video ([[exporting]])."),
    ("The tools", "**Move**, **Region**, **Ruler**, **Profile** and **Annotate**: one of them is in the hand "
                  "([[regions]], [[measuring]], [[annotations]]). Under them **Whole image**, **The Sun**, and closer or "
                  "further away ([[navigation]])."),
    ("The picture", "With its colorbar. A file dropped on it opens; a right click says what can be done at that place."),
    ("The strip", "The images of the folder in their order, to go through and to play ([[timeline]])."),
    ("The panel", "Its page **Display** has how the picture looks ([[display]], [[on-the-picture]]), **Measure** the "
                  "numbers, **Time** the images of the folder, and **Info** what the file says. **Images** is there while "
                  "there are several in the tab. `I` puts the panel away, and brings it back."),
    ("The line at the foot", "At the left what is under the pointer, at the right what SolarViewer has just done."),
)

SECTIONS = (
    # ------------------------------------------------------------ Getting started
    Section("welcome", "Getting started", "Welcome", (
        Para("Look at images of the Sun at radio and other wavelengths, measure them, and go through a burst in time "
             "and frequency: that is what SolarViewer is for. These pages say how, one thing at a time."),
        Heading("Begin"),
        Bullets((
            Item("**First steps** shows the main things on the window itself, on a few small cards. What a card asks "
                 "for can be done at once. [[main-window]] has all its parts.", "Help > First steps"),
            Item("**Try an example** opens images of a made-up burst. Nothing has to be downloaded. The arrow beside "
                 "**Open…** then has its spectrum, too, among the files opened lately.", "Help > Try an example"),
            Item("Whatever you look for has a name: press `Ctrl+K` and type a part of it, such as contour, noise or "
                 "video.", "Help > Find a command…"),
            "Rest the pointer on a control, and it says what it is for. What is greyed says what it needs. For the rest "
            "there is [[troubleshooting]].",
        )),
        Heading("This window"),
        Bullets((
            "Type a word in the field over the list (`Ctrl+F`): the topics that have it stay, and `Enter` opens the "
            "best one.",
            "**Try it** does a step in the main window, while this one stays open. **Show me** points at the place there, "
            "and a link beside it leads back here.",
            "The keys work in the main window. Click the picture there first. [[keyboard]] has those used most.",
            "Names in **bold** are written as the window has them: {Measure > Fit a source} is an entry of the menu "
            "**Measure**, and `Ctrl+O` a key.",
            "If you know an earlier version, {Help > Where is it now?} finds a thing by its old name, and "
            "{Help > What's new} has what was not there.",
        )),
        Heading("From a terminal"),
        Bullets((
            "%%solarviewer image.fits%% opens an image, a folder of them, a dynamic spectrum or a session "
            "([[sessions]]). %%solarviewer --help%% lists what else there is.",
            "The other windows start alone, too: %%viewds%%, %%createds%%, %%viewcaltable%%, %%viewlogs%%, "
            "%%viewsolaractivity%% and %%heliobrowser%%, each with what it is to open after it, as in "
            "%%viewds spectrum.fits%%.",
        )),
    ), also="tutorial manual guide introduction help begin start first five minutes command line shell install",
        places=("The start page",)),
    Section("main-window", "Getting started", "What you see", (
        Figure(_PARTS_OF_THE_WINDOW),
        Heading("Find a command"),
        Item("{Help > Find a command…|Ctrl+K} finds the commands, what is on the pages of the panel, the settings, the "
             "colormaps, the files opened lately and the images of the folder, by any part of a name. What cannot be "
             "done now is greyed, and says why.", "Help > Find a command…"),
        Heading("As you like it"),
        Bullets((
            "{View > Dark theme|Ctrl+D} goes to the light theme, and back.",
            Item("{Edit > Preferences…|Ctrl+,} has the size of text and controls, how images open, how SolarViewer "
                 "starts, and where it saves.", "Edit > Preferences…"),
        )),
    ), also="main window menu bar top bar toolbar sidebar inspector status bar title header layout interface parts gear light theme "
            "dark mode settings options preferences exit quit", places=("The panel at the right", "File > Exit")),
    # ------------------------------------------------------------ Images
    Section("opening", "Images", "Open images", (
        Bullets((
            Item("{File > Open…|Ctrl+O} shows a folder with the time and the frequency of each image. A folder of "
                 "images opens as one: the first is on the picture, the others are in the strip under it "
                 "([[timeline]]).", "File > Open…"),
            "Or drop a file or a folder anywhere on the window. `Ctrl+V` opens the path you have copied.",
            "The arrow beside **Open…** has the files opened lately, a server ([[remote]]), downloads ([[downloads]]) "
            "and sessions ([[sessions]]).",
        )),
        Para("SolarViewer reads FITS files and CASA images, which are folders. A dynamic spectrum opens in a window of "
             "its own ([[spectrum-viewer]]). An image that does not say where on the sky it is has pixels at its axes."),
        Heading("Several at once"),
        Bullets((
            "{File > New tab|Ctrl+N} is for another image. `Ctrl+Tab` goes to the next tab; a double-click on a tab "
            "gives it a name of your own, and a middle click closes it.",
            "An image of another instrument has a tab of its own by itself. The line over it puts it **On top** of the "
            "other, **Side by side** with it, or **In place of the other**.",
        )),
        Heading("What the file says"),
        Bullets((
            Item("The page **Info** has the telescope, the time, the frequency, the beam, and where the Sun was then. "
                 "A click on a value copies it.", "Page Info > Image"),
            Item("{Image > Image information…|Ctrl+M} has every line of the header, with a search.",
                 "Image > Image information…"),
            "{File > Read again} reads the file once more, after it was written anew.",
        )),
        Tip("Large images come faster with **Read large images at a lower resolution**, under {Page Display > Resolution}. "
            "Switch it off before you measure: the values are then of the pixels read."),
    ), also="load browse file folder casa cube fits tab tabs path field drag and drop paste recent clear forget list preview image "
            "header metadata rename reload please wait cancel",
        places=("Page Info", "The tabs", "Right click on a tab", "The start page", "The window > Drop", "File > Close tab",
                "Edit > Copy path")),
    Section("timeline", "Images", "Through time", (
        Para("The images of a folder stand in the strip under the picture, in their order. The curve is the highest "
             "value of each: what flares up stands out in it."),
        Bullets((
            "`Space` plays them, and stops. A click on the strip goes to the image there. Drag along it, and they "
            "pass.",
            "`[` and `]` go to the image before and after, `{` and `}` to the first and the last. The left and right "
            "arrow keys go on by one, too, while the whole image is shown.",
            Item("{Time > Find an image…|Ctrl+F}, or a click on the time beside the strip: type a time, a number or a "
                 "part of the name.", "Time > Find an image…"),
            "{Time > Which files…} goes through a part of the folder only: a part of the names, or a pattern such as "
            "%%*-image.fits%%.",
            "{View > All images|O} shows all of them at a glance ([[overview]]).",
        )),
        Heading("Play"),
        Bullets((
            Item("{Page Time > Play} has the speed, in images a second, and what comes after the last one: **Loop**, "
                 "**Back and forth** or **Once**.", "Page Time > Play"),
            Item("Each image has a range of its own, so a burst is not drawn brighter than the quiet Sun. With **Same "
                 "range for all images** it is.", "Image > Range > Same range for all images"),
            "`Shift` and a drag along the strip mark a part to play alone. A double-click takes the mark away.",
            "Zoom, or choose other colours, while they play: they go on that way. `Esc` stops them.",
        )),
        Heading("The curve"),
        Para("Its name stands over it, and is a list: **Peak**, **Mean**, **Flux density**, **Peak brightness "
             "temperature** or **RMS**, of the whole image or of the region you have drawn ([[regions]]). To measure in "
             "the curves of several regions, see [[time-series]]."),
        Heading("Several frequencies"),
        Bullets((
            "The strip has the images of one frequency. {Time > Next higher frequency|Alt+Up} and {Time > Next lower "
            "frequency|Alt+Down} go to the same time at the next one, and so do the arrow keys up and down while the "
            "whole image is shown. The page **Time** lists them all.",
            "They can be in one folder, or each in a folder that is named for it, as FREQ_110.74MHz. For a file with "
            "several channels in it, see [[planes]].",
        )),
        Heading("While images are written"),
        Para("{Time > Show new images as they are written} adds each new image of the folder, and shows it while the "
             "last one is on the picture."),
    ), also="timeline light curve strip frequency frequencies slider animation animate step browse next previous file first last "
            "position funnel file filter file list pattern follow the folder live frames per second fps "
            "speed marked part series time axis", places=(
        "The strip", "Page Time > Curve in the strip", "Time > Previous image", "Time > Next image", "Time > First image",
        "Time > Last image")),
    Section("overview", "Images", "All images", (
        Item("{View > All images|O} shows the images of the folder as small pictures, each with its time. A "
             "double-click, or `Enter`, shows one of them, and `Esc` goes back. Type a time, and the image taken then "
             "is found.", "View > All images"),
        Bullets((
            "They stand **Earliest first**, **Brightest first** or **Largest change first**. The brightest is marked, "
            "and so is one that seems broken.",
            "**By time and frequency** has a row for each frequency and a column for each time: what drifts is a "
            "diagonal.",
            "With **Same range for all images** (page Display) their brightness can be compared. Without it each has a "
            "range of its own.",
        )),
        Heading("Go on with some of them"),
        Para("Drag over the pictures, or click with `Ctrl`, to select several. What can be done with them stands under "
             "the pictures: **Side by side**, **Composite**, **Save figure…**, **Save video…**, or **Step only through "
             "these**, which leaves out the others until you choose **All files**."),
    ), also="overview thumbnails contact sheet gallery grid mosaic small pictures sort find the burst select",
        places=("All images (O)",)),
    Section("display", "Images", "Range and colours", (
        Para("The colours go from the lowest value of the range to the highest, as the colorbar shows. A narrow range "
             "brings out what is faint, and leaves what is bright without its detail. The file stays as it is."),
        Heading("Range"),
        Bullets((
            Item("{Page Display > Range}: press **1–99%** (`F6`), which leaves out the lowest and the highest hundredth "
                 "of the pixels, **0.1–99.9%** (`F7`), or **Full** (`F5`). **More** beside them has others, such "
                 "as **5–95%** and **Median ± 3 × noise**.",
                 "Page Display > Range"),
            "Or drag an end of the bar under the histogram, or type the two values. A double-click on the histogram "
            "takes the full range.",
            Item("Each image has a range of its own by the rule that is chosen. **Same range for all images** gives them "
                 "one, so that their brightness can be compared as you go through them. To have the numbers of this image "
                 "for all of them, press `Enter` in one of the two fields first.",
                 "Image > Range > Same range for all images"),
        )),
        Heading("Colours"),
        Bullets((
            Item("{Page Display > Colours}: **Colormap** has the usual ones first. **All colormaps**, in its list, has "
                 "all there are, and **Looks of instruments** those of AIA, HMI, LASCO and others, with the range and "
                 "the stretch that go with them.", "Page Display > Colours"),
            "**Stretch** is how the values are spread over the colours. **Square root** and **Log** give more of the "
            "colours to what is faint, and **Histogram** gives each colour about as many pixels.",
            "**Gamma** goes with **Linear** and **Power**: below 1 it brings out what is faint, above 1 it subdues it.",
            "{Image > Usual look} goes back to how this kind of image opens. How the others open is chosen in "
            "{Edit > Preferences…|Ctrl+,}, on the page **Images**.",
        )),
        Heading("The corona"),
        Para("Far from the Sun the corona is too faint for one range. {Image > Even out the fall-off with distance} "
             "shows how bright a place is among those as far from the Sun. **Subtract background**, there for prepared "
             "images of LASCO and of the coronagraphs of STEREO, takes away the F corona and stray light."),
    ), also="display brightness contrast levels limits intensity range min max percentile auto autoscale autoscaling "
            "vmin vmax colour map palette stretch scale histogram eq equalization zscale square root sqrt logarithmic log scale "
            "saturated saturation preset instrument reset radial filter nrgf fnrgf auto-apply instrument presets give images "
            "of known instruments their usual look", places=("Image > Range", "Image > Colormap")),
    Section("on-the-picture", "Images", "On the picture", (
        Item("{Page Display > On the picture} has what helps to read the picture, each with a switch. The button beside a "
             "switch that is on has its settings.", "Page Display > On the picture"),
        Bullets((
            "**Beam**: the finest detail there can be.",
            "**Solar disk**: the Sun's edge, where the image's coordinates have it. If they have it wrong, its "
            "settings put it at a place **By hand**. They draw **Circles of the plasma levels**, too: how high in the "
            "corona the radiation of this frequency comes from. The numbers are in the [[calculator]].",
            "**Solar grid**: the Sun's longitudes and latitudes, counted from the meridian that faces the Earth "
            "(**Stonyhurst**), or turning with the Sun (**Carrington**).",
            "**Coordinate grid**: lines of the coordinates at the axes.",
            "**Contours**: lines of equal brightness, of this image or of another ([[contours]]).",
            "**Scale bar**: how long a solar radius or a minute of arc is, and where north and east are.",
        )),
        Item("**Title, labels and fonts…**, at the head of these, has the title, the names of the axes, the size of the "
             "text and the background of the picture.", "Image > Title, labels and fonts…"),
        Tip("What is switched on stays as you go to other images, and is in a figure you save, too ([[exporting]])."),
    ), also="overlays overlay sun grid limb ephemeris position centre newkirk saito leblanc density model fundamental harmonic "
            "heliographic compass customize plot axes ticks margins"),
    Section("stokes", "Images", "Polarization", (
        Bullets((
            "**I**, **Q**, **U** and **V** over the picture are the Stokes parameters that the image has. **I** is all "
            "of the light, **Q** and **U** its linear polarization, and **V** its circular polarization.",
            "**More** has what can be made of them: **L**, all of the linear polarization; its part of the light, "
            "**L/I**, and the circular part, **V/I**; other ratios; and **Angle**, which way the light is polarized, "
            "in degrees.",
            "An image with correlations (RR, LL, XX, YY) has those there, and the Stokes parameters that they give.",
        )),
        Heading("Where a ratio is blank"),
        Item("A ratio or an angle means nothing where the polarized light is lost in the noise. So it is blank where "
             "that light is weaker than 10 times the noise, and everywhere further than 55′ from the Sun's centre. "
             "While one is shown, {Page Display > Polarization} has both numbers, to be changed. The noise is that of "
             "the noise box ([[regions]]).",
             "Page Display > Polarization"),
    ), also="stokes parameters linear circular degree fraction threshold within lfrac vfrac pang u/v q/i u/i polarisation",
        places=("Over the picture",)),
    Section("coordinates", "Images", "Unit and coordinates", (
        Para("Two choices over the picture say how it is read. Both are ways to look at it: switching back shows it as "
             "it is on disk."),
        Bullets((
            "**Jy/beam** is the flux density for each beam, **K** the brightness temperature. The image has to say its "
            "beam and its frequency for this.",
            "**RA/Dec** is the place on the sky. **Solar XY** is the place on the Sun, in seconds of arc from the "
            "middle of its disk, with solar north up. The image has to say when it was taken, and by which telescope.",
            "Its time and its telescope say where the middle of the disk was on the sky. An image that a pipeline has "
            "centred on the Sun (SIMPL, P-AIRCARS, MeerSOLAR) has it at the pixel whose place its header gives, the "
            "reference pixel. The settings of **Solar disk** say which of the two holds for yours ([[on-the-picture]]).",
        )),
        Heading("Under the pointer"),
        Para("The line at the foot of the window has the place and the value under the pointer. A right click on the "
             "picture copies them: **Copy the value**, **Copy the place**."),
        Tip("For the exact highest value of a source draw a region round it: the page **Measure** has its **Peak**, and "
            "where that is ([[regions]])."),
    ), also="cursor pixel position readout units helioprojective hpc equatorial flux density brightness temperature tb kelvin convert view "
            "frame copy value copy coordinates",
        places=("Over the picture", "The status line")),
    Section("planes", "Images", "Cubes", (
        Para("A cube is one file with several images in it: one for each time, or one for each channel, which is a "
             "frequency."),
        Bullets((
            "The strip goes through the times of a cube. It goes through the channels, too, if the file is alone in its "
            "folder: the curve is a spectrum then.",
            "Beside other files the strip has those, and the channel stands at its right: a click on it lists them all.",
            "`,` and `.` go to the channel before and after. {Time > Go to a channel…} takes a number, a frequency "
            "(102.3 MHz), a wavelength (1400 Å) or a time (13:25:10).",
            "The page **Time** lists the channels, each with a bar for its value in the curve.",
            "`]` goes to the next file, and to the same channel in it, if it has as many.",
            "In **K** all channels are converted with the frequency and the beam of the first.",
        )),
    ), also="plane planes channel channels slice spectral axis spectrum data cube next plane previous plane",
        places=("Time > Previous channel", "Time > Next channel")),
    Section("navigation", "Images", "Look closer", (
        Para("The wheel zooms at the pointer, a drag with the tool {Measure > Move|H} moves the picture, and `R` shows all "
             "of it again."),
        Keys(_keys_of("Look closer")),
        Bullets((
            "**Whole image** and **The Sun**, at the left of the picture, do it with one click. The number under them "
            "is how close the picture is: a click on it has more ways, such as **Pixels one to one** and **Back to "
            "the view before**. A right click has **Centre here**.",
            "{View > Full screen|F11} has the picture alone, on the whole screen. Point at its foot, and the strip comes "
            "up. `Esc` brings the window back.",
        )),
    ), also="navigation zoom pan move the view reset view mouse wheel touchpad pinch interactive scroll zoom magnify",
        places=("Mouse on the picture", "The picture", "Right click on the picture", "View > Zoom to a box")),
    # ------------------------------------------------------------ Combine images
    Section("composites", "Combine images", "Composite", (
        Para("Several images in one picture, one on top of the other: a burst at every frequency, or radio over an "
             "image in the extreme ultraviolet (EUV)."),
        Steps((
            Item("Press `C`, or **Combine** over the picture. The card says what can be made of this image, and with "
                 "which others.", "Combine > Composite…"),
            "Choose a row, or `Enter` for the first one. Where a row has more than one way, the list at its right has "
            "them.",
            "`C` shows this image alone, and the composite again. {Combine > Close the composite} ends it.",
        )),
        Heading("What can be made"),
        Bullets((
            "All the frequencies of this time, each in a colour of its own, from red for the lowest to blue for the "
            "highest; or a contour of each over the image as it is.",
            "**Over an EUV image** and **Inside a coronagraph image** put a picture of the Sun under it: one that is "
            "open, or the nearest in time from Helioviewer, which is fetched then.",
            "**Before, now and after** in red, green and blue: what stayed the same is grey, what changed has a colour.",
            "**Stokes I and V**, **Three EUV channels** of one instrument, or **Choose images…** for any others.",
        )),
        Heading("The images one by one"),
        Bullets((
            Item("The page **Images** lists them: the eye hides one, a click on its colour gives it another, and the "
                 "cross takes it out. **Add an image…** puts in one more.", "Page Images > Images in this picture"),
            "{Page Images > How they are drawn}: in **Colours**, as **Contour lines**, or **Both**. Each image has its "
            "full colour at its **Own peak**, so that a weak source is seen beside a strong one. With **Highest of "
            "all** they share one scale.",
            "What you measure is of one of them, the image of the tab. A double-click on another one in the list makes "
            "it that.",
            "`[`, `]` and `Space` take the whole composite through time. An image without coordinates cannot be in one.",
        )),
    ), also="composite image combine layers layer overlay one scale colour from contours at three circles button three times rgb "
            "multi frequency superimpose key legend limb beams other folder nearest in time from helioviewer align reproject regrid"),
    Section("comparing", "Combine images", "Side by side", (
        Para("Each image in a picture of its own, all moved and zoomed together: up to six in a tab."),
        Steps((
            Item("Press `C`, and choose under **Side by side**: this time at other frequencies, **Before, now and "
                 "after**, **Pick from all images…**, or **Empty places** to drop images on.", "Combine > Side by side > With other images…"),
            "Click a picture. What stands round it, the tools and the panel, is of this one from then on.",
            "A double-click on the line over a picture shows it alone, large; again, all of them.",
        )),
        Heading("What they share"),
        Bullets((
            Item("On the page **Images** stands what they **Follow each other on**: **Place** and **Pointer** at first, "
                 "and if you like **Time**, to step and play together, and **Range**. The link in the line over a "
                 "picture lets it go its own way.", "Page Images > Follow each other on"),
            "{Page Images > On every picture} switches the axes, the colorbar, the grids and the like on or off in all "
            "of them. **Apply to all pictures**, at the head of the panel, gives them the colours of the one that is "
            "chosen, too.",
            "A region drawn in one is drawn at the same place in the others, and the page **Images** has the numbers of "
            "all of them beside each other.",
        )),
    ), also="comparing images compare layout panes pane split sync sync all link zoom & pan cursor crosshair frame stepping intensity "
            "range one two three four six images grid other frame no overlap editing",
        places=("Page Images > Images side by side", "The head of a picture", "An empty place", "Combine > Side by side > One image",
                "Combine > Side by side > Two", "Combine > Side by side > Three", "Combine > Side by side > Four",
                "Combine > Side by side > Six")),
    Section("differences", "Combine images", "Difference", (
        Para("What has changed: the image minus another one, or divided by it."),
        Bullets((
            Item("`D` takes away the image before: a running difference. Again `D`, or {Combine > The image itself}, and it is as it was. The "
                 "other ways are in the menu **Combine**, and on its card.", "Combine > Minus the image before"),
            "{Combine > Minus the image some time before…}: so many seconds, minutes or images before.",
            "{Combine > Minus the first image} and {Combine > Divided by the first image} compare all of them with one: "
            "a base difference. "
            "{Combine > Minus this image} has them compared with the one on the picture, and "
            "{Combine > Minus another image…} with any file.",
        )),
        Heading("What you see"),
        Bullets((
            "The range goes as far below zero as above it, and the middle of the colours is no change. The colours of "
            "the image come back with it.",
            "The strip and its keys go on from difference to difference. What you measure is of the difference.",
            "An image that cannot be compared, as the first one, is shown itself, and the line at the foot says why.",
            "{File > Save image data > FITS…} saves the difference that is shown.",
        )),
    ), also="running difference base difference ratio subtract divide change movement dimming the image itself use as reference"),
    # ------------------------------------------------------------ Measure and annotate
    Section("regions", "Measure and annotate", "A region and its numbers", (
        Para("Draw a box round something, and what is in it is measured."),
        Steps((
            Item("Press `B`, the tool **Region**, and drag from corner to corner. `E` draws an ellipse. With `Shift` "
                 "it is a square, or a circle.", "Measure > Region"),
            "The page **Measure** has its numbers: the **Flux density**, the **Peak** and where it is, the **Mean**, "
            "and how much the values scatter. A click on one copies it, and **Copy** takes all of them.",
            "Drag the region to move it, by a handle to change its size, and by the round one to turn it. Its numbers "
            "follow. Place and size can be typed, too, under them. Where you have zoomed in to a part of it, a drag in "
            "it moves the picture, and one at its edge the region. With the tool **Region** a drag in it draws another "
            "one there.",
            "{Measure > Delete|Delete} removes it, and `Ctrl+Z` brings it back.",
        )),
        Bullets((
            "It stays as you go to other images, and is measured on each. **Light curve** has all of them at once "
            "([[time-series]]).",
            "Draw as many as you like: a table over the numbers has them all, and {Measure > Names on the picture} writes "
            "there which is which. {Measure > Delete all regions} removes them.",
            "{File > Save regions} writes them for CASA or DS9, or their numbers as a table (CSV). {Measure > Regions "
            "from a file…} brings them back.",
            "**Histogram**, under the numbers, shows how many of the pixels have which value.",
        )),
        Heading("The whole image, and its noise"),
        Bullets((
            Item("{Page Measure > Whole image} has the numbers of all of it, with the **Noise**, and the **Dynamic "
                 "range**: the peak over the noise. The higher that is, the fainter the things one can trust.",
                 "Page Measure > Whole image"),
            Item("The noise is measured in the noise box, at first a band along the foot of the image. {Measure > Where "
                 "the noise is measured…} puts it on the picture: drag it to a part without a source. Contours and "
                 "ranges in times the noise, and the ratios of the polarization, go by it, too.",
                 "Measure > Where the noise is measured…"),
            "**What is this?** on that page says what the words mean.",
        )),
    ), also="statistics numbers rectangle ellipse box rms noise box sigma standard deviation maximum minimum sum pixels crtf reg "
            "import export regions roi snr signal to noise statistics tab names on the picture keep drawing large… rotate turn "
            "gaussian poisson", places=("Page Measure > Region", "Page Measure > Regions")),
    Section("measuring", "Measure and annotate", "Fit, distance and profile", (
        Heading("Fit a source"),
        Steps((
            "Draw a region round the source, a little larger than it ([[regions]]).",
            Item("{Measure > Fit a source|Ctrl+G} fits a 2D Gaussian to it, with CASA's imfit. Under the numbers of the "
                 "region stand its flux density, its peak, its place and its size, with their errors.",
                 "Measure > Fit a source"),
            "The size is there **As seen** and **Without the blur** of the beam. **Left over (residual)** says how "
            "much the fit does not explain. With **Background** you choose whether a constant one is fitted under the source.",
        )),
        Heading("A distance"),
        Item("`L`, the tool **Ruler**: click two places, or drag from one to the other. At the line stand how far apart "
             "they are and in which direction, from north through east; on the Sun in solar radii and megametres, "
             "too. Drag an end to change it.", "Measure > Ruler"),
        Heading("The values along a line"),
        Item("`P`, the tool **Profile**: click the two ends, or drag. A plot of the values comes up, and follows as you "
             "drag an end or go to another image. On the card, **Through a centre** has them both ways from a point.",
             "Measure > Profile"),
        Bullets((
            "**FWHM** is how wide a single peak is, **Gaussian** fits one to it, and **Width** takes the mean across so "
            "many pixels.",
            "**Keep** leaves the curve there in grey, to compare the next ones with it. **Over time…** has the same "
            "line in all images ([[speeds]]).",
        )),
        Tip("The line of the ruler and that of the profile stay on the picture. To remove one, click it and press "
            "`Delete`."),
    ), also="fitting gaussian fit profiles and the ruler line cut measure distance angle separation position angle size deconvolved "
            "background residual 2d source", places=("The card of the tool Profile",)),
    Section("time-series", "Measure and annotate", "Light curves and spectra", (
        Item("{Time > Light curves and spectra…|Ctrl+Shift+T} measures all the images of the folder: a curve for each "
             "region that you have drawn, and one for the whole image. It stays open beside the main window, and they "
             "follow each other: a click on the plot shows the image of that time.",
             "Time > Light curves and spectra…"),
        Bullets((
            "**Value** is what the curves show: **Peak**, **Mean**, **Flux density**, **Peak brightness temperature** "
            "and more. A new region has its curve at once.",
            "Drag over the plot to see a part of the time, and press `R` for all of it. **Change…**, beside what is "
            "measured, chooses the times and the frequencies.",
            "**Divided by the median** compares how much the curves change. **Logarithmic** shows what is faint beside "
            "a burst.",
            "An image that is far brighter than those before and after it is mostly broken, and sets no scale. **Show "
            "it** takes it in.",
        )),
        Heading("Several frequencies"),
        Bullets((
            "**Spectrum** has the value against the frequency, with a **Power law** through the points if you like.",
            "**Dynamic spectrum** has it as colours, over time and frequency: of the whole image, or of one region "
            "alone. Two sources seen at once then have a spectrum each. **Open in the dynamic spectrum viewer** goes "
            "on with it there.",
        )),
        Tip("**Save numbers…** writes a table (CSV), **Save figure…** the plot for a paper or a slide, and **Copy** puts "
            "the numbers on the clipboard."),
    ), "other", also="time series lightcurve curves region over time spectral index dynamic spectrum of a region regions follow the sun "
                     "along with its rotation"),
    Section("speeds", "Measure and annotate", "Speeds and places of a source", (
        Para("Two pages of [[time-series]] are for what moves through the images. Their speeds are those across the sky: "
             "what moves towards us or away is faster."),
        Heading("Along a line"),
        Steps((
            "Press **Draw a line on the picture**, and click the points of a line along the way of what moves. A "
            "double-click ends it.",
            "The map has the time across and the distance along the line upwards: what moves is a slanted streak. Drag "
            "along it, and its slope is the speed, in km/s.",
            "Drag an end of a speed, or a point of the line, to put it right.",
        )),
        Para("Under **Value**, **Minus the image before** brings out what moves. Under **Line**, **Width** takes the mean "
             "across it, for less noise."),
        Heading("Position of the source"),
        Steps((
            "Draw a region that holds all the places the source goes to.",
            "Choose under **Value** what to plot: the **Distance from Sun centre**, a coordinate, the size, or the peak. "
            "The place is the **Centroid** of the source, or the middle of a **Gaussian** fitted to it.",
            "**Straight line** gives how fast it moves, and in which direction. **Show on the picture** draws its "
            "places there, coloured by their time.",
        )),
        Tip("At low frequencies the ionosphere can displace the Sun by more than the source has moved. "
            "{Tools > Move the Sun to its place…|Ctrl+P} puts it back first ([[convert]])."),
    ), "other", also="velocity motion time distance time–distance map slit track position centroid proper movement solar x solar y"),
    Section("contours", "Measure and annotate", "Contours", (
        Para("Lines of equal brightness, of this image or of another over it."),
        Steps((
            Item("Switch on **Contours**, under {Page Display > On the picture}. The button beside the switch has their "
                 "settings.", "Page Display > On the picture"),
            "**Levels**: a click on a number takes a line in, or leaves it out. They are parts of the peak (**% of "
            "peak**), so many **× noise**, or values in the unit of the image, such as Jy/beam.",
            "**Of**: **This image**, whichever is shown, or **Another image…**, of another frequency or instrument. With "
            "**The nearest in time follows** its contours are those of the time that is shown.",
        )),
        Para("**All settings…**, under them, has up to 10 sets of contours at once, levels to be typed, lines of their "
             "own below zero, a noise box of their own, and the key: what the picture says of them."),
    ), also="contour lines isophotes levels layer layers overlay sigma negative dashed key legend contour settings"),
    Section("annotations", "Measure and annotate", "Annotate", (
        Steps((
            Item("Press `A`, the tool **Annotate**. Its card over the picture has what can be drawn: **Text**, "
                 "**Arrow**, **Box** and **Oval**, in a colour and one of three sizes.", "Measure > Annotate"),
            "For a text click where it goes, type, and press `Enter`. An arrow is dragged from its tail to its head, a "
            "box or an oval from corner to corner; with `Shift` it is a square or a circle.",
            "Drag one to move it, or its handles. Double-click a text to type it anew, and anything else for all it can "
            "be set to: its exact place, size, font and fill. `Delete` removes it.",
        )),
        Bullets((
            "**Solar radii** draws circles round the Sun.",
            "{Edit > Undo|Ctrl+Z} takes back up to 100 steps, one after the other, and {Edit > Redo|Ctrl+Shift+Z} makes "
            "them again.",
            "Annotations stay as you go to other images, and are in the figures you save.",
        )),
    ), also="annotations annotation text arrow box oval circle shape marker label draw properties edge outline duplicate",
        places=("The card of the tool Annotate", "Right click on an annotation")),
    # ------------------------------------------------------------ Save
    Section("exporting", "Save and convert", "Save", (
        Para("**Save** writes the picture as a figure, for a paper or a slide. Its arrow has the rest: copy the picture, "
             "save its data, make a video ([[videos]])."),
        Heading("A figure"),
        Bullets((
            Item("{File > Save figure…|Ctrl+S} shows the figure as it will be. Choose a **Size**: one or two columns of a "
                 "paper, a **Slide**, or the **Screen**. Its text has the size that suits it.", "File > Save figure…"),
            "**Paper** is black on white, **Dark** light on dark. PDF and SVG stay sharp at any size; PNG is a "
            "picture for a mail or a slide.",
            "**What is shown** leaves out what is not wanted, and puts in the regions. With several images in the tab, "
            "the figure has one of them, or all.",
        )),
        Heading("A copy"),
        Bullets((
            "{Edit > Copy picture|Ctrl+C} is for a mail or a slide.",
            "{Edit > Copy as Python} is a short script that draws the same figure from the file, with astropy and "
            "Matplotlib, to go on with.",
        )),
        Heading("The data"),
        Bullets((
            "{File > Save image data > FITS…|Ctrl+Shift+F} writes the image in the unit and the coordinates that are "
            "shown, with all its Stokes planes and channels. {File > Save image data > CASA image…} does it for CASA.",
            "{File > Save image data > FITS in Solar XY…|Ctrl+H} and {File > Save image data > FITS in K…} convert it.",
            "{File > Save image data > The part in the region…|Ctrl+Shift+S} is a smaller image, and {File > Save image "
            "data > This channel of the cube…} one plane of a cube.",
            "For a whole folder of images, see [[convert]].",
        )),
    ), also="exporting export print png pdf svg tiff eps resolution dpi publication paper one column two columns as on screen "
            "transparent background clipboard script subimage sub-image cutout crop helioprojective write"),
    Section("videos", "Save and convert", "Videos", (
        Para("A video shows the images of a folder one after another, drawn as the main window shows an image."),
        Steps((
            "Make the picture as you want it: its colours, its range, the part in view, and what lies on it.",
            Item("{File > Save video…} begins with the images of the folder, shown that way, or with the part of the "
                 "strip that is marked.", "File > Save video…"),
            "What most videos need is at the right: the **Times**, the part that it **Shows**, the **Brightness** "
            "(**One for all**, or **Each its own**), the **Speed**, the **Size**, and what stands **Around the image**.",
            "Press **Save video**. The name and the format, MP4 or GIF among them, are chosen under **Save as**.",
        )),
        Bullets((
            "The picture at the left is a frame as it will be written, and the slider under it goes through them.",
            "**Change…**, at the top, takes other images, **The composite** of the main window ([[composites]]), or one "
            "image with contours that change.",
            "The blocks under the settings have the rest, such as **Contours**, **Difference** and **Leave out images**.",
            "**Settings** keeps all of them in a file, and brings them back.",
        )),
    ), also="video movie film animation create video mp4 gif webm avi frames fps export quality file format range from the first frame"),
    Section("sessions", "Save and convert", "Sessions", (
        Para("A session is all that is open, as you have arranged it: the tabs, and of each image its range and colours, "
             "what lies on it, the zoom, the regions and the annotations. The images themselves stay where they are."),
        Bullets((
            Item("{File > Save session…} writes it to a small file, and {File > Open session…} opens it as it was. In "
                 "the folder of its images it can be given to others together with them.", "File > Save session…"),
            Item("SolarViewer keeps the last one by itself: {File > Reopen last session}. After a crash, the start page "
                 "offers it.", "File > Reopen last session"),
            "{Edit > Preferences…|Ctrl+,}, on the page **Starting**, has it opened at every start.",
        )),
    ), also="session workspace project svsession restore what was open reopen crash"),
    Section("convert", "Save and convert", "Convert files, move the Sun", (
        Para("Both make new files. The images themselves stay as they are."),
        Heading("Convert files"),
        Item("{Tools > Convert files…} makes new files of your images: in K or in Jy/beam, in Solar XY or in RA/Dec, each "
             "Stokes plane by itself, as FITS files or as CASA images. Several of these go in one run, for the image "
             "shown, for its folder, or for files you choose.", "Tools > Convert files…"),
        Heading("Move the Sun to its place"),
        Item("The ionosphere, or a calibration without a good position, leaves the Sun beside its place. "
             "{Tools > Move the Sun to its place…|Ctrl+P} finds it by a **Gaussian fit**, by its **Centre of mass**, or "
             "**By hand**, and says how far it is from the ring where it belongs. The new files have the coordinates "
             "put right; of a composite, **Show it in the composite** has the new one there at once.",
             "Tools > Move the Sun to its place…"),
        Bullets((
            "Of several images, **Find it in** says whether they all move as **The one shown** does, or **Each image** by "
            "itself. Choose a quiet one: a burst draws the fit away.",
            "In both windows, what **You will get** is told before anything is written. **Stop** keeps what is done.",
        )),
    ), also="tools menu batch conversion converter phase shift phase centre center solar centre refraction ionosphere brightness "
            "temperature helioprojective split stokes overwrite skip worked on at once"),
    # ------------------------------------------------------------ Other windows
    Section("downloads", "Other windows", "Get data", (
        Para("One window with two sides, **Solar images** and **Dynamic spectra**. At the right it asks what, when "
             "and where to; at the left it says what you will get, before anything is downloaded. Only to look at what "
             "there was, see [[activity]] and [[helioviewer]]."),
        Heading("Solar images"),
        Steps((
            Item("{File > Get data > Download solar images…}: with an image open, it asks for the one taken nearest to "
                 "that time.", "File > Get data > Download solar images…"),
            "Choose the instrument and its channel, and one image or a range of times (UTC). The line of time shows "
            "when the images were taken; a click on another one takes that.",
            "Press **Download**. While **Open when done** is on, the image nearest to yours opens then.",
        )),
        Heading("Dynamic spectra"),
        Item("{File > Get data > Download dynamic spectra…} has the stations on the ground and the instruments in space: "
             "around your image, for a **Whole day**, or for a **Range**. The bursts that were reported on the day are "
             "in a list; press one to have its time.", "File > Get data > Download dynamic spectra…"),
        Tip("**Save in** says where the files go, into a folder for each day. A download goes on in the background when "
            "the window is closed with `Esc`; the line at the foot of the main window shows how far it is."),
    ), "other", also="download downloading data fetch jsoc vso archive email aia hmi soho stereo suvi iris callisto rstn learmonth wind waves "
                     "ovro time range cadence prepare level 1.5"),
    Section("activity", "Other windows", "Solar activity", (
        Item("{File > Get data > Solar activity} has what the Sun did on a day: flares, radio bursts, mass ejections "
             "(CMEs), active regions and indices, from NOAA's and other archives. It opens on the day of your image. A "
             "day fetched once opens again offline.", "File > Get data > Solar activity"),
        Bullets((
            "The band has the whole day on one axis of time: the X-rays that the GOES satellites measured, and lanes of "
            "events. A click marks a time, for all pages. Drag over it to see a part of the day, and press `R` for all of "
            "it.",
            "The line over it says what was on at that time, and leads on from there: to your own image nearest to it, "
            "to Helioviewer, to the data.",
            "**Its place on your image** draws a ring where a flare or an active region was when your image was taken.",
            "A click on one of the images of the Sun there shows it large. **Put under my image** makes a "
            "[[composites|composite]] of it and yours.",
            "`Alt+Left` and `Alt+Right` go to the day before and after. **What is this?** says what the words of a page "
            "mean.",
        )),
    ), "other", also="noaa events flares flare list cme active regions sunspots goes x-ray xray indices kp f10.7 context images callisto radio "
                     "spectra day calendar swpc"),
    Section("helioviewer", "Other windows", "Images of the Sun (Helioviewer)", (
        Item("Helioviewer has what SDO, SOHO, STEREO and others saw, from 1991 to today. {File > Get data > Images of the "
             "Sun (Helioviewer)} begins at the time of your image, with the picture nearest to it. Its line at the top "
             "says how far the two are apart.", "File > Get data > Images of the Sun (Helioviewer)"),
        Bullets((
            "Choose another instrument in the list at the left, and go through time with `[` and `]`.",
            "**Put under my image** makes a [[composites|composite]] of the two in the main window, and **Beside it** "
            "shows them side by side.",
            "`G` draws a box round a part to look at, and `D` subtracts another image.",
            "**Make a movie** fetches the pictures round that time, and plays them.",
            "**Save** writes the picture; its arrow has the movie, the FITS file and more.",
        )),
    ), "other", also="helioviewer browser jhelioviewer jpeg2000 aia hmi lasco euvi sdo soho stereo context second instrument field hek"),
    Section("remote", "Other windows", "Images on a server", (
        Para("Images on another computer open over SSH as if they were here. Only what you look at is copied, and kept."),
        Steps((
            Item("{File > Connect to a server…|Ctrl+Shift+R}: type the **Address**, your **User name** there and your "
                 "**Password**, as for ssh. **Use a key instead** signs in with a key. The address can be a name of your "
                 "%%~/.ssh/config%%.", "File > Connect to a server…"),
            "The first time you are asked whether it is the right computer: compare the key it shows with the one that "
            "its administrators give.",
            "A window like that of **Open…** then has its files. Open an image, or a folder of them, and go through "
            "them as always.",
        )),
        Bullets((
            "The name of the server is at the foot of the window while you are connected. A click on it has what can be "
            "done there, **Disconnect** too.",
            "**Remember it on this computer** keeps the password, or the passphrase of a key, in the keyring of your "
            "system.",
            "If the connection is lost, SolarViewer connects again by itself, and says so over the image.",
            "{Edit > Storage…} says how much was copied, and clears it.",
        )),
    ), also="remote ssh sftp cluster server saved servers gateway jump host port user login sign in password private key two factor code "
            "cache reconnect disconnect", places=("File > Server",)),
    Section("spectrum-viewer", "Other windows", "Dynamic spectrum viewer", (
        Para("A dynamic spectrum shows how bright the Sun is at each radio frequency over time. Bursts are the bright "
             "streaks in it. Open one like an image, and it has a window of its own, with menus of its own: those named "
             "here are that window's. From your own observation you [[create-spectra|make one]]."),
        Heading("Look at it"),
        Bullets((
            Item("The wheel zooms at the pointer, over an axis along that axis alone. `R` shows all of it again.",
                 "Tools > Dynamic spectrum viewer"),
            "The strip under it is the whole file. Drag on it to go along. {ds:View > Go to time…|Ctrl+G} takes a time.",
            "A line stands at the time of the image in the main window. Drag it, and the images pass.",
        )),
        Heading("Take interference out"),
        Bullets((
            "**Remove interference and background** takes out transmitters on the ground, and the steady background of "
            "each channel, from **Gentle** to **Strong**. The steep front of a burst is left in.",
            "With the tool **Mask** (`M`) drag a box over what to hide. With **Keep** (`K`) drag one over what is no "
            "interference, such as a burst.",
            "{ds:Clean > Compare with the original|Ctrl+Shift+C} has both side by side, and "
            "{ds:Clean > Revert to the original} takes all of it back.",
        )),
        Heading("Measure, and go on"),
        Bullets((
            "**Drift** (`D`): draw a line along a burst, or click its two ends, for its drift rate, the heights in the "
            "corona, and the speed of its source.",
            "**Profile** (`P`): a click has the light curve of that frequency, and the spectrum of that time.",
            "A click holds a time. The foot of the panel opens what else there is of it: your own **Image**, **Solar "
            "activity** and **Images of the Sun**.",
            "{ds:File > Save cleaned FITS…|Ctrl+S} writes the spectrum, {ds:File > Save figure…|Ctrl+E} a figure.",
        )),
    ), "other", also="dynamic spectra dynspec type iii type ii burst rfi flag clean mask background subtraction average averaging drift "
                     "rate wind waves learmonth whole file pages time range image position follow the image"),
    Section("create-spectra", "Other windows", "Make a dynamic spectrum", (
        Para("A Measurement Set holds what a radio telescope has measured, before images are made of it. Its dynamic "
             "spectrum shows when there was a burst, and at which frequencies."),
        Steps((
            Item("{Tools > Dynamic spectra from Measurement Sets…}: under **Run on** choose where the data is, **This "
                 "computer** or a **Server**.", "Tools > Dynamic spectra from Measurement Sets…"),
            "Choose the **Data**: a Measurement Set, or a folder of them. The window reads what it holds, and says what "
            "you will get and about how long it takes.",
            "**Time bin** and **Frequency bin** are the steps of the spectrum, and **Baselines** the pairs of stations "
            "that count. The rest is right for most data.",
            "Press **Create dynamic spectrum**. When it is done, **Open it** shows it in the "
            "[[spectrum-viewer|viewer]].",
        )),
        Tip("A job on a server goes on when the window is closed. The next time, the window says how it stands. How good "
            "the calibration is, its tables show ([[calibration-logs]])."),
    ), "other", also="making dynamic spectra create dynamic spectrum ms visibilities casa casacore subband uv range slurm cluster container cpus "
                     "autocorrelations correlation"),
    Section("calibration-logs", "Other windows", "Calibration tables and logs", (
        Heading("Calibration tables"),
        Para("A calibration table holds the gains with which CASA corrects each antenna: how much too strong or weak it "
             "is, and how far its phase is off."),
        Item("{Tools > Calibration tables} shows them. Open the folder of a table, or drop it on the window. It needs the "
             "package python-casacore.", "Tools > Calibration tables"),
        Bullets((
            "**Amplitude**, **Phase** or **Both** (`T`, `B`), **Over frequency**, **Over time**, **By antenna**, or as a "
            "**Waterfall** (`1` to `4`).",
            "`[` and `]` turn the pages of the antennas, and `Ctrl+F` finds one by its name.",
            "With **One scale for all** every antenna has the same scale: one that is unlike the others is seen at once.",
            "The plots zoom and move as the images do.",
        )),
        Heading("Log files"),
        Para("A log is what a program wrote while it worked: what it did, when, and what went wrong."),
        Item("{Tools > Log files} shows one as a table, and follows it while it is written: that of CASA, of the SIMPL "
             "pipeline, of SolarViewer, or any other text.", "Tools > Log files"),
        Bullets((
            "Type to search. **Errors** and **Warnings** keep those lines, and `Ctrl+.` goes to the next error.",
            "`Esc` shows all lines again; the one that is selected stays in view.",
        )),
    ), "other", also="calibration tables and logs caltable visualizer gaintable bandpass gaincal kcross crossphase flagged log viewer pipeline "
                     "traceback debug"),
    Section("calculator", "Other windows", "Solar radio calculator", (
        Item("{Tools > Solar radio calculator…} has the small sums of solar radio astronomy on one page: from a frequency to "
             "the density and the height in the corona, from the drift of a burst to its speed, from Jy/beam to K, and the "
             "Sun's distance and size on a day.", "Tools > Solar radio calculator…"),
        Bullets((
            "The frequency, the beam and the time of the image on the picture stand in it, marked **Of the open image**. "
            "They change as you go through the images.",
            "Type another value, and those that follow from it change with it. The line under it then says what the image "
            "has. A click on that line takes it back.",
            "Point at a value: the mark that comes up in its field copies it, with its unit.",
        )),
    ), also="calculator plasma frequency density height newkirk drift rate speed gyrofrequency magnetic field ephemeris distance size "
            "radius resolution baseline sfu solar flux units jansky kelvin"),
    # ------------------------------------------------------------ Reference
    Section("keyboard", "Reference", "Keys and mouse", (
        Item("The few that are used most. {Help > Keyboard shortcuts|F1} has every one of them, and finds one by its key "
             "or by what it does. In another window `F1` has the keys of that window.", "Help > Keyboard shortcuts"),
        Keys(ON_A_CARD),
        Para("What the mouse does on the picture is in [[navigation]]."),
    ), also="keyboard and mouse keyboard shortcuts hotkeys key gestures double-click middle-click",
        places=("The window > Esc",)),
    Section("troubleshooting", "Reference", "When something does not work", (
        Bullets((
            "**The keys do nothing.** The keyboard is in a text field, or in another window: click the picture, or press "
            "`Esc`.",
            "**A command is greyed.** Rest the pointer on it, or find it with `Ctrl+K`: it says what it needs.",
            "**A file is not in the window of Open.** It lists images and spectra. The button beside **Filter by name** "
            "has **All files**.",
            "**An image has pixels at its axes, or a CASA image does not open.** It does not say where on the sky it is, or "
            "CASA is not there: a message says how to install it. The package that is missing is named in other places, "
            "too, such as python-casacore, paramiko for servers, and keyring for passwords.",
            "**The start takes long.** Once a day CASA looks for newer tables as it starts. **Let CASA look for newer "
            "data** in {Edit > Preferences…|Ctrl+,}, on the page **Starting**, turns that off.",
            Item("**The disk is full.** {Edit > Storage…} says how much SolarViewer keeps to have it at once the next "
                 "time, and clears it.", "Edit > Storage…"),
            Item("**The text is too small, or blurred.** {Edit > Preferences…|Ctrl+,} has the **Size of text and "
                 "controls** and, on Linux, the **Window system**: Wayland is sharper on a scaled screen.",
                 "Edit > Preferences…"),
            Item("**What has happened?** {Help > Messages of SolarViewer|Ctrl+L} has all that it said.",
                 "Help > Messages of SolarViewer"),
            Item("**Something is wrong with SolarViewer?** {Help > Report a problem…} takes what you have to say of it, and "
                 "adds the version and the latest messages. Look through them, as they may name your files. **Copy and "
                 "open GitHub** then opens the page to paste it into: SolarViewer sends nothing by itself.",
                 "Help > Report a problem…"),
            "**It has crashed?** The next start offers what was open. The crash report is in "
            "%%~/.solarviewer/crash_reports%%.",
            "**Is there a newer version?** {Help > Check for updates…} says so, and can install it. "
            "{Help > About SolarViewer} says which one this is.",
        )),
    ), also="troubleshooting problem error trouble broken cannot open nothing happens crash report bug slow startup missing package "
            "memory disk space cache wayland x11 scale update version log terminal solarviewer.log"),
)

# ---------------------------------------------------------------------------
# The markup
# ---------------------------------------------------------------------------

_MARKUP = re.compile(
    r"\*\*(?P<bold>.+?)\*\*"
    r"|`(?P<key>[^`]+)`"
    r"|%%(?P<code>.+?)%%"
    rf"|\{{{PAGE}(?P<page>[^{{}}|]+)\}}"
    r"|\{(?:(?P<scope>[a-z]+):)?(?P<menu>[^{}|]+?)(?:\|(?P<keys>[^{}]+))?\}"
    r"|\[\[(?P<link>[a-z0-9-]+)(?:\|(?P<label>[^\]]+))?\]\]"
)


def section_by_id(section_id):
    return next((s for s in SECTIONS if s.id == section_id), None)


def menu_refs(text):
    """The menu paths in ``text``: [(scope or None, "File > Open…", (keys, ...))]."""
    refs = []
    for match in _MARKUP.finditer(text):
        if match.group("menu"):
            keys = tuple(k.strip() for k in (match.group("keys") or "").split("|") if k.strip())
            refs.append((match.group("scope"), match.group("menu").strip(), keys))
    return refs


def page_refs(text):
    """The parts of pages in ``text``: ["Page Display > Range"]."""
    return [PAGE + match.group("page") for match in _MARKUP.finditer(text) if match.group("page")]


def key_tokens(text):
    """The keys written as `key` in ``text``."""
    return [match.group("key") for match in _MARKUP.finditer(text) if match.group("key")]


def links(text):
    """The ids of the topics that ``text`` links to."""
    return [match.group("link") for match in _MARKUP.finditer(text) if match.group("link")]


def _link_label(match):
    if match.group("label"):
        return match.group("label")
    target = section_by_id(match.group("link"))
    return target.title if target is not None else match.group("link")


def _on_page(place, write=str):
    """How "Display > Range", a part of a page, is said; ``write`` makes a name bold."""
    page, _, part = place.partition(BETWEEN)
    return f"{write(part)} on the page {write(page)}"


def plain(text):
    """``text`` without its markup, as read."""

    def word(match):
        if match.group("menu"):
            keys = match.group("keys")
            return match.group("menu") + (f" ({', '.join(keys.split('|'))})" if keys else "")
        if match.group("page"):
            return _on_page(match.group("page"))
        if match.group("link"):
            return _link_label(match)
        return next(g for g in (match.group("bold"), match.group("key"), match.group("code")) if g)

    return _MARKUP.sub(word, text)


def key_html(key, palette):
    """``key`` drawn as a key cap, in rich text (a QLabel's rich text has no
    borders, so the cap is a filled box)."""
    text = html.escape(native(key)).replace(" ", "&nbsp;")
    return (
        f'<span style="font-weight:{WEIGHT_MEDIUM}; background-color:{palette["fill"]}; '
        f'color:{palette["text"]};">&nbsp;{text}&nbsp;</span>'
    )


def _plain(text):
    """Plain ``text`` as rich text: no line ends after a slash ("Jy/beam",
    "RA/Dec"), or between a number and its unit."""
    return joined(html.escape(units_kept(text), quote=False), "/")


def _name(text):
    """The name ``text`` as rich text, in the weight of names. A line can end at its
    spaces, but not at a hyphen, a slash or a dash ("1–99%")."""
    return strong(joined(html.escape(text, quote=False)))


def to_html(text, palette):
    """``text`` with its markup as rich text in ``palette``'s colours."""
    parts = []
    last = 0
    for match in _MARKUP.finditer(text):
        parts.append(_plain(text[last:match.start()]))
        last = match.end()
        if match.group("bold"):
            parts.append(_name(match.group("bold")))
        elif match.group("key"):
            parts.append(key_html(match.group("key"), palette))
        elif match.group("code"):
            parts.append(
                f'<span style="font-family:monospace; color:{palette["text"]};">'
                f"{joined(html.escape(match.group('code'), quote=False)).replace(' ', '&nbsp;')}"
                "</span>"
            )
        elif match.group("page"):
            parts.append(_on_page(match.group("page"), _name))
        elif match.group("menu"):
            names = [
                # (a long one breaks at its spaces, for the smallest window to have room for it)
                joined(html.escape(name, quote=False)).replace(" ", " " if len(name) > 18 else "&nbsp;")
                for name in map(str.strip, match.group("menu").split(BETWEEN.strip()))
            ]
            parts.append(strong("&nbsp;&gt; ".join(names)))
            if match.group("keys"):
                caps = " or ".join(key_html(key.strip(), palette) for key in match.group("keys").split("|"))
                parts.append(f" ({caps})")
        else:
            parts.append(
                f'<a href="section:{match.group("link")}">'
                f'<span style="color:{palette["accent_text"]}; text-decoration:underline;">'
                f"{html.escape(_link_label(match))}</span></a>"
            )
    parts.append(_plain(text[last:]))
    return "".join(parts)


def _item(item):
    """The text and the target of a line of a list, which is a str or an Item."""
    return item if isinstance(item, Item) else (item, None)


def block_texts(block):
    """Every piece of marked-up text in ``block``."""
    if isinstance(block, (Para, Heading, Tip, Item)):
        return [block.text]
    if isinstance(block, (Steps, Bullets)):
        return [_item(item)[0] for item in block.items]
    if isinstance(block, Keys):
        return [row_of(row).text for row in block.rows]
    if isinstance(block, Figure):
        return [f"{title}: {text}" for title, text in block.legend]
    return []


def targets(section):
    """Where the links of ``section`` go: commands by their places in the menus,
    parts of the pages of the panel."""
    items = [item for block in section.blocks for item in ([block] if isinstance(block, Item) else getattr(block, "items", ()))]
    return [target for _text, target in map(_item, items) if target is not None]


def section_text(section):
    """All the words of ``section``, plain, for the search."""
    words = [section.title, section.group]
    for block in section.blocks:
        words += [plain(text) for text in block_texts(block)]
        if isinstance(block, Keys):
            words += [" ".join(row_of(row).keys) for row in block.rows]
    return "\n".join(words)


class Names:
    """What a topic names, for the search: the ``commands`` of core/places.py that
    it writes of, with those of a menu it names; those that its links do
    (``done``); the names in ``bold``; the ``places`` it is about, and the
    ``windows``, each by the command that opens it."""

    def __init__(self, section):
        texts = [text for block in section.blocks for text in block_texts(block)]
        linked = targets(section)
        there = {path for text in texts for scope, path, _keys in menu_refs(text) if scope is None}
        there.update(section.places, linked)
        inside = tuple(f"{place}{BETWEEN}" for place in there)
        named = {name for name, command in COMMANDS.items() if command.place in there or command.place.startswith(inside)}
        self.bold = {bare(match.group("bold")) for text in texts for match in _MARKUP.finditer(text) if match.group("bold")}
        self.done = {name for name in named if COMMANDS[name].place in linked}
        self.windows = self.done | {name for name in named if COMMANDS[name].place.startswith(section.places)}
        self.commands = named | {name for name, command in COMMANDS.items() if bare(command.name) in self.bold}
        self.places = (
            *section.places, *(place for text in texts for place in page_refs(text)),
            *(target for target in linked if target.startswith(PAGE)),
            *(COMMANDS[name].place for name in named - {"preferences"}),  # (which has some of everything)
        )

    def moved(self, commands):
        """What core/moved.py has of these ``commands``, of its places, its windows and its names."""
        return [
            one for one in BEFORE if bare(one.new_name) in self.bold or one.window in self.windows or (
                f"{one.now.place}{BETWEEN}{one.now.name}".startswith(self.places) if isinstance(one.now, Now) else one.now in commands
            )
        ]

    def all(self):
        """The names themselves, those of now and those of before, with what stands behind
        each: 3 what a link of the topic does, 2 another thing it writes of, 1 a name
        that it has in bold, or that stood in a window it is about."""
        names = dict.fromkeys(self.bold, 1)
        for one in self.moved(self.commands):
            for name in (bare(one.name), bare(one.new_name)):
                names[name] = max(names.get(name, 0), 1 if one.window else 2)
        for weight, commands in ((2, self.commands), (3, self.done)):
            for name in commands:
                called = COMMANDS[name].name, COMMANDS[name].full, *(one.name for one in BEFORE if one.now == name)
                names.update(dict.fromkeys(map(bare, called), weight))
        names.pop("", None)
        return names


@lru_cache(maxsize=2048)  # (a few hundred names are compared with those of every topic)
def bare(text):
    """What is typed or named, to be compared: "Time series…" is "time series"."""
    return " ".join(typed(text))


def typed(text):
    """The words of ``text`` in lower case, without the marks round them. (A mark
    alone may be a key.)"""
    words = text.lower().replace("…", " ").replace("|", " ").split()
    return [word.strip("(),.:;\"") or word for word in words]


def said_otherwise(section, names):
    """What else one may look for ``section``, with its Names, as: its ``also``, the
    everyday words that core/places.py has for the commands it names, those of its
    rows of keys, and what all of these were called before 2.0."""
    rows = [row for block in section.blocks if isinstance(block, Keys) for row in block.rows]
    named = names.commands | {row for row in rows if isinstance(row, str)}
    words = [section.also, *(COMMANDS[name].also for name in named), *(row_of(row).more for row in rows)]
    for one in names.moved(named):
        words += [one.name, one.new_name]
    return "\n".join(words)


# ---------------------------------------------------------------------------
# The main window, drawn
# ---------------------------------------------------------------------------


class _Plan:
    """Draws on a plan of the window, ``scale`` screen pixels to one of it, in the
    theme's colours, which are named as in ui/styles.py."""

    SMALLEST = 7.5  # px on the screen: words that would be smaller are left out...
    KEPT = 8.5  # ...but the names of the parts are never smaller than this, where there is room for them

    def __init__(self, painter, scale):
        self._painter, self._scale = painter, scale

    def ink(self, name):
        return QColor(theme_manager.palette[name])

    def box(self, x, y, width, height, fill=None, line=None, radius=0):
        self._painter.setPen(QPen(self.ink(line), 1.2) if line else Qt.NoPen)
        self._painter.setBrush(self.ink(fill) if isinstance(fill, str) else fill or Qt.NoBrush)
        self._painter.drawRoundedRect(QRectF(x, y, width, height), radius, radius)

    def line(self, x1, y1, x2, y2, ink="line", width=1.2):
        self._painter.setPen(QPen(self.ink(ink), width))
        self._painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    def icon(self, name, x, y, size=18, ink="text_2"):
        """The icon ``name``, its middle at (x, y)."""
        draw_icon(self._painter, name, QRectF(x - size / 2, y - size / 2, size, size), theme_manager.palette[ink])

    def words(self, x, y, text, ink="text", size=15, weight="regular", at="left", kept=False, room=math.inf):
        """``text``, its middle at the height y, beginning at x, ending there
        (``at`` "right") or with its middle there. Returns where it ends: x if it
        takes more than ``room``, and is left out."""
        if kept:
            size = max(size, self.KEPT / self._scale)
        font = text_font(FONT_CAPTION, weight)
        font.setPixelSize(max(1, round(size)))
        self._painter.setFont(font)
        width = self._painter.fontMetrics().horizontalAdvance(text)
        if width > room:
            return x
        left = x - {"left": 0, "middle": width / 2, "right": width}[at]
        if size * self._scale >= self.SMALLEST:
            self._painter.setPen(self.ink(ink))
            self._painter.drawText(QRectF(left, y - size, width + 2, 2 * size), Qt.AlignVCenter | Qt.AlignLeft, text)
        return left + width

    def segments(self, x, y, height, words, on):
        """A choice of ``words``, each (what it says, its width), the one at ``on`` chosen."""
        self.box(x, y, sum(width for _word, width in words), height, "fill", radius=6)
        for index, (word, width) in enumerate(words):
            if index == on:
                self.box(x + 2, y + 2, width - 4, height - 4, "thumb", radius=5)
            self.words(x + width / 2, y + height / 2, word, "text" if index == on else "text_2", 13, at="middle")
            x += width

    def switch(self, x, y, on):
        """A switch, its right end at x."""
        self.box(x - 28, y - 8, 28, 16, "accent" if on else "edge", radius=8)
        self.box(x - 14 if on else x - 26, y - 6, 12, 12, "knob", radius=6)

    def curve(self, points, ink="text_2", width=1.6):
        self._painter.setPen(QPen(self.ink(ink), width))
        self._painter.setBrush(Qt.NoBrush)
        self._painter.drawPolyline(QPolygonF([QPointF(*point) for point in points]))


class MainWindowFigure(QWidget):
    """A drawing of the main window in the colours of the theme, its parts
    numbered as ``_PARTS_OF_THE_WINDOW``, on a plan that is as wide as there is
    room. The numbers keep their size, and so do the names of the parts, for the
    drawing to be read when it is small."""

    PLAN = QSize(1000, 600)
    NUMBER, SMALL_NUMBER = 11, 9  # px on the screen, the radius of its disc; in a small drawing
    SMALL = 520  # px, the width of one
    LEAST = 320  # px, the narrowest that it can be read
    MENUS, HEAD, FOOT = 34, 88, 570  # where the menus and the head end, and the line at the foot begins
    RAIL, PANEL, STRIP = 82, 750, 500  # where the tools end, the panel begins, and the strip

    def __init__(self, parent=None):
        super().__init__(parent)
        sizing = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        sizing.setHeightForWidth(True)
        self.setSizePolicy(sizing)
        self.setMinimumWidth(self.LEAST)
        self.setAccessibleName("The main window, its parts numbered")
        self._marks = []  # where the numbers stand in it, as drawn last

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return round(width * self.PLAN.height() / self.PLAN.width())

    def sizeHint(self):
        return QSize(PAGE_WIDTH, self.heightForWidth(PAGE_WIDTH))

    def minimumSizeHint(self):
        return QSize(self.LEAST, self.heightForWidth(self.LEAST))

    def paintEvent(self, event):
        scale = min(self.width() / self.PLAN.width(), self.height() / self.PLAN.height())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.save()
        painter.scale(scale, scale)
        plan = _Plan(painter, scale)
        plan.box(1, 1, 998, 598, "window", "edge", 8)
        radius = self.SMALL_NUMBER if self.width() < self.SMALL else self.NUMBER
        room = (radius + 5) / scale
        self._draw_menus(plan, 2 * room)
        after_title, before_combine = self._draw_head(plan)
        self._draw_tools(plan)
        self._draw_picture(plan, painter)
        self._draw_strip(plan)
        self._draw_panel(plan)
        plan.line(1, self.FOOT, 999, self.FOOT)
        plan.words(14, 585, "Solar X 412″   Solar Y −288″   1,240 Jy/beam", "text_3", 12)
        plan.words(986, 585, "59 images opened", "text_3", 12, at="right")
        painter.restore()
        marks = (
            (room, self.MENUS / 2),
            (after_title + room, 61),
            (before_combine - room, 61),
            (self.RAIL, 122),
            (self.RAIL + 96, 128),
            (self.RAIL + 72, self.STRIP),
            (self.PANEL - 6, 150),
            ((self.RAIL + self.PANEL) / 2, 585),
        )
        self._marks = [  # (inside the drawing, whatever its size)
            (min(max(x * scale, radius + 1), self.width() - radius - 1),
             min(max(y * scale, radius + 1), self.height() - radius - 1)) for x, y in marks
        ]
        self._draw_numbers(painter, radius)
        painter.end()

    def _draw_menus(self, plan, x):
        """The menus, the first one at x, and the field at their end."""
        for title in MENUS:
            x = plan.words(x, 18, title.replace("&", ""), size=14, kept=True) + 20
        if x < 804:
            plan.box(804, 6, 184, 23, "fill", radius=6)
            plan.icon("search", 818, 17.5, 14)
            plan.words(830, 18, "Find a command", "text_2", 13)
            plan.words(980, 18, "Ctrl+K", "text_3", 12, at="right")

    def _draw_head(self, plan):
        """What stands over the picture. Returns where its words end (in a small
        drawing there are none), and where Combine begins."""
        middle = 61
        plan.box(12, 45, 88, 32, "fill", radius=6)
        plan.icon("folder-open", 28, middle)
        plan.words(42, middle, "Open…", size=14, weight="medium", kept=True, room=56)
        plan.words(114, 53, "13:26:41 UTC · 110.74 MHz", size=14, weight="medium")
        plan.words(114, 70, "10 March 2023 · image 21 of 59", "text_3", 12)
        plan.words(342, middle, "Stokes I", "text_2", 13)
        plan.segments(404, 46, 30, (("Jy/beam", 72), ("K", 36)), 0)
        plan.segments(522, 46, 30, (("RA/Dec", 72), ("Solar XY", 78)), 1)
        plan.icon("combine", 798, middle)
        plan.words(812, middle, "Combine", size=14, kept=True, room=70)
        plan.box(888, 45, 72, 32, "fill", radius=6)
        plan.icon("save", 904, middle)
        plan.words(918, middle, "Save", size=14, weight="medium", kept=True, room=40)
        plan.icon("panel-right", 978, middle)
        plan.line(1, self.HEAD, 999, self.HEAD)
        return 672 if self.width() >= self.SMALL else 100, 788

    def _draw_tools(self, plan):
        plan.line(self.RAIL, self.HEAD, self.RAIL, self.FOOT)
        top = self.HEAD + 6
        for index, (icon, name) in enumerate((
            ("hand", "Move"), ("region", "Region"), ("ruler", "Ruler"), ("profile", "Profile"), ("pencil", "Annotate"),
            ("maximize", "Whole image"), ("sun", "The Sun"),
        )):
            y = top + 58 * index + (10 if index > 4 else 0)
            if index == 0:
                plan.box(5, y, self.RAIL - 10, 52, "accent_soft", radius=6)
            if index == 5:
                plan.line(8, y - 5, self.RAIL - 8, y - 5)
            ink = "accent_text" if index == 0 else "text_2"
            plan.icon(icon, self.RAIL / 2, y + 18, 20, ink)
            plan.words(self.RAIL / 2, y + 39, name, ink, 12, at="middle")
        plan.icon("minus", self.RAIL / 2 - 28, top + 434, 16)
        plan.words(self.RAIL / 2, top + 434, "100%", "text_2", 12, at="middle")
        plan.icon("plus", self.RAIL / 2 + 28, top + 434, 16)

    def _draw_picture(self, plan, painter):
        """The Sun at radio wavelengths, with a burst at its edge, and the colorbar."""
        plan.box(self.RAIL + 1, self.HEAD + 1, self.PANEL - self.RAIL - 2, self.STRIP - self.HEAD - 2, "canvas")
        left, top, side = 200, self.HEAD + 14, self.STRIP - self.HEAD - 44
        colours = [QColor(colour) for colour in ("#440154", "#3b528b", "#21918c", "#5ec962", "#fde725")]
        plan.box(left, top, side, side, colours[0])
        for x, y, radius, stops in (
            (0.5, 0.52, 0.30, ((0, colours[2]), (0.45, colours[2]), (0.75, colours[1]), (1, colours[0]))),
            (0.66, 0.62, 0.07, ((0, colours[4]), (0.4, colours[3]), (1, QColor(33, 145, 140, 0)))),
        ):
            glow = QRadialGradient(left + x * side, top + y * side, radius * side)
            for place, colour in stops:
                glow.setColorAt(place, colour)
            painter.setPen(Qt.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(QPointF(left + x * side, top + y * side), radius * side, radius * side)
        painter.setPen(QPen(QColor("#ffffff"), 1.2))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QPointF(left + 0.06 * side, top + 0.94 * side), 5, 9)  # (the beam)
        bar = QLinearGradient(0, top + side, 0, top)
        for index, colour in enumerate(colours):
            bar.setColorAt(index / 4, colour)
        plan.box(left + side + 14, top, 12, side, bar)
        for part, value in ((0.0, "0"), (0.33, "1,000"), (0.66, "2,000")):
            plan.words(left + side + 32, top + side * (1 - part) - 6 * (part == 0), value, "text_3", 12)
        for part in (0.2, 0.5, 0.8):
            plan.line(left + part * side, top + side, left + part * side, top + side + 5, "text_3")
            plan.line(left - 5, top + part * side, left, top + part * side, "text_3")
        plan.words(left + side / 2, top + side + 17, "Solar X (arcsec)", "text_3", 12, at="middle")

    def _draw_strip(self, plan):
        plan.line(self.RAIL, self.STRIP, self.PANEL, self.STRIP)
        middle = 538
        plan.icon("chevron-left", 102, middle)
        plan.box(115, middle - 16, 32, 32, "fill", radius=16)
        plan.icon("play", 132, middle, 16, "text")
        plan.icon("chevron-right", 160, middle)
        plan.words(186, 514, "Peak, whole image", "text_2", 12)
        heights = (0, 0, 1, 2, 22, 26, 20, 2, 0, 1, 0, 8, 3, 0, 0, 10, 4, 0, 0, 0, 0, 0, 5, 1)
        points = [(186 + 17 * index, 555 - height) for index, height in enumerate(heights)]
        plan.curve(points)
        here = points[11]
        plan.line(here[0], 526, here[0], 558, "accent_text", 1.8)
        plan.box(here[0] - 4, here[1] - 4, 8, 8, "accent_text", radius=4)
        plan.words(598, 531, "13:26:41", size=13, weight="medium")
        plan.words(598, 547, "21 of 59", "text_3", 12)
        plan.icon("layout-grid", 672, middle, 16)
        plan.words(685, middle, "All images", "text_2", 13)

    def _draw_panel(self, plan):
        plan.line(self.PANEL, self.HEAD, self.PANEL, self.FOOT)
        left, right = self.PANEL + 20, 984
        x = left
        for index, name in enumerate(("Display", "Measure", "Time", "Info")):
            begins, x = x, plan.words(x, 108, name, "text" if index == 0 else "text_2", 14, kept=True, room=right - x)
            if x == begins:
                break
            if index == 0:
                plan.line(begins, 124, x, 124, "accent", 2.4)
            x += 16
        plan.line(self.PANEL, 125, 999, 125)
        plan.words(left, 150, "Colours", size=15, weight="semibold")
        for y, name, value in ((178, "Colormap", "viridis"), (212, "Stretch", "Linear")):
            plan.words(left, y, name, "text_2", 13)
            plan.box(left + 74, y - 14, right - left - 74, 28, "fill", radius=6)
            plan.words(left + 84, y, value, size=13)
            plan.icon("chevron-down", right - 14, y, 14)
        plan.words(left, 250, "Range", size=15, weight="semibold")
        for index in range(30):  # (the histogram: many pixels are faint, few are bright)
            height = 34 * (1 - index / 34) ** 2 + 3
            plan.box(left + 7.2 * index, 306 - height, 5.6, height, "text_3")
        plan.line(left, 311, right, 311, "accent_text", 3)
        for x in (left, right):
            plan.box(x - 4, 306, 8, 10, "knob", "edge", 3)
        plan.segments(left, 326, 28, (("Full", 40), ("1–99%", 58), ("0.1–99.9%", 72), ("More", 44)), 1)
        plan.words(left, 384, "On the picture", size=15, weight="semibold")
        for index, (icon, name) in enumerate((
            ("beam", "Beam"), ("solar-disk", "Solar disk"), ("solar-grid", "Solar grid"),
            ("coordinate-grid", "Coordinate grid"), ("contours", "Contours"), ("scale-bar", "Scale bar"),
        )):
            y = 412 + 26 * index
            plan.icon(icon, left + 8, y, 16)
            plan.words(left + 26, y, name, size=13)
            plan.switch(right, y, index == 0)

    def _draw_numbers(self, painter, radius):
        """Discs that stand out from the drawing."""
        palette = theme_manager.palette
        painter.setFont(text_font(FONT_CAPTION, "semibold"))
        for number, (x, y) in enumerate(self._marks, start=1):
            painter.setPen(QPen(QColor(palette["window"]), 2))
            painter.setBrush(QColor(palette["text"]))
            painter.drawEllipse(QPointF(x, y), radius, radius)
            painter.setPen(QColor(palette["window"]))
            painter.drawText(QRectF(x - radius, y - radius, 2 * radius, 2 * radius), Qt.AlignCenter, str(number))


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------

OPENS_AT = (1000, 720)
PAGE_WIDTH = 680  # the text's widest, for lines that read easily
_TOPIC, _GROUP = Qt.UserRole, Qt.UserRole + 1  # what a row of the list is: a topic's id, or a group's name


class _Topics(QListWidget):
    """The topics under the names of their groups, which the keys pass over."""

    def moveCursor(self, to, modifiers):
        rows = range(self.count())
        for row in {self.MoveHome: rows, self.MoveEnd: reversed(rows)}.get(to, ()):
            if self.item(row).data(_TOPIC) and not self.isRowHidden(row):
                return self.model().index(row, 0)
        return super().moveCursor(to, modifiers)


class _Search(QLineEdit):
    """The field over the list: while one types the arrows go through that, and Esc
    empties the field before it closes the window."""

    def __init__(self, listed):
        super().__init__()
        self._listed = listed
        self.setPlaceholderText("Find a topic")
        self.setAccessibleName("Find a topic")
        self.setToolTip("Keeps the topics with every word typed, also those that a thing had before. Enter opens the best one")
        as_search_field(self)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down):
            self._listed.keyPressEvent(event)
        elif event.key() == Qt.Key_Escape and self.text():
            self.clear()
        else:
            super().keyPressEvent(event)


class TutorialDialog(TryIt, _KeepsItsSize, ReadingOrder, QDialog):
    """The tutorial, beside the main window (``parent``), whose commands its links
    run and at whose places they point. Opens on ``section`` (an id), else on the
    one read last."""

    back_to = "the tutorial"

    def __init__(self, parent=None, section=None):
        super().__init__(parent)
        self.setWindowTitle("SolarViewer tutorial")
        self.setWindowFlag(Qt.WindowMinMaxButtonsHint, True)
        self._main = parent
        self._pages = {}
        self._try_links = []  # (button, target) on the pages built
        self._index = 0

        self.stack = QStackedWidget()
        right = QVBoxLayout()
        right.setSpacing(0)
        right.addWidget(self.stack, 1)
        right.addWidget(self._foot())
        whole = QHBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(self._sidebar())
        whole.addLayout(right, 1)

        QShortcut(QKeySequence(QKeySequence.Find), self, self._to_search)
        theme_manager.register_callback(self._on_theme_changed, owner=self)
        if not isinstance(section, str) or section_by_id(section) is None:
            section = self._remembered()
        self.show_section(section or SECTIONS[0].id)
        self._open_as_left("tutorial", OPENS_AT)
        self.search.setFocus()

    # -- building
    def _sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(SPACE_M, SPACE_L, SPACE_M, 0)  # (the list goes on to the window's edge)
        layout.setSpacing(SPACE_S)

        self.nav = _Topics()
        self.nav.setObjectName("NavList")
        self.nav.setAccessibleName("Topics")
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        for group in GROUPS:
            heading = QListWidgetItem(group)
            heading.setData(_GROUP, group)
            heading.setFlags(Qt.NoItemFlags)
            self.nav.addItem(heading)
            for section in SECTIONS:
                if section.group == group:
                    item = QListWidgetItem(section.title)
                    item.setData(_TOPIC, section.id)
                    self.nav.addItem(item)
        end = QListWidgetItem()  # (room between the last topic and the window's edge)
        end.setFlags(Qt.NoItemFlags)
        end.setSizeHint(QSize(0, SPACE_M))
        self.nav.addItem(end)
        self._style_headings()
        self.nav.currentItemChanged.connect(self._on_nav_changed)
        self.search = _Search(self.nav)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._open_best_match)
        layout.addWidget(self.search)
        layout.addWidget(self.nav, 1)
        self.no_match = empty_note("No topic has all these words.")
        self.no_match.hide()
        layout.addWidget(self.no_match, 1)

        # As wide as the longest title, with the room round a row and that of the scroll bar
        self.nav.ensurePolished()
        widest = max(self.nav.fontMetrics().horizontalAdvance(s.title) for s in SECTIONS)
        sidebar.setFixedWidth(widest + 2 * SPACE_M + 2 * SPACE_M + SPACE_XL)
        return sidebar

    def _style_headings(self):
        """The names of the groups: small, as the heads of a table."""
        font, line = text_font(FONT_CAPTION, "medium"), self.nav.fontMetrics().height()
        for row in range(self.nav.count()):
            item = self.nav.item(row)
            if item.data(_GROUP):
                item.setFont(font)
                item.setForeground(QColor(theme_manager.palette["text_3"]))
                # (room above, to set the group off from the one before)
                item.setSizeHint(QSize(0, line + (SPACE_L if row else SPACE_S)))
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignBottom)

    def _foot(self):
        foot = QFrame()
        foot.setObjectName("WorkFoot")
        foot.setFixedHeight(FOOT)
        self.position = QLabel()
        self.position.setObjectName("Caption")
        close = QPushButton("Close")
        close.setObjectName("GhostButton")
        close.clicked.connect(self.close)
        self.prev_button = QPushButton("Previous")
        self.prev_button.setToolTip("The topic before this one")
        self.prev_button.clicked.connect(lambda: self.step(-1))
        self.next_button = QPushButton("Next")
        self.next_button.setObjectName("PrimaryButton")
        self.next_button.setToolTip("The topic after this one")
        self.next_button.clicked.connect(lambda: self.step(1))
        row = QHBoxLayout(foot)
        row.setContentsMargins(SPACE_L, 0, SPACE_L, 0)
        row.setSpacing(SPACE_S)
        row.addWidget(self.position)
        row.addStretch()
        for button in (close, self.prev_button, self.next_button):
            button.setAutoDefault(False)
            row.addWidget(button)
        foot_buttons(close, self.prev_button, self.next_button)
        return foot

    def _label(self, text, role=None):
        """The words ``text``, to be copied. The keys go to its links, and stop at
        none that has no link."""
        palette = theme_manager.palette
        if role == "Tip":  # (on its blue ground the grey one of the keys would hardly be seen)
            palette = {**palette, "fill": palette["surface"]}
        label = LinkedLabel(to_html(text, palette))
        label.setTextFormat(Qt.RichText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextBrowserInteraction if links(text) else Qt.TextSelectableByMouse)
        label.setOpenExternalLinks(False)
        label.linkActivated.connect(self._follow_link)
        if role:
            label.setObjectName(role)
        return label

    def _row(self, text, target=None, marker=None):
        """A line: what stands before it (a number, a point), its text and its link."""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_M)
        if marker is not None:
            row.addWidget(marker, 0, Qt.AlignTop)
        row.addWidget(self._label(text), 1, Qt.AlignTop)
        if target is not None:
            row.addWidget(self._link_to(target), 0, Qt.AlignTop)
        return row

    @staticmethod
    def _number(number):
        label = QLabel(str(number))
        label.setObjectName("StepNumber")
        label.setProperty("small", "true")
        label.setAlignment(Qt.AlignCenter)
        return label

    @staticmethod
    def _point():
        label = QLabel("•")
        label.setObjectName("Label")
        return label

    def _block(self, block):
        """The widget or the layout that shows ``block``."""
        if isinstance(block, Para):
            return self._label(block.text)
        if isinstance(block, Item):
            return self._row(*block)
        if isinstance(block, Heading):
            label = QLabel(block.text)
            label.setObjectName("Heading")
            return label
        if isinstance(block, Tip):
            return self._label(block.text, "Tip")
        if isinstance(block, Keys):
            grid = QGridLayout()
            grid.setHorizontalSpacing(SPACE_L)
            grid.setVerticalSpacing(SPACE_S)
            for number, row in enumerate(map(row_of, block.rows)):
                grid.addWidget(key_caps(row.keys), number, 0, Qt.AlignTop | Qt.AlignLeft)
                grid.addWidget(self._label(row.text), number, 1)
            grid.setColumnStretch(1, 1)
            return grid
        box = QVBoxLayout()
        box.setSpacing(SPACE_S)
        if isinstance(block, Figure):
            box.addWidget(MainWindowFigure())
            box.addSpacing(SPACE_S)
            for number, (title, text) in enumerate(block.legend, start=1):
                box.addLayout(self._row(f"**{title}**. {text}", marker=self._number(number)))
        else:
            for number, item in enumerate(block.items, start=1):
                marker = self._number(number) if isinstance(block, Steps) else self._point()
                box.addLayout(self._row(*_item(item), marker=marker))
        return box

    def _page(self, section):
        """The page of ``section``: a column of its blocks."""
        column = QWidget()
        column.setMaximumWidth(PAGE_WIDTH)
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_M)
        title = QLabel(section.title)
        title.setObjectName("Title")
        title.setWordWrap(True)
        layout.addWidget(title)
        for block in section.blocks:
            if isinstance(block, Heading) and layout.count() > 1:
                layout.addSpacing(SPACE_S)
            shown = self._block(block)
            (layout.addWidget if isinstance(shown, QWidget) else layout.addLayout)(shown)
        layout.addStretch()
        # At the left, beside the list, whether the page scrolls or not: a wide
        # window's room is at the right of it
        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(SPACE_XL, SPACE_L, SPACE_XL, SPACE_XL)
        row.addWidget(column, 1)
        row.addStretch(0)
        return ScrollPage(body, fades=True, parent=self.stack)

    # -- from one topic to another
    def current_section(self):
        return SECTIONS[self._index].id

    def show_section(self, section_id):
        """Show the topic ``section_id``. False if there is none."""
        index = next((i for i, s in enumerate(SECTIONS) if s.id == section_id), None)
        if index is None:
            return False
        self._index = index
        page = self._pages.get(section_id)
        if page is None:
            page = self._pages[section_id] = self._page(SECTIONS[index])
            self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)
        page.verticalScrollBar().setValue(0)
        row = next(row for row in range(self.nav.count()) if self.nav.item(row).data(_TOPIC) == section_id)
        self.nav.blockSignals(True)
        self.nav.setCurrentRow(row)
        self.nav.blockSignals(False)
        for near in (row + 1, row - 1, row):  # (with what comes before and after it)
            self.nav.scrollToItem(self.nav.item(near))
        self.position.setText(f"{index + 1} of {len(SECTIONS)}")
        self.prev_button.setEnabled(index > 0)
        self.next_button.setEnabled(index < len(SECTIONS) - 1)
        self.refresh_try_links()
        self._remember(section_id)
        return True

    def step(self, by):
        """Show the topic ``by`` places on (1: the next, -1: the one before)."""
        index = min(max(self._index + by, 0), len(SECTIONS) - 1)
        if index != self._index:
            self.show_section(SECTIONS[index].id)

    def _on_nav_changed(self, item, _previous):
        if item is not None and item.data(_TOPIC):
            self.show_section(item.data(_TOPIC))

    def _follow_link(self, link):
        self.show_section(link.removeprefix("section:"))

    # -- the search
    # What it goes by, of each topic by its id: made when something is looked for (it took
    # as long as the window itself)
    @cached_property
    def _words(self):
        return {s.id: section_text(s).lower() for s in SECTIONS}

    @cached_property
    def _written_of(self):
        return {s.id: Names(s) for s in SECTIONS}

    @cached_property
    def _otherwise(self):
        return {s.id: said_otherwise(s, self._written_of[s.id]).lower() for s in SECTIONS}

    @cached_property
    def _names(self):
        return {topic: names.all() for topic, names in self._written_of.items()}

    def _to_search(self):
        self.search.setFocus(Qt.ShortcutFocusReason)
        self.search.selectAll()

    def matches(self, text):
        """The ids of the topics for what is typed, in their order: those with every
        word of it, or words that begin so, and those that are looked for as that (by
        an everyday word, or by what a thing was called before). If there are none, the
        words may stand within others."""
        words, named = typed(text), self._named(bare(text))
        for begins in (r"(?<!\w)", ""):
            seen = [re.compile(begins + re.escape(word)) for word in words]
            found = [s.id for s in SECTIONS if s.id in named or all(
                word.search(self._words[s.id]) or word.search(self._otherwise[s.id]) for word in seen)]
            if found:
                return found
        return []

    def _filter(self, text):
        shown = set(self.matches(text))
        groups = {section_by_id(topic).group for topic in shown}
        for item in map(self.nav.item, range(self.nav.count() - 1)):  # (after them is the room at the end)
            item.setHidden(item.data(_TOPIC) not in shown and item.data(_GROUP) not in groups)
        self.nav.setVisible(bool(shown))
        self.no_match.setVisible(not shown)

    def _named(self, name):
        """The topics that have this ``name`` (Names.all), and what stands behind it there."""
        return {topic: names[name] for topic, names in self._names.items() if name in names}

    def best_match(self, text):
        """The topic that ``text`` is most likely after, or None (nothing typed, or
        nothing found). Of those that match it is the one that writes of a thing with
        this very name, now or before, and rather if a link there does it; then the
        one with all the words in its title or its ``also``; then the one with the
        name in bold, with some of the words in its title, with them together as they
        were typed, or in its headings; then the one that uses them most; then the
        first. Only whole words count, or their plural: "tab" is not "tables". The
        first and the last pages name much of the others: they are rather not meant."""
        words, found = typed(text), self.matches(text)
        if not words or not found:
            return None
        named = self._named(bare(text))
        whole = [re.compile(rf"(?<!\w){re.escape(word)}(?:s|es)?(?!\w)") for word in words]
        together = re.compile(rf"(?<!\w){re.escape(' '.join(words))}")

        def there(where):
            return sum(bool(word.search(where.lower())) for word in whole)

        def weight(topic):
            section, said, otherwise = section_by_id(topic), self._words[topic], self._otherwise[topic]
            known = named.get(topic, 0)
            return (
                known if known > 1 else 0,
                there(f"{section.title} {section.also}") == len(words),
                section.group not in (GROUPS[0], GROUPS[-1]),
                known,
                there(section.title),
                len(together.findall(said)) if len(words) > 1 else 0,
                there("\n".join(block.text for block in section.blocks if isinstance(block, Heading))),
                sum(len(word.findall(said)) for word in whole),
                len(together.findall(otherwise)),
                sum(len(word.findall(otherwise)) for word in whole),
            )

        return max(found, key=weight)

    def _open_best_match(self):
        """Enter in the search field; with nothing typed it stays where it is."""
        found = self.best_match(self.search.text())
        if found:
            self.show_section(found)

    def keyPressEvent(self, event):
        """Page Up and Page Down turn the page that is read (in the list they are the list's)."""
        turns = {Qt.Key_PageUp: QAbstractSlider.SliderPageStepSub, Qt.Key_PageDown: QAbstractSlider.SliderPageStepAdd}
        if event.key() in turns:
            self.stack.currentWidget().verticalScrollBar().triggerAction(turns[event.key()])
        else:
            super().keyPressEvent(event)

    # -- the links to the main window
    def changeEvent(self, event):
        # Back from the main window: what can be done there may have changed
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self.refresh_try_links()
        super().changeEvent(event)

    # -- theme and memory
    def _on_theme_changed(self, _theme):
        """The pages' colours are in their text: draw them again, and stay where one reads."""
        read = self.stack.currentWidget().verticalScrollBar().value()
        for page in self._pages.values():
            self.stack.removeWidget(page)
            page.deleteLater()
        self._pages = {}
        self._try_links = []
        self._style_headings()
        self.show_section(self.current_section())
        QApplication.sendPostedEvents(None, QEvent.LayoutRequest)  # (how high the page is now)
        self.stack.currentWidget().verticalScrollBar().setValue(read)

    @staticmethod
    def _remembered():
        topic = saved(LAST_SECTION_KEY, "")
        return topic if section_by_id(topic) is not None else None

    @staticmethod
    def _remember(section_id):
        QSettings(*SETTINGS).setValue(LAST_SECTION_KEY, section_id)
