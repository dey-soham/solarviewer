"""
The tutorial (HelpMixin.show_tutorial; not in the Help menu for now):
SolarViewer explained task by task, in a window that stays open beside the
main one.

The text is data, in ``SECTIONS`` below: sections made of blocks (a
paragraph, numbered steps, a bullet list, a table of keys, a tip, the
main window's figure), drawn by the generic code at the end of the file.
To change what the tutorial says, change the data; tests/test_tutorial.py
checks it against the menus and the image's keys.

Inline markup in the text:

- ``**Fast load**``: a name the window shows, in bold
- ```Ctrl+O```: a key, drawn as a key cap
- ``%%solarviewer image.fits%%``: something to type, in the fixed font
- ``{File > Open…}``: a path in the main window's menus, in bold;
  ``{File > Open…|Ctrl+O}`` with its shortcut (more keys after more
  bars). Both are checked against the menu bar by the tests.
- ``{ds:View > Go to time…|Ctrl+G}``: a menu path of another window
  (``OTHER_WINDOWS`` says which), not one of the main window's
- ``[[contours]]``, ``[[contours|the contour settings]]``: a link to
  another section, by its id, named by its title or by the words given
"""

import html
import re
from collections import namedtuple

from PyQt5.QtCore import QEvent, QPointF, QRectF, QSettings, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPen, QPolygonF, QRadialGradient
from PyQt5.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .core.places import BETWEEN
from .dialogs.try_it import TryIt
from .ui.geometry import fit_to_screen
from .ui.icons import as_search_field, set_icon
from .ui.styles import (
    FONT_CAPTION,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    WEIGHT_MEDIUM,
    set_hand_cursor,
    strong,
    text_font,
    theme_manager,
)
from .ui.widgets import empty_note, foot_buttons, key_caps, rule

# ---------------------------------------------------------------------------
# The blocks a section is made of
# ---------------------------------------------------------------------------

Section = namedtuple("Section", "id group title blocks window")
Section.__new__.__defaults__ = ("main",)
Section.__doc__ = """A page of the tutorial. ``window`` is "main" when it is
about the main window (its keys are then checked against the main window's
menus and image keys), else "other"."""

Para = namedtuple("Para", "text")
Heading = namedtuple("Heading", "text")
Tip = namedtuple("Tip", "text")
Steps = namedtuple("Steps", "items")  # numbered; items are str or Item
Bullets = namedtuple("Bullets", "items")  # items are str or Item
Item = namedtuple("Item", "text try_it")  # try_it: a menu path, or ("button", name)
Keys = namedtuple("Keys", "rows source")
Keys.__doc__ = """A table of keys: rows of (keys, what they do), the keys a
string or a tuple of alternatives. ``source`` says what they are checked
against: "image" (the image's keys, HelpMixin.IMAGE_KEYS), "mouse"
(HelpMixin.MOUSE_GESTURES), "menu" (what they do is a menu path whose
action has these shortcuts), or "other" (another window's)."""
Figure = namedtuple("Figure", "name legend")  # legend: [(title, text)], numbered as the markers
Button = namedtuple("Button", "text try_it")  # a button doing ``try_it``

# The windows whose menu paths the text gives as {scope:Menu > Item}, and
# the modules that build those menus (the tests look for the names there)
OTHER_WINDOWS = {
    "ds": ("Dynamic spectrum viewer", ("pipeline/spectra_menus.py", "pipeline/image_position.py")),
}

GROUPS = (
    "Getting started",
    "Images",
    "Measure and annotate",
    "Save and convert",
    "Other windows",
    "Reference",
)

# Where the last section read is kept, to open there next time
SETTINGS = ("SolarViewer", "SolarViewer")
LAST_SECTION_KEY = "tutorial/section"

# ---------------------------------------------------------------------------
# What the tutorial says
# ---------------------------------------------------------------------------

_MAIN_WINDOW_LEGEND = (
    ("Menu bar", "**File**, **View**, **Image**, **Tools**, **Download**, **Apps** and **Help**."),
    (
        "Image tabs",
        "Each tab holds an image or, with a layout from the bar under the image, up to six side by "
        "side ([[comparing]]); **+** opens a new tab. See [[opening]].",
    ),
    (
        "Top bar",
        "The image's path, the Stokes product with its **Threshold** and **Within**, the colormap and "
        "the stretch. See [[display]] and [[stokes]].",
    ),
    ("The image", "With its colorbar. Drop files here to open them. See [[navigation]]."),
    (
        "Bar under the image",
        "The files of the folder, the layouts for [[comparing|comparing images]] and the button "
        "for [[composites]]. With several images in the folder, the [[timeline|timeline]] is above it. "
        "The tools (**Move**, **Region**, **Ruler**, **Profile**, **Annotate**) and the zoom are at the "
        "left of the image.",
    ),
    (
        "Inspector header",
        "**Jy/beam** | **K** and **RA/Dec** | **Solar XY** ([[coordinates]]), and two buttons that open "
        "[[activity|Solar activity]] and the [[helioviewer|Images of the Sun]] at the "
        "image's time.",
    ),
    (
        "Inspector",
        "**Display**: overlays, intensity range, loading options and a summary of the image "
        "(**Image**). **Statistics**: the regions' and the image's numbers ([[regions]]). With several "
        "images, a **Compare** tab.",
    ),
    ("Cursor", "The pixel, the position and the value under the pointer ([[coordinates]])."),
    (
        "Status bar",
        "Messages, the name of the server while you are connected to one ([[remote]]) and, when there "
        "is one, **Update available**.",
    ),
)

_IMAGE_KEYS = (
    ("R", "Reset the view: the whole image"),
    ("1", "Zoom to 1° × 1° about the middle of the view (an image with sky coordinates)"),
    ("C", "Composite of several images; with one, the image alone or the composite again"),
    ("+", "Zoom in"),
    ("-", "Zoom out"),
    ("Arrow keys", "Move the view"),
    ("H", "Move tool"),
    ("B", "Region tool: draw a rectangle"),
    ("E", "Region tool: draw an ellipse"),
    ("L", "Ruler tool: measure a distance"),
    ("P", "Profile tool: the values along a line"),
    ("A", "Annotate tool: text, arrows and shapes"),
    (("Delete", "Backspace"), "Delete what is selected: a region, a measured line, annotations"),
    ("Enter", "Redraw the image; with an annotation selected, change that"),
    ("Esc", "Stop the images that play; leave a text field, so that the keys above reach the image; "
            "deselect; give up a half-drawn ruler or profile line"),
    ("Space", "Play the images of the folder, or the cube, or stop"),
    (("[", "]"), "Previous / next file in the folder"),
    (("{", "}"), "First / last file in the folder"),
    (("Ctrl+Tab", "Ctrl+Shift+Tab"), "Next / previous tab"),
    (("Ctrl+PgDown", "Ctrl+PgUp"), "Next / previous tab"),
)

_MENU_KEYS = (
    (("Ctrl+O", "Ctrl+Shift+O"), "{File > Open…}"),
    ("Ctrl+N", "{File > New tab}"),
    ("Ctrl+W", "{File > Close tab}"),
    (("Ctrl+S", "Ctrl+E"), "{File > Save figure…}"),
    ("Ctrl+Shift+F", "{File > Save image data > FITS…}"),
    ("Ctrl+H", "{File > Save image data > FITS in Solar XY…}"),
    ("Ctrl+Shift+S", "{File > Save image data > The part in the region…}"),
    ("Ctrl+R", "{File > Save regions > The selected one, for CASA…}"),
    ("Ctrl+Shift+R", "{File > Connect to a server…}"),
    ("Ctrl+,", "{Edit > Preferences…}"),
    ("Ctrl+Q", "{File > Exit}"),
    ("Ctrl+D", "{View > Dark theme}, or the light one"),
    ("F11", "{View > Full screen}"),
    ("Ctrl+K", "{Help > Find a command…}"),
    ("Ctrl+L", "{Help > Messages of SolarViewer}"),
    ("Ctrl+M", "{Image > Image information…}"),
    ("Alt+Up", "{Time > Next higher frequency}"),
    ("Alt+Down", "{Time > Next lower frequency}"),
    ("F5", "{Image > Range > Full}"),
    ("F6", "{Image > Range > 1–99%}"),
    ("F7", "{Image > Range > 0.1–99.9%}"),
    ("F8", "{Image > Colormap > AIA 171 Å}"),
    ("F9", "{Image > Colormap > HMI magnetogram}"),
    ("Ctrl+T", "{Measure > Text}"),
    ("Ctrl+Shift+A", "{Measure > Arrow}"),
    ("Ctrl+Z", "{Edit > Undo}"),
    (("Ctrl+Shift+Z", "Ctrl+Y"), "{Edit > Redo}"),
    ("Ctrl+G", "{Measure > Fit a source}"),
    ("Ctrl+C", "{Edit > Copy picture}"),
    ("Ctrl+Shift+T", "{Time > Light curves and spectra…}"),
    ("Ctrl+P", "{Tools > Move the Sun to its place…}"),
    ("F1", "{Help > Keyboard shortcuts}"),
)

# The gestures are written as the shortcuts window has them; a modifier
# before a plus ("Shift+Drag") is drawn as a key
_MOUSE = (
    (("Scroll", "Pinch"), "Zoom about the pointer (**Images** in {Edit > Preferences…} turns this off)"),
    ("Middle-drag", "Move the image; with the **Move** tool, a left drag too"),
    ("Right-drag", "Zoom to the box drawn"),
    ("Double-click", "Zoom in, with the **Move** tool (with `Shift`: out); on an annotation, change it"),
    ("Shift+Drag", "A square or a circle (**Rectangle**, **Ellipse**); 15° steps when turning"),
    ("Shift+Click", "Select one annotation more, or one less"),
    ("Right-click", "What can be done at that spot, or with the region or the annotation there"),
)

SECTIONS = (
    # ------------------------------------------------------------ Getting started
    Section("welcome", "Getting started", "Welcome", (
        Para(
            "SolarViewer shows FITS files and CASA images of the Sun, and is made for radio images: "
            "Stokes products, the beam, brightness temperature and helioprojective coordinates. "
            "Around it are windows for dynamic spectra, solar activity, Helioviewer images, "
            "downloads and videos."
        ),
        Heading("How to use this tutorial"),
        Bullets((
            "The list at the left has every topic, grouped by task. Type a word in the search field "
            "above it to keep the topics that mention it; `Enter` opens the best match.",
            "**Try it** beside a step does that step in the main window, as its menu would. The "
            "tutorial stays open beside it, so you can follow along.",
            "The keys a step names work in the main window: click the image there first, then press "
            "the key. In this window they would go to the search field.",
            "**Previous** and **Next** at the bottom go through the topics in order. The tutorial "
            "opens again where you left it.",
            "Names in **bold** are written as the window shows them; keys look like `Ctrl+O`; and "
            "{Measure > Fit a source} means the item **Fit a source** of the menu **Measure**.",
            "Most controls say what they do when the pointer rests on them, and a greyed command says "
            "what it needs: an image, or a region.",
        )),
        Heading("Start SolarViewer"),
        Bullets((
            "From a terminal: %%solarviewer%% (or %%sv%%); with images or folders to open them at once, "
            "each in a tab, as in %%solarviewer image.fits%%; with a saved session ([[sessions]]) to open "
            "all that is in it.",
            "%%--fast%% starts with **Fast load** on, %%--theme light%% in the light theme; %%--install%% "
            "adds SolarViewer to the desktop's list of applications.",
            "The other windows start on their own too, with what they are to open behind the command: "
            "%%viewds spectrum.fits%%, %%createds *.ms%%, %%viewcaltable bandpass.cal%%, "
            "%%viewlogs pipeline.log%%, %%viewsolaractivity 2023-03-10%%, %%heliobrowser 2023-03-10T13:26%%.",
        )),
        Tip("New to SolarViewer? [[first-steps]] opens an image, sets its levels, measures a source "
            "and saves a figure, in seven steps. [[keyboard]] lists the keys, and [[troubleshooting]] "
            "helps when something does not work."),
    )),
    Section("first-steps", "Getting started", "Your first five minutes", (
        Para("An image opened, looked at, measured and saved. Keep the main window beside this one "
             "and follow along. The keys work in the main window: click the image there first, then "
             "press the key."),
        Steps((
            Item("Open an image: {File > Open…|Ctrl+O}, or drop a FITS file or a CASA image on "
                 "the window. A CASA image is a folder: select it and press **Open**. No image at "
                 "hand? {File > Get data > Download solar images…} fetches solar images to practise on ([[downloads]]).",
                 "File > Open…"),
            "Find your way: the image is in the middle; how it is shown is set in the top bar above it "
            "and in the inspector at the right. [[main-window]] names every part.",
            "Set the levels: in the inspector's **Display** tab press **Full**, **1–99%** or **0.1–99.9%** "
            "(`F5`, `F6`, `F7`), or drag the two markers on the histogram. Pick a colormap and a "
            "stretch in the top bar. More in [[display]].",
            "Look closer: scroll over the image to zoom at the pointer, drag with the middle button to "
            "move it, and press `R` to see all of it again. More in [[navigation]].",
            "Measure a source: press `B` for the **Region** tool and drag a box round it. The page "
            "**Measure** opens with its numbers: the flux density, the peak and where it is, the mean, how "
            "much the values vary. More in [[regions]].",
            "Go through the folder: `]` opens the next image of the same folder and `[` the one "
            "before, with the same view, and `Space` plays them all. More in [[opening]] and "
            "[[timeline]].",
            Item("Save a figure: {File > Save figure…|Ctrl+S} shows it as it will be, for a paper or a "
                 "slide, and saves it. {Edit > Copy picture|Ctrl+C} copies the image as you see it. More "
                 "in [[exporting]].", "File > Save figure…"),
        )),
        Tip("While you type in a field, the keys go to the field: press `Esc` to give them back to "
            "the image."),
    )),
    Section("main-window", "Getting started", "The main window", (
        Para("One window holds the images: they are opened, shown, measured and saved here. "
             "The numbers on the drawing match the list under it."),
        Figure("main-window", _MAIN_WINDOW_LEGEND),
        Heading("Find a command by its name"),
        Para("{Help > Find a command…|Ctrl+K} opens a field over the window: type a few letters of what "
             "you look for and press `Enter`. It finds the commands of the menus, the tools and the "
             "timeline under the image, the inspector's switches and numbers, the Stokes products, "
             "stretches and colormaps, the layouts, the open tabs, the recent files, and the images of "
             "the open folder by a part of their names. What cannot be used now is greyed, and says why."),
        Button("Find a command… (Ctrl+K)", "Help > Find a command…"),
        Tip("{View > Dark theme|Ctrl+D} switches SolarViewer, and the windows opened from it, "
            "between the dark and the light theme. {Edit > Preferences…|Ctrl+,} has the theme too, the size of "
            "text and controls, how images open, how SolarViewer starts, and where it saves."),
    )),
    # ------------------------------------------------------------ Images
    Section("opening", "Images", "Opening and browsing", (
        Heading("Open an image"),
        Bullets((
            Item("{File > Open…|Ctrl+O}, or the folder icon at the left of the path field, opens "
                 "a FITS file (.fits, .fts, .fit, or compressed: .fits.gz, .fits.fz) or a CASA image. "
                 "A CASA image is a folder: double-click it, or select it and press **Open**.",
                 "File > Open…"),
            "Type or paste a path in the path field (**FITS file or CASA image**) and press `Enter`; "
            "a folder opens at its first image.",
            "A tab without an image shows what you can start with: an image, a dynamic spectrum, a "
            "session, a server, a download. **Paste a path** opens the path on the clipboard. Under "
            "**Recent** are the last files opened, each with a small picture of it.",
            "{File > Open recent} lists the last 30 images, spectra and sessions opened; the status bar "
            "shows the full path of the one under the pointer. **Forget the recent files** empties it.",
            "Drop files or folders on the window: the first opens in the current tab if it is empty, "
            "the others in new tabs.",
            "An image that takes a while shows **Please wait** with **Cancel**, which stops the "
            "reading; the tab then keeps the image it had.",
            "Images on another computer: {File > Connect to a server…}. While connected, a switch at "
            "the top of **Open…** goes over to the server's files ([[remote]]).",
            "A dynamic spectrum opened in any of these ways goes to the "
            "[[spectrum-viewer|Dynamic spectrum viewer]]; {File > Open…} opens one "
            "there directly.",
        )),
        Tip("Big images open faster with **Fast load** on (inspector, **Display** tab, **Image**): "
            "they are read at a reduced resolution. Turn it off before you measure."),
        Heading("Go through a folder"),
        Para("The ‹ and › buttons in the middle of the bar under the image (**Previous file in "
             "the folder**, **Next file in the folder**), and the first and last buttons beside them, "
             "step through the images of the same folder whose names match a pattern: at first, "
             "those with the open image's extension (*.fits, say)."),
        Keys((
            (("[", "]"), "Previous / next file"),
            (("{", "}"), "First / last file"),
        ), "image"),
        Bullets((
            "The position (**1/59**, say) tells where you are; the pointer on it shows the file's "
            "name and the pattern.",
            "At the last image, › looks for images written to the folder since. Dynamic spectra, "
            "and a file that could not be read, are passed over.",
            "The funnel button (**File filter**) chooses the files: * stands for any "
            "part of a name, as in *110.74MHz*.fits or *.image.",
            "The list button (**File list**) shows the files in a window with a search box: "
            "double-click one to open it. The window follows the tab: to the image shown, to another "
            "folder, to files written since.",
            "The zoom and pan, the RA/Dec or Solar XY view and the Jy/beam or K unit carry over to "
            "the next image. Each new image is shown from its minimum to its maximum (**Full**), or "
            "with its instrument's preset; turn on **Same range for all images** to keep the range and the "
            "radial filter instead, for a time series ([[display]]).",
        )),
        Para("The [[timeline|timeline]] under the image shows them all in time, plays them, and goes to "
             "any of them with a click."),
        Heading("Tabs"),
        Bullets((
            "Each tab holds an image, with its own folder, Stokes product, display settings, regions "
            "and annotations, or up to six images side by side ([[comparing]]). The tabs are at the "
            "right end of the menu bar.",
            "{File > New tab|Ctrl+N}, or **+** after the tabs, opens a tab; {File > Close tab|Ctrl+W}, "
            "or the tab's **×**, closes it.",
            "`Ctrl+Tab` and `Ctrl+Shift+Tab` (or `Ctrl+PgDown` and `Ctrl+PgUp`) go to the next and "
            "the previous tab, round from the last to the first.",
            "Double-click a tab to rename it; the name lasts until another image opens in it.",
        )),
        Heading("Good to know"),
        Bullets((
            Item("The page **Info** has the file, what it says of the image (telescope, time, frequency, beam) "
                 "and where the Sun was at that time: a click on a value copies it. "
                 "{Image > Image information…|Ctrl+M} has every line of the header too, with one search over "
                 "all of it; **Copy all** takes it along.",
                 "Image > Image information…"),
            "An image with several frequency or time planes (a cube) opens at its first; `,` and `.` "
            "step through them ([[planes]]).",
            "An image without sky coordinates is shown in pixels; the beam, the solar disk and "
            "Solar XY do not apply to it.",
        )),
    )),
    Section("timeline", "Images", "The timeline", (
        Para("With several images in its folder, the image has a timeline under it: every image at the "
             "time it was taken, with a light curve of them, and the image on screen marked. Images "
             "without a time are counted instead. A cube can have one of its own planes ([[planes]])."),
        Heading("Go to an image"),
        Bullets((
            "Rest the pointer on the timeline: a small picture of the image there comes up, with its "
            "time and its value.",
            "Click to go to that image, or drag along: the images pass as you go. The wheel steps "
            "from one to the next in time; `[` and `]` go by the names of the files, through all "
            "frequencies.",
            "A stretch without images is a gap in the curve; one too long to be shown at its length "
            "is cut, with two strokes across the line.",
        )),
        Heading("Play"),
        Bullets((
            "The round button, or `Space`, plays the images and stops. The menu beside it sets how "
            "many are shown a second.",
            "Each image has a range of its own, by the rule chosen for it (**Full**, **1–99%** and so "
            "on), the frequencies of a composite too. With {Image > Range > Same range for all images} "
            "one range holds what that rule gives each of them, so that their brightness can be compared.",
            "Zoom, move the view, or change the colormap or the Stokes product while they play: they "
            "go on that way. A tool, `Esc`, or a menu command that works with the image stops them at "
            "the one on screen.",
            "`Shift`+drag on the timeline marks a part to play alone; a double-click takes the marking "
            "away.",
            "The **…** menu sets what comes after the last image: **Loop**, **Back and forth** or "
            "**Once**.",
        )),
        Heading("The light curve"),
        Bullets((
            "It is measured while you work, and grows as it is. The **…** menu chooses what it shows: "
            "**Peak**, **Mean**, **Flux density**, **Peak brightness temperature** or **RMS**, as the "
            "page **Measure** gives them for each image.",
            "Select a region ([[regions]]) and the curve is that of the region; the words beside it "
            "say what it shows. In **Solar XY** the region stays at its place on the Sun, in **RA/Dec** "
            "it has the same pixels in every image; only where the pixels are of another size, as another "
            "frequency's can be, it is put at its place on the Sun. For the curves of several regions, "
            "and their numbers, see [[time-series]].",
            "Files that cannot be read are left out: rest the pointer on the position at the right "
            "(\"14 of 59\") to see which.",
            "To see all images at once instead of one after another, open [[overview|All images]].",
        )),
        Heading("Several frequencies"),
        Para("In a folder with images at several frequencies the timeline has those at the frequency "
             "on screen. The menu at its right end chooses another; {Time > Next higher "
             "frequency|Alt+Up} and {Time > Next lower frequency|Alt+Down} go to the image of "
             "the same time there. Images that play go on at that frequency, and a part that is marked "
             "is the same time there."),
        Para("Where each frequency has a folder of its own, named for it (FREQ_110.74MHz), the menu and "
             "the keys go from one folder to the next in the same way."),
        Heading("While images are written"),
        Para("**Follow the folder**, in the **…** menu, adds images to the timeline as they are "
             "written, and shows each new one while the last is on screen. One that is written again "
             "under its name is read again, and a composite ([[composites]]) takes in its images of "
             "other frequencies as they come."),
        Tip("{View > Strip under the picture} hides it, or brings it back. With **Frame stepping** on, the "
            "panes of a tab play together, each showing its image nearest in time ([[comparing]])."),
    )),
    Section("overview", "Images", "All images at a glance", (
        Para("{View > All images} shows the images of the folder in the place of the image: small, each as "
             "the image itself would be shown, with its time, and all of them in sight if they can be. A "
             "double-click, or `Enter`, goes to an image; `Esc` goes back to the one there was. Type a time "
             "to find the image taken then."),
        Bullets((
            "**By time** has the images at the frequency on screen one after another, or the brightest "
            "first, or those that changed most. With images at several frequencies, **By time and "
            "frequency** has a row for each and a column for each time, so that a burst that drifts down "
            "in frequency is a diagonal.",
            "The brightest is marked, and an image that seems broken: one with a peak of more than ten "
            "times that of the images before and after it.",
            "With **Same range for all images** they are shown in one range of values, by time and "
            "frequency those of each frequency, so that their brightness can be compared. Without it each "
            "has its own. The line under the pictures says which range that is.",
        )),
        Heading("Go on with several"),
        Para("Drag over the pictures to select some, click with `Ctrl` or `Shift`, or click a time or a "
             "frequency at the edge for all of it. What can be done with them is under the pictures:"),
        Bullets((
            "**Side by side** shows up to six in the panes of a new tab ([[comparing]]).",
            "**Composite** puts the frequencies of one time, or three times, in one picture "
            "([[composites]]).",
            "**Save figure…** makes a figure of up to 24 for a paper or a slide ([[exporting]]), and "
            "**Save video…** a video of them ([[videos]]).",
            "**Step only through these** leaves the others out: the strip, its keys and Play go through "
            "these alone, until you choose **All files**.",
        )),
        Para("With **Same range for all images** what you make of them is in one range, too: it is found "
             "from the images you chose, and one that seems broken does not count. A video always begins "
             "with that."),
    )),
    Section("sessions", "Images", "Sessions", (
        Para("A session is all that is open, as you arranged it: the tabs with their names, the images "
             "side by side, and of each image what is shown of it, its range and colours, its overlays "
             "and contours, the zoom, the regions, the annotations, the line of a time–distance map "
             "with its speeds ([[speeds]]) and its [[timeline|timeline]]. The images themselves stay "
             "where they are: a session only says which they are."),
        Steps((
            Item("{File > Save session…} saves what is open to a small file (.svsession).",
                 "File > Save session…"),
            Item("{File > Open session…} opens it as it was. So do {File > Open recent}, the file dropped "
                 "on the window, and %%solarviewer burst.svsession%%.",
                 "File > Open session…"),
            "With images open, SolarViewer asks first: **Open in new tabs** keeps them, **Replace what "
            "is open** closes their tabs. The tab that was in front comes first; **Cancel** "
            "keeps the tabs that have opened so far, or, before the first has, what was open.",
        )),
        Bullets((
            "Saved in the folder of its images, a session can be moved or given to others together "
            "with that folder.",
            "Images that are gone are named in one message, and the rest opens.",
            "An image on a server opens once you connect to that server again, which its tab offers. "
            "A session never holds a password.",
        )),
        Heading("The last session"),
        Bullets((
            "SolarViewer keeps what is open by itself, once a minute and when it is closed: "
            "{File > Reopen last session} brings it back.",
            "If SolarViewer did not close as it should, the next start offers **Restore what was open** "
            "under **Recent**.",
            "{Edit > Preferences…|Ctrl+,}, **Starting**, **SolarViewer opens with**: **The last session** opens "
            "it at every start, unless SolarViewer is started with a file.",
        )),
    )),
    Section("display", "Images", "Display", (
        Para("How the image is shown: its colours in the top bar, its levels (the contrast) in the "
             "inspector's **Display** tab. Display changes apply at once and never change the file."),
        Heading("Colormap and stretch"),
        Bullets((
            "The colormap list in the top bar has the usual maps. The magnifier beside it (**Search "
            "all colormaps**) finds any Matplotlib or solar colormap by name, reversed ones (ending "
            "in _r) too.",
            "The stretch list sets how the values between **Min** and **Max** become colours: "
            "**Linear**, **Square root** and **Log** bring out fainter and fainter emission, "
            "**Arcsinh** is like **Log** for negative values too, and **Power** (the first choice) "
            "follows **Gamma**.",
            "**ZScale** finds its own range in the image, as DS9's ZScale does (**Min**, **Max**, "
            "and the histogram's handles are greyed while it "
            "is on): the faint emission around a bright Sun shows, the Sun itself is saturated. "
            "**Histogram eq.** gives each colour about as many of the pixels between **Min** "
            "and **Max**, so the most common values (the noise, the faint emission) get most of "
            "the colours; its colorbar is labelled at even steps.",
            "**Gamma** (the slider and box under **Min** and **Max**) is used by the **Power** "
            "stretch only: below 1 it brings out faint emission, above 1 the bright sources.",
        )),
        Heading("Intensity range"),
        Bullets((
            "**Min** and **Max** are the values at the two ends of the colormap: type one and press "
            "`Enter`, or drag the markers on the histogram above them. Double-click the histogram "
            "for the image's whole range.",
            "**Full** (`F5`) is the image's minimum to its maximum, **1–99%** (`F6`) the 1st to the "
            "99th percentile, and **0.1–99.9%** (`F7`) the 0.1 to the 99.9 percentile: wider, it keeps "
            "more of a bright source without letting one hot pixel set the range. The button "
            "outlined is the one that set the range, and it does so again when other pixels are "
            "shown, after a new **Threshold** say.",
            "{Image > Range} has these too, and **5–95%** and **Median ± 3 × noise**: the "
            "median, three times the noise in the noise box either side.",
            "**Same range for all images** shows the next images (`[`, `]`) with the same range, stretch, "
            "gamma, colormap and radial filter, for a time series; without it each new image starts "
            "from its minimum and maximum, or its instrument's preset. An image in another unit or "
            "Stokes product is scaled afresh.",
            "**Reset** puts the display back as the image opened.",
        )),
        Heading("Instrument presets"),
        Bullets((
            "The list of the **Colormap** has the colormap, stretch and range for images of AIA, HMI, "
            "SOHO/EIT, SOHO/LASCO, IRIS SJI, GOES SUVI and STEREO, as "
            "{Image > Colormap > AIA 171 Å|F8} and "
            "{Image > Colormap > HMI magnetogram|F9}.",
            "An image from a known instrument opens with its preset, unless "
            "**Images** in {Edit > Preferences…} says otherwise.",
            "{Edit > Preferences…|Ctrl+,}, **Images**, has the colormap, the stretch and the range that images "
            "without a preset open with.",
        )),
        Heading("Radial filter"),
        Bullets((
            "{Image > Even out the fall-off with distance} flattens the fall of brightness away from the Sun, for "
            "coronagraph images: **Divide by radial median**, **Sigma from radial median** "
            "or **Sigma from Fourier background (FNRGF)**. For such images a **Radial filter** row "
            "appears under **Gamma** too. It is centred on the Sun, where the **Solar disk** has it.",
            "In the same menu, **Subtract background** takes away the background a prepared image "
            "of LASCO, COR1 or COR2 carries: the F corona and stray light. For such images the page "
            "**Display** has a switch of that name too.",
        )),
        Heading("Overlays"),
        Para("The **Overlays** block of the **Display** tab draws on the image. The gear beside each "
             "switch opens its settings; **Title, labels and fonts…**, beside the heading, sets them, the "
             "fonts, colours and margins of the plot."),
        Bullets((
            "**Beam**: the restoring beam, at the bottom left. **Coordinate grid**: lines of RA and "
            "Dec, or of Solar X and Y. **Contours**: see [[contours]].",
            "**Solar disk**: the limb. Its settings also give its centre and size (the **Position** "
            "tab), to put a limb drawn in the wrong place right, and draw **Plasma levels**: circles "
            "at the heights where the corona's plasma frequency is the image's frequency "
            "(**Fundamental**) or half of it (**Harmonic**), in the density model you choose.",
            "**Sun grid**: heliographic longitudes and latitudes on the disk, as the image's observer "
            "saw it on that day. **Stonyhurst** longitudes count from the meridian facing the Earth "
            "(W30 is 30° west of it), **Carrington** ones turn with the Sun. The lines are nearer "
            "together the closer you zoom, or as far apart as you set.",
            "**Scale bar**: a bar of a round length (solar radii, minutes or seconds of arc, or Mm) "
            "that fits the zoom, and a compass: north and east, and in RA/Dec the Sun's north (☉).",
        )),
        Heading("Image"),
        Para("What the image is worth is on the page **Measure** ([[regions]]): its peak, the noise, "
             "and the dynamic range, the one over the other."),
        Bullets((
            "**Fast load** reads large images at a reduced resolution, for quick browsing; **preview** "
            "beside it says that the image shown was read so. Turn it off before you measure.",
            Item("{Measure > Where the noise is measured…} puts the box on the picture that the noise is measured in, "
                 "to be dragged: by default a band along the bottom of the image. The noise is the σ of the "
                 "**Threshold** of the ratios and the angle, of **Median ± 3 × noise** and of contours in **Sigma**, "
                 "and what the dynamic ranges are over, so choose a part with no source in it. It applies to the "
                 "image shown: each new image, the next one with `]` too, starts again with the usual box.",
                 "Measure > Where the noise is measured…"),
            "**Read again**, on the page **Info**, reads the file again from disk, after it was written anew.",
        )),
    )),
    Section("stokes", "Images", "Stokes and polarization", (
        Para("For images with polarization planes, the top bar chooses what is shown."),
        Bullets((
            "**I** (the total intensity), **Q** and **U** (the linear polarization) and **V** (the "
            "circular polarization) show those planes. Those the image does not have are greyed.",
            "**More** has the products made from them: **L** (the linear polarization, √(Q² + U²)), "
            "**Lfrac** (L/I), **Vfrac** (V/I, the fraction of circular polarization), **Q/I**, "
            "**U/I**, **U/V** and **PANG** (the polarization angle, in degrees). Those the image "
            "cannot make are greyed.",
            "An image holding correlations (RR, LL, XX, YY…) offers those in **More** too, and the "
            "Stokes parameters made from them: **I** and **V** from RR and LL, **I** and **Q** from "
            "XX and YY.",
            "If the next image lacks the product shown, the status bar says so, and Stokes I is shown, "
            "or the first product the image has.",
            "The colorbar and the cursor readout follow the product's unit; the ratios have none.",
        )),
        Heading("Threshold and Within"),
        Para("The ratios and the angle are noise where the signal is weak, so they are shown only "
             "where it is strong, near the Sun:"),
        Bullets((
            "**Threshold** (in σ, 10 at first): Lfrac, Vfrac, Q/I, U/I and U/V are left blank where "
            "their numerator is below Threshold × RMS, and PANG where the polarized intensity is.",
            "**Within** (in arcminutes, 55 at first): all six are left blank further than this from "
            "the Sun's centre; 0 shows them over the whole image.",
            "Both are greyed for I, Q, U, V, L and the correlations, which are shown as they are.",
            "The RMS is measured in the noise box: {Measure > Where the noise is measured…} "
            "([[display]]).",
        )),
        Tip("A ratio that is blank all over: lower the **Threshold** and press `Enter`, or widen "
            "**Within**."),
    )),
    Section("coordinates", "Images", "Coordinates and units", (
        Para("Two switches at the top of the inspector change how the image is read."),
        Bullets((
            "**RA/Dec** | **Solar XY** reprojects the image between sky coordinates and helioprojective "
            "ones: Solar X and Solar Y, in arcseconds from the Sun's centre, solar north up. The "
            "axes, the grid and the cursor readout follow. It needs an image in RA/Dec whose header "
            "gives the day and the time of the observation (DATE-OBS) and the telescope (TELESCOP, "
            "or OBSGEO-X/Y/Z).",
            "Images already in helioprojective coordinates (AIA, HMI and the other images of "
            "{File > Get data > Download solar images…}) open in **Solar XY**; the switch then shows them in RA/Dec.",
            "**Jy/beam** | **K** shows a radio image as brightness temperature (K, the Tb) or in its "
            "flux density. It needs an image in Jy/beam (or K) with the beam and the frequency in "
            "its header; otherwise it is greyed.",
            "Both are views of the file, which is not changed: switching back shows it as it is on disk.",
        )),
        Heading("The cursor"),
        Para("The **Cursor** block at the foot of the inspector follows the pointer over the image: "
             "**Pixel** (x, y), the position (**RA/Dec** or **Solar XY**) and **Value**, in the "
             "image's unit. Off the image it says **off the image**. A right-click on the image copies "
             "either: **Copy coordinates** (\"J2000 23h20m11.7s -4d08m37s\", as CASA takes them) or "
             "**Copy value**."),
        Tip("For a value to keep, such as the exact peak of a source, draw a region round it: the "
            "page **Measure** gives its **Peak** and where that is ([[regions]])."),
    )),
    Section("planes", "Images", "Cubes and differences", (
        Para("Two ways to choose what is shown of the data. Everything after it is of what is on "
             "screen: the value under the cursor, the statistics, regions, profiles and fits."),
        Heading("The planes of a cube"),
        Bullets((
            "An image with several channels or times (a cube) has a control of its own under it, "
            "beside the file buttons: **Channel 3 / 64 · 102.30 MHz**. Its arrows, or `,` and `.`, "
            "step to the previous and the next plane, with the view, the regions and the display as "
            "they are.",
            "Press the plane's name to go to another: type its number, its frequency (102.3 MHz), its "
            "wavelength (1400 Å) or its time (13:25:10). {Time > Go to a channel…} does "
            "the same.",
            "A cube of times has a [[timeline|timeline]] of them, at the channel shown: `Space` plays "
            "them, and the light curve is theirs. So has a cube of channels that is alone in its folder; its "
            "curve is a spectrum.",
            "The next image (`]`) opens at the same plane, if it has as many.",
            "In **K** all channels are converted by the factor of the first, as the status bar says; the "
            "flux density of a region is that of its own channel.",
        )),
        Heading("Difference images"),
        Para("{Combine} shows what changed: the image minus another one."),
        Bullets((
            "{Combine > Minus the image before} takes away the image before it in time, at the same "
            "frequency; {Combine > Minus the image some time before…} the one so many images or seconds "
            "before. In a cube of times that is the time before.",
            "{Combine > Minus the first image} takes away one and the same image: the first in time, or the "
            "one you choose with {Combine > Minus this image} or "
            "{Combine > Minus another image…}. {Combine > Divided by the first image} divides "
            "by it. The file list marks the base.",
            "The title names both: 13:25:05.6 minus 13:25:00.3 UTC. `[` and `]` go on from difference "
            "to difference, and {Combine > The image itself} shows the image itself again.",
            "The range is as wide below zero as above it, and leaves the few pixels that changed most "
            "beyond its ends; with **Full** it has them all. The middle of the colormap, a dark grey, "
            "is no change; the colormap list offers others, and grey, while a difference is shown. A "
            "ratio is shown on a logarithmic scale about 1. The range, stretch and colormap of the "
            "image come back with it.",
            "In **K** and **Solar XY** both images are converted first, and then compared. In RA/Dec, "
            "where the Sun moves by about 2.5′ an hour, the two are laid on each other by the Sun.",
            "An image that cannot be compared is shown itself, and the status bar says why: the "
            "first one, or one of another size, unit or pointing, or without the Stokes product. A base "
            "at another frequency is taken away all the same, and the title names both frequencies.",
        )),
        Tip("{File > Save image data > FITS…} saves the difference shown. Its header names the two "
            "images, and it opens as a difference again."),
    )),
    Section("composites", "Images", "Composite images", (
        Para("A composite shows several images in one picture, each at its place on the Sun: a burst at "
             "every frequency, radio sources over the extreme ultraviolet (EUV), the EUV disk inside a "
             "coronagraph's image."),
        Steps((
            "Open one of the images and press `C`, or the button with the three circles at the right end "
            "of the bar under the image. A card says what can be made of the image, and with which others.",
            "Press `Enter` for the first of its rows, or choose another with the arrow keys or a click. "
            "Where there is more than one way, the list at the right of a row has them.",
            "`C` shows the tab's own image alone, and the composite again. "
            "{Combine > Close the composite} ends it.",
        )),
        Heading("What can be made"),
        Bullets((
            "**All frequencies at this time**, each in a colour of its own. The others come from the "
            "image's folder, or from the FREQ_…MHz folders beside it: of each frequency the image nearest "
            "in time. **Other folder…** looks elsewhere. The channels of a cube are found in it.",
            "**Over an EUV image** and **Inside a coronagraph image** put a picture of the Sun under the "
            "image, and the corona round it: one that is open in another tab, the nearest in time from "
            "Helioviewer (fetched when you choose the row), or a file. The view goes to **Solar XY** for "
            "it, and back when the composite is closed. Over an image of the EUV, **Radio over it** does "
            "the same from the other side.",
            "**Contours of every frequency** leaves the image as it is, in its own colormap and range, "
            "and draws a contour of every frequency over it.",
            "**Three times** shows the image, one before it and one after it in red, green and blue: what "
            "stayed the same is grey, what changed has a colour.",
            "**Stokes I and V** shows Stokes I as brightness, and in colour how much of it is V: red where "
            "V is above 0, blue where it is below. The contours are those of V, at 5 times its noise.",
            "**Three EUV channels** shows three wavelengths of an instrument in red, green and blue, such "
            "as 211, 193 and 171 Å of AIA. Those that are not in the folder come from Helioviewer.",
            "**Choose images…** puts any files together with the image, and **The images of this page** "
            "those side by side in the tab ([[comparing]]): what they make follows from what they are of.",
        )),
        Para("A second row adds to what is there: choose the EUV image first and then the frequencies, or "
             "the other way round."),
        Heading("What the picture says"),
        Bullets((
            "The lowest frequency is red, the highest blue. An image has its colour from 10% of its "
            "peak on, over a picture of the Sun from 20%, or from 5 times its noise (σ) where that is "
            "more; the brighter the nearer to the peak, and a contour at 50%.",
            "Each image is scaled to its own peak, so that a weak source is seen beside a strong one: "
            "the key beside the picture has the peaks. Where several lie over each other the one "
            "nearest to its peak gives the colour, and the contours show the others. **One scale** "
            "draws all of them up to one brightness temperature instead, where every beam and "
            "frequency is known.",
            "The dashed circle is the Sun's limb, where no picture shows it. The dashed ellipses at the "
            "lower left are the beams, of more than three the largest and the smallest; where one is too "
            "large for the part in view, that is said under them.",
            "An image taken a little earlier or later than the title says has its offset beside its "
            "name (+0.7 s). That of a picture is in a warning colour from 10 minutes on, a "
            "coronagraph's from 30. A frequency without an image near in time is not drawn, and says "
            "**no image**.",
        )),
        Heading("The images one by one"),
        Para("**Layers**, in the **Display** tab, lists the images with their peaks; with the pointer on "
             "the image, with their values there."),
        Bullets((
            "The eye hides an image, and with `Alt` held down all the others. A click on its colour "
            "offers more colours, a right-click everything there is to do with it.",
            "A click on a row makes its image the tab's own, the one highlighted. The cursor, the "
            "statistics, the regions, a fit and the light curve are of that image, the same as without "
            "a composite, and say so.",
            "**Colour from** and **Contours at** set from what part of its peak an image is seen, and "
            "where its contours lie: type them (30, 50, 70 for three contours), or turn the mouse "
            "wheel over them. Their switches leave out the colours or the contours.",
            "**Add image…** goes back to the card, to add a picture or to tick other frequencies in the "
            "list at the right of a row: up to eight in colour, twelve as contours. **Reset** undoes "
            "what was changed.",
        )),
        Heading("From time to time"),
        Bullets((
            "`[` and `]` take every image of a composite to its next time, with the view, the colours "
            "and what is hidden as they are. `Space` plays it ([[timeline]]), and "
            "{File > Save video…} makes a video of it ([[videos]]).",
            "While the folder is followed, a new time is shown once its images are there, and an image "
            "that is written late joins the composite on screen.",
            "A picture from Helioviewer stays until there is a nearer one on this computer. **Nearest in "
            "time, from Helioviewer**, in the menu of its row, fetches the one of the time now shown.",
            "Colormap, stretch and range are those of the one image: they are greyed while the colours "
            "are on. Images without sky coordinates cannot be put together, nor can differences.",
        )),
    )),
    Section("navigation", "Images", "Moving around the image", (
        Heading("With the mouse"),
        Keys(_MOUSE[:4], "mouse"),
        Heading("With the keys"),
        Keys((
            ("+", "Zoom in"),
            ("-", "Zoom out"),
            ("R", "Reset the view: the whole image"),
            ("1", "Zoom to 1° × 1° about the middle of the view (an image with sky coordinates)"),
            ("Arrow keys", "Move the view"),
            ("H", "The Move tool"),
        ), "image"),
        Heading("With the buttons"),
        Para("At the left of the image, under the tools: **Whole image** (`R`), **The Sun** (its whole "
             "disk with a margin, wherever it is on the image), and the buttons to zoom out (`-`) and in "
             "(`+`) with the zoom level between them. A click on that offers more: 1° × 1° (`1`), the "
             "pixels one to one, and the view before. In a low window some buttons give way; their keys "
             "still work."),
        Bullets((
            "Scrolling, a middle-drag and a right-drag move the view whichever tool is chosen: also "
            "between the two clicks of the **Ruler** or the **Profile**.",
            "{View > Full screen|F11} gives the window the whole screen.",
            "The single-letter keys reach the image only when no text field has the keyboard: press "
            "`Esc` first.",
        )),
    )),
    # ------------------------------------------------------------ Measure and annotate
    Section("regions", "Measure and annotate", "Regions and their numbers", (
        Para("A region is a rectangle or an ellipse drawn on the image to measure what is inside it."),
        Steps((
            "Choose **Region** (`B`) at the left of the image, and on its card **Rectangle** or "
            "**Ellipse** (`E`), and drag on the image. Hold `Shift` for a square or a circle. Then the "
            "tool goes back to **Move**, unless **Keep drawing** is on.",
            "The page **Measure** opens with the region's numbers, of the pixels whose middles it holds: "
            "its **Flux density** where the image says enough for it, its **Peak** and where that is "
            "(**Show** marks it on the picture), **Mean**, **RMS**, **Standard deviation**, **Lowest**, "
            "**Sum** and **Pixels**. A click on a number copies it with all its digits. They follow while "
            "you drag the region, and the line at the foot of the window repeats the main ones.",
            "Click a region to select it: drag its line to move it, its handles to resize it and the "
            "round handle to turn it (`Shift`: in 15° steps). With **Region** in the hand the arrow keys "
            "move it by a pixel, with `Shift` by ten.",
            "To type where it is, its size and its angle, use the fields under its numbers, in RA/Dec, "
            "Solar XY or pixels: `Enter` moves the region. A click on its name changes that.",
            "`Delete` or `Backspace` removes the selected region and `Esc` deselects it; **Delete**, "
            "beside its name, does the same, and "
            "{Measure > Delete all regions} removes every region (Undo brings them back).",
            "`Ctrl+Z` undoes the last change to the regions, a deletion too, and `Ctrl+Shift+Z` "
            "makes it again.",
        )),
        Para("With more than one region, a table at the top of the page has them all, with their peak and "
             "flux density: a click selects one, a double-click on its name changes that, and **Copy** and "
             "**Save…** take all the numbers along, with the units (`Ctrl+C` in the table: those of the "
             "selected region). The names stand on the picture, too: {Measure > Names on the picture} takes "
             "them off."),
        Para("Under the region's numbers:"),
        Bullets((
            "**Fit a source**: a 2D Gaussian fitted in the region ([[measuring]]).",
            "**Histogram**: how many of its pixels have which value. It follows the region and the image. "
            "**Large…** opens it in a window of its own, with the number of bars and a Gaussian or Poisson "
            "curve.",
            "**Light curve**: the region measured in all images ([[time-series]]).",
            "**Copy**: its numbers, for a spreadsheet or a text.",
            "**Save…**: its pixels as an image, or the region as a file for CASA or DS9 ([[exporting]]).",
        )),
        Para("Regions stay when you step to the next file (`[`, `]`) and are measured again on it, so "
             "one box follows a source through a series; annotations stay too. On an image that another "
             "spacecraft took they lie on the same part of the Sun's surface. A region that is off "
             "the new image, or behind the Sun there, has no numbers, and has them again on the next image "
             "that reaches it. The window [[time-series|Light curves and spectra]] measures all the images at once."),
        Heading("The whole image"),
        Para("Under **Whole image**, the page **Measure** gives the same of the whole image, with the "
             "**Noise**, which is the RMS in the noise box, and the **Dynamic range**: the peak over that "
             "noise. **Move the box…** puts the box on the picture, to be dragged; **Back to the usual "
             "place** undoes that ([[display]])."),
        Tip("An exported figure is without the regions, unless you turn on **Regions** under **Shown** "
            "in {File > Save figure…}. For a box of another colour or with a label, use the "
            "**Annotate** tool ([[annotations]])."),
    )),
    Section("measuring", "Measure and annotate", "Fitting, profiles and the ruler", (
        Heading("Fit a source: a 2D Gaussian"),
        Steps((
            "Draw a region round the source, a little larger than it ([[regions]]).",
            Item("{Measure > Fit a source|Ctrl+G}, or **Fit a source** on the page **Measure**.",
                 "Measure > Fit a source"),
            "**Fitted source**, under the region's numbers, gives its flux density, its peak, its place and "
            "its size, as seen and without the blur of the beam, with their errors. The ellipse on the "
            "picture is where it is half as high as its peak.",
            "**Background** is **Fitted**, a constant one under the source, or **Zero**. **Left over** says "
            "how much of the values the fit does not explain.",
            "It is fitted anew when the region or the image changes. **Copy** takes the numbers along, with "
            "the pixel and the beam; **Remove** takes them and the ellipse away.",
        )),
        Para("The fit is CASA's imfit, run on the file's own pixels in the plane shown; a derived "
             "product is fitted as Stokes I. It takes every pixel of an upright box: that around the "
             "region, if this is an ellipse or turned."),
        Para("**Length** and **Width** are full widths at half maximum (FWHM). The angle goes from the "
             "north through the east, in Solar XY from solar north. The flux density is there for an "
             "image in K too, if it says its frequency; it is left out where the image does not say its "
             "beam or is in another unit."),
        Heading("Measure a distance"),
        Steps((
            "Choose **Ruler** (`L`) beside the picture.",
            "Click where the line begins and where it ends, or drag from one to the other (`Shift` keeps "
            "it level or upright, `Esc` gives up the first click). At the line stand its length and its "
            "position angle, from north through east; on an image with the Sun, the length in solar radii "
            "and megametres too.",
            "Drag an end, or the line itself, to change it; the arrow keys move it by a pixel, with `Shift` "
            "by ten. On the card over the picture, **Copy** copies what it measures, **Δx, Δy** draws how "
            "far it goes along the rows and the columns, and **Remove** (`Delete`) takes it away.",
        )),
        Heading("Plot a profile"),
        Steps((
            "Choose **Profile** (`P`), and **Along a line** or **Through a centre** on the card over the "
            "picture.",
            "Along a line: click its two ends, or drag from one to the other. Through a centre: click the "
            "centre, then drag an end to turn the cut or to make it longer. Its distances count from the "
            "centre, both ways.",
            "The panel **Profile** plots the values along the cut. It follows while you drag an end, and "
            "from image to image, and says the **FWHM** where there is one clear peak. **Gaussian** fits "
            "one, **Width** takes the mean across so many pixels, and **Position…** is for typing where "
            "the cut is, on the sky or in pixels.",
            "**Keep** leaves the curve in the plot, in grey, for the next ones to be compared with: of "
            "another cut, or of another image.",
            "**Copy**, or **Save** and **Data…**, gives the values with the pixel and the sky position of "
            "each point; **Figure…** saves the plot. **Over time…** shows the same line in all images of "
            "the folder ([[speeds]]).",
        )),
        Tip("The ruler's line and the profile's cut stay on the picture, and in an exported figure, when "
            "you go back to **Move** (`H`). To remove one, click it and press `Delete`; `Ctrl+Z` brings "
            "it back."),
    )),
    Section("time-series", "Measure and annotate", "Light curves and spectra", (
        Para("The window **Light curves and spectra** measures all the images of the folder, or all the "
             "planes of a cube of times: a curve for each region and one for the whole image. It stays open "
             "beside the main window, and the two follow each other. Over the plot stand the ways to look at "
             "it that these images can give; two of them, **Along a line** and **Position of the source**, "
             "are for what moves ([[speeds]])."),
        Steps((
            "Open an image of the folder, and draw a region round each source ([[regions]]).",
            Item("{Time > Light curves and spectra…|Ctrl+Shift+T} opens the window; **Light curve**, under the "
                 "numbers of a region, opens it on the curve of that region. It measures while you go on "
                 "working, and again by itself when you draw, move or delete a region, choose another "
                 "Stokes product, or go to another folder, pane or tab.",
                 "Time > Light curves and spectra…"),
            "Choose under **Value** what the curves show: **Peak**, **Mean**, **Flux density**, **Peak "
            "brightness temperature**, **RMS**, where the peak is, and more. The regions on the picture "
            "have the colours and the names of their curves meanwhile.",
        )),
        Heading("What is measured"),
        Bullets((
            "The first line says it: of what, in which images, at which frequencies, from when to when. "
            "**Change…** beside it chooses a part of the times, one of the frequencies, or another image.",
            "Where each frequency has a folder of its own beside the others, named for it "
            "(FREQ_110.74MHz), the list **Frequency** there offers all of them, and says how many images "
            "they are and how long that takes. **Stop** keeps what is measured; **Go on** measures the rest.",
        )),
        Heading("Light curves"),
        Bullets((
            "The mark is at the image on the picture. Drag it along, or click a point, and the main window "
            "goes to that image. The left and right arrow keys step from image to image, `Home` and "
            "`End` go to the first and the last, and `Space` plays them.",
            "Rest the pointer on the plot for the values of all the curves there. The tick before a "
            "curve's name hides it, or shows it again.",
            "Drag over the plot, turn the wheel, or type a time under **Change…**, and only the images of "
            "that time are measured and shown. **Show all times**, or a double-click on the plot, takes "
            "them all again.",
            "**Divided by the median** shows each curve over its median in the time shown, to compare how "
            "much they change.",
            "An image with more than 10 times the value of those before and after it is mostly a broken one. "
            "It sets no scale: a small triangle at the edge marks it, and the last line says which it is. "
            "**Show it** takes it in, where it is a burst after all.",
            "**Regions follow the Sun**: the Sun moves through images in RA/Dec, and each region with "
            "it. Off, the regions stay at the same pixels, and are not measured in images of another size. "
            "EUV cut-outs that go along with the Sun's rotation keep them at the same pixels, too: there "
            "that is the same active region.",
        )),
        Heading("Several frequencies"),
        Bullets((
            "Images at several frequencies have a curve for each, of the region chosen under **Region**.",
            "**Spectrum** shows the value against frequency, in the images of **This time**, the one on the "
            "picture, or as the **Mean of all**, with a **Power law** through the points and its index "
            "under each curve's name. Drag over the plot, or type two frequencies, for the band it "
            "goes through.",
            "A cube has a spectrum of its channels; click one to show it ([[planes]]).",
        )),
        Heading("Dynamic spectrum of a region"),
        Para("With several frequencies and several times, **Dynamic spectrum** shows the value as the "
             "colours of a map, time across and frequency up: of the whole image, or of the region "
             "chosen under **Region** alone, so that two sources seen at once have a dynamic spectrum "
             "each."),
        Bullets((
            "Click on it, and the main window shows the image of that time and frequency. The ring is "
            "at the image on the picture. The up and down arrow keys go to the next frequency.",
            "**Logarithmic** shows what is faint beside a burst. **Divided by the median**, what stays "
            "the same at a frequency fades.",
            "**Open in the dynamic spectrum viewer** takes it there, for drift rates, profiles, and to "
            "take out interference and the background ([[spectrum-viewer]]). **Save numbers…** writes it "
            "as FITS for that viewer, or as a table.",
        )),
        Heading("Save the numbers, or a figure"),
        Bullets((
            "**Save numbers…** writes the numbers shown, or those of every value, as a table (CSV) "
            "whose first lines say what was measured, in which files and how.",
            "**Save figure…** (`Ctrl+S`) shows the plot as it will be in a paper or on a slide, and writes it.",
            "**Copy** (`Ctrl+C`) puts the numbers shown on the clipboard, for a spreadsheet.",
        )),
        Tip("The images are measured as the main window reads them: with **Fast load** on, at its "
            "reduced resolution. Of a difference, the images themselves are measured."),
    ), "other"),
    Section("speeds", "Measure and annotate", "Speeds and places of a source", (
        Para("Two pages of the window **Light curves and spectra** ([[time-series]]) follow what moves "
             "through the images: **Along a line** that you draw, and **Position of the source**, which "
             "finds the source in each image. Their speeds are those in the plane of the sky: what moves "
             "towards us or away is faster."),
        Heading("Along a line"),
        Steps((
            "Press **Draw a line on the picture** and click the points of a line along the way of what "
            "moves; a double-click or `Enter` ends it. A straight one can be dragged in one go, and "
            "the line of the **Profile** tool counts as well ([[measuring]]).",
            "The map has the time across and the distance along the line up, so that what moves is a "
            "slanted streak. Drag along a streak: its slope is the speed, in km/s with its error.",
            "Drag an end of a speed's line to put it right. The cross beside a speed takes it off the "
            "map, as `Delete` does the one clicked last.",
        )),
        Bullets((
            "Under **Value**, **Running difference**, each image minus the one before, brings out what "
            "moves; with **Divided by the median** what stays the same fades.",
            "**Width** averages that many pixels across the line, for less noise. The distance is in "
            "**arcsec**, **R☉** or **Mm**.",
            "The place under the pointer on the map is marked on the line on the picture, and the other "
            "way round.",
            "Drag a point of the line on the picture, or all of it, for another map. The speeds along "
            "the line before go with it; `Ctrl+Z` brings both back.",
            "With **Choose a time range** a drag over the map chooses a part of the time, not a speed.",
        )),
        Heading("Position of the source"),
        Steps((
            "Draw a region that holds all the places the source goes to ([[regions]]). Without one it "
            "is the brightest source of the whole image that is followed.",
            "Choose under **Value** what to plot: the **Distance from Sun centre**, the "
            "**Position angle**, **Solar X** or **Solar Y**, a size, or the **Peak**.",
            "Choose **Centroid**, that of what is brighter than half the peak, or **Gaussian**, one that "
            "is fitted to the source.",
            "With **Straight line** on, the slope of each curve stands under its name, and how fast and "
            "in which direction the source moves. **Show on the picture** draws its places there, "
            "coloured by their time.",
        )),
        Bullets((
            "**Against** **Frequency** it has the places at each frequency, at the time on the picture: "
            "how far out a burst is at each.",
            "A size is **without the beam**, where the images say theirs; 0 is a source no wider than "
            "the beam.",
            "Where nothing is 5 times as bright as the noise in the noise box there is no point.",
            "The errors are those of the noise alone. The ionosphere, which can displace the Sun by far "
            "more in a low-frequency image, is not in them: {Tools > Move the Sun to its place…|Ctrl+P} "
            "puts it back ([[tools-menu]]).",
            "**more than one source?** under a curve's name: the brightest one is now here, now there; "
            "draw a region round one of them. **source larger than the region**: it goes on beyond it; "
            "make the region larger.",
        )),
        Tip("**Save numbers…** also saves the speeds alone, with their errors and what they were measured "
            "on."),
    ), "other"),
    Section("contours", "Measure and annotate", "Contours", (
        Steps((
            "Turn on **Contours** under **On the picture**, on the page **Display**: the image gets "
            "contours of its own brightness, drawn at once.",
            Item("The sliders beside it open a card: what the contours are **Of**, at which **Levels**, and "
                 "how the **Line** looks. Every change shows as you make it.", ("button", "Contour settings")),
            "**All settings…**, under the card, opens the window **Contours**. It stands beside the picture; "
            "**Done** closes it, **Cancel** gives back the contours of before.",
        )),
        Heading("In the window Contours"),
        Bullets((
            "The list has up to 10 sets of contours at once. **Add** one **Of this image** or **Of another "
            "image…**, or **A copy of this set**, **Remove** one, or untick one to hide it. What is under the "
            "list is of the set that is chosen in it.",
            "**Of**: **This image** (of a difference, the image itself) or **Another image…** (another "
            "frequency or instrument, say), its **Channel** or time if it is a cube, and its Stokes product. "
            "With **The nearest in time follows**, its contours are of the one of its folder that is the "
            "nearest to the image shown; the key says when that was taken.",
            "**Levels**: numbers with commas between, in **% of peak** (of the largest value), in **× noise**, "
            "or **Values** in the unit of the image.",
            "**Below zero**: the levels there go with those above zero until you type others, with or without "
            "their minus.",
            "**Noise**: where it is measured, in **The image's noise box** or in a box of the set's own.",
            "**Key**: what the picture says of the contours, in which **Corner**, **With the levels** or "
            "without.",
            "**Large images**: how much of another image is drawn, and whether fewer pixels are enough, "
            "which is faster.",
        )),
    )),
    Section("annotations", "Measure and annotate", "Annotations", (
        Para("Annotations are text, arrows, boxes and ovals on the image, for figures. Unlike "
             "regions, they are drawn in exported figures."),
        Steps((
            "Choose **Annotate** (`A`) at the left of the image: its card over the picture has what "
            "it can draw.",
            "Pick **Text**, **Arrow**, **Box** or **Oval** there, a colour, and a size (**S**, **M** or "
            "**L**).",
            "Text: click where it goes, type, and press `Enter` (`Esc` drops it). Arrow: drag from its "
            "tail to its head (`Shift`: in steps of 15°). Box and oval: drag (`Shift`: a square or a "
            "circle).",
            "Click an annotation to select it, with `Shift` one more, and drag it, or its handles; the "
            "arrow keys move it by a pixel. The colour and the size go to what is selected. "
            "Double-click a text to type it anew, anything else (or `Enter`) for what it can be set "
            "to; `Delete` removes it.",
            "**Done**, or `Esc`, ends the tool. The tool **Move** takes hold of an annotation, too.",
        )),
        Bullets((
            "**Properties…**, on a right-click or under the card's three dots, has the exact position, "
            "size, colour, line, font and fill, in the coordinates that the axes show. It acts at once; "
            "`Esc` takes back what was changed there.",
            "**Solar radii** draws dashed circles from 1 to 10 R☉ round the Sun.",
            "**Dark edge**, in the menu of the colours, is the thin line round an annotation that has it "
            "seen on any picture (**Light edge**, round a dark colour).",
            "{Measure > Annotate} has the same commands: {Measure > Text|Ctrl+T}, "
            "{Measure > Arrow|Ctrl+Shift+A}, {Edit > Undo|Ctrl+Z} and "
            "{Edit > Redo|Ctrl+Shift+Z|Ctrl+Y}.",
        )),
        Tip("`Ctrl+Z` undoes up to 100 changes to the annotations, the regions, the ruler and the "
            "profile, deletions too. They stay when you step to the next file; their history starts "
            "afresh after a switch between RA/Dec and Solar XY."),
    )),
    Section("comparing", "Measure and annotate", "Comparing images", (
        Para("Two ways to look at several images: tabs, one image each ([[opening]]), or several "
             "images side by side in one tab."),
        Heading("Side by side"),
        Steps((
            "Choose a layout near the right end of the bar under the image: **One image**, **Two images "
            "side by side**, **Up to four images in a grid** or **Up to six images in two rows of "
            "three**.",
            "An empty pane offers **Add image…**, or takes a file dropped on it.",
            "Click a pane to make it the active one: the top bar and the inspector then show and set "
            "its image, and `[` `]` step through its folder.",
        )),
        Para("The menus work on the active pane too: {Measure > Fit a source} fits in it, and "
             "{Edit > Copy picture} copies it. {File > Save figure…} saves that pane, or all of "
             "them as one figure ([[exporting]])."),
        Heading("What is kept in step"),
        Bullets((
            "The link button in the bar under the image names the panes that follow each other. "
            "Click it to choose what they share: **Zoom & pan** and **Cursor crosshair** at first. "
            "Turn on **Frame stepping** for `[` `]` `{` `}` in one pane to take every linked pane "
            "along, each to its own image nearest in time (images of another hour go one by one), "
            "and to play them together ([[timeline]]). **Intensity range** gives a range set in one "
            "pane to the panes showing the same Stokes product in the same unit. **Sync all** brings every pane "
            "back in.",
            "The link button in a pane's header lets that pane go its own way.",
            "Panes follow each other only within one frame: a pane in the other frame shows **Other "
            "frame** (switch it with **RA/Dec** | **Solar XY**), and one showing another part of the "
            "sky shows **No overlap**.",
            "A region drawn in one pane is drawn in the panes that follow it, at the same place on the "
            "sky.",
            "The **Compare** tab of the inspector turns **Axes**, **Colorbar**, **Solar disk**, "
            "**Coordinate grid**, **Sun grid** and **Scale bar** on or off in every pane. **Apply to "
            "all panes** (there, and in the **Editing** row over the inspector's tabs) gives every "
            "pane the active pane's colormap, stretch, gamma and overlays with their settings (not "
            "its contours), and its range where the Stokes product and unit match. A difference and "
            "a composite have colours of their own, which stay.",
        )),
        Heading("The values side by side"),
        Para("The line at the foot of the window gives the value under the pointer in "
             "each pane, and the **Compare** tab's **Region** and **Image** tables put the panes' "
             "statistics side by side."),
    )),
    # ------------------------------------------------------------ Save and convert
    Section("exporting", "Save and convert", "Exporting", (
        Heading("A figure"),
        Para("{File > Save figure…|Ctrl+S|Ctrl+E} shows the figure as it will be in the file, and "
             "beside it what there is to choose. The image on the screen stays as it is, and the "
             "choices are there again the next time."),
        Bullets((
            Item("**Size**: **As on screen**, **Paper, one column** (88 mm), **Paper, two columns** "
                 "(180 mm), **Slide, 16:9**, or a **Width** and a **Height** of your own. The text has "
                 "the size that suits it, 8 pt in one column and 18 pt on a slide; change it in "
                 "**Text**.", "File > Save figure…"),
            "**Look**: **Paper** is black on white and **Screen** light on dark, whatever the theme "
            "of the window. **Transparent background** is for a slide of another colour.",
            "**Shown**: what is over and round the image can be left out, and the **Regions** put in, "
            "which are off at first. **Overlays** are the grids, the solar disk, the scale bar, the "
            "contours, the annotations, and the ruler's and the profile's lines "
            "([[measuring]]). A composite ([[composites]]) has its key beside it: all of it, or in a "
            "narrow column what leaves room for the picture.",
            "**File**: PDF for a paper and SVG for a drawing program, where text stays text and the "
            "image keeps its own pixels; PNG or TIFF with a **Resolution**. A name ending in .eps, "
            ".jpg or .webp gives such a file.",
            "**What**, with several images in the tab ([[comparing]]): **This image**, or all of them as "
            "one figure, with **Letters** in the corners if you like. What the images share is there "
            "once: the names of the axes, the numbers of the same field, and the colorbar where their "
            "ranges agree.",
        )),
        Heading("To the clipboard"),
        Bullets((
            Item("{Edit > Copy picture|Ctrl+C} copies the image of the active pane as you see it, with "
                 "its regions and twice as sharp as on the screen, to paste into a mail or a slide. "
                 "**Copy** in the window of {File > Save figure…} copies the figure as chosen there.",
                 "Edit > Copy picture"),
            "{Edit > Copy as Python} copies a short script that draws the same figure from the file, "
            "with astropy and Matplotlib: the Stokes product, the range, stretch and colormap, the "
            "part in view, the beam, the contours, the regions and the annotations. It is there to be "
            "changed. Of a CASA image it needs casatools too. Where a script cannot draw what is shown, "
            "such as a difference, a composite, a converted view or the Sun grid, the command is greyed "
            "and says so.",
        )),
        Heading("The image's data"),
        Para("{File > Save image data} writes the image as a new file, beside the one it was opened "
             "from unless you choose another folder (for a folder of images, see [[tools-menu]]):"),
        Bullets((
            "{File > Save image data > FITS…|Ctrl+Shift+F}: the image as FITS, with every Stokes "
            "plane and channel (a FITS file is copied as it is). With the **K** or **Solar XY** view "
            "on, the converted image is saved; of a difference, the difference shown; of a composite, "
            "the tab's own image.",
            "{File > Save image data > CASA image…}: the same as a CASA image (a folder ending in "
            ".image), always in RA/Dec: CASA images have no Solar XY. This needs CASA.",
            "{File > Save image data > This channel of the cube…}: the channel or the time shown, alone, with "
            "its own frequency and beam, as FITS or as a CASA image.",
            "{File > Save image data > FITS in Solar XY…|Ctrl+H}: a FITS file in Solar X and "
            "Solar Y, solar north up, of the Stokes product shown alone. The image must say on which "
            "day and at what time it was observed (DATE-OBS), and where the telescope was, or name "
            "one CASA knows.",
            "{File > Save image data > FITS in K…}: the image in kelvin (the Tb), "
            "from its beam and frequency, with every Stokes plane.",
        )),
        Heading("A region"),
        Bullets((
            "{File > Save image data > The part in the region…|Ctrl+Shift+S}: the image's pixels in the selected "
            "region, in every Stokes plane, as FITS or as a CASA image. Round an ellipse or a turned "
            "box the pixels are blank.",
            "{File > Save regions > The selected one, for CASA…|Ctrl+R}: the region as a CASA region file "
            "(.crtf), for CASA tasks such as imstat. Drawn on a converted **Solar XY** view, it is "
            "saved in RA/Dec, to use on the image itself.",
            "{File > Save regions > The selected one, for DS9…}: the same for SAOImage DS9 (.reg).",
            "**Save…** under the region's numbers has these too. Draw the region first ([[regions]]).",
            "{File > Save regions > All regions…} saves all the regions in one file, for CASA or DS9, in "
            "RA/Dec or pixels, for DS9 in Solar XY too, and {Measure > Regions from a file…} puts the "
            "rectangles and ellipses of such a file on the image, whatever coordinates they are in: so "
            "does dropping the file on it. What it has besides is counted and said.",
        )),
    )),
    Section("tools-menu", "Save and convert", "The Tools menu", (
        Para("The **Tools** menu makes new image files from others, and has a calculator. The images "
             "themselves stay as they are: what you get are new files."),
        Bullets((
            Item("{Tools > Convert files…} makes them of the image shown, of the images of its folder, or of "
                 "files that you choose: in **K** (brightness temperature) or **Jy/beam**, in **Solar XY** or "
                 "**RA/Dec**, with each Stokes plane in a file of its own, as FITS files or as CASA images. "
                 "Several of these can be done in one go. CASA images are always in RA/Dec.", "Tools > Convert files…"),
            Item("{Tools > Move the Sun to its place…|Ctrl+P} makes images whose coordinates have the "
                 "Sun where it was in truth: the ionosphere, or a calibration without a good position, "
                 "leaves it beside its place. A ring stands there, and the window says how far the "
                 "Sun is from it.", "Tools > Move the Sun to its place…"),
            "{File > Save video…} makes a video of a series of images: see [[videos]].",
        )),
        Heading("Move the Sun to its place"),
        Bullets((
            "**Find the Sun by**: **Gaussian fit** or **Centre of mass**, of all that is brighter than the "
            "**Threshold**; or **By hand**: drag the image until the Sun is in the ring, or press the arrow "
            "keys. **Before** and **After** show the image as it is, and as it will be.",
            "Of several images **Find it in** says by which shift they move: **This image** is the one shown, and "
            "the others, which must have its size and pixels, move as it does; with **Each image** "
            "each moves by its own shift. ‹ and › go to the next one, and **Another…** finds the Sun in an image "
            "that need not be one of them. Take a quiet one: a burst draws the fit away, and the window says so.",
            "**Put the Sun in the middle** moves the pixels too, which leaves an edge blank. Without it "
            "only the coordinates change.",
        )),
        Heading("Solar radio calculator"),
        Para("{Tools > Solar radio calculator…} stays open beside the image. What the image says of itself, "
             "its frequency, its beam and its time, stands in the fields and goes along from image to image: "
             "**Of the open image** is written under them. Type any value instead, and the others follow; a "
             "click on the line under it brings the image's back. Point at a value to copy it. The tooltips "
             "name the source of every formula."),
        Bullets((
            "**Plasma frequency, density and height**: the electron density that a frequency means, and the "
            "height it comes from in a density model of the corona, or the other way round.",
            "**Drift and speed of a burst**: how fast its source moves, from two points of its lane or from "
            "a drift rate.",
            "**Beam and brightness temperature**: between Jy/beam and K for a beam, and what a baseline resolves.",
            "**The Sun on a day**: its distance, its radius on the sky, and how it is turned (P, B0 and L0).",
            "**Lengths on the Sun**: between seconds of arc, km and solar radii on that day.",
            "**Magnetic field and gyrofrequency**, and **Solar flux units**.",
        )),
        Heading("In the windows for a folder"),
        Bullets((
            "At the top of **Convert files** and of **Move the Sun to its place** stands what they work on: "
            "**This image**, **This folder** or **Chosen files**. **Change…** has another folder, or only "
            "some of its files (*.fits, say).",
            "Under **You will get** are the names of the new files before anything is written, about how "
            "large they are together, and how long it takes. **Save in** is their folder, and in **Names** "
            "* stands for the name of each image. Images that an earlier run made are left out.",
            "**Stokes** is there for images that have more than Stokes I: all planes in one file, one file "
            "for each of them, or only one.",
            "If some of the new files are there already, you are asked once whether to replace or to "
            "skip them. Skip them to go on with a run that was stopped.",
            "During a run the list says what has become of each image, and **Stop** keeps those that are "
            "done. Then **Show in folder** shows them, and **Open in a new tab** opens the first of them. "
            "If an image could not be converted, the reason stands beside it, and **Try again** works on "
            "those alone.",
        )),
    )),
    Section("videos", "Save and convert", "Videos", (
        Para("{File > Save video…} makes a video (MP4, WebM, GIF, AVI or PNG frames) of a series "
             "of images."),
        Steps((
            "Open an image of the series and set it up in the main window: colormap, stretch, "
            "range, contours, what lies on the picture, and the part of it in view.",
            Item("Open {File > Save video…}: the window begins with the images of that image's "
                 "folder, shown as it is, and with the part of the strip that is marked. If the main "
                 "window shows something else later, a line says so: **Take it over** brings that.",
                 "File > Save video…"),
            "What most videos need is in the rows at the right: **Times** (from, to, every image or "
            "one of every few), **Shows** (**As on screen**, **Whole** or **A part**), **Brightness** "
            "(**Same for all** or **Each its own**), **Speed**, **Size**, **In the picture** (the time, "
            "the colorbar, a light curve) and **Save as**.",
            "The blocks under them have the rest, and say what is set in them: **Colours**, "
            "**Coordinates and unit**, **Part of the image**, **Overlays**, **Light curve**, "
            "**Contours**, **Difference**, **Leave out images** and **File** (its format, quality and size).",
            "The preview at the left shows a frame as it will be written; the slider under it goes "
            "through the frames. Drag a box on it, or use its zoom buttons, to choose the part of the "
            "image that the video shows.",
            "Press **Save video** (Ctrl+Enter).",
        )),
        Bullets((
            "**Change…**, beside the images' name at the top, chooses others: **A folder** (one frame "
            "for each of its **Files**, **In order of** their time or name), **One image** (the same in "
            "every frame, the frames following the first contours that are of a folder) or **The "
            "composite** (the main window's, at the time of each image: [[composites]]), and the "
            "**Stokes** product.",
            "Opened again on the same view, the window goes on with the settings it closed with; on "
            "another one, with those of the text over the image, the size and the file. In **Settings**, "
            "**Save settings…** keeps every setting in a file, **Load settings…** brings them back, and "
            "**Reset…** starts anew.",
            "**Same for all** keeps the brightness from changing from frame to frame.",
            "A cube makes a video of its channels or its times; of several cubes each frame has the "
            "plane shown.",
            "**On** (in the card of **Change…**) can take the images from a server, over the main "
            "window's connection ([[remote]]).",
        )),
    )),
    # ------------------------------------------------------------ Other windows
    Section("spectrum-viewer", "Other windows", "Dynamic spectrum viewer", (
        Para("A window of its own for dynamic spectra (how bright the Sun is at each radio frequency "
             "over time) in FITS files: to look at them, take interference out of them and measure "
             "bursts (to make one from Measurement Sets, see [[create-spectra]]). It has menus of its "
             "own: the menu paths on this page are the viewer's, not the main window's."),
        Bullets((
            Item("{Tools > Dynamic spectrum viewer} opens it; a spectrum opened in the main window "
                 "({File > Open…}, {File > Open recent}, a "
                 "drop) goes to it too.", "Tools > Dynamic spectrum viewer"),
            "In the viewer, {ds:File > Open…|Ctrl+O} and {ds:File > Open from a server…|Ctrl+Shift+O} "
            "open a spectrum, or drop a file on the window. Without one it offers the ways to one: "
            "to open, to download, to create, or **Try an example**. If the file holds several "
            "images (the planes of a Stokes cube, the noise), {ds:View > Data shown} chooses among them.",
            "{ds:View > Spectrum information…|Ctrl+M} says in words what the file is of and how it was made, "
            "and has every line of its headers, with one search over both.",
        )),
        Heading("Move through time"),
        Bullets((
            "In the bar under the spectrum, **Whole file** shows all of it, **Pages** a page of a set "
            "length at a time (`[` and `]` turn the pages), and **Time range** what is between two "
            "times (`Ctrl+T`).",
            "The strip under the spectrum shows the whole file, the part in view outlined: click or "
            "drag on it to move, or drag an edge of the outline to show more or less.",
            "The viewer's {ds:View > Go to time…|Ctrl+G} puts the cursor in the box **Go to time…** at "
            "the right of that bar: type a time (UTC) and press `Enter`.",
            "`+` and `-` zoom and `R` shows everything again. The wheel zooms at the pointer, over an "
            "axis along that one only, and the middle button moves the spectrum with any tool.",
            "The viewer's {ds:View > Frequency axis} lays the frequencies on a **Linear** or a "
            "**Logarithmic** axis (**Automatic** at first).",
        )),
        Heading("Tools"),
        Bullets((
            "**Move** (`H`, or `Esc` from any other): drag to move, scroll to zoom. **Mask** (`M`): "
            "drag a box over what to hide. **Keep** (`K`): drag a box over what is never to be taken "
            "for interference, such as a burst. Over the spectrum a card says what to do next.",
            "To remove a mask or a Keep box, click it with the tool **Mask** or **Keep** and press "
            "`Delete` (the viewer's {ds:Edit > Remove the selected box}); `Esc` deselects it.",
            "**Profile** (`P`): click for the light curve at that frequency and the spectrum at that "
            "time. Their window follows the next clicks, and what cleaning changes, until **Follow "
            "the clicks** is switched off; **Save CSV…** saves the values, **Save figure…** the curve as a figure.",
            "**Drift** (`D`): click where a burst begins, then where it ends, for its drift rate, the "
            "heights it began and ended at and the speed of its source, in Newkirk's model of the "
            "corona. The panel's **Measured** keeps it: **Copy** takes it as text, **Save…** as a table.",
            "**At this time**, at the foot of the panel, opens what there is of the time under the "
            "pointer elsewhere: **Solar activity**, **Helioviewer** and, if the viewer was opened from "
            "SolarViewer, its **Image**: the one that was being taken then, or the nearest to it, at "
            "the frequency nearest to that of the pointer. It is looked for among the images of the "
            "current tab's folder, or of the FREQ_…MHz folders beside it, and of a cube the channel. "
            "Where there is none of about then, the viewer says of when they are. A click on the "
            "spectrum holds the time; `Esc` lets it follow the pointer again.",
            "The other way round, a line stands at the time of the image on screen in SolarViewer, "
            "with a mark at its frequency, and moves along as you step or play. Drag it, and "
            "SolarViewer's images pass as you go. The viewer's {ds:View > Follow the image} moves the "
            "part of the spectrum shown along with it, {ds:View > Image position} takes the line away.",
        )),
        Heading("Clean and save"),
        Bullets((
            "In the panel at the right, **Remove interference and background** takes out what "
            "transmitters on the ground add and the steady background of each channel, from "
            "**Gentle** to **Strong**. Its **Steps** switch each of the two alone, choose whether the "
            "background is divided out or subtracted, and say what is masked; **Settings…** has what "
            "counts as interference and what comes in its place. A strong burst can begin as steeply as "
            "interference does: if the panel says so, **Leave sharp edges in** puts its front back.",
            "**Colours** and **Range** set the colormap, the stretch and the values it runs between. "
            "A file opens on **Auto**: channels with interference do not count, so that bursts show.",
            "The viewer's {ds:Clean > Compare with the original|Ctrl+Shift+C} shows both side by "
            "side, and its {ds:Edit > Undo|Ctrl+Z} undoes the last change to the masks or Keep boxes "
            "({ds:Edit > Redo|Ctrl+Y} does it again). {ds:Clean > Revert to the original} takes all "
            "the cleaning off, until {ds:Edit > Undo}.",
            "The viewer's {ds:File > Save cleaned FITS…|Ctrl+S} saves the cleaned spectrum, and its "
            "{ds:File > Save figure…|Ctrl+E} the part in view, as a figure for a paper or a slide "
            "([[exporting]]). The masks and Keep boxes are kept for each file, and come back when it is "
            "opened again; {ds:Clean > Save masks…} and {ds:Clean > Load masks…} carry them to another file.",
        )),
    ), "other"),
    Section("create-spectra", "Other windows", "Making dynamic spectra", (
        Para("A Measurement Set holds radio data before images are made of it. {Tools > Dynamic spectra from "
             "Measurement Sets…} makes a dynamic spectrum of one or many, a FITS file with the brightness "
             "over time and frequency, on this computer or on a server that has the data. The computer "
             "that does the work needs python-casacore. Large data can take hours: the window says before "
             "the run what you will get, and about how long it takes."),
        Steps((
            Item("**Run on** says where the data is: **This computer** or **Server**. The main window's "
                 "server is used by itself when it signs in with a key or the SSH agent; otherwise "
                 "**Connect…** signs in to one, and **Change…** goes over to another.",
                 "Tools > Dynamic spectra from Measurement Sets…"),
            "**Data** is the folder of Measurement Sets, or one of them: choose it, drop it on the window, "
            "or type or paste its path and press `Enter`. The window reads what the data holds, and from "
            "then on the large part says what you will get with the settings as they are.",
            "**Time bin** and **Frequency bin** are the steps of the spectrum. The time step of the data is "
            "told under the first: a shorter bin leaves blanks. **Auto** makes one channel of each subband "
            "from 16 subbands on; with fewer it keeps every channel, averaged to 2,048 at most.",
            "**Baselines** are the pairs of stations that count: those of some lengths, all of them, or "
            "none, which makes the spectrum from the autocorrelations. **Product** is Stokes I, the usual "
            "one for solar bursts, or one correlation of the data.",
            "**Save as** is the FITS file to write: a name alone goes into the folder of the data.",
            "The rest is right for most data. **Range and averaging** takes a part of the frequencies or "
            "of the times (a time of day, %%13:20%%, is enough). **Files** has the plot beside the FITS file "
            "and, on a server, whether both are copied to this computer. **How it runs** has the **CPUs** "
            "and the **Read block**, the data that each of them reads at a time: about three times as much "
            "memory is used for it, so lower one or the other if memory runs short. On a server, it is also "
            "the choice between **Run now** and a **Slurm job**, of which the window recommends one.",
            "Press **Create dynamic spectrum**. The window says how far it is, and **Stop** ends it. When it "
            "is done, its plot is shown, and **Open it** opens the spectrum in the dynamic spectrum viewer. "
            "What the run reported is under **Log**.",
        )),
        Tip("A job on a server goes on when the window is closed or the connection is lost: the next "
            "time, the window says how it stands, and **Follow it** or **Get the result** goes on with it."),
    ), "other"),
    Section("remote", "Other windows", "Images on a server", (
        Para("SolarViewer can open images that are on another computer, over SSH, as if they were "
             "here: only what you open is copied to this computer, and kept."),
        Steps((
            Item("{File > Connect to a server…|Ctrl+Shift+R}, or **From a server…** on the page of an "
                 "empty tab.", "File > Connect to a server…"),
            "Type the **Address** of the server, your **User name** there and your **Password**, as for "
            "ssh, and press **Connect**. **Use a key instead** signs in with a key: any of this "
            "computer, or the file you name. The address can be a name of your %%~/.ssh/config%%: its "
            "address, user, keys and gateways are then used as ssh uses them. A click on one of the "
            "**Saved servers** connects at once.",
            "The first time you are asked whether it is the right computer: compare the key it shows "
            "with the one its administrators give. A server that wants more than a password or a key, "
            "such as a code, asks for that in a small window.",
            "Its files are shown in a window like **Open…**, with the times and frequencies of the "
            "images. Choose an image, or a folder of images, and press **Open**.",
            "`[` and `]` step through the images of the server's folder. Each is fetched once, and "
            "again only if it has changed there; reloading an image looks for that too.",
        )),
        Bullets((
            "The name of the server is at the right of the status bar while you are connected. A click "
            "on it, or {File > Server}, has what can be done with it: **Open from the server…**, "
            "**Create a dynamic spectrum there…**, **Connect to another server…** and **Disconnect**.",
            "{File > Open…|Ctrl+O} begins with the files of this computer. The switch at its top "
            "goes over to the server's and back (`Ctrl+Tab`).",
            "**Save this server**, under **Port, gateway and name**, keeps it for next time; **Test "
            "connection** tries without connecting. **Remember it on this computer** keeps the password, "
            "or the passphrase of a key, in the keyring of your system, if the Python package keyring is "
            "installed. Turned off, it is forgotten at once.",
            "If the connection is lost, SolarViewer connects again by itself, and a line over the image "
            "says so, with **Connect again**. If the server no longer accepts the sign-in, that line "
            "asks you to sign in again.",
            "The path field shows where a server's image is, as %%me@server:/folder/image.fits%%. "
            "While connected, a path typed or pasted like that opens too.",
            "The copies stay on this computer until you clear them: **Clear…** in the window of the "
            "server's files, or {Edit > Storage…}.",
            "**Save video** can take its images over the same connection. The "
            "dynamic spectrum viewer's **Open from a server…** and **Dynamic spectra from Measurement Sets** "
            "connect to the same server by themselves when you sign in with a key, or with a password that "
            "is remembered; otherwise they ask for the password again.",
        )),
    )),
    Section("activity", "Other windows", "Solar activity", (
        Para("What the Sun did on a day: flares, radio bursts, CMEs, active regions and indices, "
             "context images and radio spectra, from NOAA's and other archives. It needs the "
             "network; a day fetched once opens again from the disk, offline too."),
        Bullets((
            Item("{File > Get data > Solar activity}, or **Solar activity…** on the page **Info**, opens "
                 "it at the time of the image shown (without one, on yesterday). A day not fetched before "
                 "is fetched at once, its radio spectra when their page is opened.",
                 "File > Get data > Solar activity"),
            "At the top, the arrows (`Alt+Left`, `Alt+Right`) and the date change the day, and a time typed "
            "after the date, as %%2023-03-10 13:25%%, is marked. `F5` asks the archives for the day once "
            "more, and **What is this?** says what the words on a page mean.",
            "The line under them says what was on at the time marked, or what is known of an event, and "
            "leads on from there: to your own image nearest to it, to [[helioviewer|Images of the Sun]], "
            "to the data, and from a radio burst to **Its spectrum**, as a station of e-CALLISTO saw it.",
            "The band lays the whole day on one time axis: the GOES X-ray curve and lanes of events. "
            "Click it to mark a time, drag across it to zoom, double-click it for the whole day; `[` and "
            "`]` go to the previous or next event.",
            "The time marked is that of all pages: the tables scroll to the nearest event, and **Images** "
            "has the images nearest to it.",
            "The pages: **Events**, **Radio spectra** (the day's spectra from many observatories, on "
            "the same time axis), **Images**, **CMEs**, **Regions** and others.",
            "A click on a row of **Events** or **CMEs** says all about it and marks it on the band, and "
            "**Open**, at the end of a CME's row, or `Enter` shows its page in the browser. In **Radio "
            "spectra**, **Observatories…** chooses the lanes, and a double-click opens one large.",
            "With an image of the same day open, **Its place on your image** draws a ring on it where an "
            "active region or a flare was when the image was taken: the Sun's turning since the time of the "
            "list is counted in. **Show all on your image**, on the page **Regions**, does so for all of them.",
            "{Edit > Storage…} in the main window clears what was fetched.",
        )),
    ), "other"),
    Section("helioviewer", "Other windows", "Images of the Sun (Helioviewer)", (
        Para("What SDO, SOHO, STEREO and others saw at the time of a radio image, to see it in "
             "context. The pictures come from Helioviewer over the network; those seen before are "
             "kept on this computer."),
        Bullets((
            Item("{File > Get data > Images of the Sun (Helioviewer)} opens on the image in the current "
                 "tab: the picture nearest in time is there at once, and the line at the top says how far "
                 "it is from yours (\"3 s earlier than your image\"). Without an image, it asks for a day "
                 "and an instrument.",
                 "File > Get data > Images of the Sun (Helioviewer)"),
            "**Put under my image** makes a [[composites|composite]] of the two in the main window, and "
            "**Beside it** shows them side by side. The arrow after it has the contours of the picture, "
            "and a tab of its own.",
            "A click on an instrument in the list at the left shows the same time in it. The arrows at "
            "the top (or `[` and `]`) go to the picture before and to the next one, and a time typed "
            "there to the one nearest to it.",
            "**Make a movie** (or `Space`) fetches the pictures round that time and plays them; the block "
            "**Movie** at the right has its span, which of the images it takes, and its speed. The band under "
            "the picture shows each of them at its time, the flares, and the time of your image.",
            "At the right are also the **Field** (the whole Sun, as in your image, around your region, or a "
            "box you draw with `G`), what is drawn on the picture (the contours of your image, active "
            "regions, the solar grid), **Difference** (minus the image before, or the first one) and "
            "**Second instrument**, which lies over the first.",
            "**Save** writes the picture as it is shown. Its arrow has the movie (MP4, GIF), every image as "
            "a picture, the FITS file, a script for the science data, and a link to the same view on "
            "helioviewer.org.",
        )),
        Tip("The window stays open when the tab of the image it was opened from is closed."),
    ), "other"),
    Section("downloads", "Other windows", "Downloading data", (
        Para("**Get data** is one window with two sides, **Images of the Sun** and **Radio spectra** (at its "
             "top left, or `Ctrl+Tab`). At the right it asks what, when and where to; at the left it says "
             "what you will get for that, before anything is downloaded."),
        Heading("Images of the Sun"),
        Steps((
            Item("{File > Get data > Download solar images…} opens it. With an image showing it asks for one "
                 "image, the one taken nearest to that time.", "File > Get data > Download solar images…"),
            "Choose the instrument and its channel: the list says what each of them shows.",
            "**A time range** (UTC) brings all that was taken between two times, or, under **How often**, "
            "one every minute, 5 minutes, 15 minutes or hour. A time can be pasted as it stands in a header "
            "or in the name of a file: %%2011-06-07T13:25%%, %%20110607_132500%%.",
            "The line of time shows when the images were taken. A click on another one takes that "
            "in place of the nearest.",
            "**Save in** is the base folder, %%~/solar_data%% at first: each download goes into a folder of "
            "its date and, in it, of its instrument and channel, with its log (download.log).",
            "**Prepare for SolarViewer** makes the files ready to view (AIA level 1.5, say). **Archive** "
            "has the choice between the VSO, which needs no account, and JSOC, the only source of "
            "some series (HMI's 720 s and MDI's 96 min ones), which asks for an email address that is "
            "registered there. It opens by itself where that is needed.",
            "Press **Download**. While **Open when done** is on (it is at first), the image nearest to "
            "yours then opens in a tab of its own, and `[` `]` step through the others. Files that did "
            "not arrive are counted, with the reason.",
        )),
        Heading("Radio spectra"),
        Steps((
            Item("{File > Get data > Download dynamic spectra…} opens it on this side.", "File > Get data > Download dynamic spectra…"),
            "Choose the source, on the ground (RSTN, e-CALLISTO, OVRO-LWA) or in space (Wind/WAVES, "
            "STEREO/WAVES, Parker Solar Probe/FIELDS, Solar Orbiter/RPW), and under it a station, a "
            "receiver or a spacecraft. Most archives get their spectra weeks later; e-CALLISTO has "
            "those of the last days.",
            "Choose **Around my image**, **Whole day** or **Range**. Under what you will get are the bursts "
            "that were reported on the day, with their types: press one to have its time.",
            "Press **Download**: the spectra are written as FITS files, and the first one opens in the "
            "[[spectrum-viewer|Dynamic spectrum viewer]].",
        )),
        Tip("**Continue in the background** (or `Esc`) puts the window away and lets the download go on. "
            "The status line of the main window shows how far it is; a click there brings the window "
            "back. Closing the window or SolarViewer ends the download, and asks first."),
    ), "other"),
    Section("calibration-logs", "Other windows", "Calibration tables and logs", (
        Heading("Calibration tables"),
        Bullets((
            Item("{Tools > Calibration tables} shows the gains with which CASA corrects each antenna: open the "
                 "folder of a table that bandpass or gaincal has written, or drop it on the window. What kind of "
                 "table it is it finds out by itself. **Open a crossphase file…** takes one of the SIMPL pipeline "
                 "(.kcross or .npy). Tables need python-casacore.",
                 "Tools > Calibration tables"),
            "The line under the path says what the table holds, and how much of it is flagged. Flagged solutions "
            "are left blank, or grey in a map with white in it.",
            "**Amplitude**, **Phase** and **Both** (`T`, `B`) choose what is shown, and **More** has what else "
            "can be worked out: the signal to noise, the phase between X and Y, how far each antenna is from the "
            "median of them all. X and Y are the first and the second polarization of the table: R and L with "
            "circular feeds, which the table does not say.",
            "**Over frequency** and **Over time** have a plot for each antenna, a page of them at a time (`[` and "
            "`]` turn the pages): as many as fit, or as many as you choose beside the number of the page. "
            "**By antenna** has them side by side in one plot, and **Waterfall** shows all "
            "antennas and channels at once, as colours. The keys `1` to `4` choose among them.",
            "**Find an antenna** (`Ctrl+F`) goes to one by its name or number and marks it. A right click on a "
            "plot shows its antenna alone, and has the exact limits of its axes; `Esc` goes back.",
            "The plots zoom and move as the images do: scroll, drag, double-click, a box with the right button, "
            "and `R` for the whole plot. **Save figure…** (`Ctrl+S`) saves them as they are seen, in a size for a "
            "paper or a slide, with the window that [[exporting|images]] have for it.",
            "**Spectral window** and **Time (UTC)** choose a part of a table that has several. "
            "Solutions appended at a time that the table had already are numbered (1 of 2).",
        )),
        Heading("Log files"),
        Bullets((
            Item("{Tools > Log files} shows a log as a table (time, level, source, message), and "
                 "follows it while it is written. **Show the log**, in the message of something that went "
                 "wrong, opens it there.", "Tools > Log files"),
            "It reads the logs of the SIMPL pipeline and of CASA, SolarViewer's own solarviewer.log, "
            "and any other text: a line without a time and a level, as those of a traceback, stands "
            "under the line it belongs to.",
            "The field at the top has the path of the log. To open another, type or paste its path "
            "there, click the folder in it (`Ctrl+O`), or drop the file on the window. The arrow at its "
            "end has those opened lately.",
            "**All**, **Info**, **Warnings**, **Errors** and **Critical** choose the lowest level that "
            "is shown (**Info** at first: the DEBUG lines are hidden). **Search the lines** (`Ctrl+F`, or "
            "just type) keeps those with a text in their source, level or message, or in their time "
            "(10:20), and marks it. **Show all** (`Esc`) has every line again; the one that is selected "
            "stays in view, now with the lines around it.",
            "The arrows beside the number of errors (`Ctrl+,` and `Ctrl+.`) go from one error to the "
            "next, the outer two to the first and the last line (`Home`, `End`).",
            "**More** has the rest. **Follow** shows new lines as they are written, and **Go to new "
            "lines** keeps the end of the log in view, until you go to a line further up. **Wrap long "
            "lines** shows them whole, **Only the last** (`Ctrl+T`) hides all but the newest, and "
            "**Regular expressions** takes the text searched for as one.",
            "`Ctrl+C` copies the lines selected, and **Save as CSV…** (`Ctrl+S`) saves those shown, or "
            "the whole log, as a table.",
        )),
    ), "other"),
    # ------------------------------------------------------------ Reference
    Section("keyboard", "Reference", "Keyboard and mouse", (
        Para("The keys used most. `F1` in the main window, or the button below, lists every one, and "
             "finds one by its key or by what it does. The keys work in the main window, once its "
             "image has been clicked."),
        Button("All keyboard shortcuts (F1)", "Help > Keyboard shortcuts"),
        Heading("On the image"),
        Keys(_IMAGE_KEYS, "image"),
        Heading("In the menus"),
        Keys(_MENU_KEYS, "menu"),
        Heading("With the mouse"),
        Keys(_MOUSE, "mouse"),
    )),
    Section("troubleshooting", "Reference", "Troubleshooting", (
        Bullets((
            "**SolarViewer waits as it starts.** CASA looks for newer data once a day as it starts, "
            "and the start waits for it: the splash screen says so, and the status bar says afterwards "
            "how long it took. {Edit > Preferences…|Ctrl+,}, **Starting**, turns the look off for "
            "SolarViewer; CASA's data then stay as they are until something else updates them, such as "
            "%%python -m casaconfig --update-all%%.",
            "**A window says a package is missing.** Some parts need packages that are not always "
            "installed: python-casacore for [[calibration-logs|Calibration tables]], "
            "and for reading Measurement Sets on this computer in [[create-spectra|Dynamic spectra from "
            "Measurement Sets]] (a server can read them instead); paramiko for servers. The message says what to install. Without "
            "the keyring package, **Remember it on this computer** is greyed (its tooltip says so).",
            "**FITS images show pixels, not coordinates, and CASA images do not open.** CASA does not "
            "load: the message in the status bar, or in the window that needs it, says why and how to "
            "install it.",
            "**A file is not in the Open window.** It lists CASA images and files ending in .fits, .fts "
            "or .fit, or in .gz or .fz after that: for others, choose **All files (*)** as the type of "
            "file.",
            "**The keys do nothing.** A text field has the keyboard, or another window is in front: "
            "click the image in the main window, or press `Esc`. Where a key's command needs an image "
            "or a region first, the status bar says so.",
            "**What happened?** {Help > Messages of SolarViewer|Ctrl+L} shows SolarViewer's messages, or only "
            "the errors among them, and **Copy all** copies them for a report; they are also written to "
            "%%~/.solarviewer/logs/solarviewer.log%%, "
            "which the [[calibration-logs|Log files]] window can open. "
            "After an unexpected error a window says what is still there; its **Report the problem…** shows the "
            "crash report that was written (in %%~/.solarviewer/crash_reports%%) and copies it.",
            "Four of the **Tools** (the dynamic spectrum viewer, dynamic spectra from Measurement Sets, "
            "calibration tables and log files) are programs of their own: their messages are not in this "
            "window, but in log files beside SolarViewer's (**Show in folder** there).",
            Item("**The disk fills up.** {Edit > Storage…} "
                 "says how much SolarViewer keeps, and clears each of it, or all: server files, spectrum "
                 "slices, solar activity data, Helioviewer frames, the pictures of the recent files, "
                 "unpacked copies of images, calibration tables and other small downloads, which come back "
                 "when they are needed; and what does not: the masks drawn on dynamic spectra, and "
                 "SunPy's data. What you download with {File > Get data} is not in it: "
                 "delete that from its folder (%%~/solar_data%% at first).",
                 "Edit > Storage…"),
            "**Is there a newer version?** {Help > Check for updates…} says so, and can update "
            "SolarViewer. When one is found at start-up, **Update available** appears in the status "
            "bar; {Edit > Preferences…}, **Starting**, turns that look off.",
            Item("**The window is too large or too small, or its text is blurred.** "
                 "{Edit > Preferences…|Ctrl+,}, **Look**, has the **Size of text and controls** and, on "
                 "Linux, **Advanced** the **Window system** (**Automatic**, **X11** or **Wayland**: Wayland gives "
                 "sharper text on a scaled screen, but its windows cannot bring themselves to the "
                 "front). Both change when SolarViewer starts again.",
                 "Edit > Preferences…"),
            "**Reporting a problem.** {Help > Report a problem…} opens a window for it: say what you did and "
            "what happened; the version and the latest messages go along. Look through them first, as they may "
            "name your files. **Copy and open GitHub** copies it all, and opens the page to paste it into: "
            "SolarViewer sends nothing by itself. Without an account there, write to the developer, whose e-mail "
            "address is in {Help > About SolarViewer}.",
        )),
    )),
)

# ---------------------------------------------------------------------------
# The markup
# ---------------------------------------------------------------------------

_MARKUP = re.compile(
    r"\*\*(?P<bold>.+?)\*\*"
    r"|`(?P<key>[^`]+)`"
    r"|%%(?P<code>.+?)%%"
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


def key_tokens(text):
    """The keys written as `key` in ``text``."""
    return [match.group("key") for match in _MARKUP.finditer(text) if match.group("key")]


def links(text):
    """The section ids ``text`` links to."""
    return [match.group("link") for match in _MARKUP.finditer(text) if match.group("link")]


def _link_label(match):
    if match.group("label"):
        return match.group("label")
    target = section_by_id(match.group("link"))
    return target.title if target is not None else match.group("link")


def plain(text):
    """``text`` without its markup, as read."""

    def word(match):
        if match.group("menu"):
            keys = match.group("keys")
            return match.group("menu") + (f" ({', '.join(keys.split('|'))})" if keys else "")
        if match.group("link"):
            return _link_label(match)
        return next(g for g in (match.group("bold"), match.group("key"), match.group("code")) if g)

    return _MARKUP.sub(word, text)


def key_html(key, palette):
    """``key`` drawn as a key cap, in rich text (a QLabel's rich text has no
    borders, so the cap is a filled box)."""
    text = html.escape(key).replace(" ", "&nbsp;")
    return (
        f'<span style="font-weight:{WEIGHT_MEDIUM}; background-color:{palette["fill"]}; '
        f'color:{palette["text"]};">&nbsp;{text}&nbsp;</span>'
    )


def keys_html(keys, palette):
    """One key or a tuple of alternatives, as caps with "or" between them."""
    if isinstance(keys, str):
        keys = (keys,)
    return " or ".join(key_html(k, palette) for k in keys)


_MODIFIER_GESTURE = re.compile(r"^(Shift|Ctrl|Alt)\+(.+)$")


def gesture_html(gestures, palette):
    """Mouse gestures ("Scroll", "Shift+Drag"), or a tuple of alternatives,
    as strong words, a modifier before them drawn as a key."""
    if isinstance(gestures, str):
        gestures = (gestures,)
    shown = []
    for gesture in gestures:
        modifier = _MODIFIER_GESTURE.match(gesture)
        if modifier:
            shown.append(key_html(modifier.group(1), palette) + strong(unbroken("+" + modifier.group(2))))
        else:
            shown.append(strong(unbroken(html.escape(gesture, quote=False))))
    return " or ".join(shown)


def unbroken(text):
    """A name the window shows, kept whole at a hyphen, slash or dash (a
    line can still break at its spaces): "1–99%", "Auto-flag", "min/max"."""
    return text.replace("-", "‑").replace("/", "/⁠").replace("–", "⁠–⁠")


def _plain(text):
    """Plain ``text`` as rich text: no line break after a slash ("Jy/beam",
    "RA/Dec")."""
    return html.escape(text, quote=False).replace("/", "/\u2060")


def to_html(text, palette):
    """``text`` with its markup as rich text in ``palette``'s colours."""
    parts = []
    last = 0
    for match in _MARKUP.finditer(text):
        parts.append(_plain(text[last:match.start()]))
        last = match.end()
        if match.group("bold"):
            parts.append(strong(unbroken(html.escape(match.group("bold"), quote=False))))
        elif match.group("key"):
            parts.append(key_html(match.group("key"), palette))
        elif match.group("code"):
            parts.append(
                f'<span style="font-family:monospace; color:{palette["text"]};">'
                f"{html.escape(match.group('code'), quote=False).replace(' ', '&nbsp;').replace('/', '/&#8288;')}"
                "</span>"
            )
        elif match.group("menu"):
            names = [
                # (a long one breaks at its spaces, for the smallest window to have room for it)
                unbroken(html.escape(name, quote=False)).replace(" ", " " if len(name) > 18 else "&nbsp;")
                for name in map(str.strip, match.group("menu").split(BETWEEN.strip()))
            ]
            parts.append(strong("&nbsp;&gt; ".join(names)))
            if match.group("keys"):
                caps = keys_html(tuple(k.strip() for k in match.group("keys").split("|")), palette)
                parts.append(f" ({caps})")
        else:
            parts.append(
                f'<a href="section:{match.group("link")}">'
                f'<span style="color:{palette["accent_text"]}; text-decoration:underline;">'
                f"{html.escape(_link_label(match))}</span></a>"
            )
    parts.append(_plain(text[last:]))
    return "".join(parts)


def _item_text(item):
    return item.text if isinstance(item, Item) else item


def _item_target(item):
    return item.try_it if isinstance(item, Item) else None


def block_texts(block):
    """Every piece of marked-up text in ``block``."""
    if isinstance(block, (Para, Heading, Tip)):
        return [block.text]
    if isinstance(block, (Steps, Bullets)):
        return [_item_text(item) for item in block.items]
    if isinstance(block, Keys):
        return [text for _keys, text in block.rows]
    if isinstance(block, Figure):
        return [f"{title}: {text}" for title, text in block.legend]
    if isinstance(block, Button):
        return [block.text]
    return []


def block_keys(block):
    """The keys a Keys block names, as (keys tuple, text) rows."""
    return [((keys,) if isinstance(keys, str) else tuple(keys), text) for keys, text in block.rows]


def try_targets(section):
    """What the section's Try it links and buttons do: menu paths or
    ("button", name) pairs."""
    targets = []
    for block in section.blocks:
        if isinstance(block, (Steps, Bullets)):
            targets += [_item_target(item) for item in block.items if _item_target(item)]
        elif isinstance(block, Button):
            targets.append(block.try_it)
    return targets


def section_text(section):
    """All the words of ``section``, plain, for the search."""
    words = [section.title, section.group]
    for block in section.blocks:
        words += [plain(text) for text in block_texts(block)]
        if isinstance(block, Keys):
            words += [" ".join(keys) for keys, _ in block_keys(block)]
    return "\n".join(words)


# ---------------------------------------------------------------------------
# The main window, drawn
# ---------------------------------------------------------------------------

_VIRIDIS = ("#440154", "#3b528b", "#21918c", "#5ec962", "#fde725")


class MainWindowFigure(QWidget):
    """A schematic of the main window in the theme's colours, its parts
    numbered as ``_MAIN_WINDOW_LEGEND``. Drawn on a 1000 × 610 plan scaled
    to the width. The numbers keep their size, and so do the words that
    name the parts (the menus, Stokes, the inspector's tabs, CURSOR...),
    so that the figure still reads when it is small; the other words are
    left out when they would be too small to read."""

    PLAN = QSize(1000, 610)
    MARKER = 11  # radius of a number's disc, in pixels
    SMALLEST = 7.5  # pixels: smaller words are left out...
    KEPT = 8.5  # ...but the names of the parts are never smaller than this

    def __init__(self, parent=None):
        super().__init__(parent)
        sizing = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        sizing.setHeightForWidth(True)
        self.setSizePolicy(sizing)
        self.setMinimumWidth(320)
        self.setAccessibleName("The main window, its parts numbered")
        self._marks = []  # where the numbers go, on the plan, as drawn last

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return round(width * self.PLAN.height() / self.PLAN.width())

    def sizeHint(self):
        return QSize(720, self.heightForWidth(720))

    def minimumSizeHint(self):
        return QSize(320, self.heightForWidth(320))

    def _scale(self):
        return min(self.width() / self.PLAN.width(), self.height() / self.PLAN.height())

    def paintEvent(self, event):
        p = theme_manager.palette
        scale = self._scale()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.save()
        painter.scale(scale, scale)
        self._draw_window(painter, p, scale)
        painter.restore()
        self._draw_markers(painter, p, scale)
        painter.end()

    # -- the parts, on the plan
    def _box(self, painter, rect, fill, line=None, radius=0):
        painter.setPen(QPen(QColor(line), 1.2) if line else Qt.NoPen)
        painter.setBrush(QColor(fill) if fill else Qt.NoBrush)
        if radius:
            painter.drawRoundedRect(QRectF(*rect), radius, radius)
        else:
            painter.drawRect(QRectF(*rect))

    def _line(self, painter, color, x1, y1, x2, y2, width=1.2):
        painter.setPen(QPen(QColor(color), width))
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    def _arrow(self, painter, color, x, y):
        """A list's ▾, its middle at (x, y)."""
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        painter.drawPolygon(QPolygonF([QPointF(x - 4, y - 2), QPointF(x + 4, y - 2), QPointF(x, y + 3)]))

    def _font(self, size, bold, scale, kept):
        """The font of a word ``size`` px high on the plan (a kept one never
        smaller than KEPT on screen), and that size."""
        if kept:
            size = max(size, self.KEPT / scale)
        font = QFont(self.font())
        font.setPixelSize(max(1, round(size)))
        font.setWeight(QFont.DemiBold if bold else QFont.Normal)
        return font, size

    def _width(self, painter, scale, text, size=13, bold=False, kept=False):
        """How wide ``text`` is on the plan, drawn or not."""
        font, _size = self._font(size, bold, scale, kept)
        painter.setFont(font)
        return painter.fontMetrics().horizontalAdvance(text)

    def _text(self, painter, scale, x, y, text, color, size=13, bold=False, align=Qt.AlignLeft, kept=False):
        """``text`` at (x, y) on the plan, its middle at y; left out when it
        would be too small to read, unless ``kept``. Returns its width on
        the plan."""
        font, size = self._font(size, bold, scale, kept)
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(text)
        if size * scale < self.SMALLEST:
            return width
        painter.setPen(QColor(color))
        left = x - width / 2 if align == Qt.AlignHCenter else x - width if align == Qt.AlignRight else x
        painter.drawText(QRectF(left, y - size, width + 2, size * 2), Qt.AlignVCenter | Qt.AlignLeft, text)
        return width

    def _draw_window(self, painter, p, scale):
        line, dim, text = p["line"], p["text_3"], p["text"]
        accent, soft, off = p["accent_text"], p["accent_soft"], p["text_off"]
        r = self.MARKER / scale  # a number's radius, on the plan
        gap = 6 / scale
        marks = {}
        # The window
        self._box(painter, (0, 0, 1000, 610), p["window"], line, 6)
        # Menu bar, with the tabs at its right end
        self._box(painter, (1, 1, 998, 33), p["surface"])
        x = 16
        for name in ("File", "View", "Image", "Tools", "Download", "Apps", "Help"):
            x += self._text(painter, scale, x, 18, name, text, 13, kept=True) + 22
        marks[1] = (x - 22 + gap + r, 17)
        self._box(painter, (762, 6, 190, 23), p["window"], line, 5)
        self._text(painter, scale, 774, 18, "image.fits", text, 12)
        self._text(painter, scale, 936, 18, "×", dim, 13)
        self._text(painter, scale, 966, 18, "+", text, 15, bold=True, kept=True)
        marks[2] = (762 - gap - r, 17)
        # Top bar: path, Stokes, Threshold, Within, colormap, stretch
        top, height, middle = 43, 27, 57
        self._line(painter, line, 0, 78, 1000, 78)
        self._box(painter, (12, top, 238, height), p["field"], line, 5)
        self._text(painter, scale, 24, middle, "…/FREQ_110MHz/image.fits", dim, 12)
        marks[3] = (250 - gap - r, middle)
        x = 262
        x += self._text(painter, scale, x, middle, "Stokes", dim, 12, kept=True) + 8
        self._box(painter, (x, top, 108, height), None, line, 5)
        self._box(painter, (x + 2, top + 2, 25, height - 4), soft, accent, 4)
        for i, name in enumerate("IQUV"):
            self._text(painter, scale, x + 14.5 + 27 * i, middle, name, text if i == 0 else dim, 12, align=Qt.AlignHCenter)
        x += 108 + 8
        self._box(painter, (x, top, 58, height), p["field"], line, 5)
        self._text(painter, scale, x + 9, middle, "More", text, 12)
        self._arrow(painter, dim, x + 48, middle)
        x += 58 + 12
        for name, value in (("Threshold", "10"), ("Within", "55")):
            x += self._text(painter, scale, x, middle, name, off, 12) + 6
            self._box(painter, (x, top, 36, height), None, off, 5)
            self._text(painter, scale, x + 8, middle, value, off, 12)
            x += 36 + 10
        x += 2
        rest = 988 - x - 30
        viridis = round(rest * 0.54)
        self._box(painter, (x, top, viridis, height), p["field"], line, 5)
        self._text(painter, scale, x + 10, middle, "viridis", text, 12, kept=True)
        self._arrow(painter, dim, x + viridis - 12, middle)
        x += viridis + 15
        # The magnifier: Search all colormaps
        painter.setPen(QPen(QColor(dim), 1.6))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QPointF(x - 2, middle - 2), 5, 5)
        self._line(painter, dim, x + 2, middle + 2, x + 6, middle + 6, 1.8)
        x += 15
        self._box(painter, (x, top, 988 - x, height), p["field"], line, 5)
        self._text(painter, scale, x + 10, middle, "Power", text, 12, kept=True)
        self._arrow(painter, dim, 976, middle)
        # The image and its colorbar
        self._box(painter, (0, 79, 700, 453), p["canvas"])
        plot = QRectF(150, 106, 380, 380)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(_VIRIDIS[0]))
        painter.drawRect(plot)
        glow = QRadialGradient(QPointF(340, 296), 120)
        for stop, color in zip((0.0, 0.25, 0.55, 0.8, 1.0), reversed(_VIRIDIS)):
            glow.setColorAt(stop, QColor(color))
        painter.setBrush(QBrush(glow))
        painter.drawEllipse(QPointF(340, 296), 120, 120)
        painter.setPen(QPen(QColor(p["text_2"]), 1.2))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(plot)
        bar = QLinearGradient(0, 486, 0, 106)
        for i, color in enumerate(_VIRIDIS):
            bar.setColorAt(i / (len(_VIRIDIS) - 1), QColor(color))
        painter.setBrush(QBrush(bar))
        painter.drawRect(QRectF(556, 106, 18, 380))
        self._text(painter, scale, 340, 508, "Right Ascension", p["text_2"], 12, align=Qt.AlignHCenter)
        marks[4] = (120, 120)
        # Bar under the image: tools, files, zoom, layouts
        self._line(painter, line, 0, 532, 700, 532)
        self._box(painter, (12, 541, 196, 28), None, line, 6)
        for i in range(6):
            self._box(painter, (17 + 32 * i, 545, 24, 20), soft if i == 0 else None, accent if i == 0 else line, 4)
        marks[5] = (208 + gap + r, 555)
        self._text(painter, scale, 316, 555, "‹   1/59   ›", text, 12, align=Qt.AlignHCenter)
        self._box(painter, (430, 541, 140, 28), None, line, 6)
        self._text(painter, scale, 500, 555, "+   100%   −", text, 12, align=Qt.AlignHCenter)
        self._box(painter, (584, 541, 104, 28), None, line, 6)
        for i in range(4):
            self._box(painter, (589 + 25 * i, 546, 20, 18), soft if i == 0 else None, accent if i == 0 else line, 3)
        # Inspector header: the two switches, sized to their words as the
        # window's are, and the two buttons
        self._line(painter, line, 700, 79, 700, 578)
        self._box(painter, (701, 79, 299, 40), p["surface"])
        self._line(painter, line, 700, 119, 1000, 119)
        x, pad = 710, 6
        for names in (("Jy/beam", "K"), ("RA/Dec", "Solar XY")):
            first, second = (self._width(painter, scale, name, 11) + 2 * pad for name in names)
            self._box(painter, (x, 87, first + second + 4, 24), p["window"], None, 5)
            self._box(painter, (x + 2, 89, first, 20), None, accent, 4)
            self._text(painter, scale, x + 2 + pad, 99, names[0], text, 11)
            self._text(painter, scale, x + 2 + first + pad, 99, names[1], dim, 11)
            x += first + second + 4 + 8
        marks[6] = ((x - 8 + 942) / 2, 99)
        for left in (942, 970):
            self._box(painter, (left, 87, 24, 24), None, line, 5)
        painter.setPen(QPen(QColor(dim), 1.4))
        painter.setBrush(Qt.NoBrush)
        painter.drawPolyline(QPolygonF([QPointF(947, 101), QPointF(951, 101), QPointF(954, 93), QPointF(957, 105), QPointF(960, 99), QPointF(962, 99)]))
        painter.drawEllipse(QPointF(982, 99), 4, 4)
        # Inspector tabs
        width = self._text(painter, scale, 714, 136, "Display", text, 12, bold=True, kept=True)
        self._line(painter, accent, 712, 150, 716 + width, 150, 2)
        self._text(painter, scale, 714 + width + 22, 136, "Statistics", dim, 12, kept=True)
        self._line(painter, line, 700, 151, 1000, 151)
        marks[7] = (1000 - gap - r, 136)
        # The Display tab: overlays, intensity range, the image's summary
        self._text(painter, scale, 714, 170, "OVERLAYS", accent, 10, bold=True)
        for i, name in enumerate(("Beam", "Coordinate grid", "Solar disk", "Sun grid", "Contours", "Scale bar")):
            left, middle = 714 + 142 * (i % 2), 190 + 19 * (i // 2)
            self._box(painter, (left, middle - 4, 16, 8), off, None, 4)
            self._text(painter, scale, left + 24, middle, name, dim, 11)
            painter.setPen(QPen(QColor(dim), 1.2))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(left + 122, middle), 4, 4)
        self._text(painter, scale, 714, 252, "INTENSITY RANGE", accent, 10, bold=True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(soft))
        for i in range(22):
            height = 34 - abs(i - 6) * 1.6 if i < 14 else 12
            painter.drawRect(QRectF(714 + 12 * i, 300 - max(height, 6), 9, max(height, 6)))
        self._box(painter, (712, 306, 134, 20), p["field"], line, 4)
        self._box(painter, (854, 306, 134, 20), p["field"], line, 4)
        self._box(painter, (712, 334, 276, 20), None, line, 5)
        self._box(painter, (714, 336, 88, 16), None, accent, 4)
        self._text(painter, scale, 758, 344, "Full", text, 11, align=Qt.AlignHCenter)
        self._text(painter, scale, 850, 344, "1–99%", dim, 11, align=Qt.AlignHCenter)
        self._text(painter, scale, 942, 344, "0.1–99.9%", dim, 11, align=Qt.AlignHCenter)
        self._text(painter, scale, 714, 384, "IMAGE", accent, 10, bold=True)
        for i, (name, value) in enumerate((("Max", "1,643"), ("Box RMS", "7.32"), ("Pos. DR", "224"))):
            self._text(painter, scale, 714 + 92 * i, 404, name, dim, 10)
            self._text(painter, scale, 714 + 92 * i, 420, value, text, 11)
        self._box(painter, (714, 442, 16, 8), off, None, 4)
        self._text(painter, scale, 738, 446, "Fast load", dim, 11)
        self._text(painter, scale, 986, 446, "RMS box…   Read again", text, 11, align=Qt.AlignRight)
        # The cursor block
        self._box(painter, (701, 472, 299, 106), p["surface"])
        self._line(painter, line, 700, 472, 1000, 472)
        self._text(painter, scale, 714, 490, "CURSOR", accent, 10, bold=True, kept=True)
        for i, name in enumerate(("Pixel", "RA/Dec", "Value")):
            self._text(painter, scale, 714, 512 + 19 * i, name, dim, 11)
            self._text(painter, scale, 780, 512 + 19 * i, "—", text, 11)
        marks[8] = (1000 - gap - r, 490)
        # Status bar: a message, and the connection at the right
        self._line(painter, line, 0, 578, 1000, 578)
        self._box(painter, (1, 579, 998, 30), p["surface"])
        self._text(painter, scale, 14, 594, "Loaded image.fits in 0.8 s", dim, 11)
        width = self._text(painter, scale, 986, 594, "Not connected", dim, 11, align=Qt.AlignRight, kept=True)
        dot = max(3.5, 2.5 / scale)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p["text_3"]))
        painter.drawEllipse(QPointF(986 - width - 6 - dot, 594), dot, dot)
        marks[9] = (330, 594)
        self._marks = [marks[number] for number in sorted(marks)]

    def _draw_markers(self, painter, p, scale):
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        r = self.MARKER
        for number, (x, y) in enumerate(self._marks, start=1):
            centre = QPointF(x * scale, y * scale)
            # Kept inside the figure, whatever its size
            centre.setX(min(max(centre.x(), r + 1), self.width() - r - 1))
            centre.setY(min(max(centre.y(), r + 1), self.height() - r - 1))
            painter.setPen(QPen(QColor(p["window"]), 2))
            painter.setBrush(QColor(p["text"]))
            painter.drawEllipse(centre, r, r)
            painter.setPen(QColor(p["window"]))
            painter.drawText(QRectF(centre.x() - r, centre.y() - r, 2 * r, 2 * r), Qt.AlignCenter, str(number))


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------

DEFAULT_SIZE = QSize(1080, 760)
MINIMUM_SIZE = QSize(720, 480)
PAGE_WIDTH = 760  # the text's widest, for lines that read easily
_SECTION_ROLE = Qt.UserRole
_GROUP_ROLE = Qt.UserRole + 1


class TutorialDialog(TryIt, QDialog):
    """The tutorial, beside the main window (``parent``), whose commands
    its Try it links run. Opens on ``section`` (an id), else on the one
    read last."""

    sectionShown = pyqtSignal(str)

    def __init__(self, parent=None, section=None):
        super().__init__(parent)
        self.setWindowTitle("SolarViewer tutorial")
        self.setWindowFlag(Qt.WindowMinMaxButtonsHint, True)
        self.setModal(False)
        self._main = parent
        self._pages = {}
        self._try_links = []  # (button, target) on the pages built
        self._index = 0
        self._haystack = {s.id: section_text(s).lower() for s in SECTIONS}

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._sidebar())
        outer.addWidget(self._content(), 1)

        self.setMinimumSize(MINIMUM_SIZE)
        fit_to_screen(self, DEFAULT_SIZE.width(), DEFAULT_SIZE.height())
        theme_manager.register_callback(self._on_theme_changed, owner=self)
        set_hand_cursor(self)
        if not isinstance(section, str) or section_by_id(section) is None:
            section = self._remembered()
        self.show_section(section or SECTIONS[0].id)

    # -- building
    def _sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(SPACE_M, SPACE_L, SPACE_M, SPACE_M)
        layout.setSpacing(SPACE_S)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search the tutorial")
        as_search_field(self.search)
        self.search.setToolTip("Keeps the topics that mention every word typed; Enter opens the best match")
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._open_best_match)
        layout.addWidget(self.search)

        self.nav = QListWidget()
        self.nav.setObjectName("NavList")
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        for group in GROUPS:
            heading = QListWidgetItem(group)
            heading.setData(_GROUP_ROLE, group)
            heading.setFlags(Qt.NoItemFlags)
            self.nav.addItem(heading)
            for section in SECTIONS:
                if section.group == group:
                    item = QListWidgetItem(section.title)
                    item.setData(_SECTION_ROLE, section.id)
                    item.setToolTip(section.title)
                    self.nav.addItem(item)
        self._style_headings()
        # Wide enough for the longest title, with the items' padding and
        # room for the scroll bar
        self.nav.ensurePolished()
        widest = max(self.nav.fontMetrics().horizontalAdvance(s.title) for s in SECTIONS)
        sidebar.setFixedWidth(widest + 2 * SPACE_M + 3 * SPACE_L + SPACE_S)
        self.nav.currentItemChanged.connect(self._on_nav_changed)
        layout.addWidget(self.nav, 1)

        self.no_match = empty_note("No topic has all these words.")
        self.no_match.hide()
        layout.addWidget(self.no_match)
        layout.addStretch(0)  # (under the note, while the list is hidden)
        return sidebar

    def _style_headings(self):
        """The group headings: small, as the heads of a table."""
        palette = theme_manager.palette
        font = text_font(FONT_CAPTION, "medium")
        line = self.nav.fontMetrics().height()
        for row in range(self.nav.count()):
            item = self.nav.item(row)
            if item.data(_GROUP_ROLE):
                item.setFont(font)
                item.setForeground(QColor(palette["text_3"]))
                # Room above, to set the group off from the one before
                item.setSizeHint(QSize(0, line + (2 * SPACE_S if row else SPACE_S)))
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignBottom)

    def _content(self):
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        layout.addWidget(rule())

        footer = QHBoxLayout()
        footer.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_M)
        footer.setSpacing(SPACE_S)
        self.prev_button = QPushButton("Previous")
        set_icon(self.prev_button, "chevron-left", 14)
        self.prev_button.setToolTip("The topic before this one")
        self.prev_button.setAutoDefault(False)
        self.prev_button.clicked.connect(lambda: self.step(-1))
        self.next_button = QPushButton("Next")
        self.next_button.setLayoutDirection(Qt.RightToLeft)  # (its arrow is after the word)
        set_icon(self.next_button, "chevron-right", 14, "on_accent")
        self.next_button.setObjectName("PrimaryButton")
        self.next_button.setToolTip("The topic after this one")
        self.next_button.setAutoDefault(False)
        self.next_button.clicked.connect(lambda: self.step(1))
        self.position = QLabel()
        self.position.setObjectName("Meta")
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.close)
        foot_buttons(self.prev_button, self.next_button, close)
        footer.addWidget(self.prev_button)
        footer.addWidget(self.next_button)
        footer.addSpacing(SPACE_S)
        footer.addWidget(self.position)
        footer.addStretch()
        footer.addWidget(close)
        layout.addLayout(footer)
        return content

    def _label(self, text, role=None):
        label = QLabel(to_html(text, theme_manager.palette))
        label.setTextFormat(Qt.RichText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        label.setOpenExternalLinks(False)
        label.linkActivated.connect(self._follow_link)
        if role:
            label.setObjectName(role)
        return label

    def _row(self, marker, text, target=None):
        """A line of a list: its marker (a number or a bullet), its text and
        its Try it link."""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_M)
        row.addWidget(marker, 0, Qt.AlignTop)
        row.addWidget(self._label(text), 1)
        if target is not None:
            row.addWidget(self._try_button(target), 0, Qt.AlignTop)
        return row

    def _number(self, number):
        label = QLabel(str(number))
        label.setObjectName("StepNumber")
        label.setAlignment(Qt.AlignCenter)
        return label

    def _block(self, block):
        """The widget (or layout) showing ``block``."""
        if isinstance(block, Para):
            return self._label(block.text)
        if isinstance(block, Heading):
            label = QLabel(block.text)
            label.setObjectName("Heading")
            label.setWordWrap(True)
            return label
        if isinstance(block, Tip):
            return self._label(block.text, "Tip")
        if isinstance(block, (Steps, Bullets)):
            box = QVBoxLayout()
            box.setSpacing(SPACE_S + (2 if isinstance(block, Steps) else 0))
            for number, item in enumerate(block.items, start=1):
                if isinstance(block, Steps):
                    marker = self._number(number)
                else:
                    marker = QLabel("•")
                    marker.setFixedWidth(10)
                box.addLayout(self._row(marker, _item_text(item), _item_target(item)))
            return box
        if isinstance(block, Keys):
            # Each table's first column as wide as its own keys
            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(SPACE_L)
            grid.setVerticalSpacing(SPACE_S)
            for row, (keys, text) in enumerate(block_keys(block)):
                if block.source == "mouse":
                    cell = QLabel(gesture_html(keys, theme_manager.palette))
                    cell.setTextFormat(Qt.RichText)
                else:
                    cell = key_caps(keys)
                grid.addWidget(cell, row, 0, Qt.AlignTop | Qt.AlignLeft)
                grid.addWidget(self._label(text), row, 1)
            grid.setColumnStretch(1, 1)
            return grid
        if isinstance(block, Figure):
            box = QVBoxLayout()
            box.setSpacing(SPACE_M)
            box.addWidget(MainWindowFigure())
            legend = QVBoxLayout()
            legend.setSpacing(SPACE_S)
            for number, (title, text) in enumerate(block.legend, start=1):
                legend.addLayout(self._row(self._number(number), f"**{title}**: {text}"))
            box.addLayout(legend)
            return box
        if isinstance(block, Button):
            row = QHBoxLayout()
            button = QPushButton(block.text)
            button.setAutoDefault(False)
            button.clicked.connect(lambda: self.run(block.try_it))
            self._try_links.append((button, block.try_it))
            row.addWidget(button)
            row.addStretch()
            return row
        raise TypeError(f"Not a tutorial block: {block!r}")

    def _page(self, section):
        """The page of ``section``: a column of its blocks, scrolled
        vertically only."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(SPACE_L + SPACE_S, SPACE_L + SPACE_XS, SPACE_L, SPACE_L)
        row.setSpacing(0)
        column = QWidget()
        column.setMaximumWidth(PAGE_WIDTH)
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_M)
        group = QLabel(section.group)  # (as small over the title as in the list)
        group.setObjectName("Caption")
        layout.addWidget(group)
        title = QLabel(section.title)
        title.setObjectName("DialogTitle")
        title.setWordWrap(True)
        layout.addWidget(title)
        layout.addSpacing(SPACE_XS)
        for index, block in enumerate(section.blocks):
            if isinstance(block, Heading) and index:
                layout.addSpacing(SPACE_S)
            shown = self._block(block)
            if isinstance(shown, QWidget):
                layout.addWidget(shown)
            else:
                layout.addLayout(shown)
        layout.addStretch()
        # At the left, beside the list, whether the page scrolls or not; a
        # wide window's room goes to the right of it
        row.addWidget(column, 1)
        row.addStretch(0)
        scroll.setWidget(holder)
        set_hand_cursor(holder)
        return scroll

    # -- moving between sections
    def current_section(self):
        return SECTIONS[self._index].id

    def show_section(self, section_id):
        """Show the section ``section_id``. False if there is none."""
        index = next((i for i, s in enumerate(SECTIONS) if s.id == section_id), None)
        if index is None:
            return False
        self._index = index
        section = SECTIONS[index]
        page = self._pages.get(section.id)
        if page is None:
            page = self._pages[section.id] = self._page(section)
            self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)
        page.verticalScrollBar().setValue(0)
        for row in range(self.nav.count()):
            if self.nav.item(row).data(_SECTION_ROLE) == section.id:
                self.nav.blockSignals(True)
                self.nav.setCurrentRow(row)
                self.nav.blockSignals(False)
                self.nav.scrollToItem(self.nav.item(row))
                break
        self.position.setText(f"{index + 1} of {len(SECTIONS)}")
        self.prev_button.setEnabled(index > 0)
        self.next_button.setEnabled(index < len(SECTIONS) - 1)
        self.refresh_try_links()
        self._remember(section.id)
        self.sectionShown.emit(section.id)
        return True

    def step(self, by):
        """Show the section ``by`` places on (1: the next, -1: the one before)."""
        index = min(max(self._index + by, 0), len(SECTIONS) - 1)
        if index != self._index:
            self.show_section(SECTIONS[index].id)

    def _on_nav_changed(self, item, _previous):
        if item is not None and item.data(_SECTION_ROLE):
            self.show_section(item.data(_SECTION_ROLE))

    def _follow_link(self, link):
        if link.startswith("section:"):
            self.show_section(link.split(":", 1)[1])

    # -- the search
    def matches(self, text):
        """The ids of the sections that have every word of ``text``, in order."""
        words = text.lower().split()
        return [s.id for s in SECTIONS if all(word in self._haystack[s.id] for word in words)]

    def _filter(self, text):
        shown = set(self.matches(text))
        groups = set()
        for row in range(self.nav.count()):
            item = self.nav.item(row)
            section_id = item.data(_SECTION_ROLE)
            if section_id:
                item.setHidden(section_id not in shown)
                if section_id in shown:
                    groups.add(section_by_id(section_id).group)
        for row in range(self.nav.count()):
            item = self.nav.item(row)
            if item.data(_GROUP_ROLE):
                item.setHidden(item.data(_GROUP_ROLE) not in groups)
        self.nav.setVisible(bool(shown))
        self.no_match.setVisible(not shown)

    def best_match(self, text):
        """The section ``text`` is most likely after, or None (nothing
        typed, or nothing found): of those that match, the one with the
        words in its title, then in its headings, then the one that uses
        them most, then the first. Only whole words (or their plural) count
        in a title or a heading, so "tab" is not "tables". Welcome, which
        names much of the tutorial, only when nothing else matches."""
        words = text.lower().split()
        found = self.matches(text) if words else []
        if not found:
            return None

        def named(where):
            return sum(bool(re.search(rf"\b{re.escape(word)}(?:s|es)?\b", where)) for word in words)

        phrase = re.compile(rf"\b{re.escape(' '.join(words))}") if len(words) > 1 else None

        def weight(section_id):
            section = section_by_id(section_id)
            headings = "\n".join(b.text for b in section.blocks if isinstance(b, Heading)).lower()
            haystack = self._haystack[section_id]
            # Words typed together ("rms box") count most where they are
            # written together
            together = len(phrase.findall(haystack)) if phrase else 0
            uses = sum(haystack.count(word) for word in words)
            return named(section.title.lower()), together, named(headings), uses

        return max([s for s in found if s != SECTIONS[0].id] or found, key=weight)

    def _open_best_match(self):
        """Enter in the search field: the best match, if any (Enter with
        nothing typed stays where it is)."""
        found = self.best_match(self.search.text())
        if found:
            self.show_section(found)

    # -- Try it
    def changeEvent(self, event):
        # Back from the main window: what can be done there may have changed
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self.refresh_try_links()
        super().changeEvent(event)

    def keyPressEvent(self, event):
        # Esc in the search field empties it, rather than closing the window
        if event.key() == Qt.Key_Escape and self.search.hasFocus() and self.search.text():
            self.search.clear()
            return
        super().keyPressEvent(event)

    # -- theme and memory
    def _on_theme_changed(self, _theme):
        """The pages' colours are in their text: draw them again."""
        for page in self._pages.values():
            self.stack.removeWidget(page)
            page.deleteLater()
        self._pages = {}
        self._try_links = []
        self._style_headings()
        self.show_section(self.current_section())

    @staticmethod
    def _remembered():
        try:
            value = QSettings(*SETTINGS).value(LAST_SECTION_KEY, "")
            return value if isinstance(value, str) and section_by_id(value) is not None else None
        except Exception:
            return None

    @staticmethod
    def _remember(section_id):
        try:
            QSettings(*SETTINGS).setValue(LAST_SECTION_KEY, section_id)
        except Exception:
            pass
