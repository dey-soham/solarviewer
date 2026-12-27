"""
The page a pane shows before an image: what one can start with.
"""

import os
from pathlib import Path

from ..dialogs import whats_new
from ..ui.empty_canvas import EmptyCanvas, Start
from ..ui.recent_files import is_recent_spectrum
from .session import SUFFIX


def _icon_of(path):
    """The icon of the recent file ``path``, where there is no picture of it."""
    if path.endswith(SUFFIX):
        return "start_session.svg"
    return "start_spectrum.svg" if is_recent_spectrum(path) else "start_image.svg"


class StartPageMixin:
    """Builds the page before an image.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
    """

    def create_empty_canvas(self):
        """What the canvas shows before an image: the welcome page. Returns
        the widget."""
        self.empty_canvas = EmptyCanvas(
            self._starts,
            "Or drop files anywhere",
            sessions=lambda: self.window().sessions_offered() if hasattr(self.window(), "sessions_offered") else (),
            icon_of=_icon_of,
        )
        self.empty_canvas.pathRequested.connect(self.open_path)
        self.empty_canvas.sessionRequested.connect(lambda path: self.window().reopen_session(Path(path)))
        self.empty_canvas.allRecentRequested.connect(self._show_recent_menu)
        return self.empty_canvas

    def _starts(self):
        """What one can start with (the welcome page's rows)."""
        window = self.window()
        starts = []
        connection = getattr(window, "remote_connection", None)
        # (while it is connected, the dialog shows the server's files)
        server = connection.connection_info if connection is not None and connection.is_connected() else ""
        waiting = self.session_waiting
        if waiting is not None:  # (an image of a session, on a server)
            its = waiting["file"]["server"]
            text, run = f"Connect to {its}…", window.show_remote_connection_dialog
            if server == its:  # (it did not come: the user cancelled, or it could not be had)
                text, run = f"Fetch it from {its}", lambda: window.open_waiting_images(self)
            line = f"{os.path.basename(waiting['file']['path'])} opens then"
            starts.append(Start("start_server.svg", text, line, run, accent=True))
        starts.append(Start(
            "start_image.svg", "Open image…", f"From {server}, or from this computer" if server
            else "A FITS file or a CASA image", self.select_file_or_directory, "Ctrl+O"))
        if not hasattr(window, "choose_session"):
            return starts  # (not in the application's window: only that)
        starts += [
            Start("start_spectrum.svg", "Open dynamic spectrum…", "A FITS file, in a viewer of its own",
                  window.open_dynamic_spectrum),
            Start("start_session.svg", "Open session…", "Tabs and images, as they were saved", window.choose_session),
        ]
        if not server and waiting is None:
            starts.append(Start("start_server.svg", "Connect to a server…", "Open images on it over SSH",
                                window.show_remote_connection_dialog, "Ctrl+Shift+R"))
        starts.append(Start("start_download.svg", "Download solar data…", "SDO, SOHO, STEREO, GOES, IRIS",
                            window.launch_data_downloader_gui))
        if whats_new.unread():
            starts.append(Start("start_new.svg", f"What's new in {whats_new.VERSION}",
                                "The main things, each with a link to try it", window.show_whats_new))
        return starts

    def _show_recent_menu(self):
        """File > Open Recent, at the pointer."""
        from PyQt5.QtGui import QCursor

        menu = getattr(self.window(), "recent_menu", None)
        if menu is not None:
            menu.exec_(QCursor.pos())
