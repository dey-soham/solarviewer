"""
What the things drawn over an image are, said by a tooltip where the pointer
rests on one: the beam, the solar disk, a contour, the solar grid, a level of the
plasma, the scale bar and its compass. On the picture itself they have no name,
nor a contour its level: words would be in the way there, and in every file.
"""

from matplotlib.contour import ContourSet
from PyQt5.QtCore import QPoint, QRect, QSize
from PyQt5.QtWidgets import QToolTip

from ..processing.composite_words import figure_text
from ..processing.contour_layers import level_words
from ..processing.maps import beam_shape
from ..processing.sun_artists import OnScreen, how_far
from .compare_sync import format_angle
from .tool_card import MOVE

NEAR = 5  # pixels from a line, where the pointer is on it
CORONA = 1000  # MHz: below that the Sun is seen by what its corona radiates


class PictureNamesMixin:
    """The names of what lies on the picture of a pane.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_beams_on``, ``canvas``, ``_contour_artists``, ``contour_name_in_key``,
    ``contours_drawn``, ``contour_unit``, ``curtain``, ``_drawn_at``,
    ``image_frequency``, ``_nav_axes``, ``psf``, ``solar_disk_auto_compute``,
    ``solar_disk_diameter_arcmin``, ``_solar_disk_guess``, ``tool_in_hand``
    """

    _name_said = False  # whether the tooltip there is, is of this picture

    def say_name_at(self, event):
        """(The pointer rests on the canvas.) Say what it is on: not to who has
        a tool in the hand, and looks for the place to click."""
        words = self.name_at(*self.canvas.mouseEventCoords(event.pos())) if self.tool_in_hand() == MOVE else ""
        around = QRect(event.pos() - QPoint(NEAR, NEAR), QSize(2 * NEAR, 2 * NEAR))
        QToolTip.showText(event.globalPos(), words, self.canvas, around)  # (without words the last one goes)
        self._name_said = bool(words)

    def forget_name(self):
        """(Another picture is on the screen.) What was said was of the one before."""
        if self._name_said:
            QToolTip.hideText()
            self._name_said = False

    def name_at(self, x, y):
        """What is drawn over the image at (x, y), in pixels as Matplotlib counts
        them, in the words of a tooltip; "" where there is nothing."""
        ax = self._nav_axes()
        if ax is None or not ax.bbox.contains(x, y) or self.curtain.picture is not None:
            return ""  # (of a picture that passes nobody can ask)
        near = NEAR * self.canvas.device_pixel_ratio
        overlays = (artist.about(x, y, near) for artist in ax.artists if isinstance(artist, OnScreen))
        # (what is small, or stands alone in its corner, before what goes across the picture)
        for words in (self._beam_at(ax, x, y, near), self._contour_at(ax, x, y, near), self._disk_at(ax, x, y, near), *overlays):
            if words:
                return words
        return ""

    def _beam_at(self, ax, x, y, near):
        shape = beam_shape(self.psf) if self.psf else None
        if shape is None or all(how_far(beam, x, y, filled=True) > near for beam in self._beams_on(ax)):
            return ""
        major, minor, angle = shape
        size = f"{format_angle(major / 3600)} × {format_angle(minor / 3600)}"
        angle = f"{angle:.0f}".replace("-", "−")
        return f"Beam: {size}, position angle {angle}°\n\nSmaller details cannot be told apart in this image"

    def _disk_at(self, ax, x, y, near):
        there = [artist for artist in (*ax.patches, *ax.lines) if getattr(artist, "_solar_disk", False)]
        if not there or min(how_far(artist, x, y) for artist in there) > near:
            return ""
        words = f"Solar disk: the Sun in visible light, {format_angle(self.solar_disk_diameter_arcmin / 60)} across"
        if self.solar_disk_auto_compute and self._solar_disk_guess:
            return f"{words}\n\nIt is at the middle of the image: {self._solar_disk_guess}"
        frequency = self.image_frequency()
        if frequency is not None and frequency < CORONA:
            words += "\n\nWaves of this frequency come from the corona, which reaches beyond it"
        return words

    def _contour_at(self, ax, x, y, near):
        """The contour that is nearest there: at which level it is, and of what."""
        drawn = [lines for lines in self._contour_artists if isinstance(lines, ContourSet)]
        found = [
            (how_far(path, x, y, lines.get_transform()), number, level)
            for number, lines in enumerate(drawn) if lines.axes is ax
            for level, path in zip(lines.levels, lines.get_paths())
        ]
        away, number, level = min(found, default=(near + 1, 0, 0))
        if away > near:
            return ""
        layer, _style = self.contours_drawn[number]
        unit, part = self.contour_unit(layer), [level / self._drawn_at[layer.get("id")][2]]
        words = level_words(layer, *((part, []) if level > 0 else ([], part)), unit if layer["level_type"] == "absolute" else None)
        if layer["level_type"] != "absolute":
            words = f"{words}, {figure_text(level)} {unit}".rstrip()
        name = self.contour_name_in_key(layer)
        return f"Contour{f' of {name}' if name else ''}: {words}"
