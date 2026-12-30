"""
What is typed to find one of many images: its number, its time, a frequency or a
part of its name. Read here, without a window, for the card that asks for it
(dialogs/find_image.py) and for the fields of the page Time. And which files of a
folder are gone through: those that a filter lets through, a glob or their names.
"""

import fnmatch
import glob
import re
from datetime import date
from typing import NamedTuple, Optional

import numpy as np

from ..utils.typed_times import typed_time

DAY = 86_400
DAYS = 1000  # of images spread over more of them a time goes with those of the first
WITHIN = 60  # seconds: of a time typed without its day, any day that has an image as near will do
_FREQUENCY = re.compile(r"(\d+(?:[.,]\d+)?) ?([kMG])Hz", re.I)
_IN_MHZ = {"k": 1e-3, "m": 1.0, "g": 1e3}
OR = "|"  # between the names in a filter for files that were chosen one by one


class Found(NamedTuple):
    """What was meant by it."""

    kind: str  # "" (nothing is typed), "number", "time", "frequency" or "name"
    place: int = -1  # which image it leads to, from 0; -1: to none
    places: Optional[list] = None  # of a name: all that have it
    mhz: float = 0.0  # of a frequency


def find(text, count, times=None, here=-1, names=(), untimed=()):
    """What is meant by ``text`` among ``count`` images, taken at the ``times`` (in
    seconds, in their order; None: that is not known), with these ``names``;
    ``here`` is the one on screen. ``untimed``: the places of those that have the time
    of the one beside them, for want of their own."""
    text = text.strip()
    if not text:
        return Found("", here)
    digits = text.replace(",", "")
    if digits.isdecimal() and digits[0] != "0" and int(digits) <= count:
        return Found("number", int(digits) - 1)
    if _FREQUENCY.fullmatch(text):
        return Found("frequency", mhz=frequency_typed(text))
    when = time_typed(text)
    if when is not None and times is not None and len(times):
        return Found("time", nearest(times, *when, here, untimed))
    has_it = matcher(text)
    places = [place for place, name in enumerate(names) if has_it(name)]
    if when is not None and not places:
        return Found("time")  # (which goes to none, for want of times)
    return Found("name", here if here in places else places[0] if places else -1, places)


def frequency_typed(text):
    """The megahertz of "110.74 MHz", or of a number alone; None of anything else."""
    found = _FREQUENCY.fullmatch(text.strip()) or _FREQUENCY.fullmatch(f"{text.strip()} MHz")
    return None if found is None else float(found[1].replace(",", ".")) * _IN_MHZ[found[2].lower()]


def time_typed(text):
    """(the day as a date or None, seconds since midnight) of a time as people type
    it, also of the beginning of one ("13:2" is 13:20); None of anything else."""
    typed = typed_time(re.sub(r"(?<=\d:)\d?$", lambda begun: begun[0].ljust(2, "0"), text.strip()))
    return None if typed is None or typed.clock is None else (typed.day, typed.clock.total_seconds())


def on_either_side(times, when, untimed=()):
    """The places of the last of the ``times`` (in their order) before ``when`` and of the
    first from then on, as far as there are any: none of the ``untimed``, whose time is
    that of another."""
    after = int(np.searchsorted(times, when))
    before = after - 1
    while before in untimed:
        before -= 1
    while after in untimed:
        after += 1
    return [place for place in (before, after) if 0 <= place < len(times)]


def nearest(times, day, seconds, here=-1, untimed=()):
    """Which of the ``times`` (seconds since 1970, in their order) is nearest to
    the time ``seconds`` after midnight on ``day``; without one on the day that
    has an image at about that time, the day of the image ``here`` first. The
    ``untimed`` are none of them (see ``find``)."""
    if day is not None:
        days = [(day - date(1970, 1, 1)).days]
    else:
        first, last = int(times[0] // DAY), int(times[-1] // DAY)
        days = range(first, min(last, first + DAYS) + 1)
    at = times[here] if 0 <= here < len(times) else times[0]
    found = []
    for number in days:
        wanted = number * DAY + seconds
        place = min(on_either_side(times, wanted, untimed), key=lambda place: abs(times[place] - wanted))
        found.append((max(WITHIN, abs(times[place] - wanted)), abs(wanted - at), place))
    return min(found)[2]


def is_pattern(text):
    return any(mark in text for mark in "*?[")


def matcher(text):
    """Whether a name has it, as a function of the name: every word of ``text``
    somewhere, in small letters or capitals, or all of it as the pattern it is."""
    text = text.strip()
    if is_pattern(text):
        return lambda name: fnmatch.fnmatchcase(name, text)
    words = text.lower().split()
    return lambda name: all(word in name.lower() for word in words)


def let_through(text, names):
    """(the pattern for the files that have ``text`` in their names, those of the
    ``names`` that it lets through). A pattern knows small letters from capitals,
    and which word comes first: they are taken from the first name found."""
    text, has_it = text.strip(), matcher(text)
    found = [name for name in names if has_it(name)]
    if is_pattern(text) or not text:
        return text or "*", found
    like, places = found[0] if found else text, []
    for word in text.lower().split():
        at = like.lower().find(word)
        places.append((at, like[at:at + len(word)]))
    pattern = f"*{'*'.join(word for _at, word in sorted(places))}*"
    return pattern, [name for name in found if fnmatch.fnmatchcase(name, pattern)]


def only_these(names):
    """The filter that lets the files with these ``names`` through, and no others."""
    return OR.join(glob.escape(name).replace(OR, "?") for name in names)


def lets_through(pattern):
    """Whether the filter ``pattern`` lets a file through, as a function of its name."""
    parts = pattern.split(OR)
    names, globs = {one for one in parts if not is_pattern(one)}, [one for one in parts if is_pattern(one)]
    return lambda name: name in names or any(fnmatch.fnmatch(name, one) for one in globs)


def how_chosen(pattern):
    """What the files are that the filter ``pattern`` lets through, in the words after their number."""
    return "chosen in All images" if OR in pattern else f"named {pattern}"


def none_left(pattern):
    """What is said where the filter ``pattern`` lets no image through."""
    return "The images chosen are gone" if OR in pattern else f"No image is {how_chosen(pattern)}"
