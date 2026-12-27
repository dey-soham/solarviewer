"""
The look of SolarViewer: palettes, design tokens and the stylesheet.

Everything visual comes from here. A widget is styled by what it is (its Qt
class) or by a role it is given with ``setObjectName`` (see ROLES); widgets
do not carry stylesheets of their own. Sizes are in points so they follow
the display's scale factor; the only pixel values are hairlines and
indicator images.
"""

import os
from PyQt5.QtGui import QFontDatabase, QFont
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication, QWidget

from ..utils.saved_settings import saved
from .icons import PACKAGE_DIR, get_resource_path, icon_url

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
# Type scale, in points (Nocturne: 13px body, 12px controls, 11px meta,
# 10px kickers): four sizes are enough for the whole application.
FONT_META = 8  # kickers, status bar, the small second line of a row
FONT_SMALL = 9  # buttons, tabs, table rows, hints
FONT_CAPTION = 9  # units, hints, keys, dates, the heads of tables
FONT_BODY = 10  # everything else
FONT_SECTION = 11  # headings inside a window
FONT_TITLE = 18  # a window's or page's one title
# (what Qt 5 draws for a font-weight of a style sheet is not what it says: 500 is
# SemiBold, 600 Bold. These are Medium, for what is pressed, and SemiBold, for headings)
WEIGHT_MEDIUM, WEIGHT_SEMIBOLD = 456, 504
# Spacing steps, in pixels (scaled by Qt with the display)
SPACE_XS, SPACE_S, SPACE_M, SPACE_L, SPACE_XL, SPACE_XXL = 4, 8, 12, 16, 24, 32
CONTROL_HEIGHT = 28  # of a button or input, border included, in pixels
STATUS_DOT = 7  # the diameter of a status bar button's dot, in pixels
TAB_APART = 18  # between a tab's word and the next one's, in pixels
RADIUS_S = 4  # of boxes, thumbs, rows of a menu, key caps
RADIUS = 6  # of every control
RADIUS_LG = 10  # of cards and what floats over the page
FONT_FAMILY = "'Inter Tabular', 'Inter', 'Noto Emoji', 'Segoe UI', -apple-system, Arial, sans-serif"
MONO_FAMILY = "monospace"  # the generic family: Qt picks the system's fixed font

# Roles a widget takes with ``widget.setObjectName(role)``:
#   PrimaryButton   the one main action of a window or dialog (accent outline)
#   LinkButton      a text button in the accent, no border ("RMS box…"; flush="true": its
#                   text lines up with the text above and below it)
#   GhostButton     a plain text button, no border or fill until hovered ("Run in background")
#   IconOnlyNBGButton  a square icon button with no background
#   NavButton       a flat text/glyph button in a toolbar row (opens="true": a menu,
#                   with an arrow after its text; opens="bare": without one, "…")
#   PlayButton      the round button that plays a series, filled with the accent
#   Switch          a QCheckBox drawn as an on/off switch
#   Kicker          a QLabel heading a block: small capitals in the accent
#   SectionTitle    a QLabel heading a section
#   DialogTitle     a QLabel titling a dialog
#   SecondaryText   a QLabel hint in muted text (alias: Hint)
#   Meta            a QLabel of the smallest muted text (dates, sizes)
#   StatusButton    a flat outlined button in the status bar (with a dot
#                   before its text: ui.widgets.StatusDotButton)
#   Badge           a QLabel pill with a short fact ("12 files")
#   Key             a QLabel drawn as a keyboard key
#   Mono            a QLabel in the monospace font (coordinates, values)
#   Tip             a QLabel of advice, marked with an accent bar
#   StepNumber      a QLabel with a step's number in an accent circle
#   Banner          a QFrame header filled with the accent (About dialog)
#   Card            a QFrame panel on the surface colour with a border
#   Surface         a QFrame on the surface colour, no border (toggle rows)
#   SidePanel       a QFrame column on the surface colour with a line on its left
#   Field           a QFrame drawn like a read-only input, holding monospace labels
#   Tile            a small QFrame on the window colour, no border (a figure with its name)
#   ThinProgress    a QProgressBar drawn as a 4px bar, no border or text
#   Rule            a QFrame drawn as a 1px horizontal line, fading at the ends
#   VRule           a QFrame drawn as a 1px vertical line
#   TabRow          the row holding the image tabs on macOS (a line below)
#   TopBar          the main window's control bar (a line below)
#   Rail            the column of the tools at the image's left (a line on its right)
#   CanvasBar       the toolbar under the image (a line above)
#   Timeline        the strip over it with the images of the folder (a line above)
#   CanvasTools     a QFrame of icon buttons lying over the image (the Annotate
#                   tool's strip): on the surface colour, outlined
#   Inspector       the main window's right column (a line on its left)
#   InspectorHeader the row at its top, on the surface (a line below)
#   InspectorTabs   the QTabWidget under it, whose tabs start where its blocks do
#   Pinned          a QFrame pinned at the inspector's foot, on the surface
#   Sidebar         a QFrame navigation column
#   NavList         a QListWidget of sections in a Sidebar
#   Console         a QPlainTextEdit of log text, monospace
#   QuietLog        a QTextEdit of small log lines, no frame or fill
#   Popover         ui.widgets.Popover, a small window over the page (it paints its ground)
#   PickerTitle     its month / year title, a flat button
#   PickerArrow     its earlier / later buttons
#   PickerRule      the line above its time row
#   SmallCheck      a QCheckBox in the small type with a 14px box
#   Chip            a QCheckBox in an outline of its own: one of a row where any
#                   number can be on (ui.widgets.chips)
#   ImageWell       a QFrame or QScrollArea showing a picture on black
#   Segmented       a QWidget holding a row of checkable buttons, one on
#   HeaderSegmented the same on a filled track with no border (the header)
#   LauncherButton  a 28px bordered icon button opening a window
#   KeyValue        a QTableWidget of label/value rows, no frame, mostly no header
#   DocumentTabs    the QTabBar of the main window's image tabs
#   StartRow        a clickable QFrame row of the welcome page: something to start with
#   RecentRow       one of its recent files, or a session to reopen
#   ChoiceRow       a QFrame row of the card that starts a composite (live="true":
#                   it can be made)
#   LayerRow        a QFrame row of an image in a composite (own="true": that of the pane)
#   RowButton       a small icon button in such a row, no border or fill until hovered
#   AloneButton     an icon by itself in the main window's header (on="true": part of
#                   the button that says how images are combined, tinted as that)
#   PaneFrame       a QFrame round one pane of a compare page (accent when active)
#   PaneHeader      the row over a pane: its badge, name, meta and buttons
#   PaneBadge       a QLabel with a pane's letter, on that pane's colour
#   PaneName        a QLabel with a pane's file name, monospace
#   EmptySlot       a dashed QFrame where a compare page's next image goes
#   EditingRow      the inspector's row naming the pane its controls edit
#   PathBar         the remote browser's path: a QFrame on the surface, outlined
#                   (editing="true": in the accent, while a path is typed)
#   PathSegment     a folder in it, a flat monospace button (current="true": the last)
#   PathSeparator   the muted › between them
#   PathEdit        the QLineEdit the path bar turns into, no frame of its own
#   PathSuggestions the QFrame that drops down under it while a path is typed: the
#                   folders that complete it in a list, or a note
#   PlaceRow        a flat row button of a places column (current="true": the folder shown)
#   FocusRing       the QFrame round the control that Tab came to (ui/focus_ring.py)
#   Notice          a QFrame over the foot of the image that says for a while what was done
#                   (ui/notice.py), with a NoticeText in it
#   NoticeText      its QLabel
#   MessageBanner   a line that says what is wrong in a window, with the way out (ui/messages.py;
#                   tone="info", "success", "warning" or "error")
#   OverlayCard     a QFrame on the ground of what lies over the page, in a QDialog that is
#                   Clear: what is being waited for (ui/background.py)
#   PillButton      the button on the pill that says what goes on (ui/activity.py)
#   JobBar          a QProgressBar, the thin line of how far some work is (ui/messages.py)
#   WindowHead      the first line of a window that works on one thing (ui/work_window.py;
#                   bar="true": of a viewer, a line below)
#   WorkResult      the large part of such a window, with what it makes
#   WorkFoot        its last line: what is going to happen, and the main button (a line above)
#   DangerButton    in a question, the button that deletes or stops something (ui/errors.py)
#   PlainButton     in a question, the harmless one beside it, which Enter presses
#   CommandPalette  the QFrame of the command palette: a field with no frame of its own
#                   over a list whose rows its delegate paints
#   PanelSplitter   a QSplitter between a window's columns, one of them dragged wider or
#                   narrower: its handle shows only under the pointer
#   FileList        a QTreeView of files, rows painted by their delegate, no frame
#   SmallLink       a link in the smallest type, no border ("Clear cache")
#   DetailName      a QLabel naming the selected file, monospace
#   DetailValue     a QLabel value in a details column
#   DetailMono      the same in monospace, smaller (dates, paths; muted="true")
# A label or StatusButton can also take a tone with ``set_tone``:
# "success", "warning" or "error" colour it accordingly, None clears it.
# A QGroupBox needs no role: it is drawn as a Card with its title inside, in
# the kicker's style, so its title reads the same as ``kicker()``'s.
ROLES = (
    "PrimaryButton",
    "LinkButton",
    "GhostButton",
    "IconOnlyNBGButton",
    "NavButton",
    "PlayButton",
    "Switch",
    "Kicker",
    "SectionTitle",
    "DialogTitle",
    "SecondaryText",
    "Hint",
    "Meta",
    "StatusButton",
    "Badge",
    "Key",
    "Mono",
    "Tip",
    "StepNumber",
    "Banner",
    "Card",
    "Surface",
    "SidePanel",
    "Field",
    "Tile",
    "ThinProgress",
    "Rule",
    "VRule",
    "TabRow",
    "TopBar",
    "Rail",
    "CanvasBar",
    "Timeline",
    "CanvasTools",
    "Inspector",
    "InspectorHeader",
    "InspectorTabs",
    "Pinned",
    "Sidebar",
    "NavList",
    "Console",
    "QuietLog",
    "Popover",
    "PickerTitle",
    "PickerArrow",
    "PickerRule",
    "SmallCheck",
    "Chip",
    "ImageWell",
    "Segmented",
    "HeaderSegmented",
    "LauncherButton",
    "KeyValue",
    "DocumentTabs",
    "StartRow",
    "RecentRow",
    "ChoiceRow",
    "LayerRow",
    "RowButton",
    "AloneButton",
    "PaneFrame",
    "PaneHeader",
    "PaneBadge",
    "PaneName",
    "EmptySlot",
    "EditingRow",
    "PathBar",
    "PathSegment",
    "PathSeparator",
    "PathEdit",
    "PathSuggestions",
    "PlaceRow",
    "FocusRing",
    "Notice",
    "NoticeText",
    "MessageBanner",
    "OverlayCard",
    "Clear",
    "PillButton",
    "JobBar",
    "WindowHead",
    "WorkResult",
    "WorkFoot",
    "DangerButton",
    "PlainButton",
    "CommandPalette",
    "PanelSplitter",
    "FileList",
    "SmallLink",
    "DetailName",
    "DetailValue",
    "DetailMono",
)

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
    "success": "#4cc38a",
    "success_soft": "#163024",
    "warning": "#f0b849",
    "warning_soft": "#3a2d12",
    "error": "#ff8484",
    "error_soft": "#43222a",
    "error_fill": "#c9353f",  # a button that deletes, in the box that asks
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
    "success": "#17734a",
    "success_soft": "#dcf2e5",
    "warning": "#865500",
    "warning_soft": "#fbeecb",
    "error": "#bf2630",
    "error_soft": "#fde4e4",
    "error_fill": "#c9353f",
    "info": "#1b5fbe",
    "info_soft": "#e0ecfd",
    "thumb": "#ffffff",
    "knob": "#ffffff",
}


def _with_old_names(t, **more):
    """The tokens ``t`` with the names 1.4 had for them, for what still reads
    those: a name goes from here once nothing does."""
    old = {
        "base": t["field"],
        "surface_elevated": t["overlay"],
        "canvas_glow": t["canvas"],
        "button": t["fill"],
        "button_hover": t["fill_hover"],
        "button_pressed": t["fill_press"],
        "border": t["line"],
        "border_light": t["line"],
        "divider": t["line"],
        "row_rule": t["line"],
        "hover": t["fill"],
        "pressed": t["fill_hover"],
        "text_strong": t["text"],
        "text_dim": t["text_2"],
        "text_secondary": t["text_3"],
        "text_faint": t["text_3"],
        "text_bright": t["text"],
        "input_text": t["text"],
        "disabled": t["text_off"],
        "highlight": t["accent_text"],
        "highlight_hover": t["accent_text"],
        "highlight_soft": t["accent_soft"],
        "highlight_on_soft": t["accent_text"],
        "highlight_deep": t["accent"],
        "highlight_knob": t["knob"],
        "highlight_text": t["on_accent"],
        "accent_hover": t["accent_soft"],
        "accent_pressed": t["accent_soft_over"],
        "slider_handle": t["knob"],
        "slider_groove": t["fill_press"],
        "hist_out": t["fill"],
        "link": t["accent_text"],
        "outline": t["edge"],
        "status_on": t["success"],
        "status_off": t["error"],
        "secondary": t["accent_text"],
        "switch_track": t["edge"],
        "switch_track_hover": t["edge"],
        "switch_knob": t["knob"],
        "plot_bg": t["canvas"],
        "plot_text": t["text_2"],
        "plot_grid": t["line"],
        "toolbar_bg": t["window"],
        "highlight_glow": t["accent_soft"],
        "button_gradient_start": t["accent"],
        "button_gradient_end": t["accent"],
    }
    return {**old, **t, **more}


# (the splash screen's own golden sun look, until it has the window's)
_BRAND = {
    "brand_gold": "#d4a535",
    "brand_orange": "#f5a623",
    "brand_star": "#ffffff",
    "brand_shadow": "#000000",
}
DARK_PALETTE = _with_old_names(
    DARK_TOKENS,
    **_BRAND,
    brand_glow="#ffd700",
    brand_glow_mid="#e8b84a",
    brand_glow_edge="#d4a535",
    brand_ground="#080810",
    brand_ground_edge="#0c0c18",
    brand_text="#f8f8fc",
    brand_text_dim="#7a7a8c",
    shadow="rgba(0, 0, 0, 0.55)",
    pane_colors=PANE_COLORS_DARK,
    curve_colors=CURVE_COLORS_DARK,
)
LIGHT_PALETTE = _with_old_names(
    LIGHT_TOKENS,
    **_BRAND,
    brand_glow="#c47f17",
    brand_glow_mid="#b8860b",
    brand_glow_edge="#a67c00",
    brand_ground="#ffffff",
    brand_ground_edge="#faf8f5",
    brand_text="#1a1a1a",
    brand_text_dim="#6b6b7a",
    shadow="rgba(27, 29, 34, 0.18)",
    pane_colors=PANE_COLORS_LIGHT,
    curve_colors=CURVE_COLORS_LIGHT,
)


def palette_for(theme):
    """The palette of ``theme`` ("dark" or "light")."""
    return LIGHT_PALETTE if theme == "light" else DARK_PALETTE


def get_stylesheet(palette, is_dark=True):
    """The application stylesheet for ``palette``."""
    suffix = "" if is_dark else "_light"
    assets = os.path.join(PACKAGE_DIR, "assets").replace("\\", "/")
    pane_badges = "\n".join(
        f'QLabel#PaneBadge[letter="{letter}"] {{ background-color: {bg}; color: {fg}; }}'
        for letter, (bg, fg) in zip("ABCDEF", palette["pane_colors"])
    )
    p = palette
    arrow_up, arrow_down = icon_url("chevron-up", p["text_2"], 14), icon_url("chevron-down", p["text_2"], 14)
    arrow_up_off, arrow_down_off = icon_url("chevron-up", p["text_off"], 14), icon_url("chevron-down", p["text_off"], 14)
    switch_on = f"{assets}/switch_on{suffix}.svg"
    switch_off = f"{assets}/switch_off{suffix}.svg"
    check_on = icon_url("check", p["on_accent"], stroke=3.5)
    radio_on = icon_url("dot", p["on_accent"])

    def icon(name, ink="text_2", size=16):
        return f"url({icon_url(name, p[ink], size)})"

    # Nocturne's freestanding rules fade to transparent at both ends
    fading_rule = (
        "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 transparent, "
        f"stop:0.12 {p['divider']}, stop:0.88 {p['divider']}, stop:1 transparent)"
    )

    return f"""
    /* ===== Base ===== */
    QWidget {{
        font-family: {FONT_FAMILY};
        font-size: {FONT_BODY}pt;
        color: {p['text']};
    }}
    QMainWindow, QDialog, QMessageBox {{
        background-color: {p['window']};
    }}
    QToolTip {{
        background-color: {p['surface_elevated']};
        color: {p['text']};
        border: 1px solid {p['border_light']};
        border-radius: {RADIUS}px;
        padding: {SPACE_XS}px {SPACE_S}px;
        font-size: {FONT_SMALL}pt;
    }}
    QScrollArea {{
        background-color: transparent;
        border: none;
    }}
    QScrollArea > QWidget > QWidget {{
        background-color: transparent;
    }}
    QSplitter::handle {{
        background-color: {p['border']};
    }}
    QSplitter::handle:horizontal {{
        width: 1px;
    }}
    QSplitter::handle:vertical {{
        height: 1px;
    }}
    QSplitter#PanelSplitter::handle {{
        background-color: transparent;
    }}
    QSplitter#PanelSplitter::handle:hover {{
        background-color: {p['highlight_soft']};
    }}

    /* ===== Text ===== */
    QLabel {{
        background-color: transparent;
    }}
    QLabel:disabled {{
        color: {p['disabled']};
    }}
    /* (a role's own colour would outrank the rule above: a form that is
       locked dims all its text, not all but these) */
    QLabel#Kicker:disabled, QLabel#SectionTitle:disabled, QLabel#SecondaryText:disabled,
    QLabel#Meta:disabled, QLabel#Hint:disabled, QLabel#Mono:disabled, QLabel#DetailName:disabled,
    QLabel#DetailValue:disabled, QLabel#DetailMono:disabled, QFrame#Field QLabel:disabled {{
        color: {p['disabled']};
    }}
    QLabel#Kicker {{
        color: {p['highlight']};
        font-size: {FONT_META}pt;
        font-weight: 600;
    }}
    QLabel#SectionTitle {{
        font-size: {FONT_SECTION}pt;
        font-weight: 500;
    }}
    QLabel#DialogTitle {{
        font-size: {FONT_TITLE}pt;
        font-weight: 500;
    }}
    QLabel#SecondaryText, QLabel#Hint {{
        color: {p['text_secondary']};
        font-size: {FONT_SMALL}pt;
    }}
    QLabel#Meta {{
        color: {p['text_secondary']};
        font-size: {FONT_META}pt;
    }}
    *[mono="true"], *[mono="small"] {{
        font-family: {MONO_FAMILY};
    }}
    *[mono="small"] {{
        font-size: {FONT_SMALL}pt;
    }}
    QLabel#Mono {{
        font-family: {MONO_FAMILY};
        color: {p['text_strong']};
    }}
    QLabel#Badge {{
        color: {p['text_secondary']};
        font-size: {FONT_META}pt;
        padding: 1px {SPACE_S - 2}px;
        background-color: transparent;
        border: 1px solid {p['divider']};
        border-radius: 3px;
    }}
    QLabel#Key {{
        font-family: {MONO_FAMILY};
        font-size: {FONT_SMALL}pt;
        font-weight: 600;
        padding: 2px {SPACE_S}px;
        background-color: {p['surface']};
        border: 1px solid {p['border_light']};
        border-bottom: 2px solid {p['border_light']};
        border-radius: 4px;
    }}
    QLabel#Tip {{
        color: {p['text']};
        font-size: {FONT_SMALL}pt;
        padding: {SPACE_XS + 2}px {SPACE_M}px;
        background-color: {p['surface']};
        border-left: 3px solid {p['highlight']};
        border-radius: 0px;
    }}
    QLabel#StepNumber {{
        background-color: {p['highlight_soft']};
        color: {p['highlight_on_soft']};
        font-weight: 600;
        border-radius: 14px;
        min-width: 28px;
        max-width: 28px;
        min-height: 28px;
        max-height: 28px;
    }}
    QFrame#Banner {{
        background-color: {p['highlight_soft']};
        border: none;
        border-radius: 0px;
    }}
    QFrame#Banner QLabel {{
        color: {p['text']};
        background-color: transparent;
    }}
    QFrame#Card {{
        background-color: {p['surface']};
        border: 1px solid {p['divider']};
        border-radius: {RADIUS_LG}px;
    }}
    QFrame#Surface {{
        background-color: {p['surface']};
        border: none;
        border-radius: {RADIUS}px;
    }}
    QFrame#SidePanel {{
        background-color: {p['surface']};
        border: none;
        border-left: 1px solid {p['divider']};
    }}
    QFrame#Field {{
        background-color: {p['base']};
        border: 1px solid {p['divider']};
        border-radius: {RADIUS}px;
        min-height: 26px;
    }}
    QFrame#Field QLabel {{
        font-family: {MONO_FAMILY};
        color: {p['text_strong']};
        background-color: transparent;
    }}
    QFrame#Tile {{
        background-color: {p['window']};
        border: none;
        border-radius: {RADIUS}px;
    }}
    QFrame#Rule {{
        background: {fading_rule};
        border: none;
        max-height: 1px;
        min-height: 1px;
    }}
    QFrame#VRule {{
        background-color: {p['divider']};
        border: none;
        max-width: 1px;
        min-width: 1px;
    }}
    QFrame#TabRow {{
        background-color: {p['surface']};
        border: none;
        border-bottom: 1px solid {p['divider']};
    }}
    QFrame#TopBar {{
        background-color: {p['window']};
        border: none;
        border-bottom: 1px solid {p['divider']};
    }}
    QFrame#CanvasBar, QFrame#Timeline {{
        background-color: {p['window']};
        border: none;
        border-top: 1px solid {p['divider']};
    }}
    /* Too narrow for its buttons, they stand closer (core/figure_toolbar.py) */
    QFrame#CanvasBar[tight="true"] QFrame#Segmented QToolButton,
    QFrame#CanvasBar[tight="true"] QFrame#Segmented QPushButton {{
        padding: 2px 3px;
    }}
    QFrame#CanvasTools {{
        background-color: {p['surface']};
        border: 1px solid {p['border_light']};
        border-radius: {RADIUS_LG}px;
    }}
    QFrame#CanvasTools QToolButton::menu-indicator {{
        image: none;
        width: 0px;
    }}
    QFrame#Inspector {{
        background-color: {p['window']};
        border: none;
        border-left: 1px solid {p['divider']};
    }}
    QFrame#InspectorHeader {{
        background-color: {p['surface']};
        border: none;
        border-bottom: 1px solid {p['divider']};
        min-height: 40px;
        max-height: 40px;
    }}
    QFrame#PaneFrame {{
        /* (square below: the canvas covers the corners there) */
        background-color: {p['window']};
        border: 1px solid {p['divider']};
        border-top-left-radius: {RADIUS}px;
        border-top-right-radius: {RADIUS}px;
    }}
    QFrame#PaneFrame[active="true"] {{
        border-color: {p['highlight']};
    }}
    QFrame#PaneFrame[single="true"] {{
        border: none;
        border-radius: 0px;
    }}
    QFrame#PaneHeader {{
        background-color: {p['surface']};
        border: none;
        border-bottom: 1px solid {p['divider']};
        border-top-left-radius: {RADIUS - 1}px;
        border-top-right-radius: {RADIUS - 1}px;
        min-height: 30px;
        max-height: 30px;
    }}
    QFrame#PaneHeader QLabel {{
        background-color: transparent;
    }}
    QLabel#PaneBadge {{
        font-size: {FONT_META}pt;
        font-weight: 600;
        min-width: 18px;
        max-width: 18px;
        min-height: 18px;
        max-height: 18px;
        border-radius: 4px;
        qproperty-alignment: AlignCenter;
    }}
    {pane_badges}
    QLabel#PaneName {{
        font-family: {MONO_FAMILY};
        font-size: {FONT_SMALL}pt;
        color: {p['text']};
    }}
    QFrame#PaneHeader QToolButton {{
        border: none;
        background-color: transparent;
        padding: 2px;
        border-radius: 4px;
    }}
    QFrame#PaneHeader QToolButton:hover {{
        background-color: {p['hover']};
    }}
    QFrame#EditingRow {{
        background-color: {p['surface']};
        border: none;
        border-bottom: 1px solid {p['divider']};
        min-height: 30px;
        max-height: 30px;
    }}
    QFrame#EditingRow QLabel {{
        background-color: transparent;
    }}
    QFrame#EmptySlot {{
        background-color: {p['canvas']};
        border: 1px dashed {p['border_light']};
        border-radius: {RADIUS}px;
    }}
    QFrame#EmptySlot QLabel {{
        background-color: transparent;
    }}
    QFrame#Pinned {{
        background-color: {p['surface']};
        border: none;
        border-top: 1px solid {p['divider']};
    }}
    QFrame#Sidebar {{
        background-color: {p['surface']};
        border: none;
        border-right: 1px solid {p['divider']};
    }}
    QListWidget#NavList {{
        background-color: transparent;
        border: none;
    }}
    QListWidget#NavList::item {{
        padding: {SPACE_S}px {SPACE_M}px;
        border-radius: {RADIUS}px;
        margin: 1px 0;
    }}
    QFrame#ImageWell, QScrollArea#ImageWell, QScrollArea#ImageWell > QWidget > QWidget {{
        background-color: #000000;
        border: 1px solid {p['divider']};
        border-radius: {RADIUS}px;
    }}
    /* (the well is black in either theme: what lies on it takes the dark one's colours) */
    QFrame#ImageWell QLabel {{
        color: {DARK_PALETTE['text_secondary']};
    }}
    QFrame#ImageWell QPushButton#LinkButton {{
        color: {DARK_PALETTE['link']};
    }}
    QFrame#StartRow, QFrame#RecentRow {{
        background-color: transparent;
        border: none;
        border-radius: {RADIUS_LG}px;
    }}
    QFrame#StartRow:hover, QFrame#RecentRow:hover {{
        background-color: {p['hover']};
    }}
    QFrame#ChoiceRow {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: {RADIUS}px;
    }}
    QFrame#ChoiceRow[live="true"]:hover {{
        background-color: {p['hover']};
    }}
    QFrame#ChoiceRow[chosen="true"] {{
        background-color: {p['highlight_soft']};
        border-color: {p['highlight']};
    }}
    QFrame#LayerRow {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: {RADIUS}px;
    }}
    QFrame#LayerRow:hover {{
        background-color: {p['hover']};
    }}
    QFrame#LayerRow[own="true"] {{
        background-color: {p['highlight_soft']};
    }}
    QFrame#LayerRow:focus {{
        border-color: {p['highlight']};
    }}
    QFrame#ChoiceRow[chosen="true"] QLabel#Meta, QFrame#LayerRow[own="true"] QLabel#Meta {{
        color: {p['text_strong']};
    }}
    QFrame#LayerRow[own="true"] QLabel:disabled {{
        color: {p['text_secondary']};
    }}
    QToolButton#RowButton {{
        background-color: transparent;
        border: none;
        border-radius: 4px;
        padding: 0px;
    }}
    QToolButton#RowButton:hover {{
        background-color: {p['button_hover']};
    }}

    /* The remote browser: its path bar, places column, file list, details */
    QFrame#PathBar {{
        background-color: {p['surface']};
        border: 1px solid {p['border_light']};
        border-radius: {RADIUS_LG}px;
    }}
    QFrame#PathBar[editing="true"] {{
        border-color: {p['highlight']};
    }}
    QPushButton#PathSegment {{
        background-color: transparent;
        color: {p['text_dim']};
        border: none;
        border-radius: 4px;
        padding: 2px 5px;
        min-height: 0px;
        font-family: {MONO_FAMILY};
        font-size: {FONT_SMALL}pt;
        font-weight: 400;
    }}
    QPushButton#PathSegment:hover {{
        color: {p['text']};
        background-color: {p['hover']};
    }}
    QPushButton#PathSegment[current="true"] {{
        color: {p['text']};
        background-color: {p['surface_elevated']};
    }}
    QPushButton#PathSegment:disabled, QPushButton#PathSegment[current="true"]:disabled,
    QLabel#PathSeparator:disabled {{
        color: {p['disabled']};
    }}
    QLabel#PathSeparator:enabled {{
        color: {p['text_faint']};
        font-family: {MONO_FAMILY};
        font-size: {FONT_SMALL}pt;
    }}
    QLineEdit#PathEdit {{
        background-color: transparent;
        border: none;
        padding: 0px 4px;
        min-height: 0px;
        font-family: {MONO_FAMILY};
        font-size: {FONT_SMALL}pt;
    }}
    QFrame#PathSuggestions {{
        background-color: {p['surface_elevated']};
        border: 1px solid {p['border_light']};
        border-radius: {RADIUS_LG}px;
    }}
    QFrame#PathSuggestions QLabel {{
        color: {p['warning']};
        font-size: {FONT_SMALL}pt;
    }}
    QFrame#PathSuggestions QListWidget {{
        background-color: transparent;
        border: none;
        outline: none;
        font-family: {MONO_FAMILY};
        font-size: {FONT_SMALL}pt;
    }}
    QFrame#PathSuggestions QListWidget::item {{
        padding: 4px 8px;
        border-radius: {RADIUS - 2}px;
    }}
    QFrame#Notice, QFrame#OverlayCard {{
        background-color: {p['overlay']};
        border: 1px solid {p['line']};
        border-radius: {RADIUS_LG}px;
    }}
    QDialog#Clear {{
        background-color: transparent;
    }}
    QLabel#NoticeText {{
        font-weight: {WEIGHT_MEDIUM};
    }}
    QPushButton#PillButton {{
        background-color: {p['fill_hover']};
        color: {p['text']};
        border: none;
        border-radius: 12px;
        padding: 0px;
        min-width: 0px;
        min-height: 0px;
        font-size: {FONT_BODY}pt;
        font-weight: 400;
    }}
    QPushButton#PillButton:hover {{
        background-color: {p['fill_press']};
    }}
    /* (ui/work_window.py) */
    QFrame#WindowHead {{
        background-color: {p['window']};
        border: none;
    }}
    QFrame#WindowHead[bar="true"] {{
        border-bottom: 1px solid {p['line']};
    }}
    QFrame#WorkResult {{
        background-color: {p['surface']};
        border: none;
        border-radius: {RADIUS_LG}px;
    }}
    QFrame#WorkFoot {{
        background-color: {p['window']};
        border: none;
        border-top: 1px solid {p['line']};
    }}
    QProgressBar#JobBar {{
        border: none;
        border-radius: 2px;
        background-color: {p['fill_hover']};
        min-height: 4px;
        max-height: 4px;
    }}
    QProgressBar#JobBar::chunk {{
        background-color: {p['accent_text']};
        border-radius: 2px;
    }}
    QFrame#CommandPalette {{
        background-color: {p['surface_elevated']};
        border: 1px solid {p['border_light']};
        border-radius: {RADIUS_LG}px;
    }}
    QFrame#CommandPalette QLineEdit {{
        background-color: transparent;
        border: none;
        padding: 4px {SPACE_S}px;
        font-size: {FONT_SECTION}pt;
    }}
    QFrame#CommandPalette QListView {{
        background-color: transparent;
        border: none;
        outline: none;
    }}
    QPushButton#PlaceRow {{
        background-color: transparent;
        color: {p['text_strong']};
        border: none;
        border-left: 2px solid transparent;
        border-radius: {RADIUS}px;
        padding: 6px 6px 6px 4px;
        min-height: 0px;
        text-align: left;
        font-size: {FONT_SMALL}pt;
        font-weight: 400;
    }}
    QPushButton#PlaceRow:hover {{
        background-color: {p['hover']};
    }}
    QPushButton#PlaceRow[current="true"] {{
        color: {p['text']};
        background-color: {p['window']};
        border-left-color: {p['highlight']};
    }}
    QTreeView#FileList {{
        background-color: transparent;
        border: none;
        border-radius: 0px;
    }}
    QTreeView#FileList::item, QTreeView#FileList::item:selected,
    QTreeView#FileList::item:hover {{
        background-color: transparent;
        border: none;
        padding: 0px;
    }}
    QTreeView#FileList QHeaderView {{
        background-color: transparent;
        border: none;
    }}
    QPushButton#SmallLink {{
        background-color: transparent;
        color: {p['link']};
        border: none;
        border-radius: 3px;
        padding: 1px 2px;
        min-height: 0px;
        text-align: left;
        font-size: {FONT_META}pt;
        font-weight: 400;
    }}
    QPushButton#SmallLink:hover {{
        background-color: {p['accent_hover']};
    }}
    QPushButton#SmallLink:disabled {{
        color: {p['disabled']};
    }}
    QLabel#DetailName {{
        font-family: {MONO_FAMILY};
        font-size: {FONT_SMALL}pt;
    }}
    QLabel#DetailValue {{
        font-size: {FONT_SMALL}pt;
    }}
    QLabel#DetailMono {{
        font-family: {MONO_FAMILY};
        font-size: {FONT_META}pt;
    }}
    QLabel#DetailMono[muted="true"]:enabled {{
        color: {p['text_dim']};
    }}

    /* A row of choices, one on: the group has the border, the one chosen
       an accent outline (never a fill) */
    /* (its track and its thumb are painted: ui/controls.py) */
    QWidget#Segmented, QFrame#Segmented {{
        background-color: transparent;
        border: none;
    }}
    QWidget#Segmented QPushButton, QFrame#Segmented QPushButton,
    QWidget#Segmented QToolButton, QFrame#Segmented QToolButton {{
        background-color: transparent;
        color: {p['text_2']};
        border: none;
        border-radius: {RADIUS_S}px;
        padding: 0px {SPACE_M}px;
        min-height: 24px;
        max-height: 24px;
        font-weight: {WEIGHT_MEDIUM};
    }}
    QWidget#Segmented QPushButton:hover, QFrame#Segmented QPushButton:hover,
    QWidget#Segmented QToolButton:hover, QFrame#Segmented QToolButton:hover {{
        color: {p['text']};
        background-color: transparent;
    }}
    QWidget#Segmented QPushButton:pressed:!checked, QFrame#Segmented QPushButton:pressed:!checked,
    QWidget#Segmented QToolButton:pressed:!checked, QFrame#Segmented QToolButton:pressed:!checked {{
        background-color: {p['fill_hover']};
    }}
    QWidget#Segmented QPushButton:checked, QFrame#Segmented QPushButton:checked,
    QWidget#Segmented QToolButton:checked, QFrame#Segmented QToolButton:checked {{
        background-color: transparent;
        color: {p['text']};
    }}

    /* ===== The words of 2.0 ===== */
    QFrame#Rail {{
        background-color: {p['window']};
        border: none;
        border-right: 1px solid {p['line']};
    }}
    QFrame#MessageBanner {{
        background-color: {p['info_soft']};
        border: none;
        border-radius: {RADIUS}px;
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
    QLabel#Title {{
        font-size: {FONT_TITLE}pt;
        font-weight: {WEIGHT_SEMIBOLD};
    }}
    QLabel#Heading {{
        font-size: {FONT_SECTION}pt;
        font-weight: {WEIGHT_SEMIBOLD};
    }}
    QLabel#Strong {{
        font-weight: {WEIGHT_MEDIUM};
    }}
    QLabel#Label {{
        color: {p['text_2']};
    }}
    QLabel#Caption {{
        color: {p['text_3']};
        font-size: {FONT_CAPTION}pt;
    }}
    QLabel#Heading:disabled, QLabel#Strong:disabled, QLabel#Label:disabled, QLabel#Caption:disabled {{
        color: {p['text_off']};
    }}
    QToolButton#FoldHeading {{
        background-color: transparent;
        border: none;
        border-radius: {RADIUS_S}px;
        padding: 0px {SPACE_XS}px 0px 0px;
        min-height: 24px;
        color: {p['text']};
        font-size: {FONT_SECTION}pt;
        font-weight: {WEIGHT_SEMIBOLD};
    }}
    QToolButton#FoldHeading:hover {{
        background-color: {p['fill']};
    }}
    QToolButton#FoldHeading:disabled {{
        color: {p['text_off']};
    }}
    /* A main action with an arrow for what belongs to it: two buttons, one look */
    QPushButton#SplitMain, QToolButton#SplitArrow {{
        background-color: {p['fill']};
        color: {p['text']};
        border: none;
        min-height: 28px;
        max-height: 28px;
        font-weight: {WEIGHT_MEDIUM};
    }}
    QPushButton#SplitMain {{
        padding: 0px 10px 0px 12px;
        border-top-left-radius: {RADIUS}px;
        border-bottom-left-radius: {RADIUS}px;
        border-top-right-radius: 0px;
        border-bottom-right-radius: 0px;
    }}
    QToolButton#SplitArrow {{
        padding: 0px;
        min-width: 24px;
        max-width: 24px;
        border-top-right-radius: {RADIUS}px;
        border-bottom-right-radius: {RADIUS}px;
        border-top-left-radius: 0px;
        border-bottom-left-radius: 0px;
    }}
    QPushButton#SplitMain:hover, QToolButton#SplitArrow:hover {{
        background-color: {p['fill_hover']};
    }}
    QPushButton#SplitMain:pressed, QToolButton#SplitArrow:pressed, QToolButton#SplitArrow:open {{
        background-color: {p['fill_press']};
    }}
    QPushButton#SplitMain:disabled {{
        color: {p['text_off']};
    }}
    QPushButton#SplitQuiet, QToolButton#SplitQuietArrow {{
        background-color: transparent;
        color: {p['text_2']};
        border: none;
        border-radius: {RADIUS}px;
        min-height: 28px;
        max-height: 28px;
        font-weight: {WEIGHT_MEDIUM};
    }}
    QPushButton#SplitQuiet {{
        padding: 0px {SPACE_XS}px 0px {SPACE_S}px;
    }}
    QToolButton#SplitQuietArrow {{
        padding: 0px;
        min-width: 18px;
        max-width: 18px;
    }}
    QPushButton#SplitQuiet:hover, QToolButton#SplitQuietArrow:hover {{
        background-color: {p['fill']};
        color: {p['text']};
    }}
    QPushButton#SplitQuiet:pressed, QToolButton#SplitQuietArrow:pressed, QToolButton#SplitQuietArrow:open {{
        background-color: {p['fill_hover']};
    }}
    QPushButton#SplitQuiet:checked {{
        background-color: {p['accent_soft']};
        color: {p['text']};
    }}
    QPushButton#SplitQuiet:disabled {{
        background-color: transparent;
        color: {p['text_off']};
    }}
    QToolButton#SplitArrow::menu-indicator, QToolButton#SplitQuietArrow::menu-indicator {{
        image: none;
        width: 0px;
    }}
    QPushButton#LauncherButton {{
        background-color: transparent;
        border: 1px solid {p['outline']};
        border-radius: {RADIUS}px;
        padding: 0px;
        min-width: 26px;
        max-width: 26px;
        min-height: 26px;
        max-height: 26px;
    }}
    QPushButton#LauncherButton:hover {{
        background-color: {p['hover']};
    }}
    QPushButton#LauncherButton:disabled {{
        border-color: {p['border']};
    }}
    QWidget#Segmented QPushButton:disabled, QFrame#Segmented QPushButton:disabled,
    QWidget#Segmented QToolButton:disabled, QFrame#Segmented QToolButton:disabled {{
        color: {p['disabled']};
        background-color: transparent;
    }}
    QWidget#Segmented QPushButton:checked:disabled, QFrame#Segmented QPushButton:checked:disabled,
    QWidget#Segmented QToolButton:checked:disabled, QFrame#Segmented QToolButton:checked:disabled {{
        border-color: {p['border_light']};
    }}
    QWidget#Segmented QLabel {{
        color: {p['text_secondary']};
        padding: 0 {SPACE_XS}px;
    }}
    QPlainTextEdit#Console {{
        font-family: {MONO_FAMILY};
        font-size: {FONT_SMALL}pt;
    }}
    QFrame#Popover {{
        background-color: transparent;
        border: none;
    }}
    QPushButton#PickerTitle {{
        background-color: transparent;
        border: none;
        border-radius: {RADIUS}px;
        color: {p['text']};
        font-size: {FONT_BODY}pt;
        font-weight: 600;
        padding: 4px 8px;
        text-align: left;
    }}
    QPushButton#PickerTitle:hover {{
        background-color: {p['hover']};
    }}
    QPushButton#PickerTitle:disabled {{
        color: {p['text']};
    }}
    QPushButton#PickerArrow {{
        background-color: transparent;
        border: none;
        border-radius: {RADIUS}px;
        color: {p['text_strong']};
        font-size: {FONT_SECTION + 2}pt;
        padding: 0px 0px 2px 0px;
    }}
    QPushButton#PickerArrow:hover {{
        background-color: {p['hover']};
    }}
    QPushButton#PickerArrow:disabled {{
        color: {p['disabled']};
    }}
    QFrame#PickerRule {{
        background-color: {p['row_rule']};
        border: none;
    }}
    QTextEdit#QuietLog {{
        font-family: {MONO_FAMILY};
        font-size: {FONT_META}pt;
        color: {p['text_strong']};
        background-color: transparent;
        border: none;
        padding: 0px;
    }}
    QCheckBox#SmallCheck {{
        font-size: {FONT_SMALL}pt;
        color: {p['text_dim']};
        spacing: 6px;
    }}
    QCheckBox#SmallCheck::indicator {{
        width: 14px;
        height: 14px;
        border-radius: 3px;
    }}
    QCheckBox#SmallCheck:disabled {{
        color: {p['disabled']};
    }}

    /* The main window's header (core/header.py): while images are combined, the
       button that says how, its arrow and the way back are one */
    QToolButton#AloneButton {{
        background-color: transparent;
        border: none;
        border-radius: {RADIUS}px;
        padding: 0px;
        min-width: 28px;
        max-width: 28px;
        min-height: 28px;
        max-height: 28px;
    }}
    QToolButton#AloneButton:hover {{
        background-color: {p['fill']};
    }}
    QToolButton#AloneButton:pressed {{
        background-color: {p['fill_hover']};
    }}
    QPushButton#SplitQuiet[on="true"] {{
        border-top-right-radius: 0px;
        border-bottom-right-radius: 0px;
    }}
    QToolButton#SplitQuietArrow[on="true"], QToolButton#AloneButton[on="true"] {{
        background-color: {p['accent_soft']};
        border-radius: 0px;
        min-width: 24px;
        max-width: 24px;
    }}
    QToolButton#AloneButton[on="true"] {{
        border-top-right-radius: {RADIUS}px;
        border-bottom-right-radius: {RADIUS}px;
    }}
    QPushButton#SplitQuiet[on="true"]:hover, QToolButton#SplitQuietArrow[on="true"]:hover,
    QToolButton#SplitQuietArrow[on="true"]:open, QToolButton#AloneButton[on="true"]:hover {{
        background-color: {p['accent_soft_over']};
    }}

    /* A row of choices, any number on: each has its own outline and box,
       where a segmented row is one outline round one choice */
    QCheckBox#Chip {{
        background-color: transparent;
        color: {p['text_secondary']};
        border: 1px solid {p['divider']};
        border-radius: {RADIUS}px;
        padding: 0px {SPACE_S}px;
        min-height: {CONTROL_HEIGHT - 2}px;
        spacing: 6px;
        font-weight: 500;
    }}
    QCheckBox#Chip:hover {{
        color: {p['text']};
        background-color: {p['hover']};
    }}
    QCheckBox#Chip:checked {{
        color: {p['text_bright']};
        border-color: {p['highlight']};
    }}
    QCheckBox#Chip:disabled {{
        color: {p['disabled']};
        background-color: transparent;
        border-color: {p['border']};
    }}
    QCheckBox#Chip::indicator {{
        width: 14px;
        height: 14px;
        border-radius: 3px;
    }}

    /* (Hint and Meta by name: a role's id would outrank the tone) */
    QLabel[tone="success"], QLabel#Hint[tone="success"], QLabel#Meta[tone="success"] {{
        color: {p['success']};
    }}
    QLabel[tone="warning"], QLabel#Hint[tone="warning"], QLabel#Meta[tone="warning"] {{
        color: {p['warning']};
    }}
    QLabel[tone="error"], QLabel#Hint[tone="error"], QLabel#Meta[tone="error"] {{
        color: {p['error']};
    }}

    /* ===== Group boxes: a card with its kicker inside, as Card + kicker() ===== */
    QGroupBox {{
        background-color: {p['surface']};
        border: 1px solid {p['divider']};
        border-radius: {RADIUS_LG}px;
        margin-top: 0px;
        padding: {SPACE_L + SPACE_M}px 0px {SPACE_S}px 0px;  /* sides: the layout's SPACE_M, as the title */
        font-size: {FONT_META}pt;  /* the title's: Qt draws it in the box's font */
        font-weight: 600;
        text-transform: uppercase;
    }}
    QGroupBox::title {{
        subcontrol-origin: padding;
        subcontrol-position: top left;
        left: {SPACE_M}px;
        top: {SPACE_S + 1}px;
        color: {p['highlight']};
        background-color: transparent;
    }}
    QGroupBox:disabled {{
        color: {p['disabled']};
    }}
    QGroupBox::title:disabled {{
        color: {p['disabled']};
    }}

    /* ===== Buttons: outlined, never filled ===== */
    QPushButton {{
        background-color: transparent;
        color: {p['text']};
        border: 1px solid {p['divider']};
        border-radius: {RADIUS}px;
        padding: 0px {SPACE_M}px;
        min-height: {CONTROL_HEIGHT - 2}px;
        font-size: {FONT_SMALL}pt;
        font-weight: 500;
    }}
    QPushButton:hover {{
        background-color: {p['hover']};
    }}
    QPushButton:pressed {{
        background-color: {p['pressed']};
    }}
    QPushButton:checked {{
        background-color: transparent;
        color: {p['highlight']};
        border-color: {p['highlight']};
    }}
    QPushButton:checked:hover {{
        background-color: {p['accent_hover']};
    }}
    QPushButton:disabled {{
        color: {p['disabled']};
        background-color: transparent;
        border-color: {p['divider']};
    }}
    QPushButton::menu-indicator {{
        image: url({arrow_down});
        width: 14px;
        height: 14px;
        subcontrol-position: right center;
        subcontrol-origin: padding;
        right: {SPACE_S}px;
    }}
    QPushButton::menu-indicator:disabled {{
        image: url({arrow_down_off});
    }}
    QPushButton#PrimaryButton {{
        background-color: transparent;
        color: {p['highlight']};
        border: 1px solid {p['highlight']};
        font-weight: 500;
    }}
    QPushButton#PrimaryButton:hover {{
        background-color: {p['accent_hover']};
    }}
    QPushButton#PrimaryButton:pressed {{
        background-color: {p['accent_pressed']};
    }}
    QPushButton#PrimaryButton:disabled {{
        color: {p['disabled']};
        border-color: {p['divider']};
    }}
    QPushButton#LinkButton {{
        background-color: transparent;
        color: {p['link']};
        border: 1px solid transparent;
        padding: 2px {SPACE_XS}px;
        min-height: 20px;
        font-weight: 500;
    }}
    QPushButton#LinkButton:hover {{
        background-color: {p['accent_hover']};
    }}
    QPushButton#LinkButton:pressed {{
        background-color: {p['accent_pressed']};
    }}
    QPushButton#LinkButton:disabled {{
        color: {p['disabled']};
        border-color: transparent;
    }}
    /* The first thing on a line: its text lines up with the lines above and
       below, and there is no room at its left for a ground */
    QPushButton#LinkButton[flush="true"] {{
        border-left-width: 0px;
        padding-left: 0px;
    }}
    QPushButton#LinkButton[flush="true"]:hover {{
        background-color: transparent;
        text-decoration: underline;
    }}
    QPushButton#GhostButton {{
        background-color: transparent;
        color: {p['text_secondary']};
        border: 1px solid transparent;
        font-weight: 500;
    }}
    QPushButton#GhostButton:hover {{
        background-color: {p['hover']};
        color: {p['text']};
    }}
    QPushButton#GhostButton:pressed {{
        background-color: {p['pressed']};
    }}
    QPushButton#GhostButton:disabled {{
        color: {p['disabled']};
        border-color: transparent;
    }}
    QPushButton#IconOnlyNBGButton {{
        background-color: transparent;
        border: 1px solid transparent;
        padding: {SPACE_XS}px;
        min-width: 0px;
        min-height: 0px;
    }}
    QPushButton#IconOnlyNBGButton:hover {{
        background-color: {p['hover']};
    }}
    QPushButton#IconOnlyNBGButton:pressed {{
        background-color: {p['pressed']};
    }}
    QPushButton#NavButton {{
        background-color: transparent;
        color: {p['text_secondary']};
        border: 1px solid transparent;
        padding: 2px {SPACE_S - 2}px;
        min-width: 0px;
        min-height: 0px;
        font-weight: 500;
    }}
    QPushButton#NavButton:hover {{
        color: {p['text']};
        background-color: {p['hover']};
    }}
    QPushButton#NavButton:pressed {{
        background-color: {p['pressed']};
    }}
    QPushButton#NavButton:checked {{
        color: {p['highlight']};
        border-color: {p['highlight']};
    }}
    QPushButton#NavButton:disabled {{
        background-color: transparent;
        color: {p['disabled']};
    }}
    QPushButton#NavButton[opens="true"] {{
        padding-right: 20px;
    }}
    QPushButton#NavButton[opens="true"]::menu-indicator {{
        right: {SPACE_S - 2}px;
    }}
    QPushButton#NavButton[opens="bare"]::menu-indicator {{
        image: none;
        width: 0px;
    }}
    QPushButton#PlayButton {{
        background-color: {p['highlight']};
        border: 1px solid {p['highlight']};
        border-radius: 15px;
        padding: 0px;
        min-width: 28px;
        max-width: 28px;
        min-height: 28px;
        max-height: 28px;
    }}
    QPushButton#PlayButton:hover {{
        background-color: {p['highlight_hover']};
        border-color: {p['highlight_hover']};
    }}
    QPushButton#PlayButton:disabled {{
        background-color: transparent;
        border-color: {p['divider']};
    }}
    QPushButton#StatusButton {{
        background-color: transparent;
        color: {p['text_secondary']};
        border: 1px solid transparent;
        padding: 1px {SPACE_S}px;
        min-height: 0px;
        font-size: {FONT_META}pt;
        font-weight: 500;
    }}
    QPushButton#StatusButton:hover {{
        background-color: {p['hover']};
        color: {p['text']};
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
    QPushButton#StatusButton[dot="true"] {{
        padding-left: {SPACE_S + STATUS_DOT + 6}px;  /* its dot, then 6px */
    }}
    QPushButton[tone="error"] {{
        color: {p['error']};
        border-color: {p['error']};
    }}
    QPushButton[tone="error"]:disabled {{
        color: {p['disabled']};
        border-color: {p['divider']};
    }}
    /* One order everywhere: other actions, Cancel, then the main action */
    QDialogButtonBox {{
        button-layout: 3;
        dialogbuttonbox-buttons-have-icons: 0;
    }}
    QDialogButtonBox QPushButton, QPushButton[foot="true"] {{
        min-width: 56px;
    }}
    QDialogButtonBox QPushButton:default {{
        color: {p['highlight']};
        border-color: {p['highlight']};
    }}
    QDialogButtonBox QPushButton:default:hover {{
        background-color: {p['accent_hover']};
    }}
    QDialogButtonBox QPushButton:default:disabled {{
        color: {p['disabled']};
        border-color: {p['divider']};
    }}
    QToolButton {{
        background-color: transparent;
        color: {p['text_secondary']};
        border: 1px solid transparent;
        border-radius: {RADIUS}px;
        padding: {SPACE_XS}px;
    }}
    QToolButton:hover {{
        color: {p['text']};
        background-color: {p['hover']};
    }}
    QToolButton:pressed {{
        background-color: {p['pressed']};
    }}
    QToolButton:checked {{
        color: {p['highlight']};
        border-color: {p['highlight']};
    }}
    QToolButton:disabled {{
        color: {p['disabled']};
    }}
    QToolBar {{
        background-color: {p['toolbar_bg']};
        border: none;
        padding: 2px;
        spacing: 2px;
    }}
    QToolBar::separator {{
        background-color: {p['divider']};
        width: 1px;
        margin: {SPACE_XS}px {SPACE_XS}px;
    }}

    /* ===== Where the keys are ===== (ui/focus_ring.py; the inputs below say it by their edge) */
    QFrame#FocusRing {{
        background-color: transparent;
        border: 2px solid {p['highlight']};
        border-radius: {RADIUS + 3}px;
    }}

    /* ===== Inputs ===== */
    QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox,
    QDateEdit, QTimeEdit, QDateTimeEdit {{
        background-color: {p['base']};
        color: {p['input_text']};
        border: 1px solid {p['divider']};
        border-radius: {RADIUS}px;
        padding: 0px {SPACE_S}px;
        min-height: {CONTROL_HEIGHT - 2}px;
        selection-background-color: {p['highlight_soft']};
        selection-color: {p['text']};
    }}
    QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover,
    QDateEdit:hover, QTimeEdit:hover, QDateTimeEdit:hover {{
        border-color: {p['text_secondary']};
    }}
    QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus,
    QDateEdit:focus, QTimeEdit:focus, QDateTimeEdit:focus {{
        border-color: {p['highlight']};
    }}
    QLineEdit[tone="error"], QLineEdit[tone="error"]:hover, QLineEdit[tone="error"]:focus {{
        border-color: {p['error']};
    }}
    QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled,
    QDateEdit:disabled, QTimeEdit:disabled, QDateTimeEdit:disabled {{
        background-color: transparent;
        color: {p['disabled']};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 18px;
    }}
    QComboBox::down-arrow {{
        image: url({arrow_down});
        width: 14px;
        height: 14px;
    }}
    QComboBox::down-arrow:disabled {{
        image: url({arrow_down_off});
    }}
    QSpinBox::up-button, QDoubleSpinBox::up-button,
    QDateEdit::up-button, QTimeEdit::up-button, QDateTimeEdit::up-button {{
        subcontrol-origin: border;
        subcontrol-position: top right;
        width: 16px;
        border-left: 1px solid {p['divider']};
        border-top-right-radius: {RADIUS - 1}px;
        background-color: transparent;
    }}
    QSpinBox::down-button, QDoubleSpinBox::down-button,
    QDateEdit::down-button, QTimeEdit::down-button, QDateTimeEdit::down-button {{
        subcontrol-origin: border;
        subcontrol-position: bottom right;
        width: 16px;
        border-left: 1px solid {p['divider']};
        border-bottom-right-radius: {RADIUS - 1}px;
        background-color: transparent;
    }}
    QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
    QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover,
    QDateEdit::up-button:hover, QDateEdit::down-button:hover,
    QTimeEdit::up-button:hover, QTimeEdit::down-button:hover,
    QDateTimeEdit::up-button:hover, QDateTimeEdit::down-button:hover {{
        background-color: {p['hover']};
    }}
    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow,
    QDateEdit::up-arrow, QTimeEdit::up-arrow, QDateTimeEdit::up-arrow {{
        image: url({arrow_up});
        width: 12px;
        height: 12px;
    }}
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow,
    QDateEdit::down-arrow, QTimeEdit::down-arrow, QDateTimeEdit::down-arrow {{
        image: url({arrow_down});
        width: 12px;
        height: 12px;
    }}
    QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled,
    QDateEdit::up-arrow:disabled, QTimeEdit::up-arrow:disabled, QDateTimeEdit::up-arrow:disabled {{
        image: url({arrow_up_off});
    }}
    QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled,
    QDateEdit::down-arrow:disabled, QTimeEdit::down-arrow:disabled, QDateTimeEdit::down-arrow:disabled {{
        image: url({arrow_down_off});
    }}
    QComboBox QAbstractItemView {{
        background-color: {p['surface_elevated']};
        color: {p['text']};
        border: 1px solid {p['border_light']};
        border-radius: {RADIUS}px;
        padding: {SPACE_XS}px;
        selection-background-color: {p['highlight_soft']};
        selection-color: {p['text']};
    }}
    QTextEdit, QPlainTextEdit {{
        background-color: {p['base']};
        color: {p['input_text']};
        border: 1px solid {p['divider']};
        border-radius: {RADIUS}px;
        selection-background-color: {p['highlight_soft']};
        selection-color: {p['text']};
    }}
    /* (whatever the palette has for a placeholder, Qt 5 draws it at half the
       strength of the colour a field has here, too faint to read. Two words
       are no colour to it: what is typed and the placeholder then have the
       palette's own, which are apply_theme's) */
    QLineEdit, QLineEdit:disabled, QPlainTextEdit:enabled {{
        color: none none;
    }}

    /* ===== Qt's own dialogs: its stock icons in the theme's colours ===== */
    /* (a message box with a subject and a detail under it: the subject
       stands out, and gets a line of its own however short it is. The
       labels' names are Qt's) */
    QMessageBox[informativeText] QLabel#qt_msgbox_label {{
        font-size: {FONT_SECTION}pt;
        font-weight: 600;
    }}
    QMessageBox QLabel#qt_msgbox_informativelabel {{
        min-width: 340px;
    }}
    /* (those of ui/errors.py, with what is asked as a heading) */
    QMessageBox QTextEdit {{
        font-family: {MONO_FAMILY};
        font-size: {FONT_CAPTION}pt;
    }}
    QPushButton#DangerButton, QDialogButtonBox QPushButton#DangerButton {{
        background-color: {p['error_fill']};
        color: {p['on_accent']};
        border: none;
        min-height: {CONTROL_HEIGHT}px;
    }}
    QPushButton#PlainButton, QDialogButtonBox QPushButton#PlainButton {{
        background-color: {p['fill']};
        color: {p['text']};
        border: 1px solid {p['fill']};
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
    /* (the line over the details: a QFrame::HLine, white in the dark theme) */
    QMessageBox QFrame[frameShape="4"] {{
        background-color: {p['divider']};
        border: none;
        max-height: 1px;
    }}
    QMessageBox {{
        messagebox-critical-icon: {icon('circle-alert', 'error', 32)};
        messagebox-warning-icon: {icon('triangle-alert', 'warning', 32)};
        messagebox-information-icon: {icon('info', 'info', 32)};
        messagebox-question-icon: {icon('circle-help', 'accent_text', 32)};
    }}
    QFileDialog {{
        backward-icon: {icon('arrow-left')};
        forward-icon: {icon('arrow-right')};
        filedialog-parent-directory-icon: {icon('arrow-up')};
        filedialog-new-directory-icon: {icon('folder-plus')};
        filedialog-listview-icon: {icon('list')};
        filedialog-detailedview-icon: {icon('table')};
        directory-icon: {icon('folder')};
        file-icon: {icon('file')};
    }}

    /* ===== Check boxes, radio buttons, switches ===== */
    QCheckBox, QRadioButton {{
        min-height: 22px;
        spacing: {SPACE_S}px;
    }}
    QCheckBox::indicator, QRadioButton::indicator {{
        width: 16px;
        height: 16px;
        border: 1.5px solid {p['border_light']};
        background-color: transparent;
    }}
    QCheckBox::indicator {{
        border-radius: 4px;
    }}
    QRadioButton::indicator {{
        border-radius: 8px;
    }}
    QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
        background-color: {p['accent']};
        border-color: {p['accent']};
    }}
    QCheckBox::indicator:checked {{
        image: url({check_on});
    }}
    QAbstractItemView::indicator {{
        width: 14px;
        height: 14px;
        border: 1.5px solid {p['border_light']};
        border-radius: 3px;
        background-color: transparent;
    }}
    QAbstractItemView::indicator:checked {{
        background-color: {p['accent']};
        border-color: {p['accent']};
        image: url({check_on});
    }}
    QRadioButton::indicator:checked {{
        image: url({radio_on});
    }}
    QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
        border-color: {p['highlight']};
    }}
    QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
        border-color: {p['divider']};
        background-color: transparent;
    }}
    QCheckBox::indicator:checked:disabled, QRadioButton::indicator:checked:disabled {{
        background-color: {p['disabled']};
        border-color: {p['disabled']};
    }}
    QCheckBox:disabled, QRadioButton:disabled {{
        color: {p['disabled']};
    }}
    QCheckBox#Switch {{
        spacing: {SPACE_S}px;
        font-size: {FONT_SMALL}pt;
        min-height: 18px;
        color: {p['text_dim']};
    }}
    QCheckBox#Switch:checked {{
        color: {p['text']};
    }}
    QCheckBox#Switch:disabled {{
        color: {p['disabled']};
    }}
    QFrame#Surface[on="true"] {{
        border: 1px solid {p['border_light']};
    }}
    QCheckBox#Switch::indicator {{
        width: 24px;
        height: 14px;
        border-radius: 7px;
        border: none;
        background-color: {p['switch_track']};
        image: url({switch_off});
    }}
    QCheckBox#Switch::indicator:hover {{
        background-color: {p['switch_track_hover']};
    }}
    QCheckBox#Switch::indicator:checked {{
        background-color: {p['highlight_deep']};
        image: url({switch_on});
    }}
    QCheckBox#Switch::indicator:checked:hover {{
        background-color: {p['highlight']};
    }}
    QCheckBox#Switch::indicator:disabled {{
        background-color: {p['border']};
        image: url({assets}/switch_off_greyed.svg);
    }}
    QCheckBox#Switch::indicator:checked:disabled {{
        image: url({assets}/switch_on_greyed.svg);
    }}
    QCheckBox#Switch:disabled {{
        color: {p['disabled']};
    }}

    /* ===== Sliders ===== */
    QSlider {{
        min-height: 20px;
    }}
    QSlider::groove:horizontal {{
        height: 2px;
        background: {p['slider_groove']};
        border-radius: 1px;
    }}
    QSlider::groove:horizontal:disabled {{
        background: {p['border']};
    }}
    QSlider::handle:horizontal {{
        background: {p['slider_handle']};
        width: 10px;
        height: 10px;
        margin: -4px 0;
        border-radius: 5px;
    }}
    QSlider::handle:horizontal:hover {{
        background: {p['highlight_hover']};
    }}
    QSlider::handle:horizontal:disabled {{
        background: {p['disabled']};
    }}
    QSlider::sub-page:horizontal {{
        background: {p['highlight']};
        border-radius: 1px;
    }}
    QSlider::sub-page:horizontal:disabled {{
        background: {p['disabled']};
    }}

    /* ===== Tabs: an accent underline under the one open ===== */
    QTabWidget::pane {{
        border: none;
        border-top: 1px solid {p['divider']};
        background-color: transparent;
        padding: 0px;
    }}
    QTabBar::tab {{
        background: transparent;
        color: {p['text_secondary']};
        padding: {SPACE_S}px 0px;
        margin-right: {TAB_APART}px;
        font-size: {FONT_SMALL}pt;
        font-weight: 500;
        border: none;
        border-bottom: 2px solid transparent;
    }}
    QTabBar::tab:selected {{
        color: {p['text']};
        border-bottom: 2px solid {p['highlight']};
    }}
    QTabBar::tab:hover:!selected {{
        color: {p['text']};
    }}
    QTabBar::tab:disabled {{
        color: {p['disabled']};
    }}
    QTabWidget#InspectorTabs::tab-bar {{
        left: 14px;
    }}
    /* (the open one goes over into the header under it) */
    QTabBar#DocumentTabs::tab {{
        color: {p['text_2']};
        background: transparent;
        padding: 0px {SPACE_S}px 0px {SPACE_M}px;
        margin: 0px;
        border: none;
        border-top-left-radius: {RADIUS}px;
        border-top-right-radius: {RADIUS}px;
        min-height: 24px;
        max-height: 24px;
        font-weight: {WEIGHT_MEDIUM};
    }}
    QTabBar#DocumentTabs::tab:selected {{
        color: {p['text']};
        background: {p['window']};
    }}
    QTabBar#DocumentTabs::tab:hover:!selected {{
        color: {p['text']};
        background: {p['fill']};
    }}
    QTabBar#DocumentTabs::close-button {{
        image: {icon('x', size=14)};
        subcontrol-position: right;
        subcontrol-origin: padding;
        margin-left: 2px;
        width: 16px;
        height: 16px;
    }}
    QTabBar#DocumentTabs::close-button:hover {{
        background-color: {p['fill_hover']};
        border-radius: {RADIUS_S}px;
    }}
    /* (the ends fade, and there is a list of all: ui/document_tabs.py) */
    QTabBar#DocumentTabs::tear, QTabBar#DocumentTabs::scroller {{
        border: none;
        width: 0px;
    }}

    /* ===== Lists, trees, tables ===== */
    QListWidget, QListView, QTreeWidget, QTreeView, QTableWidget, QTableView {{
        background-color: {p['base']};
        alternate-background-color: {p['surface']};
        border: 1px solid {p['divider']};
        border-radius: {RADIUS}px;
        gridline-color: {p['border_light']};
        selection-background-color: {p['highlight_soft']};
        selection-color: {p['text']};
        outline: none;
    }}
    QListWidget::item, QListView::item, QTreeWidget::item, QTreeView::item {{
        padding: 2px {SPACE_XS}px;
    }}
    QTableWidget::item, QTableView::item {{
        padding: {SPACE_XS}px {SPACE_S}px;
        border-bottom: 1px solid {p['row_rule']};
    }}
    QAbstractItemView::item:selected {{
        background-color: {p['highlight_soft']};
        color: {p['text']};
    }}
    QAbstractItemView::item:hover:!selected {{
        background-color: {p['hover']};
    }}
    /* (the part of a header past its last section) */
    QHeaderView {{
        background-color: transparent;
        border: none;
    }}
    QHeaderView::section {{
        background-color: transparent;
        color: {p['text_secondary']};
        font-size: {FONT_META}pt;
        font-weight: 600;
        padding: {SPACE_XS + 2}px {SPACE_S}px;
        border: none;
        border-bottom: 1px solid {p['divider']};
    }}
    /* A column's title starts where its cells' text does (Qt gives a
       cell's text a margin of its own on top of the padding) */
    QHeaderView::section:horizontal {{
        padding-left: {SPACE_S + 3}px;
    }}
    QHeaderView::section:vertical {{
        border-bottom: 1px solid {p['row_rule']};
        border-right: 1px solid {p['divider']};
    }}
    QHeaderView::section:hover {{
        background-color: {p['hover']};
    }}
    QTableCornerButton::section {{
        background-color: transparent;
        border: none;
    }}
    QTableWidget#KeyValue {{
        background-color: transparent;
        border: none;
        border-radius: 0px;
        font-size: {FONT_SMALL}pt;
    }}
    QTableWidget#KeyValue::item {{
        padding: 2px {SPACE_XS}px;
        border-bottom: 1px solid {p['row_rule']};
    }}
    QTableWidget#KeyValue QHeaderView::section:horizontal {{
        padding-left: {SPACE_XS + 3}px;
        padding-right: {SPACE_XS + 3}px;
    }}

    /* ===== Menus ===== */
    QMenuBar {{
        background-color: {p['surface']};
        color: {p['text_strong']};
        padding: 0px {SPACE_S}px;
        border: none;
    }}
    QMenuBar::item {{
        padding: {SPACE_XS + 2}px {SPACE_M - 1}px;
        border-radius: {RADIUS - 2}px;
        color: {p['text_strong']};
    }}
    QMenuBar::item:selected {{
        background-color: {p['hover']};
        color: {p['text']};
    }}
    QMenu {{
        background-color: {p['surface_elevated']};
        color: {p['text']};
        border: 1px solid {p['border_light']};
        border-radius: {RADIUS_LG}px;
        padding: {SPACE_XS}px;
    }}
    QMenu::item {{
        padding: {SPACE_XS + 2}px {SPACE_L * 2}px {SPACE_XS + 2}px {SPACE_M}px;
        border-radius: {RADIUS - 2}px;
    }}
    QMenu::item:selected {{
        background-color: {p['highlight_soft']};
        color: {p['text']};
    }}
    QMenu::item:disabled {{
        color: {p['disabled']};
        background-color: transparent;
    }}
    QMenu::indicator {{
        width: 14px;
        height: 14px;
        left: {SPACE_XS}px;
    }}
    QMenu::indicator:checked {{
        image: url({check_on});
        background-color: {p['accent']};
        border-radius: 3px;
    }}
    QMenu::separator {{
        height: 1px;
        background: {p['divider']};
        margin: {SPACE_XS}px {SPACE_S}px;
    }}

    /* ===== Progress, status ===== */
    QProgressBar {{
        border: 1px solid {p['divider']};
        border-radius: {RADIUS}px;
        text-align: center;
        background-color: transparent;
        color: {p['text']};
        font-size: {FONT_SMALL}pt;
    }}
    QProgressBar::chunk {{
        background-color: {p['highlight_deep']};
        border-radius: {RADIUS - 1}px;
    }}
    QProgressBar#ThinProgress {{
        border: none;
        background-color: {p['slider_groove']};
        min-height: 4px;
        max-height: 4px;
        border-radius: 2px;
    }}
    QProgressBar#ThinProgress::chunk {{
        background-color: {p['highlight']};
        border-radius: 2px;
    }}
    QStatusBar {{
        background-color: {p['surface']};
        color: {p['text_secondary']};
        font-size: {FONT_META}pt;
        border-top: 1px solid {p['divider']};
    }}
    QStatusBar QLabel {{
        color: {p['text_secondary']};
        font-size: {FONT_META}pt;
    }}
    QStatusBar::item {{
        border: none;
    }}

    /* ===== Scroll bars ===== */
    QScrollBar:vertical {{
        background: transparent;
        width: 10px;
        margin: 0;
    }}
    QScrollBar::handle:vertical {{
        background: {p['border_light']};
        min-height: 30px;
        border-radius: 3px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {p['switch_track_hover']};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 10px;
        margin: 0;
    }}
    QScrollBar::handle:horizontal {{
        background: {p['border_light']};
        min-width: 30px;
        border-radius: 3px;
        margin: 2px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {p['switch_track_hover']};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        width: 0;
    }}
    QScrollBar::add-page, QScrollBar::sub-page {{
        background: transparent;
    }}
    QAbstractScrollArea::corner {{
        background: transparent;
        border: none;
    }}
"""


def get_matplotlib_params(palette, is_dark=True):
    """Matplotlib rcParams drawing figures in the palette's colours and the
    application's font."""
    from ..processing.plot_style import font_params

    return {
        **font_params(),
        "figure.facecolor": palette["window"] if is_dark else palette["plot_bg"],
        "figure.edgecolor": palette["border"],
        "axes.facecolor": palette["plot_bg"],
        "axes.edgecolor": palette["plot_text"],
        "axes.labelcolor": palette["plot_text"],
        "xtick.color": palette["plot_text"],
        "ytick.color": palette["plot_text"],
        "grid.color": palette["plot_grid"],
        "text.color": palette["plot_text"],
        "legend.facecolor": palette["plot_bg"],
        "legend.edgecolor": palette["border"],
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
        return get_stylesheet(self.palette, self.is_dark)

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


def get_icon_path(icon_name):
    """The file name of ``icon_name`` ('settings.png') in the current theme:
    the ``_light`` version in the light theme."""
    if theme_manager.is_dark:
        return icon_name
    name, ext = icon_name.rsplit(".", 1)
    return f"{name}_light.{ext}"


def themed(widget, style):
    """Call ``style(palette)`` now and on every theme change, for as long as
    ``widget`` exists: for what cannot be a role (colours for a painter, a
    plot, rich text)."""
    style(theme_manager.palette)
    theme_manager.register_callback(lambda _theme: style(theme_manager.palette), owner=widget)


def text_font(points, weight="regular"):
    """The window's font at ``points``, "regular", "medium" (what is pressed) or
    "semibold" (headings), for what paints its own text."""
    font = QFont("Inter Tabular")
    font.setFamilies(["Inter Tabular", "Inter", "Noto Emoji"])
    font.setPointSizeF(points)
    font.setWeight({"regular": QFont.Normal, "medium": QFont.Medium, "semibold": QFont.DemiBold}[weight])
    return font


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
    widget.setProperty("tone", tone)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def set_hand_cursor(widget):
    """Give every button and other interactive control under ``widget`` the
    pointing-hand cursor."""
    from PyQt5.QtWidgets import (
        QAbstractButton,
        QComboBox,
        QMenu,
        QMenuBar,
        QTabBar,
        QHeaderView,
        QSlider,
        QAbstractSpinBox,
    )

    if isinstance(
        widget,
        (
            QAbstractButton,
            QComboBox,
            QMenu,
            QMenuBar,
            QTabBar,
            QHeaderView,
            QSlider,
            QAbstractSpinBox,
        ),
    ):
        widget.setCursor(Qt.PointingHandCursor)

    for child in widget.children():
        if isinstance(child, QWidget):
            set_hand_cursor(child)
