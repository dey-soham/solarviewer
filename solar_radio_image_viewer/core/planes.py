"""
Which plane of a cube a pane shows (processing/planes.py), and its control in
the strip under the image, which is there for cubes only.
"""

import os
from contextlib import contextmanager

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QHBoxLayout, QWidget

from ..processing.contour_layers import forget_loaded
from ..processing.image_parts import write_plane
from ..processing.planes import Planes
from ..processing.temp_files import session_folder
from ..tools.converted_view import CONVERTING, FAILED
from ..ui.background import Cancelled, run_in_background
from ..ui.busy import busy
from ..ui.errors import CUBE_NEEDED
from ..ui.timeline import Arrows, Words
from .session import pane_entry


def channel_words(axis, at):
    """What names a step ``at`` along an ``axis`` of a cube in the strip: ("102.30
    MHz", "channel 3 of 64"), or without values ("3 of 64", "channel")."""
    kind, value, place = axis.kind.lower(), axis.text(at), f"{at + 1:,} of {axis.size:,}"
    return (value, f"{kind} {place}") if value else (place, kind)


class PlaneStepper(QWidget):
    """The channel of a cube in the strip: the one shown, a press on which opens
    the list of them, and up and down to the next."""

    def __init__(self, pane):
        super().__init__()
        self._pane = pane
        self._text, self._arrows = Words("Channel"), Arrows()
        self._arrows.stepped.connect(lambda way: pane.channels.step(way))
        self._text.clicked.connect(self.ask)
        pane.timeline.changed.connect(self.renew)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._text)
        layout.addWidget(self._arrows)
        self.hide()

    def renew(self):
        """Say which channel is on screen. It is not there for an image that is no
        cube, nor where the strip itself goes through the channels."""
        (axis, at), line = self._pane.channels.on_screen(), self._pane.timeline
        there = axis is not None and not line.has_all_planes
        if there != self.isVisibleTo(line.strip):
            self.setVisible(there)
            line.strip.give_way()
        if not there:
            return
        self._text.set_words(*channel_words(axis, at))
        ends = [channel_words(axis, at) for at in (0, axis.size // 2, axis.size - 1)]
        self._text.keep_room(*(max(texts, key=len) for texts in zip(*ends)))
        name = " · ".join(filter(None, (f"{axis.kind} {at + 1:,} of {axis.size:,}", axis.text(at))))
        self._text.setToolTip(f"{name}\nGo to a {axis.kind.lower()}…")
        self._text.setAccessibleName(f"{name}: go to another")
        self._arrows.tell(self._pane.channels.current(), axis.size, *self._pane.channels.steps)
        line.strip.give_way()

    def ask(self):
        """Choose another from the list of them."""
        if self._pane.timeline.has_all_planes:
            self._pane.find_image()  # (the strip goes through them)
        else:
            self._pane.choose_channel(self._text)


class PlanesMixin:
    """The plane of a cube a pane shows: ``planes()`` lists them,
    ``show_plane`` shows one.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``channels``, ``compared``, ``contour_layers``, ``_conversion_failed``,
    ``converted_to``, ``_copy_in``, ``current_image_data``,
    ``difference_suffix``, ``difference_words``, ``display_to_hold``, ``_drop_copies``,
    ``end_passing``, ``image_file``, ``imagename``, ``_marks_carried``,
    ``on_visualization_changed``, ``page``, ``passing``, ``_prefetch_neighbour_files``,
    ``range_by_hand``, ``range_chosen``, ``range_locked``, ``range_rule``, ``show_own``, ``show_range``,
    ``show_range_preset``, ``show_status_message``, ``_shown_display``, ``shown_name``,
    ``source_path``, ``step_by_key``, ``_step_view``, ``_taken_range``, ``timeline``, ``usual_range``,
    ``_view_kind``, ``_view_shown``
    """

    plane = 0  # the number of the one shown, from 0
    _planes = Planes()  # those of the file opened
    # The one to be read, while that is another: (its number, of how many), and
    # the range it is to be shown in, if that is kept (the boxes round it)
    _plane_asked = _plane_range = None
    # The planes of the file read, and which was: a view converted to Solar XY
    # is a file of the one plane
    _plane_read = Planes(), 0
    plane_stepper = None

    def planes(self):
        """The planes of the image shown, a sequence of
        :class:`processing.planes.Plane` with each one's name, value,
        frequency and time: a single one of an image that is no cube."""
        return self._planes

    @property
    def plane_count(self):
        return len(self._planes)

    def plane_shown(self):
        """The Plane shown."""
        return self._planes[self.plane]

    def plane_on_screen(self):
        """The number of the plane on screen: that of a picture that passes
        before the pane's own image, while steps or a movie go on."""
        return self.plane if self.passing is None else self.passing.picture.plane

    def shown_title(self):
        """What the pane shows, for the heading of a window of it:
        "sun.fits, Channel 3 / 64 minus 13:25:00.3 UTC"."""
        image = ", ".join(filter(None, [self.shown_name(), self.plane_shown().name]))
        return f"{image} {self.difference_words()}".rstrip()

    def shown_suffix(self):
        """What the name of a file of what is shown gets after the image's
        own: "_channel3" of a cube, "_running_difference"."""
        plane = f"_{self._planes.kind.lower()}{self.plane + 1}" if self.plane_count > 1 else ""
        return plane + self.difference_suffix()

    @contextmanager
    def shown_as_file(self):
        """What the pane shows for what works on a file (imfit): the image's
        own, or one of the difference or of the plane shown, gone afterwards."""
        planes, plane = self._plane_read
        if len(planes) < 2 or self.compared is not None:
            with self.image_file() as path:
                yield path
            return
        with session_folder("export") as folder:
            path = os.path.join(folder, "plane.fits")
            run_in_background(self, f"Reading {planes[plane].name}…", write_plane, self.imagename, path, plane)
            yield path

    def _plane_to_read(self):
        """The number of the plane to be read, and of how many: an image with
        another number of planes shows its first."""
        return (self.plane, self.plane_count) if self._plane_asked is None else self._plane_asked

    def _note_planes(self, planes):
        """The file opened has these ``planes``; it is converted before the
        pane reads any of them."""
        plane, of = self._plane_to_read()
        self._planes = planes
        self._plane_asked = plane if of == len(planes) else 0, len(planes)

    def _take_plane(self, imagename, read):
        """``read``, an ImageRead of ``imagename``, is what the pane shows
        from now on."""
        own = self.source_path(imagename) == imagename
        plane = read.plane if own else self._plane_to_read()[0]
        if plane != self.plane:
            self.end_passing()  # (of another image are the numbers that waited until a movie stops)
            for layer in self.contour_layers:  # (those of the image itself are of its plane)
                if layer["source"] == "same":
                    forget_loaded(layer)
        self.plane = plane
        self._plane_read = read.planes, read.plane
        if own:
            self._planes = read.planes
        self.timeline.take_planes(read.signature if own else None)
        self.show_channel()

    def show_channel(self):
        """The strip and the page Time say which channel of a cube is on screen."""
        if self.plane_stepper is not None:
            self.plane_stepper.renew()
            self.channels.follow()

    def show_plane(self, index, display=None):
        """Show the plane of the image with the number ``index`` (from 0), as
        the image is looked at now: its view, marks and display stay, and the
        range is found anew, by the rule the one before was, unless ``display``
        (a _shown_display) is the one to keep, or one is for all
        (image_range.py). Returns whether it is shown: if it cannot be read, or
        the user cancels (None), the plane stays."""
        if self.current_image_data is None or not 0 <= index < self.plane_count:
            return False
        if index == self.plane and display in (None, self._shown_display()):
            return True
        rule, by_hand = before = self.range_rule, self.range_by_hand
        shown = display or self.display_to_hold(self.source_path())
        held = self._taken_range() or (shown and shown[1:])
        if held is not None:
            self.show_range(*held)
            if not self.range_locked:  # (one a movie was in, or a linked pane's, is not found by a rule)
                self.show_range_preset(None, by_hand)
        elif rule is None:
            self.show_range_preset(self.range_chosen or self.usual_range())
        self._plane_asked, self._plane_range = (index, self.plane_count), held
        try:
            done = self._show_plane_asked()
        finally:
            self._plane_asked = self._plane_range = None
        if done:
            self.show_status_message(self.plane_shown().label)
            QTimer.singleShot(0, self._prefetch_neighbour_files)
        else:
            self.show_range_preset(*before)
        return done

    def _show_plane_asked(self):
        """Read the plane asked for; what on_visualization_changed returns.
        In another sky frame than the file's, that is turned first: to where the
        Sun was at its own time, so that the view, and what is marked, go on to it
        as to another file."""
        view, before = self._view_kind(), self.imagename
        if self.converted_to()[0] is None:
            return self.on_visualization_changed()
        shown = self._view_shown(turned=True)
        with busy(CONVERTING[view[0]], self):
            self._step_view = shown and shown._replace(another=True)
            try:
                self.imagename = self._copy_in(view, self.source_path())
                done = self.on_visualization_changed()
            except Cancelled:
                self.show_status_message("Cancelled")
                done = None
            except Exception as e:
                self._conversion_failed(FAILED[view[0]], e, quiet=False)
                done = False
            finally:
                self._step_view = self._marks_carried = None
            if not done:
                self.imagename = before
            self._drop_copies(view)
        return done

    def go_to_plane(self, index):
        """The user goes to a plane of the image on screen: the panes that
        step with this one move as far through theirs."""
        passing = self.passing
        if self.page is not None and (self.page.player.playing or passing and passing.path != self.source_path()):
            self.page.player.hold()
        by = index - self.plane
        shown = self.show_plane(index)
        if shown and self.passing is not None:
            self.show_own()  # (it was the pane's own, behind the picture of another)
        if shown is not None and by and self.page is not None:
            self.page.sync.plane_stepped(self, by)
        return shown

    def step_plane(self, by):
        """Go ``by`` planes on (back if negative), as the keys , and . do."""
        planes, plane = self.planes(), self.plane_on_screen() + by
        if not 0 <= plane < len(planes):
            kind = planes.kind.lower()
            self.show_status_message(
                f"This is the {'last' if by > 0 else 'first'} {kind}" if len(planes) > 1 else CUBE_NEEDED
            )
            return False
        return self.go_to_plane(plane)

    def step_plane_by_key(self, by):
        """As the keys , and . step: not on and on after a held one is let
        go (see step_by_key)."""
        return self.step_by_key("next" if by > 0 else "prev", "plane")

    def _on_prev_plane(self):
        return self.step_plane(-1)

    def _on_next_plane(self):
        return self.step_plane(1)


# ------------------------------------------------------------- in a session
def _save_plane(pane, _files):
    return {"number": pane.plane_on_screen(), "of": pane.plane_count} if pane.plane_count > 1 else None


def _restore_plane(pane, saved, _files):
    pane._plane_asked = int(saved["number"]), int(saved["of"])


def _say_other_planes(pane, saved, files):
    """The file was written anew since the session was saved, with other
    planes: which of them is the one it had cannot be told."""
    now, before = pane.plane_count, int(saved["of"])
    if now != before:
        kind = f"{pane.planes().kind.lower()}{'' if now == 1 else 's'}"
        files.notes.append(f"{pane.shown_name()} has {now} {kind} now, not {before}: its first is shown.")


pane_entry("plane", _save_plane, _restore_plane, _say_other_planes)
