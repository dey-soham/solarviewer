"""
The regions on the inspector's page Measure: how one is drawn where there is
none, a table of all of them once there are several to choose from, and the
selected one: its name, its numbers, where it is and what can be done with it.
"""

import os
from typing import NamedTuple, Optional

import numpy as np
from PyQt5.QtCore import QEvent, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFontMetricsF, QKeySequence, QPainter
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.form import readable_number
from ..processing.image_meta import flux_scale, pixel_scales_deg
from ..processing.maps import beam_shape, flux_density, is_kelvin, kelvin_by
from ..processing.regions import STATISTICS, region_pixels, statistics
from ..tools.fitting import SourceFits
from ..tools.image_stats import FLUX, IN_A_REGION, NUMBERS, PIXELS, SFU, flux_unit, names_of, tips_of
from ..tools.roi_stats import LONGEST_NAME, NO_REGION_HINT, Region, blank_count, pixels_left_out
from ..ui.controls import Section
from ..ui.errors import say_region_needed
from ..ui.icons import draw_icon, set_icon
from ..ui.product_names import product_words
from ..ui.styles import FONT_BODY, SPACE_L, SPACE_S, SPACE_XS, text_font, theme_manager
from ..ui.value_rows import ValueRows, true_minus
from ..ui.widgets import link_button, quiet_button
from .region_place import RegionPlace
from .tool_card import keeps_drawing

SHAPES = {"rect": "region", "ellipse": "region-ellipse"}  # their icons
GLYPH = 16  # px, of a region's shape beside its name
BLANK = 2  # px of it before the shape begins: it stands where the words under it do
CELL = 28  # px, a row of the table
AT_ONCE = 4  # rows of it: it scrolls in itself
BAR = 3  # px, at the left of the row that is chosen
NAME, PEAK, MEAN, FLUXES = range(4)  # its columns
COPY_TIP = "Copy where the region is and its numbers: a spreadsheet takes them as cells"
# While the mouse has a region it is measured so often, unless its box has more pixels
HELD_MS, HELD_PIXELS = 40, 200_000


class Measured(NamedTuple):
    """What is in a region."""

    statistics: dict  # by the names of STATISTICS
    pixels: int  # that it holds
    flux: float  # Jy, NaN where it is not known
    values: int = 0  # how many of the pixels are not blank
    peak_at: Optional[tuple] = None  # the pixel (x, y) of the highest


NOTHING = Measured(dict.fromkeys(STATISTICS, np.nan), 0, np.nan)


def colour_of(pane, region):
    """The colour a region has on the picture: that of its curve while the
    window with the light curves is open, else the accent."""
    mark = (pane.region_marks or {}).get(region.key)
    return mark.colour if mark is not None else theme_manager.palette["accent_text"]


class _Glyph(QWidget):
    """The shape of the selected region of ``pane`` in its colour."""

    def __init__(self, pane):
        super().__init__()
        self._pane = pane
        self.setFixedSize(GLYPH, GLYPH)

    def paintEvent(self, _event):
        region = self._pane.selected_region
        if region is not None:
            box = self.rect().translated(-BLANK, 0)
            painter = QPainter(self)
            draw_icon(painter, SHAPES[region.shape], box, colour_of(self._pane, region))
            painter.end()


class _Name(QLineEdit):
    """The heading of the selected region of ``pane``: a click changes it."""

    def __init__(self, pane):
        super().__init__()
        self._pane, self._region = pane, None
        self.setObjectName("HeadingField")
        self.setMaxLength(LONGEST_NAME)
        self.setAccessibleName("Name of the region")
        self.setToolTip("What it is called on the picture, in tables, sessions and region files. Click to change it")
        self.editingFinished.connect(self._take)

    def show_name(self, region):
        self._region = region
        if region is not None and self.text() != region.name:
            self.setText(region.name)
            self.setCursorPosition(0)

    def _take(self):
        region = self._region
        if region in self._pane.regions and self.text() != region.name:
            self.setText(self._pane.rename_region(region, self.text()))  # (another may have this name)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self._region is not None:
            self.setText(self._region.name)
            self._pane.canvas.setFocus()
            return
        super().keyPressEvent(event)


class _Cells(QStyledItemDelegate):
    """Paints the rows of the table: the shape and the name of a region, and
    its numbers; the one that is chosen on a ground of its own, with a bar."""

    def paint(self, painter, option, index):
        table, palette = self.parent(), theme_manager.palette
        box, region = QRectF(option.rect), table.region_of(index.row())
        if region is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        chosen, over = index.row() == table.currentRow(), index.row() == table.row_over
        if chosen or over:
            painter.fillRect(option.rect, QColor(palette["accent_soft" if chosen else "fill"]))
        if chosen and index.column() == NAME:
            painter.fillRect(QRectF(box.left(), box.top(), BAR, box.height()), QColor(palette["accent_text"]))
        box.adjust(SPACE_S, 0, -SPACE_S, 0)
        letters = QFontMetricsF(text_font(FONT_BODY))
        if index.column() == NAME:
            draw_icon(painter, SHAPES[region.shape], QRectF(box.left() - BLANK, box.top(), GLYPH, box.height()),
                      colour_of(table.pane, region))
            box.setLeft(box.left() + GLYPH + SPACE_S)
        painter.setFont(text_font(FONT_BODY))
        painter.setPen(QColor(palette["text"]))
        side = Qt.AlignLeft if index.column() == NAME else Qt.AlignRight
        text = letters.elidedText(true_minus(index.data() or ""), Qt.ElideRight, box.width())
        painter.drawText(box, side | Qt.AlignVCenter | Qt.TextSingleLine, text)
        painter.restore()

    def sizeHint(self, option, index):
        words = QFontMetricsF(text_font(FONT_BODY)).horizontalAdvance(true_minus(index.data() or ""))
        return QSize(int(words) + 2 * SPACE_S + 1 + (GLYPH + SPACE_S if index.column() == NAME else 0), CELL)

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect.adjusted(GLYPH + SPACE_S, 0, 0, 0))


class RegionTable(QTableWidget):
    """The regions of ``pane``, a row each: a click selects one, a double
    click on its name renames it and Delete deletes it."""

    def __init__(self, pane, parent=None):
        super().__init__(0, 4, parent)
        self.pane = pane
        self.row_over = -1  # the row under the pointer
        self._late = False  # (what it shows changed while it was out of sight, or a name was typed)
        self.setObjectName("KeyValue")
        self.setAccessibleName("Regions")
        self.setItemDelegate(_Cells(self))
        self.setHorizontalHeaderLabels(["Name", "Peak", "Mean", "Flux (Jy)"])
        self.verticalHeader().setVisible(False)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTabKeyNavigation(False)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(NAME, QHeaderView.Stretch)
        header.setHighlightSections(False)
        header.setSectionsClickable(False)
        for column in range(self.columnCount()):
            side = Qt.AlignLeft if column == NAME else Qt.AlignRight
            self.horizontalHeaderItem(column).setTextAlignment(side | Qt.AlignVCenter)
        self.horizontalHeaderItem(NAME).setToolTip("Double-click a name to change it")
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(0)
        self._soon.timeout.connect(self._fill)
        self.currentCellChanged.connect(self._chosen)
        self.itemChanged.connect(self._renamed)

    def refresh(self):
        """The regions, or their numbers, are others: shown in a moment, for
        several changes at once. It is as high as its rows, up to AT_ONCE."""
        rows, head = min(len(self.pane.regions), AT_ONCE), self.horizontalHeader()
        head.ensurePolished()
        self.setFixedHeight(CELL * rows + head.sizeHint().height() + 2 * self.frameWidth())
        self._soon.start()

    def _fill(self):
        pane, regions = self.pane, self.pane.regions
        if not self.isVisible() or self.state() == self.EditingState:
            self._late = True
            return
        self._late = False
        numbers = [pane.measured(region) for region in regions]
        unit, (flux, jansky) = pane.value_unit(), pane.flux_unit(*(found.flux for found in numbers))
        for column in (PEAK, MEAN):
            text = self.horizontalHeaderItem(column).text()
            self.horizontalHeaderItem(column).setToolTip(f"{text} in {unit}" if unit else text)
        self.horizontalHeaderItem(FLUXES).setText(f"Flux ({flux})")
        self.horizontalHeaderItem(FLUXES).setToolTip(NUMBERS[FLUX][1])
        known = any(np.isfinite(found.flux) for found in numbers)
        self.setColumnHidden(FLUXES, not known)
        self.setColumnHidden(MEAN, known)
        self.blockSignals(True)
        self.setRowCount(len(regions))
        for row, (region, found) in enumerate(zip(regions, numbers)):
            texts = region.name, *(
                readable_number(value, 5)
                for value in (found.statistics["Max"], found.statistics["Mean"], found.flux / jansky)
            )
            for column, text in enumerate(texts):
                item = self.item(row, column)
                if item is None:
                    item = QTableWidgetItem()
                    if column != NAME:
                        item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    self.setItem(row, column, item)
                item.setText(text)
            self.item(row, NAME).setToolTip(region.name)
            self.setRowHeight(row, CELL)
        if pane.selected_region in regions:
            row = regions.index(pane.selected_region)
            self.setCurrentCell(row, 0)
            self.scrollToItem(self.item(row, 0))
        else:
            self.setCurrentCell(-1, -1)
        self.blockSignals(False)

    def showEvent(self, event):
        super().showEvent(event)
        self._fill()  # (now: it is painted next)

    def closeEditor(self, editor, hint):
        super().closeEditor(editor, hint)
        if self._late:
            self.refresh()

    def region_of(self, row):
        """The region of a ``row`` (they may be others already), or None."""
        regions = self.pane.regions
        return regions[row] if 0 <= row < len(regions) else None

    def _chosen(self, row, _column, _before, _column_before):
        region = self.region_of(row)
        if region is not None and region is not self.pane.selected_region:
            self.pane.select_region(region)
        self.viewport().update()  # (all of both rows)

    def _renamed(self, item):
        region = self.region_of(item.row())
        if region is not None and item.column() == NAME:
            self.pane.rename_region(region, item.text())
            self.refresh()  # (it may be called otherwise: another has this name)

    def _go_over(self, row):
        if row != self.row_over:
            self.row_over = row
            self.viewport().update()

    def mouseMoveEvent(self, event):
        self._go_over(self.rowAt(event.pos().y()))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._go_over(-1)
        super().leaveEvent(event)

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and event.matches(QKeySequence.Copy):
            event.accept()  # (elsewhere Ctrl+C copies the picture: from here one wants the numbers)
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        row = self.currentRow()
        if event.matches(QKeySequence.Copy):
            self.pane.window().copy_region_numbers()
        elif event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.region_of(row) is not None:
            self.pane.delete_region(self.region_of(row))
            if self.pane.regions:  # (the next one, to go on from)
                self.pane.select_region(self.region_of(min(row, len(self.pane.regions) - 1)))
        else:
            super().keyPressEvent(event)

    def minimumSizeHint(self):
        return QSize(0, 0)


def _button(text, slot, tip, name=""):
    """An action of the region, or of all of them; ``name`` says which."""
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.setToolTip(tip)
    button.setAccessibleName(name)
    button.clicked.connect(lambda: slot())
    return button


class RegionPanelMixin:
    """The regions on a pane's page Measure.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``call_later``, ``clear_regions``, ``current_image_data``, ``current_roi``, ``current_wcs``,
    ``delete_region``, ``_downsample``, ``_fit_gaussian``, ``image_frequency``, ``measure_page``,
    ``own_label``, ``page``, ``place_text``, ``psf``, ``rect_action``, ``_region_layer``, ``_region_press_at``,
    ``region_in_short``, ``regions``, ``region_marks``, ``selected_region``, ``series_layers``,
    ``show_status_message``, ``show_words``, ``source_path``, ``stokes_combo``, ``timeline``, ``value_unit``, ``window``
    """

    def create_region_blocks(self, values_at, page):
        """What the page Measure has of the regions, from top to bottom, made on
        ``page``. Its values and fields begin ``values_at`` pixels from the left."""
        self._measured_of, self._measured_regions = None, {}  # the plane measured, and what is in its regions
        self._in_sfu = set()  # the folders whose images have their flux densities in sfu
        return self._draw_block(), self._regions_section(page), self._region_section(values_at, page)

    # ------------------------------------------------------ none is selected
    def _draw_block(self):
        """Where no region is selected: how one is drawn."""
        self.draw_block = QWidget()
        layout = QVBoxLayout(self.draw_block)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        self.info_label = QLabel(NO_REGION_HINT)
        self.info_label.setWordWrap(True)
        layout.addWidget(self.info_label)
        row = QHBoxLayout()
        row.setSpacing(SPACE_L)
        self.draw_region_btn = _button(
            "Region", lambda: self.rect_action.trigger(),
            "Drag a rectangle over the picture, then see its numbers here. E draws an ellipse (B)",
        )
        set_icon(self.draw_region_btn, "region")
        row.addWidget(self.draw_region_btn)
        self.regions_of_file_btn = link_button("Regions from a file…", lambda: self.window().choose_regions(), flush=True)
        self.regions_of_file_btn.setToolTip("Put the regions of a CASA (.crtf) or DS9 (.reg) file on this image")
        row.addWidget(self.regions_of_file_btn)
        row.addStretch()
        layout.addLayout(row)
        return self.draw_block

    # ---------------------------------------------------------- all of them
    def _regions_section(self, page):
        window, from_file = self.window, quiet_button("From a file…", lambda: self.window().choose_regions())
        from_file.setToolTip("Put the regions of a CASA (.crtf) or DS9 (.reg) file on this image")
        from_file.setAccessibleName("Regions from a file…")
        self.regions_block = Section("Regions", action=from_file, parent=page)
        self.region_table = RegionTable(self, self.regions_block.content)
        self.regions_block.body.addWidget(self.region_table)
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.clear_regions_btn = _button(
            "Delete all", self.clear_regions, "Delete every region on this image. Undo brings them back"
        )
        for button in (
            _button("Copy", lambda: window().copy_regions_table(),
                    "Copy where all the regions are and their numbers: a spreadsheet takes them as cells", "Copy the table"),
            _button("Save…", lambda: window().export_all_regions(),
                    "Save all the regions in one file: for CASA, for DS9, or as a table with their numbers", "Save regions…"),
            self.clear_regions_btn,
        ):
            row.addWidget(button)
        row.addStretch()
        self.regions_block.body.addLayout(row)
        self.regions_block.hide()
        return self.regions_block

    # ----------------------------------------------------- the selected one
    def _region_section(self, values_at, page):
        self.region_block = QWidget(page)
        layout = QVBoxLayout(self.region_block)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        head = QHBoxLayout()
        head.setSpacing(SPACE_XS)
        self.region_glyph, self.region_heading = _Glyph(self), _Name(self)
        self.delete_region_btn = QToolButton()
        self.delete_region_btn.setObjectName("RowButton")
        self.delete_region_btn.setFixedSize(24, 24)
        self.delete_region_btn.setToolTip("Delete this region (Delete)")
        self.delete_region_btn.setAccessibleName("Delete this region")
        set_icon(self.delete_region_btn, "trash-2")
        self.delete_region_btn.clicked.connect(lambda: self.delete_region())
        head.addWidget(self.region_glyph)
        head.addWidget(self.region_heading, 1)
        head.addWidget(self.delete_region_btn)
        layout.addLayout(head)

        self.stats_table = ValueRows(names_of(IN_A_REGION), tips_of(IN_A_REGION), values_at=values_at, parent=self.region_block)
        self.stats_table.setAccessibleName("Numbers of the region")
        self.region_peak_link = self.peak_link("region")
        self.stats_table.add_link("Max", self.region_peak_link)
        self.show_flux(np.nan)
        self.stats_table.hide()
        layout.addWidget(self.stats_table)
        self.fit_gaussian_btn = _button(
            "Fit a source", self._fit_gaussian,
            "Find the flux density, the place and the size of the source in this region: a 2D Gaussian (Ctrl+G)",
        )
        self.histogram_btn = _button(
            "Histogram", self.show_histogram, "How often each value is found among the pixels of this region"
        )
        self.light_curve_btn = _button(
            "Light curve", self.show_light_curve,
            "How this region changes from image to image of the folder",
        )
        self.copy_region_btn = _button("Copy", lambda: self.window().copy_region_numbers(), COPY_TIP)
        # What needs values in the region, with their tooltips
        self._region_uses = {button: button.toolTip() for button in (self.histogram_btn, self.fit_gaussian_btn)}
        self.export_region_btn = QPushButton("Save…")
        self.export_region_btn.setAccessibleName("Save the region…")
        self.export_region_btn.setToolTip("Save the pixels in the region, or the region itself for CASA or DS9")
        menu, window = QMenu(self.export_region_btn), self.window
        menu.aboutToShow.connect(lambda: self.page.player.stop())  # (it is of the image on screen)
        menu.addAction("Its pixels as an image…", lambda: window().save_sub_image())
        menu.addAction("The region for CASA…", lambda: window().export_casa_region())
        menu.addAction("The region for DS9…", lambda: window().export_ds9_region())
        self.export_region_btn.setMenu(menu)
        actions = QVBoxLayout()
        actions.setSpacing(SPACE_S)
        for buttons in (
            (self.fit_gaussian_btn, self.histogram_btn),
            (self.light_curve_btn, self.copy_region_btn, self.export_region_btn),
        ):
            row = QHBoxLayout()
            row.setSpacing(SPACE_S)
            for button in buttons:
                row.addWidget(button)
            row.addStretch()
            actions.addLayout(row)
        layout.addLayout(actions)
        self.region_place = RegionPlace(self, values_at)
        layout.addWidget(self.region_place)
        # (most panes never have these: they are made as they are first asked for)
        self.fits, self.fit_block, self.histogram_block = SourceFits(self), None, None
        self.fits.changed.connect(self._fits_changed)
        self._held_soon = QTimer(self)
        self._held_soon.setSingleShot(True)
        self._held_soon.setInterval(HELD_MS)
        self._held_soon.timeout.connect(self._measure_held)
        self._fields_at, self._fit_place, self._histogram_place = values_at, QVBoxLayout(), QVBoxLayout()
        for place in (self._fit_place, self._histogram_place):
            layout.addLayout(place)
        self.region_block.hide()
        return self.region_block

    def _fits_changed(self):
        self.show_fit()
        if self.current_roi is not None and self.stats_table.unit(FLUX) != self.flux_unit()[0] == "sfu":
            self.show_flux(self.measured(self.selected_region).flux)  # (one unit for both)
            self.region_table.refresh()
        self._region_layer.refresh()

    def show_fit(self):
        """Under the numbers of the selected region is what the fit of a source
        has found in it, if one was asked for."""
        region = self.selected_region
        fit = self.fits.of(region) if self.current_roi is not None else None  # (it can be off the image)
        if fit is not None and self.fit_block is None:
            from .fit_block import FitBlock

            self.fit_block = FitBlock(self, self._fields_at)
            self.fit_block.layout().setContentsMargins(0, SPACE_L, 0, 0)
            self._fit_place.addWidget(self.fit_block)
        if self.fit_block is not None:
            self.fit_block.show_fit(region, fit)

    def show_fit_block(self):
        """The page goes to where that is."""
        self._go_to_block(self.fit_block)

    def _go_to_block(self, block):
        self.call_later(0, lambda: self.measure_page.ensureWidgetVisible(block))

    def show_light_curve(self):
        """The window Light curves and spectra, on the curve of the selected region."""
        self.window().show_time_series(region=self.selected_region.key)

    def show_histogram(self, on=True):
        """The histogram of the selected region stands under its numbers, or no
        longer does."""
        if on and (self.current_roi is None or self.current_image_data is None):
            say_region_needed(self)
            return
        if on and self.histogram_block is None:
            from .histogram_block import HistogramBlock

            self.histogram_block = HistogramBlock(self)
            self.histogram_block.layout().setContentsMargins(0, SPACE_L, 0, 0)
            self._histogram_place.addWidget(self.histogram_block)
        self.histogram_block.wanted = on
        if on:
            self.page.show_page("Measure")  # (from the finder it can be another)
        self._refresh_histogram()
        if on:
            self._go_to_block(self.histogram_block)

    def _refresh_histogram(self):
        block, there = self.histogram_block, self.current_roi is not None
        if block is not None:
            block.setVisible(block.wanted and there)
            if there:
                block.follow(self.selected_region)

    def region_in_words(self):
        """What the numbers of the selected region are of: "Region 1 · 13:26:41 ·
        110.74 MHz · Stokes I"."""
        from .compare import pane_words

        words = [self.selected_region.name, self.own_label() or pane_words(self)]
        return " · ".join([*filter(None, words), product_words(self.stokes_combo.currentText())])

    def refresh_region_list(self):
        """The regions, which is selected, or the image are others: the
        page follows."""
        region = self.selected_region
        self.draw_block.setVisible(region is None)
        # (why the selected one has no numbers stands in the place of those)
        where = self.draw_block if region is None else self.region_block
        if self.info_label.parentWidget() is not where:
            where.layout().insertWidget(0 if region is None else 1, self.info_label)
        measured = self.current_roi is not None
        self.info_label.setVisible(not measured)
        self.copy_region_btn.setEnabled(measured)
        self.copy_region_btn.setToolTip(COPY_TIP if measured else self.info_label.text())
        for control in (self.draw_region_btn, self.regions_of_file_btn):
            control.setVisible(not self.regions)
        self.region_block.setVisible(region is not None)
        self.region_place.setVisible(region is not None and not region.away)
        self.region_heading.show_name(region)
        self.region_glyph.update()
        self.region_place.show_region()
        self.region_table.refresh()
        # (one that is not selected can be, there)
        self.regions_block.setVisible(len(self.regions) > (region is not None))
        self.fits.follow()
        self.show_fit()
        self._refresh_histogram()
        self.show_words()

    def region_drawn(self, done):
        """One has just been drawn: its numbers are seen, unless the user went back
        to the page Display from those of the ones before; or more are to come
        (not ``done``) and that page is wanted meanwhile, or another window has
        asked for it."""
        tabs = self.page.inspector_tabs
        on_display = tabs.tabText(tabs.currentIndex()) == "Display"
        if on_display and self.page.back_to_display and len(self.regions) > 1:
            return
        goes_on = keeps_drawing() and not on_display
        if done or goes_on and not any(layer.hint for layer in self.series_layers):
            self.page.show_page("Measure")
            self.measure_page.verticalScrollBar().setValue(0)  # (it may be down at what was found in another)

    def colours_changed(self):
        """The regions have other colours on the picture."""
        self.region_glyph.update()
        self.region_table.viewport().update()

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
                peak = None
                if measured:
                    # (the values are those of the pixels held in the order of the box's)
                    where = np.flatnonzero(inside)[int(np.argmax(values == numbers["Max"]))]
                    peak = tuple(int(at + first) for at, first in zip(np.unravel_index(where, inside.shape), (x1, y1)))
                flux = self.flux_of(numbers["Sum"]) if measured else np.nan
                found = Measured(numbers, values.size, flux, measured, peak)
            kept = self._measured_regions[region.key] = place, found
        return kept[1]

    def region_held(self):
        """The mouse, or what is typed, has the selected region somewhere, or no
        longer does: its numbers are those of there in a moment."""
        if not self._held_soon.isActive():
            self._held_soon.start()

    def _measure_held(self):
        region = self.selected_region
        if region is None or self.current_image_data is None or not self.region_block.isVisible():
            return
        held = self._region_layer.edited
        _region, corners, angle = held or (region, region.corners, region.angle)
        there = Region(region.shape, corners, region.key, angle, region.name)
        inside = region_pixels(there.shape, corners, angle, self.current_image_data.shape)
        if inside is None or inside[1].size > HELD_PIXELS:
            return  # (it is measured where it is let go)
        found = self.measured(there)
        if found.values:
            self.show_region_numbers(found)
            self.show_status_message(self.region_in_short(found), flush=False)
        if held is None or self._region_press_at is not None:  # (what is typed is in the fields)
            self.region_place.show_held(corners, angle)
        if self.histogram_block is not None and self.histogram_block.isVisible():
            self.histogram_block.follow(there)

    def show_region_numbers(self, found):
        """The rows of the selected region say what is ``found`` in it (Measured)."""
        table, unit = self.stats_table, self.value_unit()
        for key, value in found.statistics.items():
            table.say(key, readable_number(value, 6), unit, f"{value:.9g}")
        self.say_peak_place(table, found.peak_at)
        table.say(PIXELS, f"{found.pixels:,}{blank_count(found.pixels, found.values)}{pixels_left_out(self)}")
        self.show_flux(found.flux)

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

    def flux_unit(self, *fluxes):
        """What ``fluxes`` (Jy) of the image shown are told in: see image_stats.flux_unit.
        Once those of one image were in sfu, those of all in its folder are, and at its
        other frequencies: as a burst became brighter 4,607 Jy went over to 2.2 sfu."""
        unit, folder = flux_unit(*fluxes), os.path.dirname(self.source_path() or "")
        if unit[1] == SFU:
            self._in_sfu = {folder, *self.timeline.folders}
        return ("sfu", SFU) if folder in self._in_sfu else unit

    def show_flux(self, flux):
        """The first row of the selected region's numbers, if it is known (Jy)."""
        known = bool(np.isfinite(flux))
        unit, jansky = self.flux_unit(flux, *(self.measured(region).flux for region in self.regions))  # (as in the table)
        self.stats_table.say(
            FLUX, readable_number(flux / jansky, 6), unit, f"{flux / jansky:.9g}",
            f"{readable_number(flux, 6)} Jy" if known and jansky != 1 else "",
        )
        self.stats_table.show_only([key for key in IN_A_REGION if known or key != FLUX])
