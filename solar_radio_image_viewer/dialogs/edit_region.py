"""
"Edit region": the name of a region, where it is and how large, typed, on the
sky or in pixels of the image, which shows it meanwhile.
"""

import math
import re

import numpy as np
from PyQt5.QtWidgets import QButtonGroup, QDialog, QLabel, QLineEdit, QPushButton

from ..processing.region_files import degrees_text, hours_text
from ..processing.regions import region_pixels, statistics
from ..tools.roi_stats import LONGEST_NAME, free_name
from ..ui.styles import set_hand_cursor, set_tone
from ..ui.widgets import button_bar, dialog_layout, inline_unit, segmented, take_comma, with_point
from .form import field_label, form_block, readable_number

# What the place is typed in, and the names of its two coordinates
FRAMES = {"radec": "RA/Dec", "solar": "Solar XY", "pixels": "Pixels"}
NAMES = {"radec": ("RA", "Dec"), "solar": ("Solar X", "Solar Y"), "pixels": ("X", "Y")}
SAID = {
    "radec": ("RA is written as 23:19:49.6 or in degrees", "Dec is written as -4:08:42.7 or in degrees"),
    "solar": ("Solar X is a number (arcsec)", "Solar Y is a number (arcsec)"),
    "pixels": ("X is a number (pixels, counted from 0)", "Y is a number (pixels, counted from 0)"),
}
_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
# Between the two coordinates of a position pasted as one text (a comma between
# digits may be the decimal sign), and the frame that may be named before them
_BETWEEN = re.compile(r"\s*[;\t]\s*|,\s+|,(?=[+-]|\d+[:hd°])|(?<=[\d.smd″\"])\s+(?=[+-])")
_FRAME = re.compile(r"\s*(J2000|ICRS|FK5)\s+", re.IGNORECASE)


def _number(text):
    """The one number in ``text``, which may name its unit."""
    (found,) = _NUMBER.findall(with_point(text, 0)[0])
    return float(found)


def _sky_angle(text, hours):
    """The degrees that ``text`` says: "23:19:49.6", "23h19m49.6s" or "23 19
    49.6" (``hours``, else degrees), or a number of degrees."""
    from astropy.coordinates import Angle

    if "." not in text:  # (a comma is the decimal sign: nothing here goes into the thousands)
        text = text.replace(",", ".")
    if _NUMBER.fullmatch(text):
        return float(text)
    return float(Angle(text, unit="hourangle" if hours else "deg").deg)


def _pair(text):
    """The two coordinates of a position in one ``text``, or None."""
    parts = _BETWEEN.split(_FRAME.sub("", text.replace("−", "-"), count=1).strip())
    return parts if len(parts) == 2 and all(parts) else None


class _Field(QLineEdit):
    """A field that keeps the number it was filled with for as long as its
    text, which has fewer digits, is left as it was written."""

    def fill(self, value, text):
        self._value, self._written = value, text
        self.setText(text)
        self.setCursorPosition(0)

    def setText(self, text):
        super().setText(text)
        self._long = len(text)

    def pasted(self):
        """Whether the last change was a text pasted: more than was typed."""
        before, self._long = self._long, len(self.text())
        return self._long > before + 1

    def said(self, read):
        text = self.text().strip()
        return self._value if text == self._written else read(text.replace("−", "-"))


class EditRegionDialog(QDialog):
    """Edits the selected region of ``pane``, on what it shows (``image``, a
    region_files.Image), as one step of its history."""

    def __init__(self, parent, pane, image):
        super().__init__(parent)
        self._pane, self._image, self._region = pane, image, pane.selected_region
        self._layer = pane._region_layer
        x1, y1, x2, y2 = self._region.corners
        # Its middle, its size (pixels of the image shown) and its angle: as it is, and as typed
        self._was = self._place = ((x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1, self._region.angle)
        self.setWindowTitle("Edit region")
        layout = dialog_layout(self)
        grid = form_block(layout, pairs=2, longest="Solar X")

        self.name_edit = QLineEdit(self._region.name)
        self.name_edit.setMaxLength(LONGEST_NAME)
        self.name_edit.setToolTip("What it is called on the image, in tables, sessions and region files")
        grid.addWidget(field_label("Name"), 0, 0)
        grid.addWidget(self.name_edit, 0, 1, 1, 3)

        self.frame_buttons, group = {}, QButtonGroup(self)
        for frame, text in FRAMES.items():
            button = self.frame_buttons[frame] = QPushButton(text)
            button.setCheckable(True)
            why = "" if frame == "pixels" else image.without(frame)
            button.setEnabled(not why)
            button.setToolTip(f"The image {why}" if why else f"Type its place in {text}")
            button.clicked.connect(self._fill)
            group.addButton(button)
        kind = "pixels" if image.place is None else image.place.kind
        self.frame_buttons[kind].setChecked(True)
        grid.addWidget(field_label("Given in"), 1, 0)
        row = segmented(self.frame_buttons.values())
        grid.addWidget(row, 1, 1, 1, 3)

        self.fields, self._labels, self._units = [], [], []
        tips = (
            "Of its middle", "Of its middle", "Along the region, as it is turned", "Across the region, as it is turned",
            "How far it is turned on the image, anticlockwise",
        )
        for index, (name, tip) in enumerate(zip(("", "", "Width", "Height", "Angle"), tips)):
            edit, label = _Field(), field_label(name)
            edit.setToolTip(tip)
            edit.textEdited.connect(self._typed)
            edit.setMinimumWidth(edit.fontMetrics().horizontalAdvance("23:19:49.6391") + 24)
            grid.addWidget(label, 2 + index // 2, index % 2 * 2)
            grid.addWidget(edit, 2 + index // 2, index % 2 * 2 + 1)
            self.fields.append(edit)
            self._labels.append(label)
            self._units.append(inline_unit(edit, "°" if name == "Angle" else "px") if name else None)
        take_comma(*self.fields[2:])  # (in the first two it may be between the coordinates)
        self.found_label = QLabel()
        layout.addWidget(self.found_label)

        bar, buttons = button_bar(primary=("Set", self._set), secondary=("Cancel", self.reject))
        self.set_button = buttons["Set"]
        layout.addWidget(bar)
        set_hand_cursor(self)
        self._fill()
        self.setMinimumSize(self.sizeHint())

    @property
    def frame(self):
        return next(frame for frame, button in self.frame_buttons.items() if button.isChecked())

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
    def _fill(self):
        """Write the place in the fields, in the coordinates chosen."""
        frame, (x, y, width, height, angle) = self.frame, self._place
        lon, lat = (x, y) if frame == "pixels" else (float(v) for v in self._image.sky(frame, x, y))
        along, across = self._scales(angle)
        # To about a hundredth of a pixel
        decimals = 2 if frame == "pixels" else max(0, math.ceil(-math.log10(min(along, across) / 100)))
        if frame == "radec":
            texts = hours_text(lon, decimals, "::"), degrees_text(lat, decimals, "::").removeprefix("+")
        else:
            if frame == "solar":
                lon, lat = ((v + 180) % 360 - 180 for v in (lon, lat))
                lon, lat = lon * 3600, lat * 3600
            texts = f"{lon:.{decimals}f}", f"{lat:.{decimals}f}"
        for label, name in zip(self._labels, NAMES[frame]):
            label.setText(name)
        for unit in self._units[2:4]:
            unit.setText("px" if frame == "pixels" else "″")
        self.fields[0].fill(lon, texts[0])
        self.fields[1].fill(lat, texts[1])
        self.fields[2].fill(width * along, f"{width * along:.{decimals}f}")
        self.fields[3].fill(height * across, f"{height * across:.{decimals}f}")
        # (turned half a turn, either shape is the same: over -90 to 90°)
        self.fields[4].fill(angle, f"{90 - (90 - angle) % 180:.2f}".rstrip("0").rstrip("."))
        self._show()

    def _typed(self):
        """The fields say another place: shown on the image, if it is one."""
        field = self.sender()
        position = _pair(field.text()) if field in self.fields[:2] and field.pasted() else None
        if position is not None:  # (as Copy coordinates has it: both fields)
            for field, text in zip(self.fields, position):
                field.setText(text)
        try:
            self._place = self._read(self.frame)
        except ValueError as problem:
            self._show(str(problem))
        else:
            self._show()

    def _read(self, frame):
        """The place the fields say; ValueError, with what is wrong."""
        said = [*SAID[frame], "Width is a number above 0", "Height is a number above 0", "Angle is a number (degrees)"]
        reads = [_number] * 5
        if frame == "radec":
            reads[:2] = (lambda text: _sky_angle(text, True)), (lambda text: _sky_angle(text, False))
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

    def _show(self, problem=""):
        """What is in the region where it is typed to be, here and on the
        image; or what is wrong with what is typed."""
        corners, angle, data = self._corners(), self._place[4], self._pane.current_image_data
        text = problem
        if not problem:
            self._layer.edited = self._region, corners, angle
            self._layer.refresh()
            held = region_pixels(self._region.shape, corners, angle, data.shape)
            if held is None:
                problem = text = "No pixel of the image is in it"
            else:
                (x1, x2, y1, y2), inside = held
                found, _measured = statistics(data[x1:x2, y1:y2][inside])
                unit = self._pane.value_unit()
                count = int(inside.sum())
                text = f"{count:,} pixel{'s' * (count != 1)} · mean {readable_number(found['Mean'], 5)}{unit and ' ' + unit}"
        self.found_label.setText(text)
        set_tone(self.found_label, "error" if problem else None)
        self.set_button.setEnabled(not problem)
        self.set_button.setToolTip(
            "What is typed is no place on this image" if problem else "Have the region as typed here; Ctrl+Z takes it back"
        )

    def _set(self):
        self.accept()  # (the window is done with, before the work)
        others = [region.name for region in self._pane.regions if region is not self._region]
        self._pane.edit_region(
            self._region, self._corners(), self._place[4], name=free_name(self.name_edit.text(), others)
        )

    def done(self, result):
        self._layer.edited = None
        self._layer.refresh()
        super().done(result)
