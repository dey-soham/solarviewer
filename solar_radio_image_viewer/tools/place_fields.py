"""
Fields for a place on an image, typed or pasted, in the coordinates of its axes
or in pixels: an annotation has them on its card, and a profile's cut.
"""

import math

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLineEdit, QWidget

from ..processing.layer_geometry import radec_system
from ..processing.region_files import degrees_text, hours_text
from ..processing.sky_view import in_degrees, pixel_scales, unit_scales, wcs_kind
from ..ui.styles import SPACE_S, set_tone
from ..ui.typed_position import angle_in, both_in, number_in, wrong_year
from ..ui.widgets import inline_unit

# The names of the two coordinates of a place, by the frame of the axes, and how
# each is written
NAMES = {
    "radec": ("RA", "Dec"), "solar": ("Solar X", "Solar Y"), "degrees": ("Longitude", "Latitude"), "pixels": ("X", "Y"),
}
WRITTEN = {
    "radec": ("written as 23:19:49.6, or in degrees", "written as -4:08:42.7, or in degrees"),
    "solar": ("a number, in arcsec",) * 2,
    "degrees": ("a number, in degrees",) * 2,
    "pixels": ("a number, in pixels of the image, counted from 0",) * 2,
}
FRAMES = {"radec": "RA/Dec", "solar": "Solar XY", "degrees": "Degrees", "pixels": "Pixels"}
STEPS = {Qt.Key_Up: 1, Qt.Key_Down: -1}
# So many pixels beside an image nothing belongs to it any more: a slip of the keys. (A
# cut to ten million takes seconds and gigabytes.)
FAR = 20_000


def frame_of(pane):
    """What the axes of ``pane`` have a place in: "radec", "solar", "degrees",
    or "pixels" for an image without coordinates."""
    wcs = getattr(pane._nav_axes(), "wcs", None)
    return "pixels" if wcs is None else wcs_kind(wcs) or "degrees"


class PlaceFields(QWidget):
    """A place on the image of ``pane`` in two fields, in the coordinates of its
    axes; in ``pixels`` if that is wanted, or where it has no others. What is
    pasted into one may be both of them, and Up and Down go a pixel on, ten with
    Shift. ``of`` says whose place it is ("the first letter")."""

    placed = pyqtSignal(float, float)  # in pixels of the image
    refused = pyqtSignal(str)  # what is wrong with what was typed; "" once nothing is

    def __init__(self, pane, of, pixels=False):
        super().__init__()
        self._pane = pane
        self.kind = "pixels" if pixels else frame_of(pane)
        self._wcs = None if self.kind == "pixels" else pane._nav_axes().wcs
        unit = {"degrees": "°", "pixels": "px", "solar": "″"}.get(self.kind)
        if self.kind == "solar" and in_degrees(self._wcs):
            unit = "°"
        self._in_a_degree = 3600.0 if unit == "″" else 1.0  # (of what the fields have)
        self._pixel = 1.0 if self._wcs is None else min(pixel_scales(self._wcs))  # (in degrees)
        written = self._pixel * (3600.0 if self.kind == "radec" else self._in_a_degree)
        self._decimals = max(0, math.ceil(-math.log10(written / 10))) if written > 0 else 0  # (to a tenth of a pixel)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        self.fields = []
        for name, how in zip(NAMES[self.kind], WRITTEN[self.kind]):
            field = QLineEdit()
            field.setAccessibleName(f"{name} of {of}")
            field.setToolTip(f"{name} of {of}: {how}. Up and Down go a pixel on")
            field.editingFinished.connect(self._typed)
            if unit is not None:
                inline_unit(field, unit)
            layout.addWidget(field, 1)
            self.fields.append(field)
        self._place, self._texts = (0.0, 0.0), ["", ""]  # (what the fields say, and how they say it)

    def show_place(self, x, y):
        """The fields say where the pixel (x, y) is."""
        place = (x, y)
        if self._wcs is not None:
            degrees = zip(self._wcs.pixel_to_world_values(x, y), unit_scales(self._wcs))
            lon, lat = (float(value) * scale for value, scale in degrees)
            place = (lon + 180) % 360 - 180 if self.kind == "solar" else lon % 360, lat
        if self.kind == "radec":
            texts = hours_text(place[0], self._decimals, "::"), degrees_text(place[1], self._decimals, "::")
        else:
            texts = (f"{value * self._in_a_degree:.{self._decimals}f}" for value in place)
        self._place, self._texts = place, [text.replace("-", "−").removeprefix("+") for text in texts]
        for field, text in zip(self.fields, self._texts):
            field.setText(text)
            field.setCursorPosition(0)
            set_tone(field, None)

    def _typed(self):
        """What the fields say is so. Whether it is a place."""
        texts = [field.text().strip() for field in self.fields]
        if texts == self._texts:
            return True
        pasted = next((index for index, text in enumerate(texts) if text != self._texts[index] and both_in(text)), None)
        if pasted is not None:
            pane = self._pane
            system = radec_system(pane._cached_fits_header, pane._cached_csys_record)
            wrong = wrong_year(texts[pasted], system if self.kind == "radec" else FRAMES[self.kind])
            if wrong:
                set_tone(self.fields[pasted], "error")
                self.refused.emit(wrong)
                return False
            texts = both_in(texts[pasted])
        place = []
        for index, text in enumerate(texts):
            try:
                place.append(self._read(index, text))
            except Exception:  # (astropy has many of its own)
                set_tone(self.fields[index], "error")
                self.refused.emit(f"{NAMES[self.kind][index]} is {WRITTEN[self.kind][index]}")
                return False
        return self._go_to(place)

    def _read(self, index, text):
        """What the ``text`` of a field says, in degrees or in pixels. (One that
        was left alone says what it did, which has more digits.)"""
        if text == self._texts[index]:
            return self._place[index]
        text = text.replace("−", "-")
        value = angle_in(text, hours=index == 0) if self.kind == "radec" else number_in(text) / self._in_a_degree
        if index and self._wcs is not None and abs(value) > 90:
            raise ValueError(text)
        return value

    def _go_to(self, place):
        """``place``, in degrees or in pixels, is the one. Whether the image has it."""
        if self._wcs is not None:
            world = (value / scale for value, scale in zip(place, unit_scales(self._wcs)))
            place = [float(value) for value in self._wcs.world_to_pixel_values(*world)]
        # (NaN, where the sky has no place there, is in no range either)
        if not all(-FAR <= value <= size + FAR for value, size in zip(place, self._pane.current_image_data.shape)):
            self.refused.emit("The image does not reach there")
            return False
        self.refused.emit("")
        self.placed.emit(*place)
        self.show_place(*place)
        return True

    def keyPressEvent(self, event):
        """(What a field has no use for.)"""
        index = next((index for index, field in enumerate(self.fields) if field.hasFocus()), None)
        if index is None or event.key() not in STEPS:
            super().keyPressEvent(event)
        elif self._typed():
            step = STEPS[event.key()] * (10 if event.modifiers() & Qt.ShiftModifier else 1) * self._pixel
            place = list(self._place)
            if self._wcs is not None and index == 0:  # (a degree of longitude is shorter up there)
                step /= max(math.cos(math.radians(place[1])), 0.01)
            place[index] += step
            self._go_to(place)
