import logging
from ..ui.activity import ActivityLabel
from ..ui.app import SETTINGS
from ..ui.busy import begin_busy, end_busy
from ..ui.controls import Switch
from ..ui.errors import ask, message_box, show_error
from ..ui.geometry import needed_height
from ..ui.qt_exit import say_in_terminal
from ..ui.widgets import button_bar, dialog_layout, kicker, link_button
from .form import field_label, form_block
from ..ui.styles import SPACE_S, set_tone
from PyQt5.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QApplication,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from PyQt5.QtCore import QEvent, QProcess, QProcessEnvironment, QSettings, QTimer, QUrl, Qt, QThread, pyqtSignal
from PyQt5.QtGui import QDesktopServices
import os
import re
import signal

from ..core.places import menu_path
from ..utils import update_checker as updates
from ..version import __version__

logger = logging.getLogger(__name__)

NOTES_HEIGHT = 260  # the most the notes take before they scroll

# Checks still running: a closed dialog must not take its QThread with it
_running_checks = set()


class UpdateCheckThread(QThread):
    """Thread to check for updates in background."""

    update_checked = pyqtSignal(object, object)  # (how it is installed, what is newer)

    def run(self):
        try:
            install, update = updates.look()
        except Exception as e:  # reading how it is installed went wrong
            logger.warning("Could not check for updates: %s", e, exc_info=True)
            install = updates.Install(version=__version__)
            update = updates.Update(error=f"Error checking for updates: {e}")
        self.update_checked.emit(install, update)


def _say_that_it_waits(*_):
    say_in_terminal("SolarViewer is being updated: it can be closed once that is done")


class UpdateDialog(QDialog):
    """Dialog to check for application updates: what is installed and how,
    what is newer and what is new in it, and the update itself, by the tool
    this copy was installed with."""

    updated = pyqtSignal()  # an update was installed
    skipped = pyqtSignal(str)  # the user does not want to hear of this one again

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Check for updates")
        self.setMinimumWidth(480)
        self._pip = None  # the QProcess installing the update
        self._steps = []  # the commands still to run
        self._output = []  # what the installer printed
        self._before = ""  # what was installed when the update began
        self._finishing = False  # quitting, the window held until pip ends
        self.install = updates.Install(version=__version__)
        self.update = updates.Update()
        self.settings = QSettings(*SETTINGS)

        layout = dialog_layout(self)

        info_grid = form_block(layout, longest="Current version")

        # Current Version
        # (the values in the one typeface of the rows, a version as the path)
        self.current_ver_label = QLabel(f"{__version__}")

        info_grid.addWidget(field_label("Current version"), 0, 0)
        info_grid.addWidget(self.current_ver_label, 0, 1)

        # How this copy was installed: it is updated the same way
        self.how_label = QLabel("")
        self.how_label.setWordWrap(True)
        self.how_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info_grid.addWidget(field_label("Installed as"), 1, 0, Qt.AlignTop)
        info_grid.addWidget(self.how_label, 1, 1)

        # Latest Version
        self.latest_ver_label = QLabel()
        self.latest_name = field_label("Latest version")
        info_grid.addWidget(self.latest_name, 2, 0)
        info_grid.addWidget(self.latest_ver_label, 2, 1)

        # Status Message area
        self.status = ActivityLabel()
        self.status_label = self.status.label
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("Hint")
        layout.addWidget(self.status)

        # What is new: the release notes, or the commits
        self.notes_block = QWidget()
        notes_layout = QVBoxLayout(self.notes_block)
        notes_layout.setContentsMargins(0, 0, 0, 0)
        notes_layout.setSpacing(SPACE_S)
        head = QHBoxLayout()
        head.addWidget(kicker("What's new"))
        head.addStretch()
        self.notes_link = link_button("Read on GitHub", self._open_notes)
        head.addWidget(self.notes_link)
        notes_layout.addLayout(head)
        self.notes_view = QTextBrowser()
        self.notes_view.setOpenExternalLinks(True)
        notes_layout.addWidget(self.notes_view)
        self.notes_missing = QLabel("")
        self.notes_missing.setObjectName("Hint")
        self.notes_missing.setWordWrap(True)
        notes_layout.addWidget(self.notes_missing)
        self.notes_block.hide()
        layout.addWidget(self.notes_block)

        # What Update now runs, or what to do when this copy cannot update itself
        self.command_block = QWidget()
        command_layout = QVBoxLayout(self.command_block)
        command_layout.setContentsMargins(0, 0, 0, 0)
        command_layout.setSpacing(2)
        self.command_hint = QLabel("")
        self.command_hint.setObjectName("Hint")
        self.command_hint.setWordWrap(True)
        command_layout.addWidget(self.command_hint)
        self.command_label = QLabel("")
        self.command_label.setObjectName("Mono")
        self.command_label.setWordWrap(True)
        self.command_label.setTextFormat(Qt.PlainText)
        self.command_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        command_layout.addWidget(self.command_label)
        self.command_block.hide()
        layout.addWidget(self.command_block)

        # pip's latest line while it installs
        self.pip_line = QLabel()
        self.pip_line.setTextFormat(Qt.PlainText)
        self.pip_line.setObjectName("Meta")
        self.pip_line.hide()
        layout.addWidget(self.pip_line)

        layout.addStretch()

        self.startup_switch = Switch("Check for updates when SolarViewer starts")
        self.startup_switch.setToolTip(
            f"Off: SolarViewer asks nothing at startup. {menu_path('updates')} still looks when you open it."
        )
        self.startup_switch.setChecked(self.settings.value(updates.CHECK_AT_STARTUP, True, type=bool))
        self.startup_switch.toggled.connect(lambda on: self.settings.setValue(updates.CHECK_AT_STARTUP, on))
        layout.addWidget(self.startup_switch)

        box, buttons = button_bar(
            primary=("Update now", self.start_update),
            secondary=("Close", self.reject),
            extras=[
                ("Skip this version", self.skip_version),
                ("Try again", self.check),
                ("Restart now", self.restart),
            ],
        )
        self.button_box = box
        self.close_btn = buttons["Close"]
        self.update_btn = buttons["Update now"]
        self.update_btn.setToolTip("Install the new version, with the command above")
        self.skip_btn = buttons["Skip this version"]
        self.skip_btn.setToolTip("Do not announce this one at startup again; a later one is announced")
        self.retry_btn = buttons["Try again"]
        self.retry_btn.setToolTip("Ask for the latest version once more")
        self.restart_btn = buttons["Restart now"]
        self.restart_btn.setToolTip("Close SolarViewer and start it again, as it was started")
        layout.addWidget(box)
        self.check()

    def _offer(self, main=None, *others):
        """The buttons beside Close: ``main``, the one Enter presses, and
        ``others`` at the left. (Those not offered are out of the box, which
        shows its buttons again each time it lays them out.)"""
        for button in (self.update_btn, self.skip_btn, self.retry_btn, self.restart_btn):
            self.button_box.removeButton(button)
            button.hide()
        for button in others:
            self.button_box.addButton(button, QDialogButtonBox.ResetRole)
            button.show()
        if main is not None:
            main.setObjectName("PrimaryButton")
            self.button_box.addButton(main, QDialogButtonBox.AcceptRole)
            main.show()
            main.setDefault(True)

    def check(self):
        """Ask what is the latest version, in the background."""
        self._offer()
        self.latest_ver_label.setText("Checking…")
        self.status_label.setToolTip("")
        set_tone(self.status_label, None)
        self.status.start("Checking for a new version…")
        self.check_thread = UpdateCheckThread()
        self.check_thread.update_checked.connect(self.on_check_finished)
        thread = self.check_thread
        _running_checks.add(thread)

        def forget():
            thread.wait()  # "finished" comes just before the thread ends
            _running_checks.discard(thread)

        thread.finished.connect(forget)
        thread.start()

    def on_check_finished(self, install, update):
        # Safeguard: If dialog is closed/hidden, don't update UI
        if not self.isVisible():
            return

        self.install, self.update = install, update
        self.how_label.setText(install.describe())
        # A copy from git is updated to commits, not versions
        git = install.kind in (updates.GIT_URL, updates.CHECKOUT)
        self.latest_name.setText("Latest" if git else "Latest version")
        self.status.stop()
        if update.error:
            logger.warning("Update check failed: %s", update.error)
            self.status_label.setText("Could not ask for the latest version. Check the network and try again.")
            self.status_label.setToolTip(update.error)
            set_tone(self.status_label, "error")
            self.latest_ver_label.setText("Unknown")
            self._offer(self.retry_btn)
        elif not update.available:
            self.latest_ver_label.setText(update.latest or "Unknown")
            self.status_label.setText(update.message)
            set_tone(self.status_label, "success" if update.latest else "warning")
            if install.blocked and install.by_hand and not update.latest:
                # (what kept it from being compared; up to date, it is no matter)
                self._show_by_hand(install.by_hand)
        else:
            self.latest_ver_label.setText(update.latest)
            set_tone(self.latest_ver_label, "success")
            self._show_notes(update)
            blocked = update.blocked or install.blocked
            if blocked:
                # Said as it is: there is something newer, and why it is not installed from here
                self.status_label.setText(f"{update.message} {blocked}.")
                set_tone(self.status_label, "warning")
                self._show_by_hand(install.by_hand)
            else:
                self.status_label.setText(update.message)
                set_tone(self.status_label, "success")
                self._show_command("Update now runs:", install.command_text())
            self._offer(None if blocked else self.update_btn, self.skip_btn)
            self.skip_btn.setEnabled(self.settings.value(updates.SKIPPED, "") != update.latest)
        self._fit()

    def _fit(self):
        """As tall as its text needs at the width it has."""
        self.resize(self.width(), needed_height(self, self.width()))

    def _show_notes(self, update):
        """What is new, or that the notes do not say; always the way to read more."""
        self.notes_view.setVisible(bool(update.notes))
        self.notes_missing.setVisible(not update.notes)
        if update.notes:
            self.notes_view.setMarkdown(update.notes)
            # As tall as what it says, up to a limit: three commits are not
            # given the room of a release's notes
            document = self.notes_view.document()
            document.setTextWidth(max(self.notes_view.viewport().width(), self.minimumWidth() - 80))
            height = int(document.size().height()) + 2 * self.notes_view.frameWidth() + 12
            self.notes_view.setFixedHeight(max(64, min(height, NOTES_HEIGHT)))
        else:
            self.notes_missing.setText(
                f"The release notes have no entry for {update.latest} yet."
                if self.install.kind == updates.RELEASE
                else "The new commits could not be listed from here."
            )
        self.notes_link.setVisible(bool(update.notes_url))
        self.notes_block.show()

    def _show_command(self, hint, text):
        """A line of words, and under it a command (either may be missing)."""
        self.command_hint.setText(hint)
        self.command_hint.setVisible(bool(hint))
        self.command_label.setText(text)
        self.command_label.setVisible(bool(text))
        self.command_block.setVisible(bool(hint or text))

    def _show_by_hand(self, by_hand):
        """What to do instead of Update now: its words, then the command if it names one."""
        words, _, command = by_hand.partition("\n")
        self._show_command(words, command)

    def _open_notes(self):
        if self.update.notes_url:
            QDesktopServices.openUrl(QUrl(self.update.notes_url))

    def skip_version(self):
        """This one is not announced at startup again (a later one is)."""
        self.settings.setValue(updates.SKIPPED, self.update.latest)
        self.skip_btn.setEnabled(False)
        self.status_label.setText(f"{self.update.latest} will not be announced at startup again.")
        set_tone(self.status_label, None)
        self.skipped.emit(self.update.latest)

    def start_update(self):
        """Install the update in the background, with the tool this copy was installed with."""
        commands = self.install.commands()
        if not commands:
            return
        if not ask(
            self,
            "Update SolarViewer?",
            f"This runs:\n\n{self.install.command_text()}\n\n"
            "The new version is used once SolarViewer starts again.",
            "Update now",
            loses=False,
        ):
            return

        self._before = updates.state(self.install)
        self._steps = [list(command) for command in commands]
        self._output = []
        self.status.start("Installing the update…")
        set_tone(self.status_label, None)
        self.update_btn.setEnabled(False)
        self.update_btn.setText("Updating…")
        self.skip_btn.setEnabled(False)
        self.close_btn.setEnabled(False)
        # Quitting must not cut pip off half-way through an install
        QApplication.instance().aboutToQuit.connect(self._wait_for_pip)
        if self.parent() is not None:
            self.parent().installEventFilter(self)
        # (nor Ctrl+C in the terminal, which goes to every program started from it.
        # pip would stop half-way, itself or as this program ends that hears what
        # it says, and what it had begun to replace could not be imported any more)
        self._heard = signal.getsignal(signal.SIGINT)
        self._run_next_step()

    def _run_next_step(self):
        """The next of the update's commands; no shell is involved."""
        command = self._steps.pop(0)
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.MergedChannels)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("GIT_TERMINAL_PROMPT", "0")  # git fails rather than wait for a password nobody can type
        env.insert("PIP_DISABLE_PIP_VERSION_CHECK", "1")
        env.insert("PYTHONUNBUFFERED", "1")
        process.setProcessEnvironment(env)
        cwd = os.getcwd()
        process.setWorkingDirectory(
            cwd if os.access(cwd, os.W_OK) else os.path.expanduser("~")
        )
        process.readyReadStandardOutput.connect(self._show_pip_output)
        process.finished.connect(self._on_update_finished)
        process.errorOccurred.connect(self._on_update_error)
        self._pip = process
        logger.info(f"Executing: {' '.join(command)}")
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # (what is started now ignores it as well)
        process.start(command[0], command[1:])
        if self._pip is not None and self._heard is not signal.SIG_IGN:  # (None: it did not start)
            signal.signal(signal.SIGINT, _say_that_it_waits)

    def _show_pip_output(self):
        """pip's output, to the log window and the log file; its latest line
        here, so that a long install is seen to move."""
        if self._pip is not None:
            text = bytes(self._pip.readAllStandardOutput()).decode(errors="replace")
            print(text, end="")
            self._output.append(text)
            lines = [line.strip() for line in re.split(r"[\r\n]+", text) if line.strip()]
            if lines:
                width = self.pip_line.width() if self.pip_line.isVisible() else self.width() - 48
                self.pip_line.setText(
                    self.pip_line.fontMetrics().elidedText(lines[-1], Qt.ElideMiddle, width)
                )
                self.pip_line.setToolTip(lines[-1])
                if self.pip_line.isHidden():
                    self.pip_line.show()
                    self._fit()

    def eventFilter(self, watched, event):
        # Closing the main window quits, which would hold it frozen until pip
        # ends: it stays open and usable instead, as this dialog does
        if (
            event.type() == QEvent.Close
            and watched is self.parent()
            and self._pip is not None
        ):
            self.show()
            self.raise_()
            self.reject()
            event.ignore()
            return True
        return super().eventFilter(watched, event)

    def _wait_for_pip(self):
        """Hold a quit that did not come through the main window's close."""
        if self._pip is not None:
            self.show()
            self.raise_()
            self.status.start("Finishing the update before closing…")
            begin_busy("Finishing the update before closing…", self)
            self._finishing = True
            # (The event loop has ended, so the line is painted here. Each
            # command that ends starts the next: the wait is for the last)
            while self._pip is not None:
                pip = self._pip
                if not pip.waitForFinished(100) and pip.state() == QProcess.NotRunning and self._pip is pip:
                    break  # it never started, and has said so
                self._show_pip_output()
                self.pip_line.repaint()
            self._stop_finishing()

    def _stop_finishing(self):
        """The label ends with pip: its outcome comes up inside the wait."""
        was = self._finishing
        if self._finishing:
            self._finishing = False
            end_busy()
        return was

    def _end_of_pip(self):
        """No command runs any more, nor is there one to come. Returns whether that
        was waited for, to quit."""
        signal.signal(signal.SIGINT, self._heard)
        self._pip, self._steps = None, []
        self.close_btn.setEnabled(True)
        return self._stop_finishing()

    def _on_update_finished(self, exit_code, exit_status):
        self._show_pip_output()
        worked = exit_status == QProcess.NormalExit and exit_code == 0
        if worked and self._steps:
            self._run_next_step()
            return
        quitting = self._end_of_pip()
        self.pip_line.hide()
        output = "".join(self._output)
        if not worked:
            self._update_failed(updates.failure_reason(output, exit_code))
            return
        # Ending without an error is not an update: what is installed must have changed
        changed, text = updates.outcome(self.install, self.update, self._before)
        if not changed:
            self._update_failed(text)
            return
        if updates.needs_reinstall(self.install, self._before, updates.state(self.install)):
            text += " Its requirements changed too: run pip install -e . in the checkout."
        self.status.stop(text)
        set_tone(self.status_label, "success")
        self.command_block.hide()
        self.current_ver_label.setText(f"{__version__} (running until the restart)")
        self._offer(self.restart_btn)
        self.updated.emit()
        if quitting:
            # The window goes with the quit: the outcome is said before it does
            message_box(
                self, QMessageBox.Information, "SolarViewer is updated", f"{text} It is used from the next start on."
            ).exec_()
            self.accept()
            return
        self.status_label.setText(f"{text} Restart SolarViewer to use it.")
        self._fit()

    def _on_update_error(self, error):
        if error == QProcess.FailedToStart and self._pip is not None:
            program = self._pip.program()
            self._end_of_pip()
            self._update_failed(f"Could not start {program}.")

    def _update_failed(self, reason):
        self.status.stop(f"SolarViewer was not updated. {reason}")
        set_tone(self.status_label, "error")
        self.update_btn.setEnabled(True)
        self.update_btn.setText("Update now")
        self.skip_btn.setEnabled(self.settings.value(updates.SKIPPED, "") != self.update.latest)
        self._fit()
        show_error(self, "SolarViewer was not updated", reason, "".join(self._output).strip())

    def restart(self):
        """Close SolarViewer and start it again as it was started."""
        self.accept()
        QTimer.singleShot(0, self.parent().restart)

    def reject(self):
        # Closing mid-install would stop pip half-way
        if self._pip is not None:
            self.status_label.setText("Installing the update… closing has to wait until it finishes.")
            return
        super().reject()
