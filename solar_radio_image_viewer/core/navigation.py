"""
From image to image of the folder: the buttons in the strip under the image
(ui/timeline.py), and those of the page Time (core/time_page.py).
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QLabel

from ..ui.widgets import link_button
from .planes import PlaneStepper
from .playback import APART

STEP_KEYS = {Qt.Key_Left: "prev", Qt.Key_Right: "next"}
ALMOST = 0.005  # so much of the image may be out of sight, and all of it is still shown


class NavigationMixin:
    """Builds the navigation of a pane, and sees to its buttons.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``composite_field``, ``_nav_axes``, ``_on_first_file``, ``_on_last_file``, ``page``, ``step_by_button``,
    ``step_by_key``, ``timeline``, ``toggle_overview``, ``_view_target``, ``_whole_image``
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
        # (of a cube: its planes, beside the images)
        self.plane_stepper = PlaneStepper(self)
        strip.channel_slot.addWidget(self.plane_stepper)
        self._first_file_btn = self._time_link("First image", "first")
        self._last_file_btn = self._time_link("Last image", "last")
        for button in (self._first_file_btn, self._last_file_btn):
            button.setProperty(APART, True)  # (a step sees to a movie itself)
        # Which file of the list it is: not in sight, for the strip says it
        self._file_pos_label = QLabel("—/—", strip)
        self._file_pos_label.hide()

    def _time_link(self, name, kind):
        """The time of the first image, or of the last, which is a link to it."""
        button = link_button(name, lambda: self._go_to_end(kind), flush=True)
        button.setAccessibleName(name)
        return button

    def _step_on_strip(self, kind):
        """The image before ("prev") or after ("next") on the strip, or the
        plane of the cube, where those are on it."""
        self.step_by_button(kind, "plane" if self.timeline.along_planes else "file")

    def step_by_arrow(self, event):
        """Left and Right go to the image before and after on the strip, while
        all of the one on screen is in sight. Whether ``event`` is such a key: it
        moves the view when that is a part of the image, with Shift, or alone."""
        kind = STEP_KEYS.get(event.key())
        if kind is None or event.modifiers() & Qt.ShiftModifier or not self.timeline.wanted or not self._all_in_sight():
            return False
        self.step_by_key(kind, "plane" if self.timeline.along_planes else "file")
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
