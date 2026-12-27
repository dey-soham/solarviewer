"""
Help > About SolarViewer: what it is, its version, what it runs on, and where
to ask.
"""

import platform

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPainter, QPainterPath, QPixmap
from PyQt5.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QVBoxLayout

from .. import __version__
from ..crash_handler import get_library_versions
from ..ui.geometry import needed_height
from ..ui.icons import get_resource_path
from ..ui.styles import SPACE_L, SPACE_M, SPACE_XS, themed
from ..ui.widgets import button_bar, dialog_layout
from ..utils.update_checker import ISSUES_PAGE, PROJECT_PAGE
from .form import field_label, form_block

AUTHOR = "Soham Dey"
EMAIL = "sohamd943@gmail.com"


def _round_logo(path, size, widget):
    """The logo at ``size``, cut to its disc as on the splash screen (the
    picture has a white square round the sun)."""
    ratio = widget.devicePixelRatioF()
    pixels = round(size * ratio)
    round_logo = QPixmap(pixels, pixels)
    round_logo.fill(Qt.transparent)
    painter = QPainter(round_logo)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    disc = QPainterPath()
    disc.addEllipse(0, 0, pixels, pixels)
    painter.setClipPath(disc)
    painter.drawPixmap(0, 0, QPixmap(path).scaled(pixels, pixels, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    painter.end()
    round_logo.setDevicePixelRatio(ratio)
    return round_logo


def runs_on():
    """What SolarViewer runs on, as a problem's report should say it."""
    versions = get_library_versions()
    casa = versions["casatools"]
    return " · ".join([
        f"Python {platform.python_version()}",
        f"PyQt {versions['PyQt5']}",
        "without CASA" if casa == "not installed" else f"CASA {casa}",
        platform.system().replace("Darwin", "macOS"),
    ])


def _links(text, links):
    """A label of ``text`` with a link, [(name, address), ...], in the place
    of each {}."""
    label = QLabel()
    label.setOpenExternalLinks(True)
    label.setToolTip("\n".join(address.replace("mailto:", "Write to ") for _, address in links))
    # (a label keeps the link colour it first laid out with)
    themed(label, lambda palette: label.setText(text.format(*(
        f'<a href="{address}" style="color: {palette["accent_text"]}">{name}</a>' for name, address in links
    ))))
    return label


class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("About SolarViewer")
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)

        # A low banner in the accent colour, the logo beside the name
        banner = QFrame()
        banner.setObjectName("Banner")
        row = QHBoxLayout(banner)
        row.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_M)
        row.setSpacing(SPACE_M)
        logo = QLabel()
        logo.setPixmap(_round_logo(get_resource_path("assets/icon.png"), 56, self))
        row.addWidget(logo)
        names = QVBoxLayout()
        names.setSpacing(SPACE_XS)
        title = QLabel("SolarViewer")
        title.setObjectName("DialogTitle")
        names.addWidget(title)
        names.addWidget(QLabel(f"Version {__version__}"))
        row.addLayout(names)
        row.addStretch()
        layout.addWidget(banner)

        content = QFrame()
        body = dialog_layout(content)
        what = QLabel("View and analyse solar radio images, dynamic spectra and other solar data.")
        what.setWordWrap(True)
        body.addWidget(what)

        author, pages = _links(f"{AUTHOR} · {{}}", [(EMAIL, f"mailto:{EMAIL}")]), _links(
            "{} · {}", [("Project page", PROJECT_PAGE), ("Report a problem", ISSUES_PAGE)]
        )
        grid = form_block(body, longest="Developed by")
        for number, (name, value) in enumerate((
            ("Developed by", author), ("License", QLabel("MIT")), ("On the web", pages),
            ("Runs on", QLabel(runs_on())),
        )):
            value.setTextInteractionFlags(Qt.TextBrowserInteraction)  # (to be copied)
            grid.addWidget(field_label(name), number, 0)
            grid.addWidget(value, number, 1)

        box, buttons = button_bar(secondary=("Close", self.accept))
        body.addWidget(box)
        layout.addWidget(content, 1)
        self.setMinimumHeight(needed_height(self, self.minimumWidth()))
        buttons["Close"].setFocus()  # (not the first text that can be copied)
