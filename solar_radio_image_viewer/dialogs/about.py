"""
Help > About SolarViewer: what it is, its version, who made it, what it runs on, where
to ask, and the licences (dialogs/licences.py). What a report of a fault should say of
this copy is copied with one button.
"""

import platform

from PyQt5.QtCore import QT_VERSION_STR, Qt
from PyQt5.QtWidgets import QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import __version__
from ..crash_handler import get_library_versions
from ..ui.app import display_scale, ui_scale_in_use
from ..ui.background import Cancelled, run_in_thread
from ..ui.geometry import needed_height
from ..ui.icons import logo_pixmap
from ..ui.messages import toast
from ..ui.styles import SPACE_L, SPACE_M, SPACE_XS
from ..ui.widgets import button_bar, dialog_layout, linked
from ..ui.work_window import Rows, closes_with_its_key
from ..utils.update_checker import PROJECT_PAGE, installed
from .licences import LicencesDialog
from .report import report_problem

AUTHOR = "Soham Dey"
EMAIL = "sohamd943@gmail.com"
DESIGNER = "Deepan Patra"  # of the icon and the logo
LOGO = 64  # pixels


def runs_on():
    """What SolarViewer runs on, in a line."""
    versions = get_library_versions()
    casa = versions["casatools"]
    return " · ".join([
        f"Python {platform.python_version()}",
        f"PyQt {versions['PyQt5']}",
        "without CASA" if casa == "not installed" else f"CASA {casa}",
        platform.system().replace("Darwin", "macOS"),
    ])


def version_details(screen):
    """What the report of a fault should say of this copy, a line for each thing;
    ``screen`` is the line on what draws it."""
    return "\n".join([
        f"SolarViewer {__version__}: {installed().describe()}",
        f"Python {platform.python_version()}, Qt {QT_VERSION_STR}",
        ", ".join(f"{name} {version}" for name, version in get_library_versions().items()),
        platform.platform(),
        screen,
    ])


def screen_line():
    """What draws the windows, and how large."""
    return (
        f"Windows drawn through {QApplication.platformName()}, on a screen scaled to {display_scale():.0%}, "
        f"text and controls at {ui_scale_in_use():.0%}"
    )


class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("About SolarViewer")
        self.setMinimumWidth(480)
        closes_with_its_key(self)
        layout = QVBoxLayout(self)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)

        head = QFrame()
        head.setObjectName("Banner")
        row = QHBoxLayout(head)
        row.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        row.setSpacing(SPACE_L)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(LOGO, self.devicePixelRatioF()))
        words = QVBoxLayout()
        words.setSpacing(SPACE_XS)
        name = QLabel("SolarViewer")
        name.setObjectName("Title")
        version = QLabel(f"Version {__version__}")
        version.setObjectName("Label")
        what = QLabel("View and analyse solar radio images, dynamic spectra and other solar data.")
        what.setWordWrap(True)
        words.addWidget(name)
        words.addWidget(version)
        words.addSpacing(SPACE_XS)
        words.addWidget(what)
        row.addWidget(logo, 0, Qt.AlignTop)
        row.addLayout(words, 1)
        layout.addWidget(head)

        content = QFrame()
        body = dialog_layout(content)
        self.facts = QWidget()
        rows = Rows()
        rows.setVerticalSpacing(SPACE_M)
        self.facts.setLayout(rows)
        for name, text, links, tip in (
            ("Developed by", f"{AUTHOR} · {{}}", [(EMAIL, f"mailto:{EMAIL}")], f"Write to {EMAIL}"),
            ("Icon and logo", DESIGNER, [], ""),
            ("Licence", "MIT · {}", [("Read the licences", self.show_licences)],
             "Those of SolarViewer, of its fonts and of its icons"),
            ("On the web", "{} · {}", [("Project page", PROJECT_PAGE), ("Report a problem…", self.report)], PROJECT_PAGE),
            ("Runs on", runs_on(), [], ""),
        ):
            line = linked(text, links)
            line.setToolTip(tip)
            for words in (rows.add(name, line), line):
                rows.setAlignment(words, Qt.AlignTop)  # (on one line: each finds a middle of its own)
        for row in range(rows.rowCount()):
            rows.setRowMinimumHeight(row, 0)  # (words alone: no field needs the room)
        rows.setRowStretch(rows.rowCount(), 1)
        body.addWidget(self.facts)
        body.addSpacing(SPACE_M)
        box, buttons = button_bar(
            secondary=("Close", self.accept), extras=[("Copy version details", self.copy_details)]
        )
        self.copy_button = buttons["Copy version details"]
        self.copy_button.setToolTip(
            "The version, how it was installed, what it runs on and the libraries it uses, for the report of a fault"
        )
        body.addWidget(box)
        layout.addWidget(content, 1)
        self.setMinimumHeight(needed_height(self, self.minimumWidth()))
        self.resize(self.minimumSize())  # (Qt's own goes by another width, and is taller)
        buttons["Close"].setFocus()  # (not the first text that can be copied)

    def activity_area(self):
        """Where what was done is said: over the rows, not over the buttons."""
        return self.facts

    def show_licences(self):
        dialog = LicencesDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.open()

    def copy_details(self):
        try:
            details = run_in_thread(self, "Reading the version…", version_details, screen_line())
        except Cancelled:
            return
        QApplication.clipboard().setText(details)
        toast(self, "Version details copied", "Paste them where they are asked for.")

    def report(self):
        self.accept()
        report_problem(self.parent())
