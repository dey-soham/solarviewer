"""
What is taken along of a plot that is painted by itself, of the profile of a cut and of the
histogram of a region: its numbers as cells for a spreadsheet and as a CSV file, the plot as
a figure and as a picture; and the menu of a click on it with the right button.
"""

import csv

from PyQt5.QtCore import QPoint, QRect
from PyQt5.QtWidgets import QMenu

from ..ui.messages import copy_picture, not_saved, toast
from ..ui.plot_window import add_files, add_moves
from ..ui.saving import ask_save_path
from ..utils.whole_files import whole_file


class PlotFiles:
    """For a widget with such a ``plot`` (ui/painted_plot.PaintedPlot), of a ``kind`` of thing
    ("profile"). The rest it says when it is asked."""

    kind = ""

    def ready(self):
        """Whether there is something to take along; what was changed a moment ago is in it then."""
        return True

    def table(self):
        """(the lines over the table in a file, its columns [(the name in a file, the title for
        a spreadsheet, the numbers)])."""
        raise NotImplementedError

    def file_stem(self):
        """The path of a file of it, without its ending."""
        raise NotImplementedError

    def as_figure(self):
        """What the window of every figure draws of it (dialogs/figure_window.Drawn)."""
        raise NotImplementedError

    def copy_numbers(self):
        raise NotImplementedError

    # -------------------------------------------------------- the same for all
    @staticmethod
    def cells(columns):
        """The columns of the table as the cells of a spreadsheet, their titles first."""
        lines = ["\t".join(title for _name, title, _numbers in columns)]
        rows = zip(*(numbers.tolist() for _name, _title, numbers in columns))
        return lines + ["\t".join("" if value != value else f"{value:.9g}" for value in row) for row in rows]

    def save_numbers(self):
        """The table, as a CSV file."""
        if not self.ready():
            return
        head, columns = self.table()
        path, _ = ask_save_path(
            self.window(), f"Save the {self.kind}", f"{self.file_stem()}.csv", "CSV files (*.csv)", ".csv"
        )
        if not path:
            return
        try:
            with whole_file(path) as unfinished, open(unfinished, "w", newline="", encoding="utf-8") as f:
                f.writelines(f"# {line}\n" for line in head)
                writer = csv.writer(f, lineterminator="\n")
                writer.writerow([name for name, _title, _numbers in columns])
                writer.writerows(zip(*(numbers.tolist() for _name, _title, numbers in columns)))
        except OSError as e:
            not_saved(self, path, e, self.save_numbers)
            return
        toast(self, f"{self.kind.capitalize()} saved", path=path)

    def save_figure(self):
        """The plot as it is in view, in the window of every figure."""
        from ..dialogs.figure_window import save_plot  # (with the first figure: it takes a while to load)

        if self.ready():
            save_plot(self.window(), self.as_figure(), self.file_stem())

    def copy_picture(self):
        """The plot as it is seen, with the ground that it stands on."""
        window, plot = self.window(), self.plot
        copy_picture(self, window.grab(QRect(plot.mapTo(window, QPoint()), plot.size())))

    def add_save_menu(self, button):
        menu = QMenu(button)
        menu.addAction("Save numbers…", self.save_numbers)
        menu.addAction("Save figure…", self.save_figure)
        button.setMenu(menu)

    def show_plot_menu(self, at, plot):
        """What can be done with the ``plot``, at that place of it. It stands on a card: the
        keys are those of the window round it."""
        if plot.ground().isEmpty():
            return  # (it says why there is none)
        menu = QMenu(plot)
        add_moves(menu, plot.moves, keys=False)
        add_files(menu, self.copy_picture, self.save_figure, self.copy_numbers, self.save_numbers, keys=False)
        menu.exec_(plot.mapToGlobal(at))
        menu.deleteLater()
