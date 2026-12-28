"""
What the pages have in common whose plot is a map: its colours, and which
values they go from and to.
"""

import matplotlib
import numpy as np
from PyQt5.QtCore import QSettings, Qt
from PyQt5.QtGui import QImage, QPainter, QPainterPath
from PyQt5.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..processing.colormaps import DIVERGING, ensure_solar_colormaps
from ..ui.looks import DIFFERENCE_COLORMAPS, RADIO_COLORMAPS
from ..ui.searchable_combobox import ColormapSelector
from ..ui.styles import SPACE_S, SPACE_XS
from ..ui.widgets import NumberEdit, link_button
from ..utils.saved_settings import saved
from .measuring import images
from .page import Page


def there_is(name):
    """The colormap ``name``, or "viridis" where there is none of that name."""
    if name not in matplotlib.colormaps:  # (one of sunpy's, if anything)
        ensure_solar_colormaps()
    return name if name in matplotlib.colormaps else "viridis"


def colours_of(name):
    """The colormap ``name`` as RGBA bytes [256, 4]."""
    return matplotlib.colormaps[there_is(name)](np.linspace(0, 1, 256), bytes=True)


class ColourStrip(QWidget):
    """The colours of a map, from the lowest value to the highest."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(10)
        self._colours = None
        self.setToolTip("The colours of the map, from the value at the left to that at the right")

    def show_colours(self, colours):
        self._colours = colours
        self.update()

    def paintEvent(self, _event):
        if self._colours is None:
            return
        painter, path = QPainter(self), QPainterPath()
        painter.setRenderHint(QPainter.Antialiasing)
        path.addRoundedRect(0, 0, self.width(), self.height(), 3, 3)
        painter.setClipPath(path)
        painter.setOpacity(1.0 if self.isEnabled() else 0.4)
        painter.drawImage(self.rect(), QImage(self._colours.tobytes(), 256, 1, 1024, QImage.Format_RGBA8888))
        painter.end()


class MapPage(Page):
    """Its plot is a map_plot.MapPlot. ``levels`` are the values the colours
    go from and to: those that were typed for a map like the one shown
    (``map_key``), or what ``_usual_levels`` finds."""

    # The colormap of each ``kind`` of map: (the setting, its value until one is chosen)
    COLORMAPS = {}
    range_tip = "The range from the 1st to the 99th percentile of the map"

    def __init__(self, *args):
        self.colormaps = {kind: saved(*setting) for kind, setting in self.COLORMAPS.items()}
        self.ranges = {}  # map_key -> (low, high) that was typed
        self.levels = (0.0, 1.0)
        self._doubles = 0  # images chosen that have a value, of the time of another that is shown
        super().__init__(*args)

    # ------------------------------------------------ for each page to say
    @property
    def kind(self):
        """Which of ``COLORMAPS`` the map shown has."""

    @property
    def map_key(self):
        """What maps have in common that one typed range is for."""

    lowest = -np.inf  # what a value has to be above, to be the first of the colours

    # --------------------------------------------------- one image of each time
    def one_a_time(self, tracks, known):
        """``tracks`` as a map shows them (Track.one_a_time): ``known`` has for
        each which of its images have a value."""
        shown = [track.one_a_time(some) for track, some in zip(tracks, known)]
        self._doubles = sum(
            np.count_nonzero(some & ~np.isin(track.places, one.places) & self._chosen(track))
            for track, some, one in zip(tracks, known, shown) if one is not track
        )
        return shown

    def _chosen(self, track):
        part, chosen = self.model.places_in(track), np.zeros(len(track.x), bool)
        chosen[part.start : part.stop] = True
        return chosen

    def left_out(self):
        count = self._doubles
        same = "at the same time and frequency as another" if self.model.several_frequencies else "at the same time as another"
        return f"{images(count)} {same} {'is' if count == 1 else 'are'} not shown" if count else ""

    # -------------------------------------------------------- the colours
    def build_colours(self, column):
        """Add the choice of the colormap and the range to the ``column``."""
        self.colormap_box = ColormapSelector(self, RADIO_COLORMAPS, sorted(matplotlib.colormaps))
        self.colormap_box.setToolTip("Colormap: the colours from the lowest value to the highest")
        self.colormap_box.colormapSelected.connect(self._choose_colormap)
        self.colormap_box.colormapSeen.connect(self._see_colormap)
        self.strip = ColourStrip()
        self.range_edits = low, high = NumberEdit(np.nan, figures=4), NumberEdit(np.nan, figures=4)
        self.auto_button = link_button("Auto", self._range_by_itself)
        self.auto_button.setAutoDefault(False)
        self.auto_button.setToolTip(self.range_tip)
        ends = QHBoxLayout()
        ends.setSpacing(SPACE_XS)
        for edit, name, which in ((low, "Lowest value", "lowest"), (high, "Highest value", "highest")):
            edit.setAccessibleName(name)
            edit.setToolTip(f"The value drawn in the {which} colour")
            edit.editingFinished.connect(self._range_typed)
        high.setAlignment(Qt.AlignRight)
        ends.addWidget(low, 1)
        ends.addWidget(self.auto_button)
        ends.addWidget(high, 1)
        colours = QVBoxLayout()
        colours.setSpacing(SPACE_S)
        for item in (self.colormap_box, self.strip):
            colours.addWidget(item)
        colours.addLayout(ends)
        column.addLayout(colours)

    def _see_colormap(self, name):
        """The map in the colours of ``name`` while one goes through the list."""
        self.colormaps[self.kind] = name
        self.show_anew()

    def _choose_colormap(self, name):
        setting, _first = self.COLORMAPS[self.kind]
        for kind, (one, _first) in self.COLORMAPS.items():
            if one == setting:
                self.colormaps[kind] = name
        QSettings("SolarViewer", "SolarViewer").setValue(setting, name)
        self.show_anew()

    def _range_typed(self):
        low, high = (edit.value() for edit in self.range_edits)
        if self.lowest < low < high and (low, high) != self.levels:
            self.ranges[self.map_key] = low, high
            self.show_anew()
        else:
            self._show_levels()

    def _range_by_itself(self):
        self.ranges.pop(self.map_key, None)
        self.show_anew()

    @property
    def colours(self):
        """Those of the map shown, as RGBA bytes [256, 4]."""
        return colours_of(self.colormaps[self.kind])

    def show_colours(self):
        """The controls say which colours the map has."""
        name = self.colormaps[self.kind]
        self.colormap_box.current_colormap = name
        self.colormap_box.offer(DIFFERENCE_COLORMAPS if self.COLORMAPS[self.kind][1] == DIVERGING else RADIO_COLORMAPS)
        self._show_levels()

    def _show_levels(self):
        self.strip.show_colours(self.colours)
        for edit, value in zip(self.range_edits, self.levels):
            if not edit.hasFocus() or edit.value() == value or not edit.isModified():
                edit.setValue(value)
        self.auto_button.setEnabled(self.map_key in self.ranges)
