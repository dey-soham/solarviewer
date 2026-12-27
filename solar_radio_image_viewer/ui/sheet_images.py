"""
The small drawings that the style sheet puts into controls: the arrow of a list,
the tick of a box, the handle of a slider, the signs of Qt's own dialogs.

A style sheet takes a picture from a file only, and a file has the colours it was
drawn in. So these are drawn from the icons of the family (``assets/icons``) in
the colours of the palette, and kept in memory as files of Qt's resources
(":/sheet/…"): no pair of files for the two themes, sharp at any scale.
"""

import struct

from PyQt5.QtCore import qRegisterResourceData

from .icons import _STROKES, get_resource_path

# What Qt reads the drawings from, by their names: it does not copy them, so
# they have to stay
_kept = {}

# What is no icon, on a ground of (width, height) pixels; {0}, {1}, {2} are colours
_SHAPES = {
    # the dot of a round button
    "dot": ((14, 14), '<circle cx="7" cy="7" r="3" fill="{0}"/>'),
    # a slider's handle, with what is round it under the pointer and pressed
    "handle": ((24, 24), '<circle cx="12" cy="12" r="6.5" fill="{0}" stroke="{1}"/>'),
    "handle-over": (
        (24, 24),
        '<circle cx="12" cy="12" r="12" fill="{2}" fill-opacity="0.22"/>'
        '<circle cx="12" cy="12" r="6.5" fill="{0}" stroke="{1}"/>',
    ),
    "handle-pressed": (
        (24, 24),
        '<circle cx="12" cy="12" r="12" fill="{2}" fill-opacity="0.32"/>'
        '<circle cx="12" cy="12" r="6.5" fill="{0}" stroke="{1}"/>',
    ),
    # the knob of a switch, on the track its rule draws
    "knob-off": ((32, 18), '<circle cx="9" cy="9" r="6.5" fill="{0}"/>'),
    "knob-on": ((32, 18), '<circle cx="23" cy="9" r="6.5" fill="{0}"/>'),
}


def icon_url(name, colour, size=16, stroke=None):
    """The address, for ``image: url(...)`` in the style sheet, of the icon
    ``name`` ("chevron-down") in ``colour`` ("#rrggbb"), to be drawn ``size``
    pixels large (its lines are ``stroke`` wide on the icons' grid of 24, if not
    as the size wants them)."""
    stroke = stroke or next((width for pixels, width in _STROKES if size <= pixels), _STROKES[-1][1])

    def draw():
        with open(get_resource_path("assets", "icons", f"{name}.svg"), encoding="utf-8") as handle:
            markup = handle.read()
        return markup.replace("#000000", colour).replace('stroke-width="2"', f'stroke-width="{stroke:g}"')

    return _address(f"{name}_{colour[1:]}_{stroke:g}.svg", draw)


def shape_url(name, *colours):
    """The address of one of the shapes above, in its ``colours``."""

    def draw():
        (width, height), inside = _SHAPES[name]
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" '
            f'height="{height}">{inside.format(*colours)}</svg>'
        )

    return _address("_".join([name, *(colour[1:] for colour in colours)]) + ".svg", draw)


def _address(name, draw):
    if name not in _kept:
        _kept[name] = _registered(name, draw().encode("utf-8"))
    return f":/sheet/{name}"


def _registered(name, content):
    """``content`` given to Qt as the file ``name`` in the folder ":/sheet", in
    the format its own compiler of resources (rcc) writes: a tree of nodes, the
    names in it, the files."""
    names = b""
    places = []
    for text in ("sheet", name):
        places.append(len(names))
        letters = text.encode("utf-16-be")
        names += struct.pack(">HI", len(letters) // 2, _hash(text)) + letters
    folder = 2
    tree = (
        struct.pack(">IHII", 0, folder, 1, 1)  # (the root: one thing in it, the node 1)
        + struct.pack(">IHII", places[0], folder, 1, 2)
        + struct.pack(">IHHHI", places[1], 0, 0, 1, 0)  # (a file, of no country and language)
    )
    data = struct.pack(">I", len(content)) + content
    qRegisterResourceData(1, tree, names, data)
    return tree, names, data


def _hash(text):
    """Qt's hash of a name (qt_hash), by which it finds one."""
    value = 0
    for letter in text:
        value = (value << 4) + ord(letter)
        value = (value ^ ((value & 0xF0000000) >> 23)) & 0x0FFFFFFF
    return value
