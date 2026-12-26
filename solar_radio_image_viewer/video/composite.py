"""
Composites in videos: each frame is an image with those that belong to its time,
in one picture (processing/composite.py), drawn with what the main window draws
one with (processing/composite_look.py).

A video's options have it in plain values. "composite" is what
``composite.as_saved`` gives of it. "composite_files" has the files of its layers
and pictures for each frame, as ``Composite.with_files`` takes them, and
"composite_gaps" how many seconds after its image each was seen. What all frames
have alike is "composite_shared" (:func:`scan` and :func:`shared_by_all`): the
room of the key, so that nothing moves, and with one range for all frames the
ranges.

No Qt: frames are drawn in worker processes.
"""

import os
from bisect import bisect
from datetime import timedelta
from itertools import chain
from multiprocessing import parent_process
from statistics import median
from types import SimpleNamespace

from ..processing.composite import Drawing, from_saved
from ..processing.composite_images import keep_only_used, read_images
from ..processing.composite_look import SIZE, Key, draw_marks, draw_over
from ..processing.composite_rules import NO_IMAGE, Range
from ..processing.composite_words import in_kelvin, layer_row, picture_row, title
from ..processing.image_meta import fits_header, header_time, utc_time
from ..processing.layer_geometry import place_of
from ..processing.plot_style import DEFAULT_PLOT_SETTINGS, DEFAULT_SUN_GRID_STYLE
from ..processing.stokes import product_title
from .coordinates import FrameError, frame_file
from .titles import image_title

FIXED, PER_FRAME, GLOBAL = range(3)  # the range modes of a video
# From how many seconds on what is written of a time is longer: "+2.4 s", "+12.4 s", "+3 min 29 s"...
_LONGER = 0.5, 10, 60, 600, 3600, 36_000, 86_400, 864_000


def paints(options):
    """Whether the frames show the picture of a composite in the place of their
    images; contours alone lie over them."""
    composite = options.get("composite")
    return bool(composite) and bool(
        composite["colour"] or any(picture["shown"] and picture["path"] for picture in composite["pictures"])
    )


def _range_mode(options):
    """How the images of the composite are scaled: contours alone are at parts of
    each one's own peak, whatever the range of the image under them."""
    return options.get("range_mode", PER_FRAME) if paints(options) else PER_FRAME


def drawing_of(path, options, index, header, part=None):
    """The Drawing of frame ``index``, whose image ``path`` has ``header``, in
    axes of the ``part`` of its pixels ((x, y) of the first, how many across and
    up), None for all of them. Raises FrameError."""
    try:
        place = place_of(header, path=path)
    except ValueError as e:
        raise FrameError(f"has no place for a composite ({str(e)[:1].lower()}{str(e)[1:]})")
    if part is not None:
        place = place.part(*part[0], *part[1])
    composite = from_saved(options["composite"]).with_files(options["composite_files"][index])
    mode = _range_mode(options)
    if mode != FIXED:  # (that is in the ranges it was saved with)
        shared = (options.get("composite_shared") or {}).get("held")
        composite = composite._replace(held=shared if mode == GLOBAL else None)
    return Drawing(composite, read_images(composite, here=True), place, utc_time(header_time(header)), threads=False)


def problems_of(facts):
    """What is said of the images of a composite that a frame goes without."""
    shown = [(layer_row(facts, i).name, drawn) for i, drawn in enumerate(facts.layers) if facts.composite.layers[i].shown]
    shown += [
        (picture_row(facts, i).name, drawn) for i, drawn in enumerate(facts.pictures) if facts.composite.pictures[i].shown
    ]
    return [
        f"{name}: {'no image at this time' if drawn.error == NO_IMAGE else drawn.error}" for name, drawn in shown if drawn.error
    ]


def title_of(facts, header, when, stokes, tenths):
    """titles.image_title of a composite: when its image, which has ``header``,
    was seen, and what is seen in it; ``stokes`` is the product of that image,
    for contours that lie over it."""
    over = "" if facts.paints else image_title(header, None, stokes)
    if facts.composite.kind == "times":  # (whose title has its times)
        return title(facts, over, tenths)
    parts = [image_title({}, when, tenths=tenths), title(facts._replace(time=None), over)]
    products = {layer.stokes for layer in facts.composite.layers}
    if len(products) == 1 and facts.composite.kind == "frequencies" and not over:
        parts.append(product_title(*products))
    return " · ".join(filter(None, parts))


# ------------------------------------------------------------ what a frame has


def draw_composite(ax, drawing, options):
    """The contours, and the Sun's limb if no overlay has it."""
    grid = {**DEFAULT_SUN_GRID_STYLE, **(options.get("sun_grid_style") or {})}
    limb = options.get("show_solar_disk") or (options.get("show_sun_grid") and grid["limb"])
    draw_over(ax, drawing, limb=not limb)


def draw_beams(ax, drawing):
    """The beams, once the axes are where they stay. (No names beside the
    contours: they would jump from frame to frame, and the key has them.)"""
    draw_marks(ax, drawing, names=False)


def key_of(drawing, options, ax=None):
    """The Key of a frame, not drawn yet: with the room that the widest of all
    needs, once that is known."""
    settings = {**DEFAULT_PLOT_SETTINGS, **(options.get("plot_settings") or {})}
    size = SIZE * settings["colorbar_tick_fontsize"] / 10  # (as in the main window)
    room = (options.get("composite_shared") or {}).get("room", ())
    return Key(ax, drawing, kelvin=options.get("unit") == "k", size=size, room=tuple(room))


# --------------------------------------------------------- what all frames share


def frames_to_scan(options):
    """Which frames :func:`scan` is for: all of them for one range, else that with
    the most images, whose key tells how long those of the others can be."""
    files = options["composite_files"]
    if _range_mode(options) == GLOBAL:
        return set(range(len(files)))
    fullest = sorted(range(len(files)), key=lambda i: sum(not path for path in files[i]))
    return {next((i for i in fullest if all(map(os.path.exists, filter(None, files[i])))), fullest[0])}


def scan(path, options, index):
    """What frame ``index``, of image ``path``, adds to what all have alike."""
    drawing = drawing_of(path, options, index, fits_header(frame_file(path, options)))
    room = key_of(drawing, {**options, "composite_shared": None}).room
    return {"facts": drawing.facts, "ranges": drawing.ranges, "room": room, "whole": drawing.extent()}


def let_go():
    """A frame is done: this process keeps no more than what the next one may
    have too, unless it is that of the window."""
    if parent_process() is not None:
        keep_only_used()


def shared_by_all(found, options, shape):
    """Of what :func:`scan` ``found`` in each frame, the "composite_shared" of
    their video: "held", a Range for each image (Composite.held); "room", that of
    the key, and "beside", how many points it takes beside the image; "whole",
    the first and the last pixels, across and up, of all there is to see: of the
    frames' images, of ``shape`` (rows, columns), and of the others in one frame.

    With one range a radio image is full at its highest peak of all frames: at
    other times it is as faint as it is beside that. One that fills its frame, of
    the EUV or of the corona, has the middle one of its ranges, as a flare, or one
    bad image, would darken all the others."""
    whole = 0, shape[1] - 1, 0, shape[0] - 1
    for one in found[:1]:
        if one["whole"]:
            ends = [round(edge + side) for edge, side in zip(one["whole"], (0.5, -0.5, 0.5, -0.5))]
            # (a pixel or two is nothing: the same field, turned to solar north)
            whole = tuple(end if (end - own) * way > 2 else own for own, end, way in zip(whole, ends, (-1, 1, -1, 1)))
    if not found:
        return {"held": None, "room": (), "beside": 0.0, "whole": whole}
    options = {**options, "composite_shared": None}
    composite, held = from_saved(options["composite"]), []
    for number, ranges in enumerate(zip(*(one["ranges"] for one in found))):
        ranges = [one for one in ranges if one is not None]
        if number < len(composite.layers) and composite.kind != "channels":
            held.append(max(ranges, key=lambda one: one.high, default=None))
        else:
            held.append(Range(*map(median, zip(*ranges))) if ranges else None)
    said = max((one["facts"] for one in found), key=lambda facts: len(facts.shown))
    keys = [key_of(SimpleNamespace(facts=facts, ranges=None), options) for facts in _as_in_others(said, options)]
    shared = {
        "held": tuple(held),
        "room": tuple(map(max, zip(*(one["room"] for one in found), *(key.room for key in keys)))),
        "whole": whole,
    }
    return {**shared, "beside": keys[0].width(3, shared["room"])}


def _as_in_others(facts, options):
    """The ``facts`` of a frame, and as others may have them: with images as far
    from its time as theirs are, and larger numbers where each frame has its
    own."""
    yield facts
    if facts.time:
        gaps = {(gap < 0, bisect(_LONGER, abs(gap))): gap for gap in chain(*options.get("composite_gaps") or ()) if gap}
        for gap in gaps.values():
            when = facts.time + timedelta(seconds=gap)
            yield facts._replace(
                layers=tuple(drawn._replace(time=when) for drawn in facts.layers),
                pictures=tuple(drawn._replace(time=when) for drawn in facts.pictures),
            )
    if _range_mode(options) == PER_FRAME:
        for number in (444_444, 4.44e6):  # (the longest there are: "4.44 × 10⁶")
            yield _as_large_as(facts, number, in_kelvin(facts, options.get("unit") == "k"))


def _as_large_as(facts, number, kelvin):
    """The ``facts`` with ``number`` for the values the key gives of the layers,
    and with all that goes by these."""
    of_range, values = facts.composite.kind == "channels", {}
    for i in facts.shown:
        drawn = facts.layers[i]
        values[i] = (drawn.range.high if of_range else drawn.peak) * (kelvin and drawn.kelvin or 1)
    layers = list(facts.layers)
    for i, value in values.items():
        drawn, more = layers[i], number / (max(values.values()) if facts.one_scale else value)
        layers[i] = drawn._replace(
            peak=drawn.peak * more, sigma=drawn.sigma * more, levels=tuple(level * more for level in drawn.levels),
            range=drawn.range._replace(low=drawn.range.low * more, high=drawn.range.high * more),
        )
    return facts._replace(layers=tuple(layers))
