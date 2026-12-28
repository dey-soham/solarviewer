"""
The switch of the solar disk, which says whether the Sun's edge is on the
picture. A composite whose images do not show the Sun has that edge itself, a
thin white line (processing/composite_look.py), where neither the disk nor the
solar grid draws it: the switch is on for it too, and takes it away as it takes
the disk. What is about the disk itself, with a look of its own, goes by
``disk_is_drawn`` and ``set_disk``: its card, the other panes of a page, a
session, a file.
"""


class DiskSwitchMixin:
    """Mixed into the image tab and the window Save video, which have:

    ``disk_switch``, the switch, whose changes come to ``on_disk_switched``;
    ``composite_needs_edge()``, whether what is shown is a composite whose images do
    not show the Sun; ``grid_has_edge()``, whether the solar grid draws it;
    ``draw_disk()``, which draws the picture again.
    """

    edge_on_composites = True  # whether they have it: not once it was switched off
    _edge_was_off = False  # it was that, and not the disk, that was switched off
    _switch_is_for_edge = False  # it is on, and there is no disk
    _setting_disk = False  # it is not the user who has the switch

    def disk_is_drawn(self):
        """Whether the solar disk is, in the look that its card gives it."""
        return self.disk_switch.isChecked() and not self._switch_is_for_edge

    def edge_is_wanted(self):
        """Whether a composite that needs it draws the Sun's edge itself."""
        return self.edge_on_composites and not self.disk_is_drawn() and not self.grid_has_edge()

    def set_disk(self, on):
        """The solar disk is drawn or not, with the next drawing (which is not
        asked for here)."""
        if on != self.disk_is_drawn():
            self._set_switch(on, for_edge=False)

    def set_edge_on_composites(self, on):
        """Composites have the Sun's edge or not, as it was when they were kept."""
        self.edge_on_composites, self._edge_was_off = on, not on

    def say_edge(self, drawn):
        """The picture has the Sun's edge ``drawn`` by a composite, or not (any
        more): the switch says so."""
        if drawn != self._switch_is_for_edge:
            self._set_switch(drawn, for_edge=drawn)

    def _set_switch(self, on, for_edge):
        self._switch_is_for_edge, self._setting_disk = for_edge, True
        try:
            self.disk_switch.setChecked(on)
        finally:
            self._setting_disk = False

    def on_disk_switched(self, *_):
        """The user has used the switch. Off, neither is left on a composite; on
        again, what was there comes back."""
        if self._setting_disk:
            return
        on, was_edge = self.disk_switch.isChecked(), self._switch_is_for_edge
        if self.composite_needs_edge() and not self.grid_has_edge():
            self._switch_is_for_edge = on and self._edge_was_off
            self.edge_on_composites, self._edge_was_off = on, was_edge
        self.draw_disk()
