"""
The clipboard, in the menu Edit: what the active pane shows, as a picture, as
numbers or as a script that draws it; and the path that was copied elsewhere,
opened.
"""

import os

from PyQt5.QtWidgets import QApplication

from ..processing.workers import reason
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import busy
from ..ui.errors import show_error, show_warning
from ..ui.messages import toast
from ..ui.open_image import path_from_text
from ..ui.styles import theme_manager

SHARPER = 2  # times the pixels a picture has on the screen
AS_PYTHON = "Copy a script that draws this picture from its file, with astropy and Matplotlib"
MOST_PATHS = 50  # as many lines as anybody copies paths in: more are a text about something
SAID_MS = 8000


class CopyingMixin:
    """Copies what the active pane shows, and opens what was copied.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``copy_region_numbers``, ``_drawn_panes``, ``open_path``, ``open_paths``, ``_tab_to_export``, ``statusBar``, ``tab_widget``
    """

    def copy_picture(self):
        """Edit > Copy picture: the image of the active pane as it is on the
        screen, with its regions, in more pixels than it has there."""
        pane = self._tab_to_export()
        if pane is None or self._drawn_panes(pane) is None:
            return
        from ..dialogs.export_figure import as_image
        from .figure_page import draw_page
        from .pane_figure import Shown

        with busy("Copying the picture…", self):
            page = draw_page({pane: (0, 0)}, dark=theme_manager.is_dark, shown=Shown(regions=True), compact=True)
            dpi = SHARPER * pane.figure.dpi
            picture = as_image(page.pixels(dpi), dpi)
        QApplication.clipboard().setImage(picture)
        what = f"Picture of {pane.shown_name()}" if pane.overview_open() else "Picture"  # (it is not in sight)
        toast(self, f"{what} copied, {picture.width():,} × {picture.height():,} pixels")

    def copy_as_python(self):
        """Edit > Copy as Python: a script that draws the figure of the
        active pane from its file."""
        pane = self._tab_to_export()
        if pane is None or self._drawn_panes(pane) is None:
            return
        from .pane_script import CannotWrite, image_in, python_script

        path = pane.source_path()
        try:
            found = run_in_thread(self, f"Reading {os.path.basename(path)}…", image_in, path)
            with busy("Writing the script…", self):
                script = python_script(pane, found)
        except Cancelled:
            self.statusBar().showMessage("Cancelled", SAID_MS)
        except CannotWrite as why:
            show_warning(self, "This cannot be copied as Python", str(why))
        except OSError as e:
            show_error(self, "Could not copy it as Python", f"The file of the image could not be read: {reason(e)}")
        else:
            QApplication.clipboard().setText(script)
            toast(self, f"Python script copied, {len(script.splitlines())} lines", "Paste it into a file or a notebook: it draws this figure.")

    @staticmethod
    def why_not_as_python(pane):
        """Why a script cannot draw what ``pane`` shows, "" if it can."""
        if pane.image_plot is None:
            return "The picture is not drawn yet"
        from .pane_script import why_no_script

        return why_no_script(pane)

    def copy_numbers(self):
        """Edit > Copy numbers: those of the selected region, as the page
        Measure has them, or, with none, of the whole image."""
        pane = self._tab_to_export()
        if pane is None:
            return
        if pane.selected_region is not None:
            self.copy_region_numbers()
            return
        QApplication.clipboard().setText(image_numbers(pane))
        toast(self, "Numbers of the whole image copied")

    def copy_path(self):
        """Edit > Copy path: that of the image on the screen, as the page Info
        names it: of one on a server with the account there, which Paste path
        takes as well."""
        pane = self.tab_widget.currentWidget()
        image = pane._server_image
        path = pane.image_on_screen()[0] if image is None else image.place
        QApplication.clipboard().setText(path)
        if image is None:
            toast(self, "Path copied", path=path)
        else:
            toast(self, "Path copied", path)

    def paste_path(self):
        """Edit > Paste path: open the file, or each of the files, whose path
        is on the clipboard, copied in a terminal or a file manager."""
        paths = paths_on_clipboard()
        if not paths:
            toast(self, "There is no path on the clipboard", "Copy that of an image first, in a terminal or a file manager.",
                  tone="warning")
            return
        gone = [path for path in paths if not os.path.exists(path)]
        if gone and not self.tab_widget.currentWidget().open_server_place(gone[0]):
            toast(self, "There is no such file or folder", gone[0], tone="warning")
        elif len(paths) == 1:
            self.open_path(os.path.abspath(paths[0]), chosen=True)
        elif not gone:
            self.open_paths([os.path.abspath(path) for path in paths])


def paths_on_clipboard():
    """The paths that were copied: files in a file manager, or lines of text
    that name one each. None of a text that is something else."""
    copied = QApplication.clipboard().mimeData()
    if copied is None:
        return []
    if copied.hasUrls():
        return [url.toLocalFile() for url in copied.urls() if url.isLocalFile()]
    paths = [path_from_text(line) for line in copied.text().splitlines() if line.strip()]
    return paths if len(paths) <= MOST_PATHS and all(looks_like_path(path) for path in paths) else []


def looks_like_path(text):
    """Whether ``text`` can be meant as a path: it is there, or is written as one."""
    return bool(text) and len(text) < 4096 and (os.sep in text or os.path.exists(text))


def image_numbers(pane):
    """The numbers of the whole image of ``pane``, a line each, as those of a
    region are copied."""
    unit = pane.value_unit()
    units = {name: "" if name.endswith("DR") else unit for name in pane.image_statistics}
    lines = [f"{pane.shown_title()}, Stokes {pane.stokes_combo.currentText()}: the whole image"]
    lines += [f"{name}\t{value:.9g}\t{units[name]}".rstrip() for name, value in pane.image_statistics.items()]
    return "\n".join(lines) + "\n"
