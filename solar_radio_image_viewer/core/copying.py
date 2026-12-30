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
from ..ui.messages import THE_PICTURE, clear_fault, copy_picture, fault, toast
from ..ui.open_image import copied_paths
from ..ui.product_names import product_words
from ..ui.styles import theme_manager
from ..utils.words import told_path

SHARPER = 2  # times the pixels a picture has on the screen
AS_PYTHON = "Copy a script that draws this picture from its file, with astropy and Matplotlib"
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
        from ..dialogs.figure_window import as_image
        from .figure_page import draw_page
        from .pane_figure import Shown

        with busy("Copying the picture…", self):
            page = draw_page({pane: (0, 0)}, dark=theme_manager.is_dark, shown=Shown(regions=True), compact=True)
            dpi = SHARPER * pane.figure.dpi
            picture = as_image(page.pixels(dpi), dpi)
        copy_picture(self, picture, f"Picture of {pane.shown_name()}" if pane.overview_open() else "Picture")  # (it is not in sight)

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
            self.statusBar().showMessage("Stopped: nothing was copied", SAID_MS)
        except CannotWrite as why:
            toast(self, "This cannot be copied as Python", str(why), tone="warning")
        except OSError as e:
            fault(pane, f"{os.path.basename(path)} could not be read", reason(e), about=THE_PICTURE)
        else:
            clear_fault(pane, THE_PICTURE)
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
        else:
            self.copy_image_numbers(pane)

    def copy_image_numbers(self, pane):
        """The numbers of the whole image of the ``pane``, and what they are of."""
        head = f"{pane.shown_title()}, {product_words(pane.stokes_combo.currentText())}: the whole image"
        QApplication.clipboard().setText("\n".join([head, *pane.image_numbers()]) + "\n")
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
            toast(self, "Path copied", path=path, puts_right=False)
        else:
            toast(self, "Path copied", path)

    def paste_path(self):
        """Edit > Paste path: open the file, or each of the files, whose path
        is on the clipboard, copied in a terminal or a file manager; or the
        image of the server connected to that Copy path gave the place of.
        Those of several that are gone are said once the others are open."""
        paths = copied_paths()
        if not paths:
            toast(self, "There is no path on the clipboard", "Copy that of an image first, in a terminal or a file manager.",
                  tone="warning")
            return
        if not any(map(os.path.exists, paths)):
            if not self.tab_widget.currentWidget().open_server_place(paths[0]):
                several = f"None of the {len(paths):,} copied files is there" if len(paths) > 1 else ""
                toast(self, several or "There is no such file or folder", told_path(paths[0]), tone="warning")
        elif len(paths) == 1:
            self.open_path(os.path.abspath(paths[0]), chosen=True)
        else:
            self.open_paths([os.path.abspath(path) for path in paths])
