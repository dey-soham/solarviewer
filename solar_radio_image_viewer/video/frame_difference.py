"""
A frame less another image, or divided by it: the difference a video is of.

Which image each frame is compared with is found before any is drawn
(others_of, apply_difference), by the rules of the main window (processing/
differences.py) among the images the video is of: a running difference takes
the one before it in time at its frequency, or the one so many images or
seconds before it, and the others a base, the first of them if none is chosen.
An image without one is no frame, nor is the base.

What comes of the two is worked out where the frame is drawn (compare), as the
main window has it: each pixel less the one at the same place, after the other
image was laid on those of the frame's if they lie elsewhere or the Sun has
moved. No Qt: frames are drawn in worker processes.
"""

import os
from datetime import datetime

from ..processing.differences import (
    WORDS,
    Against,
    Compared,
    Difference,
    NotAlike,
    base_for,
    image_before,
    laid_on,
    other_plane,
    pixels_compared,
    side_of,
    sun_moved,
)
from ..processing.image_meta import observation_time
from ..processing.planes import cube_of, image_planes, plane_path
from ..processing.series import Series, read_frame, read_frames
from .coordinates import FrameError, frame_file, why_unreadable
from .frame_data import drawn_data, load_frame_data
from .titles import file_name


class NoDifference(ValueError):
    """There is no frame of the difference asked for. The message says why."""


def asked_of(options):
    """The Difference that the ``options`` of a video ask for, whose base is a
    frame image or "" for the first; None for the images themselves."""
    kind = options.get("difference") or "none"
    if kind not in WORDS:
        return None
    return Difference(
        kind,
        options.get("difference_steps") or 1,
        options.get("difference_seconds") or 0.0,
        options.get("difference_base") or "",
    )


def is_ratio(options):
    """Whether the frames show one image divided by another."""
    return options.get("difference") == "ratio" and bool(options.get("difference_files"))


# ------------------------------------------- which image each is compared with
def frames_of(files, times, cancelled=None):
    """The series_frames.Frame of each of the images ``files``, seen at
    ``times``: of the plane of a cube that of the cube. Not for the window's
    thread (see read_frames)."""
    cubes = [cube_of(path)[0] for path in files]
    different = list(dict.fromkeys(cubes))
    read = dict(zip(different, read_frames(different, cancelled=cancelled)))
    return [
        read[cube]._replace(path=path, time=when or read[cube].time) for path, cube, when in zip(files, cubes, times)
    ]


def others_of(files, options, frames=None):
    """For each of the images ``files`` of a video the one it is compared with
    as ``options`` ask, "" for one that is no frame. (One that cannot be read
    is, and says so.) ``frames``: what is known of them (see frames_of; read
    here if not given). Raises NoDifference."""
    asked = asked_of(options)
    if asked.kind == "ratio" and options.get("stokes") == "PANG":
        raise NoDifference("An angle has no ratio.")
    if frames is None:
        frames = frames_of(files, options.get("frame_times") or [None] * len(files))
    base = asked.base
    if asked.kind != "running" and base not in files:
        if base:
            frames = [*frames, *frames_of([base], [None])]
        elif len({cube_of(path)[0] for path in files}) == 1:
            base = files[0]  # (the planes of one cube, all channels of which are of one time)
    series, others = Series(frames), []
    for index, path in enumerate(files):
        try:
            if frames[index].error:
                other = next((another for another in files if another != path), path)
            elif asked.kind == "running":
                other = image_before(series, index, asked)
            else:
                other = base_for(series, index, base)
        except NotAlike:
            other = path
        others.append("" if os.path.abspath(other) == os.path.abspath(path) else other)
    if any(others):
        return others
    if asked.kind != "running":
        raise NoDifference("The only image there is is the base.")
    if len(set(files)) < 2:
        raise NoDifference("A running difference needs at least two frames.")
    if asked.seconds:
        raise NoDifference(f"No frame has another about {asked.seconds:g} s before it.")
    many = "one" if asked.steps == 1 else asked.steps
    raise NoDifference(f"No frame has {many} before it in time, of its frequency.")


def apply_difference(files, options, others=None):
    """(files, options) for the difference options["difference"] asks for:
    "running", over options["difference_steps"] images or, if not 0,
    options["difference_seconds"], "base" or "ratio", to
    options["difference_base"]. The frames are those of ``files`` that have
    another image to be compared with, which options["difference_files"] then
    has for each; their times and the files of their composites and contours
    stay with them. ``others``: what others_of gave, if it was asked."""
    if asked_of(options) is None or "difference_files" in options or not files:
        return files, options
    others = others_of(files, options) if others is None else others

    def kept(values):
        return [value for value, other in zip(values, others) if other]

    options = dict(options, difference_files=kept(others))
    for given in ("frame_times", "composite_files", "composite_gaps"):
        if options.get(given):
            options[given] = kept(options[given])
    options["contour_layers"] = [
        dict(layer, frame_files=kept(layer["frame_files"])) if "frame_files" in layer else layer
        for layer in options.get("contour_layers") or []
    ]
    return kept(files), options


# ------------------------------------------------------------ what comes of it
def compare(path, data, header, other, options, report=None):
    """(``data``, which is drawn of the frame image ``path`` with ``header``,
    less what is drawn of the image ``other``, or divided by it; the
    differences.Compared of the two). Raises FrameError."""
    kind = options.get("difference")
    kind = kind if kind in WORDS else "running"
    (cube, plane), (of, at) = ((name, plane or 0) for name, plane in map(cube_of, (path, other)))
    try:
        if kind != "running":  # (of another cube of channels it is the same channel)
            of, at = other_plane(cube, plane, Against(Difference(kind, base=of, plane=at), of))
        own, reference = read_frame(cube), read_frame(of)
        if None not in (own.shape, reference.shape) and own.shape != reference.shape:
            raise FrameError("is {:,} × {:,} pixels, not {:,} × {:,}".format(*reference.shape, *own.shape))
        sides = _timed(side_of(cube, plane)), _timed(side_of(of, at))
        name = name_of(sides[1])
        with laid_on(of, at, (frame_file(path, options), 0), cube, sun_moved(*sides)) as (file, _, laid):
            seen, its_header = load_frame_data(name, options, file if laid else None)
        if its_header["BUNIT"] != header["BUNIT"]:
            raise FrameError("is in {}, not {}".format(*(one["BUNIT"] or "no unit" for one in (its_header, header))))
        seen = drawn_data(name, options, seen, its_header, report)[0]
    except Exception as e:
        why = str(e) if isinstance(e, (FrameError, NotAlike)) else why_unreadable(of, e)
        if isinstance(e, NotAlike):  # (which begins with its name, or says what is wrong between them)
            its = f"{file_name(of)} "
            why = why[len(its):] if why.startswith(its) else f"cannot be: {why}"
        raise FrameError(why, "the image it is divided by" if kind == "ratio" else "the image subtracted from it")
    light = own.frequency is None
    values = pixels_compared(data.T, seen.T, kind, options.get("stokes", "I"), light).T  # (there x is first)
    return values, Compared(kind, *sides, laid)


def _timed(side):
    """The ``side`` of a difference with the time its file's name says, where
    its header says none, as the frames have it."""
    when = side.time or observation_time(None, side.path, plain_date=True)
    return side._replace(time=when if isinstance(when, datetime) else None)


def name_of(side):
    """What the image of a differences.Side is called as a frame."""
    planes = image_planes(side.path)
    return plane_path(side.path, side.plane, planes.kind) if planes.axes else side.path
