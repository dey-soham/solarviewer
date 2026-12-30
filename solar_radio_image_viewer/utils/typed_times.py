"""
A time as people type it, or copy it from a header or the name of a file, read in one
way wherever one can be typed: "13:26", "13:26:41.7", "2023-03-10", "2023-03-10 13:26 UTC",
"20230310T132641Z". All of them are in UTC.
"""

import re
from datetime import date, datetime, timedelta
from typing import NamedTuple, Optional

# What is said at a field where nothing of the kind can be read
TYPE_A_TIME = "Type a time as 13:26, 13:26:41 or 2023-03-10 13:26 (UTC)"
TYPE_A_DAY = "Type a day as 2023-03-10"
TYPE_EITHER = f"{TYPE_A_DAY}, or a time as 13:26 or 2023-03-10 13:26 (UTC)"

_TYPED = re.compile(
    r"(?:(\d{4}([-./])\d\d?\2\d\d?|\d{8})(?:[T_ ,]+(?=\d)|(?=\s*(?:Z|UTC?)?$)))?"  # the day
    r"(\d\d?:\d\d(?::\d\d(?:\.\d*)?)?|\d{4}(?:\d\d(?:\.\d*)?)?)?"  # the time
    r"\s*(?:Z|UTC?|([+-])(\d\d):?(\d\d))?",
    re.IGNORECASE,
)


class Typed(NamedTuple):
    """What was typed: a day, a time, or both."""

    day: Optional[date]  # None: only a time
    clock: Optional[timedelta]  # since the day began; None: only a day
    named: timedelta  # how long that is: a day, a minute, a second, a tenth of one

    def on(self, day=None):
        """The datetime it is: a time alone is of the ``day`` (a date or a datetime),
        a day alone its beginning. None for a time without any day."""
        day = self.day or day
        if day is None:
            return None
        try:
            return datetime(day.year, day.month, day.day) + (self.clock or timedelta(0))
        except OverflowError:  # (before the first day there is, or after the last)
            return None


def typed_time(text):
    """What ``text`` says, as a Typed, or None if it says no time."""
    found = _TYPED.fullmatch(text.strip())
    if found is None or not (found[1] or found[3]):
        return None
    day, clock, named = None, None, timedelta(days=1)
    if found[1]:
        parts = re.split("[-./]", found[1]) if found[2] else (found[1][:4], found[1][4:6], found[1][6:])
        try:
            day = date(*map(int, parts))
        except ValueError:  # (the 31st of February)
            return None
    if found[3]:
        whole, _, part = found[3].partition(".")
        hour, minute, second = (re.findall(r"\d\d?", whole) + [""])[:3]
        if int(hour) > 23 or int(minute) > 59 or int(second or 0) > 60:  # (60: a leap second)
            return None
        part = part[:6]
        clock = timedelta(
            hours=int(hour), minutes=int(minute), seconds=int(second or 0), microseconds=int(part.ljust(6, "0"))
        )
        named = (
            timedelta(microseconds=10 ** (6 - len(part))) if part
            else timedelta(seconds=1) if second
            else timedelta(minutes=1)
        )
    if found[4]:
        ahead = timedelta(hours=int(found[5]), minutes=int(found[6]))
        # (A time zone needs the day of its time, which it may change: a field would move its own on each time it is
        # read. And behind a minus it stands only where a program wrote the time, with a "T" or the seconds, and if
        # it is one: "2023-03-10 08:00-09:00" is a range)
        written_out = "T" in text.upper() or named < timedelta(minutes=1)
        real = ahead <= timedelta(hours=12) and found[6] in ("00", "30")
        if day is None or found[4] == "-" and not (written_out and real):
            return None
        clock -= ahead if found[4] == "+" else -ahead
    return Typed(day, clock, named)
