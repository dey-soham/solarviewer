"""
The histogram of the selected region on the page Measure, small, under the
numbers of that region: it follows the region and the image.
"""

from PyQt5.QtCore import QSettings, QTimer
from PyQt5.QtWidgets import QHBoxLayout, QPushButton, QToolButton

from ..tools.histogram import AT_ONCE
from ..tools.histogram_plot import HistogramPlot
from ..tools.region_histogram import LOGARITHMIC, LOGARITHMIC_TIP, HistogramFiles, RegionHistogram, SpanFields
from ..ui.controls import Section, Switch
from ..ui.icons import set_icon
from ..ui.styles import SPACE_S
from ..utils.saved_settings import saved

HEIGHT = 156  # pixels of the plot
LOG_COUNTS = "measure/logarithmic_counts"  # a setting
REST_MS = 250  # a region of more pixels than AT_ONCE is counted once it has stood still for so long


class HistogramBlock(HistogramFiles, Section):
    """The histogram of the selected region of ``pane``."""

    def __init__(self, pane):
        close = QToolButton()
        close.setObjectName("RowButton")
        close.setFixedSize(24, 24)
        close.setToolTip("Close the histogram")
        close.setAccessibleName("Close the histogram")
        set_icon(close, "x")
        super().__init__("Histogram", action=close)
        self._pane, self.histogram, self.bars = pane, None, None
        self._region = self._of = None  # the region that it is of, and with that the image and its place
        self._unit = None  # ...that is counted, None: the values given (SpanFields) are in the one that comes
        self.wanted = False  # by the user
        self.close_button = close
        close.clicked.connect(self._close)
        self.plot = HistogramPlot(HEIGHT, wheel=False)  # (the page is moved by that)
        self.plot.setFixedHeight(HEIGHT)
        self.plot.moves.menuRequested.connect(self.show_plot_menu)
        self.span = SpanFields()
        self.span.changed.connect(self._count)
        self.plot.taken.connect(self.span.take)
        self.logarithmic = Switch(LOGARITHMIC)
        self.logarithmic.setToolTip(LOGARITHMIC_TIP)
        self.logarithmic.setChecked(saved(LOG_COUNTS, False))
        self.logarithmic.toggled.connect(self._scale_chosen)
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.copy_button, self.save_button, self.large_button = (QPushButton(text) for text in ("Copy", "Save…", "Large…"))
        self.copy_button.clicked.connect(self.copy_numbers)
        self.add_save_menu(self.save_button)
        self.large_button.clicked.connect(self.open_large)
        for button, name, tip in (
            (self.copy_button, "Copy the histogram", "Copy the bars: a spreadsheet takes them as cells"),
            (self.save_button, "Save the histogram…", "Save the bars as a table, or the plot as a figure"),
            (self.large_button, "Large histogram…",
             "In a window of its own, with more bars, its mean, a Gaussian. It stays as it is when the region or the image "
             "changes, to be compared with the next"),
        ):
            button.setAutoDefault(False)
            button.setAccessibleName(name)
            button.setToolTip(tip)
            row.addWidget(button)
        row.addStretch()
        for part in (self.plot, self.span, self.logarithmic):
            self.body.addWidget(part)
        self.body.addLayout(row)
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.timeout.connect(self._take)
        self.hide()

    # ------------------------------------------------------------- it follows
    def follow(self, region):
        """It is of ``region``: that, or the image, may be another."""
        pane = self._pane
        of = pane.current_image_data, region.shape, region.corners, region.angle, region.name, pane.value_unit()
        if self._of is not None and of[0] is self._of[0] and of[1:] == self._of[1:]:
            return
        self._region = region
        self._soon.start(0 if pane.measured(region).pixels <= AT_ONCE else REST_MS)

    def count_now(self):
        if self._soon.isActive():
            self._soon.stop()
            self._take()

    def give_span(self, span):
        """The values counted are those of ``span`` in the unit of the image that comes."""
        self.span.span, self._unit = span, None

    def _take(self):
        """Take the values that are in the region now."""
        pane, region = self._pane, self._region
        if not self.isVisible() or not pane.measured(region).pixels:
            self._of = None
            return
        *_, unit = self._of = (
            pane.current_image_data, region.shape, region.corners, region.angle, region.name, pane.value_unit()
        )  # fmt: skip
        if self.histogram is not None and self.plot.moves.moving:  # (somebody moves it while the images play)
            self.span.span = None if self.plot.view == self.histogram.whole else self.plot.view
        if self._unit not in (None, unit):  # (of a ratio, say: what was given means nothing there)
            self.span.span = None
        self._unit = unit
        self.histogram = pane.region_histogram(region)
        self._count()

    def _count(self):
        there = self.histogram is not None
        if there:
            self.bars = self.histogram.bars(span=self.span.span)
            self.span.show_counted(self.bars)
            self.plot.show_bars(self.histogram, self.bars, **self._drawn())
        else:
            self.span.show_nothing()
            self.plot.show_nothing("Every pixel in the region is blank")
        for part in (self.span, self.logarithmic, self.copy_button, self.save_button, self.large_button):
            part.setEnabled(there)

    def showEvent(self, event):
        super().showEvent(event)
        if self._region is not None:
            self.follow(self._region)

    # --------------------------------------------------------- what is chosen
    def _drawn(self):
        return {"logarithmic": self.logarithmic.isChecked()}

    def words(self):
        return self._pane.region_in_words()

    def _scale_chosen(self, on):
        QSettings("SolarViewer", "SolarViewer").setValue(LOG_COUNTS, on)
        if self._of is not None:
            self._count()

    def _close(self):
        self._pane.show_histogram(False)

    def open_large(self):
        if not self.ready():
            return None
        window = RegionHistogram(
            self._pane, self.histogram, self.words(), self.span.span, self.logarithmic.isChecked()
        )
        window.show()
        return window
