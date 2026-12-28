"""
Numbers in words, as every window, message and program writes them: with the word
for what is counted, and as a power.
"""


def counted(number, one, several=""):
    """"1 image", "1,200 images". ``several`` is the word for more than one, or for
    none, where that is not ``one`` with an "s"."""
    return f"{number:,} {one if number == 1 else several or one + 's'}"


def superscript(power):
    """"⁶" for 6, "⁻³" for -3: a power of ten in a unit."""
    return str(power).translate(str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹"))
