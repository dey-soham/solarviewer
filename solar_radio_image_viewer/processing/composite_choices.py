"""
What can be made of the image on screen together with others in one picture: the
rows of the Combine card (ui/combine_card.py) under Composite and the commands of
the menu, each with the images it is made of, or with why it cannot be made.
Those side by side and the differences are in combine_choices.py.

The menus have their names from here as the application starts: the engine is
imported where it is needed. No Qt here.
"""

from datetime import datetime, timedelta
from math import inf, isclose
from typing import NamedTuple, Optional

from .companions import NEAR, spread
from .instruments import MAGNETOGRAPHS

# What can be made, by its kind: "files" are chosen by hand, which is no row
TITLES = {
    "page": "The images of this page",
    "with": "With another radio image",
    "frequencies": "All frequencies at this time",
    "channels": "Three EUV channels",
    "radio": "Radio over it",
    "euv": "Over an EUV image",
    "corona": "Inside a coronagraph image",
    "contours": "Contours of every frequency",
    "times": "Before, now and after",
    "stokes": "Stokes I and V",
    "files": "Choose images…",
}
# ... of what kind of image (Shown.kind), in the order of the card; all of them
# of several on one page
ROWS = {
    "radio": ("frequencies", "euv", "corona", "contours", "times", "stokes"),
    "euv": ("radio", "channels", "corona", "times"),
    "corona": ("radio", "euv", "corona", "times"),
}
LOOKING = "Looking…"

FROM_HELIOVIEWER = "from Helioviewer"
# Its instruments there are to choose from, as it calls them
EUV = "AIA 171", "AIA 193", "AIA 211", "AIA 304", "SUVI 195", "EIT 195"
CORONAGRAPHS = "LASCO C2", "LASCO C3", "COR2-A"
INTENSITIES = "I", "L", "RR", "LL", "XX", "YY"  # the Stokes products without a sign
# The wavelengths of three channels in red, green and blue, by the instrument;
# those of the others are the longest first
CHANNELS = {"AIA": ((211, 193, 171), (304, 211, 171), (94, 335, 193))}
OTHER_CHANNELS = (284, 195, 171), (304, 195, 171)
STEPS = 1, 2, 5, 10, 20, 50, 100  # how many images of the series one of three times is from the next
UNITS = (86400, "day"), (3600, "h"), (60, "min"), (1, "s")  # of a length of time


class Open(NamedTuple):
    """An image that is open in a pane, or in a file."""

    path: str
    name: str  # "AIA 171 Å", "110.74 MHz"
    kind: str  # as that of Shown
    time: Optional[datetime] = None
    layers: tuple = ()  # of a radio image: what it gives a composite, itself or those of its own


class Shown(NamedTuple):
    """The image on screen, as far as the rows depend on it."""

    path: str  # as its Around has it
    kind: str = "radio"  # or a picture of the disk, "euv", or of the "corona"
    name: str = ""  # as that of an Open
    time: Optional[datetime] = None  # UTC, naive
    frequency: Optional[float] = None  # Hz
    plane: int = 0  # of a cube
    product: str = "I"  # the Stokes product shown
    stokes: tuple = ("I",)  # the Stokes parameters its file has
    no_place: str = ""  # why no other image can be put on it
    beside: tuple = ()  # the Open images of the other panes of its page
    open: tuple = ()  # the Open images of the other panes
    under: tuple = ()  # of which kinds the pictures of its composite are
    # (the path of one of ``open``, the nearest.Nearest to it of its folder) of each that has one; None
    # while they are looked for
    near: Optional[tuple] = ()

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
    stays: bool = False  # it is this image at every step, not the nearest of its kind
    title: str = ""  # what the row is called with it, in the place of its title

    @property
    def which(self):
        """What tells it from the others of its row: two images can have one name."""
        return self.path, self.source, self.name, self.stays


A_FILE = Option("Image file…", "A FITS file or CASA image you choose")


class Choice(NamedTuple):
    """A row of the card."""

    kind: str  # of TITLES, or those of combine_choices.py
    said: str  # what it would be made of, or why it cannot be made
    title: str = ""
    possible: bool = True
    looking: bool = False  # that is not known yet
    elsewhere: bool = False  # its images may be in another folder
    options: tuple = ()  # what there is to choose about it: an Option each, or (with ``most``) names
    chosen: tuple = ()  # which of the options are chosen, by number
    always: tuple = ()  # which of them always are
    most: int = 0  # so many of them can be; 0: always one
    why_most: str = ""  # what is said of one more
    typed: bool = False  # another than those in ``options`` can be typed (combine_choices.ago_from)

    @property
    def option(self):
        """The Option chosen, where there are some."""
        return self.options[self.chosen[0]] if self.options and not self.most else None


def choices(shown, around=None, picked: Optional[dict] = None, why=""):
    """The :class:`Choice` rows for the image ``shown``, those with an image that is
    open first: it is most likely open for that. ``around`` is its companions.Around,
    None while that is still looked for, or if it was not found, and then ``why``.
    ``picked``: what was chosen the last time, by kind of row, as :func:`to_remember`
    has it."""
    made = dict(
        frequencies=_frequencies, contours=_contours, euv=_euv, corona=_corona, radio=_radio, channels=_channels,
        times=_times, stokes=_stokes,
    )  # fmt: skip
    rows = [made[kind](shown, around) for kind in ROWS[shown.kind]]
    if shown.kind == "radio" and around is not None:
        rows.insert(0, _with_another(shown, around))
    if why:
        rows = [
            row._replace(said=why, looking=False, elsewhere=row.kind == "frequencies") if row.looking else row
            for row in rows
        ]
    rows = [_as_it_stands(row, shown, (picked or {}).get(row.kind)) for row in rows if row]
    rows.sort(key=lambda row: not _is_open(row))  # (else they keep their order)
    if shown.beside:
        title = f"The {1 + len(shown.beside)} images of this page"
        rows.insert(0, _as_it_stands(Choice("page", _on_the_page(shown), title), shown, None))
    return [row._replace(title=row.title or TITLES[row.kind]) for row in rows]


def _on_the_page(shown):
    """What the images of the page are: "110.74, 36.80 and 240.10 MHz", "110.74 MHz at 2
    times and AIA 171 Å"; if they are of one kind, when they were taken."""
    times = {}
    for name, time in ((shown.name, shown.time), *((image.name, image.time) for image in shown.beside)):
        times.setdefault(name, set()).add(time)
    names, several = list(times), {name for name, its in times.items() if len(its) > 1 and None not in its}
    if len(names) == 1 and several:
        return listed(listed_clocks(*sorted(times[shown.name])))
    unit = " " + names[-1].rpartition(" ")[2]
    if not several and all(name.endswith(unit) for name in names):
        names = [*(name.removesuffix(unit) for name in names[:-1]), names[-1]]
    return listed([f"{name} at {len(times[name])} times" if name in several else name for name in names])


def _is_open(row):
    """Whether a ``row`` is of an image that is open."""
    return row.looking and row.kind in ("euv", "corona", "radio") or bool(row.option and row.option.path)


def _as_it_stands(row, shown, picked):
    """The ``row`` greyed where no other image can be put on the one ``shown``,
    and with what was ``picked`` the last time where that is there to be
    chosen."""
    if shown.no_place:
        return row._replace(said=shown.no_place, possible=False, looking=False, elsewhere=False, options=())
    if not row.options:
        return row
    if row.most:
        same = picked is not None and picked[0] == row.options
        return row._replace(chosen=picked[1]) if same else row
    can = [i for i, option in enumerate(row.options) if not option.why]
    last = next((i for i in can if picked in (i, row.options[i].source or row.options[i].name)), None)
    first_is_open = bool(row.options[can[0]].path)  # (which is what is wanted now, whatever was the last time)
    return row._replace(chosen=(can[0] if last is None or first_is_open else last,))


def to_remember(choice):
    """What was chosen in the row of a ``choice``, for the next time: which of
    its ticks, the name of its option, or its number (how many images apart
    three times are, which are not equally long apart everywhere). None of an
    image chosen by hand."""
    if choice.most:
        return choice.options, choice.chosen
    if choice.kind == "times":
        return choice.chosen[0]
    return (choice.option.source or choice.option.name) if choice.option and not choice.option.path else None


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
    said = "The 50% contour of each, over this image"
    return row._replace(said=said, looking=False, possible=True, **_ticks(around, MOST_LINES))


def _ticks(around, most):
    """The frequencies there are ``around`` the image as options, up to ``most``
    of them chosen."""
    from .composite import MOST_LINES

    found, own = around.spectrum(), around.itself
    chosen = spread(found, own, most)
    return dict(
        options=tuple(names_of(found)),
        chosen=tuple(i for i, one in enumerate(found) if one in chosen),
        always=(found.index(own),),
        most=most,
        why_most=f"At most {most} {'colours' if most < MOST_LINES else 'contours'} can be told apart: untick another one first",
    )


def title_with(choice, count):
    """The title of a ``choice`` of frequencies of which ``count`` are ticked: where
    these are not all there are, it says how many."""
    if not choice.most or count == len(choice.options):
        return choice.title
    said = {
        "frequencies": "{} frequencies at this time", "contours": "Contours of {} frequencies",
        "spectrum": "This time at {} frequencies",
    }
    return said.get(choice.kind, choice.title).format(count)


def _euv(shown, around=None):
    title = "An EUV image in its middle" if shown.kind == "corona" else ""
    if _is_looked_for(shown, "euv"):
        return Choice("euv", LOOKING, title, looking=True, possible=False)
    said = f"Nearest {shown.clock}, {FROM_HELIOVIEWER}"
    return Choice("euv", said, title, options=_of_a_kind(shown, "euv", EUV, said))


def _corona(shown, around=None):
    title = "Another coronagraph round it" if shown.kind == "corona" else ""
    if _is_looked_for(shown, "corona"):
        return Choice("corona", LOOKING, title, looking=True, possible=False)
    said = f"Nearest {shown.clock}, {FROM_HELIOVIEWER}"
    if shown.kind == "radio" and "euv" not in shown.under:
        middle = _in_the_middle(shown)
        said = f"{middle.name} in its middle, {FROM_HELIOVIEWER}" if middle else said
    options = _of_a_kind(shown, "corona", CORONAGRAPHS, said)
    options = tuple(one for one in options if one.name != shown.name or one.path)
    return Choice("corona", said, title, options=options)


def _of_a_kind(shown, kind, names, said):
    """The Options of a picture of this ``kind``: those that are open, those of the
    instruments ``names`` of Helioviewer, a file."""
    there, fetched = of_open_images(shown, kind), _from_helioviewer(shown, names, said)
    if there:  # (the names alone would not say which is which)
        fetched = [one._replace(listed=f"{one.name}, {FROM_HELIOVIEWER}") for one in fetched]
    return *there, *fetched, A_FILE


def _in_the_middle(shown):
    """The Option of the EUV image that goes with that of a coronagraph where
    none is there yet: the first there is."""
    return next((option for option in _euv(shown).options if not option.why and (option.path or option.source)), None)


def _radio(shown, around=None):
    if _is_looked_for(shown, "radio"):
        return Choice("radio", LOOKING, looking=True, possible=False)
    options = *of_open_images(shown, "radio"), A_FILE
    return Choice("radio", A_FILE.said, options=options)


def _with_another(shown, around):
    """The row of the radio images that are open at another frequency, but for those
    of the series ``around`` the image; None without any."""
    there = [layer.frequency for layer in _alone(shown).layers]
    others = [
        image for image in shown.open if image.kind == "radio" and not around.holds(image.path)
        and not any(_at_one(layer.frequency, own) for layer in image.layers for own in there)
    ]
    others = shown._replace(open=tuple(others))
    if not others.open:
        return None
    if _is_looked_for(others, "radio"):
        return Choice("with", LOOKING, looking=True, possible=False)
    options = tuple(of_open_images(others, "radio"))
    return Choice("with", "", f"With {options[0].name}" if len(options) == 1 else "", options=options)


def _is_looked_for(shown, kind):
    """Whether which images go with those of this ``kind`` that are open is not
    known yet."""
    return shown.near is None and any(image.kind == kind for image in shown.open)


def of_open_images(shown, kind, own=False):
    """The images of this ``kind`` that are open in other panes, as an Option each: of
    the folder that one is from the image nearest in time, as at every step from
    there on, the nearest first; then those that are open themselves, to be held.
    Where the nearest is the image ``shown``, as they are of its own series, there is
    none, or (``own``) only the open one."""
    nearest, follow, held = dict(shown.near or ()), {}, {}  # path -> (how far away, the Option)

    def option(image, path, time, layers, what, stays=False):
        when = clock_of(shown, time)
        said = ", ".join(filter(None, (when, from_it(shown, time))))
        said = f"{said}, {what}" if said else what[:1].upper() + what[1:]
        named = ", ".join(filter(None, (image.name, when, "open" if path == image.path else "nearest in time")))
        found = Option(image.name, said, path=path, listed=named, layers=layers, stays=stays)
        return abs(seconds_from(shown, time)), found

    for image in shown.open:
        if image.kind != kind or image.path == shown.path:
            continue
        path, time, layers = (nearest.get(image.path) or (image.path, image.time, image.layers))[:3]
        if path == image.path or path == shown.path and own:
            follow.setdefault(image.path, option(image, image.path, image.time, image.layers, whereabouts(shown, image)))
        elif path != shown.path:
            follow.setdefault(path, option(image, path, time, layers, "nearest in time"))
            if image.time:
                held[image.path] = option(image, image.path, image.time, image.layers, "the same at every step", stays=True)
    return [found for of in (follow, held) for _away, found in sorted(of.values(), key=lambda one: one[0])]


def whereabouts(shown, image):
    """Where an ``image`` that is open is, seen from the one ``shown``."""
    return "beside it" if image.path in {one.path for one in shown.beside} else "in another tab"


def seconds_from(shown, time):
    """How long after the image ``shown`` another was taken, inf where one does not
    say."""
    return (time - shown.time).total_seconds() if time and shown.time else inf


def clock_of(shown, time):
    """When another image was taken: "13:29:44.7", with its day where that is
    another."""
    from .composite_words import _clock

    if time is None:
        return ""
    return _clock(time) if shown.time is None or time.date() == shown.time.date() else f"{time:%Y-%m-%d} {_clock(time)}"


def from_it(shown, time):
    """How far an image is from the one ``shown``: "3 min 24 s later"; "" if one does
    not say when it was taken."""
    from .composite_words import in_words, offset_text

    seconds = seconds_from(shown, time)
    return "" if abs(seconds) == inf else in_words(offset_text(seconds)) or "at the same time"


def _from_helioviewer(shown, names, said):
    """An Option for each of these instruments of Helioviewer."""
    from ..helioviewer_catalog import KNOWN_SOURCES, named
    from .composite_words import source_name

    options = []
    for source in names:
        why, name, known = "", source_name(source), named(KNOWN_SOURCES, source)
        if shown.time is None:
            why = "The image on screen does not say when it was taken"
        elif not known.covers(shown.time.date()):
            why = f"Helioviewer has {name} {known.date_note(shown.time.date())}"
        options.append(Option(name, said, why, source=source))
    return options


def _times(shown, around):
    from .composite import Layer

    row = Choice("times", LOOKING, looking=True, possible=False)
    if around is None:
        return row
    why = around.why_no_times()
    if why:
        return row._replace(said=why, looking=False)
    options, product = {}, layers_of(shown.product)
    for name, found in three_times(around):
        times = [around.own.time + timedelta(seconds=one.seconds) for one in found]
        said = ", ".join(f"{clock} {colour}" for clock, colour in zip(listed_clocks(*times), ("red", "green", "blue")))
        layers = [Layer(one.path, product, shown.plane, one.frequency, round(one.seconds, 3)) for one in found]
        options[name] = Option(name, said, layers=tuple(layers))
    return row._replace(
        said="", title=order_of_three(around), looking=False, possible=True, options=tuple(options.values()),
    )


def three_times(around):
    """(how far apart they are, "10 s apart"; the three images at the frequency of that
    ``around`` which they are, as companions.Around.times has them) for each of STEPS
    that there is."""
    there = {}
    for step in STEPS:
        found = around.times(step)
        if found is None:
            break
        there.setdefault(f"{how_long((found[2].seconds - found[0].seconds) / 2)} apart", found)
    return list(there.items())


def order_of_three(around):
    """What three times are to the image itself, which near an end of its series is not
    the one in the middle."""
    found = around.times(1)
    place = next((n for n, one in enumerate(found or ()) if one.path == around.path), 1)
    return ("Now and two after it", TITLES["times"], "Two before it and now")[place]


def far_apart(*times):
    """Whether the time of the day would not say when images were taken."""
    return max(times) - min(times) >= timedelta(hours=12)


def clocks(*times):
    """When some images were taken, as short as tells them apart: "13:21:48"; with parts of
    a second where they are less than one from each other, and with the day where they
    are far apart: "9 Mar 13:00", which no line ends within."""
    in_order = sorted(times)
    if far_apart(*times):
        year = "" if in_order[0].year == in_order[-1].year else "%Y "
        return [f"{time.day} {time:%b {year}%H:%M}".replace(" ", "\u00a0") for time in times]
    second = timedelta(seconds=1)
    least = min((after - before for before, after in zip(in_order, in_order[1:]) if after > before), default=second)
    end = next(end for end, step in ((-7, second), (-5, second / 10), (-3, second / 1000), (None, least)) if least >= step)
    return [f"{time:%H:%M:%S.%f}"[:end] for time in times]


def listed_clocks(*times):
    """The :func:`clocks` of images that are listed: of those with parts of a second the
    first alone says the hour and the minute, "13:26:41.3", "41.5", "41.7"."""
    first, *others = clocks(*times)
    once = "." in first and all(clock[:6] == first[:6] for clock in others)
    return [first, *(clock[6:] if once else clock for clock in others)]


def how_long(seconds):
    """A length of time in one unit: "5 s", "1.5 min", "2 h", "1 day"."""
    size, unit = next((one for one in UNITS if seconds >= one[0]), UNITS[-1])
    return in_unit(round(seconds / size, 1 if seconds < 10 * size else 0), unit)


def in_unit(count, unit):
    return f"{count:g} {unit}{'s' if unit == 'day' and count != 1 else ''}"


def _channels(shown, around):
    from .composite import Layer

    row = Choice("channels", LOOKING, looking=True, possible=False)
    if around is None:
        return row
    instrument, own = instrument_of(shown.name)
    if own is None:
        other = next((name for name in MAGNETOGRAPHS if name in shown.name), None)
        why = f"{other} has no EUV channels" if other else "The image does not say at which wavelength it was taken"
        return row._replace(said=why, looking=False)
    near = {wave: (abs(one.seconds), one.path) for wave, one in around.wavelengths().items()}
    nearest = dict(shown.near or ())
    for image in shown.open:
        who, wave = instrument_of(image.name) if image.kind == "euv" else ("", None)
        if who == instrument and wave != own:
            path, time = (nearest.get(image.path) or (image.path, image.time))[:2]
            apart = abs(seconds_from(shown, time))
            if apart <= NEAR and apart < near.get(wave, (inf,))[0]:
                near[wave] = apart, path
    options = []
    for waves in _threes(instrument, own):
        away = [wave for wave in waves if wave != own and wave not in near]
        sources = {one.source: one for one in _from_helioviewer(shown, [f"{instrument} {wave}" for wave in away], "")}
        apart = max((near[wave][0] for wave in waves if wave in near), default=0)
        said = "As red, green and blue"
        if away:
            said += f", {away[0] if len(away) == 1 else 'two'} {FROM_HELIOVIEWER}"
        else:
            said += f", {within(apart)}"
        layers = [
            Layer(shown.path if wave == own else near[wave][1] if wave in near else "",
                  source=f"{instrument} {wave}" if wave in away else "")
            for wave in waves
        ]
        why = next((one.why for one in sources.values() if one.why), "")
        options.append(Option(", ".join(map(str, waves)), said, why, layers=tuple(layers)))
    if all(option.why for option in options):
        return row._replace(said=options[0].why, looking=False)
    return row._replace(said="", looking=False, possible=True, options=tuple(options))


def _threes(instrument, own):
    """The wavelengths of three channels of an ``instrument`` that go together,
    with the ``own`` of the image among them."""
    known = [waves for waves in CHANNELS.get(instrument, OTHER_CHANNELS) if own in waves]
    others = CHANNELS.get(instrument, OTHER_CHANNELS)[0][1:]
    return known or [tuple(sorted((own, *others), reverse=True))]


def instrument_of(name):
    """("AIA", 171) of an image called "AIA 171 Å"; None for a wavelength that
    it does not say."""
    who, _, wave = name.removesuffix(" Å").rpartition(" ")
    return (who, int(wave)) if name.endswith(" Å") and wave.isdigit() else (name, None)


def _stokes(shown, around=None):
    if not {"I", "V"} <= set(shown.stokes):
        why = f"This image has Stokes {listed(shown.stokes)} only" if shown.stokes else "This image has no Stokes V"
        return Choice("stokes", why, possible=False)
    return Choice("stokes", "Its polarization in red (+) and blue (−) over its brightness")


# ------------------------------------------------------------- made of a row


def layers_of(product):
    """The Stokes product of the images beside one that is shown in ``product``:
    the same, or I beside one with a sign, which no colour from faint to bright
    can say."""
    return product if product in INTENSITIES else "I"


def made_of(choice, shown, found=(), before=None):
    """The composite of a ``choice``, of those in ROWS. What the composite
    ``before`` has besides stays, and what the user has set in it. ``found``: the
    images of the other frequencies (Around.spectrum). It reads the headers of
    pictures: call it on a thread."""
    if choice.kind in ("frequencies", "contours"):
        return _of_frequencies(choice, shown, found, before)
    if choice.kind == "stokes":
        return _of_stokes(shown, before)
    if choice.kind in ("times", "channels"):
        return _of_three(choice, shown, before)
    if before is None or (choice.kind in ("radio", "with") and before.kind != "frequencies"):
        before = _alone(shown)
    if choice.kind in ("radio", "with"):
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
        kept = {hertz_of(layer): layer for layer in without_given_colours(before).layers}
        layers = [kept.get(hertz_of(layer), layer) for layer in layers]
        settings = {name: getattr(before, name) for name in ("contours", "floor", "levels", "scale")}
    if choice.kind == "contours":
        settings["contours"] = True
    every = len(chosen) == len(found)
    return new_composite("frequencies", layers, pictures, colour=choice.kind == "frequencies", every=every, **settings)


def _of_stokes(shown, before):
    from .composite import Layer, new_composite

    layers = [Layer(shown.path, stokes, shown.plane, shown.frequency) for stokes in "IV"]
    return new_composite("polarization", layers, before.pictures if before else ())


def _of_three(choice, shown, before):
    """Three times, or three channels: of pictures that fill their frame none
    can lie under them but a coronagraph's round them."""
    from .composite import new_composite

    pictures = before.pictures if before else ()
    if shown.kind != "radio":
        pictures = [picture for picture in pictures if picture.ring[0] and shown.kind == "euv"]
    return new_composite(choice.kind, choice.option.layers, pictures, contours=False)


def _at_one(frequency, other):
    """Whether two frequencies (Hz, or None) are as good as one."""
    return None not in (frequency, other) and isclose(frequency, other, rel_tol=1e-3)


def hertz_of(layer):
    """The frequency of a ``layer`` to tell it from others by, in whole Hz."""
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
    from .composite import Layer
    from .image_meta import image_header, plane_frequency

    layers = option.layers or (Layer(option.path, frequency=plane_frequency(image_header(option.path))),)
    return _with_layers(composite, [layer._replace(like=layer.path, stays=option.stays) for layer in layers])


def _with_layers(composite, layers):
    """The ``composite`` with these ``layers`` besides: one of a frequency that
    is there already takes its place."""
    from .composite import new_composite

    taken = {hertz_of(layer) for layer in layers}
    others = [layer for layer in without_given_colours(composite).layers if hertz_of(layer) not in taken]
    settings = {name: getattr(composite, name) for name in ("colour", "contours", "floor", "levels", "scale", "every")}
    return new_composite("frequencies", [*others, *layers], composite.pictures, **settings)


def with_frequencies(composite, found):
    """The ``composite`` with the images ``found`` (companions.Found) at other
    frequencies besides, as many as can be told apart."""
    from .composite import MOST_COLOURS, MOST_LINES, Layer

    room, stokes = (MOST_COLOURS if composite.colour else MOST_LINES) - len(composite.layers), composite.layers[0].stokes
    layers = [Layer(one.path, stokes, one.plane, one.frequency) for one in found[: max(0, room)]]
    return _with_layers(composite, layers) if layers else composite


def _picture(option):
    """The Picture of an ``option``: of a file, or of an image that is still to
    be fetched. Of a file that cannot be read too: its row says why it is not
    drawn."""
    from .composite import Picture, picture_from, pictures_of

    if not option.path:
        return picture_from(option.source)
    try:
        picture = pictures_of([option.path])[0]
    except Exception:
        picture = Picture(option.path)
    return picture._replace(stays=option.stays)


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
    return within(max(abs(one.seconds) for one in found))


def within(seconds):
    if seconds < 0.05:
        return "all at the same time"
    return f"within {seconds:.1f} s" if seconds < 60 else f"within {seconds / 60:.0f} min"


def listed(names):
    """"a, b and c"."""
    return " and ".join(filter(None, (", ".join(names[:-1]), *names[-1:])))
