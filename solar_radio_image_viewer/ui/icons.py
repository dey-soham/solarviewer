"""
Paths to package resources (icons, fonts), and the icons.

The icons of 2.0 are one family, a file each in ``assets/icons``: Lucide's
(lucide.dev, ISC licence, beside them) and our own on the same grid of 24.
They have no colour of their own: :func:`icon` draws one in the inks of the
theme, :func:`set_icon` keeps a button's in step with the theme.
"""

import os
from functools import lru_cache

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
def icon_pixmap(name, size, colour, stroke=None, ratio=2):
    """The icon ``name`` ("ruler") drawn ``size`` pixels square in ``colour``
    ("#rrggbb"), sharp on a screen scaled ``ratio`` times."""
    from PyQt5.QtCore import QByteArray, Qt
    from PyQt5.QtGui import QPainter, QPixmap
    from PyQt5.QtSvg import QSvgRenderer

    with open(get_resource_path("assets", "icons", f"{name}.svg"), encoding="utf-8") as handle:
        markup = handle.read()
    if stroke is None:
        stroke = next((width for pixels, width in _STROKES if size <= pixels), 1.5)
    markup = markup.replace("#000000", colour).replace('stroke-width="2"', f'stroke-width="{stroke:g}"')
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(QByteArray(markup.encode("utf-8"))).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def icon(name, size=16, ink="text_2", on="accent_text"):
    """A QIcon of ``name`` in the theme's colours (the names of tokens in
    ui.styles): ``ink``, ``on`` while its button is checked, and the colour of
    greyed text while it is disabled."""
    from PyQt5.QtGui import QIcon

    from .styles import theme_manager

    palette = theme_manager.palette
    drawn = QIcon()
    for ratio in (1, 2, 3):
        normal = icon_pixmap(name, size, palette[ink], ratio=ratio)
        off = icon_pixmap(name, size, palette["text_off"], ratio=ratio)
        chosen = icon_pixmap(name, size, palette[on], ratio=ratio)
        for state, pixmap in ((QIcon.Off, normal), (QIcon.On, chosen)):
            drawn.addPixmap(pixmap, QIcon.Normal, state)
            drawn.addPixmap(off, QIcon.Disabled, state)
    return drawn


def set_icon(button, name, size=16, ink="text_2", on="accent_text"):
    """``button`` (or an action) has the icon ``name`` from now on, drawn anew
    whenever the theme changes. Given another name, it changes to that."""
    from PyQt5.QtCore import QSize

    from .styles import themed

    first = getattr(button, "_icon_named", None) is None
    button._icon_named = (name, size, ink, on)

    def draw(_palette=None):
        name, size, ink, on = button._icon_named
        button.setIcon(icon(name, size, ink, on))
        if hasattr(button, "setIconSize"):
            button.setIconSize(QSize(size, size))

    if first:
        themed(button, draw)
    else:
        draw()


def themed_icon(icon_name):
    """Get the full resource path for a theme-appropriate icon.

    Args:
        icon_name: Base icon filename (e.g., 'settings.png')

    Returns:
        Full resource path to the appropriate icon
    """
    from .styles import get_icon_path

    themed_name = get_icon_path(icon_name)
    return get_resource_path(f"assets/{themed_name}")


def launcher_icon(icon_name, size=16):
    """A QIcon of the theme's ``icon_name`` that also greys when its
    button is disabled (Qt draws a vector icon the same either way): it is
    redrawn in the palette's disabled colour, like disabled text."""
    return _drawn_icon(themed_icon(icon_name), size, _disabled_colour())


@lru_cache(maxsize=None)
def _drawn_icon(path, size, disabled):
    """The icon of ``launcher_icon``, drawn once for all the buttons it is
    on: a tab has some forty."""
    from PyQt5.QtGui import QIcon

    if path.endswith(".svg"):
        # Built from pixmaps alone: an icon read from the SVG file would
        # draw the file afresh for any size it has no pixmap for, with
        # Qt's own idea of disabled
        icon = QIcon()
        for pixels in (size, size * 2):
            normal = _svg_pixmap(path, pixels)
            greyed = _svg_pixmap(path, pixels, disabled)
            if normal is None or greyed is None:
                break
            icon.addPixmap(normal, QIcon.Normal)
            icon.addPixmap(greyed, QIcon.Disabled)
        if not icon.isNull():
            return icon
    icon = QIcon(path)
    icon.addPixmap(_greyed(icon.pixmap(size * 2, size * 2), disabled), QIcon.Disabled)
    return icon


def painted_icon(pixmap):
    """A QIcon of a ``pixmap`` the application painted itself (a colour, a
    calendar), which fades when its control is disabled, as launcher_icon's
    do: Qt's own idea of it stands out of the greyed words beside it."""
    from PyQt5.QtGui import QIcon

    icon = QIcon(pixmap)
    icon.addPixmap(_greyed(pixmap), QIcon.Disabled)
    return icon


def _greyed(pixmap, colour=None):
    """``pixmap`` all in one ``colour``, or without one in its own, fainter."""
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QColor, QPainter, QPixmap

    greyed = QPixmap(pixmap.size())
    # (on a scaled screen the picture has more pixels than its size says: a
    # copy that did not know would have it small, in its corner)
    greyed.setDevicePixelRatio(pixmap.devicePixelRatio())
    greyed.fill(Qt.transparent)
    painter = QPainter(greyed)
    painter.setOpacity(1 if colour else 0.4)
    painter.drawPixmap(0, 0, pixmap)
    if colour:
        painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
        painter.fillRect(greyed.rect(), QColor(colour))
    painter.end()
    return greyed


def _disabled_colour():
    from .styles import theme_manager

    return theme_manager.palette["disabled"]


def _svg_pixmap(path, size, colour=None):
    """The SVG at ``path`` drawn ``size`` pixels square, every colour in
    it replaced by ``colour`` when one is given; None if it cannot be
    drawn."""
    import re

    from PyQt5.QtCore import QByteArray, Qt
    from PyQt5.QtGui import QPainter, QPixmap

    try:
        from PyQt5.QtSvg import QSvgRenderer

        with open(path, encoding="utf-8") as handle:
            markup = handle.read()
    except (ImportError, OSError):
        return None
    if colour:
        markup = re.sub(r"#[0-9a-fA-F]{3,8}\b", colour, markup)
    renderer = QSvgRenderer(QByteArray(markup.encode("utf-8")))
    if not renderer.isValid():
        return None
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    renderer.render(painter)
    painter.end()
    return pixmap


# The playback buttons' shapes on a 16 px square: filled polygons
_BAR_LEFT = ((3, 3), (5, 3), (5, 13), (3, 13))
_BAR_RIGHT = ((11, 3), (13, 3), (13, 13), (11, 13))
TRANSPORT_SHAPES = {
    "first": (_BAR_LEFT, ((13, 3), (6, 8), (13, 13))),
    "previous": (((12, 3), (4, 8), (12, 13)),),
    "play": (((4, 2.5), (13, 8), (4, 13.5)),),
    "pause": (((4, 3), (7, 3), (7, 13), (4, 13)), ((9, 3), (12, 3), (12, 13), (9, 13))),
    "next": (((4, 3), (12, 8), (4, 13)),),
    "last": (((3, 3), (10, 8), (3, 13)), _BAR_RIGHT),
}


def transport_icon(kind, palette, ink="text_strong"):
    """The icon of a playback button (``first``, ``previous``, ``play``,
    ``pause``, ``next``, ``last``) in the theme's colours (``ink`` of its
    palette), greyed when its button is disabled. Painted, so it follows a
    theme change when asked again."""
    from PyQt5.QtCore import QPointF, Qt
    from PyQt5.QtGui import QColor, QIcon, QPainter, QPixmap, QPolygonF

    icon = QIcon()
    for mode, key in ((QIcon.Normal, ink), (QIcon.Disabled, "disabled")):
        for scale in (1, 2):
            pixmap = QPixmap(16 * scale, 16 * scale)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.scale(scale, scale)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette[key]))
            for shape in TRANSPORT_SHAPES[kind]:
                painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in shape]))
            painter.end()
            icon.addPixmap(pixmap, mode)
    return icon
