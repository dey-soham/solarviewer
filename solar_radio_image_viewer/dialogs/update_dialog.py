"""
Help > Check for updates…: whether there is a newer version, in plain words first;
what is new in it; and the update itself, by the tool this copy was installed with.
How it was installed, and the command that updates it, are in a closed block.
"""

import logging
import re
import signal
from math import ceil

from PyQt5.QtCore import QEvent, QProcess, QProcessEnvironment, QSettings, QSize, QThread, QTimer, QUrl, Qt, pyqtSignal
from PyQt5.QtGui import QDesktopServices, QFont, QTextCharFormat, QTextCursor, QTextFormat
from PyQt5.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QMessageBox,
    QPlainTextEdit,
    QTextBrowser,
)

from ..core.places import menu_path
from ..ui.app import SETTINGS
from ..ui.busy import begin_busy, end_busy
from ..ui.controls import Section, Switch
from ..ui.errors import ask, message_box, show_error
from ..ui.geometry import available_size, needed_height
from ..ui.qt_exit import say_in_terminal
from ..ui.snug import SnugDialog, Statement, ToCopy
from ..ui.styles import SPACE_L, SPACE_XL
from ..ui.widgets import ElidedLabel, WrappedLabel, button_bar, discard, link_button, linked
from ..ui.work_window import Block, closes_with_its_key, set_role
from ..utils import update_checker as updates
from ..utils.own_process import working_folder
from ..utils.saved_settings import saved
from ..version import __version__

logger = logging.getLogger(__name__)

NOTES_LEAST, NOTES_HEIGHT = 64, 260  # the most the notes take before they scroll, as there is room
SAID_HEIGHT = 160
TITLE_BAR = 48  # about what the desktop puts over a window
INSTALLATION_PAGE = f"{updates.PROJECT_PAGE}/blob/HEAD/INSTALLATION.md"
KINDS = {
    updates.RELEASE: "A release, from PyPI",
    updates.GIT_URL: "From a git repository",
    updates.CHECKOUT: "A git checkout",
    updates.FOLDER: "A folder of source files",
}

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
            update = updates.unknown(f"Error checking for updates: {e}", "The log says what went wrong.")
        self.update_checked.emit(install, update)


def _say_that_it_waits(*_):
    say_in_terminal("SolarViewer is being updated: it can be closed once that is done")


class _Notes(QTextBrowser):
    """What is new: as tall as it is told to be, and taller if the window is made so."""

    def sizeHint(self):
        return QSize(super().sizeHint().width(), self.minimumHeight())

    minimumSizeHint = sizeHint

    def show_notes(self, markdown):
        """In the look of the windows: Qt makes a heading of the second rank as large as
        a title, and begins a list far from the edge."""
        self.setMarkdown(markdown)
        document = self.document()
        document.setIndentWidth(SPACE_L)
        heading = QTextCharFormat()
        heading.setProperty(QTextFormat.FontSizeAdjustment, 0)
        heading.setFontWeight(QFont.DemiBold)
        cursor, block = QTextCursor(document), document.begin()
        while block.isValid():
            if block.blockFormat().headingLevel():
                cursor.setPosition(block.position())
                cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
                cursor.mergeCharFormat(heading)
            block = block.next()

    def height_at(self, width):
        """How tall it is with all that it says, ``width`` pixels wide."""
        self.resize(width, NOTES_HEIGHT)
        document = self.document()
        document.setTextWidth(self.viewport().width())
        return ceil(document.size().height()) + self.height() - self.viewport().height()

    def without_a_cut_line(self, tall):
        """``tall`` pixels, or less of them by the line that they would cut. (As wide as
        ``height_at`` was told.)"""
        frame, fits = self.height() - self.viewport().height(), tall
        block = self.document().begin()
        while block.isValid():
            top, lines = self.document().documentLayout().blockBoundingRect(block).y(), block.layout()
            for line in map(lines.lineAt, range(lines.lineCount())):
                end = ceil(top + line.y() + line.height()) + frame
                if end > tall:
                    return fits
                fits = end
            block = block.next()
        return tall


class UpdateDialog(SnugDialog):
    """Whether there is a newer version, what is new in it, and the update itself."""

    updated = pyqtSignal()  # an update was installed
    skipped = pyqtSignal(str)  # the user does not want to hear of this one again

    def __init__(self, parent=None):
        super().__init__("Check for updates", parent=parent, wide=480)
        closes_with_its_key(self)
        self._pip = None  # the QProcess installing the update
        self._steps = []  # the commands still to run
        self._output = []  # what the installer printed
        self._before = ""  # what was installed when the update began
        self._finishing = False  # quitting, the window held until pip ends
        self.install = updates.Install(version=__version__)
        self.update = updates.Update()
        self.settings = QSettings(*SETTINGS)
        self.body.setSpacing(SPACE_L)

        # How things are, and under it what to do where this copy cannot update itself
        self.status = Statement()
        self.advice = None  # words, and
        self.by_hand = ToCopy(tip="Copy the command", wraps=True)  # a command to run oneself
        self.pip_line = ElidedLabel(role="Caption")  # pip's latest line while it installs
        for widget in (self.by_hand, self.pip_line):
            widget.hide()
            self.status.words.addWidget(widget)
        self.body.addWidget(self.status)

        # What is new: the release notes, or the commits
        self.notes_link = link_button("Read on GitHub", self._open_notes, flush=True)
        self.notes_block = Section("What's new", action=self.notes_link)
        self.notes_view = _Notes()
        self.notes_view.setOpenExternalLinks(True)
        self.notes_view.setAccessibleName("What's new")
        self.notes_missing = WrappedLabel(role="Hint")
        self.notes_block.body.addWidget(self.notes_view)
        self.notes_block.body.addWidget(self.notes_missing)
        self.notes_block.hide()
        self.body.addWidget(self.notes_block, 1)

        # What the installer said, if it did not work
        self.said = QPlainTextEdit()
        self.said.setObjectName("Console")
        self.said.setReadOnly(True)
        self.said.setFixedHeight(SAID_HEIGHT)
        self.said.setAccessibleName("What the installer said")
        self.said_block = Block("What the installer said", "", fold="updates/said")
        self.said_block.body.addWidget(self.said)
        self.said_block.hide()

        # How this copy was installed: it is updated the same way
        self.how_label = WrappedLabel()
        self.how_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.command = ToCopy(tip="Copy the command", wraps=True)
        self.how_block = Block("How it is installed", "", fold="updates/installed")
        self.how_block.add_row("Installed as", self.how_label, wide=True)
        self.command_name = self.how_block.add_row("Updated with", self.command, wide=True)
        self._say_how_installed("Looking…")
        self.how_block.folded.connect(self._size_notes)
        for block in (self.said_block, self.how_block):
            block.body.setContentsMargins(0, 0, 0, 0)  # (in line with what is new)
            self.body.addWidget(block)
        self.body.addStretch()

        self.startup_switch = Switch("Check for updates when SolarViewer starts")
        self.startup_switch.setToolTip(
            f"Off: SolarViewer asks nothing at startup. {menu_path('updates')} still looks when you open it."
        )
        self.startup_switch.setChecked(saved(updates.CHECK_AT_STARTUP, True))
        self.startup_switch.toggled.connect(lambda on: self.settings.setValue(updates.CHECK_AT_STARTUP, on))
        self.body.addWidget(self.startup_switch)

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
        self.update_btn.setToolTip("Install the new version, after a question that shows the command")
        self.skip_btn = buttons["Skip this version"]
        self.skip_btn.setToolTip("Do not announce this one at startup again; a later one is announced")
        self.retry_btn = buttons["Try again"]
        self.retry_btn.setToolTip("Ask for the newest version once more")
        self.restart_btn = buttons["Restart now"]
        self.restart_btn.setToolTip("Close SolarViewer and start it again, as it was started")
        self.layout().addWidget(box)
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
        set_role(self.close_btn, "GhostButton" if main is not None else "")
        if main is not None:
            set_role(main, "PrimaryButton")
            self.button_box.addButton(main, QDialogButtonBox.AcceptRole)
            main.show()
            main.setDefault(True)
        (main or self.close_btn).setFocus()

    def check(self):
        """Ask what is the newest version, in the background."""
        self._offer()
        self._show_by_hand("")
        self.notes_block.hide()
        self.status.work("Looking for a newer version…", f"This is SolarViewer {__version__}.")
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
        self.how_block.set_aside(KINDS[install.kind])
        self._say_how_installed(install.describe(), install.command_text())
        blocked = update.blocked or install.blocked
        if update.error:
            logger.warning("Update check failed: %s", update.error)
            self.status.say(update.headline, f"{update.message} You have SolarViewer {install.version}.", "error")
            self._offer(self.retry_btn)
        elif update.available:
            # Said as it is: there is something newer, and why it is not installed from here
            message = f"{update.message} {blocked}." if blocked else update.message
            self.status.say(update.headline, message, "cloud-download", "accent_text")
            self._show_by_hand((update.by_hand or install.by_hand) if blocked else "")
            self._offer(None if blocked else self.update_btn, self.skip_btn)
            self.skip_btn.setEnabled(self.settings.value(updates.SKIPPED, "") != update.latest)
            self._show_notes(update)
        elif update.latest:
            self.status.say(update.headline, update.message, "success")
        else:
            # (what kept it from being compared; where it is up to date that is no matter)
            self.status.say(update.headline, update.message, "warning")
            self._show_by_hand(install.by_hand)

    def _say_how_installed(self, text, command=""):
        self.how_label.setText(text)
        self.command.setText(command)
        for widget in (self.command_name, self.command):
            widget.setVisible(bool(command))

    def _show_notes(self, update):
        """What is new, or that the notes do not say; always the way to read more."""
        self.notes_view.setVisible(bool(update.notes))
        self.notes_missing.setVisible(not update.notes)
        if not update.notes:
            self.notes_missing.setText(
                f"The release notes have no entry for {update.latest} yet."
                if self.install.kind == updates.RELEASE
                else "The new commits could not be listed from here."
            )
        self.notes_view.show_notes(update.notes)
        self.notes_link.setVisible(bool(update.notes_url))
        self.notes_block.show()
        self._size_notes()
        self.notes_view.verticalScrollBar().setValue(0)

    def _size_notes(self, *_folded):
        """The notes are as tall as what they say, up to a limit (three commits are
        not given the room of a release), and to what the screen has room for."""
        if self.notes_block.isHidden() or self.notes_view.isHidden():
            return
        self.notes_view.setMinimumHeight(0)
        width, block = self.width() - 2 * SPACE_XL, self.how_block
        rest = needed_height(self, self.width())
        # (the block may be on its way to being open or closed)
        rest -= block.heightForWidth(width) if block.hasHeightForWidth() else block.sizeHint().height()
        rest += block.open_height() if block.is_open() else block.head.sizeHint().height()
        room = available_size(self).height() - TITLE_BAR - rest
        says, tall = self.notes_view.height_at(width), max(NOTES_LEAST, min(NOTES_HEIGHT, room))
        self.notes_view.setMinimumHeight(says if says <= tall else self.notes_view.without_a_cut_line(tall))

    def _show_by_hand(self, by_hand):
        """What to do instead of Update now: its words, then the command if it names one."""
        words, _, command = by_hand.partition("\n")
        if self.advice is not None:
            discard(self.advice)
            self.advice = None
        if words:
            guide = "INSTALLATION.md"
            if guide in words:
                self.advice = linked(words.replace(guide, "{}"), [("how to install it", INSTALLATION_PAGE)])
            else:
                self.advice = WrappedLabel(words)
            self.status.words.insertWidget(self.status.words.indexOf(self.by_hand), self.advice)
        self.by_hand.setText(command)
        self.by_hand.setVisible(bool(command))

    def _open_notes(self):
        if self.update.notes_url:
            QDesktopServices.openUrl(QUrl(self.update.notes_url))

    def skip_version(self):
        """This one is not announced at startup again (a later one is)."""
        self.settings.setValue(updates.SKIPPED, self.update.latest)
        self.skip_btn.setEnabled(False)
        self.status.text.setText(f"{self.update.latest} will not be announced at startup again.")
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
            "You can go on working meanwhile. The new version is used once SolarViewer starts again.",
            "Update now",
            loses=False,
        ):
            return

        self._before = updates.state(self.install)
        self._steps = [list(command) for command in commands]
        self._output = []
        self.said_block.hide()
        self._offer()
        self.close_btn.setEnabled(False)
        self.close_btn.setToolTip("Closing has to wait until the update is installed")
        self.status.work("Installing the update…", "You can go on working meanwhile.")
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
        env.insert("LANGUAGE", "en")  # and says why in the words that failure_reason knows
        env.insert("PIP_DISABLE_PIP_VERSION_CHECK", "1")
        env.insert("PYTHONUNBUFFERED", "1")
        process.setProcessEnvironment(env)
        process.setWorkingDirectory(working_folder())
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
                self.pip_line.setFullText(lines[-1])
                self.pip_line.show()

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
            self.status.work("Finishing the update before closing…", "SolarViewer closes once it is done.")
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
        self.pip_line.hide()
        self.close_btn.setEnabled(True)
        self.close_btn.setToolTip("")
        QApplication.alert(self)  # (somebody who went on working is told)
        return self._stop_finishing()

    def _on_update_finished(self, exit_code, exit_status):
        self._show_pip_output()
        worked = exit_status == QProcess.NormalExit and exit_code == 0
        if worked and self._steps:
            self._run_next_step()
            return
        quitting = self._end_of_pip()
        if not worked:
            self._update_failed(updates.failure_reason("".join(self._output), exit_code), quitting)
            return
        # Ending without an error is not an update: what is installed must have changed
        changed, text = updates.outcome(self.install, self.update, self._before)
        if not changed:
            self._update_failed(text, quitting)
            return
        if updates.needs_reinstall(self.install, self._before, updates.state(self.install)):
            text += " Its requirements changed too: run pip install -e . in the checkout."
        self.status.say("SolarViewer is updated", f"{text} Restart SolarViewer to use it.", "success")
        self.how_block.hide()  # (that of the copy which still runs)
        self._offer(self.restart_btn)
        self.updated.emit()
        if quitting:
            # The window goes with the quit: the outcome is said before it does
            message_box(
                self, QMessageBox.Information, "SolarViewer is updated", f"{text} It is used from the next start on."
            ).exec_()
            self.accept()

    def _on_update_error(self, error):
        if error == QProcess.FailedToStart and self._pip is not None:
            program = self._pip.program()
            self._update_failed(f"{program} could not be started.", self._end_of_pip())

    def _update_failed(self, reason, quitting=False):
        said = "".join(self._output).strip()
        self.status.say("SolarViewer was not updated", reason, "error")
        self.said.setPlainText(said)
        self.said.moveCursor(QTextCursor.End)  # (where it says what went wrong)
        self.said_block.setVisible(bool(said))
        self.notes_block.hide()  # (they have been read, and are not what matters now)
        self._offer(self.update_btn, self.skip_btn)
        self.skip_btn.setEnabled(self.settings.value(updates.SKIPPED, "") != self.update.latest)
        if quitting:
            show_error(self, "SolarViewer was not updated", reason, said)

    def restart(self):
        """Close SolarViewer and start it again as it was started."""
        self.accept()
        QTimer.singleShot(0, self.parent().restart)

    def reject(self):
        # Closing mid-install would stop pip half-way
        if self._pip is not None:
            self.status.text.setText("Closing has to wait until the update is installed.")
            return
        super().reject()
