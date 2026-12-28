"""
Image > Copy picture and Copy as Python: what the active pane shows, on the
clipboard.
"""

import os

from PyQt5.QtCore import QEvent
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QApplication, QLabel

from ..processing.workers import reason
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import busy
from ..ui.errors import IMAGE_NEEDED, show_error, show_warning
from ..ui.messages import toast
from ..ui.styles import theme_manager

SHARPER = 2  # times the pixels a picture has on the screen
AS_PYTHON = "Copy a script that draws this figure from its file, with astropy and Matplotlib"


class CopyingMixin:
    """Copies what the active pane shows.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_action``, ``_drawn_panes``, ``_tab_to_export``, ``statusBar``, ``tab_widget``
    """

    def create_copy_commands(self, menu):
        """Image > Copy picture and Copy as Python, in ``menu``."""
        self._action(menu, "Copy picture", self.copy_picture,
                     "Put the image on the clipboard as this pane shows it, twice as sharp", "Ctrl+C", IMAGE_NEEDED)
        self.copy_python_action = self._action(
            menu, "Copy as Python", self.copy_as_python, AS_PYTHON, needs=IMAGE_NEEDED)
        menu.aboutToShow.connect(self._check_copy_as_python)

    def event(self, event):
        """While some words of a label are selected, Ctrl+C is theirs (a label
        does not say so: the question comes up to its window)."""
        if event.type() == QEvent.ShortcutOverride and event.matches(QKeySequence.Copy):
            words = QApplication.focusWidget()
            if isinstance(words, QLabel) and words.hasSelectedText():
                event.accept()
                return True
        return super().event(event)

    def copy_picture(self):
        """Image > Copy picture: the image of the active pane as it is on the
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
        """Image > Copy as Python: a script that draws the figure of the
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
            self.statusBar().showMessage("Cancelled", 8000)
        except CannotWrite as why:
            show_warning(self, "This cannot be copied as Python", str(why))
        except OSError as e:
            show_error(self, "Could not copy it as Python", f"The file of the image could not be read: {reason(e)}")
        else:
            QApplication.clipboard().setText(script)
            toast(self, f"Python script copied, {len(script.splitlines())} lines", "Paste it into a file or a notebook: it draws this figure.")

    def _check_copy_as_python(self):
        """Grey Copy as Python, saying why, where a script cannot draw what
        the active pane shows."""
        pane = self.tab_widget.currentWidget()
        if pane is None or pane.current_image_data is None or pane.image_plot is None:
            return  # (greyed as all that needs an image)
        from .pane_script import why_no_script

        why_not = why_no_script(pane)
        self.copy_python_action.setEnabled(not why_not)
        self.copy_python_action.setStatusTip(why_not or AS_PYTHON)
        self.copy_python_action.setToolTip(why_not)
