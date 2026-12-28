"""
Where the names of places marked on an image stand, so that each can be read and
one sees which place it is of. All of it in pixels of the screen, without Qt; a
box is (x0, y0, x1, y1).
"""

import math

ROUNDS = 3  # how often each name looks for its place, the others being where they are by then
STARTS = 6  # and in how many orders


def _around(ring, size, room):
    """The boxes a name of this ``size`` can have ``room`` away from its ``ring``
    (x, y, radius), the best first: right of it, left, over, under, aslant."""
    (x, y, radius), (width, height) = ring, size
    apart = radius + room
    aslant = 0.7 * apart  # (the ring is as far away at a corner)
    corners = (
        (x + apart, y - height / 2), (x - apart - width, y - height / 2),
        (x - width / 2, y + apart), (x - width / 2, y - apart - height),
        (x + aslant, y + aslant), (x + aslant, y - aslant - height),
        (x - aslant - width, y + aslant), (x - aslant - width, y - aslant - height),
    )
    return [(x0, y0, x0 + width, y0 + height) for x0, y0 in corners]


def _common(one, other):
    """The area that two boxes have in common."""
    across, up = (min(one[n + 2], other[n + 2]) - max(one[n], other[n]) for n in (0, 1))
    return max(across, 0) * max(up, 0)


def _away(box, ring):
    """How far the middle of ``ring`` is from ``box``."""
    x, y, _radius = ring
    return math.hypot(max(box[0] - x, x - box[2], 0), max(box[1] - y, y - box[3], 0))


def boxes_for_names(rings, sizes, view, taken=(), room=0):
    """The boxes for the names of ``rings``, each (x, y, radius), that need these
    ``sizes`` (width, height): in the box ``view``, beside what is there already in
    the boxes ``taken``, and none nearer to another ring than to its own, as far as
    that can be."""
    own = [(x - radius, y - radius, x + radius, y + radius) for x, y, radius in rings]
    sides = [_around(ring, size, room) for ring, size in zip(rings, sizes)]

    def cost(box, n, boxes):
        area = (box[2] - box[0]) * (box[3] - box[1])
        others = [*taken, *own[:n], *own[n + 1:], *(boxes[m] for m in boxes if m != n)]
        strays = any(_away(box, ring) < _away(box, rings[n]) for ring in rings[:n] + rings[n + 1:])
        return round(area - _common(box, view) + sum(_common(box, other) for other in others) + strays * area / 2, 3)

    # (Which one looks for its place first makes a difference: the best of these goes)
    found = []
    for first in range(min(len(rings), STARTS)):
        boxes = {}
        for _round in range(ROUNDS):
            for n in (*range(first, len(rings)), *range(first)):
                boxes[n] = min(sides[n], key=lambda box: cost(box, n, boxes))
        found.append((sum(cost(box, n, boxes) for n, box in boxes.items()), first, boxes))
    return [box for _n, box in sorted(min(found)[2].items())]
