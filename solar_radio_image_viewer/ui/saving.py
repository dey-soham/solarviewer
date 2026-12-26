"""
Saving a file where the user says, and showing where it is.
"""

import os

from PyQt5.QtCore import QBuffer, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QFileDialog, QMessageBox

from ..processing.fits_io import is_casa_image
from ..utils.whole_files import whole_file


def ask_save_path(parent, title, name, filters, *suffixes):
    """Where the user says to save, and the filter chosen; ``("", "")`` for
    nowhere. A name without one of ``suffixes`` gets that of the filter, or
    else the first: the file dialog has asked about the name as typed only,
    so this asks before a file that bears the full one is replaced."""
    while True:
        path, chosen = QFileDialog.getSaveFileName(parent, title, name, filters)
        if not path or path.lower().endswith(suffixes):
            return path, chosen
        path += next((suffix for suffix in suffixes if f"*{suffix})" in chosen), suffixes[0])
        if not os.path.exists(path) or QMessageBox.question(
            parent, "Replace the file?", f"{os.path.basename(path)} is already in this folder. Replace it?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) == QMessageBox.Yes:
            return path, chosen
        name = path


def save_image(image, path, kind):
    """The QImage ``image`` as the file ``path`` of ``kind`` ("PNG"), whole or
    not at all: raises OSError if it could not be written. (Qt would say that
    it was, of one that no longer fitted on the disk.)"""
    data = QBuffer()
    data.open(QBuffer.WriteOnly)
    if not image.save(data, kind):
        raise OSError(f"It cannot be written as {kind}")
    with whole_file(path) as unfinished, open(unfinished, "wb") as file:
        file.write(data.data())


def show_in_folder(path):
    """Open the folder holding ``path`` in the system's file manager."""
    folder = path if os.path.isdir(path) and not is_casa_image(path) else os.path.dirname(os.path.abspath(path))
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
