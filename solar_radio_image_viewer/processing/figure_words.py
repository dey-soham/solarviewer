"""
What a figure of many images says of them: once what they have in common, over
them all or along an edge, and in the corner of each what tells it apart.

What it goes by are the facts in the title of each image, as the window writes
that (RenderingMixin._title_and_time): when it was taken, its frequency or what
took it, its plane, its Stokes product. No Qt here.
"""

import re
from typing import NamedTuple

TIME = re.compile(r"(\d{4}-\d\d-\d\d) (\d\d:\d\d.*) UT")
CLOCK = re.compile(r"\d\d:\d\d")
FRACTION = re.compile(r"(:\d\d)\.\d+")


class Said(NamedTuple):
    """``title``: what is said of all of them; ``corners``: of each, the facts
    in its corner; ``heads`` and ``sides``: of the columns and the rows, "" for
    one whose images have nothing in common."""

    title: str
    corners: tuple
    heads: tuple = ()
    sides: tuple = ()


def told_apart(titles):
    """The :class:`Said` of images whose ``titles`` are these, each a list of
    facts."""
    common, own = _parts(titles)
    return Said(common, tuple(own))


def by_row_and_column(titles, places):
    """The :class:`Said` of images that stand at ``places`` (row, column), of
    which a column has those of one time, and a row those alike otherwise: that
    is said at the edges. A time that not all of a column have stays with them."""
    common, own = _parts(titles)
    rows, columns = (sorted({place[at] for place in places}) for at in (0, 1))

    def shared(at, line, wanted):
        """What all the images of a row or column say, of what is ``wanted``."""
        facts = [facts for facts, place in zip(own, places) if place[at] == line]
        return tuple(fact for fact in facts[0] if wanted(fact) and all(fact in others for others in facts))

    heads = {column: shared(1, column, CLOCK.match) for column in columns}
    sides = {row: shared(0, row, lambda fact: not CLOCK.match(fact)) for row in rows}
    corners = tuple(
        tuple(fact for fact in facts if fact not in heads[column] + sides[row])
        for facts, (row, column) in zip(own, places)
    )
    return Said(common, corners, *(tuple(" · ".join(facts) for facts in edge.values()) for edge in (heads, sides)))


def _parts(titles):
    """(what all the ``titles`` say, as one text; the facts that each says
    besides). Of a time the day is said once if it is the same, and no more
    digits than tell the images apart."""
    common = _in_common(titles)
    own = [tuple(fact for fact in title if fact not in common) for title in titles]
    times = [[match for match in map(TIME.fullmatch, facts) if match] for facts in own]
    days = {match[1] for found in times for match in found}
    if not (all(times) and len(days) == 1):
        return " · ".join(common), own
    own = [tuple(match[2] if (match := TIME.fullmatch(fact)) else fact for fact in facts) for facts in own]
    short = [tuple(FRACTION.sub(r"\1", fact) if CLOCK.match(fact) else fact for fact in facts) for facts in own]
    if len(set(short)) == len(set(own)):
        own = short
    # (taken within the same second, at several frequencies)
    same = _in_common(own)
    own = [tuple(fact for fact in facts if fact not in same) for facts in own]
    return " · ".join([" ".join([*days, *same, "UT"]), *common]), own


def _in_common(titles):
    return [fact for fact in titles[0] if all(fact in title for title in titles)]
