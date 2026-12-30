"""
Positions as they are typed, or pasted: "23:19:49.6", "23h19m49.6s", "−4°08′42.7″",
350.1 or -312,5, and both coordinates of a place in one text.
"""

import re

from ..ui.widgets import with_point

_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
# Between the two coordinates of a position pasted as one text (a comma between
# digits may be the decimal sign; without one the second begins with its sign, or
# with its degrees after a time), and what they are of, which may be named before
# them, as Copy coordinates does, or after them, as Copy numbers
_BETWEEN = re.compile(r"\s*[;\t]\s*|,\s+|,(?=[+-]|\d+[:hd°])|(?<=[\d.smd″\"])\s+(?=[+-])|(?<=s)\s+(?=\d+[d°])")
_SYSTEM = r"([JB]\d{4}(?:\.\d+)?|ICRS|FK[45])"
_NAMED = re.compile(rf"^\s*{_SYSTEM}\s+|[\s,;(]+{_SYSTEM}\)?\s*$", re.IGNORECASE)
_WHICH = re.compile(r"^(?:Centre:\s*)?(?:RA|Dec)\s+", re.IGNORECASE)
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


def _year(system):
    """The year that RA/Dec in ``system`` are of: ("J", 2000.0)."""
    system = {"ICRS": "J2000", "FK5": "J2000", "FK4": "B1950"}.get(system, system)
    return system[0], float(system[1:])


def wrong_year(text, system):
    """What is wrong with a position in one ``text`` that names what its RA/Dec are of, if the fields are for those of
    another year, or for none: ``system`` is "J2000" (as layer_geometry.radec_system has it) or "Solar XY"; else ""."""
    named = _NAMED.search(text)
    if named is None:
        return ""
    its = (named[1] or named[2]).upper()
    if not re.fullmatch(_SYSTEM, system):
        return f"This place is in RA/Dec ({its}), and these fields are in {system}"
    return "" if _year(its) == _year(system) else f"This place is in {its}, and these fields are in {system}"


def both_in(text):
    """The two coordinates of a position in one ``text``, or None."""
    parts = _BETWEEN.split(_NAMED.sub("", text.replace("−", "-"), count=1).strip())
    return [_WHICH.sub("", part) for part in parts] if len(parts) == 2 and all(parts) else None
