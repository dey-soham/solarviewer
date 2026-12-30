"""
What every window of the application gets as it opens.

All that is in it has its place before it is painted (``geometry.lay_out_first``).

A message box gets the look of the program's (``ui.errors.dress``), whoever
made it: Qt makes some itself, such as the question of its file dialog whether
to replace a file. That file dialog, which shows where the desktop has none to
lend, gets the drawings of the other lists of files.

A modal dialog moves on its own: GNOME attaches it to the window it belongs
to, where it opens glued to that window's title bar and can't be moved apart
from it. Where the desktop does that, the modal dialogs of a window passed to
``free_modal_dialogs`` are let go of it as they open: still modal and opened over
it, but moved around freely, as the other windows of the application are. (On
Wayland one that is let go of could fall behind the window that waits for it.)
Short questions (message boxes, input prompts) and file pickers stay attached, as
is usual for them.
"""

import os
from functools import lru_cache

from PyQt5 import sip
from PyQt5.QtCore import QDateTime, QDir, QEvent, QFileInfo, QObject, QSize, Qt
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QFileIconProvider,
    QFileSystemModel,
    QInputDialog,
    QMessageBox,
    QStyledItemDelegate,
    QTreeView,
)

from ..utils.sizes import size_text
from . import geometry
from .errors import dress
from .icons import icon
from .qt_exit import before_qt_exit
from .styles import SPACE_S

FILES_SIZE = QSize(800, 480)  # Qt's file dialog at least
CELL_ROOM = SPACE_S + 3  # at each side of a cell's text
DRAWN_AS = {".svsession": "app-window", ".crtf": "region", ".reg": "region"}  # by the end of a file's name
_ROOT = "freesModalDialogs"  # (property of the windows registered)
_ATTACHED = (QMessageBox, QInputDialog, QFileDialog)


class _Watch(QObject):
    def eventFilter(self, obj, event):
        if event.type() == QEvent.UpdateRequest:
            geometry.lay_out_first()
        if event.type() != QEvent.Show:
            return False
        if isinstance(obj, QMessageBox):
            dress(obj)
        elif isinstance(obj, QFileDialog):
            dress_files(obj)
        elif (
            isinstance(obj, QDialog)
            and not isinstance(obj, _ATTACHED)
            and obj.isWindow()
            and obj.isModal()
            and _registered(obj.parentWidget())
            and geometry.fastens_dialogs()
        ):
            handle = obj.windowHandle()
            if handle is not None:
                handle.setTransientParent(None)
        return False


def _registered(widget):
    while widget is not None:
        if widget.property(_ROOT):
            return True
        widget = widget.parentWidget()
    return False


class _FileIcons(QFileIconProvider):
    """What is in a folder, in the drawings of the program: by the names alone,
    as it is asked of every file there at once."""

    def icon(self, what):
        if isinstance(what, QFileInfo):
            return icon(self._drawing(what))
        return icon({QFileIconProvider.File: "file", QFileIconProvider.Folder: "folder"}.get(what, "monitor"))

    @staticmethod
    def _drawing(file):
        from ..processing.fits_io import named_as_casa_image, named_as_fits, named_as_spectrum

        name = file.fileName()
        if file.isRoot():
            return "monitor"
        if file.isDir():
            if file.absoluteFilePath() == QDir.homePath():
                return "house"
            return "table" if name.lower().endswith(".ms") else "image" if named_as_casa_image(name) else "folder"
        if named_as_fits(name):
            return "spectrum" if named_as_spectrum(name) else "image"
        return DRAWN_AS.get(os.path.splitext(name)[1].lower(), "file")


@lru_cache(maxsize=None)
def _file_icons():
    return _FileIcons()  # (one, which stays: a dialog does not keep its own)


class _Sizes(QStyledItemDelegate):
    """How large each file is as every other list says it: Qt counts in KiB and MiB."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        files = index.model()
        if isinstance(files, QFileSystemModel) and not files.isDir(index):  # (a folder has no size)
            option.text = size_text(files.size(index))


@lru_cache(maxsize=None)
def _sizes():
    return _Sizes()  # (one as well)


def dress_files(dialog):
    """Give the QFileDialog ``dialog``, about to show, the drawings of the
    program, as large as in its other lists, their way to say a size, and columns
    that hold what stands in them: Qt has them for smaller letters, and nothing beside these."""
    table = dialog.findChild(QTreeView, "treeView")
    if table is None:
        return  # (it is the desktop's own, which takes nothing from here)
    dialog.setIconProvider(_file_icons())
    dialog.setHistory(dialog.history())  # (what stands for the folder it is in is drawn again)
    for view in dialog.findChildren(QAbstractItemView):
        view.setIconSize(QSize(16, 16))

    table.setItemDelegateForColumn(1, _sizes())
    dialog.resize(dialog.size().expandedTo(FILES_SIZE))
    width = table.fontMetrics().horizontalAdvance
    times = [QDateTime(2028, 12, 28, hour, 58).toString(Qt.SystemLocaleShortDate) for hour in (10, 22)]
    widest = ("1023.88 MiB", "svsession File", max(times, key=width))  # (AM is wider than PM)
    for column, text in enumerate(widest, 1):
        room = width(text) + 2 * CELL_ROOM
        if table.header().sectionSize(column) < room:  # (Qt keeps the widths that the user gave them)
            table.header().resizeSection(column, room)


_watch = None


def watch_window(window):
    """See to ``window``, a dialog or a main window. The style of the application asks
    this for every one that gets its look (:mod:`popups`): a filter on the whole
    application would be asked 17,000 times for one new tab."""
    global _watch
    if _watch is None:
        _watch = _Watch()
        before_qt_exit(_stop_watching)
    window.installEventFilter(_watch)


def free_modal_dialogs(window):
    """Let the modal dialogs opened from ``window`` (or its children) be
    moved apart from it."""
    window.setProperty(_ROOT, True)


def _stop_watching():
    """Destroying windows at exit must not run this filter (see qt_exit)."""
    if _watch is not None and not sip.isdeleted(_watch):
        sip.delete(_watch)
