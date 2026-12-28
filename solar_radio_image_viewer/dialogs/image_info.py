"""
The Image metadata window: what an image file says of itself.
"""

import os

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QLineEdit,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..processing.metadata import SECTIONS, format_metadata_text
from ..ui.geometry import fit_to_screen
from ..ui.header_table import HeaderTable, ValuesTable
from ..ui.icons import as_search_field
from ..ui.styles import SPACE_S, set_hand_cursor
from ..ui.widgets import ElidedLabel, as_typed, button_bar, dialog_layout, empty_note


class ImageInfoDialog(QDialog):
    """``metadata`` (from get_image_metadata) of the file ``imagename``: a tab
    for each of its sections and one for the whole header, with a filter.
    ``note`` is a line under the file's name."""

    _last_tab = None

    def __init__(self, parent, metadata, imagename, note=""):
        super().__init__(parent)
        self.imagename = imagename
        self._text = format_metadata_text(metadata, imagename)
        name = os.path.basename(imagename.rstrip("/"))
        self.setWindowTitle(f"{name} — Metadata")
        self.setMinimumSize(560, 420)

        layout = dialog_layout(self)
        title = ElidedLabel(name, "DetailName")
        title.setToolTip(as_typed(imagename))
        layout.addWidget(title)
        if note:
            layout.addWidget(ElidedLabel(note, "Meta"))

        tabs = QTabWidget()
        for section, section_title in SECTIONS:
            if section in metadata:
                tabs.addTab(self._page(ValuesTable(metadata[section])), section_title)
        tabs.addTab(self._header_page(metadata["raw_header"]), "Header")
        tabs.setTabToolTip(tabs.count() - 1, "Every line of the image's FITS header, as the file has it")
        # The tab looked at last, in the window before
        titles = [tabs.tabText(i) for i in range(tabs.count())]
        if ImageInfoDialog._last_tab in titles:
            tabs.setCurrentIndex(titles.index(ImageInfoDialog._last_tab))
        tabs.currentChanged.connect(lambda i: setattr(ImageInfoDialog, "_last_tab", tabs.tabText(i)))
        layout.addWidget(tabs, 1)

        box, buttons = button_bar(secondary=("Close", self.close), extras=[("Copy", self._copy)])
        self.copy_button = buttons["Copy"]
        self.copy_button.setToolTip("Copy all of it as text: the path, what each tab says and the header")
        layout.addWidget(box)
        # (the window's own timer: it may be closed before)
        self._copied = QTimer(self)
        self._copied.setSingleShot(True)
        self._copied.timeout.connect(lambda: self.copy_button.setText("Copy"))
        set_hand_cursor(self)
        fit_to_screen(self, 760, 620)

    def _page(self, *widgets):
        """A tab with ``widgets`` one under the other."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, SPACE_S, 0, 0)
        for widget in widgets:
            layout.addWidget(widget)
        return page

    def _header_page(self, header):
        """The header under a filter."""
        self._filter = QLineEdit()
        self._filter.setPlaceholderText("Filter keywords, values and comments…")
        self._filter.setToolTip("Only the lines of the header that hold this text")
        as_search_field(self._filter)
        self._filter.textChanged.connect(self._show_matching)
        self._header = HeaderTable(header)
        self._nothing = empty_note("")
        self._pages = QStackedWidget()
        self._pages.addWidget(self._header)
        self._pages.addWidget(self._nothing)
        return self._page(self._filter, self._pages)

    def _show_matching(self, text):
        self._nothing.setText(f"No line of the header has “{text}”")
        self._pages.setCurrentIndex(0 if self._header.show_matching(text) else 1)

    def _copy(self):
        QApplication.clipboard().setText(self._text)
        self.copy_button.setText("Copied")
        self._copied.start(1500)
