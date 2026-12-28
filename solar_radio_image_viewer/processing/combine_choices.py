"""
The rows of the Combine card (ui/combine_card.py) under Side by side and under
Difference: what of these can be made of the image on screen now, each with the
images it takes. What can be made in one picture is in composite_choices.py.
No Qt here.
"""

import re
from datetime import timedelta
from math import inf
from typing import NamedTuple, Optional

from ..utils.words import counted
from .companions import spread
from .composite_choices import (
    A_FILE,
    LOOKING,
    UNITS,
    Choice,
    Option,
    clock_of,
    clocks,
    from_it,
    in_unit,
    listed,
    listed_clocks,
    names_of,
    of_open_images,
    order_of_three,
    three_times,
    whereabouts,
    within,
)
from .differences import Difference, NotAlike, base_for, image_before

COMPOSITE, BESIDE, LESS = PARTS = "composite", "beside", "less"  # of the card
MOST_BESIDE = 6  # images on one page
NO_ROOM = f"A tab has room for {MOST_BESIDE} images: close one of them first"
PLACES = "2", "3", "4", "6"
SIDE_BY_SIDE = {
    "next": "With an image that is open",
    "apart": "The images of this composite",
    "spectrum": "This time at all frequencies",
    "three": "Before, now and after",
    "peak": "Before, peak and after",
    "places": "Empty places",
    "pick": "Pick from all images…",
}
DIFFERENCES = {
    "running": "Minus the image before",
    "over": "Minus the image some time before",
    "base": "Minus the first image",
    "ratio": "Divided by the first image",
    "this": "Minus this image",
    "other": "Minus another image…",
}
AGO = 5, 10, 30, 60, 120, 300, 600, 1800, 3600, 3 * 3600, 12 * 3600, 24 * 3600  # seconds to choose from
AGO_SAID = "Such as 25 s, 3 min or 5 images"
STEP = "at every step"
THE_FIRST = "This is the first image: it begins at the next one"


class Offer(NamedTuple):
    """What one part of the card has to say."""

    rows: tuple = ()  # the Choice of each row that can be made, or may be once more is known
    why: str = ""  # why there are not more
    whole: str = ""  # the same in full, where that is longer
    elsewhere: bool = False  # they may be in another folder
    no_files: str = ""  # why no images can be chosen by hand


def offered(rows):
    """The :class:`Offer` of the composite_choices.choices ``rows``: those that can be
    made, and of the others the reason for the largest group, the frequencies; or for
    all, where none can."""
    there = tuple(row for row in rows if row.possible or row.looking)
    missing = next((row for row in rows if row.elsewhere), None) or (rows[0] if rows and not there else None)
    if missing is None:
        return Offer(there)
    short = missing.said.removesuffix(", and no FREQ_…MHz folders beside it")
    return Offer(there, short, missing.said if short != missing.said else "", missing.elsewhere)


# ------------------------------------------------------------------ side by side


MEASURED = "Once all images are measured"


class Page(NamedTuple):
    """What is on the page of the image on screen already."""

    images: int = 1  # so many
    places: int = 1  # for so many there is room
    apart: tuple = ()  # the names of the images of its composite, which each can have a place


def beside(shown, around=None, page=None, peak="", count=0):
    """The :class:`Offer` of images side by side with the one ``shown``
    (composite_choices.Shown); ``around`` as there, None while it is looked for.
    ``page``: the Page it is on. ``peak``: which image of its series has the highest
    value, "" where nobody can say, None while they are measured. ``count``: so many
    images there are to pick from."""
    page = page or Page()
    rows = [_open(shown, page), _composite_apart(page), *_of_series(shown, around, peak, page), _places(page)]
    if count > 1:
        there = f"All {count:,} images" if count > 2 else "Both images"
        rows.append(Choice("pick", f"{there} of the folder, shown small: select up to {min(count, MOST_BESIDE)}"))
    rows = [row._replace(title=row.title or SIDE_BY_SIDE[row.kind]) for row in rows if row]
    alone = around is not None and not any(row.kind in ("spectrum", "three") for row in rows)
    return Offer(tuple(rows), _why_alone(shown, around) if alone else "", no_files=NO_ROOM if page.images >= MOST_BESIDE else "")


def _why_alone(shown, around):
    """Why the folder has nothing that would stand beside the image by itself."""
    if shown.time is None:
        return "The image does not say when it was taken"
    why = around.why_no_times()
    return why if "only one" in why else "The folder has no image of another time or frequency"


def _open(shown, page):
    """The images that are open in other tabs, whatever they are of."""
    there = {image.path for image in shown.beside}
    shown = shown._replace(open=tuple(image for image in shown.open if image.path not in there))
    if not shown.open or page.images >= MOST_BESIDE:
        return None
    if shown.near is None:
        return Choice("next", LOOKING, looking=True, possible=False)
    options = [option for kind in ("euv", "corona", "radio") for option in of_open_images(shown, kind, own=True)]
    if not options:
        return None
    title = f"With {options[0].name}" if len({option.name for option in options}) == 1 else ""
    return Choice("next", "", title, options=tuple(options), chosen=(0,))


def _composite_apart(page):
    """Each image of the composite on screen in a place of its own."""
    if not 1 < len(page.apart) <= MOST_BESIDE:
        return None
    return Choice("apart", _in_new_tab(listed(page.apart), page))


def _in_new_tab(said, page):
    """``said`` of images that need a page of their own, as there are others on this
    one already."""
    return said if page.images == 1 else f"{said}: in a new tab"


def _of_series(shown, around, peak, page):
    """What the folder has at other frequencies and at other times."""
    if around is None:
        return [Choice(kind, LOOKING, looking=True, possible=False) for kind in ("spectrum", "three")]
    rows, found = [], around.spectrum()
    if len(found) > 1:
        chosen, own = spread(found, around.itself, 4), found.index(around.itself)
        apart = within(max(abs(one.seconds) for one in found))
        rows.append(Choice(
            "spectrum", _in_new_tab(f"Each on its own range, {apart}", page), options=tuple(names_of(found)),
            chosen=tuple(i for i, one in enumerate(found) if one in chosen), always=(own,), most=MOST_BESIDE,
            why_most=f"A tab has room for {MOST_BESIDE} images: untick another one first",
        ))
    if not around.why_no_times():
        rows.append(_three("three", around, page, order_of_three(around)))
        about = around.beside(peak) if peak and peak != around.path else None
        if peak is None:
            rows.append(Choice("peak", MEASURED, looking=True, possible=False))
        elif about is not None and not about.why_no_times():
            rows.append(_three("peak", about, page))
    return rows


def _three(kind, around, page, title=""):
    """Three times of the image that is ``around``."""
    options = []
    for name, found in three_times(around):
        when = ", ".join(listed_clocks(*(around.own.time + timedelta(seconds=one.seconds) for one in found)))
        where = "in one range" if page.images == 1 else "in a new tab"
        options.append(Option(name, f"{when}, {where}", layers=tuple(found)))
    return Choice(kind, "", title, options=tuple(options), chosen=(0,))


def _places(page):
    """Room for images that are opened or dropped there."""
    counts = [count for count in PLACES if int(count) > page.images]
    if not counts:
        return None
    first = next((n for n, count in enumerate(counts) if int(count) > page.places), 0)
    options = tuple(Option(count, "For images that you open or drop there") for count in counts)
    return Choice("places", "", options=options, chosen=(first,))


# ------------------------------------------------------------------ differences


class Stepped(NamedTuple):
    """The images one steps through from the one on screen, and what is taken away
    from them now."""

    count: int = 1  # so many files
    series: object = None  # the series.Series of all of them, None while that is not known
    index: int = 0  # ... and which is on screen
    server: bool = False  # they are on a server: when they were taken is not known
    cube: bool = False  # they are the planes of a cube with several times
    base: str = ""  # the image that was chosen to be taken away, and
    base_name: str = ""  # what it is called
    ago: Optional[Difference] = None  # so long before was asked for the last time


def less(shown, stepped):
    """The :class:`Offer` of the image ``shown`` (composite_choices.Shown) minus another
    one, and those that are ``stepped`` to after it."""
    rows = _of_times(shown, stepped)
    why = "" if rows else "The folder has no other time of this image"
    others = _others(shown, stepped)
    if rows:
        first = _first(shown, stepped)
        divide = [
            Option("The first", "How many times as bright it is", title=DIFFERENCES["ratio"]),
            Option("This image", _from_here(shown), path=shown.path, title="Divided by this image"),
            *(option._replace(title=f"Divided by {option.title or option.name}") for option in others),
            A_FILE._replace(said=QUIET, title="Divided by another image…"),
        ]
        rows += [
            Choice("base", first),
            Choice("ratio", "", options=tuple(divide), chosen=(0,)),
            Choice("this", _from_here(shown)),
        ]
    take = [option._replace(title=f"Minus {option.title or option.name}") for option in others]
    a_file = A_FILE._replace(said=QUIET, title=DIFFERENCES["other"])
    rows.append(Choice("other", QUIET, options=(*take, a_file), chosen=(0,)))
    return Offer(tuple(row._replace(title=row.title or DIFFERENCES[row.kind]) for row in rows), why)


QUIET = "Such as a mean of quiet times"


def _from_here(shown):
    return f"The images you step to are compared with {shown.clock or 'this one'}"


def _others(shown, stepped):
    """An Option for the image that was chosen the last time, and for each of its kind
    that is open."""
    options = {}
    if stepped.base and stepped.base != shown.path:
        name = stepped.base_name
        listed = f"{name}, chosen last"
        options[stepped.base] = Option(name, name, path=stepped.base, listed=listed, title="the image chosen last")
    for image in shown.open:
        if image.kind == shown.kind and image.path != shown.path and image.path not in options:
            when = clock_of(shown, image.time)
            away, where = from_it(shown, image.time), whereabouts(shown, image)
            said = f"{away}, {where}" if away else where[:1].upper() + where[1:]
            name = f"{image.name}, {when}" if when else image.name
            options[image.path] = Option(when or image.name, said, path=image.path, listed=f"{name}, open")
    return list(options.values())


def _of_times(shown, stepped):
    """The rows of the images before it, none where there is no other time."""
    if stepped.series is None:
        if stepped.count < 2 and not stepped.cube:
            return []
        what = "in the list" if stepped.server else "in the cube" if stepped.cube else "in time"
        return [Choice("running", f"The one before it {what}, {STEP}"), _some_before(shown, stepped)]
    series, index = stepped.series, stepped.index
    if len(series.times(series.frequency_of(index))) < 2 and not stepped.cube:
        return []
    if stepped.cube:
        return [Choice("running", f"The time before it in the cube, {STEP}"), _some_before(shown, stepped)]
    there, why = _found(stepped, Difference("running"))
    said = THE_FIRST if there is None else _times_of(shown, there) or f"The one before it in time, {STEP}"
    return [Choice("running", said), _some_before(shown, stepped)]


def _times_of(shown, there):
    """What the difference is now, and how it goes on; "" if one has no time."""
    if not (shown.time and there.time):
        return ""
    return f"{' minus '.join(clocks(shown.time, there.time))}, and so on"


def _found(stepped, asked):
    """(the Frame of the image that the one on screen is compared with, None if there
    is none; why not)."""
    series, index = stepped.series, stepped.index
    try:
        path = image_before(series, index, asked) if asked else base_for(series, index, "")
    except NotAlike as e:
        return None, str(e)
    return series.frames[series.index_of(path)], ""


def _first(shown, stepped):
    """What is said of the first image in time."""
    if stepped.series is None or stepped.cube:
        return f"The first {'in the list' if stepped.server else 'in the cube' if stepped.cube else 'in time'}, {STEP}"
    first, _why = _found(stepped, None)
    if first is None or first.path == stepped.series.frames[stepped.index].path:
        return THE_FIRST
    if not first.time:
        return f"The first in time, {STEP}"
    return f"{clocks(first.time, shown.time or first.time)[0]}, the first in time, {STEP}"


def _some_before(shown, stepped):
    """The images a round time back, as far as there are some so long before; first
    what was asked for the last time."""
    row = Choice("over", "", typed=True, chosen=(0,))
    if stepped.server or stepped.series is None and not stepped.cube:  # (when they were taken is not known)
        steps = [stepped.ago] if stepped.ago and stepped.ago.steps > 1 else []
        steps += [Difference("running", steps=count) for count in (2, 5, 10) if count < stepped.count]
        steps = steps or [Difference("running", steps=2)]
        return row._replace(options=tuple(Option(ago_text(one), so_far(one, " in the list")) for one in dict.fromkeys(steps)))
    if stepped.cube:
        asked = [Difference("running", seconds=float(seconds)) for seconds in AGO[1:6]]
        asked = [stepped.ago, *asked] if stepped.ago else asked
        return row._replace(options=tuple(Option(ago_text(one), so_far(one, " in the cube")) for one in dict.fromkeys(asked)))
    series = stepped.series
    when = [series.frames[i].time for i in series.times(series.frequency_of(stepped.index)) if series.frames[i].time]
    span = (max(when) - min(when)).total_seconds() if when else 0
    asked = [Difference("running", seconds=float(seconds)) for seconds in AGO if seconds <= span]
    asked = asked or [Difference("running", steps=2)]
    options, before = [], _found(stepped, Difference("running"))[0]
    seen = {before.path} if before is not None else set()  # (that is the row above)
    for one in dict.fromkeys([stepped.ago, *asked] if stepped.ago else asked):
        there, _why = _found(stepped, one)
        since = (shown.time - min(when)).total_seconds() if shown.time and when else 0
        if one != stepped.ago and (there.path in seen if there is not None else one.seconds < since):
            continue  # (what another row or option gives, or there is none so long before)
        if there is not None:
            seen.add(there.path)
        options.append(Option(ago_text(one), _said_of(shown, there, one)))
    if not options:
        two = Difference("running", steps=2)
        options = [Option(ago_text(two), _said_of(shown, _found(stepped, two)[0], two))]
    return row._replace(options=tuple(options))


def so_far(asked, where=""):
    """What is said beside a box that has how far before the image another one is."""
    return f"So {'long' if asked.seconds else 'many'} before it{where}, {STEP}"


def _said_of(shown, there, asked):
    if there is None:
        return f"From {ago_text(asked)} after the first{' image' if asked.seconds else ' one'} on"
    return _times_of(shown, there) or so_far(asked)


def ago_text(asked):
    """How far back a running difference goes: "10 s", "1.5 min", "5 images"."""
    if not asked.seconds:
        return counted(asked.steps, "image")
    for size, unit in UNITS[:-1]:
        count = round(asked.seconds / size, 1)
        if count >= 1 and abs(count * size - asked.seconds) < 1e-6:
            return in_unit(count, unit)
    return f"{asked.seconds:g} s"


_AGO = re.compile(r"\s*(\d+(?:[.,]\d+)?)\s*([a-z]*)\s*(?:before|ago|back|earlier)?\s*", re.IGNORECASE)
_UNITS = {
    "": 1, "s": 1, "sec": 1, "second": 1, "seconds": 1, "m": 60, "min": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hour": 3600, "hours": 3600, "d": 86400, "day": 86400, "days": 86400,
}
LEAST, MOST = 0.1, 1e7  # seconds back
MOST_IMAGES = 99999


def ago_from(text):
    """The running Difference that goes back as far as ``text`` says, "25 s", "3 min",
    "5 images"; None of what says no time."""
    found = _AGO.fullmatch(text)
    if not found:
        return None
    number, unit = float(found[1].replace(",", ".")), found[2].lower()
    if unit in ("image", "images", "img", "frame", "frames"):
        return Difference("running", steps=int(number)) if number == int(number) and 1 <= number <= MOST_IMAGES else None
    seconds = number * _UNITS.get(unit, inf)
    return Difference("running", seconds=round(seconds, 1)) if LEAST <= seconds <= MOST else None
