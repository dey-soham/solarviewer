"""What the archives of the solar activity window have in common: they file
their data by UTC date, they go on adding to the last few days, and for some
dates they have nothing."""

import logging
from datetime import datetime, timezone

from ..utils.reasons import why_failed

logger = logging.getLogger(__name__)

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


def is_plain_text(text):
    """Whether an answer can be a file of plain text: a network that wants a
    sign-in first answers any address with a web page of its own."""
    return not text.lstrip().startswith("<")


def fetch_list(url, day, is_it=is_plain_text, **options):
    """The text of the archive's list at ``url``, about ``day``: "" if there is
    no such file, ``None`` if it could not be had or ``is_it`` finds that what
    came is something else. ``options`` are the request's."""
    from ..utils import get_global_session

    use_cache = may_reuse(day)
    while True:
        try:
            response = get_global_session().get(url, use_cache=use_cache, **options)
        except Exception as e:
            if getattr(getattr(e, "response", None), "status_code", None) == 404:
                return ""
            logger.warning("%s could not be fetched: %s", url, why_failed(e))
            return None
        if is_it(response.text):
            return response.text
        if not getattr(response, "from_cache", False):
            logger.warning("%s answered with something else than the list", url)
            return None
        use_cache = False  # the session kept it: the archive itself may answer by now


class NotCovered(list):
    """Nothing, because the archive does not cover the date, or not yet: that
    says nothing of the date, unlike a list of it with nothing in it. ``said``
    is a sentence of why, for the window to show."""

    def __init__(self, said):
        super().__init__()
        self.said = said
