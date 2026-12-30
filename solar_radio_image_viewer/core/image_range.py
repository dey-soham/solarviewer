"""
The range an image is drawn in: its own, or one for all.

One setting says which, for stepping, playing, the page of all images and the
panes of a page alike, the switch "Same range for all images" (the pane's
``keep_range_switch``):

- off, each image has its own, by the rule chosen for it ("Full", "1–99%"...).
  The rule holds for the images stepped to; a range set by hand is that of the
  image on screen, of a movie begun there and of the small pictures of all.
- on, one range holds what that rule gives each of them, from the lowest end to
  the highest, but for broken images (light_curve.standing_out). A range set
  by hand is kept as it was set: so are the numbers of the image on screen once
  Enter is pressed in one of their fields, or with the link that comes under the
  switch (to 1.4 the switch kept them itself).

Which images that are ``OneRange`` knows: those the pane steps through, with
those of the panes that share its range and step with it; of panes that stand
side by side the images in them. Until all are read they are in the range that
the one on screen has by itself, so that nothing opens later, or otherwise,
than it would alone. They are read in the worker processes
(processing/small_pictures.py), a few at a time, as what the user does comes
first, and what is found from each is kept for every pane.
"""

import math
from collections import OrderedDict
from itertools import chain, islice
from typing import NamedTuple

import numpy as np
from PyQt5.QtCore import QObject, QSettings, QTimer, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QWidget

from ..dialogs.form import readable_number
from ..processing.pictures import Look
from ..processing.ranges import compute_range
from ..processing.series_pool import WORKERS
from ..processing.small_pictures import View, small_picture
from ..ui.busy import is_busy, is_free
from ..ui.controls import show_state
from ..ui.styles import SPACE_S
from ..ui.widgets import link_button
from ..utils.saved_settings import saved
from .light_curve import spread, standing_out
from .playback import pictures
from .presets import AUTO_RANGES

# The setting, and its first value (1.4 had it for what plays alone); and what the switch is called
SAME_RANGE = "timeline/one_range", False
SAME_RANGE_WORDS = "Same range for all images"
SAME_RANGE_TIP = (
    "One range for all of them, as you step, as they play and in All images: their brightness can be compared. "
    "Numbers that you set stay as they are, and so do those that stand there if you press Enter in Min or Max first"
)
RULES = tuple(AUTO_RANGES)  # what a range is found by from an image alone
WHOLE = View((1, 1), (-0.5, 0.5), (-0.5, 0.5), (1, 1), (), "")  # (of the values, not for a picture)
KEPT = 20_000  # images whose ends are kept, some 300 bytes each
AT_A_TIME = max(1, WORKERS // 2)  # images being read: the other processes are free for what the user does
SOON_MS, GIVE_WAY_MS = 50, 500
IN_A_ROW = 200  # images that are still to be read, behind which none is looked for that others have read
VANISHES = 50  # so many times the middle one of the peaks is the highest: what is no burst cannot be seen then


class Ends(NamedTuple):
    """What a range is found from, of one image."""

    kind: tuple  # (the Stokes product, the unit) of its values
    most: float  # the largest of them, of either sign
    peak: float
    by_rule: np.ndarray  # [rule of RULES, its lower and its upper end]


_ends = OrderedDict()  # (path, Reading, Look) -> its Ends, None for an image without a value


def read_as(pane):
    """How the images of ``pane`` are read for what is found from their values:
    the pictures.Reading, what of the Look changes them (as PlaybackMixin.look
    has it, also while a new image is not drawn yet), and the difference they
    are of."""
    made = Look()
    if pane.look_to_come() is None:
        radial = pane.radial_filter
        round_what = None if radial == "off" or pane.solar_disk_auto_compute else pane.solar_disk_center
        made = Look(radial=radial, centre=round_what, subtract=pane.background_subtracted)
    return pane.reading()._replace(sun=False, grid=""), made, pane.difference


def learn(job, picture):
    """Keep the ends that the SmallPicture of a ``job`` tells."""
    if job[2:5] in _ends or getattr(picture, "coming", False) or getattr(picture, "elsewhere", False):
        return
    sample, ends = getattr(picture, "sample", None), None
    if sample is not None and len(sample):
        least, most = float(sample[0]), float(sample[-1])
        by_rule = np.empty((len(RULES), 2))
        for at, rule in enumerate(RULES):
            if rule == "median_rms" and picture.noise:
                middle = float(np.median(sample))
                low, high = middle - 3 * picture.noise, middle + 3 * picture.noise
            else:
                low, high = compute_range(sample, rule)
            if rule in AUTO_RANGES:  # (within the image, as the window has it)
                low, high = max(low, least), min(high, most)
            by_rule[at] = (low, high) if high > low else (least, most)
        ends = Ends((picture.stokes, picture.unit), max(abs(least), abs(most)), most, by_rule)
    _ends[job[2:5]] = ends
    while len(_ends) > KEPT:
        _ends.popitem(last=False)


def ends_of(job):
    """The Ends of the image of a ``job``, None if it has none, or they are not
    known (see is_known)."""
    return _ends.get(job[2:5])


def is_known(job):
    return job[2:5] in _ends


def one_for_all(ends, rule, times=None):
    """The range by ``rule`` that holds images in the order of time, of which
    ``ends`` has the Ends (None: one that does not count): (low, high, the
    places of those that are broken and are left out), or None without any.
    ``times``: when each was taken, in seconds (None: not known)."""
    there = [place for place, one in enumerate(ends) if one is not None]
    if not there:
        return None
    most = np.array([ends[place].most for place in there])
    held = np.array([ends[place].by_rule[RULES.index(rule)] for place in there])
    when = None if times is None else np.array([times[place] for place in there], float)
    low, high, broken = holding_all(most, held, when)
    return low, high, tuple(there[place] for place in broken)


def holding_all(most, held, times=None):
    """The same of images that all count: ``most`` has the Ends.most of each,
    ``held`` the range that it has by itself [image, its lower and its upper end], and
    ``times`` when it was taken (NaN: not known)."""
    broken, whole = standing_out(most, np.ones(len(most), bool), times), np.ones(len(most), bool)
    whole[list(broken)] = False
    return (*around(held[whole]), broken)


def around(held):
    """The range that holds the ``held`` ones [image, its lower and its upper end]."""
    return float(held[:, 0].min()), float(held[:, 1].max())


class _Series:
    """The images ``steps`` of ``pane``, each read as the one on its screen."""

    def __init__(self, pane, steps, how):
        self.pane, self.steps, self.how = pane, steps, how
        self.times = [pane.timeline.time_of(step) for step in steps]
        self.jobs = [None] * len(steps)  # what reads each; None: it is not known yet what a difference is of
        self.missing = OrderedDict()  # those still to be read, spread over all of them first
        self.look_again()

    def look_again(self):
        """Which are to be read, as far as is known now."""
        for place in spread(len(self.steps)).tolist():
            if self.jobs[place] is None:
                job = self.jobs[place] = self._job(self.steps[place])
                if job is None or is_known(job):
                    continue
                read = pictures.get(job)
                if read is not None:  # (while nobody waited for it: it is not made, nor said to be there, again)
                    learn(job, read)
                if not is_known(job):
                    self.missing[job] = True

    @property
    def done(self):
        return not self.missing and None not in self.jobs

    def _job(self, step):
        pane, (reading, made, difference) = self.pane, self.how
        path, plane = (pane.source_path(), step) if isinstance(step, int) else (step, pane.plane)
        if difference is not None:
            if not pane._known_beside(path):
                return None
            reading = reading._replace(against=pane._against(path, plane, ahead=True))
        return small_picture.__module__, small_picture.__name__, path, reading._replace(plane=plane), made, WHOLE

    def ends(self):
        """The Ends of each, None of those that show something else than the pane does."""
        pane, found = self.pane, map(ends_of, self.jobs)
        key = pane.range_key()
        return [
            one if one is not None and (one.kind[0], pane.range_unit(one.kind[1])) == key else None for one in found
        ]


class OneRange(QObject):
    """One range for all the images of a pane. Of panes that share theirs the
    first on the page has it for them all."""

    changed = pyqtSignal()  # what is to be said of it (words)

    def __init__(self, pane):
        super().__init__(pane)
        self._pane = pane
        self._series = []  # the images it is of
        self._answers = {}  # rule -> (low, high, how many images, [the names of those left out as broken])
        self._given = None  # (rule, low, high): what they are in, till all are read
        self._closed = False
        self._show_soon = QTimer(self, singleShot=True, interval=SOON_MS)
        self._show_soon.timeout.connect(self._show)
        self._go_on = QTimer(self, singleShot=True, interval=GIVE_WAY_MS)
        self._go_on.timeout.connect(self._read)
        pictures.made.connect(self._made)
        pictures.cleared.connect(self._forget)
        pane.timeline.changed.connect(self.follow)

    def close(self):
        """The pane is closed: this is told again when its window is."""
        self._leave()
        if not self._closed:
            self._closed = True
            pictures.made.disconnect(self._made)
            pictures.cleared.disconnect(self._forget)

    # ------------------------------------------------------------ what it is of
    def _panes(self):
        """The panes in one range with this one, among them itself, in their order."""
        pane = self._pane
        page = pane.page
        if page is None or not getattr(pane, "linked", False) or not page.sync.on["range"]:
            return [pane]
        key = pane.range_key()
        return [one for one in page.panes if one is pane or one.linked and page.sync._takes_range(one, key)]

    def _side_by_side(self, panes):
        """Whether the ``panes`` stand for themselves: they do not go through
        their images together."""
        return len(panes) > 1 and not self._pane.page.sync.on["frames"]

    def _rule(self):
        """The rule that one range is found by, None where there is none: each
        image has its own, or the range is a given one."""
        pane = self._pane
        return pane.range_rule if self._holds_here() and pane.range_rule in RULES else None

    def _holds_here(self):
        """Whether what is on screen is drawn in a range that others have, too."""
        pane = self._pane
        if pane.current_image_data is None or not self._is_one_of_them():
            return False
        return pane.stretch_combo.currentText() != "zscale"  # (which finds one in each)

    def _is_one_of_them(self):
        """Whether one range is for all, and the pane shows what they do: no composite,
        nor an image that is shown itself among differences."""
        pane = self._pane
        return pane.range_locked and pane.painted_composite() is None and pane.look_to_come() is None

    def holds(self, path):
        """Whether the image ``path`` is one of those the range is of (of the
        folder, while it is not known yet which of its images go together)."""
        pane, timeline = self._pane, self._pane.timeline
        if timeline.along_planes:
            return path == pane.source_path()
        return timeline.place(path) >= 0 if timeline.steps else pane.place_in_list(path) >= 0

    def _take_images(self, panes):
        """Take the images the ``panes`` step through. Whether there are several,
        with those on their screens (not so while a folder is being listed), that
        can be read: those of a server are fetched one at a time, as one goes
        to them."""
        taken = []
        for pane in panes:
            timeline = pane.timeline
            here = pane.plane if timeline.along_planes else pane.source_path()
            if timeline.place(here) < 0 or timeline.on_server:
                return False
            taken.append((pane, timeline.steps, read_as(pane)))
        if sum(len(steps) for _pane, steps, _how in taken) < 2:
            return False
        before = [(series.pane, series.how) for series in self._series]
        others = before != [(pane, how) for pane, _steps, how in taken]
        if others or any(series.steps is not steps for series, (_pane, steps, _how) in zip(self._series, taken)):
            if others or not all(set(series.steps) & set(steps) for series, (_p, steps, _h) in zip(self._series, taken)):
                self._given = None  # (else images have come to these: they stay in the range they are in)
            self._series, self._answers = [_Series(*one) for one in taken], {}
        return True

    # ---------------------------------------------------------- what it is found as
    def of_all(self, rule):
        """The range by ``rule`` that is for all the images: (low, high, what
        is to be said of it), or None where each has its own."""
        pane, panes = self._pane, self._panes()
        if panes[0] is not pane:
            return panes[0].one_range.of_all(rule)
        if rule not in RULES or not self._is_one_of_them():
            return None
        if self._side_by_side(panes):
            return *_in_sight(panes, rule), f"of the {len(panes)} images side by side"
        if not self._take_images(panes):
            return None
        found = self._found(rule)
        if found is not None:
            low, high, count, _left_out = found
            self._given = rule, low, high
            return low, high, f"of all {count:,} images"
        if self._given is None or self._given[0] != rule:
            self._given = rule, *_in_sight(panes, rule)
        return *self._given[1:], ""

    def _found(self, rule):
        """(low, high, how many images it is of, the names of those left out),
        None while some are still to be read."""
        if rule not in self._answers:
            if not all(series.done for series in self._series):
                return None
            lows, highs, count, left_out = [], [], 0, []
            for series in self._series:
                ends = series.ends()
                found = one_for_all(ends, rule, series.times)
                if found is not None:
                    lows.append(found[0])
                    highs.append(found[1])
                    left_out += [series.pane.timeline.name_of(series.steps[place]) for place in found[2]]
                    count += len(ends) - ends.count(None)
            self._answers[rule] = (min(lows), max(highs), count, left_out) if lows else None
        return self._answers[rule]

    def words(self):
        """(What stands at the range while it is not of the image on screen
        alone, a tip that says more), "" for each where it is."""
        pane, panes = self._pane, self._panes()
        if panes[0] is not pane:
            return panes[0].one_range.words()
        if not self._holds_here() or len(panes) == 1 and len(pane.timeline.steps) < 2:
            return "", ""
        if self._rule() is None:
            return "One for all", "As it was set: it stays till another is chosen"
        if self._side_by_side(panes):
            return "One for all", f"It holds the {len(panes)} images side by side"
        if any(one.timeline.on_server for one in panes):
            return "One for all", "That of the image that was on screen: the others are on a server, to be fetched first"
        if not self._series:
            return "", ""
        found, count = self._found(pane.range_rule), sum(len(series.steps) for series in self._series)
        what = f"{pane.timeline.kind}s"
        if found is None:
            return f"Reading {count:,} {what}…", "Once their values are known all are in one range"
        tip = f"From the lowest value to the highest in all {found[2]:,} {what}"
        if pane.range_rule in AUTO_RANGES and pane.range_rule != "minmax":
            tip = f"It holds the range {AUTO_RANGES[pane.range_rule].name} of each of the {found[2]:,} {what}"
        if found[3]:
            names = ", ".join(found[3][:3]) + (" and others" if len(found[3]) > 3 else "")
            tip += f"\nLeft out, as {'it seems' if len(found[3]) == 1 else 'they seem'} broken: {names}"
        return f"One for all {found[2]:,} {what}", tip

    @property
    def quiet_vanishes(self):
        """Whether what is no burst cannot be seen in it as the pane draws it:
        the highest value of all is far over that of most images."""
        rule, drawn = self._rule(), getattr(self._pane, "_last_norm_params", None)
        of = self._panes()[0].one_range
        if rule is None or drawn is None or drawn[2] not in ("linear", "power") or drawn[3] < 1:
            return False
        if not of._series or not all(series.done for series in of._series):
            return False
        found = of._found(rule)
        peaks = [one.peak for series in of._series for one in series.ends() if one is not None]
        return found is not None and len(peaks) > 2 and found[1] > VANISHES * max(0.0, float(np.median(peaks)))

    # ------------------------------------------------------------ how it is found
    def follow(self):
        """The images, how they are read, or what their range is found by may be
        another: it is found again, and the image drawn in it."""
        panes = self._panes()
        if panes[0] is not self._pane:
            self._leave()
            panes[0].one_range.follow()
            return
        if self._rule() is None or self._side_by_side(panes) or not self._take_images(panes):
            self._leave()
        else:
            for series in self._series:
                series.look_again()
            if all(series.done for series in self._series):
                self._show_it_soon()
            elif not self._go_on.isActive():
                self._go_on.start(0)
        self._tell()

    def _tell(self):
        """What is to be said of it may be something else, in all the panes."""
        for pane in self._panes():
            pane.one_range.changed.emit()

    def _leave(self):
        """Nothing is wanted any more."""
        if not self._series:
            return
        self._go_on.stop()
        self._show_soon.stop()
        pictures.want(self, [])
        self._series, self._answers, self._given = [], {}, None

    def _read(self):
        """Have some of the images read that are still to be."""
        pane = self._pane
        player = pane.page.player
        if not pane.isVisible() or player.scrubbing or is_busy() or pane.overview_open():
            pictures.want(self, [])
            if pane.overview_open():  # (which reads them all itself)
                self._drop_known()
            self._go_on.start(GIVE_WAY_MS)
            return
        missing = chain.from_iterable(series.missing for series in self._series)
        pictures.want(self, list(islice(missing, 1 if player.playing else AT_A_TIME)))

    def _made(self, job):
        """The values of an image are there: of one of these, perhaps."""
        if job[1] != small_picture.__name__ or not any(job in series.missing for series in self._series):
            return
        learn(job, pictures.get(job))
        for series in self._series:
            series.missing.pop(job, None)
        self._go_on_or_show()

    def _drop_known(self):
        """The images whose values others have found are not to be read here. (They
        read them in the same order: of ten thousand most are not looked at.)"""
        known, in_a_row = [], 0
        for job in chain.from_iterable(series.missing for series in self._series):
            in_a_row = 0 if is_known(job) else in_a_row + 1
            if not in_a_row:
                known.append(job)
            elif in_a_row > IN_A_ROW:
                break
        for job in known:
            for series in self._series:
                series.missing.pop(job, None)
        if known:
            self._go_on_or_show()

    def _go_on_or_show(self):
        self._answers.clear()
        if all(series.done for series in self._series):
            pictures.want(self, [])
            self._show_it_soon()
            self._tell()
        else:
            self._read()

    def _forget(self, paths=None):
        """The files ``paths`` (None: any) may hold others than they did."""
        for known in [known for known in _ends if paths is None or known[0] in paths]:
            del _ends[known]
        if self._series:
            self._series = [_Series(series.pane, series.steps, series.how) for series in self._series]
            self._answers = {}
            self.follow()

    def _show_it_soon(self):
        if not self._show_soon.isActive():  # (the images of a movie follow one another faster)
            self._show_soon.start()

    def _show(self):
        """The image is drawn in the range of all, if it is not; once the user is
        in the middle of nothing."""
        pane, rule = self._pane, self._rule()
        player = pane.page.player
        if rule is None or self._side_by_side(self._panes()):
            return
        waits = player.scrubbing or player.going_over or (pane.passing is not None and not player.playing)
        if waits or not is_free() or pane.view_moves() or not pane.isVisible():
            self._show_soon.start(GIVE_WAY_MS)
            return
        if self.of_all(rule) is None:
            return
        low, high, _note = pane.range_by(rule)
        if not _alike((low, high), pane._last_norm_params[:2]):
            player.hold()
            pane.draw_by_rule(rule)
        self._tell()


def share_anew(page):
    """Others of the panes of ``page`` are in one range now, as one was linked, let
    go or closed: what it holds is found again, and said."""
    for pane in page.panes:
        pane.one_range.follow()


def _in_sight(panes, rule):
    """(low, high) of what ``rule`` gives the images that the ``panes`` show."""
    ends = []
    for pane in panes:
        low, high, _note = pane._range_found(rule)
        if rule in AUTO_RANGES and math.isfinite(low):
            data = pane.display_data()
            low, high = max(low, float(np.nanmin(data))), min(high, float(np.nanmax(data)))
        ends.append((low, high))
    known = [one for one in ends if all(map(math.isfinite, one))] or ends[:1]
    return min(low for low, _high in known), max(high for _low, high in known)


def _alike(one, other):
    """Whether two ranges are the same, as the boxes say them."""
    return [f"{end:.6g}" for end in one] == [f"{end:.6g}" for end in other]


class ImageRangeMixin:
    """The pane's side of it: the switch, and which range the next image has.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``choose_stretch``, ``cmap_combo``, ``_current_gamma``, ``current_image_data``, ``keep_range_switch``,
    ``_light_the_rule``, ``linked``, ``page``, ``plot_image``, ``range_locked``, ``range_rule``, ``range_words``,
    ``show_range``, ``show_range_preset``, ``_shown_display``, ``show_status_message``, ``source_folder``,
    ``stretch_combo``, ``take_range``, ``update_display``
    """

    # The rule the user chose for the range, which holds for the images stepped
    # to; None: each has the usual one of its kind (usual_range)
    range_chosen = None

    # What the range of the image on screen was of as the switch was turned on (_range_is_of), and its (low, high)
    _range_before = None

    def log_offer(self):
        """A row under the switch: a way to see the quiet images while they vanish in
        the range of all, and one to have the range that the image had by itself, as
        the switch was turned on, for all of them, as long as the one found for all is
        in its place."""
        self._log_offer = row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        self._vanish_label = why = QLabel("Quiet images vanish")
        why.setObjectName("Caption")
        why.setToolTip(f"The highest value of all is more than {VANISHES} times that of most images")
        self._log_link = link_button("Use the Log stretch", lambda: self.choose_stretch("log"))
        self._log_link.setToolTip(f"Quiet images vanish: {why.toolTip()[0].lower()}{why.toolTip()[1:]}")
        self._keep_link = link_button("", self._keep_range_before, flush=True)
        for widget in (why, self._log_link, self._keep_link):
            layout.addWidget(widget)
        layout.addStretch()
        row.hide()
        return row

    def _say_one_range(self):
        self._light_the_rule()
        vanish, before = self.one_range.quiet_vanishes, self._range_to_keep()
        if before is not None:
            low, high = before
            self._keep_link.setText(f"Keep {readable_number(low, 3)} to {readable_number(high, 3)}")
            self._keep_link.setToolTip(
                f"For all of them {self.range_words(low, high)}: "
                "the range of the image that was shown when the switch was turned on")
        self._keep_link.setVisible(before is not None)
        self._log_link.setVisible(vanish)
        self._vanish_label.setVisible(vanish and before is None)  # (there is no room for all three)
        self._log_offer.setVisible(vanish or before is not None)

    def _note_range(self, on):
        """One range is for all from now on, or none is: what the image has by itself."""
        shown = self._shown_display() if on and self.range_rule is not None else None
        self._range_before = shown and (self._range_is_of(shown), shown[1:])

    def _range_is_of(self, shown):
        """What the numbers of a range are of, that of the display ``shown`` (a
        _shown_display): the rule, the folder, the Stokes product and the unit."""
        return self.range_rule, self.source_folder(), shown[0]

    def _range_to_keep(self):
        """(low, high) that the image had before one range was for all, None once it
        has them again, or while they are of something else than what is shown: found
        by another rule, of another folder or Stokes product, or in another unit."""
        shown = self._shown_display()
        if self._range_before is None or shown is None or not self.range_locked:
            return None
        of, before = self._range_before
        return None if of != self._range_is_of(shown) or _alike(before, shown[1:]) else before

    def _keep_range_before(self):
        low, high = self._range_to_keep() or self._shown_display()[1:]
        self.show_range(low, high)
        self.show_range_preset(None, by_hand=True)
        self.update_display()
        self.one_range.follow()
        self.show_status_message(f"Range of all images: {self.range_words(low, high)}")

    def setup_one_range(self):
        """The switch is as the user left it, and does what it says from here on."""
        self.one_range = OneRange(self)
        self.one_range.changed.connect(self._say_one_range)
        show_state(self.keep_range_switch, saved(*SAME_RANGE))
        self.keep_range_switch.toggled.connect(self._same_range_turned)
        self.keep_range_switch.clicked.connect(self._on_range_switched)

    def _on_range_switched(self, on):
        """By the user, here or in the menu, while the switch may be out of sight."""
        _keep_setting(on)
        self.show_status_message("Range: one for all images" if on else "Range: each image its own")

    def set_same_range(self, on):
        """The user has the images in one range (``on``), or each in its own, from
        another place than the switch."""
        _keep_setting(on)
        self.keep_range_switch.setChecked(on)

    def _same_range_turned(self, on):
        page, panes = self.page, [self]
        if page is not None and getattr(self, "linked", False):
            page.sync.on["range"] = on
            panes = [pane for pane in page.panes if pane is self or pane.linked]
            for pane in panes:
                show_state(pane.keep_range_switch, on)
            page.refresh_sync()
        for pane in panes:
            pane._note_range(on)
            pane.one_range.follow()
            if not on or pane is self and pane.one_range._side_by_side(panes):
                pane.draw_by_rule(pane.range_rule)

    def take_range_switch(self):
        """The switch is as that of the panes this one shares a page with."""
        page = self.page
        if any(pane is not self and pane.linked for pane in page.panes):
            show_state(self.keep_range_switch, page.sync.on["range"])
        else:
            page.sync.on["range"] = self.range_locked

    def draw_by_rule(self, rule):
        """Draw the image in the range by ``rule``, its own or that of all, without
        a word; a range that no rule gave stays."""
        if rule is None or self.current_image_data is None:
            return
        low, high, _note = self.take_range(rule)
        self.plot_image(low, high, self.stretch_combo.currentText(), self.cmap_combo.currentText(), self._current_gamma())

    def display_to_hold(self, path):
        """The display (a _shown_display) that the image ``path`` has in common
        with the one shown, None if it has one of its own: where one range is
        for all, and it is one of them, or the range was set by hand."""
        if not self.range_locked or self.range_rule is not None and not self.one_range.holds(path):
            return None
        return self._shown_display()


def _keep_setting(on):
    QSettings("SolarViewer", "SolarViewer").setValue(SAME_RANGE[0], bool(on))
