"""
The region a video shows of its images, and the box of its line plot: where
each of them is in the image of a frame.

Both were chosen on one image and are in pixels of that, which need not be a
frame of the video. In Solar XY they are a part of the Sun: as what is marked in
the main window does (processing/sky_view.py), they go with it through images
that are all of one place in the sky, or follow its rotation if that is asked
for. In RA/Dec, and in cut-outs that follow the rotation themselves, they stay at
their pixels; where these are of another size, as at another frequency, they are
at the same place on the Sun.

A box is (x_min, x_max, y_min, y_max), the last pixels included. No Qt: frames
are drawn in worker processes.
"""

import math
import os
import warnings
from contextlib import suppress
from functools import cache
from typing import NamedTuple, Optional

import numpy as np

from ..processing.image_meta import fits_header, header_time, utc_time
from ..processing.layer_geometry import place_of, two_places
from ..processing.planes import cube_of
from ..processing.series_frames import header_frame, read_frames, same_places, turn_along
from ..processing.sky_view import KeptView, limits_for, marks_map, moved_boxes, wcs_kind
from ..utils.reasons import why_failed
from .composite import paints
from .coordinates import FrameError, coordinate_type, frame_file, why_unreadable
from .lightcurve import curves_of, line_plot_options
from .titles import file_name, name_among

NAMES = {"region": "The region", "box": "The line plot's box"}  # in what is said of them
OTHER_COORDINATES = "is in other coordinates"


class Chosen(NamedTuple):
    """The region or the box of a video, all there is to see of a composite, or where
    its annotations are (these have no box): options["chosen"] has them
    (settle_chosen)."""

    box: tuple  # in pixels of the image it is counted from
    file: str  # that image in the video's coordinates, a FITS file
    with_sun: bool = False  # it goes with the Sun's middle
    along: tuple = ()  # but not in images with this Frame.grid: these go along with the rotation
    rotates: bool = False  # it follows the Sun's rotation, where it can
    own: str = ""  # the file of the image it was chosen on, if that is another
    lost: str = ""  # what is said of it if that image cannot be used
    frame: Optional[int] = None  # the place among the video's images of the one whose pixels its numbers are
    everything: bool = False  # it is all there is to see, no part that somebody chose


def _asked_for(options):
    """What the ``options`` of a video ask for: {"region" or "box": (its box,
    the image it was chosen on, if that is known)}. An end of a region that is
    None is that of the image."""
    asked = {}
    if options.get("region_enabled"):
        ends = [options.get(end) for end in ("x_min", "x_max", "y_min", "y_max")]
        asked["region"] = ends, options.get("region_image")
    line_plot = line_plot_options(options)
    if line_plot and line_plot["box"] and curves_of(line_plot, "box"):
        asked["box"] = line_plot["box"], line_plot["box_image"]
    return asked


def _annotated(options):
    """The image that the annotations of a video were made on, None for none, if it
    is not known, or if the video is in other coordinates (they are not drawn then)."""
    annotations = options.get("annotations") or {}
    if options.get("coordinates") in (None, "native", annotations.get("frame")):
        return annotations.get("image")


def chosen_images(options, files=()):
    """The images that the region and the line plot's box were chosen on, and the
    annotations made on, where they are known: a video reads them, too, frames of
    it or not. One that is not here any more is taken from where it is now, if the
    images of the video, ``files``, tell (moved_to)."""
    found = []
    for path in filter(None, [*(path for _, path in _asked_for(options).values()), _annotated(options)]):
        found.append(path if _is_here(path) else moved_to(path, files) or path)
    return list(dict.fromkeys(found))


def _is_here(path):
    return os.path.exists(cube_of(path)[0])


def moved_to(path, files, there=None):
    """Where the image ``path`` is now that it cannot be read there: the images of a
    video, ``files``, may be in another folder, or theirs may have another name. It
    is the one among them or beside them whose path ends as its own does, with as
    many of its folders as can be. None if there is none, or several: of images that
    all have one name (0800/image.fits, 0900/image.fits...) only its folder says
    which it was. None as well for one of ``files``, which is where it was.
    ``there(image)`` tells whether an image is there, by default whether it is on
    this computer."""
    frames = set(files)
    if path in frames:
        return None
    path, there = os.path.normpath(path), there or (lambda image: image in frames or _is_here(image))
    # (a plane lies in its cube as in a folder)
    images = {os.path.normpath(image) for file in files for image in (file, cube_of(file)[0])}
    folders = {os.path.dirname(image) for image in images}
    above, end = os.path.split(path)
    alike = []  # what could be it: by its name, by its name and its folder's...
    while True:
        alike.append({os.path.join(folder, end) for folder in folders} - {path})
        above, name = os.path.split(above)
        if not name:
            break
        end, folders = os.path.join(name, end), {os.path.dirname(folder) for folder in folders}
    for images in reversed(alike):
        found = [image for image in images if there(image)]
        if found:
            return found[0] if len(found) == 1 else None
    return None


def settle_chosen(files, options, first):
    """Put what is ``Chosen`` for the video of ``files`` into options["chosen"]:
    the "region", inside its image and of an even size as H.264 needs it, the
    "box" of the line plot, the image of the "annotations", where that tells how
    they go on, and the "whole" of a composite, all there is to see, which is its
    region if none is chosen. ``first`` is the first frame that can be shown (its
    path, its FITS file and header): what was chosen on no image that is known, or
    on one that cannot be read, is counted from it. Raises FrameError for a region
    that has nothing of its image."""
    painted = paints(options)
    follow = bool(options.get("track_rotation") and options.get("region_enabled"))
    solar = coordinate_type(first[-1]) == "hpc"
    chosen = {}

    @cache
    def frames():
        return read_frames(dict.fromkeys(cube_of(path)[0] for path in files))

    for name, (box, path) in _asked_for(options).items():
        (image, file, header), why = own_image(path, files, options, first)
        lost = why and (
            f"{NAMES[name]} is counted from the first frame: its own image, {name_among(path, files)}, {why}"
        )
        ends = 0, header["NAXIS1"] - 1, 0, header["NAXIS2"] - 1
        box = [end if at is None else at for at, end in zip(box, ends)]
        place = files.index(image) if image in files else None
        one = Chosen((*sorted(box[:2]), *sorted(box[2:])), file, solar, rotates=follow, lost=lost, frame=place)
        if solar:
            one, image = _along_with(frames, one, image, options, first)
        if name == "region":
            header = fits_header(one.file)
            try:  # (a composite may show a corona round its image)
                box = _even_box(one.box, header["NAXIS1"], header["NAXIS2"], beyond=painted)
            except FrameError as e:
                raise FrameError(str(e), "The first image" if one.file == first[1] else file_name(image))
            one = one._replace(box=box)
        chosen[name] = one
    if painted and "composite_shared" in options:  # (one image is read for its range without it)
        # (that is more than the image, or can be: what lies round it is round the Sun)
        shared = options["composite_shared"]
        (image, file, header), _why = own_image(shared["whole_of"], files, options, first)
        whole = Chosen(tuple(shared["whole"]), file, everything=True)
        if solar and whole.box != (0, header["NAXIS1"] - 1, 0, header["NAXIS2"] - 1):
            whole, _image = _along_with(frames, whole._replace(with_sun=True), image, options, first)
        chosen["whole"] = whole
        chosen.setdefault("region", whole._replace(box=_even_box(whole.box, 0, 0, beyond=True)))
    path = _annotated(options)
    if path:
        (image, file, _header), why = own_image(path, files, options, first)
        of, along = _going_along(frames, image, first[0]) if solar else (image, ())
        lost = why and (
            "The annotations stay at their Solar X and Y and do not follow the Sun's rotation: "
            f"their own image, {name_among(path, files)}, {why}"
        )
        one = Chosen((), file, solar, along, lost=lost)
        with suppress(FrameError):
            if of != image:
                one = one._replace(file=frame_file(of, options), own=file)
        if not why or along and why != OTHER_COORDINATES:
            chosen["annotations"] = one
    options["chosen"] = chosen


def own_image(path, files, options, first):
    """((the image ``path`` that something was chosen on, its FITS file, its
    header), ""), or the ``first`` frame's for none. If it cannot be read, those of
    where it was moved to, else the first's, too, and what is wrong with it."""
    if not path:
        return first, ""
    coordinates, why = coordinate_type(first[-1]), ""

    def places():
        yield path
        moved = moved_to(path, files)
        if moved:
            yield moved

    for image in places():
        try:
            file = frame_file(image, options)
            header = fits_header(file)
        except Exception as e:
            why = why or (str(e) if isinstance(e, FrameError) else why_unreadable(image, e))
            continue
        if coordinate_type(header) != coordinates:
            why = OTHER_COORDINATES  # (the settings of other images)
            break
        return (image, file, header), ""
    return first, why


def _along_with(frames, one, image, options, first):
    """``one``, a Chosen of the ``image`` in Solar XY, as it is counted if there are
    images that go along with the Sun's rotation (_going_along); and the image that it
    is counted from then."""
    of, along = _going_along(frames, image, first[0])
    with suppress(FrameError):  # (that one does not show its place on the Sun: nor will the frames)
        if of != image:  # (it is where that one has it, and stays there)
            near = frame_file(of, options)
            box = placed({"chosen": {"region": one}}, "region", fits_header(near))
            one, image = one._replace(box=box, file=near, own=one.file), of
        one = one._replace(along=along)
    return one, image


def _going_along(frames, image, first):
    """(The image that what was chosen on ``image`` is counted from; the
    Frame.grid of those in which it stays at its pixels). These are images that go
    along with the Sun's rotation themselves, as cut-outs do that follow an active
    region: those of ``frames()`` that are like ``image``, or else those like the
    ``first``, counted from the one of them nearest to it in time. Without any,
    ``image`` and (). The main window asks the same (Series.turns_along)."""
    own, start = read_frames([cube_of(image)[0], cube_of(first)[0]])
    if not (own.pointing or start.pointing):  # (in RA/Dec, or CASA's: the rest need not be read)
        return image, ()

    def like(one):
        return [
            frame for frame in frames()
            if frame.pointing and frame.time and frame.origin == one.origin
            and same_places(frame.grid, one.grid, along=True)
        ]

    kin = like(own) if own.pointing else []
    # (one frame alone, or two of one minute, do not tell: they do together with that image)
    if turn_along(kin) or turn_along([own, *kin]):
        return image, own.grid
    kin = like(start) if start.pointing else []
    if turn_along(kin):
        near = min(kin, key=lambda frame: abs(frame.time - (own.time or frame.time)))
        return near.path, near.grid
    return image, ()


def _even_box(box, columns, rows, beyond):
    """``box`` inside an image of that size, unless it may go ``beyond`` it, and
    with one pixel more at an end where they are an odd number and there is one."""
    if not beyond:
        box = _inside(box, columns, rows)
    even = []
    for low, high, last in ((*box[:2], columns - 1), (*box[2:], rows - 1)):
        if (high - low) % 2 == 0:
            if beyond or high < last:
                high += 1
            elif low > 0:
                low -= 1
        even += low, high
    return tuple(even)


def _inside(box, columns, rows):
    """What an image of that size has of ``box``. Raises FrameError if that is
    nothing."""
    left, right, bottom, top = max(box[0], 0), min(box[1], columns - 1), max(box[2], 0), min(box[3], rows - 1)
    if left > right or bottom > top:
        raise FrameError(f"has nothing in the region shown (it is {columns:,} × {rows:,} pixels)")
    return left, right, bottom, top


def placed(options, name, header, report=None):
    """The "region", the "box" of the line plot, or the "whole" of a composite, in
    pixels of the image with ``header``, over whose edge it can go; None if there is
    none. ``report(message)`` hears what of it is not as it was asked for. Raises
    FrameError for an image that does not show its place on the Sun."""
    one = (options.get("chosen") or {}).get(name)
    if one is None:
        return None

    def say(message):
        if report:
            report(f"{NAMES[name]} {message}")

    frame, box = coordinate_type(header), one.box
    if frame != "hpc":
        if one.rotates:
            say("does not follow the Sun's rotation: the images are not in helioprojective coordinates")
        if frame == coordinate_type(fits_header(one.file)) == "radec":
            move = _way_in_radec(one, header, lambda why: say(f"stays at its pixels: {why}"))
            box = _by_whole_pixels(*_on_the_sun(one, move))
        # (if its image is gone: at the same pixels in every one it does not matter which it was)
        if report and one.lost and (box != one.box or one.lost.endswith(OTHER_COORDINATES)):
            report(one.lost)
        return box
    still, middle = at_its_pixels(one, header), None
    if one.rotates:
        try:
            middle = _rotated(one, header)
        except FrameError:
            raise
        except Exception as e:
            stays = "pixels" if still else "Solar X and Y"
            say(f"stays at its {stays} and does not follow the Sun's rotation: {why_failed(e)}")
    if still and not middle:
        if one.with_sun or coordinate_type(fits_header(one.file)) != "hpc":
            return box
        # (a composite of nothing beyond its image: all of it is all of one of another size, too)
        last = header["NAXIS1"] - 1, header["NAXIS2"] - 1
        alike = max(abs(box[1] - last[0]), abs(box[3] - last[1])) <= 2
        return box if alike else (0, last[0], 0, last[1])
    if one.lost and report:
        report(one.lost)
    # (with the rotation, as large as it was chosen: for another spacecraft the place it had then can be by the
    # limb, or behind the Sun. All there is to see is round the Sun wherever that is seen from)
    on_surface = not middle and not (one.everything and two_places(fits_header(one.file), header))
    x, y, columns, rows = _on_the_sun(one, _way(one, header, on_surface))
    return _by_whole_pixels(*(middle or (x, y)), columns, rows)


def _by_whole_pixels(x, y, columns, rows):
    """The box of so many ``columns`` and ``rows`` round the middle ``x`` and ``y``.
    Half a pixel goes always the same way: a region and a box keep their distance."""
    columns, rows = max(1, round(columns)), max(1, round(rows))
    left, bottom = (math.floor(at - (count - 1) / 2 + 0.5 + 1e-6) for at, count in ((x, columns), (y, rows)))
    return left, left + columns - 1, bottom, bottom + rows - 1


def at_its_pixels(one, header):
    """Whether ``one``, a Chosen, is at the same pixels in the image with ``header``
    as in its own, unless it follows the Sun's rotation."""
    grid = one.along and header_frame("", header).grid
    return not one.with_sun or bool(grid) and same_places(grid, one.along, along=True)


def _middle(box):
    return (box[0] + box[1]) / 2, (box[2] + box[3]) / 2


def _way(one, header, on_surface=True):
    """How what is marked goes from the image of ``one``, a Chosen, to another with
    ``header`` in the same coordinates, as in the main window: with the Sun in Solar
    XY, at its pixels in RA/Dec; and where these are of another size, or the Sun was
    seen from elsewhere, to the same place on its surface or, if not ``on_surface``,
    to the same Solar X and Y. A function of arrays of pixels xs and ys, or None
    (sky_view.marks_map)."""
    from ..coordinates.observer import names_its_observer
    from ..coordinates.sky_grid import sky_wcs

    own = fits_header(one.file)
    before, now = sky_wcs(own), sky_wcs(header)
    # (two that were converted can differ by a pixel or two in their size)
    turned = one.with_sun or names_its_observer(own)
    view = KeptView(
        (own["NAXIS1"], own["NAXIS2"]), None, None, turned, wcs_kind(before), before, own, turns=bool(one.along)
    )
    return marks_map(view, (header["NAXIS1"], header["NAXIS2"]), now, header, on_surface)


def _way_in_radec(one, header, report):
    """_way for two images in RA/Dec. None, too, if it is not known how one of them
    lies on the sky: what is marked stays at its pixels then, as in the main window,
    and ``report(why)`` hears that if the pixels of the two are not alike."""
    from astropy.wcs import WcsError

    both = fits_header(one.file), header
    try:
        if all("-" in image["CTYPE1"] for image in both):
            return _way(one, header)
        why = "The image has no sky coordinates"  # (its axes, RA and DEC, are plain numbers)
    except WcsError:
        why = "The image's coordinates could not be read"
    except ValueError as e:
        why = e
    grids = [header_frame("", image).grid for image in both]
    if not (all(grids) and same_places(*grids)):
        report(why)
    return None


def way_of_annotations(options, header, report):
    """How the annotations of a video go to the image with ``header``: (the header
    of the one that they were made on; the function from its pixels to those of
    that, or None if they are the same, see _way). None if they are at their
    coordinates."""
    one = (options.get("chosen") or {}).get("annotations")
    if one is None or coordinate_type(header) != ("hpc" if one.with_sun else "radec"):
        return None
    if not one.with_sun:
        move = _way_in_radec(one, header, lambda why: report(f"The annotations stay at their pixels: {why}"))
        return fits_header(one.file), move
    still = at_its_pixels(one, header)
    if one.lost:
        if still:
            report(one.lost)
        return None
    ways = []
    if one.own:
        ways.append(_way(one._replace(file=one.own, along=()), fits_header(one.file)))
    if not still:
        ways.append(_way(one, header))

    def go(xs, ys):
        for way in filter(None, ways):
            xs, ys = way(xs, ys)
        return xs, ys

    return fits_header(one.own or one.file), go


def _on_the_sun(one, move):
    """Where ``one``, a Chosen, is on the image that ``move`` (see _way) leads to: its
    middle x and y, and how many pixels it has across and up."""
    x_min, x_max, y_min, y_max = one.box
    box = *_middle(one.box), x_max - x_min + 1, y_max - y_min + 1, 0.0
    if move is not None:
        (box,) = moved_boxes(move, [box])
    if box is None:
        raise FrameError("does not show that part of the Sun")
    x, y, columns, rows, angle = box
    return (x, y, rows, columns) if round(angle / 90) % 2 else (x, y, columns, rows)


def _rotated(one, header):
    """The middle x and y of ``one``, a Chosen of an image in Solar XY, on that
    with ``header``, the Sun having turned since. Raises FrameError if it is behind
    the Sun by then, and another exception that says why if it is not known."""
    from sunpy.physics.differential_rotation import solar_rotate_coordinate

    middle, wcs = _middle(one.box), _as_seen(header)
    start = _as_seen(fits_header(one.file)).pixel_to_world(*middle)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        # (the observer carries its time)
        moved = solar_rotate_coordinate(start, observer=wcs.pixel_to_world(*middle).frame.observer)
    x, y = (float(value) for value in wcs.world_to_pixel(moved))
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError("its middle is not on the Sun")
    if not moved.is_visible():
        raise FrameError("does not show that part of the Sun")
    return x, y


def _as_seen(header):
    """The WCS of an image in Solar XY with ``header`` that tells sunpy, too, when
    and from where the Sun was seen. What sunpy cannot read is told it as the rest of
    the program has it: a clock that stands apart from the day (image_meta.header_time),
    the axes SOLAR-X and SOLAR-Y, a unit that is missing or spelled in another way, and
    an image that names no observer, which was taken from the Earth
    (layer_geometry.place_of)."""
    from astropy.wcs import WCS

    when = utc_time(header_time(header))
    units = {str(header.get(f"CUNIT{axis}")).strip() for axis in (1, 2)}
    wcs = WCS(header, naxis=2) if units <= {"arcsec", "deg"} else None
    if wcs is not None and wcs.has_celestial:
        if when is not None:  # (of the day alone sunpy takes midnight)
            wcs.wcs.dateobs, wcs.wcs.dateavg = when.isoformat(), ""
        frame = wcs.pixel_to_world(0, 0).frame
        if frame.observer is not None and frame.obstime is not None:
            return wcs
    if when is None:
        raise ValueError("one of the images does not say when it was taken")
    place = place_of(header)
    lon, lat, distance = place.observer
    seen = place.wcs.wcs
    seen.dateobs = when.isoformat()
    seen.aux.hgln_obs, seen.aux.hglt_obs, seen.aux.dsun_obs = math.degrees(lon), math.degrees(lat), distance
    return place.wcs


def cut_out(data, box, blank=False):
    """(the pixels ``box`` of ``data``, the one (x, y) at their lower left
    corner). What of them is over its edge is NaN if it is to be ``blank``, else
    left out. Raises FrameError if all of them are."""
    left, right, bottom, top = _inside(box, *data.shape[::-1])
    shown = data[bottom : top + 1, left : right + 1]
    beyond = (bottom - box[2], box[3] - top), (left - box[0], box[1] - right)
    if not (blank and np.any(beyond)):
        return shown, (left, bottom)
    shown = np.pad(shown.astype(np.result_type(shown, np.float32)), beyond, constant_values=np.nan)
    return shown, (box[0], box[2])


def crop_region(data, options, header, report=None):
    """(what the region shows of ``data``, that of the image with ``header``; the
    pixel (x, y) at its lower left corner): all of it without a region. Past the
    edge of an image with sky coordinates it is blank, so that all frames are of the
    same part of the Sun. Raises FrameError; ``report``: see placed."""
    region = placed(options, "region", header, report)
    if region is None:
        return data, (0, 0)
    return cut_out(data, region, blank=options["chosen"]["region"].with_sun or coordinate_type(header) == "radec")


def say_what_is_off(options, header, report):
    """Have ``report(message)`` hear if the image with ``header`` has not all of the
    line plot's box: its curves are of what there is of it. (Of the region that is
    seen: it is blank there.)"""
    partly = "partly "
    try:
        box = placed(options, "box", header)
        if box is None or _inside(box, header["NAXIS1"], header["NAXIS2"]) == box:
            return
    except FrameError:
        partly = ""
    report(f"{NAMES['box']} is {partly}off the image")


def pixels_in_view(limits, size):
    """(first, last) of an axis's ``size`` pixels that lie between ``limits``
    (either way round; pixel n is the one from n - 0.5 to n + 0.5)."""
    low, high = sorted(limits)
    return max(0, round(low + 0.5)), min(size - 1, round(high - 0.5))


def boxes_in_coordinates(path, options, before, boxes):
    """Where ``boxes`` of the image ``path`` in the coordinates ``before`` are in
    it in the coordinates of ``options``: around the same position on the sky and
    of the same size, as the main window keeps its view (processing/sky_view.py).
    None for one that is not in the image any more. Raises FrameError."""
    from ..coordinates.sky_grid import sky_wcs

    images = []
    for coordinates in (before, options.get("coordinates")):
        file = frame_file(path, dict(options, coordinates=coordinates))
        try:
            header = fits_header(file)
            wcs = sky_wcs(header)
        except Exception as e:
            raise FrameError(why_unreadable(path, e))
        images.append(((header["NAXIS1"], header["NAXIS2"]), wcs_kind(wcs), wcs, dict(header)))
    old, (shape, kind, wcs, header) = images
    if kind == old[1]:
        return list(boxes)
    moved = []
    for x_min, x_max, y_min, y_max in boxes:
        view = KeptView(old[0], (x_min - 0.5, x_max + 0.5), (y_min - 0.5, y_max + 0.5), False, *old[1:])
        limits = limits_for(view, shape, wcs, header)
        moved.append(limits and tuple(
            pixel for ends, size in zip(limits, shape) for pixel in pixels_in_view(ends, size)
        ))
    return moved
