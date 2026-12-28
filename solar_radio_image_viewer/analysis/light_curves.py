"""
The page of light curves: a curve for each region and one for the whole image
or, with images of several frequencies, one for each frequency.
"""

import numpy as np

from ..core.light_curve import standing_out
from .along import TimeAxis
from .curves import CurvesPage
from .output import Drawing, Sheet
from .page import choice
from .plot import Curve, SeriesPlot

NUMBER_OF_A_PIXEL = "x_peak", "y_peak"  # (one that is far from the others is no broken image)


class LightCurvesPage(CurvesPage):
    """What the images measure against the time they were taken."""

    name = "Light curves"
    tip = "What each image measures, against time: a curve for each region, and for the whole image"

    def __init__(self, model):
        self.logarithmic = self.divided = False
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
        self.build_region_box(column)

    def _choose(self, name, on):
        setattr(self, name, on)
        self.show_anew()

    # ------------------------------------------------------- the curves
    def missing(self):
        return super().missing() or self._one_image("light curve")

    def curve(self, track, region, name, colour, dashed=False, behind=False):
        values, table = self.model.values(region, self.quantity)[0][track.places], self.model.table(region)
        apart = ()
        if table is not None and self.quantity not in NUMBER_OF_A_PIXEL:
            apart = standing_out(values, table.done[track.places])
        if self.divided:
            values = values / self._median(track, values)
        return Curve(name, colour, track.x, values, track.missing_after, dashed, behind, places=track.places, apart=apart)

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
        self.list.show_curves([(key, curve, key not in self.hidden) for key, _region, _track, curve in self._entries])
        self.move()

    def left_out(self):
        """(Of the scale: images that stand out of all the others.)"""
        apart = self.plot.beyond
        if not apart:
            return ""
        which = f"image left out of the scale: {self.axis.text_at(apart[0][0])}" if len(apart) == 1 else "images left out of the scale"
        return f"{len(apart):,} {which}"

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
        model, (places, regions) = self.model, self._written()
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
