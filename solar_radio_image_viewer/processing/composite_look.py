"""
What is said and drawn over a composite (processing/composite.py): its title
and its key, and the key, the contours with their names, the Sun's limb and
the beams as Matplotlib artists on the axes of the image it is drawn in.

The words are written from the numbers it is drawn with (``Drawing.facts``), so
that they say what is seen. On the axes of an ``image`` (imshow's)::

    draw_as(image, lambda: drawing)   # the composite in the image's place
    draw_over(axes, drawing)          # the contours and the limb
    key = Key(axes, drawing, dark)
    right = key.fit(left, right, bottom, top)   # the margins of the axes
    marks = draw_marks(axes, drawing)

The marks, names and beams, stand where the view puts them: when that has
changed they are removed and drawn again, and ``key.settle()`` finds the key
its place on the image. No Qt here.
"""

import math
from contextlib import contextmanager
from functools import lru_cache
from typing import NamedTuple

import numpy as np

from .colour_mixing import UNPOLARISED, Signed, Table, mix
from .composite import CASING, CASING_ALPHA, DASHES
from .composite_rules import ABOVE_NOISE, NO_IMAGE, frequency_text

NUMBERS = "no", "one", "two", "three", "four", "five", "six", "seven", "eight"
SOON = 0.5  # seconds: what is no further from the title's time is not said to be
FAR, FAR_CORONA = 600, 1800  # seconds from which the time of a picture under the colours is a warning

SIZE = 8.5  # of the key's text and of the names, in points
INK, INK_SOFT = "#e9e9ed", "#a7aabd"  # of what lies on the image
# (its text, what stands back, a warning: as the plot's axes and ui/styles.py have them)
_INKS = {True: ("#e9e9ed", "#9397ab", "#fbbf24"), False: ("#1d1f2b", "#676a7c", "#a15904")}
_GROUND = "#161826"  # behind a key on the image
_NO_IMAGE_RAMP = "#2a2d3f"
_GAP, _EDGE = 12, 10  # points between the image and the key beside it, and the figure's edge
_ENOUGH = 0.98  # of the image's size is left where the key stands beside it
MOST_NAMES = 5  # contours have their names beside them up to so many
_MOST_BEAM = 0.36  # of the view: a wider beam would lie over the picture


# ------------------------------------------------------------------- the words


class Row(NamedTuple):
    """What is said of an image: in the key, in the list of the layers."""

    name: str  # "110.7 MHz", "AIA 171 Å", "13:26:01.2", "Stokes V"
    offset: str = ""  # its time against the title's: "+2.4 s"
    value: str = ""  # its peak; of a picture the part of the sky it is seen in: "2.3–6.3 R☉"
    far: bool = False  # its time is so far from the title's that this is a warning
    drawn: bool = True


class Words(NamedTuple):
    """The key of a composite."""

    pictures: tuple  # (the picture's number, Row) of those shown
    heading: tuple  # over the names and over the values of the layers
    layers: tuple  # (the layer's number, Row) of those shown, the highest frequency first
    foot: tuple  # the lines under them: how the images are scaled
    short: str  # that, where there is little room


def title(facts, over="", tenths=None):
    """The title of a composite: "2023-03-10 13:29:49.7 UT · 6 frequencies,
    27.9–110.7 MHz over AIA 171 Å". ``over`` names the image shown where contours
    alone lie over it. ``tenths`` of a second: None as the time has them, True
    or False for the frames of a video, whose titles should keep their length."""
    what, shown, when = _what(facts), _shown(facts), facts.time
    if facts.composite.kind == "times":
        days = sorted({facts.layers[i].time.date() for i in shown if facts.layers[i].time})
        return " · ".join([" to ".join(dict.fromkeys(str(day) for day in (*days[:1], *days[-1:]))), what] if days else [what])
    under = [facts.pictures[i].name or "an image" for i in facts.under] or ([over] if over else [])
    if shown and under:
        what += f" over {_listed(under)}"
    return f"{when:%Y-%m-%d} {_clock(when, tenths)} UT · {what}" if when else what


def tab_text(facts):
    """The same for a tab: "13:29:49 · 6 frequencies"."""
    what = _what(facts, short=True)
    if len(_shown(facts)) == 1 and facts.under:
        what += f" over {_listed([facts.pictures[i].name or 'an image' for i in facts.under])}"
    return f"{facts.time:%H:%M:%S} · {what}" if facts.time else what


def words(facts, kelvin=False):
    """The :class:`Words` of a composite's key. ``kelvin``: peaks in K where
    that is known (the viewer's switch to brightness temperature)."""
    composite = facts.composite
    kind, layers = composite.kind, [i for i, layer in enumerate(composite.layers) if layer.shown]
    if kind == "frequencies":
        layers.reverse()  # (as in a spectrum the highest is on top)
    pictures = tuple((i, picture_row(facts, i)) for i, picture in enumerate(composite.pictures) if picture.shown)
    heading, foot, short = ("", ""), (), ""
    if layers:
        heading = {"times": "UT"}.get(kind, ""), _heading(facts, kelvin)
        foot, short = _FEET[kind](facts, kelvin)
    elif len(pictures) > 1:
        foot, short = ("Each on its own range",), "Each on its own range"
    return Words(pictures, heading, tuple((i, layer_row(facts, i, kelvin)) for i in layers), tuple(foot), short)


def layer_row(facts, number, kelvin=False):
    """The :class:`Row` of a layer, shown or not."""
    composite, drawn = facts.composite, facts.layers[number]
    layer = composite.layers[number]
    if composite.kind == "times" and drawn.time:
        days = {other.time.date() for other in facts.layers if other.time}
        tenths = any(other.time.microsecond for other in facts.layers if other.time)
        name = (f"{drawn.time:%m-%d} " if len(days) > 1 else "") + _clock(drawn.time, tenths)
    elif composite.kind == "times":
        name = _offset(layer.offset) or "the title's time"
    elif composite.kind == "polarisation":
        name = f"Stokes {layer.stokes}"
    elif drawn.frequency:
        others = [other.frequency for other in facts.layers if other.frequency]
        name = frequency_text(drawn.frequency, _decimals(others))
    else:
        name = drawn.name or f"Image {number + 1}"
    if drawn.error:
        return Row(name, "", "no image" if drawn.error == NO_IMAGE else "not drawn", drawn=False)
    offset = "" if composite.kind == "times" else _offset_of(drawn, facts.time)
    return Row(name, offset, _value(facts, number, kelvin))


def picture_row(facts, number):
    """The :class:`Row` of a picture under the colours, shown or not."""
    drawn = facts.pictures[number]
    if drawn.error:
        return Row(drawn.name or "Image", "", "no image" if drawn.error == NO_IMAGE else "not drawn", drawn=False)
    value, (inner, outer) = "", drawn.ring
    if len(facts.under) > 1 and outer:
        value = f"{_short(inner)}–{_short(outer)} R☉" if inner else f"to {_short(outer)} R☉"
    limit = FAR if facts.composite.pictures[number].ring[0] is None else FAR_CORONA
    far = bool(facts.time and drawn.time and abs((drawn.time - facts.time).total_seconds()) >= limit)
    return Row(drawn.name or "Image", _offset_of(drawn, facts.time), value, far)


def figure_text(value):
    """A ``value`` to three figures, its thousands apart: "141 000",
    "0.0123", from a million on "5.95 × 10⁶"."""
    if not math.isfinite(value):
        return "–"
    mantissa, _, exponent = f"{abs(value):.2e}".partition("e")
    power, sign = int(exponent), "−" if value < 0 else ""
    if value and not -3 <= power < 6:
        return f"{sign}{mantissa} × 10{str(power).translate(_RAISED)}"
    # (rounded first: 999.6 is 1 000)
    return sign + f"{float(f'{mantissa}e{power}'):,.{max(0, 2 - power) if value else 0}f}".replace(",", " ")


_RAISED = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")


def _what(facts, short=False):
    """What is shown, without the time and what it lies over."""
    kind, shown = facts.composite.kind, _shown(facts)
    drawn = [facts.layers[i] for i in shown]
    if not drawn:
        return _listed([facts.pictures[i].name or "an image" for i in facts.under]) or "No image"
    names = [layer.name or "an image" for layer in drawn]
    frequencies = sorted({layer.frequency for layer in drawn if layer.frequency})
    one = frequency_text(frequencies[0]) if frequencies else names[0]
    if kind == "polarisation":
        said = [f"Stokes {_listed([facts.composite.layers[i].stokes for i in shown])}"]
        return " · ".join(said if short or not frequencies else [one, *said])
    if kind == "times":
        times = f"{_number(len(drawn))} time{'s' if len(drawn) > 1 else ''}"
        return times if short else f"{one} at {times}"
    if kind == "channels":
        words_ = [name.rpartition(" Å")[0].rpartition(" ") for name in names]
        if len({before for before, _, _ in words_}) == 1 and all(wave for _, _, wave in words_):
            return f"{words_[0][0]} {_listed([wave for _, _, wave in words_])} Å"
        return _listed(names)
    if len(drawn) == 1:
        return one
    if len(frequencies) < len(drawn):  # (some do not say, or two are of one frequency)
        return f"{len(drawn)} images"
    count = f"{len(drawn)} frequencies"
    if short:
        return count
    low, high = (frequency_text(f, _decimals(frequencies)) for f in (frequencies[0], frequencies[-1]))
    unit = " " + high.rpartition(" ")[2]
    return f"{count}, {low.removesuffix(unit)}–{high}"


def _shown(facts):
    """The numbers of the layers that are shown and have an image."""
    return [i for i, drawn in enumerate(facts.layers) if facts.composite.layers[i].shown and not drawn.error]


def _heading(facts, kelvin):
    """What the values of the layers are."""
    kind, shown = facts.composite.kind, _shown(facts)
    units = {_unit(facts.layers[i], kelvin) for i in shown if not facts.layers[i].browse}
    if not units or kind == "polarisation":
        return ""
    unit = units.pop() if len(units) == 1 else ""
    if kind == "channels":
        return unit
    return f"{'Peak' if _to_their_peaks(facts) or facts.one_scale else 'Full at'}{', ' if unit else ''}{unit}"


def _value(facts, number, kelvin):
    """What the key says of a layer beside its name: its peak, or where it is
    full if that is not its peak. Nothing of a picture of 8 bits, whose values
    were not measured."""
    drawn, kind, shown = facts.layers[number], facts.composite.kind, _shown(facts)
    if drawn.browse:
        return ""
    several = len({_unit(facts.layers[i], kelvin) for i in shown}) > 1
    unit = f" {_unit(drawn, kelvin)}" if several or kind == "polarisation" else ""
    if kind == "channels":
        return f"to {_figure(drawn, drawn.range.high, kelvin)}{unit}"
    own = kind == "polarisation" or facts.one_scale or _to_their_peaks(facts)
    return _figure(drawn, drawn.peak if own else drawn.range.high, kelvin) + unit


def _to_their_peaks(facts):
    """Whether each layer is full at its own peak."""
    return all(math.isclose(facts.layers[i].range.high, facts.layers[i].peak, rel_tol=1e-6) for i in _shown(facts))


def _figure(drawn, value, kelvin):
    return figure_text(value * drawn.kelvin if kelvin and drawn.kelvin else value)


def _unit(drawn, kelvin):
    return "K" if kelvin and drawn.kelvin else drawn.unit


# --- the lines under the key


def _foot_of_frequencies(facts, kelvin):
    composite, shown = facts.composite, [facts.layers[i] for i in _shown(facts)]
    if not shown:
        return (), ""
    # One scale: the value that is full, in K where they are in Jy/beam
    in_kelvin = all(drawn.kelvin for drawn in shown) and (kelvin or len({drawn.unit for drawn in shown}) > 1 or facts.one_scale)
    highs = [_figure(drawn, drawn.range.high, in_kelvin) for drawn in shown]
    scale = ""
    if len(shown) > 1:
        scale = "Each to its own peak" if _to_their_peaks(facts) else "Each on its own range"
        if facts.one_scale and len(set(highs)) == 1:
            scale = f"One scale, to {highs[0]} {_unit(shown[0], in_kelvin)}".rstrip()
    colour = lines = ""
    if composite.colour:
        colour = f"Colour from {_starts(shown)}"
        if len(shown) == 1 and colour.endswith(" %") and _to_their_peaks(facts):
            colour += " of the peak"
    if composite.contours:
        parts = [sorted(round(100 * level / drawn.range.high, 1) for level in drawn.levels) for drawn in shown]
        every = sorted(set().union(*parts))
        if every:
            lines = f"line{'s' if len(every) > 1 else ''} at {_listed([_short(part) for part in every])} %"
            if len(shown) > 1 and any(part != every for part in parts):
                lines += " where clear of the noise"
        else:
            lines = "no lines, too close to the noise"
    said = f"{colour}, {lines}"
    if not (colour and lines) or len(shown) == 1 or len(said) > 36:
        said = [colour, lines[:1].upper() + lines[1:]]
    else:
        said = [said]
    return [line for line in (scale, *said) if line], scale.partition(",")[0]


def _starts(layers):
    """From where the ``layers`` have a colour, as the numbers have it: "10 %",
    "5 σ", "10 % or 5 σ", and "5 to 20 %" where that was typed."""
    parts, noise = set(), False
    for drawn in layers:
        if drawn.sigma and math.isclose(drawn.range.low, ABOVE_NOISE * drawn.sigma, rel_tol=1e-6):
            noise = True
        else:
            parts.add(round(100 * drawn.range.low / drawn.range.high, 1) if drawn.range.high else 0.0)
    said = [" to ".join(_short(part) for part in dict.fromkeys((min(parts), max(parts)))) + " %"] if parts else []
    return " or ".join(said + ([f"{ABOVE_NOISE} σ"] if noise else []))


def _foot_of_times(facts, kelvin):
    shown = [facts.layers[i] for i in _shown(facts)]
    if not shown:
        return (), ""
    if len({drawn.range for drawn in shown}) > 1:
        scale = "Each on its own range"
    else:
        scale = "One scale"
        if not any(drawn.browse for drawn in shown):
            low, high = (_figure(shown[0], value, kelvin) for value in shown[0].range[:2])
            scale += f", {low} to {high} {_unit(shown[0], kelvin)}".rstrip()
        scale += ", square root"
    return [scale] + (["Grey where nothing changed"] if len(shown) > 1 else []), scale.partition(",")[0]


def _foot_of_channels(facts, kelvin):
    count = len(_shown(facts))
    if count < 2:
        return (), ""
    every = "both" if count == 2 else f"all {_number(count)}"
    return (f"Each on its own range, {every}", "balanced to grey on the disk"), "Each on its own range"


def _foot_of_stokes(facts, kelvin):
    shown = _shown(facts)
    if 0 not in shown:
        return (), ""
    i = facts.layers[0]
    foot = [f"Brightness is Stokes I, to {_figure(i, i.range.high, kelvin)} {_unit(i, kelvin)}".rstrip()]
    if 1 in shown and facts.layers[1].levels:
        v = facts.layers[1]
        at = _listed([_short(level / v.sigma) for level in sorted(v.levels) if level > 0])
        foot.append(f"Lines where V reaches {at} σ, dashed where negative")
    return foot, "Brightness is Stokes I"


_FEET = {
    "frequencies": _foot_of_frequencies,
    "times": _foot_of_times,
    "channels": _foot_of_channels,
    "polarisation": _foot_of_stokes,
}


# --- small words


def _clock(time, tenths=None):
    tenths = time.microsecond if tenths is None else tenths
    return f"{time:%H:%M:%S}" + (f".{time.microsecond // 100_000}" if tenths else "")


def _offset_of(drawn, time):
    if time is None:
        return ""
    return "no time" if drawn.time is None else _offset((drawn.time - time).total_seconds())


def _offset(seconds):
    """"+2.4 s", "−3 min 29 s", "+1 h 05 min", "+2 d 03 h"; "" for next to nothing."""
    if abs(seconds) < SOON:
        return ""
    sign, tenths = "+" if seconds > 0 else "−", round(10 * abs(seconds))
    if tenths < 600:
        return f"{sign}{tenths / 10:.1f} s"
    minutes, rest = divmod(round(abs(seconds)), 60)
    if minutes < 60:
        return f"{sign}{minutes} min {rest:02d} s"
    hours, rest = divmod(round(abs(seconds) / 60), 60)
    if hours < 24:
        return f"{sign}{hours} h {rest:02d} min"
    days, rest = divmod(round(abs(seconds) / 3600), 24)
    return f"{sign}{days} d {rest:02d} h"


def _listed(names):
    """"a, b and c"."""
    return " and ".join(part for part in (", ".join(names[:-1]), *names[-1:]) if part)


def _number(count):
    return NUMBERS[count] if count < len(NUMBERS) else str(count)


def _short(value):
    """A number without zeros at its end: "6.3", "30"."""
    return f"{value:.4g}"


def _decimals(frequencies, least=1):
    """How many decimals tell the ``frequencies`` (Hz) apart in MHz or GHz."""
    different = len(set(frequencies))
    return next((n for n in range(least, 4) if len({frequency_text(f, n) for f in frequencies}) == different), 4)


# ------------------------------------------------------------------ the picture


def draw_as(image, get_drawing):
    """Make the AxesImage ``image`` draw what ``get_drawing()`` gives, a
    composite's Drawing, over the whole of its axes: at the resolution asked for,
    on the screen and in a file. Where that is None, or a Drawing of contours
    alone, it draws itself, as before."""
    itself = image.make_image

    def make_image(renderer, magnification=1.0, unsampled=False):
        from matplotlib.transforms import Affine2D

        drawing = get_drawing()
        if drawing is None or not drawing.paints:
            return itself(renderer, magnification, unsampled)
        left, bottom, _, _ = _whole_pixels(image.axes, magnification)
        return drawing.pixels(*view_of(image.axes, magnification)), left, bottom, Affine2D()

    image.make_image = make_image


def view_of(axes, magnification=1.0):
    """(view, size) of the picture that ``axes`` need: what ``Drawing.pixels``
    is asked for when they are drawn, and ``Drawing.prepare`` can make before."""
    if axes.get_axes_locator() is None:
        axes.apply_aspect()  # (else done when they are drawn)
    left, bottom, right, top = _whole_pixels(axes, magnification)
    box, (x0, x1), (y0, y1) = axes.bbox, axes.get_xlim(), axes.get_ylim()
    across, up = (x1 - x0) / box.width, (y1 - y0) / box.height
    view = (
        x0 + (left - box.x0) * across,
        x0 + (right - box.x0) * across,
        y0 + (bottom - box.y0) * up,
        y0 + (top - box.y0) * up,
    )
    size = max(1, round((right - left) * magnification)), max(1, round((top - bottom) * magnification))
    return tuple(float(edge) for edge in view), size


def _whole_pixels(axes, magnification):
    """The edges of the ``axes`` in the figure, on the screen those of the
    pixels they reach into."""
    box = axes.bbox
    if magnification != 1:  # (a file of points: their edges are where they are)
        return box.x0, box.y0, box.x1, box.y1
    return math.floor(box.x0), math.floor(box.y0), math.ceil(box.x1), math.ceil(box.y1)


# ------------------------------------------------------------------- the artists


def draw_over(axes, drawing):
    """The contours of a composite, and the Sun's limb on a picture that does
    not show it. Returns the artists."""
    from matplotlib.collections import LineCollection
    from matplotlib.patheffects import Normal, Stroke

    made = []
    for line in drawing.lines():
        dashes = dict(linestyles=[(0, DASHES)], capstyle="butt") if line.dashed else dict(capstyle="round")
        artist = LineCollection(
            line.paths, colors=[line.colour], linewidths=line.width, joinstyle="round", zorder=3, **dashes
        )
        casing = Stroke(linewidth=CASING * line.width, foreground="black", alpha=CASING_ALPHA)
        artist.set_path_effects([casing, Normal()])
        made.append(axes.add_collection(artist, autolim=False))
    facts = drawing.facts
    disk_seen = any(facts.composite.pictures[i].ring[0] is None for i in facts.under)
    disk_seen |= any(not facts.layers[i].radio for i in facts.coloured)
    if drawing.paints and drawing.place.shows_the_sun and not disk_seen:
        style = dict(color="white", linestyle=(0, (5, 4)), linewidth=1.2, alpha=0.6, zorder=2.9)
        made += axes.plot(*drawing.place.limb(), scalex=False, scaley=False, **style)
    return made


def draw_marks(axes, drawing, beams=True, names=True, size=SIZE):
    """What stands where the view puts it: the beams, lower left, and up to
    MOST_NAMES names beside their contours. Returns the artists, to be removed
    before they are drawn for another view."""
    made = _draw_beams(axes, drawing, size) if beams else []
    return made + (_draw_names(axes, drawing, size) if names else [])


def _draw_beams(axes, drawing, size):
    """The beams one in another, each in its layer's colour and turned as its
    image is: all of up to three, the largest and the smallest of more. Those
    of one size are one, and white if that is all there is."""
    from matplotlib.patheffects import Normal, Stroke

    layers, facts = drawing.composite.layers, drawing.facts
    beams = [i for i in _shown(facts) if facts.layers[i].beam]
    beams.sort(key=lambda i: -facts.layers[i].beam[0] * facts.layers[i].beam[1])
    rings = []
    for i in beams:
        ring = drawing.beam(i)
        if not any(np.abs(ring - other).max() < 0.03 * np.ptp(other, axis=0).max() for other, _ in rings):
            rings.append((ring, layers[i].colour))
    if len(rings) < len(beams) and len(rings) == 1 or facts.composite.kind != "frequencies":
        rings = [(ring, INK) for ring, _ in rings[:1]]  # (at one frequency they are nearly the same)
    (x0, x1), (y0, y1) = axes.get_xlim(), axes.get_ylim()
    rings = [ring for ring in rings if np.ptp(ring[0], axis=0).max() <= _MOST_BEAM * min(abs(x1 - x0), abs(y1 - y0))]
    if not rings:
        return []
    word = "Beams" if len(rings) > 1 else "Beam"
    if len(rings) > 3:
        rings = [rings[0], rings[-1]]
    wide, tall = np.max([np.ptp(ring, axis=0) for ring, _ in rings], axis=0) / 2
    box, point = axes.get_window_extent(), axes.figure.dpi / 72
    across, up = (x1 - x0) / box.width * point, (y1 - y0) / box.height * point  # (of a point)
    x = x0 + 12 * across + math.copysign(max(wide, 14 * abs(across)), across)
    y = y0 + 22 * up + math.copysign(tall, up)
    made, still = [], dict(scalex=False, scaley=False, zorder=5)
    for ring, colour in rings:
        made += axes.plot(x + ring[:, 0], y + ring[:, 1], color="black", linewidth=2.4, alpha=0.45, **still)
        made += axes.plot(x + ring[:, 0], y + ring[:, 1], color=colour, linewidth=1.0, linestyle=(0, (3, 2)), **still)
    made.append(axes.text(x, y0 + 9 * up, word, color="#d5d7e2", fontsize=size - 0.5, ha="center", va="baseline", zorder=5))
    made[-1].set_path_effects([Stroke(linewidth=2, foreground="black", alpha=0.5), Normal()])
    return made


def _draw_names(axes, drawing, size):
    """The frequency of each layer beside its contour, of all or of none: a
    name missing among the others would look like a mistake."""
    from matplotlib.patheffects import Stroke

    facts, shown = drawing.facts, _shown(drawing.facts)
    frequencies = [facts.layers[i].frequency for i in shown]
    if facts.composite.kind != "frequencies" or not 1 < len(shown) <= MOST_NAMES or not all(frequencies):
        return []
    outlines = {i: [] for i in shown}
    for line in drawing.lines():
        for path in line.paths:
            path = axes.transData.transform(path)
            # (cut where the Sun hides it)
            parts = np.split(path, np.flatnonzero(np.isnan(path).any(axis=1)))
            outlines[line.layer] += [part[-len(part) + 1 :] if np.isnan(part[0]).any() else part for part in parts if len(part) > 8]
    if not all(outlines.values()):
        return []
    # (whole MHz where they tell them apart)
    whole = max(frequencies) < 1e9 and np.diff(sorted(frequencies)).min() >= 1.5e6
    decimals = _decimals(frequencies, least=0 if whole else 1)
    names = {i: frequency_text(facts.layers[i].frequency, decimals) for i in shown}
    point = axes.figure.dpi / 72
    sizes = {i: np.array([_width(name, size, "medium"), size]) * point for i, name in names.items()}
    places = _places_beside(axes, drawing, outlines, sizes, point)
    made = []
    for i, place in places.items():
        x, y = axes.transData.inverted().transform(place)
        style = dict(color=facts.composite.layers[i].colour, fontproperties=_font(names[i], size, "medium"), ha="center", va="center_baseline")
        # (the dark edge is a text of its own beneath: in a PDF the name stays a text)
        edge = axes.text(x, y, names[i], zorder=10.9, **style)
        edge.set_path_effects([Stroke(linewidth=2.6, foreground="black", alpha=0.75)])
        made += [edge, axes.text(x, y, names[i], zorder=11, **style)]
    return made


def _places_beside(axes, drawing, outlines, sizes, point):
    """{number: where its name of ``sizes`` has its middle}, on the screen;
    empty if not every one has a place where its own contour is the nearest."""
    from matplotlib.path import Path

    frame, light = axes.get_window_extent(), _light(axes, drawing)
    # (how much light lies under a name: from sums over the picture)
    sums = np.pad(light.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)))
    cells = np.array(light.shape[::-1])
    limb = np.empty((0, 2))
    if drawing.place.shows_the_sun:
        limb = _along(axes.transData.transform(np.column_stack(drawing.place.limb())), frame, 3 * point)
    points = {i: [_along(path, frame, 3 * point) for path in paths] for i, paths in outlines.items()}
    wide = {i: [np.ptp(path, axis=0).prod() for path in paths] for i, paths in outlines.items()}
    placed, found = [], {}
    # How far a name is from the other contours and from its own, and whether it
    # is outside its source: less and less is asked, always that its own is the nearest
    for others, mine, outside in ((6, 2, True), (3, 2, False), (2, 0, False)):
        for i in sorted(outlines, key=lambda i: -max(wide[i])):
            own = int(np.argmax(wide[i]))
            line = points[i][own]
            if i in found or not len(line):
                continue
            line = line[:: -(-len(line) // 120)]
            away = line - outlines[i][own].mean(axis=0)
            away /= np.maximum(np.linalg.norm(away, axis=1), 1e-6)[:, None]
            half = sizes[i] / 2
            # (just clear of the line there, or a little nearer)
            clear = away * ((half + 4 * point) / np.maximum(np.abs(away), 1e-6)).min(axis=1)[:, None]
            ways = [clear, away * (half + 4 * point)]
            at = np.concatenate([line + side * way for way in ways for side in ((1,) if outside else (1, -1))])
            at = at[((at - half >= frame.min + 5 * point) & (at + half <= frame.max - 5 * point)).all(axis=1)]
            to_own = _gap(at, half, points[i][own])
            at, to_own = at[to_own > mine * point], to_own[to_own > mine * point]
            corners = at[:, None] + half * [(-1, -1), (0, -1), (1, -1), (-1, 1), (0, 1), (1, 1)]
            inside = lambda path: Path(path).contains_points(corners.reshape(-1, 2)).reshape(-1, 6).any(axis=1)
            nearest, covers = np.full(len(at), 1e9), np.zeros(len(at))
            for j, paths in outlines.items():
                for k, path in enumerate(paths):
                    if (j, k) != (i, own):
                        nearest = np.minimum(nearest, _gap(at, half, points[j][k]))
                        covers += inside(path)
            fits = nearest > np.maximum(others * point, to_own)
            for other, other_half in placed:
                nearest = np.minimum(nearest, (np.abs(at - other) - half - other_half).max(axis=1))
            fits &= nearest > others * point
            covers += 0.7 * (_gap(at, half, limb) < 3 * point)
            if outside:
                fits &= ~inside(outlines[i][own])
            if not fits.any():
                continue
            low, high = (((edge - frame.min) / frame.size * cells).clip(0, cells - 1).astype(int) for edge in (at - half, at + half))
            high += 1
            (x0, y0), (x1, y1) = low.T, high.T
            under = (sums[y1, x1] - sums[y0, x1] - sums[y1, x0] + sums[y0, x0]) / ((x1 - x0) * (y1 - y0))
            worth = np.minimum(nearest, 40 * point) - 30 * point * covers - 40 * point * under
            best = at[np.argmax(np.where(fits, worth, -np.inf))]
            found[i] = best
            placed.append((best, half))
    return found if len(found) == len(outlines) else {}


def _along(path, frame, step):
    """Points about every ``step`` along the parts of a ``path`` near the ``frame``."""
    start, end = path[:-1], path[1:]
    near = ((np.maximum(start, end) > frame.min - 60) & (np.minimum(start, end) < frame.max + 60)).all(axis=1)
    start, way = start[near], (end - start)[near]
    long = np.linalg.norm(way, axis=1)
    count = np.maximum(1, np.ceil(long / step)).astype(int)
    which, first = np.repeat(np.arange(len(count)), count), np.cumsum(count) - count
    part = (np.arange(len(which)) - first[which]) / count[which]
    # (of vertices that lie closer some only)
    far = (np.cumsum(long) - long)[which] + part * long[which]
    return (start[which] + way[which] * part[:, None])[np.diff(np.floor(far / step), prepend=-1) > 0]


def _gap(at, half, points):
    """How far each of the boxes round ``at`` [n, 2], ``half`` its size to each
    side, is from the nearest of the ``points`` [m, 2]."""
    if not len(points):
        return np.full(len(at), 1e9)
    beyond = np.maximum(np.abs(at[:, None] - points[None]) - half, 0)
    return np.sqrt((beyond**2).sum(axis=-1).min(axis=1, initial=np.inf))


def _light(axes, drawing, size=200):
    """How bright the image shown is, 0 to 1: [row, column], small."""
    (x0, x1), (y0, y1) = axes.get_xlim(), axes.get_ylim()
    if drawing.paints:
        return drawing.pixels((x0, x1, y0, y1), (size, size))[..., :3].max(axis=-1) / 255
    light = np.zeros((size, size))
    image = axes.images[0] if axes.images else None
    if image is None or image.get_array().ndim != 2:
        return light
    # (contours alone, over an image that draws itself)
    rows, (left, right, bottom, top) = image.get_array(), image.get_extent()
    x = (np.linspace(x0, x1, size) - left) / (right - left) * rows.shape[1]
    y = (np.linspace(y0, y1, size) - bottom) / (top - bottom) * rows.shape[0]
    across, up = (np.flatnonzero((at >= 0) & (at < count)) for at, count in ((x, rows.shape[1]), (y, rows.shape[0])))
    if across.size and up.size:
        values = rows[np.ix_(y[up].astype(int), x[across].astype(int))]
        light[np.ix_(up, across)] = image.to_rgba(values)[..., :3].max(axis=-1)
    return light


# ----------------------------------------------------------------------- the key


class Key:
    """The key of a composite on the ``axes``: beside the image where the
    colorbar of an image is, or on it where there is no room. ``dark``: the
    theme of the axes round it; ``kelvin`` as of :func:`words`; ``size`` of its
    text in points; ``inside``: on the image in any case, as in a small pane.

    It stands in the first of four ways that leaves the image nearly its size
    (:meth:`fit`): whole; without the peaks; the names alone; the names on the
    image, in the quietest corner of the view (:meth:`settle`)."""

    def __init__(self, axes, drawing, dark=False, kelvin=False, size=SIZE, inside=False):
        self.axes, self.drawing, self.dark, self.size, self.inside = axes, drawing, dark, size, inside
        self.words = words(drawing.facts, kelvin)
        self.columns = 0  # of those beside the image: 3, 2 or 1, 0 where the names are on it
        self._artist = None

    def fit(self, left, right, bottom, top):
        """Stand beside the image if there is room between these margins of the
        axes (fractions of the figure, as subplots_adjust has them; ``right`` is
        that without a key), else on it. Returns the right margin to set."""
        width, height = self.axes.figure.get_size_inches() * 72
        (x0, x1), (y0, y1) = self.axes.get_xlim(), self.axes.get_ylim()
        tall = (top - bottom) * height * abs((x1 - x0) / (y1 - y0))  # (as wide as the height lets the image be)
        self.columns = 0
        if not self.inside:
            for columns in (3, 2, 1):
                need = _GAP + self._widths(columns)[1] + _EDGE
                room = min((right - left) * width, tall)
                if min((1 - left) * width - need, tall) >= _ENOUGH * room:
                    self.columns, right = columns, 1 - need / width
                    break
        self.settle()
        return right

    def settle(self):
        """Draw it, on the image in the corner where it hides the least of the
        view as it is now."""
        self.remove()
        if self.columns:
            self._artist = self._beside(self.columns)
            return
        self._artist = self._on_image("upper right")
        # (how much of the axes it takes, with the space to their edges)
        axes = self.axes.get_window_extent()
        box = self._artist.get_window_extent(self.axes.figure.canvas.get_renderer())
        share = (axes.x1 - box.x0) / axes.width, (axes.y1 - box.y0) / axes.height
        self._artist.loc = self._artist.codes[_quiet_corner(self._to_be_seen(), share)]

    def remove(self):
        if self._artist is not None:
            self._artist.remove()
            self._artist = None

    @contextmanager
    def whole(self, below=False):
        """While a file is saved: all of it, beside the image, or ``below`` the
        axes where a column is too narrow. It may stand out of the figure:
        save with ``bbox_inches="tight"``."""
        self.remove()
        self._artist = self._under_the_axes() if below else self._beside(3)
        try:
            yield
        finally:
            self.settle()

    def _beside(self, columns):
        from matplotlib.offsetbox import AnnotationBbox

        box = self._box(columns, *_INKS[self.dark])
        return self._add(
            AnnotationBbox(box, (1, 1), xycoords="axes fraction", xybox=(_GAP, 0), boxcoords="offset points",
                           box_alignment=(0, 1), frameon=False, pad=0, annotation_clip=False)
        )

    def _under_the_axes(self):
        from matplotlib.offsetbox import AnnotationBbox

        axes = self.axes
        axes.apply_aspect()
        # (under the ticks and what is written there)
        low = axes.get_tightbbox(axes.figure.canvas.get_renderer()).y0 - axes.get_window_extent().y0
        box = self._box(3, *_INKS[self.dark])
        return self._add(
            AnnotationBbox(box, (0, 0), xycoords="axes fraction", xybox=(0, low * 72 / axes.figure.dpi - 8),
                           boxcoords="offset points", box_alignment=(0, 1), frameon=False, pad=0, annotation_clip=False)
        )

    def _on_image(self, corner):
        from matplotlib.offsetbox import AnchoredOffsetbox

        artist = AnchoredOffsetbox(
            corner, child=self._box(1, INK, INK_SOFT, INK_SOFT, small=True), pad=0.75, borderpad=0.9, prop=dict(size=9)
        )
        artist.patch.set(facecolor=_GROUND, edgecolor="none", alpha=0.74)
        artist.patch.set_boxstyle("round", pad=0, rounding_size=0.45)
        return self._add(artist)

    def _add(self, artist):
        artist.set_zorder(12)
        artist.set_clip_on(False)
        return self.axes.add_artist(artist)

    def _to_be_seen(self):
        """[row, column] over the view, small: how bright it is, and much more
        inside the contours."""
        from matplotlib.path import Path

        (x0, x1), (y0, y1) = self.axes.get_xlim(), self.axes.get_ylim()
        light = _light(self.axes, self.drawing)
        size = 40
        busy = light.reshape(size, len(light) // size, size, -1).mean(axis=(1, 3))
        middles = (np.arange(size) + 0.5) / size
        cells = np.stack(np.meshgrid(x0 + middles * (x1 - x0), y0 + middles * (y1 - y0)), axis=-1).reshape(-1, 2)
        for line in self.drawing.lines():
            for path in line.paths:
                path = path[np.isfinite(path).all(axis=1)][:: max(1, len(path) // 60)]
                busy[Path(path).contains_points(cells).reshape(size, size)] += 2
        return busy

    # --- its box

    def _rows(self):
        """[(what makes its colours or None for a heading, [name, offset, value], far)]"""
        facts, words_ = self.drawing.facts, self.words
        rows = [(self._picture_ramp(i), row[:3], row.far) for i, row in words_.pictures]
        if facts.composite.kind == "polarisation" and self._polarised():
            return rows  # (the patch says what colour and light are)
        if any(words_.heading):
            rows.append((None, (words_.heading[0], "", words_.heading[1]), False))
        for i, row in words_.layers:
            colour = facts.composite.layers[i].colour or UNPOLARISED
            rows.append((_NO_IMAGE_RAMP if not row.drawn else colour, row[:3], False))
        return rows

    def _polarised(self):
        """Whether both Stokes I and V are drawn."""
        return self.drawing.facts.coloured == [0, 1]

    def _picture_ramp(self, i):
        facts = self.drawing.facts
        if i not in facts.under:
            return _NO_IMAGE_RAMP
        top = facts.composite.pictures[i].top
        if facts.coloured:
            return "#" + 3 * f"{round(255 * top):02x}"
        return facts.pictures[i].colormap or "gray"

    def _widths(self, columns):
        """(of each column of the rows, of the whole box), in points."""
        rows, small = self._rows(), self.size - 0.5
        widths = [
            max((_width(texts[k], small if ramp is None else self.size, _WEIGHTS[k]) for ramp, texts, _ in rows), default=0)
            for k in range(columns)
        ]
        lines = self.words.foot if columns == 3 else (self.words.short,)
        table = _RAMP[0] + 8 + sum(w + _COLUMN_GAP for w in widths if w) - _COLUMN_GAP if rows else 0
        patch = _PATCH[0] if self._polarised() else 0
        return widths, max([table, patch, *(_width(line, small) for line in lines)])

    def _box(self, columns, ink, soft, warning, small=False):
        from matplotlib.offsetbox import TextArea, VPacker

        parts = []
        if self._rows():
            parts.append(self._table(columns, ink, soft, warning))
        if self._polarised():
            parts.append(_polarised_patch(self.drawing.facts.layers[1].range.high, ink, soft, self.size, small))
        foot = self.words.foot if columns == 3 else [self.words.short] if self.words.short else []
        if foot and not (small and self._polarised()):  # (the small patch says it)
            style = dict(color=soft, fontsize=self.size - 0.5, linespacing=1.35)
            parts.append(TextArea("\n".join(foot), textprops=style))
        return VPacker(children=parts, align="left", pad=0, sep=6)

    def _table(self, columns, ink, soft, warning):
        """A row for each image: its colours, its name, when it was taken, its peak."""
        from matplotlib.offsetbox import DrawingArea
        from matplotlib.text import Text

        rows, size = self._rows(), self.size
        if columns < 3:
            rows = [row for row in rows if row[0] is not None]
        widths, line = self._widths(columns)[0], 1.62 * size
        table = DrawingArea(_RAMP[0] + 8 + sum(w + _COLUMN_GAP for w in widths if w) - _COLUMN_GAP, len(rows) * line)
        for number, (ramp, texts, far) in enumerate(rows):
            y, x = (len(rows) - number - 0.5) * line, _RAMP[0] + 8
            if ramp is not None:
                table.add_artist(_ramp(table, ramp, y))
            for k, (text, width) in enumerate(zip(texts, widths)):
                if text:
                    # (names from the left, figures to the right)
                    at, side = (x, "left") if k == 0 else (x + width, "right")
                    colour = soft if ramp in (None, _NO_IMAGE_RAMP) else (warning if far else soft) if k == 1 else ink
                    font = _font(text, size - (ramp is None) * 0.5, _WEIGHTS[k])
                    table.add_artist(Text(at, y, text, color=colour, fontproperties=font, ha=side, va="center_baseline"))
                x += width + _COLUMN_GAP if width else 0
        return table


_RAMP = 24, 7  # points: the bar of an image's colours
_COLUMN_GAP = 11
_WEIGHTS = "medium", "normal", "normal"  # of the names, the offsets, the values
_PATCH = 134, 34  # points: that of Stokes V and I


def _width(text, size, weight="normal"):
    """How wide a ``text`` is, in points."""
    from matplotlib.textpath import text_to_path

    if not text:
        return 0.0
    return text_to_path.get_text_width_height_descent(text, _font(text, size, weight), False)[0]


def _font(text, size, weight="normal"):
    """The font of a ``text``: the plots' own. The medium weight is asked of its
    first family alone, as Matplotlib logs a warning for every one without it."""
    from matplotlib import rcParams
    from matplotlib.font_manager import FontProperties

    family = rcParams["font.family"][0]
    if weight == "medium" and _characters_of_medium(family).issuperset(map(ord, text)):
        return FontProperties(family=family, size=size, weight=weight)
    return FontProperties(size=size)


@lru_cache(maxsize=4)
def _characters_of_medium(family):
    """What can be written in the medium weight of a font ``family``: nothing if it has none."""
    from matplotlib.font_manager import FontProperties, findfont, fontManager, get_font

    if not any(font.name == family and font.weight == 500 for font in fontManager.ttflist):
        return frozenset()
    return frozenset(get_font(findfont(FontProperties(family=family, weight=500))).get_charmap())


def _ramp(area, colour, y):
    """The colours of an image from its faintest to its brightest: from black
    to ``colour`` ("#rrggbb"), or a colormap."""
    from matplotlib import colormaps

    t = np.linspace(0, 1, 64)
    if colour.startswith("#"):
        rgb = t[:, None] * [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    else:
        rgb = colormaps[colour if colour in colormaps else "gray"](t)[:, :3]
    return _small_image(area, (0, y - _RAMP[1] / 2 - 0.5, _RAMP[0], _RAMP[1]), np.broadcast_to(rgb, (2, 64, 3)))


def _small_image(area, place, rgb):
    """An image in a box of the key: ``place`` is (left, bottom, width, height) in points."""
    from matplotlib.image import BboxImage
    from matplotlib.transforms import Bbox, TransformedBbox

    box = TransformedBbox(Bbox.from_bounds(*place), area.get_transform())
    image = BboxImage(box, interpolation="bilinear", origin="lower")
    image.set_data(rgb)
    return image


def _polarised_patch(full, ink, soft, size, small):
    """What the colours of Stokes I and V say: V/I from left to right, I upwards."""
    from matplotlib.offsetbox import DrawingArea
    from matplotlib.text import Text

    width, height = (96, 20) if small else (_PATCH[0] - 4, _PATCH[1])
    light, part = np.meshgrid(np.linspace(0, 1, 48), np.linspace(-full, full, 129), indexing="ij")
    values = [light.astype(np.float32), (light * part).astype(np.float32)]
    colours = mix(values, Signed(Table(0, 1, UNPOLARISED), (0, 0), full), threads=False)
    area = DrawingArea(width + 4, height + 38)
    area.add_artist(_small_image(area, (0, 26, width, height), colours[..., :3]))
    middle, end = width / 2, f"{_short(100 * full)} %"
    for x, y, text, colour, side in (
        (middle, height + 30, "V/I, light is I" if small else "V/I", soft, "center"),
        (0, 16, f"−{end}", ink, "left"),
        (middle, 16, "0", ink, "center"),
        (width, 16, f"+{end}", ink, "right"),
        (0, 5, "V < 0", soft, "left"),
        (width, 5, "V > 0", soft, "right"),
    ):
        area.add_artist(Text(x, y, text, color=colour, fontsize=size - (colour == soft) * 0.5, ha=side, va="baseline"))
    return area


def _quiet_corner(busy, share):
    """The corner of the view where a key that takes the ``share`` (across, up)
    of it hides the least of what is ``busy``. (The lower left has the beams.)"""
    size = len(busy)
    across, up = (min(size, max(1, round(size * part))) for part in share)
    corners = {
        "upper right": busy[-up:, -across:].mean(),
        "upper left": busy[-up:, :across].mean() * 1.02 + 1e-3,
        "lower right": busy[:up, -across:].mean() * 1.05 + 2e-3,
    }
    return min(corners, key=corners.get)
