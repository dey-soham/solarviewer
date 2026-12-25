"""
The page of light curves: a curve for each region and one for the whole image
or, with images of several frequencies, one for each frequency.
"""

import numpy as np
from PyQt5.QtWidgets import QComboBox

from ..ui.styles import theme_manager
from ..ui.widgets import kicker
from .along import TimeAxis
from .output import Drawing, Sheet
from .page import WHOLE, Page, choice, frequency_colours
from .plot import Curve, SeriesPlot


class LightCurvesPage(Page):
    """What the images measure against the time they were taken."""

    name = "Light curves"
    tip = "What each image measures, against time: a curve for each region, and for the whole image"

    def __init__(self, model):
        self.logarithmic = self.divided = False
        self._selected = None  # the region selected on the image when it was last looked at
        super().__init__(model, SeriesPlot())
        self.axis = TimeAxis(self, self.plot)

    def build_controls(self, column):
        scale, _buttons = choice(
            (
                (False, "Linear", "The values as they are"),
                (True, "Logarithmic", "The values on a logarithmic scale: only those above zero show"),
            ),
            lambda on: self._choose("logarithmic", on),
        )
        column.addWidget(scale)
        divide, _buttons = choice(
            (
                (False, "As measured", "Each curve in its unit"),
                (True, "÷ median", "Each curve divided by its median over the time shown,\nto compare how much they change"),
            ),
            lambda on: self._choose("divided", on),
        )
        column.addWidget(divide)
        self._region_title = kicker("Region")
        self.region_box = QComboBox()
        self.region_box.setAccessibleName("Region")
        self.region_box.setToolTip("Which region the curves are of, one for each frequency")
        self.region_box.activated.connect(lambda _index: self.show_anew())
        column.addWidget(self._region_title)
        column.addWidget(self.region_box)

    def _choose(self, name, on):
        setattr(self, name, on)
        self.show_anew()

    # ------------------------------------------------------- the curves
    def missing(self):
        return super().missing() or self._one_image("light curve")

    @property
    def _by_frequency(self):
        """Whether there is a curve for each frequency, of one region."""
        return len(self.model.chosen) > 1

    @property
    def _region(self):
        """That region; None: the whole image."""
        return next((r for r in self.model.subject.regions if r.key == self.region_box.currentData()), None)

    def _find_entries(self, on_white=None):
        """(key, Curve) of each curve there is, in the colours of the theme or
        ``on_white``."""
        model, tracks = self.model, self.model.chosen
        if self._by_frequency:
            region, colours = self._region, frequency_colours(len(tracks), on_white)
            return [
                (track.frequency, self._curve(track, region, track.name, colour))
                for track, colour in zip(tracks, colours)
            ]
        entries = []
        for track in tracks:
            for region in model.subject.regions:
                look = model.look_of(region, on_white)
                entries.append((region.key, self._curve(track, region, region.name, *look)))
            grey = "#676a7c" if on_white else theme_manager.palette["text_secondary"]
            whole = self._curve(track, None, "Whole image", grey, behind=bool(entries))
            entries.append((WHOLE, whole))
        return entries

    def _offer_regions(self, wanted):
        """The choice of a region, while there is a curve for each frequency
        of one. Selecting one on the image chooses it, too."""
        self._region_title.setVisible(wanted)
        self.region_box.setVisible(wanted)
        subject, box = self.model.subject, self.region_box
        names = [("Whole image", WHOLE), *((region.name, region.key) for region in subject.regions)]
        keys = [key for _name, key in names]
        if [(box.itemText(at), box.itemData(at)) for at in range(box.count())] != names:
            before = box.currentData()
            box.clear()
            for name, key in names:
                box.addItem(name, key)
            box.setCurrentIndex(keys.index(before) if before in keys else len(names) - 1)
        if subject.selected != self._selected:
            self._selected = subject.selected
            if self._selected in keys:
                box.setCurrentIndex(keys.index(self._selected))

    def _curve(self, track, region, name, colour, dashed=False, behind=False):
        values, _unit = self.model.values(region, self.quantity)
        values = values[track.places]
        if self.divided:
            values = values / self._median(track, values)
        gaps = np.zeros(max(0, len(track.x) - 1), bool)
        gaps[list(track.gaps)] = True
        return Curve(name, colour, track.x, values, gaps, dashed, behind, places=track.places)

    def _median(self, track, values):
        """Of the values in the time shown; NaN where that is nothing to
        divide by."""
        shown = self.model.places_in(track)
        shown = values[shown.start : shown.stop]
        shown = shown[np.isfinite(shown)]
        median = float(np.median(shown)) if len(shown) else np.nan
        return median if median != 0 else np.nan

    @property
    def unit(self):
        """Of the values shown."""
        return "" if self.divided else self.model.values(None, self.quantity)[1]

    @property
    def values_name(self):
        return f"{self.label} / median" if self.divided else self.label

    def draw(self):
        model = self.model
        self._offer_regions(self._by_frequency)
        self._entries = self._find_entries()
        self.plot.name_values(self.values_name, self.unit, self.logarithmic)
        self.plot.show_curves(self._shown(self._entries), model.whole, model.part)
        self.plot.getAxis("bottom").numbered = not model.timed
        self.plot.name_axis(self.axis.name())
        self.list.show_curves([(key, curve, key not in self.hidden) for key, curve in self._entries])
        self.move()

    def _shown(self, entries):
        return tuple(curve for key, curve in entries if key not in self.hidden)

    # ------------------------------------------------------- the image on screen
    def move(self):
        self.axis.mark_on_screen()

    # ------------------------------------------------- what of it is written down
    def drawing(self):
        model, plot = self.model, self.plot
        return Drawing(
            self._shown(self._find_entries(on_white=True)), plot.view, self.axis.name(), plot.values_label,
            plot.power, self.logarithmic, timed=model.timed, of=self.region_box.currentText() if self._by_frequency else "",
        )

    def sheet(self, all_quantities=False):
        """A row for each image shown, in time."""
        model, series = self.model, self.model.series
        tracks = [track for track in model.chosen if not self._by_frequency or track.frequency not in self.hidden]
        wanted = set()
        for track in tracks:
            shown = model.places_in(track)
            wanted.update(track.places[shown.start : shown.stop].tolist())
        places = [place for place in series.times() if place in wanted]
        if self._by_frequency:
            regions = [self._region]
        else:
            regions = [r for r in (*model.subject.regions, None) if (r.key if r else WHOLE) not in self.hidden]
        quantities = self.quantities if all_quantities else (self.quantity,)

        columns = self.image_columns(places, model.table(None).frames)
        head, medians = self.said_first(quantities), []

        def values_of(region, quantity):
            values, unit = model.values(region, quantity)
            if self.divided and not all_quantities:
                values, unit = self._divided(region, values, medians), ""
            return values[places], unit

        said, measured = self.measured(regions, quantities, values_of)
        head += said
        if medians:
            head.append("Divided by the median over this time range: " + ", ".join(medians))
        return Sheet((*head, *self.said_last(regions, places)), (*columns, *measured))

    def _divided(self, region, values, medians):
        """``values``, of all images, with those of each track over their
        median, as the curves have them; what those are is added to ``medians``."""
        values, unit = values.copy(), self.model.values(region, self.quantity)[1]
        for track in self.model.chosen:
            median = self._median(track, values[track.places])
            values[track.places] /= median
            of = f"{region.name if region else 'Whole image'}" + (f" at {track.name}" if self._by_frequency else "")
            medians.append(f"{of} {median:.6g} {unit}".rstrip())
        return values
