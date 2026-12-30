"""
Where the region is that the page Measure tells of, and how large: fields to
read it in and to type it, on the sky or in pixels of the image, which shows
what is typed before it holds.
"""

import math

import numpy as np
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QActionGroup, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QVBoxLayout, QWidget

from ..coordinates.sky_grid import turned
from ..processing.layer_geometry import radec_system
from ..processing.region_files import degrees_text, hours_text
from ..processing.regions import region_pixels
from ..ui.controls import Choice
from ..ui.styles import CONTROL_HEIGHT, SPACE_S, SPACE_XS, set_tone
from ..ui.typed_position import angle_in, both_in, number_in, wrong_year
from ..ui.widgets import inline_unit, take_comma
from .region_commands import region_image

# What the place is given in, and the names of its two coordinates
FRAMES = {"radec": "RA/Dec", "solar": "Solar XY", "pixels": "Pixels"}
NAMES = {"radec": ("RA", "Dec"), "solar": ("Solar X", "Solar Y"), "pixels": ("X", "Y")}
SAID = {
    "radec": ("RA is written as 23:19:49.6 or in degrees", "Dec is written as −4:08:42.7 or in degrees"),
    "solar": ("Solar X is a number (arcsec)", "Solar Y is a number (arcsec)"),
    "pixels": ("X is a number (pixels, counted from 0)", "Y is a number (pixels, counted from 0)"),
}
SIZES = ("Width is a number above 0", "Height is a number above 0", "Angle is a number (degrees)")
TIPS = (
    "Of its middle. A position copied elsewhere can be pasted here: it fills both fields",
    "Of its middle",
    "Along the region, as it is turned",
    "Across the region, as it is turned",
    "How far it is turned on the image, anticlockwise",
)


class _Field(QLineEdit):
    """A field that keeps the number it was filled with for as long as its
    text, which has fewer digits, is left as it was written."""

    _value, _written, _long = None, "", 0

    def fill(self, value, text):
        self._value, self._written = value, text
        if text != self.text():
            self.setText(text)
            self.setCursorPosition(0)

    def setText(self, text):
        super().setText(text)
        self._long = len(text)

    def pasted(self):
        """Whether the last change was a text pasted: more than was typed."""
        before, self._long = self._long, len(self.text())
        return self._long > before + 1

    def is_changed(self):
        return self.text().strip() != self._written

    def said(self, read):
        return read(self.text().strip().replace("−", "-")) if self.is_changed() else self._value

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:  # (the window's own is for what is on the picture)
            self.parentWidget().put_back()
            return
        super().keyPressEvent(event)


class RegionPlace(QWidget):
    """The place, the size and the angle of the selected region of ``pane``.
    What is typed is set with Enter or on leaving the field, as one step of the
    history; Esc takes it back. The fields begin ``fields_at`` pixels from the
    left."""

    def __init__(self, pane, fields_at):
        super().__init__()
        self._pane, self._layer = pane, None
        self._region = self._image = None
        self._image_of = None  # the image (its values) that _image is of
        self._was = self._place = None  # middle, size (pixels of the image) and angle: as they are, and as typed
        self._wanted = None  # the coordinates the user has chosen, if not those of the image
        self._late = False  # (the region changed while this was out of sight)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_XS)
        head = QHBoxLayout()
        head.setSpacing(0)
        title = QLabel("Place and size")
        title.setObjectName("Label")
        head.addWidget(title)
        head.addStretch()
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        group = QActionGroup(self)
        self.frames = {}
        for frame, text in FRAMES.items():
            action = self.frames[frame] = menu.addAction(text)
            action.setCheckable(True)
            group.addAction(action)
            action.triggered.connect(lambda _on, frame=frame: self.give_in(frame))
        self.frame_choice = Choice(menu=menu)
        self.frame_choice.setToolTip("What the place is given in")
        self.frame_choice.setAccessibleName("Coordinates of the place")
        head.addWidget(self.frame_choice)
        layout.addLayout(head)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(0)
        grid.setVerticalSpacing(SPACE_XS)
        grid.setColumnMinimumWidth(0, fields_at)
        grid.setColumnStretch(1, 1)
        self.fields, self._labels, self._units = [], [], []
        for row, (name, tip) in enumerate(zip(("", "", "Width", "Height", "Angle"), TIPS)):
            field, label = _Field(), QLabel(name)
            label.setObjectName("Label")
            label.setBuddy(field)
            field.setToolTip(tip)
            field.setAccessibleName(name)
            field.setMinimumHeight(CONTROL_HEIGHT)
            field.textEdited.connect(self._typed)
            field.editingFinished.connect(self._leave)
            field.returnPressed.connect(self._enter)
            grid.addWidget(label, row, 0)
            grid.addWidget(field, row, 1)
            self.fields.append(field)
            self._labels.append(label)
            self._units.append(inline_unit(field, "°" if name == "Angle" else "px") if name else None)
        take_comma(*self.fields[2:])  # (in the first two it may be between the coordinates)
        layout.addLayout(grid)
        self.problem = QLabel()
        self.problem.setObjectName("Hint")
        self.problem.setWordWrap(True)
        self.problem.setContentsMargins(fields_at, 0, 0, 0)
        set_tone(self.problem, "error")
        self.problem.hide()
        layout.addWidget(self.problem)
        layout.addSpacing(SPACE_S - SPACE_XS)

    # ------------------------------------------------------- what it is about
    def show_region(self):
        """The region selected, or the image, is another, or it was moved: what
        is typed meanwhile is of something that is no longer there."""
        self._late = not self.isVisible()
        if self._late:
            return
        pane = self._pane
        region = pane.selected_region
        if region is None or region.away or pane.current_image_data is None:
            self._region = None
            return
        self._region, self._layer = region, pane._region_layer
        if self._image_of is not pane.current_image_data:
            self._image_of, self._image = pane.current_image_data, region_image(pane)
            for frame, action in self.frames.items():
                why = self._image.without(frame)
                action.setEnabled(not why)
                action.setToolTip(f"The image {why}" if why else f"Give its place in {FRAMES[frame]}")
        self._fill()

    def showEvent(self, event):
        super().showEvent(event)
        if self._late:
            self.show_region()

    @property
    def frame(self):
        """What the place is given in: as the image shows it, unless the user
        has chosen another that the image has."""
        if self._wanted is not None and not self._image.without(self._wanted):
            return self._wanted
        return "pixels" if self._image.place is None else self._image.place.kind

    def give_in(self, frame):
        self._wanted = frame
        self._fill()

    @property
    def _to_2000(self):
        """What makes RA/Dec of 2000 of those that the image has (a matrix), as those of 1950 of an
        old one, which the pointer and the axes show too; None if they are that."""
        place = self._image.place
        return place.equinox if place is not None and place.kind == "radec" else None

    @property
    def _system(self):
        """What the RA/Dec here are of: of an image in these its own, else J2000."""
        pane, place = self._pane, self._image.place
        if place is None or place.kind != "radec":
            return "J2000"
        return radec_system(pane._cached_fits_header, pane._cached_csys_record)

    def _scales(self, angle):
        """The size of a pixel (arcsec, or 1 in pixels) along and across a
        region turned by ``angle``."""
        if self.frame == "pixels":
            return 1.0, 1.0
        turn = math.radians(angle)
        steps = self._image.steps(self._image.own_frame)
        return tuple(
            float(np.linalg.norm(steps @ way))
            for way in ([math.cos(turn), math.sin(turn)], [-math.sin(turn), math.cos(turn)])
        )

    # --------------------------------------------------------- the fields
    def show_held(self, corners, angle):
        """The mouse has the region there."""
        if self._region is not None and not self._late:
            self._fill(corners, angle)

    def _fill(self, corners=None, angle=None):
        """Write where the region is in the fields, in the coordinates chosen;
        or where it is held."""
        frame = self.frame
        x1, y1, x2, y2 = corners or self._region.corners
        x, y, width, height, angle = self._was = self._place = (
            (x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1, self._region.angle if angle is None else angle
        )
        self.frames[frame].setChecked(True)
        lon, lat = (x, y) if frame == "pixels" else (float(v) for v in self._image.sky(frame, x, y))
        if frame == "radec" and self._to_2000 is not None:
            lon, lat = turned(lon, lat, self._to_2000.T)
        year = f" ({self._system})" if frame == "radec" and self._system not in ("J2000", "ICRS") else ""
        self.frame_choice.setText(FRAMES[frame] + year)
        along, across = self._scales(angle)
        # To about a hundredth of a pixel
        decimals = 2 if frame == "pixels" else max(0, math.ceil(-math.log10(min(along, across) / 100)))
        if frame == "radec":
            texts = hours_text(lon, decimals, "::"), degrees_text(lat, decimals, "::").removeprefix("+")
        else:
            if frame == "solar":
                lon, lat = ((v + 180) % 360 - 180 for v in (lon, lat))
                lon, lat = lon * 3600, lat * 3600
            texts = tuple(f"{round(v, decimals) + 0.0:.{decimals}f}" for v in (lon, lat))  # (no "-0")
        for label, field, name in zip(self._labels, self.fields, NAMES[frame]):
            label.setText(name)
            field.setAccessibleName(name)
        for unit in self._units[2:4]:
            unit.setText("px" if frame == "pixels" else "″")
        # (turned half a turn, either shape is the same: over -90 to 90°)
        turn = f"{90 - (90 - angle) % 180:.2f}".rstrip("0").rstrip(".")
        sizes = f"{width * along:.{decimals}f}", f"{height * across:.{decimals}f}"
        for field, value, text in zip(
            self.fields, (lon, lat, width * along, height * across, angle), (*texts, *sizes, turn)
        ):
            field.fill(value, text)
        self._say_wrong(None)

    def _typed(self):
        """The fields say another place: shown on the image, if it is one."""
        self._pane.page.player.stop()  # (it is of the image on screen)
        field = self.sender()
        position = both_in(field.text()) if field in self.fields[:2] and field.pasted() else None
        if position is not None and self._region is not None:
            wrong = wrong_year(field.text(), self._system if self.frame == "radec" else FRAMES[self.frame])
            if wrong:
                self._say_wrong(field, wrong)
                return
        if position is not None:  # (as Copy coordinates has it: both fields)
            for one, text in zip(self.fields, position):
                one.setText(text)
        if self._region is None:
            return
        try:
            self._place = self._read(self.frame)
        except ValueError as problem:
            self._say_wrong(field, str(problem))
            return
        corners, angle = self._corners(), self._place[4]
        held = region_pixels(self._region.shape, corners, angle, self._pane.current_image_data.shape)
        self._say_wrong(field if held is None else None, "" if held else "No pixel of the image is in it")
        self._layer.edited = self._region, corners, angle
        self._layer.refresh()
        self._pane.region_held()

    def _say_wrong(self, field, problem=""):
        """What is wrong with what ``field`` says, under it; None: nothing is."""
        for one in self.fields:
            if one.property("tone") or one is field:
                set_tone(one, "error" if one is field else None)
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))

    def _read(self, frame):
        """The place the fields say; ValueError, with what is wrong."""
        said = *SAID[frame], *SIZES
        reads = [number_in] * 5
        if frame == "radec":
            reads[:2] = (lambda text: angle_in(text, True)), (lambda text: angle_in(text, False))
        values = []
        for index, (field, read) in enumerate(zip(self.fields, reads)):
            try:
                values.append(field.said(read))
            except Exception as e:  # (astropy has many of its own)
                raise ValueError(said[index]) from e
            if index in (2, 3) and not values[-1] > 0:
                raise ValueError(said[index])
        lon, lat, width, height, angle = values
        if frame != "pixels":
            scale = 3600 if frame == "solar" else 1
            if frame == "radec" and abs(lat) > 90:
                raise ValueError(said[1])
            if frame == "radec" and self._to_2000 is not None:
                lon, lat = turned(lon, lat, self._to_2000)
            lon, lat = (float(v) for v in self._image.pixels(frame, lon / scale, lat / scale))
            if not (math.isfinite(lon) and math.isfinite(lat)):
                raise ValueError("The image does not reach there")
        along, across = self._scales(angle)
        return lon, lat, width / along, height / across, 180 - (180 - angle) % 360

    def _corners(self):
        if self._place == self._was:
            return self._region.corners
        x, y, width, height, _angle = self._place
        return x - width / 2, y - height / 2, x + width / 2, y + height / 2

    def begin(self):
        """The keys go into the first field."""
        self.fields[0].setFocus()
        self.fields[0].selectAll()

    # ------------------------------------------------------------- and set
    def _enter(self):
        """Enter, which sets what is typed as leaving the field does: something
        wrong has the keys, to be mended, and not the picture (core/keys_home.py)."""
        wrong = next((field for field in self.fields if field.property("tone") == "error"), None)
        if wrong is not None:
            wrong.setFocus()

    def _leave(self):
        """The field is left: what is typed holds, unless it is no place."""
        if self._region is None or not any(field.is_changed() for field in self.fields):
            return
        if not self.problem.isHidden():
            if not any(field.hasFocus() for field in self.fields):
                self._drop()
            return
        region, corners, angle = self._region, self._corners(), self._place[4]
        self._layer.edited = None
        self._pane.edit_region(region, corners, angle)
        self._fill()  # (as it is written: "10,5" is 10.50)

    def _drop(self):
        """The region is where it was."""
        self._layer.edited = None
        self._layer.refresh()
        self._pane.region_held()
        self._fill()

    def put_back(self):
        """Esc in one of the fields."""
        if self._region is not None:
            self._drop()
        self._pane.canvas.setFocus()
