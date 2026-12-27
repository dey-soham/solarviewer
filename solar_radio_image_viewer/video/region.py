"""
The region a video shows of its images, and the box of its line plot: where
each of them is in the image of a frame.

Both were chosen on one image and are in pixels of that, which need not be a
frame of the video. In Solar XY they are a part of the Sun: as what is marked in
the main window does (processing/sky_view.py), they go with it through images
that are all of one place in the sky, or follow its rotation if that is asked
for. In RA/Dec, and in cut-outs that follow the rotation themselves, they stay at
their pixels.

A box is (x_min, x_max, y_min, y_max), the last pixels included. No Qt: frames
are drawn in worker processes.
"""

import math
import warnings
from contextlib import suppress
from typing import NamedTuple

import numpy as np

from ..processing.image_meta import fits_header
from ..processing.planes import cube_of
from ..processing.series_frames import read_frames, same_places, turn_along
from ..processing.sky_view import KeptView, limits_for, marks_map, moved_boxes, wcs_kind
from .composite import paints
from .coordinates import FrameError, coordinate_type, frame_file, why_unreadable
from .lightcurve import curves_of, line_plot_options
from .titles import file_name

NAMES = {"region": "The region", "box": "The line plot's box"}  # in what is said of them


class Chosen(NamedTuple):
    """The region or the box of a video: options["chosen"] has them (settle_chosen)."""

    box: tuple  # in pixels of the image it was chosen on
    file: str  # that image in the video's coordinates, a FITS file
    with_sun: bool = False  # it goes with the Sun's middle
    rotates: bool = False  # it follows the Sun's rotation, where it can
    lost: str = ""  # what is said of it if it is counted from another image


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
    """The image that the annotations of a video at Solar X and Y were made on,
    None for none or if it is not known."""
    return (options.get("annotations") or {}).get("image")


def chosen_images(options):
    """The images that the region and the line plot's box were chosen on, and the
    annotations made on, where they are known: a video reads them, too, frames of
    it or not."""
    paths = [*(path for _, path in _asked_for(options).values()), _annotated(options)]
    return list(dict.fromkeys(path for path in paths if path))


def settle_chosen(files, options, first):
    """Put what is ``Chosen`` for the video of ``files`` into options["chosen"]:
    the "region", inside its image and of an even size as H.264 needs it, and
    the "box" of the line plot. ``first`` is the first frame that can be shown
    (its path, its FITS file and header): what was chosen on no image that is
    known, or on one that cannot be read, is counted from it. Raises FrameError
    for a region that has nothing of its image. options["annotated"] is the image
    in whose pixels the annotations stay (None: at their Solar X and Y)."""
    path, *read = first
    painted = paints(options)
    follow = bool(options.get("track_rotation") and options.get("region_enabled"))
    chosen = {}
    for name, (box, image) in _asked_for(options).items():
        file, header, lost = _read_or_first(name, image, options, read)
        ends = 0, header["NAXIS1"] - 1, 0, header["NAXIS2"] - 1
        box = [end if at is None else at for at, end in zip(box, ends)]
        one = Chosen((*sorted(box[:2]), *sorted(box[2:])), file, coordinate_type(header) == "hpc", follow, lost)
        if one.with_sun:
            along, like_them = _go_along(files, path if lost or not image else image, path)
            if along and not like_them:  # (it is where the first frame has it, and stays there)
                one = one._replace(box=placed({"chosen": {name: one}}, name, read[1]), file=read[0])
            one = one._replace(with_sun=not along)
        if name == "region":
            header = fits_header(one.file)
            try:  # (a composite may show a corona round its image)
                box = _even_box(one.box, header["NAXIS1"], header["NAXIS2"], beyond=painted)
            except FrameError as e:
                raise FrameError(str(e), "The first image" if one.file == read[0] else file_name(image))
            one = one._replace(box=box)
        chosen[name] = one
    if painted and "region" not in chosen:
        # (all there is to see is more than the image, or can be)
        chosen["region"] = Chosen(_even_box(options["composite_shared"]["whole"], 0, 0, beyond=True), read[0])
    options["chosen"], options["annotated"] = chosen, None
    if (image := _annotated(options)) and coordinate_type(read[1]) == "hpc":
        with suppress(Exception):  # (it is gone)
            file = frame_file(image, options)
            options["annotated"] = file if all(_go_along(files, image, path)) else None


def _read_or_first(name, path, options, first):
    """(FITS file, header, "") of the image ``path`` that the region or the box
    ``name`` was chosen on, or those of the ``first`` frame for none; these, too,
    if it cannot be used, and what is said of that."""
    if not path:
        return *first, ""
    try:
        file = frame_file(path, options)
        header = fits_header(file)
        if coordinate_type(header) != coordinate_type(first[1]):  # (of other images, with settings gone on with)
            raise FrameError("is in other coordinates")
        return file, header, ""
    except Exception as e:
        why = e if isinstance(e, FrameError) else why_unreadable(path, e)
        return *first, f"{NAMES[name]} is counted from the first frame: its own image, {file_name(path)}, {why}"


def _go_along(files, image, first):
    """(Whether the frames ``files`` go along with the Sun's rotation themselves,
    as cut-outs do that follow an active region; whether ``image`` is one like
    them). One frame alone does not tell: it does together with that image.
    ``first`` is a frame that can be read."""
    first, image, *files = (cube_of(path)[0] for path in (first, image, *files))
    start, one = read_frames([first, image])
    if not start.pointing:
        return False, True  # (in RA/Dec, or CASA's: the rest need not be read)
    frames = read_frames(dict.fromkeys(files))
    if image in files:
        return turn_along(frames), True
    # (cut-outs of one size on the Sun often have a pixel or two more)
    alike = one.shape and all(abs(a - b) <= 2 for a, b in zip(one.shape, start.shape))
    like_them = alike and same_places((*start.shape, *one.cell), start.grid) and turn_along([*frames, one])
    return like_them or turn_along(frames), like_them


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
    """The "region", or the "box" of the line plot, in pixels of the image with
    ``header``, over whose edge it can go; None if there is none.
    ``report(message)`` hears what of it is not as it was asked for. Raises
    FrameError for an image that does not show its place on the Sun."""
    one = (options.get("chosen") or {}).get(name)
    if one is None:
        return None

    def say(message):
        if report:
            report(f"{NAMES[name]} {message}")

    if coordinate_type(header) != "hpc":
        if one.rotates:
            say("does not follow the Sun's rotation: the images are not in helioprojective coordinates")
        return one.box
    middle = None
    if one.rotates:
        try:
            middle = _rotated(one, header)
        except Exception as e:
            stays = "Solar X and Y" if one.with_sun else "pixels"
            say(f"stays at its {stays} and does not follow the Sun's rotation: {e}")
    if not (one.with_sun or middle):
        return one.box
    if one.lost and report:
        report(one.lost)
    x, y, columns, rows = _on_the_sun(one, header)
    x, y = middle or (x, y)
    # By whole pixels, half of one always the same way: a region and a box keep their distance
    columns, rows = max(1, round(columns)), max(1, round(rows))
    left, bottom = (math.floor(at - (count - 1) / 2 + 0.5 + 1e-6) for at, count in ((x, columns), (y, rows)))
    return left, left + columns - 1, bottom, bottom + rows - 1


def _middle(box):
    return (box[0] + box[1]) / 2, (box[2] + box[3]) / 2


def _on_the_sun(one, header):
    """Where ``one``, a Chosen of an image in Solar XY, is on another with
    ``header``: its middle x and y, and how many pixels it has across and up. As
    the main window moves a region: with the Sun, and where the pixels are of
    another size to the same place, as large as it was."""
    from ..coordinates.sky_grid import sky_wcs

    own = fits_header(one.file)
    before, now = sky_wcs(own), sky_wcs(header)
    # (turned: two that were converted can differ by a pixel or two in their size)
    view = KeptView((own["NAXIS1"], own["NAXIS2"]), None, None, True, wcs_kind(before), before, own)
    move = marks_map(view, (header["NAXIS1"], header["NAXIS2"]), now, header)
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
    with ``header``, the Sun having turned since. Raises an exception that says
    why it is not known."""
    from astropy.wcs import WCS
    from sunpy.physics.differential_rotation import solar_rotate_coordinate

    middle = _middle(one.box)
    start = WCS(fits_header(one.file), naxis=2).pixel_to_world(*middle)
    wcs = WCS(header, naxis=2)
    frame = wcs.pixel_to_world(*middle).frame
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        # The observer carries its time; without one, rotate to the time
        if frame.observer is not None:
            moved = solar_rotate_coordinate(start, observer=frame.observer)
        else:
            moved = solar_rotate_coordinate(start, time=frame.obstime)
    x, y = (float(value) for value in wcs.world_to_pixel(moved))
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError("its middle is not on the Sun")
    return x, y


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
    pixel (x, y) at its lower left corner): all of it without a region. One that
    goes with the Sun is blank past the edge of the image, so that all frames are
    of the same part of it. Raises FrameError; ``report``: see placed."""
    region = placed(options, "region", header, report)
    if region is None:
        return data, (0, 0)
    one = options["chosen"]["region"]
    return cut_out(data, region, blank=one.with_sun or one.rotates)


def say_what_is_off(options, header, report):
    """Have ``report(message)`` hear if the image with ``header`` has not all of the
    region or of the box that a curve of the line plot is of: the curve is of what
    it has there."""
    line_plot = line_plot_options(options)
    for name, area in (("region", "shown"), ("box", "box")):
        if not curves_of(line_plot, area) or (name == "region" and paints(options)):
            continue  # (a composite may show more than its image)
        try:
            box = placed(options, name, header)
            partly = "partly "
            if box is None or _inside(box, header["NAXIS1"], header["NAXIS2"]) == box:
                continue
        except FrameError:
            partly = ""
        report(f"{NAMES[name]} is {partly}off the image")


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
    from astropy.wcs import WCS

    images = []
    for coordinates in (before, options.get("coordinates")):
        header = fits_header(frame_file(path, dict(options, coordinates=coordinates)))
        wcs = WCS(header, naxis=2)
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
