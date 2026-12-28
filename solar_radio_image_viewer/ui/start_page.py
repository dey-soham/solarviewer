"""
The page of a window that has no images to work on yet: what the window is for, the ways
to some images, and the folders that images were opened from last.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFontMetrics
from PyQt5.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from .recent_files import recent_folders
from .saving import told_path
from .styles import FONT_BODY, SPACE_L, SPACE_M, text_font
from .widgets import discard, elided_path, empty_note, link_button

RECENT = 4  # folders
WIDEST = 520  # px: a folder's path, in the smallest window too


class StartPage(QWidget):
    """``what_for`` is what the window makes of images. ``choose_folder()`` and
    ``choose_files()`` ask for some, ``take_folder(folder)`` takes those of one."""

    def __init__(self, what_for, choose_folder, choose_files, take_folder, parent=None):
        super().__init__(parent)
        self._take_folder = take_folder
        self.text = empty_note(what_for)
        self.note = empty_note("")  # why it is not about the image on screen
        self.folder_button = QPushButton("Choose a folder…")
        self.folder_button.setToolTip("Choose the folder of the images")
        self.folder_button.setAutoDefault(False)
        self.folder_button.clicked.connect(lambda: choose_folder())
        files = link_button("Choose files…", lambda: choose_files())
        files.setToolTip("Choose one image, or several")
        files.setAutoDefault(False)
        column = QVBoxLayout(self)
        column.setSpacing(SPACE_M)
        column.addStretch()
        column.addWidget(self.text)
        column.addWidget(self.note)
        column.addWidget(self.folder_button, 0, Qt.AlignHCenter)
        column.addWidget(files, 0, Qt.AlignHCenter)
        self._recent = QWidget()
        self._folders = QVBoxLayout(self._recent)
        self._folders.setContentsMargins(0, SPACE_L, 0, 0)
        self._folders.setSpacing(0)
        name = QLabel("Recent folders")
        name.setObjectName("Caption")
        self._folders.addWidget(name, 0, Qt.AlignHCenter)
        column.addWidget(self._recent)
        column.addStretch()
        self.links = []

    def look(self, note=""):
        """The page comes into sight: the folders are those of now."""
        self.note.setText(note)
        self.note.setVisible(bool(note))
        for link in self.links:
            discard(link)
        self.links, letters = [], QFontMetrics(text_font(FONT_BODY))
        for folder in recent_folders()[:RECENT]:
            shown = elided_path(letters, told_path(folder), WIDEST)
            link = link_button(shown, lambda _=False, folder=folder: self._take_folder(folder))
            link.setAutoDefault(False)
            link.setToolTip(f"Take the images in {folder}")
            self.links.append(link)
            self._folders.addWidget(link, 0, Qt.AlignHCenter)
        self._recent.setVisible(bool(self.links))
