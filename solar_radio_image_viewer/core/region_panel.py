"""
The regions on the Statistics tab: a table of all of them, once there is more
than one to choose from, and the numbers of the selected one, to be read,
typed, copied and saved.
"""

from typing import NamedTuple

import numpy as np
from PyQt5.QtCore import QEvent, QSize, Qt, QTimer
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.form import readable_number
from ..processing.image_meta import flux_scale, pixel_scales_deg
from ..processing.maps import beam_shape, flux_density, is_kelvin, kelvin_by
from ..processing.regions import STATISTICS, region_pixels, statistics
from ..tools.roi_stats import NO_REGION_HINT, REGION_DELETED
from ..ui.widgets import ElidedLabel, kicker, link_button

FLUX = "Flux density"
ROWS = 4  # of the table at once: it scrolls in itself
FLUX_TIP = (
    "The flux density (Jy) of what is in the region: the sum of its pixels over the size of the beam, or "
    "for an image in K by its frequency"
)


class Measured(NamedTuple):
    """What is in a region."""

    statistics: dict  # by the names of STATISTICS
    pixels: int  # that it holds
    flux: float  # Jy, NaN where it is not known


NOTHING = Measured(dict.fromkeys(STATISTICS, np.nan), 0, np.nan)


def _heading(text, *links):
    """(the row of a block's heading, its label, what its links are in):
    ``text`` as a kicker, shortened if it is long, and ``links`` with dots
    between them."""
    row = QHBoxLayout()
    row.setSpacing(6)
    label = ElidedLabel(text.upper(), "Kicker", Qt.ElideRight, least=5)
    label.setFont(kicker("").font())
    row.addWidget(label, 1)
    beside = QWidget()
    keep = beside.sizePolicy()
    keep.setRetainSizeWhenHidden(True)  # (what is below stays where it is)
    beside.setSizePolicy(keep)
    inside = QHBoxLayout(beside)
    inside.setContentsMargins(0, 0, 0, 0)
    inside.setSpacing(6)
    for number, link in enumerate(links):
        if number:
            dot = QLabel("·")
            dot.setObjectName("Meta")
            inside.addWidget(dot)
        inside.addWidget(link)
    row.addWidget(beside)
    return row, label, beside


def _link(text, slot, tip):
    link = link_button(text, lambda: slot())
    link.setToolTip(tip)
    return link


class RegionTable(QTableWidget):
    """The regions of ``pane``, a row each: a click selects one, a double
    click on its name renames it and Delete deletes it."""

    def __init__(self, pane):
        super().__init__(0, 4)
        self._pane = pane
        self._late = False  # (what it shows changed while it was out of sight, or a name was typed)
        self.setObjectName("KeyValue")
        self.setAccessibleName("Regions")
        self.setHorizontalHeaderLabels(["Name", "Peak", "Mean", "Flux (Jy)"])
        self.verticalHeader().setVisible(False)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTabKeyNavigation(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setHighlightSections(False)
        header.setSectionsClickable(False)
        self.horizontalHeaderItem(0).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for column in (1, 2, 3):
            self.horizontalHeaderItem(column).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.horizontalHeaderItem(0).setToolTip("Double-click a name to change it")
        self.horizontalHeaderItem(3).setToolTip(FLUX_TIP)
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(0)
        self._soon.timeout.connect(self._fill)
        self.currentCellChanged.connect(self._chosen)
        self.itemChanged.connect(self._renamed)

    def refresh(self):
        """The regions, or their numbers, are others: shown in a moment, for
        several changes at once."""
        self._soon.start()

    def _fill(self):
        pane, regions = self._pane, self._pane.regions
        if not self.isVisible() or self.state() == self.EditingState:
            self._late = True
            return
        self._late = False
        numbers = [pane.measured(region) for region in regions]
        unit = pane.value_unit()
        for column in (1, 2):
            text = self.horizontalHeaderItem(column).text()
            self.horizontalHeaderItem(column).setToolTip(f"{text} in {unit}" if unit else text)
        self.setColumnHidden(3, not any(np.isfinite(found.flux) for found in numbers))
        self.blockSignals(True)
        self.setRowCount(len(regions))
        height = self.fontMetrics().height() + 8
        for row, (region, found) in enumerate(zip(regions, numbers)):
            texts = region.name, *(
                readable_number(value, 5)
                for value in (found.statistics["Max"], found.statistics["Mean"], found.flux)
            )
            for column, text in enumerate(texts):
                item = self.item(row, column)
                if item is None:
                    item = QTableWidgetItem()
                    if column:
                        item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    self.setItem(row, column, item)
                item.setText(text)
            self.item(row, 0).setToolTip(region.name)
            self.setRowHeight(row, height)
        if pane.selected_region in regions:
            row = regions.index(pane.selected_region)
            self.setCurrentCell(row, 0)
            self.scrollToItem(self.item(row, 0))
        else:
            self.setCurrentCell(-1, -1)
        self.blockSignals(False)
        self.setFixedHeight(
            height * min(len(regions), ROWS) + self.horizontalHeader().sizeHint().height() + 2 * self.frameWidth()
        )

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def closeEditor(self, editor, hint):
        super().closeEditor(editor, hint)
        if self._late:
            self.refresh()

    def _region(self, row):
        """The region of a ``row`` (they may be others already), or None."""
        regions = self._pane.regions
        return regions[row] if 0 <= row < len(regions) else None

    def _chosen(self, row, _column, _before, _column_before):
        region = self._region(row)
        if region is not None and region is not self._pane.selected_region:
            self._pane.select_region(region)

    def _renamed(self, item):
        region = self._region(item.row())
        if region is not None and item.column() == 0:
            self._pane.rename_region(region, item.text())
            self.refresh()  # (it may be called otherwise: another has this name)

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and event.matches(QKeySequence.Copy):
            event.accept()  # (elsewhere Ctrl+C copies the picture: from here one wants the numbers)
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        row = self.currentRow()
        if event.matches(QKeySequence.Copy):
            self._pane.window().copy_region_numbers()
        elif event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self._region(row) is not None:
            self._pane.delete_region(self._region(row))
            if self._pane.regions:  # (the next one, to go on from)
                self._pane.select_region(self._region(min(row, len(self._pane.regions) - 1)))
                self._pane.show_status_message(REGION_DELETED)
        else:
            super().keyPressEvent(event)

    def minimumSizeHint(self):
        return QSize(0, 0)


class RegionPanelMixin:
    """The Region blocks of a pane's Statistics tab.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``confirm_clear_regions``, ``current_image_data``, ``current_wcs``,
    ``delete_region``, ``_downsample``, ``_fit_gaussian``, ``image_frequency``,
    ``page``, ``psf``, ``regions``, ``selected_region``,
    ``_show_roi_histogram``, ``value_unit``, ``window``
    """

    def create_region_blocks(self, key_value_table):
        """The two blocks, for the Statistics tab: of all regions, and of the
        selected one, whose table ``key_value_table`` (rows) makes."""
        self._measured_of, self._measured_regions = None, {}  # the plane measured, and what is in its regions
        window = self.window
        self.clear_regions_btn = _link("Clear all", self.confirm_clear_regions, "Delete every region on this image")
        self.regions_block = QWidget()
        layout = QVBoxLayout(self.regions_block)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        heading, _label, _links = _heading(
            "Regions",
            _link("Copy table", lambda: window().copy_regions_table(),
                  "Copy where all the regions are and their numbers: a spreadsheet takes them as cells"),
            _link("Save table…", lambda: window().save_regions_table(),
                  "Save where all the regions are and their numbers, as a CSV file"),
            self.clear_regions_btn,
        )
        layout.addLayout(heading)
        self.region_table = RegionTable(self)
        layout.addWidget(self.region_table)
        self.regions_block.hide()

        block = QWidget()
        layout = QVBoxLayout(block)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        heading, self.region_heading, self._region_links = _heading(
            "Region",
            _link("Edit…", lambda: window().show_region_editor(), "Type its name, where it is, its size and its angle"),
            _link("Copy", lambda: window().copy_region_numbers(), "Copy where the region is and its numbers, as text"),
            _link("Delete", self.delete_region, "Delete the selected region (Delete key)"),
        )
        layout.addLayout(heading)
        self.info_label = QLabel(NO_REGION_HINT)
        self.info_label.setObjectName("Hint")
        self.info_label.setWordWrap(True)
        layout.addWidget(self.info_label)
        self.stats_table = key_value_table((*STATISTICS, FLUX))
        self.stats_table.item(len(STATISTICS), 0).setToolTip(FLUX_TIP)
        self.show_flux(np.nan)
        self.stats_table.hide()
        layout.addWidget(self.stats_table)
        self.histogram_btn = QPushButton("Histogram")
        self.histogram_btn.setToolTip("Histogram of the pixel values in the region")
        self.histogram_btn.clicked.connect(self._show_roi_histogram)
        self.fit_gaussian_btn = QPushButton("Fit Gaussian")
        self.fit_gaussian_btn.setToolTip("Fit a 2D Gaussian to the selected region")
        self.fit_gaussian_btn.clicked.connect(self._fit_gaussian)
        # What needs values in the region, with their tooltips
        self._region_uses = {
            button: button.toolTip() for button in (self.histogram_btn, self.fit_gaussian_btn)
        }
        # (File > Export region as, under one button)
        self.export_region_btn = QPushButton("Export")
        self.export_region_btn.setToolTip("Export the region: as a sub-image, or as a region file for CASA or DS9")
        menu = QMenu(self.export_region_btn)
        menu.aboutToShow.connect(lambda: self.page.player.stop())  # (it is of the image on screen)
        menu.addAction("Sub-image…", lambda: window().save_sub_image())
        menu.addAction("CASA region file…", lambda: window().export_casa_region())
        menu.addAction("DS9 region file…", lambda: window().export_ds9_region())
        self.export_region_btn.setMenu(menu)
        row = QHBoxLayout()
        row.setSpacing(6)
        for button in (self.histogram_btn, self.fit_gaussian_btn, self.export_region_btn):
            button.hide()
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        return self.regions_block, block

    def refresh_region_list(self):
        """The regions, which is selected, or the image are others: the
        table follows, and the heading of the selected one."""
        region = self.selected_region
        self._region_links.setVisible(region is not None)
        self.region_heading.setFullText((region.name if region else "Region").upper())
        # (one that is not selected can be, there)
        self.regions_block.setVisible(len(self.regions) > (region is not None))
        self.region_table.refresh()

    # ------------------------------------------------------- the numbers
    def measured(self, region):
        """What is in ``region`` of the image shown (Measured), kept until
        either is another."""
        if self._measured_of is not self.current_image_data:
            self._measured_of, self._measured_regions = self.current_image_data, {}
        if self._measured_of is None:
            return NOTHING
        place = region.shape, region.corners, region.angle
        kept = self._measured_regions.get(region.key)
        if kept is None or kept[0] != place:
            held = region_pixels(*place, self._measured_of.shape)
            found = NOTHING
            if held is not None:
                (x1, x2, y1, y2), inside = held
                values = self._measured_of[x1:x2, y1:y2][inside]
                numbers, measured = statistics(values)
                found = Measured(numbers, values.size, self.flux_of(numbers["Sum"]) if measured else np.nan)
            kept = self._measured_regions[region.key] = place, found
        return kept[1]

    def flux_of(self, total):
        """The flux density (Jy) of pixels of the image shown whose values
        add up to ``total``; NaN where the image does not say enough for it."""
        try:
            unit, image = self.value_unit(), self.imagename
            if self.converted_to()[1] and flux_scale(unit) == "jy":
                # (all channels of a cube in K were converted by the factor of the first)
                total, unit, image = total / self._factor, "K", self.source_path()
            area = float(np.prod(pixel_scales_deg(self.current_wcs))) * 3600**2 if self.current_wcs else None
            frequency = self.image_frequency()
            flux = flux_density(
                total, unit, area, beam_shape(self.psf), frequency and frequency * 1e6,
                (self._downsample or 1) ** 2, kelvin_by(image) if is_kelvin(unit) else None,
            )
        except (ArithmeticError, TypeError, ValueError):
            return np.nan
        return np.nan if flux is None else flux

    def show_flux(self, flux):
        """The last row of the selected region's numbers, if it is known."""
        table, row = self.stats_table, len(STATISTICS)
        known = bool(np.isfinite(flux))
        table.item(row, 1).setText(f"{readable_number(flux, 6)} Jy" if known else "—")
        if known == table.isRowHidden(row):
            table.setRowHidden(row, not known)
            table.resizeColumnToContents(0)  # (by the rows in sight)
        table.setFixedHeight(table.rowHeight(0) * (row + known) + 2 * table.frameWidth())
