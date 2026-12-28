"""
The small pictures of the page "All images" (core/overview.py): how they are
made, and their colours.

They come from where a movie takes its own (``pictures`` in core/playback.py),
made in the worker processes; but without colours, as the values under their
pixels (processing/small_pictures.py). They get those here, so that another
colormap, stretch or range is there at once.
"""

import logging
import os
import time
from collections import OrderedDict
from itertools import islice
from typing import NamedTuple

import numpy as np
from PyQt5 import sip
from PyQt5.QtGui import QImage

from ..processing.differences import Against, Beside, NotAlike
from ..processing.image_meta import file_signature
from ..processing.pictures import Look
from ..processing.radial_filter import range_through
from ..processing.series_pool import series_pool
from ..processing.small_pictures import (
    SmallPicture,
    View,
    coloured,
    grid_of,
    norm_of,
    place_shown,
    small_picture,
    the_same_place,
)
from .image_range import RULES, VANISHES, around, ends_of, holding_all, is_known, learn
from .light_curve import spread, standing_out
from .playback import AT_ONCE, pictures

logger = logging.getLogger(__name__)

WANTED = 2 * AT_ONCE  # pictures that are asked for at a time: what is in sight can be another in a moment
RANGE_MS = 300  # how often the range of all is found again while images are read
TOLD = 0.02  # it changes by this part of itself at least, till all are read
KNOWN = 4000  # images whose values are kept in short, some 6 kB each
# Bytes: of the pictures kept, but for those in sight, and of those in their colours; what
# each takes beside its pixels: the values that a range is found from, and what holds it
PICTURES, PAINTED = 48 << 20, 24 << 20
IN_SHORT, HELD = 6500, 600
PAINT_S = 0.012  # so long pictures get their colours while the page is painted: the others follow
TOGETHER = 100  # pictures in one range that get theirs in one go
COME_MS = 50  # what comes within so long of a picture is painted together


class _Painted(NamedTuple):
    """A picture in its colours."""

    job: tuple  # what it was made with
    tint: object  # and what it was coloured by
    image: QImage


class _Range(NamedTuple):
    """What images are drawn in: a norm of Matplotlib, and the ends of the range it is made
    for, as the fields of the pane have them (the Log stretch begins over 0 whatever they say)."""

    norm: object
    low: float
    high: float


class _AllEnds:
    """The image_range.Ends of all the images by their numbers, in one array: those of ten
    thousand are gone through several times a second while they are read."""

    # ``kind`` stands for its Ends.kind: 0 while nothing is known of it, -1 if it has no value
    ROW = np.dtype([("kind", int), ("most", float), ("peak", float), ("by_rule", float, (len(RULES), 2))])

    def __init__(self):
        self.clear()

    def clear(self):
        self._rows, self._kinds = np.zeros(0, self.ROW), {}

    def __contains__(self, number):
        return number < len(self._rows) and self._rows["kind"][number] != 0

    def put(self, number, ends):
        self._have_room(number)
        if ends is None:
            self._rows["kind"][number] = -1
        else:
            kind = self._kinds.setdefault(ends.kind, len(self._kinds) + 1)
            self._rows[number] = kind, ends.most, ends.peak, ends.by_rule

    def of(self, numbers):
        """The rows of these."""
        numbers = np.asarray(numbers, int)
        self._have_room(int(numbers.max(initial=-1)))
        return self._rows[numbers]

    def stands_for(self, kind):
        """What stands for this Ends.kind in the rows."""
        return self._kinds.get(kind, len(self._kinds) + 1)

    def _have_room(self, number):
        if number >= len(self._rows):
            more = np.zeros(max(number + 1 - len(self._rows), len(self._rows)), self.ROW)
            self._rows = np.concatenate([self._rows, more])


class PicturesMixin:
    """Makes the pictures of the page, those in sight first.

    Mixed into :class:`Overview`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_as_table``, ``_colour_soon``, ``_come_soon``, ``grid``, ``_in_time``, ``_numbers``, ``_one_range``, ``_pane``,
    ``_paths``, ``_picture_size``, ``_placed``, ``_range_soon``, ``_seconds``, ``_settle``, ``_show_larger``,
    ``_table``, ``_tell_again``, ``_tell_ranges``, ``_tell_title``, ``_told``, ``_waits``
    """

    def _setup_pictures(self):
        # How they are made: the pictures.Reading, what of the Look changes the
        # values that are drawn, the differences.Difference they are of, and
        # the small_pictures.View
        self._reading = self._made_in = self._difference = self._view = None
        self._elsewhere = set()  # whose pixels are not those of the view (see _shares_pixels)
        self._sky_asked = None  # what the sky of the view was asked for
        self._beside = None  # the differences.Beside of the images in other folders
        self._jobs = {}  # number -> what makes its picture that way (for PictureStore)
        self._line = {}  # the numbers of those in sight that are still to be made, the most urgent first
        self._missing = self._line  # the same, while it is known that they are not there
        self._near = []  # those in sight and a view beside it, as many as are kept
        self._in_sight = 0  # how many are
        self._come = []  # those that came since the last of these were painted
        self._further, self._ahead = iter(()), {}  # those that come after them; number -> job of these that are asked for
        self._there = OrderedDict()  # the jobs whose pictures there are, the one used last at the end
        self._known = {}  # number -> its SmallPicture without the pixels
        self._ends = _AllEnds()  # what the range of all is found from
        self._to_know = []  # those to be read for that, in this order
        self._look = self._rule = self._held = self._in_one = None  # the colours (see _take_colours)
        self._ranges = {}  # what is drawn in one range -> its _Range
        self._broken = {}  # and the numbers of those that are left out of it
        self._outstanding = {}  # row of a table all of which are known -> ({its brightest}, those that seem broken)
        self._painted = OrderedDict()  # number -> its _Painted, the one used last at the end
        self._fresh = set()  # the numbers of those that are as they are to be
        self._late = {}  # and of those that are still to get their colours

    # ------------------------------------------------- how the pictures are made
    def follow(self):
        """The pane was drawn: the pictures are to show its images as it does
        now, the same part of the sky, and as large as they are asked for."""
        pane = self._pane
        if not self.isVisible() or pane.current_image_data is None or pane._nav_axes() is None:
            return
        look, reading = pane.look(pane._shown_display()), pane.reading()._replace(sun=False, grid="")
        made = Look(radial=look.radial, centre=look.centre if look.radial != "off" else None, subtract=look.subtract)
        if (reading, made, pane.difference) != (self._reading, self._made_in, self._difference):
            self._reading, self._made_in, self._difference = reading, made, pane.difference
            self._forget_values()
        self._follow_view()
        self.grid.set_size(self._picture_size())
        self._take_colours(look)
        self._want()

    def _forget_values(self):
        """The values are others now: the images are read another way, or are
        others under the same names."""
        self._forget_jobs()
        for of_images in (self._known, self._ends, self._ranges, self._broken, self._outstanding, self._painted):
            of_images.clear()
        self._find_all_ranges()
        self._want()
        self._tell_title()  # (of cubes it has the channel)
        self.grid.refresh()

    def _forget_jobs(self):
        """The pictures are made another way from now on."""
        self._jobs.clear()
        self._fresh.clear()
        self._missing = {}  # (the line stays till there is another: the headers wait for it)

    def _follow_view(self):
        """The pictures are of what the pane shows of its image, in the size
        asked for."""
        pane, ax = self._pane, self._pane._nav_axes()
        turned, ratio = pane.converted_to()[0] is not None, self.devicePixelRatioF()
        view = View(
            tuple(round(side * ratio) for side in self._picture_size()),
            tuple(map(float, ax.get_xlim())), tuple(map(float, ax.get_ylim())), tuple(pane.current_image_data.shape[:2]),
            () if turned else grid_of(pane._cached_fits_header, pane._cached_csys_record),
        )
        # (turned to another frame no two images have quite the same pixels,
        # and which part of the sky they show its place alone can say)
        if not turned and (self._view is None or view != self._view._replace(sky=None, frame=None)):
            self._take_view(view)
        if turned or self._elsewhere:
            self._seek_sky(view)

    def _take_view(self, view):
        old, self._view = self._view, view
        if old is not None and (old.grid, old.shape) != (view.grid, view.shape):
            self._elsewhere.clear()
        self._forget_jobs()

    def _seek_sky(self, view):
        """Have it found out, in one of the processes, where the pixels of the
        ``view`` are on the sky."""
        pane = self._pane
        asked = pane.imagename, view
        if asked == self._sky_asked:
            return
        self._sky_asked = asked
        future = series_pool.submit(
            place_shown.__module__, place_shown.__name__, pane.imagename, pane._cached_fits_header or {}, max(view.shape)
        )
        future.add_done_callback(lambda done: sip.isdeleted(self) or self._placed.emit(asked, done))

    def _take_sky(self, asked, done):
        if asked != self._sky_asked:
            return  # (another image is on the canvas, or another part of it)
        try:
            sky, frame = done.result()
        except Exception as e:  # (its process ended, say)
            logger.warning(f"The place of {asked[0]} on the sky was not found: {e}")
            sky, frame = "", None
        old, view = self._view, asked[1]._replace(sky=sky, frame=frame)
        turns = old is not None and old.frame and frame and self._goes_on(frame.path, old.frame.path)[0]
        if old is None or not _the_same(old, view, turns):
            self._take_view(view)
            self._want()
            self.grid.refresh()
            self._tell_again()

    def _shares_pixels(self, path):
        """What stands for an image in ``_elsewhere``: those of another folder
        have the same pixels, as a rule, of its own each may have others."""
        folder = os.path.dirname(path)
        return path if folder == os.path.dirname(self._pane.source_path()) else folder

    def _job(self, number):
        """What makes the picture of an image, None while it is not known yet:
        what a difference is of, or where the sky of the view is."""
        job = self._jobs.get(number)
        if job is None and self._view is not None:
            path, reading, view = self._paths[number], self._reading, self._view
            own, stands_for = self._pane.source_path(), self._shares_pixels(path)
            turns, still = self._goes_on(own, path)
            if view.grid and not still and stands_for not in self._elsewhere:
                if self._pane.timeline.points_elsewhere(own, path):
                    self._note_elsewhere(path)
            if still or view.grid and stands_for not in self._elsewhere:
                view = view._replace(sky=None, frame=None, still=still)
            elif view.sky is None:
                return None
            elif not turns:
                view = view._replace(frame=None)
            if self._difference is not None:
                known, against = self._compared_with(path)
                if not known:
                    return None
                reading = reading._replace(against=against)
            job = small_picture.__module__, small_picture.__name__, path, reading, self._made_in, view
            made = self._picture(job)
            if made is not None and made.elsewhere:  # (it came while none was asked for)
                self._note_elsewhere(path)
                return self._job(number)
            self._jobs[number] = job
        return job

    def _goes_on(self, path, other):
        """How what is seen of the image ``path`` goes on to the ``other``: (whether it
        turns on with the Sun, whether it stays at its pixels for that)."""
        if not self._view.grid:  # (as cut-outs do that are shown in their own coordinates)
            return False, False
        turns, still = self._pane.timeline.go_on(path, other)
        return turns, turns and still

    def _note_elsewhere(self, path):
        """An image has other pixels than the one on the canvas: which part of
        it the pane would show, the sky alone can say."""
        self._elsewhere.add(self._shares_pixels(path))
        if self._view.sky is None:
            self._seek_sky(self._view)

    def _lies_elsewhere(self, path):
        """The picture of an image came without pixels, as it has others than the one on
        the canvas: it is made anew once the sky of that is known, and those like it."""
        self._note_elsewhere(path)
        self._jobs = {n: other for n, other in self._jobs.items() if other[5].sky is not None}
        self._fresh.intersection_update(self._jobs)
        self._want()

    def _compared_with(self, path):
        """(whether it is known by now, the Against of an image, None for the
        image itself): as the pane compares those it steps through, and those
        of the other folders each with one of its own frequency."""
        pane = self._pane
        if pane.place_in_list(path) >= 0:
            known = pane._known_beside(path)
            return known, pane._against(path, pane.plane, ahead=True) if known else None
        if self._table is None:
            return False, None  # (one of the folder before, which goes in a moment)
        if self._beside is None:
            series = self._table.around.series
            self._beside = Beside([frame.path for frame in series.frames], series)
        other = none = ""
        try:
            other = self._beside.image_for(path, self._difference)
        except NotAlike as e:
            none = str(e)
        return True, Against(self._difference, other, none, file_signature(other) if other else None)

    # --------------------------------------------------- which are made, and when
    def _want(self):
        """Others are in sight, or they are to look otherwise: have those made
        that are missing, first those in sight, from the middle outwards, then
        those a view further, and those that the range of all is found from."""
        if self._view is None or not self.isVisible() or self._waits or self._settle.isActive():
            return  # (what is wanted is told once that is settled)
        near, missing = self.grid.in_sight().tolist(), self._missing
        self._in_sight = len(near)
        self._line = self._missing = {
            number: True
            for number in near
            if number not in self._fresh and (number in missing or not self._is_there(number))
        }
        self._near = self.grid.in_sight(around=1)[: self._room(len(near))].tolist()
        self._further, self._ahead = self._come_after(), {}
        if self._line:
            self._pane.timeline.give_way()
        self._go_on()

    def _go_on(self):
        """Have the next of them made."""
        jobs, there = [], []
        for number in self._line:
            job = self._job(number)
            if job is not None and self._have(job):  # (from before: what makes it was not known till now)
                there.append(number)
            elif job is not None:
                jobs.append(job)
                if len(jobs) == WANTED:
                    break
        for number in there:
            del self._line[number]
        if there:
            self.grid.refresh(*there)
        if not self._pane.page.player.playing:
            while len(jobs) + len(self._ahead) < WANTED:
                number = next(self._further, None)
                if number is None:
                    break
                job = self._job(number) if number not in self._line else None
                if job is not None and not self._have(job):
                    self._ahead[number] = job
            jobs += self._ahead.values()
        pictures.want(self, [*self._larger_wanted(), *jobs])

    def _come_after(self):
        """The numbers of those to be made after those in sight."""
        yield from self._near
        if self._one_range.isChecked() and self._held is None:
            for number in self._to_know:
                if number not in self._ends and not self._takes_ends(number):
                    yield number

    def _is_there(self, number):
        job = self._job(number)
        return job is not None and self._have(job)

    def _have(self, job):
        """Whether the picture of ``job`` is there: it was used just now, then."""
        picture = self._picture(job)
        if picture is None:
            self._there.pop(job, None)
            return False
        self._there[job] = True
        self._there.move_to_end(job)
        # (it can be one from before, when nothing is known of its image any more)
        self._learn(self._numbers[job[2]], picture)
        return True

    def _learn(self, number, picture):
        """Keep what the ``picture`` of an image tells, but for its pixels: the
        range of all is found from that."""
        if number in self._known or picture.coming or picture.elsewhere:
            return
        # (those in sight stay, of which there can be more: all of the folder are read for the range of all)
        too_many = len(self._known) - max(KNOWN, self._in_sight + KNOWN // 10)
        if too_many >= 0:
            near = set(self.grid.in_sight().tolist())
            gone = (old for old in list(self._known) if old not in near)
            for old in list(islice(gone, too_many + KNOWN // 20 + 1)):
                del self._known[old]
        self._known[number] = picture._replace(pixels=None)
        learn(self._jobs[number], picture)
        self._ends.put(number, ends_of(self._jobs[number]))
        if self.grid.sees(number) and picture.sample is not None and self._group(number, picture) not in self._ranges:
            self._find_ranges()  # (the first of its kind is there: it is not to wait)
        elif not self._range_soon.isActive():
            self._range_soon.start()

    def _takes_ends(self, number):
        """Whether what the range of all is found from is known of an image, from
        when it was read before, or for the pane."""
        job = self._job(number)
        if job is None or not is_known(job):
            return False
        self._ends.put(number, ends_of(job))
        if not self._range_soon.isActive():
            self._range_soon.start()
        return True

    def _room(self, near):
        """How many pictures are kept, so many being in sight."""
        width, height = self._view.size
        return max(near, PICTURES // (2 * width * height + IN_SHORT))

    def _made(self, job):
        """A picture is there: one of ours, perhaps."""
        if job[1] != small_picture.__name__:
            return
        number = self._numbers.get(job[2])
        if number is not None and self._show_larger(number, job):
            return
        if number is None or job != self._jobs.get(number):
            return
        picture = self._picture(job)
        if picture is None:
            return
        if picture.elsewhere:
            self._lies_elsewhere(job[2])
            return
        self._have(job)
        in_line = self._line.pop(number, False)
        self._ahead.pop(number, None)
        if not self.isVisible():
            return
        if in_line or self.grid.sees(number):
            self._come.append(number)
            if not self._come_soon.isActive():
                self._show_come()
        if number == self._told:
            self._tell_again()
        self._go_on()
        self._make_room()

    def _show_come(self):
        """Those that came are painted: the first at once, and what comes right after it
        together, as tiny ones get their colours in a thirtieth of the time then."""
        if self._come:
            self.grid.refresh(*self._come)
            self._come.clear()
            self._come_soon.start()

    def _make_room(self):
        """The values were what most of them were read for: those used longest ago go."""
        too_many = len(self._there) - self._room(len(self._line))
        if too_many > AT_ONCE:  # (some at a time: those that would be made again are passed over)
            near = set(self._near)
            gone = (job for job in list(self._there) if self._numbers.get(job[2], -1) not in near)
            for job in list(islice(gone, too_many)):
                del self._there[job]
                pictures.forget(job)

    @staticmethod
    def _picture(job):
        """The SmallPicture of a job, None while it is not there."""
        picture = pictures.get(job)
        if picture is None or isinstance(picture, SmallPicture):
            return picture
        return SmallPicture(job[2], error=picture.error)  # (its process ended, say)

    # ------------------------------------------------------------- their colours
    def _take_colours(self, look):
        """The colours are those of the ``look`` of the pane. The range is found
        as its own was, for each or for all of them; or it is its own, if it was
        set by hand, which is to be seen in what is on screen."""
        pane, one, rule = self._pane, self._one_range.isChecked(), self._pane.range_rule
        given = pane.range_by_hand or one and rule is None
        # (the image shown can be one there is no difference of, in a look of its own)
        held = pane._shown_display() if given and pane.look_to_come() is None else None
        if rule is None and (look.radial != "off" or look.subtract):
            rule = range_through(look.radial)
            if isinstance(rule, tuple):
                rule = pane.about_the_middle(*rule)
        elif rule is None:
            rule = pane.look(None).range
        colours = Look(look.cmap, look.stretch, look.gamma, paper=look.paper)
        if (colours, rule, held, one) != (self._look, self._rule, self._held, self._in_one):
            self._look, self._rule, self._held, self._in_one = colours, rule, held, one
            self._colour_anew()
            self._find_ranges()
            self._tell_ranges()
            self.grid.refresh()
            self._tell_again()

    def _colour_anew(self):
        self._ranges.clear()
        self._fresh.clear()

    def _group(self, number, picture):
        """What an image is drawn in one range with: those like it, and in a
        table those of its frequency."""
        return picture.kind, self.grid.cells.where(number)[0] if self._as_table() else 0

    def _find_all_ranges(self):
        """Have the ranges found anew: images all over the list are read first."""
        numbers = self.grid.cells.numbers
        self._to_know = numbers[spread(len(numbers))].tolist() if len(numbers) else []
        self._find_ranges()

    def _all_known(self):
        """Whether what the ranges are found from is known of all the images."""
        return bool(self._ends.of(self._to_know)["kind"].all())

    def _find_ranges(self):
        """The range of each group, from all its images whose values are known.
        While images are read it moves only if it is another one."""
        self._range_soon.stop()
        if self._look is None:
            return
        if not self._one_range.isChecked():
            self._tell_ranges()
            return
        groups = {}
        for number, picture in self._known.items():
            if picture.sample is not None and self.grid.cells.holds(number):
                groups.setdefault(self._group(number, picture), []).append(picture)
        done, renewed = self._all_known(), set()
        for group, found in groups.items():
            now, before = self._range(found, self._range_of_all(group)), self._ranges.get(group)
            if before is None or _moved(before, now) > (0 if done else TOLD):
                self._ranges[group] = now
                renewed.add(group[1])
        if renewed:
            # (of a table with thousands in sight those of a frequency alone get other colours)
            for row in renewed:
                self._fresh.difference_update(self._in_time[row].tolist())
            self.grid.refresh_rows(renewed) if self._as_table() else self.grid.refresh()
            self._tell_again()
        self._tell_ranges()

    def _of_group(self, group):
        """The images of a ``group`` that are known, in the order of time, and what is known of each."""
        kind, row = group
        its = self._ends.of(self._in_time[row])
        alike = its["kind"] == self._ends.stands_for(kind[:2])
        return self._in_time[row][alike], its[alike]

    def _range_of_all(self, group):
        """The (low, high) that is for all of a ``group``, or what gives it."""
        if self._rule not in RULES:
            return self._rule
        numbers, its = self._of_group(group)
        if not len(its):  # (every pixel of them is blank)
            self._broken[group] = set()
            return self._rule
        held = its["by_rule"][:, RULES.index(self._rule)]
        low, high, broken = holding_all(its["most"], held, self._seconds[numbers])
        self._broken[group] = set(numbers[list(broken)].tolist())
        return self._pane.about_the_middle(low, high)

    def _quiet_vanishes(self):
        """Whether what is no burst cannot be seen in the range of all: as
        image_range.OneRange has it for the images on the strip."""
        if self._look is None or self._look.stretch not in ("linear", "power") or self._look.gamma < 1:
            return False
        if not self._one_range.isChecked() or self._held is not None:
            return False
        for group, its in self._ranges.items():
            peaks = self._of_group(group)[1]["peak"]
            if len(peaks) > 2 and its.high > VANISHES * max(0.0, float(np.median(peaks))):
                return True
        return False

    def _seem_broken(self, numbers):
        """Those of ``numbers`` whose peak is far over those of the images before and
        after them (light_curve.standing_out), as far as these are known."""
        found = set().union(*self._broken.values()) if self._one_range.isChecked() else set()
        found |= self.grid.marks.apart  # (the curve of the strip can know more of them)
        for row in {self.grid.cells.where(number)[0] for number in numbers} if self._as_table() else (0,):
            these = self._in_time[row]
            its = self._ends.of(these)
            most = np.where(its["kind"] > 0, its["most"], np.nan)
            broken = standing_out(most, its["kind"] != 0, self._seconds[these])
            found.update(these[list(broken)].tolist())
        return found.intersection(numbers)

    def _range(self, found, rule=None):
        """The _Range of the images ``found`` together, by the ``rule``, or that of each."""
        first, rule, look = found[0], rule or self._rule, self._look
        if self._held is not None and self._held[0] == (first.stokes, self._pane.range_unit(first.unit)):
            rule = self._held[1:]
        norm = norm_of(found, look, rule)
        plain = look.stretch == "log" and first.compared is None
        ends = norm_of(found, look._replace(stretch="linear"), rule) if plain else norm
        return _Range(norm, float(ends.vmin), float(ends.vmax))

    def _range_of_these(self, found):
        """The _Range for some of the images alone, wherever they come to: ``found`` has
        number -> its SmallPicture, all of one kind. What rule 10.2 says of all: one range that
        holds each, broken ones left out."""
        broken = self._seem_broken(found)
        whole = [number for number in found if number not in broken] or list(found)
        rule, its = self._rule, self._ends.of(whole)
        if rule in RULES and (its["kind"] > 0).all():
            rule = self._pane.about_the_middle(*around(its["by_rule"][:, RULES.index(rule)]))
        return self._range([found[number] for number in whole], rule)

    def range_of(self, path):
        """The (vmin, vmax) an image is drawn in here, None if that is not
        known."""
        number = self._numbers.get(path, -1)
        known = self._known.get(number)
        if known is None or known.sample is None or self._look is None or not self.grid.cells.holds(number):
            return None
        its = self._ranges.get(self._group(number, known)) if self._one_range.isChecked() else self._range([known])
        return its and (its.low, its.high)

    # ------------------------------------------------------- what the grid paints
    def pictures(self, numbers):
        """(For the grid.) What each of them looks like. Where many get other colours
        at once the last of them stay as they were for a moment."""
        until, found = time.perf_counter() + PAINT_S, []
        self._colour_alike(numbers, until)
        for number in numbers:
            if number in self._fresh:
                found.append(self._painted[number].image)
            elif number in self._missing:
                found.append(self._as_before(number))
            elif time.perf_counter() < until:
                found.append(self.picture(number))
            else:
                self._late[number] = True
                found.append(self._as_before(number))
        if self._late and not self._colour_soon.isActive():
            self._colour_soon.start()
        return found

    def _colour_on(self):
        """The next of those that are late get their colours, and the page time for
        what the user does."""
        until, near = time.perf_counter() + PAINT_S, set(self.grid.in_sight().tolist())
        late = [number for number in self._late if number in near]
        self._late.clear()
        self._colour_alike(late, until)
        for number in late:
            if number not in self._fresh:
                if time.perf_counter() < until:
                    self.picture(number)
                else:
                    self._late[number] = True
        done = [number for number in late if number not in self._late]
        if done:
            self.grid.refresh(*done)
        if self._late:
            self._colour_soon.start()

    def _colour_alike(self, numbers, until):
        """Those of ``numbers`` that are drawn in one range get their colours together, as
        long as there is time: of the tiny ones of a table each by itself takes thirty times
        as long."""
        if not self._one_range.isChecked():
            return
        alike = {}
        for number in numbers:
            job = self._job(number) if number not in self._fresh and number not in self._missing else None
            made = self._picture(job) if job is not None else None
            if made is not None and not made.left_out:
                its = self._ranges.get(self._group(number, made))
                alike.setdefault((its, made.pixels.shape), []).append((number, job, made))
        for (its, (height, _width)), those in alike.items():
            for start in range(0, len(those) if its is not None else 0, TOGETHER):
                if time.perf_counter() > until:
                    return
                some = those[start : start + TOGETHER]
                pixels = self._pixels(_Together(np.concatenate([made.values for _number, _job, made in some])), its.norm)
                for at, (number, job, _made) in enumerate(some):
                    self._keep(number, _Painted(job, its, _image(pixels[at * height : (at + 1) * height])))

    def picture(self, number):
        """The picture in its colours, None while it is not there, or why there
        is none."""
        if number in self._fresh:
            return self._painted[number].image
        job = self._job(number)
        made = self._picture(job) if job is not None else None
        if made is None:  # one of another size stands in for it
            return self._as_before(number)
        if made.left_out:
            why = "Being written" if made.coming else "Cannot be shown" if made.error else ""
            return why or ("No difference" if made.refused else "Blank")
        one, painted = self._one_range.isChecked(), self._painted.get(number)
        tint = self._ranges.get(self._group(number, made)) if one else (self._look, self._rule, self._held)
        if tint is None:
            return None  # (its range is found in a moment)
        if painted is None or painted.tint is not tint and painted.tint != tint or painted.job != job:
            painted = _Painted(job, tint, self._coloured(made, (tint if one else self._range([made])).norm))
        self._keep(number, painted)
        return painted.image

    def _as_before(self, number):
        """The picture as it was, in another size or other colours, if it is of the same."""
        painted = self._painted.get(number)
        job = self._job(number) if painted else None
        return painted.image if job and _alike(job, painted.job) else None

    def _coloured(self, made, norm):
        """The QImage of a picture."""
        return _image(self._pixels(made, norm))

    def _pixels(self, made, norm):
        """Its colours; beside its image is the paper of the plot."""
        pixels = coloured(made, norm, self._look.cmap)
        beside = pixels[..., 3] == 0
        if beside.any():
            pixels[beside] = np.round(np.multiply(self._look.paper[1], 255))
        return np.ascontiguousarray(pixels)

    def _keep(self, number, painted):
        """Keep a picture in its colours, and of those out of sight as many as
        there is room for."""
        self._painted[number] = painted
        self._painted.move_to_end(number)
        self._fresh.add(number)
        too_many = len(self._painted) - PAINTED // (painted.image.sizeInBytes() + HELD)
        if too_many > AT_ONCE:
            for old in list(islice(self._painted, too_many)):
                if not self.grid.sees(old):
                    del self._painted[old]
                    self._fresh.discard(old)

    def why_none(self, number):
        """Why there is no picture of an image, "" if there is one or it is on
        its way."""
        job = self._job(number)
        made = self._picture(job) if job is not None else None
        why = made.left_out if made is not None else ""
        return f"{os.path.basename(self._paths[number].rstrip('/'))}: {why}" if why else ""


class _Together(NamedTuple):
    """Several pictures, one under the other, to get their colours together."""

    values: np.ndarray


def _image(pixels):
    """The QImage of ``pixels`` [row, column, RGBA]."""
    height, width = pixels.shape[:2]
    return QImage(pixels.data, width, height, 4 * width, QImage.Format_RGBA8888).convertToFormat(QImage.Format_RGB32)


def _alike(job, other):
    """Whether two jobs make the same picture, but for its size."""
    return job is other or job[2:5] == other[2:5] and job[5]._replace(size=None) == other[5]._replace(size=None)


def _moved(before, now):
    """How far a _Range is from another, as a part of it."""
    span = max(before.high - before.low, now.high - now.low) or 1.0
    return max(abs(before.low - now.low), abs(before.high - now.high)) / span


def _the_same(old, new, turns):
    """Whether two views (small_pictures.View) give the same pictures: an image
    a step on in the series is not of quite the same sky, nor, turned to
    another frame, of the same size. ``turns``: from one to the other what is seen
    turns on with the Sun."""
    if old.size != new.size or old.grid != new.grid or not (old.sky and new.sky):
        return old._replace(frame=None) == new._replace(frame=None)
    return the_same_place(old, new if turns else new._replace(frame=None))
