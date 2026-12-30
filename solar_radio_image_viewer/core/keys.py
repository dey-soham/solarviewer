"""
All keys and mouse gestures of SolarViewer, by what one does with them: the one
place that knows them, for the window "Keyboard shortcuts" (dialogs/shortcuts.py)
and the few on the picture (core/keys_card.py).

A command stands here by its name in the table of places (core/places.py), which
has its keys and its words. The rest are gestures, and the keys that are handled
where they are pressed: ``handle_view_key`` (viewer.py: R, 1, +, -, the arrows,
the tools), the regions' (tools/roi_stats.py ``_on_region_key``), the
annotations' (tools/annotations.py ``_annot_key``), the ruler's and the profile's
(tools/measuring.py ``_on_measure_key``), the page's (core/compare.py: [ ] { }),
those of every window (ui/app_keys.py: F1, the tabs'), those of "All images"
(ui/picture_grid.py), and those of the other windows. tests/test_shortcuts.py
presses them and holds this list against them.
"""

import sys
from typing import NamedTuple

from PyQt5.QtGui import QKeySequence

from .places import COMMANDS


class Row(NamedTuple):
    """``keys``: each does it. ``text``: what they do. ``more``: other words
    to find it by, which its tooltip shows."""

    keys: tuple
    text: str
    more: str = ""


class Group(NamedTuple):
    """``window``: whose keys they are, "" for the main window."""

    title: str
    rows: tuple  # of Row, or of the names of commands
    window: str = ""


# The other windows that have keys of their own, by what calls for their keys
HELIOVIEWER, SOLAR_ACTIVITY, SPECTRUM, LIGHT_CURVES, OPEN, CONNECT, CALIBRATION, LOG_FILES, VIDEO = (
    "helioviewer", "solar activity", "spectrum", "light curves", "open", "connect", "calibration", "log files", "video")
LARGE_PICTURE = "large picture"  # one of Solar activity in a window of its own
GET_DATA = "get data"
CONVERT = "convert files"
MESSAGES = "messages"
MOVE_SUN = "move the sun"  # the window
MEASUREMENT_SETS = "measurement sets"
CALCULATOR = "calculator"
PREFERENCES = "preferences"
PLOT = "plot"  # one in a window of its own

# ... and which of them those are, by the name of their class: F1 there shows its keys first
WINDOWS = {
    "HelioviewerBrowser": HELIOVIEWER, "NOAAEventsViewer": SOLAR_ACTIVITY, "MainWindow": SPECTRUM,
    "TimeSeriesWindow": LIGHT_CURVES, "OpenWindow": OPEN, "RemoteFileBrowser": OPEN, "ConnectionDialog": CONNECT,
    "VisualizationApp": CALIBRATION,
    "PipelineLoggerGUI": LOG_FILES, "VideoCreationDialog": VIDEO, "GetData": GET_DATA,
    "ConvertFiles": CONVERT, "PhaseShiftDialog": MOVE_SUN, "DynamicSpectraDialog": MEASUREMENT_SETS,
    "RadioCalculatorDialog": CALCULATOR,
    "FullImageViewer": LARGE_PICTURE, "SpectrumViewer": LARGE_PICTURE, "CallistoView": LARGE_PICTURE,
    "XRayCurve": PLOT, "ComparisonWindow": PLOT, "ProfileWindow": PLOT, "RegionHistogram": PLOT,
    "LogConsole": MESSAGES, "PreferencesDialog": PREFERENCES,
}

GROUPS = (
    Group("Look closer", (
        "whole image", "one degree", "zoom in", "zoom out",
        Row(("Scroll", "Pinch"), "Zoom about the pointer", "Preferences > Images turns this off"),
        Row(("Right-drag",), "Zoom to the box drawn"),
        Row(("Double-click",), "Zoom in, with the tool Move; with Shift, zoom out. On an annotation, change it"),
        Row(("Middle-drag",), "Move the picture; with the tool Move, the left button does it too"),
        Row(("Arrow keys",), "Move the picture; while the whole image is shown, Left and Right go to the one before and after, "
            "Up and Down to the next frequency", "pan"),
        Row(("Right-click",), "What can be done at that place"),
        Row(("Enter",), "Draw the picture again", "redraw refresh"),
    )),
    Group("Go through the images", (
        "play", "previous image", "next image", "first image", "last image", "find an image", "all images",
        "higher frequency", "lower frequency", "previous channel", "next channel",
    )),
    Group("On the strip under the picture", (
        Row(("Click", "Drag"), "Go to that image; the images pass while it is dragged", "timeline"),
        Row(("Scroll",), "Step from image to image", "timeline"),
        Row(("Shift+Drag",), "Mark a part to play alone; a double-click takes the mark away", "timeline"),
    )),
    Group("Measure", (
        "move", "region", "region ellipse", "ruler", "profile", "annotate", "annotate text", "annotate arrow",
        "fit a source", "delete",
        Row(("Arrow keys",), "Move what is selected by a pixel, with the tool that drew it; with Shift by ten", "nudge"),
        Row(("Shift+Drag",), "A square or a circle; a level or upright line; 15° steps when something is turned"),
        Row(("Shift+Click",), "Select one annotation more, or one less"),
        Row(("Enter",), "Change the selected annotation"),
        Row(("Drag", "Scroll", "Double-click"), "On the plot of a profile or a histogram: see only that part, zoom, go closer. "
            "Over the histogram on the page Measure, scroll with Ctrl", "curve"),
        Row(("Esc",), "Drop what is being drawn, or put the tool away; with the tool Move, deselect. "
                      "It also stops the images that play, leaves a field, and ends the full screen"),
    )),
    Group("Range and colours", (
        "full range", "range 1-99", "range 0.1-99.9", "aia look", "magnetogram look",
        Row(("Drag",), "On the histogram: an end of the range; a double-click takes the full one", "limits min max handle"),
    )),
    Group("Combine", (
        "composite",
        Row(("D",), "The difference from the image before, or the one shown last; again, the image itself",
            "minus the image before running base difference subtract"),
        Row(("Double-click",), "On the line over one of several images: that one alone, large; again, all of them",
            "enlarge pane head side by side"),
    )),
    Group("Files", (
        "open", "paste path", "connect", "save figure", "save fits", "save solar xy", "save part", "save region casa")),
    Group("Edit", ("undo", "redo", "copy picture")),
    Group("Windows and tabs", (
        "new tab", "close tab",
        Row(("Ctrl+Tab", "Ctrl+PgDown"), "Next tab"),
        Row(("Ctrl+Shift+Tab", "Ctrl+PgUp"), "Previous tab"),
        Row(("Double-click",), "On a tab: give it a name of your own", "rename"),
        Row(("Middle-click",), "On a tab: close it"),
        "inspector", "full screen", "dark theme", "image information", "light curves", "move the sun", "preferences", "messages",
        "exit",
    )),
    Group("Find help", ("find a command", "keyboard shortcuts")),
    Group("All images", (
        Row(("Arrow keys", "Home", "End", "Page"), "Go from picture to picture; with Shift, select them on the way", "overview"),
        Row(("Enter", "Double-click"), "Show that image", "overview"),
        Row(("Esc",), "Go back to the image it was opened from", "overview"),
        Row(("Digits",), "Type a time or a number: find that image and go to it", "overview"),
        Row(("Ctrl+Space", "Ctrl+Click"), "Select one more, or one less", "overview"),
        Row(("Ctrl+A", "Drag"), "Select all of them, or those the box touches", "overview"),
        Row(("Ctrl+C",), "Copy the names of the selected images", "overview"),
        Row(("Scroll",), "Go through the pictures; in a table the way it is longer, with Shift the other way", "overview"),
        Row(("Ctrl+Scroll",), "Larger or smaller pictures", "overview"),
    )),
    Group("Light curves and spectra", (
        Row(("Click",), "On the plot: the image of that time, or of that frequency"),
        Row(("Drag",), "Over the plot: see only that part of the times, and then move it"),
        Row(("Scroll", "Right-drag", "Double-click"), "Zoom the plot, zoom to a part of it, go closer"),
        Row(("+", "-"), "Zoom in or out: about the pointer, or in the middle"),
        Row(("R",), "All times again"),
        Row(("Backspace", "Shift+Backspace"), "The view before, or the one after; with a speed selected, Backspace removes that"),
        Row(("Left", "Right"), "The image before or after"),
        Row(("Up", "Down"), "The same time at the next higher or lower frequency"),
        Row(("Home", "End"), "The first or the last image"),
        Row(("Space",), "Play the images, or stop"),
        Row(("Delete",), "Remove the speed that is selected on the map along a line"),
        Row(("Right-click",), "What can be done with the plot"),
        Row(("Ctrl+C",), "Copy the numbers"),
        Row(("Ctrl+S",), "Save the figure", "export"),
        Row(("Ctrl+Z",), "Undo the last change to a region or to the line; with Shift, make it again"),
        Row(("Esc", "Ctrl+W"), "Close the window"),
        Row(("F1",), "These keys"),
    ), LIGHT_CURVES),
    Group("Dynamic spectrum viewer", (
        Row(("H",), "Tool Move: drag the spectrum"),
        Row(("M",), "Tool Mask: drag a box over what to hide"),
        Row(("K",), "Tool Keep: drag a box over what is no interference, such as a burst"),
        Row(("P",), "Tool Profile: click a point for its light curve and its spectrum"),
        Row(("D",), "Tool Drift: draw a line along a burst, or click its two ends"),
        Row(("Esc",), "Step back: from half a drift, the box selected, the time held, and last from the tool"),
        Row(("Click",), "Hold that time, for the image and the windows “At this time”"),
        Row(("Delete",), "Remove the box that is selected"),
        Row(("+", "Ctrl++"), "Zoom in: about the pointer, or in the middle", "="),
        Row(("-", "Ctrl+-"), "Zoom out"),
        Row(("Scroll",), "Zoom about the pointer; over an axis, along that axis alone"),
        Row(("Right-drag",), "Zoom to the box drawn; over an axis, to that part of it"),
        Row(("Double-click",), "Go closer, with the tool Move; with Shift, further away"),
        Row(("Middle-drag",), "Move the spectrum; with the tool Move, the left button does it too"),
        Row(("R", "Home", "Ctrl+0"), "The whole spectrum"),
        Row(("Backspace", "Shift+Backspace"), "The view before, or the one after; with a box selected, Backspace removes that"),
        Row(("Arrow keys",), "Move the view"),
        Row(("Right-click",), "What can be done with the spectrum"),
        Row(("[", "]"), "Previous or next page of a long spectrum"),
        Row(("Ctrl+G",), "Go to a time"),
        Row(("Ctrl+T",), "Show what is between two times"),
        Row(("Ctrl+Shift+C",), "Compare with the original, side by side", "before after cleaned"),
        Row(("Ctrl+O",), "Open a spectrum; with Shift, from a server"),
        Row(("Ctrl+S",), "Save the cleaned spectrum"),
        Row(("Ctrl+E",), "Save the figure", "export"),
        Row(("Ctrl+C",), "Copy the picture"),
        Row(("Ctrl+M",), "What the file says of itself, and its headers", "metadata"),
        Row(("Ctrl+Z",), "Undo the last mask, Keep box or Revert; with Shift, make it again"),
        Row(("Ctrl+K",), "Find a command"),
        Row(("Ctrl+W", "Ctrl+Q"), "Close the window"),
        Row(("F1", "?"), "These keys"),
    ), SPECTRUM),
    Group("Images of the Sun (Helioviewer)", (
        Row(("[", "]"), "The image before or after; Left and Right do it too while the whole picture is shown", "previous next step"),
        Row(("Alt+Left", "Alt+Right"), "Earlier or later by as much as is looked through"),
        Row(("Enter", "Ctrl+L"), "Look again, for newer images too", "load"),
        Row(("Ctrl+F",), "Find an instrument; Ctrl+click on one lays it over the picture"),
        Row(("Scroll", "Drag", "Right-drag", "Double-click"), "Zoom, move, zoom to a box, go closer, as on the main window's picture"),
        Row(("+", "-"), "Zoom in or out: about the pointer, or in the middle"),
        Row(("R",), "The whole picture"),
        Row(("1",), "One pixel of it to one of the screen"),
        Row(("G",), "Draw a box round the part to show", "region field"),
        Row(("D",), "Subtract another image: the next choice", "running base difference"),
        Row(("Space", "P"), "Make a movie, play it, or stop"),
        Row(("<", ">"), "Slower or faster"),
        Row(("{", "}", "Home", "End"), "The first or last image of the movie"),
        Row(("Alt+[", "Alt+]"), "The flare before or after"),
        Row(("Drag", "Scroll", "Double-click"), "On the band of times: see only that part, zoom, go closer"),
        Row(("Esc",), "Leave the box, the words to find, or the zoom of the times"),
        Row(("Ctrl+S",), "Save the picture"),
        Row(("Ctrl+E",), "Save the movie", "video export"),
        Row(("Ctrl+W",), "Close the window"),
        Row(("F1",), "These keys"),
    ), HELIOVIEWER),
    Group("Solar activity", (
        Row(("Alt+Left", "Alt+Right"), "The day before or after"),
        Row(("Ctrl+F",), "Type a day, or a day and a time: 2023-03-10 13:25"),
        Row(("F5",), "Fetch the day again"),
        Row(("Click",), "Mark a time of the day, or choose an event"),
        Row(("Left", "Right"), "Mark the minute before or after"),
        Row(("[", "]"), "Mark the time of the event before or after"),
        Row(("Enter", "Double-click"), "Mark the time of the event in the list"),
        Row(("Arrow keys",), "On the pictures of a page: to the next one. Enter opens it large"),
        Row(("Drag", "Scroll", "Double-click"), "On the band of the day, a spectrum or an index: see only that part, zoom, go closer. "
            "In a part, a drag moves it"),
        Row(("+", "-"), "Zoom in or out", "="),
        Row(("R", "Home"), "The whole day"),
        Row(("Backspace", "Shift+Backspace"), "The part of the day before, or the one after"),
        Row(("Esc",), "Leave the event; then the time marked; then the zoom"),
        Row(("Ctrl+Tab", "Ctrl+PgDown"), "Next page"),
        Row(("Ctrl+Shift+Tab", "Ctrl+PgUp"), "Previous page"),
        Row(("Ctrl+W",), "Close the window"),
        Row(("F1", "?"), "These keys"),
    ), SOLAR_ACTIVITY),
    Group("Solar activity: a picture, large", (
        Row(("Scroll", "Drag", "Right-drag", "Double-click"), "Zoom, move, zoom to a box, go closer, as on the picture"),
        Row(("+", "-"), "Zoom in or out: about the pointer, or in the middle"),
        Row(("R", "Home", "F"), "The whole picture"),
        Row(("1",), "One pixel of it to one of the screen"),
        Row(("Left", "Right"), "The dynamic spectrum before or after"),
        Row(("Right-click",), "What can be done with it"),
        Row(("Ctrl+S",), "Save it"),
        Row(("Ctrl+C",), "Copy it"),
        Row(("Esc", "Ctrl+W"), "Close the window"),
        Row(("F1", "?"), "These keys"),
    ), LARGE_PICTURE),
    Group("Get data", (
        Row(("Ctrl+Tab",), "The other side: solar images, or dynamic spectra"),
        Row(("Enter",), "Download; once that is done, open what has come"),
        Row(("Alt+Down",), "In the field of a time: its calendar"),
        Row(("Left", "Right", "Home", "End"), "On the line of time: take the image before or after, the first or the last"),
        Row(("Enter", "Space"), "On a radio burst in the list: ask for its time"),
        Row(("Esc",), "Close the window; a download goes on in the background"),
        Row(("Ctrl+W",), "Close the window; while something is downloaded it asks"),
        Row(("F1",), "These keys"),
    ), GET_DATA),
    Group("The window of Open…", (
        Row(("Enter",), "Open the file, or go into the folder"),
        Row(("Ctrl+Enter",), "Open what the main button says: a folder of images as one thing"),
        Row(("Alt+Up", "Backspace"), "The folder above"),
        Row(("Alt+Left",), "Back to the folder before"),
        Row(("Alt+Home",), "The home folder"),
        Row(("Ctrl+L", "/", "~"), "Type a path; Tab completes it"),
        Row(("Ctrl+V",), "Go to the path on the clipboard"),
        Row(("Ctrl+F",), "Show the names with some letters in them only"),
        Row(("Ctrl+Tab",), "The files of the server that is connected, or those of this computer", "remote ssh"),
        Row(("F5",), "Read the folder again"),
        Row(("Esc",), "Stop fetching; else empty the filter, or close the window"),
        Row(("Ctrl+W",), "Close the window"),
        Row(("F1",), "These keys"),
    ), OPEN),
    Group("Connect to a server", (
        Row(("Enter",), "Connect", "remote ssh"),
        Row(("Up", "Down"), "In the list of the saved servers: the one before or after", "remote ssh"),
        Row(("F2",), "Give that server another name", "remote ssh rename"),
        Row(("Delete",), "Take that server out of the list", "remote ssh remove"),
        Row(("Esc",), "Stop connecting; else close the window", "remote ssh cancel"),
        Row(("Ctrl+W",), "Close the window"),
        Row(("F1",), "These keys"),
    ), CONNECT),
    Group("Calibration tables", (
        Row(("T",), "Amplitude or phase"),
        Row(("B",), "Both, the phase under the amplitude"),
        Row(("1", "2", "3", "4"), "Over frequency, over time, by antenna, or as a waterfall"),
        Row(("[", "]", "PgUp", "PgDown"), "Previous or next page of antennas"),
        Row(("{", "}"), "First or last page"),
        Row(("Ctrl+F",), "Find an antenna; Enter goes to the next one"),
        Row(("+", "-"), "Zoom in or out: about the pointer, or in all plots"),
        Row(("R", "Home"), "The whole plot"),
        Row(("Backspace", "Shift+Backspace"), "The view before, or the one after"),
        Row(("Arrow keys",), "Move the plots"),
        Row(("Scroll", "Drag", "Right-drag", "Double-click"), "Zoom, move, zoom to a box, go closer, as on the picture"),
        Row(("Right-click",), "One antenna alone, exact limits, and what else can be done there"),
        Row(("Esc",), "Step back: from the antenna found, from one alone, from a zoom"),
        Row(("Ctrl+O",), "Open a table"),
        Row(("F5",), "Read the table again"),
        Row(("Ctrl+S",), "Save the figure"),
        Row(("Ctrl+C",), "Copy the picture"),
    ), CALIBRATION),
    Group("A plot in a window of its own", (
        Row(("Scroll", "Drag", "Right-drag", "Double-click"), "Zoom, move, zoom to a box, go closer, as on the picture",
            "x-ray curve compare profile histogram"),
        Row(("+", "-"), "Zoom in or out: about the pointer, or in the middle"),
        Row(("R", "Home"), "The whole plot"),
        Row(("Backspace", "Shift+Backspace"), "The view before, or the one after"),
        Row(("Arrow keys",), "Move the plot"),
        Row(("Right-click",), "What can be done with it"),
        Row(("Ctrl+S",), "Save the figure", "export"),
        Row(("Ctrl+C",), "Copy the numbers, or the picture of a plot that has none to give"),
        Row(("Esc", "Ctrl+W"), "Close the window"),
        Row(("F1",), "These keys"),
    ), PLOT),
    Group("Log files", (
        Row(("Ctrl+F",), "Search; or just type. Down goes to the lines"),
        Row(("Esc",), "Show all lines again"),
        Row(("Ctrl+.", "Ctrl+,"), "Next or previous error"),
        Row(("Home", "End"), "First or last line"),
        Row(("Ctrl+T",), "Only the last lines, or all"),
        Row(("Ctrl+C",), "Copy the lines selected"),
        Row(("Double-click", "F2"), "Open a cell, to copy a part of it"),
        Row(("Ctrl+O",), "Open a log"),
        Row(("F5",), "Read the log again"),
        Row(("Ctrl+S", "Ctrl+E"), "Save the lines as CSV"),
    ), LOG_FILES),
    Group("Messages of SolarViewer", (
        Row(("Ctrl+F",), "Search; or just type"),
        Row(("Down",), "From the search to the messages"),
        Row(("Esc",), "Show all messages again; with all of them there, close the window"),
        Row(("End",), "Go to the latest message, which stays in view as more come"),
        Row(("Ctrl+C",), "Copy the text selected"),
    ), MESSAGES),
    Group("Save video", (
        Row(("Ctrl+Enter",), "Make the video"),
        Row(("Space",), "Take the frame of the list, or leave it out"),
    ), VIDEO),
    Group("Convert files", (
        Row(("Enter",), "Convert the images"),
        Row(("Double-click",), "Open a new file, on its row, in a new tab"),
        Row(("Ctrl+C",), "Copy the names of the files, of the selected rows or of all"),
    ), CONVERT),
    Group("Move the Sun to its place", (
        Row(("Enter",), "Move it, in all the images"),
        Row(("Arrow keys",), "On the picture: move the image by a pixel, with Shift by ten"),
        Row(("Double-click",), "Open a new file, on its row, in a new tab"),
    ), MOVE_SUN),
    Group("Dynamic spectra from Measurement Sets", (
        Row(("Enter",), "Create the spectrum; once it is there, open it"),
        Row(("Enter",), "In the fields Data and Container: read the data"),
        Row(("Ctrl+O",), "Choose the data"),
        Row(("F5",), "Read the data again"),
        Row(("Esc", "Ctrl+W"), "Close the window. It asks while a run goes on here; a job on a server goes on"),
        Row(("F1",), "These keys"),
    ), MEASUREMENT_SETS),
    Group("Solar radio calculator", (
        Row(("Tab", "Shift+Tab"), "The next value, or the one before; it is selected, to be typed over"),
        Row(("Ctrl+C",), "Copy the value that is selected"),
        Row(("Alt+Down",), "In the field Time: the calendar"),
    ), CALCULATOR),
    Group("Preferences", (
        Row(("Ctrl+Tab", "Ctrl+PgDown"), "Next page"),
        Row(("Ctrl+Shift+Tab", "Ctrl+PgUp"), "Previous page"),
        Row(("Esc", "Ctrl+W"), "Close the window: what was changed is kept already"),
    ), PREFERENCES),
)

# The few that are shown on the picture, for who begins
ON_A_CARD = ("play", "previous image", "next image", "whole image", "zoom in", "zoom out", "move", "region", "ruler",
             "undo", "find a command", "keyboard shortcuts")


# What the list calls the commands whose names are whole only under that of their menu,
# and that have no other one (places.Command.full)
IN_THE_LIST = {
    "one degree": "Zoom to 1° × 1°", "delete": "Delete what is selected", "annotate text": "Annotate with a text",
    "annotate arrow": "Annotate with an arrow", "aia look": "Look of AIA 171 Å", "magnetogram look": "Look of an HMI magnetogram",
}


def native(key):
    """``key`` as the keyboard of this computer has it: on a Mac, ⌘ for Ctrl."""
    return QKeySequence(key).toString(QKeySequence.NativeText) if sys.platform == "darwin" else key


def row_of(row):
    """The Row of a command's name (one that is a Row already stays)."""
    if isinstance(row, Row):
        return row
    command = COMMANDS[row]
    # (on many keyboards "=" is "+" without Shift: it does the same, which is said once)
    shown, like_plus = [], []
    for key in command.keys:
        (like_plus if key.endswith("=") else shown).append(key)
    text = IN_THE_LIST.get(row) or command.full or command.name
    return Row(tuple(map(native, shown)), text.rstrip("…"), " ".join((command.place, command.also, *like_plus)))


def groups_for(window=""):
    """The groups, those of ``window`` first, or the one with that title."""
    return sorted(GROUPS, key=lambda group: window not in (group.window, group.title))
