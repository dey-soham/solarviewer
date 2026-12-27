"""
One dialog to open either kind of image: a FITS file, or a CASA image (a
folder). A dynamic spectrum is a FITS file too; the window sends it to the
Dynamic Spectrum Viewer.
"""

import os

from PyQt5.QtCore import QUrl
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHeaderView,
    QLabel,
    QListView,
    QToolButton,
    QTreeView,
)

from ..processing.fits_io import is_casa_image
from .busy import busy
from .geometry import fit_to_screen, move_alone

_PATTERNS = "*.fits *.fts *.fit *.fits.gz *.fts.gz *.fit.gz *.fz"
FITS_PATTERNS = f"{_PATTERNS} {_PATTERNS.upper()}"  # (the system's dialog minds the case)
IMAGE_FILTER = f"Images and dynamic spectra ({FITS_PATTERNS});;All files (*)"
SPECTRUM_FILTER = f"Dynamic spectra ({FITS_PATTERNS});;All files (*)"


def path_from_text(text):
    """The path that ``text``, typed or pasted, names: without the quotes a
    shell or a file manager puts round it, a file:// address as its path, "~"
    as the home folder and $DATA as what the environment says it is."""
    text = text.strip().strip("'\"")
    if text.startswith("file:"):
        return QUrl(text).toLocalFile()
    return os.path.expanduser(os.path.expandvars(text))


def copied_paths():
    """The paths on the clipboard: of the files copied in a file manager, or
    each line of a text as one."""
    copied = QApplication.clipboard().mimeData()
    paths = [url.toLocalFile() for url in copied.urls() if url.isLocalFile()]
    return paths or [path_from_text(line) for line in copied.text().splitlines() if line.strip()]


class _ImageDialog(QFileDialog):
    """A file dialog that takes a CASA image folder as the image, where a
    plain file dialog would go into it."""

    def __init__(self, parent, caption, directory):
        super().__init__(parent, caption, directory, IMAGE_FILTER)
        self.setFileMode(QFileDialog.ExistingFile)
        # Qt's own dialog: a native one cannot be told what to do with folders
        self.setOption(QFileDialog.DontUseNativeDialog, True)
        # "Images and dynamic spectra", without its fourteen patterns
        self.setOption(QFileDialog.HideNameFilterDetails, True)
        # It opens files: a slip of a key in it renames and deletes none
        self.setOption(QFileDialog.ReadOnly, True)
        self.findChild(QToolButton, "newFolderButton").hide()
        self.findChild(QToolButton, "toParentButton").setToolTip("The folder this one is in")
        hint = QLabel("A CASA image is a folder: select it and press Open, or double-click it.")
        hint.setObjectName("Hint")
        self.layout().addWidget(hint, self.layout().rowCount(), 0, 1, -1)
        # Room to tell long names apart
        self.setMinimumSize(560, 400)
        fit_to_screen(self, 1000, 620)
        self.casa_image = ""
        for view in (
            self.findChild(QListView, "listView"),
            self.findChild(QTreeView, "treeView"),
        ):
            if view is not None:
                view.activated.connect(self._on_activated)
        # Size, type and date whole; the name takes what is left
        tree = self.findChild(QTreeView, "treeView")
        if tree is not None:
            header = tree.header()
            header.setStretchLastSection(False)
            header.setSectionResizeMode(0, QHeaderView.Stretch)
            for column in range(1, header.count()):
                header.setSectionResizeMode(column, QHeaderView.ResizeToContents)

    def setVisible(self, visible):
        if visible:
            move_alone(self)  # (GNOME on X11 would fasten it to the viewer)
        super().setVisible(visible)

    def _on_activated(self, index):
        # A double-click; Qt's own handler, run first, has gone into the folder
        self._take_casa(self.directory().absolutePath())

    def _take_casa(self, path):
        """Close the dialog with ``path`` if it is a CASA image."""
        if not is_casa_image(path):
            return False
        self.casa_image = path
        QDialog.accept(self)
        return True

    def accept(self):
        # Open pressed, or Enter in the file name box, with a folder chosen
        files = self.selectedFiles()
        if files and self._take_casa(files[0]):
            return
        super().accept()


def choose_image(parent, caption="Open image or dynamic spectrum", directory=""):
    """A FITS file or CASA image chosen by the user, or "" if cancelled.

    A FITS file is chosen as in any file dialog; a CASA image by opening its
    folder (double-click it, or select it and press Open).
    """
    return next(iter(choose_images(parent, caption, directory, several=False)), "")


def choose_images(parent, caption, directory="", several=True):
    """The FITS files chosen by the user, or a CASA image; [] if cancelled."""
    # Building it lists the folder, which a dead network mount can hold up
    with busy("Opening the file chooser…", parent):
        dialog = _ImageDialog(parent, caption, directory)
    if several:
        dialog.setFileMode(QFileDialog.ExistingFiles)
    if dialog.exec_() != QDialog.Accepted:
        return []
    return [dialog.casa_image] if dialog.casa_image else dialog.selectedFiles()
