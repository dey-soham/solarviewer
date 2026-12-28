"""
Launching downloaders, Images of the Sun (Helioviewer) and pipeline tools.
"""

import logging
import re
import signal
import time
import traceback

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QMessageBox

from ..ui.activity import begin_activity
from ..ui.busy import busy
from ..ui.errors import OPEN_FAILED, add_log_button, message_box, show_error
from ..ui.styles import theme_manager
from ..ui.recent_files import remember_image

logger = logging.getLogger(__name__)

MISSING_HINT = "Make sure all required dependencies are installed and try again."

SPECTRUM_VIEWER = "dynamic_spectrum_viewer"
LOG_VIEWER = "log_viewer"
SPECTRUM_MAKER = "create_dynamic_spectra"
# Of these there is one window: asked for again, it comes to the front. (The
# others open another, say for two logs side by side.)
ONE_WINDOW = (SPECTRUM_VIEWER,)
# How long to wait for a tool to tell this window that it is up (its hello,
# pipeline/viewer_link.py), in seconds (as ToolLink.note_launch)
TOOL_HELLO_S = 20
# Where the tools have no link to this window: about how long one takes to appear
TOOL_START_S = 3
# A tool's end that nobody asked for shows this soon after it (ms)
TOOL_CHECK_MS = 2000


def _capital(name):
    """``name`` ("the Log files window") as it starts a sentence."""
    return name[0].upper() + name[1:]


class ExternalToolsMixin:
    """Launch data downloaders, Images of the Sun and pipeline GUI tools.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``statusBar``, ``tab_widget``
    """

    def launch_data_downloader_gui(self):
        """Open Get data on its side with the images of the Sun."""
        self._open_get_data(0)

    def launch_radio_data_downloader_gui(self):
        """Open Get data on its side with the radio spectra."""
        self._open_get_data(1)

    def _open_get_data(self, side):
        """(It asks which image is in front, for its time.)"""
        try:
            with busy("Opening Get data…", self):
                from ..ui.download_window import show_get_data

                show_get_data(side, self)
        except Exception:
            show_error(self, "Could not open Get data", MISSING_HINT, traceback.format_exc())

    def open_helioviewer_browser(self):
        """Open Images of the Sun (Helioviewer): on the current image as its own
        button does, or with no image on the last range used."""
        pane = self.tab_widget.currentWidget()
        if getattr(pane, "current_image_data", None) is not None:
            pane.open_helioviewer_with_time()
            return
        try:
            with busy("Opening Images of the Sun…", self):
                from ..helioviewer_browser import open_helioviewer

                open_helioviewer(self)
        except Exception:
            show_error(
                self,
                "Could not open Images of the Sun",
                OPEN_FAILED,
                traceback.format_exc(),
            )

    def _tool_link_server(self):
        """The link the tools talk to this window over, made on first use;
        None if it can't be (a warning says why, once)."""
        if not hasattr(self, "_tool_link"):
            from .tool_link import ToolLink

            try:
                self._tool_link = ToolLink(self)
            except OSError as e:
                logger.warning(f"The tools cannot send messages to this window: {e}")
                self._tool_link = None
        return self._tool_link

    def open_spectrum(self, path):
        """Show the dynamic spectrum ``path`` in the dynamic spectrum viewer:
        the one window of it, brought to the front, started if there is none.
        The spectrum goes first in Open recent once the viewer is there. True
        if it was shown, or the viewer is starting with it."""
        import os

        link = self._tool_link_server()
        if link is not None and link.deliver(SPECTRUM_VIEWER, {"open": path, "raise": True}):
            remember_image(path)
        elif not self._launch_pipeline_tool(SPECTRUM_VIEWER, path):
            return False
        self.statusBar().showMessage(
            f"{os.path.basename(path)} is a dynamic spectrum: opening it in the dynamic spectrum viewer",
            8000,
        )
        return True

    def show_log(self, path):
        """Open the log file ``path`` in the window Log files."""
        self._launch_pipeline_tool(LOG_VIEWER, str(path))

    def _launch_pipeline_tool(self, tool, path=None):
        """Start a SIMPL pipeline GUI tool (see ``pipeline/launch.py``),
        opening ``path`` in it if given; without one, a tool of ONE_WINDOW
        that is open comes to the front. True if it is there or starting.

        These tools are launched as separate processes to avoid memory
        conflicts between python-casacore and casatasks/casatools.
        """
        import os
        import subprocess
        import sys

        from ..app_logging import tool_log
        from ..pipeline.launch import NAMES
        from ..utils.own_process import own_environment

        name = NAMES[tool]
        starting = self.__dict__.setdefault("_tools_starting", [])  # (a tool, its process), till it is up
        if path is None and tool in [name for name, _process in starting]:
            self.statusBar().showMessage(f"{_capital(name)} is still starting", 3000)
            return True
        link = self._tool_link_server()
        if path is None and tool in ONE_WINDOW and link is not None and link.send(tool, {"raise": True}):
            self.statusBar().showMessage(f"{_capital(name)} is open already", 3000)
            return True

        try:
            env = own_environment()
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
                theme_manager.current_theme,
            ]
            if path:
                command.append(path)
            log = tool_log(tool)
            already = log.stat().st_size if log.exists() else 0  # (written by earlier runs)
            process = subprocess.Popen(
                command, start_new_session=True, env=env, cwd=launch_cwd
            )
        except Exception:
            logger.exception(f"Could not start {name}")
            show_error(
                self,
                f"Could not start {name}",
                "The program did not start. Check the installation and try again.",
                traceback.format_exc(),
            )
            return False
        if link is not None:
            link.note_launch(tool, path, TOOL_HELLO_S)
        self._show_tool_starting(tool, name, process, path, already)
        return True

    def _show_tool_starting(self, tool, name, process, path=None, already=0):
        """Say ``tool`` is starting until it says it is up, or until its
        process ends: its window comes seconds after the process does. From
        then on, watch for it to crash. A spectrum at ``path`` is remembered
        once it is up; ``already`` is how long the tool's log was before."""
        task = begin_activity(f"Starting {name}…", self, blocking=False)
        link = getattr(self, "_tool_link", None)
        until = time.monotonic() + (TOOL_HELLO_S if link is not None else TOOL_START_S)
        starting = tool, process
        self._tools_starting.append(starting)
        timer = QTimer(self)

        def check():
            ended = process.poll() is not None
            up = link is not None and link.heard(process.pid)
            if not (ended or up or time.monotonic() >= until):
                return
            task.finish()
            self._tools_starting.remove(starting)
            timer.stop()
            if ended and process.returncode != 0:
                timer.deleteLater()
                if link is not None:
                    link.launch_failed(tool)
                self._say_tool_stopped(tool, name, process.returncode, already, "as it started")
                return
            if path and tool == SPECTRUM_VIEWER:
                remember_image(path)
            self.statusBar().showMessage(f"{_capital(name)} {'is open' if up else 'was started'}", 3000)
            timer.timeout.disconnect(check)
            timer.timeout.connect(lambda: self._watch_tool(tool, name, process, already, timer))
            timer.start(TOOL_CHECK_MS)

        timer.timeout.connect(check)
        timer.start(100)

    def end_starting_tools(self):
        """End the tools that are not up yet (the main window is closing, and
        those that are up are told to close): each would open its window once
        this one has gone, and there is nothing in it to lose."""
        for _tool, process in self.__dict__.get("_tools_starting", ()):
            if process.poll() is None:
                process.terminate()

    def _watch_tool(self, tool, name, process, already, timer):
        """Once a tool that was up has ended: say so if it crashed (its window
        is simply gone then)."""
        code = process.poll()
        if code is None:
            return
        timer.stop()
        timer.deleteLater()
        if code not in (0, -signal.SIGTERM, -signal.SIGINT, -signal.SIGHUP):  # (closed, or told to end)
            self._say_tool_stopped(tool, name, code, already, "unexpectedly")

    def _say_tool_stopped(self, tool, name, code, already, how):
        """A tool's process ended with ``code``, not because it was closed:
        say why, as far as its log (past its first ``already`` bytes) tells."""
        from importlib.util import find_spec

        from ..app_logging import TIME_FORMAT, tool_log
        from ..crash_handler import NativeCrash, report_native_crashes, show_native_crash_reports
        from ..dialogs.went_wrong import WentWrong
        from ..pipeline import install_hint

        crashes = report_native_crashes()
        own = [crash for crash in crashes if crash.program == _capital(name)]
        # (another tool's, or another SolarViewer's: nobody else would tell of it)
        show_native_crash_reports([crash for crash in crashes if crash.program != _capital(name)])
        if code < 0 and not own and how != "as it started" and code != -signal.SIGKILL:
            return  # (it was closed, and crashed in letting go of its libraries: nothing is lost)
        log = tool_log(tool)
        output = ""
        try:
            with open(log, "rb") as f:
                size = f.seek(0, 2)
                f.seek(already if already <= size else 0)  # (a log begun anew is shorter)
                output = f.read().decode("utf-8", errors="replace")
        except OSError as e:
            logger.info(f"No log of {name}: {e}")
        # (the time each line starts with says nothing here)
        stamp = len(time.strftime(TIME_FORMAT)) + 1
        output = "\n".join(line[stamp:] for line in output.splitlines())
        logger.error(f"{_capital(name)} stopped {how} (exit code {code}); its log is {log}")
        self.statusBar().clearMessage()
        missing = re.findall(r"^ModuleNotFoundError: No module named '(\w+)", output, re.M)
        if missing and find_spec(missing[-1]) is None:
            message = (
                f"It needs {missing[-1]}, which is not installed. Install it and try again:\n"
                f"{install_hint(missing[-1:])}"
            )
        elif code == -signal.SIGKILL:
            message = "The system ended it: the computer may have run out of memory. Close other programs and try again."
        else:
            # (of an exception the tool made its report itself)
            reports = re.findall(r"crash report has been saved to: (.+)", output)
            reasons = re.findall(r"^[\w.]*(?:Error|Exception)\b.*", output, re.M)
            crash = own[0] if own else NativeCrash(next(iter(reports), ""), "", None, (reasons or [""])[-1], output.strip()[-6000:])
            window = WentWrong(
                f"{_capital(name)} stopped {how}",
                "Open it again. If it stops once more, report the problem." if how == "as it started"
                else "Open it again to go on. What you saved is still there.",
                self,
                reason=crash.reason or f"Exit code {code}",
                details=crash.details,
                reports=[crash.report] if crash.report else [],
                log=None if tool == LOG_VIEWER else log,
            )
            window.setAttribute(Qt.WA_DeleteOnClose)
            window.show()
            return
        box = message_box(
            self, QMessageBox.Critical, f"{_capital(name)} stopped {how}", message,
            output.strip()[-6000:] or f"Exit code {code}. It printed nothing.",
            modality=Qt.WindowModal,
        )
        if tool != LOG_VIEWER and log.exists():
            add_log_button(box, self, log)
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.show()
