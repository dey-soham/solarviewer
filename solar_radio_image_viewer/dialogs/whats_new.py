"""
Help > What's new: the main things new in this version, a picture and a few words
each, with "Show me", which points at it in the main window; and what 1.3 gave wrong.

``NEW`` and ``CHANGED`` are the text, the pictures are in dialogs/news_pictures.py.
RELEASE_NOTES.md has all of it.
"""

from typing import NamedTuple, Union

from PyQt5.QtCore import QEvent, QSettings, QSize, Qt, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..core.moved import Moved, Now
from ..core.places import COMMANDS
from ..ui.app import SETTINGS
from ..ui.icons import logo_pixmap
from ..ui.messages import toast
from ..ui.recent_files import recent_images
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SPACE_XS
from ..ui.tab_order import ReadingOrder
from ..ui.widgets import ScrollPage, button_bar, key_caps, link_button, linked
from ..ui.work_window import _KeepsItsSize
from ..utils.update_checker import NOTES_PAGE
from .news_pictures import WIDTH, Picture

VERSION = "1.4"  # the one this is about
READ = "whats_new/read"  # the setting: the version whose page was opened last
LOGO = 48  # pixels
COMES_MS = 100  # from one look whether what was asked for is there to the next
COMES_WITHIN = 80  # looks


class Thing(NamedTuple):
    picture: str  # one of news_pictures.PICTURES
    name: str
    line: str
    # What "Show me" points at, a command of core.places or a Now with its part of the
    # window and what to do there; "" for the window itself, which the first steps show
    at: Union[str, Now]
    needs: str = ""  # the command that can act once there is what this is about

    @property
    def keys(self):
        return self.at.keys if isinstance(self.at, Now) else COMMANDS[self.at].keys if self.at else ()


INTRO = "The window is made anew round the picture. Nothing that you knew is gone: {} finds it by its old name."
NEW = (
    Thing("window", "A window round the picture", "The tools stand at the left with their names, the images of the "
          "folder under the picture, and at the right what can be set, measured and played. Seven cards show it on the "
          "window itself.", ""),
    Thing("composite", "Several images in one picture", "Each at its place on the Sun: every frequency in a colour of its "
          "own, or the radio sources over an EUV image. Or side by side, or one minus the other.",
          Now("Combine", "What can be made of this image and others: in one picture, side by side, or as a difference",
              "page.header.combine_button", ("C",)), "composite"),
    Thing("strip", "Through a burst", "The strip under the picture has all images of the folder in time, with their light "
          "curve. Click in it, or drag along it; Space plays them.",
          Now("The strip under the picture", "Click in the curve, or drag along it. Space plays the images.",
              "timeline.strip", ("Space",)), "play"),
    Thing("all images", "All images at a glance", "The whole folder, by time and frequency. Select some to see them side "
          "by side, in one picture, in a figure or as a video.",
          Now("All images", "The folder in small pictures; another press brings the image back", "timeline.strip.all_button",
              ("O",)), "play"),
    Thing("curves", "Light curves and spectra", "How the flux, the size and the place of a source change through the folder "
          "at every frequency, with fits and speeds, and the dynamic spectrum of a region.", "light curves"),
    Thing("measure", "Numbers beside the picture", "They come as you draw a region, and change as you drag it. Fit a source, "
          "and its size without the beam stands there as well.",
          Now("Region", "Drag over a source: its numbers come at the right, and Fit a source stands under them",
              "rect_action", ("B",)), "region"),
    Thing("figure", "Figures for a paper", "The file as it will be, before it is written: for one column, a page or a "
          "slide, on white or as on the screen, as PDF, PNG, SVG or TIFF.",
          Now("Save", "The picture as a figure. At its arrow: the data, the regions, a video", "page.header.save_button",
              ("Ctrl+S",)), "save figure"),
    Thing("data", "What else was seen", "Images and radio spectra of the same time from the archives, the flares and "
          "bursts of the day, and the Sun in the extreme ultraviolet to lay under your image.", "get data"),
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


def _words(text, role="Label"):
    label = QLabel(text)
    label.setObjectName(role)
    label.setWordWrap(True)
    return label


class WhatsNewDialog(_KeepsItsSize, ReadingOrder, QDialog):
    """Stands beside the main window, its parent. It goes out of the way while a thing
    is shown there, and is back with "Back to What's new"."""

    least = QSize(560, 360)
    widest = 800  # pixels: in a wider one the lines were too long to read well

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("What's new")
        self.setMaximumWidth(self.widest)
        self._main = parent
        self.links = []  # (what shows a thing, that Thing)
        QSettings(*SETTINGS).setValue(READ, VERSION)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._head())
        body = QWidget()
        things = QVBoxLayout(body)
        things.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, SPACE_XL)
        things.setSpacing(SPACE_XL)
        for thing in NEW:
            things.addLayout(self._thing(thing))
        things.addSpacing(SPACE_S)
        things.addLayout(self._changed())
        things.addStretch()
        self.page = ScrollPage(body, fades=True)
        self.page.setFocusPolicy(Qt.StrongFocus)  # (the keys turn the page)
        layout.addWidget(self.page, 1)

        foot = QHBoxLayout()
        foot.setContentsMargins(SPACE_XL, SPACE_M, SPACE_XL, SPACE_M)
        self.notes_link = link_button("All changes on GitHub", lambda: QDesktopServices.openUrl(QUrl(NOTES_PAGE)), flush=True)
        self.notes_link.setToolTip("The release notes of every version, in the browser")
        self.notes_link.setAutoDefault(False)
        box, _buttons = button_bar(secondary=("Close", self.reject))
        foot.addWidget(self.notes_link)
        foot.addWidget(box, 1)
        layout.addLayout(foot)
        self.say_how()
        self._open_as_left("whats_new", (720, 680))
        self.page.setFocus()

    # ---------------------------------------------------------------- the page
    def _head(self):
        head = QFrame()
        head.setObjectName("Banner")
        row = QHBoxLayout(head)
        row.setContentsMargins(SPACE_XL, SPACE_L, SPACE_XL, SPACE_L)
        row.setSpacing(SPACE_L)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(LOGO, self.devicePixelRatioF()))
        row.addWidget(logo, 0, Qt.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(SPACE_XS)
        title = QLabel(f"What's new in SolarViewer {VERSION}")
        title.setObjectName("Title")
        words.addWidget(title)
        words.addWidget(linked(INTRO, [("Where is it now?", self._where_is_it)]))
        words.addWidget(linked("Measured with 1.3? {}", [("Some of its numbers were wrong", self.show_changed)]))
        row.addLayout(words, 1)
        return head

    def _thing(self, thing):
        """Its picture; at the right its name with its key, what it is, and "Show me"."""
        row = QHBoxLayout()
        row.setSpacing(SPACE_XL)
        row.addWidget(Picture(thing.picture), 0, Qt.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(SPACE_S)
        head = QHBoxLayout()
        head.setSpacing(SPACE_M)
        head.addWidget(_words(thing.name, "Heading"), 1)
        if thing.keys:
            head.addWidget(key_caps(thing.keys[:1]), 0, Qt.AlignTop)
        words.addLayout(head)
        words.addWidget(_words(thing.line))
        if self._main is not None:
            link = link_button("Show me", lambda: self.show_me(thing), flush=True)
            link.setAutoDefault(False)
            link.setAccessibleDescription(thing.name)
            words.addWidget(link, 0, Qt.AlignLeft)
            self.links.append((link, thing))
        words.addStretch()
        row.addLayout(words, 1)
        return row

    def _changed(self):
        """What 1.3 gave wrong, in the two columns of the things above."""
        row = QHBoxLayout()
        row.setSpacing(SPACE_XL)
        self.changed = QWidget()
        self.changed.setFixedWidth(WIDTH)
        head = QVBoxLayout(self.changed)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACE_S)
        for text, role in (("Measured with 1.3?", "Heading"), ("These came out wrong there, and are different now.", "Label")):
            head.addWidget(_words(text, role))
        row.addWidget(self.changed, 0, Qt.AlignTop)
        lines = QVBoxLayout()
        lines.setSpacing(SPACE_S)
        for text in CHANGED:
            line = QHBoxLayout()
            line.setSpacing(SPACE_S)
            line.addWidget(_words("•"), 0, Qt.AlignTop)
            line.addWidget(_words(text), 1)
            lines.addLayout(line)
        row.addLayout(lines, 1)
        return row

    def show_changed(self):
        """Turn the page to what 1.3 gave wrong."""
        self.page.verticalScrollBar().setValue(self.changed.y() - SPACE_XL)

    # ---------------------------------------------------------------- showing
    def _takes_the_example(self, thing):
        """Whether what ``thing`` is about is missing now: it is shown with the example then."""
        return bool(thing.needs and self._main.why_not(thing.needs))

    def say_how(self):
        for link, thing in self.links:
            example = self._takes_the_example(thing)
            link.setText("Show me with the example" if example else "Show me")
            link.setToolTip("Opens images of a made-up burst, and points at it there" if example else "")

    def show_me(self, thing):
        """Point at ``thing`` in the main window, once there is what it is about."""
        window = self._main
        self.hide()
        window.activateWindow()
        if not thing.at:
            window.show_first_steps()
            window.first_steps.ended.connect(self._back)
            return
        if self._takes_the_example(thing):
            if window.tab_widget.currentWidget().imagename:  # (which stays where it is)
                window.handle_add_tab()
            window.tab_widget.currentWidget().open_example()
        self._point_at(thing, COMES_WITHIN)

    def _point_at(self, thing, looks):
        record = Moved("", thing.name, "", thing.at)
        if self._takes_the_example(thing) and looks:  # (still opening)
            QTimer.singleShot(COMES_MS, lambda: self._point_at(thing, looks - 1))
        elif not self._main.show_place(record, ("Back to What's new", self._back)):
            self._back()
            toast(self, f"{record.new_name} is not to be seen now", f"{self._main.why_no_place(record)}.", tone="warning")

    def _where_is_it(self):
        self._main.show_where_is_it()

    def _back(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, event):
        """What turns a page as well: the arrows and Page Down do by themselves."""
        bar = self.page.verticalScrollBar()
        to = {Qt.Key_Home: bar.minimum(), Qt.Key_End: bar.maximum(), Qt.Key_Space: bar.value() + bar.pageStep()}
        if event.key() in to:
            bar.setValue(to[event.key()])
        else:
            super().keyPressEvent(event)

    def changeEvent(self, event):
        # Back from the main window, where there may be an image now, or none any more
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self.say_how()
        super().changeEvent(event)
