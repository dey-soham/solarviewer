"""
A number with the word for what it counts, as every window, message and program
writes it.
"""


def counted(number, one, several=""):
    """"1 image", "1,200 images". ``several`` is the word for more than one, or for
    none, where that is not ``one`` with an "s"."""
    return f"{number:,} {one if number == 1 else several or one + 's'}"
