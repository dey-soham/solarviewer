"""
What the pages of curves against time have in common: a curve for each region
or, with images of several frequencies, one for each frequency of one region.
"""

from ..processing.figure_colours import figure_palette
from ..ui.styles import theme_manager
from .page import DRAW_REGION, Missing, Page, frequency_colours, in_short, key_of, one_of, way


def whole_image_grey(dark=None):
    """The colour of the whole image's curve: it stands back."""
    return theme_manager.palette["text_3"] if dark is None else figure_palette(dark)["text_3"]


class CurvesPage(Page):
    """Its ``_entries`` are (key, region, track, Curve) of each curve there is,
    shown or hidden: the region is None for the whole image."""

    _selected = None  # the region selected on the image when it was last looked at

    def build_region_row(self):
        """Add the choice of the region that the curves of several frequencies are
        of to the ``rows``, with the way to another."""
        self.region_box = one_of((), "Which region the curves are of, one for each frequency")
        self.region_box.setAccessibleName("Region")
        self.region_box.activated.connect(lambda _index: self.show_anew())
        self.region_row = self.rows.add("Region", self.region_box, note=way(DRAW_REGION, self.draw_region, self.region_tip))

    # ------------------------------------------------ for each page to say
    @property
    def regions(self):
        """Those there are curves of, None for the whole image."""
        return (*self.model.subject.regions, None)

    def curve(self, track, region, name, colour, dashed=False, behind=False):
        """What ``region`` measures in the images on ``track``."""

    # ------------------------------------------------------------ the curves
    @property
    def _by_frequency(self):
        """Whether there is a curve for each frequency, of one region."""
        return len(self.model.chosen) > 1

    @property
    def _region(self):
        """That region."""
        return next((region for region in self.regions if key_of(region) == self.region_box.currentData()), self.regions[-1])

    def of_what(self):
        if not self._by_frequency:
            return super().of_what()
        return in_short(self._region.name) if self._region is not None else "The whole image"

    def in_full(self):
        """(Under the names of the regions, which may be too long for the first line.)"""
        regions = [region for _key, region, *_rest in self._entries] or [self._region]
        names = dict.fromkeys(region.name for region in regions if region is not None)
        return "\n".join([*names, super().in_full()])

    def _unknown(self):
        return self._off_the_images() or super()._unknown()

    def _off_the_images(self):
        """What to say where the one region there are curves of is on none of
        the images (Missing), or None."""
        if not self._by_frequency or not self.model.is_off(self._region):
            return None
        return Missing(
            f"{self._region.name} is off these images", "Choose another at the right, or draw one.", DRAW_REGION, self.draw_region,
        )

    def _find_entries(self, dark=None):
        """The entries, in the colours of the theme, or for a figure that is
        ``dark`` or on white."""
        model, tracks = self.model, self.model.chosen
        if self._by_frequency:
            region, colours = self._region, frequency_colours(len(tracks), dark)
            return [
                (track.frequency, region, track, self.curve(track, region, track.name, colour))
                for track, colour in zip(tracks, colours)
            ]
        entries = []
        for track in tracks:
            for region in self.regions:
                if region is not None:
                    curve = self.curve(track, region, region.name, *model.look_of(region, dark))
                else:
                    curve = self.curve(track, None, "Whole image", whole_image_grey(dark), behind=bool(entries))
                entries.append((key_of(region), region, track, curve))
        return entries

    def _offer_regions(self, wanted):
        """The choice of a region, while there is a curve for each frequency
        of one. Selecting one on the image chooses it, too."""
        self.rows.show_row(self.region_row, wanted)
        if self.region_link is not None:
            self.region_link.setVisible(not wanted)
        selected, box = self.model.subject.selected, self.region_box
        names = [(region.name if region else "Whole image", key_of(region)) for region in self.regions]
        names.sort(key=lambda name: name[1] != key_of(None))  # (the whole image first)
        keys = [key for _name, key in names]
        if [(box.itemText(at), box.itemData(at)) for at in range(box.count())] != names:
            before = box.currentData()
            box.clear()
            for name, key in names:
                box.addItem(name, key)
            box.setCurrentIndex(keys.index(before) if before in keys else len(names) - 1)
        if selected != self._selected:
            self._selected = selected
            if selected in keys:
                box.setCurrentIndex(keys.index(selected))

    def _shown(self, entries):
        return tuple(curve for key, _region, _track, curve in entries if key not in self.hidden)

    def _written(self):
        """(the images there is a row for in a table, in time; the regions
        there are columns for)."""
        model, wanted = self.model, set()
        for track in model.chosen:
            if not self._by_frequency or track.frequency not in self.hidden:
                shown = model.places_in(track)
                wanted.update(track.places[shown.start : shown.stop].tolist())
        regions = [self._region] if self._by_frequency else [r for r in self.regions if key_of(r) not in self.hidden]
        return [place for place in model.series.times() if place in wanted], regions
