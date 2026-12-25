"""
The page of light curves: a curve for each region and one for the whole image
or, with images of several frequencies, one for each frequency.
"""

import os
import re

import numpy as np
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox

from ..processing.series import QUANTITIES
from ..ui.styles import theme_manager
from ..ui.widgets import kicker
from .output import Column, Drawing, Sheet
from .page import SHOWN, WHOLE, Missing, Page, choice, frequency_colours
from .plot import Curve, Reading, SeriesPlot


class LightCurvesPage(Page):
    """What the images measure against the time they were taken."""

    name = "Light curves"
    tip = "What each image measures, against time: a curve for each region, and for the whole image"

    def __init__(self, model):
        self.logarithmic = self.divided = False
        self._entries = []  # (key, Curve) of each curve there is, shown or hidden
        self._selected = None  # the region selected on the image when it was last looked at
        plot = SeriesPlot()
        super().__init__(model, plot)
        plot.tell = self._tell
        plot.clicked.connect(self._clicked, Qt.QueuedConnection)
        plot.dragged.connect(self._drag)
        plot.let_go.connect(self._let_go, Qt.QueuedConnection)
        plot.part_chosen.connect(model.choose_part)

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
        missing, model = super().missing(), self.model
        if missing is not None or model.series is None or any(len(track.x) > 1 for track in model.chosen):
            return missing
        if len(model.tracks) > 1:
            one = "There is one image at each frequency: they make a spectrum, but no light curve."
            return Missing(one, "Show the spectrum", lambda: self.turned_to.emit("Spectrum"))
        pane, one = model.pane, "There is one image to step through: a light curve needs several."
        if re.fullmatch(r"\*(\.[^.*?[]+(\.[gf]z)?)?", pane._file_filter_pattern):
            return Missing(one, "Open image…", self._open_image)
        # (the filter asks for more than the kind of file: others may be left out)
        return Missing(one, "File filter…", pane._show_filter_dialog)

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
        label = QUANTITIES[self.quantity].label
        return f"{label} / median" if self.divided else label

    def draw(self):
        model = self.model
        self._offer_regions(self._by_frequency)
        self._entries = self._find_entries()
        self.plot.name_values(self.values_name, self.unit, self.logarithmic)
        self.plot.show_curves(self._shown(self._entries), model.whole, model.part)
        self.plot.getAxis("bottom").numbered = not model.timed
        self.plot.name_axis(self._axis_name())
        self.list.show_curves([(key, curve, key not in self.hidden) for key, curve in self._entries])
        self.move()

    def _shown(self, entries):
        return tuple(curve for key, curve in entries if key not in self.hidden)

    def _axis_name(self):
        if not self.model.timed:
            return "Image"
        first, last = (self.time_text(x, dated=True)[:10] for x in self.model.whole)
        return f"UT · {first}" + (f" – {last}" if last != first else "")

    # ------------------------------------------------------- the image on screen
    def move(self):
        track = self.model.track_on_screen()
        if not self.plot.mark_held:
            self._mark(track, None if track is None else self.model.place_on(track))

    def _mark(self, track, at):
        """Mark the image ``at`` that place in ``track`` (None: none), and
        say what each curve has there."""
        if at is None:
            self.plot.set_mark(None)
            self.list.show_values("", ["—"] * len(self._entries))
            return
        x = float(track.x[at])
        text = self._place_text(x)
        self.plot.set_mark(x, text)
        self.list.show_values(f"at {text}", [self.value_text(self._value_near(curve, x)) for _key, curve in self._entries])

    def _place_text(self, x):
        return self.time_text(x) if self.model.timed else f"{x:.0f}"

    @staticmethod
    def _value_near(curve, x):
        at = int(np.argmin(np.abs(curve.positions - x))) if len(curve.positions) else None
        return np.nan if at is None else float(curve.values[at])

    def _nearest(self, x):
        """(track, where in it) of the image nearest to ``x`` of those at the
        frequency on screen; None without any in view."""
        track = self.model.track_on_screen()
        places = self.model.places_in(track) if track is not None else ()
        if not len(places):
            return None
        return track, places.start + int(np.argmin(np.abs(track.x[places.start : places.stop] - x)))

    def _clicked(self, x, point):
        """A click goes to the image of the point under it, or to the one
        nearest in time."""
        if point is not None:
            curve, at = point
            self.model.go_to(int(curve.places[at]))
            return
        self._to_mark(x, self.model.go_to)

    def _to_mark(self, x, goes):
        near = self._nearest(x)
        if near is not None:
            track, at = near
            goes(int(track.places[at]))

    def _drag(self, x):
        """The mark goes along with the mouse, and the image on screen as
        soon as there is a picture of it."""
        near = self._nearest(x)
        if near is not None:
            self._mark(*near)
            self._to_mark(x, self.model.scrub)

    def _let_go(self, x):
        self._to_mark(x, self.model.go_to)
        self.move()  # (back, if that image does not come)

    def _tell(self, x):
        """The Reading at ``x``: all the curves in the image nearest to it."""
        near = self._nearest(x)
        if near is None:
            return None
        track, at = near
        x = float(track.x[at])
        lines = []
        for curve in self.plot.curves:
            value = self._value_near(curve, x)
            lines.append((curve, value, self.value_text(value)))
        return Reading(x, self._place_text(x), lines)

    # ------------------------------------------------- what of it is written down
    def drawing(self):
        model, plot = self.model, self.plot
        return Drawing(
            self._shown(self._find_entries(on_white=True)), plot.view, self._axis_name(), plot.values_label,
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
        quantities = SHOWN if all_quantities else (self.quantity,)

        of_planes = model.table(None).frames
        frames = [of_planes.get(place, series.frames[place]) for place in places]
        head, medians = self.said_first(quantities), []
        columns = [
            Column("file", "File", [os.path.relpath(frame.path, model.folder) for frame in frames]),
            Column("time_ut", "Time (UT)", [
                "" if frame.time is None else frame.time.isoformat(sep=" ", timespec="milliseconds") for frame in frames
            ]),
            Column("frequency_mhz", "Frequency (MHz)", np.array([(frame.frequency or np.nan) / 1e6 for frame in frames])),
        ]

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
