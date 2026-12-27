"""
The files a pane steps through: the File list window, to pick one of them,
and the file filter, which says which of its folder's files those are.
"""

import fnmatch
import os

from PyQt5 import sip
from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtGui import QFont, QFontMetrics
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
)

from ..ui.geometry import fit_to_screen, needed_height
from ..ui.icons import as_search_field
from ..ui.styles import SPACE_M, SPACE_S, set_hand_cursor
from ..ui.widgets import ElidedLabel, as_typed, button_bar, dialog_layout, empty_note


def _files(count):
    return f"{count:,} file{'' if count == 1 else 's'}"


class FileListWindow(QDialog):
    """The files ``pane`` steps through, by name, the one shown in bold and
    the base of a difference named so: to find one and open it. It follows
    the pane (``refresh``): to another folder or filter, to files written
    since, and to the image shown."""

    def __init__(self, pane):
        super().__init__(pane)
        self._pane = pane
        self._listed = []  # the paths in the list, in its order
        self._shown = None  # the path in bold ("" when the list leaves it out)
        self._base = ""  # the path marked as the base of the difference shown
        self.setWindowTitle("File list")
        set_hand_cursor(self)
        self.setMinimumSize(440, 300)
        layout = dialog_layout(self)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search files…")
        as_search_field(self.search)
        self.search.setToolTip("The files whose names have all these words. Enter opens the one selected")
        self.search.textChanged.connect(self._search)
        self.search.installEventFilter(self)
        layout.addWidget(self.search)

        # Where they are, and how many the filter and the search leave
        row = QHBoxLayout()
        row.setSpacing(SPACE_M)
        self.folder = ElidedLabel(role="Meta", mode="path")
        self.count = QLabel()
        self.count.setObjectName("Meta")
        self.count.setToolTip("The file filter, and the files it lets through")
        row.addWidget(self.folder, 1)
        row.addWidget(self.count)
        layout.addLayout(row)

        self.list = QListWidget()
        self.list.setUniformItemSizes(True)  # (thousands of files)
        # A name too long for the window keeps its start and its end
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.itemDoubleClicked.connect(lambda _item: self.open_selected())
        self.list.currentItemChanged.connect(lambda *_: self._offer_open())
        self.nothing = empty_note("")
        self._pages = QStackedWidget()
        self._pages.addWidget(self.list)
        self._pages.addWidget(self.nothing)
        layout.addWidget(self._pages, 1)

        box, buttons = button_bar(
            primary=("Open", self.open_selected),
            secondary=("Close", self.close),
            extras=[("Filter…", pane._show_filter_dialog)],
        )
        self.open_button = buttons["Open"]
        self.open_button.setToolTip("Show the file selected in the image's pane (Enter)")
        buttons["Filter…"].setToolTip("Which files of the folder to list and step through")
        layout.addWidget(box)

        self.refresh()
        self.search.setFocus()
        # Wide enough for the names, which often differ in their middle only
        longest = max((self.list.item(row).text() for row in range(self.list.count())), key=len, default="")
        font = self.list.font()
        font.setWeight(QFont.DemiBold)
        around = self.width() - self.list.viewport().width() + 60  # (margins, scroll bar)
        name = QFontMetrics(font).horizontalAdvance(longest)
        fit_to_screen(self, min(max(550, name + around), 1000), 700)

    # -------------------------------------------------------- the pane's list
    def refresh(self):
        """Show what the pane steps through now, and the image it shows."""
        pane = self._pane
        files = pane._file_list
        if files != self._listed:
            self._list(files)
        place = pane._file_list_index
        shown = files[place] if 0 <= place < len(files) else ""
        if shown != self._shown:
            self._mark(place, shown)
        place = pane.base_place()
        base = files[place] if place >= 0 else ""
        if base != self._base:
            self._name_base(base)
        folder = pane._remote_base_dir if pane._is_remote_mode else pane._file_base_dir
        self.folder.setFullText(folder or "")
        self._say()

    def _list(self, files):
        """``files`` in the list: those there already keep their rows, with
        the selection and the scroll position."""
        kept = set(files) & set(self._listed)
        self.list.setUpdatesEnabled(False)
        try:
            for row in range(len(self._listed) - 1, -1, -1):
                if self._listed[row] not in kept:
                    self.list.takeItem(row)
            if [path for path in self._listed if path in kept] != [path for path in files if path in kept]:
                self.list.clear()  # (in another order)
                kept = set()
            for row, path in enumerate(files):
                if path in kept:
                    continue
                item = QListWidgetItem(os.path.basename(path.rstrip("/")))
                item.setData(Qt.UserRole, path)
                item.setToolTip(as_typed(path))
                self.list.insertItem(row, item)
        finally:
            self.list.setUpdatesEnabled(True)
        self._listed = list(files)
        if not kept:
            self._shown = None  # (all new: the image shown is to be found again)
        if self._base not in kept:
            self._base = ""
        self._search()

    def _mark(self, place, shown):
        """The image shown is ``shown``, in row ``place``: stronger, and selected."""
        font = self.list.font()
        for row, path in enumerate(self._listed):
            if path in (shown, self._shown):
                font.setWeight(QFont.DemiBold if path == shown else QFont.Normal)
                self.list.item(row).setFont(font)
        self._shown = shown
        if place >= 0 and not self.list.item(place).isHidden():
            self.list.setCurrentRow(place)
            self._scroll_to_current()

    def _name_base(self, base):
        """The image others are compared with is ``base``, or none ("")."""
        for row, path in enumerate(self._listed):
            if path in (base, self._base):
                item, name = self.list.item(row), os.path.basename(path.rstrip("/"))
                item.setText(f"{name} · base" if path == base else name)
                item.setToolTip(as_typed(f"{path}\nThe others are compared with this one" if path == base else path))
        self._base = base

    def _scroll_to_current(self):
        """The file selected is in sight, with those around it."""
        item = self.list.currentItem()
        if item is not None and not self.list.viewport().rect().contains(self.list.visualItemRect(item)):
            self.list.scrollToItem(item, QListWidget.PositionAtCenter)

    def showEvent(self, event):
        super().showEvent(event)
        self._scroll_to_current()

    def changeEvent(self, event):
        # Come back to, it lists what was written to the folder meanwhile
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self._pane.refresh_file_list()
        super().changeEvent(event)

    # ------------------------------------------------------------- the search
    def _search(self):
        """List the files whose names have every word searched for."""
        words = self.search.text().lower().split()
        first = None
        for row in range(self.list.count()):
            item = self.list.item(row)
            found = all(word in item.text().lower() for word in words)
            item.setHidden(not found)
            if found and first is None:
                first = item
        current = self.list.currentItem()
        if current is None or current.isHidden():
            place = self._pane._file_list_index
            if 0 <= place < self.list.count() and not self.list.item(place).isHidden():
                first = self.list.item(place)
            self.list.setCurrentItem(first)
        self._scroll_to_current()
        self._say()

    def _say(self):
        total = self.list.count()
        left = sum(not self.list.item(row).isHidden() for row in range(total))
        files = _files(total) if left == total else f"{left} of {_files(total)}"
        self.count.setText(f"{self._pane._file_filter_pattern} · {files}")
        if left == 0:
            self.nothing.setText(
                f"No file name has “{self.search.text().strip()}”" if total
                else f"No file here matches {self._pane._file_filter_pattern}" if self._pane._shown_path()
                else "Open an image to list the files of its folder"
            )
        self._pages.setCurrentIndex(0 if left else 1)
        self._offer_open()

    def eventFilter(self, watched, event):
        # The arrows move in the list while the search has the keyboard
        if (
            watched is self.search
            and event.type() == QEvent.KeyPress
            and event.key() in (Qt.Key_Down, Qt.Key_Up, Qt.Key_PageDown, Qt.Key_PageUp)
        ):
            QApplication.sendEvent(self.list, event)
            return True
        return super().eventFilter(watched, event)

    # --------------------------------------------------------------- opening
    def _selected(self):
        item = self.list.currentItem()
        return None if item is None or item.isHidden() else item.data(Qt.UserRole)

    def _offer_open(self):
        self.open_button.setEnabled(self._selected() is not None)

    def open_selected(self):
        """Open the file selected in the pane, and go on listing."""
        path = self._selected()
        if path is not None:
            self._pane.open_listed(path)


class FileFilterDialog(QDialog):
    """Which files of its folder ``pane`` steps through: a pattern, with
    the number of files it lets through as one types. ``pattern()`` is the
    glob asked for."""

    def __init__(self, pane):
        super().__init__(pane)
        self.setWindowTitle("File filter")
        set_hand_cursor(self)
        self.setMinimumWidth(420)
        layout = dialog_layout(self)
        words = QLabel(
            "Which files to step through and to list. * stands for any part of a "
            "name, as in *-image.fits or chunk_*.fits; a word alone is looked for "
            "anywhere in the name."
        )
        words.setWordWrap(True)
        layout.addWidget(words)
        self.entry = QLineEdit(pane._file_filter_pattern)
        self.entry.setToolTip("* any part of a name, ? any one character, [0-9] one of these")
        self.entry.setAccessibleName("File filter")
        self.entry.selectAll()
        self.entry.textChanged.connect(self._count)
        layout.addWidget(self.entry)
        self.count = QLabel()
        self.count.setObjectName("Hint")
        self.count.setWordWrap(True)
        layout.addWidget(self.count)
        layout.addSpacing(SPACE_S)
        box, buttons = button_bar(
            primary=("Apply", self.accept),
            secondary=("Cancel", self.reject),
            extras=[("All files", lambda: self.entry.setText("*"))],
        )
        buttons["All files"].setToolTip("Every image of the folder, whatever its name (*)")
        layout.addWidget(box)

        self._names = None  # of all the folder's images, once listed
        self._folder = pane._folder_name()
        pane.list_folder_names(self._listed)
        self._count()

    def pattern(self):
        """The glob asked for: a word without wildcards is any name with it."""
        text = self.entry.text().strip()
        if not text:
            return "*"
        return text if any(mark in text for mark in "*?[") else f"*{text}*"

    def _listed(self, names):
        if not sip.isdeleted(self):  # (closed before the folder was listed)
            self._names = names
            self._count()

    def _count(self):
        if self._names is None:
            self.count.setText(f"Listing {self._folder}…")
        else:
            found = sum(fnmatch.fnmatch(name, self.pattern()) for name in self._names)
            self.count.setText(
                f"{f'{found:,}' if found else 'None'} of {_files(len(self._names))} in {self._folder} "
                f"match{'es' if found == 1 else ''} {self.pattern()}"
            )
        self.setMinimumHeight(needed_height(self, self.minimumWidth()))
