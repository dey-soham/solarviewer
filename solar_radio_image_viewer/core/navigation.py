"""
From image to image of the folder: the buttons in the strip under the image
(ui/timeline.py), and those of the page Time (core/time_page.py).
"""

from PyQt5.QtWidgets import QLabel

from ..ui.widgets import link_button
from .planes import PlaneStepper
from .playback import APART


class NavigationMixin:
    """Builds the navigation of a pane, and sees to its buttons.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_on_first_file``, ``_on_last_file``, ``page``, ``step_by_button``, ``timeline``, ``toggle_overview``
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

    def _go_to_end(self, kind):
        """The first image on the strip, or the last (``kind``)."""
        if self.timeline.along_planes:
            self.page.player.go_to(self, self.timeline.steps[0 if kind == "first" else -1])
        else:
            getattr(self, f"_on_{kind}_file")()
