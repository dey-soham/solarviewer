"""
The inspector's page Info: what is known of the image, from its file and of the
Sun at its time.
"""

import os

from PyQt5 import sip
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QLineEdit, QPushButton

from ..ui.icons import set_icon, themed_icon
from ..ui.open_image import path_from_text
from ..ui.widgets import PathEdit, link_button
from .header import clock_text
from .panels import titled_block


class InfoPageMixin:
    """Builds the page Info of a pane.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
    """

    def _info_page(self):
        page, layout = self._blank_page()
        layout.addWidget(self._file_block())
        layout.addWidget(self._time_block())
        layout.addStretch()
        return page

    def _file_block(self):
        """The file: typed or pasted and entered, or chosen with the icon."""
        block, layout, _ = titled_block("File")
        self.dir_entry = PathEdit()
        self.dir_entry.setPlaceholderText("FITS file or CASA image")
        self.dir_entry.setAccessibleName("Image shown")
        self.dir_entry.setToolTip(
            "The image shown. Type or paste a path and press Enter, or click "
            "the icon to choose one (Ctrl+O)"
        )
        self.dir_entry.setClearButtonEnabled(False)
        # (once the key is done with: it goes on to the window, which has the image
        # drawn anew if that has the keyboard by then)
        self.dir_entry.returnPressed.connect(self._open_entered_path, Qt.QueuedConnection)
        self.browse_action = self.dir_entry.addAction(
            QIcon(themed_icon("fd_folder.svg")), QLineEdit.LeadingPosition
        )
        self.browse_action.setToolTip("Open a FITS file or CASA image (Ctrl+O)")
        self.browse_action.triggered.connect(self.select_file_or_directory)
        layout.addWidget(self.dir_entry)
        header = link_button("All header entries…", lambda: self.window().show_metadata())
        header.setToolTip("The header of the file, and what is worked out of it (Ctrl+M)")
        layout.addWidget(header, 0, Qt.AlignLeft)
        return block

    def _time_block(self):
        """What there is elsewhere of the time of the image, in windows of its
        own."""
        block, layout, _ = titled_block("The Sun at this time")
        self.noaa_events_btn = QPushButton("Solar activity…")
        self.helioviewer_btn = QPushButton("Images of the Sun…")
        for button, icon, slot in (
            (self.noaa_events_btn, "activity", self.show_noaa_events_for_current_image),
            (self.helioviewer_btn, "sun", self.open_helioviewer_with_time),
        ):
            set_icon(button, icon)
            button.setEnabled(False)  # until an image is loaded
            button.clicked.connect(slot)
            layout.addWidget(button, 0, Qt.AlignLeft)
        return block

    def show_info_context(self, time):
        """What the page says of the image shown, at ``time``."""
        loaded = self.current_image_data is not None
        if not loaded:
            for button in (self.noaa_events_btn, self.helioviewer_btn):
                button.setEnabled(False)  # (loading an image enables them)
        clock = clock_text(time)[:5]
        when = f" around {clock} UTC" if clock else "" if loaded else " of an image, once one is open"
        self.noaa_events_btn.setToolTip(
            f"Solar activity{when} — NOAA events, active regions, CMEs"
        )
        self.helioviewer_btn.setToolTip(
            f"Helioviewer images{when} — SDO, SOHO, STEREO and more, with this image's field boxed"
        )

    def _open_entered_path(self):
        """Open the path typed or pasted into the file field."""
        path = path_from_text(self.dir_entry.text())
        if not path:
            return
        opened = False
        try:
            os.stat(path)
        except (OSError, ValueError) as e:
            if self.open_server_place(path):
                return
            closed = isinstance(e, PermissionError)  # (the folder it is in)
            self.show_status_message(f"{e.strerror if closed else 'No such file or image'}: {path}")
        else:
            opened = self.open_path(os.path.abspath(path), chosen=True)
        if sip.isdeleted(self) or path_from_text(self.dir_entry.text()) != path:
            return  # (a session took its place, or the image shown is named again)
        if opened is False:
            self.dir_entry.refuse()
        elif self.current_image_data is not None:
            self.dir_entry.restore()  # (a spectrum has a window of its own, or it was cancelled)
