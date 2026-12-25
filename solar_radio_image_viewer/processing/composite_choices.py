"""
What can be made of the image on screen together with others: the rows of the
card that starts a composite (ui/composite_card.py) and the commands of the
menu, each with the images it is made of, or with why it cannot be made.

The menus have their names from here as the application starts: the engine is
imported where it is needed. No Qt here.
"""

from datetime import datetime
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
MADE = "frequencies", "contours", "euv", "corona", "radio"
LATER = "Not in this version yet"
LOOKING = "Looking…"

FROM_HELIOVIEWER = "from Helioviewer"
# Its instruments there are to choose from, as it calls them
EUV = "AIA 171", "AIA 193", "AIA 211", "AIA 304", "SUVI 195", "EIT 195"
CORONAGRAPHS = "LASCO C2", "LASCO C3", "COR2-A"
INTENSITIES = "I", "L", "RR", "LL", "XX", "YY"  # the Stokes products without a sign


class Open(NamedTuple):
    """An image that is open in another pane."""

    path: str
    name: str  # "AIA 171 Å", "110.74 MHz"
    kind: str  # as that of Shown
    time: Optional[datetime] = None
    layers: tuple = ()  # of a radio image: what it gives a composite, itself or those of its own


class Shown(NamedTuple):
    """The image on screen, as far as the rows depend on it."""

    path: str  # as its Around has it
    kind: str = "radio"  # or a picture of the disk, "euv", or of the "corona"
    name: str = ""  # of a picture: "LASCO C2"
    time: Optional[datetime] = None  # UTC, naive
    frequency: Optional[float] = None  # Hz
    plane: int = 0  # of a cube
    product: str = "I"  # the Stokes product shown
    stokes: tuple = ("I",)  # the Stokes parameters its file has
    no_place: str = ""  # why no other image can be put on it
    beside: tuple = ()  # the names of all images of its page, if there are several
    open: tuple = ()  # the Open images of the other panes
    under: tuple = ()  # of which kinds the pictures of its composite are

    @property
    def clock(self):
        """When it was taken: "13:26:21"."""
        return f"{self.time:%H:%M:%S}" if self.time else ""


class Option(NamedTuple):
    """One of the images, or the ways, there are to choose from in a row."""

    name: str
    said: str = ""  # what the row would be made of with it, in the place of what the Choice says
    why: str = ""  # why it cannot be chosen
    path: str = ""  # an image that is open, or was chosen
    source: str = ""  # Helioviewer's name of the instrument whose image is fetched
    listed: str = ""  # its name among the others, where that has to say more
    layers: tuple = ()  # what an open radio image gives a composite: see Open


A_FILE = Option("Image file…", "A FITS file or CASA image you choose")


class Choice(NamedTuple):
    """A row of the card."""

    kind: str
    said: str  # what it would be made of, or why it cannot be made
    title: str = ""
    possible: bool = True
    looking: bool = False  # that is not known yet
    elsewhere: bool = False  # its images may be in another folder
    options: tuple = ()  # what there is to choose about it: an Option each, or (with ``most``) names
    chosen: tuple = ()  # which of the options are chosen, by number
    always: tuple = ()  # which of them always are
    most: int = 0  # so many of them can be; 0: always one

    @property
    def option(self):
        """The Option chosen, where there are some."""
        return self.options[self.chosen[0]] if self.options and not self.most else None


def choices(shown, around=None, picked: Optional[dict] = None, why=""):
    """The :class:`Choice` rows for the image ``shown``. ``around`` is its
    companions.Around, None while that is still looked for, or if it was not
    found, and then ``why``. ``picked``: what was chosen the last time, by kind
    of row, as :func:`to_remember` has it."""
    if shown.kind == "radio":
        rows = [
            _frequencies(shown, around),
            _euv(shown),
            _corona(shown),
            _contours(shown, around),
            _times(around),
            _stokes(shown),
        ]
    elif shown.kind == "euv":
        rows = [
            _radio(shown),
            Choice("channels", f"AIA 211, 193 and 171 as red, green and blue, {FROM_HELIOVIEWER}"),
            _corona(shown),
            _times(around),
        ]
    else:
        rows = [
            _radio(shown),
            _euv(shown)._replace(title="An EUV image in its middle"),
            _corona(shown)._replace(title="Another coronagraph round it"),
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
        said = LATER if row.possible or row.looking else row.said
        return row._replace(said=said, possible=False, looking=False, options=())
    if not row.options:
        return row
    if row.most:
        same = picked is not None and picked[0] == row.options
        return row._replace(chosen=picked[1]) if same else row
    can = [i for i, option in enumerate(row.options) if not option.why]
    last = next((i for i in can if row.options[i].name == picked), None)
    return row._replace(chosen=(can[0] if last is None else last,))


def to_remember(choice):
    """What was chosen in the row of a ``choice``, for the next time: which of
    its ticks, or the name of its option. None of an image chosen by hand."""
    if choice.most:
        return choice.options, choice.chosen
    return choice.option.name if choice.option and not choice.option.path else None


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


def _euv(shown):
    said = f"The one nearest {shown.clock}, {FROM_HELIOVIEWER}"
    return Choice("euv", said, options=(*_opened(shown, "euv"), *_from_helioviewer(shown, EUV, said), A_FILE))


def _corona(shown):
    said = f"The one nearest {shown.clock}, {FROM_HELIOVIEWER}"
    if shown.kind == "radio" and "euv" not in shown.under:
        middle = _in_the_middle(shown)
        said = f"With {middle.name} in its middle, {FROM_HELIOVIEWER}" if middle else said
    options = *_opened(shown, "corona"), *_from_helioviewer(shown, CORONAGRAPHS, said), A_FILE
    return Choice("corona", said, options=tuple(one for one in options if one.name != shown.name or one.path))


def _in_the_middle(shown):
    """The Option of the EUV image that goes with that of a coronagraph where
    none is there yet: the first there is."""
    return next((option for option in _euv(shown).options if not option.why and (option.path or option.source)), None)


def _radio(shown):
    options = *_opened(shown, "radio"), A_FILE
    return Choice("radio", A_FILE.said, options=options)


def _opened(shown, kind):
    """The images of this ``kind`` that are open in other panes, the nearest in
    time first."""

    def apart(image):
        return abs((image.time - shown.time).total_seconds()) if image.time and shown.time else float("inf")

    options = []
    for image in sorted((image for image in shown.open if image.kind == kind), key=apart):
        said = "Open in another tab"
        if apart(image) < float("inf"):
            said += f", {_from_it((image.time - shown.time).total_seconds())}"
        listed = f"{image.name}, {image.time:%H:%M:%S}" if image.time else image.name
        options.append(Option(image.name, said, path=image.path, listed=f"{listed}, open", layers=image.layers))
    return options


def _from_helioviewer(shown, names, said):
    """An Option for each of these instruments of Helioviewer."""
    from ..helioviewer_catalog import KNOWN_SOURCES, named

    options = []
    for name in names:
        why, source = "", named(KNOWN_SOURCES, name)
        if shown.time is None:
            why = "The image on screen does not say when it was taken"
        elif not source.covers(shown.time.date()):
            why = f"Helioviewer has {name} {source.date_note(shown.time.date())}"
        options.append(Option(name, said, why, source=name))
    return options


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
    return Choice("stokes", "Its polarization in red (+) and blue (−) over its brightness")


# ------------------------------------------------------------- made of a row


def layers_of(product):
    """The Stokes product of the images beside one that is shown in ``product``:
    the same, or I beside one with a sign, which no colour from faint to bright
    can say."""
    return product if product in INTENSITIES else "I"


def made_of(choice, shown, found=(), before=None):
    """The composite of a ``choice``, of the kinds in MADE. What the composite
    ``before`` has besides stays, and what the user has set in it. ``found``: the
    images of the other frequencies (Around.spectrum). It reads the headers of
    pictures: call it on a thread."""
    if choice.kind in ("frequencies", "contours"):
        return _of_frequencies(choice, shown, found, before)
    if before is None or before.kind != "frequencies":
        before = _alone(shown)
    if choice.kind == "radio":
        return _with_radio(before, choice.option)
    disks = [picture for picture in before.pictures if not picture.ring[0]]
    coronas = [picture for picture in before.pictures if picture.ring[0]]
    if choice.kind == "euv":
        disks = [_picture(choice.option)]
    else:
        new, middle = _picture(choice.option), _in_the_middle(shown)
        coronas = [*(picture for picture in coronas if picture.ring != new.ring), new]
        if not disks and shown.kind == "radio" and middle:
            disks = [_picture(middle)]
    return _over(before, [*disks, *coronas])


def _alone(shown):
    """The composite of the image ``shown`` alone, to put others with it."""
    from .composite import Layer, new_composite, pictures_of

    if shown.kind != "radio":
        return new_composite("frequencies", (), pictures_of([shown.path]))
    return new_composite("frequencies", [Layer(shown.path, layers_of(shown.product), shown.plane, shown.frequency)])


def _of_frequencies(choice, shown, found, before):
    from .composite import Layer, new_composite

    chosen, product = [found[i] for i in choice.chosen], layers_of(shown.product)
    layers = [Layer(one.path, product, one.plane, one.frequency) for one in chosen]
    settings, pictures = dict(contours=True), before.pictures if before else ()
    if before is not None and before.kind == "frequencies":
        kept = {_hertz(layer): layer for layer in without_given_colours(before).layers}
        layers = [kept.get(_hertz(layer), layer) for layer in layers]
        settings = {name: getattr(before, name) for name in ("contours", "floor", "levels", "scale")}
    if choice.kind == "contours":
        settings["contours"] = True
    return new_composite("frequencies", layers, pictures, colour=choice.kind == "frequencies", **settings)


def _hertz(layer):
    """The frequency of a ``layer`` to tell it from others by."""
    return layer.frequency and round(layer.frequency)


def _over(composite, pictures):
    """The layers of the ``composite`` over these ``pictures``."""
    from .composite import MOST_PICTURES, in_order

    if len(pictures) > MOST_PICTURES:
        raise ValueError(f"At most {MOST_PICTURES} images can lie under the colours: take one out first")
    return composite._replace(pictures=in_order(pictures))


def _with_radio(composite, option):
    """The ``composite`` with radio images over its pictures: those of an
    ``option`` that is open, or in a file. One of a frequency that is there
    already takes its place."""
    from .composite import Layer, new_composite
    from .image_meta import image_header, plane_frequency

    layers = option.layers or (Layer(option.path, frequency=plane_frequency(image_header(option.path))),)
    layers = [layer._replace(like=layer.path) for layer in layers]
    taken = {_hertz(layer) for layer in layers}
    others = [layer for layer in without_given_colours(composite).layers if _hertz(layer) not in taken]
    settings = {name: getattr(composite, name) for name in ("colour", "contours", "floor", "levels", "scale")}
    return new_composite("frequencies", [*others, *layers], composite.pictures, **settings)


def _picture(option):
    """The Picture of an ``option``: of a file, or of an image that is still to
    be fetched. Of a file that cannot be read too: its row says why it is not
    drawn."""
    from .composite import Picture, picture_from, pictures_of

    if not option.path:
        return picture_from(option.source)
    try:
        return pictures_of([option.path])[0]
    except Exception:
        return Picture(option.path)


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


def _from_it(seconds):
    """How far an image is from the one on screen: "3 min 24 s later"."""
    from .composite_words import offset_text

    offset = offset_text(seconds)
    return f"{offset[1:]} {'later' if seconds > 0 else 'earlier'}" if offset else "at the same time"


def _listed(names):
    """"a, b and c"."""
    return " and ".join(filter(None, (", ".join(names[:-1]), *names[-1:])))
