"""
Positions as they are typed, or pasted: "23:19:49.6", "23h19m49.6s", "−4°08′42.7″",
350.1 or -312,5, and both coordinates of a place in one text.
"""

import re

from ..ui.widgets import with_point

_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
# Between the two coordinates of a position pasted as one text (a comma between
# digits may be the decimal sign; without one the second begins with its sign, or
# with its degrees after a time), and the frame that may be named before them
_BETWEEN = re.compile(r"\s*[;\t]\s*|,\s+|,(?=[+-]|\d+[:hd°])|(?<=[\d.smd″\"])\s+(?=[+-])|(?<=s)\s+(?=\d+[d°])")
_FRAME = re.compile(r"\s*(J2000|ICRS|FK5|B1950|FK4)\s+", re.IGNORECASE)
# Nothing on an image is so far from 0 or so large: "1e400" is infinite, and an
# outline that goes to 1e40 is two wedges over the picture, as Qt paints it
TOO_FAR = 1e12


def _within_reach(number):
    """``number``, if it can be of a place, a size or an angle; else ValueError."""
    if not abs(number) < TOO_FAR:  # (NaN is not, either)
        raise ValueError(f"no place or size: {number}")
    return number


def number_in(text):
    """The one number in ``text``, which may name its unit."""
    (found,) = _NUMBER.findall(with_point(text, 0)[0])
    return _within_reach(float(found))


def angle_in(text, hours):
    """The degrees that ``text`` says: "23:19:49.6", "23h19m49.6s" or "23 19
    49.6" (``hours``, else degrees), or a number of degrees."""
    from astropy.coordinates import Angle

    if "." not in text:  # (a comma is the decimal sign: nothing here goes into the thousands)
        text = text.replace(",", ".")
    if _NUMBER.fullmatch(text):
        return _within_reach(float(text))
    return _within_reach(float(Angle(text, unit="hourangle" if hours else "deg").deg))


def of_another_year(text, system):
    """What is wrong with a position in one ``text`` that names what its RA/Dec are of, if
    they are of another year than those in ``system`` ("J2000", "ICRS", "B1950"); else ""."""
    named, of_1950 = _FRAME.match(text), ("B1950", "FK4")
    if named is None or (named[1].upper() in of_1950) == (system in of_1950):
        return ""
    return f"This place is in {named[1].upper()}, and these fields are in {system}"


def both_in(text):
    """The two coordinates of a position in one ``text``, or None."""
    parts = _BETWEEN.split(_FRAME.sub("", text.replace("−", "-"), count=1).strip())
    return parts if len(parts) == 2 and all(parts) else None
