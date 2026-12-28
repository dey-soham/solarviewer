"""
The inspector's page Measure: the numbers of the regions (core/region_panel.py)
and of the whole image.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QHeaderView, QLabel, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from ..tools.image_stats import IMAGE_STATISTICS, IMAGE_STATISTICS_TIPS
from .panels import STATS_TO_COME, titled_block


def _fit_rows(table):
    """Make ``table`` exactly as tall as its rows: no blank rows below them
    in a tall window, no scrolling in a short one."""
    row_height = table.fontMetrics().height() + 8
    for row in range(table.rowCount()):
        table.setRowHeight(row, row_height)
    table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    table.horizontalHeader().setVisible(False)
    table.setFixedHeight(row_height * table.rowCount() + 2 * table.frameWidth())
    table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)


def _key_value_table(rows, tips=None):
    """A table of label / value rows in the KeyValue role: no frame, no
    header, the values right-aligned, as tall as its rows."""
    table = QTableWidget(len(rows), 2)
    table.setObjectName("KeyValue")
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionMode(QTableWidget.NoSelection)
    table.setFocusPolicy(Qt.NoFocus)
    table.setShowGrid(False)
    table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    for row, label in enumerate(rows):
        item = QTableWidgetItem(label)
        if tips and label in tips:
            item.setToolTip(tips[label])
        table.setItem(row, 0, item)
        table.setItem(row, 1, QTableWidgetItem("—"))
        table.item(row, 1).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    _fit_rows(table)
    return table


class MeasurePageMixin:
    """Builds the page Measure of a pane.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
    """

    def _measure_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 16, 14, 16)
        layout.setSpacing(18)

        self.numbers_of_label = QLabel()  # (beside a composite: core/composite_layers.py)
        self.numbers_of_label.setObjectName("Hint")
        self.numbers_of_label.setWordWrap(True)
        self.numbers_of_label.setToolTip("Click another image of the composite, on the page Display, to have its numbers here")
        self.numbers_of_label.hide()
        layout.addWidget(self.numbers_of_label)

        # The regions: core/region_panel.py
        for block in self.create_region_blocks(_key_value_table):
            layout.addWidget(block)

        # The whole image: its statistics appear with the image
        block, block_layout, self.image_unit_label = titled_block("Image", "")
        self.image_info_label = QLabel(STATS_TO_COME)
        self.image_info_label.setObjectName("Hint")
        self.image_info_label.setWordWrap(True)
        block_layout.addWidget(self.image_info_label)
        self.image_stats_table = _key_value_table(IMAGE_STATISTICS, tips=IMAGE_STATISTICS_TIPS)
        self.image_stats_table.hide()
        block_layout.addWidget(self.image_stats_table)
        layout.addWidget(block)
        layout.addStretch()
        # The two tables' values in one column: the names take the room of
        # the longest of either
        tables = (self.stats_table, self.image_stats_table)
        names = max(table.sizeHintForColumn(0) for table in tables)
        for table in tables:
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
            table.setColumnWidth(0, names)
        return page

    def _fit_gaussian(self):
        """Image > Fit 2D Gaussian, on this tab's region."""
        window = self.window()
        if hasattr(window, "fit_2d_gaussian"):
            window.fit_2d_gaussian()
