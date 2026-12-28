"""
Where a small icon is put, so that its lines are sharp.

A line is a little wider than a pixel at the sizes of buttons. Drawn between
two pixels it is two grey ones; on one it is one bright one. So a drawing is
moved by a part of a pixel, to where most of its upright lines, and most of its
level ones, fill a pixel each.
"""

import re
from functools import lru_cache
from math import sqrt

_NUMBERS = re.compile(r"-?(?:\d*\.\d+|\d+)")
# How many numbers a command of a path takes ("a": radii, turn, two flags, end)
_TAKES = {"m": 2, "l": 2, "h": 1, "v": 1, "t": 2, "s": 4, "q": 4, "c": 6, "a": 7}


@lru_cache(maxsize=None)
def straight_lines(markup):
    """The upright lines of an SVG's drawing, as (x, length), and its level
    ones, as (y, length), both in the units of its grid. (The ends of a
    slanting line count as short ones: where two meet is a pixel too.)"""
    upright, level = [], []

    def line(x0, y0, x1, y1):
        if x0 == x1:
            upright.append((x0, abs(y1 - y0)))
        elif y0 == y1:
            level.append((y0, abs(x1 - x0)))
        else:
            upright.extend(((x0, 0.5), (x1, 0.5)))
            level.extend(((y0, 0.5), (y1, 0.5)))

    for shape, attributes in re.findall(r"<(\w+)([^>]*)", markup):
        given = dict(re.findall(r'([\w-]+)="([^"]*)"', attributes))
        if shape == "path":
            _path_lines(given["d"], line)
        elif shape in ("polyline", "polygon"):
            _path_lines("M" + given["points"] + ("z" if shape == "polygon" else ""), line)
        elif shape == "line":
            line(*(float(given[end]) for end in ("x1", "y1", "x2", "y2")))
        elif shape == "rect":
            x, y, width, height = (float(given[side]) for side in ("x", "y", "width", "height"))
            round_corner = float(given.get("rx", 0))
            for side in (x, x + width):
                upright.append((side, height - 2 * round_corner))
            for side in (y, y + height):
                level.append((side, width - 2 * round_corner))
        elif shape in ("circle", "ellipse") and "transform" not in given:
            # (at its four ends it is nearly straight, for as long as it leaves them by less than a third of a unit)
            x, y = float(given["cx"]), float(given["cy"])
            across, down = (float(given.get(radius, given.get("r", 0))) for radius in ("rx", "ry"))
            for side in (x - across, x + across):
                upright.append((side, 1.6 * down / sqrt(across)))
            for side in (y - down, y + down):
                level.append((side, 1.6 * across / sqrt(down)))
    return upright, level


def _path_lines(path, line):
    """Calls ``line`` for each straight part of the SVG ``path``."""
    x = y = 0.0
    start = x, y
    for command, rest in re.findall(r"([a-zA-Z])([^a-zA-Z]*)", path):
        kind, numbers = command.lower(), [float(number) for number in _NUMBERS.findall(rest)]
        if kind == "z":
            line(x, y, *start)
            x, y = start
            continue
        for at in range(0, len(numbers), _TAKES[kind]):
            end = numbers[at:at + _TAKES[kind]][-2:]
            from_x, from_y = (x, y) if command.islower() else (0, 0)
            if kind == "h":
                end = end[0] + from_x, y
            elif kind == "v":
                end = x, end[0] + from_y
            else:
                end = end[0] + from_x, end[1] + from_y
            if kind == "m" and at == 0:
                start = end
            elif kind in "mlhv":
                line(x, y, *end)
            x, y = end


def _filled(place, width):
    """How well a line of ``width`` with its middle at ``place`` (both in
    pixels) fills whole pixels: the squares of what it covers of each."""
    first, last = place - width / 2, place + width / 2
    return sum(
        max(0.0, min(last, pixel + 1) - max(first, pixel)) ** 2 for pixel in range(int(first) - 1, int(last) + 2)
    )


@lru_cache(maxsize=None)
def best_move(markup, pixels, stroke):
    """By how much to move the drawing ``markup`` (on a grid of 24, its lines
    ``stroke`` wide) to the right and down, in pixels, when it is drawn
    ``pixels`` wide: 0, 0.25 or 0.5."""
    unit = pixels / 24

    def best(lines):
        def sharpness(move):
            return sum(length * _filled(place * unit + move, stroke * unit) for place, length in lines)

        move = max((0.25, 0.5), key=sharpness)
        return move if sharpness(move) > 1.02 * sharpness(0) else 0.0

    upright, level = straight_lines(markup)
    return best(upright), best(level)
