"""
From image to image of the folder: the buttons in the strip under the image
(ui/timeline.py), and those of the page Time (core/time_page.py).
"""

from PyQt5.QtCore import Qt

from ..ui.widgets import link_button
from .planes import PlaneStepper
from .playback import APART
from .spectrum import Channels, Frequencies

STEP_KEYS = {Qt.Key_Left: "prev", Qt.Key_Right: "next"}
FREQUENCY_KEYS = {Qt.Key_Up: 1, Qt.Key_Down: -1}
ALMOST = 0.005  # so much of the image may be out of sight, and all of it is still shown


class NavigationMixin:
    """Builds the navigation of a pane, and sees to its buttons. Across the strip
    are its ``frequencies`` and, of a cube, its ``channels`` (core/spectrum.py).

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``composite_field``, ``_nav_axes``, ``page``, ``step_by_button``, ``step_by_key``, ``step_when_ready``,
    ``timeline``, ``toggle_overview``, ``_view_target``, ``_whole_image``
    """

    def setup_navigation(self):
        """The buttons from image to image; their tooltips come with the file
        list (_update_nav_buttons)."""
        strip = self.timeline.strip
        self._prev_file_btn, self._next_file_btn = strip.previous_button, strip.next_button
        self._prev_file_btn.clicked.connect(lambda: self._step_on_strip("prev"))
        self._next_file_btn.clicked.connect(lambda: self._step_on_strip("next"))
        self._overview_btn = strip.all_button
        self._overview_btn.clicked.connect(self.toggle_overview)
        self.frequencies, self.channels, self._lists = Frequencies(self), Channels(self), {}
        strip.frequency_asked.connect(self.choose_frequency)
        # (of a cube: its channels, beside the images)
        self.plane_stepper = PlaneStepper(self)
        strip.channel_slot.addWidget(self.plane_stepper)
        self._first_file_btn = self._time_link("First image", "first")
        self._last_file_btn = self._time_link("Last image", "last")
        for button in (self._first_file_btn, self._last_file_btn):
            button.setProperty(APART, True)  # (a step sees to a movie itself)

    def _time_link(self, name, kind):
        """The time of the first image, or of the last, which is a link to it."""
        button = link_button(name, lambda: self._go_to_end(kind), flush=kind == "first")
        button.setAccessibleName(name)
        return button

    def choose_frequency(self):
        """The list of the frequencies, over that in the strip."""
        self._open_list(self.frequencies, self.timeline.strip.frequency_button)

    def choose_channel(self, button):
        """The list of the channels of a cube, over the ``button`` with the one
        shown."""
        self._open_list(self.channels, button)

    def _open_list(self, spectrum, button):
        from ..dialogs.frequency_list import FrequencyCard

        if spectrum not in self._lists:
            self._lists[spectrum] = FrequencyCard(self, spectrum)
        self._lists[spectrum].open_over(button)

    def _step_on_strip(self, kind, key=False):
        """To the image before ("prev") or after ("next") on the strip, by its button
        or a ``key``: the file, or the plane of a cube. Where that has channels at
        several times, those of one channel are on it."""
        line, player = self.timeline, self.page.player
        if line.along_planes and not line.has_all_planes:
            way = 1 if kind == "next" else -1
            if not key:
                player.step_along(self, way)
            elif not player.step_along(self, way, at_once=True):
                self.step_when_ready(lambda: player.step_along(self, way))
        else:
            step = self.step_by_key if key else self.step_by_button
            step(kind, "plane" if line.along_planes else "file")

    def step_by_arrow(self, event):
        """While all of the image on screen is in sight, Left and Right go to the one
        before and after on the strip, and Up and Down to that of the same time at the
        next higher and lower frequency. Whether ``event`` is such a key: it moves the
        view when that is a part of the image, with Shift, or where there is no other."""
        kind, way = STEP_KEYS.get(event.key()), FREQUENCY_KEYS.get(event.key())
        there = self.timeline.wanted if kind is not None else self.timeline.several_frequencies
        if not there or event.modifiers() & Qt.ShiftModifier or not self._all_in_sight():
            return False
        if kind is not None:
            self._step_on_strip(kind, key=True)
        else:
            self.step_when_ready(lambda: self.timeline.step_frequency(way))
        return True

    def _all_in_sight(self):
        """Whether the view is of the whole image, or will be when it rests."""
        ax = self._nav_axes()
        if ax is None:
            return False
        for (low, high), (first, last) in zip(self._view_target(ax), self.composite_field() or self._whole_image()):
            near = ALMOST * (last - first)
            if min(low, high) > first + near or max(low, high) < last - near:
                return False
        return True

    def _go_to_end(self, kind):
        """The first image on the strip, or the last (``kind``)."""
        if self.timeline.along_planes:
            self.page.player.go_to(self, self.timeline.steps[0 if kind == "first" else -1])
        else:
            getattr(self, f"_on_{kind}_file")()
