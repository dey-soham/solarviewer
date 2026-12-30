"""
What can be done with the images selected on the page "All images"
(core/overview.py): the buttons at its foot, and the same as a menu.

What is made of them is in a range of their own, by the rule that holds
everywhere (core/image_range.py): one that has the range of each within it, but
for those that seem broken.
"""

import math
import os
from collections import Counter
from typing import NamedTuple

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QMenu, QPushButton

from ..processing.composite_sorting import THREE
from ..ui.errors import ITSELF_NEEDED
from ..ui.messages import toast
from ..ui.widgets import quiet_button
from .finding import only_these
from .unopened import MOST_IMAGES, Unopened, read_images


class Deed(NamedTuple):
    """Something that can be done with the images selected."""

    button: QPushButton
    tip: str
    why_not: object  # why it cannot be done with some, by their paths, "" if it can
    of: range  # so many are selected for it: with others it is not there


ONE, SEVERAL, ANY = range(1, 2), range(2, 1 << 40), range(1, 1 << 40)
UNLIKE = 2  # images whose ranges end so many times as high are not as bright as they look beside each other


class DeedsMixin:
    """The deeds of the page, and what they need.

    Mixed into :class:`Overview`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_as_table``, ``_compared_with``, ``_difference``, ``follow``, ``_frequencies``, ``grid``, ``_hide_bubble``,
    ``_known``, ``_numbers``, ``_one_range``, ``_open``, ``_pane``, ``_paths``, ``_range``, ``range_of``,
    ``_range_of_these``, ``selection``, ``_time_and_frequency``, ``why_none``
    """

    def _make_deeds(self):
        """What there is to do, each with its button."""
        def deed(text, does, of, tip, why_not=lambda _paths: ""):
            button = quiet_button(text, does)
            button.setFocusPolicy(Qt.TabFocus)  # (clicked, it leaves the keys to the pictures)
            return Deed(button, tip, why_not, of)

        self._deeds = [
            deed("Show it", self._show_it, ONE, "Put this image on the screen (Enter, or a double-click on it)"),
            deed("Side by side", self._compare, SEVERAL, "Show them beside one another in a new tab, as this picture "
                 "shows its image", self._why_not_compare),
            deed("Composite", self._make_composite, SEVERAL, "Show them in one picture, each in a colour of its own: "
                 "several frequencies, or three times", self._why_no_composite),
            deed("Save figure…", self._make_figure, ANY, "Make a figure of them for a paper or a slide, in the order "
                 "they are shown", self.why_no_figure),
            deed("Save video…", self._create_video, SEVERAL, "Make a video of them, in the order they were taken. In "
                 "the format “PNG frames” it is a picture file of each", self._why_no_video),
            deed("Step only through these", self._step_through, SEVERAL, "The strip, its keys and Play go through "
                 "these images alone, till you choose “All files”", self._why_not_step_through),
            deed("Copy names", self._copy_names, ANY, "Copy the names of their files, a line for each (Ctrl+C)"),
        ]
        return self._deeds

    def _show_deeds(self, paths):
        """Those there are for so many images; what cannot be done with these ones says why."""
        for button, tip, why_not, of in self._deeds:
            why = why_not(paths) if len(paths) in of else ""
            button.setEnabled(not why)
            button.setToolTip(why or tip)

    def _show_menu(self, place):
        """The same as a menu, at the mouse."""
        self._hide_bubble()
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        self._fill_menu(menu, [len(self.grid.selected) in deed.of for deed in self._deeds])
        menu.popup(place)

    def _fill_menu(self, menu, which):
        """Have those deeds in the ``menu`` for which ``which`` has True."""
        menu.clear()
        menu.setToolTipsVisible(True)
        for deed, there in zip(self._deeds, which):
            if there:
                action = menu.addAction(deed.button.text())
                action.setEnabled(deed.button.isEnabled())
                action.setToolTip(deed.button.toolTip())
                action.triggered.connect(deed.button.click)

    def _show_it(self):
        self._open(next(iter(self.grid.selected)))

    # ------------------------------------------------------------ one picture of them
    def _why_no_composite(self, paths):
        from ..processing.composite import MOST_COLOURS

        if self._pane.compared is not None:
            return ITSELF_NEEDED
        of_each = Counter(self._frequencies(paths))
        if len(of_each) == 1:
            return "At most three times can be told apart by colour" if len(paths) > THREE else ""
        if len(of_each) > MOST_COLOURS:
            return f"At most {MOST_COLOURS} frequencies can be told apart by colour"
        return "Select one time of each frequency" if len(paths) > len(of_each) else ""

    def _make_composite(self):
        """The images selected in one picture. The pane goes to one of them, if
        it does not show one: at its own frequency, and near in time."""
        pane, paths = self._pane, self.selection()
        pane.page.player.stop()
        if pane.source_path() not in paths:
            when, frequency = self._time_and_frequency(pane.source_path())

            def away(path):
                known = self._known.get(self._numbers[path])
                why_none = known.left_out if known is not None else self.why_none(self._numbers[path])
                its_time, its_frequency = self._time_and_frequency(path)
                apart = abs(its_time - when) if None not in (when, its_time) else math.inf
                # (one that cannot be shown is the last to go to)
                return bool(why_none), its_frequency != frequency, apart

            pane.close_overview(min(paths, key=away))
            pane.page.player.settle()
            if pane.source_path() not in paths:
                return  # (it was not opened, and the status bar says why)
        pane.composite_with(paths)

    # ------------------------------------------------------------ beside one another
    @staticmethod
    def _why_not_compare(paths):
        from .compare import MAX_PANES

        return f"A tab has room for {MAX_PANES} images" if len(paths) > MAX_PANES else ""

    def _as_set_now(self):
        """The pictures as the controls of the pane say by now. The click on a button here,
        or the key of a command, takes what is still being typed (core/keys_home), which is
        drawn a moment later, and only then seen here."""
        self._pane.window().finish_drawing(self._pane)
        self.follow()

    def _compare(self):
        self._as_set_now()
        paths = self.selection()
        ranges = self._ranges_among(paths) if self._one_range.isChecked() else {path: self.range_of(path) for path in paths}
        # (one that is not read yet opens in the range it has by itself, or in the one the user has set)
        unread = None if self._held is not None else (None, None)
        images = [(path, ranges.get(path) or unread) for path in paths]
        page = self._pane.window().open_side_by_side(self._pane, images, self._pane.range_rule)
        if page is not None and not self._one_range.isChecked() and self._look_alike(paths, ranges):
            self._say_own_ranges(page)

    def _look_alike(self, paths, ranges):
        """Whether images of one frequency and one kind are as bright as one another in their ``ranges``,
        path -> (low, high), where the highest value of one is several times that of another."""
        known = [self._known.get(self._numbers[path]) for path in paths]
        if None in known or None in ranges.values() or len({one.kind for one in known}) > 1:
            return False
        tops = [ranges[path][1] for path in paths]
        return len(set(self._frequencies(paths))) == 1 and max(tops) > UNLIKE * min(tops) > 0

    @staticmethod
    def _say_own_ranges(page):
        """A burst beside the quiet Sun is no brighter than that on the ``page``: say why, and offer
        the range for all."""
        pane = page.active_pane

        def one_for_all():
            if not page.closed and pane in page.panes:
                pane.keep_range_switch.setChecked(True)  # (of this page: the user's setting stays as it is)

        toast(pane, "Each image is drawn in its own range", link=("Same range for all", one_for_all), tone="info")

    def _ranges_among(self, paths):
        """path -> the (vmin, vmax) in which each of the images at ``paths`` is
        compared with the others of them: one that is found from them alone, as
        in the panes they come to, whatever their frequencies."""
        groups, ranges = {}, {}
        for path in paths:
            known = self._known.get(self._numbers[path])
            if known is not None and known.sample is not None:
                groups.setdefault(known.kind, {})[path] = known
        for alike in groups.values():
            its = self._range_of_these({self._numbers[path]: known for path, known in alike.items()})
            ranges.update(dict.fromkeys(alike, (its.low, its.high)))
        return ranges

    # ------------------------------------------------------------ files of them
    @staticmethod
    def why_no_figure(paths):
        return f"A figure has room for {MOST_IMAGES} images" if len(paths) > MOST_IMAGES else ""

    def _make_figure(self):
        self._pane.window().export_selection(self._pane)

    def read_selection(self):
        """The images selected, for a figure of them: ([an Unopened of each, in
        the colours it is to have], [the (row, column) of each] if they are in a
        table, [the Opened of each that cannot be shown]). The window waits for
        them; raises Cancelled."""
        self._as_set_now()
        pane, paths = self._pane, self.selection()
        opened = read_images(pane, [(path, self._to_compare_with(path)) for path in paths])
        there = [one for one in opened if not one.left_out]
        look, one_range = pane.look(pane._shown_display()), self._one_range.isChecked()
        groups = {}
        for one in there:
            groups.setdefault(one.values.kind if one_range else one.path, []).append(one)
        images = {}
        for alike in groups.values():
            values = {self._numbers[one.path]: one.values for one in alike}
            its = self._range_of_these(values) if one_range else self._range(list(values.values()))
            for one in alike:
                images[one.path] = Unopened(pane, one, look, its.norm, others=one_range)
        cells = [self.grid.cells.where(self._numbers[one.path]) for one in there] if self._as_table() else []
        return [images[one.path] for one in there], cells, [one for one in opened if one.left_out]

    def _to_compare_with(self, path):
        """The Against of an image for a difference, looked for if need be."""
        if self._difference is None:
            return None
        known, against = self._compared_with(path)
        return against if known else self._pane._against(path, self._pane.plane)

    @staticmethod
    def _why_no_video(paths):
        return "" if _in_one_folder(paths) else "The images of a video are in one folder: select those of one frequency"

    def _create_video(self):
        """(The window has one range for its frames, and finds it as here: it is
        told only of one that the user has set.)"""
        self._as_set_now()
        chosen, held = self.selection(), None
        if self._held is not None:
            ranges = {self.range_of(path) for path in chosen} - {None}
            held = ranges.pop() if len(ranges) == 1 else None
        self._pane.window().show_create_video_dialog(only=chosen, limits=held)

    @staticmethod
    def _why_not_step_through(paths):
        return "" if _in_one_folder(paths) else "One folder is stepped through: select images of one frequency"

    def _step_through(self):
        """The images selected are those of the folder from now on; the pane goes to
        the one of them nearest in time, if it shows another."""
        pane, paths = self._pane, self.selection()
        pane.page.player.stop()
        if pane.source_path() not in paths:
            when = self._time_and_frequency(pane.source_path())[0]

            def away(path):
                its_time = self._time_and_frequency(path)[0]
                return math.inf if None in (when, its_time) else abs(its_time - when)

            if not pane.go_to_file(min(paths, key=away)):
                return  # (the status bar says why)
        self.grid.select(())
        pane.set_file_filter(only_these([os.path.basename(path.rstrip("/")) for path in paths]))

    def _copy_names(self):
        """Copy the names of the images selected; with their folder, where they
        are of several."""
        paths = [path.rstrip("/") for path in self.selection()]
        if not paths:
            return
        apart = len({os.path.dirname(path) for path in paths}) > 1
        names = [os.path.join(os.path.basename(os.path.dirname(path)), os.path.basename(path)) for path in paths]
        QApplication.clipboard().setText("\n".join(names if apart else map(os.path.basename, paths)))
        toast(self._pane, f"Names of {len(paths):,} images copied" if len(paths) > 1 else "Name of the image copied")


def _in_one_folder(paths):
    """Whether these files are all in one folder. (Asked at each step of a drag over thousands.)"""
    folder = os.path.dirname(paths[0].rstrip("/")) + "/"
    return all(path.startswith(folder) and path.rfind("/", 0, -1) == len(folder) - 1 for path in paths)
