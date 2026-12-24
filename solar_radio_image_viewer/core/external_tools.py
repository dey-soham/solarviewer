"""
Launching downloaders, Helioviewer browser and pipeline tools.
"""

import logging
import re
import signal
import time
import traceback

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QMessageBox

from ..ui.activity import begin_activity
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import busy
from ..ui.errors import message_box, show_error, show_warning
from ..ui.styles import theme_manager
from ..ui.recent_files import remember_image

logger = logging.getLogger(__name__)

MISSING_HINT = "Make sure all required dependencies are installed and try again."

SPECTRUM_VIEWER = "dynamic_spectrum_viewer"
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
    """``name`` ("the log viewer") as it starts a sentence."""
    return name[0].upper() + name[1:]


class ExternalToolsMixin:
    """Launch data downloaders, the Helioviewer browser and pipeline GUI tools.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``statusBar``, ``tab_widget``
    """

    def launch_data_downloader_gui(self):
        """Open the Download solar data window, on the current image's time."""
        try:
            with busy("Opening Download solar data…", self):
                from ..solar_data_downloader import launch_gui as launch_downloader_gui

                # Try to extract datetime from current tab
                initial_datetime = self._get_current_tab_datetime()
                launch_downloader_gui(self, initial_datetime=initial_datetime)
        except Exception:
            show_error(self, "Could not open Download solar data", MISSING_HINT, traceback.format_exc())

    def launch_radio_data_downloader_gui(self):
        """Open the Download radio spectra window, on the current image's time."""
        try:
            with busy("Opening Download radio spectra…", self):
                from ..radio_data_downloader import (
                    launch_gui as launch_radio_downloader_gui,
                )

                # Try to extract datetime from current tab
                initial_datetime = self._get_current_tab_datetime()
                launch_radio_downloader_gui(self, initial_datetime=initial_datetime)
        except Exception:
            show_error(self, "Could not open Download radio spectra", MISSING_HINT, traceback.format_exc())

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

    def launch_data_downloader_cli(self):
        """Launch the Solar Data Downloader CLI in a new terminal window."""
        try:
            import os
            import subprocess
            import sys

            # Get the path to the CLI script and its directory
            package_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            cli_script = os.path.join(
                package_dir,
                "solar_data_downloader",
                "solar_data_downloader_cli.py",
            )
            cli_dir = os.path.dirname(cli_script)

            # Make sure the script is executable
            os.chmod(cli_script, 0o755)

            # Get the current Python interpreter path and virtual environment
            python_path = sys.executable
            venv_path = os.path.dirname(os.path.dirname(python_path))
            activate_script = os.path.join(venv_path, "bin", "activate")

            self.statusBar().showMessage("Launching Solar Data Downloader CLI…")

            # Check if package directory is writable for the shell script
            if os.access(cli_dir, os.W_OK):
                temp_script = os.path.join(cli_dir, "run_cli.sh")
            else:
                temp_script = os.path.join(
                    os.path.expanduser("~"), f".run_solar_cli_{os.getpid()}.sh"
                )
            with open(temp_script, "w") as f:
                f.write(f"""#!/bin/bash
source "{activate_script}"
"{python_path}" "{cli_script}"
read -p "Press Enter to close..."
""")
            os.chmod(temp_script, 0o755)

            # Determine the terminal command based on the platform
            if sys.platform.startswith("linux"):
                # First, let's check which terminals are available
                available_terminals = []
                for term in ["xfce4-terminal", "gnome-terminal", "konsole", "xterm"]:
                    try:
                        result = subprocess.run(
                            ["which", term], capture_output=True, text=True
                        )
                        if result.returncode == 0:
                            available_terminals.append(term)
                    except Exception:
                        continue

                self.statusBar().showMessage(
                    f"Found terminals: {', '.join(available_terminals)}"
                )

                if not available_terminals:
                    raise Exception(
                        "No terminal emulators found. Please install gnome-terminal, konsole, xfce4-terminal, or xterm."
                    )

                # Try to launch using the first available terminal
                terminal = available_terminals[0]
                try:
                    if terminal == "gnome-terminal":
                        cmd = [terminal, "--", "bash", temp_script]
                    elif terminal == "konsole":
                        cmd = [terminal, "--separate", "--", "bash", temp_script]
                    elif terminal == "xfce4-terminal":
                        cmd = [terminal, "--command", f"bash {temp_script}"]
                    else:  # xterm and others
                        cmd = [terminal, "-e", f"bash {temp_script}"]

                    self.statusBar().showMessage(f"Launching in {terminal}…")
                    launch_cwd = (
                        os.getcwd()
                        if os.access(os.getcwd(), os.W_OK)
                        else os.path.expanduser("~")
                    )
                    process = subprocess.Popen(cmd, cwd=launch_cwd)

                    # Wait a bit to see if the process starts successfully
                    try:
                        process.wait(timeout=1)
                        if process.returncode is not None and process.returncode != 0:
                            raise Exception(f"Terminal {terminal} failed to start")
                    except subprocess.TimeoutExpired:
                        pass  # still running after 1 second, which is good
                    # (gnome-terminal hands over to its server and exits at once)
                    self.statusBar().showMessage(f"Launched CLI in {terminal}")
                    logger.info(f"Successfully launched CLI in {terminal}")
                    return

                except Exception as term_error:
                    logger.error(f"Error launching {terminal}: {str(term_error)}")
                    self.statusBar().showMessage(
                        f"Error launching {terminal}: {str(term_error)}"
                    )
                    raise Exception(f"Failed to launch {terminal}: {str(term_error)}")

            elif sys.platform == "darwin":  # macOS
                subprocess.Popen(["open", "-a", "Terminal", temp_script])
            else:
                raise Exception(f"Unsupported platform: {sys.platform}")

        except Exception as e:
            logger.error(f"Failed to launch Solar Data Downloader CLI: {str(e)}")
            show_error(
                self,
                "Could not open the Solar Data Downloader CLI",
                "Try running it directly from a terminal:\n"
                f"cd {cli_dir} && source {activate_script} && python3 {cli_script}",
                traceback.format_exc(),
            )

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

        name = NAMES[tool]
        if tool == "caltable_visualizer":
            # It needs python-casacore, which is not installed with SolarViewer
            # on a Mac: said here, not left to a process that ends as it starts
            from ..pipeline import caltable_missing_text

            missing = caltable_missing_text()
            if missing:
                show_warning(self, f"{_capital(name)} cannot start", missing)
                return False

        starting = self.__dict__.setdefault("_tools_starting", set())
        if path is None and tool in starting:
            self.statusBar().showMessage(f"{_capital(name)} is still starting", 3000)
            return True
        link = self._tool_link_server()
        if path is None and tool in ONE_WINDOW and link is not None and link.send(tool, {"raise": True}):
            self.statusBar().showMessage(f"{_capital(name)} is open already", 3000)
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
        then on, watch for it to crash. ``path`` is remembered once it is up;
        ``already`` is how long the tool's log was before."""
        task = begin_activity(f"Starting {name}…", self, blocking=False)
        link = getattr(self, "_tool_link", None)
        until = time.monotonic() + (TOOL_HELLO_S if link is not None else TOOL_START_S)
        self._tools_starting.add(tool)
        timer = QTimer(self)

        def check():
            ended = process.poll() is not None
            up = link is not None and link.heard(process.pid)
            if not (ended or up or time.monotonic() >= until):
                return
            task.finish()
            self._tools_starting.discard(tool)
            timer.stop()
            if ended and process.returncode != 0:
                timer.deleteLater()
                if link is not None:
                    link.launch_failed(tool)
                self._say_tool_stopped(tool, name, process.returncode, already, "as it started")
                return
            if path:
                remember_image(path)
            self.statusBar().showMessage(f"{_capital(name)} {'is open' if up else 'was started'}", 3000)
            timer.timeout.disconnect(check)
            timer.timeout.connect(lambda: self._watch_tool(tool, name, process, already, timer))
            timer.start(TOOL_CHECK_MS)

        timer.timeout.connect(check)
        timer.start(100)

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
        from ..crash_handler import report_advice, report_native_crashes
        from ..pipeline import install_hint

        reports = [crash.report for crash in report_native_crashes()]
        if code < 0 and not reports and how != "as it started" and code != -signal.SIGKILL:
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
            reports += re.findall(r"crash report has been saved to: (.+)", output)
            message = f"Try again.<br><br>{report_advice(reports[:1])}"
        box = message_box(
            self, QMessageBox.Critical, f"{_capital(name)} stopped {how}", message,
            output.strip()[-6000:] or f"Exit code {code}. It printed nothing.",
            modality=Qt.WindowModal,
        )
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.show()
