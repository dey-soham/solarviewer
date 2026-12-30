"""
What is marked on a pane's image, and where that goes when another image takes
its place.

The regions, the shapes, texts and arrows, the lines of the Ruler, of the Profile
and of a time-distance map, and the Sun's disk where the user has put it are
placed in pixels of the image shown. When the pane shows another image, or its
own in other coordinates, each goes where it lies on that (processing/sky_view.py).
In Solar XY it goes straight from the image it was put on, however many steps ago
that was (``_Home``), and so does the zoom: round and round a series nothing adds up.
So it does past the images of another spacecraft: what is off the Sun's limb has no
one place on these.

What has no place there, as the far side of the Sun for another spacecraft, is
taken off the image, and has with it from then on where it was on the last image
that had it (``away``). It comes back on the first that has it again, unless the
user has deleted it, or put it elsewhere, meanwhile. The history of the
annotations and a session keep that with it.
"""

import copy
import logging
import math
import os
from functools import partial
from types import MappingProxyType
from typing import NamedTuple

import numpy as np

from ..processing.image_meta import header_of_record, header_time, utc_time
from ..processing.layer_geometry import two_places
from ..processing.sky_view import (
    OFF,
    KeptView,
    limits_for,
    marks_map,
    moved_boxes,
    place_of_shape,
    put_shape,
    same_pixels,
    sun_pixel,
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
    def place(self):
        """All of where it is, for ``put``."""
        return self.of.place

    def put(self, place):
        self.of.put(place)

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
    def place(self):
        return {name: self.of[name] for name in self.names if name in self.of}

    def put(self, place):
        for name in self.names:
            self.of.pop(name, None)
        self.of.update(place)

    @property
    def away(self):
        return self.of.get("away")

    def leave(self, away):
        self.of["away"] = {**away, "was": self.place}
        self.of.update((name, OFF) for name in self.places)

    def come_back(self):
        self.put(self.of.pop("away")["was"])


class _Shape(_Named):
    """The shape annotation ``of``."""

    names = "type", "center_x", "center_y", "width", "height", "angle", "was_square"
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
    def place(self):
        return self.of.points

    def put(self, place):
        self.of.points = place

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
class _Home(NamedTuple):
    """Where something was put by the user that steps have carried on since."""

    view: KeptView  # of the image it was put on
    place: object  # where on that
    here: object = None  # where that has put it on the image shown: if it is elsewhere, somebody moved it
    sun: object = None  # the pixel of the Sun's centre on that image, one in RA/Dec
    of: object = None  # what it is the home of (held: a region deleted meanwhile keeps its id to itself)


def _image_of(view):
    """What there is to know of the image of ``view`` (a KeptView) to have back
    from it what was marked there, as a session can keep it."""
    from ..coordinates.observer import telling

    header = {key: value for key, value in view.header.items() if key and isinstance(value, (str, int, float))}
    header["HISTORY"] = telling(view.header)  # (of what can be long, that by which the Sun is found in it)
    # (by these an earlier version tells a FITS file, of which it asks for more than a CASA image has)
    axes = {} if "NAXIS1" in header else {key: header.pop(key) for key in ("CTYPE1", "CTYPE2") if key in header}
    return {
        "pixels": list(view.shape), "frame": view.kind, "wcs": dict(view.wcs.to_header(relax=True)), "header": header,
        "axes": axes, "path": view.path, "along": bool(view.along),
    }


def _from_elsewhere(view, onto):
    """Whether the image of ``view`` was taken from another place in space than the
    one that ``onto`` is of (MarksMixin._move_marks)."""
    return two_places(view.header, onto.keywords["header"] or {}) is not None


def _view_of(image):
    """The KeptView of ``image``, what _image_of gave."""
    from astropy.wcs import WCS

    limits = (0.0, 1.0), (0.0, 1.0)
    return KeptView(
        tuple(image["pixels"]), *limits, False, image["frame"], WCS(image["wcs"], naxis=2),
        {**image["header"], **image.get("axes", {})}, another=True,
        path=image.get("path") or "", along=bool(image.get("along")),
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
    ``imagename``, ``marks_asked``, ``_nav_axes``,
    ``_profile_cut``, ``regions``, ``_ruler_ends``,
    ``chosen_annotations``, ``shape_annotations``, ``solar_disk_auto_compute``,
    ``solar_disk_center``, ``source_path``, ``text_annotations``, ``timeline``,
    ``_view_target``
    """

    marks_moved = 0  # how often: a region is the same one, in other pixels
    _marks_from = None  # the view of the image that a file just opened replaces
    _marks_carried = None  # the view they were carried on from last
    _homes = MappingProxyType({})  # id of what is marked -> its _Home, if that is another image
    # (The image shown, the view that its limits come from (zoom_left), these limits;
    # None: it is shown whole, for it has nothing of that)
    _zoomed = None
    _sky_left = None  # the view of the last image gone on from that has coordinates
    _unplaced = None  # (the image shown, the view of the one before it), where nobody knows what is where on it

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
        shape, along, limits = self.current_image_data.shape[:2], self.timeline.turns_along, self._view_target(ax)
        image, zoom, given = self._zoomed or (None, None, None)
        whole = [(-0.5, side - 0.5) for side in shape]
        if image != self.imagename or not np.allclose(given or whole, limits, rtol=0, atol=1e-3):
            zoom = None
        elif given and along and not zoom.along:
            zoom = None  # (on this one, and those it goes along with, what is in view has its place in the pixels)
        return KeptView(
            shape,
            *limits,
            turned,
            wcs_kind(wcs),
            wcs,
            self._sky_header(),
            turns=along,
            still=along,
            zoom=zoom,
            path="" if self.converted_to()[0] is not None else self.source_path() or "",
            along=along,
        )

    def _limits_kept(self, view, shape, wcs, header):
        """The limits that keep ``view``, of the image before, on the one shown now,
        of ``shape``, ``wcs`` and ``header``; None: all of it is shown. A zoom on what
        it has nothing of is kept for the next image that has it."""
        view = self._on_to(view)
        limits = limits_for(view, shape, wcs, header)
        zoom = zoom_left(view, limits, wcs)
        self._zoomed = zoom and (self.imagename, zoom, limits)
        return limits

    def view_to(self, path, turned=False):
        """The same for the image ``path``."""
        view = self._view_shown(turned)
        return view and self._on_to(view._replace(another=True), path)

    def _on_to(self, view, path=None):
        """``view``, of an image gone on from, as the image ``path`` goes on with it
        (None: the one shown now), by what is known by now of whether the two go
        along with the Sun's rotation."""
        path = self.source_path() or "" if path is None else path
        if view.zoom is not None:
            view = view._replace(zoom=self._on_to(view.zoom._replace(another=True, turned=view.turned), path))
        if not view.another:
            return view
        turns, still = self.timeline.go_on(view.path, path)
        return view._replace(turns=view.along or turns, still=still)

    def _view_left(self, path, turned=False):
        """What the pane goes on with to the image ``path``. One that has no
        coordinates lies as the image before it did, for all that is known: what is
        marked, and the view, stay at their pixels on it, and go on from there as
        from that one. So they do on one in RA/Dec without a time, where the Sun may
        be anywhere, if the next is converted. One of another size, or one without a
        time, or the like, that could not be converted as the others are, is shown
        whole, and all goes on from the image before it."""
        view, before = self.view_to(path, turned), self._sky_left
        if view is not None:
            self.timeline.leaves_it()
            undated = turned and view.kind == "radec" and utc_time(header_time(view.header)) is None
            if before is not None and (view.kind is None or undated and same_pixels(before, view)):
                limits = view.xlim, view.ylim
                if before.shape == view.shape and limits != (before.xlim, before.ylim):
                    before = before._replace(xlim=limits[0], ylim=limits[1], zoom=None)
                return before._replace(turned=turned)
            if turned and self._unplaced is not None and self._unplaced[0] == self.imagename:
                return self._unplaced[1]
            if undated:  # (by its place in the sky, then, as if it were taken when the next one is)
                view = view._replace(another=False)
        self._sky_left = view
        return view

    def _image_shown(self):
        """The shape, the 2D WCS and the header of the image shown."""
        return self.current_image_data.shape[:2], getattr(self._nav_axes(), "wcs", None), self._sky_header()

    def _sky_header(self):
        """The header of the image shown; of a CASA image what tells where the Sun is
        in it: when it was taken, and by which telescope."""
        header = getattr(self, "current_header", None) or {}
        if header.get("CTYPE1"):
            return dict(header)
        return header_of_record(getattr(self, "_cached_csys_record", None))

    # ------------------------------------------------------------ what is marked
    def region_from(self, pane, region):
        """The ``region`` of another ``pane`` as a step from its image to the one
        here would have it, a copy that may be away: where the two were taken from
        two places in space, or that image has no place for it. None for all others,
        which are at the same place of the sky (compare_sync.region_in)."""
        there, (shape, wcs, header) = copy.copy(region), self._image_shown()
        onto = partial(marks_map, shape=shape, wcs=wcs, header=header)
        if region.away:
            self._those_back([_Area(there)], onto)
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

    def has_marks(self):
        """Whether anything is marked on the image."""
        return bool(self._all_marks())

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
        Once for a view; the image of the view itself, drawn again while it is being
        converted, has it still. On one that could not be converted as that before it
        was, and says too little to place anything on it, it stays at its pixels, and
        goes on to the next from the image before."""
        if view is None or self._marks_carried is view:
            return
        # (that of a CASA image does not say how its pixels lie on the sky)
        if header.get("NAXIS1") and (tuple(shape), header) == (tuple(view.shape), view.header):
            return
        onto, before = partial(marks_map, shape=shape, wcs=wcs, header=header), self._on_to(view)
        self._marks_carried, self._unplaced = view, None
        if view.turned and wcs_kind(wcs) not in (None, view.kind) and not _is_known(before, shape, wcs, header):
            self._unplaced = self.imagename, view
            return
        try:
            self._move_marks(self.marks_asked() or onto(before), before, onto)
        except ValueError as e:  # (an image without a time, say)
            logger.info("The regions and annotations stay at their pixels: %s", e)
        except Exception:
            logger.warning("Could not keep the regions and annotations on the sky", exc_info=True)

    def _move_marks(self, move, view=None, onto=None):
        """All that is marked goes where ``move`` (a marks_map; None: nowhere)
        puts it, turned and sized as the pixels under it are. What has no place
        there leaves the image. What was away already may be on this one: by
        ``onto``, which gives the marks_map from the image of any view to it, as
        ``move`` is that from the image of ``view``."""
        marks = self._all_marks()
        waiting = [mark for mark in marks if mark.away]
        lost = self._go_from_home([mark for mark in marks if not mark.away], move, view, onto)
        back = self._those_back(waiting, onto)

        if move is not None or back:
            self.marks_moved += 1
        if lost or back:
            self.forget_annotation_history()
        elif move is not None:
            self.carry_annotation_history(move)
        # (of what is away Delete would take it, unseen)
        self.chosen_annotations = [one for one in self.chosen_annotations if not one[1].get("away")]
        if self.solar_disk_center is not None and not self.solar_disk_auto_compute:
            # (placed by the user. It goes with the middle of the Sun, not with what is before that)
            if onto is not None and self.marks_asked() is None:
                move = onto(view._replace(still=False), on_surface=False)
            if move is None:
                return
            x, y = (float(value[0]) for value in move([self.solar_disk_center[0]], [self.solar_disk_center[1]]))
            if np.isfinite([x, y]).all():
                self.solar_disk_center = x, y

    def _go_from_home(self, marks, move, view, onto):
        """The ``marks`` go to the image that ``onto`` is of, by ``move`` from that
        of ``view``, the one before. In Solar XY what was put on an image before that,
        and only steps have moved since, goes from there: from image to image a
        little would add up, round and round a series. (In RA/Dec the pixels stay
        the same, wherever the Sun is.) So it does in RA/Dec if only that of ``view`` was
        taken from another place in space: from there, what is off the limb would come
        back beside its place, or not at all. What has no place there leaves the image;
        returns that."""
        if move is None:
            if self._homes and view is not None and view.another and view.kind == "radec":
                # (it stays at its pixels: where the Sun is at others, it goes on from there)
                sun = _sun_on(onto)
                self._homes = {key: home for key, home in self._homes.items() if _is_beside(home.sun, sun)}
            return []
        homes, self._homes, lost, groups = self._homes, {}, [], {}
        step = view is not None and onto is not None and view.another and self.marks_asked() is None
        solar = step and view.kind == wcs_kind(onto.keywords["wcs"]) == "solar"
        views = {id(one): one for one in (view, *(home.view for home in homes.values()))}
        elsewhere = {key: step and _from_elsewhere(one, onto) for key, one in views.items()}
        for mark in marks:
            home = homes.get(id(mark.of)) if step else None
            if home is None or home.here != mark.place or not (solar or elsewhere[id(view)] and not elsewhere[id(home.view)]):
                home = _Home(view, mark.place)
            elif view.along and not home.view.along or view.turns and home.view.kind != "solar":
                home = _Home(view, mark.place)  # (it turns on with the Sun from there)
            groups.setdefault(id(home.view), []).append((mark, home))
        moves = {}  # (all are known before the first mark goes: one may not be)
        for key, ((_mark, home), *_others) in groups.items():
            first = home.view
            moves[key] = move if first is view else onto(self._on_to(first._replace(another=True, turned=view.turned)))
        sun = _sun_on(onto) if any(elsewhere[key] for key in groups) else None
        for key, group in groups.items():
            for mark, home in group:
                mark.put(home.place)
            gone = _go([mark for mark, _home in group], moves[key])
            away = _away(group[0][1].view, onto) if gone else None
            for mark in gone:
                mark.leave(away)
            if solar or elsewhere[key]:
                self._homes.update(
                    (id(mark.of), home._replace(here=mark.place, sun=sun, of=mark.of)) for mark, home in group if not mark.away
                )
            lost += gone
        return lost

    def homes_go_over(self):
        """Copies have taken the place of what was marked (an undo): each has the home of
        one that was where it is, and is gone."""
        homes, marks, left = dict(self._homes), self._all_marks(), {}
        there = {id(mark.of) for mark in marks}
        for key, home in homes.items():
            if key not in there:
                left.setdefault(repr(home.here), []).append(key)
        for mark in marks if left else ():
            if id(mark.of) not in homes and left.get(repr(mark.place)):
                homes[id(mark.of)] = homes.pop(left[repr(mark.place)].pop(0))._replace(of=mark.of)
        self._homes = homes

    def _those_back(self, waiting, onto):
        """The marks ``waiting`` go where they are on the image that ``onto`` is of,
        from those that had them. Returns those that are there."""
        if not waiting or onto is None or wcs_kind(onto.keywords["wcs"]) is None:
            return []  # (of one without coordinates nothing is known)
        back, moves, sun = [], {}, None
        for mark in waiting:
            away = mark.away
            try:
                image = away["image"]
                if id(image) not in moves:
                    view = _view_of(image)
                    kept = view.kind == wcs_kind(onto.keywords["wcs"]) == "solar" or _from_elsewhere(view, onto)
                    moves[id(image)] = view, onto(self._on_to(view)), kept
                view, move, kept = moves[id(image)]
                mark.come_back()
                home = _Home(view, mark.place)
                if _go([mark], move):
                    mark.leave({name: value for name, value in away.items() if name != "was"})
                    continue
                back.append(mark)
                if kept:
                    sun = sun or _sun_on(onto)
                    self._homes = {**self._homes, id(mark.of): home._replace(here=mark.place, sun=sun, of=mark.of)}
            except (KeyError, TypeError, ValueError) as e:  # (it says no time, or a session has it wrong)
                logger.info("%s stays off the image: %s", mark.name, e)
                if not mark.away:
                    mark.leave({name: value for name, value in away.items() if name != "was"})
        return back


def _sun_on(onto):
    """The pixel of the Sun's centre on the image that ``onto`` is of, if that is in RA/Dec; else None."""
    return sun_pixel(**onto.keywords) if wcs_kind(onto.keywords["wcs"]) == "radec" else None


def _is_beside(one, other):
    """Whether the pixel ``one`` is half a pixel from the ``other`` at most; None is one that nobody knows."""
    return one is not None and other is not None and math.dist(one, other) <= 0.5


def _away(view, onto):
    """What something has with it that was marked on the image of ``view``, and
    is not on the one that ``onto`` is of."""
    behind = _from_elsewhere(view, onto)
    return {"why": "behind the Sun on this image" if behind else "off the sky of this image", "image": _image_of(view)}
