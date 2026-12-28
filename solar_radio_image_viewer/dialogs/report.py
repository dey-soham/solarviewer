"""
The report of a problem: what the user has to say of it, and what SolarViewer adds
(a crash report; the version and the latest messages). It is read and changed here,
then copied, and a page on GitHub opens to paste it into. SolarViewer sends nothing.
"""

from PyQt5.QtCore import Qt, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QApplication, QDialogButtonBox, QPlainTextEdit

from ..core.places import menu_path
from ..crash_handler import scrub
from ..ui.geometry import bring_forward
from ..ui.saving import show_in_folder
from ..ui.snug import SnugDialog, Statement
from ..ui.styles import SPACE_S
from ..ui.widgets import NameLabel, WrappedLabel, button_bar
from ..ui.work_window import closes_with_its_key, set_role
from ..utils.update_checker import ISSUES_PAGE

NEW_ISSUE = f"{ISSUES_PAGE}/new"
WIDE = 640
WORDS_HEIGHT, ADDED_HEIGHT = 72, 200  # of the two texts, the second at the least


class ReportDialog(SnugDialog):
    """``adds`` is what goes with the user's words, ``path`` the file that has it,
    if there is one."""

    def __init__(self, adds, parent=None, path=None):
        super().__init__("Report a problem", parent=parent, wide=WIDE)
        closes_with_its_key(self)
        self.path = path
        self.status = Statement()
        self.status.say(
            "Report a problem",
            "SolarViewer sends nothing by itself. This text is copied, and a page on GitHub opens to paste it into. "
            "It may name files of yours: take out what others should not see.",
            "info",
        )
        self.body.addWidget(self.status)

        self.words = QPlainTextEdit()
        self.words.setPlaceholderText("What you did, what you expected, and what came instead")
        self.words.setFixedHeight(WORDS_HEIGHT)
        self.words.setTabChangesFocus(True)
        self.added = QPlainTextEdit(scrub(adds))
        self.added.setObjectName("Console")
        self.added.setMinimumHeight(ADDED_HEIGHT)
        self.added.setTabChangesFocus(True)
        for name, field, share in (("What happened", self.words, 0), ("What goes with it", self.added, 1)):
            field.setAccessibleName(name)
            self.body.addWidget(NameLabel(name, field))
            self.body.addSpacing(SPACE_S - self.body.spacing())
            self.body.addWidget(field, share)
        self.body.addWidget(WrappedLabel(
            f"The page takes an account on GitHub. Without one, write to the author: {menu_path('about')} has the "
            "address.", "Hint",
        ))

        box, buttons = button_bar(
            primary=("Copy and open GitHub", self.copy),
            secondary=("Cancel", self.reject),
            extras=[("Show in folder", lambda: show_in_folder(path))] if path else [],
        )
        self.copy_button, self.close_button = buttons["Copy and open GitHub"], buttons["Cancel"]
        self.button_box = box
        self.layout().addWidget(box)
        self.words.setFocus()

    def text(self):
        """All of it, as it is pasted."""
        parts = self.words.toPlainText().strip(), self.added.toPlainText().strip()
        return "\n\n".join(filter(None, parts))

    def copy(self):
        QApplication.clipboard().setText(self.text())
        opened = QDesktopServices.openUrl(QUrl(NEW_ISSUE))
        self.status.say(
            "The report is copied",
            "Paste it into the new issue that opens in your browser, and submit it there."
            if opened else f"The page could not be opened. Paste it into a new issue at {NEW_ISSUE}",
            "success" if opened else "warning",
        )
        # Closing is what is left to do: it takes the place of the main button
        for button, text, look, place in (
            (self.copy_button, "Copy it again", "GhostButton", QDialogButtonBox.RejectRole),
            (self.close_button, "Close", "PrimaryButton", QDialogButtonBox.AcceptRole),
        ):
            self.button_box.removeButton(button)
            button.setText(text)
            set_role(button, look)
            self.button_box.addButton(button, place)
            button.show()
        self.close_button.setDefault(True)
        self.close_button.setFocus()


def report_problem(parent):
    """The report of something that SolarViewer itself has not noticed: its version
    and the latest of its messages go along."""
    from ..log_console import LogConsole  # (loaded once it is asked for)

    return report(parent, LogConsole.get_instance().for_report())


def report(parent, adds, path=None):
    """Show the report over ``parent``, which goes on: one at a time."""
    there = parent.findChild(ReportDialog, options=Qt.FindDirectChildrenOnly) if parent is not None else None
    if there is not None:
        bring_forward(there)
        return there
    dialog = ReportDialog(adds, parent, path)
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.show()
    return dialog
