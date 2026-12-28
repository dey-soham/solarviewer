"""
Paths to package resources (icons, fonts), and the icons.

The icons are one family, a file each in ``assets/icons``: Lucide's
(lucide.dev, ISC licence, beside them) and our own on the same grid of 24.
They have no colour of their own: they are drawn when they are seen, in the
inks of the theme there is then and as large as the screen wants them, so that
they are sharp at any scale and nobody has to set them again.

- ``set_icon(button, "ruler")``: on a button or an action.
- ``icon("ruler")``: the QIcon by itself, for a row of a list.
- ``IconLabel("info", ink="info")``: by itself in a window, beside words.
- ``draw_icon(painter, "ruler", rect, colour)``: for what paints itself.
- ``icon_url("check", colour)``: for a style sheet.

16 pixels in buttons and rows, 20 on tools, 14 for the chevrons and ticks beside
words, 24 beside a title, 32 where there is nothing else yet. ``DRAWINGS`` says
what each means and where it stands.
"""

import os
import struct
from functools import lru_cache

from PyQt5.QtCore import QByteArray, QPointF, QRectF, QSize, QSizeF, Qt, qRegisterResourceData
from PyQt5.QtGui import QColor, QGuiApplication, QIcon, QIconEngine, QLinearGradient, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QAbstractButton, QAction, QLineEdit, QPushButton, QSizePolicy, QWidget

from .icon_fit import best_move

# What each drawing means, and where it stands. A drawing has one meaning, and a
# meaning always the same drawing: tests/test_icons.py holds this table, the files
# and the program to each other. One that is missing is taken from Lucide 0.460, or
# drawn as Lucide's are: a grid of 24, lines of 2 with round ends, 2 free at each
# side. (Some have a line half a unit from where Lucide has it: at 16 pixels it
# fills whole ones.)
DRAWINGS = {
    # files, and what is in them
    "folder-open": "Open…, a file to choose: header, start page, fields that hold a path",
    "folder": "a folder: lists of files",
    "folder-plus": "a new folder: Qt's file window",
    "house": "the home folder: lists of files",
    "file": "a file of no kind that SolarViewer opens: lists of files",
    "image": "an image: lists of files, recent files; to open it: spectrum, Helioviewer",
    "images": "several images: a folder of them, the example of the start page",
    "spectrum": "a dynamic spectrum: lists of files, recent files",
    "table": "a table of CASA: lists of files, its window",
    "scroll-text": "a log: Log files",
    "app-window": "a session: lists of files, recent files",
    "history": "the last session: recent files",
    "server": "a server: start page",
    "cloud-download": "Get data…: start page",
    # what every program has
    "save": "Save: headers, tool bars of plots",
    "copy": "Copy: values of the calculator",
    "search": "find: before the words of every search field",
    "settings-2": "the settings of one thing: overlays, plots, the window Open",
    "ellipsis": "more: what a bar has no room for",
    "plus": "one more, larger: a tab, a server, the zoom",
    "minus": "smaller: the zoom; a box ticked for a part",
    "x": "close, take away: windows, banners, rows, fields",
    "trash-2": "delete: a region, annotations",
    "undo-2": "undo: annotations; the view before: plots",
    "redo-2": "the view after: plots",
    "refresh-cw": "read or ask again: lists of files, logs, Solar activity",
    "check": "chosen, done: menus, lists, check boxes",
    "dot": "chosen, one of a few: menus, radio buttons",
    "eye": "seen, a click hides it: images in the picture",
    "eye-off": "hidden, a click shows it: images in the picture",
    "panel-right": "the inspector, there or folded away: header",
    # where to
    "chevron-left": "one back: images, days, pages",
    "chevron-right": "one on: images, days, pages; closed, a click opens it",
    "chevron-left-right": "one back and one on go through these: the images of a composite",
    "chevron-up": "one up: numbers, frequencies; sorted upwards",
    "chevron-down": "one down: numbers, frequencies; sorted downwards; opens a list; open",
    "chevron-first": "the first: images, pages",
    "chevron-last": "the last: images, pages",
    "chevron-top": "the beginning: logs",
    "chevron-bottom": "the end: logs",
    "arrow-left": "back to the folder before: lists of files",
    "arrow-right": "on: to the folder after, from an old name to the new, to what a first step asks for",
    "arrow-up": "the folder above: lists of files",
    # what is said
    "info": "news: messages",
    "circle-check": "done: messages, first steps",
    "triangle-alert": "look here: messages",
    "circle-alert": "wrong: messages",
    "circle-help": "a question: messages",
    # the tools
    "hand": "Move",
    "region": "Region, a rectangle, a file of regions",
    "region-ellipse": "Region, an ellipse",
    "ruler": "Ruler",
    "profile": "Profile",
    "pencil": "Annotate",
    "region-blank": "Mask: dynamic spectrum",
    "region-keep": "Keep: dynamic spectrum",
    "drift": "Drift: dynamic spectrum",
    # how much of it is seen
    "maximize": "the whole image: tools, plots",
    "sun": "The Sun: tools, videos",
    "zoom-in": "closer: bars over a plot, a video",
    "zoom-out": "farther: bars over a plot, a video",
    "frame": "the margins: plots, videos",
    # on the picture
    "beam": "Beam",
    "solar-disk": "Solar disk",
    "solar-grid": "Solar grid",
    "coordinate-grid": "Coordinate grid",
    "contours": "Contours",
    "scale-bar": "Scale bar",
    # several images
    "combine": "Combine: header; into one picture: Helioviewer",
    "square": "one image: alone on the page, how far it reaches",
    "columns-2": "two images side by side",
    "columns-3": "three images side by side",
    "grid-2x2": "four images on the page",
    "grid-3x2": "six images on the page",
    "link-2": "the panes follow each other",
    "link-2-off": "a pane goes its own way",
    "layout-grid": "All images: strip, page Time",
    # through time
    "play": "Play: strip, videos, Helioviewer",
    "pause": "Pause: strip, videos, Helioviewer",
    "clock": "a time: to go to in a spectrum, written on a picture",
    "calendar": "a day to choose: fields that hold one",
    "chart-line": "Light curves and spectra…: page Time",
    "film": "a video: page Time, Helioviewer",
    # other windows
    "activity": "Solar activity: page Info, its events on a picture",
    "telescope": "Images of the Sun (Helioviewer): page Info, its first page",
    # Qt's file window
    "monitor": "this computer",
    "list": "names only",
    "rows-3": "names, sizes and dates",
}

# Package root (solar_radio_image_viewer/), where assets/ lives
PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_resource_path(*parts):
    """Get absolute path to a package resource file.

    Uses os.path for speed (avoids slow pkg_resources import).

    Args:
        *parts: Path relative to the package directory, as one string
            (e.g., 'assets/icon.png') or several components.

    Returns:
        Absolute path to the resource file
    """
    return os.path.join(PACKAGE_DIR, *parts)


# The strokes of the family at the sizes it is drawn in: a thinner line where the
# drawing is larger, so that all look equally heavy (pixels: width on the grid of 24)
_STROKES = ((14, 2.25), (16, 2.0), (20, 1.75), (24, 1.75), (32, 1.5))


@lru_cache(maxsize=None)
def _markup(name):
    """The drawing ``name``, in black."""
    with open(get_resource_path("assets", "icons", f"{name}.svg"), encoding="utf-8") as handle:
        return handle.read()


def _stroke(size):
    return next((width for pixels, width in _STROKES if size <= pixels), _STROKES[-1][1])


def _drawing(name, colour, stroke):
    """The SVG of ``name`` in ``colour``."""
    return _markup(name).replace("#000000", colour).replace('stroke-width="2"', f'stroke-width="{stroke:g}"')


def icon_pixmap(name, size, colour, stroke=None, ratio=None):
    """The icon ``name`` ("ruler") drawn ``size`` pixels square in ``colour``
    ("#rrggbb"), for a screen scaled ``ratio`` times (as the sharpest there is,
    if not given: shown at another scale it is not sharp). ``stroke``: how wide
    its lines are on the grid of 24, if not as the size wants it."""
    ratio = ratio or QGuiApplication.instance().devicePixelRatio()
    return _drawn(name, colour, stroke or _stroke(size), max(1, round(size * ratio)), ratio)


@lru_cache(maxsize=None)
def _drawn(name, colour, stroke, pixels, ratio):
    from PyQt5.QtSvg import QSvgRenderer

    pixmap = QPixmap(pixels, pixels)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    # (in a small one a line is about as wide as a pixel)
    right, down = best_move(_markup(name), pixels, stroke) if pixels < 32 else (0, 0)
    drawing = QSvgRenderer(QByteArray(_drawing(name, colour, stroke).encode("utf-8")))
    drawing.render(painter, QRectF(right, down, pixels, pixels))
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def _put(painter, pixmap, middle):
    """``pixmap`` round the point ``middle``, on whole pixels of the screen:
    between two of them it would be smoothed."""
    size = QSizeF(pixmap.size()) / pixmap.devicePixelRatioF()
    to_screen = painter.deviceTransform()
    corner = to_screen.map(QPointF(middle.x() - size.width() / 2, middle.y() - size.height() / 2))
    corner = QPointF(round(corner.x()), round(corner.y()))
    painter.drawPixmap(to_screen.inverted()[0].map(corner), pixmap)


TILE = 14  # pixels: a tile of colour, in a row and in a list
RING = 3  # pixels from there to the outside of the ring round the one that is chosen


def draw_tile(painter, rect, colours, outline=None, ring=None, seen=1):
    """A tile of colour with round corners in ``rect``, sharp on any screen. ``colours``
    are one, or those it goes through from left to right, or none; ``outline`` is the
    colour of a thin line round it, inside; ``ring`` that of one outside, with a gap
    (it is the one chosen); ``seen``: how strong all this is (1: fully)."""
    ratio = painter.deviceTransform().m11()
    pixels, line = max(1, round(rect.width() * ratio)), max(1, round(ratio))
    pixmap = QPixmap(_tile(tuple(colours), outline, ring, pixels, line, round(RING * ratio) if ring else 0))
    pixmap.setDevicePixelRatio(ratio)
    painter.save()
    painter.setOpacity(seen)
    _put(painter, pixmap, QRectF(rect).center())
    painter.restore()


@lru_cache(maxsize=256)
def _tile(colours, outline, ring, pixels, line, out):
    whole = pixels + 2 * out
    pixmap = QPixmap(whole, whole)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)

    def shape(side, ink):
        """One with round corners in the middle, ``side`` pixels wide and high."""
        inside = line / 2 if ink else 0
        at, corner = (whole - side) / 2 + inside, side * 4 / TILE - inside
        painter.setPen(QPen(QColor(ink), line) if ink else Qt.NoPen)
        painter.drawRoundedRect(QRectF(at, at, side - 2 * inside, side - 2 * inside), corner, corner)

    if ring:
        shape(whole, ring)
    if colours:
        fill = QLinearGradient(out, 0, out + pixels, 0)
        for place, colour in enumerate(colours):
            fill.setColorAt(place / max(1, len(colours) - 1), QColor(colour))
        painter.setBrush(fill)
    shape(pixels, outline)
    painter.end()
    return pixmap


class _Tile(QIconEngine):
    """A tile of colour as the icon of an entry of a list, which is 16 pixels large."""

    def __init__(self, colour, outline):
        super().__init__()
        self._what = colour, outline

    def paint(self, painter, rect, mode, _state):
        colour, outline = self._what
        side = min(rect.width(), rect.height()) * TILE / 16
        tile = QRectF(0, 0, side, side)
        tile.moveCenter(QRectF(rect).center())
        draw_tile(painter, tile, [colour], outline, seen=0.4 if mode == QIcon.Disabled else 1)

    def pixmap(self, size, mode, state):
        pixmap = QPixmap(size)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, pixmap.rect(), mode, state)
        painter.end()
        return pixmap

    def clone(self):
        return _Tile(*self._what)


@lru_cache(maxsize=256)
def tile_icon(colour, outline):
    """A tile of ``colour`` as the icon of an entry, with an ``outline``: white and
    black are seen on any ground."""
    return QIcon(_Tile(colour, outline))


def draw_icon(painter, name, rect, colour):
    """``name`` in ``colour`` ("#rrggbb") in the middle of ``rect``, as large
    as its shorter side: for a widget or a row that paints itself."""
    rect = QRectF(rect)
    ratio = painter.device().devicePixelRatioF()
    _put(painter, icon_pixmap(name, min(rect.width(), rect.height()), colour, ratio=ratio), rect.center())


@lru_cache(maxsize=None)
def _beside_words(name, width, pixels, colour, stroke):
    """The picture of ``name`` at the left end of one ``width`` wide: the rest
    is its distance from the words of a button."""
    pixmap = QPixmap(width, pixels)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.drawPixmap(0, 0, icon_pixmap(name, pixels, colour, stroke, 1))
    painter.end()
    return pixmap


class _Engine(QIconEngine):
    """Draws an icon as large as Qt asks for it, in the theme's colours of that
    moment. (It must not raise: Qt calls it while it paints.)"""

    def __init__(self, name, size, ink, on, over):
        super().__init__()
        self._what = name, size, ink, on, over

    def pixmap(self, size, mode, state):
        from .styles import theme_manager

        name, drawn_for, ink, on, over = self._what
        if mode == QIcon.Disabled:
            token = "text_off"
        elif state == QIcon.On or mode == QIcon.Selected:
            token = on
        else:
            token = over if mode == QIcon.Active else ink
        colour = theme_manager.palette[token]
        # (``size`` is in the screen's pixels: the stroke goes by the size in the window)
        pixels, stroke = max(1, min(size.width(), size.height())), _stroke(drawn_for)
        if size.width() > pixels:
            return _beside_words(name, size.width(), pixels, colour, stroke)
        return icon_pixmap(name, pixels, colour, stroke, 1)

    def paint(self, painter, rect, mode, state):
        ratio = painter.device().devicePixelRatioF()
        pixels = round(min(rect.width(), rect.height()) * ratio)
        pixmap = QPixmap(self.pixmap(QSize(pixels, pixels), mode, state))
        pixmap.setDevicePixelRatio(ratio)
        _put(painter, pixmap, QRectF(rect).center())

    def clone(self):
        return _Engine(*self._what)


def icon(name, size=16, ink="text_2", on="accent_text", over="text"):
    """A QIcon of ``name``, to be drawn ``size`` pixels large in the theme's
    colours (the names of tokens in ui.styles): ``ink``, ``over`` under the
    pointer, ``on`` while its button is checked or its row chosen, and the
    colour of greyed text while it is disabled."""
    return _icon(name, size, ink, on, over)


@lru_cache(maxsize=None)
def _icon(name, size, ink, on, over):
    from .styles import theme_manager

    _markup(name)  # (a name there is not is told here, not while Qt paints)
    for token in (ink, on, over):
        theme_manager.palette[token]
    return QIcon(_Engine(name, size, ink, on, over))


def set_icon(button, name, size=16, ink="text_2", on="accent_text"):
    """``button`` (or an action) has the icon ``name`` from now on. It follows
    the theme by itself. Set the button's words first, if it has some. On the
    main button of a window, which is filled, the ``ink`` is "on_accent"."""
    # (what is under the pointer is brighter; a push button is that for Qt while it has the keys)
    still = isinstance(button, QPushButton) or ink not in ("text_2", "text_3")
    button.setIcon(icon(name, size, ink, on, ink if still else "text"))
    if isinstance(button, QAbstractButton):
        # Qt leaves 4 pixels to the words: 4 more, but for a chevron, which has air round it
        button.setIconSize(QSize(size + 4 if button.text() and size > 14 else size, size))


def add_icon(field, name, said):
    """The icon ``name`` before the words of the QLineEdit ``field``: the
    action it is for, called ``said``."""
    action = field.addAction(icon(name), QLineEdit.LeadingPosition)
    action.setText(said)
    field.setTextMargins(-5, 0, 0, 0)  # (Qt leaves more room beside it than there is on a button)
    return action


def add_clear_button(field):
    """The QLineEdit ``field`` has a cross at its end that empties it, seen
    while there is something in it."""
    field.setClearButtonEnabled(True)
    cross = field.findChild(QAction, "_q_qlineeditclearaction")
    button = next(widget for widget in cross.associatedWidgets() if widget is not field)
    seen = button.isVisibleTo(field)
    cross.setText("Clear")
    set_icon(cross, "x")  # (Qt's own is of one grey in both themes)
    button.setVisible(seen)  # (a change of its action shows it)


def as_search_field(field):
    """The QLineEdit ``field`` is one to find something with: the glass stands
    before its words, and a cross at its end empties it."""
    add_icon(field, "search", "Search")
    add_clear_button(field)


class IconLabel(QWidget):
    """An icon by itself, beside words or over them, in the theme's ``ink``."""

    def __init__(self, name="", size=16, ink="text_2", parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.show_icon(name, size, ink)

    def show_icon(self, name, size=None, ink=None):
        """Another drawing, or the same in another ink ("" is none)."""
        if name:
            _markup(name)
        self._name = name
        self._size = size or self._size
        self._ink = ink or self._ink
        self.setFixedSize(self._size, self._size)
        self.update()

    def paintEvent(self, _event):
        from .styles import theme_manager

        if self._name:
            painter = QPainter(self)
            ink = theme_manager.palette[self._ink if self.isEnabled() else "text_off"]
            draw_icon(painter, self._name, self.rect(), ink)
            painter.end()


# ---------------------------------------------------------------------------
# The logo
# ---------------------------------------------------------------------------

# With a clear ground (resources/logo.py makes them of assets/icon.png)
_LOGO_SIZES = (16, 22, 24, 32, 48, 64, 128, 256, 512, 1024)


def app_icon():
    """The logo as the icon of the windows: in title bars, the task bar and
    the list of windows, where the desktop has no entry of SolarViewer."""
    logo = QIcon()
    for size in _LOGO_SIZES[:7]:  # (on X11 every window sends all of them)
        logo.addFile(get_resource_path("assets", "logo", f"{size}.png"), QSize(size, size))
    return logo


def logo_pixmap(size, ratio):
    """The logo ``size`` pixels square, for a screen scaled ``ratio`` times."""
    pixels = round(size * ratio)
    larger = next((there for there in _LOGO_SIZES if there >= 2 * pixels), _LOGO_SIZES[-1])
    drawn = QPixmap(get_resource_path("assets", "logo", f"{larger}.png"))
    drawn = drawn.scaled(pixels, pixels, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    drawn.setDevicePixelRatio(ratio)
    return drawn


# ---------------------------------------------------------------------------
# For the style sheet
# ---------------------------------------------------------------------------

# What Qt reads the pictures of the style sheet from, by their addresses: it does
# not copy them, so they are kept here
_resources = {}


def icon_url(name, colour, size=16, stroke=None, box=None):
    """The address a style sheet has the icon ``name`` from, in ``colour``
    ("#rrggbb"): ``image: url({icon_url("check", palette["on_accent"])})``. It
    is one of Qt's resources, in memory: no file of its own for each colour.
    ``box``: the picture is so many pixels square, the icon in its middle."""
    stroke = stroke or _stroke(size)
    address, drawing = f"icon-{name}-{colour.lstrip('#')}-{stroke:g}", _drawing(name, colour, stroke)
    if box:
        rim = 12 * (box / size - 1)  # (of the drawing's grid of 24)
        address = f"{address}-{size}-in-{box}"
        drawing = drawing.replace('viewBox="0 0 24 24"', f'viewBox="{-rim:g} {-rim:g} {24 + 2 * rim:g} {24 + 2 * rim:g}"')
    return svg_url(address, drawing)


def svg_url(name, markup):
    """The address a style sheet has the drawing ``markup`` (an SVG) from,
    known by ``name``: for what is no icon, as the handle of a slider."""
    address = f":/{name}.svg"
    if address not in _resources:
        _resources[address] = _as_resource(address[2:], markup.encode("utf-8"))
    return address


def _as_resource(name, content):
    """Has Qt know the file ``name`` with ``content`` at ":/name". Returns what
    it reads it from, in the form that Qt's own compiler of resources (rcc,
    version 1) writes: a tree of two, the root and the file."""
    spelt = 0
    for letter in name:
        spelt = (spelt << 4) + ord(letter)
        spelt = (spelt ^ ((spelt & 0xF0000000) >> 23)) & 0x0FFFFFFF
    folder, neutral_language = 2, 1
    tree = struct.pack(">IHII", 0, folder, 1, 1) + struct.pack(">IHHHI", 0, 0, 0, neutral_language, 0)
    names = struct.pack(">HI", len(name), spelt) + name.encode("utf-16-be")
    data = struct.pack(">I", len(content)) + content
    qRegisterResourceData(1, tree, names, data)
    return tree, names, data
