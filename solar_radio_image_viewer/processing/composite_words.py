"""
What is said of a composite (processing/composite.py): its title, the text of
its tab, the words of its key and of the list of its layers.

They are written from the numbers it is drawn with (``Drawing.facts``), so that
they say what is seen. composite_look.py draws the key. No Qt here.
"""

import math
import os
import re
from datetime import timedelta
from typing import NamedTuple

from .composite_rules import ABOVE_NOISE, NO_IMAGE, frequency_text
from .image_meta import SOON, offset_text

NUMBERS = "no", "one", "two", "three", "four", "five", "six", "seven", "eight"
# From how many seconds on what offset_text says is longer: "+2.4 s", "+12.4 s", "+3 min 29 s"...
_LONGER = SOON, 10, 60, 600, 3600, 36_000, 86_400, 864_000
NONE_THERE = "no image"
FAR, FAR_CORONA = 600, 1800  # seconds from which the time of a picture under the colours is a warning


class Row(NamedTuple):
    """What is said of an image: in the key, in the list of the layers."""

    name: str  # "110.7 MHz", "AIA 171 Å", "13:26:01.2", "Stokes V"
    offset: str = ""  # its time against the title's: "+2.4 s"
    value: str = ""  # its peak; of a picture the part of the sky it is seen in: "2.3–6.3 R☉"
    far: bool = False  # its time is so far from the title's that this is a warning
    drawn: bool = True


class Words(NamedTuple):
    """The key of a composite."""

    pictures: tuple  # (the picture's number, Row) of those shown that have an image
    heading: tuple  # over the names and over the values of the layers
    layers: tuple  # (the layer's number, Row) of those shown, the highest frequency first
    foot: tuple  # the lines under them: how the images are scaled
    short: str  # that, where there is little room


def title(facts, over="", tenths=None):
    """The title of a composite: "2023-03-10 13:29:49.7 UTC · 6 frequencies,
    27.9–110.7 MHz over AIA 171 Å". ``over`` names the image shown where contours
    alone lie over it. ``tenths`` of a second: None as the time has them, True
    or False for the frames of a video, whose titles should keep their length."""
    what, shown, when = _what(facts), facts.shown, facts.time
    under = [_picture_name(facts.pictures[i]) for i in facts.under] or ([over] if over else [])
    if shown and under:
        what += f" over {_listed(under)}"
    if facts.composite.kind == "times":
        days = sorted({str(facts.layers[i].time.date()) for i in shown if facts.layers[i].time})
        return " · ".join([" to ".join(dict.fromkeys(days[:1] + days[-1:])), what] if days else [what])
    return f"{when:%Y-%m-%d} {_clock(when, tenths)} UTC · {what}" if when else what


def tab_text(facts, whole=False):
    """The same for a tab, which has little room: "13:29:49 · 6 frequencies",
    "13:29:49 · three channels", "13:29:49 · 110.7 MHz + AIA". ``whole``: with what
    three times and three channels are of, and all that the images lie over:
    "13:29:49 · 110.7 MHz at three times", "13:29:49 · 6 frequencies + AIA + C2"."""
    kind, count = facts.composite.kind, len(facts.shown)
    what = _what(facts, short=not whole or kind == "frequencies")
    if facts.under and (count == 1 or whole and count):
        under = facts.under if whole else facts.under[-1:]  # (in a tab the outermost of the pictures)
        what = " + ".join([what, *(_instrument(facts.pictures[i]) for i in under)])
    elif count > 1 and kind == "channels" and not whole:
        alike = len({_instrument(facts.layers[i]) for i in facts.shown}) == 1
        what = f"{_number(count)} {'channels' if alike else 'images'}"
    return f"{facts.time:%H:%M:%S} · {what}" if facts.time else what


def what_it_is(facts):
    """The same in a sentence: "6 frequencies over AIA 171 Å"."""
    what = _what(facts, short=True)
    under = [_picture_name(facts.pictures[i]) for i in facts.under]
    return f"{what} over {_listed(under)}" if facts.shown and under else what


def in_kelvin(facts, kelvin):
    """Whether the values of the layers are said in K where that is known: with
    ``kelvin`` (the viewer's switch to brightness temperature), and on one scale
    over frequencies, which is one of brightness temperature."""
    return kelvin or facts.one_scale and facts.composite.kind == "frequencies"


def words(facts, kelvin=False):
    """The :class:`Words` of a composite's key; ``kelvin`` as of
    :func:`in_kelvin`, here and in the functions below."""
    composite, kelvin = facts.composite, in_kelvin(facts, kelvin)
    kind, layers = composite.kind, [i for i, layer in enumerate(composite.layers) if layer.shown]
    layers = [i for i in layers if i in facts.shown or facts.layers[i].error]  # (Stokes I is seen in the colours alone)
    if kind == "frequencies":
        layers.reverse()  # (as in a spectrum the highest is on top)
    pictures = [i for i, picture in enumerate(composite.pictures) if picture.shown and picture.path]
    pictures = tuple((i, picture_row(facts, i)) for i in pictures)
    heading, foot, short = ("", ""), (), ""
    if layers:
        heading = {"times": "UTC"}.get(kind, ""), _heading(facts, kelvin)
        foot, short = _FEET[kind](facts, kelvin)
    elif len(pictures) > 1:
        foot, short = ("Each on its own range",), "Each on its own range"
    return Words(pictures, heading, tuple((i, layer_row(facts, i, kelvin)) for i in layers), tuple(foot), short)


def foot_of_all(several, kelvin=False):
    """What is said once for ``several`` composites (their Facts) whose keys have no room
    for it: the values of their images, where those are the same, and of how these are
    scaled what is true of them all. A line for each of the two, with " · " between the
    facts; "" with nothing to say."""
    first, each = several[0], [words(facts, kelvin) for facts in several]
    foot = list(each[0].foot)
    if any(one.foot != each[0].foot for one in each):
        if first.composite.kind == "frequencies" and _drawn_alike(several) and all(len(facts.shown) > 1 for facts in several):
            # (from 10% in one of them, where that is over the noise, and from 5 σ in another: "10% or 5 σ")
            foot = _foot_of_frequencies(_as_one(several), in_kelvin(first, kelvin))[0]
            if first.one_scale and not foot[0].startswith("One scale"):
                foot[0] = "One scale in each picture"
        else:
            foot = [line for line in foot if all(line in one.foot for one in each)]
    said, rows = [" · ".join(foot)], [row for _i, row in each[0].layers if row.value]
    said[0] = re.sub(r" · (?=[a-z])", " ", said[0])  # (a line that goes on with the sentence before it)
    if rows and all((one.heading, one.layers) == (each[0].heading, each[0].layers) for one in each):
        values = " · ".join(f"{row.name} {row.value}" for row in rows)
        said.insert(0, f"{column_text(first, kelvin)}: {values}")
    return "\n".join(filter(None, said))


def _drawn_alike(several):
    """Whether the same was chosen for ``several`` composites, whatever images they are of."""
    chosen = [
        (facts.composite._replace(layers=(), pictures=(), held=None, every=False), facts.one_scale, bool(facts.composite.held))
        for facts in several
    ]
    return all(one == chosen[0] for one in chosen)


def _as_one(several):
    """The images that are shown in ``several`` composites as those of one."""
    layers, drawn = zip(*((facts.composite.layers[i], facts.layers[i]) for facts in several for i in facts.shown))
    composite = several[0].composite
    held = composite.held and (drawn[0].range,) * len(layers)
    return several[0]._replace(composite=composite._replace(layers=layers, held=held), layers=drawn)


def as_in_others(facts, apart=(0, 0), own=True, kelvin=False):
    """The ``facts`` of a composite as those of the others of its series may be:
    one after the other what makes :func:`words` say longer things than now.
    ``apart``: how many seconds a layer, and a picture, get from the title's time
    at most; ``own``: each time has ranges, and peaks, of its own."""
    if facts.time:
        late = lambda images, most, gap: tuple(
            drawn._replace(time=facts.time + timedelta(seconds=gap)) if drawn.time and gap <= most else drawn
            for drawn in images
        )
        for gap in sorted({*_LONGER, *apart}):
            if 0 < gap <= max(apart):
                yield facts._replace(layers=late(facts.layers, apart[0], gap), pictures=late(facts.pictures, apart[1], gap))
    if not facts.shown:
        return
    # A source that has gone: its colour begins at its noise, and it has no contour
    layers, weakest = list(facts.layers), facts.shown[0]
    drawn = layers[weakest]
    layers[weakest] = drawn._replace(levels=(), range=drawn.range._replace(low=ABOVE_NOISE * drawn.sigma))
    yield facts._replace(layers=tuple(layers))
    for number in (444_444, 4.44e6) if own else ():  # (the longest there are: "4.44 × 10⁶")
        yield _as_large_as(facts, number, in_kelvin(facts, kelvin))


def _as_large_as(facts, number, kelvin):
    """The ``facts`` with ``number`` for the values the key gives of the layers,
    and with all that goes by these."""
    of_range, values = facts.composite.kind == "channels", {}
    for i in facts.shown:
        drawn = facts.layers[i]
        values[i] = (drawn.range.high if of_range else drawn.peak) * (kelvin and drawn.kelvin or 1)
    layers, values = list(facts.layers), {i: value for i, value in values.items() if value}  # (not of an empty image)
    for i, value in values.items():
        drawn, more = layers[i], number / (max(values.values()) if facts.one_scale else value)
        layers[i] = drawn._replace(
            peak=drawn.peak * more, sigma=drawn.sigma * more, levels=tuple(level * more for level in drawn.levels),
            range=drawn.range._replace(low=drawn.range.low * more, high=drawn.range.high * more),
        )
    return facts._replace(layers=tuple(layers))


def layer_row(facts, number, kelvin=False):
    """The :class:`Row` of a layer, shown or not."""
    composite, drawn, kelvin = facts.composite, facts.layers[number], in_kelvin(facts, kelvin)
    layer = composite.layers[number]
    if composite.kind == "times" and drawn.time:
        days = {other.time.date() for other in facts.layers if other.time}
        tenths = any(other.time.microsecond for other in facts.layers if other.time)
        name = (f"{drawn.time:%m-%d} " if len(days) > 1 else "") + _clock(drawn.time, tenths)
    elif composite.kind == "times":
        name = (offset_text(layer.offset) or "the title's time") if drawn.error else "no time"
    elif composite.kind == "polarization":
        name = f"Stokes {layer.stokes}"
    elif drawn.frequency:
        others = [other.frequency for other in facts.layers if other.frequency]
        name = frequency_text(drawn.frequency, _decimals(others))
    else:
        name = drawn.name or source_name(layer.source)
        if not name and drawn.error:
            name = _shortened(os.path.basename(layer.path))
        name = name or f"Image {number + 1}"
    if drawn.error:
        return Row(name, "", NONE_THERE if drawn.error == NO_IMAGE else "not drawn", drawn=False)
    offset = "" if composite.kind == "times" else _offset_of(drawn, facts.time)
    return Row(name, offset, _value(facts, number, kelvin))


def picture_row(facts, number):
    """The :class:`Row` of a picture under the colours, shown or not."""
    picture, drawn = facts.composite.pictures[number], facts.pictures[number]
    if drawn.error:
        name = drawn.name or source_name(picture.source) or _shortened(os.path.basename(picture.path)) or "Image"
        return Row(name, "", NONE_THERE if drawn.error == NO_IMAGE else "not drawn", drawn=False)
    value, (inner, outer) = "", drawn.ring
    if len(facts.under) > 1 and outer:
        value = f"{short_number(inner)}–{short_number(outer)} R☉" if inner else f"to {short_number(outer)} R☉"
    limit = FAR if picture.ring[0] is None else FAR_CORONA
    far = bool(facts.time and drawn.time and abs((drawn.time - facts.time).total_seconds()) >= limit)
    return Row(_picture_name(drawn), _offset_of(drawn, facts.time), value, far)


def column_text(facts, kelvin=False, pointer=False):
    """What the values in the list of the layers are, the key's or those at the
    ``pointer``: "Peak, Jy/beam", "At the pointer, Jy/beam"."""
    kind, kelvin = facts.composite.kind, in_kelvin(facts, kelvin)
    units = {_unit(facts.layers[i], kelvin) for i in facts.shown if not facts.layers[i].browse}
    if pointer:
        unit = units.pop() if len(units) == 1 and kind != "polarization" else ""
        return f"At the pointer{', ' if unit else ''}{unit}"
    if not units:
        return ""
    if kind == "polarization":
        return "Peak"
    heading = _heading(facts, kelvin)
    return f"Range{', ' if heading else ''}{heading}" if kind == "channels" else heading


def value_tip(facts, number):
    """What the value beside an image in the list is, by its number as in
    :func:`pointer_text`."""
    drawn, count = (*facts.layers, *facts.pictures)[number], len(facts.layers)
    there = "With the pointer on the image, its value there"
    if drawn.browse:
        there = "It has no values: it was made to be looked at, in 8 bits"
    if number >= count:
        seen = picture_row(facts, number - count).value
        rest = "How far from the centre of the Sun it is seen" if seen else ""
    elif drawn.browse:
        rest = ""
    else:
        rest = "Its range, from black to its brightest" if facts.composite.kind == "channels" else "Its peak"
    return ". ".join(filter(None, (rest, there)))


def pointer_text(facts, number, value, kelvin=False):
    """The ``value`` that an image has at the pointer, by its number, the layers
    before the pictures: with its unit where :func:`column_text` does not have
    it. "" without a value."""
    if value is None:
        return ""
    drawn, picture = (*facts.layers, *facts.pictures)[number], number >= len(facts.layers)
    kelvin = in_kelvin(facts, kelvin)
    several = len({_unit(facts.layers[i], kelvin) for i in facts.shown}) != 1
    unit = _unit(drawn, kelvin) if picture or several or facts.composite.kind == "polarization" else ""
    return f"{_figure(drawn, value, kelvin)} {unit}".rstrip()


def source_name(source):
    """An instrument as the images of it are called here, by its name at
    Helioviewer: "AIA 171" is "AIA 171 Å"."""
    return re.sub(r" (\d+)$", r" \1 Å", source)


def _picture_name(drawn):
    """What a picture is called: a radio image lies under the others too."""
    return drawn.name or (frequency_text(drawn.frequency) if drawn.frequency else "Image")


def _instrument(drawn):
    """What took a picture, in a word: "AIA", "C2"."""
    return _picture_name(drawn).removeprefix("LASCO ").partition(" ")[0]


def _shortened(name, most=26):
    """A file's ``name`` with its beginning and its end where it is a long one."""
    return name if len(name) <= most else f"{name[: most // 2]}…{name[-(most // 2) + 1 :]}"


def figure_text(value):
    """A ``value`` to four figures, as the cursor's readout and the Image block
    beside it have it: "0.0123", "141,200", from a million on "5.953 × 10⁶"."""
    if not math.isfinite(value):
        return "–"
    mantissa, _, exponent = f"{abs(value):.3e}".partition("e")
    power, sign = int(exponent), "−" if value < 0 else ""
    if value and not -3 <= power < 6:
        return f"{sign}{float(mantissa):g} × 10{str(power).translate(_RAISED)}"
    # (rounded first: 9999.6 is 10,000)
    number = f"{float(f'{mantissa}e{power}'):,.{max(0, 3 - power)}f}"
    return sign + (number.rstrip("0").rstrip(".") if "." in number else number)


_RAISED = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")


def short_number(value):
    """A number without zeros at its end: "6.3", "30"."""
    return f"{value:.4g}"


def names_beside(facts):
    """{the number of a layer: its frequency} for the names beside the contours:
    in whole MHz where that tells them apart. Empty if one does not say it."""
    frequencies = {i: facts.layers[i].frequency for i in facts.shown}
    known = sorted(frequencies.values(), key=lambda f: f or 0)
    if facts.composite.kind != "frequencies" or not known or not known[0]:
        return {}
    whole = known[-1] < 1e9 and all(high - low >= 1.5e6 for low, high in zip(known, known[1:]))
    decimals = _decimals(known, least=0 if whole else 1)
    return {i: frequency_text(frequency, decimals) for i, frequency in frequencies.items()}


def beams_texts(facts, rings, larger):
    """What stands under the beams, the longest first: ``rings`` of them are
    drawn, those of the layers ``larger`` are too large for the view."""
    word = "Beams" if rings > 1 or len(larger) > 1 else "Beam"
    if not larger:
        return (word,)
    if not rings:
        return f"{word} too large for this view", f"{word} too large"
    names = [layer_row(facts, i).name for i in larger]
    unit = " " + names[-1].rpartition(" ")[2]
    if all(name.endswith(unit) for name in names):  # (not "30.5 MHz and 34.8 MHz")
        names[:-1] = [name.removesuffix(unit) for name in names[:-1]]
    named = (f"{word}, larger at {_listed(names)}",) if len(names) <= 3 else ()
    return *named, f"{word}, larger at {_number(len(larger))} more", f"{word}, some larger"


def _what(facts, short=False):
    """What is shown, without the time and what it lies over."""
    kind, shown = facts.composite.kind, facts.shown
    drawn = [facts.layers[i] for i in shown]
    if not drawn:
        return _listed([_picture_name(facts.pictures[i]) for i in facts.under]) or "No image"
    names = [layer.name or "an image" for layer in drawn]
    frequencies = sorted({layer.frequency for layer in drawn if layer.frequency})
    one = frequency_text(frequencies[0]) if frequencies else names[0]
    if kind == "polarization":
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


def _heading(facts, kelvin):
    """What the values of the layers are."""
    kind, shown = facts.composite.kind, facts.shown
    units = {_unit(facts.layers[i], kelvin) for i in shown if not facts.layers[i].browse}
    if not units or kind == "polarization":
        return ""
    unit = units.pop() if len(units) == 1 else ""
    if kind == "channels":
        return unit
    return f"{'Peak' if _to_their_peaks(facts) or facts.one_scale else 'Full at'}{', ' if unit else ''}{unit}"


def _value(facts, number, kelvin):
    """What the key says of a layer beside its name: its peak, or where it is
    full if that is not its peak. Nothing of a picture of 8 bits, whose values
    were not measured."""
    drawn, kind, shown = facts.layers[number], facts.composite.kind, facts.shown
    if drawn.browse:
        return ""
    several = len({_unit(facts.layers[i], kelvin) for i in shown}) > 1
    unit = f" {_unit(drawn, kelvin)}".rstrip() if several or kind == "polarization" else ""
    if kind == "channels":
        return f"to {_figure(drawn, drawn.range.high, kelvin)}{unit}"
    own = kind == "polarization" or facts.one_scale or _to_their_peaks(facts)
    return _figure(drawn, drawn.peak if own else drawn.range.high, kelvin) + unit


def _to_their_peaks(facts):
    """Whether each layer is full at its own peak. (One that is so now may not
    be in the next image where the ranges are held.)"""
    held = any((facts.composite.held or ())[: len(facts.layers)])
    return not held and all(
        math.isclose(facts.layers[i].range.high, facts.layers[i].peak, rel_tol=1e-6) for i in facts.shown
    )


def _figure(drawn, value, kelvin):
    return figure_text(value * drawn.kelvin if kelvin and drawn.kelvin else value)


def _unit(drawn, kelvin):
    return "K" if kelvin and drawn.kelvin else drawn.unit


# --- the lines under the key


def _foot_of_frequencies(facts, kelvin):
    composite, shown = facts.composite, [facts.layers[i] for i in facts.shown]
    if not shown:
        return (), ""
    highs = [_figure(drawn, drawn.range.high, kelvin) for drawn in shown]
    scale = ""
    if len(shown) > 1:
        scale = "Each to its own peak" if _to_their_peaks(facts) else "Each on its own range"
        if facts.one_scale and len(set(highs)) == 1:
            scale = f"One scale, to {highs[0]} {_unit(shown[0], kelvin)}".rstrip()
    colour = lines = ""
    if composite.colour:
        colour = f"Colour from {_starts(shown)}"
        if len(shown) == 1 and colour.endswith("%") and _to_their_peaks(facts):
            colour += " of the peak"
    if composite.contours:
        parts = [sorted(round(100 * level / drawn.range.high, 1) for level in drawn.levels) for drawn in shown]
        every = sorted(set().union(*parts))
        if every:
            lines = f"line{'s' if len(every) > 1 else ''} at {_listed([short_number(part) for part in every])}%"
            if len(shown) > 1 and any(part != every for part in parts):
                lines += " where clear of the noise"
        else:
            lines = "no lines, too close to the noise"
    said = f"{colour}, {lines}"
    lines = lines[:1].upper() + lines[1:]
    if not (colour and lines) or len(shown) == 1 or len(said) > 36:
        said = [colour, lines]
    else:
        said = [said]
    if colour and len(shown) > 1:  # (where they overlap the others are not seen in the colours)
        said.append("The strongest gives the colour")
    short = scale.partition(",")[0]
    if not colour and lines.endswith("%") and _to_their_peaks(facts):
        short = f"{lines} of {'each' if len(shown) > 1 else 'the'} peak"
    return [line for line in (scale, *said) if line], short


def _starts(layers):
    """From where the ``layers`` have a colour, as the numbers have it: "10%",
    "5 σ", "10% or 5 σ", and "5 to 20%" where that was typed."""
    parts, noise = set(), False
    for drawn in layers:
        if drawn.sigma and math.isclose(drawn.range.low, ABOVE_NOISE * drawn.sigma, rel_tol=1e-6):
            noise = True
        else:
            parts.add(round(100 * drawn.range.low / drawn.range.high, 1) if drawn.range.high else 0.0)
    said = [" to ".join(short_number(part) for part in dict.fromkeys((min(parts), max(parts)))) + "%"] if parts else []
    return " or ".join(said + ([f"{ABOVE_NOISE} σ"] if noise else []))


def _foot_of_times(facts, kelvin):
    shown = [facts.layers[i] for i in facts.shown]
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
    foot = [scale] + (["Grey where nothing changed"] if len(shown) > 1 else [])
    parts = sorted({round(100 * level / drawn.peak, 1) for drawn in shown for level in drawn.levels})
    if parts:
        foot.append(f"Line{'s' if len(parts) > 1 else ''} at {_listed([short_number(part) for part in parts])}% of each peak")
    return foot, scale.partition(",")[0]


def _foot_of_channels(facts, kelvin):
    count = len(facts.shown)
    if count < 2:
        return (), ""
    every = "both" if count == 2 else f"all {_number(count)}"
    return (f"Each on its own range, {every}", "balanced to grey on the disk"), "Each on its own range"


def _foot_of_stokes(facts, kelvin):
    foot, short = [], ""
    if 0 in facts.shown:
        i = facts.layers[0]
        foot = [f"Brightness is Stokes I, to {_figure(i, i.range.high, kelvin)} {_unit(i, kelvin)}".rstrip()]
        short = "Brightness is Stokes I"
    if 1 in facts.shown and facts.layers[1].levels:
        v = facts.layers[1]
        at = _listed([short_number(level / v.sigma) for level in sorted(v.levels) if level > 0])
        foot.append(f"Lines where V reaches {at} σ, dashed where negative")
    return foot, short


_FEET = {
    "frequencies": _foot_of_frequencies,
    "times": _foot_of_times,
    "channels": _foot_of_channels,
    "polarization": _foot_of_stokes,
}


# --- small words


def _clock(time, tenths=None):
    tenths = time.microsecond if tenths is None else tenths
    return f"{time:%H:%M:%S}" + (f".{time.microsecond // 100_000}" if tenths else "")


def _offset_of(drawn, time):
    if time is None:
        return ""
    return "no time" if drawn.time is None else offset_text((drawn.time - time).total_seconds())


def when_text(taken, picture=None):
    """When an image was ``taken``: "13:26:41.5 UTC", with its day where the
    ``picture`` it is in is of another one; "" if nobody says."""
    if taken is None:
        return ""
    day = "" if picture is None or taken.date() == picture.date() else f"{taken:%Y-%m-%d} "
    return f"{day}{_clock(taken)} UTC"


def in_words(offset):
    """What :func:`offset_text` gave, in words: "2.4 s later"; "" for ""."""
    return f"{offset[1:]} {'later' if offset[0] == '+' else 'earlier'}" if offset[:1] in ("+", "−") else offset


def meaning_text(facts):
    """What the colours of a composite say, or its lines without any, in a sentence."""
    composite = facts.composite
    if composite.kind == "channels":
        return "Each wavelength in one colour of light: where all of them are bright it is white"
    if composite.kind == "polarization":
        light, lines = "Brightness is Stokes I, red where V is above 0, blue where it is below", "Lines of Stokes V, dashed where it is below 0"
        return light if composite.colour else lines
    if not composite.colour:
        return "Lines of equal brightness, each in the colour of its image"
    if composite.kind == "times":
        return "Grey is what stayed the same, a colour what was brighter at that time"
    said = [] if len(composite.layers) < 2 else ["The colour says which image is the strongest there, the brightness how strong it is"]
    if facts.coloured:
        said.append("What is underneath is grey: the colours are those of the images over it. With Contour lines it has a colormap of its own")
    return ". ".join(said)


def _listed(names):
    """"a, b and c"."""
    return " and ".join(part for part in (", ".join(names[:-1]), *names[-1:]) if part)


def _number(count):
    return NUMBERS[count] if count < len(NUMBERS) else str(count)


def _decimals(frequencies, least=1):
    """How many decimals tell the ``frequencies`` (Hz) apart in MHz or GHz."""
    different = len(set(frequencies))
    return next((n for n in range(least, 4) if len({frequency_text(f, n) for f in frequencies}) == different), 4)
