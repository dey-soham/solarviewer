"""
What is marked on a pane's image, and where that goes when another image takes
its place.

The regions, the shapes, texts and arrows, the lines of the Ruler, of the Profile
and of a time-distance map, and the Sun's disk where the user has put it are
placed in pixels of the image shown. When the pane shows another image, or its
own in other coordinates, each goes where it lies on that (processing/sky_view.py).

What has no place there, as the far side of the Sun for another spacecraft, is
taken off the image, and has with it from then on where it was on the last image
that had it (``away``). It comes back on the first that has it again, unless the
user has deleted it, or put it elsewhere, meanwhile. The history of the
annotations and a session keep that with it.
"""

import copy
import logging
import os
from functools import partial

import numpy as np

from ..processing.layer_geometry import two_places
from ..processing.sky_view import (
    OFF,
    PASSING,
    KeptView,
    limits_for,
    marks_map,
    moved_boxes,
    place_of_shape,
    put_shape,
    wcs_kind,
    zoom_left,
)

logger = logging.getLogger(__name__)


# ------------------------------------------------------------- the kinds of it
class _Area:
    """The region ``of``."""

    def __init__(self, of):
        self.of = of
        self.name = of.name

    def box(self):
        """As moved_boxes has it: a middle x and y, a width, a height, an angle."""
        return self.of.exact_box

    def go(self, box):
        self.of.carry(box)

    @property
    def away(self):
        """What leave() was told, and as ``was`` how it was then; None for what
        is on the image."""
        return self.of.away

    def leave(self, away):
        """Off the image, as large as it is."""
        self.of.leave(away)

    def come_back(self):
        """To where it was."""
        self.of.come_back()


class _Named:
    """An annotation, or a line of the Ruler or the Profile: ``of`` is a
    dictionary, with where it is under ``NAMES``."""

    @property
    def away(self):
        return self.of.get("away")

    def leave(self, away):
        self.of["away"] = {**away, "was": {name: self.of[name] for name in self.names if name in self.of}}
        self.of.update((name, OFF) for name in self.places)

    def come_back(self):
        was = self.of.pop("away")["was"]
        for name in self.names:
            self.of.pop(name, None)
        self.of.update(was)


class _Shape(_Named):
    """The shape annotation ``of``."""

    names = "type", "center_x", "center_y", "width", "height", "angle"
    places = "center_x", "center_y"

    def __init__(self, of):
        self.of = of
        self.name = f"The {of['type']}"

    def box(self):
        return place_of_shape(self.of)

    def go(self, box):
        put_shape(self.of, box)


class _Points(_Named):
    """A text, an arrow or a line of a tool: x and y of its points are under ``names``."""

    def __init__(self, of, names, name="The line"):
        self.of, self.names, self.places, self.name = of, names, names, name

    def points(self):
        values = [self.of[name] for name in self.names]
        return list(zip(values[::2], values[1::2]))

    def go(self, points):
        self.of.update(zip(self.names, (float(value) for point in points for value in point)))


class _Line:
    """The line of a time-distance map, ``of`` (a DistanceLine)."""

    name = "The line"

    def __init__(self, of):
        self.of = of

    def points(self):
        return list(self.of.points)

    def go(self, points):
        self.of.points = points

    @property
    def away(self):
        return self.of.away

    def leave(self, away):
        self.of.away = {**away, "was": self.of.points}
        self.of.points = [(OFF, OFF)] * len(self.of.points)

    def come_back(self):
        self.of.points, self.of.away = self.of.away["was"], None


def _go(marks, move):
    """The ``marks`` go where ``move`` puts them. Returns those that have no
    place there: they stay as they are, an arrow or a line whole."""
    if move is None:
        return []
    lost = []
    areas = [mark for mark in marks if hasattr(mark, "box")]
    for mark, box in zip(areas, moved_boxes(move, [mark.box() for mark in areas])):
        if box is None:
            lost.append(mark)
        else:
            mark.go(box)
    lines = [mark for mark in marks if hasattr(mark, "points")]
    if lines:
        points = [mark.points() for mark in lines]
        there = iter(np.transpose(move(*np.transpose([point for some in points for point in some]))).tolist())
        for mark, some in zip(lines, points):
            some = [next(there) for _point in some]
            if np.isfinite(some).all():
                mark.go(some)
            else:
                lost.append(mark)
    return lost


# ------------------------------------------------------- the image it was on
def _image_of(view):
    """What there is to know of the image of ``view`` (a KeptView) to have back
    from it what was marked there, as a session can keep it."""
    header = {key: value for key, value in view.header.items() if key and isinstance(value, (str, int, float))}
    return {
        "pixels": list(view.shape), "frame": view.kind, "wcs": dict(view.wcs.to_header(relax=True)), "header": header,
        "path": view.path,
    }


def _view_of(image):
    """The KeptView of ``image``, what _image_of gave."""
    from astropy.wcs import WCS

    limits = (0.0, 1.0), (0.0, 1.0)
    return KeptView(
        tuple(image["pixels"]), *limits, False, image["frame"], WCS(image["wcs"], naxis=2), image["header"], another=True
    )


def before_it_left(region):
    """The ``region``, one that is away, as it was on the last image that had it: (a
    copy of it, the file of that image, its KeptView). None if that is not there, or
    was converted to other coordinates."""
    image = region.away.get("image") or {}
    if not image.get("path") or not os.path.exists(image["path"]):
        return None
    there = copy.copy(region)
    there.come_back()
    return there, image["path"], _view_of(image)


def _is_known(view, shape, wcs, header):
    """Whether it can be told where the image of ``view`` is on that of ``shape``,
    ``wcs`` and ``header``: not on one without a time, say, in other coordinates."""
    try:
        move = marks_map(view, shape, wcs, header)
        if move is not None:
            move([sum(view.xlim) / 2], [sum(view.ylim) / 2])
    except ValueError as e:
        logger.info("It is not known what is where on the image: %s", e)
        return False
    return True


class MarksMixin:
    """Has what is marked go from image to image.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``arrow_annotations``, ``carry_annotation_history``, ``converted_to``, ``current_header``,
    ``current_image_data``, ``distance_line``, ``forget_annotation_history``,
    ``imagename``, ``init_region_editor``, ``marks_asked``, ``_nav_axes``,
    ``_profile_cut``, ``regions``, ``_ruler_ends``, ``schedule_plot``,
    ``selected_annotation``, ``shape_annotations``, ``solar_disk_auto_compute``,
    ``solar_disk_center``, ``source_path``, ``text_annotations``, ``timeline``,
    ``_view_target``
    """

    marks_moved = 0  # how often: a region is the same one, in other pixels
    _marks_from = None  # the view of the image that a file just opened replaces
    _marks_carried = None  # the view they were carried on from last
    _sky_left = None  # the view of the last image gone on from that has coordinates
    _unplaced = None  # (the image shown, the view of the one before it), where nobody knows what is where on it
    _zoom_left = None  # (the image shown whole, the view of the zoom that it has nothing of)

    # ------------------------------------------------- the image gone on from
    def _view_shown(self, turned=False):
        """The view of the image shown, for the one that replaces it to
        keep (sky_view's KeptView), or None without an image."""
        ax = self._nav_axes() if self.current_image_data is not None else None
        if ax is None:
            return None
        wcs = getattr(ax, "wcs", None)
        if wcs is not None and getattr(wcs, "naxis", 0) < 2:
            wcs = None
        along = self.timeline.turns_along
        return KeptView(
            self.current_image_data.shape[:2],
            *self._view_target(ax),
            turned,
            wcs_kind(wcs),
            wcs,
            dict(getattr(self, "current_header", None) or {}),
            turns=along,
            still=along,
            zoom=self._zoom_left[1] if self._zoom_left is not None and self._zoom_left[0] == self.imagename else None,
            path="" if self.converted_to()[0] is not None else self.source_path() or "",
        )

    def _limits_kept(self, view, shape, wcs, header):
        """The limits that keep ``view``, of the image before, on the one shown now,
        of ``shape``, ``wcs`` and ``header``; None: all of it is shown. A zoom on what
        it has nothing of is kept for the next image that has it."""
        limits = limits_for(view, shape, wcs, header)
        zoom = zoom_left(view, limits, wcs)
        self._zoom_left = zoom and (self.imagename, zoom)
        return limits

    def view_to(self, path, turned=False, beside=True):
        """The same for the image ``path``, one ``beside`` it or of another folder."""
        view = self._view_shown(turned)
        turns = view is not None and (view.turns or self.timeline.goes_along(path))
        return view and view._replace(another=True, turns=turns, still=view.still and beside)

    def _view_left(self, path, turned=False, beside=True):
        """What the pane goes on with to the image ``path``. One that has no
        coordinates lies as the image before it did, for all that is known: what is
        marked, and the view, stay at their pixels on it, and go on from there as
        from that one. One of another size, or one without a time, or the like,
        that could not be converted as the others are, is shown whole, and all
        goes on from the image before it."""
        view, before = self.view_to(path, turned, beside), self._sky_left
        if view is not None:
            self.timeline.leaves_it()
            if view.kind is None and before is not None:
                there = dict(xlim=view.xlim, ylim=view.ylim) if before.shape == view.shape else {}
                return before._replace(**there, turned=turned)
            if turned and self._unplaced is not None and self._unplaced[0] == self.imagename:
                return self._unplaced[1]
        self._sky_left = view
        return view

    def _image_shown(self):
        """The shape, the 2D WCS and the header of the image shown."""
        wcs = getattr(self._nav_axes(), "wcs", None)
        return self.current_image_data.shape[:2], wcs, getattr(self, "current_header", None) or {}

    # ------------------------------------------------------------ what is marked
    def region_from(self, pane, region):
        """The ``region`` of another ``pane`` as a step from its image to the one
        here would have it, a copy that may be away: where the two were taken from
        two places in space, or that image has no place for it. None for all others,
        which are at the same place of the sky (compare_sync.region_in)."""
        there, (shape, wcs, header) = copy.copy(region), self._image_shown()
        onto = partial(marks_map, shape=shape, wcs=wcs, header=header)
        if region.away:
            those_back([_Area(there)], onto)
            return there
        view = pane._view_shown()._replace(another=True, turns=False, still=False)
        if two_places(view.header, header) is None:
            return None
        if _go([_Area(there)], onto(view)):
            there.leave(_away(view, onto))
        return there

    def _all_marks(self):
        marks = [_Area(region) for region in self.regions]
        marks += [_Shape(shape) for shape in self.shape_annotations]
        marks += [_Points(text, ("x", "y"), "The text") for text in self.text_annotations]
        marks += [_Points(arrow, ("x1", "y1", "x2", "y2"), "The arrow") for arrow in self.arrow_annotations]
        # (off the image these two are not kept: MeasuringMixin.redraw_measurements)
        marks += [_Points(ends, ("x1", "y1", "x2", "y2")) for ends in (self._ruler_ends, self._profile_cut) if ends]
        return marks + ([_Line(self.distance_line)] if self.distance_line is not None else [])

    def marks_note(self):
        """What to say of what is not on the image shown, "" if all is."""
        away = [mark for mark in self._all_marks() if mark.away]
        if not away:
            return ""
        why = away[0].away["why"]
        if len(away) == 1:
            return f"{away[0].name} is {why}"
        kind = "regions" if all(isinstance(mark, _Area) for mark in away) else "marks"
        return f"{len(away):,} {kind} are {why}"

    # ---------------------------------------------------- from image to image
    def _carry_marks(self, view, shape, wcs, header):
        """What is marked on the image the pane showed (that of ``view``) goes
        where it lies on the one drawn now, of ``shape``, ``wcs`` and ``header``.
        Once for a view; an image only passed through leaves it for the next."""
        self._passing_image = False
        if view is None or self._marks_carried is view:
            return
        onto = partial(marks_map, shape=shape, wcs=wcs, header=header)
        try:
            move = onto(view)
            if move is PASSING:
                self._passing_image = True
                return
            self._marks_carried = view
            self._move_marks(self.marks_asked() or move, view, onto)
        except ValueError as e:  # (an image without a time, say)
            logger.info("The regions and annotations stay at their pixels: %s", e)
        except Exception:
            logger.warning("Could not keep the regions and annotations on the sky", exc_info=True)
            self._marks_carried = view

    def _settle_marks(self, view):
        """A step through converted images ended on the file as it is (its
        conversion failed, or was cancelled): what was marked on the
        converted image before it goes where it lies on this one, the same
        part of the sky is shown, and the regions are measured."""
        ax = self._nav_axes()
        if ax is None or view is None:
            return
        shown = self._image_shown()
        self._marks_carried = self._unplaced = None
        own = view._replace(turned=False)
        if _is_known(own, *shown):
            self._carry_marks(own, *shown)
            limits = self._limits_kept(own, *shown)
            if limits is not None:
                self._set_view(ax, *limits)
        else:
            self._unplaced = self.imagename, view
        self.init_region_editor(ax)
        self.schedule_plot()

    def _move_marks(self, move, view=None, onto=None):
        """All that is marked goes where ``move`` (a marks_map; None: nowhere)
        puts it, turned and sized as the pixels under it are. What has no place
        there leaves the image. What was away already may be on this one: by
        ``onto``, which gives the marks_map from the image of any view to it, as
        ``move`` is that from the image of ``view``."""
        marks = self._all_marks()
        waiting = [mark for mark in marks if mark.away]
        lost = _go([mark for mark in marks if not mark.away], move)
        if lost:
            away = _away(view, onto)
            for mark in lost:
                mark.leave(away)
        back = those_back(waiting, onto)

        if move is not None or back:
            self.marks_moved += 1
        if lost or back:
            self.forget_annotation_history()
        elif move is not None:
            self.carry_annotation_history(move)
        chosen = self.selected_annotation
        if chosen is not None and chosen[1].get("away"):
            self.selected_annotation = None  # (Delete would take it, unseen)
        if self.solar_disk_center is not None and not self.solar_disk_auto_compute:
            # (placed by the user. It goes with the middle of the Sun, not with what is before that)
            if onto is not None and self.marks_asked() is None:
                move = onto(view._replace(still=False), on_surface=False)
            if move is None:
                return
            x, y = (float(value[0]) for value in move([self.solar_disk_center[0]], [self.solar_disk_center[1]]))
            if np.isfinite([x, y]).all():
                self.solar_disk_center = x, y


def _away(view, onto):
    """What something has with it that was marked on the image of ``view``, and
    is not on the one that ``onto`` is of."""
    behind = two_places(view.header, onto.keywords["header"] or {}) is not None
    return {"why": "behind the Sun on this image" if behind else "off the sky of this image", "image": _image_of(view)}


def those_back(waiting, onto):
    """The marks ``waiting`` go where they are on the image that ``onto`` is of,
    from those that had them. Returns those that are there."""
    if not waiting or onto is None or wcs_kind(onto.keywords["wcs"]) is None:
        return []  # (of one without coordinates nothing is known)
    back, moves = [], {}
    for mark in waiting:
        away = mark.away
        try:
            image = away["image"]
            if id(image) not in moves:
                moves[id(image)] = onto(_view_of(image))
            if moves[id(image)] is PASSING:
                continue
            mark.come_back()
            if _go([mark], moves[id(image)]):
                mark.leave({name: value for name, value in away.items() if name != "was"})
            else:
                back.append(mark)
        except (KeyError, TypeError, ValueError) as e:  # (it says no time, or a session has it wrong)
            logger.info("%s stays off the image: %s", mark.name, e)
    return back
