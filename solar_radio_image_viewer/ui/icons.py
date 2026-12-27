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

16 pixels in buttons, rows and menus, 20 on tools, 14 for chevrons and small
marks, 32 where there is nothing else yet.

One drawing has one meaning, and a meaning always the same drawing:

  folder-open  Open..., a file to choose    folder       a folder
  image        an image, a file of one      images       several, a folder of images
  spectrum     a dynamic spectrum           app-window   a session
  server       a server                     laptop       this computer
  history      what was there last          download     Get data, a download
  save         Save...                      copy         Copy
  search       find                         filter       only some of them
  x            close, take away             trash-2      delete
  plus         add, closer                  minus        farther
  settings-2   the settings of one thing    ellipsis     more
  info, circle-check, triangle-alert, circle-alert, circle-help: news, done, look, wrong, a question
  hand, region, region-ellipse, ruler, profile, pencil: the tools
  maximize     the whole image              sun          the Sun, a zoom to it
  zoom-in, zoom-out                         refresh-cw   read or ask again
  beam, solar-disk, solar-grid, coordinate-grid, contours, scale-bar: on the picture
  blend        a composite                  columns-2    side by side
  diff         a difference                 link-2       follow each other (link-2-off: do not)
  square, columns-2, grid-2x2, grid-3x2: 1, 2, 4 and 6 images on a page
  play, pause, chevron-left, chevron-right, chevron-first, chevron-last: through images and days
  layout-grid  all images                   eye, eye-off shown, hidden
  chart-line   a curve in time              film         a video
  activity     Solar activity               telescope    Images of the Sun (Helioviewer)
  clock        a time                       calendar     a day
  sparkles     What's new                   check        chosen
"""

import os
import struct
from functools import lru_cache

from PyQt5.QtCore import QByteArray, QPointF, QRectF, QSize, Qt, qRegisterResourceData
from PyQt5.QtGui import QIcon, QIconEngine, QPainter, QPixmap
from PyQt5.QtWidgets import QPushButton, QSizePolicy, QWidget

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


@lru_cache(maxsize=None)
def icon_pixmap(name, size, colour, stroke=None, ratio=2):
    """The icon ``name`` ("ruler") drawn ``size`` pixels square in ``colour``
    ("#rrggbb"), for a screen scaled ``ratio`` times. (``stroke``: how wide its
    lines are on the grid of 24, if not as the size wants it.)"""
    from PyQt5.QtSvg import QSvgRenderer

    pixels = max(1, round(size * ratio))
    pixmap = QPixmap(pixels, pixels)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    markup = _drawing(name, colour, stroke or _stroke(size))
    QSvgRenderer(QByteArray(markup.encode("utf-8"))).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def draw_icon(painter, name, rect, colour):
    """``name`` in ``colour`` ("#rrggbb") in the middle of ``rect``, as large
    as its shorter side: for a widget or a row that paints itself."""
    rect = QRectF(rect)
    size = min(rect.width(), rect.height())
    pixmap = icon_pixmap(name, size, colour, ratio=painter.device().devicePixelRatioF())
    # (put on whole pixels of the screen, not smoothed over two)
    smooth = painter.testRenderHint(QPainter.SmoothPixmapTransform)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
    painter.drawPixmap(QPointF(rect.center().x() - size / 2, rect.center().y() - size / 2), pixmap)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, smooth)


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
        # (``size`` is in the screen's pixels: the stroke goes by the size in the window)
        pixels = max(1, min(size.width(), size.height()))
        return icon_pixmap(name, pixels, theme_manager.palette[token], _stroke(drawn_for), 1)

    def paint(self, painter, rect, mode, state):
        ratio = painter.device().devicePixelRatioF()
        pixels = round(min(rect.width(), rect.height()) * ratio)
        pixmap = QPixmap(self.pixmap(QSize(pixels, pixels), mode, state))
        pixmap.setDevicePixelRatio(ratio)
        middle, half = QRectF(rect).center(), pixels / ratio / 2
        painter.drawPixmap(QPointF(middle.x() - half, middle.y() - half), pixmap)

    def clone(self):
        return _Engine(*self._what)


def icon(name, size=16, ink="text_2", on="accent_text", over="text"):
    """A QIcon of ``name``, to be drawn ``size`` pixels large in the theme's
    colours (the names of tokens in ui.styles): ``ink``, ``over`` under the
    pointer, ``on`` while its button is checked or its row chosen, and the
    colour of greyed text while it is disabled."""
    return _icon(name, size, ink, on, over)


@lru_cache(maxsize=None)
def _icon(name, size, *inks):
    from .styles import theme_manager

    _markup(name)  # (a name there is not is told here, not while Qt paints)
    for token in inks:
        theme_manager.palette[token]
    return QIcon(_Engine(name, size, *inks))


def set_icon(button, name, size=16, ink="text_2", on="accent_text"):
    """``button`` (or an action) has the icon ``name`` from now on. It follows
    the theme by itself."""
    # (what is under the pointer is brighter; a push button is that for Qt while it has the keys)
    still = isinstance(button, QPushButton) or ink not in ("text_2", "text_3")
    button.setIcon(icon(name, size, ink, on, ink if still else "text"))
    if hasattr(button, "setIconSize"):
        button.setIconSize(QSize(size, size))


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


# ---------------------------------------------------------------------------
# For the style sheet
# ---------------------------------------------------------------------------

# What Qt reads the pictures of the style sheet from, by their addresses: it does
# not copy them, so they are kept here
_resources = {}


def icon_url(name, colour, size=16, stroke=None):
    """The address a style sheet has the icon ``name`` from, in ``colour``
    ("#rrggbb"): ``image: url({icon_url("check", palette["on_accent"])})``. It
    is one of Qt's resources, in memory: no file of its own for each colour."""
    stroke = stroke or _stroke(size)
    return svg_url(f"icon-{name}-{colour.lstrip('#')}-{stroke:g}", _drawing(name, colour, stroke))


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


# ---------------------------------------------------------------------------
# The names of 1.4's pictures, for as long as somebody asks for one
# ---------------------------------------------------------------------------

_OLD_NAMES = {
    "add_tab_default": "plus",
    "composite": "blend",
    "ellipse_selection": "region-ellipse",
    "eye_off": "eye-off",
    "fd_back": "chevron-left",
    "fd_folder": "folder-open",
    "fd_forward": "chevron-right",
    "fd_list": "list",
    "gear_off": "settings-2",
    "gear_on": "settings-2",
    "icons8-info-90": "info",
    "layout_grid": "grid-2x2",
    "layout_single": "square",
    "layout_six": "grid-3x2",
    "layout_two": "columns-2",
    "link": "link-2",
    "link_off": "link-2-off",
    "overview": "layout-grid",
    "pan": "hand",
    "pane_close": "x",
    "rectangle_selection": "region",
    "reset": "maximize",
    "sliders": "sliders-horizontal",
    "spinbox_down": "chevron-down",
    "spinbox_up": "chevron-up",
    "start_download": "download",
    "start_image": "image",
    "start_last": "history",
    "start_new": "sparkles",
    "start_server": "server",
    "start_session": "app-window",
    "start_spectrum": "spectrum",
    "sun": "telescope",
    "tab_list": "chevron-down",
    "tick": "check",
    "zoom_60arcmin": "sun",
    "zoom_in": "zoom-in",
    "zoom_out": "zoom-out",
}
# (those that say something by being brighter or in the accent)
_OLD_INKS = {"gear_on": "text", "gear_off": "text_3", "tick": "accent_text"}


def launcher_icon(icon_name, size=16):
    """The icon that a picture of 1.4 ("zoom_in.png") has become."""
    stem = icon_name.rsplit(".", 1)[0]
    return icon(_OLD_NAMES.get(stem, stem), size, _OLD_INKS.get(stem, "text_2"))


themed_icon = launcher_icon  # (``QIcon(themed_icon(name))`` is a copy of it)


def painted_icon(pixmap):
    """A QIcon of a ``pixmap`` the application painted itself (a colour, a
    calendar), which fades when its control is disabled: Qt's own idea of it
    stands out of the greyed words beside it."""
    drawn = QIcon(pixmap)
    drawn.addPixmap(_greyed(pixmap), QIcon.Disabled)
    return drawn


def _greyed(pixmap):
    """``pixmap``, fainter."""
    greyed = QPixmap(pixmap.size())
    # (on a scaled screen the picture has more pixels than its size says: a
    # copy that did not know would have it small, in its corner)
    greyed.setDevicePixelRatio(pixmap.devicePixelRatio())
    greyed.fill(Qt.transparent)
    painter = QPainter(greyed)
    painter.setOpacity(0.4)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return greyed


_TRANSPORT = {
    "first": "chevron-first", "previous": "chevron-left", "next": "chevron-right", "last": "chevron-last",
}


def transport_icon(kind, palette, ink="text"):
    """The icon of a playback button (``first``, ``previous``, ``play``,
    ``pause``, ``next``, ``last``)."""
    names = {"text_strong": "text", "highlight_text": "on_accent"}
    return icon(_TRANSPORT.get(kind, kind), 16, names.get(ink, ink))
