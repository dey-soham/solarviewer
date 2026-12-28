"""
Numbers and paths in words, as every window, message and program writes them: with the
word for what is counted, as a power, and from the home folder.
"""

import os


def counted(number, one, several=""):
    """"1 image", "1,200 images". ``several`` is the word for more than one, or for
    none, where that is not ``one`` with an "s"."""
    return f"{number:,} {one if number == 1 else several or one + 's'}"


def told_path(path):
    """``path`` as a message says it: "~" for the home folder, "" for none. One that was typed
    without its folder, or is a server's, stays as it is."""
    if not path or not os.path.isabs(path):
        return path or ""
    whole, home = os.path.abspath(path), os.path.expanduser("~")
    return "~" + whole[len(home):] if (whole + os.sep).startswith(home + os.sep) else whole


def superscript(power):
    """"⁶" for 6, "⁻³" for -3: a power of ten in a unit."""
    return str(power).translate(str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹"))
