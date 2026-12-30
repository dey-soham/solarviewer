"""
The page of the source in a region: where it is on the Sun, how large it is
and how bright, against time or against frequency, and how fast it moves.
"""

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QSettings
from PyQt5.QtGui import QColor

from ..core.exports import FileKind
from ..processing.plasma import R_SUN_KM
from ..processing.series import BEYOND, SOURCE_QUANTITIES, UNPLACED
from ..ui.controls import Switch
from ..ui.plot_window import how_to_go_about
from ..ui.value_rows import true_minus
from ..ui.widgets import hint
from ..utils.saved_settings import saved
from .along import FrequencyAxis, TimeAxis
from .curves import CurvesPage, whole_image_grey
from .measuring import SOURCE, images
from .output import Column, Drawing, Sheet
from .page import (
    ALL_CSV,
    SHOWN_CSV,
    Missing,
    choice,
    column_name,
    frame_time,
    frequency_colours,
    in_short,
    iso_time,
    key_of,
    length_choice,
    show_length_unit,
)
from .places import PlacesLayer, Trail
from .plot import Curve, SeriesPlot
from .speeds import (
    IN_THE_SKY,
    RSUN,
    angle_text,
    fit_line,
    in_unit,
    measured,
    motion,
    speed_text,
    told_otherwise,
)
from .map_page import colours_of

CENTROID, GAUSSIAN = "centroid", "fit"  # as SOURCE_QUANTITIES has their names
SIZES = ("major", "minor")  # a Gaussian has them
ON_THE_SUN = ("distance", "position_angle", "solar_x", "solar_y")
# Which way it goes where a quantity grows, and where it falls
WAYS = {
    "distance": ("outwards", "inwards"),
    "solar_x": ("to the west", "to the east"),
    "solar_y": ("to the north", "to the south"),
}
STRAIGHT_LINE = "timeSeries/straightLine", True
ON_IMAGE = "timeSeries/placesOnImage", False
TIMES = "plasma"  # the colormap of the times
CLEAR = 2  # times its error: a slope that is less says nothing
SPEEDS_CSV = FileKind("CSV files, the speeds", (".csv",))
# Of a source that is now here, now there
JUMPS = (
    "It is found further from where it was last than it is wide: the brightest source is not always the same one,\n"
    "and the straight line is not the speed of any. Draw a region round the one you want"
)
# Of one that is larger than its region, or leaves it
CUT = (
    "The source goes on beyond the edge of the region there: its centroid is that of the part inside, and a Gaussian\n"
    "has only that to go by. Make the region larger: drag its handles on the image"
)
# Of images that do not say it (UNPLACED)
FROM_THE_EARTH = (
    "The images do not say where their telescope was: the Sun is taken as seen from the Earth's centre, up to 9 arcsec off"
)
# What a file says of the centroid
CENTROID_OF = "the centroid of the pixels round the peak of at least half of it, each weighted by what it has above that half"


class SourcePositionPage(CurvesPage):
    """Without a region it is the brightest source of the whole image."""

    name = "Source position"
    word, short = "Position of the source", "Position"
    tip = "Where the source in a region is on the Sun, how large and how bright, and how fast it moves"
    quantities = {
        "distance": ("Distance from the Sun's centre", "How far the source is from the Sun's centre, as seen on the sky"),
        "position_angle": ("Position angle", "In which direction from the Sun's centre it is, from solar north through east"),
        "solar_x": ("Solar X", "How far to the west of the Sun's centre it is; below zero to the east"),
        "solar_y": ("Solar Y", "How far to the north of the Sun's centre it is; below zero to the south"),
        "major": ("Size, major axis", "The longer width at half height of the Gaussian, without the blur of the beam"),
        "minor": ("Size, minor axis", "The shorter width at half height of the Gaussian, without the blur of the beam"),
        "peak": ("Peak", "The brightest pixel, or the height of the Gaussian over what is round the source"),
        "x": ("X on the image", "Its pixel in each image, from 0"),
        "y": ("Y on the image", "Its pixel in each image, from 0"),
    }
    offered = tuple(quantities)
    called = {"distance": "Distance from Sun centre"}
    followed = (
        "The Sun moves through images in RA and Dec: the source is looked for where its region was drawn on the Sun. Off, at "
        "the same pixels."
    )
    region_tip = "Drag a box over a source on the picture, wide enough for all the places it goes to"
    finds = SOURCE
    layer_class = PlacesLayer

    def __init__(self, model):
        self.method = CENTROID
        self.wants_time = self.against_time = True  # as chosen; and as it is, of what the images have (_take_axis)
        self.unit = self.length_unit = "arcsec"  # of the values shown, and of those that are lengths
        self._lines = {}  # key of a curve -> the StraightLine through it
        self._not_there = ""  # why the places are not on the image (_why_not)
        self._cut_at = 0  # frequencies at which the source is larger than the region
        super().__init__(model, SeriesPlot())
        self._axes = {
            True: TimeAxis(self, self.plot), False: FrequencyAxis(self, SeriesPlot(along_time=False)),
        }
        self.axis = self._axes[True]
        self._axes[False].plot.setAccessibleName("Plot")
        self._stack.addWidget(self._axes[False].plot)
        for axis in self._axes.values():
            axis.plot.pointed.connect(self._point_on_image)

    # --------------------------------------------------------- how it is made
    def build_rows(self):
        against, self.against_buttons = choice(
            (
                (True, "Time", "Against the time the images were taken"),
                (False, "Frequency", "Against the frequency of the images of the time on the picture"),
            ),
            self._choose_axis,
        )
        self.against_row = self.rows.add("Against", against)
        self.build_region_row()
        units, self.unit_buttons = length_choice(self.show_anew)
        self.unit_row = self.rows.add("Unit", units)
        methods, self.method_buttons = choice(
            (
                (CENTROID, "Centroid", "The centroid of what is brighter than half the peak, round it"),
                (GAUSSIAN, "Gaussian", "The centre of a Gaussian fitted to the source, on a ground that may slope"),
            ),
            lambda method: self._choose("method", method),
        )
        self.method_row = self.rows.add("Found by", methods)
        self.line_switch, self.places_switch = Switch("Straight line"), Switch("Show on the picture")
        for name, switch, setting in (("Fit", self.line_switch, STRAIGHT_LINE), ("", self.places_switch, ON_IMAGE)):
            switch.setChecked(saved(*setting))
            switch.toggled.connect(lambda on, name=setting[0]: self._switched(name, on))
            row = self.rows.add(name, switch)
            if switch is self.line_switch:
                self.line_row = row
        self.line_switch.setToolTip(
            "Through the points in the time shown, by least squares, each as good as another: its slope is the speed.\n"
            "The errors are from how the points scatter round the line"
        )

    def build_blocks(self, column):
        self.build_list(column)
        self.sky_note, self.telescope_note = hint(f"{IN_THE_SKY}."), hint(f"{FROM_THE_EARTH}.")
        for note in (self.sky_note, self.telescope_note):
            self.list.body.addWidget(note)
        self.build_follow(column, "Regions", "region")

    def possible(self):
        return self._can_be_against(True) or self._can_be_against(False)

    def _can_be_against(self, time):
        model = self.model
        if time:
            return any(len(track.x) > 1 for track in model.tracks)
        return model.several_frequencies or bool(self._axes[False].channels)

    def of_what(self):
        if self._by_frequency and self.against_time:
            region = self._region
        elif len(self.regions) > 1:
            return f"The sources in {len(self.regions)} regions"
        else:
            region = self.regions[0]
        return f"The source in {in_short(region.name)}" if region is not None else "The brightest source"

    def how_to(self):
        return super().how_to() if self.against_time else f"Click to go to the image of a frequency. {how_to_go_about(self.plot.moves)}"

    def remarks(self):
        remarks, broken = super().remarks(), self._of_broken(self.regions, "the fit") if self._with_line else None
        if self._cut_at > 1:
            some = f"{self._cut_at} of" if self._cut_at < len(self._entries) else "all"
            remarks.append((f"The source is larger than the region at {some} {len(self._entries)} frequencies", CUT, None))
        return [*remarks, *([broken] if broken else [])]

    # ------------------------------------------------------- what is chosen
    def _choose_axis(self, against_time):
        self.wants_time = against_time
        self.show_anew()

    def renew(self):
        self._take_axis()
        super().renew()

    @property
    def plots(self):
        return [axis.plot for axis in self._axes.values()]

    def _take_axis(self):
        """The plot is against time or frequency as chosen, or against the other
        where the images have only that."""
        can = self._can_be_against(self.wants_time) or not self._can_be_against(not self.wants_time)
        self.against_time = self.wants_time if can else not self.wants_time
        self.axis = self._axes[self.against_time]
        self.plot = self.axis.plot

    def _switched(self, setting, on):
        QSettings("SolarViewer", "SolarViewer").setValue(setting, on)
        self.show_anew()

    @property
    def regions(self):
        return self.model.subject.regions or (None,)

    @property
    def _method(self):
        """How the source is found for the quantity shown."""
        return GAUSSIAN if self.quantity in SIZES else self.method

    @property
    def _with_line(self):
        """Whether a straight line is drawn through the points."""
        return self.line_switch.isChecked() and self._can_have_line

    @property
    def _can_have_line(self):
        return self.against_time and self.model.timed and self.quantity != "peak"

    # ------------------------------------------------------------ the values
    def missing(self):
        missing = super().missing()
        if missing is not None or self.model.series is None:
            return missing
        if not self.against_time:
            missing = self._one_frequency("spectrum of places", self._axes[False].channels)
            if missing is None and self.model.on_screen is None:
                missing = Missing("The image on the picture is none of these", "Go to one of them in the strip under the picture.")
            if missing is not None and (not missing.button or missing.button.startswith("Show")):
                missing = missing._replace(button="Plot against time", does=lambda: self._choose_axis(True))
            return missing
        missing = self._one_image("curve against time")
        if missing is not None and len(self.model.tracks) > 1:
            return Missing(
                "One time only", "There is one image at each frequency: they show how the place changes with frequency.",
                "Plot against frequency", lambda: self._choose_axis(False),
            )
        return missing

    def channels(self):
        return None if self.against_time or not self._axes[False].channels else "on screen"

    @property
    def channel_names(self):
        return self.axis.names if self.channels() else ()

    @property
    def of_one_time(self):
        return not self.against_time

    def _name(self, quantity, region):
        """That of the ``quantity`` in SOURCE_QUANTITIES."""
        if quantity == "peak":
            return "peak" if self.method == CENTROID else "fit_peak"
        if quantity not in SIZES:
            return f"{self.method}_{quantity}"
        # Without the beam where most of the images have one, else as seen: in
        # pixels, if they have no coordinates
        table = self.model.table(region)
        names = (f"own_{quantity}", quantity, f"{quantity}_px")
        own, seen, pixels = (np.isfinite(table.values[name]).sum() for name in names) if table is not None else (0, 0, 0)
        return names[2] if pixels and not seen else names[1] if 2 * own < seen else names[0]

    def found_as(self):
        return self._name(self.quantity, self.regions[0])

    @property
    def values_name(self):
        """What the values shown are called, along the plot."""
        return self._called("without the blur")

    def _called(self, without):
        """The same, where ``without`` says of a size that the beam is not in it."""
        if self.quantity not in SIZES:
            return self.label
        return f"{self.label}, {without if self.found_as().startswith('own') else 'as seen'}"

    def _unknown(self):
        model = self.model
        off = self._off_the_images() if self.against_time else None
        if off is not None or model.series is None or not model.lacks(self.found_as()):
            return off
        if model.all_apart:
            return self.another_size("region", self.draw_region)
        if self.quantity in ON_THE_SUN and not model.lacks(f"{self.method}_x"):
            return Missing(
                "Not known where on the Sun", "These images have no coordinates or no time, or show another sky.",
                "Show X on the image", lambda: self.choose_quantity("x"),
            )
        if self._method == CENTROID:
            return Missing("No source here", "Nothing is 5 times as bright as the noise in the noise box.")
        title, note = "No size known", "No Gaussian could be fitted to a source in these images."
        if self.quantity in SIZES:
            return Missing(title, note)
        return Missing("No source fitted", note, "Use the centroid", lambda: self._choose("method", CENTROID))

    def _find(self, region, quantity, plane=None):
        """(``quantity`` of ``region`` in each image, how well that is known,
        the unit), as they are shown: NaN where that is nothing."""
        name, model = self._name(quantity, region), self.model
        values, unit = model.values(region, name, plane)
        errors = np.full(len(values), np.nan)
        if f"{name}_error" in SOURCE_QUANTITIES:
            errors = model.values(region, f"{name}_error", plane)[0]
        if unit == "arcsec":
            scale, unit = in_unit(self.length_unit, model.values(region, "sun_radius", plane)[0]), self.length_unit
            values, errors = values * scale, errors * scale
        return values, errors, {"deg": "°"}.get(unit, unit)

    def _radius(self, region):
        """The Sun's, in arcsec, in the images whose places on it are known;
        None if there are none."""
        radii, there = (self.model.values(region, name)[0] for name in ("sun_radius", "centroid_solar_x"))
        known = radii[np.isfinite(radii) & np.isfinite(there)]
        return float(np.median(known)) if len(known) else None

    def _curve(self, name, look, x, found, **more):
        """The Curve of ``found``, (values, errors)."""
        values, errors = found
        if self.quantity == "position_angle":
            values = unwrapped(values)
        return Curve(name, *look, x, values, errors=errors, joined=not self._with_line, **more)

    def curve(self, track, region, name, colour, dashed=False, behind=False):
        values, errors, _unit = self._find(region, self.quantity)
        return self._curve(
            name, (colour,), track.x, (values[track.places], errors[track.places]), gaps=track.missing_after,
            dashed=dashed, places=track.places,
        )

    def _at_frequencies(self, region, quantity):
        """(``quantity`` of ``region`` at each frequency, how well that is
        known), in the images of the time on screen."""
        return tuple(self.axis.values(lambda plane: self._find(region, quantity, plane)[which]) for which in (0, 1))

    def _find_entries(self, dark=None):
        if self.against_time:
            return super()._find_entries(dark)
        entries, x = [], self.axis.places(self.axis.frequencies)
        for region in self.regions:
            colour, dashed = self.model.look_of(region, dark) if region else (whole_image_grey(dark), False)
            name, found = region.name if region else "Whole image", self._at_frequencies(region, self.quantity)
            entries.append((key_of(region), region, None, self._curve(name, (colour,), x, found, dashed=dashed)))
        return entries

    # ------------------------------------------------------- the straight line
    def _find_lines(self, entries):
        """{the key of a curve: the StraightLine through it in the time shown}."""
        if not self._with_line or not self.model.all_there:  # (through the first few points it is another line)
            return {}
        lines = {}
        for key, region, track, curve in entries:
            shown = self._part(track)
            values = np.where(self.model.counted(region, track), curve.values, np.nan)
            lines[key] = fit_line(curve.positions[shown], values[shown])
        return {key: line for key, line in lines.items() if line is not None}

    def _line_curve(self, line, track, curve):
        """``line`` in the colour of ``curve``, over the points it is through: while somebody
        zooms, there may be none of them in view."""
        shown = self._part(track)
        x = curve.positions[shown][np.isfinite(curve.values[shown])][[0, -1]]
        return Curve("", curve.colour, x, line.at(x), dashed=curve.dashed, dotted=False)

    def _shown(self, entries, lines=None):
        curves = []
        for key, _region, track, curve in entries:
            if key not in self.hidden:
                curves += [curve] + ([self._line_curve(lines[key], track, curve)] if lines and key in lines else [])
        return tuple(curves)

    def _slope_text(self, line, region):
        """What the straight line says: a speed, or how fast it turns."""
        slope, error, radius, sizes = line.slope, line.error, self._radius(region), self.quantity in SIZES
        if self.unit in ("°", "px"):
            speed = f"{measured((abs(slope) if sizes else slope) * 60, error * 60)} {self.unit}/min"
        else:
            scale = in_unit(self.length_unit, radius)
            speed = speed_text(abs(slope) / scale, error / scale, radius)
        if sizes:
            return f"{'grows' if slope >= 0 else 'shrinks'} by {speed}"
        ways = WAYS.get(self.quantity)
        return f"{speed} {ways[slope < 0]}" if ways else speed

    def _pick(self, track, region, name):
        """``name``, of SOURCE_QUANTITIES, of each point of a curve in the time
        shown; at each frequency, if ``track`` is None."""
        if track is None:
            return self.axis.values(lambda plane: self.model.values(region, name, plane)[0])
        return self.model.values(region, name)[0][track.places[self._part(track)]]

    def _pick_counted(self, track, region, name):
        """The same of the images that count for the fits, NaN of the others."""
        return np.where(self.model.counted(region, track)[self._part(track)], self._pick(track, region, name), np.nan)

    def _part(self, track):
        """The images on ``track`` in the time shown, a slice."""
        shown = self.model.places_in(track)
        return slice(shown.start, shown.stop)

    def _motion(self, track, region):
        """The speeds.Motion of the source in the time shown, or None."""
        x = track.x[self._part(track)]
        places = (self._pick_counted(track, region, f"{self.method}_{name}") for name in ("solar_x", "solar_y"))
        return motion(*(fit_line(x, place) for place in places))

    def _motion_text(self, found, region):
        """"905 ± 15 km/s towards 240.1 ± 0.8°"."""
        speed = speed_text(found.speed, found.speed_error, self._radius(region))
        return f"{speed} towards {angle_text(found.angle, found.angle_error)}"

    def _jumps(self, track, region):
        """How often, in the time shown, the source is further from where it
        was found last than it is wide, less how it moves most of the time. (The
        smaller of the two widths: the quiet Sun is as wide as a burst is away.)"""
        names = ("solar_x", "solar_y", "major") if self._on_sun else ("x", "y", "major_px")
        x, y = (self._pick_counted(track, region, f"{self.method}_{name}") for name in names[:2])
        wide = self._pick(track, region, names[2])
        known = np.isfinite(x) & np.isfinite(y)
        if np.count_nonzero(known) < 2 or not np.isfinite(wide).any():
            return 0
        later, off = np.diff(track.x[self._part(track)][known]), []
        timed = later > 0  # (a folder may have an image twice)
        for steps in (np.diff(x[known]), np.diff(y[known])):
            off.append(steps - later * (np.median(steps[timed] / later[timed]) if timed.any() else 0.0))
        wide = np.where(np.isfinite(wide), wide, np.nanmedian(wide))[known]
        return int(np.count_nonzero(np.hypot(*off) > np.minimum(wide[1:], wide[:-1])))

    def _cut_in(self, track, region):
        """In how many of the images shown the source goes on beyond its
        ``region``."""
        model = self.model
        if track is not None:
            shown = [(None, place) for place in track.places[self._part(track)].tolist()]
        elif self.axis.channels:
            shown = [(plane, model.on_screen) for plane, _hz in self.axis.channels]
        else:
            shown = [(None, place) for place in self.axis.images().tolist() if place >= 0]
        tables = {plane: model.table(region, plane) for plane in {plane for plane, _place in shown}}
        return sum(BEYOND in tables[plane].notes.get(place, ()) for plane, place in shown if tables[plane] is not None)

    def notes(self):
        """What the straight lines say, and what to know of the values."""
        notes = []
        cuts = [self._cut_in(track, region) if region is not None else 0 for _key, region, track, _curve in self._entries]
        # (of several frequencies it is said once, for all of them: remarks)
        self._cut_at = np.count_nonzero(cuts) if self.against_time and self._by_frequency else 0
        for (key, region, track, curve), cut in zip(self._entries, cuts):
            line, texts, tips, radius = self._lines.get(key), [], [], self._radius(region)
            jumps = self._jumps(track, region) if track is not None else 0
            if jumps:  # (first: what follows is not to be believed)
                texts.append(f"jumps {'once' if jumps == 1 else f'{jumps} times'}: more than one source?")
                tips.append(JUMPS)
            if cut and self._cut_at < 2:
                texts.append(f"source larger than the region in {images(cut)}")
                tips.append(CUT)
            if line is not None and not (self.quantity in SIZES and line.slope == 0):
                still = abs(line.slope) < CLEAR * line.error
                texts.append(f"{'no clear change: ' if still else ''}{self._slope_text(line, region)}")
                tips.append(f"The slope of the straight line through {line.count:,} images")
                moves = self._motion(track, region) if self.quantity not in SIZES and not still else None
                if moves is not None:
                    texts.append(self._motion_text(moves, region))
                    tips.append("In the plane of the sky: how fast, and in which direction from solar north through east")
                    if radius is not None:
                        tips[-1] += f",\n{told_otherwise(moves.speed, moves.speed_error, radius)}"
            if self.quantity in SIZES and (curve.values == 0).any():
                texts.append("0: no wider than the beam")
            notes.append(("\n".join(texts), "\n".join(tips)))
        return notes

    def texts_of(self, points):
        return [
            "—" if at is None or not np.isfinite(curve.values[at]) else true_minus(measured(curve.values[at], curve.errors[at]))
            for curve, at in points
        ]

    # ------------------------------------------------------------ what it shows
    def draw(self):
        model, plot = self.model, self.plot
        self._offer_regions(self._by_frequency and self.against_time)
        self._axes[False].logarithmic = True
        self._show_choices()
        if self._missing or model.series is None:
            self._entries, self._lines = (), {}
            plot.show_curves((), (0.0, 1.0))
            self.list.show_curves(())
            self._show_notes()
            self._show_places()
            return
        self.unit = self._find(self.regions[0], self.quantity)[2]
        entries = self._entries = self._find_entries()
        plot.name_values(self.values_name, self.unit, False)
        plot.name_axis(self.axis.name() if self.against_time else self.axis.name_on_screen())
        if self.against_time:
            plot.take_axis(model.whole, model.part or model.whole)
            plot.getAxis("bottom").numbered = not model.timed
            self._lines = self._find_lines(entries)
            plot.show_curves(self._shown(entries, self._lines), plot.whole, plot.view)
        else:
            self._lines, x = {}, self.axis.places(self.axis.frequencies)
            room = 0.03 * (x[-1] - x[0])
            plot.getAxis("bottom").set_scale(True, 1.0)
            plot.show_curves(self._shown(entries), (x[0] - room, x[-1] + room))
        self.list.show_curves([(key, curve, key not in self.hidden) for key, _region, _track, curve in entries])
        self._show_notes()
        self.axis.time_drawn = self.axis.time_shown() if not self.against_time else None
        self.axis.mark_on_screen()
        self._show_places()

    def _show_notes(self):
        """What to know of the speeds, and of all the places shown."""
        on_sun = self.quantity in ON_THE_SUN
        self.sky_note.setVisible(bool(self._lines) and on_sun and self.quantity != "position_angle")
        tables = [self.model.table(region) for region in self.regions] if on_sun and self._entries else ()
        self.telescope_note.setVisible(any(table is not None and table.said[UNPLACED] > 0 for table in tables))

    def _show_choices(self):
        """What there is to choose, for the quantity shown."""
        model, rows = self.model, self.rows
        rows.show_row(self.against_row, self._can_be_against(True) and self._can_be_against(False))
        self.against_buttons[self.against_time].setChecked(True)
        rows.show_row(self.method_row, self.quantity not in SIZES)  # (a size is that of the Gaussian)
        self.method_buttons[self.method].setChecked(True)
        table = model.table(self.regions[0])
        known = table is not None and self._radius(self.regions[0]) is not None
        # (until an image is measured the row is there as for most: what is under it does not move then)
        waits = table is None or not table.done.any()
        chosen = show_length_unit(self.unit_buttons, known or waits)
        self.length_unit = chosen if known else "arcsec"
        rows.show_row(self.unit_row, (known or waits) and SOURCE_QUANTITIES[self.found_as()].unit("") == "arcsec")
        rows.show_row(self.line_row, self._can_have_line)

    # ------------------------------------------------------- the image on screen
    def move(self):
        """Another image is on screen: it is marked, or against frequency its
        time is shown."""
        axis = self.axis
        if not self.against_time and axis.time_drawn != axis.time_shown():
            axis.time_drawn = axis.time_shown()
            self.show_anew()
            return
        axis.mark_on_screen()
        if self._why_not() != self._not_there:  # (that image has no coordinates, or has them again)
            self._show_places()
        elif self.layer is not None:
            self.layer.ring(here=self.plot.marks.mark)

    @property
    def _on_sun(self):
        """Whether the places on the image go by their Solar X and Y, not by
        their pixels: where the Sun is on an image takes its time."""
        return not self._entries or self.model.timed and self._radius(self.regions[0]) is not None

    def _why_not(self):
        """Why the image on screen cannot have the places on it, or ""."""
        return self.layer.why_not() if self.layer is not None and self._on_sun else ""

    def _show_places(self):
        """The places on the image, and their colours along the plot."""
        plot, layer, on_sun = self.plot, self.layer, self._on_sun
        why_not = self._not_there = self._why_not()
        by = "frequency" if not self.against_time else "time" if self.model.timed else "their numbers"
        self.places_switch.setEnabled(not why_not)
        self.places_switch.setToolTip(
            f"Not on this image: {why_not}" if why_not else
            f"The places of the source on the picture, coloured by {by} as the edge of\n"
            "the plot is, with their errors: those of the noise, which is alike over the beam. The ring is\n"
            "round the place in the image on screen"
        )
        shown = [entry for entry in self._entries if entry[0] not in self.hidden]
        if not self.places_switch.isChecked() or why_not:
            shown = []
        x = self._x_of(self.model.track_on_screen()) if shown else ()
        plot.marks.show_keys((x, self._colours(x)) if len(x) else None)
        if layer is not None:
            layer.show_trails([self._trail(*entry[1:], on_sun, len(shown) == 1) for entry in shown], on_sun)
            layer.ring(here=plot.marks.mark)

    def _x_of(self, track):
        """Where on the axis the points of a curve are, in the time shown."""
        return track.x[self._part(track)] if self.against_time else self.axis.places(self.axis.frequencies)

    def _colours(self, x):
        """The colours [place, 3] of the places at ``x`` on the axis: of a time
        what part of the time shown has gone by, of a frequency its own."""
        if self.against_time:
            low, high = self.model.part or self.model.whole
            return colours_of(TIMES)[np.uint8(255 * np.clip((x - low) / (high - low or 1), 0, 1))][:, :3]
        colours = frequency_colours(len(x), dark=True)
        return np.array([QColor(colour).getRgb()[:3] for colour in colours], np.uint8)

    def _trail(self, region, track, curve, on_sun, alone):
        """The places of the points of ``curve``: named by their ends if it is
        ``alone`` there, else by the curve."""
        x = self._x_of(track)
        axes = [f"{self.method}_{name}" for name in (("solar_x", "solar_y") if on_sun else ("x", "y"))]
        places, errors = (np.stack([self._pick(track, region, name + of) for name in axes], axis=1) for of in ("", "_error"))
        names = ("", curve.name)
        if alone:
            names = self.axis.names if track is None else [self.axis.text_at(end) for end in x]
            names = names[0], names[-1]
        return Trail(curve.colour, x, places, errors, self._colours(x), names)

    def _point_on_image(self, x):
        """The mouse is at ``x`` on the plot's axis."""
        if self.layer is not None and not sip.isdeleted(self.layer):
            self.layer.ring(pointed=x)

    # ------------------------------------------------- what of it is written down
    exports = "Save the plot, with its straight lines, as a figure for a paper or a talk (Ctrl+S)"

    @property
    def data_kinds(self):
        return (SHOWN_CSV, ALL_CSV, *((SPEEDS_CSV,) if self._has_speeds else ()))

    @property
    def _has_speeds(self):
        """Whether it is known how fast one of the sources shown moves."""
        return self.against_time and self.model.timed and any(
            entry[0] not in self.hidden and self._motion(entry[2], entry[1]) is not None for entry in self._entries
        )

    @property
    def saves(self):
        return f"Save the numbers shown, those of every value{' or the speeds' if self._has_speeds else ''} as a table (CSV)"

    def sheet_of(self, kind):
        return self._speeds_sheet() if kind is SPEEDS_CSV else super().sheet_of(kind)

    def stem(self):
        return "_".join([super().stem().replace("'", ""), *([] if self.against_time else ["against", "frequency"])])

    def drawing(self, dark=False):
        entries, plot = self._find_entries(dark), self.plot
        lines = self._find_lines(entries) if self.against_time else {}
        for key, region, _track, curve in entries:
            if key in lines:
                curve.name += f", {self._slope_text(lines[key], region)}"
        of = "" if self.against_time else self.axis.when(dated=True)
        if self.against_time and self._by_frequency:
            of = self.region_box.currentText()
        return Drawing(
            self._shown(entries, lines), plot.view, self.axis.name(), plot.label_of(self._called("without the beam")),
            plot.power, False, timed=self.against_time and self.model.timed, frequencies=not self.against_time, of=of,
        )

    def sheet(self, all_quantities=False):
        """A row for each image shown, in time, or for each frequency."""
        model = self.model
        if self.against_time:
            places, regions = self._written()
            table = model.table(regions[0]) if regions else None
            first = self.image_columns(places, table.frames if table is not None else None)
        else:
            regions = [region for key, region, *_rest in self._entries if key not in self.hidden]
            files = [model.on_screen] * len(self.axis.channels) if self.axis.channels else self.axis.images().tolist()
            places, frames = sorted({place for place in files if place >= 0}), model.series.frames
            first = (
                Column("file", "File", [model.name_of(place) if place >= 0 else "" for place in files]),
                Column("time_utc", "Time (UTC)", [frame_time(frames[place]) if place >= 0 else "" for place in files]),
                Column("frequency_mhz", "Frequency (MHz)", self.axis.frequencies),
            )
        columns, units = [], {}
        for region in regions:
            for name, title, values, unit in self._written_of(region, all_quantities):
                values = values(None)[places] if self.against_time else self.axis.values(values)
                of = region.name if region else "Whole image"
                columns.append(Column(column_name(f"{of} {name}"), f"{of} {title} ({unit or 1})", values))
                units[column_name(name)] = unit or "1"
        head = [
            *self.said_first(()), *([] if self.against_time else [f"At the frequencies of one time: {self.axis.said_when()}"]),
            *(self.said_of(region) for region in regions if region is not None),
            *self._said_of_places(regions, all_quantities),
            "Units: " + ", ".join(f"{name} {unit}" for name, unit in units.items()),
        ]
        return Sheet((*head, *self._said_of_speeds(), *self.said_last(regions, places)), (*first, *columns))

    def _written_of(self, region, all_quantities):
        """(its name in a file, what it is called, what gives its values in a
        plane, its unit) of each number there is a column for."""
        if all_quantities:
            for name, quantity in SOURCE_QUANTITIES.items():
                unit = self.model.values(region, name)[1]
                yield name, quantity.label, lambda plane, name=name: self.model.values(region, name, plane)[0], unit
            return
        unit = self._find(region, self.quantity)[2]
        for which, (name, title) in enumerate((("", self.label), (" error", f"{self.label}, error"))):
            if which == 0 or self.quantity != "peak" or self.method == GAUSSIAN:
                values = lambda plane, which=which: self._find(region, self.quantity, plane)[which]  # noqa: E731
                yield self.quantity + name, title, values, unit.replace("°", "deg")

    def _said_of_places(self, regions, all_quantities):
        """How the source was found, for the head of a file."""
        said = []
        if all_quantities:
            said.append(
                f"The names that begin with centroid are of {CENTROID_OF}. Those that begin with fit, major and minor are of a "
                "Gaussian fitted there on a ground that may slope, own_major and own_minor without the beam (0: no wider than "
                "the beam)"
            )
        elif self._method == CENTROID:
            said.append(f"Source: {CENTROID_OF}")
        else:
            said.append("Source: a Gaussian fitted to the pixels round the peak, on a ground that may slope")
        if self.quantity in SIZES and not all_quantities:
            out = self.found_as().startswith("own")
            said.append(
                "Sizes: at half height, with the beam taken out (0: no wider than the beam)" if out else
                "Sizes: at half height, as seen: the images have no beam to take out"
            )
        if self.unit == RSUN and not all_quantities:
            said.append("A solar radius is as large as the Sun looked to the telescope: 695,700 km at its centre")
        return [*said, "Errors: one standard deviation, that of the noise alone"]

    def _said_of_speeds(self):
        """What the straight lines say."""
        if self._lines:
            yield from self._said_of_broken(self.regions, "the straight lines")
        for key, region, track, curve in self._entries:
            line = self._lines.get(key)
            if line is None or key in self.hidden:
                continue
            first, last = (iso_time(x) for x in self._x_of(track)[[0, -1]])
            of = curve.name if region is None or not self._by_frequency else f"{region.name} at {curve.name}"
            yield (
                f"Straight line, {self.label} of {of}: {self._slope_text(line, region)}, through {line.count:,} images from "
                f"{first} to {last} UTC"
            )
            moves = self._motion(track, region) if self.quantity not in SIZES else None
            if moves is not None:
                yield (
                    f"Motion of {of} in the plane of the sky (projected): {self._motion_text(moves, region)}, from solar north "
                    "through east"
                )
            yield from self._said_of_jumps(of, track, region)

    def _said_of_jumps(self, of, track, region):
        jumps = self._jumps(track, region)
        if jumps:
            yield (
                f"{of} jumps {'once' if jumps == 1 else f'{jumps} times'}: the source is found further from where it was last than "
                "it is wide, so it may not be the same one all the time"
            )

    def _speeds_sheet(self):
        """A row for each curve: how fast its source goes outwards, and how
        fast and where to in the plane of the sky."""
        rows = []
        for key, region, track, _curve in self._entries:
            outwards = fit_line(self._x_of(track), self._pick_counted(track, region, f"{self.method}_distance"))
            moves = self._motion(track, region)
            if key not in self.hidden and outwards is not None and moves is not None:
                rows.append((region, track, self._radius(region), outwards, moves))
        regions, tracks, radii, outwards, moves = zip(*rows)
        times, places = [self._x_of(track)[[0, -1]] for track in tracks], set()
        for track in tracks:
            places.update(track.places[self._part(track)].tolist())
        columns = [
            Column("region", "Region", [region.name if region else "Whole image" for region in regions]),
            Column("frequency_mhz", "Frequency (MHz)", np.array([(track.frequency or np.nan) / 1e6 for track in tracks])),
            Column("start_utc", "Start (UTC)", [iso_time(first) for first, _last in times]),
            Column("end_utc", "End (UTC)", [iso_time(last) for _first, last in times]),
            Column("images", "Images", np.array([float(line.count) for line in outwards])),
        ]
        speeds = np.array([(line.slope, line.error, move.speed, move.speed_error) for line, move in zip(outwards, moves)])
        speeds /= np.array(radii)[:, np.newaxis]  # (solar radii a second)
        for name, unit, scale in (("km_s", "km/s", R_SUN_KM), ("rsun_min", f"{RSUN}/min", 60)):
            for of, title, values in zip(("outwards", "speed"), ("Outwards", "Speed"), (speeds[:, :2], speeds[:, 2:])):
                columns += [
                    Column(f"{of}_{name}", f"{title} ({unit})", values[:, 0] * scale),
                    Column(f"{of}_{name}_error", f"{title}, error ({unit})", values[:, 1] * scale),
                ]
        columns += [
            Column("direction_deg", "Direction (°)", np.array([move.angle for move in moves])),
            Column("direction_deg_error", "Direction, error (°)", np.array([move.angle_error for move in moves])),
        ]
        there, jumps = list(dict.fromkeys(regions)), []
        for region, track in zip(regions, tracks):
            of = region.name if region else "Whole image"
            jumps += self._said_of_jumps(f"{of} at {track.name}" if self._by_frequency else of, track, region)
        head = [
            *self.said_first(()), *(self.said_of(region) for region in there if region is not None),
            *self._said_of_places(there, True), *self._said_of_broken(there, "the straight lines"),
            "Outwards: the slope of the distance from the Sun's centre against time; below zero inwards",
            "Speed and direction: in the plane of the sky (projected), from the slopes of Solar X and Solar Y against time; the "
            "direction from solar north through east",
            "Errors of the speeds: from how the places scatter round the straight lines", *jumps,
        ]
        return Sheet((*head, *self.said_last(there, sorted(places))), tuple(columns))


def unwrapped(angles):
    """``angles`` in degrees without the jumps from 360 to 0: they go on
    beyond, most of them between 0 and 360."""
    known, angles = np.isfinite(angles), np.array(angles, float)
    if known.any():
        turned = np.unwrap(angles[known], period=360)
        angles[known] = turned - 360 * np.floor(np.median(turned) / 360)
    return angles
