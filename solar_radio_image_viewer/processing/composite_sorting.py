"""
Which composite several images make, those of a page or files that were chosen
together. It follows from what they are of:

- radio images at several frequencies are one, over the pictures of the Sun and
  of the corona that are with them, and so is a single one over a picture;
- radio images at one frequency are several times of it;
- pictures of the Sun without a radio image are several channels, or several
  times of the same one, inside the pictures of the corona.

No Qt here.
"""

from math import inf

from .companions import HERE
from .composite_choices import CHANNELS, Open, hertz_of, instrument_of, layers_of
from .image_meta import image_header
from .instruments import detect_instrument, of_coronagraph, short_name

THREE = 3  # so many times or channels can be told apart


def kind_of(header, path, frequency):
    """What an image is to a composite: a "radio" image, or a picture of the
    Sun's disk, "euv", or of the "corona"."""
    instrument = None if frequency is not None else detect_instrument(header, path)
    if instrument is None:
        return "radio"
    return "corona" if of_coronagraph(instrument) else "euv"


def in_files(paths):
    """The images in these files as :class:`Open`, by their headers. One that
    cannot be read is a picture: its row says why it is not drawn."""
    from .composite import Layer

    found = []
    for frame in HERE.frames(paths):
        header = {} if frame.error or frame.frequency is not None else _header(frame.path)
        kind = "euv" if frame.error else kind_of(header, frame.path, frame.frequency)
        stokes = "I" if "I" in frame.planes or not frame.planes else frame.planes[0]
        layers = (Layer(frame.path, stokes, frequency=frame.frequency),) if kind == "radio" else ()
        found.append(Open(frame.path, "" if layers else short_name(header, frame.path), kind, frame.time, layers))
    return found


def _header(path):
    try:
        return image_header(path)
    except Exception:  # (a CASA image)
        return {}


def composite_of(images, shown, around=None):
    """(the composite that these ``images`` (Open) make with the one ``shown``, a
    composite_choices.Shown; how many of them have no place in it). Of several
    that could have one, that nearest in time to the image shown has it.
    ``around``: the companions.Around of that, if it is known. Call it on a
    thread: it reads headers."""
    from .composite import Layer, new_composite

    layer = Layer(shown.path, layers_of(shown.product), shown.plane, shown.frequency)
    own = Open(shown.path, shown.name, shown.kind, shown.time, (layer,) if shown.kind == "radio" else ())
    others = {image.path: image for image in images if image.path != own.path}
    if not others:
        raise ValueError("a composite needs another image than the one on screen")

    def seconds(image):
        return (image.time - shown.time).total_seconds() if image.time and shown.time else inf

    images = [own, *sorted(others.values(), key=lambda image: abs(seconds(image)))]
    radio, disks, coronas = ([image for image in images if image.kind == kind] for kind in ("radio", "euv", "corona"))

    def layer_of(image):
        return image.layers[0] if image.layers else Layer(image.path)

    kind, pictures = "frequencies", []
    frequencies = {hertz_of(layer) for image in radio for layer in image.layers}
    alike = radio if len(frequencies) == 1 else disks if not radio and len({image.name for image in disks}) == 1 else ()
    if len({image.time for image in alike if image.time}) > 1:
        kind, chosen = "times", sorted([image for image in alike if image.time][:THREE], key=seconds)
        layers = [layer_of(image)._replace(offset=round(seconds(image), 3)) for image in chosen]
    elif not radio and len(disks) > 1:
        chosen = {}
        for image in disks:
            chosen.setdefault(image.name, image)
        kind, layers = "channels", [layer_of(image) for image in _in_red_green_and_blue(list(chosen.values())[:THREE])]
    else:
        chosen = {}  # by the frequency; an image that does not say it stands for itself
        for image in radio:
            for layer in image.layers:
                chosen.setdefault(hertz_of(layer) or layer.path, layer)
        layers = chosen.values()
    if radio or kind == "frequencies":
        pictures = disks[:1]
    if kind != "channels":  # (each of which goes on to the nearest of its own kind, wherever that is)
        layers = [layer if _is_beside(layer, shown, around) else layer._replace(like=layer.path) for layer in layers]
    pictures = _pictures([*pictures, *coronas])
    settings = {} if kind == "frequencies" else dict(contours=False)
    composite = new_composite(kind, layers, pictures, **settings)
    used = {image.path for image in (*composite.layers, *composite.pictures)}
    return composite, sum(not used.intersection([image.path, *(layer.path for layer in image.layers)]) for image in images)


def _is_beside(layer, shown, around):
    """Whether the image of a ``layer`` is of the series of the one shown."""
    return layer.path == shown.path or bool(around is not None and not layer.like and around.holds(layer.path))


def _in_red_green_and_blue(images):
    """The pictures at several wavelengths in the order of their colours: as
    three of an instrument usually are, else the longest first."""
    waves = [instrument_of(image.name)[1] or 0 for image in images]
    known = next((three for three in CHANNELS["AIA"] if set(waves) <= set(three)), None)
    order = known.index if known else lambda wave: -wave
    return [image for _, image in sorted(zip(waves, images), key=lambda one: order(one[0]))]


def _pictures(images):
    """The Picture of each of the ``images``, one for each part of the sky."""
    from .composite import MOST_PICTURES, Picture, in_order, pictures_of

    found = {}
    for image in images:
        try:
            picture = pictures_of([image.path])[0]
        except Exception:
            picture = Picture(image.path)
        found.setdefault(picture.ring if picture.ring[0] else image.path, picture)
    return in_order(list(found.values())[:MOST_PICTURES])
