"""
The page of light curves: a curve for each region and one for the whole image
or, with images of several frequencies, one for each frequency.
"""

import numpy as np

from ..core.light_curve import standing_out
from .along import TimeAxis
from .curves import CurvesPage
from .output import Drawing, Sheet
from .page import key_of, scale_choice
from .plot import Curve, SeriesPlot

NUMBER_OF_A_PIXEL = "x_peak", "y_peak"  # (one that is far from the others is no broken image)


class LightCurvesPage(CurvesPage):
    """What the images measure against the time they were taken."""

    name = word = "Light curves"
    tip = "What each image measures, against time: a curve for each region, and for the whole image"

    def __init__(self, model):
        self.logarithmic = False
        self.without_apart = True  # whether what stands out of all the others sets no scale
        self._only = None  # the key of the curve that was asked for alone (show_only)
        super().__init__(model, SeriesPlot())
        self.axis = TimeAxis(self, self.plot)

    def build_rows(self):
        self.build_region_row()
        scale, self.scale_buttons = scale_choice(
            "The values as they are", "The values on a logarithmic scale: only those above zero show",
            lambda on: self._choose("logarithmic", on),
        )
        self.rows.add("Scale", scale)
        self.build_divide("Each curve over its median in the time shown, to compare how much they change")

    def build_blocks(self, column):
        self.build_list(column)
        self.build_follow(column, "Regions", "region")

    def possible(self):
        return any(len(track.x) > 1 for track in self.model.tracks)

    def show_only(self, key):
        """The curve of the region ``key`` and no other is shown; where there is
        one for each frequency, they are of it."""
        self._only, self.hidden = key, {key_of(one) for one in self.regions} - {key}
        self._offer_regions(self._by_frequency)
        at = self.region_box.findData(key)
        if at >= 0:
            self.region_box.setCurrentIndex(at)

    # ------------------------------------------------------- the curves
    def missing(self):
        return super().missing() or self._one_image("light curve")

    def curve(self, track, region, name, colour, dashed=False, behind=False):
        values = self.model.values(region, self.quantity)[0][track.places]
        apart = self._standing_out(track, region, values) if self.without_apart else ()
        if self.divided:
            values = values / self._median(track, values)
        return Curve(name, colour, track.x, values, track.missing_after, dashed, behind, places=track.places, apart=apart)

    def _standing_out(self, track, region, values):
        """Which of the ``values`` on ``track`` are those of a broken image."""
        table = self.model.table(region)
        if table is None or self.quantity in NUMBER_OF_A_PIXEL:
            return ()
        return standing_out(values, table.done[track.places])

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
        """Of the values shown, on screen."""
        return self.named(self.word_for_it)

    def draw(self):
        model = self.model
        if self._only is not None and self._only not in map(key_of, self.regions):
            self._only, self.hidden = None, set()  # (without it there is nothing to see: the others again)
        self._offer_regions(self._by_frequency)
        self.scale_buttons[self.logarithmic].setChecked(True)
        self._entries = self._find_entries()
        self.plot.name_values(self.values_name, self.unit, self.logarithmic)
        self.plot.show_curves(self._shown(self._entries), model.whole, model.part or model.whole)
        self.plot.getAxis("bottom").numbered = not model.timed
        self.plot.name_axis(self.axis.name())
        self.list.show_curves([(key, curve, key not in self.hidden) for key, _region, _track, curve in self._entries])
        self.move()

    def remarks(self):
        """(Of the scale images are left out that stand out of all the others.)"""
        found = {x for x, _above in self.plot.beyond}
        if not self.without_apart:
            low, high = self.plot.view
            for key, region, track, _curve in self._entries:
                if key not in self.hidden:
                    values = self.model.values(region, self.quantity)[0][track.places]
                    there = track.x[list(self._standing_out(track, region, values))]
                    found.update(there[(there >= low) & (there <= high)].tolist())
        apart = self._of_apart(sorted(found), "the scale", self, "without_apart", "Show it" if len(found) == 1 else "Show them")
        return [*super().remarks(), *([apart] if apart else [])]

    # ------------------------------------------------------- the image on screen
    def move(self):
        self.axis.mark_on_screen()

    # ------------------------------------------------- what of it is written down
    def drawing(self, dark=False):
        model, plot = self.model, self.plot
        return Drawing(
            self._shown(self._find_entries(dark)), plot.view, self.axis.name(), plot.label_of(self.named(self.label)),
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
