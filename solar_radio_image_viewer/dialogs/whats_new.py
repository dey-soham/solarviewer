"""
Help > What's new: the main things new since 1.3, a sentence each, with a link
that does them in the main window; and what 1.3 gave wrong.

``NEW`` and ``CHANGED`` are the text. What the main window does not have is
left out. RELEASE_NOTES.md has all of it.
"""

from typing import NamedTuple, Union

from PyQt5.QtCore import QEvent, QSettings, Qt, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..core.places import COMMANDS
from ..ui.app import SETTINGS
from ..ui.geometry import fit_to_screen
from ..ui.recent_files import recent_images
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XS
from ..ui.widgets import ScrollPage, button_bar, dialog_layout, kicker, link_button, rule
from ..utils.update_checker import NOTES_PAGE
from .try_it import TryIt, find_target

VERSION = "2.0"  # the one this is about
READ = "whats_new/read"  # the setting: the version whose page was opened last


class Thing(NamedTuple):
    name: str
    line: str
    command: Union[str, tuple]  # what "Try it" does: a command of core.places, or see try_it.find_target
    keys: str = ""  # its keys, if not those of the command


NEW = (
    ("The window", (
        Thing("Everything has its place", "At the left what the mouse does, at the right how the image looks and what is "
              "measured on it, and under the image the folder it is of. The first steps show it on your own image.",
              "first steps"),
        Thing("Where is it now?", "The menus and many names are others, and everything of before is there. This takes the "
              "old name and shows the new place. All keys are as they were.", "where is it now"),
        Thing("Find a command", "A few letters, or an everyday word, find any command, setting, colormap, open tab or "
              "image of the folder.", "find a command"),
    )),
    ("Several images", (
        Thing("Composite", "Several images in one picture, each at its place on the Sun: every frequency in a "
              "colour of its own, radio over EUV, three channels as red, green and blue.",
              "composite"),
        Thing("All images", "A whole folder at a glance, small, by time and frequency. Select some to compare "
              "them, or for a composite, a figure or a video.", "all images"),
        Thing("Difference", "The image minus the one before it, or minus the first; the next image brings the "
              "next difference.", "running difference"),
    )),
    ("Through a folder", (
        Thing("Play", "The images one after another. The strip under the image has them all in time, with their light "
              "curve: click in it, or drag along.",
              "play"),
        Thing("Light curves and spectra", "How the flux, peak, size and place of a source change through a folder, at every "
              "frequency, with spectra, fits and speeds, and the dynamic spectrum of a region.", "light curves"),
        Thing("Channels of a cube", "The channels or times of a cube, with a control beside the image. One of them "
              "alone can be saved, or all be made a video.",
              "go to channel", ",  and  ."),
    )),
    ("On the image", (
        Thing("Solar grid", "Longitudes and latitudes on the disk, as the image's observer saw them. Beside it: a scale "
              "bar, and the heights where the corona's plasma frequency is the image's.", ("switch", "Solar grid")),
        Thing("Regions", "They have names, stand in a table with their numbers, and go to files for CASA and DS9 and "
              "back. A right-click on the image has what can be done there.", "region"),
        Thing("Image in the dynamic spectrum", "The spectrum shows the time and frequency of the image. Drag the "
              "line there, and the images pass.", "spectrum viewer"),
        Thing("Solar radio calculator", "Plasma frequency, density and height, drift speeds, Jy/beam and K, the Sun's "
              "angles on a date: filled in from the image shown.", "calculator"),
    )),
    ("To keep and to publish", (
        Thing("Save figure", "The file as it will be, before it is written: one or two columns or a slide, for "
              "paper or screen, as PDF, PNG, SVG or TIFF.", "save figure"),
        Thing("Sessions", "Tabs, images, colours, contours and regions as you left them, in a file to open again or "
              "to give to others. After a crash, the next start offers what was open.", "save session"),
    )),
)

# What 1.3 gave wrong, for whoever measured with it
CHANGED = (
    "Positions in images with a roll of their own (HMI, SOHO, STEREO) after a conversion between RA/Dec and Solar XY",
    "Gaussian fits in Solar XY: the position angle, and with it the size without the beam. The flux of Stokes Q, U and V "
    "was 0",
    "Contours in σ: up to 9% too low, and more where the RMS box had been moved",
    "Contours of a STEREO or Solar Orbiter image over one taken from Earth",
    "Brightness temperatures of images in mJy/beam, and of channels cut out of a cube",
    "Colorbars with the Square root or Arcsinh stretch, or with a gamma: each colour stood beside the number of "
    "another value",
    "The solar disk on images from SOHO, STEREO and Solar Orbiter: it had the size the Sun has from the Earth",
    "Positions after a solar phase centre shift: up to half a pixel off",
    "Light curves of a region, and differences, in videos of images through which the Sun moves",
    "The brightness of EUVI and EIT images downloaded with 1.3: download them again",
    "Times that the image gives in TAI or GPS: those of HMI were 37 s late",
    "The channels at the ends of dynamic spectra made from a part of the frequencies",
    "Cleaned dynamic spectra: good channels beside blank ones were taken out, and the header's frequencies were wrong "
    "across a gap",
)


def unread():
    """Whether to point to it: SolarViewer was used before, and this
    version's page has not been opened."""
    return QSettings(*SETTINGS).value(READ, "") != VERSION and bool(recent_images())


class WhatsNewDialog(TryIt, QDialog):
    """Stays open beside the main window, its parent, while its links are tried."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("What's new")
        self._main, self._try_links = parent, []
        QSettings(*SETTINGS).setValue(READ, VERSION)

        layout = dialog_layout(self)
        title = QLabel(f"What's new in SolarViewer {VERSION}")
        title.setObjectName("DialogTitle")
        layout.addWidget(title)
        layout.addWidget(self._text("Since version 1.3"))

        body = QWidget()
        rows = QVBoxLayout(body)
        rows.setContentsMargins(0, 0, SPACE_L + SPACE_XS, 0)
        rows.setSpacing(SPACE_M)
        for heading, things in NEW:
            here = [thing for thing in things if find_target(parent, thing.command) is not None or parent is None]
            if here:
                rows.addWidget(kicker(heading))
                for thing in here:
                    rows.addLayout(self._row(thing))
                rows.addSpacing(SPACE_S)
        rows.addWidget(rule())
        rows.addSpacing(SPACE_XS)
        rows.addWidget(kicker("Measured with 1.3?"))
        rows.addWidget(self._text("These came out wrong there, and are different now:"))
        for text in CHANGED:
            row = QHBoxLayout()
            row.setSpacing(SPACE_S)
            row.addWidget(QLabel("•"), 0, Qt.AlignTop)
            row.addWidget(self._text(text), 1)
            rows.addLayout(row)
        rows.addStretch()
        layout.addWidget(ScrollPage(body), 1)

        box, buttons = button_bar(secondary=("Close", self.reject))
        self.notes_link = link_button("All changes on GitHub", lambda: QDesktopServices.openUrl(QUrl(NOTES_PAGE)))
        self.notes_link.setToolTip("The release notes of every version, in the browser")
        self.notes_link.setAutoDefault(False)
        foot = QHBoxLayout()
        foot.addWidget(self.notes_link)
        foot.addWidget(box, 1)
        layout.addLayout(foot)
        self.refresh_try_links()
        fit_to_screen(self, 600, 720)
        buttons["Close"].setFocus()

    @staticmethod
    def _text(text):
        label = QLabel(text)
        label.setObjectName("SecondaryText")
        label.setWordWrap(True)
        return label

    def _row(self, thing):
        """A thing: its name with its keys, and under it what it does; at the right, its link."""
        words = QVBoxLayout()
        words.setSpacing(SPACE_XS)
        head = QHBoxLayout()
        head.setSpacing(SPACE_S)
        name = QLabel(thing.name)
        name.setObjectName("Heading")
        head.addWidget(name)
        command = COMMANDS.get(thing.command)
        keys = QLabel(thing.keys or (command.keys[0] if command is not None and command.keys else ""))
        keys.setObjectName("Meta")
        head.addWidget(keys)
        head.addStretch()
        words.addLayout(head)
        words.addWidget(self._text(thing.line))
        row = QHBoxLayout()
        row.setSpacing(SPACE_L)
        row.addLayout(words, 1)
        row.addWidget(self._try_button(thing.command), 0, Qt.AlignTop)
        return row

    def changeEvent(self, event):
        # Back from the main window: what can be done there may have changed
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self.refresh_try_links()
        super().changeEvent(event)
