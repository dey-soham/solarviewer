"""
Launching downloaders, Helioviewer browser and pipeline tools.
"""

import logging
import time
import traceback

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QMessageBox

from ..ui.activity import begin_activity
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import busy
from ..ui.errors import show_error
from ..ui.styles import theme_manager
from ..ui.recent_files import remember_image

logger = logging.getLogger(__name__)

MISSING_HINT = "Make sure all required dependencies are installed and try again."

# The tools that tell this window when they are up (pipeline/viewer_link.py);
# how long to wait for that, in seconds (as ToolLink.note_launch)
TOOLS_SAYING_HELLO = ("dynamic_spectrum_viewer",)
TOOL_HELLO_S = 20
# The other tools say nothing: about how long their window takes to appear
TOOL_START_S = 3


class ExternalToolsMixin:
    """Launch data downloaders, the Helioviewer browser and pipeline GUI tools.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``statusBar``, ``tab_widget``
    """

    def launch_data_downloader_gui(self):
        """Launch the Solar Data Downloader GUI."""
        try:
            with busy("Opening the Solar Data Downloader…", self):
                from ..solar_data_downloader import launch_gui as launch_downloader_gui

                # Try to extract datetime from current tab
                initial_datetime = self._get_current_tab_datetime()
                launch_downloader_gui(self, initial_datetime=initial_datetime)
        except Exception:
            show_error(self, "Could not open the Solar Data Downloader", MISSING_HINT, traceback.format_exc())

    def launch_radio_data_downloader_gui(self):
        """Launch the Radio Solar Data Downloader GUI."""
        try:
            with busy("Opening the Radio Data Downloader…", self):
                from ..radio_data_downloader import (
                    launch_gui as launch_radio_downloader_gui,
                )

                # Try to extract datetime from current tab
                initial_datetime = self._get_current_tab_datetime()
                launch_radio_downloader_gui(self, initial_datetime=initial_datetime)
        except Exception:
            show_error(self, "Could not open the Radio Data Downloader", MISSING_HINT, traceback.format_exc())

    def _get_current_tab_datetime(self):
        """When the current tab's image was taken (a datetime; midnight if it
        only says the day), or None."""
        from datetime import datetime
        from datetime import time as clock

        pane = self.tab_widget.currentWidget()
        when = pane._observation_datetime() if pane is not None else None
        if when is not None and not isinstance(when, datetime):
            when = datetime.combine(when, clock())
        return when

    def open_helioviewer_browser(self):
        """Open the Helioviewer browser, on the current image's time when it has one."""
        from .. import helioviewer_api as hv

        try:
            if not run_in_thread(self, "Checking the connection to Helioviewer…", hv.helioviewer_reachable):
                QMessageBox.warning(
                    self,
                    "Connection error",
                    "Could not connect to the Helioviewer API.\nPlease check your internet connection and try again.",
                )
                return

            with busy("Opening the Helioviewer browser…", self):
                from ..helioviewer_browser import open_helioviewer

                open_helioviewer(self, at=self._get_current_tab_datetime())
        except Cancelled:
            self.statusBar().showMessage("Cancelled")
        except Exception:
            show_error(
                self,
                "Could not open the Helioviewer browser",
                "The window could not be opened. Try again; the details say what went wrong.",
                traceback.format_exc(),
            )

    def _get_clean_qt_env(self):
        """Get environment with Qt plugin paths cleared to avoid opencv conflicts."""
        import os

        env = os.environ.copy()
        # Remove Qt plugin paths that opencv-python sets, which conflict with PyQt5
        for key in ["QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"]:
            if key in env:
                del env[key]
        return env

    def _tool_link_server(self):
        """The link the tools talk to this window over, made on first use;
        None if it can't be (a warning says why, once)."""
        if not hasattr(self, "_tool_link"):
            from .tool_link import ToolLink

            try:
                self._tool_link = ToolLink(self)
            except OSError as e:
                logger.warning(f"Tools can't message this window: {e}")
                self._tool_link = None
        return self._tool_link

    def _get_current_theme(self):
        """Get current theme name for passing to subprocess."""
        return theme_manager.current_theme

    def open_spectrum(self, path):
        """Show the dynamic spectrum ``path`` in the Dynamic Spectrum Viewer:
        the one window of it, brought to the front, started if there is none.
        The spectrum goes first in Open Recent. True if it was shown."""
        import os

        link = self._tool_link_server()
        started = link is not None and link.deliver(
            "dynamic_spectrum_viewer", {"open": path, "raise": True}
        )
        if not started:
            started = self._launch_pipeline_tool(
                "dynamic_spectrum_viewer", "Dynamic Spectrum Viewer", path
            )
            if started and link is not None:
                link.note_launch("dynamic_spectrum_viewer", path)
        if started:
            remember_image(path)
            self.statusBar().showMessage(
                f"{os.path.basename(path)} is a dynamic spectrum: "
                "opening it in the Dynamic Spectrum Viewer",
                8000,
            )
        return started

    def _launch_pipeline_tool(self, tool, display_name, path=None):
        """Launch a SIMPL pipeline GUI tool (see ``pipeline/launch.py``),
        opening ``path`` in it if given. True if it was started.

        These tools are launched as separate processes to avoid memory
        conflicts between python-casacore and casatasks/casatools.
        """
        import os
        import subprocess
        import sys

        if tool == "caltable_visualizer":
            # It needs python-casacore, which is not installed with SolarViewer
            # on a Mac: said here, not left to a process that ends as it starts
            from ..pipeline import caltable_missing_text

            missing = caltable_missing_text()
            if missing:
                QMessageBox.warning(self, "Missing Dependencies", missing)
                return False

        starting = self.__dict__.setdefault("_tools_starting", set())
        if path is None and tool in starting:
            self.statusBar().showMessage(f"{display_name} is still starting", 3000)
            return True

        try:
            env = self._get_clean_qt_env()
            connection = getattr(self, "remote_connection", None)
            if connection is not None and connection.is_connected():
                # The same server, for the tool's "Open from Server" (keys or
                # agent: the password isn't passed on)
                import json

                params = {
                    k: v
                    for k, v in connection.connect_params.items()
                    if k in ("host", "port", "username", "key_path") and v is not None
                }
                env["SOLARVIEWER_SSH"] = json.dumps(params)
            else:
                env.pop("SOLARVIEWER_SSH", None)
            # Messages to and from this window (e.g. "show the image at this time")
            from .tool_link import ENV

            link = self._tool_link_server()
            if link is not None:
                env[ENV] = link.name
            launch_cwd = (
                os.getcwd()
                if os.access(os.getcwd(), os.W_OK)
                else os.path.expanduser("~")
            )
            command = [
                sys.executable,
                "-m",
                "solar_radio_image_viewer.pipeline.launch",
                tool,
                self._get_current_theme(),
            ]
            if path:
                command.append(path)
            process = subprocess.Popen(
                command, start_new_session=True, env=env, cwd=launch_cwd
            )
            self._show_tool_starting(tool, display_name, process)
            return True
        except Exception:
            logger.exception(f"Could not start {display_name}")
            show_error(
                self,
                f"Could not start {display_name}",
                "The program did not start. Check the installation and try again.",
                traceback.format_exc(),
            )
            return False

    def _show_tool_starting(self, tool, display_name, process):
        """Say ``tool`` is starting until it says it is up, or for the time a
        tool takes if it cannot, or until its process ends: its window comes
        seconds after the process does."""
        task = begin_activity(f"Starting {display_name}…", self, blocking=False)
        link = getattr(self, "_tool_link", None)
        says_hello = link is not None and tool in TOOLS_SAYING_HELLO
        until = time.monotonic() + (TOOL_HELLO_S if says_hello else TOOL_START_S)
        self._tools_starting.add(tool)
        timer = QTimer(self)

        def check():
            ended = process.poll() is not None
            up = says_hello and link.has(tool)
            if not (ended or up or time.monotonic() >= until):
                return
            timer.stop()
            timer.deleteLater()
            task.finish()
            self._tools_starting.discard(tool)
            if ended and process.returncode != 0:
                message = f"{display_name} stopped as it started (exit code {process.returncode})"
            else:
                message = f"{display_name} launched"
            self.statusBar().showMessage(message, 3000)

        timer.timeout.connect(check)
        timer.start(100)
