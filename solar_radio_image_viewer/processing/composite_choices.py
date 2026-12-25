"""
What can be made of the image on screen together with others: the rows of the
card that starts a composite (ui/composite_card.py) and the commands of the
menu, each with the images it is made of, or with why it cannot be made.

The menus have their names from here as the application starts: the engine is
imported where it is needed. No Qt here.
"""

from typing import NamedTuple, Optional

from .companions import spread

# What can be made, by its kind: "files" are chosen by hand
TITLES = {
    "page": "The images of this page",
    "frequencies": "All frequencies at this time",
    "channels": "Three EUV channels",
    "radio": "Radio over it",
    "euv": "Over an EUV image",
    "corona": "Inside a coronagraph image",
    "contours": "Contours of every frequency",
    "times": "Three times",
    "stokes": "Stokes I and V",
    "files": "Choose images…",
}
# Those that can be made so far; the others stand there greyed until they can
MADE = "frequencies", "contours"
LATER = "Not in this version yet"
LOOKING = "Looking…"

FROM_HELIOVIEWER = "from Helioviewer"
EUV = "AIA 171", "AIA 193", "AIA 211", "AIA 304", "SUVI 195", "Image file…"
CORONAGRAPHS = "LASCO C2", "LASCO C3", "COR2 A", "Image file…"
INTENSITIES = "I", "L", "RR", "LL", "XX", "YY"  # the Stokes products without a sign


class Shown(NamedTuple):
    """The image on screen, as far as the rows depend on it."""

    path: str  # as its Around has it
    radio: bool = True  # else a picture of an instrument, of the EUV or a coronagraph
    clock: str = ""  # when it was taken: "13:26:21"
    product: str = "I"  # the Stokes product shown
    stokes: tuple = ("I",)  # the Stokes parameters its file has
    no_place: str = ""  # why no other image can be put on it
    beside: tuple = ()  # the names of all images of its page, if there are several


class Choice(NamedTuple):
    """A row of the card."""

    kind: str
    said: str  # what it would be made of, or why it cannot be made
    title: str = ""
    possible: bool = True
    looking: bool = False  # that is not known yet
    elsewhere: bool = False  # its images may be in another folder
    options: tuple = ()  # what there is to choose about it, by name
    chosen: tuple = ()  # which of the options are chosen, by number
    always: tuple = ()  # which of them always are
    most: int = 0  # so many of them can be; 0: always one


def choices(shown, around=None, picked: Optional[dict] = None, why=""):
    """The :class:`Choice` rows for the image ``shown``. ``around`` is its
    companions.Around, None while that is still looked for, or if it was not
    found, and then ``why``. ``picked``: the options and the numbers of those
    chosen the last time, by kind of row."""
    if shown.radio:
        rows = [
            _frequencies(shown, around),
            Choice("euv", f"The one nearest {shown.clock}, {FROM_HELIOVIEWER}", options=EUV),
            Choice("corona", f"With AIA 171 in its middle, {FROM_HELIOVIEWER}", options=CORONAGRAPHS),
            _contours(shown, around),
            _times(around),
            _stokes(shown),
        ]
    else:
        rows = [
            Choice("channels", f"AIA 211, 193 and 171 as red, green and blue, {FROM_HELIOVIEWER}"),
            Choice("radio", "A radio image of a tab, or a file", options=("Open tab", "Image file…")),
            Choice("corona", f"The one nearest {shown.clock}, {FROM_HELIOVIEWER}", options=CORONAGRAPHS),
            _times(around),
        ]
    if len(shown.beside) > 1:
        rows.insert(0, Choice("page", _listed(shown.beside), f"The {len(shown.beside)} images of this page"))
    if why:
        rows = [row._replace(said=why, looking=False, elsewhere=row.kind in MADE) if row.looking else row for row in rows]
    rows = [row._replace(title=row.title or TITLES[row.kind]) for row in rows]
    return [_as_it_stands(row, shown, (picked or {}).get(row.kind)) for row in rows]


def _as_it_stands(row, shown, picked):
    """The ``row`` greyed where no other image can be put on the one ``shown``,
    or where it cannot be made yet, and with what was ``picked`` the last time
    where that is there to be chosen."""
    if shown.no_place:
        return row._replace(said=shown.no_place, possible=False, looking=False, elsewhere=False, options=())
    if row.kind not in MADE:
        return row._replace(said=LATER if row.possible or row.looking else row.said, possible=False, looking=False)
    if picked is not None and picked[0] == row.options:
        return row._replace(chosen=picked[1])
    return row


def _frequencies(shown, around):
    from .composite import MOST_COLOURS

    row = Choice("frequencies", LOOKING, looking=True, possible=False)
    if around is None:
        return row
    found, why = around.spectrum(), around.why_alone()
    if why:
        return row._replace(said=why, looking=False, elsewhere=around.own.frequency is not None)
    of = layers_of(shown.product)
    said = f"{span_of(found)}, {_apart(found)}" + (f", Stokes {of}" if shown.product != "I" else "")
    return row._replace(said=said, looking=False, possible=True, **_ticks(around, MOST_COLOURS))


def _contours(shown, around):
    from .composite import MOST_LINES

    row = Choice("contours", LOOKING, looking=True, possible=False)
    if around is None:
        return row
    why = around.why_alone()
    if why:  # (which the row of the frequencies says whole)
        return row._replace(said=why.partition(",")[0], looking=False)
    said = "The 50 % contour of each, over this image"
    return row._replace(said=said, looking=False, possible=True, **_ticks(around, MOST_LINES))


def _ticks(around, most):
    """The frequencies there are ``around`` the image as options, up to ``most``
    of them chosen."""
    found, own = around.spectrum(), around.itself
    chosen = spread(found, own, most)
    return dict(
        options=tuple(names_of(found)),
        chosen=tuple(i for i, one in enumerate(found) if one in chosen),
        always=(found.index(own),),
        most=most,
    )


def _times(around):
    row = Choice("times", LOOKING, looking=True, possible=False)
    if around is None:
        return row
    if around.times(1) is None:
        why = "The folder has no images before and after this one" if around.own.time else "No time in its header"
        return row._replace(said=why, looking=False)
    return row._replace(said="The image before this one, this one and the one after it", looking=False, possible=True)


def _stokes(shown):
    if not {"I", "V"} <= set(shown.stokes):
        why = f"This image has Stokes {_listed(shown.stokes)} only" if shown.stokes else "This image has no Stokes V"
        return Choice("stokes", why, possible=False)
    return Choice("stokes", "Its polarisation in red (+) and blue (−) over its brightness")


# ------------------------------------------------------------- made of a row


def layers_of(product):
    """The Stokes product of the images beside one that is shown in ``product``:
    the same, or I beside one with a sign, which no colour from faint to bright
    can say."""
    return product if product in INTENSITIES else "I"


def made_of(choice, shown, found, before=None):
    """The composite of a ``choice``, of the kinds in MADE: of those of the
    images ``found`` (Around.spectrum) that are chosen in it. What the user has
    set in the composite ``before`` stays, of the same frequencies."""
    from .composite import Layer, new_composite

    chosen, product = [found[i] for i in choice.chosen], layers_of(shown.product)
    layers = [Layer(one.path, product, one.plane, one.frequency) for one in chosen]
    settings, pictures = dict(contours=True), ()
    if before is not None and before.kind == "frequencies":
        kept = {layer.frequency: layer for layer in without_given_colours(before).layers}
        layers = [kept.get(layer.frequency, layer) for layer in layers]
        settings = {name: getattr(before, name) for name in ("contours", "floor", "levels", "scale")}
        pictures = before.pictures
    if choice.kind == "contours":
        settings["contours"] = True
    return new_composite("frequencies", layers, pictures, colour=choice.kind == "frequencies", **settings)


def without_given_colours(composite):
    """The ``composite`` without the colours that its layers were given, for
    new_composite to give them others among others. Those the user chose stay."""
    from .colour_mixing import palette
    from .composite import MOST_LINES

    given = {colour for count in range(1, MOST_LINES + 1) for colour in palette(count)}
    layers = [layer._replace(colour="") if layer.colour in given else layer for layer in composite.layers]
    return composite._replace(layers=tuple(layers))


# ------------------------------------------------------------------ the words


def names_of(found):
    """The names of the images ``found``, by their frequencies: with as many
    decimals as tell them apart."""
    from .composite_rules import frequency_text

    for decimals in range(1, 5):
        names = [frequency_text(one.frequency, decimals) for one in found]
        if len(set(names)) == len(names):
            break
    return names


def span_of(found):
    """Their frequencies from the lowest to the highest: "36.8–240.1 MHz"."""
    from .composite_rules import frequency_text

    low, high = (frequency_text(one.frequency) for one in (found[0], found[-1]))
    unit = " " + high.rpartition(" ")[2]
    return f"{low.removesuffix(unit)}–{high}"


def _apart(found):
    """How far in time the images ``found`` are from the one on screen."""
    most = max(abs(one.seconds) for one in found)
    if most < 0.05:
        return "all at the same time"
    return f"within {most:.1f} s" if most < 60 else f"within {most / 60:.0f} min"


def _listed(names):
    """"a, b and c"."""
    return " and ".join(filter(None, (", ".join(names[:-1]), *names[-1:])))
