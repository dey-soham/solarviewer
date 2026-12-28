"""
The page of time-distance maps: what the images have along a line drawn on
them, against time, and the speed of what moves along it.
"""

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QSpinBox, QToolButton, QVBoxLayout, QWidget

from ..core.exports import FileKind
from ..processing.colormaps import DIVERGING
from ..processing.stokes import product_title
from ..tools.distance_line import LineLayer
from ..ui.controls import Section
from ..ui.icons import set_icon
from ..ui.styles import SPACE_S, SPACE_XS
from ..ui.value_rows import true_minus
from ..ui.widgets import hint
from .along import TimeAxis
from .map_page import MapPage, there_is
from .map_plot import MapPlot, MapReading, Streak
from .measuring import LINE
from .output import Column, MapDrawing, Sheet
from .page import Missing, choice, iso_time, length_choice, show_length_unit, way
from .speeds import IN_THE_SKY, RSUN, Speed, in_unit, speed_text, told_otherwise
from .time_map import AS_MEASURED, DIFFERENCE, RATIO, TimeMap, shown_as, spans, usual_range, usual_step

MAP_CSV = FileKind("CSV files, the map shown", (".csv",))
SPEEDS_CSV = FileKind("CSV files, the speeds", (".csv",))
WIDEST = 199  # px across the line
DRAW = "Draw a line on the picture"


class SpeedList(QWidget):
    """The speeds measured on a map, each with a button to remove it."""

    def __init__(self, removed):
        super().__init__()
        self._removed = removed  # called with the number of a speed
        self._rows = QVBoxLayout(self)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(SPACE_XS)
        self._made = []  # (the row, its name, the speed, the same in solar radii) of each row there is

    def show_speeds(self, entries):
        """``entries``: (name, speed, the same in other units) of each."""
        while len(self._made) < len(entries):
            self._add_row()
        for (row, *labels, _button), entry in zip(self._made, entries):
            for label, text in zip(labels, entry):
                label.setText(true_minus(text))
                label.setVisible(bool(text))
        for at, (row, *_labels) in enumerate(self._made):
            row.setVisible(at < len(entries))
        self.setVisible(bool(entries))

    def _add_row(self):
        row, number = QWidget(), len(self._made)
        name, speed, radii, button = QLabel(), QLabel(), QLabel(), QToolButton()
        name.setObjectName("Caption")
        name.setFixedWidth(12)
        radii.setObjectName("Caption")
        button.setObjectName("RowButton")
        button.setFixedSize(24, 24)
        set_icon(button, "x")
        button.setAccessibleName(f"Remove speed {number + 1}")
        button.setToolTip("Remove this speed and its line (Delete, when it is the one clicked last)")
        button.clicked.connect(lambda: self._removed(number))
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.addWidget(speed)
        texts.addWidget(radii)
        layout.addWidget(name, 0, Qt.AlignTop)
        layout.addLayout(texts, 1)
        layout.addWidget(button, 0, Qt.AlignTop)
        self._rows.addWidget(row)
        self._made.append((row, name, speed, radii, button))


class TimeDistancePage(MapPage):
    """The map of the images at the frequency on screen, or at the one
    chosen."""

    name = "Time–distance"
    word = "Along a line"
    tip = "What the images have along a line drawn on them, against time, and the speed of what moves along it"
    quantities = {
        AS_MEASURED: ("As measured", "The values along the line in each image"),
        DIFFERENCE: ("Minus the image before", "What has changed since then (a running difference): what moves stands out"),
        RATIO: (
            "Divided by the median",
            "The values over their median along time, for each place along the line:\n"
            "what stays the same fades. Blank where the median is not above 3 times the noise of an image",
        ),
    }
    offered = AS_MEASURED, DIFFERENCE  # (over the median: the switch that all pages have)
    follow_text = "Follows the Sun"
    followed = (
        "The Sun moves through images in RA and Dec: the line is measured where it was drawn on the Sun. Off, it stays at the "
        "same pixels."
    )
    exports = "Save the map with its speeds as a figure for a paper or a talk (Ctrl+S)"
    finds = LINE
    layer_class = LineLayer
    COLORMAPS = {
        AS_MEASURED: ("timeSeries/mapColormap", "viridis"),
        DIFFERENCE: ("timeSeries/differenceColormap", DIVERGING),
        RATIO: ("timeSeries/mapColormap", "viridis"),
    }
    range_tip = "The range from the 1st to the 99th percentile of the map, as far below zero as above for a difference"

    def __init__(self, model):
        self.map = None  # the one shown (a TimeMap): its places in ``length_unit``
        self.length_unit, self.unit = "arcsec", ""  # and its values
        self._mapped = None  # the Track of the images on it
        self._drawn_for = None  # the one that was on screen then
        self._selected = None  # the Speed whose line was clicked last
        self._drags_speed = True  # what the user has a drag over the map do: a speed, else a part of the time
        super().__init__(model, MapPlot())
        plot = self.plot
        self.axis = TimeAxis(self, plot)
        plot.tell, plot.text_of = self._tell, lambda ends: self._speed_said(self._speed_of(ends))
        plot.pointed.connect(self._point_on_image)
        plot.line_drawn.connect(self._take_speed)
        plot.line_clicked.connect(self._select)

    # --------------------------------------------------------- how it is made
    def build_rows(self):
        units, self.unit_buttons = length_choice(self.show_anew)
        self.unit_row = self.rows.add("Unit", units)
        self.build_divide(
            "The values over their median along time, for each place along the line: what stays the same\n"
            "fades. Blank where the median is not above 3 times the noise of an image"
        )
        self._drags, _buttons = choice(
            (
                (True, "Measure a speed", "Drag along a streak on the map: its slope is the speed"),
                (False, "Choose the time", "Drag over the map to see that part of the time, and then to move it.\n"
                                           "The right button takes a part always"),
            ),
            self._choose_drag,
        )
        self.drag_row = self.rows.add("Drag over the map to", self._drags, wide=True)

    def build_blocks(self, column):
        self.speeds = Section("Speeds", aside="")
        self.speed_list = SpeedList(self._remove_speed)
        note = hint(f"{IN_THE_SKY}.")
        note.setToolTip(
            "Along the line, away from its start (0); below zero towards it. The error is that of\n"
            "placing the two ends to a pixel of the map"
        )
        for widget in (self.speed_list, note):
            self.speeds.body.addWidget(widget)
        column.addWidget(self.speeds)
        self.build_colours(column)
        self.width_box = QSpinBox()
        self.width_box.setRange(1, WIDEST)
        self.width_box.setSuffix(" px")
        self.width_box.setAccessibleName("Width of the line")
        self.width_box.setToolTip("How many pixels across the line are averaged: less noise, less detail")
        self.width_box.valueChanged.connect(self._choose_width)
        block = self.build_follow(column, "Line", "line", ("Width", self.width_box))
        self.draw_button = way(
            "Draw another line", self._draw_line,
            "Click the points of another line on the picture, or drag it. One that is cut with\n"
            "the Profile tool counts as well. The points can be dragged there; Ctrl+Z undoes it",
        )
        block.body.addWidget(self.draw_button)

    def possible(self):
        return any(len(track.x) > 1 for track in self.model.tracks)

    def something_follows(self):
        return self.model.subject.line is not None

    def of_what(self):
        return "Along the line" if self.model.subject.line is not None else ""

    def how_to(self):
        others = ". Up and Down go to the next frequency" if len(self.model.chosen) > 1 else ""
        if self.plot.drags_speed:
            return f"Drag along a streak to measure its speed, click to go to an image, scroll to zoom in time{others}"
        return super().how_to() + others

    # ------------------------------------------------------- what is chosen
    @property
    def quantity(self):
        """(Over the median it is a map of its own.)"""
        chosen = self.quantity_box.currentData()
        return RATIO if chosen == AS_MEASURED and self.divided else chosen

    def choose_quantity(self, quantity):
        self.model.divided = quantity == RATIO
        super().choose_quantity(AS_MEASURED if quantity == RATIO else quantity)

    @property
    def kind(self):
        return self.quantity

    @property
    def map_key(self):
        return self.quantity, self.unit

    @property
    def _line(self):
        """The line of the pane (tools/distance_line.DistanceLine), or None."""
        return self.model.pane.distance_line if self.model.pane is not None else None

    @property
    def _track(self):
        return self.model.track_on_screen()

    def _choose_width(self, width):
        if self._line is not None and width != self._line.width:
            self._line.width = width
            self.layer.update()
            self.model.pane.content_changed.emit()

    def _choose_drag(self, speed):
        self._drags_speed = self.plot.drags_speed = speed
        self.changed.emit()

    # ------------------------------------------------- the line on the image
    def layer_put(self, layer):
        layer.pointed.connect(self._point_on_map)

    def _draw_line(self):
        self.step_aside()
        self.layer.draw_line()

    def _point_on_map(self, part):
        """The mouse is on the line on the image, ``part`` of the way along."""
        marks, places = self.plot.marks, self.map.places if self.map is not None else ()
        marks.level = None if part is None or not len(places) else float(places[round(part * (len(places) - 1))])
        marks.update()

    def _point_on_image(self, y):
        """The mouse is that far along the line on the map."""
        if self.layer is not None and not sip.isdeleted(self.layer):
            places = self.map.places if y is not None else (0, 1)
            self.layer.show_dot(None if y is None else float(np.interp(y, places, np.linspace(0, 1, len(places)))))

    # ------------------------------------------------------- the map
    def missing(self):
        missing = super().missing() or self._one_image("time–distance map")
        if missing is not None or self.model.series is None:
            return missing
        if self.model.subject.line is None:
            return Missing(
                "No line yet",
                "Draw one across what moves: the slope of its streak on the map is its speed. A cut made with the "
                "Profile tool counts, too.",
                DRAW, self._draw_line,
            )
        return None

    def has_numbers(self):
        return self.map is not None and bool(np.isfinite(self.map.values).any())

    def _unknown(self):
        """What to say where a map has not a value, or None."""
        track = self._track
        if self.map is None or self.has_numbers() or not self.model.cut.done[track.places].all():
            return None
        if self.model.cut.apart[track.places].all():
            return self.another_size("line", self._draw_line)
        if self.quantity == AS_MEASURED or not np.isfinite(self.model.cut.along[track.places]).any():
            return Missing(
                "Nothing along this line", "The images have no values there: it is off them, or they are blank.", DRAW, self._draw_line
            )
        why = {
            DIFFERENCE: ("No difference here", "No two images that follow one another have a value at the same place along this line."),
            RATIO: (
                "Nothing to divide by", "Along this line the median is nowhere above 3 times the noise of an image.",
            ),
        }
        return Missing(*why[self.quantity], "Show it as measured", lambda: self.choose_quantity(AS_MEASURED))

    def _find_map(self):
        """The TimeMap of the images at the frequency shown, and what its
        lengths and its values are in."""
        model, cut, track = self.model, self.model.cut, self._track
        self.map, self.length_unit, self.unit, self._doubles = None, "arcsec", "", 0
        if self._missing or cut is None or cut.scale is None or track is None:
            return
        distance, unit, radius = cut.scale
        unit_of_values = model.unit_of(cut)
        in_kelvin = model.in_kelvin(unit_of_values)
        known = np.isfinite(cut.kelvin) if in_kelvin else cut.units == unit_of_values
        known = known[track.places] & np.isfinite(cut.along[track.places]).any(axis=1)
        (track,) = (self._mapped,) = self.one_a_time([track], [known])
        values, noise, self.unit = cut.along[track.places], cut.noise[track.places], unit_of_values
        if in_kelvin:
            kelvin = cut.kelvin[track.places]
            values, noise, self.unit = values * kelvin[:, np.newaxis].astype(np.float32), noise * kelvin, "K"
        elif len(cut.common) > 1:
            others = cut.units[track.places] != self.unit
            values[others] = noise[others] = np.nan
        shown = model.places_in(track)
        values = shown_as(self.quantity, values, noise, track.gaps, slice(shown.start, shown.stop))
        if self.quantity == RATIO:
            self.unit = ""
        self.length_unit = show_length_unit(self.unit_buttons, unit == "arcsec" and radius is not None)
        if unit == "px":
            self.length_unit = unit
        self.map = TimeMap(*spans(track.x, track.gaps), distance * self._per_length, values)
        self.levels = self.ranges.get(self.map_key) or usual_range(self.quantity, values[shown.start : shown.stop])

    @property
    def _radius(self):
        """The Sun's, in arcsec, if the line's distances are too; or None."""
        scale = self.model.cut.scale if self.model.cut is not None else None
        return scale[2] if scale is not None and scale[1] == "arcsec" else None

    @property
    def _per_length(self):
        """How many of ``length_unit`` there are to an arcsec, or a pixel."""
        return in_unit(self.length_unit, self._radius)

    def draw(self):
        model, plot, line = self.model, self.plot, self._line
        model.put_line()
        self._find_map()
        track = self._drawn_for = self._track
        plot.step = usual_step(track.x, track.gaps) if track is not None else 0.0
        plot.drags_speed = model.timed and self._drags_speed
        plot.name_values("Distance along the line", self.length_unit, False)
        plot.getAxis("bottom").numbered = not model.timed
        plot.name_axis(self.axis.name())
        plot.name_colours(self.colours_name, self.unit)
        plot.show_map(self.map, self.levels, self.colours, model.whole, model.part or model.whole)
        self.show_colours()
        self.width_box.blockSignals(True)
        self.width_box.setValue(line.width if line is not None else 1)
        self.width_box.blockSignals(False)
        # (off the images, or without the Sun's radius, there is one unit; until an image is measured
        # the row is there as for most: what is under it does not move then)
        cut = model.cut
        waits = cut is None or cut.scale is None and not cut.done.any()
        if waits:
            show_length_unit(self.unit_buttons, True)
        self.rows.show_row(
            self.unit_row, waits or self.map is not None and self.length_unit != "px" and self._radius is not None
        )
        self.rows.show_row(self.divide_row, self.quantity != DIFFERENCE)
        for widget in (self.drag_row, self._drags):
            widget.setVisible(model.timed)
        self._show_follow()
        self._show_speeds()
        self.move()

    def _said_of_follow(self, _on):
        """(Of the line: how long it is, and how wide.)"""
        if self.map is None:
            return ""
        wide = self._line.width if self._line is not None else 1
        return f"{self._length(self.map.places[-1])} long" + (f", {wide} px wide" if wide > 1 else "")

    def _length(self, value):
        """A distance along the line, with its unit."""
        return f"{value:,.{3 if self.length_unit == RSUN else 0}f} {self.length_unit}"

    def move(self):
        """Another image is on screen: with it its line and, if it is of another
        frequency, the map of that."""
        if self._track is not self._drawn_for:
            self.show_anew()
            return
        self.model.put_line()
        self.axis.mark_on_screen()

    def show_values(self, where="", at=None):
        """(The map says what there is at the image on screen.)"""

    def _tell(self, x, y):
        image, at = self.map.at(x, y)
        if image is None:
            return None
        value = self.value_text(self.map.values[image, at])
        return MapReading(x, y, self.axis.title_at(self._mapped.x[image]), (
            ("Distance", self._length(y)), ("Value", f"{value} {self.unit}".rstrip()),
        ))

    # ------------------------------------------------------- the speeds
    @property
    def _speeds(self):
        """The speeds on the map shown."""
        track = self._track
        return self._speeds_on([track]) if track is not None else []

    def _speeds_on(self, tracks):
        """Those on the maps of the images on ``tracks``. (The line stays for
        the next folder; what was read of the images of one is not theirs.)"""
        model, line = self.model, self._line
        if line is None or not model.timed:
            return []
        maps = {(track.frequency, model.images_of(track)) for track in tracks}
        return [speed for speed in line.speeds if (speed.frequency, speed.images) in maps]

    def _speed_of(self, ends):
        """The Speed of a line with those ends on the map, or None: no time
        goes by along it."""
        (x1, y1), (x2, y2) = sorted(ends)
        if not x2 > x1:
            return None
        plot, scale = self.plot, 1 / self._per_length
        box, view, reach = plot.getViewBox(), plot.in_sight, self.map.reach
        steps = (
            max(plot.step, (view[1] - view[0]) / max(box.width(), 1)),
            max(usual_step(self.map.places), (reach[1] - reach[0]) / max(box.height(), 1)) * scale,
        )
        track = self._track
        return Speed(track.frequency, (x1, y1 * scale), (x2, y2 * scale), steps, self.model.images_of(track))

    def _speed_said(self, speed):
        """"742 ± 31 km/s"."""
        if speed is None:
            return ""
        if self._radius is None and self.length_unit == "px":
            return speed_text(speed.value, speed.error, None).replace("″/s", "px/s")
        return speed_text(speed.value, speed.error, self._radius)

    def _take_speed(self, which, ends):
        """A line was dragged on the map: a new one, or one there was."""
        speed, speeds = self._speed_of(ends), self._line.speeds
        if speed is not None:
            if which is None:
                speeds.append(speed)
            else:
                speeds[speeds.index(self._speeds[which])] = speed
            self._selected = speed
        self.show_anew()

    def _select(self, which):
        self._selected = self._speeds[which]
        self._show_speeds()

    def _remove_speed(self, which):
        self._line.speeds.remove(self._speeds[which])
        self.show_anew()

    def take_key(self, key):
        if key in (Qt.Key_Delete, Qt.Key_Backspace) and self._selected in self._speeds:
            self._remove_speed(self._speeds.index(self._selected))
            return True
        return False

    def _show_speeds(self):
        """The speeds of this map, on it and in the list."""
        speeds, scale, radius = self._speeds if self.map is not None else [], self._per_length, self._radius
        streaks, rows = [], []
        for number, speed in enumerate(speeds, 1):
            said, name = self._speed_said(speed), str(number) if len(speeds) > 1 else ""
            streaks.append(Streak(tuple((x, y * scale) for x, y in (speed.start, speed.end)), name, said))
            rows.append((name, said, told_otherwise(speed.value, speed.error, radius) if radius else ""))
        self.plot.show_streaks(streaks, speeds.index(self._selected) if self._selected in speeds else None)
        self.speed_list.show_speeds(rows)
        self.speeds.setVisible(bool(speeds))

    # ------------------------------------------------- what of it is written down
    @property
    def data_kinds(self):
        """The map, and the speeds if there are any."""
        return (MAP_CSV, SPEEDS_CSV) if self._all_speeds else (MAP_CSV,)

    @property
    def _all_speeds(self):
        """The speeds along this line, on the maps of all frequencies."""
        return self._speeds_on(self.model.tracks)

    @property
    def copies(self):
        what = "the speeds" if self._all_speeds else "the numbers of the map"
        return f"Copy {what}, to paste them into a spreadsheet (Ctrl+C)"

    @property
    def saves(self):
        return f"Save the map{' or the speeds' if self._all_speeds else ''} as a table (CSV)"

    def shown_images(self):
        """(Of the map alone.)"""
        track = self._track
        return len(self.model.places_in(track)), self.model.facts_of([track])

    def stem(self):
        track = self._track
        return "_".join([super().stem(), *(track.name.lower().split() if len(self.model.tracks) > 1 else ())])

    def sheet_of(self, kind):
        return self._speeds_sheet() if kind is SPEEDS_CSV else self._map_sheet()

    def sheet(self, all_quantities=False):
        return self._speeds_sheet() if self._all_speeds else self._map_sheet()

    def _said_of_line(self):
        """Where the line is, how wide, and what its distances are."""
        model, job = self.model, self.model.line_job()
        points = [f"({x:.7g}, {y:.7g})" for x, y in job.line]
        follows = "moved with the Sun" if model.follow and not model.why_not_follow() else "at the same pixels in every image"
        across = f"the mean over {job.width} pixels across it" if job.width > 1 else "one pixel wide"
        on = model.drawn_on(model.subject.line.drawn)
        said = [
            f"Line: from pixel {points[0]} to {' to '.join(points[1:])} of {on}, {across}, {follows}",
            f"Distances: along the line from its first point, in {'solar radii' if self.length_unit == RSUN else self.length_unit}",
        ]
        if self._radius is not None:
            said.append(f"The Sun's radius there: {self._radius:.2f} arcsec, 695,700 km")
        return said

    def _map_sheet(self):
        """A row for each image shown, in time, and a column for each distance."""
        track, shown = self._mapped, self.model.places_in(self._mapped)
        places = track.places[shown.start : shown.stop].tolist()
        values = self.map.values[shown.start : shown.stop]
        head = [*self.said_first(()), *self._said_of_line(), f"Map: {self.quantities[self.quantity][0].lower()}"]
        if self.quantity == DIFFERENCE:
            head.append("Each image less the one before it, and nothing where images are missing between them")
        if self.quantity == RATIO:
            head.append("Each value over the median of the images here at that distance, where that is above 3 times their noise")
        head += filter(None, [self.left_out()])
        head.append(f"Units: {self.unit or 1}. The name of a column is its distance")
        head += [f"Speed {line}" for line in self._speeds_said()]
        columns = [Column(f"{place:.7g}", f"{place:.7g}", column) for place, column in zip(self.map.places, values.T)]
        said = self.said_of_tables([("The line", self.model.cut)], places)
        return Sheet((*head, *said), (*self.image_columns(places, self.model.cut.frames), *columns))

    def _speeds_said(self):
        """Each of the speeds on the map, for the head of a file."""
        for number, speed in enumerate(self._speeds, 1):
            when = " to ".join(iso_time(x) for x, _y in (speed.start, speed.end))
            yield f"{number}: {self._speed_said(speed)} in the plane of the sky, {when} UTC"

    def _speeds_sheet(self):
        speeds, scale, radius, frames = self._all_speeds, self._per_length, self._radius, self.model.cut.frames
        # (of cubes of channels that of the plane shown, which the first of them has not)
        shown = {
            track.frequency: next((frames[place].frequency for place in track.places.tolist() if place in frames), track.frequency)
            for track in self.model.tracks
        }
        per_second, unit = (695700 / radius, "km/s") if radius else (1.0, f"{self.model.cut.scale[1]}/s")
        name, length = unit.replace("/", "_"), "rsun" if self.length_unit == RSUN else self.length_unit.lower()
        numbers = [
            ("start_" + length, f"Start ({self.length_unit})", [speed.start[1] * scale for speed in speeds]),
            ("end_" + length, f"End ({self.length_unit})", [speed.end[1] * scale for speed in speeds]),
            ("speed_" + name, f"Speed ({unit})", [speed.value * per_second for speed in speeds]),
            (f"speed_{name}_error", f"Error ({unit})", [speed.error * per_second for speed in speeds]),
        ]
        if radius:
            numbers += [
                ("speed_rsun_min", f"Speed ({RSUN}/min)", [speed.value * 60 / radius for speed in speeds]),
                ("speed_rsun_min_error", f"Error ({RSUN}/min)", [speed.error * 60 / radius for speed in speeds]),
            ]
        head = [
            *self.said_first(()), *self._said_of_line(),
            "Speeds: in the plane of the sky (projected), along the line away from its first point; below zero towards it",
            "Errors: of placing the two ends of a speed's line to a pixel of the map",
        ]
        return Sheet(tuple(head), (
            Column("frequency_mhz", "Frequency (MHz)", np.array([(shown[speed.frequency] or np.nan) / 1e6 for speed in speeds])),
            Column("start_utc", "Start (UTC)", [iso_time(speed.start[0]) for speed in speeds]),
            Column("end_utc", "End (UTC)", [iso_time(speed.end[0]) for speed in speeds]),
            *(Column(name, title, np.array(values)) for name, title, values in numbers),
        ))

    @property
    def colours_name(self):
        """What the colours of the map stand for."""
        return {
            AS_MEASURED: product_title(self.model.subject.settings.stokes)
            or ("Brightness temperature" if self.unit == "K" else "Brightness"),
            DIFFERENCE: "Change since the image before",
            RATIO: "Value / median",
        }[self.quantity]

    def drawing(self, dark=False):
        plot, name = self.plot, self.colours_name
        return MapDrawing(
            self.map, plot.in_sight, self.axis.name(), plot.values_label, f"{name} ({self.unit})" if self.unit else name,
            self.levels, there_is(self.colormaps[self.quantity]), plot.streaks, timed=self.model.timed,
        )
