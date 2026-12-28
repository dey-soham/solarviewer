"""
The histogram of a region in a window of its own: large, with the bars, the
range and the scale one wants, its mean and the distributions that can be
compared with it. It is of the region and the image as they were, and stays so
while others are opened: for two of them side by side. What it has in common with
the small one on the page Measure (core/histogram_block.py) is here, too.
"""

import csv
import math

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QShortcut,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.form import readable_number
from ..processing.figure_files import KINDS, write_figure
from ..processing.workers import reason
from ..ui.controls import Section, Switch
from ..ui.errors import show_error
from ..ui.messages import toast
from ..ui.saving import ask_save_path
from ..ui.styles import SPACE_L, SPACE_S, SPACE_XL, SPACE_XS
from ..ui.value_rows import ValueRows
from ..ui.widgets import NumberEdit, ScrollPage, link_button
from ..ui.work_window import ViewWindow
from ..utils.whole_files import whole_file
from .histogram import BINS, FEWEST, MOST
from .histogram_plot import HistogramPlot

# The bars are counted again this long after the last change of their number
SETTLE_MS = 150
COLUMN, NAMES = 304, 128  # pixels: the settings beside the plot, and the names of the numbers there
NUMBERS = {  # of all the values, whichever are shown
    "Pixels": "Those with a value",
    "Peak": "The highest value",
    "Lowest": "The lowest value",
    "Mean": "Of all the values",
    "Median": "As many values are higher as are lower",
    "Standard deviation": "How far the values spread round their mean (σ)",
}
CURVES = {
    "Gaussian": "Fit a Gaussian to the bars, as noise has them",
    "Poisson": "The Poisson distribution with the pixels' mean, for an image of counts",
}
LOGARITHMIC = "Logarithmic counts"
LOGARITHMIC_TIP = "For the few pixels at the ends"


class SpanFields(QWidget):
    """Which values are counted: all, or those from one number to another, and
    then how many pixels that leaves out."""

    changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.span = None  # (from, to), None: all
        self._shown = None  # what the fields say
        layout, line, under = QVBoxLayout(self), QHBoxLayout(), QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_XS)
        line.setSpacing(SPACE_S)
        self.name, between = QLabel("Values"), QLabel("to")
        self.low, self.high = NumberEdit(figures=4), NumberEdit(figures=4)
        for label in (self.name, between):
            label.setObjectName("Label")
        for field, called, tip in (
            (self.low, "Lowest value counted", "The bars begin here"), (self.high, "Highest value counted", "The bars end here")
        ):
            field.setAccessibleName(called)
            field.setToolTip(tip)
            field.setMinimumWidth(40)
            field.editingFinished.connect(self._typed)
        line.addWidget(self.name)
        line.addWidget(self.low, 1)
        line.addWidget(between)
        line.addWidget(self.high, 1)
        layout.addLayout(line)
        self.left_out = QLabel()
        self.left_out.setObjectName("Hint")
        self.all_link = link_button("All values", lambda: self.take(None), flush=True)
        self.all_link.setToolTip("The bars go from the lowest value to the highest again")
        under.addWidget(self.left_out, 1)
        under.addWidget(self.all_link)
        layout.addLayout(under)
        for part in (self.left_out, self.all_link):
            part.hide()

    def show_counted(self, bars):
        """The ``bars`` (histogram.Bars) are those shown now."""
        self._shown = float(bars.edges[0]), float(bars.edges[-1])
        for field, value in zip((self.low, self.high), self._shown):
            field.setValue(value)
        out = bars.below + bars.above
        self.left_out.setText(
            f"{out:,} {'pixel is' if out == 1 else 'pixels are'} outside" if out else "No pixel is outside"
        )
        for part in (self.left_out, self.all_link):
            part.setVisible(self.span is not None)

    def show_nothing(self):
        """There are no values."""
        self._shown = None
        for part in (self.low, self.high):
            part.setValue(math.nan)
        for part in (self.left_out, self.all_link):
            part.hide()

    def take(self, span):
        self.span = span
        self.changed.emit()

    def _typed(self):
        """(Qt also says that a field was edited when the keys only passed through it.)"""
        typed = tuple(sorted((self.low.value(), self.high.value())))
        if self._shown is None or typed == self._shown:
            return
        if typed[0] < typed[1]:
            self.take(typed)
        else:
            for field, value in zip((self.low, self.high), self._shown):
                field.setValue(value)


class HistogramFiles:
    """What is taken along of a histogram: the table and the figure. For a widget
    that has a ``histogram`` (histogram.Histogram), its ``bars``, and in
    ``_drawn()`` how it is drawn (the rest of what Histogram.figure takes);
    ``count_now()`` counts first what was changed a moment ago."""

    def copy(self):
        """The table, for a spreadsheet."""
        self.count_now()
        columns = self.histogram.columns(self.bars)
        lines = [self.histogram.title, "\t".join(title for _name, title, _numbers in columns)]
        lines += ["\t".join(f"{value:.9g}" for value in row) for row in zip(*(numbers for *_names, numbers in columns))]
        QApplication.clipboard().setText("\n".join(lines) + "\n")
        toast(self, "Histogram copied", f"{len(self.bars.counts)} bars")

    def save_menu(self, button):
        menu = QMenu(button)
        menu.addAction("Data…", self.save_data)
        menu.addAction("Figure…", self.save_figure)
        button.setMenu(menu)

    def save_data(self):
        """The bars, as a CSV file."""
        self.count_now()
        histogram, bars = self.histogram, self.bars
        path, _ = ask_save_path(self.window(), "Save the histogram", f"{histogram.stem}.csv", "CSV files (*.csv)", ".csv")
        if not path:
            return
        columns = histogram.columns(bars)
        try:
            with whole_file(path) as unfinished, open(unfinished, "w", newline="", encoding="utf-8") as f:
                f.write(f"# {histogram.title}\n")
                f.writelines(f"# {curve.name}: {curve.said}\n" for curve in self._drawn().get("curves", ()))
                writer = csv.writer(f, lineterminator="\n")
                writer.writerow([name for name, _title, _numbers in columns])
                writer.writerows(zip(*(numbers.tolist() for *_names, numbers in columns)))
        except OSError as e:
            show_error(self, "Could not save the histogram", reason(e))
            return
        toast(self, "Histogram saved", path=path)

    def save_figure(self):
        """The plot as a figure on white, with its title."""
        from ..core.pane_figure import look

        self.count_now()
        endings = {ending: kind for kind, names in KINDS.items() for ending in names}
        path, _ = ask_save_path(
            self.window(), "Save the figure", f"{self.histogram.stem}.pdf",
            ";;".join(f"{kind} (*{names[0]})" for kind, names in KINDS.items()), *endings,
        )
        if not path:
            return
        kind = next(kind for ending, kind in endings.items() if path.lower().endswith(ending))
        try:
            with look(False), whole_file(path) as unfinished:
                write_figure(self.histogram.figure(self.bars, **self._drawn()), unfinished, kind, 1.0, 300)
        except (OSError, ValueError) as e:
            show_error(self, "Could not save the figure", reason(e))
            return
        toast(self, "Figure saved", path=path)


class RegionHistogram(HistogramFiles, ViewWindow):
    """The window of ``histogram``, of what ``words`` say ("Region 1 · 13:26:41 ·
    110.74 MHz"), with the bars of ``span`` (None: all values) and the scale that the
    small one had."""

    def __init__(self, parent, histogram, words, span=None, logarithmic=False):
        super().__init__("Histogram", "histogram", parent, size=(1000, 600))
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(f"Histogram — {words.split(' · ')[0]}")
        self.histogram, self.bars, self.curves = histogram, None, ()
        self.set_subject(words)
        self.head.subject.setToolTip(histogram.title)
        self.copy_button = self.add_step("Copy", self.copy)
        self.copy_button.setToolTip("Copy the bars: a spreadsheet takes them as cells")
        self.save_button = QPushButton("Save…")
        self.save_button.setToolTip("Save the bars as a table, or the plot as a figure")
        self.save_menu(self.save_button)
        self.add_step(self.save_button)

        self.plot = HistogramPlot(220)
        view = QWidget()
        beside = QHBoxLayout(view)
        beside.setContentsMargins(SPACE_L, SPACE_L, 0, SPACE_L)
        beside.setSpacing(SPACE_XL)
        beside.addWidget(self.plot, 1)
        beside.addWidget(self._settings())
        self.set_view(view)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self.close)

        # Holding the arrows of Bars must not queue a count per step
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(SETTLE_MS)
        self._settle.timeout.connect(self.count)
        self.bins.valueChanged.connect(lambda _bins: self._settle.start())
        self.span.span = span
        self.logarithmic.setChecked(logarithmic)
        self.span.changed.connect(self.count)
        for switch in (self.logarithmic, self.marked, *self.switches.values()):
            switch.toggled.connect(lambda _on: self.count())
        self.count()

    def _settings(self):
        column = QWidget()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, SPACE_L, 0)
        layout.setSpacing(SPACE_S)
        self.span = SpanFields()
        layout.addWidget(self.span)
        line, name = QHBoxLayout(), QLabel("Bars")
        line.setSpacing(SPACE_S)
        name.setObjectName("Label")
        name.setFixedWidth(self.span.name.sizeHint().width())
        self.bins = QSpinBox()
        self.bins.setRange(FEWEST, MOST)
        self.bins.setValue(BINS)
        self.bins.setToolTip("How many bars the pixels are counted in")
        name.setBuddy(self.bins)
        line.addWidget(name)
        line.addWidget(self.bins)
        line.addStretch()
        layout.addLayout(line)
        self.logarithmic = self._switch(layout, LOGARITHMIC, LOGARITHMIC_TIP)
        self.marked = self._switch(
            layout, "Mean, median and σ", "Lines at the mean, the median and one standard deviation either side of the mean"
        )
        self.marked.setChecked(True)

        layout.addSpacing(SPACE_L)
        compared = Section("Compare with")
        self.switches, self.said = {}, {}
        for name, tip in CURVES.items():
            self.switches[name] = self._switch(compared.body, name, tip)
            said = self.said[name] = QLabel()  # what the fit found
            said.setObjectName("Hint")
            said.setWordWrap(True)
            said.setTextInteractionFlags(Qt.TextSelectableByMouse)
            said.setContentsMargins(Switch.TRACK.width() + SPACE_S, 0, 0, 0)  # (under the words of its switch)
            said.hide()
            compared.body.addWidget(said)
        layout.addWidget(compared)

        layout.addSpacing(SPACE_L)
        numbers, histogram = Section("Numbers"), self.histogram
        self.numbers = ValueRows({name: name for name in NUMBERS}, NUMBERS, values_at=NAMES)
        self.numbers.setAccessibleName("Numbers of the region")
        self.numbers.say("Pixels", f"{histogram.values.size:,}", taken=str(histogram.values.size))
        for name, value in (
            ("Peak", histogram.high), ("Lowest", histogram.low), ("Mean", histogram.mean), ("Median", histogram.median),
            ("Standard deviation", histogram.std),
        ):
            self.numbers.say(name, readable_number(value), histogram.unit, f"{value:.9g}")
        numbers.body.addWidget(self.numbers)
        layout.addWidget(numbers)
        layout.addStretch()
        page = ScrollPage(column)
        page.setFixedWidth(COLUMN + SPACE_L)
        return page

    @staticmethod
    def _switch(layout, text, tip):
        switch = Switch(text)
        switch.setToolTip(tip)
        layout.addWidget(switch, 0, Qt.AlignLeft)
        return switch

    def _drawn(self):
        return {"logarithmic": self.logarithmic.isChecked(), "marked": self.marked.isChecked(), "curves": self.curves}

    def count_now(self):
        if self._settle.isActive():
            self.count()

    def count(self):
        """Count the values in the bars that are set, and show them."""
        self._settle.stop()
        histogram = self.histogram
        self.bars = bars = histogram.bars(self.bins.value(), self.span.span)
        self.span.show_counted(bars)
        ways = {"Gaussian": histogram.gaussian, "Poisson": histogram.poisson}
        self.curves = [ways[name](bars) for name, switch in self.switches.items() if switch.isChecked()]
        found = {curve.name: curve.said for curve in self.curves}
        for name, said in self.said.items():
            said.setText(found.get(name, ""))
            said.setVisible(name in found)
        self.plot.show_bars(histogram, bars, **self._drawn())

    def closeEvent(self, event):
        self._settle.stop()
        super().closeEvent(event)
