"""
What is written over the image of a frame, as the main window writes it over
an image: when it was seen, at which frequency or by which instrument, and
the Stokes product shown.
"""

import os
from datetime import datetime

from ..processing.differences import Words
from ..processing.example_data import MADE_UP, is_made_up
from ..processing.instruments import image_source
from ..processing.stokes import product_title


def time_text(when, tenths=False):
    """An observation time in words, "2023-03-10 13:25:00", with the tenths
    of its seconds if asked for; just the date for a date."""
    if not isinstance(when, datetime):
        return when.isoformat()
    text = when.strftime("%Y-%m-%d %H:%M:%S")
    return f"{text}.{when.microsecond // 100000}" if tenths else text


def of_one_day(times):
    """Whether all of ``times`` that are known (not None) are of one and the same day,
    which need not be written beside each then."""
    days = {when.date() if isinstance(when, datetime) else None for when in times if when is not None}
    return len(days) == 1 and None not in days


def span_text(times):
    """From when to when ``times`` (datetimes, dates or None) go: "2023-03-10
    13:25:00 to 13:29:54 UTC", with the date again where it is another one; "" if
    none is known."""
    known = [when for when in times if isinstance(when, datetime)]
    if not known:
        return ""
    first, last = (time_text(when) for when in (min(known), max(known)))
    if first == last:
        return f"{first} UTC"
    return f"{first} to {last[11:] if first[:10] == last[:10] else last} UTC"


def has_tenths(times):
    """Whether any of ``times`` (datetimes, dates or None) has a fraction of
    a second: all of them are then written with tenths, so that the text does
    not change its length from frame to frame."""
    return any(getattr(when, "microsecond", 0) for when in times or [])


def image_title(header, when, stokes="I", tenths=False, plane="", frequency="", words=None):
    """The title of an image: "2023-03-10 13:25:00.3 UTC · 110.74 MHz ·
    Stokes V", without what is not known. Stokes I goes without saying.
    ``plane``: which it is of a cube, "Channel 3 / 64", and its ``frequency``
    in words. ``words``: what a difference says of its two images (see
    processing.differences.in_words)."""
    words = words or Words()
    time = "" if not when else f"{time_text(when, tenths)} UTC" if isinstance(when, datetime) else time_text(when)
    source = image_source(header, words.frequencies or frequency)
    made_up = MADE_UP if is_made_up(header) else ""
    return " · ".join(
        filter(None, [words.times or time, source, words.files, words.planes or plane, product_title(stokes), made_up])
    )


def fit_lines(lines, width, size):
    """``lines`` of text of ``size`` pixels, made to fit in ``width`` pixels:
    a line of facts broken after the first one, a file name shortened in its
    middle."""
    room = max(8, int(width / (0.6 * size)))
    fitted = []
    for line in lines:
        if len(line) > room and " · " in line:
            fitted += line.split(" · ", 1)
        else:
            fitted.append(line)
    half = (room - 1) // 2
    return [f"{line[:half]}…{line[-half:]}" if len(line) > room else line for line in fitted]


def file_name(path):
    """The name of an image, a file or a CASA folder."""
    return os.path.basename(os.path.normpath(path))


def name_among(path, files):
    """The name of the image ``path``, with as many of its folders as tell it
    from the others of ``files``: 0800/image.fits, 0900/image.fits..."""
    above, name = os.path.split(os.path.normpath(path))
    while any(file.endswith(os.sep + name) for file in files if file != path):
        above, folder = os.path.split(above)
        if not folder:
            break
        name = os.path.join(folder, name)
    return name
