"""What the archives of the solar activity window have in common: they file
their data by UTC date, they go on adding to the last few days, and for some
dates they have nothing."""

from datetime import datetime, timezone

GROWING_DAYS = 3


def utc_today():
    return datetime.now(timezone.utc).date()


def still_growing(day):
    """Whether the lists for ``day`` can still gain entries: SWPC's for today
    and a CME window of three days to either side. The observatories' daily
    plots settle in about the same time."""
    return (utc_today() - day).days <= GROWING_DAYS


def may_reuse(day):
    """Whether an answer about ``day`` that the session kept, for up to 24
    hours, will do: not one from when ``day`` could still grow."""
    return (utc_today() - day).days > GROWING_DAYS + 1


class NotCovered(list):
    """Nothing, because the archive does not cover the date, or not yet: that
    says nothing of the date, unlike a list of it with nothing in it. ``said``
    is a sentence of why, for the window to show."""

    def __init__(self, said):
        super().__init__()
        self.said = said
