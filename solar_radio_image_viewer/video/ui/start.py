"""
The window while there are no images yet that a video could be made of: what it
is for, and the ways to some.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QPushButton, QStackedWidget

from ...ui.recent_files import recent_folders
from ...ui.saving import told_path
from ...ui.widgets import discard, empty_note, empty_page, link_button

WHAT_IT_DOES = (
    "A video shows the images of a folder one after another,\n"
    "drawn as the main window shows an image"
)
RECENT = 4  # folders


class StartMixin:
    """The window without images. Mixed into VideoCreationDialog."""

    def _make_start_page(self, panel):
        """The place of the preview ``panel``, which comes into it with the images."""
        self.start_button = QPushButton("Choose a folder…")
        self.start_button.setToolTip("Choose the folder of the images")
        self.start_button.setAutoDefault(False)
        self.start_button.clicked.connect(lambda: self.browse_input_directory())
        start = empty_page(empty_note(WHAT_IT_DOES), self.start_button)
        self._recent = []
        self._start_column = start.layout()
        self._pages = QStackedWidget()
        for page in (start, panel):
            self._pages.addWidget(page)
        self._pages.setCurrentWidget(panel)
        return self._pages

    def _show_whether_empty(self, plan):
        """Without a folder there is nothing to set: the window says what it is for
        instead."""
        empty = plan.problem is not None and plan.problem[0] == "No folder" and self.remote is None
        self._pages.setCurrentIndex(0 if empty else 1)
        self.settings.setVisible(not empty)
        if empty:
            self._offer_recent()

    def _offer_recent(self):
        for link in self._recent:
            discard(link)
        self._recent = []
        for folder in recent_folders()[:RECENT]:
            link = link_button(told_path(folder), lambda _=False, folder=folder: self._begin_with(folder))
            link.setToolTip(folder)
            self._recent.append(link)
            self._start_column.insertWidget(self._start_column.count() - 1, link, 0, Qt.AlignHCenter)

    def _begin_with(self, folder):
        self._show_folder(folder)
        self.preview_input_files()
