"""
The look of SolarViewer: palettes, design tokens and the stylesheet.

Everything visual comes from here. A widget is styled by what it is (its Qt
class) or by a role it is given with ``setObjectName`` (see ROLES); widgets
do not carry stylesheets of their own. Sizes of type are in points, so they
follow the display's scale factor; distances, heights and corners in pixels,
which Qt scales with the window.

One sign has one meaning, everywhere:

- the accent as a ground: the main action, and "on";
- a soft ground, or a raised thumb: chosen;
- the accent as text or a line: it goes somewhere (a link, the tab that is
  open), or shows how far (a slider, progress);
- a ring in the accent: here are the keys (ui/focus_ring.py);
- an outline: type here. Nothing else has one.
"""

from functools import lru_cache

from PyQt5.QtGui import QFontDatabase, QFont
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QAbstractButton, QApplication

from ..utils.saved_settings import saved
from .icons import get_resource_path, icon_url, svg_url

# Global flag to track if fonts are loaded
_fonts_loaded = False
_inter_font_family = "Inter"


def load_bundled_fonts():
    """Load bundled Inter font from assets folder for consistent appearance."""
    global _fonts_loaded, _inter_font_family

    if _fonts_loaded:
        return _inter_font_family

    font_files = [
        # Inter with figures that are all of one width, so that numbers stand under
        # each other (Qt 5 cannot turn the font's own ones on): the text of the
        # window. Matplotlib and the emoji's neighbours still ask for "Inter".
        "InterTabular-Regular.ttf",
        "InterTabular-Medium.ttf",
        "InterTabular-SemiBold.ttf",
        "Inter-Regular.ttf",
        "Inter-Medium.ttf",
        "Inter-SemiBold.ttf",
        "Inter-Bold.ttf",
    ]

    font_db = QFontDatabase()
    loaded_any = False

    for font_file in font_files:
        try:
            font_path = get_resource_path("assets", font_file)
            font_id = font_db.addApplicationFont(font_path)
            if font_id != -1:
                families = font_db.applicationFontFamilies(font_id)
                if families:
                    if not loaded_any:
                        _inter_font_family = families[0]
                    loaded_any = True
        except Exception as e:
            print(f"Could not load font {font_file}: {e}")

    # Load Noto Emoji as fallback for emoji characters
    try:
        emoji_path = get_resource_path("assets", "NotoEmoji-Regular.ttf")
        font_db.addApplicationFont(emoji_path)
    except Exception as e:
        print(f"Could not load emoji font: {e}")

    _fonts_loaded = True

    if loaded_any:
        app = QApplication.instance()
        if app:
            app.setFont(QFont(_inter_font_family, FONT_BODY))

    return _inter_font_family


# ===== Design tokens =====
# Type scale, in points: four sizes are enough for the whole application.
FONT_CAPTION = 9  # units, hints, keys, dates, the heads of tables, the axes of plots
FONT_BODY = 10  # everything else
FONT_SECTION = 11  # headings inside a window
FONT_TITLE = 18  # a window's or page's one title
# What Qt 5 draws for a font-weight of a style sheet is not what it says: 500 is
# SemiBold, 600 Bold. These are Medium, for what is pressed, and SemiBold, for
# headings; there is no Bold.
WEIGHT_REGULAR, WEIGHT_MEDIUM, WEIGHT_SEMIBOLD = 400, 456, 504
# Distances, in pixels: 4 within a pair (an icon and its word), 8 between
# controls and between rows, 12 inside a card, 16 at the edge of a window,
# 24 between groups, 32 between the parts of a page
SPACE_XS, SPACE_S, SPACE_M, SPACE_L, SPACE_XL, SPACE_XXL = 4, 8, 12, 16, 24, 32
# The heights of a control: in dense rows, the rule, on a page that is empty
CONTROL_SMALL, CONTROL_HEIGHT, CONTROL_LARGE = 24, 28, 36
FIELD_INSET = 11  # from the edge of a field or a list to its words: its line, 8 px, and 2 of Qt's
STATUS_DOT = 7  # the diameter of a status bar button's dot, in pixels
TAB_APART = 20  # between a tab's word and the next one's, in pixels
RADIUS_S = 4  # of boxes, thumbs, rows of a menu, key caps
RADIUS = 6  # of every control
RADIUS_LG = 10  # of cards and what floats over the page
FONT_FAMILY = "'Inter Tabular', 'Inter', 'Noto Emoji', 'Segoe UI', -apple-system, Arial, sans-serif"
MONO_FAMILY = "monospace"  # the generic family: Qt picks the system's fixed font

# The roles a widget takes with ``widget.setObjectName(role)``. A label or a
# button can also take a tone with ``set_tone``: "success", "warning" or "error"
# colour it accordingly, None clears it. What needs no role: a QPushButton is an
# ordinary button; a QGroupBox is a heading over its rows, with no frame.
ROLES = {
    # Words
    "Title": "a QLabel: the one title of a window or page, the one figure that leads",
    "Heading": "a QLabel heading a section, a card, a question",
    "Strong": "a QLabel in the weight of what is pressed: a name in a list",
    "Label": "a QLabel naming the field beside it",
    "Hint": "a QLabel with a sentence that explains, in small type",
    "Caption": "a QLabel with a unit, a date, a size: the smallest and faintest",
    "DialogTitle": "Title, as 1.4 named it",
    "SecondaryText": "a QLabel with a fact in small type, one step stronger than a Hint",
    "Meta": "Caption, as 1.4 named it",
    "Mono": "a QLabel in the monospace font: a path, a command (numbers need none)",
    "DetailName": "a QLabel naming the file a panel tells of",
    "Badge": "a QLabel with a short fact on a ground of its own (\"12 files\")",
    "Key": "a QLabel drawn as a key of the keyboard",
    "Tip": "a QLabel of advice, on a ground of its own",
    "StepNumber": "a QLabel with the number of a step in a circle (small=\"true\"; on=\"true\": the step is taken)",
    "NoticeText": "the QLabel of a Notice",
    # What is pressed
    "PrimaryButton": "the one main action of a window or dialog, filled with the accent",
    "GhostButton": "a quiet button, no ground until the pointer is on it: Cancel, Reset, \"Run in background\"",
    "LinkButton": "a text button that goes somewhere (\"Show folder\"; flush=\"true\": its text lines up "
    "with the text above and below it; inline=\"true\": no higher than its text)",
    "SmallLink": "the same in small type, in a line of text (\"Clear cache\")",
    "IconOnlyNBGButton": "a quiet button that is an icon",
    "RowButton": "a small one, in a row of a list",
    "AloneButton": "an icon by itself in the main window's header (on=\"true\": part of the button that says how "
    "images are combined, tinted as that)",
    "NavButton": "a quiet button in a bar (opens=\"true\": a menu, with an arrow after its text, or "
    "after its colour, swatch=\"true\"; "
    "opens=\"bare\": without one, \"…\")",
    "PlayButton": "the round button that plays a series (playing=\"true\": while it does)",
    "StripButton": "a quiet button of the strip under the picture: words, or two lines of them",
    "StripArrow": "a QToolButton, a small icon there",
    "StatusButton": "a quiet button in the status line (with a dot before its text: ui.widgets.StatusDotButton)",
    "ToolButton": "ui.controls.ToolButton, a tool with its name under its icon (it paints itself)",
    "Choice": "ui.controls.Choice, words with an arrow that open what they can be (it paints itself)",
    "DangerButton": "in a question, the button that deletes or stops something (ui/errors.py)",
    "PlainButton": "in a question, the harmless one beside it, which Enter presses",
    "PillButton": "the button on the pill that says what goes on (ui/activity.py)",
    "SplitMain": "the main half of ui.controls.SplitButton",
    "SplitArrow": "its arrow",
    "SplitQuiet": "the main half of a quiet one",
    "SplitQuietArrow": "its arrow",
    "FoldHeading": "a QToolButton: a heading that folds what is under it (ui.controls.Section; small=\"true\": "
    "of a part of a section)",
    "PickerTitle": "the month and year over the date picker",
    "Value": "the QLineEdit at the right of a slider: words, until the pointer comes to change them",
    "HeadingField": "a QLineEdit that is a heading in the same way: the name of what is under it",
    # What is on or off, and one of a few
    "Switch": "on or off, at once: ui.controls.Switch (it paints itself)",
    "Chip": "a QCheckBox on a ground of its own: one of a row where any number can be on (ui.widgets.chips)",
    "Segmented": "a QWidget holding a row of checkable buttons, one of them on (ui.widgets.segmented)",
    "LevelChip": "a QPushButton, a level of contours that is drawn or not, and the \"+\" after them (ui/level_chips.py)",
    "SizeCard": "a QToolButton: a size of a figure to choose, drawn over its name (dialogs/figure_window.py)",
    # Grounds and lines
    "Card": "a QFrame on the surface colour, its corners round",
    "Surface": "a QFrame on it with the corners of a control: a row",
    "Tile": "a small QFrame on the window's colour, on a surface: a figure with its name",
    "Banner": "a QFrame at the head of a window, on the surface (About)",
    "Field": "a QFrame drawn like a field that cannot be typed in, holding labels",
    "ImageWell": "a QFrame or QScrollArea showing a picture on black",
    "Rule": "a QFrame drawn as a 1px horizontal line",
    "VRule": "a QFrame drawn as a 1px vertical line",
    "TopBar": "a window's bar at its top (a line below)",
    "TabRow": "the row holding the image tabs on macOS (a line below)",
    "Rail": "the column of the tools at the image's left (a line on its right)",
    "CanvasBar": "the bar under the image (a line above)",
    "Timeline": "the strip with the images of the folder (a line above)",
    "Pinned": "a QFrame at the foot of a panel (a line above)",
    "Sidebar": "a QFrame column at a window's left (a line on its right)",
    "Inspector": "the main window's right column (a line on its left)",
    "InspectorTabs": "the QTabWidget under it, whose tabs start where its blocks do",
    "SidePanel": "a QFrame column at a window's right, on the surface: what one will get",
    "WindowHead": "the first line of a window that works on one thing (ui/work_window.py; bar=\"true\": "
    "of a viewer, a line below)",
    "WorkResult": "the large part of such a window, with what it makes",
    "WorkFoot": "its last line: what is going to happen, and the main button (a line above)",
    "MessageBanner": "a line that says what is wrong in a window, with the way out (ui/messages.py; "
    "tone=\"info\", \"success\", \"warning\" or \"error\"; under=\"line\": it keeps away from the one over it, "
    "over=\"edges\": and from what is under it, which goes from edge to edge)",
    # What lies over the page
    "Notice": "a QFrame over the foot of the image that says for a while what was done (ui/notice.py)",
    "OverlayCard": "a QFrame, the card of what is being waited for (ui/background.py), in a QDialog that is",
    "Clear": "nothing but what is in it",
    "Popover": "ui.card.Popover, a small window over the page (it paints its ground)",
    "CommandPalette": "the QFrame of the finder: a field over a list its delegate paints",
    "FindField": "the field at the end of the menu bar that opens the finder (a QPushButton)",
    "FindWords": "the words in it",
    "FocusRing": "the QFrame round the control that Tab came to (ui/focus_ring.py)",
    # Lists, rows, text
    "NavList": "a QListWidget of the sections of a window, in a Sidebar",
    "KeyValue": "a QTableWidget of names and values, on the ground it lies on",
    "FileList": "a QTreeView of files, its rows painted by their delegate",
    "RowList": "a QListView of things to go to, its rows painted by their delegate (ui/row_list.py)",
    "Console": "a QPlainTextEdit of log text, monospace",
    "QuietLog": "a QTextEdit of small log lines, no frame or ground",
    "ThinProgress": "a QProgressBar (every one is a bar of 4px)",
    "JobBar": "the same: how far some work is (ui/messages.py)",
    "DocumentTabs": "the QTabBar of the main window's image tabs",
    # The start page (ui/empty_canvas.py)
    "StartCard": "a QPushButton: a way in, an icon with a name and a line",
    "RecentTile": "a QPushButton: a file opened lately, or a session: its picture over three lines",
    "LargeButton": "the one button of an empty state",
    "OtherImage": "a QPushButton: an image that is open elsewhere, in the small form of the page",
    # Rows of cards
    "ChoiceRow": "a QFrame row of the card that starts a composite (live=\"true\": it can be made)",
    "LayerRow": "a QFrame row of the page Images (chosen=\"true\": what stands under the rows is about it)",
    # Panes side by side
    "PaneFrame": "a QFrame round one pane of a compare page (active=\"true\": its controls are at the right)",
    "PaneHeader": "the row over a pane: its badge, name, facts and buttons",
    "PaneBadge": "a QLabel with a pane's letter, on that pane's colour",
    "PaneName": "a QLabel with the name of a pane's file",
    "EmptySlot": "a dashed QFrame where a compare page's next image goes",
    "EditingRow": "the inspector's row naming the pane its controls edit",
    # The browser of a server's files
    "PathBar": "its path: a QFrame drawn as a field (editing=\"true\": while a path is typed)",
    "PathSegment": "a folder in it, a quiet button (current=\"true\": the last)",
    "PathSeparator": "the › between them",
    "PathEdit": "the QLineEdit the path bar turns into, no frame of its own",
    "PathSuggestions": "the QFrame that drops down under it: the folders that complete what is typed, or a note",
    "PlaceRow": "a quiet row of its column of places (current=\"true\": the folder shown)",
    "ServerRow": "a QFrame card of a saved server (selected=\"true\"; focused=\"true\": it has the keys)",
}

# The panes of a compare page, A to F: (background, letter) of each badge.
# Six hues at six brightnesses, from the lightest to the darkest, so the
# panes tell apart by brightness as well as hue, with the letter always
# there, which is read on every one of them (4.5:1).
PANE_COLORS_DARK = (
    ("#e8c547", "#161826"),
    ("#c9a0dc", "#161826"),
    ("#7aa2ff", "#161826"),
    ("#d9603b", "#161826"),
    ("#377c53", "#f5f4ff"),
    ("#5a4a9c", "#f5f4ff"),
)
PANE_COLORS_LIGHT = (
    ("#d4a712", "#1d1f2b"),
    ("#915ebd", "#ffffff"),
    ("#3d6fdd", "#ffffff"),
    ("#bf4a28", "#ffffff"),
    ("#2b6d45", "#ffffff"),
    ("#443683", "#ffffff"),
)
# The regions of the Time series window, each curve in the colour its outline
# has on the image: told apart by colour-blind eyes too, given out in this order
CURVE_COLORS_DARK = (
    "#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263",
)
CURVE_COLORS_LIGHT = (
    "#257de0", "#e0591a", "#00a17f", "#c98500", "#e0609a", "#008a17", "#6a4ce2", "#d93a3f",
)

# ===== Palettes =====
# The colours of 2.0, by what they are for. Neutral greys of one hue round the
# picture, so that they do not colour it; the owner's violet as the accent,
# which has one meaning: the main action, and "on" (``accent``, a ground), or
# what leads somewhere and has the keys (``accent_text``, text and lines).
# Every pair that occurs has its contrast (tests/test_design_tokens.py): 4.5
# for text, 3 for the part that says "this is a control" (``edge``).
DARK_TOKENS = {
    "canvas": "#0e0f12",  # behind the picture, nowhere else
    "window": "#17181c",  # windows, panels, bars
    "surface": "#1f2126",  # cards
    "overlay": "#25272d",  # menus, cards over the page, tooltips, notices
    "field": "#111215",  # what is typed into
    "fill": "#2b2e35",  # what is pressed, at rest; tracks
    "fill_hover": "#353941",  # under the pointer; the chosen row of a menu
    "fill_press": "#40454f",  # pressed; the thumb of a segment; a slider's groove
    "line": "#2f3238",  # the one line: between regions, round overlays, under rows
    "edge": "#767c89",  # says "control": of a field, a box, a switch that is off, a handle
    "text": "#eceef1",  # what is read
    "text_2": "#b6bac4",  # labels, icons, tabs not open
    "text_3": "#979da9",  # hints, units, keys, the heads of tables
    "text_off": "#707682",  # not now
    "accent": "#6d5fdb",  # the main button, a switch that is on, a tick
    "accent_over": "#7365df",
    "accent_press": "#6052c8",
    "on_accent": "#ffffff",
    "accent_text": "#aea4ff",  # links, the line under a tab, sliders, the ring of the keys, progress
    "accent_soft": "#322e54",  # a chosen row, the tool in the hand, a main button that waits
    "accent_soft_over": "#3a3562",
    "accent_soft_press": "#443e72",
    "success": "#4cc38a",
    "success_soft": "#163024",
    "warning": "#f0b849",
    "warning_soft": "#3a2d12",
    "error": "#ff8484",
    "error_soft": "#43222a",
    "error_fill": "#c9353f",  # a button that deletes, in the box that asks
    "error_fill_over": "#b72e38",
    "error_fill_press": "#a1262f",
    "info": "#74b4ff",
    "info_soft": "#1a2c44",
    "thumb": "#40454f",  # the raised part of what is chosen of a few
    "knob": "#ffffff",  # of a switch, a slider, a range
}
LIGHT_TOKENS = {
    "canvas": "#ffffff",
    "window": "#f4f5f7",
    "surface": "#ffffff",
    "overlay": "#ffffff",
    "field": "#ffffff",
    "fill": "#e6e8ec",
    "fill_hover": "#dbdee4",
    "fill_press": "#ced2da",
    "line": "#dcdfe4",
    "edge": "#7c8290",
    "text": "#1b1d22",
    "text_2": "#4d525d",
    "text_3": "#5f6572",
    "text_off": "#858b97",
    "accent": "#5b4bcf",
    "accent_over": "#4f40bd",
    "accent_press": "#4335a6",
    "on_accent": "#ffffff",
    "accent_text": "#5040c4",
    "accent_soft": "#e4e1fb",
    "accent_soft_over": "#d8d4f7",
    "accent_soft_press": "#cac4f2",
    "success": "#17734a",
    "success_soft": "#dcf2e5",
    "warning": "#865500",
    "warning_soft": "#fbeecb",
    "error": "#bf2630",
    "error_soft": "#fde4e4",
    "error_fill": "#c9353f",
    "error_fill_over": "#b72e38",
    "error_fill_press": "#a1262f",
    "info": "#1b5fbe",
    "info_soft": "#e0ecfd",
    "thumb": "#ffffff",
    "knob": "#ffffff",
}


DARK_PALETTE = {
    **DARK_TOKENS,
    "shadow": "rgba(0, 0, 0, 0.55)",
    "pane_colors": PANE_COLORS_DARK,
    "curve_colors": CURVE_COLORS_DARK,
    "curve": CURVE_COLORS_DARK[0],
}
LIGHT_PALETTE = {
    **LIGHT_TOKENS,
    "shadow": "rgba(27, 29, 34, 0.18)",
    "pane_colors": PANE_COLORS_LIGHT,
    "curve_colors": CURVE_COLORS_LIGHT,
    "curve": CURVE_COLORS_LIGHT[0],
}


def palette_for(theme):
    """The palette of ``theme`` ("dark" or "light")."""
    return LIGHT_PALETTE if theme == "light" else DARK_PALETTE


def _of(selectors, state=""):
    """Each of the ``selectors`` ("QToolButton, QPushButton#NavButton") in
    ``state`` (":hover"), as the head of a rule."""
    return ", ".join(selector.strip() + state for selector in selectors.split(","))


# The picture of an arrow of 14 px, which stands in its middle. So many pixels
# are a whole number of the screen's own at every scale in steps of 5 %: of a
# picture that is not, Qt leaves out a row, and the arrow is flat.
ARROW_BOX = 20


def _arrow(name, ink):
    """The ``image`` of an arrow of ``ink``, ARROW_BOX pixels square."""
    return f"url({icon_url(name, ink, 14, box=ARROW_BOX)})"


def _circles(name, width, height, *circles):
    """The address of a drawing ``name`` of so many pixels for a rule's
    ``image``: ``circles``, each (x, radius, fill, more attributes), in the
    middle of its height. (Of a circle by border-radius Qt draws a rough edge.)"""
    drawn = "".join(f'<circle cx="{x}" cy="{height / 2:g}" r="{r}" fill="{fill}" {more}/>' for x, r, fill, more in circles)
    size = f'viewBox="0 0 {width} {height}" width="{width}" height="{height}"'
    return svg_url(name, f'<svg xmlns="http://www.w3.org/2000/svg" {size}>{drawn}</svg>')


def get_stylesheet(palette):
    """The application stylesheet for ``palette``."""
    parts = (
        _grounds, _words, _buttons, _choices, _fields, _ticks, _sliders, _tabs, _lists, _rows, _start_page, _panes,
        _browser, _popups, _bars_of_progress, _scroll_bars, _qt_dialogs, _header,
    )
    return "\n".join(part(palette) for part in parts)


def _grounds(p):
    """Windows, bars, panels, cards, and the lines between them."""
    return f"""
    /* ===== Grounds ===== */
    /* (the weight too: what is in a box that is a heading would have its) */
    QWidget {{
        font-family: {FONT_FAMILY};
        font-size: {FONT_BODY}pt;
        font-weight: {WEIGHT_REGULAR};
        color: {p['text']};
    }}
    QMainWindow, QDialog, QMessageBox {{
        background-color: {p['window']};
    }}
    QScrollArea {{
        background-color: transparent;
        border: none;
    }}
    QScrollArea > QWidget > QWidget {{
        background-color: transparent;
    }}
    /* (a line, which can be gripped two pixels to either side of it, too) */
    QSplitter::handle {{
        background-color: {p['line']};
    }}
    QSplitter::handle:hover, QSplitter::handle:pressed {{
        background-color: {p['edge']};
    }}
    QSplitter::handle:horizontal {{
        width: 1px;
    }}
    QSplitter::handle:vertical {{
        height: 1px;
    }}

    /* Bars and columns: the window's ground, and one line towards what is beside them */
    QFrame#TopBar, QFrame#TabRow, QFrame#CanvasBar, QFrame#Timeline, QFrame#Pinned,
    QFrame#Rail, QFrame#Sidebar, QFrame#Inspector, QFrame#WindowHead, QFrame#WorkFoot {{
        background-color: {p['window']};
        border: none;
    }}
    QFrame#TopBar, QFrame#TabRow, QFrame#WindowHead[bar="true"] {{
        border-bottom: 1px solid {p['line']};
    }}
    QFrame#CanvasBar, QFrame#Timeline, QFrame#Pinned, QFrame#WorkFoot {{
        border-top: 1px solid {p['line']};
    }}
    QFrame#Rail, QFrame#Sidebar {{
        border-right: 1px solid {p['line']};
    }}
    QFrame#Inspector {{
        border-left: 1px solid {p['line']};
    }}
    /* (beside a handle, which is the line) */
    QSplitter > QFrame#Sidebar, QSplitter > QFrame#Inspector {{
        border: none;
    }}
    QFrame#SidePanel {{
        background-color: {p['surface']};
        border: none;
        border-left: 1px solid {p['line']};
    }}
    QFrame#Rule, QFrame#VRule {{
        background-color: {p['line']};
        border: none;
    }}
    QFrame#Rule {{
        min-height: 1px;
        max-height: 1px;
    }}
    QFrame#VRule {{
        min-width: 1px;
        max-width: 1px;
    }}

    QFrame#Card, QFrame#WorkResult {{
        background-color: {p['surface']};
        border: none;
        border-radius: {RADIUS_LG}px;
    }}
    QFrame#Surface {{
        background-color: {p['surface']};
        border: none;
        border-radius: {RADIUS}px;
    }}
    QFrame#Tile {{
        background-color: {p['window']};
        border: none;
        border-radius: {RADIUS}px;
    }}
    QFrame#Banner {{
        background-color: {p['surface']};
        border: none;
    }}
    QFrame#ImageWell, QScrollArea#ImageWell, QScrollArea#ImageWell > QWidget > QWidget {{
        background-color: #000000;
        border: none;
        border-radius: {RADIUS}px;
    }}
    /* (the well is black in either theme: what lies on it takes the dark one's colours) */
    QFrame#ImageWell QLabel {{
        color: {DARK_TOKENS['text_3']};
    }}
    QFrame#ImageWell QLabel#Heading {{
        color: {DARK_TOKENS['text']};
    }}
    QFrame#ImageWell QPushButton#LinkButton {{
        color: {DARK_TOKENS['accent_text']};
    }}
    /* (one that fills its place in a window from edge to edge) */
    QFrame#ImageWell[flat="true"] {{
        border-radius: 0px;
    }}

    QFrame#MessageBanner {{
        background-color: {p['info_soft']};
        border: none;
        border-radius: {RADIUS}px;
    }}
    QFrame#MessageBanner[under="line"] {{
        margin-top: {SPACE_M}px;
    }}
    /* (what is under it goes from edge to edge) */
    QFrame#MessageBanner[over="edges"] {{
        margin-bottom: {SPACE_M}px;
    }}
    QFrame#MessageBanner[tone="success"] {{
        background-color: {p['success_soft']};
    }}
    QFrame#MessageBanner[tone="warning"] {{
        background-color: {p['warning_soft']};
    }}
    QFrame#MessageBanner[tone="error"] {{
        background-color: {p['error_soft']};
    }}

    /* A group: a heading over its rows, with no frame round them */
    QGroupBox {{
        background-color: transparent;
        border: none;
        margin: 0px;
        padding: {SPACE_XL + 2}px 0px 0px 0px;  /* the title, and 8px as under every heading */
        font-size: {FONT_SECTION}pt;  /* the title's: Qt draws it in the box's font */
        font-weight: {WEIGHT_SEMIBOLD};
    }}
    QGroupBox::title {{
        subcontrol-origin: padding;
        subcontrol-position: top left;
        left: -2px;  /* (Qt sets it off by as much from the rows under it) */
        top: 0px;
        padding: 0px;
        color: {p['text']};
        background-color: transparent;
    }}
    QGroupBox::title:disabled {{
        color: {p['text_off']};
    }}
"""


def _words(p):
    """Labels, by what they say."""
    return f"""
    /* ===== Words ===== */
    QLabel {{
        background-color: transparent;
    }}
    QLabel#Title, QLabel#DialogTitle {{
        font-size: {FONT_TITLE}pt;
        font-weight: {WEIGHT_SEMIBOLD};
    }}
    QLabel#Heading {{
        font-size: {FONT_SECTION}pt;
        font-weight: {WEIGHT_SEMIBOLD};
    }}
    QLabel#Strong, QLabel#DetailName, QLabel#NoticeText {{
        font-weight: {WEIGHT_MEDIUM};
    }}
    QLabel#Label {{
        color: {p['text_2']};
    }}
    QLabel#SecondaryText {{
        color: {p['text_2']};
        font-size: {FONT_CAPTION}pt;
    }}
    QLabel#Hint, QLabel#Caption, QLabel#Meta {{
        color: {p['text_3']};
        font-size: {FONT_CAPTION}pt;
    }}
    /* Paths, commands and logs: the only places for the monospace font */
    *[mono="true"], *[mono="small"], QLabel#Mono {{
        font-family: {MONO_FAMILY};
    }}
    *[mono="small"] {{
        font-size: {FONT_CAPTION}pt;
    }}
    QLabel#Badge {{
        color: {p['text_2']};
        font-size: {FONT_CAPTION}pt;
        padding: 1px 6px;
        background-color: {p['fill']};
        border-radius: {RADIUS_S}px;
    }}
    QLabel#Key {{
        color: {p['text_2']};
        font-size: {FONT_CAPTION}pt;
        min-height: 16px;
        padding: 1px 6px;
        background-color: {p['fill']};
        border-radius: {RADIUS_S}px;
    }}
    QLabel#Tip {{
        padding: {SPACE_S}px {SPACE_M}px;
        background-color: {p['info_soft']};
        border-radius: {RADIUS}px;
    }}
    QLabel#StepNumber {{
        background-color: {p['fill']};
        font-weight: {WEIGHT_MEDIUM};
        border-radius: 14px;
        min-width: 28px;
        max-width: 28px;
        min-height: 28px;
        max-height: 28px;
    }}
    QLabel#StepNumber[small="true"] {{
        font-size: {FONT_CAPTION}pt;
        border-radius: 10px;
        min-width: 20px;
        max-width: 20px;
        min-height: 20px;
        max-height: 20px;
    }}
    QLabel#StepNumber[on="true"] {{
        background-color: {p['accent']};
        color: {p['on_accent']};
    }}
    QFrame#Field {{
        background-color: {p['field']};
        border: 1px solid {p['line']};
        border-radius: {RADIUS}px;
        min-height: {CONTROL_HEIGHT - 2}px;
    }}
    /* (by name: a role's id would outrank the tone) */
    {_of("QLabel, QLabel#Hint, QLabel#Caption, QLabel#Meta, QLabel#SecondaryText", '[tone="success"]')} {{
        color: {p['success']};
    }}
    {_of("QLabel, QLabel#Hint, QLabel#Caption, QLabel#Meta, QLabel#SecondaryText", '[tone="warning"]')} {{
        color: {p['warning']};
    }}
    {_of("QLabel, QLabel#Hint, QLabel#Caption, QLabel#Meta, QLabel#SecondaryText", '[tone="error"]')} {{
        color: {p['error']};
    }}
    QLabel#Badge[tone="warning"] {{
        color: {p['warning']};
        background-color: {p['warning_soft']};
    }}
    /* (a role's own colour would outrank that of a label that is greyed: a form
       that is locked dims all its text, not all but these) */
    {_of("QLabel, QLabel#Label, QLabel#SecondaryText, QLabel#Hint, QLabel#Caption, QLabel#Meta", ":disabled")},
    {_of("QLabel#Badge, QLabel#Key, QLabel#PathSeparator", ":disabled")} {{
        color: {p['text_off']};
    }}
"""


# Buttons that have no ground until the pointer is on them
_QUIET = (
    "QToolButton, QPushButton#GhostButton, QPushButton#NavButton, QPushButton#IconOnlyNBGButton, "
    "QPushButton#PickerTitle, QPushButton#StatusButton, QPushButton#StripButton, "
    "QPushButton#SplitQuiet, QToolButton#SplitQuietArrow, QPushButton#PathSegment"
)
# The main action: by its role, and in Qt's own boxes the button that Enter presses
_MAIN = (
    'QPushButton#PrimaryButton, QDialogButtonBox QPushButton:default, QPushButton#SplitMain[main="true"], '
    'QToolButton#SplitArrow[main="true"]'
)
_DANGER = 'QPushButton#DangerButton, QPushButton[tone="error"]'
_LINKS = "QPushButton#LinkButton, QPushButton#SmallLink"


def _buttons(p):
    """What is pressed: no outline, and one of them filled with the accent."""
    arrow, arrow_off = _arrow("chevron-down", p["text_2"]), _arrow("chevron-down", p["text_off"])
    return f"""
    /* ===== Buttons ===== */
    QPushButton, QToolButton#SplitArrow {{
        background-color: {p['fill']};
        color: {p['text']};
        border: none;
        border-radius: {RADIUS}px;
        padding: 0px 14px;
        min-height: {CONTROL_HEIGHT}px;
        font-weight: {WEIGHT_MEDIUM};
        text-align: center;  /* (said, Qt keeps an icon 4 px from its word; else there is no gap) */
    }}
    {_of("QPushButton, QToolButton#SplitArrow", ":hover")} {{
        background-color: {p['fill_hover']};
    }}
    {_of("QPushButton, QToolButton#SplitArrow", ":pressed")}, QToolButton#SplitArrow:open {{
        background-color: {p['fill_press']};
    }}
    /* (a step stronger than what is chosen on the page: beside another button
       it is told by more than its hue) */
    QPushButton:checked, QPushButton[held="true"] {{
        background-color: {p['accent_soft_over']};
    }}
    QPushButton:checked:hover, QPushButton:checked:pressed, QPushButton[held="true"]:hover {{
        background-color: {p['accent_soft_press']};
    }}
    {_of("QPushButton, QToolButton#SplitArrow", ":disabled")} {{
        background-color: {p['fill']};
        color: {p['text_off']};
    }}
    QPushButton::menu-indicator {{
        image: {arrow};
        width: {ARROW_BOX}px;
        height: {ARROW_BOX}px;
        margin: 0px -3px;  /* (it takes the room of the arrow) */
        subcontrol-position: right center;
        subcontrol-origin: padding;
        right: {SPACE_S}px;
    }}
    QPushButton::menu-indicator:disabled {{
        image: {arrow_off};
    }}

    {_MAIN} {{
        background-color: {p['accent']};
        color: {p['on_accent']};
    }}
    {_of(_MAIN, ":hover")} {{
        background-color: {p['accent_over']};
    }}
    {_of(_MAIN, ":pressed")} {{
        background-color: {p['accent_press']};
    }}
    {_of(_MAIN, ":disabled")} {{
        background-color: {p['accent_soft']};
        color: {p['text_3']};
    }}
    /* What deletes, in the box that asks. Beside it Enter presses the harmless
       one, which has the line that says so */
    {_DANGER} {{
        background-color: {p['error_fill']};
        color: {p['on_accent']};
    }}
    {_of(_DANGER, ":hover")} {{
        background-color: {p['error_fill_over']};
    }}
    {_of(_DANGER, ":pressed")} {{
        background-color: {p['error_fill_press']};
    }}
    {_of(_DANGER, ":disabled")} {{
        background-color: {p['fill']};
        color: {p['text_off']};
    }}
    QPushButton#PlainButton {{
        background-color: {p['fill']};
        color: {p['text']};
        border: 1px solid {p['fill']};
        min-height: {CONTROL_HEIGHT - 2}px;
    }}
    QPushButton#PlainButton:default {{
        border-color: {p['edge']};
    }}
    QPushButton#PlainButton:hover {{
        background-color: {p['fill_hover']};
    }}
    QPushButton#PlainButton:pressed {{
        background-color: {p['fill_press']};
    }}
    /* (24 high, its ends round: ui/activity.py) */
    QPushButton#PillButton {{
        background-color: {p['fill_hover']};
        border-radius: 12px;
        padding: 0px;
        min-width: 0px;
        min-height: 0px;
        font-weight: {WEIGHT_REGULAR};
    }}
    QPushButton#PillButton:hover {{
        background-color: {p['fill_press']};
    }}
    QPushButton#PillButton:pressed {{
        background-color: {p['line']};
    }}

    {_QUIET} {{
        background-color: transparent;
        color: {p['text_2']};
        border: none;
        border-radius: {RADIUS}px;
        font-weight: {WEIGHT_MEDIUM};
    }}
    {_of(_QUIET, ":hover")} {{
        background-color: {p['fill']};
        color: {p['text']};
    }}
    {_of(_QUIET, ":pressed")}, QToolButton#SplitQuietArrow:open {{
        background-color: {p['fill_hover']};
        color: {p['text']};
    }}
    {_of(_QUIET, ":checked")} {{
        background-color: {p['accent_soft']};
        color: {p['text']};
    }}
    {_of(_QUIET, ":checked:hover")} {{
        background-color: {p['accent_soft_over']};
    }}
    {_of(_QUIET, ":checked:pressed")} {{
        background-color: {p['accent_soft_press']};
    }}
    {_of(_QUIET, ":disabled")} {{
        background-color: transparent;
        color: {p['text_off']};
    }}
    {_of(_QUIET, ":checked:disabled")} {{
        background-color: {p['fill']};
    }}
    QPushButton#GhostButton {{
        padding: 0px 10px;
    }}
    /* (beside a heading: ui.controls.Section) */
    QPushButton#GhostButton[dense="true"] {{
        min-height: {CONTROL_SMALL}px;
    }}
    QPushButton#NavButton {{
        padding: 0px {SPACE_S}px;
        min-width: 0px;
    }}
    QPushButton#NavButton[opens="true"] {{
        padding-right: {SPACE_XL}px;
    }}
    QPushButton#NavButton[opens="true"]::menu-indicator {{
        right: 6px;
    }}
    QPushButton#NavButton[opens="bare"]::menu-indicator {{
        image: none;
        width: 0px;
    }}
    QPushButton#NavButton[swatch="true"] {{
        text-align: left;
    }}
    /* (a push button gives its icon 4 px more: 28 by 28 round one of 16) */
    QPushButton#IconOnlyNBGButton {{
        padding: 6px 4px;
        min-width: 20px;
        min-height: 16px;
    }}
    QPushButton#PickerTitle {{
        color: {p['text']};
        padding: 0px {SPACE_S}px;
        text-align: left;
    }}
    QPushButton#PickerTitle:disabled {{
        color: {p['text']};
    }}
    QPushButton#StatusButton {{
        padding: 0px {SPACE_S}px;
        min-height: 21px;  /* (in a line of 25: its words stand on that of the others) */
        border-radius: {RADIUS_S}px;
        font-size: {FONT_CAPTION}pt;
    }}
    QPushButton#StatusButton[dot="true"] {{
        padding-left: {SPACE_S + STATUS_DOT + 6}px;  /* its dot, then 6px */
    }}
    QPushButton#StatusButton[tone="success"] {{
        color: {p['success']};
    }}
    QPushButton#StatusButton[tone="warning"] {{
        color: {p['warning']};
    }}
    QPushButton#StatusButton[tone="error"] {{
        color: {p['error']};
    }}
    /* (Qt makes a tool button 3 px larger than what is in it: 28 by 28 round an icon of 16) */
    QToolButton {{
        padding: 5px 4px 4px 5px;
    }}
    QToolButton#RowButton {{
        padding: 0px;
        min-width: {CONTROL_SMALL}px;
        min-height: {CONTROL_SMALL}px;
        border-radius: {RADIUS_S}px;
    }}
    QToolButton::menu-indicator {{
        image: none;
        width: 0px;
    }}
    /* (its menu has a part of its own: setPopupMode(MenuButtonPopup)) */
    QToolButton[popupMode="1"] {{
        padding-right: 20px;
    }}
    QToolButton::menu-button {{
        border: none;
        width: 16px;
    }}
    QToolButton::menu-arrow {{
        image: {arrow};
        width: {ARROW_BOX}px;
        height: {ARROW_BOX}px;
    }}
    QToolButton::menu-arrow:disabled {{
        image: {arrow_off};
    }}
    QToolBar {{
        background-color: {p['window']};
        border: none;
        padding: 2px;
        spacing: 2px;
    }}
    QToolBar::separator {{
        background-color: {p['line']};
        width: 1px;
        margin: {SPACE_XS}px;
    }}

    /* The strip under the picture (ui/timeline.py) */
    QPushButton#PlayButton {{
        border-radius: {CONTROL_LARGE // 2}px;
        padding: 0px;
        min-width: {CONTROL_LARGE}px;
        max-width: {CONTROL_LARGE}px;
        min-height: {CONTROL_LARGE}px;
        max-height: {CONTROL_LARGE}px;
    }}
    QPushButton#PlayButton[playing="true"] {{
        background-color: {p['accent_soft']};
    }}
    QPushButton#PlayButton[playing="true"]:hover {{
        background-color: {p['accent_soft_over']};
    }}
    QPushButton#StripButton {{
        padding: 0px {SPACE_S}px;
        min-width: 0px;
        min-height: 0px;
    }}
    QPushButton#StripButton::menu-indicator {{
        image: none;
        width: 0px;
    }}
    QToolButton#StripArrow {{
        padding: 0px;
        border-radius: {RADIUS_S}px;
    }}

    {_LINKS} {{
        background-color: transparent;
        color: {p['accent_text']};
        border-radius: {RADIUS_S}px;
        padding: 0px {SPACE_XS}px;
        min-height: 20px;
    }}
    {_of(_LINKS, ":hover")}, {_of(_LINKS, ":pressed")} {{
        background-color: transparent;
        text-decoration: underline;
    }}
    {_of(_LINKS, ":disabled")} {{
        background-color: transparent;
        color: {p['text_off']};
    }}
    /* At an end of a line: its text lines up with the lines above and below */
    QPushButton#LinkButton[flush="true"] {{
        padding: 0px;
    }}
    QPushButton#LinkButton[inline="true"] {{
        min-height: 0px;
    }}
    QPushButton#SmallLink {{
        font-size: {FONT_CAPTION}pt;
        padding: 0px;
        text-align: left;
    }}

    /* A main action with an arrow for what belongs to it: two buttons, one look
       (ui/controls.py) */
    QPushButton#SplitMain, QToolButton#SplitArrow, QPushButton#SplitQuiet, QToolButton#SplitQuietArrow {{
        max-height: {CONTROL_HEIGHT}px;
    }}
    QPushButton#SplitMain {{
        padding: 0px 10px 0px {SPACE_M}px;
        border-top-right-radius: 0px;
        border-bottom-right-radius: 0px;
    }}
    QPushButton#SplitMain[bare="true"] {{
        padding: 0px {SPACE_XS}px;
    }}
    QToolButton#SplitArrow {{
        padding: 0px;
        min-width: 24px;
        max-width: 24px;
        border-top-left-radius: 0px;
        border-bottom-left-radius: 0px;
    }}
    QPushButton#SplitQuiet {{
        padding: 0px {SPACE_XS}px 0px {SPACE_S}px;
    }}
    QToolButton#SplitQuietArrow {{
        padding: 0px;
        min-width: 18px;
        max-width: 18px;
        min-height: {CONTROL_HEIGHT}px;
    }}
    QToolButton#FoldHeading {{
        border-radius: {RADIUS_S}px;
        padding: 0px {SPACE_XS}px 0px 0px;
        min-height: {CONTROL_SMALL - 3}px;
        color: {p['text']};
        font-size: {FONT_SECTION}pt;
        font-weight: {WEIGHT_SEMIBOLD};
    }}
    QToolButton#FoldHeading[small="true"] {{
        color: {p['text_2']};
        font-size: {FONT_BODY}pt;
        font-weight: {WEIGHT_MEDIUM};
    }}
    QToolButton#FoldHeading:hover {{
        background-color: {p['fill']};
    }}
    QToolButton#FoldHeading:pressed {{
        background-color: {p['fill_hover']};
    }}
    QToolButton#FoldHeading:disabled {{
        color: {p['text_off']};
    }}
    /* (that it is open its arrow says, and what is under it: nothing is on) */
    QToolButton#FoldHeading:checked {{
        background-color: transparent;
    }}
    QToolButton#FoldHeading:checked:hover {{
        background-color: {p['fill']};
    }}

    /* One order everywhere: other actions, Cancel, then the main action. None narrower than 72 */
    QDialogButtonBox {{
        button-layout: 3;
        dialogbuttonbox-buttons-have-icons: 0;
    }}
    QDialogButtonBox QPushButton, QPushButton[foot="true"] {{
        min-width: 44px;
    }}
    QDialogButtonBox QPushButton#GhostButton, QPushButton#GhostButton[foot="true"] {{
        min-width: 52px;
    }}
    /* (with no ground to be seen, a wide one would begin nowhere in particular) */
    QDialogButtonBox QPushButton#GhostButton[extra="true"] {{
        min-width: 0px;
    }}
"""


def _choices(p):
    """One of a few: the words on the track that ui/controls.py paints."""
    words = "QWidget#Segmented QPushButton, QFrame#Segmented QPushButton, QWidget#Segmented QToolButton, QFrame#Segmented QToolButton"
    return f"""
    /* ===== One of a few ===== */
    /* (its track and its thumb are painted: ui/controls.py) */
    QWidget#Segmented, QFrame#Segmented {{
        background-color: transparent;
        border: none;
    }}
    {words} {{
        background-color: transparent;
        color: {p['text_2']};
        border: none;
        border-radius: {RADIUS_S}px;
        padding: 0px {SPACE_M}px;
        min-height: 24px;
        max-height: 24px;
        font-weight: {WEIGHT_MEDIUM};
    }}
    QWidget#Segmented QPushButton#IconOnlyNBGButton {{
        padding: 0px {SPACE_XS}px;  /* (as wide as any icon button) */
    }}
    {_of(words, ":hover")} {{
        color: {p['text']};
        background-color: transparent;
    }}
    {_of(words, ":pressed:!checked")} {{
        background-color: {p['fill_hover']};
    }}
    {_of(words, ":checked")} {{
        background-color: transparent;
        color: {p['text']};
    }}
    {_of(words, ":disabled")} {{
        color: {p['text_off']};
        background-color: transparent;
    }}
    /* (words of one letter: S M L) */
    QWidget#Segmented[letters="true"] QPushButton {{
        padding: 0px {SPACE_S}px;
    }}
    /* (a bar too narrow for all that is in it: pipeline/view_dynamic_spectra_GUI.py) */
    QFrame#CanvasBar[tight="true"] QWidget#Segmented QPushButton {{
        padding: 0px 5px;
    }}
    QFrame#CanvasBar[tight="true"] QWidget#Segmented QToolButton {{
        padding: 0px 6px;
    }}
    /* (where the buttons share the room there is: core/time_page.py) */
    QFrame#Segmented[tight="true"] QPushButton, QFrame#Segmented[tight="true"] QToolButton {{
        padding: 0px {SPACE_XS}px;
    }}
    QFrame#CanvasBar[tight="true"] > QPushButton {{
        padding: 0px {SPACE_S}px;
    }}
    QWidget#Segmented QLabel {{
        color: {p['text_3']};
        padding: 0px {SPACE_XS}px;
    }}
    /* (a box at the end of the track, for the rest: it paints itself) */
    QWidget#Segmented QComboBox {{
        min-height: 24px;
        max-height: 24px;
        padding: 0px;
    }}
    QToolButton#SizeCard {{
        background-color: {p['surface']};
        color: {p['text_2']};
        border: none;
        border-radius: {RADIUS}px;
        padding: {SPACE_S}px 0px {SPACE_XS}px 0px;
        font-size: {FONT_CAPTION}pt;
        font-weight: {WEIGHT_MEDIUM};
    }}
    QToolButton#SizeCard:hover {{
        background-color: {p['fill']};
    }}
    QToolButton#SizeCard:checked {{
        background-color: {p['accent_soft_over']};
        color: {p['text']};
    }}
    QToolButton#SizeCard:disabled {{
        color: {p['text_off']};
    }}
"""


_TYPED = "QLineEdit, QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit, QDateTimeEdit"
_STEPPED = "QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit, QDateTimeEdit"
_TEXTS = "QTextEdit, QPlainTextEdit"


def _fields(p):
    """What is typed into: a ground let into the page, with a line at its foot.
    A list that drops down is pressed, not typed into: it looks as a button."""

    def arrow(name, ink):
        return _arrow(name, p[ink])

    return f"""
    /* ===== Fields ===== */
    {_TYPED}, {_TEXTS}, QComboBox:editable, QFrame#PathBar {{
        background-color: {p['field']};
        color: {p['text']};
        border: 1px solid {p['line']};
        border-bottom-color: {p['edge']};
        border-radius: {RADIUS}px;
        selection-background-color: {p['accent']};
        selection-color: {p['on_accent']};
    }}
    {_TYPED} {{
        padding: 0px {SPACE_S}px;
        min-height: {CONTROL_HEIGHT - 2}px;
    }}
    {_of(_TYPED, ":hover")}, {_of(_TEXTS, ":hover")}, QComboBox:editable:hover, QFrame#PathBar:hover {{
        border-color: {p['edge']};
    }}
    /* (the line of a field that has the keys is thicker: its text stays where it was) */
    {_of(_TYPED, ":focus")} {{
        border: 2px solid {p['accent_text']};
        padding: 0px {SPACE_S - 1}px;
        min-height: {CONTROL_HEIGHT - 4}px;
    }}
    /* (its words begin where those of a field do; the scroll bar stays at the edge) */
    {_TEXTS} {{
        padding: 1px 1px 1px 6px;
    }}
    {_of(_TEXTS, ":editable:focus")}, QComboBox:editable:focus, QFrame#PathBar[editing="true"] {{
        border: 2px solid {p['accent_text']};
        padding: 0px;
    }}
    {_of(_TEXTS, ":editable:focus")} {{
        padding-left: 5px;
    }}
    QLineEdit[tone="error"], QLineEdit[tone="error"]:hover, QLineEdit[tone="error"]:focus {{
        border-color: {p['error']};
    }}
    {_of(_TYPED, ":disabled")}, {_of(_TEXTS, ":disabled")}, QComboBox:editable:disabled {{
        background-color: transparent;
        border-color: {p['line']};
        color: {p['text_off']};
    }}
    /* (the number beside a slider: words, until the pointer comes to it) */
    QLineEdit#Value {{
        background-color: transparent;
        border-color: transparent;
        padding: 0px {SPACE_XS}px;
    }}
    QLineEdit#Value:hover {{
        border-color: {p['edge']};
    }}
    QLineEdit#Value:focus {{
        background-color: {p['field']};
        border-color: {p['accent_text']};
        padding: 0px {SPACE_XS - 1}px;
    }}
    /* (the name of a region: core/region_panel.py; as high as the headings of the other blocks) */
    QLineEdit#HeadingField {{
        background-color: transparent;
        border-color: transparent;
        padding: 0px {SPACE_XS - 1}px;
        min-height: {CONTROL_SMALL - 2}px;
        font-size: {FONT_SECTION}pt;
        font-weight: {WEIGHT_SEMIBOLD};
    }}
    QLineEdit#HeadingField:hover {{
        background-color: {p['fill']};
    }}
    QLineEdit#HeadingField:focus {{
        background-color: {p['field']};
        border-color: {p['accent_text']};
        padding: 0px {SPACE_XS - 2}px;
        min-height: {CONTROL_SMALL - 4}px;
    }}
    /* (whatever the palette has for a placeholder, Qt 5 draws it at half the
       strength of the colour a field has here, too faint to read. Two words
       are no colour to it: what is typed and the placeholder then have the
       palette's own, which are apply_theme's) */
    QLineEdit, QLineEdit:disabled, QPlainTextEdit:enabled {{
        color: none none;
    }}

    {_of(_STEPPED, "::up-button")}, {_of(_STEPPED, "::down-button")} {{
        subcontrol-origin: border;
        width: 20px;
        height: {CONTROL_HEIGHT // 2 - 1}px;
        border: none;
        background-color: transparent;
    }}
    {_of(_STEPPED, "::up-button")} {{
        subcontrol-position: top right;
        top: 1px;
    }}
    {_of(_STEPPED, "::down-button")} {{
        subcontrol-position: bottom right;
        bottom: 1px;
    }}
    {_of(_STEPPED, "::up-arrow")} {{
        image: {arrow('chevron-up', 'text_3')};
        width: {ARROW_BOX}px;
        height: {ARROW_BOX}px;
    }}
    {_of(_STEPPED, "::down-arrow")} {{
        image: {arrow('chevron-down', 'text_3')};
        width: {ARROW_BOX}px;
        height: {ARROW_BOX}px;
    }}
    {_of(_STEPPED, "::up-arrow:hover")} {{
        image: {arrow('chevron-up', 'text')};
    }}
    {_of(_STEPPED, "::down-arrow:hover")} {{
        image: {arrow('chevron-down', 'text')};
    }}
    {_of(_STEPPED, "::up-arrow:disabled")}, {_of(_STEPPED, "::up-arrow:off")} {{
        image: {arrow('chevron-up', 'text_off')};
    }}
    {_of(_STEPPED, "::down-arrow:disabled")}, {_of(_STEPPED, "::down-arrow:off")} {{
        image: {arrow('chevron-down', 'text_off')};
    }}

    QComboBox {{
        min-height: {CONTROL_HEIGHT}px;
    }}
    QComboBox:!editable {{
        background-color: {p['fill']};
        color: {p['text']};
        border: none;
        border-radius: {RADIUS}px;
        padding: 0px {SPACE_S + 6}px 0px {FIELD_INSET}px;  /* (as wide as its list, which has a column of ticks) */
    }}
    QComboBox[tight="true"]:!editable {{  /* (its width is given: its words go as far as the arrow) */
        padding-right: 0px;
    }}
    QComboBox:!editable:hover {{
        background-color: {p['fill_hover']};
    }}
    QComboBox:!editable:on {{
        background-color: {p['fill_press']};
    }}
    QComboBox:!editable:disabled {{
        background-color: {p['fill']};
        color: {p['text_off']};
    }}
    QComboBox:editable {{
        padding: 0px {SPACE_S}px 0px {FIELD_INSET - 1}px;
        min-height: {CONTROL_HEIGHT - 2}px;
    }}
    QComboBox:editable:focus {{
        padding: 0px {SPACE_S - 1}px 0px {FIELD_INSET - 2}px;
        min-height: {CONTROL_HEIGHT - 4}px;
    }}
    QComboBox::drop-down {{
        border: none;
        width: 24px;
    }}
    QComboBox::down-arrow {{
        image: {arrow('chevron-down', 'text_2')};
        width: {ARROW_BOX}px;
        height: {ARROW_BOX}px;
    }}
    QComboBox::down-arrow:disabled {{
        image: {arrow('chevron-down', 'text_off')};
    }}

    /* Text of several lines */
    QPlainTextEdit#Console {{
        font-family: {MONO_FAMILY};
        font-size: {FONT_CAPTION}pt;
    }}
    QTextEdit#QuietLog {{
        font-family: {MONO_FAMILY};
        font-size: {FONT_CAPTION}pt;
        color: {p['text_2']};
        background-color: transparent;
        border: none;
        padding: 0px;
    }}
"""


def _ticks(p):
    """Check boxes and round buttons."""

    def tick(name, ink):
        return f"url({icon_url(name, p[ink], 14, 3, box=16)})"

    boxes = "QCheckBox::indicator, QRadioButton::indicator, QAbstractItemView::indicator"
    return f"""
    /* ===== What is ticked ===== */
    QCheckBox, QRadioButton {{
        background-color: transparent;
        min-height: {CONTROL_SMALL}px;
        spacing: {SPACE_S}px;
    }}
    QCheckBox:disabled, QRadioButton:disabled {{
        color: {p['text_off']};
    }}
    {boxes} {{
        width: 14px;
        height: 14px;
        border: 1px solid {p['edge']};
        border-radius: {RADIUS_S}px;
        background-color: {p['field']};
    }}
    /* (a circle: half of all of it, its line too) */
    QRadioButton::indicator {{
        border-radius: 8px;
    }}
    {_of(boxes, ":hover")} {{
        border-color: {p['text_2']};
    }}
    {_of(boxes, ":pressed")} {{
        background-color: {p['fill_press']};
    }}
    /* (no line: what is drawn in it is 16 px then, a whole number of the screen's own at 125 %) */
    {_of(boxes, ":checked")}, {_of(boxes, ":indeterminate")} {{
        width: 16px;
        height: 16px;
        border: none;
        background-color: {p['accent']};
        image: {tick('check', 'on_accent')};
    }}
    QRadioButton::indicator:checked {{
        image: {tick('dot', 'on_accent')};
    }}
    QCheckBox::indicator:indeterminate, QAbstractItemView::indicator:indeterminate {{
        image: {tick('minus', 'on_accent')};
    }}
    {_of(boxes, ":checked:hover")} {{
        background-color: {p['accent_over']};
    }}
    {_of(boxes, ":checked:pressed")} {{
        background-color: {p['accent_press']};
    }}
    {_of(boxes, ":disabled")} {{
        border-color: {p['line']};
        background-color: transparent;
    }}
    {_of(boxes, ":checked:disabled")} {{
        background-color: {p['fill_hover']};
        image: {tick('check', 'text_off')};
    }}
    QRadioButton::indicator:checked:disabled {{
        image: {tick('dot', 'text_off')};
    }}

    /* One of a row where any number can be on: a tick of its own on a ground of its own */
    QCheckBox#Chip {{
        background-color: {p['fill']};
        color: {p['text_2']};
        border: none;
        border-radius: {RADIUS}px;
        padding: 0px 10px 0px {SPACE_S}px;
        min-height: {CONTROL_HEIGHT}px;
        spacing: 6px;
        font-weight: {WEIGHT_MEDIUM};
    }}
    QCheckBox#Chip:hover {{
        color: {p['text']};
        background-color: {p['fill_hover']};
    }}
    QCheckBox#Chip:checked {{
        color: {p['text']};
        background-color: {p['accent_soft_over']};
    }}
    QCheckBox#Chip:checked:hover {{
        background-color: {p['accent_soft_press']};
    }}
    QCheckBox#Chip:disabled, QCheckBox#Chip:checked:disabled {{
        color: {p['text_off']};
        background-color: {p['fill']};
    }}

    /* One of a row of levels (ui.level_chips): with a ground, and bright, while it is drawn */
    QPushButton#LevelChip {{
        background-color: transparent;
        color: {p['text_3']};
        border: none;
        border-radius: {RADIUS}px;
        padding: 0px;
        min-width: 0px;
        min-height: {CONTROL_HEIGHT}px;
        max-height: {CONTROL_HEIGHT}px;
        font-weight: {WEIGHT_MEDIUM};
    }}
    QPushButton#LevelChip:hover {{
        color: {p['text']};
        background-color: {p['fill_hover']};
    }}
    QPushButton#LevelChip:checked {{
        color: {p['text']};
        background-color: {p['accent_soft_over']};
    }}
    QPushButton#LevelChip:checked:hover, QPushButton#LevelChip:pressed {{
        color: {p['text']};
        background-color: {p['accent_soft_press']};
    }}
    QPushButton#LevelChip:disabled {{
        color: {p['text_off']};
    }}
"""


def _sliders(p):
    """A groove, how far it is set, and a handle with a halo under the pointer."""

    def handle(halo=0, ground="knob"):
        """``halo``: how strong it is, in per cent."""
        circles = [(12, 6.5, p[ground], f'stroke="{p["edge"]}"')]
        if halo:
            circles.insert(0, (12, 12, p["accent_text"], f'fill-opacity="{halo / 100:g}"'))
        return "url({})".format(_circles(f"handle-{halo}-{p[ground][1:]}-{p['edge'][1:]}", 24, 24, *circles))

    return f"""
    /* ===== Sliders ===== */
    QSlider {{
        min-height: {CONTROL_SMALL}px;
    }}
    QSlider::groove:horizontal {{
        height: 4px;
        background-color: {p['fill_press']};
        border-radius: 2px;
    }}
    QSlider::sub-page:horizontal {{
        background-color: {p['accent_text']};
        border-radius: 2px;
    }}
    QSlider::groove:horizontal:disabled, QSlider::sub-page:horizontal:disabled {{
        background-color: {p['fill_hover']};
    }}
    /* (14 px of it are seen at rest, and it goes to the ends of the groove) */
    QSlider::handle:horizontal {{
        width: 24px;
        height: 24px;
        margin: -10px -5px;
        background-color: transparent;
        image: {handle()};
    }}
    QSlider::handle:horizontal:hover {{
        image: {handle(22)};
    }}
    QSlider::handle:horizontal:pressed {{
        image: {handle(32)};
    }}
    QSlider::handle:horizontal:disabled {{
        image: {handle(ground='fill_press')};
    }}
"""


def _tabs(p):
    """Pages, by their names; the images' own tabs."""

    def arrow(name, ink="text_2"):
        return _arrow(name, p[ink])

    return f"""
    /* ===== Tabs: a line under the one that is open ===== */
    QTabWidget::pane {{
        border: none;
        border-top: 1px solid {p['line']};
        background-color: transparent;
        padding: 0px;
    }}
    QTabBar::tab {{
        background-color: transparent;
        color: {p['text_2']};
        padding: 9px 0px {SPACE_S}px 0px;
        margin-right: {TAB_APART}px;
        font-weight: {WEIGHT_MEDIUM};
        border: none;
        border-bottom: 2px solid transparent;
    }}
    QTabBar::tab:hover {{
        color: {p['text']};
    }}
    QTabBar::tab:selected {{
        color: {p['text']};
        border-bottom-color: {p['accent_text']};
    }}
    QTabBar::tab:disabled {{
        color: {p['text_off']};
    }}
    QTabWidget#InspectorTabs::tab-bar {{
        left: {SPACE_L}px;
    }}
    /* (two arrows, over the last of more tabs than there is room for; the names are Qt's) */
    QToolButton#ScrollLeftButton, QToolButton#ScrollRightButton {{
        background-color: {p['window']};
        border: none;
        border-radius: 0px;
        padding: 0px;
    }}
    QToolButton#ScrollLeftButton::left-arrow, QToolButton#ScrollRightButton::right-arrow {{
        width: {ARROW_BOX}px;
        height: {ARROW_BOX}px;
    }}
    QToolButton#ScrollLeftButton::left-arrow {{
        image: {arrow('chevron-left')};
    }}
    QToolButton#ScrollRightButton::right-arrow {{
        image: {arrow('chevron-right')};
    }}
    QToolButton#ScrollLeftButton::left-arrow:disabled {{
        image: {arrow('chevron-left', 'text_off')};
    }}
    QToolButton#ScrollRightButton::right-arrow:disabled {{
        image: {arrow('chevron-right', 'text_off')};
    }}

    /* The images: what is open stands on a ground of its own (it is dragged over the others) */
    QTabBar#DocumentTabs::tab {{
        padding: 0px {SPACE_S}px 0px {SPACE_M}px;
        margin: 0px;
        min-height: 24px;
        max-height: 24px;
        border: none;
        border-radius: {RADIUS}px;
    }}
    QTabBar#DocumentTabs::tab:hover {{
        background-color: {p['fill']};
    }}
    QTabBar#DocumentTabs::tab:selected {{
        background-color: {p['fill_hover']};
    }}
    QTabBar#DocumentTabs::close-button {{
        image: url({icon_url('x', p['text_2'], 16)});
        subcontrol-position: right;
        subcontrol-origin: padding;
        margin-left: 2px;
        width: 16px;
        height: 16px;
        padding: 1px;  /* (Qt draws it in a box of 20: 16 are left, as on a button) */
    }}
    QTabBar#DocumentTabs::close-button:hover {{
        background-color: {p['fill_press']};
        border-radius: {RADIUS_S}px;
    }}
    /* (the ends fade, and there is a list of all: ui/document_tabs.py) */
    QTabBar#DocumentTabs::tear, QTabBar#DocumentTabs::scroller {{
        border: none;
        width: 0px;
    }}
"""


def _lists(p):
    """Lists, trees and tables: rows on the surface, a line under those of a table."""
    lists = "QListWidget, QListView, QTreeWidget, QTreeView, QTableWidget, QTableView"
    return f"""
    /* ===== Lists, trees, tables ===== */
    {lists} {{
        background-color: {p['surface']};
        alternate-background-color: {p['surface']};
        border: none;
        border-radius: {RADIUS}px;
        gridline-color: {p['line']};
        selection-background-color: {p['accent_soft']};
        selection-color: {p['text']};
        outline: none;
    }}
    QListWidget::item, QListView::item, QTreeWidget::item, QTreeView::item {{
        padding: {SPACE_XS}px {SPACE_S}px;
        border: none;
    }}
    QTableWidget::item, QTableView::item {{
        padding: {SPACE_XS}px {SPACE_S}px;
        border: none;
        border-bottom: 1px solid {p['line']};
    }}
    QAbstractItemView::item:hover {{
        background-color: {p['fill']};
    }}
    QAbstractItemView::item:selected {{
        background-color: {p['accent_soft']};
        color: {p['text']};
    }}
    QAbstractItemView::item:disabled {{
        color: {p['text_off']};
    }}
    QAbstractItemView::item:selected:disabled {{
        background-color: {p['fill']};
    }}
    /* (as large as the step from a row to those under it, 16 px: SourceTree) */
    QTreeView::branch {{
        background-color: transparent;
    }}
    QTreeView::branch:has-children:closed {{
        image: url({icon_url('chevron-right', p['text_2'], 14, box=16)});
    }}
    QTreeView::branch:has-children:open {{
        image: url({icon_url('chevron-down', p['text_2'], 14, box=16)});
    }}
    /* (the part of a header past its last section) */
    QHeaderView {{
        background-color: transparent;
        border: none;
    }}
    QHeaderView::section {{
        background-color: transparent;
        color: {p['text_3']};
        font-size: {FONT_CAPTION}pt;
        font-weight: {WEIGHT_MEDIUM};
        padding: {SPACE_XS}px {SPACE_S}px;
        border: none;
        border-bottom: 1px solid {p['line']};
    }}
    /* A column's title starts where its cells' text does (Qt gives a
       cell's text a margin of its own on top of the padding) */
    QHeaderView::section:horizontal {{
        padding-left: {SPACE_S + 3}px;
    }}
    QHeaderView::section:hover {{
        color: {p['text']};
    }}
    QHeaderView::up-arrow, QHeaderView::down-arrow {{
        subcontrol-origin: padding;
        subcontrol-position: center right;
        width: {ARROW_BOX}px;
        height: {ARROW_BOX}px;
        margin: 0px -3px;
    }}
    QHeaderView::up-arrow {{
        image: {_arrow('chevron-up', p['text_2'])};
    }}
    QHeaderView::down-arrow {{
        image: {_arrow('chevron-down', p['text_2'])};
    }}
    /* (Qt's file window asks for its titles at the top) */
    QFileDialog QHeaderView::section:horizontal {{
        padding-top: {2 * SPACE_XS}px;
        padding-bottom: 0px;
    }}
    QTableCornerButton::section {{
        background-color: transparent;
        border: none;
    }}
    QListWidget#NavList, QTableWidget#KeyValue, QTreeView#FileList, QListView#RowList {{
        background-color: transparent;
        alternate-background-color: transparent;
        border-radius: 0px;
    }}
    QListWidget#NavList::item {{
        min-height: 20px;
        padding: {SPACE_XS}px {SPACE_M}px;
        border-radius: {RADIUS}px;
        margin: 1px 0px;
    }}
    QTableWidget#KeyValue::item {{
        padding: 2px {SPACE_XS}px;
    }}
    QTableWidget#KeyValue QHeaderView::section:horizontal {{
        padding-left: {SPACE_XS + 3}px;
        padding-right: {SPACE_XS + 3}px;
    }}
    QTreeView#FileList::item, QTreeView#FileList::item:selected, QTreeView#FileList::item:hover {{
        background-color: transparent;
        padding: 0px;
    }}
"""


def _rows(p):
    """Rows that are widgets: a ground under the pointer, another when chosen."""
    rows = "QFrame#ChoiceRow, QFrame#LayerRow, QFrame#ServerRow, QPushButton#PlaceRow"
    return f"""
    /* ===== Rows that are pressed ===== */
    {rows} {{
        background-color: transparent;
        border: none;
        border-radius: {RADIUS}px;
    }}
    QFrame#ServerRow {{
        background-color: {p['window']};
    }}
    QFrame#ChoiceRow[live="true"]:hover, QFrame#LayerRow:hover,
    QFrame#ServerRow:hover, QPushButton#PlaceRow:hover {{
        background-color: {p['fill']};
    }}
    QFrame#ChoiceRow[chosen="true"], QFrame#LayerRow[chosen="true"], QFrame#ServerRow[selected="true"],
    QPushButton#PlaceRow[current="true"] {{
        background-color: {p['accent_soft']};
    }}
    /* (rows lie close: the one that has the keys has its line inside) */
    QFrame#LayerRow, QFrame#ChoiceRow, QFrame#ServerRow {{
        border: 2px solid transparent;
    }}
    QFrame#LayerRow:focus, QFrame#ServerRow[focused="true"] {{
        border-color: {p['accent_text']};
    }}
    QPushButton#PlaceRow {{
        padding: 0px {SPACE_S}px;
        text-align: left;
        font-weight: {WEIGHT_REGULAR};
    }}
"""


def _start_page(p):
    """What a window shows before anything is open (ui/empty_canvas.py)."""
    return f"""
    /* ===== The start page ===== */
    QPushButton#StartCard {{
        background-color: {p['surface']};
        border: none;
        border-radius: {RADIUS_LG}px;
        padding: 0px;
        min-height: 0px;
    }}
    QPushButton#RecentTile {{
        background-color: transparent;
        border: none;
        border-radius: {RADIUS_LG}px;
        padding: 0px;
        min-height: 0px;
    }}
    QPushButton#OtherImage {{
        background-color: transparent;
        color: {p['text']};
        border: none;
        padding: 0px {SPACE_S}px;
        min-height: {CONTROL_HEIGHT}px;
        font-weight: 400;
    }}
    QPushButton#StartCard:hover, QPushButton#RecentTile:hover, QPushButton#OtherImage:hover {{
        background-color: {p['fill']};
    }}
    QPushButton#StartCard:pressed, QPushButton#RecentTile:pressed, QPushButton#OtherImage:pressed {{
        background-color: {p['fill_hover']};
    }}
    QPushButton#LargeButton {{
        background-color: {p['fill']};
        border: none;
        min-height: {CONTROL_LARGE}px;
        padding: 0px {SPACE_XL}px;
    }}
    QPushButton#LargeButton:hover {{
        background-color: {p['fill_hover']};
    }}
    QPushButton#LargeButton:pressed {{
        background-color: {p['fill_press']};
    }}
"""


def _panes(p):
    """The panes of a compare page, each with its letter and its colour."""
    badges = "\n".join(
        f'QLabel#PaneBadge[letter="{letter}"] {{ background-color: {ground}; color: {ink}; }}'
        for letter, (ground, ink) in zip("ABCDEF", p["pane_colors"])
    )
    return f"""
    /* ===== Panes side by side ===== */
    QFrame#PaneFrame {{
        /* (square below: the canvas covers the corners there) */
        background-color: {p['window']};
        border: 1px solid {p['line']};
        border-top-left-radius: {RADIUS}px;
        border-top-right-radius: {RADIUS}px;
    }}
    QFrame#PaneFrame[active="true"] {{
        border-color: {p['text_2']};
    }}
    QFrame#PaneFrame[single="true"] {{
        border: none;
        border-radius: 0px;
    }}
    QFrame#PaneHeader, QFrame#EditingRow {{
        background-color: {p['window']};
        border: none;
        border-bottom: 1px solid {p['line']};
        min-height: 30px;
        max-height: 30px;
    }}
    QFrame#PaneHeader {{
        border-top-left-radius: {RADIUS - 1}px;
        border-top-right-radius: {RADIUS - 1}px;
    }}
    QLabel#PaneBadge {{
        font-size: {FONT_CAPTION}pt;
        font-weight: {WEIGHT_SEMIBOLD};
        min-width: 18px;
        max-width: 18px;
        min-height: 18px;
        max-height: 18px;
        border-radius: {RADIUS_S}px;
        qproperty-alignment: AlignCenter;
    }}
    {badges}
    QLabel#PaneName {{
        font-weight: {WEIGHT_MEDIUM};
    }}
    QFrame#EmptySlot {{
        background-color: {p['canvas']};
        border: 1px dashed {p['edge']};
        border-radius: {RADIUS}px;
    }}
"""


def _browser(p):
    """The browser of a server's files."""
    return f"""
    /* ===== The path of the browser of a server's files ===== */
    QPushButton#PathSegment, QLabel#PathSeparator, QLineEdit#PathEdit {{
        font-family: {MONO_FAMILY};
        font-size: {FONT_CAPTION}pt;
        font-weight: {WEIGHT_REGULAR};
    }}
    QPushButton#PathSegment {{
        border-radius: {RADIUS_S}px;
        padding: 2px 5px;
        min-height: 0px;
    }}
    QPushButton#PathSegment[current="true"]:enabled {{
        color: {p['text']};
    }}
    QLabel#PathSeparator {{
        color: {p['text_3']};
    }}
    QLineEdit#PathEdit, QLineEdit#PathEdit:hover, QLineEdit#PathEdit:focus {{
        background-color: transparent;
        border: none;
        padding: 0px {SPACE_XS}px;
        min-height: 0px;
    }}
    QFrame#PathSuggestions QLabel {{
        color: {p['warning']};
        font-size: {FONT_CAPTION}pt;
    }}
    QFrame#PathSuggestions QListWidget {{
        background-color: transparent;
        font-family: {MONO_FAMILY};
        font-size: {FONT_CAPTION}pt;
    }}
    QFrame#PathSuggestions QListWidget::item {{
        padding: {SPACE_XS}px {SPACE_S}px;
        border-radius: {RADIUS_S}px;
    }}
"""


def _popups(p):
    """What lies over the page: menus, lists that drop down, tooltips, notices."""
    return f"""
    /* ===== What lies over the page ===== */
    QFrame#Notice, QFrame#OverlayCard, QFrame#CommandPalette, QFrame#PathSuggestions {{
        background-color: {p['overlay']};
        border: 1px solid {p['line']};
        border-radius: {RADIUS_LG}px;
    }}
    QFrame#Popover, QDialog#Clear {{
        background-color: transparent;
        border: none;
    }}
    QFrame#CommandPalette QLineEdit {{
        background-color: transparent;
        border: none;
        padding: {SPACE_XS}px {SPACE_S}px;
        font-size: {FONT_SECTION}pt;
    }}
    QFrame#CommandPalette QListView {{
        background-color: transparent;
    }}
    QFrame#FocusRing {{
        background-color: transparent;
        border: 2px solid {p['accent_text']};
        border-radius: {RADIUS + 4}px;
    }}
    /* (menus, tooltips, and what a list drops down in, paint their own ground: ui/popups.py) */
    QComboBox QAbstractItemView, QFrame#Popover QListView {{
        background-color: transparent;
        border: none;
        border-radius: 0px;
        padding: 0px;
    }}

    /* commands: the field of the finder, at the end of the menu bar */
    QPushButton#FindField {{
        background-color: {p['fill']};
        border: none;
        border-radius: {RADIUS}px;
        padding: 0px;
        min-height: 0px;
    }}
    QPushButton#FindField:hover {{
        background-color: {p['fill_hover']};
    }}
    QLabel#FindWords {{
        color: {p['text_2']};
    }}
    QPushButton#FindField QLabel#Key {{
        background-color: {p['window']};
        min-height: 0px;
        padding: 0px {SPACE_XS}px;
    }}

    QMenuBar {{
        background-color: {p['window']};
        padding: 0px {SPACE_S}px;
        border: none;
    }}
    QMenuBar::item {{
        padding: {SPACE_XS + 2}px {SPACE_S + 2}px;
        border-radius: {RADIUS_S}px;
        background-color: transparent;
    }}
    QMenuBar::item:selected, QMenuBar::item:pressed {{
        background-color: {p['fill']};
    }}
"""


def _bars_of_progress(p):
    """How far something is, and the line at the window's foot."""
    return f"""
    /* ===== Progress, status ===== */
    QProgressBar, QProgressBar#ThinProgress, QProgressBar#JobBar {{
        background-color: {p['fill_hover']};
        border: none;
        border-radius: 2px;
        min-height: 4px;
        max-height: 4px;
        color: transparent;  /* (Qt writes "40%" over it, of which 4 px are seen) */
    }}
    QProgressBar::chunk, QProgressBar#ThinProgress::chunk, QProgressBar#JobBar::chunk {{
        background-color: {p['accent_text']};
        border-radius: 2px;
    }}
    QStatusBar {{
        background-color: {p['window']};
        border-top: 1px solid {p['line']};
    }}
    QStatusBar[bare="true"] {{
        border-top-color: {p['window']};
    }}
    QStatusBar, QStatusBar QLabel {{
        color: {p['text_3']};
        font-size: {FONT_CAPTION}pt;
    }}
    QStatusBar::item {{
        border: none;
    }}
    /* (the corner that sizes a window stays, without Qt's dots) */
    QSizeGrip {{
        border: none;
    }}
"""


def _scroll_bars(p):
    return f"""
    /* ===== Scroll bars: a thumb of 6 px, and nothing where there is nothing to scroll ===== */
    QScrollBar {{
        background-color: transparent;
        margin: 0px;
    }}
    QScrollBar:vertical {{
        width: 10px;
    }}
    QScrollBar:horizontal {{
        height: 10px;
    }}
    QScrollBar::handle {{
        background-color: {p['fill_press']};
        border-radius: 3px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        min-height: 30px;
    }}
    QScrollBar::handle:horizontal {{
        min-width: 30px;
    }}
    QScrollBar::handle:hover, QScrollBar::handle:pressed {{
        background-color: {p['edge']};
    }}
    QScrollBar::add-line, QScrollBar::sub-line {{
        width: 0px;
        height: 0px;
    }}
    QScrollBar::add-page, QScrollBar::sub-page {{
        background-color: transparent;
    }}
    QAbstractScrollArea::corner {{
        background-color: transparent;
        border: none;
    }}
"""


def _qt_dialogs(p):
    """Qt's own boxes and file dialogs, with the icons of the family."""

    def icon(name, ink="text_2", size=16):
        return f"url({icon_url(name, p[ink], size)})"

    return f"""
    /* ===== Qt's own dialogs ===== */
    /* (a message box with a subject and a detail under it: the subject
       stands out, and gets a line of its own however short it is. The
       labels' names are Qt's) */
    QMessageBox[informativeText] QLabel#qt_msgbox_label {{
        font-size: {FONT_SECTION}pt;
        font-weight: {WEIGHT_SEMIBOLD};
    }}
    QMessageBox QLabel#qt_msgbox_informativelabel {{
        min-width: 340px;
    }}
    /* (the technical detail) */
    QMessageBox QTextEdit {{
        font-family: {MONO_FAMILY};
        font-size: {FONT_CAPTION}pt;
    }}
    /* (the line over the details: a QFrame::HLine, white in the dark theme) */
    QMessageBox QFrame[frameShape="4"] {{
        background-color: {p['line']};
        border: none;
        max-height: 1px;
    }}
    /* (a name that is asked for, "Rename tab", is most often that of a file) */
    QInputDialog > QLineEdit {{
        min-width: 380px;
    }}
    QMessageBox {{
        messagebox-critical-icon: {icon('circle-alert', 'error', 32)};
        messagebox-warning-icon: {icon('triangle-alert', 'warning', 32)};
        messagebox-information-icon: {icon('info', 'info', 32)};
        messagebox-question-icon: {icon('circle-help', 'text_2', 32)};
    }}
    QFileDialog {{
        backward-icon: {icon('arrow-left')};
        forward-icon: {icon('arrow-right')};
        filedialog-parent-directory-icon: {icon('arrow-up')};
        filedialog-new-directory-icon: {icon('folder-plus')};
        filedialog-listview-icon: {icon('list')};
        filedialog-detailedview-icon: {icon('rows-3')};
    }}
"""


def _header(p):
    """The row over the image: while images are combined, the button that says
    how, its arrow and the way back are one."""
    alone, on = "QToolButton#AloneButton", '[on="true"]'
    return f"""
    /* ===== The main window's header (core/header.py) ===== */
    {alone} {{
        padding: 0px;
        min-width: {CONTROL_HEIGHT}px;
        max-width: {CONTROL_HEIGHT}px;
        min-height: {CONTROL_HEIGHT}px;
        max-height: {CONTROL_HEIGHT}px;
    }}
    QPushButton#SplitQuiet{on} {{
        border-top-right-radius: 0px;
        border-bottom-right-radius: 0px;
    }}
    QToolButton#SplitQuietArrow{on}, {alone}{on} {{
        background-color: {p['accent_soft']};
        border-radius: 0px;
        min-width: 24px;
        max-width: 24px;
    }}
    {alone}{on} {{
        border-top-right-radius: {RADIUS}px;
        border-bottom-right-radius: {RADIUS}px;
    }}
    QPushButton#SplitQuiet{on}:hover, {_of("QToolButton#SplitQuietArrow" + on, ":hover")},
    QToolButton#SplitQuietArrow{on}:open, {alone}{on}:hover {{
        background-color: {p['accent_soft_over']};
    }}
"""


def get_matplotlib_params(palette, is_dark=True):
    """Matplotlib rcParams drawing figures in the palette's colours and the
    application's font."""
    from ..processing.plot_style import font_params

    ink = palette["text_2"]
    return {
        **font_params(),
        "figure.facecolor": palette["window"] if is_dark else palette["canvas"],
        "figure.edgecolor": palette["line"],
        "axes.facecolor": palette["canvas"],
        "axes.edgecolor": ink,
        "axes.labelcolor": ink,
        "xtick.color": ink,
        "ytick.color": ink,
        "grid.color": palette["line"],
        "text.color": ink,
        "legend.facecolor": palette["canvas"],
        "legend.edgecolor": palette["line"],
        "axes.linewidth": 1.4,
        "font.size": 12,
    }


class ThemeManager:
    """Manages theme switching for the application."""

    DARK = "dark"
    LIGHT = "light"

    def __init__(self):
        self._current_theme = self.DARK
        self._callbacks = []
        self._fonts_initialized = False

    def initialize_fonts(self):
        """Initialize bundled fonts. Call after QApplication is created."""
        if not self._fonts_initialized:
            load_bundled_fonts()
            self._fonts_initialized = True

    @property
    def current_theme(self):
        return self._current_theme

    @property
    def is_dark(self):
        return self._current_theme == self.DARK

    @property
    def palette(self):
        return palette_for(self._current_theme)

    @property
    def stylesheet(self):
        return get_stylesheet(self.palette)

    @property
    def matplotlib_params(self):
        return get_matplotlib_params(self.palette, self.is_dark)

    def set_theme(self, theme):
        """Set the current theme."""
        if theme not in (self.DARK, self.LIGHT):
            raise ValueError(f"Invalid theme: {theme}")

        if theme != self._current_theme:
            self._current_theme = theme
            self._notify_callbacks()

    def toggle_theme(self):
        """Toggle between dark and light themes."""
        new_theme = self.LIGHT if self.is_dark else self.DARK
        self.set_theme(new_theme)
        return new_theme

    def register_callback(self, callback, owner=None):
        """Call ``callback(theme)`` when the theme changes, for as long as
        ``owner`` (a QObject; for a bound method, its object) exists."""
        if owner is None:
            owner = getattr(callback, "__self__", None)
        self.forget_deleted()
        if all(registered != callback for registered, _ in self._callbacks):
            self._callbacks.append((callback, owner))

    def unregister_callback(self, callback):
        """Unregister a theme change callback."""
        self._callbacks = [(c, o) for c, o in self._callbacks if c != callback]

    def unregister_owner(self, owner):
        """Unregister every callback registered for ``owner``."""
        self._callbacks = [(c, o) for c, o in self._callbacks if o is not owner]

    def forget_deleted(self):
        """Drop the callbacks of what Qt has deleted (closed windows, tabs):
        each holds on to all its window had."""
        self._callbacks = [(c, o) for c, o in self._callbacks if not _qt_deleted(o)]

    def forget_with(self, widget):
        """The callbacks of ``widget``, which is about to be deleted, and of
        all in it are dropped once it is gone, not only with the next one
        registered: what was in it, an image say, may be large."""
        widget.destroyed.connect(lambda: QTimer.singleShot(0, self.forget_deleted))  # (its children go after it)

    def _notify_callbacks(self):
        """Notify all registered callbacks of theme change."""
        self.forget_deleted()
        for callback, _owner in list(self._callbacks):
            try:
                callback(self._current_theme)
            except Exception as e:
                print(f"Error in theme callback: {e}")


def _qt_deleted(obj):
    """Whether ``obj`` is a Qt object whose C++ side has been deleted."""
    if obj is None:
        return False
    try:
        from PyQt5 import sip
    except ImportError:
        import sip
    try:
        return isinstance(obj, sip.simplewrapper) and sip.isdeleted(obj)
    except TypeError:
        return False


# Global theme manager instance
theme_manager = ThemeManager()


def themed(widget, style):
    """Call ``style(palette)`` now and on every theme change, for as long as
    ``widget`` exists: for what cannot be a role (colours for a painter, a
    plot, rich text)."""
    style(theme_manager.palette)
    theme_manager.register_callback(lambda _theme: style(theme_manager.palette), owner=widget)


def text_font(points, weight="regular"):
    """The window's font at ``points``, "regular", "medium" (what is pressed) or
    "semibold" (headings), for what paints its own text."""
    return QFont(_text_font(points, weight))


@lru_cache(maxsize=None)
def _text_font(points, weight):
    """(What is painted with each move of the mouse asks for it several times.)"""
    font = QFont("Inter Tabular")
    font.setFamilies(["Inter Tabular", "Inter", "Noto Emoji"])
    font.setPointSizeF(points)
    font.setWeight({"regular": QFont.Normal, "medium": QFont.Medium, "semibold": QFont.DemiBold}[weight])
    return font


def strong(words):
    """``words`` (rich text) as the names of things are written in a label: of
    a <b> Qt would make a Bold of its own, as the font has none."""
    return f'<span style="font-weight:{WEIGHT_SEMIBOLD}">{words}</span>'


def reduce_motion():
    """Whether things are to change without moving (Preferences)."""
    return saved("ui/reduce_motion", False)


def mono_font(points):
    """The monospace font at ``points``, to paint with or for the rows of a
    table (a widget gets it by set_mono)."""
    font = QFont(MONO_FAMILY)
    # (as its only family too: a painter resolves a font against its
    # widget's, whose style sheet's families would come first)
    font.setFamilies([MONO_FAMILY])
    font.setStyleHint(QFont.Monospace)
    font.setPointSizeF(points)
    return font


def set_mono(widget, small=False):
    """Show ``widget``'s text in the monospace font, in the size and colour
    of its role, or a ``small`` one, about as wide as the text's font. (Of a
    font set on a widget the style sheet's families are kept.) Returns
    ``widget``, which knows its new font at once."""
    widget.setProperty("mono", "small" if small else "true")
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    return widget


def set_tone(widget, tone):
    """Colour ``widget`` (a label or StatusButton) by ``tone``: "success",
    "warning", "error", or None for the plain colour. An "error" outlines a
    line edit whose text is wrong."""
    if widget.property("tone") == tone:
        return
    widget.setProperty("tone", tone)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def set_hand_cursor(widget):
    """Show the pointing hand over the links under ``widget``. It says that
    something goes somewhere: every other control has the arrow."""
    for button in (widget, *widget.findChildren(QAbstractButton)):
        if button.objectName() in ("LinkButton", "SmallLink"):
            button.setCursor(Qt.PointingHandCursor)
