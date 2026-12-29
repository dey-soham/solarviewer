"""
Numbers, names and paths in words, as every window, message and program writes them: with
the word for what is counted, their digits grouped, how long something lasts, a power,
several names in a row, a long one in short, and a path from the home folder on. (How large
a file is: sizes.py; why something failed: reasons.py.)
"""

import os


def counted(number, one, several=""):
    """"1 image", "1,200 images". ``several`` is the word for more than one, or for
    none, where that is not ``one`` with an "s"."""
    return f"{number:,} {one if number == 1 else several or one + 's'}"


def files_not_opened(number, total, things="files"):
    """"2 of 5 files could not be opened", "None of the 5 files could be opened"."""
    if number == total:
        return f"None of the {total:,} {things} could be opened"
    return f"{number:,} of {total:,} {things} could not be opened"


def grouped(value):
    """What was measured, without decimals, its digits grouped from five on: "2950", "15,400"."""
    text = f"{value:.0f}"
    return f"{int(text):,}" if len(text.lstrip("-")) > 4 else text


def listed(names, last="and"):
    """``names`` in a sentence: "", "a", "a and b", "a, b and c", or with "or" for ``last``."""
    names = [name for name in names if name]
    return f" {last} ".join(filter(None, (", ".join(names[:-1]), *names[-1:])))


def shortened(name, most=30):
    """``name`` in ``most`` letters, its middle left out: one word of a file's
    name would make a column wider."""
    return name if len(name) <= most else f"{name[:most // 2]}…{name[-(most // 2 - 1):]}"


def told_path(path):
    """``path`` as a message says it: "~" for the home folder, "" for none. One that was typed
    without its folder, or is a server's, stays as it is."""
    if not path or not os.path.isabs(path):
        return path or ""
    whole, home = os.path.abspath(path), os.path.expanduser("~")
    return "~" + whole[len(home):] if (whole + os.sep).startswith(home + os.sep) else whole


def duration(seconds):
    """How long it lasts: "0.3 s", "45 s", "3 min 05 s", "1 h 20 min", "5 days"."""
    if seconds < 9.95:
        return f"{round(seconds, 1):g} s"
    minutes, rest = divmod(round(seconds), 60)
    if not minutes:
        return f"{rest} s"
    if minutes < 60:
        return f"{minutes} min {rest:02d} s" if rest else f"{minutes} min"
    hours, rest = divmod(round(seconds / 60), 60)
    if hours >= 48 and hours % 24 == 0 and not rest:
        return f"{hours // 24} days"
    return f"{hours} h {rest:02d} min" if rest else f"{hours} h"


def roughly(seconds):
    """How long something may take, a guess: "a few seconds", "about 40 s", "about 9 min",
    "about 35 min", "about 1 h 20 min", "about 14 h", "about 3 days"."""
    if seconds < 15:
        return "a few seconds"
    if seconds < 55:
        return f"about {round(seconds, -1):.0f} s"
    minutes = seconds / 60
    step = 1 if minutes < 10 else 5 if minutes < 58 else 10 if minutes < 600 else 60
    hours, rest = divmod(step * round(minutes / step), 60)
    if hours >= 48:
        return f"about {round(hours / 24)} days"
    return "about " + " ".join(([f"{hours} h"] if hours else []) + ([f"{rest} min"] if rest else []))


def superscript(power):
    """"⁶" for 6, "⁻³" for -3: a power of ten in a unit."""
    return str(power).translate(str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹"))
